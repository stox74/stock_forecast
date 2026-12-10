"""
dataguide_fw_valuation_loader_v4.py

DataGuide 엑셀 2개(KOSPI: FCFF_RIM_DATA_*.xlsx / KOSDAQ: FCFF_RIM_KQ_DATA_*.xlsx)의
fw_PE / fw_PB 시트(월간, Fwd.12M 컨센서스 배수)를 long format 으로 바꿔
기존 재무 테이블 `korea_fs_data_from_DG` 에 적재하고, 적재 후 결과를 검증해 보여준다.

사용법
- 노트북: run_fw_pipeline(FILE_CONFIGS, DB_INFO, mode="update")  -> 적재 + 결과 리포트 출력
- 스크립트: python dataguide_fw_valuation_loader_v4.py --mode update [--dir 엑셀폴더]

v4 변경 (v3 대비)
- config.py 탐색 강화: v3 는 config.py 와 DATA 폴더가 같은 폴더에 있어야만 찾았음
  -> get_db_info() 가 정의된 config.py 를 [위로 + 상위 폴더에서 아래로 4단계] 탐색 (.venv 등 제외)
  -> DATA/stock_invest_function.py 를 가진 폴더도 따로 찾아 sys.path 에 추가
  -> --config-dir 인자, 환경변수 FW_CONFIG_DIR, Control Panel 의 CONFIG_DIR / DB_INFO_MANUAL 로 직접 지정 가능

v3 변경 (v2 대비)
- run_fw_pipeline(): [적재 전 스냅샷 -> 파싱 -> 적재 -> 적재 후 검증 리포트] 를 한 번에 실행
- show_fw_load_report(): 저장 결과 확인
    A. 파일 파싱 요약 (시장/시트별 행수·종목수·기간·부분월)
    B. DB fw 현황 (시장/아이템별)
    C. 파일 vs DB 전수 대조 (누락 / 값 불일치 / 파일에 없는 최근 3개월 잔존행)
    D. PK 중복 검사
    E. 기존 재무 시트(IS/BS/CF/stock) 적재 전후 행수 비교 -> 변동 없어야 정상
    F. 대표 종목 최근 4개월 fwd_PE / fwd_PB
    G. 값 분포 점검 (음수 PE, 극단값)
    -> 최종 PASS / CHECK 판정
- update 모드 stale 정리 정밀화: 최근 3개월 구간에서 새 파일에 없는 (date, ticker) 조합을 삭제
  (v2 는 날짜 단위만 비교 -> 같은 날짜에 컨센서스가 빠진 종목의 옛 값이 남을 수 있었음)
  임시 키 테이블은 원 테이블에서 CREATE ... AS SELECT 로 만들어 collation 을 그대로 따름 (1267 오류 방지)
- (date, ticker, item_code) 를 덮는 PRIMARY/UNIQUE 키가 없으면 upsert 대신
  '파일 키와 같은 기존 행 DELETE -> INSERT' 로 동작 (중복 적재 방지)
- db_info 키 이름 유연화 (host/port/user|username/password|passwd/database|db), SQLAlchemy URL 문자열도 허용
- 재무 시트 검증 쿼리에서 item_code 가 NULL 인 행이 빠지던 문제 수정 (NOT IN + NULL)

유지 사항 (v2 와 동일)
- 저장 대상 korea_fs_data_from_DG, sj_div = 시트명 ('fw_PE', 'fw_PB'), PK (date, ticker, item_code)
- mode='initial' 이어도 TRUNCATE 금지. fw 아이템(FM30041400/FM30041450) 행만 DELETE 후 적재
- 테이블 컬럼은 SHOW COLUMNS 로 확인해 존재하는 컬럼에만 넣음

주의
- 기존 재무 로더를 mode='initial' 로 다시 돌리면 테이블 전체가 TRUNCATE 되어 fw 행도 지워진다 -> 이 로더 재실행.
- 재무 분석 코드에서 sj_div 조건 없이 MAX(date) 를 쓰면 fw 월간 날짜(예: 2026-12-01)를 최신 분기로 오인할 수 있다
  -> sj_div IN ('IS','BS','CF','stock') 조건 권장.

Python 3.9 호환.
"""
import datetime as _dt
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd

TABLE_NAME = "korea_fs_data_from_DG"

ITEM_LABELS = {
    "FM30041400": "fwd_PE",   # P/E(Fwd.12M)(배)
    "FM30041450": "fwd_PB",   # P/B(Fwd.12M)(배)
}
FW_ITEM_CODES = tuple(ITEM_LABELS)
DEFAULT_SHEETS = ("fw_PE", "fw_PB")

# 기본 입력 파일 (시장 코드는 기존 재무 로더와 같은 규칙)
DEFAULT_FILES = (
    ("FCFF_RIM_DATA_2026_3Q.xlsx", "KS"),      # KOSPI
    ("FCFF_RIM_KQ_DATA_2026_3Q.xlsx", "KQ"),   # KOSDAQ
)
# 리포트 F 섹션에 보여줄 대표 종목 (파일에 없으면 자동 대체)
REPORT_SAMPLE_TICKERS = ("A005930", "A000660", "A086520", "A196170")

# 이 로더가 채우는 컬럼 (테이블에 있는 것만 사용)
_DATA_COLS = ["date", "ticker", "company_name", "item_code", "indicator", "value", "market", "sj_div"]
_PK_COLS = ["date", "ticker", "item_code"]
_RECENT_MONTHS_FOR_CLEANUP = 3
_TMP_KEYS = "_tmp_fw_keys"


# ---------------------------------------------------------------------------
# 0. 출력 helper
# ---------------------------------------------------------------------------
def _show(obj, title: Optional[str] = None) -> None:
    """Jupyter 면 display(), 아니면 print()"""
    if title:
        print(title)
    if isinstance(obj, pd.DataFrame):
        try:
            get_ipython  # noqa: F821  (Jupyter 판별)
            from IPython.display import display
            display(obj)
            return
        except NameError:
            pass
        with pd.option_context("display.width", 200, "display.max_columns", 30,
                               "display.max_rows", 200):
            print(obj.to_string(index=False) if len(obj) else "  (없음)")
    else:
        print(obj)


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
    """file_configs = [{'path': Path, 'market': 'KS'}, {'path': Path, 'market': 'KQ'}]"""
    frames = []
    for cfg in file_configs:
        path = Path(cfg["path"])
        if not path.exists():
            raise FileNotFoundError(f"엑셀 파일 없음: {path}")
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
    n_before = len(out)
    out = out.drop_duplicates(subset=_PK_COLS, keep="last").reset_index(drop=True)
    if verbose and n_before != len(out):
        print(f"  [WARN] 파일 간 중복 (date, ticker, item_code) {n_before - len(out):,}행 -> 뒤 파일 값 사용")
    return out


# ---------------------------------------------------------------------------
# 2. DB 연결 / 테이블 점검
# ---------------------------------------------------------------------------
def _norm_db_info(db_info) -> dict:
    """config.get_db_info() 반환 형식이 달라도 동작하도록 키 이름을 맞춘다."""
    if isinstance(db_info, str):   # SQLAlchemy URL 문자열
        from sqlalchemy.engine import make_url
        u = make_url(db_info)
        return {"host": u.host, "port": u.port or 3306, "user": u.username,
                "password": u.password, "database": u.database}
    d = dict(db_info)

    def pick(*keys, default=None):
        for k in keys:
            if k in d and d[k] not in (None, ""):
                return d[k]
        return default

    return {"host": pick("host", "hostname", "server"),
            "port": int(pick("port", default=3306)),
            "user": pick("user", "username", "id"),
            "password": pick("password", "passwd", "pw", "pwd", default=""),
            "database": pick("database", "db", "dbname", "schema", "db_name")}


def _connect(db_info):
    import pymysql
    i = _norm_db_info(db_info)
    missing = [k for k in ("host", "user", "database") if not i.get(k)]
    if missing:
        raise ValueError(f"db_info 에 {missing} 가 없습니다. 받은 키: {list(dict(db_info).keys()) if not isinstance(db_info, str) else 'URL'}")
    return pymysql.connect(host=i["host"], port=i["port"], user=i["user"], password=i["password"],
                           database=i["database"], charset="utf8mb4", autocommit=False)


def _read_sql(conn, sql: str, params: Optional[Sequence] = None) -> pd.DataFrame:
    """pymysql 커서로 조회 -> DataFrame (pandas read_sql 의 DBAPI 경고 회피)"""
    with conn.cursor() as cur:
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        return pd.DataFrame(list(cur.fetchall()), columns=cols)


def inspect_table(db_info, table: str = TABLE_NAME) -> Dict[str, object]:
    """
    테이블 컬럼·키 확인.
    blocking  : 이 로더가 못 채우는 NOT NULL(기본값 없음) 컬럼
    has_upsert_key : (date, ticker, item_code) 를 정확히 덮는 PRIMARY/UNIQUE 키 존재 여부
    """
    conn = _connect(db_info)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SHOW COLUMNS FROM `{table}`")
            cols = cur.fetchall()   # Field, Type, Null, Key, Default, Extra
            cur.execute(f"SHOW KEYS FROM `{table}` WHERE Non_unique = 0")
            key_rows = cur.fetchall()   # Table, Non_unique, Key_name, Seq_in_index, Column_name, ...
    finally:
        conn.close()
    fields = [c[0] for c in cols]
    types = {c[0]: str(c[1]) for c in cols}
    insert_cols = [c for c in _DATA_COLS if c in fields]
    blocking = [c[0] for c in cols
                if c[2] == "NO" and c[4] is None and "auto_increment" not in str(c[5]).lower()
                and c[0] not in insert_cols]
    uniq: Dict[str, List[str]] = {}
    for r in sorted(key_rows, key=lambda r: (r[2], r[3])):
        uniq.setdefault(r[2], []).append(r[4])
    pk = uniq.get("PRIMARY", [])
    has_upsert_key = any(set(v) == set(_PK_COLS) for v in uniq.values())
    return {"fields": fields, "types": types, "insert_cols": insert_cols, "blocking": blocking,
            "pk": pk, "unique_keys": uniq, "has_upsert_key": has_upsert_key}


def snapshot_table(db_info, table: str = TABLE_NAME) -> pd.DataFrame:
    """sj_div 별 행수·최신일 (item_code NULL 행 포함). 적재 전후 비교용."""
    conn = _connect(db_info)
    try:
        return _read_sql(conn, f"SELECT sj_div, COUNT(*) AS row_cnt, MAX(date) AS max_date "
                           f"FROM `{table}` GROUP BY sj_div ORDER BY sj_div")
    finally:
        conn.close()


def _fill_tmp_keys(cur, table: str, keys: Sequence[tuple], chunk: int = 5000) -> None:
    """원 테이블과 같은 타입/collation 의 임시 키 테이블(date, ticker, item_code)을 만들어 채운다."""
    cur.execute(f"DROP TEMPORARY TABLE IF EXISTS `{_TMP_KEYS}`")
    cur.execute(f"CREATE TEMPORARY TABLE `{_TMP_KEYS}` AS "
                f"SELECT date, ticker, item_code FROM `{table}` WHERE 1 = 0")
    cur.execute(f"ALTER TABLE `{_TMP_KEYS}` ADD INDEX ix_k (item_code, ticker, date)")
    sql = f"INSERT INTO `{_TMP_KEYS}` (date, ticker, item_code) VALUES (%s, %s, %s)"
    for s in range(0, len(keys), chunk):
        cur.executemany(sql, list(keys[s:s + chunk]))


# ---------------------------------------------------------------------------
# 3. 적재
# ---------------------------------------------------------------------------
def load_fw_frame_to_db(df: pd.DataFrame, db_info, mode: str = "update", table: str = TABLE_NAME,
                        info: Optional[dict] = None, chunk_size: int = 5000,
                        verbose: bool = True) -> Dict[str, int]:
    """
    파싱된 fw DataFrame 을 테이블에 적재.
    mode='initial' : fw 아이템 행만 DELETE 후 적재 (TRUNCATE 아님, 다른 재무 행 유지)
    mode='update'  : 최근 3개월 구간에서 새 파일에 없는 (date, ticker) fw 행을 정리하고 upsert
    반환: {'deleted': n, 'written': n}
    """
    if mode not in ("initial", "update"):
        raise ValueError("mode 는 'initial' 또는 'update'")
    if df.empty:
        return {"deleted": 0, "written": 0}
    info = info or inspect_table(db_info, table)
    cols = info["insert_cols"]
    upsert = bool(info["has_upsert_key"])
    has_mkt = "market" in cols

    if upsert:
        upd = [c for c in cols if c not in _PK_COLS]
        sql = (f"INSERT INTO `{table}` ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
               f"ON DUPLICATE KEY UPDATE " + ", ".join(f"{c} = VALUES({c})" for c in upd))
    else:
        sql = f"INSERT INTO `{table}` ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})"

    def _val(v, c):
        if c == "value":
            return float(v)
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        return v if c == "date" else str(v)

    rows = [tuple(_val(getattr(r, c), c) for c in cols) for r in df.itertuples(index=False)]

    conn = _connect(db_info)
    n_del = 0
    total = 0
    try:
        with conn.cursor() as cur:
            items = sorted(df["item_code"].unique())
            if mode == "initial":
                ph = ",".join(["%s"] * len(items))
                n_del = cur.execute(f"DELETE FROM `{table}` WHERE item_code IN ({ph})", items)
                if verbose:
                    print(f"[3] initial: 기존 fw 행 삭제 {n_del:,} (다른 재무 행은 유지)")
            else:
                # 최근 3개월 stale 정리: (시장, 아이템)별 [파일 최근 3개월 시작 ~ 파일 마지막 날짜] 에서
                # 새 파일에 없는 (date, ticker) 를 삭제. 예전 파일을 다시 넣어도 그보다 최신 날짜 행은 보존.
                grp_cols = ["market", "item_code"] if has_mkt else ["item_code"]
                for gkey, g in df.groupby(grp_cols, dropna=False):
                    gkey = gkey if isinstance(gkey, tuple) else (gkey,)
                    mkt, item = (gkey if has_mkt else (None, gkey[0]))
                    months = sorted(pd.to_datetime(g["date"]).dt.to_period("M").unique())
                    win_start = months[-_RECENT_MONTHS_FOR_CLEANUP:][0].to_timestamp().date()
                    win_end = max(g["date"])
                    w = g[g["date"] >= win_start]
                    _fill_tmp_keys(cur, table, list(zip(w["date"], w["ticker"], w["item_code"])))
                    scope, params = "t.item_code = %s AND t.date >= %s AND t.date <= %s", [item, win_start, win_end]
                    if has_mkt:
                        scope += " AND t.market = %s"
                        params.append(mkt)
                    else:   # market 컬럼이 없으면 파일에 있는 종목으로 범위 제한
                        tks = sorted(g["ticker"].unique())
                        scope += f" AND t.ticker IN ({','.join(['%s'] * len(tks))})"
                        params += tks
                    n_del += cur.execute(
                        f"DELETE t FROM `{table}` t LEFT JOIN `{_TMP_KEYS}` k "
                        f"ON k.item_code = t.item_code AND k.ticker = t.ticker AND k.date = t.date "
                        f"WHERE {scope} AND k.ticker IS NULL", params)
                if verbose:
                    print(f"[3] update: 최근 {_RECENT_MONTHS_FOR_CLEANUP}개월 stale fw 행 삭제 {n_del:,}")

            if not upsert:
                # 중복 방지 키가 없으면: 파일 키와 같은 기존 행을 지운 뒤 INSERT
                _fill_tmp_keys(cur, table, list(zip(df["date"], df["ticker"], df["item_code"])))
                n_rep = cur.execute(
                    f"DELETE t FROM `{table}` t JOIN `{_TMP_KEYS}` k "
                    f"ON k.item_code = t.item_code AND k.ticker = t.ticker AND k.date = t.date")
                n_del += n_rep
                if verbose:
                    print(f"    (upsert 키 없음) 같은 키 기존 행 삭제 {n_rep:,} -> INSERT")
            cur.execute(f"DROP TEMPORARY TABLE IF EXISTS `{_TMP_KEYS}`")

            if verbose:
                print(f"[4] {'upsert' if upsert else 'insert'} {len(rows):,} rows (chunk={chunk_size:,})")
            for s in range(0, len(rows), chunk_size):
                cur.executemany(sql, rows[s:s + chunk_size])
                total += len(rows[s:s + chunk_size])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"deleted": int(n_del), "written": int(total)}


def _precheck(info: dict, table: str, verbose: bool) -> None:
    if verbose:
        print(f"[0] {table} 컬럼 확인: 입력 컬럼={info['insert_cols']}  PK={info['pk']}  "
              f"upsert키={'있음' if info['has_upsert_key'] else '없음(DELETE->INSERT 방식)'}")
    if info["blocking"]:
        raise RuntimeError(f"{table} 에 이 로더가 채울 수 없는 NOT NULL 컬럼이 있습니다: {info['blocking']} "
                           f"-> 컬럼 기본값을 주거나 로더에 매핑을 추가해야 합니다.")
    missing_core = [c for c in ["date", "ticker", "item_code", "value"] if c not in info["insert_cols"]]
    if missing_core:
        raise RuntimeError(f"{table} 에 필수 컬럼이 없습니다: {missing_core}")
    if info["pk"] and set(info["pk"]) != set(_PK_COLS):
        print(f"  [WARN] PK 가 (date, ticker, item_code) 가 아님: {info['pk']}")


def load_fw_valuation_to_db(file_configs: Sequence[dict], db_info, mode: str = "update",
                            sheets: Iterable[str] = DEFAULT_SHEETS, table: str = TABLE_NAME,
                            chunk_size: int = 5000, verbose: bool = True) -> int:
    """v2 호환용: 파싱 + 적재만 (리포트 없음). 반환: 처리 행 수"""
    info = inspect_table(db_info, table)
    _precheck(info, table, verbose)
    df = parse_fw_files(file_configs, sheets=sheets, verbose=verbose)
    if df.empty:
        print("적재할 데이터가 없습니다.")
        return 0
    return load_fw_frame_to_db(df, db_info, mode, table, info, chunk_size, verbose)["written"]


# ---------------------------------------------------------------------------
# 4. 조회 / 검증
# ---------------------------------------------------------------------------
def read_fw_valuation(db_info, tickers: Sequence[str],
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


def verify_fw_table(db_info, table: str = TABLE_NAME) -> Dict[str, pd.DataFrame]:
    """fw 적재 현황 + PK 중복 + 재무 시트 규모"""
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
        # item_code 가 NULL 인 재무 행도 포함되도록 IS NULL 조건 추가
        "fs_sheets": f"""SELECT sj_div, COUNT(*) AS row_cnt, MAX(date) AS max_date
                         FROM `{table}` WHERE item_code IS NULL OR item_code NOT IN ({ph})
                         GROUP BY sj_div ORDER BY sj_div""",
    }
    out = {}
    conn = _connect(db_info)
    try:
        for k, sql in q.items():
            try:
                out[k] = _read_sql(conn, sql)
            except Exception as e:
                out[k] = pd.DataFrame({"error": [str(e)]})
    finally:
        conn.close()
    return out


def reconcile_file_vs_db(df_file: pd.DataFrame, db_info, table: str = TABLE_NAME) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    파일 전 행을 DB 와 (date, ticker, item_code) 로 전수 대조.
    반환: (시장/시트별 요약, 문제 행 샘플)
    """
    tks = sorted(df_file["ticker"].unique())
    items = sorted(df_file["item_code"].unique())
    conn = _connect(db_info)
    frames = []
    try:
        with conn.cursor() as cur:
            for s in range(0, len(tks), 500):
                part = tks[s:s + 500]
                cur.execute(f"SELECT date, ticker, item_code, value FROM `{table}` "
                            f"WHERE item_code IN ({','.join(['%s'] * len(items))}) "
                            f"AND ticker IN ({','.join(['%s'] * len(part))})", items + part)
                frames.append(pd.DataFrame(cur.fetchall(), columns=["date", "ticker", "item_code", "value"]))
    finally:
        conn.close()
    db = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["date", "ticker", "item_code", "value"])
    f = df_file[["date", "ticker", "item_code", "value", "market", "sj_div"]].copy()
    f["date"] = pd.to_datetime(f["date"])
    db["date"] = pd.to_datetime(db["date"])
    db["value"] = pd.to_numeric(db["value"], errors="coerce")
    m = f.merge(db.rename(columns={"value": "db_value"}), on=_PK_COLS, how="left", indicator=True)
    tol = np.maximum(1e-4, 1e-6 * m["value"].abs())
    m["status"] = np.where(m["_merge"] == "left_only", "DB누락",
                           np.where((m["db_value"] - m["value"]).abs() > tol, "값불일치", "일치"))

    # 파일 종목 기준, 파일 최근 3개월 구간 안인데 파일에 없는 DB 행 (= stale 잔존)
    f_keys = f[_PK_COLS].assign(_in_file=1)
    win_start = (f["date"].max().to_period("M") - (_RECENT_MONTHS_FOR_CLEANUP - 1)).to_timestamp()
    extra = db[db["date"] >= win_start].merge(f_keys, on=_PK_COLS, how="left")
    extra = extra[extra["_in_file"].isna()]
    sj_map = {"FM30041400": "fw_PE", "FM30041450": "fw_PB"}
    extra_cnt = extra.assign(sj_div=extra["item_code"].map(sj_map)).groupby("sj_div").size()

    summ = (m.groupby(["market", "sj_div"])
             .agg(file_rows=("value", "size"),
                  일치=("status", lambda s: int((s == "일치").sum())),
                  DB누락=("status", lambda s: int((s == "DB누락").sum())),
                  값불일치=("status", lambda s: int((s == "값불일치").sum())))
             .reset_index())
    summ["최근3개월_잔존행"] = summ["sj_div"].map(extra_cnt).fillna(0).astype(int)
    # 잔존행은 시장 구분 없이 집계되므로 시트별 첫 행에만 표시
    summ.loc[summ.duplicated("sj_div"), "최근3개월_잔존행"] = 0
    summ["일치율(%)"] = (summ["일치"] / summ["file_rows"] * 100).round(3)
    bad = m[m["status"] != "일치"][["market", "sj_div", "date", "ticker", "value", "db_value", "status"]].head(20)
    return summ, bad


def show_fw_load_report(df_file: pd.DataFrame, db_info, before: Optional[pd.DataFrame] = None,
                        load_result: Optional[dict] = None, table: str = TABLE_NAME,
                        sample_tickers: Sequence[str] = REPORT_SAMPLE_TICKERS) -> Dict[str, object]:
    """적재 결과 확인 리포트 출력. 반환: 섹션별 DataFrame + 'verdict'"""
    line = "=" * 96
    checks: Dict[str, bool] = {}
    out: Dict[str, object] = {}
    print("\n" + line)
    print(f"  fw_PE / fw_PB 적재 결과 리포트   ({table})   "
          f"{_dt.datetime.now():%Y-%m-%d %H:%M}")
    print(line)

    # A. 파일 파싱 요약
    a = (df_file.groupby(["market", "sj_div"])
         .agg(rows=("value", "size"), tickers=("ticker", "nunique"),
              min_date=("date", "min"), max_date=("date", "max"),
              부분월행=("is_partial", "sum"))
         .reset_index())
    out["A_file"] = a
    _show(a, "\n[A] 파일 파싱 요약")
    if load_result:
        print(f"    DB 처리: 삭제 {load_result.get('deleted', 0):,}행 / 적재 {load_result.get('written', 0):,}행"
              f"   소요 {load_result.get('elapsed', 0):.1f}초")

    # B, D, E 는 verify_fw_table 결과 사용
    v = verify_fw_table(db_info, table)
    b = v["by_market_item"]
    out["B_db"] = b
    _show(b, "\n[B] DB fw 현황 (시장/아이템별)")

    # C. 파일 vs DB 전수 대조
    c, bad = reconcile_file_vs_db(df_file, db_info, table)
    out["C_reconcile"], out["C_bad_rows"] = c, bad
    _show(c, "\n[C] 파일 vs DB 전수 대조  (일치율 100%, 누락/불일치/잔존 0 이면 정상)")
    checks["C 파일=DB"] = bool((c["DB누락"].sum() == 0) and (c["값불일치"].sum() == 0)
                              and (c["최근3개월_잔존행"].sum() == 0))
    if len(bad):
        _show(bad, "    문제 행 샘플 (최대 20)")

    # D. PK 중복
    dup = int(v["dup_pk"].iloc[0, 0]) if "dup_cnt" in v["dup_pk"].columns else -1
    checks["D PK중복 없음"] = dup == 0
    print(f"\n[D] PK (date, ticker, item_code) 중복 그룹 수: {dup}")

    # E. 재무 시트 전후 비교
    after = snapshot_table(db_info, table)
    fs = after[~after["sj_div"].isin(DEFAULT_SHEETS)].copy()
    if before is not None:
        bf = before[~before["sj_div"].isin(DEFAULT_SHEETS)][["sj_div", "row_cnt"]].rename(columns={"row_cnt": "before"})
        fs = bf.merge(fs.rename(columns={"row_cnt": "after"}), on="sj_div", how="outer")
        fs["before"] = fs["before"].fillna(0).astype(int)
        fs["after"] = fs["after"].fillna(0).astype(int)
        fs["변동"] = fs["after"] - fs["before"]
        checks["E 재무시트 변동 없음"] = bool((fs["변동"] == 0).all())
        title = "\n[E] 기존 재무 시트 적재 전후 행수 (변동 0 이면 정상)"
    else:
        title = "\n[E] 기존 재무 시트 행수 (적재 전 스냅샷 없음)"
    out["E_fs"] = fs
    _show(fs, title)

    # F. 대표 종목 최근 4개월
    tks = [t for t in sample_tickers if t in set(df_file["ticker"])]
    if not tks:
        tks = df_file.groupby("ticker").size().sort_values(ascending=False).index[:4].tolist()
    start = (pd.Timestamp(df_file["date"].max()) - pd.DateOffset(months=4)).strftime("%Y-%m-%d")
    s = read_fw_valuation(db_info, tks, start=start, table=table)
    if not s.empty:
        s["item"] = s["item_code"].map(ITEM_LABELS)
        s["종목"] = s["company_name"].fillna(s["ticker"]) + "(" + s["ticker"] + ")"
        f_tab = (s.pivot_table(index=["종목", "item"], columns=s["date"].dt.strftime("%Y-%m-%d"),
                               values="value", aggfunc="last").reset_index())
        f_tab.columns.name = None
        out["F_sample"] = f_tab
        _show(f_tab, "\n[F] 대표 종목 최근 fwd 배수 (DB 조회값, 마지막 열은 부분월일 수 있음)")

    # G. 값 분포 점검
    g = (df_file.assign(item=df_file["item_code"].map(ITEM_LABELS))
         .groupby(["market", "item"])["value"]
         .agg(n="size", median="median", p1=lambda x: x.quantile(0.01), p99=lambda x: x.quantile(0.99),
              음수=lambda x: int((x < 0).sum()), 극단_1000초과=lambda x: int((x.abs() > 1000).sum()))
         .round(2).reset_index())
    out["G_dist"] = g
    _show(g, "\n[G] 값 분포 (음수 PE = 적자 예상 종목. 극단값은 분석 시 winsorize 권장)")

    verdict = "PASS" if all(checks.values()) else "CHECK"
    print("\n" + line)
    for k, ok in checks.items():
        print(f"  {'OK  ' if ok else 'FAIL'}  {k}")
    print(f"  최종 판정: {verdict}")
    print(line)
    out["checks"], out["verdict"] = checks, verdict
    return out


def run_fw_pipeline(file_configs: Sequence[dict], db_info, mode: str = "update",
                    sheets: Iterable[str] = DEFAULT_SHEETS, table: str = TABLE_NAME,
                    chunk_size: int = 5000, report: bool = True, verbose: bool = True) -> Dict[str, object]:
    """적재 전 스냅샷 -> 파싱 -> 적재 -> 결과 리포트"""
    info = inspect_table(db_info, table)
    _precheck(info, table, verbose)
    before = snapshot_table(db_info, table)
    if verbose:
        print("[1] 적재 전 스냅샷: " + ", ".join(f"{r.sj_div}={r.row_cnt:,}" for r in before.itertuples()))
        print("[2] 엑셀 파싱")
    df = parse_fw_files(file_configs, sheets=sheets, verbose=verbose)
    if df.empty:
        print("적재할 데이터가 없습니다.")
        return {"verdict": "NO_DATA"}
    t0 = time.time()
    res = load_fw_frame_to_db(df, db_info, mode, table, info, chunk_size, verbose)
    res["elapsed"] = time.time() - t0
    if verbose:
        part = sorted(df.loc[df["is_partial"] == 1, "date"].unique())
        print(f"[5] 완료: fw {res['written']:,} rows 처리"
              + (f"  (부분월 날짜 {[str(d) for d in part]} 포함 -> 다음 update 때 자동 교체)" if part else ""))
    out = {"load": res, "df": df}
    if report:
        out.update(show_fw_load_report(df, db_info, before=before, load_result=res, table=table))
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


# ---------------------------------------------------------------------------
# 5. 경로 자동 탐지 (데스크톱 / 노트북 겸용)
# ---------------------------------------------------------------------------
def _here() -> Path:
    try:
        return Path(__file__).resolve().parent
    except NameError:   # 노트북에 붙여 넣어 실행한 경우
        return Path.cwd()


_SKIP_DIRS = {".venv", "venv", "env", ".git", ".idea", "__pycache__", "site-packages", "node_modules",
              "Lib", "Scripts", "Include", ".ipynb_checkpoints", "AppData"}


def _search_roots() -> List[Path]:
    """config.py 를 아래로 찾아 내려갈 시작 폴더들 (홈 폴더 전체는 뒤지지 않음)"""
    home = Path.home()
    roots: List[Path] = []
    for base in [_here(), Path.cwd()]:
        for p in [base] + list(base.parents):
            if p == home or p == Path(p.anchor):
                break
            roots.append(p)
    roots += [home / "PyCharmMiscProject", home / "PycharmProjects"]
    roots += [od for od in sorted(home.glob("OneDrive*"))]
    uniq: List[Path] = []
    for r in roots:
        if r.exists() and r not in uniq:
            uniq.append(r)
    return uniq


def _walk_dirs(root: Path, max_depth: int):
    """root 아래 폴더를 얕은 순서(BFS)로 max_depth 단계까지 (가상환경·캐시 폴더 제외)"""
    level = [root]
    for _ in range(max_depth + 1):
        nxt = []
        for d in level:
            yield d
            try:
                nxt += [c for c in sorted(d.iterdir()) if c.is_dir() and c.name not in _SKIP_DIRS]
            except (PermissionError, OSError):
                continue
        level = nxt


def _is_project_config(p: Path) -> bool:
    try:
        return p.is_file() and "def get_db_info" in p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def find_config_dir(config_dir: Optional[Union[str, Path]] = None, max_depth: int = 4) -> Optional[Path]:
    """
    get_db_info() 가 정의된 config.py 가 있는 폴더를 찾는다.
    순서: 인자 config_dir -> 환경변수 FW_CONFIG_DIR -> 이 파일/현재 폴더에서 위로 -> 상위 폴더들에서 아래로(max_depth)
    """
    import os
    for c in [config_dir, os.environ.get("FW_CONFIG_DIR")]:
        if c:
            if _is_project_config(Path(c) / "config.py"):
                return Path(c)
            raise FileNotFoundError(f"지정한 폴더에 get_db_info() 가 있는 config.py 가 없습니다: {c}")
    for base in [_here(), Path.cwd()]:
        for p in [base] + list(base.parents):
            if _is_project_config(p / "config.py"):
                return p
    for root in _search_roots():
        for d in _walk_dirs(root, max_depth):
            if _is_project_config(d / "config.py"):
                return d
    return None


def find_data_root(config_dir: Optional[Path]) -> Optional[Path]:
    """DATA/stock_invest_function.py 를 가진 폴더(= config.py 의 'from DATA...' 가 동작할 sys.path)"""
    def ok(p: Path) -> bool:
        return (p / "DATA" / "stock_invest_function.py").exists()
    if config_dir:
        for p in [config_dir] + list(config_dir.parents):
            if ok(p):
                return p
    for root in _search_roots():
        for d in _walk_dirs(root, 3):
            if ok(d):
                return d
    return None


def find_project_root(start: Optional[Path] = None) -> Optional[Path]:
    """v3 호환: config.py 폴더"""
    try:
        return find_config_dir()
    except FileNotFoundError:
        return None


def find_excel_files(files: Sequence[Tuple[str, str]] = DEFAULT_FILES,
                     excel_dir: Optional[Union[str, Path]] = None) -> List[dict]:
    """
    엑셀 위치 탐색 순서: excel_dir -> 이 파일 폴더 -> 현재 폴더 -> 프로젝트 루트(하위 2단계까지)
    -> 사용자 홈의 OneDrive/INVESTMENT (데스크톱 82108 / 노트북 Hoyoung_Park 모두 Path.home() 으로 처리)
    """
    cands: List[Path] = []
    if excel_dir:
        cands.append(Path(excel_dir))
    cands += [_here(), Path.cwd()]
    root = find_project_root()
    if root:
        cands.append(root)
    for od in sorted(Path.home().glob("OneDrive*")):
        cands.append(od / "INVESTMENT")
    found = []
    for fname, mkt in files:
        hit = None
        for c in cands:
            if not c.exists():
                continue
            for pat in (fname, f"*/{fname}", f"*/*/{fname}"):
                hits = sorted(c.glob(pat))
                if hits:
                    hit = hits[0]
                    break
            if hit:
                break
        if hit is None:
            raise FileNotFoundError(f"{fname} 를 찾지 못했습니다. EXCEL_DIR 을 지정하세요. 탐색 위치: {[str(c) for c in cands]}")
        found.append({"path": hit, "market": mkt})
    return found


def get_db_info_from_config(config_dir: Optional[Union[str, Path]] = None, verbose: bool = True):
    """프로젝트 표준: config.get_db_info(). config.py 폴더와 DATA 의 부모 폴더를 sys.path 에 추가한 뒤 import"""
    import importlib
    import sys
    cdir = find_config_dir(config_dir)
    if cdir is None:
        raise ModuleNotFoundError(
            "get_db_info() 가 정의된 config.py 를 찾지 못했습니다.\n"
            "  -> --config-dir \"config.py 가 있는 폴더\" 로 지정하거나, Control Panel 의 CONFIG_DIR / DB_INFO_MANUAL 을 채우세요.\n"
            f"  탐색한 시작 폴더: {[str(r) for r in _search_roots()]}")
    droot = find_data_root(cdir)
    for p in [droot, cdir]:
        if p and str(p) not in sys.path:
            sys.path.insert(0, str(p))
    if verbose:
        print(f"  config.py : {cdir / 'config.py'}")
        print(f"  DATA root : {droot if droot else '(DATA/stock_invest_function.py 못 찾음 - config import 실패 시 확인)'}")
    if "config" in sys.modules and not str(getattr(sys.modules["config"], "__file__", "")).startswith(str(cdir)):
        del sys.modules["config"]   # 다른 패키지의 config 모듈과 충돌 방지
    config = importlib.import_module("config")
    return config.get_db_info()


# ---------------------------------------------------------------------------
# 6. 실행 (Control Panel)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="DataGuide fw_PE / fw_PB -> korea_fs_data_from_DG 적재 + 결과 확인")
    ap.add_argument("--mode", default="update", choices=["update", "initial"],
                    help="update: 최근 3개월 정리 후 upsert / initial: fw 행만 삭제 후 전체 적재")
    ap.add_argument("--dir", default=None, help="엑셀 파일 폴더 (생략 시 자동 탐색)")
    ap.add_argument("--ks", default=DEFAULT_FILES[0][0], help="KOSPI 엑셀 파일명")
    ap.add_argument("--kq", default=DEFAULT_FILES[1][0], help="KOSDAQ 엑셀 파일명")
    ap.add_argument("--config-dir", default=None, help="config.py 가 있는 폴더 (생략 시 자동 탐색)")
    ap.add_argument("--report-only", action="store_true", help="적재 없이 현재 DB 상태만 검증")
    args = ap.parse_args()

    # ===== Control Panel =====
    MODE = args.mode                                              # 'update' 또는 'initial'
    FILES = ((args.ks, "KS"), (args.kq, "KQ"))                    # (파일명, 시장코드)
    FILE_CONFIGS = find_excel_files(FILES, excel_dir=args.dir)    # [{'path':..., 'market':...}, ...]
    CONFIG_DIR = args.config_dir     # 예: r"C:\Users\Hoyoung_Park\PyCharmMiscProject\stock_forecast" (None 이면 자동 탐색)
    DB_INFO_MANUAL = None            # config 없이 직접 지정 시: {"host": "...", "port": 3307, "user": "stox7412", "password": "...", "database": "investar"}
    DB_INFO = DB_INFO_MANUAL or get_db_info_from_config(CONFIG_DIR)   # config.get_db_info()
    # =========================

    for cfg in FILE_CONFIGS:
        print(f"  파일: [{cfg['market']}] {cfg['path']}")
    if args.report_only:
        _df = parse_fw_files(FILE_CONFIGS)
        show_fw_load_report(_df, DB_INFO)
    else:
        run_fw_pipeline(FILE_CONFIGS, DB_INFO, mode=MODE)
