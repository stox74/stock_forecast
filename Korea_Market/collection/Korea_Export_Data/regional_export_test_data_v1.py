# -*- coding: utf-8 -*-
"""
regional_export_test_data_v1.py
기업 소재지의 수출이 전국 수출보다 매출·이익을 잘 설명하는지 시험할 자료를 뽑아 zip 하나로 묶는다.
읽기 전용: SELECT 만 실행하며 DB 를 바꾸지 않는다. 외부 사이트(관세청, DART)에도 접속하지 않는다.

뽑는 것
  company_region     기업 소재지 (fd_company_region, 본사·공장)
  company_hs         기업과 HS 품목의 연결 (fd_driver_ref_2g, kr_company_hs_map)
  regional_export    위 기업들의 소재지 x 관련 HS 6자리의 월 수출액 (시군구, 시도 합계)
  national_hs6       같은 HS 6자리의 전국 합계 (지역 자료를 모두 더한 값)
  quality, collect_status, last_month   수집 상태 점검용

실행: investment_strategy 폴더 아래에 두고 PyCharm 에서 오른쪽 클릭해 실행. 결과는 같은 폴더의 regional_export_test_data.zip
"""
import re
import sys
import time
import zipfile
from pathlib import Path

import pandas as pd
from sqlalchemy import text

START = "2017-01-01"
LIMIT_SEC = 600            # 조회 하나가 이보다 오래 걸리면 멈춤
TOTAL_KEY = "00000"        # 시도 합계 행
MERGE_SIDO = {"29": "12", "46": "12"}   # 2026-07 부터 광주·전남이 12 로 합쳐짐


def find_root(start):
    for p in [start] + list(start.parents):
        if (p / "DATA" / "config.py").exists():
            return p
    raise SystemExit("DATA/config.py 를 찾지 못했습니다. investment_strategy 폴더 아래에 두고 실행하세요.")


def sido(v):
    s = re.sub(r"\.0$", "", str(v).strip()).zfill(2)
    return MERGE_SIDO.get(s, s)


def token(v):
    """시군구 이름의 첫 낱말. '수원시 영통구' 와 '수원시' 를 같은 곳으로 본다."""
    s = "" if v is None or pd.isna(v) else str(v).strip()
    return s.split()[0] if s else ""


def main():
    here = Path(__file__).resolve().parent
    root = find_root(here)
    sys.path.insert(0, str(root / "DATA"))
    sys.path.insert(1, str(root))
    from config import get_db_info, get_engine
    engine = get_engine(get_db_info())

    def read(sql, **kw):
        with engine.connect() as c:
            try:
                c.execute(text("SET SESSION max_statement_time=%d" % LIMIT_SEC))
            except Exception:
                pass
            r = c.execute(text(sql), kw)
            return pd.DataFrame(r.fetchall(), columns=list(r.keys()))

    print("1/4 기업 소재지와 관련 품목 읽는 중 ...")
    reg = read("SELECT entity_id, sido_cd, sgg_nm, site_type, weight, sido_cd_alt, sgg_nm_alt, method, n_mentions, "
               "source_doc, report_fy, context FROM fd_company_region")
    ref = read("SELECT entity_id, name, code, source, grade FROM fd_driver_ref_2g")
    hsm = read("SELECT ticker, hs_code FROM kr_company_hs_map")
    uni = read("SELECT hs6, parent_code FROM korea_regional_hs_universe")
    reg["entity_id"] = reg["entity_id"].astype(str).str.zfill(6)
    ref["entity_id"] = ref["entity_id"].astype(str).str.zfill(6)
    hsm["entity_id"] = hsm["ticker"].astype(str).str.replace(r"^A", "", regex=True).str.zfill(6)
    a = ref[ref["code"].astype(str).str.fullmatch(r"\d{4,10}")][["entity_id", "code"]].assign(src="linked")
    b = hsm.rename(columns={"hs_code": "code"})[["entity_id", "code"]].assign(src="company_map")
    chs = pd.concat([a, b]).drop_duplicates()
    chs["code"] = chs["code"].astype(str)
    hs6 = sorted(uni["hs6"].astype(str).str.zfill(6).unique())
    # 4자리는 그 아래 6자리 전부, 6자리 이상은 앞 6자리
    rows = [(e, c, s, h) for e, c, s in chs.itertuples(index=False)
            for h in ([x for x in hs6 if x.startswith(c)] if len(c) < 6 else [c[:6]])]
    chs6 = pd.DataFrame(rows, columns=["entity_id", "code", "src", "hs6"])
    r = pd.concat([reg[["entity_id", "sido_cd", "sgg_nm"]],
                   reg[["entity_id", "sido_cd_alt", "sgg_nm_alt"]].set_axis(["entity_id", "sido_cd", "sgg_nm"], axis=1)])
    r = r[r["sido_cd"].notna() & (r["sido_cd"].astype(str).str.strip() != "")]
    r["sd"], r["tk"] = r["sido_cd"].map(sido), r["sgg_nm"].map(token)
    m = r.merge(chs6, on="entity_id")
    need = set(zip(m["sd"], m["tk"], m["hs6"]))
    need_total = {(s, h) for s, _, h in need}
    want_hs = {h for _, h in need_total}
    print(f"    소재지가 있는 기업 {reg['entity_id'].nunique():,}개, 품목까지 이어진 기업 {m['entity_id'].nunique():,}개, "
          f"찾을 (지역, 품목) {len(need):,}개")
    if not need:
        raise SystemExit("소재지와 품목이 이어지는 기업이 없습니다. 이 화면을 Claude 에게 보내 주세요.")

    print("2/4 지역 수출을 한 달씩 읽는 중 (자료가 커서 시간이 걸립니다) ...")
    last = read("SELECT MAX(date) AS d FROM korea_regional_trade_data")["d"].iloc[0]
    months = pd.date_range(START, pd.Timestamp(last), freq="MS") + pd.offsets.MonthEnd(0)
    got, nat, fail, t0 = [], [], [], time.time()
    for i, d in enumerate(months, 1):
        try:
            x = read("SELECT sido_cd, sgg_cd, sgg_nm, hs_code, value FROM korea_regional_trade_data FORCE INDEX (PRIMARY) "
                     "WHERE date = :d AND indicator = 'expDlr' AND value > 0", d=str(d.date()))
        except Exception as e:
            fail.append((str(d.date()), str(getattr(e, "orig", None) or type(e).__name__)[:150]))
            print(f"    {d:%Y-%m} 실패: {fail[-1][1]}")
            if len(fail) >= 3 and len(fail) == i:
                raise SystemExit("처음 석 달을 모두 읽지 못했습니다. 이 화면을 Claude 에게 보내 주세요.")
            continue
        x["hs_code"] = x["hs_code"].astype(str)
        x = x[x["hs_code"].isin(want_hs)]
        x["sd"] = x["sido_cd"].map(sido)
        tot = x["sgg_cd"].astype(str) == TOTAL_KEY
        nat.append(x[tot].groupby("hs_code", as_index=False)["value"].sum().assign(date=d.date()))
        x["tk"] = x["sgg_nm"].map(token).where(~tot, "")
        keep = [((s, h) in need_total) if z else ((s, k, h) in need)
                for z, s, k, h in zip(tot, x["sd"], x["tk"], x["hs_code"])]
        x = x[pd.Series(keep, index=x.index, dtype=bool)]
        x["level"] = tot.reindex(x.index).map({True: "sido", False: "sgg"})
        got.append(x.groupby(["sd", "level", "sgg_nm", "hs_code"], as_index=False, dropna=False)["value"].sum().assign(date=d.date()))
        if i in (1, 3) or i % 10 == 0 or i == len(months):
            el = time.time() - t0
            print(f"    {d:%Y-%m} ({i}/{len(months)})  지난 시간 {el / 60:.1f}분, 남은 시간 약 {el / i * (len(months) - i) / 60:.0f}분")
    exp, natd = pd.concat(got, ignore_index=True), pd.concat(nat, ignore_index=True)

    print("3/4 수집 상태 읽는 중 ...")
    extra = {}
    for name, sql in {
        "quality": "SELECT sido_cd, sgg_cd, hs6, sgg_nm, grade, n_months, zero_share_m, avg_usd_year, last12_usd, first_pos, last_pos "
                   "FROM korea_regional_series_quality",
        "collect_status": "SELECT stage, status, COUNT(*) AS n, MIN(win_start) AS w1, MAX(win_end) AS w2, MAX(updated_at) AS updated "
                          "FROM korea_regional_collect_status GROUP BY stage, status",
    }.items():
        try:
            extra[name] = read(sql)
        except Exception as e:
            fail.append((name, str(getattr(e, "orig", None) or type(e).__name__)[:150]))
    if "quality" in extra:
        q = extra["quality"]
        extra["quality"] = q[q["hs6"].astype(str).isin(want_hs)]

    print("4/4 파일로 묶는 중 ...")
    zp = here / "regional_export_test_data.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for n, df in {"company_region": reg, "driver_ref": ref, "company_hs": chs6, "regional_export": exp, "national_hs6": natd,
                      "fail": pd.DataFrame(fail, columns=["item", "message"]), **extra}.items():
            z.writestr(n + ".csv", df.to_csv(index=False).encode("utf-8-sig"))
    print("\n================ 결과 ================")
    print(f"지역 수출 {len(exp):,}행, 자료가 있는 (지역, 품목) {exp.drop_duplicates(['sd', 'sgg_nm', 'hs_code']).shape[0]:,}개, "
          f"마지막 달 {pd.Timestamp(last):%Y-%m}, 실패 {len(fail)}건")
    print(f"파일 크기 {zp.stat().st_size / 1048576:.1f}MB. 아래 파일 하나를 Claude 대화창에 올려 주세요:\n  {zp}")


if __name__ == "__main__":
    main()
