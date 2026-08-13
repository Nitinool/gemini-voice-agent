# Gemini Live Voice

基于 [pipecat](https://github.com/pipecat-ai/pipecat) + Google Gemini Live 的端到端实时语音 agent，支持**原生 function calling**。

## 架构

```
pipeline: SmallWebRTCInputTransport -> ChineseGeminiLiveLLMService -> SmallWebRTCOutputTransport
```

- **ChineseGeminiLiveLLMService**：继承 `GeminiLiveLLMService`，覆盖 `_push_output_transcription_text_frames` 设 `includes_inter_frame_spaces=False`（中文不需要词间空格）
- **原生 function calling**：`tools=[get_weather]` 参数传给 Gemini，Gemini 自主决定调用（不需要标记解析，TTS 不念标记）
- **VAD**：GeminiVADParams（云端 VAD，interrupted signal）
- **voice**：Aoede（多语言友好，中文不乱码）

## 功能

- 实时语音对话（端到端 S2S）
- 原生 function calling（get_weather 工具示例）
- user 转写 + assistant 回复显示
- 多 agent 切换（doubao/xiaoai）
- session 持久化 + memory store
- 前端 UI（React + @pipecat-ai/client-react）

## 启动

### 后端（bot，端口 7860）

```powershell
cd D:\Programs\gemini-voice-agent
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
.venv\Scripts\python.exe server\bot.py -t webrtc
```

### 前端（vite，端口 5173）

```powershell
cd D:\Programs\gemini-voice-agent\frontend
pnpm install
pnpm dev
```

浏览器访问 http://localhost:5173

## 配置

`.env`:
- `GEMINI_API_KEY` - Google Gemini API key
- `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` - worker LLM（Phase 3 delegate_task 用）

## 关键文件

```
server/
├── bot.py              # 主入口（ChineseGeminiLiveLLMService + get_weather + SmallWebRTC）
├── agents/config.py    # AgentConfig + call_worker_llm
├── session_manager.py  # session 持久化
├── memory_store.py     # memory store
├── latency_observer.py # 延迟监控
├── tools/builtin/      # 工具（weather/camera/memory）
└── skills/             # skills
frontend/               # React 前端
data/
├── agents_config.json  # agent 配置（doubao/xiaoai）
└── memory/             # 用户记忆
PROGRESS.md             # 项目进度
```

## 技术栈

| 层 | 选型 |
|---|---|
| service | GeminiLiveLLMService（pipecat 官方，google-genai SDK） |
| transport | SmallWebRTC（pipecat） |
| 后端 | Python 3.11 + pipecat 1.6 |
| 前端 | React + TypeScript + Vite + @pipecat-ai/client-react |

## 配置要点

- voice 用 `"Aoede"`（不要用默认 Charon，中文会乱码）
- **不要设 language**（native-audio 模型不支持 zh-CN）
- `main_service._context = main_context`（function call 需要 context object）
- **不要在 context 加 system message**（Gemini Live 用 system_instruction，context 的 system message 会被转成 user 消息显示）

详见 `PROGRESS.md`。
