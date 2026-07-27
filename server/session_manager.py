"""会话管理（单角色版）.

核心模型：
- **会话**是独立实体，每个会话有唯一 session_id、自己的 messages 历史。
- **单一角色**（英文 persona），system prompt 固定，不再切换 persona。
- pipeline 共享一个 LLMContext 对象，切换会话时 set_messages 整体替换（不换对象）。

持久化：
    data/sessions/index.json   会话列表元数据
    data/sessions/<sid>.json   单会话完整数据（含 messages）
    文件损坏一律当空，不崩。
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger

from pipecat.processors.aggregators.llm_context import LLMContext


@dataclass
class SessionMeta:
    """会话元数据（index.json 里每条）."""
    session_id: str
    title: str
    created_at: str
    updated_at: str
    # agent 配置（每个 session 绑定一个 agent 角色）
    agent_id: str = "main"
    agent_name: str = "豆包"
    agent_emoji: str = "🤖"
    system_prompt: str = ""
    tts_voice: str = "zh_female_vv_uranus_bigtts"

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "agent_emoji": self.agent_emoji,
            "system_prompt": self.system_prompt,
            "tts_voice": self.tts_voice,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SessionMeta":
        return cls(
            session_id=str(d.get("session_id", "")),
            title=str(d.get("title", "新会话")),
            created_at=str(d.get("created_at", "")),
            updated_at=str(d.get("updated_at", "")),
            agent_id=str(d.get("agent_id", "main")),
            agent_name=str(d.get("agent_name", "豆包")),
            agent_emoji=str(d.get("agent_emoji", "🤖")),
            system_prompt=str(d.get("system_prompt", "")),
            tts_voice=str(d.get("tts_voice", "zh_female_vv_uranus_bigtts")),
        )


class SessionManager:
    """单 agent 会话管理器：会话 CRUD + 持久化 + replay.

    每个 agent 实例化一个 SessionManager，各自独立 context / sessions 目录 / system prompt。
    多 agent 隔离靠「一人一个 SM」，不靠 swap_context。
    """

    def __init__(
        self,
        llm_context: LLMContext,
        system_prompt: str,
        data_dir: Path | None = None,
        greeting_prompts: set[str] | None = None,
        agent_id: str = "main",
        agent_name: str = "豆包",
        agent_emoji: str = "🤖",
        tts_voice: str = "zh_female_vv_uranus_bigtts",
    ):
        self._context: LLMContext = llm_context
        self._system_prompt: str = system_prompt
        self._greeting_prompts: set[str] = greeting_prompts or set()
        # agent 元数据（每个新建会话自动带上）
        self._agent_id: str = agent_id
        self._agent_name: str = agent_name
        self._agent_emoji: str = agent_emoji
        self._tts_voice: str = tts_voice
        # 会话：session_id -> messages（内存缓存）
        self._sessions: dict[str, list[dict[str, Any]]] = {}
        # 会话元数据列表（按 updated_at 降序，最新的在前）
        self._session_metas: list[SessionMeta] = []
        # 当前 active 会话
        self._active_session_id: str = ""

        self._sessions_dir: Path = data_dir or (Path(__file__).resolve().parent.parent / "data" / "sessions")
        self._sessions_dir.mkdir(parents=True, exist_ok=True)
        self._index_path = self._sessions_dir / "index.json"

        self._load_sessions_index()
        self._activate_initial_session()

    # ===================== 会话初始化 =====================

    def _initial_messages(self) -> list[dict[str, Any]]:
        """初始化 messages（空列表）.

        Gemini Live 的 system prompt 走 settings.system_instruction，不放进 context
        （context 里放 system 消息会被 Live API 当成 history seed，且可能被转成 user turn）。
        context 只存对话轮（user/assistant）。
        """
        return []

    def _validated_messages(self, msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """校验/规整 messages：去掉残留的 system 头（旧版本持久化数据可能带）."""
        if not msgs:
            return []
        first = msgs[0]
        if isinstance(first, dict) and first.get("role") == "system":
            # 旧数据残留的 system 头，丢弃（system prompt 已改由 system_instruction 提供）
            return msgs[1:] if len(msgs) > 1 else []
        return msgs

    # ===================== 会话索引持久化 =====================

    def _load_sessions_index(self) -> None:
        if not self._index_path.exists():
            self._session_metas = []
            return
        try:
            with open(self._index_path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                self._session_metas = [SessionMeta.from_dict(d) for d in data if isinstance(d, dict)]
            else:
                self._session_metas = []
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"Failed to load sessions index: {e}, starting empty")
            self._session_metas = []
        self._session_metas.sort(key=lambda m: m.updated_at, reverse=True)

    def _persist_index(self) -> None:
        try:
            tmp = self._index_path.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump([m.to_dict() for m in self._session_metas], f, ensure_ascii=False, indent=2)
            tmp.replace(self._index_path)
        except OSError as e:
            logger.warning(f"Failed to persist sessions index: {e}")

    def _session_path(self, sid: str) -> Path:
        return self._sessions_dir / f"{sid}.json"

    def _load_session_messages(self, sid: str) -> list[dict[str, Any]] | None:
        path = self._session_path(sid)
        if not path.exists():
            return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            msgs = data.get("messages") if isinstance(data, dict) else None
            if not isinstance(msgs, list):
                logger.warning(f"Session file {sid} malformed, ignoring")
                return None
            return msgs
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"Failed to load session {sid}: {e}, treating as empty")
            return None

    def _persist_session(self, sid: str, messages: list[dict[str, Any]], meta: SessionMeta) -> None:
        path = self._session_path(sid)
        try:
            tmp = path.with_suffix(".json.tmp")
            payload = {
                "session_id": sid,
                "title": meta.title,
                "created_at": meta.created_at,
                "updated_at": meta.updated_at,
                "messages": messages,
            }
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            tmp.replace(path)
        except OSError as e:
            logger.warning(f"Failed to persist session {sid}: {e}")

    def _delete_session_disk(self, sid: str) -> None:
        try:
            self._session_path(sid).unlink(missing_ok=True)
        except OSError as e:
            logger.warning(f"Failed to delete session file {sid}: {e}")

    # ===================== 会话生命周期 =====================

    def _activate_initial_session(self) -> None:
        if self._session_metas:
            self._activate_session(self._session_metas[0].session_id)
        else:
            self.new_session()

    def _activate_session(self, sid: str) -> bool:
        meta = next((m for m in self._session_metas if m.session_id == sid), None)
        if meta is None:
            return False
        self._persist_active_if_any()
        msgs = self._sessions.get(sid)
        if msgs is None:
            disk = self._load_session_messages(sid)
            if disk is not None:
                msgs = self._validated_messages(disk)
            else:
                msgs = self._initial_messages()
            self._sessions[sid] = msgs
        else:
            msgs = self._validated_messages(msgs)
            self._sessions[sid] = msgs
        self._context.set_messages(msgs)
        self._active_session_id = sid
        logger.info(f"Activated session {sid} ({meta.title})")
        return True

    def new_session(self) -> SessionMeta:
        self._persist_active_if_any()
        sid = uuid.uuid4().hex[:12]
        now = _now_iso()
        meta = SessionMeta(
            session_id=sid,
            title="新会话",
            created_at=now,
            updated_at=now,
            agent_id=self._agent_id,
            agent_name=self._agent_name,
            agent_emoji=self._agent_emoji,
            tts_voice=self._tts_voice,
        )
        msgs = self._initial_messages()
        self._sessions[sid] = msgs
        self._session_metas.insert(0, meta)
        self._persist_session(sid, msgs, meta)
        self._persist_index()
        self._context.set_messages(msgs)
        self._active_session_id = sid
        logger.info(f"Created new session {sid}")
        return meta

    def switch_session(self, sid: str) -> SessionMeta | None:
        if sid == self._active_session_id:
            return self.active_session_meta
        if not self._activate_session(sid):
            return None
        return self.active_session_meta

    def delete_session(self, sid: str) -> bool:
        meta = next((m for m in self._session_metas if m.session_id == sid), None)
        if meta is None:
            return False
        self._session_metas = [m for m in self._session_metas if m.session_id != sid]
        self._sessions.pop(sid, None)
        self._delete_session_disk(sid)
        self._persist_index()
        logger.info(f"Deleted session {sid}")
        if sid == self._active_session_id:
            if self._session_metas:
                self._activate_session(self._session_metas[0].session_id)
            else:
                self.new_session()
        return True

    def list_sessions(self) -> list[dict[str, Any]]:
        return [m.to_dict() for m in self._session_metas]

    # ===================== 持久化当前会话 =====================

    def _persist_active_if_any(self) -> None:
        if not self._active_session_id:
            return
        meta = self.active_session_meta
        if meta is None:
            return
        self._sync_context_to_session()
        msgs = self._sessions.get(self._active_session_id, [])
        meta.updated_at = _now_iso()
        meta.title = self._derive_title(msgs, meta.title)
        self._persist_session(self._active_session_id, msgs, meta)
        self._session_metas.sort(key=lambda m: m.updated_at, reverse=True)
        self._persist_index()

    def _sync_context_to_session(self) -> None:
        """把 LLMContext messages 同步回会话缓存."""
        if not self._active_session_id:
            return
        self._sessions[self._active_session_id] = list(self._context.messages)

    def _derive_title(self, msgs: list[dict[str, Any]], current: str) -> str:
        if current and current != "新会话":
            return current
        for m in msgs:
            if not isinstance(m, dict) or m.get("role") != "user":
                continue
            content = m.get("content", "")
            if not isinstance(content, str):
                continue
            content = content.strip()
            if not content:
                continue
            if content in self._greeting_prompts:
                continue
            if content.startswith("[转交自"):
                continue
            return content[:20]
        return current or "新会话"

    def rename_session(self, sid: str, title: str) -> SessionMeta | None:
        meta = next((m for m in self._session_metas if m.session_id == sid), None)
        if meta is None:
            return None
        meta.title = (title or "").strip() or "新会话"
        meta.title = meta.title[:50]
        meta.updated_at = _now_iso()
        self._session_metas.sort(key=lambda m: m.updated_at, reverse=True)
        self._persist_index()
        msgs = self._sessions.get(sid)
        if msgs is not None:
            self._persist_session(sid, msgs, meta)
        logger.info(f"Renamed session {sid} -> {meta.title}")
        return meta

    def persist_active(self) -> None:
        self._persist_active_if_any()

    # ===================== replay（供前端历史回放）=====================

    def replay_messages(self, session_id: str | None = None) -> list[dict[str, Any]]:
        sid = session_id or self._active_session_id
        msgs = self._sessions.get(sid, [])
        replay: list[dict[str, Any]] = []
        skipped_greeting = False
        for m in msgs:
            if not isinstance(m, dict):
                continue
            if m.get("role") not in ("user", "assistant"):
                continue
            content = m.get("content", "")
            if isinstance(content, list):
                text_parts = [
                    p.get("text", "")
                    for p in content
                    if isinstance(p, dict) and p.get("type") == "text"
                ]
                content = " ".join(text_parts).strip()
            if not isinstance(content, str) or not content:
                continue
            if not skipped_greeting and m.get("role") == "user" and content in self._greeting_prompts:
                skipped_greeting = True
                continue
            if content.startswith("[转交自"):
                continue
            replay.append({"role": m["role"], "content": content})
        return replay

    # ===================== 查询 =====================

    @property
    def context(self) -> LLMContext:
        return self._context

    @property
    def active_session_id(self) -> str:
        return self._active_session_id

    @property
    def active_session_meta(self) -> SessionMeta | None:
        return next((m for m in self._session_metas if m.session_id == self._active_session_id), None)

    def reset(self) -> None:
        for meta in list(self._session_metas):
            self._delete_session_disk(meta.session_id)
        self._session_metas = []
        self._sessions = {}
        try:
            self._index_path.unlink(missing_ok=True)
        except OSError:
            pass
        self.new_session()
        logger.info("SessionManager reset, created fresh session")


def _now_iso() -> str:
    from datetime import datetime
    return datetime.now().replace(microsecond=0).isoformat()
