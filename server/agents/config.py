"""agents/config.py - 读取 agents_config.json + worker HTTP 调用.

端到端改造：删除 make_llm/make_tts（级联架构用），AgentConfig 加 doubao_speaker。
保留 call_worker_llm（Phase 3 工具调用 delegate_task 用）。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from loguru import logger


@dataclass
class WorkerConfig:
    """后台 worker 的 LLM 配置（不是进程，只是个 API 调用配置）."""
    model: str
    system_prompt: str
    thinking_disabled: bool = True


@dataclass
class AgentConfig:
    """单个 agent 的配置."""

    id: str
    name: str
    emoji: str
    type: str  # "main"
    llm_base_url: str
    llm_model: str
    thinking_disabled: bool
    tts_provider: str
    tts_voice: str
    system_prompt: str
    doubao_speaker: str = "zh_female_vv_jupiter_bigtts"  # 豆包 S2S O2.0 音色
    tools: list[str] = field(default_factory=list)
    worker: WorkerConfig | None = None


def load_agents_config(config_path: Path | None = None) -> list[AgentConfig]:
    """读 agents_config.json -> list[AgentConfig]."""
    if config_path is None:
        config_path = Path(__file__).resolve().parent.parent.parent / "data" / "agents_config.json"
    if not config_path.exists():
        raise FileNotFoundError(f"agents_config.json not found: {config_path}")
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    configs = []
    for a in raw.get("agents", []):
        llm = a.get("llm", {})
        tts = a.get("tts", {})
        w = a.get("worker", {})
        worker = WorkerConfig(
            model=w.get("model", ""),
            system_prompt=w.get("system_prompt", ""),
            thinking_disabled=w.get("thinking_disabled", True),
        ) if w else None
        configs.append(AgentConfig(
            id=a["id"],
            name=a.get("name", a["id"]),
            emoji=a.get("emoji", "🤖"),
            type=a.get("type", "main"),
            llm_base_url=llm.get("base_url", os.environ.get("LLM_BASE_URL", "")),
            llm_model=llm.get("model", os.environ.get("LLM_MODEL", "")),
            thinking_disabled=llm.get("thinking_disabled", True),
            tts_provider=tts.get("provider", "volcengine"),
            tts_voice=tts.get("voice", "zh_female_vv_uranus_bigtts"),
            doubao_speaker=a.get("doubao_speaker", "zh_female_vv_jupiter_bigtts"),
            system_prompt=a.get("system_prompt", ""),
            tools=a.get("tools", []),
            worker=worker,
        ))
    logger.info(f"Loaded {len(configs)} agent configs: {[c.id for c in configs]}")
    return configs


async def call_worker_llm_with_tools(
    cfg: AgentConfig,
    task: str,
    workspace: Path,
    memory_store,
    on_progress=None,
) -> str:
    """Worker LLM with tool calling loop.

    在 workspace 目录内执行工具调用循环。最大 30 轮，不限制超时。
    on_progress: async callback(text: str)，每调一次工具前推进度。
    """
    from agents.worker_tools import WORKER_TOOL_SCHEMAS, execute_worker_tool

    if not cfg.worker:
        return "错误：该 agent 没有配置后台 worker"

    base_url = cfg.llm_base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {os.environ['LLM_API_KEY']}", "Content-Type": "application/json"}

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": cfg.worker.system_prompt},
        {"role": "user", "content": task},
    ]

    for iteration in range(30):
        body: dict[str, Any] = {
            "model": cfg.worker.model,
            "messages": messages,
            "tools": WORKER_TOOL_SCHEMAS,
            "stream": False,
        }
        if cfg.worker.thinking_disabled:
            model_lower = cfg.worker.model.lower()
            if "glm" in model_lower or "deepseek" in model_lower:
                body["thinking"] = {"type": "disabled"}
            elif "qwen" in model_lower:
                body["enable_thinking"] = False

        try:
            async with httpx.AsyncClient(timeout=None) as client:
                resp = await client.post(f"{base_url}/chat/completions", json=body, headers=headers)
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            logger.error(f"worker LLM call failed at iteration {iteration}: {e}")
            return f"worker LLM 调用失败: {e}"

        msg = data["choices"][0]["message"]

        # 没有工具调用 -> 最终答案
        tool_calls = msg.get("tool_calls")
        if not tool_calls:
            return msg.get("content", "")

        # 有工具调用 -> 执行 + 把结果加回 messages
        messages.append(msg)

        for tc in tool_calls:
            tc_name = tc["function"]["name"]
            tc_args_str = tc["function"]["arguments"]
            try:
                tc_args = json.loads(tc_args_str)
            except Exception:
                tc_args = {}

            # 推进度
            if on_progress:
                await on_progress(f"正在执行 {tc_name}...")

            # 执行工具
            try:
                result = await execute_worker_tool(tc_name, tc_args, workspace, memory_store)
                logger.info(f"worker tool {tc_name} -> {result[:80]}")
            except Exception as e:
                result = f"工具执行失败: {e}"
                logger.error(f"worker tool {tc_name} failed: {e}")

            # 工具结果加回 messages
            messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": result,
            })

    return "任务超过最大轮次（30轮），已停止。部分结果可能不完整。"
