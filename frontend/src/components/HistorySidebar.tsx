/**
 * HistorySidebar —— 左侧常驻历史记录栏（支持折叠）.
 *
 * 展开状态（300px）：header: 折叠按钮 + 状态指示 + 设置齿轮；body: 会话列表 + 消息历史
 * 折叠状态（56px）：header: 展开按钮 + 设置齿轮；body: 隐藏
 */
import { useState } from 'react';
import { Button, cn } from '@pipecat-ai/voice-ui-kit';
import { Settings, PanelLeftClose, PanelLeftOpen } from '../icons';
import { useSettings } from '../hooks/useSettings';
import { PersonaConversation } from './PersonaConversation';
import { AgentStatusInline } from './AgentStatusInline';
import { SettingsDrawer } from './SettingsDrawer';
import { SessionList } from './SessionList';
import { AgentList } from './AgentList';
import { TaskPanel } from './TaskPanel';

export function HistorySidebar() {
  const { settings, setCollapsed } = useSettings();
  const collapsed = settings.collapsed;
  const [settingsOpen, setSettingsOpen] = useState(false);

  return (
    <aside className={cn('history-sidebar', collapsed && 'is-collapsed')}>
      <div className="history-header">
        <Button
          variant="ghost"
          size="sm"
          isIcon
          className="history-collapse-btn"
          onClick={() => setCollapsed(!collapsed)}
          aria-label={collapsed ? 'Expand' : 'Collapse'}
          title={collapsed ? 'Expand' : 'Collapse'}
        >
          {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
        </Button>

        <AgentStatusInline />

        <Button
          variant="ghost"
          size="sm"
          isIcon
          aria-label="Settings"
          onClick={() => setSettingsOpen(true)}
        >
          <Settings />
        </Button>
      </div>

      <div className="history-body">
        <AgentList />
        <TaskPanel />
        <SessionList />
        <PersonaConversation />
      </div>

      <SettingsDrawer open={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </aside>
  );
}
