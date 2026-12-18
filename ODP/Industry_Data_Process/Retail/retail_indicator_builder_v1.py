# -*- coding: utf-8 -*-
"""
retail_indicator_builder_v1.py -- 유통 업종 지표 생성기 (v1, 2026-12-19)

기준: 지표상회 업종지표 '22년 5월호 '4.유통지표' 시트와 '4-1' 데이터 시트
형식: 항공·화장품 엔진과 같은 long format (name, period_end, value) + meta, 반환 dict long/meta/log/log_detail/choice

원칙: 'DB 먼저, 없을 때만 API', 계산 결과는 공용 저장소(kr_industry_indicator_*)에 레시피 키로 한 벌만
  통계청      kr_kosis_series_info + kr_kosis_data (KOSIS_API_v8~)
                DT_1K41003 업태별 판매액(경상, 2020-01~): 백화점·대형마트·편의점·면세점·무점포·슈퍼·전문소매·승용차연료
                DT_1K41002 상품군별 판매액: 승용차·가전·통신기기컴퓨터·가구·의복·신발가방·음식료품·화장품·계
                DT_1KE10041 / DT_1KE10071 온라인쇼핑 거래액 (전체, 모바일)
              DB 에 없으면 KOSIS API 직접 (원자료 표에는 쓰지 않음, 화장품 엔진과 같은 방식)
  한국은행    bok_economic_indicators (소비자심리지수, 소비자물가지수, 소매판매액지수_계절조정)
              신용카드 이용금액은 ECOS 통계표 목록에서 '신용카드' 표를 찾아 후보를 만들고 지표상회 원본과 가장 비슷한 것을 고름
  관광공사    kr_tourism_visitors_monthly: 중국인 방한객(E), 방한 외래객 전체(E), 국민 출국자(D)
              (화장품·항공과 같은 키 tour|E|중국, tour|E|ALL, tour|D|ALL -> DB 에는 한 벌)
  산업통상부  kr_motir_retail (motir_retail_sales_v1: 주요 유통업체 매출동향 보도자료 표) + 수동 입력 CSV
              백화점·대형마트·편의점·SSM·온라인 매출 증감률, 편의점 점포수·점포당 매출 증감률
  수동 입력   retail_manual_input_v1.csv: 산업부 과거값, 면세점협회 매출·외국인 객단가(달러), 호텔신라 알선수수료 비율
              (지표상회 22년 5월호 값으로 2015~2022-03 을 채워 둠. 이후 달은 이어 적거나 수집기 사용)
  주가        FinanceDataReader 월말 종가 (백화점·마트·편의점·면세·홈쇼핑·쿠팡)

지표상회 계산식 (원본 값에서 확인)
  면세점_거래액성장율 = 면세점 거래액 3개월 합 전년비 (월 전년비 아님)
  온라인_성장율 = 무점포소매 거래액 월 전년비,  신용카드_성장율 = 신용카드 이용금액 월 전년비
  백화점·대형마트·편의점 거래액은 KOSIS DT_1K41003 과 같은 값 (2020-01~2022-03 비율 1.000)

★ = 가이드 본문이 중요하다고 한 지표: 백화점·대형마트 거래액 증감율, 면세점 매출·객단가·알선수수료·중국인 방문자,
    편의점 점포증가율·점포당 매출 증가율, 선행지표 소비자심리지수

Python 3.9. 코드에 이모지 없음. API 키는 DATA/KEYS.py 의 KEYS (TOUR/ODPD, ECOS_API_KEY/BOK, KOSIS).
"""
from __future__ import annotations

import datetime as _dt
import importlib
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import unquote

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
INDUSTRY = "유통"
FILE_PREFIX = "retail"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "series_key", "category", "unit", "source", "freq", "description", "star", "grp",
             "jipyo_name", "sort_order"]
REF_CSV = "jipyo_retail_ref_v1.csv"
MANUAL_CSV = "retail_manual_input_v1.csv"

T_TOUR, T_TOUR_C, T_TOUR_V = "kr_tourism_visitors_monthly", "kr_tourism_country_info", "kr_tourism_visitors_monthly_vintage"
T_KOSIS_I, T_KOSIS_D = "kr_kosis_series_info", "kr_kosis_data"
T_BOK = "bok_economic_indicators"
T_MOTIR = "kr_motir_retail"

TOUR_URL = "http://openapi.tour.go.kr/openapi/service/EdrcntTourismStatsService/getEdrcntTourismStatsList"
ECOS_BASE = "https://ecos.bok.or.kr/api"
KOSIS_URL = "https://kosis.kr/openapi/Param/statisticsParameterData.do"

# =============================================================================
# 0. 지표 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
DER_FLOW = ["yoy", "3m", "3m_yoy"]
# 업태별 판매액 (DT_1K41003, 항목 T1 경상금액). 화장품 엔진과 같은 레시피 키 kosis|101/DT_1K41003|T1|{분류코드}
KOSIS_STORE = [  # name, 분류 이름 후보, star, 지표상회 이름, 범주
    ("백화점_거래액", ["백화점"], 1, "백화점_거래액", "업태"),
    ("대형마트_거래액", ["대형마트"], 1, "대형마트_거래액", "업태"),
    ("편의점_거래액", ["편의점"], 0, "편의점_거래액", "업태"),
    ("면세점_거래액", ["면세점"], 1, "면세점_거래액", "면세점"),
    ("무점포소매_거래액", ["무점포소매", "무점포"], 0, "무점포소매(온라인)_거래액", "온라인·결제"),
    ("슈퍼마켓잡화점_거래액", ["슈퍼마켓및잡화점", "슈퍼마켓"], 0, None, "업태"),
    ("전문소매점_거래액", ["전문소매점"], 0, None, "업태"),
    ("승용차연료소매점_거래액", ["승용차및연료소매점"], 0, None, "업태"),
]
STORE_TYPES_8 = [x[0] for x in KOSIS_STORE]
# 상품군별 판매액 (DT_1K41002, 항목 T1). 이름은 지표상회 열 이름 그대로 + '_판매액'
KOSIS_GOODS = [  # name, 분류 이름 후보, 지표상회 이름, 묶음
    ("승용차_판매액", ["승용차"], "승용차", "내구재"),
    ("가전제품_판매액", ["가전제품"], "가전제품", "내구재"),
    ("통신기기컴퓨터_판매액", ["통신기기및컴퓨터", "통신기기컴퓨터", "통신기기"], "통신기기_컴퓨터", "내구재"),
    ("가구_판매액", ["가구"], "가구", "내구재"),
    ("의복_판매액", ["의복"], "의복", "준내구재"),
    ("신발가방_판매액", ["신발및가방", "신발가방", "신발"], "신발가방", "준내구재"),
    ("음식료품_판매액", ["음식료품"], "음식료품", "비내구재"),
    ("화장품_판매액", ["화장품"], "화장품", "비내구재"),
]
GOODS_TOTAL = ["계", "총지수", "합계", "전체", "총액"]       # 화장품 엔진의 '소매판매액_전체' 와 같은 후보
KOSIS_ONLINE = [  # name, tbl, itm 후보, 분류1 후보, 분류2 후보
    ("온라인쇼핑_거래액", "DT_1KE10041", ["T20", "T10", "T1"], ["합계", "계", "전체"], ["합계", "계", "전체"]),
    ("모바일쇼핑_거래액", "DT_1KE10071", ["T20", "T10", "T1"], ["모바일쇼핑", "모바일"], ["합계", "계", "전체"]),
]
BOK_SPECS = [  # name, bok Index_Name, 레시피, 단위, derive, star, 지표상회 이름, ECOS (stat, item1, item2 kw)
    ("소비자심리지수", "소비자심리지수", "ecos|511Y002|FME", "2003~2021=100", ["diff1"], 1, "소비자심리지수",
     ("511Y002", "FME", "전체")),
    ("소비자물가지수", "소비자물가지수", "ecos|901Y009|0", "2020=100", ["yoy"], 0, None, ("901Y009", "0", None)),
    ("소매판매액지수_계절조정", "소매판매액지수_계절조정", "ecos|901Y100|G0", "2020=100", ["yoy", "3m_yoy"], 0, None,
     ("901Y100", "G0", "계절")),
]
CARD_TABLE_KW = ["신용카드"]                       # ECOS 통계표 이름에 이 말이 들어간 월별 표를 후보로
CARD_TOP_ITEMS = ["합계", "계", "전국", "전체", "총계", "신용카드", "개인"]
MOTIR_SERIES = [  # 수집기 이름, 등록 이름, star, 설명
    ("백화점_매출증감률", "산업부_백화점_매출증감률", 1, "지표상회 '백화점_성장율(YoY)'"),
    ("대형마트_매출증감률", "산업부_대형마트_매출증감률", 1, "지표상회 '대형마트_성장율(YoY)'"),
    ("편의점_매출증감률", "산업부_편의점_매출증감률", 0, "지표상회 '편의점_성장율'"),
    ("편의점_점포수증감률", "산업부_편의점_점포수증감률", 1, "지표상회 '편의점_점포증가율'"),
    ("편의점_점포당매출증감률", "산업부_편의점_점포당매출증감률", 1, "지표상회 '점포당_매출액증가율'"),
    ("준대규모점포_매출증감률", "산업부_SSM_매출증감률", 0, "준대규모점포(SSM)"),
    ("온라인_매출증감률", "산업부_온라인_매출증감률", 0, "지표상회 '무점포소매(온라인)_성장율'"),
    ("오프라인_매출증감률", "산업부_오프라인_매출증감률", 0, "오프라인 업체 합계"),
    ("전체_매출증감률", "산업부_전체_매출증감률", 0, "주요 유통업체 전체"),
]
MOTIR_JIPYO = {"산업부_백화점_매출증감률": "백화점_성장율(YoY)", "산업부_대형마트_매출증감률": "대형마트_성장율(YoY)",
               "산업부_편의점_매출증감률": "편의점_성장율", "산업부_편의점_점포수증감률": "편의점_점포증가율",
               "산업부_편의점_점포당매출증감률": "점포당_매출액증가율", "산업부_온라인_매출증감률": "무점포소매(온라인)_성장율"}
MANUAL_OTHER = [  # 수동 입력 series, 등록 이름, 단위, derive, star, 레시피, 설명, 지표상회 이름
    ("면세점매출_달러", "면세점매출_달러", "USD", ["yoy", "3m_yoy"], 1, "manual|면세점협회|매출", "한국면세점협회 월 매출 (달러)", "면세점매출"),
    ("외국인객단가_달러", "외국인객단가_달러", "USD", ["yoy"], 1, "manual|면세점협회|외국인객단가", "면세점협회 외국인 1인당 구매액 (달러)", "외국인객단가"),
    ("알선수수료비율", "알선수수료비율", "%", ["diff12"], 1, "manual|호텔신라|알선수수료비율", "호텔신라 사업보고서 송객수수료 비율", "알선수수료비율"),
]
PRICE_SPECS = [
    ("롯데쇼핑_주가", "023530", "백화점"), ("신세계_주가", "004170", "백화점"), ("현대백화점_주가", "069960", "백화점"),
    ("이마트_주가", "139480", "마트·편의점"), ("BGF리테일_주가", "282330", "마트·편의점"), ("GS리테일_주가", "007070", "마트·편의점"),
    ("호텔신라_주가", "008770", "면세·온라인"), ("현대홈쇼핑_주가", "057050", "면세·온라인"), ("쿠팡_주가", "CPNG", "면세·온라인"),
]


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


JIPYO_SPECIAL = {
    ("면세점_거래액", "3m_yoy"): "면세점_거래액성장율",
    ("무점포소매(온라인)_거래액", "yoy"): "온라인_성장율",
    ("신용카드이용금액", "yoy"): "신용카드_성장율",
    ("백화점_거래액", "yoy"): None, ("대형마트_거래액", "yoy"): None,     # 원본 YoY 는 산업부 값 (따로 비교)
}


def jipyo_derived(j: str, how: Optional[str]) -> Optional[str]:
    """지표상회 원본의 파생 열 이름 (없으면 None). 원본 YoY 는 % (4-1 시트는 % 로 적혀 있음)."""
    if how is None:
        return j
    if (j, how) in JIPYO_SPECIAL:
        return JIPYO_SPECIAL[(j, how)]
    if how == "yoy":
        return j + "YoY"
    if how == "3m":
        return j + "(3M평균)"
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
# 2. 원자료 접근 (DB 먼저, API 보충, 관광 원 표에는 없는 행만 추가)
# =============================================================================
class Raw:
    def __init__(self, engine, cfg: dict, log: List[dict]):
        self.e = engine
        self.cfg = cfg
        self.log = log
        self._tables: Optional[set] = None
        self.write_back = bool(cfg.get("WRITE_RAW_BACK", True))
        self.start_fetch = (pd.Timestamp(cfg.get("START", "2010-01")) - pd.DateOffset(years=2)).strftime("%Y-%m")
        self.end_fetch = cfg.get("END") or last_month()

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


    # ---------------------------------------------------------------- KOSIS (DB 먼저, 없으면 API 직접)
    def kosis(self, org: str, tbl: str, itms: Sequence[str], c1_names: Sequence[str],
              c2_names: Optional[Sequence[str]] = None) -> Tuple[Optional[pd.Series], str, str]:
        """반환: (시리즈, 레시피, 출처설명). 분류 이름은 공백·가운뎃점을 무시하고 같으면 일치, 없으면 포함.
        레시피는 화장품 엔진과 같은 kosis|org/tbl|itm|c1코드 (분류2가 있으면 |c2코드)."""
        want1 = [_norm(x) for x in c1_names]
        want2 = [_norm(x) for x in (c2_names or [])]
        itms = [itms] if isinstance(itms, str) else list(itms)

        def pick(df, col, want):
            n = df[col].map(_norm)
            for w in want:
                h = df[n == w]
                if len(h):
                    return h
            for w in want:
                h = df[n.str.contains(w, regex=False)]
                if len(h):
                    return h.assign(_l=h[col].astype(str).str.len()).sort_values("_l").drop(columns="_l")
            return df.iloc[0:0]

        if self.has(T_KOSIS_I) and self.has(T_KOSIS_D):
            info = self.q(f"""SELECT series_id, itm_id, itm_name, c1_code, c1_name, c2_code, c2_name, unit
                              FROM {T_KOSIS_I} WHERE org_id = :o AND tbl_id = :t""", o=org, t=tbl) \
                if self._has_col(T_KOSIS_I, "c2_code") else \
                self.q(f"""SELECT series_id, itm_id, itm_name, c1_code, c1_name, c2_name, unit
                           FROM {T_KOSIS_I} WHERE org_id = :o AND tbl_id = :t""", o=org, t=tbl)
            if len(info):
                it = info[info["itm_id"].astype(str).isin(itms) | info["itm_name"].map(_norm).isin([_norm("경상금액"), _norm("거래액")])]
                if want2:
                    it = it[it["c2_name"].notna()]
                    it = pick(it, "c2_name", want2) if len(it) else it
                else:
                    it = it[it["c2_name"].isna() | it["c2_name"].map(_norm).isin(["", "계", "합계", "전체"])]
                hit = pick(it, "c1_name", want1) if len(it) else it
                if len(hit):
                    h = hit.iloc[0]
                    d = self.q(f"SELECT period_end, value FROM {T_KOSIS_D} WHERE series_id = :s", s=h["series_id"])
                    if len(d):
                        s = _ser(d, "period_end", "value")
                        c2c = f"|{h['c2_code']}" if want2 and "c2_code" in h and isinstance(h.get("c2_code"), str) else ""
                        self.note("kosis", f"{tbl} {h['c1_name']}" + (f"/{h['c2_name']}" if want2 else ""), "ok",
                                  f"DB {h['series_id']} {len(s)}개월 ({s.index.min():%Y-%m}~{s.index.max():%Y-%m})")
                        return (s, f"kosis|{org}/{tbl}|{h['itm_id']}|{h['c1_code']}{c2c}",
                                f"KOSIS {org}/{tbl} {h['c1_name']}" + (f" / {h['c2_name']}" if want2 else "") + " (DB)")
        key = self.cfg.get("KOSIS_KEY")
        if not key or not self.api_on("kosis"):
            self.note("kosis", f"{tbl} {c1_names[0]}", "empty",
                      "DB 에 없음 + KOSIS 키 없음 -> KOSIS_API 등록표에 통계표 추가" if not key else "DB 에 없음 (API 꺼짐)")
            return None, "", ""
        last_err = ""
        for itm in itms:
            try:
                n = (pd.Period(self.end_fetch, "M") - pd.Period(self.start_fetch, "M")).n + 1
                r = _http_get(KOSIS_URL, {"method": "getList", "apiKey": key, "itmId": itm, "objL1": "ALL",
                                          "objL2": "ALL" if want2 else "", "format": "json", "jsonVD": "Y", "prdSe": "M",
                                          "newEstPrdCnt": str(n), "orgId": org, "tblId": tbl}, timeout=60)
                js = r.json()
                if isinstance(js, dict):
                    raise RuntimeError(js.get("errMsg") or js)
                df = pd.DataFrame(js)
                if want2 and "C2_NM" in df:
                    df = pick(df, "C2_NM", want2)
                    df = df[df["C2"] == df["C2"].iloc[0]] if len(df) else df
                g = pick(df, "C1_NM", want1)
                if len(g):
                    g = g[g["C1"] == g["C1"].iloc[0]]
                    s = pd.Series(pd.to_numeric(g["DT"], errors="coerce").values,
                                  index=[_month_end(pd.Timestamp(f"{p[:4]}-{p[4:6]}-01")) for p in g["PRD_DE"].astype(str)])
                    c2c = f"|{g['C2'].iloc[0]}" if want2 and "C2" in g else ""
                    self.note("kosis", f"{tbl} {g['C1_NM'].iloc[0]}", "ok",
                              f"API 직접 {len(s)}개월 (원자료 표 미기록 -> KOSIS_API 등록 권장)")
                    return (s.sort_index(), f"kosis|{org}/{tbl}|{itm}|{g['C1'].iloc[0]}{c2c}",
                            f"KOSIS {org}/{tbl} {g['C1_NM'].iloc[0]} (API)")
                last_err = f"분류 {c1_names} 없음. 있는 분류 예: {df['C1_NM'].unique()[:10].tolist() if 'C1_NM' in df else []}"
            except Exception as ex:
                last_err = f"{type(ex).__name__}: {ex}"
        self.note("kosis", f"{tbl} {c1_names[0]}", "fail", last_err)
        return None, "", ""

    def _has_col(self, table: str, col: str) -> bool:
        try:
            from sqlalchemy import inspect
            return col in {c["name"] for c in inspect(self.e).get_columns(table)}
        except Exception:
            return False

    # ---------------------------------------------------------------- 신용카드 (ECOS 표 목록에서 후보 찾기)
    def ecos_card_candidates(self) -> List[dict]:
        key = self.cfg.get("ECOS_KEY")
        if not key or not self.api_on("ecos"):
            self.note("ecos", "신용카드이용금액", "skip", "ECOS 키 없음" if not key else "API 꺼짐")
            return []
        cache = Path(self.cfg.get("CACHE_DIR") or (HERE / "_cache")) / "ecos_table_list.json"
        try:
            if cache.exists() and (time.time() - cache.stat().st_mtime) < 30 * 86400:
                tl = pd.DataFrame(json.loads(cache.read_text(encoding="utf-8")))
            else:
                rows = ecos_call(key, "StatisticTableList")
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
                tl = pd.DataFrame(rows)
        except Exception as ex:
            self.note("ecos", "신용카드 표 목록", "fail", f"{type(ex).__name__}: {ex}")
            return []
        names = tl["STAT_NAME"].map(_norm)
        cand = tl[names.apply(lambda x: any(_norm(k) in x for k in CARD_TABLE_KW))]
        if "SRCH_YN" in cand:
            cand = cand[cand["SRCH_YN"] == "Y"]
        if "CYCLE" in cand:
            cand = cand[cand["CYCLE"].fillna("").str.contains("M")]
        top = [_norm(x) for x in CARD_TOP_ITEMS]
        out = []
        for _, t in cand.head(8).iterrows():
            try:
                items = pd.DataFrame(ecos_call(key, "StatisticItemList", t["STAT_CODE"]))
                if items.empty:
                    continue
                if "CYCLE" in items:
                    items = items[items["CYCLE"] == "M"]
                if "GRP_CODE" in items:
                    items = items[items["GRP_CODE"] == items["GRP_CODE"].iloc[0]]
                nn = items["ITEM_NAME"].map(_norm)
                hit = items[nn.isin(top)]
                h = hit.iloc[0] if len(hit) else items.iloc[0]
                rows = ecos_call(key, "StatisticSearch", t["STAT_CODE"], "M",
                                 pd.Timestamp(self.start_fetch).strftime("%Y%m"),
                                 pd.Timestamp(self.end_fetch).strftime("%Y%m"), h["ITEM_CODE"])
                df = pd.DataFrame(rows)
                if df.empty:
                    continue
                code2, lab2 = "", ""
                if "ITEM_CODE2" in df and df["ITEM_CODE2"].notna().any() and df.groupby("TIME").size().max() > 1:
                    n2 = df["ITEM_NAME2"].map(_norm)
                    sel = df[n2.isin(top)]
                    c2 = (sel if len(sel) else df)["ITEM_CODE2"].iloc[0]
                    df = df[df["ITEM_CODE2"] == c2]
                    code2, lab2 = f"|{c2}", f" / {df['ITEM_NAME2'].iloc[0]}"
                if "ITEM_CODE3" in df and df.groupby("TIME").size().max() > 1:
                    df = df[df["ITEM_CODE3"] == df["ITEM_CODE3"].iloc[0]]
                idx = [_month_end(pd.Timestamp(f"{str(x)[:4]}-{str(x)[4:6]}-01")) for x in df["TIME"]]
                s = pd.Series(pd.to_numeric(df["DATA_VALUE"], errors="coerce").values, index=pd.DatetimeIndex(idx)).sort_index()
                out.append({"label": f"ECOS {t['STAT_CODE']} {t['STAT_NAME']} / {h['ITEM_NAME']}{lab2}", "s": s,
                            "recipe": f"ecos|{t['STAT_CODE']}|{h['ITEM_CODE']}{code2}",
                            "unit": str(df["UNIT_NAME"].iloc[0]) if "UNIT_NAME" in df else ""})
            except Exception as ex:
                self.note("ecos", f"신용카드 후보 {t['STAT_CODE']}", "fail", f"{type(ex).__name__}: {ex}")
        self.note("ecos", "신용카드 후보", "ok" if out else "empty", f"{len(out)}개: " + "; ".join(c["label"] for c in out)[:250])
        return out

    # ---------------------------------------------------------------- 산업통상부 (수집기 표 + 수동 입력)
    def motir(self) -> pd.DataFrame:
        """반환: name, period_end, value, origin(db/manual). DB(kr_motir_retail) 가 수동 입력보다 우선.
        DB 가 지난달보다 2개월 넘게 뒤처지면 motir_retail_sales_v1 수집 함수로 최근 보도자료를 읽는다."""
        frames = []
        if self.api_on("motir"):
            self._motir_fill()
        if self.has(T_MOTIR) or self._motir_new:
            try:
                d = self.q(f"SELECT i.name, d.period_end, d.value FROM {T_MOTIR} d JOIN {T_MOTIR}_info i "
                           f"ON i.series_id = d.series_id")
                d["period_end"] = pd.to_datetime(d["period_end"]).map(_month_end)
                frames.append(d.assign(origin="db"))
                self.note("motir", T_MOTIR, "ok", f"{d['name'].nunique()}개 계열, ~{d['period_end'].max():%Y-%m}" if len(d) else "비어 있음")
            except Exception as ex:
                self.note("motir", T_MOTIR, "fail", f"{type(ex).__name__}: {ex}")
        if self._motir_df is not None and len(self._motir_df):
            frames.append(self._motir_df[["name", "period_end", "value"]].assign(origin="db"))
        m = self.manual()
        m = m[m["source"].astype(str).str.contains("산업")]
        if len(m):
            frames.append(m.rename(columns={"series": "name"})[["name", "period_end", "value"]].assign(origin="manual"))
        if not frames:
            return pd.DataFrame(columns=["name", "period_end", "value", "origin"])
        a = pd.concat(frames, ignore_index=True)
        a["pri"] = (a["origin"] == "db").astype(int)
        a = a.sort_values("pri").drop_duplicates(["name", "period_end"], keep="last")
        return a.drop(columns="pri")

    _motir_new = False
    _motir_df: Optional[pd.DataFrame] = None

    def _motir_fill(self) -> None:
        last = None
        if self.has(T_MOTIR):
            try:
                v = self.q(f"SELECT MAX(period_end) AS m FROM {T_MOTIR}")["m"].iloc[0]
                last = pd.Timestamp(v) if v is not None else None
            except Exception:
                last = None
        target = pd.Period(self.end_fetch, "M") - 1          # 보도자료는 다음 달 말에 나온다
        if last is not None and last.to_period("M") >= target:
            return
        mod_name = find_module("motir_retail_sales_v", _sibling_dirs())
        if mod_name is None:
            self.note("motir", "수집기", "skip", "motir_retail_sales_v1.py 를 찾지 못함 -> 수동 입력 CSV 만 사용")
            return
        try:
            mod = importlib.import_module(mod_name)
            pages = 1 if last is not None else int(self.cfg.get("MOTIR_PAGES", 3))
            df = mod.collect(self.e if self.can_write() else None, pages=pages, write=self.can_write(),
                             log=lambda s: None)
            self._motir_df = df.sort_values("release_month").drop_duplicates(["name", "period_end"], keep="last") \
                if len(df) else None
            self._motir_new = len(df) > 0 and self.can_write()
            self._tables = None
            self.note("motir", "보도자료 수집", "ok" if len(df) else "empty",
                      f"{df['release_month'].nunique() if len(df) else 0}건, {df['name'].nunique() if len(df) else 0}개 계열"
                      + ("" if len(df) else " -> python motir_retail_sales_v1.py --probe 로 사이트 구조 확인"))
        except Exception as ex:
            self.note("motir", "보도자료 수집", "fail", f"{type(ex).__name__}: {ex}")

    # ---------------------------------------------------------------- 수동 입력
    _manual: Optional[pd.DataFrame] = None

    def manual(self) -> pd.DataFrame:
        if self._manual is not None:
            return self._manual
        p = self.cfg.get("MANUAL_CSV")
        cands = [Path(p) if p else None, HERE / MANUAL_CSV, Path.cwd() / MANUAL_CSV]
        path = next((c for c in cands if c is not None and c.exists()), None)
        if path is None:
            self.note("manual", MANUAL_CSV, "empty", f"파일 없음 -> {HERE} 에 두세요")
            self._manual = pd.DataFrame(columns=["period_end", "source", "series", "value", "unit"])
            return self._manual
        d = pd.read_csv(path, encoding="utf-8-sig")
        d["period_end"] = pd.to_datetime(d["period_end"]).map(_month_end)
        d["value"] = pd.to_numeric(d["value"], errors="coerce")
        d = d.dropna(subset=["value"])
        self.note("manual", MANUAL_CSV, "ok", f"{path.name} | " + ", ".join(
            f"{s} ~{g['period_end'].max():%Y-%m}" for s, g in d.groupby("series")))
        self._manual = d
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
def _ratio(a: Optional[pd.Series], b: Optional[pd.Series], mult: float = 100.0) -> Optional[pd.Series]:
    if a is None or b is None:
        return None
    j = pd.concat([a, b], axis=1).dropna()
    j = j[j.iloc[:, 1] > 0]
    return (j.iloc[:, 0] / j.iloc[:, 1] * mult) if len(j) else None


def build_store(reg: SeriesRegistry, raw: Raw, cfg: dict, ref: Dict[str, pd.Series], choice: List[dict]) -> int:
    """업태별 판매액 (DT_1K41003), 유통업 전체, 업태 비중, 소비심리·물가."""
    n = 0
    lv = {}
    for name, c1, star, jp, cat in cfg.get("KOSIS_STORE", KOSIS_STORE):
        s, recipe, src = raw.kosis("101", "DT_1K41003", ["T1"], c1)
        if s is None:
            continue
        lv[name] = s
        if jp and jp in ref:
            choose(name, [{"label": src, "s": s}], jp, ref, choice)
        der = DER_FLOW + (["vs2019"] if s.index.min().year <= 2019 else [])
        n += reg.add(name, s, recipe, cat, "백만원", src, der, f"통계청 소매업태별 판매액 (경상) {c1[0]}", star, jp,
                     derive_star=["yoy", "3m_yoy"])
    # 유통업 전체: 상품군별 '계'(화장품 엔진과 같은 키) vs 업태 8개 합 -> 지표상회 원본과 비슷한 것
    cands = []
    s, recipe, src = raw.kosis("101", "DT_1K41002", ["T1"], GOODS_TOTAL)
    if s is not None:
        cands.append({"label": f"{src} (상품군별 계)", "s": s, "recipe": recipe, "src": src})
    if len(lv) == len(STORE_TYPES_8):
        tot = pd.concat(lv.values(), axis=1).dropna().sum(axis=1)
        cands.append({"label": "DT_1K41003 업태 8개 합", "s": tot, "recipe": "calc|sum|kosis|101/DT_1K41003|T1|8업태",
                      "src": "계산 (KOSIS 업태별 합)"})
    if cands:
        k = choose("유통업_전체거래액", cands, "유통업_전체거래액", ref, choice)
        c = cands[k]
        n += reg.add("유통업_전체거래액", c["s"], c["recipe"], "업태", "백만원", c["src"], DER_FLOW, c["label"], 0,
                     "유통업_전체거래액")
    # 업태 비중 (8개 합 기준)
    if len(lv) == len(STORE_TYPES_8):
        tot = pd.concat(lv.values(), axis=1).dropna().sum(axis=1)
        for name in ("무점포소매_거래액", "백화점_거래액", "대형마트_거래액", "편의점_거래액", "면세점_거래액"):
            short = name.replace("_거래액", "")
            n += reg.add(f"{short}_비중", _ratio(lv[name], tot), f"calc|share|kosis|101/DT_1K41003|T1|{short}|8업태",
                         "업태" if short not in ("무점포소매", "면세점") else ("온라인·결제" if short == "무점포소매" else "면세점"),
                         "%", "계산", ["diff12"], f"{short} 판매액 / 업태 8개 합 x 100")
    # 소비심리·물가·소매판매지수 (bok 표, 없으면 ECOS)
    for name, idx, recipe, unit, der, star, jp, ec in cfg.get("BOK_SPECS", BOK_SPECS):
        s, nm = raw.bok([idx])
        src = f"한국은행 ({T_BOK} '{nm}')"
        if s is None and raw.api_on("ecos"):
            s, lab = raw.ecos(*ec)
            src = f"ECOS {ec[0]}/{ec[1]} {lab}"
            raw.note("ecos", name, "ok" if s is not None else "fail", lab)
        if s is not None and len(s):
            if jp and jp in ref:
                choose(name, [{"label": src, "s": s}], jp, ref, choice)
            n += reg.add(name, s, recipe, "심리·물가", unit, src, der, idx, star, jp)
    return n


def build_goods(reg: SeriesRegistry, raw: Raw, cfg: dict, ref: Dict[str, pd.Series], choice: List[dict]) -> int:
    n = 0
    for name, c1, jp, grp in cfg.get("KOSIS_GOODS", KOSIS_GOODS):
        s, recipe, src = raw.kosis("101", "DT_1K41002", ["T1"], c1)
        if s is None:
            continue
        if jp in ref:
            choose(name, [{"label": src, "s": s}], jp, ref, choice)
        n += reg.add(name, s, recipe, f"상품군_{grp}", "백만원", src, DER_FLOW, f"통계청 상품군별 판매액 (경상) {c1[0]}", 0, jp)
    return n


def build_duty_free(reg: SeriesRegistry, raw: Raw, cfg: dict, ref: Dict[str, pd.Series], choice: List[dict]) -> int:
    """면세점: 협회 매출·객단가(수동), 알선수수료(수동), 중국인·전체 방한객(관광공사), 1인당 판매액."""
    n = 0
    m = raw.manual()
    for ser, name, unit, der, star, recipe, desc, jp in cfg.get("MANUAL_OTHER", MANUAL_OTHER):
        g = m[m["series"] == ser]
        if g.empty:
            continue
        s = pd.Series(g["value"].values, index=g["period_end"]).sort_index()
        s = s[~s.index.duplicated(keep="last")]
        n += reg.add(name, s, recipe, "면세점", unit, f"수동 입력 ({MANUAL_CSV})", der, desc, star, None)
    e = raw.tour("E")
    if len(e):
        e = e[e["excl"].fillna(0).astype(int) == 0]
        wide = e.pivot_table(index="period_end", columns="country", values="visitors", aggfunc="sum")
        if "중국" in wide:
            n += reg.add("중국인_입국자", wide["중국"], "tour|E|중국", "면세점", "명", "관광공사 방한외래객",
                         DER_FLOW + ["vs2019"], "국적: 중국", 1, None, derive_star=["3m_yoy"])
        n += reg.add("외래객_입국자_전체", wide.sum(axis=1, min_count=1), "tour|E|ALL", "면세점", "명", "관광공사 방한외래객",
                     DER_FLOW + ["vs2019"], "국적: ALL")
    dfs, tour = reg.get("면세점_거래액"), reg.get("외래객_입국자_전체")
    if dfs is not None and tour is not None:          # 화장품 엔진과 같은 키 (한 벌만 저장)
        per = (dfs * 1e6 / tour).replace([np.inf, -np.inf], np.nan).dropna()
        n += reg.add("외래객1인당_면세점판매액", per / 1e3, "calc|per|kosis|101/DT_1K41003|면세점|tour|E|ALL", "면세점",
                     "천원/명", "계산", ["yoy", "3m"], "면세점 판매액(내국인 포함) / 방한 외래객 수: 외국인객단가 대체")
    d = raw.tour("D")
    if len(d):
        d = d[d["excl"].fillna(0).astype(int) == 0]
        n += reg.add("국내_출국자수", d.groupby("period_end")["visitors"].sum(min_count=1), "tour|D|ALL", "면세점", "명",
                     "관광공사 국민해외관광객", DER_FLOW + ["vs2019"], "출국자 = 내국인 면세 수요 (항공·여행 업종과 같은 키)")
    return n


def build_motir(reg: SeriesRegistry, raw: Raw, cfg: dict, ref: Dict[str, pd.Series], choice: List[dict]) -> int:
    """산업통상부 매출 증감률 (수집기 + 수동 입력). 수동 입력 과거값 = 지표상회 원본이라 유사도 비교는 하지 않는다."""
    a = raw.motir()
    if a.empty:
        return 0
    n = 0
    for src_name, name, star, desc in MOTIR_SERIES:
        g = a[a["name"] == src_name]
        if g.empty:
            continue
        s = pd.Series(g["value"].values, index=g["period_end"]).sort_index()
        origin = ", ".join(f"{o} {gg['period_end'].min():%Y-%m}~{gg['period_end'].max():%Y-%m}" for o, gg in g.groupby("origin"))
        cat = "편의점" if "편의점" in name else ("온라인·결제" if "온라인" in name else "업태")
        n += reg.add(name, s, f"motir|{src_name}", cat, "%", f"산업통상부 주요 유통업체 매출동향 ({origin})",
                     ["3m"] if "증감률" in name else [], desc, star, None)
    # 편의점: 점포수 + 점포당 매출 = 매출 증감 (근사 확인용)
    return n


def build_online(reg: SeriesRegistry, raw: Raw, cfg: dict, ref: Dict[str, pd.Series], choice: List[dict]) -> int:
    n = 0
    for name, tbl, itms, c1, c2 in cfg.get("KOSIS_ONLINE", KOSIS_ONLINE):
        s, recipe, src = raw.kosis("101", tbl, itms, c1, c2)
        if s is not None:
            n += reg.add(name, s, recipe, "온라인·결제", "백만원", src, DER_FLOW, src)
    on, mob = reg.get("온라인쇼핑_거래액"), reg.get("모바일쇼핑_거래액")
    if on is not None and mob is not None:
        n += reg.add("모바일쇼핑_비중", _ratio(mob, on), "calc|share|kosis|DT_1KE10071|모바일|DT_1KE10041|합계", "온라인·결제",
                     "%", "계산", ["diff12"], "모바일 거래액 / 온라인쇼핑 거래액 x 100")
    cands = raw.ecos_card_candidates()
    if cands:
        k = choose("신용카드이용금액", cands, "신용카드이용금액", ref, choice)
        c = cands[k]
        n += reg.add("신용카드이용금액", c["s"], c["recipe"], "온라인·결제", c["unit"] or "-", c["label"], DER_FLOW,
                     c["label"], 0, "신용카드이용금액")
    return n


def build_price(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    try:
        import FinanceDataReader as fdr
    except ImportError:
        raw.note("price", "-", "skip", "FinanceDataReader 미설치 (pip install finance-datareader)")
        return 0
    n = 0
    for name, sym, grp in cfg.get("PRICE_SPECS", PRICE_SPECS):
        try:
            px = fdr.DataReader(sym, raw.start_fetch + "-01")
            s = px["Close"].astype(float)
            s = s.groupby(s.index.map(_month_end)).last()
            k = reg.add(name, s, f"fdr|{sym}", "주가", "USD" if sym.isalpha() else "원", f"FDR {sym}", ["yoy"],
                        f"월말 종가 ({grp})")
            n += k
            raw.note("price", name, "ok" if k else "empty", sym)
        except Exception as ex:
            raw.note("price", name, "fail", f"{sym} {type(ex).__name__}: {ex}")
    return n


# =============================================================================
# 5. 실행 / 저장
# =============================================================================
COLLECTORS = ["store", "goods", "duty_free", "convenience", "online", "price"]
SRC_ALIASES = {"store": ("kosis", "bok", "ecos"), "goods": ("kosis",), "duty_free": ("tour", "manual"),
               "convenience": ("motir", "manual"), "online": ("kosis", "ecos")}


def build_retail_indicators(cfg: dict, engine=None, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """cfg: START, END, ENABLE{store,goods,duty_free,convenience,online,price}, API_FILL{kosis,tour,ecos,motir},
    WRITE_RAW_BACK, DRY_RUN, 키, MANUAL_CSV, REF_CSV, CACHE_DIR, MOTIR_PAGES, *_SPECS"""
    engine = engine or get_engine(cfg.get("DB_URL"))
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    detail: List[dict] = []
    raw = Raw(engine, cfg, detail)
    ref = load_ref(cfg.get("REF_CSV"))
    rp = find_ref(cfg.get("REF_CSV"))
    raw.note("ref", REF_CSV, "ok" if ref else "empty", str(rp) if rp else "파일 없음 -> 유사도 비교 생략")
    choice: List[dict] = []
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    runs = {"store": lambda: build_store(reg, raw, cfg, ref, choice),
            "goods": lambda: build_goods(reg, raw, cfg, ref, choice),
            "duty_free": lambda: build_duty_free(reg, raw, cfg, ref, choice),
            "convenience": lambda: build_motir(reg, raw, cfg, ref, choice),
            "online": lambda: build_online(reg, raw, cfg, ref, choice),
            "price": lambda: build_price(reg, raw, cfg)}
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
            k = runs[src]()
            fails = [d for d in detail[n0:] if d["status"] == "fail"]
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
    """실행 전 점검 (DB 는 읽기만)."""
    raw = Raw(engine, cfg, [])
    out = []

    def rec(src, check, status, detail=""):
        out.append({"source": src, "check": check, "status": status, "detail": str(detail)[:300]})

    try:
        if raw.has(T_KOSIS_I):
            d = raw.q(f"""SELECT tbl_id, COUNT(*) n FROM {T_KOSIS_I}
                          WHERE tbl_id IN ('DT_1K41003','DT_1K41002','DT_1KE10041','DT_1KE10071') GROUP BY tbl_id""")
            have = dict(zip(d["tbl_id"], d["n"]))
            for t, lab in [("DT_1K41003", "업태별 판매액"), ("DT_1K41002", "상품군별 판매액"),
                           ("DT_1KE10041", "온라인쇼핑"), ("DT_1KE10071", "모바일쇼핑")]:
                rec("kosis", f"{t} {lab}", "OK" if t in have else ("WARN" if cfg.get("KOSIS_KEY") else "FAIL"),
                    f"시리즈 {have[t]}개" if t in have else "DB 에 없음 -> KOSIS API 직접 (KOSIS_API 등록표에 추가 권장)")
        else:
            rec("kosis", T_KOSIS_I, "WARN" if cfg.get("KOSIS_KEY") else "FAIL", "표 없음")
        if raw.has(T_BOK):
            for name, idx, *_ in BOK_SPECS:
                d = raw.q(f"SELECT MAX(Date) b FROM {T_BOK} WHERE Index_Name = :n", n=idx)
                ok = d["b"].iloc[0] is not None
                rec("bok", idx, "OK" if ok else ("WARN" if cfg.get("ECOS_KEY") else "FAIL"),
                    f"~{d['b'].iloc[0]}" if ok else "bok 표에 없음 -> ECOS API 직접")
        if raw.has(T_TOUR):
            d = raw.q(f"SELECT direction, MIN(period_end) a, MAX(period_end) b FROM {T_TOUR} GROUP BY direction")
            have = dict(zip(d["direction"], zip(d["a"], d["b"])))
            for k_, lab in (("E", "방한객(E, 중국 포함)"), ("D", "출국자(D)")):
                rec("tour", lab, "OK" if k_ in have else ("WARN" if cfg.get("TOUR_KEY") else "FAIL"),
                    f"{have[k_][0]} ~ {have[k_][1]}" if k_ in have else "DB 에 없음 -> 관광공사 API 로 받아 원 표에 추가")
        if raw.has(T_MOTIR):
            d = raw.q(f"SELECT MAX(period_end) b, COUNT(*) n FROM {T_MOTIR}")
            rec("motir", T_MOTIR, "OK", f"{int(d['n'][0])}행 ~{d['b'][0]}")
        else:
            rec("motir", T_MOTIR, "WARN", "표 없음 -> 엔진이 motir_retail_sales_v1 로 최근 보도자료를 읽음 (실패하면 수동 입력만)")
        rec("motir", "수집기", "OK" if find_module("motir_retail_sales_v", _sibling_dirs()) else "WARN",
            "motir_retail_sales_v1.py" + (" 있음" if find_module("motir_retail_sales_v", _sibling_dirs()) else " 없음"))
        p = Path(cfg.get("MANUAL_CSV") or HERE / MANUAL_CSV)
        rec("manual", MANUAL_CSV, "OK" if p.exists() else "WARN", str(p) if p.exists() else "파일 없음 (면세점협회·알선수수료 비게 됨)")
    except Exception as ex:
        rec("db", "조회", "FAIL", f"{type(ex).__name__}: {ex}")
    for k, nm in [("TOUR_KEY", "관광공사"), ("ECOS_KEY", "ECOS"), ("KOSIS_KEY", "KOSIS")]:
        rec("keys", nm, "OK" if cfg.get(k) else "WARN", "있음" if cfg.get(k) else "없음 (DB 에 없는 부분만 영향)")
    return pd.DataFrame(out)


OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Retail_Industry"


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
    ap = argparse.ArgumentParser(description="유통 업종 지표 생성 (DB 우선, API 보충, 공용 저장소 저장)")
    ap.add_argument("--start", default="2010-01")
    ap.add_argument("--out", default=None)
    ap.add_argument("--db-url", default=None, help="다른 DB (테스트: sqlite:///test.db)")
    ap.add_argument("--dry-run", action="store_true", help="DB 에 아무것도 쓰지 않음 (CSV 만)")
    ap.add_argument("--no-api", action="store_true", help="API 보충 끄기 (DB 에 있는 것만)")
    a = ap.parse_args()
    cfg = {"START": a.start, "DB_URL": a.db_url, "DRY_RUN": a.dry_run}
    if a.no_api:
        cfg["API_FILL"] = {"kosis": False, "tour": False, "ecos": False, "motir": False}
        cfg["ENABLE"] = {k: True for k in COLLECTORS if k != "price"}
    load_keys(cfg)
    eng = get_engine(a.db_url)
    res = build_retail_indicators(cfg, eng)
    ps = save_outputs(res, a.out, engine=eng, save_db=not a.dry_run)
    for k, p in ps.items():
        print(f"{k:<10} {p}")
