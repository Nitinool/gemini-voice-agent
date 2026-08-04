"""worker_tools.py - Worker 专用工具（独立于主 agent 的 @tool）。

OpenAI 格式 schema + 直接执行 dispatch。所有文件/shell 操作限制在 workspace_dir 内。
web_fetch 可访问外部 URL（联网检索）。
返回 string（不是 dict），对 LLM 更友好。
"""

from __future__ import annotations

import asyncio
import fnmatch
import httpx
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from loguru import logger

# ==================== 危险命令黑名单 ====================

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

# ==================== 工具 schema（OpenAI 格式）====================

WORKER_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取文件内容。",
            "parameters": {
                "type": "object",
                "properties": {"filename": {"type": "string", "description": "文件名（如 notes.txt）"}},
                "required": ["filename"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "写入或覆盖文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "文件名"},
                    "content": {"type": "string", "description": "文件内容"},
                },
                "required": ["filename", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "编辑文件（文本替换，替换第一处匹配）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "文件名"},
                    "old_text": {"type": "string", "description": "要替换的原文"},
                    "new_text": {"type": "string", "description": "替换为的新文本"},
                },
                "required": ["filename", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "列出目录内容。",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "相对路径（默认根目录）", "default": "."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "file_search",
            "description": "搜索文件（通配符匹配文件名）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "通配符（如 *.txt、report*）"},
                    "search_type": {"type": "string", "enum": ["file", "dir", "all"], "description": "搜索类型", "default": "all"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "在当前工作目录执行 shell 命令。运行环境是 Windows。输出超长会被截断。",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "要执行的命令（Windows 命令，如 dir、type）"},
                    "timeout": {"type": "integer", "description": "超时秒数", "default": 10},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "抓取网页内容并提取纯文本。用于联网搜索信息、查看网页内容。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "要抓取的网页 URL（http:// 或 https://）"},
                    "max_chars": {"type": "integer", "description": "最大返回字符数", "default": 3000},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_search",
            "description": "搜索长期记忆（用户之前告诉你的信息）。",
            "parameters": {
                "type": "object",
                "properties": {"keywords": {"type": "string", "description": "搜索关键词，空格分隔"}},
                "required": ["keywords"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_read",
            "description": "读取最近的记忆。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]

# ==================== 工具执行 ====================


def _safe_path(workspace: Path, filename: str) -> Path | None:
    """防路径穿越：只允许纯文件名，解析到 workspace 内。"""
    safe_name = Path(filename).name
    if safe_name != filename:
        return None
    return workspace / safe_name


def _decode_output(b: bytes) -> str:
    """解码命令输出（尝试多种编码）。"""
    for enc in ("utf-8", "gbk", "gb2312"):
        try:
            return b.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return b.decode("utf-8", errors="replace")


async def execute_worker_tool(
    name: str,
    args: dict[str, Any],
    workspace: Path,
    memory_store,
) -> str:
    """执行一个 worker 工具，返回 string 结果。所有文件操作限制在 workspace 内。"""
    workspace.mkdir(parents=True, exist_ok=True)

    if name == "read_file":
        filename = (args.get("filename") or "").strip()
        if not filename:
            return "错误：请提供文件名"
        filepath = _safe_path(workspace, filename)
        if filepath is None:
            return "错误：文件名不合法，只允许纯文件名"
        if not filepath.exists():
            return f"错误：文件不存在: {filename}"
        try:
            return filepath.read_text(encoding="utf-8")
        except Exception as e:
            return f"错误：读取失败: {e}"

    elif name == "write_file":
        filename = (args.get("filename") or "").strip()
        content = args.get("content") or ""
        if not filename:
            return "错误：请提供文件名"
        filepath = _safe_path(workspace, filename)
        if filepath is None:
            return "错误：文件名不合法，只允许纯文件名"
        try:
            filepath.write_text(content, encoding="utf-8")
            return f"已写入 {filename}（{len(content)} 字符）"
        except Exception as e:
            return f"错误：写入失败: {e}"

    elif name == "edit_file":
        filename = (args.get("filename") or "").strip()
        old_text = args.get("old_text") or ""
        new_text = args.get("new_text") or ""
        if not filename:
            return "错误：请提供文件名"
        filepath = _safe_path(workspace, filename)
        if filepath is None:
            return "错误：文件名不合法，只允许纯文件名"
        if not filepath.exists():
            return f"错误：文件不存在: {filename}"
        try:
            content = filepath.read_text(encoding="utf-8")
            if old_text not in content:
                return "错误：未找到要替换的文本"
            count = content.count(old_text)
            if count > 1:
                return f"错误：匹配到 {count} 处，请提供更多上下文使匹配唯一"
            new_content = content.replace(old_text, new_text, 1)
            filepath.write_text(new_content, encoding="utf-8")
            return f"已替换 1 处（{filename}）"
        except Exception as e:
            return f"错误：编辑失败: {e}"

    elif name == "list_dir":
        path = args.get("path") or "."
        target = (workspace / path).resolve()
        try:
            target.relative_to(workspace.resolve())
        except (ValueError, OSError):
            return "错误：路径不合法"
        if not target.exists() or not target.is_dir():
            return f"错误：目录不存在: {path}"
        items = []
        for item in sorted(target.iterdir()):
            if item.is_dir():
                items.append(f"[DIR]  {item.name}/")
            else:
                items.append(f"[FILE] {item.name} ({item.stat().st_size} bytes)")
        return "\n".join(items) if items else "目录为空"

    elif name == "file_search":
        pattern = (args.get("pattern") or "*").strip() or "*"
        search_type = args.get("search_type") or "all"
        results: list[str] = []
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
                        results.append(f"{item.name}" + (f" ({size} bytes)" if size >= 0 else "/"))
                    if is_dir:
                        _search(item, depth + 1)
            except (PermissionError, OSError):
                pass

        _search(workspace)
        if not results:
            return f"未找到匹配 {pattern} 的文件"
        return "\n".join(results)

    elif name == "run_command":
        command = (args.get("command") or "").strip()
        timeout = min(int(args.get("timeout") or 10), 30)
        if not command:
            return "错误：请提供命令"
        # 危险命令检查
        for pattern in _DANGEROUS_RE:
            if pattern.search(command.lower()):
                return "错误：命令被安全策略拦截"
        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(workspace),
            )
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            return f"错误：命令超时（{timeout}秒），已终止"
        except Exception as e:
            return f"错误：启动命令失败: {e}"
        stdout = _decode_output(stdout_b or b"")
        stderr = _decode_output(stderr_b or b"")
        # 截断
        if len(stdout) > 5000:
            stdout = stdout[:5000] + "\n...（输出已截断）"
        output = stdout
        if stderr.strip():
            output += f"\n[stderr]\n{stderr[:2000]}"
        if proc.returncode != 0:
            output = f"[退出码: {proc.returncode}]\n{output}"
        return output

    elif name == "web_fetch":
        url = (args.get("url") or "").strip()
        max_chars = int(args.get("max_chars") or 3000)
        if not url:
            return "错误：请提供 URL"
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return f"错误：只支持 http/https，不支持 {parsed.scheme}"
        if not parsed.netloc:
            return "错误：URL 不合法"
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
                resp.raise_for_status()
        except httpx.TimeoutException:
            return "错误：请求超时（15秒）"
        except Exception as e:
            return f"错误：请求失败: {e}"
        content_type = resp.headers.get("content-type", "")
        raw = resp.text
        # JSON
        if "json" in content_type or url.rstrip("/").endswith(".json"):
            import json as _json
            try:
                return _json.dumps(_json.loads(raw), indent=2, ensure_ascii=False)[:max_chars]
            except Exception:
                pass
        # HTML -> 纯文本
        if "html" in content_type or raw[:200].lower().startswith(("<!doctype", "<html")):
            try:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(raw, "lxml")
                for tag in soup(["script", "style", "noscript", "nav", "footer", "header"]):
                    tag.decompose()
                text = soup.get_text(separator="\n", strip=True)
                # 压缩多余空行
                text = re.sub(r"\n{3,}", "\n\n", text)
                if len(text) > max_chars:
                    text = text[:max_chars] + "\n...（已截断）"
                return text
            except ImportError:
                # 无 bs4，用正则去标签
                text = re.sub(r"<[^>]+>", "", raw)
                text = re.sub(r"\s+", " ", text).strip()
                return text[:max_chars]
        # 其他：直接返回文本
        if len(raw) > max_chars:
            raw = raw[:max_chars] + "\n...（已截断）"
        return raw

    elif name == "memory_search":
        if not memory_store:
            return "错误：记忆系统未初始化"
        keywords = (args.get("keywords") or "").strip()
        if not keywords:
            return "错误：请提供搜索关键词"
        results = memory_store.search(keywords)
        if not results:
            return "未找到匹配的记忆"
        return "\n".join(results)

    elif name == "memory_read":
        if not memory_store:
            return "错误：记忆系统未初始化"
        lines = memory_store.read_recent(10)
        if not lines:
            return "暂无记忆"
        return "\n".join(lines)

    else:
        return f"错误：未知工具 {name}"
