# -*- coding: utf-8 -*-
"""
auto_indicator_builder_v4.py -- 자동차·전기차 업종 지표 생성기 (v4, 2026-12-25)

v4 변경
  - 중국 자동차 지표 전부 뺌 (승련회·동방재부 판매·생산·수출·신에너지차·점유율). 한국 업체의 중국 판매 비중이 작아서
  - 현대차 해외 공장별(미국·중국·인도·체코 등) 지표 뺌. 해외공장 합계와 국내공장 출하·내수·수출은 남김
  - 국내 자동차 생산·출하·재고 지수: 자동 탐색이 엉뚱한 표(전산업생산지수 901Y033)를 고르거나 못 찾던 문제를 고침.
    ECOS 901Y032 '산업별 생산/출하/재고 지수' 자동차 및 트레일러(I11ACU)를 코드로 바로 읽음
    (2번 항목 1 생산 원지수, 3 출하 원지수, 5 재고 원지수). 제조업 생산능력 및 가동률 지수(901Y035) 자동차 가동률도 추가
  - 자동 탐색이 실패했던 결과(_cache/ecos_auto_codes.json 의 null)를 다시 쓰지 않고 매번 다시 찾음
  - 수집기 기본 수집원에서 cpca(승련회) 뺌. 수동 입력 양식 auto_manual_input_v2.csv (중국·공장별 줄 삭제)

v3 변경: 중국 지표를 승련회(CPCA)로 (auto_sales_collector_v3 필요). 중국 승용차 소매·도매·생산·수출, SUV 소매·비중,
         한국계·자주 브랜드 점유율, 신에너지차 소매·수출, BEV 비중. 동방재부는 승련회가 없을 때만

v2 변경 (현대차 IR Sales Data 엑셀 5종 반영, auto_sales_collector_v3 필요)
  - 국내공장 출하·내수·수출, 해외 공장별(미국 HMMA+HMGMA, 중국 BHMC, 인도 HMI 등), 해외공장 합계
  - SUV 내수·비중은 IR 엑셀 국내 RV 소계가 먼저 (뉴스룸은 빈 달 보충), 수출 SUV 비중
  - 전기차·하이브리드 대수 (국내공장 내수·수출, 전 세계), 미국 소매·점유율·SUV 비중, 유럽 소매·EV 비중, 지역별 수출

기준: 지표상회 업종지표 7.자동차_전기차
  1 출하   : 현대차 국내/해외 공장 출하 (공장별은 v4 에서 뺌), 국내 자동차 생산·출하·재고·가동률 지수
  2 판매   : 미국 중고차 지수, 국내 자동차/부품 수출금액, 미국 시장 자동차 판매 (중국은 v4 에서 뺌)
  3 타이어 : 타이어 수출금액, 타이어코드(PET·스틸) 단가, 수출금액
  4 전기차 : 글로벌·유럽 판매, 리튬이온 수출금액, NCM 양극재·동박·전해질(LiPF6) 수출금액
  5 차종   : 현대차 SUV 판매비중, SUV 내수판매, 전기차 수출
형식: 운송·유통 엔진과 같은 long format (name, period_end, value) + meta, 반환 dict long/meta/log/log_detail/raw/manual

원칙: 'DB 먼저, 없을 때만 API·크롤링', 계산 결과는 공용 저장소(kr_industry_indicator_*)에 레시피 키로 한 벌만
  관세청      korea_monthly_trade_data (수출입 V7: date, root_hs_code, indicator=expDlr/expWgt, value) 먼저.
                없거나 2개월 넘게 뒤처진 HS 만 data.go.kr 품목별 수출입(Itemtrade) API 로 보충 (_cache/trade_*.csv, 원자료 표에는 안 씀)
                HS: 승용차 8703, 부품 8708, 전기차 870380, 하이브리드 870340, PHEV 870360, 타이어 4011, 승용 타이어 401110,
                    타이어코드 PET 590220·나일론 590210, 스틸코드 731210, 리튬이온 850760, 양극재 284190, 동박 741011,
                    LiPF6(그 밖의 불소착염) 282690
  FRED        us_fred_data (FRED v3) 먼저, 없으면 FRED API (키 FRED) 또는 fredgraph.csv (키 없이)
                TOTALSA·LTOTALNSA·LAUTOSA·LTRUCKSA (미국 판매), CUSR0000SETA02 (중고차 CPI), CUSR0000SETA01 (신차 CPI),
                MVAAUTLTTS (미국 조립), AISRSA (재고/판매)
  ECOS        코드 고정: 901Y032 자동차 및 트레일러 생산·출하·재고 지수, 901Y035 자동차 가동률 (ECOS_FIXED)
              이름으로 자동 탐색 (_cache/ecos_auto_codes.json): 승용차 수출물가
  자동차 원자료  kr_auto_industry (auto_sales_collector_v3): 현대차 IR 월 판매, 뉴스룸 차급·차종, IR 엑셀
              DB 가 AUTO_STALE_DAYS 넘게 오래되면 엔진이 수집기를 불러 최근분을 받는다
  수동 입력   auto_manual_input_v2.csv (증권사 리포트·협회 보도자료): 현대차 국내공장 출하·수출(IR 엑셀 보충), Manheim 지수,
              유럽·글로벌 EV 판매, 타이어코드 가격, 국내 전기차 내수·수출 대수
  주가        FinanceDataReader 월말 종가 (완성차·부품, 타이어, 타이어코드, 배터리 셀·소재)

★ = 지표상회 7.자동차_전기차 표 1~5 행에 직접 이름이 나온 지표

Python 3.9. 코드에 이모지 없음. API 키는 DATA/KEYS.py 의 KEYS (ECOS_API_KEY/BOK, CUSTOMS/ODPD, FRED).
"""
from __future__ import annotations

import datetime as _dt
import importlib
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
INDUSTRY = "자동차"
FILE_PREFIX = "auto"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "series_key", "category", "unit", "source", "freq", "description", "star", "grp",
             "jipyo_name", "sort_order"]
MANUAL_CSV = "auto_manual_input_v2.csv"
AUTO_SOURCES = ["hmc_ir", "news", "irxls"]   # 수집기 기본 수집원 (v4: cpca 중국 뺌)
T_TRADE = "korea_monthly_trade_data"
T_FRED = "us_fred_data"
T_AUTO = "kr_auto_industry"
ECOS_BASE = "https://ecos.bok.or.kr/api"
CUSTOMS_URL = "http://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"
AUTO_STALE_DAYS = 35          # 현대차 IR 월 판매가 이보다 오래되면 수집기 실행 (매월 1일 발표)
TRADE_STALE_MONTHS = 2        # DB 관세청 값이 지난달보다 이만큼 넘게 뒤처지면 API 보충

# =============================================================================
# 0. 지표 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
CATS = ["출하·생산", "판매·수출", "타이어", "전기차·배터리", "차종"]
# 관세청: name, HS 목록(합), 단가 계산, derive, star, 범주, 설명
TRADE_SPECS = [
    ("승용차수출", ["8703"], False, ["yoy", "3m_yoy"], 1, "판매·수출", "관세청 HS 8703 승용자동차 수출액"),
    ("자동차부품수출", ["8708"], False, ["yoy", "3m_yoy"], 1, "판매·수출", "관세청 HS 8708 자동차 부품 수출액"),
    ("전기차수출", ["870380"], False, ["yoy", "3m_yoy"], 1, "차종", "HS 8703.80 순수 전기차 (HS 2022 개정으로 2022-01 부터)"),
    ("하이브리드차수출", ["870340"], False, ["yoy"], 0, "차종", "HS 8703.40 휘발유 하이브리드 (2017 개정 이후)"),
    ("PHEV수출", ["870360"], False, ["yoy"], 0, "차종", "HS 8703.60 휘발유 플러그인 하이브리드"),
    ("타이어수출", ["4011"], False, ["yoy", "3m_yoy"], 1, "타이어", "HS 4011 고무 공기타이어(신품) 수출액"),
    ("승용차타이어수출", ["401110"], True, ["yoy"], 0, "타이어", "HS 4011.10 승용차용 타이어 (단가 = 수출액/중량)"),
    ("PET타이어코드", ["590220"], True, ["yoy"], 1, "타이어", "HS 5902.20 폴리에스테르 타이어코드직물 (효성첨단소재 등)"),
    ("나일론타이어코드", ["590210"], True, ["yoy"], 0, "타이어", "HS 5902.10 나일론 타이어코드직물"),
    ("스틸코드", ["731210"], True, ["yoy"], 1, "타이어", "HS 7312.10 강철 연선 (스틸 타이어코드 대용, 고려제강·효성 등)"),
    ("리튬이온전지수출", ["850760"], True, ["yoy", "3m_yoy"], 1, "전기차·배터리", "HS 8507.60 리튬이온 축전지 수출액"),
    ("양극재수출", ["284190"], True, ["yoy", "3m_yoy"], 1, "전기차·배터리",
     "HS 2841.90 산화금속산염 (NCM 양극재는 HSK 2841.90-9000, LCO 등 포함). 10자리가 되면 TRADE_HS_OVERRIDE"),
    ("동박수출", ["741011"], True, ["yoy", "3m_yoy"], 1, "전기차·배터리", "HS 7410.11 정제구리 박 (전지용 동박)"),
    ("LiPF6수출", ["282690"], True, ["yoy"], 1, "전기차·배터리", "HS 2826.90 그 밖의 불소착염 (LiPF6 전해질 대용)"),
]
# FRED: name, series_id, 단위, derive, star, 범주, 설명
FRED_SPECS = [
    ("미국_자동차판매", "TOTALSA", "백만대(연율)", ["yoy"], 1, "판매·수출", "미국 자동차 판매 (계절조정 연율, BEA)"),
    ("미국_경량차판매_원계열", "LTOTALNSA", "천대", ["yoy", "3m_yoy"], 0, "판매·수출", "미국 경량차 판매 (원계열)"),
    ("미국_승용차판매", "LAUTOSA", "백만대(연율)", ["yoy"], 0, "판매·수출", "미국 승용차(세단) 판매, 연율"),
    ("미국_경트럭판매", "LTRUCKSA", "백만대(연율)", ["yoy"], 0, "판매·수출", "미국 경트럭(SUV·픽업) 판매, 연율"),
    ("미국_중고차CPI", "CUSR0000SETA02", "1982-84=100", ["yoy"], 1, "판매·수출", "미국 CPI 중고차·트럭 (Manheim 대용, 계절조정)"),
    ("미국_신차CPI", "CUSR0000SETA01", "1982-84=100", ["yoy"], 0, "판매·수출", "미국 CPI 신차 (계절조정)"),
    ("미국_자동차조립", "MVAAUTLTTS", "백만대(연율)", ["yoy"], 0, "출하·생산", "미국 자동차 조립 대수 (연준 G.17)"),
    ("미국_자동차재고판매비율", "AISRSA", "개월", [], 0, "판매·수출", "미국 국산 자동차 재고/판매 비율"),
]
# ECOS 자동 탐색: name, 통계표 이름 말, 항목 이름 말, 2차 항목 말, 단위, derive, star, 범주, 설명
ECOS_FIND_SPECS = [
    ("자동차_생산지수", ["생산", "출하", "재고"], ["자동차및트레일러", "자동차"], "생산지수(원지수)", "2020=100", ["yoy", "3m_yoy"], 1,
     "출하·생산", "광공업 생산지수 자동차 및 트레일러 (국내 공장 생산, 원지수)"),
    ("자동차_출하지수", ["생산", "출하", "재고"], ["자동차및트레일러", "자동차"], "출하지수(원지수)", "2020=100", ["yoy", "3m_yoy"], 1,
     "출하·생산", "생산자제품 출하지수 자동차 및 트레일러 (국내 공장 출하, 원지수)"),
    ("자동차_재고지수", ["생산", "출하", "재고"], ["자동차및트레일러", "자동차"], "재고지수(원지수)", "2020=100", ["yoy"], 1,
     "출하·생산", "생산자제품 재고지수 자동차 및 트레일러 (원지수, 월말)"),
    ("자동차_가동률지수", ["가동률"], ["자동차및트레일러", "자동차"], "가동률지수(원지수)", "2020=100", ["yoy", "diff12"], 0,
     "출하·생산", "제조업 가동률지수 자동차 및 트레일러 (원지수)"),
    ("자동차부품_가동률지수", ["가동률"], ["자동차부품"], "가동률지수(원지수)", "2020=100", ["yoy"], 0,
     "출하·생산", "제조업 가동률지수 자동차 부품 제조업 (원지수)"),
    ("승용차_수출물가", ["수출물가지수"], ["승용차", "자동차"], "원화", "2020=100", ["yoy"], 0, "판매·수출",
     "수출물가지수 승용차 (원화 기준)"),
]
# ECOS 코드 고정 (ecos_catalog_v3 항목목록에서 확인, 2026-12-25): name -> (통계표, 1번 항목, 2번 항목)
#   901Y032 산업별 생산/출하/재고 지수: 1번 = 산업(I11ACU 자동차 및 트레일러), 2번 = 1 생산(원) 2 생산(계절) 3 출하(원) 4 출하(계절) 5 재고(원) 6 재고(계절)
#   901Y035 제조업 생산능력 및 가동률 지수: 1번 = 산업(I32AS 자동차 및 트레일러, I32AS3 자동차 부품), 2번 = I11A 생산능력, I11B 가동률(원), I11C 가동률(계절)
ECOS_FIXED = {
    "자동차_생산지수": ("901Y032", "I11ACU", "1"),
    "자동차_출하지수": ("901Y032", "I11ACU", "3"),
    "자동차_재고지수": ("901Y032", "I11ACU", "5"),
    "자동차_가동률지수": ("901Y035", "I32AS", "I11B"),
    "자동차부품_가동률지수": ("901Y035", "I32AS3", "I11B"),
}
# 자동차 원자료 (kr_auto_industry): name, series_id, 단위, derive, star, 범주, 설명, 수동 보충 series
AUTO_SPECS = [
    ("현대차_총판매", "hmc_ir|TOTAL", "대", ["yoy", "3m_yoy"], 1, "출하·생산", "현대차 월 판매 합계 (IR 공시, 도매, CKD 포함)", None),
    ("현대차_국내판매", "hmc_ir|DOMESTIC", "대", ["yoy", "3m_yoy"], 1, "출하·생산", "현대차 국내 판매 (IR 공시)", None),
    ("현대차_해외판매", "hmc_ir|OVERSEAS", "대", ["yoy", "3m_yoy"], 1, "출하·생산",
     "현대차 해외 판매 = 국내공장 수출 + 해외공장 판매 (IR 공시)", None),
    ("기아_국내판매", "news|kia|DOMESTIC", "대", ["yoy"], 0, "출하·생산", "기아 국내 판매 (뉴스룸)", None),
    ("기아_해외판매", "news|kia|OVERSEAS", "대", ["yoy"], 0, "출하·생산", "기아 해외 판매 (뉴스룸)", None),
    ("현대차_세단내수", "news|hmc|SEDAN", "대", ["yoy"], 0, "차종", "현대차 국내 세단 합계 (뉴스룸)", None),
    ("현대차_RV내수", "news|hmc|RV", "대", ["yoy"], 0, "차종", "현대차 국내 RV(SUV·MPV) 합계 (뉴스룸)", None),
    ("제네시스_내수", "news|hmc|GENESIS", "대", ["yoy"], 0, "차종", "제네시스 국내 합계 (뉴스룸)", None),
    ("기아_RV내수", "news|kia|RV", "대", ["yoy"], 0, "차종", "기아 국내 RV 합계 (뉴스룸)", None),
    ("기아_승용내수", "news|kia|PASSENGER", "대", ["yoy"], 0, "차종", "기아 국내 승용 합계 (뉴스룸)", None),
]
# 공장별 (IR 엑셀 -> 수동 순서): name, 코드, star, 수동 series
# 현대차 IR Sales Data 엑셀 (kr_auto_industry 의 irxls|...): name, series_id 목록(합), star, 범주, 설명, 수동 보충 series
IR_SPECS = [
    ("현대차_국내공장출하", ["irxls|kr|GRAND"], 1, "출하·생산", "국내공장 출하 = 내수 + 수출 (IR Unit Sales by Model)", "HMC_국내공장출하"),
    ("현대차_국내공장내수", ["irxls|kr|D|TOTAL"], 1, "출하·생산", "국내공장 내수 판매", None),
    ("현대차_국내공장수출", ["irxls|kr|E|TOTAL"], 1, "출하·생산", "국내공장 수출 (선적)", "HMC_국내공장수출"),
    ("현대차_해외공장합계", ["irxls|plant|GRAND"], 1, "출하·생산", "해외 공장 판매 합계 (Global Plant Sales)", None),
    ("현대차_미국소매", ["irxls|us|TOTAL"], 1, "판매·수출", "현대차 미국 소매 판매 (IR US Retail)", None),
    ("현대차_유럽소매", ["irxls|eu|TOTAL"], 1, "판매·수출", "현대차 유럽 법인 소매 판매 (IR Europe Retail)", None),
    ("국내공장수출_북미", ["irxls|expreg|NORTHAMERICA|SUB"], 0, "판매·수출", "국내공장 수출 북미 (미국·캐나다·멕시코)", None),
    ("국내공장수출_미국", ["irxls|expreg|NORTHAMERICA|U.S.A."], 1, "판매·수출", "국내공장 대미 수출", None),
    ("국내공장수출_유럽", ["irxls|expreg|EUROPE|SUB"], 0, "판매·수출", "국내공장 수출 유럽", None),
    ("국내공장수출_기타", ["irxls|expreg|OTHERS|SUB"], 0, "판매·수출", "국내공장 수출 중남미·러시아·중동·아태", None),
]
EV_RE = r"(?<![A-Za-z])EV\b|ioniq ?\d|GV60"      # 순수 전기차 (HEV·PHEV·수소차 제외)
HEV_RE = r"(?<![A-Za-z])HEV\b"
PHEV_RE = r"PHEV\b"
MANUAL_SPECS = [  # series, 등록 이름, 단위, 월 변환, derive, star, 범주, 설명
    ("Manheim", "Manheim_중고차지수", "1997=100", "last", ["yoy"], 1, "판매·수출", "Manheim Used Vehicle Value Index (월초 발표)"),
    ("EU_BEV등록", "유럽_BEV판매", "대", "last", ["yoy"], 1, "전기차·배터리", "ACEA EU+EFTA+UK BEV 신규 등록 (월)"),
    ("EU_EV비중", "유럽_BEV비중", "%", "last", [], 0, "전기차·배터리", "ACEA BEV 등록 비중"),
    ("GLOBAL_EV판매", "글로벌_EV판매", "만대", "last", ["yoy"], 1, "전기차·배터리", "Rho Motion 등 글로벌 EV(BEV+PHEV) 월 판매"),
    ("US_EV판매", "미국_EV판매", "만대", "last", ["yoy"], 0, "전기차·배터리", "미국 EV 판매 (Cox·Motor Intelligence)"),
    ("KR_전기차내수", "국내_전기차내수", "대", "last", ["yoy"], 0, "전기차·배터리", "산업부 자동차산업 동향 전기차 내수"),
    ("KR_전기차수출대수", "국내_전기차수출대수", "대", "last", ["yoy"], 0, "차종", "산업부 자동차산업 동향 전기차 수출 대수"),
    ("PET타이어코드_가격", "PET타이어코드_가격", "USD/kg", "last", ["yoy"], 0, "타이어", "리포트 타이어코드 판가"),
]
PRICE_SPECS = [  # 등록 이름, 종목코드, 묶음
    ("현대차_주가", "005380", "완성차"), ("기아_주가", "000270", "완성차"), ("현대모비스_주가", "012330", "부품"),
    ("현대위아_주가", "011210", "부품"), ("HL만도_주가", "204320", "부품"),
    ("한국타이어_주가", "161390", "타이어"), ("금호타이어_주가", "073240", "타이어"), ("넥센타이어_주가", "002350", "타이어"),
    ("효성첨단소재_주가", "298050", "타이어코드"), ("고려제강_주가", "002240", "타이어코드"),
    ("LG에너지솔루션_주가", "373220", "셀"), ("삼성SDI_주가", "006400", "셀"),
    ("에코프로비엠_주가", "247540", "소재"), ("포스코퓨처엠_주가", "003670", "소재"), ("엘앤에프_주가", "066970", "소재"),
    ("SKC_주가", "011790", "소재"), ("롯데에너지머티리얼즈_주가", "020150", "소재"), ("천보_주가", "278280", "소재"),
    ("엔켐_주가", "348370", "소재"),
]


# =============================================================================
# 1. 공통 유틸 (운송·유통 엔진과 같은 규칙)
# =============================================================================
def _norm(s: Any) -> str:
    return re.sub(r"[\s·ㆍ()\[\]_,]", "", str(s or "")).lower()


def _month_end(ts) -> pd.Timestamp:
    return (pd.Timestamp(ts) + pd.offsets.MonthEnd(0)).normalize()


def _regular(s: pd.Series) -> pd.Series:
    s = s.dropna().sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if s.empty:
        return s
    return s.reindex(pd.date_range(s.index.min(), s.index.max(), freq=pd.offsets.MonthEnd()))


def _yoy(s: pd.Series, n: int = 12) -> pd.Series:
    base = s.shift(n)
    return ((s / base - 1.0) * 100.0).where(base > 0)


def to_month(s: pd.Series, how: str = "mean") -> pd.Series:
    s = s.dropna().sort_index()
    if s.empty:
        return s
    g = s.groupby(s.index.map(_month_end))
    return (g.last() if how == "last" else (g.sum() if how == "sum" else g.mean())).sort_index()


def derive_series(name: str, s: pd.Series, how: str) -> Tuple[str, pd.Series, str]:
    if how == "yoy":
        return f"{name}YoY", _yoy(s), "%"
    if how == "mom":
        return f"{name}MoM", _yoy(s, 1), "%"
    if how == "3m":
        return f"{name}(3M평균)", s.rolling(3).mean(), ""
    if how == "3m_yoy":
        return f"{name}(3M)YoY", _yoy(s.rolling(3).sum()), "%"
    if how == "12m":
        return f"{name}(12M합)", s.rolling(12).sum(), ""
    if how == "diff12":
        return f"{name}_전년차", s.diff(12), "%p"
    raise ValueError(f"알 수 없는 파생 방식: {how}")


class SeriesRegistry:
    """수집된 시계열과 메타(레시피 키 포함)를 모으고 파생지표를 붙인다 (운송 엔진과 같은 구조)."""

    def __init__(self, start: Optional[str] = None):
        self.start = pd.Timestamp(start) if start else None
        self._s: Dict[str, pd.Series] = {}
        self._meta: Dict[str, dict] = {}
        self._order = 0

    def add(self, name: str, s: Optional[pd.Series], recipe: str, category: str, unit: str, source: str,
            derive: Sequence[str] = (), description: str = "", star: int = 0, derive_star: Sequence[str] = ("yoy",)) -> int:
        if s is None or len(s.dropna()) == 0:
            return 0
        s = s.copy().astype(float)
        s.index = pd.DatetimeIndex(s.index).map(_month_end)
        s = _regular(s)
        out = [(name, s, unit, recipe, None)]
        for how in derive:
            dn, ds, du = derive_series(name, s, how)
            out.append((dn, ds, du or unit, f"{recipe}|{how}", how))
        n = 0
        for nm, ser, un, key, how in out:
            ser = ser.replace([np.inf, -np.inf], np.nan).dropna()
            if self.start is not None:
                ser = ser[ser.index >= self.start]
            if ser.empty:
                continue
            self._order += 1
            self._s[nm] = ser
            self._meta[nm] = {"name": nm, "series_key": key, "category": category, "unit": un, "source": source,
                              "freq": "M", "description": description, "grp": category,
                              "star": int(star if how is None else (star and how in derive_star)),
                              "jipyo_name": None, "sort_order": self._order}
            n += 1
        return n

    def get(self, name: str) -> Optional[pd.Series]:
        return self._s.get(name)

    def long_df(self) -> pd.DataFrame:
        if not self._s:
            return pd.DataFrame(columns=LONG_COLS)
        df = pd.concat([pd.DataFrame({"name": k, "period_end": v.index, "value": v.values}) for k, v in self._s.items()],
                       ignore_index=True)
        return df.sort_values(["name", "period_end"]).reset_index(drop=True)

    def meta_df(self) -> pd.DataFrame:
        return pd.DataFrame(list(self._meta.values()), columns=META_COLS)


def _http_get(url: str, params: Optional[dict] = None, timeout: int = 40, retries: int = 2):
    if requests is None:
        raise ImportError("requests 패키지가 필요합니다")
    last = None
    for k in range(retries + 1):
        try:
            r = requests.get(url, params=params, timeout=timeout,
                             headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            r.raise_for_status()
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (k + 1))
    raise last  # type: ignore


def last_month() -> str:
    return (pd.Timestamp.today() - pd.offsets.MonthBegin(1)).strftime("%Y-%m")


def find_module(prefix: str, dirs: Sequence[Path]) -> Optional[str]:
    """dirs 에서 prefix + 숫자 .py 중 가장 높은 버전 모듈을 찾아 sys.path 에 넣고 모듈 이름을 돌려준다."""
    best = None
    for d in dirs:
        if not d or not Path(d).exists():
            continue
        for p in Path(d).glob(f"{prefix}*.py"):
            m = re.match(rf"^{re.escape(prefix)}(\d+)$", p.stem)
            if m and (best is None or int(m.group(1)) > best[0]):
                best = (int(m.group(1)), p)
    if best is None:
        return None
    if str(best[1].parent) not in sys.path:
        sys.path.insert(0, str(best[1].parent))
    return best[1].stem


def _sibling_dirs() -> List[Path]:
    out = [HERE, Path.cwd()]
    for sub in ("1_Cosmetic", "1_Cosmetics", "Retail", "5_Retail", "2_Air_Tourism", "6_Transport",
                "6_Shipment_and_Transpotation"):
        out.append(HERE.parent / sub)
    return out


def _cache_dir(cfg: dict) -> Path:
    p = Path(cfg.get("CACHE_DIR") or (HERE / "_cache"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def splice_fill(primary: Optional[pd.Series], fill: Optional[pd.Series]) -> Optional[pd.Series]:
    """primary 가 없는 달만 fill 로 채운다 (같은 지표의 다른 출처)."""
    if primary is None or primary.dropna().empty:
        return fill
    if fill is None or fill.dropna().empty:
        return primary
    out = pd.concat([fill[~fill.index.isin(primary.index)], primary]).sort_index()
    return out[~out.index.duplicated(keep="last")]


# =============================================================================
# 2. 원자료 접근
# =============================================================================
class Raw:
    def __init__(self, engine, cfg: dict, log: List[dict]):
        self.e = engine
        self.cfg = cfg
        self.log = log
        self._tables: Optional[set] = None
        self.start_fetch = (pd.Timestamp(cfg.get("START", "2010-01")) - pd.DateOffset(years=2)).strftime("%Y-%m")
        self.end_fetch = cfg.get("END") or last_month()
        self._auto: Optional[pd.DataFrame] = None
        self._auto_info: Optional[pd.DataFrame] = None
        self._manual: Optional[pd.DataFrame] = None
        self._fred_cols: Optional[Tuple[str, str, str]] = None
        self._trade_cols: Optional[dict] = None

    def q(self, sql: str, **p) -> pd.DataFrame:
        from sqlalchemy import text
        with self.e.connect() as cx:
            return pd.read_sql(text(sql), cx, params=p)

    def has(self, t: str) -> bool:
        if self._tables is None:
            from sqlalchemy import inspect
            self._tables = set(inspect(self.e).get_table_names())
        return t in self._tables

    def cols(self, t: str) -> List[str]:
        from sqlalchemy import inspect
        return [c["name"] for c in inspect(self.e).get_columns(t)]

    def note(self, src: str, name: str, status: str, note: str = "") -> None:
        self.log.append({"source": src, "name": name, "status": status, "note": str(note)[:300]})

    def can_write(self) -> bool:
        return bool(self.cfg.get("WRITE_RAW_BACK", True)) and not self.cfg.get("DRY_RUN", False)

    def api_on(self, k: str) -> bool:
        return bool(self.cfg.get("API_FILL", {}).get(k, True))

    # ---------------------------------------------------------------- 관세청 품목별 (DB -> API)
    def _trade_db(self, hs: str) -> pd.DataFrame:
        if not self.has(T_TRADE):
            return pd.DataFrame(columns=["exp_usd", "exp_kg"])
        if self._trade_cols is None:
            cs = {c.lower(): c for c in self.cols(T_TRADE)}
            self._trade_cols = {"date": cs.get("date") or cs.get("period_end"), "hs": cs.get("root_hs_code") or cs.get("hs_code"),
                                "ind": cs.get("indicator"), "val": cs.get("value")}
        c = self._trade_cols
        if not all(c.values()):
            return pd.DataFrame(columns=["exp_usd", "exp_kg"])
        d = self.q(f"SELECT {c['date']} AS d, {c['ind']} AS i, {c['val']} AS v FROM {T_TRADE} "
                   f"WHERE {c['hs']} = :h AND {c['ind']} IN ('expDlr', 'expWgt')", h=str(hs))
        if d.empty:
            return pd.DataFrame(columns=["exp_usd", "exp_kg"])
        d["d"] = pd.to_datetime(d["d"].astype(str).str.replace(".", "-", regex=False).str[:7] + "-01",
                                errors="coerce").map(lambda x: _month_end(x) if pd.notna(x) else x)
        w = d.dropna(subset=["d"]).pivot_table(index="d", columns="i", values="v", aggfunc="last")
        return pd.DataFrame({"exp_usd": w.get("expDlr"), "exp_kg": w.get("expWgt")}).sort_index()

    def _trade_api(self, hs: str, start: str, end: str) -> pd.DataFrame:
        key = self.cfg.get("CUSTOMS_KEY")
        if not key:
            raise RuntimeError("관세청 키(CUSTOMS/ODPD) 없음")
        rows = []
        s = pd.Timestamp(start + "-01")
        e = pd.Timestamp(end + "-01")
        while s <= e:
            ee = min(s + pd.DateOffset(months=11), e)
            r = _http_get(CUSTOMS_URL, {"serviceKey": key, "strtYymm": s.strftime("%Y%m"), "endYymm": ee.strftime("%Y%m"),
                                        "hsSgn": hs})
            root = ET.fromstring(r.content)
            code = root.findtext(".//resultCode")
            if code not in (None, "00", "0", "000"):
                raise RuntimeError(f"관세청 오류 {code} {root.findtext('.//resultMsg')}")
            for it in root.iter("item"):
                y = (it.findtext("year") or "").strip()
                if not re.match(r"^\d{4}\.\d{2}$", y):
                    continue
                rows.append({"d": _month_end(pd.Timestamp(y.replace(".", "-") + "-01")),
                             "exp_usd": pd.to_numeric(it.findtext("expDlr"), errors="coerce"),
                             "exp_kg": pd.to_numeric(it.findtext("expWgt"), errors="coerce")})
            s = ee + pd.DateOffset(months=1)
            time.sleep(0.2)
        if not rows:
            return pd.DataFrame(columns=["exp_usd", "exp_kg"])
        return pd.DataFrame(rows).groupby("d")[["exp_usd", "exp_kg"]].sum(min_count=1).sort_index()

    def trade(self, hs: str) -> Tuple[pd.DataFrame, str]:
        """월별 수출액(USD)·중량(kg). DB 먼저, 빈 달만 API (캐시)."""
        hs = str(self.cfg.get("TRADE_HS_OVERRIDE", {}).get(hs, hs))
        db = self._trade_db(hs)
        src = f"DB {T_TRADE}" if len(db) else ""
        lastm = _month_end(pd.Timestamp(self.end_fetch + "-01"))
        need_from = None
        if db.empty:
            need_from = pd.Timestamp(self.start_fetch + "-01")
        elif db.index.max() < lastm - pd.offsets.MonthEnd(int(self.cfg.get("TRADE_STALE_MONTHS", TRADE_STALE_MONTHS))):
            need_from = db.index.max() - pd.offsets.MonthEnd(2)
        if need_from is None or not self.api_on("customs"):
            return db, src or "없음"
        cache = _cache_dir(self.cfg) / f"trade_{hs}.csv"
        meta_p = _cache_dir(self.cfg) / "trade_cache_meta.json"
        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
        except Exception:  # noqa: BLE001
            meta = {}
        ca = pd.DataFrame(columns=["exp_usd", "exp_kg"])
        if cache.exists():
            try:
                ca = pd.read_csv(cache, index_col=0, parse_dates=True)
            except Exception:  # noqa: BLE001
                pass
        mh = meta.get(hs, {})
        covered = len(ca) and mh.get("from") and pd.Timestamp(mh["from"] + "-01") <= need_from
        fresh = covered and mh.get("fetched") and \
            (pd.Timestamp.today() - pd.Timestamp(mh["fetched"])).days < int(self.cfg.get("TRADE_REFRESH_DAYS", 7))
        if not fresh:
            fetch_from = max(need_from, ca.index.max() - pd.offsets.MonthEnd(2)) if covered else need_from
            try:
                api = self._trade_api(hs, fetch_from.strftime("%Y-%m"), lastm.strftime("%Y-%m"))
                ca = pd.concat([ca, api]) if len(ca) else api
                ca = ca[~ca.index.duplicated(keep="last")].sort_index()
                ca.to_csv(cache)
                meta[hs] = {"from": (mh.get("from") if covered else need_from.strftime("%Y-%m")),
                            "fetched": pd.Timestamp.today().strftime("%Y-%m-%d")}
                meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
            except Exception as ex:  # noqa: BLE001
                self.note("customs", hs, "fail", f"API 보충 실패: {type(ex).__name__}: {ex}")
        if ca.empty:
            return db, src or "없음"
        out = pd.concat([ca[~ca.index.isin(db.index)], db]).sort_index() if len(db) else ca
        return out, (src + " + " if src else "") + f"관세청 API {ca.index.min():%Y-%m}~ (캐시)"

    # ---------------------------------------------------------------- FRED (DB -> API)
    def fred(self, sid: str) -> Tuple[Optional[pd.Series], str]:
        if self.has(T_FRED):
            try:
                if self._fred_cols is None:
                    cs = {c.lower(): c for c in self.cols(T_FRED)}
                    self._fred_cols = (cs.get("series_id") or cs.get("series"), cs.get("period_end") or cs.get("date"),
                                       cs.get("value"))
                a, b, c = self._fred_cols
                if a and b and c:
                    d = self.q(f"SELECT {b} AS d, {c} AS v FROM {T_FRED} WHERE {a} = :s", s=sid)
                    if len(d):
                        s = pd.Series(pd.to_numeric(d["v"], errors="coerce").values,
                                      index=pd.to_datetime(d["d"]).map(_month_end)).dropna().sort_index()
                        if len(s) and s.index.max() >= _month_end(pd.Timestamp(self.end_fetch + "-01")) - pd.offsets.MonthEnd(3):
                            return s, f"DB {T_FRED}"
            except Exception as ex:  # noqa: BLE001
                self.note("fred", sid, "warn", f"DB 읽기 실패 {type(ex).__name__}: {ex}")
        if not self.api_on("fred"):
            return None, "FRED API 꺼짐"
        try:
            key = self.cfg.get("FRED_KEY")
            if key:
                js = _http_get("https://api.stlouisfed.org/fred/series/observations",
                               {"series_id": sid, "api_key": key, "file_type": "json",
                                "observation_start": self.start_fetch + "-01"}).json()
                d = pd.DataFrame(js.get("observations", []))
                s = pd.Series(pd.to_numeric(d["value"], errors="coerce").values, index=pd.to_datetime(d["date"]))
                lab = "FRED API"
            else:
                r = _http_get("https://fred.stlouisfed.org/graph/fredgraph.csv", {"id": sid})
                d = pd.read_csv(StringIO(r.text))
                s = pd.Series(pd.to_numeric(d.iloc[:, 1], errors="coerce").values, index=pd.to_datetime(d.iloc[:, 0]))
                lab = "FRED fredgraph.csv"
            s.index = s.index.map(_month_end)
            return s.dropna().sort_index(), lab
        except Exception as ex:  # noqa: BLE001
            return None, f"{type(ex).__name__}: {ex}"

    # ---------------------------------------------------------------- ECOS (코드 자동 탐색)
    def ecos_resolve(self, table_kw: Sequence[str], item_kw: Sequence[str], cycle: str = "M") -> Optional[dict]:
        key = self.cfg.get("ECOS_KEY")
        if not key:
            return None
        cache = _cache_dir(self.cfg) / "ecos_auto_codes.json"
        try:
            known = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
        except Exception:  # noqa: BLE001
            known = {}
        ck = "|".join(table_kw) + "::" + "|".join(item_kw)
        if known.get(ck):          # v4: 예전에 못 찾은 결과(null)는 다시 찾는다
            return known[ck]
        tl = _cache_dir(self.cfg) / "ecos_table_list.json"
        try:
            tables = json.loads(tl.read_text(encoding="utf-8")) if tl.exists() else None
        except Exception:  # noqa: BLE001
            tables = None
        if not tables:
            tables = ecos_call(key, "StatisticTableList", end=10000)
            tl.write_text(json.dumps(tables, ensure_ascii=False), encoding="utf-8")
        cands = [t for t in tables if t.get("STAT_CODE") and str(t.get("CYCLE") or cycle) in (cycle, "")
                 and all(_norm(k) in _norm(t.get("STAT_NAME")) for k in table_kw)]
        # 광공업·제조업 표 우선, 이름 짧은 것 우선
        cands.sort(key=lambda t: (0 if re.search("광|제조", str(t.get("STAT_NAME"))) else 1, len(str(t.get("STAT_NAME")))))
        for t in cands[:8]:
            try:
                items = ecos_call(key, "StatisticItemList", t["STAT_CODE"], end=5000)
            except Exception:  # noqa: BLE001
                continue
            for kw in item_kw:
                hit = [it for it in items if _norm(kw) in _norm(it.get("ITEM_NAME")) and str(it.get("CYCLE", cycle)) == cycle]
                if hit:
                    hit.sort(key=lambda it: (0 if str(it.get("GRP_CODE", "Group1")) in ("Group1", "") else 1,
                                             len(str(it.get("ITEM_NAME")))))
                    found = {"stat": t["STAT_CODE"], "stat_name": t.get("STAT_NAME"), "item": hit[0]["ITEM_CODE"],
                             "item_name": hit[0]["ITEM_NAME"]}
                    known[ck] = found
                    cache.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")
                    return found
        known[ck] = None
        cache.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")
        return None

    def ecos(self, stat: str, item1: str, item2_kw: Optional[str],
             item2: Optional[str] = None) -> Tuple[Optional[pd.Series], str]:
        key = self.cfg.get("ECOS_KEY")
        if not key:
            return None, "ECOS 키 없음"
        if not self.api_on("ecos"):
            return None, "ECOS API 꺼짐"
        try:
            path = [stat, "M", pd.Timestamp(self.start_fetch).strftime("%Y%m"),
                    pd.Timestamp(self.end_fetch).strftime("%Y%m"), item1] + ([item2] if item2 else [])
            rows = ecos_call(key, "StatisticSearch", *path)
            df = pd.DataFrame(rows)
            if df.empty:
                return None, "응답 없음"
            label = str(df.get("ITEM_NAME1", pd.Series([""])).iloc[0])
            if item2_kw and "ITEM_NAME2" in df and df["ITEM_NAME2"].notna().any():
                m = df["ITEM_NAME2"].map(_norm).str.contains(_norm(item2_kw), regex=False)
                if m.any():
                    df = df[m]
                    label += " / " + str(df["ITEM_NAME2"].iloc[0])
            elif item2 and "ITEM_NAME2" in df and df["ITEM_NAME2"].notna().any():
                label += " / " + str(df["ITEM_NAME2"].iloc[0])
            if "ITEM_CODE2" in df and df.groupby("TIME").size().max() > 1:
                df = df[df["ITEM_CODE2"] == df["ITEM_CODE2"].iloc[0]]
            idx = [_month_end(pd.Timestamp(f"{str(t)[:4]}-{str(t)[4:6]}-01")) for t in df["TIME"]]
            s = pd.Series(pd.to_numeric(df["DATA_VALUE"], errors="coerce").values, index=pd.DatetimeIndex(idx)).sort_index()
            return s, label
        except Exception as ex:  # noqa: BLE001
            return None, f"{type(ex).__name__}: {ex}"

    # ---------------------------------------------------------------- 자동차 원자료 (kr_auto_industry)
    def _auto_module(self):
        name = find_module("auto_sales_collector_v", _sibling_dirs())
        return importlib.import_module(name) if name else None

    def auto(self) -> Tuple[pd.DataFrame, pd.DataFrame]:
        if self._auto is not None:
            return self._auto, self._auto_info
        mod = self._auto_module()
        if mod is None:
            self.note("auto", "수집기", "skip", "auto_sales_collector_v3.py 를 찾지 못함 -> 이 폴더에 두세요")
            d, i = pd.DataFrame(columns=["series_id", "period_end", "value"]), pd.DataFrame()
        else:
            d, i = mod.load(self.e)
        last = d.loc[d["series_id"] == "hmc_ir|TOTAL", "period_end"].max() if len(d) else None
        stale = last is None or pd.isna(last) or \
            (pd.Timestamp.today() - pd.Timestamp(last)).days > int(self.cfg.get("AUTO_STALE_DAYS", AUTO_STALE_DAYS))
        if stale and mod is not None and self.api_on("auto"):
            try:
                got = mod.collect(self.e if self.can_write() else None, sources=self.cfg.get("AUTO_SOURCES") or AUTO_SOURCES,
                                  write=self.can_write(), log=lambda s: None, cfg=self.cfg)
                st = got.attrs.get("status", {})
                self.note("auto", "수집기 실행", "ok" if len(got) else "empty",
                          "; ".join(f"{k} {v.get('status')} {v.get('series', 0)}개" for k, v in st.items()))
                if self.can_write():
                    self._tables = None
                    d, i = mod.load(self.e)
                elif len(got):
                    d = pd.concat([d, got], ignore_index=True).drop_duplicates(["series_id", "period_end"], keep="last")
                    i = pd.concat([i, got.attrs.get("info", pd.DataFrame())], ignore_index=True).drop_duplicates(
                        "series_id", keep="last")
            except Exception as ex:  # noqa: BLE001
                self.note("auto", "수집기 실행", "fail", f"{type(ex).__name__}: {ex}")
        if len(d):
            d["period_end"] = pd.to_datetime(d["period_end"])
            self.note("auto", T_AUTO, "ok", f"시리즈 {d['series_id'].nunique()}개, 현대차 IR ~{last}")
        else:
            self.note("auto", T_AUTO, "empty", "자동차 원자료 없음 -> python auto_sales_collector_v3.py 실행")
        self._auto, self._auto_info = d, i
        return d, i

    def auto_series(self, sid: str) -> Optional[pd.Series]:
        d, _ = self.auto()
        g = d[d["series_id"] == sid]
        if g.empty:
            return None
        return pd.Series(g["value"].astype(float).values, index=pd.DatetimeIndex(g["period_end"])).sort_index()

    def auto_prefix(self, prefix: str) -> Dict[str, pd.Series]:
        d, _ = self.auto()
        out = {}
        for sid, g in d[d["series_id"].astype(str).str.startswith(prefix)].groupby("series_id"):
            out[sid] = pd.Series(g["value"].astype(float).values, index=pd.DatetimeIndex(g["period_end"])).sort_index()
        return out

    # ---------------------------------------------------------------- 수동 입력
    def manual(self) -> pd.DataFrame:
        if self._manual is not None:
            return self._manual
        p = self.cfg.get("MANUAL_CSV")
        cands = [Path(p) if p else None, HERE / MANUAL_CSV, Path.cwd() / MANUAL_CSV]
        path = next((c for c in cands if c is not None and c.exists()), None)
        cols = ["period_end", "source", "series", "value", "unit", "note"]
        if path is None:
            self.note("manual", MANUAL_CSV, "empty", f"파일 없음 -> {HERE} 에 두세요")
            self._manual = pd.DataFrame(columns=cols)
            return self._manual
        d = pd.read_csv(path, encoding="utf-8-sig", dtype={"series": str})
        d = d[~d["period_end"].astype(str).str.startswith("#")]
        d["period_end"] = pd.to_datetime(d["period_end"], errors="coerce")
        d["value"] = pd.to_numeric(d["value"].astype(str).str.replace(",", ""), errors="coerce")
        d = d.dropna(subset=["period_end", "value"])
        d["series"] = d["series"].astype(str).str.strip()
        self.note("manual", MANUAL_CSV, "ok" if len(d) else "empty", f"{path.name} | " + (", ".join(
            f"{s} {len(g)}개 ~{g['period_end'].max():%Y-%m}" for s, g in d.groupby("series")) or "값 없음 (양식만)"))
        self._manual = d
        return d

    def manual_series(self, series: str) -> Optional[pd.Series]:
        m = self.manual()
        g = m[m["series"] == series]
        if g.empty:
            return None
        return pd.Series(g["value"].values, index=pd.DatetimeIndex(g["period_end"])).sort_index()


def ecos_call(api_key: str, service: str, *path: str, start: int = 1, end: int = 100000) -> List[dict]:
    url = f"{ECOS_BASE}/{service}/{api_key}/json/kr/{start}/{end}"
    if path:
        url += "/" + "/".join(str(p) for p in path)
    j = _http_get(url).json()
    if service in j:
        return j[service].get("row", [])
    res = j.get("RESULT", {})
    if res.get("CODE") == "INFO-200":
        return []
    raise RuntimeError(f"ECOS {service} 오류: {res}")


# =============================================================================
# 3. 지표 만들기
# =============================================================================
def _ratio(a: Optional[pd.Series], b: Optional[pd.Series], mult: float = 100.0) -> Optional[pd.Series]:
    if a is None or b is None:
        return None
    j = pd.concat([a, b], axis=1).dropna()
    j = j[j.iloc[:, 1] > 0]
    return (j.iloc[:, 0] / j.iloc[:, 1] * mult) if len(j) else None


def _sum(series: Sequence[Optional[pd.Series]]) -> Optional[pd.Series]:
    ss = [s for s in series if s is not None and len(s.dropna())]
    if not ss:
        return None
    return pd.concat(ss, axis=1).sum(axis=1, min_count=1).dropna()


def _trade_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    for name, hs_list, price, der, star, cat, desc in cfg.get("TRADE_SPECS", TRADE_SPECS):
        if cat not in cats:
            continue
        parts, srcs = [], []
        for hs in hs_list:
            d, src = raw.trade(hs)
            if len(d):
                parts.append(d)
                srcs.append(f"{hs}: {src}")
        if not parts:
            raw.note("customs", name, "empty", f"HS {','.join(hs_list)} 없음 (DB·API) -> 수출입 V7 목록에 추가하거나 관세청 키 확인")
            continue
        d = parts[0] if len(parts) == 1 else pd.concat(parts).groupby(level=0).sum(min_count=1)
        d = d.sort_index()
        raw.note("customs", name, "ok", "; ".join(srcs))
        recipe = "trade|" + "+".join(hs_list)
        n += reg.add(f"{name}", d["exp_usd"] / 1e6, f"{recipe}|exp_usd_mn", cat, "백만달러", " / ".join(srcs), der,
                     desc, star, derive_star=["yoy", "3m_yoy"])
        if price and "exp_kg" in d:
            up = (d["exp_usd"] / d["exp_kg"]).where(d["exp_kg"] > 0)
            n += reg.add(f"{name}_단가", up, f"{recipe}|usd_per_kg", cat, "USD/kg", " / ".join(srcs), ["yoy"],
                         desc + " -> 수출 단가 (수출액/중량)", star)
    return n


def _fred_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    for name, sid, unit, der, star, cat, desc in cfg.get("FRED_SPECS", FRED_SPECS):
        if cat not in cats:
            continue
        s, lab = raw.fred(sid)
        raw.note("fred", name, "ok" if s is not None and len(s) else "fail", f"{sid} {lab}")
        if s is not None and len(s):
            n += reg.add(name, to_month(s, "last"), f"fred|{sid}", cat, unit, f"FRED {sid} ({lab})", der, desc, star,
                         derive_star=["yoy"])
    return n


def _ecos_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    # 코드 고정 (ECOS_FIXED) 이 먼저, cfg ECOS_CODES = {'이름': ('통계표', '항목1'[, '항목2'])} 가 있으면 그것이 이김
    fixed = dict(cfg.get("ECOS_FIXED", ECOS_FIXED))
    fixed.update(cfg.get("ECOS_CODES", {}))
    for name, tkw, ikw, i2, unit, der, star, cat, desc in cfg.get("ECOS_FIND_SPECS", ECOS_FIND_SPECS):
        if cat not in cats:
            continue
        if name in fixed:
            fx = tuple(fixed[name])
            found = {"stat": fx[0], "item": fx[1], "item2": fx[2] if len(fx) > 2 else None, "stat_name": "", "item_name": ""}
        else:
            try:
                found = raw.ecos_resolve(tkw, ikw)
            except Exception as ex:  # noqa: BLE001
                raw.note("ecos", name, "fail", f"코드 탐색 실패 {type(ex).__name__}: {ex}")
                continue
        if not found:
            raw.note("ecos", name, "empty", f"ECOS 에 '{'/'.join(tkw)}' 표의 '{ikw[0]}' 항목 없음 (cfg ECOS_CODES 로 지정)")
            continue
        i2c = found.get("item2")
        s, lab = raw.ecos(found["stat"], found["item"], None if i2c else i2, i2c)
        code = f"{found['stat']}/{found['item']}" + (f"/{i2c}" if i2c else "")
        raw.note("ecos", name, "ok" if s is not None else "fail", f"{code} {lab}")
        if s is not None and len(s.dropna()):
            n += reg.add(name, s, "ecos|" + code.replace("/", "|"), cat, unit, f"ECOS {code} {lab}", der, desc, star)
    return n


def _manual_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], skip: Sequence[str] = ()) -> int:
    n = 0
    for ser, name, unit, how, der, star, cat, desc in MANUAL_SPECS:
        if cat not in cats or ser in skip:
            continue
        s = raw.manual_series(ser)
        if s is None:
            continue
        n += reg.add(name, to_month(s, how), f"manual|{ser}", cat, unit, f"수동 입력 ({MANUAL_CSV})", der, desc, star)
    return n


def _auto_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    for name, sid, unit, der, star, cat, desc, man in cfg.get("AUTO_SPECS", AUTO_SPECS):
        if cat not in cats:
            continue
        s = None
        for alt in sid.split("||"):                   # 앞의 출처가 없을 때만 뒤의 출처
            s = raw.auto_series(alt)
            if s is not None and len(s.dropna()):
                sid = alt
                break
        src, recipe = f"{T_AUTO} {sid}", f"auto|{sid}"
        if sid.startswith("hmc_ir|"):                 # IR 공시가 없으면 뉴스룸 값으로
            alt = raw.auto_series("news|hmc|" + sid.split("|")[1])
            if alt is not None:
                s2 = splice_fill(s, alt)
                if s is None or len(s2) > len(s):
                    src += " + news"
                s = s2
        if man:
            ms = raw.manual_series(man)
            if ms is not None:
                s2 = splice_fill(s, to_month(ms, "last"))
                if s is None:
                    src, recipe = f"수동 입력 {man}", f"manual|{man}"
                elif len(s2) > len(s):
                    src += f" + 수동 입력 {man}"
                    recipe += f"+manual|{man}"
                s = s2
        if s is None or s.dropna().empty:
            raw.note("auto", name, "empty", f"{sid} 없음" + (f", 수동 {man} 없음" if man else ""))
            continue
        if not unit:
            _, inf = raw.auto()
            unit = str(inf.loc[inf["series_id"] == sid, "unit"].iloc[0]) if len(inf) and (inf["series_id"] == sid).any() else ""
        n += reg.add(name, s, recipe, cat, unit, src, der, desc, star, derive_star=["yoy", "3m_yoy"])
    return n


def _ir_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    """현대차 IR 엑셀 시리즈 (여러 개면 합), 비면 수동 입력으로 보충."""
    n = 0
    for name, sids, star, cat, desc, man in cfg.get("IR_SPECS", IR_SPECS):
        if cat not in cats:
            continue
        s = _sum([raw.auto_series(x) for x in sids])
        src = "IR 엑셀 " + "+".join(x.split("|", 1)[1] for x in sids)
        if man:
            ms = raw.manual_series(man)
            if ms is not None:
                s2 = splice_fill(s, to_month(ms, "last"))
                src = f"수동 입력 {man}" if s is None else (src + f" + 수동 {man}" if len(s2) > len(s) else src)
                s = s2
        if s is None or s.dropna().empty:
            raw.note("irxls", name, "empty", f"{'+'.join(sids)} 없음 -> _ir_files 에 IR Sales Data 엑셀"
                     + (f", 또는 수동 {man}" if man else ""))
            continue
        n += reg.add(name, s, "auto|" + "+".join(sids), cat, "대", src, ["yoy", "3m_yoy"], desc, star,
                     derive_star=["3m_yoy"])
    return n


def _ir_models(raw: Raw, prefix_re: str, name_re: str, exclude_re: Optional[str] = None) -> Optional[pd.Series]:
    """IR 엑셀 차종 줄 중 이름이 맞는 것의 합 (예: 국내공장 수출 전기차)."""
    d, _ = raw.auto()
    if d.empty:
        return None
    sid = d["series_id"].astype(str)
    m = sid.str.match(prefix_re)
    lab = sid.str.rsplit("|", n=1).str[-1]
    m &= lab.str.contains(name_re, case=False, regex=True)
    if exclude_re:
        m &= ~lab.str.contains(exclude_re, case=False, regex=True)
    g = d[m]
    if g.empty:
        return None
    return g.groupby(pd.to_datetime(g["period_end"]))["value"].sum().sort_index()


def build_output(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """1. 출하: 현대차 IR 국내·해외, 국내공장·해외공장 합계(IR 엑셀·수동), 기아, 국내 자동차 생산·출하·재고·가동률 지수, 미국 조립."""
    n = _auto_add(reg, raw, ["출하·생산"], cfg)
    n += _ir_add(reg, raw, ["출하·생산"], cfg)
    n += _ecos_add(reg, raw, ["출하·생산"], cfg)
    n += _fred_add(reg, raw, ["출하·생산"], cfg)
    a, b = reg.get("현대차_국내판매"), reg.get("현대차_해외판매")
    if a is not None and b is not None:
        n += reg.add("현대차_해외비중", _ratio(b, _sum([a, b])), "calc|share|hmc_ir|OVERSEAS", "출하·생산", "%", "계산", [],
                     "현대차 해외 판매 / (국내 + 해외)")
    ship, inv = reg.get("자동차_출하지수YoY"), reg.get("자동차_재고지수YoY")
    if ship is not None and inv is not None:
        n += reg.add("자동차_출하재고순환", (ship - inv).dropna(), "calc|diff|ecos|ship_yoy-inv_yoy", "출하·생산", "%p",
                     "계산", [], "출하 증가율 - 재고 증가율. 플러스로 돌면 재고 소진 국면 (업황 개선 신호)")
    return n


def build_sales(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """2. 판매·수출: 미국 판매·중고차, 국내 자동차·부품 수출."""
    n = _fred_add(reg, raw, ["판매·수출"], cfg)
    n += _trade_add(reg, raw, ["판매·수출"], cfg)
    n += _auto_add(reg, raw, ["판매·수출"], cfg)
    n += _ecos_add(reg, raw, ["판매·수출"], cfg)
    n += _manual_add(reg, raw, ["판매·수출"])
    n += _ir_add(reg, raw, ["판매·수출"], cfg)
    sh = raw.auto_series("irxls|us|SHARE")
    if sh is not None:
        n += reg.add("현대차_미국점유율", sh * 100 if sh.max() < 1.5 else sh, "auto|irxls|us|SHARE", "판매·수출", "%",
                     "IR 엑셀", ["diff12"], "현대차 미국 소매 / 미국 전체 시장 (제네시스 포함)", 1)
    us_rv, us_t = raw.auto_series("irxls|us|RV|SUB"), raw.auto_series("irxls|us|TOTAL")
    if us_rv is not None and us_t is not None:
        n += reg.add("현대차_미국SUV비중", _ratio(us_rv, us_t), "calc|share|irxls|us|RV", "판매·수출", "%", "IR 엑셀",
                     [], "현대차 미국 소매 중 RV(SUV)")
    car, trk = reg.get("미국_승용차판매"), reg.get("미국_경트럭판매")
    if car is not None and trk is not None:
        n += reg.add("미국_경트럭비중", _ratio(trk, _sum([car, trk])), "calc|share|fred|LTRUCKSA|LAUTOSA", "판매·수출", "%",
                     "계산", ["diff12"], "미국 판매 중 경트럭(SUV·픽업) 비중", 0)
    u, nw = reg.get("미국_중고차CPI"), reg.get("미국_신차CPI")
    if u is not None and nw is not None:
        n += reg.add("미국_중고신차가격비", _ratio(u, nw), "calc|ratio|fred|CUSR0000SETA02|CUSR0000SETA01", "판매·수출",
                     "x100", "계산", [], "중고차 CPI / 신차 CPI x 100. 오르면 신차 대체 수요 우호")
    return n


def build_tire(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    n = _trade_add(reg, raw, ["타이어"], cfg)
    n += _manual_add(reg, raw, ["타이어"])
    return n


def build_ev(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """4. 전기차: 현대차 전기차 판매(IR 엑셀), 유럽·글로벌(수동), 배터리·소재 수출."""
    n = _auto_add(reg, raw, ["전기차·배터리"], cfg)
    n += _manual_add(reg, raw, ["전기차·배터리"])
    n += _trade_add(reg, raw, ["전기차·배터리"], cfg)
    ev_kr_d = _ir_models(raw, r"^irxls\|kr\|D\|.*\|M\|", EV_RE)
    ev_kr_e = _ir_models(raw, r"^irxls\|kr\|E\|.*\|M\|", EV_RE)
    ev_pl = _ir_models(raw, r"^irxls\|plant\|.*\|M\|", EV_RE)
    ev_all = _sum([ev_kr_d, ev_kr_e, ev_pl])
    if ev_all is not None:
        n += reg.add("현대차_전기차판매_전세계", ev_all, "calc|sum|irxls|kr+plant|EV", "전기차·배터리", "대", "IR 엑셀 (차종 이름)",
                     ["yoy", "3m_yoy"], "국내공장 내수·수출 + 해외공장 판매 중 전기차 차종 (IONIQ 5·6·9, Casper·Kona EV, GV60 등)", 1)
    for nm, pre, desc in (("현대차_미국EV소매", r"^irxls\|us\|.*\|M\|", "현대차 미국 소매 중 전기차 차종"),
                          ("현대차_유럽EV소매", r"^irxls\|eu\|.*\|M\|", "현대차 유럽 소매 중 전기차 차종")):
        s_ = _ir_models(raw, pre, EV_RE)
        if s_ is not None:
            n += reg.add(nm, s_, f"calc|sum|irxls|{pre[8:10]}|EV", "전기차·배터리", "대", "IR 엑셀 (차종 이름)", ["yoy"], desc, 1)
    eu_ev, eu_t = reg.get("현대차_유럽EV소매"), raw.auto_series("irxls|eu|TOTAL")
    if eu_ev is not None and eu_t is not None:
        n += reg.add("현대차_유럽EV비중", _ratio(eu_ev, eu_t), "calc|share|irxls|eu|EV", "전기차·배터리", "%", "IR 엑셀", [],
                     "현대차 유럽 소매 중 전기차")
    return n


def build_mix(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """5. 차종: 현대차 SUV 내수·비중, 기아 RV, 전기차·친환경차 수출."""
    n = _auto_add(reg, raw, ["차종"], cfg)
    n += _trade_add(reg, raw, ["차종"], cfg)
    n += _manual_add(reg, raw, ["차종"])
    # SUV 내수: IR 엑셀 국내공장 내수 RV 소계(제네시스 GV 포함)가 먼저, 없는 달은 뉴스룸 RV + GV 계열
    models = raw.auto_prefix("news|hmc|MODEL|")
    gv = _sum([s for sid, s in models.items() if re.match(r"^GV\d", sid.rsplit("|", 1)[-1])])
    rv = reg.get("현대차_RV내수")
    suv_news = _sum([rv, gv]) if rv is not None else None
    dom_news = raw.auto_series("news|hmc|DOMESTIC")
    suv_ir, dom_ir = raw.auto_series("irxls|kr|D|RV|SUB"), raw.auto_series("irxls|kr|D|TOTAL")
    suv = splice_fill(suv_ir, suv_news)
    if suv is not None:
        n += reg.add("현대차_SUV내수", suv, "calc|suv|irxls|kr|D|RV+news|hmc|RV+GV", "차종", "대",
                     "IR 엑셀 국내 RV 소계" + (" + 뉴스룸" if suv_news is not None else ""), ["yoy", "3m_yoy"],
                     "현대차 국내 SUV(RV, 제네시스 GV 포함) 판매", 1, derive_star=["yoy"])
        sh_ir = _ratio(suv_ir, dom_ir)
        sh_news = _ratio(suv_news, dom_news if dom_news is not None else reg.get("현대차_국내판매"))
        sh = splice_fill(sh_ir, sh_news)
        if sh is not None:
            n += reg.add("현대차_SUV비중", sh, "calc|share|irxls|kr|D|RV+news", "차종", "%", "IR 엑셀 (+ 뉴스룸)", ["diff12"],
                         "현대차 SUV 내수 / 국내 판매", 1)
    ex_rv, ex_t = raw.auto_series("irxls|kr|E|RV|SUB"), raw.auto_series("irxls|kr|E|TOTAL")
    if ex_rv is not None and ex_t is not None:
        n += reg.add("현대차_수출SUV비중", _ratio(ex_rv, ex_t), "calc|share|irxls|kr|E|RV", "차종", "%", "IR 엑셀", [],
                     "국내공장 수출 중 RV(SUV)")
    # 전기차·하이브리드 대수 (국내공장)
    ev_e = _ir_models(raw, r"^irxls\|kr\|E\|.*\|M\|", EV_RE)
    ev_d = _ir_models(raw, r"^irxls\|kr\|D\|.*\|M\|", EV_RE)
    hev_e = _ir_models(raw, r"^irxls\|kr\|E\|.*\|M\|", HEV_RE)
    hev_d = _ir_models(raw, r"^irxls\|kr\|D\|.*\|M\|", HEV_RE)
    phev_e = _ir_models(raw, r"^irxls\|kr\|E\|.*\|M\|", PHEV_RE)
    for nm, s_, star, desc in (("현대차_전기차수출", ev_e, 1, "국내공장 수출 중 전기차 차종 (대)"),
                               ("현대차_전기차내수", ev_d, 0, "국내공장 내수 중 전기차 차종 (대)"),
                               ("현대차_하이브리드수출", hev_e, 0, "국내공장 수출 중 하이브리드 차종 (대)"),
                               ("현대차_하이브리드내수", hev_d, 0, "국내공장 내수 중 하이브리드 차종 (대)")):
        if s_ is not None:
            n += reg.add(nm, s_, f"calc|sum|irxls|kr|{nm}", "차종", "대", "IR 엑셀 (차종 이름)", ["yoy", "3m_yoy"], desc, star,
                         derive_star=["yoy"])
    eco = _sum([ev_e, hev_e, phev_e])
    if eco is not None and ex_t is not None:
        n += reg.add("현대차_친환경수출비중", _ratio(eco, ex_t), "calc|share|irxls|kr|E|EV+HEV+PHEV", "차종", "%", "IR 엑셀",
                     [], "국내공장 수출 중 전기차+하이브리드+PHEV", 0)
        n += reg.add("현대차_전기차수출비중", _ratio(ev_e, ex_t), "calc|share|irxls|kr|E|EV", "차종", "%", "IR 엑셀", [],
                     "국내공장 수출 중 전기차", 1)
    krv = reg.get("기아_RV내수")
    if suv is not None and krv is not None:
        n += reg.add("현대기아_SUV내수", _sum([suv, krv]), "calc|sum|news|hmc|RV+GV|kia|RV", "차종", "대", "계산", ["yoy"],
                     "현대차 SUV + 기아 RV 국내 판매")
    ev = _sum([reg.get("전기차수출"), reg.get("하이브리드차수출"), reg.get("PHEV수출")])
    if ev is not None:
        n += reg.add("친환경차수출", ev, "calc|sum|trade|870380+870340+870360", "차종", "백만달러", "계산", ["yoy", "3m_yoy"],
                     "전기차 + 하이브리드 + PHEV 수출액 (HS 2022 기준)")
        n += reg.add("전기차수출비중", _ratio(reg.get("전기차수출"), reg.get("승용차수출")),
                     "calc|share|trade|870380|8703", "차종", "%", "계산", ["diff12"], "전기차 수출 / 승용차 수출", 1)
    return n


def build_price(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    try:
        import FinanceDataReader as fdr
    except ImportError:
        raw.note("price", "-", "skip", "FinanceDataReader 미설치 (pip install finance-datareader)")
        return 0
    n = 0
    for name, sym, grp in cfg.get("PRICE_SPECS", PRICE_SPECS):
        try:
            px = fdr.DataReader(sym, raw.start_fetch + "-01")
            s = px["Close"].astype(float)
            s = s.groupby(s.index.map(_month_end)).last()
            k = reg.add(name, s, f"fdr|{sym}", "주가", "원", f"FDR {sym}", ["yoy"], f"월말 종가 ({grp})")
            n += k
            raw.note("price", name, "ok" if k else "empty", sym)
        except Exception as ex:  # noqa: BLE001
            raw.note("price", name, "fail", f"{sym} {type(ex).__name__}: {ex}")
    return n


# =============================================================================
# 4. 실행 / 저장
# =============================================================================
COLLECTORS = ["output", "sales", "tire", "ev", "mix", "price"]


def build_auto_indicators(cfg: dict, engine=None, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """cfg: START, END, ENABLE{output,sales,tire,ev,mix,price}, API_FILL{ecos,customs,fred,auto},
    WRITE_RAW_BACK, DRY_RUN, 키(ECOS_KEY, CUSTOMS_KEY, FRED_KEY), MANUAL_CSV, CACHE_DIR, AUTO_SOURCES, *_SPECS"""
    engine = engine or get_engine(cfg.get("DB_URL"))
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    detail: List[dict] = []
    raw = Raw(engine, cfg, detail)
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    runs = {"output": lambda: build_output(reg, raw, cfg), "sales": lambda: build_sales(reg, raw, cfg),
            "tire": lambda: build_tire(reg, raw, cfg), "ev": lambda: build_ev(reg, raw, cfg),
            "mix": lambda: build_mix(reg, raw, cfg), "price": lambda: build_price(reg, raw, cfg)}
    log = []
    for src in COLLECTORS:
        if not enable.get(src, False):
            log.append({"source": src, "status": "skip", "series": 0, "sec": 0.0, "message": "비활성"})
            continue
        t0 = time.time()
        if verbose:
            print(f"[{src}] 시작")
        n0 = len(detail)
        try:
            k = runs[src]()
            fails = [d for d in detail[n0:] if d["status"] == "fail"]
            st = ("partial" if fails else "ok") if k else ("fail" if fails else "empty")
            msg = "; ".join(f"{d['name']}: {d['note']}" for d in fails[:3])
        except Exception as ex:  # noqa: BLE001
            k, st, msg = 0, "fail", f"{type(ex).__name__}: {ex}"
        sec = round(time.time() - t0, 1)
        log.append({"source": src, "status": st, "series": k, "sec": sec, "message": msg})
        if verbose:
            print(f"[{src}] {st} series={k} {sec}s {msg[:200]}")
    # 대시보드용 원자료: 차종별 (최근 3년)
    rawd = pd.DataFrame(columns=["series_id", "period_end", "value", "name"])
    if raw._auto is not None and len(raw._auto):
        d = raw._auto[raw._auto["series_id"].astype(str).str.contains(r"^news\|(?:hmc|kia)\|MODEL\||^irxls\|(?:kr|us|eu)\|.*\|M\|",
                                                                    regex=True)]
        d = d[d["period_end"] >= pd.Timestamp.today() - pd.DateOffset(years=3)]
        nm = dict(zip(raw._auto_info["series_id"], raw._auto_info["name"])) if raw._auto_info is not None and len(raw._auto_info) else {}
        grp = dict(zip(raw._auto_info["series_id"], raw._auto_info["grp"])) if raw._auto_info is not None and len(raw._auto_info) else {}
        rawd = d.assign(name=d["series_id"].map(nm).fillna(d["series_id"]),
                        grp=d["series_id"].map(grp).fillna("")).sort_values(["series_id", "period_end"])
    return {"long": reg.long_df(), "meta": reg.meta_df(), "log": pd.DataFrame(log),
            "log_detail": pd.DataFrame(detail, columns=["source", "name", "status", "note"]),
            "raw": rawd.reset_index(drop=True), "manual": manual_status(cfg)}


def setup_universal_paths() -> Optional[Path]:
    for start in (Path.cwd(), HERE):
        for parent in [start, *start.parents]:
            if (parent / "DATA").exists():
                for p in (str(parent), str(parent / "DATA")):
                    if p not in sys.path:
                        sys.path.insert(0, p)
                return parent
    return None


def load_keys(cfg: dict) -> dict:
    """DATA/KEYS.py 의 KEYS 에서 키를 채운다 (cfg 에 직접 넣은 값이 우선)."""
    try:
        setup_universal_paths()
        from DATA.KEYS import KEYS  # type: ignore
    except Exception:  # noqa: BLE001
        try:
            from KEYS import KEYS  # type: ignore
        except Exception:  # noqa: BLE001
            KEYS = {}
    pick = lambda *names: next((KEYS.get(n) for n in names if KEYS.get(n)), None)
    cfg.setdefault("ECOS_KEY", pick("ECOS_API_KEY", "BOK", "ECOS"))
    cfg.setdefault("CUSTOMS_KEY", pick("CUSTOMS", "ODPD"))
    cfg.setdefault("FRED_KEY", pick("FRED", "FRED_API_KEY"))
    return cfg


def get_engine(db_url: Optional[str] = None):
    from sqlalchemy import create_engine
    if db_url:
        return create_engine(db_url)
    setup_universal_paths()
    import config  # DATA/config.py
    return config.get_engine(config.get_db_info())


def latest_snapshot(long_df: pd.DataFrame, meta: pd.DataFrame, since: str = "2010-01-01") -> pd.DataFrame:
    rows = []
    mi = meta.set_index("name")
    for name, g in long_df.groupby("name"):
        s = pd.Series(g["value"].values, index=pd.DatetimeIndex(pd.to_datetime(g["period_end"]))).sort_index()
        h = s[s.index >= pd.Timestamp(since)]
        if h.empty:
            continue
        yago = s.get(_month_end(s.index[-1] - pd.DateOffset(years=1)), np.nan)
        rows.append({"category": mi.loc[name, "category"], "name": name, "star": int(mi.loc[name, "star"]),
                     "unit": mi.loc[name, "unit"], "last_period": s.index[-1].strftime("%Y-%m"), "last": s.iloc[-1],
                     "1y_ago": yago, "pctile_since": round(float((h <= s.iloc[-1]).mean() * 100), 0),
                     "median_since": h.median(), "n_obs": len(h), "series_key": mi.loc[name, "series_key"]})
    if not rows:
        return pd.DataFrame(columns=["category", "name", "star", "unit", "last_period", "last", "1y_ago",
                                     "pctile_since", "median_since", "n_obs", "series_key"])
    return pd.DataFrame(rows).sort_values(["category", "name"]).reset_index(drop=True)


def manual_status(cfg: dict) -> pd.DataFrame:
    """수동 입력 항목별로 값이 몇 개, 언제까지 있는지."""
    raw = Raw.__new__(Raw)
    raw.cfg, raw.log, raw._manual = cfg, [], None
    m = raw.manual()
    rows = []

    def add(cat, ser, unit, star, desc):
        g = m[m["series"] == ser]
        rows.append({"범주": cat, "series": ser, "단위": unit, "핵심": "★" if star else "", "값 개수": len(g),
                     "처음": g["period_end"].min().strftime("%Y-%m-%d") if len(g) else "",
                     "마지막": g["period_end"].max().strftime("%Y-%m-%d") if len(g) else "", "설명": desc})
    for name, sids, star, cat, desc, man in IR_SPECS:
        if man:
            add(cat, man, "대", star, f"{desc}. IR 엑셀(_ir_files)이 없는 달만 쓰임")
    for ser, name, unit, how, der, star, cat, desc in MANUAL_SPECS:
        add(cat, ser, unit, star, desc)
    for name, sid, unit, der, star, cat, desc, man in AUTO_SPECS:
        if man:
            add(cat, man, "만대", star, f"동방재부 {sid} 가 비거나 짧을 때 보충")
    return pd.DataFrame(rows)


def preflight(engine, cfg: dict) -> pd.DataFrame:
    """실행 전 점검 (DB 는 읽기만)."""
    raw = Raw(engine, cfg, [])
    out = []

    def rec(src, check, status, detail=""):
        out.append({"source": src, "check": check, "status": status, "detail": str(detail)[:300]})

    try:
        if raw.has(T_TRADE):
            hs_all = sorted({h for _, hl, *_ in TRADE_SPECS for h in hl})
            for hs in hs_all:
                d = raw._trade_db(hs)
                rec("customs", f"HS {hs}", "OK" if len(d) else "WARN",
                    f"{d.index.min():%Y-%m}~{d.index.max():%Y-%m} ({len(d)}개월)" if len(d) else
                    "DB 에 없음 -> 엔진이 관세청 API 로 보충 (수출입 V7 목록에 추가 권장)")
        else:
            rec("customs", T_TRADE, "WARN", "표 없음 -> 관세청 API 로만 받음")
        if raw.has(T_FRED):
            col = {c.lower(): c for c in raw.cols(T_FRED)}
            a = col.get("series_id") or col.get("series")
            for _, sid, *_ in FRED_SPECS:
                try:
                    d = raw.q(f"SELECT COUNT(*) AS n FROM {T_FRED} WHERE {a} = :s", s=sid)
                    k = int(d["n"].iloc[0])
                except Exception:  # noqa: BLE001
                    k = 0
                rec("fred", sid, "OK" if k else "WARN", f"DB {k}행" if k else "DB 에 없음 -> FRED API/CSV 로 받음")
        else:
            rec("fred", T_FRED, "WARN", "표 없음 -> FRED API/CSV 로 받음")
        if raw.has(T_AUTO):
            d = raw.q(f"SELECT series_id, MAX(period_end) m, COUNT(*) n FROM {T_AUTO} GROUP BY series_id")
            src = d["series_id"].str.split("|").str[0]
            for s, g in d.groupby(src):
                rec("auto", s, "OK", f"시리즈 {len(g)}개, {int(g['n'].sum()):,}행, 최근 {g['m'].max()}")
        else:
            rec("auto", T_AUTO, "WARN", "표 없음 -> 엔진이 처음 실행 때 수집기로 만든다 (IR 공시 첫 훑기 약 5분)")
        ok = find_module("auto_sales_collector_v", _sibling_dirs())
        rec("auto", "수집기", "OK" if ok else "FAIL", (ok or "auto_sales_collector_v1") + (".py 있음" if ok else ".py 없음"))
        p = Path(cfg.get("MANUAL_CSV") or HERE / MANUAL_CSV)
        if p.exists():
            ms = manual_status(cfg)
            filled = ms[ms["값 개수"] > 0]
            rec("manual", MANUAL_CSV, "OK" if len(filled) else "WARN",
                f"{len(filled)}/{len(ms)} 항목 입력됨" + ("" if len(filled) else " (양식만 있음 -> 리포트에서 옮겨 적기)"))
        else:
            rec("manual", MANUAL_CSV, "WARN", "파일 없음")
    except Exception as ex:  # noqa: BLE001
        rec("db", "조회", "FAIL", f"{type(ex).__name__}: {ex}")
    for k, nm, why in [("ECOS_KEY", "ECOS", "자동차 생산·출하·재고 지수 비게 됨"),
                       ("CUSTOMS_KEY", "관세청", "DB 에 없는 HS 는 비게 됨"), ("FRED_KEY", "FRED", "키 없이 fredgraph.csv 로 받음")]:
        rec("keys", nm, "OK" if cfg.get(k) else "WARN", "있음" if cfg.get(k) else f"없음 ({why})")
    return pd.DataFrame(out)


OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Auto_Industry"


def default_out_dir() -> Path:
    import os
    nb = Path(r"C:\Users\82108\OneDrive")
    if nb.exists():
        return nb / OUTPUT_SUBDIR
    for env in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        root = os.environ.get(env)
        if root and Path(root).exists():
            return Path(root) / OUTPUT_SUBDIR
    home = Path.home() / "OneDrive"
    return home / OUTPUT_SUBDIR if home.exists() else HERE / "output"


def _store_module():
    name = find_module("industry_indicator_store_v", _sibling_dirs())
    if name is None:
        raise ImportError("industry_indicator_store_v1.py 를 찾지 못했습니다 (이 폴더 또는 1_Cosmetic 폴더)")
    return importlib.import_module(name)


def save_outputs(result: Dict[str, pd.DataFrame], out_dir: Optional[Path] = None, tag: Optional[str] = None,
                 engine=None, save_db: bool = True) -> Dict[str, Path]:
    """CSV 6종 (series, meta, snapshot, raw, manual, log) + 공용 저장소 DB (중복 방지)."""
    out_dir = Path(out_dir or default_out_dir())
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = tag or _dt.date.today().strftime("%Y%m%d")
    paths = {k: out_dir / f"{FILE_PREFIX}_{k}_{tag}.csv" for k in ("series", "meta", "snapshot", "raw", "manual", "log")}
    long_df = result["long"].copy()
    long_df["period_end"] = pd.to_datetime(long_df["period_end"]).dt.strftime("%Y-%m-%d")
    long_df[LONG_COLS].to_csv(paths["series"], index=False, encoding="utf-8-sig")
    result["meta"].to_csv(paths["meta"], index=False, encoding="utf-8-sig")
    latest_snapshot(result["long"], result["meta"]).to_csv(paths["snapshot"], index=False, encoding="utf-8-sig")
    result.get("raw", pd.DataFrame()).to_csv(paths["raw"], index=False, encoding="utf-8-sig")
    result.get("manual", pd.DataFrame()).to_csv(paths["manual"], index=False, encoding="utf-8-sig")
    log = pd.concat([result["log"].assign(level="source"), result["log_detail"].assign(level="detail")],
                    ignore_index=True, sort=False)
    log.to_csv(paths["log"], index=False, encoding="utf-8-sig")
    if save_db and engine is not None and len(result["long"]):
        st = _store_module().IndicatorStore(engine)
        st.ensure_tables()
        result["db_report"] = st.save(INDUSTRY, result["long"], result["meta"])
    return paths


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="자동차·전기차 업종 지표 생성 (DB 우선, API·크롤링 보충, 공용 저장소 저장)")
    ap.add_argument("--start", default="2010-01")
    ap.add_argument("--out", default=None)
    ap.add_argument("--db-url", default=None, help="다른 DB (테스트: sqlite:///test.db)")
    ap.add_argument("--dry-run", action="store_true", help="DB 에 아무것도 쓰지 않음 (CSV 만)")
    ap.add_argument("--no-api", action="store_true", help="API·크롤링 끄기 (DB 에 있는 것만)")
    a = ap.parse_args()
    cfg = {"START": a.start, "DB_URL": a.db_url, "DRY_RUN": a.dry_run}
    if a.no_api:
        cfg["API_FILL"] = {"ecos": False, "customs": False, "fred": False, "auto": False}
        cfg["ENABLE"] = {k: True for k in COLLECTORS if k != "price"}
    load_keys(cfg)
    eng = get_engine(a.db_url)
    res = build_auto_indicators(cfg, eng)
    ps = save_outputs(res, a.out, engine=eng, save_db=not a.dry_run)
    for k, p in ps.items():
        print(f"{k:<10} {p}")
