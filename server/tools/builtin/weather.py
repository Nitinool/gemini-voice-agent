"""tools/builtin/weather.py — 天气查询工具（中国天气网）.

结构化版本：用 ToolDef 显式定义 JSON Schema + async handler，
注册到 tools.registry。pipecat 的 FunctionSchema 自动注册到 LLM service。

数据源：http://t.weather.itboy.net/api/weather/city/{citycode}（免费、免 key）。
"""

from __future__ import annotations

from typing import Any

import httpx
from loguru import logger

from pipecat.services.llm_service import FunctionCallParams

from tools.base import ToolDef
from tools.registry import register

# 常用城市 9 位 citycode（中国天气网编码）
CITY_CODE_MAP: dict[str, str] = {
    "北京": "101010100",
    "上海": "101020100",
    "深圳": "101280601",
    "广州": "101280101",
    "杭州": "101210101",
    "南京": "101190101",
    "成都": "101270101",
    "重庆": "101040100",
    "武汉": "101200101",
    "西安": "101110101",
    "天津": "101030100",
    "苏州": "101190401",
    "长沙": "101250101",
    "郑州": "101180101",
    "青岛": "101120201",
    "厦门": "101230201",
    "大连": "101130201",
    "昆明": "101290101",
    "哈尔滨": "101050101",
    "济南": "101120101",
}

WEATHER_API = "http://t.weather.itboy.net/api/weather/city/{code}"


async def _get_weather(params: FunctionCallParams) -> None:
    """查询指定城市的实时天气.

    当用户询问某个城市的天气、温度、是否下雨、穿什么等问题时调用此工具。
    """
    city = params.arguments.get("city", "").strip()
    if not city:
        await params.result_callback({"error": "请提供城市名"})
        return

    code = CITY_CODE_MAP.get(city)
    if not code:
        await params.result_callback(
            {
                "error": f"暂不支持查询「{city}」的天气",
                "supported_cities": list(CITY_CODE_MAP.keys()),
            }
        )
        return

    url = WEATHER_API.format(code=code)
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url)
            data = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        logger.warning(f"get_weather: request failed for {city}: {e}")
        await params.result_callback({"error": f"查询{city}天气失败: {e}"})
        return

    if data.get("status") != 200:
        await params.result_callback(
            {"error": f"查询{city}天气失败: {data.get('message', '未知错误')}"}
        )
        return

    city_info = data.get("cityInfo", {})
    weather_data = data.get("data", {})
    forecast = weather_data.get("forecast", [])
    today = forecast[0] if forecast else {}

    result: dict[str, Any] = {
        "city": city_info.get("city", city),
        "current_temp": weather_data.get("wendu", "未知") + "℃",
        "humidity": weather_data.get("shidu", "未知"),
        "air_quality": weather_data.get("quality", "未知"),
        "today_weather": today.get("type", "未知"),
        "today_temp_range": f"{today.get('low', '?')}~{today.get('high', '?')}",
        "cold_advice": weather_data.get("ganmao", ""),
    }
    await params.result_callback(result)


register(
    ToolDef(
        name="get_weather",
        description=(
            "查询指定城市的实时天气。返回当前温度、湿度、空气质量、今日天气类型和温度范围、"
            "以及穿衣建议。支持的主要城市可在返回的 supported_cities 中查看。"
            "适用场景：用户问某城市天气、温度、是否下雨、该穿什么等。"
        ),
        properties={
            "city": {
                "type": "string",
                "description": "要查询天气的城市中文名，如「北京」「上海」",
            }
        },
        required=["city"],
        handler=_get_weather,
        read_only=True,
        placeholder={"zh": "正在查询天气中…", "en": "Checking the weather…"},
    )
)
