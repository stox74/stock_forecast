# -*- coding: utf-8 -*-
"""
nonferrous_dashboard_v3.py -- 비철금속 업황 대시보드 (v3, 2026-12-26)
v3: 지표상회 표와 같은 정의 (nonferrous_indicator_builder_v3). 메이저금속지수 = KOMIS 지수 월말 값(광물종합·희소금속 포함),
    리튬 RMB/kg, 리튬1차전지 단가 천불/톤, 스프레드 계수(납 0.8, 리튬 x10), LME 재고 KOMIS 자동, '지표상회 표' 섹션(최근 24개월)
v2 (2026-12-26): 리튬·코발트 USD/톤, 리튬_가격_USD 없앰

입력: nonferrous_indicator_builder_v3 의 결과 dict (long, meta, log, log_detail, raw, manual) 또는 저장된 CSV
출력: HTML 1개 (Plotly CDN). 다른 업종 대시보드와 같은 틀 (빈 달 선 끊기, 한 차트에 y축 하나)

  0. 종합        : 신호 카드, 자동 해석, 지표 히트맵 (최근 36개월 백분위)
  1. 비철 가격    : 메이저금속지수, ★동·★알루미늄·★아연·★납·니켈·주석 (KOMIS 월평균 + 일별), LME 재고(수동)
  2. 귀금속·희유  : 금·은, 금/은·동/금 비율, ★코발트, ★리튬 (위안·달러)
  3. 제품·스프레드 : ★납축전지-납, ★리튬1차전지-리튬 (1M lag), 아연괴 수출 프리미엄, 제련수수료(수동)
  4. 수출입      : 아연괴·연괴·은·금 수출, 동판·알루미늄박 수출, 광석·정제동·알루미늄괴 수입
  5. 국내 업황    : 비철 생산자물가·수출물가·수출물량, 1차 비철 가동률, 1차 금속 생산·출하·재고, 달러지수
  6. 선행성      : 지표 -> 주가 (시차별 상관)
  7. 주가        : 제련, 동가공·전선, 알루미늄, 전지
  8~10. 수동 입력 현황, 스냅샷, 수집 로그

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
    "komis": "Base_Metal_download_v4 (KOMIS) 실행. 비철 6종은 FRED IMF 월평균으로도 보충됨.",
    "customs": "관세청 키(KEYS['CUSTOMS'] 또는 ODPD) 확인. 수출입 V7 HS 목록에 해당 코드를 추가하면 DB 에서 바로 읽음.",
    "fred": "FRED_data_by_FDR 에 시리즈 추가 또는 인터넷 연결 확인 (키 없이 fredgraph.csv 로도 받음).",
    "ecos": "KEYS['ECOS_API_KEY'] 확인. 코드는 엔진 ECOS_SPECS 에 고정, 바꾸려면 cfg['ECOS_CODES'] = {'이름': ('통계표', '항목1', '항목2')}.",
    "raw": "엔진 결과의 raw(KOMIS 일별)가 비어 있음 -> Base_Metal_download_v4 실행 후 엔진 다시 실행.",
    "manual": "nonferrous_manual_input_v1.csv 에 리포트·LME 값을 옮겨 적기 (series 이름은 양식 그대로, 선택 항목).",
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
        self.raw_grp: Dict[str, str] = {}
        if raw is not None and len(raw):
            r = raw.copy()
            r["period_end"] = pd.to_datetime(r["period_end"])
            for sid, g in r.groupby("series_id"):
                self.raw[sid] = pd.Series(g["value"].astype(float).values, index=pd.DatetimeIndex(g["period_end"])).sort_index()
                self.raw_name[sid] = str(g["name"].iloc[-1]) if "name" in g else sid
                self.raw_grp[sid] = str(g["grp"].iloc[-1]) if "grp" in g and pd.notna(g["grp"].iloc[-1]) else ""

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
        t = {"type": "scatter", "mode": "lines" if len(s) > 3 else "lines+markers", "x": _x(s), "y": _y(s), "name": lab,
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
            "note": f"최대 상관 시차 {k}개월, r = {r:+.2f} (2012년 이후, 표본 {n_obs}개월). 2020~2022 반도체 부족·가격 급등 구간이 "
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
        raise Missing("auto", "히트맵 지표 3개 미만")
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
        raise Missing("auto", "최근 36개월에 값이 있는 지표 3개 미만")
    data = [{"type": "heatmap", "z": rows[::-1], "x": [c.strftime("%Y-%m") for c in cols], "y": labels[::-1],
             "text": texts[::-1], "hoverinfo": "text", "zmin": 0, "zmax": 100,
             "colorscale": [[0, "#ec4647"], [0.5, "#efefef"], [1, "#257de0"]],
             "colorbar": {"title": {"text": "백분위"}, "thickness": 10}, "xgap": 2, "ygap": 2}]
    lay = layout(max(300, 24 * len(rows) + 70), legend=False, xdate=False)
    lay["margin"]["l"] = 200
    lay["xaxis"] = {"type": "category", "tickangle": -45, "nticks": 18, "tickfont": {"color": INK2}}
    return {"data": data, "layout": lay,
            "note": "각 칸 = 그 달 값의 2010년 이후(자료 시작 이후) 백분위. 파랑일수록 높음 (가격·스프레드·물량 강세, (역) 표시는 달러지수가 낮을수록 파랑). 빈 칸 = 자료 없음."}



# =============================================================================
# 비철금속 전용: 신호·해석
# =============================================================================
SIGNALS = [  # (라벨, 지표, 단위, 종류, ★)  pos = 전년비 + 면 우호, neg = 오르면 불리, lvl = 백분위 60 이상 우호 / 40 이하 부진
    ("메이저금속지수 YoY", "메이저금속지수YoY", "%", "pos", 1),
    ("동 가격 YoY", "동_가격YoY", "%", "pos", 1),
    ("알루미늄 가격 YoY", "알루미늄_가격YoY", "%", "pos", 1),
    ("아연 가격 YoY", "아연_가격YoY", "%", "pos", 1),
    ("납 가격 YoY", "납_가격YoY", "%", "pos", 1),
    ("니켈 가격 YoY", "니켈_가격YoY", "%", "pos", 0),
    ("코발트 가격 YoY", "코발트_가격YoY", "%", "pos", 1),
    ("리튬 가격 YoY", "리튬_가격YoY", "%", "pos", 1),
    ("금 가격 YoY", "금_가격YoY", "%", "pos", 0),
    ("은 가격 YoY", "은_가격YoY", "%", "pos", 0),
    ("납축전지-납 스프레드", "납축전지-납_스프레드", "USD/톤", "lvl", 1),
    ("리튬1차전지-리튬 스프레드", "리튬1차전지-리튬_스프레드", "", "lvl", 1),
    ("아연괴 수출 3M YoY", "아연괴수출(3M)YoY", "%", "pos", 0),
    ("연아연 수출물량 3M YoY", "연아연_수출물량지수(3M)YoY", "%", "pos", 0),
    ("1차 비철 가동률 YoY", "1차비철_가동률지수YoY", "%", "pos", 0),
    ("달러지수 YoY (강달러 = 부담)", "달러지수YoY", "%", "neg", 0),
]
HEATMAP_ROWS = [
    ("메이저금속지수", "메이저금속지수", 1), ("동_가격", "★ 동", 1), ("알루미늄_가격", "★ 알루미늄", 1), ("아연_가격", "★ 아연", 1),
    ("납_가격", "★ 납", 1), ("니켈_가격", "니켈", 1), ("주석_가격", "주석", 1), ("금_가격", "금", 1), ("은_가격", "은", 1),
    ("코발트_가격", "★ 코발트", 1), ("리튬_가격", "★ 리튬", 1), ("납축전지-납_스프레드", "★ 납축전지-납", 1),
    ("리튬1차전지-리튬_스프레드", "★ 리튬1차전지-리튬", 1), ("아연괴수출(3M)YoY", "아연괴 수출 3M YoY", 1),
    ("연아연_수출물량지수(3M)YoY", "연아연 수출물량 3M YoY", 1), ("1차비철_가동률지수", "1차 비철 가동률", 1),
    ("동금비율", "동/금 비율", 1), ("달러지수", "달러지수 (역)", -1),
]
GUIDE = ("지표상회 비철금속: 비철 가격(메이저금속지수, 아연·동·니켈·납·알루미늄), 귀금속·희유금속(금, 코발트, 리튬), "
         "비철 제품(납축전지·리튬1차전지 단가와 원료 스프레드). 자동 수집: KOMIS(Base_Metal_download_v7: 가격 일별 -> 월평균, "
         "메이저금속지수 월말, LME 재고), FRED IMF 월평균(보충), 관세청 HS, ECOS. 수동(선택): 제련수수료(TC). "
         "정의는 지표상회 2016/01~05 값과 맞춰 봄: 리튬 = 탄산리튬 99.2% RMB/kg, 납축전지-납 = 단가 - 0.8 x 납(1M 전), "
         "리튬1차전지-리튬 = (단가 천불/톤 - 리튬 RMB/kg / 위안달러) x 10.")


def diagnosis(D: Data, extras: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []

    def last(nm, fmt):
        s = D.opt(nm)
        return None if s is None else (fmt.format(s.iloc[-1]), s.index[-1], _pctile(s))

    def join(items, tail=""):
        parts = []
        for nm, lab, f in items:
            v = last(nm, f)
            if v:
                parts.append(f"{lab} {v[0]} ({v[1]:%Y-%m})")
        return (", ".join(parts) + tail) if parts else ""

    t = join([("메이저금속지수YoY", "메이저금속지수 YoY", "{:+.1f}%"), ("동_가격", "동", "{:,.0f}달러"), ("동_가격YoY", "YoY", "{:+.1f}%"),
              ("알루미늄_가격YoY", "알루미늄 YoY", "{:+.1f}%"), ("아연_가격", "아연", "{:,.0f}달러"), ("아연_가격YoY", "YoY", "{:+.1f}%"),
              ("납_가격YoY", "납 YoY", "{:+.1f}%"), ("니켈_가격YoY", "니켈 YoY", "{:+.1f}%")],
             ". 고려아연·영풍 이익은 아연 가격과 제련수수료(TC), 풍산·LS 는 동 가격 방향에 민감하다.")
    if t:
        out.append(("비철 가격", t))
    t = join([("금_가격YoY", "금 YoY", "{:+.1f}%"), ("은_가격YoY", "은 YoY", "{:+.1f}%"), ("금은비율", "금/은", "{:.0f}배"),
              ("동금비율YoY", "동/금 YoY", "{:+.1f}%"), ("코발트_가격YoY", "코발트 YoY", "{:+.1f}%"), ("리튬_가격YoY", "리튬 YoY", "{:+.1f}%")],
             ". 동/금 비율이 오르면 경기 기대 개선, 내리면 안전자산 선호.")
    if t:
        out.append(("귀금속·희유", t))
    t = join([("납축전지-납_스프레드", "납축전지-납", "{:,.0f}달러/톤"), ("납축전지-납_스프레드_전년차", "전년 대비", "{:+,.0f}"),
              ("리튬1차전지-리튬_스프레드", "리튬1차전지-리튬", "{:,.0f}달러/톤"), ("아연괴_수출프리미엄", "아연괴 수출 프리미엄", "{:+,.0f}달러/톤"),
              ("아연_TC", "아연 TC", "{:,.0f}달러")],
             ". 스프레드는 수출단가에서 원료가(1개월 전)를 뺀 값이라 실제 마진의 방향을 본다.")
    if t:
        out.append(("제품·스프레드", t))
    t = join([("아연괴수출(3M)YoY", "아연괴 수출 3M YoY", "{:+.1f}%"), ("은수출(3M)YoY", "은 수출 3M YoY", "{:+.1f}%"),
              ("연아연_수출물량지수(3M)YoY", "연아연 수출물량 3M YoY", "{:+.1f}%"), ("동판수출(3M)YoY", "동판 수출 3M YoY", "{:+.1f}%"),
              ("아연광수입(3M)YoY", "아연광 수입 3M YoY", "{:+.1f}%"), ("1차비철_가동률지수YoY", "1차 비철 가동률 YoY", "{:+.1f}%")],
             ". 원료(정광) 수입이 늘고 제품 수출 물량이 같이 늘면 제련 가동이 좋은 국면.")
    if t:
        out.append(("수출입·국내", t))
    t = join([("달러지수YoY", "달러지수 YoY", "{:+.1f}%"), ("LME_동재고YoY", "LME 동 재고 YoY", "{:+.1f}%"),
              ("LME_아연재고YoY", "LME 아연 재고 YoY", "{:+.1f}%")],
             ". 강달러와 거래소 재고 증가는 비철 가격에 부담.")
    if t:
        out.append(("거시·재고", t))
    out.extend(extras)
    return out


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
    if kind in ("pos", "neg"):          # neg = 오르면 업종에 불리 (예: 달러 강세)
        state = ("good" if last > 0 else "bad") if kind == "pos" else ("good" if last < 0 else "bad")
        trend = f"3개월 전 {_fmt(prev, unit)} -> {'상승' if last > prev else '하락'}" if not math.isnan(prev) else ""
    else:
        state = "good" if pct >= 60 else ("bad" if pct <= 40 else "neutral")
        chg = (last / prev - 1) * 100 if prev and not math.isnan(prev) and prev > 0 else float("nan")
        trend = (f"3개월 전 대비 {chg:+.1f}%" if not math.isnan(chg) else "") + " | 백분위로 판정"
    if stale:
        state, trend = "neutral", trend + " | 오래된 값 (수동 입력 갱신 필요)"
    return {"label": lab, "missing": False, "value": _fmt(last, unit), "date": s.index[-1].strftime("%Y-%m"),
            "pct": pct, "state": state, "trend": trend}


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


def build_dashboard(result: Dict[str, pd.DataFrame], out_path, title: str = "비철금속 업황 대시보드",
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

    def st(nm, ttl):
        return star_title(D, nm, ttl)

    M3 = ("(3M)YoY", "3개월 합 전년비")
    S = []
    # ---- 1. 비철 가격
    metals = [("동_가격", "동"), ("알루미늄_가격", "알루미늄"), ("아연_가격", "아연"), ("납_가격", "납"), ("니켈_가격", "니켈"),
              ("주석_가격", "주석")]
    S.append(section("s1", "1. 비철 가격 (표 '비철금속 가격')", "KOMIS 일별 현물가의 월평균 (USD/톤). KOMIS 가 없는 달은 FRED IMF 월평균으로 채움. "
                     "메이저금속지수 = KOMIS 메이저금속지수의 월말 값 (지표상회와 같음). KOMIS 지수가 없으면 자체 계산 지수로 대신.", [
        card(st("메이저금속지수", "메이저금속지수 (KOMIS, 월말)"), ml([("메이저금속지수", "메이저금속지수")], "komis", "pt",
                                                         "출처 줄이 '계산' 이면 KOMIS 지수가 없어 자체 계산으로 대신한 것.", zero=False), "komis"),
        card("KOMIS 광물종합·메이저·희소금속 지수 (월말)", ml([("광물종합지수", "광물종합지수"), ("메이저금속지수", "메이저금속지수"),
                                                     ("희소금속지수", "희소금속지수")], "komis", "pt",
                                                    "광물종합지수 = 15 광종 (유연탄·동·알루미늄·철광석 비중 큼)."), "komis"),
        card("메이저금속지수 vs 자체 계산 (2020 = 100)", ml([("메이저금속지수", "KOMIS"), ("메이저금속지수_자체계산", "자체 계산 (LMEX 비중)"),
                                                     ("메이저금속지수_동일가중", "동일가중")], "calc", "2020 = 100",
                                                    "자체 계산: 알루미늄 43, 동 31, 아연 13, 니켈 8, 납 4, 주석 1 (cfg MAJOR_W).",
                                                    rebase="2020"), "calc"),
        card("비철 6종 (2020 = 100)", ml(metals, "komis", "2020 = 100", "같은 출발점에서 상대 강도 비교.", rebase="2020"), "komis")]
        + pair("동_가격", "komis", "USD/톤", "동 (LME 현물)")
        + pair("알루미늄_가격", "komis", "USD/톤", "알루미늄 (LME 현물)")
        + pair("아연_가격", "komis", "USD/톤", "아연 (LME 현물)")
        + pair("납_가격", "komis", "USD/톤", "납 (LME 현물)") + [
        card("니켈·주석 (USD/톤)", ml([("니켈_가격", "니켈"), ("주석_가격", "주석")], "komis", "USD/톤", ""), "komis"),
        card("비철 가격 전년비 (%)", ml([(n + "YoY", lab) for n, lab in metals[:4]], "komis", "%", "", zero=True), "komis"),
        card("KOMIS 일별 최근 12개월 (구간 첫 값 = 100)", lambda: c_raw(D, [("komis|MNRL0008", "동"), ("komis|MNRL0009", "알루미늄"),
                                                                    ("komis|MNRL0023", "아연"), ("komis|MNRL0022", "납"),
                                                                    ("komis|MNRL0002", "니켈")], months=12, rebase=True), "raw"),
        card("LME 재고 (KOMIS, 월말, 톤)", ml([("LME_동재고", "동"), ("LME_알루미늄재고", "알루미늄"), ("LME_아연재고", "아연")], "komis", "톤",
                                           "재고가 줄면 가격 지지. KOMIS 가 없으면 수동 입력 값."), "komis"),
        card("LME 재고: 납·니켈·주석 (톤)", ml([("LME_납재고", "납"), ("LME_니켈재고", "니켈"), ("LME_주석재고", "주석")], "komis", "톤", ""),
             "komis"),
        card("LME 재고 전년비 (%)", ml([("LME_동재고YoY", "동"), ("LME_알루미늄재고YoY", "알루미늄"), ("LME_아연재고YoY", "아연"),
                                     ("LME_납재고YoY", "납")], "komis", "%", "", zero=True), "komis")]))
    # ---- 2. 귀금속·희유
    S.append(section("s2", "2. 귀금속·희유금속 (표 '귀금속, 희유금속 가격')", "KOMIS 금·은(USD/troz), 코발트(USD/톤), "
                     "리튬 = 탄산리튬 99.2% Delivered China (USD/mt x 위안달러 / 1000 = RMB/kg, 지표상회 단위).", [
        card("금·은 (USD/troz, 2020 = 100)", ml([("금_가격", "금"), ("은_가격", "은")], "komis", "2020 = 100", "", rebase="2020"), "komis"),
        card("금/은·동/금 비율", ml([("금은비율", "금 / 은")], "calc", "배", "금/은이 높으면 안전자산 선호."), "calc"),
        card("동/금 비율", ml([("동금비율", "동(톤당) / 금(온스당)")], "calc", "비율", "경기 기대의 대용. 미국 10년 금리와 같이 움직이는 편."), "calc")]
        + pair("코발트_가격", "komis", "USD/톤", "코발트")
        + pair("리튬_가격", "komis", "RMB/kg", "탄산리튬") + [
        card("탄산리튬 달러 기준 (USD/톤)", ml([("리튬_가격_USD", "탄산리튬 99.2% (USD/톤)")], "calc", "USD/톤", "위안 약세 효과를 뺀 값."),
             "calc"),
        card("리튬·코발트 (2020 = 100)", ml([("리튬_가격", "탄산리튬"), ("코발트_가격", "코발트")], "komis", "2020 = 100",
                                          "2차전지 양극재 원료. 출처 줄에 KOMIS 단위 환산 내용이 적힘.", rebase="2020"), "komis")]))
    # ---- 3. 제품·스프레드
    S.append(section("s3", "3. 비철 제품·스프레드 (표 '납축전지, 리튬1차전지')", "제품 단가 = 관세청 수출액 / 수출 중량 "
                     "(납축전지 USD/톤, 리튬1차전지 천불/톤). 납축전지-납 = 단가 - 0.8 x 납(1개월 전). "
                     "리튬1차전지-리튬 = (단가 천불/톤 - 리튬 RMB/kg / 위안달러) x 10 (같은 달). 계수는 지표상회 값과 맞춘 것 (cfg LEAD_W, LI_SCALE).", [
        card(st("납축전지-납_스프레드", "납축전지 - 납 스프레드 (USD/톤)"), ml([("납축전지-납_스프레드", "연축전지 단가 - 0.8 x 납(1M 전)")],
                                                                       "calc", "USD/톤", "세방전지 마진 대용.", zero=True), "calc"),
        card("납축전지 단가 vs 납 (USD/톤)", ml([("납축전지_단가", "연축전지 수출단가"), ("납_가격", "납 (LME)")], "customs", "USD/톤", ""),
             "customs"),
        card(st("리튬1차전지-리튬_스프레드", "리튬1차전지 - 리튬 스프레드 (지표상회 단위)"), ml(
            [("리튬1차전지-리튬_스프레드", "(단가 - 탄산리튬 달러) x 10")], "calc", "천불/톤 x 10", "비츠로셀 마진 대용.", zero=True), "calc"),
        card(st("리튬1차전지_단가", "리튬1차전지 수출단가 (천불/톤)"), ml([("리튬1차전지_단가", "HS 8506.50")], "customs", "천불/톤",
                                                                "1kg 당 달러와 같은 숫자."), "customs"),
        card("아연괴 수출 프리미엄 (USD/톤)", ml([("아연괴_수출프리미엄", "아연괴 수출단가 - LME 아연")], "calc", "USD/톤",
                                          "운임·지역 프리미엄 수준. 같은 달 비교.", zero=True), "calc"),
        card("제련수수료 TC (수동, USD/dmt)", ml([("아연_TC", "아연 정광"), ("동_TC", "동 정광")], "manual", "USD/dmt",
                                            "TC 가 오르면 제련사 마진 개선 (광산 공급 여유)."), "manual")]))
    # ---- 4. 수출입
    S.append(section("s4", "4. 수출입 (관세청)", "제련·가공 제품 수출과 원료 수입. 금액 백만달러, 중량 천톤.", [
        card("아연괴·연괴·은·금 수출 (백만달러)", ml([("아연괴수출", "아연괴 (7901)"), ("연괴수출", "연괴 (7801)"), ("은수출", "은 (7106)"),
                                                ("금수출", "금 (7108)")], "customs", "백만달러", "고려아연·영풍 제품."), "customs")]
        + pair("아연괴수출", "customs", "백만달러", "아연괴 수출", *M3) + [
        card("아연괴 수출 중량 (천톤)", ml([("아연괴수출중량", "아연괴 수출 중량")], "customs", "천톤", "가격 효과를 뺀 물량."), "customs"),
        card("동판·알루미늄박·연축전지 수출 (백만달러)", ml([("동판수출", "동판·조 (7409)"), ("알루미늄박수출", "알루미늄박 (7607)"),
                                                     ("납축전지수출", "연축전지")], "customs", "백만달러", "풍산·이구산업, 삼아·조일, 세방전지."),
             "customs"),
        card("원료 수입 중량: 동광·아연광·연광 (천톤)", ml([("동광수입", "동광 (2603)"), ("아연광수입", "아연광 (2608)"), ("연광수입", "연광 (2607)")],
                                                    "customs", "천톤", "제련 가동의 선행 신호."), "customs"),
        card("정제동·알루미늄괴 수입 중량 (천톤)", ml([("정제동수입", "정제동 (7403)"), ("알루미늄괴수입", "알루미늄괴 (7601)")], "customs", "천톤",
                                               "국내 전선·동가공·알루미늄 압연 수요."), "customs"),
        card("수출입 3개월 합 전년비 (%)", ml([("아연괴수출(3M)YoY", "아연괴 수출"), ("동판수출(3M)YoY", "동판 수출"),
                                          ("아연광수입(3M)YoY", "아연광 수입"), ("정제동수입(3M)YoY", "정제동 수입")], "customs", "%", "",
                                         zero=True), "customs")]))
    # ---- 5. 국내 업황
    S.append(section("s5", "5. 국내 업황 (ECOS)", "생산자물가·수출물가(원화)·수출물량지수·가동률 (2020 = 100). 1차 금속은 철강을 포함.", [
        card("비철 생산자물가 (2020 = 100)", ml([("비철금속_PPI", "비철금속괴 및 1차제품"), ("연아연_PPI", "연·아연"), ("알루미늄_PPI", "알루미늄")],
                                             "ecos", "2020 = 100", ""), "ecos"),
        card("비철 수출물가·수입물가 (원화, 2020 = 100)", ml([("비철금속_수출물가", "수출물가 비철"), ("연아연_수출물가", "수출물가 연·아연"),
                                                      ("비철금속괴_수입물가", "수입물가 비철금속괴")], "ecos", "2020 = 100", "원화 기준이라 환율 효과 포함."),
             "ecos")]
        + pair("연아연_수출물량지수", "ecos", "2020=100", "연·아연 수출물량지수", *M3) + [
        card("비철금속괴 수출물량지수 (2020 = 100)", ml([("비철금속괴_수출물량지수", "비철금속괴")], "ecos", "2020 = 100", ""), "ecos"),
        card("1차 비철금속 가동률 (2020 = 100)", ml([("1차비철_가동률지수", "1차 비철금속 제조업")], "ecos", "2020 = 100", "ECOS 901Y035 I32AM2."),
             "ecos"),
        card("1차 금속 생산·출하·재고 (2020 = 100)", ml([("1차금속_생산지수", "생산"), ("1차금속_출하지수", "출하"), ("1차금속_재고지수", "재고")],
                                                  "ecos", "2020 = 100", "철강 포함 (ECOS 901Y032 I11ACO)."), "ecos"),
        card("달러지수 (광의)", ml([("달러지수", "달러지수")], "fred", "2006=100", "달러 강세는 비철 가격 부담."), "fred")]))
    # ---- 6. 선행성
    S.append(section("s6", "6. 지표 -> 주가 (Lead-Lag)", "지표 전년비를 최적 시차만큼 앞당겨 주가 전년비와 겹침 (2012년 이후).", [
        card("아연 가격 -> 고려아연", lambda: c_leadlag(D, "아연_가격YoY", "아연 YoY", "고려아연_주가YoY", "고려아연 주가 YoY", "komis", since),
             "komis", extra_key="아연 -> 고려아연"),
        card("은 가격 -> 고려아연", lambda: c_leadlag(D, "은_가격YoY", "은 YoY", "고려아연_주가YoY", "고려아연 주가 YoY", "komis", since),
             "komis", extra_key="은 -> 고려아연"),
        card("메이저금속지수 -> 영풍", lambda: c_leadlag(D, "메이저금속지수YoY", "메이저금속지수 YoY", "영풍_주가YoY", "영풍 주가 YoY", "calc",
                                                     since), "calc", extra_key="메이저금속지수 -> 영풍"),
        card("동 가격 -> 풍산", lambda: c_leadlag(D, "동_가격YoY", "동 YoY", "풍산_주가YoY", "풍산 주가 YoY", "komis", since), "komis",
             extra_key="동 -> 풍산"),
        card("동 가격 -> LS", lambda: c_leadlag(D, "동_가격YoY", "동 YoY", "LS_주가YoY", "LS 주가 YoY", "komis", since), "komis",
             extra_key="동 -> LS"),
        card("납축전지-납 스프레드 -> 세방전지", lambda: c_leadlag(D, "납축전지-납_스프레드_전년차", "스프레드 전년차", "세방전지_주가YoY",
                                                            "세방전지 주가 YoY", "calc", since), "calc",
             extra_key="납축전지-납 -> 세방전지")]))
    # ---- 7. 주가
    S.append(section("s7", "7. 비철금속 주가", "FinanceDataReader 월말 종가.", [
        card("제련", lambda: c_stocks(D, [("고려아연_주가", "고려아연"), ("영풍_주가", "영풍")]), "price"),
        card("동가공·전선", lambda: c_stocks(D, [("풍산_주가", "풍산"), ("이구산업_주가", "이구산업"), ("대창_주가", "대창"), ("서원_주가", "서원"),
                                              ("LS_주가", "LS")]), "price"),
        card("알루미늄", lambda: c_stocks(D, [("조일알미늄_주가", "조일알미늄"), ("삼아알미늄_주가", "삼아알미늄")]), "price"),
        card("전지 (납축·리튬1차)", lambda: c_stocks(D, [("세방전지_주가", "세방전지"), ("비츠로셀_주가", "비츠로셀")]), "price")]))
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
    top = (f'<section id="s0"><h2>0. 종합 진단</h2><p class="desc">왼쪽 띠 색: 초록 = 강세(업황 우호), 빨강 = 약세, 회색 = 중립·오래된 값. '
           f'★ = 지표상회 비철금속 표에 이름이 나온 지표. 카드마다 최신 월이 다르니 날짜를 함께 볼 것.</p>'
           f'<div class="guide">{esc(GUIDE)}</div><div class="score"><span class="pill g">강세 {n_good}</span><span class="pill b">약세 {n_bad}</span>'
           f'<span class="pill n">데이터 없음 {n_na}</span></div><div class="sig">{"".join(cards)}</div>'
           f'<h2 style="margin-top:16px;font-size:16px">자동 해석</h2><ul class="dx">{dx_html}</ul><div class="grid" style="margin-top:14px">'
           + card("지표 히트맵: 최근 36개월 백분위", lambda: c_heatmap(D, HEATMAP_ROWS), "calc", wide=True) + "</div></section>")

    man_html = _jipyo_table(D, esc) + _manual_table(result.get("manual"), esc)
    snap, logh = _tables(D, log, detail, esc)
    nav = ("<nav>" + "".join(f'<a href="#{a}">{b}</a>' for a, b in [
        ("s0", "종합"), ("s1", "비철 가격"), ("s2", "귀금속·희유"), ("s3", "제품·스프레드"), ("s4", "수출입"), ("s5", "국내 업황"),
        ("s6", "선행성"), ("s7", "주가"), ("s11", "지표상회 표"), ("s8", "수동 입력"), ("s9", "스냅샷"), ("s10", "로그")]) + "</nav>")
    latest = max((s.dropna().index.max() for s in D.s.values() if len(s.dropna())), default=None)
    head = (f'<header><h1>{esc(title)}</h1><div class="sub">생성 {_dt.datetime.now():%Y-%m-%d %H:%M} | '
            f'데이터 최신 {latest:%Y-%m} | 지표 {len(D.s)}개 | 차트 {len(specs)}개 | 기준: 지표상회 업종지표 비철금속</div></header>'
            if latest is not None else f'<header><h1>{esc(title)}</h1><div class="sub">데이터 없음</div></header>')
    doc = ("<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
           f"<title>{esc(title)}</title><script src='{PLOTLY_CDN}'></script><style>{CSS}</style></head><body>"
           + head + nav + "<main>" + top + "".join(S) + man_html + snap + logh +
           "</main><footer>nonferrous_dashboard_v3 | 데이터: nonferrous_indicator_builder_v3 (KOMIS·관세청·ECOS·FRED, investar)</footer>"
           "<script>const SPECS = " + json.dumps(specs, ensure_ascii=False) + ";" + JS + "</script></body></html>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


JIPYO_COLS = [  # 지표상회 비철금속 표 열 (이름, 단위, 소수 자리)
    ("메이저금속지수", "pt", 2), ("아연_가격", "USD/톤", 0), ("동_가격", "USD/톤", 0), ("니켈_가격", "USD/톤", 0), ("납_가격", "USD/톤", 0),
    ("알루미늄_가격", "USD/톤", 0), ("금_가격", "USD/troz", 0), ("코발트_가격", "USD/톤", 0), ("리튬_가격", "RMB/kg", 0),
    ("납축전지_단가", "USD/톤", 0), ("리튬1차전지_단가", "천불/톤", 1), ("납축전지-납_스프레드", "1M lag", 0),
    ("리튬1차전지-리튬_스프레드", "x10", 0)]


def _jipyo_table(D: Data, esc, months: int = 24) -> str:
    """지표상회 비철금속 표와 같은 열·단위 (최근 months 개월, 최신 달이 위)."""
    ser = {c: D.opt(c) for c, _, _ in JIPYO_COLS}
    idx = sorted({i for s in ser.values() if s is not None for i in s.index}, reverse=True)[:months]
    if not idx:
        return ""
    head = "".join(f'<th>{esc(c)}<br><span style="font-weight:400;color:#888">{esc(u)}</span></th>' for c, u, _ in JIPYO_COLS)
    body = ""
    for d in idx:
        cells = ""
        for c, _, k in JIPYO_COLS:
            s = ser[c]
            v = s.get(d, float("nan")) if s is not None else float("nan")
            cells += f"<td>{'-' if pd.isna(v) else f'{v:,.{k}f}'}</td>"
        body += f'<tr><td class="l">{d:%Y/%m}</td>{cells}</tr>'
    return ('<section id="s11"><h2>지표상회 비철금속 표 (최근 24개월)</h2><p class="desc">지표상회 \'22.5월호 비철금속 표와 같은 열 순서·단위. '
            '노트북의 check_jipyo_sample() 로 2016/01~05 값과 비교할 수 있음. - = 아직 자료 없음.</p>'
            '<div class="tbl"><table><tr><th class="l">월</th>' + head + '</tr>' + body + '</table></div></section>')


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
    return ('<section id="s8"><h2>8. 수동 입력 현황</h2><p class="desc">nonferrous_manual_input_v1.csv. 빨간 0 = 아직 입력 안 함. '
            'series 이름을 양식 그대로 쓰고 날짜는 그 값의 기준월 말일.</p>'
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
    snap = ('<section id="s9"><h2>9. 지표 스냅샷</h2><p class="desc">시리즈 키 = 공용 저장소(kr_industry_indicator_*)의 키. '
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
    logh = ('<section id="s10"><h2>10. 수집 로그</h2><div class="grid"><div class="card wide"><h3>수집원별</h3><table><tr><th class="l">수집원</th>'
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

