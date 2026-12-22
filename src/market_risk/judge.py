"""Composite risk level from credit, volatility and trend signals (fixed rules, no fitting).

Levels, low to high: 완화 < 주의 < 경계 < 위험; 보류 when a core input (credit or volatility)
is missing. Points:

- credit: high-yield OAS change over the last 5 observations: >= +30bp 3, >= +15bp 2,
  >= +5bp 1; OAS level >= 4.50% adds 1.
- volatility: VIX spot above the 2nd-month VX future (inversion) 2; else a gap within 1 point
  1; VIX spot >= 25 adds 1.
- trend: S&P 500 below its 50-day average 1; S&P 500 daily change <= -2% adds 1.

Total 0-1 완화, 2-3 주의, 4-5 경계, 6+ 위험.
"""

from __future__ import annotations

LEVELS = ("완화", "주의", "경계", "위험")
HOLD = "보류"
RANK = {"완화": 0, "주의": 1, "경계": 2, "위험": 3}


def credit_points(hy_change_bp: float, hy_level: float) -> tuple[int, list[str]]:
    p, why = 0, []
    if hy_change_bp >= 30:
        p = 3
    elif hy_change_bp >= 15:
        p = 2
    elif hy_change_bp >= 5:
        p = 1
    if p:
        why.append(f"하이일드 스프레드 5일 {hy_change_bp:+.0f}bp 확대")
    if hy_level >= 4.5:
        p += 1
        why.append(f"하이일드 스프레드 {hy_level:.2f}%로 높은 수준")
    return p, why


def vol_points(vix: float, vx2: float) -> tuple[int, list[str]]:
    p, why = 0, []
    gap = vix - vx2
    if gap > 0:
        p = 2
        why.append(f"VIX 기간구조 역전(현물이 2번째 월물보다 {gap:.2f}p 높음)")
    elif gap > -1:
        p = 1
        why.append("VIX 기간구조가 평탄(역전 직전)")
    if vix >= 25:
        p += 1
        why.append(f"VIX {vix:.2f}로 높은 수준")
    return p, why


def trend_points(spx: float, ma50: float, spx_chg_pct: float) -> tuple[int, list[str]]:
    p, why = 0, []
    if spx < ma50:
        p += 1
        why.append("S&P 500이 50일선 아래")
    if spx_chg_pct <= -2:
        p += 1
        why.append(f"S&P 500 하루 {spx_chg_pct:.2f}% 급락")
    return p, why


def level_of(score: int) -> str:
    if score <= 1:
        return "완화"
    if score <= 3:
        return "주의"
    if score <= 5:
        return "경계"
    return "위험"


def judge(m: dict) -> dict:
    """``m`` keys: hy_change_bp, hy_level, vix, vx2, spx, ma50, spx_chg_pct (None = missing)."""
    core = ("hy_change_bp", "hy_level", "vix", "vx2")
    if any(m.get(k) is None for k in core):
        missing = [k for k in core if m.get(k) is None]
        return {"level": HOLD, "score": None, "reasons": [f"핵심 자료 누락: {', '.join(missing)}"]}
    c, cw = credit_points(m["hy_change_bp"], m["hy_level"])
    v, vw = vol_points(m["vix"], m["vx2"])
    t, tw = (0, [])
    if None not in (m.get("spx"), m.get("ma50"), m.get("spx_chg_pct")):
        t, tw = trend_points(m["spx"], m["ma50"], m["spx_chg_pct"])
    score = c + v + t
    return {
        "level": level_of(score),
        "score": score,
        "parts": {"credit": c, "vol": v, "trend": t},
        "reasons": cw + vw + tw,
    }
