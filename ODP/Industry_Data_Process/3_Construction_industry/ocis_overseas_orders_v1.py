# -*- coding: utf-8 -*-
"""
ocis_overseas_orders_v1.py  -- 해외건설통합정보서비스(OCIS) 수주통계 -> investar 적재 (v1, 2026-11-30)

출처 : OCIS 수주통계 > 요약현황 화면이 쓰는 내부 JSON API (공식 OpenAPI 아님, 로그인 불필요)
       GET https://www.ocis.go.kr/stat/api/overview/chart/{id}   (파라미터 없음, JSESSIONID 세션 필요)
  n0000 : 연도별 수주액 2010~올해.  amt=연간 합계, amt1=올해 같은 날짜까지(동기), amt2=그 이후
  n1105 : 일별 누계 (MMDD 365개).  camt=올해 누계, pamt=작년 누계
  n0002 : 6개 분류별 (지역 추정) cur=올해 누계, pre=작년 동기, pyr=작년 연간
  n0003 : 6개 분류별 (공종 추정) cur/pre/pyr
  단위 : 억불, 정수로 반올림된 값 (2026-11-30 확인. 요약표 24,725,783천불 = 247억불)

월별 값 : n1105 의 월말 누계를 차분해서 만든다 (올해, 작년 두 해만).
  * 억불 단위 반올림이라 월별 값에 +-1억불 정도 오차가 있다. 지표상회 원본(천불)과는 정밀도가 다르다.
  * 이 API 는 2년치만 주므로, 매일 실행해 쌓아 두는 것이 곧 이력이다. 2024년 이전 월별은
    OCIS 다른 화면(연도별현황 등)의 API 를 찾거나 수주통계 PDF 에서 한 번만 옮겨야 한다.
  * camt 는 오늘 이후 날짜에도 마지막 값이 채워져 오므로, 실행일(KST)까지만 쓴다.

저장 (investar, STD-1)
  kr_ocis_orders_info      : 시리즈 설명표 (PK series_id)
  kr_ocis_orders           : 값 최신본 (PK series_id, period_end)
     TOTAL_Y   연간 합계 (n0000 amt, 연말일)
     CUM_D     일별 누계 (n1105, 올해는 실행일까지, 작년은 연말까지)
     MONTH_M   월별 수주액 (월말 누계 차분, 완료된 달만)
  kr_ocis_orders_vintage   : 값이 처음 들어오거나 바뀐 이력
  kr_ocis_orders_category  : 분류별 스냅샷 (PK as_of, cat_type, idx)  -- 라벨은 추정, 화면으로 확인 필요

사용
  python ocis_overseas_orders_v1.py --probe     # 받기만 하고 월별 결과 출력
  python ocis_overseas_orders_v1.py --dry-run   # CSV 저장
  python ocis_overseas_orders_v1.py             # 정기 실행 (매일 1회 권장)
코드에 이모지 없음.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

BASE = "https://www.ocis.go.kr"
PAGE = BASE + "/stat/overview"
API = BASE + "/stat/api/overview/chart/{}"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
REQUEST_DELAY = 1.5
UNIT = "100m_usd"   # 억불
KST = timezone(timedelta(hours=9))

# 분류 라벨 (추정). 2025년 체코 원전 수주가 n0002 4번째(유럽)와 n0003 3번째(산업설비)에 잡히는 것과 일치.
# 수주통계 화면의 차트 범례로 순서를 확인한 뒤 고칠 것.
CAT_LABELS = {
    "n0002": ("region", ["중동", "아시아", "태평양북미", "유럽", "아프리카", "중남미"]),
    "n0003": ("work", ["토목", "건축", "산업설비", "전기", "통신", "용역"]),
}
LABELS_VERIFIED = False

T_INFO, T_DATA, T_VIN, T_CAT = "kr_ocis_orders_info", "kr_ocis_orders", "kr_ocis_orders_vintage", "kr_ocis_orders_category"
SERIES = {
    "TOTAL_Y": ("Y", "해외건설 연간 수주액 (OCIS n0000 amt)", 0),
    "CUM_D":   ("D", "해외건설 연초 누계 수주액 (OCIS n1105)", 0),
    "MONTH_M": ("M", "해외건설 월별 수주액 (월말 누계 차분) = 지표상회 해외_건설수주액", 1),
}


def now_kst():
    return datetime.now(KST).replace(tzinfo=None, microsecond=0)


def today_kst():
    return datetime.now(KST).date()


# ---------------------------------------------------------------- 수집
def fetch_all() -> dict:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
    r = s.get(PAGE, timeout=30)
    r.raise_for_status()
    s.headers.update({"Accept": "application/json, text/javascript, */*; q=0.01",
                      "X-Requested-With": "XMLHttpRequest", "Referer": PAGE})
    out = {}
    for ep in ("n0000", "n1105", "n0002", "n0003"):
        time.sleep(REQUEST_DELAY)
        r = s.get(API.format(ep), timeout=30)
        r.raise_for_status()
        out[ep] = r.json()
    return out


# ---------------------------------------------------------------- 변환
def build(raw: dict, run_date: date):
    """-> (data_df[series_id, period_end, freq, value], cat_df, checks)"""
    rows, checks = [], []
    # 연간
    a = raw["n0000"]
    years = [int(y) for y in a["year"]]
    cur_year = max(years)
    for y, v in zip(years, a["amt"]):
        if y < cur_year:          # 올해는 진행 중이라 연간 합계로 저장하지 않음 (누계로 저장)
            rows.append(("TOTAL_Y", date(y, 12, 31), "Y", float(v)))
    bad = [y for y, a1, a2, t in zip(years, a["amt1"], a["amt2"], a["amt"]) if a1 + a2 != t]
    checks.append(f"n0000 amt1+amt2=amt 불일치 연도: {bad or '없음'}")

    # 일별 누계
    d = raw["n1105"]
    cut = run_date.strftime("%m%d")
    cum = {"cur": {}, "prev": {}}
    for mmdd, cv, pv in zip(d["yymm"], d["camt"], d["pamt"]):
        m, dd = int(mmdd[:2]), int(mmdd[2:])
        try:
            dt_prev = date(cur_year - 1, m, dd)
        except ValueError:
            dt_prev = None
        if dt_prev:
            cum["prev"][dt_prev] = float(pv)
        if mmdd <= cut:
            try:
                cum["cur"][date(cur_year, m, dd)] = float(cv)
            except ValueError:
                pass
    for k in ("prev", "cur"):
        for dt, v in cum[k].items():
            rows.append(("CUM_D", dt, "D", v))

    # 월별 (월말 누계 차분). 올해는 실행일이 속한 달은 제외 (미완료)
    for k, year in (("prev", cur_year - 1), ("cur", cur_year)):
        s = pd.Series(cum[k]).sort_index()
        if s.empty:
            continue
        s.index = pd.to_datetime(s.index)
        me = s.groupby(s.index.month).last()
        last_m = 12 if k == "prev" else run_date.month - 1
        prev_v = 0.0
        for m in range(1, last_m + 1):
            if m not in me.index:
                continue
            v = float(me[m])
            pe = (pd.Timestamp(year, m, 1) + pd.offsets.MonthEnd(0)).date()
            rows.append(("MONTH_M", pe, "M", v - prev_v))
            prev_v = v
        if k == "prev":
            tot = next((t for y, t in zip(years, a["amt"]) if y == year), None)
            checks.append(f"{year} 월별 합 {prev_v:.0f} vs 연간 {tot} (반올림 차이 +-1 허용)")
    data = pd.DataFrame(rows, columns=["series_id", "period_end", "freq", "value"])

    # 분류별 스냅샷
    cats = []
    for ep, (ctype, labels) in CAT_LABELS.items():
        c = raw[ep]
        for i, (cv, pv, yv) in enumerate(zip(c["cur"], c["pre"], c["pyr"])):
            cats.append({"as_of": run_date, "cat_type": ctype, "idx": i + 1,
                         "label": labels[i] if i < len(labels) else f"{ctype}{i+1}",
                         "label_verified": int(LABELS_VERIFIED),
                         "cur_ytd": float(cv), "prev_same_period": float(pv), "prev_year_total": float(yv)})
        checks.append(f"{ep} cur 합 {sum(c['cur'])} (올해 누계와 같아야 함)")
    return data, pd.DataFrame(cats), checks


# ---------------------------------------------------------------- DB
_OPTS = "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci"
DDL = [
    f"""CREATE TABLE IF NOT EXISTS {T_INFO} (
    series_id VARCHAR(20) NOT NULL, freq CHAR(1) NOT NULL, title VARCHAR(200) NULL,
    unit VARCHAR(20) NOT NULL DEFAULT '{UNIT}', currency CHAR(3) NOT NULL DEFAULT 'USD',
    star TINYINT NOT NULL DEFAULT 0 COMMENT '지표상회 핵심지표(★)', source VARCHAR(200) NULL,
    first_collected_at DATETIME NOT NULL, last_collected_at DATETIME NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (series_id)) {_OPTS} COMMENT='OCIS 해외건설 수주 시리즈 설명표 (STD-1)'""",
    f"""CREATE TABLE IF NOT EXISTS {T_DATA} (
    series_id VARCHAR(20) NOT NULL, period_end DATE NOT NULL, freq CHAR(1) NOT NULL,
    value DOUBLE NULL COMMENT '억불',
    first_collected_at DATETIME NOT NULL, last_collected_at DATETIME NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (series_id, period_end), KEY idx_period_end (period_end)) {_OPTS} COMMENT='OCIS 해외건설 수주 (STD-1)'""",
    f"""CREATE TABLE IF NOT EXISTS {T_VIN} (
    id BIGINT NOT NULL AUTO_INCREMENT, series_id VARCHAR(20) NOT NULL, period_end DATE NOT NULL,
    value DOUBLE NULL, change_type VARCHAR(10) NOT NULL, collected_at DATETIME NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id), KEY idx_key_time (series_id, period_end, collected_at)) {_OPTS} COMMENT='OCIS 수주 이력 (STD-1 vintage)'""",
    f"""CREATE TABLE IF NOT EXISTS {T_CAT} (
    as_of DATE NOT NULL COMMENT '수집일 (KST)', cat_type VARCHAR(10) NOT NULL COMMENT 'region | work',
    idx TINYINT NOT NULL, label VARCHAR(20) NULL, label_verified TINYINT NOT NULL DEFAULT 0,
    cur_ytd DOUBLE NULL, prev_same_period DOUBLE NULL, prev_year_total DOUBLE NULL,
    collected_at DATETIME NOT NULL,
    PRIMARY KEY (as_of, cat_type, idx)) {_OPTS} COMMENT='OCIS 지역/공종별 수주 스냅샷 (억불)'""",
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


def save(engine, data: pd.DataFrame, cats: pd.DataFrame, ts):
    from sqlalchemy import text
    with engine.begin() as cx:
        for ddl in DDL:
            cx.execute(text(ddl))
        for sid, (freq, title, star) in SERIES.items():
            cx.execute(text(f"""INSERT INTO {T_INFO} (series_id, freq, title, star, source, first_collected_at, last_collected_at)
                VALUES (:s, :f, :t, :st, :src, :ts, :ts)
                ON DUPLICATE KEY UPDATE title = VALUES(title), star = VALUES(star), last_collected_at = VALUES(last_collected_at)"""),
                       {"s": sid, "f": freq, "t": title, "st": star, "src": API.format("*"), "ts": ts})
        old = {(s, p): v for s, p, v in cx.execute(text(f"SELECT series_id, period_end, value FROM {T_DATA}"))}
        recs, vin = [], []
        for r in data.itertuples(index=False):
            rec = {"s": r.series_id, "p": r.period_end, "f": r.freq, "v": r.value, "ts": ts}
            recs.append(rec)
            k = (r.series_id, r.period_end)
            if k not in old:
                vin.append({**rec, "c": "new"})
            elif old[k] is None or abs(old[k] - r.value) > 1e-9:
                vin.append({**rec, "c": "revised"})
        if recs:
            cx.execute(text(f"""INSERT INTO {T_DATA} (series_id, period_end, freq, value, first_collected_at, last_collected_at)
                VALUES (:s, :p, :f, :v, :ts, :ts)
                ON DUPLICATE KEY UPDATE value = VALUES(value), last_collected_at = VALUES(last_collected_at)"""), recs)
        if vin:
            cx.execute(text(f"""INSERT INTO {T_VIN} (series_id, period_end, value, change_type, collected_at)
                VALUES (:s, :p, :v, :c, :ts)"""), vin)
        crecs = [dict(r, collected_at=ts) for r in cats.to_dict("records")]
        if crecs:
            cx.execute(text(f"""INSERT INTO {T_CAT} (as_of, cat_type, idx, label, label_verified, cur_ytd,
                prev_same_period, prev_year_total, collected_at)
                VALUES (:as_of, :cat_type, :idx, :label, :label_verified, :cur_ytd, :prev_same_period, :prev_year_total, :collected_at)
                ON DUPLICATE KEY UPDATE label = VALUES(label), label_verified = VALUES(label_verified),
                cur_ytd = VALUES(cur_ytd), prev_same_period = VALUES(prev_same_period),
                prev_year_total = VALUES(prev_year_total), collected_at = VALUES(collected_at)"""), crecs)
    return len(recs), len(vin)


# ---------------------------------------------------------------- 실행
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--from-json", default=None, help="ocis_probe_*.json 이 있는 폴더로 오프라인 테스트")
    args = ap.parse_args()

    if args.from_json:
        import json
        p = Path(args.from_json)
        raw = {ep: json.loads(next(p.glob(f"*ocis_probe_{ep}.json")).read_text(encoding="utf-8"))
               for ep in ("n0000", "n1105", "n0002", "n0003")}
    else:
        raw = fetch_all()
    run_date = today_kst()
    data, cats, checks = build(raw, run_date)
    m = data[data.series_id == "MONTH_M"].copy()
    if m.empty or data.empty:
        print("[경고] 수집 0건. API 구조가 바뀌었는지 ocis_probe_v1.py 로 확인하세요.")
        return
    print(f"실행일 {run_date} | 행 {len(data)} (연간 {sum(data.series_id=='TOTAL_Y')}, 일별누계 {sum(data.series_id=='CUM_D')}, 월별 {len(m)})")
    for c in checks:
        print("  [점검]", c)
    print("\n월별 수주액 (억불)")
    print(m.assign(ym=pd.to_datetime(m.period_end).dt.strftime("%Y-%m"))[["ym", "value"]].to_string(index=False))
    if not LABELS_VERIFIED:
        print("\n[주의] 지역/공종 라벨은 추정입니다. 화면 범례로 순서를 확인한 뒤 CAT_LABELS 를 고치고 LABELS_VERIFIED=True")
    if args.probe:
        print(cats.to_string(index=False))
        return
    if args.dry_run:
        out = Path(__file__).resolve().parent
        data.to_csv(out / f"ocis_orders_dryrun_{run_date:%Y%m%d}.csv", index=False, encoding="utf-8-sig")
        cats.to_csv(out / f"ocis_orders_category_dryrun_{run_date:%Y%m%d}.csv", index=False, encoding="utf-8-sig")
        print(f"[dry-run] CSV 저장: {out}")
        return
    setup_universal_paths()
    import config
    engine = config.get_engine(config.get_db_info())
    n, nv = save(engine, data, cats, now_kst())
    print(f"\n저장 {n}행, 신규/수정 {nv}행 -> {T_DATA}, 분류 스냅샷 {len(cats)}행 -> {T_CAT}")


if __name__ == "__main__":
    main()
