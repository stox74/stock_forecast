"""
buffett_screen_v1.py

워렌 버핏 원칙 "훌륭한 기업을 적정(싼) 가격에" 를 korea_fs_data_from_DG 로 구현한 스크리너.

  1단계 (훌륭한 기업) : 10년 평균 ROE 상위 20%
  2단계 (싼 가격)     : 현재 PBR 이 자기 자신의 과거 10년 PBR 분포에서 하위 20% 이하
  3단계 (성장)        : 최근 5년 매출 CAGR 높은 순 상위 N개 (기본 10)

데이터 정의
  - IS 는 분기 단독(standalone) 값으로 가정 -> 4분기 합 = TTM
    (삼성전자 2025년 매출 79/75/86/94조 -> 분기 단독임을 확인. 누적(YTD) 이면 is_basis='ytd')
  - 연간 ROE = TTM 지배주주순이익 / 평균 지배주주지분((기초+기말)/2)
    10개 시점 = 최신 분기(L), L-4, ..., L-36  (즉 최신 분기 기준 롤링 10개 연도)
  - PBR = 시가총액 / 지배주주지분 (stock 시트 날짜마다, 그 시점에 알 수 있는 최신 분기 자본)
    trailing 대신 fw_PB(P/B Fwd.12M) 를 쓰려면 pbr_source='forward' (DB 에 fw_PB 적재 필요)
  - 매출 성장률 = (TTM 매출_L / TTM 매출_{L-20}) ** (1/5) - 1

항목 코드는 indicator 이름(정규식)으로 자동 매핑하고, 결과를 출력해 확인할 수 있게 한다.
매핑이 틀리면 ITEM_OVERRIDE 로 item_code 를 직접 지정한다.

Python 3.9 호환.
"""
import re
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

TABLE_NAME = "korea_fs_data_from_DG"
FW_PB_CODE = "FM30041450"

# role -> (시트, 포함 정규식, 제외 정규식). 위에서부터 우선.
ITEM_RULES: Dict[str, List[tuple]] = {
    "revenue":   [("IS", r"^매출액", r"원가|총이익")],
    "ni_parent": [("IS", r"지배주주.*순이익|지배기업.*순이익|순이익.*\(지배\)|지배.*당기순이익", r"비지배")],
    "ni_total":  [("IS", r"^당기순이익|^순이익", r"지배")],
    "eq_parent": [("BS", r"지배주주지분|지배기업.*지분|지배주주.*자본|자본.*\(지배\)", r"비지배")],
    "eq_total":  [("BS", r"^자본총계|^총자본|^자본$", r"지배")],
    "mktcap":    [("stock", r"시가총액", r"")],
    "price":     [("stock", r"^종가|수정주가|주가", r"")],
    "shares":    [("stock", r"상장주식수|발행주식수|주식수", r"")],
}

# 자동 매핑이 틀릴 때 직접 지정: {'eq_parent': 'M0000xxxxx', ...}
ITEM_OVERRIDE: Dict[str, str] = {}

_UNIT_MULT = {"원": 1.0, "천원": 1e3, "백만원": 1e6, "억원": 1e8, "주": 1.0, "천주": 1e3}


# ---------------------------------------------------------------------------
# 0. DB
# ---------------------------------------------------------------------------
def _connect(db_info: dict):
    import pymysql
    return pymysql.connect(host=db_info["host"], port=int(db_info.get("port", 3306)),
                           user=db_info["user"], password=db_info["password"],
                           database=db_info["database"], charset="utf8mb4")


def _read_sql(db_info: dict, sql: str, params: Optional[list] = None) -> pd.DataFrame:
    conn = _connect(db_info)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or [])
            cols = [c[0] for c in cur.description]
            data = cur.fetchall()
    finally:
        conn.close()
    return pd.DataFrame(list(data), columns=cols)


def read_item_catalog(db_info: dict, table: str = TABLE_NAME) -> pd.DataFrame:
    """테이블에 들어 있는 (sj_div, item_code, indicator) 목록"""
    return _read_sql(db_info, f"""
        SELECT sj_div, item_code, MAX(indicator) AS indicator,
               COUNT(DISTINCT ticker) AS tickers, MIN(date) AS min_date, MAX(date) AS max_date
        FROM `{table}` GROUP BY sj_div, item_code ORDER BY sj_div, item_code""")


def load_screen_data(db_info: dict, item_map: Dict[str, str], start: str = "2009-01-01",
                     pbr_source: str = "trailing", table: str = TABLE_NAME) -> pd.DataFrame:
    codes = sorted(set(item_map.values()) | ({FW_PB_CODE} if pbr_source == "forward" else set()))
    ph = ",".join(["%s"] * len(codes))
    df = _read_sql(db_info, f"""
        SELECT date, ticker, company_name, market, sj_div, item_code, indicator, value
        FROM `{table}` WHERE item_code IN ({ph}) AND date >= %s""", codes + [start])
    df["date"] = pd.to_datetime(df["date"])
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    return df


# ---------------------------------------------------------------------------
# 1. 항목 매핑
# ---------------------------------------------------------------------------
def resolve_items(catalog: pd.DataFrame, override: Optional[Dict[str, str]] = None,
                  verbose: bool = True) -> Dict[str, str]:
    override = dict(ITEM_OVERRIDE, **(override or {}))
    out: Dict[str, str] = {}
    for role, rules in ITEM_RULES.items():
        if role in override:
            out[role] = override[role]
            continue
        for sj, inc, exc in rules:
            c = catalog[catalog["sj_div"] == sj]
            name = c["indicator"].fillna("").astype(str)
            hit = name.str.contains(inc, regex=True)
            if exc:
                hit &= ~name.str.contains(exc, regex=True)
            hits = c[hit]
            if role == "revenue" and "M000904001" in set(c["item_code"]):
                hits = c[c["item_code"] == "M000904001"]
            if len(hits):
                out[role] = hits["item_code"].iloc[0]
                if len(hits) > 1 and verbose:
                    print(f"  [WARN] {role}: 후보 {len(hits)}개 -> 첫 번째 사용 {list(hits['indicator'])}")
                break
    if verbose:
        lab = catalog.set_index("item_code")["indicator"].to_dict()
        print("[항목 매핑]")
        for role in ITEM_RULES:
            code = out.get(role)
            print(f"  {role:<10} -> {code or '(없음)':<12} {lab.get(code, '') if code else ''}")
    if "revenue" not in out:
        raise RuntimeError("매출액 항목을 찾지 못했습니다 -> ITEM_OVERRIDE['revenue'] 지정")
    if not ({"ni_parent", "ni_total"} & set(out)) or not ({"eq_parent", "eq_total"} & set(out)):
        raise RuntimeError("순이익/자본 항목을 찾지 못했습니다 -> read_item_catalog() 결과 보고 ITEM_OVERRIDE 지정")
    if "mktcap" not in out and not {"price", "shares"} <= set(out):
        print("  [WARN] 시가총액(또는 주가x주식수) 없음 -> trailing PBR 계산 불가, pbr_source='forward' 만 가능")
    return out


def _unit_mult(indicator: str) -> float:
    m = re.findall(r"\(([^()]*)\)", str(indicator or ""))
    for u in reversed(m):
        if u in _UNIT_MULT:
            return _UNIT_MULT[u]
    return 1.0


# ---------------------------------------------------------------------------
# 2. 시계열 가공
# ---------------------------------------------------------------------------
def _quarterly(df: pd.DataFrame, code: str) -> pd.DataFrame:
    """분기말 행만 남겨 (ticker x 분기) wide 로. 값은 원 단위."""
    d = df[df["item_code"] == code].copy()
    if d.empty:
        return pd.DataFrame()
    d = d[d["date"].dt.month.isin([3, 6, 9, 12]) & (d["date"].dt.day >= 25)]
    d["value"] = d["value"] * d["indicator"].map(_unit_mult)
    d["q"] = d["date"].dt.to_period("Q")
    d = d.sort_values("date").drop_duplicates(["ticker", "q"], keep="last")
    w = d.pivot(index="q", columns="ticker", values="value").sort_index()
    full = pd.period_range(w.index.min(), w.index.max(), freq="Q")
    return w.reindex(full)


def _ttm(qw: pd.DataFrame, is_basis: str = "quarter") -> pd.DataFrame:
    if qw.empty:
        return qw
    if is_basis == "ytd":   # 누적값 -> 분기 단독으로 변환 (Q1 은 그대로)
        prev = qw.shift(1)
        q1 = np.array([p.quarter == 1 for p in qw.index])
        qw = qw.where(q1[:, None], qw - prev)
    return qw.rolling(4, min_periods=4).sum()


def _pick(df, item_map, primary, fallback, is_basis=None):
    """지배주주 값 우선, 없는 종목은 전체 값으로 보충"""
    a = _quarterly(df, item_map[primary]) if primary in item_map else pd.DataFrame()
    b = _quarterly(df, item_map[fallback]) if fallback in item_map else pd.DataFrame()
    if is_basis:
        a, b = _ttm(a, is_basis), _ttm(b, is_basis)
    if a.empty:
        return b
    if b.empty:
        return a
    idx = a.index.union(b.index)
    return a.reindex(idx).combine_first(b.reindex(idx))


def _market_cap(df: pd.DataFrame, item_map: Dict[str, str]) -> pd.DataFrame:
    """stock 시트 -> long (date, ticker, mktcap 원)"""
    def one(role):
        d = df[df["item_code"] == item_map[role]].copy()
        d["value"] = d["value"] * d["indicator"].map(_unit_mult)
        return d.set_index(["date", "ticker"])["value"]
    if "mktcap" in item_map:
        s = one("mktcap")
    elif {"price", "shares"} <= set(item_map):
        s = (one("price") * one("shares")).dropna()
    else:
        return pd.DataFrame(columns=["date", "ticker", "mktcap"])
    return s.rename("mktcap").reset_index().dropna()


def _pbr_series(df, item_map, equity_q: pd.DataFrame, pbr_source: str,
                equity_lag_months: int) -> pd.DataFrame:
    """long (date, ticker, pbr)"""
    if pbr_source == "forward":
        d = df[df["item_code"] == FW_PB_CODE][["date", "ticker", "value"]].rename(columns={"value": "pbr"})
        return d.dropna()
    mc = _market_cap(df, item_map)
    if mc.empty:
        raise RuntimeError("시가총액 데이터가 없어 trailing PBR 을 만들 수 없습니다")
    eq = equity_q.stack().rename("equity").reset_index()
    eq.columns = ["q", "ticker", "equity"]
    eq["avail"] = eq["q"].dt.end_time.dt.normalize() - pd.Timedelta(days=7)   # DataGuide 분기말 = 말일 근처 영업일
    eq["avail"] = eq["avail"] + pd.DateOffset(months=equity_lag_months)
    eq = eq.sort_values("avail")
    mc = mc.sort_values("date")
    m = pd.merge_asof(mc, eq[["avail", "ticker", "equity"]], left_on="date", right_on="avail",
                      by="ticker", direction="backward")
    m = m[m["equity"] > 0]
    m["pbr"] = m["mktcap"] / m["equity"]
    return m[["date", "ticker", "pbr", "mktcap"]]


# ---------------------------------------------------------------------------
# 3. 스크리닝
# ---------------------------------------------------------------------------
def run_buffett_screen(df: pd.DataFrame, item_map: Dict[str, str],
                       roe_years: int = 10, roe_top: float = 0.20, roe_min_years: int = 10,
                       roe_clip: float = 1.0,
                       pbr_source: str = "trailing", pbr_years: int = 10, pbr_pct_max: float = 0.20,
                       pbr_min_obs: int = 20, equity_lag_months: int = 0,
                       growth_years: int = 5, top_n: int = 10, is_basis: str = "quarter",
                       markets: Optional[Sequence[str]] = None, verbose: bool = True) -> Dict[str, object]:
    """
    반환 dict
      result   : 최종 상위 top_n
      stage2   : ROE 상위 & PBR 하위 통과 전체 (성장률 순)
      universe : 전 종목 지표 테이블
      funnel   : 단계별 종목 수
      roe_panel: 종목 x 연도 ROE
      pbr_long : PBR 시계열
    """
    if markets:
        df = df[df["market"].isin(markets)]
    names = (df.sort_values("date").drop_duplicates("ticker", keep="last")
               .set_index("ticker")[["company_name", "market"]])

    rev_ttm = _pick(df, item_map, "revenue", "revenue", is_basis=is_basis)
    ni_ttm = _pick(df, item_map, "ni_parent", "ni_total", is_basis=is_basis)
    eq_q = _pick(df, item_map, "eq_parent", "eq_total")

    # 기준 분기: 매출 TTM 이 있는 종목이 가장 많은 최근 분기
    cnt = rev_ttm.notna().sum(axis=1)
    L = cnt[cnt >= cnt.max() * 0.8].index.max()
    if verbose:
        print(f"[기준 분기] {L}  (TTM 매출 보유 {int(cnt[L]):,}개 종목)")

    # ---- ROE 패널 (L, L-4, ...)
    idx = ni_ttm.index.union(eq_q.index)
    ni_ttm, eq_q2 = ni_ttm.reindex(idx), eq_q.reindex(idx)
    avg_eq = (eq_q2 + eq_q2.shift(4)) / 2
    roe = (ni_ttm / avg_eq.where(avg_eq > 0)).clip(-roe_clip, roe_clip)
    anchors = [L - 4 * k for k in range(roe_years)][::-1]
    roe_panel = roe.reindex(anchors).T
    roe_panel.columns = [str(a) for a in anchors]
    n_years = roe_panel.notna().sum(axis=1)

    uni = pd.DataFrame({
        "roe_avg": roe_panel.mean(axis=1),
        "roe_min": roe_panel.min(axis=1),
        "roe_latest": roe_panel.iloc[:, -1],
        "roe_years": n_years,
    })

    # ---- 매출 성장
    rv = rev_ttm.reindex(idx)
    r_now, r_base = rv.loc[L], rv.loc[L - 4 * growth_years] if (L - 4 * growth_years) in rv.index else np.nan
    ok = (r_now > 0) & (r_base > 0)
    uni["rev_ttm"] = r_now
    uni["rev_cagr"] = np.where(ok, (r_now / r_base) ** (1.0 / growth_years) - 1, np.nan)

    # ---- PBR 위치
    pbr = _pbr_series(df, item_map, eq_q, pbr_source, equity_lag_months)
    last_date = pbr.groupby("ticker")["date"].max()
    global_last = pbr["date"].max()
    pbr = pbr[pbr["date"] >= global_last - pd.DateOffset(years=pbr_years)]
    rows = []
    for tk, g in pbr.groupby("ticker"):
        g = g.sort_values("date")
        if last_date[tk] < global_last - pd.Timedelta(days=45):   # 최근 가격이 없는 종목(거래정지·상폐) 제외
            continue
        now = g["pbr"].iloc[-1]
        hist = g["pbr"].values
        rows.append((tk, now, (hist <= now).mean(), np.median(hist), len(hist),
                     g["mktcap"].iloc[-1] if "mktcap" in g else np.nan))
    pb = pd.DataFrame(rows, columns=["ticker", "pbr_now", "pbr_pct", "pbr_median", "pbr_obs", "mktcap"]).set_index("ticker")
    uni = uni.join(pb, how="left").join(names, how="left")

    # ---- 단계별 필터
    f1 = uni[uni["roe_years"] >= roe_min_years].dropna(subset=["roe_avg"])
    roe_cut = f1["roe_avg"].quantile(1 - roe_top)
    s1 = f1[f1["roe_avg"] >= roe_cut]
    s2 = s1[(s1["pbr_obs"] >= pbr_min_obs) & (s1["pbr_pct"] <= pbr_pct_max)]
    s3 = s2.dropna(subset=["rev_cagr"]).sort_values("rev_cagr", ascending=False)

    funnel = pd.DataFrame({
        "단계": ["전체 종목", f"ROE {roe_years}년 데이터 보유", f"ROE 상위 {int(roe_top*100)}% (컷 {roe_cut:.1%})",
                 f"PBR 자기역사 하위 {int(pbr_pct_max*100)}%", f"{growth_years}년 매출성장률 계산 가능", f"최종 상위 {top_n}"],
        "종목수": [len(uni), len(f1), len(s1), len(s2), len(s3), min(top_n, len(s3))],
    })
    cols = ["company_name", "market", "roe_avg", "roe_min", "roe_latest", "pbr_now", "pbr_pct",
            "pbr_median", "rev_cagr", "rev_ttm", "mktcap"]
    if verbose:
        print(funnel.to_string(index=False))
    return {"result": s3.head(top_n)[cols], "stage2": s3[cols], "stage1": s1, "universe": uni,
            "funnel": funnel, "roe_panel": roe_panel, "pbr_long": pbr, "anchor_q": L, "roe_cut": roe_cut}


def pretty(result: pd.DataFrame) -> pd.DataFrame:
    """보기 좋게: % 와 억원"""
    r = result.copy()
    for c in ["roe_avg", "roe_min", "roe_latest", "pbr_pct", "rev_cagr"]:
        r[c] = (r[c] * 100).round(1)
    for c in ["pbr_now", "pbr_median"]:
        r[c] = r[c].round(2)
    for c in ["rev_ttm", "mktcap"]:
        r[c] = (r[c] / 1e8).round(0)
    r = r.rename(columns={"company_name": "기업명", "market": "시장", "roe_avg": "ROE10y평균%",
                          "roe_min": "ROE최저%", "roe_latest": "ROE최근%", "pbr_now": "PBR현재",
                          "pbr_pct": "PBR역사분위%", "pbr_median": "PBR10y중앙", "rev_cagr": "매출CAGR5y%",
                          "rev_ttm": "TTM매출(억)", "mktcap": "시총(억)"})
    r.insert(0, "순위", range(1, len(r) + 1))
    return r
