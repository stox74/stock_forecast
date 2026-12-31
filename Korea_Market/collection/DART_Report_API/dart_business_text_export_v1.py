# -*- coding: utf-8 -*-
"""
dart_business_text_export_v1.py
회사마다 가장 최근 보고서에서 '무엇을 팔아 돈을 버는지' 적힌 부분만 뽑아 zip 하나로 묶는다.
기업과 수출 품목의 연결을 바로잡는 데 쓴다.

읽기 전용: SELECT 만 실행하며 DB 를 바꾸지 않는다. DART 에도 접속하지 않는다.
뽑는 항목: 사업의 개요, 주요 제품, 매출·수주, 원재료·생산설비 (항목마다 글자 수 상한이 있음)

실행: investment_strategy 폴더 아래에 두고 PyCharm 에서 오른쪽 클릭해 실행.
결과: 같은 폴더의 dart_business_text.zip
"""
import json
import sys
import time
import zipfile
from pathlib import Path

import pandas as pd
from sqlalchemy import text

CAP = {"BUSINESS.OVERVIEW": 3000, "BUSINESS.PRODUCT": 6000, "BUSINESS.SALES": 8000, "BUSINESS.RAW": 9000}
MAIN = ("BUSINESS.PRODUCT", "BUSINESS.SALES")
MIN_CHAR = 200             # 제품이나 매출 글이 이보다 짧은 보고서(첨부정정 등)는 건너뛰고 그 앞 보고서를 씀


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

    def read(sql, **kw):
        for i in range(3):                       # DB 연결이 끊기면 두 번 더 시도
            try:
                with engine.connect() as c:
                    r = c.execute(text(sql), kw)
                    return pd.DataFrame(r.fetchall(), columns=list(r.keys()))
            except Exception:
                if i == 2:
                    raise
                engine.dispose()
                time.sleep(3)

    print("1/3 회사 명단과 보고서 목록 읽는 중 ...")
    want = read("SELECT DISTINCT ticker FROM kr_earnings_signal")["ticker"].astype(str).str.zfill(6)
    rep = read("SELECT rcept_no, ticker, corp_name, report_nm, period_end, rcept_dt FROM kr_dart_report WHERE status = 'ok'")
    rep["ticker"] = rep["ticker"].astype(str).str.zfill(6)
    rep = rep[rep["ticker"].isin(set(want))].sort_values(["ticker", "period_end", "rcept_dt", "rcept_no"],
                                                         ascending=[True, False, False, False])
    groups = list(rep.groupby("ticker"))
    print(f"    대상 {want.nunique():,}개 회사, 보고서가 있는 회사 {len(groups):,}개")

    print("2/3 제품·매출·원재료 글 뽑는 중 ...")
    out, miss, t0 = [], sorted(set(want) - set(rep["ticker"])), time.time()
    codes = ", ".join(f"'{c}'" for c in CAP)
    for i, (tk, g) in enumerate(groups, 1):
        found = None
        for r in g.head(4).itertuples():
            d = read(f"SELECT section_code, title, text FROM kr_dart_report_section WHERE rcept_no = :r "
                     f"AND section_code IN ({codes}) ORDER BY seq", r=r.rcept_no)
            d["text"] = d["text"].fillna("").astype(str)
            if len(d) and d[d["section_code"].isin(MAIN)]["text"].str.len().sum() >= MIN_CHAR:
                found = (r, d)
                break
        if not found:
            miss.append(tk)
            continue
        r, d = found
        rec = {"ticker": tk, "name": r.corp_name, "report": r.report_nm, "period_end": str(r.period_end),
               "rcept_no": r.rcept_no, "rcept_dt": str(r.rcept_dt)}
        for code, cap in CAP.items():
            x = d[d["section_code"] == code]
            # 업종별로 목차가 나뉜 회사(제조·금융 겸업 등)는 제목을 붙여 이어 붙인다
            t = "\n".join((f"[{b}]\n" if len(x) > 1 else "") + a for a, b in zip(x["text"], x["title"].fillna(""))).strip()
            rec[code], rec[code + ".len"] = t[:cap], len(t)
        out.append(rec)
        if i % 100 == 0 or i == len(groups):
            el = (time.time() - t0) / 60
            print(f"    {i:,}/{len(groups):,}  지난 시간 {el:.1f}분, 남은 시간 약 {el / i * (len(groups) - i):.0f}분")

    print("3/3 파일로 묶는 중 ...")
    zp = here / "dart_business_text.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("business_text.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in out).encode("utf-8"))
        z.writestr("missing.csv", pd.DataFrame({"ticker": miss}).to_csv(index=False).encode("utf-8-sig"))
        for name, sql in {
            "hs_map": "SELECT * FROM kr_company_hs_map",
            "driver_ref": "SELECT * FROM fd_driver_ref_2g",
            "regional_status": "SELECT stage, status, MAX(win_end) AS last_window, COUNT(*) AS n, MAX(updated_at) AS updated "
                               "FROM korea_regional_collect_status GROUP BY stage, status",
        }.items():
            try:
                z.writestr(name + ".csv", read(sql).to_csv(index=False).encode("utf-8-sig"))
            except Exception as e:
                print(f"    [참고] {name} 는 읽지 못해 뺐습니다: {type(e).__name__}")
    print("\n================ 결과 ================")
    print(f"글을 뽑은 회사 {len(out):,}개, 뽑지 못한 회사 {len(miss):,}개" + (": " + ", ".join(miss[:30]) if miss else ""))
    print(f"파일 크기 {zp.stat().st_size / 1048576:.1f}MB. 아래 파일 하나를 Claude 대화창에 올려 주세요:\n  {zp}")


if __name__ == "__main__":
    main()
