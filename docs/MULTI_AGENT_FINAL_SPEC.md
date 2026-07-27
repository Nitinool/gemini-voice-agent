# 多 Agent 架构实施方案（最终版）

> 基于 pipecat 1.5.0 LLMContextWorker + bus 架构。
> 1 主 Agent（语音）+ 3 Worker（文字），配置改完重启生效。
> Phase 1 已验证：PipelineWorker(bridged=()) + LLMContextWorker(bridged=()) 代码级通过，RTVI 保留。

---

## 1. 架构总览

```
┌─ 主 Worker (PipelineWorker, bridged=(), RTVI=True) ────────────┐
│                                                                 │
│  transport.input -> STT -> TTS -> transport.output              │
│                      ↓     ↑                                    │
│                  bus edge  bus edge                              │
├────────────────────── bus ──────────────────────────────────────┤
│                                                                 │
│  ┌─ 主 Agent (LLMContextWorker, active=True, bridged=()) ───┐  │
│  │  user_agg -> LLM(语音模型) -> assistant_agg                │  │
│  │  context_main (独立 messages + tools)                      │  │
│  │  system_prompt + tts_voice                                 │  │
│  │  @tool: get_weather, look_at_camera, memory_*              │  │
│  └───────────────────────────────────────────────────────────┘  │
│                                                                 │
│  ┌─ Worker1 (LLMContextWorker, active=False, bridged=()) ───┐  │
│  │  user_agg -> LLM(文字模型) -> assistant_agg                │  │
│  │  context_w1 (独立 messages + tools)                       │  │
│  │  system_prompt_w1                                          │  │
│  │  @tool: memory_*                                          │  │
│  └───────────────────────────────────────────────────────────┘  │
│                                                                 │
│  Worker2 (同上，独立 context)                                    │
│  Worker3 (同上，独立 context)                                    │
└─────────────────────────────────────────────────────────────────┘
```

### 关键设计决策

| 决策 | 说明 |
|---|---|
| 主 pipeline 没有 LLM | LLM 在 agent worker 里，通过 bus 通信 |
| 主 Agent 有语音 | STT/TTS 在主 pipeline，主 Agent 的 LLM 输出经 bus 到 TTS |
| Worker 纯文字 | 无 STT/TTS，前端文字输入 -> bus -> Worker LLM -> bus -> 前端显示 |
| 4 个 agent 固定 | 1 主 + 3 Worker，不做动态增删 |
| 配置改完重启 | agents_config.json，启动时读取，改完重启生效 |
| 每个 Agent 独立 context | 独立 messages / tools / system prompt，互不干扰 |
| activate_worker 切换 | 瞬时切换，bus 不断 |

---

## 2. 数据模型

### 2.1 agents_config.json

```json
{
  "agents": [
    {
      "id": "main",
      "name": "豆包",
      "emoji": "🤖",
      "type": "main",
      "llm": {
        "base_url": "https://aihub.cixtech.com/v1",
        "model": "glm-5.2",
        "thinking_disabled": true
      },
      "tts": {
        "provider": "volcengine",
        "voice": "zh_female_vv_uranus_bigtts"
      },
      "system_prompt": "你是字节跳动开发的实时语音交互助手豆包...",
      "tools": ["get_weather", "look_at_camera", "memory_write", "memory_search", "memory_read"]
    },
    {
      "id": "worker1",
      "name": "Worker1",
      "emoji": "🔵",
      "type": "worker",
      "llm": {
        "base_url": "https://aihub.cixtech.com/v1",
        "model": "deepseek-v4-flash",
        "thinking_disabled": true
      },
      "system_prompt": "你是一个任务执行助手，负责帮助用户完成具体任务。",
      "tools": ["memory_write", "memory_search"]
    },
    {
      "id": "worker2",
      "name": "Worker2",
      "emoji": "❤️",
      "type": "worker",
      "llm": {
        "base_url": "https://aihub.cixtech.com/v1",
        "model": "deepseek-v4-flash",
        "thinking_disabled": true
      },
      "system_prompt": "你是一个任务执行助手，负责帮助用户完成具体任务。",
      "tools": []
    },
    {
      "id": "worker3",
      "name": "Worker3",
      "emoji": "🟢",
      "type": "worker",
      "llm": {
        "base_url": "https://aihub.cixtech.com/v1",
        "model": "glm-5.2",
        "thinking_disabled": true
      },
      "system_prompt": "你是一个任务执行助手，负责帮助用户完成具体任务。",
      "tools": []
    }
  ]
}
```

### 2.2 Session 与 Agent 的关系

**一个 session 属于一个 agent**。SessionMeta 已有 `agent_name` / `agent_emoji` / `system_prompt` / `tts_voice` 字段。

切换 agent = 切换 session + activate_worker：
1. 持久化当前 session
2. 加载目标 session 的 messages
3. `activate_worker(target_agent_id)` + 注入 messages
4. 前端 key remount 重建 PipecatAppBase

### 2.3 任务状态

Worker 的任务状态存在内存（不持久化，重启清空）：

```python
@dataclass
class WorkerTask:
    worker_id: str
    task_summary: str       # "制作PPT"
    status: str             # "idle" | "running" | "done" | "error"
    started_at: str
    last_message: str       # Worker 最近一条回复摘要
```

主 worker 维护一个 `dict[worker_id, WorkerTask]`，通过 RTVI server message 推给前端。

---

## 3. 后端实现

### 3.1 文件结构

```
server/
├── bot.py                    # 主入口（大改）
├── agents/
│   ├── __init__.py
│   ├── config.py             # 读 agents_config.json
│   ├── main_agent.py         # 主 Agent（语音，@tool: weather/camera/memory）
│   └── worker_agent.py      # Worker Agent（文字，@tool: memory）
├── memory_store.py           # 不变
├── session_manager.py        # 小改（加 agent_id 关联）
├── tools/
│   └── builtin/
│       ├── weather.py        # 改成 @tool 装饰器风格
│       ├── camera.py         # 改成 @tool 装饰器风格
│       └── memory.py         # 改成 @tool 装饰器风格
├── volcengine_stt.py         # 不变
├── volcengine_tts.py         # 不变
└── latency_observer.py       # 可能需要适配
```

### 3.2 Agent 配置读取（`server/agents/config.py`）

```python
@dataclass
class AgentConfig:
    id: str
    name: str
    emoji: str
    type: str               # "main" | "worker"
    llm_base_url: str
    llm_model: str
    thinking_disabled: bool
    tts_provider: str       # "volcengine" | "deepgram"
    tts_voice: str
    system_prompt: str
    tools: list[str]        # 工具名列表

def load_agents_config() -> list[AgentConfig]:
    """读 data/agents_config.json -> list[AgentConfig]"""
    ...
```

### 3.3 主 Agent（`server/agents/main_agent.py`）

```python
from pipecat.workers.llm import LLMContextWorker, tool
from pipecat.services.llm_service import FunctionCallParams

class MainAgent(LLMContextWorker):
    """主 Agent - 语音对话 + 工具调用.
    
    @tool 方法自动注册到 LLM。
    工具实现复用现有 weather/camera/memory 逻辑。
    """
    
    @tool
    async def get_weather(self, params: FunctionCallParams, city: str):
        """查询指定城市的实时天气."""
        # 复用 _get_weather 逻辑
        ...
    
    @tool
    async def look_at_camera(self, params: FunctionCallParams):
        """查看用户当前的摄像头画面."""
        # 复用 _look_at_camera 逻辑
        ...
    
    @tool
    async def memory_write(self, params: FunctionCallParams, content: str):
        """记住用户的重要信息."""
        ...
    
    @tool
    async def memory_search(self, params: FunctionCallParams, keywords: str):
        """搜索记忆."""
        ...
    
    @tool
    async def memory_read(self, params: FunctionCallParams):
        """读取全部记忆."""
        ...
```

### 3.4 Worker Agent（`server/agents/worker_agent.py`）

```python
class WorkerAgent(LLMContextWorker):
    """Worker Agent - 纯文字任务执行.
    
    无语音，无 camera。可以有 memory 工具。
    """
    
    @tool
    async def memory_write(self, params: FunctionCallParams, content: str):
        """记住任务相关信息."""
        ...
    
    @tool
    async def memory_search(self, params: FunctionCallParams, keywords: str):
        """搜索记忆."""
        ...
```

### 3.5 bot.py 主入口（大改）

```python
async def run_bot(transport, runner_args):
    # 1. 读配置
    configs = load_agents_config()
    main_config = next(c for c in configs if c.type == "main")
    worker_configs = [c for c in configs if c.type == "worker"]
    
    # 2. 创建 LLM 服务（每个 agent 自己的 LLM）
    def make_llm(cfg: AgentConfig) -> OpenAILLMService:
        extra = {}
        if cfg.thinking_disabled:
            extra = {"extra_body": {"thinking": {"type": "disabled"}}}
        return OpenAILLMService(
            api_key=os.environ["LLM_API_KEY"],
            base_url=cfg.llm_base_url,
            settings=OpenAILLMService.Settings(model=cfg.llm_model, extra=extra),
        )
    
    # 3. 创建主 Agent（LLMContextWorker, active=True, bridged=()）
    main_agent = MainAgent(
        main_config.id,
        llm=make_llm(main_config),
        active=True,
        bridged=(),
        context=LLMContext(),
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer(params=VADParams(...))),
    )
    # 初始化 context
    main_agent.context.add_message({"role": "system", "content": main_config.system_prompt})
    
    # 4. 创建 Worker Agents（active=False, bridged=()）
    workers = []
    for cfg in worker_configs:
        worker = WorkerAgent(
            cfg.id,
            llm=make_llm(cfg),
            active=False,
            bridged=(),
            context=LLMContext(),
        )
        worker.context.add_message({"role": "system", "content": cfg.system_prompt})
        workers.append(worker)
    
    # 5. 主 pipeline（没有 LLM！只有 STT + TTS + transport）
    stt = ...  # STT 服务
    tts = ...  # TTS 服务
    pipeline = Pipeline([
        transport.input(),
        stt,
        tts,
        transport.output(),
    ])
    
    main_worker = PipelineWorker(
        pipeline,
        bridged=(),           # 接 bus
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
    )
    
    # 6. RTVI handler 在主 worker 上
    @main_worker.rtvi.event_handler("on_client_message")
    async def on_client_message(rtvi, message):
        msg_type = getattr(message, "type", None)
        msg_data = message.data or {}
        
        if msg_type == "switch_agent":
            agent_id = msg_data["agent_id"]
            # 持久化当前 session
            sm.persist_active()
            # 切 session
            sm.switch_session(msg_data["session_id"])
            # 激活目标 agent
            await main_worker.activate_worker(agent_id, args=LLMWorkerActivationArgs(
                messages=sm.get_messages(),
                run_llm=False,
            ))
            # 换 TTS voice（如果切到主 Agent）
            if agent_id == "main":
                await tts.queue_frame(TTSUpdateSettingsFrame(
                    settings={"voice": main_config.tts_voice}
                ))
            # 推前端
            await _broadcast_sessions_update(main_worker, sm)
            await rtvi.send_server_response(message, {"ok": True})
            return
        
        if msg_type == "send_text_to_agent":
            # 前端给 Worker 发文字消息（不通过 STT）
            agent_id = msg_data["agent_id"]
            text = msg_data["text"]
            # 通过 bus 发文字帧到目标 agent
            await main_worker.activate_worker(agent_id, args=LLMWorkerActivationArgs(
                messages=[{"role": "user", "content": text}],
                run_llm=True,
            ))
            return
        
        # session CRUD + get_config + read_memory 同现有
        ...
    
    # 7. 注册所有 workers
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(main_worker, main_agent, *workers)
    await runner.run()
```

### 3.6 工具迁移（ToolDef -> @tool）

现有工具用 `ToolDef + register`，要改成 `@tool` 装饰器。

**方案**：保留 ToolDef 框架（向后兼容），加一个适配层把 ToolDef 转成 @tool 方法。

或更简单：直接在 agent 类里写 @tool 方法，调用现有工具的 handler 逻辑。工具的执行逻辑（httpx 请求天气、MemoryStore 读写）不变，只是注册方式变了。

### 3.7 VAD/打断跨 bus

Phase 1 验证了代码级创建。实际运行时：
- VAD 事件（UserStartedSpeakingFrame）从主 pipeline 的 STT 经过 bus 到 agent worker 的 user_agg
- 打断（StopFrame）从 agent worker 经过 bus 回到主 pipeline 的 TTS

**这是 Phase 2 运行时验证的关键点。**

---

## 4. 前端实现

### 4.1 页面结构

```
App.tsx
├── 左侧 Sidebar
│   ├── AgentList          (主 Agent + 3 Worker，点击切换)
│   ├── TaskPanel          (任务小方块，3个 Worker 状态)
│   └── SettingsButton     (点击展开 Agent 设置)
├── 右侧 Main Area
│   ├── 主 Agent 模式
│   │   ├── PlasmaBackground
│   │   ├── StatusOverlay
│   │   ├── PersonaKaraokeOverlay
│   │   ├── CameraPreview
│   │   ├── TranscriptOverlay
│   │   └── ControlBar (mic + disconnect + text input)
│   └── Worker 模式
│       ├── WorkerHeader   (任务标题 + 状态)
│       ├── MessageList    (文字对话历史)
│       └── TextInput      (文字输入 + 发送)
└── SettingsDrawer (Agent 配置面板)
```

### 4.2 左侧 Agent 列表（`AgentList.tsx`）

```tsx
<div className="agent-list">
  {/* 主 Agent */}
  <div className="agent-item main active" onClick={switchToMain}>
    <span className="agent-emoji">🤖</span>
    <div className="agent-info">
      <span className="agent-name">豆包</span>
      <span className="agent-type">主聊天 🎤</span>
    </div>
  </div>
  
  {/* 分隔线 */}
  <div className="agent-divider">Workers</div>
  
  {/* Workers */}
  {workers.map(w => (
    <div className="agent-item worker" onClick={() => switchToWorker(w.id)}>
      <span className="agent-emoji">{w.emoji}</span>
      <div className="agent-info">
        <span className="agent-name">{w.name}</span>
        <span className="agent-task">
          {w.task ? w.task.summary : "闲置"} {w.statusIcon}
        </span>
      </div>
    </div>
  ))}
</div>
```

### 4.3 任务小方块（`TaskPanel.tsx`）

```tsx
<div className="task-panel">
  {workers.map(w => (
    <div className="task-card" onClick={() => switchToWorker(w.id)}>
      <span className={`task-status ${w.status}`}>
        {w.status === "running" && "⏳"}
        {w.status === "done" && "✓"}
        {w.status === "idle" && "○"}
      </span>
      <span className="task-name">{w.name}</span>
    </div>
  ))}
</div>
```

### 4.4 主 Agent 模式（语音）

现有 `App.tsx` 的 plasma + StatusOverlay + KaraokeOverlay + CameraPreview + ControlBar 不变。

### 4.5 Worker 模式（文字）

新建 `WorkerChat.tsx`：

```tsx
function WorkerChat({ workerId }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  
  // 发送文字消息给 Worker
  const send = async () => {
    if (!input.trim()) return;
    // 通过 RTVI 发到后端
    await client.sendClientRequest("send_text_to_agent", {
      agent_id: workerId,
      text: input,
    });
    setInput("");
  };
  
  // 接收 Worker 回复（通过 RTVI server message 或 conversation events）
  
  return (
    <div className="worker-chat">
      <div className="worker-header">
        <span>{worker.emoji} {worker.name}</span>
        <span className="worker-status">{worker.status}</span>
        <button onClick={switchToMain}>← 返回主聊天</button>
      </div>
      <div className="worker-messages">
        {messages.map(m => <MessageBubble {...m} />)}
      </div>
      <div className="worker-input">
        <input value={input} onChange={e => setInput(e.target.value)}
               onKeyDown={e => e.key === "Enter" && send()} />
        <button onClick={send}>发送</button>
      </div>
    </div>
  );
}
```

### 4.6 Agent 设置面板（`AgentSettings.tsx`）

在 SettingsDrawer 里新增一个 tab "Agents"：

```tsx
function AgentSettings() {
  const [agents, setAgents] = useState([]);
  const [editingId, setEditingId] = useState("main");
  
  // 读配置
  useEffect(() => {
    client.sendClientRequest("get_agents_config", {}).then(resp => {
      setAgents(resp.agents);
    });
  }, []);
  
  // 保存配置
  const save = async () => {
    await client.sendClientRequest("save_agents_config", { agents });
    alert("配置已保存，重启生效");
  };
  
  return (
    <div>
      <select value={editingId} onChange={e => setEditingId(e.target.value)}>
        {agents.map(a => <option value={a.id}>{a.emoji} {a.name}</option>)}
      </select>
      
      {/* 编辑表单：名称/emoji/类型/模型/思考/语音/角色/工具 */}
      <AgentEditForm agent={agents.find(a => a.id === editingId)} onChange={...} />
      
      <button onClick={save}>保存配置</button>
      <p>⚠️ 修改后需重启生效</p>
    </div>
  );
}
```

### 4.7 切换逻辑

```typescript
// useAgents.ts
function useAgents() {
  const [activeAgentId, setActiveAgentId] = useState("main");
  const [activeMode, setActiveMode] = useState<"voice" | "text">("voice");
  
  const switchToMain = () => {
    // key remount 到主 Agent 的 session
    setActiveAgentId("main");
    setActiveMode("voice");
    // PipecatAppBase key=main_session_id -> 重建
  };
  
  const switchToWorker = (workerId: string) => {
    setActiveAgentId(workerId);
    setActiveMode("text");
    // 不需要 remount PipecatAppBase（Worker 不用语音）
    // 但需要断开主 Agent 的语音？或保持 WebRTC 连接？
  };
  
  return { activeAgentId, activeMode, switchToMain, switchToWorker };
}
```

### 4.8 前端切换的 WebRTC 问题

**主 Agent -> Worker**：
- 主 Agent 的 PipecatAppBase 仍连接着 WebRTC（语音管道在跑）
- 切到 Worker 时，右侧 UI 从语音界面换成文字界面
- WebRTC 连接保持（不断），但 STT/TTS 帧流到主 Agent（不在用）
- Worker 的文字消息走 RTVI `send_text_to_agent` -> bus -> Worker LLM -> bus -> RTVI server message -> 前端显示

**Worker -> 主 Agent**：
- 右侧 UI 从文字换回语音
- STT/TTS 恢复工作
- 不需要 remount

**关键**：主 Agent 和 Worker 切换不需要 remount。只有主 Agent 之间的 session 切换才需要 remount（清 jotai）。Worker 的消息不走 jotai（走自定义 RTVI 消息），不受 jotai 清空限制。

---

## 5. 数据流

### 5.1 主 Agent 语音对话

```
用户说话 -> STT -> TranscriptionFrame -> bus -> 主 Agent Worker
  -> user_agg 加进 context -> LLM 推理
  -> TextFrame -> assistant_agg -> bus
  -> 主 pipeline TTS -> transport.output -> 扬声器
```

### 5.2 Worker 文字对话

```
用户在 Worker 界面打字 -> 前端 send_text_to_agent RTVI 消息
  -> 主 worker on_client_message handler
  -> activate_worker("worker1") + 注入 user 消息
  -> Worker1 LLM 推理
  -> TextFrame -> bus -> 主 worker
  -> 主 worker 推 RTVI server message {type:"agent_message", agent_id, text}
  -> 前端显示
```

### 5.3 切换 Agent

```
用户点击 Worker1 标签
  -> 前端发 switch_agent RTVI 消息 {agent_id: "worker1", session_id: "..."}
  -> 主 worker handler:
     1. sm.persist_active()
     2. sm.switch_session(session_id)
     3. main_worker.activate_worker("worker1", messages=session_messages)
     4. 推 sessions_update + history_replay
  -> 前端切到 Worker 文字界面
```

### 5.4 Worker 任务状态

```
Worker1 LLM 生成回复时
  -> 主 worker 推 RTVI server message:
     {type: "task_update", worker_id: "worker1", 
      status: "running", last_message: "正在整理大纲..."}
  -> 前端更新任务小方块 + Worker 列表状态

Worker1 任务完成
  -> 主 worker 推:
     {type: "task_update", worker_id: "worker1", status: "done"}
  -> 前端更新状态为 ✓
```

---

## 6. 实施阶段

### Phase 2: 运行时验证（先做这个）

1. 写最小 bot：主 worker (bridged) + 1 个 MainAgent (LLMContextWorker, bridged, active)
2. 主 pipeline = [STT, TTS, transport.output]（无 LLM）
3. 验证：说话 -> STT -> bus -> MainAgent LLM -> bus -> TTS -> 听到回复
4. 验证：VAD 打断跨 bus
5. 验证：RTVI on_client_message 正常

### Phase 3: Worker 文字交互

1. 加 1 个 WorkerAgent (LLMContextWorker, active=False)
2. send_text_to_agent RTVI handler
3. 前端 Worker 文字界面（消息列表 + 输入框）
4. 验证：文字发到 Worker -> LLM 回复 -> 前端显示

### Phase 4: 多 Agent + 切换 + 任务面板

1. 4 个 agent（1 主 + 3 Worker）
2. switch_agent handler
3. 前端 Agent 列表 + 任务小方块
4. 切换时 session 持久化 + 加载

### Phase 5: Agent 设置面板

1. get_agents_config / save_agents_config RTVI handler
2. 前端 Agent 设置表单
3. 保存 -> 重启生效

---

## 7. 改动清单

### 后端

| 文件 | 改动 | 阶段 |
|---|---|---|
| `server/agents/config.py` | 新建 - 读 agents_config.json | Phase 2 |
| `server/agents/main_agent.py` | 新建 - MainAgent(LLMContextWorker) | Phase 2 |
| `server/agents/worker_agent.py` | 新建 - WorkerAgent(LLMContextWorker) | Phase 3 |
| `server/bot.py` | 大改 - 主 pipeline 去 LLM + agent workers | Phase 2 |
| `server/tools/builtin/*.py` | 改 - @tool 装饰器风格 | Phase 2 |
| `server/session_manager.py` | 小改 - 加 agent_id 关联 | Phase 4 |

### 前端

| 文件 | 改动 | 阶段 |
|---|---|---|
| `frontend/src/AgentList.tsx` | 新建 - Agent 列表 | Phase 4 |
| `frontend/src/TaskPanel.tsx` | 新建 - 任务小方块 | Phase 4 |
| `frontend/src/WorkerChat.tsx` | 新建 - Worker 文字对话 | Phase 3 |
| `frontend/src/AgentSettings.tsx` | 新建 - Agent 配置面板 | Phase 5 |
| `frontend/src/App.tsx` | 改 - 两种模式切换 | Phase 3 |
| `frontend/src/useAgents.ts` | 新建 - Agent 状态管理 | Phase 3 |

---

## 8. 待验证风险

| 风险 | 阶段 | 说明 |
|---|---|---|
| RTVI + bridged | ✅ Phase 1 已验证 | PipelineWorker(bridged=()) RTVI 保留 |
| VAD/打断跨 bus | Phase 2 | 运行时验证帧跨 bus |
| 工具调用跨 bus | Phase 2 | look_at_camera 的 image request 跨 bus |
| Worker 文字消息 | Phase 3 | send_text_to_agent 经 bus 到 Worker |
| 前端模式切换 | Phase 3 | 语音 UI <-> 文字 UI 切换 |
| LatencyObserver | Phase 2 | 主 pipeline 无 LLM 时的延迟测量 |
