# -*- coding: utf-8 -*-
"""
dart_report_collector_v1.py
DART 정기보고서(사업, 반기, 분기) 원문을 받아 목차별 텍스트로 investar DB 에 저장한다.

흐름
  1. 종목 표     korea_dart_corp_master -> gl_security_master
  2. 보고서 목록  list.json             -> kr_dart_report (status = 'listed')
  3. 원문        document.xml (ZIP)    -> {RAW_DIR}/{종목코드}/{접수연도}/{접수번호}.zip
  4. 목차 분할    ZIP 안의 본문 XML      -> kr_dart_report_section, kr_dart_report (status = 'ok')
  실행할 때마다 gl_collect_log 에 한 줄씩 기록한다.

원문을 일반 XML 해석기로 읽지 않는 이유
  DART 원문에는 <시장 동향> 같은 꺾쇠 문구, 그냥 쓴 &, 겹친 따옴표, 인코딩 표기 오류가 섞여 있다.
  일반 해석기는 멈추거나 내용을 조용히 빠뜨린다. 여기서는 아는 태그만 태그로 보고 나머지는 모두 본문으로 남긴다.
  저장한 글자 수를 원문 글자 수와 대조해 coverage 로 남긴다.

다시 실행해도 안전하다: 이미 끝난 보고서는 건너뛰고, 받은 ZIP 은 다시 받지 않는다.
Python 3.9 / pandas 1.5 / SQLAlchemy 1.4, 2.0
"""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import html
import io
import re
import threading
import time
import uuid
import zipfile
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd
import requests
from sqlalchemy import bindparam, text

VERSION = "dart_report_collector_v1"
PARSER = "p1"
API = "https://opendart.fss.or.kr/api"
VIEWER = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="

T_SEC, T_LOG = "gl_security_master", "gl_collect_log"
T_REP, T_TXT = "kr_dart_report", "kr_dart_report_section"

TEST_30 = ["005930", "000660", "005380", "035420", "051910", "068270", "005490", "012330", "006400", "207940",
           "035720", "090430", "278470", "042700", "012450", "329180", "010120", "003670", "097950", "271560",
           "105560", "032830", "247540", "196170", "067310", "145020", "058470", "214150", "041510", "003350"]


def now() -> dt.datetime:
    """한국 시각"""
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).replace(tzinfo=None, microsecond=0)


# =============================================================================
# 1. 원문 해석
# =============================================================================
KNOWN = ("A APPENDIX BODY BR COL COLGROUP COMMENT COMPANY-NAME CORRECTION COVER COVER-TITLE DOCUMENT DOCUMENT-HEADER "
         "DOCUMENT-NAME EXTRACTION FILENAME FORMULA-VERSION IMAGE IMG IMG-CAPTION INSERTION LIBRARY LIBRARYLIST P PGBRK "
         "SECTION-1 SECTION-2 SECTION-3 SECTION-4 SECTION-5 SPAN SUMMARY TABLE TABLE-GROUP TBODY TD TE TFOOT TH THEAD "
         "TITLE TOC TR TU WARNING").split()
ATTR = re.compile(r'([A-Za-z_:][\w:.-]*)\s*=\s*"([^"<]*)"')
LINE = "\n"


def decode(raw: bytes) -> Tuple[str, str]:
    """표기된 인코딩을 믿지 않고 utf-8, cp949 순서로 시도한다."""
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    for enc in ("utf-8", "cp949"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            pass
    u, c = raw.decode("utf-8", "replace"), raw.decode("cp949", "replace")
    return (u, "utf-8?") if u.count("\ufffd") <= c.count("\ufffd") else (c, "cp949?")


def _extra_tags(s: str) -> List[str]:
    """목록에 없지만 닫는 태그까지 짝이 맞는 영문 대문자 이름은 태그로 인정한다. 이름은 기록에 남긴다."""
    opened = Counter(re.findall(r"<([A-Z][A-Z0-9-]*)(?=[\s>/])", s))
    closed = Counter(re.findall(r"</([A-Z][A-Z0-9-]*)\s*>", s))
    return [t for t in opened if t not in KNOWN and closed.get(t, 0) and closed[t] >= opened[t] * 0.5]


def _tag_regex(names: Iterable[str]) -> "re.Pattern[str]":
    alt = "|".join(sorted((re.escape(n) for n in names), key=len, reverse=True))
    # 속성 안에 > 가 있을 수 있어 따옴표 속성을 먼저 읽고, 그래도 안 맞으면 > 까지 읽는다
    return re.compile(r"<(/?)(" + alt + r")(?=[\s>/])((?:\s+[\w:.-]+\s*=\s*\"[^\"<]*\")*\s*/?|[^<>]*)>"
                      r"|<\?[^>]*\?>|<!--.*?-->", re.S)


def _clean(s: str) -> str:
    s = re.sub(r"&(?:amp;)?cr;", LINE, s)
    s = html.unescape(s)
    return s.replace("\u00a0", " ").replace("\u200b", "").replace("\r", "")


def _dense(s: str) -> int:
    """공백을 뺀 글자 수"""
    return len(re.sub(r"\s+", "", s))


class _Section:
    __slots__ = ("level", "title", "assoc", "lines", "prose", "rows")

    def __init__(self, level: int, title: str, assoc: str):
        self.level, self.title, self.assoc = level, title, assoc
        self.lines: List[str] = []
        self.prose = 0
        self.rows = 0


def parse_document(raw: bytes) -> Dict[str, Any]:
    """본문 XML -> 목차별 텍스트. 표는 '칸 | 칸' 한 줄로 바꾼다. 각 목차에는 자기 글만 담고 하위 목차 글은 담지 않는다."""
    s, enc = decode(raw)
    extra = _extra_tags(s)
    rx = _tag_regex(KNOWN + extra)
    head = {"doc_name": "", "acode": "", "company": "", "corp_code": ""}
    m = re.search(r"<DOCUMENT-NAME([^<>]*)>(.*?)</DOCUMENT-NAME>", s, re.S)
    if m:
        head["doc_name"], head["acode"] = _clean(m.group(2)).strip(), dict(ATTR.findall(m.group(1))).get("ACODE", "")
    m = re.search(r"<COMPANY-NAME([^<>]*)>(.*?)</COMPANY-NAME>", s, re.S)
    if m:
        head["company"], head["corp_code"] = _clean(m.group(2)).strip(), dict(ATTR.findall(m.group(1))).get("AREGCIK", "")
    b = re.search(r"<BODY(?=[\s>])[^<>]*>", s)
    body = s[b.end():] if b else s

    cur = _Section(1, "표지", "COVER")
    secs = [cur]
    para: List[str] = []
    rows: List[List[str]] = []                 # 겹친 표를 위한 TR 스택
    cells: List[List[str]] = []                # 겹친 칸을 위한 스택
    title: Optional[List[str]] = None
    title_attr: Dict[str, str] = {}
    depth = group = tdepth = n_title = n_cell_tag = n_cell = 0
    seen = kept = 0

    def put(t: str) -> None:
        if title is not None:
            title.append(t)
        elif cells:
            cells[-1].append(t)
        else:
            para.append(t)

    def flush() -> None:
        nonlocal kept
        t = "".join(para)
        para.clear()
        for ln in t.split(LINE):
            ln = re.sub(r"[ \t\u3000]+", " ", ln).strip()
            if ln:
                cur.lines.append(ln)
                d = _dense(ln)
                cur.prose += d
                kept += d

    def end_cell() -> None:
        nonlocal kept, n_cell
        t = re.sub(r"\s+", " ", "".join(cells.pop())).strip()
        n_cell += 1
        kept += _dense(t)
        if rows:
            rows[-1].append(t.replace("|", "/"))
        elif t:
            cur.lines.append(t)

    def end_row() -> None:
        nonlocal kept
        r = rows.pop()
        if any(r):
            line = " | ".join(r)
            if cells:                          # 표 안의 표: 바깥 칸의 글로 넣는다. 바깥 칸에서 다시 세므로 여기 몫은 뺀다
                kept -= _dense(line)
                cells[-1].append(" " + line + " ")
            else:
                cur.lines.append(line)
                cur.rows += 1

    def end_level() -> None:
        """가장 안쪽 줄을 닫는다. 닫히지 않은 칸이 있으면 함께 닫는다."""
        if len(cells) >= len(rows):
            end_cell()
        end_row()

    pos = 0
    for m in rx.finditer(body):
        if m.start() > pos:
            t = _clean(body[pos:m.start()])
            if t:
                seen += _dense(t)
                put(t)
        pos = m.end()
        close, tag, attr = m.group(1), m.group(2), m.group(3) or ""
        if tag is None:
            continue
        selfclose = attr.rstrip().endswith("/")
        if tag == "TITLE":
            if not close and not selfclose:
                flush()
                title, title_attr = [], dict(ATTR.findall(attr))
            elif close and title is not None:
                t = re.sub(r"\s+", " ", "".join(title)).strip()
                title = None
                kept += _dense(t)
                if title_attr.get("ATOC", "").upper() == "Y" and t:
                    n_title += 1
                    cur = _Section(max(1, depth + (1 if group and depth else 0)), t[:300], title_attr.get("AASSOCNOTE", ""))
                    secs.append(cur)
                    if len(t) > 300:
                        cur.lines.append(t)
                elif t:
                    cur.lines.append(t)
                    cur.prose += _dense(t)
        elif tag.startswith("SECTION-"):
            flush()
            depth = max(0, depth - 1) if close else (depth if selfclose else depth + 1)
        elif tag == "TABLE-GROUP":
            flush()
            group = max(0, group - 1) if close else (group if selfclose else group + 1)
        elif tag == "TABLE":
            if not close:
                if title is None and not cells:
                    flush()
                tdepth += 0 if selfclose else 1
            else:
                while rows and len(rows) >= max(1, tdepth):
                    end_level()
                tdepth = max(0, tdepth - 1)
        elif tag == "TR":
            if not close:
                while rows and len(rows) >= max(1, tdepth):       # 앞 줄이 닫히지 않음
                    end_level()
                if not cells:
                    flush()
                if not selfclose:
                    rows.append([])
            elif rows:
                end_level()
        elif tag in ("TD", "TH", "TE", "TU"):
            if not close:
                n_cell_tag += 1
                while cells and len(cells) >= len(rows):          # 앞 칸이 닫히지 않음
                    end_cell()
                if not cells:
                    flush()
                cells.append([])
                if selfclose:
                    end_cell()
            elif cells:
                end_cell()
        elif tag in ("P", "BR", "PGBRK", "COVER-TITLE", "LIBRARY", "CORRECTION", "IMG-CAPTION", "THEAD", "TBODY"):
            if title is not None:
                title.append(" ")
            elif cells:
                cells[-1].append(" ")
            else:
                flush()
    if pos < len(body):
        t = _clean(body[pos:])
        seen += _dense(t)
        put(t)
    if title:
        para.append("".join(title))
        title = None
    while rows:
        end_level()
    while cells:
        end_cell()
    flush()

    out, path = [], []
    for sec in secs:
        path = path[:sec.level - 1] + [sec.title]
        body_text = LINE.join(sec.lines)
        out.append({"level": sec.level, "title": sec.title, "path": " > ".join(path)[:1000], "assoc": sec.assoc,
                    "text": body_text, "prose": sec.prose, "rows": sec.rows, "_path": list(path)})
    if not out[0]["text"]:
        out.pop(0)
    prev = ""
    for i, d in enumerate(out, 1):
        d["seq"] = i
        d["code"] = section_code(d.pop("_path"))
        if d["code"] == "FINANCE.OTHER" and prev in ("FINANCE.CNOTE", "FINANCE.NOTE"):
            d["code"] = prev                   # 주석 소제목이 주석과 같은 단계로 적힌 경우
        prev = d["code"]
    cov = kept / seen if seen else 0.0
    raw_titles = len(re.findall(r"<TITLE\b[^<>]*ATOC\s*=\s*\"Y\"", body, re.I))
    note = []
    if extra:
        note.append("새 태그 " + ",".join(extra[:10]))
    if enc.endswith("?"):
        note.append("깨진 글자 있음")
    if n_cell != n_cell_tag:
        note.append(f"표 칸 {n_cell_tag} 중 {n_cell}")
    return {"head": head, "encoding": enc, "sections": out, "coverage": round(cov, 5), "n_title": n_title,
            "raw_titles": raw_titles, "note": "; ".join(note)}


# ---- 목차 표준 코드: 서식 연도가 달라도 같은 이름으로 찾기 위한 것 ----
CHAPTER = [("CORRECTION", r"정정신고"), ("CEO", r"대표이사등의확인"), ("COMPANY", r"회사의개요"), ("BUSINESS", r"사업의내용"),
           ("FINANCE", r"재무에관한"), ("MDNA", r"경영진단"), ("AUDIT", r"감사의견|감사인의"), ("BOARD", r"이사회|회사의기관"),
           ("HOLDER", r"주주에관한"), ("STAFF", r"임원및직원"), ("AFFILIATE", r"계열회사"),
           ("RELATED", r"대주주등과|이해관계자"), ("PROTECT", r"투자자보호"), ("DETAIL", r"상세표"), ("EXPERT", r"전문가의확인"),
           ("COVER", r"^표지$|사업보고서$|반기보고서$|분기보고서$")]
SUB = {
    "BUSINESS": [("OVERVIEW", r"사업의개요"), ("PRODUCT", r"주요제품|영업의?현황|영업종류"), ("RAW", r"원재료|생산설비|영업설비"),
                 ("SALES", r"매출및수주|매출에관한|수주상황"), ("RISK", r"위험관리|파생"), ("RND", r"주요계약|연구개발"),
                 ("ETC", r"기타참고|재무건전성")],
    "FINANCE": [("SUMMARY", r"요약(연결)?재무정보"), ("CNOTE", r"연결재무제표주석$"), ("NOTE", r"재무제표주석$"),
                ("CFS", r"연결재무제표$"), ("FS", r"재무제표$"), ("DIVIDEND", r"배당에관한"), ("FUNDING", r"자금조달|증권의발행을"),
                ("ETC", r"기타재무에관한")],
    "COMPANY": [("OVERVIEW", r"회사의개요"), ("HISTORY", r"연혁"), ("CAPITAL", r"자본금"), ("SHARES", r"주식의총수"),
                ("VOTE", r"의결권"), ("ARTICLES", r"정관")],
    "PROTECT": [("PROGRESS", r"진행|변경사항"), ("CONTINGENT", r"우발"), ("SANCTION", r"제재"), ("EVENT", r"작성기준일|이후발생")],
}


def section_code(path: Sequence[str]) -> str:
    """목차 경로 -> 'BUSINESS.SALES' 같은 코드. 못 찾으면 'ETC'."""
    t = [re.sub(r"[\s【】\[\]·ㆍ]+", "", p) for p in path]
    ch = next((c for c, p in CHAPTER if re.search(p, t[0])), "ETC")
    if len(t) == 1 or ch not in SUB:
        return ch
    sub = next((c for c, p in SUB[ch] if re.search(p, t[1])), "OTHER")
    return f"{ch}.{sub}"


def pick_main(zf: zipfile.ZipFile, rcept_no: str) -> str:
    """ZIP 에서 보고서 본문 파일을 고른다. 첨부 감사보고서(_00760, _00761)는 고르지 않는다."""
    names = [n for n in zf.namelist() if n.lower().endswith(".xml")]
    for n in names:
        if Path(n).stem == rcept_no:
            return n
    rest = [n for n in names if not re.search(r"_\d{5}$", Path(n).stem)] or names
    if not rest:
        raise ValueError("ZIP 안에 XML 이 없습니다: " + ", ".join(zf.namelist()[:5]))
    return max(rest, key=lambda n: zf.getinfo(n).file_size)


# =============================================================================
# 2. DART 요청
# =============================================================================
class StopCollect(RuntimeError):
    """계속해도 소용없는 상황 (한도 초과, 키 오류, 점검)"""


STOP = {"010": "등록되지 않은 인증키", "011": "사용할 수 없는 인증키", "012": "접근할 수 없는 IP", "020": "오늘 요청 한도 초과",
        "021": "조회 회사 수 초과", "800": "DART 시스템 점검 중", "901": "인증키 사용 기간 만료"}


class Dart:
    def __init__(self, key: str, max_calls: int = 18000, timeout: int = 180):
        if not key or len(str(key).strip()) != 40:
            raise ValueError("DART 인증키는 40자리입니다. DATA/KEYS.py 의 'DART' 값을 확인하세요.")
        self._key, self.max_calls, self.timeout = str(key).strip(), max_calls, timeout
        self.calls, self._lock, self._local = 0, threading.Lock(), threading.local()

    def hide(self, s: Any) -> str:
        """오류 문구에 인증키가 남지 않게 지운다."""
        return str(s).replace(self._key, "***")

    def _get(self, path: str, params: Dict[str, Any]) -> requests.Response:
        if not hasattr(self._local, "s"):
            self._local.s = requests.Session()
        last = ""
        for i in range(3):
            with self._lock:
                if self.calls >= self.max_calls:
                    raise StopCollect(f"정해 둔 요청 상한 {self.max_calls:,}건에 도달")
                self.calls += 1
            try:
                r = self._local.s.get(f"{API}/{path}", params=dict(params, crtfc_key=self._key), timeout=(10, self.timeout))
                if r.status_code == 200:
                    return r
                last = f"HTTP {r.status_code}"
            except requests.RequestException as e:
                last = self.hide(f"{type(e).__name__}: {e}")
            time.sleep(2 * (i + 1))
        raise RuntimeError(f"DART 응답 실패: {last[:300]}")

    def list_page(self, **params) -> Dict[str, Any]:
        j = self._get("list.json", params).json()
        st = str(j.get("status"))
        if st in STOP:
            raise StopCollect(f"{STOP[st]} (코드 {st})")
        if st not in ("000", "013"):
            raise RuntimeError(f"목록 조회 오류 {st}: {j.get('message')}")
        return j

    def document(self, rcept_no: str) -> bytes:
        raw = self._get("document.xml", {"rcept_no": rcept_no}).content
        if raw[:2] == b"PK":
            return raw
        t = decode(raw[:3000])[0]
        m = re.search(r"<status>\s*(\d+)", t) or re.search(r'"status"\s*:\s*"(\d+)"', t)
        st = m.group(1) if m else "?"
        if st in STOP:
            raise StopCollect(f"{STOP[st]} (코드 {st})")
        if st in ("013", "014"):
            raise FileNotFoundError(f"원문 파일 없음 (코드 {st})")
        raise RuntimeError(f"원문이 ZIP 이 아님 (코드 {st})")


# =============================================================================
# 3. DB
# =============================================================================
DDL = {
    T_SEC: f"""CREATE TABLE IF NOT EXISTS {T_SEC} (
        security_id VARCHAR(20) NOT NULL, country CHAR(2) NOT NULL, ticker VARCHAR(12) NOT NULL, corp_code VARCHAR(12),
        name VARCHAR(200), market VARCHAR(20), fiscal_month INT, is_listed INT, source VARCHAR(60),
        first_collected_at DATETIME, last_collected_at DATETIME, PRIMARY KEY (security_id))""",
    T_LOG: f"""CREATE TABLE IF NOT EXISTS {T_LOG} (
        run_id VARCHAR(40) NOT NULL, collector VARCHAR(60) NOT NULL, started_at DATETIME, ended_at DATETIME,
        status VARCHAR(20), n_new INT, n_fail INT, n_calls INT, message VARCHAR(1000), PRIMARY KEY (run_id))""",
    T_REP: f"""CREATE TABLE IF NOT EXISTS {T_REP} (
        rcept_no VARCHAR(14) NOT NULL, corp_code VARCHAR(12) NOT NULL, ticker VARCHAR(12), corp_name VARCHAR(200),
        report_nm VARCHAR(200), reprt_code VARCHAR(5), period_end DATE, freq CHAR(1), rcept_dt DATE,
        is_correction INT, original_rcept_no VARCHAR(14), status VARCHAR(10) NOT NULL, tries INT, file_path VARCHAR(300),
        file_bytes BIGINT, seconds DOUBLE, encoding VARCHAR(10), n_section INT, n_char BIGINT, coverage DOUBLE,
        parser VARCHAR(10), note VARCHAR(500), first_collected_at DATETIME, last_collected_at DATETIME,
        PRIMARY KEY (rcept_no))""",
    T_TXT: f"""CREATE TABLE IF NOT EXISTS {T_TXT} (
        rcept_no VARCHAR(14) NOT NULL, seq INT NOT NULL, section_code VARCHAR(30) NOT NULL, level INT, title VARCHAR(300),
        path VARCHAR(1000), assoc VARCHAR(40), text LONGTEXT, n_char INT, n_prose INT, n_table_row INT, text_hash CHAR(64),
        collected_at DATETIME, PRIMARY KEY (rcept_no, seq))""",
}
INDEX = [("ix_sec_ticker", T_SEC, "ticker"), ("ix_rep_ticker", T_REP, "ticker, period_end"),
         ("ix_rep_status", T_REP, "status"), ("ix_txt_code", T_TXT, "section_code")]


def ensure_tables(engine) -> None:
    my = engine.dialect.name in ("mysql", "mariadb")
    with engine.begin() as c:
        for t, q in DDL.items():
            c.execute(text(q + (" ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci" if my else "")))
        for nm, t, cols in INDEX:
            if my:
                has = c.execute(text("SELECT COUNT(*) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE() "
                                     "AND TABLE_NAME = :t AND INDEX_NAME = :i"), {"t": t, "i": nm}).scalar()
                if not has:
                    c.execute(text(f"CREATE INDEX {nm} ON {t} ({cols})"))
            else:
                c.execute(text(f"CREATE INDEX IF NOT EXISTS {nm} ON {t} ({cols})"))


def read(engine, q: str, **p) -> pd.DataFrame:
    binds = [bindparam(k, expanding=True) for k, v in p.items() if isinstance(v, (list, tuple, set))]
    stmt = text(q).bindparams(*binds) if binds else text(q)
    with engine.connect() as c:
        r = c.execute(stmt, {k: list(v) if isinstance(v, (tuple, set)) else v for k, v in p.items()})
        return pd.DataFrame(r.fetchall(), columns=list(r.keys()))


def sync_security_master(engine) -> pd.DataFrame:
    """korea_dart_corp_master 를 읽어 한국 종목을 gl_security_master 에 넣거나 고친다. 원래 표는 읽기만 한다."""
    m = read(engine, "SELECT corp_code, stock_code, corp_name, stock_name, corp_cls, acc_mt FROM korea_dart_corp_master")
    m["ticker"] = m["stock_code"].fillna("").astype(str).str.strip().str.upper()
    m = m[m["ticker"].str.fullmatch(r"[0-9A-Z]{6}") & (m["ticker"] != "000000")].copy()
    m["cls"] = m["corp_cls"].fillna("").astype(str).str.strip()
    m["listed"] = m["cls"].isin(["Y", "K", "N"]).astype(int)
    m = m.sort_values(["ticker", "listed", "corp_code"]).drop_duplicates("ticker", keep="last")
    old = read(engine, f"SELECT security_id, corp_code, name, market, fiscal_month, is_listed FROM {T_SEC} WHERE country = 'KR'")
    old = {r.security_id: (r.corp_code, r.name_, r.market, r.fiscal_month, r.is_listed)
           for r in old.rename(columns={"name": "name_"}).itertuples()}
    mk, ts, ins, upd = {"Y": "KOSPI", "K": "KOSDAQ", "N": "KONEX"}, now(), [], []
    for r in m.itertuples():
        nm = str(r.stock_name or "").strip() or str(r.corp_name or "").strip()
        am = re.sub(r"\D", "", str(r.acc_mt or ""))
        v = (str(r.corp_code).strip().zfill(8), nm, mk.get(r.cls, "OTHER"), int(am) if am and 1 <= int(am) <= 12 else 12, int(r.listed))
        sid = "KR:" + r.ticker
        d = dict(id=sid, t=r.ticker, c=v[0], n=v[1], m=v[2], f=v[3], l=v[4], s="korea_dart_corp_master", ts=ts)
        if sid not in old:
            ins.append(d)
        elif old[sid] != v:
            upd.append(d)
    with engine.begin() as c:
        if ins:
            c.execute(text(f"INSERT INTO {T_SEC} (security_id, country, ticker, corp_code, name, market, fiscal_month, is_listed, "
                           "source, first_collected_at, last_collected_at) VALUES (:id,'KR',:t,:c,:n,:m,:f,:l,:s,:ts,:ts)"), ins)
        if upd:
            c.execute(text(f"UPDATE {T_SEC} SET corp_code=:c, name=:n, market=:m, fiscal_month=:f, is_listed=:l, "
                           "last_collected_at=:ts WHERE security_id=:id"), upd)
    print(f"[종목 표] {len(m):,}종목 (새로 {len(ins):,}, 변경 {len(upd):,})")
    return read(engine, f"SELECT ticker, corp_code, name, market, fiscal_month, is_listed FROM {T_SEC} WHERE country = 'KR'")


# =============================================================================
# 4. 보고서 목록
# =============================================================================
NAME_RX = re.compile(r"(사업|반기|분기)보고서\s*\((\d{4})\.(\d{2})\)")


def parse_report_name(nm: str, fiscal_month: int = 12) -> Optional[Dict[str, Any]]:
    """'[기재정정]분기보고서 (2026.09)' -> 종류, 기준일, 정정 여부. 정기보고서가 아니면 None"""
    m = NAME_RX.search(nm or "")
    if not m or not 1 <= int(m.group(3)) <= 12:
        return None
    y, mo = int(m.group(2)), int(m.group(3))
    code = {"사업": "11011", "반기": "11012"}.get(m.group(1))
    if code is None:
        code = "11013" if (mo - fiscal_month) % 12 <= 5 else "11014"
    return {"reprt_code": code, "period_end": dt.date(y, mo, calendar.monthrange(y, mo)[1]),
            "is_correction": int("정정" in nm.split("보고서")[0])}


def collect_list(engine, api: Dart, targets: pd.DataFrame, start: dt.date, end: dt.date) -> int:
    """회사별 정기보고서 목록을 받아 새 보고서만 status='listed' 로 넣는다."""
    have = set(read(engine, f"SELECT rcept_no FROM {T_REP}")["rcept_no"])
    new, fail, total = [], [], 0

    def save() -> None:
        nonlocal total
        if new:
            with engine.begin() as c:
                c.execute(text(f"INSERT INTO {T_REP} (rcept_no, corp_code, ticker, corp_name, report_nm, reprt_code, period_end, freq, "
                               "rcept_dt, is_correction, status, tries, first_collected_at, last_collected_at) VALUES (:rcept_no, "
                               ":corp_code, :ticker, :corp_name, :report_nm, :reprt_code, :period_end, 'Q', :rcept_dt, :is_correction, "
                               "'listed', 0, :ts, :ts)"), new)
            total += len(new)
            new.clear()

    try:
        for i, r in enumerate(targets.itertuples(), 1):
            try:
                page = 1
                while True:
                    j = api.list_page(corp_code=r.corp_code, bgn_de=f"{start:%Y%m%d}", end_de=f"{end:%Y%m%d}", pblntf_ty="A",
                                      last_reprt_at="N", page_no=page, page_count=100)
                    for x in j.get("list", []):
                        p = parse_report_name(x.get("report_nm", ""), int(r.fiscal_month))
                        if p and x["rcept_no"] not in have:
                            have.add(x["rcept_no"])
                            new.append(dict(p, rcept_no=x["rcept_no"], corp_code=r.corp_code, ticker=r.ticker,
                                            corp_name=x.get("corp_name", ""), report_nm=x["report_nm"].strip(),
                                            rcept_dt=dt.datetime.strptime(x["rcept_dt"], "%Y%m%d").date(), ts=now()))
                    if page >= int(j.get("total_page") or 1):
                        break
                    page += 1
            except StopCollect:
                raise
            except Exception as e:
                fail.append(f"{r.ticker} {api.hide(e)[:120]}")
            if i % 200 == 0:
                save()
                print(f"  목록 {i:,}/{len(targets):,}")
    finally:                                   # 한도에 걸려 멈춰도 받은 목록은 남긴다
        save()
        link_corrections(engine)
    print(f"[목록] {len(targets):,}개 회사, 새 보고서 {total:,}건" + (f", 목록 실패 {len(fail)}개 회사" if fail else ""))
    for f in fail[:10]:
        print("  실패:", f)
    return len(fail)


def link_corrections(engine) -> None:
    """정정 보고서에 처음 낸 보고서의 접수번호를 적는다."""
    d = read(engine, f"SELECT rcept_no, corp_code, reprt_code, period_end, is_correction, original_rcept_no FROM {T_REP}")
    d = d.sort_values("rcept_no")
    k = ["corp_code", "reprt_code", "period_end"]
    first = d[d["is_correction"] == 0].drop_duplicates(k)[k + ["rcept_no"]].rename(columns={"rcept_no": "orig"})
    x = d[(d["is_correction"] == 1) & d["original_rcept_no"].isna()].merge(first, on=k)
    x = x[x["orig"] < x["rcept_no"]]
    if len(x):
        with engine.begin() as c:
            c.execute(text(f"UPDATE {T_REP} SET original_rcept_no = :o WHERE rcept_no = :r"),
                      [{"o": a, "r": b} for a, b in zip(x["orig"], x["rcept_no"])])


# =============================================================================
# 5. 원문 받기, 나누기, 저장
# =============================================================================
def _good_zip(p: Path) -> bool:
    try:
        with zipfile.ZipFile(p) as z:
            return z.testzip() is None
    except Exception:
        return False


def fetch_and_parse(api: Optional[Dart], raw_dir: Path, rel: str, rcept_no: str) -> Dict[str, Any]:
    p = raw_dir / rel
    t0, down = time.time(), False
    if not (p.exists() and _good_zip(p)):
        if api is None:
            raise FileNotFoundError("보관된 ZIP 이 없습니다")
        raw = api.document(rcept_no)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        tmp.write_bytes(raw)
        if not _good_zip(tmp):
            tmp.unlink()
            raise RuntimeError("받은 ZIP 이 손상됨")
        tmp.replace(p)
        down = True
    sec = time.time() - t0
    with zipfile.ZipFile(p) as z:
        d = parse_document(z.read(pick_main(z, rcept_no)))
    d.update(seconds=sec if down else None, file_bytes=p.stat().st_size)
    return d


def save_report(engine, rcept_no: str, rel: str, d: Dict[str, Any]) -> int:
    """보고서 하나를 한 묶음으로 저장한다. 중간에 실패하면 전부 취소된다."""
    ts, total = now(), 0
    rows = []
    for s in d["sections"]:
        total += len(s["text"])
        rows.append(dict(r=rcept_no, q=s["seq"], c=s["code"], l=s["level"], t=s["title"], p=s["path"], a=s["assoc"][:40], x=s["text"],
                         n=len(s["text"]), pr=s["prose"], tr=s["rows"], h=hashlib.sha256(s["text"].encode("utf-8")).hexdigest(), ts=ts))
    with engine.begin() as c:
        c.execute(text(f"DELETE FROM {T_TXT} WHERE rcept_no = :r"), {"r": rcept_no})
        ins = text(f"INSERT INTO {T_TXT} (rcept_no, seq, section_code, level, title, path, assoc, text, n_char, n_prose, n_table_row, "
                   "text_hash, collected_at) VALUES (:r,:q,:c,:l,:t,:p,:a,:x,:n,:pr,:tr,:h,:ts)")
        buf, size = [], 0
        for row in rows:                                  # DB 가 한 번에 받는 크기를 넘지 않게 나눠 보낸다
            if buf and size + row["n"] > 200_000:
                c.execute(ins, buf)
                buf, size = [], 0
            buf.append(row)
            size += row["n"]
        if buf:
            c.execute(ins, buf)
        c.execute(text(f"UPDATE {T_REP} SET status='ok', tries=tries+1, file_path=:f, file_bytes=:b, seconds=COALESCE(:s, seconds), "
                       "encoding=:e, n_section=:n, n_char=:ch, coverage=:cv, parser=:pa, note=:no, last_collected_at=:ts WHERE rcept_no=:r"),
                  dict(f=rel, b=d["file_bytes"], s=d["seconds"], e=d["encoding"], n=len(rows), ch=total, cv=d["coverage"], pa=PARSER,
                       no=d["note"][:500], ts=ts, r=rcept_no))
    return total


def _mark(engine, rcept_no: str, status: str, note: str) -> None:
    with engine.begin() as c:
        c.execute(text(f"UPDATE {T_REP} SET status=:s, tries=tries+1, note=:n, last_collected_at=:ts WHERE rcept_no=:r"),
                  dict(s=status, n=note[:500], ts=now(), r=rcept_no))


def process(engine, api: Optional[Dart], raw_dir: Path, corp_codes: Optional[Sequence[str]], start: dt.date, workers: int = 3,
            max_minutes: float = 0, reparse: bool = False) -> Tuple[int, int, str]:
    """남은 보고서를 받아 저장한다. 반환: 성공, 실패, 멈춘 이유"""
    q = f"SELECT rcept_no, ticker, rcept_dt FROM {T_REP} WHERE rcept_dt >= :s AND "
    q += "(status = 'ok')" if reparse else "(status = 'listed' OR (status = 'error' AND tries < 5))"
    p: Dict[str, Any] = {"s": start}
    if corp_codes is not None:
        q += " AND corp_code IN :c"
        p["c"] = list(corp_codes)
    todo = read(engine, q + " ORDER BY rcept_no DESC", **p)
    if todo.empty:
        print("[원문] 새로 받을 보고서가 없습니다.")
        return 0, 0, ""
    print(f"[원문] 처리할 보고서 {len(todo):,}건 (동시에 {workers}건)")
    jobs = [(r.rcept_no, f"{r.ticker}/{str(r.rcept_dt)[:4]}/{r.rcept_no}.zip") for r in todo.itertuples()]
    ok = bad = 0
    stop, t0 = "", time.time()
    ex = ThreadPoolExecutor(max_workers=max(1, workers))
    it, running = iter(jobs), {}
    try:
        while True:
            if max_minutes and time.time() - t0 > max_minutes * 60 and not stop:
                stop = f"정해 둔 시간 {max_minutes:g}분 도달"
            while not stop and len(running) < workers:
                j = next(it, None)
                if j is None:
                    break
                running[ex.submit(fetch_and_parse, api, raw_dir, j[1], j[0])] = j
            if not running:
                break
            done, _ = wait(list(running), timeout=5, return_when=FIRST_COMPLETED)
            for f in done:
                no, rel = running.pop(f)
                try:
                    save_report(engine, no, rel, f.result())
                    ok += 1
                except StopCollect as e:
                    stop = str(e)
                except FileNotFoundError as e:
                    _mark(engine, no, "nofile", str(e))
                    bad += 1
                except Exception as e:
                    msg = f"{type(e).__name__}: {e}"
                    _mark(engine, no, "error", api.hide(msg) if api else msg)
                    bad += 1
                n = ok + bad
                if n and n % 10 == 0:
                    el = time.time() - t0
                    print(f"  {n:,}/{len(jobs):,}  성공 {ok:,}  실패 {bad:,}  경과 {el / 60:.1f}분  남은 시간 약 {el / n * (len(jobs) - n) / 60:.0f}분")
    finally:
        ex.shutdown(wait=True)
    return ok, bad, stop


def run(engine, key: str, raw_dir, tickers: Optional[Sequence[str]] = None, start: Optional[dt.date] = None, workers: int = 3,
        max_calls: int = 18000, max_minutes: float = 0) -> Dict[str, Any]:
    """전체 실행. tickers=None 이면 상장 종목 전부."""
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    start = start or (dt.date.today() - dt.timedelta(days=400))
    ensure_tables(engine)
    api, t0 = Dart(key, max_calls), now()
    run_id = f"{t0:%Y%m%d%H%M%S}-{uuid.uuid4().hex[:8]}"
    ok = bad = 0
    stop = ""
    try:
        sec = sync_security_master(engine)
        if tickers is None:
            tg = sec[(sec["is_listed"] == 1) & (sec["market"] != "KONEX")]
        else:
            want = [str(t).strip().upper().lstrip("A").zfill(6) if len(str(t).strip()) == 7 else str(t).strip().upper().zfill(6) for t in tickers]
            tg = sec[sec["ticker"].isin(want)]
            miss = sorted(set(want) - set(tg["ticker"]))
            if miss:
                print("[주의] 종목 표에 없는 코드:", ", ".join(miss))
        if tg.empty:
            raise RuntimeError("수집할 종목이 없습니다. korea_dart_corp_master 에 자료가 있는지 확인하세요.")
        try:
            bad += collect_list(engine, api, tg, start, dt.date.today())
            a, b, stop = process(engine, api, raw_dir, None if tickers is None else tg["corp_code"].tolist(), start, workers, max_minutes)
            ok, bad = ok + a, bad + b
        except StopCollect as e:
            stop = str(e)
        status = "stopped" if stop else ("partial" if bad else "ok")
    except Exception as e:
        status, stop = "error", api.hide(f"{type(e).__name__}: {e}")
        raise
    finally:
        with engine.begin() as c:
            c.execute(text(f"INSERT INTO {T_LOG} (run_id, collector, started_at, ended_at, status, n_new, n_fail, n_calls, message) "
                           "VALUES (:i,:c,:s,:e,:st,:n,:f,:k,:m)"),
                      dict(i=run_id, c=VERSION, s=t0, e=now(), st=status, n=ok, f=bad, k=api.calls, m=stop[:1000]))
    print(f"\n[끝] 저장 {ok:,}건, 실패 {bad:,}건, DART 요청 {api.calls:,}건" + (f"\n[멈춤] {stop}. 다시 실행하면 이어서 받습니다." if stop else ""))
    return {"ok": ok, "fail": bad, "stop": stop, "calls": api.calls, "corp_codes": tg["corp_code"].tolist(), "start": start}


# =============================================================================
# 6. 점검과 조회
# =============================================================================
MUST = ["COMPANY", "BUSINESS", "FINANCE"]


def quality(engine, corp_codes: Optional[Sequence[str]] = None) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """보고서별 합격 여부. 기준: 글자 보존 99% 이상, 꼭 있어야 할 장 3개, 사업의 내용 글 500자 이상, 표 칸 누락 없음"""
    w, p = "", {}
    if corp_codes is not None:
        w, p = " WHERE corp_code IN :c", {"c": list(corp_codes)}
    r = read(engine, f"SELECT rcept_no, ticker, corp_name, report_nm, status, n_section, n_char, coverage, seconds, file_bytes, note FROM {T_REP}" + w, **p)
    if r.empty:
        return r, {}
    s = read(engine, f"SELECT t.rcept_no, t.section_code, SUM(t.n_char) AS n_char FROM {T_TXT} t JOIN {T_REP} r ON r.rcept_no = t.rcept_no"
             + w.replace("corp_code", "r.corp_code") + " GROUP BY t.rcept_no, t.section_code", **p)
    s["ch"] = s["section_code"].str.split(".").str[0]
    s["n_char"] = s["n_char"].astype(float)
    piv = s.pivot_table(index="rcept_no", columns="ch", values="n_char", aggfunc="sum").reindex(columns=MUST).fillna(0)
    why = []
    for x in r.itertuples():
        if x.status != "ok":
            why.append({"listed": "아직 안 받음", "nofile": "DART 에 원문 없음"}.get(x.status, "받기 실패"))
            continue
        b = []
        v = piv.loc[x.rcept_no] if x.rcept_no in piv.index else pd.Series(0, index=MUST)
        miss = [m for m in MUST if v[m] <= 0]
        if miss:
            b.append("없는 장: " + ",".join(miss))
        if v["BUSINESS"] < 500:
            b.append("사업의 내용이 너무 짧음")
        if x.coverage < 0.99:
            b.append(f"글자 보존 {x.coverage:.1%}")
        if "표 칸" in str(x.note or ""):
            b.append(str(x.note))
        why.append("; ".join(b))
    r["문제"] = why
    done = r[r["status"] == "ok"]
    info = {"대상": len(r), "저장": len(done), "합격": int((r["문제"] == "").sum()),
            "합격률": float((done["문제"] == "").mean()) if len(done) else 0.0}
    d = done.dropna(subset=["seconds"])
    if len(d):
        info.update({"평균 받는 시간(초)": float(d["seconds"].mean()), "평균 ZIP(MB)": float(done["file_bytes"].astype(float).mean() / 1e6),
                     "평균 글자 수": float(done["n_char"].astype(float).mean())})
    return r, info


def estimate(info: Dict[str, Any], n_company: int = 2700, n_report: int = 12, workers: int = 3) -> str:
    """시험 결과로 전 종목 소요를 어림한다."""
    if "평균 받는 시간(초)" not in info:
        return "받은 기록이 없어 계산할 수 없습니다."
    n = n_company * n_report
    h = info["평균 받는 시간(초)"] * n / workers / 3600
    return (f"전 종목 어림 ({n_company:,}개 회사 x {n_report}건 = {n:,}건, 동시에 {workers}건)\n"
            f"  받는 시간 약 {h:,.0f}시간 ({h / 24:.1f}일), 요청 한도(하루 18,000건)로는 최소 {n / 18000:.1f}일\n"
            f"  원본 ZIP 약 {info['평균 ZIP(MB)'] * n / 1000:,.0f}GB, DB 글자 약 {info['평균 글자 수'] * n / 1e9:,.1f}십억 자 "
            f"(한글 기준 약 {info['평균 글자 수'] * n * 2.2 / 1e9:,.0f}GB)")


def reports_of(engine, ticker: str) -> pd.DataFrame:
    return read(engine, f"SELECT rcept_no, report_nm, period_end, rcept_dt, is_correction, status, n_section, n_char, coverage FROM {T_REP} "
                "WHERE ticker = :t ORDER BY rcept_dt DESC", t=str(ticker).zfill(6))


def toc(engine, rcept_no: str) -> pd.DataFrame:
    return read(engine, f"SELECT seq, section_code, level, title, n_char, n_prose, n_table_row FROM {T_TXT} WHERE rcept_no = :r ORDER BY seq", r=rcept_no)


def section_text(engine, rcept_no: str, code: str) -> str:
    """코드가 같은 목차의 글을 이어 붙여 돌려준다. code='BUSINESS' 면 사업의 내용 전체."""
    d = read(engine, f"SELECT title, text FROM {T_TXT} WHERE rcept_no = :r AND (section_code = :c OR section_code LIKE :l) ORDER BY seq",
             r=rcept_no, c=code, l=code + ".%")
    return "\n\n".join(f"[{t}]\n{x}" for t, x in zip(d["title"], d["text"]))


def search(engine, word: str, code: str = "BUSINESS", limit: int = 20) -> pd.DataFrame:
    """저장한 글에서 낱말이 들어간 문장을 찾는다."""
    d = read(engine, f"SELECT r.corp_name, r.report_nm, t.rcept_no, t.title, t.text FROM {T_TXT} t JOIN {T_REP} r ON r.rcept_no = t.rcept_no "
             "WHERE (t.section_code = :c OR t.section_code LIKE :l) AND t.text LIKE :w ORDER BY r.rcept_dt DESC LIMIT 300",
             c=code, l=code + ".%", w=f"%{word}%")
    out = []
    for x in d.itertuples():
        for ln in x.text.split("\n"):
            i = ln.find(word)
            if i >= 0:
                out.append((x.corp_name, x.report_nm, x.title, ln[max(0, i - 60):i + 140], VIEWER + x.rcept_no))
                break
        if len(out) >= limit:
            break
    return pd.DataFrame(out, columns=["회사", "보고서", "목차", "문장", "원문 주소"])
