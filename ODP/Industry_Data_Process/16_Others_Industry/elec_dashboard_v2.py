# -*- coding: utf-8 -*-
"""
elec_dashboard_v2.py -- 기타산업 (통신장비·반도체 장비/부품/소재·전자부품 + 바이오·제약) 대시보드 (v2, 2026-12-27)

입력: elec_indicator_builder_v2 의 결과 dict (long, meta, log, log_detail, manual, calib) 또는 저장된 CSV
섹션
  0. 종합 (신호등·히트맵·해석)
  1. 통신장비   : ★중계기·교환기, ★SAW 필터 (지표상회), 기지국(+미국·일본), 교환·전송, 부품, 광케이블, 합계
  2. 반도체 장비·부품 : 장비 수출·수입, 장비 부품(+중국), 검사장비
  3. 반도체 소재 : 웨이퍼, 포토레지스트, 불화수소
  4. 전자부품   : MLCC 금액·단가, PCB(+미국·대만), 카메라 모듈(+베트남), 탄탈·인덕터·커넥터, 수동부품 합
  5. 참고       : 메모리·시스템 반도체, 휴대폰, 환율
  6. (v2) 바이오·제약 수출 : 바이오(3002)·항체(바이오시밀러·CDMO)(+미국·독일)·백신·혈액제제·톡신·완제(3004)·원료·진단시약, 수입
  7. (v2) 제약 내수 : 의약품 판매액, CPI, 생산·출하·내수출하지수
  6~7. 지표 -> 주가 선행성, 주가 / 점검 표, 지표상회 표, 수동 입력, 스냅샷, 로그
Python 3.9. 코드에 이모지 없음 (★ 는 표시용 글자).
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
    "twrev": "지표상회 엑셀은 노트북 ANALYST_FILES (elec_data_collector_v1 --import).",
    "customs": "관세청 키(KEYS['CUSTOMS'] 또는 ODPD) 확인. 수출입 V7 HS 목록에 해당 코드를 추가하면 DB 에서 바로 읽음 (국가별은 kcs_country_trade).",
    "kosis": "KEYS['KOSIS'] 확인.",
    "fred": "FRED 연결 확인 (키 없이 fredgraph.csv 로도 받음).",
    "ecos": "KEYS['ECOS_API_KEY'] 확인.",
    "manual": "elec_manual_input_v2.csv 에 값을 옮겨 적기.",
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
        raise Missing("calc", f"{name}, {name}_대용")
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
            "note": f"최대 상관 시차 {k}개월, r = {r:+.2f} (2012년 이후, 표본 {n_obs}개월). 2020~2021 코로나 급락·반등 구간이 "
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
# 기타 전자부품 전용: 신호·해석
# =============================================================================
M3Y = "(3M)YoY"
SIGNALS = [
    ("중계기·교환기 수출 YoY", "중계기_교환기_수출금액YoY", "%", "pos", 1),
    ("SAW 필터 수출 YoY", "SAWFilter_수출금액YoY", "%", "pos", 1),
    ("기지국 수출 3M YoY", "기지국_수출금액" + M3Y, "%", "pos", 1),
    ("기지국 미국 수출 3M YoY", "기지국_미국수출금액" + M3Y, "%", "pos", 1),
    ("통신장비 부품 3M YoY", "통신장비부품_수출금액" + M3Y, "%", "pos", 1),
    ("반도체 장비 수출 3M YoY", "반도체장비_수출금액" + M3Y, "%", "pos", 1),
    ("반도체 장비 부품 3M YoY", "반도체장비부품_수출금액" + M3Y, "%", "pos", 1),
    ("반도체 장비 수입 3M YoY (국내 투자)", "반도체장비_수입금액" + M3Y, "%", "pos", 1),
    ("실리콘 웨이퍼 3M YoY", "실리콘웨이퍼_수출금액" + M3Y, "%", "pos", 1),
    ("MLCC 수출 3M YoY", "MLCC_수출금액" + M3Y, "%", "pos", 1),
    ("MLCC kg당 단가 YoY", "MLCC_수출단가YoY", "%", "pos", 1),
    ("PCB 수출 3M YoY", "PCB_수출금액" + M3Y, "%", "pos", 1),
    ("PCB 미국 수출 3M YoY", "PCB_미국수출금액" + M3Y, "%", "pos", 1),
    ("카메라 모듈 3M YoY", "카메라모듈_수출금액" + M3Y, "%", "pos", 1),
    ("메모리 반도체 3M YoY", "메모리반도체_수출금액" + M3Y, "%", "pos", 1),
    ("바이오의약품 수출 3M YoY", "바이오의약품_수출금액" + M3Y, "%", "pos", 1),
    ("항체의약품 수출 3M YoY", "항체의약품_수출금액" + M3Y, "%", "pos", 1),
    ("항체의약품 미국 3M YoY", "항체의약품_미국수출금액" + M3Y, "%", "pos", 1),
    ("톡신 등 수출 3M YoY", "톡신등_수출금액" + M3Y, "%", "pos", 1),
    ("완제의약품 수출 3M YoY", "완제의약품_수출금액" + M3Y, "%", "pos", 1),
    ("진단시약 수출 3M YoY", "진단시약_수출금액" + M3Y, "%", "pos", 1),
    ("의약품 판매액 YoY (내수)", "의약품_판매액YoY", "%", "pos", 1),
    ("의약품 내수출하지수 YoY", "의약품_내수출하지수YoY", "%", "pos", 1),
]
HEATMAP_ROWS = [
    ("중계기_교환기_수출금액" + M3Y, "★ 중계기·교환기 3M", 1), ("SAWFilter_수출금액" + M3Y, "★ SAW 필터 3M", 1),
    ("기지국_수출금액" + M3Y, "★ 기지국 3M", 1), ("통신장비부품_수출금액" + M3Y, "★ 통신 부품 3M", 1),
    ("반도체장비_수출금액" + M3Y, "★ 반도체 장비 3M", 1), ("반도체장비부품_수출금액" + M3Y, "★ 장비 부품 3M", 1),
    ("반도체장비_수입금액" + M3Y, "★ 장비 수입 3M", 1), ("실리콘웨이퍼_수출금액" + M3Y, "★ 웨이퍼 3M", 1),
    ("MLCC_수출금액" + M3Y, "★ MLCC 3M", 1), ("MLCC_수출단가", "★ MLCC 단가", 1), ("PCB_수출금액" + M3Y, "★ PCB 3M", 1),
    ("카메라모듈_수출금액" + M3Y, "★ 카메라 모듈 3M", 1), ("메모리반도체_수출금액" + M3Y, "메모리 3M", 1),
    ("바이오의약품_수출금액" + M3Y, "★ 바이오의약품 3M", 1), ("항체의약품_수출금액" + M3Y, "★ 항체의약품 3M", 1),
    ("톡신등_수출금액" + M3Y, "★ 톡신 등 3M", 1), ("완제의약품_수출금액" + M3Y, "★ 완제의약품 3M", 1),
    ("진단시약_수출금액" + M3Y, "★ 진단시약 3M", 1), ("의약품_판매액YoY", "★ 의약품 판매액", 1), ("의약품_생산지수YoY", "★ 의약품 생산", 1),
]
GUIDE = ("지표상회 통신장비: 중계기·교환기와 SAW 필터 수출로 통신장비 업체 실적 방향을 본다 (통신사 설비투자 -> 장비 발주 -> 수출). "
         "여기에 반도체 장비·부품·소재, 수동부품(MLCC)·PCB·카메라 모듈 수출을 더해 전자부품 전반의 수요를 본다. 수출은 월 변동이 커서 "
         "3개월 합 전년비를 함께 보고, MLCC 는 금액과 kg당 단가(가격 사이클)를 나눠 본다. 바이오·제약은 HS 3002(바이오)·3004(완제) 수출과 "
         "의약품 판매액·생산지수로 본다. 바이오의약품 수출은 대형 선적 몇 건에 크게 흔들려 3개월 합이 중요. 관세청 수출은 다음 달 15일 무렵 확정.")


def diagnosis(D: Data, extras: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []

    def join(items, tail=""):
        parts = []
        for nm, lab, f in items:
            s = D.opt(nm)
            if s is not None:
                parts.append(f"{lab} {f.format(s.iloc[-1])} ({s.index[-1]:%Y-%m})")
        return (", ".join(parts) + tail) if parts else ""

    P = "{:+.1f}%"
    for g, items, tail in [
        ("통신장비", [("중계기_교환기_수출금액YoY", "중계기·교환기 YoY", P), ("기지국_수출금액" + M3Y, "기지국 3M", P),
                   ("기지국_미국수출금액" + M3Y, "기지국 미국 3M", P), ("통신장비부품_수출금액" + M3Y, "부품 3M", P),
                   ("SAWFilter_수출금액YoY", "SAW 필터 YoY", P)],
         ". 기지국은 케이엠더블유·쏠리드·서진시스템, 부품은 RFHIC·에이스테크, SAW 필터는 와이솔."),
        ("반도체 장비·부품", [("반도체장비_수출금액" + M3Y, "장비 수출 3M", P), ("반도체장비부품_수출금액" + M3Y, "장비 부품 3M", P),
                        ("반도체장비_수입금액" + M3Y, "장비 수입 3M", P), ("실리콘웨이퍼_수출금액" + M3Y, "웨이퍼 3M", P)],
         ". 장비 수입은 국내 반도체 설비투자 대용 (원익IPS 등), 장비 부품은 티씨케이·하나머티리얼즈."),
        ("전자부품", [("MLCC_수출금액" + M3Y, "MLCC 3M", P), ("MLCC_수출단가YoY", "MLCC 단가 YoY", P),
                   ("PCB_수출금액" + M3Y, "PCB 3M", P), ("PCB_미국수출금액" + M3Y, "PCB 미국 3M", P),
                   ("카메라모듈_수출금액" + M3Y, "카메라 모듈 3M", P)],
         ". MLCC 는 삼성전기·삼화콘덴서, PCB 미국은 이수페타시스(AI 서버 기판), 카메라 모듈은 LG이노텍."),
        ("참고", [("메모리반도체_수출금액" + M3Y, "메모리 3M", P), ("시스템반도체_수출금액" + M3Y, "시스템 3M", P),
                ("휴대폰_수출금액" + M3Y, "휴대폰 3M", P)], ""),
        ("바이오·제약 수출", [("바이오의약품_수출금액" + M3Y, "바이오 3M", P), ("항체의약품_수출금액" + M3Y, "항체 3M", P),
                        ("항체의약품_미국수출금액" + M3Y, "항체 미국 3M", P), ("톡신등_수출금액" + M3Y, "톡신 등 3M", P),
                        ("완제의약품_수출금액" + M3Y, "완제 3M", P), ("진단시약_수출금액" + M3Y, "진단시약 3M", P)],
         ". 항체는 셀트리온·삼성바이오로직스, 톡신은 휴젤·대웅제약·메디톡스, 완제는 한미약품·유한양행, 진단시약은 씨젠·SD바이오센서."),
        ("제약 내수", [("의약품_판매액YoY", "의약품 판매액 YoY", P), ("의약품_생산지수YoY", "생산지수 YoY", P),
                    ("의약품_내수출하지수YoY", "내수출하 YoY", P), ("의약품_소비자물가지수YoY", "의약품 CPI YoY", P)],
         ". 내수 제약사(유한양행·종근당·대웅제약·HK이노엔) 매출 방향."),
    ]:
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




def build_dashboard(result: Dict[str, pd.DataFrame], out_path, title: str = "기타산업 (전자부품·바이오) 대시보드",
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

    def amt(nm, lab, src="customs", unit="천달러", chg="yoy"):
        return pair(nm, src, unit, lab, *(M3 if chg == "3m" else ("YoY", "전년비")))

    def lines(title, items, unit="천달러", note="", zero=False, wide=False):
        return card(title, ml(items, "customs", unit, note, zero=zero), "customs", wide=wide)

    S.append(section("s1", "1. 통신장비 수출", "관세청 품목별 수출 (천달러). 지표상회 = 중계기·교환기, SAW 필터 (월 전년비). "
                     "중계기·교환기는 HS 8517.61(기지국)·.62(교환·전송) 후보 중 지표상회 값과 가장 가까운 것.",
                     amt("중계기_교환기_수출금액", "중계기·교환기 수출") + amt("SAWFilter_수출금액", "SAW 필터 수출")
                     + amt("기지국_수출금액", "기지국 수출", chg="3m")
                     + [lines("기지국 미국 · 일본 수출 (천달러)", [("기지국_미국수출금액", "미국"), ("기지국_일본수출금액", "일본")], note="5G 투자 국가."),
                        lines("기지국 미국 수출 3개월 합 전년비 (%)", [("기지국_미국수출금액(3M)YoY", "미국"), ("기지국_일본수출금액(3M)YoY", "일본")],
                              "%", zero=True),
                        lines("교환·전송 장비 · 통신 부품 · 광케이블 (천달러)", [("전송장비_수출금액", "교환·전송 (8517.62)"),
                                                                     ("통신장비부품_수출금액", "통신·휴대폰 부품"), ("광케이블_수출금액", "광케이블")], wide=True)]
                     + amt("통신장비_수출합계", "통신장비 수출 합 (기지국 + 교환·전송 + 부품)", src="calc", chg="3m")))
    S.append(section("s2", "2. 반도체 장비 · 부품", "반도체 제조장비 HS 8486 수출·수입, 장비 부품 8486.90 (+중국), 검사장비 9030.82. "
                     "장비 수입은 국내 반도체 설비투자의 대용.",
                     amt("반도체장비_수출금액", "반도체 장비 수출", chg="3m") + amt("반도체장비부품_수출금액", "반도체 장비 부품 수출", chg="3m")
                     + amt("반도체장비_수입금액", "반도체 장비 수입 (국내 투자)", chg="3m")
                     + [lines("장비 부품 중국 수출 · 검사장비 수출 (천달러)", [("반도체장비부품_중국수출금액", "장비 부품 중국"),
                                                                ("반도체검사장비_수출금액", "검사장비")]),
                        card("반도체 장비 수출 / 수입", ml([("반도체장비_수출입비율", "수출 / 수입")], "calc", "배", "독자 추가."), "calc")]))
    S.append(section("s3", "3. 반도체 소재", "실리콘 웨이퍼 HS 3818, 포토레지스트 포함 3707.90, 불화수소 2811.11.",
                     amt("실리콘웨이퍼_수출금액", "실리콘 웨이퍼 수출", chg="3m")
                     + [lines("포토레지스트 · 불화수소 수출 (천달러)", [("포토레지스트_수출금액", "포토레지스트 등 (3707.90)"),
                                                            ("불화수소_수출금액", "불화수소")]),
                        lines("소재 3개월 합 전년비 (%)", [("실리콘웨이퍼_수출금액(3M)YoY", "웨이퍼"), ("포토레지스트_수출금액(3M)YoY", "포토레지스트"),
                                                    ("불화수소_수출금액(3M)YoY", "불화수소")], "%", zero=True)]))
    S.append(section("s4", "4. 전자부품", "MLCC 8532.24 (금액·kg당 단가), PCB 8534 (+미국·대만), 카메라 모듈 8525.80/.81~.89 (+베트남), "
                     "탄탈 콘덴서 8532.21, 인덕터 8504.50, 커넥터 8536.69.",
                     amt("MLCC_수출금액", "MLCC 수출", chg="3m") + amt("MLCC_수출단가", "MLCC kg당 단가", unit="USD/kg")
                     + amt("PCB_수출금액", "PCB 수출", chg="3m") + amt("PCB_미국수출금액", "PCB 미국 수출", chg="3m")
                     + amt("카메라모듈_수출금액", "카메라 모듈 수출", chg="3m")
                     + [lines("PCB 대만 · 카메라 모듈 베트남 수출 (천달러)", [("PCB_대만수출금액", "PCB 대만"), ("카메라모듈_베트남수출금액", "카메라 모듈 베트남")]),
                        lines("탄탈 · 인덕터 · 커넥터 수출 (천달러)", [("탄탈콘덴서_수출금액", "탄탈 콘덴서"), ("인덕터_수출금액", "인덕터"),
                                                           ("커넥터_수출금액", "커넥터")])]
                     + amt("수동부품_수출합계", "수동부품 수출 합 (MLCC + 탄탈 + 인덕터 + 커넥터)", src="calc", chg="3m")))
    S.append(section("s5", "5. 참고: 반도체 · 휴대폰 · 환율", "메모리 8542.32, 시스템 반도체 8542.31·.33·.39, 휴대폰 8517.12/.13·.14, 원달러 (FRED).",
                     [lines("메모리 · 시스템 반도체 수출 (천달러)", [("메모리반도체_수출금액", "메모리"), ("시스템반도체_수출금액", "시스템")], wide=True),
                      lines("반도체 · 휴대폰 3개월 합 전년비 (%)", [("메모리반도체_수출금액(3M)YoY", "메모리"), ("시스템반도체_수출금액(3M)YoY", "시스템"),
                                                          ("휴대폰_수출금액(3M)YoY", "휴대폰")], "%", zero=True),
                      card("원달러 환율 (월평균)", ml([("원달러_환율", "원/달러")], "fred", "원/달러", ""), "fred")]))
    S.append(section("s8", "8. 바이오 · 제약 수출", "관세청: 바이오의약품 HS 3002 전체, 항체의약품 3002.15 (바이오시밀러·CDMO 완제, 2016 이전 3002.10 이라 2017 단절), "
                     "백신 3002.20/.41, 혈액제제 3002.12, 톡신 등 3002.90/.49, 완제의약품 3004, 원료 2941+2937, 진단시약 3822. 선적 몇 건에 크게 흔들려 3M 합 중요.",
                     amt("바이오의약품_수출금액", "바이오의약품 수출 (3002)", chg="3m") + amt("항체의약품_수출금액", "항체의약품 수출 (바이오시밀러·CDMO)", chg="3m")
                     + [lines("항체의약품 미국 · 독일 수출 (천달러)", [("항체의약품_미국수출금액", "미국"), ("항체의약품_독일수출금액", "독일")]),
                        lines("항체의약품 미국 · 독일 3개월 합 전년비 (%)", [("항체의약품_미국수출금액(3M)YoY", "미국"),
                                                                ("항체의약품_독일수출금액(3M)YoY", "독일")], "%", zero=True),
                        lines("백신 · 혈액제제 · 톡신 등 수출 (천달러)", [("백신_수출금액", "백신"), ("혈액제제_수출금액", "혈액제제"),
                                                              ("톡신등_수출금액", "톡신 등")], wide=True)]
                     + amt("톡신등_수출금액", "톡신 등 수출 (3002.90/.49)", chg="3m") + amt("완제의약품_수출금액", "완제의약품 수출 (3004)", chg="3m")
                     + amt("진단시약_수출금액", "진단시약 수출 (3822)", chg="3m")
                     + [lines("원료의약품 수출 (천달러)", [("원료의약품_수출금액", "항생물질 + 호르몬")]),
                        card("항체 / 바이오의약품 수출 비중", ml([("항체_바이오비중", "항체 / 바이오")], "calc", "배", ""), "calc")]
                     + amt("의약품_수출합계", "의약품 수출 합 (3002 + 3004)", src="calc", chg="3m")
                     + [lines("의약품 수입 (천달러)", [("바이오의약품_수입금액", "바이오 (3002)"), ("완제의약품_수입금액", "완제 (3004)")]),
                        card("의약품 수출 / 수입", ml([("의약품_수출입비율", "수출 / 수입")], "calc", "배", "1 위면 흑자."), "calc")]))
    S.append(section("s9", "9. 제약 내수", "의약품 판매액 = 통계청 상품군별 판매액 (DT_1K41002, 경상 백만원, 2020-01~), 의약품 CPI = ECOS 901Y009, "
                     "생산·출하·내수출하지수 = 통계청 광업제조업동향조사 '의료용 물질 및 의약품' (KOSIS 통합검색으로 표를 찾음).",
                     pair("의약품_판매액", "kosis", "백만원", "의약품 판매액") + pair("의약품_생산지수", "kosis", "지수", "의약품 생산지수")
                     + [card("의약품 생산 · 출하 · 내수출하 전년비 (%)", ml([("의약품_생산지수YoY", "생산"), ("의약품_출하지수YoY", "출하"),
                                                                    ("의약품_내수출하지수YoY", "내수출하")], "kosis", "%", "", zero=True), "kosis", wide=True),
                        card("의약품 CPI 전년비 (%)", ml([("의약품_소비자물가지수YoY", "의약품 CPI")], "ecos", "%", "", zero=True), "ecos")]))
    LL = [("중계기_교환기_수출금액(3M)YoY", "중계기·교환기 3M", "케이엠더블유_주가YoY", "케이엠더블유", "customs"),
          ("기지국_미국수출금액(3M)YoY", "기지국 미국 3M", "쏠리드_주가YoY", "쏠리드", "customs"),
          ("통신장비부품_수출금액(3M)YoY", "통신 부품 3M", "RFHIC_주가YoY", "RFHIC", "customs"),
          ("SAWFilter_수출금액(3M)YoY", "SAW 필터 3M", "와이솔_주가YoY", "와이솔", "customs"),
          ("MLCC_수출단가YoY", "MLCC 단가 YoY", "삼성전기_주가YoY", "삼성전기", "customs"),
          ("MLCC_수출금액(3M)YoY", "MLCC 3M", "삼화콘덴서_주가YoY", "삼화콘덴서", "customs"),
          ("PCB_미국수출금액(3M)YoY", "PCB 미국 3M", "이수페타시스_주가YoY", "이수페타시스", "customs"),
          ("PCB_수출금액(3M)YoY", "PCB 3M", "대덕전자_주가YoY", "대덕전자", "customs"),
          ("카메라모듈_수출금액(3M)YoY", "카메라 모듈 3M", "LG이노텍_주가YoY", "LG이노텍", "customs"),
          ("반도체장비부품_수출금액(3M)YoY", "장비 부품 3M", "티씨케이_주가YoY", "티씨케이", "customs"),
          ("반도체장비_수입금액(3M)YoY", "장비 수입 3M", "원익IPS_주가YoY", "원익IPS", "customs"),
          ("포토레지스트_수출금액(3M)YoY", "포토레지스트 3M", "동진쎄미켐_주가YoY", "동진쎄미켐", "customs"),
          ("항체의약품_수출금액(3M)YoY", "항체 3M", "셀트리온_주가YoY", "셀트리온", "customs"),
          ("항체의약품_미국수출금액(3M)YoY", "항체 미국 3M", "삼성바이오로직스_주가YoY", "삼성바이오로직스", "customs"),
          ("톡신등_수출금액(3M)YoY", "톡신 등 3M", "휴젤_주가YoY", "휴젤", "customs"),
          ("백신_수출금액(3M)YoY", "백신 3M", "SK바이오사이언스_주가YoY", "SK바이오사이언스", "customs"),
          ("완제의약품_수출금액(3M)YoY", "완제 3M", "한미약품_주가YoY", "한미약품", "customs"),
          ("진단시약_수출금액(3M)YoY", "진단시약 3M", "씨젠_주가YoY", "씨젠", "customs"),
          ("의약품_판매액YoY", "의약품 판매액 YoY", "유한양행_주가YoY", "유한양행", "kosis")]
    S.append(section("s6x", "6. 지표 -> 주가 (Lead-Lag)", "지표 전년비를 최적 시차만큼 앞당겨 주가 전년비와 겹침 (2012년 이후).", [
        card(f"{ll} -> {sl}", (lambda a=a, ll=ll, b=b, sl=sl, src=src: c_leadlag(D, a, ll, b, f"{sl} 주가 YoY", src, since)), src,
             extra_key=f"{ll} -> {sl}") for a, ll, b, sl, src in LL]))
    S.append(section("s7x", "7. 주가", "FinanceDataReader 월말 종가.", [
        card("통신장비 · SAW 필터", lambda: c_stocks(D, [("케이엠더블유_주가", "케이엠더블유"), ("쏠리드_주가", "쏠리드"), ("RFHIC_주가", "RFHIC"),
                                                  ("에이스테크_주가", "에이스테크"), ("오이솔루션_주가", "오이솔루션"), ("이노와이어리스_주가", "이노와이어리스"),
                                                  ("서진시스템_주가", "서진시스템"), ("다산네트웍스_주가", "다산네트웍스"), ("유비쿼스_주가", "유비쿼스"),
                                                  ("와이솔_주가", "와이솔")]), "price", wide=True),
        card("전자부품 · PCB", lambda: c_stocks(D, [("삼성전기_주가", "삼성전기"), ("LG이노텍_주가", "LG이노텍"), ("삼화콘덴서_주가", "삼화콘덴서"),
                                                ("이수페타시스_주가", "이수페타시스"), ("대덕전자_주가", "대덕전자"), ("심텍_주가", "심텍"),
                                                ("비에이치_주가", "비에이치"), ("파트론_주가", "파트론"), ("엠씨넥스_주가", "엠씨넥스"), ("아모텍_주가", "아모텍")]),
             "price", wide=True),
        card("반도체 장비 · 부품 · 소재", lambda: c_stocks(D, [("삼성전자_주가", "삼성전자"), ("원익IPS_주가", "원익IPS"), ("티씨케이_주가", "티씨케이"),
                                                     ("하나머티리얼즈_주가", "하나머티리얼즈"), ("리노공업_주가", "리노공업"), ("ISC_주가", "ISC"),
                                                     ("솔브레인_주가", "솔브레인"), ("동진쎄미켐_주가", "동진쎄미켐")]), "price", wide=True),
        card("바이오 · 바이오시밀러 · CDMO", lambda: c_stocks(D, [("셀트리온_주가", "셀트리온"), ("삼성바이오로직스_주가", "삼성바이오로직스"),
                                                        ("셀트리온제약_주가", "셀트리온제약"), ("알테오젠_주가", "알테오젠"),
                                                        ("SK바이오사이언스_주가", "SK바이오사이언스"), ("SK바이오팜_주가", "SK바이오팜"),
                                                        ("휴젤_주가", "휴젤"), ("메디톡스_주가", "메디톡스")]), "price", wide=True),
        card("제약 · 진단", lambda: c_stocks(D, [("유한양행_주가", "유한양행"), ("한미약품_주가", "한미약품"), ("대웅제약_주가", "대웅제약"),
                                            ("종근당_주가", "종근당"), ("GC녹십자_주가", "GC녹십자"), ("동아에스티_주가", "동아에스티"),
                                            ("HK이노엔_주가", "HK이노엔"), ("에스티팜_주가", "에스티팜"), ("씨젠_주가", "씨젠"),
                                            ("에스디바이오센서_주가", "SD바이오센서")]), "price", wide=True)]))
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
           f'★ = 지표상회 통신장비 수출 + 핵심 수출 품목 + 바이오·제약. 변화율은 0 위면 강세, 아래면 약세. 카드마다 최신 월이 다르니 날짜를 함께 볼 것.</p>'
           f'<div class="guide">{esc(GUIDE)}</div><div class="score"><span class="pill g">강세 {n_good}</span><span class="pill b">약세 {n_bad}</span>'
           f'<span class="pill n">데이터 없음 {n_na}</span></div><div class="sig">{"".join(cards)}</div>'
           f'<h2 style="margin-top:16px;font-size:16px">자동 해석</h2><ul class="dx">{dx_html}</ul><div class="grid" style="margin-top:14px">'
           + card("지표 히트맵: 최근 36개월 백분위", lambda: c_heatmap(D, HEATMAP_ROWS), "calc", wide=True) + "</div></section>")

    cal_html = _calib_table(calib, esc)
    man_html = _jipyo_table(D, esc) + _manual_table(result.get("manual"), esc)
    snap, logh = _tables(D, log, detail, esc)
    nav = ("<nav>" + "".join(f'<a href="#{a}">{b}</a>' for a, b in [
        ("s0", "종합"), ("s1", "통신장비"), ("s2", "반도체 장비·부품"), ("s3", "반도체 소재"), ("s4", "전자부품"), ("s5", "참고"),
        ("s8", "바이오·제약 수출"), ("s9", "제약 내수"),
        ("s6x", "선행성"), ("s7x", "주가"), ("s8b", "점검 표"), ("s12", "지표상회 표"), ("sm", "수동 입력"), ("ss", "스냅샷"),
        ("sl", "로그")]) + "</nav>")
    latest = max((s.dropna().index.max() for s in D.s.values() if len(s.dropna())), default=None)
    head = (f'<header><h1>{esc(title)}</h1><div class="sub">생성 {_dt.datetime.now():%Y-%m-%d %H:%M} | '
            f'데이터 최신 {latest:%Y-%m} | 지표 {len(D.s)}개 | 차트 {len(specs)}개 | 기준: 지표상회 업종지표 18.통신 (통신장비 수출) + 독자 추가 전자부품 수출</div></header>'
            if latest is not None else f'<header><h1>{esc(title)}</h1><div class="sub">데이터 없음</div></header>')
    doc = ("<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
           f"<title>{esc(title)}</title><script src='{PLOTLY_CDN}'></script><style>{CSS}</style></head><body>"
           + head + nav + "<main>" + top + "".join(S) + cal_html + man_html + snap + logh +
           "</main><footer>elec_dashboard_v2 | 데이터: elec_indicator_builder_v2 (관세청 품목별·국가별 수출입, KOSIS 판매액·광공업동향, ECOS, FRED, investar)</footer>"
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
    return ('<section id="s8b"><h2>10. 점검 표 (관세청 HS 후보 · 대용 맞춤 · 스프레드 식)</h2>'
            '<p class="desc">대용 보정: 애널리스트 값 = a + b x 대용(시차). 등급 A = R2 0.85 이상이고 오차 7% 이하, B = R2 0.7 이상, C = 0.4 이상, D = 그 밖. '
            'HS 후보: 오차% = 엔진/지표상회 - 1 의 중앙값, 가장 작은 후보를 씀 (cfg HS_CHOICE 로 고정). 스프레드 식 점검: b = 엔진/지표상회 중앙값 비율.</p>'
            '<div class="tbl" style="max-height:520px"><table><tr>' + "".join(f'<th class="l">{esc(c)}</th>' for c in cols) + "</tr>"
            + rows + "</table></div></section>")


JIPYO_COLS = [  # (엔진 이름, 표 머리, 소수)
    ("중계기_교환기_수출금액", "중계기·교환기(천달러)", 0), ("중계기_교환기_수출금액YoY", "중계기 YoY%", 1),
    ("SAWFilter_수출금액", "SAW 필터(천달러)", 0), ("SAWFilter_수출금액YoY", "SAW YoY%", 1),
    ("기지국_수출금액", "기지국", 0), ("반도체장비부품_수출금액", "장비 부품", 0), ("MLCC_수출금액", "MLCC", 0),
    ("MLCC_수출단가", "MLCC USD/kg", 1), ("PCB_수출금액", "PCB", 0), ("카메라모듈_수출금액", "카메라 모듈", 0),
    ("바이오의약품_수출금액", "바이오의약품", 0), ("항체의약품_수출금액", "항체의약품", 0), ("완제의약품_수출금액", "완제의약품", 0),
    ("톡신등_수출금액", "톡신 등", 0), ("의약품_판매액", "의약품 판매액(백만원)", 0)]


def _jipyo_table(D: Data, esc, months: int = 24) -> str:
    ser = {c: D.opt(c) for c, _, _ in JIPYO_COLS}
    idx = sorted({i for s in ser.values() if s is not None for i in s.index}, reverse=True)[:months]
    if not idx:
        return ""
    head = "".join(f'<th>{esc(u)}</th>' for c, u, _ in JIPYO_COLS)
    body = ""
    for d in idx:
        cells = ""
        for c, _, k in JIPYO_COLS:
            s = ser[c]
            v = s.get(d, float("nan")) if s is not None else float("nan")
            cells += f"<td>{'-' if pd.isna(v) else f'{v:,.{k}f}'}</td>"
        body += f'<tr><td class="l">{d:%Y/%m}</td>{cells}</tr>'
    return ('<section id="s12"><h2>지표상회 통신장비 표 + 주요 품목 (최근 24개월)</h2><p class="desc">수출입 금액 천달러, 가격은 각 단위. YoY 포함 전체 열은 엔진 jipyo_table() (노트북 PART 4-3 CSV). '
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
    return ('<section id="sm"><h2>수동 입력 현황</h2><p class="desc">elec_manual_input_v2.csv. 빨간 0 = 아직 입력 안 함. '
            'series 이름을 양식 그대로 쓰고 날짜는 그 값의 기준월 말일. 엔진 이름(중계기_교환기_수출금액·MLCC_수출금액 등)으로 적으면 그 달은 수동 값이 우선.</p>'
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

