"""验证 Gemini Live + 多 agent handoff 在 pipecat 1.6.0 是否仍 1007（issue #4926）.

背景：issue #4926 报告 1.4.0 上 GeminiLiveLLMService + LLMWorker handoff 每次切换 1007。
1.6.0 是否修复未知。本脚本按官方 agent-handoff 范式构造最小 2-agent handoff：
  - main worker: BusBridgeProcessor（不接 transport，纯 bus 驱动）
  - agent_a / agent_b: LLMWorker(bridged=())，各自己的 GeminiLiveLLMService + context
  - 连接后手动 activate_worker(a) -> 用 InputTextRawFrame 触发 -> transfer_to_agent(b) -> 观察 b 是否 1007

不接 transport/前端，用 runner 的 bus 直接驱动，最小化变量。
跑法：.venv\\Scripts\\python.exe scripts\\test_gemini_handoff.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

# 让脚本能 import server 同级的 pipecat（用项目 .venv）
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
from loguru import logger

from pipecat.bus.bridge_processor import BusBridgeProcessor
from pipecat.frames.frames import InputTextRawFrame, LLMMessagesAppendFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService, GeminiVADParams
from pipecat.services.llm_service import FunctionCallParams
from pipecat.transcriptions.language import Language
from pipecat.workers.llm import LLMWorker, LLMWorkerActivationArgs, tool
from pipecat.workers.runner import WorkerRunner

load_dotenv(override=True)

MAIN_NAME = "main"


def make_llm(system_instruction: str) -> GeminiLiveLLMService:
    return GeminiLiveLLMService(
        api_key=os.environ["GEMINI_API_KEY"],
        settings=GeminiLiveLLMService.Settings(
            model="gemini-3.1-flash-live-preview",
            voice="Aoede",
            language=Language.ZH_CN,
            system_instruction=system_instruction,
            vad=GeminiVADParams(silence_duration_ms=500),
        ),
    )


class AgentA(LLMWorker):
    @tool
    async def transfer_to_agent(self, params: FunctionCallParams, agent: str, reason: str):
        """切换到另一个 agent。当用户要求和小爱说话时调用，agent 填 'b'。"""
        logger.info(f"[A] transfer_to_agent -> {agent} ({reason})")
        await self.activate_worker(
            agent,
            args=LLMWorkerActivationArgs(messages=[{"role": "developer", "content": reason}]),
            deactivate_self=True,
            result_callback=params.result_callback,
        )


class AgentB(LLMWorker):
    @tool
    async def transfer_to_agent(self, params: FunctionCallParams, agent: str, reason: str):
        """切换到另一个 agent。当用户要求和豆包说话时调用，agent 填 'a'。"""
        logger.info(f"[B] transfer_to_agent -> {agent} ({reason})")
        await self.activate_worker(
            agent,
            args=LLMWorkerActivationArgs(messages=[{"role": "developer", "content": reason}]),
            deactivate_self=True,
            result_callback=params.result_callback,
        )


async def main():
    runner = WorkerRunner(handle_sigint=False)

    # main worker: 只有 bridge（不接 transport），把帧路由到 active agent
    bridge = BusBridgeProcessor(bus=runner.bus, worker_name=MAIN_NAME)
    main_pipeline = Pipeline([bridge])
    main = PipelineWorker(main_pipeline, name=MAIN_NAME, params=PipelineParams())

    # agent A: 豆包
    ctx_a = LLMContext()
    llm_a = make_llm("你是豆包。如果用户说想找小爱，调 transfer_to_agent(agent='b')。")
    agg_a = LLMContextAggregatorPair(ctx_a, realtime_service_mode=True)
    agent_a = AgentA(
        "a", llm=llm_a, bridged=(),
        pipeline=Pipeline([agg_a.user(), llm_a, agg_a.assistant()]),
    )

    # agent B: 小爱
    ctx_b = LLMContext()
    llm_b = make_llm("你是小爱同学。如果用户说想找豆包，调 transfer_to_agent(agent='a')。")
    agg_b = LLMContextAggregatorPair(ctx_b, realtime_service_mode=True)
    agent_b = AgentB(
        "b", llm=llm_b, bridged=(),
        pipeline=Pipeline([agg_b.user(), llm_b, agg_b.assistant()]),
    )

    await runner.add_workers(main, agent_a, agent_b)
    runner_task = asyncio.create_task(runner.run())

    # 等 runner 起来
    await asyncio.sleep(2)

    # 激活 agent A
    logger.info("=== activate agent a ===")
    await main.activate_worker("a", args=LLMWorkerActivationArgs(
        messages=[{"role": "developer", "content": "和用户打个招呼"}]
    ))
    await asyncio.sleep(3)

    # 用文本触发 A 回应 + 让 A 决定 handoff
    logger.info("=== send text to trigger handoff: '我想和小爱说话' ===")
    await main.queue_frame(InputTextRawFrame(text="你好，我想和小爱说话"))

    # 等候 handoff + B 连接（重点看这里是否 1007）
    logger.info("=== 等待 handoff 到 b，观察是否 1007 ===")
    await asyncio.sleep(15)

    logger.info("=== 验证结束，退出 ===")
    runner_task.cancel()
    try:
        await runner_task
    except asyncio.CancelledError:
        pass


if __name__ == "__main__":
    asyncio.run(main())
