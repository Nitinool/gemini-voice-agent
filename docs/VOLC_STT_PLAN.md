# 豆包 STT（流式 ASR）接入实施文档

> 目标：把 `DeepgramSTTService` 换成自研 `VolcengineSTTService`，实现 vendor 收敛（STT+TTS 都用火山）。
> 约束：**只做 STT 适配层**，不动 pipeline 结构、不动 turn detection、不动其他环节。
> 流程：本文档 → 自审 → 先写独立测试脚本验证协议 → 再集成进 bot。

---

## 1. 接口与鉴权

| 项 | 值 |
|---|---|
| 端点 | `wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async`（双向流式优化版，推荐） |
| 鉴权 headers | `X-Api-Key`、`X-Api-Resource-Id`、`X-Api-Request-Id`(uuid)、`X-Api-Sequence: -1` |
| Resource ID | `volc.seedasr.sauc.duration`（2.0 小时版）—— **复用现有 `VOLC_API_KEY`，但 ASR 资源已单独开通** |
| 音频要求 | PCM 16kHz / 16-bit / mono，200ms 一包（200ms×16000×2B = 6400 字节/包） |
| 协议 | 二进制 WebSocket（4 字节头 + payload，大端） |

---

## 2. 二进制协议规格

### 2.1 4 字节 Header（大端）

| 字节 | 高 4 bit | 低 4 bit |
|---|---|---|
| 0 | protocol version = `0b0001` | header size（4 字节单位）= `0b0001` |
| 1 | message type | message type specific flags |
| 2 | serialization method | compression method |
| 3 | reserved = `0x00` | |

**message type**：
- `0b0001` Full client request（client→server，发配置）
- `0b0010` Audio only request（client→server，发音频）
- `0b1001` Full server response（server→client，识别结果）
- `0b1111` Error（server→client）

**flags**（message type specific）：
- `0b0000` header 后无 sequence number
- `0b0001` header 后有正 sequence number
- `0b0010` 最后一包（负包），无 sequence
- `0b0011` 最后一包（负包），带 sequence

**serialization**：`0b0000` raw / `0b0001` JSON
**compression**：`0b0000` none / `0b0001` gzip

### 2.2 三种帧格式

**Full client request**（client→server，建连后发一次）：
```
[header 4B] [payload_size 4B uint32 BE] [payload = JSON 配置]
```
- header: type=`0b0001`, flags=`0b0000`, serialization=`0b0001`(JSON), compression=`0b0000`(none，先不压缩，简化)
- payload JSON: `{user, audio:{language,format,rate,bits,channel}, request:{model_name,enable_itn,enable_punc,end_window_size,...}}`

**Audio only request**（client→server，每 200ms 一次）：
```
[header 4B] [sequence 4B int32 BE] [payload_size 4B uint32 BE] [payload = raw PCM]
```
- header: type=`0b0010`, flags=`0b0001`(正 sequence) 普通包 / `0b0011`(负 sequence) 最后一包
- serialization=`0b0000`(raw), compression=`0b0000`(none)
- sequence: 自增正整数；最后一包用负数（`-1` 或递减负值，按规范是"负 sequence"）

**Full server response**（server→client）：
```
[header 4B] [sequence 4B uint32 BE] [payload_size 4B uint32 BE] [payload = gzip JSON]
```
- header: type=`0b1001`, serialization=`0b0001`(JSON), compression 与请求一致（none 时直接 JSON）

**Error**（server→client）：
```
[header 4B] [error_code 4B uint32 BE] [error_msg_size 4B uint32 BE] [error_msg UTF-8]
```
- header: type=`0b1111`

### 2.3 响应 payload JSON 结构

```json
{
  "audio_info": {"duration": 10000},
  "result": {
    "text": "这是字节跳动，今日头条母公司。",
    "utterances": [
      {"definite": true, "text": "这是字节跳动，", "start_time": 0, "end_time": 1705, "words": [...]},
      {"definite": true, "text": "今日头条母公司。", "start_time": 2110, "end_time": 3696}
    ]
  }
}
```
- `result.text` = 累积全文
- `result.utterances[].definite` = 该分句是否判停（final）
- `bigmodel_async` 只在结果变化时返回（省流量）

### 2.4 错误码（关键）
- `20000000` 成功
- `45000001` 请求参数无效 / `45000002` 空音频 / `45000081` 等包超时 / `45000151` 音频格式不正确
- `550xxxxx` 服务内部错误 / `55000031` 服务器繁忙

---

## 3. 架构定位

```
pipeline（不动）:
  transport.input → [VolcengineSTTService] → user_aggregator → llm → tts → transport.output → assistant_aggregator
                    ↑ 替换 DeepgramSTTService，接口同形
```

`VolcengineSTTService(WebsocketSTTService)`：
- 继承 `WebsocketSTTService`（= `STTService` + `WebsocketService`）——基类管 WS 生命周期、keepalive、重连、`process_audio_frame`/`process_frame`/`_handle_transcription` 模板
- 只实现 4 个抽象方法 + 1 个二进制打包器 + 1 个解包器

### 要实现的方法

| 方法 | 职责 |
|---|---|
| `__init__` | 配置 api_key/resource_id/language/end_window_size；调 super 初始化 |
| `_connect_websocket()` | 建 WS 连接（带鉴权 headers），建连后发 full client request（二进制帧 + JSON 配置） |
| `_disconnect_websocket()` | 发最后一包（负 sequence，可空音频），关闭 WS |
| `_receive_messages()` | 循环 `recv()` 二进制帧 → 解包 → 解析 JSON → 调 `_handle_transcription(text, is_final)` |
| `run_stt(audio)` | 把 PCM 包成 audio-only 二进制帧 → `self._websocket.send()`；sequence 自增 |
| `_pack_frame(...)` | 二进制打包工具（header + payload） |
| `_unpack_response(data)` | 二进制解包工具（解析 header / sequence / payload / error） |

### 基类已提供（不要重写）
- `process_frame` / `process_audio_frame`（收 pipecat 音频帧 → 调 `run_stt`）
- `_handle_transcription(text, is_final)`（emit `TranscriptionFrame` / `InterimTranscriptionFrame`）
- `start`/`stop`/`cancel` 框架（调 `_connect`/`_disconnect`）
- keepalive（静音保活，防断连）、重连

---

## 4. 关键实现细节

### 4.1 二进制打包（Python struct）

```python
import struct, json

def _pack_full_client_request(self, config: dict) -> bytes:
    payload = json.dumps(config, ensure_ascii=False).encode("utf-8")
    header = bytes([
        0x11,                      # version=1, header_size=1(×4=4B)
        0x10,                      # type=0b0001(full client req), flags=0b0000
        0x10,                      # serialization=0b0001(JSON), compression=0b0000(none)
        0x00,                      # reserved
    ])
    return header + struct.pack(">I", len(payload)) + payload

def _pack_audio_frame(self, pcm: bytes, seq: int, is_last: bool) -> bytes:
    header = bytes([
        0x11,
        0x23 if is_last else 0x21,  # type=0b0010(audio), flags=0b0011(last)/0b0001(normal)
        0x00,                       # serialization=0b0000(raw), compression=0b0000
        0x00,
    ])
    seq_bytes = struct.pack(">i", -seq if is_last else seq)  # 负包用负数
    return header + seq_bytes + struct.pack(">I", len(pcm)) + pcm
```

> **自审注意点 A**：flags 的 bit 排列。文档示例"flags=0b0010(最后一包)"和"0b0011(最后一包带 sequence)"——我选 `0b0011`（带负 sequence），更稳。需在测试脚本里验证服务端接受。

### 4.2 二进制解包

```python
async def _receive_messages(self):
    while True:
        data = await self._websocket.recv()
        if len(data) < 4:
            continue
        msg_type = (data[1] >> 4) & 0x0F
        flags = data[1] & 0x0F
        if msg_type == 0b1111:  # error
            code = struct.unpack(">I", data[4:8])[0]
            msg_size = struct.unpack(">I", data[8:12])[0]
            err_msg = data[12:12+msg_size].decode("utf-8", errors="replace")
            logger.error(f"VolcengineSTT error code={code} msg={err_msg}")
            continue
        if msg_type != 0b1001:  # 只处理 full server response
            continue
        # sequence(4B) + payload_size(4B) + payload
        seq = struct.unpack(">I", data[4:8])[0]
        payload_size = struct.unpack(">I", data[8:12])[0]
        payload = data[12:12+payload_size]
        obj = json.loads(payload.decode("utf-8"))
        self._dispatch_transcript(obj)
```

> **自审注意点 B**：`_receive_messages` 由基类的 receive task 循环调用？还是基类调一次我自己循环？需确认 `WebsocketService` 的 receive task 机制——读基类源码确认是"基类循环调 `_receive_messages`，每次处理一批"还是"我自己 while True"。影响是否要写 `while True`。**实施时先读基类 `_receive_task` 实现，对齐循环方式。**

### 4.3 transcript → pipecat frame 映射

```python
def _dispatch_transcript(self, obj: dict):
    result = obj.get("result")
    if not result:
        return
    utterances = result.get("utterances", [])
    for u in utterances:
        text = u.get("text", "")
        is_final = u.get("definite", False)
        if not text:
            continue
        # 去重：只 emit 比已发 final 更新的
        if is_final:
            if u.get("end_time") > self._last_final_end:
                self._last_final_end = u["end_time"]
                asyncio.create_task(self._handle_transcription(text, is_final=True))
        else:
            asyncio.create_task(self._handle_transcription(text, is_final=False))
```

> **自审注意点 C**：`_handle_transcription` 是 async，但 `_dispatch_transcript` 在 receive 循环里同步跑。用 `create_task` fire-and-forget 风险：乱序/背压。更稳的是 `await`。但 `await` 会阻塞 receive 循环。**Deepgram 怎么做的？读 DeepgramSTTService `_handle_transcription` 看它是 sync 还是 async，对齐。** 初步：`_handle_transcription` 在基类里可能就是 async，Deepgram 直接 await。我应直接 await，让基类的 receive 循环自己调度。

### 4.4 音频采样率

Volcengine 要 16kHz。pipecat `AudioRawFrame` 的采样率由 transport 决定（SmallWebRTC 通常 48kHz 或 16kHz）。
- `run_stt(audio)` 收到的是 `frame.audio` 原始字节，采样率 = `frame.sample_rate`
- **若 `frame.sample_rate != 16000`，需重采样到 16kHz 再打包**
- 方案：用 pipecat 的 `AudioResampler`（`pipecat.audio`），或在 service 里存一个 resampler 实例

> **自审注意点 D**：先确认 transport 实际给 STT 的采样率。DeepgramSTTService 有 `sample_rate` 属性，基类 `process_audio_frame` 可能已按 `self.sample_rate` 重采样。**实施时读 `STTService.process_audio_frame` 确认是否已重采样——若已重采样，我设 `sample_rate=16000` 即可，不用自己重采样。** 这是最可能的情况（基类设计就是为了这个）。

### 4.5 turn detection（不动）

现有 `LLMUserAggregatorParams(vad_analyzer=SileroVAD...)` + smart_turn。它依赖 STT emit 的 `TranscriptionFrame`(final) / `InterimTranscriptionFrame`(interim)。
- Volcengine `definite:true` → `_handle_transcription(text, is_final=True)` → 基类 emit `TranscriptionFrame` ✅
- `definite:false` → `InterimTranscriptionFrame` ✅
- `end_window_size`（默认 800ms）控制判停快慢，可调小到 400~500ms 让对话更跟手

**turn detection 不用改，自动适配。**

---

## 5. 两阶段实施

### 阶段 1：独立测试脚本 `scripts/test_volc_stt.py`（先做）
- 直连 WS，带鉴权 headers
- 发 full client request（config: zh-CN, pcm 16k mono, enable_punc, end_window_size=800）
- 读一个本地 wav（16kHz mono），按 200ms 切块，逐块发 audio-only 帧
- 最后发负包
- recv 循环解包，打印每个 `definite:true/false` 的 text
- **目的**：验证 ① 资源通不通 ② 二进制打包/解包对不对 ③ 负包信令对不对
- **通过标准**：能看到中文转录文本，`definite:true` 在静音后出现

### 阶段 2：集成进 bot（阶段 1 跑通后）
- 新建 `server/volcengine_stt.py`，实现 `VolcengineSTTService(WebsocketSTTService)`
- `bot.py` 改 3 行：import、STT 实例、language 配置
- `LLMUserAggregatorParams` 不动
- 跑 bot，看 LatencyObserver 的 STT TTFB，对比 Deepgram

---

## 6. 风险与边界

| 风险 | 应对 |
|---|---|
| 二进制 header bit 排错 | 阶段 1 测试脚本先验证，对照文档示例字节逐位核对 |
| 负包 sequence 用负数服务端拒 | 文档示例用 `0b0010`(无 sequence) 或 `0b0011`(负 sequence)，两种都试 |
| 采样率不匹配（48k vs 16k） | 阶段 2 前确认基类是否重采样；不重采样则自己加 resampler |
| `bigmodel_async` 只在变化时返回 | 没结果时 receive 阻塞，正常；keepalive 防断连（基类已提供） |
| 资源未授权（code=45000030） | 阶段 1 脚本会直接暴露，先去控制台开通 |
| `_receive_messages` 循环方式 | 实施前读 `WebsocketService` 基类 receive task 源码对齐 |

---

## 7. 自审（已用源码落实）

写完初稿后复查，发现 4 个待确认点。已读 pipecat 源码全部落实：

1. **[B] `_receive_messages` 循环语义** ✅ 已确认：基类 `_receive_task_handler`（websocket_service.py:203）外层循环调 `_receive_messages`，负责重连。子类应**内部 `async for msg in self._websocket:` 循环**，连接关闭时返回，外层处理重连。**不写 `while True` + `recv()`**——`async for` 才能正确响应连接关闭。
2. **[C] `_handle_transcription` 调用方式** ✅ 已确认：Deepgram（deepgram/stt.py:709-718）直接 `await self.push_frame(TranscriptionFrame(...))` 再 `await self._handle_transcription(...)`，**不用 `create_task`**。`_handle_transcription` 基类是抽象钩子（带 tracing）。我照搬：直接 await，receive 循环自然调度。
3. **[D] 音频重采样** ✅ 已确认：基类 `process_audio_frame`（stt_service.py:359-394）**不重采样**，直接 `run_stt(frame.audio)`。`start()` 只记录 `self._sample_rate`。`run_stt(bytes)` 拿不到采样率。→ **必须实测 SmallWebRTC 的 `audio_in_sample_rate`**：若非 16k，重写 `process_audio_frame` 加 `AudioResampler`。Deepgram 之前能跑是因为 nova-3 接受多采样率，Volcengine 严格 16k 不能省。
4. **[A] flags bit 排列** ⏳ 待实测：负包用 `0b0011`（带负 sequence）还是 `0b0010`（无 sequence）。阶段 1 脚本两种都试，以服务端接受为准。

**结论**：3 点已落实、1 点待实测。整体方案（继承 `WebsocketSTTService` + 二进制打包 + 阶段1脚本验证 + 阶段2集成）成立，可进入实施。4.2/4.3 的代码草图已按 [B][C] 结论修正（`async for` + 直接 `await push_frame`）。

---

## 8. 实施清单

- [ ] 阶段1：写 `scripts/test_volc_stt.py`，跑通协议
- [ ] 确认自审 4 点（读基类源码）
- [ ] 阶段2：写 `server/volcengine_stt.py`
- [ ] `bot.py` 改 3 行接入
- [ ] 跑 bot，对比 STT TTFB
