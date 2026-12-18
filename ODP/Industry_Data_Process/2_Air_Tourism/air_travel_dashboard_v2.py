# -*- coding: utf-8 -*-
"""
air_travel_dashboard_v2.py -- 항공(+여행) 업황 대시보드 (v2, 2026-12-18)

v2 변경: 빈 달이 있는 계열(예: 이스타항공 2020-04~2023-02 운항 중단)을 선으로 이어 그리던 문제 수정.
        월별 계열은 빈 달을 None 으로 채워 선을 끊고, 누적 영역 차트에서는 빈 달을 0 으로 둔다.

입력: air_travel_indicator_builder_v1 의 결과 dict (long, meta, log, log_detail, choice)
      또는 저장된 CSV (build_dashboard_from_csv)
출력: HTML 1개 (Plotly CDN, 파이썬 plotly 패키지 불필요). 반도체·화장품 대시보드와 같은 틀.

  0. 종합      : 신호 카드, 자동 해석, 업황 종합지수(그룹 동일가중), 그룹별 기여, 지표 히트맵(백분위)
  1. 유가·환율·심리 : 두바이유와 MoM, 원/달러(기말)와 MoM, ★여행비 지출전망 CSI, 항공유·WTI, 원/엔
  2. FSC       : ★대한항공 여객·공급석·탑승율·화물, 아시아나, 출처 교차검증 (항공정보포털 vs 공항공사)
  3. LCC       : ★제주항공 여객·공급석·탑승율·화물, LCC 항공사별 탑승율·여객, LCC 여객 비중
  4. 항공 산업 : 국적사·FSC·LCC 2019년 같은 달 대비 회복률, 공급 vs 수요, 탑승율, 화물
  5. 여행      : ★국내 출국자 수, ★하나투어 송출객, 하나투어 점유율, 출국/방한 비율, 서비스업생산지수
  6. 선행성    : 여행비 지출전망 CSI -> 출국자, 원/달러 -> 출국자, 출국자 -> LCC 여객, 출국자 -> 하나투어
  7. 주가      : 항공사, 여행사 (2019 평균 = 100, 로그축)
  8. 지표상회 원본 비교 (A~D) + 정의 검증 (공항공사 기준 vs 항공정보포털)
  9~10. 스냅샷, 수집 로그

차트 규칙: 한 차트에 y축 하나(이중축 없음), 계열 2개 이상이면 범례, 색은 고정 순서, 증감 막대는 파랑(+)/빨강(-).
데이터가 없는 차트는 사유와 해결 방법을 표시. Python 3.9, 코드에 이모지 없음.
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
REF_DASH = "#666666"
REF_CSV = "jipyo_air_travel_ref_v1.csv"

SOURCE_FIX = {
    "air": "air_tourism_unified_v4 로 항공정보포털(2015-01~)·한국공항공사(2020-01~)·인천공항(2022-01~) 백필: "
           "python air_tourism_unified_v4.py --start 201501 --sources airportal",
    "tour": "korea_tourism_collect_v2 에서 ED_CODE='D'(출국) 로 한 번 실행, 또는 KEYS['TOUR'] (엔진이 빈 달을 API 로 보충).",
    "travel": "travel_agency_input_v1.csv 에 하나투어·모두투어 월별 송출객을 입력 (IR·보도자료).",
    "macro": "KEYS['ECOS_API_KEY'] (환율·CSI·국제유가), 인터넷 연결 (FRED fredgraph.csv).",
    "ecos": "KEYS['ECOS_API_KEY'].",
    "bok": "bok_econ_downloader 실행 (소비자심리지수·국제유가). 여행비지출전망CSI 는 economy_index_codes 에 511Y002/FMCCD 등록 권장.",
    "kosis": "KOSIS_API v10 이상 (등록표 service_production_index_by_industry = DT_1KC2020).",
    "price": "pip install finance-datareader",
    "calc": "구성 지표가 먼저 있어야 계산됨.",
    "overlap": "두 지표가 함께 있는 달이 코로나 구간(2020-02~2023-06)을 빼고 24개월 이상이어야 함. "
               "항공 자료를 2015년부터 백필하면 해결 (air_tourism_unified_v4 --start 201501).",
}


class Missing(Exception):
    def __init__(self, src: str, what: str = ""):
        super().__init__(what)
        self.src, self.what = src, what


# =============================================================================
# 데이터 (화장품 대시보드와 같은 틀)
# =============================================================================
class Data:
    def __init__(self, long_df: pd.DataFrame, meta: pd.DataFrame):
        d = long_df.copy()
        d["period_end"] = pd.to_datetime(d["period_end"])
        self.s: Dict[str, pd.Series] = {n: pd.Series(g["value"].astype(float).values,
                                                      index=pd.DatetimeIndex(g["period_end"])).sort_index()
                                        for n, g in d.groupby("name")}
        self.meta = meta.set_index("name") if len(meta) else pd.DataFrame()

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
        except Exception:
            return default

    def star(self, name: str) -> bool:
        return bool(int(self.m(name, "star", 0) or 0))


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


# =============================================================================
# Plotly 헬퍼 (y축 하나)
# =============================================================================
def _monthly(s: pd.Series) -> pd.Series:
    """월말 날짜 계열이면 빈 달을 NaN 으로 채운다 (Plotly 는 NaN 에서 선을 끊는다).
    점만 있는 계열을 그대로 넘기면 빈 구간 앞뒤 점이 직선으로 이어진다."""
    if len(s) < 2 or not isinstance(s.index, pd.DatetimeIndex) or not s.index.is_month_end.all():
        return s
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s.reindex(pd.date_range(s.index.min(), s.index.max(), freq=pd.offsets.MonthEnd()))


def line(s: pd.Series, name: str, color: str, dash: Optional[str] = None, width: float = 2.0, **kw) -> dict:
    s = _monthly(s)
    t = {"type": "scatter", "mode": "lines", "x": _x(s), "y": _y(s), "name": name,
         "line": {"color": color, "width": width}, "hovertemplate": "%{y:,.2f}<extra>" + name + "</extra>"}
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
                zero: bool = False, ylog: bool = False, height: int = 320) -> dict:
    data = []
    for i, (nm, lab) in enumerate(items):
        s = D.opt(nm)
        if s is None:
            continue
        s = _since(s, since)
        if s.empty:
            continue
        data.append(line(s, lab, SERIES[i % len(SERIES)]))
    if not data:
        raise Missing(src, ", ".join(x[0] for x in items))
    return {"data": data, "layout": layout(height, ytitle, zero=zero, legend=len(items) > 1, ylog=ylog)}


def level_and_change(D: Data, nm: str, src: str, since: str, unit: str, label: str, chg: str = "YoY",
                     chg_label: str = "전년비") -> Tuple[dict, dict]:
    """수준(막대 또는 선)과 변화율(막대)을 각각 한 차트로 (이중축 대신 두 장)."""
    s = _since(D.get(nm, src), since)
    y = D.opt(nm + chg)
    lvl_trace = line(s, label, SERIES[0], width=2.2) if unit in ("USD/bbl", "원", "지수", "%") else bar(s, label, SERIES[0])
    a = {"data": [lvl_trace], "layout": layout(280, unit, legend=False),
         "note": f"최신 {s.index[-1]:%Y-%m}: {_fmt(s.iloc[-1], unit)} (2010년 이후 백분위 {_pctile(D.get(nm)):.0f})"}
    if y is None:
        raise Missing(src, nm + chg)
    y = _since(y, since)
    b = {"data": [bar(y, chg_label)], "layout": layout(280, "%", zero=True, legend=False),
         "note": f"최신 {y.index[-1]:%Y-%m}: {y.iloc[-1]:+.1f}%. 파랑 = 증가, 빨강 = 감소."}
    return a, b


# =============================================================================
# 분석 계산
# =============================================================================
COMPOSITE = [  # (지표, 방향, 그룹)
    ("국내_출국자수(3M)YoY", 1, "여행 수요"), ("하나투어_송출객수(3M)YoY", 1, "여행 수요"),
    ("여행비지출전망_CSI", 1, "여행 수요"),
    ("국적사_여객자수(3M)YoY", 1, "항공 여객"), ("FSC_여객자수(3M)YoY", 1, "항공 여객"),
    ("LCC_여객자수(3M)YoY", 1, "항공 여객"), ("국적사_탑승율_전년차", 1, "항공 여객"),
    ("국적사_화물(3M)YoY", 1, "항공 화물"), ("대한항공_화물(3M)YoY", 1, "항공 화물"),
    ("두바이유YoY", -1, "비용"), ("원달러환율YoY", -1, "비용"), ("항공유_미국걸프YoY", -1, "비용"),
]
GROUP_COLOR = {"여행 수요": SERIES[0], "항공 여객": SERIES[1], "항공 화물": SERIES[2], "비용": SERIES[3]}
COMP_CFG = {"since": "2010-01-01", "min_obs": 36, "clip": 3.0, "need_share": 0.6}


def composite_parts(D: Data) -> dict:
    zs, groups = {}, {}
    for nm, sign, grp in COMPOSITE:
        s = D.opt(nm)
        if s is None:
            continue
        h = s[s.index >= pd.Timestamp(COMP_CFG["since"])]
        if len(h) < COMP_CFG["min_obs"] or h.std() == 0:
            continue
        z = sign * (h - h.expanding(COMP_CFG["min_obs"]).mean()) / h.expanding(COMP_CFG["min_obs"]).std()
        z = z.replace([np.inf, -np.inf], np.nan).clip(-COMP_CFG["clip"], COMP_CFG["clip"])
        if z.dropna().empty:
            continue
        zs[nm], groups[nm] = z, grp
    if len(zs) < 3:
        raise Missing("air", f"종합지수 구성 지표 3개 미만 (관측 {COMP_CFG['min_obs']}개월 이상인 것: {list(zs)})")
    Z = pd.DataFrame(zs).sort_index()
    cnt = Z.notna().sum(axis=1)
    need = max(2, int(np.ceil(COMP_CFG["need_share"] * cnt.max())))
    order = list(dict.fromkeys(groups[c] for c in Z.columns))
    G = pd.DataFrame({g: Z[[c for c in Z.columns if groups[c] == g]].mean(axis=1) for g in order})
    comp = G.mean(axis=1).where(cnt >= need).dropna()
    if comp.empty:
        raise Missing("air", "구성 지표가 같은 달에 충분히 겹치지 않음")
    # 빈 달은 NaN 으로 남겨 차트에서 끊어 보이게 한다 (선이 빈 구간을 가로질러 이어지지 않도록)
    full = pd.date_range(comp.index.min(), comp.index.max(), freq=pd.offsets.MonthEnd())
    comp = comp.reindex(full)
    return {"comp": comp, "cnt": cnt.reindex(full).fillna(0), "Z": Z.reindex(full), "G": G.reindex(full),
            "groups": groups, "max_cnt": int(cnt.max())}


def xcorr(lead: pd.Series, target: pd.Series, max_lag: int = 12, since: str = "2012-01-01",
          exclude: Tuple[str, str] = ("2020-02-01", "2023-06-30")) -> pd.Series:
    """lag k: lead 를 k개월 뒤로 민 값과 target 의 상관. 코로나 왜곡 구간은 빼고 계산."""
    target = target[(target.index >= pd.Timestamp(since)) &
                    ~((target.index >= pd.Timestamp(exclude[0])) & (target.index <= pd.Timestamp(exclude[1])))]
    out = {}
    for k in range(0, max_lag + 1):
        sh = lead.copy()
        sh.index = sh.index + pd.offsets.MonthEnd(k)
        j = pd.concat([sh, target], axis=1, join="inner").dropna()
        out[k] = j.iloc[:, 0].corr(j.iloc[:, 1]) if len(j) >= 24 else np.nan
    return pd.Series(out)


# =============================================================================
# 차트 빌더 (dict(data, layout, note) 반환, 데이터 없으면 Missing)
# =============================================================================
def c_composite(D: Data, since: str) -> dict:
    p = composite_parts(D)
    comp = _since(p["comp"], since)
    cnt = p["cnt"].reindex(comp.index).fillna(0)
    full = cnt == p["max_cnt"]
    colors = [(POS if v >= 0 else NEG) if f else ("rgba(37,125,224,0.35)" if v >= 0 else "rgba(236,70,71,0.35)")
              for v, f in zip(comp.values, full.values)]
    data = [bar(comp, "월별 (옅은 색 = 일부 지표만 반영)", colors, customdata=[int(c) for c in cnt.values],
                hovertemplate="%{y:+.2f} (구성 %{customdata}개)<extra>월별</extra>"),
            line(comp.rolling(3).mean(), "3개월 평균", INK, width=2.2)]
    last = p["comp"].dropna().index[-1]
    miss = [n for n in p["Z"].columns if pd.isna(p["Z"].loc[last, n])]
    note = (f"그 달까지의 자료로 표준화(확장창), |z|<=3 제한, 그룹 동일가중. 비용 그룹(유가·환율·항공유 YoY)은 부호를 뒤집어 "
            f"오를수록 감점. 최신 {last:%Y-%m}: {p['comp'].loc[last]:+.2f} (구성 {int(p['cnt'].loc[last])}/{p['max_cnt']}개)"
            + (f". 이 달에 빠진 지표: {', '.join(miss)}" if miss else "")
            + ". 2020~2023년은 코로나 기저효과로 전년비가 극단값이라 |z| 제한에 자주 걸림 (회복 정도는 4장의 2019 대비로 확인).")
    return {"data": data, "layout": layout(340, "표준편차(z)", zero=True), "note": note}


def c_contrib(D: Data, since: str = "2019-01-01") -> dict:
    p = composite_parts(D)
    G = p["G"]
    contrib = G.div(G.notna().sum(axis=1).replace(0, np.nan), axis=0)
    contrib = contrib.where(p["comp"].notna(), axis=0)      # 종합지수가 없는 달(구성 부족)은 기여도 비움
    contrib = contrib[contrib.index >= pd.Timestamp(since)]
    data = [bar(contrib[g], g, GROUP_COLOR.get(g, SERIES[4])) for g in contrib.columns]
    data.append(line(_since(p["comp"], since), "종합지수", INK, width=2.0))
    lastd = contrib.dropna(how="all").index[-1]
    lastv = contrib.loc[lastd].dropna().sort_values(ascending=False)
    return {"data": data, "layout": layout(320, "z 기여", zero=True, barmode="relative"),
            "note": f"막대를 쌓으면 종합지수(검은 선). 최신 {lastd:%Y-%m}: "
                    + ", ".join(f"{g} {v:+.2f}" for g, v in lastv.items()) + "."}


HEATMAP_ROWS = [  # (지표, 표시명, 방향)
    ("여행비지출전망_CSI", "★ 여행비 지출전망 CSI", 1), ("국내_출국자수(3M)YoY", "★ 국내 출국자 3M YoY", 1),
    ("국내_출국자수_2019대비", "출국자 2019 대비", 1), ("하나투어_송출객수(3M)YoY", "★ 하나투어 송출 3M YoY", 1),
    ("대한항공_여객자수(3M)YoY", "★ 대한항공 여객 3M YoY", 1), ("대한항공_탑승율", "★ 대한항공 탑승율", 1),
    ("대한항공_화물(3M)YoY", "★ 대한항공 화물 3M YoY", 1), ("제주항공_여객자수(3M)YoY", "★ 제주항공 여객 3M YoY", 1),
    ("제주항공_탑승율", "★ 제주항공 탑승율", 1), ("LCC_여객자수(3M)YoY", "LCC 여객 3M YoY", 1),
    ("국적사_여객자수_2019대비", "국적사 여객 2019 대비", 1), ("국적사_탑승율", "국적사 탑승율", 1),
    ("두바이유YoY", "두바이유 YoY (낮을수록 좋음)", -1), ("원달러환율YoY", "원/달러 YoY (낮을수록 좋음)", -1),
    ("항공유_미국걸프YoY", "항공유 YoY (낮을수록 좋음)", -1),
]


def c_heatmap(D: Data, months: int = 36) -> dict:
    rows, labels, texts = [], [], []
    ends = [D.s[n].dropna().index.max() for n, _, _ in HEATMAP_ROWS if D.opt(n) is not None]
    if len(ends) < 3:
        raise Missing("air", "히트맵 지표 3개 미만")
    end = sorted(ends)[len(ends) // 2]      # 지표마다 최신 월이 달라 중앙값 월을 끝으로
    cols = pd.date_range(end - pd.offsets.MonthEnd(months - 1), end, freq=pd.offsets.MonthEnd())
    for nm, lab, sign in HEATMAP_ROWS:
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
        raise Missing("air", "최근 36개월에 값이 있는 지표 3개 미만")
    data = [{"type": "heatmap", "z": rows[::-1], "x": [c.strftime("%Y-%m") for c in cols], "y": labels[::-1],
             "text": texts[::-1], "hoverinfo": "text", "zmin": 0, "zmax": 100,
             "colorscale": [[0, "#ec4647"], [0.5, "#efefef"], [1, "#257de0"]],
             "colorbar": {"title": {"text": "백분위"}, "thickness": 10}, "xgap": 2, "ygap": 2}]
    lay = layout(max(300, 24 * len(rows) + 70), legend=False, xdate=False)
    lay["margin"]["l"] = 190
    lay["xaxis"] = {"type": "category", "tickangle": -45, "nticks": 18, "tickfont": {"color": INK2}}
    return {"data": data, "layout": lay,
            "note": "각 칸 = 그 달 값의 2010년 이후 백분위 (비용 지표는 뒤집어서 낮을수록 파랑). 파랑일수록 업황에 우호적. "
                    "빈 칸 = 그 달 자료 없음 (항공 세부 자료는 출처별 시작 시점이 다름)."}


def c_recovery(D: Data, items: Sequence[Tuple[str, str]], src: str, since: str = "2020-01-01") -> dict:
    sp = multi_lines(D, list(items), src, since, "2019년 같은 달 = 100")
    hline(sp["layout"], 100)
    last = [(l, D.opt(n)) for n, l in items if D.opt(n) is not None]
    sp["note"] = "코로나 이전(2019) 같은 달 대비. 최신: " + ", ".join(f"{l} {s.iloc[-1]:.0f} ({s.index[-1]:%Y-%m})"
                                                               for l, s in last) + "."
    return sp


def c_stack(D: Data, items: Sequence[Tuple[str, str]], src: str, since: str, ytitle: str, note: str) -> dict:
    data = []
    for i, (nm, lab) in enumerate(items):
        s = D.opt(nm)
        if s is not None and len(_since(s, since)):
            data.append(line(_monthly(_since(s, since)).fillna(0.0), lab, SERIES[i % len(SERIES)], width=0.5, stackgroup="one",
                             fillcolor=SERIES[i % len(SERIES)]))
    if len(data) < 2:
        raise Missing(src, ", ".join(n for n, _ in items))
    return {"data": data, "layout": layout(320, ytitle), "note": note}


def c_crosscheck(D: Data, base: str, label: str, unit: str, since: str = "2021-07-01") -> dict:
    a, b = D.opt(base), D.opt(base + "_공항공사기준")
    if a is None or b is None:
        raise Missing("air", f"{base} / {base}_공항공사기준")
    a, b = _since(a, since), _since(b, since)
    j = pd.concat([a, b], axis=1).dropna()
    gap = (j.iloc[:, 0] / j.iloc[:, 1] - 1) * 100
    return {"data": [line(a, "항공정보포털", SERIES[0], width=2.2),
                     line(b, "인천공항 + 한국공항공사 (지표상회 정의)", SERIES[1], dash="dot")],
            "layout": layout(300, unit),
            "note": f"{label}: 두 출처 차이 중앙값 {gap.median():+.1f}% (최근 {gap.iloc[-1]:+.1f}%, {gap.index[-1]:%Y-%m}). "
                    "지표상회 원본은 공항공사 기준과 같은 정의. 차이가 커지면 출처별 집계 범위를 확인."}


def c_supply_demand(D: Data, prefix: str, label: str, since: str) -> dict:
    sp = multi_lines(D, [(f"{prefix}_공급석YoY", "공급석 YoY"), (f"{prefix}_여객자수YoY", "여객 YoY")], "air", since, "%",
                     zero=True)
    a, b = D.opt(f"{prefix}_공급석YoY"), D.opt(f"{prefix}_여객자수YoY")
    txt = ""
    if a is not None and b is not None:
        txt = f" 최신 공급 {a.iloc[-1]:+.1f}%, 여객 {b.iloc[-1]:+.1f}%" + (" -> 수요가 공급보다 빨리 늘어 탑승율 상승 여지." if b.iloc[-1] > a.iloc[-1]
                                                                         else " -> 공급이 수요보다 빨리 늘어 운임·탑승율 하락 압력.")
    sp["note"] = f"{label} 공급(좌석)과 수요(여객) 전년비 비교.{txt}"
    return sp


def c_leadlag(D: Data, lead_nm: str, lead_lab: str, tgt_nm: str, tgt_lab: str, src: str, since: str) -> dict:
    lead, tgt = D.opt(lead_nm), D.opt(tgt_nm)
    if lead is None or tgt is None:
        raise Missing(src if lead is None else "air", f"{lead_nm} / {tgt_nm}")
    cc = xcorr(lead, tgt)
    if cc.dropna().empty:
        raise Missing("overlap", f"{lead_nm} / {tgt_nm}: 겹치는 기간 부족 (코로나 구간 제외 후 24개월 미만)")
    k = int(cc.abs().idxmax())
    r = float(cc.loc[k])
    sh = lead.copy()
    sh.index = sh.index + pd.offsets.MonthEnd(k)
    z = lambda s: (s - s.mean()) / s.std()
    t_s, l_s = _since(tgt, since), _since(sh, since)
    data = [line(z(t_s), tgt_lab, SERIES[0], width=2.2),
            line(z(l_s), f"{lead_lab} ({k}개월 앞당김)", SERIES[1]),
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
    return {"data": data, "layout": lay, "k": k, "r": r,
            "note": f"최대 상관 시차 {k}개월, r = {r:+.2f} (2012년 이후, 코로나 왜곡 2020-02~2023-06 제외). "
                    f"왼쪽은 두 지표를 각각 표준화해 같은 축에 겹친 것 (단위가 달라 이중축 대신 z 값 사용)."}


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
            "note": "월말 종가. 2019년 이후 상장 종목은 첫 달 = 100. 주가가 지표보다 먼저 움직이는 구간이 많다."}


# =============================================================================
# 지표상회 원본 비교
# =============================================================================
def similarity(ours: pd.Series, ref: pd.Series) -> dict:
    j = pd.concat([ours, ref], axis=1, join="inner").dropna()
    j = j.iloc[:-1] if len(j) > 13 else j
    if len(j) < 12:
        return {"n": len(j), "corr": np.nan, "mape": np.nan, "scale": 1.0, "grade": "-"}
    a, b = j.iloc[:, 0], j.iloc[:, 1]
    scale = 1.0
    if (a.abs() > 0).all() and (b.abs() > 0).all():
        k = np.round(np.log10(np.median(b.abs() / a.abs())))
        scale = float(10 ** k) if abs(k) >= 1 else 1.0
    a = a * scale
    corr = float(a.corr(b))
    mape = float(np.median(np.abs(a - b) / np.maximum(np.abs(b), 1e-9)) * 100)
    g = "A" if corr >= 0.98 and mape <= 5 else "B" if corr >= 0.95 and mape <= 15 else "C" if corr >= 0.85 else "D"
    return {"n": len(j), "corr": corr, "mape": mape, "scale": scale, "grade": g}


GRADE_TEXT = {"A": "일치", "B": "근사", "C": "유사", "D": "상이", "-": "비교 불가"}
NOT_AVAILABLE = {"출국자_지수": "지표상회 내부 배율 (국내_출국자수YoY x 7.47) -> 생략"}


def load_ref(path: Optional[Path]) -> Dict[str, pd.Series]:
    if not path or not Path(path).exists():
        return {}
    d = pd.read_csv(path, encoding="utf-8-sig")
    d["period_end"] = pd.to_datetime(d["period_end"])
    return {n: pd.Series(g["value"].values, index=g["period_end"]).sort_index() for n, g in d.groupby("name")}


# =============================================================================
# 자동 해석
# =============================================================================
SIGNALS = [  # (라벨, 지표, 단위, 종류, ★)
    ("대한항공 여객 3M YoY", "대한항공_여객자수(3M)YoY", "%", "pos", 1),
    ("대한항공 탑승율 (전년 대비)", "대한항공_탑승율", "%", "lf", 1),
    ("대한항공 화물 3M YoY", "대한항공_화물(3M)YoY", "%", "pos", 1),
    ("제주항공 여객 3M YoY", "제주항공_여객자수(3M)YoY", "%", "pos", 1),
    ("제주항공 탑승율 (전년 대비)", "제주항공_탑승율", "%", "lf", 1),
    ("LCC 여객 3M YoY", "LCC_여객자수(3M)YoY", "%", "pos", 0),
    ("국적사 여객 2019 대비", "국적사_여객자수_2019대비", "", "rec", 0),
    ("국내 출국자 3M YoY", "국내_출국자수(3M)YoY", "%", "pos", 1),
    ("국내 출국자 2019 대비", "국내_출국자수_2019대비", "", "rec", 0),
    ("하나투어 송출객 3M YoY", "하나투어_송출객수(3M)YoY", "%", "pos", 1),
    ("여행비 지출전망 CSI", "여행비지출전망_CSI", "", "csi", 1),
    ("두바이유 YoY", "두바이유YoY", "%", "cost", 0),
    ("원/달러 YoY", "원달러환율YoY", "%", "cost", 0),
    ("항공유 YoY", "항공유_미국걸프YoY", "%", "cost", 0),
]


def _signal(D: Data, label: str, name: str, unit: str, kind: str, star: int) -> dict:
    lab = ("★ " if star else "") + label
    s = D.opt(name)
    if s is None:
        return {"label": lab, "missing": True}
    last = float(s.iloc[-1])
    prev = float(s.iloc[-4]) if len(s) > 3 else float("nan")
    pct = _pctile(s)
    if kind == "pos":
        state = "good" if last > 0 else "bad"
        trend = f"3개월 전 {_fmt(prev, unit)} -> {'가속' if last > prev else '둔화'}" if not math.isnan(prev) else ""
    elif kind == "rec":
        state = "good" if last >= 100 else ("warn" if last >= 80 else "bad")
        trend = "2019년 같은 달 = 100"
    elif kind == "lf":
        d12 = D.opt(name + "_전년차")
        dv = float(d12.iloc[-1]) if d12 is not None else float("nan")
        state = "neutral" if math.isnan(dv) else ("good" if dv >= 0 else "bad")
        trend = f"1년 전 대비 {dv:+.1f}%p" if not math.isnan(dv) else "1년 전 값 없음"
        return {"label": lab, "missing": False, "value": f"{last:.1f}%", "date": s.index[-1].strftime("%Y-%m"),
                "pct": pct, "state": state, "trend": trend}
    elif kind == "csi":
        med = s[s.index >= s.index[-1] - pd.DateOffset(years=5)].median()
        state = "good" if last >= med else "bad"
        trend = f"최근 5년 중앙값 {med:.0f} {'위' if last >= med else '아래'} (선행지표)"
    elif kind == "cost":
        state = "good" if last <= 0 else "bad"
        trend = "하락 = 항공사 비용 감소" if "유" in label else "원화 강세 = 해외여행 비용 감소"
    else:
        state, trend = "neutral", ""
    return {"label": lab, "missing": False, "value": _fmt(last, unit), "date": s.index[-1].strftime("%Y-%m"),
            "pct": pct, "state": state, "trend": trend}


def diagnosis(D: Data, extras: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    try:
        p = composite_parts(D)
        comp = p["comp"]
        c3 = comp.rolling(3).mean()
        lvl = comp.iloc[-1]
        chg = (c3.iloc[-1] - c3.iloc[-4]) if len(c3) > 4 else float("nan")
        if pd.isna(chg):
            phase = "판단 보류 (최근 3~6개월에 빈 달)"
        else:
            phase = (("확장" if chg > 0 else "둔화") if lvl >= 0 else ("회복" if chg > 0 else "수축")) + " 국면"
        chg_txt = "-" if pd.isna(chg) else f"{chg:+.2f}"
        out.append(("종합지수", f"{lvl:+.2f} (장기평균 0), 3개월 평균의 3개월 변화 {chg_txt} -> {phase} ({comp.index[-1]:%Y-%m})."))
    except Missing:
        pass
    g = D.opt

    def last(nm, fmt="{:+.1f}%"):
        s = g(nm)
        return None if s is None else (fmt.format(s.iloc[-1]), s.index[-1])

    parts = []
    for nm, lab in [("대한항공_여객자수(3M)YoY", "여객 3M 전년비"), ("대한항공_화물(3M)YoY", "화물 3M 전년비")]:
        v = last(nm)
        if v:
            parts.append(f"{lab} {v[0]}")
    v = last("대한항공_탑승율", "{:.1f}%")
    if v:
        d = last("대한항공_탑승율_전년차", "{:+.1f}%p")
        parts.append(f"탑승율 {v[0]}" + (f" (1년 전 대비 {d[0]})" if d else ""))
    if parts:
        out.append(("FSC (대한항공)", ", ".join(parts) + ". 가이드 관전포인트: 승객수·화물·탑승율."))
    parts = []
    v = last("제주항공_여객자수(3M)YoY")
    if v:
        parts.append(f"제주항공 여객 3M 전년비 {v[0]}")
    v = last("제주항공_탑승율", "{:.1f}%")
    if v:
        parts.append(f"탑승율 {v[0]}")
    v = last("LCC_여객비중", "{:.1f}%")
    if v:
        parts.append(f"국적사 여객 중 LCC 비중 {v[0]}")
    a, b = g("LCC_공급석YoY"), g("LCC_여객자수YoY")
    if a is not None and b is not None:
        parts.append(f"LCC 공급 {a.iloc[-1]:+.1f}% vs 여객 {b.iloc[-1]:+.1f}%" +
                     (" (공급 과잉 -> 운임 경쟁)" if a.iloc[-1] > b.iloc[-1] else " (수요 우위)"))
    if parts:
        out.append(("LCC", ", ".join(parts) + ". 가이드 관전포인트: 승객수·탑승율·공급석."))
    parts = []
    v = last("국내_출국자수(3M)YoY")
    if v:
        parts.append(f"국내 출국자 3M 전년비 {v[0]} ({v[1]:%Y-%m})")
    v = last("국내_출국자수_2019대비", "{:.0f}")
    if v:
        parts.append(f"2019년 같은 달의 {v[0]}%")
    v = last("하나투어_송출객수(3M)YoY")
    if v:
        parts.append(f"하나투어 송출 3M 전년비 {v[0]} ({v[1]:%Y-%m})")
    v = last("여행비지출전망_CSI", "{:.0f}")
    if v:
        parts.append(f"여행비 지출전망 CSI {v[0]}")
    if parts:
        out.append(("여행", ", ".join(parts) + "."))
    parts = []
    for nm, lab in [("두바이유YoY", "두바이유"), ("항공유_미국걸프YoY", "항공유"), ("원달러환율YoY", "원/달러")]:
        v = last(nm)
        if v:
            parts.append(f"{lab} {v[0]}")
    if parts:
        out.append(("비용", "전년비 " + ", ".join(parts) + ". 유가 하락·원화 강세가 항공·여행 모두에 우호적 (가이드)."))
    out.extend(extras)
    return out


# =============================================================================
# HTML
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
.mini{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:10px}
.mini .card{padding:8px 10px} .mini h4{font-size:12.5px;margin:0} .mini .mv{font-size:11px;color:#666} .mchart{height:150px}
.g-A{color:#006c10;font-weight:700}.g-B{color:#1757ac;font-weight:700}.g-C{color:#b86e00;font-weight:700}.g-D{color:#a33;font-weight:700}
table{border-collapse:collapse;width:100%;background:#fff;font-size:12.5px;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid #e7e7e7;padding:5px 8px;text-align:right} th{background:#eef2f8;position:sticky;top:0;z-index:1} td.l,th.l{text-align:left}
.tbl{max-height:560px;overflow:auto;border:1px solid rgba(11,11,11,.10);border-radius:8px}
footer{color:#8a93a5;font-size:12px;text-align:center;padding:20px}
"""

JS = """
window.addEventListener('load', ()=>{
  if(typeof Plotly==='undefined'){document.querySelectorAll('.chart,.mchart').forEach(e=>{e.innerHTML='<div class=missing>Plotly 를 불러오지 못했습니다 (인터넷 연결 필요)</div>'});return;}
  for(const [id,s] of Object.entries(SPECS)){ Plotly.newPlot(id, s.data, s.layout, {displaylogo:false,responsive:true,displayModeBar:false}); }
});
"""

GUIDE = ("지표상회 가이드 (22년 5월호): 항공은 항공사별 승객 수, 화물 수송량, 공급석, 탑승율이 가장 중요하고 유가·환율 방향을 함께 본다. "
         "FSC 는 승객수·화물·탑승율, LCC 는 승객수·탑승율·공급석 중심. 여행은 월별 출국자 수와 하나투어 송출객 수가 중요하고 "
         "여행비 지출전망 CSI 가 선행지표. 유가가 안정되고 환율이 내릴수록 유리.")


def _reason(log: pd.DataFrame, detail: pd.DataFrame, src: str) -> str:
    msg = ""
    if detail is not None and len(detail) and "source" in detail:
        bad = detail[(detail["source"] == src) & (~detail["status"].isin(["ok"]))]
        if len(bad):
            msg = "; ".join(f"{r['name']}: {r['note']}" for _, r in bad.head(2).iterrows())
    if src == "overlap":
        return "[선행성] 지표는 있으나 겹치는 기간이 짧음"
    if not msg and log is not None and len(log):
        row = log[log["source"] == src]
        if len(row):
            msg = f"상태 {row['status'].iloc[0]}"
    return f"[{src}] {msg or '이 차트에 필요한 지표가 없음'}"


def build_dashboard(result: Dict[str, pd.DataFrame], out_path, title: str = "항공·여행 업황 대시보드",
                    since: str = "2016-01-01", ref_csv: Optional[Path] = None) -> Path:
    D = Data(result["long"], result["meta"])
    log = result.get("log", pd.DataFrame())
    detail = result.get("log_detail", pd.DataFrame())
    choice = result.get("choice", pd.DataFrame())
    ref = load_ref(Path(ref_csv) if ref_csv else Path(__file__).resolve().parent / REF_CSV)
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
                extras.append(("선행성", f"{extra_key}: 최대 상관 {sp['k']}개월 선행, r={sp['r']:+.2f}."))
        except Missing as e:
            s_ = e.src or src
            body = (f'<div class="missing"><b>데이터 없음</b> {esc(_reason(log, detail, s_))}<br>'
                    f'필요 지표: {esc(e.what[:160])}<br>해결: {esc(SOURCE_FIX.get(s_, ""))}</div>')
            note = ""
        except Exception as e:
            body, note = f'<div class="missing"><b>차트 생성 오류</b> {esc(type(e).__name__)}: {esc(str(e))}</div>', ""
        return (f'<div class="card{" wide" if wide else ""}"><h3>{esc(title_)}</h3>{body}'
                + (f'<p class="note">{esc(note)}</p>' if note else "") + "</div>")

    def section(sid: str, ttl: str, desc: str, cards: List[str], guide: str = "") -> str:
        return (f'<section id="{sid}"><h2>{esc(ttl)}</h2><p class="desc">{esc(desc)}</p>'
                + (f'<div class="guide">{esc(guide)}</div>' if guide else "")
                + f'<div class="grid">{"".join(cards)}</div></section>')

    def pair(nm: str, src: str, unit: str, lab: str, chg: str = "YoY", chg_label: str = "전년비") -> List[str]:
        try:
            a, b = level_and_change(D, nm, src, since, unit, lab, chg, chg_label)
            fa, fb = (lambda: a), (lambda: b)
        except Missing as e:
            err = e        # except 블록이 끝나면 e 가 지워지므로 따로 잡아 둔다

            def fa():
                raise err
            fb = fa
        return [card(star_title(D, nm, lab), fa, src), card(star_title(D, nm, f"{lab} {chg_label}"), fb, src)]

    def ml(items, src, ytitle, note, zero=False, ylog=False, since_=None):
        return lambda: multi_lines(D, items, src, since_ or since, ytitle, zero=zero, ylog=ylog) | {"note": note}

    S = []
    # ---- 1. 유가·환율·심리
    S.append(section("s1", "1. 유가·환율·여행 심리 (가이드 1번)", "두바이유·원/달러는 항공사 비용(연료·리스·정비가 달러), "
                     "여행비 지출전망 CSI 는 해외여행 수요의 선행지표.",
                     pair("두바이유", "macro", "USD/bbl", "두바이유", "MoM", "전월비")
                     + pair("원달러환율_기말", "ecos", "원", "원/달러 (기말)", "MoM", "전월비") + [
                         card(star_title(D, "여행비지출전망_CSI", "여행비 지출전망 CSI"), ml(
                             [("여행비지출전망_CSI", "여행비 지출전망 CSI"), ("소비자심리지수", "소비자심리지수")], "macro", "지수",
                             "한국은행 소비자동향조사. 여행비 지출전망 100 위 = 늘리겠다는 응답 우세 (실제로는 대부분 100 아래에서 움직임)."),
                             "macro"),
                         card("항공유·WTI·두바이유 전년비", ml(
                             [("항공유_미국걸프YoY", "항공유 (미국 걸프)"), ("WTIYoY", "WTI"), ("두바이유YoY", "두바이유")],
                             "macro", "%", "항공사 연료비는 항공유 가격을 따른다. 유류할증료는 1~2개월 뒤 반영돼 여행 수요를 누른다.", zero=True),
                             "macro"),
                         card("원/달러·원/엔(100엔) 전년비", ml(
                             [("원달러환율YoY", "원/달러 (평균)"), ("원엔환율_100엔YoY", "원/100엔 (평균)")], "ecos", "%",
                             "양수 = 원화 약세 = 해외여행 비용 상승, 항공사 달러 부채·리스료 부담 증가. 엔화 약세는 일본 여행 수요를 키운다.",
                             zero=True), "ecos")], GUIDE))
    # ---- 2. FSC
    S.append(section("s2", "2. FSC: 대한항공·아시아나 (항공정보포털, 인천공항+한국공항공사)",
                     "가이드: FSC 는 승객수, 화물 수송량, 탑승율 중심. 탑승율 = 여객 / 공급석 (같은 출처끼리).",
                     pair("대한항공_여객자수", "air", "명", "대한항공 여객자수")
                     + pair("대한항공_화물", "air", "톤", "대한항공 화물") + [
                         card(star_title(D, "대한항공_공급석", "FSC 공급석 (3M 전년비)"), ml(
                             [("대한항공_공급석(3M)YoY", "대한항공"), ("FSC_공급석YoY", "FSC 합계 (월 YoY)")], "air", "%",
                             "항공정보포털 공급(석). 지표상회 원본 공급석과는 집계 범위가 달라 수준이 다름 (8장 참고), 추세 위주로 볼 것.",
                             zero=True), "air"),
                         card(star_title(D, "대한항공_탑승율", "FSC 탑승율"), ml(
                             [("대한항공_탑승율", "대한항공"), ("아시아나_탑승율", "아시아나"), ("FSC_탑승율", "FSC 합계")], "air", "%",
                             "여객 / 공급석 x 100. 성수기(7~8월, 1월)에 높고 비수기에 낮다 -> 같은 달끼리 비교 (전년차)."), "air"),
                         card("FSC 공급 vs 수요 (전년비)", lambda: c_supply_demand(D, "FSC", "FSC", since), "air"),
                         card("아시아나 여객·화물 (3M 전년비)", ml(
                             [("아시아나_여객자수(3M)YoY", "여객"), ("아시아나_화물(3M)YoY", "화물")], "air", "%",
                             "대한항공과의 통합 진행에 따른 노선 이관 영향이 섞일 수 있음. 화물의 2025년 하반기 급감은 "
                             "화물사업부 분리 매각(에어인천) 시점과 겹침.", zero=True), "air"),
                         card("출처 교차검증: 대한항공 여객", lambda: c_crosscheck(D, "대한항공_여객자수", "대한항공 여객", "명"), "air"),
                         card("출처 교차검증: 대한항공 화물", lambda: c_crosscheck(D, "대한항공_화물", "대한항공 화물", "톤"), "air")]))
    # ---- 3. LCC
    lcc_names = [("제주항공", "제주항공"), ("진에어", "진에어"), ("티웨이", "티웨이"), ("에어부산", "에어부산"), ("에어서울", "에어서울"),
                 ("이스타", "이스타")]
    S.append(section("s3", "3. LCC: 제주항공 외 (항공정보포털)", "가이드: LCC 는 승객수, 탑승율, 공급석 중심. 화물 비중은 미미.",
                     pair("제주항공_여객자수", "air", "명", "제주항공 여객자수") + [
                         card(star_title(D, "제주항공_공급석", "LCC 공급석 (3M 전년비)"), ml(
                             [("제주항공_공급석(3M)YoY", "제주항공"), ("LCC_공급석YoY", "LCC 합계 (월 YoY)")], "air", "%",
                             "LCC 는 공급(기재 도입·노선 확대) 경쟁이 실적을 좌우. 공급이 여객보다 빨리 늘면 운임 하락.", zero=True), "air"),
                         card(star_title(D, "제주항공_탑승율", "LCC 탑승율 (항공사별)"), ml(
                             [(f"{n}_탑승율", l) for n, l in lcc_names] + [("LCC_탑승율", "LCC 합계")], "air", "%",
                             "같은 달의 항공사 간 차이 = 노선·가격 경쟁력."), "air"),
                         card("LCC 공급 vs 수요 (전년비)", lambda: c_supply_demand(D, "LCC", "LCC", since), "air"),
                         card("LCC 항공사별 여객 (누적)", lambda: c_stack(
                             D, [(f"{n}_여객자수", l) for n, l in lcc_names], "air", since, "명",
                             "항공정보포털 여객(명). 합계가 LCC 전체 여객 (에어로케이·플라이강원 제외)."), "air"),
                         card("국적사 여객 중 LCC 비중", ml([("LCC_여객비중", "LCC 비중")], "calc", "%",
                                                     "LCC 비중이 오르면 근거리 수요 우위 + 가격 경쟁 심화."), "calc"),
                         card(star_title(D, "제주항공_화물", "제주항공 화물"), ml(
                             [("제주항공_화물(3M평균)", "3M 평균")], "air", "톤", "LCC 화물은 벨리카고 위주라 비중이 작다."), "air"),
                         card("출처 교차검증: 제주항공 여객", lambda: c_crosscheck(D, "제주항공_여객자수", "제주항공 여객", "명"), "air")]))
    # ---- 4. 산업
    S.append(section("s4", "4. 항공 산업 전체 (독자 추가, 항공정보포털 합계행)", "국적사 계 = 국내 항공사 전체, 전체항공사 = 외항사 포함.", [
        card("코로나 이전 대비 회복률: 여객", lambda: c_recovery(D, [("국적사_여객자수_2019대비", "국적사"),
                                                          ("FSC_여객자수_2019대비", "FSC"), ("LCC_여객자수_2019대비", "LCC"),
                                                          ("전체항공사_여객자수_2019대비", "전체 (외항사 포함)")], "air"), "air"),
        card("코로나 이전 대비 회복률: 공급석", lambda: c_recovery(D, [("국적사_공급석_2019대비", "국적사"),
                                                           ("FSC_공급석_2019대비", "FSC"), ("LCC_공급석_2019대비", "LCC")], "air"), "air"),
        card("국적사 탑승율", ml([("국적사_탑승율", "국적사 계"), ("전체항공사_탑승율", "전체 (외항사 포함)")], "air", "%",
                            "산업 평균 탑승율. 항공사별 탑승율과 비교하면 상대 경쟁력이 보인다."), "air"),
        card("국적사 공급 vs 수요 (전년비)", lambda: c_supply_demand(D, "국적사", "국적사", since), "air"),
        card("항공 화물 (3M 전년비)", ml([("국적사_화물(3M)YoY", "국적사"), ("전체항공사_화물(3M)YoY", "전체"),
                                     ("대한항공_화물(3M)YoY", "대한항공")], "air", "%",
                                    "반도체·전자 수출과 해상운임이 항공화물 수요를 좌우.", zero=True), "air"),
        card("국적사 여객 (3M 평균)", ml([("국적사_여객자수(3M평균)", "국적사"), ("FSC_여객자수(3M평균)", "FSC"),
                                     ("LCC_여객자수(3M평균)", "LCC")], "air", "명", "항공정보포털 여객(명), 국내선+국제선."), "air")]))
    # ---- 5. 여행
    S.append(section("s5", "5. 여행: 출국자·여행사 송출객 (관광공사, 하나투어)", "가이드: 월별 출국자 수와 하나투어 송출객 수가 핵심. "
                     "코로나 이후는 2019년 같은 달 대비로 회복 정도를 본다.",
                     pair("국내_출국자수", "tour", "명", "국내 출국자수")
                     + pair("하나투어_송출객수", "travel", "명", "하나투어 송출객수") + [
                         card("출국자·하나투어 2019 대비", lambda: c_recovery(D, [("국내_출국자수_2019대비", "국내 출국자"),
                                                                       ("하나투어_송출객수_2019대비", "하나투어 송출객"),
                                                                       ("외래객_입국자_전체_2019대비", "방한 외래객")], "tour"), "tour"),
                         card("하나투어 출국자 점유율", ml([("하나투어_출국자점유율", "하나투어 / 출국자")], "calc", "%",
                                                     "패키지 비중 축소(자유여행 확대)가 이어지면 점유율이 낮아진다."), "calc"),
                         card("출국자 / 방한 외래객", ml([("출국자_입국자_비율", "출국 / 방한")], "calc", "배",
                                                    "1 위 = 내보내는 여행이 더 많음. 원화 강세·국내 경기 호조기에 상승."), "calc"),
                         card("서비스업생산지수: 항공운송업·여행사 (3M 전년비)", ml(
                             [("항공운송업_서비스업생산지수(3M)YoY", "항공운송업"), ("여행사_서비스업생산지수(3M)YoY", "여행사")], "kosis", "%",
                             "통계청 산업별 서비스업생산지수(불변). 매출 물량의 공식 통계 (2010년 이후 연속).", zero=True), "kosis")]))
    # ---- 6. 선행성
    S.append(section("s6", "6. 선행지표 검증 (Lead-Lag)", "선행지표를 최적 시차만큼 앞당겨 표준화 값으로 겹침. 오른쪽 막대 = 시차별 상관계수.", [
        card("여행비 지출전망 CSI -> 국내 출국자", lambda: c_leadlag(D, "여행비지출전망_CSI", "여행비 지출전망 CSI",
                                                              "국내_출국자수(3M)YoY", "출국자 3M YoY", "macro", since),
             "macro", extra_key="여행비 지출전망 CSI -> 출국자"),
        card("원/달러 전년비 -> 국내 출국자", lambda: c_leadlag(D, "원달러환율YoY", "원/달러 YoY", "국내_출국자수(3M)YoY",
                                                           "출국자 3M YoY", "ecos", since),
             "ecos", extra_key="원/달러 -> 출국자"),
        card("국내 출국자 -> 하나투어 송출객", lambda: c_leadlag(D, "국내_출국자수(3M)YoY", "출국자 3M YoY",
                                                           "하나투어_송출객수(3M)YoY", "하나투어 3M YoY", "tour", since),
             "tour", extra_key="출국자 -> 하나투어"),
        card("국내 출국자 -> LCC 여객", lambda: c_leadlag(D, "국내_출국자수(3M)YoY", "출국자 3M YoY",
                                                      "LCC_여객자수(3M)YoY", "LCC 여객 3M YoY", "tour", since),
             "tour", extra_key="출국자 -> LCC 여객")]))
    # ---- 7. 주가
    S.append(section("s7", "7. 항공·여행 주가", "FinanceDataReader 월말 종가.", [
        card("항공사 주가 (2019 평균 = 100)", lambda: c_stocks(D, [("대한항공_주가", "대한항공"), ("아시아나항공_주가", "아시아나"),
                                                            ("제주항공_주가", "제주항공"), ("진에어_주가", "진에어"),
                                                            ("티웨이항공_주가", "티웨이"), ("에어부산_주가", "에어부산")]), "price"),
        card("여행사 주가 (2019 평균 = 100)", lambda: c_stocks(D, [("하나투어_주가", "하나투어"), ("모두투어_주가", "모두투어"),
                                                            ("노랑풍선_주가", "노랑풍선"), ("참좋은여행_주가", "참좋은여행")]), "price")]))

    # ---- 8. 지표상회 원본 비교
    sim_rows, minis = [], []
    meta = D.meta
    for jn in sorted(ref, key=lambda n: (not any(D.star(x) for x in meta.index[meta["jipyo_name"] == n])
                                         if len(meta) else True, n)):
        m = meta[meta["jipyo_name"] == jn] if len(meta) else pd.DataFrame()
        if m.empty:
            sim_rows.append((jn, "", None, NOT_AVAILABLE.get(jn, "수집 경로 없음 (로그 참고)"), False))
            continue
        nm = m.index[0]
        ours = D.opt(nm)
        if ours is None:
            sim_rows.append((jn, nm, None, "데이터 없음", D.star(nm)))
            continue
        sm = similarity(ours, ref[jn])
        cand = ""
        if len(choice) and "picked" in choice:
            c = choice[(choice["name"] == nm) & (choice["picked"] == True)]  # noqa: E712
            cand = str(c["candidate"].iloc[0]) if len(c) else ""
        sim_rows.append((jn, nm, sm, cand or D.m(nm, "source"), D.star(nm)))
        cid = f"j{len(minis)}"
        r = ref[jn]
        lo = r.index.min() - pd.DateOffset(months=6)
        o = ours[ours.index >= lo] * sm["scale"]
        specs[cid] = {"data": [line(o, "수집 지표", SERIES[0], width=1.8), line(r, "지표상회 원본", REF_DASH, dash="dot", width=1.6)],
                      "layout": {**layout(150, legend=False), "margin": {"l": 40, "r": 6, "t": 4, "b": 18}}}
        g = sm["grade"]
        stat = (f'상관 {sm["corr"]:.3f} · 오차(중앙값) {sm["mape"]:.1f}% · 겹침 {sm["n"]}개월' if g != "-"
                else f'겹침 {sm["n"]}개월 (12개월 미만이라 등급 없음)')
        minis.append(f'<div class="card"><h4>{"★ " if D.star(nm) else ""}{esc(jn)} <span class="g-{g}">{g} {GRADE_TEXT[g]}</span></h4>'
                     f'<div class="mv">{stat}{" · 단위 x" + format(sm["scale"], "g") if sm["scale"] != 1 else ""}</div>'
                     f'<div id="{cid}" class="mchart"></div></div>')
    for jn, how in NOT_AVAILABLE.items():
        sim_rows.append((jn, "", None, how, False))
    trs = []
    for jn, nm, sm, how, st in sim_rows:
        if sm is None or sm["grade"] == "-":
            n_ = "-" if sm is None else sm["n"]
            trs.append(f'<tr><td class="l">{"★ " if st else ""}{esc(jn)}</td><td class="l">{esc(nm)}</td><td>{n_}</td><td>-</td>'
                       f'<td>-</td><td class="l">-</td><td class="l">{esc(str(how))}</td></tr>')
        else:
            trs.append(f'<tr><td class="l">{"★ " if st else ""}{esc(jn)}</td><td class="l">{esc(nm)}</td><td>{sm["n"]}</td>'
                       f'<td>{sm["corr"]:.3f}</td><td>{sm["mape"]:.1f}%</td><td class="l g-{sm["grade"]}">{sm["grade"]} '
                       f'{GRADE_TEXT[sm["grade"]]}</td><td class="l">{esc(str(how))}</td></tr>')
    # 정의 검증: 겹침이 짧아도 같은 달의 비율을 보여준다 (공항공사 기준 vs 항공정보포털)
    vrows = []
    for base, jn in [("대한항공_여객자수", "대한항공_여객자수"), ("대한항공_화물", "대한항공_화물"), ("제주항공_여객자수", "제주항공_여객자수"),
                     ("제주항공_화물", "제주항공_화물"), ("대한항공_공급석", "대한항공_공급석"), ("제주항공_공급석", "제주항공_공급석"),
                     ("대한항공_탑승율", "대한항공_탑승율"), ("제주항공_탑승율", "제주항공_탑승율")]:
        if jn not in ref:
            continue
        for nm, lab in [(base, "항공정보포털"), (base + "_공항공사기준", "인천공항+한국공항공사")]:
            s = D.opt(nm)
            if s is None:
                continue
            j = pd.concat([s, ref[jn]], axis=1, join="inner").dropna()
            if j.empty:
                continue
            rt = j.iloc[:, 0] / j.iloc[:, 1]
            vrows.append(f'<tr><td class="l">{esc(jn)}</td><td class="l">{esc(lab)}</td><td>{len(j)}</td>'
                         f'<td>{j.index.min():%Y-%m}~{j.index.max():%Y-%m}</td><td>{rt.median():.3f}</td>'
                         f'<td>{rt.min():.3f} ~ {rt.max():.3f}</td></tr>')
    vtab = ("" if not vrows else
            '<div class="card" style="margin-bottom:12px"><h3>정의 검증: 수집 값 / 지표상회 원본 (같은 달)</h3>'
            '<table><tr><th class="l">지표상회 계열</th><th class="l">출처</th><th>겹침</th><th>기간</th><th>비율 중앙값</th>'
            '<th>범위</th></tr>' + "".join(vrows) + '</table><p class="note">1.000 에 가까울수록 같은 정의. 겹침이 12개월 미만이면 '
            '위 등급표에는 나오지 않으므로 이 표로 정의를 확인한다.</p></div>')
    grades = pd.Series([x[2]["grade"] for x in sim_rows if x[2] is not None and x[2]["grade"] != "-"])
    sim_html = (f'<section id="s8"><h2>8. 지표상회 원본과 비교 (2010-01 ~ 2022-03)</h2><p class="desc">원본 {len(ref)}개 계열 중 '
                f'등급 산출 {len(grades)}개: ' + ", ".join(f"{g} {int((grades == g).sum())}" for g in "ABCD") +
                '. 파란 실선 = 수집 지표, 회색 점선 = 지표상회 원본. 원본 마지막 달(추정치)은 비교에서 제외. '
                'MoM·YoY·탑승율은 원본이 비율(0.15)이라 % 로 바꿔 넣음.</p>' + vtab +
                '<div class="tbl" style="max-height:460px;margin-bottom:12px"><table><tr><th class="l">지표상회 계열</th><th class="l">수집 지표</th>'
                '<th>겹침</th><th>상관</th><th>오차</th><th class="l">등급</th><th class="l">수집 경로 / 대체</th></tr>'
                + "".join(trs) + f'</table></div><div class="mini">{"".join(minis)}</div></section>')

    # ---- 0. 종합
    sigs = [_signal(D, *x) for x in SIGNALS]
    n_good = sum(1 for x in sigs if not x["missing"] and x["state"] == "good")
    n_bad = sum(1 for x in sigs if not x["missing"] and x["state"] == "bad")
    n_na = sum(1 for x in sigs if x["missing"])
    st_word = {"good": "우호", "bad": "부진", "warn": "회복 중", "neutral": "참고"}
    cards = []
    for x in sigs:
        if x["missing"]:
            cards.append(f'<div class="s na"><div class="l">{esc(x["label"])}</div><div class="v">-</div><div class="t">데이터 없음</div></div>')
        else:
            pct = 0 if math.isnan(x["pct"]) else x["pct"]
            cards.append(f'<div class="s {x["state"]}"><div class="l">{esc(x["label"])}<span style="float:right">{x["date"]}</span></div>'
                         f'<div class="v">{esc(x["value"])}<span class="st">{st_word[x["state"]]}</span></div>'
                         f'<div class="t">{esc(x["trend"])}</div><div class="bar"><i style="left:{pct:.0f}%"></i></div>'
                         f'<div class="t">2010년 이후 백분위 {pct:.0f}</div></div>')
    dx = diagnosis(D, extras)
    dx_html = "".join(f"<li><b>{esc(a)}</b> : {esc(b)}</li>" for a, b in dx) or "<li>해석할 지표가 없습니다.</li>"
    top = (f'<section id="s0"><h2>0. 종합 진단</h2><p class="desc">왼쪽 띠 색: 초록 = 업황에 우호, 빨강 = 부진, 노랑 = 회복 중 '
           f'(색 옆에 글자로도 표시). ★ = 가이드가 꼽은 핵심 지표. 카드마다 최신 월이 다르니 날짜를 함께 볼 것.</p>'
           f'<div class="score"><span class="pill g">우호 {n_good}</span>'
           f'<span class="pill b">부진 {n_bad}</span><span class="pill n">데이터 없음 {n_na}</span></div>'
           f'<div class="sig">{"".join(cards)}</div><h2 style="margin-top:16px;font-size:16px">자동 해석</h2>'
           f'<ul class="dx">{dx_html}</ul><div class="grid" style="margin-top:14px">'
           + card("항공·여행 업황 종합지수 (핵심 지표 표준화 평균)", lambda: c_composite(D, "2012-01-01"), "air", wide=True)
           + card("종합지수 그룹별 기여 (2019년 이후)", lambda: c_contrib(D), "air", wide=True)
           + card("지표 히트맵: 최근 36개월, 2010년 이후 백분위", lambda: c_heatmap(D), "air", wide=True)
           + "</div></section>")

    # ---- 9, 10 표
    rows = []
    for n in sorted(D.s, key=lambda n: (D.m(n, "category"), int(D.m(n, "sort_order", 0) or 0))):
        s = D.s[n].dropna()
        if s.empty:
            continue
        yago = s.iloc[-13] if len(s) > 12 else float("nan")
        p = _pctile(s)
        rows.append(f'<tr><td class="l">{esc(str(D.m(n, "category")))}</td><td class="l">{"★ " if D.star(n) else ""}{esc(n)}</td>'
                    f'<td class="l">{esc(str(D.m(n, "unit")))}</td><td>{s.index[-1]:%Y-%m}</td><td>{_fmt(float(s.iloc[-1]))}</td>'
                    f'<td>{_fmt(float(yago))}</td><td>{"-" if math.isnan(p) else f"{p:.0f}"}</td>'
                    f'<td class="l" style="color:#666">{esc(str(D.m(n, "series_key")))}</td></tr>')
    snap = ('<section id="s9"><h2>9. 지표 스냅샷</h2><p class="desc">시리즈 키 = 공용 저장소(kr_industry_indicator_*)의 키. '
            '화장품·반도체·건설과 키가 같으면 DB 에는 한 번만 저장된다 (예: ecos|731Y004|0000001 원/달러).</p><div class="tbl"><table>'
            '<tr><th class="l">범주</th><th class="l">지표</th><th class="l">단위</th><th>최신</th><th>값</th><th>1년 전</th><th>백분위</th>'
            '<th class="l">시리즈 키</th></tr>' + "".join(rows) + "</table></div></section>")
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
    crows = ""
    if choice is not None and len(choice):
        for _, r in choice.iterrows():
            cv, mv = r.get("corr", np.nan), r.get("mape", np.nan)
            crows += (f'<tr><td class="l">{esc(str(r["name"]))}</td><td class="l">{esc(str(r["candidate"]))}</td>'
                      f'<td>{"선택" if r["picked"] == True else ""}</td>'  # noqa: E712
                      f'<td>{"-" if pd.isna(cv) else f"{cv:.3f}"}</td><td>{"-" if pd.isna(mv) else f"{mv:.1f}"}</td>'
                      f'<td class="l">{esc(str(r.get("grade", "")))}</td></tr>')
    logh = ('<section id="s10"><h2>10. 수집 로그</h2><div class="grid"><div class="card"><h3>수집원별</h3><table><tr><th class="l">수집원</th>'
            '<th class="l">상태</th><th>지표 수</th><th class="l">메시지</th></tr>' + lrows + '</table></div>'
            '<div class="card"><h3>후보 선택 (지표상회 원본 대비)</h3><table><tr><th class="l">지표</th><th class="l">후보</th><th></th>'
            '<th>상관</th><th>오차%</th><th class="l">등급</th></tr>' + crows + '</table></div>'
            '<div class="card wide"><h3>상세 (DB / API 보충 / 원 표에 추가한 행)</h3><div class="tbl" style="max-height:360px"><table>'
            '<tr><th class="l">수집원</th><th class="l">항목</th><th class="l">상태</th><th class="l">내용</th></tr>' + drows
            + '</table></div></div></div></section>')

    nav = ("<nav>" + "".join(f'<a href="#{a}">{b}</a>' for a, b in [
        ("s0", "종합"), ("s1", "유가·환율·심리"), ("s2", "FSC"), ("s3", "LCC"), ("s4", "항공 산업"), ("s5", "여행"),
        ("s6", "선행성"), ("s7", "주가"), ("s8", "지표상회 비교"), ("s9", "스냅샷"), ("s10", "로그")]) + "</nav>")
    latest = max((s.dropna().index.max() for s in D.s.values() if len(s.dropna())), default=None)
    head = (f'<header><h1>{esc(title)}</h1><div class="sub">생성 {_dt.datetime.now():%Y-%m-%d %H:%M} | '
            f'데이터 최신 {latest:%Y-%m} | 지표 {len(D.s)}개 | 차트 {len(specs)}개 | 기준: 지표상회 업종지표 22년 5월호 2.항공(+3.여행)</div></header>'
            if latest is not None else f'<header><h1>{esc(title)}</h1><div class="sub">데이터 없음</div></header>')
    doc = ("<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
           f"<title>{esc(title)}</title><script src='{PLOTLY_CDN}'></script><style>{CSS}</style></head><body>"
           + head + nav + "<main>" + top + "".join(S) + sim_html + snap + logh +
           "</main><footer>air_travel_dashboard_v2 | 데이터: air_travel_indicator_builder_v1 (investar)</footer>"
           "<script>const SPECS = " + json.dumps(specs, ensure_ascii=False) + ";" + JS + "</script></body></html>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def build_dashboard_from_csv(series_csv, meta_csv, log_csv=None, out_path=None, **kw) -> Path:
    """저장된 CSV 로 대시보드만 다시 만들기 (수집 재실행 없이)."""
    long_df, meta = pd.read_csv(series_csv, encoding="utf-8-sig"), pd.read_csv(meta_csv, encoding="utf-8-sig")
    log, detail = pd.DataFrame(), pd.DataFrame()
    if log_csv and Path(log_csv).exists():
        lg = pd.read_csv(log_csv, encoding="utf-8-sig")
        log = lg[lg["level"] == "source"].reset_index(drop=True)
        detail = lg[lg["level"] == "detail"].reset_index(drop=True)
    out_path = out_path or Path(series_csv).with_name(Path(series_csv).stem.replace("series", "dashboard") + ".html")
    return build_dashboard({"long": long_df, "meta": meta, "log": log, "log_detail": detail}, out_path, **kw)
