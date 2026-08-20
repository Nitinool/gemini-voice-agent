"""cascaded.py - 级联式语音 pipeline（豆包 STT + DeepSeek LLM + 豆包 TTS）.

与 bot.py 的 Gemini Live 端到端模式并存。由 bot.py 根据 data/runtime_config.json 的
mode 字段选择调用 run_bot（gemini_live）或 run_bot_cascaded（cascaded）。

pipeline:
    transport.input -> VolcengineSTT -> user_agg -> OpenAILLMService(DeepSeek)
                     -> VolcengineTTS -> transport.output -> assistant_agg

与 Gemini Live 模式的关键差异：
- system prompt 放进 context 的 system message（Gemini Live 用 system_instruction 不入 context）
- VAD 本地 Silero（Gemini Live 用云端 GeminiVADParams）
- 工具结果由标准 aggregator 自动回灌（Gemini Live 需手动 send_tool_response）
- worker 结果回念用 LLMMessagesAppendFrame（Gemini Live 用 InputTextRawFrame -> send_realtime_input）
- 不需要 S2SBotOutputObserver（标准 LLM 的 LLMTextFrame -> 前端 BotOutput 自动）
- 不需要 _clean_context_messages（标准 LLM 正常处理 tool_call/response，seed 无 1007 问题）

注意：级联模式未做端到端实测，首次启动需验证 STT/TTS 协议集成、采样率、VAD 判停。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (
    LLMMessagesAppendFrame,
)
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.runner.types import RunnerArguments, SmallWebRTCRunnerArguments
from pipecat.transports.base_transport import BaseTransport

from agents import AgentConfig, load_agents_config
from agents.main_agent import register_main_tools
from bot import _GREETING, _build_system_prompt, _cfg_to_dict, _ensure_file_log_sink, _load_runtime_mode
from latency_observer import ExtendedLatencyObserver
from memory_store import MemoryStore
from session_manager import SessionManager
from task_store import TaskStore
from volcengine_stt import VolcengineSTTService
from volcengine_tts import VolcengineTTSService

load_dotenv(override=True)


def _load_cascaded_config(project_root: Path) -> dict[str, Any]:
    path = project_root / "data" / "cascaded_config.json"
    if not path.exists():
        logger.warning(f"cascaded_config.json not found: {path}, using defaults")
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"Failed to load cascaded_config.json: {e}")
        return {}


def _initial_messages(system_prompt: str) -> list[dict[str, Any]]:
    """级联模式：context 加 system message（标准 LLM 需要）."""
    return [{"role": "system", "content": system_prompt}]


async def run_bot_cascaded(transport: BaseTransport, runner_args: RunnerArguments):
    _ensure_file_log_sink()
    _project_root = Path(__file__).resolve().parent.parent

    configs = load_agents_config(_project_root / "data" / "agents_config.json")
    main_cfg = configs[0]
    logger.info(f"[cascaded] Agents: {[c.id for c in configs]}")

    cascaded_cfg = _load_cascaded_config(_project_root)
    stt_cfg = cascaded_cfg.get("stt", {})
    tts_cfg = cascaded_cfg.get("tts", {})
    llm_cfg = cascaded_cfg.get("llm", {})
    vad_cfg = cascaded_cfg.get("vad", {})

    volc_api_key = os.environ.get("VOLC_API_KEY", "")
    if not volc_api_key:
        logger.error("[cascaded] VOLC_API_KEY not set in .env -- 豆包 STT/TTS 无法工作")

    memory_store = MemoryStore(_project_root / "data" / "memory")
    files_dir = _project_root / "data" / "files"
    task_store = TaskStore(_project_root / "data" / "tasks")

    # 预建所有 agent 的 prompt + context（每 agent 一个 LLMContext + 一个 SessionManager）
    agent_by_id: dict[str, AgentConfig] = {}
    agent_prompt_by_id: dict[str, str] = {}
    for cfg in configs:
        agent_by_id[cfg.id] = cfg
        agent_prompt_by_id[cfg.id] = _build_system_prompt(cfg.system_prompt, memory_store)

    # DeepSeek / OpenAI 兼容 LLM
    llm_api_key = os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("LLM_API_KEY", "")
    llm_base_url = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
    llm_model = llm_cfg.get("model", "deepseek-chat")
    if not llm_api_key:
        logger.error("[cascaded] DEEPSEEK_API_KEY (或 LLM_API_KEY) not set -- LLM 无法工作")
    main_service = OpenAILLMService(
        api_key=llm_api_key,
        base_url=llm_base_url,
        model=llm_model,
    )
    if llm_cfg.get("temperature") is not None:
        main_service._settings.temperature = llm_cfg["temperature"]
    logger.info(f"[cascaded] LLM: model={llm_model}, base_url={llm_base_url}")

    # 豆包 STT
    stt_service = VolcengineSTTService(
        api_key=volc_api_key,
        resource_id=stt_cfg.get("resource_id", "volc.seedasr.sauc.duration"),
        language=stt_cfg.get("language", "zh-CN"),
        end_window_size=stt_cfg.get("end_window_size", 800),
    )

    # 豆包 TTS
    tts_service = VolcengineTTSService(
        api_key=volc_api_key,
        resource_id=tts_cfg.get("resource_id", "seed-tts-2.0"),
        voice=tts_cfg.get("voice", "zh_female_vv_uranus_bigtts"),
        tts_sample_rate=tts_cfg.get("sample_rate", 24000),
    )
    logger.info(
        f"[cascaded] STT resource={stt_service._resource_id}, "
        f"TTS voice={tts_service._voice}"
    )

    # 每 agent 一个 SessionManager + LLMContext（级联模式 context 含 system message）
    agent_sm_by_id: dict[str, SessionManager] = {}
    agent_context_by_id: dict[str, LLMContext] = {}
    for cfg in configs:
        ctx = LLMContext()
        # 级联模式：加 system message
        ctx.set_messages(_initial_messages(agent_prompt_by_id[cfg.id]))
        agent_context_by_id[cfg.id] = ctx
        agent_sm_by_id[cfg.id] = SessionManager(
            ctx,
            system_prompt=agent_prompt_by_id[cfg.id],
            data_dir=_project_root / "data" / "sessions" / cfg.id,
            greeting_prompts={_GREETING, ""},
            agent_id=cfg.id,
            agent_name=cfg.name,
            agent_emoji=cfg.emoji,
            tts_voice=cfg.tts_voice,
        )

    # 从 offer query param 读目标 session/agent（bot.py 中间件 _capture_target 写入模块级变量）
    import bot as _bot_mod
    target_agent = _bot_mod._TARGET_AGENT
    target_session = _bot_mod._TARGET_SESSION
    logger.info(f"[cascaded] Target: agent={target_agent}, session={target_session or '(default)'}")
    effective_agent = target_agent if (target_agent and target_agent in agent_by_id) else configs[0].id

    state: dict[str, Any] = {"agent_id": effective_agent, "cfg": agent_by_id[effective_agent]}
    greeted_agents: set[str] = set()

    def active_sm() -> SessionManager:
        return agent_sm_by_id[state["agent_id"]]

    def _ensure_system_prompt(ctx: LLMContext, agent_id: str) -> None:
        """级联模式：确保 context 首条是 system message（SessionManager 加载的旧数据会被 _validated_messages 去掉 system 头）."""
        prompt = agent_prompt_by_id[agent_id]
        msgs = list(ctx.messages)
        if not msgs or not (isinstance(msgs[0], dict) and msgs[0].get("role") == "system"):
            msgs.insert(0, {"role": "system", "content": prompt})
            ctx.set_messages(msgs)
        elif msgs[0].get("content") != prompt:
            msgs[0] = {"role": "system", "content": prompt}
            ctx.set_messages(msgs)

    main_context = agent_context_by_id[effective_agent]
    # 激活目标 session（载入持久化历史到 main_context）
    if target_session:
        sm = active_sm()
        if sm.switch_session(target_session) is None:
            logger.warning(f"[cascaded] Target session {target_session} not found, using default")
    _ensure_system_prompt(main_context, effective_agent)
    main_service._context = main_context

    # ---- 后台任务回调 ----
    async def on_task_complete(task_id: str, result: str):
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
            # 级联模式：用 LLMMessagesAppendFrame 触发 LLM 念结果（非 InputTextRawFrame）
            text = f"后台 worker 完成任务，结果：\n{result}\n请念给用户听。"
            logger.info(f"[cascaded][on_task_complete] task={task_id} spoken")
            await main_worker.queue_frame(
                LLMMessagesAppendFrame(
                    messages=[{"role": "user", "content": text}], run_llm=True
                )
            )

    async def on_task_failed(task_id: str, error: str):
        task_store.fail(task_id, error)
        await push_tasks_update()
        logger.warning(f"[cascaded][on_task_failed] task={task_id} error={error}")

    async def push_tasks_update():
        await main_worker.queue_frames(
            [
                RTVIServerMessageFrame(
                    data={
                        "type": "tasks_update",
                        "tasks": [t.to_dict() for t in task_store.list_all()],
                    }
                )
            ]
        )

    async def on_voice_switch_agent(agent_id: str, session_id: str):
        logger.info(f"[cascaded][voice_switch_agent] -> agent={agent_id}, session={session_id}")
        await main_worker.queue_frames(
            [
                RTVIServerMessageFrame(
                    data={
                        "type": "voice_switch_agent",
                        "agent_id": agent_id,
                        "session_id": session_id,
                    }
                )
            ]
        )

    # 注册工具（复用 register_main_tools，OpenAILLMService 同样支持 _register_direct_function）
    register_main_tools(
        main_service,
        memory_store,
        agent_by_id,
        lambda: state["agent_id"],
        lambda: active_sm().active_session_id,
        task_store,
        on_task_complete,
        on_task_failed,
        push_tasks_update,
        on_voice_switch_agent,
        main_context,
        files_dir,
    )

    # VAD + aggregator（级联模式：VAD 在 user aggregator，非 realtime）
    vad_stop_secs = vad_cfg.get("stop_secs", 0.5)
    aggregators = LLMContextAggregatorPair(
        main_context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(
                params=VADParams(stop_secs=vad_stop_secs)
            ),
        ),
        realtime_service_mode=False,
    )

    # pipeline: input -> stt -> user_agg -> llm -> tts -> output -> assistant_agg
    pipeline = Pipeline(
        [
            transport.input(),
            stt_service,
            aggregators.user(),
            main_service,
            tts_service,
            transport.output(),
            aggregators.assistant(),
        ]
    )
    main_worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )

    # 延迟监控
    latency_observer = ExtendedLatencyObserver()
    state["last_latency"] = None

    @latency_observer.event_handler("on_first_bot_speech_latency")
    async def _on_first_speech(observer, secs: float):
        logger.info(f"[cascaded][LATENCY] 连接->首次开口: {secs:.2f}s")

    @latency_observer.event_handler("on_latency_measured")
    async def _on_latency_measured(observer, secs: float):
        state["last_latency"] = secs
        logger.info(f"[cascaded][LATENCY] 每轮响应: {secs:.2f}s")

    @latency_observer.event_handler("on_latency_breakdown")
    async def _on_breakdown(observer, breakdown):
        events = breakdown.chronological_events()
        if events:
            logger.info("[cascaded][LATENCY] 时间线:\n  " + "\n  ".join(events))
        for u in breakdown.usage:
            logger.info(
                f"[cascaded][LATENCY] {u.processor} tokens: "
                f"prompt={u.prompt_tokens} completion={u.completion_tokens} "
                f"reasoning={u.reasoning_tokens}"
            )
        # 推前端
        ttfb = breakdown.ttfb[0].duration_secs if breakdown.ttfb else None
        processing = breakdown.processing[0].duration_secs if breakdown.processing else None
        usage = breakdown.usage[0] if breakdown.usage else None
        await main_worker.queue_frames([
            RTVIServerMessageFrame(data={
                "type": "latency_update",
                "response_secs": state.get("last_latency"),
                "ttfb_secs": ttfb,
                "processing_secs": processing,
                "prompt_tokens": usage.prompt_tokens if usage else None,
                "completion_tokens": usage.completion_tokens if usage else None,
                "reasoning_tokens": usage.reasoning_tokens if usage else None,
                "events": events,
            })
        ])

    main_worker.add_observer(latency_observer)

    async def _broadcast_sessions():
        sm = active_sm()
        await main_worker.queue_frames(
            [
                RTVIServerMessageFrame(
                    data={
                        "type": "sessions_update",
                        "sessions": sm.list_sessions(),
                        "active_session_id": sm.active_session_id,
                        "active_agent_id": state["agent_id"],
                    }
                )
            ]
        )

    async def _persist_active():
        sm = active_sm()
        sm.context.set_messages(list(main_context.messages))
        sm.persist_active()

    async def _switch_to_agent(target_agent_id: str, trigger_greeting: bool = True) -> bool:
        if target_agent_id not in agent_by_id:
            return False
        target_cfg = agent_by_id[target_agent_id]
        target_sm = agent_sm_by_id[target_agent_id]
        is_same = target_agent_id == state["agent_id"]
        already_greeted = target_agent_id in greeted_agents
        if is_same and already_greeted:
            replay = target_sm.replay_messages()
            await main_worker.queue_frames(
                [RTVIServerMessageFrame(data={"type": "history_replay", "messages": replay})]
            )
            return True
        if not is_same:
            cur_sm = active_sm()
            cur_sm.context.set_messages(list(main_context.messages))
            cur_sm.persist_active()
            main_context.set_messages(list(target_sm.context.messages))
            _ensure_system_prompt(main_context, target_agent_id)
            state["agent_id"] = target_agent_id
            state["cfg"] = target_cfg
            logger.info(f"[cascaded] Switched to agent: {target_agent_id} ({target_cfg.name})")
        await _broadcast_sessions()
        replay = target_sm.replay_messages()
        await main_worker.queue_frames(
            [RTVIServerMessageFrame(data={"type": "history_replay", "messages": replay})]
        )
        if not replay and trigger_greeting and not already_greeted:
            greeted_agents.add(target_agent_id)
            await main_worker.queue_frame(
                LLMMessagesAppendFrame(
                    messages=[{"role": "user", "content": _GREETING}], run_llm=True
                )
            )
        return True

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("[cascaded] Client connected")
        await _broadcast_sessions()
        await push_tasks_update()

    @main_worker.rtvi.event_handler("on_client_message")
    async def on_client_message(rtvi, message):
        msg_type = getattr(message, "type", None)
        msg_data = message.data or {}

        if msg_type == "get_config":
            await rtvi.send_server_response(
                message,
                {"provider": {"llm": "DeepSeek", "tts": "volcengine", "stt": "volcengine"}},
            )
            return
        if msg_type == "get_agents_config":
            await rtvi.send_server_response(
                message, {"agents": [_cfg_to_dict(c) for c in configs]}
            )
            return
        if msg_type == "save_agents_config":
            config_path = _project_root / "data" / "agents_config.json"
            config_path.write_text(
                json.dumps(msg_data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            await rtvi.send_server_response(message, {"ok": True, "message": "配置已保存，重启生效"})
            return
        if msg_type == "get_cascaded_config":
            await rtvi.send_server_response(message, {"config": cascaded_cfg})
            return
        if msg_type == "save_cascaded_config":
            cfg_path = _project_root / "data" / "cascaded_config.json"
            cfg_path.write_text(
                json.dumps(msg_data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            await rtvi.send_server_response(message, {"ok": True, "message": "级联配置已保存，重启生效"})
            return
        if msg_type == "get_runtime_mode":
            await rtvi.send_server_response(message, {"mode": _load_runtime_mode(_project_root)})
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
            await rtvi.send_server_response(
                message, {"tasks": [t.to_dict() for t in task_store.list_all()]}
            )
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
            await rtvi.send_server_response(
                message,
                {
                    "sessions": sm.list_sessions(),
                    "active_session_id": sm.active_session_id,
                    "active_agent_id": state["agent_id"],
                },
            )
            return
        if msg_type == "new_session":
            sm = active_sm()
            sm.context.set_messages(list(main_context.messages))
            meta = sm.new_session()
            main_context.set_messages(list(sm.context.messages))
            _ensure_system_prompt(main_context, state["agent_id"])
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
            _ensure_system_prompt(main_context, state["agent_id"])
            await _broadcast_sessions()
            await rtvi.send_server_response(message, {"ok": True, "session": meta.to_dict()})
            return
        if msg_type == "delete_session":
            sid = msg_data.get("session_id")
            if not sid:
                await rtvi.send_server_response(message, {"ok": False, "error": "no session_id"})
                return
            sm = active_sm()
            sm.context.set_messages(list(main_context.messages))
            ok = sm.delete_session(sid)
            if ok:
                task_store.delete_by_session(sid)
                await push_tasks_update()
                main_context.set_messages(list(sm.context.messages))
                _ensure_system_prompt(main_context, state["agent_id"])
            await _broadcast_sessions()
            await rtvi.send_server_response(message, {"ok": ok})
            return
        if msg_type == "rename_session":
            sid = msg_data.get("session_id")
            title = msg_data.get("title")
            if not sid or title is None:
                await rtvi.send_server_response(
                    message, {"ok": False, "error": "need session_id and title"}
                )
                return
            sm = active_sm()
            meta = sm.rename_session(sid, str(title))
            await _broadcast_sessions()
            await rtvi.send_server_response(
                message, {"ok": True, "session": meta.to_dict() if meta else None}
            )
            return
        if msg_type == "switch_agent":
            agent_id = msg_data.get("agent_id", configs[0].id)
            trigger_greeting = msg_data.get("trigger_greeting", True)
            ok = await _switch_to_agent(agent_id, trigger_greeting=trigger_greeting)
            await rtvi.send_server_response(message, {"ok": ok, "agent_id": agent_id})
            return

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("[cascaded] Client disconnected")
        await _persist_active()
        await main_worker.cancel()

    from pipecat.workers.runner import WorkerRunner

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(main_worker)
    await runner.run()
