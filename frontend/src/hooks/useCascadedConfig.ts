/**
 * useCascadedConfig -- 级联模式（豆包STT + DeepSeek + 豆包TTS）配置的读取/保存.
 *
 * 后端契约：get_cascaded_config -> { config } / save_cascaded_config -> { ok, message }
 */
import { useCallback, useState } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { rtviRequest } from '../api/rtvi';
import { errToString } from '../lib/utils';
import type {
  CascadedConfig,
  GetCascadedConfigResponse,
  SaveGeminiConfigResponse,
} from '../types/rtvi';

export interface UseCascadedConfigResult {
  config: Partial<CascadedConfig> | null;
  loading: boolean;
  error: string | null;
  fetchConfig: () => Promise<Partial<CascadedConfig> | null>;
  saveConfig: (config: CascadedConfig) => Promise<boolean>;
}

export function useCascadedConfig(): UseCascadedConfigResult {
  const client = usePipecatClient();
  const [config, setConfig] = useState<Partial<CascadedConfig> | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchConfig = useCallback(async (): Promise<Partial<CascadedConfig> | null> => {
    if (!client) return null;
    setLoading(true);
    setError(null);
    try {
      const resp = await rtviRequest<GetCascadedConfigResponse>(client, 'get_cascaded_config', {}, 5000);
      setConfig(resp?.config ?? {});
      return resp?.config ?? {};
    } catch (err) {
      setError(`get_cascaded_config failed: ${errToString(err)}`);
      return null;
    } finally {
      setLoading(false);
    }
  }, [client]);

  const saveConfig = useCallback(
    async (cfg: CascadedConfig): Promise<boolean> => {
      if (!client) return false;
      try {
        const resp = await rtviRequest<SaveGeminiConfigResponse>(client, 'save_cascaded_config', cfg, 5000);
        return !!resp?.ok;
      } catch (err) {
        setError(`save_cascaded_config failed: ${errToString(err)}`);
        return false;
      }
    },
    [client],
  );

  return { config, loading, error, fetchConfig, saveConfig };
}
