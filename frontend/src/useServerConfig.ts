/**
 * useServerConfig —— 通过 RTVI client-request 拉后端 provider 元信息.
 *
 * 后端协议（单角色版）：
 *   get_config → { provider: { llm, tts, stt } }
 */
import { useCallback, useState } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';

export interface ServerProviderInfo {
  llm: { provider: string; model: string; base_url: string };
  tts: { provider: string; voice: string };
  stt: { provider: string; resource: string };
}

export interface ServerConfig {
  provider: ServerProviderInfo;
}

export interface UseServerConfigResult {
  config: ServerConfig | null;
  loading: boolean;
  error: string | null;
  fetchConfig: () => Promise<ServerConfig | null>;
}

function errToString(err: unknown): string {
  if (err instanceof Error) return err.message;
  if (typeof err === 'string') return err;
  if (err && typeof err === 'object') {
    const anyErr = err as any;
    if (anyErr.data?.error) return String(anyErr.data.error);
    if (anyErr.error) return String(anyErr.error);
  }
  return String(err);
}

export function useServerConfig(): UseServerConfigResult {
  const client = usePipecatClient();
  const [config, setConfig] = useState<ServerConfig | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchConfig = useCallback(async (): Promise<ServerConfig | null> => {
    if (!client) {
      setError('Pipecat client not ready');
      return null;
    }
    setLoading(true);
    setError(null);
    try {
      const resp = (await client.sendClientRequest('get_config', {}, 5000)) as any;
      const cfg: ServerConfig = { provider: resp?.provider ?? { llm: {}, tts: {}, stt: {} } };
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
