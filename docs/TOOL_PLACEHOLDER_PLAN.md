# 工具调用过渡反馈实施文档

> 目标：工具调用时减少用户等待焦虑。语音占位语 + 前端临时气泡"正在查询..."。
> 机制：ToolDef 新增 `placeholder` 字段，工具自包含占位语，bot.py 通用处理（不再 if-else）。
> 支持多语言（dict 形式，按 BOT_LANG 取）。
> 流程：本文档 -> 实施。

---

## 1. 机制

```
用户："今天上海天气"
  -> LLM 决定调 get_weather
  -> FunctionCallsStartedFrame
  -> bot.py 查 registry 拿 tool.placeholder
  -> 同时做两件事：
     ① TTS 占位语（TTSSpeakFrame, append_to_context=False）
     ② RTVIServerMessageFrame{type:"tool_status", status:"running", message}
  -> 前端收到 tool_status running -> 显示临时气泡
  -> tool 执行 + LLM 二次调用
  -> LLM 开始生成回复（首帧）-> 前端隐藏气泡
```

气泡消失时机：**收到下一条 assistant 消息**（LLM 回复开始），不靠 server 发 done--简单且可靠。

---

## 2. 改动清单

### 后端

| 文件 | 改动 |
|---|---|
| `tools/base.py` | ToolDef 加 `placeholder` 字段（str \| dict \| None） |
| `tools/builtin/weather.py` | 加 `placeholder={"zh":"让我查一下天气。","en":"Let me check the weather."}` |
| `tools/builtin/camera.py` | 加 `placeholder={"zh":"让我看看。","en":"Let me see."}` |
| `bot.py` | `on_function_calls_started` 改通用：查 registry 取 placeholder，发 TTS + RTVI |

### 前端

| 文件 | 改动 |
|---|---|
| `PersonaConversation.tsx` | 监听 `tool_status` server message，显示临时气泡；收到新 assistant 消息时隐藏 |

---

## 3. 后端实现

### 3.1 ToolDef 加字段（`tools/base.py`）

```python
@dataclass
class ToolDef:
    name: str
    description: str
    properties: dict[str, Any]
    required: list[str]
    handler: FunctionCallHandler
    read_only: bool = False
    placeholder: str | dict | None = None    # 新增
```

### 3.2 工具注册带 placeholder

```python
# weather.py
register(ToolDef(
    ...
    placeholder={"zh": "让我查一下天气。", "en": "Let me check the weather."},
))

# camera.py
register(ToolDef(
    ...
    placeholder={"zh": "让我看看。", "en": "Let me see."},
))
```

### 3.3 bot.py 通用处理

```python
def _resolve_placeholder(tool, lang: str) -> str | None:
    if not tool.placeholder:
        return None
    if isinstance(tool.placeholder, dict):
        return tool.placeholder.get(lang)
    return tool.placeholder

@llm.event_handler("on_function_calls_started")
async def on_function_calls_started(service, function_calls):
    from tools.registry import get_tool
    for fc in function_calls:
        tool = get_tool(fc.function_name)
        if not tool:
            continue
        text = _resolve_placeholder(tool, BOT_LANG)
        if not text:
            continue
        # 语音占位语（不进 context）
        await tts.queue_frame(TTSSpeakFrame(text, append_to_context=False))
        # 前端临时气泡
        await worker.queue_frames([RTVIServerMessageFrame(
            data={"type": "tool_status", "status": "running", "message": text}
        )])
        break  # 一轮只发一个占位语
```

---

## 4. 前端实现

### 4.1 PersonaConversation 监听 tool_status

```tsx
const { events } = usePipecatEventStream({ maxEvents: 500 });
const [toolBubble, setToolBubble] = useState<string | null>(null);

useEffect(() => {
    // 从尾找最新 tool_status
    for (let i = events.length - 1; i >= 0; i--) {
        const ev = events[i] as any;
        const t = ev?.type, d = ev?.data;
        if ((t === 'serverMessage' || t === 'server-message') && d?.type === 'tool_status') {
            setToolBubble(d.status === 'running' ? (d.message || '正在处理...') : null);
            break;
        }
    }
}, [events]);

// 收到新 assistant 消息时清气泡
useEffect(() => {
    const last = messages[messages.length - 1];
    if (last?.role === 'assistant' && toolBubble) {
        setToolBubble(null);
    }
}, [messages]);
```

### 4.2 渲染临时气泡

在消息列表末尾、实时消息之后：

```tsx
{toolBubble && (
    <div className="msg bot tool-bubble">
        <span className="msg-avatar" style={{ background: BOT_COLOR }}>{BOT_EMOJI}</span>
        <div className="msg-col">
            <span className="msg-bubble bot tool-bubble-content">{toolBubble}</span>
        </div>
    </div>
)}
```

### 4.3 CSS（index.css）

```css
.tool-bubble-content {
    color: #888;
    font-style: italic;
    animation: pulse 1.5s infinite;
}
@keyframes pulse {
    0%, 100% { opacity: 0.6; }
    50% { opacity: 1; }
}
```

---

## 5. 验证

| 场景 | 预期 |
|---|---|
| "今天上海天气" | 听到"让我查一下天气" + 看到气泡"让我查一下天气" -> 气泡消失 + 天气回复 |
| "你能看到我吗" | 听到"让我看看" + 看到气泡 -> 气泡消失 + 画面描述 |
| "你好"（无工具） | 不触发占位语，无气泡 |
| 英文 bot 问天气 | "Let me check the weather." + 气泡英文 |

---

## 6. 实施清单

- [ ] `tools/base.py` ToolDef 加 placeholder
- [ ] `tools/builtin/weather.py` 加 placeholder
- [ ] `tools/builtin/camera.py` 加 placeholder
- [ ] `bot.py` on_function_calls_started 改通用 + 发 RTVI
- [ ] `PersonaConversation.tsx` 监听 tool_status + 临时气泡
- [ ] `index.css` 气泡样式
- [ ] 测中文天气 + 看图 + 无工具对话
