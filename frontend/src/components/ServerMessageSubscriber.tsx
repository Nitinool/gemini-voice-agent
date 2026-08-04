/**
 * ServerMessageSubscriber -- 单一订阅 server->client 的 serverMessage 事件，分发到 store.
 *
 * 取代之前 useSessions/useTasks/useAgents/HistoryReplayInjector 各自订阅
 * usePipecatEventStream 的 5× 重复订阅。整个应用只渲染一个本组件（在 App 里）。
 *
 * 用官方 voice-ui-kit `usePipecatEventStream({ includeEvents: ['serverMessage'] })`
 * 只收 serverMessage 事件，逐条 dispatch 到 serverMessageStore（+ historyPersonaStore）。
 *
 * 注：client-react 的 `useRTVIClientEvent` 更"按事件订阅"，但其依赖的 RTVIEvent 类型
 * 未从 client-react 导出（SDK 类型 bug），无法强类型调用，故用 includeEvents 过滤方案。
 *
 * 分内外两层：外层用 usePipecatClient 探测，client 没就绪时 return null，
 * 避免内层 hook 在无 Provider 时抛错。
 */
import { useEffect, useRef } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { usePipecatEventStream } from '@pipecat-ai/voice-ui-kit';
import { dispatchServerMessage } from '../stores/serverMessageStore';

export function ServerMessageSubscriber() {
  const client = usePipecatClient();
  if (!client) return null;
  return <ServerMessageSubscriberInner />;
}

function ServerMessageSubscriberInner() {
  const { events } = usePipecatEventStream({ includeEvents: ['serverMessage'], maxEvents: 500 });
  const lastIdxRef = useRef(0);

  useEffect(() => {
    // events 可能 rotate（旧事件挤出 500 窗口），此时 lastIdx > length -> 从 0 重扫
    const start = lastIdxRef.current > events.length ? 0 : lastIdxRef.current;
    for (let i = start; i < events.length; i++) {
      const ev = events[i] as { type?: string; data?: unknown };
      if (ev?.type === 'serverMessage' || ev?.type === 'server-message') {
        const data = ev.data as { type?: string; agent_id?: string; session_id?: string };
        // 语音切角色：拦截，触发 reload（不走 store，是 action 不是 data）
        if (data?.type === 'voice_switch_agent' && data.agent_id) {
          const sid = data.session_id || '';
          window.location.href = `${window.location.pathname}?agent=${encodeURIComponent(data.agent_id)}&session=${encodeURIComponent(sid)}`;
          return; // 页面要 reload，不再处理后续事件
        }
        // ev.data = { type: 'sessions_update' | 'tasks_update' | 'history_replay', ... }
        dispatchServerMessage(ev.data);
      }
    }
    lastIdxRef.current = events.length;
  }, [events]);

  return null;
}
