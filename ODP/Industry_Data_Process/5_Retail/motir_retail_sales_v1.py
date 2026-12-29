# -*- coding: utf-8 -*-
"""
motir_retail_sales_v1.py -- 산업통상부 '주요 유통업체 매출 동향' 수집기 (v1, 2026-12-19)

지표상회 4.유통 의 '백화점_성장율(YoY)', '대형마트_성장율(YoY)', '편의점_성장율', '편의점_점포증가율',
'점포당_매출액증가율', '무점포소매(온라인)_성장율' 은 산업통상부 월간 보도자료 값이다. 공식 OpenAPI 가 없어서
(e-나라지표 OpenAPI 는 키 신청 필요) 보도자료 PDF 의 표를 읽는다.

  1) 보도·참고자료 게시판 목록에서 제목에 '유통업체 매출' 이 들어간 글을 찾는다
       https://www.motir.go.kr/kor/article/ATCL3f49a5a8c
  2) 글의 첨부 PDF 를 받아 글자를 뽑는다 (pypdf)
  3) 본문 표 '유통업태별 전년 동월 대비 월별 매출 증감률' 을 읽는다
       행: 전체, 오프라인, 대형마트, 백화점, 편의점, SSM(준대규모점포), 온라인 / 열: 최근 12개월
       (한 보도자료에 12개월이 있으므로 최근 몇 개만 읽어도 1년치가 채워지고, 나중 자료의 값이 앞선 값을 고친다)
  4) 붙임의 편의점 점포수·점포당 매출 증감률은 형식이 해마다 달라 '실험적'으로 읽는다 (--probe 로 확인)

저장 (investar, STD-1)
  kr_motir_retail_info      series_id, name, unit, description
  kr_motir_retail           series_id, period_end, freq, value, release_month, source_url (PK series_id, period_end)
  kr_motir_retail_vintage   새로 들어오거나 바뀐 값 이력
  규칙: 처음 보는 (시리즈, 월)은 INSERT, 더 나중 보도자료에서 값이 바뀌면 UPDATE + vintage, 같으면 쓰지 않음

사용
  python motir_retail_sales_v1.py --probe             # 목록·첨부·PDF 글자를 _cache/motir 에 저장하고 읽은 값만 출력 (DB 안 씀)
  python motir_retail_sales_v1.py --pages 3           # 최근 3쪽 목록 (약 30건)에서 보도자료를 찾아 DB 에 저장
  python motir_retail_sales_v1.py --pdf-dir D:\\pdfs   # 직접 받아 둔 PDF 폴더를 읽어 저장 (사이트 구조가 바뀌었을 때)
  python motir_retail_sales_v1.py --urls urls.txt     # 글 주소 목록(한 줄에 하나)
  공통: --dry-run (DB 안 씀), --db-url sqlite:///test.db

주의: 2025년부터 조사 대상이 오프라인 15개·온라인 11개사로 바뀌었다 (그 전은 13개·12개 등). 증감률은 같은 표본끼리의
전년 동월 대비라 이어 써도 되지만, 수준(매출액)은 보도자료에 없으므로 이 수집기는 증감률만 저장한다.

Python 3.9. 코드에 이모지 없음. 필요: requests, pypdf (pip install pypdf), pandas, sqlalchemy.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import io
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
BASE = "https://www.motir.go.kr"
BOARD = BASE + "/kor/article/ATCL3f49a5a8c"
ARTICLE_RE = re.compile(r'href="([^"]*?/kor/article/ATCL3f49a5a8c/(\d+)/view[^"]*)"[^>]*>(.*?)</a>', re.S)
TITLE_RE = re.compile(r"유통\s*업체\s*매출")
ATTACH_RE = re.compile(r'href="([^"]*?/attach/down/[^"]+)"', re.S)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0 Safari/537.36"}

T_INFO, T_DATA, T_VIN = "kr_motir_retail_info", "kr_motir_retail", "kr_motir_retail_vintage"

# 본문 표 행 이름 -> 저장 이름. 'S S M' 처럼 글자 사이 공백이 들어가도 읽힌다
ROW_LABELS = [
    ("전체", "전체_매출증감률"), ("오프라인", "오프라인_매출증감률"), ("대형마트", "대형마트_매출증감률"),
    ("백화점", "백화점_매출증감률"), ("편의점", "편의점_매출증감률"), ("SSM", "준대규모점포_매출증감률"),
    ("준대규모점포", "준대규모점포_매출증감률"), ("온라인", "온라인_매출증감률"),
]
SERIES_DESC = {
    "전체_매출증감률": "주요 유통업체 전체 매출 전년 동월 대비 증감률",
    "오프라인_매출증감률": "오프라인 유통업체 매출 증감률",
    "대형마트_매출증감률": "대형마트 매출 증감률 (지표상회 '대형마트_성장율(YoY)')",
    "백화점_매출증감률": "백화점 매출 증감률 (지표상회 '백화점_성장율(YoY)')",
    "편의점_매출증감률": "편의점 매출 증감률 (지표상회 '편의점_성장율')",
    "준대규모점포_매출증감률": "준대규모점포(SSM) 매출 증감률",
    "온라인_매출증감률": "온라인 유통업체 매출 증감률 (지표상회 '무점포소매(온라인)_성장율')",
    "편의점_점포수증감률": "편의점 점포수 전년 동월 대비 증감률 (붙임 표, 실험적)",
    "편의점_점포당매출증감률": "편의점 점포당 매출 증감률 (붙임 표, 실험적)",
}
NUM = r"[△▲\-−]?\s?\d{1,3}(?:\.\d+)?"


def now_kst() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9))).replace(tzinfo=None, microsecond=0)


def _num(tok: str) -> float:
    t = tok.replace(" ", "")
    neg = t[:1] in ("△", "▲", "-", "−")
    return -float(t.lstrip("△▲-−")) if neg else float(t)


def _label_re(label: str) -> str:
    return r"\s*".join(re.escape(ch) for ch in label)        # 'S S M' / 'SSM' 둘 다


# =============================================================================
# 1. 보도자료 글자 -> 값
# =============================================================================
def release_month(title: str, text: str = "") -> Optional[pd.Period]:
    """제목(없으면 본문 앞부분)에서 대상 월. 예: ''26년 4월 주요 유통업체 매출 동향' -> 2026-04."""
    for src in (title or "", (text or "")[:600]):
        m = re.search(r"(\d{2}|\d{4})\s*년\s*(?:연간\s*및\s*|상반기\s*및\s*|하반기\s*및\s*)?(\d{1,2})\s*월", src)
        if m:
            y = int(m.group(1))
            y = y + 2000 if y < 100 else y
            return pd.Period(f"{y}-{int(m.group(2)):02d}", "M")
    return None


def parse_monthly_table(text: str, ref: pd.Period) -> Dict[str, Dict[pd.Period, float]]:
    """본문 '월별 매출 증감률' 표: 행마다 마지막 12개 숫자를 ref 로 끝나는 12개월에 붙인다."""
    out: Dict[str, Dict[pd.Period, float]] = {}
    t = text.replace("\u00a0", " ")
    anchors = [m.start() for m in re.finditer(r"월별\s*매출\s*증감률|전년\s*동월\s*대비\s*월별", t)]
    segs = [t[a:a + 2500] for a in anchors] or [t]
    for seg in segs:
        for label, name in ROW_LABELS:
            if name in out:
                continue
            m = re.search(r"(?:^|\n)\s*" + _label_re(label) + r"((?:[ \t]+" + NUM + r"){6,14})", seg)
            if not m:
                continue
            vals = [_num(x) for x in re.findall(NUM, m.group(1))]
            vals = vals[-12:]
            periods = [ref - (len(vals) - 1 - i) for i in range(len(vals))]
            out[name] = dict(zip(periods, vals))
    return out


def parse_store_tables(text: str, ref: pd.Period) -> Dict[str, Dict[pd.Period, float]]:
    """(실험적) 붙임의 편의점 점포수·점포당 매출 증감률. 머리글 뒤 800자 안의 '편의점' 행을 읽는다.
    숫자가 6개 이상이면 월별(마지막 = ref), 그보다 적으면 마지막 숫자 하나를 ref 월 값으로 본다."""
    out: Dict[str, Dict[pd.Period, float]] = {}
    t = text.replace("\u00a0", " ")
    for head, name in [(r"점포\s*당\s*매출", "편의점_점포당매출증감률"), (r"점포\s*수", "편의점_점포수증감률")]:
        for m in re.finditer(head, t):
            seg = t[m.start(): m.start() + 800]
            r = re.search(r"(?:^|\n)\s*편\s*의\s*점((?:[ \t]+" + NUM + r")+)", seg)
            if not r:
                continue
            vals = [_num(x) for x in re.findall(NUM, r.group(1))]
            if not vals:
                continue
            if len(vals) >= 6:
                vals = vals[-12:]
                out[name] = {ref - (len(vals) - 1 - i): v for i, v in enumerate(vals)}
            else:
                out[name] = {ref: vals[-1]}
            break
    return out


def parse_release(title: str, text: str, url: str = "") -> pd.DataFrame:
    """보도자료 하나 -> long (name, period_end, value, release_month, source_url)."""
    ref = release_month(title, text)
    if ref is None:
        return pd.DataFrame(columns=["name", "period_end", "value", "release_month", "source_url"])
    parsed = parse_monthly_table(text, ref)
    for k, v in parse_store_tables(text, ref).items():
        parsed.setdefault(k, v)
    rows = [{"name": n, "period_end": p.to_timestamp(how="end").normalize(), "value": v,
             "release_month": ref.to_timestamp(how="end").normalize(), "source_url": url}
            for n, d in parsed.items() for p, v in d.items()]
    return pd.DataFrame(rows, columns=["name", "period_end", "value", "release_month", "source_url"])


def pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as ex:  # pragma: no cover
        raise ImportError("pypdf 가 필요합니다: pip install pypdf") from ex
    r = PdfReader(io.BytesIO(data))
    return "\n".join((pg.extract_text() or "") for pg in r.pages)


# =============================================================================
# 2. 사이트
# =============================================================================
def _get(sess, url: str, **kw):
    last = None
    for k in range(3):
        try:
            r = sess.get(url, headers=UA, timeout=40, **kw)
            r.raise_for_status()
            return r
        except Exception as e:
            last = e
            time.sleep(1.5 * (k + 1))
    raise last  # type: ignore


def list_articles(sess, pages: int = 3, cache: Optional[Path] = None) -> List[Tuple[str, str]]:
    """게시판 목록에서 (글 주소, 제목). 쪽 번호 파라미터 이름이 확실하지 않아 흔한 이름을 차례로 시도한다."""
    found: Dict[str, str] = {}
    for page in range(1, pages + 1):
        got = False
        for q in ([""] if page == 1 else []) + [f"?pageIndex={page}", f"?page={page}", f"?pageNo={page}"]:
            try:
                html = _get(sess, BOARD + q).text
            except Exception:
                continue
            if cache is not None:
                (cache / f"list_{page}{q.split('=')[0].replace('?', '_') if q else ''}.html").write_text(html, encoding="utf-8")
            before = len(found)
            for href, aid, title in ARTICLE_RE.findall(html):
                t = re.sub(r"<[^>]+>", " ", title)
                t = re.sub(r"\s+", " ", t).strip()
                if TITLE_RE.search(t):
                    found[href if href.startswith("http") else BASE + href] = t
            if len(found) > before or (page == 1 and q == ""):
                got = True
                break
        if not got and page > 1:
            break
        time.sleep(0.5)
    return list(found.items())


def article_pdf(sess, url: str) -> Tuple[str, Optional[bytes], str]:
    """글 -> (제목, PDF 바이트, PDF 주소). PDF 가 없으면 None."""
    html = _get(sess, url).text
    tm = re.search(r"<title>(.*?)</title>", html, re.S)
    title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", tm.group(1))).strip() if tm else ""
    h = re.search(r'(?:class="[^"]*(?:subject|title)[^"]*"[^>]*>)(.*?)<', html, re.S)
    if h and TITLE_RE.search(h.group(1)):
        title = re.sub(r"\s+", " ", h.group(1)).strip()
    links = []
    for m in ATTACH_RE.finditer(html):
        ctx = html[max(0, m.start() - 400): m.start()]
        links.append((m.group(1), ".pdf" in ctx.lower()[-250:]))
    pdfs = [u for u, is_pdf in links if is_pdf] or [u for u, _ in links]
    for u in pdfs:
        full = u if u.startswith("http") else BASE + u
        r = _get(sess, full)
        if r.content[:4] == b"%PDF":
            return title, r.content, full
    return title, None, ""


# =============================================================================
# 3. DB (STD-1)
# =============================================================================
def ddl(dialect: str) -> List[str]:
    my = dialect == "mysql"
    o = " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci" if my else ""
    upd = "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP" if my else "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"
    auto = "BIGINT NOT NULL AUTO_INCREMENT" if my else "INTEGER"
    return [
        f"""CREATE TABLE IF NOT EXISTS {T_INFO} (series_id VARCHAR(80) NOT NULL, name VARCHAR(80) NOT NULL,
            unit VARCHAR(20), description VARCHAR(300), source VARCHAR(100), freq CHAR(1) DEFAULT 'M',
            first_collected_at DATETIME, last_collected_at DATETIME,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at {upd}, PRIMARY KEY (series_id)){o}""",
        f"""CREATE TABLE IF NOT EXISTS {T_DATA} (series_id VARCHAR(80) NOT NULL, period_end DATE NOT NULL,
            freq CHAR(1) DEFAULT 'M', value DOUBLE, release_month DATE, source_url VARCHAR(300),
            first_collected_at DATETIME, last_collected_at DATETIME,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at {upd}, PRIMARY KEY (series_id, period_end)){o}""",
        f"""CREATE TABLE IF NOT EXISTS {T_VIN} (id {auto} {'PRIMARY KEY' if not my else ''}, series_id VARCHAR(80) NOT NULL,
            period_end DATE NOT NULL, value DOUBLE, release_month DATE, change_type VARCHAR(10),
            collected_at DATETIME{', PRIMARY KEY (id)' if my else ''}){o}""",
    ]


def save(engine, long_df: pd.DataFrame, log=print) -> Dict[str, int]:
    """새 (시리즈, 월)만 INSERT, 더 나중 보도자료에서 값이 바뀐 것만 UPDATE (+ vintage). 같은 값은 쓰지 않는다."""
    from sqlalchemy import text
    rep = {"new": 0, "revised": 0, "same": 0}
    if long_df.empty:
        return rep
    ts = now_kst()
    d = long_df.sort_values("release_month").drop_duplicates(["name", "period_end"], keep="last").copy()
    d["series_id"] = "motir_" + d["name"]
    with engine.begin() as cx:
        for q in ddl(engine.dialect.name):
            cx.execute(text(q))
        have_i = {r[0] for r in cx.execute(text(f"SELECT series_id FROM {T_INFO}"))}
        for sid, name in d[["series_id", "name"]].drop_duplicates().itertuples(index=False):
            if sid not in have_i:
                cx.execute(text(f"""INSERT INTO {T_INFO} (series_id, name, unit, description, source, freq,
                                   first_collected_at, last_collected_at) VALUES (:s, :n, '%', :d, '산업통상부', 'M', :t, :t)"""),
                           {"s": sid, "n": name, "d": SERIES_DESC.get(name, name), "t": ts})
        old = pd.read_sql(text(f"SELECT series_id, period_end, value, release_month FROM {T_DATA}"), cx)
        old["period_end"] = pd.to_datetime(old["period_end"])
        old["release_month"] = pd.to_datetime(old["release_month"])
        m = d.merge(old, on=["series_id", "period_end"], how="left", suffixes=("", "_old"))
        for r in m.itertuples(index=False):
            p = {"s": r.series_id, "p": r.period_end.date(), "v": float(r.value), "rm": r.release_month.date(),
                 "u": r.source_url[:300], "t": ts}
            if pd.isna(r.value_old):
                cx.execute(text(f"""INSERT INTO {T_DATA} (series_id, period_end, freq, value, release_month, source_url,
                                   first_collected_at, last_collected_at) VALUES (:s, :p, 'M', :v, :rm, :u, :t, :t)"""), p)
                cx.execute(text(f"""INSERT INTO {T_VIN} (series_id, period_end, value, release_month, change_type, collected_at)
                                   VALUES (:s, :p, :v, :rm, 'new', :t)"""), p)
                rep["new"] += 1
            elif abs(float(r.value) - float(r.value_old)) > 1e-9 and r.release_month > r.release_month_old:
                cx.execute(text(f"""UPDATE {T_DATA} SET value=:v, release_month=:rm, source_url=:u, last_collected_at=:t
                                   WHERE series_id=:s AND period_end=:p"""), p)
                cx.execute(text(f"""INSERT INTO {T_VIN} (series_id, period_end, value, release_month, change_type, collected_at)
                                   VALUES (:s, :p, :v, :rm, 'revised', :t)"""), p)
                rep["revised"] += 1
            else:
                rep["same"] += 1
    log(f"[motir] 새 값 {rep['new']} / 수정 {rep['revised']} / 같은 값(쓰기 생략) {rep['same']}")
    return rep


def last_period(engine) -> Optional[pd.Timestamp]:
    from sqlalchemy import inspect, text
    if T_DATA not in inspect(engine).get_table_names():
        return None
    with engine.connect() as cx:
        v = cx.execute(text(f"SELECT MAX(period_end) FROM {T_DATA}")).scalar()
    return pd.Timestamp(v) if v else None


# =============================================================================
# 4. 실행
# =============================================================================
def collect(engine=None, pages: int = 2, urls: Optional[Sequence[str]] = None, pdf_dir: Optional[str] = None,
            write: bool = True, probe: bool = False, cache_dir: Optional[Path] = None, log=print) -> pd.DataFrame:
    """보도자료를 읽어 long DataFrame 을 돌려주고, write=True 면 DB 에 저장한다 (엔진 모듈에서도 이 함수를 부른다)."""
    cache = Path(cache_dir or (HERE / "_cache" / "motir"))
    if probe:
        cache.mkdir(parents=True, exist_ok=True)
    frames = []
    if pdf_dir:
        for p in sorted(Path(pdf_dir).glob("*.pdf")):
            txt = pdf_text(p.read_bytes())
            df = parse_release(p.stem, txt, str(p))
            log(f"[motir] {p.name}: {release_month(p.stem, txt)} -> {df['name'].nunique()}개 계열")
            frames.append(df)
    else:
        if requests is None:
            raise ImportError("requests 가 필요합니다")
        sess = requests.Session()
        items = [(u.strip(), "") for u in (urls or []) if u.strip()] or list_articles(sess, pages, cache if probe else None)
        log(f"[motir] 보도자료 {len(items)}건" + ("" if items else " (목록에서 못 찾음 -> --probe 결과의 list_*.html 확인, 또는 --urls/--pdf-dir)"))
        for url, title in items:
            try:
                t2, pdf, purl = article_pdf(sess, url)
                title = title or t2
                if pdf is None:
                    log(f"[motir] PDF 없음: {title} {url}")
                    continue
                txt = pdf_text(pdf)
                if probe:
                    aid = re.findall(r"/(\d+)/view", url)
                    (cache / f"release_{aid[0] if aid else len(frames)}.txt").write_text(f"{title}\n{url}\n{purl}\n\n{txt}", encoding="utf-8")
                df = parse_release(title, txt, url)
                log(f"[motir] {title[:40]} -> {release_month(title, txt)}, {df['name'].nunique()}개 계열 "
                    f"({', '.join(sorted(df['name'].unique()))[:120]})")
                frames.append(df)
            except Exception as ex:
                log(f"[motir] 실패 {url}: {type(ex).__name__}: {ex}")
            time.sleep(0.7)
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
        columns=["name", "period_end", "value", "release_month", "source_url"])
    if write and engine is not None and not probe and len(out):
        save(engine, out, log)
    return out


def _engine(db_url: Optional[str]):
    from sqlalchemy import create_engine
    if db_url:
        return create_engine(db_url)
    for start in (Path.cwd(), HERE):
        for parent in [start, *start.parents]:
            if (parent / "DATA").exists():
                for p in (str(parent), str(parent / "DATA")):
                    if p not in sys.path:
                        sys.path.insert(0, p)
                import config  # DATA/config.py
                return config.get_engine(config.get_db_info())
    raise FileNotFoundError("DATA/config.py 를 찾지 못했습니다 (--db-url 로 지정 가능)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="산업통상부 주요 유통업체 매출동향 수집")
    ap.add_argument("--pages", type=int, default=3)
    ap.add_argument("--urls", default=None, help="글 주소 목록 파일 (한 줄에 하나)")
    ap.add_argument("--pdf-dir", default=None, help="직접 받은 PDF 폴더")
    ap.add_argument("--probe", action="store_true", help="목록·PDF 글자를 _cache/motir 에 저장하고 읽은 값만 출력")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--db-url", default=None)
    a = ap.parse_args()
    urls = Path(a.urls).read_text(encoding="utf-8").splitlines() if a.urls else None
    eng = None if (a.dry_run or a.probe) else _engine(a.db_url)
    res = collect(eng, a.pages, urls, a.pdf_dir, write=not a.dry_run, probe=a.probe)
    if len(res):
        piv = res.sort_values("release_month").drop_duplicates(["name", "period_end"], keep="last") \
                 .pivot(index="period_end", columns="name", values="value")
        print(piv.tail(14).to_string())
