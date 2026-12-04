"""
buffett_screen_roic_tpbr_v4.py

buffett_screen_roic_v3 의 '1단계_ROIC상위_전체' 종목에 대해 trailing PBR 을 직접 계산해 순위를 만든다.

PBR = 시가총액 / 지배주주지분
  - 지배주주지분 = 자본(M001190380) - 비지배주주지분(M001130640, 없으면 0), 천원 -> 원
  - 분기 PBR: 2016Q4~2026Q3 각 분기말 종가 기준 시총 / 같은 분기 지배주주지분 (지분 <= 0 이면 제외)
  - 현재 PBR: KSE_Price 최신 종가 x 최신 발행주식수 / 2026Q3 지배주주지분
시가총액 = KSE_Price 종가 x 발행주식수(S420004510)
  * KSE_Price 종가는 오래된 구간은 수정주가, 최근 이벤트(2026 병합·무상증자 등)는 미반영 원주가가 섞여 있다.
    발행주식수는 당시 실제 주식수라서 수정주가 구간의 분할·무상증자 이전 분기는 시총이 어긋난다.
    현재 시총은 마지막 종가일 이전의 주식수를 쓴다 (종가일 이후 병합 반영된 주식수 사용 금지). 그래서 실제 시총 테이블(ks_listed_company_daily_marketcap, 백만원, ~2026-05-27)과
    같은 날 비교해 ±15% 넘게 어긋나는 분기는 실제 시총으로 바꾸고, 바꾼 분기 수를 기록한다.
    실제 시총이 없는 최근 분기는 '최신 주식수 / 그 분기 주식수' 가 1.5배 이상이면(분할 의심) 경고 표시.
분위 = 10년 분기 PBR 중 현재 PBR 이하인 비율 (분기 20개 이상인 종목만)

실행: python buffett_screen_roic_tpbr_v4.py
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
SRC = DIR / "buffett_screen_roic_v3_20261203.xlsx"
SRC_SHEET = "1단계_ROIC상위_전체"
OUT = DIR / "buffett_screen_roic_tPBR_v4_20261203.xlsx"

Q_START, Q_END = pd.Period("2016Q4"), pd.Period("2026Q3")
EQ, NCI, SHARES = "M001190380", "M001130640", "S420004510"
PCT_MAX, MIN_Q, MIN_MKTCAP, MISMATCH = 0.20, 20, 1e12, 0.15


def _in(lst):
    return ",".join(["%s"] * len(lst))


def load(eng, tickers):
    fs = pd.read_sql(f"SELECT date, ticker, item_code, value FROM korea_fs_data_from_DG "
                     f"WHERE ticker IN ({_in(tickers)}) AND item_code IN (%s,%s,%s) AND date >= '2016-01-01'",
                     eng, params=tuple(tickers) + (EQ, NCI, SHARES))
    fs["date"] = pd.to_datetime(fs["date"])
    codes = [t[1:] for t in tickers]
    px = pd.read_sql(f"SELECT date, code, close FROM KSE_Price WHERE code IN ({_in(codes)}) AND date >= '2016-09-01'",
                     eng, params=tuple(codes))
    px["date"] = pd.to_datetime(px["date"])
    px["ticker"] = "A" + px["code"].astype(str).str.zfill(6)
    mc = pd.read_sql(f"SELECT date, ticker, value FROM ks_listed_company_daily_marketcap "
                     f"WHERE ticker IN ({_in(tickers)}) AND date >= '2016-09-01'", eng, params=tuple(tickers))
    mc["date"] = pd.to_datetime(mc["date"])
    mc["actual"] = mc["value"] * 1e6                                    # 백만원 -> 원
    rng = pd.read_sql("SELECT MIN(date) mn, MAX(date) mx FROM KSE_Price", eng).iloc[0]
    return fs, px, mc[["date", "ticker", "actual"]], rng


def build(fs, px, mc):
    qs = pd.period_range(Q_START, Q_END, freq="Q")
    f = fs[fs["date"].dt.month.isin([3, 6, 9, 12]) & (fs["date"].dt.day >= 25)].copy()
    f["q"] = f["date"].dt.to_period("Q")
    w = f.sort_values("date").pivot_table(index=["ticker", "q"], columns="item_code", values="value", aggfunc="last")
    w = w.reindex(columns=[EQ, NCI, SHARES])
    w["eq_parent"] = (w[EQ] - w[NCI].fillna(0)) * 1e3
    w = w.rename(columns={SHARES: "shares"})[["eq_parent", "shares"]].reset_index()

    # 분기말 종가 = 분기 마지막 거래일 종가
    p = px.copy()
    p["q"] = p["date"].dt.to_period("Q")
    pq = p.sort_values("date").groupby(["ticker", "q"]).last()[["date", "close"]].reset_index()
    pq = pq.rename(columns={"date": "px_date"})

    d = pq.merge(w, on=["ticker", "q"], how="inner")
    d = d[d["q"].isin(qs)]
    d["mktcap_formula"] = d["close"] * d["shares"]
    d = d.merge(mc.rename(columns={"date": "px_date"}), on=["ticker", "px_date"], how="left")
    ratio = d["mktcap_formula"] / d["actual"]
    d["replaced"] = d["actual"].notna() & ((ratio - 1).abs() > MISMATCH)
    d["mktcap"] = np.where(d["replaced"], d["actual"], d["mktcap_formula"])
    # 현재 시총용 주식수: 각 종목 마지막 종가일 이전(<=) 최신 주식수 (종가일 이후 병합·분할 반영분 제외)
    last_px = px.groupby("ticker")["date"].max()
    s = fs[fs["item_code"] == SHARES].copy()
    s = s[s["date"] <= s["ticker"].map(last_px)]
    latest_sh = s.sort_values("date").groupby("ticker")["value"].last()
    d["split_warn"] = d["actual"].isna() & ((latest_sh.reindex(d["ticker"]).values / d["shares"] >= 1.5)
                                            | (latest_sh.reindex(d["ticker"]).values / d["shares"] <= 1 / 1.5))
    d = d[d["eq_parent"] > 0]
    d["pbr"] = d["mktcap"] / d["eq_parent"]
    return d, latest_sh


def main():
    src = pd.read_excel(SRC, sheet_name=SRC_SHEET)
    tickers = src["ticker"].tolist()
    eng = get_engine(get_db_info())
    fs, px, mc, rng = load(eng, tickers)
    print(f"[KSE_Price 범위] {rng['mn']} ~ {rng['mx']}")
    if pd.Timestamp(rng["mn"]) > Q_START.start_time:
        print(f"  [주의] KSE_Price 가 {Q_START} 이전부터 없음 -> 10년 미만")

    hist, latest_sh = build(fs, px, mc)
    px_last_date = px["date"].max()
    last_close = px.sort_values("date").groupby("ticker").last()
    eq_now = hist[hist["q"] == Q_END].set_index("ticker")["eq_parent"]

    rows = []
    for tk in tickers:
        h = hist[hist["ticker"] == tk]
        lc = last_close.loc[tk] if tk in last_close.index else None
        mcap = lc["close"] * latest_sh.get(tk, np.nan) if lc is not None else np.nan
        eq = eq_now.get(tk, np.nan)
        now = mcap / eq if (eq == eq and eq > 0) else np.nan
        n = len(h)
        ok = n >= MIN_Q and now == now
        rows.append({
            "ticker": tk, "pbr_now": now, "pbr_median": h["pbr"].median() if n else np.nan,
            "pbr_min": h["pbr"].min() if n else np.nan, "pbr_max": h["pbr"].max() if n else np.nan,
            "pbr_pct": (h["pbr"].values <= now).mean() if ok else np.nan, "n_q": n,
            "replaced_q": int(h["replaced"].sum()), "split_warn_q": int(h["split_warn"].sum()),
            "mktcap_now": mcap, "last_px_date": lc["date"] if lc is not None else pd.NaT,
        })
    r = pd.DataFrame(rows).set_index("ticker")
    base = src.set_index("ticker")[["기업명", "시장", "ROIC10y평균%", "ROE10y평균%", "매출CAGR5y%"]]
    r = base.join(r)

    def table(x):
        o = pd.DataFrame({
            "기업명": x["기업명"], "시장": x["시장"],
            "현재PBR(배)": x["pbr_now"].round(2), "10y중앙": x["pbr_median"].round(2),
            "10y최저": x["pbr_min"].round(2), "10y최고": x["pbr_max"].round(2),
            "PBR분위%": (x["pbr_pct"] * 100).round(1), "시총(조)": (x["mktcap_now"] / 1e12).round(2),
            "ROIC10y평균%": x["ROIC10y평균%"], "매출CAGR5y%": x["매출CAGR5y%"],
            "분기수": x["n_q"], "실제시총대체분기": x["replaced_q"], "분할의심분기": x["split_warn_q"],
        }).reset_index()
        o.insert(0, "순위", range(1, len(o) + 1))
        return o

    a_src = r[(r["pbr_pct"] <= PCT_MAX) & (r["mktcap_now"] >= MIN_MKTCAP)].sort_values("매출CAGR5y%", ascending=False)
    b_src = r.sort_values("pbr_pct", na_position="last")
    A, B = table(a_src), table(b_src)
    B.insert(B.columns.get_loc("시총(조)") + 1, "시총1조↑", np.where(b_src["mktcap_now"] >= MIN_MKTCAP, "O", ""))

    funnel = pd.DataFrame({"단계": ["ROIC 1단계 종목", f"분기 PBR {MIN_Q}개 이상 + 현재 PBR 계산 가능",
                                   f"PBR 역사 분위 {int(PCT_MAX*100)}% 이하", "+ 시가총액 1조 이상 (= A표)"],
                           "종목수": [len(r), int(r["pbr_pct"].notna().sum()), int((r["pbr_pct"] <= PCT_MAX).sum()), len(A)]})
    note = pd.DataFrame({"항목": [
        "KSE_Price 범위", "현재 PBR 기준 종가일", "분기 PBR 기간", "PBR 정의", "시가총액",
        "실제 시총 대체", "분위", "출처 종목"], "내용": [
        f"{rng['mn']} ~ {rng['mx']} (2016Q4~2026Q3 10년 모두 포함)",
        f"{px_last_date:%Y-%m-%d} (KSE_Price 마지막 날, 2026Q3말과 거의 같은 시점)",
        f"{Q_START} ~ {Q_END}, 분기 마지막 거래일 종가 / 같은 분기 지배주주지분",
        "시가총액 / (자본 M001190380 - 비지배주주지분 M001130640), 지분 0 이하 분기 제외",
        "KSE_Price 종가 × 발행주식수 S420004510",
        f"KSE_Price 는 수정주가라 분할·무상증자 이전 분기 시총이 작게 나옴 → 실제 시총(ks_listed_company_daily_marketcap)과 "
        f"±{int(MISMATCH*100)}% 넘게 다른 분기는 실제 시총으로 대체. 대체 {int(hist['replaced'].sum())}개 분기 / 전체 {len(hist)}개",
        f"10년 분기 PBR 중 현재 PBR 이하 비율, 분기 {MIN_Q}개 이상만",
        f"{SRC.name} / {SRC_SHEET} ({len(r)}개)"]})

    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print(funnel.to_string(index=False))
    print("\n[A] PBR 분위 20% 이하 & 시총 1조 이상, 매출 CAGR 순\n", A.to_string(index=False))
    print("\n[B] 전체, PBR 분위 낮은 순 (상위 25)\n", B.head(25).to_string(index=False))

    with pd.ExcelWriter(OUT, engine="openpyxl") as xw:
        note.to_excel(xw, sheet_name="설명", index=False)
        funnel.to_excel(xw, sheet_name="단계별", index=False)
        A.to_excel(xw, sheet_name="A_저PBR_성장순", index=False)
        B.to_excel(xw, sheet_name="B_전체_PBR분위순", index=False)
        hp = hist.merge(src[["ticker", "기업명"]], on="ticker")
        wide = hp.pivot(index=["ticker", "기업명"], columns="q", values="pbr").round(2)
        wide.columns = [str(c) for c in wide.columns]
        wide.to_excel(xw, sheet_name="분기별PBR")
        hp.assign(q=hp["q"].astype(str), mktcap_조=(hp["mktcap"] / 1e12).round(3))[
            ["ticker", "기업명", "q", "px_date", "close", "shares", "mktcap_formula", "actual", "replaced",
             "split_warn", "mktcap_조", "eq_parent", "pbr"]].to_excel(xw, sheet_name="계산근거", index=False)
        for ws in xw.book.worksheets:
            ws.freeze_panes = "B2"
            for col in ws.columns:
                wdt = max(len(str(c.value or "")) for c in col[:200])
                ws.column_dimensions[col[0].column_letter].width = min(60, max(8, wdt * 1.2))
    print(f"\n[저장] {OUT}")


if __name__ == "__main__":
    main()
