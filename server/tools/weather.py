"""tools/weather.py - 天气查询常量（中国天气网）.

仅提供城市编码表与 API 模板，供 agents/main_agent.py 的 get_weather 工具引用。
工具本身的 handler 在 main_agent.py 里用 pipecat @tool 装饰器实现。

数据源：http://t.weather.itboy.net/api/weather/city/{citycode}（免费、免 key）。
"""

from __future__ import annotations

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
