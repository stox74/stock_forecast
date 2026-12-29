# -*- coding: utf-8 -*-
"""
run_trade_forecast_parallel_v1.py
수출 예측(run_trade_adv_forecast_v7.py)을 여러 개 동시에 돌려 시간을 줄인다.

- v7 과 같은 폴더(Korea_trade_data_forecast)에 두고 PyCharm 에서 오른쪽 클릭으로 실행한다
- 예측 방법과 결과는 v7 과 같다. 품목을 잘게 나눠 여러 프로세스가 차례로 가져가 처리할 뿐이다
- 이미 끝난 품목은 v7 이 알아서 건너뛴다 (v7 의 SINCE 설정을 그대로 따른다)
- 먼저 돌리던 v7 은 멈추고 실행할 것. 돌고 있으면 알려 주고 시작하지 않는다
"""
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import psutil

# ---------------------------------------------------------------- 설정
WORKERS = None        # 동시에 돌릴 개수. None = 자동 (CPU 코어 수 - 2, 최대 8). PC 가 버벅이면 4 로
PIECES_PER_WORKER = 4 # 일감을 잘게 나눠 먼저 끝난 쪽이 더 가져가게 함
USE_GPU = False       # LSTM 이 작아 CPU 가 유리하고, 여러 개가 GPU 메모리를 다투는 것도 막음
EXTRA_ARGS = []       # 예: ["--models", "sarima,ets,theta"]  (LSTM, Prophet 제외)
# -------------------------------------------------------------------

HERE = Path(__file__).resolve().parent
TARGET = HERE / "run_trade_adv_forecast_v7.py"


def others():
    """이미 돌고 있는 v7 프로세스"""
    out = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmd = p.info["cmdline"] or []
            if p.pid != os.getpid() and "python" in (p.info["name"] or "").lower() \
                    and any(str(c).endswith(TARGET.name) for c in cmd):
                out.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return out


def check_running():
    left = []
    for p in others():
        try:
            parent = p.parent()
            mine = "--parts" in p.cmdline() and (parent is None or not parent.is_running())
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if mine:      # 지난번에 이 코드를 강제로 멈춰 남은 자식 프로세스
            print(f"[정리] 지난 실행에서 남은 프로세스 {p.pid} 를 끝냅니다")
            p.kill()
        else:
            left.append(p.pid)
    if left:
        raise SystemExit(f"[중단] {TARGET.name} 이 이미 돌고 있습니다 (프로세스 {left}).\n"
                         "       그 실행 창의 빨간 네모(중지)를 누른 다음 다시 실행하세요. 저장된 결과는 그대로 남습니다.")


def child_env(threads):
    e = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1", TF_CPP_MIN_LOG_LEVEL="2")
    # 프로세스마다 스레드를 여러 개 쓰면 서로 CPU 를 빼앗아 오히려 느려진다
    for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS",
              "TF_NUM_INTRAOP_THREADS", "TF_NUM_INTEROP_THREADS"):
        e[k] = str(threads)
    if not USE_GPU:
        e["CUDA_VISIBLE_DEVICES"] = "-1"
    return e


def run_pieces(pieces, parts, workers, log_dir, env):
    """pieces 를 workers 개씩 동시에 돌린다. 반환 {조각 번호: 종료 코드}"""
    queue, live, codes, t0, shown = list(pieces), {}, {}, time.time(), 0.0
    try:
        while queue or live:
            while queue and len(live) < workers:
                n = queue.pop(0)
                f = open(log_dir / f"part_{n:02d}.log", "a", encoding="utf-8")
                cmd = [sys.executable, str(TARGET), "--part", str(n), "--parts", str(parts)] + EXTRA_ARGS
                live[n] = (subprocess.Popen(cmd, cwd=str(HERE), env=env, stdout=f, stderr=subprocess.STDOUT), f)
            time.sleep(2)
            for n in [n for n, (p, _) in live.items() if p.poll() is not None]:
                p, f = live.pop(n)
                f.close()
                codes[n] = p.returncode
            if time.time() - shown > 60 or not (queue or live):
                shown = time.time()
                print(progress(log_dir, parts, len(live), len(queue), t0), flush=True)
    finally:
        for p, f in live.values():     # 도중에 멈추면 자식도 함께 끝낸다
            p.kill()
            f.close()
    return codes


def progress(log_dir, parts, n_live, n_queue, t0):
    """로그를 읽어 처리한 품목 수와 남은 시간을 어림한다."""
    done = total = known = 0
    for p in log_dir.glob("part_*.log"):
        t = p.read_text(encoding="utf-8", errors="replace")
        m = re.findall(r"이번에 예측할 코드 (\d+)개", t)
        if m:
            total += int(m[-1])
            known += 1
            done += len(re.findall(r"^\[\d+/\d+\] ", t, flags=re.M))
    mins = (time.time() - t0) / 60
    msg = f"[{datetime.now():%H:%M}] 처리 {done}개, 돌고 있는 조각 {n_live}, 기다리는 조각 {n_queue}, 지난 시간 {mins:.0f}분"
    if known and done >= 20 and (n_live or n_queue):
        est = total + total / known * (parts - known)
        if est > done:
            msg += f", 남은 시간 약 {mins * (est - done) / done:.0f}분"
    return msg


def summary(log_dir):
    skip, err, save_fail = [], [], 0
    for p in log_dir.glob("part_*.log"):
        t = p.read_text(encoding="utf-8", errors="replace")
        skip += re.findall(r"^\[SKIP\] (\S+): (.+)$", t, flags=re.M)
        err += re.findall(r"^\[오류\] (\d+): (.+)$", t, flags=re.M)
        save_fail += t.count("배치 저장 실패")
    return dict(skip), dict(err), save_fail


def main():
    if not TARGET.exists():
        raise SystemExit(f"{TARGET.name} 이 같은 폴더에 없습니다: {HERE}")
    check_running()
    cores = psutil.cpu_count(logical=False) or 4
    workers = WORKERS or max(1, min(8, cores - 2))
    parts = workers * PIECES_PER_WORKER
    log_dir = HERE / "parallel_logs" / f"{datetime.now():%Y%m%d_%H%M%S}"
    log_dir.mkdir(parents=True)
    env = child_env(max(1, cores // workers))
    print(f"CPU 코어 {cores}개, 동시에 {workers}개 실행, 일감 {parts}조각")
    print(f"조각별 기록: {log_dir}")
    print("1분마다 진행 상황을 알려 줍니다. 처음 몇 분은 준비 시간이라 0개로 나올 수 있습니다\n")
    codes = run_pieces(range(1, parts + 1), parts, workers, log_dir, env)

    bad = [n for n, c in codes.items() if c != 0]
    _, _, save_fail = summary(log_dir)
    if bad or save_fail:
        # 여러 개가 같은 표에 동시에 저장하다 부딪친 경우 등. 저장된 것은 건너뛰므로 빠진 것만 다시 한다
        print(f"\n[재시도] 실패한 조각 {len(bad)}개, 저장 실패 {save_fail}번 -> 빠진 품목만 동시에 2개씩 다시 합니다")
        retry_dir = log_dir / "retry"
        retry_dir.mkdir()
        codes = run_pieces(range(1, parts + 1), parts, min(2, workers), retry_dir, env)
        bad = [n for n, c in codes.items() if c != 0]
        final = retry_dir
    else:
        final = log_dir
    skip, err, save_fail = summary(final)
    print("\n================ 결과 ================")
    if skip:
        c = Counter(re.sub(r"\s*\(.*", "", re.sub(r"\d+", "N", r)) for r in skip.values())
        print(f"건너뛴 품목 {len(skip)}개: " + ", ".join(f"{k} {v}개" for k, v in c.most_common()))
        stop = [k for k, v in skip.items() if v.startswith("끊김")]
        if stop:
            print(f"  '끊김' {len(stop)}개는 수출입 수집(V10)을 실행한 뒤 이 코드를 다시 돌리면 채워집니다: {', '.join(stop[:20])}")
    for k, v in list(err.items())[:20]:
        print(f"오류 {k}: {v[:150]}")
    if bad or save_fail:
        print(f"[확인 필요] 아직 실패한 조각 {bad}, 저장 실패 {save_fail}번. 기록 폴더의 로그를 확인하세요: {final}")
    r = subprocess.run([sys.executable, str(TARGET), "--list-only"], cwd=str(HERE), env=env, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    for line in r.stdout.splitlines():
        if line.startswith("[추가 예측]"):
            print(line.replace("[추가 예측]", "[DB 확인]").replace("건너뜁니다", "완료됨").replace("이번에 예측할", "아직 예측이 없는")[:300])
    print("끝났습니다. v7 파일의 SINCE 를 None 으로 되돌린 뒤 earnings_signal_monthly_v2.py 를 실행하세요.")


if __name__ == "__main__":
    main()
