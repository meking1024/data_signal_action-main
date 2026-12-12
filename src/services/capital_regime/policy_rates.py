# -*- coding: utf-8 -*-
"""Policy rate schedule used by metric E6 (DR007 minus policy rate).

Only the *mechanism* (a dated segment table) was confirmed during design.
The four rates below were verified against PBoC / media transcripts in the
brief; two of them (2024-09-27 and 2025-05-08) come from reposts rather than
a PBoC direct link and are marked accordingly.

The anchor switches from the 7-day reverse repo rate to the overnight rate on
2026-11-02. E6 is therefore computed as two non-spliced segments, each tagged
with its own ``anchor_type``. Never merge the two into a single time series.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class PolicyRateSegment:
    effective_from: date
    instrument: str
    anchor_type: str
    rate: float
    source: str
    source_grade: str


# Sorted ascending by effective_from.
POLICY_RATE_SEGMENTS: tuple[PolicyRateSegment, ...] = (
    PolicyRateSegment(
        effective_from=date(2024, 7, 22),
        instrument="7天逆回购",
        anchor_type="7d",
        rate=1.70,
        source="央行公告〔2024〕143号",
        source_grade="official",
    ),
    PolicyRateSegment(
        effective_from=date(2024, 9, 27),
        instrument="7天逆回购",
        anchor_type="7d",
        rate=1.50,
        source="人民网/中国政府网转载",
        source_grade="repost",
    ),
    PolicyRateSegment(
        effective_from=date(2025, 5, 8),
        instrument="7天逆回购",
        anchor_type="7d",
        rate=1.40,
        source="央视网/中国经济网转载",
        source_grade="repost",
    ),
    PolicyRateSegment(
        effective_from=date(2026, 11, 2),
        instrument="隔夜逆回购",
        anchor_type="overnight",
        rate=1.25,
        source="央行公告〔2026〕第13号",
        source_grade="official_transcript",
    ),
)

# The day the anchor changed. Dates before this use the 7d segment,
# dates on/after use the overnight segment.
ANCHOR_SWITCH_DATE = date(2026, 11, 2)


def resolve_policy_rate(as_of: date) -> PolicyRateSegment | None:
    """Return the segment in force on ``as_of``.

    Returns ``None`` when ``as_of`` predates the earliest known segment, in
    which case E6 must be reported as ``not_applicable`` rather than guessed.
    """
    if as_of < ANCHOR_SWITCH_DATE:
        candidates = [
            seg for seg in POLICY_RATE_SEGMENTS
            if seg.anchor_type == "7d" and seg.effective_from <= as_of
        ]
    else:
        candidates = [
            seg for seg in POLICY_RATE_SEGMENTS
            if seg.anchor_type == "overnight" and seg.effective_from <= as_of
        ]
    if not candidates:
        return None
    return max(candidates, key=lambda seg: seg.effective_from)


def segment_table() -> list[dict[str, object]]:
    """Serialisable view of the schedule, for API detail payloads."""
    return [
        {
            "effective_from": seg.effective_from.isoformat(),
            "instrument": seg.instrument,
            "anchor_type": seg.anchor_type,
            "rate_pct": seg.rate,
            "source": seg.source,
            "source_grade": seg.source_grade,
        }
        for seg in POLICY_RATE_SEGMENTS
    ]
