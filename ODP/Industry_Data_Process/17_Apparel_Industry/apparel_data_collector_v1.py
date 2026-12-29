# -*- coding: utf-8 -*-
"""
apparel_data_collector_v1.py -- 의류 원자료 수집기 (v1, 2026-12-27)

지표상회 17.의류 중 관세청·KOSIS·ECOS·FRED 가 아닌 원자료를 DB 에 넣는다.

수집원
  twrev     대만 의류·신발 OEM 월매출: Eclat(儒鴻 1476), Makalot(聚陽 1477), Pou Chen(寶成 9904) (천 NTD)
            MOPS 월매출 정적 페이지 (mopsov.twse.com.tw/nas/t21/sii/t21sc03_{민국년}_{월}_0.html, Big5) 한 달 한 쪽에 상장사 전부.
            가장 최근 달이 아직 없으면 TWSE OpenAPI t187ap05_L. 지표상회 'Eclat IR / Makalot IR / Pou Chen IR' 의 출처와 같은 월매출 공시.
            (tw_revenue_V8 의 tw_revenue_monthly 에 세 종목이 있으면 엔진이 그것도 읽음)
  jipyo     지표상회 업종지표 엑셀 '17-1.의류데이터' 시트 (2010-01~2022-03) -> HS 후보 선택·대용 맞춤에 씀

저장 (investar, STD-1): gl_apparel_data_info / gl_apparel_data / gl_apparel_data_vintage

사용
  python apparel_data_collector_v1.py                        # twrev
  python apparel_data_collector_v1.py --import 배포3_업종지표_길잡이데이터서비스22년5월호.xlsx
  python apparel_data_collector_v1.py --db-url sqlite:///test.db --dry-run

Python 3.9. 코드에 이모지 없음. 코드에 키 없음 (이 수집기는 키가 필요 없음).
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
T_INFO, T_DATA, T_VIN = "gl_apparel_data_info", "gl_apparel_data", "gl_apparel_data_vintage"
REL_TOL = 1e-9
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
SOURCES = ["twrev"]
REC_COLS = ["series_id", "period_end", "value"]
INFO_COLS = ["series_id", "source", "code", "name", "grp", "unit", "freq", "url", "description"]

# =============================================================================
# 0. 수집 대상
# =============================================================================
JIPYO_SHEET = "17-1.의류데이터"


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
# 2. 대만 월매출 (MOPS 공개 정적 페이지 + TWSE OpenAPI 최신 달)
# =============================================================================
TW_CODES = {"1476": "Eclat(儒鴻)", "1477": "Makalot(聚陽)", "9904": "Pou Chen(寶成)"}
TW_FROM = "2012-01"
MOPS_HOSTS = ("https://mopsov.twse.com.tw", "https://mops.twse.com.tw")
TWSE_OPENAPI = "https://openapi.twse.com.tw/v1/opendata/t187ap05_L"   # 상장사 최근 월 영업수입


def _mops_urls(pe: pd.Timestamp, market: str = "sii") -> List[str]:
    roc = pe.year - 1911
    out = []
    for h in MOPS_HOSTS:
        out += [f"{h}/nas/t21/{market}/t21sc03_{roc}_{pe.month}_0.html", f"{h}/nas/t21/{market}/t21sc03_{roc}_{pe.month}.html"]
    return out


def parse_mops_month(html: str, codes: Sequence[str]) -> Dict[str, float]:
    """MOPS 월매출 표: 행 첫 칸 = 회사 코드, 그다음 이름, 그다음 '當月營收' (천 NTD). 코드가 같은 행이 여럿이면 첫 행."""
    out: Dict[str, float] = {}
    for tr in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", html or ""):
        cells = [_text(c) for c in re.findall(r"(?is)<t[dh][^>]*>(.*?)</t[dh]>", tr)]
        if len(cells) < 3:
            continue
        code = cells[0].strip()
        if code in codes and code not in out:
            v = _num(cells[2])
            if np.isfinite(v):
                out[code] = v
    return out


def _decode(r) -> str:
    for enc in ("cp950", "big5", "utf-8"):
        try:
            return r.content.decode(enc)
        except Exception:  # noqa: BLE001
            continue
    return r.content.decode("utf-8", errors="replace")


def collect_twrev(sess: "Session", log, cfg: dict, last: Dict[str, pd.Timestamp]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Eclat·Makalot·Pou Chen 월매출 (천 NTD). 처음은 TW_FROM 부터, 그 뒤는 마지막 달 - 2개월부터 (개정 반영).
    달마다 MOPS 정적 페이지 하나에 상장사 전부가 있어 세 회사를 한 번에 읽음. 받은 페이지 값은 _cache 에 보관.
    가장 최근 달이 MOPS 에 없으면 TWSE OpenAPI (t187ap05_L)."""
    codes = list(cfg.get("TW_CODES", TW_CODES))
    cpath = _cache_path(cfg, "mops_month_values.json")
    cache = _read_json(cpath)
    end = _month_end(now_kst()) - pd.offsets.MonthEnd(1)
    lk = min([last.get(f"twrev|{c}") for c in codes if last.get(f"twrev|{c}") is not None], default=None)
    start = _month_end(cfg.get("TW_FROM", TW_FROM) + "-01") if lk is None else lk - pd.offsets.MonthEnd(2)
    recs, fails, calls = [], [], 0
    for pe in pd.date_range(start, end, freq=pd.offsets.MonthEnd()):
        key = f"{pe:%Y-%m}"
        got = cache.get(key) if key in cache and pe < end - pd.offsets.MonthEnd(2) else None
        if not got:
            got = {}
            for u in _mops_urls(pe):
                try:
                    calls += 1
                    r = sess.get(u, retries=1, ok404=True, pause=0.6)
                    if r.status_code >= 400:
                        continue
                    got = parse_mops_month(_decode(r), codes)
                    if got:
                        break
                except Exception as e:  # noqa: BLE001
                    fails.append(f"{key} {type(e).__name__}")
            if got:
                cache[key] = got
        for c, v in (got or {}).items():
            recs.append({"series_id": f"twrev|{c}", "period_end": pe, "value": float(v)})
        if not got and pe >= end - pd.offsets.MonthEnd(1):
            fails.append(f"{key} MOPS 없음")
    have = {(r["series_id"], r["period_end"]) for r in recs}
    if any((f"twrev|{c}", end) not in have for c in codes):   # 최근 달: TWSE OpenAPI
        try:
            js = sess.get(TWSE_OPENAPI, retries=1).json()
            for row in js if isinstance(js, list) else []:
                c = str(row.get("公司代號", "")).strip()
                ym = str(row.get("資料年月", "")).strip()     # 민국 연월 '11511'
                v = _num(row.get("營業收入-當月營收"))
                if c in codes and len(ym) >= 4 and np.isfinite(v):
                    pe = _month_end(f"{int(ym[:-2]) + 1911}-{int(ym[-2:]):02d}-01")
                    if (f"twrev|{c}", pe) not in have:
                        recs.append({"series_id": f"twrev|{c}", "period_end": pe, "value": v})
        except Exception as e:  # noqa: BLE001
            fails.append(f"TWSE OpenAPI {type(e).__name__}")
    _write_json(cpath, cache)
    d = pd.DataFrame(recs, columns=REC_COLS)
    log(f"  [twrev] 페이지 호출 {calls}번, 값 {len(d):,}개" + (f", {d['period_end'].min():%Y-%m}~{d['period_end'].max():%Y-%m}" if len(d) else "")
        + (f" | 실패 {len(fails)}건: {'; '.join(fails[:4])}" if fails else ""))
    info = [{"series_id": f"twrev|{c}", "source": "twrev", "code": c, "name": f"{nm} 월매출", "grp": "대만 의류·신발 OEM",
             "unit": "천NTD", "freq": "M", "url": MOPS_HOSTS[0] + "/nas/t21/sii/",
             "description": f"{nm} ({c}) 월 영업수입 (MOPS 월매출 공시, 천 대만달러)"} for c, nm in TW_CODES.items() if c in codes]
    return d, pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 3. 지표상회 엑셀
# =============================================================================
def import_jipyo(path, sheet: str = JIPYO_SHEET) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """지표상회 '17-1.의류데이터': '월' 머리글 줄 아래 월말 날짜 행. 이름의 빈칸·'_' 앞뒤 빈칸은 정리."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet] if sheet in wb.sheetnames else next(w for w in wb.worksheets if "의류" in w.title and "데이터" in w.title)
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
    """지표상회 xlsx ('의류데이터' 시트) -> DB."""
    import openpyxl
    sn = openpyxl.load_workbook(path, read_only=True).sheetnames
    sheet = JIPYO_SHEET if JIPYO_SHEET in sn else next((s for s in sn if "의류" in s and "데이터" in s), None)
    if sheet is None:
        raise ValueError(f"{Path(path).name}: '의류데이터' 시트가 없음")
    recs, info = import_jipyo(path, sheet)
    log(f"  [jipyo] {Path(path).name}: 시리즈 {recs['series_id'].nunique() if len(recs) else 0}개, 값 {len(recs):,}개")
    if write and engine is not None and len(recs):
        save(engine, recs, info, log)
    recs.attrs["info"] = info
    return recs


# =============================================================================
# 4. DB (STD-1)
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
            if src == "twrev":
                r, i = collect_twrev(sess, log, cfg, last)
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
    ap = argparse.ArgumentParser(description="의류 원자료 수집 v1 (대만 OEM 월매출, 지표상회 파일)")
    ap.add_argument("--only", default=None, help="twrev")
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
