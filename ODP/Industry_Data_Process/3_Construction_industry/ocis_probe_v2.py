# -*- coding: utf-8 -*-
"""
ocis_probe_v2.py  -- OCIS 수주통계 화면들이 쓰는 내부 API 주소를 자동으로 찾는다 (DB 쓰기 없음)

v2 변경: v1 은 요약현황 API 4개만 호출했다. v2 는
  1) 수주통계 페이지(/stat/overview)에서 수주통계 메뉴 링크(/stat/...)를 모으고
  2) 각 페이지와 그 페이지가 불러오는 자바스크립트 파일에서 '/stat/api/...' 주소를 정규식으로 뽑아
  3) 파라미터 없는 GET 으로 열리는 주소는 응답 구조까지 출력하고 ocis_probe2_*.json 으로 저장한다.
     (파라미터가 필요한 주소는 목록만 출력. 그 주소의 파라미터는 DevTools 로 확인)

실행: python ocis_probe_v2.py
결과: 화면 출력 전체(특히 [API 목록] 부분)를 Claude 에게 올리면 과거 월별 수집기를 만든다.
"""
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin

import requests

BASE = "https://www.ocis.go.kr"
START = BASE + "/stat/overview"
OUT = Path(__file__).resolve().parent
DELAY = 1.0
API_RE = re.compile(r"""["'`](/?stat/api/[A-Za-z0-9_\-/{}$.]+)["'`]""")
PAGE_RE = re.compile(r"""href=["'](/stat/[A-Za-z0-9_\-/]+)["']""")
SCRIPT_RE = re.compile(r"""<script[^>]+src=["']([^"']+\.js[^"']*)["']""", re.I)
PARAM_RE = re.compile(r"""(params|data)\s*:\s*\{([^}]{0,300})\}""")


def short(obj, n=200):
    s = json.dumps(obj, ensure_ascii=False)
    return s[:n] + ("..." if len(s) > n else "")


def main():
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                      "Accept-Language": "ko-KR,ko;q=0.9"})
    html = s.get(START, timeout=30).text
    pages = sorted(set(PAGE_RE.findall(html)) | {"/stat/overview"})
    print(f"[메뉴] 수주통계 페이지 {len(pages)}개")
    for p in pages:
        print("   ", p)

    apis, seen_js, hints = {}, set(), {}
    for p in pages:
        time.sleep(DELAY)
        try:
            h = s.get(BASE + p, timeout=30).text
        except requests.RequestException as e:
            print(f"  {p}: 실패 {e}")
            continue
        for a in API_RE.findall(h):
            apis.setdefault("/" + a.lstrip("/"), set()).add(p)
        for src in SCRIPT_RE.findall(h):
            js_url = urljoin(BASE + p, src)
            if js_url in seen_js or "jquery" in js_url.lower():
                continue
            seen_js.add(js_url)
            time.sleep(DELAY)
            try:
                js = s.get(js_url, timeout=30).text
            except requests.RequestException:
                continue
            for a in API_RE.findall(js):
                apis.setdefault("/" + a.lstrip("/"), set()).add(p)
            for m in PARAM_RE.finditer(js):
                hints.setdefault(js_url.rsplit("/", 1)[-1], set()).add(m.group(2).strip()[:150])

    print(f"\n[API 목록] {len(apis)}개 (자바스크립트 {len(seen_js)}개 확인)")
    for a, ps in sorted(apis.items()):
        print(f"  {a}    <- {', '.join(sorted(ps))[:120]}")

    if hints:
        print("\n[요청 파라미터 후보] (자바스크립트 안의 params/data 블록)")
        for f, hs in hints.items():
            for h in sorted(hs)[:15]:
                print(f"  {f}: {{{h}}}")

    print("\n[파라미터 없이 GET 시험]")
    s.headers.update({"Accept": "application/json, text/javascript, */*; q=0.01",
                      "X-Requested-With": "XMLHttpRequest", "Referer": START})
    for a in sorted(apis):
        if "{" in a or "$" in a or a.endswith("/"):
            print(f"  {a}: 경로 변수 있음 -> 건너뜀")
            continue
        time.sleep(DELAY)
        try:
            r = s.get(BASE + a, timeout=30)
            data = r.json()
        except Exception as e:
            print(f"  {a}: {type(e).__name__}")
            continue
        keys = list(data.keys())[:8] if isinstance(data, dict) else f"list {len(data)}"
        print(f"  {a}: HTTP {r.status_code} keys={keys} {short(data, 160)}")
        name = a.strip("/").replace("/", "_")
        (OUT / f"ocis_probe2_{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n저장 위치: {OUT}")


if __name__ == "__main__":
    main()
