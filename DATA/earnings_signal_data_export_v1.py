# -*- coding: utf-8 -*-
"""
earnings_signal_data_export_v1.py
실적 신호 시험(식품, 반도체)에 필요한 자료를 investar DB 에서 뽑아 zip 하나로 묶는다.
읽기 전용: SELECT 만 실행하며 DB 를 바꾸지 않는다.

실행: investment_strategy 폴더 아래에 두고 PyCharm 에서 실행
결과: 같은 폴더의 earnings_signal_data.zip
"""
import os
import sys
import zipfile
from pathlib import Path

import pandas as pd
from sqlalchemy import text

INCLUDE_DATAGUIDE = True   # DataGuide 자료를 밖으로 내보내면 안 되면 False
LIMIT_SEC = 300

# 이미 만들어진 실적 추정 체계(fd_)의 매핑, 규칙, 성적, 현재 추정
FD_TABLES = ["fd_driver_ref_2g", "fd_target_2g", "fd_op_rule", "fd_op_rule_2g", "fd_forecast_2d",
             "fd_eval_2b", "fd_eval_2d", "fd_live_2d", "fd_live_2g", "fd_rev_check_2g"]

QUERIES = {
    "ind_data": "SELECT series_key, period_end, value FROM kr_industry_indicator_data",
    "semi_data": "SELECT name, period_end, value, unit, source FROM korea_semiconductor_indicators",
    "bok": "SELECT Index_Name, Date, Value, available_at FROM bok_economic_indicators",
    "tw_revenue": "SELECT ticker, company_name, period_end, revenue FROM tw_revenue_monthly",
    "trade_hs6": "SELECT date, root_hs_code, indicator, value FROM korea_monthly_trade_data "
                 "WHERE CHAR_LENGTH(root_hs_code) <= 6 AND date >= '2010-01-01' "
                 "AND indicator IN ('expDlr','impDlr','expWgt','impWgt')",
    "earnings_event": "SELECT entity_id, fiscal_quarter, event_type, rcept_dt, revenue_won FROM fd_earnings_event",
    "fx_monthly": "SELECT * FROM v_korea_fx_monthly_wide",
    "chk_dart_v2": "SELECT bsns_year, quarter, COUNT(DISTINCT ticker) AS n FROM korea_fs_data_from_DART_V2 GROUP BY 1,2",
    "chk_dart_v3": "SELECT bsns_year, quarter, COUNT(DISTINCT ticker) AS n FROM korea_fs_data_from_DART_V3 GROUP BY 1,2",
    "chk_consensus_daily": "SELECT target_period_end, MIN(asof_date) AS first_asof, MAX(asof_date) AS last_asof, "
                           "COUNT(*) AS n FROM kr_revenue_consensus_daily GROUP BY 1",
}
DG_QUERY = ("SELECT date, ticker, company_name, item_code, indicator, value FROM korea_fs_data_from_DG "
            "WHERE indicator IN ('매출액(천원)','매출원가(천원)','영업이익(천원)','재고자산(*)(천원)')")


def find_root(start):
    for p in [start] + list(start.parents):
        if (p / "DATA" / "config.py").exists():
            return p
    raise SystemExit("DATA/config.py 를 찾지 못했습니다. investment_strategy 폴더 아래에 두고 실행하세요.")


def fd_files(root):
    """fd_ 체계를 만든 코드와 설명 문서가 어디 있는지 파일 이름만 적는다 (내용은 읽지 않음)."""
    rows, skip = [], {".git", ".idea", "venv", ".venv", "env", "node_modules", "__pycache__", "site-packages"}
    for d, subs, files in os.walk(str(root)):
        subs[:] = [s for s in subs if s not in skip]
        if "k4_forecast.py" in files or "live_2g.py" in files or "nowcast" in d.lower() or "fdriver" in d.lower():
            rows += [(os.path.relpath(d, str(root)), f) for f in files]
    return pd.DataFrame(sorted(set(rows)), columns=["folder", "file"])


def main():
    here = Path(__file__).resolve().parent
    root = find_root(here)
    sys.path.insert(0, str(root / "DATA"))
    sys.path.insert(1, str(root))
    from config import get_db_info, get_engine
    engine = get_engine(get_db_info())
    jobs = {t: "SELECT * FROM `%s`" % t for t in FD_TABLES}
    jobs.update(QUERIES)
    if INCLUDE_DATAGUIDE:
        jobs["dg_quarterly"] = DG_QUERY
    zp, logs = here / "earnings_signal_data.zip", []
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for i, (name, sql) in enumerate(jobs.items(), 1):
            print("%d/%d %s ..." % (i, len(jobs), name), end=" ", flush=True)
            try:
                with engine.connect() as c:
                    try:
                        c.execute(text("SET SESSION max_statement_time=%d" % LIMIT_SEC))
                    except Exception:
                        pass
                    r = c.execute(text(sql))
                    df = pd.DataFrame(r.fetchall(), columns=list(r.keys()))
                z.writestr(name + ".csv", df.to_csv(index=False).encode("utf-8-sig"))
                logs.append((name, "OK", len(df), ""))
                print("%d행" % len(df))
            except Exception as e:
                msg = str(getattr(e, "orig", None) or type(e).__name__)[:200]
                logs.append((name, "FAIL", 0, msg))
                print("실패:", msg)
        z.writestr("fd_files.csv", fd_files(root).to_csv(index=False).encode("utf-8-sig"))
        z.writestr("log.csv", pd.DataFrame(logs, columns=["item", "status", "rows", "message"])
                   .to_csv(index=False).encode("utf-8-sig"))
    print("\n완료. 실패 %d건, 파일 크기 %.1fMB" % (sum(l[1] != "OK" for l in logs), zp.stat().st_size / 1048576))
    print("아래 파일 하나를 Claude 대화창에 올려 주세요:\n  %s" % zp)


if __name__ == "__main__":
    main()
