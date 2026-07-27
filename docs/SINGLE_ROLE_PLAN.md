# 单角色简化计划

> 目标：砍掉多 persona 机制，只留单角色（豆包），为后续 YOLO + 主/干活角色架构腾空间
> 原则：保留会话管理、vision、tool/skill、延迟监控、前端核心 UI

## 删除清单

### 后端
- `persona_router.py` — 整个文件删
- `agent_status.py` — 整个文件删
- bot.py 里：PersonaRouter 引用、AgentStatusManager、handoff_to 工具、set_persona handler、asm.snapshot 推送
- session_manager.py 里：switch_to、_runtime_prompt 的身份提示、detect_wake_name
- personas.yaml — 删（system prompt 直接写 bot.py 常量）

### 前端
- `useActivePersona.ts` — 删
- `usePersonaPlasma.ts` — 删（plasma 固定配色）
- `config.ts` PERSONAS 数组 — 简化为单角色常量
- HistorySidebar 头像栏（4 头像）— 删
- persona_switch 事件处理 — 删
- AgentStatusInline — 简化（不再显示多 persona 状态，只显示连接/对话状态）

## 简化清单

### 后端
- `session_manager.py`：
  - 去掉 `_active_persona` / `switch_to` / `detect_wake_name` / identity hint
  - 会话不再按 persona 切换，只有一个 system prompt（豆包）
  - 保留：会话 CRUD、持久化、replay_messages、_derive_title
  - system prompt + skill 内容拼一个固定值（不再 per-persona）
- `bot.py`：
  - pipeline 简化：transport.input → stt → user_aggregator → vision_appender → llm → tts → transport.output → assistant_aggregator
  - 去掉 PersonaRouter（无唤醒词检测）
  - 去掉 AgentStatusManager
  - 去掉 handoff_to 工具（tools 只留 get_weather + generate_image）
  - 去掉 set_persona handler
  - 去掉 on_client_connected 里的 asm.snapshot 推送
  - system prompt 写成常量（豆包人设 + skill 内容）
  - TTS voice 固定"冰糖"
- `config.ts`：PERSONAS → 单角色常量（豆包 emoji + color + label）
- plasma 配色：固定一个（豆包金色 #FFD700）

### 前端
- `HistorySidebar.tsx`：去掉头像栏，保留会话列表 + 消息 + settings + 折叠
- `AgentStatusInline.tsx`：简化为连接状态（Connecting/Listening/Thinking/Speaking/Offline），不依赖 persona
- `PersonaConversation.tsx`：消息不再按 persona 标颜色，统一一个颜色
- `PersonaKaraokeOverlay.tsx`：保留（karaoke 字幕跟 persona 无关）

## 保留不动

- `vision_appender.py` + on_user_turn_started vision 注入
- `latency_observer.py` + 延迟监控
- `mimo_tts.py`
- `tools/` 框架 + weather + image_gen
- `skills/` 框架 + SKILL.md
- 前端：SessionList、SettingsDrawer、CameraPreview、ImageMessageListener、HistoryReplayInjector、SessionActivator、SendTextInput、StatusOverlay、plasma

## 执行顺序

1. 后端：删 persona_router/agent_status，简化 session_manager + bot.py
2. 前端：删 useActivePersona/usePersonaPlasma，简化 config/HistorySidebar/AgentStatusInline/PersonaConversation
3. plasma 固定配色
4. 语法/tsc 检查 + 冒烟测试
