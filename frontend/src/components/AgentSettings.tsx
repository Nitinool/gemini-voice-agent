/**
 * AgentSettings -- Agent 配置编辑面板（放 SettingsDrawer 的 Agents tab）.
 *
 * 读 get_agents_config，编辑后 save_agents_config。
 * 保存后需重启 bot 生效（配置在启动时读取）。
 */
import { useEffect, useState } from 'react';
import { Button, cn } from '@pipecat-ai/voice-ui-kit';
import { useAgents, type AgentConfig } from '../hooks/useAgents';

const AVAILABLE_TOOLS = [
  'get_weather',
  'look_at_camera',
  'memory_write',
  'memory_search',
  'memory_read',
];

export function AgentSettings() {
  const { agents, loading, error, refresh, saveAgentsConfig } = useAgents();
  const [editing, setEditing] = useState<AgentConfig[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState('');

  useEffect(() => {
    refresh();
  }, [refresh]);

  // 同步 agents -> editing（首次加载或 agents 变化时）
  useEffect(() => {
    if (agents.length > 0 && editing.length === 0) {
      setEditing(agents);
      setSelectedId(agents[0]?.id ?? '');
    }
  }, [agents, editing.length]);

  const selected = editing.find((a) => a.id === selectedId);

  const updateField = (field: string, value: string | boolean | string[]) => {
    setEditing((prev) =>
      prev.map((a) => (a.id === selectedId ? { ...a, [field]: value } : a)),
    );
  };

  const updateLLM = (field: string, value: string | boolean | string[]) => {
    setEditing((prev) =>
      prev.map((a) =>
        a.id === selectedId
          ? { ...a, llm: { ...a.llm, [field]: value } }
          : a,
      ),
    );
  };

  const updateTTS = (field: string, value: string | boolean | string[]) => {
    setEditing((prev) =>
      prev.map((a) =>
        a.id === selectedId
          ? { ...a, tts: { ...a.tts, [field]: value } }
          : a,
      ),
    );
  };

  const toggleTool = (tool: string) => {
    if (!selected) return;
    const has = selected.tools.includes(tool);
    updateField('tools', has ? selected.tools.filter((t) => t !== tool) : [...selected.tools, tool]);
  };

  const onSave = async () => {
    if (saving) return;
    setSaving(true);
    setSavedMsg('');
    try {
      const ok = await saveAgentsConfig(editing);
      setSavedMsg(ok ? '✓ 已保存，重启 bot 生效' : '✗ 保存失败');
    } finally {
      setSaving(false);
    }
  };

  if (loading && editing.length === 0) {
    return <div className="settings-loading">Loading…</div>;
  }
  if (error && editing.length === 0) {
    return <div className="settings-error">{error}</div>;
  }
  if (!selected) {
    return <div className="settings-empty">No agents.</div>;
  }

  return (
    <div className="agent-settings">
      {/* Agent 选择器 */}
      <div className="agent-settings-selector">
        {editing.map((a) => (
          <button
            key={a.id}
            className={cn('agent-settings-tab', a.id === selectedId && 'is-active')}
            onClick={() => setSelectedId(a.id)}
          >
            <span>{a.emoji}</span>
            <span>{a.name}</span>
          </button>
        ))}
      </div>

      {/* 编辑表单 */}
      <div className="agent-settings-form">
        <FieldGroup label="基本">
          <FieldRow label="ID">
            <input className="agent-settings-input is-readonly" value={selected.id} readOnly />
          </FieldRow>
          <FieldRow label="名称">
            <input
              className="agent-settings-input"
              value={selected.name}
              onChange={(e) => updateField('name', e.target.value)}
            />
          </FieldRow>
          <FieldRow label="Emoji">
            <input
              className="agent-settings-input is-narrow"
              value={selected.emoji}
              onChange={(e) => updateField('emoji', e.target.value)}
              maxLength={4}
            />
          </FieldRow>
          <FieldRow label="类型">
            <select
              className="agent-settings-select"
              value={selected.type}
              onChange={(e) => updateField('type', e.target.value)}
            >
              <option value="main">main（主聊天，语音）</option>
              <option value="worker">worker（后台任务）</option>
            </select>
          </FieldRow>
        </FieldGroup>

        <FieldGroup label="LLM">
          <FieldRow label="Model">
            <input
              className="agent-settings-input"
              value={selected.llm.model}
              onChange={(e) => updateLLM('model', e.target.value)}
              placeholder="glm-5.2 / deepseek-v4-flash / qwen-..."
            />
          </FieldRow>
          <FieldRow label="Base URL">
            <input
              className="agent-settings-input"
              value={selected.llm.base_url}
              onChange={(e) => updateLLM('base_url', e.target.value)}
            />
          </FieldRow>
          <FieldRow label="禁用思维">
            <label className="agent-settings-checkbox">
              <input
                type="checkbox"
                checked={selected.llm.thinking_disabled}
                onChange={(e) => updateLLM('thinking_disabled', e.target.checked)}
              />
              <span>thinking_disabled</span>
            </label>
          </FieldRow>
        </FieldGroup>

        <FieldGroup label="TTS">
          <FieldRow label="Provider">
            <select
              className="agent-settings-select"
              value={selected.tts.provider}
              onChange={(e) => updateTTS('provider', e.target.value)}
            >
              <option value="volcengine">volcengine</option>
              <option value="deepgram">deepgram</option>
            </select>
          </FieldRow>
          <FieldRow label="Voice">
            <input
              className="agent-settings-input"
              value={selected.tts.voice}
              onChange={(e) => updateTTS('voice', e.target.value)}
            />
          </FieldRow>
        </FieldGroup>

        <FieldGroup label="System Prompt">
          <textarea
            className="agent-settings-textarea"
            value={selected.system_prompt}
            onChange={(e) => updateField('system_prompt', e.target.value)}
            rows={6}
          />
        </FieldGroup>

        <FieldGroup label="工具">
          <div className="agent-settings-tools">
            {AVAILABLE_TOOLS.map((tool) => (
              <label key={tool} className="agent-settings-checkbox">
                <input
                  type="checkbox"
                  checked={selected.tools.includes(tool)}
                  onChange={() => toggleTool(tool)}
                />
                <span>{tool}</span>
              </label>
            ))}
          </div>
        </FieldGroup>
      </div>

      {/* 保存 */}
      <div className="agent-settings-footer">
        <Button size="sm" onClick={onSave} disabled={saving}>
          {saving ? 'Saving…' : 'Save Config'}
        </Button>
        {savedMsg && <span className="agent-settings-saved">{savedMsg}</span>}
      </div>
      <p className="agent-settings-note">⚠️ 修改后需重启 bot 生效（配置在启动时读取）</p>
    </div>
  );
}

function FieldGroup({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="agent-settings-group">
      <div className="agent-settings-group-label">{label}</div>
      {children}
    </div>
  );
}

function FieldRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="agent-settings-row">
      <label className="agent-settings-row-label">{label}</label>
      <div className="agent-settings-row-input">{children}</div>
    </div>
  );
}
