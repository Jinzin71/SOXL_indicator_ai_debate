"""Plain-language meaning of each panel's state on that day (user request 2026-12-22).

Fixed sentences chosen by rule, so the text always matches the panel's title and numbers.
"""

from __future__ import annotations

NARROW_GAP = 0.005  # S&P 500 within 0.5% of the flip: easily crossed again


def credit(changes_bp: dict[str, int]) -> list[str]:
    out = [
        "신용스프레드는 신용도 낮은 회사가 돈을 빌릴 때 미국 국채보다 더 얹어 주는 이자야. "
        "BB → B → CCC 순으로 위험해."
    ]
    if all(v < 0 for v in changes_bp.values()):
        out.append(
            "전 등급 축소는 위험한 회사에까지 요구하는 웃돈이 줄었다는 뜻이야. "
            "부도 걱정이 작아졌으니 주식에도 좋은 신호야."
        )
    elif all(v > 0 for v in changes_bp.values()):
        out.append(
            "전 등급 확대는 모든 회사에 요구하는 웃돈이 늘었다는 뜻이야. "
            "부도 걱정이 커졌으니 주식에도 나쁜 신호야."
        )
    else:
        out.append(
            "등급별 혼조는 등급마다 방향이 다르다는 뜻이야. "
            "부도 걱정이 커졌다고도 줄었다고도 말하기 일러."
        )
    return out


def vix(stats: dict, future: str) -> list[str]:
    out = [
        "VIX는 주가가 얼마나 출렁일지 보는 '공포지수'야.",
        f"평소엔 현물(지금)이 {future}(나중)보다 낮고, 뒤집히면 역전이야.",
    ]
    if stats["inversion_days"]:
        out.append("지금 역전 상태라, 당장의 공포가 커서 급락을 조심할 때야.")
    elif stats["since_inversion_end"]:
        out.append("역전 해소는 급한 공포가 한풀 꺾였다는 뜻이야.")
    else:
        out.append("지금은 평소 모양이라, 급한 공포 신호는 없어.")
    return out


def gamma(spot: float, flip: float, crossed: bool) -> list[str]:
    above = spot >= flip
    out = ["감마 플립은 옵션 딜러의 매매 방향이 바뀌는 추정 경계선이야."]
    if above:
        out.append("위에선 딜러가 내리면 사고 오르면 팔아 출렁임이 줄기 쉬워.")
        state = "상향 돌파는 그 차분한 구간에 들어왔다는 뜻" if crossed else "지금은 차분한 구간"
    else:
        out.append("아래에선 딜러가 내리면 팔고 오르면 사서 출렁임이 커지기 쉬워.")
        state = "하향 이탈은 그 거친 구간에 들어갔다는 뜻" if crossed else "지금은 거친 구간"
    out.append(f"{state}이야. {'오른' if above else '내린'}다는 예측은 아니야.")
    if abs(spot / flip - 1) < NARROW_GAP:
        out.append("다만 차이가 아주 작아서 금방 다시 뒤집힐 수 있어.")
    return out


def moving_average(above: bool) -> list[str]:
    out = ["50일선은 최근 50거래일의 평균 주가로, 중기 흐름을 보는 선이야."]
    if above:
        out.append("위에 있으면 최근 평균보다 비싸, 상승 흐름이 살아 있다는 뜻이야.")
    else:
        out.append("아래에 있으면 최근 평균보다 싸, 아직 흐름이 약하다는 뜻이야.")
    return out


def soxl(s: dict) -> list[str]:
    """What the SOXL panel's band, oscillators and next-day frequency say (state only)."""
    t = s.get("technical") or {}
    if not t:
        return ["지표를 계산할 자료가 부족해서 오늘은 해설을 붙이지 못했어."]
    if t["close"] > t["e_upper"]:
        band = "상단 위는 평소보다 많이 오른 자리라는 뜻이야."
    elif t["close"] < t["e_lower"]:
        band = "하단 아래는 평소보다 많이 내린 자리라는 뜻이야."
    else:
        band = "안쪽이면 평소 움직임 범위에 있다는 뜻이야."
    if t["rsi"] >= 70:
        rsi = "70 이상이라 짧은 기간에 많이 산 상태야."
    elif t["rsi"] <= 30:
        rsi = "30 이하라 짧은 기간에 많이 판 상태야."
    else:
        rsi = "30~70 사이라 어느 쪽으로도 치우치지 않았어."
    out = [
        f"E밴드는 최근 20일 평균에서 위아래 15%를 그은 범위야. {band}",
        f"RSI는 최근 오름폭과 내림폭을 비교한 0~100 점수야. {rsi}",
    ]
    n = s.get("next_day") or {}
    if n.get("recent") is not None:
        out.append(
            f"다음 날 ±5%는 지금처럼 출렁이던 과거의 날 중 {n['recent']}%에서 "
            "다음 날 5% 넘게 움직였다는 뜻이야."
        )
    return out


def day_move(h: dict) -> str:
    """The one-day move and how often the past year went further the same way."""
    word = "올랐어" if h["day_pct"] >= 0 else "내렸어"
    text = f"하루에 {abs(h['day_pct']):.0f}% {word}."
    if h["day_rarer_pct"] is not None:
        more = "오른" if h["day_pct"] >= 0 else "내린"
        text += f" 지난 1년 중 하루에 이보다 더 {more} 날은 {h['day_rarer_pct']}%였어."
    return text


def heat(h: dict) -> list[str]:
    """What the overheating check says, compared with SOXL's own past year."""
    out = [day_move(h)]
    if h["rarer_pct"] is not None:
        side = "위로" if h["gap5_pct"] >= 0 else "아래로"
        out.append(
            f"지난 1년 중 5일 평균에서 지금보다 더 {side} 벌어진 날은 {h['rarer_pct']}%였어."
        )
    v = h["volume_ratio"]
    if v < 0.8 or v > 1.2:
        size = "적게" if v < 0.8 else "많이"
        out.append(f"거래량은 앞선 5일 평균의 {v:.2f}배로, 평소보다 {size} 거래됐어.")
    else:
        out.append(f"거래량은 앞선 5일 평균의 {v:.2f}배로, 평소와 비슷해.")
    out.append("평균선은 지난 가격을 요약한 선일 뿐이라, 거기서 반등한다는 보장은 없어.")
    return out
