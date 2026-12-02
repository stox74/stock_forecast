# -*- coding: utf-8 -*-
"""
construction_dashboard_v4.py -- 지표상회 '7.건설(+8.건자재_시멘트)' 시트 복제 대시보드 (v4, 2026-12-02)

v4 (2026-12-02)
  - 주택매매거래지수: KB 주간 매매거래활발지수(전국)의 월평균 (kb_market_trend_v1 -> kr_kb_market_trend)
  - 독자 추가: KB 매수우위지수(전국, 월평균)

v3 (2026-12-02)
  - 결과 저장 위치를 OneDrive/INVESTMENT/Index_market/Construction_Industry 로 변경 (폴더 없으면 생성)
      노트북: C:/Users/82108/OneDrive/INVESTMENT/Index_market/Construction_Industry
      다른 PC 는 OneDrive 환경변수(또는 홈/OneDrive) 아래 같은 경로를 자동으로 사용
      OneDrive 를 못 찾으면 스크립트 폴더에 저장. --out 으로 직접 지정 가능

v2 (2026-12-01, 첫 실행 결과 반영)
  - 국내·토목 수주액: 원계열(DT_1G1B002)이 원본과 맞지 않음 (원본에 12월 급증이 없음, 토목은 원본이 20~30% 큼).
    계절조정(DT_1G1B045, KOSIS v11 alias construction_orders_sa)과 대한건설협회 국내건설수주액
    (TX_36505_A000, alias construction_orders_kca)의 모든 시리즈를 후보로 넣고 원본과 가장 잘 맞는 것을 고름
  - 유연탄: KOMIS 시리즈 전부 + FRED PCOALAUUSDM(호주 유연탄) 을 후보로 넣음 (KOMIS 기준은 원본과 1.3~2.9배 차이)
  - 관세청 단가: 수입단가와 수출단가를 모두 후보로 넣음 (에폭시수지 HS 390730 수입단가가 원본의 2.5배)
  - 후보 단위가 원본과 다르면 10의 거듭제곱 단위로 자동 환산 (백만원 <-> 십억원 등)

하는 일
  1) investar DB 에서 수집기들이 쌓은 값을 읽는다
       KOSIS_API_v9          kr_kosis_series_info / kr_kosis_data  (건설수주, 인허가 누계, 미분양, 서비스업생산)
       bok_econ_downloader_v5 bok_economic_indicators              (건자재 생산자물가 12종, M2, 주택담보대출)
       ocis_overseas_orders_v2 kr_ocis_orders / kr_ocis_orders_by_cat (해외건설 수주)
       (있으면) Base_Metal_download_v4  kr_komis_mineral_price     (유연탄)
       (있으면) 한국_수출입_V7          korea_monthly_trade_data  (MMA, 에폭시수지, 이산화티타늄 수입단가)
  2) 지표상회와 같은 방식으로 계산한다 (3개월 평균, YoY, 월별 누계 -> 월값, 생산자물가 2015=100 재기준, 레미콘 스프레드)
  3) 지표상회 원본 값(jipyo_construction_ref_v1.csv, 2010-01 ~ 2022-03)과 겹치는 기간을 비교해 유사도 등급을 매긴다
       후보가 여러 개인 지표(폐기물지수 업종, YoY 계산 방식 등)는 원본과 가장 잘 맞는 후보를 자동으로 고른다
  4) 결과를 HTML 대시보드 1개(외부 라이브러리 없음)와 CSV 2개로 저장한다

사용
  python construction_dashboard_v3.py                  # DATA/config.py 의 investar 접속, OneDrive 결과 폴더에 저장
  python construction_dashboard_v3.py --out D:/reports # 저장 폴더 지정
  python construction_dashboard_v3.py --db-url sqlite:///test.db   # 다른 DB (테스트용)

같은 폴더에 jipyo_construction_ref_v1.csv 가 있어야 한다. DB 에는 읽기만 한다. 코드에 이모지 없음.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REF_CSV = "jipyo_construction_ref_v1.csv"

# v3: 결과 저장 위치 (OneDrive 아래 상대 경로)
OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Construction_Industry"
OUTPUT_DEFAULT = Path(r"C:\Users\82108\OneDrive") / OUTPUT_SUBDIR


def default_out_dir() -> Path:
    """노트북 경로가 있으면 그대로, 없으면 이 PC 의 OneDrive 아래 같은 경로, 그것도 없으면 스크립트 폴더."""
    import os
    if OUTPUT_DEFAULT.parent.parent.parent.exists():          # C:\Users\82108\OneDrive
        return OUTPUT_DEFAULT
    for env in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        root = os.environ.get(env)
        if root and Path(root).exists():
            return Path(root) / OUTPUT_SUBDIR
    home_od = Path.home() / "OneDrive"
    if home_od.exists():
        return home_od / OUTPUT_SUBDIR
    return HERE

# ------------------------------------------------------------------ 지표상회 차트 목록 (시트 순서, ★ = 원본 별표)
GROUPS = [
    ("g1", "대형, 주택, 건자재"),
    ("g2", "시멘트, 레미콘"),
    ("g3", "폐기물"),
    ("g4", "PHC파일, 인조대리석"),
    ("g5", "원목, MDF, PB"),
    ("g6", "페인트, 에폭시수지, 이산화티타늄"),
    ("g7", "독자 추가 지표 (지표상회에 없음)"),
]
CHARTS = [  # (지표상회 시리즈 이름, star, group)
    ("해외_건설수주액(3M평균)", 1, "g1"), ("국내_건설수주액(3M평균)", 1, "g1"), ("국내_건설수주액YoY", 1, "g1"),
    ("주택인허가", 1, "g1"), ("주택미분양", 0, "g1"), ("주택매매거래지수", 1, "g1"),
    ("주택담보대출증가율", 1, "g1"), ("M2(광의의통화)YoY", 0, "g1"), ("토목_수주액(3M평균)", 1, "g1"),
    ("시멘트단가", 0, "g2"), ("시멘트-유연탄_스프레드", 1, "g2"), ("유연탄가격", 0, "g2"),
    ("레미콘-(시멘트,모래)_생산자물가지수", 1, "g2"), ("시멘트_생산량_3M(YoY)", 1, "g2"), ("시멘트_생산량", 0, "g2"),
    ("시멘트_생산자물가지수", 0, "g2"), ("레미콘_생산자물가지수", 0, "g2"), ("모래_생산자물가지수", 0, "g2"),
    ("폐기물지수YoY", 0, "g3"), ("소각처리단가", 1, "g3"), ("매립처리단가", 1, "g3"), ("스팀단가", 1, "g3"),
    ("PHC파일지수", 1, "g4"), ("인조대리석지수", 1, "g4"),
    ("원목_선물가", 1, "g5"), ("MDF(중밀도섬유판)", 0, "g5"), ("PB(파티클보드)", 0, "g5"),
    ("유성페인트_생산자물가지수", 0, "g6"), ("우레탄도료_생산자물가지수", 0, "g6"),
    ("에폭시도료_생산자물가지수", 0, "g6"), ("페인트_에폭시수지", 0, "g6"), ("페인트_이산화티타늄", 0, "g6"),
]
# 차트에는 없지만 원본 데이터 시트에 있는 시리즈 (유사도 표에만 포함)
DATA_ONLY = ["해외_건설수주액", "국내_건설수주액", "토목_수주액", "토목_수주액YoY", "주택담보대출증가율(3M평균)",
             "M2(광의의통화)", "레미콘-(시멘트_모래)", "레미콘단가", "모래단가", "폐기물지수", "PHC파일단가",
             "인조대리석단가", "MMA수입가", "원목_생산자물가지수", "수성페인트_생산자물가지수"]

# 수집할 수 없는 지표와 이유
NOT_AVAILABLE = {
    "시멘트_생산량": "한국시멘트협회 통계 비공개",
    "시멘트_생산량_3M(YoY)": "한국시멘트협회 통계 비공개",
    "시멘트단가": "쌍용C&E 사업보고서 (수동)",
    "레미콘단가": "유진기업 사업보고서 (수동)",
    "모래단가": "쌍용C&E 사업보고서 (수동)",
    "레미콘-(시멘트_모래)": "회사 단가 3종으로 계산 (수동)",
    "소각처리단가": "코엔텍 사업보고서 (수동)",
    "매립처리단가": "코엔텍 사업보고서 (수동)",
    "스팀단가": "코엔텍 사업보고서 (수동)",
    "PHC파일단가": "동양파일 IR (수동)",
    "인조대리석단가": "라이언켐텍 IR (수동)",
    "원목_선물가": "CME 목재선물: 세 수집기 범위 밖 (FRED/yfinance 로 추가 가능)",
}
SOURCE_OF = {}   # name -> 수집 경로 설명 (build 중에 채움)

# 유사도 등급
GRADE_TEXT = {"A": "일치", "B": "근사", "C": "유사", "D": "상이", "-": "비교 불가"}


# ------------------------------------------------------------------ DB
def setup_universal_paths():
    for start in (Path.cwd(), HERE):
        for parent in [start, *start.parents]:
            if (parent / "DATA").exists():
                for p in (str(parent), str(parent / "DATA")):
                    if p not in sys.path:
                        sys.path.insert(0, p)
                return parent
    raise FileNotFoundError("DATA 폴더를 찾지 못했습니다. investment_strategy 아래에서 실행하세요.")


def get_engine(db_url=None):
    from sqlalchemy import create_engine
    if db_url:
        return create_engine(db_url)
    setup_universal_paths()
    import config
    return config.get_engine(config.get_db_info())


def q(engine, sql, **params):
    from sqlalchemy import text
    with engine.connect() as cx:
        return pd.read_sql(text(sql), cx, params=params)


def month_end(idx):
    r = pd.to_datetime(idx) + pd.offsets.MonthEnd(0)
    return r.dt.normalize() if isinstance(r, pd.Series) else r.normalize()


def norm(s):
    return re.sub(r"\s+", "", str(s or ""))


class Loader:
    """테이블이 없거나 비어 있으면 빈 결과를 돌려주고, 무엇이 없었는지 기록한다."""

    def __init__(self, engine):
        self.e = engine
        self.missing = []
        self._kosis = {}

    def _safe(self, label, fn):
        try:
            return fn()
        except Exception as ex:
            self.missing.append(f"{label}: {type(ex).__name__} {str(ex).splitlines()[0][:120]}")
            return None

    # KOSIS: alias 별 긴 표 (series_id, c1, c2, c3, itm, period_end, value)
    def kosis(self, alias):
        if alias not in self._kosis:
            df = self._safe(f"KOSIS {alias}", lambda: q(self.e, """
                SELECT i.series_id, i.c1_name, i.c2_name, i.c3_name, i.itm_name, d.period_end, d.value
                FROM kr_kosis_data d JOIN kr_kosis_series_info i ON d.series_id = i.series_id
                WHERE i.table_alias = :a""", a=alias))
            if df is not None and df.empty:
                self.missing.append(f"KOSIS {alias}: 행 없음")
            if df is not None and not df.empty:
                for c in ("c1_name", "c2_name", "c3_name", "itm_name"):
                    df[c + "_n"] = df[c].map(norm)
                df["period_end"] = month_end(df["period_end"])
            self._kosis[alias] = df
        return self._kosis[alias]

    def kosis_series(self, alias, **cond):
        """cond 예: c1='수주총액', c2='계', itm='불변지수' (공백 무시, 완전 일치)."""
        df = self.kosis(alias)
        if df is None or df.empty:
            return None
        m = pd.Series(True, index=df.index)
        for k, v in cond.items():
            col = ("itm_name" if k == "itm" else f"{k}_name") + "_n"
            m &= df[col] == norm(v)
        sub = df[m]
        if sub.empty:
            return None
        if sub["series_id"].nunique() > 1:      # 남은 분류가 여러 개면 가장 큰 값(합계일 가능성) 선택
            sid = sub.groupby("series_id")["value"].mean().idxmax()
            sub = sub[sub.series_id == sid]
        return sub.set_index("period_end")["value"].astype(float).sort_index()

    def kosis_all(self, alias, contains=None):
        """alias 의 모든 시리즈 {라벨: Series}. contains 가 있으면 분류·항목 이름에 그 글자가 들어간 것만."""
        df = self.kosis(alias)
        if df is None or df.empty:
            return {}
        out = {}
        for sid, g in df.groupby("series_id"):
            r0 = g.iloc[0]
            lab = " > ".join(str(x) for x in (r0.c1_name, r0.c2_name, r0.c3_name, r0.itm_name) if x and str(x) != "None")
            if contains and norm(contains) not in norm(lab):
                continue
            out[f"{alias}: {lab}"] = g.set_index("period_end")["value"].astype(float).sort_index()
        return out

    def fred(self, sid):
        df = self._safe(f"FRED {sid}", lambda: q(
            self.e, "SELECT period_end, value FROM us_fred_data WHERE series_id = :s", s=sid))
        if df is None or df.empty:
            if df is not None:
                self.missing.append(f"FRED {sid}: 행 없음 (FRED 노트북 SERIES 에 추가 필요)")
            return None
        return pd.Series(df.value.astype(float).values, index=month_end(df.period_end)).sort_index()

    def komis_all(self, mineral="유연탄"):
        df = self._safe("KOMIS", lambda: q(self.e, """
            SELECT d.series_id, d.period_end, d.price FROM kr_komis_mineral_price d
            JOIN kr_komis_mineral_price_info i ON d.series_id = i.series_id
            WHERE i.mineral_name = :m""", m=mineral))
        if df is None or df.empty:
            return {}
        out = {}
        for sid, d in df.groupby("series_id"):
            s = pd.Series(d.price.astype(float).values, index=pd.to_datetime(d.period_end))
            out[f"KOMIS {sid}"] = s.resample("ME").mean().dropna()
        return out

    def kb(self, indicator, field, freq="W", region_name="전국"):
        """KB 시장동향 (kr_kb_market_trend). 주간이면 월평균으로 바꿔 돌려준다."""
        df = self._safe(f"KB {indicator}", lambda: q(self.e, """
            SELECT d.period_end, d.value FROM kr_kb_market_trend d
            JOIN kr_kb_market_trend_info i ON d.series_id = i.series_id
            WHERE i.indicator = :ind AND i.field = :fd AND i.freq = :fq AND i.region_name = :rn""",
            ind=indicator, fd=field, fq=freq, rn=region_name))
        if df is None or df.empty:
            if df is not None:
                self.missing.append(f"KB {indicator}/{field}: 행 없음 (kb_market_trend_v1 실행 필요)")
            return None
        s = pd.Series(df.value.astype(float).values, index=pd.to_datetime(df.period_end)).sort_index()
        return s.resample("ME").mean().dropna()

    def bok(self, name):
        df = self._safe(f"BOK {name}", lambda: q(
            self.e, "SELECT Date, Value FROM bok_economic_indicators WHERE Index_Name = :n", n=name))
        if df is None or df.empty:
            if df is not None:
                self.missing.append(f"BOK {name}: 행 없음 (bok_econ_downloader_v5 --only 건설 실행 필요)")
            return None
        return pd.Series(df.Value.astype(float).values, index=month_end(df.Date)).sort_index()

    def ocis(self, sid="MONTH_M"):
        df = self._safe("OCIS", lambda: q(
            self.e, "SELECT period_end, value FROM kr_ocis_orders WHERE series_id = :s", s=sid))
        if df is None or df.empty:
            return None
        return pd.Series(df.value.astype(float).values, index=month_end(df.period_end)).sort_index()

    def ocis_bycat(self):
        return self._safe("OCIS by_cat", lambda: q(
            self.e, "SELECT period_end, cat_type, label, amt, cnt FROM kr_ocis_orders_by_cat"))

    def komis(self, mineral="유연탄"):
        df = self._safe("KOMIS", lambda: q(self.e, """
            SELECT d.series_id, d.period_end, d.price FROM kr_komis_mineral_price d
            JOIN kr_komis_mineral_price_info i ON d.series_id = i.series_id
            WHERE i.mineral_name = :m""", m=mineral))
        if df is None or df.empty:
            return None
        sid = df.groupby("series_id").size().idxmax()     # 가격기준이 여러 개면 데이터가 가장 많은 것
        d = df[df.series_id == sid]
        s = pd.Series(d.price.astype(float).values, index=pd.to_datetime(d.period_end))
        return s.resample("ME").mean().dropna()

    def trade_unit_price(self, hs, side="imp"):
        df = self._safe(f"관세청 V7 {hs}", lambda: q(self.e, """
            SELECT date, indicator, value FROM korea_monthly_trade_data
            WHERE root_hs_code = :h AND indicator IN (:d, :w)""", h=str(hs), d=f"{side}Dlr", w=f"{side}Wgt"))
        if df is None or df.empty:
            if df is not None:
                if side == "imp":
                    self.missing.append(f"관세청 V7 {hs}: 행 없음 (HS_TARGETS 를 V7 수집 목록에 추가 필요)")
            return None
        w = df.pivot_table(index="date", columns="indicator", values="value", aggfunc="last")
        dc, wc = f"{side}Dlr", f"{side}Wgt"
        if not {dc, wc} <= set(w.columns):
            return None
        s = (w[dc] / w[wc].replace(0, np.nan)) * 1000.0      # USD/kg -> USD/톤
        s.index = month_end(s.index)
        return s.dropna().sort_index()


# ------------------------------------------------------------------ 계산 도우미
def avg3(s):
    return s.rolling(3, min_periods=1).mean()


def yoy(s, pct=True):
    s = s.asfreq("ME")
    r = s / s.shift(12) - 1.0
    return (r * 100.0 if pct else r).dropna()


def rebase(s, year=2015):
    base = s[s.index.year == year]
    return s / base.mean() * 100.0 if len(base) >= 6 else None


def cum_to_month(s):
    """월별 누계 -> 월값 (같은 해 전월 누계 차감, 1월은 그대로)."""
    s = s.sort_index()
    out = s.groupby(s.index.year).diff()
    first = s.index.month == 1
    out[first] = s[first]
    return out.dropna()


def compare(ours, ref, kind):
    """겹치는 기간 비교. kind: level(규모 다를 수 있음) | rate(%·비율, 그대로 비교)."""
    if ours is None or ref is None:
        return None
    j = pd.concat([ours.rename("o"), ref.rename("r")], axis=1, join="inner").dropna()
    if len(j) < 12:
        return None
    corr = float(j.o.corr(j.r))
    res = {"n": len(j), "from": j.index.min().strftime("%Y-%m"), "to": j.index.max().strftime("%Y-%m"), "corr": corr}
    if kind == "level":
        ratio = (j.r / j.o.replace(0, np.nan)).dropna()
        scale = float(ratio.median()) if len(ratio) else 1.0
        adj = j.o * scale
        mape = float((adj - j.r).abs().div(j.r.abs().replace(0, np.nan)).mean())
        res.update(scale=scale, err=mape, err_label="MAPE")
        g = ("A" if corr >= 0.995 and mape <= 0.02 else "B" if corr >= 0.97 and mape <= 0.08
             else "C" if corr >= 0.85 else "D")
    else:
        mae = float((j.o - j.r).abs().mean())
        sd = float(j.r.std()) or 1.0
        res.update(scale=1.0, err=mae, err_label="MAE")
        g = ("A" if corr >= 0.98 and mae <= 0.15 * sd else "B" if corr >= 0.9
             else "C" if corr >= 0.7 else "D")
    res["grade"] = g
    return res


def unit_align(s, ref):
    """원본과 10의 거듭제곱 단위만 다르면 맞춘다 (백만원 -> 십억원 등). 그 이상 차이는 그대로 둔다."""
    if s is None or ref is None:
        return s
    j = pd.concat([s, ref], axis=1, join="inner").dropna()
    if len(j) < 12:
        return s
    ratio = float((j.iloc[:, 1] / j.iloc[:, 0].replace(0, np.nan)).abs().median())
    if not np.isfinite(ratio) or ratio <= 0:
        return s
    p = round(np.log10(ratio))
    return s * (10.0 ** p) if p else s


def pick_best(cands, ref, kind):
    """cands: {설명: series}. 원본과 상관이 가장 높은 후보. -> (설명, series, 비교결과, 후보 점수표)"""
    scored = []
    for lab, s in cands.items():
        if s is None or len(s) == 0:
            continue
        c = compare(s, ref, kind)
        scored.append((c["corr"] if c else -2.0, lab, s, c))
    if not scored:
        return None, None, None, []
    scored.sort(key=lambda x: x[0], reverse=True)
    _, lab, s, c = scored[0]
    return lab, s, c, [(l2, round(sc, 3)) for sc, l2, _, _ in scored]


# ------------------------------------------------------------------ 지표상회 시리즈 만들기
def build_all(L: Loader, ref: dict):
    """-> results {name: dict(series, kind, unit, status, path, cmp, note, cands)}"""
    R = {}

    def put(name, s, kind, unit, status, path, note="", cands=None):
        if s is not None:
            s = s.dropna().sort_index()
        c = compare(s, ref.get(name), kind) if s is not None and len(s) else None
        R[name] = dict(series=s if s is not None and len(s) else None, kind=kind, unit=unit,
                       status=status if (s is not None and len(s)) else "미수집",
                       path=path, cmp=c, note=note, cands=cands or [])

    def put_best(name, cands, kind, unit, status, path, note=""):
        lab, s, c, sc = pick_best(cands, ref.get(name), kind)
        put(name, s, kind, unit, status, path + (f" | 선택: {lab}" if lab else " (후보 없음)"), note, sc)

    # ---- 해외건설 (OCIS v2): 억불 -> 천불
    ov = L.ocis("MONTH_M")
    ov_k = ov * 1e5 if ov is not None else None
    put("해외_건설수주액", ov_k, "level", "천불", "수집", "OCIS v2 MONTH_M (억불x100,000)",
        "억불 정수 반올림이라 월 +-2~3억불 오차")
    put("해외_건설수주액(3M평균)", avg3(ov_k) if ov_k is not None else None, "level", "천불", "수집",
        "OCIS v2 MONTH_M 3개월 평균")

    # ---- 국내 건설수주: 원계열 / 계절조정 / 대한건설협회 후보 중 원본과 가장 맞는 것 (v2)
    a = "construction_orders_by_client_work"
    dom_c = {}
    raw = L.kosis_series(a, c1="수주총액", c2="계")
    if raw is not None:
        dom_c["DT_1G1B002 원계열 수주총액"] = raw
    dom_c.update(L.kosis_all("construction_orders_sa"))
    dom_c.update(L.kosis_all("construction_orders_kca"))
    dom_c = {k: unit_align(v, ref.get("국내_건설수주액")) for k, v in dom_c.items()}
    put_best("국내_건설수주액", dom_c, "level", "십억원", "수집", "KOSIS 국내 수주 후보")
    dom_b = R["국내_건설수주액"]["series"]
    put("국내_건설수주액(3M평균)", avg3(dom_b) if dom_b is not None else None, "level", "십억원", "수집",
        R["국내_건설수주액"]["path"] + " | 3개월 평균")
    if dom_b is not None:
        put_best("국내_건설수주액YoY", {"월값 YoY": yoy(dom_b, pct=False), "3개월평균 YoY": yoy(avg3(dom_b), pct=False)},
                 "rate", "비율", "수집", R["국내_건설수주액"]["path"])
    else:
        put("국내_건설수주액YoY", None, "rate", "비율", "수집", "KOSIS 국내 수주")

    civ_c = {}
    for al in (a, "construction_orders_sa", "construction_orders_kca"):
        civ_c.update(L.kosis_all(al, contains="토목"))
    civ_c = {k: unit_align(v, ref.get("토목_수주액")) for k, v in civ_c.items()}
    put_best("토목_수주액", civ_c, "level", "억원", "수집", "KOSIS 토목 수주 후보")
    civ_e = R["토목_수주액"]["series"]
    put("토목_수주액(3M평균)", avg3(civ_e) if civ_e is not None else None, "level", "억원", "수집",
        R["토목_수주액"]["path"] + " | 3개월 평균")
    if civ_e is not None:
        put_best("토목_수주액YoY", {"월값 YoY": yoy(civ_e, pct=False), "3개월평균 YoY": yoy(avg3(civ_e), pct=False)},
                 "rate", "비율", "수집", R["토목_수주액"]["path"])

    # ---- 주택 인허가 (누계 -> 월값), 미분양
    pc = L.kosis_series("housing_permits_by_sector_cum", c1="총계", c2="총계", c3="전국")
    put("주택인허가", cum_to_month(pc) if pc is not None else None, "level", "호", "수집",
        "KOSIS DT_MLTM_1946 총계 x 전국, 월별 누계를 월값으로 변환")
    un = L.kosis_series("unsold_housing_by_size", c1="전국", c2="총합", c3="총합")
    put("주택미분양", un, "level", "호", "수집", "KOSIS DT_MLTM_2080 전국 x 총합")

    # ---- KB 매매거래활발지수 (주간 -> 월평균), 없으면 월간 값
    kbc = {}
    w = L.kb("매매거래활발지수", "매매거래지수", "W")
    if w is not None:
        kbc["KB 주간 매매거래활발지수 월평균"] = w
    m = L.kb("매매거래활발지수", "매매거래지수", "M")
    if m is not None:
        kbc["KB 월간 매매거래활발지수"] = m
    put_best("주택매매거래지수", kbc, "level", "지수", "수집", "KB 데이터허브 maktTrnd (전국)")

    # ---- 한국은행: 주택담보대출, M2
    mort = L.bok("주택담보대출_예금취급기관")
    put("주택담보대출증가율", yoy(mort) if mort is not None else None, "rate", "%", "수집",
        "BOK 151Y005 예금취급기관 주택담보대출 YoY")
    put("주택담보대출증가율(3M평균)", avg3(yoy(mort)) if mort is not None else None, "rate", "%", "수집",
        "위 YoY 의 3개월 평균")
    m2 = L.bok("M2_말잔_원계열")
    put("M2(광의의통화)", m2, "level", "십억원", "수집", "BOK 161Y008 M2 말잔 원계열")
    put("M2(광의의통화)YoY", yoy(m2) if m2 is not None else None, "rate", "%", "수집", "M2 말잔 YoY")

    # ---- 생산자물가 (BOK 2020=100 -> 2015=100 재기준)
    ppi_map = {
        "시멘트_생산자물가지수": "PPI_시멘트", "레미콘_생산자물가지수": "PPI_레미콘", "모래_생산자물가지수": "PPI_모래",
        "PHC파일지수": "PPI_콘크리트파일", "인조대리석지수": "PPI_인조대리석", "원목_생산자물가지수": "PPI_원목",
        "MDF(중밀도섬유판)": "PPI_중밀도섬유판", "PB(파티클보드)": "PPI_파티클보드",
        "유성페인트_생산자물가지수": "PPI_유성페인트", "수성페인트_생산자물가지수": "PPI_수성페인트",
        "우레탄도료_생산자물가지수": "PPI_우레탄도료", "에폭시도료_생산자물가지수": "PPI_에폭시도료",
    }
    ppi = {}
    for jn, bn in ppi_map.items():
        s = L.bok(bn)
        ppi[jn] = rebase(s) if s is not None else None
        put(jn, ppi[jn], "level", "2015=100", "수집", f"BOK 404Y016 {bn} (2020=100 -> 2015=100 재기준)")

    # 레미콘 - (0.5 x 시멘트 + 0.2 x 모래): 지표상회 값에서 역산한 가중치 (2015-01, 2018-12, 2022-03 정확히 일치)
    if all(ppi.get(k) is not None for k in ("레미콘_생산자물가지수", "시멘트_생산자물가지수", "모래_생산자물가지수")):
        sp = ppi["레미콘_생산자물가지수"] - (0.5 * ppi["시멘트_생산자물가지수"] + 0.2 * ppi["모래_생산자물가지수"])
    else:
        sp = None
    put("레미콘-(시멘트,모래)_생산자물가지수", sp, "rate", "지수차", "수집",
        "레미콘PPI - (0.5 x 시멘트PPI + 0.2 x 모래PPI), 2015=100")

    # ---- 다른 수집기: 유연탄 (KOMIS), 수입단가 (관세청 V7)
    coal_c = L.komis_all("유연탄")
    fc = L.fred("PCOALAUUSDM")
    if fc is not None:
        coal_c["FRED PCOALAUUSDM 호주 유연탄"] = fc
    put_best("유연탄가격", coal_c, "level", "USD/톤", "다른 수집기", "유연탄 후보 (KOMIS, FRED)")
    coal = R["유연탄가격"]["series"]
    if coal is not None and ppi.get("시멘트_생산자물가지수") is not None:
        cr = rebase(coal)
        alt = (ppi["시멘트_생산자물가지수"] - cr) if cr is not None else None
    else:
        alt = None
    put("시멘트-유연탄_스프레드", alt, "level", "지수차(2015=100)", "대체",
        "시멘트PPI(2015=100) - 유연탄가격(2015평균=100)",
        "원본은 쌍용 시멘트단가(원/톤) - 유연탄 원가. 단가가 수동이라 생산자물가로 대체 (방향만 비교)")
    for jn, hs in (("MMA수입가", "291614"), ("페인트_에폭시수지", "390730"), ("페인트_이산화티타늄", "282300")):
        tc = {f"HS {hs} 수입단가": L.trade_unit_price(hs, "imp"), f"HS {hs} 수출단가": L.trade_unit_price(hs, "exp")}
        put_best(jn, {k: v for k, v in tc.items() if v is not None}, "level", "USD/톤", "다른 수집기", "관세청 V7")

    # ---- 폐기물지수 (서비스업생산지수 업종 후보 중 원본과 가장 잘 맞는 것)
    sv = "service_production_index_by_industry"
    cands = {}
    for ind in ("수도 하수 및 폐기물 처리 원료 재생업", "폐기물 수집 운반 처리 및 원료 재생업"):
        for itm in ("불변지수", "경상지수"):
            s = L.kosis_series(sv, c1=ind, itm=itm)
            if s is not None:
                cands[f"{ind} / {itm}"] = s
    lab, wst, c, sc = pick_best({k: yoy(v, pct=False) for k, v in cands.items()}, ref.get("폐기물지수YoY"), "rate")
    if lab:
        put("폐기물지수YoY", wst, "rate", "비율", "수집", f"KOSIS DT_1KC2020 | 선택: {lab}", cands=sc)
        put("폐기물지수", cands[lab], "level", "2020=100", "수집", f"KOSIS DT_1KC2020 {lab}",
            "원본은 2015=100 이라 수준은 비율로 맞춰 비교")
    else:
        put("폐기물지수YoY", None, "rate", "비율", "수집", "KOSIS DT_1KC2020")
        put("폐기물지수", None, "level", "2020=100", "수집", "KOSIS DT_1KC2020")

    # ---- 수집 불가
    for jn, why in NOT_AVAILABLE.items():
        R[jn] = dict(series=None, kind="level", unit="", status="수집 불가", path=why, cmp=None, note="", cands=[])
    return R


# ------------------------------------------------------------------ 독자 추가 지표
def build_extras(L: Loader):
    """-> list of dict(title, unit, series: {이름: Series}, note)"""
    out = []
    a = "construction_orders_by_client_work"
    parts = {"주택": L.kosis_series(a, c1="수주총액", c2="주택"),
             "건축(주택 외)": None, "토목": L.kosis_series(a, c1="수주총액", c2="토목")}
    bld = L.kosis_series(a, c1="수주총액", c2="건축")
    if bld is not None and parts["주택"] is not None:
        parts["건축(주택 외)"] = bld - parts["주택"]
    ser = {k: avg3(v / 1000.0) for k, v in parts.items() if v is not None}
    if ser:
        out.append(dict(title="국내 건설수주 공종별 (3개월 평균)", unit="십억원", series=ser,
                        note="KOSIS DT_1G1B002. 주택 수주가 건자재 수요를 1~2년 앞선다"))
    pub = L.kosis_series(a, c1="공공부문", c2="계")
    prv = L.kosis_series(a, c1="민간부문", c2="계")
    ser = {k: avg3(v / 1000.0) for k, v in (("공공", pub), ("민간", prv)) if v is not None}
    if ser:
        out.append(dict(title="국내 건설수주 발주자별 (3개월 평균)", unit="십억원", series=ser, note="KOSIS DT_1G1B002"))

    un_all = L.kosis_series("unsold_housing_by_size", c1="전국", c2="총합", c3="총합")
    un_cap = L.kosis_series("unsold_housing_by_size", c1="수도권", c2="총합", c3="총합")
    if un_all is not None and un_cap is not None:
        out.append(dict(title="미분양 수도권 vs 지방", unit="호",
                        series={"수도권": un_cap, "지방": un_all - un_cap}, note="KOSIS DT_MLTM_2080"))
    comp = L.kosis("unsold_housing_completed")
    if comp is not None and not comp.empty:
        nat = comp[comp.c1_name_n.isin(["전국", "계", "합계", "총계"])]
        base = nat if not nat.empty else comp
        sid = base.groupby("series_id")["value"].mean().idxmax()        # 남은 분류 중 가장 큰 계열 = 합계
        sub = base[base.series_id == sid]
        s = sub.set_index("period_end")["value"].astype(float).sort_index()
        lab = "전국" if not nat.empty else f"가장 큰 분류: {sub.c1_name.iloc[0]}"
        out.append(dict(title=f"준공후 미분양 ({lab})", unit="호", series={"준공후 미분양": s},
                        note="KOSIS DT_MLTM_5328 (KOSIS v10 으로 수집)"))

    pcs = {r: L.kosis_series("housing_permits_by_sector_cum", c1="총계", c2="총계", c3=r) for r in ("서울", "인천", "경기")}
    pall = L.kosis_series("housing_permits_by_sector_cum", c1="총계", c2="총계", c3="전국")
    if pall is not None and all(v is not None for v in pcs.values()):
        cap = sum(pcs.values())
        out.append(dict(title="주택 인허가 수도권 vs 지방 (12개월 합)", unit="호",
                        series={"수도권": cum_to_month(cap).rolling(12).sum(),
                                "지방": cum_to_month(pall - cap).rolling(12).sum()},
                        note="KOSIS DT_MLTM_1946 서울+인천+경기"))

    buy = L.kb("매수우위지수", "매수우위지수", "W")
    if buy is not None:
        out.append(dict(title="KB 매수우위지수 (전국, 월평균)", unit="지수", series={"매수우위지수": buy},
                        note="kb_market_trend_v1. 100 위면 매수자 우위. 매매거래지수보다 먼저 움직이는 경우가 많다"))

    bc = L.ocis_bycat()
    if bc is not None and not bc.empty:
        bc["period_end"] = month_end(bc["period_end"])
        reg = bc[bc.cat_type == "region"].pivot_table(index="period_end", columns="label", values="amt", aggfunc="sum")
        reg = reg.asfreq("ME").fillna(0).rolling(12).sum()
        keep = [c for c in ("중동", "아시아") if c in reg.columns]
        ser = {k: reg[k] for k in keep}
        others = [c for c in reg.columns if c not in keep]
        if others:
            ser["그 외 지역"] = reg[others].sum(axis=1)
        out.append(dict(title="해외건설 수주 지역별 (12개월 합)", unit="억불", series=ser, note="OCIS v2 n0101_2"))
    return out


# ------------------------------------------------------------------ HTML
def ser_points(s, start="2010-01-01"):
    if s is None:
        return []
    s = s.dropna()
    s = s[s.index >= pd.Timestamp(start)]
    return [[d.strftime("%Y-%m"), round(float(v), 4)] for d, v in s.items()]


def build_payload(R, extras, ref, L, run_at):
    charts = []
    for name, star, g in CHARTS:
        r = R.get(name, dict(series=None, status="미수집", path="", cmp=None, note="", unit="", cands=[]))
        c = r["cmp"]
        # 원본과 단위가 다른 수준 지표는 원본을 수집값 기준으로 환산해 겹쳐 그림
        ref_s = ref.get(name)
        if ref_s is not None and c and r["kind"] == "level" and r["series"] is not None:
            ref_s = ref_s / c["scale"]
        series = []   # 원본을 먼저 그려 수집값이 위에 오게 한다
        if ref_s is not None:
            series.append({"name": "지표상회 원본", "role": "ref", "points": ser_points(ref_s)})
        if r["series"] is not None:
            series.append({"name": "수집값", "role": "ours", "points": ser_points(r["series"])})
        charts.append(dict(id=f"c{len(charts)}", title=name, star=star, group=g, unit=r.get("unit", ""),
                           status=r["status"], path=r["path"], note=r.get("note", ""),
                           grade=(c or {}).get("grade", "-"), cmp=c, series=series))
    for ex in extras:
        series = [{"name": k, "role": f"s{i}", "points": ser_points(v)} for i, (k, v) in enumerate(ex["series"].items())]
        charts.append(dict(id=f"c{len(charts)}", title=ex["title"], star=0, group="g7", unit=ex["unit"],
                           status="독자 추가", path=ex["note"], note="", grade="-", cmp=None, series=series))
    table = []
    for name in [c[0] for c in CHARTS] + DATA_ONLY:
        r = R.get(name)
        if r is None:
            continue
        c = r["cmp"] or {}
        table.append(dict(name=name, star=next((s for n, s, _ in CHARTS if n == name), None),
                          status=r["status"], path=r["path"], grade=c.get("grade", "-"),
                          corr=c.get("corr"), err=c.get("err"), err_label=c.get("err_label", ""),
                          scale=c.get("scale"), period=f"{c['from']} ~ {c['to']}" if c else "",
                          cands=r.get("cands", [])))
    return dict(run_at=run_at, groups=GROUPS, charts=charts, table=table, missing=L.missing)


HTML = r"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>지표상회 건설 지표 복제 대시보드</title>
<style>
.viz-root{color-scheme:light;--surface-0:#f6f6f4;--surface-1:#ffffff;--border:#e4e4e0;--grid:#ececea;
 --text-primary:#191919;--text-secondary:#666666;--series-1:#257de0;--series-2:#f47230;--series-3:#00b894;
 --ref:#8a8a8a;--star:#b07a00;--gA:#0a7a28;--gB:#257de0;--gC:#b07a00;--gD:#c0392b;}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;
 --surface-0:#111111;--surface-1:#191919;--border:#2c2c2c;--grid:#262626;--text-primary:#efefef;--text-secondary:#9c9c9c;
 --series-1:#338ced;--series-2:#e76624;--series-3:#00a888;--ref:#8c8c8c;--star:#e0a82e;--gA:#3fbf5f;--gB:#5aa5f5;--gC:#e0a82e;--gD:#eb6263;}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface-0:#111111;--surface-1:#191919;--border:#2c2c2c;--grid:#262626;
 --text-primary:#efefef;--text-secondary:#9c9c9c;--series-1:#338ced;--series-2:#e76624;--series-3:#00a888;--ref:#8c8c8c;
 --star:#e0a82e;--gA:#3fbf5f;--gB:#5aa5f5;--gC:#e0a82e;--gD:#eb6263;}
*{box-sizing:border-box}body{margin:0}
.viz-root{background:var(--surface-0);color:var(--text-primary);font:14px/1.45 -apple-system,"Segoe UI","Malgun Gothic",sans-serif;padding:24px;min-height:100vh}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 10px}
.sub{color:var(--text-secondary);font-size:13px}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:16px 0}
.bar button{border:1px solid var(--border);background:var(--surface-1);color:var(--text-primary);border-radius:6px;padding:5px 12px;cursor:pointer;font:inherit;font-size:13px}
.bar button[aria-pressed="true"]{border-color:var(--series-1);box-shadow:inset 0 0 0 1px var(--series-1)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:14px}
.tile{background:var(--surface-1);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.tile b{display:block;font-size:26px;font-weight:600}.tile span{color:var(--text-secondary);font-size:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:12px}
.card{background:var(--surface-1);border:1px solid var(--border);border-radius:10px;padding:12px 14px 8px;position:relative}
.card h3{font-size:14px;margin:0;display:flex;gap:6px;align-items:baseline}
.card .star{color:var(--star)}
.meta{display:flex;gap:6px;flex-wrap:wrap;margin:6px 0 2px}
.badge{font-size:11px;border:1px solid var(--border);border-radius:4px;padding:1px 6px;color:var(--text-secondary)}
.badge.g{font-weight:600}.badge.gA{color:var(--gA);border-color:var(--gA)}.badge.gB{color:var(--gB);border-color:var(--gB)}
.badge.gC{color:var(--gC);border-color:var(--gC)}.badge.gD{color:var(--gD);border-color:var(--gD)}
.path{color:var(--text-secondary);font-size:11.5px;margin:2px 0 4px;min-height:16px}
.legend{display:flex;gap:12px;font-size:12px;color:var(--text-secondary);margin:2px 0}
.legend i{display:inline-block;width:16px;height:0;border-top:2px solid;vertical-align:middle;margin-right:4px}
.legend i.dash{border-top-style:dashed}
svg{display:block;width:100%;height:190px;overflow:visible}
svg text{fill:var(--text-secondary);font-size:10.5px}
.empty{height:190px;display:flex;align-items:center;justify-content:center;color:var(--text-secondary);font-size:12.5px;text-align:center;border:1px dashed var(--border);border-radius:8px}
.tip{position:fixed;pointer-events:none;background:var(--surface-1);border:1px solid var(--border);border-radius:6px;padding:6px 8px;font-size:12px;box-shadow:0 2px 10px rgba(0,0,0,.15);display:none;z-index:9}
.tip .k{color:var(--text-secondary)}
table{border-collapse:collapse;width:100%;background:var(--surface-1);border:1px solid var(--border);border-radius:10px;font-size:12.5px}
th,td{padding:6px 8px;border-bottom:1px solid var(--grid);text-align:left;vertical-align:top}
th{color:var(--text-secondary);font-weight:500;position:sticky;top:0;background:var(--surface-1)}
td.n{text-align:right;font-variant-numeric:tabular-nums}
.warn{color:var(--text-secondary);font-size:12px;margin-top:8px}
</style></head>
<body><div class="viz-root">
<h1>지표상회 건설(+건자재·시멘트) 지표 복제</h1>
<div class="sub" id="sub"></div>
<div class="tiles" id="tiles"></div>
<div class="bar" id="range">
 <span class="sub">기간</span>
 <button data-r="2010" aria-pressed="false">2010~</button>
 <button data-r="2015" aria-pressed="true">2015~</button>
 <button data-r="5y" aria-pressed="false">최근 5년</button>
 <span class="sub" style="margin-left:12px">회색 점선 = 지표상회 원본 (2022-03 까지, 수집값 단위로 환산)</span>
</div>
<div id="sections"></div>
<h2>유사도 점검표 (지표상회 원본과 겹치는 기간)</h2>
<div class="sub" style="margin-bottom:8px">등급: A 일치 (상관 0.995 이상, 오차 2% 이내) · B 근사 · C 유사 · D 상이. 수준 지표는 원본과 단위·기준연도가 달라 중앙값 비율(배율)로 맞춘 뒤 MAPE 계산</div>
<div style="max-height:560px;overflow:auto"><table id="tbl"></table></div>
<div class="warn" id="missing"></div>
<div class="tip" id="tip"></div>
</div>
<script>
const D = __PAYLOAD__;
const GT = {A:"일치",B:"근사",C:"유사",D:"상이","-":"비교 불가"};
const ROLE = {ours:"var(--series-1)", ref:"var(--ref)", s0:"var(--series-1)", s1:"var(--series-2)", s2:"var(--series-3)"};
let RANGE = "2015";
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const fmt = v => { if (v == null || isNaN(v)) return "-"; const a = Math.abs(v);
  return a >= 1e6 ? (v/1e6).toFixed(2)+"M" : a >= 1e4 ? Math.round(v).toLocaleString() : a >= 100 ? v.toFixed(1) : a >= 1 ? v.toFixed(2) : v.toFixed(3); };

function startOf(){ if (RANGE === "5y"){ let all=[]; D.charts.forEach(c=>c.series.forEach(s=>s.points.length&&all.push(s.points[s.points.length-1][0])));
  const last = all.sort().pop() || "2026-12"; return (parseInt(last.slice(0,4))-5)+last.slice(4); } return RANGE+"-01"; }

function tiles(){
  const ch = D.charts.filter(c => c.group !== "g7");
  const n = ch.length, got = ch.filter(c => c.series.some(s => s.role === "ours")).length;
  const ok = ch.filter(c => c.grade === "A" || c.grade === "B").length;
  const na = ch.filter(c => c.status === "수집 불가").length;
  const st = ch.filter(c => c.star), stGot = st.filter(c => c.series.some(s => s.role === "ours")).length;
  $("#tiles").innerHTML = [[`${got} / ${n}`,"지표상회 차트 중 수집된 차트"],[`${ok}`,"원본과 일치·근사 (A·B)"],
    [`${stGot} / ${st.length}`,"★ 핵심 차트 수집"],[`${na}`,"수집 불가 (협회·회사 자료)"],
    [`${D.charts.length - n}`,"독자 추가 차트"]].map(([b,s])=>`<div class="tile"><b>${b}</b><span>${s}</span></div>`).join("");
}

function chartSVG(c, from){
  const ser = c.series.map(s => ({...s, pts: s.points.filter(p => p[0] >= from)})).filter(s => s.pts.length);
  if (!ser.length) return null;
  const months = [...new Set(ser.flatMap(s => s.pts.map(p => p[0])))].sort();
  const W = 340, H = 190, ml = 46, mr = 8, mt = 8, mb = 22, iw = W-ml-mr, ih = H-mt-mb;
  const vals = ser.flatMap(s => s.pts.map(p => p[1]));
  let lo = Math.min(...vals), hi = Math.max(...vals); if (lo === hi){ lo -= 1; hi += 1; }
  const raw = (hi-lo)/4, mag = Math.pow(10, Math.floor(Math.log10(raw))), f = raw/mag;
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * mag;
  lo = Math.floor(lo/step)*step; hi = Math.ceil(hi/step)*step;
  const xi = m => ml + (months.length === 1 ? iw/2 : months.indexOf(m) * iw/(months.length-1));
  const y = v => mt + ih - (v-lo)/(hi-lo)*ih;
  const ticks = Math.round((hi-lo)/step); let g = "";
  for (let i=0;i<=ticks;i++){ const v = lo + step*i, yy = y(v);
    g += `<line x1="${ml}" x2="${W-mr}" y1="${yy}" y2="${yy}" stroke="var(--grid)" stroke-width="1"/><text x="${ml-6}" y="${yy+3}" text-anchor="end">${fmt(v)}</text>`; }
  if (lo < 0 && hi > 0) g += `<line x1="${ml}" x2="${W-mr}" y1="${y(0)}" y2="${y(0)}" stroke="var(--text-secondary)" stroke-width="1" opacity=".5"/>`;
  const yrs = [...new Set(months.map(m => m.slice(0,4)))]; const every = Math.ceil(yrs.length/6);
  yrs.forEach((yr,i) => { if (i % every) return; const m = months.find(mm => mm.startsWith(yr)); g += `<text x="${xi(m)}" y="${H-6}" text-anchor="middle">${yr}</text>`; });
  let paths = "";
  ser.forEach(s => { let d = "", prev = null;
    s.pts.forEach(p => { const idx = months.indexOf(p[0]); d += (prev !== null && idx === prev+1 ? "L" : "M") + xi(p[0]).toFixed(1) + " " + y(p[1]).toFixed(1); prev = idx; });
    paths += `<path d="${d}" fill="none" stroke="${ROLE[s.role]}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" ${s.role==="ref"?'stroke-dasharray="4 3"':""}/>`; });
  const svg = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(c.title)}">${g}${paths}
    <line class="xh" y1="${mt}" y2="${mt+ih}" stroke="var(--text-secondary)" stroke-width="1" opacity="0"/>
    <g class="dots"></g><rect x="${ml}" y="${mt}" width="${iw}" height="${ih}" fill="transparent"/></svg>`;
  return {svg, months, ser, xi, y, W, ml, iw};
}

function render(){
  const from = startOf();
  document.querySelectorAll("#range button").forEach(b => b.setAttribute("aria-pressed", b.dataset.r === RANGE));
  let html = "";
  D.groups.forEach(([gid, gname]) => {
    const cs = D.charts.filter(c => c.group === gid); if (!cs.length) return;
    html += `<h2>${esc(gname)}</h2><div class="grid">`;
    cs.forEach(c => {
      const gcls = c.grade !== "-" ? `<span class="badge g g${c.grade}">${c.grade} ${GT[c.grade]}${c.cmp?` · r=${c.cmp.corr.toFixed(3)}`:""}</span>` : "";
      const leg = c.series.length > 1 ? `<div class="legend">${[...c.series].sort((a,b)=>(a.role==="ref")-(b.role==="ref")).map(s=>`<span><i class="${s.role==="ref"?"dash":""}" style="border-top-color:${ROLE[s.role]}"></i>${esc(s.name)}</span>`).join("")}</div>` : "";
      html += `<div class="card" data-id="${c.id}"><h3>${c.star?'<span class="star">★</span>':""}${esc(c.title)}<span class="sub" style="font-weight:400">${c.unit?esc(c.unit):""}</span></h3>
        <div class="meta"><span class="badge">${esc(c.status)}</span>${gcls}</div>
        <div class="path">${esc(c.path)}${c.note?" · "+esc(c.note):""}</div>${leg}<div class="plot"></div></div>`; });
    html += "</div>"; });
  $("#sections").innerHTML = html;
  D.charts.forEach(c => {
    const el = document.querySelector(`.card[data-id="${c.id}"] .plot`); const r = chartSVG(c, from);
    if (!r){ el.innerHTML = `<div class="empty">${c.status==="수집 불가" ? "수집 불가<br>"+esc(c.path) : "이 기간에 데이터 없음"}</div>`; return; }
    el.innerHTML = r.svg; hover(el.querySelector("svg"), c, r); });
}

function hover(svg, c, r){
  const tip = $("#tip"), xh = svg.querySelector(".xh"), dots = svg.querySelector(".dots");
  svg.addEventListener("mousemove", ev => {
    const bb = svg.getBoundingClientRect(), x = (ev.clientX - bb.left) * r.W / bb.width;
    const k = Math.max(0, Math.min(r.months.length-1, Math.round((x - r.ml) / r.iw * (r.months.length-1))));
    const m = r.months[k], xx = r.xi(m); xh.setAttribute("x1", xx); xh.setAttribute("x2", xx); xh.setAttribute("opacity", ".5");
    let rows = "", dd = "";
    r.ser.forEach(s => { const p = s.pts.find(p => p[0] === m); if (!p) return;
      dd += `<circle cx="${xx}" cy="${r.y(p[1])}" r="4" fill="${ROLE[s.role]}" stroke="var(--surface-1)" stroke-width="2"/>`;
      rows += `<div><span class="k">${esc(s.name)}</span> ${fmt(p[1])}</div>`; });
    dots.innerHTML = dd; tip.innerHTML = `<b>${m}</b>${rows}`; tip.style.display = "block";
    tip.style.left = Math.min(ev.clientX + 14, innerWidth - 180) + "px"; tip.style.top = (ev.clientY + 12) + "px"; });
  svg.addEventListener("mouseleave", () => { tip.style.display = "none"; xh.setAttribute("opacity", "0"); dots.innerHTML = ""; });
}

function table(){
  const h = `<tr><th>지표상회 시리즈</th><th>상태</th><th>등급</th><th>상관</th><th>오차</th><th>배율</th><th>비교 기간</th><th>수집 경로 / 사유</th></tr>`;
  $("#tbl").innerHTML = h + D.table.map(t => `<tr><td>${t.star?'<span class="star" style="color:var(--star)">★</span> ':""}${esc(t.name)}${t.star===null?' <span class="sub">(데이터만)</span>':""}</td>
    <td>${esc(t.status)}</td><td>${t.grade!=="-"?`<span class="badge g g${t.grade}">${t.grade} ${GT[t.grade]}</span>`:"-"}</td>
    <td class="n">${t.corr==null?"-":t.corr.toFixed(3)}</td><td class="n">${t.err==null?"-":(t.err_label==="MAPE"?(t.err*100).toFixed(1)+"%":fmt(t.err))}</td>
    <td class="n">${t.scale==null?"-":fmt(t.scale)}</td><td>${esc(t.period)}</td>
    <td>${esc(t.path)}${t.cands&&t.cands.length>1?`<div class="sub">후보 상관: ${t.cands.map(c=>esc(c[0])+" "+c[1]).join(" / ")}</div>`:""}</td></tr>`).join("");
}

$("#sub").textContent = `생성 ${D.run_at} · 원천: KOSIS_API_v9, bok_econ_downloader_v5, ocis_overseas_orders_v2 (+ KOMIS, 관세청 V7 있으면 사용) · ★ = 지표상회 원본의 핵심 표시`;
$("#missing").innerHTML = D.missing.length ? "<b>읽지 못한 데이터</b><br>" + D.missing.map(esc).join("<br>") : "";
document.querySelectorAll("#range button").forEach(b => b.onclick = () => { RANGE = b.dataset.r; render(); });
tiles(); render(); table();
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", default=None, help="SQLAlchemy URL (생략하면 DATA/config.py)")
    ap.add_argument("--ref", default=str(HERE / REF_CSV), help="지표상회 원본 값 CSV")
    ap.add_argument("--out", default=None, help="저장 폴더 (기본: OneDrive\\INVESTMENT\\Index_market\\Construction_Industry)")
    args = ap.parse_args()

    refdf = pd.read_csv(args.ref, encoding="utf-8-sig")
    refdf["period_end"] = month_end(refdf["period_end"])
    ref = {n: g.set_index("period_end")["value"].sort_index() for n, g in refdf.groupby("name")}

    L = Loader(get_engine(args.db_url))
    R = build_all(L, ref)
    extras = build_extras(L)
    run_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    payload = build_payload(R, extras, ref, L, run_at)

    out = Path(args.out) if args.out else default_out_dir()
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    html_path = out / f"construction_dashboard_{stamp}.html"
    html_path.write_text(HTML.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False, allow_nan=False)
                                      .replace("</", "<\\/")), encoding="utf-8")
    # CSV: 계산한 시리즈 (긴 표), 유사도 점검표
    rows = []
    for name, r in R.items():
        if r["series"] is not None:
            rows += [(name, d.date(), float(v)) for d, v in r["series"].items()]
    for ex in extras:
        for k, s in ex["series"].items():
            rows += [(f"[추가] {ex['title']} | {k}", d.date(), float(v)) for d, v in s.dropna().items()]
    pd.DataFrame(rows, columns=["name", "period_end", "value"]).to_csv(
        out / f"construction_series_{stamp}.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(payload["table"]).drop(columns=["cands"]).to_csv(
        out / f"construction_similarity_{stamp}.csv", index=False, encoding="utf-8-sig")

    print(f"{'지표상회 시리즈':34s} {'상태':10s} 등급  상관    오차")
    for t in payload["table"]:
        err = "" if t["err"] is None else (f"{t['err']*100:.1f}%" if t["err_label"] == "MAPE" else f"{t['err']:.3f}")
        corr = "" if t["corr"] is None else f"{t['corr']:.3f}"
        print(f"  {t['name']:32s} {t['status']:10s} {t['grade']:3s} {corr:7s} {err}")
    if L.missing:
        print("\n[읽지 못한 데이터]")
        for m in L.missing:
            print("  " + m)
    print(f"\n대시보드: {html_path}")


if __name__ == "__main__":
    main()
