#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""验证各日线源的实际复权口径，目标口径统一为前复权（qfq）。

做法：同一标的、同一区间，逐源调用项目真实的 BaseFetcher.get_daily_data()，
以基准源的收盘价为分母算 ratio = close_src / close_base：
- ratio 恒为 1（±0.1%）：两源口径一致，可直接混表；
- ratio 分段恒定、段间跳变：复权因子差异（qfq vs 不复权），可按段换算；
- ratio 无规律抖动：口径不一致或数据错位，禁止混表。

只读，不写数据库。用法：
    python scripts/verify-adjust-mode-sources.py --code 600519 \
        --start 2026-05-01 --end 2026-12-12
    python scripts/verify-adjust-mode-sources.py --sources AkshareFetcher,EfinanceFetcher
"""

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_provider.base import DataFetcherManager  # noqa: E402

# ratio 偏离 1 的容差。0.3% 覆盖各源复权因子精度差异
# （实测 baostock 与 akshare/hithink/tencent 在除权前段最大差 0.28%），
# 又远小于除权跳空（600519 2026-06-26 约 2.37%）。
TOLERANCE = 0.003
BREAK_THRESHOLD = 0.005  # ratio 相邻跳变超过 0.5% 视为分段断点


def _normalize(frame):
    """取 date / close 两列并统一为字符串日期。"""
    if frame is None or frame.empty:
        return pd.DataFrame(columns=["date", "close"])
    df = frame.copy()
    if "date" not in df.columns:
        for candidate in ("日期", "trade_date", "time"):
            if candidate in df.columns:
                df = df.rename(columns={candidate: "date"})
                break
    if "close" not in df.columns:
        for candidate in ("收盘", "close_price"):
            if candidate in df.columns:
                df = df.rename(columns={candidate: "close"})
                break
    if "date" not in df.columns or "close" not in df.columns:
        return pd.DataFrame(columns=["date", "close"])
    df = df[["date", "close"]].copy()
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    return df.dropna().drop_duplicates("date").sort_values("date")


def _classify(ratio: pd.Series):
    """判定 ratio 序列形态。"""
    if ratio.empty:
        return "无重叠交易日"
    if float((ratio - 1.0).abs().max()) <= TOLERANCE:
        return "一致"

    segment_medians = _segment_medians(ratio)
    if 2 <= len(segment_medians) <= 3:
        # 段内稳定、段间跳变 → 复权因子差异（如 qfq 与不复权）
        return "分段恒定（复权因子差异）：" + " / ".join(
            f"{m:.4f}" for m in segment_medians
        )
    return f"不一致（ratio 区间 {ratio.min():.4f}~{ratio.max():.4f}）"


def _segment_medians(ratio: pd.Series, threshold: float = BREAK_THRESHOLD):
    """按 ratio 跳变切段，返回各段中位数。"""
    values = ratio.to_numpy()
    dates = ratio.index.to_list()
    segments = []
    start = 0
    for i in range(1, len(values)):
        if abs(values[i] - values[i - 1]) / max(abs(values[i - 1]), 1e-9) > threshold:
            segments.append((dates[start], dates[i - 1], start, i))
            start = i
    segments.append((dates[start], dates[-1], start, len(values)))
    return [float(pd.Series(values[s:e]).median()) for _, _, s, e in segments]


def main():
    parser = argparse.ArgumentParser(description="验证各日线源的实际复权口径")
    parser.add_argument("--code", default="600519", help="标的代码")
    parser.add_argument("--start", default="2026-05-01", help="开始日期 YYYY-MM-DD")
    parser.add_argument("--end", default="2026-12-12", help="结束日期 YYYY-MM-DD")
    parser.add_argument("--sources", default="", help="逗号分隔的源名，默认全部")
    parser.add_argument("--baseline", default="AkshareFetcher", help="基准源")
    args = parser.parse_args()

    manager = DataFetcherManager()
    fetchers = manager._get_fetchers_snapshot()
    wanted = {s.strip() for s in args.sources.split(",") if s.strip()}
    if wanted:
        fetchers = [f for f in fetchers if f.name in wanted]

    frames = {}
    errors = {}
    for fetcher in fetchers:
        try:
            raw = fetcher.get_daily_data(args.code, args.start, args.end)
            frame = _normalize(raw)
            if frame.empty:
                errors[fetcher.name] = "返回空"
            else:
                frames[fetcher.name] = frame
        except Exception as exc:  # noqa: BLE001 - 验证脚本需要记录任意失败
            errors[fetcher.name] = f"{type(exc).__name__}: {exc}"

    if not frames:
        print("没有任何源返回数据。")
        for name, err in errors.items():
            print(f"- {name}: {err}")
        return 1

    baseline_name = args.baseline if args.baseline in frames else next(iter(frames))
    baseline = frames[baseline_name].set_index("date")["close"]

    print(f"标的 {args.code}｜区间 {args.start} ~ {args.end}｜基准 {baseline_name}")
    print()
    print("| 源 | 行数 | 首日 | 末日 | 末日收盘 | 相对基准 ratio 中位数 | 形态判定 |")
    print("|---|---|---|---|---|---|---|")

    for name, frame in frames.items():
        series = frame.set_index("date")["close"]
        aligned = pd.concat([baseline, series], axis=1, join="inner")
        aligned.columns = ["base", "src"]
        ratio = (aligned["src"] / aligned["base"]).replace([float("inf"), float("-inf")], None).dropna()
        median = f"{ratio.median():.6f}" if not ratio.empty else "-"
        verdict = "基准" if name == baseline_name else _classify(ratio)
        print(
            f"| {name} | {len(series)} | {series.index[0]} | {series.index[-1]} "
            f"| {series.iloc[-1]:.3f} | {median} | {verdict} |"
        )

    failed = {k: v for k, v in errors.items() if k not in frames}
    if failed:
        print()
        print("未取到数据的源：")
        for name, err in failed.items():
            print(f"- {name}: {err}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())