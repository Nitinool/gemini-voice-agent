"""task_store.py - 后台任务记录的持久化存储（跨 agent/session 统一）.

设计要点：
- 单一共享文件 data/tasks/tasks.json（dict task_id -> record），原子 tmp->replace 写。
  任务天然跨 agent/session（前端要"一块展示"），用单一 store 比 per-agent 目录更贴合。
- 与 SessionManager/MemoryStore 同构：纯数据 + 磁盘，零 RTVI/pipeline 依赖。
- 启动时把 status=running 的任务标成 interrupted（进程重启中断），避免前端干等。
- complete/fail 对找不到的 record 静默返回 None：删任务后孤儿协程完成时无害丢弃。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger

# 状态枚举（字符串，便于 JSON 序列化 + 前端直用）
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_INTERRUPTED = "interrupted"


@dataclass
class TaskRecord:
    """单条后台任务记录."""

    task_id: str
    agent_id: str
    agent_name: str
    agent_emoji: str
    session_id: str       # 任务发起时所属会话（点击任务跳回该会话）
    task: str
    status: str           # running | done | failed | interrupted
    result: str
    error: str            # failed/interrupted 原因
    started_at: str       # HH:MM:SS（展示用，沿用旧约定）
    completed_at: str     # HH:MM:SS
    unread: bool          # 完成后未查看 -> True；念过/手动查看 -> False
    progress: str = ""    # 进度描述（不持久化，from_dict 默认空）
    created_iso: str = ""  # 完整 ISO 时间戳，仅用于排序

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "agent_emoji": self.agent_emoji,
            "session_id": self.session_id,
            "task": self.task,
            "status": self.status,
            "result": self.result,
            "error": self.error,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "unread": self.unread,
            "progress": self.progress,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "TaskRecord":
        return cls(
            task_id=str(d.get("task_id", "")),
            agent_id=str(d.get("agent_id", "")),
            agent_name=str(d.get("agent_name", "")),
            agent_emoji=str(d.get("agent_emoji", "🤖")),
            session_id=str(d.get("session_id", "")),
            task=str(d.get("task", "")),
            status=str(d.get("status", STATUS_RUNNING)),
            result=str(d.get("result", "")),
            error=str(d.get("error", "")),
            started_at=str(d.get("started_at", "")),
            completed_at=str(d.get("completed_at", "")),
            unread=bool(d.get("unread", False)),
            progress="",  # 不从磁盘恢复 progress
            created_iso=str(d.get("created_iso", "")),
        )


def _now_hms() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _now_iso() -> str:
    # 保留微秒：作为排序键，同秒内创建的任务也能正确分先后
    return datetime.now().isoformat()


class TaskStore:
    """持久化后台任务记录（跨 agent/session 统一）."""

    def __init__(self, data_dir: Path):
        self._dir = data_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._path = self._dir / "tasks.json"
        self._tasks: dict[str, TaskRecord] = {}
        self._load()
        self._mark_interrupted_on_startup()

    # ===================== load / persist =====================

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"TaskStore: failed to load {self._path}: {e}, starting empty")
            return
        if not isinstance(data, dict):
            return
        for tid, rec in data.items():
            if isinstance(rec, dict):
                r = TaskRecord.from_dict(rec)
                self._tasks[r.task_id or str(tid)] = r
        logger.info(f"TaskStore: loaded {len(self._tasks)} task(s)")

    def _persist(self) -> None:
        try:
            tmp = self._path.with_suffix(".json.tmp")
            payload = {tid: r.to_dict() for tid, r in self._tasks.items()}
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(self._path)
        except OSError as e:
            logger.warning(f"TaskStore: failed to persist: {e}")

    def _mark_interrupted_on_startup(self) -> None:
        """启动清理：上一次进程里 running 的任务标成 interrupted."""
        changed = False
        now = _now_hms()
        for r in self._tasks.values():
            if r.status == STATUS_RUNNING:
                r.status = STATUS_INTERRUPTED
                r.error = "进程重启，任务中断"
                r.completed_at = now
                r.unread = True
                changed = True
        if changed:
            self._persist()
            logger.info("TaskStore: marked interrupted tasks on startup")

    # ===================== CRUD =====================

    def create(
        self, *, agent_id: str, agent_name: str, agent_emoji: str, session_id: str, task: str
    ) -> TaskRecord:
        tid = uuid.uuid4().hex[:8]
        now = _now_hms()
        rec = TaskRecord(
            task_id=tid,
            agent_id=agent_id,
            agent_name=agent_name,
            agent_emoji=agent_emoji,
            session_id=session_id,
            task=task,
            status=STATUS_RUNNING,
            result="",
            error="",
            started_at=now,
            completed_at="",
            unread=False,
            created_iso=_now_iso(),
        )
        self._tasks[tid] = rec
        self._persist()
        return rec

    def complete(self, task_id: str, result: str, spoken: bool) -> TaskRecord | None:
        """标记完成。spoken=True 表示已念给用户（-> 已查看）。"""
        r = self._tasks.get(task_id)
        if r is None:
            return None
        r.status = STATUS_DONE
        r.result = result or ""
        r.completed_at = _now_hms()
        r.unread = not spoken
        self._persist()
        return r

    def fail(self, task_id: str, error: str) -> TaskRecord | None:
        r = self._tasks.get(task_id)
        if r is None:
            return None
        r.status = STATUS_FAILED
        r.error = error or ""
        r.completed_at = _now_hms()
        r.unread = True
        self._persist()
        return r

    def mark_viewed(self, task_id: str) -> TaskRecord | None:
        r = self._tasks.get(task_id)
        if r is None:
            return None
        if r.unread:
            r.unread = False
            self._persist()
        return r

    def update_progress(self, task_id: str, progress: str) -> None:
        """更新任务进度（不持久化，仅内存 + 前端展示）。"""
        r = self._tasks.get(task_id)
        if r and r.status == "running":
            r.progress = progress

    def delete(self, task_id: str) -> bool:
        if task_id in self._tasks:
            del self._tasks[task_id]
            self._persist()
            return True
        return False

    def delete_by_session(self, session_id: str) -> int:
        """会话删除时级联清理其下任务（避免点击指向已删会话的孤儿任务）."""
        to_del = [tid for tid, r in self._tasks.items() if r.session_id == session_id]
        for tid in to_del:
            del self._tasks[tid]
        if to_del:
            self._persist()
        return len(to_del)

    def get(self, task_id: str) -> TaskRecord | None:
        return self._tasks.get(task_id)

    def list_all(self) -> list[TaskRecord]:
        """全部任务，最新在前（按 created_iso 降序，跨天正确）."""
        return sorted(self._tasks.values(), key=lambda r: r.created_iso, reverse=True)
