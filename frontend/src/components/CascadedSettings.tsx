/**
 * CascadedSettings -- 级联模式配置面板（豆包 STT + DeepSeek LLM + 豆包 TTS）.
 *
 * 可配置：STT 资源/语言/判停、TTS 资源/音色/采样率、LLM 模型/temperature、VAD 静音判定。
 * 保存后重启 bot 生效。仅在运行模式 = cascaded 时实际生效。
 */
import { useEffect, useState } from 'react';
import { Button } from '@pipecat-ai/voice-ui-kit';
import { useCascadedConfig } from '../hooks/useCascadedConfig';
import type { CascadedConfig } from '../types/rtvi';

const STT_LANGUAGES = [
  { value: 'zh-CN', label: '中文 (zh-CN)' },
  { value: 'en-US', label: 'English (en-US)' },
];

const DEFAULT_CONFIG: CascadedConfig = {
  stt: { resource_id: 'volc.seedasr.sauc.duration', language: 'zh-CN', end_window_size: 800 },
  tts: { resource_id: 'seed-tts-2.0', voice: 'zh_female_vv_uranus_bigtts', sample_rate: 24000 },
  llm: { model: 'deepseek-chat', temperature: 0.7 },
  vad: { stop_secs: 0.5 },
};

export function CascadedSettings() {
  const { config, loading, error, fetchConfig, saveConfig } = useCascadedConfig();
  const [editing, setEditing] = useState<CascadedConfig>(DEFAULT_CONFIG);
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState('');

  useEffect(() => {
    fetchConfig();
  }, [fetchConfig]);

  useEffect(() => {
    if (config) {
      setEditing({
        stt: { ...DEFAULT_CONFIG.stt, ...config.stt },
        tts: { ...DEFAULT_CONFIG.tts, ...config.tts },
        llm: { ...DEFAULT_CONFIG.llm, ...config.llm },
        vad: { ...DEFAULT_CONFIG.vad, ...config.vad },
      });
    }
  }, [config]);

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

  const updateStt = (key: string, value: unknown) =>
    setEditing((prev) => ({ ...prev, stt: { ...prev.stt, [key]: value } }));
  const updateTts = (key: string, value: unknown) =>
    setEditing((prev) => ({ ...prev, tts: { ...prev.tts, [key]: value } }));
  const updateLlm = (key: string, value: unknown) =>
    setEditing((prev) => ({ ...prev, llm: { ...prev.llm, [key]: value } }));
  const updateVad = (key: string, value: unknown) =>
    setEditing((prev) => ({ ...prev, vad: { ...prev.vad, [key]: value } }));

  if (loading && !config) return <div className="settings-loading">Loading…</div>;
  if (error && !config) return <div className="settings-error">{error}</div>;

  return (
    <div className="agent-settings">
      <div className="agent-settings-form">
        {/* STT */}
        <FieldGroup label="豆包 STT（流式 ASR）">
          <FieldRow label="Resource ID">
            <input
              className="agent-settings-input"
              value={editing.stt.resource_id}
              onChange={(e) => updateStt('resource_id', e.target.value)}
            />
          </FieldRow>
          <FieldRow label="Language">
            <select
              className="agent-settings-select"
              value={editing.stt.language}
              onChange={(e) => updateStt('language', e.target.value)}
            >
              {STT_LANGUAGES.map((l) => (
                <option key={l.value} value={l.value}>{l.label}</option>
              ))}
            </select>
          </FieldRow>
          <FieldRow label="判停窗口(ms)">
            <input
              className="agent-settings-input is-narrow"
              type="number"
              step="100"
              min="200"
              max="3000"
              value={editing.stt.end_window_size}
              onChange={(e) => updateStt('end_window_size', parseInt(e.target.value) || 800)}
            />
          </FieldRow>
        </FieldGroup>

        {/* TTS */}
        <FieldGroup label="豆包 TTS（seed-tts）">
          <FieldRow label="Resource ID">
            <input
              className="agent-settings-input"
              value={editing.tts.resource_id}
              onChange={(e) => updateTts('resource_id', e.target.value)}
            />
          </FieldRow>
          <FieldRow label="Voice（音色）">
            <input
              className="agent-settings-input"
              value={editing.tts.voice}
              onChange={(e) => updateTts('voice', e.target.value)}
            />
          </FieldRow>
          <FieldRow label="采样率(Hz)">
            <select
              className="agent-settings-select"
              value={editing.tts.sample_rate}
              onChange={(e) => updateTts('sample_rate', parseInt(e.target.value) || 24000)}
            >
              <option value={24000}>24000</option>
              <option value={16000}>16000</option>
              <option value={8000}>8000</option>
            </select>
          </FieldRow>
        </FieldGroup>

        {/* LLM */}
        <FieldGroup label="DeepSeek LLM">
          <FieldRow label="Model">
            <input
              className="agent-settings-input"
              value={editing.llm.model}
              onChange={(e) => updateLlm('model', e.target.value)}
            />
          </FieldRow>
          <FieldRow label="Temperature">
            <input
              className="agent-settings-input is-narrow"
              type="number"
              step="0.1"
              min="0"
              max="2"
              value={editing.llm.temperature}
              onChange={(e) => updateLlm('temperature', parseFloat(e.target.value) || 0)}
            />
          </FieldRow>
        </FieldGroup>

        {/* VAD */}
        <FieldGroup label="VAD（本地 Silero）">
          <FieldRow label="静音判定(秒)">
            <input
              className="agent-settings-input is-narrow"
              type="number"
              step="0.1"
              min="0.2"
              max="3"
              value={editing.vad.stop_secs}
              onChange={(e) => updateVad('stop_secs', parseFloat(e.target.value) || 0.5)}
            />
          </FieldRow>
        </FieldGroup>
      </div>

      {/* 保存 */}
      <div className="agent-settings-footer">
        <Button size="sm" onClick={onSave} disabled={saving}>
          {saving ? 'Saving…' : 'Save Config'}
        </Button>
        {savedMsg && <span className="agent-settings-saved">{savedMsg}</span>}
      </div>
      <p className="agent-settings-note">⚠️ 仅在运行模式 = cascaded 时生效；修改后需重启 bot</p>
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
