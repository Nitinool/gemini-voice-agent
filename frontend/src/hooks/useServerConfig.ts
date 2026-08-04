/**
 * useServerConfig -- 通过 RTVI client-request 拉后端 provider 元信息.
 *
 * 后端协议（get_config -> { provider: { llm, tts, stt } }）：
 *   llm/tts/stt 均为字符串（provider 名），非嵌套对象。
 *   （后端 bot.py 的 get_config handler 返回 {"provider": {"llm":"Gemini Live", ...}}）
 */
import { useCallback, useState } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { rtviRequest } from '../api/rtvi';
import { errToString } from '../lib/utils';
import type { GetConfigResponse } from '../types/rtvi';

export type { GetConfigResponse as ServerConfig } from '../types/rtvi';

export interface UseServerConfigResult {
  config: GetConfigResponse | null;
  loading: boolean;
  error: string | null;
  fetchConfig: () => Promise<GetConfigResponse | null>;
}

export function useServerConfig(): UseServerConfigResult {
  const client = usePipecatClient();
  const [config, setConfig] = useState<GetConfigResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchConfig = useCallback(async (): Promise<GetConfigResponse | null> => {
    if (!client) {
      setError('Pipecat client not ready');
      return null;
    }
    setLoading(true);
    setError(null);
    try {
      const resp = await rtviRequest<GetConfigResponse>(client, 'get_config', {}, 5000);
      const cfg: GetConfigResponse = {
        provider: resp?.provider ?? { llm: '', tts: '', stt: '' },
      };
      setConfig(cfg);
      return cfg;
    } catch (err) {
      setError(`get_config failed: ${errToString(err)}`);
      return null;
    } finally {
      setLoading(false);
    }
  }, [client]);

  return { config, loading, error, fetchConfig };
}
