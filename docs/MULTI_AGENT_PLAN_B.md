# 多 Agent 架构实施方案（LLMContextWorker）

> 基于 pipecat 1.5.0 的 LLMContextWorker + bus 架构。
> 每个 agent 是独立 Worker，有自己的 LLM + context + tools + system prompt。
> 主 pipeline 只管 STT/TTS/transport，LLM 推理在 agent worker 里。
> 流程：本文档 -> review -> 实施。

---

## 1. 架构

```
┌─ Main Worker (PipelineWorker, bridged=None) ──────────────────────┐
│                                                                     │
│  transport.input -> STT -> TTS -> transport.output                  │
│                        ↓     ↑                                      │
│                   bus edge  bus edge                                │
│                        ↓     ↑                                      │
├─────────────────────────── bus ─────────────────────────────────────┤
│                                                                     │
│  ┌─ Agent A (LLMContextWorker, bridged=(), active=True) ────────┐  │
│  │  user_agg_A -> LLM_A -> assistant_agg_A                       │  │
│  │  context_A (独立 messages + tools)                            │  │
│  │  system_prompt_A + tts_voice_A                                │  │
│  │  @tool: get_weather, look_at_camera                           │  │
│  └───────────────────────────────────────────────────────────────┘  │
│                                                                     │
│  ┌─ Agent B (LLMContextWorker, bridged=(), active=False) ───────┐  │
│  │  user_agg_B -> LLM_B -> assistant_agg_B                       │  │
│  │  context_B (独立 messages + tools)                            │  │
│  │  system_prompt_B + tts_voice_B                                │  │
│  │  @tool: memory_write, memory_search                           │  │
│  └───────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
```

### 帧流

```
用户说话 -> STT 转录 -> TextFrame -> bus -> 激活的 Agent Worker
  -> user_agg 把文本加进 context -> LLM 推理
  -> LLM 输出 TextFrame -> assistant_agg -> bus
  -> 主 Worker 的 TTS -> transport.output -> 扬声器
```

### 切换 Agent

```
用户点"Agent B"标签
  -> 前端发 switch_agent RTVI 消息
  -> 主 Worker 的 on_client_message handler
  -> worker.activate_worker("agent_b")
  -> Agent B 的 on_activated 被调
  -> Agent B 设置自己的 tools + context
  -> 后续 STT 文本流向 Agent B
  -> Agent A 被 deactivate（context 保留在内存）
```

---

## 2. 关键设计问题

### 2.1 主 pipeline 没有 LLM，VAD/打断怎么工作？

当前 pipeline: `STT -> user_agg -> LLM -> TTS -> output -> assistant_agg`

**问题**：VAD（SileroVADAnalyzer）在 user_aggregator 里，user_agg 在 agent worker 里，不在主 pipeline。

**方案**：主 pipeline 保留一个**轻量 user_aggregator**（只管 VAD + turn detection + 推 TextFrame 到 bus），agent worker 里的 user_aggregator 只管把 bus 来的 TextFrame 加进 context。

但 LLMContextWorker 的 user_agg 期望接收 STT 的 InterimTranscriptionFrame / TranscriptionFrame。这些帧需要从主 pipeline 的 STT 经过 bus 到 agent worker。

**实际上**：`bridged=()` 让 bus edge processor 把主 pipeline 的帧 tee 到 bus，agent worker 接收。STT 的 TranscriptionFrame 经过 bus 到 agent worker 的 user_agg，user_agg 处理后触发 LLM。LLM 的输出 TextFrame 经过 bus 回到主 pipeline 的 TTS。

**VAD/打断**：VAD 事件（UserStartedSpeakingFrame）也从主 pipeline 经过 bus 到 agent worker。agent worker 的 user_agg 收到后触发 interruption。LLM 的中断帧（StopFrame）也经过 bus 回到主 pipeline 的 TTS。

### 2.2 每个 agent 用什么 LLM？

可以不同（LLMContextWorker 的核心优势）：
- Agent A: GLM-5.2（中文对话）
- Agent B: DeepSeek V4 Flash（英文/代码）
- Agent C: Qwen（另一个角色）

但**为了简化 MVP**，先所有 agent 共用一个 LLM 配置（从 .env 读），只是 system_prompt + tools + voice 不同。后续再支持每个 agent 不同 LLM。

### 2.3 TTS voice 切换

每个 agent 有自己的 voice。切换 agent 时：
- 方案 1：主 pipeline 的 TTS 发 TTSUpdateSettingsFrame 换 voice
- 方案 2：每个 agent worker 自带 TTS（pipeline = `[user_agg, llm, tts]`）

**方案 1 更简单**（主 pipeline 只有一个 TTS，切 agent 时发帧换 voice）。方案 2 更灵活但 TTS 连接管理复杂。**先用方案 1**。

### 2.4 session 和 agent 的关系

**一个 session = 一个 agent 的对话历史**。切换 agent = 切换 session + 激活对应 worker。

SessionMeta 已有 agent_name/agent_emoji/system_prompt/tts_voice 字段。
切换时：
1. 持久化当前 session
2. 加载目标 session
3. activate_worker(target_agent_name)
4. agent worker 的 on_activated 注入 session 的 messages

### 2.5 前端消息清空

agent 切换时前端需要清当前消息列表。依然受 client-react 限制（无 clearMessages API）。

**方案**：切换 agent 时前端发 `switch_agent` RTVI 消息，后端处理完后推 `sessions_update` + `history_replay`。前端收到 `sessions_update` 里的 `active_session_id` 变化时，**用 key remount PipecatAppBase**（key = active_session_id）。

这和之前的 session 切换一样（key remount，~2s），但后端切换是 activate_worker（瞬时），只是前端重建 WebRTC 连接需要时间。

**后续优化**：client-react 加 clearMessages API 后，不用 remount，前端直接清消息 + 收 history_replay。

---

## 3. 后端实现

### 3.1 Agent Worker 类

新建 `server/agents/base.py`:

```python
from pipecat.workers.llm import LLMContextWorker, tool
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMUserAggregatorParams,
    LLMAssistantAggregatorParams,
)
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.services.llm_service import LLMService


class VoiceAgent(LLMContextWorker):
    """一个语音 agent = LLM + context + tools + system prompt.
    
    每个 agent 是独立 Worker，通过 bus 和主 pipeline 通信。
    @tool 方法自动注册到 LLM。
    """
    
    def __init__(
        self,
        name: str,              # "豆包" / "DeepSeek"
        llm: LLMService,
        system_prompt: str,
        active: bool = False,
    ):
        # 每个 agent 自己的 context（tools 从 @tool 自动收集）
        context = LLMContext()
        
        super().__init__(
            name,
            llm=llm,
            active=active,
            bridged=(),  # 接收 bus 帧
            context=context,
            user_params=LLMUserAggregatorParams(
                vad_analyzer=SileroVADAnalyzer(
                    params=VADParams(confidence=0.8, min_volume=0.8, start_secs=0.2, stop_secs=0.2)
                )
            ),
        )
        self._system_prompt = system_prompt
        # 初始化 context 的 system message
        context.add_message({"role": "system", "content": system_prompt})
```

### 3.2 具体 Agent

新建 `server/agents/doubao.py`:

```python
from pipecat.services.llm_service import FunctionCallParams
from pipecat.workers.llm import tool
from agents.base import VoiceAgent


class DoubaoAgent(VoiceAgent):
    """豆包 agent - 中文语音助手."""
    
    @tool
    async def get_weather(self, params: FunctionCallParams, city: str):
        """查询指定城市的实时天气."""
        # 复用现有 weather 工具逻辑
        ...
    
    @tool
    async def look_at_camera(self, params: FunctionCallParams):
        """查看用户当前的摄像头画面."""
        # 复用现有 camera 工具逻辑
        ...
    
    @tool
    async def memory_write(self, params: FunctionCallParams, content: str):
        """记住用户的重要信息."""
        ...
    
    @tool
    async def memory_search(self, params: FunctionCallParams, keywords: str):
        """搜索记忆."""
        ...
```

### 3.3 主 pipeline 重构

`bot.py` 的 `run_bot` 大改：

```python
async def run_bot(transport, runner_args):
    # 1. 创建 LLM（所有 agent 共用，MVP 阶段）
    llm = OpenAILLMService(api_key=..., model=..., extra=...)
    
    # 2. 创建多个 agent workers
    agent_a = DoubaoAgent(
        name="豆包",
        llm=llm,  # MVP: 共用 LLM
        system_prompt=_build_system_prompt(...),
        active=True,  # 默认激活
    )
    agent_b = DeepSeekAgent(
        name="DeepSeek",
        llm=llm,
        system_prompt=...,
        active=False,
    )
    
    # 3. 主 pipeline（没有 LLM！只有 STT + TTS + transport）
    pipeline = Pipeline([
        transport.input(),
        stt,
        tts,                # TTS 在主 pipeline
        transport.output(),
        # 没有 user_agg / assistant_agg / llm -- 都在 agent worker 里
    ])
    
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        bridged=(),  # 主 worker 也 bridged，和 agent workers 通信
    )
    
    # 4. 注册所有 workers
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker, agent_a, agent_b)
    await runner.run()
```

### 3.4 switch_agent handler

```python
@worker.rtvi.event_handler("on_client_message")
async def on_client_message(rtvi, message):
    if msg_type == "switch_agent":
        agent_name = msg_data["agent_name"]
        
        # 持久化当前 session
        sm.persist_active()
        
        # 切 session
        sm.switch_session(msg_data["session_id"])
        
        # 激活目标 agent worker
        await worker.activate_worker(agent_name, args=LLMWorkerActivationArgs(
            messages=sm.get_messages(),  # 注入 session 历史
            run_llm=False,               # 不立即跑 LLM
        ))
        
        # 换 TTS voice
        await tts.queue_frame(TTSUpdateSettingsFrame(
            settings={"voice": sm.active_session_meta.tts_voice}
        ))
        
        # 推前端更新
        await _broadcast_sessions_update(worker, sm)
        await rtvi.send_server_response(message, {"ok": True})
        return
```

### 3.5 RTVI 处理

RTVI 消息处理（session CRUD + get_config + read_memory）仍在主 worker 的 `on_client_message`。但 RTVI processor 需要在主 worker 里（不在 agent worker 里）。

`LLMWorker.__init__` 有 `enable_rtvi=bridged is None` -- bridged 时 RTVI 关闭。所以主 worker（bridged=()）的 RTVI 也关？

看源码：`enable_rtvi=bridged is None` 意思是只有 non-bridged worker 才开 RTVI。主 worker 如果 bridged=()，RTVI 关闭。

**问题**：主 worker 需要 RTVI 处理 session 管理消息。解决方案：主 worker 不 bridged（`bridged=None`），只有 agent workers bridged。但这样主 worker 和 agent workers 之间没有 bus 连接。

**需要验证**：主 worker `bridged=None` + agent workers `bridged=()` 是否能通信。看源码 `PipelineWorker.__init__`：`bridged=()` 加 bus edge processors；`bridged=None` 不加。如果主 worker 不 bridged，agent 的 bus edge 发的帧主 worker 收不到。

**解决方案**：主 worker 也 `bridged=()`，但 RTVI 用 `enable_rtvi=True` 强制开。或者手动加 RTVI processor 到 pipeline。

**这是需要实测的关键点。**

---

## 4. 前端实现

### 4.1 Agent 标签栏

新建 `frontend/src/AgentTabs.tsx`:

```tsx
function AgentTabs() {
  const { sessions, activeSessionId, switchSession } = useSessions();
  
  // 按 agent_name 分组，每组取最新 session
  const agents = groupByAgent(sessions);
  
  return (
    <div className="agent-tabs">
      {agents.map(agent => (
        <button
          key={agent.session_id}
          className={agent.session_id === activeSessionId ? "active" : ""}
          onClick={() => switchSession(agent.session_id)}
        >
          {agent.agent_emoji} {agent.agent_name}
        </button>
      ))}
      <button onClick={() => createSession()}>+</button>
    </div>
  );
}
```

### 4.2 切换逻辑

`useSessions.switchSession` 发 `switch_agent` RTVI 消息（不是 `switch_session`）：

```typescript
const switchSession = async (sid: string) => {
  await client.sendClientRequest('switch_agent', {
    session_id: sid,
    agent_name: sessions.find(s => s.session_id === sid)?.agent_name,
  });
  // 后端 activate_worker + 推 sessions_update + history_replay
  // 前端 key remount（key = sid）
};
```

### 4.3 App.tsx key remount

```tsx
<PipecatAppBase
  key={activeSessionId}  // 切 agent 时改 key -> 重建
  transportType="smallwebrtc"
  connectParams={{ webrtcUrl: '/api/offer' }}
  connectOnMount
>
```

### 4.4 前端改动清单

| 文件 | 改动 |
|---|---|
| `AgentTabs.tsx` | 新建 -- agent 标签栏 |
| `App.tsx` | 加 AgentTabs + key remount |
| `useSessions.ts` | switchSession 发 switch_agent 消息 |
| `index.css` | agent-tabs 样式 |

---

## 5. 风险和待验证点

### 5.1 RTVI + bridged 兼容性（高风险）

主 worker 需要 RTVI（session 管理消息），但 `bridged=()` 时 `enable_rtvi=False`。需要验证：
- 主 worker `bridged=()` + 手动加 RTVI processor 是否可行
- 或主 worker `bridged=None` + agent workers `bridged=()` 是否能通信

### 5.2 VAD/打断跨 bus 是否工作（高风险）

VAD 事件（UserStartedSpeakingFrame）需要从主 pipeline 经过 bus 到 agent worker 的 user_agg。打断（StopFrame）需要从 agent worker 经过 bus 回到主 pipeline 的 TTS。需要实测。

### 5.3 工具调用跨 bus（中风险）

agent worker 的 LLM 调工具（如 get_weather），工具执行结果需要回到 LLM。这些都在 agent worker 内部，应该没问题。但 look_at_camera 的 UserImageRequestFrame 需要到主 pipeline 的 transport，跨 bus 是否工作需验证。

### 5.4 LatencyObserver 兼容性（中风险）

LatencyObserver 依赖 pipeline 内的帧流。主 pipeline 没有 LLM，observer 能否正确测量 STT/LLM/TTS 延迟？可能需要适配。

### 5.5 所有 agent 共用一个 LLM 实例（低风险）

MVP 阶段所有 agent 共用 LLM。不同 agent 只是 system_prompt + tools 不同。LLMContextWorker 支持 `register_function` 在所有 LLM 上注册工具，但这里每个 worker 有自己的 LLM 实例（或共享）。需要确认共享 LLM 实例是否安全（多 worker 并发调用同一 LLM）。

---

## 6. 实施顺序

### Phase 1: 验证可行性（不写业务代码）

1. 写一个最小 demo：主 worker (bridged=()) + 1 个 agent worker (LLMContextWorker, bridged=())
2. 验证：STT 文本能到 agent worker，agent LLM 输出能到 TTS
3. 验证：VAD/打断跨 bus 工作
4. 验证：RTVI 消息处理（主 worker 能收 on_client_message）

### Phase 2: 移植现有功能

1. 把现有 tools（weather/camera/memory）改成 @tool 装饰器
2. 把 system prompt / TTS voice 配置移到 agent worker
3. 把 session 管理保留在主 worker

### Phase 3: 多 agent + 切换

1. 创建 2 个 agent workers
2. switch_agent handler
3. 前端 agent 标签栏
4. key remount 切换

### Phase 4: 后台 agent（后续）

1. 非激活 agent 后台跑任务
2. bus 通信通知主 agent

---

## 7. 改动清单

### 后端

| 文件 | 改动 | 说明 |
|---|---|---|
| `server/agents/base.py` | 新建 | VoiceAgent 基类 |
| `server/agents/doubao.py` | 新建 | 豆包 agent (@tool) |
| `server/agents/deepseek.py` | 新建 | DeepSeek agent (@tool) |
| `server/bot.py` | 大改 | 主 pipeline 去 LLM，加 agent workers |
| `server/tools/builtin/*.py` | 改 | 从 ToolDef 改成 @tool 装饰器 |
| `server/session_manager.py` | 小改 | switch_agent 时关联 agent worker |

### 前端

| 文件 | 改动 |
|---|---|
| `frontend/src/AgentTabs.tsx` | 新建 |
| `frontend/src/App.tsx` | 加 AgentTabs + key remount |
| `frontend/src/useSessions.ts` | switchSession 发 switch_agent |
| `frontend/src/index.css` | agent-tabs 样式 |

---

## 8. 需要先回答的问题

1. **Phase 1 验证优先**：先写最小 demo 验证 bus + LLMContextWorker 是否能跑通语音对话？还是直接全量改造？
2. **工具迁移**：现有 ToolDef + registry 要改成 @tool 装饰器。这意味着 tools/ 框架要重构。要不要保留 ToolDef（用 adapter 桥接到 @tool）？
3. **LLM 共享**：MVP 阶段所有 agent 共用一个 LLM 实例，还是每个 agent 创建自己的 LLM 实例（同一配置）？
