/**
 * useLatency -- 读取最近一轮的延迟指标（由 latency_update 推送写入 store）.
 *
 * 每轮对话结束后（bot 开始说话），后端推 latency_update，包含：
 * response_secs（端到端）/ ttfb_secs（首token）/ processing_secs（LLM完整生成）/ token 用量。
 */
import { useServerMessageState } from '../stores/serverMessageStore';
import type { LatencyMetrics } from '../types/rtvi';

export function useLatency(): LatencyMetrics | null {
  return useServerMessageState().latency;
}
