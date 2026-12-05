"""
semiconductor_dashboard_v3.py

v3 변경 (v2 대비)
  - 업황 종합지수
      * 표준화 방식: 기본 'expanding' (그 달까지의 자료로만 평균·표준편차 -> 과거 값이 나중에 바뀌지 않음,
        미래 정보 없음). 비교용으로 전체기간 표준화 선(v2 방식)을 점선으로 함께 표시
      * z 값을 +-3 으로 제한 (YoY 가 극단적인 지표 몇 개가 평균을 끌고 가는 것 방지)
      * 그룹 동일가중: 지표를 5개 그룹(메모리수출·가격 / 대만 / 한국사이클 / 미국 / 글로벌)으로 묶어
        그룹 안에서 평균한 뒤 그룹끼리 평균 -> 서로 거의 같이 움직이는 메모리 지표 3~4개가 표를 몰아받지 않음
      * 막대 색: 구성 지표가 다 들어온 달은 진하게, 일부만 있는 최근 달은 옅게. 메모에 빠진 지표 표시
      * 새 차트: 그룹별 기여 (종합지수 = 그룹 기여의 합)
      * 구성 후보에 KOSIS 지표 추가: ICT 수출 D램(3M)YoY, 반도체 가동률지수 YoY
  - 4장 한국 사이클: KOSIS(광업제조업동향조사) 기준으로 재구성 — 생산·출하·재고(계절조정), 가동률,
    재고/출하 비율, ICT 수출 D램·메모리 추가. 데이터 없음 안내에 'kosis' 수집원 추가
  - 히트맵·신호 카드에 KOSIS 지표 추가
  - 모든 설정은 COMPOSITE_CFG 에서 변경

반도체 업황 '분석형' 대시보드. 지표를 한 줄씩 나열하는 대신, 지표를 엮어 해석하는 차트를 만든다.

  0. 종합      : 신호 카드, 업황 종합지수(표준화 지표 평균), 지표 히트맵(백분위), 사이클 시계, 자동 해석
  1. 메모리 수출 : 금액 증가율 = 단가 기여 + 물량 기여 분해, 금액·물량·단가 지수(2019=100),
                  단가의 역사적 밴드, 연도별 계절성, 품목 구성과 메모리 비중, 장비 수입
  2. 선행성     : 대만 메모리 -> 한국 메모리 수출, OECD CLI -> 집적회로 수출,
                  미국 전자 신규주문 -> 집적회로 수출, 장비 수입 -> 메모리 단가
                  (최적 시차로 앞당겨 겹친 차트 + 시차별 상관계수 막대)
  3. 대만 공급망 : 업종 그룹 3M YoY, 기업별 3M YoY 히트맵, TSMC 월매출
  4. 한국 사이클 : 재고-출하 사이클 시계(x 재고 YoY, y 출하 YoY), 출하-재고 갭, 수출물가
  5. 미국·글로벌 : 미국 반도체 생산/가동률, 재고/출하, 주문, 금리·스프레드, OECD CLI
  6. AI 투자    : 하이퍼스케일러 Capex, 미국 반도체 기업 매출 지수
  7. 밸류에이션  : Forward P/B 평균±1σ·±2σ 밴드, Forward P/E, P/E vs 메모리 단가 산점도
  8. 전체 지표   : 미니 차트 격자 (최신값·백분위)
  9~10. 지표 스냅샷, 수집 로그

데이터가 없는 차트는 사유와 해결 방법을 표시. Plotly(CDN) 사용, 파이썬 plotly 패키지 불필요.
Python 3.9 호환, 코드에 이모지 없음.
"""
import datetime as _dt
import html
import json
import math
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"
NAVY, BLUE, SKY, ORANGE, GREEN, RED, PURPLE, GRAY = (
    "#003876", "#1565C0", "#42A5F5", "#F28C28", "#2E9E5B", "#D64545", "#7B5EA7", "#8C8C8C")
PALETTE = [NAVY, ORANGE, GREEN, SKY, RED, PURPLE, GRAY, BLUE]

SOURCE_FIX = {
    "trade": "PART 2-3 사전 점검의 trade 줄(컬럼 매핑, indicator 값)을 확인하세요.",
    "taiwan": "TW_SOURCE='db' 이면 tw_revenue_monthly(tw_revenue_V8.py) 최신 수집 여부, 'sqlite' 면 revenue.db 경로를 확인하세요.",
    "ecos": "Control Panel 의 ECOS_API_KEY_MANUAL 에 한국은행 ECOS 인증키를 넣으세요.",
    "kosis": "KOSIS 인증키(KOSIS_API_KEY_MANUAL 또는 DATA/KEYS.py KEYS['KOSIS'])와 PART 2-4 사전 점검 결과를 확인하세요.",
    "fred": "인터넷 연결(FRED) 확인.",
    "oecd": "인터넷 연결(OECD SDMX) 확인.",
    "fmp": "US_CF_from_FMP / US_IS_from_FMP 테이블 확인.",
    "fw": "DataGuide 엑셀 경로(FW_EXCEL_DIR_CANDIDATES) 또는 DB 적재 확인.",
    "price": "FinanceDataReader 설치 확인.",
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
        self.s: Dict[str, pd.Series] = {
            n: pd.Series(g["value"].astype(float).values, index=pd.DatetimeIndex(g["period_end"])).sort_index()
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

    def freq(self, name: str) -> str:
        try:
            return str(self.meta.loc[name, "freq"])
        except Exception:
            return "M"

    def unit(self, name: str) -> str:
        try:
            return str(self.meta.loc[name, "unit"])
        except Exception:
            return ""

    def cat(self, name: str) -> str:
        try:
            return str(self.meta.loc[name, "category"])
        except Exception:
            return ""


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
    if unit in ("%", "%p", "pt"):
        txt = f"{v:+.1f}"
    elif a >= 1000:
        txt = f"{v:,.0f}"
    elif a >= 100:
        txt = f"{v:,.1f}"
    else:
        txt = f"{v:,.2f}"
    return txt + (unit if unit in ("%", "%p") else (" " + unit if unit else ""))


# =============================================================================
# Plotly 헬퍼
# =============================================================================
def line(s: pd.Series, name: str, color: str = NAVY, dash: Optional[str] = None, y2: bool = False,
         width: float = 1.8, **kw) -> dict:
    t = {"type": "scatter", "mode": "lines", "x": _x(s), "y": _y(s), "name": name,
         "line": {"color": color, "width": width}, "hovertemplate": "%{y:,.2f}<extra>" + name + "</extra>"}
    if dash:
        t["line"]["dash"] = dash
    if y2:
        t["yaxis"] = "y2"
    t.update(kw)
    return t


def bar(s: pd.Series, name: str, color=None, y2: bool = False, **kw) -> dict:
    if color is None:
        color = [GREEN if (v is not None and v >= 0) else RED for v in _y(s)]
    t = {"type": "bar", "x": _x(s), "y": _y(s), "name": name, "marker": {"color": color},
         "hovertemplate": "%{y:,.2f}<extra>" + name + "</extra>"}
    if y2:
        t["yaxis"] = "y2"
    t.update(kw)
    return t


def hline(x0: str, x1: str, y: float, color: str = GRAY, dash: str = "dash", width: float = 1) -> dict:
    return {"type": "line", "xref": "x", "yref": "y", "x0": x0, "x1": x1, "y0": y, "y1": y,
            "line": {"color": color, "dash": dash, "width": width}}


def layout(height: int = 330, ytitle: str = "", y2title: Optional[str] = None, zero: bool = False,
           barmode: Optional[str] = None, legend: bool = True, xdate: bool = True, **kw) -> dict:
    lay = {"height": height, "margin": {"l": 56, "r": 56 if y2title is not None else 16, "t": 10, "b": 34},
           "hovermode": "x unified" if xdate else "closest",
           "font": {"family": "Malgun Gothic, Apple SD Gothic Neo, sans-serif", "size": 11},
           "plot_bgcolor": "#fff", "paper_bgcolor": "#fff", "showlegend": legend,
           "legend": {"orientation": "h", "y": -0.18, "font": {"size": 11}},
           "xaxis": {"gridcolor": "#eef1f5"},
           "yaxis": {"gridcolor": "#eef1f5", "title": {"text": ytitle, "font": {"size": 10}},
                     "zeroline": zero, "zerolinecolor": "#888", "zerolinewidth": 1.2}}
    if xdate:
        lay["xaxis"]["type"] = "date"
    if y2title is not None:
        lay["yaxis2"] = {"overlaying": "y", "side": "right", "showgrid": False, "zeroline": False,
                         "title": {"text": y2title, "font": {"size": 10}}}
    if barmode:
        lay["barmode"] = barmode
    lay.update(kw)
    return lay


# =============================================================================
# 분석 계산
# =============================================================================
def xcorr(lead: pd.Series, target: pd.Series, max_lag: int = 12, since: str = "2012-01-01") -> pd.Series:
    """lag k: lead 를 k개월 뒤로 민 값과 target 의 상관 (k>0 이면 lead 가 k개월 선행)"""
    lead = lead.copy()
    target = target[target.index >= pd.Timestamp(since)]
    out = {}
    for k in range(0, max_lag + 1):
        sh = lead.copy()
        sh.index = sh.index + pd.offsets.MonthEnd(k)
        j = pd.concat([sh, target], axis=1, join="inner").dropna()
        out[k] = j.iloc[:, 0].corr(j.iloc[:, 1]) if len(j) >= 24 else np.nan
    return pd.Series(out)


COMPOSITE = [  # (지표, 방향, 그룹)  -> 업황 종합지수 구성 (없는 지표는 자동으로 빠짐)
    ("수출_메모리_금액(3M)YoY", 1, "메모리수출·가격"), ("수출_메모리_kg당단가(3M)YoY", 1, "메모리수출·가격"),
    ("수출_집적회로_금액(3M)YoY", 1, "메모리수출·가격"), ("KR_ICT수출_D램(3M)YoY", 1, "메모리수출·가격"),
    ("KR_수출물가_D램YoY", 1, "메모리수출·가격"),
    ("대만_메모리_월매출합(3M)YoY", 1, "대만"), ("대만_파운드리_월매출합(3M)YoY", 1, "대만"),
    ("대만_AI서버_월매출합(3M)YoY", 1, "대만"),
    ("KR_반도체_출하재고갭", 1, "한국사이클"), ("KR_반도체_가동률지수YoY", 1, "한국사이클"),
    ("US_반도체_산업생산YoY", 1, "미국"), ("US_전자제품_신규주문YoY", 1, "미국"),
    ("US_전자제품_재고출하비율", -1, "미국"),
    ("CLI_G20_6M변화", 1, "글로벌"),
]
COMPOSITE_GROUP_COLORS = {"메모리수출·가격": NAVY, "대만": ORANGE, "한국사이클": GREEN, "미국": SKY, "글로벌": PURPLE}

COMPOSITE_CFG = {
    "mode": "expanding",     # 'expanding' = 그 달까지 자료로만 표준화 (실시간 재현) / 'full' = 전체기간 (v2 방식)
    "since": "2010-01-01",   # 표준화에 쓰는 자료 시작
    "min_obs": 36,           # 지표별 최소 관측치 (expanding 이면 첫 z 는 36개월 뒤부터)
    "clip": 3.0,             # |z| 상한 (None 이면 제한 없음)
    "group_weight": True,    # True = 그룹 안 평균 -> 그룹끼리 평균 / False = 지표 단순 평균 (v2 방식)
    "need_share": 0.6,       # 그 달 구성 지표 수가 최대 구성 수의 60% 이상인 달만 사용
}

HEATMAP_ROWS = [  # (지표, 표시명, 방향)
    ("수출_메모리_금액(3M)YoY", "메모리 수출 금액 YoY", 1), ("수출_메모리_kg당단가(3M)YoY", "메모리 kg당 단가 YoY", 1),
    ("수출_메모리_중량(3M)YoY", "메모리 수출 중량 YoY", 1), ("수출_프로세서_금액(3M)YoY", "프로세서 수출 YoY", 1),
    ("수출_SSD_금액(3M)YoY", "SSD 수출 YoY", 1), ("수입_반도체장비_금액(3M)YoY", "장비 수입 YoY", 1),
    ("대만_메모리_월매출합(3M)YoY", "대만 메모리 YoY", 1), ("대만_파운드리_월매출합(3M)YoY", "대만 파운드리 YoY", 1),
    ("대만_AI서버_월매출합(3M)YoY", "대만 AI서버 YoY", 1), ("KR_반도체_출하재고갭", "출하-재고 갭", 1),
    ("KR_반도체_생산지수(3M)YoY", "한국 반도체 생산 YoY", 1), ("KR_반도체_가동률지수YoY", "한국 반도체 가동률 YoY", 1),
    ("KR_반도체_재고출하비율", "한국 반도체 재고/출하", -1), ("KR_ICT수출_D램(3M)YoY", "ICT D램 수출 YoY", 1),
    ("KR_수출물가_D램YoY", "D램 수출물가 YoY", 1), ("US_반도체_산업생산YoY", "미국 반도체 생산 YoY", 1),
    ("US_전자제품_신규주문YoY", "미국 전자 신규주문 YoY", 1), ("US_전자제품_재고출하비율", "미국 전자 재고/출하", -1),
    ("CLI_G20", "G20 경기선행", 1), ("CLI_G20_6M변화", "G20 선행 6M 변화", 1),
    ("US_하이일드스프레드", "하이일드 스프레드", -1), ("SK하이닉스_fwd_PB", "하이닉스 fwd P/B", 1),
]


def _zscore(h: pd.Series, mode: str, min_obs: int) -> pd.Series:
    """mode='expanding': 그 달까지의 평균·표준편차 / 'full': 전체기간 평균·표준편차"""
    if mode == "expanding":
        m = h.expanding(min_periods=min_obs).mean()
        sd = h.expanding(min_periods=min_obs).std()
    else:
        m, sd = h.mean(), h.std()
    return (h - m) / sd


def composite_parts(D: Data, **over) -> dict:
    """종합지수 계산 재료. 반환 dict: comp, cnt, Z(지표별 z), G(그룹별 평균 z), groups, need, max_cnt, cfg"""
    cfg = {**COMPOSITE_CFG, **over}
    zs, groups = {}, {}
    for nm, sign, grp in COMPOSITE:
        s = D.opt(nm)
        if s is None or D.freq(nm) != "M":
            continue
        h = s[s.index >= pd.Timestamp(cfg["since"])]
        if len(h) < cfg["min_obs"] or h.std() == 0:
            continue
        z = (sign * _zscore(h, cfg["mode"], cfg["min_obs"])).replace([np.inf, -np.inf], np.nan)
        if cfg.get("clip"):
            z = z.clip(-cfg["clip"], cfg["clip"])
        if z.dropna().empty:
            continue
        zs[nm], groups[nm] = z, grp
    if len(zs) < 3:
        raise Missing("trade", "종합지수 구성 지표 3개 미만")
    Z = pd.DataFrame(zs).sort_index()
    cnt = Z.notna().sum(axis=1)
    # 최근 월은 지표마다 발표 시점이 달라 일부만 있을 수 있음 -> 최대 구성 수의 need_share 이상인 달만 사용
    need = max(3, int(np.ceil(cfg["need_share"] * cnt.max())))
    order = list(dict.fromkeys(groups[c] for c in Z.columns))
    G = pd.DataFrame({g: Z[[c for c in Z.columns if groups[c] == g]].mean(axis=1) for g in order})
    raw = G.mean(axis=1) if cfg["group_weight"] else Z.mean(axis=1)
    ok = cnt >= need
    comp = raw.where(ok).dropna()
    return {"comp": comp, "cnt": cnt.reindex(comp.index), "Z": Z.loc[comp.index], "G": G.loc[comp.index],
            "groups": groups, "need": need, "max_cnt": int(cnt.max()), "cfg": cfg}


def composite_index(D: Data, **over) -> Tuple[pd.Series, pd.Series]:
    p = composite_parts(D, **over)
    return p["comp"], p["cnt"]


# =============================================================================
# 차트 빌더 (각각 dict(data, layout, note) 반환, 데이터 없으면 Missing)
# =============================================================================
def _mode_label(cfg: dict) -> str:
    return "그 달까지의 자료로 표준화(확장창)" if cfg["mode"] == "expanding" else "전체기간으로 표준화"


def c_composite(D: Data, since: str) -> dict:
    p = composite_parts(D)
    comp, cnt, cfg = p["comp"], p["cnt"], p["cfg"]
    comp_s = _since(comp, since)
    cnt_s = cnt.reindex(comp_s.index)
    sm = comp_s.rolling(3).mean()
    full = cnt_s == p["max_cnt"]
    colors = [(GREEN if v >= 0 else RED) if f else ("rgba(46,158,91,0.35)" if v >= 0 else "rgba(214,69,69,0.35)")
              for v, f in zip(comp_s.values, full.values)]
    data = [bar(comp_s, "월별 (옅은 색 = 일부 지표만 반영)", colors,
                customdata=[int(c) for c in cnt_s.values],
                hovertemplate="%{y:+.2f} (구성 %{customdata}개)<extra>월별</extra>"),
            line(sm, "3개월 평균", NAVY, width=2.4)]
    try:   # 비교용: 반대 방식 표준화
        other = "full" if cfg["mode"] == "expanding" else "expanding"
        alt = _since(composite_parts(D, mode=other)["comp"], since)
        data.append(line(alt.rolling(3).mean(), f"참고: {'전체기간' if other == 'full' else '확장창'} 표준화 3개월 평균",
                         GRAY, dash="dot", width=1.6))
    except Missing:
        pass
    last_dt = comp.index[-1]
    present = set(p["Z"].loc[last_dt].dropna().index)
    missing = [nm for nm in p["Z"].columns if nm not in present]
    n_grp = p["G"].loc[last_dt].notna().sum()
    note = (f"{_mode_label(cfg)}, |z|<={cfg['clip']:g} 제한, "
            f"{'그룹 동일가중(그룹 안 평균 -> 그룹 평균)' if cfg['group_weight'] else '지표 단순 평균'}. "
            f"0 위 = 장기 평균보다 좋음. 최신 {last_dt:%Y-%m}: {comp.iloc[-1]:+.2f} "
            f"(구성 {int(cnt.iloc[-1])}/{p['max_cnt']}개, 그룹 {n_grp}/{p['G'].shape[1]}개)"
            + (f". 이 달에 빠진 지표: {', '.join(missing)}" if missing else ""))
    return {"data": data, "layout": layout(360, "표준편차(z)", zero=True), "note": note}


def c_composite_contrib(D: Data, since: str = "2020-01-01") -> dict:
    """그룹별 기여: 그룹 평균 z / 그 달 그룹 수 -> 합 = 종합지수 (그룹 동일가중일 때)"""
    p = composite_parts(D)
    G, comp = p["G"], p["comp"]
    if not p["cfg"]["group_weight"]:
        n = p["Z"].notna().sum(axis=1)
        G = pd.DataFrame({g: p["Z"][[c for c in p["Z"].columns if p["groups"][c] == g]].sum(axis=1, min_count=1)
                          for g in G.columns})
        contrib = G.div(n, axis=0)
    else:
        contrib = G.div(G.notna().sum(axis=1), axis=0)
    contrib, comp = contrib[contrib.index >= pd.Timestamp(since)], _since(comp, since)
    data = [bar(contrib[g].fillna(0), g, COMPOSITE_GROUP_COLORS.get(g, GRAY)) for g in contrib.columns]
    data.append(line(comp, "종합지수", "#111", width=2.0))
    last = contrib.iloc[-1].dropna().sort_values(ascending=False)
    txt = ", ".join(f"{g} {v:+.2f}" for g, v in last.items())
    return {"data": data, "layout": layout(340, "z 기여", zero=True, barmode="relative"),
            "note": f"막대를 쌓으면 종합지수(검은 선). 최신 {contrib.index[-1]:%Y-%m}: {txt}. "
                    f"한 그룹만 크게 튀면 업황 전반보다 특정 부문 이야기일 수 있다."}


def c_heatmap(D: Data, months: int = 36) -> dict:
    rows, labels, texts = [], [], []
    ends = [D.s[n].dropna().index.max() for n, _, _ in HEATMAP_ROWS if D.opt(n) is not None and D.freq(n) == "M"]
    if not ends:
        raise Missing("trade", "히트맵 지표 없음")
    # 절반 이상의 지표가 값을 가진 마지막 달까지 표시 (오른쪽 빈칸 방지)
    end = sorted(ends)[len(ends) // 2]
    cols = pd.date_range(end - pd.offsets.MonthEnd(months - 1), end, freq=pd.offsets.MonthEnd())
    for nm, lab, sign in HEATMAP_ROWS:
        s = D.opt(nm)
        if s is None or D.freq(nm) != "M":
            continue
        h = s[s.index >= pd.Timestamp("2010-01-01")]
        pct = h.rank(pct=True) * 100
        if sign < 0:
            pct = 100 - pct
        rows.append([None if pd.isna(pct.get(c)) else round(float(pct.get(c)), 1) for c in cols])
        texts.append([("-" if pd.isna(h.get(c)) else f"{lab}<br>{c:%Y-%m}: {h.get(c):,.2f} {D.unit(nm)}<br>"
                       f"백분위 {pct.get(c):.0f}") for c in cols])
        labels.append(lab)
    if len(rows) < 3:
        raise Missing("trade", "히트맵 지표 3개 미만")
    data = [{"type": "heatmap", "z": rows[::-1], "x": [c.strftime("%Y-%m") for c in cols], "y": labels[::-1],
             "text": texts[::-1], "hoverinfo": "text", "zmin": 0, "zmax": 100,
             "colorscale": [[0, "#C62828"], [0.25, "#EF9A9A"], [0.5, "#F5F5F5"], [0.75, "#A5D6A7"], [1, "#2E7D32"]],
             "colorbar": {"title": {"text": "백분위"}, "thickness": 10}, "xgap": 1, "ygap": 1}]
    lay = layout(max(300, 24 * len(rows) + 70), legend=False, xdate=False)
    lay["margin"]["l"] = 150
    lay["xaxis"] = {"type": "category", "tickangle": -45, "nticks": 18}
    return {"data": data, "layout": lay,
            "note": "각 칸 = 그 달의 값이 2010년 이후 분포에서 몇 % 위치인지. 초록일수록 업황에 우호적 "
                    "(재고/출하, 스프레드는 낮을수록 초록). 색이 위아래로 함께 바뀌는 시점이 업황 전환점."}


def c_cycle_clock(D: Data, items: Sequence[Tuple[str, str, str]], src: str, n: int = 24) -> dict:
    data, have = [], 0
    for i, (nm, lab, color) in enumerate(items):
        s = D.opt(nm)
        if s is None:
            continue
        mom = s - s.shift(3)
        j = pd.concat([s, mom], axis=1).dropna().iloc[-n:]
        if len(j) < 6:
            continue
        have += 1
        size = list(np.linspace(4, 13, len(j)))
        data.append({"type": "scatter", "mode": "lines+markers", "x": _y(j.iloc[:, 0]), "y": _y(j.iloc[:, 1]),
                     "name": lab, "line": {"color": color, "width": 1.4},
                     "marker": {"size": size, "color": color},
                     "text": [d.strftime("%Y-%m") for d in j.index],
                     "hovertemplate": "%{text}<br>YoY %{x:.1f}%<br>3개월 변화 %{y:+.1f}%p<extra>" + lab + "</extra>"})
        data.append({"type": "scatter", "mode": "text", "x": [_y(j.iloc[:, 0])[-1]], "y": [_y(j.iloc[:, 1])[-1]],
                     "text": [f"{j.index[-1]:%y.%m}"], "textposition": "top center", "showlegend": False,
                     "textfont": {"color": color, "size": 11}, "hoverinfo": "skip"})
    if not have:
        raise Missing(src, "사이클 시계 지표 없음")
    lay = layout(360, "모멘텀: 3개월 전 대비 YoY 변화 (%p)", xdate=False, zero=True)
    lay["xaxis"] = {"title": {"text": "수준: YoY (%)", "font": {"size": 10}}, "zeroline": True,
                    "zerolinecolor": "#888", "gridcolor": "#eef1f5"}
    lay["annotations"] = [
        {"xref": "paper", "yref": "paper", "x": 0.98, "y": 0.98, "text": "확장", "showarrow": False, "font": {"color": GREEN, "size": 13}},
        {"xref": "paper", "yref": "paper", "x": 0.02, "y": 0.98, "text": "회복", "showarrow": False, "font": {"color": BLUE, "size": 13}},
        {"xref": "paper", "yref": "paper", "x": 0.98, "y": 0.02, "text": "둔화", "showarrow": False, "font": {"color": ORANGE, "size": 13}},
        {"xref": "paper", "yref": "paper", "x": 0.02, "y": 0.02, "text": "수축", "showarrow": False, "font": {"color": RED, "size": 13}}]
    return {"data": data, "layout": lay,
            "note": f"최근 {n}개월 궤적 (점이 클수록 최근). 반시계 방향으로 회복 -> 확장 -> 둔화 -> 수축을 돈다."}


def _mem_pq(D: Data) -> Tuple[pd.Series, pd.Series, pd.Series]:
    v = D.get("수출_메모리_금액", "trade")
    q = D.get("수출_메모리_중량", "trade")
    j = pd.concat([v, q], axis=1).dropna()
    v3, q3 = j.iloc[:, 0].rolling(3).sum(), j.iloc[:, 1].rolling(3).sum()
    return v3, q3, (v3 / q3)


def c_decomp(D: Data, since: str) -> dict:
    v3, q3, p3 = _mem_pq(D)
    dv = 100 * np.log(v3 / v3.shift(12))
    dp = 100 * np.log(p3 / p3.shift(12))
    dq = 100 * np.log(q3 / q3.shift(12))
    dv, dp, dq = (_since(x.dropna(), since) for x in (dv, dp, dq))
    data = [bar(dp, "단가 기여", ORANGE), bar(dq, "물량 기여", SKY), line(dv, "금액 증가율", NAVY, width=2.4)]
    lp, lq = dp.iloc[-1], dq.iloc[-1]
    return {"data": data, "layout": layout(340, "로그 증가율 (%)", zero=True, barmode="relative"),
            "note": f"금액 증가율(3개월 합, 전년비) = 단가 기여 + 물량 기여. 최신 {dv.index[-1]:%Y-%m}: "
                    f"단가 {lp:+.0f}, 물량 {lq:+.0f} -> {'가격' if abs(lp) >= abs(lq) else '물량'} 주도."}


def c_pqv_index(D: Data, since: str) -> dict:
    v3, q3, p3 = _mem_pq(D)
    out = []
    for s, nm, c in [(v3, "금액", NAVY), (q3, "물량(중량)", SKY), (p3, "kg당 단가", ORANGE)]:
        base = s[(s.index >= "2019-01-01") & (s.index <= "2019-12-31")].mean()
        out.append(line(_since(s / base * 100, since).dropna(), nm, c, width=2.0))
    return {"data": out, "layout": layout(330, "2019 평균 = 100"),
            "note": "세 선의 벌어짐으로 금액 변화가 가격 때문인지 물량 때문인지 본다."}


def c_price_band(D: Data, since: str) -> dict:
    p = D.get("수출_메모리_kg당단가(3M)", "trade")
    h = p[p.index >= pd.Timestamp("2012-01-01")]
    q10, q25, q50, q75, q90 = (h.quantile(x) for x in (0.1, 0.25, 0.5, 0.75, 0.9))
    s = _since(p, since)
    xs = _x(s)
    flat = lambda v: pd.Series(v, index=s.index)
    data = [line(flat(q25), "25%", GRAY, width=0, showlegend=False, hoverinfo="skip"),
            line(flat(q75), "25~75% 구간", GRAY, width=0, fill="tonexty", fillcolor="rgba(66,165,245,0.15)",
                 hoverinfo="skip"),
            line(s, "메모리 kg당 단가", NAVY, width=2.4)]
    lay = layout(330, "USD/kg")
    lay["shapes"] = [hline(xs[0], xs[-1], q50, GRAY), hline(xs[0], xs[-1], q10, RED, "dot"),
                     hline(xs[0], xs[-1], q90, GREEN, "dot")]
    pct = _pctile(p, "2012-01-01")
    return {"data": data, "layout": lay,
            "note": f"음영 = 2012년 이후 25~75% 구간, 점선 = 10%(빨강)·90%(초록), 회색 = 중앙값. "
                    f"현재 {s.iloc[-1]:,.0f} USD/kg, 백분위 {pct:.0f}."}


def c_season(D: Data, years: int = 5) -> dict:
    s = D.get("수출_메모리_금액", "trade")
    last_y = s.index[-1].year
    data = []
    for k, y in enumerate(range(last_y - years + 1, last_y + 1)):
        sy = s[s.index.year == y]
        if sy.empty:
            continue
        cur = (y == last_y)
        data.append({"type": "scatter", "mode": "lines+markers", "x": [f"{m}월" for m in sy.index.month],
                     "y": _y(sy), "name": str(y),
                     "line": {"width": 3 if cur else 1.4, "color": NAVY if cur else PALETTE[(k + 1) % len(PALETTE)]},
                     "marker": {"size": 5 if cur else 3},
                     "hovertemplate": "%{y:,.0f}<extra>" + str(y) + "</extra>"})
    lay = layout(330, "백만달러", xdate=False)
    lay["hovermode"] = "x unified"
    lay["xaxis"] = {"type": "category", "categoryorder": "array", "categoryarray": [f"{m}월" for m in range(1, 13)]}
    return {"data": data, "layout": lay, "note": "같은 달끼리 연도별 비교. 굵은 선이 올해."}


def c_composition(D: Data, since: str) -> dict:
    items = [("수출_메모리_금액(3M평균)", "메모리", NAVY), ("수출_프로세서_금액(3M평균)", "프로세서", SKY),
             ("수출_기타IC_금액(3M평균)", "기타 IC", GREEN), ("수출_SSD_금액(3M평균)", "SSD", ORANGE)]
    have = [(D.opt(n), lab, c) for n, lab, c in items if D.opt(n) is not None]
    if len(have) < 2:
        raise Missing("trade", "품목 구성 지표 부족")
    data = []
    for s, lab, c in have:
        data.append(line(_since(s, since), lab, c, width=0.8, stackgroup="one", fillcolor=c))
    mem = D.opt("수출_메모리_금액(3M평균)")
    if mem is not None:
        tot = sum(s for s, _, _ in have)
        data.append(line(_since(mem / tot * 100, since).dropna(), "메모리 비중(우축)", RED, dash="dot", y2=True, width=2))
    return {"data": data, "layout": layout(340, "백만달러 (3M 평균)", y2title="메모리 비중 %"),
            "note": "누적 면적 = 반도체 수출 구성. 점선 = 메모리 비중. 메모리 비중이 오르면 수출이 메모리 가격에 더 민감해진다."}


def c_simple(D: Data, items, src: str, since: str, ytitle: str = "", zero: bool = False,
             y2title: Optional[str] = None, bar_first: bool = False) -> dict:
    data = []
    for i, it in enumerate(items):
        nm, lab = it[0], it[1]
        y2 = len(it) > 2 and it[2]
        s = D.opt(nm)
        if s is None:
            continue
        s = _since(s, since)
        if bar_first and i == 0:
            data.append(bar(s, lab, "#9DB9DD"))
        else:
            data.append(line(s, lab, PALETTE[i % len(PALETTE)], y2=y2))
    if not data:
        raise Missing(src, ", ".join(x[0] for x in items))
    return {"data": data, "layout": layout(320, ytitle, y2title=y2title, zero=zero)}


def c_leadlag(D: Data, lead_nm: str, lead_lab: str, tgt_nm: str, tgt_lab: str, src: str,
              since: str, max_lag: int = 12) -> dict:
    lead = D.opt(lead_nm)
    tgt = D.opt(tgt_nm)
    if lead is None or tgt is None:
        raise Missing(src if lead is None else "trade", f"{lead_nm} / {tgt_nm}")
    cc = xcorr(lead, tgt, max_lag)
    if cc.dropna().empty:
        raise Missing(src, "겹치는 기간 부족")
    k = int(cc.abs().idxmax())
    r = float(cc.loc[k])
    sh = lead.copy()
    sh.index = sh.index + pd.offsets.MonthEnd(k)
    t_s = _since(tgt, since)
    l_s = _since(sh, since)
    data = [line(t_s, tgt_lab, NAVY, width=2.2),
            line(l_s, f"{lead_lab} ({k}개월 앞당김, 우축)", ORANGE, y2=True, width=1.8),
            {"type": "bar", "x": list(cc.index), "y": _y(cc), "xaxis": "x2", "yaxis": "y3", "name": "시차별 상관",
             "marker": {"color": [ORANGE if i == k else "#C9D3E3" for i in cc.index]}, "showlegend": False,
             "hovertemplate": "%{x}개월 선행: r=%{y:.2f}<extra></extra>"}]
    lay = layout(330, tgt_lab, y2title="")
    lay["xaxis"]["domain"] = [0, 0.64]
    lay["yaxis2"]["anchor"] = "x"
    lay["xaxis2"] = {"domain": [0.76, 1], "anchor": "y3", "title": {"text": "선행 개월", "font": {"size": 10}},
                     "dtick": 3}
    lay["yaxis3"] = {"domain": [0, 0.92], "anchor": "x2", "range": [-1, 1], "zeroline": True, "zerolinecolor": "#888"}
    lay["annotations"] = [{"xref": "paper", "yref": "paper", "x": 0.88, "y": 1.0, "text": "시차별 상관계수",
                           "showarrow": False, "font": {"size": 11, "color": "#4d5768"}}]
    lay["margin"]["r"] = 16
    ahead = l_s[l_s.index > t_s.index[-1]] if len(t_s) else l_s.iloc[0:0]
    tail = ""
    if k > 0 and len(ahead):
        d = ahead.iloc[-1] - l_s[l_s.index <= t_s.index[-1]].iloc[-1]
        direction = "상승" if (d > 0) == (r > 0) else "하락"
        tail = f" 앞당긴 선행지표 기준 향후 {len(ahead)}개월 {tgt_lab} 방향: {direction} 쪽."
    return {"data": data, "layout": lay, "k": k, "r": r, "tail": tail,
            "note": f"최대 상관 시차 {k}개월, r = {r:+.2f} (2012년 이후). 주황 선이 오른쪽으로 더 길게 나간 구간이 "
                    f"'미리 보는' 부분.{tail}"}


def c_inv_ship_clock(D: Data, n: int = 36) -> dict:
    inv = D.get("KR_반도체_재고지수YoY", "kosis")
    shp = D.get("KR_반도체_출하지수YoY", "kosis")
    j = pd.concat([inv, shp], axis=1).dropna().iloc[-n:]
    if len(j) < 6:
        raise Missing("kosis", "재고·출하 겹치는 기간 부족")
    lo = float(min(j.min().min(), -10)); hi = float(max(j.max().max(), 10))
    data = [{"type": "scatter", "mode": "lines", "x": [lo, hi], "y": [lo, hi], "name": "출하 = 재고",
             "line": {"color": GRAY, "dash": "dash", "width": 1}, "hoverinfo": "skip"},
            {"type": "scatter", "mode": "lines+markers", "x": _y(j.iloc[:, 0]), "y": _y(j.iloc[:, 1]), "name": "궤적",
             "line": {"color": NAVY, "width": 1.4}, "marker": {"size": list(np.linspace(4, 13, len(j))), "color": NAVY},
             "text": [d.strftime("%Y-%m") for d in j.index],
             "hovertemplate": "%{text}<br>재고 YoY %{x:.1f}%<br>출하 YoY %{y:.1f}%<extra></extra>"},
            {"type": "scatter", "mode": "text", "x": [_y(j.iloc[:, 0])[-1]], "y": [_y(j.iloc[:, 1])[-1]],
             "text": [f"{j.index[-1]:%y.%m}"], "textposition": "top center", "showlegend": False,
             "textfont": {"color": RED, "size": 12}, "hoverinfo": "skip"}]
    lay = layout(360, "출하 YoY (%)", xdate=False, zero=True)
    lay["xaxis"] = {"title": {"text": "재고 YoY (%)", "font": {"size": 10}}, "zeroline": True, "zerolinecolor": "#888"}
    lay["annotations"] = [
        {"xref": "paper", "yref": "paper", "x": 0.02, "y": 0.98, "text": "회복 (출하>재고, 재고 감소)", "showarrow": False,
         "font": {"color": BLUE}},
        {"xref": "paper", "yref": "paper", "x": 0.98, "y": 0.98, "text": "호황 (출하·재고 동반 증가)", "showarrow": False,
         "font": {"color": GREEN}},
        {"xref": "paper", "yref": "paper", "x": 0.98, "y": 0.02, "text": "재고 누적 (출하<재고)", "showarrow": False,
         "font": {"color": ORANGE}},
        {"xref": "paper", "yref": "paper", "x": 0.02, "y": 0.02, "text": "불황 (출하 감소)", "showarrow": False,
         "font": {"color": RED}}]
    return {"data": data, "layout": lay,
            "note": "한국 반도체 재고-출하 순환도. 점선 위쪽이면 출하가 재고보다 빨라 재고가 줄어드는 국면."}


def c_val_band(D: Data, nm: str, lab: str, since: str = "2010-01-01") -> dict:
    s = D.get(nm, "fw")
    h = s[s.index >= pd.Timestamp(since)]
    m, sd = h.mean(), h.std()
    xs = _x(h)
    data = [line(h, lab, NAVY, width=2.2)]
    lay = layout(320, "배")
    lay["shapes"] = [hline(xs[0], xs[-1], m, GRAY, "solid"),
                     hline(xs[0], xs[-1], m + sd, ORANGE), hline(xs[0], xs[-1], m - sd, ORANGE),
                     hline(xs[0], xs[-1], m + 2 * sd, RED, "dot"), hline(xs[0], xs[-1], m - 2 * sd, GREEN, "dot")]
    z = (h.iloc[-1] - m) / sd
    return {"data": data, "layout": lay,
            "note": f"평균 {m:.2f}배(회색), ±1σ(주황), ±2σ(점선). 현재 {h.iloc[-1]:.2f}배 = 평균 대비 {z:+.1f}σ."}


def _pe_chart(D: Data) -> dict:
    sp = c_simple(D, [("삼성전자_fwd_PE", "삼성전자"), ("SK하이닉스_fwd_PE", "SK하이닉스")], "fw", "2013-01-01", "배")
    sp["layout"]["yaxis"]["range"] = [0, 40]
    notes = []
    for nm in ["삼성전자", "SK하이닉스"]:
        s = D.opt(f"{nm}_fwd_PE")
        if s is not None:
            h = s[s.index >= "2013-01-01"]
            notes.append(f"{nm} 현재 {h.iloc[-1]:.2f}배 (2013년 이후 중앙값 {h.median():.1f}배)")
    sp["note"] = ", ".join(notes) + ". 예상이익이 0 근처인 시기에는 P/E 가 비정상적으로 커져 40배에서 잘라 표시."
    return sp


def c_pe_scatter(D: Data, since: str = "2016-01-01") -> dict:
    y_nm = "SK하이닉스_fwd_PE"
    pe = D.get(y_nm, "fw")
    x_nm = next((n for n in ["수출_메모리_kg당단가(3M)YoY", "대만_메모리_월매출합(3M)YoY"] if D.opt(n) is not None), None)
    if x_nm is None:
        raise Missing("trade", "메모리 단가/대만 메모리")
    j = pd.concat([D.get(x_nm), pe], axis=1).dropna()
    j = j[(j.index >= pd.Timestamp(since)) & (j.iloc[:, 1] <= 40)]   # 이익 0 근처 이상치 제외
    if len(j) < 12:
        raise Missing("fw", "겹치는 기간 부족")
    age = list(range(len(j)))
    xl = "메모리 kg당 단가 YoY (%)" if "단가" in x_nm else "대만 메모리 매출 YoY (%)"
    data = [{"type": "scatter", "mode": "markers", "x": _y(j.iloc[:, 0]), "y": _y(j.iloc[:, 1]), "name": "월별",
             "marker": {"size": 7, "color": age, "colorscale": [[0, "#D6E2F2"], [1, NAVY]], "showscale": False},
             "text": [d.strftime("%Y-%m") for d in j.index],
             "hovertemplate": "%{text}<br>x %{x:.1f}%<br>P/E %{y:.2f}배<extra></extra>"},
            {"type": "scatter", "mode": "markers+text", "x": [_y(j.iloc[:, 0])[-1]], "y": [_y(j.iloc[:, 1])[-1]],
             "name": "최신", "marker": {"size": 13, "color": RED}, "text": [f"{j.index[-1]:%y.%m}"],
             "textposition": "top center", "hoverinfo": "skip"}]
    lay = layout(340, "SK하이닉스 fwd P/E (배)", xdate=False, legend=False)
    lay["xaxis"] = {"title": {"text": xl, "font": {"size": 10}}, "zeroline": True, "zerolinecolor": "#888"}
    c = j.iloc[:, 0].corr(j.iloc[:, 1])
    return {"data": data, "layout": lay,
            "note": f"점이 진할수록 최근. 상관 r = {c:+.2f}. 업황(가격)이 좋을수록 P/E 가 낮아지는 '사이클 업종의 역설' 확인용."}


def c_index_q(D: Data, items, src: str, base_q: str = "2019Q4", since: str = "2017-01-01") -> dict:
    data = []
    for i, (nm, lab) in enumerate(items):
        s = D.opt(nm)
        if s is None:
            continue
        b = s[s.index.to_period("Q") == pd.Period(base_q)]
        if b.empty:
            continue
        data.append(line(_since(s / b.iloc[0] * 100, since), lab, PALETTE[i % len(PALETTE)], mode="lines+markers"))
    if not data:
        raise Missing(src, "분기 매출")
    lay = layout(330, f"{base_q} = 100")
    lay["yaxis"]["type"] = "log"
    return {"data": data, "layout": lay, "note": f"분기 매출을 {base_q}=100 으로 맞춘 지수 (로그축)."}


def c_capex(D: Data, since: str = "2017-01-01") -> dict:
    s = D.get("하이퍼스케일러_Capex합", "fmp")
    y = D.opt("하이퍼스케일러_Capex합YoY")
    data = [bar(_since(s, since), "분기 Capex", "#7FA7D9")]
    if y is not None:
        data.append(line(_since(y, since), "YoY (우축)", RED, y2=True, width=2.2, mode="lines+markers"))
    return {"data": data, "layout": layout(330, "십억달러", y2title="YoY %" if y is not None else None),
            "note": f"최신 {s.index[-1]:%Y-%m} 분기 {s.iloc[-1]:,.1f}십억달러"
                    + (f", 전년비 {y.iloc[-1]:+.0f}%." if y is not None else ".")}


def c_tw_heat(D: Data, months: int = 24) -> dict:
    comps = ["TSMC", "Nanya", "Winbond", "MediaTek", "ASE", "HonHai", "Quanta", "Wiwynn"]
    rows, labs, txt = [], [], []
    end = None
    for c in comps:
        s = D.opt(f"대만_{c}_월매출(3M)YoY")
        if s is not None:
            end = s.index.max() if end is None else max(end, s.index.max())
    if end is None:
        raise Missing("taiwan", "대만 개별사")
    cols = pd.date_range(end - pd.offsets.MonthEnd(months - 1), end, freq=pd.offsets.MonthEnd())
    for c in comps:
        s = D.opt(f"대만_{c}_월매출(3M)YoY")
        if s is None:
            continue
        rows.append([None if pd.isna(s.get(d)) else round(float(s.get(d)), 1) for d in cols])
        txt.append([("-" if pd.isna(s.get(d)) else f"{s.get(d):+.0f}") for d in cols])
        labs.append(c)
    data = [{"type": "heatmap", "z": rows[::-1], "y": labs[::-1], "x": [d.strftime("%Y-%m") for d in cols],
             "text": txt[::-1], "texttemplate": "%{text}", "textfont": {"size": 9},
             "colorscale": [[0, "#C62828"], [0.5, "#F5F5F5"], [1, "#2E7D32"]], "zmid": 0,
             "zmin": -60, "zmax": 60, "colorbar": {"title": {"text": "%"}, "thickness": 10}, "xgap": 1, "ygap": 1,
             "hovertemplate": "%{y} %{x}: %{z:+.1f}%<extra></extra>"}]
    lay = layout(max(260, 30 * len(rows) + 70), legend=False, xdate=False)
    lay["margin"]["l"] = 80
    lay["xaxis"] = {"type": "category", "tickangle": -45}
    return {"data": data, "layout": lay, "note": "기업별 월매출 3개월 합 전년비(%). 같은 업종끼리 색이 함께 움직이는지 본다."}


# =============================================================================
# 자동 해석
# =============================================================================
SIGNALS = [
    ("메모리 수출 금액", "수출_메모리_금액(3M)YoY", "%", "pos"),
    ("메모리 kg당 단가", "수출_메모리_kg당단가(3M)YoY", "%", "pos"),
    ("집적회로 수출", "수출_집적회로_금액(3M)YoY", "%", "pos"),
    ("반도체 장비 수입", "수입_반도체장비_금액(3M)YoY", "%", "pos"),
    ("대만 메모리 매출", "대만_메모리_월매출합(3M)YoY", "%", "pos"),
    ("대만 파운드리 매출", "대만_파운드리_월매출합(3M)YoY", "%", "pos"),
    ("대만 AI서버 매출", "대만_AI서버_월매출합(3M)YoY", "%", "pos"),
    ("반도체 출하-재고 갭", "KR_반도체_출하재고갭", "%p", "pos"),
    ("한국 반도체 생산", "KR_반도체_생산지수(3M)YoY", "%", "pos"),
    ("ICT 수출 D램", "KR_ICT수출_D램(3M)YoY", "%", "pos"),
    ("D램 수출물가", "KR_수출물가_D램YoY", "%", "pos"),
    ("미국 반도체 생산", "US_반도체_산업생산YoY", "%", "pos"),
    ("미국 전자 재고/출하", "US_전자제품_재고출하비율", "배", "neg"),
    ("G20 경기선행 6M변화", "CLI_G20_6M변화", "pt", "pos"),
    ("하이퍼스케일러 Capex", "하이퍼스케일러_Capex합YoY", "%", "pos"),
    ("삼성전자 fwd P/E", "삼성전자_fwd_PE", "배", "val"),
    ("SK하이닉스 fwd P/E", "SK하이닉스_fwd_PE", "배", "val"),
    ("SK하이닉스 fwd P/B", "SK하이닉스_fwd_PB", "배", "val"),
]


def _signal(D: Data, label: str, name: str, unit: str, kind: str) -> dict:
    s = D.opt(name)
    if s is None:
        return {"label": label, "missing": True}
    lag = 1 if D.freq(name) == "Q" else 3
    ny = 4 if D.freq(name) == "Q" else 12
    last = float(s.iloc[-1])
    prev = float(s.iloc[-1 - lag]) if len(s) > lag else float("nan")
    yago = float(s.iloc[-1 - ny]) if len(s) > ny else float("nan")
    pct = _pctile(s)
    if kind == "pos":
        state = "good" if last > 0 else "bad"
        trend = (f"{'3개월' if lag == 3 else '1분기'} 전 {_fmt(prev, unit)} -> {'가속' if last > prev else '둔화'}"
                 if not math.isnan(prev) else "")
    elif kind == "neg":
        state = "good" if (not math.isnan(yago) and last < yago) else "bad"
        trend = f"1년 전 {_fmt(yago, unit)}"
    else:
        state = "warn" if pct <= 15 or pct >= 85 else "neutral"
        trend = "2010년 이후 " + ("역사적 저점권" if pct <= 15 else ("역사적 고점권" if pct >= 85 else "중간 구간"))
    return {"label": label, "missing": False, "value": _fmt(last, unit), "date": s.index[-1].strftime("%Y-%m"),
            "pct": pct, "state": state, "trend": trend}


def diagnosis(D: Data, extras: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    try:
        comp, cnt = composite_index(D)
        c3 = comp.rolling(3).mean()
        lvl, chg = comp.iloc[-1], (c3.iloc[-1] - c3.iloc[-4]) if len(c3.dropna()) > 4 else float("nan")
        phase = ("확장" if chg > 0 else "둔화") if lvl >= 0 else ("회복" if chg > 0 else "수축")
        out.append(("종합지수", f"업황 종합지수 {lvl:+.2f} ({_mode_label(COMPOSITE_CFG)}, 장기평균 0, 백분위 {_pctile(comp):.0f}), "
                               f"3개월 평균의 3개월 변화 {chg:+.2f} -> {phase} 국면 ({comp.index[-1]:%Y-%m}, 구성 {int(cnt.iloc[-1])}개)."))
    except Missing:
        pass
    g = D.opt
    a, p, v = g("수출_메모리_금액(3M)YoY"), g("수출_메모리_kg당단가(3M)YoY"), g("수출_메모리_중량(3M)YoY")
    if a is not None and p is not None and v is not None:
        A, P, V = a.iloc[-1], p.iloc[-1], v.iloc[-1]
        if A > 0 and P > 0 and V > 0:
            drv = "가격과 물량이 함께 느는 강한 회복"
        elif A > 0 and P > 0:
            drv = "물량은 줄었지만 가격 상승이 금액을 끌어올리는 가격 주도 국면"
        elif A > 0:
            drv = "가격은 내렸지만 물량으로 금액이 느는 물량 주도 국면"
        elif P < 0 and V < 0:
            drv = "가격·물량이 함께 줄어드는 하강 국면"
        else:
            drv = "가격 하락이 금액 감소를 이끄는 국면" if P < V else "물량 감소가 금액 감소를 이끄는 국면"
        out.append(("메모리 수출", f"금액 {A:+.1f}% = 단가 {P:+.1f}% / 중량 {V:+.1f}% ({a.index[-1]:%Y-%m}): {drv}."))
    grp = {k: g(f"대만_{k}_월매출합(3M)YoY") for k in ["파운드리", "메모리", "팹리스", "후공정", "AI서버"]}
    grp = {k: float(s.iloc[-1]) for k, s in grp.items() if s is not None}
    if grp:
        best = max(grp, key=grp.get)
        neg = [k for k, x in grp.items() if x < 0]
        tail = ("전 업종 성장" if not neg else ("전 업종 역성장 (상대적으로 나은 업종: " + best + ")" if len(neg) == len(grp)
                                          else f"가장 강한 업종 {best}, 역성장 {', '.join(neg)}"))
        out.append(("대만", ", ".join(f"{k} {x:+.0f}%" for k, x in sorted(grp.items(), key=lambda t: -t[1])) + f" -> {tail}."))
    gap = g("KR_반도체_출하재고갭")
    if gap is not None:
        out.append(("한국 사이클", f"출하-재고 갭 {gap.iloc[-1]:+.1f}%p: "
                                  + ("재고 소진(업황 개선)." if gap.iloc[-1] > 0 else "재고 누적(업황 부담).")))
    cli, ch = g("CLI_G20"), g("CLI_G20_6M변화")
    if cli is not None and ch is not None:
        ph = ("확장" if ch.iloc[-1] > 0 else "둔화") if cli.iloc[-1] >= 100 else ("회복" if ch.iloc[-1] > 0 else "수축")
        out.append(("글로벌", f"G20 경기선행 {cli.iloc[-1]:.1f}, 6개월 변화 {ch.iloc[-1]:+.2f} -> {ph} 국면."))
    cap = g("하이퍼스케일러_Capex합YoY")
    if cap is not None:
        out.append(("AI 투자", f"하이퍼스케일러 Capex 전년비 {cap.iloc[-1]:+.0f}% ({cap.index[-1]:%Y-%m})."))
    out.extend(extras)
    for nm in ["삼성전자", "SK하이닉스"]:
        pe, pb = g(f"{nm}_fwd_PE"), g(f"{nm}_fwd_PB")
        if pe is not None:
            t = f"{nm} fwd P/E {pe.iloc[-1]:.2f}배 (백분위 {_pctile(pe):.0f})"
            if pb is not None:
                h = pb[pb.index >= "2010-01-01"]
                t += f", fwd P/B {pb.iloc[-1]:.2f}배 (평균 대비 {(pb.iloc[-1] - h.mean()) / h.std():+.1f}σ)"
            if _pctile(pe) <= 15:
                t += ". P/E 역사적 저점권: 시장이 컨센서스 이익을 정점으로 볼 가능성도 함께 점검"
            out.append(("밸류에이션", t + "."))
    return out


# =============================================================================
# HTML
# =============================================================================
CSS = """
*{box-sizing:border-box} body{margin:0;font-family:'Malgun Gothic','Apple SD Gothic Neo','Noto Sans KR',sans-serif;background:#F4F6FA;color:#1d2433}
header{background:#003876;color:#fff;padding:22px 32px} header h1{margin:0;font-size:24px} header .sub{opacity:.85;font-size:13px;margin-top:6px}
nav{background:#fff;border-bottom:1px solid #dde3ec;padding:8px 32px;position:sticky;top:0;z-index:5;font-size:13px}
nav a{color:#1565C0;text-decoration:none;margin-right:14px;white-space:nowrap}
main{padding:18px 32px 60px;max-width:1560px;margin:0 auto}
section{margin-top:26px} h2{font-size:19px;color:#003876;margin:0 0 4px;border-left:5px solid #1565C0;padding-left:10px}
.desc{color:#5a6475;font-size:13px;margin:0 0 12px 15px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px} .grid.one{grid-template-columns:1fr}
@media(max-width:1050px){.grid{grid-template-columns:1fr}}
.card{background:#fff;border:1px solid #dde3ec;border-radius:8px;padding:12px 14px} .card.wide{grid-column:1 / -1}
.card h3{font-size:14px;margin:0 0 2px} .card .meta{font-size:11px;color:#8a93a5;float:right}
.card .note{font-size:12px;color:#4d5768;margin:4px 0 0;line-height:1.5;border-top:1px dashed #e3e8ef;padding-top:6px}
.missing{padding:22px 16px;color:#a33;font-size:12.5px;background:#fbf3f3;border-radius:6px;line-height:1.6}
.sig{display:grid;grid-template-columns:repeat(auto-fill,minmax(205px,1fr));gap:10px}
.s{background:#fff;border:1px solid #dde3ec;border-left:5px solid #8C8C8C;border-radius:6px;padding:8px 11px}
.s.good{border-left-color:#2E9E5B}.s.bad{border-left-color:#D64545}.s.warn{border-left-color:#F28C28}.s.na{opacity:.5}
.s .l{font-size:12px;color:#5a6475}.s .v{font-size:19px;font-weight:700;margin:2px 0}.s .t{font-size:11.5px;color:#5a6475}
.bar{height:5px;background:#e8ecf3;border-radius:3px;margin-top:5px;position:relative}.bar i{position:absolute;top:-3px;width:3px;height:11px;background:#003876}
.score{display:flex;gap:10px;margin:6px 0 12px}.pill{padding:5px 12px;border-radius:14px;font-size:13px;font-weight:600}
.pill.g{background:#e3f4ea;color:#1f7a45}.pill.b{background:#fbe6e6;color:#a33}.pill.n{background:#eceff4;color:#5a6475}
ul.dx{background:#fff;border:1px solid #dde3ec;border-radius:8px;padding:12px 18px 12px 34px;margin:0;font-size:13.5px;line-height:1.8} ul.dx b{color:#003876}
.mini{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:10px}
.mini .card{padding:8px 10px} .mini h4{font-size:12px;margin:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mini .mv{font-size:11px;color:#5a6475} .mchart{height:120px}
table{border-collapse:collapse;width:100%;background:#fff;font-size:12.5px} th,td{border-bottom:1px solid #e6eaf0;padding:5px 8px;text-align:right}
th{background:#eef2f8;position:sticky;top:0;z-index:1} td.l,th.l{text-align:left}
.pc{display:inline-block;height:8px;background:#42A5F5;border-radius:2px;vertical-align:middle}
.tbl{max-height:560px;overflow:auto;border:1px solid #dde3ec;border-radius:8px}
footer{color:#8a93a5;font-size:12px;text-align:center;padding:20px}
"""

JS = """
window.addEventListener('load', ()=>{
  if(typeof Plotly==='undefined'){document.querySelectorAll('.chart,.mchart').forEach(e=>{e.innerHTML='<div class=missing>Plotly 를 불러오지 못했습니다 (인터넷 연결 필요)</div>'});return;}
  for(const [id,s] of Object.entries(SPECS)){ Plotly.newPlot(id, s.data, s.layout, {displaylogo:false,responsive:true,displayModeBar:false}); }
});
"""


def _reason(log: pd.DataFrame, detail: pd.DataFrame, src: str) -> str:
    msg, st = "", "?"
    if log is not None and len(log) and "source" in log:
        row = log[log["source"] == src]
        if len(row):
            st = str(row["status"].iloc[0])
            m = row["message"].iloc[0]
            msg = "" if pd.isna(m) else str(m)
    if detail is not None and len(detail) and "source" in detail:
        bad = detail[(detail["source"] == src) & (detail["status"] != "ok")]
        if len(bad):
            msg = "; ".join(f"{r['name']}: {r['note']}" for _, r in bad.head(2).iterrows())
    if st == "skip":
        msg = "Control Panel 에서 비활성화됨"
    if st in ("ok", "partial") and not msg:
        msg = "수집은 됐지만 이 차트에 필요한 지표가 없음"
    return f"[{src} : {st}] {msg}"


def build_dashboard(result: Dict[str, pd.DataFrame], out_path, title: str = "반도체 업황 분석 대시보드",
                    since: str = "2016-01-01") -> Path:
    D = Data(result["long"], result["meta"])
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
            body = f'<div id="{cid}" class="chart"></div>'
            note = sp.get("note", "")
            if extra_key and sp.get("k") is not None:
                extras.append(("선행성", f"{extra_key}: 최대 상관 {sp['k']}개월 선행, r={sp['r']:+.2f}.{sp.get('tail', '')}"))
        except Missing as e:
            s_ = e.src or src
            body = (f'<div class="missing"><b>데이터 없음</b> {esc(_reason(log, detail, s_))}<br>'
                    f'해결: {esc(SOURCE_FIX.get(s_, ""))}</div>')
            note = ""
        except Exception as e:  # 차트 하나의 오류가 전체를 막지 않도록
            body = f'<div class="missing"><b>차트 생성 오류</b> {esc(type(e).__name__)}: {esc(str(e))}</div>'
            note = ""
        return (f'<div class="card{" wide" if wide else ""}"><h3>{esc(title_)}</h3>{body}'
                + (f'<p class="note">{esc(note)}</p>' if note else "") + "</div>")

    def section(sid: str, ttl: str, desc: str, cards: List[str], one: bool = False) -> str:
        return (f'<section id="{sid}"><h2>{esc(ttl)}</h2><p class="desc">{esc(desc)}</p>'
                f'<div class="grid{" one" if one else ""}">{"".join(cards)}</div></section>')

    S = []
    # ---- 1. 메모리 수출
    S.append(section("s1", "1. 메모리 수출 심층 분석", "관세청 HS 854232(메모리) 중심. 금액을 가격과 물량으로 나눠 본다.", [
        card("메모리 수출 증가율 분해: 단가 기여 + 물량 기여", lambda: c_decomp(D, since), "trade"),
        card("금액·물량·단가 지수 (2019 = 100)", lambda: c_pqv_index(D, since), "trade"),
        card("메모리 kg당 단가의 역사적 위치", lambda: c_price_band(D, since), "trade"),
        card("연도별 월 수출 비교 (계절성)", lambda: c_season(D), "trade"),
        card("반도체 수출 품목 구성과 메모리 비중", lambda: c_composition(D, since), "trade"),
        card("반도체 장비 수입 (국내 설비투자)", lambda: c_simple(
            D, [("수입_반도체장비_금액(3M평균)", "수입액 3M평균"), ("수입_반도체장비_금액(3M)YoY", "3M YoY (우축)", True)],
            "trade", since, "백만달러", y2title="%", bar_first=True), "trade"),
    ]))
    # ---- 2. 선행성
    S.append(section("s2", "2. 선행지표 검증 (Lead-Lag)", "선행지표를 최적 시차만큼 앞당겨 겹쳐 그림. 오른쪽 막대 = 시차별 상관계수 (주황 = 최대).", [
        card("대만 메모리 매출 -> 한국 메모리 수출", lambda: c_leadlag(
            D, "대만_메모리_월매출합(3M)YoY", "대만 메모리 3M YoY", "수출_메모리_금액(3M)YoY", "한국 메모리 수출 3M YoY",
            "taiwan", since), "taiwan", extra_key="대만 메모리 -> 한국 메모리 수출"),
        card("OECD G20 경기선행(6M 변화) -> 한국 집적회로 수출", lambda: c_leadlag(
            D, "CLI_G20_6M변화", "G20 CLI 6M 변화", "수출_집적회로_금액(3M)YoY", "집적회로 수출 3M YoY",
            "oecd", since), "oecd", extra_key="G20 경기선행 -> 집적회로 수출"),
        card("미국 전자제품 신규주문 -> 한국 집적회로 수출", lambda: c_leadlag(
            D, "US_전자제품_신규주문YoY", "미국 전자 신규주문 YoY", "수출_집적회로_금액(3M)YoY", "집적회로 수출 3M YoY",
            "fred", since), "fred", extra_key="미국 전자 신규주문 -> 집적회로 수출"),
        card("반도체 장비 수입 -> 메모리 단가 (공급 반응)", lambda: c_leadlag(
            D, "수입_반도체장비_금액(3M)YoY", "장비 수입 3M YoY", "수출_메모리_kg당단가(3M)YoY", "메모리 단가 3M YoY",
            "trade", since, max_lag=18), "trade", extra_key="장비 수입 -> 메모리 단가"),
    ]))
    # ---- 3. 대만
    S.append(section("s3", "3. 대만 공급망", "대만 월매출(매월 10일 공시) — 한국 기업 분기 실적보다 먼저 나온다.", [
        card("업종 그룹별 월매출 (3M YoY)", lambda: c_simple(
            D, [(f"대만_{k}_월매출합(3M)YoY", k) for k in ["파운드리", "메모리", "팹리스", "후공정", "AI서버"]],
            "taiwan", since, "%", zero=True), "taiwan"),
        card("기업별 월매출 3M YoY 히트맵 (최근 24개월)", lambda: c_tw_heat(D), "taiwan"),
        card("TSMC 월매출과 3M YoY", lambda: c_simple(
            D, [("대만_TSMC_월매출", "월매출 (NTD 백만)"), ("대만_TSMC_월매출(3M)YoY", "3M YoY (우축)", True)],
            "taiwan", since, "NTD 백만", y2title="%", bar_first=True), "taiwan"),
        card("메모리 vs AI서버 (대만, 3M YoY)", lambda: c_simple(
            D, [("대만_Nanya_월매출(3M)YoY", "Nanya"), ("대만_Winbond_월매출(3M)YoY", "Winbond"),
                ("대만_Quanta_월매출(3M)YoY", "Quanta"), ("대만_Wiwynn_월매출(3M)YoY", "Wiwynn")],
            "taiwan", since, "%", zero=True), "taiwan"),
    ]))
    # ---- 4. 한국 사이클
    S.append(section("s4", "4. 한국 반도체 사이클 (KOSIS 광업제조업동향조사 · ECOS)",
                     "통계청 반도체 생산·출하·재고·가동률(KOSIS), 과기정통부 ICT 수출(KOSIS), 한국은행 수출물가(ECOS).", [
        card("재고-출하 순환도 (최근 36개월 궤적)", lambda: c_inv_ship_clock(D), "kosis"),
        card("출하-재고 갭 (출하 YoY - 재고 YoY)", lambda: {
            "data": [bar(_since(D.get("KR_반도체_출하재고갭", "kosis"), since), "갭")],
            "layout": layout(330, "%p", zero=True), "note": "양수 = 재고 소진(업황 개선), 음수 = 재고 누적."}, "kosis"),
        card("반도체 생산·출하·재고지수 (계절조정, 2020=100)", lambda: c_simple(
            D, [("KR_반도체_생산지수_SA", "생산"), ("KR_반도체_출하지수_SA", "출하"), ("KR_반도체_재고지수_SA", "재고")],
            "kosis", since, "2020=100"), "kosis"),
        card("반도체 가동률지수와 재고/출하 비율", lambda: c_simple(
            D, [("KR_반도체_가동률지수_SA", "가동률지수 (계절조정)"), ("KR_반도체_재고출하비율", "재고/출하 (우축)", True)],
            "kosis", since, "2020=100", y2title="배"), "kosis"),
        card("ICT 수출: D램·메모리 (3M YoY)", lambda: c_simple(
            D, [("KR_ICT수출_D램(3M)YoY", "D램"), ("KR_ICT수출_메모리(3M)YoY", "메모리반도체")], "kosis", since, "%",
            zero=True), "kosis"),
        card("수출물가: D램·플래시 (YoY, 계약통화)", lambda: c_simple(
            D, [("KR_수출물가_D램YoY", "D램"), ("KR_수출물가_플래시메모리YoY", "플래시")], "ecos", since, "%", zero=True), "ecos"),
        card("한국 경기선행·동행 순환변동치, 원/달러", lambda: c_simple(
            D, [("KR_경기선행지수_순환변동치", "선행"), ("KR_경기동행지수_순환변동치", "동행"), ("KR_원달러환율", "원/달러 (우축)", True)],
            "ecos", since, "지수", y2title="원"), "ecos"),
    ]))
    # ---- 5. 미국·글로벌
    S.append(section("s5", "5. 미국 수요와 글로벌 경기", "FRED 미국 산업·주문·금융 여건과 OECD 경기선행지수.", [
        card("경기 사이클 시계: 한국 메모리 수출 vs 대만 메모리 매출", lambda: c_cycle_clock(
            D, [("수출_메모리_금액(3M)YoY", "한국 메모리 수출", NAVY), ("대만_메모리_월매출합(3M)YoY", "대만 메모리", ORANGE)],
            "trade"), "trade"),
        card("OECD 경기선행지수 (100 = 장기추세)", lambda: c_simple(
            D, [("CLI_G20", "G20"), ("CLI_USA", "미국"), ("CLI_KOR", "한국"), ("CLI_CHN", "중국")], "oecd", since,
            "장기평균=100"), "oecd"),
        card("미국 반도체 산업생산 YoY, 가동률", lambda: c_simple(
            D, [("US_반도체_산업생산YoY", "산업생산 YoY"), ("US_반도체_가동률", "가동률 (우축)", True)], "fred", since, "%",
            y2title="%"), "fred"),
        card("미국 전자제품 재고/출하 비율과 신규주문", lambda: c_simple(
            D, [("US_전자제품_재고출하비율", "재고/출하 (배)"), ("US_전자제품_신규주문YoY", "신규주문 YoY (우축)", True)],
            "fred", since, "배", y2title="%"), "fred"),
        card("미국 금리와 장단기 금리차", lambda: c_simple(
            D, [("US_기준금리", "기준금리"), ("US_10년금리", "10년"), ("US_장단기금리차_10Y2Y", "10Y-2Y")], "fred", since,
            "%", zero=True), "fred"),
        card("하이일드 스프레드와 달러지수 YoY", lambda: c_simple(
            D, [("US_하이일드스프레드", "HY 스프레드"), ("US_달러지수_광의YoY", "달러지수 YoY (우축)", True)], "fred",
            since, "%p", y2title="%"), "fred"),
    ]))
    # ---- 6. AI
    S.append(section("s6", "6. AI 투자 수요", "하이퍼스케일러 Capex 와 미국 반도체 기업 분기 매출.", [
        card("하이퍼스케일러 5사 Capex (MSFT·GOOGL·AMZN·META·ORCL)", lambda: c_capex(D), "fmp"),
        card("미국 반도체 기업 분기 매출 지수 (로그축)", lambda: c_index_q(
            D, [("US반도체_매출_NVDA", "NVDA"), ("US반도체_매출_MU", "MU"), ("US반도체_매출_AVGO", "AVGO"),
                ("US반도체_매출_AMD", "AMD")], "fmp"), "fmp"),
    ]))
    # ---- 7. 밸류에이션
    S.append(section("s7", "7. 밸류에이션 (Forward 12M, DataGuide 컨센서스)", "P/B 밴드로 역사적 위치를, 산점도로 업황과 P/E 의 관계를 본다.", [
        card("SK하이닉스 Forward P/B 밴드", lambda: c_val_band(D, "SK하이닉스_fwd_PB", "SK하이닉스 fwd P/B"), "fw"),
        card("삼성전자 Forward P/B 밴드", lambda: c_val_band(D, "삼성전자_fwd_PB", "삼성전자 fwd P/B"), "fw"),
        card("Forward P/E 추이 (0~40배 구간 표시)", lambda: _pe_chart(D), "fw"),
        card("SK하이닉스 P/E vs 메모리 가격 (산점도)", lambda: c_pe_scatter(D), "fw"),
    ]))

    # ---- 0. 종합 (선행성 결과를 해석에 넣기 위해 마지막에 조립)
    sigs = [_signal(D, *x) for x in SIGNALS]
    n_good = sum(1 for x in sigs if not x["missing"] and x["state"] == "good")
    n_bad = sum(1 for x in sigs if not x["missing"] and x["state"] == "bad")
    n_na = sum(1 for x in sigs if x["missing"])
    cards = []
    for x in sigs:
        if x["missing"]:
            cards.append(f'<div class="s na"><div class="l">{esc(x["label"])}</div><div class="v">-</div><div class="t">데이터 없음</div></div>')
        else:
            pct = 0 if math.isnan(x["pct"]) else x["pct"]
            cards.append(f'<div class="s {x["state"]}"><div class="l">{esc(x["label"])}<span style="float:right">{x["date"]}</span></div>'
                         f'<div class="v">{esc(x["value"])}</div><div class="t">{esc(x["trend"])}</div>'
                         f'<div class="bar"><i style="left:{pct:.0f}%"></i></div><div class="t">2010년 이후 백분위 {pct:.0f}</div></div>')
    dx = diagnosis(D, extras)
    dx_html = "".join(f"<li><b>{esc(a)}</b> : {esc(b)}</li>" for a, b in dx) or "<li>해석할 지표가 없습니다.</li>"
    top = (f'<section id="s0"><h2>0. 종합 진단</h2><p class="desc">초록 = 업황 긍정, 빨강 = 부정, 주황 = 밸류에이션 극단. '
           f'막대의 세로선 = 2010년 이후 백분위.</p><div class="score"><span class="pill g">긍정 {n_good}</span>'
           f'<span class="pill b">부정 {n_bad}</span><span class="pill n">데이터 없음 {n_na}</span></div>'
           f'<div class="sig">{"".join(cards)}</div><h2 style="margin-top:16px;font-size:16px">자동 해석</h2>'
           f'<ul class="dx">{dx_html}</ul><div class="grid" style="margin-top:14px">'
           + card("반도체 업황 종합지수 (핵심 지표 표준화 평균)", lambda: c_composite(D, "2012-01-01"), "trade", wide=True)
           + card("종합지수 그룹별 기여 (2020년 이후)", lambda: c_composite_contrib(D), "trade", wide=True)
           + card("지표 히트맵: 최근 36개월, 2010년 이후 백분위", lambda: c_heatmap(D), "trade", wide=True)
           + "</div></section>")

    # ---- 8. 미니 차트 격자
    mini_names = [n for n in sorted(D.s, key=lambda n: (D.cat(n), n))
                  if (n.endswith("(3M)YoY") or n.startswith("CLI_") and not n.endswith("전기차")
                      or "fwd" in n or n.endswith("재고출하비율") or n.endswith("Capex합YoY") or n.endswith("출하재고갭"))]
    minis = []
    for n in mini_names[:60]:
        s = _since(D.s[n].dropna(), "2018-01-01")
        if s.empty:
            continue
        cid = f"m{len(minis)}"
        col = GREEN if (s.iloc[-1] >= 0 or "fwd" in n or n.startswith("CLI_G") and "변화" not in n) else RED
        specs[cid] = {"data": [line(s, n, col, width=1.5)],
                      "layout": {"height": 120, "margin": {"l": 32, "r": 6, "t": 4, "b": 18}, "showlegend": False,
                                 "xaxis": {"type": "date", "tickfont": {"size": 9}, "gridcolor": "#f0f2f6"},
                                 "yaxis": {"tickfont": {"size": 9}, "gridcolor": "#f0f2f6", "zeroline": True,
                                           "zerolinecolor": "#bbb"},
                                 "font": {"family": "Malgun Gothic, sans-serif"}, "hovermode": "x unified",
                                 "plot_bgcolor": "#fff", "paper_bgcolor": "#fff"}}
        minis.append(f'<div class="card"><h4 title="{esc(n)}">{esc(n)}</h4><div class="mv">{s.index[-1]:%Y-%m} '
                     f'{_fmt(float(s.iloc[-1]), D.unit(n))} | 백분위 {_pctile(D.s[n].dropna()):.0f}</div>'
                     f'<div id="{cid}" class="mchart"></div></div>')
    mini_html = (f'<section id="s8"><h2>8. 전체 지표 한눈에 ({len(minis)}개)</h2><p class="desc">증가율·선행·밸류에이션 지표의 '
                 f'2018년 이후 추이. 초록 = 최신값 양수, 빨강 = 음수.</p><div class="mini">{"".join(minis)}</div></section>')

    # ---- 9, 10 표
    rows = []
    for n in sorted(D.s, key=lambda n: (D.cat(n), n)):
        s = D.s[n].dropna()
        if s.empty:
            continue
        ny = 4 if D.freq(n) == "Q" else 12
        yago = s.iloc[-1 - ny] if len(s) > ny else float("nan")
        p = _pctile(s)
        rows.append(f'<tr><td class="l">{esc(D.cat(n))}</td><td class="l">{esc(n)}</td><td class="l">{esc(D.unit(n))}</td>'
                    f'<td>{s.index[-1]:%Y-%m}</td><td>{_fmt(float(s.iloc[-1]))}</td><td>{_fmt(float(yago))}</td>'
                    f'<td><span class="pc" style="width:{0 if math.isnan(p) else p * .6:.0f}px"></span> {"-" if math.isnan(p) else f"{p:.0f}"}</td></tr>')
    snap = ('<section id="s9"><h2>9. 지표 스냅샷</h2><div class="tbl"><table><tr><th class="l">범주</th><th class="l">지표</th>'
            '<th class="l">단위</th><th>최신</th><th>값</th><th>1년 전</th><th>백분위</th></tr>' + "".join(rows) + "</table></div></section>")
    lrows = ""
    if log is not None and len(log):
        for _, r in log.iterrows():
            st = str(r.get("status", ""))
            c = {"ok": "#1f7a45", "partial": "#b86e00"}.get(st, "#a33" if st in ("fail", "empty") else "#5a6475")
            m = r.get("message", "")
            lrows += (f'<tr><td class="l">{esc(str(r.get("source", "")))}</td><td class="l" style="color:{c};font-weight:600">'
                      f'{esc(st)}</td><td>{esc(str(r.get("series", "")))}</td><td class="l">{esc("" if pd.isna(m) else str(m))}</td></tr>')
    logh = ('<section id="s10"><h2>10. 수집 로그</h2><div class="tbl"><table><tr><th class="l">수집원</th><th class="l">상태</th>'
            '<th>지표 수</th><th class="l">메시지</th></tr>' + lrows + "</table></div></section>")

    nav = ("<nav>" + "".join(f'<a href="#{a}">{b}</a>' for a, b in [
        ("s0", "종합"), ("s1", "메모리 수출"), ("s2", "선행성"), ("s3", "대만"), ("s4", "한국 사이클"),
        ("s5", "미국·글로벌"), ("s6", "AI 투자"), ("s7", "밸류에이션"), ("s8", "전체 지표"), ("s9", "스냅샷"),
        ("s10", "로그")]) + "</nav>")
    latest = max((s.dropna().index.max() for s in D.s.values() if len(s.dropna())), default=None)
    head = (f'<header><h1>{esc(title)}</h1><div class="sub">생성 {_dt.datetime.now():%Y-%m-%d %H:%M} | '
            f'데이터 최신 {latest:%Y-%m} | 지표 {len(D.s)}개 | 차트 {len(specs)}개</div></header>' if latest is not None
            else f'<header><h1>{esc(title)}</h1><div class="sub">데이터 없음</div></header>')
    doc = ("<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
           f"<title>{esc(title)}</title><script src='{PLOTLY_CDN}'></script><style>{CSS}</style></head><body>"
           + head + nav + "<main>" + top + "".join(S) + mini_html + snap + logh +
           "</main><footer>semiconductor_dashboard_v3 | 데이터: semiconductor_indicator_builder</footer>"
           "<script>const SPECS = " + json.dumps(specs, ensure_ascii=False) + ";" + JS + "</script></body></html>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def build_dashboard_from_csv(series_csv, meta_csv, log_csv=None, out_path=None, **kw) -> Path:
    """저장된 CSV 로 대시보드만 다시 만들기 (수집 재실행 없이)"""
    long_df = pd.read_csv(series_csv)
    meta = pd.read_csv(meta_csv)
    log, detail = pd.DataFrame(), pd.DataFrame()
    if log_csv and Path(log_csv).exists():
        lg = pd.read_csv(log_csv)
        if "level" in lg:
            log = lg[lg["level"] == "source"].reset_index(drop=True)
            detail = lg[lg["level"] == "detail"].reset_index(drop=True)
    out_path = out_path or Path(series_csv).with_name(Path(series_csv).stem.replace("series", "dashboard") + ".html")
    return build_dashboard({"long": long_df, "meta": meta, "log": log, "log_detail": detail}, out_path, **kw)
