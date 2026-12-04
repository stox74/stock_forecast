"""
buffett_screen_roic_fwd10y_v6.py

v5(최근 5년 내내 Forward PBR 보유)를 넓힌 버전.
  - 대상: 최근 10년 중 Forward PBR 이 60개월(5년) 이상 있고 최신값이 있는 종목
  - Forward PBR 분위: 최근 10년 중 있는 기간 전체의 월간 분포에서 현재 위치 (종목별 비교 개월 수는 'FwdPBR비교개월')
  - 나머지(ROIC 상위 20%, 매출 5년 성장 > 0, 시총 1조) 는 v5 와 같다.
실행: python buffett_screen_roic_fwd10y_v6.py
"""
import pandas as pd

import buffett_screen_roic_fwd5y_v5 as v5

P = dict(v5.P, fw_years=10, min_fw_months=60)
OUT = v5.DIR / f"buffett_screen_roic_fwd10y_v6_{pd.Timestamp.today():%Y%m%d}.xlsx"

if __name__ == "__main__":
    v5.main(P, OUT)
