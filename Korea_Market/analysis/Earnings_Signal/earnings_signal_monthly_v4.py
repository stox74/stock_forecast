# -*- coding: utf-8 -*-
"""
earnings_signal_monthly_v4.py
v4 (2026-12-30): 같은 품목의 수입 전년비를 확인 표시로 추가. 과거 시험에서 이익 방향 점수를 높이지 못해
  일치 개수에는 더하지 않는다. 7가지가 모두 일치한 기업에서만 수입 증가 여부를 함께 보여 준다.
v3 (2026-12-30): 방향 일치 점수 추가. 지표, 직전 분기 이익, 이번 분기 매출·이익 추정, 1년 매출·이익 예측,
  1년 수출 예측이 몇 개나 증가를 가리키는지 세고, 같은 점수였던 과거 기업의 실제 비율을 함께 보여 준다.
  핵심·관찰을 고르는 규칙(rule_v1)은 그대로라 v2 결과와 바로 비교할 수 있다.
v2 (2026-12-29): 품목별 수출 예측(korea_monthly_trade_forecast_v2)을 참고 자료로 추가.
  이번 분기 남은 달과 다음 분기의 수출 전망을 보고서와 DB 에 함께 남긴다. 후보를 고르는 규칙은 v1 과 같다.

매달 한 번 실행: 실적(영업이익) 개선이 예상되는 기업을 뽑고, 근거 보고서와 DB 기록을 남긴다. 주가는 다루지 않는다.

세 가지 신호 (모두 전년 같은 기간과 비교)
  신호 1  관련 지표(수출 등)가 10% 넘게 증가
  신호 2  직전 분기 영업이익이 증가
  신호 3  nowcast(fd_live_2g) 의 이번 분기 영업이익 추정이 증가
  셋 다 해당하면 후보. 지표 연결 등급 A, B 는 '핵심 후보', 나머지는 '관찰 후보'

읽는 표 (고치지 않음)
  korea_fs_data_from_DG, korea_monthly_trade_data, bok_economic_indicators,
  fd_driver_ref_2g, fd_target_2g, fd_live_2g, korea_monthly_trade_forecast_v2, korea_revenue_forecast_result (참고)
쓰는 표 (처음 실행할 때 새로 만듦, 이 코드만 사용)
  kr_earnings_signal_run      실행 1회 = 1행. 규칙, 요약, 보고서 원문(HTML, MD)
  kr_earnings_signal          실행 x 기업 = 1행. 신호 값, 판정, 근거 문장
  kr_earnings_signal_series   실행 x 지표 = 1행. 지표의 최근 움직임
  kr_earnings_signal_outcome  실제 실적이 나온 뒤의 채점
  v_kr_earnings_signal_train  신호와 채점을 이어 붙인 보기 (모형 개선용)

실행: PyCharm 에서 파일을 오른쪽 클릭하고 실행. Python 3.9 / pandas 1.5 이상
"""
import datetime as dt
import html
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import bindparam, text

# ---------------------------------------------------------------- 설정
SAVE_DB = True             # False 면 보고서 파일만 만들고 DB 에는 쓰지 않음
ASOF = None                # 예: "2026-10-31". None 이면 오늘
TARGET = None              # 예: "2026Q4". None 이면 자동 (실적이 아직 안 나온 첫 분기)
OUT_DIR = None             # None 이면 OneDrive/INVESTMENT/Index_market/Earnings_Signal
BACKFILL_FIRST = ("2026-10-31", "2026Q3")   # 첫 실행 때 과거 1회분을 함께 만들어 채점 (None 이면 안 함)

RULE_VERSION = "rule_v1"   # 아래 기준을 바꾸면 이 이름도 바꿀 것 (채점이 규칙별로 나뉨)
TH_DRIVER = 0.10           # 신호 1 기준: 지표 증가율
MIN_OP_GAIN = 0.05         # 추정 이익 증가가 이보다 작으면 관찰 후보로 내림
MIN_HIST_N, MIN_HIST_RATE = 5, 0.50   # 과거 5개 분기 이상에서 증익 비율이 절반 미만이면 관찰 후보로 내림
MIN_ACTUAL_SHARE = 0.50    # 이 비율 이상 기업의 실적이 있으면 그 분기는 발표된 것으로 봄
NOWCAST_MAX_AGE = 45       # nowcast 가 이보다 오래되면(일) 경고
# 지표와 주력 사업의 연결이 약해 보여 관찰 후보로만 두는 기업 (종목코드: 이유)
WEAK_LINK = {
    "286940": "IT 서비스가 주력인데 변압기·전원장치(8504) 수출에 연결됨",
    "007340": "방진부품·납축전지가 주력인데 리튬이온전지(850760) 수출에 연결됨",
}
# -------------------------------------------------------------------

CODE_VERSION = "earnings_signal_monthly_v4"
T_FC = "korea_monthly_trade_forecast_v2"
FC_MAX_AGE = 100           # 이보다 오래된 수출 예측(일)은 쓰지 않음
# v2 에서 더한 열. v1 로 만든 표가 있으면 자동으로 덧붙인다
FC_COLS = [("fc_date", "DATE"), ("fc_yoy_target", "DOUBLE"), ("fc_months", "TINYINT"), ("fc_yoy_next", "DOUBLE"),
           ("fc_err", "DOUBLE"), ("fc_err_n", "TINYINT"), ("fc_yoy_1y", "DOUBLE")]
# v3 에서 더한 열 (기업 표에만)
AG_COLS = [("rev_1y_yoy", "DOUBLE"), ("op_1y_hat", "DOUBLE"), ("op_1y_base", "DOUBLE"), ("rev_1y_user_yoy", "DOUBLE"),
           ("agree_n", "TINYINT"), ("agree_total", "TINYINT"), ("agree_list", "VARCHAR(200)"), ("agree_rate_q", "DOUBLE"),
           ("agree_rate_1y", "DOUBLE"), ("outlook_1y", "VARCHAR(10)"), ("imp_yoy", "DOUBLE"), ("imp_months", "TINYINT")]
# 과거 시험: 7/7 인 기업의 이번 분기 증익 비율 (수입 증가 724건, 수입 감소 211건)
IMP_HIST = {True: .85, False: .74}
T_RF = "korea_revenue_forecast_result"
RF_MAX_AGE = 200           # 이보다 오래된 매출 예측(일)은 쓰지 않음
# 과거 시험: 일치 개수별로 (이번 분기 영업이익이 는 비율, 앞으로 1년 영업이익이 는 비율)
# 2018Q1~2026Q3, 기업 x 분기. 7개짜리는 수출 지표 기업 10,467건, 6개짜리는 그 밖의 지표 기업 2,607건
AGREE_HIST = {7: [(.22, .40), (.29, .43), (.35, .48), (.47, .54), (.53, .54), (.67, .58), (.75, .60), (.82, .68)],
              6: [(.26, .39), (.34, .45), (.44, .49), (.55, .53), (.63, .56), (.74, .59), (.72, .67)]}
T_RUN, T_SIG = "kr_earnings_signal_run", "kr_earnings_signal"
T_SER, T_OUT = "kr_earnings_signal_series", "kr_earnings_signal_outcome"
V_TRAIN = "v_kr_earnings_signal_train"
IND = {"매출액(천원)": "rev", "영업이익(천원)": "op"}

DDL = [
    f"""CREATE TABLE IF NOT EXISTS {T_RUN} (
      run_id VARCHAR(40) NOT NULL PRIMARY KEY, asof_date DATE NOT NULL, target_quarter CHAR(6) NOT NULL,
      target_period_end DATE NOT NULL, mode VARCHAR(10) NOT NULL, rule_version VARCHAR(30) NOT NULL,
      code_version VARCHAR(60), params_json TEXT, nowcast_run_id VARCHAR(40), n_universe INT, n_scored INT,
      n_core INT, n_watch INT, n_caution INT, warnings TEXT, report_md MEDIUMTEXT, report_html MEDIUMTEXT,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP, KEY k_target (target_quarter, asof_date)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci""",
    f"""CREATE TABLE IF NOT EXISTS {T_SIG} (
      run_id VARCHAR(40) NOT NULL, ticker VARCHAR(10) NOT NULL, name VARCHAR(100), market VARCHAR(20),
      industry_group VARCHAR(60), target_quarter CHAR(6) NOT NULL, decision VARCHAR(10) NOT NULL,
      decision_reason VARCHAR(300), n_signal TINYINT, s1_driver TINYINT, s2_prev_op TINYINT, s3_nowcast TINYINT,
      driver_code VARCHAR(80), driver_name VARCHAR(120), driver_yoy DOUBLE, driver_yoy_prev DOUBLE,
      driver_months TINYINT, driver_last_month DATE, price_yoy DOUBLE, weight_yoy DOUBLE,
      map_grade VARCHAR(4), map_source VARCHAR(20), map_corr DOUBLE,
      op_prev DOUBLE, op_prev_ly DOUBLE, op_target_ly DOUBLE, op_nowcast DOUBLE, rev_nowcast DOUBLE,
      rev_target_ly DOUBLE, hist_n SMALLINT, hist_up_rate DOUBLE, evidence TEXT, risk TEXT, evidence_json MEDIUMTEXT,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (run_id, ticker),
      KEY k_ticker (ticker, target_quarter), KEY k_decision (target_quarter, decision)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci""",
    f"""CREATE TABLE IF NOT EXISTS {T_SER} (
      run_id VARCHAR(40) NOT NULL, code VARCHAR(80) NOT NULL, series_name VARCHAR(120), target_quarter CHAR(6),
      yoy DOUBLE, yoy_prev DOUBLE, months TINYINT, last_month DATE, hist_pct DOUBLE, price_yoy DOUBLE,
      weight_yoy DOUBLE, n_firms INT, status VARCHAR(60), created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY (run_id, code)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci""",
    f"""CREATE TABLE IF NOT EXISTS {T_OUT} (
      run_id VARCHAR(40) NOT NULL, ticker VARCHAR(10) NOT NULL, target_quarter CHAR(6) NOT NULL,
      op_actual DOUBLE, op_actual_ly DOUBLE, rev_actual DOUBLE, actual_up TINYINT, hit TINYINT,
      op_nowcast_err_pct_rev DOUBLE, scored_at DATETIME, PRIMARY KEY (run_id, ticker), KEY k_q (target_quarter)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci""",
    f"""CREATE OR REPLACE VIEW {V_TRAIN} AS
      SELECT r.asof_date, r.mode, r.rule_version, s.*, o.op_actual, o.op_actual_ly, o.rev_actual, o.actual_up, o.hit,
             o.op_nowcast_err_pct_rev
      FROM {T_SIG} s JOIN {T_RUN} r ON r.run_id = s.run_id
      JOIN {T_OUT} o ON o.run_id = s.run_id AND o.ticker = s.ticker""",
]


# ================================================================ 공통
def find_root(start):
    for p in [start] + list(start.parents):
        if (p / "DATA" / "config.py").exists():
            return p
    raise SystemExit("DATA/config.py 를 찾지 못했습니다. investment_strategy 폴더 아래에 두고 실행하세요.")


def ok(v):
    return v is not None and not pd.isna(v)


def yn(v):
    return None if not ok(v) else int(bool(v))


def pct(v, sign=True):
    return "-" if not ok(v) else (f"{v * 100:+,.0f}%" if sign else f"{v * 100:,.0f}%")


def eok(v):
    """원 -> 억원 글자"""
    return "-" if not ok(v) else f"{v / 1e8:,.0f}억"


def growth(a, b):
    """전년 대비 증가율. 비교값이 0 이하면 계산하지 않는다."""
    return a / b - 1 if ok(a) and ok(b) and b > 0 else np.nan


def op_change(a, b):
    """이익 변화를 말로 바꾼다 (적자, 흑자 전환 포함)."""
    if not ok(a) or not ok(b):
        return "비교할 자료 없음"
    head = f"{eok(b)} -> {eok(a)}"
    if b <= 0 < a:
        return head + " (흑자 전환)"
    if a <= 0 < b:
        return head + " (적자 전환)"
    if a <= 0 and b <= 0:
        return head + (" (적자 축소)" if a > b else " (적자 확대)")
    return f"{head} ({pct(a / b - 1)})"


class DB:
    def __init__(self, engine):
        self.engine = engine

    def read(self, sql, **kw):
        t = text(sql)
        for k, v in kw.items():
            if isinstance(v, (list, tuple)):
                t = t.bindparams(bindparam(k, expanding=True))
        with self.engine.connect() as c:
            r = c.execute(t, kw)
            return pd.DataFrame(r.fetchall(), columns=list(r.keys()))

    def has(self, table):
        return len(self.read("SELECT 1 AS x FROM information_schema.tables WHERE table_schema = DATABASE() "
                             "AND table_name = :t", t=table)) > 0

    def ddl(self):
        with self.engine.begin() as c:
            for s in DDL[:-1]:
                c.execute(text(s))
        for t in (T_SIG, T_SER):
            have = set(self.read("SELECT column_name AS c FROM information_schema.columns WHERE table_schema = DATABASE() "
                                 "AND table_name = :t", t=t)["c"].str.lower())
            add = [f"ADD COLUMN {c} {k} NULL" for c, k in FC_COLS + (AG_COLS if t == T_SIG else []) if c not in have]
            if add:
                with self.engine.begin() as c:
                    c.execute(text(f"ALTER TABLE {t} " + ", ".join(add)))
        try:
            with self.engine.begin() as c:
                c.execute(text(DDL[-1]))
        except Exception as e:   # 보기를 만들 권한이 없어도 나머지는 계속한다
            print("    [확인] 학습용 보기(view)를 만들지 못했습니다:", str(getattr(e, "orig", e))[:150])

    def insert(self, conn, table, rows, replace=False):
        if not rows:
            return
        cols = list(rows[0])
        sql = "%s INTO %s (%s) VALUES (%s)" % ("REPLACE" if replace else "INSERT", table, ", ".join(cols),
                                               ", ".join(":" + c for c in cols))
        clean = [{k: clean_value(v) for k, v in r.items()} for r in rows]
        for i in range(0, len(clean), 300):
            conn.execute(text(sql), clean[i:i + 300])


def clean_value(v):
    if v is None or isinstance(v, (str, dt.date, dt.datetime)):
        return None if v is pd.NaT else v
    if isinstance(v, (bool, np.bool_)):
        return int(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    f = float(v)
    return f if np.isfinite(f) else None


# ================================================================ 자료 읽기
class Data:
    """DB 에서 한 번만 읽어 두고 여러 기준일에 다시 쓴다."""

    def __init__(self, db):
        self.db = db
        print("1/5 기업 실적 읽는 중 ...")
        g = db.read("SELECT date, ticker, company_name, indicator, value FROM korea_fs_data_from_DG "
                    "WHERE indicator IN :i AND date >= '2015-01-01'", i=list(IND))
        g["value"] = pd.to_numeric(g["value"], errors="coerce") * 1000   # 천원 -> 원
        g["q"] = pd.PeriodIndex(pd.to_datetime(g["date"]), freq="Q")
        g["tk"] = g["ticker"].astype(str).str.replace(r"^A", "", regex=True).str.zfill(6)
        g = g.dropna(subset=["value"]).sort_values("date")
        self.fs = {v: g[g["indicator"] == k].groupby(["q", "tk"])["value"].last().unstack() for k, v in IND.items()}
        print("2/5 기업과 지표의 연결 읽는 중 ...")
        m = db.read("SELECT entity_id, name, code, source, grade, corr_full FROM fd_driver_ref_2g")
        t = db.read("SELECT entity_id, market, industry_group FROM fd_target_2g")
        m = m.merge(t, on="entity_id", how="outer").drop_duplicates("entity_id")
        m["entity_id"] = m["entity_id"].astype(str).str.zfill(6)
        self.map = m.set_index("entity_id")
        self.read_series()
        self.read_rev_forecast()

    def read_rev_forecast(self):
        """이미 저장해 둔 기업별 매출 예측(Ensemble). 점수에는 쓰지 않고 비교용으로만 쓴다."""
        self.rf = pd.DataFrame()
        if not self.db.has(T_RF):
            return
        d = self.db.read(f"SELECT ticker, date, value, updated_at FROM {T_RF} WHERE indicator = 'Ensemble' AND value IS NOT NULL "
                         "AND updated_at >= :s", s=str(dt.date.today() - dt.timedelta(days=RF_MAX_AGE)))
        if d.empty:
            return
        d["tk"] = d["ticker"].astype(str).str.replace(r"^A", "", regex=True).str.zfill(6)
        d["q"] = pd.PeriodIndex(pd.to_datetime(d["date"]), freq="Q")
        d["value"] = d["value"].astype(float) * 1000   # 천원 -> 원
        d["day"] = pd.to_datetime(d["updated_at"]).dt.date
        self.rf = d.sort_values("updated_at").drop_duplicates(["tk", "q"], keep="last")

    def user_rev_1y(self, target, asof):
        """저장된 매출 예측으로 본 앞으로 네 분기 매출 합계의 증가율 (기준일 이후에 고쳐진 예측은 쓰지 않음)"""
        if self.rf.empty:
            return {}
        d = self.rf[(self.rf["day"] <= asof) & self.rf["q"].isin([target + i for i in range(4)])]
        g = d.groupby("tk")["value"].agg(["sum", "count"])
        g = g[g["count"] == 4]["sum"]
        past, rev = [target - i for i in range(1, 5)], self.fs["rev"]
        if not all(q in rev.index for q in past):
            return {}
        base = rev.loc[past].sum(min_count=4)
        return (g / base.where(base > 0) - 1).dropna().to_dict()

    def read_series(self):
        print("3/5 지표 읽는 중 ...")
        codes = sorted({str(c) for c in self.map["code"].dropna()})
        hs = [c for c in codes if c.isdigit()]
        bok = [c[4:] for c in codes if c.startswith("bok:")]
        self.val, self.wgt, self.imp, self.unsupported = {}, {}, {}, [c for c in codes if not c.isdigit() and not c.startswith("bok:")]
        x = self.db.read("SELECT date, root_hs_code, indicator, value FROM korea_monthly_trade_data "
                         "WHERE root_hs_code IN :c AND indicator IN ('expDlr','expWgt','impDlr') AND date >= '2015-01-01'", c=hs)
        x["m"] = pd.PeriodIndex(pd.to_datetime(x["date"]), freq="M")
        for (c, i), d in x.groupby(["root_hs_code", "indicator"]):
            {"expDlr": self.val, "expWgt": self.wgt, "impDlr": self.imp}[i][c] = d.groupby("m")["value"].last().astype(float)
        if bok:
            b = self.db.read("SELECT Index_Name, Date, Value FROM bok_economic_indicators "
                             "WHERE Index_Name IN :c AND Date >= '2015-01-01'", c=bok)
            b["m"] = pd.PeriodIndex(pd.to_datetime(b["Date"]), freq="M")
            for c, d in b.groupby("Index_Name"):
                self.val["bok:" + c] = d.groupby("m")["Value"].last().astype(float)
        names = {}
        if self.db.has("kr_company_hs_map"):
            n = self.db.read("SELECT hs_code, MAX(hs_name) AS nm FROM kr_company_hs_map WHERE hs_name IS NOT NULL "
                             "AND hs_name <> '' GROUP BY hs_code")
            names = dict(zip(n["hs_code"].astype(str), n["nm"].astype(str)))
        self.names = names
        self.read_forecast(hs)

    def read_forecast(self, hs):
        """품목별 수출 예측. ensemble 을 쓰고, 없으면 avg5 를 쓴다."""
        self.fc = {}
        if not self.db.has(T_FC):
            print("    수출 예측 표가 없어 참고 자료 없이 진행합니다")
            return
        d = self.db.read(f"SELECT hs_code, date, indicator, value, forecast_date FROM {T_FC} WHERE hs_code IN :c "
                         "AND indicator IN ('ensemble_expDlr','avg5_expDlr') AND value IS NOT NULL "
                         "AND forecast_date >= :s", c=hs, s=str(dt.date.today() - dt.timedelta(days=500)))
        if d.empty:
            return
        d["m"] = pd.PeriodIndex(pd.to_datetime(d["date"]), freq="M")
        d["value"] = d["value"].astype(float).clip(lower=0)
        d = d.sort_values("indicator").drop_duplicates(["hs_code", "forecast_date", "m"], keep="last")
        for (c, f), x in d.groupby(["hs_code", "forecast_date"]):
            self.fc.setdefault(str(c), {})[pd.Timestamp(f).date()] = x.set_index("m")["value"]

    def forecast_ref(self, code, target, asof, last_allowed):
        """기준일까지 나온 마지막 수출 예측으로 이번 분기와 다음 분기 전년비를 구한다.
        나온 달은 실적을 쓰고 안 나온 달만 예측을 쓴다. 과거 예측이 얼마나 빗나갔는지도 함께 낸다."""
        out = dict.fromkeys([c for c, _ in FC_COLS])
        s = self.val.get(code)
        runs = {f: v for f, v in self.fc.get(code, {}).items() if f <= asof} if code else {}
        if s is None or not runs:
            return out
        act = s[s.index <= last_allowed]
        # 오차: 그 달 실적이 나오기 전에 한 예측과 실적의 차이 (최근 6개월, 한 달에 예측 하나)
        errs = []
        for m in act.index[-6:]:
            old = [f for f in runs if f <= m.end_time.date() + dt.timedelta(days=14) and m in runs[f].index]
            if old and act[m] > 0:
                errs.append(abs(runs[max(old)][m] / act[m] - 1))
        if errs:
            out["fc_err"], out["fc_err_n"] = float(np.median(errs)), len(errs)
        f = max(runs)
        if (asof - f).days > FC_MAX_AGE:
            return out
        fc = runs[f]

        def q_yoy(q):
            ms, a, b, n = pd.period_range(q.start_time, q.end_time, freq="M"), 0.0, 0.0, 0
            for m in ms:
                now = act.get(m)
                if now is None:
                    now, n = fc.get(m), n + 1
                was = act.get(m - 12)
                if not ok(now) or not ok(was):
                    return None, 0
                a, b = a + now, b + was
            return (a / b - 1, n) if b > 0 else (None, 0)

        out["fc_date"] = f
        out["fc_yoy_target"], out["fc_months"] = q_yoy(target)
        out["fc_yoy_next"] = q_yoy(target + 1)[0]
        # 앞으로 12개월 예측 합계를 최근 12개월 실적 합계와 비교
        last = act.dropna().index.max()
        a = fc.reindex(pd.period_range(last + 1, periods=12, freq="M"))
        b = act.reindex(pd.period_range(end=last, periods=12, freq="M"))
        if a.notna().all() and b.notna().all() and b.sum() > 0:
            out["fc_yoy_1y"] = float(a.sum() / b.sum() - 1)
        return out

    def series_name(self, code):
        if not ok(code):
            return ""
        code = str(code)
        if code.startswith("bok:"):
            return code[4:] + " (한국은행)"
        base = HS_NAME.get(code) or self.names.get(code) or ""
        base = base if len(base) <= 30 else base[:29] + "…"
        return f"{base} 수출 (HS {code})" if base else f"HS {code} 수출"

    def nowcast(self, target, asof):
        """기준일까지 기록된 마지막 nowcast. 실적이 이미 발표된 기업은 뺀다."""
        r = self.db.read("SELECT run_id, MAX(recorded_at) AS t, COUNT(*) AS n FROM fd_live_2g WHERE quarter = :q "
                         "AND recorded_at < :a GROUP BY run_id", q=target, a=str(asof + dt.timedelta(days=1)))
        if r.empty:
            return None, None, pd.DataFrame(columns=["OP_hat", "E", "announced_at_snapshot"])
        full = r[r["n"] >= 0.8 * r["n"].max()].sort_values("t").iloc[-1]
        d = self.db.read("SELECT entity_id, OP_hat, E, announced_at_snapshot FROM fd_live_2g "
                         "WHERE quarter = :q AND run_id = :r", q=target, r=str(full["run_id"]))
        d["entity_id"] = d["entity_id"].astype(str).str.zfill(6)
        d = d.drop_duplicates("entity_id").set_index("entity_id").apply(pd.to_numeric, errors="coerce")
        return str(full["run_id"]), pd.Timestamp(full["t"]), d


HS_NAME = {
    "8542": "집적회로(반도체)", "854231": "시스템 반도체", "854232": "메모리 반도체", "848620": "반도체 제조장비",
    "848690": "반도체 장비 부품", "848630": "디스플레이 장비", "8486": "반도체·디스플레이 장비", "903090": "검사장비 부품",
    "901210": "전자현미경", "902213": "치과용 X선 기기", "8525": "카메라·송신기기", "850650": "리튬 일차전지",
    "850760": "리튬이온전지", "840310": "보일러", "8408": "디젤엔진", "381700": "알킬벤젠", "3204": "합성염료",
    "820740": "절삭공구(탭·다이스)", "8504": "변압기·전원장치", "6404": "신발", "8703": "승용차", "8708": "자동차 부품",
    "870830": "브레이크", "3304": "화장품", "4011": "타이어", "8544": "전선·케이블", "8517": "통신기기",
    "8541": "다이오드·개별소자", "7208": "열연강판", "7210": "도금강판", "5407": "합성섬유 직물", "3923": "플라스틱 포장",
    "4819": "종이 상자", "230910": "사료", "853720": "고압 배전반", "848640": "반도체용 부속 장비", "8502": "발전기", "850212": "디젤 발전기",
    "7305": "대구경 강관", "8535": "고압 개폐기", "760200": "알루미늄 스크랩", "190230": "라면·면류", "1905": "제과·빵",
}


def quarter_yoy(s, q, last_allowed):
    """분기 안에서 자료가 있는 달만 모아 전년 같은 달들과 비교한다. (증가율, 달 수, 마지막 달)"""
    ms = [m for m in pd.period_range(q.start_time, q.end_time, freq="M")
          if m <= last_allowed and m in s.index and (m - 12) in s.index and ok(s[m]) and ok(s[m - 12])]
    if not ms:
        return np.nan, 0, None
    a, b = sum(s[m] for m in ms), sum(s[m - 12] for m in ms)
    return (a / b - 1 if b > 0 else np.nan), len(ms), ms[-1]


# ================================================================ 신호 계산
def pick_target(data, asof):
    op = data.fs["op"]
    uni = [t for t in data.map.index if t in op.columns]
    q = pd.Period(asof, freq="Q")
    # 뒤에서부터 보면서 실적이 절반 넘게 나온 마지막 분기를 찾고, 그다음 분기를 대상으로 한다
    while q > pd.Period("2016Q1", freq="Q"):
        have = op.loc[q, uni].notna().mean() if q in op.index else 0
        if have >= MIN_ACTUAL_SHARE:
            return q + 1
        q -= 1
    raise SystemExit("korea_fs_data_from_DG 에서 최근 실적을 찾지 못했습니다.")


def ts_forecast(X, h, s, mult):
    """계절 제거 + 지수평활 + 절반 추세 (Theta 방식). X: 시간 x 기업, 빈칸 없음. 과거 시험에 쓴 것과 같은 계산"""
    X = np.log(X) if mult else X
    n, t = len(X), np.arange(len(X))
    b = ((t - t.mean())[:, None] * (X - X.mean(0))).sum(0) / ((t - t.mean()) ** 2).sum()
    det = X - b * t[:, None]
    S = np.stack([det[(n - 1 - k) % s::s].mean(0) for k in range(s)])
    S = S - S.mean(0)
    Z = X - np.stack([S[(n - 1 - i) % s] for i in range(n)])
    best, L = np.full(X.shape[1], np.inf), Z[-1].copy()
    for a in (.1, .2, .3, .5, .7, .9):
        lv, err = Z[0].copy(), 0
        for i in range(1, n):
            d = Z[i] - lv
            err, lv = err + d * d, lv + a * d
        better = err < best
        best, L = np.where(better, err, best), np.where(better, lv, L)
    F = np.stack([L + 0.5 * b * k + S[(-k) % s] for k in range(1, h + 1)])
    return np.exp(F) if mult else F


def firm_1y(data, target):
    """최근 20개 분기로 앞으로 네 분기 매출과 영업이익 합계를 예측한다. 이익 = 매출 예측 x 이익률 예측"""
    qs = pd.period_range(target - 20, target - 1, freq="Q")
    cols = data.fs["rev"].columns.intersection(data.fs["op"].columns)
    r, o = data.fs["rev"][cols].reindex(qs), data.fs["op"][cols].reindex(qs)
    good = (r > 0).all() & o.notna().all()
    r, o = r.loc[:, good].astype(float), o.loc[:, good].astype(float)
    if r.shape[1] == 0:
        return pd.DataFrame(columns=["rev_yoy", "op_hat", "op_base"])
    fr = ts_forecast(r.values, 4, 4, True)
    fo = fr * ts_forecast((o / r).clip(-1, 1).values, 4, 4, False)
    return pd.DataFrame({"rev_yoy": fr.sum(0) / r.tail(4).sum().values - 1, "op_hat": fo.sum(0),
                         "op_base": o.tail(4).sum().values}, index=r.columns)


def agreement(r):
    """증가를 가리키는 요인의 수. 하나라도 자료가 없으면 점수를 내지 않는다."""
    gt = lambda a, b: a > b if ok(a) and ok(b) else None
    f = [("지표", gt(r["driver_yoy"], TH_DRIVER)), ("직전 분기 이익", gt(r["op_prev"], r["op_prev_ly"])),
         ("이번 분기 매출 추정", gt(r["rev_nowcast"], r["rev_target_ly"])), ("이번 분기 이익 추정", gt(r["op_nowcast"], r["op_target_ly"])),
         ("1년 매출 예측", gt(r["rev_1y_yoy"], 0)), ("1년 이익 예측", gt(r["op_1y_hat"], r["op_1y_base"]))]
    if str(r["driver_code"] or "").isdigit():
        f.append(("1년 수출 예측", gt(r["fc_yoy_1y"], 0)))
    out = dict.fromkeys([c for c, _ in AG_COLS if c.startswith("agree") or c == "outlook_1y"])
    if r["driver_code"] is None or any(v is None for _, v in f):
        out["agree_list"] = "자료 없음: " + ", ".join(k for k, v in f if v is None)
        return out
    n = sum(bool(v) for _, v in f)
    out["agree_n"], out["agree_total"] = n, len(f)
    out["agree_rate_q"], out["agree_rate_1y"] = AGREE_HIST[len(f)][n]
    no = [k for k, v in f if not v]
    out["agree_list"] = "모두 증가" if not no else "증가가 아닌 것: " + ", ".join(no)
    y = [bool(v) for k, v in f if k.startswith("1년")]
    out["outlook_1y"] = "증가" if all(y) else "감소" if not any(y) else "엇갈림"
    return out


def agree_txt(r):
    return f"{int(r['agree_n'])}/{int(r['agree_total'])}" if ok(r["agree_n"]) else "-"


def compute(data, asof, target, mode):
    warn, op, rev = [], data.fs["op"], data.fs["rev"]
    y1, ur = firm_1y(data, target), data.user_rev_1y(target, asof)
    prev, ly = target - 1, target - 4
    last_allowed = pd.Period(asof, freq="M") - 1          # 기준일의 지난달까지만 사용
    nc_run, nc_time, nc = data.nowcast(str(target), asof)
    if nc_run is None:
        warn.append(f"{target} nowcast 가 없습니다. live_2g.py 를 먼저 실행해야 후보를 뽑을 수 있습니다.")
    else:
        age = (pd.Timestamp(asof) - nc_time.normalize()).days
        if age > NOWCAST_MAX_AGE:
            warn.append(f"nowcast 가 {age}일 전 것입니다 ({nc_time:%Y-%m-%d}). live_2g.py 를 다시 실행하세요.")

    # 지표별 움직임
    ser = {}
    for code, n in data.map["code"].dropna().astype(str).value_counts().items():
        s = data.val.get(code)
        row = {"code": code, "series_name": data.series_name(code), "n_firms": int(n), "yoy": np.nan,
               "yoy_prev": np.nan, "months": 0, "last_month": None, "hist_pct": np.nan, "price_yoy": np.nan,
               "weight_yoy": np.nan, "hist": []}
        row.update(data.forecast_ref(code, target, asof, last_allowed))
        if s is None:
            row["status"] = "이 버전에서 계산하지 않는 지표" if code in data.unsupported else "DB 에 자료 없음"
        else:
            row["yoy"], row["months"], lm = quarter_yoy(s, target, last_allowed)
            row["yoy_prev"], _, _ = quarter_yoy(s, prev, last_allowed)
            row["last_month"] = lm.end_time.date() if lm is not None else None
            hist = [(q, quarter_yoy(s, q, last_allowed)) for q in pd.period_range("2016Q1", target, freq="Q")]
            row["hist"] = [(str(q), h[0]) for q, h in hist if ok(h[0])]
            past = [h[0] for q, h in hist if q < target and h[1] == 3 and ok(h[0])]
            if ok(row["yoy"]) and len(past) >= 12:
                row["hist_pct"] = float(np.mean(np.array(past) <= row["yoy"]))
            im = data.imp.get(code)
            if im is not None:
                row["imp_yoy"], row["imp_months"], _ = quarter_yoy(im, target, last_allowed)
            w = data.wgt.get(code)
            if w is not None:
                row["weight_yoy"], wm, _ = quarter_yoy(w, target, last_allowed)
                if ok(row["weight_yoy"]) and ok(row["yoy"]) and wm == row["months"] and row["weight_yoy"] > -1:
                    row["price_yoy"] = (1 + row["yoy"]) / (1 + row["weight_yoy"]) - 1
            row["status"] = "정상" if row["months"] else (
                f"수집 멈춤 (마지막 {s.index.max()})" if s.index.max() < last_allowed - 1 else "이번 분기 자료 아직 없음")
        ser[code] = row
    stale = [r for r in ser.values() if str(r["status"]).startswith("수집 멈춤")]
    if stale:
        warn.append("수집이 멈춘 지표 %d개, 관련 기업 %d곳은 판정하지 못했습니다: %s" % (
            len(stale), sum(r["n_firms"] for r in stale), ", ".join(r["code"] for r in stale[:15])))
    hs_ok = [r for r in ser.values() if str(r["code"]).isdigit() and r["months"]]
    no_fc = [r["code"] for r in hs_ok if not ok(r["fc_yoy_target"]) and not ok(r["fc_yoy_next"])]
    if no_fc:
        warn.append(f"수출 예측이 없는 품목 {len(no_fc)}개 (이 품목에 연결된 기업은 방향 일치 점수만 빠짐). run_trade_forecast_parallel_v1.py 를 "
                    f"실행하면 채워집니다: {', '.join(no_fc[:15])}")
    n_un = int(data.map["code"].isin(data.unsupported).sum())
    if n_un:
        warn.append(f"통계청·FRED·광물 가격 등에 연결된 {n_un}개 기업은 이 버전에서 신호 1을 계산하지 않습니다.")

    def cell(df, q, t):
        return df.at[q, t] if q in df.index and t in df.columns else np.nan

    rows = []
    for t, m in data.map.iterrows():
        code = str(m["code"]) if ok(m["code"]) else None
        sr = ser.get(code, {})
        r = {"ticker": t, "name": m["name"] if ok(m["name"]) else t, "market": m["market"], "industry_group": m["industry_group"],
             "target_quarter": str(target), "driver_code": code, "driver_name": data.series_name(code),
             "driver_yoy": sr.get("yoy", np.nan), "driver_yoy_prev": sr.get("yoy_prev", np.nan),
             "driver_months": sr.get("months", 0), "driver_last_month": sr.get("last_month"),
             "price_yoy": sr.get("price_yoy", np.nan), "weight_yoy": sr.get("weight_yoy", np.nan),
             "map_grade": m["grade"] if ok(m["grade"]) else None, "map_source": m["source"] if ok(m["source"]) else None,
             "map_corr": m["corr_full"], "op_prev": cell(op, prev, t), "op_prev_ly": cell(op, prev - 4, t),
             "op_target_ly": cell(op, ly, t), "rev_target_ly": cell(rev, ly, t),
             **{c: sr.get(c) for c, _ in FC_COLS},
             "op_nowcast": nc["OP_hat"].get(t, np.nan), "rev_nowcast": nc["E"].get(t, np.nan),
             "rev_1y_yoy": y1["rev_yoy"].get(t, np.nan), "op_1y_hat": y1["op_hat"].get(t, np.nan),
             "op_1y_base": y1["op_base"].get(t, np.nan), "rev_1y_user_yoy": ur.get(t, np.nan),
             "imp_yoy": sr.get("imp_yoy", np.nan), "imp_months": sr.get("imp_months", 0)}
        r.update(agreement(r))
        s1 = r["driver_yoy"] > TH_DRIVER if ok(r["driver_yoy"]) else None
        s2 = r["op_prev"] > r["op_prev_ly"] if ok(r["op_prev"]) and ok(r["op_prev_ly"]) else None
        s3 = r["op_nowcast"] > r["op_target_ly"] if ok(r["op_nowcast"]) and ok(r["op_target_ly"]) else None
        r["s1_driver"], r["s2_prev_op"], r["s3_nowcast"] = yn(s1), yn(s2), yn(s3)
        r["n_signal"] = sum(bool(x) for x in (s1, s2, s3))
        # 과거: 이 지표가 기준을 넘었던 분기에 실제로 증익한 비율 (이번 분기 이전만)
        hq = [pd.Period(q, freq="Q") for q, y in sr.get("hist", []) if y > TH_DRIVER and pd.Period(q, freq="Q") < target]
        ups = [cell(op, q, t) > cell(op, q - 4, t) for q in hq if ok(cell(op, q, t)) and ok(cell(op, q - 4, t))]
        r["hist_n"], r["hist_up_rate"] = len(ups), (float(np.mean(ups)) if ups else np.nan)
        announced = nc["announced_at_snapshot"].get(t, 0) == 1 or (mode == "live" and ok(cell(op, target, t)))
        r["decision"], r["decision_reason"] = decide(r, announced)
        r["op_hist"] = [(str(q), cell(op, q, t)) for q in pd.period_range(target - 8, target - 1, freq="Q")]
        r["driver_hist"] = sr.get("hist", [])[-9:]
        r["evidence"], r["risk"] = explain(r, target)
        rows.append(r)
    df = pd.DataFrame(rows)
    order = {"핵심": 0, "관찰": 1, "주의": 2, "해당없음": 3, "판정불가": 4, "발표됨": 5}
    df["_o"] = df["decision"].map(order)
    df["_a"] = pd.to_numeric(df["agree_n"]) / pd.to_numeric(df["agree_total"])
    df = df.sort_values(["_o", "_a", "driver_yoy"], ascending=[True, False, False]).drop(columns="_a").drop(columns="_o")
    info = {"asof": asof, "target": target, "mode": mode, "nc_run": nc_run, "nc_time": nc_time, "warn": warn,
            "last_month": last_allowed}
    return df.reset_index(drop=True), ser, info


def decide(r, announced):
    if announced:
        return "발표됨", "이번 분기 실적이 이미 발표됨"
    miss = [n for n, k in (("지표", "s1_driver"), ("직전 분기 실적", "s2_prev_op"), ("nowcast", "s3_nowcast")) if r[k] is None]
    if miss:
        return "판정불가", ", ".join(miss) + " 자료 없음"
    if r["n_signal"] == 3:
        why = []
        if not r["op_nowcast"] > 0:
            return "해당없음", "추정 영업이익이 적자"
        if r["map_grade"] not in ("A", "B"):
            why.append("지표와 기업의 과거 관계가 약함(등급 없음)")
        if r["ticker"] in WEAK_LINK:
            why.append(WEAK_LINK[r["ticker"]])
        if r["hist_n"] >= MIN_HIST_N and r["hist_up_rate"] < MIN_HIST_RATE:
            why.append(f"과거에 이 지표가 늘었을 때 이익이 는 분기가 {pct(r['hist_up_rate'], False)}뿐임")
        g = growth(r["op_nowcast"], r["op_target_ly"])
        if ok(g) and g < MIN_OP_GAIN:
            why.append("추정 이익 증가폭이 작음")
        return ("관찰", "; ".join(why)) if why else ("핵심", "세 신호 모두 증가, 지표 연결 등급 " + r["map_grade"])
    if r["driver_yoy"] < 0 and r["n_signal"] == 0:
        return "주의", "지표, 직전 분기 실적, nowcast 가 모두 감소"
    return "해당없음", f"세 신호 중 {r['n_signal']}개만 해당"


def explain(r, target):
    """판정 근거와 반대 요인을 숫자가 든 문장으로 만든다. 모든 숫자는 위에서 계산한 값이다."""
    ev, rk = [], []
    if ok(r["driver_yoy"]):
        s = f"{r['driver_name']}: {target} {int(r['driver_months'])}개월 합계 전년비 {pct(r['driver_yoy'])}"
        if ok(r["driver_yoy_prev"]):
            s += f" (직전 분기 {pct(r['driver_yoy_prev'])})"
        if ok(r["price_yoy"]):
            s += f". 나눠 보면 kg당 단가 {pct(r['price_yoy'])}, 중량 {pct(r['weight_yoy'])}"
        ev.append(s)
    if ok(r["fc_yoy_target"]) or ok(r["fc_yoy_next"]):
        s = f"[참고] 수출 예측({r['fc_date']:%Y-%m-%d} 실행): "
        p = []
        if ok(r["fc_yoy_target"]):
            p.append(f"남은 {int(r['fc_months'])}개월을 예측으로 채우면 {target} {pct(r['fc_yoy_target'])}" if r["fc_months"]
                     else f"{target} 은 실적이 모두 나와 예측을 쓰지 않음")
        if ok(r["fc_yoy_next"]):
            p.append(f"다음 분기({target + 1}) {pct(r['fc_yoy_next'])}")
        s += ", ".join(p)
        if ok(r["fc_err"]):
            s += f". 최근 {int(r['fc_err_n'])}개월 예측은 실적과 보통 {pct(r['fc_err'], False)} 차이"
        ev.append(s)
    if r["s2_prev_op"] is not None:
        ev.append(f"직전 분기({target - 1}) 영업이익: {op_change(r['op_prev'], r['op_prev_ly'])}")
    if r["s3_nowcast"] is not None:
        ev.append(f"{target} 영업이익 추정(nowcast): {op_change(r['op_nowcast'], r['op_target_ly'])}")
    if ok(r["rev_1y_yoy"]):
        ev.append(f"앞으로 1년({target}~{target + 3}) 예측: 매출 {pct(r['rev_1y_yoy'])}, 영업이익 {op_change(r['op_1y_hat'], r['op_1y_base'])}"
                  + (f", 관련 품목 수출 {pct(r['fc_yoy_1y'])}" if ok(r["fc_yoy_1y"]) else ""))
    if ok(r["agree_n"]):
        ev.append(f"방향 일치 {agree_txt(r)} ({r['agree_list']}). 과거에 일치 개수가 같았던 경우 이번 분기 증익 {pct(r['agree_rate_q'], False)}, "
                  f"1년 이익 증가 {pct(r['agree_rate_1y'], False)}")
    if ok(r["imp_yoy"]):
        full = ok(r["agree_n"]) and r["agree_n"] == r["agree_total"] == 7
        ev.append(f"[확인] 같은 품목 수입: {int(r['imp_months'])}개월 합계 전년비 {pct(r['imp_yoy'])}" + (
            f". 7가지가 모두 일치하고 수입도 {'늘었던' if r['imp_yoy'] > 0 else '늘지 않았던'} 과거 기업의 증익 비율은 "
            f"{pct(IMP_HIST[bool(r['imp_yoy'] > 0)], False)}" if full else ""))
    if r["hist_n"]:
        ev.append(f"과거 기록: 이 지표가 {TH_DRIVER:.0%} 넘게 늘었던 {r['hist_n']}개 분기 중 "
                  f"{pct(r['hist_up_rate'], False)}에서 영업이익이 늘었음")
    if ok(r["driver_yoy"]) and r["driver_months"] < 3:
        rk.append(f"이번 분기 지표가 {int(r['driver_months'])}개월치뿐이라 남은 달에 바뀔 수 있음")
    if ok(r["driver_yoy"]) and ok(r["driver_yoy_prev"]) and r["driver_yoy"] < r["driver_yoy_prev"] - 0.10:
        rk.append("지표 증가율이 직전 분기보다 낮아짐")
    if ok(r["price_yoy"]) and ok(r["weight_yoy"]) and r["price_yoy"] > 0.1 and r["weight_yoy"] < 0:
        rk.append("단가만 오르고 중량은 줄어듦. 가격이 꺾이면 효과가 사라질 수 있음")
    if r["hist_n"] and r["hist_n"] < 8:
        rk.append("과거 비교 분기가 8개보다 적어 참고만 할 것")
    if r["hist_n"] and r["hist_up_rate"] < 0.6:
        rk.append("이 지표가 늘어도 이익이 늘지 않은 분기가 많았음")
    if ok(r["op_target_ly"]) and ok(r["rev_target_ly"]) and r["rev_target_ly"] > 0 \
            and abs(r["op_target_ly"]) < 0.02 * r["rev_target_ly"]:
        rk.append("작년 이익이 매출의 2% 미만이라 증가율이 크게 보일 수 있음")
    if ok(r["fc_yoy_target"]) and ok(r["driver_yoy"]) and r["fc_yoy_target"] <= TH_DRIVER < r["driver_yoy"]:
        rk.append(f"[참고] 수출 예측까지 넣으면 이번 분기 증가율이 {TH_DRIVER:.0%} 이하로 내려감")
    if ok(r["fc_yoy_next"]) and r["fc_yoy_next"] < 0:
        rk.append("[참고] 수출 예측으로는 다음 분기에 전년보다 줄어듦")
    if ok(r["fc_err"]) and r["fc_err"] > 0.25:
        rk.append("[참고] 이 품목의 수출 예측은 최근 많이 빗나가 비중을 낮춰 볼 것")
    if r["outlook_1y"] == "감소":
        rk.append("이번 분기는 좋아 보이지만 1년 예측은 모두 감소. 개선이 짧게 끝날 수 있음")
    if ok(r["rev_1y_user_yoy"]) and ok(r["rev_1y_yoy"]) and (r["rev_1y_user_yoy"] > 0) != (r["rev_1y_yoy"] > 0):
        rk.append(f"[참고] DB 에 저장된 매출 예측(Ensemble)은 {pct(r['rev_1y_user_yoy'])} 로 방향이 다름")
    if r["ticker"] in WEAK_LINK:
        rk.append(WEAK_LINK[r["ticker"]])
    return "\n".join(ev), "\n".join(rk)


# ================================================================ 채점
def score_runs(db, data, conn):
    """실적이 나온 과거 실행을 채점한다. 이미 채점한 기업은 건너뛴다 (처음 확인한 실적값 유지)."""
    s = db.read(f"SELECT s.run_id, s.ticker, s.target_quarter, s.decision, s.n_signal, s.op_nowcast FROM {T_SIG} s "
                f"LEFT JOIN {T_OUT} o ON o.run_id = s.run_id AND o.ticker = s.ticker "
                "WHERE o.ticker IS NULL AND s.decision NOT IN ('발표됨')")
    op, rev, out = data.fs["op"], data.fs["rev"], []
    for r in s.itertuples():
        q = pd.Period(r.target_quarter, freq="Q")
        if q not in op.index or (q - 4) not in op.index or r.ticker not in op.columns:
            continue
        a, b = op.at[q, r.ticker], op.at[q - 4, r.ticker]
        if not ok(a) or not ok(b):
            continue
        rv = rev.at[q, r.ticker] if q in rev.index and r.ticker in rev.columns else np.nan
        up = a > b
        hit = {"핵심": up, "관찰": up, "주의": not up}.get(r.decision)
        out.append({"run_id": r.run_id, "ticker": r.ticker, "target_quarter": r.target_quarter, "op_actual": a,
                    "op_actual_ly": b, "rev_actual": rv, "actual_up": up, "hit": yn(hit),
                    "op_nowcast_err_pct_rev": abs(float(r.op_nowcast) - a) / rv * 100 if ok(r.op_nowcast) and ok(rv) and rv > 0 else np.nan,
                    "scored_at": dt.datetime.now().replace(microsecond=0)})
    db.insert(conn, T_OUT, out)
    return len(out)


def scoreboard(db):
    """분기마다 마지막 실행 하나만 골라 판정별 실제 증익 비율을 낸다."""
    if not db.has(T_OUT):
        return pd.DataFrame()
    return db.read(f"""SELECT s.target_quarter, r.asof_date, r.mode, r.rule_version, s.decision, COUNT(*) AS n,
        AVG(o.actual_up) AS up_rate FROM {T_OUT} o JOIN {T_SIG} s ON s.run_id=o.run_id AND s.ticker=o.ticker
        JOIN {T_RUN} r ON r.run_id=o.run_id
        WHERE r.run_id IN (SELECT MAX(x.run_id) FROM {T_RUN} x GROUP BY x.target_quarter, x.rule_version)
        GROUP BY s.target_quarter, r.asof_date, r.mode, r.rule_version, s.decision
        ORDER BY s.target_quarter DESC""")


def agree_board(db):
    """실적이 나온 분기를 일치 개수별로 채점한다 (분기마다 마지막 실행 하나)."""
    return db.read(f"""SELECT s.target_quarter AS q, s.agree_total AS t, s.agree_n AS k, COUNT(*) AS n, AVG(o.actual_up) AS up_rate
        FROM {T_OUT} o JOIN {T_SIG} s ON s.run_id=o.run_id AND s.ticker=o.ticker
        WHERE s.agree_n IS NOT NULL AND s.run_id IN (SELECT MAX(x.run_id) FROM {T_RUN} x GROUP BY x.target_quarter, x.rule_version)
        GROUP BY s.target_quarter, s.agree_total, s.agree_n ORDER BY s.target_quarter DESC, s.agree_total DESC, s.agree_n DESC""")


# ================================================================ 보고서
CSS = """
:root{color-scheme:light}*{box-sizing:border-box}
body{margin:0;background:#f4f6f9;color:#1d2733;font:16px/1.65 'Malgun Gothic','Apple SD Gothic Neo',sans-serif}
main{max-width:1040px;margin:0 auto;padding:28px 18px 60px}
header{background:#003876;color:#fff;padding:26px 0}header div{max-width:1040px;margin:0 auto;padding:0 18px}
h1{font-size:26px;margin:0 0 6px}h2{font-size:20px;margin:38px 0 12px;color:#003876}h3{font-size:18px;margin:0}
p{margin:6px 0}.sub{color:#5a6775;font-size:14px}header .sub{color:#d5e1f0}
.box{background:#fff;border:1px solid #dbe2ea;border-radius:8px;padding:16px 18px;margin:12px 0}
.warn{border-left:5px solid #b45309}.nums{display:flex;flex-wrap:wrap;gap:12px}
.nums .box{flex:1 1 170px;margin:0}.nums b{display:block;font-size:28px;color:#003876;line-height:1.3}
table{border-collapse:collapse;width:100%;background:#fff;font-size:14.5px}
th,td{padding:8px 10px;border-bottom:1px solid #e3e8ee;text-align:left;vertical-align:top}
th{background:#eaf0f7;color:#003876;white-space:nowrap}td.r,th.r{text-align:right;white-space:nowrap}
.scroll{overflow-x:auto;border:1px solid #dbe2ea;border-radius:8px}
.card .top{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:baseline}
.card ul{margin:8px 0;padding-left:20px}.charts{display:flex;flex-wrap:wrap;gap:18px;margin-top:10px}
.charts figure{margin:0;flex:1 1 380px;min-width:0}figcaption{font-size:13.5px;color:#5a6775}svg{width:100%;height:auto;display:block}
.risk{background:#fdf6ec;border-radius:6px;padding:8px 12px;font-size:15px}
a{color:#1565C0}@media print{body{background:#fff}.card{break-inside:avoid}}
"""


def bars(items, fmt, last_label):
    """막대 하나에 값 하나. 마지막 막대(이번 분기)는 빗금으로 구분한다."""
    items = [(q, v) for q, v in items if ok(v)]
    if len(items) < 2:
        return "<p class='sub'>그릴 자료가 부족합니다.</p>"
    W, H, top, bot = 440, 170, 22, 24
    hi, lo = max(0, max(v for _, v in items)), min(0, min(v for _, v in items))
    span = (hi - lo) or 1
    pad = 14 if lo < 0 else 0
    y = lambda v: top + (hi - v) / span * (H - top - bot - pad)
    step = W / len(items)
    bw = min(24, step - 2)
    o = [f"<svg viewBox='0 0 {W} {H}' role='img' aria-label='{html.escape(', '.join(q + ' ' + fmt(v) for q, v in items))}'>"
         "<defs><pattern id='h' width='6' height='6' patternUnits='userSpaceOnUse' patternTransform='rotate(45)'>"
         "<rect width='6' height='6' fill='#d6e6f7'/><rect width='2.5' height='6' fill='#1565C0'/></pattern></defs>"]
    label = {0, len(items) - 1, max(range(len(items)), key=lambda i: items[i][1])}
    if len(items) - 2 in label and step < 60:
        label.discard(len(items) - 2)
    for i, (q, v) in enumerate(items):
        x, a, b = i * step + (step - bw) / 2, y(max(v, 0)), y(min(v, 0))
        h, last = max(b - a, 1.5), i == len(items) - 1
        rad = min(4, h)
        if v >= 0:
            d = f"M{x:.1f},{b:.1f}V{a + rad:.1f}Q{x:.1f},{a:.1f} {x + rad:.1f},{a:.1f}H{x + bw - rad:.1f}Q{x + bw:.1f},{a:.1f} {x + bw:.1f},{a + rad:.1f}V{b:.1f}Z"
        else:
            d = f"M{x:.1f},{a:.1f}V{a + h - rad:.1f}Q{x:.1f},{a + h:.1f} {x + rad:.1f},{a + h:.1f}H{x + bw - rad:.1f}Q{x + bw:.1f},{a + h:.1f} {x + bw:.1f},{a + h - rad:.1f}V{a:.1f}Z"
        tip = html.escape(f"{q}: {fmt(v)}" + (f" ({last_label})" if last else ""))
        o.append(f"<g><title>{tip}</title><rect x='{i * step:.1f}' y='0' width='{step:.1f}' height='{H}' fill='transparent'/>"
                 f"<path d='{d}' fill='{'url(#h)' if last else '#1565C0'}'" + (" stroke='#1565C0'" if last else "") + "/></g>")
        if i in label:
            ty = a - 6 if v >= 0 else a + h + 13
            o.append(f"<text x='{min(max(i * step + step / 2, 24), W - 26):.1f}' y='{ty:.1f}' text-anchor='middle' font-size='12' fill='#1d2733'>{fmt(v)}</text>")
        o.append(f"<text x='{i * step + step / 2:.1f}' y='{H - 6}' text-anchor='middle' font-size='11.5' fill='#5a6775'>{q[2:]}</text>")
    o.append(f"<line x1='0' x2='{W}' y1='{y(0):.1f}' y2='{y(0):.1f}' stroke='#8a97a6'/></svg>")
    return "".join(o)


def tbl(head, rows, right=()):
    th = "".join(f"<th{' class=r' if i in right else ''}>{h}</th>" for i, h in enumerate(head))
    tr = "".join("<tr>" + "".join(f"<td{' class=r' if i in right else ''}>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f"<div class=scroll><table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>"


def build_report(df, ser, info, sb, ab=None):
    """HTML(사람이 보는 문서)과 MD(DB 저장, AI 가 읽는 문서)를 같은 내용으로 만든다."""
    e, T = html.escape, info["target"]
    core, watch, caution = (df[df["decision"] == k] for k in ("핵심", "관찰", "주의"))
    scored = df[~df["decision"].isin(["판정불가", "발표됨"])]
    h, md = [], []
    title = f"실적 개선 예상 기업 {T.year}년 {T.quarter}분기"
    sub = (f"기준일 {info['asof']} · 지표는 {info['last_month']} 까지 · nowcast "
           + (f"{info['nc_time']:%Y-%m-%d}" if info["nc_run"] else "없음") + f" · 규칙 {RULE_VERSION}"
           + (" · 과거 재현(backfill)" if info["mode"] != "live" else ""))
    h.append(f"<!DOCTYPE html><html lang=ko><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
             f"<title>{title}</title><style>{CSS}</style></head><body><header><div><h1>{title}</h1><p class=sub>{e(sub)}</p></div></header><main>")
    md += [f"# {title}", "", sub, ""]
    lead = "작년 같은 분기보다 영업이익이 늘 것으로 예상되는 기업입니다. 실적에 대한 추정이며 주가 전망이 아닙니다."
    h.append(f"<p>{lead}</p>")
    md += [lead, ""]
    h.append("<div class=nums>" + "".join(f"<div class=box>{k}<b>{v}</b><span class=sub>{d}</span></div>" for k, v, d in (
        ("핵심 후보", len(core), "세 신호 모두 증가, 지표 연결 양호"), ("관찰 후보", len(watch), "세 신호 모두 증가, 연결 약함 등"),
        ("감익 주의", len(caution), "세 신호 모두 감소"), ("판정한 기업", len(scored), f"전체 {len(df):,}개 중"))) + "</div>")
    md += [f"- 핵심 후보 {len(core)}, 관찰 후보 {len(watch)}, 감익 주의 {len(caution)}, 판정한 기업 {len(scored)} / {len(df)}", ""]
    if info["warn"]:
        h.append("<div class='box warn'><b>먼저 확인할 점</b><ul>" + "".join(f"<li>{e(w)}</li>" for w in info["warn"]) + "</ul></div>")
        md += ["## 먼저 확인할 점", ""] + [f"- {w}" for w in info["warn"]] + [""]

    # 채점
    h.append("<h2>지난 예측은 얼마나 맞았나</h2>")
    md += ["## 지난 예측은 얼마나 맞았나", ""]
    if len(sb):
        rows = []
        for (q, a, mo, rv), d in sb.groupby(["target_quarter", "asof_date", "mode", "rule_version"], sort=False):
            d = d.set_index("decision").astype({"n": float, "up_rate": float})
            allr = d.loc[[x for x in d.index if x != "판정불가"]]
            f = lambda k: f"{d.at[k, 'up_rate'] * 100:.0f}% ({int(d.at[k, 'n'])}개사)" if k in d.index else "-"
            tot = (allr["n"] * allr["up_rate"]).sum() / allr["n"].sum() if allr["n"].sum() else np.nan
            rows.append([q + (" (과거 재현)" if mo != "live" else ""), str(a), f("핵심"), f("관찰"), f"{tot * 100:.0f}% ({int(allr['n'].sum())}개사)", f("주의")])
        hd = ["분기", "예측한 날", "핵심 후보", "관찰 후보", "판정한 기업 전체", "감익 주의"]
        h.append("<p>실제로 영업이익이 늘어난 기업의 비율입니다. 후보는 높을수록, 감익 주의는 낮을수록 잘 맞은 것입니다.</p>" + tbl(hd, rows, (2, 3, 4, 5)))
        md += ["실제로 영업이익이 늘어난 기업의 비율", "", "| " + " | ".join(hd) + " |", "|" + "---|" * len(hd)] + ["| " + " | ".join(r) + " |" for r in rows] + [""]
    else:
        h.append("<p>아직 채점할 수 있는 예측이 없습니다. 실적이 발표되면 다음 실행 때 자동으로 채점합니다.</p>")
        md += ["아직 채점할 수 있는 예측이 없음", ""]

    if ab is not None and len(ab):
        hd = ["분기", "방향 일치", "기업 수", "실제 증익 비율", "과거 시험의 비율"]
        rows = [[str(r.q), f"{int(r.k)}/{int(r.t)}", str(int(r.n)), pct(float(r.up_rate), False), pct(AGREE_HIST[int(r.t)][int(r.k)][0], False)] for r in ab.itertuples()]
        h.append("<p><b>방향 일치 개수별</b></p>" + tbl(hd, rows, (2, 3, 4)))
        md += ["방향 일치 개수별", "", "| " + " | ".join(hd) + " |", "|" + "---|" * 5] + ["| " + " | ".join(r) + " |" for r in rows] + [""]

    # 핵심 후보
    h.append("<h2>핵심 후보와 근거</h2>")
    md += ["## 핵심 후보와 근거", ""]
    if core.empty:
        h.append("<p>이번에는 조건을 모두 채운 기업이 없습니다.</p>")
        md += ["없음", ""]
    else:
        rows = [[f"<a href='#c{r.ticker}'>{e(str(r.name_))}</a>", e(str(r.industry_group)), e(r.driver_name),
                 f"<b>{agree_txt(r._asdict())}</b>", r.outlook_1y or "-", pct(r.driver_yoy), pct(r.imp_yoy), pct(r.fc_yoy_1y), pct(r.rev_1y_yoy),
                 eok(r.op_target_ly), eok(r.op_nowcast)] for r in core.rename(columns={"name": "name_"}).itertuples()]
        h.append("<p>방향 일치 개수가 많은 순서입니다. 7/7 은 일곱 가지가 모두 증가를 가리킨다는 뜻입니다.</p>"
                 + tbl(["기업", "업종", "관련 지표", "방향 일치", "1년 전망", "지표 전년비", "수입 전년비", "1년 수출 예측", "1년 매출 예측", "작년 이익", "추정 이익"], rows, (3, 5, 6, 7, 8, 9, 10)))
        hr = [[f"{k}/7", pct(a, False), pct(b, False)] for k, (a, b) in reversed(list(enumerate(AGREE_HIST[7])))]
        h.append("<p><b>방향 일치 개수와 과거 결과</b> (수출 지표 기업, 2018년~2026년 3분기 시험)</p>"
                 + tbl(["방향 일치", "이번 분기 이익이 늘어난 비율", "앞으로 1년 이익이 늘어난 비율"], hr, (1, 2)))
    for r in core.to_dict("records"):
        ev, rk = r["evidence"].split("\n"), [x for x in r["risk"].split("\n") if x]
        c1 = bars(r["driver_hist"], pct, f"{int(r['driver_months'])}개월 합계")
        c2 = bars(r["op_hist"] + [(str(T), r["op_nowcast"])], eok, "추정")
        h.append(f"<section class='box card' id='c{r['ticker']}'><div class=top><h3>{e(r['name'])} <span class=sub>{r['ticker']}</span></h3>"
                 f"<span class=sub>{e(str(r['industry_group']))} · 지표 연결 등급 {r['map_grade']}</span></div>"
                 "<ul>" + "".join(f"<li>{e(x)}</li>" for x in ev) + "</ul>"
                 + (f"<div class=risk><b>조심할 점</b><br>{'<br>'.join(e(x) for x in rk)}</div>" if rk else "")
                 + f"<div class=charts><figure><figcaption>{e(r['driver_name'])}, 분기별 전년비 (빗금 = 이번 분기)</figcaption>{c1}</figure>"
                 f"<figure><figcaption>분기 영업이익 (빗금 = 추정)</figcaption>{c2}</figure></div></section>")
        md += [f"### {r['name']} ({r['ticker']}) · {r['industry_group']} · 연결 등급 {r['map_grade']}", ""] + [f"- {x}" for x in ev]
        md += [f"- 조심할 점: {x}" for x in rk] + [""]

    # 업종 요약
    h.append("<h2>업종별로 보면</h2><p>각 업종에서 신호가 증가 쪽인 기업의 비율입니다.</p>")
    rows = []
    for g, d in scored.groupby("industry_group"):
        if len(d) >= 5:
            rows.append([g, len(d), d["s1_driver"].astype(float).mean(), d["s2_prev_op"].astype(float).mean(), d["s3_nowcast"].astype(float).mean(),
                         int(d["decision"].isin(["핵심", "관찰"]).sum()), int((d["decision"] == "주의").sum())])
    rows = [[e(str(r[0])), str(r[1]), pct(r[2], False), pct(r[3], False), pct(r[4], False), str(r[5]), str(r[6])]
            for r in sorted(rows, key=lambda r: -(r[2] + r[3] + r[4]))]
    hd = ["업종", "기업 수", "지표 10% 넘게 증가", "직전 분기 증익", "nowcast 증익", "후보", "감익 주의"]
    h.append(tbl(hd, rows, range(1, 7)))
    md += ["## 업종별 신호 비율", "", "| " + " | ".join(hd) + " |", "|" + "---|" * 7] + ["| " + " | ".join(r) + " |" for r in rows] + [""]

    # 지표 특이 사항
    s = [r for r in ser.values() if r["months"] and ok(r["yoy"])]
    up = sorted([r for r in s if r["yoy"] > TH_DRIVER and ok(r["hist_pct"]) and r["hist_pct"] >= .9], key=lambda r: -r["yoy"])[:20]
    dn = sorted([r for r in s if r["yoy"] < 0 and ok(r["hist_pct"]) and r["hist_pct"] <= .1], key=lambda r: r["yoy"])[:20]
    hd = ["지표", "이번 분기 전년비", "직전 분기", "단가", "중량", "연결된 기업"]
    for ttl, L in (("평소보다 크게 늘어난 지표", up), ("평소보다 크게 줄어든 지표", dn)):
        rows = []
        for r in L:
            f = df[df["driver_code"] == r["code"]]["name"].astype(str).tolist()
            rows.append([e(r["series_name"]), pct(r["yoy"]), pct(r["yoy_prev"]), pct(r["price_yoy"]), pct(r["weight_yoy"]),
                         e(", ".join(f[:5]) + (f" 외 {len(f) - 5}곳" if len(f) > 5 else ""))])
        h.append(f"<h2>{ttl}</h2><p>2016년 이후 자기 기록에서 상·하위 10%에 든 지표입니다.</p>" + (tbl(hd, rows, (1, 2, 3, 4)) if rows else "<p>없음</p>"))
        md += [f"## {ttl}", "", "| " + " | ".join(hd) + " |", "|" + "---|" * 6] + ["| " + " | ".join(html.unescape(c) for c in r) + " |" for r in rows] + [""]

    # 관찰, 주의
    for ttl, d, note in (("관찰 후보", watch, "세 신호는 모두 증가했지만 아래 이유로 핵심에서 뺀 기업입니다."),
                         ("감익 주의", caution, "지표, 직전 분기 실적, nowcast 가 모두 줄어든 기업입니다.")):
        rows = [[e(str(r["name"])), e(str(r["industry_group"])), e(r["driver_name"]), agree_txt(r), r["outlook_1y"] or "-", pct(r["driver_yoy"]), eok(r["op_target_ly"]),
                 eok(r["op_nowcast"])] + ([e(r["decision_reason"])] if ttl == "관찰 후보" else []) for r in d.to_dict("records")]
        hd = ["기업", "업종", "관련 지표", "방향 일치", "1년 전망", "지표 전년비", "작년 이익", "추정 이익"] + (["핵심이 아닌 이유"] if ttl == "관찰 후보" else [])
        h.append(f"<h2>{ttl} ({len(d)})</h2><p>{note}</p>" + (tbl(hd, rows, (3, 5, 6, 7)) if rows else "<p>없음</p>"))
        md += [f"## {ttl} ({len(d)})", "", note, "", "| " + " | ".join(hd) + " |", "|" + "---|" * len(hd)] + ["| " + " | ".join(html.unescape(c) for c in r) + " |" for r in rows] + [""]

    # 다음 분기 수출 전망 (참고)
    fx = [r for r in ser.values() if ok(r.get("fc_yoy_next"))]
    up = sorted([r for r in fx if r["fc_yoy_next"] > TH_DRIVER], key=lambda r: -r["fc_yoy_next"])[:15]
    dn = sorted([r for r in fx if r["fc_yoy_next"] < 0], key=lambda r: r["fc_yoy_next"])[:15]
    hd = ["지표", f"{T + 1} 전망", f"{T} 전망", "최근 예측 오차", "연결된 기업"]
    note = "품목별 수출 예측으로 본 다음 분기 전년비입니다. 예측이므로 후보를 고르는 데는 쓰지 않았습니다. 오차가 큰 품목은 참고만 하세요."
    h.append(f"<h2>다음 분기 수출 전망 (참고)</h2><p>{note}</p>")
    md += ["## 다음 분기 수출 전망 (참고)", "", note, ""]
    if not fx:
        h.append("<p>쓸 수 있는 수출 예측이 없습니다.</p>")
        md += ["쓸 수 있는 수출 예측이 없음", ""]
    for ttl, L in (("늘어날 것으로 예측된 품목", up), ("줄어들 것으로 예측된 품목", dn)):
        if not L:
            continue
        rows = []
        for r in L:
            f = df[df["driver_code"] == r["code"]]["name"].astype(str).tolist()
            rows.append([e(r["series_name"]), pct(r["fc_yoy_next"]), pct(r["fc_yoy_target"]), pct(r["fc_err"], False),
                         e(", ".join(f[:5]) + (f" 외 {len(f) - 5}곳" if len(f) > 5 else ""))])
        h.append(f"<p><b>{ttl}</b></p>" + tbl(hd, rows, (1, 2, 3)))
        md += [f"### {ttl}", "", "| " + " | ".join(hd) + " |", "|" + "---|" * 5] + ["| " + " | ".join(html.unescape(c) for c in r) + " |" for r in rows] + [""]

    how = [f"신호 1 지표: 기업마다 정해 둔 지표 하나의 이번 분기 전년비가 {TH_DRIVER:.0%}를 넘음. 자료가 나온 달만 작년 같은 달과 비교",
           "신호 2 직전 분기: 직전 분기 영업이익이 전년 같은 분기보다 많음", "신호 3 nowcast: 이번 분기 영업이익 추정이 작년 같은 분기보다 많음",
           f"핵심 후보: 셋 다 해당하고 지표 연결 등급이 A 나 B 이며 추정 이익이 흑자이고 {MIN_OP_GAIN:.0%} 이상 증가. 과거에 지표가 늘어도 이익이 늘지 않은 때가 더 많았던 기업은 관찰로 내림",
           "방향 일치: 지표 10% 초과, 직전 분기 증익, 이번 분기 매출 추정 증가, 이번 분기 이익 추정 증가, 1년 매출 예측 증가, 1년 이익 예측 증가, "
           "1년 수출 예측 증가 중 해당하는 개수. 수출 지표가 아닌 기업은 6개로 셈. 핵심과 관찰을 가르는 데는 쓰지 않고 순서를 정하는 데 씀",
           "수입 전년비: 연결된 품목과 같은 품목의 수입. 과거 시험에서 매출 방향에는 도움이 됐지만 이익 방향 점수는 높이지 못해 일치 개수에 넣지 않음. "
           "7가지가 모두 일치한 기업에서는 수입도 늘었을 때 증익 비율이 높았음(85% 대 74%). 여러 칸을 비교한 뒤 찾은 결과라 앞으로의 채점으로 다시 확인해야 함",
           "1년 매출·이익 예측: 최근 20개 분기의 매출과 이익률을 계절성을 고려해 연장. DB 에 저장된 매출 예측(Ensemble)은 비교용으로 함께 기록",
           "과거 비율은 이번 분기 매출·이익 추정 자리에 간단한 시계열 예측을 넣어 시험한 값. 상장폐지 기업이 빠져 있고 지표 연결을 과거 전체 자료로 골라 실제보다 높게 나왔을 수 있음",
           "지표 연결 등급은 지표와 매출의 과거 관계가 얼마나 뚜렷했는지를 뜻함 (fd_driver_ref_2g)",
           "수출 예측(korea_monthly_trade_forecast_v2)은 방향 일치에만 씀. 나온 달은 실적을, 안 나온 달은 예측을 써서 분기 전년비를 계산. "
           "후보 판정에는 쓰지 않고, 값과 최근 오차를 DB 에 쌓아 나중에 도움이 되는지 검증함",
           "한국 수출입 자료는 나중에 고쳐지는 일이 있는데 수정 이력이 없음. 과거 재현 결과는 당시 볼 수 있던 숫자와 조금 다를 수 있음",
           "계산에 쓴 값은 모두 DB 표 kr_earnings_signal 에 저장됨"]
    h.append("<h2>계산 방법</h2><div class=box><ul>" + "".join(f"<li>{e(x)}</li>" for x in how) + "</ul></div></main></body></html>")
    md += ["## 계산 방법", ""] + [f"- {x}" for x in how]
    return "".join(h), "\n".join(md)


# ================================================================ 저장과 실행
def out_dir(here):
    if OUT_DIR:
        p = Path(OUT_DIR)
    else:
        bases = [os.environ.get("OneDrive"), str(Path.home() / "OneDrive")]
        base = next((Path(b) / "INVESTMENT" for b in bases if b and (Path(b) / "INVESTMENT").exists()), None)
        p = base / "Index_market" / "Earnings_Signal" if base else here / "Earnings_Signal"
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_run(db, data, df, ser, info, run_id):
    sig_cols = ["ticker", "name", "market", "industry_group", "target_quarter", "decision", "decision_reason", "n_signal",
                "s1_driver", "s2_prev_op", "s3_nowcast", "driver_code", "driver_name", "driver_yoy", "driver_yoy_prev",
                "driver_months", "driver_last_month", "price_yoy", "weight_yoy", "map_grade", "map_source", "map_corr",
                "op_prev", "op_prev_ly", "op_target_ly", "op_nowcast", "rev_nowcast", "rev_target_ly", "hist_n",
                "hist_up_rate", "evidence", "risk"] + [c for c, _ in FC_COLS + AG_COLS]
    rows = []
    for r in df.to_dict("records"):
        d = {k: r[k] for k in sig_cols}
        d["run_id"] = run_id
        d["decision_reason"] = str(d["decision_reason"])[:300]
        d["evidence_json"] = json.dumps({
            "driver_yoy_hist": {q: round(float(v), 4) for q, v in r["driver_hist"] if ok(v)},
            "op_hist_won": {q: float(v) for q, v in r["op_hist"] if ok(v)}}, ensure_ascii=False)
        rows.append(d)
    srows = [{"run_id": run_id, "target_quarter": str(info["target"]),
              **{k: r[k] for k in ("code", "series_name", "yoy", "yoy_prev", "months", "last_month", "hist_pct", "price_yoy",
                                   "weight_yoy", "n_firms", "status", *[c for c, _ in FC_COLS])}} for r in ser.values()]
    params = {"TH_DRIVER": TH_DRIVER, "MIN_OP_GAIN": MIN_OP_GAIN, "MIN_HIST_N": MIN_HIST_N, "MIN_HIST_RATE": MIN_HIST_RATE, "MIN_ACTUAL_SHARE": MIN_ACTUAL_SHARE, "WEAK_LINK": WEAK_LINK}
    n = df["decision"].value_counts()
    run = {"run_id": run_id, "asof_date": info["asof"], "target_quarter": str(info["target"]),
           "target_period_end": info["target"].end_time.date(), "mode": info["mode"], "rule_version": RULE_VERSION,
           "code_version": CODE_VERSION, "params_json": json.dumps(params, ensure_ascii=False), "nowcast_run_id": info["nc_run"],
           "n_universe": len(df), "n_scored": int((~df["decision"].isin(["판정불가", "발표됨"])).sum()),
           "n_core": int(n.get("핵심", 0)), "n_watch": int(n.get("관찰", 0)), "n_caution": int(n.get("주의", 0)),
           "warnings": "\n".join(info["warn"])}
    # 한 번에 저장한다. 중간에 오류가 나면 이 실행은 전혀 저장되지 않는다.
    with db.engine.begin() as c:
        db.insert(c, T_RUN, [run])
        db.insert(c, T_SIG, rows)
        db.insert(c, T_SER, srows)


def main():
    here = Path(__file__).resolve().parent
    root = find_root(here)
    sys.path.insert(0, str(root / "DATA"))
    sys.path.insert(1, str(root))
    from config import get_db_info, get_engine
    db = DB(get_engine(get_db_info()))
    data = Data(db)
    asof = pd.Timestamp(ASOF).date() if ASOF else dt.date.today()
    target = pd.Period(TARGET, freq="Q") if TARGET else pick_target(data, asof)
    now = dt.datetime.now()
    run_id = now.strftime("%Y%m%d_%H%M%S")

    if SAVE_DB:
        db.ddl()
        if BACKFILL_FIRST and db.read(f"SELECT COUNT(*) AS n FROM {T_RUN}")["n"].iloc[0] == 0:
            b_asof, b_q = pd.Timestamp(BACKFILL_FIRST[0]).date(), pd.Period(BACKFILL_FIRST[1], freq="Q")
            if b_q < target:
                print(f"    첫 실행: {b_q} 를 {b_asof} 기준으로 다시 계산해 채점합니다")
                b = compute(data, b_asof, b_q, "backfill")
                b_id = pd.Timestamp(b_asof).strftime("%Y%m%d") + "_backfill"
                save_run(db, data, *b, b_id)
                hh, mm = build_report(*b, pd.DataFrame())
                with db.engine.begin() as c:
                    c.execute(text(f"UPDATE {T_RUN} SET report_md=:m, report_html=:h WHERE run_id=:r"), {"m": mm, "h": hh, "r": b_id})

    print(f"4/5 {target} 신호 계산 중 (기준일 {asof}) ...")
    df, ser, info = compute(data, asof, target, "live" if not ASOF else "backfill")
    n_new, sb, ab = 0, pd.DataFrame(), None
    if SAVE_DB:
        save_run(db, data, df, ser, info, run_id)
        with db.engine.begin() as c:
            n_new = score_runs(db, data, c)
        sb, ab = scoreboard(db), agree_board(db)
    print("5/5 보고서 만드는 중 ...")
    page, md = build_report(df, ser, info, sb, ab)
    if SAVE_DB:
        with db.engine.begin() as c:
            c.execute(text(f"UPDATE {T_RUN} SET report_md=:m, report_html=:h WHERE run_id=:r"), {"m": md, "h": page, "r": run_id})
    out = out_dir(here)
    stem = f"earnings_signal_{target}_{asof:%Y%m%d}_v4"
    (out / (stem + ".html")).write_text(page, encoding="utf-8")
    df.drop(columns=["op_hist", "driver_hist"]).to_csv(out / (stem + ".csv"), index=False, encoding="utf-8-sig")

    print("\n================ 결과 ================")
    for w in info["warn"]:
        print("[확인]", w)
    n = df["decision"].value_counts()
    print(f"{target} 핵심 후보 {n.get('핵심', 0)}곳, 관찰 후보 {n.get('관찰', 0)}곳, 감익 주의 {n.get('주의', 0)}곳")
    core = df[df["decision"] == "핵심"]
    print("핵심 (방향 일치 많은 순):", ", ".join(f"{r['name']} {agree_txt(r)}" for r in core.to_dict("records")) or "없음")
    full = core[pd.to_numeric(core["agree_n"]) == pd.to_numeric(core["agree_total"])]
    print(f"그중 모든 요인이 증가를 가리키는 기업 {len(full)}곳:", ", ".join(full["name"].astype(str)) or "없음")
    imp = full[(pd.to_numeric(full["imp_yoy"]) > 0) & (pd.to_numeric(full["agree_total"]) == 7)]
    print(f"거기에 같은 품목 수입도 늘어난 기업 {len(imp)}곳:", ", ".join(imp["name"].astype(str)) or "없음")
    print(f"DB 저장: {'run_id ' + run_id + ', 새로 채점 ' + str(n_new) + '건' if SAVE_DB else '안 함 (SAVE_DB=False)'}")
    print("보고서:", out / (stem + ".html"))
    try:
        if os.name == "nt":
            os.startfile(str(out / (stem + ".html")))
    except OSError:
        pass


if __name__ == "__main__":
    main()
