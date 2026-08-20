/**
 * serverMessageStore -- server->client 推送消息的单一存储（Phase 2）.
 *
 * 取代之前 useSessions/useTasks/useAgents/HistoryReplayInjector 各自订阅
 * usePipecatEventStream 扫数组的写法：由 ServerMessageSubscriber 单一订阅
 * useRTVIClientEvent(RTVIEvent.ServerMessage)，每条消息 dispatch 到这里。
 *
 * 存储：sessions / activeSessionId / activeAgentId / tasks。
 * history_replay 仍写入 historyPersonaStore（保留现状，PersonaConversation 直接读）。
 *
 * 竞态修复：tasks_update 到达后置 tasksInitialized=true；get_tasks 兜底拉取
 * 用 setTasksFromFetch，若已 tasksInitialized 则丢弃（避免旧 fetch 覆盖新推送）。
 */
import { useSyncExternalStore } from 'react';
import type { SessionMeta, TaskRecord, HistoryMessage, LatencyMetrics } from '../types/rtvi';
import { setHistoryEntries, type HistoryEntry } from './historyPersonaStore';

export interface ServerMessageState {
  sessions: SessionMeta[];
  activeSessionId: string;
  activeAgentId: string;
  tasks: TaskRecord[];
  tasksInitialized: boolean;
  latency: LatencyMetrics | null;
}

const INITIAL: ServerMessageState = {
  sessions: [],
  activeSessionId: '',
  activeAgentId: 'main',
  tasks: [],
  tasksInitialized: false,
  latency: null,
};

let state: ServerMessageState = INITIAL;
const listeners = new Set<() => void>();

function emit(): void {
  for (const fn of listeners) fn();
}
function patch(p: Partial<ServerMessageState>): void {
  state = { ...state, ...p };
  emit();
}

export function subscribeServerMessages(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}
export function getServerMessageState(): ServerMessageState {
  return state;
}

/** 断连/重连时重置（清掉旧 session/task，避免残留）。*/
export function resetServerMessageState(): void {
  patch({ ...INITIAL });
}

export function useServerMessageState(): ServerMessageState {
  return useSyncExternalStore(subscribeServerMessages, getServerMessageState, getServerMessageState);
}

/**
 * 分发一条 server message（由单一订阅者 ServerMessageSubscriber 调用）。
 * 兼容 payload 两种 shape：直接 {type:'sessions_update',...} 或包装 {data:{type:...}}。
 */
export function dispatchServerMessage(raw: unknown): void {
  if (!raw || typeof raw !== 'object') return;
  const r = raw as Record<string, unknown>;
  // 解包：RTVI ServerMessage 事件可能传 {data:{type,...}} 或直接 {type,...}
  const inner =
    r.data && typeof r.data === 'object' && (r.data as Record<string, unknown>)?.type
      ? (r.data as Record<string, unknown>)
      : r;
  const type = inner?.type;
  if (typeof type !== 'string') return;

  switch (type) {
    case 'sessions_update':
      patch({
        sessions: Array.isArray(inner.sessions) ? (inner.sessions as SessionMeta[]) : [],
        activeSessionId: String(inner.active_session_id ?? ''),
        activeAgentId: String(inner.active_agent_id ?? 'main'),
      });
      break;
    case 'tasks_update':
      patch({
        tasks: Array.isArray(inner.tasks) ? (inner.tasks as TaskRecord[]) : [],
        tasksInitialized: true,
      });
      break;
    case 'history_replay':
      if (Array.isArray(inner.messages)) {
        const list: HistoryEntry[] = [];
        for (const m of inner.messages as HistoryMessage[]) {
          if (!m || (m.role !== 'user' && m.role !== 'assistant')) continue;
          if (typeof m.content !== 'string' || !m.content.trim()) continue;
          list.push({
            role: m.role,
            content: m.content,
            persona: (m as { persona?: string }).persona || '',
          });
        }
        setHistoryEntries(list);
      }
      break;
    case 'latency_update':
      patch({
        latency: {
          response_secs: (inner.response_secs as number | null) ?? null,
          ttfb_secs: (inner.ttfb_secs as number | null) ?? null,
          processing_secs: (inner.processing_secs as number | null) ?? null,
          prompt_tokens: (inner.prompt_tokens as number | null) ?? null,
          completion_tokens: (inner.completion_tokens as number | null) ?? null,
          reasoning_tokens: (inner.reasoning_tokens as number | null) ?? null,
          events: Array.isArray(inner.events) ? (inner.events as string[]) : [],
        },
      });
      break;
  }
}

/** get_tasks 兜底拉取结果（竞态安全：若 tasks_update 已到则忽略旧 fetch）。*/
export function setTasksFromFetch(tasks: TaskRecord[]): void {
  if (state.tasksInitialized) return;
  patch({ tasks });
}

/** list_sessions 手动拉取结果写入 store（refresh 用）。*/
export function setSessionsFromList(resp: {
  sessions?: SessionMeta[];
  active_session_id?: string;
  active_agent_id?: string;
}): void {
  patch({
    sessions: Array.isArray(resp?.sessions) ? resp.sessions : [],
    activeSessionId: String(resp?.active_session_id ?? ''),
    activeAgentId: String(resp?.active_agent_id ?? 'main'),
  });
}
