/**
 * LatencyBadge -- 顶部延迟指标小条，实时显示最近一轮的关键耗时.
 *
 * 数据来自 useLatency（latency_update 推送）。每轮 bot 开口时刷新。
 * 显示：端到端响应 / LLM TTFB / LLM 完整生成 / token 用量。
 */
import { useLatency } from '../hooks/useLatency';

function fmt(secs: number | null): string {
  return secs != null ? `${secs.toFixed(2)}s` : '-';
}

export function LatencyBadge() {
  const lat = useLatency();
  if (!lat) return null;

  return (
    <div className="latency-badge" title={lat.events.length ? lat.events.join('\n') : undefined}>
      <span className="latency-item" title="用户说完 -> bot 开口">
        <span className="latency-label">响应</span>
        <span className="latency-value">{fmt(lat.response_secs)}</span>
      </span>
      <span className="latency-item" title="LLM 首 token 延迟">
        <span className="latency-label">TTFB</span>
        <span className="latency-value">{fmt(lat.ttfb_secs)}</span>
      </span>
      <span className="latency-item" title="LLM 完整生成耗时（含 reasoning）">
        <span className="latency-label">LLM</span>
        <span className="latency-value">{fmt(lat.processing_secs)}</span>
      </span>
      {lat.completion_tokens != null && (
        <span className="latency-item" title={`prompt ${lat.prompt_tokens ?? '-'} / completion ${lat.completion_tokens} / reasoning ${lat.reasoning_tokens ?? '-'}`}>
          <span className="latency-label">tok</span>
          <span className="latency-value">{lat.completion_tokens}</span>
        </span>
      )}
    </div>
  );
}
