"""
upload_fw_valuation.py

DataGuide 엑셀의 fw_PB / fw_PE 시트(월간 Forward P/B, P/E)를
MariaDB investar.korea_fw_valuation_from_DG 테이블에 올린다.

사용법 (PyCharm)
  1) 아래 FILE_CONFIGS 의 경로를 새 분기 파일로 바꾼다.
  2) 실행 (Run). 같은 날짜·종목·아이템은 덮어쓰기(upsert)라 여러 번 돌려도 안전하다.
     마지막 행(예: 2026-12-01 같은 '최근일자' 부분월)은 다음 실행 때 지우고 새 값으로 바꾼다.

명령줄에서 경로를 바로 줄 수도 있다
  python upload_fw_valuation.py --ks "E:/.../FCFF_RIM_DATA_2026_3Q.xlsx" --kq "E:/.../FCFF_RIM_KQ_DATA_2026_3Q.xlsx"

DB 접속정보는 DATA/config.py 의 get_db_info() 를 쓰고, 화면에 출력하지 않는다.
Python 3.9 호환.
"""
import argparse
import sys
from pathlib import Path

# ===== 여기만 바꿔서 실행 =====
FILE_CONFIGS = [
    {"path": r"E:\투자\DataGuide_Date\202608\FCFF_RIM_DATA_2026_3Q.xlsx",    "market": "KS"},
    {"path": r"E:\투자\DataGuide_Date\202608\FCFF_RIM_KQ_DATA_2026_3Q.xlsx", "market": "KQ"},
]
MODE = "update"   # 'update' = upsert (평소) / 'initial' = 테이블 비우고 전체 재적재
# =============================

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[2]          # investment_strategy
for p in (str(_ROOT), str(_HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from DATA.config import get_db_info                                  # noqa: E402
from dataguide_fw_valuation_loader import (                          # noqa: E402
    TABLE_NAME, load_fw_valuation_to_db, verify_fw_table)


def main() -> int:
    ap = argparse.ArgumentParser(description="DataGuide fw_PB/fw_PE -> " + TABLE_NAME)
    ap.add_argument("--ks", help="코스피 엑셀 경로 (FCFF_RIM_DATA_*.xlsx)")
    ap.add_argument("--kq", help="코스닥 엑셀 경로 (FCFF_RIM_KQ_DATA_*.xlsx)")
    ap.add_argument("--mode", choices=["update", "initial"], default=MODE)
    args = ap.parse_args()

    if args.ks or args.kq:
        configs = [{"path": p, "market": m} for p, m in ((args.ks, "KS"), (args.kq, "KQ")) if p]
    else:
        configs = FILE_CONFIGS

    missing = [c["path"] for c in configs if not Path(c["path"]).exists()]
    if missing:
        print("[오류] 파일이 없습니다:", *missing, sep="\n  ")
        return 1
    for c in configs:
        print(f"  {c['market']}: {c['path']}")

    db_info = get_db_info()
    n = load_fw_valuation_to_db(configs, db_info, mode=args.mode)
    if n == 0:
        return 1

    print("\n[검증]")
    for k, v in verify_fw_table(db_info).items():
        print(f"-- {k}\n{v.to_string(index=False)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
