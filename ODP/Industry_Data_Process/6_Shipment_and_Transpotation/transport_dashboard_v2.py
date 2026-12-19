# -*- coding: utf-8 -*-
"""
transport_dashboard_v2.py -- 운송 업황 대시보드 (v2, 2026-12-19)

v2 변경: 중고선가는 5년 선령 값만 한 차트에, 리세일·10년은 VLCC·케이프 선령 비교 차트로. KDCI 선형별 차트 추가

입력: transport_indicator_builder_v1 의 결과 dict (long, meta, log, log_detail, raw, manual) 또는 저장된 CSV
출력: HTML 1개 (Plotly CDN). 유통·항공·화장품 대시보드와 같은 틀 (빈 달 선 끊기, 이중축 없음)

  0. 종합         : 신호 카드, 자동 해석, 지표 히트맵 (최근 36개월 백분위)
  1. 택배         : ★택배 운송지수(서비스업생산 택배업), ★택배이용료(CPI·PPI), ★물동량, CJ대한통운 물량·단가
  2. 벌크         : 최근 1년 발틱 일별, ★BDI·★BCI 월평균, 전년비, KDCI vs BDI, ★철광석 운임(C3·C5)
  3. 컨테이너     : 최근 1년 주간 SCFI·KCCI·WCI, ★SCFI, ★미주 서안·동안 (SCFI·KCCI·WCI), 동안-서안 차이
  4. 선가·후판    : ★신조선가(탱커·벌커), ★중고선가, 중고/신조 비율, ★후판(PPI·협상가) vs 신조선가, 클락슨 지수
  5. 특수선       : 발틱 탱커(BDTI·BCTI), ★LNG 스팟 운임, ★VLCC TCE, ★VLGC 운임
  6. 거시         : 국제수지 화물운임 수입, 외항운송 PPI, 운송업 서비스업생산
  7. 선행성       : 운임·선가 -> 해운·조선 주가 (시차별 상관)
  8. 주가         : 택배, 해운, 조선, 철강
  9~11. 수동 입력 현황, 스냅샷, 수집 로그

차트 규칙: 한 차트에 y축 하나, 계열 2개 이상이면 범례, 빈 달은 선을 끊음 (분기·연간 값은 점 + 선),
           증감 막대는 파랑(+)/빨강(-). 단위가 다른 지표를 겹칠 때는 '기준 = 100' 으로 맞춘다.
Python 3.9, 코드에 이모지 없음.
"""
from __future__ import annotations

import datetime as _dt
import html
import json
import math
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"
NAVY = "#003876"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
POS, NEG = "#257de0", "#ec4647"
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"

SOURCE_FIX = {
    "kosis": "KOSIS_API_v10 의 산업별 서비스업생산지수(DT_1KC2020) 실행 (택배업·수상운송업 분류 포함).",
    "ecos": "KEYS['ECOS_API_KEY'] (택배이용료 CPI, 소화물운송·중후판·외항운송 PPI, 국제수지 화물운임은 ECOS 직접 조회).",
    "ship": "python shipping_freight_collector_v1.py 실행 (발틱·KCCI·선가·SCFI). 과거 KCCI 는 --csv 로 공공데이터포털 파일 적재.",
    "raw": "엔진 결과의 raw(원 주기 값)가 비어 있음 -> 수집기 실행 후 엔진 다시 실행.",
    "manual": "transport_manual_input_v1.csv 에 증권사 리포트 값을 옮겨 적기 (series 이름은 양식 그대로).",
    "price": "pip install finance-datareader",
    "calc": "구성 지표가 먼저 있어야 계산됨.",
    "overlap": "두 지표가 함께 있는 달이 24개월 이상이어야 함.",
}


class Missing(Exception):
    def __init__(self, src: str, what: str = ""):
        super().__init__(what)
        self.src, self.what = src, what


# =============================================================================
# 데이터
# =============================================================================
class Data:
    def __init__(self, long_df: pd.DataFrame, meta: pd.DataFrame, raw: Optional[pd.DataFrame] = None):
        d = long_df.copy()
        d["period_end"] = pd.to_datetime(d["period_end"])
        self.s: Dict[str, pd.Series] = {n: pd.Series(g["value"].astype(float).values,
                                                      index=pd.DatetimeIndex(g["period_end"])).sort_index()
                                        for n, g in d.groupby("name")}
        self.meta = meta.set_index("name") if len(meta) else pd.DataFrame()
        self.raw: Dict[str, pd.Series] = {}
        self.raw_name: Dict[str, str] = {}
        if raw is not None and len(raw):
            r = raw.copy()
            r["period_end"] = pd.to_datetime(r["period_end"])
            for sid, g in r.groupby("series_id"):
                self.raw[sid] = pd.Series(g["value"].astype(float).values, index=pd.DatetimeIndex(g["period_end"])).sort_index()
                self.raw_name[sid] = str(g["name"].iloc[-1]) if "name" in g else sid

    def get(self, name: str, src: str = "") -> pd.Series:
        s = self.s.get(name)
        if s is None or s.dropna().empty:
            raise Missing(src, name)
        return s.dropna()

    def opt(self, name: str) -> Optional[pd.Series]:
        s = self.s.get(name)
        return s.dropna() if s is not None and len(s.dropna()) else None

    def m(self, name: str, col: str, default=""):
        try:
            v = self.meta.loc[name, col]
            return default if pd.isna(v) else v
        except Exception:  # noqa: BLE001
            return default

    def star(self, name: str) -> bool:
        return bool(int(self.m(name, "star", 0) or 0))

    def names(self, prefix: str, base_only: bool = True) -> List[str]:
        out = [n for n in self.s if n.startswith(prefix)]
        if base_only:
            out = [n for n in out if not n.endswith(("YoY", "MoM", ")", "_전년차", "_전기차"))]
        return sorted(out)


def _x(s: pd.Series) -> List[str]:
    return [d.strftime("%Y-%m-%d") for d in s.index]


def _y(s: pd.Series) -> List[Optional[float]]:
    return [None if (v is None or not np.isfinite(v)) else round(float(v), 4) for v in s.values]


def _since(s: pd.Series, since: str) -> pd.Series:
    return s[s.index >= pd.Timestamp(since)]


def _pctile(s: pd.Series, since: str = "2010-01-01") -> float:
    h = s[s.index >= pd.Timestamp(since)].dropna()
    return float((h <= h.iloc[-1]).mean() * 100) if len(h) else float("nan")


def _fmt(v, unit: str = "") -> str:
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return "-"
    a = abs(v)
    if unit in ("%", "%p"):
        return f"{v:+.1f}{unit}"
    txt = f"{v:,.0f}" if a >= 1000 else (f"{v:,.1f}" if a >= 100 else f"{v:,.2f}")
    return txt + (" " + unit if unit else "")


def star_title(D: Data, name: str, title: str) -> str:
    return ("★ " if D.star(name) else "") + title


def _sparse(s: pd.Series) -> bool:
    if len(s) < 3:
        return True
    gaps = pd.Series(s.index).diff().dt.days.dropna()
    return bool(gaps.median() > 45)


def _monthly(s: pd.Series) -> pd.Series:
    """월말 날짜 계열이면 빈 달을 NaN 으로 채운다 (Plotly 는 NaN 에서 선을 끊는다)."""
    if len(s) < 2 or not isinstance(s.index, pd.DatetimeIndex) or not s.index.is_month_end.all() or _sparse(s):
        return s
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s.reindex(pd.date_range(s.index.min(), s.index.max(), freq=pd.offsets.MonthEnd()))


def line(s: pd.Series, name: str, color: str, dash: Optional[str] = None, width: float = 2.0, **kw) -> dict:
    sparse = _sparse(s.dropna())
    s = _monthly(s)
    t = {"type": "scatter", "mode": "lines+markers" if sparse else "lines", "x": _x(s), "y": _y(s), "name": name,
         "line": {"color": color, "width": width}, "hovertemplate": "%{y:,.2f}<extra>" + name + "</extra>"}
    if sparse:
        t["marker"] = {"size": 6, "color": color}
    else:   # 앞뒤가 비어 선으로 안 보이는 외딴 점은 점으로 표시
        v = pd.Series(s.values, dtype="float64")
        iso = v.notna() & v.shift(1).isna() & v.shift(-1).isna()
        if iso.any():
            t["mode"] = "lines+markers"
            t["marker"] = {"size": [6 if x else 0 for x in iso], "color": color}
    if dash:
        t["line"]["dash"] = dash
    t.update(kw)
    return t


def bar(s: pd.Series, name: str, color=None, **kw) -> dict:
    if color is None:
        color = [POS if (v is not None and v >= 0) else NEG for v in _y(s)]
    t = {"type": "bar", "x": _x(s), "y": _y(s), "name": name, "marker": {"color": color, "line": {"width": 0}},
         "hovertemplate": "%{y:,.2f}<extra>" + name + "</extra>"}
    t.update(kw)
    return t


def layout(height: int = 320, ytitle: str = "", zero: bool = False, barmode: Optional[str] = None,
           legend: bool = True, xdate: bool = True, ylog: bool = False) -> dict:
    lay = {"height": height, "margin": {"l": 56, "r": 16, "t": 10, "b": 34}, "bargap": 0.15,
           "hovermode": "x unified" if xdate else "closest",
           "font": {"family": "Malgun Gothic, Apple SD Gothic Neo, system-ui, sans-serif", "size": 11, "color": INK},
           "plot_bgcolor": "#fff", "paper_bgcolor": "#fff", "showlegend": legend,
           "legend": {"orientation": "h", "y": -0.18, "font": {"size": 11, "color": INK2}},
           "xaxis": {"gridcolor": GRID, "linecolor": AXIS, "tickfont": {"color": INK2}},
           "yaxis": {"gridcolor": GRID, "tickfont": {"color": INK2}, "title": {"text": ytitle, "font": {"size": 10, "color": INK2}},
                     "zeroline": zero, "zerolinecolor": AXIS, "zerolinewidth": 1.2}}
    if xdate:
        lay["xaxis"]["type"] = "date"
    if ylog:
        lay["yaxis"]["type"] = "log"
    if barmode:
        lay["barmode"] = barmode
    return lay


def hline(lay: dict, y: float, color: str = AXIS, dash: str = "dash") -> dict:
    lay.setdefault("shapes", []).append({"type": "line", "xref": "paper", "x0": 0, "x1": 1, "y0": y, "y1": y,
                                         "line": {"color": color, "dash": dash, "width": 1}})
    return lay


def multi_lines(D: Data, items: Sequence[Tuple[str, str]], src: str, since: str, ytitle: str = "",
                zero: bool = False, ylog: bool = False, height: int = 320, rebase: Optional[str] = None) -> dict:
    """rebase='2020' 이면 그 해 평균 = 100 (단위가 다른 지표를 같은 축에)."""
    data = []
    for i, (nm, lab) in enumerate(items):
        s = D.opt(nm)
        if s is None:
            continue
        if rebase:
            b = s[s.index.year == int(rebase)].mean()
            if not np.isfinite(b) or b == 0:
                b = s.iloc[0]
            s = s / b * 100
        s = _since(s, since)
        if s.empty:
            continue
        data.append(line(s, lab, SERIES[i % len(SERIES)]))
    if not data:
        raise Missing(src, ", ".join(x[0] for x in items))
    lay = layout(height, ytitle, zero=zero, legend=len(items) > 1, ylog=ylog)
    if rebase:
        hline(lay, 100)
    return {"data": data, "layout": lay}


def level_and_change(D: Data, nm: str, src: str, since: str, unit: str, label: str, chg: str = "YoY",
                     chg_label: str = "전년비") -> Tuple[dict, dict]:
    s = _since(D.get(nm, src), since)
    y = D.opt(nm + chg)
    a = {"data": [line(s, label, SERIES[0], width=2.2)], "layout": layout(280, unit, legend=False),
         "note": f"최신 {s.index[-1]:%Y-%m}: {_fmt(s.iloc[-1], unit)} (2010년 이후 백분위 {_pctile(D.get(nm)):.0f})"}
    if y is None:
        raise Missing(src, nm + chg)
    y = _since(y, since)
    b = {"data": [bar(y, chg_label)], "layout": layout(280, "%", zero=True, legend=False),
         "note": f"최신 {y.index[-1]:%Y-%m}: {y.iloc[-1]:+.1f}%. 파랑 = 증가, 빨강 = 감소."}
    return a, b


def c_raw(D: Data, items: Sequence[Tuple[str, str]], months: int = 12, rebase: bool = False, ytitle: str = "",
          note: str = "") -> dict:
    """원 주기(일별·주간) 최근 n개월. rebase=True 면 구간 첫 값 = 100."""
    data = []
    start = pd.Timestamp.today() - pd.DateOffset(months=months)
    ends = []
    for i, (sid, lab) in enumerate(items):
        s = D.raw.get(sid)
        if s is None or s.empty:
            continue
        s = s[s.index >= start]
        if s.empty:
            continue
        if rebase:
            s = s / s.iloc[0] * 100
        ends.append((lab, s))
        t = {"type": "scatter", "mode": "lines", "x": _x(s), "y": _y(s), "name": lab,
             "line": {"color": SERIES[i % len(SERIES)], "width": 1.8}, "hovertemplate": "%{y:,.1f}<extra>" + lab + "</extra>"}
        data.append(t)
    if not data:
        raise Missing("raw", ", ".join(x[0] for x in items))
    lay = layout(300, ytitle or ("구간 첫 값 = 100" if rebase else ""), legend=len(items) > 1)
    if rebase:
        hline(lay, 100)
    last = ", ".join(f"{lab} {s.iloc[-1]:,.0f} ({s.index[-1]:%m-%d})" for lab, s in ends)
    return {"data": data, "layout": lay, "note": (note + " " if note else "") + f"최신: {last}."}


def c_bar_level(D: Data, nm: str, src: str, label: str, unit: str, since: str = "2010-01-01") -> dict:
    s = _since(D.get(nm, src), since)
    y = D.opt(nm + "YoY")
    note = f"최신 {s.index[-1]:%Y-%m}: {_fmt(s.iloc[-1], unit)}"
    if y is not None:
        note += f", 전년비 {y.iloc[-1]:+.1f}%"
    return {"data": [bar(s, label, SERIES[0])], "layout": layout(280, unit, legend=False), "note": note + "."}


def xcorr(lead: pd.Series, target: pd.Series, max_lag: int = 12, since: str = "2012-01-01") -> pd.Series:
    target = target[target.index >= pd.Timestamp(since)]
    out = {}
    for k in range(0, max_lag + 1):
        sh = lead.copy()
        sh.index = sh.index + pd.offsets.MonthEnd(k)
        j = pd.concat([sh, target], axis=1, join="inner").dropna()
        out[k] = j.iloc[:, 0].corr(j.iloc[:, 1]) if len(j) >= 24 else np.nan
    return pd.Series(out)


def c_leadlag(D: Data, lead_nm: str, lead_lab: str, tgt_nm: str, tgt_lab: str, src: str, since: str) -> dict:
    lead, tgt = D.opt(lead_nm), D.opt(tgt_nm)
    if lead is None or tgt is None:
        raise Missing(src if lead is None else "price", f"{lead_nm} / {tgt_nm}")
    cc = xcorr(lead, tgt)
    if cc.dropna().empty:
        raise Missing("overlap", f"{lead_nm} / {tgt_nm}: 겹치는 기간 24개월 미만")
    k = int(cc.abs().idxmax())
    r = float(cc.loc[k])
    sh = lead.copy()
    sh.index = sh.index + pd.offsets.MonthEnd(k)
    n_obs = len(pd.concat([sh, tgt[tgt.index >= "2012-01-01"]], axis=1, join="inner").dropna())
    z = lambda s: (s - s.mean()) / s.std()
    data = [line(z(_since(tgt, since)), tgt_lab, SERIES[0], width=2.2),
            line(z(_since(sh, since)), f"{lead_lab} ({k}개월 앞당김)", SERIES[1]),
            {"type": "bar", "x": list(cc.index), "y": _y(cc), "xaxis": "x2", "yaxis": "y2", "name": "시차별 상관",
             "marker": {"color": [SERIES[1] if i == k else "#cfd6e2" for i in cc.index]}, "showlegend": False,
             "hovertemplate": "%{x}개월 선행: r=%{y:.2f}<extra></extra>"}]
    lay = layout(320, "표준화 값 (z)", zero=True)
    lay["xaxis"]["domain"] = [0, 0.64]
    lay["xaxis2"] = {"domain": [0.76, 1], "anchor": "y2", "title": {"text": "선행 개월", "font": {"size": 10}},
                     "dtick": 3, "tickfont": {"color": INK2}}
    lay["yaxis2"] = {"domain": [0, 0.92], "anchor": "x2", "range": [-1, 1], "zeroline": True, "zerolinecolor": AXIS,
                     "tickfont": {"color": INK2}}
    lay["annotations"] = [{"xref": "paper", "yref": "paper", "x": 0.88, "y": 1.0, "text": "시차별 상관계수",
                           "showarrow": False, "font": {"size": 11, "color": INK2}}]
    return {"data": data, "layout": lay, "k": k, "r": r, "n": n_obs,
            "note": f"최대 상관 시차 {k}개월, r = {r:+.2f} (2012년 이후, 표본 {n_obs}개월). 해운은 2020~2022 운임 폭등 구간이 "
                    f"상관을 크게 좌우하므로 참고용. 왼쪽은 두 지표를 각각 표준화해 겹친 것."}


def c_stocks(D: Data, items: Sequence[Tuple[str, str]], since: str = "2016-01-01") -> dict:
    data = []
    for i, (nm, lab) in enumerate(items):
        s = D.opt(nm)
        if s is None:
            continue
        b = s[(s.index >= "2019-01-01") & (s.index <= "2019-12-31")].mean()
        if not np.isfinite(b) or b <= 0:
            b = s.iloc[0]
        data.append(line(_since(s / b * 100, since), lab, SERIES[i % len(SERIES)]))
    if not data:
        raise Missing("price", "주가")
    return {"data": data, "layout": layout(340, "2019 평균 = 100 (로그축)", ylog=True),
            "note": "월말 종가. 2019년 이후 상장 종목은 첫 달 = 100."}


def c_heatmap(D: Data, rows_spec, months: int = 36) -> dict:
    rows, labels, texts = [], [], []
    ends = [D.s[n].dropna().index.max() for n, _, _ in rows_spec if D.opt(n) is not None]
    if len(ends) < 3:
        raise Missing("ship", "히트맵 지표 3개 미만")
    end = sorted(ends)[len(ends) // 2]
    cols = pd.date_range(end - pd.offsets.MonthEnd(months - 1), end, freq=pd.offsets.MonthEnd())
    for nm, lab, sign in rows_spec:
        s = D.opt(nm)
        if s is None:
            continue
        h = s[s.index >= pd.Timestamp("2010-01-01")]
        pct = h.rank(pct=True) * 100
        pct = 100 - pct if sign < 0 else pct
        if not any(c in pct.index for c in cols):
            continue
        rows.append([None if pd.isna(pct.get(c)) else round(float(pct.get(c)), 1) for c in cols])
        texts.append([("-" if pd.isna(h.get(c)) else f"{lab}<br>{c:%Y-%m}: {h.get(c):,.1f} {D.m(nm, 'unit')}"
                       f"<br>백분위 {pct.get(c):.0f}") for c in cols])
        labels.append(lab)
    if len(rows) < 3:
        raise Missing("ship", "최근 36개월에 값이 있는 지표 3개 미만")
    data = [{"type": "heatmap", "z": rows[::-1], "x": [c.strftime("%Y-%m") for c in cols], "y": labels[::-1],
             "text": texts[::-1], "hoverinfo": "text", "zmin": 0, "zmax": 100,
             "colorscale": [[0, "#ec4647"], [0.5, "#efefef"], [1, "#257de0"]],
             "colorbar": {"title": {"text": "백분위"}, "thickness": 10}, "xgap": 2, "ygap": 2}]
    lay = layout(max(300, 24 * len(rows) + 70), legend=False, xdate=False)
    lay["margin"]["l"] = 200
    lay["xaxis"] = {"type": "category", "tickangle": -45, "nticks": 18, "tickfont": {"color": INK2}}
    return {"data": data, "layout": lay,
            "note": "각 칸 = 그 달 값의 2010년 이후(자료 시작 이후) 백분위. 파랑일수록 높음(운임·선가 강세). 빈 칸 = 자료 없음."}


# =============================================================================
# 운송 전용: 신호·해석
# =============================================================================
SIGNALS = [  # (라벨, 지표, 단위, 종류, ★)   pos = 전년비 + 이면 우호, lvl = 백분위 60 이상 우호 / 40 이하 부진
    ("택배 운송지수 3M YoY", "택배업_서비스업생산지수(3M)YoY", "%", "pos", 1),
    ("택배이용료 CPI YoY", "택배이용료_CPIYoY", "%", "pos", 1),
    ("택배 기업단가 PPI YoY", "소화물운송_PPIYoY", "%", "pos", 1),
    ("BDI", "BDI", "pt", "lvl", 1),
    ("BDI YoY", "BDIYoY", "%", "pos", 1),
    ("BCI (케이프)", "BCI_케이프", "pt", "lvl", 1),
    ("철광석 운임 C5", "철광석운임_C5", "USD/t", "lvl", 1),
    ("SCFI", "SCFI", "pt", "lvl", 1),
    ("SCFI YoY", "SCFIYoY", "%", "pos", 1),
    ("KCCI 미주 서안", "KCCI_미주서안", "USD/FEU", "lvl", 1),
    ("KCCI 미주 동안", "KCCI_미주동안", "USD/FEU", "lvl", 1),
    ("신조선가 VLCC YoY", "신조선가_VLCC_320KYoY", "%", "pos", 1),
    ("중고/신조 비율 VLCC", "중고신조비율_VLCC", "%", "lvl", 1),
    ("중후판 PPI YoY", "중후판_PPIYoY", "%", "cost", 1),
    ("LNG 운임 (대서양)", "LNG운임_대서양", "USD/day", "lvl", 1),
    ("VLCC TCE", "VLCC운임_TCE", "USD/day", "lvl", 1),
    ("VLGC 운임", "VLGC운임_BLPG1", "USD/t", "lvl", 1),
    ("BDTI (원유 탱커)", "BDTI_원유탱커", "pt", "lvl", 0),
    ("화물운임수입 3M YoY", "화물운임수입_국제수지(3M)YoY", "%", "pos", 0),
]
HEATMAP_ROWS = [
    ("택배업_서비스업생산지수(3M)YoY", "★ 택배 운송지수 3M YoY", 1), ("택배이용료_CPIYoY", "★ 택배이용료 YoY", 1),
    ("BDI", "★ BDI", 1), ("BCI_케이프", "★ BCI", 1), ("BPI_파나막스", "BPI", 1), ("KDCI", "KDCI", 1),
    ("SCFI", "★ SCFI", 1), ("KCCI", "KCCI", 1), ("KCCI_미주서안", "★ KCCI 미주 서안", 1), ("KCCI_미주동안", "★ KCCI 미주 동안", 1),
    ("WCI_종합", "Drewry WCI", 1), ("신조선가_VLCC_320K", "★ 신조선가 VLCC", 1), ("중고신조비율_VLCC", "중고/신조 VLCC", 1),
    ("클락슨_신조선가지수", "★ 클락슨 신조선가", 1), ("중후판_PPI", "★ 중후판 PPI", 1), ("BDTI_원유탱커", "BDTI", 1),
    ("LNG운임_대서양", "★ LNG 운임", 1), ("화물운임수입_국제수지", "화물운임 수입", 1),
]
GUIDE = ("지표상회 5.운송: (1) 택배 = 운송지수·물동량·이용료, (2) 운임지수 = 벌크(BDI·BCI·철광석)와 컨테이너(SCFI·미주 서안·동안), "
         "(3) 신조선가·중고선가(벌크·유조·컨테이너선)와 후판 가격, (4) 기타 운임 = LNG·VLCC·VLGC. "
         "자동 수집: 택배 지수·단가(통계청·한국은행), 발틱(동방재부), KCCI·신조/중고선가(해진공), SCFI 종합(상하이), WCI(Drewry). "
         "수동 입력: 물동량, 철광석 운임, SCFI 항로, 클락슨 지수, 후판 협상가, LNG·VLCC·VLGC 운임.")


def _signal(D: Data, label: str, name: str, unit: str, kind: str, star: int,
            ref_end: Optional[pd.Timestamp] = None) -> dict:
    lab = ("★ " if star else "") + label
    s = D.opt(name)
    if s is None:
        return {"label": lab, "missing": True}
    last = float(s.iloc[-1])
    prev = float(s.iloc[-4]) if len(s) > 3 else float("nan")
    pct = _pctile(s)
    stale = ref_end is not None and s.index[-1] < ref_end - pd.DateOffset(months=6)
    if kind == "pos":
        state = "good" if last > 0 else "bad"
        trend = f"3개월 전 {_fmt(prev, unit)} -> {'가속' if last > prev else '둔화'}" if not math.isnan(prev) else ""
    elif kind == "cost":
        state = "warn" if last > 5 else ("good" if last <= 0 else "neutral")
        trend = "후판 가격 상승 = 조선사 원가 부담, 철강사엔 우호"
    else:
        state = "good" if pct >= 60 else ("bad" if pct <= 40 else "neutral")
        chg = (last / prev - 1) * 100 if prev and not math.isnan(prev) and prev > 0 else float("nan")
        trend = (f"3개월 전 대비 {chg:+.1f}%" if not math.isnan(chg) else "") + " | 백분위로 판정"
    if stale:
        state, trend = "neutral", trend + " | 오래된 값 (수동 입력 갱신 필요)"
    return {"label": lab, "missing": False, "value": _fmt(last, unit), "date": s.index[-1].strftime("%Y-%m"),
            "pct": pct, "state": state, "trend": trend}


def diagnosis(D: Data, extras: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []

    def last(nm, fmt="{:+.1f}%"):
        s = D.opt(nm)
        return None if s is None else (fmt.format(s.iloc[-1]), s.index[-1], _pctile(s))

    parts = []
    for nm, lab, f in [("택배업_서비스업생산지수(3M)YoY", "운송지수 3M YoY", "{:+.1f}%"), ("택배이용료_CPIYoY", "이용료(CPI) YoY", "{:+.1f}%"),
                       ("소화물운송_PPIYoY", "기업단가(PPI) YoY", "{:+.1f}%"), ("CJ대한통운_택배물량YoY", "CJ 물량 YoY", "{:+.1f}%")]:
        v = last(nm, f)
        if v:
            parts.append(f"{lab} {v[0]} ({v[1]:%Y-%m})")
    if parts:
        out.append(("택배", ", ".join(parts) + ". 물량은 늘고 단가가 오르면 택배사 이익 확대."))
    parts = []
    for nm, lab in [("BDI", "BDI"), ("BCI_케이프", "BCI"), ("KDCI", "KDCI")]:
        v = last(nm, "{:,.0f}")
        if v:
            parts.append(f"{lab} {v[0]} (백분위 {v[2]:.0f})")
    v = last("BDIYoY")
    if parts:
        out.append(("벌크", ", ".join(parts) + (f", BDI 전년비 {v[0]} ({v[1]:%Y-%m})" if v else "") +
                    ". 케이프(BCI)는 철광석·석탄, 중국 철강 생산과 함께 움직인다."))
    parts = []
    for nm, lab in [("SCFI", "SCFI"), ("KCCI", "KCCI")]:
        v = last(nm, "{:,.0f}")
        if v:
            parts.append(f"{lab} {v[0]} ({v[1]:%Y-%m}, 백분위 {v[2]:.0f})")
    for nm, lab in [("KCCI_미주서안", "부산발 미주 서안"), ("KCCI_미주동안", "부산발 미주 동안")]:
        v = last(nm, "{:,.0f}")
        if v:
            parts.append(f"{lab} {v[0]} USD/FEU")
    if parts:
        out.append(("컨테이너", ", ".join(parts) + "."))
    parts = []
    for nm, lab in [("신조선가_VLCC_320K", "VLCC 신조"), ("클락슨_신조선가지수", "클락슨 신조선가지수"),
                    ("중고신조비율_VLCC", "VLCC 중고/신조")]:
        v = last(nm, "{:,.1f}")
        if v:
            parts.append(f"{lab} {v[0]} ({v[1]:%Y-%m})")
    v = last("중후판_PPIYoY")
    if v:
        parts.append(f"중후판 PPI 전년비 {v[0]}")
    if parts:
        out.append(("선가·후판", ", ".join(parts) + ". 신조선가가 후판 가격보다 빨리 오르면 조선사 마진 개선."))
    parts = []
    for nm, lab in [("LNG운임_대서양", "LNG 대서양"), ("VLCC운임_TCE", "VLCC TCE"), ("VLGC운임_BLPG1", "VLGC"),
                    ("BDTI_원유탱커", "BDTI")]:
        v = last(nm, "{:,.0f}")
        if v:
            parts.append(f"{lab} {v[0]} ({v[1]:%Y-%m})")
    if parts:
        out.append(("특수선", ", ".join(parts) + "."))
    out.extend(extras)
    return out


# =============================================================================
# HTML (유통 대시보드와 같은 스타일)
# =============================================================================
CSS = """
*{box-sizing:border-box} body{margin:0;font-family:'Malgun Gothic','Apple SD Gothic Neo','Noto Sans KR',system-ui,sans-serif;background:#f9f9f9;color:#191919}
header{background:#003876;color:#fff;padding:22px 32px} header h1{margin:0;font-size:24px} header .sub{opacity:.85;font-size:13px;margin-top:6px}
nav{background:#fff;border-bottom:1px solid #e7e7e7;padding:8px 32px;position:sticky;top:0;z-index:5;font-size:13px}
nav a{color:#1565C0;text-decoration:none;margin-right:14px;white-space:nowrap}
main{padding:18px 32px 60px;max-width:1560px;margin:0 auto}
section{margin-top:26px} h2{font-size:19px;color:#003876;margin:0 0 4px;border-left:5px solid #1565C0;padding-left:10px}
.desc{color:#666;font-size:13px;margin:0 0 12px 15px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px} @media(max-width:1050px){.grid{grid-template-columns:1fr}}
.card{background:#fff;border:1px solid rgba(11,11,11,.10);border-radius:8px;padding:12px 14px} .card.wide{grid-column:1 / -1}
.card h3{font-size:14px;margin:0 0 2px}
.card .note{font-size:12px;color:#4d5768;margin:4px 0 0;line-height:1.5;border-top:1px dashed #e7e7e7;padding-top:6px}
.missing{padding:22px 16px;color:#a33;font-size:12.5px;background:#fbf3f3;border-radius:6px;line-height:1.6}
.sig{display:grid;grid-template-columns:repeat(auto-fill,minmax(205px,1fr));gap:10px}
.s{background:#fff;border:1px solid rgba(11,11,11,.10);border-left:5px solid #c2c2c2;border-radius:6px;padding:8px 11px}
.s.good{border-left-color:#0aac23}.s.bad{border-left-color:#dc3c3d}.s.warn{border-left-color:#fbb315}.s.na{opacity:.5}
.s .l{font-size:12px;color:#666}.s .v{font-size:19px;font-weight:700;margin:2px 0}.s .t{font-size:11.5px;color:#666}
.s .st{font-size:11px;font-weight:600;margin-left:6px}
.bar{height:5px;background:#e7e7e7;border-radius:3px;margin-top:5px;position:relative}.bar i{position:absolute;top:-3px;width:3px;height:11px;background:#003876}
.score{display:flex;gap:10px;margin:6px 0 12px}.pill{padding:5px 12px;border-radius:14px;font-size:13px;font-weight:600}
.pill.g{background:#e3f4ea;color:#006c10}.pill.b{background:#fbe6e6;color:#a33}.pill.n{background:#eceff4;color:#666}
ul.dx{background:#fff;border:1px solid rgba(11,11,11,.10);border-radius:8px;padding:12px 18px 12px 34px;margin:0;font-size:13.5px;line-height:1.8} ul.dx b{color:#003876}
.guide{background:#eef2f8;border-radius:8px;padding:10px 16px;font-size:13px;line-height:1.7;margin:0 0 12px;color:#333}
table{border-collapse:collapse;width:100%;background:#fff;font-size:12.5px;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid #e7e7e7;padding:5px 8px;text-align:right} th{background:#eef2f8;position:sticky;top:0;z-index:1} td.l,th.l{text-align:left}
.tbl{max-height:560px;overflow:auto;border:1px solid rgba(11,11,11,.10);border-radius:8px}
footer{color:#8a93a5;font-size:12px;text-align:center;padding:20px}
"""

JS = """
window.addEventListener('load', ()=>{
  if(typeof Plotly==='undefined'){document.querySelectorAll('.chart').forEach(e=>{e.innerHTML='<div class=missing>Plotly 를 불러오지 못했습니다 (인터넷 연결 필요)</div>'});return;}
  for(const [id,s] of Object.entries(SPECS)){ Plotly.newPlot(id, s.data, s.layout, {displaylogo:false,responsive:true,displayModeBar:false}); }
});
"""


def _reason(log: pd.DataFrame, detail: pd.DataFrame, src: str) -> str:
    msg = ""
    if detail is not None and len(detail) and "source" in detail:
        bad = detail[(detail["source"] == src) & (~detail["status"].isin(["ok"]))]
        if len(bad):
            msg = "; ".join(f"{r['name']}: {r['note']}" for _, r in bad.head(2).iterrows())
    if src == "overlap":
        return "[선행성] 지표는 있으나 겹치는 기간이 짧음"
    return f"[{src}] {msg or '이 차트에 필요한 지표가 없음'}"


def build_dashboard(result: Dict[str, pd.DataFrame], out_path, title: str = "운송 업황 대시보드",
                    since: str = "2015-01-01") -> Path:
    D = Data(result["long"], result["meta"], result.get("raw"))
    log = result.get("log", pd.DataFrame())
    detail = result.get("log_detail", pd.DataFrame())
    specs: Dict[str, dict] = {}
    esc = html.escape
    counter = [0]
    extras: List[Tuple[str, str]] = []

    def card(title_: str, fn, src: str, wide: bool = False, extra_key: Optional[str] = None) -> str:
        counter[0] += 1
        cid = f"ch{counter[0]}"
        try:
            sp = fn()
            specs[cid] = {"data": sp["data"], "layout": sp["layout"]}
            body, note = f'<div id="{cid}" class="chart"></div>', sp.get("note", "")
            if extra_key and sp.get("k") is not None:
                extras.append(("선행성", f"{extra_key}: 최대 상관 {sp['k']}개월 선행, r={sp['r']:+.2f} (표본 {sp['n']}개월)."))
        except Missing as e:
            s_ = e.src or src
            body = (f'<div class="missing"><b>데이터 없음</b> {esc(_reason(log, detail, s_))}<br>'
                    f'필요 지표: {esc(e.what[:160])}<br>해결: {esc(SOURCE_FIX.get(s_, ""))}</div>')
            note = ""
        except Exception as e:  # noqa: BLE001
            body, note = f'<div class="missing"><b>차트 생성 오류</b> {esc(type(e).__name__)}: {esc(str(e))}</div>', ""
        return (f'<div class="card{" wide" if wide else ""}"><h3>{esc(title_)}</h3>{body}'
                + (f'<p class="note">{esc(note)}</p>' if note else "") + "</div>")

    def section(sid: str, ttl: str, desc: str, cards: List[str], guide: str = "") -> str:
        return (f'<section id="{sid}"><h2>{esc(ttl)}</h2><p class="desc">{esc(desc)}</p>'
                + (f'<div class="guide">{esc(guide)}</div>' if guide else "")
                + f'<div class="grid">{"".join(cards)}</div></section>')

    def pair(nm: str, src: str, unit: str, lab: str, chg: str = "YoY", chg_label: str = "전년비", since_=None) -> List[str]:
        try:
            a, b = level_and_change(D, nm, src, since_ or since, unit, lab, chg, chg_label)
            fa, fb = (lambda: a), (lambda: b)
        except Missing as e:
            err = e

            def fa():
                raise err
            fb = fa
        return [card(star_title(D, nm, lab), fa, src), card(star_title(D, nm, f"{lab} {chg_label}"), fb, src)]

    def ml(items, src, ytitle, note, zero=False, ylog=False, since_=None, rebase=None, ref=None):
        def f():
            sp = multi_lines(D, items, src, since_ or since, ytitle, zero=zero, ylog=ylog, rebase=rebase)
            if ref is not None:
                hline(sp["layout"], ref)
            last = [(lab, D.opt(n)) for n, lab in items if D.opt(n) is not None]
            sp["note"] = note + (" 최신: " + ", ".join(f"{lab} {_fmt(float(s.iloc[-1]))} ({s.index[-1]:%Y-%m})"
                                                      for lab, s in last[:5]) + "." if last and not rebase else "")
            return sp
        return f

    S = []
    # ---- 1. 택배
    S.append(section("s1", "1. 택배 (표 1행)", "운송지수 = 통계청 서비스업생산지수 택배업(불변). 이용료 = 소비자물가 택배이용료와 생산자물가 "
                     "소화물전문운송(기업 간 단가). 물동량·CJ대한통운 물량·단가는 수동 입력.",
                     pair("택배업_서비스업생산지수", "kosis", "2020=100", "택배 운송지수 (택배업 생산지수)", "(3M)YoY", "3개월 합 전년비") + [
        card(star_title(D, "택배이용료_CPI", "택배 단가: 소비자(CPI) vs 기업 간(PPI) 전년비"), ml(
            [("택배이용료_CPIYoY", "택배이용료 CPI"), ("소화물운송_PPIYoY", "소화물전문운송 PPI"), ("도로화물운송_PPIYoY", "도로화물운송 PPI")],
            "ecos", "%", "택배사 가격 인상은 기업 간 단가(PPI)에 먼저, 개인 택배(CPI)에는 늦게 반영된다.", zero=True), "ecos"),
        card(star_title(D, "택배물동량_연간", "택배 물동량 (연간)"), lambda: c_bar_level(D, "택배물동량_연간", "manual",
                                                                               "물동량", "백만박스"), "manual"),
        card(star_title(D, "CJ대한통운_택배물량", "CJ대한통운 택배 물량·단가 전년비 (분기)"), ml(
            [("CJ대한통운_택배물량YoY", "물량"), ("CJ대한통운_택배단가YoY", "단가"), ("CJ대한통운_택배매출추정YoY", "물량 x 단가")],
            "manual", "%", "분기 실적 자료 수동 입력. 물량과 단가가 함께 오르는 구간이 택배 업황 호조.", zero=True,
            since_="2016-01-01"), "manual"),
        card("택배 운송지수 vs 택배 단가 (2020 = 100)", ml(
            [("택배업_서비스업생산지수", "택배업 생산(물량)"), ("소화물운송_PPI", "소화물운송 PPI(단가)"), ("택배이용료_CPI", "택배이용료 CPI")],
            "kosis", "2020 = 100", "물량(생산지수)과 단가(물가)를 같은 기준으로. 물량만 늘고 단가가 내리면 경쟁 심화.", rebase="2020"), "kosis")],
        GUIDE))
    # ---- 2. 벌크
    S.append(section("s2", "2. 벌크 운임 (표 2행)", "발틱 지수는 동방재부 재게시 일별 값(월평균으로 변환). KDCI 는 해진공 건화물선 지수(아시아·소형선 비중 큼).", [
        card("최근 12개월 발틱 지수 (일별)", lambda: c_raw(D, [("em|BDI", "BDI"), ("em|BCI", "BCI"), ("em|BPI", "BPI")], 12,
                                                     note="일별 원값."), "raw", wide=True)]
        + pair("BDI", "ship", "pt", "BDI (월평균)") + [
        card(star_title(D, "BCI_케이프", "선형별 발틱 지수 (월평균, 로그축)"), ml(
            [("BCI_케이프", "BCI 케이프"), ("BPI_파나막스", "BPI 파나막스"), ("BSI_수프라막스", "BSI 수프라막스"), ("BDI", "BDI")],
            "ship", "pt (로그)", "케이프는 철광석·석탄 대형선, 파나막스는 곡물·석탄. 케이프가 가장 크게 흔들린다.", ylog=True), "ship"),
        card(star_title(D, "철광석운임_C3", "철광석 운임 C3·C5 (수동 입력)"), ml(
            [("철광석운임_C3", "C3 브라질-칭다오"), ("철광석운임_C5", "C5 서호주-칭다오")], "manual", "USD/t",
            "BCI 를 이루는 핵심 항로. 리포트 운임표에서 주간 값을 옮겨 적으면 월평균으로 바뀐다."), "manual"),
        card("BDI vs KDCI (2020 = 100)", ml([("BDI", "BDI (발틱)"), ("KDCI", "KDCI (해진공)")], "ship", "2020 = 100",
                                           "KDCI 는 아시아 항로·소형선 가중이 커서 한국 선사(팬오션 등) 체감 시황에 가깝다.", rebase="2020"), "ship"),
        card("★ KDCI 선형별 (해진공)", ml([("KDCI_CAPE", "CAPE"), ("KDCI_PANAMAX", "PANAMAX"), ("KDCI_SUPRAMAX", "SUPRAMAX"),
                                        ("KDCI_HANDY", "HANDY"), ("KDCI", "KDCI 종합")], "ship", "",
                                       "해진공 건화물선 선형별 지수 (주간 -> 월평균).", since_="2018-01-01"), "ship"),
        card("BCI 전년비 (월평균)", lambda: {"data": [bar(_since(D.get("BCI_케이프YoY", "ship"), since), "BCI YoY")],
                                           "layout": layout(280, "%", zero=True, legend=False),
                                           "note": "파랑 = 전년보다 높음."}, "ship")]))
    # ---- 3. 컨테이너
    S.append(section("s3", "3. 컨테이너 운임 (표 2행)", "SCFI 는 상하이발 현물(상하이해운거래소, 종합만 자동), KCCI 는 부산발(해진공, 13개 항로 자동), "
                     "WCI 는 Drewry. SCFI 미주 서안·동안 항로값은 화면에 없어 수동 입력, 자동 대체는 KCCI 북미 서안·동안과 WCI 상하이-LA.", [
        card("최근 12개월 주간 컨테이너 지수 (구간 첫 주 = 100)", lambda: c_raw(
            D, [("sse|scfi|COMPOSITE", "SCFI"), ("kobc|kcci_ts|KCCI", "KCCI"), ("drewry|wci|COMPOSITE", "WCI"),
                ("kobc|kcci_ts|KUWI", "KCCI 미주 서안")], 12, rebase=True, note="단위가 달라 첫 주 = 100 으로 맞춤."), "raw", wide=True)]
        + pair("SCFI", "ship", "pt", "SCFI (월평균)", since_="2010-01-01") + [
        card(star_title(D, "KCCI_미주서안", "미주 서안 운임 (USD/FEU)"), ml(
            [("SCFI_미주서안", "SCFI 미주 서안"), ("KCCI_미주서안", "KCCI 부산-북미 서안"), ("WCI_상하이_LA", "WCI 상하이-LA")],
            "ship", "USD/FEU", "같은 미주 서안이라도 지수마다 수준이 다르다. 방향을 비교한다."), "ship"),
        card(star_title(D, "KCCI_미주동안", "미주 동안 운임 (USD/FEU)"), ml(
            [("SCFI_미주동안", "SCFI 미주 동안"), ("KCCI_미주동안", "KCCI 부산-북미 동안")], "ship", "USD/FEU",
            "동안은 파나마운하·수에즈 우회, 동안 항만 파업 영향을 더 받는다."), "ship"),
        card("미주 동안 - 서안 차이 (KCCI)", ml([("미주_동서안_스프레드", "동안 - 서안")], "calc", "USD/FEU",
                                             "차이가 벌어지면 운하·항만 차질 신호.", zero=True), "calc"),
        card("컨테이너 종합 지수 (2020 = 100)", ml([("SCFI", "SCFI"), ("CCFI", "CCFI"), ("KCCI", "KCCI"), ("WCI_종합", "WCI")],
                                              "ship", "2020 = 100", "CCFI 는 계약운임 포함이라 SCFI 보다 늦고 완만하다.", rebase="2020"), "ship")]))
    # ---- 4. 선가·후판
    nb_t = [(n, n.replace("신조선가_", "")) for n in D.names("신조선가_") if any(k in n for k in ("VLCC", "SUEZ", "AFRA", "LR", "MR"))]
    nb_b = [(n, n.replace("신조선가_", "")) for n in D.names("신조선가_") if (n, n.replace("신조선가_", "")) not in nb_t]
    sh_all = [(n, n.replace("중고선가_", "")) for n in D.names("중고선가_")]
    sh_5y = [x for x in sh_all if x[0].upper().endswith("_5Y")] or sh_all
    sh_age = [x for x in sh_all if x[0].startswith(("중고선가_VLCC", "중고선가_CAPE"))]
    ratio = [(n, n.replace("중고신조비율_", "")) for n in D.names("중고신조비율_")]
    S.append(section("s4", "4. 신조선가·중고선가·후판 (표 3행)", "신조선가·중고선가는 해진공 주간 표(USD mn, 월말값). LNG선·컨테이너선·클락슨 지수는 수동 입력. "
                     "후판은 생산자물가 중후판(자동)과 조선용 후판 협상가(수동).", [
        card("★ 신조선가: 벌커·LNG·컨테이너 (USD mn)", ml(nb_b[:6] + [("신조선가_LNG174K", "LNG 174K (수동)"),
                                                     ("신조선가_컨테이너22K", "컨테이너 22K (수동)"), ("신조선가_VLGC", "VLGC (수동)")],
                                                    "ship", "USD mn", "해진공 BULKER 표 + 수동 입력.", since_="2018-01-01"), "ship"),
        card("★ 신조선가: 탱커 (USD mn)", ml(nb_t[:6], "ship", "USD mn", "VLCC·수에즈막스·아프라막스·MR.", since_="2018-01-01"), "ship"),
        card("★ 중고선가: 5년 선령 (USD mn)", ml(sh_5y[:8], "ship", "USD mn", "해진공 중고선가 표의 5Y 열.",
                                          since_="2018-01-01"), "ship"),
        card("중고선가 선령별: VLCC·케이프 (리세일·5년·10년, USD mn)", ml(sh_age[:6], "ship", "USD mn",
                                                                 "리세일(갓 인도) 값이 신조선가를 넘으면 당장 쓸 배가 부족하다는 뜻.",
                                                                 since_="2018-01-01"), "ship"),
        card("중고선가 / 신조선가 (%)", ml(ratio[:6], "calc", "%", "100 에 가까울수록(넘을수록) 바로 쓸 배가 귀해 신조 발주가 늘고 "
                                                                "신조선가가 뒤따라 오른다.", ref=100, since_="2018-01-01"), "calc"),
        card(star_title(D, "클락슨_신조선가지수", "클락슨 신조선가·중고선가 지수 (수동)"), ml(
            [("클락슨_신조선가지수", "신조선가지수"), ("클락슨_중고선가지수", "중고선가지수")], "manual", "pt",
            "조선 리포트의 클락슨 지수를 월말 값으로 옮겨 적기.", since_="2010-01-01"), "manual"),
        card(star_title(D, "중후판_PPI", "후판 가격 vs VLCC 신조선가 (2020 = 100)"), ml(
            [("중후판_PPI", "중후판 PPI"), ("중후판_수입물가", "중후판 수입물가 (원화)"), ("신조선가_VLCC_320K", "VLCC 신조선가"),
             ("클락슨_신조선가지수", "클락슨 신조선가지수")], "ecos", "2020 = 100",
            "후판은 선박 원가의 약 20%. 신조선가가 후판보다 더 오르면 조선사 마진 개선.", rebase="2020"), "ecos"),
        card(star_title(D, "조선용후판_협상가", "조선용 후판 협상가·유통가 (수동, 천원/t)"), ml(
            [("조선용후판_협상가", "조선용 협상가 (반기)"), ("후판_유통가", "유통가")], "manual", "천원/t",
            "철강사-조선사 반기 협상 결과 (철강·조선 리포트).", since_="2016-01-01"), "manual"),
        card("VLCC 신조선가 - 후판 (지수 차)", ml([("VLCC선가_후판_스프레드", "VLCC 선가(2020=100) - 중후판 PPI")], "calc",
                                                "지수 차", "커질수록 조선 마진 개선 국면.", zero=True), "calc")]))
    # ---- 5. 특수선
    S.append(section("s5", "5. 기타 운임: LNG·VLCC·VLGC (표 4행)", "발틱 탱커 지수(BDTI·BCTI)는 자동. LNG(Spark)·VLCC TCE·VLGC 운임은 "
                     "유료 원본이라 리포트에서 수동 입력.", [
        card("발틱 탱커 지수 (월평균)", ml([("BDTI_원유탱커", "BDTI 원유"), ("BCTI_제품탱커", "BCTI 제품")], "ship", "pt",
                                       "BDTI 는 VLCC 를 포함한 원유선 운임 묶음. VLCC 방향 참고용."), "ship"),
        card(star_title(D, "LNG운임_대서양", "LNG 스팟 운임 (수동, USD/day)"), ml(
            [("LNG운임_대서양", "대서양 Spark30S"), ("LNG운임_태평양", "태평양 Spark25S")], "manual", "USD/day",
            "겨울 직전 급등, 봄 약세의 계절성이 강하다.", since_="2018-01-01"), "manual"),
        card(star_title(D, "VLCC운임_TCE", "VLCC TCE (수동, USD/day)"), ml([("VLCC운임_TCE", "VLCC TD3C TCE"), ],
                                                                     "manual", "USD/day", "중동-중국 VLCC 일일 수익.",
                                                                     since_="2018-01-01"), "manual"),
        card(star_title(D, "VLGC운임_BLPG1", "VLGC 운임 (수동, USD/t)"), ml([("VLGC운임_BLPG1", "BLPG1 중동-일본")], "manual",
                                                                       "USD/t", "LPG 운반선 운임.", since_="2018-01-01"), "manual")]))
    # ---- 6. 거시
    S.append(section("s6", "6. 운송 거시 지표", "국제수지 화물운임 수입(국적 선사·항공 운임 매출), 생산자물가 외항운송, 서비스업생산 운송업.",
                     pair("화물운임수입_국제수지", "ecos", "백만달러", "화물운임 수입 (국제수지)", "(3M)YoY", "3개월 합 전년비") + [
        card("외항운송 PPI vs 컨테이너·벌크 운임 전년비", ml(
            [("외항운송_PPIYoY", "외항운송 PPI"), ("SCFIYoY", "SCFI"), ("BDIYoY", "BDI")], "ecos", "%",
            "국내 해운 운임 물가가 글로벌 운임을 몇 달 늦게 따라간다.", zero=True), "ecos"),
        card("운송업 서비스업생산 (3개월 합 전년비)", ml(
            [("수상운송업_서비스업생산지수(3M)YoY", "수상운송업"), ("도로화물운송업_서비스업생산지수(3M)YoY", "도로화물운송업"),
             ("창고운송관련서비스업_서비스업생산지수(3M)YoY", "창고·운송관련"), ("택배업_서비스업생산지수(3M)YoY", "택배업")],
            "kosis", "%", "통계청 산업별 서비스업생산지수.", zero=True), "kosis")]))
    # ---- 7. 선행성
    S.append(section("s7", "7. 운임·선가 -> 주가 (Lead-Lag)", "지표 전년비를 최적 시차만큼 앞당겨 주가 전년비와 겹침 (2012년 이후).", [
        card("BDI -> 팬오션 주가", lambda: c_leadlag(D, "BDIYoY", "BDI YoY", "팬오션_주가YoY", "팬오션 주가 YoY", "ship", since),
             "ship", extra_key="BDI -> 팬오션"),
        card("SCFI -> HMM 주가", lambda: c_leadlag(D, "SCFIYoY", "SCFI YoY", "HMM_주가YoY", "HMM 주가 YoY", "ship", since),
             "ship", extra_key="SCFI -> HMM"),
        card("VLCC 신조선가 -> HD한국조선해양 주가", lambda: c_leadlag(D, "신조선가_VLCC_320KYoY", "VLCC 신조선가 YoY",
                                                              "HD한국조선해양_주가YoY", "HD한국조선해양 YoY", "ship", since),
             "ship", extra_key="VLCC 신조선가 -> HD한국조선해양"),
        card("택배이용료 -> CJ대한통운 주가", lambda: c_leadlag(D, "소화물운송_PPIYoY", "소화물운송 PPI YoY",
                                                         "CJ대한통운_주가YoY", "CJ대한통운 YoY", "ecos", since),
             "ecos", extra_key="택배 단가 -> CJ대한통운")]))
    # ---- 8. 주가
    S.append(section("s8", "8. 운송·조선 주가", "FinanceDataReader 월말 종가.", [
        card("택배", lambda: c_stocks(D, [("CJ대한통운_주가", "CJ대한통운"), ("한진_주가", "한진")]), "price"),
        card("해운", lambda: c_stocks(D, [("HMM_주가", "HMM"), ("팬오션_주가", "팬오션"), ("대한해운_주가", "대한해운"),
                                       ("KSS해운_주가", "KSS해운")]), "price"),
        card("조선", lambda: c_stocks(D, [("HD한국조선해양_주가", "HD한국조선해양"), ("삼성중공업_주가", "삼성중공업"),
                                       ("한화오션_주가", "한화오션")]), "price"),
        card("철강 (후판)", lambda: c_stocks(D, [("POSCO홀딩스_주가", "POSCO홀딩스"), ("현대제철_주가", "현대제철")]), "price")]))

    # ---- 0. 종합
    ends = sorted(D.opt(x[1]).index[-1] for x in SIGNALS if D.opt(x[1]) is not None)
    ref_end = ends[len(ends) // 2] if ends else None
    sigs = [_signal(D, *x, ref_end=ref_end) for x in SIGNALS]
    n_good = sum(1 for x in sigs if not x["missing"] and x["state"] == "good")
    n_bad = sum(1 for x in sigs if not x["missing"] and x["state"] == "bad")
    n_na = sum(1 for x in sigs if x["missing"])
    st_word = {"good": "강세", "bad": "약세", "warn": "주의", "neutral": "중립"}
    cards = []
    for x in sigs:
        if x["missing"]:
            cards.append(f'<div class="s na"><div class="l">{esc(x["label"])}</div><div class="v">-</div><div class="t">데이터 없음</div></div>')
        else:
            pct = 0 if math.isnan(x["pct"]) else x["pct"]
            cards.append(f'<div class="s {x["state"]}"><div class="l">{esc(x["label"])}<span style="float:right">{x["date"]}</span></div>'
                         f'<div class="v">{esc(x["value"])}<span class="st">{st_word[x["state"]]}</span></div>'
                         f'<div class="t">{esc(x["trend"])}</div><div class="bar"><i style="left:{pct:.0f}%"></i></div>'
                         f'<div class="t">자료 시작 이후 백분위 {pct:.0f}</div></div>')
    dx = diagnosis(D, extras)
    dx_html = "".join(f"<li><b>{esc(a)}</b> : {esc(b)}</li>" for a, b in dx) or "<li>해석할 지표가 없습니다.</li>"
    top = (f'<section id="s0"><h2>0. 종합 진단</h2><p class="desc">왼쪽 띠 색: 초록 = 강세(운송사에 우호), 빨강 = 약세, 노랑 = 주의, 회색 = 중립·오래된 값. '
           f'★ = 지표상회 5.운송 표에 이름이 나온 지표. 카드마다 최신 월이 다르니 날짜를 함께 볼 것.</p>'
           f'<div class="score"><span class="pill g">강세 {n_good}</span><span class="pill b">약세 {n_bad}</span>'
           f'<span class="pill n">데이터 없음 {n_na}</span></div><div class="sig">{"".join(cards)}</div>'
           f'<h2 style="margin-top:16px;font-size:16px">자동 해석</h2><ul class="dx">{dx_html}</ul><div class="grid" style="margin-top:14px">'
           + card("지표 히트맵: 최근 36개월 백분위", lambda: c_heatmap(D, HEATMAP_ROWS), "ship", wide=True) + "</div></section>")

    man_html = _manual_table(result.get("manual"), esc)
    snap, logh = _tables(D, log, detail, esc)
    nav = ("<nav>" + "".join(f'<a href="#{a}">{b}</a>' for a, b in [
        ("s0", "종합"), ("s1", "택배"), ("s2", "벌크"), ("s3", "컨테이너"), ("s4", "선가·후판"), ("s5", "LNG·VLCC·VLGC"),
        ("s6", "거시"), ("s7", "선행성"), ("s8", "주가"), ("s9", "수동 입력"), ("s10", "스냅샷"), ("s11", "로그")]) + "</nav>")
    latest = max((s.dropna().index.max() for s in D.s.values() if len(s.dropna())), default=None)
    head = (f'<header><h1>{esc(title)}</h1><div class="sub">생성 {_dt.datetime.now():%Y-%m-%d %H:%M} | '
            f'데이터 최신 {latest:%Y-%m} | 지표 {len(D.s)}개 | 차트 {len(specs)}개 | 기준: 지표상회 업종지표 5.운송</div></header>'
            if latest is not None else f'<header><h1>{esc(title)}</h1><div class="sub">데이터 없음</div></header>')
    doc = ("<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
           f"<title>{esc(title)}</title><script src='{PLOTLY_CDN}'></script><style>{CSS}</style></head><body>"
           + head + nav + "<main>" + top + "".join(S) + man_html + snap + logh +
           "</main><footer>transport_dashboard_v2 | 데이터: transport_indicator_builder_v2 + shipping_freight_collector_v2 (investar)</footer>"
           "<script>const SPECS = " + json.dumps(specs, ensure_ascii=False) + ";" + JS + "</script></body></html>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def _manual_table(man: Optional[pd.DataFrame], esc) -> str:
    if man is None or not len(man):
        return ""
    rows = ""
    for _, r in man.iterrows():
        n = int(r["값 개수"])
        c = "#006c10" if n else "#a33"
        rows += (f'<tr><td class="l">{esc(str(r["범주"]))}</td><td class="l">{esc(str(r["핵심"]))} {esc(str(r["series"]))}</td>'
                 f'<td class="l">{esc(str(r["단위"]))}</td><td style="color:{c};font-weight:600">{n}</td>'
                 f'<td>{esc(str(r["처음"]))}</td><td>{esc(str(r["마지막"]))}</td><td class="l">{esc(str(r["설명"]))}</td></tr>')
    return ('<section id="s9"><h2>9. 수동 입력 현황</h2><p class="desc">transport_manual_input_v1.csv. 빨간 0 = 아직 입력 안 함. '
            'series 이름을 양식 그대로 쓰고 날짜는 그 값의 기준일(주간이면 그 주, 분기면 분기말).</p>'
            '<div class="tbl"><table><tr><th class="l">범주</th><th class="l">series</th><th class="l">단위</th><th>값 개수</th>'
            '<th>처음</th><th>마지막</th><th class="l">설명</th></tr>' + rows + '</table></div></section>')


def _tables(D: Data, log, detail, esc) -> Tuple[str, str]:
    rows = []
    for n in sorted(D.s, key=lambda n: (str(D.m(n, "category")), int(D.m(n, "sort_order", 0) or 0))):
        s = D.s[n].dropna()
        if s.empty:
            continue
        yago = s.get(s.index[-1] - pd.offsets.MonthEnd(12), float("nan"))
        p = _pctile(s)
        rows.append(f'<tr><td class="l">{esc(str(D.m(n, "category")))}</td><td class="l">{"★ " if D.star(n) else ""}{esc(n)}</td>'
                    f'<td class="l">{esc(str(D.m(n, "unit")))}</td><td>{s.index[-1]:%Y-%m}</td><td>{_fmt(float(s.iloc[-1]))}</td>'
                    f'<td>{_fmt(float(yago))}</td><td>{"-" if math.isnan(p) else f"{p:.0f}"}</td>'
                    f'<td class="l" style="color:#666">{esc(str(D.m(n, "series_key")))}</td></tr>')
    snap = ('<section id="s10"><h2>10. 지표 스냅샷</h2><p class="desc">시리즈 키 = 공용 저장소(kr_industry_indicator_*)의 키. '
            '다른 업종과 키가 같으면 DB 에는 한 번만 저장된다.</p>'
            '<div class="tbl"><table><tr><th class="l">범주</th><th class="l">지표</th><th class="l">단위</th><th>최신</th><th>값</th>'
            '<th>1년 전</th><th>백분위</th><th class="l">시리즈 키</th></tr>' + "".join(rows) + "</table></div></section>")
    lrows = ""
    if log is not None and len(log):
        for _, r in log.iterrows():
            stt = str(r.get("status", ""))
            c = {"ok": "#006c10", "partial": "#b86e00"}.get(stt, "#a33" if stt in ("fail", "empty") else "#666")
            m_ = r.get("message", "")
            lrows += (f'<tr><td class="l">{esc(str(r.get("source", "")))}</td><td class="l" style="color:{c};font-weight:600">{esc(stt)}</td>'
                      f'<td>{esc(str(r.get("series", "")))}</td><td class="l">{esc("" if pd.isna(m_) else str(m_))}</td></tr>')
    drows = ""
    if detail is not None and len(detail):
        for _, r in detail.iterrows():
            drows += (f'<tr><td class="l">{esc(str(r["source"]))}</td><td class="l">{esc(str(r["name"]))}</td>'
                      f'<td class="l">{esc(str(r["status"]))}</td><td class="l">{esc(str(r["note"]))}</td></tr>')
    logh = ('<section id="s11"><h2>11. 수집 로그</h2><div class="grid"><div class="card wide"><h3>수집원별</h3><table><tr><th class="l">수집원</th>'
            '<th class="l">상태</th><th>지표 수</th><th class="l">메시지</th></tr>' + lrows + '</table></div>'
            '<div class="card wide"><h3>상세</h3><div class="tbl" style="max-height:360px"><table>'
            '<tr><th class="l">수집원</th><th class="l">항목</th><th class="l">상태</th><th class="l">내용</th></tr>' + drows
            + '</table></div></div></div></section>')
    return snap, logh


def build_dashboard_from_csv(series_csv, meta_csv, log_csv=None, raw_csv=None, manual_csv=None, out_path=None, **kw) -> Path:
    """저장된 CSV 로 대시보드만 다시 만들기 (수집 재실행 없이)."""
    long_df, meta = pd.read_csv(series_csv, encoding="utf-8-sig"), pd.read_csv(meta_csv, encoding="utf-8-sig")
    log, detail = pd.DataFrame(), pd.DataFrame()
    if log_csv and Path(log_csv).exists():
        lg = pd.read_csv(log_csv, encoding="utf-8-sig")
        log = lg[lg["level"] == "source"].reset_index(drop=True)
        detail = lg[lg["level"] == "detail"].reset_index(drop=True)
    raw = pd.read_csv(raw_csv, encoding="utf-8-sig") if raw_csv and Path(raw_csv).exists() else None
    man = pd.read_csv(manual_csv, encoding="utf-8-sig") if manual_csv and Path(manual_csv).exists() else None
    out_path = out_path or Path(series_csv).with_name(Path(series_csv).stem.replace("series", "dashboard") + ".html")
    return build_dashboard({"long": long_df, "meta": meta, "log": log, "log_detail": detail, "raw": raw, "manual": man},
                           out_path, **kw)
