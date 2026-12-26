# -*- coding: utf-8 -*-
"""
steel_dashboard_v4.py -- 철강 업황 대시보드 (v4, 2026-12-26)

v4 변경: 엔진 v5 의 단가 점검과 함께 씀. 한 차트의 선들 크기가 15배 넘게 다르면 로그 축으로 바꾸고 설명에 적음
        (한 선이 튀어 나머지가 바닥에 한 줄로 붙는 것 방지). 수집 로그에 '단가 점검' 내용이 보임

v3 변경: 원재료 = KOMIS 철광석·원료탄(연료탄 참고)·관세청 고철(7204, 720449), 미국 철강 PPI 세부 카드,
        중국은 수동 입력 전까지 공란(선물 카드는 CHINA_FUTURES=True 일 때만), 선행성 '중국 선물' -> '미국 강재 PPI'

v2 변경: 1차철강 생산·출하·재고 -> 1차금속_* 이름 (엔진 v2, ECOS 901Y032 I11ACO), 1차 철강 가동률 추가

입력: steel_indicator_builder_v1 의 결과 dict (long, meta, log, log_detail, raw, manual) 또는 저장된 CSV
출력: HTML 1개 (Plotly CDN). 다른 업종 대시보드와 같은 틀 (빈 달 선 끊기, 한 차트에 y축 하나)

  0. 종합       : 신호 카드, 자동 해석, 지표 히트맵 (최근 36개월 백분위, 원가·수입·중국 증산은 역방향)
  1. 가격       : ★열연-철광석(3M lag), ★철근-고철, 판재·봉형강 단가, 가공 스프레드, 한중 열연 가격차, ★철강 PPI
  2. 생산·수요  : ★중국·한국 조강, 열연·철근·★강관 생산량, 1차철강 지수, ★건설수주, 기계류·가전, ★리그 수
  3. 원재료     : ★철광석, ★유연탄, 고철 수입가, 수입물가, 페로바나듐·전극봉, 아연·니켈
  4. 중국       : 선물 월평균·일봉, 선물 마진, 가동률·재고(수동)
  5. 수출입     : ★강관 수출(전체·미국), 와이어로프·컬러강판 수출, 열연·철근·고철 수입 중량, 열연 수입국
  6. 선행성     : 지표 -> 주가 (시차별 상관)
  7. 주가       : 고로·전기로, 특수강, 컬러강판, 강관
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
    "market": "python steel_market_collector_v1.py --probe 로 사이트 응답 확인 후 실행 (중국 선물·리그 수). 리그 수는 매주 돌려야 쌓인다.",
    "customs": "관세청 키(KEYS['CUSTOMS'] 또는 ODPD) 확인. 수출입 V7 HS 목록에 해당 코드를 추가하면 DB 에서 바로 읽음.",
    "customs_c": "kcs_country_trade_v1 에 HS·국가를 등록하거나 관세청 키 확인 (국가별 nitemtrade API 로 보충).",
    "fred": "FRED_data_by_FDR 에 시리즈 추가 또는 인터넷 연결 확인 (키 없이 fredgraph.csv 로도 받음).",
    "ecos": "KEYS['ECOS_API_KEY'] 확인. 코드 자동 탐색이 실패하면 cfg['ECOS_CODES'] = {'철강_PPI': ('통계표', '항목')}.",
    "komis": "Base_Metal_download (KOMIS) 실행. 철광석 광종이 없으면 FRED 철광석으로 대체됨.",
    "worldsteel": "worldsteel_crude_steel_v1.py 실행 또는 수동 CN_조강생산 / KR_조강생산 입력.",
    "kosis": "KOSIS_API 등록표에 표 추가 (건설수주 DT_1G1B002, 소매판매 DT_1K41012, 품목별 광공업 생산량) 또는 수동 KOSA_* 입력.",
    "raw": "엔진 결과의 raw(선물 일봉·리그 주간)가 비어 있음 -> 수집기 실행 후 엔진 다시 실행.",
    "manual": "steel_manual_input_v1.csv 에 리포트 값을 옮겨 적기 (series 이름은 양식 그대로).",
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


AUTO_LOG_RATIO = 15.0   # 한 차트 선들의 중앙값 차이가 이보다 크면 로그 축


def multi_lines(D: Data, items: Sequence[Tuple[str, str]], src: str, since: str, ytitle: str = "",
                zero: bool = False, ylog: bool = False, height: int = 320, rebase: Optional[str] = None) -> dict:
    """rebase='2020' 이면 그 해 평균 = 100 (단위가 다른 지표를 같은 축에)."""
    data, meds, mins = [], [], []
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
        meds.append(float(s.abs().median()))
        mins.append(float(s.min()))
    if not data:
        raise Missing(src, ", ".join(x[0] for x in items))
    auto = (not ylog and not zero and len(meds) > 1 and min(mins) > 0 and min(meds) > 0
            and max(meds) / min(meds) > AUTO_LOG_RATIO)
    lay = layout(height, ytitle, zero=zero, legend=len(items) > 1, ylog=ylog or auto)
    if rebase:
        hline(lay, 100)
    return {"data": data, "layout": lay, "autolog": bool(auto)}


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
            "note": "각 칸 = 그 달 값의 2010년 이후(자료 시작 이후) 백분위. 파랑일수록 철강사에 우호적 (가격·스프레드·수요 높음, (역) 표시는 원가·중국 증산·수입이 낮을수록 파랑). 빈 칸 = 자료 없음."}



# =============================================================================
# 철강 전용: 신호·해석
# =============================================================================
SIGNALS = [  # (라벨, 지표, 단위, 종류, ★)  pos = 전년비 + 면 우호, neg = 오르면 불리, lvl = 백분위 60 이상 우호 / 40 이하 부진
    ("열연-철광석 스프레드", "열연-철광석(3M_lagging)", "USD/톤", "lvl", 1),
    ("철근-고철 스프레드", "철근-고철", "USD/톤", "lvl", 1),
    ("열연 단가 YoY", "열연_단가YoY", "%", "pos", 1),
    ("철근 단가 YoY", "철근_단가YoY", "%", "pos", 1),
    ("철강 PPI YoY (한국)", "철강_PPIYoY", "%", "pos", 1),
    ("철강 PPI YoY (미국)", "미국_철강PPIYoY", "%", "pos", 1),
    ("미국 강재 PPI YoY", "미국_강재PPIYoY", "%", "pos", 1),
    ("중국 열연 현물 YoY (수동)", "중국_열연현물가YoY", "%", "pos", 1),
    ("중국 조강 3M YoY (감산 = 우호)", "중국_조강생산(3M)YoY", "%", "neg", 1),
    ("한국 조강 YoY", "한국_조강생산YoY", "%", "pos", 1),
    ("건설수주 3M YoY", "건설수주액(3M)YoY", "%", "pos", 1),
    ("미국 시추 생산 YoY", "미국_시추생산지수YoY", "%", "pos", 1),
    ("미국 리그 수 YoY", "미국_리그수YoY", "%", "pos", 1),
    ("철광석 YoY (원가)", "철광석가격YoY", "%", "neg", 1),
    ("유연탄 YoY (원가)", "유연탄가격YoY", "%", "neg", 1),
    ("강관 수출 3M YoY", "강관수출(3M)YoY", "%", "pos", 1),
    ("강관 대미 수출 3M YoY", "강관수출_미국(3M)YoY", "%", "pos", 1),
    ("열연 수입 중량 3M YoY", "열연_수입중량(3M)YoY", "%", "neg", 0),
    ("1차금속 출하-재고", "1차금속_출하재고순환", "%p", "pos", 0),
]
HEATMAP_ROWS = [
    ("열연-철광석(3M_lagging)", "★ 열연-철광석 스프레드", 1), ("철근-고철", "★ 철근-고철 스프레드", 1),
    ("열연_단가", "★ 열연 단가", 1), ("철근_단가", "★ 철근 단가", 1), ("철강_PPI", "★ 철강 PPI (한국)", 1),
    ("미국_철강PPI", "★ 철강 PPI (미국)", 1), ("미국_강재PPI", "★ 강재 PPI (미국)", 1), ("중국_열연현물가", "★ 중국 열연 현물 (수동)", 1),
    ("중국_조강생산(3M)YoY", "★ 중국 조강 3M YoY (역)", -1), ("한국_조강생산YoY", "★ 한국 조강 YoY", 1),
    ("건설수주액(3M)YoY", "★ 건설수주 3M YoY", 1), ("미국_시추생산지수", "★ 미국 시추 생산", 1),
    ("철광석가격", "★ 철광석 (역)", -1), ("유연탄가격", "★ 유연탄 (역)", -1), ("고철_수입가", "★ 고철 수입가 (역)", -1),
    ("강관수출(3M)YoY", "★ 강관 수출 3M YoY", 1), ("강관수출_미국(3M)YoY", "★ 강관 대미 3M YoY", 1),
    ("열연_수입중량(3M)YoY", "열연 수입 3M YoY (역)", -1), ("1차금속_출하재고순환", "1차금속 출하-재고", 1),
]
GUIDE = ("지표상회 8.철강: 가격(열연-철광석·철근-고철 스프레드, 품목별 단가, 철강 PPI), 생산량(중국·한국 조강, 열연·철근·강관), "
         "수요(건설수주, 기계류 내수출하, 가전 판매, 미국 리그 수), 원재료(철광석·유연탄·고철), 중국(가동률·재고), "
         "수입중량(열연·철근·고철). 자동 수집: 관세청 HS(단가 = 금액/중량), FRED(미국 철강 PPI), ECOS, KOMIS(철광석·원료탄), "
         "worldsteel, KOSIS, Baker Hughes. 중국 철강(현물가·가동률·재고)은 애널리스트 자료를 수동 입력하기 전까지 공란. "
         "철강협회 품목 생산량은 KOSIS 미등록 시 수동.")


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

    t = join([("열연-철광석(3M_lagging)", "열연-철광석 스프레드", "{:,.0f}달러/톤"), ("열연-철광석(3M_lagging)_전년차", "전년 대비", "{:+,.0f}"),
              ("철근-고철", "철근-고철", "{:,.0f}달러/톤"), ("철근-고철_전년차", "전년 대비", "{:+,.0f}"),
              ("컬러강판-냉연", "컬러-냉연", "{:,.0f}"), ("강관-열연", "강관-열연", "{:,.0f}")],
             ". 스프레드는 제품 수출단가에서 원료비(철광석 1.6톤, 3개월 시차)를 뺀 값이라 실제 롤마진의 방향만 본다.")
    if t:
        out.append(("스프레드", t))
    t = join([("열연_단가YoY", "열연 단가 YoY", "{:+.1f}%"), ("철근_단가YoY", "철근 단가 YoY", "{:+.1f}%"),
              ("철강_PPIYoY", "한국 철강 PPI YoY", "{:+.1f}%"), ("미국_철강PPIYoY", "미국 철강 PPI YoY", "{:+.1f}%"),
              ("한중_열연가격차", "한중 열연 가격차", "{:+,.0f}달러/톤")],
             ". 한중 가격차가 벌어지면 중국산 수입이 늘어 국내 가격 인상이 어렵다.")
    if t:
        out.append(("가격", t))
    t = join([("중국_열연현물가YoY", "중국 열연 현물 YoY", "{:+.1f}%"), ("중국_열연선물YoY", "중국 열연 선물 YoY", "{:+.1f}%"),
              ("중국_조강생산(3M)YoY", "중국 조강 3M YoY", "{:+.1f}%"), ("중국_고로가동률", "고로 가동률", "{:.1f}%"),
              ("중국_열연재고YoY", "열연 재고 YoY", "{:+.1f}%")],
             ". 감산(조강 YoY -)은 아시아 철강 가격에 우호적. 현물가·가동률·재고는 리포트 값 입력 후 표시.")
    if t:
        out.append(("중국", t))
    t = join([("한국_조강생산YoY", "한국 조강 YoY", "{:+.1f}%"), ("건설수주액(3M)YoY", "건설수주 3M YoY", "{:+.1f}%"),
              ("기계류_내수출하지수(3M)YoY", "기계류 내수출하 3M YoY", "{:+.1f}%"), ("가전_소매판매지수(3M)YoY", "가전 판매 3M YoY", "{:+.1f}%"),
              ("1차금속_출하재고순환", "1차금속 출하-재고", "{:+.1f}%p")],
             ". 건설수주는 철근·형강 수요를 1년가량 앞선다.")
    if t:
        out.append(("수요", t))
    t = join([("미국_리그수", "미국 리그 수", "{:,.0f}기"), ("미국_시추생산지수YoY", "미국 시추 생산 YoY", "{:+.1f}%"),
              ("WTIYoY", "WTI YoY", "{:+.1f}%"), ("강관수출(3M)YoY", "강관 수출 3M YoY", "{:+.1f}%"),
              ("강관수출_미국(3M)YoY", "대미 3M YoY", "{:+.1f}%"), ("강관수출_미국비중", "미국 비중", "{:.1f}%")],
             ". 유가 -> 리그 수 -> 유정용 강관(OCTG) 수출 순으로 3~6개월씩 늦게 움직인다.")
    if t:
        out.append(("강관·에너지", t))
    t = join([("철광석가격YoY", "철광석 YoY", "{:+.1f}%"), ("유연탄가격YoY", "유연탄 YoY", "{:+.1f}%"),
              ("고철_수입가YoY", "고철 수입가 YoY", "{:+.1f}%"), ("미국_고철PPIYoY", "미국 고철 PPI YoY", "{:+.1f}%"),
              ("열연_수입중량(3M)YoY", "열연 수입 3M YoY", "{:+.1f}%"),
              ("고철_수입중량(3M)YoY", "고철 수입 3M YoY", "{:+.1f}%")],
             ". 원료 가격이 내리고 제품 단가가 버티면 스프레드가 넓어진다.")
    if t:
        out.append(("원재료·수입", t))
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
    if kind in ("pos", "neg"):          # neg = 오르면 철강사에 불리 (원가·중국 공급·수입)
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


def build_dashboard(result: Dict[str, pd.DataFrame], out_path, title: str = "철강 업황 대시보드",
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
            if sp.pop("autolog", False):
                sp["note"] += " (선마다 크기가 많이 달라 로그 축)"
            return sp
        return f

    def st(nm, ttl):
        return star_title(D, nm, ttl)

    M3 = ("(3M)YoY", "3개월 합 전년비")
    S = []
    # ---- 1. 가격·스프레드
    S.append(section("s1", "1. 가격·스프레드 (표 '철강제품 가격')", "국내 제품 가격은 관세청 HS 수출단가(수출액/중량, USD/톤)로 대신한다. "
                     "스프레드 = 제품 단가 - 원료비. 철광석은 3개월 늦게 원가에 들어간다고 보고 앞당겨 뺀다.", [
        card(st("열연-철광석(3M_lagging)", "열연 - 철광석 (3M lagging, USD/톤)"), ml(
            [("열연-철광석(3M_lagging)", "열연 - 1.6 x 철광석(3M 전)"), ("열연-원료(3M_lagging)", "열연 - (1.6 x 철광석 + 0.7 x 유연탄)")],
            "calc", "USD/톤", "고로 롤마진 대용.", zero=True), "calc"),
        card(st("열연_단가", "열연 단가: 한국 수출·수입 vs 중국 (USD/톤)"), ml(
            [("열연_단가", "열연 수출단가 (HS 7208)"), ("열연_수입단가", "열연 수입단가"), ("중국_열연선물_USD", "중국 열연 선물 (USD, 세전)"),
             ("중국_열연현물가", "중국 열연 현물 (수동)")], "customs", "USD/톤", "중국 선물은 위안/달러 환산 후 증치세 13% 제외."), "customs"),
        card(st("철근-고철", "철근 - 고철 (USD/톤)"), ml(
            [("철근-고철", "철근 - 고철"), ("합금강-고철", "합금강 - 고철")], "calc", "USD/톤",
            "전기로 롤마진 대용 (철근 수출단가 - 고철 수입단가).", zero=True), "calc"),
        card(st("철근_단가", "철근 단가 vs 고철 수입가 (USD/톤)"), ml(
            [("철근_단가", "철근 수출단가 (HS 7214.20)"), ("고철_수입가", "고철 수입단가 (HS 7204)")], "customs", "USD/톤", ""), "customs"),
        card("판재류 수출단가 (USD/톤)", ml(
            [("열연_단가", "열연"), ("냉연_단가", "냉연"), ("아연도강판_단가", "아연도"), ("컬러강판_단가", "컬러"), ("합금강_단가", "합금강")],
            "customs", "USD/톤", "소량 거래 달의 튀는 단가는 12개월 중앙값의 1/4~4배 밖이면 지움."), "customs"),
        card("봉형강·선재·강관 수출단가 (USD/톤)", ml(
            [("철근_단가", "철근"), ("선재_단가", "선재"), ("강관_단가", "강관"), ("와이어로프_단가", "와이어로프")],
            "customs", "USD/톤", ""), "customs"),
        card("가공 스프레드 (USD/톤)", ml(
            [("컬러강판-냉연", "컬러 - 냉연"), ("아연도강판-냉연", "아연도 - 냉연"), ("냉연-열연", "냉연 - 열연"), ("강관-열연", "강관 - 열연")],
            "calc", "USD/톤", "냉연·도금·컬러·강관 업체의 가공 마진 대용.", zero=True), "calc"),
        card(st("한중_열연가격차", "한국 - 중국 열연 가격차 (USD/톤)"), ml(
            [("한중_열연가격차", "한국 수출단가 - 중국 열연")], "calc", "USD/톤", "클수록 중국산 열연 유입 압력.", zero=True), "calc"),
        card(st("철강_PPI", "철강 생산자물가: 한국 vs 미국 (2020 = 100)"), ml(
            [("철강_PPI", "한국 1차 철강제품 (ECOS)"), ("미국_철강PPI", "미국 Iron and steel (FRED)"), ("미국_강재PPI", "미국 강재")],
            "ecos", "2020 = 100", "", rebase="2020"), "ecos")]
        + pair("철강_PPI", "ecos", "2020=100", "한국 철강 PPI") + pair("미국_철강PPI", "fred", "1982=100", "미국 철강 PPI") + [
        card("미국 철강 PPI 세부 (FRED, 2020 = 100)", ml(
            [("미국_강재PPI", "강재 (WPU1017)"), ("미국_열연봉형강PPI", "열연 봉·후판·형강 (WPU101704)"), ("미국_냉연PPI", "냉연 (WPU101707)"),
             ("미국_강관PPI", "강관 (WPU101706)"), ("미국_제철소PPI", "제철소 산업 (PCU331110)")], "fred", "2020 = 100",
            "미국 강재 가격은 관세(232조) 영향을 그대로 받는다. 강관 PPI 는 한국 강관 대미 수출 단가와 같이 본다.", rebase="2020"), "fred"),
        card("품목별 생산자물가 (2020 = 100)", ml(
            [("열연_PPI", "열연"), ("냉연_PPI", "냉연"), ("철근_PPI", "철근"), ("강관_PPI", "강관")], "ecos", "2020 = 100", "",
            rebase="2020"), "ecos")]))
    # ---- 2. 생산·수요
    S.append(section("s2", "2. 생산·수요 (표 '생산량')", "조강 = worldsteel 월간 보도자료. 품목 생산량은 KOSIS 품목별 광공업 생산량(등록 시) 또는 "
                     "철강협회 수동. 수요 = 건설수주(KOSIS), 기계류 내수출하(ECOS), 가전 판매(KOSIS), 미국 리그 수(Baker Hughes).", [
        *pair("중국_조강생산", "worldsteel", "백만톤", "중국 조강생산", *M3),
        *pair("한국_조강생산", "worldsteel", "백만톤", "한국 조강생산"),
        card("품목 생산량: 열연·철근·강관 (천톤)", ml(
            [("열연_생산량", "열연"), ("철근_생산량", "철근"), ("강관_생산량", "강관")], "kosis", "천톤", ""), "kosis"),
        card("1차 금속 생산·출하·재고 지수 (2020 = 100)", ml(
            [("1차금속_생산지수", "생산"), ("1차금속_출하지수", "출하"), ("1차금속_재고지수", "재고")], "ecos", "2020 = 100",
            "ECOS 901Y032 1차 금속 (철강+비철). 1차 철강 단독 지수는 ECOS 에 없음."), "ecos"),
        card("1차 금속 출하 - 재고 증가율 (%p)", ml([("1차금속_출하재고순환", "출하 YoY - 재고 YoY")], "calc", "%p",
                                             "플러스 = 재고 소진 국면.", zero=True), "calc"),
        card("1차 철강 가동률 (2020 = 100)", ml([("1차철강_가동률지수", "1차 철강 제조업")], "ecos", "2020 = 100",
                                           "ECOS 901Y035 I32AM1 (원지수)."), "ecos")]
        + pair("건설수주액", "kosis", "", "건설수주액", *M3) + [
        card("기계류 내수출하·가전 판매 (3개월 합 전년비, %)", ml(
            [("기계류_내수출하지수(3M)YoY", "기계류 내수출하"), ("가전_소매판매지수(3M)YoY", "가전 소매판매 (불변)")], "ecos", "%", "",
            zero=True), "ecos"),
        card(st("미국_리그수", "미국 리그 수 (월평균, 기)"), ml(
            [("미국_리그수", "미국 리그 수")], "market", "기",
            "Baker Hughes 개요 화면은 최신 주만 보여 주므로 수집기를 매주 돌려 쌓는다 (과거는 수동 RIG_US)."), "market"),
        card("Baker Hughes 리그 수 (주간 원자료)", lambda: c_raw(D, [("rig|US", "미국"), ("rig|CANADA", "캐나다")], months=24,
                                                           ytitle="기"), "raw"),
        card(st("미국_시추생산지수", "미국 시추 생산 vs WTI (2020 = 100)"), ml(
            [("미국_시추생산지수", "원유·가스정 시추 (산업생산)"), ("WTI", "WTI")], "fred", "2020 = 100",
            "리그 수의 과거 대용. 유가가 3~6개월 앞선다.", rebase="2020"), "fred")]))
    # ---- 3. 원재료
    S.append(section("s3", "3. 원재료 (표 '원재료')", "철광석·유연탄 = 광물자원공사 KOMIS (USD/톤, 지표상회와 같은 출처; 철광석이 빈 달은 FRED IMF 로 채움), "
                     "고철 = 관세청 HS 7204 수입단가 (USD/톤). 철광석·원료탄 수입단가도 관세청.", [
        card(st("철광석가격", "철광석 (USD/톤)"), ml(
            [("철광석가격", "철광석 (KOMIS 호주 분광 62% CNF 중국)"), ("철광석_수입가", "한국 수입단가 (HS 2601)")], "komis", "USD/톤",
            "출처는 카드 아래 출처 줄 참고 (KOMIS 가 없으면 FRED IMF)."), "komis")]
        + pair("철광석가격", "komis", "USD/톤", "철광석") + [
        card(st("유연탄가격", "유연탄: 원료탄·연료탄 (USD/톤)"), ml(
            [("유연탄가격", "원료탄 Coking (KOMIS)"), ("연료탄가격", "연료탄 Thermal (KOMIS)"), ("원료탄_수입가", "역청탄 수입단가 (HS 2701.12)"),
             ("호주석탄가격", "호주 석탄 (IMF)")], "komis", "USD/톤", "고로에는 원료탄이 들어간다."), "komis")]
        + pair("유연탄가격", "komis", "USD/톤", "원료탄") + pair("고철_수입가", "customs", "USD/톤", "고철 수입단가") + [
        card("고철: 수입단가 vs 미국 고철 PPI", ml(
            [("고철_수입가", "HS 7204 전체 (USD/톤)"), ("고철_수입가_기타", "HS 720449 기타 철스크랩 (USD/톤)"),
             ("미국_고철PPI", "미국 고철 PPI (WPU1012)")], "customs", "2020 = 100",
            "HS 7204 전체에는 스테인리스 스크랩이 섞여 있어 720449 와 같이 본다. 국내 고철 시세는 무료 공개원이 없어 수입단가로 대신한다.",
            rebase="2020"), "customs"),
        card("철광석·유연탄 수입물가 (원화, 전년비 %)", ml(
            [("철광석_수입물가YoY", "철광석"), ("유연탄_수입물가YoY", "유연탄")], "ecos", "%", "", zero=True), "ecos"),
        card("부원료: 페로바나듐·흑연전극봉 수입단가 (2020 = 100)", ml(
            [("페로바나듐_수입가", "페로바나듐 (HS 7202.92)"), ("전극봉_수입가", "흑연전극 (HS 8545.11)")], "customs", "2020 = 100", "",
            rebase="2020"), "customs"),
        card("아연·니켈 (2020 = 100)", ml([("아연가격", "아연 (도금 원가)"), ("니켈가격", "니켈 (스테인리스)")], "komis", "2020 = 100", "",
                                          rebase="2020"), "komis")]))
    # ---- 4. 중국
    china_fut = D.opt("중국_열연선물") is not None
    S.append(section("s4", "4. 중국 (표 '중국 가동율·재고')", "중국 철강 현물가·가동률·재고는 애널리스트 리포트 값을 수동 입력하기 전까지 공란 "
                     "(steel_manual_input_v1.csv 의 CN_열연현물·CN_가동률·CN_열연재고·CN_철근재고). "
                     + ("중국 선물(CHINA_FUTURES=True) 켜짐." if china_fut else "중국 선물 수집은 꺼 둠 (노트북 CHINA_FUTURES=True 로 켬)."), [
        card(st("중국_열연현물가", "중국 열연 현물가 (USD/톤, 수동)"), ml(
            [("중국_열연현물가", "중국 열연 현물 (리포트)"), ("열연_단가", "한국 열연 수출단가 (비교)")], "manual", "USD/톤", ""), "manual"),
        card("중국 고로 가동률 (%, 수동)", ml([("중국_고로가동률", "가동률")], "manual", "%", ""), "manual"),
        card("중국 열연·철근 사회재고 (만톤, 수동)", ml([("중국_열연재고", "열연"), ("중국_철근재고", "철근")], "manual", "만톤", ""), "manual"),
        card("세계 조강 중 중국 비중 (%)", ml([("중국_조강비중", "중국 / 세계")], "calc", "%", "worldsteel 공개 자료."), "calc")]
        + ([card(st("중국_열연선물", "중국 철강 선물 월평균 (위안/톤)"), ml(
            [("중국_열연선물", "열연 (SHFE)"), ("중국_철근선물", "철근 (SHFE)")], "market", "CNY/톤", ""), "market"),
            card(st("중국_열연마진", "중국 선물 마진 (위안/톤)"), ml(
                [("중국_열연마진", "열연 - 1.6 x 철광석 - 0.5 x 코크스"), ("중국_철근마진", "철근 - 1.6 x 철광석 - 0.5 x 코크스")], "calc",
                "CNY/톤", "가공비 미차감 이론값.", zero=True), "calc")] if china_fut else [])))
    # ---- 5. 수출입
    S.append(section("s5", "5. 수출입 (표 '수출금액·수입중량')", "관세청 품목별(V7 DB -> API), 국가별(kcs_country_trade DB -> nitemtrade API).", [
        card(st("강관수출", "강관 수출금액: 전체 vs 미국 (백만달러)"), ml(
            [("강관수출", "전체 (7304+7305+7306)"), ("강관수출_미국", "미국")], "customs", "백만달러", ""), "customs")]
        + pair("강관수출_미국", "customs_c", "백만달러", "강관 대미 수출", *M3) + [
        card("강관 수출 중 미국 비중 (%)", ml([("강관수출_미국비중", "미국 / 전체")], "calc", "%", "관세·쿼터 변화가 그대로 보인다."), "calc"),
        card("와이어로프·컬러강판·열연 수출금액 (백만달러)", ml(
            [("와이어로프수출", "와이어로프"), ("컬러강판수출", "컬러강판"), ("열연수출", "열연")], "customs", "백만달러", ""), "customs"),
        card("수입 중량: 열연·철근·고철 (천톤)", ml(
            [("열연_수입중량", "열연"), ("철근_수입중량", "철근"), ("고철_수입중량", "고철")], "customs", "천톤", ""), "customs"),
        card("열연 수입: 중국·일본 (천톤)", ml(
            [("열연수입_중국", "중국산"), ("열연수입_일본", "일본산")], "customs_c", "천톤", ""), "customs_c"),
        card("열연 수입 3개월 합 전년비 (%)", ml([("열연_수입중량(3M)YoY", "열연 수입 중량")], "customs", "%", "", zero=True), "customs")]))
    # ---- 6. 선행성
    S.append(section("s6", "6. 지표 -> 주가 (Lead-Lag)", "지표 변화를 최적 시차만큼 앞당겨 주가 전년비와 겹침 (2012년 이후).", [
        card("열연 단가 -> POSCO홀딩스", lambda: c_leadlag(D, "열연_단가YoY", "열연 단가 YoY", "POSCO홀딩스_주가YoY",
                                                         "POSCO홀딩스 주가 YoY", "customs", since), "customs",
             extra_key="열연 단가 -> POSCO홀딩스"),
        card("열연-철광석 스프레드 -> 현대제철", lambda: c_leadlag(D, "열연-철광석(3M_lagging)_전년차", "스프레드 전년차",
                                                             "현대제철_주가YoY", "현대제철 주가 YoY", "calc", since), "calc",
             extra_key="열연-철광석 -> 현대제철"),
        card("미국 강재 PPI -> POSCO홀딩스", lambda: c_leadlag(D, "미국_강재PPIYoY", "미국 강재 PPI YoY", "POSCO홀딩스_주가YoY",
                                                            "POSCO홀딩스 주가 YoY", "fred", since), "fred",
             extra_key="미국 강재 PPI -> POSCO홀딩스"),
        card("철근-고철 -> 대한제강", lambda: c_leadlag(D, "철근-고철_전년차", "철근-고철 전년차", "대한제강_주가YoY",
                                                      "대한제강 주가 YoY", "calc", since), "calc", extra_key="철근-고철 -> 대한제강"),
        card("건설수주 -> 한국철강", lambda: c_leadlag(D, "건설수주액(3M)YoY", "건설수주 3M YoY", "한국철강_주가YoY",
                                                    "한국철강 주가 YoY", "kosis", since), "kosis", extra_key="건설수주 -> 한국철강"),
        card("미국 시추 -> 세아제강", lambda: c_leadlag(D, "미국_시추생산지수YoY", "미국 시추 생산 YoY", "세아제강_주가YoY",
                                                     "세아제강 주가 YoY", "fred", since), "fred", extra_key="미국 시추 -> 세아제강")]))
    # ---- 7. 주가
    S.append(section("s7", "7. 철강 주가", "FinanceDataReader 월말 종가.", [
        card("고로·전기로", lambda: c_stocks(D, [("POSCO홀딩스_주가", "POSCO홀딩스"), ("현대제철_주가", "현대제철"),
                                              ("동국제강_주가", "동국제강"), ("대한제강_주가", "대한제강"), ("한국철강_주가", "한국철강")]), "price"),
        card("특수강·선재", lambda: c_stocks(D, [("세아베스틸지주_주가", "세아베스틸지주"), ("세아특수강_주가", "세아특수강"),
                                              ("고려제강_주가", "고려제강")]), "price"),
        card("컬러강판", lambda: c_stocks(D, [("동국씨엠_주가", "동국씨엠"), ("KG스틸_주가", "KG스틸")]), "price"),
        card("강관", lambda: c_stocks(D, [("세아제강_주가", "세아제강"), ("휴스틸_주가", "휴스틸"), ("넥스틸_주가", "넥스틸"),
                                        ("하이스틸_주가", "하이스틸")]), "price")]))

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
           f'★ = 지표상회 8.철강 표에 이름이 나온 지표. 카드마다 최신 월이 다르니 날짜를 함께 볼 것.</p>'
           f'<div class="guide">{esc(GUIDE)}</div><div class="score"><span class="pill g">강세 {n_good}</span><span class="pill b">약세 {n_bad}</span>'
           f'<span class="pill n">데이터 없음 {n_na}</span></div><div class="sig">{"".join(cards)}</div>'
           f'<h2 style="margin-top:16px;font-size:16px">자동 해석</h2><ul class="dx">{dx_html}</ul><div class="grid" style="margin-top:14px">'
           + card("지표 히트맵: 최근 36개월 백분위", lambda: c_heatmap(D, HEATMAP_ROWS), "calc", wide=True) + "</div></section>")

    man_html = _manual_table(result.get("manual"), esc)
    snap, logh = _tables(D, log, detail, esc)
    nav = ("<nav>" + "".join(f'<a href="#{a}">{b}</a>' for a, b in [
        ("s0", "종합"), ("s1", "가격·스프레드"), ("s2", "생산·수요"), ("s3", "원재료"), ("s4", "중국"), ("s5", "수출입"),
        ("s6", "선행성"), ("s7", "주가"), ("s8", "수동 입력"), ("s9", "스냅샷"), ("s10", "로그")]) + "</nav>")
    latest = max((s.dropna().index.max() for s in D.s.values() if len(s.dropna())), default=None)
    head = (f'<header><h1>{esc(title)}</h1><div class="sub">생성 {_dt.datetime.now():%Y-%m-%d %H:%M} | '
            f'데이터 최신 {latest:%Y-%m} | 지표 {len(D.s)}개 | 차트 {len(specs)}개 | 기준: 지표상회 업종지표 8.철강</div></header>'
            if latest is not None else f'<header><h1>{esc(title)}</h1><div class="sub">데이터 없음</div></header>')
    doc = ("<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
           f"<title>{esc(title)}</title><script src='{PLOTLY_CDN}'></script><style>{CSS}</style></head><body>"
           + head + nav + "<main>" + top + "".join(S) + man_html + snap + logh +
           "</main><footer>steel_dashboard_v4 | 데이터: steel_indicator_builder_v5 + steel_market_collector_v1 (investar)</footer>"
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
    return ('<section id="s8"><h2>8. 수동 입력 현황</h2><p class="desc">steel_manual_input_v1.csv. 빨간 0 = 아직 입력 안 함. '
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

