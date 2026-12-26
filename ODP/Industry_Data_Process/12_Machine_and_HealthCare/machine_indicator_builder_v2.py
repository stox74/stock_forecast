# -*- coding: utf-8 -*-
"""
machine_indicator_builder_v2.py -- 기계·헬스케어 업종 지표 생성기 (v2, 2026-12-26)

v2: 기계류 내수출하지수 = KOSIS 101/DT_1C8016 '경기종합지수 구성지표 시계열(10차)' (ECOS 901Y067 에는 선행·동행·후행
    종합지수와 순환변동치 5개만 있고 구성지표가 없음). DB(kr_kosis_*) 에 없으면 KOSIS OpenAPI 로 직접 (KEYS['KOSIS'], 7일 캐시).
    영상 의료기기 추가: 엑스레이·CT·치과 엑스레이·엑스레이 부품(디텍터) 전국 수출 + 기업 소재지 시군구 수출
    (뷰웍스 = 경기 안양 HS 9022.90, 바텍 = 경기 화성 9022.12·13, 레이언스 = 경기 화성 9022.90, 레이 = 경기 성남 9022.12·13)
    + 경기도 HS 9022 시군구별 상위 6곳 (기업 소재지 확인용). machine_data_collector_v2 와 함께 씀

기준: 지표상회 업종지표 15.기계_헬스케어 ('22.5월호, 15-1.기계_헬스케어데이터 시트 53열)
  기계 종합   : ★기계류 내수출하지수(경기종합지수 구성지표), ★기계업종 수출금액(기계산업진흥회 -> 관세청 HS 84 등 맞춤)
  공작기계    : ★공작기계 수출(HS 8456~8463), ★일본공작기계 외수(JMTBA, 수동), ★절삭기(밀링공구, 인천 부평·연수 = 와이지-원)
  건설기계    : ★중국 굴삭기 내수 판매(수동), ★굴삭기 수출(HS 8429.52), ★중국향 굴삭기 수출, 롤러 어셈블리(HS 8431.49)
  피팅·해외건설: ★피팅 수출(HS 7307), ★해외건설 수주(OCIS)
  기계 제품   : ★콘택트렌즈(평택), 카지노모니터(인천 연수), 휴대폰케이스, ★농업기계(대구 달성군)
  MLCC        : ★MLCC 수출(HS 8532.24), ★대만 Yageo 월매출 (tw_revenue_monthly)
  헬스케어    : ★보톡스, ★필러, ★임플란트(+중국), ★진단키트(서울 송파), ★슈링크(서울 강남), ★레이저 미용기기(고양),
               고주파 미용기기(서울 금천), 체성분분석기(서울 강남), 비혈관 스텐트(평택)
  YoY 규칙 (지표상회 값으로 확인, 오차 0): 'YoY(3M)' = 3개월 합 전년비, 'YoY' = 월 전년비. 엔진은 둘 다 만들고 ★는 지표상회 쪽에
  더한 것      : 굴삭기·임플란트 중국 비중, 관련주 주가

관세청 열은 HS 후보(전국·국가별·시군구)를 여럿 두고 지표상회 값과 가장 가까운 것을 고른다 (calib 표 'HS 후보', cfg HS_CHOICE 로 고정)
시군구 열은 무역협회(지표상회 출처) 대신 관세청_시군구별 품목별 수출입실적(15134343)을 machine_data_collector_v2 이 넣은 값

원자료 (DB 먼저, 빈 곳만 API)
  관세청     korea_monthly_trade_data (수출입 V7) -> Itemtrade API (_cache/trade4_*.csv)
  국가별     kr_customs_trade_country_monthly -> nitemtrade API (_cache/tradec_*.csv)
  시군구     gl_machine_data (machine_data_collector_v2: sgg|HS|시도|시군구|exp, 지표상회 엑셀 jipyo|*)
  해외건설   kr_ocis_orders* (ocis_overseas_orders_v2), 대만 tw_revenue_monthly (tw_revenue_V8)
  ECOS·KOSIS 기계류 내수출하지수 (이름으로 찾음)
  주가       FinanceDataReader 월말 종가

★ = 지표상회 15.기계_헬스케어 지표 시트의 핵심 지표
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
INDUSTRY = "기계·헬스케어"
FILE_PREFIX = "machine"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "series_key", "category", "unit", "source", "freq", "description", "star", "grp",
             "jipyo_name", "sort_order"]
MANUAL_CSV = "machine_manual_input_v1.csv"
T_TRADE = "korea_monthly_trade_data"
T_TRADE_C = "kr_customs_trade_country_monthly"
T_TRADE_CI = "kr_customs_trade_country_info"
T_FRED = "us_fred_data"
T_KOMIS_I, T_KOMIS_D = "kr_komis_mineral_price_info", "kr_komis_mineral_price"
T_KOSIS_I, T_KOSIS_D = "kr_kosis_series_info", "kr_kosis_data"
T_PC_I, T_PC_D = "gl_machine_data_info", "gl_machine_data"
ECOS_BASE = "https://ecos.bok.or.kr/api"
CUSTOMS_URL = "http://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"
CUSTOMS_C_URL = "http://apis.data.go.kr/1220000/nitemtrade/getNitemtradeList"
TRADE_STALE_MONTHS = 2
TRADE_COLS = ["exp_usd", "exp_kg", "imp_usd", "imp_kg"]

# =============================================================================
# 0. 지표 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
CATS = ["기계 종합", "공작기계", "건설기계", "피팅·해외건설", "기계 제품", "MLCC", "헬스케어", "영상의료기기"]
SGG = lambda sido, *g: {"sgg": (sido, list(g))}   # noqa: E731
CN = {"cnty": "CN"}
# 관세청 열 (HS 후보 중 지표상회 값과 가장 가까운 것): name, [(HS 목록, 측정[, 옵션])], 단위, 범주, star, 설명, YoY 방식
#   옵션 {"cnty": "CN"} = 국가별 (nitemtrade), {"sgg": (시도, [시군구])} = 관세청 시군구별 (machine_data_collector_v2)
#   YoY 방식 "3m" = 3개월 합 전년비 (지표상회 'YoY(3M)'), "1m" = 월 전년비 (지표상회 'YoY')
CAND_SPECS = [
    ("공작기계_수출금액", [(["8456", "8457", "8458", "8459", "8460", "8461", "8462", "8463"], "exp_amt_k"),
                    (["8457", "8458", "8459", "8460", "8461"], "exp_amt_k"), (["8458", "8459", "8460", "8461", "8462"], "exp_amt_k"),
                    (["8456", "8457", "8458", "8459", "8460", "8461"], "exp_amt_k"), (["8458", "8459"], "exp_amt_k")],
     "천달러", "공작기계", 1, "공작기계 수출금액 (HS 8456~8463 금속가공기계 후보)", "3m"),
    ("절삭기_수출금액", [(["820770"], "exp_amt_k", SGG("인천", "부평구", "연수구")),
                   (["820770", "820780"], "exp_amt_k", SGG("인천", "부평구", "연수구")),
                   (["820770", "820780", "820790"], "exp_amt_k", SGG("인천", "부평구", "연수구")), (["820770"], "exp_amt_k")],
     "천달러", "공작기계", 1, "밀링용 절삭공구 수출 (인천 부평·연수 = 와이지-원, HS 8207.70)", "1m"),
    ("굴삭기_수출금액", [(["842952"], "exp_amt_k"), (["842951", "842952", "842959"], "exp_amt_k"), (["8429"], "exp_amt_k")],
     "천달러", "건설기계", 1, "굴삭기 수출금액 (HS 8429.52 360도 회전 굴착기)", "3m"),
    ("굴삭기_중국수출금액", [(["842952"], "exp_amt_k", CN), (["8429"], "exp_amt_k", CN)],
     "천달러", "건설기계", 1, "굴삭기 중국 수출금액 (관세청 국가별)", "3m"),
    ("롤러어셈블리_수출금액", [(["843149"], "exp_amt_k"), (["8431"], "exp_amt_k"), (["843141", "843142", "843149"], "exp_amt_k")],
     "천달러", "건설기계", 0, "건설기계 하부 롤러 어셈블리 수출 (HS 8431.49 굴착기 부품, 진성티이씨)", "3m"),
    ("피팅_수출금액", [(["730793"], "exp_amt_k"), (["7307"], "exp_amt_k"), (["730723", "730793"], "exp_amt_k"),
                  (["730791", "730792", "730793", "730799"], "exp_amt_k")],
     "천달러", "피팅·해외건설", 1, "관 이음쇠(피팅) 수출 (HS 7307.93 맞대기 용접식 후보, 성광벤드·태광)", "3m"),
    ("콘택트렌즈_수출금액", [(["900130"], "exp_amt_k", SGG("경기", "평택시")), (["900130"], "exp_amt_k")],
     "천달러", "기계 제품", 1, "콘택트렌즈 수출 (경기 평택 = 인터로조, HS 9001.30)", "1m"),
    ("카지노모니터_수출금액", [(["852852"], "exp_amt_k", SGG("인천", "연수구")), (["852859"], "exp_amt_k", SGG("인천", "연수구")),
                       (["852852", "852859"], "exp_amt_k", SGG("인천", "연수구")), (["852851"], "exp_amt_k", SGG("인천", "연수구")),
                       (["950430"], "exp_amt_k", SGG("인천", "연수구"))],
     "천달러", "기계 제품", 0, "카지노 모니터 수출 (인천 연수 = 토비스, HS 8528.52·59 후보)", "1m"),
    ("MLCC_수출금액", [(["853224"], "exp_amt_k"), (["853221", "853222", "853223", "853224", "853225"], "exp_amt_k"), (["8532"], "exp_amt_k")],
     "천달러", "MLCC", 1, "적층 세라믹 콘덴서(MLCC) 수출 (HS 8532.24)", "3m"),
    ("휴대폰케이스_수출금액", [(["851770", "851779"], "exp_amt_k"), (["420232"], "exp_amt_k"), (["392690"], "exp_amt_k"),
                       (["420232", "420292"], "exp_amt_k")],
     "천달러", "기계 제품", 0, "휴대폰 케이스·부품 수출 (HS 8517.70·79 / 4202.32 후보, 인탑스)", "3m"),
    ("농업기계_수출금액", [(["870191", "870192", "870193", "870194", "870195", "870190"], "exp_amt_k", SGG("대구", "달성군")),
                    (["870191", "870192", "870193", "870194", "870195", "870190", "843351", "843359", "843390", "843229"], "exp_amt_k",
                     SGG("대구", "달성군")),
                    (["870191", "870192", "870193", "870194", "870195", "870190"], "exp_amt_k"), (["8432", "8433"], "exp_amt_k")],
     "천달러", "기계 제품", 1, "농업기계(트랙터) 수출 (대구 달성군 = 대동, HS 8701.91~95)", "3m"),
    ("보툴리눔톡신_수출금액", [(["300290", "300249"], "exp_amt_k"), (["300290"], "exp_amt_k"), (["300249"], "exp_amt_k")],
     "천달러", "헬스케어", 1, "보툴리눔 톡신(보톡스) 수출 (HS 3002.90 -> 2022 개정 3002.49)", "3m"),
    ("필러_수출금액", [(["330499"], "exp_amt_k"), (["902190"], "exp_amt_k"), (["300490"], "exp_amt_k"), (["391390"], "exp_amt_k"),
                  (["300691"], "exp_amt_k")],
     "천달러", "헬스케어", 1, "필러(히알루론산) 수출 (HS 후보 3304.99 / 9021.90 / 3004.90 / 3913.90)", "3m"),
    ("임플란트_수출금액", [(["902129"], "exp_amt_k"), (["9021"], "exp_amt_k")],
     "천달러", "헬스케어", 1, "치과 임플란트 수출 (HS 9021.29)", "3m"),
    ("임플란트_중국수출금액", [(["902129"], "exp_amt_k", CN), (["9021"], "exp_amt_k", CN)],
     "천달러", "헬스케어", 1, "치과 임플란트 중국 수출 (관세청 국가별)", "3m"),
    ("진단키트_수출금액", [(["382200", "382219"], "exp_amt_k", SGG("서울", "송파구")), (["382290"], "exp_amt_k", SGG("서울", "송파구")),
                    (["300215"], "exp_amt_k", SGG("서울", "송파구")), (["382200", "382219"], "exp_amt_k")],
     "천달러", "헬스케어", 1, "진단키트 수출 (서울 송파 = 씨젠, HS 3822 진단용 시약)", "3m"),
    ("슈링크_수출금액", [(["901890"], "exp_amt_k", SGG("서울", "강남구")), (["854370"], "exp_amt_k", SGG("서울", "강남구")),
                   (["901850"], "exp_amt_k", SGG("서울", "강남구"))],
     "천달러", "헬스케어", 1, "슈링크(HIFU) 수출 (서울 강남 = 클래시스, HS 9018.90 후보)", "3m"),
    ("레이저미용기기_수출금액", [(["901890"], "exp_amt_k", SGG("경기", "고양시")), (["901320"], "exp_amt_k", SGG("경기", "고양시")),
                        (["854370"], "exp_amt_k", SGG("경기", "고양시")), (["901890", "901320"], "exp_amt_k", SGG("경기", "고양시"))],
     "천달러", "헬스케어", 1, "레이저 미용기기 수출 (경기 고양 = 루트로닉, HS 9018.90·9013.20 후보)", "3m"),
    ("고주파미용기기_수출금액", [(["901890"], "exp_amt_k", SGG("서울", "금천구")), (["854370"], "exp_amt_k", SGG("서울", "금천구")),
                        (["901850"], "exp_amt_k", SGG("서울", "금천구"))],
     "천달러", "헬스케어", 0, "고주파 미용기기 수출 (서울 금천 = 제이시스메디칼, HS 9018.90 후보)", "3m"),
    ("체성분분석기_수출금액", [(["901890"], "exp_amt_k", SGG("서울", "강남구")), (["903289"], "exp_amt_k", SGG("서울", "강남구")),
                       (["901819"], "exp_amt_k", SGG("서울", "강남구"))],
     "천달러", "헬스케어", 0, "체성분 분석기 수출 (서울 강남 = 인바디, HS 9018.19·9018.90 후보)", "3m"),
    ("비혈관스텐트_수출금액", [(["902190"], "exp_amt_k", SGG("경기", "평택시")), (["901890"], "exp_amt_k", SGG("경기", "평택시")),
                       (["901839"], "exp_amt_k", SGG("경기", "평택시"))],
     "천달러", "헬스케어", 0, "비혈관 스텐트 수출 (경기 평택 = 엠아이텍, HS 9021.90 후보)", "3m"),
    # ---- 영상 의료기기 (v2, 지표상회에 없는 독자 지표: 지표상회 값이 없어 첫 후보를 씀)
    ("엑스레이기기_수출금액", [(["902212", "902213", "902214", "902219"], "exp_amt_k"), (["9022"], "exp_amt_k")],
     "천달러", "영상의료기기", 1, "엑스레이·CT 장치 수출 (HS 9022.12~19, 전국)", "3m"),
    ("CT_수출금액", [(["902212"], "exp_amt_k")], "천달러", "영상의료기기", 0, "CT 수출 (HS 9022.12, 덴탈 CT 포함, 전국)", "3m"),
    ("치과엑스레이_수출금액", [(["902213"], "exp_amt_k")], "천달러", "영상의료기기", 0, "치과용 엑스레이 수출 (HS 9022.13, 전국)", "3m"),
    ("엑스레이부품_수출금액", [(["902290"], "exp_amt_k")], "천달러", "영상의료기기", 1,
     "엑스레이 부품·디텍터 수출 (HS 9022.90, 전국: 뷰웍스·레이언스 디텍터가 여기)", "3m"),
    ("뷰웍스_안양_수출금액", [(["902290"], "exp_amt_k", SGG("경기", "안양시")), (["902290", "902214"], "exp_amt_k", SGG("경기", "안양시")),
                       (["852589"], "exp_amt_k", SGG("경기", "안양시"))],
     "천달러", "영상의료기기", 1, "뷰웍스 소재지 경기 안양 엑스레이 디텍터 수출 (HS 9022.90, 같은 곳 다른 회사 몫이 섞일 수 있음)", "3m"),
    ("바텍_화성_수출금액", [(["902212", "902213"], "exp_amt_k", SGG("경기", "화성시")),
                      (["902212", "902213", "902214"], "exp_amt_k", SGG("경기", "화성시"))],
     "천달러", "영상의료기기", 1, "바텍 소재지 경기 화성 덴탈 CT·치과 엑스레이 수출 (HS 9022.12·13)", "3m"),
    ("레이언스_화성_수출금액", [(["902290"], "exp_amt_k", SGG("경기", "화성시"))],
     "천달러", "영상의료기기", 1, "레이언스 소재지 경기 화성 디텍터 수출 (HS 9022.90)", "3m"),
    ("레이_성남_수출금액", [(["902212", "902213"], "exp_amt_k", SGG("경기", "성남시")),
                      (["902212", "902213", "902214"], "exp_amt_k", SGG("경기", "성남시"))],
     "천달러", "영상의료기기", 1, "레이 소재지 경기 성남 덴탈 CT·치과 엑스레이 수출 (HS 9022.12·13, 생산지가 다르면 HS_CHOICE·SGG 수정)", "3m"),
]
IMAGING_SGG = {"sido": "경기", "hs": ["902212", "902213", "902214", "902290"], "top": 6}   # 경기 시군구별 HS 9022 상위 (소재지 확인용)
HS_CHOICE: Dict[str, int] = {}   # 후보 고정: {'필러_수출금액': 1} (0 부터). 비우면 지표상회 값과 가장 가까운 것
# 지표상회 값(수동 > 지표상회) + 빈 달은 대용을 맞춘 값: name, 대용 후보, 단위, 범주, star, 설명, YoY 방식
#   ("trade", [HS], 측정) / ("ecos_name", 표 키워드, 항목 키워드) / ("kosis_any", 말 목록) / ("ocis",) / ("tw", 종목코드)
#   대용 후보가 없으면 수동 입력·지표상회 값만 (일본공작기계·중국굴삭기는 협회·애널리스트 자료)
PRICE_SPECS = [
    ("기계류_내수출하지수", [("kosis_api", "101", "DT_1C8016", ["기계류내수출하"]),
                     ("kosis_any", ["기계류내수출하", "기계류 내수출하"])],
     "지수", "기계 종합", 1, "기계류 내수출하지수 (경기종합지수 선행 구성지표)", "1m"),
    ("기계업종_수출금액", [("trade", ["84"], "exp_amt_k"), ("trade", ["84", "85"], "exp_amt_k"),
                    ("trade", ["84", "85", "86", "87", "88", "89", "90"], "exp_amt_k"), ("trade", ["84", "86", "89", "90"], "exp_amt_k")],
     "천달러", "기계 종합", 1, "기계산업 수출 (한국기계산업진흥회 기준, 대용: 관세청 HS 84 등을 맞춘 값)", "3m"),
    ("일본공작기계_수출금액", [], "억엔", "공작기계", 1, "일본공작기계공업회(JMTBA) 수주 중 외수(수출) (수동 입력)", "1m"),
    ("중국굴삭기_판매", [], "대", "건설기계", 1, "중국 굴삭기 내수 판매 대수 (중국공정기계공업협회, 애널리스트 리포트, 수동 입력)", "3m"),
    ("해외건설수주", [("ocis",)], "천달러", "피팅·해외건설", 1, "해외건설 수주 (해외건설협회 OCIS, kr_ocis_orders* 를 맞춘 값)", "3m"),
    ("Yageo_매출", [("tw", "2327")], "천대만달러", "MLCC", 1, "대만 Yageo(2327) 월매출 (tw_revenue_monthly)", "3m"),
]
JIPYO_KEY = {   # 엔진 이름 -> 지표상회 15-1 시트 열 이름
    "기계류_내수출하지수": "기계류_내수출하지수(거시)", "공작기계_수출금액": "공작기계_수출금액", "일본공작기계_수출금액": "일본공작기계_수출금액",
    "절삭기_수출금액": "절삭기(밀링(milling)용공구))_수출금액", "중국굴삭기_판매": "중국굴삭기_판매수(내수)",
    "굴삭기_중국수출금액": "굴삭기수출:중국", "롤러어셈블리_수출금액": "롤러어셈블러_수출금액", "해외건설수주": "해외건설수주(건설)",
    "콘택트렌즈_수출금액": "콘텍트렌즈_수출금액", "Yageo_매출": "대만MLCC_yageo수출금액", "보툴리눔톡신_수출금액": "보툴리눔톡신(보톡스)_수출금액",
    "비혈관스텐트_수출금액": "비혈관스탠트_수출금액",
}
KOSIS_SPECS: list = []
ECOS_NAME_SPECS: list = []
MANUAL_SPECS: list = []   # 수동 보충은 PRICE_SPECS 의 이름 그대로 (일본공작기계_수출금액, 중국굴삭기_판매, 해외건설수주 등)
SHARE_SPECS = [  # 비중(%): name, 분자, 분모, 범주
    ("굴삭기_중국비중", "굴삭기_중국수출금액", "굴삭기_수출금액", "건설기계"),
    ("임플란트_중국비중", "임플란트_중국수출금액", "임플란트_수출금액", "헬스케어"),
]
CALIB_MIN_N = 24
CALIB_LAGS = (0, 1)
VAT_CN = 1.13
PRICE_SPECS_STOCK = [  # 등록 이름, 종목코드, 묶음
    ("화천기계_주가", "010660", "공작기계"), ("스맥_주가", "099440", "공작기계"), ("와이지원_주가", "019210", "공작기계"),
    ("HD현대인프라코어_주가", "042670", "건설기계"), ("HD현대건설기계_주가", "267270", "건설기계"), ("두산밥캣_주가", "241560", "건설기계"),
    ("진성티이씨_주가", "036890", "건설기계"), ("성광벤드_주가", "014620", "피팅"), ("태광_주가", "023160", "피팅"),
    ("하이록코리아_주가", "013030", "피팅"), ("인터로조_주가", "119610", "기계 제품"), ("토비스_주가", "051360", "기계 제품"),
    ("삼성전기_주가", "009150", "MLCC"), ("인탑스_주가", "049070", "기계 제품"), ("대동_주가", "000490", "기계 제품"),
    ("TYM_주가", "002900", "기계 제품"), ("휴젤_주가", "145020", "헬스케어"), ("메디톡스_주가", "086900", "헬스케어"),
    ("휴메딕스_주가", "200670", "헬스케어"), ("덴티움_주가", "145720", "헬스케어"), ("디오_주가", "039840", "헬스케어"),
    ("씨젠_주가", "096530", "헬스케어"), ("클래시스_주가", "214150", "헬스케어"), ("제이시스메디칼_주가", "287410", "헬스케어"),
    ("원텍_주가", "336570", "헬스케어"), ("인바디_주가", "041830", "헬스케어"), ("엠아이텍_주가", "179290", "헬스케어"),
    ("뷰웍스_주가", "100120", "영상의료기기"), ("바텍_주가", "043150", "영상의료기기"), ("레이언스_주가", "228850", "영상의료기기"),
    ("레이_주가", "228670", "영상의료기기"),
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


YOY_MIN_BASE = 0.05   # 전년 값이 전체 중앙값의 5% 미만이면 (수출 시작 전 등) 전년비를 비움


def _yoy(s: pd.Series, n: int = 12) -> pd.Series:
    base = s.shift(n)
    pos = s[s > 0]
    floor = float(pos.median()) * YOY_MIN_BASE if len(pos) else 0.0
    return ((s / base - 1.0) * 100.0).where(base > max(floor, 0.0))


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
# 3. 기계·헬스케어 원자료 (gl_machine_data: 관세청 시군구·지표상회, 해외건설 OCIS, 대만 월매출)
# =============================================================================
def _any_month(v: pd.Series) -> pd.DatetimeIndex:
    """'2026-11-30', '2026-11', '2026.11', '202611', 202611, datetime -> 월말."""
    out = []
    for x in v:
        t = re.sub(r"[^0-9]", "", str(x))
        if isinstance(x, (pd.Timestamp, _dt.date, _dt.datetime)):
            out.append(_month_end(pd.Timestamp(x)))
        elif len(t) >= 6 and 1990 <= int(t[:4]) <= 2100 and 1 <= int(t[4:6]) <= 12:
            out.append(_month_end(pd.Timestamp(int(t[:4]), int(t[4:6]), 1)))
        else:
            out.append(pd.NaT)
    return pd.DatetimeIndex(out)


class PRaw(Raw):
    def __init__(self, engine, cfg: dict, log: List[dict]):
        super().__init__(engine, cfg, log)
        self._pc: Optional[pd.DataFrame] = None
        self._pci: Optional[pd.DataFrame] = None
        self._kosis_info: Optional[pd.DataFrame] = None
        self._pc_ids: Optional[List[str]] = None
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

    def jipyo(self, name: str) -> Optional[pd.Series]:
        return self.pc_month(f"jipyo|{JIPYO_KEY.get(name, name)}", "last")

    def sources(self) -> pd.DataFrame:
        self._load_pc()
        if self._pc.empty:
            return pd.DataFrame(columns=["source", "series", "first", "last", "rows"])
        d = self._pc.assign(source=self._pc["series_id"].str.split("|").str[0])
        return d.groupby("source").agg(series=("series_id", "nunique"), first=("period_end", "min"),
                                       last=("period_end", "max"), rows=("value", "size")).reset_index()

    # ---------------------------------------------------------------- KOSIS OpenAPI 직접 (DB 에 표가 없을 때)
    def kosis_api(self, org: str, tbl: str, kws: Sequence[str]) -> List[Tuple[pd.Series, str, str]]:
        """KOSIS 표에서 이름에 kws 가 들어간 행들 (원계열 우선). DB(kr_kosis_*) 먼저, 없으면 OpenAPI (7일 캐시).
        반환 [(시리즈, 출처 설명, 레시피)]"""
        out: List[Tuple[pd.Series, str, str]] = []
        for col in ("c1_name", "itm_name", "c2_name"):
            s, recipe, lab, _ = self.kosis(tbl, {col: list(kws)})
            if s is not None:
                out.append((s, lab, recipe))
        if out:
            return out
        key = self.cfg.get("KOSIS_KEY")
        if not key:
            self.note("kosis", tbl, "warn", "KOSIS 키 없음 (KEYS['KOSIS']) -> OpenAPI 못 씀")
            return out
        cache = _cache_dir(self.cfg) / f"kosis_{org}_{tbl}.csv"
        d = pd.DataFrame()
        if cache.exists() and (time.time() - cache.stat().st_mtime) < 7 * 86400:
            try:
                d = pd.read_csv(cache, dtype=str)
            except Exception:  # noqa: BLE001
                d = pd.DataFrame()
        if d.empty and self.api_on("ecos"):
            url = "https://kosis.kr/openapi/Param/statisticsParameterData.do"
            base = {"method": "getList", "apiKey": key, "itmId": "ALL", "objL1": "ALL", "format": "json", "jsonVD": "Y",
                    "prdSe": "M", "orgId": org, "tblId": tbl}
            rows: List[dict] = []
            y0, y1 = int(self.start_fetch[:4]), int(self.end_fetch[:4])
            for a in range(y0, y1 + 1, 4):   # 4만 셀 제한 -> 4년씩
                b = min(a + 3, y1)
                for extra in ({}, {"objL2": "ALL"}, {"objL2": "ALL", "objL3": "ALL"}):
                    try:
                        js = _http_get(url, dict(base, startPrdDe=f"{a}01", endPrdDe=f"{b}12", **extra)).json()
                    except Exception as ex:  # noqa: BLE001
                        self.note("kosis", tbl, "fail", f"OpenAPI {type(ex).__name__}: {ex}")
                        js = None
                        break
                    if isinstance(js, list):
                        rows.extend(js)
                        break
                    err = str((js or {}).get("err", ""))
                    if err not in ("20", "21"):     # 20·21 = 분류 인자 부족 -> objL2 더해서 다시
                        self.note("kosis", tbl, "fail", f"OpenAPI err {err} {(js or {}).get('errMsg', '')}")
                        break
            d = pd.DataFrame(rows)
            if len(d):
                d = d.astype(str)
                cache.parent.mkdir(parents=True, exist_ok=True)
                d.to_csv(cache, index=False, encoding="utf-8-sig")
        if d.empty or "DT" not in d:
            return out
        lab_cols = [c for c in d.columns if re.match(r"^(C\d_NM|ITM_NM)$", c)]
        d["_lab"] = d[lab_cols].fillna("").agg(" / ".join, axis=1)
        nk = [_norm(k) for k in kws]
        hit = d[d["_lab"].map(lambda t: any(k in _norm(t) for k in nk))]
        for lab, g in sorted(hit.groupby("_lab"), key=lambda kv: (any(w in kv[0] for w in ("증감", "%", "전년", "순환")), kv[0])):
            s = pd.Series(pd.to_numeric(g["DT"], errors="coerce").values, index=_any_month(g["PRD_DE"])).dropna()
            s = s[s.index.notna()].sort_index()
            s = s[~s.index.duplicated(keep="last")]
            if len(s) >= 12:
                out.append((s, f"KOSIS {org}/{tbl} {lab} (OpenAPI)", f"kosis|{org}/{tbl}|{lab}"))
        if not out:
            self.note("kosis", tbl, "warn", f"{tbl} 에 {list(kws)} 행 없음 (분류 이름: {', '.join(sorted(d['_lab'].unique())[:6])})")
        return out

    # ---------------------------------------------------------------- 관세청 시군구 (machine_data_collector)
    def sgg(self, hs_list: Sequence[str], sido: str, sggs: Sequence[str], side: str = "exp") -> Tuple[Optional[pd.Series], str]:
        """시군구별 수출금액 (USD) 합 -> 천달러. 시군구 이름은 '시·군·구' 를 뗀 글자가 들어 있으면 같은 곳."""
        self._load_pc()
        if self._pc_ids is None:
            self._pc_ids = sorted(self._pc["series_id"].unique())
        keys = [re.sub(r"(시|군|구)$", "", re.sub(r"\s", "", g)) for g in sggs]
        parts, used = [], set()
        for hs in hs_list:
            pref = f"sgg|{hs}|{sido}|"
            for sid in self._pc_ids:
                if not (sid.startswith(pref) and sid.endswith(f"|{side}")):
                    continue
                nm = sid.split("|")[3]
                if any(k and k in re.sub(r"\s", "", nm) for k in keys):
                    s = self.pc_month(sid, "last")
                    if s is not None:
                        parts.append(s)
                        used.add(f"{hs} {nm}")
        if not parts:
            return None, f"시군구 자료 없음 ({sido} {','.join(sggs)} HS {','.join(hs_list)}) -> machine_data_collector_v2 --only sgg"
        s = pd.concat(parts, axis=1).sum(axis=1, min_count=1) / 1000.0
        return s.dropna(), f"관세청 시군구 {', '.join(sorted(used))[:150]}"

    # ---------------------------------------------------------------- 해외건설협회 (ocis_overseas_orders_v2 의 표)
    def ocis(self) -> Tuple[Optional[pd.Series], str]:
        for t in self.cfg.get("OCIS_TABLES", ["kr_ocis_orders", "kr_ocis_orders_monthly", "kr_ocis_overseas_orders"]):
            if not self.has(t):
                continue
            try:
                d = self.q(f"SELECT * FROM {t}")
                if d.empty:
                    continue
                cl = {c.lower(): c for c in d.columns}
                dc = cl.get("period_end") or cl.get("date") or next((cl[c] for c in cl if "ym" in c or "month" in c), None)
                vc = cl.get("value") or next((cl[c] for c in cl if c in ("amount", "amt", "value_usd", "orders", "contract_amt")), None)
                sc = cl.get("series_id") or cl.get("series") or cl.get("kind") or cl.get("item")
                if not (dc and vc):
                    continue
                pick = self.cfg.get("OCIS_SERIES")
                if sc:
                    ids = d[sc].astype(str)
                    if not pick:
                        pri = [i for i in ids.unique() if "MONTH_M" in i.upper()] or \
                              [i for i in ids.unique() if "MONTH" in i.upper() and ("TOT" in i.upper() or "합" in i)]
                        pick = pri[0] if pri else ids.value_counts().index[0]
                    d = d[ids == str(pick)]
                s = pd.Series(pd.to_numeric(d[vc], errors="coerce").values, index=_any_month(d[dc])).dropna()
                s = s[s.index.notna()]
                s = s.groupby(s.index.map(_month_end)).sum()
                if len(s):
                    return s.sort_index(), f"OCIS {t}" + (f" {sc}={pick}" if sc else "")
            except Exception as ex:  # noqa: BLE001
                self.note("ocis", t, "warn", f"{type(ex).__name__}: {ex}")
        return None, "kr_ocis_orders 없음 -> ocis_overseas_orders_v2 --backfill 실행 (또는 수동 입력 '해외건설수주')"

    # ---------------------------------------------------------------- 대만 월매출 (tw_revenue_V8 의 tw_revenue_monthly)
    def tw(self, code: str) -> Tuple[Optional[pd.Series], str]:
        t = self.cfg.get("TW_TABLE", "tw_revenue_monthly")
        if not self.has(t):
            return None, f"{t} 없음 -> tw_revenue_V8 run"
        try:
            cl = {c.lower(): c for c in self.cols(t)}
            cc = next((cl[c] for c in ("stock_id", "code", "stock_code", "ticker", "symbol", "company_id", "co_id") if c in cl), None)
            vc = next((cl[c] for c in ("revenue", "monthly_revenue", "rev", "value", "revenue_k", "sales") if c in cl), None)
            dc = next((cl[c] for c in ("period_end", "date", "ym", "yyyymm", "month_end", "period") if c in cl), None)
            if not (cc and vc):
                return None, f"{t} 열을 못 찾음 ({', '.join(cl)[:150]})"
            d = self.q(f"SELECT * FROM {t} WHERE {cc} = :c", c=code)
            if d.empty:
                d = self.q(f"SELECT * FROM {t} WHERE {cc} = :c", c=int(code)) if code.isdigit() else d
            if d.empty:
                return None, f"{t} 에 {code} 없음"
            if dc:
                idx = _any_month(d[dc])
            elif "year" in cl and "month" in cl:
                idx = pd.to_datetime(d[cl["year"]].astype(int).astype(str) + "-" + d[cl["month"]].astype(int).astype(str) + "-01")
            else:
                return None, f"{t} 날짜 열 없음"
            s = pd.Series(pd.to_numeric(d[vc], errors="coerce").values, index=pd.DatetimeIndex(idx)).dropna()
            s = s[s.index.notna()]
            s = s.groupby(s.index.map(_month_end)).last()
            return s.sort_index(), f"{t} {code} {vc}"
        except Exception as ex:  # noqa: BLE001
            return None, f"{t} 읽기 실패 {type(ex).__name__}: {ex}"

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



# =============================================================================
# 4. 관세청 (철강 v5 와 같은 단가 점검)
# =============================================================================
MEASURES = {  # 측정: (단위, 계산)
    "exp_amt": ("백만달러", lambda d: d["exp_usd"] / 1e6),
    "exp_amt_k": ("천달러", lambda d: d["exp_usd"] / 1e3),
    "imp_amt": ("백만달러", lambda d: d["imp_usd"] / 1e6),
    "exp_price": ("USD/톤", lambda d: (d["exp_usd"] / d["exp_kg"] * 1000).where(d["exp_kg"] > 0)),
    "exp_price_kg": ("USD/kg", lambda d: (d["exp_usd"] / d["exp_kg"]).where(d["exp_kg"] > 0)),
    "imp_price": ("USD/톤", lambda d: (d["imp_usd"] / d["imp_kg"] * 1000).where(d["imp_kg"] > 0)),
    "exp_wgt": ("천톤", lambda d: d["exp_kg"] / 1e6),
    "imp_wgt_t": ("톤", lambda d: d["imp_kg"] / 1e3),
    "exp_wgt_t": ("톤", lambda d: d["exp_kg"] / 1e3),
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
# 5. 대용 맞추기·후보 고르기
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


def _jipyo_compare(raw: PRaw, name: str, s: Optional[pd.Series], kind: str, scale: float = 1.0) -> None:
    j = raw.jipyo(name)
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


def analyst_history(raw: PRaw, name: str) -> Tuple[Optional[pd.Series], str]:
    """수동 입력 > 지표상회."""
    parts, labs = [], []
    m = raw.manual_series(name)
    if m is not None and len(m):
        parts.append(to_month(m, "last"))
        labs.append(f"수동 {len(m)}개월")
    j = raw.jipyo(name)
    if j is not None and len(j):
        parts.append(j)
        labs.append(f"지표상회 {j.index.min():%Y-%m}~{j.index.max():%Y-%m}")
    if not parts:
        return None, ""
    out = parts[0]
    for p in parts[1:]:
        out = out.combine_first(p)
    return out.sort_index(), ", ".join(labs)


def _fresh(s: Optional[pd.Series], raw: Raw, months: int = 3) -> bool:
    return s is not None and len(s) and s.index.max() >= _month_end(pd.Timestamp(raw.end_fetch + "-01")) - pd.offsets.MonthEnd(months)


def _fx(raw: Raw, sid: str) -> Optional[pd.Series]:
    s, _ = raw.fred(sid)
    return to_month(s, "mean") if s is not None and len(s) else None


def _match(j: Optional[pd.Series], s: Optional[pd.Series]) -> Tuple[float, int]:
    """지표상회 값과 엔진 값의 중앙값 상대오차 (%) 와 겹친 개월."""
    if j is None or s is None:
        return np.nan, 0
    x = pd.concat([j.rename("j"), s.rename("e")], axis=1).dropna()
    x = x[x["j"].abs() > 0]
    if len(x) < 12:
        return np.nan, len(x)
    return float((x["e"] / x["j"] - 1).abs().median() * 100), len(x)


def _cand_parts(c: tuple) -> Tuple[List[str], str, dict]:
    return list(c[0]), c[1], (c[2] if len(c) > 2 and isinstance(c[2], dict) else {})


def _cand_label(hs: Sequence[str], meas: str, opt: dict) -> str:
    lab = "+".join(hs) + f" {meas}"
    if opt.get("cnty"):
        lab += f" {opt['cnty']}"
    if opt.get("sgg"):
        lab += f" {opt['sgg'][0]} {','.join(opt['sgg'][1])}"
    return lab


def cand_series(raw: PRaw, name: str, c: tuple, cfg: dict) -> Tuple[Optional[pd.Series], str]:
    hs, meas, opt = _cand_parts(c)
    if opt.get("sgg"):
        return raw.sgg(hs, opt["sgg"][0], opt["sgg"][1])
    return trade_series(raw, name, hs, meas, cfg, country=opt.get("cnty"))


def _derive(kind: str) -> Tuple[List[str], Tuple[str, ...]]:
    return (["yoy", "3m_yoy"], ("3m_yoy",)) if kind == "3m" else (["yoy", "3m_yoy"], ("yoy",))


def build_customs(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    """관세청 열 (전국·국가별·시군구): HS 후보마다 계산해 지표상회 값과 가장 가까운 것 (cfg HS_CHOICE 로 고정).
    수동 입력이 있으면 그 달은 수동."""
    n = 0
    fixed = cfg.get("HS_CHOICE", HS_CHOICE)
    for name, cands, unit, cat, star, desc, kind in cfg.get("CAND_SPECS", CAND_SPECS):
        j = raw.jipyo(name)
        tried = []
        for k, c in enumerate(cands):
            s, lab = cand_series(raw, name, c, cfg)
            err, ov = _match(j, s)
            tried.append((k, c, s, lab, err, ov))
        ok = [t for t in tried if t[2] is not None]
        if not ok:
            why = "; ".join(f"{_cand_label(*_cand_parts(t[1]))}: {t[3]}" for t in tried)[:250]
            hist, hlab = analyst_history(raw, name)
            if hist is not None:   # 관세청 자료가 없어도 지표상회·수동 값은 보여 줌
                der, dstar = _derive(kind)
                n += reg.add(name, hist, f"machine|{name}|hist", cat, unit, f"{hlab} (관세청 자료 없음)", der, desc, star, derive_star=dstar)
                raw.note("customs", name, "partial", f"{hlab} 만 | {why}")
            else:
                raw.note("customs", name, "empty", why)
            continue
        if name in fixed and 0 <= int(fixed[name]) < len(tried) and tried[int(fixed[name])][2] is not None:
            pick, why = tried[int(fixed[name])], "cfg HS_CHOICE"
        else:
            scored = [t for t in ok if np.isfinite(t[4])]
            pick, why = (min(scored, key=lambda t: t[4]), "지표상회와 가장 가까움") if scored else (ok[0], "첫 후보 (지표상회 값 없음)")
        for t in tried:
            raw.calib.append({"지표": name, "구분": "HS 후보", "대용": _cand_label(*_cand_parts(t[1])) + (" <- 선택" if t is pick else ""),
                              "오차%": round(t[4], 1) if np.isfinite(t[4]) else np.nan, "겹침": t[5],
                              "등급": ("A" if t[4] <= 3 else "B" if t[4] <= 8 else "C" if t[4] <= 20 else "D") if np.isfinite(t[4]) else "-",
                              "방법": "엔진/지표상회 - 1 의 중앙값" if t is not pick else f"선택: {why}",
                              "대용 끝": f"{t[2].index.max():%Y-%m}" if t[2] is not None else (t[3] or "")[:60]})
        _, c, s, lab, err, ov = pick
        hs, meas, opt = _cand_parts(c)
        m = raw.manual_series(name)
        if m is not None and len(m):
            s = to_month(m, "last").combine_first(s)
            lab = "수동 + " + lab
        der, dstar = _derive(kind)
        rkey = "sgg" if opt.get("sgg") else "trade"
        n += reg.add(name, s, f"{rkey}|{'+'.join(hs)}|{meas}" + (f"|{opt['cnty']}" if opt.get("cnty") else "")
                     + (f"|{opt['sgg'][0]}|{','.join(opt['sgg'][1])}" if opt.get("sgg") else ""), cat, unit,
                     f"관세청 {_cand_label(hs, meas, opt)} ({why}" + (f", 지표상회 오차 {err:.1f}%" if np.isfinite(err) else "") + f") {lab}",
                     der, desc, star, derive_star=dstar)
        warn = np.isfinite(err) and err > 20
        raw.note("customs", name, "partial" if warn else "ok", f"{_cand_label(hs, meas, opt)} {why}"
                 + (f" | 지표상회와 {err:.0f}% 차이 -> HS 후보 확인 (CAND_SPECS·HS_CHOICE)" if warn else ""))
    return n


def proxy_series(raw: PRaw, cand: tuple, cfg: dict) -> Tuple[Optional[pd.Series], str, str]:
    kind = cand[0]
    if kind == "trade":
        s, lab = trade_series(raw, "", cand[1], cand[2], cfg)
        return s, f"관세청 HS {'+'.join(cand[1])} ({lab})", f"trade|{'+'.join(cand[1])}|{cand[2]}"
    if kind == "ecos_name":
        hit = raw.ecos_resolve(cand[1], cand[2]) if raw.cfg.get("ECOS_KEY") else None
        if not hit:
            return None, "ECOS 항목 못 찾음 (ECOS 키·cfg ECOS_CODES)", ""
        s, lab = raw.ecos(hit["stat"], hit["item"], None)
        return s, f"ECOS {hit['stat']}/{hit['item']} {hit.get('item_name', '')}", f"ecos|{hit['stat']}|{hit['item']}"
    if kind == "kosis_any":
        for col in ("itm_name", "c1_name", "c2_name"):
            s, recipe, lab, _ = raw.kosis(None, {col: cand[1]})
            if s is not None:
                return s, lab, recipe
        return None, f"KOSIS 에 {cand[1]} 없음", ""
    if kind == "ocis":
        s, lab = raw.ocis()
        return s, lab, "ocis|orders"
    if kind == "tw":
        s, lab = raw.tw(cand[1])
        return s, lab, f"tw|{cand[1]}"
    return None, "", ""


def proxy_list(raw: PRaw, cand: tuple, cfg: dict) -> List[Tuple[Optional[pd.Series], str, str]]:
    """대용 후보 하나 -> 시계열 목록 (KOSIS 표는 행이 여럿일 수 있음)."""
    if cand[0] == "kosis_api":
        got = raw.kosis_api(cand[1], cand[2], cand[3])
        return got or [(None, f"KOSIS {cand[1]}/{cand[2]} 에 {cand[3]} 없음 (KEYS['KOSIS'] 확인)", "")]
    return [proxy_series(raw, cand, cfg)]


def build_prices(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    """지표상회 값(수동 > 지표상회) + 빈 달은 대용을 맞춘 값 (최신 값이 있는 후보 중 R2 최대). 대용이 없으면 수동·지표상회만."""
    n = 0
    for name, cands, unit, cat, star, desc, kind in cfg.get("PRICE_SPECS", PRICE_SPECS):
        hist, hlab = analyst_history(raw, name)
        best = None
        xs = [(c, t) for c in cands for t in proxy_list(raw, c, cfg)]
        for c, (x, lab, rec) in xs:
            if x is None or not len(x):
                raw.note("proxy", name, "empty", f"{c[0]}: {lab}")
                continue
            fit, fitted = calibrate(hist, x, cfg.get("CALIB_LAGS", CALIB_LAGS), int(cfg.get("CALIB_MIN_N", CALIB_MIN_N)))
            score = (1 if _fresh(x, raw) else 0, np.nan_to_num(fit["r2"], nan=-1) if fit else -2)
            if best is None or score > best[0]:
                best = (score, x, lab, rec, fit, fitted)
        if hist is None and best is None:
            raw.note("price", name, "empty", "지표상회 값·수동·대용 모두 없음" + (" (수동 입력 항목)" if not cands else ""))
            continue
        final, src, recipe = hist, hlab, f"machine|{name}"
        if best is not None:
            _, x, lab, rec, fit, fitted = best
            if fit is not None:
                g = grade(fit["r2"], fit["err_pct"])
                final = hist.combine_first(fitted)
                lagtxt = f"(t-{fit['lag']})" if fit["lag"] else ""
                src = (f"{hlab} + 빈 달은 대용 {lab}: y = {fit['a']:.1f} + {fit['b']:.4g} x{lagtxt}, "
                       f"R2 {fit['r2']:.2f}, 오차 {fit['err_pct']:.1f}%, 등급 {g}")
                n += reg.add(f"{name}_대용", fitted, f"proxy|{rec}|calib", cat, unit, src, [], f"{name} 대용 (맞춘 값)", 0)
                raw.calib.append({"지표": name, "구분": "대용 보정", "대용": lab[:80], "시차": fit["lag"], "a": round(fit["a"], 2),
                                  "b": round(fit["b"], 6), "R2": round(fit["r2"], 3) if np.isfinite(fit["r2"]) else np.nan,
                                  "오차%": round(fit["err_pct"], 1), "겹침": fit["n"], "겹친 기간": fit["overlap"], "방법": fit["method"],
                                  "등급": g, "애널리스트 끝": f"{hist.index.max():%Y-%m}", "대용 끝": f"{x.index.max():%Y-%m}"})
            else:
                final = hist.combine_first(x) if hist is not None else x
                src = (f"{hlab} + " if hlab else "") + f"대용 {lab} (지표상회 값과 겹치지 않아 원값)"
                raw.calib.append({"지표": name, "구분": "대용 원값", "대용": lab[:80], "등급": "-", "겹침": 0,
                                  "대용 끝": f"{x.index.max():%Y-%m}"})
            n += reg.add(f"{name}_대용원값", x, rec, cat, "", lab, [], f"{name} 대용 원값", 0)
            recipe = f"machine|{name}|{rec}"
        der, dstar = _derive(kind)
        n += reg.add(name, final, recipe, cat, unit, src, der, desc, star, derive_star=dstar)
        raw.note("price", name, "ok" if final is not None and final.index.max() >= pd.Timestamp("2023-01-01") else "partial",
                 src + ("" if final is not None and final.index.max() >= pd.Timestamp("2023-01-01")
                        else " | 2022-03 뒤 값 없음 -> 수동 입력(machine_manual_input_v1.csv) 또는 대용 자료"))
    return n


def build_extra(reg: SeriesRegistry, raw: PRaw, cfg: dict) -> int:
    """독자 지표: 중국 비중, 경기도 영상 의료기기(HS 9022) 시군구별 상위."""
    n = 0
    spec = cfg.get("IMAGING_SGG", IMAGING_SGG)
    raw._load_pc()
    ids = sorted(raw._pc["series_id"].unique()) if len(raw._pc) else []
    by: Dict[str, List[pd.Series]] = {}
    for sid in ids:
        p = sid.split("|")
        if len(p) == 5 and p[0] == "sgg" and p[1] in spec["hs"] and p[2] == spec["sido"] and p[4] == "exp":
            x = raw.pc_month(sid, "last")
            if x is not None:
                by.setdefault(p[3], []).append(x)
    tot = {nm: pd.concat(v, axis=1).sum(axis=1, min_count=1) / 1000.0 for nm, v in by.items()}
    rank = sorted(tot, key=lambda nm: -float(tot[nm].tail(12).sum()))
    for nm in rank[:int(spec.get("top", 6))]:
        n += reg.add(f"영상_{spec['sido']}_{nm}_수출금액", tot[nm], f"sgg|9022|{spec['sido']}|{nm}", "영상의료기기", "천달러",
                     f"관세청 시군구 {spec['sido']} {nm} HS {'+'.join(spec['hs'])}", ["3m_yoy"],
                     f"{spec['sido']} {nm} 엑스레이·CT·디텍터 수출 (최근 12개월 상위 {spec.get('top', 6)}곳)", 0)
    if not tot:
        raw.note("extra", "영상_시군구", "empty", f"gl_machine_data 에 sgg|9022xx|{spec['sido']} 없음 -> machine_data_collector_v2 --only sgg")
    for name, num, den, cat in cfg.get("SHARE_SPECS", SHARE_SPECS):
        a, b = reg.get(num), reg.get(den)
        if a is None or b is None:
            raw.note("extra", name, "empty", f"없음: {num if a is None else den}")
            continue
        a3, b3 = a.rolling(3).sum(), b.rolling(3).sum()
        n += reg.add(name, (a3 / b3 * 100).where(b3 > 0), f"share|{num}|{den}|3m", cat, "%",
                     f"{num} / {den} (3개월 합)", ["diff12"], f"{name} (3개월 합 기준 %)", 0)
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
COLLECTORS = ["customs", "prices", "extra", "stock"]


def build_machine_indicators(cfg: dict, engine=None, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """cfg: START, END, ENABLE{customs,prices,extra,stock}, API_FILL{ecos,customs,fred}, DRY_RUN,
    키(ECOS_KEY, CUSTOMS_KEY, FRED_KEY), MANUAL_CSV, CACHE_DIR, HS_CHOICE, CALIB_MIN_N, CALIB_LAGS,
    TRADE_HS_OVERRIDE, ECOS_CODES, OCIS_TABLES, OCIS_SERIES, TW_TABLE, *_SPECS"""
    engine = engine or get_engine(cfg.get("DB_URL"))
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    detail: List[dict] = []
    raw = PRaw(engine, cfg, detail)
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    runs = {"customs": build_customs, "prices": build_prices, "extra": build_extra, "stock": build_stock}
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
    for name, *_ in cfg.get("CAND_SPECS", CAND_SPECS):
        s = reg.get(name)
        if s is not None:
            _jipyo_compare(raw, name, s, "지표상회 점검")
    return {"long": reg.long_df(), "meta": reg.meta_df(), "log": pd.DataFrame(log),
            "log_detail": pd.DataFrame(detail, columns=["source", "name", "status", "note"]),
            "raw": pd.DataFrame(columns=["series_id", "period_end", "value", "name", "grp"]),
            "manual": manual_status(cfg), "calib": pd.DataFrame(raw.calib), "sources": raw.sources()}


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
    cfg.setdefault("KOSIS_KEY", pick("KOSIS", "KOSIS_API_KEY"))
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
    raw = Raw.__new__(Raw)
    raw.cfg, raw.log, raw._manual = cfg, [], None
    m = raw.manual()
    rows = []
    specs = [(nm, unit, star, cat, ("수동 입력 (지표상회 값 뒤를 이어 적기) - " if not cands else
                                     "지표상회 값 대신 (있으면 대용보다 우선) - ") + desc)
             for nm, cands, unit, cat, star, desc, _ in PRICE_SPECS]
    specs += [(nm, unit, star, cat, f"관세청 값 대신 (있으면 그 달 우선) - {desc}")
              for nm, cands, unit, cat, star, desc, _k in CAND_SPECS if any(len(c) > 2 and c[2].get("sgg") for c in cands)]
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
        for s, why in (("jipyo", "지표상회 엑셀을 machine_data_collector_v2 --import 로 넣으면 HS 후보 선택·대용 맞춤이 됨"),
                       ("sgg", "machine_data_collector_v2 --only sgg (관세청_시군구별 품목별 수출입실적 15134343 활용신청)")):
            r = srcs[srcs["source"] == s]
            rec("machine", s, "OK" if len(r) else "WARN",
                f"시리즈 {int(r['series'].iloc[0])}개 {r['first'].iloc[0]:%Y-%m-%d}~{r['last'].iloc[0]:%Y-%m-%d}" if len(r) else why)
        hs_all = sorted({h for _, cands, *_ in CAND_SPECS for c in cands if not (len(c) > 2 and c[2].get("sgg")) for h in c[0]}
                        | {h for _, cands, *_ in PRICE_SPECS for c in cands if c[0] == "trade" for h in c[1]})
        if raw.has(T_TRADE):
            miss = [h for h in hs_all if raw._trade_db(h).empty]
            rec("customs", f"HS {len(hs_all)}개", "OK" if not miss else "WARN",
                f"DB 에 없는 HS {len(miss)}개 -> 관세청 API 로 보충 (수출입 V7 목록에 추가 권장): {', '.join(miss)}" if miss else "모두 DB 에 있음")
        else:
            rec("customs", T_TRADE, "WARN", "표 없음 -> 관세청 API 로만 받음")
        rec("customs_c", T_TRADE_C, "OK" if raw.has(T_TRADE_C) else "WARN",
            "있음" if raw.has(T_TRADE_C) else "없음 -> 굴삭기·임플란트 중국 수출은 관세청 국가별 API (nitemtrade) 로 받음")
        kh = raw.kosis_api("101", "DT_1C8016", ["기계류내수출하"])
        rec("kosis", "기계류 내수출하지수", "OK" if kh else "WARN",
            "; ".join(f"{lab} {x.index.min():%Y-%m}~{x.index.max():%Y-%m}" for x, lab, _ in kh[:3]) if kh
            else "KOSIS 101/DT_1C8016 못 읽음 (KEYS['KOSIS'] 확인, 또는 KOSIS_API 등록표에 DT_1C8016 추가)")
        s, lab = raw.ocis()
        rec("ocis", "해외건설수주", "OK" if s is not None else "WARN",
            f"{lab} {s.index.min():%Y-%m}~{s.index.max():%Y-%m}" if s is not None else lab)
        s, lab = raw.tw("2327")
        rec("tw", "Yageo 2327", "OK" if s is not None else "WARN",
            f"{lab} {s.index.min():%Y-%m}~{s.index.max():%Y-%m}" if s is not None else lab)
        p = Path(cfg.get("MANUAL_CSV") or HERE / MANUAL_CSV)
        if p.exists():
            ms = manual_status(cfg)
            filled = ms[ms["값 개수"] > 0]
            rec("manual", MANUAL_CSV, "OK" if len(filled) else "WARN",
                f"{len(filled)}/{len(ms)} 항목 입력됨" + ("" if len(filled) else " (양식만 있음: 일본공작기계·중국굴삭기는 수동 입력 권장)"))
        else:
            rec("manual", MANUAL_CSV, "WARN", "파일 없음")
    except Exception as ex:  # noqa: BLE001
        rec("db", "조회", "FAIL", f"{type(ex).__name__}: {ex}")
    for k, nm, why in [("KOSIS_KEY", "KOSIS", "기계류 내수출하지수(DT_1C8016)를 못 받음"), ("ECOS_KEY", "ECOS", "ECOS 항목 비게 됨"),
                       ("CUSTOMS_KEY", "관세청", "DB 에 없는 HS 는 비게 됨"), ("FRED_KEY", "FRED", "키 없이 fredgraph.csv 로 받음")]:
        rec("keys", nm, "OK" if cfg.get(k) else "WARN", "있음" if cfg.get(k) else f"없음 ({why})")
    return pd.DataFrame(out)


OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Machine_Industry"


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
# (지표상회 열, 엔진 이름, 배율). YoY 는 지표상회처럼 소수 (엔진은 %)
JIPYO_COLS = [("기계류_내수출하지수(거시)", "기계류_내수출하지수", 1)]
_JY = [  # (지표상회 금액 열, 지표상회 YoY 열, 엔진 이름, YoY 방식)
    ("기계업종_수출금액", "기계수출YoY(3M)", "기계업종_수출금액", "3m"),
    ("공작기계_수출금액", "공작기계수출YoY(3M)", "공작기계_수출금액", "3m"),
    ("일본공작기계_수출금액", "일본공작기계_수출금액_증감율(YoY)", "일본공작기계_수출금액", "1m"),
    ("절삭기(밀링(milling)용공구))_수출금액", "절삭기(밀링용공구)_수출YoY", "절삭기_수출금액", "1m"),
    ("중국굴삭기_판매수(내수)", "중국굴삭기_판매YoY(3M)", "중국굴삭기_판매", "3m"),
    ("굴삭기_수출금액", "굴삭기_수출YoY(3M평균)", "굴삭기_수출금액", "3m"),
    ("굴삭기수출:중국", "굴삭기수출:중국YoY(3M)", "굴삭기_중국수출금액", "3m"),
    ("롤러어셈블러_수출금액", "롤러어셈블러_수출금액YoY(3M)", "롤러어셈블리_수출금액", "3m"),
    ("피팅_수출금액", "피팅수출YoY(3M)", "피팅_수출금액", "3m"),
    ("해외건설수주(건설)", "해외건설수주YoY(건설)(3M)", "해외건설수주", "3m"),
    ("콘텍트렌즈_수출금액", "콘텍트렌즈수출YoY", "콘택트렌즈_수출금액", "1m"),
    ("카지노모니터_수출금액", "카지노모니터_수출YoY", "카지노모니터_수출금액", "1m"),
    ("MLCC_수출금액", "MLCC_수출YoY(3M)", "MLCC_수출금액", "3m"),
    ("대만MLCC_yageo수출금액", "대만MLCC_yageo수출YoY(3M)", "Yageo_매출", "3m"),
    ("휴대폰케이스_수출금액", "휴대폰케이스_수출YoY(3M)", "휴대폰케이스_수출금액", "3m"),
    ("농업기계_수출금액", "농업기계_수출YoY(3M)", "농업기계_수출금액", "3m"),
    ("보툴리눔톡신(보톡스)_수출금액", "보툴리눔톡신(보톡스)_수출YoY(3M)", "보툴리눔톡신_수출금액", "3m"),
    ("필러_수출금액", "필러_수출YoY(3M)", "필러_수출금액", "3m"),
    ("임플란트_수출금액", "임플란트_수출YoY(3M)", "임플란트_수출금액", "3m"),
    ("임플란트_중국수출금액", "임플란트_중국수출YoY(3M)", "임플란트_중국수출금액", "3m"),
    ("진단키트_수출금액", "진단키트_수출YoY(3M)", "진단키트_수출금액", "3m"),
    ("슈링크_수출금액", "슈링크_수출YoY(3M)", "슈링크_수출금액", "3m"),
    ("레이저미용기기_수출금액", "레이저미용기기_수출YoY(3M)", "레이저미용기기_수출금액", "3m"),
    ("고주파미용기기_수출금액", "고주파미용기기_수출YoY(3M)", "고주파미용기기_수출금액", "3m"),
    ("체성분분석기_수출금액", "체성분분석기_수출YoY(3M)", "체성분분석기_수출금액", "3m"),
    ("비혈관스탠트_수출금액", "비혈관스탠트_수출YoY(3M)", "비혈관스텐트_수출금액", "3m"),
]
for _a, _y, _e, _k in _JY:
    JIPYO_COLS += [(_a, _e, 1), (_y, _e + ("(3M)YoY" if _k == "3m" else "YoY"), 0.01)]


def jipyo_table(result: Dict[str, pd.DataFrame], start: str = "2010-01") -> pd.DataFrame:
    """지표상회 15-1 시트 열 순서·이름. YoY 는 지표상회처럼 소수 (0.12 = 12%)."""
    lg = result["long"]
    names = [e for _, e, _ in JIPYO_COLS]
    w = lg[lg["name"].isin(names)].pivot_table(index="period_end", columns="name", values="value", aggfunc="last")
    w.index = pd.to_datetime(w.index).to_period("M").astype(str)
    out = pd.DataFrame(index=w.index)
    for col, e, k in JIPYO_COLS:
        out[col] = w[e] * k if e in w else np.nan
    return out[out.index >= start].sort_index()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="기계·헬스케어 업종 지표 생성 (DB 우선, API 보충, 공용 저장소 저장)")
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
    res = build_machine_indicators(cfg, eng)
    ps = save_outputs(res, a.out, engine=eng, save_db=not a.dry_run)
    for k, p in ps.items():
        print(f"{k:<10} {p}")
