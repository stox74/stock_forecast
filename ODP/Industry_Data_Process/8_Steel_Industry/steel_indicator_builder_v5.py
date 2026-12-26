# -*- coding: utf-8 -*-
"""
steel_indicator_builder_v5.py -- 철강 업종 지표 생성기 (v5, 2026-12-26)

v5 변경 (대시보드에서 합금강 단가 7만~10만 USD/톤, 강관 단가 1만~3만 USD/톤 이 섞여 다른 선이 바닥에 붙던 문제)
  - 수출입 단가 = 금액 / 중량 을 HS 여러 개 합으로 계산할 때, 그 달에 중량이 없는(또는 0인) HS 의 금액은 빼고 계산.
    v4 는 금액은 모두 더하고 중량은 있는 HS 만 더해 단가가 몇십 배로 부풀 수 있었음
  - 그 달에 빠진 HS(행이 없거나 중량이 없음)의 평소 금액 비중이 10% 를 넘으면 그 달 단가는 비움 (구성이 바뀐 단가를 막음, cfg PRICE_MIN_COVERAGE)
  - 철강 제품(HS 72·73, 페로합금 7202 제외) 단가는 150~10,000 USD/톤 밖이면 버림 (cfg PRICE_BANDS 로 지표별 지정)
    그다음 최근 36개월 중앙값의 1/3.5 ~ 3.5 배 밖도 버림 (긴 기간 단위가 틀린 구간)
  - 버린 달 수와 이유를 수집 로그(log_detail)에 남김. diagnose_trade_prices(): HS 별·연도별 금액·중량·단가와 DB/API 출처 표

v4 변경 (Base_Metal_download_v4 실행 결과 반영)
  - v4 KOMIS DB 의 유연탄은 MNRL0032_783 Thermal Coal(연료탄, 주간) 하나뿐 -> 유연탄가격은 원료탄(Coking)이 있으면 원료탄,
    없으면 연료탄으로 대신하고 출처에 적음. 이때 '연료탄가격' 은 같은 시리즈라 따로 만들지 않음
  - 안내 문구: Base_Metal_download_v6 (철광석 '철' 코드 자동 탐색, 유연탄 가격기준 전부 수집)

v3 변경
  - 철강_철광석가격 = KOMIS 철광석 (광종명 '철', Iron Ore Fines Australian 62%min CNF China, USD/dt) 월평균.
    KOMIS 가 없는 달만 FRED IMF PIORECRUSDM 로 채움 (Base_Metal_download_v6 가 철광석을 받음)
  - 철강_유연탄가격 = KOMIS 유연탄 원료탄(Coking Coal) 기준. 연료탄(Thermal Coal)은 따로 '연료탄가격'
  - 고철 수입가: 관세청 HS 7204 (전체, 지표상회 기준) + HS 720449 (기타 철스크랩, 스테인리스 제외) 비교용
  - FRED 미국 철강 PPI 확대: WPU101 철강, WPU1017 강재, WPU101704 열연 봉·후판·형강, WPU101706 강관,
    WPU101707 냉연(끊기면 WPU10170710), PCU331110331110 제철소, WPU1012 고철. 'A|B' 는 최근 값이 있는 쪽을 씀
  - 중국 철강 데이터는 애널리스트 자료(수동 입력) 전까지 공란: 중국 선물 수집·선물 파생 지표 기본 끔
    (cfg CHINA_FUTURES = True 로 다시 켬). 리그 수 수집은 그대로

v2 (2026-12-25)

v2 변경 (버그 수정)
  - KOMIS 값 열 이름: Base_Metal_download_v4 의 값 열은 price 인데 v1 은 value 를 읽어 KOMIS 지표(유연탄·아연·니켈)가 비었음.
    price(없으면 value)를 읽고, 광종코드(유연탄 MNRL0032, 아연 0023, 니켈 0002)로 바로 찾음
  - ECOS: 표 이름 자동 탐색이 '생산지수' 로 전산업생산지수(901Y033)를 잘못 고르던 문제 -> ecos_catalog_v3 로 확인한 코드 고정 (ECOS_FIXED)
    1차 금속 생산·출하·재고 901Y032/I11ACO/1·3·5 (ECOS 에 1차 철강 단독 지수 없음, 이름을 1차금속_* 로 바꿈),
    1차 철강 가동률 901Y035/I32AM1/I11B (추가), 생산자물가 404Y014 철강1차제품 3071AA·열연강판 307125AA·철근및봉강 307121AA·
    철강관 307127AA, 수입물가 401Y015 철광석 201211AA·유연탄 201112AA (원화 W). 냉연·기계류만 이름 자동 탐색 유지
  - 자동 탐색에서 못 찾은 결과(null 캐시)를 다시 찾음

기준: 지표상회 업종지표 8.철강
  가격     : ★열연-철광석(3M lag), ★중국 열연 단가, 열연·냉연·철근·합금강·아연도·컬러·선재·강관·와이어로프 단가,
             ★철근-고철, 합금강-고철, 컬러-냉연, 페로바나듐·전극봉 수입가, ★철강 PPI
  생산·수요 : ★중국·한국 조강생산, 열연·철근·★강관 생산량, ★건설수주, 기계류 내수출하, 가전 판매, ★RIG 수
  원재료   : ★철광석, ★유연탄, 고철 수입가
  중국     : 가동률·열연 재고·철근 재고 (수동), 열연·철근·철광석·원료탄·코크스 선물(동방재부, 무료 대체)
  수출입   : ★강관 수출(전체·미국), 와이어로프·컬러강판 수출, 열연·철근·고철 수입 중량
형식: 다른 업종 엔진과 같은 long (name, period_end, value) + meta. 반환 dict long/meta/log/log_detail/raw/manual

원칙: 'DB 먼저, 없을 때만 API·크롤링', 계산 결과는 공용 저장소(kr_industry_indicator_*)에 레시피 키로 한 벌만
  관세청 품목   korea_monthly_trade_data (수출입 V7) 먼저 (expDlr/expWgt/impDlr/impWgt). 없거나 2개월 넘게 뒤처진 HS 만
                data.go.kr Itemtrade API 보충 (_cache/trade4_*.csv). 단가 = 금액/중량 (USD/톤)
  관세청 국가별 kr_customs_trade_country_monthly (kcs_country_trade_v1) 먼저, 없으면 nitemtrade API (_cache/tradec_*.csv)
  FRED          us_fred_data 먼저, 없으면 FRED API 또는 fredgraph.csv: PIORECRUSDM(철광석), WPU101(철강 PPI) 등
  ECOS          통계표·항목 이름으로 코드 자동 탐색: 1차철강 생산·출하·재고 지수, 철강 생산자물가, 철광석·유연탄 수입물가, 기계류 내수출하
  KOMIS         kr_komis_mineral_price (Base_Metal_download): 유연탄, 철광석, 아연, 니켈 (설명표에서 이름으로 찾음)
  worldsteel    gl_worldsteel_crude_steel_monthly (worldsteel_crude_steel_v1): 중국·한국·세계 조강
  KOSIS         kr_kosis_data: 건설수주(DT_1G1B002), 소매판매 가전(DT_1K41012), 품목별 생산량(등록돼 있으면 열연·철근·강관)
  시장 원자료   gl_steel_market (steel_market_collector_v1): 중국 철강 선물 일봉, Baker Hughes 리그 수. 오래되면 엔진이 수집기 실행
  수동 입력     steel_manual_input_v1.csv: 중국 열연 현물가·가동률·재고, 철강협회 생산량, 리그 수 과거치, 조강 보충
  주가          FinanceDataReader 월말 종가

★ = 지표상회 8.철강 표에 이름이 나온 핵심 지표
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
INDUSTRY = "철강"
FILE_PREFIX = "steel"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "series_key", "category", "unit", "source", "freq", "description", "star", "grp",
             "jipyo_name", "sort_order"]
MANUAL_CSV = "steel_manual_input_v1.csv"
T_TRADE = "korea_monthly_trade_data"
T_TRADE_C = "kr_customs_trade_country_monthly"
T_TRADE_CI = "kr_customs_trade_country_info"
T_FRED = "us_fred_data"
T_KOMIS_I, T_KOMIS_D = "kr_komis_mineral_price_info", "kr_komis_mineral_price"
T_WS = "gl_worldsteel_crude_steel_monthly"
T_KOSIS_I, T_KOSIS_D = "kr_kosis_series_info", "kr_kosis_data"
T_MKT = "gl_steel_market"
ECOS_BASE = "https://ecos.bok.or.kr/api"
CUSTOMS_URL = "http://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"
CUSTOMS_C_URL = "http://apis.data.go.kr/1220000/nitemtrade/getNitemtradeList"
CHINA_FUTURES = False   # True = 중국 선물(동방재부) 수집·파생 지표. 기본은 애널리스트 자료 입력 전까지 공란
MKT_STALE_DAYS = 4            # 중국 선물 일봉이 이보다 오래되면 수집기 실행
TRADE_STALE_MONTHS = 2        # DB 관세청 값이 지난달보다 이만큼 넘게 뒤처지면 API 보충
TRADE_COLS = ["exp_usd", "exp_kg", "imp_usd", "imp_kg"]

# =============================================================================
# 0. 지표 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
CATS = ["가격·스프레드", "생산·수요", "원재료", "중국", "수출입"]
# 관세청 품목: name, HS 목록(합), 측정(exp_amt 백만달러, exp_price/imp_price USD/톤, imp_wgt/exp_wgt 천톤), derive, star, 범주, 설명
TRADE_SPECS = [
    ("열연_단가", ["7208"], "exp_price", ["yoy"], 1, "가격·스프레드", "HS 7208 열간압연 평판압연제품 수출단가 (지표상회 열연_단가(한))"),
    ("열연_수입단가", ["7208"], "imp_price", ["yoy"], 0, "가격·스프레드", "HS 7208 열연 수입단가 (중국·일본산)"),
    ("냉연_단가", ["7209"], "exp_price", ["yoy"], 0, "가격·스프레드", "HS 7209 냉간압연 평판압연제품 수출단가"),
    ("철근_단가", ["721420"], "exp_price", ["yoy"], 1, "가격·스프레드", "HS 7214.20 철근(이형봉강) 수출단가"),
    ("합금강_단가", ["7225", "7226"], "exp_price", ["yoy"], 0, "가격·스프레드", "HS 7225+7226 합금강 평판압연 수출단가"),
    ("아연도강판_단가", ["721030", "721049"], "exp_price", ["yoy"], 0, "가격·스프레드", "HS 7210.30(전기아연도)+7210.49(용융아연도)"),
    ("컬러강판_단가", ["721070"], "exp_price", ["yoy"], 0, "가격·스프레드", "HS 7210.70 도장·플라스틱 피복 강판 수출단가"),
    ("선재_단가", ["7213"], "exp_price", ["yoy"], 0, "가격·스프레드", "HS 7213 선재 수출단가"),
    ("강관_단가", ["7304", "7305", "7306"], "exp_price", ["yoy"], 0, "가격·스프레드", "HS 7304(무계목)+7305(대구경)+7306(기타) 강관 수출단가"),
    ("와이어로프_단가", ["731210"], "exp_price", ["yoy"], 0, "가격·스프레드", "HS 7312.10 강철 연선·로프 수출단가"),
    ("페로바나듐_수입가", ["720292"], "imp_price", ["yoy"], 0, "원재료", "HS 7202.92 페로바나듐 수입단가 (특수강·철근 첨가제)"),
    ("전극봉_수입가", ["854511"], "imp_price", ["yoy"], 0, "원재료", "HS 8545.11 노(爐)용 흑연전극 수입단가 (전기로 원가)"),
    ("고철_수입가", ["7204"], "imp_price", ["yoy"], 1, "원재료", "HS 7204 철스크랩 수입단가 (전기로 원료, 지표상회 고철(철스크랩)_수입가)"),
    ("고철_수입가_기타", ["720449"], "imp_price", ["yoy"], 0, "원재료", "HS 720449 기타 철스크랩 수입단가 (중량 고철 등, 스테인리스·합금강 스크랩 제외)"),
    ("철광석_수입가", ["2601"], "imp_price", ["yoy"], 0, "원재료", "HS 2601 철광석 수입단가 (CFR, 국내 도착가)"),
    ("원료탄_수입가", ["270112"], "imp_price", ["yoy"], 0, "원재료", "HS 2701.12 역청탄 수입단가 (원료탄은 HSK 2701.12-1000, 10자리면 TRADE_HS_OVERRIDE)"),
    ("열연_수입중량", ["7208"], "imp_wgt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7208 열연 수입 중량"),
    ("철근_수입중량", ["721420"], "imp_wgt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7214.20 철근 수입 중량"),
    ("고철_수입중량", ["7204"], "imp_wgt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7204 철스크랩 수입 중량"),
    ("강관수출", ["7304", "7305", "7306"], "exp_amt", ["yoy", "3m_yoy"], 1, "수출입", "강관 수출금액 (7304+7305+7306)"),
    ("와이어로프수출", ["731210"], "exp_amt", ["yoy"], 0, "수출입", "HS 7312.10 와이어로프 수출금액"),
    ("컬러강판수출", ["721070"], "exp_amt", ["yoy"], 0, "수출입", "HS 7210.70 컬러강판 수출금액"),
    ("열연수출", ["7208"], "exp_amt", ["yoy"], 0, "수출입", "HS 7208 열연 수출금액"),
]
# 관세청 국가별: name, HS 목록, 국가코드, 측정, derive, star, 범주, 설명
COUNTRY_SPECS = [
    ("강관수출_미국", ["7304", "7305", "7306"], "US", "exp_amt", ["yoy", "3m_yoy"], 1, "수출입",
     "강관 대미 수출금액 (유정용 강관 OCTG 포함, 리그 수와 함께 봄)"),
    ("열연수입_중국", ["7208"], "CN", "imp_wgt", ["yoy"], 0, "수출입", "중국산 열연 수입 중량"),
    ("열연수입_일본", ["7208"], "JP", "imp_wgt", ["yoy"], 0, "수출입", "일본산 열연 수입 중량"),
]
# FRED: name, series_id, 단위, derive, star, 범주, 설명
FRED_SPECS = [
    ("미국_철강PPI", "WPU101", "1982=100", ["yoy"], 1, "가격·스프레드", "미국 PPI 철강 (Iron and steel)"),
    ("미국_강재PPI", "WPU1017", "1982=100", ["yoy"], 1, "가격·스프레드", "미국 PPI 강재 (Steel mill products)"),
    ("미국_열연봉형강PPI", "WPU101704", "1982=100", ["yoy"], 0, "가격·스프레드", "미국 PPI 열연 봉강·후판·형강 (Hot rolled bars, plates, shapes)"),
    ("미국_강관PPI", "WPU101706", "1982=100", ["yoy"], 0, "가격·스프레드", "미국 PPI 강관 (Steel pipe and tube), 한국 강관 대미 수출과 비교"),
    ("미국_냉연PPI", "WPU101707|WPU10170710", "1982=100", ["yoy"], 0, "가격·스프레드", "미국 PPI 냉연 강판 (Cold rolled sheet and strip)"),
    ("미국_제철소PPI", "PCU331110331110", "1982=100", ["yoy"], 0, "가격·스프레드", "미국 PPI 제철소·합금철 산업 (Iron and steel mills)"),
    ("미국_고철PPI", "WPU1012", "1982=100", ["yoy"], 0, "원재료", "미국 PPI 철스크랩"),
    ("호주석탄가격", "PCOALAUUSDM", "USD/톤", ["yoy"], 0, "원재료", "IMF 호주 석탄 (일반탄, 유연탄 대용)"),
    ("미국_시추생산지수", "IPN213111N", "2017=100", ["yoy"], 1, "생산·수요",
     "미국 산업생산 원유·가스정 시추 (리그 수 대체, 과거 전체 자동). 강관(OCTG) 수요"),
    ("WTI", "DCOILWTICO", "USD/배럴", ["yoy"], 0, "생산·수요", "WTI 원유 (리그 수를 3~6개월 앞섬)"),
    ("위안달러", "DEXCHUS", "CNY/USD", [], 0, "중국", "위안/달러 환율 (중국 가격 달러 환산용)"),
]
# ECOS 자동 탐색: name, 통계표 이름 말, 항목 이름 말, 2차 항목 말, 단위, derive, star, 범주, 설명
ECOS_FIND_SPECS = [
    ("1차금속_생산지수", ["생산", "출하", "재고"], ["1차금속"], None, "2020=100", ["yoy", "3m_yoy"], 0, "생산·수요",
     "광공업 생산지수 1차 금속 (철강+비철, 원지수. ECOS 에 1차 철강 단독 지수 없음)"),
    ("1차금속_출하지수", ["생산", "출하", "재고"], ["1차금속"], None, "2020=100", ["yoy", "3m_yoy"], 0, "생산·수요",
     "출하지수 1차 금속 (원지수)"),
    ("1차금속_재고지수", ["생산", "출하", "재고"], ["1차금속"], None, "2020=100", ["yoy"], 0, "생산·수요",
     "재고지수 1차 금속 (원지수)"),
    ("1차철강_가동률지수", ["가동률"], ["1차철강"], None, "2020=100", ["yoy", "diff12"], 0, "생산·수요",
     "제조업 가동률지수 1차 철강 제조업 (원지수)"),
    ("철강_PPI", ["생산자물가지수"], ["제1차철강제품", "1차철강제품", "1차철강"], None, "2020=100", ["yoy"], 1, "가격·스프레드",
     "생산자물가 1차 철강제품 (지표상회 철강 PPI)"),
    ("열연_PPI", ["생산자물가지수"], ["열연강대", "열간압연강대", "열연강판"], None, "2020=100", ["yoy"], 0, "가격·스프레드",
     "생산자물가 열연강대"),
    ("냉연_PPI", ["생산자물가지수"], ["냉연강판", "냉간압연강판", "냉연강대"], None, "2020=100", ["yoy"], 0, "가격·스프레드",
     "생산자물가 냉연강판"),
    ("철근_PPI", ["생산자물가지수"], ["철근"], None, "2020=100", ["yoy"], 0, "가격·스프레드", "생산자물가 철근"),
    ("강관_PPI", ["생산자물가지수"], ["강관"], None, "2020=100", ["yoy"], 0, "가격·스프레드", "생산자물가 강관"),
    ("철광석_수입물가", ["수입물가지수"], ["철광석"], None, "2020=100", ["yoy"], 0, "원재료", "수입물가 철광석 (원화)"),
    ("유연탄_수입물가", ["수입물가지수"], ["유연탄", "석탄"], None, "2020=100", ["yoy"], 0, "원재료", "수입물가 유연탄 (원화)"),
    ("기계류_내수출하지수", ["내수출하지수"], ["기계류", "총지수"], None, "2020=100", ["yoy", "3m_yoy"], 0, "생산·수요",
     "기계류 내수출하지수 (설비투자 대용)"),
]
# ECOS 코드 고정 (ecos_catalog_v3 항목목록으로 확인, 2026-12-25): name -> (통계표, 1번 항목[, 2번 항목])
ECOS_FIXED = {
    "1차금속_생산지수": ("901Y032", "I11ACO", "1"), "1차금속_출하지수": ("901Y032", "I11ACO", "3"),
    "1차금속_재고지수": ("901Y032", "I11ACO", "5"), "1차철강_가동률지수": ("901Y035", "I32AM1", "I11B"),
    "철강_PPI": ("404Y014", "3071AA"), "열연_PPI": ("404Y014", "307125AA"), "철근_PPI": ("404Y014", "307121AA"),
    "강관_PPI": ("404Y014", "307127AA"), "철광석_수입물가": ("401Y015", "201211AA", "W"), "유연탄_수입물가": ("401Y015", "201112AA", "W"),
}
# KOMIS 광종코드 (Base_Metal_download_v4): 없으면 이름으로 찾음
KOMIS_CODES = {"유연탄가격": "MNRL0032", "연료탄가격": "MNRL0032", "아연가격": "MNRL0023", "니켈가격": "MNRL0002"}
# 철광석 광종코드는 KOMIS 가 공개하지 않아 Base_Metal_download_v6 가 찾아 넣음 -> 엔진은 광종명 '철' 로 찾는다
# KOMIS: name, 이름 말(설명표에서 찾음), 단위, derive, star, 범주, 설명
# (이름, 광종명 후보, 가격기준 키워드, 단위, 파생, ★, 분류, 설명, KOMIS 없는 달을 채울 FRED)
KOMIS_SPECS = [
    ("철광석가격", ["철", "철광석"], ["Iron Ore"], "USD/톤", ["yoy"], 1, "원재료",
     "KOMIS 철광석 호주 분광 62% CNF 중국 월평균 (지표상회 철강_철광석가격, USD/dt)", "PIORECRUSDM"),
    ("유연탄가격", ["유연탄"], ["Coking", "*"], "USD/톤", ["yoy"], 1, "원재료",
     "KOMIS 유연탄 월평균 (지표상회 철강_유연탄가격). 원료탄(Coking Coal) 우선, 없으면 연료탄", None),
    ("연료탄가격", ["유연탄"], ["Thermal"], "USD/톤", ["yoy"], 0, "원재료", "KOMIS 유연탄 연료탄(Thermal Coal) 월평균 (참고)", None),
    ("아연가격", ["아연"], [], "USD/톤", ["yoy"], 0, "원재료", "KOMIS 아연 LME (아연도·컬러강판 원가)", None),
    ("니켈가격", ["니켈"], [], "USD/톤", ["yoy"], 0, "원재료", "KOMIS 니켈 LME (스테인리스 원가)", None),
]
# worldsteel: name, 국가 이름 말, star, 수동 보충 series, 설명
WS_SPECS = [
    ("중국_조강생산", ["china", "중국"], 1, "CN_조강생산", "worldsteel 월간 조강생산 중국 (백만톤)"),
    ("한국_조강생산", ["southkorea", "korea", "한국"], 1, "KR_조강생산", "worldsteel 월간 조강생산 한국 (백만톤)"),
    ("세계_조강생산", ["world", "total", "세계"], 0, None, "worldsteel 70개국 합계 (백만톤)"),
]
# KOSIS (DB): name, 통계표(None = 전체), 필수 말 {열: [말]}, 단위(None = 설명표), derive, star, 범주, 설명, 수동 보충
KOSIS_SPECS = [
    ("건설수주액", "DT_1G1B002", {}, None, ["yoy", "3m_yoy"], 1, "생산·수요", "건설수주 총계 (경상, 발주자·공종 계)", None),
    ("가전_소매판매지수", "DT_1K41012", {"c1_name": ["가전제품", "가전"]}, None, ["yoy", "3m_yoy"], 0, "생산·수요",
     "소매판매액지수 가전제품 (불변, 가전제품판매액 대용)", None),
    ("열연_생산량", None, {"c1_name": ["열간압연강판", "열연강판", "열간압연강대"], "itm_name": ["생산"]}, "천톤",
     ["yoy", "3m_yoy"], 0, "생산·수요", "품목별 광공업 생산량 열연 (KOSIS 등록 시) 또는 철강협회 수동", "KOSA_열연생산"),
    ("철근_생산량", None, {"c1_name": ["철근"], "itm_name": ["생산"]}, "천톤", ["yoy", "3m_yoy"], 0, "생산·수요",
     "품목별 광공업 생산량 철근 또는 철강협회 수동", "KOSA_철근생산"),
    ("강관_생산량", None, {"c1_name": ["강관"], "itm_name": ["생산"]}, "천톤", ["yoy", "3m_yoy"], 1, "생산·수요",
     "품목별 광공업 생산량 강관 또는 철강협회 수동", "KOSA_강관생산"),
]
# 시장 원자료 (gl_steel_market): name, series_id, 단위, 월 변환, derive, star, 범주, 설명, 수동 보충
MKT_SPECS = [
    ("중국_열연선물", "fut|HC", "CNY/톤", "mean", ["yoy", "3m"], 1, "중국", "상하이 열연 선물 주연속 월평균 (중국열연_단가 무료 대체)", None),
    ("중국_철근선물", "fut|RB", "CNY/톤", "mean", ["yoy"], 0, "중국", "상하이 철근 선물 주연속 월평균", None),
    ("중국_철광석선물", "fut|I", "CNY/톤", "mean", ["yoy"], 0, "중국", "대련 철광석 선물 주연속 월평균", None),
    ("중국_원료탄선물", "fut|JM", "CNY/톤", "mean", ["yoy"], 0, "중국", "대련 원료탄(焦煤) 선물 월평균", None),
    ("중국_코크스선물", "fut|J", "CNY/톤", "mean", ["yoy"], 0, "중국", "대련 코크스(焦炭) 선물 월평균", None),
    ("미국_리그수", "rig|US", "기", "mean", ["yoy"], 1, "생산·수요", "Baker Hughes 미국 리그 수 월평균 (주간 값, 매주 쌓음)", "RIG_US"),
]
MANUAL_SPECS = [  # series, 등록 이름, 단위, 월 변환, derive, star, 범주, 설명
    ("CN_열연현물", "중국_열연현물가", "USD/톤", "mean", ["yoy"], 1, "중국", "중국 열연 수출가·현물가 (리포트, 지표상회 중국열연_단가)"),
    ("CN_가동률", "중국_고로가동률", "%", "mean", ["diff12"], 0, "중국", "중국 247개 고로 가동률 (Mysteel, 리포트)"),
    ("CN_열연재고", "중국_열연재고", "만톤", "last", ["yoy"], 0, "중국", "중국 열연 사회재고 (리포트)"),
    ("CN_철근재고", "중국_철근재고", "만톤", "last", ["yoy"], 0, "중국", "중국 철근 사회재고 (리포트)"),
]
SPREAD_W = {"iron": 1.6, "coal": 0.7, "coke": 0.5, "lag": 3}   # 쇳물 1톤 = 철광석 1.6톤 + 원료탄 0.7톤 (코크스 0.5톤)
PRICE_SPECS = [  # 등록 이름, 종목코드, 묶음
    ("POSCO홀딩스_주가", "005490", "고로"), ("현대제철_주가", "004020", "고로"),
    ("동국제강_주가", "460860", "전기로"), ("대한제강_주가", "084010", "전기로"), ("한국철강_주가", "104700", "전기로"),
    ("세아베스틸지주_주가", "001430", "특수강"), ("세아특수강_주가", "019440", "특수강"),
    ("동국씨엠_주가", "460850", "컬러강판"), ("KG스틸_주가", "016380", "컬러강판"),
    ("세아제강_주가", "306200", "강관"), ("휴스틸_주가", "005010", "강관"), ("넥스틸_주가", "092790", "강관"),
    ("하이스틸_주가", "071090", "강관"), ("고려제강_주가", "002240", "선재"),
]


# =============================================================================
# 1. 공통 유틸 (다른 업종 엔진과 같은 규칙)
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
    # 지난달. (today - MonthBegin(1) 은 1일이 아니면 이번 달 1일이 되어 이번 달이 섞임)
    return (pd.Timestamp.today().normalize().replace(day=1) - pd.offsets.MonthBegin(1)).strftime("%Y-%m")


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
                "6_Shipment_and_Transpotation", "7_Auto", "8_Steel", "9_Nonferrous"):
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



def _ser(df: pd.DataFrame, date_col: str, val_col: str) -> pd.Series:
    s = pd.Series(pd.to_numeric(df[val_col], errors="coerce").values,
                  index=pd.to_datetime(df[date_col]).map(_month_end))
    return s.dropna().sort_index()


def _flow_key(name: Any) -> Optional[str]:
    """expDlr, exp_dlr, export_usd, impWgt ... -> exp_usd / exp_kg / imp_usd / imp_kg"""
    t = re.sub(r"[^a-z]", "", str(name).lower())
    if "yoy" in t or "bal" in t:
        return None
    side = "exp" if t.startswith("exp") or "export" in t else ("imp" if t.startswith("imp") or "import" in t else None)
    if side is None:
        return None
    if any(k in t for k in ("wgt", "weight", "kg", "ton")):
        return f"{side}_kg"
    if any(k in t for k in ("dlr", "usd", "amt", "val", "dollar")):
        return f"{side}_usd"
    return None


def _ym_index(v: pd.Series) -> pd.Series:
    return pd.to_datetime(v.astype(str).str.replace(".", "-", regex=False).str[:7] + "-01",
                          errors="coerce").map(lambda x: _month_end(x) if pd.notna(x) else x)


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
        self._mkt: Optional[pd.DataFrame] = None
        self._mkt_info: Optional[pd.DataFrame] = None
        self._manual: Optional[pd.DataFrame] = None
        self._fred_cols: Optional[Tuple[str, str, str]] = None
        self._trade_cols: Optional[dict] = None
        self._trade_mem: Dict[str, Tuple[pd.DataFrame, str]] = {}
        self._komis: Optional[pd.DataFrame] = None
        self._komis_val: Optional[str] = None
        self._ws: Optional[pd.DataFrame] = None
        self._kosis_info: Optional[pd.DataFrame] = None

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
            return pd.DataFrame(columns=TRADE_COLS)
        if self._trade_cols is None:
            cs = {c.lower(): c for c in self.cols(T_TRADE)}
            self._trade_cols = {"date": cs.get("date") or cs.get("period_end"), "hs": cs.get("root_hs_code") or cs.get("hs_code"),
                                "ind": cs.get("indicator"), "val": cs.get("value")}
        c = self._trade_cols
        if not all(c.values()):
            return pd.DataFrame(columns=TRADE_COLS)
        d = self.q(f"SELECT {c['date']} AS d, {c['ind']} AS i, {c['val']} AS v FROM {T_TRADE} "
                   f"WHERE {c['hs']} = :h AND {c['ind']} IN ('expDlr', 'expWgt', 'impDlr', 'impWgt')", h=str(hs))
        if d.empty:
            return pd.DataFrame(columns=TRADE_COLS)
        d["d"] = _ym_index(d["d"])
        d["k"] = d["i"].map(_flow_key)
        w = d.dropna(subset=["d", "k"]).pivot_table(index="d", columns="k", values="v", aggfunc="last")
        return w.reindex(columns=TRADE_COLS).sort_index()

    def _customs_api(self, url: str, params: dict, start: str, end: str, skip_total: bool = True) -> pd.DataFrame:
        key = self.cfg.get("CUSTOMS_KEY")
        if not key:
            raise RuntimeError("관세청 키(CUSTOMS/ODPD) 없음")
        rows = []
        s = pd.Timestamp(start + "-01")
        e = pd.Timestamp(end + "-01")
        while s <= e:
            ee = min(s + pd.DateOffset(months=11), e)
            r = _http_get(url, dict(params, serviceKey=key, strtYymm=s.strftime("%Y%m"), endYymm=ee.strftime("%Y%m"),
                                    numOfRows=1000))
            root = ET.fromstring(r.content)
            code = root.findtext(".//resultCode")
            if code not in (None, "00", "0", "000"):
                raise RuntimeError(f"관세청 오류 {code} {root.findtext('.//resultMsg')}")
            for it in root.iter("item"):
                y = (it.findtext("year") or "").strip()
                if not re.match(r"^\d{4}\.\d{2}$", y):
                    continue
                rows.append({"d": _month_end(pd.Timestamp(y.replace(".", "-") + "-01")),
                             **{k: pd.to_numeric(it.findtext(f), errors="coerce")
                                for k, f in (("exp_usd", "expDlr"), ("exp_kg", "expWgt"), ("imp_usd", "impDlr"),
                                             ("imp_kg", "impWgt"))}})
            s = ee + pd.DateOffset(months=1)
            time.sleep(0.2)
        if not rows:
            return pd.DataFrame(columns=TRADE_COLS)
        return pd.DataFrame(rows).groupby("d")[TRADE_COLS].sum(min_count=1).sort_index()

    def _cached_fill(self, db: pd.DataFrame, src: str, cache_name: str, fetch) -> Tuple[pd.DataFrame, str]:
        """DB 가 비었거나 뒤처지면 API 로 받은 캐시(최근 7일 이내면 재사용)로 빈 달만 채운다."""
        lastm = _month_end(pd.Timestamp(self.end_fetch + "-01"))
        need_from = None
        if db.empty:
            need_from = pd.Timestamp(self.start_fetch + "-01")
        elif db.index.max() < lastm - pd.offsets.MonthEnd(int(self.cfg.get("TRADE_STALE_MONTHS", TRADE_STALE_MONTHS))):
            need_from = db.index.max() - pd.offsets.MonthEnd(2)
        if need_from is None or not self.api_on("customs"):
            return db, src or "없음"
        cache = _cache_dir(self.cfg) / f"{cache_name}.csv"
        meta_p = _cache_dir(self.cfg) / "trade_cache_meta.json"
        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
        except Exception:  # noqa: BLE001
            meta = {}
        ca = pd.DataFrame(columns=TRADE_COLS)
        if cache.exists():
            try:
                ca = pd.read_csv(cache, index_col=0, parse_dates=True).reindex(columns=TRADE_COLS)
            except Exception:  # noqa: BLE001
                pass
        mh = meta.get(cache_name, {})
        covered = len(ca) and mh.get("from") and pd.Timestamp(mh["from"] + "-01") <= need_from
        fresh = covered and mh.get("fetched") and \
            (pd.Timestamp.today() - pd.Timestamp(mh["fetched"])).days < int(self.cfg.get("TRADE_REFRESH_DAYS", 7))
        if not fresh:
            fetch_from = max(need_from, ca.index.max() - pd.offsets.MonthEnd(2)) if covered else need_from
            try:
                api = fetch(fetch_from.strftime("%Y-%m"), lastm.strftime("%Y-%m"))
                ca = pd.concat([ca, api]) if len(ca) else api
                ca = ca[~ca.index.duplicated(keep="last")].sort_index()
                ca.to_csv(cache)
                meta[cache_name] = {"from": (mh.get("from") if covered else need_from.strftime("%Y-%m")),
                                    "fetched": pd.Timestamp.today().strftime("%Y-%m-%d")}
                meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
            except Exception as ex:  # noqa: BLE001
                self.note("customs", cache_name, "fail", f"API 보충 실패: {type(ex).__name__}: {ex}")
        if ca.empty:
            return db, src or "없음"
        out = pd.concat([ca[~ca.index.isin(db.index)], db]).sort_index() if len(db) else ca
        return out, (src + " + " if src else "") + f"관세청 API {ca.index.min():%Y-%m}~ (캐시)"

    def trade(self, hs: str) -> Tuple[pd.DataFrame, str]:
        """월별 수출입 금액(USD)·중량(kg). DB 먼저, 빈 달만 API (캐시)."""
        hs = str(self.cfg.get("TRADE_HS_OVERRIDE", {}).get(hs, hs))
        if hs in self._trade_mem:
            return self._trade_mem[hs]
        db = self._trade_db(hs)
        out = self._cached_fill(db, f"DB {T_TRADE}" if len(db) else "", f"trade4_{hs}",
                                lambda a, b: self._customs_api(CUSTOMS_URL, {"hsSgn": hs}, a, b))
        self._trade_mem[hs] = out
        return out

    # ---------------------------------------------------------------- 관세청 국가별 (DB -> API)
    def _trade_country_db(self, hs: str, cnty: str) -> pd.DataFrame:
        empty = pd.DataFrame(columns=TRADE_COLS)
        if not self.has(T_TRADE_C):
            return empty
        try:
            dc = {c.lower(): c for c in self.cols(T_TRADE_C)}
            pick = lambda cs, keys: next((cs[k] for k in cs if any(x in k for x in keys)), None)
            date_c = dc.get("period_end") or dc.get("date") or pick(dc, ("yymm", "ym"))
            if pick(dc, ("hs",)) and pick(dc, ("cnty", "country")):      # 값 표에 HS·국가가 바로 있음
                hs_c, cn_c = pick(dc, ("hs",)), pick(dc, ("cnty_cd", "cntycd", "country_code", "cnty", "country"))
                d = self.q(f"SELECT * FROM {T_TRADE_C} WHERE {hs_c} = :h AND {cn_c} = :c", h=hs, c=cnty)
            elif "series_id" in dc and self.has(T_TRADE_CI):              # 설명표와 이어 붙임
                ic = {c.lower(): c for c in self.cols(T_TRADE_CI)}
                hs_c, cn_c = pick(ic, ("hs",)), pick(ic, ("cnty_cd", "cntycd", "country_code", "cnty", "country"))
                if not (hs_c and cn_c):
                    return empty
                info = self.q(f"SELECT * FROM {T_TRADE_CI} WHERE {hs_c} = :h AND {cn_c} = :c", h=hs, c=cnty)
                if info.empty:
                    return empty
                d = self.q(f"SELECT * FROM {T_TRADE_C} WHERE series_id IN ("
                           + ", ".join(f":s{i}" for i in range(len(info))) + ")",
                           **{f"s{i}": v for i, v in enumerate(info["series_id"])})
                d = d.merge(info, on="series_id", how="left", suffixes=("", "_info"))
            else:
                return empty
            if d.empty:
                return empty
            d["_d"] = _ym_index(d[date_c]) if date_c in d else pd.NaT
            ind_c = next((c for c in d.columns if c.lower() in ("indicator", "flow", "measure", "item")), None)
            if ind_c and "value" in [c.lower() for c in d.columns]:
                vcol = next(c for c in d.columns if c.lower() == "value")
                d["_k"] = d[ind_c].map(_flow_key)
                w = d.dropna(subset=["_d", "_k"]).pivot_table(index="_d", columns="_k", values=vcol, aggfunc="sum")
            else:
                cols = {c: _flow_key(c) for c in d.columns if _flow_key(c)}
                w = d.rename(columns=cols).groupby("_d")[[v for v in set(cols.values())]].sum(min_count=1)
            return w.reindex(columns=TRADE_COLS).sort_index()
        except Exception as ex:  # noqa: BLE001
            self.note("customs_c", f"{hs}/{cnty}", "warn", f"DB 읽기 실패 {type(ex).__name__}: {ex}")
            return empty

    def trade_country(self, hs: str, cnty: str) -> Tuple[pd.DataFrame, str]:
        hs = str(self.cfg.get("TRADE_HS_OVERRIDE", {}).get(hs, hs))
        db = self._trade_country_db(hs, cnty)
        return self._cached_fill(db, f"DB {T_TRADE_C}" if len(db) else "", f"tradec_{hs}_{cnty}",
                                 lambda a, b: self._customs_api(CUSTOMS_C_URL, {"hsSgn": hs, "cntyCd": cnty}, a, b))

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
        if known.get(ck):          # 예전에 못 찾은 결과(null)는 다시 찾는다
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

    # ---------------------------------------------------------------- KOMIS (DB: Base_Metal_download_v4)
    def komis(self, kws: Sequence[str], code: Optional[str] = None,
              basis_kw: Sequence[str] = ()) -> Tuple[Optional[pd.Series], str]:
        """광종코드(MNRL....)가 먼저, 없으면 광종명(mineral_name)으로 찾는다. 값 열은 price (없으면 value).
        같은 광종에 가격기준이 여럿이면 basis_kw 가 이름에 든 것, 그다음 값이 많은 것."""
        if not (self.has(T_KOMIS_I) and self.has(T_KOMIS_D)):
            return None, f"{T_KOMIS_D} 없음 -> Base_Metal_download 실행"
        if self._komis is None:
            self._komis = self.q(f"SELECT * FROM {T_KOMIS_I}")
            dc = {c.lower(): c for c in self.cols(T_KOMIS_D)}
            self._komis_val = dc.get("price") or dc.get("value")
        info, vcol = self._komis, self._komis_val
        if info.empty or "series_id" not in info or not vcol:
            return None, "KOMIS 설명표 비어 있음 또는 값 열(price) 없음"
        sid_s = info["series_id"].astype(str)
        hit = info.iloc[0:0]
        if code:
            hit = info[sid_s.str.startswith(code + "_") | (info.get("mineral_code", sid_s).astype(str) == code)]
        name_col = next((c for c in ("mineral_name", "mnrl_nm", "name") if c in info), None)
        for kw in ([] if len(hit) else kws):
            if name_col:
                nm = info[name_col].map(_norm)
                h = info[nm == _norm(kw)]
                if h.empty:
                    h = info[nm.str.contains(_norm(kw), regex=False)]
            else:
                h = info[info.astype(str).apply(lambda r: _norm(" ".join(r.values)), axis=1).str.contains(_norm(kw), regex=False)]
            if len(h):
                hit = h
                break
        if hit.empty:
            return None, f"KOMIS 에 '{code or kws[0]}' 없음"
        basis_col = next((c for c in ("price_criteria_name", "price_basis_nm") if c in hit), None)
        best, best_key = None, None
        for _, r in hit.iterrows():
            d = self.q(f"SELECT period_end, {vcol} AS v FROM {T_KOMIS_D} WHERE series_id = :s", s=r["series_id"])
            if d.empty:
                continue
            bas = _norm(r.get(basis_col, "")) if basis_col else ""
            key = (0 if any(_norm(b) in bas for b in basis_kw) else 1, -len(d))
            if best_key is None or key < best_key:
                best, best_key = (r, d), key
        if best is None:
            return None, f"KOMIS {code or kws[0]} 값 없음"
        r, d = best
        s = pd.Series(pd.to_numeric(d["v"], errors="coerce").values, index=pd.to_datetime(d["period_end"])).dropna().sort_index()
        lab = " ".join(str(r.get(c)) for c in (name_col, basis_col, "unit") if c and c in r and pd.notna(r.get(c)))
        return s, f"KOMIS {r['series_id']} {lab}".strip()

    # ---------------------------------------------------------------- worldsteel (DB)
    def worldsteel(self, kws: Sequence[str]) -> Tuple[Optional[pd.Series], str]:
        if not self.has(T_WS):
            return None, f"{T_WS} 없음 -> worldsteel_crude_steel_v1.py 실행"
        if self._ws is None:
            d = self.q(f"SELECT * FROM {T_WS}")
            info_t = T_WS.replace("_monthly", "_info")
            if "series_id" in d and self.has(info_t):
                d = d.merge(self.q(f"SELECT * FROM {info_t}"), on="series_id", how="left", suffixes=("", "_info"))
            self._ws = d
        d = self._ws
        if d.empty:
            return None, f"{T_WS} 비어 있음"
        lc = {c.lower(): c for c in d.columns}
        date_c = lc.get("period_end") or lc.get("date")
        val_c = lc.get("value") or lc.get("production") or lc.get("crude_steel_mt") or lc.get("mt")
        if not date_c or not val_c:
            return None, f"{T_WS} 열 이름을 모름 ({list(d.columns)[:8]})"
        txtcols = [c for c in d.columns if c != date_c and not pd.api.types.is_numeric_dtype(d[c])
                   and not re.search(r"date|_at$|period|time|collected|freq|unit|source|url|desc", c.lower())]
        lab = d[txtcols].astype(str).apply(lambda r: _norm(" ".join(r.values)), axis=1) if txtcols else pd.Series("", index=d.index)
        bad = lab.str.contains(r"yoy|%|change|ytd|jan-|누계|증감|share", regex=True)
        for kw in kws:
            m = lab.str.contains(_norm(kw), regex=False) & ~bad
            if kw in ("korea", "한국"):
                m &= ~lab.str.contains("north|북한", regex=True)
            if kw == "world":
                m &= ~lab.str.contains("excl|제외", regex=True)
            g = d[m]
            if g.empty:
                continue
            # 같은 달에 값이 여럿이면 (지역 합계 + 국가 등) 가장 흔한 라벨 하나만
            top = lab[m].value_counts().index[0]
            g = g[lab[m] == top]
            s = _ser(g, date_c, val_c)
            s = s[~s.index.duplicated(keep="last")]
            if s.median() > 1000:          # 천톤으로 저장된 경우 백만톤으로
                s = s / 1000.0
            return s, f"{T_WS} ({top[:40]})"
        return None, f"{T_WS} 에 '{kws[0]}' 없음"

    # ---------------------------------------------------------------- KOSIS (DB, 분류 이름으로 찾기)
    def kosis(self, tbl: Optional[str], req: Dict[str, Sequence[str]]) -> Tuple[Optional[pd.Series], str, str, str]:
        """반환 (계열, 레시피, 출처 설명, 단위). 필수 말이 모두 맞는 행 중 '계·총계' 분류가 많은 것(합계), 불변·원계열 우선."""
        if not (self.has(T_KOSIS_I) and self.has(T_KOSIS_D)):
            return None, "", f"{T_KOSIS_I} 없음 -> KOSIS_API 실행", ""
        if self._kosis_info is None:
            self._kosis_info = self.q(f"SELECT * FROM {T_KOSIS_I}")
        info = self._kosis_info
        if tbl:
            info = info[info["tbl_id"].astype(str) == tbl]
            if info.empty:
                return None, "", f"{tbl} 가 DB 에 없음 -> KOSIS_API 등록표에 추가", ""
        txt = lambda v: str(v) if isinstance(v, str) else ""
        m = pd.Series(True, index=info.index)
        for col, kws in req.items():
            if col not in info:
                return None, "", f"{T_KOSIS_I} 에 {col} 열 없음", ""
            cn = info[col].map(lambda v: _norm(txt(v)))
            m &= cn.apply(lambda v: any(_norm(k) in v for k in kws))
        hit = info[m]
        if hit.empty:
            return None, "", (f"{tbl or '전체 표'} 에서 {req} 에 맞는 분류 없음"
                              + (" (품목별 광공업 생산량 표를 KOSIS_API 등록표에 추가하면 자동)" if tbl is None else "")), ""
        cls_cols = [c for c in hit.columns if re.match(r"^c\d_name$", c)]
        tot = {"계", "총계", "합계", "전체", "총지수", "전국"}

        def rank(r):
            nm = _norm(txt(r.get("itm_name")) + " ".join(txt(r.get(c)) for c in cls_cols))
            n_tot = sum(1 for c in cls_cols if _norm(txt(r.get(c))) in tot)
            return (-n_tot + (0 if "불변" in nm else 0.5) + (2 if "계절" in nm else 0) + (1 if "증감" in nm or "%" in nm else 0)
                    + len(nm) / 1000.0)
        hit = hit.assign(_r=hit.apply(rank, axis=1)).sort_values("_r")
        for _, h in hit.head(6).iterrows():
            d = self.q(f"SELECT period_end, value FROM {T_KOSIS_D} WHERE series_id = :s", s=h["series_id"])
            if d.empty:
                continue
            lab = " / ".join(x for x in [txt(h.get("itm_name"))] + [txt(h.get(c)) for c in cls_cols] if x)
            return (_ser(d, "period_end", "value"), f"kosis|{h.get('org_id', '')}/{h.get('tbl_id', '')}|{h['series_id']}",
                    f"KOSIS {h.get('tbl_id', '')} {lab}"[:200], txt(h.get("unit")))
        return None, "", f"{tbl} 값 없음", ""

    # ---------------------------------------------------------------- 시장 원자료 (gl_steel_market)
    def _mkt_module(self):
        name = find_module("steel_market_collector_v", _sibling_dirs())
        return importlib.import_module(name) if name else None

    def market(self) -> Tuple[pd.DataFrame, pd.DataFrame]:
        if self._mkt is not None:
            return self._mkt, self._mkt_info
        mod = self._mkt_module()
        if mod is None:
            self.note("market", "수집기", "skip", "steel_market_collector_v1.py 를 찾지 못함 -> 이 폴더에 두세요")
            d, i = pd.DataFrame(columns=["series_id", "period_end", "value"]), pd.DataFrame()
        else:
            d, i = mod.load(self.e)
        last = d.loc[d["series_id"] == "fut|HC", "period_end"].max() if len(d) else None
        stale = last is None or pd.isna(last) or \
            (pd.Timestamp.today() - pd.Timestamp(last)).days > int(self.cfg.get("MKT_STALE_DAYS", MKT_STALE_DAYS))
        srcs = self.cfg.get("MKT_SOURCES") or (mod.SOURCES if mod is not None and self.cfg.get("CHINA_FUTURES", CHINA_FUTURES)
                                                else [x for x in getattr(mod, "SOURCES", []) if x != "fut"])
        if not self.cfg.get("CHINA_FUTURES", CHINA_FUTURES):     # 선물을 안 쓰면 리그 수 기준으로 오래됨 판단
            rig = d.loc[d["series_id"].astype(str).str.startswith("rig|"), "period_end"].max() if len(d) else None
            stale = rig is None or pd.isna(rig) or (pd.Timestamp.today() - pd.Timestamp(rig)).days > 8
        if stale and mod is not None and self.api_on("market") and srcs:
            try:
                got = mod.collect(self.e if self.can_write() else None, sources=srcs,
                                  write=self.can_write(), log=lambda s: None, cfg=self.cfg)
                st = got.attrs.get("status", {})
                self.note("market", "수집기 실행", "ok" if len(got) else "empty",
                          "; ".join(f"{k} {v.get('status')} {v.get('series', 0)}개" for k, v in st.items()))
                if self.can_write():
                    self._tables = None
                    d, i = mod.load(self.e)
                elif len(got):
                    d = pd.concat([d, got], ignore_index=True).drop_duplicates(["series_id", "period_end"], keep="last")
                    i = pd.concat([i, got.attrs.get("info", pd.DataFrame())], ignore_index=True).drop_duplicates(
                        "series_id", keep="last")
            except Exception as ex:  # noqa: BLE001
                self.note("market", "수집기 실행", "fail", f"{type(ex).__name__}: {ex}")
        if len(d):
            d["period_end"] = pd.to_datetime(d["period_end"])
            self.note("market", T_MKT, "ok", f"시리즈 {d['series_id'].nunique()}개, 열연 선물 ~{d.loc[d['series_id'] == 'fut|HC', 'period_end'].max()}")
        else:
            self.note("market", T_MKT, "empty", "시장 원자료 없음 -> python steel_market_collector_v1.py --probe 후 실행")
        self._mkt, self._mkt_info = d, i
        return d, i

    def market_series(self, sid: str) -> Optional[pd.Series]:
        d, _ = self.market()
        g = d[d["series_id"] == sid]
        if g.empty:
            return None
        return pd.Series(g["value"].astype(float).values, index=pd.DatetimeIndex(g["period_end"])).sort_index()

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

# =============================================================================
# 3. 지표 만들기
# =============================================================================
MEASURES = {  # 측정: (단위, 계산)
    "exp_amt": ("백만달러", lambda d: d["exp_usd"] / 1e6),
    "imp_amt": ("백만달러", lambda d: d["imp_usd"] / 1e6),
    "exp_price": ("USD/톤", lambda d: (d["exp_usd"] / d["exp_kg"] * 1000).where(d["exp_kg"] > 0)),
    "imp_price": ("USD/톤", lambda d: (d["imp_usd"] / d["imp_kg"] * 1000).where(d["imp_kg"] > 0)),
    "exp_wgt": ("천톤", lambda d: d["exp_kg"] / 1e6),
    "imp_wgt": ("천톤", lambda d: d["imp_kg"] / 1e6),
}


PRICE_MIN_COVERAGE = 0.9     # 그 달 단가에 쓰인 HS 금액이 평소 금액의 90% 이상일 때만 단가를 냄
STEEL_BAND = (150.0, 10000.0)  # 철강 제품(HS 72·73, 7202 제외) 단가로 믿을 범위 (USD/톤)
PRICE_BANDS: Dict[str, Tuple[float, float]] = {}   # 지표별 범위: {'강관_단가': (300, 6000)}
LEVEL_K, LEVEL_RECENT = 3.5, 36  # 최근 36개월 중앙값의 1/3.5 ~ 3.5 배 밖은 버림 (철강 제품 단가)


def _is_steel_product(hs_list: Sequence[str]) -> bool:
    return all(str(h)[:2] in ("72", "73") and not str(h).startswith("7202") for h in hs_list)


def _price_guard(s: pd.Series, name: str, hs_list: Sequence[str], cfg: dict) -> Tuple[pd.Series, str]:
    """단가 범위·수준 점검. 반환 (남은 시리즈, 버린 내용 메모)."""
    band = cfg.get("PRICE_BANDS", PRICE_BANDS).get(name) or (STEEL_BAND if _is_steel_product(hs_list) else None)
    notes = []
    if band:
        bad = (s < band[0]) | (s > band[1])
        if bad.any():
            notes.append(f"범위 {band[0]:g}~{band[1]:g} 밖 {int(bad.sum())}개월 ({s[bad].index.min():%Y-%m}~{s[bad].index.max():%Y-%m}, "
                         f"중앙값 {s[bad].median():,.0f})")
            s = s[~bad]
        k = float(cfg.get("LEVEL_K", LEVEL_K))
        ref = s.iloc[-int(cfg.get("LEVEL_RECENT", LEVEL_RECENT)):].median() if len(s) else np.nan
        if len(s) > 24 and np.isfinite(ref) and ref > 0:
            bad = (s > ref * k) | (s < ref / k)
            if bad.any():
                notes.append(f"최근 {LEVEL_RECENT}개월 중앙값 {ref:,.0f} 의 {k:g}배 밖 {int(bad.sum())}개월 "
                             f"({s[bad].index.min():%Y-%m}~{s[bad].index.max():%Y-%m})")
                s = s[~bad]
    return s, "; ".join(notes)


def _clip_price(s: pd.Series, k: float = 4.0) -> pd.Series:
    """단가 이상치(소량 거래 달) 제거: 12개월 이동 중앙값의 1/k ~ k 배 밖은 버림."""
    med = s.rolling(12, min_periods=4, center=True).median()
    return s.where((s <= med * k) & (s >= med / k)) if len(s) > 12 else s


def _trade_frame(raw: Raw, hs_list: Sequence[str], getter, meas: Optional[str] = None,
                 notes: Optional[List[str]] = None, cfg: Optional[dict] = None) -> Tuple[Optional[pd.DataFrame], List[str]]:
    """HS 여러 개를 합친 월별 표. meas 가 단가(exp_price/imp_price)면 금액과 중량이 둘 다 있는 HS 만 더하고,
    빠진 HS 의 평소 금액 비중이 (1 - PRICE_MIN_COVERAGE) 를 넘는 달은 비운다."""
    parts, srcs = [], []
    for hs in hs_list:
        d, src = getter(hs)
        if len(d):
            parts.append((hs, d))
            srcs.append(f"{hs}: {src}")
    if not parts:
        return None, srcs
    if not (meas and "price" in meas):
        d = parts[0][1] if len(parts) == 1 else pd.concat([p for _, p in parts]).groupby(level=0).sum(min_count=1)
        return d.sort_index(), srcs
    side = "exp" if meas.startswith("exp") else "imp"
    u, k = f"{side}_usd", f"{side}_kg"
    idx = sorted(set().union(*[p.index for _, p in parts]))
    usd = pd.DataFrame({hs: p[u].reindex(idx) for hs, p in parts})
    kg = pd.DataFrame({hs: p[k].reindex(idx) for hs, p in parts})
    ok = (usd > 0) & (kg > 0)                               # 그 달 그 HS 의 금액·중량이 둘 다 있음
    n_nokg = int(((usd > 0) & ~(kg > 0)).to_numpy().sum())
    full = ok.all(axis=1)
    share = usd[full].div(usd[full].sum(axis=1), axis=0).median() if full.any() else \
        pd.Series(1.0 / len(parts), index=usd.columns)
    miss_share = (~ok).astype(float).mul(share, axis=1).sum(axis=1)
    keep = miss_share <= 1 - float((cfg or {}).get("PRICE_MIN_COVERAGE", PRICE_MIN_COVERAGE))
    out = pd.DataFrame(index=pd.DatetimeIndex(idx), columns=TRADE_COLS, dtype=float)
    out[u] = usd.where(ok).sum(axis=1, min_count=1).where(keep)
    out[k] = kg.where(ok).sum(axis=1, min_count=1).where(keep)
    if notes is not None:
        if n_nokg:
            notes.append(f"중량 없는 HS·월 {n_nokg}개는 금액에서 뺌")
        if (~keep).any():
            dropped = keep[~keep].index
            notes.append(f"빠진 HS 비중이 커서 비운 달 {len(dropped)}개 ({dropped.min():%Y-%m}~{dropped.max():%Y-%m})")
    return out.sort_index(), srcs


def _trade_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    for name, hs_list, meas, der, star, cat, desc in cfg.get("TRADE_SPECS", TRADE_SPECS):
        if cat not in cats:
            continue
        qc: List[str] = []
        d, srcs = _trade_frame(raw, hs_list, raw.trade, meas, qc, cfg)
        if d is None:
            raw.note("customs", name, "empty", f"HS {','.join(hs_list)} 없음 (DB·API) -> 수출입 V7 목록에 추가하거나 관세청 키 확인")
            continue
        unit, f = MEASURES[meas]
        s = f(d).replace([np.inf, -np.inf], np.nan).dropna()
        if meas.endswith("price"):
            s, g = _price_guard(s, name, hs_list, cfg)
            if g:
                qc.append(g)
            s = _clip_price(s)
        if s.dropna().empty:
            raw.note("customs", name, "empty", f"{meas} 계산 불가 (중량 없음?) " + "; ".join(srcs + qc))
            continue
        raw.note("customs", name, "partial" if qc else "ok", "; ".join(srcs) + (" | 단가 점검: " + "; ".join(qc) if qc else ""))
        n += reg.add(name, s, "trade|" + "+".join(hs_list) + f"|{meas}", cat, unit, " / ".join(srcs), der, desc, star,
                     derive_star=["yoy", "3m_yoy"])
    return n


def _country_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    for name, hs_list, cn, meas, der, star, cat, desc in cfg.get("COUNTRY_SPECS", COUNTRY_SPECS):
        if cat not in cats:
            continue
        d, srcs = _trade_frame(raw, hs_list, lambda h: raw.trade_country(h, cn))
        if d is None:
            raw.note("customs_c", name, "empty", f"HS {','.join(hs_list)} / {cn} 없음 (kcs_country_trade 또는 관세청 키)")
            continue
        unit, f = MEASURES[meas]
        s = f(d).replace([np.inf, -np.inf], np.nan).dropna()
        raw.note("customs_c", name, "ok" if len(s) else "empty", "; ".join(srcs))
        n += reg.add(name, s, f"tradec|{cn}|" + "+".join(hs_list) + f"|{meas}", cat, unit, " / ".join(srcs), der, desc, star,
                     derive_star=["yoy", "3m_yoy"])
    return n


def _fred_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    for name, sid, unit, der, star, cat, desc in cfg.get("FRED_SPECS", FRED_SPECS):
        if cat not in cats:
            continue
        best = (None, "", sid)
        for one in sid.split("|"):          # 'A|B' = 최근 값이 있는 쪽 (FRED 시리즈 개편 대비)
            x, xl = raw.fred(one)
            if x is not None and len(x.dropna()) and (best[0] is None or x.dropna().index.max() > best[0].dropna().index.max()):
                best = (x, xl, one)
        s, lab, sid = best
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
        s, lab = raw.ecos(found["stat"], found["item"], None if (i2c or name in fixed) else i2, i2c)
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


def _komis_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    lastm = _month_end(pd.Timestamp(raw.end_fetch + "-01"))
    used = set()            # 같은 KOMIS 시리즈를 두 이름으로 만들지 않음 (원료탄 없을 때 유연탄=연료탄)
    for name, kws, basis_all, unit, der, star, cat, desc, fred_id in cfg.get("KOMIS_SPECS", KOMIS_SPECS):
        if cat not in cats:
            continue
        basis = [b for b in basis_all if b != "*"]
        s, lab = raw.komis(kws, cfg.get("KOMIS_CODES", KOMIS_CODES).get(name), basis)
        recipe, src = (f"komis|{lab.split()[1]}" if s is not None else ""), lab
        if s is not None and recipe in used:
            raw.note("komis", name, "skip", f"{lab} 는 이미 다른 지표로 사용 (원료탄 시리즈 없음)")
            continue
        if s is not None and len(s):
            s = to_month(s, "mean")
        if basis and "*" in basis_all and s is not None and not any(b.lower() in lab.lower() for b in basis):
            src += f" ({basis[0]} 기준 없음 -> 이 가격기준으로 대신, Base_Metal_download_v6 실행 권장)"
            basis = []
        if basis and s is not None and not any(b.lower() in lab.lower() for b in basis):
            raw.note("komis", name, "empty", f"{lab} 는 가격기준 '{basis[0]}' 아님 -> Base_Metal_download_v6 로 다시 수집")
            s, recipe, src = None, "", lab
            if not fred_id:
                continue
        if fred_id:                 # KOMIS 가 없는 달은 FRED 로 (철광석: IMF 월평균, 같은 62% CFR 중국 기준)
            f, flab = raw.fred(fred_id)
            if f is not None and len(f):
                f = to_month(f, "mean")
                s2 = splice_fill(s, f)
                if s is None:
                    recipe, src = f"fred|{fred_id}", f"FRED {fred_id} ({flab}) - KOMIS 없음, Base_Metal_download_v6 실행 권장"
                elif len(s2) > len(s):
                    src += f" + FRED {fred_id} (KOMIS 없는 달)"
                    recipe += f"+fred|{fred_id}"
                s = s2
        if s is not None:
            s = s[s.index <= lastm]     # 끝나지 않은 이번 달 제외
        raw.note("komis", name, "ok" if s is not None and len(s) else "empty", src)
        if s is not None and len(s):
            n += reg.add(name, s, recipe, cat, unit, src, der, desc, star)
            used.add(recipe.split("+")[0])
    return n


def _ws_add(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    n = 0
    for name, kws, star, man, desc in cfg.get("WS_SPECS", WS_SPECS):
        s, lab = raw.worldsteel(kws)
        recipe = f"worldsteel|{kws[0]}"
        if man:
            ms = raw.manual_series(man)
            if ms is not None:
                s2 = splice_fill(s, to_month(ms, "last"))
                if s is None:
                    lab, recipe = f"수동 입력 {man}", f"manual|{man}"
                elif len(s2) > len(s):
                    lab += f" + 수동 {man}"
                s = s2
        raw.note("worldsteel", name, "ok" if s is not None else "empty", lab)
        if s is not None and len(s):
            n += reg.add(name, s, recipe, "생산·수요", "백만톤", lab, ["yoy", "3m_yoy"], desc, star, derive_star=["yoy"])
    return n


def _kosis_add(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    n = 0
    for name, tbl, req, unit, der, star, cat, desc, man in cfg.get("KOSIS_SPECS", KOSIS_SPECS):
        s, recipe, lab, u = raw.kosis(tbl, req)
        if s is not None and unit == "천톤" and _norm(u) in ("톤", "ton", "m/t", "mt"):
            s, u = s / 1000.0, "천톤"                  # KOSIS 톤 -> 천톤 (철강협회 수동 값과 같은 단위)
        elif s is not None and u:
            unit = u
        if man:
            ms = raw.manual_series(man)
            if ms is not None:
                s2 = splice_fill(s, to_month(ms, "last"))
                if s is None:
                    lab, recipe, u = f"수동 입력 {man}", f"manual|{man}", unit or ""
                elif len(s2) > len(s):
                    lab += f" + 수동 {man}"
                s = s2
        raw.note("kosis", name, "ok" if s is not None else "empty", lab)
        if s is not None and len(s):
            n += reg.add(name, s, recipe, cat, unit or u or "", lab, der, desc, star, derive_star=["yoy", "3m_yoy"])
    return n


def _mkt_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    for name, sid, unit, how, der, star, cat, desc, man in cfg.get("MKT_SPECS", MKT_SPECS):
        if cat not in cats:
            continue
        s = raw.market_series(sid)
        s = to_month(s, how) if s is not None else None
        src, recipe = f"{T_MKT} {sid}", f"mkt|{sid}"
        if man:
            ms = raw.manual_series(man)
            if ms is not None:
                s2 = splice_fill(s, to_month(ms, how))
                if s is None:
                    src, recipe = f"수동 입력 {man}", f"manual|{man}"
                elif len(s2) > len(s):
                    src += f" + 수동 {man}"
                    recipe += f"+manual|{man}"
                s = s2
        if s is None or s.dropna().empty:
            raw.note("market", name, "empty", f"{sid} 없음" + (f", 수동 {man} 없음" if man else ""))
            continue
        n += reg.add(name, s, recipe, cat, unit, src, der, desc, star)
    return n


def _first(reg: SeriesRegistry, *names: str) -> Tuple[Optional[pd.Series], str]:
    for nm in names:
        s = reg.get(nm)
        if s is not None and len(s.dropna()):
            return s, nm
    return None, ""


def _lin(parts: Sequence[Tuple[float, Optional[pd.Series]]], lag: int = 0) -> Optional[pd.Series]:
    """sum(w * s.shift(lag)). 하나라도 없으면 None."""
    if any(s is None for _, s in parts):
        return None
    out = None
    for w, s in parts:
        x = s.copy()
        if lag:
            x.index = x.index + pd.offsets.MonthEnd(lag)
        out = (w * x) if out is None else out.add(w * x, fill_value=np.nan)
    return out.dropna() if out is not None else None


def _diff(a: Optional[pd.Series], b: Optional[pd.Series]) -> Optional[pd.Series]:
    if a is None or b is None:
        return None
    j = pd.concat([a, b], axis=1).dropna()
    return (j.iloc[:, 0] - j.iloc[:, 1]) if len(j) else None


def build_material(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """원재료: 철광석(KOMIS -> 빈 달 FRED), 유연탄 원료탄·연료탄(KOMIS), 고철·철광석·원료탄 수입가(관세청), 수입물가(ECOS), 아연·니켈."""
    n = _fred_add(reg, raw, ["원재료"], cfg)
    n += _komis_add(reg, raw, ["원재료"], cfg)
    n += _trade_add(reg, raw, ["원재료"], cfg)
    n += _ecos_add(reg, raw, ["원재료"], cfg)
    return n


def build_price(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """가격: 관세청 품목 단가, 철강 PPI (ECOS·FRED)."""
    n = _trade_add(reg, raw, ["가격·스프레드"], cfg)
    n += _ecos_add(reg, raw, ["가격·스프레드"], cfg)
    n += _fred_add(reg, raw, ["가격·스프레드"], cfg)
    return n


def build_china(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """중국: 선물(동방재부), 위안 환산, 선물 이론 마진, 수동(현물가·가동률·재고)."""
    n = _fred_add(reg, raw, ["중국"], cfg)
    n += _manual_add(reg, raw, ["중국"])
    if not cfg.get("CHINA_FUTURES", CHINA_FUTURES):     # 애널리스트 자료(수동) 전까지 공란
        raw.note("market", "중국 선물", "skip", "CHINA_FUTURES=False: 중국 지표는 수동 입력(리포트) 값만 사용")
        return n
    n += _mkt_add(reg, raw, ["중국"], cfg)
    w = cfg.get("SPREAD_W", SPREAD_W)
    hc, rb, io, jm, jk = (reg.get(x) for x in ("중국_열연선물", "중국_철근선물", "중국_철광석선물", "중국_원료탄선물", "중국_코크스선물"))
    fx = reg.get("위안달러")
    if hc is not None and fx is not None:
        usd = _ratio(hc, fx, 1.0)
        if usd is not None:
            n += reg.add("중국_열연선물_USD", usd / 1.13, "calc|div|mkt|fut|HC|fred|DEXCHUS|exvat", "중국", "USD/톤", "계산",
                         ["yoy"], "중국 열연 선물 / 위안달러 / 1.13 (증치세 13% 제외). 한국 열연 단가와 비교용")
    m = _lin([(1.0, hc), (-w["iron"], io), (-w["coke"], jk)])
    if m is not None:
        n += reg.add("중국_열연마진", m, f"calc|spread|fut|HC-{w['iron']}I-{w['coke']}J", "중국", "CNY/톤", "계산",
                     ["diff12"], f"열연 선물 - {w['iron']} x 철광석 - {w['coke']} x 코크스 (선물 이론 마진, 가공비 미차감)", 1)
    m = _lin([(1.0, rb), (-w["iron"], io), (-w["coke"], jk)])
    if m is not None:
        n += reg.add("중국_철근마진", m, f"calc|spread|fut|RB-{w['iron']}I-{w['coke']}J", "중국", "CNY/톤", "계산",
                     ["diff12"], f"철근 선물 - {w['iron']} x 철광석 - {w['coke']} x 코크스", 0)
    if jk is not None and jm is not None:
        n += reg.add("중국_코크스원료탄비", _ratio(jk, jm, 1.0), "calc|ratio|fut|J/JM", "중국", "배", "계산", [],
                     "코크스 / 원료탄 (코크스 마진 대용)")
    return n


def build_output(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """생산·수요: 조강(worldsteel), 품목 생산량(KOSIS·수동), 1차철강 지수(ECOS), 건설수주·가전(KOSIS), 기계류, 리그 수."""
    n = _ws_add(reg, raw, cfg)
    n += _kosis_add(reg, raw, cfg)
    n += _ecos_add(reg, raw, ["생산·수요"], cfg)
    n += _fred_add(reg, raw, ["생산·수요"], cfg)
    n += _mkt_add(reg, raw, ["생산·수요"], cfg)
    a, b = reg.get("1차금속_출하지수YoY"), reg.get("1차금속_재고지수YoY")
    if a is not None and b is not None:
        n += reg.add("1차금속_출하재고순환", (a - b).dropna(), "calc|diff|ecos|901Y032|I11ACO|ship_yoy-inv_yoy", "생산·수요", "%p",
                     "계산", [], "1차 금속 출하 증가율 - 재고 증가율. 플러스로 돌면 재고 소진 (가격 반등 선행)")
    cn, wd = reg.get("중국_조강생산"), reg.get("세계_조강생산")
    if cn is not None and wd is not None:
        n += reg.add("중국_조강비중", _ratio(cn, wd), "calc|share|worldsteel|china/world", "생산·수요", "%", "계산", [],
                     "세계 조강 중 중국 비중")
    return n


def build_trade(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    n = _trade_add(reg, raw, ["수출입"], cfg)
    n += _country_add(reg, raw, ["수출입"], cfg)
    a, b = reg.get("강관수출_미국"), reg.get("강관수출")
    if a is not None and b is not None:
        n += reg.add("강관수출_미국비중", _ratio(a, b), "calc|share|tradec|US/trade|7304+7305+7306", "수출입", "%", "계산", [],
                     "강관 수출 중 미국 비중 (관세·쿼터 영향)")
    imp_cn, imp_t = reg.get("열연수입_중국"), reg.get("열연_수입중량")
    if imp_cn is not None and imp_t is not None:
        n += reg.add("열연수입_중국비중", _ratio(imp_cn, imp_t), "calc|share|tradec|CN/trade|7208|imp_wgt", "수출입", "%",
                     "계산", [], "열연 수입 중 중국산 비중")
    return n


def build_spread(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """스프레드 (★): 앞 단계에서 만든 가격으로 계산."""
    n = 0
    w = cfg.get("SPREAD_W", SPREAD_W)
    lag = int(w.get("lag", 3))
    hr, _ = _first(reg, "열연_단가")
    ore, ore_nm = _first(reg, "철광석가격", "철광석_수입가")
    coal, coal_nm = _first(reg, "유연탄가격", "원료탄_수입가", "호주석탄가격")
    if hr is not None and ore is not None:
        cost = _lin([(w["iron"], ore)], lag)
        n += reg.add("열연-철광석(3M_lagging)", _diff(hr, cost), f"calc|spread|trade|7208-{w['iron']}x{ore_nm}|lag{lag}",
                     "가격·스프레드", "USD/톤", "계산", ["diff12"],
                     f"열연 수출단가 - {w['iron']} x 철광석({ore_nm}) {lag}개월 전 (원료 투입 시차)", 1)
        if coal is not None:
            cost2 = _lin([(w["iron"], ore), (w["coal"], coal)], lag)
            n += reg.add("열연-원료(3M_lagging)", _diff(hr, cost2),
                         f"calc|spread|trade|7208-{w['iron']}x{ore_nm}-{w['coal']}x{coal_nm}|lag{lag}", "가격·스프레드",
                         "USD/톤", "계산", ["diff12"],
                         f"열연 - ({w['iron']} x 철광석 + {w['coal']} x 유연탄) {lag}개월 전 (고로 롤마진 대용)", 0)
    scrap = reg.get("고철_수입가")
    for nm, a_nm, b, star, desc in (
            ("철근-고철", "철근_단가", scrap, 1, "철근 수출단가 - 고철 수입단가 (전기로 롤마진 대용)"),
            ("합금강-고철", "합금강_단가", scrap, 0, "합금강 단가 - 고철 수입단가 (특수강 마진 대용)"),
            ("컬러강판-냉연", "컬러강판_단가", reg.get("냉연_단가"), 0, "컬러강판 - 냉연 단가 (도장 마진)"),
            ("아연도강판-냉연", "아연도강판_단가", reg.get("냉연_단가"), 0, "아연도 - 냉연 단가 (도금 마진)"),
            ("강관-열연", "강관_단가", hr, 0, "강관 - 열연 단가 (강관사 마진 대용)"),
            ("냉연-열연", "냉연_단가", hr, 0, "냉연 - 열연 단가 (냉연 가공 마진)")):
        d = _diff(reg.get(a_nm), b)
        if d is not None:
            n += reg.add(nm, d, f"calc|spread|{a_nm}-{nm.split('-')[1]}", "가격·스프레드", "USD/톤", "계산", ["diff12"], desc, star)
    cn_hr, cn_nm = _first(reg, "중국_열연현물가", "중국_열연선물_USD")   # 선물 꺼짐: 현물가(수동) 입력 전에는 계산 안 함
    if hr is not None and cn_hr is not None:
        n += reg.add("한중_열연가격차", _diff(hr, cn_hr), f"calc|spread|trade|7208-{cn_nm}", "가격·스프레드", "USD/톤", "계산",
                     [], f"한국 열연 수출단가 - 중국 열연({cn_nm}). 클수록 중국산 유입 압력")
    return n


def build_stock(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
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
COLLECTORS = ["material", "price", "china", "output", "trade", "spread", "stock"]


def build_steel_indicators(cfg: dict, engine=None, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """cfg: START, END, ENABLE{material,price,china,output,trade,spread,stock}, API_FILL{ecos,customs,fred,market},
    WRITE_RAW_BACK, DRY_RUN, 키(ECOS_KEY, CUSTOMS_KEY, FRED_KEY), MANUAL_CSV, CACHE_DIR, MKT_SOURCES, SPREAD_W, *_SPECS"""
    engine = engine or get_engine(cfg.get("DB_URL"))
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    detail: List[dict] = []
    raw = Raw(engine, cfg, detail)
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    runs = {"material": build_material, "price": build_price, "china": build_china, "output": build_output,
            "trade": build_trade, "spread": build_spread, "stock": build_stock}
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
            k = runs[src](reg, raw, cfg)
            fails = [d for d in detail[n0:] if d["status"] == "fail"]
            st = ("partial" if fails else "ok") if k else ("fail" if fails else "empty")
            msg = "; ".join(f"{d['name']}: {d['note']}" for d in fails[:3])
        except Exception as ex:  # noqa: BLE001
            k, st, msg = 0, "fail", f"{type(ex).__name__}: {ex}"
        sec = round(time.time() - t0, 1)
        log.append({"source": src, "status": st, "series": k, "sec": sec, "message": msg})
        if verbose:
            print(f"[{src}] {st} series={k} {sec}s {msg[:200]}")
    # 대시보드용 원자료: 중국 선물 일봉·리그 주간 (최근 2년)
    rawd = pd.DataFrame(columns=["series_id", "period_end", "value", "name", "grp"])
    if raw._mkt is not None and len(raw._mkt):
        d = raw._mkt[raw._mkt["period_end"] >= pd.Timestamp.today() - pd.DateOffset(years=2)]
        inf = raw._mkt_info if raw._mkt_info is not None and len(raw._mkt_info) else pd.DataFrame(columns=["series_id", "name", "grp"])
        nm, grp = dict(zip(inf["series_id"], inf["name"])), dict(zip(inf["series_id"], inf["grp"]))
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
    for ser, name, unit, how, der, star, cat, desc in MANUAL_SPECS:
        add(cat, ser, unit, star, desc)
    for name, sid, unit, how, der, star, cat, desc, man in MKT_SPECS:
        if man:
            add(cat, man, unit, star, f"{desc}. 수집기 값이 없는 달(과거)만 쓰임")
    for name, kws, star, man, desc in WS_SPECS:
        if man:
            add("생산·수요", man, "백만톤", star, f"{desc}. worldsteel 표가 없을 때만")
    for name, tbl, req, unit, der, star, cat, desc, man in KOSIS_SPECS:
        if man:
            add(cat, man, unit or "", star, "한국철강협회 철강통계 (KOSIS 품목별 생산량이 없을 때)")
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
        rec("customs_c", T_TRADE_C, "OK" if raw.has(T_TRADE_C) else "WARN",
            "있음 (HS·국가로 찾음)" if raw.has(T_TRADE_C) else "표 없음 -> 국가별은 관세청 API 로 받음")
        if raw.has(T_FRED):
            col = {c.lower(): c for c in raw.cols(T_FRED)}
            a = col.get("series_id") or col.get("series")
            for sid in [x for _, ss, *_ in FRED_SPECS for x in ss.split("|")]:
                try:
                    k = int(raw.q(f"SELECT COUNT(*) AS n FROM {T_FRED} WHERE {a} = :s", s=sid)["n"].iloc[0])
                except Exception:  # noqa: BLE001
                    k = 0
                rec("fred", sid, "OK" if k else "WARN", f"DB {k}행" if k else "DB 에 없음 -> FRED API/CSV 로 받음")
        else:
            rec("fred", T_FRED, "WARN", "표 없음 -> FRED API/CSV 로 받음")
        for name, kws, basis_all, *_ in KOMIS_SPECS:
            basis = [b for b in basis_all if b != "*"]
            s, lab = raw.komis(kws, KOMIS_CODES.get(name), basis)
            ok = s is not None and (not basis or "*" in basis_all or any(b.lower() in lab.lower() for b in basis))
            rec("komis", name, "OK" if ok else "WARN",
                f"{lab} {s.index.min():%Y-%m-%d}~{s.index.max():%Y-%m-%d}" if ok else
                (lab if s is None else f"{lab} (가격기준 {basis[0]} 없음)") + " -> Base_Metal_download_v6 실행 (철광석·원료탄)")
        for name, kws, *_ in WS_SPECS:
            s, lab = raw.worldsteel(kws)
            rec("worldsteel", name, "OK" if s is not None else "WARN",
                f"{lab} ~{s.index.max():%Y-%m}" if s is not None else lab + " (수동 CN_/KR_조강생산 으로 대체 가능)")
        for name, tbl, req, *_ in KOSIS_SPECS:
            s, _, lab, _ = raw.kosis(tbl, req)
            rec("kosis", name, "OK" if s is not None else "WARN", f"{lab} ~{s.index.max():%Y-%m}" if s is not None else lab)
        if raw.has(T_MKT):
            d = raw.q(f"SELECT series_id, MAX(period_end) m, COUNT(*) n FROM {T_MKT} GROUP BY series_id")
            for r in d.itertuples():
                rec("market", r.series_id, "OK", f"{int(r.n):,}행, 최근 {r.m}")
        else:
            rec("market", T_MKT, "WARN", "표 없음 -> 엔진이 처음 실행 때 수집기로 만든다 (먼저 --probe 권장)")
        ok = find_module("steel_market_collector_v", _sibling_dirs())
        rec("market", "수집기", "OK" if ok else "FAIL", (ok or "steel_market_collector_v1") + (".py 있음" if ok else ".py 없음"))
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
    for k, nm, why in [("ECOS_KEY", "ECOS", "철강 PPI·1차철강 지수 비게 됨"),
                       ("CUSTOMS_KEY", "관세청", "DB 에 없는 HS·국가별은 비게 됨"), ("FRED_KEY", "FRED", "키 없이 fredgraph.csv 로 받음")]:
        rec("keys", nm, "OK" if cfg.get(k) else "WARN", "있음" if cfg.get(k) else f"없음 ({why})")
    return pd.DataFrame(out)


OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Steel_Industry"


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
    ap = argparse.ArgumentParser(description="철강 업종 지표 생성 (DB 우선, API·크롤링 보충, 공용 저장소 저장)")
    ap.add_argument("--start", default="2010-01")
    ap.add_argument("--out", default=None)
    ap.add_argument("--db-url", default=None, help="다른 DB (테스트: sqlite:///test.db)")
    ap.add_argument("--dry-run", action="store_true", help="DB 에 아무것도 쓰지 않음 (CSV 만)")
    ap.add_argument("--no-api", action="store_true", help="API·크롤링 끄기 (DB 에 있는 것만)")
    ap.add_argument("--preflight", action="store_true", help="실행 전 점검만")
    a = ap.parse_args()
    cfg = {"START": a.start, "DB_URL": a.db_url, "DRY_RUN": a.dry_run}
    if a.no_api:
        cfg["API_FILL"] = {"ecos": False, "customs": False, "fred": False, "market": False}
        cfg["ENABLE"] = {k: True for k in COLLECTORS if k != "stock"}
    load_keys(cfg)
    eng = get_engine(a.db_url)
    if a.preflight:
        print(preflight(eng, cfg).to_string())
        sys.exit(0)
    res = build_steel_indicators(cfg, eng)
    ps = save_outputs(res, a.out, engine=eng, save_db=not a.dry_run)
    for k, p in ps.items():
        print(f"{k:<10} {p}")



# =============================================================================
# 6. 단가 진단 (대시보드에서 단가가 튈 때)
# =============================================================================
def diagnose_trade_prices(engine, cfg: dict, names: Optional[Sequence[str]] = None) -> pd.DataFrame:
    """단가 지표의 HS 별·연도별 금액(백만달러)·중량(천톤)·단가(USD/톤), 중량 없는 달 수, DB/API 출처.
    합으로 만든 단가가 튀면 어느 HS·어느 해의 중량이 비었는지(또는 단위가 다른지) 여기서 보인다."""
    raw = Raw(engine, cfg, [])
    rows = []
    for name, hs_list, meas, *_ in cfg.get("TRADE_SPECS", TRADE_SPECS):
        if "price" not in meas or (names and name not in names):
            continue
        side = "exp" if meas.startswith("exp") else "imp"
        for hs in hs_list:
            full, _ = raw.trade(hs)
            db = raw._trade_db(hs)
            if full.empty:
                rows.append({"지표": name, "HS": hs, "연도": "", "출처": "없음"})
                continue
            f = full.copy()
            f["src"] = np.where(f.index.isin(db.index), "DB", "API")
            for y, g in f.groupby(f.index.year):
                usd, kg = g[f"{side}_usd"], g[f"{side}_kg"]
                px = (usd / kg * 1000).where(kg > 0)
                rows.append({"지표": name, "HS": hs, "연도": int(y), "출처": "/".join(sorted(g["src"].unique())),
                             "개월": int(usd.notna().sum()), "중량 없는 달": int(((usd > 0) & ~(kg > 0)).sum()),
                             "금액(백만달러)": round(float(usd.sum()) / 1e6, 1), "중량(천톤)": round(float(kg.sum()) / 1e6, 1),
                             "단가 중앙값": round(float(px.median()), 0) if px.notna().any() else np.nan,
                             "단가 최대": round(float(px.max()), 0) if px.notna().any() else np.nan})
    return pd.DataFrame(rows)
