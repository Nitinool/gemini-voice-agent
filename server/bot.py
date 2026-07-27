"""gemini-live-voice - Gemini Live 端到端实时语音（原生 function calling）.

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

load_dotenv(override=True)

_GREETING = "你好，请用一句简短的话向我打招呼并介绍你自己。"

_LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
_LOG_DIR.mkdir(exist_ok=True)
_FILE_SINK_ADDED = False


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

    def __init__(self, rtvi):
        super().__init__()
        self._rtvi = rtvi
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

    main_prompt = _build_system_prompt(main_cfg.system_prompt, memory_store)

    # Gemini Live service（原生 function calling）
    # 模型 gemini-3.1-flash-live-preview（native-audio）。
    # language=ZH_CN -> "cmn-CN"（pipecat 官方设置项，用于生成+转写）。native-audio 模型会自动选语言，
    # 但显式设 cmn-CN 可向中文倾斜，且不会报错（默认 en-US 已被接受）。
    # voice=Aoede 多语言友好。system_instruction 用中文（最强中文约束）。
    # tools 不在此传：register_main_tools 把工具 schema 写进 context，_connect 时从 context 读并发给 Gemini。
    main_service = GeminiLiveLLMService(
        api_key=os.environ["GEMINI_API_KEY"],
        settings=GeminiLiveLLMService.Settings(
            model="gemini-3.1-flash-live-preview",
            voice="Aoede",
            language=Language.ZH_CN,
            system_instruction=main_prompt,
            vad=GeminiVADParams(silence_duration_ms=500),
            # 长对话压缩：Live API 的 context_window_compression，到 80% 上下文窗口自动压缩，
            # 避免多轮后 prompt token 持续膨胀（实测 5 轮从 1094 涨到 3708）。
            context_window_compression={"enabled": True},
        ),
    )

    agent_by_id: dict[str, AgentConfig] = {}
    agent_sm_by_id: dict[str, SessionManager] = {}
    agent_context_by_id: dict[str, LLMContext] = {}
    agent_prompt_by_id: dict[str, str] = {}
    for cfg in configs:
        prompt = _build_system_prompt(cfg.system_prompt, memory_store)
        ctx = LLMContext()  # 不加 system message（Gemini Live 用 system_instruction，避免被转成 user 消息）
        agent_context_by_id[cfg.id] = ctx
        agent_by_id[cfg.id] = cfg
        agent_prompt_by_id[cfg.id] = prompt
        agent_sm_by_id[cfg.id] = SessionManager(
            ctx, system_prompt=prompt,
            data_dir=_project_root / "data" / "sessions" / cfg.id,
            greeting_prompts={_GREETING, ""},
            agent_id=cfg.id, agent_name=cfg.name, agent_emoji=cfg.emoji, tts_voice=cfg.tts_voice,
        )

    state: dict[str, Any] = {"agent_id": main_cfg.id, "cfg": main_cfg}
    pending_results: dict[str, str] = {}
    tasks: dict[str, dict] = {}
    greeted_agents: set[str] = set()

    def active_sm() -> SessionManager:
        return agent_sm_by_id[state["agent_id"]]

    main_context = agent_context_by_id[main_cfg.id]
    # 注意：这个赋值不能删。aggregator 的 _start 不会推初始 LLMContextFrame，
    # _ready_for_realtime_input 靠 _handle_session_ready -> _create_initial_response(for_reconnect=True) 置位，
    # 该路径要求 _context 已存在；删了会导致用户音频被丢（_send_user_audio 会因 not _ready_for_realtime_input 早 return）。
    main_service._context = main_context

    async def push_result(agent_id: str, result: str):
        if state["agent_id"] != agent_id:
            return
        text = f"后台 worker 完成任务，结果：\n{result}\n请念给用户听。"
        logger.info(f"[push_result] agent={agent_id} text_len={len(text)}")
        # 3.1 兼容：InputTextRawFrame -> send_realtime_input 触发 bot 回应。
        # 不写 main_context：Gemini session 通过 send_realtime_input 已收到结果文本，
        # bot 念出的回应会被 assistant aggregator 写进 context（结果已在 bot 回应里）。
        # 若再 add_message，多次 delegate_task 后 context 膨胀，reseed 时 Gemini 重复处理
        # 历史里的 push_result 消息 -> TTFB 暴涨 + 可能触发 1006 断连。
        await main_worker.queue_frame(InputTextRawFrame(text=text))

    async def push_tasks_update():
        await main_worker.queue_frames([RTVIServerMessageFrame(data={"type": "tasks_update", "tasks": list(tasks.values())})])

    # 注册真实工具（weather/memory/file/delegate_task 等）的 handler + 把 schema 写进 context
    register_main_tools(
        main_service, memory_store, agent_by_id, lambda: state["agent_id"],
        pending_results, push_result, tasks, push_tasks_update, main_context, files_dir,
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
    main_worker.add_observer(S2SBotOutputObserver(main_worker.rtvi))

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
        if target_agent_id in pending_results:
            result = pending_results.pop(target_agent_id)
            await main_worker.queue_frame(LLMMessagesAppendFrame(
                messages=[{"role": "user", "content": f"后台 worker 完成任务，结果：\n{result}\n请念给用户听。"}],
                run_llm=True,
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
        if msg_type == "read_memory":
            await rtvi.send_server_response(message, {"content": memory_store.read_all()})
            return
        if msg_type == "get_tasks":
            await rtvi.send_server_response(message, {"tasks": list(tasks.values())})
            return
        if msg_type == "clear_task":
            tid = msg_data.get("task_id")
            if tid and tid in tasks:
                tasks.pop(tid)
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
            meta = sm.new_session()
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
            ok = sm.delete_session(sid)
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
        sm.persist_active()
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
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
