/**
 * SettingsDrawer -- 右侧滑出的设置抽屉.
 *
 * 三个 tab：Provider（只读展示 LLM/TTS/STT 元信息）+ Agents（编辑多 Agent 配置）+ Memory（查看 bot 记忆）.
 */
import { useEffect, useState } from 'react';
import { Button, cn } from '@pipecat-ai/voice-ui-kit';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { useServerConfig } from '../hooks/useServerConfig';
import { MemoryPanel } from './MemoryPanel';
import { AgentSettings } from './AgentSettings';
import { GeminiSettings } from './GeminiSettings';

interface SettingsDrawerProps {
  open: boolean;
  onClose: () => void;
}

export function SettingsDrawer({ open, onClose }: SettingsDrawerProps) {
  const client = usePipecatClient();
  const { config, loading, error, fetchConfig } = useServerConfig();
  const [tab, setTab] = useState<'provider' | 'gemini' | 'agents' | 'memory'>('provider');

  useEffect(() => {
    if (!open || !client) return;
    fetchConfig();
  }, [open, client, fetchConfig]);

  return (
    <>
      <div
        className={cn('settings-drawer-backdrop', open && 'is-open')}
        onClick={onClose}
      />
      <aside className={cn('settings-drawer', open && 'is-open')}>
        <div className="settings-drawer-header">
          <span className="settings-drawer-title">Settings</span>
          <Button variant="ghost" size="sm" isIcon onClick={onClose} aria-label="Close">
            <CloseIcon />
          </Button>
        </div>

        <div className="settings-drawer-tabs">
          <button
            className={cn('settings-drawer-tab', tab === 'provider' && 'is-active')}
            onClick={() => setTab('provider')}
          >
            Provider
          </button>
          <button
            className={cn('settings-drawer-tab', tab === 'gemini' && 'is-active')}
            onClick={() => setTab('gemini')}
          >
            Gemini
          </button>
          <button
            className={cn('settings-drawer-tab', tab === 'agents' && 'is-active')}
            onClick={() => setTab('agents')}
          >
            Agents
          </button>
          <button
            className={cn('settings-drawer-tab', tab === 'memory' && 'is-active')}
            onClick={() => setTab('memory')}
          >
            Memory
          </button>
        </div>

        <div className="settings-drawer-body">
          {tab === 'provider' && (
            <>
              {loading && <div className="settings-loading">Loading…</div>}
              {error && <div className="settings-error">{error}</div>}
              {!loading && !error && !config && !client && (
                <div className="settings-empty">Connect to load settings.</div>
              )}
              {config && (
                <div className="settings-provider">
                  <ProviderGroup title="LLM" rows={[
                    ['Provider', config.provider.llm || '-'],
                  ]} />
                  <ProviderGroup title="TTS" rows={[
                    ['Provider', config.provider.tts || '-'],
                  ]} />
                  <ProviderGroup title="STT" rows={[
                    ['Provider', config.provider.stt || '-'],
                  ]} />
                  <p className="settings-provider-note">
                    Provider settings are read-only. To change them, update the server
                    environment variables and restart the bot.
                  </p>
                </div>
              )}
            </>
          )}
          {tab === 'gemini' && <GeminiSettings />}
          {tab === 'agents' && <AgentSettings />}
          {tab === 'memory' && <MemoryPanel />}
        </div>

        <div className="settings-drawer-footer">
          <div style={{ flex: 1 }} />
          <Button variant="ghost" size="sm" onClick={onClose}>Close</Button>
        </div>
      </aside>
    </>
  );
}

function ProviderGroup({
  title,
  rows,
}: {
  title: string;
  rows: [string, string | number][];
}) {
  return (
    <div className="settings-provider-group">
      <div className="settings-provider-title">{title}</div>
      {rows.map(([k, v]) => (
        <div key={k} className="settings-provider-row">
          <span className="settings-provider-key">{k}</span>
          <span className="settings-provider-val">{String(v)}</span>
        </div>
      ))}
    </div>
  );
}

function CloseIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M18 6 6 18" />
      <path d="m6 6 12 12" />
    </svg>
  );
}
