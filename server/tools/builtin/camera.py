"""tools/builtin/camera.py — 查看摄像头画面工具（pipecat 官方 function call + image 机制）.

LLM 调 look_at_camera → push UserImageRequestFrame（关联 function call）
→ transport 抓帧 → 图等 function call 完成时进 context → LLM 基于图生成回复。

机制（pipecat 源码 llm_response_universal.py:1810-1824, 1683-1689）：
  - UserImageRequestFrame 带 function_name/tool_call_id/result_callback
  - aggregator 检测 tool_call_id 在 _function_calls_in_progress → 图暂存（不立即进 context）
  - 调 result_callback → 通知 function call 完成
  - _handle_function_call_result → 图进 context + 触发 LLM（一次，不重复）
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
            "或提到看看、看到等视觉需求时调用此工具。"
        ),
        properties={},
        required=[],
        handler=_look_at_camera,
        read_only=True,
        placeholder={"zh": "正在查看画面中…", "en": "Looking at the camera…"},
    )
)
