/**
 * SessionActivator -- 连接成功后，根据 URL 参数切 agent + session.
 *
 * URL 格式：?agent=<agent_id>&session=<sid>
 * - ?agent=  指定要激活的 agent（默认 main）。reload 切 agent 时带这个参数。
 * - ?session= 指定要切换的会话。reload 切会话时带这个参数。
 *
 * 流程：
 *   1. 发 switch_agent(agent_id, trigger_greeting=!session) -- 后端切 agent + 推 sessions_update + history_replay + greeting
 *   2. 如果有 ?session=，再发 switch_session(sid) -- 后端切会话 + 推 history_replay
 *   3. 清掉 URL 参数避免刷新时重复触发
 *
 * 用模块级 flag 防重复（useRef 在组件 remount 时会重置，导致 switch_agent 被反复发送）。
 */
import { useEffect } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { usePipecatConnectionState } from '@pipecat-ai/voice-ui-kit';

// 模块级 flag：同一页面生命周期内只发一次 switch_agent
let hasFired = false;

export function SessionActivator() {
  const client = usePipecatClient();
  const { isConnected } = usePipecatConnectionState();

  useEffect(() => {
    if (!client || !isConnected || hasFired) return;
    hasFired = true;

    const params = new URLSearchParams(window.location.search);
    const agentId = params.get('agent') || 'main';
    const sid = params.get('session');

    // 先切 agent（如果没有 ?session= 且无历史，后端会触发 greeting）
    client
      .sendClientRequest('switch_agent', { agent_id: agentId, trigger_greeting: !sid }, 5000)
      .then(() => {
        if (sid) {
          return client.sendClientRequest('switch_session', { session_id: sid }, 5000);
        }
      })
      .then(() => {
        // 清掉 URL 参数
        window.history.replaceState({}, '', window.location.pathname);
      })
      .catch((e: unknown) => {
        console.error('SessionActivator failed', e);
        // 失败了允许重试
        hasFired = false;
      });
  }, [client, isConnected]);

  return null;
}
