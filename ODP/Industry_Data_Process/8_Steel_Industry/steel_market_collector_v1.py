# -*- coding: utf-8 -*-
"""
steel_market_collector_v1.py -- 철강 시장 원자료 수집기 (v1, 2026-12-23)

지표상회 8.철강 중 무료로 자동 수집이 되는데 기존 수집기(관세청 V7·국가별, FRED, ECOS, KOSIS, KOMIS, worldsteel)에 없는 것을 받는다.
관세청·FRED·ECOS·KOMIS·KOSIS·worldsteel 은 엔진(steel_indicator_builder)이 기존 DB 를 먼저 읽고 빈 곳만 API 로 채운다.

수집원 (모두 무료, 로그인 없음)
  fut     동방재부(Eastmoney) 선물 일봉 push2his kline (akshare 와 같은 방식), 주연속(主连) 계약
            상하이선물거래소 열연(热卷) HC, 철근(螺纹钢) RB, 대련상품거래소 철광석(铁矿石) I, 원료탄(焦煤) JM, 코크스(焦炭) J
            단위 위안/톤. secid 후보를 차례로 시험해 처음 값이 오는 것을 쓴다 (_cache/fut_secid.json)
            중국 열연 가격(지표상회 '중국열연_단가')의 무료 대체. 현물가·재고·가동률은 유료 -> 수동 입력
  rig     Baker Hughes 리그 수 개요 화면(rigcount.bakerhughes.com) 표의 미국·캐나다·북미 최신 주간 값
            화면에는 최신 주만 있으므로 매주 돌려서 쌓는다. 과거는 수동 입력 또는 FRED 시추 생산지수(엔진)로 대체

저장 (investar, STD-1)
  gl_steel_market_info     시리즈 설명표 (PK series_id)
  gl_steel_market          값 (PK series_id, period_end), freq D(선물)/W(리그)
  gl_steel_market_vintage  새로 들어오거나 바뀐 값 이력
  series_id 예: fut|HC, fut|RB, fut|I, fut|JM, fut|J, rig|US, rig|CANADA, rig|NA

사용
  python steel_market_collector_v1.py                 # 전체 증분
  python steel_market_collector_v1.py --only fut      # 일부만
  python steel_market_collector_v1.py --probe         # 사이트 구조 점검 (DB 에 쓰지 않음, _probe/ 에 원문 저장)
  python steel_market_collector_v1.py --db-url sqlite:///test.db --dry-run

동방재부 선물 값은 거래소 시세 재게시, Baker Hughes 는 공개 화면 -> 내부 분석용.
Python 3.9. 코드에 이모지 없음. API 키 필요 없음.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
T_INFO, T_DATA, T_VIN = "gl_steel_market_info", "gl_steel_market", "gl_steel_market_vintage"
REL_TOL = 1e-9
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
SOURCES = ["fut", "rig"]
REC_COLS = ["series_id", "period_end", "value"]
INFO_COLS = ["series_id", "source", "code", "name", "grp", "unit", "freq", "url", "description"]

# =============================================================================
# 0. 수집 대상
# =============================================================================
FUT_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
FUT_SPECS = [  # (코드, secid 후보, 이름, 거래소)
    ("HC", ["113.hcm", "113.HCM", "113.hc2601"], "중국 열연 선물 (SHFE 热卷 주연속)", "SHFE"),
    ("RB", ["113.rbm", "113.RBM"], "중국 철근 선물 (SHFE 螺纹钢 주연속)", "SHFE"),
    ("I", ["114.im", "114.IM"], "중국 철광석 선물 (DCE 铁矿石 주연속)", "DCE"),
    ("JM", ["114.jmm", "114.JMM"], "중국 원료탄 선물 (DCE 焦煤 주연속)", "DCE"),
    ("J", ["114.jm", "114.JM"], "중국 코크스 선물 (DCE 焦炭 주연속)", "DCE"),
]
FUT_START = "20100101"
RIG_URL = "https://rigcount.bakerhughes.com/"
RIG_AREAS = [("u.s", "US", "미국"), ("united states", "US", "미국"), ("canada", "CANADA", "캐나다"),
             ("north america", "NA", "북미"), ("international", "INTL", "해외(국제)")]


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


# =============================================================================
# 2. 동방재부 중국 철강 선물 (일봉)
# =============================================================================
def fut_fetch(sess: Session, secid: str, beg: str = FUT_START) -> pd.DataFrame:
    params = {"secid": secid, "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55,f56,f57",
              "klt": "101", "fqt": "0", "beg": beg, "end": "20500101", "lmt": "100000",
              "ut": "7eea3edcaed734bea9cbfc24409ed989"}
    js = sess.get(FUT_URL, params, headers={"Referer": "https://quote.eastmoney.com/"}).json()
    data = (js or {}).get("data") or {}
    kl = data.get("klines") or []
    rows = []
    for k in kl:
        p = str(k).split(",")
        if len(p) >= 3:
            rows.append({"date": pd.Timestamp(p[0]), "close": _num(p[2]), "name": data.get("name", "")})
    return pd.DataFrame(rows, columns=["date", "close", "name"]).dropna(subset=["close"])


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
        d, used = pd.DataFrame(), None
        for sc in tries:
            try:
                d = fut_fetch(sess, sc, beg)
            except Exception as e:  # noqa: BLE001
                log(f"  [fut] {code} {sc} 실패: {type(e).__name__}: {e}")
                continue
            if len(d):
                used = sc
                break
        if used is None:
            log(f"  [fut] {code}: 후보 {tries} 모두 값 없음 -> --probe 결과 공유")
            continue
        known[code] = used
        info.append({"series_id": sid, "source": "fut", "code": code, "name": name, "grp": "중국 선물", "unit": "CNY/t",
                     "freq": "D", "url": f"https://quote.eastmoney.com/qihuo/{used.split('.')[1]}.html",
                     "description": f"동방재부 {used} {d['name'].iloc[-1] if len(d) else ''} 종가 ({exch})"[:300]})
        recs.append(pd.DataFrame({"series_id": sid, "period_end": d["date"], "value": d["close"]}))
        log(f"  [fut] {code} ({used}): {len(d)}일 ({d['date'].min():%Y-%m-%d}~{d['date'].max():%Y-%m-%d})")
    _write_json(cache_p, known)
    return _cat(recs), pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 3. Baker Hughes 리그 수 (개요 화면, 최신 주)
# =============================================================================
def parse_rig(html: str) -> List[Tuple[str, pd.Timestamp, float]]:
    """개요 화면 표 -> [(지역 코드, 기준일, 리그 수)]. 행 = 지역 | 기준일 | 리그 수 | 증감 | 전주 날짜 | ..."""
    out = []
    for tr in re.findall(r"<tr\b.*?</tr>", html, flags=re.S | re.I):
        cells = [_text(c) for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, flags=re.S | re.I)]
        if len(cells) < 3:
            continue
        area = cells[0].strip().lower()
        code = next((c for key, c, _ in RIG_AREAS if area.startswith(key)), None)
        if code is None or any(o[0] == code for o in out):
            continue
        d, v = None, np.nan
        for j, c in enumerate(cells[1:], start=1):
            dt = pd.to_datetime(c, errors="coerce", dayfirst=True) if re.search(r"\d{4}", c) else pd.NaT
            if pd.notna(dt):
                d = dt.normalize()
                nxt = [_num(x) for x in cells[j + 1:j + 3]]
                v = next((x for x in nxt if pd.notna(x)), np.nan)
                break
        if d is not None and pd.notna(v):
            out.append((code, d, float(v)))
    return out


def collect_rig(sess: Session, log, cfg: dict) -> Tuple[pd.DataFrame, pd.DataFrame]:
    try:
        r = sess.get(cfg.get("RIG_URL", RIG_URL))
        rows = parse_rig(r.text)
    except Exception as e:  # noqa: BLE001
        log(f"  [rig] 실패: {type(e).__name__}: {e}")
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    if not rows:
        log("  [rig] 개요 표를 읽지 못함 (화면이 스크립트로 그려질 수 있음 -> --probe 의 rig_overview.html 공유)")
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    names = {c: n for _, c, n in RIG_AREAS}
    df = pd.DataFrame([{"series_id": f"rig|{c}", "period_end": d, "value": v} for c, d, v in rows])
    info = pd.DataFrame([{"series_id": f"rig|{c}", "source": "rig", "code": c, "name": f"Baker Hughes 리그 수 {names[c]}",
                          "grp": "리그", "unit": "기", "freq": "W", "url": RIG_URL,
                          "description": "Baker Hughes Rotary Rig Count 개요 화면 (최신 주, 매주 쌓기)"} for c, _, _ in rows],
                        columns=INFO_COLS)
    log("  [rig] " + ", ".join(f"{c} {v:,.0f} ({d:%Y-%m-%d})" for c, d, v in rows))
    return df, info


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
# 5. 실행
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
            if src == "fut":
                r, i = collect_fut(sess, log, cfg, last)
            elif src == "rig":
                r, i = collect_rig(sess, log, cfg)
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
    for code, cands, name, exch in FUT_SPECS:
        for sc in cands:
            try:
                r = sess.get(FUT_URL, {"secid": sc, "fields1": "f1,f2,f3,f4,f5,f6",
                                       "fields2": "f51,f52,f53,f54,f55,f56,f57", "klt": "101", "fqt": "0",
                                       "beg": "20260101", "end": "20500101", "ut": "7eea3edcaed734bea9cbfc24409ed989"},
                             headers={"Referer": "https://quote.eastmoney.com/"})
                (out_dir / f"fut_{sc.replace('.', '_')}.json").write_text(r.text, encoding="utf-8")
                js = r.json()
                data = (js or {}).get("data") or {}
                kl = data.get("klines") or []
                log(f"[fut] {code} {sc}: 응답 {r.status_code}, 이름 '{data.get('name', '')}', {len(kl)}일"
                    + (f", 마지막 {kl[-1]}" if kl else ""))
                if kl:
                    break
            except Exception as e:  # noqa: BLE001
                log(f"[fut] {code} {sc} 실패: {type(e).__name__}: {e}")
    try:
        r = sess.get(RIG_URL)
        (out_dir / "rig_overview.html").write_text(r.text, encoding="utf-8")
        rows = parse_rig(r.text)
        links = sorted(set(re.findall(r"""href=["']([^"']*static-files/[^"']+)["']""", r.text)))[:12]
        log(f"[rig] 응답 {r.status_code}, 표 {[(c, f'{d:%Y-%m-%d}', v) for c, d, v in rows]}, 파일 링크 {len(links)}개 {links[:4]}")
    except Exception as e:  # noqa: BLE001
        log(f"[rig] 실패: {type(e).__name__}: {e}")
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
    ap = argparse.ArgumentParser(description="철강 시장 원자료 수집 v1 (동방재부 중국 선물, Baker Hughes 리그 수)")
    ap.add_argument("--only", default=None, help="fut,rig 중 쉼표로")
    ap.add_argument("--probe", action="store_true", help="사이트 구조 점검 (DB 에 쓰지 않음)")
    ap.add_argument("--db-url", default=None)
    ap.add_argument("--dry-run", action="store_true", help="DB 에 쓰지 않음")
    a = ap.parse_args()
    if a.probe:
        probe()
        sys.exit(0)
    eng = None if (a.dry_run and not a.db_url) else get_engine(a.db_url)
    df = collect(eng, a.only.split(",") if a.only else None, write=not a.dry_run)
    print(pd.DataFrame(df.attrs.get("status", {})).T.to_string())
