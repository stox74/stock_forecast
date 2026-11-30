# -*- coding: utf-8 -*-
"""
ocis_probe_v4.py  -- OCIS 기간 지정 차트 API 를 올바른 날짜 형식(YYYY/MM/DD)으로 시험 (DB 쓰기 없음)

v4 변경: DevTools 캡처로 날짜 형식이 '2015/01/01' 임을 확인.
  각 차트 API 를 세 기간으로 불러 합계를 알려진 값과 비교한다.
    2015 연간    -> 요약 API n0000 기준 461 억불
    2025-06 한 달 -> 요약 API n1105 월말누계 차분 기준 194 억불
    2015-01 한 달 -> 한 달 단위로 받아지는지 확인
  합계가 연간/월간 수주액과 맞는 API 가 '금액', 아니면 '건수' 등으로 판단한다.

실행: python ocis_probe_v4.py
결과: 화면 출력 전체와 ocis_probe4_*.json 을 Claude 에게 올린다.
"""
import json
import time
from pathlib import Path

import requests

BASE = "https://www.ocis.go.kr"
OUT = Path(__file__).resolve().parent
DELAY = 1.2
CHARTS = {
    "totalContract": ["n0101_1", "n0101_2", "n0103", "n0104_1", "n0104_2"],
    "previousYear": ["n1101", "n1102", "n1104"],
}
WINDOWS = [("2015y", "2015/01/01", "2015/12/31", "참고: 2015 연간 461억불"),
           ("2025m06", "2025/06/01", "2025/06/30", "참고: 2025-06 약 194억불"),
           ("2015m01", "2015/01/01", "2015/01/31", "한 달 단위 확인")]


def numbers(obj):
    """응답 안의 숫자 리스트/값을 키별로 합산."""
    sums = {}
    if isinstance(obj, list):
        for it in obj:
            if isinstance(it, dict):
                for k, v in it.items():
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        sums[k] = sums.get(k, 0) + v
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v):
                sums[k] = sum(v)
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                sums[k] = v
    return sums


def main():
    for page, ids in CHARTS.items():
        s = requests.Session()
        s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                          "Accept-Language": "ko-KR,ko;q=0.9"})
        s.get(f"{BASE}/stat/{page}", timeout=30)
        s.headers.update({"Accept": "application/json, text/javascript, */*; q=0.01",
                          "X-Requested-With": "XMLHttpRequest", "Referer": f"{BASE}/stat/{page}"})
        print(f"\n######## {page}")
        for cid in ids:
            for tag, f, t, note in WINDOWS:
                time.sleep(DELAY)
                try:
                    r = s.get(f"{BASE}/stat/api/{page}/chart/{cid}", params={"f_date": f, "t_date": t}, timeout=30)
                    data = r.json()
                except Exception as e:
                    print(f"  {cid} {tag}: {type(e).__name__}")
                    continue
                if isinstance(data, dict) and str(data.get("code")) == "500":
                    print(f"  {cid} {tag}: HTTP 500")
                    continue
                (OUT / f"ocis_probe4_{page}_{cid}_{tag}.json").write_text(
                    json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                labels = []
                if isinstance(data, list):
                    labels = [str(it.get("name")) for it in data if isinstance(it, dict)][:8]
                elif isinstance(data, dict):
                    for k in ("pic", "name", "label", "labels"):
                        if isinstance(data.get(k), list):
                            labels = [str(x) for x in data[k]][:8]
                sums = {k: round(v, 1) for k, v in numbers(data).items()}
                print(f"  {cid} {tag}: 합계 {sums}  라벨 {labels}  ({note})")
    print(f"\n저장 위치: {OUT}")


if __name__ == "__main__":
    main()
