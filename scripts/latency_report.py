"""scripts/latency_report.py — 从 bot.log 解析交互延迟，按状态分组统计.

用法：
    uv run python scripts/latency_report.py [bot.log 路径]

解析 LatencyObserver 输出的 [LATENCY] / [LATENCY breakdown] 块，提取每轮：
  - 端到端（user→bot 首次开口）
  - user_turn（smart_turn 判停耗时）
  - STT / LLM / TTS 各自 TTFB
  - LLM / TTS processing
  - TTS 文本聚合
  - LLM prompt/completion tokens

只统计用户触发的回合（[LATENCY] 仅在 user→bot 时触发，工具结果续轮不计）。
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Windows GBK 控制台会把中文/— 乱码，强制 stdout 用 UTF-8
try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:
    pass

# loguru 行格式：2026-06-29 11:49:44.425 | DEBUG | module:func:line - 消息
_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+) \| (\w+)\s*\| ([^|]+?) - (.+)$"
)

_E2E_RE = re.compile(r"\[LATENCY\] user→bot 端到端: ([\d.]+)s")
_BREAKDOWN_HEADER_RE = re.compile(r"\[LATENCY breakdown\]")
# breakdown 续行：  user_turn: 1.22s /  VolcengineSTTService#0 TTFB: 0.88s /  ... processing: 1.43s /  ... 文本聚合: 0.20s
# user_turn 前无服务名前缀、关键字紧贴冒号；服务行是 "Service#N TTFB: v"。统一用非贪婪 .*? 捕获前缀
_COMP_RE = re.compile(r"^\s+(.*?)\s*(TTFB|processing|文本聚合|user_turn):\s+([\d.]+)s\s*$")
# 续行：  OpenAILLMService#0 tokens: prompt=460, completion=29[, reasoning=0]
_TOKENS_RE = re.compile(r"tokens: prompt=(\d+), completion=(\d+)(?:, reasoning=(\d+))?")
# 工具调用检测（回合期间是否调了工具）
_TOOL_CALL_RE = re.compile(r"Calling function \[")


def _ts(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f").timestamp()


@dataclass
class Turn:
    """一次用户触发的回合（[LATENCY] + 紧跟的 breakdown 块）."""
    ts: float
    e2e: float | None = None
    user_turn: float | None = None
    stt_ttfb: float | None = None
    llm_ttfb: float | None = None
    tts_ttfb: float | None = None
    llm_proc: float | None = None
    tts_proc: float | None = None
    tts_text_agg: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    has_tool: bool = False


def parse(path: Path) -> list[Turn]:
    turns: list[Turn] = []
    cur: Turn | None = None
    in_breakdown = False
    last_e2e_ts: float | None = None  # 最近一次 [LATENCY] 的时间，用于判定工具调用是否属于本回合

    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = _LINE_RE.match(line)
            if m:
                # 新的带时间戳日志行 → breakdown 续行结束
                in_breakdown = False
                ts_str, _level, _src, msg = m.groups()
                try:
                    ts = _ts(ts_str)
                except ValueError:
                    continue

                e = _E2E_RE.search(msg)
                if e:
                    # 新回合开始
                    if cur:
                        turns.append(cur)
                    cur = Turn(ts=ts, e2e=float(e.group(1)))
                    last_e2e_ts = ts
                    continue

                if _BREAKDOWN_HEADER_RE.search(msg):
                    in_breakdown = True
                    continue

                # 工具调用归属本回合（在 [LATENCY] 之后、下一个 [LATENCY] 之前）
                if cur is not None and _TOOL_CALL_RE.search(msg):
                    cur.has_tool = True
                continue

            # 无时间戳的续行：只在 breakdown 块内解析
            if in_breakdown and cur is not None:
                c = _COMP_RE.match(line)
                if c:
                    who, kind, val = c.group(1), c.group(2).lower(), float(c.group(3))
                    who_l = who.lower()
                    if kind == "user_turn":
                        cur.user_turn = val
                    elif kind == "ttfb":
                        if "stt" in who_l or "volcenginestt" in who_l:
                            cur.stt_ttfb = val
                        elif "llm" in who_l or "openaillm" in who_l:
                            cur.llm_ttfb = val
                        elif "tts" in who_l or "volcenginetts" in who_l:
                            cur.tts_ttfb = val
                    elif kind == "processing":
                        if "llm" in who_l or "openaillm" in who_l:
                            cur.llm_proc = val
                        elif "tts" in who_l or "volcenginetts" in who_l:
                            cur.tts_proc = val
                    elif kind == "文本聚合":
                        cur.tts_text_agg = val
                    continue
                t = _TOKENS_RE.search(line)
                if t and cur.prompt_tokens is None:
                    cur.prompt_tokens = int(t.group(1))
                    cur.completion_tokens = int(t.group(2))
                    continue

    if cur:
        turns.append(cur)
    return turns


def _avg(xs: list[float | None]) -> float | None:
    vals = [x for x in xs if x is not None]
    if not vals:
        return None
    return sum(vals) / len(vals)


def _f(v: float | None) -> str:
    return f"{v:.2f}s" if v is not None else "—"


def _fa(xs: list[float | None]) -> str:
    a = _avg(xs)
    return f"{a:.2f}s" if a is not None else "—"


def _ia(xs: list[int | None]) -> str:
    vals = [x for x in xs if x is not None]
    return f"{sum(vals)//len(vals):.0f}" if vals else "—"


def report(turns: list[Turn]) -> None:
    if not turns:
        print("没有解析到任何 [LATENCY] 回合")
        return

    print(f"\n=== 共 {len(turns)} 个用户回合 ===\n")

    # 明细表
    print(
        f"{'#':>2} {'user_trn':>8} {'STT':>6} {'LLM':>6} {'TTS':>6} "
        f"{'E2E':>6} {'tok':>5} {'tool':>4}"
    )
    print("-" * 50)
    for i, t in enumerate(turns, 1):
        tok = f"{t.prompt_tokens}" if t.prompt_tokens else "?"
        print(
            f"{i:>2} {_f(t.user_turn):>8} {_f(t.stt_ttfb):>6} {_f(t.llm_ttfb):>6} "
            f"{_f(t.tts_ttfb):>6} {_f(t.e2e):>6} {tok:>5} {'Y' if t.has_tool else 'N':>4}"
        )

    # 机器延迟 = STT + LLM + TTS（TTFB 之和，不含 user_turn）
    machine = [
        (t.stt_ttfb or 0) + (t.llm_ttfb or 0) + (t.tts_ttfb or 0)
        for t in turns
        if t.stt_ttfb and t.llm_ttfb and t.tts_ttfb
    ]

    print("\n=== 全局平均 ===")
    print(f"  user_turn     : {_fa([t.user_turn for t in turns])}")
    print(f"  STT TTFB      : {_fa([t.stt_ttfb for t in turns])}")
    print(f"  LLM TTFB      : {_fa([t.llm_ttfb for t in turns])}")
    print(f"  TTS TTFB      : {_fa([t.tts_ttfb for t in turns])}")
    print(f"  LLM processing: {_fa([t.llm_proc for t in turns])}")
    print(f"  机器延迟(STT+LLM+TTS TTFB): "
          f"{(sum(machine)/len(machine)):.2f}s" if machine else "  机器延迟: —")
    print(f"  端到端 E2E    : {_fa([t.e2e for t in turns])}")
    print(f"  prompt tokens : {_ia([t.prompt_tokens for t in turns])}")

    def group(label: str, pred: Callable[[Turn], bool]):
        sub = [t for t in turns if pred(t)]
        if not sub:
            return
        print(f"\n--- {label}（{len(sub)} 回合）---")
        print(f"  STT TTFB : {_fa([t.stt_ttfb for t in sub])}   LLM TTFB : {_fa([t.llm_ttfb for t in sub])}"
              f"   TTS TTFB : {_fa([t.tts_ttfb for t in sub])}")
        print(f"  user_turn: {_fa([t.user_turn for t in sub])}   E2E      : {_fa([t.e2e for t in sub])}"
              f"   tokens : {_ia([t.prompt_tokens for t in sub])}")

    print("\n=== 分组对比 ===")
    group("含工具调用", lambda t: t.has_tool)
    group("纯对话", lambda t: not t.has_tool)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        log_path = Path(sys.argv[1])
    else:
        # 默认找 logs/ 下最新的 bot_*.log
        log_dir = Path(__file__).resolve().parent.parent / "logs"
        candidates = sorted(log_dir.glob("bot_*.log"), key=lambda p: p.name, reverse=True)
        if candidates:
            log_path = candidates[0]
            print(f"（自动选择最新日志: {log_path.name}）")
        else:
            # 退回旧版 bot.log
            log_path = log_dir / "bot.log"
    if not log_path.exists():
        print(f"日志不存在: {log_path}")
        sys.exit(1)
    turns = parse(log_path)
    report(turns)
