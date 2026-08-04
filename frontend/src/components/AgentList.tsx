/**
 * AgentList -- 顶部 Agent 横向并列选择栏.
 *
 * 所有 agent（1 主 + N Worker）横向排成一行，点击切换 active agent。
 * 切换走 URL reload（?agent=<id>），清 jotai 实时消息，SessionActivator 连上后发 switch_agent。
 * active agent 高亮。
 *
 * 不在挂载时主动 refresh：RTVI 连接此时多半未就绪，sendClientRequest 会 reject 设 error ->
 * 卡在"加载失败"。改由 useAgents 监听 sessions_update（连接就绪信号）触发 refresh。
 */
import { cn } from '@pipecat-ai/voice-ui-kit';
import { useAgents } from '../hooks/useAgents';

export function AgentList() {
  const { agents, activeAgentId, loading, error, switchAgent } = useAgents();

  if (agents.length === 0) {
    return (
      <div className="agent-bar">
        <div className="agent-empty">
          {error ? '加载失败，重连中…' : loading ? 'Loading…' : '连接后加载'}
        </div>
      </div>
    );
  }

  return (
    <div className="agent-bar">
      {agents.map((a) => (
        <button
          key={a.id}
          className={cn('agent-bar-item', a.id === activeAgentId && 'is-active')}
          onClick={() => switchAgent(a.id)}
          title={a.llm?.model || a.name}
        >
          <span className="agent-bar-emoji">{a.emoji}</span>
          <span className="agent-bar-name">{a.name}</span>
          {a.type === 'main' && <span className="agent-bar-mic">🎤</span>}
        </button>
      ))}
    </div>
  );
}
