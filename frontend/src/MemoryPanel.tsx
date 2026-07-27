/**
 * MemoryPanel -- 显示 bot 的记忆内容（MEMORY.md）.
 *
 * 通过 RTVI read_memory 消息读后端 MemoryStore 全文。
 */
import { useEffect, useState } from 'react';
import { usePipecatClient } from '@pipecat-ai/client-react';
import { usePipecatConnectionState } from '@pipecat-ai/voice-ui-kit';

export function MemoryPanel() {
  const client = usePipecatClient();
  const { isConnected } = usePipecatConnectionState();
  const [content, setContent] = useState('');
  const [loading, setLoading] = useState(false);

  const fetchMemory = async () => {
    if (!client || !isConnected) return;
    setLoading(true);
    try {
      const resp = (await client.sendClientRequest('read_memory', {}, 5000)) as any;
      setContent(resp?.content || '');
    } catch {
      setContent('读取失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (isConnected) {
      fetchMemory();
    }
  }, [isConnected]);

  return (
    <div className="memory-panel">
      <div className="memory-panel-header">
        <span className="memory-panel-title">记忆</span>
        <button
          className="memory-panel-refresh"
          onClick={fetchMemory}
          disabled={loading || !isConnected}
        >
          {loading ? '...' : '刷新'}
        </button>
      </div>
      <pre className="memory-panel-content">
        {content || '暂无记忆'}
      </pre>
    </div>
  );
}
