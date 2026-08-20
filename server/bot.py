"""gemini-voice-agent - Gemini Live 端到端实时语音（原生 function calling）.

架构：
- pipeline: transport.input -> user_agg -> GeminiLiveLLMService -> assistant_agg -> transport.output
- tools: weather / memory / file / delegate_task 等通过 register_main_tools 注册（原生 function calling）
- 切 agent: LLMUpdateSettingsFrame（换 system_instruction）
- greeting: LLMMessagesAppendFrame

模型：gemini-3.1-flash-live-preview（native-audio，自动选语言，不支持显式 language_code）
中文：靠 system_instruction（中文）+ voice=Aoede，不设 language

启动：
    uv run python server\\bot.py -t webrtc
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from loguru import logger

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    InputTextRawFrame,
    LLMMessagesAppendFrame,
    LLMTextFrame,
    LLMUpdateSettingsFrame,
    TTSStoppedFrame,
    TranscriptionFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frameworks.rtvi import models as RTVI
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from pipecat.processors.frameworks.rtvi.models import (
    BotOutputMessage,
    BotOutputMessageData,
    SpokenProgressData,
)
from pipecat.runner.types import RunnerArguments, SmallWebRTCRunnerArguments
from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService, GeminiVADParams
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.utils.string import match_endofsentence
from pipecat.workers.runner import WorkerRunner

from agents import AgentConfig, load_agents_config
from agents.main_agent import register_main_tools
from latency_observer import ExtendedLatencyObserver
from memory_store import MemoryStore
from session_manager import SessionManager
from task_store import TaskStore

load_dotenv(override=True)

_GREETING = "你好，请用一句简短的话向我打招呼并介绍你自己。"

_LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
_LOG_DIR.mkdir(exist_ok=True)
_FILE_SINK_ADDED = False

# 由 offer 中间件从 /api/offer?session=&agent= query param 设置，run_bot 读取。
# 用于在 Gemini 连接前激活目标会话（避免 seed 错会话）。
_TARGET_SESSION: str | None = None
_TARGET_AGENT: str | None = None


def _ensure_file_log_sink() -> None:
    global _FILE_SINK_ADDED
    if _FILE_SINK_ADDED:
        return
    from datetime import datetime

    logger.add(
        _LOG_DIR / f"bot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log",
        rotation="10 MB", retention=10, encoding="utf-8", enqueue=True, level="DEBUG",
    )
    logger.disable("aiortc.codecs.vpx")
    _FILE_SINK_ADDED = True


def _load_runtime_mode(project_root: Path) -> str:
    """读 data/runtime_config.json 的 mode 字段（gemini_live | cascaded）."""
    path = project_root / "data" / "runtime_config.json"
    if not path.exists():
        return "gemini_live"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("mode", "gemini_live")
    except (json.JSONDecodeError, OSError):
        return "gemini_live"


def _filter_switch_agent_msgs(messages):
    """从消息列表中移除 switch_agent 的 function_call / function_response / tool_calls。

    用 JSON 序列化后检查 'switch_agent' 字符串，格式无关（dict / Content 对象都能处理）。
    """
    import json as _json
    result = []
    for m in messages:
        try:
            s = _json.dumps(m, default=str, ensure_ascii=False)
            if "switch_agent" in s:
                continue
        except Exception:
            pass
        result.append(m)
    return result


def _clean_context_messages(messages):
    """清理 context 消息：移除 <noise>、所有 function_call/function_response。

    <noise> 是 Gemini VAD 对背景噪音的转写，2.5 模型 seed 时会报 1007 invalid argument。
    function_call/function_response 是工具执行痕迹，seed 时不需要（bot 的文字回复已包含结果）。
    """
    import json as _json
    result = []
    for m in messages:
        try:
            s = _json.dumps(m, default=str, ensure_ascii=False)
            # 跳过 noise
            if "<noise>" in s:
                continue
            # 跳过 function_call / function_response
            if "function_call" in s or "function_response" in s or "tool_calls" in s:
                continue
        except Exception:
            pass
        result.append(m)
    return result


def _clean_and_persist(sm):
    """持久化 session，先清理 <noise> + 所有 function_call/function_response + switch_agent。"""
    if not sm.active_session_id:
        return
    sm._sync_context_to_session()
    sid = sm.active_session_id
    msgs = sm._sessions.get(sid, [])
    # 清理 noise + function calls（_clean_context_messages 已涵盖 function_call/response/switch_agent）
    filtered = _clean_context_messages(msgs)
    sm._sessions[sid] = filtered
    meta = sm.active_session_meta
    if meta is None:
        return
    from datetime import datetime
    meta.updated_at = datetime.now().replace(microsecond=0).isoformat()
    meta.title = sm._derive_title(filtered, meta.title)
    sm._persist_session(sid, filtered, meta)
    sm._session_metas.sort(key=lambda m: m.updated_at, reverse=True)
    sm._persist_index()


def _build_system_prompt(base_prompt, memory_store=None):
    prompt = base_prompt
    if memory_store:
        recent = memory_store.read_recent(count=20)
        if recent:
            prompt += "\n\n## 记忆\n以下是用户的重要信息，请参考：\n" + "\n".join(f"- {line}" for line in recent)
    return prompt


def _cfg_to_dict(cfg: AgentConfig) -> dict:
    return {
        "id": cfg.id, "name": cfg.name, "emoji": cfg.emoji, "type": cfg.type,
        "llm": {"base_url": cfg.llm_base_url, "model": cfg.llm_model, "thinking_disabled": cfg.thinking_disabled},
        "tts": {"provider": "gemini", "voice": cfg.tts_voice},
        "doubao_speaker": cfg.doubao_speaker,
        "system_prompt": cfg.system_prompt, "tools": cfg.tools,
        "worker": {"model": cfg.worker.model, "system_prompt": cfg.worker.system_prompt} if cfg.worker else None,
    }


# ---- 工具：见 agents/main_agent.py 的 register_main_tools（weather/memory/file/delegate_task 等）----


class S2SBotOutputObserver(BaseObserver):
    """s2s 服务的 BotOutput 桥接器 + 流式字幕 + turn 边界.

    s2s 服务（GeminiLiveLLMService）不发 UserStartedSpeaking/UserStoppedSpeaking 帧，
    前端 usePipecatConversation 无法按轮定稿消息（user 消息全挤一起，bot 也跟着挤）。
    之前用 FrameProcessor 注入这两个帧，但与 assistant_agg 的 real-time turn 状态机冲突
    （_bot_is_speaking/_user_speaking 被打乱，导致工具结果的 context frame push 被 defer，
    send_tool_response 不发出 -> Gemini 等工具结果卡死 -> VAD 反复 interrupted）。

    解法：用 observer 直接发 RTVI 的 user-started/stopped-speaking 事件（不推 frame 进 pipeline，
    不碰 aggregator）：
    - TranscriptionFrame（语音输入）-> user-started-speaking
    - InputTextRawFrame（文字输入 / delegate_task 结果回念）-> user-started-speaking
      （文字输入不走 TranscriptionFrame，需单独监听，否则前端无轮次边界 -> 消息挤一起）
    - BotStartedSpeakingFrame（bot 回应）-> user-stopped-speaking

    同时桥接 BotOutput：监听 LLMTextFrame（output_transcription），按句流式发 BotOutput。
    - spoken_progress.remaining_text="" 标记已 spoken，避免前端 un-finalize 复用。
    - 去 CJK 汉字相邻空格。TTSStoppedFrame flush 剩余 + logger.info 整轮日志。
    """

    _CJK = r"一-鿿"
    _CJK_SPACES_RE = re.compile(rf"\s+(?=[{_CJK}])|(?<=[{_CJK}])\s+")

    def __init__(self, rtvi, on_turn_complete=None):
        super().__init__()
        self._rtvi = rtvi
        self._on_turn_complete = on_turn_complete
        self._buf = ""       # 按句累计
        self._turn = ""      # 整轮文本（日志用）
        self._seen: set[int] = set()
        self._user_turn = False

    @classmethod
    def _strip_cjk_spaces(cls, text: str) -> str:
        return cls._CJK_SPACES_RE.sub("", text)

    async def on_push_frame(self, data: FramePushed):
        frame = data.frame
        if isinstance(frame, (TranscriptionFrame, InputTextRawFrame)):
            # user 开始说话/打字：发 user-started-speaking 事件，让前端定稿上一条 + 开新 user 消息
            if not self._user_turn:
                self._user_turn = True
                await self._rtvi.push_transport_message(RTVI.UserStartedSpeakingMessage())
        elif isinstance(frame, BotStartedSpeakingFrame):
            # bot 开始回应：发 user-stopped-speaking 事件，让前端定稿 user 消息
            if self._user_turn:
                self._user_turn = False
                await self._rtvi.push_transport_message(RTVI.UserStoppedSpeakingMessage())
        elif isinstance(frame, LLMTextFrame):
            if frame.id in self._seen:
                return
            self._seen.add(frame.id)
            self._buf += frame.text
            self._turn += frame.text
            while True:
                end = match_endofsentence(self._buf)
                if not end:
                    break
                sentence = self._buf[:end]
                self._buf = self._buf[end:]
                text = self._strip_cjk_spaces(sentence)
                if text:
                    await self._send_bot_output(text)
        elif isinstance(frame, TTSStoppedFrame):
            if self._buf.strip():
                text = self._strip_cjk_spaces(self._buf)
                if text:
                    await self._send_bot_output(text)
            if self._turn.strip():
                logger.info(f"[Bot reply] {self._strip_cjk_spaces(self._turn)}")
            self._buf = ""
            self._turn = ""
            self._seen.clear()
            # 每轮回复完成后立即持久化 session（避免断连时丢失最后一轮回复）
            if self._on_turn_complete:
                await self._on_turn_complete()

    async def _send_bot_output(self, text: str):
        message = BotOutputMessage(
            data=BotOutputMessageData(
                text=text,
                spoken=True,
                aggregated_by="sentence",
                will_be_spoken=True,
                spoken_status="completed",
                spoken_progress=SpokenProgressData(accumulated_text=text, remaining_text=""),
            )
        )
        await self._rtvi.push_transport_message(message, exclude_none=True)


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    _project_root = Path(__file__).resolve().parent.parent

    configs = load_agents_config(_project_root / "data" / "agents_config.json")
    main_cfg = configs[0]
    logger.info(f"Agents: {[c.id for c in configs]}")

    memory_store = MemoryStore(_project_root / "data" / "memory")
    files_dir = _project_root / "data" / "files"
    task_store = TaskStore(_project_root / "data" / "tasks")

    # 预建所有 agent 的 prompt
    agent_by_id: dict[str, AgentConfig] = {}
    agent_prompt_by_id: dict[str, str] = {}
    for cfg in configs:
        agent_by_id[cfg.id] = cfg
        agent_prompt_by_id[cfg.id] = _build_system_prompt(cfg.system_prompt, memory_store)

    # 从 offer query param 设置的目标（中间件 _capture_target 写入模块级变量）。
    # 关键：Gemini Live 只在首次 _handle_context -> _create_initial_response 时 seed 一次历史，
    # 之后改 main_context 不会 re-seed。所以必须在 Gemini 连接前把目标 session 载入 main_context，
    # 否则 Gemini 永远 seed init 时最新的那个会话，切会话后 LLM 仍记得旧会话。
    target_agent = _TARGET_AGENT
    target_session = _TARGET_SESSION
    logger.info(f"Target: agent={target_agent}, session={target_session or '(default)'}")
    effective_agent = target_agent if (target_agent and target_agent in agent_by_id) else main_cfg.id
    effective_cfg = agent_by_id[effective_agent]

    # 读取 Gemini API 配置
    gemini_cfg_path = _project_root / "data" / "gemini_config.json"
    gemini_cfg: dict[str, Any] = {}
    if gemini_cfg_path.exists():
        try:
            gemini_cfg = json.loads(gemini_cfg_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"Failed to load gemini_config.json: {e}")
    logger.info(f"Gemini config: model={gemini_cfg.get('model', 'gemini-3.1-flash-live-preview')}")

    # Gemini Live service（用 effective agent 的 system_instruction + gemini_config 的参数）
    _g_model = gemini_cfg.get("model", "gemini-3.1-flash-live-preview")
    _is_25 = "2.5" in _g_model
    _settings_kwargs: dict[str, Any] = {
        "model": _g_model,
        "voice": gemini_cfg.get("voice", "Aoede"),
        "system_instruction": agent_prompt_by_id[effective_agent],
        "vad": GeminiVADParams(
            silence_duration_ms=gemini_cfg.get("vad_silence_duration_ms", 500),
            prefix_padding_ms=gemini_cfg.get("vad_prefix_padding_ms") or None,
        ),
        "context_window_compression": {"enabled": gemini_cfg.get("context_window_compression", True)},
    }
    # language：3.1 支持 ZH_CN，2.5 native audio 不支持语言码（自动检测），不传
    if not _is_25:
        _settings_kwargs["language"] = Language.ZH_CN
    # temperature（Live API 只支持 temperature/top_k/top_p/max_output_tokens）
    if gemini_cfg.get("temperature") is not None:
        _settings_kwargs["temperature"] = gemini_cfg["temperature"]
    # thinking：3.1 用 thinkingLevel，2.5 用 thinkingBudget（0=禁用则不传）
    if _is_25:
        _tb = gemini_cfg.get("thinking_budget", 0)
        if _tb and _tb > 0:
            _settings_kwargs["thinking"] = {"thinking_budget": _tb}
    else:
        _settings_kwargs["thinking"] = {"thinking_level": gemini_cfg.get("thinking_level", "minimal")}
    # 2.5 专属：情感对话 + 主动音频（需要 v1alpha API 版本）
    _need_v1alpha = False
    if _is_25:
        if gemini_cfg.get("enable_affective_dialog"):
            _settings_kwargs["enable_affective_dialog"] = True
            _need_v1alpha = True
        if gemini_cfg.get("proactive_audio"):
            _settings_kwargs["proactivity"] = {"proactive_audio": True}
            _need_v1alpha = True

    # v1alpha API（情感对话/主动音频需要；pipecat 默认 v1beta 不支持这些字段）
    _service_kwargs: dict[str, Any] = {
        "api_key": os.environ["GEMINI_API_KEY"],
        "settings": GeminiLiveLLMService.Settings(**_settings_kwargs),
    }
    if _need_v1alpha:
        _service_kwargs["http_options"] = {"api_version": "v1alpha"}
        logger.info("Using v1alpha API for affective_dialog/proactive_audio")

    main_service = GeminiLiveLLMService(**_service_kwargs)

    agent_sm_by_id: dict[str, SessionManager] = {}
    agent_context_by_id: dict[str, LLMContext] = {}
    for cfg in configs:
        ctx = LLMContext()  # 不加 system message（Gemini Live 用 system_instruction，避免被转成 user 消息）
        agent_context_by_id[cfg.id] = ctx
        agent_sm_by_id[cfg.id] = SessionManager(
            ctx, system_prompt=agent_prompt_by_id[cfg.id],
            data_dir=_project_root / "data" / "sessions" / cfg.id,
            greeting_prompts={_GREETING, ""},
            agent_id=cfg.id, agent_name=cfg.name, agent_emoji=cfg.emoji, tts_voice=cfg.tts_voice,
        )

    state: dict[str, Any] = {"agent_id": effective_agent, "cfg": effective_cfg}
    greeted_agents: set[str] = set()

    def active_sm() -> SessionManager:
        return agent_sm_by_id[state["agent_id"]]

    main_context = agent_context_by_id[effective_agent]
    # 激活目标 session（在 Gemini seed 前载入 main_context）
    if target_session:
        sm = active_sm()
        if sm.switch_session(target_session) is None:
            logger.warning(f"Target session {target_session} not found, using default active session")
    # 清理 main_context：移除 <noise> + function_call/function_response（2.5 seed 时会报 1007）
    _clean_msgs = _clean_context_messages(list(main_context.messages))
    main_context.set_messages(_clean_msgs)
    logger.info(f"Context cleaned: {len(_clean_msgs)}/{len(_clean_msgs)} messages (noise+function_calls removed)")
    # 这个赋值不能删：_ready_for_realtime_input 靠 _create_initial_response 置位，要求 _context 已存在。
    main_service._context = main_context

    async def on_task_complete(task_id: str, result: str):
        """worker 完成：落库 + 通知前端；仅当用户正停在该任务的 agent+session 时才念结果。"""
        rec = task_store.get(task_id)
        if rec is None:
            return
        spoken = (
            state["agent_id"] == rec.agent_id
            and active_sm().active_session_id == rec.session_id
        )
        task_store.complete(task_id, result, spoken=spoken)
        await push_tasks_update()
        if spoken:
            # 3.1 兼容：InputTextRawFrame -> send_realtime_input 触发 bot 回应。
            # 不写 main_context（避免多次 delegate 后 context 膨胀触发 1006），
            # bot 念出的回应由 assistant aggregator 写进 context。
            text = f"后台 worker 完成任务，结果：\n{result}\n请念给用户听。"
            logger.info(f"[on_task_complete] task={task_id} spoken (agent={rec.agent_id}, session={rec.session_id})")
            await main_worker.queue_frame(InputTextRawFrame(text=text))

    async def on_task_failed(task_id: str, error: str):
        task_store.fail(task_id, error)
        await push_tasks_update()
        logger.warning(f"[on_task_failed] task={task_id} error={error}")

    async def push_tasks_update():
        await main_worker.queue_frames([RTVIServerMessageFrame(data={"type": "tasks_update", "tasks": [t.to_dict() for t in task_store.list_all()]})])

    async def on_voice_switch_agent(agent_id: str, session_id: str):
        """语音切角色：推 RTVI 消息让前端 reload 到目标 agent。"""
        logger.info(f"[voice_switch_agent] -> agent={agent_id}, session={session_id}")
        await main_worker.queue_frames([RTVIServerMessageFrame(data={
            "type": "voice_switch_agent",
            "agent_id": agent_id,
            "session_id": session_id,
        })])

    # 注册真实工具（weather/memory/file/delegate_task 等）的 handler + 把 schema 写进 context
    register_main_tools(
        main_service, memory_store, agent_by_id,
        lambda: state["agent_id"],
        lambda: active_sm().active_session_id,
        task_store, on_task_complete, on_task_failed, push_tasks_update,
        on_voice_switch_agent, main_context, files_dir,
    )

    # context aggregator：把工具结果写回 context 并触发 send_tool_response
    # （Live API 不自动处理工具响应，必须手动 send_tool_response，由 _process_completed_function_calls 在 context 更新时发）
    # realtime_service_mode=True：官方文档对 s2s 服务推荐显式开启（虽然 service metadata 也能自动检测，
    # 但显式更稳，避免首帧时序导致 realtime 模式没及时开）。
    aggregators = LLMContextAggregatorPair(main_context, realtime_service_mode=True)

    # pipeline: input -> user_agg -> GeminiLiveLLMService -> assistant_agg -> output
    # turn 边界 + BotOutput 由 S2SBotOutputObserver 用 RTVI 事件直接发，不在此注入帧（避免与 aggregator 冲突）
    pipeline = Pipeline([
        transport.input(),
        aggregators.user(),
        main_service,
        aggregators.assistant(),
        transport.output(),
    ])
    main_worker = PipelineWorker(
        pipeline, params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )

    # s2s 桥接：把 Gemini Live 的 output_transcription（LLMTextFrame）转成前端能收到的 BotOutput
    # 每轮回复完成后（TTSStoppedFrame）：清理 context（移除 function_call/noise）+ 持久化
    # 清理 context 是为了重连安全：2.5 模型 seed 带 function_response 会报 1007
    async def _on_turn_complete():
        sm = active_sm()
        # 清理 main_context（影响重连 seed，不影响当前 Gemini 会话--Gemini 有自己的服务端状态）
        cleaned = _clean_context_messages(list(main_context.messages))
        main_context.set_messages(cleaned)
        _clean_and_persist(sm)

    main_worker.add_observer(S2SBotOutputObserver(main_worker.rtvi, on_turn_complete=_on_turn_complete))

    latency_observer = ExtendedLatencyObserver()

    @latency_observer.event_handler("on_first_bot_speech_latency")
    async def _on_first_speech(observer, secs: float):
        logger.info(f"[LATENCY] 连接->首次开口: {secs:.2f}s")

    main_worker.add_observer(latency_observer)

    async def _broadcast_sessions():
        sm = active_sm()
        await main_worker.queue_frames([RTVIServerMessageFrame(data={
            "type": "sessions_update", "sessions": sm.list_sessions(),
            "active_session_id": sm.active_session_id, "active_agent_id": state["agent_id"],
        })])

    async def _switch_to_agent(target_agent_id: str, trigger_greeting: bool = True) -> bool:
        if target_agent_id not in agent_by_id:
            return False
        target_cfg = agent_by_id[target_agent_id]
        target_sm = agent_sm_by_id[target_agent_id]
        is_same = target_agent_id == state["agent_id"]
        already_greeted = target_agent_id in greeted_agents
        if is_same and already_greeted:
            # 已切过且是同一 agent（如 reload 后 SessionActivator 重发 switch_agent）：
            # 仍要推 history_replay，否则前端首次连接历史空（on_client_connected 推的可能被覆盖或时序错）。
            replay = target_sm.replay_messages()
            await main_worker.queue_frames([
                RTVIServerMessageFrame(data={"type": "history_replay", "messages": replay})
            ])
            return True
        if not is_same:
            cur_sm = active_sm()
            cur_sm.context.set_messages(list(main_context.messages))
            cur_sm.persist_active()
            main_context.set_messages(list(target_sm.context.messages))
            await main_service.queue_frame(LLMUpdateSettingsFrame(
                settings={"system_instruction": agent_prompt_by_id[target_agent_id]}
            ))
            state["agent_id"] = target_agent_id
            state["cfg"] = target_cfg
            logger.info(f"Switched to agent: {target_agent_id} ({target_cfg.name})")
        await _broadcast_sessions()
        # 总是推 history_replay（哪怕空）：前端 HistoryReplayInjector 用最新一条覆盖，
        # 推空列表会清空旧历史。否则切到新 agent（无历史）时不推 -> 前端残留上一个 agent 的历史。
        replay = target_sm.replay_messages()
        await main_worker.queue_frames([
            RTVIServerMessageFrame(data={"type": "history_replay", "messages": replay})
        ])
        if not replay and trigger_greeting and not already_greeted:
            greeted_agents.add(target_agent_id)
            await main_worker.queue_frame(LLMMessagesAppendFrame(
                messages=[{"role": "user", "content": _GREETING}], run_llm=True,
            ))
        return True

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        await _broadcast_sessions()
        await push_tasks_update()
        # 不在此推 history_replay：连接时 state["agent_id"] 还是默认值（doubao），
        # 若 URL 是 ?agent=xiaoai 会推错 agent 的历史。历史由 SessionActivator 的
        # switch_agent -> _switch_to_agent 统一推（总会触发，且推目标 agent 的历史）。

    @main_worker.rtvi.event_handler("on_client_message")
    async def on_client_message(rtvi, message):
        msg_type = getattr(message, "type", None)
        msg_data = message.data or {}

        if msg_type == "get_config":
            await rtvi.send_server_response(message, {"provider": {"llm": "Gemini Live", "tts": "gemini", "stt": "gemini"}})
            return
        if msg_type == "get_agents_config":
            await rtvi.send_server_response(message, {"agents": [_cfg_to_dict(c) for c in configs]})
            return
        if msg_type == "save_agents_config":
            config_path = _project_root / "data" / "agents_config.json"
            config_path.write_text(json.dumps(msg_data, ensure_ascii=False, indent=2), encoding="utf-8")
            await rtvi.send_server_response(message, {"ok": True, "message": "配置已保存，重启生效"})
            return
        if msg_type == "get_gemini_config":
            gemini_cfg_path = _project_root / "data" / "gemini_config.json"
            cfg_data: dict[str, Any] = {}
            if gemini_cfg_path.exists():
                try:
                    cfg_data = json.loads(gemini_cfg_path.read_text(encoding="utf-8"))
                except Exception:
                    pass
            await rtvi.send_server_response(message, {"config": cfg_data})
            return
        if msg_type == "save_gemini_config":
            gemini_cfg_path = _project_root / "data" / "gemini_config.json"
            gemini_cfg_path.write_text(json.dumps(msg_data, ensure_ascii=False, indent=2), encoding="utf-8")
            await rtvi.send_server_response(message, {"ok": True, "message": "Gemini 配置已保存，重启生效"})
            return
        if msg_type == "get_runtime_mode":
            mode = _load_runtime_mode(_project_root)
            await rtvi.send_server_response(message, {"mode": mode})
            return
        if msg_type == "save_runtime_mode":
            rt_cfg_path = _project_root / "data" / "runtime_config.json"
            rt_cfg_path.write_text(json.dumps({"mode": msg_data.get("mode", "gemini_live")}, ensure_ascii=False, indent=2), encoding="utf-8")
            await rtvi.send_server_response(message, {"ok": True, "message": "运行模式已保存，重启 bot 生效"})
            return
        if msg_type == "read_memory":
            await rtvi.send_server_response(message, {"content": memory_store.read_all()})
            return
        if msg_type == "get_tasks":
            await rtvi.send_server_response(message, {"tasks": [t.to_dict() for t in task_store.list_all()]})
            return
        if msg_type == "delete_task":
            tid = msg_data.get("task_id")
            if tid:
                task_store.delete(tid)
                await push_tasks_update()
            await rtvi.send_server_response(message, {"ok": True})
            return
        if msg_type == "view_task":
            tid = msg_data.get("task_id")
            if tid:
                task_store.mark_viewed(tid)
                await push_tasks_update()
            await rtvi.send_server_response(message, {"ok": True})
            return
        if msg_type == "list_sessions":
            sm = active_sm()
            await rtvi.send_server_response(message, {
                "sessions": sm.list_sessions(), "active_session_id": sm.active_session_id,
                "active_agent_id": state["agent_id"],
            })
            return
        if msg_type == "new_session":
            sm = active_sm()
            # 先把当前对话存回当前会话：new_session 内部 _persist_active_if_any 持久化的是
            # sm.context，必须先同步 main_context -> sm.context，否则存的是旧的 sm.context。
            sm.context.set_messages(list(main_context.messages))
            meta = sm.new_session()
            # main_context 同步到新会话（空），避免 disconnect 时把旧对话写进新会话
            main_context.set_messages(list(sm.context.messages))
            await _broadcast_sessions()
            await rtvi.send_server_response(message, {"ok": True, "session": meta.to_dict()})
            return
        if msg_type == "switch_session":
            sid = msg_data.get("session_id")
            if not sid:
                await rtvi.send_server_response(message, {"ok": False, "error": "no session_id"})
                return
            sm = active_sm()
            sm.context.set_messages(list(main_context.messages))
            meta = sm.switch_session(sid)
            if meta is None:
                await rtvi.send_server_response(message, {"ok": False, "error": "session not found"})
                return
            main_context.set_messages(list(sm.context.messages))
            await _broadcast_sessions()
            await rtvi.send_server_response(message, {"ok": True, "session": meta.to_dict()})
            return
        if msg_type == "delete_session":
            sid = msg_data.get("session_id")
            if not sid:
                await rtvi.send_server_response(message, {"ok": False, "error": "no session_id"})
                return
            sm = active_sm()
            # 先同步当前对话到当前会话（删的是当前会话时确保其内容已存；删别的会话时当前也不丢）
            sm.context.set_messages(list(main_context.messages))
            ok = sm.delete_session(sid)
            if ok:
                task_store.delete_by_session(sid)
                await push_tasks_update()
                # 删的是当前会话 -> delete_session 已切到新会话；载入新会话到 main_context，
                # 避免 disconnect 时把旧对话写进新会话
                main_context.set_messages(list(sm.context.messages))
            await _broadcast_sessions()
            await rtvi.send_server_response(message, {"ok": ok})
            return
        if msg_type == "rename_session":
            sid = msg_data.get("session_id")
            title = msg_data.get("title")
            if not sid or title is None:
                await rtvi.send_server_response(message, {"ok": False, "error": "need session_id and title"})
                return
            sm = active_sm()
            meta = sm.rename_session(sid, str(title))
            await _broadcast_sessions()
            await rtvi.send_server_response(message, {"ok": True, "session": meta.to_dict() if meta else None})
            return
        if msg_type == "switch_agent":
            agent_id = msg_data.get("agent_id", configs[0].id)
            trigger_greeting = msg_data.get("trigger_greeting", True)
            ok = await _switch_to_agent(agent_id, trigger_greeting=trigger_greeting)
            await rtvi.send_server_response(message, {"ok": ok, "agent_id": agent_id})
            return

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        sm = active_sm()
        sm.context.set_messages(list(main_context.messages))
        _clean_and_persist(sm)
        await main_worker.cancel()

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(main_worker)
    await runner.run()


async def bot(runner_args: RunnerArguments):
    _ensure_file_log_sink()
    if not isinstance(runner_args, SmallWebRTCRunnerArguments):
        logger.error(f"Unsupported runner args type: {type(runner_args)}")
        return
    transport: SmallWebRTCTransport = SmallWebRTCTransport(
        webrtc_connection=runner_args.webrtc_connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True, video_in_enabled=True),
    )
    mode = _load_runtime_mode(Path(__file__).resolve().parent.parent)
    logger.info(f"Runtime mode: {mode}")
    if mode == "cascaded":
        # 延迟导入，避免与 cascaded.py 的反向 import 形成循环
        from cascaded import run_bot_cascaded
        await run_bot_cascaded(transport, runner_args)
    else:
        await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import app, main

    @app.middleware("http")
    async def _capture_target(request, call_next):
        """从 /api/offer 的 query param 读 session/agent，写入模块级变量。

        run_bot（background_tasks 里跑）读这些变量，在 Gemini 连接前激活目标会话。
        用模块级变量而非 body 注入（BaseHTTPMiddleware 改 body 不传播到下游）。
        单用户 demo 无并发问题。
        """
        global _TARGET_SESSION, _TARGET_AGENT
        if request.url.path == "/api/offer" and request.method == "POST":
            _TARGET_SESSION = request.query_params.get("session") or None
            _TARGET_AGENT = request.query_params.get("agent") or None
        return await call_next(request)

    main()
