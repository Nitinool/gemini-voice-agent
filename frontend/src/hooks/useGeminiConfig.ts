/**
 * useGeminiConfig -- Gemini API 配置的读取/保存.
 *
 * 后端契约：get_gemini_config -> { config } / save_gemini_config -> { ok, message }
 */
import { useCallback, useState } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { rtviRequest } from '../api/rtvi';
import { errToString } from '../lib/utils';
import type { GeminiConfig, GetGeminiConfigResponse, SaveGeminiConfigResponse } from '../types/rtvi';

export interface UseGeminiConfigResult {
  config: Partial<GeminiConfig> | null;
  loading: boolean;
  error: string | null;
  fetchConfig: () => Promise<Partial<GeminiConfig> | null>;
  saveConfig: (config: GeminiConfig) => Promise<boolean>;
}

export function useGeminiConfig(): UseGeminiConfigResult {
  const client = usePipecatClient();
  const [config, setConfig] = useState<Partial<GeminiConfig> | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchConfig = useCallback(async (): Promise<Partial<GeminiConfig> | null> => {
    if (!client) return null;
    setLoading(true);
    setError(null);
    try {
      const resp = await rtviRequest<GetGeminiConfigResponse>(client, 'get_gemini_config', {}, 5000);
      setConfig(resp?.config ?? {});
      return resp?.config ?? {};
    } catch (err) {
      setError(`get_gemini_config failed: ${errToString(err)}`);
      return null;
    } finally {
      setLoading(false);
    }
  }, [client]);

  const saveConfig = useCallback(
    async (cfg: GeminiConfig): Promise<boolean> => {
      if (!client) return false;
      try {
        const resp = await rtviRequest<SaveGeminiConfigResponse>(client, 'save_gemini_config', cfg, 5000);
        return !!resp?.ok;
      } catch (err) {
        setError(`save_gemini_config failed: ${errToString(err)}`);
        return false;
      }
    },
    [client],
  );

  return { config, loading, error, fetchConfig, saveConfig };
}
