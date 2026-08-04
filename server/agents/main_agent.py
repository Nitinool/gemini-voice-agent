"""agents/main_agent.py - 主 Agent 工具注册（非 worker）。

工具直接注册到主 pipeline 的 LLM service 上。
delegate_task 是异步的：启动后台 HTTP 调用后立刻返回，不阻塞主 agent。
任务状态通过 tasks dict 追踪，变化时推 tasks_update 给前端。
"""

from __future__ import annotations

import asyncio
import fnmatch
import re
from pathlib import Path
from typing import Any, Callable

import httpx
from loguru import logger

from pipecat.frames.frames import UserImageRequestFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.llm_service import FunctionCallParams
from pipecat.workers.llm import tool

from memory_store import MemoryStore
from agents.config import AgentConfig, call_worker_llm_with_tools
from task_store import TaskStore
from tools.builtin.weather import CITY_CODE_MAP, WEATHER_API

# exec 工具的危险命令黑名单（正则，匹配 command.lower()）
_DANGEROUS_PATTERNS = [
    r"\brm\s+-[rf]{1,2}\b",
    r"\bdel\s+/[fq]\b",
    r"\brmdir\s+/s\b",
    r"^(format|mkfs|diskpart)\b",
    r"\bdd\s+if=",
    r"\b(shutdown|reboot|poweroff|halt)\b",
    r":\(\)\s*\{.*\};\s*:",
    r"\binit\s+[06]\b",
    r"\bsudo\b",
]
_DANGEROUS_RE = [re.compile(p, re.IGNORECASE) for p in _DANGEROUS_PATTERNS]


def register_main_tools(
    llm,
    memory_store: MemoryStore | None,
    agent_configs: dict[str, AgentConfig],
    get_active_agent_id: Callable[[], str],
    get_active_session_id: Callable[[], str],
    task_store: TaskStore,
    on_task_complete: Callable[[str, str], Any],
    on_task_failed: Callable[[str, str], Any],
    on_tasks_change: Callable[[], Any],
    on_voice_switch_agent: Callable[[str, str], Any],
    main_context,
    files_dir: Path,
) -> None:
    """注册所有工具到 LLM service + context."""
    _ms = memory_store
    _configs = agent_configs
    _get_active = get_active_agent_id
    _get_session = get_active_session_id
    _task_store = task_store
    _on_complete = on_task_complete
    _on_failed = on_task_failed
    _on_change = on_tasks_change
    _on_switch = on_voice_switch_agent
    _files_dir = files_dir

    # ==================== 天气 ====================

    @tool
    async def get_weather(params: FunctionCallParams, city: str):
        """查询指定城市的实时天气。当用户询问某个城市的天气、温度、是否下雨、穿什么等问题时调用此工具。"""
        city = (city or "").strip()
        if not city:
            await params.result_callback({"error": "请提供城市名"})
            return
        code = CITY_CODE_MAP.get(city)
        if not code:
            await params.result_callback({"error": f"暂不支持查询「{city}」的天气", "supported_cities": list(CITY_CODE_MAP.keys())})
            return
        url = WEATHER_API.format(code=code)
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(url)
                data = resp.json()
        except (httpx.HTTPError, ValueError) as e:
            await params.result_callback({"error": f"查询{city}天气失败: {e}"})
            return
        if data.get("status") != 200:
            await params.result_callback({"error": f"查询{city}天气失败"})
            return
        city_info = data.get("cityInfo", {})
        weather_data = data.get("data", {})
        forecast = weather_data.get("forecast", [])
        today = forecast[0] if forecast else {}
        await params.result_callback({
            "city": city_info.get("city", city),
            "current_temp": str(weather_data.get("wendu", "未知")) + "℃",
            "humidity": weather_data.get("shidu", "未知"),
            "today_weather": today.get("type", "未知"),
            "today_temp_range": f"{today.get('low', '?')}~{today.get('high', '?')}",
        })

    # ==================== 摄像头 ====================

    @tool
    async def look_at_camera(params: FunctionCallParams):
        """查看用户当前的摄像头画面。当用户询问画面内容、需要视觉信息、或提到看看、看到等视觉需求时调用此工具。"""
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

    # ==================== 文件操作 ====================

    @tool
    async def write_file(params: FunctionCallParams, filename: str, content: str):
        """将内容写入文件。当用户要求保存、写入、生成文件，或需要把整理结果存成文件时调用此工具。

        Args:
            filename: 文件名（如 notes.txt、report.md），只填文件名，不要路径。
            content: 要写入文件的完整内容。
        """
        filename = (filename or "").strip()
        if not filename:
            await params.result_callback({"error": "请提供文件名"})
            return
        safe_name = Path(filename).name
        if safe_name != filename:
            await params.result_callback({"error": f"文件名不合法，只允许纯文件名: {filename}"})
            return
        _files_dir.mkdir(parents=True, exist_ok=True)
        filepath = _files_dir / safe_name
        try:
            filepath.write_text(content, encoding="utf-8")
            logger.info(f"write_file: wrote {len(content)} chars to {safe_name}")
            await params.result_callback({"ok": True, "filename": safe_name, "size": len(content)})
        except Exception as e:
            await params.result_callback({"error": f"写入文件失败: {e}"})

    @tool
    async def read_file(params: FunctionCallParams, filename: str):
        """读取文件内容。当用户要求查看、读取之前保存的文件时调用此工具。

        Args:
            filename: 要读取的文件名。
        """
        filename = (filename or "").strip()
        if not filename:
            await params.result_callback({"error": "请提供文件名"})
            return
        safe_name = Path(filename).name
        if safe_name != filename:
            await params.result_callback({"error": f"文件名不合法: {filename}"})
            return
        filepath = _files_dir / safe_name
        if not filepath.exists():
            await params.result_callback({"error": f"文件不存在: {safe_name}"})
            return
        try:
            content = filepath.read_text(encoding="utf-8")
            logger.info(f"read_file: read {len(content)} chars from {safe_name}")
            await params.result_callback({"filename": safe_name, "content": content})
        except Exception as e:
            await params.result_callback({"error": f"读取文件失败: {e}"})

    @tool
    async def edit_file(params: FunctionCallParams, filename: str, old_text: str, new_text: str):
        """编辑文件内容（文本替换）。当用户要求修改文件的某部分内容时调用，比 write_file 更精确，不需要重写整个文件。

        Args:
            filename: 文件名（如 notes.txt），只填文件名，不要路径。
            old_text: 要替换的原文（必须精确匹配）。
            new_text: 替换为的新文本。
        """
        filename = (filename or "").strip()
        if not filename:
            await params.result_callback({"error": "请提供文件名"})
            return
        safe_name = Path(filename).name
        if safe_name != filename:
            await params.result_callback({"error": f"文件名不合法: {filename}"})
            return
        filepath = _files_dir / safe_name
        if not filepath.exists():
            await params.result_callback({"error": f"文件不存在: {safe_name}"})
            return
        try:
            content = filepath.read_text(encoding="utf-8")
            if old_text not in content:
                await params.result_callback({"error": f"未在文件中找到要替换的文本"})
                return
            count = content.count(old_text)
            if count > 1:
                await params.result_callback({"error": f"匹配到 {count} 处，请提供更多上下文使匹配唯一"})
                return
            new_content = content.replace(old_text, new_text, 1)
            filepath.write_text(new_content, encoding="utf-8")
            logger.info(f"edit_file: replaced 1 occurrence in {safe_name}")
            await params.result_callback({"ok": True, "filename": safe_name, "replaced": 1})
        except Exception as e:
            await params.result_callback({"error": f"编辑文件失败: {e}"})

    @tool
    async def list_dir(params: FunctionCallParams, path: str = "."):
        """列出文件目录内容。当用户想知道有哪些文件、查看文件列表时调用。

        Args:
            path: 相对于文件目录的子路径（默认为根目录，列出所有文件）。
        """
        _files_dir.mkdir(parents=True, exist_ok=True)
        target = _files_dir / (path or ".")
        try:
            target = target.resolve()
            target.relative_to(_files_dir.resolve())  # 防穿越
        except (ValueError, OSError):
            await params.result_callback({"error": "路径不合法"})
            return
        if not target.exists() or not target.is_dir():
            await params.result_callback({"error": f"目录不存在: {path}"})
            return
        items = []
        for item in sorted(target.iterdir()):
            if item.is_dir():
                items.append(f"[DIR]  {item.name}/")
            else:
                size = item.stat().st_size
                items.append(f"[FILE] {item.name} ({size} bytes)")
        result = "\n".join(items) if items else "目录为空"
        await params.result_callback({"path": path, "items": items, "count": len(items), "text": result})

    @tool
    async def file_search(params: FunctionCallParams, pattern: str, search_type: str = "all"):
        """搜索文件。当用户按名称搜索文件时调用。

        Args:
            pattern: 通配符模式（如 *.txt、report*、*笔记*）。
            search_type: 搜索类型：file（只搜文件）、dir（只搜目录）、all（都搜，默认）。
        """
        _files_dir.mkdir(parents=True, exist_ok=True)
        pattern = (pattern or "").strip() or "*"
        results = []
        limit = 20

        def _search(directory: Path, depth: int = 0):
            if depth > 10 or len(results) >= limit:
                return
            try:
                for item in sorted(directory.iterdir()):
                    if len(results) >= limit:
                        break
                    if item.is_symlink():
                        continue
                    is_file = item.is_file()
                    is_dir = item.is_dir()
                    if search_type == "file" and not is_file:
                        pass
                    elif search_type == "dir" and not is_dir:
                        pass
                    elif fnmatch.fnmatch(item.name.lower(), pattern.lower()):
                        size = item.stat().st_size if is_file else -1
                        results.append({"name": item.name, "path": str(item.relative_to(_files_dir)), "type": "DIR" if is_dir else "FILE", "size": size})
                    if is_dir:
                        _search(item, depth + 1)
            except (PermissionError, OSError):
                pass

        _search(_files_dir)
        if not results:
            await params.result_callback({"results": [], "count": 0, "text": f"未找到匹配 {pattern} 的文件"})
            return
        text_lines = [f"{r['type']:4} {r['name']}" + (f" ({r['size']} bytes)" if r['size'] >= 0 else "") for r in results]
        await params.result_callback({"results": results, "count": len(results), "text": "\n".join(text_lines)})

    # ==================== 记忆（统一） ====================

    @tool
    async def memory(params: FunctionCallParams, action: str, content: str = "", keywords: str = "", max_results: int = 15, recent_count: int = 10):
        """记忆管理工具。可以写入、搜索或读取长期记忆（偏好、决策、习惯、名字等）。

        Args:
            action: 操作类型：write（写入记忆）、search（搜索记忆）、read（读取最近记忆）
            content: 要记住的内容（action=write 时必填）。
            keywords: 搜索关键词，空格分隔（action=search 时必填）。
            max_results: 搜索最大结果数（默认15）。
            recent_count: 读取最近N条（action=read 时有效，默认10）。
        """
        if not _ms:
            await params.result_callback({"error": "记忆系统未初始化"})
            return
        action = (action or "").strip().lower()
        if action == "write":
            content = (content or "").strip()
            if not content:
                await params.result_callback({"error": "content 不能为空"})
                return
            line_no = _ms.append_entry(source="voice", content=content)
            await params.result_callback({"ok": True, "line": line_no, "action": "write"})
        elif action == "search":
            keywords = (keywords or "").strip()
            if not keywords:
                await params.result_callback({"error": "keywords 不能为空"})
                return
            results = _ms.search(keywords)
            await params.result_callback({"results": results, "count": len(results), "action": "search"})
        elif action == "read":
            lines = _ms.read_recent(recent_count)
            await params.result_callback({"content": "\n".join(lines), "count": len(lines), "action": "read"})
        else:
            await params.result_callback({"error": f"未知 action: {action}，支持 write/search/read"})

    # ==================== 执行命令 ====================

    @tool
    async def run_command(params: FunctionCallParams, command: str, timeout: int = 10):
        """在沙箱中执行shell命令。当用户要求执行命令、运行脚本、查看系统信息时调用。注意输出会被语音念出来，避免执行产生大量输出的命令。

        Args:
            command: 要执行的shell命令。
            timeout: 超时秒数（默认10，最大30）。
        """
        command = (command or "").strip()
        if not command:
            await params.result_callback({"error": "请提供要执行的命令"})
            return
        # 危险命令检查
        cmd_lower = command.lower()
        for pattern in _DANGEROUS_RE:
            if pattern.search(cmd_lower):
                await params.result_callback({"error": f"命令被安全策略拦截（匹配危险模式）"})
                return
        # 限制超时
        timeout = max(1, min(timeout or 10, 30))
        _files_dir.mkdir(parents=True, exist_ok=True)
        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(_files_dir),
            )
        except Exception as e:
            await params.result_callback({"error": f"启动命令失败: {e}"})
            return
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            await params.result_callback({"error": f"命令超时（{timeout}秒），已终止", "exit_code": -1})
            return
        # 解码
        def _decode(b: bytes) -> str:
            for enc in ("utf-8", "gbk", "gb2312"):
                try:
                    return b.decode(enc)
                except (UnicodeDecodeError, LookupError):
                    continue
            return b.decode("utf-8", errors="replace")

        stdout = _decode(stdout_bytes or b"")
        stderr = _decode(stderr_bytes or b"")
        # 截断（语音场景）
        max_chars = 5000
        truncated = False
        if len(stdout) > max_chars:
            stdout = stdout[:max_chars] + "\n...（输出已截断）"
            truncated = True
        # 合并输出
        output = stdout
        if stderr.strip():
            output += f"\n[stderr]\n{stderr[:2000]}"
        exit_code = proc.returncode
        result = {
            "output": output,
            "exit_code": exit_code,
            "truncated": truncated,
        }
        if exit_code != 0:
            result["warning"] = f"命令退出码: {exit_code}"
        await params.result_callback(result)

    # ==================== 后台任务 ====================

    @tool
    async def delegate_task(params: FunctionCallParams, task: str):
        """把任务委派给后台 worker 异步执行。适合需要较长时间的任务（整理资料、写文档、分析数据、搜索信息、总结内容等）。调用后立刻返回，你可以在 worker 执行期间继续和用户对话。worker 完成后你会收到结果并念出来。当用户说"帮我整理/分析/总结/查一下"等需要时间处理的请求时，必须调用此工具，不要只说"我去查"而不调用。

        Args:
            task: 要委派给后台 worker 执行的任务描述，要清晰具体，包含所有必要上下文。
        """
        task = (task or "").strip()
        if not task:
            await params.result_callback({"error": "task 不能为空"})
            return

        active_id = _get_active()
        cfg = _configs.get(active_id)
        if not cfg or not cfg.worker:
            await params.result_callback({"error": "当前 agent 没有配置后台 worker"})
            return

        rec = _task_store.create(
            agent_id=active_id,
            agent_name=cfg.name,
            agent_emoji=cfg.emoji,
            session_id=_get_session(),
            task=task,
        )
        await _on_change()

        # 为此任务创建独立 workspace
        workspace = _files_dir.parent / "workspace" / rec.task_id
        workspace.mkdir(parents=True, exist_ok=True)

        asyncio.create_task(_run_worker_background(
            rec.task_id, task, cfg,
            workspace, _ms,
            _task_store, _on_change,
            _on_complete, _on_failed,
        ))
        logger.info(f"Delegated task {rec.task_id} to worker (agent={active_id}): {task[:80]}")
        await params.result_callback({"status": "已派发", "task_id": rec.task_id, "message": "任务已交给后台worker执行，完成后会告诉你结果"})

    # ==================== 语音切角色 ====================

    @tool
    async def switch_agent(params: FunctionCallParams, target: str):
        """切换到另一个助手。当用户说想找/想用/切换到另一个助手（如"我想找小爱"、"换豆包"）时调用此工具。调用后只需简短说'好的'，不要扮演目标角色或继续对话。

        Args:
            target: 目标助手名称或ID（如"小爱"、"xiaoai"、"豆包"、"doubao"）。
        """
        target = (target or "").strip()
        if not target:
            await params.result_callback({"error": "请提供目标助手名称"})
            return
        target_cfg = None
        for cfg in _configs.values():
            if target == cfg.id or target == cfg.name or target in cfg.name:
                target_cfg = cfg
                break
        if not target_cfg:
            available = [c.name for c in _configs.values()]
            await params.result_callback({"error": f"未找到助手「{target}」", "available": available})
            return
        if target_cfg.id == _get_active():
            await params.result_callback({"status": "already", "agent_id": target_cfg.id, "message": f"当前已经是{target_cfg.name}"})
            return
        session_id = _get_session()
        await _on_switch(target_cfg.id, session_id)
        await params.result_callback({"status": "switching", "agent_id": target_cfg.id})

    # ==================== 注册 ====================

    all_tools = [
        get_weather, look_at_camera,
        write_file, read_file, edit_file, list_dir, file_search,
        memory, run_command,
        delegate_task, switch_agent,
    ]
    for t in all_tools:
        llm._register_direct_function(t)
    main_context.set_tools(all_tools)
    logger.info(f"Registered {len(all_tools)} main agent tools on LLM service + context")


async def _run_worker_background(
    task_id: str, task: str, cfg: AgentConfig,
    workspace: Path, memory_store,
    task_store, on_tasks_change,
    on_task_complete, on_task_failed,
) -> None:
    """后台运行 worker LLM（带工具调用循环）；完成/失败后回调。"""
    from agents.config import call_worker_llm_with_tools

    async def on_progress(text: str):
        task_store.update_progress(task_id, text)
        await on_tasks_change()

    try:
        result = await call_worker_llm_with_tools(cfg, task, workspace, memory_store, on_progress)
        logger.info(f"Worker task {task_id} done: {result[:80]}")
        await on_task_complete(task_id, result)
    except Exception as e:
        logger.error(f"Worker task {task_id} failed: {e}")
        await on_task_failed(task_id, str(e))
