/**
 * TaskPanel -- 后台任务面板，显示 delegate_task 派发的任务状态。
 *
 * running: 🔄 旋转图标
 * done: ✅ 打勾，可展开看结果
 * 点击 done 任务可清除
 */
import { useState } from 'react';
import { cn } from '@pipecat-ai/voice-ui-kit';
import { useTasks } from './useTasks';

export function TaskPanel() {
  const { tasks } = useTasks();
  const [expanded, setExpanded] = useState<string | null>(null);

  if (tasks.length === 0) return null;

  const running = tasks.filter((t) => t.status === 'running');
  const done = tasks.filter((t) => t.status === 'done');

  return (
    <div className="task-panel">
      <div className="task-panel-header">
        <span className="task-panel-title">后台任务</span>
        {running.length > 0 && <span className="task-panel-running">{running.length} 个进行中</span>}
      </div>
      <div className="task-panel-items">
        {tasks.map((t) => (
          <div
            key={t.task_id}
            className={cn('task-item', t.status === 'running' && 'is-running', t.status === 'done' && 'is-done')}
            onClick={() => t.status === 'done' && setExpanded(expanded === t.task_id ? null : t.task_id)}
          >
            <div className="task-item-header">
              <span className="task-item-status">
                {t.status === 'running' ? <Spinner /> : '✅'}
              </span>
              <span className="task-item-agent">{t.agent_name}</span>
              <span className="task-item-desc">{t.task}</span>
              {t.status === 'done' && (
                <span className="task-item-time">{t.completed_at}</span>
              )}
            </div>
            {t.status === 'done' && expanded === t.task_id && t.result && (
              <div className="task-item-result">{t.result}</div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

function Spinner() {
  return (
    <span className="task-spinner" aria-label="running">
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round">
        <path d="M21 12a9 9 0 1 1-6.219-8.56" />
      </svg>
    </span>
  );
}
