# -*- coding: utf-8 -*-
"""
machine_data_collector_v2.py -- 기계·헬스케어 원자료 수집기 (v2, 2026-12-26)

v2: 영상 의료기기 시군구 대상 추가 (뷰웍스 경기 안양 HS 9022.90·9022.14·8525.89, 바텍·레이언스 경기 화성 9022.12·13·14·90,
    레이 경기 성남 9022.12·13·14). 경기도는 시군구 전체를 저장하므로 엔진이 HS 9022 상위 시군구도 보여 줌

지표상회 15.기계_헬스케어 중 관세청 전국 품목(수출입 V7 DB·Itemtrade API)·KOSIS·ECOS·대만 월매출 DB 로
엔진이 바로 읽지 못하는 원자료를 DB 에 넣는다.

수집원
  sgg       관세청_시군구별 품목별 수출입실적 (공공데이터포털 OpenAPI 15134343, 활용신청 필요, 개발계정 자동승인)
            https://apis.data.go.kr/1220000/sigunguperprlstperacrs/getSigunguPerPrlstPerAcrs
            인자 strtYymm, endYymm, HsSgn(6단위), sidoCd -> 응답 sggNm, priodTitle, hsSgn, korePrlstNm, expUsdAmt, impUsdAmt
            (수출은 제조장소 우편번호 기준, 중량 없음). 지표상회가 시군구로 뽑은 열
              절삭기(인천 부평·연수), 콘택트렌즈(평택), 카지노모니터(인천 연수), 농업기계(대구 달성군),
              진단키트(서울 송파), 슈링크(서울 강남), 레이저 미용기기(고양), 고주파 미용기기(서울 금천),
              체성분분석기(서울 강남), 비혈관 스텐트(평택)
            의 HS 후보를 시도 단위로 받아 시군구마다 저장 (sgg|HS|시도|시군구|exp, 단위 USD).
            시도코드는 후보(11 서울, 28·23 인천, 41·31 경기, 27·22 대구)를 시험해 맞는 것을 _cache/sgg_sido.json 에 기억.
            '26.7.1 인천 행정체계 개편 뒤 시군구 이름이 바뀌면 SGG_ALIAS 에 새 이름을 더하면 됨
  jipyo     지표상회 업종지표 엑셀 '15-1.기계_헬스케어데이터' 시트 (2010-01~2022-03) -> HS 후보 선택·대용 맞춤에 씀

저장 (investar, STD-1): gl_machine_data_info / gl_machine_data / gl_machine_data_vintage

사용
  python machine_data_collector_v2.py                        # sgg 증분 (DB 마지막 달 3개월 전부터)
  python machine_data_collector_v2.py --import 배포3_업종지표_길잡이데이터서비스22년5월호.xlsx
  python machine_data_collector_v2.py --check-key            # 시군구 API 키만 점검 (호출 1~4번)
  python machine_data_collector_v2.py --probe                # 응답 원문 _probe/ 에 저장 (DB 에 쓰지 않음)
  python machine_data_collector_v2.py --db-url sqlite:///test.db --dry-run

Python 3.9. 코드에 이모지 없음. 키는 DATA/KEYS.py 의 KEYS (ODPD_SGG > ODPD > DATA_GO_KR > CUSTOMS, 코드에 키 없음).
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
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
T_INFO, T_DATA, T_VIN = "gl_machine_data_info", "gl_machine_data", "gl_machine_data_vintage"
REL_TOL = 1e-9
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
SOURCES = ["sgg"]
REC_COLS = ["series_id", "period_end", "value"]
INFO_COLS = ["series_id", "source", "code", "name", "grp", "unit", "freq", "url", "description"]

# =============================================================================
# 0. 수집 대상
# =============================================================================
SGG_URL = "https://apis.data.go.kr/1220000/sigunguperprlstperacrs/getSigunguPerPrlstPerAcrs"
SGG_START = "201501"          # 지표상회 시군구 열은 2015-01 부터
SGG_WINDOW = 12               # 한 번에 받는 개월 (안 되면 1개월씩)
SIDO_CODES = {"서울": ["11"], "인천": ["28", "23"], "경기": ["41", "31"], "대구": ["27", "22"]}
SGG_ALIAS = {}                # 행정체계 개편으로 바뀐 이름: {"연수구": ["연수구", "새 이름"]}
# 지표상회 열 이름, HS 6단위 후보, 시도, 시군구 (엔진이 후보 중 지표상회 값과 가장 가까운 것을 고름)
SGG_TARGETS = [
    ("절삭기_수출금액", ["820770", "820780", "820790"], "인천", ["부평구", "연수구"]),
    ("콘택트렌즈_수출금액", ["900130"], "경기", ["평택시"]),
    ("카지노모니터_수출금액", ["852852", "852859", "852851", "950430"], "인천", ["연수구"]),
    ("농업기계_수출금액", ["870191", "870192", "870193", "870194", "870195", "870190", "843351", "843359", "843390", "843229"],
     "대구", ["달성군"]),
    ("진단키트_수출금액", ["382200", "382219", "382290", "300215"], "서울", ["송파구"]),
    ("슈링크_수출금액", ["901890", "854370", "901850"], "서울", ["강남구"]),
    ("레이저미용기기_수출금액", ["901890", "901320", "854370"], "경기", ["고양시"]),
    ("고주파미용기기_수출금액", ["901890", "854370", "901850"], "서울", ["금천구"]),
    ("체성분분석기_수출금액", ["901890", "903289", "901819"], "서울", ["강남구"]),
    ("비혈관스텐트_수출금액", ["902190", "901890", "901839"], "경기", ["평택시"]),
    ("뷰웍스_안양_수출금액", ["902290", "902214", "852589"], "경기", ["안양시"]),
    ("바텍_화성_수출금액", ["902212", "902213", "902214", "902290"], "경기", ["화성시"]),
    ("레이언스_화성_수출금액", ["902290"], "경기", ["화성시"]),
    ("레이_성남_수출금액", ["902212", "902213", "902214"], "경기", ["성남시"]),
]
JIPYO_SHEET = "15-1.기계_헬스케어데이터"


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



def load_key_src(cfg: Optional[dict] = None,
                 names: Sequence[str] = ("ODPD_SGG", "ODPD", "DATA_GO_KR", "CUSTOMS")) -> Tuple[Optional[str], str]:
    """(키, 어디서 읽었는지). cfg['ODPD_KEY'] > DATA/KEYS.py 의 KEYS[names...]. 화면에 키 값을 찍지 않음.
    Encoding 키(%2B 등)는 Decoding 키로 풀어서 씀 (requests 가 다시 인코딩하므로)."""
    cfg = cfg or {}
    if cfg.get("ODPD_KEY"):
        return unquote(str(cfg["ODPD_KEY"]).strip()), "cfg['ODPD_KEY']"
    setup_universal_paths()
    for mod in ("DATA.KEYS", "KEYS"):
        try:
            K = __import__(mod, fromlist=["KEYS"]).KEYS
            for k in names:
                if K.get(k):
                    return unquote(str(K[k]).strip()), f"KEYS['{k}']"
        except Exception:  # noqa: BLE001
            continue
    return None, ""


def load_key(cfg: Optional[dict] = None) -> Optional[str]:
    return load_key_src(cfg)[0]


# =============================================================================
# 2. 관세청 시군구별 품목별 수출입실적 (OpenAPI 15134343)
# =============================================================================
class SggAuthError(Exception):
    pass


SGG_HELP = (
    "관세청_시군구별 품목별 수출입실적(15134343) 인증 실패.\n"
    "      1) data.go.kr 에서 '관세청_시군구별 품목별 수출입실적' 검색 > [활용신청] (개발계정 자동승인)\n"
    "      2) 승인 직후에는 키가 반영될 때까지 시간이 걸릴 수 있음 -> 나중에 다시 실행\n"
    "      3) 키: KEYS['ODPD_SGG'] 또는 KEYS['ODPD'] (Encoding·Decoding 어느 쪽이든 됨)")


def _xml_text(el, tag: str) -> str:
    x = el.find(tag)
    return (x.text or "").strip() if x is not None and x.text else ""


def sgg_call(sess: "Session", key: str, hs: str, sido: str, ym1: str, ym2: str) -> List[dict]:
    """한 번 호출 -> 행 목록 [{sggNm, priodTitle, hsSgn, korePrlstNm, expUsdAmt, impUsdAmt}]."""
    params = {"serviceKey": key, "strtYymm": ym1, "endYymm": ym2, "HsSgn": hs, "sidoCd": sido}
    try:
        r = sess.get(SGG_URL, params, pause=0.2)
    except Exception as e:  # noqa: BLE001
        resp = getattr(e, "response", None)
        body = getattr(resp, "text", "") or ""
        if getattr(resp, "status_code", None) in (401, 403) or "SERVICE_KEY" in body:
            m = re.search(r"<returnAuthMsg>([^<]+)</returnAuthMsg>", body)
            raise SggAuthError(f"HTTP {getattr(resp, 'status_code', None)} {m.group(1) if m else ''}")
        raise
    txt = r.text or ""
    if "returnAuthMsg" in txt or "SERVICE_KEY" in txt:
        m = re.search(r"<returnAuthMsg>([^<]+)</returnAuthMsg>", txt)
        raise SggAuthError(m.group(1) if m else _text(txt)[:120])
    try:
        root = ET.fromstring(txt.encode("utf-8") if isinstance(txt, str) else txt)
    except ET.ParseError:
        js = json.loads(txt)   # JSON 으로 올 때
        items = (((js.get("response") or js).get("body") or {}).get("items") or {})
        items = items.get("item") if isinstance(items, dict) else items
        items = [items] if isinstance(items, dict) else (items or [])
        return [{k: str(v) if v is not None else "" for k, v in it.items()} for it in items]
    rc = _xml_text(root, ".//resultCode")
    if rc and rc not in ("00", "0", "000"):
        msg = _xml_text(root, ".//resultMsg")
        if rc in ("30", "31", "32", "20", "22"):
            raise SggAuthError(f"resultCode {rc} {msg}")
        raise RuntimeError(f"resultCode {rc} {msg}")
    out = []
    for it in root.iter("item"):
        out.append({c.tag: (c.text or "").strip() for c in it})
    return out


def _sgg_period(t: str) -> Optional[pd.Timestamp]:
    d = re.sub(r"\D", "", str(t or ""))
    if len(d) == 6:
        y, m = int(d[:4]), int(d[4:6])
        if 1990 <= y <= 2100 and 1 <= m <= 12:
            return _month_end(pd.Timestamp(y, m, 1))
    return None


def _months(ym1: str, ym2: str) -> List[str]:
    return [p.strftime("%Y%m") for p in pd.period_range(pd.Period(f"{ym1[:4]}-{ym1[4:]}", "M"),
                                                       pd.Period(f"{ym2[:4]}-{ym2[4:]}", "M"), freq="M")]


def _windows(ym1: str, ym2: str, n: int) -> List[Tuple[str, str]]:
    ms = _months(ym1, ym2)
    return [(ms[i], ms[min(i + n, len(ms)) - 1]) for i in range(0, len(ms), n)]


def sgg_rows(sess: "Session", key: str, hs: str, sido: str, ym1: str, ym2: str, log=print) -> List[dict]:
    """기간 전체: 12개월씩 받되 응답이 월별로 나뉘지 않으면(합계 한 줄) 1개월씩 다시."""
    out: List[dict] = []
    for a, b in _windows(ym1, ym2, SGG_WINDOW):
        rows = sgg_call(sess, key, hs, sido, a, b)
        pers = {_sgg_period(r.get("priodTitle")) for r in rows} - {None}
        if a != b and rows and len(pers) <= 1 and not any(_sgg_period(r.get("priodTitle")) for r in rows):
            rows = []
            for m in _months(a, b):     # 월별로 나뉘어 오지 않음 -> 한 달씩 (priodTitle 이 없으면 요청한 달)
                rr = sgg_call(sess, key, hs, sido, m, m)
                for r in rr:
                    r["priodTitle"] = r.get("priodTitle") if _sgg_period(r.get("priodTitle")) else m
                rows.extend(rr)
        out.extend(rows)
    return out


def _sgg_match(nm: str, targets: Sequence[str]) -> bool:
    t = re.sub(r"\s", "", str(nm or ""))
    names = [a for g in targets for a in SGG_ALIAS.get(g, [g])]
    return any(re.sub(r"(시|군|구)$", "", g) in t for g in names)


def resolve_sido(sess: "Session", key: str, sido: str, hs: str, targets: Sequence[str], cache: dict, log=print) -> Optional[str]:
    """시도코드 후보를 시험: 응답 시군구 이름에 목표 시군구가 있는 코드."""
    if cache.get(sido):
        return cache[sido]
    ym = (pd.Timestamp.today() - pd.DateOffset(months=3)).strftime("%Y%m")
    fallback = None
    for code in SIDO_CODES.get(sido, []):
        rows = sgg_call(sess, key, hs, code, ym[:4] + "01", ym)
        names = {r.get("sggNm", "") for r in rows}
        if any(_sgg_match(n, targets) for n in names):
            cache[sido] = code
            log(f"  [sgg] 시도 {sido} = 코드 {code} (시군구 예: {', '.join(sorted(names)[:4])})")
            return code
        if rows and fallback is None:
            fallback = (code, names)
    if fallback:
        log(f"  [sgg] 시도 {sido}: 목표 시군구 {targets} 이름이 응답에 없음, 코드 {fallback[0]} 사용 "
            f"(응답 시군구 {', '.join(sorted(fallback[1])[:6])}) -> 이름이 바뀌었으면 SGG_ALIAS")
        cache[sido] = fallback[0]
        return fallback[0]
    return None


def collect_sgg(sess: "Session", log, cfg: dict, last: Dict[str, pd.Timestamp]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    key, key_src = load_key_src(cfg, ("ODPD_SGG", "ODPD", "DATA_GO_KR", "CUSTOMS"))
    if not key:
        log("  [sgg] 공공데이터포털 키(KEYS['ODPD']) 없음 -> 건너뜀")
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    cache_p = _cache_path(cfg, "sgg_sido.json")
    cache = _read_json(cache_p)
    end = cfg.get("SGG_END") or (pd.Timestamp.today() - pd.DateOffset(months=1)).strftime("%Y%m")
    pairs: Dict[Tuple[str, str], set] = {}
    for _, hs_list, sido, sggs in cfg.get("SGG_TARGETS", SGG_TARGETS):
        for hs in hs_list:
            pairs.setdefault((hs, sido), set()).update(sggs)
    recs, info, n_call = [], [], 0
    for (hs, sido), sggs in sorted(pairs.items()):
        try:
            code = resolve_sido(sess, key, sido, hs, sorted(sggs), cache, log)
        except SggAuthError as e:
            log(f"  [sgg] 인증 실패 ({key_src}, 키 길이 {len(key)}): {e}")
            log("      " + SGG_HELP)
            break
        except Exception as e:  # noqa: BLE001
            log(f"  [sgg] 시도 {sido} 코드 확인 실패: {type(e).__name__}: {str(e)[:120]}")
            continue
        if not code:
            log(f"  [sgg] 시도 {sido}: 맞는 코드 없음 (SIDO_CODES 확인)")
            continue
        prefix = f"sgg|{hs}|{sido}|"
        lst = [v for k, v in last.items() if k.startswith(prefix)]
        start = cfg.get("SGG_START", SGG_START)
        if lst and not cfg.get("SGG_REFRESH"):
            start = max(pd.Timestamp(f"{start[:4]}-{start[4:]}-01"), max(lst) - pd.DateOffset(months=3)).strftime("%Y%m")
        if start > end:
            continue
        try:
            rows = sgg_rows(sess, key, hs, code, start, end, log)
        except SggAuthError as e:
            log(f"  [sgg] 인증 실패 ({key_src}): {e}\n      " + SGG_HELP)
            break
        except Exception as e:  # noqa: BLE001
            log(f"  [sgg] HS {hs} {sido} 실패: {type(e).__name__}: {str(e)[:120]}")
            continue
        n_call += 1
        got = 0
        for r in rows:
            pe = _sgg_period(r.get("priodTitle"))
            nm = re.sub(r"\s+", " ", str(r.get("sggNm") or "")).strip()
            if pe is None or not nm or nm in ("총계", "합계", "계"):
                continue
            for fld, side in (("expUsdAmt", "exp"), ("impUsdAmt", "imp")):
                v = _num(r.get(fld))
                if not np.isfinite(v):
                    continue
                sid = f"sgg|{hs}|{sido}|{nm}|{side}"
                recs.append({"series_id": sid, "period_end": pe, "value": v})
                got += 1
                info.append({"series_id": sid, "source": "sgg", "code": f"{hs}|{sido}|{nm}|{side}",
                             "name": f"{sido} {nm} HS {hs} {'수출' if side == 'exp' else '수입'}금액", "grp": "관세청 시군구",
                             "unit": "USD", "freq": "M", "url": "https://www.data.go.kr/data/15134343/openapi.do",
                             "description": f"관세청 시군구별 품목별 수출입실적 {sido}(코드 {code}) {nm} HS {hs} "
                                            f"{r.get('korePrlstNm', '')[:60]} {'수출(제조장소)' if side == 'exp' else '수입(납세의무자 주소)'}"})
        log(f"  [sgg] HS {hs} {sido}({code}) {start}~{end}: 값 {got}개")
    _write_json(cache_p, cache)
    d = pd.DataFrame(recs, columns=REC_COLS)
    i = pd.DataFrame(info, columns=INFO_COLS).drop_duplicates("series_id", keep="last")
    if len(d):
        log(f"  [sgg] 시리즈 {d['series_id'].nunique()}개, {d['period_end'].min():%Y-%m}~{d['period_end'].max():%Y-%m}")
    return d, i


def check_sgg_key(cfg: Optional[dict] = None, log=print) -> bool:
    """키 점검: 서울 송파구 진단키트 HS 382219 최근 몇 달 (DB 에 쓰지 않음)."""
    key, src = load_key_src(cfg, ("ODPD_SGG", "ODPD", "DATA_GO_KR", "CUSTOMS"))
    if not key:
        log("  [sgg] 키 없음 (KEYS['ODPD'])")
        return False
    sess = Session(log)
    ym2 = (pd.Timestamp.today() - pd.DateOffset(months=2)).strftime("%Y%m")
    try:
        rows = sgg_call(sess, key, "382219", "11", ym2[:4] + "01", ym2)
        names = sorted({r.get("sggNm", "") for r in rows})
        pers = sorted({r.get("priodTitle", "") for r in rows})
        log(f"  [sgg] 키 OK ({src}, 길이 {len(key)}): 서울 HS 382219 {len(rows)}행, 시군구 {len(names)}개, 기간 표시 {pers[:3]}"
            + (f", 예: {rows[0]}" if rows else ""))
        return True
    except SggAuthError as e:
        log(f"  [sgg] 인증 실패 ({src}, 길이 {len(key)}): {e}\n      " + SGG_HELP)
    except Exception as e:  # noqa: BLE001
        log(f"  [sgg] 실패: {type(e).__name__}: {str(e)[:150]}")
    return False


# =============================================================================
# 4. 지표상회 엑셀
# =============================================================================
def import_jipyo(path, sheet: str = JIPYO_SHEET) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """지표상회 '15-1.기계_헬스케어데이터': '월' 머리글 줄 아래 월말 날짜 행. 이름의 빈칸·'_' 앞뒤 빈칸은 정리."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet] if sheet in wb.sheetnames else next(w for w in wb.worksheets if "기계" in w.title and "데이터" in w.title)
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
        n = re.sub(r"\s*_\s*", "_", re.sub(r"\s+", " ", str(c)).strip())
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
    """지표상회 xlsx ('기계_헬스케어데이터' 시트) -> DB."""
    import openpyxl
    sn = openpyxl.load_workbook(path, read_only=True).sheetnames
    sheet = JIPYO_SHEET if JIPYO_SHEET in sn else next((s for s in sn if "기계" in s and "데이터" in s), None)
    if sheet is None:
        raise ValueError(f"{Path(path).name}: '기계_헬스케어데이터' 시트가 없음")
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
            if src == "sgg":
                r, i = collect_sgg(sess, log, cfg, last)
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
    """응답 원문 저장 (DB 에 쓰지 않음): 시도코드 후보마다 HS 382219 최근 3개월."""
    cfg = cfg or {}
    out_dir = Path(out_dir or HERE / "_probe")
    out_dir.mkdir(parents=True, exist_ok=True)
    log(f"수집기 {Path(__file__).name}")
    key, src = load_key_src(cfg)
    if not key:
        log("  키 없음 (KEYS['ODPD'])")
        return
    sess = Session(log)
    ym2 = (pd.Timestamp.today() - pd.DateOffset(months=2)).strftime("%Y%m")
    ym1 = (pd.Timestamp.today() - pd.DateOffset(months=4)).strftime("%Y%m")
    for sido, codes in SIDO_CODES.items():
        for code in codes:
            try:
                r = sess.get(SGG_URL, {"serviceKey": key, "strtYymm": ym1, "endYymm": ym2, "HsSgn": "901890", "sidoCd": code})
                (out_dir / f"sgg_{sido}_{code}.xml").write_text(r.text, encoding="utf-8")
                rows = sgg_call(sess, key, "901890", code, ym1, ym2)
                log(f"[sgg] {sido} 코드 {code}: {len(rows)}행, 시군구 {sorted({x.get('sggNm', '') for x in rows})[:6]}, "
                    f"기간 {sorted({x.get('priodTitle', '') for x in rows})[:4]}")
            except Exception as e:  # noqa: BLE001
                log(f"[sgg] {sido} 코드 {code} 실패: {type(e).__name__}: {str(e)[:150]}")
    log(f"\n원문 저장: {out_dir}")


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
    ap = argparse.ArgumentParser(description="기계·헬스케어 원자료 수집 v2 (관세청 시군구별 품목별, 지표상회 파일)")
    ap.add_argument("--only", default=None, help="sgg")
    ap.add_argument("--import", dest="imp", nargs="*", default=None, help="지표상회 xlsx 경로")
    ap.add_argument("--probe", action="store_true", help="응답 원문 점검 (DB 에 쓰지 않음)")
    ap.add_argument("--check-key", action="store_true", help="시군구 API 키만 점검")
    ap.add_argument("--refresh", action="store_true", help="2015-01 부터 다시 받기")
    ap.add_argument("--db-url", default=None)
    ap.add_argument("--dry-run", action="store_true", help="DB 에 쓰지 않음")
    a = ap.parse_args()
    if a.check_key:
        sys.exit(0 if check_sgg_key() else 1)
    if a.probe:
        probe()
        sys.exit(0)
    eng = None if (a.dry_run and not a.db_url) else get_engine(a.db_url)
    if a.imp:
        for f in a.imp:
            import_file(f, eng, write=not a.dry_run)
        sys.exit(0)
    df = collect(eng, a.only.split(",") if a.only else None, write=not a.dry_run, cfg={"SGG_REFRESH": a.refresh})
    print(pd.DataFrame(df.attrs.get("status", {})).T.to_string())
