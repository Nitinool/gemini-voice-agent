"""MemoryStore - 记忆存储（从 CountBot 移植简化）.

格式：每行一条：日期|来源|内容
示例：2026-07-08|voice|用户喜欢吃辣；用户在 Shanghai

支持：
- append_entry(source, content) 追加一条
- search(keywords, max_results) 关键词 AND 搜索
- read_all() 全量读
- read_recent(count) 最近 N 条
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from loguru import logger


class MemoryStore:
    """记忆存储 - 单文件行式管理."""

    def __init__(self, memory_dir: Path):
        self.memory_dir = memory_dir
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.memory_file = memory_dir / "MEMORY.md"

    def _read_lines(self) -> list[str]:
        """读取所有记忆行."""
        if not self.memory_file.exists():
            return []
        content = self.memory_file.read_text(encoding="utf-8")
        if not content.strip():
            return []
        return content.strip().split("\n")

    def _write_lines(self, lines: list[str]) -> None:
        """写入所有记忆行."""
        self.memory_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def append_entry(self, source: str, content: str) -> int:
        """追加一条记忆. 返回行号（1-based）."""
        date_str = datetime.now().strftime("%Y-%m-%d")
        # 清理换行，压缩空格
        content = " ".join(content.replace("\n", " ").replace("\r", " ").split())
        entry = f"{date_str}|{source}|{content}"
        lines = self._read_lines()
        lines.append(entry)
        self._write_lines(lines)
        logger.info(f"MemoryStore: appended entry (line {len(lines)}): {entry[:80]}")
        return len(lines)

    def search(self, keywords: str, max_results: int = 15) -> list[str]:
        """关键词搜索（空格分隔，AND 匹配）."""
        words = [w.lower() for w in keywords.split() if w]
        if not words:
            return []
        results = []
        for line in self._read_lines():
            line_lower = line.lower()
            if all(w in line_lower for w in words):
                results.append(line)
                if len(results) >= max_results:
                    break
        return results

    def read_all(self) -> str:
        """读取全部记忆."""
        if not self.memory_file.exists():
            return ""
        return self.memory_file.read_text(encoding="utf-8")

    def read_recent(self, count: int = 20) -> list[str]:
        """读取最近 N 条."""
        lines = self._read_lines()
        return lines[-count:] if lines else []
