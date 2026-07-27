/**
 * useTasks -- 后台任务状态管理。
 *
 * 监听后端 tasks_update server message，同步任务列表。
 * 任务状态：running（进行中）/ done（完成，有 result）
 */
import { useEffect, useState } from 'react';
import { usePipecatEventStream } from '@pipecat-ai/voice-ui-kit';

export interface TaskInfo {
  task_id: string;
  agent_id: string;
  agent_name: string;
  task: string;
  status: 'running' | 'done';
  result: string;
  started_at: string;
  completed_at: string;
}

export function useTasks() {
  const { events } = usePipecatEventStream({ maxEvents: 500 });
  const [tasks, setTasks] = useState<TaskInfo[]>([]);

  useEffect(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const t = (events[i] as any)?.type;
      const d = (events[i] as any)?.data;
      if ((t === 'serverMessage' || t === 'server-message') && d?.type === 'tasks_update') {
        setTasks(Array.isArray(d.tasks) ? d.tasks : []);
        break;
      }
    }
  }, [events]);

  return { tasks };
}
