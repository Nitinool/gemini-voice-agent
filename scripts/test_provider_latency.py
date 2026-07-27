"""直连 API 对比测试：Deepgram vs Volcengine STT/TTS 首响应时间.
绕开 pipecat，纯测 API 层延迟。
"""
import time, asyncio, json, struct, uuid, os, base64
from dotenv import load_dotenv
load_dotenv(override=True)
import websockets
import httpx


async def test_deepgram_stt():
    pcm = b'\x00\x00' * 16000  # 1秒静音
    url = 'wss://api.deepgram.com/v1/listen?model=nova-3&language=en-US&interim_results=true&encoding=linear16&sample_rate=16000&channels=1'
    headers = {'Authorization': f'Token {os.environ["DEEPGRAM_API_KEY"]}'}
    t0 = time.perf_counter()
    async with websockets.connect(url, additional_headers=headers) as ws:
        await ws.send(pcm[:3200])  # 100ms
        resp = await asyncio.wait_for(ws.recv(), timeout=10)
        ttfb = time.perf_counter() - t0
        print(f'  Deepgram STT: {ttfb:.3f}s')


async def test_volc_stt():
    pcm = b'\x00\x00' * 16000
    headers = {
        'X-Api-Key': os.environ['VOLC_API_KEY'],
        'X-Api-Resource-Id': 'volc.seedasr.sauc.duration',
        'X-Api-Request-Id': str(uuid.uuid4()),
        'X-Api-Sequence': '-1',
    }
    endpoint = 'wss://openspeech.bytedance.com/api/v3/sauc/bigmodel'
    config = json.dumps({
        'user': {'uid': 'test'},
        'audio': {'format': 'pcm', 'rate': 16000, 'bits': 16, 'channel': 1},
        'request': {'model_name': 'bigmodel', 'enable_punc': True, 'end_window_size': 500},
    })
    fcr = bytes([0x11, 0x10, 0x10, 0x00]) + struct.pack('>I', len(config)) + config.encode()
    audio = bytes([0x11, 0x20, 0x00, 0x00]) + struct.pack('>I', 3200) + pcm[:3200]
    t0 = time.perf_counter()
    async with websockets.connect(endpoint, additional_headers=headers, max_size=2**20) as ws:
        await ws.send(fcr)
        await ws.send(audio)
        async for raw in ws:
            ttfb = time.perf_counter() - t0
            print(f'  Volcengine STT: {ttfb:.3f}s')
            break


async def test_deepgram_tts():
    """Deepgram TTS: WebSocket 持久连接"""
    url = 'wss://api.deepgram.com/v1/speak?model=aura-2-thalia-en&encoding=linear16&sample_rate=24000'
    headers = {'Authorization': f'Token {os.environ["DEEPGRAM_API_KEY"]}'}
    t0 = time.perf_counter()
    async with websockets.connect(url, additional_headers=headers) as ws:
        await ws.send(json.dumps({'text': 'Hello'}))
        # 等首个音频帧
        resp = await asyncio.wait_for(ws.recv(), timeout=10)
        ttfb = time.perf_counter() - t0
        print(f'  Deepgram TTS (WebSocket): {ttfb:.3f}s')


async def test_volc_tts():
    """Volcengine TTS: HTTP SSE（我们当前的实现方式）"""
    headers = {
        'X-Api-Key': os.environ['VOLC_API_KEY'],
        'X-Api-Resource-Id': 'seed-tts-2.0',
        'X-Api-Request-Id': str(uuid.uuid4()),
        'Content-Type': 'application/json',
    }
    payload = {
        'user': {'uid': 'test'},
        'namespace': 'BidirectionalTTS',
        'req_params': {
            'text': '你好',
            'speaker': 'zh_female_vv_uranus_bigtts',
            'audio_params': {'format': 'pcm', 'sample_rate': 24000},
        },
    }
    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=30) as c:
        async with c.stream('POST', 'https://openspeech.bytedance.com/api/v3/tts/unidirectional/sse',
                            headers=headers, json=payload) as r:
            async for line in r.aiter_lines():
                if line.startswith('data:'):
                    ttfb = time.perf_counter() - t0
                    print(f'  Volcengine TTS (HTTP SSE): {ttfb:.3f}s')
                    return


async def main():
    print('=== STT 直连 API（各3次，发100ms静音测首响应）===')
    print('Deepgram:')
    for _ in range(3):
        await test_deepgram_stt()
    print('Volcengine:')
    for _ in range(3):
        await test_volc_stt()

    print('\n=== TTS 直连 API（各3次，发短文本测首音频）===')
    print('Deepgram (WebSocket):')
    for _ in range(3):
        await test_deepgram_tts()
    print('Volcengine (HTTP SSE):')
    for _ in range(3):
        await test_volc_tts()


if __name__ == '__main__':
    asyncio.run(main())
