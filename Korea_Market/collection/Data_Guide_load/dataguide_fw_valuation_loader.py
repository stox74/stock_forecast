"""
dataguide_fw_valuation_loader.py

DataGuide 엑셀의 fw_PE / fw_PB 시트(월간, Fwd.12M 컨센서스 배수)를
long format 으로 변환해 MariaDB `korea_fw_valuation_from_DG` 테이블에 적재한다.

- 기존 `dataguide_fs_loader.load_dataguide_to_db` (재무 시트: IS/BS/CF/stock) 는 수정하지 않는다.
  밸류에이션 배수는 월간 시계열이라 재무 테이블(분기)과 분리 저장한다.
- 테이블 PK = (date, ticker, item_code) -> ON DUPLICATE KEY UPDATE 로 반복 실행 안전.
- DataGuide 마지막 행은 '최근일자'(예: 2026-12-01) 로 월말이 아닌 부분월 값이다.
  is_partial=1 로 표시하고, 다음 적재 때 같은 (market, item_code) 의 이전 부분월 행을
  지운 뒤 다시 넣어 stale 값이 남지 않게 한다.

Python 3.9 호환 (typing.Optional 사용).
"""
import datetime as _dt
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Union

import numpy as np
import pandas as pd

TABLE_NAME = "korea_fw_valuation_from_DG"

# DataGuide 아이템코드 -> 짧은 라벨 (지표 이름 생성용)
ITEM_LABELS = {
    "FM30041400": "fwd_PE",   # P/E(Fwd.12M)(배)
    "FM30041450": "fwd_PB",   # P/B(Fwd.12M)(배)
}

DEFAULT_SHEETS = ("fw_PE", "fw_PB")

CREATE_TABLE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
    date            DATE         NOT NULL,
    ticker          VARCHAR(10)  NOT NULL,
    item_code       VARCHAR(20)  NOT NULL,
    company_name    VARCHAR(100) NULL,
    indicator       VARCHAR(100) NULL,
    value           DOUBLE       NULL,
    market          VARCHAR(5)   NULL,
    sheet           VARCHAR(20)  NULL,
    consensus_basis VARCHAR(20)  NULL,
    is_partial      TINYINT(1)   NOT NULL DEFAULT 0,
    created_at      TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (date, ticker, item_code),
    KEY idx_ticker_item_date (ticker, item_code, date),
    KEY idx_market_item (market, item_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
"""

UPSERT_SQL = f"""
INSERT INTO {TABLE_NAME}
    (date, ticker, item_code, company_name, indicator, value,
     market, sheet, consensus_basis, is_partial)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
    company_name    = VALUES(company_name),
    indicator       = VALUES(indicator),
    value           = VALUES(value),
    market          = VALUES(market),
    sheet           = VALUES(sheet),
    consensus_basis = VALUES(consensus_basis),
    is_partial      = VALUES(is_partial)
"""


# ---------------------------------------------------------------------------
# 1. 파싱
# ---------------------------------------------------------------------------
def _to_date(v) -> Optional[_dt.date]:
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    return None


def _is_partial_last_row(last_date: _dt.date) -> bool:
    """마지막 행이 월의 마지막 영업일보다 앞이면 부분월(최근일자)로 본다."""
    month_last_bday = (pd.Timestamp(last_date) + pd.offsets.BMonthEnd(0)).date()
    return last_date < month_last_bday


def parse_dataguide_wide_sheet(path: Union[str, Path], sheet_name: str,
                               market: Optional[str] = None) -> pd.DataFrame:
    """
    DataGuide wide 시트 1개를 long DataFrame 으로 변환한다.

    시트 구조 (A열 라벨로 헤더 행을 찾는다):
        코드 / 코드명 / 유형 / 아이템코드 / 아이템명 / 집계주기 -> 헤더
        A열이 날짜인 행 -> 데이터

    반환 컬럼: date, ticker, company_name, item_code, indicator, value,
              market, sheet, consensus_basis, is_partial
    """
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        if sheet_name not in wb.sheetnames:
            raise KeyError(f"시트 없음: {sheet_name} (있는 시트: {wb.sheetnames})")
        ws = wb[sheet_name]
        header: Dict[str, list] = {}
        data_rows: List[tuple] = []
        for row in ws.iter_rows(values_only=True):
            if not row:
                continue
            a = row[0]
            d = _to_date(a)
            if d is not None:
                data_rows.append((d, row[1:]))
            elif isinstance(a, str) and a.strip() in ("코드", "코드명", "유형", "아이템코드", "아이템명", "집계주기"):
                header[a.strip()] = list(row[1:])
    finally:
        wb.close()

    for key in ("코드", "아이템코드"):
        if key not in header:
            raise ValueError(f"{sheet_name}: 헤더 행 '{key}' 를 찾지 못했습니다.")

    codes = header["코드"]
    names = header.get("코드명", [None] * len(codes))
    item_codes = header["아이템코드"]
    item_names = header.get("아이템명", [None] * len(codes))
    basis = header.get("집계주기", [None] * len(codes))

    n_col = len(codes)
    valid_cols = [j for j in range(n_col) if codes[j] not in (None, "")]

    if not data_rows:
        return pd.DataFrame(columns=["date", "ticker", "company_name", "item_code", "indicator",
                                     "value", "market", "sheet", "consensus_basis", "is_partial"])

    dates = [d for d, _ in data_rows]
    mat = np.full((len(data_rows), n_col), np.nan, dtype=float)
    for i, (_, vals) in enumerate(data_rows):
        for j in valid_cols:
            if j < len(vals):
                v = vals[j]
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    mat[i, j] = float(v)

    recs = []
    for j in valid_cols:
        col = mat[:, j]
        mask = np.isfinite(col)
        if not mask.any():
            continue
        for i in np.where(mask)[0]:
            recs.append((dates[i], str(codes[j]).strip(), names[j], str(item_codes[j]).strip(),
                         item_names[j], col[i], basis[j]))

    df = pd.DataFrame(recs, columns=["date", "ticker", "company_name", "item_code",
                                     "indicator", "value", "consensus_basis"])
    df["market"] = market
    df["sheet"] = sheet_name
    last_date = max(dates)
    df["is_partial"] = 0
    if _is_partial_last_row(last_date):
        df.loc[df["date"] == last_date, "is_partial"] = 1
    return df[["date", "ticker", "company_name", "item_code", "indicator", "value",
               "market", "sheet", "consensus_basis", "is_partial"]]


def parse_fw_files(file_configs: Sequence[dict],
                   sheets: Iterable[str] = DEFAULT_SHEETS,
                   verbose: bool = True) -> pd.DataFrame:
    """file_configs = [{'path': Path, 'market': 'KS'}, ...] (기존 노트북과 같은 형식)"""
    frames = []
    for cfg in file_configs:
        path = Path(cfg["path"])
        market = cfg.get("market")
        for sh in sheets:
            try:
                df = parse_dataguide_wide_sheet(path, sh, market=market)
            except KeyError as e:
                if verbose:
                    print(f"  [SKIP] {path.name} / {sh}: {e}")
                continue
            if verbose:
                part = int(df["is_partial"].sum())
                print(f"  [OK] {path.name:<34} {sh:<6} rows={len(df):>8,}  tickers={df['ticker'].nunique():>4}"
                      f"  {df['date'].min()} ~ {df['date'].max()}  (부분월 {part}행)")
            frames.append(df)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    # 같은 PK 가 두 파일에 있으면(시장 이전 종목 등) 뒤의 것 우선
    out = out.drop_duplicates(subset=["date", "ticker", "item_code"], keep="last")
    return out


# ---------------------------------------------------------------------------
# 2. DB 적재
# ---------------------------------------------------------------------------
def _connect(db_info: dict):
    import pymysql
    return pymysql.connect(
        host=db_info["host"], port=int(db_info.get("port", 3306)),
        user=db_info["user"], password=db_info["password"],
        database=db_info["database"], charset="utf8mb4", autocommit=False,
    )


def ensure_table(db_info: dict) -> None:
    conn = _connect(db_info)
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_TABLE_SQL)
        conn.commit()
    finally:
        conn.close()


def load_fw_valuation_to_db(file_configs: Sequence[dict], db_info: dict,
                            mode: str = "update",
                            sheets: Iterable[str] = DEFAULT_SHEETS,
                            chunk_size: int = 5000,
                            verbose: bool = True) -> int:
    """
    mode='initial' : 테이블 TRUNCATE 후 적재
    mode='update'  : 이전 부분월 행만 정리하고 upsert
    반환: 처리 행 수
    """
    if mode not in ("initial", "update"):
        raise ValueError("mode 는 'initial' 또는 'update'")

    if verbose:
        print("[1] 엑셀 파싱")
    df = parse_fw_files(file_configs, sheets=sheets, verbose=verbose)
    if df.empty:
        print("적재할 데이터가 없습니다.")
        return 0

    ensure_table(db_info)
    conn = _connect(db_info)
    total = 0
    try:
        with conn.cursor() as cur:
            if mode == "initial":
                cur.execute(f"TRUNCATE TABLE {TABLE_NAME}")
                if verbose:
                    print(f"[2] TRUNCATE {TABLE_NAME}")
            else:
                # 이전 실행에서 들어간 부분월(최근일자) 행 정리
                keys = df[["market", "item_code"]].drop_duplicates().itertuples(index=False)
                deleted = 0
                for mkt, item in keys:
                    deleted += cur.execute(
                        f"DELETE FROM {TABLE_NAME} WHERE is_partial = 1 AND market = %s AND item_code = %s",
                        (mkt, item))
                if verbose:
                    print(f"[2] 이전 부분월 행 삭제: {deleted:,}")

            rows = [
                (r.date, r.ticker, r.item_code,
                 None if pd.isna(r.company_name) else str(r.company_name),
                 None if pd.isna(r.indicator) else str(r.indicator),
                 float(r.value), r.market, r.sheet,
                 None if pd.isna(r.consensus_basis) else str(r.consensus_basis),
                 int(r.is_partial))
                for r in df.itertuples(index=False)
            ]
            if verbose:
                print(f"[3] upsert {len(rows):,} rows (chunk={chunk_size:,})")
            for s in range(0, len(rows), chunk_size):
                cur.executemany(UPSERT_SQL, rows[s:s + chunk_size])
                total += len(rows[s:s + chunk_size])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if verbose:
        print(f"[완료] {TABLE_NAME}: {total:,} rows 처리")
    return total


# ---------------------------------------------------------------------------
# 3. 조회 / 검증
# ---------------------------------------------------------------------------
def read_fw_valuation(db_info: dict, tickers: Sequence[str],
                      item_codes: Sequence[str] = tuple(ITEM_LABELS),
                      start: Optional[str] = None,
                      include_partial: bool = True) -> pd.DataFrame:
    """ticker 는 'A005930' / '005930' 둘 다 허용 (A 접두사로 정규화)."""
    tks = [t if str(t).startswith("A") else f"A{t}" for t in tickers]
    ph_t = ",".join(["%s"] * len(tks))
    ph_i = ",".join(["%s"] * len(item_codes))
    sql = (f"SELECT date, ticker, company_name, item_code, indicator, value, is_partial "
           f"FROM {TABLE_NAME} WHERE ticker IN ({ph_t}) AND item_code IN ({ph_i})")
    params: list = list(tks) + list(item_codes)
    if start:
        sql += " AND date >= %s"
        params.append(start)
    if not include_partial:
        sql += " AND is_partial = 0"
    sql += " ORDER BY ticker, item_code, date"
    conn = _connect(db_info)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            cols = [c[0] for c in cur.description]
            data = cur.fetchall()
    finally:
        conn.close()
    df = pd.DataFrame(data, columns=cols)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])
    return df


def verify_fw_table(db_info: dict) -> Dict[str, pd.DataFrame]:
    """적재 검증: 규모, 시장/아이템 분포, 부분월, 재무테이블 혼입 여부"""
    conn = _connect(db_info)
    out = {}
    try:
        q = {
            "size": f"""SELECT COUNT(*) AS total_rows, COUNT(DISTINCT ticker) AS tickers,
                               MIN(date) AS min_date, MAX(date) AS max_date
                        FROM {TABLE_NAME}""",
            "by_market_item": f"""SELECT market, item_code, MAX(indicator) AS indicator,
                                         COUNT(*) AS row_cnt, COUNT(DISTINCT ticker) AS tickers,
                                         MIN(date) AS min_date, MAX(date) AS max_date,
                                         SUM(is_partial) AS partial_rows
                                  FROM {TABLE_NAME} GROUP BY market, item_code ORDER BY market, item_code""",
            "dup_pk": f"""SELECT COUNT(*) AS dup_cnt FROM (
                              SELECT date, ticker, item_code, COUNT(*) c FROM {TABLE_NAME}
                              GROUP BY date, ticker, item_code HAVING c > 1) d""",
            # 기존 재무 로더가 fw 시트를 재무 테이블에 넣었는지 확인 (0 이어야 정상)
            "leak_in_fs_table": """SELECT COUNT(*) AS fw_rows_in_fs_table
                                   FROM korea_fs_data_from_DG
                                   WHERE item_code IN ('FM30041400','FM30041450')""",
        }
        for k, sql in q.items():
            try:
                out[k] = pd.read_sql(sql, conn)
            except Exception as e:  # 재무 테이블이 없을 때 등
                out[k] = pd.DataFrame({"error": [str(e)]})
    finally:
        conn.close()
    return out


def fw_to_indicator_series(df: pd.DataFrame,
                           name_map: Optional[Dict[str, str]] = None) -> pd.DataFrame:
    """
    read_fw_valuation 결과 -> 지표 long format (name, period_end, value)
    period_end 는 달력 월말로 정규화 (같은 달 여러 행이면 마지막 값).
    name 예: '삼성전자_fwd_PE'
    """
    if df.empty:
        return pd.DataFrame(columns=["name", "period_end", "value"])
    d = df.copy()
    d["period_end"] = d["date"] + pd.offsets.MonthEnd(0)
    d = d.sort_values("date").groupby(["ticker", "item_code", "period_end"], as_index=False).last()
    label = d["item_code"].map(ITEM_LABELS).fillna(d["item_code"])
    if name_map:
        who = d["ticker"].map(name_map).fillna(d["company_name"])
    else:
        who = d["company_name"].fillna(d["ticker"])
    d["name"] = who + "_" + label
    return d[["name", "period_end", "value"]].reset_index(drop=True)
