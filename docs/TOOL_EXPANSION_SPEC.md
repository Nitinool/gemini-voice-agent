# 工具扩展 Spec：移植 CountBot 工具到 gemini-voice-agent

> 目标：将 CountBot 的 6 个工具移植为 pipecat `@tool` 函数，增强语音 agent 的能力。
> 保持现有架构（`@tool` + `_register_direct_function` + `main_context.set_tools`）。

## 一、移植清单

| # | 工具 | 来源 | 替换/新增 | 说明 |
|---|---|---|---|---|
| 1 | `web_fetch` | CountBot `web.py` | 新增 | 抓网页 -> 提取文本 -> 截断（语音场景不能太长） |
| 2 | `list_dir` | CountBot `filesystem.py` | 新增 | 列 `data/files/` 目录内容 |
| 3 | `file_search` | CountBot `file_search.py` | 新增 | 递归通配符搜文件名 |
| 4 | `edit_file` | CountBot `filesystem.py` | 新增 | 文本替换编辑（比 write_file 精确） |
| 5 | `memory` | CountBot `memory_tool.py` | 替换 3 个 | 合并 memory_write/search/read 为 1 个（action 参数） |
| 6 | `exec` | CountBot `shell.py` | 新增 | 沙箱内执行 shell 命令 |

移植后工具总数：9 -> 12（去 3 个 memory + 加 6 个新 = 净增 3）。

## 二、各工具设计

### 2.1 `web_fetch` - 抓网页

**参数：**
- `url`（string，必填）- 目标 URL
- `max_chars`（int，默认 2000）- 文本截断长度（语音场景，太长 TTS 念不完）

**实现（简化版，不要 CountBot 的 3 种隐身模式）：**
1. URL 校验：`urlparse` 检查 scheme 是 http/https
2. `httpx.AsyncClient` GET，timeout=15s，follow_redirects=True（最多 5 次）
3. 内容类型判断：JSON -> `json.dumps`；HTML -> BeautifulSoup 提取文本（strip script/style/noscript，`get_text`）；其他 -> 原文
4. 截断到 `max_chars`，超出加 `...（已截断）` 标记
5. 返回文本字符串

**安全：**
- 只允许 http/https scheme（阻止 file:///ftp://）
- 超时 15s
- 不需要 SSRF 防护（单用户本地 demo）

**依赖：** `httpx`（已装）、`beautifulsoup4` + `lxml`（需装）

**返回示例：**
```
"今日新闻：1. XXX 2. YYY 3. ZZZ..."  （纯文本，TTS 可直接念）
```

### 2.2 `list_dir` - 列目录

**参数：**
- `path`（string，可选，默认 `.`）- 相对于 `data/files/` 的路径

**实现：**
1. 路径安全：`Path(path).name` 防穿越（同 write_file 模式）；支持子目录（`data/files/subdir/`）
2. `sorted(dir.iterdir())` 列出内容
3. 格式：`[DIR] folder/  |  [FILE] notes.txt (1234 bytes)  |  ...`
4. 空目录返回 `"目录为空"`

**安全：** 路径限制在 `data/files/` 下（resolve 后检查 `relative_to`）

### 2.3 `file_search` - 搜文件

**参数：**
- `pattern`（string，必填）- 通配符（如 `*.txt`、`report*`）
- `type`（enum：`file`/`dir`/`all`，默认 `all`）- 搜索类型

**实现：**
1. 路径限制在 `data/files/` 下
2. 递归遍历，`fnmatch.fnmatch(name.lower(), pattern.lower())` 匹配
3. 跳过符号链接（防循环）
4. 限制最多 20 个结果
5. 格式：`notes.txt (1234 bytes)  |  report.md (5678 bytes)  |  ...`
6. 无匹配返回 `"未找到匹配 {pattern} 的文件"`

**安全：** 限制在 `data/files/`，`PermissionError`/`OSError` 吞掉继续

### 2.4 `edit_file` - 编辑文件

**参数：**
- `filename`（string，必填）- 文件名（纯文件名，防穿越）
- `old_text`（string，必填）- 要替换的原文
- `new_text`（string，必填）- 替换为的新文本

**实现（CountBot 的文本替换模式，不做行号模式--语音场景用文本替换更自然）：**
1. 路径安全：`Path(filename).name`（同 write_file）
2. 读文件内容
3. 检查 `old_text` 是否存在：不存在 -> 错误
4. 检查出现次数：>1 -> 警告"匹配多处，请提供更多上下文"，不修改
5. `content.replace(old_text, new_text, 1)`（只替换第一处）
6. 写回文件
7. 返回 `{"ok": True, "filename": ..., "replaced": 1}`

**安全：** 纯文件名（无路径），同 write_file

### 2.5 `memory` - 统一记忆（替换 3 个）

**参数：**
- `action`（enum：`write`/`search`/`read`，必填）- 操作类型
- `content`（string，write 时必填）- 要记住的内容
- `keywords`（string，search 时必填）- 搜索关键词（空格分隔）
- `max_results`（int，默认 15）- 搜索最大结果数
- `recent_count`（int，默认 10）- read 时的最近条数

**实现：**
- `write` -> `_ms.append_entry(source="voice", content=content)` -> 返回行号
- `search` -> `_ms.search(keywords.split())` -> 返回结果列表
- `read` -> `_ms.read_recent(recent_count)` -> 返回最近记忆

**替换关系：**
- `memory_write(content)` -> `memory(action="write", content=content)`
- `memory_search(keywords)` -> `memory(action="search", keywords=keywords)`
- `memory_read()` -> `memory(action="read")`

**好处：** 减少 tool schema 数量（3 个 -> 1 个），Gemini 的 function calling 更聚焦。

### 2.6 `exec` - 执行 shell 命令

**参数：**
- `command`（string，必填）- 要执行的命令
- `timeout`（int，默认 10，最大 30）- 超时秒数

**实现（CountBot 的简化版，不要监控/进度报告）：**
1. 安全检查（`_guard_command`）：
   - 危险命令黑名单（正则）：`rm -rf`、`sudo`、`shutdown`、`format`、`mkfs`、`dd if=`、`fork bomb`、`:(){ :|:& };:`
   - 限制 `working_dir` 为 `data/files/`
2. `asyncio.create_subprocess_shell(command, stdout=PIPE, stderr=PIPE, cwd=data/files/)`
3. `asyncio.wait_for(proc.wait(), timeout=timeout)`
4. 超时 -> `proc.kill()` -> 返回 "命令超时"
5. 编码检测：utf-8 -> gbk -> errors='replace'
6. 输出截断：max 5000 chars（语音场景）
7. 返回 stdout + stderr（stderr 前加 `[stderr]` 标记）

**安全：**
- 危险命令黑名单（CountBot 的 `DANGEROUS_PATTERNS` 子集）
- 超时强制 kill
- 工作目录限制在 `data/files/`
- 输出截断

**返回示例：**
```
"Python 3.11.15\n>>> print('hello')\nhello"
```

## 三、依赖安装

```
pip install beautifulsoup4 lxml
```
（`httpx` 已装；`subprocess`/`fnmatch`/`asyncio` 是 stdlib）

## 四、文件改动

| 文件 | 改动 |
|---|---|
| `server/agents/main_agent.py` | 加 6 个 `@tool` 函数；移除 3 个旧 memory 工具；更新 `all_tools` 列表 |
| `data/agents_config.json` | 两个 agent 的 `tools` 列表更新；`system_prompt` 加新工具说明 |
| `pyproject.toml` | 加 `beautifulsoup4`、`lxml` 依赖 |

## 五、工具列表变化

### 变更前（9 个）
```
get_weather, look_at_camera, memory_write, memory_search, memory_read,
write_file, read_file, delegate_task, switch_agent
```

### 变更后（12 个）
```
get_weather, look_at_camera, write_file, read_file, edit_file, list_dir,
file_search, exec, web_fetch, memory, delegate_task, switch_agent
```

### 移除
- `memory_write` -> 合入 `memory(action="write")`
- `memory_search` -> 合入 `memory(action="search")`
- `memory_read` -> 合入 `memory(action="read")`

## 六、system_prompt 更新

两个 agent 的 system_prompt 加：
- "可以抓取网页内容（web_fetch）、列出和搜索文件（list_dir/file_search）、编辑文件（edit_file）、执行命令（exec）"
- "记忆操作用 memory 工具（action 参数选 write/search/read）"
- "exec 工具用于执行命令，注意输出会被语音念出来，避免执行产生大量输出的命令"

## 七、实现顺序

1. **装依赖**（beautifulsoup4 + lxml）
2. **memory 统一**（最简单，替换 3 个旧工具）
3. **list_dir + file_search**（最简单的新工具）
4. **edit_file**（文件操作扩展）
5. **web_fetch**（需 bs4，中等复杂度）
6. **exec**（安全考量最多，最后做）
7. **更新 agents_config.json**（tools + system_prompt）
8. **验证**（import check + 人工测试）

## 八、不做（本轮）

- CountBot 的 stealth 抓取模式（Playwright/Camoufox）-- 语音场景不需要反爬
- CountBot 的 exec 监控/进度报告 -- 语音场景不需要
- CountBot 的 Tool(ABC) / ToolRegistry 架构 -- 保持 pipecat @tool
- CountBot 的 audit logger / conversation history -- 不需要
- MCP 动态工具 -- 未来扩展
- wiki 知识库 -- 用户明确排除
