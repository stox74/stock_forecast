# -*- coding: utf-8 -*-
"""
ocis_probe_v3.py  -- OCIS 기간 지정 API 시험 (DB 쓰기 없음)

v3 변경: v2 에서 HTTP 500 이던 차트 API(총괄계약현황 n01xx, 전년대비현황 n11xx)는
  자바스크립트상 f_date / t_date (시작일/종료일) 파라미터가 필요하다.
  날짜 형식을 몰라서 여러 형식으로 시험하고, 처음 성공한 형식으로
  (1) 2015년 1월 한 달, (2) 2015년 1~12월 을 불러 월별 과거 수집이 되는지 확인한다.
  selectTab (HTML 표를 주는 주소) 도 GET/POST 로 시험해 표를 읽어 본다.

실행: python ocis_probe_v3.py
결과: 화면 출력 전체와 ocis_probe3_*.json / *.html 을 Claude 에게 올린다.
"""
import io
import json
import time
from pathlib import Path

import pandas as pd
import requests

BASE = "https://www.ocis.go.kr"
OUT = Path(__file__).resolve().parent
DELAY = 1.2
CHARTS = {
    "totalContract": ["n0101_1", "n0101_2", "n0103", "n0104_1", "n0104_2"],
    "previousYear": ["n1101", "n1102", "n1104"],
}
TABS = ["totalContract", "year", "previousYear", "takeOrder", "order", "industry", "detailedProcess", "rank"]
FORMATS = {
    "YYYY-MM-DD": lambda y, m, d: f"{y:04d}-{m:02d}-{d:02d}",
    "YYYYMMDD":   lambda y, m, d: f"{y:04d}{m:02d}{d:02d}",
    "YYYY.MM.DD": lambda y, m, d: f"{y:04d}.{m:02d}.{d:02d}",
    "YYYY-MM":    lambda y, m, d: f"{y:04d}-{m:02d}",
    "YYYYMM":     lambda y, m, d: f"{y:04d}{m:02d}",
}


def short(obj, n=300):
    s = json.dumps(obj, ensure_ascii=False)
    return s[:n] + ("..." if len(s) > n else "")


def session(page):
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                      "Accept-Language": "ko-KR,ko;q=0.9"})
    s.get(BASE + page, timeout=30)
    s.headers.update({"Accept": "application/json, text/javascript, */*; q=0.01",
                      "X-Requested-With": "XMLHttpRequest", "Referer": BASE + page})
    return s


def try_chart(s, url, f, t):
    time.sleep(DELAY)
    try:
        r = s.get(url, params={"f_date": f, "t_date": t}, timeout=30)
        data = r.json()
    except Exception as e:
        return None, f"{type(e).__name__}"
    if r.status_code == 200 and not (isinstance(data, dict) and str(data.get("code")) == "500"):
        return data, f"HTTP {r.status_code}"
    return None, f"HTTP {r.status_code} {short(data, 80)}"


def main():
    found_fmt = None
    for page, ids in CHARTS.items():
        s = session(f"/stat/{page}")
        print(f"\n######## {page}")
        for cid in ids:
            url = f"{BASE}/stat/api/{page}/chart/{cid}"
            fmts = [found_fmt] if found_fmt else list(FORMATS)
            ok = None
            for fn in fmts:
                fx = FORMATS[fn]
                data, msg = try_chart(s, url, fx(2015, 1, 1), fx(2015, 12, 31))
                print(f"  {cid} [{fn}] 2015-01~2015-12 -> {msg}")
                if data is not None:
                    ok, found_fmt = data, fn
                    break
            if ok is None:
                continue
            print(f"     구조: {short(ok)}")
            (OUT / f"ocis_probe3_{page}_{cid}_2015y.json").write_text(json.dumps(ok, ensure_ascii=False, indent=1), encoding="utf-8")
            fx = FORMATS[found_fmt]
            data, msg = try_chart(s, url, fx(2015, 1, 1), fx(2015, 1, 31))
            print(f"  {cid} [{found_fmt}] 2015-01 한 달 -> {msg}")
            if data is not None:
                print(f"     구조: {short(data)}")
                (OUT / f"ocis_probe3_{page}_{cid}_2015m01.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    print("\n######## selectTab (HTML 표)")
    fx = FORMATS[found_fmt or "YYYY-MM-DD"]
    for page in TABS:
        s = session(f"/stat/{page}")
        url = f"{BASE}/stat/api/{page}/selectTab"
        s.headers["Accept"] = "text/html, */*; q=0.01"
        for method in ("GET", "POST"):
            time.sleep(DELAY)
            params = {"f_date": fx(2015, 1, 1), "t_date": fx(2015, 12, 31)}
            try:
                r = s.get(url, params=params, timeout=30) if method == "GET" else s.post(url, data=params, timeout=30)
            except requests.RequestException as e:
                print(f"  {page} {method}: 실패 {e}")
                continue
            txt = r.text
            try:
                tables = pd.read_html(io.StringIO(txt))
            except ValueError:
                tables = []
            print(f"  {page} {method}: HTTP {r.status_code}, {len(txt):,}자, 표 {len(tables)}개")
            if tables:
                (OUT / f"ocis_probe3_tab_{page}_{method}.html").write_text(txt, encoding="utf-8")
                t0 = tables[0]
                print("     첫 표 열:", [str(c)[:20] for c in list(t0.columns)[:10]])
                print("     첫 표 앞 3행:", t0.head(3).astype(str).values.tolist())
                break
            elif r.status_code == 200 and len(txt) < 400:
                print("     응답:", txt[:200].replace("\n", " "))
    print(f"\n날짜 형식: {found_fmt or '찾지 못함'}")
    print(f"저장 위치: {OUT}")


if __name__ == "__main__":
    main()
