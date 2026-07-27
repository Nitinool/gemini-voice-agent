/**
 * useAgents -- 多 Agent 管理：配置读取 / 切换 / 保存.
 *
 * 通过 RTVI client-request 跟后端交互：
 *   get_agents_config              -> { agents: AgentConfig[] }
 *   switch_agent(agent_id)         -> { ok, agent_id }
 *   save_agents_config({ agents }) -> { ok, message }
 *
 * 后端 sessions_update server message 带 active_agent_id，本 hook 监听它同步当前 agent.
 * 切换 agent 不 reload 页面（WebRTC 不断，bus 瞬时切）.
 */
import { useCallback, useEffect, useState } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { usePipecatEventStream } from '@pipecat-ai/voice-ui-kit';

export interface AgentConfig {
  id: string;
  name: string;
  emoji: string;
  type: 'main' | 'worker';
  llm: {
    base_url: string;
    model: string;
    thinking_disabled: boolean;
  };
  tts: {
    provider: string;
    voice: string;
  };
  system_prompt: string;
  tools: string[];
}

export interface UseAgentsResult {
  agents: AgentConfig[];
  activeAgentId: string;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  switchAgent: (agentId: string) => Promise<boolean>;
  saveAgentsConfig: (agents: AgentConfig[]) => Promise<boolean>;
}

function errToString(err: unknown): string {
  if (err instanceof Error) return err.message;
  if (typeof err === 'string') return err;
  if (err && typeof err === 'object') {
    const anyErr = err as any;
    if (anyErr.data?.error) return String(anyErr.data.error);
    if (anyErr.error) return String(anyErr.error);
  }
  return String(err);
}

export function useAgents(): UseAgentsResult {
  const client = usePipecatClient();
  const { events } = usePipecatEventStream({ maxEvents: 500 });
  const [agents, setAgents] = useState<AgentConfig[]>([]);
  const [activeAgentId, setActiveAgentId] = useState('main');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!client) return;
    setLoading(true);
    setError(null);
    try {
      const resp = (await client.sendClientRequest('get_agents_config', {}, 5000)) as any;
      setAgents(Array.isArray(resp?.agents) ? resp.agents : []);
    } catch (err) {
      setError(`get_agents_config failed: ${errToString(err)}`);
    } finally {
      setLoading(false);
    }
  }, [client]);

  // 监听 sessions_update：同步 active_agent_id + 首次收到时拉 agents 配置
  // sessions_update 只有连接成功后后端才会推，所以用它作为"已连接"信号。
  // 不依赖 !loading：首次 refresh 可能因连接未就绪立刻 reject（loading 很快回 false），
  // 但若 sessions_update 到达时恰好 loading=true，去掉 !loading 才不会错过这次重试机会。
  useEffect(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const t = (events[i] as any)?.type;
      const d = (events[i] as any)?.data;
      if (
        (t === 'serverMessage' || t === 'server-message') &&
        d?.type === 'sessions_update'
      ) {
        setActiveAgentId(String(d.active_agent_id ?? 'main'));
        // agents 还没拉成功过 -> 借这次"已连接"信号重试
        if (agents.length === 0) {
          refresh();
        }
        break;
      }
    }
  }, [events, agents.length, refresh]);

  const switchAgent = useCallback(
    async (agentId: string): Promise<boolean> => {
      if (agentId === activeAgentId) return true;
      // reload 切 agent（清 jotai 实时消息，WebRTC 重连）
      // SessionActivator 会在连接后发 switch_agent RTVI 给后端
      window.location.href = `${window.location.pathname}?agent=${encodeURIComponent(agentId)}`;
      return true;
    },
    [activeAgentId],
  );

  const saveAgentsConfig = useCallback(
    async (configs: AgentConfig[]): Promise<boolean> => {
      if (!client) return false;
      try {
        const resp = (await client.sendClientRequest(
          'save_agents_config',
          { agents: configs },
          5000,
        )) as any;
        if (resp?.ok) {
          setAgents(configs);
          return true;
        }
        setError(resp?.error || 'save_agents_config failed');
        return false;
      } catch (err) {
        setError(`save_agents_config failed: ${errToString(err)}`);
        return false;
      }
    },
    [client],
  );

  return {
    agents,
    activeAgentId,
    loading,
    error,
    refresh,
    switchAgent,
    saveAgentsConfig,
  };
}
