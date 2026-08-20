"""volcengine_stt.py - 火山引擎豆包流式 ASR（seedasr bigmodel_async）.

继承 WebsocketSTTService，二进制 WS 协议。协议已由 scripts/test_volc_stt.py 验证通过，
本模块将其封装成 pipecat service。实施要点参考 docs/VOLC_STT_PLAN.md 的自审结论。

- 端点: wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async
- 鉴权: X-Api-Key + X-Api-Resource-Id（复用 VOLC_API_KEY，ASR 资源需单独开通）
- 音频: PCM 16kHz/16bit/mono，200ms 一包
- 输入重采样: transport 采样率不一定 16k，run_stt 里用 numpy 重采样到 16k
- 转写帧: definite=true -> TranscriptionFrame；definite=false -> InterimTranscriptionFrame
"""

from __future__ import annotations

import json
import struct
import uuid
from datetime import datetime
from typing import Any, AsyncGenerator

import numpy as np
import websockets
from loguru import logger

from pipecat.frames.frames import (
    AudioRawFrame,
    Frame,
    InterimTranscriptionFrame,
    StartFrame,
    TranscriptionFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.stt_service import WebsocketSTTService
from pipecat.transcriptions.language import Language

ENDPOINT = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async"
DEFAULT_RESOURCE_ID = "volc.seedasr.sauc.duration"
TARGET_SAMPLE_RATE = 16000


def _now_iso() -> str:
    return datetime.now().isoformat()


class VolcengineSTTService(WebsocketSTTService):
    """火山引擎豆包流式 ASR service.

    Args:
        api_key: VOLC_API_KEY（控制台 X-Api-Key）.
        resource_id: ASR 资源 ID，默认 volc.seedasr.sauc.duration（2.0 小时版）.
        language: 语言码（zh-CN / en-US ...），写入 full client request 的 audio.language.
        end_window_size: 判停窗口 ms（静音多久判定一句话结束），默认 800.
        sample_rate: service 期望的音频采样率（固定 16k，豆包要求）.
    """

    def __init__(
        self,
        *,
        api_key: str,
        resource_id: str = DEFAULT_RESOURCE_ID,
        language: str = "zh-CN",
        end_window_size: int = 800,
        sample_rate: int = TARGET_SAMPLE_RATE,
        **kwargs,
    ):
        super().__init__(sample_rate=sample_rate, **kwargs)
        self._api_key = api_key
        self._resource_id = resource_id
        self._language = language
        self._end_window_size = end_window_size
        # 输入音频的实际采样率（由 process_audio_frame 从 frame 更新，run_stt 用于重采样）
        self._input_sample_rate: int = TARGET_SAMPLE_RATE
        self._request_id = str(uuid.uuid4())
        self._config: dict[str, Any] = {
            "user": {"uid": "pipecat"},
            "audio": {
                "format": "pcm",
                "rate": TARGET_SAMPLE_RATE,
                "bits": 16,
                "channel": 1,
            },
            "request": {
                "model_name": "bigmodel",
                "enable_punc": True,
                "enable_itn": True,
                "end_window_size": end_window_size,
            },
        }
        if language:
            self._config["audio"]["language"] = language
        # pipecat 1.6 要求 Settings 字段显式初始化（None = 无此概念），否则报 NOT_GIVEN ERROR
        self._settings.model = None
        self._settings.language = None
        # receive task（基类不自动启动，_connect 里 create_task）
        self._receive_task = None
        # 转写去重：豆包 bigmodel_async 累积返回所有 utterances，需按 end_time/text 去重
        self._last_final_end_time: float = 0
        self._last_interim_text: str = ""

    # ==================== 二进制打包/解包（移植自 test_volc_stt.py，已验证）====================

    @staticmethod
    def _pack_full_client_request(config: dict) -> bytes:
        payload = json.dumps(config, ensure_ascii=False).encode("utf-8")
        header = bytes([0x11, 0x10, 0x10, 0x00])
        return header + struct.pack(">I", len(payload)) + payload

    @staticmethod
    def _pack_audio(pcm: bytes, is_last: bool = False) -> bytes:
        header = bytes([0x11, 0x22 if is_last else 0x20, 0x00, 0x00])
        return header + struct.pack(">I", len(pcm)) + pcm

    @staticmethod
    def _parse_response(data: bytes) -> dict | None:
        """解包 server 二进制帧（移植自 test_volc_stt.py）."""
        if len(data) < 4:
            return None
        msg_type = (data[1] >> 4) & 0x0F
        flags = data[1] & 0x0F
        serialization = (data[2] >> 4) & 0x0F

        if msg_type == 0b1111:  # error
            if len(data) < 12:
                return {"type": "error", "raw": data.hex()}
            code = struct.unpack(">I", data[4:8])[0]
            msg_size = struct.unpack(">I", data[8:12])[0]
            err_msg = data[12 : 12 + msg_size].decode("utf-8", errors="replace")
            return {"type": "error", "code": code, "msg": err_msg}

        if msg_type != 0b1001:  # 只处理 full server response
            return {"type": f"other(0b{msg_type:04b})", "flags": flags}

        if len(data) < 12:
            return {"type": "response", "raw": data.hex()}
        seq = struct.unpack(">I", data[4:8])[0]
        payload_size = struct.unpack(">I", data[8:12])[0]
        payload_bytes = data[12 : 12 + payload_size]
        if serialization == 0b0001:  # JSON
            try:
                payload = json.loads(payload_bytes.decode("utf-8"))
            except json.JSONDecodeError:
                return None
        else:
            payload = payload_bytes
        return {"type": "response", "seq": seq, "payload": payload}

    # ==================== 重采样 ====================

    @staticmethod
    def _resample(audio_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
        """int16 PCM 线性重采样（移植自 test_volc_stt.py，已验证）."""
        samples = np.frombuffer(audio_bytes, dtype=np.int16)
        if src_rate == dst_rate or len(samples) == 0:
            return audio_bytes
        n_out = int(len(samples) * dst_rate / src_rate)
        if n_out <= 0:
            return b""
        idx = np.linspace(0, len(samples) - 1, n_out)
        resampled = np.interp(idx, np.arange(len(samples)), samples).astype(np.int16)
        return resampled.tobytes()

    def _lang_enum(self) -> Language | None:
        if not self._language:
            return None
        try:
            return Language(self._language.upper().replace("-", "_"))
        except ValueError:
            return Language.ZH_CN if self._language.lower().startswith("zh") else None

    # ==================== WebsocketSTTService 接口 ====================

    async def start(self, frame: StartFrame):
        """重写：start 时建立 WS 连接（基类不自动 _connect）."""
        await super().start(frame)
        await self._connect()

    async def _connect(self):
        await super()._connect()
        await self._connect_websocket()
        # 启动 receive task（基类不自动启动，参考 assemblyai）
        if self._websocket and not self._receive_task:
            self._receive_task = self.create_task(
                self._receive_task_handler(self._report_error)
            )

    async def _disconnect(self):
        if self._receive_task:
            await self.cancel_task(self._receive_task)
            self._receive_task = None
        await self._disconnect_websocket()
        await super()._disconnect()

    async def _connect_websocket(self):
        headers = {
            "X-Api-Key": self._api_key,
            "X-Api-Resource-Id": self._resource_id,
            "X-Api-Request-Id": self._request_id,
            "X-Api-Sequence": "-1",
        }
        self._websocket = await websockets.connect(
            ENDPOINT, additional_headers=headers, max_size=2**20, ping_interval=20
        )
        await self._websocket.send(self._pack_full_client_request(self._config))
        # 重置去重状态（新连接/重连）
        self._last_final_end_time = 0
        self._last_interim_text = ""
        logger.info(f"VolcengineSTT connected (resource={self._resource_id}, lang={self._language})")

    async def _disconnect_websocket(self):
        if self._websocket is not None:
            try:
                await self._websocket.send(self._pack_audio(b"", is_last=True))
            except Exception:
                pass
            try:
                await self._websocket.close()
            except Exception:
                pass
        self._websocket = None

    async def _receive_messages(self):
        """async for 循环（基类 _receive_task_handler 外层负责重连）."""
        async for raw in self._websocket:
            parsed = self._parse_response(raw)
            if not parsed:
                continue
            t = parsed.get("type")
            if t == "error":
                logger.error(
                    f"VolcengineSTT error code={parsed.get('code')} msg={parsed.get('msg')}"
                )
                continue
            if t != "response":
                continue
            payload = parsed.get("payload")
            if not isinstance(payload, dict):
                continue
            result = payload.get("result", {})
            utterances = result.get("utterances", [])
            if not utterances:
                continue
            lang = self._lang_enum()
            # 豆包 bigmodel_async 累积返回所有 utterances，需去重：
            # - final: 按 end_time 去重（只 emit 比上次新的）
            # - interim: 取最后一个非 final utterance，按 text 去重
            for u in utterances:
                text = u.get("text", "")
                if not text:
                    continue
                if u.get("definite", False):
                    end_time = u.get("end_time", 0)
                    if end_time > self._last_final_end_time:
                        self._last_final_end_time = end_time
                        logger.info(f"VolcengineSTT final: {text}")
                        await self.push_frame(
                            TranscriptionFrame(text, self._user_id, _now_iso(), lang)
                        )
            # interim：取最后一个非 final utterance，text 变了才发
            last_interim = None
            for u in reversed(utterances):
                if not u.get("definite", False) and u.get("text"):
                    last_interim = u["text"]
                    break
            if last_interim and last_interim != self._last_interim_text:
                self._last_interim_text = last_interim
                logger.debug(f"VolcengineSTT interim: {last_interim}")
                await self.push_frame(
                    InterimTranscriptionFrame(last_interim, self._user_id, _now_iso(), lang)
                )

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        """收到 PCM（transport 采样率）-> 重采样到 16k -> 打包发送."""
        if self._input_sample_rate != TARGET_SAMPLE_RATE:
            audio = self._resample(audio, self._input_sample_rate, TARGET_SAMPLE_RATE)
            logger.debug(f"VolcengineSTT run_stt: {len(audio)}B resampled {self._input_sample_rate}->16k")
        if self._websocket is None:
            yield None
            return
        try:
            await self._websocket.send(self._pack_audio(audio, is_last=False))
        except Exception as e:
            logger.error(f"VolcengineSTT send failed: {e}")
        yield None

    async def process_audio_frame(self, frame: AudioRawFrame, direction: FrameDirection):
        """重写：记录输入采样率（run_stt 据此重采样），其余交给基类."""
        self._input_sample_rate = frame.sample_rate
        await super().process_audio_frame(frame, direction)

    async def _send_keepalive(self, silence: bytes):
        """静音保活包成 audio 帧发（防服务端因空闲断连）."""
        if self._websocket is not None:
            try:
                await self._websocket.send(self._pack_audio(silence, is_last=False))
            except Exception:
                pass
