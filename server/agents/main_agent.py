"""agents/main_agent.py - 主 Agent 工具注册（非 worker）。

工具直接注册到主 pipeline 的 LLM service 上。
delegate_task 是异步的：启动后台 HTTP 调用后立刻返回，不阻塞主 agent。
任务状态通过 tasks dict 追踪，变化时推 tasks_update 给前端。
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
import uuid

import httpx
from loguru import logger

from pipecat.frames.frames import UserImageRequestFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.llm_service import FunctionCallParams
from pipecat.workers.llm import tool

from memory_store import MemoryStore
from agents.config import AgentConfig, call_worker_llm
from tools.builtin.weather import CITY_CODE_MAP, WEATHER_API


def register_main_tools(
    llm,
    memory_store: MemoryStore | None,
    agent_configs: dict[str, AgentConfig],
    get_active_agent_id: Callable[[], str],
    pending_results: dict[str, str],
    push_result: Callable[[str, str], Any],
    tasks: dict[str, dict],
    push_tasks_update: Callable[[], Any],
    main_context,
    files_dir: Path,
) -> None:
    """注册 weather / camera / memory / delegate_task / file 工具到 LLM service + context."""
    _ms = memory_store
    _configs = agent_configs
    _get_active = get_active_agent_id
    _pending = pending_results
    _push_result = push_result
    _tasks = tasks
    _push_tasks = push_tasks_update
    _files_dir = files_dir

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

    @tool
    async def memory_write(params: FunctionCallParams, content: str):
        """记住用户告诉你的重要信息（偏好、决策、习惯、名字等）。只记录长期有效信息。"""
        if not _ms:
            await params.result_callback({"error": "记忆系统未初始化"})
            return
        content = (content or "").strip()
        if not content:
            await params.result_callback({"error": "content 不能为空"})
            return
        line_no = _ms.append_entry(source="voice", content=content)
        await params.result_callback({"ok": True, "line": line_no})

    @tool
    async def memory_search(params: FunctionCallParams, keywords: str):
        """搜索之前的记忆。关键词用空格分隔，支持中文。"""
        if not _ms:
            await params.result_callback({"results": [], "count": 0})
            return
        results = _ms.search((keywords or "").strip())
        await params.result_callback({"results": results, "count": len(results)})

    @tool
    async def memory_read(params: FunctionCallParams):
        """读取全部记忆内容。"""
        if not _ms:
            await params.result_callback({"content": ""})
            return
        await params.result_callback({"content": _ms.read_all()})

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
        # 防路径穿越：只允许文件名，不允许路径
        safe_name = Path(filename).name
        if safe_name != filename:
            await params.result_callback({"error": f"文件名不合法，只允许纯文件名: {filename}"})
            return
        _files_dir.mkdir(parents=True, exist_ok=True)
        filepath = _files_dir / safe_name
        try:
            filepath.write_text(content, encoding="utf-8")
            logger.info(f"write_file: wrote {len(content)} chars to {safe_name}")
            await params.result_callback({"ok": True, "filename": safe_name, "path": str(filepath), "size": len(content)})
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

        # 创建任务记录
        task_id = uuid.uuid4().hex[:8]
        _tasks[task_id] = {
            "task_id": task_id,
            "agent_id": active_id,
            "agent_name": cfg.name,
            "task": task,
            "status": "running",
            "result": "",
            "started_at": datetime.now().strftime("%H:%M:%S"),
            "completed_at": "",
        }
        await _push_tasks()  # 通知前端

        # 启动后台任务（不等）
        asyncio.create_task(_run_worker_background(task_id, task, active_id, cfg, _pending, _push_result, _tasks, _push_tasks))
        logger.info(f"Delegated task {task_id} to worker (agent={active_id}): {task[:80]}")
        await params.result_callback({"status": "已派发", "task_id": task_id, "message": "任务已交给后台worker执行，完成后会告诉你结果"})

    # 注册 handler 到 LLM service + 设工具 schema 到 context（LLM 才能在 API 请求里看到工具）
    all_tools = [get_weather, look_at_camera, memory_write, memory_search, memory_read, write_file, read_file, delegate_task]
    for t in all_tools:
        llm._register_direct_function(t)
    main_context.set_tools(all_tools)
    logger.info(f"Registered {len(all_tools)} main agent tools on LLM service + context")


async def _run_worker_background(task_id: str, task: str, owner_agent_id: str, cfg: AgentConfig,
                                  pending_results: dict[str, str], push_result,
                                  tasks: dict[str, dict], push_tasks_update) -> None:
    """后台运行 worker LLM 调用，完成后更新任务状态 + 推结果."""
    try:
        result = await call_worker_llm(cfg, task)
        logger.info(f"Worker task {task_id} done (agent={owner_agent_id}): {result[:80]}")
    except Exception as e:
        result = f"任务执行失败: {e}"
        logger.error(f"Worker task {task_id} failed (agent={owner_agent_id}): {e}")

    # 更新任务状态
    if task_id in tasks:
        tasks[task_id]["status"] = "done"
        tasks[task_id]["result"] = result
        tasks[task_id]["completed_at"] = datetime.now().strftime("%H:%M:%S")
    await push_tasks_update()

    # 存结果 + 推到 pipeline（如果 owner active）
    pending_results[owner_agent_id] = result
    await push_result(owner_agent_id, result)
