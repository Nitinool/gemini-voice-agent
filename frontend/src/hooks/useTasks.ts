/**
 * useTasks -- 后台任务状态管理（持久化、跨角色/会话统一）。
 *
 * Phase 2: tasks 从 serverMessageStore 读（由 ServerMessageSubscriber 单订阅
 * tasks_update 推送写入）。连接后 get_tasks 兜底拉取用 setTasksFromFetch
 * （竞态安全：若 tasks_update 已到则丢弃旧 fetch）。
 * viewTask/deleteTask 走 rtviRequest。
 */
import { useCallback, useEffect } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { usePipecatConnectionState } from '@pipecat-ai/voice-ui-kit';
import { rtviRequest } from '../api/rtvi';
import { errToString } from '../lib/utils';
import { useServerMessageState, setTasksFromFetch } from '../stores/serverMessageStore';
import type { TaskRecord, GetTasksResponse, OkResponse } from '../types/rtvi';

export type { TaskRecord as TaskInfo } from '../types/rtvi';
export type TaskStatus = TaskRecord['status'];

export interface UseTasksResult {
  tasks: TaskRecord[];
  viewTask: (taskId: string) => Promise<void>;
  deleteTask: (taskId: string) => Promise<boolean>;
}

export function useTasks(): UseTasksResult {
  const client = usePipecatClient();
  const { isConnected } = usePipecatConnectionState();
  const { tasks } = useServerMessageState();

  // 连接后拉一次持久化任务（兜底；竞态安全：tasks_update 已到则忽略）
  useEffect(() => {
    if (!client || !isConnected) return;
    rtviRequest<GetTasksResponse>(client, 'get_tasks', {}, 5000)
      .then((resp) => setTasksFromFetch(Array.isArray(resp?.tasks) ? resp.tasks : []))
      .catch((e: unknown) => console.error('get_tasks failed', errToString(e)));
  }, [client, isConnected]);

  const viewTask = useCallback(
    async (taskId: string): Promise<void> => {
      if (!client) return;
      try {
        await rtviRequest<OkResponse>(client, 'view_task', { task_id: taskId }, 5000);
      } catch (e) {
        console.error('view_task failed', errToString(e));
      }
    },
    [client],
  );

  const deleteTask = useCallback(
    async (taskId: string): Promise<boolean> => {
      if (!client) return false;
      try {
        const resp = await rtviRequest<OkResponse>(client, 'delete_task', { task_id: taskId }, 5000);
        return !!resp?.ok;
      } catch (e) {
        console.error('delete_task failed', errToString(e));
        return false;
      }
    },
    [client],
  );

  return { tasks, viewTask, deleteTask };
}
