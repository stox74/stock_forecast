# -*- coding: utf-8 -*-
"""
auto_dashboard_v2.py -- 자동차·전기차 업황 대시보드 (v2, 2026-12-19)

v2 변경: 현대차 IR Sales Data 엑셀 지표 (국내공장 출하, 해외 공장별, 미국·유럽 소매·점유율, 지역별 수출,
         SUV·전기차·하이브리드 대수, 차종별 Top 12) 추가. auto_indicator_builder_v2 결과를 씀

입력: auto_indicator_builder_v2 의 결과 dict (long, meta, log, log_detail, raw, manual) 또는 저장된 CSV
출력: HTML 1개 (Plotly CDN). 운송·유통 대시보드와 같은 틀 (빈 달 선 끊기, 이중축 없음)

  0. 종합         : 신호 카드, 자동 해석, 지표 히트맵 (최근 36개월 백분위)
  1. 출하·생산    : ★현대차 국내·해외 판매(IR), ★공장별(미국·중국·인도), 자동차 생산·출하·재고 지수, 기아
  2. 판매·수출    : ★미국 판매, ★미국 중고차(CPI·Manheim), ★승용차·부품 수출, ★중국 판매, 경트럭 비중
  3. 타이어       : ★타이어 수출, ★타이어코드(PET·스틸) 단가·수출액
  4. 전기차·배터리 : ★중국 신에너지차·침투율, ★유럽·글로벌 EV(수동), ★리튬이온·양극재·동박·LiPF6 수출 금액·단가
  5. 차종         : ★현대차 SUV 내수·비중, 차급별 내수, 차종별 Top 12, ★전기차·친환경차 수출
  6. 선행성       : 지표 -> 주가 (시차별 상관)
  7. 주가         : 완성차·부품, 타이어·타이어코드, 배터리 셀, 배터리 소재
  8~10. 수동 입력 현황, 스냅샷, 수집 로그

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
    "auto": "python auto_sales_collector_v2.py 실행 (현대차 IR 월 판매·뉴스룸 차종·동방재부 중국). 처음 한 번은 --full.",
    "customs": "관세청 키(KEYS['CUSTOMS'] 또는 ODPD) 확인. 수출입 V7 HS 목록에 해당 코드를 추가하면 DB 에서 바로 읽음.",
    "fred": "FRED_data_by_FDR 에 시리즈 추가 또는 인터넷 연결 확인 (키 없이 fredgraph.csv 로도 받음).",
    "ecos": "KEYS['ECOS_API_KEY'] 확인. 코드 자동 탐색이 실패하면 cfg['ECOS_CODES'] = {'자동차_생산지수': ('통계표', '항목')}.",
    "irxls": "현대차 IR Sales Data 엑셀(5종)을 이 폴더 아래 _ir_files 에 넣고 수집기(PART 2-3) 실행. YoY 는 전년 파일도 필요.",
    "raw": "엔진 결과의 raw(차종별 원자료)가 비어 있음 -> 수집기(news) 실행 후 엔진 다시 실행.",
    "manual": "auto_manual_input_v1.csv 에 리포트·협회 보도자료 값을 옮겨 적기 (series 이름은 양식 그대로).",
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
            "note": "각 칸 = 그 달 값의 2010년 이후(자료 시작 이후) 백분위. 파랑일수록 높음(판매·수출·가격 강세). 빈 칸 = 자료 없음."}


def c_top_models(D: Data, prefix: str, n: int = 12, title_pre: str = "") -> dict:
    """뉴스룸 차종별 국내 판매: 최근 12개월 합 상위 n개 (가로 막대). 막대 색 = 차급."""
    items = []
    end = None
    is_model = lambda sid: sid.startswith(prefix) and ("|M|" in sid or "|MODEL|" in sid)
    for sid, s in D.raw.items():
        if is_model(sid) and len(s):
            end = s.index.max() if end is None else max(end, s.index.max())
    if end is None:
        raise Missing("raw", prefix + "*")
    start = end - pd.DateOffset(months=12)
    for sid, s in D.raw.items():
        if not is_model(sid):
            continue
        v = s[(s.index > start) & (s.index <= end)].sum()
        if v > 0:
            items.append((sid.rsplit("|", 1)[-1], float(v), D.raw_grp.get(sid, "")))
    if not items:
        raise Missing("raw", prefix + "*")
    items = sorted(items, key=lambda x: -x[1])[:n][::-1]
    grps = sorted({g for _, _, g in items})
    cmap = {g: SERIES[i % len(SERIES)] for i, g in enumerate(grps)}
    data = [{"type": "bar", "orientation": "h", "x": [round(v) for _, v, _ in items], "y": [m for m, _, _ in items],
             "marker": {"color": [cmap[g] for _, _, g in items]}, "name": "12개월 합",
             "text": [g for _, _, g in items], "hovertemplate": "%{y}: %{x:,.0f}대 (%{text})<extra></extra>"}]
    lay = layout(max(300, 24 * len(items) + 60), "", legend=False, xdate=False)
    lay["margin"]["l"] = 110
    lay["xaxis"]["title"] = {"text": "대 (최근 12개월 합)", "font": {"size": 10, "color": INK2}}
    return {"data": data, "layout": lay,
            "note": f"{title_pre}{start + pd.offsets.MonthEnd(1):%Y-%m}~{end:%Y-%m} 합계 (색 = 차급: "
                    + ", ".join(g or "기타" for g in grps) + ")."}


# =============================================================================
# 자동차 전용: 신호·해석
# =============================================================================
SIGNALS = [  # (라벨, 지표, 단위, 종류, ★)   pos = 전년비 + 이면 우호, lvl = 백분위 60 이상 우호 / 40 이하 부진
    ("현대차 총판매 3M YoY", "현대차_총판매(3M)YoY", "%", "pos", 1),
    ("현대차 해외판매 3M YoY", "현대차_해외판매(3M)YoY", "%", "pos", 1),
    ("자동차 출하지수 3M YoY", "자동차_출하지수(3M)YoY", "%", "pos", 1),
    ("출하-재고 순환", "자동차_출하재고순환", "%p", "pos", 0),
    ("미국 자동차 판매 (연율)", "미국_자동차판매", "백만대", "lvl", 1),
    ("미국 중고차 CPI YoY", "미국_중고차CPIYoY", "%", "pos", 1),
    ("승용차 수출 3M YoY", "승용차수출(3M)YoY", "%", "pos", 1),
    ("부품 수출 3M YoY", "자동차부품수출(3M)YoY", "%", "pos", 1),
    ("중국 자동차 판매 3M YoY", "중국_자동차판매(3M)YoY", "%", "pos", 1),
    ("타이어 수출 3M YoY", "타이어수출(3M)YoY", "%", "pos", 1),
    ("PET 타이어코드 단가 YoY", "PET타이어코드_단가YoY", "%", "pos", 1),
    ("스틸코드 단가 YoY", "스틸코드_단가YoY", "%", "pos", 1),
    ("중국 신에너지차 침투율", "중국_신에너지차비중", "%", "lvl", 1),
    ("리튬이온 수출 3M YoY", "리튬이온전지수출(3M)YoY", "%", "pos", 1),
    ("양극재 수출 3M YoY", "양극재수출(3M)YoY", "%", "pos", 1),
    ("동박 수출 3M YoY", "동박수출(3M)YoY", "%", "pos", 1),
    ("현대차 SUV 비중", "현대차_SUV비중", "%", "lvl", 1),
    ("국내공장 출하 3M YoY", "현대차_국내공장출하(3M)YoY", "%", "pos", 1),
    ("미국 공장 3M YoY", "현대차_미국공장(3M)YoY", "%", "pos", 1),
    ("현대차 미국 점유율", "현대차_미국점유율", "%", "lvl", 1),
    ("현대차 전기차 수출 YoY", "현대차_전기차수출YoY", "%", "pos", 1),
    ("전기차 수출 3M YoY", "전기차수출(3M)YoY", "%", "pos", 1),
]
HEATMAP_ROWS = [
    ("현대차_총판매(3M)YoY", "★ 현대차 판매 3M YoY", 1), ("현대차_해외판매(3M)YoY", "★ 현대차 해외 3M YoY", 1),
    ("자동차_출하지수(3M)YoY", "★ 자동차 출하 3M YoY", 1), ("미국_자동차판매", "★ 미국 판매(연율)", 1),
    ("미국_중고차CPI", "★ 미국 중고차 CPI", 1), ("승용차수출(3M)YoY", "★ 승용차 수출 3M YoY", 1),
    ("자동차부품수출(3M)YoY", "★ 부품 수출 3M YoY", 1), ("중국_자동차판매(3M)YoY", "★ 중국 판매 3M YoY", 1),
    ("타이어수출(3M)YoY", "★ 타이어 수출 3M YoY", 1), ("PET타이어코드_단가", "★ PET 타이어코드 단가", 1),
    ("스틸코드_단가", "★ 스틸코드 단가", 1), ("중국_신에너지차비중", "★ 중국 NEV 침투율", 1),
    ("리튬이온전지수출(3M)YoY", "★ 리튬이온 3M YoY", 1), ("양극재수출_단가", "★ 양극재 단가", 1),
    ("동박수출_단가", "★ 동박 단가", 1), ("LiPF6수출_단가", "★ LiPF6 단가", 1), ("현대차_SUV비중", "★ 현대차 SUV 비중", 1),
    ("전기차수출(3M)YoY", "★ 전기차 수출 3M YoY", 1), ("현대차_국내공장출하(3M)YoY", "★ 국내공장 출하 3M YoY", 1),
    ("현대차_미국점유율", "★ 현대차 미국 점유율", 1),
]
GUIDE = ("지표상회 7.자동차_전기차: (1) 출하 = 현대차 국내·해외, 중국·미국·인도 공장별, (2) 판매 = 미국 중고차 지수, 자동차·부품 수출, "
         "중국·미국 판매, (3) 타이어 = 수출, 타이어코드(PET·스틸) 단가, (4) 전기차 = 글로벌·유럽·중국 판매, 리튬이온·NCM 양극재·동박·"
         "LiPF6 수출, (5) 차종 = 현대차 SUV 비중·내수, 전기차 수출. "
         "자동 수집: 현대차 IR·뉴스룸, 관세청 HS, FRED, ECOS, 동방재부(중국). 수동 입력: 공장별 출하(IR 엑셀 없을 때), Manheim, "
         "유럽·글로벌 EV, 국내 전기차 대수.")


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

    def join(items, tail=""):
        parts = []
        for nm, lab, f in items:
            v = last(nm, f)
            if v:
                parts.append(f"{lab} {v[0]} ({v[1]:%Y-%m})")
        return (", ".join(parts) + tail) if parts else ""

    t = join([("현대차_총판매(3M)YoY", "현대차 판매 3M YoY", "{:+.1f}%"), ("현대차_해외판매(3M)YoY", "해외 3M YoY", "{:+.1f}%"),
              ("현대차_해외비중", "해외 비중", "{:.1f}%"), ("자동차_출하지수(3M)YoY", "국내 자동차 출하 3M YoY", "{:+.1f}%"),
              ("자동차_출하재고순환", "출하-재고", "{:+.1f}%p"), ("현대차_국내공장출하", "국내공장 출하", "{:,.0f}대"),
              ("현대차_미국공장", "미국 공장", "{:,.0f}대"), ("현대차_중국공장", "중국 공장", "{:,.0f}대"),
              ("현대차_인도공장", "인도 공장", "{:,.0f}대")],
             ". 출하 증가율이 재고 증가율을 웃돌면(출하-재고 +) 재고 소진 국면.")
    if t:
        out.append(("출하", t))
    t = join([("미국_자동차판매", "미국 판매(연율)", "{:.1f}백만대"), ("미국_중고차CPIYoY", "미국 중고차 CPI YoY", "{:+.1f}%"),
              ("Manheim_중고차지수YoY", "Manheim YoY", "{:+.1f}%"), ("현대차_미국점유율", "현대차 미국 점유율", "{:.1f}%"),
              ("승용차수출(3M)YoY", "승용차 수출 3M YoY", "{:+.1f}%"),
              ("자동차부품수출(3M)YoY", "부품 수출 3M YoY", "{:+.1f}%"), ("중국_자동차판매(3M)YoY", "중국 판매 3M YoY", "{:+.1f}%")],
             ". 미국 중고차 가격 강세는 신차 가격 결정력(인센티브 축소)으로 이어진다.")
    if t:
        out.append(("판매·수출", t))
    t = join([("타이어수출(3M)YoY", "타이어 수출 3M YoY", "{:+.1f}%"), ("승용차타이어수출_단가YoY", "승용차 타이어 단가 YoY", "{:+.1f}%"),
              ("PET타이어코드_단가YoY", "PET 타이어코드 단가 YoY", "{:+.1f}%"), ("스틸코드_단가YoY", "스틸코드 단가 YoY", "{:+.1f}%")],
             ". 타이어 단가가 오르고 원재료(타이어코드) 단가가 내리면 타이어사 마진 개선.")
    if t:
        out.append(("타이어", t))
    t = join([("중국_신에너지차비중", "중국 NEV 침투율", "{:.1f}%"), ("중국_신에너지차판매(3M)YoY", "중국 NEV 3M YoY", "{:+.1f}%"),
              ("유럽_BEV판매YoY", "유럽 BEV YoY", "{:+.1f}%"), ("리튬이온전지수출(3M)YoY", "리튬이온 수출 3M YoY", "{:+.1f}%"),
              ("양극재수출(3M)YoY", "양극재 3M YoY", "{:+.1f}%"), ("양극재수출_단가YoY", "양극재 단가 YoY", "{:+.1f}%"),
              ("동박수출(3M)YoY", "동박 3M YoY", "{:+.1f}%")],
             ". 양극재 단가는 리튬·니켈 가격을 2~3개월 늦게 따라간다.")
    if t:
        out.append(("전기차·배터리", t))
    t = join([("현대차_SUV비중", "현대차 SUV 비중", "{:.1f}%"), ("현대차_SUV내수YoY", "SUV 내수 YoY", "{:+.1f}%"),
              ("현대차_전기차수출", "현대차 전기차 수출", "{:,.0f}대"), ("현대차_전기차수출비중", "수출 중 전기차", "{:.1f}%"),
              ("전기차수출(3M)YoY", "전기차 수출 3M YoY", "{:+.1f}%"), ("전기차수출비중", "승용차 수출 중 전기차", "{:.1f}%")],
             ". SUV·제네시스 비중이 오르면 대당 판매단가(ASP)가 올라간다.")
    if t:
        out.append(("차종", t))
    out.extend(extras)
    return out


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


def build_dashboard(result: Dict[str, pd.DataFrame], out_path, title: str = "자동차·전기차 업황 대시보드",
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
    # ---- 1. 출하·생산
    plants = [("현대차_미국공장", "미국(HMMA+HMGMA)"), ("현대차_중국공장", "중국(BHMC)"), ("현대차_인도공장", "인도(HMI)"),
              ("현대차_체코공장", "체코(HMMC)"), ("현대차_튀르키예공장", "튀르키예(HMTR)"), ("현대차_브라질공장", "브라질(HMB)"),
              ("현대차_인도네시아공장", "인도네시아(HMMI)"), ("현대차_베트남공장", "베트남")]
    S.append(section("s1", "1. 출하·생산 (표 1행)", "현대차 IR 월 판매 공시(도매, CKD 포함): 국내 판매와 해외 판매(= 국내공장 수출 + 해외공장 판매). "
                     "공장별은 IR Sales Data 엑셀(_ir_files) 또는 수동 입력. 국내 공장 전체는 광공업 자동차 생산·출하·재고 지수(ECOS).", [
        card(st("현대차_해외판매", "현대차 국내·해외 판매 (대, 월)"), ml(
            [("현대차_국내판매", "국내"), ("현대차_해외판매", "해외"), ("현대차_총판매", "합계")], "auto", "대",
            "IR 공시. 해외 = 국내공장 수출 + 해외공장 판매.", since_="2019-01-01"), "auto")]
        + pair("현대차_총판매", "auto", "대", "현대차 총판매", *M3, since_="2019-01-01") + [
        card(st("현대차_국내공장출하", "현대차 국내공장 출하: 내수·수출 (대, 월)"), ml(
            [("현대차_국내공장내수", "내수"), ("현대차_국내공장수출", "수출"), ("현대차_국내공장출하", "출하 합계")], "irxls", "대",
            "IR Sales Data (Unit Sales by Model). 연도별 엑셀을 더 넣으면 과거가 길어진다.", since_="2016-01-01"), "irxls"),
        card(st("현대차_해외공장합계", "현대차 국내공장 vs 해외공장 (대, 월)"), ml(
            [("현대차_국내공장출하", "국내공장"), ("현대차_해외공장합계", "해외공장 합계")], "irxls", "대",
            "해외공장 = Global Plant Sales 합계 (CKD 포함).", since_="2016-01-01"), "irxls"),
        card(st("현대차_미국공장", "현대차 해외 공장별 판매 (대, 월)"), ml(plants, "irxls", "대",
                                                                 "IR Global Plant Sales (현지 판매 + 수출).", since_="2016-01-01"),
             "irxls", wide=True),
        card(st("현대차_미국공장", "현대차 공장별 출하 3개월 합 전년비"), ml(
            [(n + "(3M)YoY", lab) for n, lab in plants[:4]], "irxls", "%", "미국·중국·인도 공장 방향.", zero=True,
            since_="2016-01-01"), "irxls"),
        card(st("자동차_출하지수", "국내 자동차 생산·출하·재고 지수 (2020 = 100)"), ml(
            [("자동차_생산지수", "생산"), ("자동차_출하지수", "출하"), ("자동차_재고지수", "재고")], "ecos", "2020 = 100",
            "광공업동향 자동차 및 트레일러 (원계열). 국내 공장 출하 = 현대·기아·GM·KGM·르노 합."), "ecos"),
        card("자동차 출하 - 재고 증가율 (재고 순환)", ml([("자동차_출하재고순환", "출하 YoY - 재고 YoY")], "calc", "%p",
                                                     "플러스로 돌아서면 재고 소진(업황 개선), 마이너스가 깊어지면 재고 부담.", zero=True),
             "calc"),
        card("현대차 해외 판매 비중 (%)", ml([("현대차_해외비중", "해외 / (국내 + 해외)")], "calc", "%",
                                       "환율·관세 민감도가 큰 해외 비중.", since_="2019-01-01"), "calc"),
        card("기아 국내·해외 판매 (대, 월)", ml([("기아_국내판매", "국내"), ("기아_해외판매", "해외")], "auto", "대",
                                         "뉴스룸 보도자료 (최근 슬러그 주소가 있는 달부터).", since_="2019-01-01"), "auto"),
        card("미국 자동차 조립 (연율, 백만대)", ml([("미국_자동차조립", "미국 조립")], "fred", "백만대",
                                          "연준 G.17. 현대차 미국 공장 가동의 바탕."), "fred")],
        GUIDE))
    # ---- 2. 판매·수출
    S.append(section("s2", "2. 판매·수출 (표 2행)", "미국 판매(BEA)·중고차(CPI, Manheim 수동), 국내 승용차·부품 수출(관세청 HS 8703·8708), "
                     "중국 판매(중국자동차공업협회, 동방재부 재게시).",
                     pair("미국_자동차판매", "fred", "백만대(연율)", "미국 자동차 판매 (계절조정 연율)") + [
        card(st("미국_중고차CPI", "미국 중고차 가격: CPI vs Manheim (2020 = 100)"), ml(
            [("미국_중고차CPI", "중고차 CPI"), ("Manheim_중고차지수", "Manheim (수동)"), ("미국_신차CPI", "신차 CPI")], "fred",
            "2020 = 100", "Manheim 도매가가 CPI 중고차(소매)를 1~2개월 앞선다.", rebase="2020"), "fred"),
        card(st("미국_중고차CPI", "미국 중고차·신차 가격 전년비"), ml(
            [("미국_중고차CPIYoY", "중고차 CPI"), ("Manheim_중고차지수YoY", "Manheim"), ("미국_신차CPIYoY", "신차 CPI")], "fred",
            "%", "중고차 가격이 신차보다 강하면 신차 인센티브가 줄어든다.", zero=True), "fred")]
        + pair("승용차수출", "customs", "백만달러", "승용차 수출 (HS 8703)", *M3)
        + pair("자동차부품수출", "customs", "백만달러", "자동차 부품 수출 (HS 8708)", *M3)
        + pair("중국_자동차판매", "auto", "", "중국 자동차 판매", *M3) + [
        card(st("현대차_미국소매", "현대차 미국·유럽 소매 판매 (대, 월)"), ml(
            [("현대차_미국소매", "미국 (제네시스 포함)"), ("현대차_유럽소매", "유럽 법인")], "irxls", "대",
            "IR US / Europe Retail Sales.", since_="2016-01-01"), "irxls"),
        card(st("현대차_미국점유율", "현대차 미국 점유율·SUV 비중 (%)"), ml(
            [("현대차_미국점유율", "미국 점유율"), ("현대차_미국SUV비중", "미국 판매 중 SUV")], "irxls", "%",
            "점유율 = 현대차 미국 소매 / 미국 전체 시장.", since_="2016-01-01"), "irxls"),
        card(st("국내공장수출_미국", "국내공장 수출 지역별 (대, 월)"), ml(
            [("국내공장수출_미국", "미국"), ("국내공장수출_북미", "북미 합계"), ("국내공장수출_유럽", "유럽"),
             ("국내공장수출_기타", "중남미·러시아·중동·아태")], "irxls", "대", "IR Export by Region. 관세 영향은 미국 줄로.",
            since_="2016-01-01"), "irxls"),
        card("미국 경트럭(SUV·픽업) 판매 비중 (%)", ml([("미국_경트럭비중", "경트럭 / (승용 + 경트럭)")], "calc", "%",
                                                "미국 시장도 SUV 로 이동. 현대·기아 SUV 라인업에 우호."), "calc"),
        card("중국 자동차 판매·생산·수출", ml([("중국_자동차판매", "판매"), ("중국_자동차생산", "생산"), ("중국_자동차수출", "수출")],
                                       "auto", "", "단위는 동방재부 표기 (보통 만대 또는 대). 중국 수출 급증 = 신흥국 경쟁 심화.",
                                       since_="2018-01-01"), "auto"),
        card("미국 자동차 재고/판매 비율", ml([("미국_자동차재고판매비율", "재고 / 판매")], "fred", "개월",
                                       "낮을수록 공급 부족 -> 가격 강세."), "fred"),
        card("승용차 수출물가 (원화, 2020 = 100)", ml([("승용차_수출물가", "승용차 수출물가")], "ecos", "2020 = 100",
                                                "환율·가격 효과. 수출 대수와 함께 보면 믹스 개선 여부를 볼 수 있다."), "ecos")]))
    # ---- 3. 타이어
    S.append(section("s3", "3. 타이어 (표 3행)", "관세청 HS 4011(타이어), 5902.20(PET 타이어코드), 5902.10(나일론), 7312.10(스틸코드 대용). "
                     "단가 = 수출액 / 수출 중량 (USD/kg).",
                     pair("타이어수출", "customs", "백만달러", "타이어 수출 (HS 4011)", *M3) + [
        card(st("PET타이어코드_단가", "타이어코드·타이어 수출 단가 (USD/kg)"), ml(
            [("PET타이어코드_단가", "PET 타이어코드"), ("나일론타이어코드_단가", "나일론 타이어코드"), ("스틸코드_단가", "스틸코드"),
             ("승용차타이어수출_단가", "승용차 타이어")], "customs", "USD/kg",
            "타이어 단가가 오르고 코드 단가가 내리면 타이어사 마진 확대, 반대면 코드사(효성첨단소재·고려제강) 우호."), "customs"),
        card(st("PET타이어코드", "타이어코드 수출액 (백만달러)"), ml(
            [("PET타이어코드", "PET"), ("나일론타이어코드", "나일론"), ("스틸코드", "스틸코드")], "customs", "백만달러",
            "월 수출액."), "customs"),
        card("타이어 수출 vs 미국 신차 판매 (3개월 합 전년비)", ml(
            [("타이어수출(3M)YoY", "타이어 수출"), ("미국_경량차판매_원계열(3M)YoY", "미국 경량차 판매")], "customs", "%",
            "한국 타이어 수출의 큰 몫이 북미 교체·신차용.", zero=True), "customs"),
        card("타이어코드 판가 (수동)", ml([("PET타이어코드_가격", "PET 타이어코드 판가")], "manual", "USD/kg",
                                    "리포트 값. 관세청 단가와 방향 비교."), "manual")]))
    # ---- 4. 전기차·배터리
    S.append(section("s4", "4. 전기차·배터리 (표 4행)", "중국 신에너지차(BEV+PHEV, 동방재부), 유럽 BEV(ACEA)·글로벌 EV(Rho Motion)는 수동. "
                     "배터리 수출은 관세청 HS 8507.60(리튬이온), 2841.90(양극재), 7410.11(동박), 2826.90(LiPF6 대용).",
                     pair("중국_신에너지차판매", "auto", "", "중국 신에너지차 판매", *M3) + [
        card(st("중국_신에너지차비중", "전기차 침투율 (%)"), ml(
            [("중국_신에너지차비중", "중국 NEV / 전체"), ("유럽_BEV비중", "유럽 BEV 비중 (수동)")], "calc", "%",
            "중국은 PHEV 포함 신에너지차, 유럽은 순수 전기차 기준."), "calc"),
        card(st("현대차_전기차판매_전세계", "현대차 전기차 판매 (대, 월)"), ml(
            [("현대차_전기차판매_전세계", "전 세계 (국내공장 + 해외공장)"), ("현대차_미국EV소매", "미국 소매"),
             ("현대차_유럽EV소매", "유럽 소매")], "irxls", "대",
            "IR 엑셀 차종 이름으로 전기차만 합산 (IONIQ 5·6·9, Casper·Kona EV, GV60, GV70·G80 EV 등, 하이브리드·수소차 제외).",
            since_="2016-01-01"), "irxls"),
        card(st("유럽_BEV판매", "유럽 BEV 등록 (수동, 대)"), ml([("유럽_BEV판매", "EU+EFTA+UK BEV")], "manual", "대",
                                                         "ACEA 월 보도자료.", since_="2019-01-01"), "manual"),
        card(st("글로벌_EV판매", "글로벌·미국 EV 판매 (수동, 만대)"), ml(
            [("글로벌_EV판매", "글로벌 EV"), ("미국_EV판매", "미국 EV")], "manual", "만대", "Rho Motion·Cox 월 발표.",
            since_="2019-01-01"), "manual")]
        + pair("리튬이온전지수출", "customs", "백만달러", "리튬이온 전지 수출 (HS 8507.60)", *M3) + [
        card(st("양극재수출", "배터리 소재 수출액 (백만달러)"), ml(
            [("양극재수출", "양극재 (2841.90)"), ("동박수출", "동박 (7410.11)"), ("LiPF6수출", "LiPF6 대용 (2826.90)")],
            "customs", "백만달러", "월 수출액. 양극재는 LCO 등 다른 산화금속산염 포함."), "customs"),
        card(st("양극재수출_단가", "배터리 소재 수출 단가 (USD/kg)"), ml(
            [("양극재수출_단가", "양극재"), ("동박수출_단가", "동박"), ("LiPF6수출_단가", "LiPF6 대용"),
             ("리튬이온전지수출_단가", "리튬이온 전지")], "customs", "USD/kg",
            "양극재 단가는 리튬·니켈 가격을 2~3개월 늦게 반영 (판가 연동).", ylog=True), "customs"),
        card("배터리 체인 수출 3개월 합 전년비", ml(
            [("리튬이온전지수출(3M)YoY", "리튬이온"), ("양극재수출(3M)YoY", "양극재"), ("동박수출(3M)YoY", "동박")], "customs", "%",
            "셀 -> 소재 순서로 같이 움직이는지.", zero=True), "customs"),
        card("국내 전기차 내수 (수동, 대)", ml([("국내_전기차내수", "전기차 내수")], "manual", "대",
                                        "산업부 자동차산업 동향.", since_="2019-01-01"), "manual")]))
    # ---- 5. 차종
    S.append(section("s5", "5. 차종 (표 5행)", "IR Sales Data(국내공장 차급·차종별 내수·수출)가 먼저, 없는 달은 뉴스룸 보도자료. SUV = RV(제네시스 GV 포함). "
                     "전기차 수출은 관세청 HS 8703.80 (2022-01 부터).", [
        card(st("현대차_SUV비중", "현대차 SUV 내수 비중 (%)"), ml([("현대차_SUV비중", "SUV / 국내 판매")], "calc", "%",
                                                          "IR 엑셀 국내 RV 소계(GV 포함) / 국내공장 내수. 엑셀이 없는 달은 뉴스룸 (정의가 조금 달라 이어지는 곳에 턱이 생길 수 있음)."), "calc"),
        card(st("현대차_SUV내수", "SUV 내수 판매 (대, 월)"), ml(
            [("현대차_SUV내수", "현대차 SUV"), ("현대기아_SUV내수", "현대 + 기아"), ("기아_RV내수", "기아 RV")], "calc", "대",
            "현대차 = IR 엑셀(없는 달은 뉴스룸), 기아 = 뉴스룸."), "calc"),
        card("현대차 국내 차급별 판매 (대, 월)", ml(
            [("현대차_세단내수", "세단"), ("현대차_RV내수", "RV"), ("제네시스_내수", "제네시스")], "auto", "대",
            "세단·RV·제네시스 합계 (포터·스타리아·버스트럭 제외)."), "auto"),
        card(st("현대차_수출SUV비중", "현대차 국내공장 수출 SUV 비중 (%)"), ml(
            [("현대차_수출SUV비중", "수출 중 RV(SUV)"), ("현대차_SUV비중", "내수 중 SUV")], "irxls", "%",
            "IR Unit Sales by Model.", since_="2016-01-01"), "irxls"),
        card(st("현대차_전기차수출", "현대차 국내공장 전기차·하이브리드 (대, 월)"), ml(
            [("현대차_전기차수출", "전기차 수출"), ("현대차_하이브리드수출", "하이브리드 수출"), ("현대차_전기차내수", "전기차 내수"),
             ("현대차_하이브리드내수", "하이브리드 내수")], "irxls", "대", "IR 엑셀 차종 이름 기준.", since_="2016-01-01"), "irxls"),
        card(st("현대차_전기차수출비중", "현대차 수출 중 전기차·친환경차 비중 (%)"), ml(
            [("현대차_전기차수출비중", "전기차"), ("현대차_친환경수출비중", "전기차 + 하이브리드 + PHEV")], "irxls", "%",
            "국내공장 수출 대수 기준.", since_="2016-01-01"), "irxls"),
        card("현대차 국내 내수 차종별 Top 12 (IR 엑셀, 최근 12개월 합)", lambda: c_top_models(D, "irxls|kr|D|", 12), "raw"),
        card("현대차 국내공장 수출 차종별 Top 12 (IR 엑셀, 최근 12개월 합)", lambda: c_top_models(D, "irxls|kr|E|", 12), "raw"),
        card("현대차 국내 차종별 Top 12 (뉴스룸, 최근 12개월 합)", lambda: c_top_models(D, "news|hmc|MODEL|", 12), "raw"),
        card("기아 국내 차종별 Top 12 (최근 12개월 합)", lambda: c_top_models(D, "news|kia|MODEL|", 12), "raw")]
        + pair("전기차수출", "customs", "백만달러", "전기차 수출 (HS 8703.80)", *M3, since_="2022-01-01") + [
        card(st("전기차수출비중", "친환경차 수출 (백만달러)"), ml(
            [("전기차수출", "전기차"), ("하이브리드차수출", "하이브리드"), ("PHEV수출", "PHEV")], "customs", "백만달러",
            "HS 2022 기준 (2022-01 부터).", since_="2022-01-01"), "customs"),
        card(st("전기차수출비중", "승용차 수출 중 전기차 비중 (%)"), ml([("전기차수출비중", "전기차 / 승용차")], "calc", "%",
                                                               "금액 기준.", since_="2022-01-01"), "calc")]))
    # ---- 6. 선행성
    S.append(section("s6", "6. 지표 -> 주가 (Lead-Lag)", "지표 전년비를 최적 시차만큼 앞당겨 주가 전년비와 겹침 (2012년 이후).", [
        card("미국 중고차 가격 -> 현대차 주가", lambda: c_leadlag(D, "미국_중고차CPIYoY", "미국 중고차 CPI YoY",
                                                         "현대차_주가YoY", "현대차 주가 YoY", "fred", since),
             "fred", extra_key="미국 중고차 -> 현대차"),
        card("승용차 수출 -> 현대차 주가", lambda: c_leadlag(D, "승용차수출(3M)YoY", "승용차 수출 3M YoY",
                                                      "현대차_주가YoY", "현대차 주가 YoY", "customs", since),
             "customs", extra_key="승용차 수출 -> 현대차"),
        card("타이어 수출 -> 한국타이어 주가", lambda: c_leadlag(D, "타이어수출(3M)YoY", "타이어 수출 3M YoY",
                                                        "한국타이어_주가YoY", "한국타이어 주가 YoY", "customs", since),
             "customs", extra_key="타이어 수출 -> 한국타이어"),
        card("양극재 수출 -> 에코프로비엠 주가", lambda: c_leadlag(D, "양극재수출(3M)YoY", "양극재 수출 3M YoY",
                                                         "에코프로비엠_주가YoY", "에코프로비엠 주가 YoY", "customs", since),
             "customs", extra_key="양극재 수출 -> 에코프로비엠"),
        card("중국 신에너지차 -> 삼성SDI 주가", lambda: c_leadlag(D, "중국_신에너지차판매YoY", "중국 NEV 판매 YoY",
                                                         "삼성SDI_주가YoY", "삼성SDI 주가 YoY", "auto", since),
             "auto", extra_key="중국 NEV -> 삼성SDI"),
        card("PET 타이어코드 단가 -> 효성첨단소재 주가", lambda: c_leadlag(D, "PET타이어코드_단가YoY", "PET 타이어코드 단가 YoY",
                                                                "효성첨단소재_주가YoY", "효성첨단소재 주가 YoY", "customs", since),
             "customs", extra_key="PET 타이어코드 단가 -> 효성첨단소재")]))
    # ---- 7. 주가
    S.append(section("s7", "7. 자동차·배터리 주가", "FinanceDataReader 월말 종가.", [
        card("완성차·부품", lambda: c_stocks(D, [("현대차_주가", "현대차"), ("기아_주가", "기아"), ("현대모비스_주가", "현대모비스"),
                                              ("현대위아_주가", "현대위아"), ("HL만도_주가", "HL만도")]), "price"),
        card("타이어·타이어코드", lambda: c_stocks(D, [("한국타이어_주가", "한국타이어"), ("금호타이어_주가", "금호타이어"),
                                                ("넥센타이어_주가", "넥센타이어"), ("효성첨단소재_주가", "효성첨단소재"),
                                                ("고려제강_주가", "고려제강")]), "price"),
        card("배터리 셀", lambda: c_stocks(D, [("LG에너지솔루션_주가", "LG에너지솔루션"), ("삼성SDI_주가", "삼성SDI")]), "price"),
        card("배터리 소재", lambda: c_stocks(D, [("에코프로비엠_주가", "에코프로비엠"), ("포스코퓨처엠_주가", "포스코퓨처엠"),
                                            ("엘앤에프_주가", "엘앤에프"), ("SKC_주가", "SKC"),
                                            ("롯데에너지머티리얼즈_주가", "롯데에너지머티리얼즈"), ("천보_주가", "천보"),
                                            ("엔켐_주가", "엔켐")]), "price")]))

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
           f'★ = 지표상회 7.자동차_전기차 표에 이름이 나온 지표. 카드마다 최신 월이 다르니 날짜를 함께 볼 것.</p>'
           f'<div class="score"><span class="pill g">강세 {n_good}</span><span class="pill b">약세 {n_bad}</span>'
           f'<span class="pill n">데이터 없음 {n_na}</span></div><div class="sig">{"".join(cards)}</div>'
           f'<h2 style="margin-top:16px;font-size:16px">자동 해석</h2><ul class="dx">{dx_html}</ul><div class="grid" style="margin-top:14px">'
           + card("지표 히트맵: 최근 36개월 백분위", lambda: c_heatmap(D, HEATMAP_ROWS), "auto", wide=True) + "</div></section>")

    man_html = _manual_table(result.get("manual"), esc)
    snap, logh = _tables(D, log, detail, esc)
    nav = ("<nav>" + "".join(f'<a href="#{a}">{b}</a>' for a, b in [
        ("s0", "종합"), ("s1", "출하·생산"), ("s2", "판매·수출"), ("s3", "타이어"), ("s4", "전기차·배터리"), ("s5", "차종"),
        ("s6", "선행성"), ("s7", "주가"), ("s8", "수동 입력"), ("s9", "스냅샷"), ("s10", "로그")]) + "</nav>")
    latest = max((s.dropna().index.max() for s in D.s.values() if len(s.dropna())), default=None)
    head = (f'<header><h1>{esc(title)}</h1><div class="sub">생성 {_dt.datetime.now():%Y-%m-%d %H:%M} | '
            f'데이터 최신 {latest:%Y-%m} | 지표 {len(D.s)}개 | 차트 {len(specs)}개 | 기준: 지표상회 업종지표 7.자동차_전기차</div></header>'
            if latest is not None else f'<header><h1>{esc(title)}</h1><div class="sub">데이터 없음</div></header>')
    doc = ("<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
           f"<title>{esc(title)}</title><script src='{PLOTLY_CDN}'></script><style>{CSS}</style></head><body>"
           + head + nav + "<main>" + top + "".join(S) + man_html + snap + logh +
           "</main><footer>auto_dashboard_v2 | 데이터: auto_indicator_builder_v2 + auto_sales_collector_v2 (investar)</footer>"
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
    return ('<section id="s8"><h2>8. 수동 입력 현황</h2><p class="desc">auto_manual_input_v1.csv. 빨간 0 = 아직 입력 안 함. '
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
