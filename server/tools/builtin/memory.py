"""tools/builtin/memory.py - 记忆工具（memory_write / memory_search / memory_read）.

LLM 调 memory_write 记住用户的重要信息，memory_search 搜索记忆，memory_read 读全部。
MemoryStore 实例通过 init_memory_store() 注入（bot.py 启动时调）。
"""

from pipecat.services.llm_service import FunctionCallParams

from tools.base import ToolDef
from tools.registry import register

# 模块级 MemoryStore 实例（bot.py 启动时通过 init_memory_store 注入）
_memory_store = None


def init_memory_store(store) -> None:
    """注入 MemoryStore 实例."""
    global _memory_store
    _memory_store = store


async def _memory_write(params: FunctionCallParams) -> None:
    """记住用户告诉你的重要信息."""
    content = params.arguments.get("content", "").strip()
    if not content:
        await params.result_callback({"error": "content 不能为空"})
        return
    if _memory_store is None:
        await params.result_callback({"error": "记忆系统未初始化"})
        return
    line_no = _memory_store.append_entry(source="voice", content=content)
    await params.result_callback({"ok": True, "line": line_no})


async def _memory_search(params: FunctionCallParams) -> None:
    """搜索记忆."""
    keywords = params.arguments.get("keywords", "").strip()
    if not keywords:
        await params.result_callback({"results": [], "count": 0})
        return
    if _memory_store is None:
        await params.result_callback({"error": "记忆系统未初始化"})
        return
    results = _memory_store.search(keywords)
    await params.result_callback({"results": results, "count": len(results)})


async def _memory_read(params: FunctionCallParams) -> None:
    """读取全部记忆."""
    if _memory_store is None:
        await params.result_callback({"error": "记忆系统未初始化"})
        return
    content = _memory_store.read_all()
    await params.result_callback({"content": content})


register(
    ToolDef(
        name="memory_write",
        description=(
            "记住用户告诉你的重要信息（偏好、决策、习惯、名字等）。"
            "只记录长期有效信息，不要记录一次性查询结果（如天气）。"
        ),
        properties={
            "content": {
                "type": "string",
                "description": "要记住的内容，多个事项用分号分隔",
            }
        },
        required=["content"],
        handler=_memory_write,
        read_only=False,
        placeholder={"zh": "正在记录中…", "en": "Saving to memory..."},
    )
)

register(
    ToolDef(
        name="memory_search",
        description="搜索之前的记忆。关键词用空格分隔，支持中文。",
        properties={
            "keywords": {
                "type": "string",
                "description": "搜索关键词，空格分隔",
            }
        },
        required=["keywords"],
        handler=_memory_search,
        read_only=True,
        placeholder={"zh": "正在搜索记忆…", "en": "Searching memory..."},
    )
)

register(
    ToolDef(
        name="memory_read",
        description="读取全部记忆内容。",
        properties={},
        required=[],
        handler=_memory_read,
        read_only=True,
    )
)
