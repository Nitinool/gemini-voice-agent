# 多 Agent 混合架构方案

> 主 pipeline 单 pipeline 语音 + 后台 LLMWorker 文字 worker。
> 主 agent 切换 = 换 model + context + TTS voice（不换 pipeline，WebRTC 不断）。
> 后台 worker 独立跑任务，经 bus 通信。

---

## 1. 架构总览

```
┌─ 主 Pipeline（PipelineWorker，语音，标准架构）──────────────────────┐
│                                                                      │
│  transport.input -> stt -> user_agg -> llm -> tts -> transport.output -> assistant_agg
│                       ↑                ↑      ↑
│                   VAD 在这里      换 model  换 voice
│                                  (LLMUpdateSettingsFrame / TTSUpdateSettingsFrame)
│                                                                      │
│  context_main: SessionManager 管，切 agent 时 set_messages 换        │
│  @tool: weather / camera / memory 直接注册在 llm service 上          │
│  RTVI observer 在这里 -> conversation 事件到前端 ✅                  │
├──────────────────── bus ─────────────────────────────────────────────┤
│                                                                      │
│  ┌─ worker1 (LLMWorker, bridged=()) ──┐  后台文字任务                │
│  │  LLM + @tool(memory)               │  独立 context                │
│  └─────────────────────────────────────┘                             │
│  ┌─ worker2 (LLMWorker, bridged=()) ──┐                              │
│  └─────────────────────────────────────┘                             │
│  ┌─ worker3 (LLMWorker, bridged=()) ──┐                              │
│  └─────────────────────────────────────┘                             │
└──────────────────────────────────────────────────────────────────────┘
```

### 核心设计决策

| 决策 | 说明 |
|---|---|
| 主 pipeline 有 LLM + TTS | 标准 `stt -> user_agg -> llm -> tts -> transport.output -> assistant_agg`，conversation 事件全在一个 pipeline |
| 切 agent = 换配置 | `LLMUpdateSettingsFrame`（换 model）+ `TTSUpdateSettingsFrame`（换 voice）+ SessionManager 换 context |
| 后台 worker 纯文字 | `LLMWorker(bridged=())`，无 TTS，在 bus 上独立跑 |
| 不用 activate_worker 切语音 | activate_worker 只用于后台任务派发，不用于语音切换 |
| 共享 LLM service | 主 agent 只有一个 `OpenAILLMService`，切 agent 时换 model（同一 base_url） |

---

## 2. 数据流

### 2.1 语音对话（主 agent）

```
用户说话 -> transport.input -> STT -> TranscriptionFrame
  -> user_agg（加进 context）-> LLM 推理
  -> LLMTextFrame -> TTS（生成音频）-> TTSTextFrame
  -> transport.output（音频给用户）
  -> assistant_agg（TTSTextFrame 进 context）
  [RTVI observer 全程看到 -> 前端显示文字 ✅]
```

### 2.2 切换 agent

```
前端发 switch_agent RTVI
  -> 后端：
     1. persist 当前 session
     2. target_sm = agent_sm_by_id[target]
     3. sm.context.set_messages(target_sm 的 messages)  ← 换 context
     4. LLMUpdateSettingsFrame(model=target_cfg.model)   ← 换 model
     5. TTSUpdateSettingsFrame(voice=target_cfg.voice)   ← 换 voice
     6. broadcast sessions_update + history_replay
  -> 前端 reload（清 jotai），SessionActivator 连上后发 switch_agent
```

### 2.3 后台 worker 干活

```
前端发 send_text_to_agent RTVI（或主 agent 自动派发）
  -> activate_worker("worker1", args=LLMWorkerActivationArgs(messages=[...], run_llm=True))
  -> worker1 LLM 推理（文字，不发声）
  -> worker1 回复通过 bus 发 RTVIServerMessageFrame 给主 pipeline
  -> 主 pipeline RTVI 推给前端显示
```

---

## 3. 文件改动

### 3.1 `server/bot.py`（大改）

```python
async def run_bot(transport, runner_args):
    # 1. 读配置
    configs = load_agents_config(...)
    main_cfg = next(c for c in configs if c.type == "main")
    worker_cfgs = [c for c in configs if c.type == "worker"]

    # 2. MemoryStore + skills
    memory_store = MemoryStore(...)
    load_skills()
    skill_contents = get_active_skill_contents()

    # 3. 共享 LLM（主 agent 用，切 agent 时换 model）
    main_llm = make_llm(main_cfg)  # OpenAILLMService

    # 4. 注册 @tool 到 main_llm（weather / camera / memory）
    register_main_tools(main_llm, memory_store)

    # 5. 共享 TTS（主 agent 用，切 agent 时换 voice）
    main_tts = make_tts(main_cfg)

    # 6. 每个 agent 一个 SessionManager + LLMContext
    #    主 agent 的 context 给主 pipeline 用
    #    worker 的 context 给 worker 自己用
    agent_sm_by_id = {}
    agent_context_by_id = {}  # LLMContext per agent
    for cfg in configs:
        prompt = build_prompt(cfg, skill_contents, memory_store)
        ctx = LLMContext()
        ctx.add_message({"role": "system", "content": prompt})
        agent_context_by_id[cfg.id] = ctx
        agent_sm_by_id[cfg.id] = SessionManager(
            ctx, system_prompt=prompt,
            data_dir=.../sessions/cfg.id,
            agent_id=cfg.id, agent_name=cfg.name, ...
        )

    # 7. 主 pipeline 的 context aggregator（用主 agent 的 context）
    main_context = agent_context_by_id[main_cfg.id]
    aggregators = LLMContextAggregatorPair(
        main_context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer(...)),
    )

    # 8. STT（带 OutputAudioRawFrame 过滤，防 TTS 回声）
    stt = FilteredSTT(...)  # 跳过 OutputAudioRawFrame

    # 9. 主 pipeline（标准架构，有 LLM + TTS）
    pipeline = Pipeline([
        transport.input(),
        stt,
        aggregators.user(),
        main_llm,
        main_tts,
        transport.output(),
        aggregators.assistant(),
    ])
    main_worker = PipelineWorker(pipeline, bridged=(), ...)  # bridged 接 bus 跟 worker 通信

    # 10. 后台 worker（LLMWorker, bridged=(), 无 TTS）
    workers = []
    for cfg in worker_cfgs:
        worker_llm = make_llm(cfg)
        worker = WorkerAgent(cfg.id, llm=worker_llm, system_prompt=..., active=False)
        workers.append(worker)

    # 11. RTVI handler
    @main_worker.rtvi.event_handler("on_client_message")
    async def on_client_message(rtvi, message):
        if msg_type == "switch_agent":
            # 换 context + model + voice（不 activate_worker）
            target_cfg = agent_by_id[agent_id]
            target_sm = agent_sm_by_id[agent_id]
            active_sm().persist_active()
            # 换 context：把目标 agent 的 messages 设到主 pipeline 的 aggregator
            main_context.set_messages(target_sm.context.messages)
            # 换 model
            await main_llm.queue_frame(LLMUpdateSettingsFrame(
                settings={"model": target_cfg.llm_model}
            ))
            # 换 voice
            await main_tts.queue_frame(TTSUpdateSettingsFrame(
                settings={"voice": target_cfg.tts_voice}
            ))
            state["agent_id"] = agent_id
            await broadcast_sessions()
            ...

        if msg_type == "send_text_to_agent":
            # 给后台 worker 发文字任务（activate_worker + run_llm）
            await main_worker.activate_worker(agent_id, args=LLMWorkerActivationArgs(
                messages=[{"role": "user", "content": text}],
                run_llm=True,
            ))

    # 12. 注册所有 workers
    runner = WorkerRunner(...)
    await runner.add_workers(main_worker, *workers)
    await runner.run()
```

### 3.2 `server/agents/main_agent.py`（改成工具注册函数）

不再是 worker 类。改成 `register_main_tools(llm, memory_store)` 函数，把 weather / camera / memory 注册到 LLM service 上。

用 `FunctionSchema` + `llm.register_tool()` 注册（或用 `@tool` 装饰器 + 临时 LLMWorker 提取）。

### 3.3 `server/agents/worker_agent.py`（保留，小改）

继续 `LLMWorker(bridged=())`，文字 worker，@tool(memory)。去掉 TTS 相关。

### 3.4 `server/agents/config.py`（不变）

`make_llm` / `make_tts` 不变。

### 3.5 前端（基本不变）

- `useAgents.ts` `switchAgent`：仍走 URL reload（清 jotai）
- `SessionActivator.tsx`：连上后发 `switch_agent`
- 其余不变

---

## 4. 关键技术点

### 4.1 LLM model 切换

`LLMUpdateSettingsFrame(settings={"model": "deepseek-v4-flash"})` -> 主 pipeline 的 `OpenAILLMService` 更新 model。

所有 agent 同一个 base_url（aihub.cixtech.com），只是 model 不同，所以不用换 base_url。

### 4.2 context 切换

主 pipeline 用一个 `LLMContext`（`main_context`）。切 agent 时 `main_context.set_messages(target_sm.context.messages)`。

SessionManager 管每个 agent 的 session 持久化。切 agent = 切 session = `set_messages`。

### 4.3 STT 防回声

主 pipeline 的 STT 用 `_FilteredSTT`，跳过 `OutputAudioRawFrame`（TTS 音频），只转写 `InputAudioRawFrame`（麦克风）。

### 4.4 后台 worker 通信

worker 是 `LLMWorker(bridged=())`，在 bus 上。主 agent 用 `activate_worker(worker_id, args=LLMWorkerActivationArgs(messages, run_llm))` 给 worker 派任务。worker 回复通过 bus 发 `RTVIServerMessageFrame` 到前端。

---

## 5. 跟当前代码的差异

| | 当前（纯 bus，坏了） | 新方案（混合） |
|---|---|---|
| 主 agent LLM | 在 agent worker 里 | 在主 pipeline 里 ✅ |
| 主 agent TTS | 在 agent worker 里 | 在主 pipeline 里 ✅ |
| conversation 事件 | 被 assistant_agg 吃掉 ❌ | 全在主 pipeline ✅ |
| 切 agent | activate_worker（语音坏） | 换 model+context+voice ✅ |
| 后台 worker | 有 | 有 ✅ |
| STT echo | 有（已过滤） | 无（过滤保留）✅ |

---

## 6. 实施步骤

1. 改 `agents/main_agent.py`：改成 `register_main_tools()` 函数
2. 改 `agents/worker_agent.py`：去掉 TTS，保留 `LLMWorker(bridged=())`
3. 改 `bot.py`：主 pipeline 加 LLM+TTS，`switch_agent` 改成换配置
4. 验证 API：`LLMUpdateSettingsFrame` / `llm.register_tool` / `FunctionSchema`
5. 测试：语音对话 + 切 agent + 后台 worker
