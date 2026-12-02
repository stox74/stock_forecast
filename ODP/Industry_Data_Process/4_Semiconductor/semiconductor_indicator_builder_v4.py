"""
semiconductor_indicator_builder_v4.py

v4: 세로형(long) 수출 테이블 지원 — korea_monthly_trade_data(date, root_hs_code, indicator, value) 처럼
    indicator 컬럼에 expDlr/expWgt/impDlr/impWgt 가 들어 있는 구조를 자동 인식해 피벗
    Forward PE/PB: DB 에 없으면 DataGuide 엑셀(FW_EXCEL_FILES)을 직접 읽음
v3: 수출 테이블 컬럼 탐지 강화(이름 퍼지 매칭, 연/월 분리 컬럼 결합, HS 구분기호 제거),
    preflight() 사전 점검 함수 추가 (수집원별 '왜 데이터가 없는지'를 실행 전에 확인)
v2: Forward PE/PB 를 korea_fs_data_from_DG (sj_div='fw_PE','fw_PB') 에서 읽음 (cfg['FW_TABLE'] 로 변경 가능)

반도체 업황 진단용 지표 데이터셋 생성기.
건설업 지표 파일(construction_series_YYYYMMDD.csv)과 같은 long format
(name, period_end, value) 으로 만들고, 메타데이터(category, unit, source, freq)를 붙여
CSV + MariaDB(`korea_semiconductor_indicators`)에 저장한다.

수집원 (각 수집원은 독립 실행, 하나가 실패해도 나머지는 계속 진행 -> run log 에 기록)
  1. trade    : 한국 반도체 수출입 (HS 8542/854231/854232/854239/852351/8541/8486)
                금액·중량·kg당 단가.  source = investar DB 또는 관세청 품목별 수출입실적 API
  2. taiwan   : 대만 상장사 월매출 (SQLite revenue.db, NTD 천) 개별사 + 업종 그룹 합계
  3. ecos     : 한국 거시 (기준금리, CPI, 환율, 경기선행지수, 반도체 생산·출하·재고, 수출물가 D램 등)
                통계코드를 모르면 키워드로 자동 탐색(resolver), 확정 코드는 로그에 남김
  4. fred     : 미국 거시 + 반도체 실물 (IP 3344, 가동률, PPI, 전자제품 주문·출하·재고 등)
  5. oecd     : OECD 경기선행지수 CLI (G20, USA, KOR, CHN, OECD)
  6. fw       : 삼성전자·SK하이닉스 Forward P/E, P/B (korea_fs_data_from_DG, item FM30041400/FM30041450)
  7. fmp      : 하이퍼스케일러 Capex 합계, 미국 반도체 기업 분기 매출 (US_CF/IS_from_FMP)
  8. price    : SOXX ETF, 삼성전자·SK하이닉스 월말 주가 (FinanceDataReader)

Python 3.9 호환. 코드에 이모지 사용하지 않음.
"""
import datetime as _dt
import io
import json
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

RESULT_TABLE = "korea_semiconductor_indicators"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "category", "unit", "source", "freq", "description"]

# =============================================================================
# 0. 기본 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
DEFAULT_TRADE_SPECS = [
    # key: 지표 이름에 쓰는 한글 라벨 / hs: HS 코드(접두) / flows: exp, imp
    # unit_price: False 면 kg당 단가 생략 (장비처럼 중량 단가가 의미 없는 품목)
    {"key": "집적회로",     "hs": "8542",   "flows": ["exp"],        "desc": "HS 8542 집적회로 전체"},
    {"key": "메모리",       "hs": "854232", "flows": ["exp", "imp"], "desc": "HS 854232 메모리 (DRAM/NAND 등)"},
    {"key": "프로세서",     "hs": "854231", "flows": ["exp"],        "desc": "HS 854231 프로세서·컨트롤러"},
    {"key": "기타IC",       "hs": "854239", "flows": ["exp"],        "desc": "HS 854239 기타 집적회로"},
    {"key": "SSD",          "hs": "852351", "flows": ["exp"],        "desc": "HS 852351 SSD 등 반도체 저장장치"},
    {"key": "개별소자",     "hs": "8541",   "flows": ["exp"],        "desc": "HS 8541 다이오드·트랜지스터 등"},
    {"key": "반도체장비",   "hs": "8486",   "flows": ["imp", "exp"], "unit_price": False,
     "desc": "HS 8486 반도체 제조장비 (수입=국내 설비투자 대리지표)"},
]

TRADE_COL_CANDIDATES = {
    # 'year' 는 관세청 API 필드명(값 '2024.01')이라 후보 맨 뒤. 연도만 있는 정수 컬럼이면 month 와 결합
    "period":  ["yymm", "ym", "yyyymm", "stat_ym", "statym", "base_ym", "trade_ym", "period", "period_end",
                "ym_date", "base_date", "stat_date", "date", "year"],
    "month":   ["month", "mon", "mm", "stat_month", "mnth"],
    "hs":      ["hsCd", "hs_code", "hscd", "hs_cd", "hscode", "hsSgn", "hs_sgn", "hs10", "hs6", "hs"],
    "exp_usd": ["expDlr", "exp_dlr", "export_usd", "exp_usd", "export_dollar"],
    "exp_kg":  ["expWgt", "exp_wgt", "export_weight", "exp_weight", "export_kg"],
    "imp_usd": ["impDlr", "imp_dlr", "import_usd", "imp_usd", "import_dollar"],
    "imp_kg":  ["impWgt", "imp_wgt", "import_weight", "imp_weight", "import_kg"],
}

TW_COMPANIES = {
    "2330": "TSMC", "2303": "UMC", "5347": "VIS", "6770": "PSMC",
    "2408": "Nanya", "2344": "Winbond", "2337": "Macronix",
    "2454": "MediaTek", "3034": "Novatek", "3661": "Alchip", "3443": "GUC",
    "3711": "ASE", "2449": "KYEC",
    "2317": "HonHai", "2382": "Quanta", "6669": "Wiwynn", "3231": "Wistron",
    "2308": "Delta", "2345": "Accton",
}
TW_GROUPS = {
    "파운드리": ["2330", "2303", "5347", "6770"],
    "메모리":   ["2408", "2344", "2337"],
    "팹리스":   ["2454", "3034", "3661", "3443"],
    "후공정":   ["3711", "2449"],
    "AI서버":   ["2317", "2382", "6669", "3231"],
}
TW_INDIVIDUAL = ["2330", "2408", "2344", "2454", "3711", "2317", "2382", "6669"]

# ECOS: stat_code+item1 을 알면 고정, 모르면 table_kw/item_kw 로 탐색
DEFAULT_ECOS_SPECS = [
    {"name": "KR_기준금리", "stat_code": "722Y001", "item1": "0101000", "cycle": "M", "unit": "%", "derive": []},
    {"name": "KR_소비자물가", "stat_code": "901Y009", "item1": "0", "cycle": "M", "unit": "2020=100", "derive": ["yoy"]},
    {"name": "KR_원달러환율", "table_kw": "주요국통화의대원화환율", "item_kw": "원/미국달러", "item2_kw": "평균",
     "cycle": "M", "unit": "원", "derive": ["yoy"]},
    {"name": "KR_경기선행지수_순환변동치", "table_kw": "경기종합지수", "item_kw": "선행지수순환변동치",
     "cycle": "M", "unit": "2020=100", "derive": ["diff1"]},
    {"name": "KR_경기동행지수_순환변동치", "table_kw": "경기종합지수", "item_kw": "동행지수순환변동치",
     "cycle": "M", "unit": "2020=100", "derive": []},
    {"name": "KR_반도체_생산지수", "table_kw": "생산지수", "table_exclude": ["서비스", "건설", "전산업", "가동률"],
     "item_kw": "반도체", "item2_kw": "원지수", "cycle": "M", "unit": "2020=100", "derive": ["yoy"]},
    {"name": "KR_반도체_출하지수", "table_kw": "출하지수", "table_exclude": ["내수", "수출"],
     "item_kw": "반도체", "item2_kw": "원지수", "cycle": "M", "unit": "2020=100", "derive": ["yoy"]},
    {"name": "KR_반도체_재고지수", "table_kw": "재고지수", "item_kw": "반도체", "item2_kw": "원지수",
     "cycle": "M", "unit": "2020=100", "derive": ["yoy"]},
    {"name": "KR_수출물가_D램", "table_kw": "수출물가지수", "item_kw": "D램", "item2_kw": "계약통화",
     "cycle": "M", "unit": "2020=100(계약통화)", "derive": ["yoy"]},
    {"name": "KR_수출물가_플래시메모리", "table_kw": "수출물가지수", "item_kw": "플래시메모리", "item2_kw": "계약통화",
     "cycle": "M", "unit": "2020=100(계약통화)", "derive": ["yoy"]},
]

# (name, FRED id, unit, derive)
DEFAULT_FRED_SPECS = [
    ("US_산업생산",            "INDPRO",        "2017=100", ["yoy"]),
    ("US_반도체_산업생산",     "IPG3344S",      "2017=100", ["yoy"]),
    ("US_반도체_가동률",       "CAPUTLG3344S",  "%",        []),
    ("US_반도체_PPI",          "PCU33443344",   "index",    ["yoy"]),
    ("US_전자제품_신규주문",   "A34SNO",        "백만달러", ["yoy"]),
    ("US_전자제품_출하",       "A34SVS",        "백만달러", ["yoy"]),
    ("US_전자제품_재고",       "A34STI",        "백만달러", ["yoy"]),
    ("US_핵심자본재_주문",     "NEWORDER",      "백만달러", ["yoy"]),
    ("US_소비자물가",          "CPIAUCSL",      "index",    ["yoy"]),
    ("US_실업률",              "UNRATE",        "%",        []),
    ("US_기준금리",            "FEDFUNDS",      "%",        []),
    ("US_10년금리",            "DGS10",         "%",        []),
    ("US_장단기금리차_10Y2Y",  "T10Y2Y",        "%p",       []),
    ("US_하이일드스프레드",    "BAMLH0A0HYM2",  "%p",       []),
    ("US_달러지수_광의",       "DTWEXBGS",      "index",    ["yoy"]),
    ("US_나스닥종합",          "NASDAQCOM",     "index",    ["yoy"]),
]

DEFAULT_OECD_AREAS = ["G20", "USA", "KOR", "CHN", "OECD"]

DEFAULT_FW_TICKERS = {"A005930": "삼성전자", "A000660": "SK하이닉스"}

DEFAULT_FMP_SPECS = [
    {"name": "하이퍼스케일러_Capex합", "table": "US_CF_from_FMP",
     "tickers": ["MSFT", "GOOGL", "AMZN", "META", "ORCL"],
     "items": ["capitalExpenditure", "investmentsInPropertyPlantAndEquipment"],
     "abs": True, "scale": 1e9, "unit": "십억달러", "mode": "group",
     "desc": "MSFT·GOOGL·AMZN·META·ORCL 분기 Capex 합 (회계분기말을 달력분기로 매핑)"},
    {"name": "US반도체_매출", "table": "US_IS_from_FMP",
     "tickers": ["NVDA", "MU", "AVGO", "AMD"],
     "items": ["revenue"], "abs": False, "scale": 1e9, "unit": "십억달러", "mode": "each",
     "desc": "미국 반도체 기업 분기 매출 (NVDA·MU 는 회계분기 != 달력분기)"},
]

DEFAULT_PRICE_SPECS = [
    ("SOXX_ETF", "SOXX", "USD"),
    ("삼성전자_주가", "005930", "원"),
    ("SK하이닉스_주가", "000660", "원"),
]


# =============================================================================
# 1. 공통 유틸
# =============================================================================
def _norm(s: Any) -> str:
    return re.sub(r"[\s·ㆍ()\[\]]", "", str(s)).lower()


def _month_end(ts) -> pd.Timestamp:
    return (pd.Timestamp(ts) + pd.offsets.MonthEnd(0)).normalize()


def _quarter_end(ts) -> pd.Timestamp:
    return (pd.Timestamp(ts) + pd.offsets.QuarterEnd(0)).normalize()


def parse_period_to_month_end(values: pd.Series) -> pd.Series:
    """'2024.01' / '202401' / 202401 / '2024-01' / date -> 월말 Timestamp. '총계' 등은 NaT."""
    def _one(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return pd.NaT
        if isinstance(v, (pd.Timestamp, _dt.date, _dt.datetime)):
            return _month_end(v)
        s = re.sub(r"[^0-9]", "", str(v))
        if len(s) >= 6:
            try:
                return _month_end(pd.Timestamp(year=int(s[:4]), month=int(s[4:6]), day=1))
            except ValueError:
                return pd.NaT
        return pd.NaT
    return values.map(_one)


def _regular(s: pd.Series, freq: str) -> pd.Series:
    """period_end 인덱스를 빈틈없는 월/분기 인덱스로 맞춤 (rolling/shift 정렬 보장)"""
    s = s.dropna().sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if s.empty:
        return s
    off = pd.offsets.MonthEnd() if freq == "M" else pd.offsets.QuarterEnd()
    idx = pd.date_range(s.index.min(), s.index.max(), freq=off)
    return s.reindex(idx)


def _yoy(s: pd.Series, n: int) -> pd.Series:
    base = s.shift(n)
    out = (s / base - 1.0) * 100.0
    return out.where(base > 0)


def derive_series(name: str, s: pd.Series, how: str, freq: str) -> Tuple[str, pd.Series, str]:
    """파생지표 생성. 반환 (이름, 시계열, 단위 override 또는 '')"""
    n = 12 if freq == "M" else 4
    if how == "yoy":
        return f"{name}YoY", _yoy(s, n), "%"
    if how == "3m":
        return f"{name}(3M평균)", s.rolling(3).mean(), ""
    if how == "3m_yoy":
        r3 = s.rolling(3).sum()
        return f"{name}(3M)YoY", _yoy(r3, 12), "%"
    if how == "12m":
        return f"{name}(12M합)", s.rolling(12).sum(), ""
    if how == "4q":
        return f"{name}(4Q합)", s.rolling(4).sum(), ""
    if how == "4q_yoy":
        r4 = s.rolling(4).sum()
        return f"{name}(4Q)YoY", _yoy(r4, 4), "%"
    if how == "diff1":
        return f"{name}_전기차", s.diff(), "차이"
    if how == "diff6":
        return f"{name}_6M변화", s.diff(6), "차이"
    raise ValueError(f"알 수 없는 파생 방식: {how}")


class SeriesRegistry:
    """수집된 시계열과 메타를 모으고, 파생지표를 붙인다."""

    def __init__(self, start: Optional[str] = None):
        self.start = pd.Timestamp(start) if start else None
        self._long: List[pd.DataFrame] = []
        self._meta: Dict[str, dict] = {}

    def add(self, name: str, s: pd.Series, category: str, unit: str, source: str,
            freq: str = "M", derive: Sequence[str] = (), description: str = "") -> int:
        if s is None or len(s.dropna()) == 0:
            return 0
        s = s.copy()
        s.index = pd.DatetimeIndex(s.index)
        s.index = s.index.map(_month_end) if freq == "M" else s.index.map(_quarter_end)
        s = _regular(s.astype(float), freq)
        out = [(name, s, unit)]
        for how in derive:
            dn, ds, du = derive_series(name, s, how, freq)
            out.append((dn, ds, du or unit))
        n = 0
        for nm, ser, un in out:
            ser = ser.replace([np.inf, -np.inf], np.nan).dropna()
            if self.start is not None:
                ser = ser[ser.index >= self.start]
            if ser.empty:
                continue
            self._long.append(pd.DataFrame({"name": nm, "period_end": ser.index, "value": ser.values}))
            self._meta[nm] = {"name": nm, "category": category, "unit": un, "source": source,
                              "freq": freq, "description": description}
            n += 1
        return n

    def get(self, name: str) -> Optional[pd.Series]:
        frames = [f for f in self._long if f["name"].iat[0] == name]
        if not frames:
            return None
        f = frames[-1]
        return pd.Series(f["value"].values, index=pd.DatetimeIndex(f["period_end"]))

    def long_df(self) -> pd.DataFrame:
        if not self._long:
            return pd.DataFrame(columns=LONG_COLS)
        df = pd.concat(self._long, ignore_index=True)
        df = df.drop_duplicates(subset=["name", "period_end"], keep="last")
        return df.sort_values(["name", "period_end"]).reset_index(drop=True)

    def meta_df(self) -> pd.DataFrame:
        return pd.DataFrame(list(self._meta.values()), columns=META_COLS)


def _connect(db_info: dict):
    import pymysql
    return pymysql.connect(host=db_info["host"], port=int(db_info.get("port", 3306)),
                           user=db_info["user"], password=db_info["password"],
                           database=db_info["database"], charset="utf8mb4")


def _read_sql(conn, sql: str, params=None) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def detect_columns(conn, table: str, candidates: Dict[str, List[str]],
                   override: Optional[Dict[str, str]] = None) -> Dict[str, Optional[str]]:
    cols = _read_sql(conn, f"SHOW COLUMNS FROM `{table}`")["Field"].tolist()
    lower = {c.lower(): c for c in cols}
    found: Dict[str, Optional[str]] = {}
    for key, cands in candidates.items():
        if override and override.get(key):
            found[key] = override[key]
            continue
        found[key] = next((lower[c.lower()] for c in cands if c.lower() in lower), None)
    # 이름 후보로 못 찾으면 부분 문자열로 한 번 더 (예: exp_dlr_usd, hs_code_10)
    fuzzy = {
        "hs":      lambda c: "hs" in c,
        "exp_usd": lambda c: "exp" in c and any(k in c for k in ("dlr", "usd", "amt", "dollar", "val")),
        "exp_kg":  lambda c: "exp" in c and any(k in c for k in ("wgt", "weight", "kg", "wt")),
        "imp_usd": lambda c: "imp" in c and any(k in c for k in ("dlr", "usd", "amt", "dollar", "val")),
        "imp_kg":  lambda c: "imp" in c and any(k in c for k in ("wgt", "weight", "kg", "wt")),
        "period":  lambda c: any(k in c for k in ("yymm", "ym", "date", "period")),
    }
    used = {v for v in found.values() if v}
    for key, rule in fuzzy.items():
        if key in candidates and not found.get(key):
            hit = next((c for c in cols if rule(c.lower()) and c not in used), None)
            if hit:
                found[key] = hit
                used.add(hit)
    found["_all_columns"] = cols  # type: ignore
    return found


def _combine_year_month(period: pd.Series, month: Optional[pd.Series]) -> pd.Series:
    """기간 파싱. period 가 연도(4자리)뿐이고 month 컬럼이 있으면 결합"""
    pe = parse_period_to_month_end(period)
    if month is not None and pe.isna().mean() > 0.5:
        y = pd.to_numeric(period, errors="coerce")
        m = pd.to_numeric(month, errors="coerce")
        ok = y.between(1900, 2100) & m.between(1, 12)
        pe2 = pd.Series(pd.NaT, index=period.index, dtype="datetime64[ns]")
        pe2[ok] = [_month_end(pd.Timestamp(year=int(a), month=int(b), day=1)) for a, b in zip(y[ok], m[ok])]
        return pe2
    return pe


def _http_get(url: str, params: Optional[dict] = None, timeout: int = 40, retries: int = 2):
    if requests is None:
        raise ImportError("requests 패키지가 필요합니다")
    last = None
    for k in range(retries + 1):
        try:
            r = requests.get(url, params=params, timeout=timeout)
            r.raise_for_status()
            return r
        except Exception as e:  # 네트워크 일시 오류 재시도
            last = e
            time.sleep(1.5 * (k + 1))
    raise last  # type: ignore


# =============================================================================
# 2. 수출입 (HS)
# =============================================================================
def _pick_hs_level(df: pd.DataFrame, hs: str) -> pd.DataFrame:
    """정확히 같은 HS 행이 있으면 그것만, 없으면 가장 세분화된(가장 긴) 코드만 합산 -> 중복합산 방지"""
    codes = df["hs"].astype(str).str.strip()
    if (codes == hs).any():
        return df[codes == hs]
    lens = codes.str.len()
    return df[lens == lens.max()]


def map_trade_indicator(name: Any) -> Optional[str]:
    """세로형 테이블의 indicator 값 -> exp_usd / exp_kg / imp_usd / imp_kg (해당 없으면 None)"""
    s = _norm(name)
    is_exp = ("exp" in s) or ("수출" in s)
    is_imp = ("imp" in s) or ("수입" in s)
    is_usd = any(k in s for k in ("dlr", "usd", "dollar", "금액", "amt", "amount"))
    is_kg = any(k in s for k in ("wgt", "weight", "kg", "중량", "wt"))
    if is_exp and not is_imp:
        return "exp_usd" if is_usd else ("exp_kg" if is_kg else None)
    if is_imp and not is_exp:
        return "imp_usd" if is_usd else ("imp_kg" if is_kg else None)
    return None


def _long_trade_columns(cm: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """세로형 테이블이면 (indicator 컬럼, value 컬럼) 반환"""
    cols = cm.get("_all_columns") or []
    low = {c.lower(): c for c in cols}
    ind = next((low[k] for k in ("indicator", "item", "item_name", "variable", "measure", "metric") if k in low), None)
    val = next((low[k] for k in ("value", "val", "amount", "data_value") if k in low), None)
    return (ind, val) if ind and val else None


def fetch_trade_from_db(db_info: dict, table: str, hs: str,
                        col_map: Optional[Dict[str, str]] = None,
                        extra_where: str = "", verbose: bool = True) -> pd.DataFrame:
    """반환: index=월말, columns=[exp_usd, exp_kg, imp_usd, imp_kg]"""
    conn = _connect(db_info)
    try:
        cm = detect_columns(conn, table, TRADE_COL_CANDIDATES, col_map)
        long_cols = None if cm.get("exp_usd") else _long_trade_columns(cm)
        need = ["period", "hs"] + ([] if long_cols else ["exp_usd"])
        miss = [k for k in need if not cm.get(k)]
        if miss:
            raise KeyError(f"{table} 컬럼 자동탐지 실패 {miss}. TRADE_COL_MAP 으로 지정하세요. "
                           f"테이블 컬럼: {cm['_all_columns']}")
        # HS 값에 '.' '-' 가 섞여 저장된 경우도 매칭 (예: 8542.32-0000)
        hs_expr = f"REPLACE(REPLACE(CAST(`{cm['hs']}` AS CHAR), '.', ''), '-', '')"
        if long_cols:
            ind_c, val_c = long_cols
            sel = [f"`{cm[k]}` AS {k}" for k in ["period", "month", "hs"] if cm.get(k)]
            sel += [f"`{ind_c}` AS ind", f"`{val_c}` AS val"]
        else:
            sel = [f"`{cm[k]}` AS {k}" for k in ["period", "month", "hs", "exp_usd", "exp_kg", "imp_usd", "imp_kg"]
                   if cm.get(k)]
        sql = f"SELECT {', '.join(sel)} FROM `{table}` WHERE {hs_expr} LIKE %s"
        if extra_where:
            sql += f" AND ({extra_where})"
        raw = _read_sql(conn, sql, (hs + "%",))
    finally:
        conn.close()
    if raw.empty:
        return pd.DataFrame()
    raw = raw.drop_duplicates()
    if long_cols:
        # 세로형 -> 가로형: indicator 값을 exp_usd/exp_kg/imp_usd/imp_kg 로 매핑 후 피벗
        raw["field"] = raw["ind"].map(map_trade_indicator)
        if not (raw["field"] == "exp_usd").any():
            raise ValueError(f"{table} 의 indicator 값에서 수출금액 항목을 찾지 못했습니다. "
                             f"indicator 값: {sorted(raw['ind'].astype(str).unique())[:20]}")
        raw["val"] = pd.to_numeric(raw["val"], errors="coerce")
        keys = [k for k in ["period", "month", "hs"] if k in raw]
        raw = (raw.dropna(subset=["field"])
                  .pivot_table(index=keys, columns="field", values="val", aggfunc="sum")
                  .reset_index())
        raw.columns.name = None
    raw["hs"] = raw["hs"].astype(str).str.replace(r"[^0-9]", "", regex=True)
    raw = _pick_hs_level(raw, hs)
    n_raw = len(raw)
    raw["period_end"] = _combine_year_month(raw["period"], raw["month"] if "month" in raw else None)
    raw = raw.dropna(subset=["period_end"])
    if raw.empty:
        raise ValueError(f"HS {hs}: {n_raw}행을 읽었지만 기간 파싱 실패 (period 컬럼 '{cm['period']}' 예시값 "
                         f"확인 필요). TRADE_COL_MAP 으로 period/month 컬럼 지정")
    for c in ["exp_usd", "exp_kg", "imp_usd", "imp_kg"]:
        if c in raw:
            raw[c] = pd.to_numeric(raw[c], errors="coerce")
    if verbose:
        lv = raw["hs"].astype(str).str.len().unique().tolist()
        print(f"    HS {hs:<7} rows={len(raw):>6,}  HS자리수={lv}  "
              f"{raw['period_end'].min():%Y-%m} ~ {raw['period_end'].max():%Y-%m}")
    cols = [c for c in ["exp_usd", "exp_kg", "imp_usd", "imp_kg"] if c in raw]
    return raw.groupby("period_end")[cols].sum(min_count=1)


TRADE_API_URL = "http://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"


def fetch_trade_from_api(service_key: str, hs: str, start_ym: str, end_ym: str,
                         sleep: float = 0.3, verbose: bool = True) -> pd.DataFrame:
    """관세청 품목별 수출입실적(GW) — 1회 조회 기간 최대 1년이라 연 단위로 나눠 호출.
    service_key 는 data.go.kr '일반 인증키(Decoding)' 사용."""
    start = pd.Period(start_ym, "M")
    end = pd.Period(end_ym, "M")
    recs = []
    p = start
    while p <= end:
        q = min(p + 11, end)
        params = {"serviceKey": service_key, "strtYymm": p.strftime("%Y%m"),
                  "endYymm": q.strftime("%Y%m"), "hsSgn": hs}
        r = _http_get(TRADE_API_URL, params=params)
        root = ET.fromstring(r.content)
        code = root.findtext(".//resultCode")
        if code not in (None, "00"):
            raise RuntimeError(f"관세청 API 오류 {code}: {root.findtext('.//resultMsg')}")
        for it in root.iter("item"):
            recs.append({k: it.findtext(k) for k in ["year", "hsCd", "expDlr", "expWgt", "impDlr", "impWgt"]})
        p = q + 1
        time.sleep(sleep)
    if not recs:
        return pd.DataFrame()
    df = pd.DataFrame(recs).rename(columns={"year": "period", "hsCd": "hs", "expDlr": "exp_usd",
                                            "expWgt": "exp_kg", "impDlr": "imp_usd", "impWgt": "imp_kg"})
    df["period_end"] = parse_period_to_month_end(df["period"])
    df = df.dropna(subset=["period_end"])
    df = df[df["hs"].astype(str).str.match(r"^\d+$")]   # 총계 행 제외
    for c in ["exp_usd", "exp_kg", "imp_usd", "imp_kg"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = _pick_hs_level(df, hs)
    if verbose:
        print(f"    HS {hs:<7} API rows={len(df):>6,}  {df['period_end'].min():%Y-%m} ~ {df['period_end'].max():%Y-%m}")
    return df.groupby("period_end")[["exp_usd", "exp_kg", "imp_usd", "imp_kg"]].sum(min_count=1)


def collect_trade(reg: SeriesRegistry, cfg: dict) -> int:
    src = cfg.get("TRADE_SOURCE", "db")
    specs = cfg.get("TRADE_SPECS", DEFAULT_TRADE_SPECS)
    # YoY·3M 계산용으로 START 보다 2년 앞부터 조회
    start_ym = (pd.Timestamp(cfg.get("START", "2010-01")) - pd.DateOffset(years=2)).strftime("%Y-%m")
    end_ym = pd.Timestamp(cfg.get("END") or pd.Timestamp.today()).strftime("%Y-%m")
    n = 0
    for sp in specs:
        hs = sp["hs"]
        if src == "db":
            agg = fetch_trade_from_db(cfg["db_info"], cfg.get("TRADE_TABLE", "korea_monthly_trade_data"), hs,
                                      cfg.get("TRADE_COL_MAP"), cfg.get("TRADE_EXTRA_WHERE", ""))
        elif src == "api":
            agg = fetch_trade_from_api(cfg["DATA_GO_KR_KEY"], hs, start_ym, end_ym)
        else:
            raise ValueError("TRADE_SOURCE 는 'db' 또는 'api'")
        if agg.empty:
            raise ValueError(f"HS {hs} 조회 결과 0행 (테이블에 해당 HS 코드가 없거나 HS 저장 형식이 다름) "
                             f"-> preflight() 결과의 'HS 샘플값' 확인")
        agg = agg.sort_index()
        agg = agg.reindex(pd.date_range(agg.index.min(), agg.index.max(), freq=pd.offsets.MonthEnd()))
        for flow in sp["flows"]:
            usd_c, kg_c = f"{flow}_usd", f"{flow}_kg"
            if usd_c not in agg:
                continue
            fl = "수출" if flow == "exp" else "수입"
            base = f"{fl}_{sp['key']}"
            usd = agg[usd_c] / 1e6
            n += reg.add(f"{base}_금액", usd, "수출입", "백만달러", f"관세청({src})", "M",
                         ["3m", "3m_yoy", "12m"], sp.get("desc", ""))
            if sp.get("unit_price", True) and kg_c in agg and agg[kg_c].notna().any():
                kg = agg[kg_c]
                n += reg.add(f"{base}_중량", kg / 1e3, "수출입", "톤", f"관세청({src})", "M",
                             ["3m_yoy"], sp.get("desc", ""))
                price = (agg[usd_c] / kg).where(kg > 0)
                # 단가는 월별 노이즈가 커서 3M 합 기준 단가도 함께 생성
                price3 = (agg[usd_c].rolling(3).sum() / kg.rolling(3).sum()).where(kg.rolling(3).sum() > 0)
                n += reg.add(f"{base}_kg당단가", price, "수출입", "USD/kg", f"관세청({src})", "M",
                             ["yoy"], "금액/중량")
                n += reg.add(f"{base}_kg당단가(3M)", price3, "수출입", "USD/kg", f"관세청({src})", "M",
                             ["yoy"], "3개월 합 금액/3개월 합 중량")
    return n


# =============================================================================
# 3. 대만 월매출 (SQLite revenue.db)
# =============================================================================
def load_tw_revenue(sqlite_path: str, company_ids: Sequence[str]) -> pd.DataFrame:
    """반환: index=월말, columns=company_id (NTD 천)"""
    con = sqlite3.connect(str(sqlite_path))
    try:
        ids = [str(c) for c in company_ids]
        ph = ",".join("?" * len(ids))
        df = pd.read_sql_query(
            f"SELECT CAST(company_id AS TEXT) AS cid, year, month, revenue FROM revenue "
            f"WHERE CAST(company_id AS TEXT) IN ({ph})", con, params=ids)
    finally:
        con.close()
    if df.empty:
        return pd.DataFrame()
    df["period_end"] = [_month_end(pd.Timestamp(year=int(y), month=int(m), day=1))
                        for y, m in zip(df["year"], df["month"])]
    df["revenue"] = pd.to_numeric(df["revenue"], errors="coerce")
    return df.pivot_table(index="period_end", columns="cid", values="revenue", aggfunc="last")


def group_sum_strict(wide: pd.DataFrame, members: Sequence[str]) -> Tuple[pd.Series, List[str]]:
    """그룹 합계. 상장(첫 보고) 이후인 멤버가 한 곳이라도 비면 그 달은 NaN (부분 집계 방지)"""
    present = [m for m in members if m in wide.columns and wide[m].notna().any()]
    if not present:
        return pd.Series(dtype=float), []
    sub = wide[present]
    first = {m: sub[m].first_valid_index() for m in present}
    expected = pd.DataFrame({m: sub.index >= first[m] for m in present}, index=sub.index)
    ok = ~(expected & sub.isna()).any(axis=1)
    total = sub.sum(axis=1, min_count=1).where(ok)
    return total, present


def collect_taiwan(reg: SeriesRegistry, cfg: dict) -> int:
    path = cfg.get("TW_SQLITE_PATH")
    if not path or not Path(path).exists():
        raise FileNotFoundError(f"대만 매출 SQLite 경로 확인 필요: {path}")
    comps = cfg.get("TW_COMPANIES", TW_COMPANIES)
    groups = cfg.get("TW_GROUPS", TW_GROUPS)
    indiv = cfg.get("TW_INDIVIDUAL", TW_INDIVIDUAL)
    wide = load_tw_revenue(path, list(comps))
    if wide.empty:
        raise ValueError("revenue 테이블에서 대상 회사를 찾지 못했습니다")
    missing = [f"{c}({comps[c]})" for c in comps if c not in wide.columns]
    if missing:
        print(f"    [INFO] revenue.db 에 없는 회사 (그룹 합계에서 제외): {', '.join(missing)}")
    n = 0
    for cid in indiv:
        if cid in wide.columns:
            n += reg.add(f"대만_{comps.get(cid, cid)}_월매출", wide[cid] / 1e3, "대만월매출",
                         "NTD 백만", "TWSE MOPS (revenue.db)", "M", ["yoy", "3m_yoy"])
    for g, members in groups.items():
        total, present = group_sum_strict(wide, members)
        if not present:
            continue
        desc = "구성: " + ", ".join(f"{m}({comps.get(m, m)})" for m in present)
        n += reg.add(f"대만_{g}_월매출합", total / 1e3, "대만월매출", "NTD 백만",
                     "TWSE MOPS (revenue.db)", "M", ["yoy", "3m_yoy"], desc)
    return n


# =============================================================================
# 4. ECOS (한국은행)
# =============================================================================
ECOS_BASE = "https://ecos.bok.or.kr/api"


def ecos_call(api_key: str, service: str, *path: str, start: int = 1, end: int = 100000) -> List[dict]:
    url = f"{ECOS_BASE}/{service}/{api_key}/json/kr/{start}/{end}"
    if path:
        url += "/" + "/".join(str(p) for p in path)
    j = _http_get(url).json()
    if service in j:
        return j[service].get("row", [])
    res = j.get("RESULT", {})
    if res.get("CODE") == "INFO-200":   # 해당 데이터 없음
        return []
    raise RuntimeError(f"ECOS {service} 오류: {res}")


def ecos_table_list(api_key: str, cache_dir: Optional[Path] = None, max_age_days: int = 30) -> pd.DataFrame:
    cache = Path(cache_dir) / "ecos_table_list.json" if cache_dir else None
    if cache and cache.exists() and (time.time() - cache.stat().st_mtime) < max_age_days * 86400:
        return pd.DataFrame(json.loads(cache.read_text(encoding="utf-8")))
    rows = ecos_call(api_key, "StatisticTableList", start=1, end=100000)
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return pd.DataFrame(rows)


def ecos_item_list(api_key: str, stat_code: str) -> pd.DataFrame:
    return pd.DataFrame(ecos_call(api_key, "StatisticItemList", stat_code, start=1, end=100000))


def ecos_search(api_key: str, item_kw: str, table_kw: str = "", cycle: str = "M",
                cache_dir: Optional[Path] = None, max_tables: int = 30) -> pd.DataFrame:
    """노트북 탐색용: 통계표명에 table_kw, 항목명에 item_kw 가 들어간 (통계표, 항목) 목록"""
    tl = ecos_table_list(api_key, cache_dir)
    cand = tl[tl["STAT_NAME"].map(_norm).str.contains(_norm(table_kw), regex=False)] if table_kw else tl
    if "SRCH_YN" in cand:
        cand = cand[cand["SRCH_YN"] == "Y"]
    if cycle and "CYCLE" in cand:
        cand = cand[cand["CYCLE"].fillna("").str.contains(cycle)]
    out = []
    for _, t in cand.head(max_tables).iterrows():
        try:
            items = ecos_item_list(api_key, t["STAT_CODE"])
        except Exception:
            continue
        if items.empty:
            continue
        hit = items[items["ITEM_NAME"].map(_norm).str.contains(_norm(item_kw), regex=False)]
        if cycle and "CYCLE" in hit:
            hit = hit[hit["CYCLE"] == cycle]
        for _, h in hit.iterrows():
            out.append({"STAT_CODE": t["STAT_CODE"], "STAT_NAME": t["STAT_NAME"],
                        "GRP_NAME": h.get("GRP_NAME"), "ITEM_CODE": h["ITEM_CODE"],
                        "ITEM_NAME": h["ITEM_NAME"], "CYCLE": h.get("CYCLE"),
                        "START": h.get("START_TIME"), "END": h.get("END_TIME")})
    return pd.DataFrame(out)


def ecos_resolve(api_key: str, spec: dict, cache_dir: Optional[Path] = None) -> dict:
    if spec.get("stat_code") and spec.get("item1"):
        return {"stat_code": spec["stat_code"], "item1": spec["item1"], "how": "fixed"}
    tl = ecos_table_list(api_key, cache_dir)
    kw = _norm(spec["table_kw"])
    cand = tl[tl["STAT_NAME"].map(_norm).str.contains(kw, regex=False)]
    if "SRCH_YN" in cand:
        cand = cand[cand["SRCH_YN"] == "Y"]
    for ex in spec.get("table_exclude", []):
        cand = cand[~cand["STAT_NAME"].map(_norm).str.contains(_norm(ex), regex=False)]
    cyc = spec.get("cycle", "M")
    if "CYCLE" in cand:
        cand = cand[cand["CYCLE"].fillna("").str.contains(cyc)]
    ikw = _norm(spec["item_kw"])
    tried = []
    for _, t in cand.head(15).iterrows():
        tried.append(t["STAT_NAME"])
        items = ecos_item_list(api_key, t["STAT_CODE"])
        if items.empty:
            continue
        if "GRP_CODE" in items:
            g1 = items[items["GRP_CODE"].astype(str).str.lower().isin(["group1", "grp1", "1"])]
            items = g1 if not g1.empty else items
        if "CYCLE" in items:
            items = items[items["CYCLE"] == cyc]
        names = items["ITEM_NAME"].map(_norm)
        exact = items[names == ikw]
        hit = exact if not exact.empty else items[names.str.contains(ikw, regex=False)]
        if hit.empty:
            continue
        hit = hit.assign(_len=hit["ITEM_NAME"].str.len()).sort_values("_len")
        h = hit.iloc[0]
        return {"stat_code": t["STAT_CODE"], "item1": h["ITEM_CODE"], "stat_name": t["STAT_NAME"],
                "item_name": h["ITEM_NAME"], "how": "resolved"}
    raise LookupError(f"ECOS 자동탐색 실패 ({spec['name']}): table_kw={spec['table_kw']}, "
                      f"item_kw={spec['item_kw']}, 확인한 통계표={tried[:8]}")


def _ecos_time_to_ts(t: str, cycle: str) -> pd.Timestamp:
    t = str(t)
    if cycle == "M":
        return _month_end(pd.Timestamp(year=int(t[:4]), month=int(t[4:6]), day=1))
    if cycle == "Q":
        return _quarter_end(pd.Timestamp(year=int(t[:4]), month=int(t[-1]) * 3, day=1))
    if cycle == "D":
        return pd.Timestamp(t)
    return pd.Timestamp(year=int(t[:4]), month=12, day=31)


def fetch_ecos_series(api_key: str, stat_code: str, item1: str, cycle: str, start: str, end: str,
                      item2_kw: Optional[str] = None) -> Tuple[pd.Series, str]:
    fmt = {"M": "%Y%m", "D": "%Y%m%d", "A": "%Y"}
    if cycle == "Q":
        s_ = f"{pd.Timestamp(start).year}Q{pd.Timestamp(start).quarter}"
        e_ = f"{pd.Timestamp(end).year}Q{pd.Timestamp(end).quarter}"
    else:
        s_, e_ = pd.Timestamp(start).strftime(fmt[cycle]), pd.Timestamp(end).strftime(fmt[cycle])
    rows = ecos_call(api_key, "StatisticSearch", stat_code, cycle, s_, e_, item1)
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.Series(dtype=float), ""
    note = ""
    if item2_kw and "ITEM_NAME2" in df and df["ITEM_NAME2"].notna().any():
        m = df["ITEM_NAME2"].map(_norm).str.contains(_norm(item2_kw), regex=False)
        if m.any():
            df = df[m]
            note = f"item2={df['ITEM_NAME2'].iloc[0]}"
        else:
            note = f"item2 '{item2_kw}' 불일치 -> 첫 항목({df['ITEM_NAME2'].iloc[0]}) 사용"
    if "ITEM_CODE2" in df and df.groupby("TIME").size().max() > 1:
        first2 = df["ITEM_CODE2"].iloc[0]
        df = df[df["ITEM_CODE2"] == first2]
        note += f" | 다중항목 -> ITEM_CODE2={first2}"
    df["ts"] = [_ecos_time_to_ts(t, cycle) for t in df["TIME"]]
    s = pd.Series(pd.to_numeric(df["DATA_VALUE"], errors="coerce").values, index=pd.DatetimeIndex(df["ts"]))
    if cycle == "D":
        s = s.groupby(s.index.map(_month_end)).mean()
    unit = str(df["UNIT_NAME"].iloc[0]) if "UNIT_NAME" in df else ""
    return s.sort_index(), (note + (f" | ECOS단위={unit}" if unit else "")).strip(" |")


def collect_ecos(reg: SeriesRegistry, cfg: dict, log_detail: List[dict]) -> int:
    key = cfg.get("ECOS_API_KEY")
    if not key:
        raise ValueError("ECOS_API_KEY 미설정")
    start = (pd.Timestamp(cfg.get("START", "2010-01")) - pd.DateOffset(years=2)).strftime("%Y-%m-%d")
    end = (pd.Timestamp(cfg.get("END") or pd.Timestamp.today())).strftime("%Y-%m-%d")
    cache = Path(cfg["CACHE_DIR"]) if cfg.get("CACHE_DIR") else None
    n = 0
    for sp in cfg.get("ECOS_SPECS", DEFAULT_ECOS_SPECS):
        try:
            rs = ecos_resolve(key, sp, cache)
            s, note = fetch_ecos_series(key, rs["stat_code"], rs["item1"], sp.get("cycle", "M"),
                                        start, end, sp.get("item2_kw"))
            k = reg.add(sp["name"], s, "거시_KR", sp.get("unit", ""), f"ECOS {rs['stat_code']}/{rs['item1']}",
                        "Q" if sp.get("cycle") == "Q" else "M", sp.get("derive", []),
                        f"{rs.get('stat_name', '')} / {rs.get('item_name', '')} {note}".strip())
            n += k
            log_detail.append({"source": "ecos", "name": sp["name"], "status": "ok" if k else "empty",
                               "stat_code": rs["stat_code"], "item1": rs["item1"],
                               "resolved": f"{rs.get('stat_name', '')} / {rs.get('item_name', '')}",
                               "note": note})
        except Exception as e:
            log_detail.append({"source": "ecos", "name": sp["name"], "status": "fail",
                               "note": f"{type(e).__name__}: {e}"})
    # 반도체 사이클 파생: 출하 YoY - 재고 YoY (양수면 재고 소진 국면)
    sh, iv = reg.get("KR_반도체_출하지수YoY"), reg.get("KR_반도체_재고지수YoY")
    if sh is not None and iv is not None:
        gap = (sh - iv).dropna()
        n += reg.add("KR_반도체_출하재고갭", gap, "거시_KR", "%p", "ECOS 파생", "M", [],
                     "반도체 출하 YoY - 재고 YoY")
    return n


# =============================================================================
# 5. FRED / OECD CLI
# =============================================================================
def fetch_fred(series_id: str, start: str = "2005-01-01") -> pd.Series:
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv"
    r = _http_get(url, params={"id": series_id, "cosd": pd.Timestamp(start).strftime("%Y-%m-%d")})
    df = pd.read_csv(io.StringIO(r.text))
    dcol = "observation_date" if "observation_date" in df.columns else df.columns[0]
    s = pd.Series(pd.to_numeric(df[series_id], errors="coerce").values, index=pd.to_datetime(df[dcol]))
    s = s.dropna()
    # 일간/주간 -> 월평균
    return s.groupby(s.index.map(_month_end)).mean()


def collect_fred(reg: SeriesRegistry, cfg: dict, log_detail: List[dict]) -> int:
    start = cfg.get("START", "2010-01")
    fetch_start = (pd.Timestamp(start) - pd.DateOffset(years=2)).strftime("%Y-%m-%d")  # YoY 계산용 여유
    n = 0
    for name, sid, unit, der in cfg.get("FRED_SPECS", DEFAULT_FRED_SPECS):
        try:
            s = fetch_fred(sid, fetch_start)
            k = reg.add(name, s, "거시_US", unit, f"FRED {sid}", "M", der)
            n += k
            log_detail.append({"source": "fred", "name": name, "status": "ok" if k else "empty", "note": sid})
        except Exception as e:
            log_detail.append({"source": "fred", "name": name, "status": "fail",
                               "note": f"{sid} {type(e).__name__}: {e}"})
        time.sleep(0.2)
    inv, shp = reg.get("US_전자제품_재고"), reg.get("US_전자제품_출하")
    if inv is not None and shp is not None:
        n += reg.add("US_전자제품_재고출하비율", (inv / shp).dropna(), "거시_US", "배", "FRED 파생", "M",
                     [], "A34STI / A34SVS")
    return n


OECD_CLI_URL = ("https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_CLI/"
                "{areas}.M.LI...AA...H")


def fetch_oecd_cli(areas: Sequence[str], start: str = "2005-01") -> pd.DataFrame:
    url = OECD_CLI_URL.format(areas="+".join(areas))
    r = _http_get(url, params={"startPeriod": pd.Timestamp(start).strftime("%Y-%m"),
                               "dimensionAtObservation": "AllDimensions",
                               "format": "csvfilewithlabels"}, timeout=90)
    df = pd.read_csv(io.StringIO(r.text))
    if "MEASURE" in df.columns:
        df = df[df["MEASURE"] == "LI"]
    df["period_end"] = [_month_end(pd.Period(p, "M").to_timestamp()) for p in df["TIME_PERIOD"]]
    df["OBS_VALUE"] = pd.to_numeric(df["OBS_VALUE"], errors="coerce")
    return df.pivot_table(index="period_end", columns="REF_AREA", values="OBS_VALUE", aggfunc="last")


def collect_oecd(reg: SeriesRegistry, cfg: dict) -> int:
    areas = cfg.get("OECD_AREAS", DEFAULT_OECD_AREAS)
    start = (pd.Timestamp(cfg.get("START", "2010-01")) - pd.DateOffset(years=2)).strftime("%Y-%m")
    wide = fetch_oecd_cli(areas, start)
    n = 0
    for a in areas:
        if a in wide.columns:
            n += reg.add(f"CLI_{a}", wide[a], "글로벌선행", "장기평균=100", "OECD CLI", "M",
                         ["diff1", "diff6"], "OECD 경기선행지수 (amplitude adjusted)")
    miss = [a for a in areas if a not in wide.columns]
    if miss:
        print(f"    [INFO] OECD CLI 응답에 없는 지역: {miss}")
    return n


# =============================================================================
# 6. Forward PE/PB (DataGuide -> korea_fw_valuation_from_DG)
# =============================================================================
FW_SHEETS = {"fw_PE": "FM30041400", "fw_PB": "FM30041450"}


def read_fw_from_excel(paths: Sequence[str], tickers: Sequence[str]) -> pd.DataFrame:
    """DataGuide 엑셀 fw_PE / fw_PB 시트에서 지정 종목만 읽기 (DB 미적재 시 폴백)"""
    import openpyxl
    want = set(tickers)
    recs = []
    for p in paths:
        if not p or not Path(p).exists():
            continue
        wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
        try:
            for sheet, item in FW_SHEETS.items():
                if sheet not in wb.sheetnames:
                    continue
                col_idx: Dict[int, str] = {}
                for row in wb[sheet].iter_rows(values_only=True):
                    if not row:
                        continue
                    a = row[0]
                    if isinstance(a, str) and a.strip() == "코드":
                        col_idx = {j: str(v).strip() for j, v in enumerate(row) if j > 0 and str(v).strip() in want}
                    elif isinstance(a, (_dt.datetime, _dt.date)) and col_idx:
                        for j, tk in col_idx.items():
                            v = row[j] if j < len(row) else None
                            if isinstance(v, (int, float)) and not isinstance(v, bool):
                                recs.append((pd.Timestamp(a), tk, item, float(v)))
        finally:
            wb.close()
    return pd.DataFrame(recs, columns=["date", "ticker", "item_code", "value"])


def collect_fw(reg: SeriesRegistry, cfg: dict) -> int:
    tickers: Dict[str, str] = cfg.get("FW_TICKERS", DEFAULT_FW_TICKERS)
    tks = list(tickers)
    ph = ",".join(["%s"] * len(tks))
    table = cfg.get("FW_TABLE", "korea_fs_data_from_DG")
    df, db_err = pd.DataFrame(), ""
    try:
        conn = _connect(cfg["db_info"])
        try:
            df = _read_sql(conn, f"""SELECT date, ticker, item_code, value FROM `{table}`
                                     WHERE ticker IN ({ph}) AND item_code IN ('FM30041400','FM30041450')
                                     ORDER BY date""", tks)
        finally:
            conn.close()
    except Exception as e:
        db_err = f"{type(e).__name__}: {e}"
    src = f"DataGuide({table})"
    if df.empty and cfg.get("FW_EXCEL_FILES"):
        df = read_fw_from_excel(cfg["FW_EXCEL_FILES"], tks)
        src = "DataGuide 엑셀 직접"
        if not df.empty:
            print(f"    [INFO] {table} 에 fw 없음 -> 엑셀에서 직접 읽음: {[Path(p).name for p in cfg['FW_EXCEL_FILES']]}")
    if df.empty:
        raise ValueError(f"{table} 에 fw 데이터가 없고 FW_EXCEL_FILES 에서도 못 읽음 {db_err}".strip())
    df["period_end"] = pd.to_datetime(df["date"]).map(_month_end)
    df = df.sort_values("date").groupby(["ticker", "item_code", "period_end"], as_index=False).last()
    n = 0
    for tk, nm in tickers.items():
        pe = df[(df.ticker == tk) & (df.item_code == "FM30041400")].set_index("period_end")["value"].astype(float)
        pb = df[(df.ticker == tk) & (df.item_code == "FM30041450")].set_index("period_end")["value"].astype(float)
        if not pe.empty:
            # 적자/이익 0 근처 구간의 P/E 는 의미가 없어 0 < PE <= 200 만 남김. 이익수익률은 전 구간 보존
            n += reg.add(f"{nm}_fwd_PE", pe.where((pe > 0) & (pe <= 200)), "밸류에이션", "배",
                         src, "M", [], "P/E(Fwd.12M), 0<PE<=200 구간만")
            n += reg.add(f"{nm}_fwd_이익수익률", (100.0 / pe).where(pe != 0), "밸류에이션", "%",
                         "DataGuide 파생", "M", [], "100 / fwd P/E (음수=적자 예상)")
        if not pb.empty:
            n += reg.add(f"{nm}_fwd_PB", pb, "밸류에이션", "배", src, "M", [], "P/B(Fwd.12M)")
    return n


# =============================================================================
# 7. FMP (하이퍼스케일러 Capex, 미국 반도체 매출)
# =============================================================================
def load_fmp_quarterly(db_info: dict, table: str, tickers: Sequence[str], items: Sequence[str]) -> pd.DataFrame:
    conn = _connect(db_info)
    try:
        cols = _read_sql(conn, f"SHOW COLUMNS FROM `{table}`")["Field"].tolist()
        order_col = next((c for c in ["id", "created_at", "updated_at"] if c in cols), None)
        ph_t = ",".join(["%s"] * len(tickers))
        ph_i = ",".join(["%s"] * len(items))
        sel = "ticker, period, date, item, value" + (f", {order_col}" if order_col else "")
        df = _read_sql(conn, f"SELECT {sel} FROM `{table}` WHERE ticker IN ({ph_t}) AND item IN ({ph_i})",
                       list(tickers) + list(items))
    finally:
        conn.close()
    if df.empty:
        return df
    df = df[~df["period"].astype(str).str.upper().isin(["FY", "ANNUAL", "TTM"])]
    df["date"] = pd.to_datetime(df["date"])
    if order_col:
        df = df.sort_values(order_col)
    df["q_end"] = df["date"].map(_quarter_end)
    # V4 저장 방식은 중복 허용 -> (ticker, 분기, item) 최신 1건만
    df = df.drop_duplicates(subset=["ticker", "q_end", "item"], keep="last")
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    # item 우선순위: items 리스트 앞쪽 우선
    df["prio"] = df["item"].map({it: i for i, it in enumerate(items)})
    df = df.sort_values("prio").drop_duplicates(subset=["ticker", "q_end"], keep="first")
    return df.pivot_table(index="q_end", columns="ticker", values="value", aggfunc="last")


def collect_fmp(reg: SeriesRegistry, cfg: dict, log_detail: List[dict]) -> int:
    n = 0
    for sp in cfg.get("FMP_SPECS", DEFAULT_FMP_SPECS):
        try:
            wide = load_fmp_quarterly(cfg["db_info"], sp["table"], sp["tickers"], sp["items"])
            if wide.empty:
                raise ValueError("데이터 없음")
            if sp.get("abs"):
                wide = wide.abs()
            wide = wide / sp.get("scale", 1.0)
            if sp.get("mode") == "group":
                total, present = group_sum_strict(wide, sp["tickers"])
                k = reg.add(sp["name"], total, "AI수요", sp["unit"], f"FMP {sp['table']}", "Q",
                            ["yoy", "4q"], sp.get("desc", "") + f" | 구성 {present}")
            else:
                k = 0
                for tk in sp["tickers"]:
                    if tk in wide.columns:
                        k += reg.add(f"{sp['name']}_{tk}", wide[tk], "AI수요", sp["unit"],
                                     f"FMP {sp['table']}", "Q", ["yoy"], sp.get("desc", ""))
            n += k
            log_detail.append({"source": "fmp", "name": sp["name"], "status": "ok" if k else "empty",
                               "note": f"tickers={list(wide.columns)}"})
        except Exception as e:
            log_detail.append({"source": "fmp", "name": sp["name"], "status": "fail",
                               "note": f"{type(e).__name__}: {e}"})
    return n


# =============================================================================
# 8. 주가 (FinanceDataReader)
# =============================================================================
def collect_prices(reg: SeriesRegistry, cfg: dict, log_detail: List[dict]) -> int:
    import FinanceDataReader as fdr
    start = (pd.Timestamp(cfg.get("START", "2010-01")) - pd.DateOffset(years=1)).strftime("%Y-%m-%d")
    n = 0
    for name, sym, unit in cfg.get("PRICE_SPECS", DEFAULT_PRICE_SPECS):
        try:
            px = fdr.DataReader(sym, start)
            s = px["Close"].astype(float)
            s = s.groupby(s.index.map(_month_end)).last()
            k = reg.add(name, s, "가격", unit, f"FDR {sym}", "M", ["yoy"], "월말 종가")
            n += k
            log_detail.append({"source": "price", "name": name, "status": "ok" if k else "empty", "note": sym})
        except Exception as e:
            log_detail.append({"source": "price", "name": name, "status": "fail",
                               "note": f"{sym} {type(e).__name__}: {e}"})
    return n


# =============================================================================
# 9. 실행 / 요약 / 저장
# =============================================================================
COLLECTORS: Dict[str, Callable] = {
    "trade": collect_trade, "taiwan": collect_taiwan, "ecos": collect_ecos, "fred": collect_fred,
    "oecd": collect_oecd, "fw": collect_fw, "fmp": collect_fmp, "price": collect_prices,
}
_NEEDS_DETAIL = {"ecos", "fred", "fmp", "price"}


def build_semiconductor_indicators(cfg: dict, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """
    cfg 주요 키
      START, END, ENABLE (dict: 수집원 -> bool), db_info, CACHE_DIR
      TRADE_SOURCE('db'|'api'), TRADE_TABLE, TRADE_COL_MAP, TRADE_EXTRA_WHERE, DATA_GO_KR_KEY, TRADE_SPECS
      TW_SQLITE_PATH, TW_COMPANIES, TW_GROUPS, TW_INDIVIDUAL
      ECOS_API_KEY, ECOS_SPECS / FRED_SPECS / OECD_AREAS / FW_TICKERS / FMP_SPECS / PRICE_SPECS
    반환 dict: long, meta, log, log_detail
    """
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    log, detail = [], []
    for src, fn in COLLECTORS.items():
        if not enable.get(src, False):
            log.append({"source": src, "status": "skip", "series": 0, "sec": 0.0, "message": "비활성"})
            continue
        t0 = time.time()
        if verbose:
            print(f"[{src}] 수집 시작")
        try:
            k = fn(reg, cfg, detail) if src in _NEEDS_DETAIL else fn(reg, cfg)
            st = "ok" if k else "empty"
            msg = ""
            if src in _NEEDS_DETAIL:
                fails = [d for d in detail if d["source"] == src and d["status"] == "fail"]
                if fails:
                    st = "partial" if k else "fail"
                    msg = f"실패 {len(fails)}건: " + "; ".join(d["name"] for d in fails)
        except Exception as e:
            k, st, msg = 0, "fail", f"{type(e).__name__}: {e}"
        sec = round(time.time() - t0, 1)
        log.append({"source": src, "status": st, "series": k, "sec": sec, "message": msg})
        if verbose:
            print(f"[{src}] {st}  series={k}  {sec}s  {msg}")
    return {"long": reg.long_df(), "meta": reg.meta_df(),
            "log": pd.DataFrame(log), "log_detail": pd.DataFrame(detail)}


def latest_snapshot(long_df: pd.DataFrame, meta: pd.DataFrame, since: str = "2010-01-01") -> pd.DataFrame:
    """지표별 최신값, 1년 전 값, 2010 이후 분포상 위치(백분위)"""
    rows = []
    for name, g in long_df.groupby("name"):
        g = g.sort_values("period_end")
        s = pd.Series(g["value"].values, index=pd.DatetimeIndex(g["period_end"]))
        hist = s[s.index >= pd.Timestamp(since)]
        if hist.empty:
            continue
        m = meta.loc[meta["name"] == name].iloc[0] if (meta["name"] == name).any() else None
        freq = m["freq"] if m is not None else "M"
        last_dt, last = s.index[-1], s.iloc[-1]
        yago_dt = last_dt - (pd.DateOffset(years=1))
        yago = s.get(_month_end(yago_dt) if freq == "M" else _quarter_end(yago_dt), np.nan)
        rows.append({
            "category": m["category"] if m is not None else "", "name": name,
            "unit": m["unit"] if m is not None else "", "last_period": last_dt.strftime("%Y-%m"),
            "last": last, "1y_ago": yago,
            "pctile_since": round(float((hist <= last).mean() * 100), 0),
            "median_since": hist.median(), "min_since": hist.min(), "max_since": hist.max(),
            "n_obs": len(hist),
        })
    return pd.DataFrame(rows).sort_values(["category", "name"]).reset_index(drop=True)


CREATE_RESULT_SQL = f"""
CREATE TABLE IF NOT EXISTS {RESULT_TABLE} (
    name        VARCHAR(120) NOT NULL,
    period_end  DATE         NOT NULL,
    value       DOUBLE       NULL,
    category    VARCHAR(30)  NULL,
    unit        VARCHAR(40)  NULL,
    source      VARCHAR(80)  NULL,
    freq        CHAR(1)      NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (name, period_end),
    KEY idx_category (category)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""


def save_to_db(long_df: pd.DataFrame, meta: pd.DataFrame, db_info: dict, chunk: int = 5000) -> int:
    d = long_df.merge(meta[["name", "category", "unit", "source", "freq"]], on="name", how="left")
    sql = (f"INSERT INTO {RESULT_TABLE} (name, period_end, value, category, unit, source, freq) "
           f"VALUES (%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE value=VALUES(value), "
           f"category=VALUES(category), unit=VALUES(unit), source=VALUES(source), freq=VALUES(freq)")
    rows = [(r.name, pd.Timestamp(r.period_end).date(), float(r.value), r.category, r.unit, r.source, r.freq)
            for r in d.itertuples(index=False)]
    conn = _connect(db_info)
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_RESULT_SQL)
            for s in range(0, len(rows), chunk):
                cur.executemany(sql, rows[s:s + chunk])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(rows)


def save_outputs(result: Dict[str, pd.DataFrame], out_dir: Path, tag: Optional[str] = None,
                 db_info: Optional[dict] = None) -> Dict[str, Path]:
    """CSV 4종 저장 (+ 선택: DB upsert). 파일명에 날짜 꼬리표."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = tag or _dt.date.today().strftime("%Y%m%d")
    paths = {
        "series": out_dir / f"semiconductor_series_{tag}.csv",
        "meta": out_dir / f"semiconductor_series_meta_{tag}.csv",
        "snapshot": out_dir / f"semiconductor_snapshot_{tag}.csv",
        "log": out_dir / f"semiconductor_build_log_{tag}.csv",
    }
    long_df = result["long"].copy()
    long_df["period_end"] = pd.to_datetime(long_df["period_end"]).dt.strftime("%Y-%m-%d")
    long_df[LONG_COLS].to_csv(paths["series"], index=False, encoding="utf-8-sig")
    result["meta"].to_csv(paths["meta"], index=False, encoding="utf-8-sig")
    latest_snapshot(result["long"], result["meta"]).to_csv(paths["snapshot"], index=False, encoding="utf-8-sig")
    log = pd.concat([result["log"].assign(level="source"), result["log_detail"].assign(level="detail")],
                    ignore_index=True, sort=False)
    log.to_csv(paths["log"], index=False, encoding="utf-8-sig")
    if db_info:
        n = save_to_db(result["long"], result["meta"], db_info)
        print(f"[DB] {RESULT_TABLE}: {n:,} rows upsert")
    return paths


# =============================================================================
# 10. 사전 점검 (preflight): 실행 전에 수집원별로 "데이터가 나올 수 있는지" 확인
# =============================================================================
def preflight(cfg: dict, test_network: bool = True) -> pd.DataFrame:
    """반환 DataFrame: source, check, status(OK/WARN/FAIL/SKIP), detail"""
    out: List[dict] = []
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})

    def rec(src, check, status, detail=""):
        out.append({"source": src, "check": check, "status": status, "detail": str(detail)[:300]})

    db = cfg.get("db_info")

    # ---- trade
    if enable.get("trade"):
        if cfg.get("TRADE_SOURCE", "db") == "db":
            table = cfg.get("TRADE_TABLE", "korea_monthly_trade_data")
            try:
                conn = _connect(db)
                try:
                    cm = detect_columns(conn, table, TRADE_COL_CANDIDATES, cfg.get("TRADE_COL_MAP"))
                    mapping = {k: v for k, v in cm.items() if k != "_all_columns"}
                    long_cols = None if cm.get("exp_usd") else _long_trade_columns(cm)
                    if long_cols:
                        mapping["(세로형)"] = f"indicator={long_cols[0]}, value={long_cols[1]}"
                        inds = _read_sql(conn, f"SELECT DISTINCT `{long_cols[0]}` AS i FROM `{table}` LIMIT 30")["i"]
                        rec("trade", "indicator 값 -> 매핑", "OK" if any(map_trade_indicator(x) == "exp_usd" for x in inds) else "FAIL",
                            {str(x): map_trade_indicator(x) for x in inds})
                    miss = [k for k in ("period", "hs") + (() if long_cols else ("exp_usd",)) if not cm.get(k)]
                    rec("trade", "컬럼 매핑", "FAIL" if miss else "OK",
                        f"{mapping} | 테이블 컬럼: {cm['_all_columns']}")
                    if cm.get("hs"):
                        smp = _read_sql(conn, f"SELECT DISTINCT `{cm['hs']}` AS hs FROM `{table}` "
                                              f"WHERE CAST(`{cm['hs']}` AS CHAR) LIKE '85%%' LIMIT 8")
                        rec("trade", "HS 샘플값(85로 시작)", "OK" if len(smp) else "FAIL",
                            smp["hs"].tolist() if len(smp) else "85로 시작하는 HS 없음")
                    if cm.get("period"):
                        smp = _read_sql(conn, f"SELECT `{cm['period']}` AS p FROM `{table}` LIMIT 3")
                        rec("trade", "기간 샘플값", "OK", smp["p"].tolist())
                finally:
                    conn.close()
                agg = fetch_trade_from_db(db, table, "854232", cfg.get("TRADE_COL_MAP"),
                                          cfg.get("TRADE_EXTRA_WHERE", ""), verbose=False)
                if agg.empty:
                    rec("trade", "HS 854232 조회", "FAIL", "0행")
                else:
                    rec("trade", "HS 854232 조회", "OK",
                        f"{len(agg)}개월 {agg.index.min():%Y-%m}~{agg.index.max():%Y-%m}, "
                        f"최근 수출 {agg['exp_usd'].iloc[-1] / 1e6:,.0f} 백만달러")
            except Exception as e:
                rec("trade", "DB 조회", "FAIL", f"{type(e).__name__}: {e}")
        else:
            rec("trade", "data.go.kr 키", "OK" if cfg.get("DATA_GO_KR_KEY") else "FAIL",
                "설정됨" if cfg.get("DATA_GO_KR_KEY") else "DATA_GO_KR_KEY 없음")
    else:
        rec("trade", "-", "SKIP")

    # ---- taiwan
    if enable.get("taiwan"):
        p = cfg.get("TW_SQLITE_PATH")
        if not p or not Path(p).exists():
            rec("taiwan", "revenue.db", "FAIL", f"경로 없음: {p}")
        else:
            try:
                w = load_tw_revenue(p, list(cfg.get("TW_COMPANIES", TW_COMPANIES)))
                rec("taiwan", "회사 수", "OK" if len(w.columns) else "FAIL",
                    f"{len(w.columns)}개사, {w.index.min():%Y-%m}~{w.index.max():%Y-%m}" if len(w.columns) else "0개사")
            except Exception as e:
                rec("taiwan", "revenue.db 조회", "FAIL", f"{type(e).__name__}: {e}")
    else:
        rec("taiwan", "-", "SKIP")

    # ---- ecos
    if enable.get("ecos"):
        key = cfg.get("ECOS_API_KEY")
        if not key:
            rec("ecos", "API 키", "FAIL", "ECOS_API_KEY 없음 -> ECOS 지표 전부(출하-재고 갭 포함) 생성 안 됨")
        elif test_network:
            try:
                ym = (pd.Timestamp.today() - pd.DateOffset(months=3)).strftime("%Y%m")
                rows = ecos_call(key, "StatisticSearch", "722Y001", "M", ym, ym, "0101000", start=1, end=5)
                rec("ecos", "API 키/호출", "OK", f"기준금리 {ym} = {rows[0]['DATA_VALUE'] if rows else '없음'}")
                cache = Path(cfg["CACHE_DIR"]) if cfg.get("CACHE_DIR") else None
                for sp in cfg.get("ECOS_SPECS", DEFAULT_ECOS_SPECS):
                    try:
                        rs = ecos_resolve(key, sp, cache)
                        rec("ecos", sp["name"], "OK",
                            f"{rs['stat_code']}/{rs['item1']} {rs.get('stat_name', '')} / {rs.get('item_name', '')}")
                    except Exception as e:
                        rec("ecos", sp["name"], "FAIL", f"{type(e).__name__}: {e}")
            except Exception as e:
                rec("ecos", "API 키/호출", "FAIL", f"{type(e).__name__}: {e}")
        else:
            rec("ecos", "API 키", "OK", "설정됨 (네트워크 점검 생략)")
    else:
        rec("ecos", "-", "SKIP")

    # ---- fw
    if enable.get("fw"):
        table = cfg.get("FW_TABLE", "korea_fs_data_from_DG")
        tks = list(cfg.get("FW_TICKERS", DEFAULT_FW_TICKERS))
        try:
            conn = _connect(db)
            try:
                ph = ",".join(["%s"] * len(tks))
                d = _read_sql(conn, f"SELECT ticker, item_code, COUNT(*) AS n, MAX(date) AS max_date FROM `{table}` "
                                    f"WHERE ticker IN ({ph}) AND item_code IN ('FM30041400','FM30041450') "
                                    f"GROUP BY ticker, item_code", tks)
            finally:
                conn.close()
            if d.empty:
                xl = [p for p in (cfg.get("FW_EXCEL_FILES") or []) if p and Path(p).exists()]
                if xl:
                    rec("fw", f"{table} fw 행", "WARN",
                        f"DB 0행 -> 엑셀 직접 읽기로 대체: {[Path(p).name for p in xl]} "
                        f"(DB 적재는 dataguide_fs_loader_v4 Cell 4)")
                else:
                    rec("fw", f"{table} fw 행", "FAIL",
                        "DB 0행, FW_EXCEL_FILES 도 없음 -> dataguide_fs_loader_v4 Cell 4 실행 또는 엑셀 경로 지정")
            else:
                rec("fw", f"{table} fw 행", "OK",
                    "; ".join(f"{r.ticker}/{r.item_code}: {r.n}행~{r.max_date}" for r in d.itertuples()))
        except Exception as e:
            rec("fw", f"{table} 조회", "FAIL", f"{type(e).__name__}: {e}")
    else:
        rec("fw", "-", "SKIP")

    # ---- fmp
    if enable.get("fmp"):
        for sp in cfg.get("FMP_SPECS", DEFAULT_FMP_SPECS):
            try:
                w = load_fmp_quarterly(db, sp["table"], sp["tickers"], sp["items"])
                rec("fmp", sp["name"], "OK" if not w.empty else "FAIL",
                    f"{list(w.columns)} ~{w.index.max():%Y-%m}" if not w.empty else "0행")
            except Exception as e:
                rec("fmp", sp["name"], "FAIL", f"{type(e).__name__}: {e}")
    else:
        rec("fmp", "-", "SKIP")

    # ---- 네트워크 (FRED)
    if test_network and enable.get("fred"):
        try:
            s_ = fetch_fred("UNRATE", (pd.Timestamp.today() - pd.DateOffset(years=1)).strftime("%Y-%m-%d"))
            rec("fred", "FRED 호출", "OK", f"UNRATE 최신 {s_.index.max():%Y-%m}")
        except Exception as e:
            rec("fred", "FRED 호출", "FAIL", f"{type(e).__name__}: {e}")

    return pd.DataFrame(out)
