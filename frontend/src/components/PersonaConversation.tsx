/**
 * PersonaConversation -- 对话区（单角色，固定豆包配色）.
 *
 * 数据源：usePipecatConversation + historyPersonaStore（历史回放）.
 * 历史栏不做 karaoke 视觉，spoken + unspoken 拼成完整字符串显示.
 * karaoke 灰/黑视觉由独立的 PersonaKaraokeOverlay 字幕组件承担.
 */
import { useEffect, useMemo, useRef, useSyncExternalStore } from 'react';
import {
  usePipecatConversation,
  usePipecatClient,
  type ConversationMessage,
  type ConversationMessagePart,
  type BotOutputText,
} from '@pipecat-ai/client-react';
import { BOT_COLOR } from '../config';
import { useAgents } from '../hooks/useAgents';
import { getHistoryEntries, subscribeHistoryEntries } from '../stores/historyPersonaStore';
import { stripCjkSpaces } from '../lib/utils';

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
  return stripCjkSpaces(msg.parts.map(partToText).join(''));
}

/** 预计算每条消息的文本，避免 filter 和 render 各算一次。*/
interface DisplayItem {
  msg: ConversationMessage;
  text: string;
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
  const { agents, activeAgentId } = useAgents();
  const activeAgent = agents.find((a) => a.id === activeAgentId);
  const botName = activeAgent?.name || 'AI';
  const botEmoji = activeAgent?.emoji || '🤖';

  const displayMessages = useMemo<DisplayItem[]>(
    () =>
      messages
        .filter((m) => m.role === 'user' || m.role === 'assistant')
        .map((m) => ({ msg: m, text: messageToText(m) }))
        .filter((x) => x.text.trim().length > 0),
    [messages],
  );

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const totalLen = useMemo(
    () =>
      historyEntries.reduce((sum, m) => sum + m.content.length, 0) +
      displayMessages.reduce((sum, x) => sum + x.text.length, 0),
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
        <div className="empty">Once connected, {botName} will say hi…</div>
      )}
      {/* 历史消息 */}
      {historyEntries.map((h, i) => {
        const key = `h-${i}`;
        if (h.role === 'user') {
          return (
            <div key={key} className="msg user">
              <span className="msg-bubble user">{stripCjkSpaces(h.content)}</span>
              <span className="msg-you">You</span>
            </div>
          );
        }
        return (
          <div key={key} className="msg bot" style={{ ['--c' as never]: BOT_COLOR } as React.CSSProperties}>
            <div className="msg-col">
              <span className="msg-name" style={{ color: BOT_COLOR }}>{botEmoji} {botName}</span>
              <span className="msg-bubble bot" style={{ borderColor: BOT_COLOR }}>{stripCjkSpaces(h.content)}</span>
            </div>
          </div>
        );
      })}
      {/* 实时消息 */}
      {displayMessages.map((x, i) => {
        // 稳定 key：role + createdAt + index，防同毫秒碰撞
        const key = `${x.msg.role}-${x.msg.createdAt}-${i}`;
        if (x.msg.role === 'user') {
          return (
            <div key={key} className="msg user">
              <span className="msg-bubble user">{x.text}</span>
              <span className="msg-you">You</span>
            </div>
          );
        }
        return (
          <div key={key} className="msg bot" style={{ ['--c' as never]: BOT_COLOR } as React.CSSProperties}>
            <div className="msg-col">
              <span className="msg-name" style={{ color: BOT_COLOR }}>{botEmoji} {botName}</span>
              <span className="msg-bubble bot" style={{ borderColor: BOT_COLOR }}>{x.text}</span>
            </div>
          </div>
        );
      })}
    </div>
  );
}
