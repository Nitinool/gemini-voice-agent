/**
 * TaskPanel -- 后台任务面板（跨角色/会话统一）。
 *
 * - 展示所有任务（最新在前，后端已按 created_iso 排序）
 * - 状态图标：running 🔄 / done ✅ / failed ❌ / interrupted ⚠️
 * - 未读小圆点：完成后未查看（后端 unread 标记）
 * - 点击任务 -> 标记已读 + 跳到该任务所属会话的聊天（结果在聊天历史里）
 *   （会话切换是整页 reload：SmallWebRTC 不支持同实例重连，沿用既有约定）
 * - hover 出现删除按钮 -> 删除任务
 */
import { useState } from 'react';
import { cn } from '@pipecat-ai/voice-ui-kit';
import { Trash2 } from '../icons';
import { useTasks, type TaskInfo, type TaskStatus } from '../hooks/useTasks';

export function TaskPanel() {
  const { tasks, viewTask, deleteTask } = useTasks();
  const [busy, setBusy] = useState(false);

  if (tasks.length === 0) return null;

  const running = tasks.filter((t) => t.status === 'running');
  const unreadCount = tasks.filter((t) => t.unread).length;

  const openTask = async (t: TaskInfo) => {
    if (busy || !t.session_id) return;
    setBusy(true);
    // 标记已读（best-effort，不 await），再跳转到该会话聊天
    void viewTask(t.task_id);
    const url = `${window.location.pathname}?agent=${encodeURIComponent(
      t.agent_id,
    )}&session=${encodeURIComponent(t.session_id)}`;
    window.location.href = url;
  };

  const onDelete = async (taskId: string, e: React.MouseEvent) => {
    e.stopPropagation();
    if (busy) return;
    if (!confirm('删除这个任务？')) return;
    setBusy(true);
    try {
      await deleteTask(taskId);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="task-panel">
      <div className="task-panel-header">
        <span className="task-panel-title">后台任务</span>
        <span className="task-panel-meta">
          {running.length > 0 && <span className="task-panel-running">{running.length} 进行中</span>}
          {unreadCount > 0 && <span className="task-panel-unread">{unreadCount} 未读</span>}
        </span>
      </div>
      <div className="task-panel-items">
        {tasks.map((t) => (
          <div
            key={t.task_id}
            className={cn('task-item', `is-${t.status}`, t.unread && 'is-unread')}
            onClick={() => openTask(t)}
            role="button"
            tabIndex={0}
            title={t.session_id ? '点击跳到该会话' : ''}
          >
            <div className="task-item-header">
              <span className="task-item-status">{statusIcon(t.status)}</span>
              <span className="task-item-emoji">{t.agent_emoji || '🤖'}</span>
              <span className="task-item-agent">{t.agent_name}</span>
              <span className="task-item-desc">{t.task}</span>
              {t.unread && <span className="task-item-unread-dot" aria-label="未读" />}
              {t.completed_at && <span className="task-item-time">{t.completed_at}</span>}
              <button
                className="task-item-del"
                onClick={(e) => onDelete(t.task_id, e)}
                aria-label="Delete task"
                title="Delete task"
              >
                <Trash2 />
              </button>
            </div>
            {t.status === 'running' && t.progress && (
              <div className="task-item-progress">{t.progress}</div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

function statusIcon(status: TaskStatus) {
  switch (status) {
    case 'running':
      return <Spinner />;
    case 'done':
      return '✅';
    case 'failed':
      return '❌';
    case 'interrupted':
      return '⚠️';
    default:
      return '•';
  }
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
