/**
 * PersonaConversation -- 对话区（单角色，固定豆包配色）.
 *
 * 数据源：usePipecatConversation + historyPersonaStore（历史回放）.
 * 历史栏不做 karaoke 视觉，spoken + unspoken 拼成完整字符串显示.
 * karaoke 灰/黑视觉由独立的 PersonaKaraokeOverlay 字幕组件承担.
 */
import { Fragment, useEffect, useMemo, useRef, useSyncExternalStore } from 'react';
import {
  usePipecatConversation,
  usePipecatClient,
  type ConversationMessage,
  type ConversationMessagePart,
  type BotOutputText,
} from '@pipecat-ai/client-react';
import { BOT_COLOR, BOT_EMOJI, BOT_NAME } from './config';
import { getHistoryEntries, subscribeHistoryEntries } from './historyPersonaStore';

function isBotOutputText(t: unknown): t is BotOutputText {
  return !!t && typeof t === 'object' && 'spoken' in t && 'unspoken' in t;
}

function partToText(part: ConversationMessagePart): string {
  const t = part.text;
  if (isBotOutputText(t)) return t.spoken + t.unspoken;
  if (typeof t === 'string') return t;
  if (t == null) return '';
  return String(t);
}

function messageToText(msg: ConversationMessage): string {
  return msg.parts.map(partToText).join('');
}

export function PersonaConversation() {
  const client = usePipecatClient();
  if (!client) return <PersonaConversationFallback />;
  return <PersonaConversationInner />;
}

function PersonaConversationFallback() {
  return (
    <div className="messages">
      <div className="empty">Initializing…</div>
    </div>
  );
}

function PersonaConversationInner() {
  const { messages } = usePipecatConversation();
  const historyEntries = useSyncExternalStore(subscribeHistoryEntries, getHistoryEntries);

  const displayMessages = useMemo(
    () =>
      messages.filter((m) => {
        if (m.role !== 'user' && m.role !== 'assistant') return false;
        return messageToText(m).trim().length > 0;
      }),
    [messages],
  );

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const totalLen = useMemo(
    () =>
      historyEntries.reduce((sum, m) => sum + m.content.length, 0) +
      displayMessages.reduce((sum, m) => sum + messageToText(m).length, 0),
    [historyEntries, displayMessages],
  );
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, [totalLen, displayMessages.length, historyEntries.length]);

  return (
    <div className="messages" ref={scrollRef}>
      {displayMessages.length === 0 && historyEntries.length === 0 && (
        <div className="empty">Once connected, {BOT_NAME} will say hi…</div>
      )}
      {/* 历史消息 */}
      {historyEntries.map((h, i) => {
        const key = `h-${i}`;
        if (h.role === 'user') {
          return (
            <div key={key} className="msg user">
              <span className="msg-bubble user">{h.content}</span>
              <span className="msg-you">You</span>
            </div>
          );
        }
        return (
          <div key={key} className="msg bot" style={{ ['--c' as any]: BOT_COLOR }}>
            <span className="msg-avatar" style={{ background: BOT_COLOR }}>{BOT_EMOJI}</span>
            <div className="msg-col">
              <span className="msg-name" style={{ color: BOT_COLOR }}>{BOT_NAME}</span>
              <span className="msg-bubble bot" style={{ borderColor: BOT_COLOR }}>{h.content}</span>
            </div>
          </div>
        );
      })}
      {/* 实时消息 */}
      {displayMessages.map((msg) => {
        const text = messageToText(msg);
        if (msg.role === 'user') {
          return (
            <div key={msg.createdAt} className="msg user">
              <span className="msg-bubble user">{text}</span>
              <span className="msg-you">You</span>
            </div>
          );
        }
        return (
          <div key={msg.createdAt} className="msg bot" style={{ ['--c' as any]: BOT_COLOR }}>
            <span className="msg-avatar" style={{ background: BOT_COLOR }}>{BOT_EMOJI}</span>
            <div className="msg-col">
              <span className="msg-name" style={{ color: BOT_COLOR }}>{BOT_NAME}</span>
              <span className="msg-bubble bot" style={{ borderColor: BOT_COLOR }}>{text}</span>
            </div>
          </div>
        );
      })}
    </div>
  );
}
