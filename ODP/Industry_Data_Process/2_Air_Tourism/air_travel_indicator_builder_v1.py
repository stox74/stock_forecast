# -*- coding: utf-8 -*-
"""
air_travel_indicator_builder_v1.py -- 항공(+여행) 업종 지표 생성기 (v1, 2026-12-17)

기준: 지표상회 업종지표 '22년 5월호 '2.항공(+3.여행)지표' 시트와 '2-1' 데이터 시트
형식: 화장품 엔진(cosmetics_indicator_builder_v2)과 같은 long format (name, period_end, value) + meta
      반환 dict: long, meta, log, log_detail, choice (후보 중 지표상회 원본과 가장 맞는 것을 고른 기록)

원칙: 'DB 먼저, 없을 때만 API'
  1) investar 에 이미 쌓인 원자료를 읽는다 (다른 수집기가 만든 표를 그대로 사용)
       항공사별 수송통계  kr_airline_traffic + kr_airline_traffic_info        (air_tourism_unified_v4)
                          AIRPORTAL(항공정보포털: 공급석·여객·운항·화물), KAC_AIRPORT(한국공항공사), ODP_B551177(인천공항)
       관광공사 출입국    kr_tourism_visitors_monthly + kr_tourism_country_info (korea_tourism_collect_v2)
                          direction D = 국민 해외관광객(출국자), E = 방한 외래객
       한국은행 거시      bok_economic_indicators (소비자심리지수, 국제유가, 여행비지출전망CSI 가 등록돼 있으면)
       통계청             kr_kosis_series_info + kr_kosis_data (DT_1KC2020 산업별 서비스업생산지수: 항공운송업, 여행사)
       FRED              us_fred_data (있으면) -> 없으면 fredgraph.csv (키 불필요, 반도체 엔진과 같은 방식)
  2) DB 에 없는 월만 API 로 받는다.
       항공 수송통계는 air_tourism_unified_v4 의 수집 함수를 그대로 불러 같은 series_id 규칙으로 원 표에 저장한다
       (DB 에 없는 달만 요청하므로 기존 행은 건드리지 않는다).
       관광(출국자 D, 방한 E)은 원 표에 '없는 행만' 추가한다 (화장품 엔진과 같은 방식).
       ECOS(환율·CSI)·FRED·주가는 원자료 표에 쓰지 않고 지표 저장소에만 둔다.
  3) 계산한 지표는 공용 저장소(industry_indicator_store_v1, kr_industry_indicator_*)에 레시피 키로 저장한다.
       레시피가 같으면 화장품·반도체·건설과 같은 키 -> 업종이 달라도 값은 한 벌만 저장 (중복 적재 없음)
       예) 원/달러 평균 ecos|731Y004|0000001, 소비자심리지수 ecos|511Y002|FME, 방한 외래객 tour|E|ALL

지표 (★ = 가이드 본문이 '가장 중요'로 꼽은 것: 항공사별 승객수·화물·공급석·탑승율, 출국자 수, 하나투어 송출객)
  거시     두바이유(+MoM), 원/달러 기말(+MoM), ★여행비지출전망 CSI (+독자: WTI, 항공유, 원/달러 평균, 원/엔, 소비자심리)
  FSC      ★대한항공 여객·공급석·탑승율·화물 (+독자: 아시아나, FSC 합계, 운항편수, 공항공사 기준 교차검증)
  LCC      ★제주항공 여객·공급석·탑승율·화물 (+독자: 진에어·티웨이·에어부산·에어서울·이스타, LCC 합계, LCC 비중)
  산업     (독자) 국적사 계·전체 합계 여객·공급석·탑승율·화물, 2019년 같은 달 대비 회복률
  여행     ★국내 출국자 수, ★하나투어 송출객 (수동 입력 CSV) (+독자: 방한 외래객, 하나투어 점유율, 서비스업생산지수)
  주가     대한항공, 아시아나, 제주항공, 진에어, 티웨이, 에어부산, 하나투어, 모두투어, 노랑풍선, 참좋은여행 (월말 종가)

같은 지표를 만드는 길이 둘 이상이면(예: 대한항공 여객 = 항공정보포털 vs 인천공항+한국공항공사) 후보로 넣고
지표상회 원본(jipyo_air_travel_ref_v1.csv)과 겹치는 기간에 가장 비슷한 후보를 자동으로 고른다. 고르지 않은
후보 중 지표상회와 정의가 같은 것은 '_공항공사기준' 이름으로 따로 남긴다.

Python 3.9. 코드에 이모지 없음. API 키는 DATA/KEYS.py 의 KEYS (TOUR/ODPD, ECOS_API_KEY/BOK, KOSIS).
"""
from __future__ import annotations

import datetime as _dt
import importlib
import io
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import unquote

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
INDUSTRY = "항공여행"
FILE_PREFIX = "airtravel"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "series_key", "category", "unit", "source", "freq", "description", "star", "grp",
             "jipyo_name", "sort_order"]
REF_CSV = "jipyo_air_travel_ref_v1.csv"
AGENCY_CSV = "travel_agency_input_v1.csv"

# 원자료 표 이름 (다른 수집기와 같은 이름)
T_AIR_I, T_AIR_D = "kr_airline_traffic_info", "kr_airline_traffic"
T_TOUR, T_TOUR_C, T_TOUR_V = "kr_tourism_visitors_monthly", "kr_tourism_country_info", "kr_tourism_visitors_monthly_vintage"
T_KOSIS_I, T_KOSIS_D = "kr_kosis_series_info", "kr_kosis_data"
T_BOK = "bok_economic_indicators"
T_FRED = "us_fred_data"

TOUR_URL = "http://openapi.tour.go.kr/openapi/service/EdrcntTourismStatsService/getEdrcntTourismStatsList"
ECOS_BASE = "https://ecos.bok.or.kr/api"
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"

# =============================================================================
# 0. 지표 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
DER_FLOW = ["yoy", "3m", "3m_yoy"]
AIR_SOURCES = ("AIRPORTAL", "KAC_AIRPORT", "ODP_B551177")
AIR_FIRST_MONTH = {"AIRPORTAL": "2015-01", "KAC_AIRPORT": "2020-01", "ODP_B551177": "2022-01"}
AIR_SRC_ARG = {"AIRPORTAL": "airportal", "KAC_AIRPORT": "kac", "ODP_B551177": "odp"}

# (표시 이름, ICAO(항공정보포털·한국공항공사), IATA(인천공항), 구분, star, 지표상회 이름 접두, 자세히)
AIRLINES = [
    ("대한항공", "KAL", "KE", "FSC", 1, "대한항공", True),
    ("아시아나", "AAR", "OZ", "FSC", 0, None, True),
    ("제주항공", "JJA", "7C", "LCC", 1, "제주항공", True),
    ("진에어", "JNA", None, "LCC", 0, None, False),
    ("티웨이", "TWB", None, "LCC", 0, None, False),
    ("에어부산", "ABL", None, "LCC", 0, None, False),
    ("에어서울", "ASV", None, "LCC", 0, None, False),
    ("이스타", "ESR", None, "LCC", 0, None, False),
    ("에어프레미아", "APZ", None, "HSC", 0, None, False),
]
FSC_CODES = ["KAL", "AAR"]
LCC_CODES = ["JJA", "JNA", "TWB", "ABL", "ASV", "ESR", "EOK", "FGW"]   # 에어로케이, 플라이강원 포함 (에어프레미아 제외)
TOTAL_ROWS = [("국적사", "국적사 계"), ("전체항공사", "전체 합계")]  # AirPortal 합계행 (entity code = 이름)
AP_METRIC = {"pax": "여객(명)", "seat": "공급(석)", "flt": "운항(편)", "cargo": "화물(톤)"}

BOK_NAMES = {  # 지표 -> bok 표 Index_Name 후보 (bok_econ_downloader 의 이름)
    "소비자심리지수": ["소비자심리지수"],
    "국제유가": ["국제유가"],
    "여행비지출전망CSI": ["여행비지출전망CSI", "여행비지출전망_CSI", "여행비 지출전망CSI", "여행비지출전망"],
}
# ECOS 직접 (bok 표에 없을 때). 화장품·반도체와 같은 통계표·항목 -> 같은 레시피 키
ECOS_FIXED = {
    "원달러환율": ("731Y004", "0000001", "평균", "ecos|731Y004|0000001"),
    "원달러환율_기말": ("731Y004", "0000001", "말일", "ecos|731Y004|0000001|eop"),
    "원엔환율_100엔": ("731Y004", "0000002", "평균", "ecos|731Y004|0000002"),
    "여행비지출전망CSI": ("511Y002", "FMCCD", "전체", "ecos|511Y002|FMCCD"),
    "국제유가": ("902Y003", "010101", None, "ecos|902Y003|010101"),
}
FRED_SPECS = [  # name, FRED id, unit, derive, description
    ("WTI", "DCOILWTICO", "USD/bbl", ["yoy"], "WTI 현물 (일별 -> 월평균)"),
    ("항공유_미국걸프", "DJFUELUSGULF", "USD/gal", ["yoy", "mom"], "Kerosene-Type Jet Fuel, U.S. Gulf Coast (일별 -> 월평균)"),
]
DUBAI_FRED = "POILDUBUSDM"   # IMF 두바이유 월평균 (bok '국제유가'가 없을 때 후보)
KOSIS_SERVICE = [  # name, org, tbl, 분류1 이름 후보(공백 무시, 포함 일치)
    ("항공운송업_서비스업생산지수", "101", "DT_1KC2020", ["항공운송업"]),
    ("여행사_서비스업생산지수", "101", "DT_1KC2020", ["여행사및기타여행보조서비스업", "여행사및기타여행보조"]),
]
PRICE_SPECS = [
    ("대한항공_주가", "003490"), ("아시아나항공_주가", "020560"), ("제주항공_주가", "089590"),
    ("진에어_주가", "272450"), ("티웨이항공_주가", "091810"), ("에어부산_주가", "298690"),
    ("하나투어_주가", "039130"), ("모두투어_주가", "080160"), ("노랑풍선_주가", "104620"),
    ("참좋은여행_주가", "094850"),
]
GROUP_OF = {"macro": "유가·환율·심리", "air": "항공", "travel": "여행", "kosis": "여행", "price": "주가"}


# =============================================================================
# 1. 공통 유틸 (화장품 엔진과 같은 규칙)
# =============================================================================
def _norm(s: Any) -> str:
    return re.sub(r"[\s·ㆍ()\[\]_]", "", str(s or "")).lower()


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
    if how == "diff1":
        return f"{name}_전기차", s.diff(), "차이"
    if how == "diff12":
        return f"{name}_전년차", s.diff(12), "%p"
    if how == "vs2019":   # 2019년 같은 달 = 100 (코로나 이전 회복률)
        b = s[s.index.year == 2019]
        base = pd.Series(s.index.month, index=s.index).map(dict(zip(b.index.month, b.values)))
        return f"{name}_2019대비", (s / base * 100.0).where(base > 0), "2019동월=100"
    raise ValueError(f"알 수 없는 파생 방식: {how}")


JIPYO_SPECIAL = {("환율_기말", "mom"): "환율MoM"}


def jipyo_derived(j: str, how: Optional[str]) -> Optional[str]:
    """지표상회 원본의 파생 열 이름 (없으면 None). 원본 YoY·MoM 은 월별 변화율 (CSV 에서는 % 로 환산)."""
    if how is None:
        return j
    if (j, how) in JIPYO_SPECIAL:
        return JIPYO_SPECIAL[(j, how)]
    if how == "yoy":
        return j + "YoY"
    if how == "mom":
        return j + "MoM"
    return None


class SeriesRegistry:
    """수집된 시계열과 메타(레시피 키 포함)를 모으고 파생지표를 붙인다 (화장품 엔진과 같은 구조)."""

    def __init__(self, start: Optional[str] = None):
        self.start = pd.Timestamp(start) if start else None
        self._s: Dict[str, pd.Series] = {}
        self._meta: Dict[str, dict] = {}
        self._order = 0

    def add(self, name: str, s: Optional[pd.Series], recipe: str, category: str, unit: str, source: str,
            derive: Sequence[str] = (), description: str = "", star: int = 0, jipyo: Optional[str] = None,
            derive_star: Sequence[str] = ()) -> int:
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
            j = jipyo_derived(jipyo, how) if jipyo else None
            self._s[nm] = ser
            self._meta[nm] = {"name": nm, "series_key": key, "category": category, "unit": un, "source": source,
                              "freq": "M", "description": description, "grp": category,
                              "star": int(star if how is None else (star and how in derive_star)),
                              "jipyo_name": j, "sort_order": self._order}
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
            r = requests.get(url, params=params, timeout=timeout)
            r.raise_for_status()
            return r
        except Exception as e:
            last = e
            time.sleep(1.5 * (k + 1))
    raise last  # type: ignore


def _key(raw: Optional[str]) -> Optional[str]:
    return unquote(raw) if raw and "%" in raw else raw


def _months(start: str, end: str) -> List[str]:
    p, e, out = pd.Period(start, "M"), pd.Period(end, "M"), []
    while p <= e:
        out.append(p.strftime("%Y%m"))
        p += 1
    return out


def last_month() -> str:
    return (pd.Timestamp.today() - pd.offsets.MonthBegin(1)).strftime("%Y-%m")


def now_kst() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9))).replace(tzinfo=None, microsecond=0)


def _ser(df: pd.DataFrame, date_col: str, val_col: str) -> pd.Series:
    s = pd.Series(pd.to_numeric(df[val_col], errors="coerce").values,
                  index=pd.to_datetime(df[date_col]).map(_month_end))
    return s.dropna().sort_index()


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
    for sub in ("2_Air_Tourism", "1_Cosmetic", "1_Cosmetics"):
        out.append(HERE.parent / sub)
    return out


# =============================================================================
# 2. 원자료 접근 (DB 먼저, API 보충, 원 표에는 없는 행만 추가)
# =============================================================================
TIME_KEYS = {"date", "yyyymm", "year", "month", "년도", "월", "년월", "item_yyyymm", "item_date"}
NAME_KEYS = {"항공사명", "airlinename", "airlinename_kr", "a_airkor", "항공사", "airline_nm"}


class Raw:
    def __init__(self, engine, cfg: dict, log: List[dict]):
        self.e = engine
        self.cfg = cfg
        self.log = log
        self._tables: Optional[set] = None
        self.write_back = bool(cfg.get("WRITE_RAW_BACK", True))
        self.start_fetch = (pd.Timestamp(cfg.get("START", "2010-01")) - pd.DateOffset(years=2)).strftime("%Y-%m")
        self.end_fetch = cfg.get("END") or last_month()
        self._air: Optional[pd.DataFrame] = None

    # ---------------------------------------------------------------- DB 기본
    def q(self, sql: str, **p) -> pd.DataFrame:
        from sqlalchemy import text
        with self.e.connect() as cx:
            return pd.read_sql(text(sql), cx, params=p)

    def has(self, t: str) -> bool:
        if self._tables is None:
            from sqlalchemy import inspect
            self._tables = set(inspect(self.e).get_table_names())
        return t in self._tables

    def note(self, src: str, name: str, status: str, note: str = "") -> None:
        self.log.append({"source": src, "name": name, "status": status, "note": str(note)[:300]})

    def can_write(self) -> bool:
        return self.write_back and not self.cfg.get("DRY_RUN", False)

    def api_on(self, k: str) -> bool:
        return bool(self.cfg.get("API_FILL", {}).get(k, True))

    # ---------------------------------------------------------------- 항공 수송통계
    def airline(self) -> pd.DataFrame:
        """반환: source, metric, code, period_end, value (월별 1행). 같은 시계열이 달마다 다른 series_id 로
        쪼개져 저장된 경우(airline_series_check_v1 에서 확인된 문제)도 (출처, 지표, 항공사) 기준으로 이어 붙인다."""
        if self._air is not None:
            return self._air
        db = pd.DataFrame(columns=["source", "metric", "code", "dims", "period_end", "value", "ts"])
        if self.has(T_AIR_I) and self.has(T_AIR_D):
            ph = ", ".join(f":s{i}" for i in range(len(AIR_SOURCES)))
            raw = self.q(f"""SELECT i.source, i.indicator, i.metric, i.airline_code, i.airline_name, i.dims_json,
                                    d.period_end, d.value, d.last_collected_at AS ts
                             FROM {T_AIR_D} d JOIN {T_AIR_I} i ON i.series_id = d.series_id
                             WHERE i.source IN ({ph})""", **{f"s{i}": s for i, s in enumerate(AIR_SOURCES)})
            if len(raw):
                db = self._air_norm(raw)
        n_db = len(db)
        db = self._air_fill(db)
        db = self._air_stitch(db)
        self._air = db
        for src in AIR_SOURCES:
            g = db[db["source"] == src]
            self.note("air", src, "ok" if len(g) else "empty",
                      f"{g['period_end'].min():%Y-%m}~{g['period_end'].max():%Y-%m}, 항공사 {g['code'].nunique()}개"
                      if len(g) else "DB·API 모두 없음")
        if n_db == 0:
            self.note("air", "DB", "empty", f"{T_AIR_D} 표 없음 또는 비어 있음 -> air_tourism_unified_v4 로 백필 필요")
        return db

    @staticmethod
    def _air_norm(raw: pd.DataFrame) -> pd.DataFrame:
        r = raw.copy()
        ind = r["indicator"].astype(str)
        met = r["metric"] if "metric" in r else pd.Series(None, index=r.index)
        met = met.where(met.notna() & (met.astype(str) != ""), None)
        fallback = np.where(r["source"] == "ODP_B551177",
                            ind.str.replace("icn_airline_pax_", "", regex=False)
                               .str.replace("icn_airline_cargo_tons_", "", regex=False),
                            ind.str.split("_", n=1).str[-1])
        r["metric"] = [m if m is not None else f for m, f in zip(met, fallback)]
        code = r["airline_code"].astype(object).where(r["airline_code"].notna(), "")
        name = r["airline_name"].astype(object).where(r["airline_name"].notna(), "")
        paren = name.astype(str).str.extract(r"\(([^)]+)\)\s*$")[0]
        r["code"] = [str(c).strip() if str(c).strip() else (p if isinstance(p, str) else str(n).strip())
                     for c, p, n in zip(code, paren, name)]
        r["dims"] = [Raw._dims_rest(x) for x in r["dims_json"]]
        r["period_end"] = pd.to_datetime(r["period_end"]).map(_month_end)
        r["value"] = pd.to_numeric(r["value"], errors="coerce")
        r["ts"] = pd.to_datetime(r["ts"], errors="coerce")
        return r[["source", "metric", "code", "dims", "period_end", "value", "ts"]]

    @staticmethod
    def _dims_rest(js) -> str:
        if js is None or (isinstance(js, float) and np.isnan(js)) or str(js).strip() in ("", "nan", "None"):
            return "{}"
        try:
            d = json.loads(js)
        except Exception:
            return str(js)
        if not isinstance(d, dict):
            return str(js)
        d = {k: v for k, v in d.items() if k not in TIME_KEYS and str(k).lower() not in NAME_KEYS}
        return json.dumps(d, ensure_ascii=False, sort_keys=True)

    def _air_stitch(self, db: pd.DataFrame) -> pd.DataFrame:
        if db.empty:
            return pd.DataFrame(columns=["source", "metric", "code", "period_end", "value"])
        db = db.dropna(subset=["value", "period_end"])
        db = db[db["metric"].astype(str).str.upper() != "SEQ"]
        # 같은 (출처, 지표, 항공사)에 시간 외 구분정보가 여러 개면 기간이 가장 긴 것 하나만 쓴다 (합산하지 않음)
        cnt = db.groupby(["source", "metric", "code", "dims"])["period_end"].nunique().reset_index(name="n")
        best = cnt.sort_values("n", ascending=False).drop_duplicates(["source", "metric", "code"])
        multi = cnt.groupby(["source", "metric", "code"]).size()
        multi = multi[multi > 1]
        if len(multi):
            ex = ", ".join(f"{a}/{b}/{c}" for a, b, c in list(multi.index)[:4])
            self.note("air", "구분정보 여러 개", "warn", f"{len(multi)}개 시계열 (예: {ex}) -> 기간이 가장 긴 구분만 사용")
        db = db.merge(best[["source", "metric", "code", "dims"]], on=["source", "metric", "code", "dims"])
        db = db.sort_values("ts").drop_duplicates(["source", "metric", "code", "period_end"], keep="last")
        return db[["source", "metric", "code", "period_end", "value"]].reset_index(drop=True)

    def _air_fill(self, db: pd.DataFrame) -> pd.DataFrame:
        """DB 에 없는 최근 월을 air_tourism_unified_v4 수집 함수로 받는다 (원 표에는 그 모듈의 save_db 로 저장)."""
        if not self.api_on("air"):
            return db
        end = pd.Period(self.end_fetch, "M")
        maxm = int(self.cfg.get("AIR_FILL_MAX_MONTHS", 24))
        plan = {}
        for src in AIR_SOURCES:
            g = db[db["source"] == src]
            first = max(pd.Period(AIR_FIRST_MONTH[src], "M"), pd.Period(self.start_fetch, "M"))
            st = first if g.empty else g["period_end"].max().to_period("M") + 1
            if st > end:
                continue
            if (end - st).n + 1 > maxm:
                self.note("air", f"API 보충 {src}", "warn",
                          f"필요 {(end - st).n + 1}개월 > 한도 {maxm} -> 최근 {maxm}개월만. 과거는 "
                          f"python air_tourism_unified_v4.py --start {st.strftime('%Y%m')} --sources {AIR_SRC_ARG[src]}")
                st = end - (maxm - 1)
            plan[src] = st
        if not plan:
            return db
        mod_name = find_module("air_tourism_unified_v", _sibling_dirs())
        if mod_name is None:
            self.note("air", "API 보충", "skip", "air_tourism_unified_v4.py 를 찾지 못함 (2_Air_Tourism 폴더) -> DB 에 있는 달만 사용")
            return db
        try:
            mod = importlib.import_module(mod_name)
        except Exception as ex:
            self.note("air", "API 보충", "fail", f"{mod_name} import 실패: {type(ex).__name__}: {ex}")
            return db
        frames = []
        for src, st in plan.items():
            args = SimpleNamespace(start=st.strftime("%Y%m"), end=end.strftime("%Y%m"), sources=[AIR_SRC_ARG[src]],
                                   delay=float(self.cfg.get("AIR_DELAY", 1.0)))
            try:
                df, failed = mod.collect(args, None)
            except BaseException as ex:  # collect 는 '모두 미발표'면 SystemExit 를 낸다
                if isinstance(ex, KeyboardInterrupt):
                    raise
                self.note("air", f"API 보충 {src}", "empty" if isinstance(ex, SystemExit) else "fail",
                          f"{st}~{end}: {type(ex).__name__}: {str(ex)[:150]}")
                continue
            if df is None or df.empty:
                continue
            if self.can_write() and not failed:
                try:
                    mod.get_db_engine = lambda: self.e     # 같은 DB 에 저장 (모듈의 series_id 규칙 그대로)
                    mod.save_db(df)
                    self.note("air", f"원 표에 추가 {src}", "ok", f"{st}~{end} ({len(df):,}행, {T_AIR_D}, 기존 달은 요청 안 함)")
                except Exception as ex:
                    self.note("air", f"원 표에 추가 {src}", "fail", f"{type(ex).__name__}: {ex}")
            elif failed:
                self.note("air", f"API 보충 {src}", "partial", f"요청 실패 {failed} -> 원 표에는 쓰지 않고 이번 계산에만 사용")
            frames.append(self._air_from_long(df))
        if frames:
            db = pd.concat([db] + frames, ignore_index=True)
        return db

    @staticmethod
    def _air_from_long(df: pd.DataFrame) -> pd.DataFrame:
        d = df[df["source"].isin(AIR_SOURCES)].copy()
        if d.empty:
            return pd.DataFrame(columns=["source", "metric", "code", "dims", "period_end", "value", "ts"])
        d = d.rename(columns={"entity_code": "airline_code", "entity_name": "airline_name", "extra_json": "dims_json",
                              "date": "period_end"})
        d["metric"] = None
        d["ts"] = pd.Timestamp(now_kst())
        return Raw._air_norm(d)

    def air_series(self, source: str, metric: str, code: str) -> Optional[pd.Series]:
        a = self.airline()
        g = a[(a["source"] == source) & (a["metric"] == metric) & (a["code"] == code)]
        if g.empty:
            return None
        return pd.Series(g["value"].values, index=g["period_end"]).sort_index()

    # ---------------------------------------------------------------- 관광 (출국 D / 방한 E)
    def tour(self, direction: str) -> pd.DataFrame:
        """반환: period_end, nat_code, country, visitors, excl. DB 에 없는 달은 API 로 받아 원 표에 추가."""
        db = pd.DataFrame(columns=["period_end", "nat_code", "country", "visitors", "excl"])
        if self.has(T_TOUR) and self.has(T_TOUR_C):
            db = self.q(f"""SELECT d.period_end, d.nat_code, c.country_name AS country, d.visitors,
                                   c.exclude_from_total AS excl
                            FROM {T_TOUR} d JOIN {T_TOUR_C} c ON c.nat_code = d.nat_code
                            WHERE d.direction = :d""", d=direction)
            db["period_end"] = pd.to_datetime(db["period_end"]).map(_month_end)
            db["country"] = db["country"].astype(str).str.replace(r"\s+", "", regex=True)
        have = set(db["period_end"].dt.strftime("%Y%m")) if len(db) else set()
        want = [m for m in _months(self.start_fetch, self.end_fetch) if m not in have]
        if want and self.api_on("tour"):
            key = _key(self.cfg.get("TOUR_KEY"))
            if not key:
                self.note("tour", f"API 보충 {direction}", "skip", f"빈 달 {len(want)}개, TOUR 키 없음")
            else:
                api = self._tour_api(key, want, direction)
                if len(api):
                    self._tour_write(api, direction)
                    db = pd.concat([db, api], ignore_index=True)
        lab = "국민 해외관광객(출국)" if direction == "D" else "방한 외래객"
        self.note("tour", lab, "ok" if len(db) else "empty",
                  f"DB {len(have)}개월" + (f", DB 에 없는 달 {len(want)}개 " + ("API 로 요청" if self.api_on("tour") else
                                                                         "(API 보충 꺼짐)") if want else ""))
        if direction == "D" and len(db):
            names = sorted(db.loc[db["excl"].fillna(0).astype(int) == 0, "country"].unique())
            self.note("tour", "출국자 구성 행", "ok", f"합산 대상 {len(names)}개: {names[:8]}")
        return db

    def _tour_api(self, key: str, months: List[str], direction: str) -> pd.DataFrame:
        recs, errs = [], []
        for ym in months:
            try:
                r = _http_get(TOUR_URL, {"serviceKey": key, "YM": ym, "ED_CD": direction, "numOfRows": 1000, "pageNo": 1},
                              timeout=20)
                root = ET.fromstring(r.content)
                if root.tag.endswith("OpenAPI_ServiceResponse"):
                    raise RuntimeError(root.findtext(".//returnAuthMsg") or "인증 오류")
                for it in root.iter("item"):
                    d = {ch.tag: (ch.text or "").strip() for ch in it}
                    if d.get("natCd") and d.get("num"):
                        recs.append({"period_end": _month_end(pd.Timestamp(f"{ym[:4]}-{ym[4:]}-01")),
                                     "nat_code": d["natCd"], "country_raw": d.get("natKorNm", ""),
                                     "country": re.sub(r"\s+", "", d.get("natKorNm", "")),
                                     "visitors": float(str(d["num"]).replace(",", "")), "excl": 0})
            except Exception as e:
                errs.append(f"{ym}:{type(e).__name__}")
            time.sleep(0.15)
        if errs:
            self.note("tour", f"API 보충 {direction}", "partial", f"실패 {len(errs)}개월 예: {errs[:3]}")
        return pd.DataFrame(recs)

    def _tour_write(self, api: pd.DataFrame, direction: str) -> None:
        if not (self.can_write() and self.has(T_TOUR) and self.has(T_TOUR_C)):
            return
        from sqlalchemy import text
        ts = now_kst()
        have_c = set(self.q(f"SELECT nat_code FROM {T_TOUR_C}")["nat_code"].astype(str))
        have_d = self.q(f"SELECT nat_code, period_end FROM {T_TOUR} WHERE direction=:d AND period_end >= :a",
                        d=direction, a=api["period_end"].min().date())
        have_d = set(zip(have_d["nat_code"].astype(str), pd.to_datetime(have_d["period_end"]).map(_month_end)))
        new_c = api.drop_duplicates("nat_code", keep="last")
        new_c = new_c[~new_c["nat_code"].astype(str).isin(have_c)]
        rows = api[[(str(a), b) not in have_d for a, b in zip(api["nat_code"], api["period_end"])]]
        with self.e.begin() as cx:
            for r in new_c.itertuples(index=False):
                cx.execute(text(f"""INSERT INTO {T_TOUR_C} (nat_code, country_name, country_name_raw, exclude_from_total,
                                    first_collected_at, last_collected_at) VALUES (:n, :c, :r, 0, :t, :t)"""),
                           {"n": r.nat_code, "c": r.country, "r": r.country_raw, "t": ts})
            if len(rows):
                p = [{"d": direction, "n": r.nat_code, "p": r.period_end.date(), "v": int(r.visitors), "t": ts}
                     for r in rows.itertuples(index=False)]
                cx.execute(text(f"""INSERT INTO {T_TOUR} (direction, nat_code, period_end, freq, visitors,
                                    first_collected_at, last_collected_at) VALUES (:d, :n, :p, 'M', :v, :t, :t)"""), p)
                if self.has(T_TOUR_V):
                    cx.execute(text(f"""INSERT INTO {T_TOUR_V} (direction, nat_code, period_end, visitors, change_type,
                                        collected_at) VALUES (:d, :n, :p, :v, 'new', :t)"""), p)
        self.note("tour", f"원 표에 추가 {direction}", "ok",
                  f"{T_TOUR} 새 행 {len(rows)}, 국적 {len(new_c)} (기존 행은 건드리지 않음)")

    # ---------------------------------------------------------------- 한국은행 (bok 표)
    def bok(self, names: Sequence[str]) -> Tuple[Optional[pd.Series], str]:
        if not self.has(T_BOK):
            return None, ""
        for n in names:
            d = self.q(f"SELECT Date, Value FROM {T_BOK} WHERE Index_Name = :n", n=n)
            if len(d):
                s = _ser(d, "Date", "Value")
                self.note("bok", n, "ok", f"DB {len(s)}개월 (~{s.index.max():%Y-%m})")
                return s, n
        return None, ""

    # ---------------------------------------------------------------- ECOS (직접)
    def ecos(self, stat: str, item1: str, item2_kw: Optional[str]) -> Tuple[Optional[pd.Series], str]:
        key = self.cfg.get("ECOS_KEY")
        if not key:
            return None, "ECOS 키 없음"
        try:
            rows = ecos_call(key, "StatisticSearch", stat, "M", pd.Timestamp(self.start_fetch).strftime("%Y%m"),
                             pd.Timestamp(self.end_fetch).strftime("%Y%m"), item1)
            df = pd.DataFrame(rows)
            if df.empty:
                return None, "응답 없음"
            label = str(df.get("ITEM_NAME1", pd.Series([""])).iloc[0])
            if item2_kw and "ITEM_NAME2" in df and df["ITEM_NAME2"].notna().any():
                m = df["ITEM_NAME2"].map(_norm).str.contains(_norm(item2_kw), regex=False)
                if m.any():
                    df = df[m]
                    label += " / " + str(df["ITEM_NAME2"].iloc[0])
            if "ITEM_CODE2" in df and df.groupby("TIME").size().max() > 1:
                df = df[df["ITEM_CODE2"] == df["ITEM_CODE2"].iloc[0]]
            idx = [_month_end(pd.Timestamp(f"{str(t)[:4]}-{str(t)[4:6]}-01")) for t in df["TIME"]]
            s = pd.Series(pd.to_numeric(df["DATA_VALUE"], errors="coerce").values, index=pd.DatetimeIndex(idx)).sort_index()
            return s, label
        except Exception as ex:
            return None, f"{type(ex).__name__}: {ex}"

    # ---------------------------------------------------------------- FRED
    def fred(self, sid: str) -> Tuple[Optional[pd.Series], str]:
        """us_fred_data(FRED_data_by_FDR_v3) 에 최신 값이 있으면 그것, 아니면 fredgraph.csv. 월평균."""
        end = pd.Period(self.end_fetch, "M")
        if self.has(T_FRED):
            try:
                d = self.q(f"SELECT period_end, value FROM {T_FRED} WHERE series_id = :s", s=sid)
                if len(d):
                    raw = pd.Series(pd.to_numeric(d["value"], errors="coerce").values, index=pd.to_datetime(d["period_end"]))
                    s = raw.dropna().groupby(raw.dropna().index.map(_month_end)).mean()
                    if len(s) and s.index.max().to_period("M") >= end - 2:
                        return s, f"DB {T_FRED}"
            except Exception:
                pass
        if not self.api_on("fred"):
            return None, "DB 에 없음 (API 꺼짐)"
        try:
            return fetch_fred(sid, self.start_fetch + "-01"), "fredgraph.csv"
        except Exception as ex:
            return None, f"{type(ex).__name__}: {ex}"

    # ---------------------------------------------------------------- KOSIS (DB)
    def kosis_service(self, org: str, tbl: str, c1_kw: Sequence[str]) -> Tuple[Optional[pd.Series], str, str]:
        if not (self.has(T_KOSIS_I) and self.has(T_KOSIS_D)):
            return None, "", f"{T_KOSIS_I} 없음"
        info = self.q(f"""SELECT series_id, itm_id, itm_name, c1_code, c1_name, c2_name, unit FROM {T_KOSIS_I}
                          WHERE org_id = :o AND tbl_id = :t""", o=org, t=tbl)
        if info.empty:
            return None, "", f"{tbl} 가 DB 에 없음 -> KOSIS_API 등록표 service_production_index_by_industry 실행"
        info["n1"] = info["c1_name"].map(_norm)
        hit = info[info["n1"].apply(lambda x: any(_norm(k) in x for k in c1_kw))]
        if hit.empty:
            return None, "", f"분류 {c1_kw[0]} 없음 (예: {info['c1_name'].dropna().unique()[:6].tolist()})"

        txt = lambda v: str(v) if isinstance(v, str) else ""

        def rank(r):  # 불변지수 원지수 우선, 계절조정은 뒤로
            nm = _norm(txt(r["itm_name"]) + txt(r["c2_name"]))
            return (0 if "불변" in nm else 1) + (2 if "계절" in nm else 0) + (0.5 if len(_norm(r["c1_name"])) > 30 else 0)
        hit = hit.assign(_r=hit.apply(rank, axis=1)).sort_values("_r")
        h = hit.iloc[0]
        d = self.q(f"SELECT period_end, value FROM {T_KOSIS_D} WHERE series_id = :s", s=h["series_id"])
        if d.empty:
            return None, "", f"{h['series_id']} 값 없음"
        c2 = txt(h["c2_name"])
        return (_ser(d, "period_end", "value"), f"kosis|{org}/{tbl}|{h['itm_id']}|{h['c1_code']}",
                f"KOSIS {org}/{tbl} {h['c1_name']} / {txt(h['itm_name'])}" + (f" / {c2}" if c2 else ""))

    # ---------------------------------------------------------------- 수동 입력 (여행사 송출객)
    def agency(self) -> pd.DataFrame:
        p = self.cfg.get("AGENCY_CSV")
        cands = [Path(p) if p else None, HERE / AGENCY_CSV, Path.cwd() / AGENCY_CSV]
        path = next((c for c in cands if c is not None and c.exists()), None)
        if path is None:
            self.note("travel", AGENCY_CSV, "empty", f"파일 없음 -> {HERE} 에 두세요 (하나투어 송출객 수동 입력)")
            return pd.DataFrame(columns=["period_end", "company", "metric", "value"])
        d = pd.read_csv(path, encoding="utf-8-sig")
        d["period_end"] = pd.to_datetime(d["period_end"]).map(_month_end)
        d["value"] = pd.to_numeric(d["value"], errors="coerce")
        d = d.dropna(subset=["value"])
        self.note("travel", AGENCY_CSV, "ok", f"{path} | " + ", ".join(
            f"{c}/{m} {g['period_end'].min():%Y-%m}~{g['period_end'].max():%Y-%m}"
            for (c, m), g in d.groupby(["company", "metric"])))
        return d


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


def fetch_fred(series_id: str, start: str = "2005-01-01") -> pd.Series:
    """반도체 엔진과 같은 방식: fredgraph.csv (키 불필요), 월평균."""
    r = _http_get(FRED_CSV, {"id": series_id, "cosd": start}, timeout=40)
    df = pd.read_csv(io.StringIO(r.text))
    df.columns = ["date", "value"]
    s = pd.Series(pd.to_numeric(df["value"], errors="coerce").values, index=pd.to_datetime(df["date"])).dropna()
    return s.groupby(s.index.map(_month_end)).mean()


# =============================================================================
# 3. 지표상회 원본과 비교해 후보 고르기 (화장품 엔진과 같은 규칙)
# =============================================================================
CHOICE_COLS = ["name", "candidate", "picked", "n", "corr", "mape", "scale", "grade"]


def find_ref(path: Optional[Path] = None) -> Optional[Path]:
    for p in [Path(path) if path else None, HERE / REF_CSV, Path.cwd() / REF_CSV]:
        if p is not None and p.exists():
            return p
    return None


def load_ref(path: Optional[Path] = None, quiet: bool = False) -> Dict[str, pd.Series]:
    p = find_ref(path)
    if p is None:
        if not quiet:
            print(f"    [경고] 지표상회 원본 {REF_CSV} 를 찾지 못했습니다 -> 후보는 첫 번째로 고정, 유사도 비교 생략. "
                  f"이 파일을 {HERE} 에 두세요")
        return {}
    d = pd.read_csv(p, encoding="utf-8-sig")
    d["period_end"] = pd.to_datetime(d["period_end"])
    return {n: pd.Series(g["value"].values, index=g["period_end"]).sort_index() for n, g in d.groupby("name")}


def similarity(ours: pd.Series, ref: pd.Series, allow_scale: bool = True) -> dict:
    """겹치는 기간 상관·MAPE. 단위가 10의 거듭제곱만큼 다르면 맞춘 뒤 계산. 등급 A~D."""
    j = pd.concat([ours, ref], axis=1, join="inner").dropna()
    j = j.iloc[:-1] if len(j) > 13 else j          # 원본 마지막 달은 추정치(노란색)라 제외
    if len(j) < 12:
        return {"n": len(j), "corr": np.nan, "mape": np.nan, "scale": 1.0, "grade": "-"}
    a, b = j.iloc[:, 0], j.iloc[:, 1]
    scale = 1.0
    if allow_scale and (a.abs() > 0).all() and (b.abs() > 0).all():
        k = np.round(np.log10(np.median(b.abs() / a.abs())))
        scale = float(10 ** k) if abs(k) >= 1 else 1.0
    a = a * scale
    corr = float(a.corr(b))
    mape = float(np.median(np.abs(a - b) / np.maximum(np.abs(b), 1e-9)) * 100)
    g = "A" if corr >= 0.98 and mape <= 5 else "B" if corr >= 0.95 and mape <= 15 else "C" if corr >= 0.85 else "D"
    return {"n": len(j), "corr": round(corr, 4), "mape": round(mape, 2), "scale": scale, "grade": g}


def _score(sim: dict) -> float:
    if sim.get("grade", "-") == "-":
        return -9.0
    return sim["corr"] - min(sim["mape"], 100) / 100.0


def choose(name: str, cands: List[dict], jipyo: Optional[str], ref: Dict[str, pd.Series], choice: List[dict]) -> int:
    """cands: [{label, s, ...}] -> 고른 번호. 원본이 없거나 후보가 하나면 0 (단, 비어 있는 후보는 건너뜀)."""
    sims = [similarity(c["s"], ref[jipyo]) if (jipyo and jipyo in ref) else {} for c in cands]
    if any(sims):
        pick = int(np.argmax([_score(x) if x else -9 for x in sims]))
    else:
        pick = 0
    if len(cands) > 1 or sims[0]:
        blank = {"n": 0, "corr": np.nan, "mape": np.nan, "scale": 1.0, "grade": "-"}
        for i, c in enumerate(cands):
            choice.append({"name": name, "candidate": c["label"], "picked": i == pick, **(sims[i] or blank)})
    return pick


# =============================================================================
# 4. 지표 만들기
# =============================================================================
def build_macro(reg: SeriesRegistry, raw: Raw, cfg: dict, ref: Dict[str, pd.Series], choice: List[dict]) -> int:
    n = 0
    # --- 두바이유: bok '국제유가'(ECOS 902Y003/010101) 또는 FRED 두바이 월평균 중 원본과 더 비슷한 것
    cands = []
    s, nm = raw.bok(BOK_NAMES["국제유가"])
    if s is None and raw.api_on("ecos"):
        st, it, i2, _ = ECOS_FIXED["국제유가"]
        s, lab = raw.ecos(st, it, i2)
        nm = f"ECOS {lab}" if s is not None else ""
    if s is not None:
        cands.append({"label": f"ECOS 902Y003/010101 ({nm})", "s": s, "recipe": ECOS_FIXED["국제유가"][3],
                      "src": f"한국은행 {nm}"})
    f, how = raw.fred(DUBAI_FRED)
    if f is not None:
        cands.append({"label": f"FRED {DUBAI_FRED}", "s": f, "recipe": f"fred|{DUBAI_FRED}", "src": f"FRED {DUBAI_FRED} ({how})"})
    if cands:
        k = choose("두바이유", cands, "두바이유", ref, choice)
        c = cands[k]
        n += reg.add("두바이유", c["s"], c["recipe"], "유가·환율·심리", "USD/bbl", c["src"], ["mom", "yoy"],
                     f"두바이유 월평균 ({c['label']}). 지표상회 원본은 매월 1일 값", 0, "두바이유")
        raw.note("macro", "두바이유", "ok", c["label"])
    else:
        raw.note("macro", "두바이유", "fail", "bok '국제유가'·ECOS·FRED 모두 없음")
    # --- FRED 독자
    for name, sid, unit, der, desc in cfg.get("FRED_SPECS", FRED_SPECS):
        s, how = raw.fred(sid)
        if s is not None:
            n += reg.add(name, s, f"fred|{sid}", "유가·환율·심리", unit, f"FRED {sid}", der, desc)
            raw.note("macro", name, "ok", f"{sid} ({how})")
        else:
            raw.note("macro", name, "fail", f"{sid}: {how}")
    # --- 환율 (ECOS 731Y004). 기말 = 지표상회 '환율_기말', 평균 = 화장품·반도체와 같은 키
    for name, unit, der, j, star in [("원달러환율_기말", "원", ["mom", "yoy"], "환율_기말", 0),
                                     ("원달러환율", "원", ["yoy"], None, 0),
                                     ("원엔환율_100엔", "원", ["yoy"], None, 0)]:
        st, it, i2, recipe = ECOS_FIXED[name]
        s, lab = raw.ecos(st, it, i2) if raw.api_on("ecos") else (None, "API 꺼짐")
        if s is not None and len(s):
            n += reg.add(name, s, recipe, "유가·환율·심리", unit, f"ECOS {st}/{it}", der, lab, star, j)
            raw.note("ecos", name, "ok", f"{st}/{it} {lab}")
        else:
            raw.note("ecos", name, "fail", f"{st}/{it}: {lab}")
    # --- 여행비 지출전망 CSI (선행지표, ★)
    s, nm = raw.bok(BOK_NAMES["여행비지출전망CSI"])
    src = f"한국은행 ({T_BOK} '{nm}')"
    if s is None and raw.api_on("ecos"):
        st, it, i2, _ = ECOS_FIXED["여행비지출전망CSI"]
        s, lab = raw.ecos(st, it, i2)
        src = f"ECOS {st}/{it} {lab}"
        raw.note("ecos", "여행비지출전망CSI", "ok" if s is not None else "fail",
                 lab + " (bok 표에 없음 -> ECOS 직접. economy_index_codes 에 등록 권장)")
    if s is not None and len(s):
        n += reg.add("여행비지출전망_CSI", s, ECOS_FIXED["여행비지출전망CSI"][3], "유가·환율·심리", "지수", src,
                     ["diff1", "yoy"], "소비자동향조사 여행비 지출전망 CSI (전체). 100 위 = 늘리겠다는 응답 우세", 1,
                     "여행비지출전망_CSI")
    # --- 소비자심리지수 (화장품과 같은 키)
    s, nm = raw.bok(BOK_NAMES["소비자심리지수"])
    if s is not None:
        n += reg.add("소비자심리지수", s, "ecos|511Y002|FME", "유가·환율·심리", "2003~2021=100", f"한국은행 ({T_BOK})",
                     ["diff1"], "소비자심리지수")
    return n


def _airline_def(raw: Raw, icao: str, iata: Optional[str]) -> Dict[str, Optional[pd.Series]]:
    """항공정보포털(AP) 기준과 인천공항+한국공항공사(공항공사) 기준 원계열."""
    ap = {k: raw.air_series("AIRPORTAL", m, icao) for k, m in AP_METRIC.items()}
    out = {f"ap_{k}": v for k, v in ap.items()}
    out["apt_pax"] = out["apt_cargo"] = None
    if iata:
        icn_p = raw.air_series("ODP_B551177", "passenger", iata)
        icn_c = raw.air_series("ODP_B551177", "baggage", iata)     # 인천공항 API 의 화물(톤)은 baggage 라는 이름
        k = {m: raw.air_series("KAC_AIRPORT", m, icao) for m in ("S_FPI", "S_FPO", "S_FFI", "S_FFO", "S_BFI", "S_BFO")}
        if icn_p is not None and k["S_FPI"] is not None and k["S_FPO"] is not None:
            out["apt_pax"] = pd.concat([icn_p, k["S_FPI"], k["S_FPO"]], axis=1).dropna().sum(axis=1)
        if icn_c is not None and all(k[m] is not None for m in ("S_FFI", "S_FFO", "S_BFI", "S_BFO")):
            kac = pd.concat([k[m] for m in ("S_FFI", "S_FFO", "S_BFI", "S_BFO")], axis=1).dropna().sum(axis=1) / 1000.0
            out["apt_cargo"] = pd.concat([icn_c, kac], axis=1).dropna().sum(axis=1)
    return out


def _ratio(a: Optional[pd.Series], b: Optional[pd.Series], mult: float = 100.0) -> Optional[pd.Series]:
    if a is None or b is None:
        return None
    j = pd.concat([a, b], axis=1).dropna()
    j = j[j.iloc[:, 1] > 0]
    return (j.iloc[:, 0] / j.iloc[:, 1] * mult) if len(j) else None


def build_air(reg: SeriesRegistry, raw: Raw, cfg: dict, ref: Dict[str, pd.Series], choice: List[dict]) -> int:
    a = raw.airline()
    if a.empty:
        return 0
    n = 0
    flow_der = DER_FLOW + ["vs2019"]
    for name, icao, iata, grp, star, jp, detail in cfg.get("AIRLINES", AIRLINES):
        d = _airline_def(raw, icao, iata)
        cat = f"항공_{grp}"
        # 여객: 항공정보포털 vs 공항공사(지표상회 정의) 중 원본과 가까운 것
        cands = []
        if d["ap_pax"] is not None:
            cands.append({"label": "항공정보포털 여객(명)", "s": d["ap_pax"], "recipe": f"airportal|{icao}|pax",
                          "src": "항공정보포털 (AIRPORTAL)", "alt": False})
        if d["apt_pax"] is not None:
            cands.append({"label": "인천공항+한국공항공사 유임여객", "s": d["apt_pax"], "recipe": f"aptsum|{icao}|pax",
                          "src": "인천공항(ODP)+한국공항공사(KAC)", "alt": True})
        if cands:
            k = choose(f"{name}_여객자수", cands, f"{jp}_여객자수" if jp else None, ref, choice)
            c = cands[k]
            n += reg.add(f"{name}_여객자수", c["s"], c["recipe"], cat, "명", c["src"], flow_der,
                         f"{c['label']} ({icao})", star, f"{jp}_여객자수" if jp else None, derive_star=["yoy"])
            for i, o in enumerate(cands):
                if i != k and o["alt"]:
                    n += reg.add(f"{name}_여객자수_공항공사기준", o["s"], o["recipe"], cat, "명", o["src"], ["yoy"],
                                 "지표상회 정의 (인천공항 + 한국공항공사 도착·출발 유임여객). 인천공항 API 가 2022-01 부터라 짧음")
        # 공급석·탑승율 (항공정보포털, 같은 범위끼리 나눔)
        if d["ap_seat"] is not None:
            n += reg.add(f"{name}_공급석", d["ap_seat"], f"airportal|{icao}|seat", cat, "석", "항공정보포털 (AIRPORTAL)",
                         ["yoy", "3m_yoy", "vs2019"], f"항공정보포털 공급(석) ({icao}). 지표상회 원본과 집계 범위가 달라 수준 차이 있음",
                         star, f"{jp}_공급석" if jp else None)
            lf = _ratio(d["ap_pax"], d["ap_seat"])
            n += reg.add(f"{name}_탑승율", lf, f"calc|ratio|airportal|{icao}|pax|seat", cat, "%", "계산 (항공정보포털)",
                         ["diff12"], "여객(명) / 공급(석) x 100, 같은 출처끼리", star, f"{jp}_탑승율" if jp else None)
        # 화물
        cands = []
        if d["ap_cargo"] is not None:
            cands.append({"label": "항공정보포털 화물(톤)", "s": d["ap_cargo"], "recipe": f"airportal|{icao}|cargo",
                          "src": "항공정보포털 (AIRPORTAL)", "alt": False})
        if d["apt_cargo"] is not None:
            cands.append({"label": "인천공항 화물+한국공항공사 화물·수하물", "s": d["apt_cargo"], "recipe": f"aptsum|{icao}|cargo",
                          "src": "인천공항(ODP)+한국공항공사(KAC)", "alt": True})
        if cands and (detail or grp == "FSC"):
            k = choose(f"{name}_화물", cands, f"{jp}_화물" if jp else None, ref, choice)
            c = cands[k]
            n += reg.add(f"{name}_화물", c["s"], c["recipe"], cat, "톤", c["src"], DER_FLOW,
                         f"{c['label']} ({icao})", star, f"{jp}_화물" if jp else None, derive_star=["yoy"])
            for i, o in enumerate(cands):
                if i != k and o["alt"]:
                    n += reg.add(f"{name}_화물_공항공사기준", o["s"], o["recipe"], cat, "톤", o["src"], ["yoy"],
                                 "지표상회 정의 (인천공항 화물톤 + 한국공항공사 화물·수하물 kg/1000)")
        if detail and d["ap_flt"] is not None:
            n += reg.add(f"{name}_운항편수", d["ap_flt"], f"airportal|{icao}|flt", cat, "편", "항공정보포털 (AIRPORTAL)",
                         ["yoy"], f"항공정보포털 운항(편) ({icao})")
    # --- 그룹 합계 (FSC, LCC) 와 산업 전체
    def gsum(metric: str, codes: Sequence[str]) -> Tuple[Optional[pd.Series], List[str]]:
        parts = {c: raw.air_series("AIRPORTAL", metric, c) for c in codes}
        parts = {c: s for c, s in parts.items() if s is not None}
        if not parts:
            return None, []
        return pd.concat(parts.values(), axis=1).sum(axis=1, min_count=1), sorted(parts)
    for gname, codes in [("FSC", cfg.get("FSC_CODES", FSC_CODES)), ("LCC", cfg.get("LCC_CODES", LCC_CODES))]:
        pax, used = gsum(AP_METRIC["pax"], codes)
        seat, _ = gsum(AP_METRIC["seat"], codes)
        cargo, _ = gsum(AP_METRIC["cargo"], codes)
        tag = "+".join(sorted(codes))
        desc = f"항공정보포털 {gname} 합계 ({', '.join(used)})"
        n += reg.add(f"{gname}_여객자수", pax, f"airportal|SUM:{tag}|pax", "항공_산업", "명", "항공정보포털 (AIRPORTAL)",
                     flow_der, desc)
        n += reg.add(f"{gname}_공급석", seat, f"airportal|SUM:{tag}|seat", "항공_산업", "석", "항공정보포털 (AIRPORTAL)",
                     ["yoy", "vs2019"], desc)
        n += reg.add(f"{gname}_탑승율", _ratio(pax, seat), f"calc|ratio|airportal|SUM:{tag}|pax|seat", "항공_산업", "%",
                     "계산 (항공정보포털)", ["diff12"], desc)
        n += reg.add(f"{gname}_화물", cargo, f"airportal|SUM:{tag}|cargo", "항공_산업", "톤", "항공정보포털 (AIRPORTAL)",
                     ["yoy", "3m_yoy"], desc)
    for gname, code in TOTAL_ROWS:
        pax = raw.air_series("AIRPORTAL", AP_METRIC["pax"], code)
        seat = raw.air_series("AIRPORTAL", AP_METRIC["seat"], code)
        cargo = raw.air_series("AIRPORTAL", AP_METRIC["cargo"], code)
        desc = f"항공정보포털 합계행 '{code}'"
        n += reg.add(f"{gname}_여객자수", pax, f"airportal|{code}|pax", "항공_산업", "명", "항공정보포털 (AIRPORTAL)",
                     flow_der, desc)
        n += reg.add(f"{gname}_공급석", seat, f"airportal|{code}|seat", "항공_산업", "석", "항공정보포털 (AIRPORTAL)",
                     ["yoy", "vs2019"], desc)
        n += reg.add(f"{gname}_탑승율", _ratio(pax, seat), f"calc|ratio|airportal|{code}|pax|seat", "항공_산업", "%",
                     "계산 (항공정보포털)", ["diff12"], desc)
        n += reg.add(f"{gname}_화물", cargo, f"airportal|{code}|cargo", "항공_산업", "톤", "항공정보포털 (AIRPORTAL)",
                     ["yoy", "3m_yoy"], desc)
    lcc, nat = reg.get("LCC_여객자수"), reg.get("국적사_여객자수")
    if lcc is not None and nat is not None:
        n += reg.add("LCC_여객비중", _ratio(lcc, nat), "calc|share|airportal|LCC|국적사 계|pax", "항공_산업", "%", "계산",
                     ["diff12"], "LCC 여객 / 국적사 계 여객 x 100")
    return n


def build_travel(reg: SeriesRegistry, raw: Raw, cfg: dict, ref: Dict[str, pd.Series], choice: List[dict]) -> int:
    n = 0
    # --- 국민 해외관광객 (출국자) ★
    d = raw.tour("D")
    if len(d):
        d = d[d["excl"].fillna(0).astype(int) == 0]
        s = d.groupby("period_end")["visitors"].sum(min_count=1)
        choose("국내_출국자수", [{"label": "관광공사 국민해외관광객 (D)", "s": s}], "국내_출국자수", ref, choice)
        n += reg.add("국내_출국자수", s, "tour|D|ALL", "여행", "명", "관광공사 국민해외관광객", DER_FLOW + ["vs2019"],
                     "출입국관광통계 국민 해외관광객 (ED_CD=D) 전체", 1, "국내_출국자수", derive_star=["yoy"])
    # --- 방한 외래객 (화장품과 같은 키 tour|E|ALL -> DB 에는 한 벌)
    e = raw.tour("E")
    if len(e):
        e = e[e["excl"].fillna(0).astype(int) == 0]
        wide = e.pivot_table(index="period_end", columns="country", values="visitors", aggfunc="sum")
        n += reg.add("외래객_입국자_전체", wide.sum(axis=1, min_count=1), "tour|E|ALL", "여행", "명", "관광공사 방한외래객",
                     DER_FLOW + ["vs2019"], "국적: ALL")
    out_, in_ = reg.get("국내_출국자수"), reg.get("외래객_입국자_전체")
    if out_ is not None and in_ is not None:
        n += reg.add("출국자_입국자_비율", _ratio(out_, in_, 1.0), "calc|ratio|tour|D|ALL|tour|E|ALL", "여행", "배", "계산",
                     [], "국민 출국자 / 방한 외래객 (1 위 = 내보내는 여행이 더 많음, 원화 강세·경기 호조기에 상승)")
    # --- 여행사 송출객 (수동 입력 CSV) ★
    ag = raw.agency()
    for comp, g in ag.groupby("company"):
        for metric, gg in g.groupby("metric"):
            s = pd.Series(gg["value"].values, index=gg["period_end"]).sort_index()
            s = s[~s.index.duplicated(keep="last")]
            nm = f"{comp}_{metric}"
            jp = nm if nm in ref else None
            choose(nm, [{"label": f"수동 입력 {AGENCY_CSV}", "s": s}], jp, ref, choice)
            n += reg.add(nm, s, f"manual|{comp}|{metric}", "여행", "명", f"수동 입력 ({AGENCY_CSV})",
                         DER_FLOW + ["vs2019"], f"{comp} {metric} (IR·보도자료 월별 값을 CSV 에 입력)",
                         1 if comp == "하나투어" else 0, jp, derive_star=["yoy"])
            if comp == "하나투어" and metric == "송출객수" and pd.Timestamp("2014-01-31") in s.index:
                n += reg.add("하나투어_송출지수", s / s.loc[pd.Timestamp("2014-01-31")] * 100,
                             f"calc|index2014m1|manual|{comp}|{metric}", "여행", "2014-01=100", "계산", [],
                             "지표상회 정의: 2014년 1월 = 100", 0, "하나투어_송출지수")
            if out_ is not None and metric == "송출객수":
                n += reg.add(f"{comp}_출국자점유율", _ratio(s, out_), f"calc|share|manual|{comp}|{metric}|tour|D|ALL",
                             "여행", "%", "계산", ["diff12"], f"{comp} 송출객 / 국민 출국자 x 100")
    # --- 통계청 서비스업생산지수 (DB)
    for name, org, tbl, kw in cfg.get("KOSIS_SERVICE", KOSIS_SERVICE):
        s, recipe, src = raw.kosis_service(org, tbl, kw)
        if s is not None:
            n += reg.add(name, s, recipe, "여행", "2020=100", src, ["yoy", "3m_yoy"], src)
            raw.note("kosis", name, "ok", src)
        else:
            raw.note("kosis", name, "empty", src)
    return n


def build_price(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    try:
        import FinanceDataReader as fdr
    except ImportError:
        raw.note("price", "-", "skip", "FinanceDataReader 미설치 (pip install finance-datareader)")
        return 0
    n = 0
    for name, sym in cfg.get("PRICE_SPECS", PRICE_SPECS):
        try:
            px = fdr.DataReader(sym, raw.start_fetch + "-01")
            s = px["Close"].astype(float)
            s = s.groupby(s.index.map(_month_end)).last()
            k = reg.add(name, s, f"fdr|{sym}", "주가", "원", f"FDR {sym}", ["yoy"], "월말 종가")
            n += k
            raw.note("price", name, "ok" if k else "empty", sym)
        except Exception as ex:
            raw.note("price", name, "fail", f"{sym} {type(ex).__name__}: {ex}")
    return n


# =============================================================================
# 5. 실행 / 저장
# =============================================================================
COLLECTORS = ["macro", "air", "travel", "price"]
SRC_ALIASES = {"macro": ("macro", "ecos", "bok"), "travel": ("travel", "tour", "kosis")}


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
    except Exception:
        try:
            from KEYS import KEYS  # type: ignore
        except Exception:
            KEYS = {}
    pick = lambda *names: next((KEYS.get(n) for n in names if KEYS.get(n)), None)
    cfg.setdefault("TOUR_KEY", pick("TOUR", "ODPD"))
    cfg.setdefault("ODP_KEY", pick("ODPD"))
    cfg.setdefault("ECOS_KEY", pick("ECOS_API_KEY", "BOK", "ECOS"))
    cfg.setdefault("KOSIS_KEY", pick("KOSIS"))
    return cfg


def get_engine(db_url: Optional[str] = None):
    from sqlalchemy import create_engine
    if db_url:
        return create_engine(db_url)
    setup_universal_paths()
    import config  # DATA/config.py
    return config.get_engine(config.get_db_info())


def build_air_travel_indicators(cfg: dict, engine=None, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """cfg: START, END, ENABLE{macro,air,travel,price}, API_FILL{air,tour,ecos,fred}, WRITE_RAW_BACK, DRY_RUN,
    키(TOUR_KEY/ECOS_KEY/KOSIS_KEY), AIR_FILL_MAX_MONTHS, AGENCY_CSV, REF_CSV, *_SPECS"""
    engine = engine or get_engine(cfg.get("DB_URL"))
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    detail: List[dict] = []
    raw = Raw(engine, cfg, detail)
    ref = load_ref(cfg.get("REF_CSV"))
    rp = find_ref(cfg.get("REF_CSV"))
    raw.note("ref", REF_CSV, "ok" if ref else "empty", str(rp) if rp else "파일 없음 -> 유사도 비교 생략")
    choice: List[dict] = []
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    runs = {"macro": lambda: build_macro(reg, raw, cfg, ref, choice), "air": lambda: build_air(reg, raw, cfg, ref, choice),
            "travel": lambda: build_travel(reg, raw, cfg, ref, choice), "price": lambda: build_price(reg, raw, cfg)}
    log = []
    for src in COLLECTORS:
        if not enable.get(src, False):
            log.append({"source": src, "status": "skip", "series": 0, "sec": 0.0, "message": "비활성"})
            continue
        t0 = time.time()
        if verbose:
            print(f"[{src}] 시작")
        try:
            k = runs[src]()
            fails = [d for d in detail if d["source"] in SRC_ALIASES.get(src, (src,)) and d["status"] == "fail"]
            st = ("partial" if fails else "ok") if k else ("fail" if fails else "empty")
            msg = "; ".join(f"{d['name']}: {d['note']}" for d in fails[:3])
        except Exception as ex:
            k, st, msg = 0, "fail", f"{type(ex).__name__}: {ex}"
        sec = round(time.time() - t0, 1)
        log.append({"source": src, "status": st, "series": k, "sec": sec, "message": msg})
        if verbose:
            print(f"[{src}] {st} series={k} {sec}s {msg[:200]}")
    return {"long": reg.long_df(), "meta": reg.meta_df(), "log": pd.DataFrame(log),
            "log_detail": pd.DataFrame(detail, columns=["source", "name", "status", "note"]),
            "choice": pd.DataFrame(choice).reindex(columns=CHOICE_COLS)}


def similarity_table(result: Dict[str, pd.DataFrame], ref_path: Optional[Path] = None) -> pd.DataFrame:
    ref = load_ref(ref_path, quiet=True)
    meta = result["meta"]
    long = result["long"].copy()
    long["period_end"] = pd.to_datetime(long["period_end"])
    cols = ["jipyo_name", "name", "n", "corr", "mape", "scale", "grade"]
    if not ref:
        return pd.DataFrame(columns=cols)
    rows = []
    for jn in sorted(ref):
        m = meta[meta["jipyo_name"] == jn]
        if m.empty:
            rows.append({"jipyo_name": jn, "name": "", "n": 0, "corr": np.nan, "mape": np.nan, "scale": np.nan, "grade": "-"})
            continue
        nm = m["name"].iloc[0]
        g = long[long["name"] == nm]
        s = pd.Series(g["value"].values, index=g["period_end"])
        rows.append({"jipyo_name": jn, "name": nm, **similarity(s, ref[jn])})
    return pd.DataFrame(rows, columns=cols)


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
    return pd.DataFrame(rows).sort_values(["category", "name"]).reset_index(drop=True)


def preflight(engine, cfg: dict) -> pd.DataFrame:
    """실행 전 점검: 원자료 표마다 필요한 데이터가 있는지, 없으면 API 키가 있는지. DB 는 읽기만 한다."""
    raw = Raw(engine, cfg, [])
    out = []

    def rec(src, check, status, detail=""):
        out.append({"source": src, "check": check, "status": status, "detail": str(detail)[:300]})

    try:
        if raw.has(T_AIR_D) and raw.has(T_AIR_I):
            d = raw.q(f"""SELECT i.source, MIN(d.period_end) a, MAX(d.period_end) b, COUNT(DISTINCT d.series_id) n
                          FROM {T_AIR_D} d JOIN {T_AIR_I} i ON i.series_id = d.series_id GROUP BY i.source""")
            have = dict(zip(d["source"], zip(d["a"], d["b"], d["n"])))
            for s in AIR_SOURCES:
                if s in have:
                    a_, b_, n_ = have[s]
                    rec("air", s, "OK", f"{a_} ~ {b_}, series_id {n_}개 (달마다 쪼개진 id 도 엔진이 이어 붙임)")
                else:
                    rec("air", s, "WARN", "DB 에 없음 -> air_tourism_unified_v4 로 백필 (엔진은 최근 몇 달만 보충)")
        else:
            rec("air", T_AIR_D, "WARN", "표 없음 -> python air_tourism_unified_v4.py --start 201501 (항공정보포털)")
        if raw.has(T_TOUR):
            d = raw.q(f"SELECT direction, MIN(period_end) a, MAX(period_end) b FROM {T_TOUR} GROUP BY direction")
            have = dict(zip(d["direction"], zip(d["a"], d["b"])))
            for k_, lab in (("D", "출국자(D)"), ("E", "방한객(E)")):
                rec("tour", lab, "OK" if k_ in have else ("WARN" if cfg.get("TOUR_KEY") else "FAIL"),
                    f"{have[k_][0]} ~ {have[k_][1]}" if k_ in have else "DB 에 없음 -> 엔진이 관광공사 API 로 받아 원 표에 추가")
        else:
            rec("tour", T_TOUR, "WARN" if cfg.get("TOUR_KEY") else "FAIL", "표 없음")
        if raw.has(T_BOK):
            for k_, names in BOK_NAMES.items():
                ph = ", ".join(f":n{i}" for i in range(len(names)))
                d = raw.q(f"SELECT Index_Name, MAX(Date) b FROM {T_BOK} WHERE Index_Name IN ({ph}) GROUP BY Index_Name",
                          **{f"n{i}": x for i, x in enumerate(names)})
                rec("bok", k_, "OK" if len(d) else ("WARN" if cfg.get("ECOS_KEY") else "FAIL"),
                    f"{d['Index_Name'].iloc[0]} ~{d['b'].iloc[0]}" if len(d) else "bok 표에 없음 -> ECOS API 직접")
        if raw.has(T_KOSIS_I):
            d = raw.q(f"SELECT COUNT(*) n FROM {T_KOSIS_I} WHERE tbl_id = 'DT_1KC2020'")
            rec("kosis", "DT_1KC2020", "OK" if int(d["n"][0]) else "WARN",
                f"시리즈 {int(d['n'][0])}개" if int(d["n"][0]) else "없음 -> KOSIS_API v10 이상 실행")
        p = Path(cfg.get("AGENCY_CSV") or HERE / AGENCY_CSV)
        rec("travel", AGENCY_CSV, "OK" if p.exists() else "WARN", str(p) if p.exists() else "파일 없음 (하나투어 송출객 차트 비게 됨)")
        rec("air", "air_tourism_unified", "OK" if find_module("air_tourism_unified_v", _sibling_dirs()) else "WARN",
            "API 보충용 수집 모듈" + (" 있음" if find_module("air_tourism_unified_v", _sibling_dirs()) else " 없음 -> DB 에 있는 달만"))
    except Exception as ex:
        rec("db", "조회", "FAIL", f"{type(ex).__name__}: {ex}")
    for k, nm in [("TOUR_KEY", "관광공사"), ("ODP_KEY", "공공데이터포털(인천공항)"), ("ECOS_KEY", "ECOS"), ("KOSIS_KEY", "KOSIS")]:
        rec("keys", nm, "OK" if cfg.get(k) else "WARN", "있음" if cfg.get(k) else "없음 (DB 에 없는 부분만 영향)")
    return pd.DataFrame(out)


OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Air_Travel_Industry"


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
                 engine=None, save_db: bool = True, ref_path: Optional[Path] = None) -> Dict[str, Path]:
    """CSV 5종 (series, meta, snapshot, similarity, log) + 공용 저장소 DB (중복 방지)."""
    out_dir = Path(out_dir or default_out_dir())
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = tag or _dt.date.today().strftime("%Y%m%d")
    paths = {k: out_dir / f"{FILE_PREFIX}_{k}_{tag}.csv" for k in ("series", "meta", "snapshot", "similarity", "log")}
    long_df = result["long"].copy()
    long_df["period_end"] = pd.to_datetime(long_df["period_end"]).dt.strftime("%Y-%m-%d")
    long_df[LONG_COLS].to_csv(paths["series"], index=False, encoding="utf-8-sig")
    result["meta"].to_csv(paths["meta"], index=False, encoding="utf-8-sig")
    latest_snapshot(result["long"], result["meta"]).to_csv(paths["snapshot"], index=False, encoding="utf-8-sig")
    sim = similarity_table(result, ref_path)
    ch = result.get("choice")
    if ch is not None and len(ch) and len(sim):
        sim = sim.merge(ch[ch["picked"] == True][["name", "candidate"]], on="name", how="left")  # noqa: E712
    sim.to_csv(paths["similarity"], index=False, encoding="utf-8-sig")
    log = pd.concat([result["log"].assign(level="source"), result["log_detail"].assign(level="detail")],
                    ignore_index=True, sort=False)
    log.to_csv(paths["log"], index=False, encoding="utf-8-sig")
    if save_db and engine is not None:
        st = _store_module().IndicatorStore(engine)
        st.ensure_tables()
        result["db_report"] = st.save(INDUSTRY, result["long"], result["meta"])
    return paths


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="항공·여행 업종 지표 생성 (DB 우선, API 보충, 공용 저장소 저장)")
    ap.add_argument("--start", default="2010-01")
    ap.add_argument("--out", default=None)
    ap.add_argument("--db-url", default=None, help="다른 DB (테스트: sqlite:///test.db)")
    ap.add_argument("--dry-run", action="store_true", help="DB 에 아무것도 쓰지 않음 (CSV 만)")
    ap.add_argument("--no-api", action="store_true", help="API 보충 끄기 (DB 에 있는 것만)")
    a = ap.parse_args()
    cfg = {"START": a.start, "DB_URL": a.db_url, "DRY_RUN": a.dry_run}
    if a.no_api:
        cfg["API_FILL"] = {"air": False, "tour": False, "ecos": False, "fred": False}
        cfg["ENABLE"] = {"macro": True, "air": True, "travel": True, "price": False}
    load_keys(cfg)
    eng = get_engine(a.db_url)
    res = build_air_travel_indicators(cfg, eng)
    ps = save_outputs(res, a.out, engine=eng, save_db=not a.dry_run)
    for k, p in ps.items():
        print(f"{k:<10} {p}")
