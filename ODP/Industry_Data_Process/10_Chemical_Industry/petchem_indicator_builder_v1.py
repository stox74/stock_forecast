# -*- coding: utf-8 -*-
"""
petchem_indicator_builder_v1.py -- 정유·화학 업종 지표 생성기 (v1, 2026-12-26)

기준: 지표상회 업종지표 11.정유_화학 ('22.5월호, 11-1.정유_화학데이터 시트 101열)
  정유     : Dubai, WTI, ★정제마진, 석유제품 수출, 윤활기유, PX-나프타, 벤젠-나프타
  기초유분  : ★나프타, ★에틸렌, 프로필렌, 부타디엔, 벤젠, SM, 톨루엔 + 에틸렌·부타디엔·SM-나프타
  합성수지  : LDPE, HDPE, PP, ABS, PVC + ★HDPE·PP·PVC-나프타, ABS-SM, PP-프로판
  화섬     : PX, TPA, MEG, 폴리에스터 단섬유, 미국 면화 + ★TPA-PX, MEG-나프타, 폴리에스터-(PTA,EG)
  합성고무  : SBR, NB라텍스, 천연고무 + ★SBR-(BD,SM), 라텍스-부타디엔, NB라텍스 말레이시아 수출
  기타화학  : 에폭시·BPA·ECH, PPG·PG·PO, MDI·TDI, PC, 카프로락탐, AN, 초산·초산에틸, 페놀·산화방지제, 아크릴산, DOP·2-EH, 가성소다
  비료·환경 : 암모니아·염화칼륨 수입가, 가성칼륨·탄산칼륨·복합비료 수출가, 비료 PPI, 농업기계 수출, KAU·KOC(수동), POM·메탄올
  더한 것   : 오피넷 싱가포르 제품가·크랙, 중국 내수가(GuideTrends, 참고), 관련주 주가

가격 정하는 순서 (지표상회 '제품 가격' 열은 애널리스트 자료라 무료로 그대로는 못 받음)
  1) 애널리스트 값: 수동 입력(petchem_manual_input_v1.csv, 이름 = 지표상회 열 이름) > 지표상회 엑셀(~2022-03) > 증권사 Weekly(월말 값)
     (엑셀은 petchem_price_collector_v1 --import 로 DB gl_petchem_price 에 한 번 넣음)
  2) 애널리스트 값이 없는 달: 대용 가격 = a + b x (관세청 수출·수입 단가 또는 오피넷·FRED 값, 0~1개월 시차)
     a, b, 시차는 애널리스트 값과 겹치는 달로 맞춤 (R2·오차·등급을 calib 표와 대시보드에 냄). 대용 후보가 여럿이면 R2 가 높은 것
  3) 지표상회도 관세청 단가를 쓴 열(SBR, 에폭시, BPA, ECH, PPG, PG, PO, MDI, TDI, 톨루엔, 폴리에스터, EG, PC, 라텍스, 초산 등)은
     관세청 단가를 그대로 쓰고, 지표상회 값과는 맞춰 보기만 함 (HS 가 맞는지 점검)
스프레드: 지표상회 값으로 계수·시차를 거꾸로 찾아 같게 함 (예: TPA - 0.7 x PX(1개월 전), SBR - (0.7 BD + 0.2 SM), PP - 1.2 x 프로판)

원자료 (DB 먼저, 빈 곳만 API)
  관세청   korea_monthly_trade_data (수출입 V7) -> Itemtrade API (_cache/trade4_*.csv). 단가 = 금액 / 중량 (철강 v5 와 같은 점검)
  관세청 국가별 kr_customs_trade_country_monthly -> nitemtrade API (NB라텍스 말레이시아)
  오피넷·GuideTrends·애널리스트 파일  gl_petchem_price (petchem_price_collector_v1)
  FRED     us_fred_data -> API/fredgraph: POILDUBUSDM, DCOILWTICO, PCOTTINDUSDM, PRUBBUSDM, DPROPANEMBTX, DEXCHUS
  ECOS     생산자물가 품목 이름으로 자동 탐색 (복합비료, 유기질비료)
  주가     FinanceDataReader 월말 종가

★ = 지표상회 11.정유_화학 지표 시트의 핵심 지표
Python 3.9. 코드에 이모지 없음. 키는 DATA/KEYS.py 의 KEYS (ECOS_API_KEY/BOK, CUSTOMS/ODPD, FRED), DB 는 DATA/config.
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
INDUSTRY = "정유·화학"
FILE_PREFIX = "petchem"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "series_key", "category", "unit", "source", "freq", "description", "star", "grp",
             "jipyo_name", "sort_order"]
MANUAL_CSV = "petchem_manual_input_v1.csv"
T_TRADE = "korea_monthly_trade_data"
T_TRADE_C = "kr_customs_trade_country_monthly"
T_TRADE_CI = "kr_customs_trade_country_info"
T_FRED = "us_fred_data"
T_KOMIS_I, T_KOMIS_D = "kr_komis_mineral_price_info", "kr_komis_mineral_price"
T_PC_I, T_PC_D = "gl_petchem_price_info", "gl_petchem_price"
ECOS_BASE = "https://ecos.bok.or.kr/api"
CUSTOMS_URL = "http://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"
CUSTOMS_C_URL = "http://apis.data.go.kr/1220000/nitemtrade/getNitemtradeList"
TRADE_STALE_MONTHS = 2        # DB 관세청 값이 지난달보다 이만큼 넘게 뒤처지면 API 보충
TRADE_COLS = ["exp_usd", "exp_kg", "imp_usd", "imp_kg"]

# =============================================================================
# 0. 지표 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
CATS = ["정유", "기초유분", "합성수지", "화섬", "합성고무", "기타화학", "비료·환경", "수출입", "중국 내수"]
# 애널리스트 가격 + 대용: name(=지표상회 열), Weekly 이름들, 대용 후보 [(종류, 값...)], 단위, 범주, star, 설명
#   ("trade", [HS...], "exp_price"|"imp_price") / ("opinet", 코드[, 배율]) / ("fred", 시리즈) / ("crack",) = 오피넷 싱가포르 크랙
PRICE_SPECS = [
    ("Dubai", ["Dubai"], [("opinet", "DUBAI"), ("fred", "POILDUBUSDM")], "USD/bbl", "정유", 1, "두바이유 (월말)"),
    ("WTI", ["WTI"], [("fred", "DCOILWTICO"), ("opinet", "WTI")], "USD/bbl", "정유", 0, "WTI (월말)"),
    ("정제마진", [], [("crack",)], "USD/bbl", "정유", 1, "싱가포르 정제마진 (대용: 오피넷 싱가포르 제품 가중평균 - 두바이)"),
    ("나프타", ["Naphtha"], [("opinet", "NAPHTHA", 8.9), ("trade", ["271012"], "imp_price")], "USD/톤", "기초유분", 1,
     "나프타 C&F Japan (대용: 오피넷 싱가포르 나프타 $/bbl, 관세청 2710.12 수입단가)"),
    ("에틸렌", ["Ethylene"], [("trade", ["290121"], "exp_price")], "USD/톤", "기초유분", 1, "에틸렌 FOB Korea (대용 HS 2901.21 수출단가)"),
    ("프로필렌", ["Propylene"], [("trade", ["290122"], "exp_price")], "USD/톤", "기초유분", 0, "프로필렌 FOB Korea (HS 2901.22)"),
    ("부타디엔", ["Butadiene"], [("trade", ["290124"], "exp_price")], "USD/톤", "기초유분", 0, "부타디엔 FOB Korea (HS 2901.24)"),
    ("벤젠", ["Benzene"], [("trade", ["290220"], "exp_price")], "USD/톤", "기초유분", 0, "벤젠 FOB Korea (HS 2902.20)"),
    ("SM", ["SM"], [("trade", ["290250"], "exp_price")], "USD/톤", "기초유분", 0, "SM FOB Korea (HS 2902.50)"),
    ("PX", ["PX"], [("trade", ["290243"], "exp_price")], "USD/톤", "화섬", 0, "PX FOB Korea (HS 2902.43)"),
    ("TPA", ["PTA"], [("trade", ["291736"], "exp_price")], "USD/톤", "화섬", 0, "PTA CFR China (HS 2917.36)"),
    ("MEG", ["MEG"], [("trade", ["290531"], "exp_price")], "USD/톤", "화섬", 0, "MEG CFR China (HS 2905.31)"),
    ("LDPE", ["LDPE"], [("trade", ["390110"], "exp_price")], "USD/톤", "합성수지", 0, "LDPE C&F FEA (HS 3901.10)"),
    ("HDPE", ["HDPE film"], [("trade", ["390120"], "exp_price")], "USD/톤", "합성수지", 0, "HDPE film C&F FEA (HS 3901.20)"),
    ("PP", ["PP inj"], [("trade", ["390210"], "exp_price")], "USD/톤", "합성수지", 0, "PP inj C&F FEA (HS 3902.10)"),
    ("ABS", ["ABS"], [("trade", ["390330"], "exp_price")], "USD/톤", "합성수지", 0, "ABS C&F FEA (HS 3903.30)"),
    ("PVC", ["PVC"], [("trade", ["390410"], "exp_price")], "USD/톤", "합성수지", 0, "PVC C&F FEA (HS 3904.10)"),
    ("AN", ["AN"], [("trade", ["292610"], "exp_price")], "USD/톤", "기타화학", 0, "AN C&F FEA (HS 2926.10)"),
    ("카프로락탐", ["CPLM"], [("trade", ["293371"], "exp_price")], "USD/톤", "기타화학", 0, "카프로락탐 (HS 2933.71)"),
    ("가성소다", [], [("trade", ["281512", "281511"], "exp_price")], "USD/톤", "기타화학", 1, "가성소다 (HS 2815.12 액상 + 2815.11 고상)"),
    ("미국면화", ["COTTON"], [("fred", "PCOTTINDUSDM")], "센트/파운드", "화섬", 1, "미국 면화 (대용 FRED IMF 면화 지수가격)"),
    ("천연고무", ["Natural Rubber"], [("fred", "PRUBBUSDM")], "USD/kg", "합성고무", 0, "천연고무 (대용 FRED IMF 고무)"),
    ("프로판_가격", [], [("trade", ["271112"], "imp_price"), ("fred", "DPROPANEMBTX")], "USD/톤", "기초유분", 1,
     "프로판 CP (가스신문, 대용 관세청 2711.12 수입단가·Mont Belvieu)"),
    ("부탄_가격", [], [("trade", ["271113"], "imp_price")], "USD/톤", "기초유분", 0, "부탄 CP (대용 관세청 2711.13 수입단가)"),
]
# 지표상회도 관세청 단가를 쓴 열: name, HS, 측정, 단위, 범주, star, 설명  (값 = 관세청 그대로, 지표상회는 맞춰 보기만)
CUSTOMS_SPECS = [
    ("SBR", ["400219"], "exp_price", "USD/톤", "합성고무", 0, "SBR 수출단가 (HS 4002.19)"),
    ("에폭시수지", ["390730"], "exp_price", "USD/톤", "기타화학", 0, "에폭시수지 (HS 3907.30)"),
    ("BPA", ["290723"], "exp_price", "USD/톤", "기타화학", 0, "BPA (HS 2907.23)"),
    ("ECH", ["291030"], "exp_price", "USD/톤", "기타화학", 0, "ECH (HS 2910.30)"),
    ("PPG(폴리프로필렌_글리콜)", ["390720"], "exp_price", "USD/톤", "기타화학", 0, "PPG 폴리에테르 (HS 3907.20)"),
    ("PG(프로릴렌_글리콜)", ["290532"], "exp_price", "USD/톤", "기타화학", 0, "PG (HS 2905.32)"),
    ("PO(프로필렌_옥사이드)", ["291020"], "exp_price", "USD/톤", "기타화학", 0, "PO (HS 2910.20)"),
    ("MDI", ["390931"], "exp_price", "USD/톤", "기타화학", 0, "폴리머릭 MDI (HS 3909.31)"),
    ("TDI", ["292910"], "exp_price", "USD/톤", "기타화학", 0, "이소시아네이트 TDI (HS 2929.10)"),
    ("톨루엔", ["290230"], "exp_price", "USD/톤", "기초유분", 0, "톨루엔 (HS 2902.30)"),
    ("폴리에스터(단)", ["550320"], "exp_price", "USD/톤", "화섬", 0, "폴리에스터 단섬유 (HS 5503.20)"),
    ("EG", ["290531"], "exp_price", "USD/톤", "화섬", 0, "에틸렌글리콜 (HS 2905.31)"),
    ("ABS(관세청)", ["390330"], "exp_price", "USD/톤", "합성수지", 0, "ABS (HS 3903.30)"),
    ("PC", ["390740"], "exp_price", "USD/톤", "기타화학", 0, "폴리카보네이트 (HS 3907.40)"),
    ("라텍스", ["400251"], "exp_price", "USD/톤", "합성고무", 0, "NB 라텍스 (HS 4002.51)"),
    ("초산에틸", ["291531"], "exp_price", "USD/톤", "기타화학", 0, "초산에틸 (HS 2915.31)"),
    ("초산(Acetic_Acid)", ["291521"], "exp_price", "USD/톤", "기타화학", 0, "초산 (HS 2915.21)"),
    ("산화방지제", ["381239"], "exp_price", "USD/톤", "기타화학", 0, "산화방지제 (HS 3812.39)"),
    ("페놀", ["290711"], "exp_price", "USD/톤", "기타화학", 0, "페놀 (HS 2907.11)"),
    ("아크릴산(Acrylic_Acid)", ["291611"], "exp_price", "USD/톤", "기타화학", 0, "아크릴산 (HS 2916.11)"),
    ("DOP(가소제)", ["291732"], "exp_price", "USD/톤", "기타화학", 0, "DOP (HS 2917.32)"),
    ("2-EH", ["290516"], "exp_price", "USD/톤", "기타화학", 0, "2-에틸헥산올 (HS 2905.16 옥탄올)"),
    ("암모니아_수입가", ["281410"], "imp_price", "USD/톤", "비료·환경", 1, "무수암모니아 수입단가 (HS 2814.10)"),
    ("염화칼륨_수입가", ["310420"], "imp_price", "USD/톤", "비료·환경", 0, "염화칼륨 수입단가 (HS 3104.20)"),
    ("가성칼륨_수출가", ["281520"], "exp_price", "USD/톤", "비료·환경", 0, "가성칼륨 수출단가 (HS 2815.20)"),
    ("탄산칼륨_수출가", ["283640"], "exp_price", "USD/톤", "비료·환경", 1, "탄산칼륨 수출단가 (HS 2836.40)"),
    ("복합비료_수출가", ["310520"], "exp_price", "USD/톤", "비료·환경", 1, "복합비료 NPK 수출단가 (HS 3105.20)"),
    ("POM_수출단가", ["390710"], "exp_price_kg", "USD/kg", "비료·환경", 0, "POM 수출단가 (HS 3907.10, 지표상회 단위 USD/kg)"),
    ("메탄올_수입단가", ["290511"], "imp_price", "USD/톤", "비료·환경", 0, "메탄올 수입단가 (HS 2905.11)"),
    ("윤활기유_수출단가", [], "exp_price", "USD/톤", "정유", 0, "윤활기유 수출단가 (10자리 HSK 를 cfg LUBE_HS 로)"),
]
# 수출 금액: name, HS, 측정(exp_amt 백만달러, exp_amt_k 천달러), 단위, 범주, star, 설명, 국가(없으면 None)
AMOUNT_SPECS = [
    ("석유제품_수출금액", ["2710", "2712", "2713"], "exp_amt", "백만달러", "수출입", 1,
     "석유제품 수출 (HS 2710·2712·2713 합, 지표상회는 산업부 MTI 기준)", None),
    ("화학제품_수출금액", ["2901", "2902", "2905", "2917", "2926", "2929", "3901", "3902", "3903", "3904", "3907", "4002"],
     "exp_amt", "백만달러", "수출입", 1, "석유화학 수출 (기초유분·유도품·합성수지·합성고무 HS 합, 산업부 석유화학 대용)", None),
    ("윤활기유_수출금액", [], "exp_amt_k", "천달러", "정유", 1, "윤활기유 수출 (cfg LUBE_HS)", None),
    ("NB라텍스_수출금액", ["400251"], "exp_amt_k", "천달러", "합성고무", 1, "NB 라텍스 말레이시아 수출 (장갑용)", "MY"),
    ("POM_수출금액", ["390710"], "exp_amt_k", "천달러", "비료·환경", 0, "POM 수출 (전국, 지표상회는 김천시)", None),
    ("농업기계_수출금액", ["8432", "8433", "870191", "870192", "870193", "870194", "870195"], "exp_amt_k", "천달러", "비료·환경", 0,
     "농업기계·트랙터 수출 (전국, 지표상회는 대구 달성군)", None),
]
LUBE_HS: List[str] = []   # 윤활기유 10자리 HSK (예: 수출입 V7 이 받는 2710.19 의 윤활기유 세번). 비면 윤활기유 지표 건너뜀
ECOS_NAME_SPECS = [  # name, 통계표 키워드, 항목 키워드, 단위, 범주, star, 설명
    ("복합비료_생산자물가지수", ["생산자물가지수(품목별)", "생산자물가지수"], ["복합비료"], "2020=100", "비료·환경", 1, "생산자물가 복합비료"),
    ("유기질비료_생산자물가지수", ["생산자물가지수(품목별)", "생산자물가지수"], ["유기질비료"], "2020=100", "비료·환경", 0,
     "생산자물가 유기질비료"),
]
# 스프레드: name, 제품, [(원료, 계수)], 시차(개월), 범주, star, 제품 배율  -- 지표상회 값으로 거꾸로 찾음 (오차 0)
SPREAD_SPECS = [
    ("에틸렌-나프타_스프레드", "에틸렌", [("나프타", 1.0)], 1, "기초유분", 1, 1.0),
    ("PP-나프타", "PP", [("나프타", 1.0)], 2, "합성수지", 1, 1.0),
    ("HDPE-나프타", "HDPE", [("나프타", 1.0)], 2, "합성수지", 1, 1.0),
    ("부타디엔-나프타", "부타디엔", [("나프타", 1.0)], 2, "기초유분", 0, 1.0),
    ("MEG-나프타", "MEG", [("나프타", 1.0)], 2, "화섬", 1, 1.0),
    ("PX-나프타", "PX", [("나프타", 1.0)], 1, "정유", 1, 1.0),
    ("SM-나프타", "SM", [("나프타", 1.0)], 1, "기초유분", 0, 1.0),
    ("ABS-SM", "ABS", [("SM", 1.0)], 1, "합성수지", 1, 1.0),
    ("벤젠-나프타", "벤젠", [("나프타", 1.0)], 1, "정유", 1, 1.0),
    ("TPA-PX", "TPA", [("PX", 0.7)], 1, "화섬", 1, 1.0),
    ("PVC-나프타", "PVC", [("나프타", 1.0)], 2, "합성수지", 1, 1.0),
    ("LDPE-나프타", "LDPE", [("나프타", 1.0)], 2, "합성수지", 0, 1.0),
    ("SBR-(BD,SM)", "SBR", [("부타디엔", 0.7), ("SM", 0.2)], 1, "합성고무", 1, 1.0),
    ("카프로락탐-벤젠", "카프로락탐", [("벤젠", 1.0)], 1, "기타화학", 1, 1.0),
    ("에폭시-(BPA,ECH)", "에폭시수지", [("BPA", 0.4), ("ECH", 0.5)], 1, "기타화학", 1, 1.0),
    ("BPA-벤젠", "BPA", [("벤젠", 1.0)], 1, "기타화학", 0, 1.0),
    ("PPG-PO", "PPG(폴리프로필렌_글리콜)", [("PO(프로필렌_옥사이드)", 0.75)], 1, "기타화학", 1, 1.0),
    ("PG-PO", "PG(프로릴렌_글리콜)", [("PO(프로필렌_옥사이드)", 0.5)], 1, "기타화학", 0, 1.0),
    ("폴리에스터-(PTA,EG)", "폴리에스터(단)", [("TPA", 0.85), ("EG", 0.3)], 1, "화섬", 1, 1.0),
    ("ABS-SM(관세청)", "ABS(관세청)", [("SM", 1.0)], 1, "합성수지", 0, 1.0),
    ("PC-BPA", "PC", [("BPA", 1.0)], 1, "기타화학", 0, 1.0),
    ("라텍스-부타디엔", "라텍스", [("부타디엔", 0.4)], 1, "합성고무", 1, 1.0),
    ("MDI-벤젠", "MDI", [("벤젠", 1.0)], 1, "기타화학", 1, 1.0),
    ("TDI-톨루엔", "TDI", [("톨루엔", 1.0)], 1, "기타화학", 0, 1.0),
    ("초산에틸-초산", "초산에틸", [("초산(Acetic_Acid)", 1.0)], 2, "기타화학", 1, 1.0),
    ("산화방지제-페놀", "산화방지제", [("페놀", 1.0)], 1, "기타화학", 0, 1.0),
    ("가소제-(2-EH)", "DOP(가소제)", [("2-EH", 1.0)], 1, "기타화학", 0, 1.0),
    ("프로필렌-프로판", "프로필렌", [("프로판_가격", 1.0)], 1, "기초유분", 1, 1.0),
    ("PP-프로판", "PP", [("프로판_가격", 1.2)], 1, "합성수지", 1, 1.0),
    ("가성칼륨-염화칼륨_스프레드", "가성칼륨_수출가", [("염화칼륨_수입가", 1.0)], 1, "비료·환경", 1, 1.0),
    ("POM-메탄올_스프레드", "POM_수출단가", [("메탄올_수입단가", 1.0)], 1, "비료·환경", 1, 1000.0),
    ("윤활기유-유가", "윤활기유_수출단가", [("Dubai", 1.0)], 1, "정유", 1, 1.0),
]
MANUAL_SPECS = [  # series, 등록 이름, 단위, 월 변환, derive, star, 범주, 설명  (애널리스트 가격은 이름 = 지표상회 열 이름으로 아무 열이나)
    ("KAU", "KAU", "원/톤", "last", ["yoy"], 1, "비료·환경", "KRX 할당배출권 KAU 종가 (월말)"),
    ("KOC", "KOC", "원/톤", "last", ["yoy"], 0, "비료·환경", "KRX 외부사업감축량 KOC (월말)"),
]
CRACK_W = {"GASOLINE92": 0.25, "KEROSENE": 0.15, "DIESEL500": 0.35, "HSFO180": 0.15, "NAPHTHA": 0.10}  # 싱가포르 크랙 비중
CALIB_MIN_N = 24      # 대용 가격을 a + b x 로 맞출 최소 겹침 개월 (모자라면 비율 b 만)
CALIB_LAGS = (0, 1)   # 대용 값 시차 후보 (개월)
VAT_CN = 1.13         # 중국 내수가 증치세
GT_NAMES = {"74-85-1": "에틸렌", "115-07-1": "프로필렌", "106-99-0": "부타디엔", "71-43-2": "벤젠", "100-42-5": "SM",
            "106-42-3": "PX", "100-21-0": "TPA", "107-21-1": "MEG", "9002-88-4": "HDPE", "9003-07-0": "PP",
            "9003-56-9": "ABS", "9002-86-2": "PVC", "9003-55-8": "SBR", "101-68-8": "MDI", "80-05-7": "BPA",
            "105-60-2": "카프로락탐", "1310-73-2": "가성소다", "67-56-1": "메탄올"}
PRICE_SPECS_STOCK = [  # 등록 이름, 종목코드, 묶음
    ("S-Oil_주가", "010950", "정유"), ("SK이노베이션_주가", "096770", "정유"), ("GS_주가", "078930", "정유"),
    ("LG화학_주가", "051910", "NCC"), ("롯데케미칼_주가", "011170", "NCC"), ("한화솔루션_주가", "009830", "NCC"),
    ("대한유화_주가", "006650", "NCC"), ("금호석유_주가", "011780", "합성고무"), ("효성티앤씨_주가", "298020", "화섬"),
    ("태광산업_주가", "003240", "화섬"), ("효성화학_주가", "298000", "PP·PDH"), ("SK가스_주가", "018670", "LPG·PDH"),
    ("국도화학_주가", "007690", "에폭시"), ("KPX케미칼_주가", "025000", "폴리우레탄"), ("롯데정밀화학_주가", "004000", "기타화학"),
    ("남해화학_주가", "025860", "비료"), ("한국카본_주가", "017960", "보냉재"), ("코오롱플라스틱_주가", "138490", "POM"),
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
        self._manual: Optional[pd.DataFrame] = None
        self._fred_cols: Optional[Tuple[str, str, str]] = None
        self._trade_cols: Optional[dict] = None
        self._trade_mem: Dict[str, Tuple[pd.DataFrame, str]] = {}
        self._komis: Optional[pd.DataFrame] = None
        self._komis_val: Optional[str] = None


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

    # ---------------------------------------------------------------- KOMIS (DB, 이름으로 찾기)
    # ---------------------------------------------------------------- KOMIS (DB: Base_Metal_download_v7)
    def komis(self, kws: Sequence[str], code: Optional[str] = None,
              basis_kw: Sequence[str] = (), inventory: bool = False) -> Tuple[Optional[pd.Series], str]:
        """광종코드(MNRL..., INDEX_...)가 먼저, 없으면 광종명(mineral_name)으로 찾는다. 값 열은 price (없으면 value).
        같은 광종에 가격기준이 여럿이면 basis_kw 앞쪽 단어가 이름에 든 것, 그다음 값이 많은 것.
        inventory=True 면 LME 재고량(series_id ..._INVT)만, 아니면 재고량은 뺌."""
        if not (self.has(T_KOMIS_I) and self.has(T_KOMIS_D)):
            return None, f"{T_KOMIS_D} 없음 -> Base_Metal_download_v7 실행"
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
        if len(hit):
            inv = hit["series_id"].astype(str).str.endswith("_INVT")
            hit = hit[inv] if inventory else hit[~inv]
        if hit.empty:
            return None, f"KOMIS 에 '{code or kws[0]}'" + (" LME 재고량" if inventory else "") + " 없음"
        basis_col = next((c for c in ("price_criteria_name", "price_basis_nm") if c in hit), None)
        best, best_key = None, None
        for _, r in hit.iterrows():
            d = self.q(f"SELECT period_end, {vcol} AS v FROM {T_KOMIS_D} WHERE series_id = :s", s=r["series_id"])
            if d.empty:
                continue
            bas = _norm(r.get(basis_col, "")) if basis_col else ""
            rank = next((i for i, b in enumerate(basis_kw) if _norm(b) in bas), len(basis_kw))
            key = (rank, -len(d))
            if best_key is None or key < best_key:
                best, best_key = (r, d), key
        if best is None:
            return None, f"KOMIS {code or kws[0]} 값 없음"
        r, d = best
        self.komis_last = r.to_dict()
        s = pd.Series(pd.to_numeric(d["v"], errors="coerce").values, index=pd.to_datetime(d["period_end"])).dropna().sort_index()
        lab = " ".join(str(r.get(c)) for c in (name_col, basis_col, "unit") if c and c in r and pd.notna(r.get(c)))
        return s, f"KOMIS {r['series_id']} {lab}".strip()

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
# 3. 석유화학 원자료 (gl_petchem_price: 오피넷·GuideTrends·지표상회·Weekly)
# =============================================================================
class PRaw(Raw):
    def __init__(self, engine, cfg: dict, log: List[dict]):
        super().__init__(engine, cfg, log)
        self._pc: Optional[pd.DataFrame] = None
        self._pci: Optional[pd.DataFrame] = None
        self.calib: List[dict] = []

    def _load_pc(self) -> None:
        if self._pc is not None:
            return
        if not (self.has(T_PC_I) and self.has(T_PC_D)):
            self._pc = pd.DataFrame(columns=["series_id", "period_end", "value"])
            self._pci = pd.DataFrame(columns=["series_id", "source", "code", "name", "grp", "unit", "freq"])
            return
        d = self.q(f"SELECT series_id, period_end, value FROM {T_PC_D}")
        d["period_end"] = pd.to_datetime(d["period_end"])
        d["value"] = pd.to_numeric(d["value"], errors="coerce")
        self._pc = d.dropna(subset=["value"])
        self._pci = self.q(f"SELECT series_id, source, code, name, grp, unit, freq FROM {T_PC_I}")

    def pc(self, sid: str) -> Optional[pd.Series]:
        """gl_petchem_price 한 시리즈 (원래 주기, 날짜 정렬)."""
        self._load_pc()
        g = self._pc[self._pc["series_id"] == sid]
        if g.empty:
            return None
        return pd.Series(g["value"].values, index=pd.DatetimeIndex(g["period_end"])).sort_index()

    def pc_month(self, sid: str, how: str = "last") -> Optional[pd.Series]:
        s = self.pc(sid)
        if s is None or s.empty:
            return None
        s = to_month(s, how)
        return s[s.index <= _month_end(pd.Timestamp(self.end_fetch + "-01"))]

    def kb_month(self, names: Sequence[str]) -> Tuple[Optional[pd.Series], str]:
        """증권사 Weekly 가격 열 (이름이 같은 첫 '가격' 열) 월말 값."""
        self._load_pc()
        info = self._pci[self._pci["source"] == "kb"]
        for nm in names:
            hit = info[(info["name"].astype(str).str.strip() == nm) & (info["grp"] == "가격")]
            if len(hit):
                sid = hit["series_id"].iloc[0]
                return self.pc_month(sid, "last"), sid
        return None, ""

    def sources(self) -> pd.DataFrame:
        self._load_pc()
        if self._pc.empty:
            return pd.DataFrame(columns=["source", "series", "first", "last", "rows"])
        d = self._pc.assign(source=self._pc["series_id"].str.split("|").str[0])
        return d.groupby("source").agg(series=("series_id", "nunique"), first=("period_end", "min"),
                                       last=("period_end", "max"), rows=("value", "size")).reset_index()


# =============================================================================
# 4. 관세청 단가 (철강 v5 와 같은 점검: 금액·중량이 둘 다 있는 HS 만, 단위 오류 제거)
# =============================================================================
MEASURES = {  # 측정: (단위, 계산)
    "exp_amt": ("백만달러", lambda d: d["exp_usd"] / 1e6),
    "exp_amt_k": ("천달러", lambda d: d["exp_usd"] / 1e3),
    "imp_amt": ("백만달러", lambda d: d["imp_usd"] / 1e6),
    "exp_price": ("USD/톤", lambda d: (d["exp_usd"] / d["exp_kg"] * 1000).where(d["exp_kg"] > 0)),
    "exp_price_kg": ("USD/kg", lambda d: (d["exp_usd"] / d["exp_kg"]).where(d["exp_kg"] > 0)),
    "imp_price": ("USD/톤", lambda d: (d["imp_usd"] / d["imp_kg"] * 1000).where(d["imp_kg"] > 0)),
    "exp_wgt": ("천톤", lambda d: d["exp_kg"] / 1e6),
    "imp_wgt": ("천톤", lambda d: d["imp_kg"] / 1e6),
}
PRICE_MIN_COVERAGE = 0.9
PRICE_BAND = (30.0, 100000.0)    # USD/톤 (USD/kg 는 x1000 으로 비교). 밖이면 단위·중량 오류로 보고 버림


def _clip_price(s: pd.Series, k: float = 4.0) -> pd.Series:
    """단가 이상치(소량 거래 달) 제거: 12개월 이동 중앙값의 1/k ~ k 배 밖은 버림."""
    med = s.rolling(12, min_periods=4, center=True).median()
    return s.where((s <= med * k) & (s >= med / k)) if len(s) > 12 else s


def _trade_frame(raw: Raw, hs_list: Sequence[str], getter, meas: Optional[str] = None,
                 notes: Optional[List[str]] = None, cfg: Optional[dict] = None) -> Tuple[Optional[pd.DataFrame], List[str]]:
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
    ok = (usd > 0) & (kg > 0)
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
            dr = keep[~keep].index
            notes.append(f"빠진 HS 비중이 커서 비운 달 {len(dr)}개 ({dr.min():%Y-%m}~{dr.max():%Y-%m})")
    return out.sort_index(), srcs


def trade_series(raw: Raw, name: str, hs_list: Sequence[str], meas: str, cfg: dict,
                 country: Optional[str] = None) -> Tuple[Optional[pd.Series], str]:
    """관세청 월 시리즈 (단가는 점검 후). 반환 (시리즈, 출처 메모)."""
    if not hs_list:
        return None, "HS 없음 (cfg 에 지정)"
    qc: List[str] = []
    getter = raw.trade if country is None else (lambda h: raw.trade_country(h, country))
    d, srcs = _trade_frame(raw, hs_list, getter, meas, qc, cfg)
    if d is None:
        return None, f"HS {','.join(hs_list)}" + (f"/{country}" if country else "") + " 없음 (DB·API)"
    unit, f = MEASURES[meas]
    s = f(d).replace([np.inf, -np.inf], np.nan).dropna()
    if "price" in meas:
        lo, hi = cfg.get("PRICE_BAND", PRICE_BAND)
        x = s * (1000.0 if meas.endswith("_kg") else 1.0)
        bad = (x < lo) | (x > hi)
        if bad.any():
            qc.append(f"범위 {lo:g}~{hi:g} 밖 {int(bad.sum())}개월")
            s = s[~bad]
        s = _clip_price(s).dropna()
    s = s[s.index <= _month_end(pd.Timestamp(raw.end_fetch + "-01"))]
    return (s if len(s) else None), "; ".join(srcs) + (" | 점검: " + "; ".join(qc) if qc else "")


# =============================================================================
# 5. 애널리스트 값과 대용 가격 맞추기
# =============================================================================
def calibrate(y: Optional[pd.Series], x: pd.Series, lags: Sequence[int] = CALIB_LAGS,
              min_n: int = CALIB_MIN_N) -> Tuple[Optional[dict], Optional[pd.Series]]:
    """y(애널리스트) ~ a + b * x(t - lag). 겹침이 min_n 보다 적으면 비율(b)만. 반환 (적합 정보, 대용 시리즈 전체)."""
    if y is None or not len(y.dropna()):
        return None, None
    best = None
    for lag in lags:
        xl = _lag(x, lag)
        j = pd.concat([y.rename("y"), xl.rename("x")], axis=1).dropna()
        j = j[j["x"] > 0]
        n = len(j)
        if n < 6:
            continue
        method = "선형"
        if n >= min_n:
            b, a = np.polyfit(j["x"].values, j["y"].values, 1)
            if not np.isfinite(b) or b <= 0:
                a, b, method = 0.0, float((j["y"] / j["x"]).median()), "비율"
        else:
            a, b, method = 0.0, float((j["y"] / j["x"]).median()), "비율"
        fit = a + b * j["x"]
        r2 = float(np.corrcoef(j["y"], fit)[0, 1] ** 2) if n > 2 and j["y"].std() > 0 else np.nan
        err = float((fit - j["y"]).abs().median() / max(1e-9, j["y"].abs().median()) * 100)
        info = {"lag": lag, "a": float(a), "b": float(b), "r2": r2, "err_pct": err, "n": n, "method": method,
                "overlap": f"{j.index.min():%Y-%m}~{j.index.max():%Y-%m}"}
        if best is None or (np.nan_to_num(r2, nan=-1) > np.nan_to_num(best["r2"], nan=-1)):
            best = info
    if best is None:
        return None, None
    return best, (best["a"] + best["b"] * _lag(x, best["lag"])).dropna()


def grade(r2: float, err: float) -> str:
    if not np.isfinite(r2):
        return "-"
    if r2 >= 0.85 and err <= 7:
        return "A"
    if r2 >= 0.7:
        return "B"
    if r2 >= 0.4:
        return "C"
    return "D"


def opinet_crack(raw: PRaw, cfg: dict) -> Tuple[Optional[pd.Series], str]:
    w = cfg.get("CRACK_W", CRACK_W)
    parts = {k: raw.pc_month(f"opinet|{k}", "mean") for k in w}
    dub = raw.pc_month("opinet|DUBAI", "mean")
    if dub is None:
        f, _ = raw.fred("POILDUBUSDM")
        dub = to_month(f, "mean") if f is not None else None
    have = {k: v for k, v in parts.items() if v is not None}
    if dub is None or sum(w[k] for k in have) < 0.6:
        return None, "오피넷 제품가·두바이 없음 (petchem_price_collector_v1 --only opinet)"
    df = pd.DataFrame(have).dropna()
    ws = pd.Series({k: w[k] for k in df.columns})
    prod = (df * ws).sum(axis=1) / ws.sum()
    j = pd.concat([prod, dub], axis=1).dropna()
    return (j.iloc[:, 0] - j.iloc[:, 1]), "오피넷 싱가포르 " + "+".join(f"{k} {w[k]:g}" for k in df.columns) + " - 두바이"


def proxy_series(raw: PRaw, cand: tuple, cfg: dict) -> Tuple[Optional[pd.Series], str, str]:
    """대용 후보 하나 -> (월 시리즈, 출처, recipe)."""
    kind = cand[0]
    if kind == "trade":
        s, lab = trade_series(raw, "", cand[1], cand[2], cfg)
        side = "수출" if cand[2].startswith("exp") else "수입"
        return s, f"관세청 HS {'+'.join(cand[1])} {side}단가 ({lab})", f"trade|{'+'.join(cand[1])}|{cand[2]}"
    if kind == "opinet":
        s = raw.pc_month(f"opinet|{cand[1]}", "last")
        f = float(cand[2]) if len(cand) > 2 else 1.0     # 배럴 -> 톤 (나프타 8.9 bbl/톤)
        if s is not None and f != 1.0:
            s = s * f
        return s, f"오피넷 {cand[1]} (월말" + (f", $/bbl x {f:g}" if f != 1.0 else ", $/bbl") + ")", f"opinet|{cand[1]}|last"
    if kind == "fred":
        s, lab = raw.fred(cand[1])
        s = to_month(s, "mean") if s is not None and len(s) else None
        return s, f"FRED {cand[1]} ({lab})", f"fred|{cand[1]}"
    if kind == "crack":
        s, lab = opinet_crack(raw, cfg)
        return s, lab, "calc|crack|opinet"
    return None, "", ""


def analyst_history(raw: PRaw, name: str, kb_names: Sequence[str]) -> Tuple[Optional[pd.Series], str]:
    """수동 입력 > 지표상회 > Weekly(월말)."""
    parts, labs = [], []
    m = raw.manual_series(name)
    if m is not None and len(m):
        parts.append(to_month(m, "last"))
        labs.append(f"수동 {len(m)}개월")
    j = raw.pc_month(f"jipyo|{name}", "last")
    if j is not None and len(j):
        parts.append(j)
        labs.append(f"지표상회 {j.index.min():%Y-%m}~{j.index.max():%Y-%m}")
    k, sid = raw.kb_month(kb_names) if kb_names else (None, "")
    if k is not None and len(k):
        parts.append(k)
        labs.append(f"Weekly({sid}) {k.index.min():%Y-%m}~{k.index.max():%Y-%m}")
    if not parts:
        return None, ""
    out = parts[0]
    for p in parts[1:]:
        out = out.combine_first(p)
    return out.sort_index(), ", ".join(labs)


def _fresh(s: Optional[pd.Series], raw: Raw, months: int = 3) -> bool:
    return s is not None and len(s) and s.index.max() >= _month_end(pd.Timestamp(raw.end_fetch + "-01")) - pd.offsets.MonthEnd(months)


def build_prices(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    """애널리스트 가격 열: 애널리스트 값 + 빈 달은 대용 가격(맞춘 값)."""
    n = 0
    for name, kb_names, cands, unit, cat, star, desc in cfg.get("PRICE_SPECS", PRICE_SPECS):
        hist, hlab = analyst_history(raw, name, kb_names)
        best = None
        for c in cands:
            x, lab, rec = proxy_series(raw, c, cfg)
            if x is None or not len(x):
                raw.note("proxy", name, "empty", f"{c[0]} {c[1] if len(c) > 1 else ''}: {lab}")
                continue
            fit, fitted = calibrate(hist, x, cfg.get("CALIB_LAGS", CALIB_LAGS), int(cfg.get("CALIB_MIN_N", CALIB_MIN_N)))
            score = (1 if _fresh(x, raw) else 0, np.nan_to_num(fit["r2"], nan=-1) if fit else -2)
            if best is None or score > best[0]:
                best = (score, x, lab, rec, fit, fitted)
        if hist is None and best is None:
            raw.note("price", name, "empty", "애널리스트 값·대용 모두 없음")
            continue
        src, recipe = hlab or "", f"petchem|{name}"
        final = hist
        if best is not None:
            _, x, lab, rec, fit, fitted = best
            if fit is not None:
                g = grade(fit["r2"], fit["err_pct"])
                final = hist.combine_first(fitted) if hist is not None else fitted
                lagtxt = f"(t-{fit['lag']})" if fit["lag"] else ""
                src = (f"애널리스트({hlab}) + 빈 달은 대용 {lab}: y = {fit['a']:.1f} + {fit['b']:.3f} x{lagtxt}, "
                       f"R2 {fit['r2']:.2f}, 오차 {fit['err_pct']:.1f}%, 등급 {g}")
                n += reg.add(f"{name}_대용", fitted, f"proxy|{rec}|calib", cat, unit, src, [], f"{name} 대용 가격 (맞춘 값, 전체 기간)", 0)
                raw.calib.append({"지표": name, "구분": "대용 보정", "대용": lab[:80], "시차": fit["lag"], "a": round(fit["a"], 2),
                                  "b": round(fit["b"], 4), "R2": round(fit["r2"], 3) if np.isfinite(fit["r2"]) else np.nan,
                                  "오차%": round(fit["err_pct"], 1), "겹침": fit["n"], "겹친 기간": fit["overlap"], "방법": fit["method"],
                                  "등급": g, "애널리스트 끝": f"{hist.index.max():%Y-%m}" if hist is not None else "",
                                  "대용 끝": f"{x.index.max():%Y-%m}"})
            else:
                final = hist.combine_first(x) if hist is not None else x
                src = (f"{hlab} + " if hlab else "") + f"대용 {lab} (애널리스트 값이 없어 맞추지 못함, 원값)"
                raw.calib.append({"지표": name, "구분": "대용 원값", "대용": lab[:80], "등급": "-", "겹침": 0,
                                  "대용 끝": f"{x.index.max():%Y-%m}"})
            n += reg.add(f"{name}_대용원값", x, rec, cat, "", lab, [], f"{name} 대용 원값 (보정 전)", 0)
            recipe = f"petchem|{name}|{rec}"
        n += reg.add(name, final, recipe, cat, unit, src, ["yoy"], desc, star)
        raw.note("price", name, "ok", src)
    return n


def _jipyo_compare(raw: PRaw, name: str, s: Optional[pd.Series], kind: str, scale: float = 1.0) -> None:
    j = raw.pc_month(f"jipyo|{name}", "last")
    if j is None or s is None:
        return
    x = pd.concat([j.rename("j"), (s * scale).rename("e")], axis=1).dropna()
    if len(x) < 6:
        return
    r2 = float(np.corrcoef(x["j"], x["e"])[0, 1] ** 2) if x["j"].std() > 0 and x["e"].std() > 0 else np.nan
    ratio = float((x["e"] / x["j"]).replace([np.inf, -np.inf], np.nan).median())
    err = float((x["e"] - x["j"]).abs().median() / max(1e-9, x["j"].abs().median()) * 100)
    raw.calib.append({"지표": name, "구분": kind, "대용": "", "R2": round(r2, 3) if np.isfinite(r2) else np.nan,
                      "b": round(ratio, 3), "오차%": round(err, 1), "겹침": len(x),
                      "겹친 기간": f"{x.index.min():%Y-%m}~{x.index.max():%Y-%m}",
                      "등급": grade(r2, err), "방법": "엔진 / 지표상회 중앙값 비율 = b"})


def build_customs(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    """지표상회도 관세청 단가를 쓴 열 (값 = 관세청). 수동 입력이 있으면 그 달은 수동."""
    n = 0
    lube = list(cfg.get("LUBE_HS", LUBE_HS))
    for name, hs, meas, unit, cat, star, desc in cfg.get("CUSTOMS_SPECS", CUSTOMS_SPECS):
        hs = hs or (lube if "윤활기유" in name else [])
        s, lab = trade_series(raw, name, hs, meas, cfg)
        m = raw.manual_series(name)
        if m is not None and len(m):
            s = to_month(m, "last").combine_first(s) if s is not None else to_month(m, "last")
            lab = "수동 + " + lab
        raw.note("customs", name, "ok" if s is not None else "empty", lab)
        if s is None:
            continue
        n += reg.add(name, s, f"trade|{'+'.join(hs)}|{meas}", cat, unit, f"관세청 {lab}", ["yoy"], desc, star)
        _jipyo_compare(raw, name, s, "관세청 HS 점검")
    return n


def build_amounts(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    n = 0
    lube = list(cfg.get("LUBE_HS", LUBE_HS))
    for name, hs, meas, unit, cat, star, desc, cn in cfg.get("AMOUNT_SPECS", AMOUNT_SPECS):
        hs = hs or (lube if "윤활기유" in name else [])
        s, lab = trade_series(raw, name, hs, meas, cfg, country=cn)
        raw.note("customs" if cn is None else "customs_c", name, "ok" if s is not None else "empty", lab)
        if s is None:
            continue
        n += reg.add(name, s, f"trade{'c|' + cn if cn else ''}|{'+'.join(hs)}|{meas}", cat, unit, f"관세청 {lab}",
                     ["yoy", "3m_yoy"], desc, star, derive_star=["yoy"])
        _jipyo_compare(raw, name, s, "수출금액 점검")
    return n


def build_market(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    """오피넷 싱가포르 제품가·크랙, 중국 내수가(GuideTrends), FRED 참고, ECOS 비료 PPI, 수동(KAU·KOC)."""
    n = 0
    for code, nm in (("GASOLINE92", "싱가포르_휘발유92"), ("KEROSENE", "싱가포르_등유"), ("DIESEL500", "싱가포르_경유"),
                     ("HSFO180", "싱가포르_고유황중유"), ("NAPHTHA", "싱가포르_나프타")):
        s = raw.pc_month(f"opinet|{code}", "mean")
        if s is not None:
            n += reg.add(nm, s, f"opinet|{code}|mean", "정유", "USD/bbl", "오피넷 국제 석유제품 (월평균)", ["yoy"],
                         f"{nm} 월평균", 0)
    dub = raw.pc_month("opinet|DUBAI", "mean")
    for code, nm in (("GASOLINE92", "휘발유_크랙"), ("DIESEL500", "경유_크랙"), ("KEROSENE", "등유_크랙"), ("HSFO180", "중유_크랙"),
                     ("NAPHTHA", "나프타_크랙")):
        s = raw.pc_month(f"opinet|{code}", "mean")
        if s is not None and dub is not None:
            j = pd.concat([s, dub], axis=1).dropna()
            n += reg.add(nm, j.iloc[:, 0] - j.iloc[:, 1], f"calc|crack|opinet|{code}-DUBAI", "정유", "USD/bbl",
                         "오피넷 (월평균) - 두바이", [], f"{nm} (싱가포르 제품 - 두바이)", 0)
    s, lab = opinet_crack(raw, cfg)
    if s is not None:
        n += reg.add("싱가포르_단순크랙", s, "calc|crack|opinet|weighted", "정유", "USD/bbl", lab, ["diff12"],
                     "싱가포르 제품 가중평균 - 두바이 (정제마진 대용 원값)", 0)
    fx, _ = raw.fred("DEXCHUS")
    fx = to_month(fx, "mean") if fx is not None else None
    raw._load_pc()
    gti = raw._pci[raw._pci["source"] == "gt"] if raw._pci is not None else pd.DataFrame()
    for r in gti.itertuples(index=False):
        s = raw.pc_month(r.series_id, "last")
        if s is None or fx is None:
            continue
        j = pd.concat([s, fx], axis=1).dropna()
        if j.empty:
            continue
        nm = GT_NAMES.get(r.code, r.name)
        n += reg.add(f"중국_{nm}", j.iloc[:, 0] / j.iloc[:, 1] / VAT_CN, f"gt|{r.code}|usd_exvat", "중국 내수", "USD/톤",
                     f"GuideTrends {r.name} CNY/톤 / 위안달러 / {VAT_CN}", [], f"중국 내수 {nm} (증치세 제외 달러, 참고)", 0)
    for sid, nm, unit, cat in (("DPROPANEMBTX", "미국_프로판", "USD/gal", "기초유분"), ("DHHNGSP", "미국_천연가스", "USD/MMBtu", "정유")):
        s, lab = raw.fred(sid)
        if s is not None and len(s):
            n += reg.add(nm, to_month(s, "mean"), f"fred|{sid}", cat, unit, f"FRED {sid} ({lab})", ["yoy"], f"{nm} 월평균", 0)
    for name, tkw, ikw, unit, cat, star, desc in cfg.get("ECOS_NAME_SPECS", ECOS_NAME_SPECS):
        hit = raw.ecos_resolve(tkw, ikw) if raw.cfg.get("ECOS_KEY") else None
        if not hit:
            raw.note("ecos", name, "empty", "ECOS 키 없음 또는 항목을 못 찾음 (cfg ECOS_CODES 로 지정)")
            continue
        code = cfg.get("ECOS_CODES", {}).get(name) or (hit["stat"], hit["item"])
        s, lab = raw.ecos(code[0], code[1], None)
        raw.note("ecos", name, "ok" if s is not None else "fail", f"{code[0]}/{code[1]} {hit.get('item_name', '')} {lab}")
        if s is not None and len(s.dropna()):
            n += reg.add(name, s, f"ecos|{code[0]}|{code[1]}", cat, unit, f"ECOS {code[0]}/{code[1]} {lab}", ["yoy"], desc, star)
            _jipyo_compare(raw, name, s, "ECOS 점검")
    for ser, name, unit, how, der, star, cat, desc in MANUAL_SPECS:
        s = raw.manual_series(ser)
        if s is not None and len(s):
            n += reg.add(name, to_month(s, how), f"manual|{ser}", cat, unit, f"수동 입력 ({MANUAL_CSV})", der, desc, star)
    return n


def build_spreads(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    n = 0
    for name, own, ins, lag, cat, star, sc in cfg.get("SPREAD_SPECS", SPREAD_SPECS):
        a = reg.get(own)
        parts = [(reg.get(i), w) for i, w in ins]
        if a is None or any(p is None for p, _ in parts):
            miss = [own] if a is None else []
            miss += [i for (i, _), (p, _) in zip(ins, parts) if p is None]
            raw.note("spread", name, "empty", "없음: " + ", ".join(miss))
            continue
        cost = sum(_lag(p, lag) * w for p, w in parts)
        d = (a * sc - cost).dropna()
        if d.empty:
            continue
        txt = " + ".join(f"{w:g} x {i}" for i, w in ins)
        n += reg.add(name, d, f"calc|spread|{own}|{'+'.join(f'{w:g}{i}' for i, w in ins)}|lag{lag}", cat,
                     "USD/톤" if "POM" not in name and "윤활기유" not in name else "USD/톤 (지표상회 식)", "계산", ["diff12"],
                     f"{own}{' x ' + format(sc, 'g') if sc != 1 else ''} - ({txt}) {lag}개월 전 (지표상회 {lag}M lagging)", star)
        _jipyo_compare(raw, name, d, "스프레드 식 점검")
    pp = reg.get("윤활기유_수출단가")
    du = reg.get("Dubai")
    if pp is not None and du is not None:
        d = (pp - _lag(du, 1) * 7.33).dropna()
        n += reg.add("윤활기유-유가(톤환산)", d, "calc|spread|lube-dubai*7.33|lag1", "정유", "USD/톤", "계산", ["diff12"],
                     "윤활기유 수출단가 - 두바이 x 7.33 (배럴 -> 톤, 1개월 전)", 0)
    return n


def build_stock(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    try:
        import FinanceDataReader as fdr
    except ImportError:
        raw.note("price", "-", "skip", "FinanceDataReader 미설치 (pip install finance-datareader)")
        return 0
    n = 0
    for name, sym, grp in cfg.get("PRICE_SPECS_STOCK", PRICE_SPECS_STOCK):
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


def _lag(s: Optional[pd.Series], k: int) -> Optional[pd.Series]:
    if s is None:
        return None
    x = s.copy()
    x.index = x.index + pd.offsets.MonthEnd(k)
    return x


# =============================================================================
# 6. 실행
# =============================================================================
COLLECTORS = ["prices", "customs", "amounts", "market", "spreads", "stock"]


def build_petchem_indicators(cfg: dict, engine=None, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """cfg: START, END, ENABLE{prices,customs,amounts,market,spreads,stock}, API_FILL{ecos,customs,fred}, DRY_RUN,
    키(ECOS_KEY, CUSTOMS_KEY, FRED_KEY), MANUAL_CSV, CACHE_DIR, LUBE_HS, CRACK_W, CALIB_MIN_N, CALIB_LAGS, PRICE_BAND,
    PRICE_MIN_COVERAGE, TRADE_HS_OVERRIDE, ECOS_CODES, *_SPECS"""
    engine = engine or get_engine(cfg.get("DB_URL"))
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    detail: List[dict] = []
    raw = PRaw(engine, cfg, detail)
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    runs = {"prices": build_prices, "customs": build_customs, "amounts": build_amounts, "market": build_market,
            "spreads": build_spreads, "stock": build_stock}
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
    rows = []
    for code, nm in (("NAPHTHA", "나프타"), ("DUBAI", "두바이"), ("GASOLINE92", "휘발유92"), ("DIESEL500", "경유")):
        s = raw.pc(f"opinet|{code}")
        if s is not None and len(s):
            s = s[s.index >= pd.Timestamp.today() - pd.DateOffset(years=2)]
            rows.append(pd.DataFrame({"series_id": f"opinet|{code}", "period_end": s.index, "value": s.values,
                                      "name": nm, "grp": "오피넷 일별 ($/bbl)"}))
    rawd = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["series_id", "period_end", "value", "name", "grp"])
    calib = pd.DataFrame(raw.calib)
    return {"long": reg.long_df(), "meta": reg.meta_df(), "log": pd.DataFrame(log),
            "log_detail": pd.DataFrame(detail, columns=["source", "name", "status", "note"]),
            "raw": rawd, "manual": manual_status(cfg), "calib": calib, "sources": raw.sources()}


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
    """수동 입력 항목별로 값이 몇 개, 언제까지 있는지 (KAU·KOC + 애널리스트 가격 열)."""
    raw = Raw.__new__(Raw)
    raw.cfg, raw.log, raw._manual = cfg, [], None
    m = raw.manual()
    rows = []
    specs = [(ser, unit, star, cat, desc) for ser, _, unit, _, _, star, cat, desc in MANUAL_SPECS]
    specs += [(nm, unit, star, cat, f"애널리스트 가격 (있으면 대용보다 우선) - {desc}")
              for nm, _, _, unit, cat, star, desc in PRICE_SPECS]
    for ser, unit, star, cat, desc in specs:
        g = m[m["series"] == ser]
        rows.append({"범주": cat, "series": ser, "단위": unit, "핵심": "★" if star else "", "값 개수": len(g),
                     "처음": g["period_end"].min().strftime("%Y-%m-%d") if len(g) else "",
                     "마지막": g["period_end"].max().strftime("%Y-%m-%d") if len(g) else "", "설명": desc})
    return pd.DataFrame(rows)


def preflight(engine, cfg: dict) -> pd.DataFrame:
    """실행 전 점검 (DB 는 읽기만)."""
    raw = PRaw(engine, cfg, [])
    out = []

    def rec(src, check, status, detail=""):
        out.append({"source": src, "check": check, "status": status, "detail": str(detail)[:300]})

    try:
        srcs = raw.sources()
        for s in ("jipyo", "kb", "opinet", "gt"):
            r = srcs[srcs["source"] == s]
            why = {"jipyo": "지표상회 엑셀을 petchem_price_collector_v1 --import 로 넣으면 대용 가격을 맞출 수 있음",
                   "kb": "증권사 Weekly 엑셀 (선택, 지표상회 이전·사이 기간 보강)",
                   "opinet": "petchem_price_collector_v1 --only opinet (나프타·정제마진 대용)",
                   "gt": "petchem_price_collector_v1 --only gt (중국 내수가 참고, 매일 쌓임)"}[s]
            rec("petchem", s, "OK" if len(r) else "WARN",
                f"시리즈 {int(r['series'].iloc[0])}개 {r['first'].iloc[0]:%Y-%m-%d}~{r['last'].iloc[0]:%Y-%m-%d}" if len(r) else why)
        hs_all = sorted({h for _, _, cands, *_ in PRICE_SPECS for c in cands if c[0] == "trade" for h in c[1]}
                        | {h for _, hs, *_ in CUSTOMS_SPECS for h in hs} | {h for _, hs, *_ in AMOUNT_SPECS for h in hs})
        if raw.has(T_TRADE):
            miss = [h for h in hs_all if raw._trade_db(h).empty]
            rec("customs", f"HS {len(hs_all)}개", "OK" if not miss else "WARN",
                f"DB 에 없는 HS {len(miss)}개 -> 엔진이 관세청 API 로 보충 (수출입 V7 목록에 추가 권장): {', '.join(miss[:40])}"
                if miss else "모두 DB 에 있음")
        else:
            rec("customs", T_TRADE, "WARN", "표 없음 -> 관세청 API 로만 받음")
        if not cfg.get("LUBE_HS", LUBE_HS):
            rec("customs", "윤활기유", "WARN", "cfg LUBE_HS 비어 있음 (6자리 2710.19 는 경유가 섞여 못 씀, 10자리 HSK 지정)")
        p = Path(cfg.get("MANUAL_CSV") or HERE / MANUAL_CSV)
        if p.exists():
            ms = manual_status(cfg)
            filled = ms[ms["값 개수"] > 0]
            rec("manual", MANUAL_CSV, "OK" if len(filled) else "WARN",
                f"{len(filled)}/{len(ms)} 항목 입력됨" + ("" if len(filled) else " (양식만 있음, 선택 항목)"))
        else:
            rec("manual", MANUAL_CSV, "WARN", "파일 없음")
    except Exception as ex:  # noqa: BLE001
        rec("db", "조회", "FAIL", f"{type(ex).__name__}: {ex}")
    for k, nm, why in [("ECOS_KEY", "ECOS", "비료 PPI 비게 됨"),
                       ("CUSTOMS_KEY", "관세청", "DB 에 없는 HS 는 비게 됨"), ("FRED_KEY", "FRED", "키 없이 fredgraph.csv 로 받음")]:
        rec("keys", nm, "OK" if cfg.get(k) else "WARN", "있음" if cfg.get(k) else f"없음 ({why})")
    return pd.DataFrame(out)


OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Petchem_Industry"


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
    """CSV 7종 (series, meta, snapshot, raw, manual, log, calib) + 공용 저장소 DB (중복 방지)."""
    out_dir = Path(out_dir or default_out_dir())
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = tag or _dt.date.today().strftime("%Y%m%d")
    paths = {k: out_dir / f"{FILE_PREFIX}_{k}_{tag}.csv" for k in ("series", "meta", "snapshot", "raw", "manual", "log", "calib")}
    long_df = result["long"].copy()
    long_df["period_end"] = pd.to_datetime(long_df["period_end"]).dt.strftime("%Y-%m-%d")
    long_df[LONG_COLS].to_csv(paths["series"], index=False, encoding="utf-8-sig")
    result["meta"].to_csv(paths["meta"], index=False, encoding="utf-8-sig")
    latest_snapshot(result["long"], result["meta"]).to_csv(paths["snapshot"], index=False, encoding="utf-8-sig")
    result.get("raw", pd.DataFrame()).to_csv(paths["raw"], index=False, encoding="utf-8-sig")
    result.get("manual", pd.DataFrame()).to_csv(paths["manual"], index=False, encoding="utf-8-sig")
    result.get("calib", pd.DataFrame()).to_csv(paths["calib"], index=False, encoding="utf-8-sig")
    log = pd.concat([result["log"].assign(level="source"), result["log_detail"].assign(level="detail")],
                    ignore_index=True, sort=False)
    log.to_csv(paths["log"], index=False, encoding="utf-8-sig")
    if save_db and engine is not None and len(result["long"]):
        st = _store_module().IndicatorStore(engine)
        st.ensure_tables()
        result["db_report"] = st.save(INDUSTRY, result["long"], result["meta"])
    return paths


# =============================================================================
# 7. 지표상회 표 형식
# =============================================================================
def jipyo_columns(engine_or_raw=None) -> List[str]:
    """지표상회 11-1 시트 열 순서 (엔진 이름과 같음)."""
    return ([n for n, *_ in AMOUNT_SPECS[:2]] + [n for n, *_ in PRICE_SPECS[:22]] + [n for n, *_ in SPREAD_SPECS[:14]]
            + [n for n, *_ in CUSTOMS_SPECS[:22]] + [n for n, *_ in SPREAD_SPECS[14:27]] + ["프로판_가격", "부탄_가격"]
            + [n for n, *_ in SPREAD_SPECS[27:29]] + [n for n, *_ in CUSTOMS_SPECS[22:27]] + ["가성칼륨-염화칼륨_스프레드",
            "복합비료_생산자물가지수", "유기질비료_생산자물가지수", "농업기계_수출금액", "KAU", "KOC", "POM_수출금액", "POM_수출단가",
            "메탄올_수입단가", "POM-메탄올_스프레드", "윤활기유_수출금액", "윤활기유_수출단가", "윤활기유-유가", "NB라텍스_수출금액"])


def jipyo_table(result: Dict[str, pd.DataFrame], start: str = "2010-01") -> pd.DataFrame:
    lg = result["long"]
    cols = list(dict.fromkeys(jipyo_columns()))
    w = lg[lg["name"].isin(cols)].pivot_table(index="period_end", columns="name", values="value", aggfunc="last")
    w.index = pd.to_datetime(w.index).to_period("M").astype(str)
    out = pd.DataFrame(index=w.index)
    for c in cols:
        out[c] = w[c] if c in w else np.nan
    return out[out.index >= start].sort_index()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="정유·화학 업종 지표 생성 (DB 우선, API 보충, 공용 저장소 저장)")
    ap.add_argument("--start", default="2010-01")
    ap.add_argument("--out", default=None)
    ap.add_argument("--db-url", default=None, help="다른 DB (테스트: sqlite:///test.db)")
    ap.add_argument("--dry-run", action="store_true", help="DB 에 아무것도 쓰지 않음 (CSV 만)")
    ap.add_argument("--no-api", action="store_true", help="API 끄기 (DB 에 있는 것만)")
    ap.add_argument("--preflight", action="store_true", help="실행 전 점검만")
    a = ap.parse_args()
    cfg = {"START": a.start, "DB_URL": a.db_url, "DRY_RUN": a.dry_run}
    if a.no_api:
        cfg["API_FILL"] = {"ecos": False, "customs": False, "fred": False}
        cfg["ENABLE"] = {k: True for k in COLLECTORS if k != "stock"}
    load_keys(cfg)
    eng = get_engine(a.db_url)
    if a.preflight:
        print(preflight(eng, cfg).to_string())
        sys.exit(0)
    res = build_petchem_indicators(cfg, eng)
    ps = save_outputs(res, a.out, engine=eng, save_db=not a.dry_run)
    for k, p in ps.items():
        print(f"{k:<10} {p}")
