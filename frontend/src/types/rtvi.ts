/**
 * RTVI 消息/响应的共享类型。
 *
 * 所有 client->server 请求的响应、server->client 推送消息的 shape 都在这里定义，
 * 消灭各 hook 里的 `as any`。shape 严格对齐后端 `server/bot.py` 的 on_client_message
 * 与各 store 的 to_dict / replay_messages。
 */

// ============================================================================
// 共享实体（对齐后端 to_dict）
// ============================================================================

/** 会话元数据（SessionMeta.to_dict）*/
export interface SessionMeta {
  session_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  agent_id: string;
  agent_name: string;
  agent_emoji: string;
  system_prompt: string;
  tts_voice: string;
}

/** 后台任务记录（TaskRecord.to_dict）*/
export interface TaskRecord {
  task_id: string;
  agent_id: string;
  agent_name: string;
  agent_emoji: string;
  session_id: string;
  task: string;
  status: 'running' | 'done' | 'failed' | 'interrupted';
  result: string;
  error: string;
  started_at: string;
  completed_at: string;
  unread: boolean;
  progress: string;
}
/** Agent 配置（bot._cfg_to_dict）*/
export interface AgentConfig {
  id: string;
  name: string;
  emoji: string;
  type: 'main' | 'worker';
  llm: {
    base_url: string;
    model: string;
    thinking_disabled: boolean;
  };
  tts: {
    provider: string;
    voice: string;
  };
  doubao_speaker?: string;
  system_prompt: string;
  tools: string[];
  worker?: {
    model: string;
    system_prompt: string;
    thinking_disabled: boolean;
  } | null;
}

/** 历史回放的单条消息（SessionManager.replay_messages）*/
export interface HistoryMessage {
  role: 'user' | 'assistant';
  content: string;
}

// ============================================================================
// client -> server 请求响应
// ============================================================================

/** 通用错误响应（部分请求失败时）*/
export interface RtviErrorResponse {
  ok: false;
  error: string;
}

// ============================================================================
// Gemini API 配置
// ============================================================================

export interface GeminiConfig {
  model: string;
  voice: string;
  temperature: number;
  frequency_penalty: number;
  presence_penalty: number;
  language: string;
  vad_silence_duration_ms: number;
  vad_prefix_padding_ms: number;
  context_window_compression: boolean;
  thinking_level: string;
  thinking_budget: number;
  enable_affective_dialog: boolean;
  proactive_audio: boolean;
}

export interface GetGeminiConfigResponse {
  config: Partial<GeminiConfig>;
}

export interface SaveGeminiConfigResponse {
  ok: true;
  message: string;
}

// ============================================================================
// 级联模式配置 + 运行模式
// ============================================================================

export interface CascadedConfig {
  stt: {
    resource_id: string;
    language: string;
    end_window_size: number;
  };
  tts: {
    resource_id: string;
    voice: string;
    sample_rate: number;
  };
  llm: {
    model: string;
    temperature: number;
  };
  vad: {
    stop_secs: number;
  };
}

export interface GetCascadedConfigResponse {
  config: Partial<CascadedConfig>;
}

export type RuntimeMode = 'gemini_live' | 'cascaded';

export interface GetRuntimeModeResponse {
  mode: RuntimeMode;
}

export interface ListSessionsResponse {
  sessions: SessionMeta[];
  active_session_id: string;
  active_agent_id: string;
}

export interface NewSessionResponse {
  ok: true;
  session: SessionMeta;
}

export type SwitchSessionResponse =
  | { ok: true; session: SessionMeta }
  | RtviErrorResponse;

export type DeleteSessionResponse =
  | { ok: true }
  | RtviErrorResponse;

export type RenameSessionResponse =
  | { ok: true; session: SessionMeta | null }
  | RtviErrorResponse;

/** 后端 get_config 实际返回字符串（provider 名），非嵌套对象。*/
export interface GetConfigResponse {
  provider: {
    llm: string;
    tts: string;
    stt: string;
  };
}

export interface GetAgentsConfigResponse {
  agents: AgentConfig[];
}

export interface SaveAgentsConfigResponse {
  ok: true;
  message: string;
}

export interface SwitchAgentResponse {
  ok: boolean;
  agent_id?: string;
}

export interface GetTasksResponse {
  tasks: TaskRecord[];
}

export interface OkResponse {
  ok: true;
}

export interface ReadMemoryResponse {
  content: string;
}

// ============================================================================
// server -> client 推送消息（判别联合，按 data.type 收窄）
// ============================================================================

export interface SessionsUpdateMessage {
  type: 'sessions_update';
  sessions: SessionMeta[];
  active_session_id: string;
  active_agent_id: string;
}

export interface TasksUpdateMessage {
  type: 'tasks_update';
  tasks: TaskRecord[];
}

export interface HistoryReplayMessage {
  type: 'history_replay';
  messages: HistoryMessage[];
}

// ============================================================================
// 延迟指标（latency_update 推送）
// ============================================================================

export interface LatencyMetrics {
  response_secs: number | null;
  ttfb_secs: number | null;
  processing_secs: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  reasoning_tokens: number | null;
  events: string[];
}

export interface LatencyUpdateMessage {
  type: 'latency_update';
  response_secs: number | null;
  ttfb_secs: number | null;
  processing_secs: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  reasoning_tokens: number | null;
  events: string[];
}

/** 所有自定义 server 消息的判别联合。*/
export type ServerMessage =
  | SessionsUpdateMessage
  | TasksUpdateMessage
  | HistoryReplayMessage
  | LatencyUpdateMessage
  | { type: string; [key: string]: unknown };

/** 类型守卫：从 ServerMessage 收窄到具体类型。*/
export function isSessionsUpdate(m: ServerMessage): m is SessionsUpdateMessage {
  return m.type === 'sessions_update';
}
export function isTasksUpdate(m: ServerMessage): m is TasksUpdateMessage {
  return m.type === 'tasks_update';
}
export function isHistoryReplay(m: ServerMessage): m is HistoryReplayMessage {
  return m.type === 'history_replay';
}
