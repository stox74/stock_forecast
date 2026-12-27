# -*- coding: utf-8 -*-
"""
korea_opm_forecast_engine_v1.py
한국 기업 영업비용률(영업비용 / 매출액) -> 영업이익률 예측 엔진

입력 (investar DB, 읽기 전용)
  korea_fs_data_from_DG            분기 매출액, 영업이익 (천원, 분기 단독값)
  korea_revenue_forecast_result    매출 예측 (Korea_revenue_forecast_v7 저장분)

정의
  영업비용     = 매출액 - 영업이익 (= 매출원가 + 판매비와관리비)
  영업비용률   = 영업비용 / 매출액
  영업이익률   = 1 - 영업비용률
  영업이익     = 매출 예측 x 영업이익률

모형
  시계열   SNAIVE 전년 동기 / ETS 계절조정 지수평활 / MR 5년 평균 회귀 AR(1) / (선택) SARIMA
  회귀     REG_LN  비율 ~ ln(매출)
           REG_FIX 비율 ~ 1/매출  (영업비용 = 고정비 + 변동비율 x 매출 과 같은 식)
           REG_LEV 비율의 전년차 ~ 매출 증가율 (영업 레버리지)
  결합     TS   시계열 모형 중앙값
           REG  회귀 모형 중앙값
           ENS  (TS + REG) / 2
           WGT  과거 오차 제곱의 역수로 가중 평균
           BEST 과거 오차가 가장 작았던 모형 하나
  AUTO     전 종목 백테스트에서 오차가 가장 작은 결합 방법을 자동 선택

백테스트에서 지키는 것
  - 각 시점에서 그때까지의 자료만 사용한다.
  - 회귀에 넣는 미래 매출도 실제값이 아니라 그 시점에서 만든 간이 매출 예측을 쓴다.
  - WGT, BEST 의 가중치와 모형 선택에는 그 시점까지 결과가 확인된 오차만 쓴다.

Python 3.9 / pandas 1.5 호환
"""
from __future__ import annotations

import datetime as _dt
import os
import re
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from sqlalchemy import bindparam, text

ENGINE_VERSION = "korea_opm_forecast_engine_v1"

CFG: Dict[str, Any] = {
    # DB
    "FS_TABLE": "korea_fs_data_from_DG",
    "REV_FC_TABLE": "korea_revenue_forecast_result",
    "REV_FC_MODEL": "Ensemble",
    "REV_CODE": "M000904001",
    "REV_NAMES": ["매출액", "매출액(천원)"],
    "OP_CODE": None,                       # None 이면 이름으로 자동 탐색
    "OP_NAMES": ["영업이익", "영업이익(천원)", "영업이익(손실)", "영업이익(손실)(천원)"],
    "START": "2008-01-01",
    # 예측
    "HORIZON": 8,
    "METHOD": "AUTO",                      # AUTO / ENS / WGT / BEST / TS / REG
    "USE_SARIMA": False,                   # True 면 시계열에 SARIMA 추가 (전 종목은 오래 걸림)
    "WINDOW": 28,                          # 적합에 쓰는 최근 분기 수
    "MIN_OBS": 24,
    # 백테스트
    "BT_ORIGINS": 16,                      # 되돌아가는 시점 수
    "BT_EVAL": 8,                          # 그중 방법 비교에 쓰는 최근 시점 수
    "BT_MIN_TRAIN": 16,
    "MIN_PAST_ERR": 8,                     # 가중치 계산에 필요한 최소 과거 오차 수
    "ERR_CAP": 0.50,                       # 오차 한 건의 상한 (0.5 = 50%p)
    # 대상 기준
    "MIN_TTM_REV": 1.0e7,                  # 최근 4분기 매출 하한 (천원). 1.0e7 = 100억원
    "MAX_MEDIAN_RATIO": 1.5,               # 최근 5년 영업비용률 중앙값이 이보다 크면 제외
    "MAX_STALE_Q": 2,                      # 최신 실적이 시장보다 이 분기 수 넘게 늦으면 제외
    "MAX_REV_FC_RATIO": 10.0,              # 매출예측 4분기 합 / 최근 4분기 합 상한
    "EXCLUDE_FINANCIAL": True,
    "FINANCIAL_REGEX": r"은행|금융|증권|보험|화재|캐피탈|저축|생명$|카드$|신한지주|인베스트먼트|창투|스팩|리츠",
}

BASE_TS = ["SNAIVE", "ETS", "MR"]
BASE_REG = ["REG_LN", "REG_FIX", "REG_LEV"]
COMBOS = ["TS", "REG", "ENS", "WGT", "BEST"]
LABEL = {
    "SNAIVE": "전년 동기 그대로", "ETS": "지수평활", "MR": "5년 평균 회귀", "SARIMA": "SARIMA",
    "REG_LN": "회귀 ln(매출)", "REG_FIX": "회귀 고정비/변동비", "REG_LEV": "회귀 영업레버리지",
    "TS": "시계열 묶음", "REG": "회귀 묶음", "ENS": "앙상블 (시계열+회귀 평균)",
    "WGT": "오차 가중 평균", "BEST": "종목별 최소오차 모형",
}


def cfg_with(**kw) -> Dict[str, Any]:
    """기본 설정을 복사해 일부만 바꾼다. 없는 이름은 오류."""
    bad = [k for k in kw if k not in CFG]
    if bad:
        raise KeyError(f"없는 설정 이름: {bad}")
    out = dict(CFG)
    out.update(kw)
    if out["METHOD"] not in ["AUTO"] + COMBOS:
        raise ValueError(f"METHOD 는 AUTO 또는 {COMBOS} 중 하나")
    return out


# =============================================================================
# 1. 자료 읽기
# =============================================================================
def ticker_body(t: Any) -> str:
    """'A005930' / '005930' / 5930 -> '005930'"""
    raw = f"{int(t):06d}" if isinstance(t, (int, np.integer)) else str(t).strip()
    return (raw[1:] if raw.upper().startswith("A") else raw).zfill(6)


def resolve_op_item(engine, cfg: Dict[str, Any], verbose: bool = True) -> Optional[str]:
    """영업이익 item_code 를 이름으로 찾는다. 후보를 출력해 확인할 수 있게 한다."""
    if cfg["OP_CODE"]:
        if verbose:
            print(f"[항목] 영업이익 = {cfg['OP_CODE']} (직접 지정)")
        return cfg["OP_CODE"]
    q = text(f"SELECT item_code, indicator, COUNT(*) AS n, MAX(date) AS last_date FROM {cfg['FS_TABLE']} "
             "WHERE indicator LIKE :p GROUP BY item_code, indicator")
    with engine.connect() as c:
        cat = pd.read_sql(q, c, params={"p": "%영업이익%"})
    if cat.empty:
        raise RuntimeError("DB 에 이름에 '영업이익' 이 들어간 항목이 없습니다. "
                           "DataGuide 적재 파일(IS 시트)에 영업이익이 있는지 확인하세요.")
    cat["name"] = cat["indicator"].astype(str).str.replace(r"\s+", "", regex=True)
    cat["code"] = cat["item_code"].fillna("").astype(str).str.strip()
    hit = cat[cat["name"].isin(cfg["OP_NAMES"])]
    if verbose:
        print("[항목] 이름에 '영업이익' 이 들어간 항목")
        print(cat[["code", "indicator", "n", "last_date"]].to_string(index=False))
    if hit.empty:
        raise RuntimeError("영업이익 항목을 자동으로 정하지 못했습니다. 위 목록에서 고른 코드를 OP_CODE 에 적으세요.")
    coded = hit[hit["code"] != ""].groupby("code")["n"].sum().sort_values(ascending=False)
    code = str(coded.index[0]) if len(coded) else None
    if verbose:
        print(f"[항목] 영업이익 = {code or '(코드 없음, 이름으로 조회)'}")
        if len(coded) > 1:
            print(f"       후보 코드가 {len(coded)}개라 행이 가장 많은 것을 썼습니다: {dict(coded)}")
    return code


def _read_item(engine, cfg, code, names, tickers) -> pd.DataFrame:
    where = ["TRIM(indicator) IN :names"]
    params: Dict[str, Any] = {"names": list(names), "start": cfg["START"]}
    if code:
        where.append("item_code = :code")
        params["code"] = code
    sql = (f"SELECT date, ticker, company_name, market, item_code, value FROM {cfg['FS_TABLE']} "
           f"WHERE ({' OR '.join(where)}) AND value IS NOT NULL AND date >= :start")
    binds = [bindparam("names", expanding=True)]
    if tickers:
        params["tk"] = sorted({v for t in tickers for v in (ticker_body(t), "A" + ticker_body(t))})
        sql += " AND ticker IN :tk"
        binds.append(bindparam("tk", expanding=True))
    with engine.connect() as c:
        d = pd.read_sql(text(sql).bindparams(*binds), c, params=params)
    if d.empty:
        return d
    d["tk"] = d["ticker"].map(ticker_body)
    d["date"] = pd.to_datetime(d["date"])
    d["per"] = d["date"].dt.to_period("Q")
    d["value"] = pd.to_numeric(d["value"], errors="coerce")
    d["pri"] = (d["item_code"].fillna("").astype(str).str.strip() == (code or "")).astype(int)
    return (d.dropna(subset=["value"]).sort_values(["tk", "per", "pri", "date"])
             .drop_duplicates(["tk", "per"], keep="last"))


def load_actual(engine, cfg: Dict[str, Any], tickers: Optional[Sequence] = None, verbose: bool = True) -> pd.DataFrame:
    """분기 매출액과 영업이익. 반환: tk, name, market, per, rev, op (천원)"""
    op_code = resolve_op_item(engine, cfg, verbose)
    rev = _read_item(engine, cfg, cfg["REV_CODE"], cfg["REV_NAMES"], tickers)
    op = _read_item(engine, cfg, op_code, cfg["OP_NAMES"], tickers)
    if rev.empty or op.empty:
        raise RuntimeError(f"자료가 없습니다 (매출 {len(rev)}행, 영업이익 {len(op)}행)")
    d = rev[["tk", "per", "company_name", "market", "value"]].rename(columns={"value": "rev", "company_name": "name"})
    d = d.merge(op[["tk", "per", "value"]].rename(columns={"value": "op"}), on=["tk", "per"], how="left")
    d = d.sort_values(["tk", "per"]).reset_index(drop=True)
    med = float((d["op"].abs() / d["rev"].where(d["rev"] > 0)).median())
    if verbose:
        print(f"[자료] {d['tk'].nunique():,}종목  {d['per'].min()} ~ {d['per'].max()}  "
              f"|영업이익/매출| 중앙값 {med:.1%}")
    if not 0.005 < med < 0.5:
        print("[경고] 영업이익과 매출의 단위가 다를 수 있습니다. 위 중앙값이 보통 3~10% 여야 합니다.")
    return d


def load_rev_forecast(engine, cfg: Dict[str, Any], tickers: Optional[Sequence] = None,
                      verbose: bool = True) -> pd.DataFrame:
    """종목별 최신 실행분 매출 예측. 티커 형식(A 접두사) 혼재에 안전. 반환: tk, per, rev_fc, run_date"""
    sql = f"SELECT date, ticker, value, updated_at FROM {cfg['REV_FC_TABLE']} WHERE indicator = :m"
    params: Dict[str, Any] = {"m": cfg["REV_FC_MODEL"]}
    q = text(sql)
    if tickers:
        params["tk"] = sorted({v for t in tickers for v in (ticker_body(t), "A" + ticker_body(t))})
        q = text(sql + " AND ticker IN :tk").bindparams(bindparam("tk", expanding=True))
    with engine.connect() as c:
        d = pd.read_sql(q, c, params=params)
    cols = ["tk", "per", "rev_fc", "run_date"]
    if d.empty:
        print(f"[경고] 매출 예측({cfg['REV_FC_MODEL']})이 없습니다. 간이 매출 예측으로 대신합니다.")
        return pd.DataFrame(columns=cols)
    d["tk"] = d["ticker"].map(ticker_body)
    d["ts"] = pd.to_datetime(d["updated_at"])
    d["run_date"] = d["ts"].dt.normalize()
    d = d[d["run_date"] == d.groupby("tk")["run_date"].transform("max")]
    d["per"] = pd.to_datetime(d["date"]).dt.to_period("Q")
    d["rev_fc"] = pd.to_numeric(d["value"], errors="coerce")
    d = d.sort_values(["tk", "per", "ts"]).drop_duplicates(["tk", "per"], keep="last")
    if verbose:
        print(f"[매출예측] {d['tk'].nunique():,}종목  모델 {cfg['REV_FC_MODEL']}  "
              f"실행일 {d['run_date'].min():%Y-%m-%d} ~ {d['run_date'].max():%Y-%m-%d}")
    return d[cols].reset_index(drop=True)


# =============================================================================
# 2. 전처리
# =============================================================================
def _despike(r: np.ndarray) -> np.ndarray:
    """한 분기만 튄 값(일회성 비용 등)을 앞뒤 5분기 중앙값으로 바꾼다. 맨 끝 2개는 건드리지 않는다."""
    n = len(r)
    if n < 9:
        return r.copy()
    med = np.array([np.median(r[max(0, i - 2):i + 3]) for i in range(n)])
    dev = r - med
    lim = max(5 * 1.4826 * np.median(np.abs(dev)), 0.05)
    out = r.copy()
    m = np.abs(dev) > lim
    m[-2:] = False
    out[m] = med[m]
    return out


def _seasonal(x: np.ndarray, pos: np.ndarray) -> np.ndarray:
    """가법 계절지수 4개. 계절성이 약하면 0 쪽으로 줄인다."""
    n = len(x)
    s = np.zeros(4)
    if n < 12:
        return s
    ma = np.convolve(x, [0.125, 0.25, 0.25, 0.25, 0.125], "valid")
    d, p = x[2:n - 2] - ma, pos[2:n - 2]
    g = [d[p == k] for k in range(4)]
    if min(len(v) for v in g) < 2:
        return s
    m = np.array([np.median(v) for v in g])
    within = np.mean([np.mean((v - np.mean(v)) ** 2) for v in g])
    between = np.mean([len(v) for v in g]) * np.var([np.mean(v) for v in g], ddof=1)
    shrink = max(0.0, 1 - within / between) if between > 0 else 0.0
    m = m - m.mean()
    return m * shrink


def proxy_revenue(rev: np.ndarray, H: int) -> np.ndarray:
    """간이 매출 예측: 전년 동기 x 최근 4분기 성장률 (멀수록 성장률을 줄임). 백테스트와 결측 보완용."""
    hist = list(rev)
    base = rev[-8:-4].sum()
    g = np.clip(rev[-4:].sum() / base - 1, -0.3, 0.5) if base > 0 else 0.0
    for h in range(H):
        hist.append(hist[-4] * (1 + g * 0.85 ** h))
    return np.array(hist[-H:])


# =============================================================================
# 3. 기본 모형 (모두 영업비용률의 1~H 분기 앞 값을 돌려준다)
# =============================================================================
def _f_ets(sa: np.ndarray, H: int) -> np.ndarray:
    best, lev = np.inf, sa[-1]
    for a in (0.1, 0.2, 0.3, 0.45, 0.6, 0.8, 1.0):
        l, sse = sa[:4].mean(), 0.0
        for i, v in enumerate(sa):
            e = v - l
            if i >= 4:
                sse += e * e
            l += a * e
        if sse < best:
            best, lev = sse, l
    return np.full(H, lev)


def _f_mr(sa: np.ndarray, H: int) -> np.ndarray:
    w = sa[-20:]
    mu = np.median(w)
    d = w - mu
    den = float(np.dot(d[:-1], d[:-1]))
    phi = float(np.clip(np.dot(d[1:], d[:-1]) / den, 0.0, 0.97)) if den > 0 else 0.0
    now = np.mean(sa[-2:]) - mu
    return mu + now * phi ** np.arange(1, H + 1)


def _f_sarima(x: np.ndarray, H: int) -> np.ndarray:
    from statsmodels.tsa.statespace.sarimax import SARIMAX
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = SARIMAX(x, order=(1, 0, 0), seasonal_order=(0, 1, 1, 4),
                      enforce_stationarity=True, enforce_invertibility=True).fit(disp=False, maxiter=60)
        return np.asarray(res.forecast(H), dtype=float)


def _wls(x: np.ndarray, y: np.ndarray, w: np.ndarray) -> Tuple[float, float, float]:
    """가중 단순회귀. 기울기는 t값이 작을수록 0 쪽으로 줄인다. 반환: 절편, 기울기, t값"""
    W = w.sum()
    mx, my = (w * x).sum() / W, (w * y).sum() / W
    sxx = (w * (x - mx) ** 2).sum()
    if sxx <= 1e-14:
        return my, 0.0, 0.0
    b = (w * (x - mx) * (y - my)).sum() / sxx
    e = y - my - b * (x - mx)
    neff = W ** 2 / (w ** 2).sum()
    s2 = (w * e ** 2).sum() / W * neff / max(neff - 2, 1)
    se = np.sqrt(max(s2 * W / sxx / neff, 1e-18))
    t = b / se
    b *= t * t / (1 + t * t)
    return my - b * mx, b, float(t)


def _f_reg(sa: np.ndarray, z: np.ndarray, zf: np.ndarray) -> Tuple[np.ndarray, Dict[str, float]]:
    """sa = a + b z + e. 마지막 잔차는 분기마다 줄어들며 이어진다."""
    n = len(sa)
    w = 0.5 ** ((n - 1 - np.arange(n)) / 12.0)
    a, b, t = _wls(z, sa, w)
    e = sa - a - b * z
    den = float(np.dot(e[:-1], e[:-1]))
    rho = float(np.clip(np.dot(e[1:], e[:-1]) / den, 0.0, 0.95)) if den > 0 else 0.0
    zz = np.clip(zf, z.min() - 0.5 * np.ptp(z), z.max() + 0.5 * np.ptp(z))      # 지나친 외삽 제한
    f = a + b * zz + np.mean(e[-2:]) * rho ** np.arange(1, len(zf) + 1)
    return f, {"a": a, "b": b, "t": t}


def base_forecasts(ratio: np.ndarray, rev: np.ndarray, rev_f: np.ndarray, cfg: Dict[str, Any],
                   coef: Optional[dict] = None) -> Dict[str, np.ndarray]:
    """한 시점의 기본 모형 예측. ratio 와 rev 는 연속 분기, rev_f 는 미래 매출."""
    H, W = len(rev_f), cfg["WINDOW"]
    pos_all = np.arange(len(ratio)) % 4
    x, v, pos = _despike(ratio[-W:]), rev[-W:], pos_all[-W:]
    fpos = (len(ratio) + np.arange(H)) % 4
    s = _seasonal(x, pos)
    sa, sf = x - s[pos], s[fpos]
    out: Dict[str, np.ndarray] = {}
    out["SNAIVE"] = np.array([x[-4 + (h % 4)] for h in range(H)])
    out["ETS"] = _f_ets(sa, H) + sf
    out["MR"] = _f_mr(sa, H) + sf
    if cfg["USE_SARIMA"]:
        try:
            out["SARIMA"] = _f_sarima(x, H)
        except Exception:
            out["SARIMA"] = out["ETS"].copy()

    lv, lf = np.log(v), np.log(np.maximum(rev_f, 1.0))
    f, c1 = _f_reg(sa, lv, lf)
    out["REG_LN"] = f + sf
    scale = np.exp(lv.mean())
    f, c2 = _f_reg(sa, scale / v, scale / np.maximum(rev_f, 1.0))
    out["REG_FIX"] = f + sf
    dr, dl = x[4:] - x[:-4], lv[4:] - lv[:-4]
    n = len(dr)
    w = 0.5 ** ((n - 1 - np.arange(n)) / 12.0)
    _, b, t3 = _wls(dl, dr, w)
    rr, ll = list(x), list(lv) + list(lf)
    for h in range(H):
        i = len(rr)
        rr.append(rr[i - 4] + b * np.clip(ll[i] - ll[i - 4], -0.7, 0.7))
    out["REG_LEV"] = np.array(rr[-H:])

    lo, hi = x.min(), x.max()
    pad = max(0.5 * np.std(x), 0.01)
    for k in out:
        out[k] = np.clip(np.where(np.isfinite(out[k]), out[k], x[-4:].mean()), max(lo - pad, 0.01), hi + pad)
    if coef is not None:
        coef.update({"b_ln": c1["b"], "t_ln": c1["t"], "fixed": c2["b"] * scale, "var": c2["a"], "t_fix": c2["t"],
                     "b_lev": b, "t_lev": t3})
    return out


def _base_names(cfg) -> Tuple[List[str], List[str]]:
    return BASE_TS + (["SARIMA"] if cfg["USE_SARIMA"] else []), list(BASE_REG)


def combine(base: Dict[str, np.ndarray], past: Optional[Dict[str, np.ndarray]], cfg) -> Tuple[Dict[str, np.ndarray], dict]:
    """기본 모형 -> 결합 방법. past = {모형: 과거 오차 배열}"""
    ts, rg = _base_names(cfg)
    names = ts + rg
    out = {"TS": np.median([base[k] for k in ts], axis=0), "REG": np.median([base[k] for k in rg], axis=0)}
    out["ENS"] = (out["TS"] + out["REG"]) / 2
    if past is None or len(past[names[0]]) < cfg["MIN_PAST_ERR"]:
        w = np.full(len(names), 1.0 / len(names))
        best = None
    else:
        mse = np.array([np.mean(past[k] ** 2) for k in names]) + 1e-8
        w = 1 / mse
        w = 0.5 * w / w.sum() + 0.5 / len(names)                                # 균등 가중과 반씩 섞어 과적합 방지
        best = names[int(np.argmin([np.mean(np.abs(past[k])) for k in names]))]
    M = np.array([base[k] for k in names])
    out["WGT"] = (w[:, None] * M).sum(axis=0)
    out["BEST"] = base[best] if best else out["ENS"]
    return out, {"weights": dict(zip(names, w)), "best": best}


# =============================================================================
# 4. 종목별 백테스트와 예측
# =============================================================================
def _prep_ticker(g: pd.DataFrame, cfg, market_last) -> Tuple[Optional[dict], str]:
    """연속 분기 구간을 뽑고 대상 여부를 정한다."""
    g = g.sort_values("per")
    ok = g[(g["rev"] > 0) & g["op"].notna()]
    if ok.empty:
        return None, "매출 또는 영업이익 없음"
    o = ok["per"].map(lambda p: p.ordinal).to_numpy()
    cut = np.where(np.diff(o) != 1)[0]
    blk = ok.iloc[(cut[-1] + 1 if len(cut) else 0):]
    last = blk["per"].iloc[-1]
    if (market_last - last).n > cfg["MAX_STALE_Q"]:
        return None, f"최신 실적이 오래됨 ({last})"
    if len(blk) < cfg["MIN_OBS"]:
        return None, f"연속 분기 부족 (< {cfg['MIN_OBS']})"
    rev, op = blk["rev"].to_numpy(float), blk["op"].to_numpy(float)
    ratio = (rev - op) / rev
    if rev[-4:].sum() < cfg["MIN_TTM_REV"]:
        return None, "최근 4분기 매출이 기준 미만"
    if np.median(ratio[-20:]) > cfg["MAX_MEDIAN_RATIO"]:
        return None, "영업비용률이 지나치게 큼 (매출보다 비용이 훨씬 많음)"
    later = {p: v for p, v in zip(g["per"], g["rev"]) if p > last and v > 0}
    return {"rev": rev, "op": op, "ratio": ratio, "per": list(blk["per"]), "last": last, "rev_later": later}, ""


def backtest_ticker(ratio: np.ndarray, rev: np.ndarray, cfg) -> Tuple[pd.DataFrame, Optional[Dict[str, np.ndarray]]]:
    """과거 여러 시점에서 예측해 본 오차. 반환: (비교용 오차표, 전체 기본모형 오차)"""
    n, H = len(ratio), cfg["HORIZON"]
    ts, rg = _base_names(cfg)
    names = ts + rg
    first = max(cfg["BT_MIN_TRAIN"], n - cfg["BT_ORIGINS"])
    recs: List[Tuple[int, int, Dict[str, float]]] = []            # (목표 위치, h, 기본모형 오차)
    rows = []
    cap = cfg["ERR_CAP"]
    for o in range(first, n):                                     # o = 그 시점에 아는 분기 수
        h_max = min(H, n - o)
        b = base_forecasts(ratio[:o], rev[:o], proxy_revenue(rev[:o], h_max), cfg)
        known = [e for tpos, _, e in recs if tpos < o]
        past = {k: np.array([e[k] for e in known]) for k in names} if known else None
        c, _ = combine(b, past, cfg)
        act = ratio[o:o + h_max]
        if o >= n - cfg["BT_EVAL"]:
            for h in range(h_max):
                rows.append([o, h + 1] + [float(np.clip(m[k][h] - act[h], -cap, cap))
                                          for m, ks in ((b, names), (c, COMBOS)) for k in ks])
        for h in range(h_max):
            recs.append((o + h, h + 1, {k: float(np.clip(b[k][h] - act[h], -cap, cap)) for k in names}))
    past_all = {k: np.array([e[k] for _, _, e in recs]) for k in names} if recs else None
    return pd.DataFrame(rows, columns=["origin", "h"] + names + COMBOS), past_all


def _future_revenue(p: dict, fc: Optional[pd.DataFrame], cfg) -> Tuple[np.ndarray, List[str], List[str]]:
    """미래 매출: 이미 발표된 매출 > DB 매출예측 > 간이 예측"""
    H = cfg["HORIZON"]
    pers = [p["last"] + i for i in range(1, H + 1)]
    known = dict(p["rev_later"])
    fcd = {} if fc is None or fc.empty else {a: b for a, b in zip(fc["per"], fc["rev_fc"]) if np.isfinite(b) and b > 0}
    vals, src, flags = [], [], []
    for q in pers:
        if q in known:
            vals.append(known[q]); src.append("발표 매출")
        elif q in fcd:
            vals.append(fcd[q]); src.append("매출예측")
        else:
            break
    if vals:
        m = min(len(vals), 4)
        r = np.sum(vals[:m]) / max(p["rev"][-4:].sum() * m / 4, 1.0)
        if r > cfg["MAX_REV_FC_RATIO"] or r < 1 / cfg["MAX_REV_FC_RATIO"]:
            vals, src = [], []
            flags.append("매출예측 발산으로 간이예측 사용")
    if not vals:
        if not flags:
            flags.append("매출예측 없어 간이예측 사용")
        return proxy_revenue(p["rev"], H), ["간이예측"] * H, flags
    if len(vals) < H:
        flags.append(f"매출예측이 {len(vals)}분기까지만 있음")
    return np.array(vals, dtype=float), src, flags


def compare_methods(bt: pd.DataFrame) -> pd.DataFrame:
    """전 종목 백테스트 비교표. 오차 단위는 %p. 종목마다 평균 절대오차를 구한 뒤 종목 간 중앙값과 평균."""
    m = [c for c in bt.columns if c not in ("tk", "origin", "h")]
    a = bt.copy()
    a[m] = a[m].abs() * 100
    allh = a.groupby("tk")[m].mean()
    n4, f4 = a[a["h"] <= 4].groupby("tk")[m].mean(), a[a["h"] > 4].groupby("tk")[m].mean()
    out = pd.DataFrame({
        "방법": [LABEL[k] for k in m],
        "구분": ["결합" if k in COMBOS else "단일 모형" for k in m],
        "오차_중앙값(%p)": allh.median(),
        "오차_평균(%p)": allh.mean(),
        "1~4분기 앞(%p)": n4.median(),
        "5~8분기 앞(%p)": f4.median(),
        "전년동기보다 나은 종목(%)": [np.nan if k == "SNAIVE" else (allh[k] < allh["SNAIVE"]).mean() * 100 for k in m],
    }, index=m)
    return out.sort_values("오차_중앙값(%p)")


def run_forecast(engine, cfg: Dict[str, Any], tickers: Optional[Sequence] = None, verbose: bool = True,
                 progress: bool = True) -> Dict[str, Any]:
    """전체 실행. 반환 dict: quarterly, yearly, summary, comparison, excluded, backtest, method, series"""
    act = load_actual(engine, cfg, tickers, verbose)
    rfc = load_rev_forecast(engine, cfg, tickers, verbose)
    fc_by = {k: v for k, v in rfc.groupby("tk")} if len(rfc) else {}
    cnt = act[act["op"].notna()].groupby("per")["tk"].nunique()
    market_last = cnt[cnt >= max(1, 0.3 * cnt.max())].index.max()
    if tickers:                                                   # 일부 종목만 볼 때는 오늘 날짜 기준
        market_last = max(market_last, pd.Period(_dt.date.today(), "Q") - 2)

    groups = list(act.groupby("tk"))
    it = groups
    if progress and len(groups) > 20:
        try:
            from tqdm import tqdm
            it = tqdm(groups, desc="영업비용률 예측", ncols=90)
        except ImportError:
            pass
    store, excl, bts = {}, [], []
    for tk, g in it:
        name = str(g["name"].dropna().iloc[-1]) if g["name"].notna().any() else ""
        market = str(g["market"].dropna().iloc[-1]) if g["market"].notna().any() else ""
        if cfg["EXCLUDE_FINANCIAL"] and re.search(cfg["FINANCIAL_REGEX"], name):
            excl.append((tk, name, "금융업 (영업비용률의 의미가 다름)")); continue
        p, why = _prep_ticker(g, cfg, market_last)
        if p is None:
            excl.append((tk, name, why)); continue
        try:
            rf, src, flags = _future_revenue(p, fc_by.get(tk), cfg)
            err, past = backtest_ticker(p["ratio"], p["rev"], cfg)
            coef: Dict[str, float] = {}
            base = base_forecasts(p["ratio"], p["rev"], rf, cfg, coef)
            comb, info = combine(base, past, cfg)
        except Exception as e:                                    # 한 종목 오류로 전체가 멈추지 않게 하고 이유를 남긴다
            excl.append((tk, name, f"계산 오류: {type(e).__name__} {e}")); continue
        err.insert(0, "tk", tk)
        bts.append(err)
        store[tk] = dict(p, name=name, market=market, rev_f=rf, src=src, flags=flags, base=base, comb=comb,
                         info=info, coef=coef, err=err)
    excluded = pd.DataFrame(excl, columns=["ticker", "종목명", "제외 사유"])
    if not store:
        print(excluded.to_string(index=False))
        raise RuntimeError("예측할 수 있는 종목이 없습니다. 위 제외 사유를 확인하세요.")

    bt = pd.concat(bts, ignore_index=True)
    comp = compare_methods(bt)
    if cfg["METHOD"] == "AUTO":
        c = comp.loc[COMBOS, "오차_중앙값(%p)"]
        method = str(c.idxmin())
        if len(store) < 30:
            method = "ENS"
            print(f"[방법] 종목이 {len(store)}개뿐이라 자동 선택 대신 앙상블을 씁니다 "
                  "(전 종목 결과를 보고 METHOD 를 정해 두면 그대로 적용됩니다)")
    else:
        method = cfg["METHOD"]

    qrows, srows = [], []
    for tk, s in store.items():
        m = s["comb"][method]
        e = s["err"][method].abs()
        near, far = e[s["err"]["h"] <= 4], e[s["err"]["h"] > 4]
        b1 = float(np.quantile(near, 0.8)) if len(near) else np.nan
        b2 = max(float(np.quantile(far, 0.8)), b1) if len(far) else b1
        for i, r in enumerate(m):
            band = b1 if i < 4 else b2
            row = {"ticker": tk, "종목명": s["name"], "분기": s["last"] + i + 1, "h": i + 1,
                   "매출예측": s["rev_f"][i], "매출출처": s["src"][i], "영업비용률": r, "영업이익률": 1 - r,
                   "영업이익률_하한": 1 - r - band, "영업이익률_상한": 1 - r + band,
                   "영업비용": s["rev_f"][i] * r, "영업이익": s["rev_f"][i] * (1 - r)}
            for k, v in {**s["base"], **s["comb"]}.items():
                row["비용률_" + k] = v[i]
            qrows.append(row)
        k4 = min(4, len(m))
        r_fc, o_fc = s["rev_f"][:k4].sum(), (s["rev_f"][:k4] * (1 - m[:k4])).sum()
        r0, o0 = s["rev"][-4:].sum(), s["op"][-4:].sum()
        srows.append({
            "ticker": tk, "종목명": s["name"], "시장": s["market"], "최근실적": str(s["last"]),
            "최근4Q_매출": r0, "최근4Q_영업이익": o0, "최근4Q_영업이익률": o0 / r0,
            "향후4Q_매출": r_fc if k4 == 4 else np.nan, "향후4Q_영업이익": o_fc if k4 == 4 else np.nan,
            "향후4Q_영업이익률": o_fc / r_fc if k4 == 4 else np.nan,
            "이익률_변화(%p)": (o_fc / r_fc - o0 / r0) * 100 if k4 == 4 else np.nan,
            "과거오차_1~4Q(%p)": near.mean() * 100, "과거오차_5~8Q(%p)": far.mean() * 100,
            "종목별_최소오차모형": LABEL.get(s["info"]["best"], ""),
            "매출10%증가시_비용률변화(%p)": s["coef"]["b_lev"] * np.log(1.1) * 100, "레버리지_t값": s["coef"]["t_lev"],
            "매출예측출처": s["src"][0], "비고": ", ".join(s["flags"]),
        })
    quarterly, summary = pd.DataFrame(qrows), pd.DataFrame(srows)
    res = {"quarterly": quarterly, "summary": summary, "comparison": comp, "excluded": excluded, "backtest": bt,
           "method": method, "series": store, "cfg": cfg, "market_last": market_last}
    res["yearly"] = yearly_table(res)
    if verbose:
        print(f"\n[결과] 예측 {len(store):,}종목 / 제외 {len(excluded):,}종목 / 기준 분기 {market_last}")
        print(f"[방법] {method} = {LABEL[method]}" + ("  (AUTO 선택)" if cfg["METHOD"] == "AUTO" else ""))
        c = comp["오차_중앙값(%p)"]
        if method != "ENS" and c["ENS"] <= c[method] * 1.03:
            print(f"       앙상블과의 오차 차이가 작습니다 ({method} {c[method]:.2f}%p, ENS {c['ENS']:.2f}%p). "
                  "앙상블을 써도 결과는 비슷합니다.")
        if len(excluded):
            r = excluded["제외 사유"].str.replace(r"\s*\(\d{4}Q\d\)$", "", regex=True).value_counts()
            print("[제외 사유]\n" + "\n".join(f"  {k}: {v}" for k, v in r.items()))
    return res


def yearly_table(res: Dict[str, Any]) -> pd.DataFrame:
    """회계연도 합계. 발표된 분기는 실적, 나머지는 예측. 4개 분기가 다 있는 해만. 12월 결산 기준."""
    rows = []
    for tk, s in res["series"].items():
        m = s["comb"][res["method"]]
        d = pd.DataFrame({"per": s["per"] + [s["last"] + i + 1 for i in range(len(m))],
                          "rev": np.r_[s["rev"], s["rev_f"]], "op": np.r_[s["op"], s["rev_f"] * (1 - m)],
                          "f": np.r_[np.zeros(len(s["rev"])), np.ones(len(m))]})
        d["year"] = [p.year for p in d["per"]]
        y = d.groupby("year").agg(rev=("rev", "sum"), op=("op", "sum"), n=("rev", "size"), f=("f", "sum"))
        y = y[(y["n"] == 4) & (y.index >= s["last"].year - 3)]
        for yr, r in y.iterrows():
            g = y["rev"].get(yr - 1, np.nan)
            rows.append({"ticker": tk, "종목명": s["name"], "연도": int(yr), "구성": f"실적 {4 - int(r.f)} + 예측 {int(r.f)}",
                         "매출": r.rev, "매출증가율": r.rev / g - 1 if g and np.isfinite(g) else np.nan,
                         "영업비용": r.rev - r.op, "영업비용률": 1 - r.op / r.rev, "영업이익": r.op, "영업이익률": r.op / r.rev})
    return pd.DataFrame(rows)


# =============================================================================
# 5. 저장
# =============================================================================
def unique_path(path: Path) -> Path:
    i, p = 1, path
    while p.exists():
        p = path.with_name(f"{path.stem}_{i}{path.suffix}")
        i += 1
    return p


def save_excel(res: Dict[str, Any], out_dir) -> Path:
    """금액은 억원, 비율은 % 서식."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = unique_path(out / f"korea_opm_forecast_{res['method']}_{_dt.date.today():%Y%m%d}.xlsx")
    money = {"최근4Q_매출", "최근4Q_영업이익", "향후4Q_매출", "향후4Q_영업이익", "매출예측", "영업비용", "영업이익", "매출"}
    cfg = res["cfg"]
    meta = pd.DataFrame([("작성일", str(_dt.date.today())), ("엔진", ENGINE_VERSION), ("금액 단위", "억원"),
                         ("사용한 방법", f"{res['method']} {LABEL[res['method']]}"), ("기준 분기", str(res["market_last"])),
                         ("매출예측 모델", cfg["REV_FC_MODEL"]), ("영업비용률", "(매출액 - 영업이익) / 매출액"),
                         ("상한, 하한", "과거 백테스트 절대오차의 80% 지점. 앞으로도 80%가 들어온다는 보장은 아님"),
                         ("백테스트 매출", "실제 매출이 아니라 그 시점의 간이 매출 예측을 사용")], columns=["항목", "내용"])
    comp = res["comparison"].reset_index().rename(columns={"index": "코드"})
    sheets = [("summary", res["summary"]), ("yearly", res["yearly"]), ("quarterly", res["quarterly"]),
              ("method_compare", comp), ("excluded", res["excluded"]), ("meta", meta)]
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        for nm, df in sheets:
            d = df.copy()
            for c in d.columns:
                if c in money:
                    d[c] = d[c] / 1e5
                if d[c].dtype.name.startswith("period"):
                    d[c] = d[c].astype(str)
            d.to_excel(w, sheet_name=nm, index=False)
            ws = w.sheets[nm]
            ws.freeze_panes = "C2" if nm in ("summary", "yearly", "quarterly") else "A2"
            for j, c in enumerate(d.columns, 1):
                h = ws.cell(1, j)
                h.font, h.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="003876")
                L = get_column_letter(j)
                ws.column_dimensions[L].width = 60 if c in ("내용", "제외 사유", "비고") else max(11, min(26, len(str(c)) * 1.7 + 2))
                if nm in ("meta", "excluded"):
                    continue
                fmt = ("#,##0" if c in money else "0.0%" if c in ("매출증가율",) or
                       (("비용률" in c or "이익률" in c) and "%p" not in c) else
                       "0.00" if d[c].dtype.kind == "f" else None)
                if fmt:
                    for cell in ws[L][1:]:
                        cell.number_format = fmt
            ws.auto_filter.ref = ws.dimensions
    print(f"[저장] {path}")
    return path


DDL = """
CREATE TABLE IF NOT EXISTS kr_opm_forecast_quarterly (
    ticker            VARCHAR(20) NOT NULL,
    basis_period_end  DATE        NOT NULL,
    target_period_end DATE        NOT NULL,
    freq              CHAR(1)     NOT NULL,
    horizon           INT         NOT NULL,
    model             VARCHAR(20) NOT NULL,
    opex_ratio        DOUBLE,
    opm               DOUBLE,
    opm_lower         DOUBLE,
    opm_upper         DOUBLE,
    revenue_fc        DOUBLE,
    op_income_fc      DOUBLE,
    unit              VARCHAR(10),
    engine            VARCHAR(60),
    forecast_at       DATE        NOT NULL,
    PRIMARY KEY (ticker, target_period_end, model, forecast_at)
)"""


def save_db(res: Dict[str, Any], engine) -> int:
    """새 표 kr_opm_forecast_quarterly 에만 저장한다. 실행일별로 쌓이고, 같은 날 다시 돌리면 그날 것만 바뀐다."""
    q, today = res["quarterly"], _dt.date.today()
    f = lambda v: float(v) if pd.notna(v) else None
    rows = []
    for r in q.to_dict("records"):
        end = r["분기"].to_timestamp(how="end").date()
        basis = (r["분기"] - r["h"]).to_timestamp(how="end").date()
        rows.append({"ticker": r["ticker"], "b": basis, "t": end, "h": int(r["h"]), "m": res["method"],
                     "r": f(r["영업비용률"]), "o": f(r["영업이익률"]), "lo": f(r["영업이익률_하한"]),
                     "hi": f(r["영업이익률_상한"]), "rev": f(r["매출예측"]), "op": f(r["영업이익"]), "e": ENGINE_VERSION, "d": today})
    ddl = DDL + (" ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci"
                 if engine.dialect.name in ("mysql", "mariadb") else "")
    ins = text("REPLACE INTO kr_opm_forecast_quarterly (ticker, basis_period_end, target_period_end, freq, horizon, model, "
               "opex_ratio, opm, opm_lower, opm_upper, revenue_fc, op_income_fc, unit, engine, forecast_at) "
               "VALUES (:ticker, :b, :t, 'Q', :h, :m, :r, :o, :lo, :hi, :rev, :op, '천원', :e, :d)")
    with engine.begin() as c:
        c.execute(text(ddl))
        for i in range(0, len(rows), 1000):
            c.execute(ins, rows[i:i + 1000])
    print(f"[DB] kr_opm_forecast_quarterly 에 {len(rows):,}행 저장 (실행일 {today}, 방법 {res['method']})")
    return len(rows)


# =============================================================================
# 6. 그림
# =============================================================================
def find_series(res, key) -> str:
    """종목코드 또는 종목명으로 찾는다."""
    b = ticker_body(key)
    if b in res["series"]:
        return b
    hit = [t for t, s in res["series"].items() if s["name"] == str(key).strip()]
    if hit:
        return hit[0]
    ex = res["excluded"]
    r = ex[(ex["ticker"] == b) | (ex["종목명"] == str(key).strip())]
    raise KeyError(f"{key}: " + (f"제외된 종목입니다. 사유: {r.iloc[0]['제외 사유']}" if len(r) else "자료에 없는 종목입니다."))


def plot_ticker(res: Dict[str, Any], key, n_hist: int = 24, save_to=None):
    """왼쪽: 영업이익률 실적과 예측 / 오른쪽: 매출과 영업비용률의 관계"""
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter
    tk = find_series(res, key)
    s, q = res["series"][tk], res["quarterly"]
    q = q[q["ticker"] == tk]
    navy, blue, sky, gray, red = "#003876", "#1565C0", "#42A5F5", "#8A94A0", "#C62828"
    h = 1 - s["ratio"][-n_hist:]
    lab = [str(p) for p in s["per"][-n_hist:]] + [str(p) for p in q["분기"]]
    x0, x1 = np.arange(len(h)), np.arange(len(h), len(h) + len(q))
    fig, ax = plt.subplots(1, 2, figsize=(15, 5.2), gridspec_kw={"width_ratios": [1.9, 1]})
    a = ax[0]
    a.plot(x0, h, color=navy, lw=2, marker="o", ms=3.5, label="실적")
    xx = np.r_[x0[-1], x1]
    a.fill_between(x1, q["영업이익률_하한"], q["영업이익률_상한"], color=sky, alpha=0.2, lw=0, label="과거 오차의 80% 범위")
    a.plot(xx, np.r_[h[-1], 1 - q["비용률_TS"]], color=gray, lw=1.3, ls="--", label="시계열 묶음")
    a.plot(xx, np.r_[h[-1], 1 - q["비용률_REG"]], color=gray, lw=1.3, ls=":", label="회귀 묶음")
    a.plot(xx, np.r_[h[-1], q["영업이익률"]], color=red, lw=2.2, marker="o", ms=4, label=f"예측: {LABEL[res['method']]}")
    a.axhline(0, color="#555555", lw=0.8)
    a.axvline(x0[-1] + 0.5, color="#BBBBBB", lw=0.8)
    a.set_xticks(np.arange(0, len(lab), 2))
    a.set_xticklabels(lab[::2], rotation=45, ha="right", fontsize=8.5)
    a.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    a.set_title(f"{s['name']} ({tk}) 분기 영업이익률", loc="left", fontweight="bold", color=navy)
    a.legend(frameon=False, fontsize=8.5, loc="best")
    b = ax[1]
    W = min(res["cfg"]["WINDOW"], len(s["rev"]))
    rv, rr = s["rev"][-W:] / 1e5, s["ratio"][-W:]
    b.scatter(rv, rr, color=blue, s=26, alpha=0.8, label=f"실적 (최근 {W}분기)")
    b.scatter(q["매출예측"] / 1e5, q["영업비용률"], color=red, s=30, marker="D", label="예측")
    g = np.linspace(min(rv.min(), q["매출예측"].min() / 1e5), max(rv.max(), q["매출예측"].max() / 1e5), 80)
    b.plot(g, s["coef"]["var"] + s["coef"]["fixed"] / (g * 1e5), color=gray, lw=1.6, label="회귀선 (고정비 + 변동비)")
    b.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    b.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    b.set_xlabel("분기 매출 (억원)")
    b.set_title("매출과 영업비용률", loc="left", fontweight="bold", color=navy)
    b.legend(frameon=False, fontsize=8.5)
    for z in ax:
        z.grid(axis="y", color="#E6E9ED", lw=0.8)
        z.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    if save_to:
        fig.savefig(save_to, dpi=130)
    return fig


def ticker_table(res: Dict[str, Any], key) -> pd.DataFrame:
    """한 종목 분기 예측 요약 (억원)"""
    tk = find_series(res, key)
    q = res["quarterly"]
    q = q[q["ticker"] == tk]
    return pd.DataFrame({
        "분기": q["분기"].astype(str), "매출(억원)": (q["매출예측"] / 1e5).round(0), "매출출처": q["매출출처"],
        "시계열 비용률(%)": (q["비용률_TS"] * 100).round(1), "회귀 비용률(%)": (q["비용률_REG"] * 100).round(1),
        "채택 비용률(%)": (q["영업비용률"] * 100).round(1), "영업이익률(%)": (q["영업이익률"] * 100).round(1),
        "하한(%)": (q["영업이익률_하한"] * 100).round(1), "상한(%)": (q["영업이익률_상한"] * 100).round(1),
        "영업이익(억원)": (q["영업이익"] / 1e5).round(0)}).reset_index(drop=True)
