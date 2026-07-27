"""独立测试火山豆包流式 ASR（seedasr 2.0）—— 阶段 1 协议验证.

绕开 pipecat，直连 WebSocket，手打包二进制帧，验证：
  ① 鉴权 + 资源授权通不通
  ② 二进制 header/帧格式对不对
  ③ 负包（最后一包）信令对不对
  ④ 能不能收到转录文本

用法：
    uv run python scripts\\test_volc_stt.py
    uv run python scripts\\test_volc_stt.py path\\to\\some.wav

默认读 scripts/volc_test.wav（24kHz），脚本内重采样到 16kHz mono 再发。
"""

from __future__ import annotations

import asyncio
import json
import os
import struct
import sys
import wave
from pathlib import Path

import numpy as np
import websockets
from dotenv import load_dotenv
from loguru import logger

load_dotenv(override=True)

API_KEY = os.environ.get("VOLC_API_KEY", "")
ENDPOINT = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async"
RESOURCE_ID = os.environ.get("VOLC_TEST_ASR_RESOURCE", "volc.seedasr.sauc.duration")
SAMPLE_RATE = 16000
CHUNK_MS = 200  # 每包 200ms（双向流式最优）
CHUNK_BYTES = SAMPLE_RATE * 2 * CHUNK_MS // 1000  # 16kHz×16bit×mono = 6400B/200ms

WAV_DEFAULT = Path(__file__).resolve().parent / "volc_test.wav"


# ===== 二进制帧打包（大端）=====
# 4 字节 header: [ver|hdrsize] [type|flags] [serial|compress] [reserved]
# full client request:  type=0b0001 flags=0b0000 serial=0b0001(JSON) compress=0b0000
# audio only normal:    type=0b0010 flags=0b0000 serial=0b0000(raw)  compress=0b0000
# audio only last:      type=0b0010 flags=0b0010(last,no seq) serial=0b0000 compress=0b0000

def pack_full_client_request(config: dict) -> bytes:
    payload = json.dumps(config, ensure_ascii=False).encode("utf-8")
    header = bytes([0x11, 0x10, 0x10, 0x00])
    return header + struct.pack(">I", len(payload)) + payload


def pack_audio(pcm: bytes, is_last: bool = False) -> bytes:
    header = bytes([0x11, 0x22 if is_last else 0x20, 0x00, 0x00])
    return header + struct.pack(">I", len(pcm)) + pcm


# ===== 二进制响应解包 =====

def parse_response(data: bytes) -> dict | None:
    """解包 server 帧。返回 {type, seq?, payload_obj?, error_code?, error_msg?} 或 None。"""
    if len(data) < 4:
        logger.warning(f"short frame: {len(data)} bytes")
        return None
    msg_type = (data[1] >> 4) & 0x0F
    flags = data[1] & 0x0F
    serialization = (data[2] >> 4) & 0x0F
    compression = data[2] & 0x0F

    if msg_type == 0b1111:  # error
        # header(4) + error_code(4) + error_msg_size(4) + error_msg
        if len(data) < 12:
            return {"type": "error", "raw": data.hex()}
        code = struct.unpack(">I", data[4:8])[0]
        msg_size = struct.unpack(">I", data[8:12])[0]
        err_msg = data[12:12 + msg_size].decode("utf-8", errors="replace")
        return {"type": "error", "code": code, "msg": err_msg}

    if msg_type != 0b1001:  # 只处理 full server response
        return {"type": f"other(0b{msg_type:04b})", "flags": flags}

    # full server response: header(4) + sequence(4) + payload_size(4) + payload
    if len(data) < 12:
        return {"type": "response", "raw": data.hex()}
    seq = struct.unpack(">I", data[4:8])[0]
    payload_size = struct.unpack(">I", data[8:12])[0]
    payload_bytes = data[12:12 + payload_size]
    if serialization == 0b0001:  # JSON
        try:
            payload = json.loads(payload_bytes.decode("utf-8"))
        except json.JSONDecodeError as e:
            return {"type": "response", "seq": seq, "payload_raw": payload_bytes[:200].decode("utf-8", errors="replace"), "err": str(e)}
    else:
        payload = payload_bytes
    return {
        "type": "response",
        "seq": seq,
        "flags": flags,
        "serialization": serialization,
        "compression": compression,
        "payload": payload,
    }


# ===== 音频准备 =====

def load_pcm_16k_mono(wav_path: Path) -> bytes:
    """读 wav，重采样到 16kHz mono 16-bit PCM bytes。"""
    with wave.open(str(wav_path), "rb") as w:
        src_rate = w.getframerate()
        n_channels = w.getnchannels()
        sampwidth = w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if sampwidth != 2:
        raise RuntimeError(f"need 16-bit wav, got sampwidth={sampwidth}")

    data = np.frombuffer(frames, dtype=np.int16)
    # 多声道 → mono（取平均）
    if n_channels > 1:
        data = data.reshape(-1, n_channels).mean(axis=1).astype(np.int16)
    # 重采样到 16kHz
    if src_rate != SAMPLE_RATE:
        n_out = int(len(data) * SAMPLE_RATE / src_rate)
        idx = np.linspace(0, len(data) - 1, n_out)
        data = np.interp(idx, np.arange(len(data)), data).astype(np.int16)
        logger.info(f"resampled {src_rate}Hz -> {SAMPLE_RATE}Hz ({len(data)} samples)")
    return data.tobytes()


# ===== 主流程 =====

async def main() -> None:
    if not API_KEY:
        print("ERROR: VOLC_API_KEY not set in .env")
        sys.exit(1)

    wav_path = Path(sys.argv[1]) if len(sys.argv) > 1 else WAV_DEFAULT
    if not wav_path.exists():
        print(f"ERROR: wav not found: {wav_path}\n先跑 test_volc_tts.py 生成一个。")
        sys.exit(1)

    pcm = load_pcm_16k_mono(wav_path)
    chunks = [pcm[i:i + CHUNK_BYTES] for i in range(0, len(pcm), CHUNK_BYTES)]
    logger.info(f"wav={wav_path.name} pcm={len(pcm)}B chunks={len(chunks)} ({len(pcm)/SAMPLE_RATE:.2f}s audio)")

    config = {
        "user": {"uid": "test_stt"},
        "audio": {"format": "pcm", "rate": SAMPLE_RATE, "bits": 16, "channel": 1},
        "request": {
            "model_name": "bigmodel",
            "enable_punc": True,
            "enable_itn": True,
        },
    }

    headers = {
        "X-Api-Key": API_KEY,
        "X-Api-Resource-Id": RESOURCE_ID,
        "X-Api-Request-Id": "test-stt-req-001",
        "X-Api-Sequence": "-1",
    }

    print(f"endpoint  : {ENDPOINT}")
    print(f"resource  : {RESOURCE_ID}")
    print(f"config    : {json.dumps(config, ensure_ascii=False)}")
    print("---")

    try:
        async with websockets.connect(ENDPOINT, additional_headers=headers, max_size=2**20) as ws:
            logger.info("WS connected, sending full client request")
            await ws.send(pack_full_client_request(config))

            # 收发并行：一个 task 收响应，主流程发音频
            async def recv_loop():
                async for raw in ws:
                    parsed = parse_response(raw)
                    if not parsed:
                        continue
                    t = parsed["type"]
                    if t == "error":
                        print(f"[ERROR] code={parsed.get('code')} msg={parsed.get('msg')}")
                        return
                    if t == "response":
                        payload = parsed.get("payload")
                        if isinstance(payload, dict):
                            result = payload.get("result", {})
                            text = result.get("text", "")
                            utts = result.get("utterances", [])
                            definite_texts = [u.get("text", "") for u in utts if u.get("definite")]
                            seq = parsed.get("seq")
                            if definite_texts:
                                print(f"[seq={seq} FINAL] {' | '.join(definite_texts)}")
                            elif text:
                                print(f"[seq={seq} interim] {text}")
                        else:
                            print(f"[seq={parsed.get('seq')} raw] {str(payload)[:120]}")
                    else:
                        print(f"[other] {parsed}")

            recv_task = asyncio.create_task(recv_loop())

            # 发音频：每包 200ms，发包间隔 ~20ms（非实时但给服务端处理时间）
            for i, chunk in enumerate(chunks):
                await ws.send(pack_audio(chunk, is_last=False))
                await asyncio.sleep(0.02)
            # 最后一包（负包），空 payload 也可
            await ws.send(pack_audio(b"", is_last=True))
            logger.info(f"sent {len(chunks)} audio chunks + 1 last frame")

            # 等收完（服务端发完最终结果后会关连接或继续）
            try:
                await asyncio.wait_for(recv_task, timeout=5.0)
            except asyncio.TimeoutError:
                logger.info("recv loop timed out (5s), ending")

    except websockets.exceptions.InvalidStatus as e:
        print(f"[WS handshake failed] {e}")
        print(f"response headers: {dict(e.response.headers) if hasattr(e,'response') else '?'}")
        sys.exit(1)
    except Exception as e:
        logger.exception(f"failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
