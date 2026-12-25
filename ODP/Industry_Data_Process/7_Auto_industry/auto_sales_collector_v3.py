# -*- coding: utf-8 -*-
"""
auto_sales_collector_v3.py -- 자동차·전기차 원자료 수집기 (v3, 2026-12-19)

v3 변경 (실사이트 --probe 결과 반영)
  - 동방재부 산업지수에 중국 자동차 지표가 없음 (97개 중 자동 선택 0) -> 기본 수집원에서 빼고 승련회(CPCA) 공개 차트 추가
      중국 승용차·신에너지차·SUV/MPV/세단의 생산·도매·소매·수출(만대), BEV/PHEV·국가계열(한국계 포함) 비중
      올해·작년 두 해만 공개 -> 매달 실행해 쌓는다 (2025-01 부터)
  - 뉴스룸 기아 차종 이름의 조사 '로'('스포티지로') 제거. 2024년 이전 기사는 슬러그 주소가 없음(410) -> 캐시에 기록해 다시 안 물음

v2 변경 (현대차 IR Sales Data 실제 엑셀 5종 확인)
  - irxls 파서를 새로 씀: 제목 'Y2026 ...' 으로 종류·연도 판단, 구역(내수/수출, 공장, 차급) 머리글을 따라 내려가며 읽음
      Unit Sales by Model(국내공장 내수·수출 x 차급 x 차종), Global Plant Sales(해외 공장 x 현지판매/수출 x 차종),
      US / Europe Retail Sales by Model, Export by Region
  - 파일 이름의 달(...-november-y2026) 뒤의 달은 버림 (발표 전 달이 0 으로 들어 있음)
  - 같은 종류·연도 파일이 여럿(복사본 등)이면 수정 시각이 늦은 것이 이김. 엑셀 임시 파일(~$)은 무시

지표상회 7.자동차_전기차 중 무료로 자동 수집이 가능한데 기존 수집기(관세청 V7, FRED, ECOS, KOSIS)에 없는 것을 받는다.
관세청 HS·FRED·ECOS 는 엔진(auto_indicator_builder)이 기존 DB 를 먼저 읽고 빈 곳만 API 로 채운다.

수집원 (모두 무료, 로그인 없음)
  hmc_ir  현대차 IR 공시 'Monthly Sales Results' (영문 IR 사이트, 2019~)
            국내 / 해외 / 합계 (도매, CKD 포함). 공시 한 건에 이번 달·지난달·전년 같은 달 값이 있어 과거도 채워진다.
            주소 view-{10자리 번호}-en-10-1- 를 번호 순서로 훑는다 (처음 한 번 약 5분, 이후에는 새 번호만).
  news    현대차그룹 뉴스룸 월 판매 보도자료 (국문, 최근 슬러그 주소 hyundai-motor-company-{월}-{연}-sales, kia-...)
            현대차: 국내·해외, 세단·RV·제네시스·버스트럭 합계와 차종별 대수 / 기아: 국내·해외·특수, 승용·RV·상용 합계와 차종별
            -> SUV 내수 = 현대 RV + 제네시스 GV 계열, SUV 비중 (엔진에서 계산)
  cpca    승련회(CPCA) 공개 차트: 중국 승용차·신에너지차·차급별 생산·도매·소매·수출, 국가계열 점유율 (올해·작년만 공개)
  em      (기본 제외) 동방재부 RPT_INDUSTRY_INDEX 중국 자동차 지표 - 2026-12 probe 에서 해당 지표 없음
            자동차·신에너지차·승용차 판매·생산, 자동차 수출. 지표 코드는 이름으로 자동 탐지 (_cache/em_auto_ids.json)
            cfg['EM_AUTO_IDS'] = {'CN_NEV_SALES': 'EMI0....'} 로 직접 지정 가능
  irxls   현대차 IR 'Sales Data' 엑셀 5종 (국내공장 차종별, 해외 공장별, 미국·유럽 소매, 지역별 수출).
            사이트에서 직접 받은 파일을 이 폴더 아래 _ir_files 에 넣으면 읽는다 (연도별 파일을 여러 개 넣어도 됨)

저장 (investar, STD-1)
  kr_auto_industry_info     시리즈 설명표 (PK series_id)
  kr_auto_industry          값 (PK series_id, period_end), freq M
  kr_auto_industry_vintage  새로 들어오거나 바뀐 값 이력
  series_id 예: hmc_ir|DOMESTIC, news|hmc|RV, news|hmc|MODEL|팰리세이드, news|kia|RV, em|CN_NEV_SALES,
               irxls|kr|D|RV|SUB, irxls|plant|HMMA|TOTAL

사용
  python auto_sales_collector_v3.py                 # 전체 증분
  python auto_sales_collector_v3.py --full          # IR 공시 번호 전체 다시 훑기 + 뉴스룸 NEWS_START 부터
  python auto_sales_collector_v3.py --only news,em  # 일부만
  python auto_sales_collector_v3.py --probe         # 사이트 구조 점검 (DB 에 쓰지 않음, _probe/ 에 원문 저장)
  python auto_sales_collector_v3.py --db-url sqlite:///test.db --dry-run

다른 코드에서
  import auto_sales_collector_v3 as AC
  df = AC.collect(engine, sources=["hmc_ir", "news"], write=True)

현대차그룹 뉴스룸 기사는 자유 이용, 동방재부는 중국자동차공업협회 값 재게시 -> 내부 분석용.
Python 3.9. 코드에 이모지 없음. API 키 필요 없음.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import sys
import time
from io import StringIO
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HERE = Path(__file__).resolve().parent
T_INFO, T_DATA, T_VIN = "kr_auto_industry_info", "kr_auto_industry", "kr_auto_industry_vintage"
REL_TOL = 1e-9
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
SOURCES = ["hmc_ir", "news", "cpca", "irxls"]   # em(동방재부)은 자동차 지표가 없어 기본에서 뺌 (2026-12 probe)
REC_COLS = ["series_id", "period_end", "value"]
INFO_COLS = ["series_id", "source", "code", "name", "grp", "unit", "freq", "url", "description"]
MONTHS_EN = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
             "november", "december"]

# =============================================================================
# 0. 수집 대상
# =============================================================================
HMC_IR_VIEW = "https://www.hyundai.com/worldwide/en/company/ir/notices/view-{id:010d}-en-10-1-"
HMC_IR_SALES_PAGE = "https://www.hyundai.com/worldwide/en/company/ir/ir-resources/sales-results"
HMC_IR_MAX_ID = 520          # 처음 훑을 때 상한 (2026-12 기준 최신 약 385)
HMC_IR_MISS_STOP = 40        # 가장 큰 판매 공시 번호 뒤로 이만큼 연속 없으면 멈춤

NEWS_BASE = "https://www.hyundaimotorgroup.com/ko/news/"
NEWS_SLUG = {"hmc": "hyundai-motor-company-{mon}-{year}-sales", "kia": "kia-{mon}-{year}-sales"}
NEWS_NAME = {"hmc": "현대차", "kia": "기아"}
NEWS_START = "2023-01"       # 슬러그 주소가 없는 옛 기사는 건너뜀 (없으면 캐시에 기록해 다시 묻지 않음)
NEWS_CATS = [("세단", "SEDAN"), ("승용", "PASSENGER"), ("RV", "RV"), ("SUV", "RV"), ("제네시스", "GENESIS"),
             ("상용", "COMMERCIAL"), ("버스", "BUS_TRUCK"), ("트럭", "BUS_TRUCK")]
NEWS_CAT_NAME = {"SEDAN": "세단", "PASSENGER": "승용", "RV": "RV(SUV·MPV)", "GENESIS": "제네시스", "COMMERCIAL": "상용",
                 "BUS_TRUCK": "중대형 버스·트럭", "DOMESTIC": "국내", "OVERSEAS": "해외", "SPECIAL": "특수차량",
                 "TOTAL": "합계"}

EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
# (코드, 이름에 꼭 있어야 할 말, 있으면 안 되는 말, 설명)
EM_AUTO_PATTERNS = [
    ("CN_AUTO_SALES", ["汽车", "销量"], ["新能源", "乘用", "商用", "重卡", "累计", "同比", "出口", "摩托", "轿车"], "중국 자동차 판매"),
    ("CN_AUTO_PROD", ["汽车", "产量"], ["新能源", "乘用", "商用", "重卡", "累计", "同比", "摩托", "轿车"], "중국 자동차 생산"),
    ("CN_NEV_SALES", ["新能源", "销量"], ["累计", "同比", "出口", "乘用"], "중국 신에너지차 판매"),
    ("CN_NEV_PROD", ["新能源", "产量"], ["累计", "同比", "乘用"], "중국 신에너지차 생산"),
    ("CN_PV_SALES", ["乘用车", "销量"], ["新能源", "累计", "同比", "出口"], "중국 승용차 판매"),
    ("CN_AUTO_EXPORT", ["汽车", "出口"], ["累计", "同比", "金额", "新能源"], "중국 자동차 수출 (대수)"),
]
EM_PROBE_KW = ["汽车", "乘用车", "新能源", "商用车", "轿车", "SUV", "MPV", "动力电池", "锂电", "轮胎"]

IR_XLS_DIR = "_ir_files"


# =============================================================================
# 1. 공통
# =============================================================================
def now_kst() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9))).replace(tzinfo=None, microsecond=0)


def _month_end(ts) -> pd.Timestamp:
    return (pd.Timestamp(ts) + pd.offsets.MonthEnd(0)).normalize()


class Session:
    """requests 세션 + 재시도."""

    def __init__(self, log: Callable[[str], None] = print, timeout: int = 30):
        if requests is None:
            raise ImportError("requests 패키지가 필요합니다 (pip install requests)")
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8"})
        self.log = log
        self.timeout = timeout

    def get(self, url: str, params: Optional[dict] = None, headers: Optional[dict] = None, retries: int = 2,
            method: str = "GET", data: Optional[dict] = None, ok404: bool = False, pause: float = 0.4):
        last = None
        for k in range(retries + 1):
            try:
                if method == "POST":
                    r = self.s.post(url, data=data or params, headers=headers, timeout=self.timeout)
                else:
                    r = self.s.get(url, params=params, headers=headers, timeout=self.timeout)
                if ok404 and r.status_code in (404, 410):
                    time.sleep(pause)
                    return r
                r.raise_for_status()
                time.sleep(pause)
                return r
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(1.5 * (k + 1))
        raise last  # type: ignore


def _num(x) -> float:
    if x is None:
        return np.nan
    if isinstance(x, (int, float, np.integer, np.floating)):
        return float(x)
    t = str(x).strip().replace(",", "").replace("$", "")
    t = re.sub(r"\(.*?\)", "", t).strip()
    if t in ("", "-", "--", "nan", "None", "N/A"):
        return np.nan
    return float(t) if re.match(r"^[+-]?\d+(\.\d+)?$", t) else np.nan


KR_NUM = r"(\d+\s*만\s*\d{1,3}(?:,\d{3})*|\d+\s*만|\d{1,3}(?:,\d{3})+|\d+)"


def kr_num(t: str) -> float:
    """'6만 1,008' -> 61008, '1만' -> 10000, '2,500' -> 2500."""
    t = str(t).strip().replace(" ", "")
    m = re.match(r"^(\d+)만(\d{1,3}(?:,\d{3})*)?$", t)
    if m:
        return float(int(m.group(1)) * 10000 + (int(m.group(2).replace(",", "")) if m.group(2) else 0))
    t = t.replace(",", "")
    return float(t) if t.isdigit() else np.nan


def _text(html: str) -> str:
    """HTML -> 줄 단위 텍스트."""
    h = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", html)
    h = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</div>|</h\d>|</tr>", "\n", h)
    h = re.sub(r"<[^>]+>", " ", h)
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&#39;", "'"), ("&quot;", '"'),
                 ("&middot;", "·"), ("&#8211;", "-"), ("&lsquo;", "'"), ("&rsquo;", "'"), ("&ldquo;", '"'),
                 ("&rdquo;", '"')):
        h = h.replace(a, b)
    h = re.sub(r"[ \t\r\f\v]+", " ", h)
    return re.sub(r"\n\s*\n+", "\n", h).strip()


def _cache_path(cfg: dict, name: str) -> Path:
    p = Path(cfg.get("CACHE_DIR") or (HERE / "_cache")) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:  # noqa: BLE001
        return {}


def _write_json(p: Path, obj) -> None:
    try:
        p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _cat(frames: List[pd.DataFrame]) -> pd.DataFrame:
    frames = [f for f in frames if f is not None and len(f)]
    if not frames:
        return pd.DataFrame(columns=REC_COLS)
    d = pd.concat(frames, ignore_index=True)
    d["period_end"] = pd.to_datetime(d["period_end"]).map(_month_end)
    return d


def _months(start: str, end: Optional[pd.Timestamp] = None) -> List[pd.Timestamp]:
    end = end or _month_end(pd.Timestamp.today() - pd.offsets.MonthBegin(1))
    return list(pd.date_range(_month_end(start), _month_end(end), freq=pd.offsets.MonthEnd()))


# =============================================================================
# 2. 현대차 IR 월 판매 공시
# =============================================================================
def parse_hmc_ir(html: str) -> Optional[dict]:
    """공시 한 건 -> {'month': Timestamp, 'rows': {DOMESTIC: [이번달, 지난달, 전년같은달], ...}}.
    판매 실적 공시가 아니면 None."""
    txt = _text(html)
    m = re.search(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+"
                  r"(\d{4})\s+Sales\s+Results", txt, flags=re.I)
    if not m:
        return None
    month = _month_end(pd.Timestamp(int(m.group(2)), MONTHS_EN.index(m.group(1).lower()) + 1, 1))
    rows: Dict[str, List[float]] = {}
    # (가) 표: <tr> 의 칸
    for tr in re.findall(r"<tr\b.*?</tr>", html, flags=re.S | re.I):
        cells = [_text(c) for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, flags=re.S | re.I)]
        lab = next((c for c in cells if c.strip().lower() in ("domestic", "overseas", "total")), None)
        if lab is None:
            continue
        nums = [_num(c) for c in cells[cells.index(lab) + 1:]]
        nums = [v for v in nums if pd.notna(v)]
        key = lab.strip().upper()
        key = "DOMESTIC" if key == "DOMESTIC" else ("OVERSEAS" if key == "OVERSEAS" else "TOTAL")
        if len(nums) >= 4 and key not in rows:      # 월 표 (이번달, 지난달, 증감, 전년, 증감). 누계 표는 3칸
            rows[key] = [nums[0], nums[1], nums[3]]
    # (나) 표가 텍스트로만 있을 때: 'Domestic | 34,333 | 48,113 | -28.6 | 58,330 | -41.1'
    if len(rows) < 2:
        seg = txt.split("YTD")[0]
        for key, pat in (("DOMESTIC", "Domestic"), ("OVERSEAS", "Overseas"), ("TOTAL", "Total")):
            mm = re.search(pat + r"[\s|]*([\d,]+)[\s|]+([\d,]+)[\s|]+[+-]?[\d.]+[\s|]+([\d,]+)", seg)
            if mm and key not in rows:
                rows[key] = [_num(mm.group(1)), _num(mm.group(2)), _num(mm.group(3))]
    return {"month": month, "rows": rows} if rows else None


def collect_hmc_ir(sess: Session, log, cfg: dict, full: bool = False) -> Tuple[pd.DataFrame, pd.DataFrame]:
    cache_p = _cache_path(cfg, "hmc_ir_ids.json")
    known = {} if full else _read_json(cache_p)          # {"376": "2026-08" 또는 "none"}
    sales_ids = sorted(int(k) for k, v in known.items() if v != "none")
    top = max(sales_ids) if sales_ids else 0
    if full or not sales_ids:
        ids = list(range(1, int(cfg.get("HMC_IR_MAX_ID", HMC_IR_MAX_ID)) + 1))
        log(f"  [hmc_ir] 공시 번호 1~{ids[-1]} 훑기 (처음 한 번, 수 분 걸림)")
    else:
        ids = list(range(max(1, top - 2), top + 30))
    found: Dict[int, dict] = {}
    miss_run, n_req = 0, 0
    for i in ids:
        if not full and str(i) in known and known[str(i)] == "none" and i < top:
            continue
        try:
            r = sess.get(HMC_IR_VIEW.format(id=i), ok404=True, retries=1, pause=float(cfg.get("HMC_IR_DELAY", 0.4)))
            n_req += 1
            res = parse_hmc_ir(r.text) if r.status_code == 200 else None
        except Exception:  # noqa: BLE001
            res = None
        if res:
            found[i] = res
            known[str(i)] = f"{res['month']:%Y-%m}"
            miss_run = 0
            top = max(top, i)
        else:
            known.setdefault(str(i), "none")
            miss_run += 1
            if top > 0 and i > top and miss_run >= int(cfg.get("HMC_IR_MISS_STOP", HMC_IR_MISS_STOP)):
                break
    _write_json(cache_p, known)
    # 캐시에만 있고 이번에 안 받은 공시는 DB 에 이미 있으므로 다시 받지 않는다
    recs = []
    for i in sorted(found, key=lambda k: found[k]["month"]):
        res = found[i]
        mth = res["month"]
        for key, (cur, prev, yago) in res["rows"].items():
            for d, v, pri in ((mth - pd.offsets.MonthEnd(12), yago, 0), (mth - pd.offsets.MonthEnd(1), prev, 1),
                              (mth, cur, 2)):
                if pd.notna(v):
                    recs.append({"series_id": f"hmc_ir|{key}", "period_end": _month_end(d), "value": float(v),
                                 "_asof": mth, "_pri": pri})
    if not recs:
        log(f"  [hmc_ir] 새 공시 없음 (요청 {n_req}회)")
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    df = pd.DataFrame(recs).sort_values(["_asof", "_pri"])
    # 나중 공시의 값(수정치)을 우선. 같은 공시 안에서는 이번 달 값 우선
    df = df.drop_duplicates(["series_id", "period_end"], keep="last")[REC_COLS]
    info = pd.DataFrame([{"series_id": f"hmc_ir|{k}", "source": "hmc_ir", "code": k,
                          "name": f"현대차 월 판매 {NEWS_CAT_NAME[k]}", "grp": "현대차", "unit": "대", "freq": "M",
                          "url": "https://www.hyundai.com/worldwide/en/company/ir/notices",
                          "description": "현대차 IR 공시 Monthly Sales Results (도매, CKD 포함)"}
                         for k in sorted(df["series_id"].str.split("|").str[1].unique())], columns=INFO_COLS)
    log(f"  [hmc_ir] 공시 {len(found)}건, {len(df)}값 ({df['period_end'].min():%Y-%m}~{df['period_end'].max():%Y-%m}), "
        f"요청 {n_req}회")
    return df, info


# =============================================================================
# 3. 현대차그룹 뉴스룸 월 판매 보도자료
# =============================================================================
def _strip_particle(w: str) -> str:
    w = w.strip(" ,·:()[]\"'")
    return re.sub(r"(으로|로|은|는|이|가|와|과|도)$", "", w) if len(w) > 2 or re.search(r"[가-힣]{2,}(은|는)$", w) else w


_STOP = {"총", "등", "국내", "해외", "시장", "시장서", "시장에서", "판매", "전년", "동월", "대비", "모델", "브랜드", "럭셔리",
         "프리미엄", "중대형", "버스", "트럭", "버스와", "약", "모두", "합계", "누적", "올해", "지난해", "특수차량", "세단", "RV",
         "승용", "상용", "제네시스", "기아", "현대자동차", "현대차"}


def parse_news(html: str, brand: str) -> Optional[dict]:
    """보도자료 한 건 -> {'month', 'TOTAL','DOMESTIC','OVERSEAS','SPECIAL', 'cats':{RV: n}, 'models':{(구역,이름): n}}."""
    txt = _text(html)
    m = re.search(r"(?:현대자동차|현대차|기아)\s*,?\s*(\d{4})년\s*(\d{1,2})월\s*" + KR_NUM + r"\s*대\s*판매", txt)
    if not m:
        return None
    out: dict = {"month": _month_end(pd.Timestamp(int(m.group(1)), int(m.group(2)), 1)), "TOTAL": kr_num(m.group(3)),
                 "cats": {}, "models": {}}
    for key, pat in (("DOMESTIC", r"국내(?:\s*시장(?:에서|서)?)?\s*(?:에서)?\s*"), ("OVERSEAS", r"해외(?:\s*시장(?:에서|서)?)?\s*"),
                     ("SPECIAL", r"특수\s*차량\s*")):
        mm = re.search(pat + KR_NUM + r"\s*대", txt)
        if mm:
            out[key] = kr_num(mm.group(1))
    # 국내 / 해외 구역 나누기
    cut = re.search(r"(■\s*해외|\[\s*해외|<\s*해외|○\s*해외|해외\s*판매\s*\n|\n\s*해외\s*\n)", txt)
    dom = txt[:cut.start()] if cut else txt
    ovs = txt[cut.start():] if cut else ""
    start = re.search(r"(■\s*국내|\[\s*국내|<\s*국내|○\s*국내|국내\s*판매\s*\n)", dom)
    if start:
        dom = dom[start.start():]
    for zone, body in (("DOM", dom), ("OS", ovs)):
        for sent in re.split(r"(?<=다)\.\s*|\n", body):
            if "대" not in sent:
                continue
            tot = list(re.finditer(r"총\s*" + KR_NUM + r"\s*대", sent))
            cats_here = []
            prev_end = 0
            for t in tot:
                pre = sent[prev_end:t.start()]            # 앞 '총 ..대' 뒤부터 이번 '총' 까지에서 가장 앞에 나온 차급 말
                prev_end = t.end()
                best = min(((pre.find(k), c) for k, c in NEWS_CATS if pre.find(k) >= 0), default=None)
                if best is not None:
                    cats_here.append((t.start(), best[1]))
                    if zone == "DOM":
                        out["cats"].setdefault(best[1], kr_num(t.group(1)))
            for mm in re.finditer(r"([0-9A-Za-z가-힣ⅠⅡⅢⅣⅤ\-]+(?:\s(?:EV|N|하이브리드|일렉트릭|HEV|PHEV))?)\s+" + KR_NUM
                                  + r"\s*대", sent):
                name = _strip_particle(mm.group(1))
                if (not name or name in _STOP or re.match(r"^[\d,]+$", name) or len(name) > 20
                        or re.search(r"[가-힣](한|된|던|는|인|률|율|%)$", name) or "%" in name):
                    continue
                if sent[max(0, mm.start() - 3):mm.start()].strip().endswith("총"):
                    continue
                cat = next((c for pos, c in cats_here if pos > mm.start()), cats_here[-1][1] if cats_here else "")
                out["models"][(zone, name)] = (kr_num(mm.group(2)), cat)
    return out


def collect_news(sess: Session, log, cfg: dict, last: Dict[str, pd.Timestamp],
                 full: bool = False) -> Tuple[pd.DataFrame, pd.DataFrame]:
    cache_p = _cache_path(cfg, "news_miss.json")
    miss = {} if full else _read_json(cache_p)           # {"hmc|2023-01": "404"}
    recs, info = [], {}
    lastm = _month_end(pd.Timestamp.today() - pd.offsets.MonthBegin(1))
    for brand in cfg.get("NEWS_BRANDS", ["hmc", "kia"]):
        lk = last.get(f"news|{brand}|TOTAL")
        start = cfg.get("NEWS_START", NEWS_START)
        if lk is not None and pd.notna(lk) and not full:
            start = (lk - pd.offsets.MonthEnd(2)).strftime("%Y-%m")     # 최근 3개월은 다시 (수정 반영)
        got = 0
        for mth in _months(start, lastm):
            key = f"{brand}|{mth:%Y-%m}"
            if key in miss and mth < lastm - pd.offsets.MonthEnd(2):
                continue
            url = NEWS_BASE + NEWS_SLUG[brand].format(mon=MONTHS_EN[mth.month - 1], year=mth.year)
            try:
                r = sess.get(url, ok404=True, retries=1)
                res = parse_news(r.text, brand) if r.status_code == 200 else None
            except Exception:  # noqa: BLE001
                res = None
            if not res or res["month"] != mth:
                miss[key] = "none"
                continue
            miss.pop(key, None)
            got += 1
            nm = NEWS_NAME[brand]
            for k in ("TOTAL", "DOMESTIC", "OVERSEAS", "SPECIAL"):
                if pd.notna(res.get(k, np.nan)):
                    sid = f"news|{brand}|{k}"
                    recs.append({"series_id": sid, "period_end": mth, "value": res[k]})
                    info[sid] = (sid, k, f"{nm} {NEWS_CAT_NAME[k]} 판매", "회사 합계")
            for k, v in res["cats"].items():
                sid = f"news|{brand}|{k}"
                recs.append({"series_id": sid, "period_end": mth, "value": v})
                info[sid] = (sid, k, f"{nm} 국내 {NEWS_CAT_NAME.get(k, k)} 판매", "국내 차급 합계")
            for (zone, name), (v, cat) in res["models"].items():
                sid = f"news|{brand}|{'MODEL' if zone == 'DOM' else 'OS_MODEL'}|{name}"
                recs.append({"series_id": sid, "period_end": mth, "value": v})
                info[sid] = (sid, name, f"{nm} {'국내' if zone == 'DOM' else '해외'} {name}",
                             NEWS_CAT_NAME.get(cat, cat) or "차종")
        log(f"  [news] {NEWS_NAME[brand]}: {got}개월 ({start}~)")
    _write_json(cache_p, miss)
    df = pd.DataFrame(recs, columns=REC_COLS).drop_duplicates(["series_id", "period_end"], keep="last")
    inf = pd.DataFrame([{"series_id": sid, "source": "news", "code": code, "name": name, "grp": grp, "unit": "대",
                         "freq": "M", "url": NEWS_BASE, "description": "현대차그룹 뉴스룸 월 판매 보도자료 (국문)"}
                        for sid, code, name, grp in info.values()], columns=INFO_COLS)
    return df, inf


# =============================================================================
# 4. 동방재부 중국 자동차 지표
# =============================================================================
def em_fetch(sess: Session, em_id: str, since: Optional[str] = None, page_size: int = 500) -> pd.DataFrame:
    flt = f'(INDICATOR_ID="{em_id}")' + (f"(REPORT_DATE>='{since}')" if since else "")
    params = {"reportName": "RPT_INDUSTRY_INDEX", "columns": "REPORT_DATE,INDICATOR_VALUE,INDICATOR_NAME",
              "filter": flt, "pageSize": str(page_size), "pageNumber": "1", "sortColumns": "REPORT_DATE",
              "sortTypes": "1", "source": "WEB", "client": "WEB"}
    hdr = {"Referer": "https://data.eastmoney.com/"}
    rows, page, pages = [], 1, 1
    while page <= pages:
        params["pageNumber"] = str(page)
        js = sess.get(EM_URL, params, headers=hdr).json()
        res = js.get("result")
        if not res:
            break
        pages = int(res.get("pages") or 1)
        rows.extend(res.get("data") or [])
        page += 1
    if not rows:
        return pd.DataFrame(columns=["date", "value", "name"])
    df = pd.DataFrame(rows)
    out = pd.DataFrame({"date": pd.to_datetime(df["REPORT_DATE"]).map(_month_end),
                        "value": pd.to_numeric(df["INDICATOR_VALUE"], errors="coerce"),
                        "name": df.get("INDICATOR_NAME", pd.Series([""] * len(df)))})
    return out.dropna(subset=["value"]).drop_duplicates("date", keep="last").sort_values("date")


def em_list(sess: Session, max_pages: int = 40) -> pd.DataFrame:
    """동방재부 산업지수 전체 목록 (최신 값 1개씩)."""
    params = {"reportName": "RPT_INDUSTRY_INDEX", "columns": "ALL", "filter": '(IS_NEWEST="True")',
              "pageSize": "500", "pageNumber": "1", "source": "WEB", "client": "WEB"}
    rows, page, pages = [], 1, 1
    while page <= min(pages, max_pages):
        params["pageNumber"] = str(page)
        js = sess.get(EM_URL, params, headers={"Referer": "https://data.eastmoney.com/"}).json()
        res = js.get("result") or {}
        pages = int(res.get("pages") or 1)
        rows.extend(res.get("data") or [])
        page += 1
    return pd.DataFrame(rows)


def em_pick(lst: pd.DataFrame) -> Dict[str, Tuple[str, str]]:
    """이름 규칙으로 코드 고르기 -> {코드: (지표ID, 지표 이름)}. 최근 값이 있는(월 단위) 것 중 '当月' 우선."""
    out: Dict[str, Tuple[str, str]] = {}
    if lst is None or lst.empty or "INDICATOR_NAME" not in lst:
        return out
    lst = lst.copy()
    lst["nm"] = lst["INDICATOR_NAME"].astype(str)
    for code, need, ban, _ in EM_AUTO_PATTERNS:
        c = lst[lst["nm"].apply(lambda x: all(k in x for k in need) and not any(b in x for b in ban))]
        if c.empty:
            continue
        c = c.assign(_r=c["nm"].apply(lambda x: (0 if "当月" in x else 1, len(x))))
        if "REPORT_DATE" in c:
            c = c.assign(_d=pd.to_datetime(c["REPORT_DATE"], errors="coerce")).sort_values(["_r", "_d"],
                                                                                       ascending=[True, False])
        else:
            c = c.sort_values("_r")
        out[code] = (str(c["INDICATOR_ID"].iloc[0]), str(c["nm"].iloc[0]))
    return out


def collect_em(sess: Session, log, cfg: dict, last: Dict[str, pd.Timestamp]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    cache_p = _cache_path(cfg, "em_auto_ids.json")
    ids: Dict[str, list] = _read_json(cache_p)
    for k, v in (cfg.get("EM_AUTO_IDS") or {}).items():
        ids[k] = [v, ids.get(k, [v, ""])[1] if isinstance(ids.get(k), list) else ""]
    if len(ids) < 2:
        log("  [em] 중국 자동차 지표 코드 찾는 중 (동방재부 목록, 1분 안팎)")
        try:
            picked = em_pick(em_list(sess))
        except Exception as e:  # noqa: BLE001
            log(f"  [em] 목록 조회 실패: {type(e).__name__}: {e}")
            picked = {}
        for k, (i, nm) in picked.items():
            ids.setdefault(k, [i, nm])
        _write_json(cache_p, ids)
        if picked:
            log("  [em] 찾음: " + ", ".join(f"{k}={v[0]} {v[1]}" for k, v in picked.items()))
        else:
            log("  [em] 이름이 맞는 지표 없음 -> --probe 결과 em_auto_list.csv 를 보고 cfg['EM_AUTO_IDS'] 지정")
    recs, info = [], []
    desc = {c: d for c, _, _, d in EM_AUTO_PATTERNS}
    for code, (em_id, nm) in ids.items():
        sid = f"em|{code}"
        since = None
        if sid in last and pd.notna(last[sid]):
            since = (last[sid] - pd.DateOffset(months=4)).strftime("%Y-%m-%d")
        try:
            d = em_fetch(sess, em_id, since)
        except Exception as e:  # noqa: BLE001
            log(f"  [em] {code} 실패: {type(e).__name__}: {e}")
            continue
        nm = nm or (d["name"].iloc[-1] if len(d) else "")
        unit = "万辆" if "万辆" in nm else ("辆" if "辆" in nm else "")
        info.append({"series_id": sid, "source": "em", "code": code, "name": desc.get(code, code), "grp": "중국",
                     "unit": unit, "freq": "M", "url": f"https://data.eastmoney.com/cjsj/hyzs_list_{em_id}.html",
                     "description": f"동방재부 {em_id} {nm} (중국자동차공업협회 재게시)"[:300]})
        if len(d):
            recs.append(pd.DataFrame({"series_id": sid, "period_end": d["date"], "value": d["value"]}))
        log(f"  [em] {code} {nm}: {len(d)}행" + (f" ({d['date'].min():%Y-%m}~{d['date'].max():%Y-%m})" if len(d) else ""))
    return _cat(recs), pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 4-2. 승련회(CPCA, 중국승용차시장정보연석회) 공개 차트 (2026-12 probe 로 구조 확인)
# =============================================================================
#   http://data.cpcadata.com/api/chartlist?charttype=N  (JSON, 올해·작년 두 해만 -> 매달 돌려서 쌓는다)
#   숫자 배열 4칸: 시장 표 = [생산, 도매, 소매, 수출] (만대), 비중 표 = [도매, 소매, 도매비중%, 소매비중%]
#     1: 整体市场 [협의 승용차, 광의 승용차]       6: 신에너지 整体市场, BEV/PHEV 비중표, ICE/NEV 비중표
#     3: MPV / SUV / 轿车 + 占比(비중표)            4: 국가계열(自主·德系·日系·美系·韩系 ...) 비중표
CPCA_URL = "http://data.cpcadata.com/api/chartlist"
CPCA_VAL4 = ["PROD", "WHOLESALE", "RETAIL", "EXPORT"]
CPCA_SHR4 = ["WHOLESALE", "RETAIL", "WSHARE", "RSHARE"]
CPCA_SEG = {"MPV": "MPV", "SUV": "SUV", "轿车": "SEDAN"}
CPCA_ORIGIN = {"自主": "CHINA", "德系": "GERMAN", "日系": "JAPAN", "美系": "US", "韩系": "KOREA", "法系": "FRANCE",
               "其他欧系": "OTHER_EU", "BEV": "BEV", "PHEV": "PHEV", "ICE": "ICE", "NEV": "NEV",
               "MPV": "MPV", "SUV": "SUV", "轿车": "SEDAN"}
CPCA_NAME = {"PV": "중국 승용차(협의)", "PV_BROAD": "중국 승용차(광의)", "NEV": "중국 신에너지 승용차", "SUV": "중국 SUV",
             "MPV": "중국 MPV", "SEDAN": "중국 세단", "PROD": "생산", "WHOLESALE": "도매", "RETAIL": "소매", "EXPORT": "수출",
             "WSHARE": "도매 비중", "RSHARE": "소매 비중", "CHINA": "자주(중국) 브랜드", "GERMAN": "독일계", "JAPAN": "일본계",
             "US": "미국계", "KOREA": "한국계", "FRANCE": "프랑스계", "OTHER_EU": "기타 유럽계", "BEV": "BEV", "PHEV": "PHEV",
             "ICE": "내연기관", "SHARE": ""}


def _cpca_month(rec: dict, key: Optional[str] = None) -> Optional[pd.Timestamp]:
    if key:                                   # '2026年' + month '3月'
        y = re.match(r"(20\d\d)年$", key)
        m = re.match(r"(\d{1,2})月", str(rec.get("month", "")))
        return _month_end(pd.Timestamp(int(y.group(1)), int(m.group(1)), 1)) if y and m else None
    m = re.match(r"(20\d\d)-(\d{1,2})月", str(rec.get("月份", "")))
    return _month_end(pd.Timestamp(int(m.group(1)), int(m.group(2)), 1)) if m else None


def parse_cpca(js, ct: int) -> List[dict]:
    """한 charttype 응답 -> [{'series_id', 'period_end', 'value'}]."""
    out = []
    if not isinstance(js, list):
        return out
    for k, obj in enumerate(js):
        cat = str(obj.get("category", "")).strip()
        lst = obj.get("dataList") or []
        if not lst or not isinstance(lst, list):
            continue
        if "月份" in lst[0]:                  # 비중표: 월별 x 여러 묶음
            for rec in lst:
                d = _cpca_month(rec)
                if d is None:
                    continue
                for nm, arr in rec.items():
                    if nm == "月份" or not isinstance(arr, list):
                        continue
                    code = CPCA_ORIGIN.get(nm, re.sub(r"\W", "", nm) or nm)
                    for lab, v in zip(CPCA_SHR4, arr):
                        if v is not None:
                            out.append({"series_id": f"cpca|SHARE|{code}|{lab}", "period_end": d, "value": float(v)})
            continue
        if "month" not in lst[0]:             # 2번 (업체 순위) 등은 건너뜀
            continue
        if ct == 1:
            base = "PV" if k == 0 else "PV_BROAD"
        elif ct == 6:
            base = "NEV"
        elif cat in CPCA_SEG:
            base = CPCA_SEG[cat]
        else:
            continue
        for rec in lst:
            for key, arr in rec.items():
                if not re.match(r"20\d\d年$", key) or not isinstance(arr, list):
                    continue
                d = _cpca_month(rec, key)
                if d is None:
                    continue
                for lab, v in zip(CPCA_VAL4, arr):
                    if v is not None:
                        out.append({"series_id": f"cpca|{base}|{lab}", "period_end": d, "value": float(v)})
    return out


def collect_cpca(sess: Session, log, cfg: dict) -> Tuple[pd.DataFrame, pd.DataFrame]:
    rows = []
    for ct in cfg.get("CPCA_CHARTS", [1, 3, 4, 6]):
        try:
            r = sess.get(CPCA_URL, {"charttype": str(ct)}, headers={"Referer": "http://data.cpcadata.com/"})
            got = parse_cpca(r.json(), ct)
            rows += got
            log(f"  [cpca] charttype={ct}: {len(got)}값")
        except Exception as e:  # noqa: BLE001
            log(f"  [cpca] charttype={ct} 실패: {type(e).__name__}: {e}")
    df = pd.DataFrame(rows, columns=REC_COLS)
    if df.empty:
        return df, pd.DataFrame(columns=INFO_COLS)
    df = df.drop_duplicates(["series_id", "period_end"], keep="last")
    info = []
    for sid in df["series_id"].unique():
        parts = sid.split("|")[1:]
        nm = " ".join(CPCA_NAME.get(p, p) for p in parts if CPCA_NAME.get(p, p))
        unit = "%" if sid.endswith("SHARE") else "만대"
        info.append({"series_id": sid, "source": "cpca", "code": "|".join(parts), "name": ("중국 " + nm if parts[0] == "SHARE" and not nm.startswith("중국") else nm)[:150],
                     "grp": "중국", "unit": unit, "freq": "M", "url": "http://data.cpcadata.com/",
                     "description": "승련회(CPCA) 공개 차트 chartlist (올해·작년만 공개 -> 매달 쌓기)"})
    log(f"  [cpca] 시리즈 {df['series_id'].nunique()}개, {len(df)}값 ({df['period_end'].min():%Y-%m}~{df['period_end'].max():%Y-%m})")
    return df, pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 5. 현대차 IR 'Sales Data' 엑셀 (반자동: 브라우저로 받아 _ir_files 에 넣기)
# =============================================================================
#   IR 화면 Sales Data 의 엑셀 5종 (2026-12 실제 파일로 확인). 첫 칸 제목 'Y2026 ...' 으로 종류와 연도를 알아낸다.
#     Unit Sales by Model          -> kr     : 국내공장 내수(Domestic)·수출(Export) x 차급(PC/RV/CV) x 차종
#     Global Plant Sales           -> plant  : 해외 공장(HMI·HMMA·HMGMA·HMMC·HMTR·HMB·BHMC·HMMI ...) x 현지판매/수출 x 차종
#     US Retail Sales by Model     -> us     : 미국 소매 판매 차급 x 차종, 미국 전체 시장, 점유율
#     Europe ... Retail Sales      -> eu     : 유럽 법인 소매 판매 차급 x 차종
#     Export by Region             -> expreg : 국내공장 수출 지역(북미·유럽·기타) x 국가
#   series_id: irxls|{종류}|{구역...}|SUB / TOTAL / GRAND, 차종은 ...|M|{차종}
#   파일 이름의 달(…-november-y2026) 뒤의 달은 버린다 (아직 발표 전 달이 0 으로 들어 있음)
_MON_TOK = {m[:3]: i + 1 for i, m in enumerate(MONTHS_EN)}
IR_KINDS = [("unit sales by model", "kr"), ("global plant", "plant"), ("us retail", "us"),
            ("europe", "eu"), ("export by region", "expreg")]
IR_SECT = {"domestic": "D", "export": "E"}
IR_SEG = {"pc": "PC", "rv": "RV", "cv": "CV", "light cv": "CV"}
PLANT_NAME = {"HMI": "인도(HMI)", "HMMA": "미국 앨라배마(HMMA)", "HMGMA": "미국 조지아(HMGMA)", "HMMC": "체코(HMMC)",
              "HMTR": "튀르키예(HMTR)", "HMB": "브라질(HMB)", "BHMC": "중국(BHMC)", "HMMI": "인도네시아(HMMI)",
              "HTBC": "베트남 상용(HTBC)", "KMX": "멕시코 기아공장(KMX)", "SINGAPORE": "싱가포르", "VIETNAM": "베트남",
              "CKD": "CKD"}
KIND_NAME = {"kr": "국내공장", "plant": "해외공장", "us": "미국 소매", "eu": "유럽 소매", "expreg": "국내공장 수출 지역"}


def _cell(x) -> str:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return ""
    return re.sub(r"\s+", " ", str(x)).strip()


def _month_cols(row: Sequence) -> Dict[int, int]:
    out = {}
    for j, c in enumerate(row):
        t = _cell(c).lower().rstrip(".")
        if t[:3] in _MON_TOK and len(t) <= 9 and t[:3] == t[:3].strip():
            out[j] = _MON_TOK[t[:3]]
    return out


def _report_month(path: Path, year: int) -> Optional[int]:
    m = re.search(r"(" + "|".join(MONTHS_EN) + r")[-_ ]*y?(20\d\d)", path.stem.lower())
    if m and int(m.group(2)) == year:
        return MONTHS_EN.index(m.group(1)) + 1
    return None


def parse_ir_xls(path: Path, log=print) -> Tuple[pd.DataFrame, dict]:
    """현대차 IR Sales Data 엑셀 한 파일 -> (값 long: series_id, period_end, value, label, grp), {series_id: (이름, 묶음)}."""
    cols = REC_COLS + ["label", "grp"]
    try:
        book = pd.read_excel(path, sheet_name=None, header=None)
    except Exception as e:  # noqa: BLE001
        log(f"  [irxls] {path.name} 읽기 실패: {type(e).__name__}: {e} (xls 는 pip install xlrd)")
        return pd.DataFrame(columns=cols), {}
    out, names = [], {}
    for sh, t in book.items():
        title = next((_cell(v) for v in t.iloc[:3].values.ravel() if _cell(v)), "")
        ym = re.search(r"Y?(20\d\d)", title)
        kind = next((k for key, k in IR_KINDS if key in title.lower()), None)
        if not ym or kind is None:
            log(f"  [irxls] {path.name}/{sh}: 제목 '{title[:40]}' 을 모르는 표 -> 건너뜀")
            continue
        year = int(ym.group(1))
        hdr = next((i for i in range(min(12, len(t))) if len(_month_cols(t.iloc[i].values)) >= 10), None)
        if hdr is None:
            log(f"  [irxls] {path.name}/{sh}: 월 머리글(Jan..Dec) 줄을 못 찾음")
            continue
        mcols = _month_cols(t.iloc[hdr].values)
        rep = _report_month(path, year)
        group, sect, seg = "", "", ""
        rows = []
        for i in range(hdr + 1, len(t)):
            r = t.iloc[i].values
            c1, c2 = _cell(r[1]) if len(r) > 1 else "", _cell(r[2]) if len(r) > 2 else ""
            nums = {mo: _num(r[j]) for j, mo in mcols.items() if j < len(r)}
            has = any(pd.notna(v) for v in nums.values())
            l1 = c1.lower()
            if not c1 and not c2:
                continue
            if c1.startswith(("*", "※", "Note", "note")):
                continue
            # 구역 머리글
            if kind == "plant" and c1 and not c2 and not has and l1 not in IR_SECT and l1 not in ("total", "grand total"):
                group, sect = re.sub(r"[^A-Za-z0-9]", "", c1).upper(), ""
                continue
            if kind == "kr" and l1 in IR_SECT and not c2 and not has:
                sect, seg = IR_SECT[l1], ""
                continue
            if l1 in IR_SECT:
                sect = IR_SECT[l1]
            if l1 in IR_SEG:
                seg = IR_SEG[l1]
            if kind == "expreg" and c1 and l1 not in ("total", "grand total"):
                group = re.sub(r"[^A-Za-z]", "", c1).upper()[:12]
            if not has:
                continue
            lab = c2 or c1
            ll = lab.lower()
            # series 경로
            if kind == "plant":
                base = ["plant", group or "?"]
                sect_ = sect or "ALL"
                if ll == "grand total":
                    path_ = ["plant", "GRAND"]
                elif ll == "total":
                    path_ = base + ["TOTAL"]
                elif ll == "sub-total":
                    path_ = base + [sect_, "SUB"]
                elif c1 and not c2:                       # HTBC 처럼 차종 없이 'Domestic 5' 만 있는 줄
                    path_ = base + [sect_, "SUB"]
                else:
                    path_ = base + [sect_, "M", lab]
            elif kind == "kr":
                if ll == "grand total":
                    path_ = ["kr", "GRAND"]
                elif ll == "total":
                    path_ = ["kr", sect or "?", "TOTAL"]
                elif ll == "sub-total":
                    path_ = ["kr", sect or "?", seg or "?", "SUB"]
                else:
                    path_ = ["kr", sect or "?", seg or "?", "M", lab]
            elif kind in ("us", "eu"):
                if ll == "total":
                    path_ = [kind, "TOTAL"]
                elif "total industry" in ll:
                    path_ = [kind, "INDUSTRY"]
                elif "market share" in ll:
                    path_ = [kind, "SHARE"]
                elif ll == "sub-total":
                    path_ = [kind, seg or "?", "SUB"]
                elif not c2:                               # 'Light CV' 처럼 한 줄 차급
                    path_ = [kind, seg or "CV", "SUB"]
                else:
                    path_ = [kind, seg or "?", "M", lab]
            else:  # expreg
                if ll == "total":
                    path_ = ["expreg", "TOTAL"]
                elif ll == "sub-total":
                    path_ = ["expreg", group or "?", "SUB"]
                else:
                    path_ = ["expreg", group or "?", lab]
            sid = "irxls|" + "|".join(path_)
            grp = {"kr": seg, "plant": group, "us": seg, "eu": seg, "expreg": group}[kind]
            if path_[-1] in ("TOTAL", "GRAND", "INDUSTRY", "SHARE") and kind != "plant":
                grp = ""
            for mo, v in nums.items():
                if pd.notna(v):
                    rows.append({"series_id": sid, "period_end": _month_end(pd.Timestamp(year, mo, 1)), "value": float(v),
                                 "label": lab, "grp": grp, "_mo": mo})
            words = [{"D": "내수", "E": "수출", "ALL": "", "SUB": "소계", "TOTAL": "합계", "GRAND": "총계", "M": "",
                      "INDUSTRY": "전체 시장", "SHARE": "점유율"}.get(p, PLANT_NAME.get(p, p)) for p in path_[1:]]
            names[sid] = (f"현대차 {KIND_NAME[kind]} " + " ".join(w for w in words if w), grp or KIND_NAME[kind])
        if not rows:
            continue
        df = pd.DataFrame(rows)
        # 발표 전 달 버리기: 파일 이름의 달, 없으면 합계 줄이 0 이 아닌 마지막 달
        if rep is None:
            tot = df[df["series_id"].str.contains(r"\|(?:TOTAL|GRAND)$")]
            nz = tot[tot["value"].abs() > 0]["_mo"]
            rep = int(nz.max()) if len(nz) else 12
        df = df[df["_mo"] <= rep]
        out.append(df[cols])
        log(f"  [irxls] {path.name}: {kind} {year}년 1~{rep}월, 시리즈 {df['series_id'].nunique()}개")
    if not out:
        return pd.DataFrame(columns=cols), names
    return pd.concat(out, ignore_index=True), names


def collect_irxls(log, cfg: dict) -> Tuple[pd.DataFrame, pd.DataFrame]:
    d = Path(cfg.get("IR_XLS_DIR") or (HERE / IR_XLS_DIR))
    files = sorted(list(d.glob("*.xls")) + list(d.glob("*.xlsx"))) if d.exists() else []
    files = [f for f in files if not f.name.startswith("~$")]       # 엑셀이 열려 있을 때 생기는 임시 파일
    if not files:
        log(f"  [irxls] {d} 에 엑셀 없음 (현대차 IR Sales Data 를 받아 넣으면 공장별·차종별 값을 읽음)")
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    parts, names = [], {}
    # 같은 종류·연도 파일이 여러 개면 (복사본, 다른 달 판) 수정 시각이 늦은 파일이 이김
    for f in sorted(files, key=lambda p: p.stat().st_mtime):
        df, nm = parse_ir_xls(f, log)
        parts.append(df)
        names.update(nm)
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    if df.empty:
        log(f"  [irxls] 엑셀 {len(files)}개에서 읽은 값 없음 -> 파일 하나를 공유해 주세요")
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    df = df.drop_duplicates(["series_id", "period_end"], keep="last")
    info = [{"series_id": sid, "source": "irxls", "code": sid.split("|", 1)[1][:80], "name": names[sid][0][:150],
             "grp": (names[sid][1] or "")[:40], "unit": "%" if sid.endswith("SHARE") else "대", "freq": "M",
             "url": HMC_IR_SALES_PAGE, "description": "현대차 IR Sales Data 엑셀"} for sid in df["series_id"].unique()]
    log(f"  [irxls] 엑셀 {len(files)}개 -> 시리즈 {df['series_id'].nunique()}개, {len(df)}값 "
        f"({df['period_end'].min():%Y-%m}~{df['period_end'].max():%Y-%m})")
    return df[REC_COLS], pd.DataFrame(info, columns=INFO_COLS)


# =============================================================================
# 6. DB (STD-1)
# =============================================================================
def ddl(dialect: str) -> List[str]:
    my = dialect == "mysql"
    o = " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci" if my else ""
    upd = "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP" if my else \
        "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
    auto = "BIGINT NOT NULL AUTO_INCREMENT" if my else "INTEGER"
    out = [f"""CREATE TABLE IF NOT EXISTS {T_INFO} (
    series_id          VARCHAR(120) NOT NULL,
    source             VARCHAR(20)  NOT NULL,
    code               VARCHAR(80)  NULL,
    name               VARCHAR(150) NULL,
    grp                VARCHAR(40)  NULL,
    unit               VARCHAR(40)  NULL,
    freq               CHAR(1)      NOT NULL DEFAULT 'M',
    url                VARCHAR(300) NULL,
    description        VARCHAR(300) NULL,
    first_collected_at DATETIME     NOT NULL,
    last_collected_at  DATETIME     NOT NULL,
    created_at         TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         {upd},
    PRIMARY KEY (series_id)
){o}""", f"""CREATE TABLE IF NOT EXISTS {T_DATA} (
    series_id          VARCHAR(120) NOT NULL,
    period_end         DATE         NOT NULL,
    freq               CHAR(1)      NOT NULL DEFAULT 'M',
    value              DOUBLE       NULL,
    first_collected_at DATETIME     NOT NULL,
    last_collected_at  DATETIME     NOT NULL,
    created_at         TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         {upd},
    PRIMARY KEY (series_id, period_end)
){o}""", f"""CREATE TABLE IF NOT EXISTS {T_VIN} (
    id           {auto},
    series_id    VARCHAR(120) NOT NULL,
    period_end   DATE         NOT NULL,
    value        DOUBLE       NULL,
    change_type  VARCHAR(10)  NOT NULL,
    collected_at DATETIME     NOT NULL,
    PRIMARY KEY (id)
){o}"""]
    if my:
        out.append(f"CREATE INDEX idx_{T_DATA}_pe ON {T_DATA} (period_end)")
        out.append(f"CREATE INDEX idx_{T_VIN}_sid ON {T_VIN} (series_id, period_end, collected_at)")
    return out


def _dialect(engine) -> str:
    return "mysql" if engine.dialect.name in ("mysql", "mariadb") else engine.dialect.name


def ensure_tables(engine) -> None:
    from sqlalchemy import inspect, text
    have = set(inspect(engine).get_table_names())
    with engine.begin() as cx:
        for s in ddl(_dialect(engine)):
            if s.startswith("CREATE INDEX"):
                if T_DATA in have and T_VIN in have:
                    continue
                try:
                    cx.execute(text(s))
                except Exception:  # noqa: BLE001
                    pass
            else:
                cx.execute(text(s))


def last_dates(engine) -> Dict[str, pd.Timestamp]:
    from sqlalchemy import inspect, text
    if engine is None or T_DATA not in inspect(engine).get_table_names():
        return {}
    with engine.connect() as cx:
        d = pd.read_sql(text(f"SELECT series_id, MAX(period_end) AS m FROM {T_DATA} GROUP BY series_id"), cx)
    return {r.series_id: pd.Timestamp(r.m) for r in d.itertuples()}


def save(engine, recs: pd.DataFrame, info: pd.DataFrame, log=print) -> pd.DataFrame:
    """새 (시리즈, 날짜)만 INSERT, 바뀐 값만 UPDATE + vintage. 같은 값은 쓰지 않음."""
    from sqlalchemy import text
    ensure_tables(engine)
    ts = now_kst()
    if recs.empty:
        return pd.DataFrame(columns=["series_id", "new", "revised", "same"])
    recs = recs.copy()
    recs["period_end"] = pd.to_datetime(recs["period_end"]).map(_month_end)
    recs = recs.dropna(subset=["value"]).drop_duplicates(["series_id", "period_end"], keep="last")
    fq = dict(zip(info["series_id"], info["freq"]))
    sids = sorted(recs["series_id"].unique())
    olds = []
    with engine.connect() as cx:
        for i in range(0, len(sids), 200):
            part = sids[i:i + 200]
            ph = ", ".join(f":s{k}" for k in range(len(part)))
            olds.append(pd.read_sql(text(f"SELECT series_id, period_end, value FROM {T_DATA} WHERE series_id IN ({ph})"),
                                    cx, params={f"s{k}": v for k, v in enumerate(part)}))
        known = set(pd.read_sql(text(f"SELECT series_id FROM {T_INFO}"), cx)["series_id"])
    old = pd.concat(olds, ignore_index=True) if olds else pd.DataFrame(columns=["series_id", "period_end", "value"])
    old["period_end"] = pd.to_datetime(old["period_end"])
    m = recs.merge(old.rename(columns={"value": "old"}), on=["series_id", "period_end"], how="left", indicator=True)
    m["is_new"] = m["_merge"] == "left_only"
    m["is_rev"] = (~m["is_new"]) & ((m["value"] - m["old"]).abs() > REL_TOL * np.maximum(1.0, m["old"].abs().fillna(0)))
    new_rows, rev_rows = m[m["is_new"]], m[m["is_rev"]]
    with engine.begin() as cx:
        for r in info.drop_duplicates("series_id").itertuples(index=False):
            p = {"k": r.series_id, "s": r.source, "c": str(r.code)[:80], "n": str(r.name)[:150], "g": r.grp,
                 "u": r.unit, "f": r.freq, "url": str(r.url)[:300], "d": str(r.description)[:300], "t": ts}
            if r.series_id in known:
                cx.execute(text(f"UPDATE {T_INFO} SET name=:n, description=:d, last_collected_at=:t WHERE series_id=:k"), p)
            else:
                cx.execute(text(f"""INSERT INTO {T_INFO} (series_id, source, code, name, grp, unit, freq, url, description,
                    first_collected_at, last_collected_at) VALUES (:k, :s, :c, :n, :g, :u, :f, :url, :d, :t, :t)"""), p)
        if len(new_rows):
            p = [{"k": r.series_id, "p": r.period_end.date(), "f": fq.get(r.series_id, "M"), "v": float(r.value), "t": ts}
                 for r in new_rows.itertuples(index=False)]
            cx.execute(text(f"""INSERT INTO {T_DATA} (series_id, period_end, freq, value, first_collected_at, last_collected_at)
                                VALUES (:k, :p, :f, :v, :t, :t)"""), p)
            cx.execute(text(f"""INSERT INTO {T_VIN} (series_id, period_end, value, change_type, collected_at)
                                VALUES (:k, :p, :v, 'new', :t)"""), p)
        if len(rev_rows):
            p = [{"k": r.series_id, "p": r.period_end.date(), "v": float(r.value), "t": ts}
                 for r in rev_rows.itertuples(index=False)]
            cx.execute(text(f"UPDATE {T_DATA} SET value=:v, last_collected_at=:t WHERE series_id=:k AND period_end=:p"), p)
            cx.execute(text(f"""INSERT INTO {T_VIN} (series_id, period_end, value, change_type, collected_at)
                                VALUES (:k, :p, :v, 'revised', :t)"""), p)
    rep = m.groupby("series_id").agg(new=("is_new", "sum"), revised=("is_rev", "sum"), rows=("value", "size"))
    rep["same"] = rep["rows"] - rep["new"] - rep["revised"]
    log(f"  [DB] 시리즈 {len(rep)}개 | 새 값 {int(rep['new'].sum()):,} | 수정 {int(rep['revised'].sum()):,} "
        f"| 같은 값(쓰기 생략) {int(rep['same'].sum()):,}")
    return rep.reset_index()


def load(engine, series_prefix: Optional[str] = None) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """DB 에서 (값 long, 설명표) 읽기."""
    from sqlalchemy import inspect, text
    if engine is None or T_DATA not in inspect(engine).get_table_names():
        return pd.DataFrame(columns=REC_COLS), pd.DataFrame(columns=INFO_COLS)
    w = " WHERE series_id LIKE :p" if series_prefix else ""
    with engine.connect() as cx:
        d = pd.read_sql(text(f"SELECT series_id, period_end, value FROM {T_DATA}{w}"), cx,
                        params={"p": series_prefix + "%"} if series_prefix else {})
        i = pd.read_sql(text(f"SELECT {', '.join(INFO_COLS)} FROM {T_INFO}"), cx)
    d["period_end"] = pd.to_datetime(d["period_end"])
    return d, i


# =============================================================================
# 7. 실행
# =============================================================================
def collect(engine=None, sources: Optional[Sequence[str]] = None, write: bool = True, full: bool = False,
            log: Callable[[str], None] = print, cfg: Optional[dict] = None) -> pd.DataFrame:
    """수집 + (write=True 이고 engine 이 있으면) 저장. 반환: long (series_id, period_end, value), .attrs['info'], ['status']."""
    cfg = cfg or {}
    sources = list(sources or SOURCES)
    sess = Session(log)
    last = last_dates(engine) if engine is not None else {}
    parts, infos, status = [], [], {}
    for src in sources:
        t0 = time.time()
        try:
            if src == "hmc_ir":
                r, i = collect_hmc_ir(sess, log, cfg, full=full)
            elif src == "news":
                r, i = collect_news(sess, log, cfg, last, full=full)
            elif src == "em":
                r, i = collect_em(sess, log, cfg, last)
            elif src == "cpca":
                r, i = collect_cpca(sess, log, cfg)
            elif src == "irxls":
                r, i = collect_irxls(log, cfg)
            else:
                log(f"  알 수 없는 수집원 {src}")
                continue
            parts.append(r)
            infos.append(i)
            status[src] = {"status": "ok" if len(r) else "empty", "rows": len(r),
                           "series": r["series_id"].nunique() if len(r) else 0, "sec": round(time.time() - t0, 1)}
        except Exception as e:  # noqa: BLE001
            status[src] = {"status": "fail", "rows": 0, "series": 0, "sec": round(time.time() - t0, 1),
                           "message": f"{type(e).__name__}: {e}"}
            log(f"  [{src}] 실패: {type(e).__name__}: {e}")
    recs = _cat(parts)
    info = pd.concat([i for i in infos if len(i)], ignore_index=True) if any(len(i) for i in infos) else \
        pd.DataFrame(columns=INFO_COLS)
    if write and engine is not None and len(recs):
        save(engine, recs, info, log)
    recs.attrs["info"] = info
    recs.attrs["status"] = status
    return recs


def probe(out_dir: Optional[Path] = None, log=print, cfg: Optional[dict] = None) -> None:
    """사이트 구조 점검: 원문을 저장하고 읽은 결과를 보여 준다 (DB 에 쓰지 않음)."""
    cfg = cfg or {}
    out_dir = Path(out_dir or HERE / "_probe")
    out_dir.mkdir(parents=True, exist_ok=True)
    log(f"수집기 {Path(__file__).name}")
    sess = Session(log)
    # 1) 현대차 IR 공시: 알려진 번호 (2026-08 = 376, 2026-11 = 385)
    for i in (376, 385):
        try:
            r = sess.get(HMC_IR_VIEW.format(id=i), ok404=True)
            (out_dir / f"hmc_ir_{i}.html").write_text(r.text, encoding="utf-8")
            res = parse_hmc_ir(r.text)
            log(f"[hmc_ir] {i}: 응답 {r.status_code}, " + (f"{res['month']:%Y-%m} {res['rows']}" if res else "판매 공시 아님/못 읽음"))
        except Exception as e:  # noqa: BLE001
            log(f"[hmc_ir] {i} 실패: {type(e).__name__}: {e}")
    try:
        r = sess.get(HMC_IR_SALES_PAGE)
        (out_dir / "hmc_ir_sales_results.html").write_text(r.text, encoding="utf-8")
        links = sorted(set(re.findall(r"""["']([^"']+\.(?:xlsx?|pdf)(?:\?[^"']*)?)["']""", r.text, flags=re.I)))
        apis = sorted(set(re.findall(r"""["'](/[^"']*(?:api|json|ajax)[^"']*)["']""", r.text, flags=re.I)))[:20]
        log(f"[hmc_ir] Sales Data 화면: 파일 링크 {len(links)}개 {links[:5]}, 스크립트 주소 후보 {apis[:8]}")
    except Exception as e:  # noqa: BLE001
        log(f"[hmc_ir] Sales Data 화면 실패: {type(e).__name__}: {e}")
    # 2) 뉴스룸: 최근 두 달 현대·기아, 그리고 2024-02 (옛 슬러그 확인)
    lastm = _month_end(pd.Timestamp.today() - pd.offsets.MonthBegin(1))
    for mth in (lastm, lastm - pd.offsets.MonthEnd(1), pd.Timestamp("2024-02-29")):
        for brand in ("hmc", "kia"):
            url = NEWS_BASE + NEWS_SLUG[brand].format(mon=MONTHS_EN[mth.month - 1], year=mth.year)
            try:
                r = sess.get(url, ok404=True)
                (out_dir / f"news_{brand}_{mth:%Y%m}.html").write_text(r.text, encoding="utf-8")
                res = parse_news(r.text, brand) if r.status_code == 200 else None
                if res:
                    top = sorted(((k[1], v[0]) for k, v in res["models"].items() if k[0] == "DOM"), key=lambda x: -x[1])[:6]
                    log(f"[news] {brand} {mth:%Y-%m}: 합계 {res['TOTAL']:,.0f}, 국내 {res.get('DOMESTIC', np.nan):,.0f}, "
                        f"해외 {res.get('OVERSEAS', np.nan):,.0f}, 차급 {res['cats']}, 차종 {len(res['models'])}개 {top}")
                else:
                    log(f"[news] {brand} {mth:%Y-%m}: 응답 {r.status_code}, 못 읽음 ({url})")
            except Exception as e:  # noqa: BLE001
                log(f"[news] {brand} {mth:%Y-%m} 실패: {type(e).__name__}: {e}")
    # 3) 동방재부 자동차 관련 지표 목록
    try:
        lst = em_list(sess)
        nm = lst["INDICATOR_NAME"].astype(str) if len(lst) else pd.Series([], dtype=str)
        hit = lst[nm.apply(lambda x: any(k.lower() in x.lower() for k in EM_PROBE_KW))] if len(lst) else lst
        cols = [c for c in ["INDICATOR_ID", "INDICATOR_NAME", "BOARD_NAME", "REPORT_DATE", "INDICATOR_VALUE"] if c in hit]
        hit[cols].to_csv(out_dir / "em_auto_list.csv", index=False, encoding="utf-8-sig")
        log(f"[em] 전체 {len(lst)}개 중 자동차 관련 {len(hit)}개 -> em_auto_list.csv")
        log(f"     자동 선택: {em_pick(lst)}")
    except Exception as e:  # noqa: BLE001
        log(f"[em] 실패: {type(e).__name__}: {e}")
    # 4) 승련회(CPCA) 공개 차트 (참고, 아직 수집기에는 없음)
    for ct in range(1, 7):
        try:
            r = sess.get("http://data.cpcadata.com/api/chartlist", {"charttype": str(ct)}, ok404=True, retries=0)
            (out_dir / f"cpca_chartlist_{ct}.json").write_text(r.text, encoding="utf-8")
            try:
                n = len(parse_cpca(r.json(), ct))
            except Exception:  # noqa: BLE001
                n = 0
            log(f"[cpca] charttype={ct}: 응답 {r.status_code}, {len(r.text)}바이트, 읽은 값 {n}개")
        except Exception as e:  # noqa: BLE001
            log(f"[cpca] charttype={ct} 실패: {type(e).__name__}")
    log(f"\n원문 저장: {out_dir}  (값이 0개인 수집원은 이 폴더의 파일을 공유해 주세요)")


def setup_universal_paths() -> Optional[Path]:
    for start in (Path.cwd(), HERE):
        for parent in [start, *start.parents]:
            if (parent / "DATA").exists():
                for p in (str(parent), str(parent / "DATA")):
                    if p not in sys.path:
                        sys.path.insert(0, p)
                return parent
    return None


def get_engine(db_url: Optional[str] = None):
    from sqlalchemy import create_engine
    if db_url:
        return create_engine(db_url)
    setup_universal_paths()
    import config  # DATA/config.py
    return config.get_engine(config.get_db_info())


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="자동차 원자료 수집 v3 (현대차 IR·뉴스룸, 동방재부 중국, IR 엑셀)")
    ap.add_argument("--only", default=None, help="hmc_ir,news,cpca,irxls,em 중 쉼표로")
    ap.add_argument("--full", action="store_true", help="IR 공시 번호 전체 다시 훑기 + 뉴스룸 처음부터")
    ap.add_argument("--probe", action="store_true", help="사이트 구조 점검 (DB 에 쓰지 않음)")
    ap.add_argument("--db-url", default=None)
    ap.add_argument("--dry-run", action="store_true", help="DB 에 쓰지 않음")
    a = ap.parse_args()
    if a.probe:
        probe()
        sys.exit(0)
    eng = None if (a.dry_run and not a.db_url) else get_engine(a.db_url)
    df = collect(eng, a.only.split(",") if a.only else None, write=not a.dry_run, full=a.full)
    print(pd.DataFrame(df.attrs.get("status", {})).T.to_string())
