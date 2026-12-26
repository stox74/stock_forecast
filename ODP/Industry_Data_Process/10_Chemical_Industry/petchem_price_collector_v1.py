# -*- coding: utf-8 -*-
"""
petchem_price_collector_v1.py -- 석유화학 가격 원자료 수집기 (v1, 2026-12-26)

지표상회 11.정유_화학 의 '제품 가격'(애널리스트 자료) 중 무료로 받을 수 있는 것과, 애널리스트 과거 자료 파일을 DB 에 넣는다.
관세청 수출입 단가·FRED·ECOS 는 엔진(petchem_indicator_builder)이 기존 DB 를 먼저 읽고 빈 곳만 API 로 채운다.

수집원
  opinet    오피넷(한국석유공사) 국제 석유제품 가격 (싱가포르, $/bbl, 2008-01~, 일간): 휘발유 95/92RON, 등유, 경유 0.001%/0.05%,
            고유황중유 180cst, 나프타 + 국제 원유 (Dubai, Brent, WTI). 화면의 조회 폼을 읽어 그대로 제출하고 결과 표를 읽는다.
            폼 구조가 바뀌어 못 읽으면: 화면에서 'CSV저장' 한 파일을 _opinet_files 폴더에 두면 그 파일을 읽는다
  gt        GuideTrends(guidechem.com) 중국 내수 화학제품 가격 (CNY/톤, 증치세 포함) 현재값. 과거는 로그인 필요 -> 매일 돌려 쌓는다
  jipyo     지표상회 업종지표 엑셀(예: 배포3_업종지표_길잡이데이터서비스22년5월호.xlsx) '11-1.정유_화학데이터' 시트 (2010-01~2022-03, 월)
  kb        증권사 석유화학 Weekly 엑셀(예: KB증권 석유화학 Weekly Summary .xls) 'data' 시트 (2007~, 일간, Bloomberg 값)
            -> 엔진이 관세청 단가·오피넷 나프타 같은 대용 가격을 이 과거 값에 맞춰 보정할 때 씀
            파일은 import_file(경로) 또는 --import 경로 로 한 번 넣으면 된다 (새 파일이 오면 다시 넣으면 바뀐 값만 저장)

저장 (investar, STD-1)
  gl_petchem_price_info     시리즈 설명표 (PK series_id)
  gl_petchem_price          값 (PK series_id, period_end), freq D/W/M
  gl_petchem_price_vintage  새로 들어오거나 바뀐 값 이력
  series_id 예: opinet|NAPHTHA, opinet|DUBAI, gt|9003-07-0, jipyo|에틸렌, kb|18|Ethylene

사용
  python petchem_price_collector_v1.py                       # opinet + gt 증분
  python petchem_price_collector_v1.py --only opinet
  python petchem_price_collector_v1.py --import 배포3_업종지표_길잡이데이터서비스22년5월호.xlsx
  python petchem_price_collector_v1.py --import "KB_석유화학_Weekly.xls"
  python petchem_price_collector_v1.py --probe               # 사이트 구조 점검 (DB 에 쓰지 않음, _probe/ 에 원문 저장)
  python petchem_price_collector_v1.py --db-url sqlite:///test.db --dry-run

오피넷·GuideTrends 는 공개 화면, 애널리스트 자료는 사용자가 가진 파일 -> 내부 분석용.
Python 3.9. 코드에 이모지 없음. API 키 필요 없음.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
T_INFO, T_DATA, T_VIN = "gl_petchem_price_info", "gl_petchem_price", "gl_petchem_price_vintage"
REL_TOL = 1e-9
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
SOURCES = ["opinet", "gt"]
REC_COLS = ["series_id", "period_end", "value"]
INFO_COLS = ["series_id", "source", "code", "name", "grp", "unit", "freq", "url", "description"]

# =============================================================================
# 0. 수집 대상
# =============================================================================
OPINET_PAGES = [  # (구분, 주소, {표 머리글(공백 제거): (코드, 이름)})
    ("prod", "https://www.opinet.co.kr/glopopdSelect.do", {
        "휘발유(95RON)": ("GASOLINE95", "싱가포르 휘발유 95RON"), "휘발유(92RON)": ("GASOLINE92", "싱가포르 휘발유 92RON"),
        "등유": ("KEROSENE", "싱가포르 등유"), "경유(0.001%)": ("DIESEL10", "싱가포르 경유 0.001%"),
        "경유(0.05%)": ("DIESEL500", "싱가포르 경유 0.05%"), "고유황중유(180cst/3.5%)": ("HSFO180", "싱가포르 고유황중유 180cst"),
        "나프타": ("NAPHTHA", "싱가포르 나프타")}),
    ("crude", "https://www.opinet.co.kr/glopcoilSelect.do", {
        "Dubai": ("DUBAI", "두바이유"), "두바이": ("DUBAI", "두바이유"), "Brent": ("BRENT", "브렌트유"), "브렌트": ("BRENT", "브렌트유"),
        "WTI": ("WTI", "WTI")}),
]
OPINET_START = 2008
OPINET_DIR = "_opinet_files"
GT_URL = "https://www.guidechem.com/price/kr/{cas}.html"
GT_SPECS = [  # (CAS, 이름) 중국 내수가 (CNY/톤). 화면에 없는 CAS 는 건너뜀
    ("74-85-1", "에틸렌"), ("115-07-1", "프로필렌"), ("106-99-0", "부타디엔"), ("71-43-2", "벤젠"), ("108-88-3", "톨루엔"),
    ("106-42-3", "PX"), ("100-42-5", "SM"), ("100-21-0", "PTA"), ("107-21-1", "MEG"), ("9002-88-4", "PE"),
    ("9003-07-0", "PP"), ("9003-56-9", "ABS"), ("9002-86-2", "PVC"), ("107-13-1", "AN"), ("105-60-2", "카프로락탐"),
    ("1310-73-2", "가성소다"), ("9003-55-8", "SBR"), ("80-05-7", "BPA"), ("106-89-8", "ECH"), ("75-56-9", "PO"),
    ("57-55-6", "PG"), ("101-68-8", "MDI"), ("584-84-9", "TDI"), ("25037-45-0", "PC"), ("141-78-6", "초산에틸"),
    ("64-19-7", "초산"), ("108-95-2", "페놀"), ("79-10-7", "아크릴산"), ("117-81-7", "DOP"), ("104-76-7", "2-EH"),
    ("67-56-1", "메탄올"), ("9002-81-7", "POM"), ("7664-41-7", "암모니아"), ("7447-40-7", "염화칼륨"),
    ("1310-58-3", "가성칼륨"), ("584-08-7", "탄산칼륨"), ("74-98-6", "프로판"), ("8030-30-6", "나프타"),
]
JIPYO_SHEET = "11-1.정유_화학데이터"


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
                r.raise_for_status()
                time.sleep(pause)
                return r
            except Exception as e:  # noqa: BLE001
                last = e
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


def _post(sess: "Session", url: str, data, headers: Optional[dict] = None, retries: int = 2, pause: float = 0.6):
    last = None
    for k in range(retries + 1):
        try:
            r = sess.s.post(url, data=data, headers=headers, timeout=sess.timeout)
            r.raise_for_status()
            time.sleep(pause)
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (k + 1))
    raise last  # type: ignore


def _hkey(t: str) -> str:
    return re.sub(r"\s+", "", str(t or ""))


# =============================================================================
# 2. HTML 폼·표 읽기 (표준 라이브러리만)
# =============================================================================
class _FormParser(HTMLParser):
    """<form> 안의 input/select 를 순서대로 모은다. 라디오·체크박스는 뒤따르는 글자를 이름표로."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms: List[dict] = []
        self.cur: Optional[dict] = None
        self.sel: Optional[dict] = None
        self.opt: Optional[dict] = None
        self.last_box: Optional[dict] = None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if tag == "form":
            self.cur = {"action": a.get("action", ""), "method": (a.get("method") or "get").lower(), "id": a.get("id", ""),
                        "name": a.get("name", ""), "fields": []}
            self.forms.append(self.cur)
        elif self.cur is None:
            return
        elif tag == "input":
            f = {"kind": (a.get("type") or "text").lower(), "name": a.get("name", ""), "value": a.get("value", ""),
                 "checked": "checked" in a, "id": a.get("id", ""), "label": ""}
            self.cur["fields"].append(f)
            self.last_box = f if f["kind"] in ("radio", "checkbox") else None
        elif tag == "select":
            self.sel = {"kind": "select", "name": a.get("name", ""), "id": a.get("id", ""), "options": []}
            self.cur["fields"].append(self.sel)
        elif tag == "option" and self.sel is not None:
            self.opt = {"value": a.get("value"), "text": "", "selected": "selected" in a}
            self.sel["options"].append(self.opt)

    def handle_endtag(self, tag):
        if tag == "form":
            self.cur = None
        elif tag == "select":
            self.sel = None
        elif tag == "option":
            self.opt = None

    def handle_data(self, data):
        t = data.strip()
        if not t:
            return
        if self.opt is not None:
            self.opt["text"] += t
        elif self.last_box is not None and not self.last_box["label"]:
            self.last_box["label"] = t
            self.last_box = None


def parse_forms(html: str) -> List[dict]:
    p = _FormParser()
    p.feed(html)
    for f in p.forms:
        for o in (x for x in f["fields"] if x["kind"] == "select"):
            for op in o["options"]:
                if op["value"] is None:
                    op["value"] = op["text"]
    return p.forms


def parse_tables(html: str) -> List[List[List[str]]]:
    """<table> 들을 행·칸 글자로 (중첩 표 무시)."""
    out = []
    for t in re.findall(r"(?is)<table\b.*?</table>", html):
        rows = []
        for tr in re.findall(r"(?is)<tr\b.*?</tr>", t):
            cells = [re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", c)).strip()
                     for c in re.findall(r"(?is)<t[hd]\b[^>]*>(.*?)</t[hd]>", tr)]
            if cells:
                rows.append(cells)
        if rows:
            out.append(rows)
    return out


def _kdate(t: str) -> Optional[pd.Timestamp]:
    """'26년12월23일' -> 2026-12-23, '08년01월' -> 2008-01-31, '2026-12-23'·'2026.12' 도."""
    t = str(t).strip()
    m = re.match(r"^(\d{2,4})\s*년\s*(\d{1,2})\s*월(?:\s*(\d{1,2})\s*일)?", t)
    if not m:
        m = re.match(r"^(\d{4})[-./](\d{1,2})(?:[-./](\d{1,2}))?", t)
    if not m:
        return None
    y = int(m.group(1))
    y = y + 2000 if y < 100 else y
    mo = int(m.group(2))
    if m.group(3):
        return pd.Timestamp(y, mo, int(m.group(3)))
    return _month_end(pd.Timestamp(y, mo, 1))


def _table_series(rows: List[List[str]], cols: Dict[str, Tuple[str, str]]) -> Dict[str, Dict[pd.Timestamp, float]]:
    """머리글에 cols 의 이름이 있는 표 -> {코드: {날짜: 값}}."""
    out: Dict[str, Dict[pd.Timestamp, float]] = {}
    hdr_i = next((i for i, r in enumerate(rows) if sum(_hkey(c) in cols for c in r) >= 1 and
                  any("기간" in c or "일자" in c or "날짜" in c for c in r)), None)
    if hdr_i is None:
        hdr_i = next((i for i, r in enumerate(rows) if sum(_hkey(c) in cols for c in r) >= 1), None)
    if hdr_i is None:
        return out
    hdr = [_hkey(c) for c in rows[hdr_i]]
    for r in rows[hdr_i + 1:]:
        if not r:
            continue
        d = _kdate(r[0])
        if d is None:
            continue
        off = len(hdr) - len(r)                    # 머리글이 2줄이라 칸 수가 다를 때 오른쪽 맞춤
        for j, h in enumerate(hdr):
            if h in cols and 0 <= j - off < len(r) and j - off > 0:
                v = _num(r[j - off])
                if np.isfinite(v):
                    out.setdefault(cols[h][0], {})[d] = v
    return out


def _pick(options: List[dict], want: int) -> Optional[str]:
    for o in options:
        try:
            if int(re.sub(r"\D", "", str(o["value"])) or -1) == want:
                return o["value"]
        except ValueError:
            continue
    return None


def _fill_form(form: dict, mode: str, d0: _dt.date, d1: _dt.date) -> List[Tuple[str, str]]:
    """오피넷 조회 폼 채우기: 구분 라디오(일간/월간), 연·월·일 선택 상자(시작, 끝 순서), 제품 체크박스 전부."""
    data: List[Tuple[str, str]] = []
    fields = form["fields"]
    sels = [f for f in fields if f["kind"] == "select" and f["name"]]

    def is_kind(f, lo, hi, n_min):
        vals = []
        for o in f["options"]:
            try:
                vals.append(int(re.sub(r"\D", "", str(o["value"])) or -1))
            except ValueError:
                pass
        vals = [v for v in vals if v >= 0]
        return len(vals) >= n_min and min(vals) >= lo and max(vals) <= hi

    years = [f for f in sels if is_kind(f, 1990, 2100, 3)]
    months = [f for f in sels if f not in years and is_kind(f, 1, 12, 12) and len(f["options"]) <= 13]
    days = [f for f in sels if f not in years and f not in months and is_kind(f, 1, 31, 28)]
    setv: Dict[int, str] = {}
    for grp, (a, b) in ((years, (d0.year, d1.year)), (months, (d0.month, d1.month)), (days, (d0.day, d1.day))):
        for k, f in enumerate(grp[:2]):
            v = _pick(f["options"], a if k == 0 else b)
            if v is not None:
                setv[id(f)] = v
    want = {"D": ("일간", "일별", "일"), "M": ("월간", "월별", "월")}[mode]
    radios: Dict[str, List[dict]] = {}
    for f in fields:
        if f["kind"] == "radio" and f["name"]:
            radios.setdefault(f["name"], []).append(f)
    for f in fields:
        if not f["name"]:
            continue
        if f["kind"] == "select":
            v = setv.get(id(f)) or next((o["value"] for o in f["options"] if o["selected"]),
                                        f["options"][0]["value"] if f["options"] else "")
            data.append((f["name"], v))
        elif f["kind"] == "radio":
            grp = radios[f["name"]]
            hit = next((g for g in grp if any(w == g["label"].strip() for w in want)), None)
            if hit is None and len(grp) >= 3:          # 라벨이 없으면 순서 (일간, 주간, 월간, 연간)
                hit = grp[0] if mode == "D" else grp[2]
            on = (f is hit) if hit is not None else f["checked"]
            if on:
                data.append((f["name"], f["value"] or "on"))
        elif f["kind"] == "checkbox":
            data.append((f["name"], f["value"] or "on"))  # 제품 전부
        elif f["kind"] in ("submit", "button", "image", "reset", "file"):
            continue
        else:
            v = f["value"]
            nm = f["name"].lower()
            if re.search(r"(st|start|from|bgn|str|sdt|frdt).*(dt|date|de|ymd|day)|^(sdate|sdt|stdt|strdt)$", nm) and not v:
                v = d0.strftime("%Y%m%d") if mode == "D" else d0.strftime("%Y%m")
            elif re.search(r"(ed|end|to|endt).*(dt|date|de|ymd|day)|^(edate|edt|endt|enddt)$", nm) and not v:
                v = d1.strftime("%Y%m%d") if mode == "D" else d1.strftime("%Y%m")
            data.append((f["name"], v))
    return data


def _opinet_query(sess: "Session", url: str, cols: dict, mode: str, d0: _dt.date, d1: _dt.date,
                  save_dir: Optional[Path] = None, tag: str = "") -> Dict[str, Dict[pd.Timestamp, float]]:
    page = sess.get(url).text
    forms = parse_forms(page)
    cand = [f for f in forms if any(x["kind"] == "select" for x in f["fields"])] or forms
    out: Dict[str, Dict[pd.Timestamp, float]] = {}
    for form in cand:
        data = _fill_form(form, mode, d0, d1)
        act = form["action"] or url
        if act.startswith("/"):
            act = re.match(r"^https?://[^/]+", url).group(0) + act
        elif not act.startswith("http"):
            act = url.rsplit("/", 1)[0] + "/" + act
        try:
            r = _post(sess, act, data, headers={"Referer": url}) if form["method"] == "post" else \
                sess.get(act, params=data, headers={"Referer": url})
        except Exception:  # noqa: BLE001
            continue
        if save_dir is not None:
            (save_dir / f"opinet_{tag}_{mode}_{d0:%Y}.html").write_text(r.text, encoding="utf-8")
            (save_dir / f"opinet_{tag}_form.json").write_text(json.dumps({"action": act, "method": form["method"],
                                                                           "data": data}, ensure_ascii=False, indent=1),
                                                               encoding="utf-8")
        for t in parse_tables(r.text):
            for k, v in _table_series(t, cols).items():
                out.setdefault(k, {}).update(v)
        if out:
            break
    # 기간 밖 값(화면 기본 2일치 등)은 버림
    lo, hi = pd.Timestamp(d0), _month_end(pd.Timestamp(d1)) if mode == "M" else pd.Timestamp(d1)
    return {k: {d: x for d, x in v.items() if lo - pd.offsets.MonthEnd(1) <= d <= hi} for k, v in out.items()}


def read_opinet_files(folder: Path, log=print) -> Dict[str, Dict[pd.Timestamp, float]]:
    """화면에서 'CSV저장'·'엑셀저장' 한 파일 (CSV·XLS·XLSX·HTML 표)."""
    allcols = {}
    for _, _, cols in OPINET_PAGES:
        allcols.update(cols)
    out: Dict[str, Dict[pd.Timestamp, float]] = {}
    folder = Path(folder)
    if not folder.exists():
        return out
    for p in sorted(folder.glob("*")):
        rows_list: List[List[List[str]]] = []
        try:
            if p.suffix.lower() == ".csv":
                for enc in ("utf-8-sig", "cp949", "euc-kr"):
                    try:
                        d = pd.read_csv(p, encoding=enc, header=None, dtype=str)
                        break
                    except Exception:  # noqa: BLE001
                        d = None
                if d is not None:
                    rows_list.append(d.fillna("").values.tolist())
            elif p.suffix.lower() in (".xls", ".xlsx", ".htm", ".html"):
                raw = p.read_bytes()
                if raw[:200].lstrip().lower().startswith((b"<", b"\xef\xbb\xbf<")):
                    txt = raw.decode("utf-8", errors="ignore")
                    if "�" in txt[:2000] or "<" not in txt:
                        txt = raw.decode("cp949", errors="ignore")
                    rows_list.extend(parse_tables(txt))
                else:
                    for _, d in pd.read_excel(p, sheet_name=None, header=None, dtype=str).items():
                        rows_list.append(d.fillna("").values.tolist())
        except Exception as e:  # noqa: BLE001
            log(f"  [opinet] {p.name} 읽기 실패: {type(e).__name__}: {e}")
            continue
        n0 = sum(len(v) for v in out.values())
        for rows in rows_list:
            for k, v in _table_series([[str(c) for c in r] for r in rows], allcols).items():
                out.setdefault(k, {}).update(v)
        log(f"  [opinet] 파일 {p.name}: 값 {sum(len(v) for v in out.values()) - n0}개")
    return out


def collect_opinet(sess: "Session", log, cfg: dict, last: Dict[str, pd.Timestamp]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """일간을 연 단위로 받는다 (엔진이 월평균·월말 값을 만든다). 일간이 안 되면 월간 한 번."""
    today = _dt.date.today()
    recs, info = [], []
    names = {}
    for kind, url, cols in OPINET_PAGES:
        codes = sorted({c for c, _ in cols.values()})
        lasts = [last.get(f"opinet|{c}") for c in codes]
        y0 = OPINET_START if any(x is None for x in lasts) else max(OPINET_START, min(lasts).year)
        got: Dict[str, Dict[pd.Timestamp, float]] = {}
        mode = cfg.get("OPINET_MODE", "D")
        if mode == "D":
            for y in range(y0, today.year + 1):
                d0, d1 = _dt.date(y, 1, 1), min(_dt.date(y, 12, 31), today)
                try:
                    part = _opinet_query(sess, url, cols, "D", d0, d1)
                except Exception as e:  # noqa: BLE001
                    log(f"  [opinet] {kind} {y} 실패: {type(e).__name__}: {e}")
                    part = {}
                n = sum(len(v) for v in part.values())
                if y == y0 and n == 0:
                    log(f"  [opinet] {kind} 일간 결과 없음 -> 월간으로")
                    mode = "M"
                    break
                for k, v in part.items():
                    got.setdefault(k, {}).update(v)
        if mode == "M":
            try:
                got = _opinet_query(sess, url, cols, "M", _dt.date(y0, 1, 1), today)
            except Exception as e:  # noqa: BLE001
                log(f"  [opinet] {kind} 월간 실패: {type(e).__name__}: {e}")
        fq = "D" if mode == "D" else "M"
        for code, v in got.items():
            nm = next(n for c, n in cols.values() if c == code)
            names[code] = (nm, fq, url)
            recs.append(pd.DataFrame({"series_id": f"opinet|{code}", "period_end": list(v.keys()), "value": list(v.values())}))
        log(f"  [opinet] {kind}: {', '.join(f'{k} {len(v)}' for k, v in got.items()) or '0'} ({'일간' if fq == 'D' else '월간'})")
    fv = read_opinet_files(Path(cfg.get("OPINET_DIR") or HERE / OPINET_DIR), log)
    for code, v in fv.items():
        recs.append(pd.DataFrame({"series_id": f"opinet|{code}", "period_end": list(v.keys()), "value": list(v.values())}))
        if code not in names:
            nm = next(n for _, _, cols in OPINET_PAGES for c, n in cols.values() if c == code)
            freq = "D" if any(d.day not in (28, 29, 30, 31) for d in v) else "M"
            names[code] = (nm, freq, "파일")
    for code, (nm, fq, url) in names.items():
        info.append({"series_id": f"opinet|{code}", "source": "opinet", "code": code, "name": nm, "grp": "국제 석유",
                     "unit": "USD/bbl", "freq": fq, "url": url,
                     "description": f"오피넷 국제 {'석유제품(싱가포르)' if 'crude' not in url else '원유'} 가격, {nm}"})
    return _cat(recs), pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 3. GuideTrends 중국 내수가 (현재값을 매일 쌓음)
# =============================================================================
def parse_gt(html: str) -> Tuple[Optional[pd.Timestamp], float, str]:
    t = _text(html)
    m = re.search(r"([\d][\d,]*(?:\.\d+)?)\s*CNY\s*/\s*TON", t, re.I)
    d = re.search(r"(?:업데이트됨|Updated|更新)\s*[:：]?\s*(\d{4}-\d{2}-\d{2})", t)
    title = re.search(r"(?is)<title>(.*?)</title>", html)
    nm = re.sub(r"\s*(가격|Price).*$", "", title.group(1)).strip() if title else ""
    return (pd.Timestamp(d.group(1)) if d else None), (_num(m.group(1)) if m else np.nan), nm


def collect_gt(sess: "Session", log, cfg: dict) -> Tuple[pd.DataFrame, pd.DataFrame]:
    recs, info, miss = [], [], []
    for cas, nm in cfg.get("GT_SPECS", GT_SPECS):
        url = GT_URL.format(cas=cas)
        try:
            r = sess.get(url, ok404=True, pause=0.8)
            if r.status_code in (404, 410):
                miss.append(nm)
                continue
            d, v, title = parse_gt(r.text)
        except Exception as e:  # noqa: BLE001
            log(f"  [gt] {nm} {cas} 실패: {type(e).__name__}: {e}")
            continue
        if d is None or not np.isfinite(v):
            miss.append(nm)
            continue
        recs.append(pd.DataFrame({"series_id": [f"gt|{cas}"], "period_end": [d], "value": [v]}))
        info.append({"series_id": f"gt|{cas}", "source": "gt", "code": cas, "name": nm, "grp": "중국 내수",
                     "unit": "CNY/톤", "freq": "D", "url": url,
                     "description": f"GuideTrends 중국 내수 {title or nm} (증치세 포함, 현재값을 매일 쌓음)"})
    log(f"  [gt] {len(recs)}개 품목" + (f", 화면에 없음 {len(miss)}개 ({', '.join(miss[:8])})" if miss else ""))
    return _cat(recs), pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 4. 애널리스트 과거 자료 파일 (지표상회 엑셀, 증권사 Weekly)
# =============================================================================
def import_jipyo(path, sheet: str = JIPYO_SHEET) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """지표상회 '11-1.정유_화학데이터': '월' 머리글 줄 아래 월말 날짜 행. 같은 이름이 두 번이면 두 번째에 '(관세청)'."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet] if sheet in wb.sheetnames else next(w for w in wb.worksheets if "정유" in w.title and "데이터" in w.title)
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


def import_kb(path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """증권사 Weekly 'data' 시트: 7행 이름, 8행 기준, 9행 블룸버그 코드, 10행부터 날짜(엑셀 일련번호)·값."""
    p = Path(path)
    if p.suffix.lower() == ".xls":
        import xlrd
        sh = xlrd.open_workbook(str(p)).sheet_by_name("data")
        grid = [sh.row_values(r) for r in range(sh.nrows)]
    else:
        d = pd.read_excel(p, sheet_name="data", header=None)
        grid = d.where(pd.notna(d), "").values.tolist()
    known = ("Naphtha", "Ethylene", "Propylene", "Benzene", "Butadiene", "PX", "SM")
    name_r = max(range(min(20, len(grid))), key=lambda i: sum(1 for c in grid[i] if str(c).strip() in known))
    names, basis, tick = grid[name_r], grid[name_r + 1], grid[name_r + 2]
    up = grid[name_r - 1]
    body = [r for r in grid[name_r + 3:] if isinstance(r[0], (int, float)) and r[0] > 30000]
    dates = pd.to_datetime([r[0] for r in body], unit="D", origin="1899-12-30")
    recs, info = [], []
    for j in range(1, len(names)):
        nm = str(names[j]).strip() or str(up[j]).strip()
        if not nm:
            continue
        vals = pd.to_numeric(pd.Series([r[j] if j < len(r) else None for r in body], index=dates), errors="coerce")
        vals = vals[vals.notna() & (vals != 0)]
        vals = vals[~vals.index.duplicated(keep="last")]
        if len(vals) < 10:
            continue
        sid = f"kb|{j}|{nm}"[:120]
        recs.append(pd.DataFrame({"series_id": sid, "period_end": vals.index, "value": vals.values}))
        info.append({"series_id": sid, "source": "kb", "code": str(tick[j])[:80], "name": nm,
                     "grp": "스프레드" if j >= 50 else "가격", "unit": "", "freq": "D", "url": p.name[:300],
                     "description": f"Weekly data 열 {j}: {nm} {str(basis[j]).strip()}".strip()[:300]})
    return _cat(recs), pd.DataFrame(info, columns=INFO_COLS)


def import_file(path, engine=None, write: bool = True, log=print) -> pd.DataFrame:
    """파일 종류를 보고 지표상회(xlsx, '정유_화학데이터' 시트) 또는 Weekly(xls/xlsx, 'data' 시트)로 읽어 저장."""
    p = Path(path)
    kind = None
    if p.suffix.lower() == ".xlsx":
        import openpyxl
        sn = openpyxl.load_workbook(p, read_only=True).sheetnames
        kind = "jipyo" if any("정유" in s and "데이터" in s for s in sn) else ("kb" if "data" in sn else None)
    elif p.suffix.lower() == ".xls":
        kind = "kb"
    if kind is None:
        raise ValueError(f"{p.name}: 지표상회('정유_화학데이터' 시트) 또는 Weekly('data' 시트) 파일이 아님")
    recs, info = import_jipyo(p) if kind == "jipyo" else import_kb(p)
    log(f"  [{kind}] {p.name}: 시리즈 {recs['series_id'].nunique() if len(recs) else 0}개, 값 {len(recs):,}개 "
        f"({recs['period_end'].min():%Y-%m}~{recs['period_end'].max():%Y-%m})" if len(recs) else f"  [{kind}] {p.name}: 값 없음")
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
    """수집 + (write=True 이고 engine 이 있으면) 저장. 반환: long (series_id, period_end, value), .attrs['info'], ['status']."""
    cfg = cfg or {}
    sources = list(sources or SOURCES)
    sess = Session(log)
    last = last_dates(engine) if engine is not None else {}
    parts, infos, status = [], [], {}
    for src in sources:
        t0 = time.time()
        try:
            if src == "opinet":
                r, i = collect_opinet(sess, log, cfg, last)
            elif src == "gt":
                r, i = collect_gt(sess, log, cfg)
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
    """사이트 구조 점검: 폼·결과 원문을 저장하고 읽은 결과를 보여 준다 (DB 에 쓰지 않음)."""
    cfg = cfg or {}
    out_dir = Path(out_dir or HERE / "_probe")
    out_dir.mkdir(parents=True, exist_ok=True)
    log(f"수집기 {Path(__file__).name}")
    sess = Session(log)
    today = _dt.date.today()
    for kind, url, cols in OPINET_PAGES:
        try:
            page = sess.get(url).text
            (out_dir / f"opinet_{kind}_page.html").write_text(page, encoding="utf-8")
            forms = parse_forms(page)
            log(f"[opinet] {kind}: 폼 {len(forms)}개 " + "; ".join(
                f"{f['method']} {f['action'] or '(같은 주소)'} 칸 {len(f['fields'])}" for f in forms))
            for mode, d0 in (("D", today - _dt.timedelta(days=20)), ("M", _dt.date(today.year - 1, 1, 1))):
                got = _opinet_query(sess, url, cols, mode, d0, today, save_dir=out_dir, tag=kind)
                log(f"  {mode}: " + (", ".join(f"{k} {len(v)}개 (마지막 {max(v):%Y-%m-%d} {v[max(v)]:.2f})"
                                               for k, v in got.items()) or "값 없음 -> _probe 의 opinet_*.html 공유 부탁"))
        except Exception as e:  # noqa: BLE001
            log(f"[opinet] {kind} 실패: {type(e).__name__}: {e}")
    for cas, nm in GT_SPECS[:3]:
        try:
            r = sess.get(GT_URL.format(cas=cas), ok404=True)
            (out_dir / f"gt_{cas}.html").write_text(r.text, encoding="utf-8")
            d, v, title = parse_gt(r.text)
            log(f"[gt] {nm} {cas}: 응답 {r.status_code}, '{title}' {v} CNY/톤 ({d.date() if d is not None else '날짜 없음'})")
        except Exception as e:  # noqa: BLE001
            log(f"[gt] {nm} 실패: {type(e).__name__}: {e}")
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
    ap = argparse.ArgumentParser(description="석유화학 가격 원자료 수집 v1 (오피넷 국제 석유제품·원유, GuideTrends, 애널리스트 파일)")
    ap.add_argument("--only", default=None, help="opinet,gt 중 쉼표로")
    ap.add_argument("--import", dest="imp", nargs="*", default=None, help="지표상회 xlsx 또는 Weekly xls 경로")
    ap.add_argument("--probe", action="store_true", help="사이트 구조 점검 (DB 에 쓰지 않음)")
    ap.add_argument("--db-url", default=None)
    ap.add_argument("--dry-run", action="store_true", help="DB 에 쓰지 않음")
    a = ap.parse_args()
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
