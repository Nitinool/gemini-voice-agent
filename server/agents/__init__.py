"""agents - 豆包端到端实时语音架构.

主 agent: DoubaoRealtimeService（端到端 S2S），无独立 LLM/TTS service。
worker: delegate_task 工具的后台 HTTP 调用（Phase 3 启用，Phase 2 禁用工具）。
"""

from agents.config import (
    AgentConfig,
    WorkerConfig,
    call_worker_llm_with_tools,
    load_agents_config,
)

__all__ = ["AgentConfig", "WorkerConfig", "load_agents_config", "call_worker_llm_with_tools"]
