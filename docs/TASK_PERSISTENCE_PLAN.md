# 后台任务持久化 + 统一面板 实现方案

> 目标：`delegate_task` 后台任务的记录/结果持久化、跨角色+跨会话统一展示、点击任务跳回对应会话聊天、前端删除任务。规范化 + 解耦。

## 现状回顾

- `tasks: dict` / `pending_results: dict` 纯内存，重启即丢（bot.py）。
- 任务只挂 `agent_id`，不挂 `session_id`。
- 前端 `useTasks` 只监听 `tasks_update` 推送，不主动拉取 → 重载后任务列表空。
- 无删除任务 UI。会话切换 = 整页 reload 到 `?agent=<id>&session=<sid>`（SmallWebRTC 不支持同实例重连）。

## 关键决策（已与用户确认）

- **送达**：任务完成时，若用户正停在该任务的 agent+session，bot 当场念出结果（`unread=False`）；否则静默（`unread=True`）。**不再保留 `pending_results` 暂存队列**。
- **未读标记**：TaskRecord 加 `unread` 字段。完成后未查看 → 标记；用户在面板点击该任务（手动查看）→ 取消标记。
- **点击任务 = 跳转**：点击任务行 → 标记已查看 + reload 到 `?agent=<task.agent_id>&session=<task.session_id>`（结果本就在该会话聊天历史里）。
- **存储**：单一共享文件 `data/tasks/tasks.json`（dict `task_id -> record`，原子 tmp->replace），匹配"统一展示"需求（任务天然跨 agent/session）。

## 数据模型

```python
@dataclass
class TaskRecord:
    task_id: str
    agent_id: str
    agent_name: str
    session_id: str          # 新增：绑定会话
    task: str
    status: str              # running | done | failed | interrupted
    result: str
    error: str               # failed/interrupted 时的原因
    started_at: str          # HH:MM:SS（沿用现状）
    completed_at: str
    unread: bool             # 完成后未查看则为 True
    # to_dict / from_dict
```

## 后端

### 新增 `server/task_store.py`（独立、解耦）

```python
class TaskStore:
    def __init__(self, data_dir: Path): ...       # data/tasks/，加载 + 启动清理
    def create(*, agent_id, agent_name, session_id, task) -> TaskRecord   # status=running
    def complete(task_id, result, spoken: bool) -> TaskRecord | None      # status=done, unread=not spoken
    def fail(task_id, error) -> TaskRecord | None                          # status=failed
    def mark_viewed(task_id) -> TaskRecord | None                          # unread=False
    def delete(task_id) -> bool
    def delete_by_session(session_id: str) -> int                          # 会话删除级联
    def get(task_id) -> TaskRecord | None
    def list_all() -> list[TaskRecord]                                     # 最新在前，统一面板用
```

- 持久化：`data/tasks/tasks.json`，原子 `tmp + replace`（照抄 SessionManager 写法）。
- **启动清理**：加载时 `status=running` → `interrupted`（item 3 中断善后），落盘。
- `complete/fail` 对找不到的 record 静默返回 None（删后孤儿协程完成时无害）。

### `server/bot.py` 改动

- 实例化 `task_store = TaskStore(_project_root / "data" / "tasks")`；**删除** `tasks`、`pending_results` 两个 dict。
- `push_tasks_update()` → 读 `task_store.list_all()`。
- 新增闭包 `on_task_complete(task_id, result)`：
  - 读 record 的 owner `agent_id`/`session_id`；`spoken = (state["agent_id"]==owner_agent and active_sm().active_session_id==owner_session)`。
  - `task_store.complete(task_id, result, spoken)`；`push_tasks_update()`；若 `spoken` → `main_worker.queue_frame(InputTextRawFrame("后台 worker 完成任务，结果：..."))`。
- 新增闭包 `on_task_failed(task_id, error)`：`task_store.fail(...)` + `push_tasks_update()`。
- **删除** `push_result` 闭包与 `_switch_to_agent` 里的 `pending_results` 注入块。
- `register_main_tools(...)` 调用改为传 `get_active_session_id, task_store, on_task_complete, on_task_failed, push_tasks_update`。
- `on_client_message`：
  - `get_tasks` → `{"tasks": [t.to_dict() ... task_store.list_all()]}`（现在前端会真正调用）。
  - `clear_task` → 重命名 **`delete_task`** → `task_store.delete(tid)` + `push_tasks_update()`。
  - 新增 **`view_task`** → `task_store.mark_viewed(tid)` + `push_tasks_update()`。
  - `delete_session` 处理后追加 `task_store.delete_by_session(sid)`。

### `server/agents/main_agent.py` 改动

- `register_main_tools` 签名：用 `task_store, get_active_agent_id, get_active_session_id, on_task_complete, on_task_failed, on_tasks_change` 替换原来的 `pending_results/push_result/tasks/push_tasks_update`（DI，不再传裸 dict）。
- `delegate_task`：捕获 `agent_id=_get_active()`、`session_id=_get_active_session()`；`rec = task_store.create(...)`；`on_tasks_change()`；`asyncio.create_task(_run_worker_background(rec.task_id, task, cfg, on_task_complete, on_task_failed, on_tasks_change))`；返回"已派发"。
- `_run_worker_background`：`result = await call_worker_llm(cfg, task)` → `on_task_complete(task_id, result)`；异常 → `on_task_failed(task_id, err)`。
- 删除内部 `tasks`/`pending` 引用。

> 说明：删除 running 任务时不真正取消 asyncio 协程（句柄未存），孤儿协程完成后 `complete()` 找不到 record 即无害丢弃。完整取消留作后续。

## 前端

### `frontend/src/useTasks.ts`

- `TaskInfo` 增 `session_id`；`status` 扩为 `'running'|'done'|'failed'|'interrupted'`；增 `unread: boolean`。
- 连接后调 `get_tasks` 拉取持久化任务（mirror `useSessions` 的 refresh）。
- `viewTask(id)` → `sendClientRequest('view_task', {task_id})`。
- `deleteTask(id)` → `sendClientRequest('delete_task', {task_id})`（删除后后端推 `tasks_update` 自动同步）。
- 继续监听 `tasks_update`。

### `frontend/src/TaskPanel.tsx`

- 展示所有任务（已是统一位置）；每项：状态图标（running 🔄 / done ✅ / failed ❌ / interrupted ⚠️）+ agent emoji+name（区分角色）+ task 描述 + 时间 + 未读小圆点（`unread`）。
- **点击任务行** → `viewTask(id)`（best-effort，不 await）+ `window.location.href = pathname?agent=<agent_id>&session=<session_id>`（跳回该会话聊天）。
- **删除按钮**（hover 出现 Trash2，`stopPropagation`，`confirm` 后 `deleteTask`）。
- 去掉旧的 inline 展开结果逻辑（结果在会话聊天历史里，点击即去看）。

### `frontend/src/index.css`

- 新增：未读圆点、interrupted/failed 状态样式、删除按钮（沿用现有 `task-item-*` class 风格）。

## RTVI 消息契约

| 方向 | 消息 | 说明 |
|---|---|---|
| client→server | `get_tasks` | 已有，前端现在真正调用拉全量 |
| client→server | `delete_task` | 由 `clear_task` 改名 |
| client→server | `view_task` | 新增，标记已查看 |
| server→client | `tasks_update` | 已有，结构含新字段 |

## 解耦要点

- `TaskStore`：纯数据+磁盘，零 RTVI/pipeline 依赖（与 `SessionManager`/`MemoryStore` 同构）。
- `main_agent.py`：通过 `task_store` + 回调注入，不持裸 dict、不碰 RTVI。
- `bot.py`：唯一编排点；`on_task_complete/on_task_failed` 持有"是否在当前会话→是否念"的 session 状态判断。
- 前端：`useTasks` 管 state+RPC，`TaskPanel` 纯展示+导航。

## 改动文件清单

后端：`server/task_store.py`(新)、`server/bot.py`、`server/agents/main_agent.py`
前端：`frontend/src/useTasks.ts`、`frontend/src/TaskPanel.tsx`、`frontend/src/index.css`

## 不做（本轮）

- worker 结果作为可检索 memory/file 产物（原 item 4）。
- running 任务的真正取消（孤儿协程无害丢弃）。
- inline 结果预览（结果在聊天历史，点击跳转即可看）。
