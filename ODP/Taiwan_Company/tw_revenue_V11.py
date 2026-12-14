"""tw_revenue_V11.py — 대만 대표기업 월 매출 수집·예측·시각화 (단일 파일)

사용법: 더블클릭 → 메뉴 선택.
  - 데이터: MariaDB investar (DATA/config.py 접속 정보 사용)
  - 차트:   이 파일과 같은 폴더의 output/

파일 V11 변경사항: 수집 대상 정리 (90개 → 85개)
 - 분석에 쓰지 않는 KY(외국 법인) 종목 5개를 수집 대상에서 제외(주석 처리)
   1590 Airtac, 2637 Wisdom Marine, 6415 Silergy, 3665 BizLink, 4958 Zhen Ding
   (DB에 이미 쌓인 데이터는 그대로 남음)
 - 남은 대상에 외국 법인이 없으므로 MOPS 외국 법인(_1) 페이지는 읽지 않도록 기본값 변경
   → 과거 수집·보충 시간 절반. KY 종목을 다시 넣을 때는 MOPS_KINDS = ("0", "1")

파일 V10 변경사항: KY(외국 법인) 종목 과거 수집 · 누락 자동 보충
 - MOPS 월매출 집계는 국내 법인(_0)과 외국 법인(_1, KY 종목) 페이지가 분리돼 있음.
   V9까지는 _0만 읽어 KY 종목(1590, 2637, 3665, 4958, 6415) 과거 이력이 비어 있었음
   → 과거 수집 시 _0 + _1 두 페이지를 모두 읽도록 변경 (MOPS_KINDS)
 - 최신 월 수집(latest): OpenAPI가 성공해도 대상 기업 중 최신 월이 빠진 기업이 있으면
   그 기업만 MOPS 페이지(국내·외국, 상장·상궤)로 보충 수집
 - [8] 이력 점검
   · 보충 대상에 '이력 부족·미수집'뿐 아니라 '지연·공백' 기업도 포함
     (가장 이른 누락 월부터 한 번에 수집)
   · LISTING_START에 등록한 종목은 상장 이후 전체가 있으면 '정상(상장 후)'으로 표시
 - 6415 Silergy → Silergy-KY 로 표시명 정정 (외국 법인)

파일 V9 변경사항: 예측구간 저장 · TPEx 보정 · 이력 점검
 - 예측구간(lower_95/upper_95) 저장 수정
   · 사용자 모듈 반환값에서 구간 키를 폭넓게 탐색 (lower/upper, lo/hi, ci_lower,
     yhat_lower, lower_bound 등 'low'/'up' 패턴, conf_int 배열·DataFrame)
   · 그래도 구간이 없으면 같은 모델의 내장(statsmodels) 예측구간을 계산해
     '상대 폭'(하한/예측, 상한/예측)만 빌려 사용자 예측값에 씌움 → engine='user+ci'
   · 사용자 모듈이 돌려주는 키 목록을 모델별 1회 출력 (원인 진단용)
 - OTC_TICKERS에 TPEx(상궤) 종목 반영: 8299, 5609, 3260, 6488, 5347
 - [8] 이력 점검 메뉴 / CLI `check` 추가
   · 기업별 최초·최근 월, 관측 개월 수, 중간 공백, 최신월 지연을 표로 출력
   · 이력 부족 기업이 있으면 그 기업만 대상으로 과거 수집을 바로 실행 가능
 - 과거 수집(collect_range) 종료 시 '한 번도 찾지 못한 기업'·'일부 월만 찾은 기업' 요약
   (KY 종목 등 MOPS 페이지 파싱 누락을 바로 확인)

파일 V8 변경사항: investar config 이름 충돌 수정
 - 노트북 부트스트랩이 이 파일을 sys.modules["config"]로 별칭 등록하면
   get_conn()의 `import config`가 DATA/config.py 대신 이 파일 자신을 가져와
   AttributeError(get_engine 없음)가 나던 문제 해결
 - DATA/config.py를 파일 경로로 직접 로드해 'investar_config'라는 고유 이름으로 등록
 - DATA 쪽 모듈(config.py 자체, universal_ts_forecast_function 등)이 내부에서
   `import config`를 해도 실제 investar config를 받도록, 로드/임포트 구간에서만
   sys.modules["config"]를 일시 교체 후 원복
 - get_conn() 오류 메시지 구분: DATA/config.py 미발견 / get_engine·get_db_info 누락
 - close_conn(conn) 추가 (SQLAlchemy 엔진 dispose)

파일 V7 변경사항: 저장소를 로컬 SQLite(revenue.db) → MariaDB investar로 전환
 - investar 표준 규격 STD-1 적용 (db 섹션 상단 설명 참조)
 - 신규 테이블: tw_revenue_monthly, tw_revenue_monthly_vintage, tw_revenue_forecast
 - 최초 관측 시각(first_collected_at)과 값 변경 이력(vintage) 저장 → as-of 재현 가능
 - 예측에 horizon, engine(user/builtin/mean), forecast_at 기록
 - 기존 revenue.db 일괄 이관 메뉴 [7] / CLI `migrate` 추가 (원본 파일은 변경하지 않음)
 - 기존 investar.taiwan_company_revenue 테이블은 건드리지 않음

v8 변경사항: TPEx OpenAPI 안정화
 - OpenAPI 조회 시 최대 3회 재시도, 2회차부터 gzip 압축 해제(identity) 및
   Connection: close 적용 (TPEx IncompleteRead 오류 대응)
 - collect_latest를 시장별 독립 처리로 변경: TWSE/TPEx 중 실패한 쪽만
   MOPS(sii/otc) 지난달 페이지로 폴백 → 상궤 종목 조용한 누락 방지

v7 변경사항: 상궤(TPEx) 시장 수집 지원
 - COMPANIES에 8299 Phison Electronics 추가 (TPEx 상장)
 - MOPS 과거 수집: sii(상장) + otc(상궤) 두 시장 페이지를 모두 순회
 - 최신 월 증분 수집: TWSE OpenAPI(t187ap05_L)에 더해
   TPEx OpenAPI(mopsfin_t187ap05_O)도 함께 조회 (source='openapi-tpex')
 - 접속 진단 메뉴에서 otc 페이지와 TPEx OpenAPI 상태도 함께 점검

v6 변경사항: 사용자 예측 모듈 연동
 - setup_universal_paths(): 스크립트 위치/현재 폴더에서 상위로 DATA 폴더를
   자동 탐색해 sys.path에 추가 (Korea_revenue_forecast_v2와 동일 방식)
 - 예측 시 DATA/universal_ts_forecast_function의
   forecast_sarima / forecast_ets / forecast_theta (try_transforms=True, 계절주기 12)를
   1순위로 사용, Ensemble은 세 모델 예측의 단순 평균
 - DATA 폴더나 모듈이 없으면 자동으로 내장 statsmodels 엔진으로 폴백
 - 예측 로그에 모델별 사용 엔진 표시 (예: sarima:user / sarima:builtin)
"""
# --- 필요 패키지 자동 설치 (최초 1회) -------------------------------
def _ensure_packages():
    import importlib.util, subprocess, sys
    need = {"requests": "requests", "pandas": "pandas", "lxml": "lxml",
            "statsmodels": "statsmodels", "matplotlib": "matplotlib",
            "sqlalchemy": "sqlalchemy", "pymysql": "pymysql"}
    missing = [pip for mod, pip in need.items()
               if importlib.util.find_spec(mod) is None]
    if missing:
        print(f"필요 패키지 자동 설치 중: {', '.join(missing)} (잠시 기다려 주세요)")
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])
        print("설치 완료.\n")

_ensure_packages()
# ---------------------------------------------------------------------
# ======================================================================
# === config.py ===
# ======================================================================
"""프로젝트 전역 설정."""
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def setup_universal_paths(quiet: bool = False):
    """
    어떤 PC에서도 작동하는 범용 경로 설정.
    스크립트 위치와 현재 작업 폴더에서 상위로 올라가며 DATA 폴더를 찾아
    sys.path에 추가한다 (사용자 예측 모듈 import용).
    찾지 못해도 오류 없이 None을 반환한다 (내장 엔진 폴백).
    """
    seen = set()
    for start in (Path.cwd(), BASE_DIR):
        for parent in [start, *start.parents]:
            if parent in seen:
                continue
            seen.add(parent)
            data_folder = parent / "DATA"
            if data_folder.exists():
                for p in (str(parent), str(data_folder)):
                    if p not in sys.path:
                        sys.path.insert(0, p)
                if not quiet:
                    print("=" * 60)
                    print("경로 설정 완료")
                    print(f"프로젝트 루트: {parent}")
                    print(f"DATA 폴더:    {data_folder}")
                    print("=" * 60)
                return {"project_root": parent, "data_folder": data_folder,
                        "current": Path.cwd()}
    if not quiet:
        print("[경로] DATA 폴더를 찾지 못했습니다 → 내장 예측 엔진을 사용합니다.")
    return None
# 구버전 로컬 SQLite 경로 (이관 메뉴에서만 사용, 읽기 전용)
LEGACY_SQLITE_PATH = BASE_DIR / "revenue.db"
OUTPUT_DIR = BASE_DIR / "output"

# 수집 대상 기업 (종목코드: 표시용 이름)
# 대만 시가총액 상위 50개 (2026년 TWSE 가권지수 시총 비중 기준, 전부 상장 sii)
# 필요 시 자유롭게 추가/삭제하면 됩니다.
# 대만 월매출 수집 대상 기업 목록 v2
# - 기존 51개(v1) 유지 + 운송/물류 + 거시·업황 신호용 기업 추가
# - TPEx(상궤) 상장 종목은 주석으로 표시 (otc 시장 수집 경로 확인 필요)
# - 추가 종목의 상장시장은 수집 첫 실행 시 로그로 재확인할 것

COMPANIES = {
    # ===== 기존 v1 목록 =====
    "2330": "TSMC",
    "2308": "Delta Electronics",
    "2454": "MediaTek",
    "2317": "Hon Hai (Foxconn)",
    "3711": "ASE Technology",
    "2383": "Elite Material",
    "3037": "Unimicron",
    "2345": "Accton Technology",
    "2881": "Fubon Financial",
    "2382": "Quanta Computer",
    "2882": "Cathay Financial",
    "3017": "Asia Vital Components",
    "2412": "Chunghwa Telecom",
    "2891": "CTBC Financial",
    "2303": "UMC",
    "2360": "Chroma ATE",
    "7769": "Grand Process Tech",
    "6669": "Wiwynn",
    "3653": "Jentech Precision",
    "1303": "Nan Ya Plastics",
    "2368": "Gold Circuit Electronics",
    "2885": "Yuanta Financial",
    "2408": "Nanya Technology",
    "2327": "Yageo",
    "8046": "Nan Ya PCB",
    "2887": "Taishin Shinkong Financial",
    "2886": "Mega Financial",
    "3443": "Global Unichip",
    # "3665": "BizLink-KY",               # V11 제외 (KY, 분석 미사용)
    "6505": "Formosa Petrochemical",
    "2884": "E.SUN Financial",
    # "4958": "Zhen Ding-KY",             # V11 제외 (KY, 분석 미사용)
    "2890": "SinoPac Financial",
    "2880": "Hua Nan Financial",
    "2603": "Evergreen Marine",
    "3231": "Wistron",
    "2357": "ASUSTeK",
    "3045": "Taiwan Mobile",
    "2892": "First Financial",
    "2344": "Winbond Electronics",
    "1216": "Uni-President",
    "2301": "Lite-On Technology",
    "6515": "WinWay Technology",
    "2059": "King Slide Works",
    "2449": "King Yuan Electronics",
    "2883": "KGI Financial",
    "5880": "Taiwan Cooperative Financial",
    "3008": "Largan Precision",
    "4904": "Far EasTone",
    "1301": "Formosa Plastics",
    "8299": "Phison Electronics",  # TPEx(상궤) 상장 — otc 시장에서 수집됨

    # ===== 추가 1: 운송·물류 (EXPD/CHRW/FDX/UPS, 컨테이너·벌크 운임 신호) =====
    "2609": "Yang Ming Marine",            # 컨테이너 선사
    "2615": "Wan Hai Lines",               # 아시아 역내 컨테이너 선사
    # "2637": "Wisdom Marine-KY",          # V11 제외 (KY, 분석 미사용) 벌크선
    "2606": "U-Ming Marine",               # 벌크선 (철광석·석탄 운송)
    "2610": "China Airlines",              # 항공 (화물 비중 있으나 여객 혼재)
    "2618": "EVA Airways",                 # 항공 (화물 비중 있으나 여객 혼재)
    "5609": "Dimerco Express",             # 포워더 — TPEx(상궤) 상장 추정, EXPD 채택 모형 입력
    "2636": "T3EX Global",                 # 포워더 — EXPD 채택 모형 입력

    # ===== 추가 2: 메모리·반도체 업황 (MU, WDC, 반도체 사이클) =====
    "2337": "Macronix",                    # NOR/NAND 플래시
    "3260": "ADATA Technology",            # 메모리 모듈 — TPEx(상궤), 메모리 현물가 신호
    "2451": "Transcend Information",       # 메모리 모듈·스토리지
    "6488": "GlobalWafers",                # 실리콘 웨이퍼 — TPEx(상궤), 반도체 전방 사이클
    "5347": "Vanguard International",      # 성숙공정 파운드리 — TPEx(상궤)
    "2379": "Realtek Semiconductor",       # PC·네트워크 IC (소비자 IT 수요)
    "3034": "Novatek Microelectronics",    # 디스플레이 드라이버 IC (TV·스마트폰)
    # "6415": "Silergy-KY",                # V11 제외 (KY, 분석 미사용) 아날로그·전력 IC

    # ===== 추가 3: PC·서버·애플 공급망 (DELL, HPQ, AAPL, SMCI) =====
    "2353": "Acer",                        # PC 브랜드
    "2324": "Compal Electronics",          # 노트북 ODM
    "4938": "Pegatron",                    # 애플 조립
    "2356": "Inventec",                    # 서버·노트북 ODM
    "2376": "Gigabyte Technology",         # AI 서버·그래픽카드
    "2377": "Micro-Star International",    # 게이밍 PC·메인보드
    "2395": "Advantech",                   # 산업용 PC·IoT (글로벌 산업 사이클)

    # ===== 추가 4: 디스플레이 패널 (패널가 사이클) =====
    "2409": "AUO",
    "3481": "Innolux",

    # ===== 추가 5: 산업재·설비투자 (중국·글로벌 capex, 미국 전력망) =====
    # "1590": "Airtac International-KY",   # V11 제외 (KY, 분석 미사용) 공압부품
    "2049": "Hiwin Technologies",          # 리니어 가이드·로봇 (자동화 투자)
    "1519": "Fortune Electric",            # 변압기 (미국 전력망 투자, ETN/GEV 신호)
    "1503": "Shihlin Electric",            # 중전기·변압기

    # ===== 추가 6: 소재 (중국·아시아 경기) =====
    "2002": "China Steel",                 # 철강
    "1101": "TCC Group (Taiwan Cement)",   # 시멘트
    "1326": "Formosa Chemicals & Fibre",   # 석유화학·섬유

    # ===== 추가 7: 미국 소비재 공급망 (NKE, LULU, GAP 등 리테일 수요) =====
    "9910": "Feng Tay Enterprises",        # 나이키 신발 OEM
    "9904": "Pou Chen",                    # 나이키·아디다스 신발 OEM
    "1476": "Eclat Textile",               # 기능성 원단 (룰루레몬 등)
    "1477": "Makalot Industrial",          # 의류 OEM (GAP·유니클로 등)
    "9921": "Giant Manufacturing",         # 자전거

    # ===== 추가 8: 대만 내수 =====
    "2912": "President Chain Store",       # 편의점 (대만 소비)
    "2207": "Hotai Motor",                 # 토요타 유통 (대만 내구재 소비)
}

if __name__ == "__main__":
    # 중복·개수 점검
    print("총 기업 수:", len(COMPANIES))
    assert len(COMPANIES) == len(set(COMPANIES.keys())), "중복 티커 존재"

# MOPS 월별 매출 집계 페이지
# 2024년 사이트 개편 이후 신 도메인(mops)의 정적 페이지는 404이며,
# 구버전 아카이브(mopsov)에 데이터가 남아 있으므로 mopsov를 먼저 시도한다.
# 주소 끝자리 {kind}: 0 = 국내 법인, 1 = 외국 법인(KY 종목 등)
MOPS_URL_TEMPLATES = [
    "https://mopsov.twse.com.tw/nas/t21/{market}/t21sc03_{roc_year}_{month}_{kind}.html",
    "https://mops.twse.com.tw/nas/t21/{market}/t21sc03_{roc_year}_{month}_{kind}.html",
]
# 현재 수집 대상에 외국 법인(KY)이 없어 국내 페이지만 읽는다. KY 종목 추가 시 ("0", "1")
MOPS_KINDS = ("0",)
MOPS_KIND_LABEL = {"0": "국내", "1": "외국(KY)"}
# 페이지가 정상인지 판단하는 최소 크기(bytes). 외국 법인 페이지는 종목 수가 적어 작다
MOPS_MIN_BYTES = {"0": 5000, "1": 1500}

# 상장(공시 시작)이 2019-01보다 늦은 종목: 상장 이후 전체가 있으면 이력 점검에서 정상 처리
# 값은 V9 백필 결과상 최초 월. 상장일을 확인해 다르면 수정할 것
LISTING_START = {
    "6515": "2019-08",   # WinWay Technology
    "7769": "2024-07",   # Grand Process Tech
}

# TWSE OpenAPI - 상장사 최신 월 매출 (JSON)
TWSE_OPENAPI_MONTHLY = "https://openapi.twse.com.tw/v1/opendata/t187ap05_L"
# TPEx OpenAPI - 상궤(上櫃)사 최신 월 매출 (JSON) — 8299 Phison 등 TPEx 종목용
TPEX_OPENAPI_MONTHLY = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O"

MARKET = "sii"          # (구버전 호환용 기본값)
# 상궤(TPEx) 종목. market 정보가 없는 행(구 SQLite 등)의 보정용
# (COMPANIES 주석에 TPEx로 표시된 종목. 신규 TPEx 종목 추가 시 여기에도 넣을 것)
OTC_TICKERS = {"8299", "5609", "3260", "6488", "5347"}
MARKETS = ["sii", "otc"]  # sii=상장(TWSE), otc=상궤(TPEx). rotc=흥궤는 미포함

# MOPS는 브라우저가 아닌 요청을 차단하는 경우가 있어 브라우저형 헤더를 최대한 갖춘다
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/avif,image/webp,*/*;q=0.8"),
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
    "Referer": "https://mopsov.twse.com.tw/mops/web/index",
    "Connection": "keep-alive",
}

# 요청 간 대기 시간(초) - 서버 부담 방지
REQUEST_DELAY_SEC = 2.0

# SARIMA 기본 설정
SARIMA_ORDER = (1, 1, 1)
SARIMA_SEASONAL_ORDER = (1, 1, 1, 12)
MIN_OBS_FOR_FORECAST = 30  # 최소 관측치(개월)


# ======================================================================
# === db.py (MariaDB investar, 표준 규격 STD-1) ===
# ======================================================================
"""MariaDB investar 저장 계층.

investar 표준 규격 STD-1 (향후 전 테이블 통일 기준)
 1. 테이블명  소문자 snake_case, {국가}_{대상}_{주기 또는 용도}  예) tw_revenue_monthly
 2. 문자셋    ENGINE=InnoDB, CHARSET=utf8mb4, COLLATE=utf8mb4_general_ci
 3. 식별자    ticker VARCHAR(20) = 거래소 원 코드 문자열(접두/접미 없음), market 컬럼 병기
 4. 기간      period_end DATE = 기간 말일(월말, 분기말), freq CHAR(1) = D/W/M/Q/Y
 5. 값        원 단위 그대로 저장, unit 과 currency(ISO 4217) 컬럼으로 명시
 6. 시점      first_collected_at(최초 관측, 이후 갱신 안 함), last_collected_at(최근 관측), KST
 7. 이력      값이 처음 들어오거나 바뀔 때 {테이블}_vintage 에 append (as-of 재현용)
 8. 예측      basis_period_end(사용한 마지막 실적), target_period_end, horizon, model,
              engine, forecast_at. 기준월이 다르면 별도 행으로 이력 보존
 9. 감사      created_at, updated_at (DB 자동 관리)

테이블
 - tw_revenue_monthly         : 실적 월 매출 최신값 (PK ticker, period_end)
 - tw_revenue_monthly_vintage : 실적의 신규/수정 이력 (append only)
 - tw_revenue_forecast        : 예측 이력 (PK ticker, model, basis_period_end, target_period_end)

collector/forecaster/visualizer는 기존처럼 (year, month) dict/tuple을 주고받고,
period_end 변환은 이 계층 안에서만 처리한다.
"""
import calendar
import contextlib
import importlib.util
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import bindparam, text

KST = timezone(timedelta(hours=9))

T_REV = "tw_revenue_monthly"
T_REV_VIN = "tw_revenue_monthly_vintage"
T_FC = "tw_revenue_forecast"

FREQ = "M"
UNIT = "thousand"   # MOPS 원본 단위: 천
CURRENCY = "TWD"    # 대만달러 ISO 4217

_TABLE_OPTS = "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci"

DDL = [
    f"""
CREATE TABLE IF NOT EXISTS {T_REV} (
    ticker             VARCHAR(20)  NOT NULL COMMENT '거래소 원 코드 (예: 2330)',
    market             VARCHAR(10)  NULL     COMMENT 'sii=TWSE 상장, otc=TPEx 상궤',
    company_name       VARCHAR(100) NULL,
    period_end         DATE         NOT NULL COMMENT '월말일',
    freq               CHAR(1)      NOT NULL DEFAULT 'M',
    revenue            BIGINT       NULL     COMMENT '당월 매출',
    mom_pct            DOUBLE       NULL     COMMENT '전월 대비 %',
    yoy_pct            DOUBLE       NULL     COMMENT '전년 동월 대비 %',
    unit               VARCHAR(20)  NOT NULL DEFAULT 'thousand',
    currency           CHAR(3)      NOT NULL DEFAULT 'TWD',
    source             VARCHAR(20)  NULL     COMMENT 'mops | openapi | openapi-tpex',
    first_collected_at DATETIME     NOT NULL COMMENT '최초 관측 시각(KST)',
    last_collected_at  DATETIME     NOT NULL COMMENT '최근 관측 시각(KST)',
    created_at         TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (ticker, period_end),
    KEY idx_period_end (period_end)
) {_TABLE_OPTS} COMMENT='대만 기업 월 매출 실적 (STD-1)'
""",
    f"""
CREATE TABLE IF NOT EXISTS {T_REV_VIN} (
    id           BIGINT      NOT NULL AUTO_INCREMENT,
    ticker       VARCHAR(20) NOT NULL,
    period_end   DATE        NOT NULL,
    revenue      BIGINT      NULL,
    mom_pct      DOUBLE      NULL,
    yoy_pct      DOUBLE      NULL,
    source       VARCHAR(20) NULL,
    change_type  VARCHAR(10) NOT NULL COMMENT 'new | revised',
    collected_at DATETIME    NOT NULL COMMENT '이 값을 관측한 시각(KST)',
    created_at   TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_key_time (ticker, period_end, collected_at)
) {_TABLE_OPTS} COMMENT='대만 기업 월 매출 관측 이력 (STD-1 vintage)'
""",
    f"""
CREATE TABLE IF NOT EXISTS {T_FC} (
    ticker            VARCHAR(20) NOT NULL,
    model             VARCHAR(20) NOT NULL COMMENT 'sarima | theta | ets | ensemble',
    basis_period_end  DATE        NOT NULL COMMENT '예측에 사용한 마지막 실적 월말',
    target_period_end DATE        NOT NULL COMMENT '예측 대상 월말',
    freq              CHAR(1)     NOT NULL DEFAULT 'M',
    horizon           SMALLINT    NOT NULL COMMENT '기준월 대비 몇 개월 뒤',
    value             DOUBLE      NULL     COMMENT '예측값',
    lower_95          DOUBLE      NULL,
    upper_95          DOUBLE      NULL,
    unit              VARCHAR(20) NOT NULL DEFAULT 'thousand',
    currency          CHAR(3)     NOT NULL DEFAULT 'TWD',
    engine            VARCHAR(20) NULL     COMMENT 'user | builtin | mean',
    forecast_at       DATETIME    NOT NULL COMMENT '예측 실행 시각(KST)',
    created_at        TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (ticker, model, basis_period_end, target_period_end),
    KEY idx_target (ticker, target_period_end)
) {_TABLE_OPTS} COMMENT='대만 기업 월 매출 예측 이력 (STD-1)'
""",
]

# 같은 키가 이미 있으면: 더 최근 관측일 때만 값 갱신, first는 더 이른 시각 유지.
# MariaDB는 UPDATE 절을 왼쪽부터 평가하므로 last_collected_at 갱신을 맨 뒤에 둔다.
_UPSERT_REV = f"""
INSERT INTO {T_REV}
    (ticker, market, company_name, period_end, freq, revenue, mom_pct, yoy_pct,
     unit, currency, source, first_collected_at, last_collected_at)
VALUES
    (:ticker, :market, :company_name, :period_end, '{FREQ}', :revenue, :mom_pct, :yoy_pct,
     '{UNIT}', '{CURRENCY}', :source, :ts, :ts)
ON DUPLICATE KEY UPDATE
    market       = IF(VALUES(last_collected_at) >= last_collected_at, COALESCE(VALUES(market), market), market),
    company_name = IF(VALUES(last_collected_at) >= last_collected_at, COALESCE(VALUES(company_name), company_name), company_name),
    revenue      = IF(VALUES(last_collected_at) >= last_collected_at, VALUES(revenue), revenue),
    mom_pct      = IF(VALUES(last_collected_at) >= last_collected_at, VALUES(mom_pct), mom_pct),
    yoy_pct      = IF(VALUES(last_collected_at) >= last_collected_at, VALUES(yoy_pct), yoy_pct),
    source       = IF(VALUES(last_collected_at) >= last_collected_at, VALUES(source), source),
    first_collected_at = LEAST(first_collected_at, VALUES(first_collected_at)),
    last_collected_at  = GREATEST(last_collected_at, VALUES(last_collected_at))
"""

_INSERT_VIN = f"""
INSERT INTO {T_REV_VIN}
    (ticker, period_end, revenue, mom_pct, yoy_pct, source, change_type, collected_at)
VALUES
    (:ticker, :period_end, :revenue, :mom_pct, :yoy_pct, :source, :change_type, :ts)
"""

_UPSERT_FC = f"""
INSERT INTO {T_FC}
    (ticker, model, basis_period_end, target_period_end, freq, horizon,
     value, lower_95, upper_95, unit, currency, engine, forecast_at)
VALUES
    (:ticker, :model, :basis_period_end, :target_period_end, '{FREQ}', :horizon,
     :value, :lower_95, :upper_95, '{UNIT}', '{CURRENCY}', :engine, :ts)
ON DUPLICATE KEY UPDATE
    horizon     = VALUES(horizon),
    value       = VALUES(value),
    lower_95    = VALUES(lower_95),
    upper_95    = VALUES(upper_95),
    engine      = VALUES(engine),
    forecast_at = VALUES(forecast_at)
"""


def _period_end(year, month):
    """(연, 월) → 그 달의 말일 date."""
    year, month = int(year), int(month)
    return date(year, month, calendar.monthrange(year, month)[1])


def _now():
    """현재 시각(KST, tz 정보 없는 datetime, 초 단위)."""
    return datetime.now(KST).replace(tzinfo=None, microsecond=0)


def _market(r, ticker):
    m = r.get("market")
    if m:
        return m
    src = r.get("source") or ""
    if "tpex" in src or ticker in OTC_TICKERS:
        return "otc"
    return "sii"


# ---------------- investar config 로딩 (이름 충돌 방지) ----------------
# 노트북 부트스트랩은 이 단일 파일을 sys.modules["config"]로 별칭 등록한다.
# 그 상태에서 `import config`를 하면 DATA/config.py가 아니라 이 파일 자신이 반환되므로,
# DATA/config.py는 반드시 파일 경로로 직접 로드해 고유 이름으로 등록한다.
_INVESTAR_MOD_NAME = "investar_config"


def _is_investar_config(mod):
    return (mod is not None and hasattr(mod, "get_engine")
            and hasattr(mod, "get_db_info"))


@contextlib.contextmanager
def _config_alias(mod):
    """블록 안에서만 sys.modules["config"]를 mod로 바꾸고, 끝나면 원래대로 되돌린다.
    DATA 쪽 모듈이 내부에서 `import config`를 해도 investar config를 받게 하기 위함."""
    if mod is None:                    # 교체할 대상이 없으면 아무것도 하지 않음
        yield
        return
    missing = object()
    prev = sys.modules.get("config", missing)
    sys.modules["config"] = mod
    try:
        yield
    finally:
        if prev is missing:
            if sys.modules.get("config") is mod:
                del sys.modules["config"]
        else:
            sys.modules["config"] = prev


def _load_investar_config():
    """DATA/config.py를 'investar_config'로 로드해 반환. 없으면 ImportError."""
    cached = sys.modules.get(_INVESTAR_MOD_NAME)
    if _is_investar_config(cached):
        return cached
    paths = setup_universal_paths(quiet=True)
    if not paths:
        raise ImportError("DATA 폴더를 찾지 못했습니다.")
    cfg_path = Path(paths["data_folder"]) / "config.py"
    if not cfg_path.exists():
        raise ImportError(f"DATA/config.py가 없습니다: {cfg_path}")
    spec = importlib.util.spec_from_file_location(_INVESTAR_MOD_NAME, cfg_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[_INVESTAR_MOD_NAME] = mod
    try:
        with _config_alias(mod):       # config.py 내부의 자기참조 import 대비
            spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(_INVESTAR_MOD_NAME, None)
        raise
    return mod


def get_conn():
    """DATA/config.py로 investar 엔진을 만들고 표준 테이블을 준비한다."""
    try:
        investar_config = _load_investar_config()
    except ImportError as e:
        raise RuntimeError(
            f"DATA/config.py를 찾지 못했습니다 ({e}). 이 파일을 investment_strategy 폴더 "
            "아래(DATA 폴더가 보이는 위치)에 두고 실행하세요."
        ) from e
    if not _is_investar_config(investar_config):
        raise RuntimeError(
            f"{getattr(investar_config, '__file__', 'DATA/config.py')}에 "
            "get_engine / get_db_info 함수가 없습니다. investar 설정 파일이 맞는지 확인하세요."
        )
    with _config_alias(investar_config):
        engine = investar_config.get_engine(investar_config.get_db_info())
    with engine.begin() as cx:
        for ddl in DDL:
            cx.execute(text(ddl))
    return engine


def close_conn(conn):
    """get_conn()이 돌려준 SQLAlchemy 엔진의 커넥션 풀을 정리한다."""
    try:
        conn.dispose()
    except AttributeError:
        conn.close()


def upsert_revenue(conn, rows, collected_at=None):
    """실적 저장. rows: dict 리스트
    (company_id, company_name, year, month, revenue, mom_pct, yoy_pct, source[, market])

    신규 키이거나 매출 값이 바뀐 행은 vintage 테이블에도 기록한다.
    반환: vintage에 기록한 행 수
    """
    if not rows:
        return 0
    ts = collected_at or _now()
    recs = {}
    for r in rows:
        tk = str(r["company_id"]).strip()
        rec = {
            "ticker": tk,
            "market": _market(r, tk),
            "company_name": r.get("company_name"),
            "period_end": _period_end(r["year"], r["month"]),
            "revenue": None if r.get("revenue") is None else int(r["revenue"]),
            "mom_pct": r.get("mom_pct"),
            "yoy_pct": r.get("yoy_pct"),
            "source": r.get("source"),
            "ts": ts,
        }
        recs[(tk, rec["period_end"])] = rec  # 같은 배치 안 중복 키는 마지막 값 사용
    recs = list(recs.values())

    q_exist = text(
        f"SELECT ticker, period_end, revenue FROM {T_REV} "
        f"WHERE ticker IN :tk AND period_end IN :pe"
    ).bindparams(bindparam("tk", expanding=True), bindparam("pe", expanding=True))

    with conn.begin() as cx:
        existing = {}
        res = cx.execute(q_exist, {"tk": sorted({x["ticker"] for x in recs}),
                                   "pe": sorted({x["period_end"] for x in recs})})
        for tk, pe, rv in res:
            existing[(tk, pe)] = rv
        vin = []
        for x in recs:
            key = (x["ticker"], x["period_end"])
            if key not in existing:
                vin.append(dict(x, change_type="new"))
            elif existing[key] != x["revenue"]:
                vin.append(dict(x, change_type="revised"))
        cx.execute(text(_UPSERT_REV), recs)
        if vin:
            cx.execute(text(_INSERT_VIN), vin)
    return len(vin)


def upsert_forecast(conn, rows, forecast_at=None):
    """예측 저장. rows: dict 리스트
    (company_id, model, basis_year, basis_month, target_year, target_month,
     predicted, lower_95, upper_95[, engine])
    """
    if not rows:
        return 0
    ts = forecast_at or _now()
    recs = []
    for r in rows:
        by, bm = int(r["basis_year"]), int(r["basis_month"])
        ty, tm = int(r["target_year"]), int(r["target_month"])
        recs.append({
            "ticker": str(r["company_id"]).strip(),
            "model": r["model"],
            "basis_period_end": _period_end(by, bm),
            "target_period_end": _period_end(ty, tm),
            "horizon": (ty - by) * 12 + (tm - bm),
            "value": r.get("predicted"),
            "lower_95": r.get("lower_95"),
            "upper_95": r.get("upper_95"),
            "engine": r.get("engine"),
            "ts": ts,
        })
    with conn.begin() as cx:
        cx.execute(text(_UPSERT_FC), recs)
    return len(recs)


def load_revenue_series(conn, company_id):
    """특정 기업의 월 매출을 (year, month, revenue) 오름차순으로 반환."""
    q = text(
        f"SELECT YEAR(period_end), MONTH(period_end), revenue FROM {T_REV} "
        f"WHERE ticker = :t AND revenue IS NOT NULL ORDER BY period_end"
    )
    with conn.connect() as cx:
        return [tuple(r) for r in cx.execute(q, {"t": str(company_id)})]


def load_forecasts(conn, company_id, basis=None, model=None):
    """예측 이력 조회. basis=(year, month), model('sarima'|'theta'|'ets'|'ensemble') 필터 가능.
    반환 열: basis_year, basis_month, target_year, target_month, predicted, lower_95, upper_95, model
    """
    q = (f"SELECT YEAR(basis_period_end), MONTH(basis_period_end), "
         f"YEAR(target_period_end), MONTH(target_period_end), "
         f"value, lower_95, upper_95, model FROM {T_FC} WHERE ticker = :t")
    args = {"t": str(company_id)}
    if basis:
        q += " AND basis_period_end = :b"
        args["b"] = _period_end(basis[0], basis[1])
    if model:
        q += " AND model = :m"
        args["m"] = model
    q += " ORDER BY basis_period_end, target_period_end"
    with conn.connect() as cx:
        return [tuple(r) for r in cx.execute(text(q), args)]


def latest_basis(conn, company_id):
    """가장 최근 실적의 (year, month). 없으면 None."""
    q = text(f"SELECT MAX(period_end) FROM {T_REV} "
             f"WHERE ticker = :t AND revenue IS NOT NULL")
    with conn.connect() as cx:
        pe = cx.execute(q, {"t": str(company_id)}).scalar()
    return (pe.year, pe.month) if pe else None


def _parse_legacy_ts(s):
    """구 SQLite의 UTC ISO 문자열 → KST naive datetime. 실패 시 None."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(KST).replace(tzinfo=None, microsecond=0)


def migrate_from_sqlite(conn, sqlite_path=None):
    """구 revenue.db(SQLite)의 revenue/forecast를 investar 표준 테이블로 이관.

    - SQLite 파일은 읽기만 한다 (수정/삭제 없음).
    - 원래 수집 시각(collected_at, created_at)을 KST로 바꿔 보존한다.
      주의: 구 collected_at은 '마지막 갱신 시각'이므로 first_collected_at은 근사치다.
    - 여러 번 실행해도 결과가 같다 (UPSERT).
    """
    import sqlite3
    from collections import defaultdict

    path = Path(sqlite_path) if sqlite_path else LEGACY_SQLITE_PATH
    if not path.exists():
        print(f"[migrate] SQLite 파일이 없습니다: {path}")
        return
    print(f"[migrate] 원본: {path}")
    sc = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in sc.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}

        # 실적
        n_rev = 0
        if "revenue" in tables:
            groups = defaultdict(list)
            for (cid, nm, y, m, rv, mom, yoy, src, cat) in sc.execute(
                    "SELECT company_id, company_name, year, month, revenue, "
                    "mom_pct, yoy_pct, source, collected_at FROM revenue"):
                groups[_parse_legacy_ts(cat)].append({
                    "company_id": cid, "company_name": nm, "year": y, "month": m,
                    "revenue": rv, "mom_pct": mom, "yoy_pct": yoy, "source": src})
            for ts in sorted(groups, key=lambda x: (x is None, x)):
                upsert_revenue(conn, groups[ts], collected_at=ts)
                n_rev += len(groups[ts])
        print(f"[migrate] 실적 {n_rev}행 처리")

        # 예측
        n_fc = 0
        if "forecast" in tables:
            cols = {r[1] for r in sc.execute("PRAGMA table_info(forecast)")}
            model_expr = "model" if "model" in cols else "'sarima'"
            groups = defaultdict(list)
            for (cid, md, by, bm, ty, tm, pr, lo, hi, cat) in sc.execute(
                    f"SELECT company_id, {model_expr}, basis_year, basis_month, "
                    f"target_year, target_month, predicted, lower_95, upper_95, "
                    f"created_at FROM forecast"):
                groups[_parse_legacy_ts(cat)].append({
                    "company_id": cid, "model": md, "basis_year": by,
                    "basis_month": bm, "target_year": ty, "target_month": tm,
                    "predicted": pr, "lower_95": lo, "upper_95": hi, "engine": None})
            for ts in sorted(groups, key=lambda x: (x is None, x)):
                upsert_forecast(conn, groups[ts], forecast_at=ts)
                n_fc += len(groups[ts])
        print(f"[migrate] 예측 {n_fc}행 처리")
    finally:
        sc.close()

    # 검증: 건수 비교
    with conn.connect() as cx:
        db_rev = cx.execute(text(f"SELECT COUNT(*) FROM {T_REV}")).scalar()
        db_fc = cx.execute(text(f"SELECT COUNT(*) FROM {T_FC}")).scalar()
    print(f"[migrate] investar 현재 건수: {T_REV}={db_rev}, {T_FC}={db_fc}")
    print("[migrate] 완료. revenue.db는 그대로 두었습니다 (확인 후 보관/삭제는 직접 결정).")


# ======================================================================
# === collector.py ===
# ======================================================================
"""대만 상장사 월별 매출 수집기.

데이터 소스
1) MOPS 월별 매출 집계 정적 페이지 (과거 이력 수집용)
   https://mops.twse.com.tw/nas/t21/sii/t21sc03_{민국연도}_{월}_0.html
   - 연도는 민국(서기-1911), 인코딩은 Big5
2) TWSE OpenAPI t187ap05_L (최신 월 JSON, 증분 수집용 보조 소스)
"""
import io
import time

import pandas as pd
import requests



def _decode(content: bytes) -> str:
    """MOPS 페이지 인코딩 자동 감지: big5 → utf-8 → cp950 순으로 시도.
    한자 마커가 정상적으로 보이는 디코딩을 채택한다."""
    for enc in ("big5", "utf-8", "cp950", "utf-8-sig"):
        try:
            text = content.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        if ("公司代號" in text) or ("營收" in text) or ("公司" in text):
            return text
    return content.decode("big5", errors="ignore")


def _find_col(columns, keyword):
    """평탄화된 컬럼명 중 keyword를 포함하는 첫 컬럼을 찾는다."""
    for c in columns:
        if keyword in c:
            return c
    return None


def _flatten_columns(df):
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = ["_".join(str(x) for x in tup if str(x) != "nan")
                      for tup in df.columns]
    else:
        df.columns = [str(c) for c in df.columns]
    return df


def _to_float(v):
    try:
        s = str(v).replace(",", "").replace("%", "").strip()
        if s in ("", "-", "nan", "None"):
            return None
        return float(s)
    except (ValueError, TypeError):
        return None


def _get_mops_html(year: int, month: int, market: str, kind: str):
    """MOPS 집계 페이지 HTML. 없으면 None. (mopsov → mops 순서로 시도)"""
    roc_year = year - 1911
    for tpl in MOPS_URL_TEMPLATES:
        url = tpl.format(market=market, roc_year=roc_year, month=month, kind=kind)
        try:
            r = requests.get(url, headers=REQUEST_HEADERS, timeout=30)
        except requests.RequestException as e:
            print(f"\n  [warn] 요청 실패 {url}: {e}")
            continue
        if r.status_code == 200 and len(r.content) > MOPS_MIN_BYTES.get(kind, 5000):
            return _decode(r.content)
        if kind == "0":
            # 원인을 알 수 있도록 상태를 출력 (404=페이지 없음, 403=차단 가능성)
            # 외국 법인(_1) 페이지는 시장·연월에 따라 원래 없을 수 있어 조용히 넘긴다
            print(f"\n  [info] HTTP {r.status_code}, {len(r.content)} bytes ← {url}")
    return None


def _parse_mops_html(html: str, year: int, month: int, market: str):
    """집계 페이지 HTML → dict 리스트. 파싱 실패 시 None."""
    try:
        tables = pd.read_html(io.StringIO(html))
    except ValueError:
        return None

    # 1차: 헤더 이름(公司代號/當月營收)으로 파싱
    rows = []
    for df in tables:
        df = _flatten_columns(df)
        code_col = _find_col(df.columns, "公司代號")
        rev_col = _find_col(df.columns, "當月營收")
        if not code_col or not rev_col:
            continue
        name_col = _find_col(df.columns, "公司名稱")
        mom_col = _find_col(df.columns, "上月比較增減")
        yoy_col = _find_col(df.columns, "去年同月增減")

        for _, row in df.iterrows():
            code = str(row[code_col]).strip()
            if not code.isdigit():  # 소계/합계 행 제거
                continue
            rev = _to_float(row[rev_col])
            rows.append({
                "company_id": code,
                "company_name": str(row[name_col]).strip() if name_col else None,
                "year": year,
                "month": month,
                "revenue": int(rev) if rev is not None else None,
                "mom_pct": _to_float(row[mom_col]) if mom_col else None,
                "yoy_pct": _to_float(row[yoy_col]) if yoy_col else None,
                "source": "mops",
                "market": market,
            })
    if rows:
        return rows

    # 2차 폴백: 헤더가 깨졌어도 표준 열 배치로 파싱
    # (0:公司代號, 1:公司名稱, 2:當月營收, 3:上月營收, 4:去年當月營收,
    #  5:上月比較增減%, 6:去年同月增減%, ...)
    for df in tables:
        if df.shape[1] < 7:
            continue
        col0 = df.iloc[:, 0].astype(str).str.strip()
        mask = col0.str.fullmatch(r"\d{4,6}")
        if not mask.any():
            continue
        sub = df[mask.values]
        for _, row in sub.iterrows():
            rev = _to_float(row.iloc[2])
            rows.append({
                "company_id": str(row.iloc[0]).strip(),
                "company_name": str(row.iloc[1]).strip(),
                "year": year,
                "month": month,
                "revenue": int(rev) if rev is not None else None,
                "mom_pct": _to_float(row.iloc[5]),
                "yoy_pct": _to_float(row.iloc[6]),
                "source": "mops",
                "market": market,
            })
    if rows:
        return rows

    cols = list(map(str, tables[0].columns))[:8] if tables else []
    print(f"\n  [parse] 표 {len(tables)}개 발견, 파싱 매칭 실패. "
          f"첫 표 컬럼 예시: {cols}")
    return None


def fetch_mops_month(year: int, month: int, market: str = MARKET,
                     kinds=MOPS_KINDS):
    """특정 (서기)연/월의 한 시장(sii/otc) 월 매출 표를 가져와 dict 리스트로 반환.

    kinds: 읽을 페이지 종류. "0"=국내 법인, "1"=외국 법인(KY). 기본은 둘 다.
    모든 페이지가 없으면(미발표 등) None 반환.
    """
    rows = []
    for i, kind in enumerate(kinds):
        if i:
            time.sleep(REQUEST_DELAY_SEC / 2)
        html = _get_mops_html(year, month, market, kind)
        if html is None:
            continue
        got = _parse_mops_html(html, year, month, market)
        if got:
            rows.extend(got)
    return rows or None


def _fetch_openapi_one(url: str, source: str, retries: int = 3):
    """단일 OpenAPI 엔드포인트에서 최신 월 매출(JSON)을 가져와 파싱. 실패 시 None.

    TPEx OpenAPI는 전송 중 연결이 끊기는(IncompleteRead) 경우가 있어
    최대 retries회 재시도하며, 2회차부터는 gzip 압축을 끄고(Accept-Encoding:
    identity) 연결을 매 요청마다 닫아(Connection: close) 안정성을 높인다.
    """
    data = None
    for attempt in range(1, retries + 1):
        headers = dict(REQUEST_HEADERS)
        if attempt > 1:
            headers["Accept-Encoding"] = "identity"
            headers["Connection"] = "close"
        try:
            r = requests.get(url, headers=headers, timeout=60)
            r.raise_for_status()
            data = r.json()
            break
        except (requests.RequestException, ValueError) as e:
            print(f"  [warn] OpenAPI 실패 ({source}, {attempt}/{retries}회차): {e}")
            if attempt < retries:
                time.sleep(2)
    if data is None:
        return None

    rows = []
    for item in data:
        # 필드명이 바뀔 수 있어 부분 일치로 방어적으로 탐색
        def pick(kw):
            for k, v in item.items():
                if kw in k:
                    return v
            return None

        code = str(pick("公司代號") or "").strip()
        ym = str(pick("資料年月") or "").strip()  # 예: '11506' (민국 115년 6월)
        if not code.isdigit() or len(ym) < 4:
            continue
        try:
            year = int(ym[:-2]) + 1911
            month = int(ym[-2:])
        except ValueError:
            continue
        rev = _to_float(pick("當月營收"))
        rows.append({
            "company_id": code,
            "company_name": str(pick("公司名稱") or "").strip() or None,
            "year": year,
            "month": month,
            "revenue": int(rev) if rev is not None else None,
            "mom_pct": _to_float(pick("上月比較增減")),
            "yoy_pct": _to_float(pick("去年同月增減")),
            "source": source,
            "market": "otc" if "tpex" in source else "sii",
        })
    return rows or None


def fetch_openapi_latest():
    """TWSE(상장) + TPEx(상궤) OpenAPI에서 최신 월 매출을 모두 가져온다.

    둘 중 하나만 성공해도 그 결과를 반환하고, 둘 다 실패하면 None.
    """
    rows = []
    for url, source in ((TWSE_OPENAPI_MONTHLY, "openapi"),
                        (TPEX_OPENAPI_MONTHLY, "openapi-tpex")):
        got = _fetch_openapi_one(url, source)
        if got:
            rows.extend(got)
    return rows or None


def _month_range(start, end):
    """('YYYY-MM','YYYY-MM') → [(y,m), ...]"""
    sy, sm = map(int, start.split("-"))
    ey, em = map(int, end.split("-"))
    out = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        out.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def collect_range(conn, start: str, end: str, companies=None):
    """기간 내 MOPS 페이지를 순회하며 대상 기업 매출을 DB에 저장."""
    from collections import Counter
    targets = set(companies or COMPANIES.keys())
    found = Counter()   # 기업별로 찾은 월 수
    n_pages = 0         # 데이터가 있었던 월 수

    for (y, m) in _month_range(start, end):
        print(f"[collect] {y}-{m:02d} ...", end=" ")
        rows = []
        for market in MARKETS:  # 상장(sii) + 상궤(otc) 모두 수집
            got = fetch_mops_month(y, m, market=market)
            if got:
                rows.extend(got)
            time.sleep(REQUEST_DELAY_SEC)
        if not rows:
            print("데이터 없음(미발표이거나 페이지 없음)")
        else:
            picked = [r for r in rows if r["company_id"] in targets]
            # 표시용 이름을 영문으로 통일
            for r in picked:
                r["company_name"] = COMPANIES.get(r["company_id"], r["company_name"])
            upsert_revenue(conn, picked)
            n_pages += 1
            found.update({r["company_id"] for r in picked})
            print(f"{len(picked)}개 기업 저장")

    # 수집 요약: 파싱 누락(KY 종목 등)이나 상장 전 기간을 바로 확인
    if n_pages:
        never = sorted(t for t in targets if found[t] == 0)
        partial = sorted((t for t in targets if 0 < found[t] < n_pages),
                         key=lambda t: found[t])
        print(f"\n[collect] 요약: 데이터가 있던 월 {n_pages}개, 대상 {len(targets)}개 기업")
        if never:
            print(f"  [!] 한 번도 찾지 못한 기업 {len(never)}개 "
                  f"(코드·상장시장·파싱 확인 필요):")
            for t in never:
                print(f"      {t} {COMPANIES.get(t, '')}")
        if partial:
            print(f"  [i] 일부 월만 찾은 기업 {len(partial)}개 "
                  f"(상장 시점 이후만 있는지 확인):")
            for t in partial:
                print(f"      {t} {COMPANIES.get(t, ''):<30} {found[t]}/{n_pages}개월")
        if not never and not partial:
            print("  모든 대상 기업을 모든 월에서 찾았습니다.")


def collect_latest(conn, companies=None):
    """OpenAPI로 최신 월 증분 수집 + MOPS 보충.

    1) TWSE(상장)·TPEx(상궤) OpenAPI를 각각 조회해 저장
    2) 실패한 시장은 지난달 MOPS 페이지(국내·외국)로 폴백
    3) OpenAPI가 성공했더라도, 대상 기업 중 최신 월이 빠진 기업이 있으면
       그 기업만 MOPS 페이지에서 보충 (예: OpenAPI 응답에 금융지주가 빠지는 경우)
    """
    from datetime import date
    targets = set(companies or COMPANIES.keys())
    saved = set()   # (company_id, year, month)

    def _save(rows, label, only=None):
        pool = only if only is not None else targets
        picked = [r for r in rows if r["company_id"] in pool]
        for r in picked:
            r["company_name"] = COMPANIES.get(r["company_id"], r["company_name"])
        if picked:
            upsert_revenue(conn, picked)
            saved.update((r["company_id"], r["year"], r["month"]) for r in picked)
            got = {(r['year'], r['month']) for r in picked}
            print(f"[collect-latest] {label}에서 {len(picked)}건 저장 "
                  f"(연월: {sorted(got)})")
        return len(picked)

    failed_markets = []
    for url, source, market in ((TWSE_OPENAPI_MONTHLY, "openapi", "sii"),
                                (TPEX_OPENAPI_MONTHLY, "openapi-tpex", "otc")):
        rows = _fetch_openapi_one(url, source)
        if rows:
            _save(rows, source)
        else:
            failed_markets.append(market)

    # 폴백: 실패한 시장만 지난달 MOPS 페이지 시도
    today = date.today()
    y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    for market in failed_markets:
        print(f"[collect-latest] {market} OpenAPI 실패 → MOPS {market} 폴백 ({y}-{m:02d})")
        rows = fetch_mops_month(y, m, market=market)
        if rows:
            _save(rows, f"mops-{market}")
        else:
            print(f"[collect-latest] MOPS {market} 폴백도 실패 (미발표이거나 페이지 없음)")
        time.sleep(REQUEST_DELAY_SEC)

    # 보충: 최신 월이 빠진 대상 기업만 MOPS에서 다시 찾기
    if not saved:
        return
    ly, lm = max((yy, mm) for (_, yy, mm) in saved)
    have = {c for (c, yy, mm) in saved if (yy, mm) == (ly, lm)}
    missing = targets - have
    if not missing:
        print(f"[collect-latest] 대상 {len(targets)}개 기업 모두 {ly}-{lm:02d} 확보")
        return
    print(f"[collect-latest] {ly}-{lm:02d} 누락 {len(missing)}개 기업 → MOPS 페이지로 보충 시도")
    for market in MARKETS:
        rows = fetch_mops_month(ly, lm, market=market)
        if rows:
            _save(rows, f"mops-{market}(보충)", only=missing)
        time.sleep(REQUEST_DELAY_SEC)
    still = sorted(c for c in missing if (c, ly, lm) not in saved)
    if still:
        print(f"[collect-latest] 아직 {ly}-{lm:02d} 미공시(또는 미발견) {len(still)}개: "
              + ", ".join(f"{c} {COMPANIES.get(c, '')}" for c in still))
        print("  → 공시가 늦는 기업일 수 있습니다. 며칠 뒤 [8] 이력 점검에서 다시 보충하세요.")


# ======================================================================
# === forecaster.py ===
# ======================================================================
"""월 매출 예측: SARIMA / Theta / ETS / Ensemble.

예측 엔진 우선순위
1) 사용자 모듈: DATA 폴더의 universal_ts_forecast_function
   (forecast_sarima / forecast_ets / forecast_theta, try_transforms=True)
   → Korea_revenue_forecast_v2 노트북과 동일한 방식. 월 데이터이므로 계절주기 12 사용.
2) 내장 엔진: statsmodels (사용자 모듈이 없거나 개별 모델 실패 시 폴백)

Ensemble은 세 모델 예측치의 단순 평균 (노트북과 동일).
"""
import warnings

import numpy as np
import pandas as pd


MODELS = ("sarima", "theta", "ets", "ensemble")
SEASONAL_M = 12  # 월 데이터 계절 주기

# ---------------- 사용자 예측 모듈 로딩 (1회) ----------------
_USER_FNS = None


def _load_user_module():
    """DATA 폴더의 universal_ts_forecast_function을 시도 로드."""
    global _USER_FNS
    if _USER_FNS is not None:
        return _USER_FNS
    _USER_FNS = {}
    try:
        setup_universal_paths(quiet=True)
        try:
            _cfg = _load_investar_config()
        except Exception:
            _cfg = None
        # DATA 모듈이 내부에서 `import config`를 해도 investar config를 받도록 일시 교체
        with _config_alias(_cfg):
            from universal_ts_forecast_function import (forecast_ets,
                                                        forecast_sarima,
                                                        forecast_theta)
        _USER_FNS = {"sarima": forecast_sarima, "ets": forecast_ets,
                     "theta": forecast_theta}
        print("[forecast] 예측 엔진: DATA/universal_ts_forecast_function (사용자 모듈)")
    except Exception as e:
        print(f"[forecast] 사용자 모듈 로드 실패({type(e).__name__}: {e}) "
              f"→ 내장 statsmodels 엔진 사용")
    return _USER_FNS


# ---------------- 사용자 모듈 래퍼 ----------------
_KEYS_LOGGED = set()  # 사용자 모듈 반환 키 진단 출력(모델별 1회)


def _as_array(v, horizon):
    """list/ndarray/Series/DataFrame(1열) → float ndarray(길이 horizon). 실패 시 None."""
    try:
        if isinstance(v, pd.DataFrame):
            v = v.iloc[:, 0]
        a = np.asarray(v, dtype=float).ravel()[:horizon]
        return a if a.size == horizon else None
    except (TypeError, ValueError):
        return None


def _find_interval(res, horizon):
    """사용자 모듈 반환값에서 (lo, hi)를 찾는다. 못 찾으면 (None, None)."""
    if not isinstance(res, dict):
        return None, None
    # 1) 알려진 키 쌍
    for lk, hk in (("lower", "upper"), ("lower_95", "upper_95"), ("lo", "hi"),
                   ("pi_lower", "pi_upper"), ("ci_lower", "ci_upper"),
                   ("lower_ci", "upper_ci"), ("yhat_lower", "yhat_upper"),
                   ("lower_bound", "upper_bound"), ("forecast_lower", "forecast_upper")):
        if res.get(lk) is not None and res.get(hk) is not None:
            lo, hi = _as_array(res[lk], horizon), _as_array(res[hk], horizon)
            if lo is not None and hi is not None:
                return lo, hi
    # 2) 이름 패턴: 'low'와 'up'을 각각 포함하는 키 (95 우선)
    keys = [k for k in res if isinstance(k, str)]
    lows = sorted([k for k in keys if "low" in k.lower()], key=lambda k: "95" not in k)
    ups = sorted([k for k in keys if "up" in k.lower()], key=lambda k: "95" not in k)
    if lows and ups:
        lo, hi = _as_array(res[lows[0]], horizon), _as_array(res[ups[0]], horizon)
        if lo is not None and hi is not None:
            return lo, hi
    # 3) conf_int / ci / pred_int: (horizon x 2) 배열·DataFrame
    for ck in ("conf_int", "ci", "pred_int", "prediction_interval", "interval"):
        ci = res.get(ck)
        if ci is None:
            continue
        try:
            ci = pd.DataFrame(ci)
            if ci.shape[1] >= 2 and len(ci) >= horizon:
                return (ci.iloc[:horizon, 0].to_numpy(dtype=float),
                        ci.iloc[:horizon, 1].to_numpy(dtype=float))
        except (TypeError, ValueError):
            continue
    return None, None


def _user_fit(kind, fn, series, horizon):
    """사용자 함수 호출. series는 PeriodIndex(M) Series (노트북과 동일 패턴).
    반환: (mean, lo, hi) — 구간을 못 찾으면 lo/hi는 NaN 배열."""
    kwargs = dict(y=series, forecast_horizon=horizon, try_transforms=True)
    if kind == "sarima":
        kwargs["seasonal_period"] = SEASONAL_M
    else:
        kwargs["m"] = SEASONAL_M
    res = fn(**kwargs)

    if kind not in _KEYS_LOGGED:
        _KEYS_LOGGED.add(kind)
        keys = list(res.keys()) if isinstance(res, dict) else type(res).__name__
        print(f"[forecast] 사용자 모듈 {kind} 반환 키: {keys}")

    mean = np.asarray(res.get("forecast"), dtype=float)[:horizon]
    lo, hi = _find_interval(res, horizon)
    if lo is None:
        lo = hi = np.full(horizon, np.nan)
    return mean, lo, hi


def _borrow_interval(mean, b_mean, b_lo, b_hi):
    """내장 엔진 구간의 '상대 폭'을 사용자 예측값에 씌운다.
    양수면 비율(하한/예측, 상한/예측), 아니면 차이(하한-예측, 상한-예측)로 이동."""
    mean, b_mean = np.asarray(mean, float), np.asarray(b_mean, float)
    b_lo, b_hi = np.asarray(b_lo, float), np.asarray(b_hi, float)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio_ok = (b_mean > 0) & (mean > 0)
        lo = np.where(ratio_ok, mean * (b_lo / b_mean), mean + (b_lo - b_mean))
        hi = np.where(ratio_ok, mean * (b_hi / b_mean), mean + (b_hi - b_mean))
    return lo, hi


# ---------------- 내장(statsmodels) 엔진 ----------------
def _builtin_sarima(y, horizon):
    from statsmodels.tsa.statespace.sarimax import SARIMAX
    model = SARIMAX(y, order=SARIMA_ORDER, seasonal_order=SARIMA_SEASONAL_ORDER,
                    enforce_stationarity=False, enforce_invertibility=False)
    res = model.fit(disp=False)
    fc = res.get_forecast(steps=horizon)
    ci = fc.conf_int(alpha=0.05)
    return (fc.predicted_mean.to_numpy(), ci.iloc[:, 0].to_numpy(),
            ci.iloc[:, 1].to_numpy())


def _builtin_ets(y, horizon):
    from statsmodels.tsa.exponential_smoothing.ets import ETSModel
    model = ETSModel(y, error="add", trend="add", seasonal="add",
                     seasonal_periods=SEASONAL_M)
    res = model.fit(disp=False)
    pred = res.get_prediction(start=len(y), end=len(y) + horizon - 1)
    sf = pred.summary_frame(alpha=0.05)
    return (sf["mean"].to_numpy(), sf["pi_lower"].to_numpy(),
            sf["pi_upper"].to_numpy())


def _builtin_theta(y, horizon):
    from statsmodels.tsa.forecasting.theta import ThetaModel
    method = "multiplicative" if (y > 0).all() else "additive"
    model = ThetaModel(y, period=SEASONAL_M, method=method)
    res = model.fit()
    mean = res.forecast(horizon)
    pi = res.prediction_intervals(horizon, alpha=0.05)
    return (mean.to_numpy(), pi.iloc[:, 0].to_numpy(), pi.iloc[:, 1].to_numpy())


_BUILTIN = {"sarima": _builtin_sarima, "ets": _builtin_ets,
            "theta": _builtin_theta}


def _builtin_fit(kind, vals, horizon):
    """내장 엔진: 전부 양수면 로그 변환, 0 이하 포함이면 원 스케일."""
    use_log = bool((vals > 0).all())
    y = np.log(vals) if use_log else vals
    mean, lo, hi = _BUILTIN[kind](y, horizon)
    if use_log:
        mean, lo, hi = np.exp(mean), np.exp(lo), np.exp(hi)
    return mean, lo, hi


# ---------------- 메인 파이프라인 ----------------
def _series_to_frame(rows):
    df = pd.DataFrame(rows, columns=["year", "month", "revenue"])
    df["date"] = pd.to_datetime(dict(year=df.year, month=df.month, day=1))
    df = df.set_index("date").asfreq("MS")
    return df


def forecast_company(conn, company_id: str, horizon: int = 6):
    """SARIMA/Theta/ETS/Ensemble 예측 후 모두 DB 저장."""
    rows = load_revenue_series(conn, company_id)
    if len(rows) < MIN_OBS_FOR_FORECAST:
        print(f"[forecast] {company_id}: 관측치 {len(rows)}개 "
              f"(최소 {MIN_OBS_FOR_FORECAST}개 필요) → 건너뜀")
        return None

    df = _series_to_frame(rows)
    vals = df["revenue"].astype(float).interpolate(limit_direction="both")
    # 사용자 모듈용: 노트북과 동일하게 PeriodIndex Series로 전달
    per_series = pd.Series(vals.to_numpy(),
                           index=pd.PeriodIndex(vals.index, freq="M"))

    user_fns = _load_user_module()
    future_idx = pd.date_range(vals.index[-1] + pd.offsets.MonthBegin(1),
                               periods=horizon, freq="MS")
    basis_year, basis_month = int(rows[-1][0]), int(rows[-1][1])

    results, engines = {}, {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for name in ("sarima", "theta", "ets"):
            # 1순위: 사용자 모듈
            if name in user_fns:
                try:
                    mean, lo, hi = _user_fit(name, user_fns[name],
                                             per_series, horizon)
                    engines[name] = "user"
                    if np.all(np.isnan(lo)) or np.all(np.isnan(hi)):
                        # 사용자 모듈이 구간을 주지 않음 → 내장 엔진 구간의 상대 폭을 빌림
                        try:
                            b_mean, b_lo, b_hi = _builtin_fit(name, vals, horizon)
                            lo, hi = _borrow_interval(mean, b_mean, b_lo, b_hi)
                            engines[name] = "user+ci"
                        except Exception as e:
                            print(f"[forecast] {company_id} {name} 구간 보완 실패({e}) "
                                  f"→ 구간 없이 저장")
                    results[name] = (mean, lo, hi)
                    continue
                except Exception as e:
                    print(f"[forecast] {company_id} {name} 사용자 모듈 실패({e}) "
                          f"→ 내장 엔진 폴백")
            # 2순위: 내장 엔진
            try:
                results[name] = _builtin_fit(name, vals, horizon)
                engines[name] = "builtin"
            except Exception as e:
                print(f"[forecast] {company_id} {name} 실패: {e}")

    if not results:
        return None

    # Ensemble = 세 모델 예측의 단순 평균 (노트북과 동일)
    def _nmean(arrs):
        stack = np.vstack(arrs)
        out = np.full(stack.shape[1], np.nan)
        valid = ~np.all(np.isnan(stack), axis=0)
        if valid.any():
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                out[valid] = np.nanmean(stack[:, valid], axis=0)
        return out

    means = _nmean([r[0] for r in results.values()])
    los = _nmean([r[1] for r in results.values()])
    his = _nmean([r[2] for r in results.values()])
    results["ensemble"] = (means, los, his)
    engines["ensemble"] = "mean"
    if np.all(np.isnan(los)):
        print(f"[forecast] {company_id}: 경고 — 예측구간이 비어 있습니다 (lower_95/upper_95 NULL)")

    out = []
    for model_name, (mean, lo, hi) in results.items():
        for i, ts in enumerate(future_idx):
            def _v(a):
                x = float(a[i])
                return None if np.isnan(x) else x
            out.append({
                "company_id": company_id,
                "model": model_name,
                "basis_year": basis_year,
                "basis_month": basis_month,
                "target_year": int(ts.year),
                "target_month": int(ts.month),
                "predicted": _v(mean),
                "lower_95": _v(lo),
                "upper_95": _v(hi),
                "engine": engines.get(model_name),
            })
    upsert_forecast(conn, out)
    name = COMPANIES.get(company_id, company_id)
    tag = ", ".join(f"{m}:{engines[m]}" for m in MODELS if m in results)
    print(f"[forecast] {name}({company_id}): basis={basis_year}-{basis_month:02d}, "
          f"{horizon}개월 저장 [{tag}]")
    return out


def forecast_all(conn, horizon: int = 6, companies=None):
    for cid in (companies or COMPANIES.keys()):
        try:
            forecast_company(conn, cid, horizon)
        except Exception as e:
            print(f"[forecast] {cid} 실패: {e}")


# ======================================================================
# === visualizer.py ===
# ======================================================================
"""시계열 시각화 (모델 선택 지원).

기업별로 세 종류의 차트를 PNG로 저장한다.
1) {code}_forecast_{model}.png : 실적 + 선택 모델의 최신 예측(95% CI)
2) {code}_history_{model}.png  : 선택 모델의 과거 basis별 예측 vs 실적
3) {code}_models.png           : 4개 모델의 최신 예측 비교
기본 모델은 'ensemble'.
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


MODEL_COLORS = {"sarima": "#d62728", "theta": "#2ca02c",
                "ets": "#9467bd", "ensemble": "#ff7f0e"}
FC_COLS = ["by", "bm", "ty", "tm", "pred", "lo", "hi", "model"]


def _actual_frame(conn, company_id):
    rows = load_revenue_series(conn, company_id)
    df = pd.DataFrame(rows, columns=["year", "month", "revenue"])
    if df.empty:
        return df
    df["date"] = pd.to_datetime(dict(year=df.year, month=df.month, day=1))
    df["revenue_b"] = df["revenue"] / 1e6  # NTD 천 → NTD 십억(billion)
    return df


def _fc_frame(fc):
    f = pd.DataFrame(fc, columns=FC_COLS)
    if f.empty:
        return f
    f["date"] = pd.to_datetime(dict(year=f.ty, month=f.tm, day=1))
    for c in ("pred", "lo", "hi"):
        f[c] = pd.to_numeric(f[c], errors="coerce") / 1e6  # CI 없으면 NaN
    return f


def plot_latest_forecast(conn, company_id, model="ensemble"):
    df = _actual_frame(conn, company_id)
    if df.empty:
        return None
    basis = latest_basis(conn, company_id)
    f = _fc_frame(load_forecasts(conn, company_id, basis=basis, model=model))

    name = COMPANIES.get(company_id, company_id)
    color = MODEL_COLORS.get(model, "#d62728")
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(df["date"], df["revenue_b"], label="Actual", color="#1f77b4", lw=1.6)

    if not f.empty:
        last = df.iloc[-1]
        ax.plot([last["date"], *f["date"]], [last["revenue_b"], *f["pred"]],
                label=f"Forecast ({model})", color=color, lw=1.6, ls="--",
                marker="o", ms=4)
        if f["lo"].notna().any() and f["hi"].notna().any():
            ax.fill_between(f["date"], f["lo"], f["hi"], color=color, alpha=0.15,
                            label="95% CI")

    ax.set_title(f"{name} ({company_id}) Monthly Revenue & {model.upper()} Forecast")
    ax.set_ylabel("Revenue (NTD billion)")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.autofmt_xdate()
    OUTPUT_DIR.mkdir(exist_ok=True)
    path = OUTPUT_DIR / f"{company_id}_forecast_{model}.png"
    fig.savefig(path, dpi=130, bbox_inches="tight")
    plt.close(fig)
    return path


def plot_forecast_history(conn, company_id, model="ensemble"):
    """선택 모델의 과거 basis별 예측을 실적 위에 겹쳐 예측 정확도 추적."""
    df = _actual_frame(conn, company_id)
    f = _fc_frame(load_forecasts(conn, company_id, model=model))
    if df.empty or f.empty:
        return None

    name = COMPANIES.get(company_id, company_id)
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(df["date"], df["revenue_b"], label="Actual", color="#1f77b4",
            lw=2, zorder=5)

    cmap = plt.get_cmap("autumn")
    bases = sorted(f.groupby(["by", "bm"]).groups.keys())
    for i, (by, bm) in enumerate(bases):
        g = f[(f.by == by) & (f.bm == bm)].sort_values("date")
        c = cmap(i / max(len(bases) - 1, 1) * 0.8)
        ax.plot(g["date"], g["pred"], ls="--", lw=1.1, marker=".", ms=5,
                color=c, alpha=0.85, label=f"@ {by}-{bm:02d}")

    ax.set_title(f"{name} ({company_id}) {model.upper()} Forecast History vs Actual")
    ax.set_ylabel("Revenue (NTD billion)")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8, ncol=2)
    fig.autofmt_xdate()
    OUTPUT_DIR.mkdir(exist_ok=True)
    path = OUTPUT_DIR / f"{company_id}_history_{model}.png"
    fig.savefig(path, dpi=130, bbox_inches="tight")
    plt.close(fig)
    return path


def plot_model_comparison(conn, company_id):
    """4개 모델의 최신 예측을 한 차트에서 비교."""
    df = _actual_frame(conn, company_id)
    if df.empty:
        return None
    basis = latest_basis(conn, company_id)
    f = _fc_frame(load_forecasts(conn, company_id, basis=basis))
    if f.empty:
        return None

    name = COMPANIES.get(company_id, company_id)
    fig, ax = plt.subplots(figsize=(11, 5))
    tail = df.tail(24)  # 최근 2년 실적 + 예측 비교가 잘 보이도록
    ax.plot(tail["date"], tail["revenue_b"], label="Actual", color="#1f77b4", lw=2)

    last = df.iloc[-1]
    for m, color in MODEL_COLORS.items():
        g = f[f.model == m].sort_values("date")
        if g.empty:
            continue
        lw = 2.2 if m == "ensemble" else 1.2
        ax.plot([last["date"], *g["date"]], [last["revenue_b"], *g["pred"]],
                ls="--", lw=lw, marker="o", ms=4, color=color, label=m)

    ax.set_title(f"{name} ({company_id}) Forecast Model Comparison")
    ax.set_ylabel("Revenue (NTD billion)")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.autofmt_xdate()
    OUTPUT_DIR.mkdir(exist_ok=True)
    path = OUTPUT_DIR / f"{company_id}_models.png"
    fig.savefig(path, dpi=130, bbox_inches="tight")
    plt.close(fig)
    return path


def plot_all(conn, companies=None, model="ensemble"):
    paths = []
    for cid in (companies or COMPANIES.keys()):
        for p in (plot_latest_forecast(conn, cid, model),
                  plot_forecast_history(conn, cid, model),
                  plot_model_comparison(conn, cid)):
            if p:
                paths.append(p)
                print(f"[plot] {p}")
    return paths


# ======================================================================
# === history check (V9) ===
# ======================================================================
def _ym_index(d):
    return d.year * 12 + d.month - 1


def _ym_str(idx):
    return f"{idx // 12}-{idx % 12 + 1:02d}"


def _ym_parse(s):
    y, m = map(int, s.split("-"))
    return y * 12 + m - 1


def check_history(conn, start="2019-01", companies=None):
    """기업별 수집 이력 점검.

    반환: 보충 수집이 필요한 기업 {ticker: 수집 시작 'YYYY-MM'}

    판정
      미수집    : DB에 한 건도 없음                         → start부터 수집
      이력 부족 : 최초 월이 기준 시작월보다 늦음            → start부터 수집
                  (LISTING_START에 등록된 종목은 그 월 기준)
      공백      : 최초~최근 월 사이에 빠진 달               → 가장 이른 빈 달부터 수집
      지연      : 최근 월이 전체 최신 월보다 이름           → 최근 월 다음 달부터 수집
      예측 불가 : 관측 개월 수 < MIN_OBS_FOR_FORECAST       → 표시만
    """
    targets = list(companies or COMPANIES.keys())
    q = text(f"SELECT ticker, period_end FROM {T_REV} WHERE revenue IS NOT NULL")
    months = {}
    with conn.connect() as cx:
        for t, pe in cx.execute(q):
            months.setdefault(str(t), set()).add(_ym_index(pe))
    if not months:
        print("[check] DB에 실적이 없습니다. 먼저 [2] 과거 데이터 수집을 실행하세요.")
        return {t: start for t in targets}

    start_idx = _ym_parse(start)
    latest_idx = max(max(s) for s in months.values())

    rows, todo = [], {}

    def _need(t, idx):
        todo[t] = min(todo.get(t, idx), idx)

    for t in targets:
        nm = COMPANIES.get(t, "")
        if t not in months:
            rows.append((t, nm, "-", "-", 0, "미수집"))
            _need(t, start_idx)
            continue
        have = months[t]
        a, b, n = min(have), max(have), len(have)
        expect_from = start_idx
        listed = LISTING_START.get(t)
        if listed:
            expect_from = max(start_idx, _ym_parse(listed))
        flags = []
        if a > expect_from:
            flags.append("이력 부족")
            _need(t, expect_from)
        gaps = [i for i in range(a, b + 1) if i not in have]
        if gaps:
            flags.append(f"공백 {len(gaps)}개월({_ym_str(gaps[0])}~)")
            _need(t, gaps[0])
        if b < latest_idx:
            flags.append(f"지연 {latest_idx - b}개월")
            _need(t, b + 1)
        if n < MIN_OBS_FOR_FORECAST:
            flags.append("예측 불가")
        if flags:
            st = ", ".join(flags)
        else:
            st = f"정상(상장 후 {listed}~)" if listed and a > start_idx else "정상"
        rows.append((t, nm, _ym_str(a), _ym_str(b), n, st))

    print(f"\n[check] 기준 시작월 {start} · 전체 최신월 {_ym_str(latest_idx)} · "
          f"예측 최소 관측 {MIN_OBS_FOR_FORECAST}개월")
    print(f"{'코드':<6} {'기업':<30} {'최초':<8} {'최근':<8} {'개월':>4}  상태")
    print("-" * 78)
    for t, nm, a, b, n, st in sorted(rows, key=lambda r: (r[5].startswith("정상"), r[0])):
        ky = "  (KY)" if nm.endswith("-KY") and not st.startswith("정상") else ""
        print(f"{t:<6} {nm[:30]:<30} {a:<8} {b:<8} {n:>4}  {st}{ky}")
    n_ok = sum(1 for r in rows if r[5].startswith("정상"))
    print("-" * 78)
    print(f"정상 {n_ok}개 / 점검 필요 {len(rows) - n_ok}개 / 보충 수집 대상 {len(todo)}개")
    if todo:
        print("  보충 수집 계획: " + ", ".join(
            f"{t}({_ym_str(i)}~)" for t, i in sorted(todo.items(), key=lambda x: x[1])))
        print("  ※ 이력 부족은 상장 시점이 늦은 경우일 수 있습니다. 보충 후에도 그대로면 "
              "상장일을 확인해 LISTING_START에 등록하세요.")
    return {t: _ym_str(i) for t, i in todo.items()}


def backfill_todo(conn, todo):
    """check_history가 돌려준 {ticker: 시작월}을 한 번의 과거 수집으로 보충.

    MOPS 페이지는 한 장에 전 종목이 있으므로, 가장 이른 시작월부터 한 번만 순회하고
    대상 기업만 저장한다.
    """
    if not todo:
        print("[check] 보충 수집이 필요한 기업이 없습니다.")
        return
    t = date.today()
    y, mo = (t.year, t.month - 1) if t.month > 1 else (t.year - 1, 12)
    start = min(todo.values(), key=_ym_parse)
    n_months = _ym_parse(f"{y}-{mo:02d}") - _ym_parse(start) + 1
    est = n_months * len(MARKETS) * len(MOPS_KINDS) * (REQUEST_DELAY_SEC + 1) / 60
    print(f"[check] {len(todo)}개 기업 보충 수집: {start} ~ {y}-{mo:02d} "
          f"({n_months}개월, 예상 약 {est:.0f}분)")
    collect_range(conn, start, f"{y}-{mo:02d}", companies=list(todo))


# ======================================================================
# === main.py ===
# ======================================================================
"""CLI 진입점.

사용 예
  python main.py collect --start 2019-01 --end 2026-06   # 과거 이력 일괄 수집
  python main.py latest                                  # 최신 월 증분 수집(OpenAPI→MOPS 폴백)
  python main.py forecast --horizon 6                    # SARIMA 예측 후 DB 저장
  python main.py plot                                    # 차트 PNG 생성 (output/)
  python main.py run --horizon 6                         # latest → forecast → plot 한번에
  python main.py migrate [--sqlite PATH]                 # 구 revenue.db → investar 이관 (최초 1회)
  python main.py check [--start 2019-01] [--fix]         # 이력 점검 (--fix: 부족·지연 기업 보충 수집)
"""
import argparse
from datetime import date



def interactive():
    """인자 없이(더블클릭 등) 실행됐을 때의 대화형 메뉴."""
    from pathlib import Path
    here = Path(__file__).resolve().parent
    print("=" * 60)
    print(" 대만 대표기업 월 매출 수집·예측·시각화 (V11)")
    print(f" 실행 위치 : {here}")
    print(f" DB        : MariaDB investar ({T_REV}, {T_FC})")
    print(f" 차트      : {OUTPUT_DIR}")
    print("=" * 60)
    conn = get_conn()
    print(f"대상 기업: {', '.join(f'{v}({k})' for k, v in COMPANIES.items())}")

    while True:
        print("""
[1] 접속 진단 (debug)
[2] 과거 데이터 수집 (collect)
[3] 최신 월 수집 (latest)
[4] 예측 (forecast)
[5] 시각화 (plot)
[6] 전체 실행: 최신수집→예측→시각화 (run)
[7] 구 revenue.db → investar 이관 (최초 1회)
[8] 이력 점검 (부족·지연 기업 보충 수집)
[0] 종료""")
        choice = input("번호 선택 > ").strip()
        try:
            if choice == "1":
                _debug(conn, None)
            elif choice == "2":
                start = input("시작 연월 (예: 2019-01) > ").strip() or "2019-01"
                from datetime import date as _d
                t = _d.today()
                y, mo = (t.year, t.month - 1) if t.month > 1 else (t.year - 1, 12)
                collect_range(conn, start, f"{y}-{mo:02d}")
            elif choice == "3":
                collect_latest(conn)
            elif choice == "4":
                h = input("예측 개월 수 (기본 6) > ").strip()
                forecast_all(conn, horizon=int(h) if h else 6)
            elif choice == "5":
                mm = input("모델 선택 1)sarima 2)theta 3)ets 4)ensemble 5)전체 (기본 4) > ").strip()
                model = {"1": "sarima", "2": "theta", "3": "ets",
                         "4": "ensemble", "5": "all"}.get(mm, "ensemble")
                if model == "all":
                    for md in ("sarima", "theta", "ets", "ensemble"):
                        plot_all(conn, model=md)
                else:
                    plot_all(conn, model=model)
            elif choice == "6":
                collect_latest(conn)
                forecast_all(conn, horizon=6)
                plot_all(conn)
            elif choice == "7":
                pth = input(f"revenue.db 경로 (Enter = {LEGACY_SQLITE_PATH}) > ").strip().strip('"')
                migrate_from_sqlite(conn, pth or None)
            elif choice == "8":
                st = input("기준 시작 연월 (Enter = 2019-01) > ").strip() or "2019-01"
                todo = check_history(conn, start=st)
                if todo:
                    yn = input(f"보충 수집 대상 {len(todo)}개 기업을 "
                               f"지금 수집할까요? (y/N) > ").strip().lower()
                    if yn == "y":
                        backfill_todo(conn, todo)
                        check_history(conn, start=st)
            elif choice == "0":
                break
            else:
                print("0~8 중에서 선택하세요.")
        except Exception as e:
            print(f"\n[오류] {e}\n")
    conn.dispose()
    input("\nEnter를 누르면 창이 닫힙니다...")


def _debug(conn, ym):
    import requests
    if ym is None:
        t = date.today()
        y, mo = (t.year, t.month - 1) if t.month > 1 else (t.year - 1, 12)
        ym = f"{y}-{mo:02d}"
    y, mo = map(int, ym.split("-"))
    roc = y - 1911
    print(f"진단 대상: {ym} (민국 {roc}년 {mo}월)\n")
    for market in MARKETS:
        for kind in MOPS_KINDS:
            for tpl in MOPS_URL_TEMPLATES:
                url = tpl.format(market=market, roc_year=roc, month=mo, kind=kind)
                try:
                    r = requests.get(url, headers=REQUEST_HEADERS, timeout=30)
                    head = r.content[:200].decode("big5", "ignore").replace("\n", " ")
                    print(f"[{r.status_code}] {len(r.content):>8} bytes  "
                          f"[{market}·{MOPS_KIND_LABEL[kind]}] {url}")
                    print(f"        본문 앞부분: {head[:120]}\n")
                except Exception as e:
                    print(f"[예외] {url}\n        {e}\n")
    for url in (TWSE_OPENAPI_MONTHLY, TPEX_OPENAPI_MONTHLY):
        try:
            r = requests.get(url, headers=REQUEST_HEADERS, timeout=30)
            print(f"[{r.status_code}] {len(r.content):>8} bytes  {url}\n")
        except Exception as e:
            print(f"[예외] {url}\n        {e}\n")


def main():
    import sys
    if len(sys.argv) == 1:      # 인자 없이 실행(더블클릭 포함) → 대화형 메뉴
        interactive()
        return

    p = argparse.ArgumentParser(description="대만 대표기업 월 매출 수집/예측/시각화")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="MOPS에서 기간 일괄 수집")
    c.add_argument("--start", required=True, help="YYYY-MM")
    c.add_argument("--end", default=None, help="YYYY-MM (기본: 지난달)")

    sub.add_parser("latest", help="최신 월 증분 수집")

    f = sub.add_parser("forecast", help="SARIMA 예측")
    f.add_argument("--horizon", type=int, default=6, help="예측 개월 수")

    pl = sub.add_parser("plot", help="시각화 PNG 생성")
    pl.add_argument("--model", default="ensemble",
                    choices=["sarima", "theta", "ets", "ensemble", "all"],
                    help="시각화할 예측 모델 (기본: ensemble)")

    r = sub.add_parser("run", help="latest → forecast → plot")
    r.add_argument("--horizon", type=int, default=6)

    d = sub.add_parser("debug", help="특정 월 요청 상태 진단")
    d.add_argument("--ym", default=None, help="YYYY-MM (기본: 지난달)")

    ck = sub.add_parser("check", help="기업별 수집 이력 점검")
    ck.add_argument("--start", default="2019-01", help="기준 시작 YYYY-MM")
    ck.add_argument("--fix", action="store_true", help="부족·지연 기업 보충 수집까지 실행")

    mg = sub.add_parser("migrate", help="구 revenue.db(SQLite) → investar 이관")
    mg.add_argument("--sqlite", default=None, help="revenue.db 경로 (기본: 이 파일 폴더)")

    args = p.parse_args()
    conn = get_conn()
    print(f"대상 기업: {', '.join(f'{v}({k})' for k, v in COMPANIES.items())}\n")

    if args.cmd == "collect":
        end = args.end
        if end is None:
            t = date.today()
            y, m = (t.year, t.month - 1) if t.month > 1 else (t.year - 1, 12)
            end = f"{y}-{m:02d}"
        collect_range(conn, args.start, end)

    elif args.cmd == "latest":
        collect_latest(conn)

    elif args.cmd == "forecast":
        forecast_all(conn, horizon=args.horizon)

    elif args.cmd == "plot":
        if args.model == "all":
            for md in ("sarima", "theta", "ets", "ensemble"):
                plot_all(conn, model=md)
        else:
            plot_all(conn, model=args.model)

    elif args.cmd == "run":
        collect_latest(conn)
        forecast_all(conn, horizon=args.horizon)
        plot_all(conn)

    elif args.cmd == "debug":
        _debug(conn, args.ym)

    elif args.cmd == "check":
        todo = check_history(conn, start=args.start)
        if args.fix and todo:
            backfill_todo(conn, todo)
            check_history(conn, start=args.start)

    elif args.cmd == "migrate":
        migrate_from_sqlite(conn, args.sqlite)

    conn.dispose()


if __name__ == "__main__":
    main()
