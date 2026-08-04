/**
 * useSessions -- 会话管理：列表 / 新建 / 切换 / 删除 / 重命名.
 *
 * Phase 2: sessions/activeSessionId/activeAgentId 从 serverMessageStore 读
 * （由 ServerMessageSubscriber 单订阅 sessions_update 推送写入）。
 * 请求方法（refresh/create/switch/delete/rename）仍走 rtviRequest。
 *
 * 切换/新建会话靠整页 reload（jotai messages 无 clear API，SmallWebRTC 不支持同实例重连）。
 */
import { useCallback, useState } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { rtviRequest } from '../api/rtvi';
import { errToString } from '../lib/utils';
import { useServerMessageState, setSessionsFromList } from '../stores/serverMessageStore';
import type {
  SessionMeta,
  ListSessionsResponse,
  NewSessionResponse,
  DeleteSessionResponse,
  RenameSessionResponse,
} from '../types/rtvi';

export type { SessionMeta as SessionInfo } from '../types/rtvi';

export interface UseSessionsResult {
  sessions: SessionMeta[];
  activeSessionId: string;
  activeAgentId: string;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  createSession: () => Promise<SessionMeta | null>;
  switchSession: (sid: string) => Promise<boolean>;
  deleteSession: (sid: string) => Promise<boolean>;
  renameSession: (sid: string, title: string) => Promise<boolean>;
}

export function useSessions(): UseSessionsResult {
  const client = usePipecatClient();
  const { sessions, activeSessionId, activeAgentId } = useServerMessageState();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!client) return;
    setLoading(true);
    setError(null);
    try {
      const resp = await rtviRequest<ListSessionsResponse>(client, 'list_sessions', {}, 5000);
      setSessionsFromList(resp);
    } catch (err) {
      setError(`list_sessions failed: ${errToString(err)}`);
    } finally {
      setLoading(false);
    }
  }, [client]);

  const createSession = useCallback(
    async (): Promise<SessionMeta | null> => {
      if (!client) return null;
      try {
        const resp = await rtviRequest<NewSessionResponse>(client, 'new_session', {}, 5000);
        if (resp?.ok && resp.session) {
          const sid = resp.session.session_id as string;
          const agent = activeAgentId || 'main';
          window.location.href = `${window.location.pathname}?agent=${encodeURIComponent(agent)}&session=${encodeURIComponent(sid)}`;
          return resp.session;
        }
        setError('new_session failed');
        return null;
      } catch (err) {
        setError(`new_session failed: ${errToString(err)}`);
        return null;
      }
    },
    [client, activeAgentId],
  );

  const switchSession = useCallback(
    async (sid: string): Promise<boolean> => {
      if (!client) return false;
      const agent = activeAgentId || 'main';
      window.location.href = `${window.location.pathname}?agent=${encodeURIComponent(agent)}&session=${encodeURIComponent(sid)}`;
      return true;
    },
    [client, activeAgentId],
  );

  const deleteSession = useCallback(
    async (sid: string): Promise<boolean> => {
      if (!client) return false;
      try {
        const resp = await rtviRequest<DeleteSessionResponse>(client, 'delete_session', { session_id: sid }, 5000);
        if (resp?.ok) return true;
        setError('delete_session failed');
        return false;
      } catch (err) {
        setError(`delete_session failed: ${errToString(err)}`);
        return false;
      }
    },
    [client],
  );

  const renameSession = useCallback(
    async (sid: string, title: string): Promise<boolean> => {
      if (!client) return false;
      try {
        const resp = await rtviRequest<RenameSessionResponse>(client, 'rename_session', { session_id: sid, title }, 5000);
        if (resp?.ok) return true;
        setError('rename_session failed');
        return false;
      } catch (err) {
        setError(`rename_session failed: ${errToString(err)}`);
        return false;
      }
    },
    [client],
  );

  return {
    sessions,
    activeSessionId,
    activeAgentId,
    loading,
    error,
    refresh,
    createSession,
    switchSession,
    deleteSession,
    renameSession,
  };
}
