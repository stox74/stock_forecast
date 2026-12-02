# -*- coding: utf-8 -*-
"""
kb_market_trend_v1.py -- KB부동산 데이터허브 '시장동향/설문조사' 지수 수집 -> investar (v1, 2026-12-02)

출처 : KB부동산 데이터허브 화면이 쓰는 내부 JSON API (공식 OpenAPI 아님, 로그인 불필요)
  GET https://data-api.kbland.kr/bfmstat/weekMnthlyHuseTrnd/maktTrnd
      title            = '주간 매매거래활발지수' 등 화면 제목
      메뉴코드          = 02 (시장동향/설문조사)
      월간주간구분코드  = 01 월간 | 02 주간
      기간              = 조회 기간(년). 2, 5 확인. '전체' 값은 --probe 로 찾는다
  응답 기록 예: {"매매거래지수": 16.2, "활발함": 0.53, "보통": 15.1, "한산함": 84.3, "기준날짜": "..."}
    매매거래지수 = 100 + 활발함 - 한산함 (지표상회 '주택매매거래지수' = 주간 값의 월평균, 전국)

대상 지표 (INDICATORS 에서 켜고 끔)
  주간/월간 매매거래활발지수 (지표상회 ★), 주간/월간 매수우위지수
  title 이름은 화면 메뉴 이름 그대로. 응답 구조가 달라도 '기준날짜' 가 있는 기록의 숫자 필드를 모두 저장한다

저장 (investar, STD-1)
  kr_kb_market_trend_info    : 시리즈 설명 (PK series_id). series_id = {W|M}_{지표}_{지역코드}_{필드}
  kr_kb_market_trend         : 값 (PK series_id, period_end). 주간은 기준날짜, 월간은 월말일
  kr_kb_market_trend_vintage : 값이 처음 들어오거나 바뀐 이력

사용
  python kb_market_trend_v1.py --probe      # 저장 없이 응답 구조, 지역, 필드, 기간별 시작일 출력 (먼저 한 번)
  python kb_market_trend_v1.py --dry-run    # CSV 로 확인
  python kb_market_trend_v1.py              # DB 적재 (처음에는 전체 기간, 이후에도 같은 방식으로 다시 받아 upsert)
DB 접속은 DATA/config.py. 코드에 이모지 없음.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

API = "https://data-api.kbland.kr/bfmstat/weekMnthlyHuseTrnd/maktTrnd"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Origin": "https://data.kbland.kr",
    "Referer": "https://data.kbland.kr/",
}
REQUEST_DELAY = 1.5
KST = timezone(timedelta(hours=9))

# (title, 월간주간구분코드, 사용 여부, 지표상회 ★)
INDICATORS = [
    ("주간 매매거래활발지수", "02", True, 1),
    ("월간 매매거래활발지수", "01", True, 0),
    ("주간 매수우위지수", "02", True, 0),
    ("월간 매수우위지수", "01", True, 0),
]
MENU_CODE = "02"
# '전체' 기간 후보: 앞에서부터 시도해 가장 오래된 날짜를 주는 값을 쓴다 (화면 '전체' 버튼 값 미확인)
PERIOD_CANDIDATES = ["", "0", "99", "전체", "30", "20", "15", "10"]
REFRESH_PERIOD = "2"     # --refresh 일 때 (최근 2년만)

T_INFO, T_DATA, T_VIN = "kr_kb_market_trend_info", "kr_kb_market_trend", "kr_kb_market_trend_vintage"


def now_kst():
    return datetime.now(KST).replace(tzinfo=None, microsecond=0)


# ---------------------------------------------------------------- 수집
def fetch(title: str, mw: str, period: str) -> dict:
    params = {"title": title, "메뉴코드": MENU_CODE, "월간주간구분코드": mw}
    if period != "":
        params["기간"] = period
    r = requests.get(API, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    js = r.json()
    code = str(js.get("dataHeader", {}).get("resultCode", ""))
    if code and code != "10000":
        raise RuntimeError(f"resultCode {code}: {js.get('dataHeader', {}).get('message')}")
    return js


def parse_date(v, mw: str):
    s = re.sub(r"\D", "", str(v or ""))
    if len(s) >= 8:
        d = pd.Timestamp(int(s[:4]), int(s[4:6]), int(s[6:8]))
    elif len(s) == 6:
        d = pd.Timestamp(int(s[:4]), int(s[4:6]), 1)
    else:
        return None
    return (d + pd.offsets.MonthEnd(0)).date() if mw == "01" else d.date()


def walk(js, mw: str):
    """'기준날짜' 가 있는 기록을 모두 찾는다. 가장 가까운 상위의 지역코드/지역명을 붙인다.
    -> list of (region_code, region_name, period_end, field, value)"""
    out = []

    def rec(node, region):
        if isinstance(node, dict):
            if "지역코드" in node or "지역명" in node:
                region = (str(node.get("지역코드", node.get("지역명"))).strip(), str(node.get("지역명", "")).strip())
            date_key = next((k for k in node if "기준" in k and ("날짜" in k or "일자" in k or "년월" in k)), None)
            if date_key:
                pe = parse_date(node[date_key], mw)
                if pe:
                    for k, v in node.items():
                        if k == date_key:
                            continue
                        try:
                            fv = float(v)
                        except (TypeError, ValueError):
                            continue
                        out.append((region[0], region[1], pe, k, fv))
                return
            for v in node.values():
                rec(v, region)
        elif isinstance(node, list):
            for v in node:
                rec(v, region)

    rec(js.get("dataBody", js), ("ALL", "전국"))
    return out


def to_frame(rows, title: str, mw: str) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["region_code", "region_name", "period_end", "field", "value"])
    ind = re.sub(r"^(주간|월간)\s*", "", title).replace(" ", "")
    df["freq"] = "W" if mw == "02" else "M"
    df["indicator"] = ind
    df["series_id"] = df.freq + "_" + ind + "_" + df.region_code + "_" + df.field
    return df.drop_duplicates(["series_id", "period_end"], keep="last")


def pick_full_period(title: str, mw: str, verbose=True):
    """'전체' 기간 값을 찾는다: 가장 오래된 기준날짜를 주는 후보."""
    best = None
    for p in PERIOD_CANDIDATES:
        time.sleep(REQUEST_DELAY)
        try:
            rows = walk(fetch(title, mw, p), mw)
        except Exception as e:
            if verbose:
                print(f"    기간={p!r:6s} 실패: {type(e).__name__} {str(e)[:80]}")
            continue
        if not rows:
            if verbose:
                print(f"    기간={p!r:6s} 기록 0")
            continue
        first = min(r[2] for r in rows)
        if verbose:
            print(f"    기간={p!r:6s} 기록 {len(rows):,}  시작 {first}")
        if best is None or first < best[1]:
            best = (p, first, rows)
    return best


def collect(full: bool = True, verbose=True) -> pd.DataFrame:
    frames = []
    for title, mw, on, _ in INDICATORS:
        if not on:
            continue
        print(f"[{title}]")
        if full:
            best = pick_full_period(title, mw, verbose)
            if not best:
                print("  -> 수집 실패")
                continue
            p, first, rows = best
            print(f"  -> 기간={p!r} 사용 (시작 {first})")
        else:
            time.sleep(REQUEST_DELAY)
            rows = walk(fetch(title, mw, REFRESH_PERIOD), mw)
        frames.append(to_frame(rows, title, mw))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


# ---------------------------------------------------------------- probe
def probe():
    title, mw = INDICATORS[0][0], INDICATORS[0][1]
    js = fetch(title, mw, "2")
    print("응답 최상위 키:", list(js.keys()))
    body = js.get("dataBody", {})
    print("dataBody 키:", list(body.keys()) if isinstance(body, dict) else type(body))
    data = body.get("data") if isinstance(body, dict) else None
    if isinstance(data, dict):
        print("dataBody.data 키:", list(data.keys()))
    txt = json.dumps(js, ensure_ascii=False)
    print("응답 앞부분:", txt[:1200])
    rows = walk(js, mw)
    df = to_frame(rows, title, mw)
    if df.empty:
        print("[경고] '기준날짜' 기록을 찾지 못함. 위 응답 앞부분을 보여주세요.")
        return
    print(f"\n기록 {len(rows):,}개 | 지역 {df.region_code.nunique()}개 | 필드 {sorted(df.field.unique())}")
    print(df.groupby(["region_code", "region_name"]).period_end.agg(["min", "max", "size"]).head(30).to_string())
    print("\n'전체' 기간 값 찾기:")
    for t, m, on, _ in INDICATORS[:1]:
        pick_full_period(t, m, True)


# ---------------------------------------------------------------- DB
_OPTS = "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci"
DDL = [
    f"""CREATE TABLE IF NOT EXISTS {T_INFO} (
    series_id VARCHAR(150) NOT NULL, freq CHAR(1) NOT NULL, indicator VARCHAR(50) NOT NULL,
    region_code VARCHAR(20) NOT NULL, region_name VARCHAR(50) NULL, field VARCHAR(50) NOT NULL,
    unit VARCHAR(20) NOT NULL DEFAULT 'index', star TINYINT NOT NULL DEFAULT 0 COMMENT '지표상회 핵심지표(★)',
    source VARCHAR(200) NULL, first_collected_at DATETIME NOT NULL, last_collected_at DATETIME NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (series_id), KEY idx_ind (indicator, region_code)) {_OPTS} COMMENT='KB 시장동향 지수 설명표 (STD-1)'""",
    f"""CREATE TABLE IF NOT EXISTS {T_DATA} (
    series_id VARCHAR(150) NOT NULL, period_end DATE NOT NULL, freq CHAR(1) NOT NULL, value DOUBLE NULL,
    first_collected_at DATETIME NOT NULL, last_collected_at DATETIME NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (series_id, period_end), KEY idx_period_end (period_end)) {_OPTS} COMMENT='KB 시장동향 지수 (STD-1)'""",
    f"""CREATE TABLE IF NOT EXISTS {T_VIN} (
    id BIGINT NOT NULL AUTO_INCREMENT, series_id VARCHAR(150) NOT NULL, period_end DATE NOT NULL,
    value DOUBLE NULL, change_type VARCHAR(10) NOT NULL, collected_at DATETIME NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id), KEY idx_key_time (series_id, period_end, collected_at)) {_OPTS} COMMENT='KB 시장동향 이력 (STD-1 vintage)'""",
]


def setup_universal_paths():
    here = Path(__file__).resolve().parent
    for start in (Path.cwd(), here):
        for parent in [start, *start.parents]:
            if (parent / "DATA").exists():
                for p in (str(parent), str(parent / "DATA")):
                    if p not in sys.path:
                        sys.path.insert(0, p)
                return parent
    raise FileNotFoundError("DATA 폴더를 찾지 못했습니다. investment_strategy 아래에서 실행하세요.")


def save(engine, df: pd.DataFrame, ts):
    from sqlalchemy import text
    star = {re.sub(r"^(주간|월간)\s*", "", t).replace(" ", "") + ("W" if m == "02" else "M"): s
            for t, m, _, s in INDICATORS}
    with engine.begin() as cx:
        for ddl in DDL:
            cx.execute(text(ddl))
        info = df.drop_duplicates("series_id")
        cx.execute(text(f"""INSERT INTO {T_INFO} (series_id, freq, indicator, region_code, region_name, field, star, source,
            first_collected_at, last_collected_at) VALUES (:s, :f, :i, :rc, :rn, :fd, :st, :src, :ts, :ts)
            ON DUPLICATE KEY UPDATE region_name = VALUES(region_name), star = VALUES(star), last_collected_at = VALUES(last_collected_at)"""),
            [{"s": r.series_id, "f": r.freq, "i": r.indicator, "rc": r.region_code, "rn": r.region_name, "fd": r.field,
              "st": int(star.get(r.indicator + r.freq, 0) and r.field == "매매거래지수"), "src": API, "ts": ts}
             for r in info.itertuples(index=False)])
        old = {(s, p): v for s, p, v in cx.execute(text(
            f"SELECT series_id, period_end, value FROM {T_DATA} WHERE series_id IN :ids").bindparams(
            __import__("sqlalchemy").bindparam("ids", expanding=True)), {"ids": list(info.series_id)})}
        recs, vin = [], []
        for r in df.itertuples(index=False):
            rec = {"s": r.series_id, "p": r.period_end, "f": r.freq, "v": r.value, "ts": ts}
            recs.append(rec)
            k = (r.series_id, r.period_end)
            if k not in old:
                vin.append({**rec, "c": "new"})
            elif old[k] is None or abs(old[k] - r.value) > 1e-9:
                vin.append({**rec, "c": "revised"})
        for i in range(0, len(recs), 5000):
            cx.execute(text(f"""INSERT INTO {T_DATA} (series_id, period_end, freq, value, first_collected_at, last_collected_at)
                VALUES (:s, :p, :f, :v, :ts, :ts)
                ON DUPLICATE KEY UPDATE value = VALUES(value), last_collected_at = VALUES(last_collected_at)"""), recs[i:i + 5000])
        for i in range(0, len(vin), 5000):
            cx.execute(text(f"""INSERT INTO {T_VIN} (series_id, period_end, value, change_type, collected_at)
                VALUES (:s, :p, :v, :c, :ts)"""), vin[i:i + 5000])
    return len(recs), len(vin)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="저장 없이 응답 구조와 '전체' 기간 값 확인")
    ap.add_argument("--dry-run", action="store_true", help="CSV 저장")
    ap.add_argument("--refresh", action="store_true", help=f"최근 {REFRESH_PERIOD}년만 다시 받음 (정기 실행용)")
    args = ap.parse_args()
    if args.probe:
        probe()
        return
    df = collect(full=not args.refresh)
    if df.empty:
        print("[경고] 수집 0건. --probe 로 응답 구조를 확인하세요.")
        return
    nat = df[(df.field == "매매거래지수")]
    print(f"\n수집 {len(df):,}행, 시리즈 {df.series_id.nunique()}개")
    if not nat.empty:
        g = nat.groupby(["freq", "region_name"]).period_end.agg(["min", "max", "size"])
        print(g.head(10).to_string())
    if args.dry_run:
        out = Path(__file__).resolve().parent / f"kb_market_trend_dryrun_{datetime.now():%Y%m%d}.csv"
        df.to_csv(out, index=False, encoding="utf-8-sig")
        print(f"[dry-run] CSV: {out}")
        return
    setup_universal_paths()
    import config
    engine = config.get_engine(config.get_db_info())
    n, nv = save(engine, df, now_kst())
    print(f"저장 {n:,}행, 신규/수정 {nv:,}행 -> {T_DATA}")


if __name__ == "__main__":
    main()
