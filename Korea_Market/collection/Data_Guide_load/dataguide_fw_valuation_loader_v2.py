"""
dataguide_fw_valuation_loader_v2.py

DataGuide 엑셀의 fw_PE / fw_PB 시트(월간, Fwd.12M 컨센서스 배수)를 long format 으로 바꿔
기존 재무 테이블 `korea_fs_data_from_DG` 에 함께 적재한다.

v2 변경 (v1 은 별도 테이블 korea_fw_valuation_from_DG 사용)
- 저장 대상: korea_fs_data_from_DG (기존 PK (date, ticker, item_code) 그대로 사용)
- sj_div = 시트명 ('fw_PE', 'fw_PB')  -> 기존 IS/BS/CF/stock 과 같은 규칙
- 테이블 컬럼은 실행 시 SHOW COLUMNS 로 확인해, 존재하는 컬럼에만 넣는다
- mode='initial' 이어도 테이블 TRUNCATE 금지. fw 아이템 행만 DELETE 후 적재
- 부분월(최근일자, 예: 2026-12-01) 처리: 별도 플래그 컬럼이 없으므로,
  update 때 [파일 최근 3개월 ~ 파일 마지막 날짜] 구간에서 '새 파일에 없는 날짜'의 fw 행을 지워 stale 값을 정리
  (예전 파일을 다시 넣어도 그 파일보다 최신 날짜의 행은 보존)

주의
- 기존 재무 로더를 mode='initial' 로 다시 돌리면 테이블 전체가 TRUNCATE 되어 fw 행도 지워진다.
  그 뒤에는 이 로더를 다시 실행할 것.
- 재무 분석 코드에서 item_code / sj_div 조건 없이 MAX(date) 를 쓰는 쿼리는
  fw 월간 날짜(예: 2026-12-01)를 최신 분기로 오인할 수 있다 -> sj_div IN ('IS','BS','CF','stock') 조건 권장.

Python 3.9 호환.
"""
import datetime as _dt
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Union

import numpy as np
import pandas as pd

TABLE_NAME = "korea_fs_data_from_DG"

ITEM_LABELS = {
    "FM30041400": "fwd_PE",   # P/E(Fwd.12M)(배)
    "FM30041450": "fwd_PB",   # P/B(Fwd.12M)(배)
}
FW_ITEM_CODES = tuple(ITEM_LABELS)
DEFAULT_SHEETS = ("fw_PE", "fw_PB")

# 이 로더가 채우는 컬럼 (테이블에 있는 것만 사용)
_DATA_COLS = ["date", "ticker", "company_name", "item_code", "indicator", "value", "market", "sj_div"]
_PK_COLS = ["date", "ticker", "item_code"]
_RECENT_MONTHS_FOR_CLEANUP = 3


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
    """마지막 행이 그 달의 마지막 영업일보다 앞이면 부분월(최근일자)로 본다."""
    month_last_bday = (pd.Timestamp(last_date) + pd.offsets.BMonthEnd(0)).date()
    return last_date < month_last_bday


def parse_dataguide_wide_sheet(path: Union[str, Path], sheet_name: str,
                               market: Optional[str] = None) -> pd.DataFrame:
    """
    DataGuide wide 시트 1개 -> long DataFrame
    A열 라벨(코드/코드명/아이템코드/아이템명/집계주기)로 헤더 행을, A열 날짜로 데이터 행을 찾는다.
    반환: date, ticker, company_name, item_code, indicator, value, market, sj_div, is_partial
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

    cols_out = ["date", "ticker", "company_name", "item_code", "indicator", "value",
                "market", "sj_div", "is_partial"]
    if not data_rows:
        return pd.DataFrame(columns=cols_out)

    codes = header["코드"]
    names = header.get("코드명", [None] * len(codes))
    item_codes = header["아이템코드"]
    item_names = header.get("아이템명", [None] * len(codes))
    n_col = len(codes)
    valid_cols = [j for j in range(n_col) if codes[j] not in (None, "")]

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
        for i in np.where(np.isfinite(col))[0]:
            recs.append((dates[i], str(codes[j]).strip(), names[j], str(item_codes[j]).strip(),
                         item_names[j], col[i]))
    df = pd.DataFrame(recs, columns=["date", "ticker", "company_name", "item_code", "indicator", "value"])
    df["market"] = market
    df["sj_div"] = sheet_name
    last_date = max(dates)
    df["is_partial"] = 0
    if _is_partial_last_row(last_date):
        df.loc[df["date"] == last_date, "is_partial"] = 1
    return df[cols_out]


def parse_fw_files(file_configs: Sequence[dict], sheets: Iterable[str] = DEFAULT_SHEETS,
                   verbose: bool = True) -> pd.DataFrame:
    """file_configs = [{'path': Path, 'market': 'KS'}, ...] (기존 노트북과 같은 형식)"""
    frames = []
    for cfg in file_configs:
        path = Path(cfg["path"])
        for sh in sheets:
            try:
                df = parse_dataguide_wide_sheet(path, sh, market=cfg.get("market"))
            except KeyError as e:
                if verbose:
                    print(f"  [SKIP] {path.name} / {sh}: {e}")
                continue
            if verbose:
                print(f"  [OK] {path.name:<34} {sh:<6} rows={len(df):>8,}  tickers={df['ticker'].nunique():>4}"
                      f"  {df['date'].min()} ~ {df['date'].max()}  (부분월 {int(df['is_partial'].sum())}행)")
            frames.append(df)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    return out.drop_duplicates(subset=_PK_COLS, keep="last")


# ---------------------------------------------------------------------------
# 2. DB
# ---------------------------------------------------------------------------
def _connect(db_info: dict):
    import pymysql
    return pymysql.connect(host=db_info["host"], port=int(db_info.get("port", 3306)),
                           user=db_info["user"], password=db_info["password"],
                           database=db_info["database"], charset="utf8mb4", autocommit=False)


def inspect_table(db_info: dict, table: str = TABLE_NAME) -> Dict[str, object]:
    """테이블 컬럼·PK 확인. 이 로더가 못 채우는 NOT NULL 컬럼이 있으면 목록으로 돌려줌."""
    conn = _connect(db_info)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SHOW COLUMNS FROM `{table}`")
            cols = cur.fetchall()   # Field, Type, Null, Key, Default, Extra
            cur.execute(f"SHOW KEYS FROM `{table}` WHERE Key_name = 'PRIMARY'")
            pk_rows = cur.fetchall()
    finally:
        conn.close()
    fields = [c[0] for c in cols]
    insert_cols = [c for c in _DATA_COLS if c in fields]
    blocking = [c[0] for c in cols
                if c[2] == "NO" and c[4] is None and "auto_increment" not in str(c[5]).lower()
                and c[0] not in insert_cols]
    pk = [r[4] for r in sorted(pk_rows, key=lambda r: r[3])]   # Column_name, Seq_in_index 순
    return {"fields": fields, "insert_cols": insert_cols, "blocking": blocking, "pk": pk}


def load_fw_valuation_to_db(file_configs: Sequence[dict], db_info: dict, mode: str = "update",
                            sheets: Iterable[str] = DEFAULT_SHEETS, table: str = TABLE_NAME,
                            chunk_size: int = 5000, verbose: bool = True) -> int:
    """
    mode='initial' : 이 테이블의 fw 아이템 행(FM30041400/FM30041450)만 DELETE 후 적재 (TRUNCATE 아님)
    mode='update'  : 최근 3개월의 stale(새 파일에 없는 날짜) fw 행만 정리하고 upsert
    반환: 처리 행 수
    """
    if mode not in ("initial", "update"):
        raise ValueError("mode 는 'initial' 또는 'update'")

    info = inspect_table(db_info, table)
    if verbose:
        print(f"[0] {table} 컬럼 확인: 입력 컬럼={info['insert_cols']}  PK={info['pk']}")
    if info["blocking"]:
        raise RuntimeError(f"{table} 에 이 로더가 채울 수 없는 NOT NULL 컬럼이 있습니다: {info['blocking']} "
                           f"-> 컬럼 기본값을 주거나 로더에 매핑을 추가해야 합니다.")
    missing_core = [c for c in ["date", "ticker", "item_code", "value"] if c not in info["insert_cols"]]
    if missing_core:
        raise RuntimeError(f"{table} 에 필수 컬럼이 없습니다: {missing_core}")
    if info["pk"] and set(info["pk"]) != set(_PK_COLS):
        print(f"  [WARN] PK 가 (date, ticker, item_code) 가 아님: {info['pk']} -> 중복 방지 동작이 다를 수 있음")

    if verbose:
        print("[1] 엑셀 파싱")
    df = parse_fw_files(file_configs, sheets=sheets, verbose=verbose)
    if df.empty:
        print("적재할 데이터가 없습니다.")
        return 0

    cols = info["insert_cols"]
    upd = [c for c in cols if c not in _PK_COLS]
    sql = (f"INSERT INTO `{table}` ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
           f"ON DUPLICATE KEY UPDATE " + ", ".join(f"{c} = VALUES({c})" for c in upd))

    conn = _connect(db_info)
    total = 0
    try:
        with conn.cursor() as cur:
            item_list = sorted(df["item_code"].unique())
            if mode == "initial":
                ph = ",".join(["%s"] * len(item_list))
                n_del = cur.execute(f"DELETE FROM `{table}` WHERE item_code IN ({ph})", item_list)
                if verbose:
                    print(f"[2] initial: 기존 fw 행 삭제 {n_del:,} (다른 재무 행은 유지)")
            else:
                n_del = 0
                for (mkt, item), g in df.groupby(["market", "item_code"]):
                    months = sorted(pd.to_datetime(g["date"]).dt.to_period("M").unique())
                    recent = months[-_RECENT_MONTHS_FOR_CLEANUP:]
                    win_start = recent[0].to_timestamp().date()
                    keep = sorted({d for d in g["date"] if d >= win_start})
                    file_max = max(keep)
                    ph = ",".join(["%s"] * len(keep))
                    where_mkt = "market = %s AND " if "market" in cols else ""
                    params = ([mkt] if "market" in cols else []) + [item, win_start, file_max] + keep
                    # 파일 최근 3개월 ~ 파일 마지막 날짜 사이에서 파일에 없는 날짜만 삭제
                    # (예전 파일을 다시 적재해도 그보다 최신 날짜 행은 지우지 않음)
                    n_del += cur.execute(
                        f"DELETE FROM `{table}` WHERE {where_mkt}item_code = %s AND date >= %s AND date <= %s "
                        f"AND date NOT IN ({ph})", params)
                if verbose:
                    print(f"[2] update: 최근 {_RECENT_MONTHS_FOR_CLEANUP}개월 stale fw 행 삭제 {n_del:,}")

            def _val(r, c):
                v = getattr(r, c)
                if c == "value":
                    return float(v)
                if v is None or (isinstance(v, float) and np.isnan(v)):
                    return None
                return v if c == "date" else str(v)

            rows = [tuple(_val(r, c) for c in cols) for r in df.itertuples(index=False)]
            if verbose:
                print(f"[3] upsert {len(rows):,} rows (chunk={chunk_size:,})")
            for s in range(0, len(rows), chunk_size):
                cur.executemany(sql, rows[s:s + chunk_size])
                total += len(rows[s:s + chunk_size])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if verbose:
        part = df[df["is_partial"] == 1]["date"].unique()
        print(f"[완료] {table}: fw {total:,} rows 처리"
              + (f"  (부분월 날짜 {list(part)} 포함 -> 다음 적재 때 자동 교체)" if len(part) else ""))
    return total


# ---------------------------------------------------------------------------
# 3. 조회 / 검증
# ---------------------------------------------------------------------------
def read_fw_valuation(db_info: dict, tickers: Sequence[str],
                      item_codes: Sequence[str] = FW_ITEM_CODES,
                      start: Optional[str] = None, table: str = TABLE_NAME) -> pd.DataFrame:
    """ticker 는 'A005930' / '005930' 둘 다 허용 (A 접두사로 정규화)."""
    tks = [t if str(t).startswith("A") else f"A{t}" for t in tickers]
    sql = (f"SELECT date, ticker, company_name, item_code, indicator, value FROM `{table}` "
           f"WHERE ticker IN ({','.join(['%s'] * len(tks))}) "
           f"AND item_code IN ({','.join(['%s'] * len(item_codes))})")
    params: list = list(tks) + list(item_codes)
    if start:
        sql += " AND date >= %s"
        params.append(start)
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


def verify_fw_table(db_info: dict, table: str = TABLE_NAME) -> Dict[str, pd.DataFrame]:
    """fw 적재 검증 + 기존 재무 시트가 그대로인지 확인"""
    ph = ",".join(f"'{c}'" for c in FW_ITEM_CODES)
    q = {
        "size": f"""SELECT COUNT(*) AS fw_rows, COUNT(DISTINCT ticker) AS tickers,
                           MIN(date) AS min_date, MAX(date) AS max_date
                    FROM `{table}` WHERE item_code IN ({ph})""",
        "by_market_item": f"""SELECT market, sj_div, item_code, MAX(indicator) AS indicator,
                                     COUNT(*) AS row_cnt, COUNT(DISTINCT ticker) AS tickers,
                                     MIN(date) AS min_date, MAX(date) AS max_date
                              FROM `{table}` WHERE item_code IN ({ph})
                              GROUP BY market, sj_div, item_code ORDER BY market, item_code""",
        "dup_pk": f"""SELECT COUNT(*) AS dup_cnt FROM (
                          SELECT date, ticker, item_code, COUNT(*) c FROM `{table}`
                          WHERE item_code IN ({ph})
                          GROUP BY date, ticker, item_code HAVING c > 1) d""",
        # 재무 시트(IS/BS/CF/stock) 규모 - fw 적재 전후로 변하지 않아야 정상
        "fs_sheets": f"""SELECT sj_div, COUNT(*) AS row_cnt, MAX(date) AS max_date
                         FROM `{table}` WHERE item_code NOT IN ({ph})
                         GROUP BY sj_div ORDER BY sj_div""",
    }
    out = {}
    conn = _connect(db_info)
    try:
        for k, sql in q.items():
            try:
                out[k] = pd.read_sql(sql, conn)
            except Exception as e:
                out[k] = pd.DataFrame({"error": [str(e)]})
    finally:
        conn.close()
    return out


def fw_to_indicator_series(df: pd.DataFrame, name_map: Optional[Dict[str, str]] = None) -> pd.DataFrame:
    """
    read_fw_valuation 결과 -> 지표 long format (name, period_end, value)
    period_end 는 달력 월말로 정규화 (같은 달에 여러 행이면 마지막 값). name 예: '삼성전자_fwd_PE'
    """
    if df.empty:
        return pd.DataFrame(columns=["name", "period_end", "value"])
    d = df.copy()
    d["period_end"] = pd.to_datetime(d["date"]) + pd.offsets.MonthEnd(0)
    d = d.sort_values("date").groupby(["ticker", "item_code", "period_end"], as_index=False).last()
    label = d["item_code"].map(ITEM_LABELS).fillna(d["item_code"])
    who = d["ticker"].map(name_map).fillna(d["company_name"]) if name_map else d["company_name"].fillna(d["ticker"])
    d["name"] = who + "_" + label
    return d[["name", "period_end", "value"]].reset_index(drop=True)
