"""The LLM's input in a form a person reads (decision record 29; prompt live-v5).

Every item is ``{"name": <short Korean name>, "value": ..., "unit": ...}``, grouped by role. Rates
and ranks are whole percents, prices and indicators two decimals: the same numbers the message
shows (or the message's ratios written as whole percents). The stage is given in Korean only. Not
given: the raw score, thresholds, backtest record, indicator definition names, the raw volatility
rank and the model's feature contributions (they stay in the result JSON's ``alert`` / ``facts``).
"""

from __future__ import annotations

STAGE_KO = {
    "NORMAL": "정상",
    "WATCH": "관찰",
    "WARNING": "경고",
    "HIGH ALERT": "높은 경고",
    "ABSTAIN": "판단 보류",
}
VOL_KO = {
    "low_vol": "저변동",
    "mid_vol": "중간 변동",
    "high_vol": "고변동",
    "unknown": "알 수 없음",
}
TREND_KO = {"uptrend": "상승 추세", "downtrend": "하락 추세", "unknown": "알 수 없음"}
ROLE_KO = {
    "technical": "기술",
    "quant": "퀀트",
    "regime": "국면",
    "critic": "비판",
    "band": "밴드",
    "oscillator": "오실레이터",
    "ma60": "60일선",
}
HISTORY = "2010~2023"


def item(name: str, value, unit: str | None = None) -> dict:
    out = {"name": name, "value": value}
    if unit:
        out["unit"] = unit
    return out


def pct(x) -> int | None:
    """A ratio as a whole percent (0.8016 -> 80)."""
    return None if x is None else int(round(100 * float(x)))


def barrier_items(b: dict | None) -> list[dict]:
    if not b:
        return []
    up, down = int(round(b["up_pct"])), int(round(-b["down_pct"]))
    if up == down:
        return [item("3일 기준 폭(±)", up, "%")]
    return [item("3일 기준 폭 상단", up, "%"), item("3일 기준 폭 하단", -down, "%")]


def next_day_items(nd: dict | None) -> list[dict]:
    if not nd:
        return []
    out = [
        item("오늘 변동성 분위", nd["quintile"], "분위(1~5)"),
        item(f"다음 거래일 ±5% 이상 빈도(같은 분위, {HISTORY})", nd["event_rate_pct"], "%"),
        item(f"그 가운데 상승({HISTORY})", nd["up_rate_pct"], "%"),
        item(f"그 가운데 하락({HISTORY})", nd["down_rate_pct"], "%"),
    ]
    rc = nd.get("recent")
    if rc:
        out.append(item("최근 3년 같은 분위 표본", rc["rows"], "일"))
        if rc["insufficient"]:
            out.append(item("최근 3년 같은 분위 빈도", "표본 부족"))
        else:
            out += [
                item("최근 3년 같은 분위 ±5% 이상 빈도", rc["event_rate_pct"], "%"),
                item("최근 3년 그 가운데 상승", rc["up_rate_pct"], "%"),
                item("최근 3년 그 가운데 하락", rc["down_rate_pct"], "%"),
            ]
    return out


def build(
    alert: dict, facts: dict, nd: dict | None, arith: dict | None = None, sw: dict | None = None
) -> dict:
    """The live input from the alert, the computed facts, the next-day frequencies, the 20-day
    line arithmetic (decision record 32; its item has ``phrase`` for verbatim quoting) and the
    swing group's items (decision record 37; ``swing`` only when given)."""
    stage = STAGE_KO[alert["horizons"]["3d"]["status"]]
    t = facts.get("technical") or {}
    r = facts.get("regime") or {}
    technical = [
        item("종가", t.get("close"), "달러"),
        item("전일 대비", t.get("change_pct_1d"), "%"),
        item("E밴드 상단", t.get("e_upper"), "달러"),
        item("E밴드 하단", t.get("e_lower"), "달러"),
        item("20일 이동평균(E밴드 중심)", t.get("ma_20"), "달러"),
        item("5일 이동평균", t.get("ma_5"), "달러"),
        item("RSI", t.get("rsi")),
        item("전일 RSI", t.get("rsi_prev")),
        item("Signal", t.get("rsi_signal")),
        item("스토캐스틱 %K", t.get("sto_k")),
        item("스토캐스틱 %D", t.get("sto_d")),
    ]
    technical = [x for x in technical if x["name"] != "전일 대비" or x["value"] is not None]
    if arith:
        from soxl_alert.live.ma20 import llm_item

        technical.append(llm_item(arith))
    quant = [item("경보 단계", stage), *barrier_items(alert.get("t7_barrier")), *next_day_items(nd)]
    regime = []
    if r.get("volatility") or r.get("trend"):
        regime.append(
            item(
                "국면",
                f"{VOL_KO.get(r.get('volatility'), '알 수 없음')} · "
                f"{TREND_KO.get(r.get('trend'), '알 수 없음')}",
            )
        )
    if r.get("soxl_rv_20") is not None:
        regime.append(item("SOXL 20일 변동성(연율)", pct(r["soxl_rv_20"]), "%"))
    if r.get("vix") is not None:
        regime.append(item("VIX", r["vix"]))
    if r.get("vix_rank_252") is not None:
        regime.append(item("VIX 1년 순위", pct(r["vix_rank_252"]), "%"))
    for k, name in (("spy", "SPY"), ("qqq", "QQQ"), ("soxx", "SOXX")):
        v = r.get(f"{k}_vs_ma200_pct")
        if v is not None:
            regime.append(item(f"{name} 200일선 대비", v, "%"))
    out = {
        "date": facts.get("as_of") or alert.get("as_of"),
        "stage": stage,
        "technical": [x for x in technical if x.get("value", "") is not None],
        "quant": quant,
        "regime": regime,
    }
    if sw:
        from soxl_alert.live.swing import llm_items

        out["swing"] = llm_items(sw)
        out["swing_verdict"] = sw["verdict"]
    return out
