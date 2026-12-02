# -*- coding: utf-8 -*-
"""
ecos_construction_codes_v4.py  -- 지표상회 '건설(+건자재·시멘트)' 지표의 ECOS 코드 (bok_econ_downloader_v8 가 읽음)

v4 (2026-12-02): v7 --resolve 결과 반영
    - 주택담보대출: 151Y005 의 월 항목 이름이 '주택관련대출-예금취급기관' 으로 바뀌어 있음 → 그 이름으로 찾음
    - 이산화티타늄: 404Y016·404Y014·401Y015 에 같은 이름 없음 → 생산자물가에서 제외.
      지표상회와 같은 관세청 HS 282300 수입단가(한국 수출입 V7)를 쓴다
    - PPI_도료: 404Y014 305611AA '도료' 로 확인 (1965~)
v3 (2026-12-02): v6 --resolve 결과 반영
    - PPI_도료: 품목별(404Y016)에는 '도료' 전체 항목이 없어 '우레탄도료' 가 잘못 잡힘 → 기본분류(404Y014) 먼저, 정확히 같은 이름만
    - PPI_이산화티타늄: 404Y016 에서 못 찾음 → '이산화티탄' 표기 추가, 기본분류·수입물가(401Y015)까지 찾음
    - 주택담보대출: 151Y005 에 '주택담보' 월 항목 없음 → 후보 통계표 여러 개를 차례로 찾음
    - stat_search: 차례로 찾을 통계표 목록 / exact: True 면 이름이 정확히 같은 항목만
v2 (2026-12-02): 페인트 전체(도료)와 이산화티타늄 생산자물가 추가. 품목 코드를 아직 확인하지 못해
    item_search(이름 우선순위 목록)로 실행 때 찾는다. 나머지 12종 코드는 ECOS 품목 목록에서 이름까지 확인됨.

economy_index_codes_v2.ECOS_INDEX_MAP 과 같은 형식. bok_econ_downloader_v7 가 이 파일을 찾으면
ECOS_INDEX_MAP 에 합쳐서 함께 수집한다 (bok_economic_indicators 테이블, Index_Name = 아래 키).
코드는 construction_stats_finder_v1 결과(2026-11-30)로 확정. 생산자물가지수는 2020=100.

items 대신 item_search 가 있으면 실행할 때 ECOS StatisticItemList 에서 이름으로 품목 코드를 찾는다.
star: 지표상회 핵심지표(★) 여부 (차트 제목 표시용)
"""

PPI = "404Y016"   # 생산자물가지수(품목별), 월

CONSTRUCTION_MAP = {
    # ---- 건자재·시멘트 생산자물가 (지표상회: '통계청(2015=100)' 표기, 실제 작성기관은 한국은행) ----
    "PPI_시멘트":       {"stat_code": PPI, "items": ["30622101AA"], "index_code": "PPI_CEMENT",
                         "category": "건설", "lag_days": 20, "star": 1, "detail": "포틀랜드시멘트 (기본분류 시멘트 306221AA 대안)"},
    "PPI_레미콘":       {"stat_code": PPI, "items": ["30623101AA"], "index_code": "PPI_REMICON",
                         "category": "건설", "lag_days": 20, "star": 1},
    "PPI_모래":         {"stat_code": PPI, "items": ["20122101AA"], "index_code": "PPI_SAND",
                         "category": "건설", "lag_days": 20, "star": 1},
    "PPI_원목":         {"stat_code": PPI, "items": ["10131101AA"], "index_code": "PPI_LOG",
                         "category": "건설", "lag_days": 20, "star": 0},
    "PPI_중밀도섬유판": {"stat_code": PPI, "items": ["30311302AA"], "index_code": "PPI_MDF",
                         "category": "건설", "lag_days": 20, "star": 0},
    "PPI_파티클보드":   {"stat_code": PPI, "items": ["30311301AA"], "index_code": "PPI_PB",
                         "category": "건설", "lag_days": 20, "star": 0},
    "PPI_유성페인트":   {"stat_code": PPI, "items": ["30561101AA"], "index_code": "PPI_PAINT_OIL",
                         "category": "건설", "lag_days": 20, "star": 0},
    "PPI_수성페인트":   {"stat_code": PPI, "items": ["30561102AA"], "index_code": "PPI_PAINT_WATER",
                         "category": "건설", "lag_days": 20, "star": 0},
    "PPI_우레탄도료":   {"stat_code": PPI, "items": ["30561103AA"], "index_code": "PPI_PAINT_URETHANE",
                         "category": "건설", "lag_days": 20, "star": 0},
    "PPI_에폭시도료":   {"stat_code": PPI, "items": ["30561104AA"], "index_code": "PPI_PAINT_EPOXY",
                         "category": "건설", "lag_days": 20, "star": 0},
    "PPI_콘크리트파일": {"stat_code": PPI, "items": ["30623204AA"], "index_code": "PPI_PHC_PILE",
                         "category": "건설", "lag_days": 20, "star": 0, "detail": "지표상회 PHC파일지수"},
    "PPI_인조대리석":   {"stat_code": PPI, "items": ["30623202AA"], "index_code": "PPI_ART_MARBLE",
                         "category": "건설", "lag_days": 20, "star": 0, "detail": "2014-01 부터"},
    # v2 추가: 이름으로 찾음 (앞에 있는 이름일수록 우선, 정확히 같은 이름 > 이름으로 시작 > 포함)
    "PPI_도료":         {"stat_code": "404Y014", "items": ["305611AA"],
                         "index_code": "PPI_PAINT_ALL", "category": "건설", "lag_days": 20, "star": 0,
                         "detail": "도료 전체 (지표상회 페인트 생산자물가)"},
    # ---- 유동성·주택금융 ----
    "M2_말잔_원계열":   {"stat_code": "161Y008", "items": ["BBGA00"], "index_code": "M2_EOP_NSA",
                         "category": "통화", "lag_days": 45, "star": 0, "detail": "2003-10 부터 (단위 십억원)"},
    "주택담보대출_예금취급기관": {"stat_code": "151Y005",
                         "item_search": ["주택관련대출-예금취급기관", "주택담보대출-예금취급기관", "주택담보대출"], "exact": True, "index_code": "MORTGAGE_DEPOSITORY",
                         "category": "주택금융", "lag_days": 40, "star": 1,
                         "detail": "예금취급기관 가계대출(용도별) 주택관련대출 (옛 이름 주택담보대출). YoY 가 지표상회 주택담보대출증가율"},
}

# 참고: 같은 통계표의 다른 후보
#   시멘트 기본분류 404Y014 306221AA / 30622AA, 레미콘 기본분류 404Y014 306231AA, 원목 404Y014 101311AA
#   M2 평잔 원계열 161Y006 BBHA00, 2003년 이전 M2 말잔 101Y002 BBGA00
