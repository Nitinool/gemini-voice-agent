/**
 * GeminiSettings -- Gemini API 配置面板（放 SettingsDrawer 的 Gemini tab）.
 *
 * 可配置：模型(3.1/2.5)、音色、temperature、penalty、VAD、thinking、
 * 情感对话(2.5)、主动音频(2.5)、上下文压缩。保存后重启生效。
 */
import { useEffect, useState } from 'react';
import { Button } from '@pipecat-ai/voice-ui-kit';
import { useGeminiConfig } from '../hooks/useGeminiConfig';
import type { GeminiConfig } from '../types/rtvi';

const MODELS = [
  { value: 'gemini-3.1-flash-live-preview', label: 'Gemini 3.1 Flash Live（128k 上下文，最新）' },
  { value: 'gemini-2.5-flash-native-audio-preview-12-2025', label: 'Gemini 2.5 Flash Native Audio（32k，情感对话+主动音频）' },
];

const VOICES = ['Aoede', 'Charon', 'Puck', 'Kore', 'Zephyr', 'Sulochan'];
const THINKING_LEVELS = ['minimal', 'low', 'medium', 'high'];

const DEFAULT_CONFIG: GeminiConfig = {
  model: 'gemini-2.5-flash-native-audio-preview-12-2025',
  voice: 'Aoede',
  temperature: 0.7,
  frequency_penalty: 0.3,
  presence_penalty: 0.0,
  language: 'ZH_CN',
  vad_silence_duration_ms: 500,
  vad_prefix_padding_ms: 200,
  context_window_compression: true,
  thinking_level: 'minimal',
  thinking_budget: 0,
  enable_affective_dialog: true,
  proactive_audio: true,
};

export function GeminiSettings() {
  const { config, loading, error, fetchConfig, saveConfig } = useGeminiConfig();
  const [editing, setEditing] = useState<GeminiConfig>(DEFAULT_CONFIG);
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState('');

  useEffect(() => {
    fetchConfig();
  }, [fetchConfig]);

  useEffect(() => {
    if (config) {
      setEditing({ ...DEFAULT_CONFIG, ...config } as GeminiConfig);
    }
  }, [config]);

  const is25 = editing.model.includes('2.5');

  const onSave = async () => {
    if (saving) return;
    setSaving(true);
    setSavedMsg('');
    try {
      const ok = await saveConfig(editing);
      setSavedMsg(ok ? '✓ 已保存，重启 bot 生效' : '✗ 保存失败');
    } finally {
      setSaving(false);
    }
  };

  const update = (key: string, value: unknown) => {
    setEditing((prev) => ({ ...prev, [key]: value }) as GeminiConfig);
  };

  if (loading && !config) return <div className="settings-loading">Loading…</div>;
  if (error && !config) return <div className="settings-error">{error}</div>;

  return (
    <div className="agent-settings">
      <div className="agent-settings-form">
        {/* 模型 */}
        <FieldGroup label="模型">
          <FieldRow label="Model">
            <select
              className="agent-settings-select"
              value={editing.model}
              onChange={(e) => update('model', e.target.value)}
            >
              {MODELS.map((m) => (
                <option key={m.value} value={m.value}>{m.label}</option>
              ))}
            </select>
          </FieldRow>
        </FieldGroup>

        {/* 音色 */}
        <FieldGroup label="语音">
          <FieldRow label="Voice">
            <select
              className="agent-settings-select"
              value={editing.voice}
              onChange={(e) => update('voice', e.target.value)}
            >
              {VOICES.map((v) => (
                <option key={v} value={v}>{v}</option>
              ))}
            </select>
          </FieldRow>
          <FieldRow label="Language">
            <select
              className="agent-settings-select"
              value={editing.language}
              onChange={(e) => update('language', e.target.value)}
            >
              <option value="ZH_CN">中文 (ZH_CN)</option>
              <option value="EN_US">English (EN_US)</option>
              <option value="JA_JP">日本語 (JA_JP)</option>
            </select>
          </FieldRow>
        </FieldGroup>

        {/* 生成参数 */}
        <FieldGroup label="生成参数">
          <FieldRow label="Temperature">
            <input
              className="agent-settings-input is-narrow"
              type="number"
              step="0.1"
              min="0"
              max="2"
              value={editing.temperature}
              onChange={(e) => update('temperature', parseFloat(e.target.value) || 0)}
            />
          </FieldRow>
          <FieldRow label="Frequency Penalty">
            <input
              className="agent-settings-input is-narrow"
              type="number"
              step="0.1"
              min="-2"
              max="2"
              value={editing.frequency_penalty}
              onChange={(e) => update('frequency_penalty', parseFloat(e.target.value) || 0)}
            />
          </FieldRow>
          <FieldRow label="Presence Penalty">
            <input
              className="agent-settings-input is-narrow"
              type="number"
              step="0.1"
              min="-2"
              max="2"
              value={editing.presence_penalty}
              onChange={(e) => update('presence_penalty', parseFloat(e.target.value) || 0)}
            />
          </FieldRow>
        </FieldGroup>

        {/* VAD */}
        <FieldGroup label="VAD（语音活动检测）">
          <FieldRow label="静音判定(ms)">
            <input
              className="agent-settings-input is-narrow"
              type="number"
              step="100"
              min="100"
              max="3000"
              value={editing.vad_silence_duration_ms}
              onChange={(e) => update('vad_silence_duration_ms', parseInt(e.target.value) || 500)}
            />
          </FieldRow>
          <FieldRow label="前缀填充(ms)">
            <input
              className="agent-settings-input is-narrow"
              type="number"
              step="50"
              min="0"
              max="1000"
              value={editing.vad_prefix_padding_ms}
              onChange={(e) => update('vad_prefix_padding_ms', parseInt(e.target.value) || 0)}
            />
          </FieldRow>
        </FieldGroup>

        {/* Thinking */}
        <FieldGroup label="Thinking（思考深度）">
          {is25 ? (
            <FieldRow label="Thinking Budget">
              <input
                className="agent-settings-input is-narrow"
                type="number"
                step="100"
                min="0"
                max="10000"
                value={editing.thinking_budget}
                onChange={(e) => update('thinking_budget', parseInt(e.target.value) || 0)}
              />
              <span className="agent-settings-hint">0 = 禁用思考</span>
            </FieldRow>
          ) : (
            <FieldRow label="Thinking Level">
              <select
                className="agent-settings-select"
                value={editing.thinking_level}
                onChange={(e) => update('thinking_level', e.target.value)}
              >
                {THINKING_LEVELS.map((l) => (
                  <option key={l} value={l}>{l}</option>
                ))}
              </select>
            </FieldRow>
          )}
        </FieldGroup>

        {/* 2.5 专属 */}
        {is25 && (
          <FieldGroup label="2.5 专属功能">
            <label className="agent-settings-checkbox">
              <input
                type="checkbox"
                checked={editing.enable_affective_dialog}
                onChange={(e) => update('enable_affective_dialog', e.target.checked)}
              />
              <span>情感对话（感知用户语气，调整回复风格）</span>
            </label>
            <label className="agent-settings-checkbox">
              <input
                type="checkbox"
                checked={editing.proactive_audio}
                onChange={(e) => update('proactive_audio', e.target.checked)}
              />
              <span>主动音频（模型可选择不回复无关内容）</span>
            </label>
          </FieldGroup>
        )}

        {/* 上下文压缩 */}
        <FieldGroup label="其他">
          <label className="agent-settings-checkbox">
            <input
              type="checkbox"
              checked={editing.context_window_compression}
              onChange={(e) => update('context_window_compression', e.target.checked)}
            />
            <span>上下文窗口压缩（长对话自动压缩）</span>
          </label>
        </FieldGroup>
      </div>

      {/* 保存 */}
      <div className="agent-settings-footer">
        <Button size="sm" onClick={onSave} disabled={saving}>
          {saving ? 'Saving…' : 'Save Config'}
        </Button>
        {savedMsg && <span className="agent-settings-saved">{savedMsg}</span>}
      </div>
      <p className="agent-settings-note">⚠️ 修改后需重启 bot 生效</p>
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
