# 摄像头画面注入——Function Call 模式实施文档

> 目标：用 pipecat 官方 function call 机制让 LLM 按需查看摄像头画面。
> 机制：LLM 调 `look_at_camera` 工具 → push `UserImageRequestFrame`（关联 function call）→ 图等 function call 完成时进 context → 一次 LLM 调用。
> 参考：pipecat 官方示例 `examples/function-calling/function-calling-openai-video.py`。
> 流程：本文档 → 确认 → 实施。

---

## 1. 机制（源码 + 官方示例确认）

```
用户："你能看到我吗？"
  → LLM 判断需要视觉 → 调 look_at_camera 工具
  → on_function_calls_started → TTS "让我看看。"（占位语，append_to_context=False）
  → handler push UserImageRequestFrame(带 function_name/tool_call_id/result_callback) UPSTREAM
     handler 结束（不自己调 result_callback，传给 frame）
  → transport 抓帧 → UserImageRawFrame（带 request.tool_call_id）
  → aggregator 检测 tool_call_id 在进行中 → 图暂存 _function_calls_image_results
     → 调 result_callback → 通知 function call 完成
  → aggregator _handle_function_call_result → 图进 context + 触发 LLM（一次）
  → LLM 基于图生成回复 → TTS
```

**关键**：图不立即进 context，等 function call 完成时才进 → 一次 LLM 调用，不重复。aggregator 自动管理 image 生命周期。

---

## 2. 改动清单

### 删除（被动注入的错误用法）
| 项 | 位置 |
|---|---|
| `on_user_turn_started` handler | bot.py run_bot 内 |
| `_remove_old_image_messages` 函数 | bot.py 模块级 |

### 新增
| 项 | 位置 |
|---|---|
| `look_at_camera` 工具 | `server/tools/builtin/camera.py`（新建） |
| `from tools.builtin import camera` | `tools/builtin/__init__.py` |
| `on_function_calls_started` 占位语 | bot.py run_bot 内 |
| import `TTSSpeakFrame` | bot.py imports |

### 修改
| 项 | 改动 |
|---|---|
| system prompt | "对话中会附带摄像头帧" → "可调用 look_at_camera 查看画面" |
| `video_in_enabled=True` | 保持（transport 要收视频轨才能抓帧） |

---

## 3. 具体实现

### 3.1 新建 `server/tools/builtin/camera.py`

```python
"""tools/builtin/camera.py — 查看摄像头画面工具（pipecat 官方 function call + image 机制）.

LLM 调 look_at_camera → push UserImageRequestFrame（关联 function call）
→ transport 抓帧 → 图等 function call 完成时进 context → LLM 基于图生成回复。
"""

from pipecat.frames.frames import UserImageRequestFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.llm_service import FunctionCallParams

from tools.base import ToolDef
from tools.registry import register


async def _look_at_camera(params: FunctionCallParams) -> None:
    """查看用户当前的摄像头画面.

    当用户询问画面内容、需要你看到当前场景时调用。
    """
    await params.llm.push_frame(
        UserImageRequestFrame(
            user_id="",
            text="用户请求查看当前摄像头画面",
            append_to_context=True,
            function_name=params.function_name,
            tool_call_id=params.tool_call_id,
            result_callback=params.result_callback,
        ),
        FrameDirection.UPSTREAM,
    )


register(
    ToolDef(
        name="look_at_camera",
        description=(
            "查看用户当前的摄像头画面。当用户询问画面内容、需要视觉信息、"
            "或提到"看看""看到"等视觉需求时调用此工具。"
        ),
        properties={},
        required=[],
        handler=_look_at_camera,
        read_only=True,
    )
)
```

要点（贴近官方示例）：
- `params.llm.push_frame(..., FrameDirection.UPSTREAM)` —— 通过 llm push upstream
- `function_name`/`tool_call_id`/`result_callback` 都从 params 取，传给 frame —— 关联 function call
- **handler 不调 `params.result_callback`** —— 传给 frame，aggregator 图取回时自动调
- `append_to_context=True` —— 图进 context（function call 完成时）

### 3.2 `tools/builtin/__init__.py` 加注册

```python
from tools.builtin import camera  # noqa: F401
from tools.builtin import weather  # noqa: F401
```

### 3.3 bot.py 改动

#### imports 加 TTSSpeakFrame
```python
from pipecat.frames.frames import LLMRunFrame, TTSSpeakFrame, UserImageRequestFrame
```
（`UserImageRequestFrame` 和 `FrameDirection` 如果只在 camera.py 用，bot.py 可以不 import——但 on_user_turn_started 删了后 bot.py 不再直接用这俩，可以从 bot.py imports 删掉）

#### system prompt 改
```python
base = (
    "你是字节跳动开发的 AI 助手豆包。说话活泼、热情，擅长用流行词。\n"
    "每条回复先用一句简短的话开场，然后正常展开完整的回答——不要只回几个字就停，要把话说完。\n"
    "你正在通过语音和用户对话——不要用任何 emoji、列表符号、Markdown 或任何无法用嘴说出来的内容。\n"
    "你可以调用 look_at_camera 工具查看用户当前的摄像头画面。当用户询问画面内容或需要视觉信息时调用该工具。"
)
```

#### 删 on_user_turn_started handler + _remove_old_image_messages

#### 加 on_function_calls_started 占位语（在 llm 创建后）
```python
@llm.event_handler("on_function_calls_started")
async def on_function_calls_started(service, function_calls):
    for fc in function_calls:
        if fc.function_name == "look_at_camera":
            await tts.queue_frame(TTSSpeakFrame("让我看看。", append_to_context=False))
            break
```
- 只对 `look_at_camera` 说占位语（weather 工具不说）
- `append_to_context=False` —— 占位语不进 context（不是对话内容）
- `tts.queue_frame` —— 排队让 TTS 立刻说，不等 LLM 生成

---

## 4. 工作流验证

| 场景 | 预期行为 |
|---|---|
| 用户："你能看到我吗？" | LLM 调 look_at_camera → TTS"让我看看" → 图进 context → LLM"看到了，你戴着..." |
| 用户："你好" | LLM 不调工具 → 纯文本回复（不注入图） |
| 用户："今天上海天气" | LLM 调 get_weather（不调 look_at_camera）→ 天气回复 |
| 用户："我手里拿的是什么？" | LLM 调 look_at_camera → 看图回复 |

---

## 5. 注意点

### 5.1 图会累积
每次 LLM 调 look_at_camera，图进 context 作为 function call result。多轮调用会累积多个图（context 增长）。官方示例没清理——接受累积。如果 token 成问题，后续可加清理逻辑（但偏离官方，先不加）。

### 5.2 LLM 是否主动调工具
LLM 可能不主动调 look_at_camera（要 prompt 引导）。system prompt 已声明"当用户询问画面内容时调用"。如果 LLM 不调，可强化 prompt 或在用户提到视觉关键词时暗示。跑起来看 LLM 配合度。

### 5.3 占位语时机
`on_function_calls_started` 在 LLM 决定调工具后、工具执行前触发。占位语"让我看看"让用户知道 bot 在看，体验更好。但占位语和正式回复之间有抓帧+LLM 延迟（~2-3s），用户会听到停顿。

### 5.4 video_in_enabled 保持 True
transport 要收视频轨，才能在 LLM 调工具时抓帧。保持 `video_in_enabled=True`。

---

## 6. 实施清单

- [ ] 新建 `server/tools/builtin/camera.py`
- [ ] `tools/builtin/__init__.py` 加 import camera
- [ ] bot.py：删 on_user_turn_started handler + _remove_old_image_messages
- [ ] bot.py：system prompt 改
- [ ] bot.py：imports 加 TTSSpeakFrame（删不再用的 UserImageRequestFrame/FrameDirection）
- [ ] bot.py：加 on_function_calls_started 占位语
- [ ] 跑 bot 验证：问"你能看到我吗" → 调工具 → 看图回复；问"你好" → 不调工具
