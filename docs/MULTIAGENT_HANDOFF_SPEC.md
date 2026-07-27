# 多 Agent Handoff 改造 Spec（会话隔离 + 语音切 Agent）

> 基于 pipecat 1.6.0 官方 `LLMWorker` + `activate_worker` handoff 架构。
> 验证脚本 `scripts/test_gemini_handoff.py` 已确认 1.6.0 上 Gemini Live handoff 不再 1007（issue #4926 已修），handoff ~440ms 瞬时切换，各 agent 独立 Gemini session + 独立 LLMContext，天然隔离。

## 目标

1. **会话隔离**：每个 agent 独立 `LLMContext` + 独立 Gemini Live session，切 agent 不再污染 context。
2. **语音切 agent**：用户喊"豆包"/"小爱同学"等唤醒词，瞬时切换到对应 agent。
3. **会话管理**：每个 agent 自己的 `SessionManager`，切 agent = 切 SM + 切 Gemini session（handoff 自动管）。
4. **前端无感**：RTVI 通信仍走 main worker，前端协议不变（`sessions_update`/`history_replay`/`bot-output` 等）。

## 架构

```
WorkerRunner
├── main worker (PipelineWorker, enable_rtvi=True, bridged=None)
│   pipeline: transport.input() -> user_agg(主ctx) -> BusBridge -> transport.output()
│             + RTVIProcessor（前端通信）+ S2SBotOutputObserver（BotOutput桥接）
│   不含 LLM/TTS（s2s 在 agent worker 里）
│
├── agent doubao (LLMWorker, bridged=(), active=True)
│   pipeline: user_agg(ctx_db) -> GeminiLiveLLMService_db -> assistant_agg(ctx_db)
│   @tool: get_weather/memory/file/delegate_task/transfer_to_agent
│
└── agent xiaoai (LLMWorker, bridged=(), active=False)
    pipeline: user_agg(ctx_xa) -> GeminiLiveLLMService_xa -> assistant_agg(ctx_xa)
    @tool: memory/delegate_task/transfer_to_agent
```

**帧流**：
- 用户音频/文字 -> transport -> main 的 user_agg -> BusBridge -> bus -> active agent 的 user_agg -> Gemini Live
- Gemini 回应 -> agent 的 assistant_agg -> bus -> main 的 transport.output + observer（BotOutput）
- `transfer_to_agent` tool -> `activate_worker(target, deactivate_self=True)` -> 旧 agent disconnect，新 agent connect + seed

## 关键设计决策

### D1：main worker 的 aggregator 用一个"主 context"，不存对话
main worker 仍需 `LLMContextAggregatorPair`（realtime_service_mode=True）绑一个 `main_ctx`，但 **`main_ctx` 不存对话历史**（每个 agent 有自己的 ctx）。它的作用：
- user_agg：把 user 转写/文字经 bus 转发给 active agent（bus 传帧，不传 context）
- assistant_agg：接收 bus 传来的 `LLMTextFrame`/`FunctionCallResultFrame`，转成 `BotOutput`（经 observer）+ transport 输出

**问题**：assistant_agg 收到 `FunctionCallResultFrame` 时要写回 context 触发 `send_tool_response`，但工具调用发生在 agent worker（agent 的 aggregator 已处理）。main 的 assistant_agg 会不会重复处理？**待实测**：bus 是否把 `FunctionCallResultFrame` 传到 main。若重复，main 的 aggregator 用 `ignored_sources` 或不绑 context。

### D2：会话管理改造
每个 agent 一个 `SessionManager`（已有 `agent_sm_by_id`）。切 agent（handoff）时：
- 旧 agent 的 SM 持久化当前会话（`persist_active`）
- 新 agent 的 SM 激活目标会话，把消息 seed 给新 Gemini session（handoff 的 `LLMWorkerActivationArgs(messages=...)` 或 `on_activated` 里从 SM 取历史 seed）

**切会话（同 agent 内）**：不走 handoff，仍走 `switch_session` -> 换 SM 的 active session -> 给当前 agent 的 Gemini session 发新 history seed。但 3.1 的 `send_client_content` 中途不触发--**待解决**：可能需要 reconnect 当前 agent 的 Gemini session（`_disconnect` + `_connect` + seed 新历史）。

### D3：语音唤醒切 agent（方式 1：LLM tool）
每个 agent 的 system_instruction 里加规则："用户喊[另一个 agent 名]就调 `transfer_to_agent`"。LLM 自己识别唤醒词并切换。
- 优点：零额外代码，LLM 语义理解，能处理"我想找小爱"等变体
- 缺点：依赖 LLM 决策，偶尔可能不切；唤醒词占用一轮对话
- **采用此方式**（方式 2 的 processor 拦截转写更复杂，且与 LLM 决策可能冲突，暂不实现）

### D4：S2SBotOutputObserver 挂 main worker
observer 监听 `LLMTextFrame`（bus 从 active agent 传来）+ `TranscriptionFrame`/`InputTextRawFrame`（main 的 user_agg）。挂在 main_worker（`main_worker.add_observer(...)`），与当前一致。
- **待实测**：bus 注入 main 的 `LLMTextFrame` 是否触发 observer 的 `on_push_frame`。

### D5：delegate_task 的 push_result
`push_result` 仍用 `InputTextRawFrame`（-> `send_realtime_input`）触发当前 active agent 念结果。但 handoff 后 active agent 变了，`push_result` 要发给**当前 active 的 agent**（经 main 的 BusBridge -> bus -> active agent）。`main_worker.queue_frame(InputTextRawFrame)` 会走 main pipeline -> bridge -> bus -> active agent，正确。

## 文件改动

### `server/bot.py`（重写 run_bot 主体）
- 删除：单 `main_service` + 单 `main_context` + `_switch_to_agent` 的 context swap 逻辑
- 新增：
  - `main_ctx = LLMContext()`（主 context，不存历史）
  - main worker：`Pipeline([transport.input(), main_agg.user(), BusBridgeProcessor(...), transport.output(), main_agg.assistant()])`，`enable_rtvi=True`
  - 每个 agent：`LLMWorker` 子类（doubao/xiaoai），`bridged=()`，pipeline 含各自 `GeminiLiveLLMService` + `LLMContextAggregatorPair(agent_ctx, realtime_service_mode=True)`
  - agent 子类里定义 `@tool transfer_to_agent` + 各自的工具集
  - `register_main_tools` 改成在 agent 子类的 `build_tools` 或 `__init__` 里注册
  - `on_client_connected`：`main.activate_worker(first_agent)` 激活首个 agent
  - `switch_agent` RTVI handler：调 `main.activate_worker(target, deactivate_self=False)`（main 不 deactivate，agent 间切换）-- 但 `activate_worker` 是 worker 的方法，main 调 `main.activate_worker("xiaoai")` 激活 xiaoai agent
  - `switch_session`/`new_session`：仍操作当前 agent 的 SM，但切会话后要重新 seed Gemini（见 D2 待解决）
  - `S2SBotOutputObserver` 仍挂 main_worker
  - `push_result` 仍 `main_worker.queue_frame(InputTextRawFrame)`

### `server/agents/main_agent.py`
- `register_main_tools` 拆分：按 agent 工具集注册（doubao 8 工具，xiaoai 子集）
- 或改成 agent 子类的 `@tool` 方法（LLMWorker 范式）

### `server/session_manager.py`
- 基本不变。每个 agent 一个 SM（已有）。
- `_switch_to_agent` 的 context swap 逻辑删除（handoff 自动管）。

### `frontend/`
- **不改**。前端协议（`switch_agent`/`sessions_update`/`history_replay`/`bot-output`）不变。
- `useAgents.switchAgent` 仍走 reload + `?agent=`，SessionActivator 仍发 `switch_agent` RTVI -> 后端 `activate_worker`。

## 待实测/风险点

1. **main 的 assistant_agg 会不会重复处理工具结果**（D1）：bus 是否传 `FunctionCallResultFrame` 到 main。若重复，main_agg 不绑 context 或用 `ignored_sources`。
2. **同 agent 内切会话如何 seed Gemini**（D2）：3.1 `send_client_content` 中途不触发。可能要 reconnect 当前 agent（`llm._disconnect()` + `_connect()` + seed 新历史）。或接受"切会话=切 agent"（reload 触发 handoff）。
3. **observer 能否看到 bus 注入的 LLMTextFrame**（D4）：若不能，BotOutput 桥接失效，需把 observer 挂到 agent worker 或改用其它机制。
4. **handoff 时 history_replay 时序**：handoff 后新 agent 激活，要推 `history_replay`（新 agent 的历史）给前端。在 `on_activated` 钩子里推？
5. **多 agent 的工具调用结果回传**：agent 的 aggregator 绑 agent_ctx，工具结果写回 agent_ctx + `send_tool_response`。这条链 demo 没测，要实测。

## 实施步骤

1. **先实测风险点 1/3/5**：在 demo 基础上加 aggregator + 工具 + observer，跑一次工具调用 + handoff，确认 BotOutput 和工具结果回传正常。
2. 改造 `bot.py`：main + 2 agent worker。
3. 改造 `main_agent.py`：工具按 agent 分配。
4. 实测风险点 2/4：切会话 + handoff 后历史回放。
5. 前端联调（应无改动）。
6. 清理 demo 文件。

## 不在本次范围

- `look_at_camera`（无 vision processor，仍挂起）
- `agents_config.json` 字段冗余清理
- `delegate_task` 结果回念的 3.1 兼容（`push_result` 已改，handoff 后仍适用）
