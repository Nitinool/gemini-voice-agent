"""快速测试 Gemini Live 连接：用 bot.py 配置的模型名试连，失败则试候选 live 模型."""
import asyncio, os
from dotenv import load_dotenv
load_dotenv(override=True)
from google import genai

KEY = os.environ["GEMINI_API_KEY"]

async def try_connect(model: str) -> str:
    client = genai.Client(api_key=KEY)
    try:
        from google.genai import types
        config = types.LiveConnectConfig(response_modalities=["AUDIO"])
        async with client.aio.live.connect(model=model, config=config) as session:
            await session.send(input="你好", end_of_turn=True)
            async for resp in session.receive():
                # 收到任一帧即认为连接成功
                return f"OK: connected + received frame (model={model})"
        return f"OK: connected, no frame (model={model})"
    except Exception as e:
        return f"FAIL: {type(e).__name__}: {str(e)[:200]} (model={model})"

async def main():
    candidates = [
        "gemini-3.1-flash-live-preview",          # bot.py 当前用的
        "gemini-omni-flash-preview",              # 列表里的 omni 模型
        "gemini-live-2.5-flash-preview",          # 经典 live 命名
        "gemini-2.5-flash-preview-native-audio",  # native-audio 变体
    ]
    for m in candidates:
        print(f"--- trying {m} ---")
        print(await asyncio.wait_for(try_connect(m), timeout=30))
        print()

asyncio.run(main())
