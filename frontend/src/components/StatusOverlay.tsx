/**
 * StatusOverlay -- plasma 中央的状态指示浮层.
 *
 * 显示规则：
 *   connecting -> SpinLoader + "Connecting…"
 *   listening  -> "Listening…"
 *   thinking   -> "Thinking…"
 *   speaking   -> 不显示（字幕本身就是说话指示，避免和 karaoke 重叠）
 *   idle       -> "Listening…"（连接后默认监听状态）
 *
 * 绝对定位在 transcript-stage 底部，不占 flex 空间，不会被字幕顶上去。
 */
import {
  SpinLoader,
  usePipecatConnectionState,
} from '@pipecat-ai/voice-ui-kit';
import { useAgentPhase } from '../hooks/AgentStateContext';

export function StatusOverlay() {
  const { isConnected, isConnecting } = usePipecatConnectionState();
  const phase = useAgentPhase();

  // 连接中优先显示
  if (isConnecting || !isConnected) {
    return (
      <div className="status-overlay">
        <SpinLoader />
        <span className="status-label">Connecting…</span>
      </div>
    );
  }

  // speaking 时不显示（字幕本身就是说话指示）
  if (phase === 'speaking') return null;

  // idle -> "Listening…"，其他阶段按实际显示
  const displayPhase = phase === 'idle' ? 'listening' : phase;

  let label: string;
  if (displayPhase === 'listening') label = 'Listening…';
  else if (displayPhase === 'thinking') label = 'Thinking…';
  else return null;

  return (
    <div className="status-overlay">
      <span className="status-label">{label}</span>
    </div>
  );
}
