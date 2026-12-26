# -*- coding: utf-8 -*-
"""
paper_indicator_builder_v2.py -- 골판지·제지 업종 지표 생성기 (v2, 2026-12-26)

v2: 폐지_전국평균 대용 후보 첫째로 recycle|골판지|전국 (OpenAPI 15156640 의 전국 값). 폐지 외 품목(철스크랩 등)은
    재활용_{품목}_전국·평균 으로 참고 등록. 수집기 v3 와 함께 씀.

기준: 지표상회 업종지표 12.골판지제지 ('22.5월호, 12-1.골판지제지데이터 시트 21열)
  골판지   : ★원지-폐지 스프레드, ★원지(관세청), ★폐지_전국평균(재활용가능자원 가격조사, 원/kg)
  제지     : ★펄프, 인쇄용지, 특수지(감열지), 백판지(산업용지), 화장지 (관세청 단가) + 펄프 스프레드 (3M lagging)
  수입·생산 : 폐지 수입가·수입량, 펄프 수입량, 골판지원지 생산(제지연합회, KOSIS 또는 수동), 골심지·백판지 수출금액
  더한 것   : 중국 펄프·인쇄용지 선물(SHFE), 권역별 폐지·신문지, 원지-폐지 달러 환산, 전방(온라인쇼핑 거래액·택배업 생산·백화점·신용카드),
             관련주 주가

스프레드 식 (지표상회 값으로 거꾸로 찾음, 오차 0)
  원지-폐지          = 원지(USD/톤) - 폐지_전국평균(원/kg) 같은 달 (지표상회 식 그대로, 단위가 섞임 -> 달러 환산판도 냄)
  인쇄용지-펄프       = 인쇄용지 - 0.95 x 펄프(3개월 전)
  특수지(감열지)-펄프 = 감열지 - 펄프(3개월 전)
  산업용지-폐지,펄프  = 백판지 - (폐지_전국평균(3개월 전) + 0.3 x 펄프(3개월 전))
  화장지-펄프         = 화장지 - 펄프(3개월 전)

관세청 열은 HS 후보를 여럿 두고 지표상회 값과 가장 가까운 것을 고른다 (calib 표에 후보별 오차, cfg HS_CHOICE 로 고정)
펄프·폐지_전국평균은 지표상회 값(~2022-03) + 빈 달은 대용(관세청 4703 수입단가, 재활용가능자원 가격조사 등)을 맞춘 값

원자료 (DB 먼저, 빈 곳만 API)
  관세청   korea_monthly_trade_data (수출입 V7) -> Itemtrade API (_cache/trade4_*.csv)
  가격     gl_paper_price (paper_price_collector_v1: 재활용가능자원 가격조사, SHFE 펄프·인쇄용지 선물, 지표상회 엑셀)
  KOSIS    kr_kosis_series_info / kr_kosis_data (분류 이름으로 찾음): 골판지원지 생산, 온라인쇼핑 거래액, 택배업, 백화점
  ECOS     이름으로 자동 탐색 (수입물가 펄프, 신용카드)
  FRED     us_fred_data -> API/fredgraph: DEXKOUS, DEXCHUS
  주가     FinanceDataReader 월말 종가

★ = 지표상회 12.골판지제지 지표 시트의 핵심 지표
Python 3.9. 코드에 이모지 없음. 키는 DATA/KEYS.py 의 KEYS (ECOS_API_KEY/BOK, CUSTOMS/ODPD, FRED), DB 는 DATA/config.
"""
from __future__ import annotations

import datetime as _dt
import importlib
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None


HERE = Path(__file__).resolve().parent
INDUSTRY = "골판지·제지"
FILE_PREFIX = "paper"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "series_key", "category", "unit", "source", "freq", "description", "star", "grp",
             "jipyo_name", "sort_order"]
MANUAL_CSV = "paper_manual_input_v1.csv"
T_TRADE = "korea_monthly_trade_data"
T_TRADE_C = "kr_customs_trade_country_monthly"
T_TRADE_CI = "kr_customs_trade_country_info"
T_FRED = "us_fred_data"
T_KOMIS_I, T_KOMIS_D = "kr_komis_mineral_price_info", "kr_komis_mineral_price"
T_KOSIS_I, T_KOSIS_D = "kr_kosis_series_info", "kr_kosis_data"
T_PC_I, T_PC_D = "gl_paper_price_info", "gl_paper_price"
ECOS_BASE = "https://ecos.bok.or.kr/api"
CUSTOMS_URL = "http://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"
CUSTOMS_C_URL = "http://apis.data.go.kr/1220000/nitemtrade/getNitemtradeList"
TRADE_STALE_MONTHS = 2
TRADE_COLS = ["exp_usd", "exp_kg", "imp_usd", "imp_kg"]

# =============================================================================
# 0. 지표 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
CATS = ["골판지", "제지", "수입·생산", "전방", "중국·참고"]
# 관세청 열 (HS 후보 중 지표상회 값과 가장 가까운 것): name, [(HS 목록, 측정)], 단위, 범주, star, 설명
CAND_SPECS = [
    ("원지", [(["4805"], "exp_price"), (["480519"], "exp_price"), (["480511", "480512", "480519"], "exp_price"),
              (["480524", "480525"], "exp_price"), (["4804"], "exp_price"), (["4805"], "imp_price")],
     "USD/톤", "골판지", 1, "골판지 원지 수출단가 (HS 4805 골심지·라이너 계열 후보)"),
    ("인쇄용지", [(["480256", "480257"], "exp_price"), (["4802"], "exp_price"), (["481013", "481014", "481019"], "exp_price"),
                (["4810"], "exp_price"), (["480255", "480256", "480257", "480261", "480262"], "exp_price")],
     "USD/톤", "제지", 1, "인쇄용지 수출단가 (비도공 4802.56·57 / 도공 4810.13·14·19 후보)"),
    ("특수지(감열지)", [(["480990"], "exp_price"), (["4809"], "exp_price"), (["481190"], "exp_price"), (["481159"], "exp_price")],
     "USD/톤", "제지", 1, "감열지 수출단가 (HS 4809.90 / 4811.90 후보)"),
    ("백판지(산업용지)", [(["481092"], "exp_price"), (["481091", "481092", "481099"], "exp_price"), (["4810"], "exp_price"),
                    (["481032"], "exp_price")], "USD/톤", "제지", 1, "백판지(다층 도공판지) 수출단가 (HS 4810.92 후보)"),
    ("화장지", [(["4803"], "exp_price"), (["481810"], "exp_price"), (["4818"], "exp_price"), (["4803"], "imp_price")],
     "USD/톤", "제지", 0, "화장지 원지 수출단가 (HS 4803 / 4818.10 후보)"),
    ("폐지수입가", [(["4707"], "imp_price"), (["470710"], "imp_price"), (["470720", "470730", "470790"], "imp_price")],
     "USD/톤", "수입·생산", 1, "폐지 수입단가 (HS 4707, 470710 = 골판지 고지 OCC)"),
    ("폐지수입량", [(["4707"], "imp_wgt_t"), (["470710"], "imp_wgt_t")], "톤", "수입·생산", 1, "폐지 수입 중량 (HS 4707)"),
    ("펄프수입량", [(["4703"], "imp_wgt_t"), (["4701", "4702", "4703", "4704", "4705", "4706"], "imp_wgt_t"),
                (["470321", "470329"], "imp_wgt_t")], "톤", "수입·생산", 1, "펄프 수입 중량 (HS 4703 화학펄프)"),
    ("골판지원지(골심지)_수출금액", [(["480519"], "exp_amt_k"), (["480511", "480512", "480519"], "exp_amt_k"), (["4805"], "exp_amt_k")],
     "천달러", "수입·생산", 1, "골심지 수출금액 (HS 4805.19 후보)"),
    ("백판지_수출금액", [(["481092"], "exp_amt_k"), (["481091", "481092", "481099"], "exp_amt_k"), (["4810"], "exp_amt_k")],
     "천달러", "수입·생산", 1, "백판지 수출금액 (HS 4810.92 후보)"),
]
HS_CHOICE: Dict[str, int] = {}   # 후보 고정: {'원지': 1} (0 부터). 비우면 지표상회 값과 가장 가까운 것
# 지표상회 값 + 대용: name, 대용 후보, 단위, 범주, star, 설명
#   ("trade", [HS], 측정) / ("pc", series_id, 배율) / ("fut_usd", 코드) = 중국 선물 위안 -> 달러(증치세 제외) / ("ecos_name", 표 키워드, 항목 키워드)
PRICE_SPECS = [
    ("펄프", [("trade", ["4703"], "imp_price"), ("trade", ["470329"], "imp_price"), ("trade", ["470321"], "imp_price"),
             ("fut_usd", "SP"), ("ecos_name", ["수입물가지수(품목별)", "수입물가지수"], ["펄프"])],
     "USD/톤", "제지", 1, "펄프 (지표상회 관세청 USD/톤, 대용: HS 4703 수입단가·SHFE 펄프 선물·수입물가 펄프)"),
    ("폐지_전국평균", [("pc", "recycle|골판지|전국", 1.0), ("pc", "recycle|골판지|평균", 1.0), ("pc", "recycle|골판지|수도권", 1.0), ("pcavg", ["recycle|골판지|평균", "recycle|신문지|평균"])],
     "원/kg", "골판지", 1, "폐지 전국 평균 (한국환경공단 재활용가능자원 가격조사, 원/kg)"),
]
# KOSIS (분류 이름으로 찾음): name, 표 ID(None = 전체), {열: 말 목록}, 단위, derive, star, 범주, 설명, 수동 보충 이름
KOSIS_SPECS = [
    ("골판지원지_생산", None, {"c1_name": ["골판지원지", "골판지 원지", "골판지용 원지"], "itm_name": ["생산"]}, "톤", ["yoy"], 1, "수입·생산",
     "골판지원지 생산량 (KOSIS 품목별 생산 또는 한국제지연합회 수동)", "골판지원지_생산"),
    ("온라인쇼핑_거래액", "DT_1KE10041", {}, None, ["yoy", "3m_yoy"], 1, "전방", "온라인쇼핑 총거래액 (골판지 전방, 택배 수요)", None),
    ("택배업_생산지수", "DT_1KC2020", {"c1_name": ["택배"]}, None, ["yoy", "3m_yoy"], 1, "전방", "서비스업생산지수 택배업 (택배물동량 대용)",
     "택배물동량"),
    ("백화점_판매액", "DT_1K41003", {"c1_name": ["백화점"]}, None, ["yoy"], 0, "전방", "업태별 판매액 백화점 (오프라인 유통, 제지 전방)", None),
]
ECOS_NAME_SPECS = [  # name, 표 키워드, 항목 키워드, 단위, derive, star, 범주, 설명, 수동 보충
    ("신용카드_사용액", ["신용카드", "카드 이용", "지급카드"], ["신용카드"], "", ["yoy"], 1, "전방", "신용카드 이용금액 (오프라인 소비)", "신용카드_사용액"),
]
# 스프레드: name, 제품, [(원료, 계수)], 시차, 범주, star  -- 지표상회 값으로 거꾸로 찾음 (오차 0)
SPREAD_SPECS = [
    ("원지-폐지", "원지", [("폐지_전국평균", 1.0)], 0, "골판지", 1),
    ("인쇄용지-펄프", "인쇄용지", [("펄프", 0.95)], 3, "제지", 1),
    ("특수지(감열지)-펄프", "특수지(감열지)", [("펄프", 1.0)], 3, "제지", 1),
    ("산업용지-폐지,펄프", "백판지(산업용지)", [("폐지_전국평균", 1.0), ("펄프", 0.3)], 3, "제지", 1),
    ("화장지-펄프", "화장지", [("펄프", 1.0)], 3, "제지", 0),
]
FUT_REF = [("SP", "중국_펄프선물", "SHFE 표백 침엽수 펄프 선물"), ("OP", "중국_인쇄용지선물", "SHFE 오프셋 인쇄용지 선물")]
MANUAL_SPECS = [  # series, 등록 이름, 단위, 월 변환, derive, star, 범주, 설명
    ("택배물동량", "택배물동량", "백만박스", "sum", ["yoy"], 1, "전방", "택배 물동량 (한국통합물류협회·국토부, 월 또는 연)"),
    ("골판지원지_생산", "골판지원지_생산(수동)", "톤", "sum", ["yoy"], 0, "수입·생산", "한국제지연합회 골판지원지 생산 (KOSIS 에 없을 때)"),
    ("신용카드_사용액", "신용카드_사용액(수동)", "십억원", "sum", ["yoy"], 0, "전방", "여신금융협회 신용카드 승인액 (ECOS 에 없을 때)"),
]
CALIB_MIN_N = 24
CALIB_LAGS = (0, 1)
VAT_CN = 1.13
PRICE_SPECS_STOCK = [  # 등록 이름, 종목코드, 묶음
    ("아세아제지_주가", "002310", "골판지"), ("신대양제지_주가", "016590", "골판지"), ("대양제지_주가", "006580", "골판지"),
    ("태림포장_주가", "011280", "골판지"), ("삼보판지_주가", "023600", "골판지"), ("한솔제지_주가", "213500", "제지"),
    ("무림P&P_주가", "009580", "펄프·제지"), ("무림페이퍼_주가", "009200", "제지"), ("깨끗한나라_주가", "004540", "화장지·백판지"),
    ("한창제지_주가", "009460", "백판지"), ("페이퍼코리아_주가", "001020", "제지"),
]


# =============================================================================
# 1. 공통 유틸 (다른 업종 엔진과 같은 규칙)
# =============================================================================
def _norm(s: Any) -> str:
    return re.sub(r"[\s·ㆍ()\[\]_,]", "", str(s or "")).lower()


def _month_end(ts) -> pd.Timestamp:
    return (pd.Timestamp(ts) + pd.offsets.MonthEnd(0)).normalize()


def _regular(s: pd.Series) -> pd.Series:
    s = s.dropna().sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if s.empty:
        return s
    return s.reindex(pd.date_range(s.index.min(), s.index.max(), freq=pd.offsets.MonthEnd()))


def _yoy(s: pd.Series, n: int = 12) -> pd.Series:
    base = s.shift(n)
    return ((s / base - 1.0) * 100.0).where(base > 0)


def to_month(s: pd.Series, how: str = "mean") -> pd.Series:
    s = s.dropna().sort_index()
    if s.empty:
        return s
    g = s.groupby(s.index.map(_month_end))
    return (g.last() if how == "last" else (g.sum() if how == "sum" else g.mean())).sort_index()


def derive_series(name: str, s: pd.Series, how: str) -> Tuple[str, pd.Series, str]:
    if how == "yoy":
        return f"{name}YoY", _yoy(s), "%"
    if how == "mom":
        return f"{name}MoM", _yoy(s, 1), "%"
    if how == "3m":
        return f"{name}(3M평균)", s.rolling(3).mean(), ""
    if how == "3m_yoy":
        return f"{name}(3M)YoY", _yoy(s.rolling(3).sum()), "%"
    if how == "12m":
        return f"{name}(12M합)", s.rolling(12).sum(), ""
    if how == "diff12":
        return f"{name}_전년차", s.diff(12), "%p"
    raise ValueError(f"알 수 없는 파생 방식: {how}")


class SeriesRegistry:
    """수집된 시계열과 메타(레시피 키 포함)를 모으고 파생지표를 붙인다 (운송 엔진과 같은 구조)."""

    def __init__(self, start: Optional[str] = None):
        self.start = pd.Timestamp(start) if start else None
        self._s: Dict[str, pd.Series] = {}
        self._meta: Dict[str, dict] = {}
        self._order = 0

    def add(self, name: str, s: Optional[pd.Series], recipe: str, category: str, unit: str, source: str,
            derive: Sequence[str] = (), description: str = "", star: int = 0, derive_star: Sequence[str] = ("yoy",)) -> int:
        if s is None or len(s.dropna()) == 0:
            return 0
        s = s.copy().astype(float)
        s.index = pd.DatetimeIndex(s.index).map(_month_end)
        s = _regular(s)
        out = [(name, s, unit, recipe, None)]
        for how in derive:
            dn, ds, du = derive_series(name, s, how)
            out.append((dn, ds, du or unit, f"{recipe}|{how}", how))
        n = 0
        for nm, ser, un, key, how in out:
            ser = ser.replace([np.inf, -np.inf], np.nan).dropna()
            if self.start is not None:
                ser = ser[ser.index >= self.start]
            if ser.empty:
                continue
            self._order += 1
            self._s[nm] = ser
            self._meta[nm] = {"name": nm, "series_key": key, "category": category, "unit": un, "source": source,
                              "freq": "M", "description": description, "grp": category,
                              "star": int(star if how is None else (star and how in derive_star)),
                              "jipyo_name": None, "sort_order": self._order}
            n += 1
        return n

    def get(self, name: str) -> Optional[pd.Series]:
        return self._s.get(name)

    def long_df(self) -> pd.DataFrame:
        if not self._s:
            return pd.DataFrame(columns=LONG_COLS)
        df = pd.concat([pd.DataFrame({"name": k, "period_end": v.index, "value": v.values}) for k, v in self._s.items()],
                       ignore_index=True)
        return df.sort_values(["name", "period_end"]).reset_index(drop=True)

    def meta_df(self) -> pd.DataFrame:
        return pd.DataFrame(list(self._meta.values()), columns=META_COLS)


def _http_get(url: str, params: Optional[dict] = None, timeout: int = 40, retries: int = 2):
    if requests is None:
        raise ImportError("requests 패키지가 필요합니다")
    last = None
    for k in range(retries + 1):
        try:
            r = requests.get(url, params=params, timeout=timeout,
                             headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            r.raise_for_status()
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (k + 1))
    raise last  # type: ignore


def last_month() -> str:
    # 지난달. (today - MonthBegin(1) 은 1일이 아니면 이번 달 1일이 되어 이번 달이 섞임)
    return (pd.Timestamp.today().normalize().replace(day=1) - pd.offsets.MonthBegin(1)).strftime("%Y-%m")


def find_module(prefix: str, dirs: Sequence[Path]) -> Optional[str]:
    """dirs 에서 prefix + 숫자 .py 중 가장 높은 버전 모듈을 찾아 sys.path 에 넣고 모듈 이름을 돌려준다."""
    best = None
    for d in dirs:
        if not d or not Path(d).exists():
            continue
        for p in Path(d).glob(f"{prefix}*.py"):
            m = re.match(rf"^{re.escape(prefix)}(\d+)$", p.stem)
            if m and (best is None or int(m.group(1)) > best[0]):
                best = (int(m.group(1)), p)
    if best is None:
        return None
    if str(best[1].parent) not in sys.path:
        sys.path.insert(0, str(best[1].parent))
    return best[1].stem


def _sibling_dirs() -> List[Path]:
    out = [HERE, Path.cwd()]
    for sub in ("1_Cosmetic", "1_Cosmetics", "Retail", "5_Retail", "2_Air_Tourism", "6_Transport",
                "6_Shipment_and_Transpotation", "7_Auto", "8_Steel", "9_Nonferrous"):
        out.append(HERE.parent / sub)
    return out


def _cache_dir(cfg: dict) -> Path:
    p = Path(cfg.get("CACHE_DIR") or (HERE / "_cache"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def splice_fill(primary: Optional[pd.Series], fill: Optional[pd.Series]) -> Optional[pd.Series]:
    """primary 가 없는 달만 fill 로 채운다 (같은 지표의 다른 출처)."""
    if primary is None or primary.dropna().empty:
        return fill
    if fill is None or fill.dropna().empty:
        return primary
    out = pd.concat([fill[~fill.index.isin(primary.index)], primary]).sort_index()
    return out[~out.index.duplicated(keep="last")]



def _ser(df: pd.DataFrame, date_col: str, val_col: str) -> pd.Series:
    s = pd.Series(pd.to_numeric(df[val_col], errors="coerce").values,
                  index=pd.to_datetime(df[date_col]).map(_month_end))
    return s.dropna().sort_index()


def _flow_key(name: Any) -> Optional[str]:
    """expDlr, exp_dlr, export_usd, impWgt ... -> exp_usd / exp_kg / imp_usd / imp_kg"""
    t = re.sub(r"[^a-z]", "", str(name).lower())
    if "yoy" in t or "bal" in t:
        return None
    side = "exp" if t.startswith("exp") or "export" in t else ("imp" if t.startswith("imp") or "import" in t else None)
    if side is None:
        return None
    if any(k in t for k in ("wgt", "weight", "kg", "ton")):
        return f"{side}_kg"
    if any(k in t for k in ("dlr", "usd", "amt", "val", "dollar")):
        return f"{side}_usd"
    return None


def _ym_index(v: pd.Series) -> pd.Series:
    return pd.to_datetime(v.astype(str).str.replace(".", "-", regex=False).str[:7] + "-01",
                          errors="coerce").map(lambda x: _month_end(x) if pd.notna(x) else x)




# =============================================================================
# 2. 원자료 접근
# =============================================================================
class Raw:
    def __init__(self, engine, cfg: dict, log: List[dict]):
        self.e = engine
        self.cfg = cfg
        self.log = log
        self._tables: Optional[set] = None
        self.start_fetch = (pd.Timestamp(cfg.get("START", "2010-01")) - pd.DateOffset(years=2)).strftime("%Y-%m")
        self.end_fetch = cfg.get("END") or last_month()
        self._manual: Optional[pd.DataFrame] = None
        self._fred_cols: Optional[Tuple[str, str, str]] = None
        self._trade_cols: Optional[dict] = None
        self._trade_mem: Dict[str, Tuple[pd.DataFrame, str]] = {}
        self._komis: Optional[pd.DataFrame] = None
        self._komis_val: Optional[str] = None


    def q(self, sql: str, **p) -> pd.DataFrame:
        from sqlalchemy import text
        with self.e.connect() as cx:
            return pd.read_sql(text(sql), cx, params=p)

    def has(self, t: str) -> bool:
        if self._tables is None:
            from sqlalchemy import inspect
            self._tables = set(inspect(self.e).get_table_names())
        return t in self._tables

    def cols(self, t: str) -> List[str]:
        from sqlalchemy import inspect
        return [c["name"] for c in inspect(self.e).get_columns(t)]

    def note(self, src: str, name: str, status: str, note: str = "") -> None:
        self.log.append({"source": src, "name": name, "status": status, "note": str(note)[:300]})

    def can_write(self) -> bool:
        return bool(self.cfg.get("WRITE_RAW_BACK", True)) and not self.cfg.get("DRY_RUN", False)

    def api_on(self, k: str) -> bool:
        return bool(self.cfg.get("API_FILL", {}).get(k, True))


    # ---------------------------------------------------------------- 관세청 품목별 (DB -> API)
    def _trade_db(self, hs: str) -> pd.DataFrame:
        if not self.has(T_TRADE):
            return pd.DataFrame(columns=TRADE_COLS)
        if self._trade_cols is None:
            cs = {c.lower(): c for c in self.cols(T_TRADE)}
            self._trade_cols = {"date": cs.get("date") or cs.get("period_end"), "hs": cs.get("root_hs_code") or cs.get("hs_code"),
                                "ind": cs.get("indicator"), "val": cs.get("value")}
        c = self._trade_cols
        if not all(c.values()):
            return pd.DataFrame(columns=TRADE_COLS)
        d = self.q(f"SELECT {c['date']} AS d, {c['ind']} AS i, {c['val']} AS v FROM {T_TRADE} "
                   f"WHERE {c['hs']} = :h AND {c['ind']} IN ('expDlr', 'expWgt', 'impDlr', 'impWgt')", h=str(hs))
        if d.empty:
            return pd.DataFrame(columns=TRADE_COLS)
        d["d"] = _ym_index(d["d"])
        d["k"] = d["i"].map(_flow_key)
        w = d.dropna(subset=["d", "k"]).pivot_table(index="d", columns="k", values="v", aggfunc="last")
        return w.reindex(columns=TRADE_COLS).sort_index()

    def _customs_api(self, url: str, params: dict, start: str, end: str, skip_total: bool = True) -> pd.DataFrame:
        key = self.cfg.get("CUSTOMS_KEY")
        if not key:
            raise RuntimeError("관세청 키(CUSTOMS/ODPD) 없음")
        rows = []
        s = pd.Timestamp(start + "-01")
        e = pd.Timestamp(end + "-01")
        while s <= e:
            ee = min(s + pd.DateOffset(months=11), e)
            r = _http_get(url, dict(params, serviceKey=key, strtYymm=s.strftime("%Y%m"), endYymm=ee.strftime("%Y%m"),
                                    numOfRows=1000))
            root = ET.fromstring(r.content)
            code = root.findtext(".//resultCode")
            if code not in (None, "00", "0", "000"):
                raise RuntimeError(f"관세청 오류 {code} {root.findtext('.//resultMsg')}")
            for it in root.iter("item"):
                y = (it.findtext("year") or "").strip()
                if not re.match(r"^\d{4}\.\d{2}$", y):
                    continue
                rows.append({"d": _month_end(pd.Timestamp(y.replace(".", "-") + "-01")),
                             **{k: pd.to_numeric(it.findtext(f), errors="coerce")
                                for k, f in (("exp_usd", "expDlr"), ("exp_kg", "expWgt"), ("imp_usd", "impDlr"),
                                             ("imp_kg", "impWgt"))}})
            s = ee + pd.DateOffset(months=1)
            time.sleep(0.2)
        if not rows:
            return pd.DataFrame(columns=TRADE_COLS)
        return pd.DataFrame(rows).groupby("d")[TRADE_COLS].sum(min_count=1).sort_index()

    def _cached_fill(self, db: pd.DataFrame, src: str, cache_name: str, fetch) -> Tuple[pd.DataFrame, str]:
        """DB 가 비었거나 뒤처지면 API 로 받은 캐시(최근 7일 이내면 재사용)로 빈 달만 채운다."""
        lastm = _month_end(pd.Timestamp(self.end_fetch + "-01"))
        need_from = None
        if db.empty:
            need_from = pd.Timestamp(self.start_fetch + "-01")
        elif db.index.max() < lastm - pd.offsets.MonthEnd(int(self.cfg.get("TRADE_STALE_MONTHS", TRADE_STALE_MONTHS))):
            need_from = db.index.max() - pd.offsets.MonthEnd(2)
        if need_from is None or not self.api_on("customs"):
            return db, src or "없음"
        cache = _cache_dir(self.cfg) / f"{cache_name}.csv"
        meta_p = _cache_dir(self.cfg) / "trade_cache_meta.json"
        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
        except Exception:  # noqa: BLE001
            meta = {}
        ca = pd.DataFrame(columns=TRADE_COLS)
        if cache.exists():
            try:
                ca = pd.read_csv(cache, index_col=0, parse_dates=True).reindex(columns=TRADE_COLS)
            except Exception:  # noqa: BLE001
                pass
        mh = meta.get(cache_name, {})
        covered = len(ca) and mh.get("from") and pd.Timestamp(mh["from"] + "-01") <= need_from
        fresh = covered and mh.get("fetched") and \
            (pd.Timestamp.today() - pd.Timestamp(mh["fetched"])).days < int(self.cfg.get("TRADE_REFRESH_DAYS", 7))
        if not fresh:
            fetch_from = max(need_from, ca.index.max() - pd.offsets.MonthEnd(2)) if covered else need_from
            try:
                api = fetch(fetch_from.strftime("%Y-%m"), lastm.strftime("%Y-%m"))
                ca = pd.concat([ca, api]) if len(ca) else api
                ca = ca[~ca.index.duplicated(keep="last")].sort_index()
                ca.to_csv(cache)
                meta[cache_name] = {"from": (mh.get("from") if covered else need_from.strftime("%Y-%m")),
                                    "fetched": pd.Timestamp.today().strftime("%Y-%m-%d")}
                meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
            except Exception as ex:  # noqa: BLE001
                self.note("customs", cache_name, "fail", f"API 보충 실패: {type(ex).__name__}: {ex}")
        if ca.empty:
            return db, src or "없음"
        out = pd.concat([ca[~ca.index.isin(db.index)], db]).sort_index() if len(db) else ca
        return out, (src + " + " if src else "") + f"관세청 API {ca.index.min():%Y-%m}~ (캐시)"

    def trade(self, hs: str) -> Tuple[pd.DataFrame, str]:
        """월별 수출입 금액(USD)·중량(kg). DB 먼저, 빈 달만 API (캐시)."""
        hs = str(self.cfg.get("TRADE_HS_OVERRIDE", {}).get(hs, hs))
        if hs in self._trade_mem:
            return self._trade_mem[hs]
        db = self._trade_db(hs)
        out = self._cached_fill(db, f"DB {T_TRADE}" if len(db) else "", f"trade4_{hs}",
                                lambda a, b: self._customs_api(CUSTOMS_URL, {"hsSgn": hs}, a, b))
        self._trade_mem[hs] = out
        return out

    # ---------------------------------------------------------------- 관세청 국가별 (DB -> API)
    def _trade_country_db(self, hs: str, cnty: str) -> pd.DataFrame:
        empty = pd.DataFrame(columns=TRADE_COLS)
        if not self.has(T_TRADE_C):
            return empty
        try:
            dc = {c.lower(): c for c in self.cols(T_TRADE_C)}
            pick = lambda cs, keys: next((cs[k] for k in cs if any(x in k for x in keys)), None)
            date_c = dc.get("period_end") or dc.get("date") or pick(dc, ("yymm", "ym"))
            if pick(dc, ("hs",)) and pick(dc, ("cnty", "country")):      # 값 표에 HS·국가가 바로 있음
                hs_c, cn_c = pick(dc, ("hs",)), pick(dc, ("cnty_cd", "cntycd", "country_code", "cnty", "country"))
                d = self.q(f"SELECT * FROM {T_TRADE_C} WHERE {hs_c} = :h AND {cn_c} = :c", h=hs, c=cnty)
            elif "series_id" in dc and self.has(T_TRADE_CI):              # 설명표와 이어 붙임
                ic = {c.lower(): c for c in self.cols(T_TRADE_CI)}
                hs_c, cn_c = pick(ic, ("hs",)), pick(ic, ("cnty_cd", "cntycd", "country_code", "cnty", "country"))
                if not (hs_c and cn_c):
                    return empty
                info = self.q(f"SELECT * FROM {T_TRADE_CI} WHERE {hs_c} = :h AND {cn_c} = :c", h=hs, c=cnty)
                if info.empty:
                    return empty
                d = self.q(f"SELECT * FROM {T_TRADE_C} WHERE series_id IN ("
                           + ", ".join(f":s{i}" for i in range(len(info))) + ")",
                           **{f"s{i}": v for i, v in enumerate(info["series_id"])})
                d = d.merge(info, on="series_id", how="left", suffixes=("", "_info"))
            else:
                return empty
            if d.empty:
                return empty
            d["_d"] = _ym_index(d[date_c]) if date_c in d else pd.NaT
            ind_c = next((c for c in d.columns if c.lower() in ("indicator", "flow", "measure", "item")), None)
            if ind_c and "value" in [c.lower() for c in d.columns]:
                vcol = next(c for c in d.columns if c.lower() == "value")
                d["_k"] = d[ind_c].map(_flow_key)
                w = d.dropna(subset=["_d", "_k"]).pivot_table(index="_d", columns="_k", values=vcol, aggfunc="sum")
            else:
                cols = {c: _flow_key(c) for c in d.columns if _flow_key(c)}
                w = d.rename(columns=cols).groupby("_d")[[v for v in set(cols.values())]].sum(min_count=1)
            return w.reindex(columns=TRADE_COLS).sort_index()
        except Exception as ex:  # noqa: BLE001
            self.note("customs_c", f"{hs}/{cnty}", "warn", f"DB 읽기 실패 {type(ex).__name__}: {ex}")
            return empty

    def trade_country(self, hs: str, cnty: str) -> Tuple[pd.DataFrame, str]:
        hs = str(self.cfg.get("TRADE_HS_OVERRIDE", {}).get(hs, hs))
        db = self._trade_country_db(hs, cnty)
        return self._cached_fill(db, f"DB {T_TRADE_C}" if len(db) else "", f"tradec_{hs}_{cnty}",
                                 lambda a, b: self._customs_api(CUSTOMS_C_URL, {"hsSgn": hs, "cntyCd": cnty}, a, b))

    # ---------------------------------------------------------------- FRED (DB -> API)
    def fred(self, sid: str) -> Tuple[Optional[pd.Series], str]:
        if self.has(T_FRED):
            try:
                if self._fred_cols is None:
                    cs = {c.lower(): c for c in self.cols(T_FRED)}
                    self._fred_cols = (cs.get("series_id") or cs.get("series"), cs.get("period_end") or cs.get("date"),
                                       cs.get("value"))
                a, b, c = self._fred_cols
                if a and b and c:
                    d = self.q(f"SELECT {b} AS d, {c} AS v FROM {T_FRED} WHERE {a} = :s", s=sid)
                    if len(d):
                        s = pd.Series(pd.to_numeric(d["v"], errors="coerce").values,
                                      index=pd.to_datetime(d["d"]).map(_month_end)).dropna().sort_index()
                        if len(s) and s.index.max() >= _month_end(pd.Timestamp(self.end_fetch + "-01")) - pd.offsets.MonthEnd(3):
                            return s, f"DB {T_FRED}"
            except Exception as ex:  # noqa: BLE001
                self.note("fred", sid, "warn", f"DB 읽기 실패 {type(ex).__name__}: {ex}")
        if not self.api_on("fred"):
            return None, "FRED API 꺼짐"
        try:
            key = self.cfg.get("FRED_KEY")
            if key:
                js = _http_get("https://api.stlouisfed.org/fred/series/observations",
                               {"series_id": sid, "api_key": key, "file_type": "json",
                                "observation_start": self.start_fetch + "-01"}).json()
                d = pd.DataFrame(js.get("observations", []))
                s = pd.Series(pd.to_numeric(d["value"], errors="coerce").values, index=pd.to_datetime(d["date"]))
                lab = "FRED API"
            else:
                r = _http_get("https://fred.stlouisfed.org/graph/fredgraph.csv", {"id": sid})
                d = pd.read_csv(StringIO(r.text))
                s = pd.Series(pd.to_numeric(d.iloc[:, 1], errors="coerce").values, index=pd.to_datetime(d.iloc[:, 0]))
                lab = "FRED fredgraph.csv"
            s.index = s.index.map(_month_end)
            return s.dropna().sort_index(), lab
        except Exception as ex:  # noqa: BLE001
            return None, f"{type(ex).__name__}: {ex}"

    # ---------------------------------------------------------------- ECOS (코드 자동 탐색)
    def ecos_resolve(self, table_kw: Sequence[str], item_kw: Sequence[str], cycle: str = "M") -> Optional[dict]:
        key = self.cfg.get("ECOS_KEY")
        if not key:
            return None
        cache = _cache_dir(self.cfg) / "ecos_auto_codes.json"
        try:
            known = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
        except Exception:  # noqa: BLE001
            known = {}
        ck = "|".join(table_kw) + "::" + "|".join(item_kw)
        if known.get(ck):          # 예전에 못 찾은 결과(null)는 다시 찾는다
            return known[ck]
        tl = _cache_dir(self.cfg) / "ecos_table_list.json"
        try:
            tables = json.loads(tl.read_text(encoding="utf-8")) if tl.exists() else None
        except Exception:  # noqa: BLE001
            tables = None
        if not tables:
            tables = ecos_call(key, "StatisticTableList", end=10000)
            tl.write_text(json.dumps(tables, ensure_ascii=False), encoding="utf-8")
        cands = [t for t in tables if t.get("STAT_CODE") and str(t.get("CYCLE") or cycle) in (cycle, "")
                 and all(_norm(k) in _norm(t.get("STAT_NAME")) for k in table_kw)]
        # 광공업·제조업 표 우선, 이름 짧은 것 우선
        cands.sort(key=lambda t: (0 if re.search("광|제조", str(t.get("STAT_NAME"))) else 1, len(str(t.get("STAT_NAME")))))
        for t in cands[:8]:
            try:
                items = ecos_call(key, "StatisticItemList", t["STAT_CODE"], end=5000)
            except Exception:  # noqa: BLE001
                continue
            for kw in item_kw:
                hit = [it for it in items if _norm(kw) in _norm(it.get("ITEM_NAME")) and str(it.get("CYCLE", cycle)) == cycle]
                if hit:
                    hit.sort(key=lambda it: (0 if str(it.get("GRP_CODE", "Group1")) in ("Group1", "") else 1,
                                             len(str(it.get("ITEM_NAME")))))
                    found = {"stat": t["STAT_CODE"], "stat_name": t.get("STAT_NAME"), "item": hit[0]["ITEM_CODE"],
                             "item_name": hit[0]["ITEM_NAME"]}
                    known[ck] = found
                    cache.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")
                    return found
        known[ck] = None
        cache.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")
        return None

    def ecos(self, stat: str, item1: str, item2_kw: Optional[str],
             item2: Optional[str] = None) -> Tuple[Optional[pd.Series], str]:
        key = self.cfg.get("ECOS_KEY")
        if not key:
            return None, "ECOS 키 없음"
        if not self.api_on("ecos"):
            return None, "ECOS API 꺼짐"
        try:
            path = [stat, "M", pd.Timestamp(self.start_fetch).strftime("%Y%m"),
                    pd.Timestamp(self.end_fetch).strftime("%Y%m"), item1] + ([item2] if item2 else [])
            rows = ecos_call(key, "StatisticSearch", *path)
            df = pd.DataFrame(rows)
            if df.empty:
                return None, "응답 없음"
            label = str(df.get("ITEM_NAME1", pd.Series([""])).iloc[0])
            if item2_kw and "ITEM_NAME2" in df and df["ITEM_NAME2"].notna().any():
                m = df["ITEM_NAME2"].map(_norm).str.contains(_norm(item2_kw), regex=False)
                if m.any():
                    df = df[m]
                    label += " / " + str(df["ITEM_NAME2"].iloc[0])
            elif item2 and "ITEM_NAME2" in df and df["ITEM_NAME2"].notna().any():
                label += " / " + str(df["ITEM_NAME2"].iloc[0])
            if "ITEM_CODE2" in df and df.groupby("TIME").size().max() > 1:
                df = df[df["ITEM_CODE2"] == df["ITEM_CODE2"].iloc[0]]
            idx = [_month_end(pd.Timestamp(f"{str(t)[:4]}-{str(t)[4:6]}-01")) for t in df["TIME"]]
            s = pd.Series(pd.to_numeric(df["DATA_VALUE"], errors="coerce").values, index=pd.DatetimeIndex(idx)).sort_index()
            return s, label
        except Exception as ex:  # noqa: BLE001
            return None, f"{type(ex).__name__}: {ex}"

    # ---------------------------------------------------------------- KOMIS (DB, 이름으로 찾기)
    # ---------------------------------------------------------------- KOMIS (DB: Base_Metal_download_v7)
    def komis(self, kws: Sequence[str], code: Optional[str] = None,
              basis_kw: Sequence[str] = (), inventory: bool = False) -> Tuple[Optional[pd.Series], str]:
        """광종코드(MNRL..., INDEX_...)가 먼저, 없으면 광종명(mineral_name)으로 찾는다. 값 열은 price (없으면 value).
        같은 광종에 가격기준이 여럿이면 basis_kw 앞쪽 단어가 이름에 든 것, 그다음 값이 많은 것.
        inventory=True 면 LME 재고량(series_id ..._INVT)만, 아니면 재고량은 뺌."""
        if not (self.has(T_KOMIS_I) and self.has(T_KOMIS_D)):
            return None, f"{T_KOMIS_D} 없음 -> Base_Metal_download_v7 실행"
        if self._komis is None:
            self._komis = self.q(f"SELECT * FROM {T_KOMIS_I}")
            dc = {c.lower(): c for c in self.cols(T_KOMIS_D)}
            self._komis_val = dc.get("price") or dc.get("value")
        info, vcol = self._komis, self._komis_val
        if info.empty or "series_id" not in info or not vcol:
            return None, "KOMIS 설명표 비어 있음 또는 값 열(price) 없음"
        sid_s = info["series_id"].astype(str)
        hit = info.iloc[0:0]
        if code:
            hit = info[sid_s.str.startswith(code + "_") | (info.get("mineral_code", sid_s).astype(str) == code)]
        name_col = next((c for c in ("mineral_name", "mnrl_nm", "name") if c in info), None)
        for kw in ([] if len(hit) else kws):
            if name_col:
                nm = info[name_col].map(_norm)
                h = info[nm == _norm(kw)]
                if h.empty:
                    h = info[nm.str.contains(_norm(kw), regex=False)]
            else:
                h = info[info.astype(str).apply(lambda r: _norm(" ".join(r.values)), axis=1).str.contains(_norm(kw), regex=False)]
            if len(h):
                hit = h
                break
        if len(hit):
            inv = hit["series_id"].astype(str).str.endswith("_INVT")
            hit = hit[inv] if inventory else hit[~inv]
        if hit.empty:
            return None, f"KOMIS 에 '{code or kws[0]}'" + (" LME 재고량" if inventory else "") + " 없음"
        basis_col = next((c for c in ("price_criteria_name", "price_basis_nm") if c in hit), None)
        best, best_key = None, None
        for _, r in hit.iterrows():
            d = self.q(f"SELECT period_end, {vcol} AS v FROM {T_KOMIS_D} WHERE series_id = :s", s=r["series_id"])
            if d.empty:
                continue
            bas = _norm(r.get(basis_col, "")) if basis_col else ""
            rank = next((i for i, b in enumerate(basis_kw) if _norm(b) in bas), len(basis_kw))
            key = (rank, -len(d))
            if best_key is None or key < best_key:
                best, best_key = (r, d), key
        if best is None:
            return None, f"KOMIS {code or kws[0]} 값 없음"
        r, d = best
        self.komis_last = r.to_dict()
        s = pd.Series(pd.to_numeric(d["v"], errors="coerce").values, index=pd.to_datetime(d["period_end"])).dropna().sort_index()
        lab = " ".join(str(r.get(c)) for c in (name_col, basis_col, "unit") if c and c in r and pd.notna(r.get(c)))
        return s, f"KOMIS {r['series_id']} {lab}".strip()

    def manual(self) -> pd.DataFrame:
        if self._manual is not None:
            return self._manual
        p = self.cfg.get("MANUAL_CSV")
        cands = [Path(p) if p else None, HERE / MANUAL_CSV, Path.cwd() / MANUAL_CSV]
        path = next((c for c in cands if c is not None and c.exists()), None)
        cols = ["period_end", "source", "series", "value", "unit", "note"]
        if path is None:
            self.note("manual", MANUAL_CSV, "empty", f"파일 없음 -> {HERE} 에 두세요")
            self._manual = pd.DataFrame(columns=cols)
            return self._manual
        d = pd.read_csv(path, encoding="utf-8-sig", dtype={"series": str})
        d = d[~d["period_end"].astype(str).str.startswith("#")]
        d["period_end"] = pd.to_datetime(d["period_end"], errors="coerce")
        d["value"] = pd.to_numeric(d["value"].astype(str).str.replace(",", ""), errors="coerce")
        d = d.dropna(subset=["period_end", "value"])
        d["series"] = d["series"].astype(str).str.strip()
        self.note("manual", MANUAL_CSV, "ok" if len(d) else "empty", f"{path.name} | " + (", ".join(
            f"{s} {len(g)}개 ~{g['period_end'].max():%Y-%m}" for s, g in d.groupby("series")) or "값 없음 (양식만)"))
        self._manual = d
        return d

    def manual_series(self, series: str) -> Optional[pd.Series]:
        m = self.manual()
        g = m[m["series"] == series]
        if g.empty:
            return None
        return pd.Series(g["value"].values, index=pd.DatetimeIndex(g["period_end"])).sort_index()


def ecos_call(api_key: str, service: str, *path: str, start: int = 1, end: int = 100000) -> List[dict]:
    url = f"{ECOS_BASE}/{service}/{api_key}/json/kr/{start}/{end}"
    if path:
        url += "/" + "/".join(str(p) for p in path)
    j = _http_get(url).json()
    if service in j:
        return j[service].get("row", [])
    res = j.get("RESULT", {})
    if res.get("CODE") == "INFO-200":
        return []
    raise RuntimeError(f"ECOS {service} 오류: {res}")



# =============================================================================
# 3. 지표 만들기
# =============================================================================
def _ratio(a: Optional[pd.Series], b: Optional[pd.Series], mult: float = 100.0) -> Optional[pd.Series]:
    if a is None or b is None:
        return None
    j = pd.concat([a, b], axis=1).dropna()
    j = j[j.iloc[:, 1] > 0]
    return (j.iloc[:, 0] / j.iloc[:, 1] * mult) if len(j) else None


def _sum(series: Sequence[Optional[pd.Series]]) -> Optional[pd.Series]:
    ss = [s for s in series if s is not None and len(s.dropna())]
    if not ss:
        return None
    return pd.concat(ss, axis=1).sum(axis=1, min_count=1).dropna()



# =============================================================================
# 3. 골판지·제지 원자료 (gl_paper_price: 재활용가능자원 가격조사·중국 선물·지표상회)
# =============================================================================
class PRaw(Raw):
    def __init__(self, engine, cfg: dict, log: List[dict]):
        super().__init__(engine, cfg, log)
        self._pc: Optional[pd.DataFrame] = None
        self._pci: Optional[pd.DataFrame] = None
        self._kosis_info: Optional[pd.DataFrame] = None
        self.calib: List[dict] = []

    def _load_pc(self) -> None:
        if self._pc is not None:
            return
        if not (self.has(T_PC_I) and self.has(T_PC_D)):
            self._pc = pd.DataFrame(columns=["series_id", "period_end", "value"])
            self._pci = pd.DataFrame(columns=["series_id", "source", "code", "name", "grp", "unit", "freq"])
            return
        d = self.q(f"SELECT series_id, period_end, value FROM {T_PC_D}")
        d["period_end"] = pd.to_datetime(d["period_end"])
        d["value"] = pd.to_numeric(d["value"], errors="coerce")
        self._pc = d.dropna(subset=["value"])
        self._pci = self.q(f"SELECT series_id, source, code, name, grp, unit, freq FROM {T_PC_I}")

    def pc(self, sid: str) -> Optional[pd.Series]:
        self._load_pc()
        g = self._pc[self._pc["series_id"] == sid]
        if g.empty:
            return None
        return pd.Series(g["value"].values, index=pd.DatetimeIndex(g["period_end"])).sort_index()

    def pc_month(self, sid: str, how: str = "last") -> Optional[pd.Series]:
        s = self.pc(sid)
        if s is None or s.empty:
            return None
        s = to_month(s, how)
        return s[s.index <= _month_end(pd.Timestamp(self.end_fetch + "-01"))]

    def sources(self) -> pd.DataFrame:
        self._load_pc()
        if self._pc.empty:
            return pd.DataFrame(columns=["source", "series", "first", "last", "rows"])
        d = self._pc.assign(source=self._pc["series_id"].str.split("|").str[0])
        return d.groupby("source").agg(series=("series_id", "nunique"), first=("period_end", "min"),
                                       last=("period_end", "max"), rows=("value", "size")).reset_index()

    # ---------------------------------------------------------------- KOSIS (DB, 분류 이름으로 찾기)
    def kosis(self, tbl: Optional[str], req: Dict[str, Sequence[str]]) -> Tuple[Optional[pd.Series], str, str, str]:
        """반환 (계열, 레시피, 출처 설명, 단위). 필수 말이 모두 맞는 행 중 '계·총계' 분류가 많은 것(합계), 불변·원계열 우선."""
        if not (self.has(T_KOSIS_I) and self.has(T_KOSIS_D)):
            return None, "", f"{T_KOSIS_I} 없음 -> KOSIS_API 실행", ""
        if self._kosis_info is None:
            self._kosis_info = self.q(f"SELECT * FROM {T_KOSIS_I}")
        info = self._kosis_info
        if tbl:
            info = info[info["tbl_id"].astype(str) == tbl]
            if info.empty:
                return None, "", f"{tbl} 가 DB 에 없음 -> KOSIS_API 등록표에 추가", ""
        txt = lambda v: str(v) if isinstance(v, str) else ""
        m = pd.Series(True, index=info.index)
        for col, kws in req.items():
            if col not in info:
                return None, "", f"{T_KOSIS_I} 에 {col} 열 없음", ""
            cn = info[col].map(lambda v: _norm(txt(v)))
            m &= cn.apply(lambda v: any(_norm(k) in v for k in kws))
        hit = info[m]
        if hit.empty:
            return None, "", (f"{tbl or '전체 표'} 에서 {req} 에 맞는 분류 없음"
                              + (" (품목별 광공업 생산량 표를 KOSIS_API 등록표에 추가하면 자동)" if tbl is None else "")), ""
        cls_cols = [c for c in hit.columns if re.match(r"^c\d_name$", c)]
        tot = {"계", "총계", "합계", "전체", "총지수", "전국"}

        def rank(r):
            nm = _norm(txt(r.get("itm_name")) + " ".join(txt(r.get(c)) for c in cls_cols))
            n_tot = sum(1 for c in cls_cols if _norm(txt(r.get(c))) in tot)
            return (-n_tot + (0 if "불변" in nm else 0.5) + (2 if "계절" in nm else 0) + (1 if "증감" in nm or "%" in nm else 0)
                    + len(nm) / 1000.0)
        hit = hit.assign(_r=hit.apply(rank, axis=1)).sort_values("_r")
        for _, h in hit.head(6).iterrows():
            d = self.q(f"SELECT period_end, value FROM {T_KOSIS_D} WHERE series_id = :s", s=h["series_id"])
            if d.empty:
                continue
            lab = " / ".join(x for x in [txt(h.get("itm_name"))] + [txt(h.get(c)) for c in cls_cols] if x)
            return (_ser(d, "period_end", "value"), f"kosis|{h.get('org_id', '')}/{h.get('tbl_id', '')}|{h['series_id']}",
                    f"KOSIS {h.get('tbl_id', '')} {lab}"[:200], txt(h.get("unit")))
        return None, "", f"{tbl} 값 없음", ""


# =============================================================================
# 4. 관세청 (철강 v5 와 같은 단가 점검)
# =============================================================================
MEASURES = {  # 측정: (단위, 계산)
    "exp_amt": ("백만달러", lambda d: d["exp_usd"] / 1e6),
    "exp_amt_k": ("천달러", lambda d: d["exp_usd"] / 1e3),
    "imp_amt": ("백만달러", lambda d: d["imp_usd"] / 1e6),
    "exp_price": ("USD/톤", lambda d: (d["exp_usd"] / d["exp_kg"] * 1000).where(d["exp_kg"] > 0)),
    "exp_price_kg": ("USD/kg", lambda d: (d["exp_usd"] / d["exp_kg"]).where(d["exp_kg"] > 0)),
    "imp_price": ("USD/톤", lambda d: (d["imp_usd"] / d["imp_kg"] * 1000).where(d["imp_kg"] > 0)),
    "exp_wgt": ("천톤", lambda d: d["exp_kg"] / 1e6),
    "imp_wgt_t": ("톤", lambda d: d["imp_kg"] / 1e3),
    "exp_wgt_t": ("톤", lambda d: d["exp_kg"] / 1e3),
    "imp_wgt": ("천톤", lambda d: d["imp_kg"] / 1e6),
}
PRICE_MIN_COVERAGE = 0.9
PRICE_BAND = (30.0, 100000.0)    # USD/톤 (USD/kg 는 x1000 으로 비교). 밖이면 단위·중량 오류로 보고 버림


def _clip_price(s: pd.Series, k: float = 4.0) -> pd.Series:
    """단가 이상치(소량 거래 달) 제거: 12개월 이동 중앙값의 1/k ~ k 배 밖은 버림."""
    med = s.rolling(12, min_periods=4, center=True).median()
    return s.where((s <= med * k) & (s >= med / k)) if len(s) > 12 else s


def _trade_frame(raw: Raw, hs_list: Sequence[str], getter, meas: Optional[str] = None,
                 notes: Optional[List[str]] = None, cfg: Optional[dict] = None) -> Tuple[Optional[pd.DataFrame], List[str]]:
    parts, srcs = [], []
    for hs in hs_list:
        d, src = getter(hs)
        if len(d):
            parts.append((hs, d))
            srcs.append(f"{hs}: {src}")
    if not parts:
        return None, srcs
    if not (meas and "price" in meas):
        d = parts[0][1] if len(parts) == 1 else pd.concat([p for _, p in parts]).groupby(level=0).sum(min_count=1)
        return d.sort_index(), srcs
    side = "exp" if meas.startswith("exp") else "imp"
    u, k = f"{side}_usd", f"{side}_kg"
    idx = sorted(set().union(*[p.index for _, p in parts]))
    usd = pd.DataFrame({hs: p[u].reindex(idx) for hs, p in parts})
    kg = pd.DataFrame({hs: p[k].reindex(idx) for hs, p in parts})
    ok = (usd > 0) & (kg > 0)
    n_nokg = int(((usd > 0) & ~(kg > 0)).to_numpy().sum())
    full = ok.all(axis=1)
    share = usd[full].div(usd[full].sum(axis=1), axis=0).median() if full.any() else \
        pd.Series(1.0 / len(parts), index=usd.columns)
    miss_share = (~ok).astype(float).mul(share, axis=1).sum(axis=1)
    keep = miss_share <= 1 - float((cfg or {}).get("PRICE_MIN_COVERAGE", PRICE_MIN_COVERAGE))
    out = pd.DataFrame(index=pd.DatetimeIndex(idx), columns=TRADE_COLS, dtype=float)
    out[u] = usd.where(ok).sum(axis=1, min_count=1).where(keep)
    out[k] = kg.where(ok).sum(axis=1, min_count=1).where(keep)
    if notes is not None:
        if n_nokg:
            notes.append(f"중량 없는 HS·월 {n_nokg}개는 금액에서 뺌")
        if (~keep).any():
            dr = keep[~keep].index
            notes.append(f"빠진 HS 비중이 커서 비운 달 {len(dr)}개 ({dr.min():%Y-%m}~{dr.max():%Y-%m})")
    return out.sort_index(), srcs


def trade_series(raw: Raw, name: str, hs_list: Sequence[str], meas: str, cfg: dict,
                 country: Optional[str] = None) -> Tuple[Optional[pd.Series], str]:
    """관세청 월 시리즈 (단가는 점검 후). 반환 (시리즈, 출처 메모)."""
    if not hs_list:
        return None, "HS 없음 (cfg 에 지정)"
    qc: List[str] = []
    getter = raw.trade if country is None else (lambda h: raw.trade_country(h, country))
    d, srcs = _trade_frame(raw, hs_list, getter, meas, qc, cfg)
    if d is None:
        return None, f"HS {','.join(hs_list)}" + (f"/{country}" if country else "") + " 없음 (DB·API)"
    unit, f = MEASURES[meas]
    s = f(d).replace([np.inf, -np.inf], np.nan).dropna()
    if "price" in meas:
        lo, hi = cfg.get("PRICE_BAND", PRICE_BAND)
        x = s * (1000.0 if meas.endswith("_kg") else 1.0)
        bad = (x < lo) | (x > hi)
        if bad.any():
            qc.append(f"범위 {lo:g}~{hi:g} 밖 {int(bad.sum())}개월")
            s = s[~bad]
        s = _clip_price(s).dropna()
    s = s[s.index <= _month_end(pd.Timestamp(raw.end_fetch + "-01"))]
    return (s if len(s) else None), "; ".join(srcs) + (" | 점검: " + "; ".join(qc) if qc else "")


# =============================================================================
# 5. 대용 맞추기·후보 고르기
# =============================================================================
def calibrate(y: Optional[pd.Series], x: pd.Series, lags: Sequence[int] = CALIB_LAGS,
              min_n: int = CALIB_MIN_N) -> Tuple[Optional[dict], Optional[pd.Series]]:
    """y(애널리스트) ~ a + b * x(t - lag). 겹침이 min_n 보다 적으면 비율(b)만. 반환 (적합 정보, 대용 시리즈 전체)."""
    if y is None or not len(y.dropna()):
        return None, None
    best = None
    for lag in lags:
        xl = _lag(x, lag)
        j = pd.concat([y.rename("y"), xl.rename("x")], axis=1).dropna()
        j = j[j["x"] > 0]
        n = len(j)
        if n < 6:
            continue
        method = "선형"
        if n >= min_n:
            b, a = np.polyfit(j["x"].values, j["y"].values, 1)
            if not np.isfinite(b) or b <= 0:
                a, b, method = 0.0, float((j["y"] / j["x"]).median()), "비율"
        else:
            a, b, method = 0.0, float((j["y"] / j["x"]).median()), "비율"
        fit = a + b * j["x"]
        r2 = float(np.corrcoef(j["y"], fit)[0, 1] ** 2) if n > 2 and j["y"].std() > 0 else np.nan
        err = float((fit - j["y"]).abs().median() / max(1e-9, j["y"].abs().median()) * 100)
        info = {"lag": lag, "a": float(a), "b": float(b), "r2": r2, "err_pct": err, "n": n, "method": method,
                "overlap": f"{j.index.min():%Y-%m}~{j.index.max():%Y-%m}"}
        if best is None or (np.nan_to_num(r2, nan=-1) > np.nan_to_num(best["r2"], nan=-1)):
            best = info
    if best is None:
        return None, None
    return best, (best["a"] + best["b"] * _lag(x, best["lag"])).dropna()


def grade(r2: float, err: float) -> str:
    if not np.isfinite(r2):
        return "-"
    if r2 >= 0.85 and err <= 7:
        return "A"
    if r2 >= 0.7:
        return "B"
    if r2 >= 0.4:
        return "C"
    return "D"


def _jipyo_compare(raw: PRaw, name: str, s: Optional[pd.Series], kind: str, scale: float = 1.0) -> None:
    j = raw.pc_month(f"jipyo|{name}", "last")
    if j is None or s is None:
        return
    x = pd.concat([j.rename("j"), (s * scale).rename("e")], axis=1).dropna()
    if len(x) < 6:
        return
    r2 = float(np.corrcoef(x["j"], x["e"])[0, 1] ** 2) if x["j"].std() > 0 and x["e"].std() > 0 else np.nan
    ratio = float((x["e"] / x["j"]).replace([np.inf, -np.inf], np.nan).median())
    err = float((x["e"] - x["j"]).abs().median() / max(1e-9, x["j"].abs().median()) * 100)
    raw.calib.append({"지표": name, "구분": kind, "대용": "", "R2": round(r2, 3) if np.isfinite(r2) else np.nan,
                      "b": round(ratio, 3), "오차%": round(err, 1), "겹침": len(x),
                      "겹친 기간": f"{x.index.min():%Y-%m}~{x.index.max():%Y-%m}",
                      "등급": grade(r2, err), "방법": "엔진 / 지표상회 중앙값 비율 = b"})


def analyst_history(raw: PRaw, name: str) -> Tuple[Optional[pd.Series], str]:
    """수동 입력 > 지표상회."""
    parts, labs = [], []
    m = raw.manual_series(name)
    if m is not None and len(m):
        parts.append(to_month(m, "last"))
        labs.append(f"수동 {len(m)}개월")
    j = raw.pc_month(f"jipyo|{name}", "last")
    if j is not None and len(j):
        parts.append(j)
        labs.append(f"지표상회 {j.index.min():%Y-%m}~{j.index.max():%Y-%m}")
    if not parts:
        return None, ""
    out = parts[0]
    for p in parts[1:]:
        out = out.combine_first(p)
    return out.sort_index(), ", ".join(labs)


def _fresh(s: Optional[pd.Series], raw: Raw, months: int = 3) -> bool:
    return s is not None and len(s) and s.index.max() >= _month_end(pd.Timestamp(raw.end_fetch + "-01")) - pd.offsets.MonthEnd(months)


def _fx(raw: Raw, sid: str) -> Optional[pd.Series]:
    s, _ = raw.fred(sid)
    return to_month(s, "mean") if s is not None and len(s) else None


def _match(j: Optional[pd.Series], s: Optional[pd.Series]) -> Tuple[float, int]:
    """지표상회 값과 엔진 값의 중앙값 상대오차 (%) 와 겹친 개월."""
    if j is None or s is None:
        return np.nan, 0
    x = pd.concat([j.rename("j"), s.rename("e")], axis=1).dropna()
    x = x[x["j"].abs() > 0]
    if len(x) < 12:
        return np.nan, len(x)
    return float((x["e"] / x["j"] - 1).abs().median() * 100), len(x)


def build_customs(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    """관세청 열: HS 후보마다 계산해 지표상회 값과 가장 가까운 것 (cfg HS_CHOICE 로 고정). 수동 입력이 있으면 그 달은 수동."""
    n = 0
    fixed = cfg.get("HS_CHOICE", HS_CHOICE)
    for name, cands, unit, cat, star, desc in cfg.get("CAND_SPECS", CAND_SPECS):
        j = raw.pc_month(f"jipyo|{name}", "last")
        tried = []
        for k, (hs, meas) in enumerate(cands):
            s, lab = trade_series(raw, name, hs, meas, cfg)
            err, ov = _match(j, s)
            tried.append((k, hs, meas, s, lab, err, ov))
        ok = [t for t in tried if t[3] is not None]
        if not ok:
            raw.note("customs", name, "empty", "; ".join(f"{'+'.join(t[1])}: {t[4]}" for t in tried)[:300])
            continue
        if name in fixed and 0 <= int(fixed[name]) < len(tried) and tried[int(fixed[name])][3] is not None:
            pick, why = tried[int(fixed[name])], "cfg HS_CHOICE"
        else:
            scored = [t for t in ok if np.isfinite(t[5])]
            pick, why = (min(scored, key=lambda t: t[5]), "지표상회와 가장 가까움") if scored else (ok[0], "첫 후보 (지표상회 값 없음)")
        for t in tried:
            raw.calib.append({"지표": name, "구분": "HS 후보", "대용": f"{'+'.join(t[1])} {t[2]}" + (" <- 선택" if t is pick else ""),
                              "오차%": round(t[5], 1) if np.isfinite(t[5]) else np.nan, "겹침": t[6],
                              "등급": ("A" if t[5] <= 3 else "B" if t[5] <= 8 else "C" if t[5] <= 20 else "D") if np.isfinite(t[5]) else "-",
                              "방법": "엔진/지표상회 - 1 의 중앙값" if t is not pick else f"선택: {why}",
                              "대용 끝": f"{t[3].index.max():%Y-%m}" if t[3] is not None else ""})
        _, hs, meas, s, lab, err, ov = pick
        m = raw.manual_series(name)
        if m is not None and len(m):
            s = to_month(m, "last").combine_first(s)
            lab = "수동 + " + lab
        der = ["yoy", "3m_yoy"] if "price" not in meas else ["yoy"]
        n += reg.add(name, s, f"trade|{'+'.join(hs)}|{meas}", cat, unit,
                     f"관세청 HS {'+'.join(hs)} ({why}" + (f", 지표상회 오차 {err:.1f}%" if np.isfinite(err) else "") + f") {lab}",
                     der, desc, star)
        warn = np.isfinite(err) and err > 20
        raw.note("customs", name, "partial" if warn else "ok", f"{'+'.join(hs)} {meas} {why}"
                 + (f" | 지표상회와 {err:.0f}% 차이 -> HS 후보 확인 (CAND_SPECS·HS_CHOICE)" if warn else ""))
    return n


def proxy_series(raw: PRaw, cand: tuple, cfg: dict) -> Tuple[Optional[pd.Series], str, str]:
    kind = cand[0]
    if kind == "trade":
        s, lab = trade_series(raw, "", cand[1], cand[2], cfg)
        return s, f"관세청 HS {'+'.join(cand[1])} ({lab})", f"trade|{'+'.join(cand[1])}|{cand[2]}"
    if kind == "pc":
        s = raw.pc_month(cand[1], "last")
        f = float(cand[2]) if len(cand) > 2 else 1.0
        return (s * f if s is not None else None), cand[1], f"pc|{cand[1]}"
    if kind == "pcavg":
        parts = [raw.pc_month(x, "last") for x in cand[1]]
        parts = [p for p in parts if p is not None]
        if len(parts) < len(cand[1]):
            return None, "+".join(cand[1]), ""
        return pd.concat(parts, axis=1).dropna().mean(axis=1), " 와 ".join(cand[1]) + " 평균", "pcavg|" + "+".join(cand[1])
    if kind == "fut_usd":
        s = raw.pc_month(f"fut|{cand[1]}", "mean")
        fx = _fx(raw, "DEXCHUS")
        if s is None or fx is None:
            return None, f"fut|{cand[1]}", ""
        j = pd.concat([s, fx], axis=1).dropna()
        return j.iloc[:, 0] / j.iloc[:, 1] / VAT_CN, f"SHFE {cand[1]} 선물 월평균 / 위안달러 / {VAT_CN}", f"fut|{cand[1]}|usd_exvat"
    if kind == "ecos_name":
        hit = raw.ecos_resolve(cand[1], cand[2]) if raw.cfg.get("ECOS_KEY") else None
        if not hit:
            return None, "ECOS 항목 못 찾음", ""
        s, lab = raw.ecos(hit["stat"], hit["item"], None)
        return s, f"ECOS {hit['stat']}/{hit['item']} {hit.get('item_name', '')}", f"ecos|{hit['stat']}|{hit['item']}"
    return None, "", ""


def build_prices(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    """펄프·폐지_전국평균: 수동 > 지표상회 값, 빈 달은 대용을 맞춘 값 (최신 값이 있는 후보 중 R2 최대)."""
    n = 0
    for name, cands, unit, cat, star, desc in cfg.get("PRICE_SPECS", PRICE_SPECS):
        hist, hlab = analyst_history(raw, name)
        best = None
        for c in cands:
            x, lab, rec = proxy_series(raw, c, cfg)
            if x is None or not len(x):
                raw.note("proxy", name, "empty", f"{c[0]}: {lab}")
                continue
            fit, fitted = calibrate(hist, x, cfg.get("CALIB_LAGS", CALIB_LAGS), int(cfg.get("CALIB_MIN_N", CALIB_MIN_N)))
            score = (1 if _fresh(x, raw) else 0, np.nan_to_num(fit["r2"], nan=-1) if fit else -2)
            if best is None or score > best[0]:
                best = (score, x, lab, rec, fit, fitted)
        if hist is None and best is None:
            raw.note("price", name, "empty", "지표상회 값·대용 모두 없음")
            continue
        final, src, recipe = hist, hlab, f"paper|{name}"
        if best is not None:
            _, x, lab, rec, fit, fitted = best
            if fit is not None:
                g = grade(fit["r2"], fit["err_pct"])
                final = hist.combine_first(fitted)
                lagtxt = f"(t-{fit['lag']})" if fit["lag"] else ""
                src = (f"{hlab} + 빈 달은 대용 {lab}: y = {fit['a']:.1f} + {fit['b']:.3f} x{lagtxt}, "
                       f"R2 {fit['r2']:.2f}, 오차 {fit['err_pct']:.1f}%, 등급 {g}")
                n += reg.add(f"{name}_대용", fitted, f"proxy|{rec}|calib", cat, unit, src, [], f"{name} 대용 (맞춘 값)", 0)
                raw.calib.append({"지표": name, "구분": "대용 보정", "대용": lab[:80], "시차": fit["lag"], "a": round(fit["a"], 2),
                                  "b": round(fit["b"], 4), "R2": round(fit["r2"], 3) if np.isfinite(fit["r2"]) else np.nan,
                                  "오차%": round(fit["err_pct"], 1), "겹침": fit["n"], "겹친 기간": fit["overlap"], "방법": fit["method"],
                                  "등급": g, "애널리스트 끝": f"{hist.index.max():%Y-%m}", "대용 끝": f"{x.index.max():%Y-%m}"})
            else:
                final = hist.combine_first(x) if hist is not None else x
                src = (f"{hlab} + " if hlab else "") + f"대용 {lab} (지표상회 값과 겹치지 않아 원값)"
                raw.calib.append({"지표": name, "구분": "대용 원값", "대용": lab[:80], "등급": "-", "겹침": 0,
                                  "대용 끝": f"{x.index.max():%Y-%m}"})
            n += reg.add(f"{name}_대용원값", x, rec, cat, "", lab, [], f"{name} 대용 원값", 0)
            recipe = f"paper|{name}|{rec}"
        n += reg.add(name, final, recipe, cat, unit, src, ["yoy"], desc, star)
        raw.note("price", name, "ok", src)
    return n


def build_market(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    """중국 펄프·인쇄용지 선물(달러, 증치세 제외), 권역별 폐지·신문지, KOSIS·ECOS 전방, 수동."""
    n = 0
    fx = _fx(raw, "DEXCHUS")
    for code, nm, desc in FUT_REF:
        s = raw.pc_month(f"fut|{code}", "mean")
        if s is not None:
            n += reg.add(f"{nm}_위안", s, f"fut|{code}|mean", "중국·참고", "CNY/톤", f"동방재부 SHFE {code} 월평균", ["yoy"], desc, 0)
            if fx is not None:
                j = pd.concat([s, fx], axis=1).dropna()
                n += reg.add(nm, j.iloc[:, 0] / j.iloc[:, 1] / VAT_CN, f"fut|{code}|usd_exvat", "중국·참고", "USD/톤",
                             f"SHFE {code} / 위안달러 / {VAT_CN}", ["yoy"], desc + " (달러, 증치세 제외)", 0)
    raw._load_pc()
    rec = raw._pci[raw._pci["source"] == "recycle"] if raw._pci is not None else pd.DataFrame()
    for r in rec.itertuples(index=False):
        s = raw.pc_month(r.series_id, "last")
        if s is not None:
            item, reg_ = r.code.split("|") if "|" in str(r.code) else (r.code, "")
            if item in ("골판지", "신문지"):
                n += reg.add(f"폐지_{item}_{reg_}", s, f"pc|{r.series_id}", "골판지", "원/kg", r.name, [],
                             f"재활용가능자원 가격조사 폐지 {item} {reg_}", 0)
            elif reg_ in ("전국", "평균"):   # 그 밖의 품목(철스크랩·폐플라스틱 등)은 전국·평균만 참고로
                n += reg.add(f"재활용_{item}_{reg_}", s, f"pc|{r.series_id}", "재활용가능자원(참고)", "원/kg", r.name,
                             ["yoy"], f"재활용가능자원 가격조사 {item} {reg_}", 0)
    for name, tbl, req, unit, der, star, cat, desc, man in cfg.get("KOSIS_SPECS", KOSIS_SPECS):
        s, recipe, lab, u = raw.kosis(tbl, req)
        if man:
            ms = raw.manual_series(man)
            if ms is not None:
                s2 = splice_fill(s, to_month(ms, "sum"))
                if s is None:
                    lab, recipe = f"수동 입력 {man}", f"manual|{man}"
                elif len(s2) > len(s):
                    lab += f" + 수동 {man}"
                s = s2
        h, hl = analyst_history(raw, name)   # KOSIS 가 없거나 짧으면 지표상회 과거 값으로 채움
        if h is not None and len(h.dropna()):
            s2 = splice_fill(s, h)
            if s is None:
                lab, recipe = hl, f"jipyo|{name}"
            elif len(s2) > len(s):
                lab += f" + {hl}"
            s = s2
        raw.note("kosis", name, "ok" if s is not None else "empty", lab)
        if s is not None and len(s.dropna()):
            n += reg.add(name, s, recipe or f"paper|{name}", cat, unit or u or "", lab, der, desc, star)
            _jipyo_compare(raw, name, s, "KOSIS 점검")
    for name, tkw, ikw, unit, der, star, cat, desc, man in cfg.get("ECOS_NAME_SPECS", ECOS_NAME_SPECS):
        code = cfg.get("ECOS_CODES", {}).get(name)
        hit = None if code else (raw.ecos_resolve(tkw, ikw) if raw.cfg.get("ECOS_KEY") else None)
        s, lab = (None, "ECOS 키 없음 또는 항목을 못 찾음 (cfg ECOS_CODES 로 지정)")
        if code or hit:
            st, it = code if code else (hit["stat"], hit["item"])
            s, lab = raw.ecos(st, it, None)
            lab = f"ECOS {st}/{it} {hit.get('item_name', '') if hit else ''} {lab}"
        if s is None and man:
            ms = raw.manual_series(man)
            if ms is not None:
                s, lab = to_month(ms, "sum"), f"수동 입력 {man}"
        raw.note("ecos", name, "ok" if s is not None else "empty", lab)
        if s is not None and len(s.dropna()):
            n += reg.add(name, s, f"paper|{name}", cat, unit, lab, der, desc, star)
    for ser, name, unit, how, der, star, cat, desc in MANUAL_SPECS:
        if reg.get(ser) is not None and name != ser:
            continue
        s = raw.manual_series(ser)
        if s is not None and len(s):
            n += reg.add(name, to_month(s, how), f"manual|{ser}", cat, unit, f"수동 입력 ({MANUAL_CSV})", der, desc, star)
    return n


def build_spreads(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    n = 0
    for name, own, ins, lag, cat, star in cfg.get("SPREAD_SPECS", SPREAD_SPECS):
        a = reg.get(own)
        parts = [(reg.get(i), w) for i, w in ins]
        if a is None or any(p is None for p, _ in parts):
            miss = ([own] if a is None else []) + [i for (i, _), (p, _) in zip(ins, parts) if p is None]
            raw.note("spread", name, "empty", "없음: " + ", ".join(miss))
            continue
        cost = sum(_lag(p, lag) * w for p, w in parts)
        d = (a - cost).dropna()
        txt = " + ".join(f"{w:g} x {i}" for i, w in ins)
        n += reg.add(name, d, f"calc|spread|{own}|{'+'.join(f'{w:g}{i}' for i, w in ins)}|lag{lag}", cat, "USD/톤 (지표상회 식)",
                     "계산", ["diff12"], f"{own} - ({txt}) {lag}개월 전 (지표상회 식)" if lag else f"{own} - ({txt}) 같은 달 (지표상회 식)", star)
        _jipyo_compare(raw, name, d, "스프레드 식 점검")
    won, krw = reg.get("원지"), _fx(raw, "DEXKOUS")
    waste = reg.get("폐지_전국평균")
    if won is not None and krw is not None and waste is not None:
        j = pd.concat([won, waste, krw], axis=1).dropna()
        usd = j.iloc[:, 1] * 1000.0 / j.iloc[:, 2]
        n += reg.add("폐지_전국평균_달러", usd, "calc|conv|paper|폐지_전국평균|krw_kg->usd_t", "골판지", "USD/톤", "계산", ["yoy"],
                     "폐지 전국평균 원/kg x 1000 / 원달러", 0)
        n += reg.add("원지-폐지(달러환산)", j.iloc[:, 0] - usd, "calc|spread|원지-폐지usd|lag0", "골판지", "USD/톤", "계산", ["diff12"],
                     "원지 - 폐지 전국평균(달러 환산) 같은 달 (단위를 맞춘 독자 지표)", 0)
    wi = reg.get("폐지수입가")
    if won is not None and wi is not None:
        n += reg.add("원지-수입폐지", (won - _lag(wi, 1)).dropna(), "calc|spread|원지-폐지수입가|lag1", "골판지", "USD/톤", "계산",
                     ["diff12"], "원지 - 폐지 수입단가(1개월 전) (독자 지표)", 0)
    return n


def build_stock(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    try:
        import FinanceDataReader as fdr
    except ImportError:
        raw.note("price", "-", "skip", "FinanceDataReader 미설치 (pip install finance-datareader)")
        return 0
    n = 0
    for name, sym, grp in cfg.get("PRICE_SPECS_STOCK", PRICE_SPECS_STOCK):
        try:
            px = fdr.DataReader(sym, raw.start_fetch + "-01")
            s = px["Close"].astype(float)
            s = s.groupby(s.index.map(_month_end)).last()
            k = reg.add(name, s, f"fdr|{sym}", "주가", "원", f"FDR {sym}", ["yoy"], f"월말 종가 ({grp})")
            n += k
            raw.note("price", name, "ok" if k else "empty", sym)
        except Exception as ex:  # noqa: BLE001
            raw.note("price", name, "fail", f"{sym} {type(ex).__name__}: {ex}")
    return n


def _lag(s: Optional[pd.Series], k: int) -> Optional[pd.Series]:
    if s is None:
        return None
    x = s.copy()
    x.index = x.index + pd.offsets.MonthEnd(k)
    return x


# =============================================================================
# 6. 실행
# =============================================================================
COLLECTORS = ["customs", "prices", "market", "spreads", "stock"]


def build_paper_indicators(cfg: dict, engine=None, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """cfg: START, END, ENABLE{customs,prices,market,spreads,stock}, API_FILL{ecos,customs,fred}, DRY_RUN,
    키(ECOS_KEY, CUSTOMS_KEY, FRED_KEY), MANUAL_CSV, CACHE_DIR, HS_CHOICE, CALIB_MIN_N, CALIB_LAGS, PRICE_BAND,
    PRICE_MIN_COVERAGE, TRADE_HS_OVERRIDE, ECOS_CODES, *_SPECS"""
    engine = engine or get_engine(cfg.get("DB_URL"))
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    detail: List[dict] = []
    raw = PRaw(engine, cfg, detail)
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    runs = {"customs": build_customs, "prices": build_prices, "market": build_market, "spreads": build_spreads,
            "stock": build_stock}
    log = []
    for src in COLLECTORS:
        if not enable.get(src, False):
            log.append({"source": src, "status": "skip", "series": 0, "sec": 0.0, "message": "비활성"})
            continue
        t0 = time.time()
        if verbose:
            print(f"[{src}] 시작")
        n0 = len(detail)
        try:
            k = runs[src](reg, raw, cfg)
            fails = [d for d in detail[n0:] if d["status"] == "fail"]
            st = ("partial" if fails else "ok") if k else ("fail" if fails else "empty")
            msg = "; ".join(f"{d['name']}: {d['note']}" for d in fails[:3])
        except Exception as ex:  # noqa: BLE001
            k, st, msg = 0, "fail", f"{type(ex).__name__}: {ex}"
        sec = round(time.time() - t0, 1)
        log.append({"source": src, "status": st, "series": k, "sec": sec, "message": msg})
        if verbose:
            print(f"[{src}] {st} series={k} {sec}s {msg[:200]}")
    rows = []
    for code, nm in (("SP", "펄프 선물"), ("OP", "인쇄용지 선물")):
        s = raw.pc(f"fut|{code}")
        if s is not None and len(s):
            s = s[s.index >= pd.Timestamp.today() - pd.DateOffset(years=2)]
            rows.append(pd.DataFrame({"series_id": f"fut|{code}", "period_end": s.index, "value": s.values,
                                      "name": nm, "grp": "SHFE 일별 (CNY/톤)"}))
    rawd = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["series_id", "period_end", "value", "name", "grp"])
    return {"long": reg.long_df(), "meta": reg.meta_df(), "log": pd.DataFrame(log),
            "log_detail": pd.DataFrame(detail, columns=["source", "name", "status", "note"]),
            "raw": rawd, "manual": manual_status(cfg), "calib": pd.DataFrame(raw.calib), "sources": raw.sources()}


def setup_universal_paths() -> Optional[Path]:
    for start in (Path.cwd(), HERE):
        for parent in [start, *start.parents]:
            if (parent / "DATA").exists():
                for p in (str(parent), str(parent / "DATA")):
                    if p not in sys.path:
                        sys.path.insert(0, p)
                return parent
    return None


def load_keys(cfg: dict) -> dict:
    """DATA/KEYS.py 의 KEYS 에서 키를 채운다 (cfg 에 직접 넣은 값이 우선)."""
    try:
        setup_universal_paths()
        from DATA.KEYS import KEYS  # type: ignore
    except Exception:  # noqa: BLE001
        try:
            from KEYS import KEYS  # type: ignore
        except Exception:  # noqa: BLE001
            KEYS = {}
    pick = lambda *names: next((KEYS.get(n) for n in names if KEYS.get(n)), None)
    cfg.setdefault("ECOS_KEY", pick("ECOS_API_KEY", "BOK", "ECOS"))
    cfg.setdefault("CUSTOMS_KEY", pick("CUSTOMS", "ODPD"))
    cfg.setdefault("FRED_KEY", pick("FRED", "FRED_API_KEY"))
    return cfg


def get_engine(db_url: Optional[str] = None):
    from sqlalchemy import create_engine
    if db_url:
        return create_engine(db_url)
    setup_universal_paths()
    import config  # DATA/config.py
    return config.get_engine(config.get_db_info())


def latest_snapshot(long_df: pd.DataFrame, meta: pd.DataFrame, since: str = "2010-01-01") -> pd.DataFrame:
    rows = []
    mi = meta.set_index("name")
    for name, g in long_df.groupby("name"):
        s = pd.Series(g["value"].values, index=pd.DatetimeIndex(pd.to_datetime(g["period_end"]))).sort_index()
        h = s[s.index >= pd.Timestamp(since)]
        if h.empty:
            continue
        yago = s.get(_month_end(s.index[-1] - pd.DateOffset(years=1)), np.nan)
        rows.append({"category": mi.loc[name, "category"], "name": name, "star": int(mi.loc[name, "star"]),
                     "unit": mi.loc[name, "unit"], "last_period": s.index[-1].strftime("%Y-%m"), "last": s.iloc[-1],
                     "1y_ago": yago, "pctile_since": round(float((h <= s.iloc[-1]).mean() * 100), 0),
                     "median_since": h.median(), "n_obs": len(h), "series_key": mi.loc[name, "series_key"]})
    if not rows:
        return pd.DataFrame(columns=["category", "name", "star", "unit", "last_period", "last", "1y_ago",
                                     "pctile_since", "median_since", "n_obs", "series_key"])
    return pd.DataFrame(rows).sort_values(["category", "name"]).reset_index(drop=True)



def manual_status(cfg: dict) -> pd.DataFrame:
    raw = Raw.__new__(Raw)
    raw.cfg, raw.log, raw._manual = cfg, [], None
    m = raw.manual()
    rows = []
    specs = [(ser, unit, star, cat, desc) for ser, _, unit, _, _, star, cat, desc in MANUAL_SPECS]
    specs += [(nm, unit, star, cat, f"지표상회 값 대신 (있으면 대용보다 우선) - {desc}") for nm, _, unit, cat, star, desc in PRICE_SPECS]
    for ser, unit, star, cat, desc in specs:
        g = m[m["series"] == ser]
        rows.append({"범주": cat, "series": ser, "단위": unit, "핵심": "★" if star else "", "값 개수": len(g),
                     "처음": g["period_end"].min().strftime("%Y-%m-%d") if len(g) else "",
                     "마지막": g["period_end"].max().strftime("%Y-%m-%d") if len(g) else "", "설명": desc})
    return pd.DataFrame(rows)


def preflight(engine, cfg: dict) -> pd.DataFrame:
    """실행 전 점검 (DB 는 읽기만)."""
    raw = PRaw(engine, cfg, [])
    out = []

    def rec(src, check, status, detail=""):
        out.append({"source": src, "check": check, "status": status, "detail": str(detail)[:300]})

    try:
        srcs = raw.sources()
        for s, why in (("jipyo", "지표상회 엑셀을 paper_price_collector_v1 --import 로 넣으면 HS 후보 선택·대용 맞춤이 됨"),
                       ("recycle", "paper_price_collector_v1 --only recycle (공공데이터포털 키 ODPD, 데이터 3076421 활용신청)"),
                       ("fut", "paper_price_collector_v1 --only fut (SHFE 펄프·인쇄용지 선물)")):
            r = srcs[srcs["source"] == s]
            rec("paper", s, "OK" if len(r) else "WARN",
                f"시리즈 {int(r['series'].iloc[0])}개 {r['first'].iloc[0]:%Y-%m-%d}~{r['last'].iloc[0]:%Y-%m-%d}" if len(r) else why)
        hs_all = sorted({h for _, cands, *_ in CAND_SPECS for hs, _ in cands for h in hs}
                        | {h for _, cands, *_ in PRICE_SPECS for c in cands if c[0] == "trade" for h in c[1]})
        if raw.has(T_TRADE):
            miss = [h for h in hs_all if raw._trade_db(h).empty]
            rec("customs", f"HS {len(hs_all)}개", "OK" if not miss else "WARN",
                f"DB 에 없는 HS {len(miss)}개 -> 관세청 API 로 보충 (수출입 V7 목록에 추가 권장): {', '.join(miss)}" if miss else "모두 DB 에 있음")
        else:
            rec("customs", T_TRADE, "WARN", "표 없음 -> 관세청 API 로만 받음")
        for name, tbl, req, *_ in KOSIS_SPECS:
            s, _, lab, _ = raw.kosis(tbl, req)
            rec("kosis", name, "OK" if s is not None else "WARN", lab)
        p = Path(cfg.get("MANUAL_CSV") or HERE / MANUAL_CSV)
        if p.exists():
            ms = manual_status(cfg)
            filled = ms[ms["값 개수"] > 0]
            rec("manual", MANUAL_CSV, "OK" if len(filled) else "WARN",
                f"{len(filled)}/{len(ms)} 항목 입력됨" + ("" if len(filled) else " (양식만 있음, 선택 항목)"))
        else:
            rec("manual", MANUAL_CSV, "WARN", "파일 없음")
    except Exception as ex:  # noqa: BLE001
        rec("db", "조회", "FAIL", f"{type(ex).__name__}: {ex}")
    for k, nm, why in [("ECOS_KEY", "ECOS", "수입물가 펄프·신용카드 비게 됨"),
                       ("CUSTOMS_KEY", "관세청", "DB 에 없는 HS 는 비게 됨"), ("FRED_KEY", "FRED", "키 없이 fredgraph.csv 로 받음")]:
        rec("keys", nm, "OK" if cfg.get(k) else "WARN", "있음" if cfg.get(k) else f"없음 ({why})")
    return pd.DataFrame(out)


OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Paper_Industry"


def default_out_dir() -> Path:
    import os
    nb = Path(r"C:\Users\82108\OneDrive")
    if nb.exists():
        return nb / OUTPUT_SUBDIR
    for env in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        root = os.environ.get(env)
        if root and Path(root).exists():
            return Path(root) / OUTPUT_SUBDIR
    home = Path.home() / "OneDrive"
    return home / OUTPUT_SUBDIR if home.exists() else HERE / "output"


def _store_module():
    name = find_module("industry_indicator_store_v", _sibling_dirs())
    if name is None:
        raise ImportError("industry_indicator_store_v1.py 를 찾지 못했습니다 (이 폴더 또는 1_Cosmetic 폴더)")
    return importlib.import_module(name)



def save_outputs(result: Dict[str, pd.DataFrame], out_dir: Optional[Path] = None, tag: Optional[str] = None,
                 engine=None, save_db: bool = True) -> Dict[str, Path]:
    """CSV 7종 (series, meta, snapshot, raw, manual, log, calib) + 공용 저장소 DB (중복 방지)."""
    out_dir = Path(out_dir or default_out_dir())
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = tag or _dt.date.today().strftime("%Y%m%d")
    paths = {k: out_dir / f"{FILE_PREFIX}_{k}_{tag}.csv" for k in ("series", "meta", "snapshot", "raw", "manual", "log", "calib")}
    long_df = result["long"].copy()
    long_df["period_end"] = pd.to_datetime(long_df["period_end"]).dt.strftime("%Y-%m-%d")
    long_df[LONG_COLS].to_csv(paths["series"], index=False, encoding="utf-8-sig")
    result["meta"].to_csv(paths["meta"], index=False, encoding="utf-8-sig")
    latest_snapshot(result["long"], result["meta"]).to_csv(paths["snapshot"], index=False, encoding="utf-8-sig")
    result.get("raw", pd.DataFrame()).to_csv(paths["raw"], index=False, encoding="utf-8-sig")
    result.get("manual", pd.DataFrame()).to_csv(paths["manual"], index=False, encoding="utf-8-sig")
    result.get("calib", pd.DataFrame()).to_csv(paths["calib"], index=False, encoding="utf-8-sig")
    log = pd.concat([result["log"].assign(level="source"), result["log_detail"].assign(level="detail")],
                    ignore_index=True, sort=False)
    log.to_csv(paths["log"], index=False, encoding="utf-8-sig")
    if save_db and engine is not None and len(result["long"]):
        st = _store_module().IndicatorStore(engine)
        st.ensure_tables()
        result["db_report"] = st.save(INDUSTRY, result["long"], result["meta"])
    return paths


# =============================================================================
# 7. 지표상회 표 형식
# =============================================================================
JIPYO_ORDER = ["원지-폐지", "폐지_전국평균", "원지", "인쇄용지-펄프", "특수지(감열지)-펄프", "산업용지-폐지,펄프", "화장지-펄프", "펄프",
               "인쇄용지", "특수지(감열지)", "백판지(산업용지)", "화장지", "폐지수입가", "폐지수입량", "펄프수입량", "골판지원지_생산",
               "골판지원지_생산YoY", "골판지원지(골심지)_수출금액", "골판지원지(골심지)_수출금액YoY", "백판지_수출금액", "백판지_수출금액YoY"]


def jipyo_table(result: Dict[str, pd.DataFrame], start: str = "2010-01") -> pd.DataFrame:
    """지표상회 12-1 시트 열 순서 (YoY 는 엔진이 % 로 계산, 지표상회는 소수)."""
    lg = result["long"]
    w = lg[lg["name"].isin(JIPYO_ORDER)].pivot_table(index="period_end", columns="name", values="value", aggfunc="last")
    w.index = pd.to_datetime(w.index).to_period("M").astype(str)
    out = pd.DataFrame(index=w.index)
    for c in JIPYO_ORDER:
        out[c] = w[c] if c in w else np.nan
    return out[out.index >= start].sort_index()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="골판지·제지 업종 지표 생성 (DB 우선, API 보충, 공용 저장소 저장)")
    ap.add_argument("--start", default="2010-01")
    ap.add_argument("--out", default=None)
    ap.add_argument("--db-url", default=None, help="다른 DB (테스트: sqlite:///test.db)")
    ap.add_argument("--dry-run", action="store_true", help="DB 에 아무것도 쓰지 않음 (CSV 만)")
    ap.add_argument("--no-api", action="store_true", help="API 끄기 (DB 에 있는 것만)")
    ap.add_argument("--preflight", action="store_true", help="실행 전 점검만")
    a = ap.parse_args()
    cfg = {"START": a.start, "DB_URL": a.db_url, "DRY_RUN": a.dry_run}
    if a.no_api:
        cfg["API_FILL"] = {"ecos": False, "customs": False, "fred": False}
        cfg["ENABLE"] = {k: True for k in COLLECTORS if k != "stock"}
    load_keys(cfg)
    eng = get_engine(a.db_url)
    if a.preflight:
        print(preflight(eng, cfg).to_string())
        sys.exit(0)
    res = build_paper_indicators(cfg, eng)
    ps = save_outputs(res, a.out, engine=eng, save_db=not a.dry_run)
    for k, p in ps.items():
        print(f"{k:<10} {p}")
