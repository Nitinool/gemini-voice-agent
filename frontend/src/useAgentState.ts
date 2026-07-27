/**
 * useAgentState —— 从 RTVI 事件流推断 bot 当前会话阶段.
 *
 * 增量处理：只扫上次处理后的新增事件，不每次全扫 500 条。
 * 用 ref 跨 render 保持 phase + lastIdx，useMemo 同步计算。
 *
 * 状态机：
 *   userStartedSpeaking → listening
 *   userStoppedSpeaking  → listening? idle
 *   botLlmStarted        → thinking
 *   botLlmStopped        → thinking? idle
 *   botStartedSpeaking   → speaking
 *   botStoppedSpeaking   → speaking? idle
 *
 * connecting 不在这里推（走 usePipecatConnectionState 更准），调用方自行合并。
 */
import { useMemo, useRef } from 'react';
import { usePipecatEventStream } from '@pipecat-ai/voice-ui-kit';

export type AgentPhase = 'idle' | 'listening' | 'thinking' | 'speaking';

export interface UseAgentStateResult {
  /** 当前会话阶段 */
  readonly phase: AgentPhase;
}

const START_PHASE: Record<string, AgentPhase> = {
  userStartedSpeaking: 'listening',
  botLlmStarted: 'thinking',
  botStartedSpeaking: 'speaking',
};

export function useAgentState(): UseAgentStateResult {
  const { events } = usePipecatEventStream({ maxEvents: 500 });

  // 跨 render 保持状态：phase + 上次处理到的 index
  const phaseRef = useRef<AgentPhase>('idle');
  const lastIdxRef = useRef(0);

  const phase = useMemo<AgentPhase>(() => {
    // events 可能 rotate（旧事件被挤出 500 窗口），此时 lastIdx > length → 从 0 重扫
    const start = lastIdxRef.current > events.length ? 0 : lastIdxRef.current;

    let s = phaseRef.current;
    for (let i = start; i < events.length; i++) {
      const t = (events[i] as any)?.type as string | undefined;
      if (!t) continue;
      if (t in START_PHASE) {
        s = START_PHASE[t];
      } else if (t === 'userStoppedSpeaking' && s === 'listening') {
        s = 'idle';
      } else if (t === 'botLlmStopped' && s === 'thinking') {
        s = 'idle';
      } else if (t === 'botStoppedSpeaking' && s === 'speaking') {
        s = 'idle';
      }
    }

    lastIdxRef.current = events.length;
    phaseRef.current = s;
    return s;
  }, [events]);

  return { phase } as const;
}
