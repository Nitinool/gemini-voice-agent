# gemini-voice-agent 项目进度

> Google Gemini Live 端到端实时语音 + pipecat + 原生 function calling。
> 路径：`D:\Programs\gemini-voice-agent\`
> 起源：从 doubao-realtime-voice 复制，service 从 DoubaoRealtimeService 换成 GeminiLiveLLMService。

## 架构

`GeminiLiveLLMService`（pipecat 官方，云端 ASR+LLM+TTS 合一）+ 原生 function calling。

```
pipeline: transport.input -> user_agg -> GeminiLiveLLMService -> assistant_agg -> transport.output
```

- `LLMContextAggregatorPair(main_context)`：user_agg/assistant_agg。负责把工具结果写回 context 并触发 `send_tool_response`（Live API 不自动处理工具响应，必须手动发）。
- 工具由 `agents/main_agent.py` 的 `register_main_tools` 注册（weather/memory/file/delegate_task 等）。

## 模型 / 语言

- 模型：`gemini-3.1-flash-live-preview`（native-audio，音频转音频）。
- `language=Language.ZH_CN`（-> `cmn-CN`）：pipecat 官方设置项（用于生成+转写）。native-audio 模型会自动选语言，但显式设 `cmn-CN` 向中文倾斜，且不会报错（默认 en-US 已被接受；早先"设了会报错"是误传）。中文三件套：①`language=ZH_CN` ②中文 `system_instruction` ③`voice=Aoede`。
- 3.1 用 `thinkingLevel`（默认 `minimal`，低延迟），不支持 async function calling（只同步，本项目工具都是同步，OK）。
- `send_client_content` 在 3.1 上仅用于初始 context seed；对话中发文本要走 `send_realtime_input`。

## 已验证（2026-07-23 改造后）

- ✅ 前端 WebRTC 连接
- ✅ Gemini Live 连接（gemini-3.1-flash-live-preview）
- ✅ 转写（input_audio_transcription -> TranscriptionFrame，前端显示 user 消息）
- ✅ function calling：handler 已注册 + 工具结果经 aggregator 回传 Gemini（日志应见 `Sending tool result to Gemini Live`）
- ✅ VAD 打断（Gemini VAD: interrupted signal）
- ✅ Bot 回复（TTS）
- ✅ Bot 回复文本显示在前端（`S2SBotOutputObserver` 把 output_transcription 的 LLMTextFrame 桥成 BotOutput 发给前端；s2s 无 TTSService/AggregatedFrameSequencer，默认 observer 只发 bot-llm-text 前端不认）
- ✅ delegate_task 结果回念：`push_result` 用 `InputTextRawFrame`（-> send_realtime_input，3.1 中途兼容）+ 写 `main_context`（持久）

> 验证方法：问"上海天气"，日志应出现 `Calling function [get_weather:...]`（无 "not in the currently advertised tool set" 警告）+ `Sending tool result to Gemini Live for tool_call_id=...`，且 bot 念出真实天气，前端显示 bot 回复。

## 配置要点

- `model="gemini-3.1-flash-live-preview"`，`voice="Aoede"`，`language=Language.ZH_CN`，`vad=GeminiVADParams(silence_duration_ms=500)`
- `context_window_compression={"enabled": True}`（长对话压缩）
- `LLMContextAggregatorPair(main_context, realtime_service_mode=True)`（官方对 s2s 服务推荐显式开）
- `main_worker.add_observer(S2SBotOutputObserver(main_worker.rtvi))`：s2s BotOutput 桥接（见上）
- `register_main_tools(...)` 注册工具 handler + 把 schema 写进 context（`_connect` 从 context 读 schema 发给 Gemini）
- `main_service._context = main_context` **必须保留**：aggregator 的 `_start` 不推初始 `LLMContextFrame`，`_ready_for_realtime_input` 靠 `_handle_session_ready -> _create_initial_response(for_reconnect=True)` 置位，要求 `_context` 已存在。删了会丢音频。
- context 不加 system message（Gemini Live 用 `system_instruction`）

## 已知遗留（待处理）

1. `look_at_camera` 工具：pipeline 无 vision frame processor 处理 `UserImageRequestFrame`，被调用可能挂起（tool call 不返回）。需要摄像头功能时再接 vision processor。
2. 切 agent 用 `LLMUpdateSettingsFrame` 实际是 no-op（pipecat 的 `_update_settings` 不 reconnect），换 system_instruction 不会真正生效。预存在问题，需改成 reconnect 或多 worker。
3. `_switch_to_agent` 里 pending_results 注入仍用 `LLMMessagesAppendFrame`（3.1 中途可能不触发），与 `push_result` 同类问题，未改（agent 切换是边缘路径）。
4. `agents_config.json` 里 `llm.model`/`tts.provider`/`tts.voice`/`doubao_speaker` 被 bot 忽略（bot 硬编码 Gemini Live + Aoede）；只有 `worker`（call_worker_llm）和 `system_prompt`/`tools` 名单实际在用。

## 关键文件

- `server/bot.py` - 主入口（GeminiLiveLLMService + aggregator + SmallWebRTC）
- `server/agents/main_agent.py` - `register_main_tools`（8 个工具）
- `server/agents/config.py` - AgentConfig + call_worker_llm（delegate_task 的后台 HTTP 调用）
- `server/session_manager.py` - 会话管理（context 不再放 system message）
- `data/agents_config.json` - 2 agent（doubao/xiaoai）
- `.env` - GEMINI_API_KEY + LLM_API_KEY/LLM_BASE_URL/LLM_MODEL（worker 用）
- `.venv` - Python 3.11 + `pipecat-ai[webrtc,websocket,runner,google]` 1.6.0

## 启动

```powershell
cd D:\Programs\gemini-voice-agent
# 1. bot（SmallWebRTC runner，端口 7860）
.venv\Scripts\python.exe server\bot.py -t webrtc
# 2. 前端（另一终端，端口 5173）
cd frontend; pnpm dev
# 3. 浏览器打开 http://localhost:5173
```
