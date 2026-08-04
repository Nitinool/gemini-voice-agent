/**
 * useAgents -- 多 Agent 管理：配置读取 / 切换 / 保存.
 *
 * Phase 2: activeAgentId 从 serverMessageStore 读（单源，与 useSessions 同源）。
 * agents 配置在 sessions 到达（=已连接信号）时拉取 get_agents_config。
 * 请求方法（switchAgent/saveAgentsConfig）走 rtviRequest。
 *
 * 切换 agent 用整页 reload（清 jotai 实时消息，WebRTC 重连）；
 * SessionActivator 会在连接后发 switch_agent RTVI 给后端。
 */
import { useCallback, useEffect, useState } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { rtviRequest } from '../api/rtvi';
import { errToString } from '../lib/utils';
import { useServerMessageState } from '../stores/serverMessageStore';
import type { AgentConfig, GetAgentsConfigResponse, SaveAgentsConfigResponse } from '../types/rtvi';

export type { AgentConfig } from '../types/rtvi';

export interface UseAgentsResult {
  agents: AgentConfig[];
  activeAgentId: string;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  switchAgent: (agentId: string) => Promise<boolean>;
  saveAgentsConfig: (agents: AgentConfig[]) => Promise<boolean>;
}

export function useAgents(): UseAgentsResult {
  const client = usePipecatClient();
  const { sessions, activeAgentId } = useServerMessageState();
  const [agents, setAgents] = useState<AgentConfig[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!client) return;
    setLoading(true);
    setError(null);
    try {
      const resp = await rtviRequest<GetAgentsConfigResponse>(client, 'get_agents_config', {}, 5000);
      setAgents(Array.isArray(resp?.agents) ? resp.agents : []);
    } catch (err) {
      setError(`get_agents_config failed: ${errToString(err)}`);
    } finally {
      setLoading(false);
    }
  }, [client]);

  // sessions 到达 = 已连接 -> 首次拉 agents 配置（agents 为空时借这个信号重试）
  useEffect(() => {
    if (sessions.length > 0 && agents.length === 0) {
      refresh();
    }
  }, [sessions.length, agents.length, refresh]);

  const switchAgent = useCallback(
    async (agentId: string): Promise<boolean> => {
      if (agentId === activeAgentId) return true;
      window.location.href = `${window.location.pathname}?agent=${encodeURIComponent(agentId)}`;
      return true;
    },
    [activeAgentId],
  );

  const saveAgentsConfig = useCallback(
    async (configs: AgentConfig[]): Promise<boolean> => {
      if (!client) return false;
      try {
        const resp = await rtviRequest<SaveAgentsConfigResponse>(client, 'save_agents_config', { agents: configs }, 5000);
        if (resp?.ok) {
          setAgents(configs);
          return true;
        }
        setError('save_agents_config failed');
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
