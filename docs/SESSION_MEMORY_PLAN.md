# Session 增强 + Memory 系统实施文档

> 目标：增强 voice-agent-demo 的 session 管理（加 agent 配置字段）+ 移植 CountBot 的 MemoryStore + memory 工具。
> 前提：不换 SQLite，保持 JSON 存储。不换前端框架，保持 React。
> 流程：本文档 -> review -> 实施 -> 验证。

---

## 1. 现状

### 后端 SessionManager（`server/session_manager.py`）

```python
@dataclass
class SessionMeta:
    session_id: str
    title: str
    created_at: str
    updated_at: str
```

- JSON 文件存储（`data/sessions/index.json` + `<sid>.json`）
- CRUD：new / switch / delete / rename
- 切换会话靠 reload 整页
- 无记忆、无摘要、无 agent 配置

### 前端

- `useSessions.ts`：RTVI 消息驱动 session 列表
- `SessionList.tsx`：侧边栏会话列表（新建/切换/删除/重命名）
- `SessionActivator.tsx`：reload 后从 URL 读 `?session=sid` 发 switch_session
- `HistoryReplayInjector.tsx`：收 history_replay 注入历史消息
- 切换 = `window.location.href` reload

### 无 Memory 系统

- 没有 MemoryStore
- 没有 memory_write / memory_search / memory_read 工具
- LLM 无长期记忆

---

## 2. 后端改动

### 2.1 SessionMeta 扩展

```python
# session_manager.py

@dataclass
class SessionMeta:
    session_id: str
    title: str
    created_at: str
    updated_at: str
    # 新增：agent 配置（每个 session 绑定一个 agent 角色）
    agent_name: str = "豆包"
    agent_emoji: str = "🤖"
    system_prompt: str = ""
    tts_voice: str = "zh_female_vv_uranus_bigtts"
```

`system_prompt` 和 `tts_voice` 存在 session 里，切会话时后端读这些字段构建 pipeline。
默认值 = 当前 bot.py 的 `_SYSTEM_PROMPT` / `_TTS_VOICE_VOLC`。

持久化：写入 `<sid>.json` 的 meta 部分（现有结构扩展，向后兼容--旧文件缺字段时用默认值）。

### 2.2 MemoryStore（新建 `server/memory_store.py`）

从 CountBot 的 `backend/modules/agent/memory.py` 移植，简化：

```python
class MemoryStore:
    """记忆存储 - 单文件行式管理
    
    格式：每行一条：日期|来源|内容
    示例：2026-07-08|voice|用户喜欢吃辣；用户在 Shanghai
    """

    def __init__(self, memory_dir: Path):
        self.memory_dir = memory_dir
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.memory_file = memory_dir / "MEMORY.md"

    def append_entry(self, source: str, content: str) -> int:
        """追加一条记忆。返回行号。"""
        # 清理换行，压缩空格
        content = " ".join(content.split())
        entry = f"{date_str}|{source}|{content}"
        lines = self._read_lines()
        lines.append(entry)
        self._write_lines(lines)
        return len(lines)

    def search(self, keywords: str, max_results: int = 15) -> list[str]:
        """关键词搜索（空格分隔，AND 匹配）。返回匹配行列表。"""
        words = [w.lower() for w in keywords.split() if w]
        if not words:
            return []
        results = []
        for line in self._read_lines():
            line_lower = line.lower()
            if all(w in line_lower for w in words):
                results.append(line)
                if len(results) >= max_results:
                    break
        return results

    def read_all(self) -> str:
        """读取全部记忆。"""
        if not self.memory_file.exists():
            return ""
        return self.memory_file.read_text(encoding="utf-8")

    def read_recent(self, count: int = 20) -> list[str]:
        """读取最近 N 条。"""
        lines = self._read_lines()
        return lines[-count:] if lines else []
```

存储位置：`data/memory/MEMORY.md`（每个 session 共享一个记忆文件，或按 session 分文件--见下方讨论）。

### 2.3 Memory 工具（新建 `server/tools/builtin/memory.py`）

```python
# memory_write
register(ToolDef(
    name="memory_write",
    description="记住用户告诉你的重要信息（偏好、决策、习惯等）。不要记录一次性查询结果。",
    properties={
        "content": {"type": "string", "description": "要记住的内容，多个事项用分号分隔"},
    },
    required=["content"],
    handler=_memory_write,
    read_only=False,
    placeholder={"zh": "正在记录中…", "en": "Saving to memory..."},
))

# memory_search
register(ToolDef(
    name="memory_search",
    description="搜索之前的记忆。关键词用空格分隔。",
    properties={
        "keywords": {"type": "string", "description": "搜索关键词"},
    },
    required=["keywords"],
    handler=_memory_search,
    read_only=True,
    placeholder={"zh": "正在搜索记忆…", "en": "Searching memory..."},
))

# memory_read
register(ToolDef(
    name="memory_read",
    description="读取全部记忆。",
    properties={},
    required=[],
    handler=_memory_read,
    read_only=True,
))
```

Handler 实现：

```python
async def _memory_write(params: FunctionCallParams) -> None:
    content = params.arguments.get("content", "")
    if not content.strip():
        await params.result_callback({"error": "content 不能为空"})
        return
    line_no = _memory_store.append_entry(source="voice", content=content)
    await params.result_callback({"ok": True, "line": line_no})

async def _memory_search(params: FunctionCallParams) -> None:
    keywords = params.arguments.get("keywords", "")
    results = _memory_store.search(keywords)
    await params.result_callback({"results": results, "count": len(results)})

async def _memory_read(params: FunctionCallParams) -> None:
    content = _memory_store.read_all()
    await params.result_callback({"content": content})
```

MemoryStore 实例化：在 `bot.py` 的 `run_bot` 开头创建，传给 memory 工具。

### 2.4 System prompt 注入 memory

`_build_system_prompt` 改为动态：读 MemoryStore 的最近 N 条，注入 system prompt。

```python
def _build_system_prompt(skill_contents: str, memory_store: MemoryStore) -> str:
    base = _SYSTEM_PROMPT  # 当前静态 prompt
    # 注入 memory 摘要
    recent = memory_store.read_recent(count=20)
    if recent:
        memory_text = "\n".join(f"- {line}" for line in recent)
        base += f"\n\n## 记忆\n以下是用户的重要信息，请参考：\n{memory_text}"
    return base + skill_contents
```

每次 `on_client_connected` 时重建 system prompt（memory 可能更新了）。

### 2.5 bot.py 集成

```python
# run_bot 开头
memory_store = MemoryStore(Path(...) / "data" / "memory")

# register_all() 会注册 memory 工具（tools/builtin/__init__.py 已 import）
# 但 memory 工具需要 _memory_store 实例 -- 用模块级变量或 app_resources

# 方案：模块级变量（简单，单进程单用户）
# tools/builtin/memory.py:
_memory_store: MemoryStore | None = None

def init_memory_store(store: MemoryStore):
    global _memory_store
    _memory_store = store

# bot.py run_bot:
from tools.builtin.memory import init_memory_store
init_memory_store(memory_store)

# on_client_connected:
system_prompt = _build_system_prompt(skill_contents, memory_store)
# 更新 context 的 system message
context.set_messages([
    {"role": "system", "content": system_prompt},
    *sm.get_messages(),
])
```

---

## 3. 前端改动

### 3.1 新增 memory 查看面板

在 SettingsDrawer 或新建一个 MemoryPanel，展示 MEMORY.md 内容：

```tsx
// MemoryPanel.tsx
function MemoryPanel() {
  const [content, setContent] = useState("");
  
  // 通过 RTVI 消息读 memory
  useEffect(() => {
    client?.sendClientRequest("read_memory", {}, 5000).then((resp) => {
      setContent(resp?.content || "");
    });
  }, []);
  
  return <pre>{content || "暂无记忆"}</pre>;
}
```

后端加 `read_memory` RTVI handler（不走工具，走 on_client_message）。

### 3.2 Session 列表显示 agent 信息

`SessionList.tsx` 每个 session item 显示 `agent_emoji + agent_name`（而不是统一的 🤖）：

```tsx
<span className="session-item-emoji">{s.agent_emoji}</span>
<span className="session-item-title">{s.title || "新会话"}</span>
```

### 3.3 新建会话时选 agent

新建会话弹一个选择面板（或默认 agent，先不做选择 UI）。

---

## 4. 数据流

### 写入记忆

```
用户："记住我喜欢吃辣"
  -> LLM 调 memory_write(content="用户喜欢吃辣")
  -> MemoryStore.append_entry("voice", "用户喜欢吃辣")
  -> data/memory/MEMORY.md 追加一行
  -> LLM 回复："好的，我记住了"
```

### 读取记忆（自动）

```
下次连接：
  on_client_connected
    -> _build_system_prompt(memory_store)
    -> 读 MEMORY.md 最近 20 条
    -> 注入 system prompt："## 记忆\n- 2026-07-08|voice|用户喜欢吃辣"
    -> LLM 知道用户喜欢吃辣
```

### 搜索记忆（工具）

```
用户："我之前告诉过你什么？"
  -> LLM 调 memory_search(keywords="之前 告诉")
  -> MemoryStore.search("之前 告诉")
  -> 返回匹配行
  -> LLM 回复："你之前告诉过我你喜欢吃辣"
```

---

## 5. Memory 存储粒度

### 选项 A：全局共享（推荐先做）

```
data/memory/MEMORY.md   所有 session 共享
```

- 简单，一个文件
- 所有 agent 共享记忆（合理--用户的偏好跨 agent 一致）
- 不同 session 的记忆用 `source` 字段区分

### 选项 B：按 session 分文件

```
data/memory/<session_id>/MEMORY.md   每个 session 独立
```

- 隔离好，但记忆不跨 session
- 文件多，管理复杂

**先做 A**。以后需要隔离再改 B。

---

## 6. 不做向后兼容

清空所有历史 session 数据，全部按新格式来。不需要 `from_dict` 默认值处理。

**操作**：实施前删除 `data/sessions/` 目录（index.json + 所有 `<sid>.json`），首次启动自动重建空会话。

---

## 7. 改动清单

### 后端

| 文件 | 改动 | 说明 |
|---|---|---|
| `server/memory_store.py` | 新建 | MemoryStore 类（从 CountBot 移植简化） |
| `server/tools/builtin/memory.py` | 新建 | memory_write / memory_search / memory_read 三个工具 |
| `server/tools/builtin/__init__.py` | 改 | 加 `from tools.builtin import memory` |
| `server/session_manager.py` | 改 | SessionMeta 加 4 字段 + from_dict 兼容 |
| `server/bot.py` | 改 | 初始化 MemoryStore + 动态 system prompt + read_memory RTVI handler |

### 前端

| 文件 | 改动 | 说明 |
|---|---|---|
| `frontend/src/useSessions.ts` | 改 | SessionInfo 加 agent_name / agent_emoji 字段 |
| `frontend/src/SessionList.tsx` | 改 | 显示 agent_emoji + agent_name |
| `frontend/src/MemoryPanel.tsx` | 新建 | memory 查看面板 |
| `frontend/src/SettingsDrawer.tsx` | 改 | 加 Memory 面板入口 |

---

## 8. 实施顺序

1. **MemoryStore**（`server/memory_store.py`）-- 独立模块，无依赖
2. **memory 工具**（`server/tools/builtin/memory.py`）-- 依赖 MemoryStore
3. **bot.py 集成**-- 初始化 MemoryStore + 动态 system prompt + read_memory handler
4. **SessionMeta 扩展**（`server/session_manager.py`）-- 加字段 + 兼容
5. **前端 SessionInfo**（`useSessions.ts` + `SessionList.tsx`）-- 显示 agent 信息
6. **前端 MemoryPanel**（`MemoryPanel.tsx`）-- memory 查看
7. **验证**：说话让 LLM 写记忆 -> 重连看 system prompt 有没有记忆 -> 搜索记忆

---

## 9. 验证场景

| 场景 | 预期 |
|---|---|
| "记住我名字是小郑" | LLM 调 memory_write -> MEMORY.md 追加行 |
| 重连后 "我叫什么" | system prompt 注入记忆 -> LLM 回答"小郑" |
| "我之前告诉过你什么" | LLM 调 memory_search -> 返回匹配记忆 |
| 前端 Memory 面板 | 显示 MEMORY.md 全文 |
| 新建 session | 默认 agent_name="豆包" agent_emoji="🤖" |
