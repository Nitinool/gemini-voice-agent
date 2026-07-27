/**
 * useSettings —— localStorage 持久化的演示设置.
 *
 * 纯前端，不入库。刷新后保留，换机重置.
 * 字段：collapsed — 左侧 sidebar 是否折叠
 */
import { useCallback, useEffect, useState } from 'react';

const STORAGE_KEY = 'voice-agent-demo-settings';

export interface DemoSettings {
  collapsed: boolean;
}

const DEFAULTS: DemoSettings = {
  collapsed: false,
};

function load(): DemoSettings {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULTS;
    const parsed = JSON.parse(raw) as Partial<DemoSettings>;
    return { collapsed: parsed.collapsed ?? false };
  } catch {
    return DEFAULTS;
  }
}

export interface UseSettingsResult {
  readonly settings: DemoSettings;
  setCollapsed: (collapsed: boolean) => void;
}

export function useSettings(): UseSettingsResult {
  const [settings, setSettings] = useState<DemoSettings>(DEFAULTS);

  useEffect(() => {
    setSettings(load());
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
    } catch {
      /* 忽略写入失败 */
    }
  }, [settings]);

  const setCollapsed = useCallback((collapsed: boolean) => {
    setSettings((s) => ({ ...s, collapsed }));
  }, []);

  return { settings, setCollapsed } as const;
}
