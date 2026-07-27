"""独立测试火山 seed-tts-2.0 SSE TTS —— 绕开 pipecat，直接调 API 存 wav.

用法：
    uv run python scripts\\test_volc_tts.py
    uv run python scripts\\test_volc_tts.py "你好，这是一段测试。"

读取 .env 里的 VOLC_API_KEY。输出 scripts/volc_test.wav 和诊断信息。
"""

from __future__ import annotations

import base64
import json
import os
import sys
import uuid
import wave
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(override=True)

API_KEY = os.environ.get("VOLC_API_KEY", "")
ENDPOINT = "https://openspeech.bytedance.com/api/v3/tts/unidirectional/sse"
# 可改 seed-tts-1.0 试 1.0 资源是否开通（voice 也要换 1.0 音色，如 zh_female_shuangkuaisisi_moon_bigtts）
RESOURCE_ID = os.environ.get("VOLC_TEST_RESOURCE", "seed-tts-2.0")
# 默认英文音色；2.0 中文旗舰：zh_female_vv_uranus_bigtts
VOICE = os.environ.get("VOLC_TEST_VOICE", "en_female_dacey_uranus_bigtts")
SAMPLE_RATE = 24000
TEXT = sys.argv[1] if len(sys.argv) > 1 else "Hello, this is a test of the voice engine."


def main() -> None:
    if not API_KEY:
        print("ERROR: VOLC_API_KEY not set in .env")
        sys.exit(1)

    headers = {
        "X-Api-Key": API_KEY,
        "X-Api-Resource-Id": RESOURCE_ID,
        "X-Api-Request-Id": str(uuid.uuid4()),
        "Content-Type": "application/json",
    }
    payload = {
        "user": {"uid": "test"},
        "namespace": "BidirectionalTTS",
        "req_params": {
            "text": TEXT,
            "speaker": VOICE,
            "audio_params": {"format": "pcm", "sample_rate": SAMPLE_RATE},
        },
    }

    print(f"voice   : {VOICE}")
    print(f"text    : {TEXT}")
    print(f"endpoint: {ENDPOINT}")

    chunks: list[bytes] = []
    code_final = None
    msg_final = None

    with httpx.Client(timeout=httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)) as client:
        with client.stream("POST", ENDPOINT, headers=headers, json=payload) as resp:
            print(f"HTTP status: {resp.status_code}")
            print(f"resp headers: {dict(resp.headers)}")
            if resp.status_code != 200:
                print(f"BODY: {resp.read().decode('utf-8', errors='replace')[:1000]}")
                sys.exit(1)
            for line in resp.iter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str:
                    continue
                try:
                    obj = json.loads(data_str)
                except json.JSONDecodeError:
                    print(f"[non-JSON data line] {data_str[:120]}")
                    continue
                code = obj.get("code")
                audio_b64 = obj.get("data")
                if code == 20000000 or not audio_b64:
                    code_final = code
                    msg_final = obj.get("message")
                    break
                if code != 0:
                    print(f"[code={code}] msg={obj.get('message')}")
                    continue
                chunks.append(base64.b64decode(audio_b64))

    total = b"".join(chunks)
    print(f"\n--- 结果 ---")
    print(f"chunks  : {len(chunks)}")
    print(f"total   : {len(total)} bytes")
    if total:
        print(f"first 16 bytes hex: {total[:16].hex()}")
        print(f"first 4 bytes ascii: {total[:4]!r}")
        # 检测 WAV 头
        if total[:4] == b"RIFF":
            print("⚠ 返回的是 WAV（带 RIFF 头），不是裸 PCM —— pipecat 按裸 PCM 播会错")
    print(f"final   : code={code_final} msg={msg_final}")

    if not total:
        print("没有音频数据返回，检查 key/voice/鉴权")
        sys.exit(1)

    # 写成 wav（24kHz 16bit mono）便于试听
    out = Path(__file__).resolve().parent / "volc_test.wav"
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)  # 16-bit
        w.setframerate(SAMPLE_RATE)
        w.writeframes(total)
    print(f"\n已写出 {out}（{len(total)/2} samples = {len(total)/2/SAMPLE_RATE:.2f}s）")
    print("用播放器打开听一下有没有声音。")


if __name__ == "__main__":
    main()
