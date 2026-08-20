"""volcengine_tts.py - 火山引擎豆包 SSE 流式 TTS（seed-tts-2.0）.

继承 TTSService（HTTP SSE，非 WebSocket）。协议已由 scripts/test_volc_tts.py 验证通过。
用基类 _stream_audio_frames_from_iterator 自动把 24k PCM 重采样到 transport 输出采样率。

- 端点: https://openspeech.bytedance.com/api/v3/tts/unidirectional/sse
- 鉴权: X-Api-Key + X-Api-Resource-Id（复用 VOLC_API_KEY）
- 音频: PCM 24kHz/16bit/mono（base64 编码，SSE data 行）
- code=20000000 表示结束
"""

from __future__ import annotations

import base64
import json
import uuid
from typing import AsyncGenerator

import httpx
from loguru import logger

from pipecat.frames.frames import ErrorFrame, Frame
from pipecat.services.tts_service import TTSService

ENDPOINT = "https://openspeech.bytedance.com/api/v3/tts/unidirectional/sse"
DEFAULT_RESOURCE_ID = "seed-tts-2.0"
DEFAULT_VOICE = "zh_female_vv_uranus_bigtts"  # 2.0 中文旗舰女声 Vivi
DEFAULT_TTS_SAMPLE_RATE = 24000


class VolcengineTTSService(TTSService):
    """火山引擎豆包 SSE 流式 TTS service.

    Args:
        api_key: VOLC_API_KEY.
        resource_id: TTS 资源 ID，默认 seed-tts-2.0.
        voice: 音色，默认 zh_female_vv_uranus_bigtts（2.0 中文旗舰）.
        tts_sample_rate: 豆包返回的 PCM 采样率（24k），基类会重采样到 transport 输出率.
    """

    def __init__(
        self,
        *,
        api_key: str,
        resource_id: str = DEFAULT_RESOURCE_ID,
        voice: str = DEFAULT_VOICE,
        tts_sample_rate: int = DEFAULT_TTS_SAMPLE_RATE,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self._api_key = api_key
        self._resource_id = resource_id
        self._voice = voice
        self._tts_sample_rate = tts_sample_rate
        self._client: httpx.AsyncClient | None = None
        # pipecat 1.6 要求 Settings 字段显式初始化（None = 无此概念），否则报 NOT_GIVEN ERROR
        self._settings.model = None
        self._settings.voice = voice
        self._settings.language = None

    async def start(self, frame):
        await super().start(frame)
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=10.0)
        )

    async def stop(self, frame):
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        await super().stop(frame)

    async def cancel(self, frame):
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        await super().cancel(frame)

    async def run_tts(
        self, text: str, context_id: str
    ) -> AsyncGenerator[Frame | None, None]:
        if not self._client:
            yield ErrorFrame(error="VolcengineTTS client not initialized")
            return

        headers = {
            "X-Api-Key": self._api_key,
            "X-Api-Resource-Id": self._resource_id,
            "X-Api-Request-Id": str(uuid.uuid4()),
            "Content-Type": "application/json",
        }
        payload = {
            "user": {"uid": "pipecat"},
            "namespace": "BidirectionalTTS",
            "req_params": {
                "text": text,
                "speaker": self._voice,
                "audio_params": {
                    "format": "pcm",
                    "sample_rate": self._tts_sample_rate,
                },
            },
        }

        async def audio_iterator():
            """SSE 流 -> base64 PCM chunks."""
            try:
                async with self._client.stream(
                    "POST", ENDPOINT, headers=headers, json=payload
                ) as resp:
                    if resp.status_code != 200:
                        body = await resp.aread()
                        logger.error(
                            f"VolcengineTTS HTTP {resp.status_code}: "
                            f"{body[:300].decode('utf-8', errors='replace')}"
                        )
                        return
                    async for line in resp.aiter_lines():
                        line = line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if not data_str:
                            continue
                        try:
                            obj = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        code = obj.get("code")
                        audio_b64 = obj.get("data")
                        # code=20000000 表示合成结束；无 data 也结束
                        if code == 20000000 or not audio_b64:
                            return
                        if code != 0:
                            logger.warning(
                                f"VolcengineTTS code={code} msg={obj.get('message')}"
                            )
                            continue
                        yield base64.b64decode(audio_b64)
            except httpx.HTTPError as e:
                logger.error(f"VolcengineTTS stream failed: {e}")

        try:
            await self.start_tts_usage_metrics(text)
            async for frame in self._stream_audio_frames_from_iterator(
                audio_iterator(),
                in_sample_rate=self._tts_sample_rate,
                context_id=context_id,
            ):
                yield frame
        except Exception as e:
            logger.error(f"VolcengineTTS run_tts error: {e}")
            yield ErrorFrame(error=f"VolcengineTTS error: {e}")
