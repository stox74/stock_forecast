# -*- coding: utf-8 -*-
"""nonferrous_indicator_builder_v3.py -- 비철금속 지표 생성기 (v3, 2026-12-26)

v3 변경 (지표상회 비철금속 표 2016/01~05 값과 맞춰 보고 고침. 데이터는 Base_Metal_download_v7)
  - 메이저금속지수 = KOMIS 메이저금속지수(MinDex) 월말 값 (2016-02-29 1,085.51 = 지표상회 2016/02). 광물종합지수·희소금속지수도.
    KOMIS 지수가 DB 에 없으면 v2 의 자체 계산 지수로 대신하고 source 에 적음 (자체 계산은 메이저금속지수_자체계산 으로 늘 남김)
  - 리튬_가격 = 탄산리튬 99.2% Delivered China (USD/mt) x 위안달러 / 1000 -> RMB/kg (2016/01~05: 112·131·143·141·137 일치).
    99.2% 가 없으면 99.5%, 그다음 다른 탄산리튬. 비교용 리튬_가격_USD(USD/톤)도 남김
  - 리튬1차전지_단가 단위 천불/톤 (지표상회와 같음), 납축전지_단가 USD/톤
  - 납축전지-납_스프레드 = 납축전지 단가 - 0.8 x 납 가격(1개월 전)   (2016/02~05: 871·747·729·798, 지표상회와 같음)
  - 리튬1차전지-리튬_스프레드 = (리튬1차전지 단가[천불/톤] - 리튬[RMB/kg] / 위안달러) x 10, 시차 없음 (지표상회와 1% 안쪽)
    -> cfg LEAD_W, LAG, LI_LAG, LI_SCALE 로 바꿀 수 있음
  - LME 재고(동·알루미늄·아연·납·니켈·주석): KOMIS 재고량(Base_Metal_download_v7 의 *_INVT) 월말 값. 없으면 수동 입력
  - KOMIS 단위·통화는 설명표 unit·currency 를 그대로 씀 (v7 부터 INFO 의 weigUnitCd·prcUnitCdNm 저장)
  - jipyo_table(): 지표상회 비철금속 표와 같은 열 순서·단위의 표, check_jipyo_sample(): 2016/01~05 값과 비교

v2 (2026-12-26) -- 비철금속 지표 생성기

v2 변경 (Base_Metal_download_v4 실행 결과와 KOMIS 화면 확인 반영)
  - KOMIS 단위를 설명표(unit, currency, 가격기준)에서 읽어 맞춤: kg -> 톤 x1000, lb -> 톤 x2204.62, 위안이면 DEXCHUS 로 달러 환산.
    리튬(Lithium Carbonate, kg)·코발트(Cobalt Metal, kg)는 v1 처럼 '위안/kg', 'USD/톤' 으로 가정하지 않음
    (KOMIS 화면: 리튬 가격기준 '... FOB China | USD / kg')
  - 리튬_가격 은 USD/톤 하나로 (v1 의 리튬_가격_USD 는 없앰), 리튬1차전지-리튬 스프레드도 이것으로 계산
v1 (2026-12-25) -- 비철금속 업종 지표 생성기

기준: 지표상회 업종지표 비철금속
  비철금속 가격   : 메이저금속지수, ★아연, ★동, 니켈, ★납, ★알루미늄
  귀금속·희유금속 : 금, ★코발트, ★리튬
  비철금속 제품   : 납축전지 단가, 리튬1차전지 단가, ★납축전지-납 스프레드(1M lag), ★리튬1차전지-리튬 스프레드(1M lag)
  더한 것        : 주석·은, 금/은·동/금 비율, 아연괴 수출 프리미엄, 고려아연·풍산·LS 관련 수출입(관세청),
                   비철 생산자물가·수출물가·수출물량·가동률(ECOS 코드 고정), 달러지수, 관련주 주가
형식: 다른 업종 엔진과 같은 long (name, period_end, value) + meta. 반환 dict long/meta/log/log_detail/raw/manual

새 수집기 없음: 필요한 원자료가 모두 무료이고, 대부분 이미 DB 에 있다
  KOMIS        kr_komis_mineral_price (Base_Metal_download_v4, 32 광종): 광종코드로 읽음 (동 MNRL0008, 알루미늄 0009,
               아연 0023, 연(납) 0022, 니켈 0002, 주석 0016, 금 0046, 은 0047, 코발트 0003, 리튬 0001). 값 열 price, 일별 -> 월평균
  FRED         us_fred_data 먼저, 없으면 FRED API / fredgraph.csv: IMF 월평균 PCOPPUSDM·PALUMUSDM·PZINCUSDM·PLEADUSDM·
               PNICKUSDM·PTINUSDM (KOMIS 가 없는 달 보충), DEXCHUS(리튬 달러 환산), DTWEXBGS(달러지수)
  관세청       korea_monthly_trade_data (수출입 V7) 먼저, 없거나 2개월 넘게 뒤처진 HS 만 Itemtrade API (_cache/trade4_*.csv)
               납축전지 850710+850720, 리튬1차전지 850650, 아연괴 7901, 연괴 7801, 은 7106, 금 7108, 동판 7409, 알루미늄박 7607,
               정제동 7403, 동광 2603, 아연광 2608, 연광 2607, 알루미늄괴 7601
  ECOS         코드 고정 (ecos_catalog_v3 로 확인): 404Y014 생산자물가 비철금속괴및1차제품 3072AA·연및아연 307213AA·알루미늄 307212AA,
               402Y014 수출물가(원화 W) 3072AA·307213AA, 403Y002 수출물량지수 307213AA·30721AA, 401Y015 수입물가 30721AA(W),
               901Y035 가동률 1차 비철금속 I32AM2/I11B, 901Y032 1차 금속 생산·출하·재고 I11ACO/1·3·5
  수동 입력    nonferrous_manual_input_v1.csv: LME 재고(동·알루미늄·아연), 아연·동 정광 제련수수료(TC)
  주가         FinanceDataReader 월말 종가

★ = 지표상회 비철금속 표에 이름이 나온 핵심 지표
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
INDUSTRY = "비철금속"
FILE_PREFIX = "nonferrous"
LONG_COLS = ["name", "period_end", "value"]
META_COLS = ["name", "series_key", "category", "unit", "source", "freq", "description", "star", "grp",
             "jipyo_name", "sort_order"]
MANUAL_CSV = "nonferrous_manual_input_v1.csv"
T_TRADE = "korea_monthly_trade_data"
T_TRADE_C = "kr_customs_trade_country_monthly"
T_TRADE_CI = "kr_customs_trade_country_info"
T_FRED = "us_fred_data"
T_KOMIS_I, T_KOMIS_D = "kr_komis_mineral_price_info", "kr_komis_mineral_price"
ECOS_BASE = "https://ecos.bok.or.kr/api"
CUSTOMS_URL = "http://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"
CUSTOMS_C_URL = "http://apis.data.go.kr/1220000/nitemtrade/getNitemtradeList"
TRADE_STALE_MONTHS = 2        # DB 관세청 값이 지난달보다 이만큼 넘게 뒤처지면 API 보충
TRADE_COLS = ["exp_usd", "exp_kg", "imp_usd", "imp_kg"]

# =============================================================================
# 0. 지표 사양 (노트북 Control Panel 에서 덮어쓸 수 있음)
# =============================================================================
CATS = ["비철 가격", "귀금속·희유", "제품·스프레드", "수출입", "국내 업황"]
# KOMIS: name, 광종코드, 광종명 말, 가격기준 말(우선), 단위, derive, star, 범주, 설명, FRED 보충
KOMIS_SPECS = [
    ("동_가격", "MNRL0008", ["동", "구리"], ["CASH", "현물"], "USD/톤", ["yoy", "3m"], 1, "비철 가격",
     "LME 전기동 현물 월평균 (KOMIS)", "PCOPPUSDM"),
    ("알루미늄_가격", "MNRL0009", ["알루미늄"], ["CASH", "현물"], "USD/톤", ["yoy", "3m"], 1, "비철 가격",
     "LME 알루미늄 현물 월평균", "PALUMUSDM"),
    ("아연_가격", "MNRL0023", ["아연"], ["CASH", "현물"], "USD/톤", ["yoy", "3m"], 1, "비철 가격",
     "LME 아연 현물 월평균 (고려아연·영풍 판가)", "PZINCUSDM"),
    ("납_가격", "MNRL0022", ["연", "납"], ["CASH", "현물"], "USD/톤", ["yoy", "3m"], 1, "비철 가격",
     "LME 연(납) 현물 월평균 (납축전지 원가)", "PLEADUSDM"),
    ("니켈_가격", "MNRL0002", ["니켈"], ["CASH", "현물"], "USD/톤", ["yoy", "3m"], 0, "비철 가격",
     "LME 니켈 현물 월평균 (스테인리스·양극재)", "PNICKUSDM"),
    ("주석_가격", "MNRL0016", ["주석"], ["CASH", "현물"], "USD/톤", ["yoy"], 0, "비철 가격",
     "LME 주석 현물 월평균 (반도체 솔더)", "PTINUSDM"),
    ("금_가격", "MNRL0046", ["금"], [], "USD/troz", ["yoy"], 0, "귀금속·희유", "금 월평균 (고려아연 부산물)", None),
    ("은_가격", "MNRL0047", ["은"], [], "USD/troz", ["yoy"], 0, "귀금속·희유", "은 월평균 (고려아연 최대 부산물)", None),
    ("코발트_가격", "MNRL0003", ["코발트"], ["Cobalt Metal"], "USD/톤", ["yoy"], 1, "귀금속·희유",
     "코발트 메탈 월평균 (양극재, KOMIS kg 단가 x 1000)", None),
    ("리튬_가격", "MNRL0001", ["리튬", "탄산리튬"], ["99.2", "99.5", "Carbonate", "탄산"], "RMB/kg", ["yoy"], 1, "귀금속·희유",
     "탄산리튬 99.2% Delivered China 월평균, USD/mt x 위안달러 / 1000 (지표상회 RMB/kg)", None),
]
# KOMIS 광물종합지수 (Base_Metal_download_v7 5-2 셀, series_id INDEX_*): name, series_id, star, 설명. 월말 값
KOMIS_INDEX_SPECS = [
    ("메이저금속지수", "INDEX_MAJOR", 1, "KOMIS 메이저금속지수 월말 값 (지표상회 메이저금속지수)"),
    ("광물종합지수", "INDEX_MINDEX", 0, "KOMIS 광물종합지수(MinDex) 월말 값 (15 광종, 유연탄·동·알루미늄·철광석 비중 큼)"),
    ("희소금속지수", "INDEX_MINOR", 0, "KOMIS 희소금속지수 월말 값 (리튬·코발트·망간·크롬 등)"),
]
# KOMIS LME 재고량 (Base_Metal_download_v7, series_id 광종코드_가격기준_INVT): name, 광종코드, 설명. 월말 값, 톤
KOMIS_INV_SPECS = [
    ("LME_동재고", "MNRL0008", "LME 전기동 재고 (월말)"), ("LME_알루미늄재고", "MNRL0009", "LME 알루미늄 재고 (월말)"),
    ("LME_아연재고", "MNRL0023", "LME 아연 재고 (월말)"), ("LME_납재고", "MNRL0022", "LME 납 재고 (월말)"),
    ("LME_니켈재고", "MNRL0002", "LME 니켈 재고 (월말)"), ("LME_주석재고", "MNRL0016", "LME 주석 재고 (월말)"),
]
# 메이저금속지수 가중치 (LME 지수 LMEX 와 비슷한 비중, 대략값) -> cfg MAJOR_W 로 바꿀 수 있음
MAJOR_W = {"알루미늄_가격": 0.43, "동_가격": 0.31, "아연_가격": 0.13, "니켈_가격": 0.08, "납_가격": 0.04, "주석_가격": 0.01}
# 관세청 품목: name, HS 목록(합), 측정(exp_amt/imp_amt 백만달러, exp_price/imp_price USD/톤, exp_wgt/imp_wgt 천톤), derive, star, 범주, 설명
TRADE_SPECS = [
    ("납축전지_단가", ["850710", "850720"], "exp_price", ["yoy"], 0, "제품·스프레드",
     "HS 8507.10(시동용)+8507.20(기타) 연축전지 수출단가 (세방전지·현대성우)"),
    ("리튬1차전지_단가", ["850650"], "exp_price_k", ["yoy"], 0, "제품·스프레드",
     "HS 8506.50 리튬 1차전지 수출단가, 천불/톤 (비츠로셀)"),
    ("아연괴_수출단가", ["7901"], "exp_price", ["yoy"], 0, "제품·스프레드", "HS 7901 아연괴 수출단가 (LME 대비 프리미엄 계산용)"),
    ("납축전지수출", ["850710", "850720"], "exp_amt", ["yoy", "3m_yoy"], 0, "수출입", "연축전지 수출금액"),
    ("아연괴수출", ["7901"], "exp_amt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7901 아연괴 수출금액 (고려아연·영풍)"),
    ("아연괴수출중량", ["7901"], "exp_wgt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7901 아연괴 수출 중량"),
    ("연괴수출", ["7801"], "exp_amt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7801 연괴 수출금액"),
    ("은수출", ["7106"], "exp_amt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7106 은 수출금액 (고려아연 부산물)"),
    ("금수출", ["7108"], "exp_amt", ["yoy"], 0, "수출입", "HS 7108 금 수출금액"),
    ("동판수출", ["7409"], "exp_amt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7409 동판·조 수출금액 (풍산·이구산업)"),
    ("알루미늄박수출", ["7607"], "exp_amt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7607 알루미늄박 수출 (2차전지 양극박, 삼아·조일·롯데)"),
    ("정제동수입", ["7403"], "imp_wgt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7403 정제동 수입 중량 (전선·동가공 수요)"),
    ("알루미늄괴수입", ["7601"], "imp_wgt", ["yoy", "3m_yoy"], 0, "수출입", "HS 7601 알루미늄괴 수입 중량"),
    ("동광수입", ["2603"], "imp_wgt", ["yoy", "3m_yoy"], 0, "수출입", "HS 2603 동광 수입 중량 (LS MnM 원료)"),
    ("아연광수입", ["2608"], "imp_wgt", ["yoy", "3m_yoy"], 0, "수출입", "HS 2608 아연광 수입 중량 (고려아연·영풍 원료)"),
    ("연광수입", ["2607"], "imp_wgt", ["yoy"], 0, "수출입", "HS 2607 연광 수입 중량"),
]
# FRED: name, series_id, 단위, derive, star, 범주, 설명 (KOMIS 보충용 IMF 시리즈는 KOMIS_SPECS 의 마지막 칸)
FRED_SPECS = [
    ("위안달러", "DEXCHUS", "CNY/USD", [], 0, "귀금속·희유", "위안/달러 (KOMIS 위안 기준 가격 환산용)"),
    ("달러지수", "DTWEXBGS", "2006=100", ["yoy"], 0, "국내 업황", "미국 달러 지수 (광의, 연준). 오르면 비철 가격 부담"),
]
# ECOS 코드 고정: name, 통계표, 항목1, 항목2(None 이면 없음), 단위, derive, star, 범주, 설명
ECOS_SPECS = [
    ("비철금속_PPI", "404Y014", "3072AA", None, "2020=100", ["yoy"], 0, "국내 업황", "생산자물가 비철금속괴 및 1차제품"),
    ("연아연_PPI", "404Y014", "307213AA", None, "2020=100", ["yoy"], 0, "국내 업황", "생산자물가 연 및 아연 제련·정련·합금제품"),
    ("알루미늄_PPI", "404Y014", "307212AA", None, "2020=100", ["yoy"], 0, "국내 업황", "생산자물가 알루미늄 제련·정련·합금제품"),
    ("비철금속_수출물가", "402Y014", "3072AA", "W", "2020=100", ["yoy"], 0, "국내 업황", "수출물가 비철금속괴 및 1차제품 (원화)"),
    ("연아연_수출물가", "402Y014", "307213AA", "W", "2020=100", ["yoy"], 0, "국내 업황", "수출물가 연 및 아연 제품 (원화)"),
    ("연아연_수출물량지수", "403Y002", "307213AA", None, "2020=100", ["yoy", "3m_yoy"], 0, "국내 업황",
     "수출물량지수 연 및 아연 제품 (고려아연·영풍 물량)"),
    ("비철금속괴_수출물량지수", "403Y002", "30721AA", None, "2020=100", ["yoy", "3m_yoy"], 0, "국내 업황", "수출물량지수 비철금속괴"),
    ("비철금속괴_수입물가", "401Y015", "30721AA", "W", "2020=100", ["yoy"], 0, "국내 업황", "수입물가 비철금속괴 (원화)"),
    ("1차비철_가동률지수", "901Y035", "I32AM2", "I11B", "2020=100", ["yoy", "diff12"], 0, "국내 업황",
     "제조업 가동률지수 1차 비철금속 제조업 (원지수)"),
    ("1차금속_생산지수", "901Y032", "I11ACO", "1", "2020=100", ["yoy", "3m_yoy"], 0, "국내 업황", "광공업 생산지수 1차 금속 (철강 포함, 원지수)"),
    ("1차금속_출하지수", "901Y032", "I11ACO", "3", "2020=100", ["yoy", "3m_yoy"], 0, "국내 업황", "출하지수 1차 금속 (원지수)"),
    ("1차금속_재고지수", "901Y032", "I11ACO", "5", "2020=100", ["yoy"], 0, "국내 업황", "재고지수 1차 금속 (원지수)"),
]
MANUAL_SPECS = [  # series, 등록 이름, 단위, 월 변환, derive, star, 범주, 설명
    ("LME_동재고", "LME_동재고", "톤", "last", ["yoy"], 0, "비철 가격", "LME 전기동 재고 (월말, KOMIS·LME 화면)"),
    ("LME_알루미늄재고", "LME_알루미늄재고", "톤", "last", ["yoy"], 0, "비철 가격", "LME 알루미늄 재고 (월말)"),
    ("LME_아연재고", "LME_아연재고", "톤", "last", ["yoy"], 0, "비철 가격", "LME 아연 재고 (월말)"),
    ("TC_아연", "아연_TC", "USD/dmt", "last", ["diff12"], 0, "제품·스프레드", "아연 정광 제련수수료 (현물 또는 벤치마크, 리포트)"),
    ("TC_동", "동_TC", "USD/dmt", "last", ["diff12"], 0, "제품·스프레드", "동 정광 제련수수료 (리포트)"),
]
LAG = 1        # 납축전지-납 스프레드 원료 시차 (개월), 지표상회 1M lagging
LEAD_W = 0.8   # 납축전지 1톤에 드는 납 비중 (지표상회 값과 맞춘 계수)
LI_LAG = 0     # 리튬1차전지-리튬 스프레드 시차 (지표상회 표 값은 시차 없이 맞음)
LI_SCALE = 10.0  # 리튬1차전지-리튬 스프레드 배율 ((천불/톤 - USD/kg) x 10, 지표상회 숫자 크기)
PRICE_SPECS = [  # 등록 이름, 종목코드, 묶음
    ("고려아연_주가", "010130", "제련"), ("영풍_주가", "000670", "제련"),
    ("풍산_주가", "103140", "동가공"), ("이구산업_주가", "025820", "동가공"), ("대창_주가", "012800", "동가공"),
    ("서원_주가", "021050", "동가공"), ("LS_주가", "006260", "전선·제련"),
    ("조일알미늄_주가", "018470", "알루미늄"), ("삼아알미늄_주가", "006110", "알루미늄"),
    ("세방전지_주가", "004490", "납축전지"), ("비츠로셀_주가", "082920", "리튬1차전지"),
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
# 3. 지표 만들기
# =============================================================================
MEASURES = {  # 측정: (단위, 계산)
    "exp_amt": ("백만달러", lambda d: d["exp_usd"] / 1e6),
    "imp_amt": ("백만달러", lambda d: d["imp_usd"] / 1e6),
    "exp_price": ("USD/톤", lambda d: (d["exp_usd"] / d["exp_kg"] * 1000).where(d["exp_kg"] > 0)),
    "exp_price_k": ("천불/톤", lambda d: (d["exp_usd"] / d["exp_kg"]).where(d["exp_kg"] > 0)),
    "imp_price": ("USD/톤", lambda d: (d["imp_usd"] / d["imp_kg"] * 1000).where(d["imp_kg"] > 0)),
    "exp_wgt": ("천톤", lambda d: d["exp_kg"] / 1e6),
    "imp_wgt": ("천톤", lambda d: d["imp_kg"] / 1e6),
}


def _clip_price(s: pd.Series, k: float = 4.0) -> pd.Series:
    """단가 이상치(소량 거래 달) 제거: 12개월 이동 중앙값의 1/k ~ k 배 밖은 버림."""
    med = s.rolling(12, min_periods=4, center=True).median()
    return s.where((s <= med * k) & (s >= med / k)) if len(s) > 12 else s


def _trade_frame(raw: Raw, hs_list: Sequence[str], getter) -> Tuple[Optional[pd.DataFrame], List[str]]:
    parts, srcs = [], []
    for hs in hs_list:
        d, src = getter(hs)
        if len(d):
            parts.append(d)
            srcs.append(f"{hs}: {src}")
    if not parts:
        return None, srcs
    d = parts[0] if len(parts) == 1 else pd.concat(parts).groupby(level=0).sum(min_count=1)
    return d.sort_index(), srcs


def _trade_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    for name, hs_list, meas, der, star, cat, desc in cfg.get("TRADE_SPECS", TRADE_SPECS):
        if cat not in cats:
            continue
        d, srcs = _trade_frame(raw, hs_list, raw.trade)
        if d is None:
            raw.note("customs", name, "empty", f"HS {','.join(hs_list)} 없음 (DB·API) -> 수출입 V7 목록에 추가하거나 관세청 키 확인")
            continue
        unit, f = MEASURES[meas]
        s = f(d).replace([np.inf, -np.inf], np.nan).dropna()
        if "price" in meas:
            s = _clip_price(s)
        if s.dropna().empty:
            raw.note("customs", name, "empty", f"{meas} 계산 불가 (중량 없음?) " + "; ".join(srcs))
            continue
        raw.note("customs", name, "ok", "; ".join(srcs))
        n += reg.add(name, s, "trade|" + "+".join(hs_list) + f"|{meas}", cat, unit, " / ".join(srcs), der, desc, star,
                     derive_star=["yoy", "3m_yoy"])
    return n


def _fred_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    n = 0
    for name, sid, unit, der, star, cat, desc in cfg.get("FRED_SPECS", FRED_SPECS):
        if cat not in cats:
            continue
        s, lab = raw.fred(sid)
        raw.note("fred", name, "ok" if s is not None else "fail", lab)
        if s is not None and len(s):
            n += reg.add(name, to_month(s, "mean"), f"fred|{sid}", cat, unit, f"FRED {sid} ({lab})", der, desc, star,
                         derive_star=["yoy"])
    return n


def _ecos_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    """코드 고정 ECOS. cfg ECOS_CODES = {'이름': ('통계표', '항목1'[, '항목2'])} 가 있으면 그것이 이김."""
    n = 0
    over = cfg.get("ECOS_CODES", {})
    for name, stat, i1, i2, unit, der, star, cat, desc in cfg.get("ECOS_SPECS", ECOS_SPECS):
        if cat not in cats:
            continue
        if name in over:
            fx = tuple(over[name])
            stat, i1, i2 = fx[0], fx[1], (fx[2] if len(fx) > 2 else None)
        s, lab = raw.ecos(stat, i1, None, i2)
        code = f"{stat}/{i1}" + (f"/{i2}" if i2 else "")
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
        if s is not None and len(s):
            n += reg.add(name, to_month(s, how), f"manual|{ser}", cat, unit, f"수동 입력 ({MANUAL_CSV})", der, desc, star)
    return n


KOMIS_PER_TON = {"kg": 1000.0, "kgs": 1000.0, "lb": 2204.62, "lbs": 2204.62, "g": 1e6, "mt": 1.0, "t": 1.0, "ton": 1.0,
                  "tonne": 1.0, "dt": 1.0, "dmt": 1.0, "wmt": 1.0}


def _komis_unit(info: dict) -> Tuple[str, str]:
    """KOMIS 설명표 한 줄 -> (단위 소문자, 통화). 통화가 비어 있으면 가격기준·원본에서 위안 표시를 찾고, 없으면 USD."""
    unit = str(info.get("unit") or "").strip()
    u = unit.lower().replace("usd", "").replace("cny", "").replace("rmb", "").replace("$", "").replace("/", " ").split()
    u = u[-1] if u else ""
    cur = str(info.get("currency") or "").upper()
    if cur not in ("USD", "CNY", "KRW"):
        txt = " ".join(str(info.get(k) or "") for k in ("unit", "price_criteria_name", "criteria_raw", "info_raw")).upper()
        cur = "CNY" if any(t in txt for t in ("CNY", "RMB", "YUAN", "위안", "元")) else "USD"
    return u, cur


def _fx_month(raw: "Raw") -> Optional[pd.Series]:
    fx, _ = raw.fred("DEXCHUS")
    return to_month(fx, "mean") if fx is not None and len(fx) else None


def _komis_convert(s: pd.Series, info: dict, target: str, raw: "Raw") -> Tuple[Optional[pd.Series], str]:
    """월평균 시리즈를 목표 단위로. 'USD/톤': kg·lb 를 톤으로, 위안은 DEXCHUS 로 나눔.
    'RMB/kg': 톤당 달러로 맞춘 뒤 x DEXCHUS / 1000 (위안 kg 단가면 그대로)."""
    unit, cur = _komis_unit(info)
    note = []
    if target == "RMB/kg":
        f = KOMIS_PER_TON.get(unit)
        if f is None:
            return s, f"단위 '{unit}' 그대로 (톤 환산표에 없음)"
        if cur == "CNY":
            return (s * f / 1000.0, f"위안 {unit} -> kg") if f != 1000.0 else (s, "")
        fx = _fx_month(raw)
        if fx is None:
            return None, "RMB/kg 환산에 DEXCHUS 없음"
        j = pd.concat([s * f, fx], axis=1).dropna()
        return j.iloc[:, 0] * j.iloc[:, 1] / 1000.0, f"USD/{unit} -> USD/톤 x 위안달러 / 1000"
    if target.endswith("/톤"):
        f = KOMIS_PER_TON.get(unit)
        if f is None:
            return s, f"단위 '{unit}' 그대로 (톤 환산표에 없음)"
        if f != 1.0:
            s = s * f
            note.append(f"{unit} 단가 x {f:g}")
    if target.startswith("USD") and cur == "CNY":
        fx, _ = raw.fred("DEXCHUS")
        if fx is None or not len(fx):
            return None, "위안 기준인데 DEXCHUS 없음"
        fx = to_month(fx, "mean")
        j = pd.concat([s, fx], axis=1).dropna()
        s = j.iloc[:, 0] / j.iloc[:, 1]
        note.append("위안 / DEXCHUS")
    return s, ", ".join(note)


def _komis_add(reg: SeriesRegistry, raw: Raw, cats: Sequence[str], cfg: dict) -> int:
    """KOMIS 일별 -> 월평균. KOMIS 가 없는 달은 FRED IMF 월평균으로 채움 (같은 LME 현물 기준)."""
    n = 0
    for name, code, kws, basis, unit, der, star, cat, desc, fred_id in cfg.get("KOMIS_SPECS", KOMIS_SPECS):
        if cat not in cats:
            continue
        s, lab = raw.komis(kws, code, basis)
        s = to_month(s, "mean") if s is not None and len(s) else None
        conv = ""
        if s is not None:          # KOMIS 단위(kg, lb, 위안) -> 지표 단위
            s, conv = _komis_convert(s, getattr(raw, "komis_last", {}) or {}, unit, raw)
            if conv:
                lab += f" [{conv}]"
        if s is not None:          # 아직 끝나지 않은 이번 달은 빼고 END(기본 지난달)까지
            s = s[s.index <= _month_end(pd.Timestamp(raw.end_fetch + "-01"))]
            s = s if len(s) else None
        recipe, src = f"komis|{code}" + ("|conv" if conv else ""), lab
        if fred_id:
            f, flab = raw.fred(fred_id)
            if f is not None and len(f):
                f = to_month(f, "mean")
                s2 = splice_fill(s, f)
                if s is None:
                    recipe, src = f"fred|{fred_id}", f"FRED {fred_id} ({flab}, KOMIS 없음)"
                elif len(s2) > len(s):
                    src += f" + FRED {fred_id} (KOMIS 없는 달)"
                s = s2
        if s is not None:          # FRED 보충분까지 END 월로 자름
            s = s[s.index <= _month_end(pd.Timestamp(raw.end_fetch + "-01"))]
        raw.note("komis", name, "ok" if s is not None else "empty", src)
        if s is not None and len(s):
            n += reg.add(name, s, recipe, cat, unit, src, der, desc, star, derive_star=["yoy"])
    return n


def _lag(s: Optional[pd.Series], k: int) -> Optional[pd.Series]:
    if s is None:
        return None
    x = s.copy()
    x.index = x.index + pd.offsets.MonthEnd(k)
    return x


def _diff(a: Optional[pd.Series], b: Optional[pd.Series]) -> Optional[pd.Series]:
    if a is None or b is None:
        return None
    j = pd.concat([a, b], axis=1).dropna()
    return (j.iloc[:, 0] - j.iloc[:, 1]) if len(j) else None


def _rebase(s: pd.Series, year: str = "2020") -> Optional[pd.Series]:
    b = s[s.index.year == int(year)].mean()
    return (s / b * 100.0) if pd.notna(b) and b else None


def _komis_month_end(raw: Raw, code: str, inventory: bool = False) -> Tuple[Optional[pd.Series], str]:
    s, lab = raw.komis([], code, (), inventory=inventory)
    if s is None or not len(s):
        return None, lab
    s = s.groupby(s.index.map(_month_end)).last()          # 월말(마지막 거래일) 값
    s = s[s.index <= _month_end(pd.Timestamp(raw.end_fetch + "-01"))]
    return (s if len(s) else None), lab


def build_metals(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """비철 가격 6종 (KOMIS + FRED 보충), KOMIS 메이저금속지수(월말), LME 재고(KOMIS, 없으면 수동)."""
    n = _komis_add(reg, raw, ["비철 가격"], cfg)
    inv_ok = []
    for name, code, desc in cfg.get("KOMIS_INV_SPECS", KOMIS_INV_SPECS):
        s, lab = _komis_month_end(raw, code, inventory=True)
        raw.note("komis", name, "ok" if s is not None else "empty",
                 lab if s is not None else lab + " -> Base_Metal_download_v7 (lmeInvt=Y) 실행, 아니면 수동 입력")
        if s is not None:
            s = s.where(s > 0).dropna()
            n += reg.add(name, s, f"komis|{code}|invt|last", "비철 가격", "톤", lab, ["yoy"], desc, 0)
            inv_ok.append(name)
    n += _manual_add(reg, raw, ["비철 가격"], skip=inv_ok)
    for name, sid, star, desc in cfg.get("KOMIS_INDEX_SPECS", KOMIS_INDEX_SPECS):
        s, lab = _komis_month_end(raw, sid)
        raw.note("komis", name, "ok" if s is not None else "empty",
                 lab if s is not None else lab + " -> Base_Metal_download_v7 5-2 셀 (지수) 실행")
        if s is not None:
            n += reg.add(name, s, f"komis|{sid}|last", "비철 가격", "pt", lab + " (월말)", ["yoy", "3m"], desc, star,
                         derive_star=["yoy"])
    w = cfg.get("MAJOR_W", MAJOR_W)
    parts = {k: _rebase(reg.get(k)) for k in w if reg.get(k) is not None}
    parts = {k: v for k, v in parts.items() if v is not None}
    if len(parts) >= 3:
        df = pd.DataFrame(parts).dropna()
        ws = pd.Series({k: w[k] for k in df.columns})
        idx = (df * ws).sum(axis=1) / ws.sum()
        n += reg.add("메이저금속지수_자체계산", idx, "calc|index|komis|major6|lmex_w", "비철 가격", "2020=100", "계산", ["yoy"],
                     "비철 6종 2020=100 재기준 후 가중평균 (알루미늄 43, 동 31, 아연 13, 니켈 8, 납 4, 주석 1, LMEX 와 비슷한 비중)", 0)
        if reg.get("메이저금속지수") is None:      # KOMIS 지수가 없을 때만 대신
            n += reg.add("메이저금속지수", idx, "calc|index|komis|major6|lmex_w", "비철 가격", "2020=100",
                         "계산 (KOMIS 메이저금속지수 없음 -> 자체 계산으로 대신)", ["yoy", "3m"],
                         "KOMIS 지수가 없어 자체 계산 (2020=100, 지표상회 숫자와 수준이 다름)", 1, derive_star=["yoy"])
        eq = df.mean(axis=1)
        n += reg.add("메이저금속지수_동일가중", eq, "calc|index|komis|major6|equal", "비철 가격", "2020=100", "계산", ["yoy"],
                     "비철 6종 동일가중 (2020=100)", 0)
    return n


def build_precious(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """귀금속·희유: 금·은·코발트·리튬(USD/톤), 금/은·동/금 비율."""
    n = _fred_add(reg, raw, ["귀금속·희유"], cfg)
    n += _komis_add(reg, raw, ["귀금속·희유"], cfg)
    li = reg.get("리튬_가격")
    fx = _fx_month(raw)
    if li is not None and fx is not None:
        j = pd.concat([li, fx], axis=1).dropna()
        n += reg.add("리튬_가격_USD", j.iloc[:, 0] / j.iloc[:, 1] * 1000.0, "calc|conv|komis|MNRL0001|rmbkg->usdt",
                     "귀금속·희유", "USD/톤", "계산", ["yoy"], "탄산리튬 99.2% 달러 기준 (리튬_가격 RMB/kg / 위안달러 x 1000)")
    au, ag, cu = reg.get("금_가격"), reg.get("은_가격"), reg.get("동_가격")
    if au is not None and ag is not None:
        n += reg.add("금은비율", _ratio(au, ag, 1.0), "calc|ratio|komis|MNRL0046/MNRL0047", "귀금속·희유", "배", "계산", [],
                     "금 / 은 (높을수록 안전자산 선호)")
    if cu is not None and au is not None:
        n += reg.add("동금비율", _ratio(cu, au, 1.0), "calc|ratio|komis|MNRL0008/MNRL0046", "귀금속·희유", "톤당 USD / 온스당 USD",
                     "계산", ["yoy"], "동 / 금 (경기 민감 대 안전자산, 미국 금리·경기와 같이 움직임)")
    return n


def build_products(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """제품·스프레드 (★): 납축전지-납, 리튬1차전지-리튬 (1M lag), 아연괴 수출 프리미엄, 제련수수료(수동)."""
    n = _trade_add(reg, raw, ["제품·스프레드"], cfg)
    n += _manual_add(reg, raw, ["제품·스프레드"])
    lag = int(cfg.get("LAG", LAG))
    w = float(cfg.get("LEAD_W", LEAD_W))
    pb = reg.get("납_가격")
    d = _diff(reg.get("납축전지_단가"), _lag(pb * w, lag) if pb is not None else None)
    if d is not None:
        n += reg.add("납축전지-납_스프레드", d, f"calc|spread|trade|850710+850720-komis|MNRL0022|w{w:g}|lag{lag}", "제품·스프레드",
                     "USD/톤", "계산", ["diff12"], f"연축전지 수출단가 - {w:g} x 납 가격 {lag}개월 전 (지표상회 1M lagging)", 1)
    li_lag, sc = int(cfg.get("LI_LAG", LI_LAG)), float(cfg.get("LI_SCALE", LI_SCALE))
    li, fx = reg.get("리튬_가격"), _fx_month(raw)
    if li is not None and fx is not None:
        j = pd.concat([li, fx], axis=1).dropna()
        li_usdkg = j.iloc[:, 0] / j.iloc[:, 1]                  # USD/kg = 천불/톤
        d = _diff(reg.get("리튬1차전지_단가"), _lag(li_usdkg, li_lag))
        if d is not None:
            n += reg.add("리튬1차전지-리튬_스프레드", d * sc,
                         f"calc|spread|trade|850650k-komis|MNRL0001rmbkg/fx|x{sc:g}|lag{li_lag}", "제품·스프레드",
                         "천불/톤 x10", "계산", ["diff12"],
                         f"(리튬 1차전지 수출단가[천불/톤] - 탄산리튬[RMB/kg]/위안달러) x {sc:g}"
                         + (f", 리튬 {li_lag}개월 전" if li_lag else ", 같은 달") + " (지표상회 숫자 크기)", 1)
    d = _diff(reg.get("아연괴_수출단가"), reg.get("아연_가격"))
    if d is not None:
        n += reg.add("아연괴_수출프리미엄", d, "calc|spread|trade|7901-komis|MNRL0023", "제품·스프레드", "USD/톤", "계산", [],
                     "아연괴 수출단가 - LME 아연 (같은 달). 운임·프리미엄 수준")
    return n


def build_trade(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    n = _trade_add(reg, raw, ["수출입"], cfg)
    a, b = reg.get("아연괴수출"), reg.get("은수출")
    if a is not None and b is not None:
        n += reg.add("아연은수출합", _sum([a, b]), "calc|sum|trade|7901+7106|exp_amt", "수출입", "백만달러", "계산",
                     ["yoy", "3m_yoy"], "아연괴 + 은 수출 (고려아연 매출과 같이 움직이는 묶음)")
    return n


def build_domestic(reg: SeriesRegistry, raw: Raw, cfg: dict) -> int:
    """국내 업황: ECOS 물가·물량·가동률·1차금속 지수, 달러지수."""
    n = _ecos_add(reg, raw, ["국내 업황"], cfg)
    n += _fred_add(reg, raw, ["국내 업황"], cfg)
    a, b = reg.get("1차금속_출하지수YoY"), reg.get("1차금속_재고지수YoY")
    if a is not None and b is not None:
        n += reg.add("1차금속_출하재고순환", (a - b).dropna(), "calc|diff|ecos|901Y032|I11ACO|ship_yoy-inv_yoy", "국내 업황", "%p",
                     "계산", [], "1차 금속 출하 증가율 - 재고 증가율")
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
COLLECTORS = ["metals", "precious", "products", "trade", "domestic", "stock"]


def build_nonferrous_indicators(cfg: dict, engine=None, verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """cfg: START, END, ENABLE{metals,precious,products,trade,domestic,stock}, API_FILL{ecos,customs,fred},
    DRY_RUN, 키(ECOS_KEY, CUSTOMS_KEY, FRED_KEY), MANUAL_CSV, CACHE_DIR, MAJOR_W, LAG, LEAD_W, LI_LAG, LI_SCALE,
    ECOS_CODES, *_SPECS"""
    engine = engine or get_engine(cfg.get("DB_URL"))
    reg = SeriesRegistry(cfg.get("START", "2010-01"))
    detail: List[dict] = []
    raw = Raw(engine, cfg, detail)
    enable = cfg.get("ENABLE", {k: True for k in COLLECTORS})
    runs = {"metals": build_metals, "precious": build_precious, "products": build_products, "trade": build_trade,
            "domestic": build_domestic, "stock": build_stock}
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
    # 대시보드용 원자료: KOMIS 일별 최근 2년 (비철 6종 + 금·은)
    rows = []
    for name, code, kws, basis, unit, *_ in cfg.get("KOMIS_SPECS", KOMIS_SPECS):
        s, lab = raw.komis(kws, code, basis)
        if s is not None and len(s):
            s = s[s.index >= pd.Timestamp.today() - pd.DateOffset(years=2)]
            rows.append(pd.DataFrame({"series_id": f"komis|{code}", "period_end": s.index, "value": s.values,
                                      "name": name.replace("_가격", ""), "grp": "KOMIS 일별"}))
    rawd = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["series_id", "period_end", "value", "name", "grp"])
    return {"long": reg.long_df(), "meta": reg.meta_df(), "log": pd.DataFrame(log),
            "log_detail": pd.DataFrame(detail, columns=["source", "name", "status", "note"]),
            "raw": rawd, "manual": manual_status(cfg)}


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
    for ser, name, unit, how, der, star, cat, desc in MANUAL_SPECS:
        g = m[m["series"] == ser]
        rows.append({"범주": cat, "series": ser, "단위": unit, "핵심": "★" if star else "", "값 개수": len(g),
                     "처음": g["period_end"].min().strftime("%Y-%m-%d") if len(g) else "",
                     "마지막": g["period_end"].max().strftime("%Y-%m-%d") if len(g) else "", "설명": desc})
    return pd.DataFrame(rows)


def preflight(engine, cfg: dict) -> pd.DataFrame:
    """실행 전 점검 (DB 는 읽기만)."""
    raw = Raw(engine, cfg, [])
    out = []

    def rec(src, check, status, detail=""):
        out.append({"source": src, "check": check, "status": status, "detail": str(detail)[:300]})

    try:
        for name, code, kws, basis, *_ in KOMIS_SPECS:
            s, lab = raw.komis(kws, code, basis)
            rec("komis", name, "OK" if s is not None else "WARN",
                f"{lab} {s.index.min():%Y-%m-%d}~{s.index.max():%Y-%m-%d} ({len(s):,}개)" if s is not None
                else lab + " -> Base_Metal_download_v7 실행 (FRED IMF 월평균으로 보충되는 금속도 있음)")
        for name, sid, *_ in KOMIS_INDEX_SPECS:
            s, lab = raw.komis([], sid, ())
            rec("komis", name, "OK" if s is not None else "WARN",
                f"{lab} {s.index.min():%Y-%m-%d}~{s.index.max():%Y-%m-%d} ({len(s):,}개)" if s is not None
                else lab + " -> Base_Metal_download_v7 5-2 셀 (없으면 메이저금속지수는 자체 계산)")
        for name, code, _ in KOMIS_INV_SPECS:
            s, lab = raw.komis([], code, (), inventory=True)
            rec("komis", name, "OK" if s is not None else "WARN",
                f"{lab} ~{s.index.max():%Y-%m-%d} ({len(s):,}개)" if s is not None else lab + " -> v7 로 다시 받기 (없으면 수동)")
        if raw.has(T_TRADE):
            for hs in sorted({h for _, hl, *_ in TRADE_SPECS for h in hl}):
                d = raw._trade_db(hs)
                rec("customs", f"HS {hs}", "OK" if len(d) else "WARN",
                    f"{d.index.min():%Y-%m}~{d.index.max():%Y-%m} ({len(d)}개월)" if len(d) else
                    "DB 에 없음 -> 엔진이 관세청 API 로 보충 (수출입 V7 목록에 추가 권장)")
        else:
            rec("customs", T_TRADE, "WARN", "표 없음 -> 관세청 API 로만 받음")
        fred_ids = [sid for _, sid, *_ in FRED_SPECS] + [k[-1] for k in KOMIS_SPECS if k[-1]]
        if raw.has(T_FRED):
            col = {c.lower(): c for c in raw.cols(T_FRED)}
            a = col.get("series_id") or col.get("series")
            for sid in fred_ids:
                try:
                    k = int(raw.q(f"SELECT COUNT(*) AS n FROM {T_FRED} WHERE {a} = :s", s=sid)["n"].iloc[0])
                except Exception:  # noqa: BLE001
                    k = 0
                rec("fred", sid, "OK" if k else "WARN", f"DB {k}행" if k else "DB 에 없음 -> FRED API/CSV 로 받음")
        else:
            rec("fred", T_FRED, "WARN", "표 없음 -> FRED API/CSV 로 받음")
        for name, stat, i1, i2, *_ in ECOS_SPECS:
            rec("ecos", name, "OK" if cfg.get("ECOS_KEY") else "WARN", f"{stat}/{i1}" + (f"/{i2}" if i2 else "")
                + ("" if cfg.get("ECOS_KEY") else " (ECOS 키 없음)"))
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
    for k, nm, why in [("ECOS_KEY", "ECOS", "비철 물가·물량·가동률 비게 됨"),
                       ("CUSTOMS_KEY", "관세청", "DB 에 없는 HS 는 비게 됨"), ("FRED_KEY", "FRED", "키 없이 fredgraph.csv 로 받음")]:
        rec("keys", nm, "OK" if cfg.get(k) else "WARN", "있음" if cfg.get(k) else f"없음 ({why})")
    return pd.DataFrame(out)


OUTPUT_SUBDIR = Path("INVESTMENT") / "Index_market" / "Nonferrous_Industry"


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
    ap = argparse.ArgumentParser(description="비철금속 업종 지표 생성 (DB 우선, API 보충, 공용 저장소 저장)")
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
    res = build_nonferrous_indicators(cfg, eng)
    ps = save_outputs(res, a.out, engine=eng, save_db=not a.dry_run)
    for k, p in ps.items():
        print(f"{k:<10} {p}")



# =============================================================================
# 5. 지표상회 비철금속 표 형식
# =============================================================================
JIPYO_COLS = [  # (지표상회 열 이름, 엔진 이름, 단위)
    ("메이저금속지수", "메이저금속지수", "pt"), ("아연_가격", "아연_가격", "USD/톤"), ("동_가격", "동_가격", "USD/톤"),
    ("니켈_가격", "니켈_가격", "USD/톤"), ("납_가격", "납_가격", "USD/톤"), ("알루미늄_가격", "알루미늄_가격", "USD/톤"),
    ("금_가격", "금_가격", "USD/troz"), ("코발트_가격", "코발트_가격", "USD/톤"), ("리튬_가격", "리튬_가격", "RMB/kg"),
    ("납축전지_단가", "납축전지_단가", "USD/톤"), ("리튬1차전지_단가", "리튬1차전지_단가", "천불/톤"),
    ("납축전지-납_스프레드", "납축전지-납_스프레드", "USD/톤"), ("리튬1차전지-리튬_스프레드", "리튬1차전지-리튬_스프레드", "x10"),
]
# 지표상회 '22.5월호 비철금속 표 앞부분 (확인용)
JIPYO_SAMPLE = pd.DataFrame(
    [[1018.36, 1512, 4463, 8483, 1647, 1479, 1098, 23385, 112, 2152, 59.6, 791, 428],
     [1085.51, 1711, 4595, 8310, 1772, 1536, 1200, 22382, 131, 2189, 65.8, 871, 461],
     [1122.63, 1805, 4948, 8704, 1808, 1531, 1246, 23159, 143, 2165, 63.1, 748, 417],
     [1210.19, 1852, 4851, 8853, 1729, 1564, 1242, 23110, 141, 2175, 60.4, 729, 393],
     [1112.01, 1871, 4708, 8689, 1714, 1556, 1259, 23589, 137, 2181, 62.7, 798, 421]],
    index=pd.period_range("2016-01", periods=5, freq="M").astype(str), columns=[c for c, _, _ in JIPYO_COLS])


def jipyo_table(result: Dict[str, pd.DataFrame], start: str = "2016-01") -> pd.DataFrame:
    """엔진 결과 -> 지표상회 비철금속 표 (행 YYYY-MM, 열 지표상회 순서). 없는 열은 비움."""
    lg = result["long"]
    lg = lg[lg["name"].isin([e for _, e, _ in JIPYO_COLS])]
    w = lg.pivot_table(index="period_end", columns="name", values="value", aggfunc="last")
    w.index = pd.to_datetime(w.index).to_period("M").astype(str)
    out = pd.DataFrame(index=w.index)
    for col, eng, _ in JIPYO_COLS:
        out[col] = w[eng] if eng in w else np.nan
    return out[out.index >= start].sort_index()


def check_jipyo_sample(result: Dict[str, pd.DataFrame]) -> pd.DataFrame:
    """2016/01~05 지표상회 값과 엔진 값 비교 (차이 %). 1% 안쪽이면 같은 정의로 본다.
    납축전지-납 스프레드 2016-01 은 2015-12 납 가격을 쓰므로 DB 가 2015-12 부터 있어야 맞음."""
    t = jipyo_table(result, "2016-01").reindex(JIPYO_SAMPLE.index)
    rows = []
    for c in JIPYO_SAMPLE.columns:
        a, b = JIPYO_SAMPLE[c], t[c]
        gap = ((b - a) / a.abs() * 100).round(2)
        rows.append({"열": c, "지표상회 2016-01": a.iloc[0], "엔진 2016-01": round(b.iloc[0], 2) if pd.notna(b.iloc[0]) else np.nan,
                     "평균 차이 %": round(gap.abs().mean(), 2) if gap.notna().any() else np.nan,
                     "판정": ("없음" if gap.isna().all() else "같음" if gap.abs().max() <= 1.0
                            else "거의 같음 (반올림·환율 차이)" if gap.abs().max() <= 3.0 else "다름")})
    return pd.DataFrame(rows)
