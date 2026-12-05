"""
semiconductor_event_study_v1.py

'정점 신호 조합' 이벤트 스터디: 과거에 아래 신호가 함께 켜졌던 달을 찾아,
그 뒤 3·6·12개월 동안 Forward P/B(와 주가)가 얼마나 빠지거나 올랐는지 집계한다.

  S1 P/E 저점     : 종목 Forward P/E 가 그 달까지의 역사(확장창)에서 하위 pe_pct% 이하
  S2 가격 정점 통과: 메모리 가격 증가율(YoY)이 최근 price_peak_window 개월 안에 정점을 찍고
                    정점 대비 price_drop 비율 이상 내려옴 (정점은 price_peak_min % 이상일 때만 인정)
  S3 재고 증가 전환: 출하-재고 갭 3개월 평균이 음수이고, 최근 inv_lookback 개월 안에는 양수였음
  S4 금융 여건 악화: fin_rules 중 자료가 있는 규칙의 과반이 '악화' (10년 금리 상승, HY 스프레드 확대, 달러 강세)

신호마다 켜지는 시점이 달라(P/E 저점은 정점 무렵, 가격 정점 통과는 3~4개월 뒤, 재고 전환은 더 뒤)
signal_memory 개월 안에 켜졌던 신호도 켜진 것으로 본다 (0 이면 같은 달에 모두 켜져야 함).
이벤트 = 켜진 신호 수 >= min_signals 인 달 중 '새 국면의 첫 달' (직전 episode_gap 개월 안에 이벤트가 없을 때).
미래 정보 차단: 거시 신호(S2~S4)는 release_lag 개월 늦게 알 수 있다고 보고 뒤로 민다. P/E 백분위는 확장창.

입력: 엔진 long format (name, period_end, value). result['long'] 또는 저장된 series CSV.
출력 dict: signals(종목별), events, outcomes(이벤트별), summary(구간 요약), baseline(무조건부), scenario(현재 적용),
          paths(이벤트 정렬 경로), current(현재 신호 상태)
Python 3.9 호환, 코드에 이모지 없음.
"""
import html
import json
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

DEFAULT_CFG = {
    "tickers": ["SK하이닉스", "삼성전자"],
    "horizons": [3, 6, 12],
    "since": "2010-01-01",
    # S1 P/E 저점
    "pe_pct": 20.0,
    "pe_min_obs": 36,
    # S2 가격 정점 통과 (앞 시계열부터 있는 것을 사용)
    "price_series": ["수출_메모리_kg당단가(3M)YoY", "KR_수출물가_플래시메모리YoY", "대만_메모리_월매출합(3M)YoY"],
    "price_peak_window": 6,
    "price_peak_min": 10.0,
    "price_drop": 0.15,
    "price_drop_min_pp": 5.0,
    # S3 재고 증가 전환
    "inv_series": "KR_반도체_출하재고갭",
    "inv_avg": 3,
    "inv_lookback": 12,
    # S4 금융 여건 악화: (지표, n개월 변화, 임계값)  변화 > 임계값 이면 악화
    "fin_rules": [("US_10년금리", 6, 0.25), ("US_하이일드스프레드", 3, 0.30), ("US_달러지수_광의YoY", 3, 2.0)],
    # 공통
    "release_lag": 1,
    "signal_memory": 3,     # 최근 n개월 안에 켜졌던 신호도 '켜짐'으로 인정 (신호마다 켜지는 시점이 달라서). 0 = 같은 달만
    "min_signals": 4,
    "episode_gap": 6,
    "path_before": 6,
    "path_after": 12,
}

SIGNAL_LABELS = {"S1": "P/E 저점", "S2": "가격 상승률 정점 통과", "S3": "재고 증가 전환", "S4": "금융 여건 악화"}


# =============================================================================
# 데이터
# =============================================================================
def _series_dict(long_df: pd.DataFrame) -> Dict[str, pd.Series]:
    d = long_df.copy()
    d["period_end"] = pd.to_datetime(d["period_end"]) + pd.offsets.MonthEnd(0)
    out = {}
    for n, g in d.groupby("name"):
        s = pd.Series(pd.to_numeric(g["value"], errors="coerce").values, index=pd.DatetimeIndex(g["period_end"]))
        s = s[~s.index.duplicated(keep="last")].sort_index().dropna()
        if len(s):
            out[n] = s
    return out


def _monthly(s: pd.Series, idx: pd.DatetimeIndex) -> pd.Series:
    return s.reindex(idx)


# =============================================================================
# 신호
# =============================================================================
def expanding_pctile(s: pd.Series, min_obs: int) -> pd.Series:
    """각 달 값이 그 달까지의 자료에서 몇 % 위치인지 (미래 정보 없음)"""
    vals = s.values
    out = np.full(len(vals), np.nan)
    hist: List[float] = []
    for i, v in enumerate(vals):
        if np.isfinite(v):
            hist.append(v)
            if len(hist) >= min_obs:
                h = np.asarray(hist)
                out[i] = (h <= v).mean() * 100
    return pd.Series(out, index=s.index)


def signal_price_peak(x: pd.Series, cfg: dict) -> pd.Series:
    w = cfg["price_peak_window"]
    peak = x.rolling(w, min_periods=2).max()
    peak_before = x.shift(1).rolling(w, min_periods=1).max()      # 이번 달 이전의 최근 정점
    drop_need = np.maximum(cfg["price_drop"] * peak_before.abs(), cfg["price_drop_min_pp"])
    passed = (peak_before >= cfg["price_peak_min"]) & (x <= peak_before - drop_need) & (peak_before >= peak)
    return passed.where(x.notna())


def signal_inventory(gap: pd.Series, cfg: dict) -> pd.Series:
    g = gap.rolling(cfg["inv_avg"], min_periods=cfg["inv_avg"]).mean()
    was_pos = g.shift(1).rolling(cfg["inv_lookback"], min_periods=1).max() > 0
    return ((g < 0) & was_pos).where(g.notna())


def signal_financial(S: Dict[str, pd.Series], idx: pd.DatetimeIndex, cfg: dict) -> pd.DataFrame:
    cols = {}
    for name, n, th in cfg["fin_rules"]:
        if name in S:
            s = _monthly(S[name], idx)
            cols[f"{name}_{n}M변화"] = (s - s.shift(n) > th).where(s.notna() & s.shift(n).notna())
    df = pd.DataFrame(cols, index=idx)
    if df.empty:
        return pd.DataFrame({"S4": pd.Series(np.nan, index=idx)})
    avail = df.notna().sum(axis=1)
    hits = df.fillna(False).astype(float).sum(axis=1)
    df["S4"] = (hits > avail / 2).where(avail > 0)
    return df


def build_signals(S: Dict[str, pd.Series], ticker: str, cfg: dict) -> pd.DataFrame:
    pb_name, pe_name = f"{ticker}_fwd_PB", f"{ticker}_fwd_PE"
    if pb_name not in S:
        raise KeyError(f"{pb_name} 없음")
    start = pd.Timestamp(cfg["since"]) + pd.offsets.MonthEnd(0)
    ends = [S[pb_name].index.max()]
    idx = pd.date_range(start, max(ends), freq=pd.offsets.MonthEnd())
    lag = int(cfg["release_lag"])
    out = pd.DataFrame(index=idx)
    out["PB"] = _monthly(S[pb_name], idx)
    out["PE"] = _monthly(S[pe_name], idx) if pe_name in S else np.nan
    px_name = f"{ticker}_주가"
    out["주가"] = _monthly(S[px_name], idx) if px_name in S else np.nan
    # S1 (종목 자료, 지연 없음)
    pe = out["PE"].where(out["PE"] > 0)
    out["PE_백분위"] = expanding_pctile(pe, cfg["pe_min_obs"])
    out["S1"] = (out["PE_백분위"] <= cfg["pe_pct"]).where(out["PE_백분위"].notna())
    # S2 (가격)
    pname = next((n for n in cfg["price_series"] if n in S), None)
    if pname:
        x = _monthly(S[pname], idx)
        out["가격지표"] = x
        out["S2"] = signal_price_peak(x, cfg).shift(lag)
    else:
        out["S2"] = np.nan
    out.attrs["price_series"] = pname
    # S3 (재고)
    gap = S.get(cfg["inv_series"])
    if gap is None and "KR_반도체_출하지수YoY" in S and "KR_반도체_재고지수YoY" in S:
        gap = (S["KR_반도체_출하지수YoY"] - S["KR_반도체_재고지수YoY"]).dropna()
    if gap is not None:
        g = _monthly(gap, idx)
        out["출하재고갭"] = g
        out["S3"] = signal_inventory(g, cfg).shift(lag)
    else:
        out["S3"] = np.nan
    # S4 (금융)
    fin = signal_financial(S, idx, cfg).shift(lag)
    for c in fin.columns:
        out[c] = fin[c]
    mem = int(cfg.get("signal_memory", 0))
    for k in ["S1", "S2", "S3", "S4"]:
        raw = out[k]
        out[f"{k}_당월"] = raw
        if mem > 0:
            on = raw.fillna(False).astype(float).rolling(mem + 1, min_periods=1).max()
            out[k] = on.where(raw.notna() | (on > 0))
    sig = out[["S1", "S2", "S3", "S4"]]
    out["신호수"] = sig.fillna(False).astype(float).sum(axis=1)
    out["판정가능"] = sig.notna().sum(axis=1)
    return out


def find_events(sig: pd.DataFrame, cfg: dict) -> List[pd.Timestamp]:
    on = (sig["신호수"] >= cfg["min_signals"]) & sig["PB"].notna()
    events, last = [], None
    for t in sig.index[on.values]:
        if last is None or (t.to_period("M") - last.to_period("M")).n > cfg["episode_gap"]:
            events.append(t)
        last = t
    return events


# =============================================================================
# 결과 계산
# =============================================================================
def _fwd_stats(s: pd.Series, t: pd.Timestamp, h: int) -> dict:
    """t 시점 대비 h개월 뒤 값, 구간 최저·최고 (변화율 %)"""
    v0 = s.get(t, np.nan)
    end_t = t + pd.offsets.MonthEnd(h)
    win = s[(s.index > t) & (s.index <= end_t)].dropna()
    complete = s.dropna().index.max() >= end_t if len(s.dropna()) else False
    if not np.isfinite(v0) or win.empty:
        return {"시작": v0, "끝": np.nan, "최저": np.nan, "최고": np.nan, "끝%": np.nan, "최저%": np.nan,
                "최고%": np.nan, "최저까지(개월)": np.nan, "완결": complete}
    v_end = s.get(end_t, np.nan) if complete else np.nan
    mn, mx = win.min(), win.max()
    return {"시작": v0, "끝": v_end, "최저": mn, "최고": mx,
            "끝%": (v_end / v0 - 1) * 100 if np.isfinite(v_end) else np.nan,
            "최저%": (mn / v0 - 1) * 100, "최고%": (mx / v0 - 1) * 100,
            "최저까지(개월)": (win.idxmin().to_period("M") - t.to_period("M")).n, "완결": complete}


def _zscore_at(s: pd.Series, t: pd.Timestamp) -> float:
    """t 시점까지 자료 기준 P/B 위치 (평균 대비 σ)"""
    h = s[s.index <= t].dropna()
    if len(h) < 24 or h.std() == 0:
        return np.nan
    return float((h.iloc[-1] - h.mean()) / h.std())


def event_outcomes(sig: pd.DataFrame, events: List[pd.Timestamp], ticker: str, cfg: dict) -> pd.DataFrame:
    rows = []
    for t in events:
        base = {"종목": ticker, "이벤트월": t.strftime("%Y-%m"), "신호수": int(sig.loc[t, "신호수"]),
                "켜진신호": ", ".join(SIGNAL_LABELS[k] for k in ["S1", "S2", "S3", "S4"] if sig.loc[t, k] == 1),
                "PB": sig.loc[t, "PB"], "PB_σ": _zscore_at(sig["PB"], t), "PE": sig.loc[t, "PE"]}
        for h in cfg["horizons"]:
            st = _fwd_stats(sig["PB"], t, h)
            base.update({f"PB_{h}M_끝%": st["끝%"], f"PB_{h}M_최저%": st["최저%"], f"PB_{h}M_최고%": st["최고%"],
                         f"PB_{h}M_최저배수": st["최저"], f"PB_{h}M_완결": st["완결"]})
            if sig["주가"].notna().any():
                sp = _fwd_stats(sig["주가"], t, h)
                base.update({f"주가_{h}M_끝%": sp["끝%"], f"주가_{h}M_최저%": sp["최저%"]})
        st12 = _fwd_stats(sig["PB"], t, max(cfg["horizons"]))
        base["PB_최저까지(개월)"] = st12["최저까지(개월)"]
        rows.append(base)
    return pd.DataFrame(rows)


def baseline_outcomes(sig: pd.DataFrame, ticker: str, cfg: dict) -> pd.DataFrame:
    """무조건부 기준선: 모든 달에서 같은 계산을 한 분포 (이벤트 결과가 평소와 다른지 비교용)"""
    rows = []
    valid = sig.index[sig["PB"].notna()]
    for h in cfg["horizons"]:
        vals = {"끝%": [], "최저%": [], "최고%": []}
        for t in valid:
            st = _fwd_stats(sig["PB"], t, h)
            if st["완결"] and np.isfinite(st["끝%"]):
                for k in vals:
                    vals[k].append(st[k])
        for k, v in vals.items():
            v = np.asarray(v)
            rows.append({"종목": ticker, "구간": f"{h}M", "항목": f"PB {k}", "표본": len(v),
                         "평균": v.mean() if len(v) else np.nan, "중앙값": np.median(v) if len(v) else np.nan,
                         "하위10%": np.percentile(v, 10) if len(v) else np.nan,
                         "상위10%": np.percentile(v, 90) if len(v) else np.nan})
    return pd.DataFrame(rows)


def summarize(outc: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    rows = []
    for tk, g in outc.groupby("종목"):
        for h in cfg["horizons"]:
            done = g[g[f"PB_{h}M_완결"] == True]   # noqa: E712
            for k in ["끝%", "최저%", "최고%"]:
                v = done[f"PB_{h}M_{k}"].dropna()
                rows.append({"종목": tk, "구간": f"{h}M", "항목": f"PB {k}", "이벤트수": len(v),
                             "평균": v.mean() if len(v) else np.nan, "중앙값": v.median() if len(v) else np.nan,
                             "최악": v.min() if len(v) else np.nan, "최선": v.max() if len(v) else np.nan})
    return pd.DataFrame(rows)


def scenario_now(sig_by: Dict[str, pd.DataFrame], summ: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """과거 이벤트 뒤 변화율을 현재 P/B 에 적용한 수준 (배)"""
    rows = []
    for tk, sig in sig_by.items():
        pb = sig["PB"].dropna()
        if pb.empty:
            continue
        cur, cur_t = pb.iloc[-1], pb.index[-1]
        for h in cfg["horizons"]:
            for k in ["최저%", "끝%"]:
                r = summ[(summ["종목"] == tk) & (summ["구간"] == f"{h}M") & (summ["항목"] == f"PB {k}")]
                if r.empty or not r["이벤트수"].iloc[0]:
                    continue
                r = r.iloc[0]
                rows.append({"종목": tk, "현재월": cur_t.strftime("%Y-%m"), "현재PB": cur, "구간": f"{h}M",
                             "기준": "구간 중 최저" if k == "최저%" else "구간 끝",
                             "중앙값 적용": cur * (1 + r["중앙값"] / 100), "최악 적용": cur * (1 + r["최악"] / 100),
                             "최선 적용": cur * (1 + r["최선"] / 100), "이벤트수": int(r["이벤트수"])})
    return pd.DataFrame(rows)


def aligned_paths(sig: pd.DataFrame, events: List[pd.Timestamp], cfg: dict) -> pd.DataFrame:
    """이벤트 월 = 100 으로 맞춘 P/B 경로 (월 오프셋 -before ~ +after)"""
    pb = sig["PB"]
    cols = {}
    for t in events:
        v0 = pb.get(t, np.nan)
        if not np.isfinite(v0):
            continue
        vals = {}
        for k in range(-cfg["path_before"], cfg["path_after"] + 1):
            tt = t + pd.offsets.MonthEnd(k) if k else t
            vals[k] = pb.get(tt, np.nan) / v0 * 100
        cols[t.strftime("%Y-%m")] = pd.Series(vals)
    return pd.DataFrame(cols)


def current_state(sig: pd.DataFrame, ticker: str) -> dict:
    last = sig.dropna(subset=["PB"]).index.max()
    r = sig.loc[last]
    def st(k):
        v = r[k]
        return "판정 불가" if pd.isna(v) else ("켜짐" if v == 1 else "꺼짐")
    return {"종목": ticker, "월": last.strftime("%Y-%m"), "PB": r["PB"], "PE": r["PE"],
            "PE_백분위": r.get("PE_백분위"), **{SIGNAL_LABELS[k]: st(k) for k in ["S1", "S2", "S3", "S4"]},
            "신호수": int(r["신호수"])}


def run_event_study(long_df: pd.DataFrame, **over) -> dict:
    cfg = {**DEFAULT_CFG, **over}
    S = _series_dict(long_df)
    sig_by, ev_by, outs, bases, paths, cur = {}, {}, [], [], {}, []
    for tk in cfg["tickers"]:
        try:
            sig = build_signals(S, tk, cfg)
        except KeyError as e:
            print(f"[event] {tk}: {e} -> 건너뜀")
            continue
        ev = find_events(sig, cfg)
        sig_by[tk], ev_by[tk] = sig, ev
        outs.append(event_outcomes(sig, ev, tk, cfg))
        bases.append(baseline_outcomes(sig, tk, cfg))
        paths[tk] = aligned_paths(sig, ev, cfg)
        cur.append(current_state(sig, tk))
    outc = pd.concat(outs, ignore_index=True) if outs else pd.DataFrame()
    summ = summarize(outc, cfg) if len(outc) else pd.DataFrame()
    return {"cfg": cfg, "signals": sig_by, "events": ev_by, "outcomes": outc, "summary": summ,
            "baseline": pd.concat(bases, ignore_index=True) if bases else pd.DataFrame(),
            "scenario": scenario_now(sig_by, summ, cfg) if len(summ) else pd.DataFrame(),
            "paths": paths, "current": pd.DataFrame(cur)}


def run_event_study_from_csv(series_csv, **over) -> dict:
    return run_event_study(pd.read_csv(series_csv), **over)


# =============================================================================
# 출력
# =============================================================================
def print_report(res: dict) -> None:
    cfg = res["cfg"]
    pd.set_option("display.width", 220)
    print(f"[조건] 신호 {cfg['min_signals']}개 이상 (최근 {cfg.get('signal_memory', 0)}개월 안 켜짐 인정) / P/E 백분위 <= {cfg['pe_pct']:g} / 가격 정점 창 {cfg['price_peak_window']}개월 "
          f"/ 재고 갭 {cfg['inv_avg']}M 평균 < 0 / 거시 신호 {cfg['release_lag']}개월 지연 반영")
    for tk, sig in res["signals"].items():
        print(f"  {tk}: 가격 신호 = {sig.attrs.get('price_series')}, 이벤트 {len(res['events'][tk])}개 "
              f"{[t.strftime('%Y-%m') for t in res['events'][tk]]}")
    print("\n[현재 신호 상태]")
    print(res["current"].round(2).to_string(index=False))
    if len(res["outcomes"]):
        cols = ["종목", "이벤트월", "켜진신호", "PB", "PB_σ", "PE"] + \
               [f"PB_{h}M_{k}" for h in cfg["horizons"] for k in ("끝%", "최저%")] + ["PB_최저까지(개월)"]
        print("\n[이벤트별 결과] (% = 이벤트 달 P/B 대비 변화율)")
        print(res["outcomes"][[c for c in cols if c in res["outcomes"]]].round(2).to_string(index=False))
        print("\n[구간 요약]")
        print(res["summary"].round(1).to_string(index=False))
        print("\n[비교 기준선: 아무 달에나 샀을 때]")
        print(res["baseline"].round(1).to_string(index=False))
        print("\n[현재 P/B 에 적용한 시나리오 (배)]")
        print(res["scenario"].round(2).to_string(index=False))
    else:
        print("\n조건을 만족한 과거 이벤트가 없습니다 -> min_signals=3 또는 pe_pct 를 완화해 보세요.")


def save_excel(res: dict, path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path) as xw:
        res["current"].to_excel(xw, sheet_name="현재신호", index=False)
        res["outcomes"].to_excel(xw, sheet_name="이벤트별", index=False)
        res["summary"].to_excel(xw, sheet_name="구간요약", index=False)
        res["baseline"].to_excel(xw, sheet_name="기준선", index=False)
        res["scenario"].to_excel(xw, sheet_name="현재적용", index=False)
        for tk, sig in res["signals"].items():
            sig.to_excel(xw, sheet_name=f"신호_{tk}"[:31])
            if len(res["paths"].get(tk, [])):
                res["paths"][tk].to_excel(xw, sheet_name=f"경로_{tk}"[:31])
    return path


def build_report_html(res: dict, out_path) -> Path:
    """P/B 와 이벤트 표시, 이벤트 정렬 경로, 표를 담은 HTML (Plotly CDN)"""
    NAVY, ORANGE, RED, GRAY = "#003876", "#F28C28", "#D64545", "#8C8C8C"
    pal = ["#1565C0", "#2E9E5B", "#7B5EA7", "#42A5F5", "#F28C28", "#8C6D1F", "#D64545"]
    specs, blocks = {}, []
    esc = html.escape
    cfg = res["cfg"]

    def tbl(df: pd.DataFrame, nd: int = 2) -> str:
        if df is None or df.empty:
            return "<p>없음</p>"
        d = df.copy()
        for c in d.columns:
            if d[c].dtype.kind == "f":
                d[c] = d[c].round(nd)
        head = "".join(f"<th>{esc(str(c))}</th>" for c in d.columns)
        body = "".join("<tr>" + "".join(f"<td>{esc('' if pd.isna(v) else str(v))}</td>" for v in r) + "</tr>"
                       for r in d.itertuples(index=False))
        return f"<div class='tbl'><table><tr>{head}</tr>{body}</table></div>"

    for tk, sig in res["signals"].items():
        pb = sig["PB"].dropna()
        ev = res["events"][tk]
        data = [{"type": "scatter", "mode": "lines", "x": [d.strftime("%Y-%m-%d") for d in pb.index],
                 "y": [round(float(v), 3) for v in pb.values], "name": f"{tk} fwd P/B", "line": {"color": NAVY}}]
        n = sig["신호수"].reindex(pb.index)
        data.append({"type": "bar", "x": [d.strftime("%Y-%m-%d") for d in n.index], "y": [float(v) for v in n.values],
                     "name": "켜진 신호 수 (우축)", "yaxis": "y2", "marker": {"color": "rgba(242,140,40,0.35)"}})
        if ev:
            data.append({"type": "scatter", "mode": "markers+text", "x": [t.strftime("%Y-%m-%d") for t in ev],
                         "y": [round(float(sig.loc[t, "PB"]), 3) for t in ev], "text": [t.strftime("%y.%m") for t in ev],
                         "textposition": "top center", "name": "이벤트", "marker": {"color": RED, "size": 11}})
        cid = f"c{len(specs)}"
        specs[cid] = {"data": data, "layout": {"height": 330, "margin": {"l": 50, "r": 50, "t": 10, "b": 30},
                      "yaxis": {"title": {"text": "배"}}, "yaxis2": {"overlaying": "y", "side": "right", "range": [0, 8],
                      "showgrid": False, "title": {"text": "신호 수"}}, "legend": {"orientation": "h", "y": -0.15},
                      "hovermode": "x unified"}}
        blocks.append(f"<div class='card'><h3>{esc(tk)} Forward P/B 와 정점 신호 이벤트</h3><div id='{cid}' class='chart'></div></div>")
        P = res["paths"].get(tk)
        if P is not None and len(P.columns):
            data = []
            for i, c in enumerate(P.columns):
                s = P[c]
                data.append({"type": "scatter", "mode": "lines+markers", "x": list(s.index), "y": [None if pd.isna(v) else round(float(v), 2) for v in s.values],
                             "name": c, "line": {"color": pal[i % len(pal)], "width": 1.8}, "marker": {"size": 4}})
            med = P.median(axis=1)
            data.append({"type": "scatter", "mode": "lines", "x": list(med.index), "y": [None if pd.isna(v) else round(float(v), 2) for v in med.values],
                         "name": "중앙값", "line": {"color": "#111", "width": 3, "dash": "dot"}})
            cid = f"c{len(specs)}"
            specs[cid] = {"data": data, "layout": {"height": 330, "margin": {"l": 50, "r": 20, "t": 10, "b": 40},
                          "xaxis": {"title": {"text": "이벤트 기준 개월 (0 = 이벤트 달)"}, "dtick": 3, "zeroline": True},
                          "yaxis": {"title": {"text": "이벤트 달 P/B = 100"}}, "legend": {"orientation": "h", "y": -0.25},
                          "shapes": [{"type": "line", "xref": "paper", "x0": 0, "x1": 1, "y0": 100, "y1": 100,
                                      "line": {"color": GRAY, "dash": "dash"}}]}}
            blocks.append(f"<div class='card'><h3>{esc(tk)} 이벤트 뒤 P/B 경로 (이벤트 달 = 100)</h3><div id='{cid}' class='chart'></div></div>")

    cond = (f"신호 {cfg['min_signals']}개 이상 (최근 {cfg.get('signal_memory', 0)}개월 안에 켜졌던 신호 인정), P/E 확장창 백분위 <= {cfg['pe_pct']:g}, 가격 증가율이 최근 {cfg['price_peak_window']}개월 정점 "
            f"(>= {cfg['price_peak_min']:g}%) 대비 {cfg['price_drop']:.0%} 이상 하락, 출하-재고 갭 {cfg['inv_avg']}개월 평균 < 0 "
            f"(최근 {cfg['inv_lookback']}개월 안에 양수였음), 금융 규칙 과반 악화 {[r[0] for r in cfg['fin_rules']]}, "
            f"거시 신호 {cfg['release_lag']}개월 지연 반영, 새 국면 간격 {cfg['episode_gap']}개월")
    css = ("body{font-family:'Malgun Gothic',sans-serif;background:#F4F6FA;color:#1d2433;margin:0}header{background:#003876;color:#fff;padding:18px 28px}"
           "main{padding:16px 28px;max-width:1500px;margin:auto}.card{background:#fff;border:1px solid #dde3ec;border-radius:8px;padding:12px;margin-bottom:14px}"
           "h2{color:#003876;font-size:17px;border-left:5px solid #1565C0;padding-left:8px}h3{font-size:14px;margin:0 0 6px}"
           ".grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}.tbl{overflow:auto;max-height:420px}"
           "table{border-collapse:collapse;font-size:12px;background:#fff}th,td{border-bottom:1px solid #e6eaf0;padding:4px 7px;text-align:right;white-space:nowrap}"
           "th{background:#eef2f8;position:sticky;top:0}.warn{background:#fff7e6;border:1px solid #f0d199;padding:10px 14px;border-radius:6px;font-size:13px;line-height:1.6}")
    n_ev = sum(len(v) for v in res["events"].values())
    doc = (f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><title>정점 신호 이벤트 스터디</title>"
           f"<script src='https://cdn.plot.ly/plotly-2.35.2.min.js'></script><style>{css}</style></head><body>"
           f"<header><h1 style='margin:0;font-size:22px'>정점 신호 조합 이벤트 스터디: 이후 Forward P/B</h1>"
           f"<div style='opacity:.85;font-size:13px;margin-top:4px'>생성 {pd.Timestamp.now():%Y-%m-%d %H:%M} | 이벤트 {n_ev}개</div></header><main>"
           f"<div class='warn'><b>조건</b>: {esc(cond)}<br><b>해석 주의</b>: 2010년 이후 메모리 사이클은 3~4번뿐이라 이벤트 수가 적습니다. "
           f"결과는 통계적 추정이 아니라 '과거에 이런 일이 있었다'는 사례 정리이고, 미래를 보장하지 않습니다. "
           f"P/B 변화에는 주가 변화와 예상 순자산(분모) 변화가 함께 들어 있습니다.</div>"
           f"<h2>현재 신호 상태</h2>{tbl(res['current'])}"
           f"<h2>차트</h2><div class='grid'>{''.join(blocks)}</div>"
           f"<h2>이벤트별 결과 (이벤트 달 P/B 대비 %)</h2>{tbl(res['outcomes'])}"
           f"<h2>구간 요약</h2>{tbl(res['summary'], 1)}"
           f"<h2>비교 기준선 (아무 달에나 시작했을 때)</h2>{tbl(res['baseline'], 1)}"
           f"<h2>현재 P/B 에 과거 변화율을 적용한 수준 (배)</h2>{tbl(res['scenario'])}"
           f"</main><script>const SPECS={json.dumps(specs, ensure_ascii=False)};"
           "window.addEventListener('load',()=>{for(const[id,s]of Object.entries(SPECS)){Plotly.newPlot(id,s.data,s.layout,{displaylogo:false,responsive:true});}});"
           "</script></body></html>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path
