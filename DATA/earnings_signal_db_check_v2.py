# -*- coding: utf-8 -*-
"""
earnings_signal_db_check_v2.py
DB 점검 (읽기 전용: SELECT 만 실행, DB 를 바꾸지 않음)
v2: 모든 표의 데이터 기간, 중복 의심, 백업/구버전 추정, 어떤 코드가 쓰는지까지 확인 -> 40_cleanup_review.csv

실행: investment_strategy 폴더 아래 아무 곳에 두고 PyCharm 에서 실행
결과: 같은 폴더의 earnings_signal_db_check.zip (이 파일 하나만 올리면 됨)
접속 정보는 DATA/config.py 에서 읽고 결과 파일에는 쓰지 않음
"""
import datetime as dt
import os
import re
import sys
import zipfile
from pathlib import Path

import pandas as pd
from sqlalchemy import text

LIMIT_SEC = 60        # 조회 하나의 최대 시간(초)
MAP_MAX_ROWS = 20000  # 매핑 표에서 내보낼 최대 행 수

# 내용을 통째로 봐야 하는 표 (지표 이름표, 기업 매핑, 종목 표)
FULL_TABLES = [
    "fd_driver_map_2d", "kr_company_hs_map", "korea_company_region_hscode_map",
    "kr_industry_indicator_info", "kr_industry_indicator_map",
    "us_fred_series_info", "kr_komis_mineral_price_info",
    "kr_customs_trade_country_info", "gl_security_master",
]
# 항목별 기간과 건수를 볼 표: (표, 항목 컬럼, 날짜 컬럼)
COVERAGE = [
    ("korea_monthly_trade_data", "root_hs_code", "date"),
    ("kr_industry_indicator_data", "series_key", "period_end"),
    ("bok_economic_indicators", "Index_Name", "Date"),
    ("us_fred_data", "series_id", "period_end"),
    ("us_export_data", "hs_code", "date"),
    ("us_import_data", "hs_code", "date"),
    ("tw_revenue_monthly", None, "period_end"),
    ("korea_fs_data_from_DG", "indicator", "date"),
    ("korea_revenue_forecast_result", None, "updated_at"),
    ("kr_opm_forecast_quarterly", None, "target_period_end"),
]


STALE_DAYS = 180      # 데이터 최신일이 이보다 오래되면 '오래됨'
DATA_DATE = ["period_end", "date", "trade_date", "base_date", "target_period_end", "yyyymm", "ym", "bsns_year", "year"]
LOAD_DATE = ["last_collected_at", "updated_at", "loaded_at", "collected_at", "created_at", "forecast_at"]
SKIP_DIRS = {".git", ".idea", "venv", ".venv", "env", "node_modules", "__pycache__", "site-packages",
             ".ipynb_checkpoints"}
OLD_WORDS = re.compile(r"(^|_)(backup|bak|old|tmp|temp|copy|test|legacy|orig)(_|\d|$)", re.I)


def parse_date(v):
    """날짜, 'YYYYMM', 'YYYY' 등을 날짜로 바꾼다. 못 바꾸면 None."""
    if v is None:
        return None
    t = str(v).strip()
    try:
        if re.fullmatch(r"\d{4}", t):
            r = pd.Timestamp(int(t), 12, 31)
        elif re.fullmatch(r"\d{6}", t):
            r = pd.Timestamp(int(t[:4]), int(t[4:]), 1) + pd.offsets.MonthEnd(0)
        else:
            r = pd.Timestamp(t)
        return None if pd.isna(r) else r.tz_localize(None)
    except (ValueError, TypeError, OverflowError):
        return None


def base_name(t):
    """버전, 백업, 날짜 꼬리를 뗀 이름 (비슷한 이름 묶기용). _vintage 는 정상 이력 표라 그대로 둔다."""
    b = t.lower()
    while True:
        n = re.sub(r"_(v\d+|\d{4,14}|backup|bak|old|tmp|temp|copy|test|legacy|orig)$", "", b)
        if n == b:
            return b
        b = n


def scan_code(root, names):
    """프로젝트의 .py/.ipynb/.sql 에 표 이름이 나오는 파일을 찾는다. 파일 이름만 기록하고 코드 내용은 저장하지 않는다."""
    low = {n.lower() for n in names}
    used, n_files, failed = {n: set() for n in low}, 0, 0
    me = Path(__file__).name
    for d, subs, files in os.walk(str(root)):
        subs[:] = [x for x in subs if x not in SKIP_DIRS]
        for f in files:
            if not f.lower().endswith((".py", ".ipynb", ".sql")) or f.startswith("earnings_signal_db_check") or f == me:
                continue
            p = Path(d) / f
            try:
                if p.stat().st_size > 60 * 1048576:
                    failed += 1
                    continue
                words = set(re.findall(r"\w+", p.read_text(encoding="utf-8", errors="ignore").lower()))
            except OSError:
                failed += 1
                continue
            n_files += 1
            for t in words & low:
                used[t].add(f)
    return used, n_files, failed


def review(q, root, tables, cols, views):
    """모든 표를 훑어 정리 후보를 표시한다. 삭제 결정이 아니라 사람이 확인할 목록이다."""
    base = tables[tables["table_type"] == "BASE TABLE"]
    names = list(base["table_name"])
    print("코드에서 표 이름을 찾는 중 ...")
    used, n_files, n_fail = scan_code(root, names)
    print("  코드 파일 %d개 확인 (못 읽은 파일 %d개)" % (n_files, n_fail))
    vtext = " ".join(str(v).lower() for v in views["view_definition"]) if views is not None else ""
    today = pd.Timestamp(dt.date.today())
    rows = []
    for i, t in enumerate(names, 1):
        print("  표 %d/%d %s" % (i, len(names), t))
        c = cols[cols["table_name"] == t].sort_values("pos")
        cn = {x.lower(): x for x in c["column_name"]}
        dcol = next((cn[x] for x in DATA_DATE if x in cn), None)
        lcol = next((cn[x] for x in LOAD_DATE if x in cn), None)
        if dcol is None:
            m = c[c["column_type"].str.lower().str.startswith(("date", "timestamp"))
                  & ~c["column_name"].str.lower().isin(LOAD_DATE)]
            dcol = m["column_name"].iloc[0] if len(m) else None

        def one(expr, label):
            r = q("SELECT %s FROM `%s`" % (expr, t), t + label)
            return list(r.iloc[0]) if r is not None and len(r) else None

        cnt = one("COUNT(*)", " 건수")
        # 숫자형 날짜 컬럼에는 예측 등 미래 값이 있을 수 있어 그대로 기록한다
        rng = one("MIN(`%s`), MAX(`%s`)" % (dcol, dcol), " 기간") if dcol else None
        ld = one("MAX(`%s`)" % lcol, " 적재일") if lcol else None
        info = base[base["table_name"] == t].iloc[0]
        rows.append({
            "table_name": t, "rows": cnt[0] if cnt else None, "size_mb": info["size_mb"],
            "date_col": dcol, "first_date": rng[0] if rng else None, "last_date": rng[1] if rng else None,
            "load_col": lcol, "last_loaded": ld[0] if ld else None,
            "has_pk": bool((c["column_key"] == "PRI").any()),
            "code_files": len(used[t.lower()]), "code_examples": "; ".join(sorted(used[t.lower()])[:5]),
            "used_in_view": bool(re.search(r"\b%s\b" % re.escape(t.lower()), vtext)),
            "_sig": "|".join(sorted(x.lower() for x in c["column_name"])), "_base": base_name(t)})
    df = pd.DataFrame(rows)
    flags, sames, sims = [], [], []
    for _, r in df.iterrows():
        f = []
        same = df[(df["_sig"] == r["_sig"]) & (df["table_name"] != r["table_name"])]
        sim = df[(df["_base"] == r["_base"]) & (df["table_name"] != r["table_name"])]
        twin = same[(same["rows"] == r["rows"]) & (same["last_date"].astype(str) == str(r["last_date"]))
                    & (same["first_date"].astype(str) == str(r["first_date"]))]
        if r["rows"] == 0:
            f.append("빈 표")
        elif len(twin) and pd.notna(r["rows"]):
            f.append("중복 의심(컬럼, 건수, 기간 같음)")
        if len(sim):
            f.append("이름이 비슷한 표 있음")
        if OLD_WORDS.search(r["table_name"]):
            f.append("백업/임시 이름")
        last = parse_date(r["last_date"])
        load = parse_date(r["last_loaded"])
        if last is not None and (today - last).days > STALE_DAYS:
            f.append("데이터 %d일 전에 멈춤" % (today - last).days)
        elif last is None and load is not None and (today - load).days > STALE_DAYS:
            f.append("적재 %d일 전에 멈춤" % (today - load).days)
        elif last is None and load is None and r["rows"] != 0:
            f.append("날짜 확인 못 함")
        if r["code_files"] == 0 and not r["used_in_view"]:
            f.append("쓰는 코드 못 찾음")
        if not r["has_pk"]:
            f.append("기본키 없음")
        flags.append("; ".join(f))
        sames.append("; ".join(same["table_name"][:8]))
        sims.append("; ".join(sim["table_name"][:8]))
    df.insert(1, "check", flags)
    df["same_columns_as"], df["similar_name"] = sames, sims
    return df.drop(columns=["_sig", "_base"]).sort_values("table_name")


def find_root(start):
    for p in [start] + list(start.parents):
        if (p / "DATA" / "config.py").exists():
            return p
    raise SystemExit("DATA/config.py 를 찾지 못했습니다. investment_strategy 폴더 아래에 두고 실행하세요.")


def main():
    here = Path(__file__).resolve().parent
    root = find_root(here)
    sys.path.insert(0, str(root / "DATA"))
    sys.path.insert(1, str(root))
    from config import get_db_info, get_engine
    engine = get_engine(get_db_info())
    logs, out = [], {}

    def q(sql, name):
        """오류가 나도 멈추지 않고 이유를 기록한다."""
        try:
            with engine.connect() as c:
                try:
                    c.execute(text("SET SESSION max_statement_time=%d" % LIMIT_SEC))
                except Exception:
                    pass  # MySQL 에는 이 설정이 없음
                r = c.execute(text(sql))
                df = pd.DataFrame(r.fetchall(), columns=list(r.keys()))
            logs.append((name, "OK", len(df), ""))
            return df
        except Exception as e:
            msg = str(getattr(e, "orig", None) or type(e).__name__)[:200]
            logs.append((name, "FAIL", 0, msg))
            return None

    tables = q("SELECT table_name AS table_name, table_type AS table_type, table_rows AS approx_rows, "
               "ROUND((data_length+index_length)/1048576,1) AS size_mb, update_time AS update_time "
               "FROM information_schema.tables WHERE table_schema=DATABASE() ORDER BY 1", "tables")
    if tables is None:
        raise SystemExit("DB 접속 실패: " + logs[-1][3])
    cols = q("SELECT table_name AS table_name, ordinal_position AS pos, column_name AS column_name, "
             "column_type AS column_type, column_key AS column_key "
             "FROM information_schema.columns WHERE table_schema=DATABASE() ORDER BY 1,2", "columns")
    out["00_tables"], out["01_columns"] = tables, cols
    real = {t.lower(): t for t in tables["table_name"]}
    print("표 %d개를 찾았습니다." % len(tables))

    for t in FULL_TABLES:
        if t.lower() not in real:
            logs.append((t, "없음", 0, "DB 에 이 표가 없음"))
            continue
        print("내용 읽는 중:", t)
        df = q("SELECT * FROM `%s` LIMIT %d" % (real[t.lower()], MAP_MAX_ROWS), t)
        if df is not None:
            out["10_" + t] = df

    for t, key, d in COVERAGE:
        if t.lower() not in real:
            logs.append((t, "없음", 0, "DB 에 이 표가 없음"))
            continue
        print("기간 확인 중:", t)
        n = real[t.lower()]
        k = "`%s` AS item, " % key if key else ""
        g = " GROUP BY `%s`" % key if key else ""
        df = q("SELECT %sMIN(`%s`) AS first_date, MAX(`%s`) AS last_date, COUNT(*) AS n FROM `%s`%s"
               % (k, d, d, n, g), t + " 기간")
        if df is not None:
            out["20_period_" + t] = df
        s = q("SELECT * FROM `%s` LIMIT 5" % n, t + " 예시")
        if s is not None:
            out["30_sample_" + t] = s

    views = q("SELECT table_name AS table_name, view_definition AS view_definition "
              "FROM information_schema.views WHERE table_schema=DATABASE()", "views")
    rv = review(q, root, tables, cols, views)
    out["40_cleanup_review"] = rv

    out["99_log"] = pd.DataFrame(logs, columns=["item", "status", "rows", "message"])
    zp = here / "earnings_signal_db_check.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, df in out.items():
            z.writestr(name + ".csv", df.to_csv(index=False).encode("utf-8-sig"))
    bad = [l for l in logs if l[1] != "OK"]
    print("\n정리 확인이 필요한 표: %d개 / 전체 %d개 (삭제한 것은 없습니다)" % ((rv["check"] != "").sum(), len(rv)))
    print("완료 %s" % dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
    for l in bad:
        print("  확인 필요:", l[0], "|", l[1], "|", l[3])
    print("아래 파일 하나를 Claude 대화창에 올려 주세요:\n  %s" % zp)


if __name__ == "__main__":
    main()
