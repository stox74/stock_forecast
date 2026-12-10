# -*- coding: utf-8 -*-
"""
cosmetics_dashboard_v1.py -- 화장품(+백화점·면세점·방한 관광객) 업황 대시보드 (v1, 2026-12-10)

입력: cosmetics_indicator_builder_v1 의 결과 dict (long, meta, log, log_detail, choice)
      또는 저장된 CSV (build_dashboard_from_csv)
출력: HTML 1개 (Plotly CDN, 파이썬 plotly 패키지 불필요)

  0. 종합      : 신호 카드, 자동 해석, 업황 종합지수(그룹 동일가중), 그룹별 기여, 지표 히트맵(백분위)
  1. 방한 관광객 : ★중국인·일본인 입국자와 전년비, 2019년 같은 달 대비 회복률, 국적 구성, 중국인 비중
  2. 화장품 수출 : ★화장품 수출과 전년비, 제품별(기초·색조·마스크팩·향수·두발), kg당 단가 위치, 수출 vs 수입
  3. 국가별 수출 : 국가별 금액(3M 평균), 3M 전년비, 중국향 비중
  4. 백화점·면세점: 백화점·면세점·화장품 소매판매 3M 전년비, 외래객 1인당 면세점 판매액, 소비자심리지수
  5. 선행성     : 중국인 입국자 -> 면세점 판매, 중국인 입국자 -> 중국향 수출, 원/위안 -> 중국향 수출
  6. 주가       : 화장품·면세·백화점 종목 (2019 평균 = 100, 로그축)
  7. 지표상회 원본 비교: 겹치는 기간 유사도 등급(A~D)과 원본 겹쳐 그리기 (★ 핵심지표 표시)
  8~9. 스냅샷, 수집 로그 (HS 후보 선택 기록 포함)

차트 규칙: 한 차트에 y축 하나(이중축 없음), 계열 2개 이상이면 범례, 색은 고정 순서(검증된 팔레트),
증감 막대는 파랑(+)/빨강(-). 데이터가 없는 차트는 사유와 해결 방법을 표시. Python 3.9, 코드에 이모지 없음.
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
# 범주형 팔레트 (dataviz 검증 순서: 인접 쌍 색각이상 구분 통과). 이 순서대로만 쓴다
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
POS, NEG = "#257de0", "#ec4647"          # 증감 막대 (diverging 양 끝)
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
REF_DASH = "#666666"                     # 지표상회 원본 (점선)

SOURCE_FIX = {
    "tour": "korea_tourism_collect_v2 실행 여부, 또는 KEYS['TOUR'] (빈 달은 엔진이 API 로 보충).",
    "trade": "한국_수출입_V7 에 HS 3304·330499·330790 등이 있는지, 또는 KEYS['CUSTOMS'] (엔진이 빈 HS 를 API 로 보충).",
    "kcs": "kcs_country_trade_v1 실행 여부, 또는 KEYS['CUSTOMS'] + 공공데이터포털 '품목별 국가별 수출입실적' 활용신청.",
    "kosis": "KOSIS_API 등록표에 DT_1K41002(상품군별 판매액) 추가, 또는 KEYS['KOSIS'].",
    "bok": "bok_econ_downloader 실행 (소비자심리지수).",
    "ecos": "KEYS['ECOS_API_KEY'] (환율).",
    "price": "pip install finance-datareader",
    "calc": "구성 지표가 먼저 있어야 계산됨.",
}


class Missing(Exception):
    def __init__(self, src: str, what: str = ""):
        super().__init__(what)
        self.src, self.what = src, what


# =============================================================================
# 데이터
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
def line(s: pd.Series, name: str, color: str, dash: Optional[str] = None, width: float = 2.0, **kw) -> dict:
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


def multi_lines(D: Data, items: Sequence[Tuple[str, str]], src: str, since: str, ytitle: str = "",
                zero: bool = False, ylog: bool = False) -> dict:
    data = []
    for i, (nm, lab) in enumerate(items):
        s = D.opt(nm)
        if s is None:
            continue
        data.append(line(_since(s, since), lab, SERIES[i % len(SERIES)]))
    if not data:
        raise Missing(src, ", ".join(x[0] for x in items))
    return {"data": data, "layout": layout(320, ytitle, zero=zero, legend=len(data) > 1, ylog=ylog)}


def level_and_yoy(D: Data, nm: str, src: str, since: str, unit: str, label: str) -> Tuple[dict, dict]:
    """수준(막대)과 전년비(막대)를 각각 한 차트로 (이중축 대신 두 장)."""
    s = _since(D.get(nm, src), since)
    y = D.opt(nm + "YoY")
    a = {"data": [bar(s, label, SERIES[0])], "layout": layout(280, unit, legend=False),
         "note": f"최신 {s.index[-1]:%Y-%m}: {_fmt(s.iloc[-1], unit)} (2010년 이후 백분위 {_pctile(D.get(nm)):.0f})"}
    if y is None:
        raise Missing(src, nm + "YoY")
    y = _since(y, since)
    b = {"data": [bar(y, "전년비")], "layout": layout(280, "%", zero=True, legend=False),
         "note": f"최신 {y.index[-1]:%Y-%m}: {y.iloc[-1]:+.1f}%. 파랑 = 증가, 빨강 = 감소."}
    return a, b


# =============================================================================
# 분석 계산
# =============================================================================
COMPOSITE = [  # (지표, 방향, 그룹)
    ("중국인_입국자(3M)YoY", 1, "방한 관광객"), ("외래객_입국자_전체(3M)YoY", 1, "방한 관광객"),
    ("화장품_수출금액(3M)YoY", 1, "화장품 수출"), ("중국_화장품수출금액(3M)YoY", 1, "화장품 수출"),
    ("미국_화장품수출금액(3M)YoY", 1, "화장품 수출"),
    ("면세점_판매액(3M)YoY", 1, "국내 유통"), ("백화점_판매액(3M)YoY", 1, "국내 유통"),
    ("화장품_소매판매액(3M)YoY", 1, "국내 유통"),
    ("소비자심리지수", 1, "소비심리"),
]
GROUP_COLOR = {"방한 관광객": SERIES[0], "화장품 수출": SERIES[1], "국내 유통": SERIES[2], "소비심리": SERIES[3]}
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
        raise Missing("tour", "종합지수 구성 지표 3개 미만")
    Z = pd.DataFrame(zs).sort_index()
    cnt = Z.notna().sum(axis=1)
    need = max(3, int(np.ceil(COMP_CFG["need_share"] * cnt.max())))
    order = list(dict.fromkeys(groups[c] for c in Z.columns))
    G = pd.DataFrame({g: Z[[c for c in Z.columns if groups[c] == g]].mean(axis=1) for g in order})
    comp = G.mean(axis=1).where(cnt >= need).dropna()
    return {"comp": comp, "cnt": cnt.reindex(comp.index), "Z": Z.loc[comp.index], "G": G.loc[comp.index],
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
    cnt = p["cnt"].reindex(comp.index)
    full = cnt == p["max_cnt"]
    colors = [(POS if v >= 0 else NEG) if f else ("rgba(37,125,224,0.35)" if v >= 0 else "rgba(236,70,71,0.35)")
              for v, f in zip(comp.values, full.values)]
    data = [bar(comp, "월별 (옅은 색 = 일부 지표만 반영)", colors, customdata=[int(c) for c in cnt.values],
                hovertemplate="%{y:+.2f} (구성 %{customdata}개)<extra>월별</extra>"),
            line(comp.rolling(3).mean(), "3개월 평균", INK, width=2.2)]
    last = p["comp"].index[-1]
    miss = [n for n in p["Z"].columns if pd.isna(p["Z"].loc[last, n])]
    note = (f"그 달까지의 자료로 표준화(확장창), |z|<=3 제한, 그룹 동일가중. 0 위 = 장기 평균보다 좋음. "
            f"최신 {last:%Y-%m}: {p['comp'].iloc[-1]:+.2f} (구성 {int(p['cnt'].iloc[-1])}/{p['max_cnt']}개)"
            + (f". 이 달에 빠진 지표: {', '.join(miss)}" if miss else "")
            + ". 2020~2023년 전년비는 코로나 기저효과로 극단값이 많아 |z| 제한에 자주 걸림.")
    return {"data": data, "layout": layout(340, "표준편차(z)", zero=True), "note": note}


def c_contrib(D: Data, since: str = "2019-01-01") -> dict:
    p = composite_parts(D)
    G = p["G"]
    contrib = G.div(G.notna().sum(axis=1), axis=0)
    contrib = contrib[contrib.index >= pd.Timestamp(since)]
    data = [bar(contrib[g].fillna(0), g, GROUP_COLOR.get(g, SERIES[4])) for g in contrib.columns]
    data.append(line(_since(p["comp"], since), "종합지수", INK, width=2.0))
    lastv = contrib.iloc[-1].dropna().sort_values(ascending=False)
    return {"data": data, "layout": layout(320, "z 기여", zero=True, barmode="relative"),
            "note": f"막대를 쌓으면 종합지수(검은 선). 최신 {contrib.index[-1]:%Y-%m}: "
                    + ", ".join(f"{g} {v:+.2f}" for g, v in lastv.items()) + "."}


HEATMAP_ROWS = [  # (지표, 표시명, 방향)
    ("중국인_입국자(3M)YoY", "★ 중국인 입국자 3M YoY", 1), ("일본인_입국자(3M)YoY", "일본인 입국자 3M YoY", 1),
    ("외래객_입국자_전체(3M)YoY", "전체 외래객 3M YoY", 1), ("중국인_입국자_2019대비", "중국인 2019 대비", 1),
    ("화장품_수출금액(3M)YoY", "★ 화장품 수출 3M YoY", 1), ("기초화장품_수출금액(3M)YoY", "★ 기초 수출 3M YoY", 1),
    ("색조화장품_수출금액(3M)YoY", "색조 수출 3M YoY", 1), ("마스크팩_수출금액(3M)YoY", "마스크팩 수출 3M YoY", 1),
    ("중국_화장품수출금액(3M)YoY", "★ 중국향 3M YoY", 1), ("미국_화장품수출금액(3M)YoY", "미국향 3M YoY", 1),
    ("일본_화장품수출금액(3M)YoY", "일본향 3M YoY", 1), ("화장품_수출_kg당단가YoY", "kg당 단가 YoY", 1),
    ("면세점_판매액(3M)YoY", "면세점 판매 3M YoY", 1), ("백화점_판매액(3M)YoY", "백화점 판매 3M YoY", 1),
    ("화장품_소매판매액(3M)YoY", "화장품 소매판매 3M YoY", 1), ("소비자심리지수", "소비자심리지수", 1),
]


def c_heatmap(D: Data, months: int = 36) -> dict:
    rows, labels, texts = [], [], []
    ends = [D.s[n].dropna().index.max() for n, _, _ in HEATMAP_ROWS if D.opt(n) is not None]
    if len(ends) < 3:
        raise Missing("tour", "히트맵 지표 3개 미만")
    end = sorted(ends)[len(ends) // 2]
    cols = pd.date_range(end - pd.offsets.MonthEnd(months - 1), end, freq=pd.offsets.MonthEnd())
    for nm, lab, sign in HEATMAP_ROWS:
        s = D.opt(nm)
        if s is None:
            continue
        h = s[s.index >= pd.Timestamp("2010-01-01")]
        pct = h.rank(pct=True) * 100
        pct = 100 - pct if sign < 0 else pct
        rows.append([None if pd.isna(pct.get(c)) else round(float(pct.get(c)), 1) for c in cols])
        texts.append([("-" if pd.isna(h.get(c)) else f"{lab}<br>{c:%Y-%m}: {h.get(c):,.1f} {D.m(nm, 'unit')}"
                       f"<br>백분위 {pct.get(c):.0f}") for c in cols])
        labels.append(lab)
    data = [{"type": "heatmap", "z": rows[::-1], "x": [c.strftime("%Y-%m") for c in cols], "y": labels[::-1],
             "text": texts[::-1], "hoverinfo": "text", "zmin": 0, "zmax": 100,
             "colorscale": [[0, "#ec4647"], [0.5, "#efefef"], [1, "#257de0"]],
             "colorbar": {"title": {"text": "백분위"}, "thickness": 10}, "xgap": 2, "ygap": 2}]
    lay = layout(max(300, 24 * len(rows) + 70), legend=False, xdate=False)
    lay["margin"]["l"] = 170
    lay["xaxis"] = {"type": "category", "tickangle": -45, "nticks": 18, "tickfont": {"color": INK2}}
    return {"data": data, "layout": lay,
            "note": "각 칸 = 그 달 값의 2010년 이후 백분위. 파랑일수록 업황에 우호적, 빨강일수록 부진. "
                    "위아래가 함께 색을 바꾸는 시점이 업황 전환점."}


def c_recovery(D: Data, since: str = "2020-01-01") -> dict:
    items = [("중국인_입국자_2019대비", "중국"), ("일본인_입국자_2019대비", "일본"), ("대만인_입국자_2019대비", "대만"),
             ("미국인_입국자_2019대비", "미국"), ("동남아6국_입국자_2019대비", "동남아 6국"),
             ("외래객_입국자_전체_2019대비", "전체")]
    sp = multi_lines(D, [(n, l) for n, l in items], "tour", since, "2019년 같은 달 = 100")
    sp["layout"]["shapes"] = [{"type": "line", "xref": "paper", "x0": 0, "x1": 1, "y0": 100, "y1": 100,
                               "line": {"color": AXIS, "dash": "dash", "width": 1}}]
    last = [(l, D.opt(n)) for n, l in items if D.opt(n) is not None]
    sp["note"] = "코로나 이전(2019) 같은 달 대비 회복률. 최신: " + ", ".join(
        f"{l} {s.iloc[-1]:.0f}" for l, s in last) + "."
    return sp


def c_mix(D: Data, since: str = "2016-01-01") -> dict:
    items = [("중국인_입국자(3M평균)", "중국"), ("일본인_입국자(3M평균)", "일본"), ("대만인_입국자(3M평균)", "대만"),
             ("미국인_입국자(3M평균)", "미국"), ("동남아6국_입국자(3M평균)", "동남아 6국"), ("홍콩인_입국자(3M평균)", "홍콩")]
    data = []
    for i, (nm, lab) in enumerate(items):
        s = D.opt(nm)
        if s is not None:
            data.append(line(_since(s, since), lab, SERIES[i], width=0.5, stackgroup="one", fillcolor=SERIES[i]))
    if len(data) < 2:
        raise Missing("tour", "국적별 입국자")
    return {"data": data, "layout": layout(320, "명 (3M 평균)"),
            "note": "국적별 방한객 누적 (3개월 평균). 중국 비중이 줄면 면세점·화장품 수요의 중국 의존도가 낮아진다."}


def c_products(D: Data, since: str, yoy: bool) -> dict:
    items = [("기초화장품_수출금액", "기초"), ("색조화장품_수출금액", "색조"), ("마스크팩_수출금액", "마스크팩"),
             ("향수_수출금액", "향수"), ("두발용품_수출금액", "두발")]
    suf = "(3M)YoY" if yoy else "(3M평균)"
    sp = multi_lines(D, [(n + suf, l) for n, l in items], "trade", since, "%" if yoy else "백만달러 (3M 평균)", zero=yoy)
    desc = [f"{l}: {D.m(n, 'description')}" for n, l in items if D.opt(n) is not None]
    sp["note"] = ("제품별 3개월 합 전년비." if yoy else "제품별 수출 (3개월 평균).") + " HS 기준 — " + "; ".join(desc)
    return sp


def c_price_band(D: Data, since: str) -> dict:
    p = D.get("화장품_수출_kg당단가", "trade")
    h = p[p.index >= pd.Timestamp("2012-01-01")]
    q10, q25, q50, q75, q90 = (h.quantile(x) for x in (0.1, 0.25, 0.5, 0.75, 0.9))
    s = _since(p, since)
    flat = lambda v: pd.Series(v, index=s.index)
    data = [line(flat(q25), "25%", AXIS, width=0, showlegend=False, hoverinfo="skip"),
            line(flat(q75), "25~75% 구간", AXIS, width=0, fill="tonexty", fillcolor="rgba(37,125,224,0.12)",
                 hoverinfo="skip"),
            line(s, "kg당 단가 (3M)", SERIES[0], width=2.2)]
    lay = layout(300, "USD/kg")
    xs = _x(s)
    lay["shapes"] = [{"type": "line", "xref": "x", "x0": xs[0], "x1": xs[-1], "y0": v, "y1": v,
                      "line": {"color": c, "dash": d, "width": 1}}
                     for v, c, d in ((q50, INK2, "dash"), (q10, NEG, "dot"), (q90, POS, "dot"))]
    return {"data": data, "layout": lay,
            "note": f"음영 = 2012년 이후 25~75%, 점선 = 10%(빨강)·90%(파랑), 회색 = 중앙값. 현재 {s.iloc[-1]:,.1f} USD/kg, "
                    f"백분위 {_pctile(p, '2012-01-01'):.0f}. 단가 상승 = 고가 제품 비중 확대 또는 가격 인상."}


def c_countries(D: Data, since: str, yoy: bool) -> dict:
    items = [("중국_화장품수출금액", "중국"), ("미국_화장품수출금액", "미국"), ("일본_화장품수출금액", "일본"),
             ("홍콩_화장품수출금액", "홍콩"), ("베트남_화장품수출금액", "베트남"), ("대만_화장품수출금액", "대만")]
    suf = "(3M)YoY" if yoy else "(3M평균)"
    sp = multi_lines(D, [(n + suf, l) for n, l in items], "kcs", since, "%" if yoy else "백만달러 (3M 평균)", zero=yoy)
    sp["note"] = "HS 3304 국가별 수출 " + ("3개월 합 전년비." if yoy else "(3개월 평균). 중국향이 가장 크고, 최근 미국·일본향 비중이 커지는지 본다.")
    return sp


def c_share(D: Data, since: str) -> dict:
    sp = multi_lines(D, [("중국향_수출비중(3M)", "중국향 비중"), ("중국인_입국자_비중", "방한객 중 중국인 비중")],
                     "calc", since, "%")
    return sp | {"note": "두 비중이 함께 내려가면 화장품 업종의 중국 의존이 구조적으로 줄어드는 신호."}


def c_retail_yoy(D: Data, since: str) -> dict:
    sp = multi_lines(D, [("면세점_판매액(3M)YoY", "면세점"), ("백화점_판매액(3M)YoY", "백화점"),
                         ("화장품_소매판매액(3M)YoY", "화장품 소매판매")], "kosis", since, "%", zero=True)
    sp["note"] = "통계청 소매판매액(경상) 3개월 합 전년비. 지표상회 면세점 거래액성장율과 같은 정의."
    return sp


def c_leadlag(D: Data, lead_nm: str, lead_lab: str, tgt_nm: str, tgt_lab: str, src: str, since: str) -> dict:
    lead, tgt = D.opt(lead_nm), D.opt(tgt_nm)
    if lead is None or tgt is None:
        raise Missing(src if lead is None else "kosis", f"{lead_nm} / {tgt_nm}")
    cc = xcorr(lead, tgt)
    if cc.dropna().empty:
        raise Missing(src, "겹치는 기간 부족")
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


def c_stocks(D: Data, since: str = "2016-01-01") -> dict:
    items = [("아모레퍼시픽_주가", "아모레퍼시픽"), ("LG생활건강_주가", "LG생활건강"), ("코스맥스_주가", "코스맥스"),
             ("한국콜마_주가", "한국콜마"), ("에이피알_주가", "에이피알"), ("호텔신라_주가", "호텔신라"),
             ("신세계_주가", "신세계"), ("현대백화점_주가", "현대백화점")]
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
            "note": "월말 종가. 2019년 이후 상장 종목(에이피알)은 첫 달 = 100."}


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
NOT_AVAILABLE = {"면세점매출": "한국면세점협회 (월간, 크롤링 후보)", "외국인객단가": "한국면세점협회 -> 대체: 외래객1인당_면세점판매액",
                 "알선수수료비율": "호텔신라 사업보고서 (수동)", "백화점_성장율(YoY)": "산업부 유통업체 매출동향 -> 대체: KOSIS 백화점 판매액 YoY"}


def load_ref(path: Path) -> Dict[str, pd.Series]:
    if not path or not Path(path).exists():
        return {}
    d = pd.read_csv(path)
    d["period_end"] = pd.to_datetime(d["period_end"])
    return {n: pd.Series(g["value"].values, index=g["period_end"]).sort_index() for n, g in d.groupby("name")}


# =============================================================================
# 자동 해석
# =============================================================================
SIGNALS = [  # (라벨, 지표, 단위, 종류)
    ("중국인 입국자 3M YoY", "중국인_입국자(3M)YoY", "%", "pos"),
    ("중국인 2019 대비", "중국인_입국자_2019대비", "", "rec"),
    ("전체 외래객 2019 대비", "외래객_입국자_전체_2019대비", "", "rec"),
    ("화장품 수출 3M YoY", "화장품_수출금액(3M)YoY", "%", "pos"),
    ("기초화장품 수출 3M YoY", "기초화장품_수출금액(3M)YoY", "%", "pos"),
    ("중국향 수출 3M YoY", "중국_화장품수출금액(3M)YoY", "%", "pos"),
    ("미국향 수출 3M YoY", "미국_화장품수출금액(3M)YoY", "%", "pos"),
    ("면세점 판매 3M YoY", "면세점_판매액(3M)YoY", "%", "pos"),
    ("백화점 판매 3M YoY", "백화점_판매액(3M)YoY", "%", "pos"),
    ("화장품 소매판매 3M YoY", "화장품_소매판매액(3M)YoY", "%", "pos"),
    ("소비자심리지수", "소비자심리지수", "", "csi"),
    ("원/위안 YoY", "원위안환율YoY", "%", "info"),
]
STAR_SIGNAL = {"중국인_입국자(3M)YoY", "화장품_수출금액(3M)YoY", "기초화장품_수출금액(3M)YoY", "중국_화장품수출금액(3M)YoY"}


def _signal(D: Data, label: str, name: str, unit: str, kind: str) -> dict:
    s = D.opt(name)
    if s is None:
        return {"label": label, "missing": True}
    last = float(s.iloc[-1])
    prev = float(s.iloc[-4]) if len(s) > 3 else float("nan")
    pct = _pctile(s)
    if kind == "pos":
        state = "good" if last > 0 else "bad"
        trend = f"3개월 전 {_fmt(prev, unit)} -> {'가속' if last > prev else '둔화'}" if not math.isnan(prev) else ""
    elif kind == "rec":
        state = "good" if last >= 100 else ("warn" if last >= 70 else "bad")
        trend = "2019년 같은 달 = 100"
    elif kind == "csi":
        state = "good" if last >= 100 else "bad"
        trend = "100 위 = 낙관 우세"
    else:
        state, trend = "neutral", "참고 (위안 강세 = 중국인 구매력 상승)"
    return {"label": ("★ " if name in STAR_SIGNAL else "") + label, "missing": False, "value": _fmt(last, unit),
            "date": s.index[-1].strftime("%Y-%m"), "pct": pct, "state": state, "trend": trend}


def diagnosis(D: Data, extras: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    try:
        p = composite_parts(D)
        comp = p["comp"]
        c3 = comp.rolling(3).mean()
        lvl = comp.iloc[-1]
        chg = (c3.iloc[-1] - c3.iloc[-4]) if len(c3.dropna()) > 4 else float("nan")
        phase = ("확장" if chg > 0 else "둔화") if lvl >= 0 else ("회복" if chg > 0 else "수축")
        out.append(("종합지수", f"{lvl:+.2f} (장기평균 0), 3개월 평균의 3개월 변화 {chg:+.2f} -> {phase} 국면 ({comp.index[-1]:%Y-%m})."))
    except Missing:
        pass
    g = D.opt
    cn, rec = g("중국인_입국자(3M)YoY"), g("중국인_입국자_2019대비")
    if cn is not None:
        t = f"중국인 입국자 3M 전년비 {cn.iloc[-1]:+.1f}%"
        if rec is not None:
            t += f", 2019년 같은 달의 {rec.iloc[-1]:.0f}% 수준"
        out.append(("방한 관광객", t + "."))
    a, b = g("화장품_수출금액(3M)YoY"), g("중국_화장품수출금액(3M)YoY")
    if a is not None:
        t = f"화장품 수출 3M 전년비 {a.iloc[-1]:+.1f}%"
        if b is not None:
            t += f", 중국향 {b.iloc[-1]:+.1f}%"
        us = g("미국_화장품수출금액(3M)YoY")
        if us is not None:
            t += f", 미국향 {us.iloc[-1]:+.1f}%"
        prods = {k: g(f"{k}화장품_수출금액(3M)YoY") for k in ["기초", "색조"]}
        prods = {k: float(s.iloc[-1]) for k, s in prods.items() if s is not None}
        if prods:
            t += " / 제품별 " + ", ".join(f"{k} {v:+.1f}%" for k, v in prods.items())
        out.append(("화장품 수출", t + ". 가이드 관전포인트: 중국향과 기초화장품 수출 회복."))
    sh = g("중국향_수출비중(3M)")
    if sh is not None and len(sh) > 12:
        out.append(("중국 의존도", f"중국향 비중 {sh.iloc[-1]:.1f}% (1년 전 {sh.iloc[-13]:.1f}%)."))
    d, dpt = g("면세점_판매액(3M)YoY"), g("백화점_판매액(3M)YoY")
    if d is not None or dpt is not None:
        parts = []
        if d is not None:
            parts.append(f"면세점 {d.iloc[-1]:+.1f}%")
        if dpt is not None:
            parts.append(f"백화점 {dpt.iloc[-1]:+.1f}%")
        out.append(("국내 유통", "3M 전년비 " + ", ".join(parts) + "."))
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


def _reason(log: pd.DataFrame, detail: pd.DataFrame, src: str) -> str:
    msg = ""
    if detail is not None and len(detail) and "source" in detail:
        bad = detail[(detail["source"] == src) & (detail["status"] != "ok")]
        if len(bad):
            msg = "; ".join(f"{r['name']}: {r['note']}" for _, r in bad.head(2).iterrows())
    if not msg and log is not None and len(log):
        row = log[log["source"] == src]
        if len(row):
            msg = f"상태 {row['status'].iloc[0]}"
    return f"[{src}] {msg or '이 차트에 필요한 지표가 없음'}"


def build_dashboard(result: Dict[str, pd.DataFrame], out_path, title: str = "화장품·면세·방한관광 업황 대시보드",
                    since: str = "2016-01-01", ref_csv: Optional[Path] = None) -> Path:
    D = Data(result["long"], result["meta"])
    log = result.get("log", pd.DataFrame())
    detail = result.get("log_detail", pd.DataFrame())
    choice = result.get("choice", pd.DataFrame())
    ref = load_ref(Path(ref_csv) if ref_csv else Path(__file__).resolve().parent / "jipyo_cosmetics_ref_v1.csv")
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
                    f'해결: {esc(SOURCE_FIX.get(s_, ""))}</div>')
            note = ""
        except Exception as e:
            body, note = f'<div class="missing"><b>차트 생성 오류</b> {esc(type(e).__name__)}: {esc(str(e))}</div>', ""
        return (f'<div class="card{" wide" if wide else ""}"><h3>{esc(title_)}</h3>{body}'
                + (f'<p class="note">{esc(note)}</p>' if note else "") + "</div>")

    def section(sid: str, ttl: str, desc: str, cards: List[str]) -> str:
        return (f'<section id="{sid}"><h2>{esc(ttl)}</h2><p class="desc">{esc(desc)}</p>'
                f'<div class="grid">{"".join(cards)}</div></section>')

    def pair(nm: str, src: str, unit: str, lab: str) -> List[str]:
        try:
            a, b = level_and_yoy(D, nm, src, since, unit, lab)
            fa, fb = (lambda: a), (lambda: b)
        except Missing as e:
            def fa():
                raise e
            fb = fa
        return [card(star_title(D, nm, f"{lab}"), fa, src), card(star_title(D, nm, f"{lab} 전년비"), fb, src)]

    S = []
    S.append(section("s1", "1. 방한 관광객 (관광공사 출입국관광통계)",
                     "가이드: 화장품 매출 비중이 가장 큰 중국인 방문자 수가 핵심. 코로나 이후는 2019년 같은 달 대비 회복률로 본다.",
                     pair("중국인_입국자", "tour", "명", "중국인 입국자") + pair("일본인_입국자", "tour", "명", "일본인 입국자") + [
                         card("국적별 2019년 같은 달 대비 회복률", lambda: c_recovery(D), "tour"),
                         card("국적별 방한객 구성 (3M 평균)", lambda: c_mix(D), "tour")]))
    S.append(section("s2", "2. 화장품 수출 (관세청 품목별)", "HS 3304 전체와 제품별. 제품별 HS 는 지표상회 원본과 가장 비슷한 후보를 자동 선택.",
                     pair("화장품_수출금액", "trade", "백만달러", "화장품 수출금액") + pair("기초화장품_수출금액", "trade", "백만달러", "기초화장품 수출금액") + [
                         card("제품별 수출 (3M 평균)", lambda: c_products(D, since, False), "trade"),
                         card("제품별 수출 3M 전년비", lambda: c_products(D, since, True), "trade"),
                         card("화장품 kg당 수출단가의 역사적 위치", lambda: c_price_band(D, since), "trade"),
                         card("화장품 수입금액 (3M 평균)", lambda: multi_lines(
                             D, [("화장품_수입금액(3M평균)", "수입 (3M 평균)")], "trade", since, "백만달러")
                              | {"note": "수입 화장품이 늘면 국내 시장에서 해외 브랜드와의 경쟁이 커진다."}, "trade")]))
    S.append(section("s3", "3. 국가별 화장품 수출 (관세청 국가별, HS 3304)", "가이드: 중국향 수출이 가장 중요, 미국·일본향은 버팀목.",
                     pair("중국_화장품수출금액", "kcs", "백만달러", "중국향 수출금액") + [
                         card("국가별 수출 (3M 평균)", lambda: c_countries(D, since, False), "kcs"),
                         card("국가별 수출 3M 전년비", lambda: c_countries(D, since, True), "kcs"),
                         card("중국 의존도: 중국향 수출 비중과 중국인 방한객 비중", lambda: c_share(D, since), "calc")]))
    S.append(section("s4", "4. 백화점·면세점·화장품 소매판매 (통계청 소매판매액, 한국은행)",
                     "가이드 유통편: 백화점 거래액 증감률, 면세점 매출과 객단가, 중국인 방문자, 소비자심리지수.", [
                         card("면세점·백화점·화장품 소매판매 3M 전년비", lambda: c_retail_yoy(D, since), "kosis"),
                         card("면세점 판매액 (3M 평균)", lambda: multi_lines(D, [("면세점_판매액(3M평균)", "면세점")], "kosis", since,
                                                                       "백만원") | {"note": "통계청 소매업태별 판매액(경상). 지표상회 면세점_거래액3M 과 같은 계열."}, "kosis"),
                         card("외래객 1인당 면세점 판매액 (객단가 대체)", lambda: multi_lines(
                             D, [("외래객1인당_면세점판매액(3M평균)", "1인당 (3M 평균)")], "calc", since, "천원/명 (로그축)", ylog=True)
                              | {"note": "면세점 판매액(내국인 포함) / 방한 외래객. 2020~2022년 급등은 따이궁(대리구매상) 영향. "
                                         "지표상회 '외국인객단가'(면세점협회)의 대체 지표."}, "calc"),
                         card("소비자심리지수", lambda: multi_lines(D, [("소비자심리지수", "소비자심리지수")], "bok", since, "지수")
                              | {"note": "100 위 = 낙관 우세. 유통업종 선행지표 (가이드 유통편)."}, "bok"),
                         card("원/위안, 원/엔(100엔) 전년비", lambda: multi_lines(
                             D, [("원위안환율YoY", "원/위안"), ("원엔환율_100엔YoY", "원/100엔")], "ecos", since, "%", zero=True)
                              | {"note": "양수 = 그 통화 대비 원화 약세 = 중국·일본인에게 한국 쇼핑이 싸짐."}, "ecos")]))
    S.append(section("s5", "5. 선행지표 검증 (Lead-Lag)", "선행지표를 최적 시차만큼 앞당겨 표준화 값으로 겹침. 오른쪽 막대 = 시차별 상관계수.", [
        card("중국인 입국자 -> 면세점 판매", lambda: c_leadlag(D, "중국인_입국자(3M)YoY", "중국인 입국자 3M YoY",
                                                         "면세점_판매액(3M)YoY", "면세점 판매 3M YoY", "tour", since),
             "tour", extra_key="중국인 입국자 -> 면세점 판매"),
        card("중국인 입국자 -> 중국향 화장품 수출", lambda: c_leadlag(D, "중국인_입국자(3M)YoY", "중국인 입국자 3M YoY",
                                                              "중국_화장품수출금액(3M)YoY", "중국향 수출 3M YoY", "tour", since),
             "tour", extra_key="중국인 입국자 -> 중국향 수출"),
        card("원/위안 -> 중국향 화장품 수출", lambda: c_leadlag(D, "원위안환율YoY", "원/위안 YoY",
                                                           "중국_화장품수출금액(3M)YoY", "중국향 수출 3M YoY", "ecos", since),
             "ecos", extra_key="원/위안 -> 중국향 수출"),
        card("화장품 수출 -> 화장품 소매판매", lambda: c_leadlag(D, "화장품_수출금액(3M)YoY", "화장품 수출 3M YoY",
                                                           "화장품_소매판매액(3M)YoY", "화장품 소매판매 3M YoY", "trade", since),
             "trade", extra_key="화장품 수출 -> 소매판매")]))
    S.append(section("s6", "6. 화장품·면세·백화점 주가", "FinanceDataReader 월말 종가.", [
        card("종목별 주가 (2019 평균 = 100)", lambda: c_stocks(D), "price", wide=True)]))

    # ---- 7. 지표상회 원본 비교
    sim_rows, minis = [], []
    for jn in sorted(ref, key=lambda n: (not any(D.star(x) for x in D.meta.index[D.meta["jipyo_name"] == n])
                                         if len(D.meta) else True, n)):
        m = D.meta[D.meta["jipyo_name"] == jn] if len(D.meta) else pd.DataFrame()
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
            c = choice[(choice["name"] == nm) & (choice["picked"])]
            cand = f"HS {c['candidate'].iloc[0]}" if len(c) else ""
        sim_rows.append((jn, nm, sm, cand or D.m(nm, "source"), D.star(nm)))
        cid = f"j{len(minis)}"
        r = ref[jn]
        lo = r.index.min() - pd.DateOffset(months=6)
        o = ours[ours.index >= lo] * sm["scale"]
        specs[cid] = {"data": [line(o, "수집 지표", SERIES[0], width=1.8), line(r, "지표상회 원본", REF_DASH, dash="dot", width=1.6)],
                      "layout": {**layout(150, legend=False), "margin": {"l": 40, "r": 6, "t": 4, "b": 18}}}
        g = sm["grade"]
        minis.append(f'<div class="card"><h4>{"★ " if D.star(nm) else ""}{esc(jn)} <span class="g-{g}">{g} {GRADE_TEXT[g]}</span></h4>'
                     f'<div class="mv">상관 {sm["corr"]:.3f} · 오차(중앙값) {sm["mape"]:.1f}% · 겹침 {sm["n"]}개월'
                     f'{" · 단위 x" + format(sm["scale"], "g") if sm["scale"] != 1 else ""}</div><div id="{cid}" class="mchart"></div></div>')
    trs = []
    for jn, nm, sm, how, st in sim_rows:
        if sm is None:
            trs.append(f'<tr><td class="l">{"★ " if st else ""}{esc(jn)}</td><td class="l">{esc(nm)}</td><td>-</td><td>-</td><td>-</td>'
                       f'<td class="l">-</td><td class="l">{esc(how)}</td></tr>')
        else:
            trs.append(f'<tr><td class="l">{"★ " if st else ""}{esc(jn)}</td><td class="l">{esc(nm)}</td><td>{sm["n"]}</td>'
                       f'<td>{sm["corr"]:.3f}</td><td>{sm["mape"]:.1f}%</td><td class="l g-{sm["grade"]}">{sm["grade"]} '
                       f'{GRADE_TEXT[sm["grade"]]}</td><td class="l">{esc(str(how))}</td></tr>')
    grades = pd.Series([x[2]["grade"] for x in sim_rows if x[2] is not None])
    sim_html = (f'<section id="s7"><h2>7. 지표상회 원본과 비교 (2010-01 ~ 2022-03)</h2><p class="desc">원본 {len(ref)}개 계열 중 '
                f'비교 가능 {len(grades)}개: ' + ", ".join(f"{g} {int((grades == g).sum())}" for g in "ABCD") +
                '. 파란 실선 = 수집 지표, 회색 점선 = 지표상회 원본. 원본 마지막 달(추정치)은 비교에서 제외.</p>'
                '<div class="tbl" style="max-height:420px;margin-bottom:12px"><table><tr><th class="l">지표상회 계열</th><th class="l">수집 지표</th>'
                '<th>겹침</th><th>상관</th><th>오차</th><th class="l">등급</th><th class="l">수집 경로 / 대체</th></tr>'
                + "".join(trs) + f'</table></div><div class="mini">{"".join(minis)}</div></section>')

    # ---- 0. 종합
    sigs = [_signal(D, *x) for x in SIGNALS]
    n_good = sum(1 for x in sigs if not x["missing"] and x["state"] == "good")
    n_bad = sum(1 for x in sigs if not x["missing"] and x["state"] == "bad")
    n_na = sum(1 for x in sigs if x["missing"])
    st_word = {"good": "개선", "bad": "부진", "warn": "회복 중", "neutral": "참고"}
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
    top = (f'<section id="s0"><h2>0. 종합 진단</h2><p class="desc">왼쪽 띠 색: 초록 = 개선, 빨강 = 부진, 노랑 = 회복 중 '
           f'(색 옆에 글자로도 표시). ★ = 가이드가 꼽은 핵심 지표.</p><div class="score"><span class="pill g">개선 {n_good}</span>'
           f'<span class="pill b">부진 {n_bad}</span><span class="pill n">데이터 없음 {n_na}</span></div>'
           f'<div class="sig">{"".join(cards)}</div><h2 style="margin-top:16px;font-size:16px">자동 해석</h2>'
           f'<ul class="dx">{dx_html}</ul><div class="grid" style="margin-top:14px">'
           + card("화장품·면세 업황 종합지수 (핵심 지표 표준화 평균)", lambda: c_composite(D, "2012-01-01"), "tour", wide=True)
           + card("종합지수 그룹별 기여 (2019년 이후)", lambda: c_contrib(D), "tour", wide=True)
           + card("지표 히트맵: 최근 36개월, 2010년 이후 백분위", lambda: c_heatmap(D), "tour", wide=True)
           + "</div></section>")

    # ---- 8, 9 표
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
    snap = ('<section id="s8"><h2>8. 지표 스냅샷</h2><p class="desc">시리즈 키 = 공용 저장소(kr_industry_indicator_*)의 키. '
            '다른 업종과 키가 같으면 DB 에는 한 번만 저장된다.</p><div class="tbl"><table><tr><th class="l">범주</th><th class="l">지표</th>'
            '<th class="l">단위</th><th>최신</th><th>값</th><th>1년 전</th><th>백분위</th><th class="l">시리즈 키</th></tr>'
            + "".join(rows) + "</table></div></section>")
    lrows = ""
    if log is not None and len(log):
        for _, r in log.iterrows():
            stt = str(r.get("status", ""))
            c = {"ok": "#006c10", "partial": "#b86e00"}.get(stt, "#a33" if stt in ("fail", "empty") else "#666")
            m = r.get("message", "")
            lrows += (f'<tr><td class="l">{esc(str(r.get("source", "")))}</td><td class="l" style="color:{c};font-weight:600">{esc(stt)}</td>'
                      f'<td>{esc(str(r.get("series", "")))}</td><td class="l">{esc("" if pd.isna(m) else str(m))}</td></tr>')
    drows = ""
    if detail is not None and len(detail):
        for _, r in detail.iterrows():
            drows += (f'<tr><td class="l">{esc(str(r["source"]))}</td><td class="l">{esc(str(r["name"]))}</td>'
                      f'<td class="l">{esc(str(r["status"]))}</td><td class="l">{esc(str(r["note"]))}</td></tr>')
    crows = ""
    if len(choice):
        for _, r in choice.iterrows():
            crows += (f'<tr><td class="l">{esc(str(r["name"]))}</td><td class="l">{esc(str(r["candidate"]))}</td>'
                      f'<td>{"선택" if r["picked"] else ""}</td><td>{r.get("corr", np.nan):.3f}</td><td>{r.get("mape", np.nan):.1f}</td>'
                      f'<td class="l">{esc(str(r.get("grade", "")))}</td></tr>')
    logh = ('<section id="s9"><h2>9. 수집 로그</h2><div class="grid"><div class="card"><h3>수집원별</h3><table><tr><th class="l">수집원</th>'
            '<th class="l">상태</th><th>지표 수</th><th class="l">메시지</th></tr>' + lrows + '</table></div>'
            '<div class="card"><h3>HS 후보 선택 (지표상회 원본 대비)</h3><table><tr><th class="l">지표</th><th class="l">HS 후보</th><th></th>'
            '<th>상관</th><th>오차%</th><th class="l">등급</th></tr>' + crows + '</table></div>'
            '<div class="card wide"><h3>상세 (DB / API 보충 / 원 표에 추가한 행)</h3><div class="tbl" style="max-height:360px"><table>'
            '<tr><th class="l">수집원</th><th class="l">항목</th><th class="l">상태</th><th class="l">내용</th></tr>' + drows
            + '</table></div></div></div></section>')

    nav = ("<nav>" + "".join(f'<a href="#{a}">{b}</a>' for a, b in [
        ("s0", "종합"), ("s1", "방한 관광객"), ("s2", "화장품 수출"), ("s3", "국가별"), ("s4", "백화점·면세점"),
        ("s5", "선행성"), ("s6", "주가"), ("s7", "지표상회 비교"), ("s8", "스냅샷"), ("s9", "로그")]) + "</nav>")
    latest = max((s.dropna().index.max() for s in D.s.values() if len(s.dropna())), default=None)
    head = (f'<header><h1>{esc(title)}</h1><div class="sub">생성 {_dt.datetime.now():%Y-%m-%d %H:%M} | '
            f'데이터 최신 {latest:%Y-%m} | 지표 {len(D.s)}개 | 기준: 지표상회 업종지표 22년 5월호 1.화장품 + 4.유통</div></header>'
            if latest is not None else f'<header><h1>{esc(title)}</h1><div class="sub">데이터 없음</div></header>')
    doc = ("<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
           f"<title>{esc(title)}</title><script src='{PLOTLY_CDN}'></script><style>{CSS}</style></head><body>"
           + head + nav + "<main>" + top + "".join(S) + sim_html + snap + logh +
           "</main><footer>cosmetics_dashboard_v1 | 데이터: cosmetics_indicator_builder_v1 (investar)</footer>"
           "<script>const SPECS = " + json.dumps(specs, ensure_ascii=False) + ";" + JS + "</script></body></html>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def build_dashboard_from_csv(series_csv, meta_csv, log_csv=None, out_path=None, **kw) -> Path:
    """저장된 CSV 로 대시보드만 다시 만들기 (수집 재실행 없이)."""
    long_df, meta = pd.read_csv(series_csv), pd.read_csv(meta_csv)
    log, detail = pd.DataFrame(), pd.DataFrame()
    if log_csv and Path(log_csv).exists():
        lg = pd.read_csv(log_csv)
        log = lg[lg["level"] == "source"].reset_index(drop=True)
        detail = lg[lg["level"] == "detail"].reset_index(drop=True)
    out_path = out_path or Path(series_csv).with_name(Path(series_csv).stem.replace("series", "dashboard") + ".html")
    return build_dashboard({"long": long_df, "meta": meta, "log": log, "log_detail": detail}, out_path, **kw)
