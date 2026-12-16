#!/usr/bin/env python3
"""资金环境页文案的措辞检查。

检查展示给用户的「结论标签」「解读」与「口径提示」词条
（capitalRegime.verdict.* / capitalRegime.interp.* / capitalRegime.overview.*），
不检查免责声明类文案——那类文案本身就要说「不构成建议」。

边界（2026-12-16 用户拍板放开 L3 后）：
- 允许**状态判定**：偏松 / 偏紧 / 偏高 / 偏低 / 缩量 / 放量 / 分化。
- 禁止**动作与评级**：买卖、加减仓、仓位、目标价、止损止盈、评分、档位、推荐。

用法：
    python scripts/check-capital-regime-wording.py
退出码：0 通过；1 命中禁用词。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
UI_TEXT = REPO_ROOT / "apps" / "dsa-web" / "src" / "i18n" / "uiText.ts"

# 动作词与评级词：没有回测也不能出现在读数页面上
BANNED_ZH = [
    "买入", "卖出", "加仓", "减仓", "建仓", "清仓", "满仓", "空仓",
    "目标价", "止损", "止盈", "抄底", "逃顶", "必涨",
    "评分", "打分", "档位", "星级", "评级", "推荐",
]
BANNED_EN = [
    "buy", "sell", "add position", "reduce position", "go long", "go short",
    "target price", "stop loss", "take profit", "bottom fishing",
    "score", "rating", "recommend", "should buy", "should sell",
]

# 免责声明里必然出现「建议」「advice」，先剔除再扫，避免自相矛盾
EXEMPT = [
    "不构成操作建议", "不构成投资建议", "不给操作提示", "不提供操作建议",
    "不设总分", "不做加权总分",
    "not trading advice", "not investment advice", "no action hints",
    "no composite score", "no weighted total",
]

PATTERN = re.compile(
    r"'(capitalRegime\.(?:verdict|interp|overview)\.[^']+)':\s*'([^']*)'"
)


def main() -> int:
    if not UI_TEXT.exists():
        print(f"[FAIL] 找不到 {UI_TEXT}")
        return 1

    text = UI_TEXT.read_text(encoding="utf-8")
    entries = PATTERN.findall(text)
    if not entries:
        print("[FAIL] 没有解析到任何 verdict/interp/overview 词条，检查正则或文件路径")
        return 1

    hits: list[tuple[str, str, str]] = []
    for key, value in entries:
        scanned = value
        for phrase in EXEMPT:
            scanned = scanned.replace(phrase, "")
        lowered = scanned.lower()
        for word in BANNED_ZH:
            if word in scanned:
                hits.append((key, word, value))
        for word in BANNED_EN:
            if word in lowered:
                hits.append((key, word, value))

    print(f"检查词条：{len(entries)} 条")
    if hits:
        print(f"[FAIL] 命中禁用词 {len(hits)} 处：")
        for key, word, value in hits:
            print(f"  - {key} 含「{word}」: {value}")
        return 1

    print("[OK] 结论、解读与提示文案未命中动作词/评级词")
    return 0


if __name__ == "__main__":
    sys.exit(main())