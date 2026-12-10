# -*- coding: utf-8 -*-
"""
cosmetics_indicator_builder_v2.py -- 화장품(+백화점·면세점·방한 관광객) 업종 지표 생성기 (v2, 2026-12-11)

v2: 지표상회 원본 CSV(jipyo_cosmetics_ref_v1.csv)를 못 찾으면 choice 표에 grade/corr/mape 열이 없어
    노트북 PART 3-1 에서 KeyError 가 나던 문제 수정
    - 원본 CSV 는 지정 경로 -> 이 파일과 같은 폴더 -> 현재 폴더 순서로 찾고, 못 찾으면 경고 출력 + 로그에 기록
    - choice 표는 원본이 없어도 항상 같은 열(name, candidate, picked, n, corr, mape, scale, grade)을 가짐

기준: 지표상회 업종지표 '22년 5월호 '1.화장품지표' 시트 (+ '4.유통지표' 의 백화점·면세점·화장품 판매)
형식: 반도체 엔진(semiconductor_indicator_builder_v4)과 같은 long format (name, period_end, value) + meta
      반환 dict: long, meta, log, log_detail, choice (후보 중 지표상회 원본과 가장 맞는 것을 고른 기록)

원칙: 'DB 먼저, 없을 때만 API'
  1) investar 에 이미 쌓인 원자료를 읽는다 (다른 수집기가 만든 표를 그대로 사용)
       관광공사 방한객      kr_tourism_visitors_monthly + kr_tourism_country_info   (korea_tourism_collect_v2)
       관세청 품목별        korea_monthly_trade_data (date, root_hs_code, indicator, value) (한국_수출입_V7)
       관세청 국가별        kr_customs_trade_country_monthly / _info                  (kcs_country_trade_v1)
       통계청 소매판매      kr_kosis_series_info + kr_kosis_data                       (KOSIS_API_v8~v11)
       한국은행 거시        bok_economic_indicators (Index_Name, Date, Value)          (bok_econ_downloader)
  2) DB 에 없는 시리즈·월만 API 로 받는다.
       관광·관세청 품목별·관세청 국가별은 받은 원자료를 그 수집기의 표에 '없는 행만' 추가한다 (WRITE_RAW_BACK).
       이미 있는 행은 절대 덮어쓰지 않으므로 원래 수집기와 충돌하지 않고, 같은 값이 두 번 쌓이지도 않는다.
       KOSIS·ECOS·주가는 원자료 표 규격(해시 series_id 등)이 달라 원자료 표에는 쓰지 않고 지표 저장소에만 둔다.
  3) 계산한 지표는 공용 저장소(industry_indicator_store_v1, kr_industry_indicator_*)에 레시피 키로 저장한다.
       레시피가 같으면 반도체·건설과 같은 키 -> 업종이 달라도 값은 한 벌만 저장 (중복 적재 없음)

지표 (★ = 가이드 본문이 '핵심'으로 꼽은 것: 중국인 방문자, 중국향 수출, 화장품·기초화장품 수출)
  입국자     ★중국인, 일본인 (+독자: 대만·미국·홍콩·동남아6국·전체, 중국인 비중, 2019년 같은 달 대비 회복률)
  화장품수출 ★화장품(HS 3304), ★기초, 색조, 마스크팩 (+독자: 향수 3303, 두발 3305, kg당 단가, 수입)
  국가별     ★중국, 미국, 일본, 홍콩 (+독자: 베트남, 대만, 중국향 비중)
  유통       소비자심리지수, 백화점·면세점 판매액, 화장품 소매판매액 (+독자: 외래객 1인당 면세점 판매액)
  환율       원/위안, 원/엔(100엔), 원/달러
  주가       아모레퍼시픽, LG생활건강, 코스맥스, 한국콜마, 에이피알, 호텔신라, 신세계, 현대백화점 (월말 종가)
  HS 코드가 확실하지 않은 지표(기초·색조·마스크팩)는 후보를 여러 개 넣고, 지표상회 원본(jipyo_cosmetics_ref_v1.csv)과
  겹치는 기간에 가장 비슷한 후보를 자동으로 고른다. 고른 결과는 choice 표와 meta.description 에 남는다.

Python 3.9. 코드에 이모지 없음. API 키는 DATA/KEYS.py 의 KEYS (TOUR/ODPD, CUSTOMS/ODPD, ECOS_API_KEY/BOK, KOSIS).
"""
from __future__ import annotations

import datetime as _dt
import io
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import unquote

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
INDUSTRY = "화장품"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "series_key", "category", "unit", "source", "freq", "description", "star", "grp",
             "jipyo_name", "sort_order"]
REF_CSV = "jipyo_cosmetics_ref_v1.csv"

# 원자료 표 이름 (다른 수집기와 같은 이름)
T_TOUR, T_TOUR_C, T_TOUR_V = "kr_tourism_visitors_monthly", "kr_tourism_country_info", "kr_tourism_visitors_monthly_vintage"
T_TRADE = "korea_monthly_trade_data"
T_KCS, T_KCS_I, T_KCS_V = "kr_customs_trade_country_monthly", "kr_customs_trade_country_info", "kr_customs_trade_country_vintage"
T_KOSIS_I, T_KOSIS_D = "kr_kosis_series_info", "kr_kosis_data"
T_BOK = "bok_economic_indicators"

TOUR_URL = "http://openapi.tour.go.kr/openapi/service/EdrcntTourismStatsService/getEdrcntTourismStatsList"
TRADE_URL = "https://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"
KCS_URL = "https://apis.data.go.kr/1220000/nitemtrade/getNitemtradeList"
KOSIS_URL = "https://kosis.kr/openapi/Param/statisticsParameterData.do"
ECOS_BASE = "https://ecos.bok.or.kr/api"

# =============================================================================
# 0. 지표 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
DER_FLOW = ["yoy", "3m", "3m_yoy"]          # 금액·인원 기본 파생
TOUR_SPECS = [  # name, 국적명 목록('ALL' = 전체), star, 지표상회 이름
    ("중국인_입국자", ["중국"], 1, "중국인_입국자"),
    ("일본인_입국자", ["일본"], 0, "일본인_입국자"),
    ("대만인_입국자", ["대만"], 0, None),
    ("미국인_입국자", ["미국"], 0, None),
    ("홍콩인_입국자", ["홍콩"], 0, None),
    ("동남아6국_입국자", ["베트남", "태국", "필리핀", "인도네시아", "말레이시아", "싱가포르"], 0, None),
    ("외래객_입국자_전체", ["ALL"], 0, None),
]
TRADE_SPECS = [  # name, HS 후보 목록(앞이 기본), flow, metric(usd|kg|price), star, 지표상회 이름
    ("화장품_수출금액", [["3304"], ["330410", "330420", "330430", "330491", "330499"]], "exp", "usd", 1, "화장품_수출금액"),
    ("기초화장품_수출금액", [["3304991000"], ["330499"]], "exp", "usd", 1, "기초화장품_수출금액"),
    ("색조화장품_수출금액", [["330410", "330420", "330430", "330491"], ["330410", "330420", "330491"],
                          ["330410", "330420"]], "exp", "usd", 0, "색조화장품_수출금액"),
    ("마스크팩_수출금액", [["330790"], ["3307909000"], ["3304999000"]], "exp", "usd", 0, "마스크팩_수출금액"),
    ("향수_수출금액", [["3303"]], "exp", "usd", 0, None),
    ("두발용품_수출금액", [["3305"]], "exp", "usd", 0, None),
    ("화장품_수출_kg당단가", [["3304"], ["330410", "330420", "330430", "330491", "330499"]], "exp", "price", 0, None),
    ("화장품_수입금액", [["3304"], ["330410", "330420", "330430", "330491", "330499"]], "imp", "usd", 0, None),
]
KCS_SPECS = [  # name, HS, 국가코드, star, 지표상회 이름
    ("중국_화장품수출금액", "3304", "CN", 1, "중국_화장품수출금액"),
    ("미국_화장품수출금액", "3304", "US", 0, "미국_화장품수출금액"),
    ("일본_화장품수출금액", "3304", "JP", 0, "일본_화장품수출금액"),
    ("홍콩_화장품수출금액", "3304", "HK", 0, "홍콩_화장품수출금액"),
    ("베트남_화장품수출금액", "3304", "VN", 0, None),
    ("대만_화장품수출금액", "3304", "TW", 0, None),
]
KOSIS_SPECS = [  # name, org, tbl, itm, 분류1 이름 후보, star, 지표상회 이름
    ("백화점_판매액", "101", "DT_1K41003", "T1", ["백화점"], 0, "백화점_거래액"),
    ("면세점_판매액", "101", "DT_1K41003", "T1", ["면세점"], 0, "면세점_거래액"),
    ("소매판매액_전체", "101", "DT_1K41002", "T1", ["계", "총지수", "합계", "전체", "총액"], 0, "유통업_전체거래액"),
    ("화장품_소매판매액", "101", "DT_1K41002", "T1", ["화장품"], 0, "화장품_소매판매액"),
]
BOK_SPECS = [  # name, bok Index_Name, 레시피, unit, star, 지표상회 이름
    ("소비자심리지수", "소비자심리지수", "ecos|511Y002|FME", "2003~2021=100", 0, "소비자심리지수"),
]
ECOS_SPECS = [  # 한국은행 API 직접 (bok 표에 없는 것). 반도체 엔진과 같은 자동탐색 방식
    {"name": "원위안환율", "table_kw": "주요국통화의대원화환율", "item_kw": "원/위안", "item2_kw": "평균",
     "cycle": "M", "unit": "원", "derive": ["yoy"]},
    {"name": "원엔환율_100엔", "table_kw": "주요국통화의대원화환율", "item_kw": "원/일본엔(100엔)", "item2_kw": "평균",
     "cycle": "M", "unit": "원", "derive": ["yoy"]},
    {"name": "원달러환율", "table_kw": "주요국통화의대원화환율", "item_kw": "원/미국달러", "item2_kw": "평균",
     "cycle": "M", "unit": "원", "derive": ["yoy"]},
]
PRICE_SPECS = [  # name, 종목코드
    ("아모레퍼시픽_주가", "090430"), ("LG생활건강_주가", "051900"), ("코스맥스_주가", "192820"),
    ("한국콜마_주가", "161890"), ("에이피알_주가", "278470"), ("호텔신라_주가", "008770"),
    ("신세계_주가", "004170"), ("현대백화점_주가", "069960"),
]
GROUP_OF = {"tour": "입국자", "trade": "화장품수출", "kcs": "국가별수출", "kosis": "유통", "bok": "유통",
            "ecos": "환율", "price": "주가", "calc": "파생비율"}

# =============================================================================
# 1. 공통 유틸
# =============================================================================
def _norm(s: Any) -> str:
    return re.sub(r"[\s·ㆍ()\[\]]", "", str(s or "")).lower()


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
    if how == "3m":
        return f"{name}(3M평균)", s.rolling(3).mean(), ""
    if how == "3m_yoy":
        return f"{name}(3M)YoY", _yoy(s.rolling(3).sum()), "%"
    if how == "12m":
        return f"{name}(12M합)", s.rolling(12).sum(), ""
    if how == "diff1":
        return f"{name}_전기차", s.diff(), "차이"
    if how == "vs2019":   # 2019년 같은 달 = 100 (코로나 이전 회복률)
        b = s[s.index.year == 2019]
        base = pd.Series(s.index.month, index=s.index).map(dict(zip(b.index.month, b.values)))
        return f"{name}_2019대비", (s / base * 100.0).where(base > 0), "2019동월=100"
    raise ValueError(f"알 수 없는 파생 방식: {how}")


JIPYO_SPECIAL = {("백화점_거래액", "yoy"): "백화점_성장율(YoY)",   # 원본은 산업부 기준이라 근사
                 ("면세점_거래액", "3m_yoy"): "면세점_거래액성장율",
                 ("면세점_거래액", "3m"): "면세점_거래액3M"}


def jipyo_derived(j: str, how: Optional[str]) -> Optional[str]:
    """지표상회 원본의 파생 열 이름 (없으면 None). 원본 YoY 는 월별 전년비."""
    if how is None:
        return j
    if (j, how) in JIPYO_SPECIAL:
        return JIPYO_SPECIAL[(j, how)]
    if how == "yoy":
        return j[:-2] + "YoY" if j.endswith("수출금액") else j + "YoY"
    return None


class SeriesRegistry:
    """수집된 시계열과 메타(레시피 키 포함)를 모으고 파생지표를 붙인다."""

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
    """공공데이터포털 키: 인코딩된 키(%포함)가 와도 requests 가 다시 인코딩하도록 디코딩해 둔다."""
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


# =============================================================================
# 2. 원자료 접근 (DB 먼저, API 보충, 원 표에는 없는 행만 추가)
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

    # ---------------------------------------------------------------- 관광 (방한 외래객)
    def tour(self) -> pd.DataFrame:
        """반환: period_end, nat_code, country, visitors, excl. DB 에 없는 달은 API 로 받아 원 표에 추가."""
        db = pd.DataFrame(columns=["period_end", "nat_code", "country", "visitors", "excl"])
        if self.has(T_TOUR) and self.has(T_TOUR_C):
            db = self.q(f"""SELECT d.period_end, d.nat_code, c.country_name AS country, d.visitors,
                                   c.exclude_from_total AS excl
                            FROM {T_TOUR} d JOIN {T_TOUR_C} c ON c.nat_code = d.nat_code
                            WHERE d.direction = 'E'""")
            db["period_end"] = pd.to_datetime(db["period_end"]).map(_month_end)
            db["country"] = db["country"].astype(str).str.replace(r"\s+", "", regex=True)
        have = set(db["period_end"].dt.strftime("%Y%m")) if len(db) else set()
        want = [m for m in _months(self.start_fetch, self.end_fetch) if m not in have]
        # DB 첫 달 이전의 빈칸은 원 수집기 범위 밖일 수 있어 START 이후만, 최근 빈칸은 항상 채운다
        if want and self.cfg.get("API_FILL", {}).get("tour", True):
            key = _key(self.cfg.get("TOUR_KEY"))
            if not key:
                self.note("tour", "API 보충", "skip", f"빈 달 {len(want)}개, TOUR 키 없음")
            else:
                api = self._tour_api(key, want)
                if len(api):
                    self._tour_write(api)
                    db = pd.concat([db, api], ignore_index=True)
        fill = self.cfg.get("API_FILL", {}).get("tour", True)
        self.note("tour", "방한 외래객", "ok" if len(db) else "empty",
                  f"DB {len(have)}개월" + (f", DB 에 없는 달 {len(want)}개 " + ("API 로 요청" if fill else "(API 보충 꺼짐)")
                                          if want else ""))
        return db

    def _tour_api(self, key: str, months: List[str]) -> pd.DataFrame:
        recs, errs = [], []
        for ym in months:
            try:
                r = _http_get(TOUR_URL, {"serviceKey": key, "YM": ym, "ED_CD": "E", "numOfRows": 1000, "pageNo": 1},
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
                                     "visitors": float(d["num"]), "excl": 0})
            except Exception as e:
                errs.append(f"{ym}:{type(e).__name__}")
            time.sleep(0.15)
        if errs:
            self.note("tour", "API 보충", "partial", f"실패 {len(errs)}개월 예: {errs[:3]}")
        return pd.DataFrame(recs)

    def _tour_write(self, api: pd.DataFrame) -> None:
        if not (self.can_write() and self.has(T_TOUR) and self.has(T_TOUR_C)):
            return
        from sqlalchemy import text
        ts = now_kst()
        have_c = set(self.q(f"SELECT nat_code FROM {T_TOUR_C}")["nat_code"].astype(str))
        have_d = self.q(f"SELECT nat_code, period_end FROM {T_TOUR} WHERE direction='E' AND period_end >= :a",
                        a=api["period_end"].min().date())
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
                p = [{"n": r.nat_code, "p": r.period_end.date(), "v": int(r.visitors), "t": ts}
                     for r in rows.itertuples(index=False)]
                cx.execute(text(f"""INSERT INTO {T_TOUR} (direction, nat_code, period_end, freq, visitors,
                                    first_collected_at, last_collected_at) VALUES ('E', :n, :p, 'M', :v, :t, :t)"""), p)
                if self.has(T_TOUR_V):
                    cx.execute(text(f"""INSERT INTO {T_TOUR_V} (direction, nat_code, period_end, visitors, change_type,
                                        collected_at) VALUES ('E', :n, :p, :v, 'new', :t)"""), p)
        self.note("tour", "원 표에 추가", "ok", f"{T_TOUR} 새 행 {len(rows)}, 국적 {len(new_c)} (기존 행은 건드리지 않음)")

    # ---------------------------------------------------------------- 관세청 품목별 (V7 표)
    def trade(self, hs_codes: Sequence[str]) -> pd.DataFrame:
        """반환: index=월말, columns=(hs, field) field in exp_usd, exp_kg, imp_usd, imp_kg. HS 별로 따로."""
        codes = sorted(set(hs_codes))
        db = pd.DataFrame(columns=["period_end", "hs", "field", "value"])
        fmap = {"expdlr": "exp_usd", "expwgt": "exp_kg", "impdlr": "imp_usd", "impwgt": "imp_kg"}
        if self.has(T_TRADE):
            ph = ", ".join(f":h{i}" for i in range(len(codes)))
            raw = self.q(f"""SELECT date, root_hs_code, indicator, value FROM {T_TRADE}
                             WHERE CAST(root_hs_code AS CHAR) IN ({ph})""" if self.e.dialect.name != "sqlite" else
                         f"""SELECT date, root_hs_code, indicator, value FROM {T_TRADE}
                             WHERE CAST(root_hs_code AS TEXT) IN ({ph})""", **{f"h{i}": c for i, c in enumerate(codes)})
            if len(raw):
                raw["field"] = raw["indicator"].astype(str).str.lower().map(fmap)
                raw = raw.dropna(subset=["field"])
                raw["period_end"] = parse_period(raw["date"])
                raw["hs"] = raw["root_hs_code"].astype(str).str.replace(r"\D", "", regex=True)
                raw["value"] = pd.to_numeric(raw["value"], errors="coerce")
                db = raw[["period_end", "hs", "field", "value"]].dropna(subset=["period_end"])
        # HS 별 최신월이 늦거나 아예 없으면 API 로 그 HS 만 보충
        end = pd.Period(self.end_fetch, "M")
        need = {}
        for c in codes:
            g = db[db["hs"] == c]
            if g.empty:
                need[c] = self.start_fetch
            else:
                lastp = g["period_end"].max().to_period("M")
                if lastp < end - 1:   # 관세청 확정치는 다음 달 15일경 -> 지난달은 아직 없을 수 있음
                    need[c] = (lastp + 1).strftime("%Y-%m")
        if need and self.cfg.get("API_FILL", {}).get("trade", True):
            key = _key(self.cfg.get("CUSTOMS_KEY"))
            if not key:
                self.note("trade", "API 보충", "skip", f"HS {list(need)} 보충 필요, CUSTOMS 키 없음")
            else:
                for c, st in need.items():
                    api = self._trade_api(key, c, st, self.end_fetch)
                    if len(api):
                        self._trade_write(c, api)
                        db = pd.concat([db, api], ignore_index=True)
        db = db.drop_duplicates(subset=["period_end", "hs", "field"], keep="first")
        miss = [c for c in codes if c not in set(db["hs"])]
        self.note("trade", "+".join(codes), "ok" if not miss else ("partial" if len(miss) < len(codes) else "empty"),
                  f"없는 HS: {miss}" if miss else f"{db['period_end'].min():%Y-%m}~{db['period_end'].max():%Y-%m}"
                  if len(db) else "")
        if db.empty:
            return pd.DataFrame()
        return db.pivot_table(index="period_end", columns=["hs", "field"], values="value", aggfunc="sum")

    def _trade_api(self, key: str, hs: str, start: str, end: str) -> pd.DataFrame:
        recs = []
        p, e = pd.Period(start, "M"), pd.Period(end, "M")
        while p <= e:
            q = min(p + 11, e)
            try:
                r = _http_get(TRADE_URL, {"serviceKey": key, "strtYymm": p.strftime("%Y%m"), "endYymm": q.strftime("%Y%m"),
                                          "hsSgn": hs})
                root = ET.fromstring(r.content)
                code = root.findtext(".//resultCode")
                if code not in (None, "00"):
                    raise RuntimeError(f"{code} {root.findtext('.//resultMsg')}")
                for it in root.iter("item"):
                    recs.append({k: it.findtext(k) for k in ["year", "hsCd", "expDlr", "expWgt", "impDlr", "impWgt"]})
            except Exception as ex:
                self.note("trade", f"API {hs} {p}", "fail", f"{type(ex).__name__}: {ex}")
                break
            p = q + 1
            time.sleep(0.3)
        if not recs:
            return pd.DataFrame()
        df = pd.DataFrame(recs)
        df["period_end"] = parse_period(df["year"])
        df = df.dropna(subset=["period_end"])
        df = df[df["hsCd"].astype(str).str.match(r"^\d+$")]
        codes = df["hsCd"].astype(str)
        df = df[codes == hs] if (codes == hs).any() else df[codes.str.len() == codes.str.len().max()]
        out = []
        for src, fld in [("expDlr", "exp_usd"), ("expWgt", "exp_kg"), ("impDlr", "imp_usd"), ("impWgt", "imp_kg")]:
            v = pd.to_numeric(df[src], errors="coerce").groupby(df["period_end"]).sum(min_count=1)
            out.append(pd.DataFrame({"period_end": v.index, "hs": hs, "field": fld, "value": v.values}))
        return pd.concat(out, ignore_index=True).dropna(subset=["value"])

    def _trade_write(self, hs: str, api: pd.DataFrame) -> None:
        """V7 표 형식 (date, root_hs_code, indicator, value) 그대로, 없는 행만 추가. date 형식은 기존 행을 흉내낸다."""
        if not (self.can_write() and self.has(T_TRADE)):
            return
        from sqlalchemy import text
        sample = self.q(f"SELECT date FROM {T_TRADE} LIMIT 1")
        fmt = date_writer(sample["date"].iloc[0] if len(sample) else None)
        inv = {"exp_usd": "expDlr", "exp_kg": "expWgt", "imp_usd": "impDlr", "imp_kg": "impWgt"}
        have = self.q(f"SELECT date, indicator FROM {T_TRADE} WHERE CAST(root_hs_code AS CHAR) = :h"
                      if self.e.dialect.name != "sqlite" else
                      f"SELECT date, indicator FROM {T_TRADE} WHERE CAST(root_hs_code AS TEXT) = :h", h=hs)
        have = set(zip(parse_period(have["date"]), have["indicator"].astype(str))) if len(have) else set()
        rows = [{"d": fmt(r.period_end), "h": hs, "i": inv[r.field], "v": float(r.value)}
                for r in api.itertuples(index=False) if (r.period_end, inv[r.field]) not in have]
        if rows:
            with self.e.begin() as cx:
                cx.execute(text(f"INSERT INTO {T_TRADE} (date, root_hs_code, indicator, value) VALUES (:d, :h, :i, :v)"),
                           rows)
        self.note("trade", f"원 표에 추가 {hs}", "ok", f"{T_TRADE} 새 행 {len(rows)} (기존 행은 건드리지 않음)")

    # ---------------------------------------------------------------- 관세청 국가별 (kcs 표)
    def kcs(self, series: Sequence[Tuple[str, str]]) -> pd.DataFrame:
        """series: [(hs, cnty)]. 반환: index=월말, columns=series_id (exp_dlr, USD)."""
        sids = [f"{h}_{c}" for h, c in series]
        db = pd.DataFrame(columns=["series_id", "period_end", "exp_dlr"])
        if self.has(T_KCS):
            ph = ", ".join(f":s{i}" for i in range(len(sids)))
            db = self.q(f"SELECT series_id, period_end, exp_dlr FROM {T_KCS} WHERE series_id IN ({ph})",
                        **{f"s{i}": s for i, s in enumerate(sids)})
            db["period_end"] = pd.to_datetime(db["period_end"]).map(_month_end)
        end = pd.Period(self.end_fetch, "M")
        start_k = max(pd.Period(self.start_fetch, "M"), pd.Period("2014-01", "M"))
        if self.cfg.get("API_FILL", {}).get("kcs", True):
            key = _key(self.cfg.get("CUSTOMS_KEY"))
            for h, c in series:
                sid = f"{h}_{c}"
                g = db[db["series_id"] == sid]
                st = start_k if g.empty else g["period_end"].max().to_period("M") + 1
                if st > end - 1:
                    continue
                if not key:
                    self.note("kcs", sid, "skip", "보충 필요, CUSTOMS 키 없음")
                    continue
                api = self._kcs_api(key, h, c, st.strftime("%Y-%m"), self.end_fetch)
                if len(api):
                    self._kcs_write(h, c, api)
                    db = pd.concat([db, api[["series_id", "period_end", "exp_dlr"]]], ignore_index=True)
        db = db.drop_duplicates(subset=["series_id", "period_end"], keep="first")
        for s in sids:
            n = int((db["series_id"] == s).sum())
            self.note("kcs", s, "ok" if n else "empty", f"{n}개월")
        if db.empty:
            return pd.DataFrame()
        return db.pivot_table(index="period_end", columns="series_id", values="exp_dlr", aggfunc="last")

    def _kcs_api(self, key: str, hs: str, cnty: str, start: str, end: str) -> pd.DataFrame:
        recs = []
        p, e = pd.Period(start, "M"), pd.Period(end, "M")
        while p <= e:
            q = min(p + 11, e)
            try:
                r = _http_get(KCS_URL, {"serviceKey": key, "strtYymm": p.strftime("%Y%m"), "endYymm": q.strftime("%Y%m"),
                                        "cntyCd": cnty, "hsSgn": hs})
                root = ET.fromstring(r.content)
                code = root.findtext(".//resultCode")
                if code not in (None, "00"):
                    raise RuntimeError(f"{code} {root.findtext('.//resultMsg')}")
                for it in root.iter("item"):
                    d = {ch.tag: (ch.text or "").strip() for ch in it}
                    ym = re.sub(r"\D", "", d.get("year", ""))[:6]
                    if len(ym) != 6:
                        continue
                    recs.append({"period_end": _month_end(pd.Timestamp(f"{ym[:4]}-{ym[4:]}-01")),
                                 "exp_dlr": pd.to_numeric(d.get("expDlr"), errors="coerce"),
                                 "exp_wgt": pd.to_numeric(d.get("expWgt"), errors="coerce"),
                                 "imp_dlr": pd.to_numeric(d.get("impDlr"), errors="coerce"),
                                 "imp_wgt": pd.to_numeric(d.get("impWgt"), errors="coerce"),
                                 "bal_payments": pd.to_numeric(d.get("balPayments"), errors="coerce"),
                                 "cnty_name": d.get("statCdCntnKor1")})
            except Exception as ex:
                self.note("kcs", f"API {hs}_{cnty} {p}", "fail", f"{type(ex).__name__}: {ex}")
                break
            p = q + 1
            time.sleep(0.2)
        if not recs:
            return pd.DataFrame()
        df = pd.DataFrame(recs)
        agg = df.groupby("period_end", as_index=False)[["exp_dlr", "exp_wgt", "imp_dlr", "imp_wgt", "bal_payments"]] \
            .sum(min_count=1)
        agg["series_id"] = f"{hs}_{cnty}"
        agg["cnty_name"] = df["cnty_name"].dropna().iloc[0] if df["cnty_name"].notna().any() else None
        return agg

    def _kcs_write(self, hs: str, cnty: str, api: pd.DataFrame) -> None:
        if not (self.can_write() and self.has(T_KCS) and self.has(T_KCS_I)):
            return
        from sqlalchemy import text
        sid, ts = f"{hs}_{cnty}", now_kst()
        have = self.q(f"SELECT period_end FROM {T_KCS} WHERE series_id = :s", s=sid)
        have = set(pd.to_datetime(have["period_end"]).map(_month_end))
        rows = api[~api["period_end"].isin(have)]
        with self.e.begin() as cx:
            if not len(self.q(f"SELECT series_id FROM {T_KCS_I} WHERE series_id = :s", s=sid)):
                cx.execute(text(f"""INSERT INTO {T_KCS_I} (series_id, hs_code, cnty_cd, cnty_name, jipyo_names, star, freq,
                                    first_collected_at, last_collected_at) VALUES (:s, :h, :c, :n, :j, 0, 'M', :t, :t)"""),
                           {"s": sid, "h": hs, "c": cnty, "n": api["cnty_name"].iloc[0], "j": INDUSTRY, "t": ts})
            if len(rows):
                p = [{"s": sid, "p": r.period_end.date(), "ed": _f(r.exp_dlr), "ew": _f(r.exp_wgt), "id": _f(r.imp_dlr),
                      "iw": _f(r.imp_wgt), "b": _f(r.bal_payments), "t": ts} for r in rows.itertuples(index=False)]
                cx.execute(text(f"""INSERT INTO {T_KCS} (series_id, period_end, freq, exp_dlr, exp_wgt, imp_dlr, imp_wgt,
                                    bal_payments, first_collected_at, last_collected_at)
                                    VALUES (:s, :p, 'M', :ed, :ew, :id, :iw, :b, :t, :t)"""), p)
                if self.has(T_KCS_V):
                    cx.execute(text(f"""INSERT INTO {T_KCS_V} (series_id, period_end, exp_dlr, imp_dlr, change_type,
                                        collected_at) VALUES (:s, :p, :ed, :id, 'new', :t)"""), p)
        self.note("kcs", f"원 표에 추가 {sid}", "ok", f"{T_KCS} 새 행 {len(rows)} (기존 행은 건드리지 않음)")

    # ---------------------------------------------------------------- KOSIS
    def kosis(self, org: str, tbl: str, itm: str, c1_names: Sequence[str]) -> Tuple[Optional[pd.Series], str, str]:
        """반환: (시리즈, 레시피, 출처설명). DB(kr_kosis_*) -> 없으면 KOSIS API 직접 (원자료 표에는 쓰지 않음)."""
        want = [_norm(x) for x in c1_names]
        if self.has(T_KOSIS_I) and self.has(T_KOSIS_D):
            info = self.q(f"""SELECT series_id, itm_id, itm_name, c1_code, c1_name, c2_name, unit FROM {T_KOSIS_I}
                              WHERE org_id = :o AND tbl_id = :t""", o=org, t=tbl)
            if len(info):
                info = info[(info["itm_id"].astype(str) == itm) | (info["itm_name"].map(_norm) == _norm("경상금액"))]
                info = info[info["c2_name"].isna() | info["c2_name"].map(_norm).isin(["", "계", "합계", "전체"])]
                for w in want:
                    hit = info[info["c1_name"].map(_norm) == w]
                    if len(hit):
                        h = hit.iloc[0]
                        d = self.q(f"SELECT period_end, value FROM {T_KOSIS_D} WHERE series_id = :s", s=h["series_id"])
                        if len(d):
                            s = pd.Series(pd.to_numeric(d["value"], errors="coerce").values,
                                          index=pd.to_datetime(d["period_end"]).map(_month_end))
                            self.note("kosis", f"{tbl} {h['c1_name']}", "ok", f"DB {h['series_id']} {len(s)}개월")
                            return s, f"kosis|{org}/{tbl}|{itm}|{h['c1_code']}", f"KOSIS {org}/{tbl} {h['c1_name']} (DB)"
        key = self.cfg.get("KOSIS_KEY")
        if not key or not self.cfg.get("API_FILL", {}).get("kosis", True):
            self.note("kosis", f"{tbl} {c1_names[0]}", "empty",
                      "DB 에 없음 + KOSIS 키 없음 -> KOSIS_API 등록표에 통계표 추가 필요" if not key else "DB 에 없음")
            return None, "", ""
        try:
            n = (pd.Period(self.end_fetch, "M") - pd.Period(self.start_fetch, "M")).n + 1
            r = _http_get(KOSIS_URL, {"method": "getList", "apiKey": key, "itmId": itm, "objL1": "ALL", "objL2": "",
                                      "format": "json", "jsonVD": "Y", "prdSe": "M", "newEstPrdCnt": str(n),
                                      "orgId": org, "tblId": tbl}, timeout=60)
            js = r.json()
            if isinstance(js, dict):
                raise RuntimeError(js.get("errMsg") or js)
            df = pd.DataFrame(js)
            df["n1"] = df["C1_NM"].map(_norm)
            for w in want:
                g = df[df["n1"] == w]
                if len(g):
                    s = pd.Series(pd.to_numeric(g["DT"], errors="coerce").values,
                                  index=[_month_end(pd.Timestamp(f"{p[:4]}-{p[4:6]}-01")) for p in g["PRD_DE"].astype(str)])
                    self.note("kosis", f"{tbl} {g['C1_NM'].iloc[0]}", "ok", f"API 직접 {len(s)}개월 (원자료 표 미기록)")
                    return s, f"kosis|{org}/{tbl}|{itm}|{g['C1'].iloc[0]}", f"KOSIS {org}/{tbl} {g['C1_NM'].iloc[0]} (API)"
            raise LookupError(f"분류 {c1_names} 없음. 있는 분류 예: {df['C1_NM'].unique()[:12].tolist()}")
        except Exception as ex:
            self.note("kosis", f"{tbl} {c1_names[0]}", "fail", f"{type(ex).__name__}: {ex}")
            return None, "", ""

    # ---------------------------------------------------------------- 한국은행 (bok 표)
    def bok(self, index_name: str) -> Optional[pd.Series]:
        if not self.has(T_BOK):
            self.note("bok", index_name, "empty", f"{T_BOK} 표 없음")
            return None
        d = self.q(f"SELECT Date, Value FROM {T_BOK} WHERE Index_Name = :n", n=index_name)
        if d.empty:
            self.note("bok", index_name, "empty", "bok 표에 없음")
            return None
        s = pd.Series(pd.to_numeric(d["Value"], errors="coerce").values, index=pd.to_datetime(d["Date"]).map(_month_end))
        self.note("bok", index_name, "ok", f"DB {len(s)}개월")
        return s


def _f(v) -> Optional[float]:
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)


def parse_period(values: pd.Series) -> pd.Series:
    """'2024.01' / '202401' / 202401 / '2024-01' / date -> 월말. 그 밖은 NaT."""
    def one(v):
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
    return pd.Series([one(v) for v in values], index=values.index)


def date_writer(sample) -> Callable[[pd.Timestamp], Any]:
    """V7 표 date 컬럼의 기존 값 형식을 흉내내는 변환기 (DATE 월말/월초, 'YYYY-MM', 'YYYYMM', 'YYYY.MM')."""
    if sample is None:
        return lambda t: t.date()
    if isinstance(sample, (_dt.date, _dt.datetime, pd.Timestamp)):
        d = pd.Timestamp(sample)
        return (lambda t: t.date()) if d == _month_end(d) else (lambda t: t.replace(day=1).date())
    s = str(sample)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", s):
        d = pd.Timestamp(s[:10])
        return (lambda t: t.strftime("%Y-%m-%d")) if d == _month_end(d) else (lambda t: t.strftime("%Y-%m-01"))
    if re.fullmatch(r"\d{4}-\d{2}", s):
        return lambda t: t.strftime("%Y-%m")
    if re.fullmatch(r"\d{4}\.\d{2}", s):
        return lambda t: t.strftime("%Y.%m")
    if re.fullmatch(r"\d{6}", s):
        return (lambda t: int(t.strftime("%Y%m"))) if not isinstance(sample, str) else (lambda t: t.strftime("%Y%m"))
    return lambda t: t.date()


# =============================================================================
# 3. ECOS (반도체 엔진과 같은 자동탐색 -> 같은 통계표·항목이면 같은 레시피 키)
# =============================================================================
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


def ecos_resolve(api_key: str, spec: dict, cache_dir: Optional[Path] = None) -> dict:
    if spec.get("stat_code") and spec.get("item1"):
        return {"stat_code": spec["stat_code"], "item1": spec["item1"]}
    cache = Path(cache_dir) / "ecos_table_list.json" if cache_dir else None
    if cache and cache.exists() and (time.time() - cache.stat().st_mtime) < 30 * 86400:
        tl = pd.DataFrame(json.loads(cache.read_text(encoding="utf-8")))
    else:
        rows = ecos_call(api_key, "StatisticTableList")
        if cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        tl = pd.DataFrame(rows)
    cand = tl[tl["STAT_NAME"].map(_norm).str.contains(_norm(spec["table_kw"]), regex=False)]
    if "SRCH_YN" in cand:
        cand = cand[cand["SRCH_YN"] == "Y"]
    if "CYCLE" in cand:
        cand = cand[cand["CYCLE"].fillna("").str.contains(spec.get("cycle", "M"))]
    ikw = _norm(spec["item_kw"])
    for _, t in cand.head(15).iterrows():
        items = pd.DataFrame(ecos_call(api_key, "StatisticItemList", t["STAT_CODE"]))
        if items.empty:
            continue
        if "CYCLE" in items:
            items = items[items["CYCLE"] == spec.get("cycle", "M")]
        names = items["ITEM_NAME"].map(_norm)
        hit = items[names == ikw]
        hit = hit if len(hit) else items[names.str.contains(ikw, regex=False)]
        if len(hit):
            h = hit.assign(_l=hit["ITEM_NAME"].str.len()).sort_values("_l").iloc[0]
            return {"stat_code": t["STAT_CODE"], "item1": h["ITEM_CODE"], "stat_name": t["STAT_NAME"],
                    "item_name": h["ITEM_NAME"]}
    raise LookupError(f"ECOS 자동탐색 실패 ({spec['name']})")


def fetch_ecos(api_key: str, stat: str, item1: str, start: str, end: str, item2_kw: Optional[str]) -> pd.Series:
    rows = ecos_call(api_key, "StatisticSearch", stat, "M", pd.Timestamp(start).strftime("%Y%m"),
                     pd.Timestamp(end).strftime("%Y%m"), item1)
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.Series(dtype=float)
    if item2_kw and "ITEM_NAME2" in df and df["ITEM_NAME2"].notna().any():
        m = df["ITEM_NAME2"].map(_norm).str.contains(_norm(item2_kw), regex=False)
        if m.any():
            df = df[m]
    if "ITEM_CODE2" in df and df.groupby("TIME").size().max() > 1:
        df = df[df["ITEM_CODE2"] == df["ITEM_CODE2"].iloc[0]]
    idx = [_month_end(pd.Timestamp(f"{str(t)[:4]}-{str(t)[4:6]}-01")) for t in df["TIME"]]
    return pd.Series(pd.to_numeric(df["DATA_VALUE"], errors="coerce").values, index=pd.DatetimeIndex(idx)).sort_index()


# =============================================================================
# 4. 지표상회 원본과 비교해 후보 고르기
# =============================================================================
CHOICE_COLS = ["name", "candidate", "picked", "n", "corr", "mape", "scale", "grade"]


def find_ref(path: Optional[Path] = None) -> Optional[Path]:
    """지표상회 원본 CSV 위치: 지정 경로 -> 이 파일과 같은 폴더 -> 현재 폴더."""
    for p in [Path(path) if path else None, HERE / REF_CSV, Path.cwd() / REF_CSV]:
        if p is not None and p.exists():
            return p
    return None


def load_ref(path: Optional[Path] = None) -> Dict[str, pd.Series]:
    p = find_ref(path)
    if p is None:
        print(f"    [경고] 지표상회 원본 {REF_CSV} 를 찾지 못했습니다 -> HS 후보는 첫 번째로 고정, 유사도 비교 생략. "
              f"이 파일을 {HERE} 에 두세요")
        return {}
    d = pd.read_csv(p)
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
    if sim["grade"] == "-":
        return -9.0
    return sim["corr"] - min(sim["mape"], 100) / 100.0


# =============================================================================
# 5. 수집원별 지표 만들기
# =============================================================================
def build_tour(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    df = raw.tour()
    if df.empty:
        return 0
    df = df[df["excl"].fillna(0).astype(int) == 0]
    wide = df.pivot_table(index="period_end", columns="country", values="visitors", aggfunc="sum")
    n = 0
    for name, countries, star, jipyo in cfg.get("TOUR_SPECS", TOUR_SPECS):
        if countries == ["ALL"]:
            s = wide.sum(axis=1, min_count=1)
            recipe = "tour|E|ALL"
        else:
            cols = [c for c in countries if c in wide.columns]
            if not cols:
                raw.note("tour", name, "empty", f"국적명 {countries} 없음")
                continue
            s = wide[cols].sum(axis=1, min_count=len(cols))
            recipe = "tour|E|" + "+".join(sorted(countries))
        n += reg.add(name, s, recipe, "입국자", "명", "관광공사 방한외래객", DER_FLOW + ["vs2019"],
                     "국적: " + ", ".join(countries), star, jipyo, derive_star=["yoy"])
    c, t = reg.get("중국인_입국자"), reg.get("외래객_입국자_전체")
    if c is not None and t is not None:
        n += reg.add("중국인_입국자_비중", (c / t * 100).dropna(), "calc|share|tour|E|중국|tour|E|ALL", "입국자", "%",
                     "계산", [], "중국인 / 전체 외래객")
    return n


def build_trade(reg: SeriesRegistry, raw: Raw, cfg: dict, ref: Dict[str, pd.Series], choice: List[dict]) -> int:
    specs = cfg.get("TRADE_SPECS", TRADE_SPECS)
    allc = sorted({h for _, cands, *_ in specs for c in cands for h in c})
    wide = raw.trade(allc)
    if wide.empty:
        return 0
    n = 0
    for name, cands, flow, metric, star, jipyo in specs:
        built = []
        for hs in cands:
            if not all((h, f"{flow}_usd") in wide.columns for h in hs):
                continue
            usd = sum(wide[(h, f"{flow}_usd")] for h in hs)
            if metric == "price":
                if not all((h, f"{flow}_kg") in wide.columns for h in hs):
                    continue
                kg = sum(wide[(h, f"{flow}_kg")] for h in hs)
                s3 = (usd.rolling(3).sum() / kg.rolling(3).sum()).where(kg.rolling(3).sum() > 0)
                built.append((hs, s3, "USD/kg", f"trade|{'+'.join(hs)}|{flow}_price3m"))
            else:
                built.append((hs, usd / 1e6, "백만달러", f"trade|{'+'.join(hs)}|{flow}_usd_mn"))
        if not built:
            raw.note("trade", name, "empty", f"후보 HS 가 DB·API 모두 없음: {cands}")
            continue
        pick, sims = 0, []
        if jipyo and jipyo in ref and len(built) > 1:
            sims = [similarity(b[1], ref[jipyo] / 1e3) for b in built]   # 원본 천불 -> 백만달러
            pick = int(np.argmax([_score(x) for x in sims]))
        for i, b in enumerate(built):
            sm = sims[i] if sims else (similarity(b[1], ref[jipyo] / 1e3) if jipyo in ref else {})
            choice.append({"name": name, "candidate": "+".join(b[0]), "picked": i == pick, **sm})
        hs, s, unit, recipe = built[pick]
        desc = f"HS {'+'.join(hs)}" + (f" (후보 {len(built)}개 중 지표상회 원본과 가장 비슷)" if len(built) > 1 and sims else "")
        n += reg.add(name, s, recipe, "화장품수출", unit, "관세청 품목별", DER_FLOW if metric != "price" else ["yoy"],
                     desc, star, jipyo, derive_star=["yoy"])
    return n


def build_kcs(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    specs = cfg.get("KCS_SPECS", KCS_SPECS)
    wide = raw.kcs([(h, c) for _, h, c, _, _ in specs])
    if wide.empty:
        return 0
    n = 0
    for name, h, c, star, jipyo in specs:
        sid = f"{h}_{c}"
        if sid in wide:
            n += reg.add(name, wide[sid] / 1e6, f"kcs|{sid}|exp_dlr_mn", "국가별수출", "백만달러", "관세청 국가별",
                         DER_FLOW, f"HS {h} -> {c}", star, jipyo, derive_star=["yoy"])
    cn, tot = reg.get("중국_화장품수출금액"), reg.get("화장품_수출금액")
    if cn is not None and tot is not None:
        sh = (cn.rolling(3).sum() / tot.rolling(3).sum() * 100).dropna()
        n += reg.add("중국향_수출비중(3M)", sh, "calc|share3m|kcs|3304_CN|trade|3304", "국가별수출", "%", "계산", [],
                     "중국향 3304 / 전체 화장품 수출 (3개월 합)")
    return n


def build_retail(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    n = 0
    for name, org, tbl, itm, c1, star, jipyo in cfg.get("KOSIS_SPECS", KOSIS_SPECS):
        s, recipe, src = raw.kosis(org, tbl, itm, c1)
        if s is not None:
            n += reg.add(name, s, recipe, "유통", "백만원", src, DER_FLOW, f"{tbl} {c1[0]} 경상금액", star, jipyo,
                         derive_star=["yoy"])
    for name, idx_name, recipe, unit, star, jipyo in cfg.get("BOK_SPECS", BOK_SPECS):
        s = raw.bok(idx_name)
        if s is not None:
            n += reg.add(name, s, recipe, "유통", unit, f"한국은행 ({T_BOK})", ["diff1"], idx_name, star, jipyo)
    dfs, tour = reg.get("면세점_판매액"), reg.get("외래객_입국자_전체")
    if dfs is not None and tour is not None:
        per = (dfs * 1e6 / tour).replace([np.inf, -np.inf], np.nan).dropna()
        n += reg.add("외래객1인당_면세점판매액", per / 1e3, "calc|per|kosis|101/DT_1K41003|면세점|tour|E|ALL", "유통",
                     "천원/명", "계산", ["yoy", "3m"], "면세점 판매액(내국인 포함) / 방한 외래객 수: 외국인객단가 대체")
    return n


def build_ecos(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    key = cfg.get("ECOS_KEY")
    if not key:
        raw.note("ecos", "-", "skip", "ECOS 키 없음")
        return 0
    n = 0
    cache = Path(cfg["CACHE_DIR"]) if cfg.get("CACHE_DIR") else None
    for sp in cfg.get("ECOS_SPECS", ECOS_SPECS):
        try:
            rs = ecos_resolve(key, sp, cache)
            s = fetch_ecos(key, rs["stat_code"], rs["item1"], raw.start_fetch, raw.end_fetch, sp.get("item2_kw"))
            k = reg.add(sp["name"], s, f"ecos|{rs['stat_code']}|{rs['item1']}", "환율", sp.get("unit", ""),
                        f"ECOS {rs['stat_code']}/{rs['item1']}", sp.get("derive", []),
                        f"{rs.get('stat_name', '')} / {rs.get('item_name', '')}")
            n += k
            raw.note("ecos", sp["name"], "ok" if k else "empty", f"{rs['stat_code']}/{rs['item1']}")
        except Exception as ex:
            raw.note("ecos", sp["name"], "fail", f"{type(ex).__name__}: {ex}")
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
# 6. 실행 / 저장
# =============================================================================
COLLECTORS = ["tour", "trade", "kcs", "retail", "ecos", "price"]
SRC_ALIASES = {"retail": ("kosis", "bok")}


def load_keys(cfg: dict) -> dict:
    """DATA/KEYS.py 의 KEYS 에서 키를 채운다 (cfg 에 직접 넣은 값이 우선)."""
    try:
        setup_universal_paths()
        from DATA.KEYS import KEYS  # type: ignore
    except Exception:
        KEYS = {}
    pick = lambda *names: next((KEYS.get(n) for n in names if KEYS.get(n)), None)
    cfg.setdefault("TOUR_KEY", pick("TOUR", "ODPD"))
    cfg.setdefault("CUSTOMS_KEY", pick("CUSTOMS", "ODPD"))
    cfg.setdefault("ECOS_KEY", pick("ECOS_API_KEY", "BOK", "ECOS"))
    cfg.setdefault("KOSIS_KEY", pick("KOSIS"))
    return cfg


def setup_universal_paths() -> Optional[Path]:
    for start in (Path.cwd(), HERE):
        for parent in [start, *start.parents]:
            if (parent / "DATA").exists():
                for p in (str(parent), str(parent / "DATA")):
                    if p not in sys.path:
                        sys.path.insert(0, p)
                return parent
    return None


def get_engine(db_url: Optional[str] = None):
    from sqlalchemy import create_engine
    if db_url:
        return create_engine(db_url)
    setup_universal_paths()
    import config  # DATA/config.py
    return config.get_engine(config.get_db_info())


def build_cosmetics_indicators(cfg: dict, engine=None, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """cfg: START, END, ENABLE{tour,trade,kcs,retail,ecos,price}, API_FILL{tour,trade,kcs,kosis},
    WRITE_RAW_BACK, DRY_RUN, 키(TOUR_KEY/CUSTOMS_KEY/ECOS_KEY/KOSIS_KEY), *_SPECS, REF_CSV, CACHE_DIR"""
    engine = engine or get_engine(cfg.get("DB_URL"))
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    detail: List[dict] = []
    raw = Raw(engine, cfg, detail)
    ref = load_ref(cfg.get("REF_CSV"))
    rp = find_ref(cfg.get("REF_CSV"))
    raw.note("ref", REF_CSV, "ok" if ref else "empty", str(rp) if rp else "파일 없음 -> 유사도 비교 생략")
    choice: List[dict] = []
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    runs = {"tour": lambda: build_tour(reg, raw, cfg), "trade": lambda: build_trade(reg, raw, cfg, ref, choice),
            "kcs": lambda: build_kcs(reg, raw, cfg), "retail": lambda: build_retail(reg, raw, cfg),
            "ecos": lambda: build_ecos(reg, raw, cfg), "price": lambda: build_price(reg, raw, cfg)}
    log = []
    for src in COLLECTORS:      # 순서 중요: 입국자 -> 수출 -> 국가별(비중에 수출 필요) -> 유통(1인당에 입국자 필요)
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
            print(f"[{src}] {st} series={k} {sec}s {msg}")
    return {"long": reg.long_df(), "meta": reg.meta_df(), "log": pd.DataFrame(log),
            "log_detail": pd.DataFrame(detail, columns=["source", "name", "status", "note"]),
            "choice": pd.DataFrame(choice).reindex(columns=CHOICE_COLS)}


def similarity_table(result: Dict[str, pd.DataFrame], ref_path: Optional[Path] = None) -> pd.DataFrame:
    """지표상회 원본 이름이 붙은 지표마다 겹치는 기간 유사도 (대시보드·로그용)."""
    ref = load_ref(ref_path)
    meta = result["meta"]
    long = result["long"].copy()
    long["period_end"] = pd.to_datetime(long["period_end"])
    rows = []
    if not ref:
        return pd.DataFrame(columns=["jipyo_name", "name", "n", "corr", "mape", "scale", "grade"])
    for jn in sorted(ref):
        m = meta[meta["jipyo_name"] == jn]
        if m.empty:
            rows.append({"jipyo_name": jn, "name": "", "n": 0, "corr": np.nan, "mape": np.nan, "scale": np.nan,
                         "grade": "-"})
            continue
        nm = m["name"].iloc[0]
        g = long[long["name"] == nm]
        s = pd.Series(g["value"].values, index=g["period_end"])
        rows.append({"jipyo_name": jn, "name": nm, **similarity(s, ref[jn])})
    return pd.DataFrame(rows)


def latest_snapshot(long_df: pd.DataFrame, meta: pd.DataFrame, since: str = "2010-01-01") -> pd.DataFrame:
    rows = []
    mi = meta.set_index("name")
    for name, g in long_df.groupby("name"):
        s = pd.Series(g["value"].values, index=pd.DatetimeIndex(g["period_end"])).sort_index()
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
        if raw.has(T_TOUR):
            d = raw.q(f"SELECT MIN(period_end) a, MAX(period_end) b, COUNT(DISTINCT nat_code) n FROM {T_TOUR} WHERE direction='E'")
            rec("tour", T_TOUR, "OK", f"{d['a'][0]} ~ {d['b'][0]}, 국적 {d['n'][0]}개")
        else:
            rec("tour", T_TOUR, "WARN" if cfg.get("TOUR_KEY") else "FAIL", "표 없음 -> API 로 받음 (원 표 없으면 기록은 안 함)")
        codes = sorted({h for _, cands, *_ in cfg.get("TRADE_SPECS", TRADE_SPECS) for c in cands for h in c})
        if raw.has(T_TRADE):
            ph = ", ".join(f":h{i}" for i in range(len(codes)))
            cast = "CHAR" if engine.dialect.name != "sqlite" else "TEXT"
            d = raw.q(f"""SELECT CAST(root_hs_code AS {cast}) hs, MAX(date) b, COUNT(*) n FROM {T_TRADE}
                          WHERE CAST(root_hs_code AS {cast}) IN ({ph}) GROUP BY CAST(root_hs_code AS {cast})""",
                      **{f"h{i}": c for i, c in enumerate(codes)})
            have = set(d["hs"].astype(str))
            miss = [c for c in codes if c not in have]
            rec("trade", "HS 코드", "OK" if not miss else "WARN",
                "; ".join(f"{r.hs}~{r.b}" for r in d.itertuples()) + (f" | 없음(API 보충 대상): {miss}" if miss else ""))
        else:
            rec("trade", T_TRADE, "FAIL", "표 없음")
        sids = [f"{h}_{c}" for _, h, c, _, _ in cfg.get("KCS_SPECS", KCS_SPECS)]
        if raw.has(T_KCS):
            ph = ", ".join(f":s{i}" for i in range(len(sids)))
            d = raw.q(f"SELECT series_id, MAX(period_end) b FROM {T_KCS} WHERE series_id IN ({ph}) GROUP BY series_id",
                      **{f"s{i}": s for i, s in enumerate(sids)})
            miss = [s for s in sids if s not in set(d["series_id"])]
            rec("kcs", "국가별 3304", "OK" if not miss else "WARN",
                "; ".join(f"{r.series_id}~{r.b}" for r in d.itertuples()) + (f" | 없음: {miss}" if miss else ""))
        else:
            rec("kcs", T_KCS, "WARN", "표 없음 -> kcs_country_trade_v1 실행 또는 API 보충")
        if raw.has(T_KOSIS_I):
            d = raw.q(f"SELECT tbl_id, COUNT(*) n FROM {T_KOSIS_I} WHERE tbl_id IN ('DT_1K41003','DT_1K41002') GROUP BY tbl_id")
            have = dict(zip(d["tbl_id"], d["n"]))
            for t in ("DT_1K41003", "DT_1K41002"):
                rec("kosis", t, "OK" if t in have else ("WARN" if cfg.get("KOSIS_KEY") else "FAIL"),
                    f"시리즈 {have[t]}개" if t in have else "DB 에 없음 -> KOSIS API 직접 조회 (KOSIS_API 등록표에 추가 권장)")
        if raw.has(T_BOK):
            d = raw.q(f"SELECT MAX(Date) b FROM {T_BOK} WHERE Index_Name = '소비자심리지수'")
            rec("bok", "소비자심리지수", "OK" if d["b"][0] else "FAIL", f"~{d['b'][0]}")
    except Exception as ex:
        rec("db", "조회", "FAIL", f"{type(ex).__name__}: {ex}")
    for k, nm in [("TOUR_KEY", "관광공사"), ("CUSTOMS_KEY", "관세청"), ("ECOS_KEY", "ECOS"), ("KOSIS_KEY", "KOSIS")]:
        rec("keys", nm, "OK" if cfg.get(k) else "WARN", "있음" if cfg.get(k) else "없음 (DB 에 없는 부분만 영향)")
    return pd.DataFrame(out)


OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Cosmetics_Industry"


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


def save_outputs(result: Dict[str, pd.DataFrame], out_dir: Optional[Path] = None, tag: Optional[str] = None,
                 engine=None, save_db: bool = True) -> Dict[str, Path]:
    """CSV 5종 (series, meta, snapshot, similarity, log) + 공용 저장소 DB (중복 방지)."""
    out_dir = Path(out_dir or default_out_dir())
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = tag or _dt.date.today().strftime("%Y%m%d")
    paths = {k: out_dir / f"cosmetics_{k}_{tag}.csv" for k in ("series", "meta", "snapshot", "similarity", "log")}
    long_df = result["long"].copy()
    long_df["period_end"] = pd.to_datetime(long_df["period_end"]).dt.strftime("%Y-%m-%d")
    long_df[LONG_COLS].to_csv(paths["series"], index=False, encoding="utf-8-sig")
    result["meta"].to_csv(paths["meta"], index=False, encoding="utf-8-sig")
    latest_snapshot(result["long"], result["meta"]).to_csv(paths["snapshot"], index=False, encoding="utf-8-sig")
    sim = similarity_table(result)
    ch = result.get("choice")
    if ch is not None and len(ch) and len(sim):
        sim = sim.merge(ch[ch["picked"] == True][["name", "candidate"]], on="name", how="left")  # noqa: E712
    sim.to_csv(paths["similarity"], index=False, encoding="utf-8-sig")
    log = pd.concat([result["log"].assign(level="source"), result["log_detail"].assign(level="detail")],
                    ignore_index=True, sort=False)
    log.to_csv(paths["log"], index=False, encoding="utf-8-sig")
    if save_db and engine is not None:
        sys.path.insert(0, str(HERE))
        from industry_indicator_store_v1 import IndicatorStore
        st = IndicatorStore(engine)
        st.ensure_tables()
        rep = st.save(INDUSTRY, result["long"], result["meta"])
        result["db_report"] = rep
    return paths


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="화장품 업종 지표 생성 (DB 우선, API 보충, 공용 저장소 저장)")
    ap.add_argument("--start", default="2010-01")
    ap.add_argument("--out", default=None)
    ap.add_argument("--db-url", default=None, help="다른 DB (테스트: sqlite:///test.db)")
    ap.add_argument("--dry-run", action="store_true", help="DB 에 아무것도 쓰지 않음 (CSV 만)")
    ap.add_argument("--no-api", action="store_true", help="API 보충 끄기 (DB 에 있는 것만)")
    a = ap.parse_args()
    cfg = {"START": a.start, "DB_URL": a.db_url, "DRY_RUN": a.dry_run}
    if a.no_api:
        cfg["API_FILL"] = {"tour": False, "trade": False, "kcs": False, "kosis": False}
        cfg["ENABLE"] = {k: k not in ("ecos", "price") for k in COLLECTORS}
    load_keys(cfg)
    eng = get_engine(a.db_url)
    res = build_cosmetics_indicators(cfg, eng)
    ps = save_outputs(res, a.out, engine=eng, save_db=not a.dry_run)
    for k, p in ps.items():
        print(f"{k:<10} {p}")
