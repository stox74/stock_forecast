"""
buffett_screen_roic_fwd5y_v5.py

최근 5년 내내 Forward PBR(컨센서스)이 있는 기업만 대상으로 한 버핏 스크린.

  0) 대상: korea_fw_valuation_from_DG 의 FM30041450 이 최근 60개 월말 중 MIN_FW_MONTHS 개 이상 + 최신일 값 보유
  1) ROIC 10년 평균 상위 ROIC_TOP (대상 안에서), 10년 중 적자(TTM 영업이익<0) MAX_LOSS 회 이하
       ROIC = NOPAT / 평균 투하자본((기초+기말)/2), 최신 분기부터 1년 간격 10개 시점 평균
       NOPAT = TTM 영업이익 x (1 - 유효세율), 유효세율 = TTM 법인세 / TTM 세전이익 (0~50% 로 자름, 세전<=0 이면 22%)
       투하자본 = 자본총계 + 단기차입금 + 유동성장기부채 + 사채 + 장기차입금 + 리스부채 - 현금 - 단기금융상품
       (buffett_screen_roic_v3_20261203.xlsx '설명' 시트 정의)
  2) Forward PBR 이 자기 최근 5년 월간 분포에서 하위 FW_PCT_MAX 이하
  3) 5년 매출 CAGR > 0
  4) 시가총액 1조 이상 (KSE_Price 최근 종가 x 그 날짜 이전 최신 발행주식수)
  -> 매출 CAGR 높은 순

실행: python buffett_screen_roic_fwd5y_v5.py
DB 접속정보는 DATA/config.py 의 get_db_info() 를 쓰고 출력하지 않는다. Python 3.9 호환.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
from DATA.config import get_db_info, get_engine  # noqa: E402

DIR = Path(r"C:\Users\82108\OneDrive\INVESTMENT\한국주식\DataGuiude_fs_data")
OUT = DIR / f"buffett_screen_roic_fwd5y_v5_{pd.Timestamp.today():%Y%m%d}.xlsx"

C = {  # DataGuide item codes (천원)
    "rev": "M000904001", "op": "M000906001", "pti": "M001212380", "tax": "M001212390",
    "eq": "M001190380", "std": "M001121700", "cur_ltd": "M001190620", "bond": "M001190460",
    "ltd": "M001190470", "lease": "M001122020", "cash": "M001190370", "stfin": "M001113350",
    "shares": "S420004510",
}
FW_PB = "FM30041450"
P = dict(fw_years=5, min_fw_months=57, roic_years=10, min_roic_n=7, roic_top=0.20, max_loss=2,
         fw_pct_max=0.20, min_mktcap=1e12, growth_years=5)


def load(eng):
    codes = list(C.values())
    fs = pd.read_sql(f"SELECT date, ticker, company_name, market, item_code, value FROM korea_fs_data_from_DG "
                     f"WHERE item_code IN ({','.join(['%s'] * len(codes))}) AND date >= '2009-01-01'",
                     eng, params=tuple(codes))
    fs["date"] = pd.to_datetime(fs["date"])
    fw = pd.read_sql("SELECT date, ticker, company_name, market, value FROM korea_fw_valuation_from_DG "
                     "WHERE item_code = %s", eng, params=(FW_PB,))
    fw["date"] = pd.to_datetime(fw["date"])
    px = pd.read_sql("SELECT date, code, close FROM KSE_Price WHERE date >= '2026-06-01'", eng)
    px["date"] = pd.to_datetime(px["date"])
    px["ticker"] = "A" + px["code"].astype(str).str.zfill(6)
    return fs, fw, px


def quarterly(fs, code):
    d = fs[(fs["item_code"] == code) & fs["date"].dt.month.isin([3, 6, 9, 12]) & (fs["date"].dt.day >= 25)].copy()
    d["q"] = d["date"].dt.to_period("Q")
    d = d.sort_values("date").drop_duplicates(["ticker", "q"], keep="last")
    w = d.pivot(index="q", columns="ticker", values="value").sort_index() * 1e3
    return w.reindex(pd.period_range(w.index.min(), w.index.max(), freq="Q"))


def compute_fundamentals(fs, p=P):
    Q = {k: quarterly(fs, v) for k, v in C.items() if k != "shares"}
    idx = Q["rev"].index
    for k in Q:
        idx = idx.union(Q[k].index)
    Q = {k: v.reindex(idx) for k, v in Q.items()}
    ttm = {k: Q[k].rolling(4, min_periods=4).sum() for k in ("rev", "op", "pti", "tax")}

    cnt = ttm["rev"].notna().sum(axis=1)
    L = cnt[cnt >= cnt.max() * 0.8].index.max()

    rate = (ttm["tax"] / ttm["pti"].where(ttm["pti"] > 0)).clip(0, 0.5).fillna(0.22)
    nopat = ttm["op"] * (1 - rate)
    debt = sum(Q[k].fillna(0) for k in ("std", "cur_ltd", "bond", "ltd", "lease"))
    cash = Q["cash"].fillna(0) + Q["stfin"].fillna(0)
    ic = Q["eq"] + debt - cash
    avg_ic = (ic + ic.shift(4)) / 2
    roic = (nopat / avg_ic.where(avg_ic > 0)).clip(-1, 1)

    anchors = [L - 4 * k for k in range(p["roic_years"])][::-1]
    panel = roic.reindex(anchors).T
    panel.columns = [str(a) for a in anchors]
    op_panel = ttm["op"].reindex(anchors).T
    base_q = L - 4 * p["growth_years"]
    r_now, r_base = ttm["rev"].loc[L], ttm["rev"].loc[base_q]
    f = pd.DataFrame({
        "roic_avg": panel.mean(axis=1), "roic_min": panel.min(axis=1), "roic_latest": panel.iloc[:, -1],
        "roic_n": panel.notna().sum(axis=1), "loss_years": (op_panel < 0).sum(axis=1),
        "rev_ttm": r_now, "rev_cagr": ((r_now / r_base) ** (1 / p["growth_years"]) - 1).where((r_now > 0) & (r_base > 0)),
        "ic": ic.loc[L],
    })
    return f, panel, L, base_q


def fw_stats(fw, p=P):
    last = fw["date"].max()
    start = last - pd.DateOffset(years=p["fw_years"])
    h = fw[fw["date"] > start].copy()
    h["m"] = h["date"].dt.to_period("M")
    rows = []
    for tk, g in h.groupby("ticker"):
        g = g.sort_values("date")
        months = g[g["date"] < last]["m"].nunique()        # 최신일(부분월) 제외 월 수
        has_now = g["date"].iloc[-1] == last
        now = g["value"].iloc[-1] if has_now else np.nan
        v = g["value"].values
        rows.append((tk, months, has_now, now, (v <= now).mean() if has_now else np.nan,
                     np.median(v), v.min(), v.max()))
    return pd.DataFrame(rows, columns=["ticker", "fw_months", "fw_has_now", "fpbr_now", "fpbr_pct",
                                       "fpbr_median", "fpbr_min", "fpbr_max"]).set_index("ticker"), last


def market_cap(fs, px):
    last_px = px.groupby("ticker")["date"].max()
    close = px.sort_values("date").groupby("ticker")["close"].last()
    s = fs[fs["item_code"] == C["shares"]].copy()
    s = s[s["date"] <= s["ticker"].map(last_px)]
    sh = s.sort_values("date").groupby("ticker")["value"].last()
    return (close * sh).rename("mktcap"), px["date"].max()


def run(fs, fw, px, p=P):
    names = fs.sort_values("date").drop_duplicates("ticker", keep="last").set_index("ticker")[["company_name", "market"]]
    f, panel, L, base_q = compute_fundamentals(fs, p)
    fwst, fw_last = fw_stats(fw, p)
    mc, px_date = market_cap(fs, px)
    u = names.join(f).join(fwst).join(mc)

    s0 = u[(u["fw_months"] >= p["min_fw_months"]) & (u["fw_has_now"] == True)]   # noqa: E712
    s0b = s0[(s0["roic_n"] >= p["min_roic_n"]) & (s0["loss_years"] <= p["max_loss"])]
    cut = s0b["roic_avg"].quantile(1 - p["roic_top"])
    s1 = s0b[s0b["roic_avg"] >= cut]
    s2 = s1[s1["fpbr_pct"] <= p["fw_pct_max"]]
    s3 = s2[s2["rev_cagr"] > 0]
    s4 = s3[s3["mktcap"] >= p["min_mktcap"]].sort_values("rev_cagr", ascending=False)
    funnel = pd.DataFrame({"단계": [
        "전체 종목",
        f"0) 최근 {p['fw_years']}년 중 Forward PBR {p['min_fw_months']}개월 이상 보유 + 최신값",
        f"   + ROIC {p['min_roic_n']}/{p['roic_years']}년 이상 보유, 영업적자 {p['max_loss']}회 이하",
        f"1) ROIC 10년 평균 상위 {int(p['roic_top']*100)}% (컷 {cut:.1%})",
        f"2) Forward PBR 자기 {p['fw_years']}년 역사 하위 {int(p['fw_pct_max']*100)}%",
        "3) 5년 매출 성장률 > 0",
        "4) 시가총액 1조 이상 (최종)"],
        "종목수": [len(u), len(s0), len(s0b), len(s1), len(s2), len(s3), len(s4)]})
    return dict(u=u, s0b=s0b, s1=s1, s2=s2, s3=s3, final=s4, funnel=funnel, panel=panel,
                L=L, base_q=base_q, cut=cut, fw_last=fw_last, px_date=px_date)


def pretty(x):
    o = pd.DataFrame({
        "기업명": x["company_name"], "시장": x["market"],
        "매출CAGR5y%": (x["rev_cagr"] * 100).round(1),
        "FwdPBR현재": x["fpbr_now"].round(2), "FwdPBR중앙": x["fpbr_median"].round(2),
        "FwdPBR최저": x["fpbr_min"].round(2), "FwdPBR최고": x["fpbr_max"].round(2),
        "FwdPBR분위%": (x["fpbr_pct"] * 100).round(1), "FwdPBR비교개월": x["fw_months"],
        "ROIC10y평균%": (x["roic_avg"] * 100).round(1), "ROIC최저%": (x["roic_min"] * 100).round(1),
        "ROIC최근%": (x["roic_latest"] * 100).round(1), "영업적자연수": x["loss_years"], "ROIC연수": x["roic_n"],
        "시총(조)": (x["mktcap"] / 1e12).round(2), "TTM매출(억)": (x["rev_ttm"] / 1e8).round(0),
    })
    o.index.name = "ticker"
    o = o.reset_index()
    o.insert(0, "순위", range(1, len(o) + 1))
    return o


def main(p: dict = P, out: Path = OUT):
    eng = get_engine(get_db_info())
    fs, fw, px = load(eng)
    r = run(fs, fw, px, p)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print(f"[기준 분기] {r['L']}  [Forward PBR] {r['fw_last']:%Y-%m-%d}  [종가] {r['px_date']:%Y-%m-%d}")
    print(r["funnel"].to_string(index=False))
    print(pretty(r["final"]).to_string(index=False))

    note = pd.DataFrame({"항목": ["기준 분기", "대상", "ROIC", "Forward PBR", "매출 성장률", "시가총액"], "내용": [
        str(r["L"]),
        f"최근 {p['fw_years']}년 중 {p['min_fw_months']}개월 이상 + {r['fw_last']:%Y-%m-%d} 값이 있는 종목",
        "NOPAT(TTM 영업이익×(1-유효세율)) / 평균 투하자본, 10개 연도 중 7년 이상 있는 해 평균(DB 손익이 2019Q4부터인 종목 있음), 대상 안에서 상위 20%, 영업적자 2회 이하",
        f"FM30041450 P/B(Fwd.12M), 자기 최근 {p['fw_years']}년(있는 기간) 월간 분포에서 현재값 이하 비율 ≤ {int(p['fw_pct_max']*100)}%",
        f"TTM 매출 {r['base_q']} → {r['L']} 연환산, 0 초과만",
        f"KSE_Price {r['px_date']:%Y-%m-%d} 종가 × 그 이전 최신 발행주식수 ≥ 1조"]})
    with pd.ExcelWriter(out, engine="openpyxl") as xw:
        note.to_excel(xw, sheet_name="설명", index=False)
        r["funnel"].to_excel(xw, sheet_name="단계별", index=False)
        pretty(r["final"]).to_excel(xw, sheet_name="최종", index=False)
        pretty(r["s2"].sort_values("rev_cagr", ascending=False)).to_excel(xw, sheet_name="2단계_저평가_전체", index=False)
        pretty(r["s1"].sort_values("fpbr_pct")).to_excel(xw, sheet_name="1단계_ROIC상위", index=False)
        rp = (r["panel"].loc[r["s1"].index] * 100).round(1)
        rp.insert(0, "기업명", r["s1"]["company_name"])
        rp.to_excel(xw, sheet_name="연도별ROIC_1단계")
        for ws in xw.book.worksheets:
            ws.freeze_panes = "B2"
            for col in ws.columns:
                w = max(len(str(c.value or "")) for c in col[:200])
                ws.column_dimensions[col[0].column_letter].width = min(60, max(8, w * 1.2))
    print(f"\n[저장] {out}")


if __name__ == "__main__":
    main()
