# -*- coding: utf-8 -*-
"""
shipping_freight_collector_v5.py -- 해운 운임지수·선가 수집기 (v5, 2026-12-19)

v5 변경: SCFI 과거 조회가 실행되지 않던 버그
  - v3·v4 는 SSE_BACKFILL=True 여도 DB 에 SCFI 가 '이미 있으면'(첫 실행 때 받은 최근 2주) 그 뒤만 받았음
    -> DB 의 '첫 날짜'를 보고, 시작일(2012-01-01)보다 늦으면 시작일 ~ DB 첫 날짜 사이를 채움
  - --probe 에 SCFI 날짜 조회 시험 추가 (2020-01-03 을 물어 어떤 날짜가 오는지)

v4 변경 (첫 실행 결과: KDCI·선가는 과거까지 왔는데 KCCI 는 최근 2개월만)
  - 해진공 날짜 파라미터 시험 구간이 2020년 1분기로 고정돼 있어, 2022년 말에 시작한 KCCI 는 시험 응답이 비어
    '파라미터 못 찾음'으로 과거 조회를 건너뛰었음 -> 시험 구간을 화면 첫 날짜의 약 1년 전으로 바꿈
  - SCFI 과거값이 DB 에 없는데 SSE_BACKFILL 이 꺼져 있으면 로그로 안내
  - --backfill 을 다시 켜도 이미 과거가 있는 화면(DB 첫 날짜가 시작일 +120일 이내)은 건너뜀

v3 변경 (상하이 화면 원문 sse_scfi.html 확인)
  - 상하이 표는 머리글 줄이 <th> 가 아닌 <td> 라 v1 은 0개였음. v2 파서로 종합지수 2주 정상 확인
  - 상하이 화면의 '지수 조회(날짜 입력)' 폼으로 SCFI 종합 과거값 받기 (POST date + CSRFToken, 2주 간격)
      cfg['SSE_BACKFILL']=True 또는 --sse-backfill. 기본 시작 2012-01-01, 요청 간격 1.2초
      DB 마지막 값이 3주 넘게 비면 그 사이만 자동으로 채움
    상하이해운거래소 화면 문구: 무단 전재·상업적 이용 금지 -> 내부 분석용으로만 사용
    항로별(미주 서안·동안) 값은 화면에 비어 있음 (유료) -> 수동 입력 유지

v2 변경 (실사이트 --probe 결과 반영)
  - 중고선가 표는 머리글이 두 줄 (선종 / RESALE·5Y·10Y). v1 은 아랫줄만 써서 선종이 겹쳐 사라졌음
    -> 아랫줄 이름이 겹치면 두 줄을 이어 붙임 (CAPE_180K_5Y)
  - 해진공 과거 조회: 폼은 POST, 입력칸 sDay / eDay. 날짜 형식은 화면 기본값에서 읽음 (2026-12-14 / 20261214 / 2026.12.14)
    결과가 여러 쪽이면 page 파라미터로 다음 쪽까지. 분기 단위로 나눠 요청
  - SCFI: 머리글이 표 안에 없거나 'th' 가 첫 줄에 있는 경우, 정규식 예비 파서 (상하이 화면 '上期<br>날짜' / '本期<br>날짜')

지표상회 5.운송 의 무료로 자동 수집 가능한 해운 지표를 한 표에 모은다 (원자료 표, STD-1).

수집원 (모두 무료, 로그인 없음)
  em      동방재부(Eastmoney) 데이터센터 RPT_INDUSTRY_INDEX  -- 발틱 지수 일별 (2006~)
            BDI EMI00107664, BPI EMI00107665, BCI EMI00107666, BSI EMI00107667,
            BDTI(원유 탱커) EMI00107668, BCTI(제품 탱커) EMI00107669
            발틱거래소 원본은 유료. 동방재부가 다시 게시한 값이므로 내부 분석용으로만 쓴다.
  kobc    한국해양진흥공사 해운시황 (주간 HTML 표, 매주 월요일 발표)
            KCCI 종합·13개 항로 (timeseries), KDCI 와 CAPE·PANAMAX·SUPRAMAX·HANDY,
            신조선가 (BULKER sln / TANKER stn), 중고선가 (BULKER slo / TANKER sts)
            기본 화면은 최근 4주 정도만 보여 준다. 날짜 입력칸 이름을 자동으로 찾아 과거를 받는다 (--backfill).
  sse     상하이해운거래소 SCFI·CCFI 종합지수 (주간 HTML, 이번 주·지난주 두 값). 항로별 값은 화면에 없어
            매주 돌려서 쌓는다. 과거값은 수동 입력(증권사 리포트)으로 채운다.
  drewry  Drewry WCI (infogram 공개 차트, 주간): 종합, 상하이-LA(미주 서안 대체), 상하이-로테르담 등
  csv     공공데이터포털 해진공 파일 (2013-06 ~ 2026-06, 연 1회 갱신): 처음 한 번 내려받아 --csv 로 적재
            '한국해양진흥공사_선형 지수 집계 정보' (컨테이너 항로·건화물 선형), '한국해양진흥공사_KDCI 집계자료'

저장 (investar, STD-1)
  gl_shipping_index_info     시리즈 설명표 (PK series_id)
  gl_shipping_index          값 (PK series_id, period_end), freq D/W
  gl_shipping_index_vintage  새로 들어오거나 바뀐 값 이력
  series_id 예: em|BDI, kobc|kcci_ts|KUWI, kobc|nb_tanker|VLCC_320K, sse|scfi|COMPOSITE, drewry|wci|SHANGHAI_LA,
               kobc_csv|LINE|{지수코드}

사용
  python shipping_freight_collector_v1.py                 # 전체 증분 (DB 마지막 날짜 이후 + 겹침)
  python shipping_freight_collector_v1.py --backfill      # 해진공 과거 (날짜 입력칸 자동 탐지)
  python shipping_freight_collector_v1.py --only em,sse   # 일부만
  python shipping_freight_collector_v1.py --probe         # 사이트 구조 점검 (DB 에 쓰지 않음, _probe/ 에 원문 저장)
  python shipping_freight_collector_v1.py --csv a.csv b.csv   # 공공데이터포털 CSV 적재
  python shipping_freight_collector_v1.py --db-url sqlite:///test.db --dry-run

다른 코드에서
  import shipping_freight_collector_v1 as SF
  df = SF.collect(engine, sources=["em", "kobc"], write=True)

Python 3.9. 코드에 이모지 없음. API 키 필요 없음.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import sys
import time
from io import StringIO
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
T_INFO, T_DATA, T_VIN = "gl_shipping_index_info", "gl_shipping_index", "gl_shipping_index_vintage"
REL_TOL = 1e-9
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
SOURCES = ["em", "kobc", "sse", "drewry"]

# =============================================================================
# 0. 수집 대상
# =============================================================================
EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
EM_SPECS = [  # (지표 ID, 코드, 이름, 그룹, 단위)
    ("EMI00107664", "BDI", "Baltic Dry Index", "벌크", "pt"),
    ("EMI00107666", "BCI", "Baltic Capesize Index", "벌크", "pt"),
    ("EMI00107665", "BPI", "Baltic Panamax Index", "벌크", "pt"),
    ("EMI00107667", "BSI", "Baltic Supramax Index", "벌크", "pt"),
    ("EMI00107668", "BDTI", "Baltic Dirty Tanker Index (원유)", "탱커", "pt"),
    ("EMI00107669", "BCTI", "Baltic Clean Tanker Index (제품)", "탱커", "pt"),
]
EM_PROBE_KW = ["BDI", "BCI", "BPI", "BSI", "BHSI", "BDTI", "BCTI", "SCFI", "CCFI", "集装箱", "油轮", "LNG", "LPG",
               "运价", "运费", "航运", "船"]

KOBC_BASE = "https://www.kobc.or.kr/ebz/shippinginfo/"
KOBC_PAGES = [  # (키, 경로, mId, 그룹, 단위, 설명)
    ("kcci_ts", "timeseries/gridList.do", "0304000000", "컨테이너", "pt", "KCCI 종합·항로 (부산발, 주간)"),
    ("kdci", "kdci/gridList.do", "0301000000", "벌크", "pt", "KDCI 건화물선 종합 (주간)"),
    ("cape", "cape/gridList.do", "0301000000", "벌크", "", "KDCI CAPE (항로·용선료)"),
    ("panamax", "panamax/gridList.do", "0301000000", "벌크", "", "KDCI PANAMAX"),
    ("supramax", "supramax/gridList.do", "0301000000", "벌크", "", "KDCI SUPRAMAX"),
    ("handy", "handy/gridList.do", "0301000000", "벌크", "", "KDCI HANDY"),
    ("nb_bulk", "sln/gridList.do", "0401000000", "신조선가", "USD mn", "신조선가 BULKER (주간)"),
    ("nb_tanker", "stn/gridList.do", "0401000000", "신조선가", "USD mn", "신조선가 TANKER (주간)"),
    ("sh_bulk", "slo/gridList.do", "0402000000", "중고선가", "USD mn", "중고선가 BULKER (주간)"),
    ("sh_tanker", "sts/gridList.do", "0402000000", "중고선가", "USD mn", "중고선가 TANKER (주간)"),
]
KOBC_BACKFILL_START = "2013-01-01"
# 날짜 입력칸 이름을 자동으로 못 찾을 때 시험해 볼 이름 쌍 (앞: 시작일, 뒤: 종료일)
KOBC_DATE_PARAM_GUESS = [("startDate", "endDate"), ("srchStartDt", "srchEndDt"), ("srchBgngYmd", "srchEndYmd"),
                         ("bgngYmd", "endYmd"), ("schStartDt", "schEndDt"), ("searchStartDate", "searchEndDate"),
                         ("strtDt", "endDt"), ("fromDate", "toDate"), ("sdate", "edate"), ("stDt", "edDt")]

SSE_URL = "https://www.sse.net.cn/index/singleIndex"
SSE_BACKFILL_START = "2012-01-01"
SSE_BACKFILL_INDEXES = ["scfi"]     # ccfi 도 원하면 cfg['SSE_BACKFILL_INDEXES'] = ['scfi', 'ccfi']
SSE_DELAY_SEC = 1.2
SSE_INDEXES = [("scfi", "SCFI", "상하이 컨테이너 운임지수 (상하이발 현물)"),
               ("ccfi", "CCFI", "중국 컨테이너 운임지수 (중국발 계약+현물)")]
SSE_ROUTE_CODE = [("综合", "COMPOSITE"), ("Comprehensive", "COMPOSITE"), ("美西", "USWC"), ("美东", "USEC"),
                  ("欧洲", "EUROPE"), ("地中海", "MED"), ("波斯湾", "PERSIAN"), ("澳新", "ANZ"), ("东南亚", "SEA"),
                  ("日本关东", "JAPAN_KANTO"), ("日本关西", "JAPAN_KANSAI"), ("韩国", "KOREA"), ("南美", "SAM"),
                  ("西非", "WAF"), ("南非", "SAF"), ("东西非", "EWAF")]

DREWRY_URL = "https://infogram.com/world-container-index-1h17493095xl4zj"
DREWRY_ORDER = ["COMPOSITE", "SHANGHAI_ROTTERDAM", "ROTTERDAM_SHANGHAI", "SHANGHAI_LA", "LA_SHANGHAI",
                "SHANGHAI_GENOA", "NEWYORK_ROTTERDAM", "ROTTERDAM_NEWYORK"]
DREWRY_NAME = {"COMPOSITE": "Drewry WCI 종합", "SHANGHAI_ROTTERDAM": "WCI 상하이-로테르담",
               "ROTTERDAM_SHANGHAI": "WCI 로테르담-상하이", "SHANGHAI_LA": "WCI 상하이-LA (미주 서안)",
               "LA_SHANGHAI": "WCI LA-상하이", "SHANGHAI_GENOA": "WCI 상하이-제노아",
               "NEWYORK_ROTTERDAM": "WCI 뉴욕-로테르담", "ROTTERDAM_NEWYORK": "WCI 로테르담-뉴욕"}

REC_COLS = ["series_id", "period_end", "value"]
INFO_COLS = ["series_id", "source", "code", "name", "grp", "unit", "freq", "url", "description"]


# =============================================================================
# 1. 공통
# =============================================================================
def now_kst() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9))).replace(tzinfo=None, microsecond=0)


class Session:
    """requests 세션 + 재시도 + 사이트별 최소 간격."""

    def __init__(self, log: Callable[[str], None] = print, timeout: int = 30):
        if requests is None:
            raise ImportError("requests 패키지가 필요합니다 (pip install requests)")
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8"})
        self.log = log
        self.timeout = timeout

    def get(self, url: str, params: Optional[dict] = None, headers: Optional[dict] = None, retries: int = 2,
            method: str = "GET", data: Optional[dict] = None):
        last = None
        for k in range(retries + 1):
            try:
                if method == "POST":
                    r = self.s.post(url, data=data or params, headers=headers, timeout=self.timeout)
                else:
                    r = self.s.get(url, params=params, headers=headers, timeout=self.timeout)
                r.raise_for_status()
                time.sleep(0.4)
                return r
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(1.5 * (k + 1))
        raise last  # type: ignore


def _num(x) -> float:
    if x is None:
        return np.nan
    if isinstance(x, (int, float, np.integer, np.floating)):
        return float(x)
    t = str(x).strip().replace(",", "").replace("$", "")
    t = re.sub(r"\(.*?\)", "", t).strip()
    if t in ("", "-", "--", "nan", "None", "N/A"):
        return np.nan
    m = re.match(r"^[+-]?\d+(\.\d+)?$", t)
    return float(t) if m else np.nan


def _code(label: str) -> str:
    """열 이름 -> 코드 (영문·숫자·밑줄). 'VLCC(320K)' -> 'VLCC_320K'."""
    t = re.sub(r"[()\[\]/\s\-.,]+", "_", str(label).strip())
    t = re.sub(r"_+", "_", t).strip("_")
    return t.upper() if re.match(r"^[A-Za-z0-9_]+$", t) else t


def _parse_date(x) -> Optional[pd.Timestamp]:
    t = str(x).strip()
    m = re.search(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})", t)
    if not m:
        return None
    try:
        return pd.Timestamp(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _read_tables(html: str) -> List[pd.DataFrame]:
    for flavor in ("lxml", "bs4"):
        try:
            return pd.read_html(StringIO(html), flavor=flavor)
        except ValueError:          # 표 없음
            return []
        except ImportError:
            continue
    raise ImportError("HTML 표를 읽으려면 lxml 이 필요합니다 (pip install lxml)")


def _flat_cols(df: pd.DataFrame) -> List[str]:
    """여러 줄 머리글이면 마지막 줄(코드)을 쓴다. 마지막 줄 이름이 겹치면 (중고선가: 선종 / 5Y)
    겹치지 않는 윗줄을 앞에 붙인다. 'Unnamed' 칸은 버린다."""
    parts_all = []
    for c in df.columns:
        if isinstance(c, tuple):
            parts = [str(p) for p in c if p is not None and not str(p).startswith("Unnamed") and str(p) != "nan"]
            dedup = []
            for p in parts:
                if not dedup or dedup[-1] != p:
                    dedup.append(p)
            parts_all.append(dedup)
        else:
            parts_all.append([str(c)])
    last = [p[-1] if p else "" for p in parts_all]
    dup = {x for x in last if x and last.count(x) > 1}
    return [("_".join(p) if (p and p[-1] in dup) else (p[-1] if p else "")) for p in parts_all]


# =============================================================================
# 2. 동방재부 (발틱 지수)
# =============================================================================
def em_fetch(sess: Session, em_id: str, since: Optional[str] = None, page_size: int = 500) -> pd.DataFrame:
    flt = f'(INDICATOR_ID="{em_id}")' + (f"(REPORT_DATE>='{since}')" if since else "")
    params = {"reportName": "RPT_INDUSTRY_INDEX", "columns": "REPORT_DATE,INDICATOR_VALUE,INDICATOR_NAME",
              "filter": flt, "pageSize": str(page_size), "pageNumber": "1", "sortColumns": "REPORT_DATE",
              "sortTypes": "1", "source": "WEB", "client": "WEB"}
    hdr = {"Referer": "https://data.eastmoney.com/"}
    rows, page, pages = [], 1, 1
    while page <= pages:
        params["pageNumber"] = str(page)
        js = sess.get(EM_URL, params, headers=hdr).json()
        res = js.get("result")
        if not res:
            if js.get("code") in (9201,) or "无数据" in str(js.get("message", "")):
                break
            if page == 1 and not js.get("success", True):
                raise RuntimeError(f"동방재부 응답 오류: {js.get('code')} {js.get('message')}")
            break
        pages = int(res.get("pages") or 1)
        rows.extend(res.get("data") or [])
        page += 1
    if not rows:
        return pd.DataFrame(columns=["date", "value", "name"])
    df = pd.DataFrame(rows)
    out = pd.DataFrame({"date": pd.to_datetime(df["REPORT_DATE"]).dt.normalize(),
                        "value": pd.to_numeric(df["INDICATOR_VALUE"], errors="coerce"),
                        "name": df.get("INDICATOR_NAME", pd.Series([""] * len(df)))})
    return out.dropna(subset=["value"]).drop_duplicates("date", keep="last").sort_values("date")


def em_probe(sess: Session, max_pages: int = 30) -> pd.DataFrame:
    """동방재부 산업지수 전체에서 해운 관련 이름을 찾는다 (새 지표 코드 확인용)."""
    params = {"reportName": "RPT_INDUSTRY_INDEX", "columns": "ALL", "filter": '(IS_NEWEST="True")',
              "pageSize": "500", "pageNumber": "1", "source": "WEB", "client": "WEB"}
    rows, page, pages = [], 1, 1
    while page <= min(pages, max_pages):
        params["pageNumber"] = str(page)
        js = sess.get(EM_URL, params, headers={"Referer": "https://data.eastmoney.com/"}).json()
        res = js.get("result") or {}
        pages = int(res.get("pages") or 1)
        rows.extend(res.get("data") or [])
        page += 1
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    nm = df["INDICATOR_NAME"].astype(str)
    hit = df[nm.apply(lambda x: any(k.lower() in x.lower() for k in EM_PROBE_KW))]
    return hit[["INDICATOR_ID", "INDICATOR_NAME", "BOARD_NAME", "REPORT_DATE", "INDICATOR_VALUE"]].sort_values("INDICATOR_ID")


def collect_em(sess: Session, last: Dict[str, pd.Timestamp], log, overlap_days: int = 20) -> Tuple[pd.DataFrame, pd.DataFrame]:
    recs, info = [], []
    for em_id, code, name, grp, unit in EM_SPECS:
        sid = f"em|{code}"
        since = None
        if sid in last and pd.notna(last[sid]):
            since = (last[sid] - pd.Timedelta(days=overlap_days)).strftime("%Y-%m-%d")
        try:
            d = em_fetch(sess, em_id, since)
        except Exception as e:  # noqa: BLE001
            log(f"  [em] {code} 실패: {type(e).__name__}: {e}")
            continue
        info.append({"series_id": sid, "source": "em", "code": code, "name": name, "grp": grp, "unit": unit,
                     "freq": "D", "url": f"https://data.eastmoney.com/cjsj/hyzs_list_{em_id}.html",
                     "description": f"동방재부 {em_id} {d['name'].iloc[-1] if len(d) else ''} (발틱거래소 지수 재게시)"})
        if len(d):
            recs.append(pd.DataFrame({"series_id": sid, "period_end": d["date"], "value": d["value"]}))
        log(f"  [em] {code}: {len(d)}행" + (f" ({d['date'].min():%Y-%m-%d}~{d['date'].max():%Y-%m-%d})" if len(d) else "")
            + (f", {since} 부터" if since else ", 전체"))
    return _cat(recs), pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 3. 해진공 (HTML 표)
# =============================================================================
def kobc_url(path: str) -> str:
    return KOBC_BASE + path


def parse_kobc(html: str) -> List[Tuple[str, str, pd.Timestamp, float]]:
    """해진공 표 -> [(코드, 열 이름, 날짜, 값)].
    (가) 첫 열이 날짜인 표 (KCCI 시계열, 신조·중고선가): 열마다 한 시리즈
    (나) 날짜가 머리글에 있는 표 ('Current Index (2026-12-14)'): 코드 열 x 이번 주 값"""
    out: List[Tuple[str, str, pd.Timestamp, float]] = []
    for t in _read_tables(html):
        if t.empty or t.shape[1] < 2:
            continue
        cols = _flat_cols(t)
        t = t.copy()
        t.columns = range(t.shape[1])
        # (가) 날짜 열 찾기
        dcol = None
        for j in range(min(3, t.shape[1])):
            ds = t[j].map(_parse_date)
            if ds.notna().mean() >= 0.6 and ds.notna().sum() >= 1:
                dcol = j
                break
        if dcol is not None:
            ds = t[dcol].map(_parse_date)
            for j in range(t.shape[1]):
                if j == dcol:
                    continue
                lab = cols[j] or f"COL{j}"
                if _parse_date(lab) is not None:
                    continue
                vals = t[j].map(_num)
                if vals.notna().sum() == 0:
                    continue
                code = _code(lab)
                for d, v in zip(ds, vals):
                    if d is not None and pd.notna(v):
                        out.append((code, lab, d, float(v)))
            continue
        # (나) 머리글 날짜
        dated = [(j, _parse_date(c), c.lower()) for j, c in enumerate(cols) if _parse_date(c) is not None]
        if not dated:
            continue
        pref = [x for x in dated if any(k in x[2] for k in ("current", "금주", "이번", "本期"))]
        cur_j, cur_d, _ = (pref or sorted(dated, key=lambda x: x[1]))[-1]
        code_j = None
        for j in range(min(4, t.shape[1])):
            v = t[j].astype(str).str.strip()
            if v.str.match(r"^[A-Z][A-Z0-9_]{1,11}$").mean() >= 0.6:
                code_j = j
                break
        name_j = None
        if code_j is not None and code_j + 1 < t.shape[1] and code_j + 1 != cur_j:
            name_j = code_j + 1
        for i in range(len(t)):
            v = _num(t.iat[i, cur_j])
            if pd.isna(v):
                continue
            if code_j is not None:
                code = str(t.iat[i, code_j]).strip()
            else:
                code = _code(t.iat[i, 0])
            lab = str(t.iat[i, name_j]).strip() if name_j is not None else code
            if code and code != "nan":
                out.append((code, lab, cur_d, float(v)))
    return out


_TEXT_VALUES: Dict[str, str] = {}


def date_format_of(html: str, name: Optional[str] = None) -> Optional[str]:
    """날짜 입력칸 기본값에서 형식을 읽는다."""
    _form_inputs(html)
    vals = [_TEXT_VALUES.get(name, "")] if name else list(_TEXT_VALUES.values())
    for v in vals:
        v = (v or "").strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", v):
            return "%Y-%m-%d"
        if re.match(r"^\d{8}$", v):
            return "%Y%m%d"
        if re.match(r"^\d{4}\.\d{2}\.\d{2}$", v):
            return "%Y.%m.%d"
        if re.match(r"^\d{4}/\d{2}/\d{2}$", v):
            return "%Y/%m/%d"
    return None


def _form_inputs(html: str) -> Tuple[Dict[str, str], List[str], str, str]:
    """페이지의 첫 검색 폼: (hidden 값, 텍스트 입력 이름 순서, action, method)."""
    m = re.search(r"<form\b([^>]*)>(.*?)</form>", html, flags=re.S | re.I)
    body, attrs = (m.group(2), m.group(1)) if m else (html, "")
    action = re.search(r'action\s*=\s*["\']([^"\']*)["\']', attrs, flags=re.I)
    method = re.search(r'method\s*=\s*["\']([^"\']*)["\']', attrs, flags=re.I)
    hidden, texts = {}, []
    _TEXT_VALUES.clear()
    for tag in re.findall(r"<input\b[^>]*>", body, flags=re.I):
        nm = re.search(r'name\s*=\s*["\']([^"\']+)["\']', tag, flags=re.I)
        if not nm:
            continue
        tp = (re.search(r'type\s*=\s*["\']([^"\']+)["\']', tag, flags=re.I) or [None, "text"])[1].lower()
        val = (re.search(r'value\s*=\s*["\']([^"\']*)["\']', tag, flags=re.I) or [None, ""])[1]
        if tp == "hidden":
            hidden[nm.group(1)] = val
        elif tp in ("text", "date", "search"):
            texts.append(nm.group(1))
            _TEXT_VALUES[nm.group(1)] = val
    return hidden, texts, (action.group(1) if action else ""), (method.group(1).upper() if method else "GET")


def kobc_date_params(html: str) -> Optional[Tuple[str, str]]:
    """날짜 입력칸 두 개 (시작, 종료) 의 name 을 추정."""
    _, texts, _, _ = _form_inputs(html)
    datey = [n for n in texts if re.search(r"(date|dt|de|ymd|day|start|end|bgn|strt|from|to)", n, flags=re.I)]
    if len(datey) >= 2:
        st = [n for n in datey if re.search(r"(st|start|bgn|strt|from|beg|sdate)", n, flags=re.I)]
        en = [n for n in datey if re.search(r"(end|ed|to|edate|fns)", n, flags=re.I) and n not in st]
        if st and en:
            return st[0], en[0]
        return datey[0], datey[1]
    return None


def kobc_fetch(sess: Session, path: str, mid: str, start: Optional[str] = None, end: Optional[str] = None,
               params_pair: Optional[Tuple[str, str]] = None, method: str = "GET",
               hidden: Optional[dict] = None, fmt: str = "%Y-%m-%d", page: Optional[int] = None,
               page_key: str = "page") -> str:
    p = dict(hidden or {})
    p["mId"] = mid
    if start and params_pair:
        p[params_pair[0]] = pd.Timestamp(start).strftime(fmt)
        p[params_pair[1]] = pd.Timestamp(end or _dt.date.today()).strftime(fmt)
    if page is not None:
        p[page_key] = str(page)
    r = sess.get(kobc_url(path), params=p, method=method, data=p,
                 headers={"Referer": KOBC_BASE + "main.do"})
    r.encoding = r.apparent_encoding or "utf-8"
    return r.text


def kobc_range(sess: Session, path: str, mid: str, s: pd.Timestamp, e: pd.Timestamp, prm: dict, log, key: str,
               max_pages: int = 20) -> List[Tuple[str, str, pd.Timestamp, float]]:
    """한 구간을 받되, 첫 쪽이 구간 시작까지 내려가지 않으면 page=2,3.. 를 더 받는다."""
    out: List[Tuple[str, str, pd.Timestamp, float]] = []
    seen = set()
    for pg in range(1, max_pages + 1):
        try:
            h = kobc_fetch(sess, path, mid, s, e, prm["pair"], prm["method"], prm["hidden"], prm.get("fmt", "%Y-%m-%d"),
                           page=None if pg == 1 else pg)
        except Exception as ex:  # noqa: BLE001
            log(f"  [kobc] {key} {s:%Y-%m} 실패: {type(ex).__name__}")
            break
        rows = [r for r in parse_kobc(h) if s - pd.Timedelta(days=7) <= r[2] <= e + pd.Timedelta(days=7)]
        new = [r for r in rows if (r[0], r[2]) not in seen]
        if not new:
            break
        out += new
        seen |= {(r[0], r[2]) for r in new}
        if min(r[2] for r in new) <= s + pd.Timedelta(days=8):
            break
    return out


def _kobc_cache(cfg: dict) -> Path:
    return Path(cfg.get("CACHE_DIR") or (HERE / "_cache")) / "kobc_date_params.json"


def kobc_resolve_params(sess: Session, path: str, mid: str, base_html: str, cfg: dict, log) -> Optional[dict]:
    """과거 조회용 파라미터를 찾는다. 성공하면 {'pair':(a,b),'method':..,'hidden':{}} 를 캐시에 저장."""
    cache = _kobc_cache(cfg)
    try:
        known = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    except Exception:  # noqa: BLE001
        known = {}
    if path in known:
        k = known[path]
        return {"pair": tuple(k["pair"]), "method": k["method"], "hidden": k.get("hidden", {}),
                "fmt": k.get("fmt", "%Y-%m-%d")}
    base_rows = parse_kobc(base_html)
    base_min = min((d for _, _, d, _ in base_rows), default=None)
    hidden, _, _, method = _form_inputs(base_html)
    hidden = {k: v for k, v in hidden.items() if not re.search(r"(token|csrf)", k, flags=re.I)}
    guess = tuple(cfg["KOBC_DATE_PARAMS"]) if cfg.get("KOBC_DATE_PARAMS") else kobc_date_params(base_html)
    cands = ([guess] if guess else []) + [g for g in KOBC_DATE_PARAM_GUESS if g != guess]
    fmt0 = date_format_of(base_html, guess[0] if guess else None)
    fmts = ([fmt0] if fmt0 else []) + [f for f in ("%Y-%m-%d", "%Y%m%d", "%Y.%m.%d") if f != fmt0]
    # 시험 구간: 화면 첫 날짜보다 약 1년 앞 (시작이 늦은 지수도 값이 있는 구간)
    ref = base_min if base_min is not None else pd.Timestamp.today()
    test_e = ref - pd.Timedelta(days=300)
    test_s = test_e - pd.Timedelta(days=90)
    for pair in cands[:4]:
        for meth in ([method] + [m for m in ("GET", "POST") if m != method]):
            for fmt in fmts:
                try:
                    html = kobc_fetch(sess, path, mid, test_s, test_e, pair, meth, hidden, fmt)
                except Exception:  # noqa: BLE001
                    continue
                rows = parse_kobc(html)
                ds = [d for _, _, d, _ in rows]
                if ds and min(ds) <= test_e + pd.Timedelta(days=7) and (base_min is None or min(ds) < base_min - pd.Timedelta(days=30)):
                    found = {"pair": list(pair), "method": meth, "hidden": hidden, "fmt": fmt}
                    known[path] = found
                    try:
                        cache.parent.mkdir(parents=True, exist_ok=True)
                        cache.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")
                    except Exception:  # noqa: BLE001
                        pass
                    log(f"  [kobc] {path}: 날짜 파라미터 찾음 {pair} ({meth}, 형식 {fmt})")
                    return found
    log(f"  [kobc] {path}: 과거 조회 파라미터를 찾지 못함 (화면 기본 4주만). --probe 결과의 입력칸 이름을 "
        f"cfg['KOBC_DATE_PARAMS']=('시작칸','종료칸') 로 넣어 주세요")
    return None


def collect_kobc(sess: Session, last: Dict[str, pd.Timestamp], log, backfill: bool = False,
                 cfg: Optional[dict] = None, first: Optional[Dict[str, pd.Timestamp]] = None
                 ) -> Tuple[pd.DataFrame, pd.DataFrame]:
    cfg, first = cfg or {}, first or {}
    recs, info = [], {}
    pages = cfg.get("KOBC_PAGES", KOBC_PAGES)
    for key, path, mid, grp, unit, desc in pages:
        try:
            html = kobc_fetch(sess, path, mid)
        except Exception as e:  # noqa: BLE001
            log(f"  [kobc] {key} 실패: {type(e).__name__}: {e}")
            continue
        rows = parse_kobc(html)
        page_last = [v for k, v in last.items() if k.startswith(f"kobc|{key}|")]
        page_last = max(page_last) if page_last else None
        base_min = min((d for _, _, d, _ in rows), default=None)
        need_from = None
        page_first = [v for k, v in first.items() if k.startswith(f"kobc|{key}|")]
        page_first = min(page_first) if page_first else None
        bf_start = pd.Timestamp(cfg.get("KOBC_BACKFILL_START", KOBC_BACKFILL_START))
        if backfill and page_first is not None and page_first <= bf_start + pd.Timedelta(days=120):
            log(f"  [kobc] {key}: DB 에 {page_first:%Y-%m-%d} 부터 있음 -> 과거 조회 생략")
        elif backfill:
            need_from = bf_start
        elif page_last is not None and base_min is not None and page_last < base_min - pd.Timedelta(days=7):
            need_from = page_last - pd.Timedelta(days=14)      # 몇 주 쉬었으면 빈 구간만
        if need_from is not None and (base_min is None or need_from < base_min):
            prm = kobc_resolve_params(sess, path, mid, html, cfg, log)
            if prm:
                y = need_from
                n_req = 0
                while y <= pd.Timestamp.today():
                    e = min(y + pd.DateOffset(months=3) - pd.Timedelta(days=1), pd.Timestamp.today())
                    rows += kobc_range(sess, path, mid, y, e, prm, log, key)
                    n_req += 1
                    y = e + pd.Timedelta(days=1)
                log(f"  [kobc] {key}: 과거 조회 {n_req}구간 ({need_from:%Y-%m-%d}~)")
        if not rows:
            log(f"  [kobc] {key}: 표를 읽지 못함 (화면 구조 변경 가능 -> --probe)")
            continue
        df = pd.DataFrame(rows, columns=["code", "label", "date", "value"]).drop_duplicates(["code", "date"], keep="last")
        for code, g in df.groupby("code"):
            sid = f"kobc|{key}|{code}"
            info[sid] = {"series_id": sid, "source": "kobc", "code": code, "name": str(g["label"].iloc[-1]),
                         "grp": grp, "unit": unit, "freq": "W", "url": kobc_url(f"{path}?mId={mid}"), "description": desc}
            recs.append(pd.DataFrame({"series_id": sid, "period_end": g["date"].values, "value": g["value"].values}))
        log(f"  [kobc] {key}: 시리즈 {df['code'].nunique()}개, {len(df)}행 ({df['date'].min():%Y-%m-%d}~{df['date'].max():%Y-%m-%d})")
    return _cat(recs), pd.DataFrame(list(info.values()), columns=INFO_COLS)


# =============================================================================
# 4. 상하이해운거래소 SCFI / CCFI
# =============================================================================
def _sse_regex(html: str) -> List[Tuple[str, str, pd.Timestamp, float]]:
    """표를 못 읽을 때: '上期<br>날짜', '本期<br>날짜' 와 각 행의 숫자를 정규식으로."""
    strip = lambda x: re.sub(r"<[^>]+>", " ", x)
    m_prev = re.search(r"上期\s*(?:<[^>]+>\s*)*(\d{4}-\d{2}-\d{2})", html)
    m_cur = re.search(r"本期\s*(?:<[^>]+>\s*)*(\d{4}-\d{2}-\d{2})", html)
    if not (m_prev and m_cur):
        return []
    d_prev, d_cur = pd.Timestamp(m_prev.group(1)), pd.Timestamp(m_cur.group(1))
    out = []
    for tr in re.findall(r"<tr\b.*?</tr>", html, flags=re.S | re.I):
        cells = [strip(c).strip() for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, flags=re.S | re.I)]
        if len(cells) < 5:
            continue
        lab = re.sub(r"\s+", " ", cells[0])
        code = next((c for k, c in SSE_ROUTE_CODE if k in lab), None)
        if code is None:
            continue
        if code in ("USWC", "USEC", "EUROPE", "MED") and "20" in lab and "40" not in lab:
            code += "_20FT"
        nums = cells[3:5] if len(cells) >= 6 else cells[-3:-1]
        for d, v in zip((d_prev, d_cur), (_num(x) for x in nums)):
            if pd.notna(v):
                out.append((code, lab[:80], d, float(v)))
    return out


def parse_sse(html: str) -> List[Tuple[str, str, pd.Timestamp, float]]:
    """[(코드, 항로 이름, 날짜, 값)] -- 이번 주·지난주 두 열. 표 -> 실패하면 정규식."""
    out = []
    try:
        tables = _read_tables(html)
    except ImportError:
        tables = []
    for t in tables:
        cols = _flat_cols(t)
        dated = [(j, _parse_date(c)) for j, c in enumerate(cols) if _parse_date(c) is not None]
        t = t.copy()
        if not dated:     # 머리글이 첫 줄 데이터로 들어간 경우
            for i in range(min(3, len(t))):
                cand = [(j, _parse_date(t.iat[i, j])) for j in range(t.shape[1])]
                cand = [(j, d) for j, d in cand if d is not None]
                if len(cand) >= 2:
                    dated = cand
                    t = t.iloc[i + 1:]
                    break
        if not dated:
            continue
        t.columns = range(t.shape[1])
        for i in range(len(t)):
            lab = str(t.iat[i, 0])
            if lab == "nan":
                continue
            code = next((c for k, c in SSE_ROUTE_CODE if k in lab), None)
            if code is None:
                continue
            if code in ("USWC", "USEC", "EUROPE", "MED") and "20" in lab and "40" not in lab:
                code += "_20FT"
            for j, d in dated:
                v = _num(t.iat[i, j])
                if pd.notna(v):
                    out.append((code, lab.strip()[:80], d, float(v)))
    return out or _sse_regex(html)


def _sse_token(html: str) -> Optional[str]:
    m = re.search(r'name="CSRFToken"\s+value="([^"]+)"', html) or re.search(r'name="_csrf"\s+content="([^"]+)"', html)
    return m.group(1) if m else None


def sse_history(sess: Session, idx: str, start: pd.Timestamp, end: pd.Timestamp, token: str, log,
                delay: float = SSE_DELAY_SEC) -> List[Tuple[str, str, pd.Timestamp, float]]:
    """날짜 조회 폼으로 과거 종합지수. 한 번에 (지난주, 이번 주) 두 값이 나오므로 2주 간격 금요일로 묻는다."""
    out: List[Tuple[str, str, pd.Timestamp, float]] = []
    d = pd.Timestamp(start) + pd.offsets.Week(weekday=4)        # 첫 금요일
    fails, checked = 0, 0
    url = f"{SSE_URL}?indexType={idx}"
    hdr = {"Referer": url, "Origin": "https://www.sse.net.cn"}
    while d <= end:
        got = []
        for q in (d, d - pd.Timedelta(days=1)):                  # 휴일로 목요일 발표인 주 대비
            try:
                r = sess.get(url, method="POST", data={"CSRFToken": token, "date": q.strftime("%Y-%m-%d")}, headers=hdr)
                r.encoding = r.apparent_encoding or "utf-8"
                got = [x for x in parse_sse(r.text) if x[0] == "COMPOSITE"]
                t2 = _sse_token(r.text)
                token = t2 or token
            except Exception:  # noqa: BLE001
                got = []
            time.sleep(max(0.0, delay - 0.4))
            if got:
                break
        checked += 1
        if got and max(x[2] for x in got) > d + pd.Timedelta(days=30):
            log(f"  [sse] {idx}: 날짜 조회가 무시됨 ({d:%Y-%m-%d} 요청에 {max(x[2] for x in got):%Y-%m-%d} 응답) -> 중단")
            return out
        if got:
            out += got
            fails = 0
        else:
            fails += 1
            if fails >= 6:
                log(f"  [sse] {idx}: 연속 {fails}회 응답 없음 ({d:%Y-%m-%d}) -> 중단 (다음 실행 때 이어서)")
                break
        if checked % 50 == 0:
            log(f"  [sse] {idx}: 과거 조회 {d:%Y-%m} 까지 ({len(out)}개)")
        d += pd.Timedelta(days=14)
    return out


def collect_sse(sess: Session, log, last: Optional[Dict[str, pd.Timestamp]] = None,
                backfill: bool = False, cfg: Optional[dict] = None,
                first: Optional[Dict[str, pd.Timestamp]] = None) -> Tuple[pd.DataFrame, pd.DataFrame]:
    cfg, last, first = cfg or {}, last or {}, first or {}
    recs, info = [], {}
    for idx, name, desc in SSE_INDEXES:
        try:
            r = sess.get(SSE_URL, {"indexType": idx}, headers={"Referer": "https://www.sse.net.cn/"})
            r.encoding = r.apparent_encoding or "utf-8"
            rows = parse_sse(r.text)
        except Exception as e:  # noqa: BLE001
            log(f"  [sse] {name} 실패: {type(e).__name__}: {e}")
            continue
        if not rows:
            log(f"  [sse] {name}: 표에서 값을 찾지 못함 (--probe)")
            continue
        # 과거 채우기: 요청한 경우(처음 한 번) 또는 DB 마지막 값과 3주 넘게 벌어진 경우
        sid0 = f"sse|{idx}|COMPOSITE"
        first_now = min(x[2] for x in rows)
        start, upto = None, first_now
        if backfill and idx in cfg.get("SSE_BACKFILL_INDEXES", SSE_BACKFILL_INDEXES):
            start = pd.Timestamp(cfg.get("SSE_BACKFILL_START", SSE_BACKFILL_START))
            f0 = first.get(sid0)
            if f0 is not None and pd.notna(f0) and not cfg.get("SSE_BACKFILL_FORCE"):
                if f0 <= start + pd.Timedelta(days=30):
                    log(f"  [sse] {name}: DB 에 {f0:%Y-%m-%d} 부터 있음 -> 과거 조회 생략 (다시 받기: SSE_BACKFILL_FORCE)")
                    start = None
                else:
                    upto = min(first_now, f0)          # 시작일 ~ DB 첫 날짜 앞까지
                    log(f"  [sse] {name}: DB 첫 날짜 {f0:%Y-%m-%d} -> {start:%Y-%m-%d} 부터 그 앞까지 받음")
        elif sid0 in last and pd.notna(last[sid0]) and last[sid0] < first_now - pd.Timedelta(days=21):
            start = last[sid0] - pd.Timedelta(days=7)
        elif idx in cfg.get("SSE_BACKFILL_INDEXES", SSE_BACKFILL_INDEXES) and sid0 not in last:
            log(f"  [sse] {name}: DB 에 과거값 없음 -> SSE_BACKFILL=True (또는 --sse-backfill) 로 한 번 실행하면 2012년부터 채움")
        tok = _sse_token(r.text)
        if start is not None and start < upto - pd.Timedelta(days=7):
            if tok:
                n0 = len(rows)
                rows += sse_history(sess, idx, start, upto - pd.Timedelta(days=7), tok, log,
                                    float(cfg.get("SSE_DELAY_SEC", SSE_DELAY_SEC)))
                log(f"  [sse] {name}: 과거 {len(rows) - n0}개 ({start:%Y-%m-%d}~)")
            else:
                log(f"  [sse] {name}: 조회 폼의 CSRFToken 을 찾지 못해 과거 조회 생략")
        df = pd.DataFrame(rows, columns=["code", "label", "date", "value"]).drop_duplicates(["code", "date"], keep="last")
        for code, g in df.groupby("code"):
            sid = f"sse|{idx}|{code}"
            info[sid] = {"series_id": sid, "source": "sse", "code": code,
                         "name": f"{name} {'종합' if code == 'COMPOSITE' else code}", "grp": "컨테이너",
                         "unit": "pt" if code == "COMPOSITE" else "USD/FEU 또는 TEU", "freq": "W",
                         "url": f"{SSE_URL}?indexType={idx}", "description": desc}
            recs.append(pd.DataFrame({"series_id": sid, "period_end": g["date"].values, "value": g["value"].values}))
        routes = sorted(set(df["code"]) - {"COMPOSITE"})
        log(f"  [sse] {name}: {df['date'].nunique()}주 x {df['code'].nunique()}개" +
            (f" (항로 {routes})" if routes else " (항로별 값은 화면에 없음 -> 수동 입력)"))
    return _cat(recs), pd.DataFrame(list(info.values()), columns=INFO_COLS)


# =============================================================================
# 5. Drewry WCI (infogram)
# =============================================================================
def _walk_sheets(obj, found: List[list]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "data" and isinstance(v, list) and v and all(isinstance(s, list) for s in v):
                ok = False
                for sh in v:
                    if isinstance(sh, list) and len(sh) > 3 and isinstance(sh[1], list) and sh[1] and \
                            isinstance(sh[1][0], dict) and "value" in sh[1][0]:
                        ok = True
                if ok:
                    found.append(v)
                    continue
            _walk_sheets(v, found)
    elif isinstance(obj, list):
        for x in obj:
            _walk_sheets(x, found)


def parse_drewry(html: str) -> Dict[str, pd.Series]:
    m = re.search(r"window\.infographicData\s*=\s*(\{.*?\});?\s*</script>", html, flags=re.S)
    if not m:
        return {}
    js = json.loads(m.group(1))
    sheets_all: List[list] = []
    _walk_sheets(js, sheets_all)
    out: Dict[str, pd.Series] = {}
    for sheets in sheets_all:
        dated = []
        for sh in sheets:
            pts = {}
            for row in sh[1:]:
                if not isinstance(row, list) or len(row) < 2:
                    continue
                c0 = row[0].get("value") if isinstance(row[0], dict) else row[0]
                c1 = row[1].get("value") if isinstance(row[1], dict) else row[1]
                d = pd.to_datetime(str(c0), format="%d-%b-%y", errors="coerce")
                if pd.isna(d):
                    d = pd.to_datetime(str(c0), errors="coerce")
                v = _num(c1)
                if pd.notna(d) and pd.notna(v):
                    pts[d.normalize()] = v
            if len(pts) >= 10:
                dated.append(pd.Series(pts).sort_index())
        if len(dated) >= 3:
            for i, s in enumerate(dated[:len(DREWRY_ORDER)]):
                out[DREWRY_ORDER[i]] = s
            break
    return out


def collect_drewry(sess: Session, log) -> Tuple[pd.DataFrame, pd.DataFrame]:
    try:
        r = sess.get(DREWRY_URL)
        ser = parse_drewry(r.text)
    except Exception as e:  # noqa: BLE001
        log(f"  [drewry] 실패: {type(e).__name__}: {e}")
        return _cat([]), pd.DataFrame(columns=INFO_COLS)
    recs, info = [], []
    for code, s in ser.items():
        sid = f"drewry|wci|{code}"
        info.append({"series_id": sid, "source": "drewry", "code": code, "name": DREWRY_NAME.get(code, code),
                     "grp": "컨테이너", "unit": "USD/FEU", "freq": "W", "url": DREWRY_URL,
                     "description": "Drewry World Container Index (infogram 공개 차트, 시트 순서로 항로 판정)"})
        recs.append(pd.DataFrame({"series_id": sid, "period_end": s.index, "value": s.values}))
    log(f"  [drewry] WCI {len(ser)}개 항로" + (f", ~{max(s.index.max() for s in ser.values()):%Y-%m-%d}" if ser else
                                         " (차트 구조를 찾지 못함 -> --probe)"))
    return _cat(recs), pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 6. 공공데이터포털 해진공 CSV (과거 백필, 처음 한 번)
# =============================================================================
def load_kobc_csv(path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    path = Path(path)
    d = None
    for enc in ("utf-8-sig", "cp949", "euc-kr"):
        try:
            d = pd.read_csv(path, encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    if d is None:
        raise ValueError(f"{path.name}: 인코딩을 알 수 없음")
    d.columns = [str(c).strip() for c in d.columns]
    recs, info = [], {}
    if "건화물선운임지수값" in d.columns:
        kind, vcol, ncol = "KDCI", "건화물선운임지수값", "지수코드"
    elif "지수평균값" in d.columns:
        kind, vcol, ncol = "LINE", "지수평균값", "지수명"
    else:
        raise ValueError(f"{path.name}: 알 수 없는 형식 (열: {list(d.columns)[:8]})")
    d["date"] = pd.to_datetime(d["지수입력일자"].astype(str).str.replace(r"[^0-9-]", "", regex=True), errors="coerce")
    d["value"] = pd.to_numeric(d[vcol].astype(str).str.replace(",", ""), errors="coerce")
    d = d.dropna(subset=["date", "value"])
    for code, g in d.groupby("지수코드"):
        g = g.groupby("date")["value"].mean()
        sid = f"kobc_csv|{kind}|{_code(code)}"
        nm = str(d.loc[d["지수코드"] == code, ncol].iloc[-1])
        up = str(d.loc[d["지수코드"] == code, "상위지수명"].iloc[-1]) if "상위지수명" in d.columns else ""
        route = str(d.loc[d["지수코드"] == code, "운송구간"].iloc[-1]) if "운송구간" in d.columns else ""
        info[sid] = {"series_id": sid, "source": "kobc_csv", "code": str(code), "name": nm,
                     "grp": "벌크" if kind == "KDCI" or "건화물" in up or up.upper() in ("CAPE", "PANAMAX", "SUPRAMAX", "HANDY")
                     else "컨테이너", "unit": "", "freq": "W", "url": "https://www.data.go.kr (해진공 파일데이터)",
                     "description": f"{path.name} | 상위 {up} | 구간 {route}"[:300]}
        recs.append(pd.DataFrame({"series_id": sid, "period_end": g.index, "value": g.values}))
    return _cat(recs), pd.DataFrame(list(info.values()), columns=INFO_COLS)


# =============================================================================
# 7. DB (STD-1)
# =============================================================================
def ddl(dialect: str) -> List[str]:
    my = dialect == "mysql"
    o = " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci" if my else ""
    upd = "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP" if my else \
        "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
    auto = "BIGINT NOT NULL AUTO_INCREMENT" if my else "INTEGER"
    out = [f"""CREATE TABLE IF NOT EXISTS {T_INFO} (
    series_id          VARCHAR(120) NOT NULL,
    source             VARCHAR(20)  NOT NULL,
    code               VARCHAR(80)  NULL,
    name               VARCHAR(150) NULL,
    grp                VARCHAR(40)  NULL,
    unit               VARCHAR(40)  NULL,
    freq               CHAR(1)      NOT NULL DEFAULT 'W',
    url                VARCHAR(300) NULL,
    description        VARCHAR(300) NULL,
    first_collected_at DATETIME     NOT NULL,
    last_collected_at  DATETIME     NOT NULL,
    created_at         TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         {upd},
    PRIMARY KEY (series_id)
){o}""", f"""CREATE TABLE IF NOT EXISTS {T_DATA} (
    series_id          VARCHAR(120) NOT NULL,
    period_end         DATE         NOT NULL,
    freq               CHAR(1)      NOT NULL DEFAULT 'W',
    value              DOUBLE       NULL,
    first_collected_at DATETIME     NOT NULL,
    last_collected_at  DATETIME     NOT NULL,
    created_at         TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         {upd},
    PRIMARY KEY (series_id, period_end)
){o}""", f"""CREATE TABLE IF NOT EXISTS {T_VIN} (
    id           {auto},
    series_id    VARCHAR(120) NOT NULL,
    period_end   DATE         NOT NULL,
    value        DOUBLE       NULL,
    change_type  VARCHAR(10)  NOT NULL,
    collected_at DATETIME     NOT NULL,
    PRIMARY KEY (id)
){o}"""]
    if my:
        out.append(f"CREATE INDEX idx_{T_DATA}_pe ON {T_DATA} (period_end)")
        out.append(f"CREATE INDEX idx_{T_VIN}_sid ON {T_VIN} (series_id, period_end, collected_at)")
    return out


def _dialect(engine) -> str:
    return "mysql" if engine.dialect.name in ("mysql", "mariadb") else engine.dialect.name


def ensure_tables(engine) -> None:
    from sqlalchemy import inspect, text
    have = set(inspect(engine).get_table_names())
    with engine.begin() as cx:
        for s in ddl(_dialect(engine)):
            if s.startswith("CREATE INDEX"):
                if T_DATA in have and T_VIN in have:
                    continue
                try:
                    cx.execute(text(s))
                except Exception:  # noqa: BLE001  (이미 있음)
                    pass
            else:
                cx.execute(text(s))


def first_dates(engine) -> Dict[str, pd.Timestamp]:
    from sqlalchemy import inspect, text
    if engine is None or T_DATA not in inspect(engine).get_table_names():
        return {}
    with engine.connect() as cx:
        d = pd.read_sql(text(f"SELECT series_id, MIN(period_end) AS m FROM {T_DATA} GROUP BY series_id"), cx)
    return {r.series_id: pd.Timestamp(r.m) for r in d.itertuples()}


def last_dates(engine) -> Dict[str, pd.Timestamp]:
    from sqlalchemy import inspect, text
    if engine is None or T_DATA not in inspect(engine).get_table_names():
        return {}
    with engine.connect() as cx:
        d = pd.read_sql(text(f"SELECT series_id, MAX(period_end) AS m FROM {T_DATA} GROUP BY series_id"), cx)
    return {r.series_id: pd.Timestamp(r.m) for r in d.itertuples()}


def save(engine, recs: pd.DataFrame, info: pd.DataFrame, log=print) -> pd.DataFrame:
    """새 (시리즈, 날짜)만 INSERT, 바뀐 값만 UPDATE + vintage. 같은 값은 쓰지 않음."""
    from sqlalchemy import text
    ensure_tables(engine)
    ts = now_kst()
    if recs.empty:
        return pd.DataFrame(columns=["series_id", "new", "revised", "same"])
    recs = recs.copy()
    recs["period_end"] = pd.to_datetime(recs["period_end"]).dt.normalize()
    recs = recs.dropna(subset=["value"]).drop_duplicates(["series_id", "period_end"], keep="last")
    fq = dict(zip(info["series_id"], info["freq"]))
    sids = sorted(recs["series_id"].unique())
    olds = []
    with engine.connect() as cx:
        for i in range(0, len(sids), 200):
            part = sids[i:i + 200]
            ph = ", ".join(f":s{k}" for k in range(len(part)))
            olds.append(pd.read_sql(text(f"SELECT series_id, period_end, value FROM {T_DATA} WHERE series_id IN ({ph})"),
                                    cx, params={f"s{k}": v for k, v in enumerate(part)}))
        known = set(pd.read_sql(text(f"SELECT series_id FROM {T_INFO}"), cx)["series_id"])
    old = pd.concat(olds, ignore_index=True) if olds else pd.DataFrame(columns=["series_id", "period_end", "value"])
    old["period_end"] = pd.to_datetime(old["period_end"])
    m = recs.merge(old.rename(columns={"value": "old"}), on=["series_id", "period_end"], how="left", indicator=True)
    m["is_new"] = m["_merge"] == "left_only"
    m["is_rev"] = (~m["is_new"]) & ((m["value"] - m["old"]).abs() > REL_TOL * np.maximum(1.0, m["old"].abs().fillna(0)))
    new_rows, rev_rows = m[m["is_new"]], m[m["is_rev"]]
    with engine.begin() as cx:
        for r in info.drop_duplicates("series_id").itertuples(index=False):
            p = {"k": r.series_id, "s": r.source, "c": str(r.code)[:80], "n": str(r.name)[:150], "g": r.grp,
                 "u": r.unit, "f": r.freq, "url": str(r.url)[:300], "d": str(r.description)[:300], "t": ts}
            if r.series_id in known:
                cx.execute(text(f"UPDATE {T_INFO} SET name=:n, last_collected_at=:t WHERE series_id=:k"), p)
            else:
                cx.execute(text(f"""INSERT INTO {T_INFO} (series_id, source, code, name, grp, unit, freq, url, description,
                    first_collected_at, last_collected_at) VALUES (:k, :s, :c, :n, :g, :u, :f, :url, :d, :t, :t)"""), p)
        if len(new_rows):
            p = [{"k": r.series_id, "p": r.period_end.date(), "f": fq.get(r.series_id, "W"), "v": float(r.value), "t": ts}
                 for r in new_rows.itertuples(index=False)]
            cx.execute(text(f"""INSERT INTO {T_DATA} (series_id, period_end, freq, value, first_collected_at, last_collected_at)
                                VALUES (:k, :p, :f, :v, :t, :t)"""), p)
            cx.execute(text(f"""INSERT INTO {T_VIN} (series_id, period_end, value, change_type, collected_at)
                                VALUES (:k, :p, :v, 'new', :t)"""), p)
        if len(rev_rows):
            p = [{"k": r.series_id, "p": r.period_end.date(), "v": float(r.value), "t": ts}
                 for r in rev_rows.itertuples(index=False)]
            cx.execute(text(f"UPDATE {T_DATA} SET value=:v, last_collected_at=:t WHERE series_id=:k AND period_end=:p"), p)
            cx.execute(text(f"""INSERT INTO {T_VIN} (series_id, period_end, value, change_type, collected_at)
                                VALUES (:k, :p, :v, 'revised', :t)"""), p)
    rep = m.groupby("series_id").agg(new=("is_new", "sum"), revised=("is_rev", "sum"), rows=("value", "size"))
    rep["same"] = rep["rows"] - rep["new"] - rep["revised"]
    log(f"  [DB] 시리즈 {len(rep)}개 | 새 값 {int(rep['new'].sum()):,} | 수정 {int(rep['revised'].sum()):,} "
        f"| 같은 값(쓰기 생략) {int(rep['same'].sum()):,}")
    return rep.reset_index()


def load(engine, series_prefix: Optional[str] = None) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """DB 에서 (값 long, 설명표) 읽기."""
    from sqlalchemy import inspect, text
    if engine is None or T_DATA not in inspect(engine).get_table_names():
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    w = " WHERE series_id LIKE :p" if series_prefix else ""
    with engine.connect() as cx:
        d = pd.read_sql(text(f"SELECT series_id, period_end, value FROM {T_DATA}{w}"), cx,
                        params={"p": series_prefix + "%"} if series_prefix else {})
        i = pd.read_sql(text(f"SELECT {', '.join(INFO_COLS)} FROM {T_INFO}"), cx)
    d["period_end"] = pd.to_datetime(d["period_end"])
    return d, i


def _cat(frames: List[pd.DataFrame]) -> pd.DataFrame:
    frames = [f for f in frames if f is not None and len(f)]
    if not frames:
        return pd.DataFrame(columns=REC_COLS)
    d = pd.concat(frames, ignore_index=True)
    d["period_end"] = pd.to_datetime(d["period_end"]).dt.normalize()
    return d


# =============================================================================
# 8. 실행
# =============================================================================
def collect(engine=None, sources: Optional[Sequence[str]] = None, write: bool = True, backfill: bool = False,
            log: Callable[[str], None] = print, cfg: Optional[dict] = None) -> pd.DataFrame:
    """수집 + (write=True 이고 engine 이 있으면) 저장. 반환: 받은 값 long (series_id, period_end, value) + info 는 .attrs['info']."""
    cfg = cfg or {}
    sources = list(sources or SOURCES)
    sess = Session(log)
    last = last_dates(engine) if engine is not None else {}
    parts, infos, status = [], [], {}
    for src in sources:
        t0 = time.time()
        try:
            if src == "em":
                r, i = collect_em(sess, last, log)
            elif src == "kobc":
                r, i = collect_kobc(sess, last, log, backfill=backfill, cfg=cfg,
                                    first=first_dates(engine) if (backfill and engine is not None) else None)
            elif src == "sse":
                sse_bf = bool(cfg.get("SSE_BACKFILL", False))
                r, i = collect_sse(sess, log, last, backfill=sse_bf, cfg=cfg,
                                   first=first_dates(engine) if (sse_bf and engine is not None) else None)
            elif src == "drewry":
                r, i = collect_drewry(sess, log)
            else:
                log(f"  알 수 없는 수집원 {src}")
                continue
            parts.append(r)
            infos.append(i)
            status[src] = {"status": "ok" if len(r) else "empty", "rows": len(r), "series": r["series_id"].nunique()
                           if len(r) else 0, "sec": round(time.time() - t0, 1)}
        except Exception as e:  # noqa: BLE001
            status[src] = {"status": "fail", "rows": 0, "series": 0, "sec": round(time.time() - t0, 1),
                           "message": f"{type(e).__name__}: {e}"}
            log(f"  [{src}] 실패: {type(e).__name__}: {e}")
    recs = _cat(parts)
    info = pd.concat([i for i in infos if len(i)], ignore_index=True) if any(len(i) for i in infos) else \
        pd.DataFrame(columns=INFO_COLS)
    if write and engine is not None and len(recs):
        save(engine, recs, info, log)
    recs.attrs["info"] = info
    recs.attrs["status"] = status
    return recs


def probe(out_dir: Optional[Path] = None, log=print) -> None:
    """사이트 구조 점검: 원문 HTML 을 저장하고 읽은 결과·입력칸 이름을 보여 준다 (DB 에 쓰지 않음)."""
    out_dir = Path(out_dir or HERE / "_probe")
    log(f"수집기 {Path(__file__).name}")
    out_dir.mkdir(parents=True, exist_ok=True)
    sess = Session(log)
    log("[em] 동방재부 해운 관련 지표 목록")
    try:
        hit = em_probe(sess)
        log(hit.to_string(index=False) if len(hit) else "  없음")
        hit.to_csv(out_dir / "em_shipping_list.csv", index=False, encoding="utf-8-sig")
    except Exception as e:  # noqa: BLE001
        log(f"  실패: {type(e).__name__}: {e}")
    for key, path, mid, *_ in KOBC_PAGES:
        try:
            html = kobc_fetch(sess, path, mid)
            (out_dir / f"kobc_{key}.html").write_text(html, encoding="utf-8")
            rows = parse_kobc(html)
            hidden, texts, action, method = _form_inputs(html)
            log(f"[kobc] {key}: 값 {len(rows)}개, 코드 {sorted(set(r[0] for r in rows))[:14]}")
            log(f"        폼 {method} action='{action}' 입력칸={texts} hidden={list(hidden)[:8]} 추정 날짜칸={kobc_date_params(html)}")
        except Exception as e:  # noqa: BLE001
            log(f"[kobc] {key} 실패: {type(e).__name__}: {e}")
    for idx, name, _ in SSE_INDEXES:
        try:
            r = sess.get(SSE_URL, {"indexType": idx})
            r.encoding = r.apparent_encoding or "utf-8"
            (out_dir / f"sse_{idx}.html").write_text(r.text, encoding="utf-8")
            rows = parse_sse(r.text)
            log(f"[sse] {name}: {len(rows)}개 {[(a, d.strftime('%Y-%m-%d'), v) for a, _, d, v in rows[:6]]}")
            tok = _sse_token(r.text)
            if rows and tok and idx == "scfi":
                q = pd.Timestamp("2020-01-03")
                r2 = sess.get(f"{SSE_URL}?indexType={idx}", method="POST",
                              data={"CSRFToken": tok, "date": q.strftime("%Y-%m-%d")},
                              headers={"Referer": f"{SSE_URL}?indexType={idx}", "Origin": "https://www.sse.net.cn"})
                r2.encoding = r2.apparent_encoding or "utf-8"
                (out_dir / f"sse_{idx}_query_20200103.html").write_text(r2.text, encoding="utf-8")
                got = parse_sse(r2.text)
                log(f"        날짜 조회 시험 (2020-01-03 요청): 응답 {r2.status_code}, "
                    f"{[(a, d.strftime('%Y-%m-%d'), v) for a, _, d, v in got[:2]] or '값 없음'}")
            if not rows:
                i = r.text.find("综合")
                log(f"        HTML 길이 {len(r.text)}, '综合' 위치 {i}, 표 {r.text.lower().count('<table')}개, "
                    f"'本期' {'있음' if '本期' in r.text else '없음'} -> 화면이 스크립트로 그려지는 듯 (html 공유)")
        except Exception as e:  # noqa: BLE001
            log(f"[sse] {name} 실패: {type(e).__name__}: {e}")
    try:
        r = sess.get(DREWRY_URL)
        (out_dir / "drewry_wci.html").write_text(r.text, encoding="utf-8")
        ser = parse_drewry(r.text)
        log(f"[drewry] {[(k, len(v), v.index.max().strftime('%Y-%m-%d')) for k, v in ser.items()]}")
    except Exception as e:  # noqa: BLE001
        log(f"[drewry] 실패: {type(e).__name__}: {e}")
    log(f"\n원문 저장: {out_dir}  (값이 0개인 수집원은 이 폴더의 html 을 공유해 주세요)")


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


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="해운 운임지수·선가 수집 v5 (동방재부·해진공·상하이·Drewry)")
    ap.add_argument("--only", default=None, help="em,kobc,sse,drewry 중 쉼표로")
    ap.add_argument("--backfill", action="store_true", help="해진공 과거 (2013~) 까지")
    ap.add_argument("--probe", action="store_true", help="사이트 구조 점검 (DB 에 쓰지 않음)")
    ap.add_argument("--sse-backfill", action="store_true", help="SCFI 종합 과거값 (2012~, 약 10분)")
    ap.add_argument("--csv", nargs="*", default=None, help="공공데이터포털 해진공 CSV 파일 적재")
    ap.add_argument("--db-url", default=None)
    ap.add_argument("--dry-run", action="store_true", help="DB 에 쓰지 않음")
    a = ap.parse_args()
    if a.probe:
        probe()
        sys.exit(0)
    eng = None if (a.dry_run and not a.db_url) else get_engine(a.db_url)
    if a.csv:
        for f in a.csv:
            r, i = load_kobc_csv(f)
            print(f"{Path(f).name}: 시리즈 {r['series_id'].nunique()}개, {len(r):,}행")
            if eng is not None and not a.dry_run:
                save(eng, r, i)
        sys.exit(0)
    df = collect(eng, a.only.split(",") if a.only else None, write=not a.dry_run, backfill=a.backfill,
                 cfg={"SSE_BACKFILL": a.sse_backfill})
    print(pd.DataFrame(df.attrs.get("status", {})).T.to_string())
