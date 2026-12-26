# -*- coding: utf-8 -*-
"""
petchem_dashboard_v1.py -- 정유·화학 업황 대시보드 (v1, 2026-12-26)

입력: petchem_indicator_builder_v1 의 결과 dict (long, meta, log, log_detail, raw, manual, calib) 또는 저장된 CSV
출력: HTML 1개 (Plotly CDN). 다른 업종 대시보드와 같은 틀 (빈 달 선 끊기, 한 차트에 y축 하나, 크기 차이 크면 로그 축)

  0. 종합        : 신호 카드, 자동 해석, 지표 히트맵 (최근 36개월 백분위)
  1. 정유        : Dubai·WTI, ★정제마진(+싱가포르 크랙), 제품별 크랙, PX·벤젠-나프타, 석유제품 수출, 윤활기유
  2. 기초유분     : ★나프타·에틸렌, 프로필렌·부타디엔·벤젠·SM, ★에틸렌-나프타, 프로판·부탄, 프로필렌-프로판
  3. 합성수지     : HDPE·PP·LDPE·ABS·PVC, ★HDPE·PP·PVC-나프타, ABS-SM, PP-프로판
  4. 화섬        : PX·TPA·MEG·폴리에스터, ★TPA-PX·MEG-나프타·폴리에스터-(PTA,EG), 미국 면화
  5. 합성고무     : SBR·라텍스·천연고무, ★SBR-(BD,SM), 라텍스-부타디엔, NB라텍스 말레이시아 수출
  6. 기타화학     : 폴리우레탄(MDI·TDI·PPG·PG), 에폭시(BPA·ECH·PC), 카프로락탐·초산에틸·산화방지제·가소제, 가성소다·AN·아크릴산
  7. 비료·환경    : 암모니아·염화칼륨·가성칼륨·탄산칼륨·복합비료, 비료 PPI, 농업기계, KAU·KOC, POM-메탄올
  8. 대용 가격 점검 : 애널리스트 값 vs 대용 가격, 보정 표(R2·오차·등급), 관세청 HS·스프레드 식 점검
  9. 중국 내수(참고), 10. 선행성, 11. 주가, 지표상회 표, 수동 입력, 스냅샷, 로그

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
AUTO_LOG_RATIO = 15.0


SOURCE_FIX = {
    "petchem": "petchem_price_collector_v1 실행 (--import 로 지표상회·Weekly 엑셀, --only opinet 으로 오피넷).",
    "customs": "관세청 키(KEYS['CUSTOMS'] 또는 ODPD) 확인. 수출입 V7 HS 목록에 해당 코드를 추가하면 DB 에서 바로 읽음.",
    "fred": "FRED_data_by_FDR 에 시리즈 추가 또는 인터넷 연결 확인 (키 없이 fredgraph.csv 로도 받음).",
    "ecos": "KEYS['ECOS_API_KEY'] 확인. 항목을 못 찾으면 cfg['ECOS_CODES'] = {'이름': ('통계표', '항목')}.",
    "raw": "오피넷 일별이 비어 있음 -> petchem_price_collector_v1 --only opinet 실행 후 엔진 다시 실행.",
    "manual": "petchem_manual_input_v1.csv 에 리포트 값을 옮겨 적기 (series = 지표상회 열 이름, KAU·KOC 는 KRX).",
    "price": "pip install finance-datareader",
    "calc": "구성 지표가 먼저 있어야 계산됨.",
    "overlap": "두 지표가 함께 있는 달이 24개월 이상이어야 함.",
    "gt": "petchem_price_collector_v1 --only gt 를 매일 실행하면 쌓임 (과거 없음).",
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


def c_proxy(D: Data, name: str, since: str = "2010-01-01") -> dict:
    """애널리스트 값(실선) vs 대용 가격(맞춘 값, 점선)."""
    a, p = D.opt(name), D.opt(name + "_대용")
    if a is None or p is None:
        raise Missing("petchem", f"{name}, {name}_대용")
    src = str(D.m(name, "source"))
    data = [line(_since(a, since), f"{name} (최종: 애널리스트 + 대용)", SERIES[0], width=2.2),
            line(_since(p, since), "대용 가격 (맞춘 값)", SERIES[1], dash="dot")]
    return {"data": data, "layout": layout(300, str(D.m(name, "unit"))), "note": src[:260]}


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


# =============================================================================
# 정유·화학 전용: 신호·해석
# =============================================================================
SIGNALS = [  # (라벨, 지표, 단위, 종류, ★)  pos = 전년비 + 면 우호, neg = 오르면 불리, lvl = 백분위 60 이상 우호 / 40 이하 부진
    ("정제마진", "정제마진", "USD/bbl", "lvl", 1),
    ("두바이 YoY (재고평가)", "DubaiYoY", "%", "pos", 1),
    ("에틸렌-나프타", "에틸렌-나프타_스프레드", "USD/톤", "lvl", 1),
    ("HDPE-나프타", "HDPE-나프타", "USD/톤", "lvl", 1),
    ("PP-나프타", "PP-나프타", "USD/톤", "lvl", 1),
    ("PVC-나프타", "PVC-나프타", "USD/톤", "lvl", 1),
    ("ABS-SM", "ABS-SM", "USD/톤", "lvl", 1),
    ("PX-나프타", "PX-나프타", "USD/톤", "lvl", 1),
    ("벤젠-나프타", "벤젠-나프타", "USD/톤", "lvl", 1),
    ("TPA-PX", "TPA-PX", "USD/톤", "lvl", 1),
    ("MEG-나프타", "MEG-나프타", "USD/톤", "lvl", 1),
    ("SBR-(BD,SM)", "SBR-(BD,SM)", "USD/톤", "lvl", 1),
    ("MDI-벤젠", "MDI-벤젠", "USD/톤", "lvl", 1),
    ("에폭시-(BPA,ECH)", "에폭시-(BPA,ECH)", "USD/톤", "lvl", 1),
    ("PP-프로판", "PP-프로판", "USD/톤", "lvl", 1),
    ("화학제품 수출 3M YoY", "화학제품_수출금액(3M)YoY", "%", "pos", 1),
    ("석유제품 수출 3M YoY", "석유제품_수출금액(3M)YoY", "%", "pos", 1),
    ("나프타 YoY (원가, 오르면 부담)", "나프타YoY", "%", "neg", 1),
]
HEATMAP_ROWS = [
    ("정제마진", "★ 정제마진", 1), ("싱가포르_단순크랙", "싱가포르 크랙", 1), ("Dubai", "두바이", 1), ("나프타", "★ 나프타", -1),
    ("에틸렌-나프타_스프레드", "★ 에틸렌-나프타", 1), ("HDPE-나프타", "★ HDPE-나프타", 1), ("PP-나프타", "★ PP-나프타", 1),
    ("PVC-나프타", "★ PVC-나프타", 1), ("ABS-SM", "★ ABS-SM", 1), ("PX-나프타", "★ PX-나프타", 1), ("벤젠-나프타", "★ 벤젠-나프타", 1),
    ("TPA-PX", "★ TPA-PX", 1), ("MEG-나프타", "★ MEG-나프타", 1), ("SBR-(BD,SM)", "★ SBR-(BD,SM)", 1), ("MDI-벤젠", "★ MDI-벤젠", 1),
    ("PPG-PO", "★ PPG-PO", 1), ("에폭시-(BPA,ECH)", "★ 에폭시-(BPA,ECH)", 1), ("PP-프로판", "★ PP-프로판", 1),
    ("화학제품_수출금액(3M)YoY", "화학제품 수출 3M YoY", 1), ("미국면화", "미국 면화", 1), ("암모니아_수입가", "암모니아", 1),
]
GUIDE = ("지표상회 정유·화학: 정유는 정제마진·윤활기유와 PX·벤젠-나프타, 합성수지는 HDPE·PP·ABS·PVC-나프타, 화섬은 TPA-PX·"
         "폴리에스터 스프레드와 면화, 합성고무는 SBR-(BD,SM)·NB라텍스, 기타화학은 MDI-벤젠·PPG-PO·에폭시-(BPA,ECH). "
         "제품 가격은 애널리스트 값(지표상회 엑셀 ~2022-03, Weekly, 수동 입력)이 있으면 그 값, 없는 달은 관세청 수출입 단가·오피넷·FRED 를 "
         "애널리스트 값에 맞춘 대용 가격 (8번 구역에서 R2·오차 확인). 스프레드 식과 시차는 지표상회 값으로 거꾸로 찾음.")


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
                parts.append(f"{lab} {v[0]} ({v[1]:%Y-%m}, 백분위 {v[2]:.0f})" if "YoY" not in nm else f"{lab} {v[0]} ({v[1]:%Y-%m})")
        return (", ".join(parts) + tail) if parts else ""

    groups = [
        ("정유", [("정제마진", "정제마진", "{:.1f}달러"), ("DubaiYoY", "두바이 YoY", "{:+.1f}%"), ("PX-나프타", "PX-나프타", "{:,.0f}"),
                 ("벤젠-나프타", "벤젠-나프타", "{:,.0f}"), ("석유제품_수출금액(3M)YoY", "석유제품 수출 3M YoY", "{:+.1f}%")],
         ". 유가 상승은 재고평가이익, 정제마진과 PX·벤젠 스프레드는 정유사 화학 부문 이익."),
        ("합성수지(NCC)", [("에틸렌-나프타_스프레드", "에틸렌-나프타", "{:,.0f}"), ("HDPE-나프타", "HDPE-나프타", "{:,.0f}"),
                        ("PP-나프타", "PP-나프타", "{:,.0f}"), ("PVC-나프타", "PVC-나프타", "{:,.0f}"), ("ABS-SM", "ABS-SM", "{:,.0f}"),
                        ("나프타YoY", "나프타 YoY", "{:+.1f}%")],
         ". 백분위가 낮으면 스프레드 축소 국면 (중국·한국 증설 공급 과잉 여부를 함께 봄)."),
        ("화섬", [("TPA-PX", "TPA-PX", "{:,.0f}"), ("MEG-나프타", "MEG-나프타", "{:,.0f}"), ("폴리에스터-(PTA,EG)", "폴리에스터-(PTA,EG)", "{:,.0f}"),
                 ("미국면화YoY", "면화 YoY", "{:+.1f}%")], ". 면화 가격은 폴리에스터 수요와 같이 움직이는 편."),
        ("합성고무", [("SBR-(BD,SM)", "SBR-(BD,SM)", "{:,.0f}"), ("라텍스-부타디엔", "라텍스-부타디엔", "{:,.0f}"),
                   ("NB라텍스_수출금액(3M)YoY", "NB라텍스 말레이시아 수출 3M YoY", "{:+.1f}%")], ". 타이어·자동차 출하, 장갑 수요."),
        ("기타화학", [("MDI-벤젠", "MDI-벤젠", "{:,.0f}"), ("PPG-PO", "PPG-PO", "{:,.0f}"), ("에폭시-(BPA,ECH)", "에폭시-(BPA,ECH)", "{:,.0f}"),
                   ("카프로락탐-벤젠", "카프로락탐-벤젠", "{:,.0f}")], ". 폴리우레탄(MDI·PPG)과 에폭시 시장."),
        ("비료·환경", [("암모니아_수입가YoY", "암모니아 YoY", "{:+.1f}%"), ("복합비료_수출가YoY", "복합비료 수출가 YoY", "{:+.1f}%"),
                    ("가성칼륨-염화칼륨_스프레드", "가성칼륨-염화칼륨", "{:,.0f}"), ("POM-메탄올_스프레드", "POM-메탄올", "{:,.0f}"),
                    ("KAU", "KAU", "{:,.0f}원")], ". 암모니아 강세 -> 비료 가격 -> 곡물·면화."),
    ]
    for g, items, tail in groups:
        t = join(items, tail)
        if t:
            out.append((g, t))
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




def build_dashboard(result: Dict[str, pd.DataFrame], out_path, title: str = "정유·화학 업황 대시보드",
                    since: str = "2015-01-01") -> Path:
    D = Data(result["long"], result["meta"], result.get("raw"))
    log = result.get("log", pd.DataFrame())
    detail = result.get("log_detail", pd.DataFrame())
    calib = result.get("calib", pd.DataFrame())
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

    def sp_card(nm, lab, note=""):
        return card(st(nm, f"{lab} (USD/톤)"), ml([(nm, lab)], "calc", "USD/톤", note, zero=True), "calc")

    M3 = ("(3M)YoY", "3개월 합 전년비")
    S = []
    # ---- 1. 정유
    S.append(section("s1", "1. 정유", "두바이·WTI 월말, 정제마진 = 애널리스트 값 + 빈 달은 오피넷 싱가포르 크랙을 맞춘 대용. "
                     "PX·벤젠-나프타는 정유사 화학 부문, 윤활기유-유가는 지표상회 식(단가 - 두바이 $/bbl)과 톤 환산 둘 다.", [
        card("두바이·WTI (USD/bbl)", ml([("Dubai", "두바이"), ("WTI", "WTI")], "petchem", "USD/bbl", "월말 값."), "petchem"),
        card(st("정제마진", "정제마진 (USD/bbl)"), ml([("정제마진", "정제마진 (최종)"), ("싱가포르_단순크랙", "싱가포르 단순 크랙 (원값)")],
                                                "petchem", "USD/bbl", "대용 원값은 맞추기 전 값.", zero=True), "petchem"),
        card("싱가포르 제품별 크랙 (USD/bbl, 제품 - 두바이)", ml([("휘발유_크랙", "휘발유 92"), ("경유_크랙", "경유 0.05%"), ("등유_크랙", "등유"),
                                                       ("중유_크랙", "고유황중유"), ("나프타_크랙", "나프타")], "petchem", "USD/bbl", "오피넷 월평균.",
                                                      zero=True), "petchem"),
        sp_card("PX-나프타", "PX - 나프타(1M 전)"), sp_card("벤젠-나프타", "벤젠 - 나프타(1M 전)")]
        + pair("석유제품_수출금액", "customs", "백만달러", "석유제품 수출", *M3) + [
        card(st("윤활기유-유가", "윤활기유 - 유가"), ml([("윤활기유-유가", "지표상회 식 (단가 - 두바이 $/bbl)"),
                                                   ("윤활기유-유가(톤환산)", "단가 - 두바이 x 7.33")], "calc", "USD/톤", "윤활기유는 cfg LUBE_HS 지정 필요."),
             "calc")]))
    # ---- 2. 기초유분
    S.append(section("s2", "2. 기초유분", "나프타(C&F Japan)·에틸렌·프로필렌·부타디엔·벤젠·SM (USD/톤, 월말). 프로판·부탄 = CP 대용(관세청 수입단가).", [
        card(st("나프타", "나프타·에틸렌·프로필렌 (USD/톤)"), ml([("나프타", "나프타"), ("에틸렌", "에틸렌"), ("프로필렌", "프로필렌")],
                                                         "petchem", "USD/톤", ""), "petchem"),
        card("부타디엔·벤젠·SM·톨루엔 (USD/톤)", ml([("부타디엔", "부타디엔"), ("벤젠", "벤젠"), ("SM", "SM"), ("톨루엔", "톨루엔(관세청)")],
                                              "petchem", "USD/톤", ""), "petchem"),
        sp_card("에틸렌-나프타_스프레드", "에틸렌 - 나프타(1M 전)"), sp_card("부타디엔-나프타", "부타디엔 - 나프타(2M 전)"),
        sp_card("SM-나프타", "SM - 나프타(1M 전)"),
        card(st("프로판_가격", "프로판·부탄 (USD/톤)"), ml([("프로판_가격", "프로판"), ("부탄_가격", "부탄")], "petchem", "USD/톤",
                                                    "CP 대용. 미국 Mont Belvieu 는 USD/gal 이라 아래 따로."), "petchem"),
        sp_card("프로필렌-프로판", "프로필렌 - 프로판(1M 전)", "PDH 마진 대용.")]))
    # ---- 3. 합성수지
    S.append(section("s3", "3. 합성수지 (NCC)", "HDPE·PP·LDPE(C&F FEA)·ABS·PVC 와 나프타 스프레드 (지표상회 시차: HDPE·PP·PVC·LDPE 2개월, ABS-SM 1개월).", [
        card("HDPE·PP·LDPE (USD/톤)", ml([("HDPE", "HDPE"), ("PP", "PP"), ("LDPE", "LDPE")], "petchem", "USD/톤", ""), "petchem"),
        card("ABS·PVC (USD/톤)", ml([("ABS", "ABS"), ("PVC", "PVC")], "petchem", "USD/톤", ""), "petchem"),
        sp_card("HDPE-나프타", "HDPE - 나프타(2M 전)"), sp_card("PP-나프타", "PP - 나프타(2M 전)"),
        sp_card("LDPE-나프타", "LDPE - 나프타(2M 전)"), sp_card("PVC-나프타", "PVC - 나프타(2M 전)"),
        sp_card("ABS-SM", "ABS - SM(1M 전)"), sp_card("PP-프로판", "PP - 1.2 x 프로판(1M 전)", "PDH-PP 마진 대용.")]))
    # ---- 4. 화섬
    S.append(section("s4", "4. 화섬", "PX·PTA·MEG(애널리스트+대용), 폴리에스터 단섬유·EG(관세청). TPA-PX = PTA - 0.7 x PX, "
                     "폴리에스터 = 단섬유 - (0.85 PTA + 0.3 EG), 1개월 전 원료.", [
        card("PX·TPA·MEG (USD/톤)", ml([("PX", "PX"), ("TPA", "PTA"), ("MEG", "MEG")], "petchem", "USD/톤", ""), "petchem"),
        sp_card("TPA-PX", "TPA - 0.7 x PX"), sp_card("MEG-나프타", "MEG - 나프타(2M 전)"),
        sp_card("폴리에스터-(PTA,EG)", "폴리에스터 - (PTA, EG)")]
        + pair("미국면화", "petchem", "센트/파운드", "미국 면화")))
    # ---- 5. 합성고무
    S.append(section("s5", "5. 합성고무", "SBR = 관세청 수출단가, SBR-(BD,SM) = SBR - (0.7 BD + 0.2 SM), 라텍스 = NB 라텍스 수출단가.", [
        card("SBR·라텍스 (USD/톤)", ml([("SBR", "SBR"), ("라텍스", "NB 라텍스"), ("부타디엔", "부타디엔")], "customs", "USD/톤", ""), "customs"),
        sp_card("SBR-(BD,SM)", "SBR - (0.7 BD + 0.2 SM)"), sp_card("라텍스-부타디엔", "라텍스 - 0.4 x 부타디엔", "계수 0.4 는 근사 (지표상회와 3% 차이).")]
        + pair("NB라텍스_수출금액", "customs", "천달러", "NB라텍스 말레이시아 수출", *M3)
        + pair("천연고무", "petchem", "USD/kg", "천연고무")))
    # ---- 6. 기타화학
    S.append(section("s6", "6. 기타 화학", "폴리우레탄(MDI·TDI·PPG·PG·PO), 에폭시(에폭시수지·BPA·ECH·PC) 등은 지표상회도 관세청 수출단가를 씀.", [
        card("폴리우레탄 원료 (USD/톤)", ml([("MDI", "MDI"), ("TDI", "TDI"), ("PPG(폴리프로필렌_글리콜)", "PPG"), ("PO(프로필렌_옥사이드)", "PO")],
                                       "customs", "USD/톤", ""), "customs"),
        sp_card("MDI-벤젠", "MDI - 벤젠"), sp_card("TDI-톨루엔", "TDI - 톨루엔"), sp_card("PPG-PO", "PPG - 0.75 x PO"),
        sp_card("PG-PO", "PG - 0.5 x PO"),
        card("에폭시 사슬 (USD/톤)", ml([("에폭시수지", "에폭시수지"), ("BPA", "BPA"), ("ECH", "ECH"), ("PC", "PC")], "customs", "USD/톤", ""),
             "customs"),
        sp_card("에폭시-(BPA,ECH)", "에폭시 - (0.4 BPA + 0.5 ECH)"), sp_card("BPA-벤젠", "BPA - 벤젠"), sp_card("PC-BPA", "PC - BPA"),
        sp_card("카프로락탐-벤젠", "카프로락탐 - 벤젠"), sp_card("초산에틸-초산", "초산에틸 - 초산(2M 전)"),
        sp_card("산화방지제-페놀", "산화방지제 - 페놀"), sp_card("가소제-(2-EH)", "DOP - 2-EH"),
        card("가성소다·AN·아크릴산 (USD/톤)", ml([("가성소다", "가성소다"), ("AN", "AN"), ("아크릴산(Acrylic_Acid)", "아크릴산")], "petchem",
                                          "USD/톤", ""), "petchem")]))
    # ---- 7. 비료·환경
    S.append(section("s7", "7. 비료·환경·POM", "비료 원료(암모니아·염화칼륨 수입), 제품(가성칼륨·탄산칼륨·복합비료 수출), 비료 PPI, 농업기계 수출, "
                     "탄소배출권(수동), POM-메탄올.", [
        card("암모니아·염화칼륨 수입가 (USD/톤)", ml([("암모니아_수입가", "암모니아"), ("염화칼륨_수입가", "염화칼륨")], "customs", "USD/톤", ""),
             "customs"),
        card("칼륨·복합비료 수출가 (USD/톤)", ml([("가성칼륨_수출가", "가성칼륨"), ("탄산칼륨_수출가", "탄산칼륨"), ("복합비료_수출가", "복합비료")],
                                           "customs", "USD/톤", ""), "customs"),
        sp_card("가성칼륨-염화칼륨_스프레드", "가성칼륨 - 염화칼륨(1M 전)"),
        card("비료 생산자물가 (2020 = 100)", ml([("복합비료_생산자물가지수", "복합비료"), ("유기질비료_생산자물가지수", "유기질비료")], "ecos",
                                          "지수", ""), "ecos")]
        + pair("농업기계_수출금액", "customs", "천달러", "농업기계 수출", *M3) + [
        card(st("KAU", "탄소배출권 KAU·KOC (원/톤, 수동)"), ml([("KAU", "KAU"), ("KOC", "KOC")], "manual", "원/톤", "KRX 배출권 시장 월말 값."),
             "manual"),
        card("POM 수출단가 vs 메탄올 (USD/톤)", lambda: {"data": [line(_since(D.get("POM_수출단가", "customs") * 1000, since), "POM (x1000)",
                                                                       SERIES[0]),
                                                                  line(_since(D.get("메탄올_수입단가", "customs"), since), "메탄올 수입", SERIES[1])],
                                                         "layout": layout(300, "USD/톤")}, "customs"),
        sp_card("POM-메탄올_스프레드", "POM - 메탄올(1M 전)")]))
    # ---- 8. 대용 가격 점검
    prox = [n for n in ("나프타", "에틸렌", "프로필렌", "HDPE", "PP", "PVC", "ABS", "PX", "TPA", "MEG", "정제마진", "Dubai",
                        "SM", "벤젠", "부타디엔", "프로판_가격")]
    S.append(section("s8", "8. 대용 가격 점검", "실선 = 최종 값(애널리스트 값이 있는 달은 그 값), 점선 = 대용 가격을 애널리스트 값에 맞춘 것 (전체 기간). "
                     "두 선이 겹치는 기간이 맞춤 구간, 그 뒤 실선이 대용으로 이어진 부분.", [
        card(f"{n} : 애널리스트 vs 대용", (lambda n=n: c_proxy(D, n)), "petchem") for n in prox]))
    # ---- 9. 중국 내수
    china = [n for n in D.s if n.startswith("중국_")]
    S.append(section("s9", "9. 중국 내수 가격 (참고, GuideTrends)", "CNY/톤 을 위안달러로 나누고 증치세 13% 를 뺀 값. 수집기를 매일 돌리면 쌓임 (과거 없음).", [
        card("중국 내수 (USD/톤, 증치세 제외)", ml([(n, n.replace("중국_", "")) for n in sorted(china)[:8]] or [("중국_PP", "PP")], "gt", "USD/톤", ""),
             "gt", wide=True)]))
    # ---- 10. 선행성
    S.append(section("s10", "10. 지표 -> 주가 (Lead-Lag)", "지표 전년차(스프레드)·전년비를 최적 시차만큼 앞당겨 주가 전년비와 겹침 (2012년 이후).", [
        card("정제마진 -> S-Oil", lambda: c_leadlag(D, "정제마진", "정제마진", "S-Oil_주가YoY", "S-Oil 주가 YoY", "petchem", since), "petchem",
             extra_key="정제마진 -> S-Oil"),
        card("에틸렌-나프타 -> 롯데케미칼", lambda: c_leadlag(D, "에틸렌-나프타_스프레드_전년차", "에틸렌-나프타 전년차", "롯데케미칼_주가YoY",
                                                         "롯데케미칼 주가 YoY", "calc", since), "calc", extra_key="에틸렌-나프타 -> 롯데케미칼"),
        card("PP-나프타 -> 대한유화", lambda: c_leadlag(D, "PP-나프타_전년차", "PP-나프타 전년차", "대한유화_주가YoY", "대한유화 주가 YoY", "calc", since),
             "calc", extra_key="PP-나프타 -> 대한유화"),
        card("SBR 스프레드 -> 금호석유", lambda: c_leadlag(D, "SBR-(BD,SM)_전년차", "SBR 스프레드 전년차", "금호석유_주가YoY", "금호석유 주가 YoY",
                                                       "calc", since), "calc", extra_key="SBR 스프레드 -> 금호석유"),
        card("TPA-PX -> 태광산업", lambda: c_leadlag(D, "TPA-PX_전년차", "TPA-PX 전년차", "태광산업_주가YoY", "태광산업 주가 YoY", "calc", since),
             "calc", extra_key="TPA-PX -> 태광산업"),
        card("PP-프로판 -> 효성화학", lambda: c_leadlag(D, "PP-프로판_전년차", "PP-프로판 전년차", "효성화학_주가YoY", "효성화학 주가 YoY", "calc",
                                                      since), "calc", extra_key="PP-프로판 -> 효성화학")]))
    # ---- 11. 주가
    S.append(section("s11", "11. 정유·화학 주가", "FinanceDataReader 월말 종가.", [
        card("정유", lambda: c_stocks(D, [("S-Oil_주가", "S-Oil"), ("SK이노베이션_주가", "SK이노베이션"), ("GS_주가", "GS")]), "price"),
        card("NCC", lambda: c_stocks(D, [("LG화학_주가", "LG화학"), ("롯데케미칼_주가", "롯데케미칼"), ("한화솔루션_주가", "한화솔루션"),
                                         ("대한유화_주가", "대한유화")]), "price"),
        card("합성고무·화섬·PDH", lambda: c_stocks(D, [("금호석유_주가", "금호석유"), ("효성티앤씨_주가", "효성티앤씨"), ("태광산업_주가", "태광산업"),
                                                  ("효성화학_주가", "효성화학"), ("SK가스_주가", "SK가스")]), "price"),
        card("기타화학·비료", lambda: c_stocks(D, [("국도화학_주가", "국도화학"), ("KPX케미칼_주가", "KPX케미칼"), ("롯데정밀화학_주가", "롯데정밀화학"),
                                              ("남해화학_주가", "남해화학"), ("코오롱플라스틱_주가", "코오롱플라스틱")]), "price")]))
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
           f'★ = 지표상회 정유·화학 핵심 지표. 스프레드는 2010년 이후 백분위로 판정. 카드마다 최신 월이 다르니 날짜를 함께 볼 것.</p>'
           f'<div class="guide">{esc(GUIDE)}</div><div class="score"><span class="pill g">강세 {n_good}</span><span class="pill b">약세 {n_bad}</span>'
           f'<span class="pill n">데이터 없음 {n_na}</span></div><div class="sig">{"".join(cards)}</div>'
           f'<h2 style="margin-top:16px;font-size:16px">자동 해석</h2><ul class="dx">{dx_html}</ul><div class="grid" style="margin-top:14px">'
           + card("지표 히트맵: 최근 36개월 백분위", lambda: c_heatmap(D, HEATMAP_ROWS), "calc", wide=True) + "</div></section>")

    cal_html = _calib_table(calib, esc)
    man_html = _jipyo_table(D, esc) + _manual_table(result.get("manual"), esc)
    snap, logh = _tables(D, log, detail, esc)
    nav = ("<nav>" + "".join(f'<a href="#{a}">{b}</a>' for a, b in [
        ("s0", "종합"), ("s1", "정유"), ("s2", "기초유분"), ("s3", "합성수지"), ("s4", "화섬"), ("s5", "합성고무"), ("s6", "기타화학"),
        ("s7", "비료·환경"), ("s8", "대용 점검"), ("s8b", "보정 표"), ("s9", "중국"), ("s10", "선행성"), ("s11", "주가"),
        ("s12", "지표상회 표"), ("sm", "수동 입력"), ("ss", "스냅샷"), ("sl", "로그")]) + "</nav>")
    latest = max((s.dropna().index.max() for s in D.s.values() if len(s.dropna())), default=None)
    head = (f'<header><h1>{esc(title)}</h1><div class="sub">생성 {_dt.datetime.now():%Y-%m-%d %H:%M} | '
            f'데이터 최신 {latest:%Y-%m} | 지표 {len(D.s)}개 | 차트 {len(specs)}개 | 기준: 지표상회 업종지표 11.정유_화학</div></header>'
            if latest is not None else f'<header><h1>{esc(title)}</h1><div class="sub">데이터 없음</div></header>')
    doc = ("<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
           f"<title>{esc(title)}</title><script src='{PLOTLY_CDN}'></script><style>{CSS}</style></head><body>"
           + head + nav + "<main>" + top + "".join(S) + cal_html + man_html + snap + logh +
           "</main><footer>petchem_dashboard_v1 | 데이터: petchem_indicator_builder_v1 (관세청·오피넷·FRED·ECOS·애널리스트 파일, investar)</footer>"
           "<script>const SPECS = " + json.dumps(specs, ensure_ascii=False) + ";" + JS + "</script></body></html>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def _calib_table(calib: Optional[pd.DataFrame], esc) -> str:
    if calib is None or not len(calib):
        return ""
    cols = ["지표", "구분", "대용", "시차", "a", "b", "R2", "오차%", "겹침", "겹친 기간", "등급", "애널리스트 끝", "대용 끝"]
    cmap = {"A": "#006c10", "B": "#2e7d32", "C": "#b86e00", "D": "#a33", "-": "#666"}
    rows = ""
    for _, r in calib.iterrows():
        g = str(r.get("등급", "-"))
        rows += "<tr>" + "".join(
            (f'<td style="color:{cmap.get(g, "#666")};font-weight:700">{esc(g)}</td>' if c == "등급" else
             f'<td class="{"l" if c in ("지표", "구분", "대용", "겹친 기간") else ""}">'
             f'{esc("" if pd.isna(r.get(c, "")) else (f"{r.get(c):,.3f}" if isinstance(r.get(c), float) and c in ("b", "R2") else str(r.get(c, ""))))}</td>')
            for c in cols) + "</tr>"
    return ('<section id="s8b"><h2>8-2. 보정 표 (대용 가격 맞춤 · 관세청 HS · 스프레드 식 · 수출금액 점검)</h2>'
            '<p class="desc">대용 보정: 애널리스트 값 = a + b x 대용(시차). 등급 A = R2 0.85 이상이고 오차 7% 이하, B = R2 0.7 이상, C = 0.4 이상, D = 그 밖. '
            '관세청 HS 점검·스프레드 식 점검: b = 엔진 / 지표상회 중앙값 비율 (1 이면 같음). 수출금액은 지표상회가 산업부·지역 기준이라 수준이 다를 수 있음.</p>'
            '<div class="tbl" style="max-height:520px"><table><tr>' + "".join(f'<th class="l">{esc(c)}</th>' for c in cols) + "</tr>"
            + rows + "</table></div></section>")


JIPYO_COLS = [  # (지표상회 열, 단위, 소수)
    ("Dubai", "$/bbl", 1), ("정제마진", "$/bbl", 1), ("나프타", "$/t", 0), ("에틸렌", "$/t", 0), ("프로필렌", "$/t", 0),
    ("부타디엔", "$/t", 0), ("벤젠", "$/t", 0), ("SM", "$/t", 0), ("PX", "$/t", 0), ("TPA", "$/t", 0), ("MEG", "$/t", 0),
    ("HDPE", "$/t", 0), ("PP", "$/t", 0), ("ABS", "$/t", 0), ("PVC", "$/t", 0), ("에틸렌-나프타_스프레드", "1M", 0),
    ("PP-나프타", "2M", 0), ("HDPE-나프타", "2M", 0), ("PX-나프타", "1M", 0), ("TPA-PX", "1M", 0), ("SBR-(BD,SM)", "1M", 0),
    ("MDI-벤젠", "1M", 0), ("에폭시-(BPA,ECH)", "1M", 0), ("PP-프로판", "1M", 0), ("석유제품_수출금액", "백만$", 0), ("화학제품_수출금액", "백만$", 0)]


def _jipyo_table(D: Data, esc, months: int = 24) -> str:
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
    return ('<section id="s12"><h2>지표상회 정유·화학 표 (핵심 열, 최근 24개월)</h2><p class="desc">전체 열은 엔진 jipyo_table() (노트북 PART 4-3 이 CSV 로 저장). '
            '- = 아직 자료 없음.</p><div class="tbl"><table><tr><th class="l">월</th>' + head + '</tr>' + body + '</table></div></section>')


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
    return ('<section id="sm"><h2>수동 입력 현황</h2><p class="desc">petchem_manual_input_v1.csv. 빨간 0 = 아직 입력 안 함. '
            'series 이름을 양식 그대로 쓰고 날짜는 그 값의 기준월 말일. 애널리스트 가격은 지표상회 열 이름 그대로 (대용보다 우선).</p>'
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
    snap = ('<section id="ss"><h2>지표 스냅샷</h2><p class="desc">시리즈 키 = 공용 저장소(kr_industry_indicator_*)의 키. '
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
    logh = ('<section id="sl"><h2>수집 로그</h2><div class="grid"><div class="card wide"><h3>수집원별</h3><table><tr><th class="l">수집원</th>'
            '<th class="l">상태</th><th>지표 수</th><th class="l">메시지</th></tr>' + lrows + '</table></div>'
            '<div class="card wide"><h3>상세</h3><div class="tbl" style="max-height:360px"><table>'
            '<tr><th class="l">수집원</th><th class="l">항목</th><th class="l">상태</th><th class="l">내용</th></tr>' + drows
            + '</table></div></div></div></section>')
    return snap, logh


def build_dashboard_from_csv(series_csv, meta_csv, log_csv=None, raw_csv=None, manual_csv=None, out_path=None,
                             calib_csv=None, **kw) -> Path:
    """저장된 CSV 로 대시보드만 다시 만들기 (수집 재실행 없이)."""
    long_df, meta = pd.read_csv(series_csv, encoding="utf-8-sig"), pd.read_csv(meta_csv, encoding="utf-8-sig")
    log, detail = pd.DataFrame(), pd.DataFrame()
    if log_csv and Path(log_csv).exists():
        lg = pd.read_csv(log_csv, encoding="utf-8-sig")
        log = lg[lg["level"] == "source"].reset_index(drop=True)
        detail = lg[lg["level"] == "detail"].reset_index(drop=True)
    raw = pd.read_csv(raw_csv, encoding="utf-8-sig") if raw_csv and Path(raw_csv).exists() else None
    man = pd.read_csv(manual_csv, encoding="utf-8-sig") if manual_csv and Path(manual_csv).exists() else None
    cal = pd.read_csv(calib_csv, encoding="utf-8-sig") if calib_csv and Path(calib_csv).exists() else None
    out_path = out_path or Path(series_csv).with_name(Path(series_csv).stem.replace("series", "dashboard") + ".html")
    return build_dashboard({"long": long_df, "meta": meta, "log": log, "log_detail": detail, "raw": raw, "manual": man, "calib": cal},
                           out_path, **kw)

