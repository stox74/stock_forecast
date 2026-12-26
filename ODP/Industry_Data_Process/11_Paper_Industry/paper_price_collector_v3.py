# -*- coding: utf-8 -*-
"""
paper_price_collector_v3.py -- 골판지·제지 가격 원자료 수집기 (v3, 2026-12-26)

v3: 폐지 가격을 공공데이터포털 OpenAPI '한국환경공단_재활용가능자원 가격조사 정보 조회 서비스' (15156640,
    https://apis.data.go.kr/B552584/reutilMrktPrcExmn/getlist, 개발계정 자동승인) 에서 먼저 받음.
    응답: exmnYmd(조사일자), stdgCd·stdgNm(권역), itemNm(품목), mrktPrc(원/kg). 26개 품목 모두 저장
    (폐지 골판지·신문지 + 철스크랩·폐플라스틱 등. 철스크랩은 철강 지표에도 쓸 수 있음). 전국 값도 따로 저장.
    처음 한 번은 전체를 받고, 다음부터는 totalCount 가 늘었을 때만 다시 받음 (_cache/recycle_rest.json).
    안 되면 예전 파일데이터 odcloud(3076421, 별도 활용신청) -> _recycle_files 폴더 순서.
    중국 선물: 동방재부(Eastmoney) 연결이 끊기면 http 주소로 한 번 더, 그래도 안 되면 시나(Sina) 선물 일봉 (SP0·OP0).

v2: odcloud 401(인증 실패)이면 달마다 다시 부르지 않고 한 번만 알린 뒤 멈춤 (원인·조치 안내),
    Encoding 키(%2B 등)를 Decoding 키로 풀어 씀, serviceKey 가 안 되면 Authorization: Infuser 헤더로 한 번 더,
    4xx 는 재시도하지 않음, KEYS['ODPD_RECYCLE'] (이 데이터만 다른 키를 쓸 때), --check-key, 노트북용 check_recycle_key()

지표상회 12.골판지제지 중 관세청·통계청(KOSIS)·ECOS 가 아닌 원자료를 DB 에 넣는다.
관세청 수출입 단가·물량, KOSIS, ECOS, FRED 는 엔진(paper_indicator_builder)이 기존 DB 를 먼저 읽고 빈 곳만 API 로 채운다.

수집원
  recycle   한국환경공단 재활용가능자원 가격조사 (공공데이터포털 파일데이터 3076421, 매월 10일 가격, 원/kg)
            폐지 신문지·골판지 x 8개 권역(수도권, 강원, 충북, 충남, 전북, 전남, 경북, 경남). 지표상회 '폐지_전국평균' 의 출처
            공공데이터포털이 파일을 OpenAPI(api.odcloud.kr)로 바꿔 주며, 월마다 따로 등록된 파일(2011~)의 주소 목록을
            infuser.odcloud.kr 문서(JSON)에서 읽어 한 달씩 받는다. 키 = 공공데이터포털 일반 인증키 (DATA/KEYS.py 의 ODPD,
            이 데이터에 '활용신청' 필요). 키가 없거나 막히면 공공데이터포털에서 받은 CSV·XLSX 를 _recycle_files 폴더에 두면 읽음
  fut       동방재부(Eastmoney) 선물 일봉: 상하이선물거래소 표백 침엽수 펄프(纸浆 SP, 2018-11~), 오프셋 인쇄용지(胶版纸 OP, 2025~)
            (위안/톤, 주연속). 지표상회 '펄프' 대용 후보와 인쇄용지 참고
  jipyo     지표상회 업종지표 엑셀 '12-1.골판지제지데이터' 시트 (2010-01~2022-03) -> 엔진이 대용 가격을 맞출 때 씀

저장 (investar, STD-1)
  gl_paper_price_info / gl_paper_price / gl_paper_price_vintage
  series_id 예: recycle|골판지|평균, recycle|골판지|수도권, recycle|신문지|평균, fut|SP, fut|OP, jipyo|원지

사용
  python paper_price_collector_v3.py                        # recycle + fut 증분
  python paper_price_collector_v3.py --only recycle
  python paper_price_collector_v3.py --import 배포3_업종지표_길잡이데이터서비스22년5월호.xlsx
  python paper_price_collector_v3.py --check-key            # 폐지 API 키만 점검 (파일 1개)
  python paper_price_collector_v3.py --probe                # 사이트 구조 점검 (DB 에 쓰지 않음, _probe/ 에 원문 저장)
  python paper_price_collector_v3.py --db-url sqlite:///test.db --dry-run

Python 3.9. 코드에 이모지 없음. 키는 DATA/KEYS.py 의 KEYS (코드에 키 없음).
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import unquote
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
T_INFO, T_DATA, T_VIN = "gl_paper_price_info", "gl_paper_price", "gl_paper_price_vintage"
REL_TOL = 1e-9
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
SOURCES = ["recycle", "fut"]
REC_COLS = ["series_id", "period_end", "value"]
INFO_COLS = ["series_id", "source", "code", "name", "grp", "unit", "freq", "url", "description"]

# =============================================================================
# 0. 수집 대상
# =============================================================================
RECYCLE_NS = "3076421/v1"
RECYCLE_OAS = "https://infuser.odcloud.kr/oas/docs?namespace={ns}"
RECYCLE_API = "https://api.odcloud.kr/api"
RECYCLE_DIR = "_recycle_files"
RECYCLE_REST = "https://apis.data.go.kr/B552584/reutilMrktPrcExmn/getlist"   # 15156640 (OpenAPI)
RECYCLE_REST_PAGE = 100   # 한 페이지 최대 100
RECYCLE_ITEMS = [("골판지", ["골판지"]), ("신문지", ["신문"])]
REGIONS = ["수도권", "강원", "충북", "충남", "전북", "전남", "경북", "경남"]
FUT_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
FUT_URLS = [FUT_URL, "http://push2his.eastmoney.com/api/qt/stock/kline/get"]
SINA_URL = "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_{sym}=/InnerFuturesNewService.getDailyKLine"
SINA_SYM = {"SP": "SP0", "OP": "OP0"}   # 시나 선물 연속 (동방재부가 안 될 때)
FUT_SPECS = [  # (코드, secid 후보, 이름, 거래소)
    ("SP", ["113.spm", "113.SPM"], "중국 표백 침엽수 펄프 선물 (SHFE 纸浆 주연속)", "SHFE"),
    ("OP", ["113.opm", "113.OPM"], "중국 오프셋 인쇄용지 선물 (SHFE 胶版纸 주연속)", "SHFE"),
]
FUT_START = "20180101"
JIPYO_SHEET = "12-1.골판지제지데이터"


# =============================================================================
# 1. 공통
# =============================================================================
class Session:
    """requests 세션 + 재시도."""

    def __init__(self, log: Callable[[str], None] = print, timeout: int = 30):
        if requests is None:
            raise ImportError("requests 패키지가 필요합니다 (pip install requests)")
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8"})
        self.log = log
        self.timeout = timeout

    def get(self, url: str, params: Optional[dict] = None, headers: Optional[dict] = None, retries: int = 2,
            ok404: bool = False, pause: float = 0.4):
        last = None
        for k in range(retries + 1):
            try:
                r = self.s.get(url, params=params, headers=headers, timeout=self.timeout)
                if ok404 and r.status_code in (404, 410):
                    return r
                if 400 <= r.status_code < 500 and r.status_code != 429:
                    r.raise_for_status()   # 인증·주소 오류는 다시 해도 같음 -> 바로 올림
                r.raise_for_status()
                time.sleep(pause)
                return r
            except Exception as e:  # noqa: BLE001
                last = e
                code = getattr(getattr(e, "response", None), "status_code", None)
                if code is not None and 400 <= code < 500 and code != 429:
                    break
                time.sleep(1.5 * (k + 1))
        raise last  # type: ignore


def now_kst() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9))).replace(tzinfo=None, microsecond=0)


def _month_end(ts) -> pd.Timestamp:
    return (pd.Timestamp(ts) + pd.offsets.MonthEnd(0)).normalize()


def _num(x) -> float:
    if x is None:
        return np.nan
    if isinstance(x, (int, float, np.integer, np.floating)):
        return float(x)
    t = str(x).strip().replace(",", "").replace("$", "")
    t = re.sub(r"\(.*?\)", "", t).strip()
    if t in ("", "-", "--", "nan", "None", "N/A"):
        return np.nan
    return float(t) if re.match(r"^[+-]?\d+(\.\d+)?$", t) else np.nan


KR_NUM = r"(\d+\s*만\s*\d{1,3}(?:,\d{3})*|\d+\s*만|\d{1,3}(?:,\d{3})+|\d+)"


def kr_num(t: str) -> float:
    """'6만 1,008' -> 61008, '1만' -> 10000, '2,500' -> 2500."""
    t = str(t).strip().replace(" ", "")
    m = re.match(r"^(\d+)만(\d{1,3}(?:,\d{3})*)?$", t)
    if m:
        return float(int(m.group(1)) * 10000 + (int(m.group(2).replace(",", "")) if m.group(2) else 0))
    t = t.replace(",", "")
    return float(t) if t.isdigit() else np.nan


def _text(html: str) -> str:
    """HTML -> 줄 단위 텍스트."""
    h = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", html)
    h = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</div>|</h\d>|</tr>", "\n", h)
    h = re.sub(r"<[^>]+>", " ", h)
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&#39;", "'"), ("&quot;", '"'),
                 ("&middot;", "·"), ("&#8211;", "-"), ("&lsquo;", "'"), ("&rsquo;", "'"), ("&ldquo;", '"'),
                 ("&rdquo;", '"')):
        h = h.replace(a, b)
    h = re.sub(r"[ \t\r\f\v]+", " ", h)
    return re.sub(r"\n\s*\n+", "\n", h).strip()


def _cache_path(cfg: dict, name: str) -> Path:
    p = Path(cfg.get("CACHE_DIR") or (HERE / "_cache")) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:  # noqa: BLE001
        return {}


def _write_json(p: Path, obj) -> None:
    try:
        p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _cat(frames: List[pd.DataFrame]) -> pd.DataFrame:
    frames = [f for f in frames if f is not None and len(f)]
    if not frames:
        return pd.DataFrame(columns=REC_COLS)
    d = pd.concat(frames, ignore_index=True)
    d["period_end"] = pd.to_datetime(d["period_end"]).dt.normalize()
    return d



def load_key_src(cfg: Optional[dict] = None) -> Tuple[Optional[str], str]:
    """(키, 어디서 읽었는지). cfg['ODPD_KEY'] > KEYS['ODPD_RECYCLE'] > KEYS['ODPD'] > KEYS['DATA_GO_KR'] > KEYS['CUSTOMS'].
    키 값은 화면에 찍지 않음. Encoding 키(%2B 등)는 Decoding 키로 풀어서 씀 (requests 가 다시 인코딩하므로)."""
    cfg = cfg or {}
    if cfg.get("ODPD_KEY"):
        return unquote(str(cfg["ODPD_KEY"]).strip()), "cfg['ODPD_KEY']"
    setup_universal_paths()
    for mod in ("DATA.KEYS", "KEYS"):
        try:
            K = __import__(mod, fromlist=["KEYS"]).KEYS
            for k in ("ODPD_RECYCLE", "ODPD", "DATA_GO_KR", "CUSTOMS"):
                if K.get(k):
                    return unquote(str(K[k]).strip()), f"KEYS['{k}']"
        except Exception:  # noqa: BLE001
            continue
    return None, ""


def load_key(cfg: Optional[dict] = None) -> Optional[str]:
    """공공데이터포털 일반 인증키 (코드에 키를 적지 않음)."""
    return load_key_src(cfg)[0]


RECYCLE_401_HELP = (
    "odcloud 401 = 이 인증키로 '재활용가능자원 가격조사'(3076421) 활용신청이 안 되어 있거나 아직 반영 전.\n"
    "      1) data.go.kr > '한국환경공단_재활용가능자원 가격조사' (파일데이터 3076421) > [활용신청] (자동승인)\n"
    "      2) 마이페이지 > 데이터활용 > 인증키 의 '일반 인증키(Decoding)' 를 DATA/KEYS.py 의 KEYS['ODPD'] 에 "
    "(관세청과 다른 키를 쓰면 KEYS['ODPD_RECYCLE'])\n"
    "      3) 승인 직후에는 반영까지 시간이 걸릴 수 있음 -> 잠시 뒤 다시 실행\n"
    "      4) 급하면: 같은 화면에서 월별 CSV 를 받아 _recycle_files 폴더에 넣으면 API 없이 읽음")


def recycle_get(sess: "Session", path: str, key: str) -> "requests.Response":
    """serviceKey 파라미터 -> 안 되면 Authorization: Infuser 헤더 (odcloud 는 두 방식 모두 받음)."""
    url = RECYCLE_API + path
    hdr = {"page": 1, "perPage": 1000, "returnType": "JSON"}
    if not getattr(sess, "_recycle_header", False):
        try:
            return sess.get(url, dict(hdr, serviceKey=key))
        except Exception as e:  # noqa: BLE001
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code not in (401, 403):
                raise
    r = sess.get(url, hdr, headers={"Authorization": f"Infuser {key}"})
    sess._recycle_header = True   # 헤더 방식이 되면 다음 달부터 바로 헤더로
    return r


def check_recycle_key(cfg: Optional[dict] = None, log=print) -> bool:
    """키 점검: 가장 최근 파일 하나만 불러 본다 (DB 에 쓰지 않음)."""
    key, src = load_key_src(cfg)
    if not key:
        log("  [recycle] 키 없음 (KEYS['ODPD'])")
        return False
    sess = Session(log)
    try:   # 1) OpenAPI 15156640
        rows, total = rest_page(sess, key, 1, 100)
        vals = rest_rows_to_vals(rows)
        pes = sorted(vals)
        log(f"  [recycle] OpenAPI(15156640) 키 OK ({src}, 길이 {len(key)}): totalCount {total:,}, 첫 페이지 {len(rows)}행"
            + (f", 달 {pes[0]:%Y-%m}~{pes[-1]:%Y-%m}" if pes else "")
            + (f", 예: {rows[0].get('exmnYmd')} {rows[0].get('stdgNm')} {rows[0].get('itemNm')} {rows[0].get('mrktPrc')}" if rows else ""))
        return True
    except RestAuthError as e:
        log(f"  [recycle] OpenAPI(15156640) 인증 실패 ({src}, 길이 {len(key)}): {e}")
        log("      " + RECYCLE_REST_HELP)
    except Exception as e:  # noqa: BLE001
        log(f"  [recycle] OpenAPI(15156640) 실패: {type(e).__name__}: {str(e)[:150]}")
    log("  [recycle] 파일데이터 odcloud(3076421) 도 점검")
    paths = recycle_paths(sess, (cfg or {}).get("RECYCLE_NS", RECYCLE_NS))
    if not paths:
        log("  [recycle] 파일 목록을 못 읽음 (infuser.odcloud.kr 문서)")
        return False
    path, summ = paths[0]
    try:
        rows = (recycle_get(sess, path, key).json() or {}).get("data") or []
        log(f"  [recycle] 키 OK ({src}, 길이 {len(key)}): {summ} {len(rows)}행, 폐지 값 {len(parse_recycle_rows(rows))}개")
        return True
    except Exception as e:  # noqa: BLE001
        code = getattr(getattr(e, "response", None), "status_code", None)
        log(f"  [recycle] 키 실패 ({src}, 길이 {len(key)}): HTTP {code}")
        if code in (401, 403):
            log("      " + RECYCLE_401_HELP)
        return False


# =============================================================================
# 2. 재활용가능자원 가격조사 (공공데이터포털 파일데이터 -> odcloud OpenAPI)
# =============================================================================
def _recycle_period(summary: str, rows: List[dict]) -> Optional[pd.Timestamp]:
    """자료 시점: 행의 '시점' 칸이 먼저, 없으면 파일 이름의 (YYYY.M) 또는 _YYYYMMDD (등록일이 그달이면 그달)."""
    for r in rows[:5]:
        for k, v in r.items():
            if "시점" in str(k) and v not in (None, ""):
                t = str(v).strip()
                m = re.search(r"(20\d{2})\s*[-./년]?\s*(\d{1,2})", t)
                if m:
                    return _month_end(pd.Timestamp(int(m.group(1)), int(m.group(2)), 1))
    m = re.search(r"\((20\d{2})\.(\d{1,2})\)", summary) or re.search(r"(20\d{2})[.\-년 ]+(\d{1,2})월", summary)
    if m:
        return _month_end(pd.Timestamp(int(m.group(1)), int(m.group(2)), 1))
    m = re.search(r"_(20\d{2})(\d{2})(\d{2})?\b", summary)
    if m:
        return _month_end(pd.Timestamp(int(m.group(1)), int(m.group(2)), 1))
    return None


def parse_recycle_rows(rows: List[dict]) -> Dict[Tuple[str, str], float]:
    """{(품목, 권역 또는 '평균'): 원/kg}. 품목 이름은 문자열 칸에서 찾고, 권역 칸 숫자를 읽는다."""
    out: Dict[Tuple[str, str], float] = {}
    for r in rows:
        txt = " ".join(str(v) for k, v in r.items() if isinstance(v, str) and not re.match(r"^[\d.,\s-]*$", v))
        for item, kws in RECYCLE_ITEMS:
            if not any(k in txt for k in kws):
                continue
            vals = {}
            for k, v in r.items():
                ks = re.sub(r"\s", "", str(k))
                reg = next((g for g in REGIONS if g in ks), None)
                if reg:
                    x = _num(v)
                    if np.isfinite(x) and x > 0:
                        vals[reg] = x
                elif "전국" in ks:
                    x = _num(v)
                    if np.isfinite(x) and x > 0:
                        vals["전국"] = x
            if not vals:
                continue
            for reg, x in vals.items():
                out[(item, reg)] = x
            reg_vals = [x for g, x in vals.items() if g in REGIONS]
            if reg_vals:
                out[(item, "평균")] = float(np.mean(reg_vals))
    return out


def recycle_paths(sess: "Session", ns: str = RECYCLE_NS) -> List[Tuple[str, str]]:
    """odcloud 문서에서 (경로, 제목) 목록. '시장동향' 은 뺌."""
    r = sess.get(RECYCLE_OAS.format(ns=ns))
    js = r.json()
    out = []
    for path, ops in (js.get("paths") or {}).items():
        summ = str(((ops or {}).get("get") or {}).get("summary") or "")
        if "가격" in summ and "동향" not in summ:
            out.append((path, summ))
    return out


def read_recycle_files(folder: Path, log=print) -> Dict[pd.Timestamp, Dict[Tuple[str, str], float]]:
    """공공데이터포털에서 받은 CSV·XLSX (파일 이름이나 '시점' 칸에 연월)."""
    out: Dict[pd.Timestamp, Dict[Tuple[str, str], float]] = {}
    folder = Path(folder)
    if not folder.exists():
        return out
    for p in sorted(folder.glob("*")):
        try:
            if p.suffix.lower() == ".csv":
                d = None
                for enc in ("utf-8-sig", "cp949", "euc-kr"):
                    try:
                        d = pd.read_csv(p, encoding=enc, dtype=str)
                        break
                    except Exception:  # noqa: BLE001
                        continue
                frames = [d] if d is not None else []
            elif p.suffix.lower() in (".xls", ".xlsx"):
                frames = list(pd.read_excel(p, sheet_name=None, dtype=str).values())
            else:
                continue
        except Exception as e:  # noqa: BLE001
            log(f"  [recycle] {p.name} 읽기 실패: {type(e).__name__}: {e}")
            continue
        for d in frames:
            rows = d.where(pd.notna(d), None).to_dict("records")
            if "시점" in " ".join(map(str, d.columns)):
                for per, g in d.groupby([c for c in d.columns if "시점" in str(c)][0]):
                    pe = _recycle_period("", [{"시점": per}])
                    if pe is not None:
                        out.setdefault(pe, {}).update(parse_recycle_rows(g.where(pd.notna(g), None).to_dict("records")))
            else:
                pe = _recycle_period(p.stem, [])
                if pe is not None:
                    out.setdefault(pe, {}).update(parse_recycle_rows(rows))
        log(f"  [recycle] 파일 {p.name} 읽음")
    return out


class RestAuthError(Exception):
    pass


RECYCLE_REST_HELP = (
    "OpenAPI '한국환경공단_재활용가능자원 가격조사 정보 조회 서비스'(15156640) 인증 실패.\n"
    "      1) 마이페이지 > 데이터활용 > Open API > 활용신청 현황 에서 이 서비스가 '승인' 인지 확인\n"
    "      2) 승인 직후에는 키가 게이트웨이에 반영될 때까지 시간이 걸릴 수 있음 -> 나중에 다시 실행\n"
    "      3) 키: KEYS['ODPD_RECYCLE'] 또는 KEYS['ODPD'] (Encoding·Decoding 어느 쪽이든 됨)")


def _auth_msg(txt: str) -> str:
    m = re.search(r"<returnAuthMsg>([^<]+)</returnAuthMsg>", txt or "")
    return m.group(1) if m else _text(txt or "")[:120]


def _rest_items(js) -> List[dict]:
    body = (js or {}).get("body") or ((js or {}).get("response") or {}).get("body") or {}
    items = body.get("items") or []
    if isinstance(items, dict):
        items = items.get("item") or []
    if isinstance(items, dict):
        items = [items]
    out: List[dict] = []
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("item"), dict):
            out.append(it["item"])
        elif isinstance(it, dict) and isinstance(it.get("item"), list):
            out.extend(x for x in it["item"] if isinstance(x, dict))
        elif isinstance(it, dict):
            out.append(it)
    return out


def rest_page(sess: "Session", key: str, page: int, rows: int = RECYCLE_REST_PAGE,
              extra: Optional[dict] = None) -> Tuple[List[dict], int]:
    """한 페이지: (행 목록, totalCount). 인증 오류는 RestAuthError."""
    params = {"serviceKey": key, "pageNo": page, "numOfRows": rows, "returnType": "JSON"}
    params.update(extra or {})
    try:
        r = sess.get(RECYCLE_REST, params, pause=0.15)
    except Exception as e:  # noqa: BLE001
        resp = getattr(e, "response", None)
        code = getattr(resp, "status_code", None)
        body = getattr(resp, "text", "") or ""
        if code in (401, 403) or "SERVICE_KEY" in body:
            raise RestAuthError(f"HTTP {code} {_auth_msg(body)}")
        raise
    txt = r.text or ""
    try:
        js = r.json()
    except Exception:  # noqa: BLE001
        if "SERVICE_KEY" in txt or "returnAuthMsg" in txt:
            raise RestAuthError(_auth_msg(txt))
        raise RuntimeError(f"JSON 아님: {_text(txt)[:150]}")
    hd = (js or {}).get("header") or ((js or {}).get("response") or {}).get("header") or {}
    rc = str(hd.get("resultCode", "00"))
    if rc not in ("00", "0", "200", "INFO-000", "NORMAL_SERVICE"):
        if rc in ("97", "20", "22", "30", "31", "32"):
            raise RestAuthError(f"resultCode {rc} {hd.get('resultMsg', '')}")
        raise RuntimeError(f"resultCode {rc} {hd.get('resultMsg', '')}")
    body = (js or {}).get("body") or ((js or {}).get("response") or {}).get("body") or {}
    try:
        total = int(float(body.get("totalCount") or 0))
    except Exception:  # noqa: BLE001
        total = 0
    return _rest_items(js), total


def _rest_period(v) -> Optional[pd.Timestamp]:
    d = re.sub(r"\D", "", str(v or ""))
    if len(d) >= 6:
        y, m = int(d[:4]), int(d[4:6])
        if 2000 <= y <= 2100 and 1 <= m <= 12:
            return _month_end(pd.Timestamp(y, m, 1))
    return None


def _rest_item_name(nm) -> str:
    t = re.sub(r"\s", "", str(nm or ""))
    for item, kws in RECYCLE_ITEMS:
        if any(k in t for k in kws):
            return item
    return re.sub(r"[()\[\]|/,]+", "_", t).strip("_") or "기타"


def _rest_region(nm) -> str:
    t = re.sub(r"\s", "", str(nm or ""))
    reg = next((g for g in REGIONS if g in t), None)
    if reg:
        return reg
    if "전국" in t or t in ("", "합계", "평균"):
        return "전국"
    return t


def rest_rows_to_vals(rows: List[dict]) -> Dict[pd.Timestamp, Dict[Tuple[str, str], float]]:
    """긴 표(달·권역·품목·가격) -> {달: {(품목, 권역): 원/kg}} + 품목마다 8개 권역 평균."""
    out: Dict[pd.Timestamp, Dict[Tuple[str, str], float]] = {}
    for r in rows:
        pe = _rest_period(r.get("exmnYmd"))
        x = _num(r.get("mrktPrc"))
        if pe is None or not np.isfinite(x) or x <= 0:
            continue
        out.setdefault(pe, {})[(_rest_item_name(r.get("itemNm")), _rest_region(r.get("stdgNm")))] = float(x)
    for pe, v in out.items():
        for it in {i for i, _ in v}:
            regs = [x for (i, g), x in v.items() if i == it and g in REGIONS]
            if regs:
                v[(it, "평균")] = float(np.mean(regs))
    return out


def collect_recycle_rest(sess: "Session", log, cfg: dict, key: str,
                         key_src: str) -> Dict[pd.Timestamp, Dict[Tuple[str, str], float]]:
    """OpenAPI 15156640. totalCount 가 캐시와 같으면 다시 받지 않음 (호출 1번)."""
    cache_p = _cache_path(cfg, "recycle_rest.json")
    cache = _read_json(cache_p)
    try:
        _, total = rest_page(sess, key, 1, 1)
    except RestAuthError as e:
        log(f"  [recycle] OpenAPI(15156640) 인증 실패 ({key_src}, 키 길이 {len(key)}): {e}")
        log("      " + RECYCLE_REST_HELP)
        return rest_rows_to_vals(cache.get("rows", []))
    if total and total == cache.get("total") and not cfg.get("RECYCLE_REFRESH"):
        log(f"  [recycle] OpenAPI totalCount {total:,} 그대로 -> 캐시 사용")
        return rest_rows_to_vals(cache.get("rows", []))
    rows: List[dict] = []
    n_pages = max(1, -(-total // RECYCLE_REST_PAGE))
    log(f"  [recycle] OpenAPI totalCount {total:,} -> {n_pages}페이지 받기 (처음 한 번은 몇 분 걸림)")
    for pg in range(1, n_pages + 1):
        try:
            got, _ = rest_page(sess, key, pg)
        except Exception as e:  # noqa: BLE001
            log(f"  [recycle] {pg}페이지 실패: {type(e).__name__}: {str(e)[:120]} -> 받은 데까지만 씀")
            break
        rows.extend({k: it.get(k) for k in ("exmnYmd", "stdgCd", "stdgNm", "itemNm", "mrktPrc")} for it in got)
        if not got:
            break
        if pg % 50 == 0:
            log(f"    {pg}/{n_pages}페이지")
    if rows:
        complete = len(rows) >= total
        _write_json(cache_p, {"total": total if complete else -1, "rows": rows,
                              "fetched": now_kst().strftime("%Y-%m-%d %H:%M")})
        items = sorted({_rest_item_name(r.get("itemNm")) for r in rows})
        pes = [p for p in (_rest_period(r.get("exmnYmd")) for r in rows) if p is not None]
        log(f"  [recycle] OpenAPI 행 {len(rows):,}, 품목 {len(items)}개 ({', '.join(items[:8])}{' ...' if len(items) > 8 else ''})"
            + (f", {min(pes):%Y-%m}~{max(pes):%Y-%m}" if pes else ""))
    return rest_rows_to_vals(rows or cache.get("rows", []))


def collect_recycle(sess: "Session", log, cfg: dict, last: Dict[str, pd.Timestamp]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    key, key_src = load_key_src(cfg)
    got: Dict[pd.Timestamp, Dict[Tuple[str, str], float]] = {}
    done_p = _cache_path(cfg, "recycle_done.json")
    done = _read_json(done_p)
    if key and cfg.get("RECYCLE_REST", True):
        try:
            got = collect_recycle_rest(sess, log, cfg, key, key_src)
        except Exception as e:  # noqa: BLE001
            log(f"  [recycle] OpenAPI 실패: {type(e).__name__}: {str(e)[:150]}")
    if key and not got and cfg.get("RECYCLE_ODCLOUD", True):
        try:
            paths = recycle_paths(sess, cfg.get("RECYCLE_NS", RECYCLE_NS))
        except Exception as e:  # noqa: BLE001
            paths = []
            log(f"  [recycle] 파일 목록(odcloud 문서) 실패: {type(e).__name__}: {e}")
        n_new = 0
        for path, summ in paths:
            if path in done and not cfg.get("RECYCLE_REFRESH"):
                pe = pd.Timestamp(done[path]["period"]) if done[path].get("period") else None
                if pe is not None:
                    got.setdefault(pe, {}).update({tuple(k.split("|")): v for k, v in done[path].get("vals", {}).items()})
                continue
            try:
                rows = (recycle_get(sess, path, key).json() or {}).get("data") or []
            except Exception as e:  # noqa: BLE001
                code = getattr(getattr(e, "response", None), "status_code", None)
                if code in (401, 403):   # 키 문제는 모든 달이 같음 -> 한 번만 알리고 멈춤
                    log(f"  [recycle] HTTP {code} 인증 실패 ({key_src}, 키 길이 {len(key)}) -> API 수집 중단")
                    log("      " + RECYCLE_401_HELP)
                    break
                log(f"  [recycle] {summ} 실패: {type(e).__name__}: {str(e)[:120]}")
                continue
            pe = _recycle_period(summ, rows)
            vals = parse_recycle_rows(rows)
            done[path] = {"summary": summ, "period": pe.strftime("%Y-%m-%d") if pe is not None else None,
                          "vals": {"|".join(k): v for k, v in vals.items()}}
            n_new += 1
            if pe is not None and vals:
                got.setdefault(pe, {}).update(vals)
        _write_json(done_p, done)
        log(f"  [recycle] odcloud 파일 {len(paths)}개 (새로 받은 것 {n_new}개)")
    elif not key:
        log("  [recycle] 공공데이터포털 키(KEYS['ODPD']) 없음 -> _recycle_files 폴더의 파일만 읽음")
    for pe, v in read_recycle_files(Path(cfg.get("RECYCLE_DIR") or HERE / RECYCLE_DIR), log).items():
        got.setdefault(pe, {}).update(v)
    recs, info, seen = [], [], set()
    for pe, vals in got.items():
        for (item, reg), x in vals.items():
            sid = f"recycle|{item}|{reg}"
            recs.append({"series_id": sid, "period_end": pe, "value": x})
            if sid not in seen:
                seen.add(sid)
                paper = item in ("골판지", "신문지")
                info.append({"series_id": sid, "source": "recycle", "code": f"{item}|{reg}",
                             "name": f"{'폐지 ' if paper else ''}{item} {reg}", "grp": "폐지" if paper else "재활용가능자원",
                             "unit": "원/kg", "freq": "M", "url": "https://www.data.go.kr/data/15156640/openapi.do",
                             "description": f"한국환경공단 재활용가능자원 가격조사 {'폐지 ' if paper else ''}{item} {reg}"
                                            + (" (8개 권역 단순평균)" if reg == "평균" else "")})
    d = pd.DataFrame(recs, columns=REC_COLS)
    if len(d):
        log(f"  [recycle] {d['period_end'].min():%Y-%m}~{d['period_end'].max():%Y-%m}, 시리즈 {d['series_id'].nunique()}개")
    return _cat([d]), pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 3. 중국 펄프·인쇄용지 선물 (동방재부 일봉)
# =============================================================================
def fut_fetch(sess: Session, secid: str, beg: str = FUT_START) -> pd.DataFrame:
    """동방재부 일봉. https 연결이 끊기면 http 로 한 번 더."""
    params = {"secid": secid, "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55,f56,f57",
              "klt": "101", "fqt": "0", "beg": beg, "end": "20500101", "lmt": "100000",
              "ut": "7eea3edcaed734bea9cbfc24409ed989"}
    hdr = {"Referer": "https://quote.eastmoney.com/", "Accept": "application/json, text/plain, */*", "Connection": "close"}
    last = None
    for url in FUT_URLS:
        try:
            js = sess.get(url, params, headers=hdr, retries=1).json()
            break
        except Exception as e:  # noqa: BLE001
            last = e
    else:
        raise last  # type: ignore
    data = (js or {}).get("data") or {}
    rows = []
    for k in data.get("klines") or []:
        p = str(k).split(",")
        if len(p) >= 3:
            rows.append({"date": pd.Timestamp(p[0]), "close": _num(p[2]), "name": data.get("name", "")})
    return pd.DataFrame(rows, columns=["date", "close", "name"]).dropna(subset=["close"])


def sina_fetch(sess: Session, sym: str, beg: str = FUT_START) -> pd.DataFrame:
    """시나 선물 일봉 (연속): var _SP0=([{"d":"2018-11-27","o":..,"h":..,"l":..,"c":..,"v":..}]);"""
    r = sess.get(SINA_URL.format(sym=sym), {"symbol": sym}, headers={"Referer": "https://finance.sina.com.cn/"}, retries=1)
    m = re.search(r"\(\s*(\[.*\])\s*\)", r.text or "", re.S)
    arr = json.loads(m.group(1)) if m else []
    rows = [{"date": pd.Timestamp(a.get("d")), "close": _num(a.get("c")), "name": f"新浪 {sym}"} for a in arr
            if isinstance(a, dict) and a.get("d")]
    d = pd.DataFrame(rows, columns=["date", "close", "name"]).dropna(subset=["close"])
    return d[d["date"] >= pd.Timestamp(beg)] if len(d) else d


def collect_fut(sess: Session, log, cfg: dict, last: Dict[str, pd.Timestamp]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    cache_p = _cache_path(cfg, "fut_secid.json")
    known = _read_json(cache_p)
    recs, info = [], []
    for code, cands, name, exch in cfg.get("FUT_SPECS", FUT_SPECS):
        sid = f"fut|{code}"
        beg = FUT_START
        if sid in last and pd.notna(last[sid]):
            beg = (last[sid] - pd.Timedelta(days=20)).strftime("%Y%m%d")
        tries = ([known[code]] if code in known else []) + [c for c in cands if c != known.get(code)]
        if SINA_SYM.get(code):
            tries.append("sina:" + SINA_SYM[code])
        d, used = pd.DataFrame(), None
        for sc in tries:
            try:
                d = sina_fetch(sess, sc[5:], beg) if sc.startswith("sina:") else fut_fetch(sess, sc, beg)
            except Exception as e:  # noqa: BLE001
                log(f"  [fut] {code} {sc} 실패: {type(e).__name__}: {str(e)[:100]}")
                continue
            if len(d):
                used = sc
                break
        if used is None:
            log(f"  [fut] {code}: 후보 {tries} 모두 값 없음 (동방재부·시나 접속 확인, --probe)")
            continue
        known[code] = used
        sina = used.startswith("sina:")
        info.append({"series_id": sid, "source": "fut", "code": code, "name": name, "grp": "중국 선물", "unit": "CNY/t",
                     "freq": "D",
                     "url": "https://finance.sina.com.cn/futures/quotes/" + used[5:] + ".shtml" if sina
                     else f"https://quote.eastmoney.com/qihuo/{used.split('.')[1]}.html",
                     "description": (f"시나 {used[5:]}" if sina else f"동방재부 {used} {d['name'].iloc[-1] if len(d) else ''}")
                                    + f" 종가 ({exch})"})
        recs.append(pd.DataFrame({"series_id": sid, "period_end": d["date"], "value": d["close"]}))
        log(f"  [fut] {code} ({used}): {len(d)}일 ({d['date'].min():%Y-%m-%d}~{d['date'].max():%Y-%m-%d})")
    _write_json(cache_p, known)
    return _cat(recs), pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 4. 지표상회 엑셀
# =============================================================================
def import_jipyo(path, sheet: str = JIPYO_SHEET) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """지표상회 '11-1.정유_화학데이터': '월' 머리글 줄 아래 월말 날짜 행. 같은 이름이 두 번이면 두 번째에 '(관세청)'."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet] if sheet in wb.sheetnames else next(w for w in wb.worksheets if "골판지" in w.title and "데이터" in w.title)
    rows = list(ws.iter_rows(values_only=True))
    hi = next(i for i, r in enumerate(rows) if any(str(c).strip() == "월" for c in r if c is not None))
    hdr = rows[hi]
    dcol = next(j for j, c in enumerate(hdr) if str(c).strip() == "월")
    sec_row = next((rows[k] for k in range(hi - 1, -1, -1) if sum(1 for c in rows[k] if c) >= 3 and
                    any("업종 지표" in str(c) for c in rows[k] if c)), [None] * len(hdr))
    src_row = rows[hi - 1] if hi else [None] * len(hdr)
    names, seen = {}, set()
    for j, c in enumerate(hdr):
        if c is None or j == dcol:
            continue
        n = re.sub(r"\s+", " ", str(c)).strip()
        if n in seen:
            n += "(관세청)"
        seen.add(n)
        names[j] = n
    recs, info = [], []
    for j, n in names.items():
        vals = {}
        for r in rows[hi + 1:]:
            d = r[dcol] if dcol < len(r) else None
            if isinstance(d, (_dt.datetime, _dt.date)) and j < len(r) and r[j] is not None:
                v = _num(r[j])
                if np.isfinite(v):
                    vals[_month_end(pd.Timestamp(d))] = v
        if not vals:
            continue
        grp = next((str(sec_row[k]) for k in range(j, -1, -1) if k < len(sec_row) and sec_row[k]), "")
        src = next((str(src_row[k]) for k in range(j, -1, -1) if k < len(src_row) and src_row[k]), "")
        recs.append(pd.DataFrame({"series_id": f"jipyo|{n}", "period_end": list(vals), "value": list(vals.values())}))
        info.append({"series_id": f"jipyo|{n}", "source": "jipyo", "code": n, "name": n,
                     "grp": re.sub(r"^.*?:\s*", "", grp)[:40], "unit": "", "freq": "M", "url": Path(path).name[:300],
                     "description": f"지표상회 {sheet} 열 '{n}' ({src[:120]})"})
    return _cat(recs), pd.DataFrame(info, columns=INFO_COLS)




def import_file(path, engine=None, write: bool = True, log=print) -> pd.DataFrame:
    """지표상회 xlsx ('골판지제지데이터' 시트) -> DB."""
    import openpyxl
    sn = openpyxl.load_workbook(path, read_only=True).sheetnames
    sheet = JIPYO_SHEET if JIPYO_SHEET in sn else next((s for s in sn if "골판지" in s and "데이터" in s), None)
    if sheet is None:
        raise ValueError(f"{Path(path).name}: '골판지제지데이터' 시트가 없음")
    recs, info = import_jipyo(path, sheet)
    log(f"  [jipyo] {Path(path).name}: 시리즈 {recs['series_id'].nunique() if len(recs) else 0}개, 값 {len(recs):,}개")
    if write and engine is not None and len(recs):
        save(engine, recs, info, log)
    recs.attrs["info"] = info
    return recs


# =============================================================================
# 5. DB (STD-1)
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
    freq               CHAR(1)      NOT NULL DEFAULT 'D',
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
    freq               CHAR(1)      NOT NULL DEFAULT 'D',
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
                except Exception:  # noqa: BLE001
                    pass
            else:
                cx.execute(text(s))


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
                cx.execute(text(f"UPDATE {T_INFO} SET name=:n, description=:d, last_collected_at=:t WHERE series_id=:k"), p)
            else:
                cx.execute(text(f"""INSERT INTO {T_INFO} (series_id, source, code, name, grp, unit, freq, url, description,
                    first_collected_at, last_collected_at) VALUES (:k, :s, :c, :n, :g, :u, :f, :url, :d, :t, :t)"""), p)
        if len(new_rows):
            p = [{"k": r.series_id, "p": r.period_end.date(), "f": fq.get(r.series_id, "D"), "v": float(r.value), "t": ts}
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




# =============================================================================
# 6. 실행
# =============================================================================
def collect(engine=None, sources: Optional[Sequence[str]] = None, write: bool = True,
            log: Callable[[str], None] = print, cfg: Optional[dict] = None) -> pd.DataFrame:
    """수집 + (write=True 이고 engine 이 있으면) 저장. 반환: long, .attrs['info'], ['status']."""
    cfg = cfg or {}
    sources = list(sources or SOURCES)
    sess = Session(log)
    last = last_dates(engine) if engine is not None else {}
    parts, infos, status = [], [], {}
    for src in sources:
        t0 = time.time()
        try:
            if src == "recycle":
                r, i = collect_recycle(sess, log, cfg, last)
            elif src == "fut":
                r, i = collect_fut(sess, log, cfg, last)
            else:
                log(f"  알 수 없는 수집원 {src}")
                continue
            parts.append(r)
            infos.append(i)
            status[src] = {"status": "ok" if len(r) else "empty", "rows": len(r),
                           "series": r["series_id"].nunique() if len(r) else 0, "sec": round(time.time() - t0, 1)}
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


def probe(out_dir: Optional[Path] = None, log=print, cfg: Optional[dict] = None) -> None:
    """사이트 구조 점검: 원문을 저장하고 읽은 결과를 보여 준다 (DB 에 쓰지 않음)."""
    cfg = cfg or {}
    out_dir = Path(out_dir or HERE / "_probe")
    out_dir.mkdir(parents=True, exist_ok=True)
    log(f"수집기 {Path(__file__).name}")
    sess = Session(log)
    try:
        r = sess.get(RECYCLE_OAS.format(ns=RECYCLE_NS))
        (out_dir / "recycle_oas.json").write_text(r.text, encoding="utf-8")
        paths = recycle_paths(sess)
        log(f"[recycle] odcloud 파일 {len(paths)}개, 처음 {paths[0][1] if paths else '-'}, 마지막 {paths[-1][1] if paths else '-'}")
        key = load_key(cfg)
        if key and not check_recycle_key(cfg, log):
            key = None
        for path, summ in (paths[:1] + paths[-1:]) if paths and key else []:
            rr = recycle_get(sess, path, key)
            (out_dir / f"recycle_{path.split(':')[-1][:12]}.json").write_text(rr.text, encoding="utf-8")
            rows = (rr.json() or {}).get("data") or []
            log(f"  {summ}: 행 {len(rows)}, 시점 {_recycle_period(summ, rows)}, 값 {parse_recycle_rows(rows)}")
        if not key:
            log("  키 없음 (KEYS['ODPD']) -> 값은 못 받음")
    except Exception as e:  # noqa: BLE001
        log(f"[recycle] 실패: {type(e).__name__}: {e}")
    for code, cands, name, exch in FUT_SPECS:
        for sc in cands:
            try:
                d = fut_fetch(sess, sc, "20260101")
                log(f"[fut] {code} {sc}: {len(d)}일" + (f", 마지막 {d['date'].iloc[-1]:%Y-%m-%d} {d['close'].iloc[-1]}" if len(d) else ""))
                if len(d):
                    break
            except Exception as e:  # noqa: BLE001
                log(f"[fut] {code} {sc} 실패: {type(e).__name__}: {e}")
    log(f"\n원문 저장: {out_dir}  (값이 0개인 수집원은 이 폴더의 파일을 공유해 주세요)")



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
    ap = argparse.ArgumentParser(description="골판지·제지 가격 원자료 수집 v1 (재활용가능자원 가격조사, 중국 펄프·인쇄용지 선물, 지표상회 파일)")
    ap.add_argument("--only", default=None, help="recycle,fut 중 쉼표로")
    ap.add_argument("--import", dest="imp", nargs="*", default=None, help="지표상회 xlsx 경로")
    ap.add_argument("--probe", action="store_true", help="사이트 구조 점검 (DB 에 쓰지 않음)")
    ap.add_argument("--check-key", action="store_true", help="폐지 API 키만 점검 (파일 1개, DB 에 쓰지 않음)")
    ap.add_argument("--db-url", default=None)
    ap.add_argument("--dry-run", action="store_true", help="DB 에 쓰지 않음")
    a = ap.parse_args()
    if a.check_key:
        sys.exit(0 if check_recycle_key() else 1)
    if a.probe:
        probe()
        sys.exit(0)
    eng = None if (a.dry_run and not a.db_url) else get_engine(a.db_url)
    if a.imp:
        for f in a.imp:
            import_file(f, eng, write=not a.dry_run)
        sys.exit(0)
    df = collect(eng, a.only.split(",") if a.only else None, write=not a.dry_run)
    print(pd.DataFrame(df.attrs.get("status", {})).T.to_string())
