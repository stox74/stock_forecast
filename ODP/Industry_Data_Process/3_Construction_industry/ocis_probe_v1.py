# -*- coding: utf-8 -*-
"""
ocis_probe_v1.py  -- 해외건설통합정보서비스(OCIS) 수주통계 내부 API 구조 확인용 (DB 쓰기 없음)

1) /stat/overview 페이지를 열어 세션 쿠키(JSESSIONID)를 받고
2) 요약현황 차트 API 4개를 호출해서
3) 응답 원본을 ocis_probe_<이름>.json 으로 저장하고, 구조(키, 행 수, 앞부분)를 출력한다.

실행: python ocis_probe_v1.py
결과: 화면 출력 전체와 ocis_probe_*.json 파일을 Claude 에게 올리면 수집기(ocis_overseas_orders_v1.py)를 만든다.
"""
import json
import time
from pathlib import Path

import requests

BASE = "https://www.ocis.go.kr"
PAGE = BASE + "/stat/overview"
ENDPOINTS = ["n0000", "n1105", "n0002", "n0003"]
OUT = Path(__file__).resolve().parent


def describe(obj, depth=0, max_depth=3):
    pad = "  " * depth
    if isinstance(obj, dict):
        for k, v in list(obj.items())[:30]:
            kind = type(v).__name__
            size = f" ({len(v)})" if isinstance(v, (list, dict)) else ""
            sample = "" if isinstance(v, (list, dict)) else f" = {str(v)[:60]}"
            print(f"{pad}{k}: {kind}{size}{sample}")
            if isinstance(v, (list, dict)) and depth < max_depth:
                describe(v, depth + 1, max_depth)
    elif isinstance(obj, list):
        print(f"{pad}[리스트 {len(obj)}개] 첫 원소:")
        if obj:
            if isinstance(obj[0], (dict, list)):
                describe(obj[0], depth + 1, max_depth)
            else:
                print(f"{pad}  {str(obj[:10])[:200]}")


def main():
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Accept-Language": "ko-KR,ko;q=0.9",
    })
    r = s.get(PAGE, timeout=30)
    print(f"[페이지] {PAGE} -> HTTP {r.status_code}, 쿠키 {list(s.cookies.keys())}")
    s.headers.update({"Accept": "application/json, text/javascript, */*; q=0.01",
                      "X-Requested-With": "XMLHttpRequest", "Referer": PAGE})
    for ep in ENDPOINTS:
        url = f"{BASE}/stat/api/overview/chart/{ep}"
        time.sleep(1.5)
        try:
            r = s.get(url, timeout=30)
        except requests.RequestException as e:
            print(f"\n===== {ep}: 요청 실패 {e}")
            continue
        print(f"\n===== {ep}: HTTP {r.status_code}, {r.headers.get('Content-Type')}, {len(r.content):,} bytes")
        try:
            data = r.json()
        except ValueError:
            print("JSON 아님. 앞부분:", r.text[:300])
            continue
        (OUT / f"ocis_probe_{ep}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        describe(data)
    print(f"\n저장 위치: {OUT}")


if __name__ == "__main__":
    main()
