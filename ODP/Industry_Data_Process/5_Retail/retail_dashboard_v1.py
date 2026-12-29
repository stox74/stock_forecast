# -*- coding: utf-8 -*-
"""
retail_dashboard_v1.py -- 유통 업황 대시보드 (v1, 2026-12-19)

입력: retail_indicator_builder_v1 의 결과 dict (long, meta, log, log_detail, choice) 또는 저장된 CSV
출력: HTML 1개 (Plotly CDN). 반도체·화장품·항공 대시보드와 같은 틀 (항공 대시보드 v2 의 빈 달 끊기 포함)

  0. 종합         : 신호 카드, 자동 해석, 업황 종합지수, 그룹별 기여, 지표 히트맵
  1. 심리·업태    : ★소비자심리지수, 업태별 거래액 증감(백화점·대형마트·편의점·무점포·면세점), 업태 구성, 산업부 vs 통계청
  2. 면세점       : ★면세점 거래액(3개월 합 전년비), ★협회 매출·객단가, ★알선수수료, ★중국인 방한객, 출국자
  3. 편의점       : 편의점 거래액, ★점포수·점포당 매출 증감률(산업부), 소비자물가
  4. 전자결제     : 무점포(온라인) 거래액, 온라인쇼핑·모바일 비중, 신용카드 이용금액
  5. 상품군       : 가전·가구·통신기기·승용차 / 의복·신발가방·음식료·화장품 판매액 증감
  6. 선행성       : 소비자심리 -> 백화점·소매판매, 중국인 방한객 -> 면세점, 신용카드 -> 소매판매
  7. 주가         : 백화점, 마트·편의점, 면세·온라인
  8. 지표상회 원본 비교 (A~D) + 통계청 vs 산업부 증감률 비교
  9~10. 스냅샷, 수집 로그

차트 규칙: 한 차트에 y축 하나, 계열 2개 이상이면 범례, 빈 달은 선을 끊음, 증감 막대는 파랑(+)/빨강(-).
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
REF_DASH = "#666666"
REF_CSV = "jipyo_retail_ref_v1.csv"

SOURCE_FIX = {
    "kosis": "KOSIS_API 등록표에 DT_1K41002(상품군별), DT_1KE10041·DT_1KE10071(온라인쇼핑) 확인, 또는 KEYS['KOSIS'] (엔진이 API 로 직접 조회).",
    "bok": "bok_econ_downloader 실행 (소비자심리지수·소비자물가지수·소매판매액지수_계절조정).",
    "ecos": "KEYS['ECOS_API_KEY'] (신용카드 이용금액은 ECOS 통계표 목록에서 자동 탐색).",
    "tour": "korea_tourism_collect_v2 로 방한객(E) 수집, 또는 KEYS['TOUR'] (엔진이 빈 달을 API 로 보충).",
    "motir": "python motir_retail_sales_v1.py --probe 로 사이트 확인 후 --pages 30 으로 과거 보도자료 수집, 또는 retail_manual_input_v1.csv 에 입력.",
    "manual": "retail_manual_input_v1.csv 에 면세점협회 매출·외국인 객단가, 호텔신라 알선수수료 비율을 이어 적기.",
    "price": "pip install finance-datareader",
    "calc": "구성 지표가 먼저 있어야 계산됨.",
    "overlap": "두 지표가 함께 있는 달이 코로나 구간(2020-02~2023-06)을 빼고 24개월 이상이어야 함 (KOSIS 업태별은 2020-01 부터).",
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
        raise Missing("kosis", f"종합지수 구성 지표 3개 미만 (관측 {COMP_CFG['min_obs']}개월 이상인 것: {list(zs)})")
    Z = pd.DataFrame(zs).sort_index()
    cnt = Z.notna().sum(axis=1)
    need = max(2, int(np.ceil(COMP_CFG["need_share"] * cnt.max())))
    order = list(dict.fromkeys(groups[c] for c in Z.columns))
    G = pd.DataFrame({g: Z[[c for c in Z.columns if groups[c] == g]].mean(axis=1) for g in order})
    comp = G.mean(axis=1).where(cnt >= need).dropna()
    if comp.empty:
        raise Missing("kosis", "구성 지표가 같은 달에 충분히 겹치지 않음")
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
    note = (COMP_NOTE + f" 최신 {last:%Y-%m}: {p['comp'].loc[last]:+.2f} (구성 {int(p['cnt'].loc[last])}/{p['max_cnt']}개)"
            + (f". 이 달에 빠진 지표: {', '.join(miss)}" if miss else "") + ".")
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


def c_heatmap(D: Data, months: int = 36) -> dict:
    rows, labels, texts = [], [], []
    ends = [D.s[n].dropna().index.max() for n, _, _ in HEATMAP_ROWS if D.opt(n) is not None]
    if len(ends) < 3:
        raise Missing("kosis", "히트맵 지표 3개 미만")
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
        raise Missing("kosis", "최근 36개월에 값이 있는 지표 3개 미만")
    data = [{"type": "heatmap", "z": rows[::-1], "x": [c.strftime("%Y-%m") for c in cols], "y": labels[::-1],
             "text": texts[::-1], "hoverinfo": "text", "zmin": 0, "zmax": 100,
             "colorscale": [[0, "#ec4647"], [0.5, "#efefef"], [1, "#257de0"]],
             "colorbar": {"title": {"text": "백분위"}, "thickness": 10}, "xgap": 2, "ygap": 2}]
    lay = layout(max(300, 24 * len(rows) + 70), legend=False, xdate=False)
    lay["margin"]["l"] = 190
    lay["xaxis"] = {"type": "category", "tickangle": -45, "nticks": 18, "tickfont": {"color": INK2}}
    return {"data": data, "layout": lay,
            "note": HEATMAP_NOTE}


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


def c_leadlag(D: Data, lead_nm: str, lead_lab: str, tgt_nm: str, tgt_lab: str, src: str, since: str) -> dict:
    lead, tgt = D.opt(lead_nm), D.opt(tgt_nm)
    if lead is None or tgt is None:
        raise Missing(src if lead is None else "kosis", f"{lead_nm} / {tgt_nm}")
    cc = xcorr(lead, tgt)
    if cc.dropna().empty:
        raise Missing("overlap", f"{lead_nm} / {tgt_nm}: 겹치는 기간 부족 (코로나 구간 제외 후 24개월 미만)")
    k = int(cc.abs().idxmax())
    r = float(cc.loc[k])
    sh0 = lead.copy()
    sh0.index = sh0.index + pd.offsets.MonthEnd(k)
    tt = tgt[(tgt.index >= pd.Timestamp("2012-01-01")) &
             ~((tgt.index >= pd.Timestamp("2020-02-01")) & (tgt.index <= pd.Timestamp("2023-06-30")))]
    n_obs = len(pd.concat([sh0, tt], axis=1, join="inner").dropna())
    short = f" 표본 {n_obs}개월로 짧아 참고용 (KOSIS 업태별은 2020-01 부터)." if n_obs < 48 else f" 표본 {n_obs}개월."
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
    return {"data": data, "layout": lay, "k": k, "r": r, "n": n_obs,
            "note": f"최대 상관 시차 {k}개월, r = {r:+.2f} (2012년 이후, 코로나 왜곡 2020-02~2023-06 제외).{short} "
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


def load_ref(path: Optional[Path]) -> Dict[str, pd.Series]:
    if not path or not Path(path).exists():
        return {}
    d = pd.read_csv(path, encoding="utf-8-sig")
    d["period_end"] = pd.to_datetime(d["period_end"])
    return {n: pd.Series(g["value"].values, index=g["period_end"]).sort_index() for n, g in d.groupby("name")}


# =============================================================================
# 유통 전용: 종합지수·히트맵·신호
# =============================================================================
COMPOSITE = [  # (지표, 방향, 그룹)
    ("소비자심리지수", 1, "소비 전반"), ("소매판매액지수_계절조정(3M)YoY", 1, "소비 전반"),
    ("신용카드이용금액(3M)YoY", 1, "소비 전반"),
    ("백화점_거래액(3M)YoY", 1, "오프라인"), ("대형마트_거래액(3M)YoY", 1, "오프라인"), ("편의점_거래액(3M)YoY", 1, "오프라인"),
    ("면세점_거래액(3M)YoY", 1, "면세"), ("중국인_입국자(3M)YoY", 1, "면세"),
    ("무점포소매_거래액(3M)YoY", 1, "온라인"), ("온라인쇼핑_거래액(3M)YoY", 1, "온라인"),
]
GROUP_COLOR = {"소비 전반": SERIES[0], "오프라인": SERIES[1], "면세": SERIES[2], "온라인": SERIES[3]}
COMP_CFG = {"since": "2010-01-01", "min_obs": 24, "clip": 3.0, "need_share": 0.6}
COMP_NOTE = ("그 달까지의 자료로 표준화(확장창, 최소 24개월), |z|<=3 제한, 그룹 동일가중. KOSIS 업태별 판매액이 2020-01 부터라 "
             "3개월 합 전년비는 2021-03 부터, 종합지수는 그 24개월 뒤부터 나온다.")
HEATMAP_ROWS = [
    ("소비자심리지수", "★ 소비자심리지수", 1), ("백화점_거래액(3M)YoY", "★ 백화점 3M YoY", 1),
    ("대형마트_거래액(3M)YoY", "★ 대형마트 3M YoY", 1), ("편의점_거래액(3M)YoY", "편의점 3M YoY", 1),
    ("면세점_거래액(3M)YoY", "★ 면세점 3M YoY", 1), ("중국인_입국자(3M)YoY", "★ 중국인 방한 3M YoY", 1),
    ("무점포소매_거래액(3M)YoY", "무점포(온라인) 3M YoY", 1), ("신용카드이용금액(3M)YoY", "신용카드 3M YoY", 1),
    ("산업부_백화점_매출증감률", "산업부 백화점", 1), ("산업부_대형마트_매출증감률", "산업부 대형마트", 1),
    ("산업부_편의점_매출증감률", "산업부 편의점", 1), ("화장품_판매액(3M)YoY", "화장품 판매 3M YoY", 1),
    ("의복_판매액(3M)YoY", "의복 판매 3M YoY", 1), ("가전제품_판매액(3M)YoY", "가전 판매 3M YoY", 1),
]
HEATMAP_NOTE = ("각 칸 = 그 달 값의 2010년 이후(자료 시작 이후) 백분위. 파랑일수록 높음. 빈 칸 = 그 달 자료 없음 "
                "(산업부는 수동 입력 2022-03 까지 + 수집기로 읽은 달만).")

SIGNALS = [  # (라벨, 지표, 단위, 종류, ★)
    ("소비자심리지수", "소비자심리지수", "", "csi100", 1),
    ("백화점 거래액 3M YoY", "백화점_거래액(3M)YoY", "%", "pos", 1),
    ("대형마트 거래액 3M YoY", "대형마트_거래액(3M)YoY", "%", "pos", 1),
    ("산업부 백화점 매출 증감", "산업부_백화점_매출증감률", "%", "pos", 1),
    ("산업부 대형마트 매출 증감", "산업부_대형마트_매출증감률", "%", "pos", 1),
    ("면세점 거래액 3M YoY", "면세점_거래액(3M)YoY", "%", "pos", 1),
    ("중국인 방한객 3M YoY", "중국인_입국자(3M)YoY", "%", "pos", 1),
    ("중국인 방한객 2019 대비", "중국인_입국자_2019대비", "", "rec", 0),
    ("외래객 1인당 면세 판매 YoY", "외래객1인당_면세점판매액YoY", "%", "pos", 0),
    ("알선수수료 비율", "알선수수료비율", "%", "fee", 1),
    ("편의점 거래액 3M YoY", "편의점_거래액(3M)YoY", "%", "pos", 0),
    ("편의점 점포수 증감률", "산업부_편의점_점포수증감률", "%", "pos", 1),
    ("편의점 점포당 매출 증감률", "산업부_편의점_점포당매출증감률", "%", "pos", 1),
    ("무점포(온라인) 3M YoY", "무점포소매_거래액(3M)YoY", "%", "pos", 0),
    ("신용카드 이용금액 3M YoY", "신용카드이용금액(3M)YoY", "%", "pos", 0),
    ("소비자물가 YoY", "소비자물가지수YoY", "%", "info", 0),
]


def _signal(D: Data, label: str, name: str, unit: str, kind: str, star: int,
            ref_end: Optional[pd.Timestamp] = None) -> dict:
    lab = ("★ " if star else "") + label
    s = D.opt(name)
    if s is None:
        return {"label": lab, "missing": True}
    last = float(s.iloc[-1])
    prev = float(s.iloc[-4]) if len(s) > 3 else float("nan")
    pct = _pctile(s)
    # 다른 핵심 지표들의 최신 월(중앙값)보다 6개월 넘게 뒤처지면 오래된 값 (수동 입력 갱신 필요)
    stale = ref_end is not None and s.index[-1] < ref_end - pd.DateOffset(months=6)
    if kind == "pos":
        state = "good" if last > 0 else "bad"
        trend = f"3개월 전 {_fmt(prev, unit)} -> {'가속' if last > prev else '둔화'}" if not math.isnan(prev) else ""
    elif kind == "rec":
        state = "good" if last >= 100 else ("warn" if last >= 70 else "bad")
        trend = "2019년 같은 달 = 100"
    elif kind == "csi100":
        state = "good" if last >= 100 else "bad"
        trend = f"기준 100 {'위 (낙관 우세)' if last >= 100 else '아래 (비관 우세)'}, 3개월 전 {prev:.1f} (선행지표)"
    elif kind == "fee":
        d12 = D.opt(name + "_전년차")
        dv = float(d12.iloc[-1]) if d12 is not None else float("nan")
        state = "neutral" if math.isnan(dv) else ("good" if dv <= 0 else "bad")
        trend = (f"1년 전 대비 {dv:+.1f}%p (오르면 면세점 수익성 악화)" if not math.isnan(dv) else "")
        return {"label": lab, "missing": False, "value": f"{last:.1f}%", "date": s.index[-1].strftime("%Y-%m"),
                "pct": pct, "state": "neutral" if stale else state, "trend": trend + (" | 오래된 값" if stale else "")}
    else:
        state, trend = "neutral", "물가가 오르면 편의점 가공식품 매출이 늘 수 있음 (가이드)"
    if stale:
        state, trend = "neutral", trend + " | 오래된 값 (수동 입력 갱신 필요)"
    return {"label": lab, "missing": False, "value": _fmt(last, unit), "date": s.index[-1].strftime("%Y-%m"),
            "pct": pct, "state": state, "trend": trend}


def diagnosis(D: Data, extras: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    try:
        p = composite_parts(D)
        comp = p["comp"]
        c3 = comp.rolling(3).mean()
        lvl = comp.dropna().iloc[-1]
        chg = (c3.iloc[-1] - c3.iloc[-4]) if len(c3) > 4 else float("nan")
        phase = "판단 보류 (최근 빈 달)" if pd.isna(chg) else \
            (("확장" if chg > 0 else "둔화") if lvl >= 0 else ("회복" if chg > 0 else "수축")) + " 국면"
        out.append(("종합지수", f"{lvl:+.2f} (장기평균 0), 3개월 평균의 3개월 변화 "
                             f"{'-' if pd.isna(chg) else format(chg, '+.2f')} -> {phase} ({comp.dropna().index[-1]:%Y-%m})."))
    except Missing:
        pass

    def last(nm, fmt="{:+.1f}%"):
        s = D.opt(nm)
        return None if s is None else (fmt.format(s.iloc[-1]), s.index[-1])

    v = last("소비자심리지수", "{:.1f}")
    if v:
        out.append(("소비 심리", f"소비자심리지수 {v[0]} ({v[1]:%Y-%m}). 100 위면 낙관 우세. 유통업 선행지표 (가이드)."))
    parts = []
    for nm, lab in [("백화점_거래액(3M)YoY", "백화점"), ("대형마트_거래액(3M)YoY", "대형마트"), ("편의점_거래액(3M)YoY", "편의점"),
                    ("무점포소매_거래액(3M)YoY", "무점포(온라인)")]:
        v = last(nm)
        if v:
            parts.append(f"{lab} {v[0]}")
    if parts:
        v = last("백화점_거래액(3M)YoY")
        out.append(("업태 (통계청, 3개월 합 전년비)", ", ".join(parts) + (f" ({v[1]:%Y-%m})" if v else "") +
                    ". 가이드: 백화점·대형마트 거래액 증감율이 핵심."))
    parts = []
    for nm, lab in [("산업부_백화점_매출증감률", "백화점"), ("산업부_대형마트_매출증감률", "대형마트"),
                    ("산업부_편의점_매출증감률", "편의점"), ("산업부_온라인_매출증감률", "온라인")]:
        v = last(nm)
        if v:
            parts.append(f"{lab} {v[0]} ({v[1]:%Y-%m})")
    if parts:
        out.append(("산업부 주요 업체 (전년 동월비)", ", ".join(parts) + "."))
    parts = []
    v = last("면세점_거래액(3M)YoY")
    if v:
        parts.append(f"면세점 거래액 3개월 합 전년비 {v[0]} ({v[1]:%Y-%m})")
    v = last("중국인_입국자_2019대비", "{:.0f}")
    if v:
        parts.append(f"중국인 방한객 2019년 같은 달의 {v[0]}% ({v[1]:%Y-%m})")
    v = last("알선수수료비율", "{:.1f}%")
    if v:
        parts.append(f"알선수수료 {v[0]} ({v[1]:%Y-%m})")
    if parts:
        out.append(("면세점", ", ".join(parts) + ". 가이드: 매출·객단가·알선수수료·중국인 방문자."))
    parts = []
    for nm, lab, f in [("산업부_편의점_점포수증감률", "점포수", "{:+.1f}%"), ("산업부_편의점_점포당매출증감률", "점포당 매출", "{:+.1f}%")]:
        v = last(nm, f)
        if v:
            parts.append(f"{lab} {v[0]} ({v[1]:%Y-%m})")
    v = last("소비자물가지수YoY")
    if v:
        parts.append(f"소비자물가 {v[0]}")
    if parts:
        out.append(("편의점", ", ".join(parts) + ". 가이드: 점포증가율·점포당 매출 증가율, 물가 상승 -> 가공식품 매출."))
    parts = []
    for nm, lab in [("가전제품_판매액(3M)YoY", "가전"), ("가구_판매액(3M)YoY", "가구"), ("의복_판매액(3M)YoY", "의복"),
                    ("신발가방_판매액(3M)YoY", "신발가방"), ("화장품_판매액(3M)YoY", "화장품"), ("음식료품_판매액(3M)YoY", "음식료")]:
        v = last(nm)
        if v:
            parts.append(f"{lab} {v[0]}")
    if parts:
        out.append(("상품군 (3개월 합 전년비)", ", ".join(parts) + "."))
    out.extend(extras)
    return out


def c_latest_bar(D: Data, items: Sequence[Tuple[str, str]], src: str, title_unit: str = "%") -> dict:
    """항목별 최신값 가로 막대 (같은 달 기준)."""
    vals = [(lab, D.opt(nm)) for nm, lab in items]
    vals = [(lab, s) for lab, s in vals if s is not None]
    if len(vals) < 2:
        raise Missing(src, ", ".join(n for n, _ in items))
    end = min(s.index.max() for _, s in vals)
    pts = sorted([(lab, float(s.loc[:end].iloc[-1])) for lab, s in vals], key=lambda x: x[1])
    data = [{"type": "bar", "orientation": "h", "y": [p[0] for p in pts], "x": [round(p[1], 2) for p in pts],
             "marker": {"color": [POS if p[1] >= 0 else NEG for p in pts]}, "hovertemplate": "%{x:+.1f}%<extra>%{y}</extra>",
             "showlegend": False}]
    lay = layout(max(240, 34 * len(pts) + 60), legend=False, xdate=False)
    lay["xaxis"] = {"title": {"text": title_unit, "font": {"size": 10}}, "zeroline": True, "zerolinecolor": AXIS,
                    "gridcolor": GRID, "tickfont": {"color": INK2}}
    lay["yaxis"] = {"automargin": True, "tickfont": {"color": INK}}
    return {"data": data, "layout": lay, "note": f"{end:%Y-%m} 기준 (모든 항목에 값이 있는 마지막 달). 파랑 = 증가, 빨강 = 감소."}


def c_source_compare(D: Data, kosis_nm: str, motir_nm: str, label: str, since: str) -> dict:
    a, b = D.opt(kosis_nm), D.opt(motir_nm)
    if a is None and b is None:
        raise Missing("motir", f"{kosis_nm} / {motir_nm}")
    data = []
    if a is not None:
        data.append(line(_since(a, since), "통계청 판매액 전년비 (전체 업체)", SERIES[0], width=2.2))
    if b is not None:
        data.append(line(_since(b, since), "산업부 주요 업체 전년 동월비", SERIES[1], dash="dot"))
    note = "통계청은 업태 전체 판매액, 산업부는 대형 업체(백화점 3사·대형마트 등) 매출. 방향은 같고 크기는 다를 수 있다."
    if a is not None and b is not None:
        j = pd.concat([a, b], axis=1).dropna()
        if len(j) >= 6:
            note += f" 겹치는 {len(j)}개월 상관 {j.iloc[:, 0].corr(j.iloc[:, 1]):.2f}, 차이 중앙값 {(j.iloc[:, 0] - j.iloc[:, 1]).median():+.1f}%p."
    return {"data": data, "layout": hline(layout(300, "%", zero=True), 0), "note": f"{label}: " + note}


GRADE_TEXT = {"A": "일치", "B": "근사", "C": "유사", "D": "상이", "-": "비교 불가"}
NOT_AVAILABLE = {
    "백화점_성장율(YoY)": "산업부 (수동 입력 = 지표상회 값 + 보도자료 수집기) -> '산업부_백화점_매출증감률', 비교 생략",
    "대형마트_성장율(YoY)": "산업부 -> '산업부_대형마트_매출증감률', 비교 생략",
    "편의점_성장율": "산업부 -> '산업부_편의점_매출증감률', 비교 생략",
    "편의점_점포증가율": "산업부 -> '산업부_편의점_점포수증감률' (보도자료 붙임, 수집기 실험적)",
    "점포당_매출액증가율": "산업부 -> '산업부_편의점_점포당매출증감률' (보도자료 붙임, 수집기 실험적)",
    "무점포소매(온라인)_성장율": "산업부 -> '산업부_온라인_매출증감률', 비교 생략",
    "면세점매출": "면세점협회 (수동 입력) -> '면세점매출_달러'. 크롤링 후보",
    "외국인객단가": "면세점협회 (수동 입력) -> '외국인객단가_달러', 대체: 외래객1인당_면세점판매액",
    "알선수수료비율": "호텔신라 사업보고서 (수동 입력, 분기 공시)",
}
GUIDE = ("지표상회 가이드 (22년 5월호): 백화점·대형마트는 거래액 증감율이 중요하고 품목별(화장품·의류·가구·가전) 매출도 함께 본다. "
         "면세점은 매출액·객단가·알선수수료와 중국인 방문자 수, 편의점은 점포증가율과 점포당 매출액 증가율. "
         "선행지표 소비자심리지수로 큰 흐름을 본다. 전자결제는 온라인 거래액과 신용카드 이용금액.")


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


def build_dashboard(result: Dict[str, pd.DataFrame], out_path, title: str = "유통 업황 대시보드",
                    since: str = "2019-01-01", ref_csv: Optional[Path] = None) -> Path:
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
                extras.append(("선행성", f"{extra_key}: 최대 상관 {sp['k']}개월 선행, r={sp['r']:+.2f}"
                                         + (f" (표본 {sp['n']}개월, 참고용)." if sp.get("n", 99) < 48 else ".")))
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

    def pair(nm: str, src: str, unit: str, lab: str, chg: str = "(3M)YoY", chg_label: str = "3개월 합 전년비") -> List[str]:
        try:
            a, b = level_and_change(D, nm, src, since, unit, lab, chg, chg_label)
            fa, fb = (lambda: a), (lambda: b)
        except Missing as e:
            err = e

            def fa():
                raise err
            fb = fa
        return [card(star_title(D, nm, lab), fa, src), card(star_title(D, nm, f"{lab} {chg_label}"), fb, src)]

    def ml(items, src, ytitle, note, zero=False, ylog=False, since_=None, ref100=False):
        def f():
            sp = multi_lines(D, items, src, since_ or since, ytitle, zero=zero, ylog=ylog)
            if ref100:
                hline(sp["layout"], 100)
            sp["note"] = note
            return sp
        return f

    S = []
    store_yoy = [("백화점_거래액(3M)YoY", "백화점"), ("대형마트_거래액(3M)YoY", "대형마트"), ("편의점_거래액(3M)YoY", "편의점"),
                 ("무점포소매_거래액(3M)YoY", "무점포(온라인)"), ("면세점_거래액(3M)YoY", "면세점"),
                 ("슈퍼마켓잡화점_거래액(3M)YoY", "슈퍼마켓")]
    S.append(section("s1", "1. 소비자심리와 유통업태별 매출 (가이드 1번)",
                     "통계청 소매업태별 판매액(경상, 2020-01~). 3개월 합 전년비로 계절·영업일 차이를 줄였다.", [
        card(star_title(D, "소비자심리지수", "소비자심리지수 (선행지표)"), ml(
            [("소비자심리지수", "소비자심리지수")], "bok", "지수", "기준 100: 위면 낙관 우세. 유통 매출보다 1~3개월 먼저 움직이는 경향.",
            ref100=True, since_="2016-01-01"), "bok"),
        card("업태별 거래액 (3개월 합 전년비)", ml(store_yoy, "kosis", "%",
                                             "같은 축에서 업태 간 온도 차이를 본다. 백화점·편의점 vs 대형마트·슈퍼의 엇갈림이 핵심.",
                                             zero=True), "kosis"),
        card("업태 구성 (판매액, 누적)", lambda: c_stack(D, [(n, n.replace("_거래액", "")) for n in
                                                     ["백화점_거래액", "대형마트_거래액", "편의점_거래액", "면세점_거래액",
                                                      "슈퍼마켓잡화점_거래액", "무점포소매_거래액", "전문소매점_거래액",
                                                      "승용차연료소매점_거래액"]], "kosis", since, "백만원",
                                                     "업태 8개 판매액. 무점포(온라인) 비중 확대가 구조적 흐름."), "kosis"),
        card("업태 비중 (업태 8개 합 대비)", ml([("무점포소매_비중", "무점포"), ("백화점_비중", "백화점"),
                                          ("대형마트_비중", "대형마트"), ("편의점_비중", "편의점"), ("면세점_비중", "면세점")],
                                         "calc", "%", "비중 = 업태 판매액 / 업태 8개 합 x 100."), "calc"),
        ] + pair("백화점_거래액", "kosis", "백만원", "백화점 거래액") + pair("대형마트_거래액", "kosis", "백만원", "대형마트 거래액") + [
        card("백화점: 통계청 vs 산업부", lambda: c_source_compare(D, "백화점_거래액YoY", "산업부_백화점_매출증감률", "백화점", "2015-01-01"), "motir"),
        card("대형마트: 통계청 vs 산업부", lambda: c_source_compare(D, "대형마트_거래액YoY", "산업부_대형마트_매출증감률", "대형마트", "2015-01-01"), "motir"),
        card("유통업 전체 거래액 (3M 평균)", ml([("유통업_전체거래액(3M평균)", "3개월 평균")], "kosis", "백만원",
                                           f"{D.m('유통업_전체거래액', 'description')}"), "kosis"),
        card("소매판매액지수(계절조정)·소비자물가 전년비", ml([("소매판매액지수_계절조정YoY", "소매판매액지수 (불변, 계절조정)"),
                                                     ("소비자물가지수YoY", "소비자물가")], "bok", "%",
                                                    "판매액(경상) 증가에서 물가 상승분을 빼면 실질 소비. 소매판매지수가 물가보다 낮으면 실질 감소.",
                                                    zero=True), "bok")], GUIDE))
    S.append(section("s2", "2. 면세점 (가이드 2번)", "면세점 거래액은 통계청, 협회 매출·외국인 객단가는 면세점협회, 알선수수료는 호텔신라 사업보고서.",
                     pair("면세점_거래액", "kosis", "백만원", "면세점 거래액") + [
        card(star_title(D, "면세점매출_달러", "면세점협회 매출 (달러)"), ml([("면세점매출_달러", "월 매출")], "manual", "USD",
                                                                   "수동 입력 (지표상회 값 2016~2022-03). 이후 달은 협회 자료를 이어 적거나 크롤러 추가.",
                                                                   since_="2016-01-01"), "manual"),
        card(star_title(D, "외국인객단가_달러", "외국인 객단가 (협회, 달러)"), ml([("외국인객단가_달러", "외국인 1인당 구매액")], "manual",
                                                                       "USD", "2020년 이후 급등 = 개별 관광객 대신 대량 구매(따이공) 비중 확대.",
                                                                       since_="2016-01-01"), "manual"),
        card("외래객 1인당 면세점 판매액 (대체 지표)", ml([("외래객1인당_면세점판매액(3M평균)", "3개월 평균")], "calc", "천원/명",
                                                     "면세점 판매액(내국인 포함) / 방한 외래객. 협회 객단가의 자동 대체 (화장품 업종과 같은 키)."), "calc"),
        card(star_title(D, "알선수수료비율", "알선수수료(송객수수료) 비율"), ml([("알선수수료비율", "호텔신라")], "manual", "%",
                                                                      "다이공 유치 경쟁의 비용. 오르면 매출이 늘어도 이익이 줄어든다 (가이드: 이중고).",
                                                                      since_="2015-01-01"), "manual"),
        card(star_title(D, "중국인_입국자", "중국인 방한객·국민 출국자 (2019 대비)"),
             lambda: c_recovery(D, [("중국인_입국자_2019대비", "중국인 방한객"), ("외래객_입국자_전체_2019대비", "방한 외래객 전체"),
                                    ("국내_출국자수_2019대비", "국민 출국자 (내국인 면세 수요)")], "tour"), "tour"),
        card("중국인 방한객 (3개월 합 전년비)", ml([("중국인_입국자(3M)YoY", "중국인")], "tour", "%",
                                             "면세점 매출의 선행지표 (6장 검증).", zero=True), "tour")]))
    S.append(section("s3", "3. 편의점 (가이드 3번)", "편의점 거래액은 통계청, 점포수·점포당 매출 증감률은 산업부 보도자료.",
                     pair("편의점_거래액", "kosis", "백만원", "편의점 거래액") + [
        card(star_title(D, "산업부_편의점_점포수증감률", "편의점: 매출 = 점포수 + 점포당 매출 (산업부)"), ml(
            [("산업부_편의점_매출증감률", "매출 증감률"), ("산업부_편의점_점포수증감률", "점포수 증감률"),
             ("산업부_편의점_점포당매출증감률", "점포당 매출 증감률")], "motir", "%",
            "매출 증감 ≈ 점포수 증감 + 점포당 매출 증감. 점포 출점이 둔화되면 점포당 매출이 버텨야 매출이 유지된다.",
            zero=True, since_="2015-01-01"), "motir"),
        card("편의점 거래액 전년비 vs 소비자물가", ml([("편의점_거래액YoY", "편의점 거래액 YoY"), ("소비자물가지수YoY", "소비자물가 YoY")],
                                               "kosis", "%", "가공식품이 편의점 매출의 약 45% (가이드). 물가 상승이 매출을 밀어 올리는 구간을 확인.",
                                               zero=True), "kosis")]))
    S.append(section("s4", "4. 전자결제·온라인 (가이드 4번)", "무점포 소매(통계청 업태), 온라인쇼핑 거래액(통계청 온라인쇼핑동향), 신용카드 이용금액(한국은행).",
                     pair("무점포소매_거래액", "kosis", "백만원", "무점포(온라인) 거래액") + pair("신용카드이용금액", "ecos", "", "신용카드 이용금액") + [
        card("온라인쇼핑 거래액·모바일 비중", ml([("모바일쇼핑_비중", "모바일 비중")], "kosis", "%",
                                           "온라인쇼핑 거래액 중 모바일 비중."), "kosis"),
        card("온라인 성장률: 통계청 vs 산업부", lambda: c_source_compare(D, "무점포소매_거래액YoY", "산업부_온라인_매출증감률", "온라인", "2019-01-01"), "motir")]))
    goods_d = [("가전제품_판매액(3M)YoY", "가전제품"), ("가구_판매액(3M)YoY", "가구"), ("통신기기컴퓨터_판매액(3M)YoY", "통신기기·컴퓨터"),
               ("승용차_판매액(3M)YoY", "승용차")]
    goods_n = [("의복_판매액(3M)YoY", "의복"), ("신발가방_판매액(3M)YoY", "신발·가방"), ("음식료품_판매액(3M)YoY", "음식료품"),
               ("화장품_판매액(3M)YoY", "화장품")]
    S.append(section("s5", "5. 상품군별 판매액 (가이드 5번)", "통계청 상품군별 판매액(경상). 내구재는 금리·주택거래, 준내구재는 날씨·외출, 화장품은 관광객 영향.", [
        card("내구재 (3개월 합 전년비)", ml(goods_d, "kosis", "%", "가전·가구는 이사·주택거래와 함께 움직인다.", zero=True), "kosis"),
        card("준·비내구재 (3개월 합 전년비)", ml(goods_n, "kosis", "%", "의복·신발은 백화점, 화장품은 면세·관광 흐름과 함께 본다.", zero=True), "kosis"),
        card("상품군 최신 3개월 합 전년비", lambda: c_latest_bar(D, goods_d + goods_n, "kosis"), "kosis", wide=True)]))
    S.append(section("s6", "6. 선행지표 검증 (Lead-Lag)", "선행지표를 최적 시차만큼 앞당겨 표준화 값으로 겹침. 코로나 왜곡 구간(2020-02~2023-06) 제외.", [
        card("소비자심리지수 -> 백화점 거래액", lambda: c_leadlag(D, "소비자심리지수", "소비자심리지수", "백화점_거래액(3M)YoY",
                                                         "백화점 3M YoY", "bok", since), "bok", extra_key="소비자심리 -> 백화점"),
        card("소비자심리지수 -> 유통업 전체", lambda: c_leadlag(D, "소비자심리지수", "소비자심리지수", "유통업_전체거래액(3M)YoY",
                                                        "유통업 전체 3M YoY", "bok", since), "bok", extra_key="소비자심리 -> 유통업 전체"),
        card("중국인 방한객 -> 면세점 거래액", lambda: c_leadlag(D, "중국인_입국자(3M)YoY", "중국인 방한 3M YoY",
                                                          "면세점_거래액(3M)YoY", "면세점 3M YoY", "tour", since), "tour",
             extra_key="중국인 방한 -> 면세점"),
        card("신용카드 이용금액 -> 유통업 전체", lambda: c_leadlag(D, "신용카드이용금액(3M)YoY", "신용카드 3M YoY",
                                                            "유통업_전체거래액(3M)YoY", "유통업 전체 3M YoY", "ecos", since), "ecos",
             extra_key="신용카드 -> 유통업 전체")]))
    S.append(section("s7", "7. 유통 주가", "FinanceDataReader 월말 종가 (쿠팡은 미국 상장, 달러).", [
        card("백화점", lambda: c_stocks(D, [("롯데쇼핑_주가", "롯데쇼핑"), ("신세계_주가", "신세계"), ("현대백화점_주가", "현대백화점")]), "price"),
        card("마트·편의점", lambda: c_stocks(D, [("이마트_주가", "이마트"), ("BGF리테일_주가", "BGF리테일"), ("GS리테일_주가", "GS리테일")]), "price"),
        card("면세·홈쇼핑·온라인", lambda: c_stocks(D, [("호텔신라_주가", "호텔신라"), ("현대홈쇼핑_주가", "현대홈쇼핑"), ("쿠팡_주가", "쿠팡")]), "price")]))

    sim_html = _similarity_section(D, ref, choice, specs, esc)

    # ---- 0. 종합
    ends = sorted(D.opt(x[1]).index[-1] for x in SIGNALS if D.opt(x[1]) is not None)
    ref_end = ends[len(ends) // 2] if ends else None
    sigs = [_signal(D, *x, ref_end=ref_end) for x in SIGNALS]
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
                         f'<div class="t">자료 시작 이후 백분위 {pct:.0f}</div></div>')
    dx = diagnosis(D, extras)
    dx_html = "".join(f"<li><b>{esc(a)}</b> : {esc(b)}</li>" for a, b in dx) or "<li>해석할 지표가 없습니다.</li>"
    top = (f'<section id="s0"><h2>0. 종합 진단</h2><p class="desc">왼쪽 띠 색: 초록 = 우호, 빨강 = 부진, 회색 = 참고·오래된 값. '
           f'★ = 가이드가 꼽은 핵심 지표. 카드마다 최신 월이 다르니 날짜를 함께 볼 것.</p>'
           f'<div class="score"><span class="pill g">우호 {n_good}</span><span class="pill b">부진 {n_bad}</span>'
           f'<span class="pill n">데이터 없음 {n_na}</span></div><div class="sig">{"".join(cards)}</div>'
           f'<h2 style="margin-top:16px;font-size:16px">자동 해석</h2><ul class="dx">{dx_html}</ul><div class="grid" style="margin-top:14px">'
           + card("유통 업황 종합지수 (핵심 지표 표준화 평균)", lambda: c_composite(D, "2021-01-01"), "kosis", wide=True)
           + card("종합지수 그룹별 기여", lambda: c_contrib(D, "2021-01-01"), "kosis", wide=True)
           + card("지표 히트맵: 최근 36개월 백분위", lambda: c_heatmap(D), "kosis", wide=True) + "</div></section>")

    snap, logh = _tables(D, log, detail, choice, esc)
    nav = ("<nav>" + "".join(f'<a href="#{a}">{b}</a>' for a, b in [
        ("s0", "종합"), ("s1", "심리·업태"), ("s2", "면세점"), ("s3", "편의점"), ("s4", "전자결제"), ("s5", "상품군"),
        ("s6", "선행성"), ("s7", "주가"), ("s8", "지표상회 비교"), ("s9", "스냅샷"), ("s10", "로그")]) + "</nav>")
    latest = max((s.dropna().index.max() for s in D.s.values() if len(s.dropna())), default=None)
    head = (f'<header><h1>{esc(title)}</h1><div class="sub">생성 {_dt.datetime.now():%Y-%m-%d %H:%M} | '
            f'데이터 최신 {latest:%Y-%m} | 지표 {len(D.s)}개 | 차트 {len(specs)}개 | 기준: 지표상회 업종지표 22년 5월호 4.유통</div></header>'
            if latest is not None else f'<header><h1>{esc(title)}</h1><div class="sub">데이터 없음</div></header>')
    doc = ("<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
           f"<title>{esc(title)}</title><script src='{PLOTLY_CDN}'></script><style>{CSS}</style></head><body>"
           + head + nav + "<main>" + top + "".join(S) + sim_html + snap + logh +
           "</main><footer>retail_dashboard_v1 | 데이터: retail_indicator_builder_v1 (investar)</footer>"
           "<script>const SPECS = " + json.dumps(specs, ensure_ascii=False) + ";" + JS + "</script></body></html>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def _similarity_section(D: Data, ref: Dict[str, pd.Series], choice: pd.DataFrame, specs: dict, esc) -> str:
    meta = D.meta
    rows, minis = [], []
    for jn in sorted(ref):
        m = meta[meta["jipyo_name"] == jn] if len(meta) else pd.DataFrame()
        if m.empty:
            rows.append((jn, "", None, NOT_AVAILABLE.get(jn, "수집 경로 없음 (로그 참고)"), False))
            continue
        nm = m.index[0]
        ours = D.opt(nm)
        if ours is None:
            rows.append((jn, nm, None, "데이터 없음", D.star(nm)))
            continue
        sm = similarity(ours, ref[jn])
        cand = ""
        if choice is not None and len(choice) and "picked" in choice:
            c = choice[(choice["name"] == nm) & (choice["picked"] == True)]  # noqa: E712
            cand = str(c["candidate"].iloc[0]) if len(c) else ""
        rows.append((jn, nm, sm, cand or D.m(nm, "source"), D.star(nm)))
        if sm["grade"] == "-":
            continue
        cid = f"j{len(minis)}"
        r = ref[jn]
        o = ours[ours.index >= r.index.min() - pd.DateOffset(months=6)] * sm["scale"]
        specs[cid] = {"data": [line(o, "수집 지표", SERIES[0], width=1.8), line(r, "지표상회 원본", REF_DASH, dash="dot", width=1.6)],
                      "layout": {**layout(150, legend=False), "margin": {"l": 40, "r": 6, "t": 4, "b": 18}}}
        g = sm["grade"]
        minis.append(f'<div class="card"><h4>{"★ " if D.star(nm) else ""}{esc(jn)} <span class="g-{g}">{g} {GRADE_TEXT[g]}</span></h4>'
                     f'<div class="mv">상관 {sm["corr"]:.3f} · 오차(중앙값) {sm["mape"]:.1f}% · 겹침 {sm["n"]}개월'
                     f'{" · 단위 x" + format(sm["scale"], "g") if sm["scale"] != 1 else ""}</div><div id="{cid}" class="mchart"></div></div>')
    trs = []
    for jn, nm, sm, how, st in rows:
        if sm is None or sm["grade"] == "-":
            trs.append(f'<tr><td class="l">{"★ " if st else ""}{esc(jn)}</td><td class="l">{esc(nm)}</td>'
                       f'<td>{"-" if sm is None else sm["n"]}</td><td>-</td><td>-</td><td class="l">-</td><td class="l">{esc(str(how))}</td></tr>')
        else:
            trs.append(f'<tr><td class="l">{"★ " if st else ""}{esc(jn)}</td><td class="l">{esc(nm)}</td><td>{sm["n"]}</td>'
                       f'<td>{sm["corr"]:.3f}</td><td>{sm["mape"]:.1f}%</td><td class="l g-{sm["grade"]}">{sm["grade"]} '
                       f'{GRADE_TEXT[sm["grade"]]}</td><td class="l">{esc(str(how))}</td></tr>')
    # 통계청 vs 산업부 증감률
    vrows = []
    for k, mo, lab in [("백화점_거래액YoY", "산업부_백화점_매출증감률", "백화점"), ("대형마트_거래액YoY", "산업부_대형마트_매출증감률", "대형마트"),
                       ("편의점_거래액YoY", "산업부_편의점_매출증감률", "편의점"), ("무점포소매_거래액YoY", "산업부_온라인_매출증감률", "온라인")]:
        a, b = D.opt(k), D.opt(mo)
        if a is None or b is None:
            continue
        j = pd.concat([a, b], axis=1).dropna()
        if len(j) < 3:
            continue
        vrows.append(f'<tr><td class="l">{lab}</td><td>{len(j)}</td><td>{j.index.min():%Y-%m}~{j.index.max():%Y-%m}</td>'
                     f'<td>{j.iloc[:, 0].corr(j.iloc[:, 1]):.2f}</td><td>{(j.iloc[:, 0] - j.iloc[:, 1]).median():+.1f}%p</td></tr>')
    vtab = ("" if not vrows else
            '<div class="card" style="margin-bottom:12px"><h3>통계청 판매액 전년비 vs 산업부 주요 업체 증감률 (같은 달)</h3>'
            '<table><tr><th class="l">업태</th><th>겹침</th><th>기간</th><th>상관</th><th>차이 중앙값</th></tr>' + "".join(vrows) +
            '</table><p class="note">산업부 값은 지표상회의 성장율 열과 같은 출처. 통계청은 업태 전체라 대형 업체 위주의 산업부와 크기가 다를 수 있다.</p></div>')
    grades = pd.Series([x[2]["grade"] for x in rows if x[2] is not None and x[2]["grade"] != "-"])
    return (f'<section id="s8"><h2>8. 지표상회 원본과 비교 (2010-01 ~ 2022-03)</h2><p class="desc">원본 {len(ref)}개 계열 중 등급 산출 '
            f'{len(grades)}개: ' + ", ".join(f"{g} {int((grades == g).sum())}" for g in "ABCD") +
            '. KOSIS 업태별·상품군별은 2020-01 부터라 겹침은 2020-01~2022-02. 산업부·협회·호텔신라 값은 수동 입력이 곧 원본이라 비교 생략.</p>'
            + vtab + '<div class="tbl" style="max-height:460px;margin-bottom:12px"><table><tr><th class="l">지표상회 계열</th>'
            '<th class="l">수집 지표</th><th>겹침</th><th>상관</th><th>오차</th><th class="l">등급</th><th class="l">수집 경로 / 대체</th></tr>'
            + "".join(trs) + f'</table></div><div class="mini">{"".join(minis)}</div></section>')


def _tables(D: Data, log, detail, choice, esc) -> Tuple[str, str]:
    rows = []
    for n in sorted(D.s, key=lambda n: (D.m(n, "category"), int(D.m(n, "sort_order", 0) or 0))):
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
            '화장품·항공과 키가 같으면 DB 에는 한 번만 저장된다 (예: kosis|101/DT_1K41003|T1|A1 백화점, tour|D|ALL 출국자).</p>'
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
    return snap, logh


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
