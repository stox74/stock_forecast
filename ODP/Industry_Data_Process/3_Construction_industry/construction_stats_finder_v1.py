# -*- coding: utf-8 -*-
"""
construction_stats_finder_v1.py  -- 지표상회 '건설(+건자재·시멘트)' 지표의 KOSIS 통계표 / ECOS 품목코드 찾기 (DB 쓰기 없음)

찾는 것
  A. ECOS (한국은행)
     - 생산자물가지수 품목: 시멘트, 레미콘, 모래, 원목, 중밀도섬유판(MDF), 파티클보드(PB),
       유성도료, 수성도료, 우레탄도료, 에폭시도료, 콘크리트파일(PHC), 인조대리석
     - 주택담보대출(예금취급기관 가계대출), M2(광의통화)
  B. KOSIS (통계청 / 국토교통부)
     - 건설수주액(공종별: 토목), 주택 인허가, 미분양주택, 서비스업생산지수(폐기물), 품목별 생산지수(PHC, 인조대리석)

실행: python construction_stats_finder_v1.py
결과: 화면 출력 전체와 construction_stats_candidates_v1.csv 를 Claude 에게 올린다.
      그 결과로 KOSIS_API 등록표와 BOK 코드표에 넣을 항목을 확정해 수집 코드를 만든다.
키: DATA/KEYS.py 의 KEYS['KOSIS'], KEYS['ECOS_API_KEY'] (없으면 KEYS['BOK'])
"""
import sys
import time
from pathlib import Path

import pandas as pd
import requests

OUT = Path(__file__).resolve().parent
DELAY = 0.4

PPI_ITEMS = {   # 지표상회 이름: ECOS 품목명 검색어 (하나라도 포함되면 후보)
    "시멘트_생산자물가지수": ["시멘트"],
    "레미콘_생산자물가지수": ["레미콘", "레디믹스트"],
    "모래_생산자물가지수": ["모래"],
    "원목_생산자물가지수": ["원목"],
    "MDF(중밀도섬유판)": ["중밀도섬유판", "섬유판"],
    "PB(파티클보드)": ["파티클보드"],
    "유성페인트_생산자물가지수": ["유성도료", "유성페인트"],
    "수성페인트_생산자물가지수": ["수성도료", "수성페인트"],
    "우레탄도료_생산자물가지수": ["우레탄"],
    "에폭시도료_생산자물가지수": ["에폭시"],
    "PHC파일지수(후보)": ["콘크리트파일", "파일"],
    "인조대리석지수(후보)": ["인조대리석", "인조석"],
}
ECOS_TABLE_WORDS = ["생산자물가지수", "가계대출", "주택담보", "M2", "통화 및 유동성"]
KOSIS_SEARCH = {
    "국내_건설수주액 / 토목_수주액": ["건설수주액", "공종별 건설수주"],
    "주택인허가": ["주택건설 인허가", "주택건설실적"],
    "주택미분양": ["미분양주택"],
    "폐기물지수": ["서비스업생산지수 폐기물", "하수 폐기물 처리 생산지수"],
    "PHC파일지수/인조대리석지수(광공업 품목)": ["품목별 생산지수", "광업제조업동향 품목"],
}


def setup_paths():
    for start in (Path.cwd(), Path(__file__).resolve().parent):
        for parent in [start, *start.parents]:
            if (parent / "DATA").exists():
                for p in (str(parent), str(parent / "DATA")):
                    if p not in sys.path:
                        sys.path.insert(0, p)
                return
    raise FileNotFoundError("DATA 폴더를 찾지 못했습니다.")


def keys():
    setup_paths()
    from DATA.KEYS import KEYS  # type: ignore
    ecos = KEYS.get("ECOS_API_KEY") or KEYS.get("BOK")
    kosis = KEYS.get("KOSIS")
    if not ecos or not kosis:
        raise SystemExit(f"KEYS 에 ECOS_API_KEY/BOK 또는 KOSIS 가 없습니다. 현재 키: {sorted(KEYS)}")
    return ecos, kosis


# ---------------------------------------------------------------- ECOS
def ecos_get(key, service, *path):
    url = f"https://ecos.bok.or.kr/api/{service}/{key}/json/kr/" + "/".join(str(p) for p in path)
    time.sleep(DELAY)
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    j = r.json()
    if service not in j:
        return []
    return j[service].get("row", [])


def find_ecos(key):
    rows = []
    tables = pd.DataFrame(ecos_get(key, "StatisticTableList", 1, 10000))
    print(f"[ECOS] 통계표 {len(tables)}개")
    hit = tables[tables["STAT_NAME"].astype(str).str.contains("|".join(ECOS_TABLE_WORDS), regex=True)]
    hit = hit[hit.get("SRCH_YN", "Y").astype(str).eq("Y")] if "SRCH_YN" in hit else hit
    print(hit[["STAT_CODE", "STAT_NAME", "CYCLE"]].to_string(index=False))

    ppi = hit[hit["STAT_NAME"].str.contains("생산자물가지수") & hit["STAT_NAME"].str.contains("기본분류|품목")]
    for code, name in zip(ppi["STAT_CODE"], ppi["STAT_NAME"]):
        items = pd.DataFrame(ecos_get(key, "StatisticItemList", 1, 10000, code))
        if items.empty:
            continue
        print(f"\n[ECOS] {code} {name}: 항목 {len(items)}개")
        for jname, words in PPI_ITEMS.items():
            m = items[items["ITEM_NAME"].astype(str).str.contains("|".join(words), regex=True)]
            for r in m.itertuples():
                rows.append({"src": "ECOS", "jipyo": jname, "code": code, "table": name,
                             "item_code": r.ITEM_CODE, "item_name": r.ITEM_NAME,
                             "group": getattr(r, "GRP_NAME", ""), "cycle": r.CYCLE,
                             "start": r.START_TIME, "end": r.END_TIME, "unit": getattr(r, "UNIT_NAME", "")})
            mark = "없음" if m.empty else ", ".join(f"{a}({b},{c})" for a, b, c in zip(m.ITEM_NAME, m.ITEM_CODE, m.CYCLE))
            print(f"  {jname:<24} {mark[:150]}")

    for code, name in zip(hit["STAT_CODE"], hit["STAT_NAME"]):
        if any(w in name for w in ("가계대출", "주택담보", "M2", "통화 및 유동성")):
            items = pd.DataFrame(ecos_get(key, "StatisticItemList", 1, 2000, code))
            if items.empty:
                continue
            m = items[items["ITEM_NAME"].astype(str).str.contains("주택담보|M2|광의통화", regex=True)]
            for r in m.head(10).itertuples():
                rows.append({"src": "ECOS", "jipyo": "주택담보대출/M2", "code": code, "table": name,
                             "item_code": r.ITEM_CODE, "item_name": r.ITEM_NAME,
                             "group": getattr(r, "GRP_NAME", ""), "cycle": r.CYCLE,
                             "start": r.START_TIME, "end": r.END_TIME, "unit": getattr(r, "UNIT_NAME", "")})
                print(f"  [{code} {name}] {r.ITEM_NAME} ({r.ITEM_CODE}, {r.CYCLE}, {r.START_TIME}~{r.END_TIME})")
    return rows


# ---------------------------------------------------------------- KOSIS
def find_kosis(key):
    rows = []
    url = "https://kosis.kr/openapi/statisticsSearch.do"
    for jname, words in KOSIS_SEARCH.items():
        print(f"\n[KOSIS] {jname}")
        for w in words:
            time.sleep(DELAY)
            r = requests.get(url, params={"method": "getList", "apiKey": key, "searchNm": w,
                                          "sort": "RANK", "startCount": 1, "resultCount": 15,
                                          "format": "json", "jsonVD": "Y"}, timeout=60)
            try:
                data = r.json()
            except ValueError:
                print(f"  '{w}': JSON 아님 {r.text[:150]}")
                continue
            if isinstance(data, dict):
                print(f"  '{w}': {str(data)[:150]}")
                continue
            for d in data:
                rows.append({"src": "KOSIS", "jipyo": jname, "code": d.get("ORG_ID"), "table": d.get("TBL_NM"),
                             "item_code": d.get("TBL_ID"), "item_name": d.get("STAT_NM"), "group": d.get("ORG_NM"),
                             "cycle": "", "start": d.get("STRT_PRD_DE"), "end": d.get("END_PRD_DE"),
                             "unit": d.get("TBL_VIEW_URL")})
                print(f"  '{w}' {d.get('ORG_NM','')[:8]:<8} {d.get('ORG_ID')} {d.get('TBL_ID'):<22} "
                      f"{str(d.get('TBL_NM'))[:40]:<40} {d.get('STRT_PRD_DE')}~{d.get('END_PRD_DE')}")
    return rows


def main():
    ecos_key, kosis_key = keys()
    rows = []
    try:
        rows += find_ecos(ecos_key)
    except Exception as e:
        print(f"[ECOS] 실패 {type(e).__name__}: {e}")
    try:
        rows += find_kosis(kosis_key)
    except Exception as e:
        print(f"[KOSIS] 실패 {type(e).__name__}: {str(e).replace(kosis_key, '***')}")
    out = OUT / "construction_stats_candidates_v1.csv"
    pd.DataFrame(rows).to_csv(out, index=False, encoding="utf-8-sig")
    print(f"\n후보 {len(rows)}건 저장: {out}")


if __name__ == "__main__":
    main()
