/**
 * useRuntimeMode -- 运行模式（gemini_live | cascaded）的读取/保存.
 *
 * 后端契约：get_runtime_mode -> { mode } / save_runtime_mode -> { ok, message }
 * 切换模式后需重启 bot 生效（bot.py 启动时读 data/runtime_config.json）。
 */
import { useCallback, useState } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { rtviRequest } from '../api/rtvi';
import { errToString } from '../lib/utils';
import type { GetRuntimeModeResponse, RuntimeMode } from '../types/rtvi';

export interface UseRuntimeModeResult {
  mode: RuntimeMode | null;
  loading: boolean;
  error: string | null;
  fetchMode: () => Promise<RuntimeMode | null>;
  saveMode: (mode: RuntimeMode) => Promise<boolean>;
}

export function useRuntimeMode(): UseRuntimeModeResult {
  const client = usePipecatClient();
  const [mode, setMode] = useState<RuntimeMode | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchMode = useCallback(async (): Promise<RuntimeMode | null> => {
    if (!client) return null;
    setLoading(true);
    setError(null);
    try {
      const resp = await rtviRequest<GetRuntimeModeResponse>(client, 'get_runtime_mode', {}, 5000);
      const m = (resp?.mode ?? 'gemini_live') as RuntimeMode;
      setMode(m);
      return m;
    } catch (err) {
      setError(`get_runtime_mode failed: ${errToString(err)}`);
      return null;
    } finally {
      setLoading(false);
    }
  }, [client]);

  const saveMode = useCallback(
    async (m: RuntimeMode): Promise<boolean> => {
      if (!client) return false;
      try {
        const resp = await rtviRequest<{ ok: boolean; message: string }>(
          client,
          'save_runtime_mode',
          { mode: m },
          5000,
        );
        if (resp?.ok) setMode(m);
        return !!resp?.ok;
      } catch (err) {
        setError(`save_runtime_mode failed: ${errToString(err)}`);
        return false;
      }
    },
    [client],
  );

  return { mode, loading, error, fetchMode, saveMode };
}
