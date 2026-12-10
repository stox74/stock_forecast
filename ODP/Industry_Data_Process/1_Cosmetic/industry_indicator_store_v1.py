# -*- coding: utf-8 -*-
"""
industry_indicator_store_v1.py -- 업종 지표 공용 저장소 (모든 업종이 같이 쓰는 중복 방지 DB 층, v1 2026-12-10)

왜 필요한가
  반도체는 korea_semiconductor_indicators, 건설은 construction_series CSV 처럼 업종마다 따로 저장하면
  미국 10년 금리, 원/달러 환율, 소비자심리지수 같은 같은 경제 데이터가 업종 수만큼 쌓인다.
  이 모듈은 '같은 원자료 + 같은 계산'이면 업종이 달라도 한 번만 저장한다.

규칙
  1) 시리즈 키 = 레시피(recipe). 원자료가 어디서 왔고 어떤 계산을 했는지를 글자로 적은 것.
       fred|DGS10                      FRED DGS10 원계열
       fred|DGS10|yoy                  그 전년비
       tour|E|중국                      관광공사 방한 중국인
       trade|3304|exp_usd              관세청 V7 HS 3304 수출금액
       trade|330410+330420|exp_usd     HS 두 개 합
       kcs|3304_CN|exp_dlr             관세청 국가별 (중국향 3304)
       kosis|kosis_ab12...             KOSIS 시리즈
       ecos|731Y004|0000053            ECOS 통계표/항목
     -> 화장품이든 반도체든 같은 레시피면 같은 키라서 값은 한 벌만 저장된다.
  2) 업종별 이름은 map 표에만 둔다 (industry, name -> series_key). 이름이 달라도 데이터는 하나.
  3) 레시피를 알 수 없는 옛 결과(반도체·건설 CSV)를 가져올 때는 '값 지문'으로 한 번 더 확인한다.
     이미 저장된 시리즈와 겹치는 구간 값이 같으면(12개월 이상, 상대오차 1e-6 이하) 새로 만들지 않고 기존 키를 쓴다.
  4) 값 쓰기: 처음 보는 (키, 월)만 INSERT, 값이 바뀐 행만 UPDATE (+ vintage 에 이력),
     같은 값은 아무것도 쓰지 않는다 (중복 적재 없음, updated_at 도 그대로).

테이블 (investar, STD-1)
  kr_industry_indicator_info     시리즈 설명표 (PK series_key)
  kr_industry_indicator_data     값 (PK series_key, period_end)
  kr_industry_indicator_vintage  새로 들어오거나 바뀐 값 이력
  kr_industry_indicator_map      업종별 지표 이름 -> 시리즈 키 (PK industry, name), ★ 여부, 그룹, 지표상회 이름

사용 (다른 코드에서)
  from industry_indicator_store_v1 import IndicatorStore
  st = IndicatorStore(engine)            # SQLAlchemy engine (DATA/config.get_engine)
  st.ensure_tables()
  rep = st.save(industry="화장품", long_df=..., meta_df=...)   # meta_df 에 series_key 컬럼 필요
  st.import_legacy("반도체", long_df, meta_df)                  # 옛 결과 가져오기 (레시피 추정 + 값 지문)
  st.load(industry="화장품")                                     # 업종 이름으로 읽기 (long)

코드에 이모지 없음. Python 3.9.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

T_INFO = "kr_industry_indicator_info"
T_DATA = "kr_industry_indicator_data"
T_VIN = "kr_industry_indicator_vintage"
T_MAP = "kr_industry_indicator_map"
KST = timezone(timedelta(hours=9))
REL_TOL = 1e-9          # 이보다 작게 바뀐 값은 '같은 값'으로 본다
FP_MIN_OVERLAP = 12     # 값 지문 비교에 필요한 최소 겹침 개월
FP_REL_TOL = 1e-6


def now_kst() -> datetime:
    return datetime.now(KST).replace(tzinfo=None, microsecond=0)


def _opts(dialect: str) -> str:
    return " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci" if dialect == "mysql" else ""


def ddl(dialect: str) -> List[str]:
    my = dialect == "mysql"
    upd = "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP" if my \
        else "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
    auto = "BIGINT NOT NULL AUTO_INCREMENT" if my else "INTEGER"
    pk_auto = "PRIMARY KEY (id)" if my else "PRIMARY KEY (id)"
    o = _opts(dialect)
    out = [
        f"""CREATE TABLE IF NOT EXISTS {T_INFO} (
    series_key         VARCHAR(200) NOT NULL,
    base_key           VARCHAR(200) NOT NULL,
    transform          VARCHAR(30)  NULL,
    name               VARCHAR(150) NOT NULL,
    category           VARCHAR(40)  NULL,
    unit               VARCHAR(40)  NULL,
    freq               CHAR(1)      NOT NULL DEFAULT 'M',
    source             VARCHAR(200) NULL,
    description        VARCHAR(500) NULL,
    first_collected_at DATETIME     NOT NULL,
    last_collected_at  DATETIME     NOT NULL,
    created_at         TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         {upd},
    PRIMARY KEY (series_key)
){o}""",
        f"""CREATE TABLE IF NOT EXISTS {T_DATA} (
    series_key         VARCHAR(200) NOT NULL,
    period_end         DATE         NOT NULL,
    freq               CHAR(1)      NOT NULL DEFAULT 'M',
    value              DOUBLE       NULL,
    first_collected_at DATETIME     NOT NULL,
    last_collected_at  DATETIME     NOT NULL,
    created_at         TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         {upd},
    PRIMARY KEY (series_key, period_end)
){o}""",
        f"""CREATE TABLE IF NOT EXISTS {T_VIN} (
    id           {auto},
    series_key   VARCHAR(200) NOT NULL,
    period_end   DATE         NOT NULL,
    value        DOUBLE       NULL,
    change_type  VARCHAR(10)  NOT NULL,
    collected_at DATETIME     NOT NULL,
    {pk_auto}
){o}""",
        f"""CREATE TABLE IF NOT EXISTS {T_MAP} (
    industry     VARCHAR(30)  NOT NULL,
    name         VARCHAR(150) NOT NULL,
    series_key   VARCHAR(200) NOT NULL,
    star         TINYINT      NOT NULL DEFAULT 0,
    grp          VARCHAR(60)  NULL,
    jipyo_name   VARCHAR(150) NULL,
    sort_order   INT          NULL,
    first_collected_at DATETIME NOT NULL,
    last_collected_at  DATETIME NOT NULL,
    PRIMARY KEY (industry, name)
){o}""",
    ]
    if my:
        out.append(f"CREATE INDEX IF NOT EXISTS idx_{T_DATA}_pe ON {T_DATA} (period_end)")
        out.append(f"CREATE INDEX IF NOT EXISTS idx_{T_MAP}_key ON {T_MAP} (series_key)")
        out.append(f"CREATE INDEX IF NOT EXISTS idx_{T_VIN}_key ON {T_VIN} (series_key, period_end, collected_at)")
    return out


def recipe_from_legacy_source(source: str, name: str) -> Optional[str]:
    """옛 결과의 meta.source 글자에서 레시피를 추정 (모르면 None -> 값 지문으로 판정)."""
    s = str(source or "").strip()
    m = re.match(r"^FRED\s+([A-Z0-9_]+)$", s)
    if m:
        return f"fred|{m.group(1)}"
    m = re.match(r"^ECOS\s+([0-9A-Z]+)/([0-9A-Z]+)$", s)
    if m:
        return f"ecos|{m.group(1)}|{m.group(2)}"
    m = re.match(r"^FDR\s+(\S+)$", s)
    if m:
        return f"fdr|{m.group(1)}"
    if s == "OECD CLI" and name.startswith("CLI_"):
        return f"oecd_cli|{name[4:].split('_')[0]}"
    return None


# 파생 이름 꼬리 -> transform (semiconductor_indicator_builder_v4 규칙과 같음)
DERIVE_SUFFIX = [("(3M)YoY", "3m_yoy"), ("(4Q)YoY", "4q_yoy"), ("(3M평균)", "3m"), ("(12M합)", "12m"),
                 ("(4Q합)", "4q"), ("_전기차", "diff1"), ("_6M변화", "diff6"), ("YoY", "yoy")]


TRANSFORMS = {"yoy", "3m", "3m_yoy", "12m", "4q", "4q_yoy", "diff1", "diff6", "vs2019"}


def split_derived(name: str) -> Tuple[str, Optional[str]]:
    for suf, tr in DERIVE_SUFFIX:
        if name.endswith(suf) and len(name) > len(suf):
            return name[: -len(suf)], tr
    return name, None


class IndicatorStore:
    def __init__(self, engine, verbose: bool = True):
        self.e = engine
        self.dialect = "mysql" if engine.dialect.name in ("mysql", "mariadb") else engine.dialect.name
        self.verbose = verbose

    # ------------------------------------------------------------------ 기본
    def _q(self, sql: str, **p) -> pd.DataFrame:
        from sqlalchemy import text
        with self.e.connect() as cx:
            return pd.read_sql(text(sql), cx, params=p)

    def ensure_tables(self) -> None:
        from sqlalchemy import text
        with self.e.begin() as cx:
            for s in ddl(self.dialect):
                try:
                    cx.execute(text(s))
                except Exception as ex:   # 인덱스가 이미 있으면 MariaDB 가 오류를 냄 -> 무시
                    if "CREATE INDEX" not in s:
                        raise
                    _ = ex

    def _in_list(self, col: str, values: List[str], prefix: str = "k") -> Tuple[str, dict]:
        ph = ", ".join(f":{prefix}{i}" for i in range(len(values)))
        return f"{col} IN ({ph})", {f"{prefix}{i}": v for i, v in enumerate(values)}

    def existing_values(self, keys: List[str]) -> pd.DataFrame:
        if not keys:
            return pd.DataFrame(columns=["series_key", "period_end", "value"])
        out = []
        for i in range(0, len(keys), 300):
            cond, p = self._in_list("series_key", keys[i:i + 300])
            out.append(self._q(f"SELECT series_key, period_end, value FROM {T_DATA} WHERE {cond}", **p))
        df = pd.concat(out, ignore_index=True)
        df["period_end"] = pd.to_datetime(df["period_end"])
        return df

    def info(self) -> pd.DataFrame:
        return self._q(f"SELECT * FROM {T_INFO}")

    # ------------------------------------------------------------------ 값 지문
    def find_same_series(self, s: pd.Series, freq: str, exclude: Optional[str] = None) -> Optional[str]:
        """이미 저장된 시리즈 중 값이 같은 것을 찾는다 (겹침 FP_MIN_OVERLAP 이상, 상대오차 FP_REL_TOL 이하)."""
        s = s.dropna()
        if len(s) < FP_MIN_OVERLAP:
            return None
        tail = s.iloc[-36:]
        lo, hi = tail.index.min().date(), tail.index.max().date()
        cand = self._q(f"""SELECT d.series_key, d.period_end, d.value FROM {T_DATA} d
                           WHERE d.freq = :f AND d.period_end BETWEEN :a AND :b""", f=freq, a=lo, b=hi)
        if cand.empty:
            return None
        cand["period_end"] = pd.to_datetime(cand["period_end"])
        for key, g in cand.groupby("series_key"):
            if key == exclude:
                continue
            o = pd.Series(g["value"].values, index=g["period_end"]).reindex(tail.index)
            j = pd.concat([tail, o], axis=1).dropna()
            if len(j) < FP_MIN_OVERLAP:
                continue
            a, b = j.iloc[:, 0].values, j.iloc[:, 1].values
            rel = np.abs(a - b) / np.maximum(1e-12, np.maximum(np.abs(a), np.abs(b)))
            if float(np.nanmax(rel)) <= FP_REL_TOL:
                return str(key)
        return None

    # ------------------------------------------------------------------ 저장
    def save(self, industry: str, long_df: pd.DataFrame, meta_df: pd.DataFrame,
             fingerprint: bool = True, dry_run: bool = False) -> pd.DataFrame:
        """long_df(name, period_end, value) + meta_df(name, series_key, category, unit, source, freq,
        description, [star, grp, jipyo_name, sort_order]) 를 저장. 반환: 시리즈별 new/revised/same 건수."""
        from sqlalchemy import text
        ts = now_kst()
        meta = meta_df.copy()
        if "series_key" not in meta:
            raise KeyError("meta_df 에 series_key 컬럼이 필요합니다")
        for c, d in (("star", 0), ("grp", None), ("jipyo_name", None), ("sort_order", None),
                     ("description", ""), ("category", ""), ("unit", ""), ("source", ""), ("freq", "M")):
            if c not in meta:
                meta[c] = d
        d = long_df.copy()
        d["period_end"] = pd.to_datetime(d["period_end"])
        d = d.dropna(subset=["value"]).merge(meta[["name", "series_key", "freq"]], on="name", how="inner")

        has_tables = self._has_table(T_DATA) and self._has_table(T_INFO)
        if not has_tables and not dry_run:
            raise RuntimeError("공용 저장소 테이블이 없습니다. ensure_tables() 를 먼저 실행하세요")
        known = set(self.info()["series_key"]) if has_tables else set()
        fingerprint = fingerprint and has_tables
        # 레시피 키가 처음이면, 값 지문으로 같은 시리즈가 이미 있는지 확인 (다른 업종이 다른 레시피로 넣은 경우)
        remap = {}
        if fingerprint:
            for key, g in d.groupby("series_key"):
                if key in known:
                    continue
                s = pd.Series(g["value"].values, index=g["period_end"]).sort_index()
                hit = self.find_same_series(s, str(g["freq"].iloc[0]))
                if hit:
                    remap[key] = hit
        if remap:
            if self.verbose:
                print(f"  [중복 판정] 값이 같은 기존 시리즈로 연결 {len(remap)}건: "
                      + "; ".join(f"{a} -> {b}" for a, b in list(remap.items())[:5]))
            meta["series_key"] = meta["series_key"].replace(remap)
            d["series_key"] = d["series_key"].replace(remap)

        old = self.existing_values(sorted(d["series_key"].unique())) if (known or remap) else \
            pd.DataFrame(columns=["series_key", "period_end", "value"])
        m = d.merge(old.rename(columns={"value": "old"}), on=["series_key", "period_end"], how="left")
        m["is_new"] = ~m.set_index(["series_key", "period_end"]).index.isin(
            old.set_index(["series_key", "period_end"]).index)
        diff = (m["value"] - m["old"]).abs()
        tol = REL_TOL * np.maximum(1.0, m["old"].abs().fillna(0))
        m["is_rev"] = (~m["is_new"]) & (diff > tol)
        # 같은 키가 이 묶음 안에서 두 번 나오면 (두 이름이 같은 레시피) 한 번만 쓴다
        m = m.drop_duplicates(subset=["series_key", "period_end"], keep="last")

        rep = m.groupby("series_key").agg(new=("is_new", "sum"), revised=("is_rev", "sum"), rows=("value", "size"))
        rep["same"] = rep["rows"] - rep["new"] - rep["revised"]
        if dry_run:
            return rep.reset_index()

        new_rows = m[m["is_new"]]
        rev_rows = m[m["is_rev"]]
        meta_u = meta.drop_duplicates(subset=["series_key"], keep="first")
        with self.e.begin() as cx:
            for r in meta_u.itertuples(index=False):
                if r.series_key in known:
                    cx.execute(text(f"UPDATE {T_INFO} SET last_collected_at=:t WHERE series_key=:k"),
                               {"t": ts, "k": r.series_key})
                    continue
                base, tr = (r.series_key.rsplit("|", 1) + [None])[:2] if self._is_derived_key(r.series_key) \
                    else (r.series_key, None)
                cx.execute(text(f"""INSERT INTO {T_INFO} (series_key, base_key, transform, name, category, unit, freq,
                        source, description, first_collected_at, last_collected_at)
                        VALUES (:k, :b, :tr, :n, :c, :u, :f, :s, :d, :t, :t)"""),
                           {"k": r.series_key, "b": base, "tr": tr, "n": r.name, "c": r.category, "u": r.unit,
                            "f": r.freq, "s": str(r.source)[:200], "d": str(r.description or "")[:500], "t": ts})
                known.add(r.series_key)
            if len(new_rows):
                cx.execute(text(f"""INSERT INTO {T_DATA} (series_key, period_end, freq, value, first_collected_at,
                        last_collected_at) VALUES (:k, :p, :f, :v, :t, :t)"""),
                           [{"k": r.series_key, "p": r.period_end.date(), "f": r.freq, "v": float(r.value), "t": ts}
                            for r in new_rows.itertuples(index=False)])
                cx.execute(text(f"""INSERT INTO {T_VIN} (series_key, period_end, value, change_type, collected_at)
                        VALUES (:k, :p, :v, 'new', :t)"""),
                           [{"k": r.series_key, "p": r.period_end.date(), "v": float(r.value), "t": ts}
                            for r in new_rows.itertuples(index=False)])
            if len(rev_rows):
                cx.execute(text(f"""UPDATE {T_DATA} SET value=:v, last_collected_at=:t
                        WHERE series_key=:k AND period_end=:p"""),
                           [{"k": r.series_key, "p": r.period_end.date(), "v": float(r.value), "t": ts}
                            for r in rev_rows.itertuples(index=False)])
                cx.execute(text(f"""INSERT INTO {T_VIN} (series_key, period_end, value, change_type, collected_at)
                        VALUES (:k, :p, :v, 'revised', :t)"""),
                           [{"k": r.series_key, "p": r.period_end.date(), "v": float(r.value), "t": ts}
                            for r in rev_rows.itertuples(index=False)])
            # 업종 이름 지도
            cur = self._q_cx(cx, f"SELECT name, series_key FROM {T_MAP} WHERE industry = :i", i=industry)
            cur_map = dict(zip(cur["name"], cur["series_key"]))
            for r in meta.itertuples(index=False):
                star = 0 if pd.isna(r.star) else int(r.star)
                so = None if r.sort_order is None or (isinstance(r.sort_order, float) and np.isnan(r.sort_order)) \
                    else int(r.sort_order)
                p = {"i": industry, "n": r.name, "k": r.series_key, "s": star, "g": r.grp, "j": r.jipyo_name,
                     "o": so, "t": ts}
                if r.name in cur_map:
                    cx.execute(text(f"""UPDATE {T_MAP} SET series_key=:k, star=:s, grp=:g, jipyo_name=:j, sort_order=:o,
                            last_collected_at=:t WHERE industry=:i AND name=:n"""), p)
                else:
                    cx.execute(text(f"""INSERT INTO {T_MAP} (industry, name, series_key, star, grp, jipyo_name,
                            sort_order, first_collected_at, last_collected_at)
                            VALUES (:i, :n, :k, :s, :g, :j, :o, :t, :t)"""), p)
        if self.verbose:
            print(f"  [{industry}] 시리즈 {len(rep)}개 | 새 값 {int(rep['new'].sum()):,} | 수정 {int(rep['revised'].sum()):,} "
                  f"| 같은 값(쓰기 생략) {int(rep['same'].sum()):,}")
        return rep.reset_index()

    @staticmethod
    def _is_derived_key(k: str) -> bool:
        return k.rsplit("|", 1)[-1] in TRANSFORMS if "|" in k else False

    def _has_table(self, t: str) -> bool:
        from sqlalchemy import inspect
        return t in inspect(self.e).get_table_names()

    @staticmethod
    def _q_cx(cx, sql, **p) -> pd.DataFrame:
        from sqlalchemy import text
        return pd.read_sql(text(sql), cx, params=p)

    # ------------------------------------------------------------------ 옛 결과 가져오기
    def import_legacy(self, industry: str, long_df: pd.DataFrame, meta_df: Optional[pd.DataFrame] = None,
                      dry_run: bool = False) -> pd.DataFrame:
        """반도체(korea_semiconductor_indicators / semiconductor_series CSV), 건설(construction_series CSV) 처럼
        레시피가 없는 결과를 공용 저장소로 옮긴다. 레시피를 알 수 있으면 그 키, 모르면 legacy|업종|이름.
        어느 쪽이든 저장 직전에 값 지문으로 기존 시리즈와 같은지 확인해 같으면 기존 키에 연결만 한다."""
        meta = meta_df.copy() if meta_df is not None else pd.DataFrame({"name": long_df["name"].unique()})
        for c in ("category", "unit", "source", "freq", "description"):
            if c not in meta:
                meta[c] = "M" if c == "freq" else ""
        keys = []
        src_of = dict(zip(meta["name"], meta["source"]))
        for nm in meta["name"]:
            base_nm, tr = split_derived(nm)
            rec = recipe_from_legacy_source(src_of.get(base_nm, src_of.get(nm, "")), base_nm)
            if rec is None:
                rec = f"legacy|{industry}|{base_nm}"
            keys.append(rec + (f"|{tr}" if tr else ""))
        meta["series_key"] = keys
        return self.save(industry, long_df, meta, fingerprint=True, dry_run=dry_run)

    # ------------------------------------------------------------------ 읽기
    def load(self, industry: Optional[str] = None, names: Optional[List[str]] = None) -> pd.DataFrame:
        """업종 이름 기준 long (name, period_end, value). industry 없으면 series_key 를 name 으로."""
        if industry:
            sql = f"""SELECT m.name, d.period_end, d.value, m.series_key FROM {T_MAP} m
                      JOIN {T_DATA} d ON d.series_key = m.series_key WHERE m.industry = :i"""
            df = self._q(sql, i=industry)
        else:
            df = self._q(f"SELECT series_key AS name, period_end, value, series_key FROM {T_DATA}")
        if names:
            df = df[df["name"].isin(names)]
        df["period_end"] = pd.to_datetime(df["period_end"])
        return df.sort_values(["name", "period_end"]).reset_index(drop=True)

    def shared_report(self) -> pd.DataFrame:
        """여러 업종이 함께 쓰는 시리즈 (중복 없이 한 벌만 저장된 것)."""
        m = self._q(f"SELECT industry, name, series_key FROM {T_MAP}")
        g = m.groupby("series_key").agg(industries=("industry", lambda x: ", ".join(sorted(set(x)))),
                                        names=("name", lambda x: " / ".join(sorted(set(x)))),
                                        n=("industry", "nunique")).reset_index()
        return g[g["n"] > 1].sort_values("n", ascending=False)
