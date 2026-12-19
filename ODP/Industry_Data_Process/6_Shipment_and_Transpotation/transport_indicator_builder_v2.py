# -*- coding: utf-8 -*-
"""
transport_indicator_builder_v2.py -- 운송 업종 지표 생성기 (v2, 2026-12-19)

v2 변경 (실사이트 --probe 결과 반영)
  - 수집기는 shipping_freight_collector 의 가장 높은 버전을 자동으로 씀 (v2)
  - 해진공 중고선가 코드가 '선종_선령' (CAPE_180K_5Y, VLCC_320K_RESALE 등). 중고/신조 비율은 5년 선령 기준, ★ 도 5Y 에만
  - KDCI 이름: KDCI(종합), KDCI_CAPE·KDCI_PANAMAX·KDCI_SUPRAMAX·KDCI_HANDY(선형 지수), KDCI_CAPE_MC6 등(항로)

기준: 지표상회 업종지표 5.운송 (택배 / 운임지수 / 신조선가·중고선가·후판 / 기타 운임지수 LNG·VLCC·VLGC)
형식: 유통·항공·화장품 엔진과 같은 long format (name, period_end, value) + meta, 반환 dict long/meta/log/log_detail/choice/raw

원칙: 'DB 먼저, 없을 때만 API·크롤링', 계산 결과는 공용 저장소(kr_industry_indicator_*)에 레시피 키로 한 벌만
  통계청      kr_kosis_series_info + kr_kosis_data, DT_1KC2020 산업별 서비스업생산지수
                택배업(소화물 전문 운송업), 도로화물운송업, 수상운송업, 창고 및 운송관련 서비스업  (KOSIS_API_v9 에 등록됨)
  한국은행    ECOS API 직접 (코드는 ecos_catalog_v3 로 확인)
                소비자물가 택배이용료 901Y009/G03402, 생산자물가 소화물전문운송 404Y014/501521AA,
                도로화물운송 404Y014/501122AA, 중후판 404Y014/307124AA, 수입물가 중후판 401Y015/307124AA,
                외항운송 404Y014/501212AA, 국제수지 화물운임수입·지급 301Y013/2B1Y00·2B2Y00
  해운 운임   gl_shipping_index (shipping_freight_collector_v1): 발틱(BDI·BCI·BPI·BSI·BDTI·BCTI, 동방재부 일별),
                해진공 KCCI·KDCI·신조선가·중고선가(주간), SCFI·CCFI 종합(주간), Drewry WCI(주간)
              DB 가 SHIP_STALE_DAYS 넘게 뒤처지면 엔진이 수집기를 불러 최근분을 받는다
              주간·일별 값은 월평균(운임) 또는 월말값(선가)으로 바꾼다
  수동 입력   transport_manual_input_v1.csv (증권사 리포트·IR 에서 옮겨 적는 값)
                택배물동량(연), CJ대한통운 택배 물량·단가(분기), 철광석 운임 C3·C5, SCFI 미주 서안·동안,
                클락슨 신조선가·중고선가 지수, LNG선·컨테이너선·VLGC 신조선가, 조선용 후판 협상가·유통가,
                LNG 스팟 운임(대서양·태평양), VLCC TCE, VLGC 운임
  주가        FinanceDataReader 월말 종가 (택배·해운·조선·철강)

★ = 지표상회 표 1~4 행에 직접 이름이 나온 지표 (택배 운송지수·물동량·이용료, BDI·BCI·철광석, SCFI·미주 서안·동안,
    신조선가·중고선가·후판, LNG·VLCC·VLGC)

Python 3.9. 코드에 이모지 없음. API 키는 DATA/KEYS.py 의 KEYS (ECOS_API_KEY/BOK, KOSIS).
"""
from __future__ import annotations

import datetime as _dt
import importlib
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
INDUSTRY = "운송"
FILE_PREFIX = "transport"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "series_key", "category", "unit", "source", "freq", "description", "star", "grp",
             "jipyo_name", "sort_order"]
MANUAL_CSV = "transport_manual_input_v1.csv"
T_KOSIS_I, T_KOSIS_D = "kr_kosis_series_info", "kr_kosis_data"
T_SHIP = "gl_shipping_index"
ECOS_BASE = "https://ecos.bok.or.kr/api"
SHIP_STALE_DAYS = 6           # 발틱 지수(일별)가 이보다 오래되면 수집기 실행

# =============================================================================
# 0. 지표 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
CATS = ["택배", "벌크", "컨테이너", "선가·후판", "특수선", "거시"]
KOSIS_SERVICE = [  # name, 분류1 이름 후보(공백 무시, 포함), star, 범주, 설명
    ("택배업_서비스업생산지수", ["택배업", "소화물전문운송업"], 1, "택배", "택배 운송지수: 택배업 서비스업생산지수 (불변)"),
    ("도로화물운송업_서비스업생산지수", ["도로화물운송업"], 0, "거시", "도로 화물운송업 생산"),
    ("수상운송업_서비스업생산지수", ["수상운송업"], 0, "거시", "해운(수상운송업) 생산"),
    ("창고운송관련서비스업_서비스업생산지수", ["창고및운송관련서비스업"], 0, "거시", "창고·운송관련 서비스업 생산"),
]
ECOS_SPECS = [  # name, stat, item1, item2 키워드, 단위, derive, star, 범주, 설명
    ("택배이용료_CPI", "901Y009", "G03402", None, "2020=100", ["yoy"], 1, "택배", "소비자물가 품목 택배이용료 (소비자 단가)"),
    ("소화물운송_PPI", "404Y014", "501521AA", None, "2020=100", ["yoy"], 1, "택배",
     "생산자물가 소화물전문운송서비스 (택배 기업 간 단가)"),
    ("도로화물운송_PPI", "404Y014", "501122AA", None, "2020=100", ["yoy"], 0, "택배", "생산자물가 도로화물운송서비스"),
    ("중후판_PPI", "404Y014", "307124AA", None, "2020=100", ["yoy"], 1, "선가·후판", "생산자물가 중후판(두께 3mm 이상): 후판 가격"),
    ("중후판_수입물가", "401Y015", "307124AA", "원화", "2020=100", ["yoy"], 0, "선가·후판", "수입물가 중후판 (원화 기준)"),
    ("외항운송_PPI", "404Y014", "501212AA", None, "2020=100", ["yoy"], 0, "거시", "생산자물가 외항운송서비스 (해상 운임 국내 반영)"),
    ("화물운임수입_국제수지", "301Y013", "2B1Y00", None, "백만달러", ["yoy", "3m_yoy"], 1, "거시",
     "국제수지 화물운임 수입 = 국적 선사·항공사가 번 운임"),
    ("화물운임지급_국제수지", "301Y013", "2B2Y00", None, "백만달러", ["yoy"], 0, "거시", "국제수지 화물운임 지급"),
]
# 해운 원자료 (gl_shipping_index). series_id 또는 'kobc|페이지|*' 패턴, 월 변환(mean/last), 수동 입력 보충 series
SHIP_SPECS = [  # name, series_id, agg, 단위, derive, star, 범주, 설명, 수동 보충 series
    ("BDI", "em|BDI", "mean", "pt", ["yoy", "mom"], 1, "벌크", "발틱 건화물 종합 (일별 -> 월평균, 동방재부)", None),
    ("BCI_케이프", "em|BCI", "mean", "pt", ["yoy", "mom"], 1, "벌크", "발틱 케이프사이즈: 철광석·석탄", None),
    ("BPI_파나막스", "em|BPI", "mean", "pt", ["yoy"], 0, "벌크", "발틱 파나막스: 곡물·석탄", None),
    ("BSI_수프라막스", "em|BSI", "mean", "pt", ["yoy"], 0, "벌크", "발틱 수프라막스", None),
    ("BDTI_원유탱커", "em|BDTI", "mean", "pt", ["yoy", "mom"], 0, "특수선", "발틱 원유 탱커 (VLCC 운임 방향 참고)", None),
    ("BCTI_제품탱커", "em|BCTI", "mean", "pt", ["yoy"], 0, "특수선", "발틱 제품 탱커", None),
    ("SCFI", "sse|scfi|COMPOSITE", "mean", "pt", ["yoy", "mom"], 1, "컨테이너", "상하이 컨테이너 운임 종합 (주간 -> 월평균)",
     "SCFI"),
    ("SCFI_미주서안", "sse|scfi|USWC", "mean", "USD/FEU", ["yoy"], 1, "컨테이너", "SCFI 미주 서안 (상하이발)", "SCFI_USWC"),
    ("SCFI_미주동안", "sse|scfi|USEC", "mean", "USD/FEU", ["yoy"], 1, "컨테이너", "SCFI 미주 동안 (상하이발)", "SCFI_USEC"),
    ("CCFI", "sse|ccfi|COMPOSITE", "mean", "pt", ["yoy"], 0, "컨테이너", "중국 컨테이너 운임 종합 (계약 포함)", None),
    ("KCCI", "kobc|kcci_ts|KCCI", "mean", "pt", ["yoy", "mom"], 1, "컨테이너", "해진공 부산발 컨테이너 종합", None),
    ("KCCI_미주서안", "kobc|kcci_ts|KUWI", "mean", "USD/FEU", ["yoy"], 1, "컨테이너", "부산발 북미 서안 (SCFI 미주 서안 대체)", None),
    ("KCCI_미주동안", "kobc|kcci_ts|KUEI", "mean", "USD/FEU", ["yoy"], 1, "컨테이너", "부산발 북미 동안 (SCFI 미주 동안 대체)", None),
    ("KCCI_유럽", "kobc|kcci_ts|KNEI", "mean", "USD/FEU", ["yoy"], 0, "컨테이너", "부산발 북유럽", None),
    ("WCI_종합", "drewry|wci|COMPOSITE", "mean", "USD/FEU", ["yoy"], 0, "컨테이너", "Drewry WCI 종합", None),
    ("WCI_상하이_LA", "drewry|wci|SHANGHAI_LA", "mean", "USD/FEU", ["yoy"], 0, "컨테이너", "Drewry 상하이-LA (미주 서안 대체)", None),
    ("WCI_상하이_로테르담", "drewry|wci|SHANGHAI_ROTTERDAM", "mean", "USD/FEU", ["yoy"], 0, "컨테이너", "Drewry 상하이-로테르담", None),
]
# 공공데이터포털 CSV(2013~)와 해진공 화면(최근) 잇기: 화면 코드 -> CSV 지수명 키워드
KOBC_CSV_LINK = {"KUWI": ["북미서안", "미주서안", "USWC"], "KUEI": ["북미동안", "미주동안", "USEC"],
                 "KNEI": ["북유럽", "유럽"], "KCCI": ["종합", "KCCI"]}
KOBC_PRICE_PAGES = [("nb_bulk", "신조선가"), ("nb_tanker", "신조선가"), ("sh_bulk", "중고선가"), ("sh_tanker", "중고선가")]
KOBC_PRICE_STAR = ["VLCC", "CAPE", "180K"]
KOBC_DRY_PAGES = ["kdci", "cape", "panamax", "supramax", "handy"]
MANUAL_SPECS = [  # series, 등록 이름, 단위, 월 변환, derive, star, 범주, 설명
    ("택배물동량", "택배물동량_연간", "백만박스", "last", ["yoy"], 1, "택배", "연간 택배 물동량 (국가물류통합정보센터)"),
    ("CJ대한통운_택배물량", "CJ대한통운_택배물량", "백만박스", "last", ["yoy"], 1, "택배", "CJ대한통운 분기 택배 처리량"),
    ("CJ대한통운_택배단가", "CJ대한통운_택배단가", "원/박스", "last", ["yoy"], 1, "택배", "CJ대한통운 분기 택배 평균 단가"),
    ("C3_철광석운임", "철광석운임_C3", "USD/t", "mean", ["yoy"], 1, "벌크", "Baltic C3 투바랑(브라질)-칭다오 철광석"),
    ("C5_철광석운임", "철광석운임_C5", "USD/t", "mean", ["yoy"], 1, "벌크", "Baltic C5 서호주-칭다오 철광석"),
    ("클락슨_신조선가지수", "클락슨_신조선가지수", "pt", "last", ["yoy"], 1, "선가·후판", "Clarksons Newbuilding Price Index"),
    ("클락슨_중고선가지수", "클락슨_중고선가지수", "pt", "last", ["yoy"], 1, "선가·후판", "Clarksons Secondhand Price Index"),
    ("신조선가_LNG174K", "신조선가_LNG174K", "USD mn", "last", ["yoy"], 1, "선가·후판", "LNG선 174k cbm 신조선가"),
    ("신조선가_컨테이너22K", "신조선가_컨테이너22K", "USD mn", "last", ["yoy"], 0, "선가·후판", "컨테이너선 22~24k TEU 신조선가"),
    ("신조선가_VLGC", "신조선가_VLGC", "USD mn", "last", ["yoy"], 0, "선가·후판", "VLGC(LPG 91k cbm) 신조선가"),
    ("조선용후판_협상가", "조선용후판_협상가", "천원/t", "last", [], 1, "선가·후판", "철강사-조선사 조선용 후판 협상 가격 (반기)"),
    ("후판_유통가", "후판_유통가", "천원/t", "mean", ["yoy"], 0, "선가·후판", "국내 후판 유통 가격"),
    ("LNG운임_대서양", "LNG운임_대서양", "USD/day", "mean", ["yoy"], 1, "특수선", "Spark30S 대서양 LNG 스팟 운임"),
    ("LNG운임_태평양", "LNG운임_태평양", "USD/day", "mean", ["yoy"], 1, "특수선", "Spark25S 태평양 LNG 스팟 운임"),
    ("VLCC_TCE", "VLCC운임_TCE", "USD/day", "mean", ["yoy"], 1, "특수선", "VLCC 중동-중국 (TD3C) 일일 수익(TCE)"),
    ("VLGC_BLPG1", "VLGC운임_BLPG1", "USD/t", "mean", ["yoy"], 1, "특수선", "VLGC 중동-일본 (BLPG1) 운임"),
]
PRICE_SPECS = [  # 등록 이름, 종목코드, 묶음
    ("CJ대한통운_주가", "000120", "택배"), ("한진_주가", "002320", "택배"),
    ("HMM_주가", "011200", "해운"), ("팬오션_주가", "028670", "해운"), ("대한해운_주가", "005880", "해운"),
    ("KSS해운_주가", "044450", "해운"),
    ("HD한국조선해양_주가", "009540", "조선"), ("삼성중공업_주가", "010140", "조선"), ("한화오션_주가", "042660", "조선"),
    ("POSCO홀딩스_주가", "005490", "철강"), ("현대제철_주가", "004020", "철강"),
]


# =============================================================================
# 1. 공통 유틸 (유통·화장품 엔진과 같은 규칙)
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
    """일별·주간 -> 월 (운임은 평균, 선가는 월말값)."""
    s = s.dropna().sort_index()
    if s.empty:
        return s
    g = s.groupby(s.index.map(_month_end))
    return (g.last() if how == "last" else g.mean()).sort_index()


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
    raise ValueError(f"알 수 없는 파생 방식: {how}")


class SeriesRegistry:
    """수집된 시계열과 메타(레시피 키 포함)를 모으고 파생지표를 붙인다 (유통 엔진과 같은 구조)."""

    def __init__(self, start: Optional[str] = None):
        self.start = pd.Timestamp(start) if start else None
        self._s: Dict[str, pd.Series] = {}
        self._meta: Dict[str, dict] = {}
        self._order = 0

    def add(self, name: str, s: Optional[pd.Series], recipe: str, category: str, unit: str, source: str,
            derive: Sequence[str] = (), description: str = "", star: int = 0, derive_star: Sequence[str] = ()) -> int:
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
            r = requests.get(url, params=params, timeout=timeout)
            r.raise_for_status()
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (k + 1))
    raise last  # type: ignore


def last_month() -> str:
    return (pd.Timestamp.today() - pd.offsets.MonthBegin(1)).strftime("%Y-%m")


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
    for sub in ("1_Cosmetic", "1_Cosmetics", "Retail", "5_Retail", "2_Air_Tourism"):
        out.append(HERE.parent / sub)
    return out


def splice(primary: Optional[pd.Series], secondary: Optional[pd.Series], tol: float = 0.05) -> Tuple[Optional[pd.Series], str]:
    """primary(최근 화면) 앞쪽을 secondary(과거 CSV) 로 채운다. 겹치는 달의 비율이 1 +- tol 이면 그대로, 아니면
    겹침 4개월 이상일 때 비율 중앙값으로 맞춘다. 반환: (시계열, 설명)."""
    if primary is None or primary.dropna().empty:
        return secondary, "과거 CSV 만"
    if secondary is None or secondary.dropna().empty:
        return primary, ""
    j = pd.concat([primary, secondary], axis=1, join="inner").dropna()
    j = j[j.iloc[:, 1] != 0]
    ratio = float((j.iloc[:, 0] / j.iloc[:, 1]).median()) if len(j) else 1.0
    if len(j) and abs(ratio - 1) > tol and len(j) < 4:
        return primary, f"CSV 와 비율 {ratio:.3f} (겹침 {len(j)}개월) -> 잇지 않음"
    sec = secondary * (ratio if abs(ratio - 1) > tol else 1.0)
    early = sec[sec.index < primary.dropna().index.min()]
    out = pd.concat([early, primary]).sort_index()
    out = out[~out.index.duplicated(keep="last")]
    return out, f"CSV {early.index.min():%Y-%m}~ 이어 붙임 (겹침 {len(j)}개월, 비율 {ratio:.3f})" if len(early) else ""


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
        self._ship: Optional[pd.DataFrame] = None
        self._ship_info: Optional[pd.DataFrame] = None
        self._manual: Optional[pd.DataFrame] = None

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
        return bool(self.cfg.get("WRITE_RAW_BACK", True)) and not self.cfg.get("DRY_RUN", False)

    def api_on(self, k: str) -> bool:
        return bool(self.cfg.get("API_FILL", {}).get(k, True))

    # ---------------------------------------------------------------- KOSIS 서비스업생산지수 (DB)
    def kosis_service(self, c1_kw: Sequence[str], tbl: str = "DT_1KC2020", org: str = "101"
                      ) -> Tuple[Optional[pd.Series], str, str]:
        if not (self.has(T_KOSIS_I) and self.has(T_KOSIS_D)):
            return None, "", f"{T_KOSIS_I} 없음"
        info = self.q(f"""SELECT series_id, itm_id, itm_name, c1_code, c1_name, c2_name, unit FROM {T_KOSIS_I}
                          WHERE org_id = :o AND tbl_id = :t""", o=org, t=tbl)
        if info.empty:
            return None, "", f"{tbl} 가 DB 에 없음 -> KOSIS_API 등록표의 산업별 서비스업생산지수 실행"
        info["n1"] = info["c1_name"].map(_norm)
        txt = lambda v: str(v) if isinstance(v, str) else ""
        for kw in c1_kw:
            hit = info[info["n1"].str.contains(_norm(kw), regex=False)]
            if hit.empty:
                continue

            def rank(r):  # 불변지수 원지수 우선, 계절조정은 뒤로, 이름 짧은 것(정확한 분류) 우선
                nm = _norm(txt(r["itm_name"]) + txt(r["c2_name"]))
                return (0 if "불변" in nm else 1) + (2 if "계절" in nm else 0) + len(r["n1"]) / 1000.0
            h = hit.assign(_r=hit.apply(rank, axis=1)).sort_values("_r").iloc[0]
            d = self.q(f"SELECT period_end, value FROM {T_KOSIS_D} WHERE series_id = :s", s=h["series_id"])
            if d.empty:
                continue
            c2 = txt(h["c2_name"])
            return (_ser(d, "period_end", "value"), f"kosis|{org}/{tbl}|{h['itm_id']}|{h['c1_code']}",
                    f"KOSIS {org}/{tbl} {h['c1_name']} / {txt(h['itm_name'])}" + (f" / {c2}" if c2 else ""))
        return None, "", f"분류 {c1_kw[0]} 없음 (예: {info['c1_name'].dropna().unique()[:6].tolist()})"

    # ---------------------------------------------------------------- ECOS (직접)
    def ecos(self, stat: str, item1: str, item2_kw: Optional[str]) -> Tuple[Optional[pd.Series], str]:
        key = self.cfg.get("ECOS_KEY")
        if not key:
            return None, "ECOS 키 없음"
        if not self.api_on("ecos"):
            return None, "ECOS API 꺼짐"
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
        except Exception as ex:  # noqa: BLE001
            return None, f"{type(ex).__name__}: {ex}"

    # ---------------------------------------------------------------- 해운 원자료 (gl_shipping_index)
    def _ship_module(self):
        name = find_module("shipping_freight_collector_v", _sibling_dirs())
        return importlib.import_module(name) if name else None

    def shipping(self) -> Tuple[pd.DataFrame, pd.DataFrame]:
        """반환: (값 long: series_id, period_end, value, 설명표). DB 가 오래됐으면 수집기를 돌린다."""
        if self._ship is not None:
            return self._ship, self._ship_info
        mod = self._ship_module()
        if mod is None:
            self.note("ship", "수집기", "skip", "shipping_freight_collector_v1.py 를 찾지 못함 -> 이 폴더에 두세요")
            d, i = pd.DataFrame(columns=["series_id", "period_end", "value"]), pd.DataFrame()
        else:
            d, i = mod.load(self.e)
        last = d.loc[d["series_id"] == "em|BDI", "period_end"].max() if len(d) else None
        stale = last is None or pd.isna(last) or (pd.Timestamp.today() - last).days > int(self.cfg.get("SHIP_STALE_DAYS", SHIP_STALE_DAYS))
        if stale and mod is not None and self.api_on("ship"):
            try:
                srcs = self.cfg.get("SHIP_SOURCES") or mod.SOURCES
                got = mod.collect(self.e if self.can_write() else None, sources=srcs, write=self.can_write(),
                                  backfill=bool(self.cfg.get("KOBC_BACKFILL", False)), log=lambda s: None,
                                  cfg=self.cfg)
                st = got.attrs.get("status", {})
                self.note("ship", "수집기 실행", "ok" if len(got) else "empty",
                          "; ".join(f"{k} {v.get('status')} {v.get('series', 0)}개" for k, v in st.items()))
                if self.can_write():
                    self._tables = None
                    d, i = mod.load(self.e)
                elif len(got):
                    d = pd.concat([d, got], ignore_index=True).drop_duplicates(["series_id", "period_end"], keep="last")
                    i = pd.concat([i, got.attrs.get("info", pd.DataFrame())], ignore_index=True).drop_duplicates(
                        "series_id", keep="last")
            except Exception as ex:  # noqa: BLE001
                self.note("ship", "수집기 실행", "fail", f"{type(ex).__name__}: {ex}")
        elif stale and mod is not None:
            self.note("ship", "수집기", "skip", "API_FILL['ship']=False -> DB 값만 사용")
        if len(d):
            d["period_end"] = pd.to_datetime(d["period_end"])
            self.note("ship", T_SHIP, "ok", f"시리즈 {d['series_id'].nunique()}개, 발틱 ~{d.loc[d['series_id'] == 'em|BDI', 'period_end'].max()}")
        else:
            self.note("ship", T_SHIP, "empty", "해운 원자료 없음 -> python shipping_freight_collector_v1.py 실행")
        self._ship, self._ship_info = d, i
        return d, i

    def ship_series(self, sid: str) -> Optional[pd.Series]:
        d, _ = self.shipping()
        g = d[d["series_id"] == sid]
        if g.empty:
            return None
        return pd.Series(g["value"].astype(float).values, index=pd.DatetimeIndex(g["period_end"])).sort_index()

    # ---------------------------------------------------------------- 수동 입력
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


def _ecos_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    for name, stat, i1, i2, unit, der, star, cat, desc in cfg.get("ECOS_SPECS", ECOS_SPECS):
        if cat not in cats:
            continue
        s, lab = raw.ecos(stat, i1, i2)
        raw.note("ecos", name, "ok" if s is not None else "fail", lab)
        if s is not None:
            n += reg.add(name, s, f"ecos|{stat}|{i1}", cat, unit, f"ECOS {stat}/{i1} {lab}", der, desc, star,
                         derive_star=["yoy"])
    return n


def _manual_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], skip: Sequence[str] = ()) -> int:
    n = 0
    for ser, name, unit, how, der, star, cat, desc in MANUAL_SPECS:
        if cat not in cats or ser in skip:
            continue
        s = raw.manual_series(ser)
        if s is None:
            continue
        n += reg.add(name, to_month(s, how), f"manual|{ser}", cat, unit, f"수동 입력 ({MANUAL_CSV})", der, desc, star,
                     derive_star=["yoy"])
    return n


def _ship_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    d, info = raw.shipping()
    for name, sid, how, unit, der, star, cat, desc, man in cfg.get("SHIP_SPECS", SHIP_SPECS):
        if cat not in cats:
            continue
        s = raw.ship_series(sid)
        src, recipe = f"gl_shipping_index {sid}", f"ship|{sid}"
        m = to_month(s, how) if s is not None else None
        # 해진공 화면(최근 몇 주~)과 공공데이터포털 CSV(2013~2026-06) 잇기
        if sid.startswith("kobc|kcci_ts|") and len(info):
            code = sid.rsplit("|", 1)[-1]
            kws = KOBC_CSV_LINK.get(code, [])
            ci = info[info["series_id"].astype(str).str.startswith("kobc_csv|LINE|")] if "series_id" in info else info
            hit = ci[ci["name"].map(_norm).apply(lambda x: any(_norm(k) in x for k in kws))] if len(ci) and kws else ci.iloc[0:0]
            if len(hit):
                cs = raw.ship_series(hit["series_id"].iloc[0])
                m2, txt = splice(m, to_month(cs, how) if cs is not None else None)
                if txt:
                    raw.note("ship", name, "ok", txt)
                    src += f" + {hit['series_id'].iloc[0]}"
                m = m2
        # 수동 입력 보충 (크롤러가 없는 과거·항로)
        if man:
            ms = raw.manual_series(man)
            if ms is not None:
                mm = to_month(ms, how)
                if m is None:
                    m, src, recipe = mm, f"수동 입력 {man}", f"manual|{man}"
                else:
                    early = mm[mm.index < m.dropna().index.min()]
                    if len(early):
                        m = pd.concat([early, m]).sort_index()
                        src += f" + 수동 입력 {early.index.min():%Y-%m}~"
                        recipe = f"ship|{sid}+manual|{man}"
        if m is None or m.dropna().empty:
            raw.note("ship", name, "empty", f"{sid} 없음" + (f", 수동 {man} 없음" if man else ""))
            continue
        n += reg.add(name, m, recipe, cat, unit, src, der, desc, star, derive_star=["yoy"])
    return n


def build_parcel(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """택배: 운송지수(서비스업생산), 택배이용료(CPI·PPI), 물동량(수동)."""
    n = 0
    for name, kw, star, cat, desc in cfg.get("KOSIS_SERVICE", KOSIS_SERVICE):
        if cat != "택배":
            continue
        s, recipe, src = raw.kosis_service(kw)
        raw.note("kosis", name, "ok" if s is not None else "empty", src)
        if s is not None:
            n += reg.add(name, s, recipe, cat, "2020=100", src, ["yoy", "3m_yoy"], desc, star, derive_star=["3m_yoy"])
    n += _ecos_add(reg, raw, ["택배"], cfg)
    n += _manual_add(reg, raw, ["택배"])
    q, p = reg.get("CJ대한통운_택배물량"), reg.get("CJ대한통운_택배단가")
    if q is not None and p is not None:   # 매출 근사 = 물량 x 단가
        rev = (q * p / 1e3).dropna()      # 백만박스 x 원 / 1e3 = 십억원
        n += reg.add("CJ대한통운_택배매출추정", rev, "calc|mul|manual|CJ대한통운_택배물량|CJ대한통운_택배단가", "택배",
                     "십억원", "계산", ["yoy"], "물량 x 단가 (분기)")
    return n


def build_bulk(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    n = _ship_add(reg, raw, ["벌크"], cfg)
    d, info = raw.shipping()
    # 해진공 KDCI 종합·선형별 (코드는 화면에서 읽은 그대로)
    for page in KOBC_DRY_PAGES:
        sids = sorted(x for x in d["series_id"].unique() if x.startswith(f"kobc|{page}|")) if len(d) else []
        for sid in sids[: int(cfg.get("KOBC_MAX_PER_PAGE", 12))]:
            code = sid.rsplit("|", 1)[-1]
            if page == "kdci":
                nm = "KDCI" if code.upper() == "KDCI" else f"KDCI_{code}"
            else:
                nm = f"KDCI_{page.upper()}_{code}"
            lab = info.loc[info["series_id"] == sid, "name"].iloc[0] if len(info) and (info["series_id"] == sid).any() else code
            star = 1 if (page == "kdci" and code.upper() in ("KDCI", "CAPE")) else 0
            n += reg.add(nm, to_month(raw.ship_series(sid), "mean"), f"ship|{sid}", "벌크", "",
                         f"해진공 {page} {lab}", ["yoy"], f"해진공 건화물선 {page} {lab}", star)
    n += _manual_add(reg, raw, ["벌크"])
    bdi, kdci = reg.get("BDI"), reg.get("KDCI")
    if bdi is not None and kdci is not None:
        n += reg.add("KDCI_BDI_비율", _ratio(kdci, bdi, 1.0), "calc|ratio|kobc|kdci|ship|em|BDI", "벌크", "배", "계산", [],
                     "KDCI / BDI: 아시아·소형선 시황이 대서양·대형선보다 강하면 오른다")
    return n


def build_container(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    n = _ship_add(reg, raw, ["컨테이너"], cfg)
    a, b = reg.get("KCCI_미주서안"), reg.get("KCCI_미주동안")
    if a is not None and b is not None:
        n += reg.add("미주_동서안_스프레드", (b - a).dropna(), "calc|diff|kobc|kcci_ts|KUEI-KUWI", "컨테이너", "USD/FEU",
                     "계산", [], "북미 동안 - 서안 (파나마·수에즈 우회, 동안 항만 혼잡)")
    return n


def build_ship_price(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """해진공 신조선가·중고선가(주간 -> 월말값), 후판(ECOS), 클락슨·LNG선(수동)."""
    n = 0
    d, info = raw.shipping()
    lv: Dict[Tuple[str, str], pd.Series] = {}
    for page, kind in KOBC_PRICE_PAGES:
        sids = sorted(x for x in d["series_id"].unique() if x.startswith(f"kobc|{page}|")) if len(d) else []
        if not sids:
            raw.note("ship", f"{kind} {page}", "empty", "해진공 선가 화면 값 없음")
        for sid in sids:
            code = sid.rsplit("|", 1)[-1]
            s = to_month(raw.ship_series(sid), "last")
            lv[(kind, code)] = s
            star = int(any(k in code.upper() for k in KOBC_PRICE_STAR))
            if kind == "중고선가" and not code.upper().endswith("_5Y"):
                star = 0
            n += reg.add(f"{kind}_{code}", s, f"ship|{sid}", "선가·후판", "USD mn", f"해진공 {page}", ["yoy"],
                         f"해진공 {kind} {code} (주간 -> 월말)", star, derive_star=["yoy"])
    # 중고선가 / 신조선가: 같은 코드, 없으면 선종 이름(첫 토큰)이 같은 것끼리
    nb_codes = [c for k, c in lv if k == "신조선가"]
    done = set()
    sh_items = sorted(((k, c) for k, c in lv if k == "중고선가"), key=lambda x: (0 if x[1].upper().endswith("_5Y") else 1, x[1]))
    for kind, code in sh_items:
        s = lv[(kind, code)]
        tok = code.split("_")[0]
        match = code if code in nb_codes else next((c for c in nb_codes if c.split("_")[0] == tok), None)
        if match is None or tok in done:
            continue
        done.add(tok)
        n += reg.add(f"중고신조비율_{tok}", _ratio(s, lv[("신조선가", match)]),
                     f"calc|ratio|kobc|sh|{code}|nb|{match}", "선가·후판", "%", "계산", ["diff12"],
                     f"중고선가 {code} / 신조선가 {match} x 100. 100 에 가까울수록(넘을수록) 신조 발주 유인 커짐 (선가 선행)",
                     int(any(k in code.upper() for k in KOBC_PRICE_STAR)))
    n += _ecos_add(reg, raw, ["선가·후판"], cfg)
    n += _manual_add(reg, raw, ["선가·후판"])
    nb, pl = reg.get("신조선가_VLCC_320K"), reg.get("중후판_PPI")
    if nb is not None and pl is not None:
        nb_i = nb / nb[nb.index.year == 2020].mean() * 100 if (nb.index.year == 2020).any() else None
        if nb_i is not None:
            n += reg.add("VLCC선가_후판_스프레드", (nb_i - pl).dropna(), "calc|diff|ship|kobc|nb_tanker|VLCC_320K|2020=100|ecos|404Y014|307124AA",
                         "선가·후판", "지수차 (2020=100)", "계산", [],
                         "VLCC 신조선가(2020=100) - 중후판 PPI. 커질수록 조선사 마진 개선 (후판은 원가의 약 20%)")
    return n


def build_special(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    n = _ship_add(reg, raw, ["특수선"], cfg)
    n += _manual_add(reg, raw, ["특수선"])
    return n


def build_macro(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    n = 0
    for name, kw, star, cat, desc in cfg.get("KOSIS_SERVICE", KOSIS_SERVICE):
        if cat != "거시":
            continue
        s, recipe, src = raw.kosis_service(kw)
        raw.note("kosis", name, "ok" if s is not None else "empty", src)
        if s is not None:
            n += reg.add(name, s, recipe, cat, "2020=100", src, ["yoy", "3m_yoy"], desc, star)
    n += _ecos_add(reg, raw, ["거시"], cfg)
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
            k = reg.add(name, s, f"fdr|{sym}", "주가", "원", f"FDR {sym}", ["yoy"], f"월말 종가 ({grp})")
            n += k
            raw.note("price", name, "ok" if k else "empty", sym)
        except Exception as ex:  # noqa: BLE001
            raw.note("price", name, "fail", f"{sym} {type(ex).__name__}: {ex}")
    return n


# =============================================================================
# 4. 실행 / 저장
# =============================================================================
COLLECTORS = ["parcel", "bulk", "container", "ship_price", "special", "macro", "price"]
RAW_KEEP = ["em|BDI", "em|BCI", "em|BPI", "em|BDTI", "sse|scfi|COMPOSITE", "kobc|kcci_ts|KCCI", "kobc|kcci_ts|KUWI",
            "kobc|kcci_ts|KUEI", "drewry|wci|COMPOSITE", "drewry|wci|SHANGHAI_LA", "kobc|nb_tanker|VLCC_320K"]


def build_transport_indicators(cfg: dict, engine=None, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """cfg: START, END, ENABLE{parcel,bulk,container,ship_price,special,macro,price}, API_FILL{ecos,ship},
    WRITE_RAW_BACK, DRY_RUN, 키, MANUAL_CSV, CACHE_DIR, SHIP_SOURCES, KOBC_BACKFILL, *_SPECS"""
    engine = engine or get_engine(cfg.get("DB_URL"))
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    detail: List[dict] = []
    raw = Raw(engine, cfg, detail)
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    runs = {"parcel": lambda: build_parcel(reg, raw, cfg), "bulk": lambda: build_bulk(reg, raw, cfg),
            "container": lambda: build_container(reg, raw, cfg), "ship_price": lambda: build_ship_price(reg, raw, cfg),
            "special": lambda: build_special(reg, raw, cfg), "macro": lambda: build_macro(reg, raw, cfg),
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
        except Exception as ex:  # noqa: BLE001
            k, st, msg = 0, "fail", f"{type(ex).__name__}: {ex}"
        sec = round(time.time() - t0, 1)
        log.append({"source": src, "status": st, "series": k, "sec": sec, "message": msg})
        if verbose:
            print(f"[{src}] {st} series={k} {sec}s {msg[:200]}")
    # 대시보드용 원 주기 값 (최근 3년)
    rawd = pd.DataFrame(columns=["series_id", "period_end", "value", "name"])
    if raw._ship is not None and len(raw._ship):
        d = raw._ship[raw._ship["series_id"].isin(RAW_KEEP)]
        d = d[d["period_end"] >= pd.Timestamp.today() - pd.DateOffset(years=3)]
        nm = dict(zip(raw._ship_info["series_id"], raw._ship_info["name"])) if raw._ship_info is not None and len(raw._ship_info) else {}
        rawd = d.assign(name=d["series_id"].map(nm).fillna(d["series_id"])).sort_values(["series_id", "period_end"])
    return {"long": reg.long_df(), "meta": reg.meta_df(), "log": pd.DataFrame(log),
            "log_detail": pd.DataFrame(detail, columns=["source", "name", "status", "note"]),
            "choice": pd.DataFrame(columns=["name", "candidate", "picked", "n", "corr", "mape", "scale", "grade"]),
            "raw": rawd.reset_index(drop=True), "manual": manual_status(cfg)}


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
    cfg.setdefault("KOSIS_KEY", pick("KOSIS"))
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
    """수동 입력 항목별로 값이 몇 개, 언제까지 있는지 (노트북·대시보드 점검용)."""
    raw = Raw.__new__(Raw)
    raw.cfg, raw.log, raw._manual = cfg, [], None
    m = raw.manual()
    rows = []
    for ser, name, unit, how, der, star, cat, desc in MANUAL_SPECS:
        g = m[m["series"] == ser]
        rows.append({"범주": cat, "series": ser, "단위": unit, "핵심": "★" if star else "", "값 개수": len(g),
                     "처음": g["period_end"].min().strftime("%Y-%m-%d") if len(g) else "",
                     "마지막": g["period_end"].max().strftime("%Y-%m-%d") if len(g) else "", "설명": desc})
    for _, _, _, _, _, _, _, _, man in SHIP_SPECS:
        if man and man not in [r["series"] for r in rows]:
            g = m[m["series"] == man]
            rows.append({"범주": "컨테이너", "series": man, "단위": "pt" if man == "SCFI" else "USD/FEU", "핵심": "★",
                         "값 개수": len(g), "처음": g["period_end"].min().strftime("%Y-%m-%d") if len(g) else "",
                         "마지막": g["period_end"].max().strftime("%Y-%m-%d") if len(g) else "",
                         "설명": "크롤러 이전 과거값 보충 (상하이 화면은 이번 주·지난주만)"})
    return pd.DataFrame(rows)


def preflight(engine, cfg: dict) -> pd.DataFrame:
    """실행 전 점검 (DB 는 읽기만)."""
    raw = Raw(engine, cfg, [])
    out = []

    def rec(src, check, status, detail=""):
        out.append({"source": src, "check": check, "status": status, "detail": str(detail)[:300]})

    try:
        if raw.has(T_KOSIS_I):
            d = raw.q(f"SELECT c1_name FROM {T_KOSIS_I} WHERE tbl_id = 'DT_1KC2020'")
            names = set(d["c1_name"].map(_norm))
            for name, kws, *_ in KOSIS_SERVICE:
                ok = any(any(_norm(k) in x for x in names) for k in kws)
                rec("kosis", name, "OK" if ok else "WARN", "DT_1KC2020 에 있음" if ok else
                    f"DT_1KC2020 에 '{kws[0]}' 분류 없음 (KOSIS_API 로 서비스업생산지수 다시 받기)")
        else:
            rec("kosis", T_KOSIS_I, "FAIL", "표 없음 -> KOSIS_API_v10 실행")
        if raw.has(T_SHIP):
            d = raw.q(f"SELECT series_id, MAX(period_end) m, COUNT(*) n FROM {T_SHIP} GROUP BY series_id")
            src = d["series_id"].str.split("|").str[0]
            for s, g in d.groupby(src):
                rec("ship", s, "OK", f"시리즈 {len(g)}개, {int(g['n'].sum()):,}행, 최근 {g['m'].max()}")
        else:
            rec("ship", T_SHIP, "WARN", "표 없음 -> 엔진이 처음 실행 때 수집기로 만든다 (과거 KCCI 는 --csv 로)")
        rec("ship", "수집기", "OK" if find_module("shipping_freight_collector_v", _sibling_dirs()) else "FAIL",
            "shipping_freight_collector_v1.py" + (" 있음" if find_module("shipping_freight_collector_v", _sibling_dirs()) else " 없음"))
        p = Path(cfg.get("MANUAL_CSV") or HERE / MANUAL_CSV)
        if p.exists():
            ms = manual_status(cfg)
            filled = ms[ms["값 개수"] > 0]
            rec("manual", MANUAL_CSV, "OK" if len(filled) else "WARN",
                f"{len(filled)}/{len(ms)} 항목 입력됨" + ("" if len(filled) else " (양식만 있음 -> 리포트에서 옮겨 적기)"))
        else:
            rec("manual", MANUAL_CSV, "WARN", "파일 없음")
    except Exception as ex:  # noqa: BLE001
        rec("db", "조회", "FAIL", f"{type(ex).__name__}: {ex}")
    for k, nm in [("ECOS_KEY", "ECOS"), ("KOSIS_KEY", "KOSIS")]:
        rec("keys", nm, "OK" if cfg.get(k) else "WARN", "있음" if cfg.get(k) else "없음 (택배 단가·후판·운임수지 비게 됨)"
            if k == "ECOS_KEY" else "없음 (DB 만 사용)")
    return pd.DataFrame(out)


OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Transport_Industry"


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
    """CSV 6종 (series, meta, snapshot, raw, manual, log) + 공용 저장소 DB (중복 방지)."""
    out_dir = Path(out_dir or default_out_dir())
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = tag or _dt.date.today().strftime("%Y%m%d")
    paths = {k: out_dir / f"{FILE_PREFIX}_{k}_{tag}.csv" for k in ("series", "meta", "snapshot", "raw", "manual", "log")}
    long_df = result["long"].copy()
    long_df["period_end"] = pd.to_datetime(long_df["period_end"]).dt.strftime("%Y-%m-%d")
    long_df[LONG_COLS].to_csv(paths["series"], index=False, encoding="utf-8-sig")
    result["meta"].to_csv(paths["meta"], index=False, encoding="utf-8-sig")
    latest_snapshot(result["long"], result["meta"]).to_csv(paths["snapshot"], index=False, encoding="utf-8-sig")
    result.get("raw", pd.DataFrame()).to_csv(paths["raw"], index=False, encoding="utf-8-sig")
    result.get("manual", pd.DataFrame()).to_csv(paths["manual"], index=False, encoding="utf-8-sig")
    log = pd.concat([result["log"].assign(level="source"), result["log_detail"].assign(level="detail")],
                    ignore_index=True, sort=False)
    log.to_csv(paths["log"], index=False, encoding="utf-8-sig")
    if save_db and engine is not None and len(result["long"]):
        st = _store_module().IndicatorStore(engine)
        st.ensure_tables()
        result["db_report"] = st.save(INDUSTRY, result["long"], result["meta"])
    return paths


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="운송 업종 지표 생성 (DB 우선, API·크롤링 보충, 공용 저장소 저장)")
    ap.add_argument("--start", default="2010-01")
    ap.add_argument("--out", default=None)
    ap.add_argument("--db-url", default=None, help="다른 DB (테스트: sqlite:///test.db)")
    ap.add_argument("--dry-run", action="store_true", help="DB 에 아무것도 쓰지 않음 (CSV 만)")
    ap.add_argument("--no-api", action="store_true", help="API·크롤링 끄기 (DB 에 있는 것만)")
    a = ap.parse_args()
    cfg = {"START": a.start, "DB_URL": a.db_url, "DRY_RUN": a.dry_run}
    if a.no_api:
        cfg["API_FILL"] = {"ecos": False, "ship": False}
        cfg["ENABLE"] = {k: True for k in COLLECTORS if k != "price"}
    load_keys(cfg)
    eng = get_engine(a.db_url)
    res = build_transport_indicators(cfg, eng)
    ps = save_outputs(res, a.out, engine=eng, save_db=not a.dry_run)
    for k, p in ps.items():
        print(f"{k:<10} {p}")
