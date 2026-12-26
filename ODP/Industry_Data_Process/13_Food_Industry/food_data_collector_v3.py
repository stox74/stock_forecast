# -*- coding: utf-8 -*-
"""
food_data_collector_v3.py -- 식품 원자료 수집기 (v3, 2026-12-27)

지표상회 16.식품 중 관세청·FRED·ECOS·KOSIS 가 아닌 원자료를 DB 에 넣는다.

수집원
  fao       FAO 식량가격지수 (Food Price Index) 월 CSV: Food, Meat, Dairy, Cereals, Oils, Sugar (2014-2016=100)
            https://www.fao.org/worldfoodsituation/foodpricesindex/en/ 페이지의 'CSV: Nominal indices' 주소를 찾아 받음
            (못 받으면 손으로 받은 CSV 를 _fao_files 폴더에 두면 읽음). 지표상회 'Cereals(국제곡물지수)' 의 출처
  mafra_feed 농림축산식품부 '배합사료 생산 실적 및 가격 통계' (통계정보 게시판, 매월 20일 전후) 첨부 엑셀
            - 월별 년도별 배합사료가격: 축종별(양돈·양계·산란계·육계·낙농·비육·오리·전체평균) 공장도 가격 원/kg, 2000년~
            - 배합사료 생산실적: 총계·축종별(양돈·양계·산란계·육계·낙농 ...) 월 생산량 톤 (해마다 마지막 달 게시물)
            지표상회 '배합사료가격(양돈)'·'배합사료생산(양돈)' 의 출처. 받은 파일은 _mafra_files 에 보관 (손으로 받은 파일도 읽음)
            (v3) 2023년 이전 게시물은 첨부가 옛 엑셀(.xls) -> xlrd 로 읽음 (없으면 python-calamine, 둘 다 없으면 'pip install xlrd' 안내)
  ekape     축산물품질평가원 축산물유통정보 (공공데이터포털 15000577 활용신청, 키 = KEYS['ODPD'] 등)
            월별 축산물 소비자가격: 소(4301)·돼지(4304) 부위·등급별 평균가격
  kamis     KAMIS 농산물유통정보 축산물(부류 500) 소매·도매 가격: 소·돼지·닭·계란 (KEYS['KAMIS_KEY'] + KEYS['KAMIS_ID'], 없으면 건너뜀)
  jipyo     지표상회 업종지표 엑셀 '16-1.식품데이터' 시트 (2010-01~2022-03) -> HS 후보 선택·대용 맞춤에 씀

저장 (investar, STD-1): gl_food_data_info / gl_food_data / gl_food_data_vintage

사용
  python food_data_collector_v3.py                        # fao, mafra_feed, ekape, kamis
  python food_data_collector_v3.py --only mafra_feed
  python food_data_collector_v3.py --import 배포3_업종지표_길잡이데이터서비스22년5월호.xlsx
  python food_data_collector_v3.py --db-url sqlite:///test.db --dry-run

Python 3.9. 코드에 이모지 없음. 코드에 키 없음 (키는 DATA/KEYS.py 의 KEYS 에서만 읽음).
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
T_INFO, T_DATA, T_VIN = "gl_food_data_info", "gl_food_data", "gl_food_data_vintage"
REL_TOL = 1e-9
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
SOURCES = ["fao", "mafra_feed", "ekape", "kamis"]
REC_COLS = ["series_id", "period_end", "value"]
INFO_COLS = ["series_id", "source", "code", "name", "grp", "unit", "freq", "url", "description"]

# =============================================================================
# 0. 수집 대상
# =============================================================================
FAO_PAGE = "https://www.fao.org/worldfoodsituation/foodpricesindex/en/"
FAO_CSV_URLS = ["https://www.fao.org/media/docs/worldfoodsituationlibraries/wfs-library/food_price_indices_data.csv?download=true",
                "https://www.fao.org/media/docs/worldfoodsituationlibraries/wfs-library/food_price_indices_data.csv"]
FAO_DIR = "_fao_files"
FAO_COLS = {"food price index": "Food", "ffpi": "Food", "meat": "Meat", "dairy": "Dairy", "cereals": "Cereals", "cereal": "Cereals",
            "oils": "Oils", "vegetable oils": "Oils", "oil": "Oils", "sugar": "Sugar"}
JIPYO_SHEET = "16-1.식품데이터"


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
# 2. FAO 식량가격지수 (CSV, 매월 첫째 주 금요일 무렵)
# =============================================================================
def _fao_month(v) -> Optional[pd.Timestamp]:
    t = str(v or "").strip()
    if not t:
        return None
    for fmt in ("%Y-%m", "%Y-%m-%d", "%b-%y", "%b-%Y", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m", "%B %Y"):
        try:
            return _month_end(pd.Timestamp(_dt.datetime.strptime(t, fmt)))
        except ValueError:
            continue
    try:
        return _month_end(pd.Timestamp(t))
    except Exception:  # noqa: BLE001
        return None


def parse_fao_csv(text: str) -> pd.DataFrame:
    """'Date, Food Price Index, Meat, Dairy, Cereals, Oils, Sugar' 머리글 줄 아래 월 행 -> long (series_id fao|열이름)."""
    lines = [ln for ln in text.splitlines()]
    hi = next((i for i, ln in enumerate(lines) if "cereal" in ln.lower() and "," in ln), None)
    if hi is None:
        return pd.DataFrame(columns=REC_COLS)
    hdr = [h.strip().strip('"') for h in lines[hi].split(",")]
    recs = []
    for ln in lines[hi + 1:]:
        p = [x.strip().strip('"') for x in ln.split(",")]
        if len(p) < 2:
            continue
        pe = _fao_month(p[0])
        if pe is None:
            continue
        for j in range(1, min(len(p), len(hdr))):
            v = _num(p[j])
            nm = FAO_COLS.get(re.sub(r"\s+", " ", hdr[j]).strip().lower())
            if nm and np.isfinite(v):
                recs.append({"series_id": f"fao|{nm}", "period_end": pe, "value": v})
    return pd.DataFrame(recs, columns=REC_COLS)


def collect_fao(sess: "Session", log, cfg: dict, last: Dict[str, pd.Timestamp]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    urls = list(cfg.get("FAO_URLS", []))
    try:   # 페이지에서 CSV 주소 (sfvrsn 버전 꼬리가 매달 바뀜)
        r = sess.get(FAO_PAGE)
        urls += ["https://www.fao.org" + u if u.startswith("/") else u
                 for u in re.findall(r'href="([^"]*food_price_indices_data[^"]*\.csv[^"]*)"', r.text or "")]
    except Exception as e:  # noqa: BLE001
        log(f"  [fao] 페이지 읽기 실패: {type(e).__name__}: {str(e)[:100]}")
    urls += FAO_CSV_URLS
    d = pd.DataFrame(columns=REC_COLS)
    for u in dict.fromkeys(urls):
        try:
            r = sess.get(u.replace("&amp;", "&"), retries=1)
            txt = r.content.decode("utf-8-sig", errors="replace")
            d = parse_fao_csv(txt)
            if len(d):
                log(f"  [fao] {u[:90]} -> 값 {len(d):,}개, {d['period_end'].min():%Y-%m}~{d['period_end'].max():%Y-%m}")
                break
        except Exception as e:  # noqa: BLE001
            log(f"  [fao] {u[:80]} 실패: {type(e).__name__}: {str(e)[:100]}")
    if d.empty:   # 손으로 받은 파일 (CSV)
        for p in sorted(Path(cfg.get("FAO_DIR") or HERE / FAO_DIR).glob("*.csv")):
            d = parse_fao_csv(p.read_text(encoding="utf-8-sig", errors="replace"))
            if len(d):
                log(f"  [fao] 파일 {p.name} -> 값 {len(d):,}개")
                break
    if d.empty:
        log(f"  [fao] 못 받음 -> FAO 누리집(Food Price Index) 'CSV: Nominal indices' 를 받아 {FAO_DIR} 폴더에 넣기")
    info = [{"series_id": f"fao|{nm}", "source": "fao", "code": nm, "name": f"FAO {nm} Price Index", "grp": "FAO 식량가격지수",
             "unit": "2014-2016=100", "freq": "M", "url": FAO_PAGE, "description": f"FAO Food Price Index - {nm} (명목, 월)"}
            for nm in sorted(d["series_id"].str.split("|").str[1].unique())] if len(d) else []
    return d, pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 3. 농림축산식품부 배합사료 생산실적·가격 (통계정보 게시판 첨부 엑셀, 매월 20일 전후)
# =============================================================================
MAFRA_BOARD = "https://www.mafra.go.kr/bbs/home/789"
MAFRA_DIR = "_mafra_files"
MAFRA_FROM_YEAR = 2019          # 생산실적은 해마다 마지막 달 게시물 하나 (지표상회 값과 겹치게 2019년부터)
# 가격 표 행 이름 (빈칸 뺀 것) -> 축종
FEED_PRICE_ROWS = {"양계": "양계", "양계용": "양계", "산란계": "산란계", "산란계용": "산란계", "육계": "육계", "육계용": "육계",
                   "육추": "육추", "종계": "종계", "양돈": "양돈", "양돈용": "양돈", "낙농": "낙농", "젖소용": "낙농", "젖소": "낙농",
                   "비육": "비육", "고기소": "비육", "비육우": "비육", "기타": "기타", "오리": "오리", "전체평균": "전체평균",
                   "양축용가중평균": "전체평균", "양축용": "전체평균"}
FEED_KIND_ALIAS = {"젖소": "낙농", "비육우": "비육", "고기소": "비육", "양축": "양축용"}


def _norm_label(t) -> str:
    return re.sub(r"\s+", "", str(t or ""))


def _month_cols(row) -> Dict[int, int]:
    """'1월'...'12월' 머리글 칸 -> {열: 월}."""
    out = {}
    for j, c in enumerate(row):
        m = re.match(r"^\s*(\d{1,2})\s*월\s*$", str(c)) if c is not None else None
        if m and 1 <= int(m.group(1)) <= 12:
            out[j] = int(m.group(1))
    return out if len(out) >= 6 else {}


def _read_book(path: Path) -> Dict[str, list]:
    """xlsx / xls -> {시트: 행 목록}. 옛 엑셀(.xls)은 xlrd, 없으면 python-calamine."""
    raw = Path(path).read_bytes()[:8]
    engines = ["xlrd", "calamine"] if raw.startswith(b"\xd0\xcf\x11\xe0") else ["openpyxl", "calamine"]
    book, last = None, None
    for eng in engines:
        try:
            book = pd.read_excel(path, sheet_name=None, header=None, engine=eng)
            break
        except (ImportError, ValueError) as e:
            last = e
    if book is None:
        raise ImportError(f"{Path(path).name}: 옛 엑셀(.xls)을 읽을 패키지가 없음 -> pip install xlrd ({type(last).__name__})")
    nan = lambda v: v is None or (isinstance(v, float) and not np.isfinite(v))  # noqa: E731
    return {str(k): [[None if nan(v) else v for v in row] for row in df.values.tolist()] for k, df in book.items()}


def parse_feed_price(path: Path) -> pd.DataFrame:
    """'월별 년도별 배합사료가격' 엑셀: 'NN년 월별가격' 시트(우선)와 '년도별가격동향' 시트의 연도 블록 -> 축종별 월 가격 (원/kg)."""
    recs = []
    for sheet, rows in _read_book(path).items():
        m = re.match(r"^\s*(\d{2})\s*년", sheet)
        year = 2000 + int(m.group(1)) if m else None
        rank = 0 if "월별" in sheet else 1
        cols: Dict[int, int] = {}
        for r in rows:
            cells = [c for c in r if c is not None and str(c).strip()]
            for c in cells[:3]:
                y = re.match(r"^\s*(20\d{2})\s*년", str(c))
                if y:
                    year, cols = int(y.group(1)), {}
            mc = _month_cols(r)
            if mc:
                cols = mc
                continue
            if not cols or year is None:
                continue
            first = min(cols)
            lab = next((_norm_label(c) for c in r[:first] if c is not None and str(c).strip()), "")
            kind = FEED_PRICE_ROWS.get(lab)
            if kind is None:
                continue
            for j, mo in cols.items():
                v = _num(r[j]) if j < len(r) else np.nan
                if np.isfinite(v) and v > 0:
                    recs.append({"series_id": f"mafra_feed|price|{kind}", "period_end": _month_end(f"{year}-{mo:02d}-01"),
                                 "value": v, "rank": rank})
    if not recs:
        return pd.DataFrame(columns=REC_COLS)
    d = pd.DataFrame(recs).sort_values("rank", kind="mergesort").drop_duplicates(["series_id", "period_end"])
    return d[REC_COLS].sort_values(["series_id", "period_end"]).reset_index(drop=True)


def _prod_key(lab: str) -> Optional[str]:
    """생산실적 행 이름 -> 축종. '양돈용(합계)' -> 양돈, '산란계용(소계)' -> 산란계, '총계' -> 총계."""
    if lab in ("총계",):
        return "총계"
    m = re.match(r"^(.+?)용?\((합계|소계|총계)\)$", lab)
    if not m:
        return None
    k = m.group(1)
    k = k[:-1] if k.endswith("용") else k
    return FEED_KIND_ALIAS.get(k, k)


def parse_feed_prod(path: Path, year_hint: Optional[int] = None) -> pd.DataFrame:
    """'배합사료 생산실적' 엑셀 (그해 1~12월 열): 총계·축종 합계/소계 행 -> 월 생산량 (톤). 0 인 달(아직 없음)은 뺌."""
    recs = []
    for sheet, rows in _read_book(path).items():
        year, cols = year_hint, {}
        for r in rows:
            txt = " ".join(str(c) for c in r if c is not None)
            if "조회년도" in txt:
                y = re.search(r"(20\d{2})", txt)
                if y:
                    year = int(y.group(1))
            mc = _month_cols(r)
            if mc:
                cols = mc
                continue
            if not cols or year is None:
                continue
            first = min(cols)
            lab = next((_norm_label(c) for c in r[:first] if c is not None and str(c).strip()), "")
            if not lab or lab.startswith("("):
                continue
            key = _prod_key(lab)
            if key is None:
                continue
            for j, mo in cols.items():
                v = _num(r[j]) if j < len(r) else np.nan
                if np.isfinite(v) and v > 0:
                    recs.append({"series_id": f"mafra_feed|prod|{key}", "period_end": _month_end(f"{year}-{mo:02d}-01"), "value": v})
    if not recs:
        return pd.DataFrame(columns=REC_COLS)
    d = pd.DataFrame(recs).drop_duplicates(["series_id", "period_end"])   # 같은 이름이 두 번 나오면 앞 표(총괄) 값
    return d[REC_COLS].sort_values(["series_id", "period_end"]).reset_index(drop=True)


def _post_ym(title: str) -> Optional[Tuple[int, int]]:
    m = re.search(r"(20\d{2})\s*년\s*도?\s*(\d{1,2})\s*월", title)
    return (int(m.group(1)), int(m.group(2))) if m else None


def mafra_posts(sess: "Session", log, cfg: dict) -> List[dict]:
    """게시판의 '배합사료' 게시물 [{id, title, year, month, date}]. RSS (row 300 -> 100) 다음 목록 쪽 (오래된 것)."""
    posts: Dict[str, dict] = {}

    def add(pid, title, date=""):
        ym = _post_ym(title)
        if "배합사료" in title and ym and pid not in posts:
            posts[pid] = {"id": pid, "title": title.strip(), "year": ym[0], "month": ym[1], "date": date}

    for row in (300, 100, 50):
        try:
            r = sess.get(f"{MAFRA_BOARD}/rssList.do", params={"row": row}, retries=1)
            items = re.findall(r"(?s)<item>(.*?)</item>", r.text or "")
            for it in items:
                t = re.search(r"(?s)<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", it)
                lk = re.search(r"/bbs/home/789/(\d+)/artclView\.do", it)
                dt = re.search(r"<pubDate>(.*?)</pubDate>", it)
                if t and lk:
                    add(lk.group(1), _text(t.group(1)), dt.group(1) if dt else "")
            if items:
                break
        except Exception as e:  # noqa: BLE001
            log(f"  [mafra_feed] RSS row={row} 실패: {type(e).__name__}: {str(e)[:80]}")
    from_year = int(cfg.get("MAFRA_FROM_YEAR", MAFRA_FROM_YEAR))
    if not posts or min(p["year"] for p in posts.values()) > from_year:
        for page in range(1, int(cfg.get("MAFRA_MAX_PAGES", 40)) + 1):
            try:
                r = sess.get(f"{MAFRA_BOARD}/artclList.do", params={"page": page}, retries=1)
            except Exception as e:  # noqa: BLE001
                log(f"  [mafra_feed] 목록 {page}쪽 실패: {type(e).__name__}")
                break
            found = re.findall(r'(?s)href="[^"]*/bbs/home/789/(\d+)/artclView\.do[^"]*"[^>]*>(.*?)</a>', r.text or "")
            if not found:
                break
            for pid, inner in found:
                add(pid, _text(inner))
            ys = [_post_ym(_text(i)) for _, i in found]
            ys = [y for y in ys if y]
            if ys and min(y[0] for y in ys) < from_year:
                break
    return sorted(posts.values(), key=lambda p: (p["year"], p["month"], int(p["id"])))


def mafra_files(sess: "Session", post: dict) -> List[Tuple[str, str]]:
    """게시물의 첨부 [(파일 번호, 파일 이름)]."""
    r = sess.get(f"{MAFRA_BOARD}/{post['id']}/artclView.do", retries=1)
    out = []
    for tag, fid, inner in re.findall(r'(?s)(<a[^>]+href="[^"]*/bbs/home/789/(\d+)/download\.do[^"]*"[^>]*>)(.*?)</a>', r.text or ""):
        ttl = re.search(r'title="([^"]+)"', tag)
        nm = _text(inner) or (ttl.group(1) if ttl else "")
        nm = re.split(r"\s+789\s*/", nm)[0].strip()      # '... .xls 789 / UUID.xls (파일 용량 : 61 KB)' -> 파일 이름만
        if fid not in [f for f, _ in out]:
            out.append((fid, nm))
    return out


def mafra_download(sess: "Session", cfg: dict, post: dict, fid: str, name: str) -> Path:
    d = Path(cfg.get("MAFRA_DIR") or HERE / MAFRA_DIR)
    d.mkdir(parents=True, exist_ok=True)
    ext = ".xls" if re.search(r"\.xls(?!x)", name.lower()) else ".xlsx"
    p = d / f"{post['year']}_{post['month']:02d}_{post['id']}_{fid}{ext}"
    if p.exists() and p.stat().st_size > 1000:
        return p
    r = sess.get(f"{MAFRA_BOARD}/{fid}/download.do", retries=1)
    body = r.content
    if body[:2] != b"PK" and body[:4] != b"\xd0\xcf\x11\xe0":
        raise ValueError(f"엑셀이 아님 ({len(body)} bytes)")
    if body[:4] == b"\xd0\xcf\x11\xe0":
        p = p.with_suffix(".xls")
    p.write_bytes(body)
    return p


def collect_mafra_feed(sess: "Session", log, cfg: dict, last: Dict[str, pd.Timestamp]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """최신 게시물의 '월별 년도별 배합사료가격' (2000년~, 축종별) + 해마다 마지막 달 게시물의 '배합사료 생산실적' (축종별).
    받지 못하면 _mafra_files 폴더의 엑셀(손으로 받은 것)을 읽음: 이름에 '가격' 이 있으면 가격, '생산실적' 이면 생산."""
    frames, posts = [], []
    try:
        posts = mafra_posts(sess, log, cfg)
        log(f"  [mafra_feed] 배합사료 게시물 {len(posts)}개" + (f" ({posts[0]['year']}-{posts[0]['month']:02d}~"
                                                       f"{posts[-1]['year']}-{posts[-1]['month']:02d})" if posts else ""))
    except Exception as e:  # noqa: BLE001
        log(f"  [mafra_feed] 게시판 읽기 실패: {type(e).__name__}: {str(e)[:100]}")
    from_year = int(cfg.get("MAFRA_FROM_YEAR", MAFRA_FROM_YEAR))
    got_price = False
    for post in reversed(posts):          # 가격: 가장 최근 게시물부터 가격 파일이 있는 것 하나
        try:
            for fid, nm in mafra_files(sess, post):
                if "가격" in nm and "배합사료" in nm:
                    d = parse_feed_price(mafra_download(sess, cfg, post, fid, nm))
                    if len(d):
                        frames.append(d)
                        got_price = True
                        log(f"  [mafra_feed] 가격 {nm} -> 축종 {d['series_id'].nunique()}개, "
                            f"{d['period_end'].min():%Y-%m}~{d['period_end'].max():%Y-%m}")
                    break
        except Exception as e:  # noqa: BLE001
            log(f"  [mafra_feed] {post['title']} 가격 파일 실패: {type(e).__name__}: {str(e)[:100]}")
        if got_price:
            break
    by_year: Dict[int, List[dict]] = {}
    for p in posts:
        by_year.setdefault(p["year"], []).append(p)
    for y in sorted(by_year):             # 지난해 파일은 _mafra_files 에 있으면 다시 받지 않음 (mafra_download)
        if y < from_year:
            continue
        cand = sorted(by_year[y], key=lambda p: (p["month"], int(p["id"])), reverse=True)
        for post in cand[:2]:              # 그해 마지막 달 게시물 (안 되면 그 전 달)
            try:
                fl = [(f, n) for f, n in mafra_files(sess, post) if "생산" in n and "시도" not in n]
                if not fl:
                    continue
                d = parse_feed_prod(mafra_download(sess, cfg, post, *fl[0]), post["year"])
                if len(d):
                    frames.append(d)
                    log(f"  [mafra_feed] {y}년 생산실적 ({post['month']}월 게시물) -> {d['period_end'].dt.month.max()}월까지")
                    break
            except Exception as e:  # noqa: BLE001
                log(f"  [mafra_feed] {post['title']} 생산 파일 실패: {type(e).__name__}: {str(e)[:100]}")
    # 손으로 받은 파일
    for p in sorted(Path(cfg.get("MAFRA_DIR") or HERE / MAFRA_DIR).glob("*.xls*")):
        if re.match(r"^\d{4}_\d{2}_\d+_\d+\.", p.name):
            continue   # 이 수집기가 받은 파일 (위에서 읽음)
        try:
            d = parse_feed_price(p) if "가격" in p.name else parse_feed_prod(p)
            if len(d):
                frames.append(d)
                log(f"  [mafra_feed] 파일 {p.name} -> 값 {len(d):,}개")
        except Exception as e:  # noqa: BLE001
            log(f"  [mafra_feed] 파일 {p.name} 실패: {type(e).__name__}: {str(e)[:80]}")
    if not frames:
        log(f"  [mafra_feed] 못 받음 -> 농림축산식품부 > 통계정보 게시판의 '배합사료 생산 실적 및 가격 통계' 첨부 엑셀을 {MAFRA_DIR} 폴더에")
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    d = pd.concat(frames, ignore_index=True).drop_duplicates(["series_id", "period_end"], keep="last")
    info = []
    for sid in sorted(d["series_id"].unique()):
        _, what, kind = sid.split("|", 2)
        info.append({"series_id": sid, "source": "mafra_feed", "code": f"{what}|{kind}",
                     "name": f"배합사료 {'가격' if what == 'price' else '생산'} {kind}", "grp": "농림축산식품부 배합사료",
                     "unit": "원/kg" if what == "price" else "톤", "freq": "M", "url": MAFRA_BOARD + "/artclList.do",
                     "description": f"농림축산식품부 배합사료 {'공장도 가격' if what == 'price' else '생산실적'} ({kind})"})
    return d[REC_COLS], pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 4. 축산물품질평가원 축산물유통정보 (공공데이터포털 15000577, 월별 소비자가격: 소·돼지)
# =============================================================================
EKAPE_URL = "http://data.ekape.or.kr/openapi-data/service/user/grade/consumerPriceMonth"
EKAPE_KINDS = {"4301": "소", "4304": "돼지"}
EKAPE_FROM = "2015-01"


def _xml_items(text: str) -> Tuple[str, str, List[Dict[str, str]]]:
    code = re.search(r"<resultCode>(.*?)</resultCode>", text or "")
    msg = re.search(r"<resultMsg>(.*?)</resultMsg>", text or "")
    items = []
    for it in re.findall(r"(?s)<item>(.*?)</item>", text or ""):
        items.append({k: _text(v) for k, v in re.findall(r"(?s)<(\w+)>(.*?)</\1>", it)})
    if not code:   # 공공데이터포털 게이트웨이 오류 (<returnAuthMsg>, <returnReasonCode>)
        code = re.search(r"<returnReasonCode>(.*?)</returnReasonCode>", text or "")
        msg = re.search(r"<returnAuthMsg>(.*?)</returnAuthMsg>", text or "")
    return (code.group(1) if code else ""), (msg.group(1) if msg else ""), items


def collect_ekape(sess: "Session", log, cfg: dict, last: Dict[str, pd.Timestamp]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """월별 축산물 소비자가격 (소 4301 / 돼지 4304): 부위·등급별 평균가격 (원/100g 등). 이미 받은 달은 지난 2개월만 다시."""
    key, ksrc = load_key_src(cfg)
    if not key:
        log("  [ekape] 공공데이터포털 키 없음 (KEYS['ODPD'] 등) -> 건너뜀")
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    end = _month_end(now_kst()) - pd.offsets.MonthEnd(1)
    recs, info, calls, err = [], {}, 0, None
    max_calls = int(cfg.get("EKAPE_MAX_CALLS", 500))
    for kc, kn in EKAPE_KINDS.items():
        lk = max([v for s, v in last.items() if s.startswith(f"ekape|{kc}|")], default=None)
        start = _month_end(cfg.get("EKAPE_FROM", EKAPE_FROM) + "-01") if lk is None else lk - pd.offsets.MonthEnd(2)
        for pe in pd.date_range(start, end, freq=pd.offsets.MonthEnd()):
            if calls >= max_calls:
                log(f"  [ekape] 호출 {max_calls}번에서 멈춤 (다음 실행에 이어서)")
                break
            calls += 1
            try:
                r = sess.get(EKAPE_URL, params={"serviceKey": key, "standYm": f"{pe:%Y%m}", "judgeKind": kc}, retries=1, pause=0.15)
                code, msg, items = _xml_items(r.text)
            except Exception as e:  # noqa: BLE001
                code, msg, items = "ERR", f"{type(e).__name__}: {str(e)[:80]}", []
            if code not in ("00", "0", "") or (not items and code == ""):
                err = f"{code} {msg}".strip()
                if code in ("20", "22", "30", "31", "ERR", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"):
                    break
                continue
            for it in items:
                nm, gr = it.get("itemNm", "").strip(), it.get("grdNm", "").strip()
                v = _num(it.get("ntslPrc"))
                if not nm or not np.isfinite(v) or v <= 0:
                    continue
                sid = f"ekape|{kc}|{nm}|{gr}"
                recs.append({"series_id": sid, "period_end": pe, "value": v})
                info[sid] = {"series_id": sid, "source": "ekape", "code": f"{kc}|{nm}|{gr}", "name": f"{kn} {nm} {gr} 소비자가격",
                             "grp": "축산물품질평가원 소비자가격", "unit": it.get("unit", ""), "freq": "M", "url": EKAPE_URL,
                             "description": f"축산물품질평가원 월별 축산물 소비자가격 ({kn}, {nm}, {gr})"}
        if err and not recs:
            break
    log(f"  [ekape] 호출 {calls}번, 값 {len(recs):,}개 (키 {ksrc})" + (f" | 마지막 오류: {err} -> 공공데이터포털에서 "
                                                                 "'축산물품질평가원_축산물유통정보'(15000577) 활용신청 확인" if err else ""))
    return pd.DataFrame(recs, columns=REC_COLS), pd.DataFrame(list(info.values()), columns=INFO_COLS)


# =============================================================================
# 5. KAMIS 농산물유통정보 (축산물 소매·도매: 소·돼지·닭·계란, KEYS['KAMIS_KEY'] + KEYS['KAMIS_ID'])
# =============================================================================
KAMIS_URL = "http://www.kamis.or.kr/service/price/xml.do"
KAMIS_FROM = "2018-01"
KAMIS_DAYS = (5, 15, 25)          # 달마다 세 날짜의 값을 평균 (휴일이면 하루씩 앞으로)


def load_kamis(cfg: dict) -> Tuple[Optional[str], Optional[str]]:
    if cfg.get("KAMIS_KEY") and cfg.get("KAMIS_ID"):
        return str(cfg["KAMIS_KEY"]), str(cfg["KAMIS_ID"])
    setup_universal_paths()
    for mod in ("DATA.KEYS", "KEYS"):
        try:
            K = __import__(mod, fromlist=["KEYS"]).KEYS
            k = K.get("KAMIS_KEY") or K.get("KAMIS")
            i = K.get("KAMIS_ID") or K.get("KAMIS_CERT_ID")
            if k and i:
                return str(k), str(i)
        except Exception:  # noqa: BLE001
            continue
    return None, None


def _kamis_day(sess: "Session", key: str, cid: str, cls: str, day: pd.Timestamp, cache: dict) -> List[dict]:
    ck = f"{cls}|{day:%Y-%m-%d}"
    if ck in cache:
        return cache[ck]
    r = sess.get(KAMIS_URL, params={"action": "dailyPriceByCategoryList", "p_cert_key": key, "p_cert_id": cid,
                                     "p_returntype": "json", "p_product_cls_code": cls, "p_item_category_code": "500",
                                     "p_country_code": "", "p_regday": f"{day:%Y-%m-%d}", "p_convert_kg_yn": "N"},
                 retries=1, pause=0.2)
    js = r.json()
    data = js.get("data") if isinstance(js, dict) else None
    items = data.get("item", []) if isinstance(data, dict) else []
    if isinstance(data, dict) and str(data.get("error_code", "000")) not in ("000", "0"):
        raise RuntimeError(f"KAMIS error_code {data.get('error_code')}")
    out = [{"item": str(i.get("item_name", "")), "kind": str(i.get("kind_name", "")), "rank": str(i.get("rank", "")),
            "unit": str(i.get("unit", "")), "v": _num(i.get("dpr1"))} for i in (items if isinstance(items, list) else [])]
    cache[ck] = out
    return out


def collect_kamis(sess: "Session", log, cfg: dict, last: Dict[str, pd.Timestamp]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """축산물(부류 500) 소매(01)·도매(02) 일별 가격 -> 달마다 5·15·25일 값 평균. 키가 없으면 건너뜀."""
    key, cid = load_kamis(cfg)
    if not key:
        log("  [kamis] KEYS['KAMIS_KEY'], KEYS['KAMIS_ID'] 없음 -> 건너뜀 (kamis.or.kr > Open API 에서 인증키 신청)")
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    cpath = _cache_path(cfg, "kamis_days.json")
    cache = _read_json(cpath)
    end = _month_end(now_kst()) - pd.offsets.MonthEnd(1)
    lk = max([v for s, v in last.items() if s.startswith("kamis|")], default=None)
    start = _month_end(cfg.get("KAMIS_FROM", KAMIS_FROM) + "-01") if lk is None else lk - pd.offsets.MonthEnd(2)
    vals: Dict[Tuple[str, pd.Timestamp], List[float]] = {}
    info, calls, err = {}, 0, None
    max_calls = int(cfg.get("KAMIS_MAX_CALLS", 1500))
    for cls in ("01", "02"):
        for pe in pd.date_range(start, end, freq=pd.offsets.MonthEnd()):
            for dd in KAMIS_DAYS:
                for back in range(4):
                    day = pd.Timestamp(year=pe.year, month=pe.month, day=dd) - pd.Timedelta(days=back)
                    if f"{cls}|{day:%Y-%m-%d}" not in cache:
                        if calls >= max_calls:
                            break
                        calls += 1
                    try:
                        rows = _kamis_day(sess, key, cid, cls, day, cache)
                    except Exception as e:  # noqa: BLE001
                        err = f"{type(e).__name__}: {str(e)[:80]}"
                        rows = []
                    rows = [x for x in rows if np.isfinite(x["v"]) and x["v"] > 0]
                    if rows:
                        for x in rows:
                            sid = f"kamis|{cls}|{x['item']}|{x['kind']}|{x['rank']}"
                            vals.setdefault((sid, pe), []).append(x["v"])
                            info[sid] = {"series_id": sid, "source": "kamis", "code": sid[6:],
                                         "name": f"KAMIS {'소매' if cls == '01' else '도매'} {x['item']} {x['kind']} {x['rank']}",
                                         "grp": "KAMIS 축산물", "unit": x["unit"], "freq": "M", "url": KAMIS_URL,
                                         "description": f"KAMIS 축산물 {'소매' if cls == '01' else '도매'} 가격 ({x['item']} {x['kind']} "
                                                        f"{x['rank']}, {x['unit']}), 달마다 5·15·25일 평균"}
                        break
                if err and not vals:
                    break
            if err and not vals:
                break
    _write_json(cpath, cache)
    recs = [{"series_id": s, "period_end": pe, "value": float(np.mean(v))} for (s, pe), v in vals.items()]
    log(f"  [kamis] 호출 {calls}번, 시리즈 {len(info)}개" + (f" | 오류: {err}" if err else ""))
    return pd.DataFrame(recs, columns=REC_COLS), pd.DataFrame(list(info.values()), columns=INFO_COLS)


# =============================================================================
# 6. 지표상회 엑셀
# =============================================================================
def import_jipyo(path, sheet: str = JIPYO_SHEET) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """지표상회 '16-1.식품데이터': '월' 머리글 줄 아래 월말 날짜 행. 이름의 빈칸·'_' 앞뒤 빈칸은 정리."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet] if sheet in wb.sheetnames else next(w for w in wb.worksheets if "식품" in w.title and "데이터" in w.title)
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
    """지표상회 xlsx ('식품데이터' 시트) -> DB."""
    import openpyxl
    sn = openpyxl.load_workbook(path, read_only=True).sheetnames
    sheet = JIPYO_SHEET if JIPYO_SHEET in sn else next((s for s in sn if "식품" in s and "데이터" in s), None)
    if sheet is None:
        raise ValueError(f"{Path(path).name}: '식품데이터' 시트가 없음")
    recs, info = import_jipyo(path, sheet)
    log(f"  [jipyo] {Path(path).name}: 시리즈 {recs['series_id'].nunique() if len(recs) else 0}개, 값 {len(recs):,}개")
    if write and engine is not None and len(recs):
        save(engine, recs, info, log)
    recs.attrs["info"] = info
    return recs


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
            if src == "fao":
                r, i = collect_fao(sess, log, cfg, last)
            elif src == "mafra_feed":
                r, i = collect_mafra_feed(sess, log, cfg, last)
            elif src == "ekape":
                r, i = collect_ekape(sess, log, cfg, last)
            elif src == "kamis":
                r, i = collect_kamis(sess, log, cfg, last)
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
    ap = argparse.ArgumentParser(description="식품 원자료 수집 v3 (FAO, 농림축산식품부 배합사료, 축산물품질평가원, KAMIS, 지표상회 파일)")
    ap.add_argument("--only", default=None, help="fao,mafra_feed,ekape,kamis")
    ap.add_argument("--import", dest="imp", nargs="*", default=None, help="지표상회 xlsx 경로")
    ap.add_argument("--db-url", default=None)
    ap.add_argument("--dry-run", action="store_true", help="DB 에 쓰지 않음")
    a = ap.parse_args()
    eng = None if (a.dry_run and not a.db_url) else get_engine(a.db_url)
    if a.imp:
        for f in a.imp:
            import_file(f, eng, write=not a.dry_run)
        sys.exit(0)
    df = collect(eng, a.only.split(",") if a.only else None, write=not a.dry_run)
    print(pd.DataFrame(df.attrs.get("status", {})).T.to_string())
