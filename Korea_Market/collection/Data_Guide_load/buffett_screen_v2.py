"""
buffett_screen_v2.py

버핏 스크린 (Forward PBR 버전)
  1) 10년 평균 ROE 상위 20%  (10년 중 적자 2회 이하, 다우기술·다우데이타 제외)
       ROE = TTM 당기순이익 / 평균 자본총계((기초+기말)/2)
       10개 시점 = 최신 분기 L, L-4, ..., L-36 (롤링 10개 연도)
       * 테이블에 지배주주순이익·지배주주지분 항목이 없어 연결 전체 기준
  2) Forward PBR(FM30041450, korea_fw_valuation_from_DG) 이 자기 10년 월간 역사에서 하위 20%
       분위 = 과거 10년 값 중 현재값 이하인 비율
  3) 시가총액 1조 이상
       시총 = KSE_Price 최근 종가 x 발행주식수(S420004510 최신)
       종가가 Forward PBR 최신일보다 오래됐으면, 그 사이 Forward PBR 변화율로 보정 (BPS 는 천천히 변한다고 가정)
  4) 5년 매출 CAGR (TTM_L / TTM_{L-20}) 높은 순 상위 20

실행: python buffett_screen_v2.py   -> 결과 표 출력 + 엑셀 저장
DB 접속정보는 DATA/config.py 의 get_db_info() 를 쓰고, 출력하지 않는다.
Python 3.9 호환.
"""
import sys
from pathlib import Path
from typing import Dict

import numpy as np
import pandas as pd

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
from DATA.config import get_db_info, get_engine  # noqa: E402

OUT_DIR = Path(r"C:\Users\82108\OneDrive\INVESTMENT\한국주식\DataGuiude_fs_data")

FS_TABLE = "korea_fs_data_from_DG"
FW_TABLE = "korea_fw_valuation_from_DG"
CODES = {"revenue": "M000904001", "ni": "M001212450", "equity": "M001190380", "shares": "S420004510"}
FW_PB = "FM30041450"
EXCLUDE_NAMES = ("다우기술", "다우데이타")

P = dict(roe_years=10, roe_top=0.20, max_loss_years=2,
         pbr_years=10, pbr_pct_max=0.20, pbr_min_obs=60,
         min_mktcap=1e12, growth_years=5, top_n=20)


# ---------------------------------------------------------------------------
def load(eng) -> Dict[str, pd.DataFrame]:
    codes = list(CODES.values())
    ph = ",".join(["%s"] * len(codes))
    fs = pd.read_sql(f"SELECT date, ticker, company_name, market, item_code, value FROM {FS_TABLE} "
                     f"WHERE item_code IN ({ph}) AND date >= '2009-01-01'", eng, params=tuple(codes))
    fs["date"] = pd.to_datetime(fs["date"])
    fw = pd.read_sql(f"SELECT date, ticker, company_name, market, value FROM {FW_TABLE} WHERE item_code = %s",
                     eng, params=(FW_PB,))
    fw["date"] = pd.to_datetime(fw["date"])
    px_last = pd.read_sql("SELECT MAX(date) d FROM KSE_Price", eng)["d"].iloc[0]
    px = pd.read_sql("SELECT code, close FROM KSE_Price WHERE date = %s", eng, params=(px_last,))
    px["ticker"] = "A" + px["code"].astype(str).str.zfill(6)
    return {"fs": fs, "fw": fw, "px": px.set_index("ticker")["close"], "px_date": pd.Timestamp(px_last)}


def quarterly(fs: pd.DataFrame, code: str) -> pd.DataFrame:
    d = fs[(fs["item_code"] == code) & fs["date"].dt.month.isin([3, 6, 9, 12]) & (fs["date"].dt.day >= 25)].copy()
    d["q"] = d["date"].dt.to_period("Q")
    d = d.sort_values("date").drop_duplicates(["ticker", "q"], keep="last")
    w = d.pivot(index="q", columns="ticker", values="value").sort_index() * 1e3   # 천원 -> 원
    return w.reindex(pd.period_range(w.index.min(), w.index.max(), freq="Q"))


def run(data: Dict[str, pd.DataFrame], p: dict = P) -> Dict[str, object]:
    fs, fw = data["fs"], data["fw"]
    names = fs.sort_values("date").drop_duplicates("ticker", keep="last").set_index("ticker")[["company_name", "market"]]

    rev = quarterly(fs, CODES["revenue"]).rolling(4, min_periods=4).sum()
    ni = quarterly(fs, CODES["ni"]).rolling(4, min_periods=4).sum()
    eq = quarterly(fs, CODES["equity"])
    idx = rev.index.union(ni.index).union(eq.index)
    rev, ni, eq = rev.reindex(idx), ni.reindex(idx), eq.reindex(idx)

    cnt = rev.notna().sum(axis=1)
    L = cnt[cnt >= cnt.max() * 0.8].index.max()

    # ---- 1) ROE
    avg_eq = (eq + eq.shift(4)) / 2
    roe = (ni / avg_eq.where(avg_eq > 0)).clip(-1, 1)
    anchors = [L - 4 * k for k in range(p["roe_years"])][::-1]
    roe_panel = roe.reindex(anchors).T
    roe_panel.columns = [str(a) for a in anchors]
    ni_panel = ni.reindex(anchors).T
    uni = pd.DataFrame({
        "roe_avg": roe_panel.mean(axis=1), "roe_min": roe_panel.min(axis=1),
        "roe_latest": roe_panel.iloc[:, -1], "roe_n": roe_panel.notna().sum(axis=1),
        "loss_years": (ni_panel < 0).sum(axis=1),
        "ni_ttm": ni.loc[L], "equity": eq.loc[L],
    }).join(names)

    # ---- 4) 매출 성장
    base_q = L - 4 * p["growth_years"]
    r_now, r_base = rev.loc[L].reindex(uni.index), rev.loc[base_q].reindex(uni.index)
    ok = (r_now > 0) & (r_base > 0)
    uni["rev_ttm"] = r_now
    uni["rev_cagr"] = ((r_now / r_base) ** (1 / p["growth_years"]) - 1).where(ok)

    # ---- 2) Forward PBR 자기 역사 분위
    fw_last = fw["date"].max()
    h = fw[fw["date"] > fw_last - pd.DateOffset(years=p["pbr_years"])]
    rows = []
    for tk, g in h.groupby("ticker"):
        g = g.sort_values("date")
        if g["date"].iloc[-1] != fw_last:
            continue                                     # 최신 컨센서스 없음
        now, hist = g["value"].iloc[-1], g["value"].values
        # 종가 날짜 시점 Forward PBR (시총 보정용)
        at_px = g[g["date"] <= data["px_date"] + pd.Timedelta(days=3)]["value"]
        rows.append((tk, now, (hist <= now).mean(), np.median(hist), hist.min(), hist.max(), len(hist),
                     at_px.iloc[-1] if len(at_px) else np.nan))
    pb = pd.DataFrame(rows, columns=["ticker", "fpbr_now", "fpbr_pct", "fpbr_median", "fpbr_min", "fpbr_max",
                                     "fpbr_obs", "fpbr_at_px"]).set_index("ticker")
    uni = uni.join(pb)

    # ---- 3) 시가총액
    sh = fs[fs["item_code"] == CODES["shares"]].sort_values("date").groupby("ticker")["value"].last()
    uni["mktcap_px"] = data["px"].reindex(uni.index) * sh.reindex(uni.index)
    adj = (uni["fpbr_now"] / uni["fpbr_at_px"]).where(uni["fpbr_at_px"] > 0)
    uni["mktcap"] = uni["mktcap_px"] * adj.fillna(1.0)

    # ---- 단계별
    excl = uni["company_name"].fillna("").isin(EXCLUDE_NAMES)
    f0 = uni[(uni["roe_n"] >= p["roe_years"]) & ~excl]
    f0 = f0[f0["loss_years"] <= p["max_loss_years"]]
    roe_cut = f0["roe_avg"].quantile(1 - p["roe_top"])
    s1 = f0[f0["roe_avg"] >= roe_cut]
    s2 = s1[(s1["fpbr_obs"] >= p["pbr_min_obs"]) & (s1["fpbr_pct"] <= p["pbr_pct_max"])]
    s3 = s2[s2["mktcap"] >= p["min_mktcap"]]
    s4 = s3.dropna(subset=["rev_cagr"]).sort_values("rev_cagr", ascending=False)

    funnel = pd.DataFrame({"단계": [
        "전체 종목",
        f"ROE {p['roe_years']}년치 보유, 적자 {p['max_loss_years']}회 이하, 다우 2사 제외",
        f"1) ROE 10년 평균 상위 {int(p['roe_top']*100)}% (컷 {roe_cut:.1%})",
        f"   └ 그중 Forward PBR 데이터 있음 ({p['pbr_min_obs']}개월 이상, 최신값 보유)",
        f"2) Forward PBR 자기 10년 역사 하위 {int(p['pbr_pct_max']*100)}%",
        "3) 시가총액 1조 이상",
        f"4) 5년 매출성장률 상위 {p['top_n']}",
    ], "종목수": [len(uni), len(f0), len(s1), int((s1["fpbr_obs"] >= p["pbr_min_obs"]).sum()),
                len(s2), len(s3), min(p["top_n"], len(s4))]})
    return {"result": s4.head(p["top_n"]), "stage3": s4, "stage2": s2, "stage1": s1, "universe": uni,
            "funnel": funnel, "roe_panel": roe_panel, "L": L, "base_q": base_q, "roe_cut": roe_cut,
            "fw_last": fw_last, "px_date": data["px_date"]}


def pretty(r: pd.DataFrame) -> pd.DataFrame:
    o = pd.DataFrame({
        "기업명": r["company_name"], "시장": r["market"],
        "매출CAGR5y%": (r["rev_cagr"] * 100).round(1),
        "FwdPBR현재": r["fpbr_now"].round(2),
        "FwdPBR10y중앙": r["fpbr_median"].round(2),
        "FwdPBR10y최저": r["fpbr_min"].round(2),
        "FwdPBR10y최고": r["fpbr_max"].round(2),
        "FwdPBR역사분위%": (r["fpbr_pct"] * 100).round(1),
        "ROE10y평균%": (r["roe_avg"] * 100).round(1),
        "ROE최저%": (r["roe_min"] * 100).round(1),
        "ROE최근%": (r["roe_latest"] * 100).round(1),
        "적자연수": r["loss_years"].astype("Int64"),
        "시총(조)": (r["mktcap"] / 1e12).round(2),
        "TTM매출(억)": (r["rev_ttm"] / 1e8).round(0),
    })
    o.index.name = "티커"
    o = o.reset_index()
    o.insert(0, "순위", range(1, len(o) + 1))
    return o


def save_excel(res: Dict[str, object], path: Path) -> None:
    summary = pd.DataFrame({"항목": [
        "기준 분기", "ROE 정의", "ROE 상위20% 컷", "Forward PBR", "Forward PBR 기준일",
        "시가총액", "매출 성장률", "조건"], "내용": [
        str(res["L"]),
        "TTM 당기순이익 / 평균 자본총계, 10개 롤링 연도 평균 (지배주주 항목 없음 → 연결 전체)",
        f"{res['roe_cut']:.1%}",
        "FM30041450 P/B(Fwd.12M), 자기 10년 월간 분포에서 현재값 이하 비율 ≤ 20%, 60개월 이상",
        res["fw_last"].strftime("%Y-%m-%d"),
        f"KSE_Price {res['px_date']:%Y-%m-%d} 종가 × 발행주식수, 이후 Forward PBR 변화율로 보정 ≥ 1조",
        f"TTM 매출 {res['base_q']} → {res['L']} 연환산 성장률",
        "10년 중 적자 2회 이하, 다우기술·다우데이타 제외",
    ]})
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        summary.to_excel(xw, sheet_name="요약", index=False)
        res["funnel"].to_excel(xw, sheet_name="단계별", index=False)
        pretty(res["result"]).to_excel(xw, sheet_name="top20", index=False)
        pretty(res["stage3"]).to_excel(xw, sheet_name="3단계_통과전체", index=False)
        pretty(res["stage1"].sort_values("roe_avg", ascending=False)).to_excel(xw, sheet_name="1단계_ROE상위", index=False)
        rp = (res["roe_panel"].loc[res["stage1"].index] * 100).round(1)
        rp.insert(0, "기업명", res["stage1"]["company_name"])
        rp.to_excel(xw, sheet_name="연도별ROE_1단계")
        for ws in xw.book.worksheets:
            ws.freeze_panes = "B2"
            for col in ws.columns:
                w = max(len(str(c.value or "")) for c in col)
                ws.column_dimensions[col[0].column_letter].width = min(60, max(8, w * 1.3))


def main() -> None:
    eng = get_engine(get_db_info())
    res = run(load(eng))
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print(f"[기준 분기] {res['L']}  [Forward PBR 기준일] {res['fw_last']:%Y-%m-%d}  [종가] {res['px_date']:%Y-%m-%d}")
    print(res["funnel"].to_string(index=False))
    print(pretty(res["result"]).to_string(index=False))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"buffett_screen_fwdPBR_{pd.Timestamp.today():%Y%m%d}.xlsx"
    save_excel(res, out)
    print(f"\n[저장] {out}")


if __name__ == "__main__":
    main()
