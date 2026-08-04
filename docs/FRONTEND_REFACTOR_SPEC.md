# 前端重构 Spec：贴合 pipecat 官方 SDK

> 目标：把 `gemini-voice-agent/frontend` 重构为**按 pipecat 官方 client SDK + Voice UI Kit 预期方式**使用，消除当前"跟 SDK 对着干"的写法（无 Tailwind 手写兜底、5× 事件流扫描、`as any` 满天飞、自建绕过组件）。
> 后端（pipecat `GeminiLiveLLMService` + Gemini Live API）已贴合官方，本 spec 聚焦前端。

## 一、现状与根因

| 问题 | 根因 | 官方预期 |
|---|---|---|
| voice-ui-kit 的下拉/Select/Tooltip/设备选择器无样式或不可用 | 缺 Tailwind v4 引擎 + 缺 `@import "tailwindcss"` / `@import ".../utilities"` | 官方要求三行 import + Tailwind v4（`@tailwindcss/vite`） |
| `UserAudioControl` 设备下拉点不开/无选项 | ① Button 非 forwardRef（Radix asChild 警告）；② `DailyMediaManager.initialize` 因无摄像头 NotFoundError 中断，`enumerateDevices` 没执行 -> 设备列表空 | 摄像头关掉（`enableCam:false`）让 initialize 走完；Tailwind 装上让下拉可见 |
| 5+ 处 `usePipecatEventStream` 各自扫 500 条数组 | 用了 voice-ui-kit 的低级流封装做扫描 | 官方 `client-react` 提供 `useRTVIClientEvent(event, handler)` 按事件类型订阅 |
| 所有 `sendClientRequest` 结果 `as any` | 无 typed wrapper | `sendClientRequest(msgType,data,timeout): Promise<unknown>`，包一层 `sendClientRequest<T>` |
| 对话渲染手写过滤/合并 | 没用官方 helper | `usePipecatConversation` + `filterEmptyMessages`/`mergeMessages`/`sortByCreatedAt`/`deduplicateFunctionCalls` |
| 自建 `BotSpeakerPicker` 绕过 kit | kit 输出选择器不可用 | Tailwind 装上后用 kit 的 `UserAudioOutputControl`（+ `BotAudioOutput` 已内置 `setSinkId`） |
| 1378 行单体 `index.css` + 200 行死规则 + 29 处 `!important` | 用 `[data-slot]` 手写覆盖 kit 样式 | Tailwind 接管后，删除绝大多数覆盖；只保留 app 专属布局样式 |
| `src/` 26 文件平铺 | 无结构 | 按 feature 模块化（参考 CountBot `src/modules/`） |

## 二、原则

1. **贴合官方**：优先用 `@pipecat-ai/client-react` 的 hooks 和 `voice-ui-kit` 的组件，按官方文档方式接入；不绕过、不重造。
2. **官方缺失才自建**：仅在官方 SDK 确认不支持的点（如 SmallWebRTC 设备枚举缺陷）才写最小 workaround，并在代码 + 本 spec 注明原因。
3. **类型安全**：所有 RTVI 请求/响应/消息有共享类型，消灭 `as any`。
4. **单一数据流**：server->client 消息单订阅、单分发。
5. **渐进、不破坏**：分阶段，每阶段可独立验证，UI 不中断。

## 三、官方 API 对齐（核心决策）

### 3.1 安装 Tailwind v4（地基）
官方 Voice UI Kit 文档（https://voiceuikit.pipecat.ai/styling）要求：
```css
@import "tailwindcss";
@import "@pipecat-ai/voice-ui-kit/styles";
@import "@pipecat-ai/voice-ui-kit/utilities";
```
- 装 `tailwindcss@^4` + `@tailwindcss/vite`（vite 插件），`vite.config.ts` 加 `tailwindcss()` 插件。
- `index.css` 顶部加这三行 import，删除手写的 `[data-slot=...]` 覆盖（绝大多数由 Tailwind 接管）。
- **风险**：Tailwind v4 preflight 会重置元素默认样式。当前 `index.css` 的 app 专属布局（`.app-shell`/`.history-sidebar`/`.app-stage` 等）用具体选择器，不受 preflight 影响；但需验证 Plasma/TranscriptOverlay 视觉无回归。迁移期保留 app 布局 CSS，仅删 kit 覆盖类。
- 装完后：`UserAudioControl`/`UserAudioOutputControl`/`Select`/`Tooltip`/`DropdownMenu` 等 kit 组件**按设计工作**。

### 3.2 事件订阅：`useRTVIClientEvent` 替代 `usePipecatEventStream` 扫描
官方 `client-react` 导出 `useRTVIClientEvent<E>(event, handler)`（typed，按 RTVIEvent 订阅）。
- server 推送的自定义消息（`sessions_update`/`tasks_update`/`history_replay`/`tasks_update` 等）都走 `RTVIEvent.ServerMessage`（`data.type` 区分）。
- 新建 `useServerMessages()`：**单次** `useRTVIClientEvent(RTVIEvent.ServerMessage, dispatch)`，按 `data.type` 分发到一个 reducer/jotai atom。
- `useSessions`/`useTasks`/`useAgents`/`HistoryReplayInjector` 改为**读 atom**，不再各自 `usePipecatEventStream`。
- 设备/连接事件用各自 typed 事件：`RTVIEvent.AvailableMicsUpdated`/`AvailableSpeakersUpdated`/`SpeakerUpdated`/`TransportStateChanged`/`BotReady`（按需）。
- `useAgentState`（idle/listening/thinking/speaking）提成 context，单实例计算，3 个消费方共享。

### 3.3 对话渲染：`usePipecatConversation` + helpers
- 用 `usePipecatConversation()` 取消息，`filterEmptyMessages` + `mergeMessages` + `sortByCreatedAt` 处理。
- 历史 replay 仍走 `historyPersonaStore`（外部 store），与实时消息合并渲染（保留现状，kit 不支持 persona 字段合并）。
- 消息 key 用 `${role}-${createdAt}-${index}` 防同毫秒碰撞（或用 kit 的消息 id）。

### 3.4 Typed RTVI API 层：`src/api/rtvi.ts`
```ts
// 封装官方 sendClientRequest(msgType, data, timeout): Promise<unknown>
export async function rtviRequest<T>(type: string, data?: unknown, timeout?: number): Promise<T> {
  const client = usePipecatClient(); // 或由参数传入
  return (await client!.sendClientRequest(type, data ?? {}, timeout)) as T;
}
```
- `src/types/rtvi.ts` 定义所有响应/消息类型：`ListSessionsResponse`、`SessionMeta`、`GetAgentsConfigResponse`、`AgentConfig`、`GetTasksResponse`、`TaskRecord`、`SessionsUpdate`、`TasksUpdate`、`HistoryReplay`、`ServerMessage`（判别联合，按 `type` 收窄）。
- 各 hook 的 `sendClientRequest as any` 全部替换。

### 3.5 设备处理：用 kit 组件 + 记录 SDK 限制
- `enableCam:false` 保留（无摄像头，避免 initialize 中断）。
- Tailwind 装上后，用 kit 的 `UserAudioControl`（含麦克风下拉）+ `UserAudioOutputControl`（扬声器下拉）。`BotAudioOutput`（kit 默认渲染）已内置 `setSinkId`，选扬声器即路由。
- **SDK 限制（需验证）**：SmallWebRTC transport 的 `DailyMediaManager.getAllSpeakers()/getAllMics()` 是否能在 `enableCam:false`（initialize 走完）后正常 `enumerateDevices`。若能 -> kit 下拉直接可用，删除 `BotSpeakerPicker`。若仍空/抛错 -> 保留最小自建 picker（`navigator.mediaDevices.enumerateDevices()` + `setSinkId`），在 `src/lib/` 内注明"绕过 SmallWebRTC 设备枚举缺陷，见 spec §3.5"。
- `CameraPreview`：`enableCam:false` 下死代码，删除（或 feature flag）。

## 四、目标结构

```
frontend/src/
├── main.tsx
├── App.tsx                      # PipecatAppBase + 布局，精简
├── assets/
│   └── styles/
│       ├── tokens.css           # 设计 token（spacing/radius/font/shadow，参考 CountBot）
│       └── app.css              # 仅 app 专属布局（.app-shell/.history-sidebar/.app-stage/.app-control-bar）
├── api/
│   └── rtvi.ts                  # typed sendClientRequest<T> wrapper
├── types/
│   └── rtvi.ts                  # 所有 RTVI 请求/响应/消息类型（判别联合）
├── lib/
│   └── utils.ts                 # errToString（单一来源）、cn 包装等
├── hooks/
│   ├── useServerMessages.ts     # ★ 单订阅 + 分发到 atom
│   ├── useAgentState.ts         # 提成 context（单实例 phase）
│   ├── useToast.ts / useConfirm.ts / useDebounce.ts  # 共享 hook（参考 CountBot）
│   └── useSessions.ts / useAgents.ts / useTasks.ts / useServerConfig.ts / useSettings.ts  # 读 atom，typed
├── stores/
│   ├── serverMessageStore.ts    # server 消息 reducer/atom（sessions/tasks/agents 派生）
│   └── historyPersonaStore.ts   # 现状保留
└── modules/                     # feature 模块（组件 + 局部样式共置）
    ├── chat/        (PersonaConversation, PersonaKaraokeOverlay, HistoryReplayInjector, TranscriptOverlay)
    ├── sessions/    (SessionList, SessionActivator)
    ├── agents/      (AgentList, AgentSettings, AgentStatusInline)
    ├── tasks/       (TaskPanel)
    ├── memory/      (MemoryPanel)
    └── settings/    (SettingsDrawer)
```
- 每个 `modules/<feature>/` 内聚自己的组件 + `styles/<Comp>.css`（替换单体 index.css）。
- `components/ui/`：暂不自建（kit 提供）；仅当确认 kit 某组件不可用才补。

## 五、API 映射表（现状 -> 官方）

| 现状 | 官方替代 |
|---|---|
| 5× `usePipecatEventStream({maxEvents:500})` + 反向扫 | `useServerMessages()`（单 `useRTVIClientEvent(ServerMessage, dispatch)`）+ atom |
| `useAgentState` ×3 实例 | `AgentStateProvider`（context，单订阅） |
| `(events[i] as any).data` | typed `ServerMessage` 判别联合 + 类型守卫 |
| `client.sendClientRequest(...) as any` | `rtviRequest<T>(...)` |
| 手写消息过滤/合并 | `filterEmptyMessages` + `mergeMessages` + `sortByCreatedAt` |
| 手写 `[data-slot]` CSS 覆盖 | Tailwind v4（kit 自带样式） |
| `BotSpeakerPicker` 自建 | kit `UserAudioOutputControl`（验证 enumerateDevices 后；否则最小自建并注明） |
| `index.css` 1378 行单体 | `tokens.css` + `app.css` + 各组件共置 `.css` |
| `errToString` ×4 | `lib/utils.ts` 单一 |
| `confirm()` 阻塞 | `useConfirm`（可复用 CountBot 模式） |

## 六、迁移阶段（每阶段可独立验证）

**Phase 0 — 地基（最高优先，解锁一切）**
- 装 Tailwind v4 + `@tailwindcss/vite`；`index.css` 加三行官方 import。
- 验证：UI 不崩、Plasma/字幕视觉无大回归；kit 下拉/Select 可见。
- 风险点：preflight 回归。保留 app 布局 CSS，仅删 kit 覆盖。

**Phase 1 — 类型 + API 层**
- 建 `types/rtvi.ts` + `api/rtvi.ts`；各 hook 的 `sendClientRequest as any` 换成 `rtviRequest<T>`。
- `errToString` 收敛到 `lib/utils.ts`。

**Phase 2 — 单一事件流**
- 建 `hooks/useServerMessages.ts` + `stores/serverMessageStore.ts`（reducer/atom）。
- `useSessions`/`useTasks`/`useAgents`/`HistoryReplayInjector` 改读 atom，删除各自 `usePipecatEventStream`。
- `useAgentState` 提成 `AgentStateProvider`，3 消费方共享。
- 顺手修 `HistoryReplayInjector` 扫描方向、`useTasks` fetch/push 竞态。

**Phase 3 — 用回 kit 组件 + 清理**
- `enableCam:false` 下验证 kit 设备下拉（`UserAudioControl`/`UserAudioOutputControl`）是否可用；可用则删 `BotSpeakerPicker`；不可用则保留最小自建并注明。
- 删 `CameraPreview`（死代码）、死 CSS、未用 import（`Fragment`/`plasmaRef`）。
- 对话渲染换 `usePipecatConversation` + helpers；修消息 key。

**Phase 4 — 结构重组**
- 按目标结构挪文件到 `modules/` + `hooks/` + `api/` + `types/` + `lib/` + `assets/styles/`。
- 拆 `index.css` 到 `tokens.css` + `app.css` + 各组件 `.css`。
- 加 ESLint + `noUnusedLocals`/`exhaustive-deps` + type-check 脚本；删 `package-lock.json`。

## 七、风险与开放问题

1. **Tailwind preflight 回归**：可能影响 Plasma canvas 容器、TranscriptOverlay 文字。Phase 0 需逐一目测；必要时用 `@layer` 或局部 `preflight` 关闭。
2. **SmallWebRTC 设备枚举**：`getAllSpeakers/Mics` 在 `enableCam:false` 后是否能 enumerate（Daily 机器是否真返设备）。决定 kit 下拉是否可用 vs 保留自建。Phase 3 验证。
3. **`Button` 非 forwardRef 警告**：kit 的 `DropdownMenuTrigger asChild` 仍有 ref 警告。Radix Slot 仍会合并 onClick（下拉能开），ref 警告可忽略；若实际点不开则向上游报 issue / 局部 patch。
4. **Firefox `setSinkId`**：Firefox 旧版不支持 -> 输出选择在 Firefox 可能失效。文档化"输出选择建议 Chrome/Edge；Firefox 用系统默认+刷新"。
5. **历史 replay 不并入 jotai**：保留 `historyPersonaStore`（kit 会合并同角色消息且不支持 persona 字段），不强行"官方化"。
6. **i18n**：中英混杂。本轮**不做** i18n（规模不够），仅统一文案语言（按 `lang=zh-CN` 全中文）；i18n 列为后续。

## 八、不做（本轮）

- i18n 框架（仅统一中文文案）。
- 自建完整 UI 基元库（用 kit）。
- 路由（仍 reload 切换；除非后续用 `key={sid}` 强制 remount 优化）。
- 后端改动（已贴合 Gemini Live 官方）。
- 单元/e2e 测试（Phase 4 可加 vitest 骨架，但不阻塞）。

## 九、验证标准

- 每个 Phase 后：能正常连接、语音对话、文字输入、会话/agent 切换、任务面板（持久化/跳转/删除/未读）全部不回归。
- Phase 2 后：事件流只订阅一次（可在 `useServerMessages` 内 console.count 验证）。
- Phase 0 后：kit 下拉/Select 在 Chrome 可见可选。
- 无 `as any`（RTVI 相关）、无 `usePipecatEventStream` 多订阅、`BotSpeakerPicker` 删除或注明保留原因。
- `tsc --noEmit` + ESLint 0 error。
