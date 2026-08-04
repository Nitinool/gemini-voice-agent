/**
 * AgentStateContext -- useAgentState 提成 context，避免 3 个组件各自订阅事件流.
 *
 * 之前 StatusOverlay / AgentStatusInline / PersonaKaraokeOverlay 各自调用
 * useAgentState() -> 各自 usePipecatEventStream 订阅 + 各自计算 phase。
 * 现在由 AgentStateProvider 单实例计算，消费方用 useAgentPhase() 读 context。
 */
import { type ReactNode, createContext, useContext } from 'react';
import { useAgentState, type AgentPhase } from './useAgentState';

export type { AgentPhase };

const AgentStateContext = createContext<AgentPhase>('idle');

export function AgentStateProvider({ children }: { children: ReactNode }) {
  const { phase } = useAgentState();
  return <AgentStateContext.Provider value={phase}>{children}</AgentStateContext.Provider>;
}

export function useAgentPhase(): AgentPhase {
  return useContext(AgentStateContext);
}
