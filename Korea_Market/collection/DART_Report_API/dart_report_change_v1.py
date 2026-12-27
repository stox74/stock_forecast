# -*- coding: utf-8 -*-
"""
dart_report_change_v1.py
작년 같은 종류의 보고서와 비교해 달라진 문장을 찾아 investar DB 에 저장한다.

입력 (읽기만)  kr_dart_report, kr_dart_report_section   (dart_report_collector 가 저장한 것)
출력           kr_dart_report_pair      비교한 보고서 한 쌍과 달라진 정도
               kr_dart_section_change   달라진 문장 하나

비교 규칙
  - 3분기는 작년 3분기, 사업보고서는 작년 사업보고서와 비교한다.
  - 작년 보고서가 정정됐으면, 올해 보고서를 낸 날까지 나온 마지막 정정본을 쓴다 (그날 알 수 있던 내용만 사용).
  - 숫자와 날짜를 가린 문장이 같으면 새 문장으로 보지 않고 '숫자' 변경으로 나눈다.

종류 (kind)
  added 새 문장 / removed 사라진 문장 / edited 고쳐 쓴 문장 / number 숫자만 바뀐 문장이나 표 줄
"""
from __future__ import annotations

import hashlib
import re
import time
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd
from sqlalchemy import text

VERSION = "dart_report_change_v1"
RULE = "c1"
T_REP, T_TXT = "kr_dart_report", "kr_dart_report_section"
T_PAIR, T_CHG = "kr_dart_report_pair", "kr_dart_section_change"
VIEWER = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="

# 비교할 목차. 재무 주석은 양이 많고 숫자 위주라 뺐다 (재무 숫자는 기존 재무 표에 있음)
CODES = ("BUSINESS", "MDNA", "AUDIT", "PROTECT")
KIND = {"added": "새 문장", "removed": "사라진 문장", "edited": "고친 문장", "number": "숫자 변경"}

# 위에서부터 먼저 맞는 주제 하나를 붙인다
TOPIC = [
    ("계속기업·감사", r"계속기업|의견거절|한정의견|부적정|중요한불확실성"),
    ("소송·제재", r"소송|피소|제재|과징금|벌금|손해배상"),
    ("수주", r"수주"),
    ("가동률", r"가동률|가동율|가동시간"),
    ("증설·설비투자", r"증설|신설공장|신공장|설비투자|시설투자|투자계획|생산능력|CAPA"),
    ("판매가격", r"판매가격|판매단가|가격변동|제품가격|판가|가격추이"),
    ("원재료", r"원재료|원자재|매입단가|매입가격"),
    ("신제품·연구개발", r"연구개발|신제품|임상|품목허가|특허|상용화|양산"),
    ("계약·고객", r"공급계약|판매계약|라이선스|라이센스|주요계약|주요고객|매출처|업무협약"),
    ("수출·해외", r"수출|해외법인|해외시장|관세|북미|유럽|중국"),
    ("경쟁·시장", r"시장점유율|점유율|경쟁|시장규모|시장전망"),
]
TOPIC = [(n, re.compile(p)) for n, p in TOPIC]
MASK = re.compile(r"\d[\d,.]*")
SENT = re.compile(r"(?<=[다음함됨임요]\.)\s+|(?<=[다음함됨임]\.)(?=[가-힣A-Z(])")


def topic_of(s: str) -> str:
    d = re.sub(r"\s+", "", s)
    return next((n for n, rx in TOPIC if rx.search(d)), "")


def mask(s: str) -> str:
    """숫자를 # 로, 공백과 기호 차이를 없앤 비교용 문장"""
    return re.sub(r"[\s·ㆍ,.\-–—'\"‘’“”△▲()（）]+", "", MASK.sub("#", s)).replace("##", "#")


def units(txt: str) -> List[Tuple[str, str, str]]:
    """본문 -> (종류, 원문, 비교용). 표는 한 줄, 글은 한 문장씩. 뜻이 없는 짧은 조각은 뺀다."""
    out, head = [], ""
    for ln in txt.split("\n"):
        ln = ln.strip()
        if not ln:
            continue
        if " | " in ln:
            k = mask(ln.replace("|", ""))
            if len(re.sub(r"[^가-힣A-Za-z]", "", k)) >= 2 and re.search(r"\d", ln):
                out.append(("table", (f"[{head[:80]}] " if head else "") + ln, k))
            continue
        head = ln if len(ln) <= 80 else head
        for s in SENT.split(ln):
            s = s.strip()
            k = mask(s)
            if len(re.sub(r"[^가-힣A-Za-z]", "", k)) >= 8:
                out.append(("prose", s, k))
    return out


def _grams(k: str) -> frozenset:
    return frozenset(k[i:i + 3] for i in range(max(1, len(k) - 2)))


def compare(new: str, old: str, max_fuzzy: int = 700, min_sim: float = 0.5) -> Tuple[List[Dict[str, Any]], Counter]:
    """두 본문을 비교한다. 반환: 달라진 것 목록, 개수"""
    A, B = units(new), units(old)
    pool: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    for j, (u, _, k) in enumerate(B):
        pool[(u, k)].append(j)
    used, left, out, cnt = set(), [], [], Counter()
    for u, s, k in A:
        c = pool.get((u, k))
        if not c:
            left.append((u, s, k))
            continue
        # 같은 틀의 문장이 여럿이면 원문까지 같은 것을 먼저 짝짓는다
        j = next((x for x in c if B[x][1] == s), c[0])
        c.remove(j)
        used.add(j)
        if MASK.findall(B[j][1].split("] ", 1)[-1]) == MASK.findall(s.split("] ", 1)[-1]):
            cnt["same_" + u] += 1
        else:
            cnt["number_" + u] += 1
            out.append(dict(kind="number", unit=u, old=B[j][1], new=s, sim=1.0, key=k))
    gone = [B[j] for j in range(len(B)) if j not in used]
    # 같은 문장이 되풀이된 횟수만 다른 것은 달라진 것으로 보지 않는다
    ka, kb = {(u, k) for u, _, k in A}, {(u, k) for u, _, k in B}
    for side, other in ((left, kb), (gone, ka)):
        rep = [x for x in side if (x[0], x[2]) in other]
        if side is left:
            for x in rep:
                cnt["same_" + x[0]] += 1
        side[:] = [x for x in side if (x[0], x[2]) not in other]
    # 문장끼리 비슷하면 '고친 문장' 으로 짝짓는다
    pa = [x for x in left if x[0] == "prose"][:max_fuzzy]
    pb = [x for x in gone if x[0] == "prose"][:max_fuzzy]
    ga, gb = [_grams(x[2]) for x in pa], [_grams(x[2]) for x in pb]
    where = defaultdict(list)
    for j, g in enumerate(gb):
        for t in g:
            where[t].append(j)
    cand = []
    for i, g in enumerate(ga):
        hit = Counter(j for t in g for j in where.get(t, ()))
        for j, n in hit.most_common(5):
            sim = n / (len(g) + len(gb[j]) - n)
            if sim >= min_sim:
                cand.append((sim, i, j))
    ua, ub = set(), set()
    for sim, i, j in sorted(cand, reverse=True):
        if i in ua or j in ub:
            continue
        ua.add(i)
        ub.add(j)
        cnt["edited_prose"] += 1
        out.append(dict(kind="edited", unit="prose", old=pb[j][1], new=pa[i][1], sim=round(sim, 3), key=pa[i][2]))
    ea, eb = {id(pa[i]) for i in ua}, {id(pb[j]) for j in ub}
    for x in left:
        if id(x) not in ea:
            cnt["added_" + x[0]] += 1
            out.append(dict(kind="added", unit=x[0], old=None, new=x[1], sim=None, key=x[2]))
    for x in gone:
        if id(x) not in eb:
            cnt["removed_" + x[0]] += 1
            out.append(dict(kind="removed", unit=x[0], old=x[1], new=None, sim=None, key=x[2]))
    return out, cnt


# =============================================================================
# DB
# =============================================================================
DDL = {
    T_PAIR: f"""CREATE TABLE IF NOT EXISTS {T_PAIR} (
        rcept_no VARCHAR(14) NOT NULL, prev_rcept_no VARCHAR(14) NOT NULL, ticker VARCHAR(12), reprt_code VARCHAR(5), period_end DATE,
        rcept_dt DATE, n_same INT, n_added INT, n_removed INT, n_edited INT, n_number INT, change_ratio DOUBLE, rule_ver VARCHAR(10),
        compared_at DATETIME, PRIMARY KEY (rcept_no))""",
    T_CHG: f"""CREATE TABLE IF NOT EXISTS {T_CHG} (
        rcept_no VARCHAR(14) NOT NULL, seq INT NOT NULL, prev_rcept_no VARCHAR(14) NOT NULL, section_code VARCHAR(30) NOT NULL,
        kind VARCHAR(10) NOT NULL, unit VARCHAR(10) NOT NULL, topic VARCHAR(30), similarity DOUBLE, new_text TEXT, old_text TEXT,
        text_hash CHAR(32), PRIMARY KEY (rcept_no, seq))""",
}
INDEX = [("ix_pair_ticker", T_PAIR, "ticker, period_end"), ("ix_chg_topic", T_CHG, "topic, kind"), ("ix_chg_hash", T_CHG, "text_hash")]


def ensure_tables(engine) -> None:
    my = engine.dialect.name in ("mysql", "mariadb")
    with engine.begin() as c:
        for q in DDL.values():
            c.execute(text(q + (" ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci" if my else "")))
        for nm, t, cols in INDEX:
            if my:
                if not c.execute(text("SELECT COUNT(*) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE() "
                                      "AND TABLE_NAME = :t AND INDEX_NAME = :i"), {"t": t, "i": nm}).scalar():
                    c.execute(text(f"CREATE INDEX {nm} ON {t} ({cols})"))
            else:
                c.execute(text(f"CREATE INDEX IF NOT EXISTS {nm} ON {t} ({cols})"))


def find_pairs(reports: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, int]]:
    """처음 낸 보고서마다 작년 같은 보고서를 찾는다."""
    r = reports.copy()
    r["pe"] = pd.PeriodIndex(pd.to_datetime(r["period_end"]), freq="M")
    r["rcept_dt"] = pd.to_datetime(r["rcept_dt"])
    first = r.sort_values(["is_correction", "rcept_no"]).drop_duplicates(["corp_code", "reprt_code", "pe"])
    by = {k: g.sort_values("rcept_no") for k, g in r.groupby(["corp_code", "reprt_code", "pe"])}
    rows, none = [], 0
    for x in first.itertuples():
        g = by.get((x.corp_code, x.reprt_code, x.pe - 12))
        g = g[g["rcept_dt"] <= x.rcept_dt] if g is not None else None
        if g is None or g.empty:
            none += 1
            continue
        rows.append((x.rcept_no, g["rcept_no"].iloc[-1], x.ticker, x.reprt_code, x.period_end, x.rcept_dt.date()))
    return (pd.DataFrame(rows, columns=["rcept_no", "prev", "ticker", "reprt_code", "period_end", "rcept_dt"]),
            {"보고서": len(first), "비교 가능": len(rows), "작년 보고서 없음": none})


def run(engine, col, tickers: Optional[Sequence[str]] = None, redo: bool = False, max_number: int = 80) -> Dict[str, Any]:
    """col = dart_report_collector 모듈. 이미 비교한 쌍은 건너뛴다."""
    ensure_tables(engine)
    q, p = f"SELECT rcept_no, corp_code, ticker, reprt_code, period_end, rcept_dt, is_correction FROM {T_REP} WHERE status = 'ok'", {}
    if tickers is not None:
        q, p = q + " AND ticker IN :t", {"t": [str(t).strip().zfill(6) for t in tickers]}
    rep = col.read(engine, q, **p)
    if rep.empty:
        raise RuntimeError("저장된 보고서가 없습니다. 먼저 수집 노트북을 실행하세요.")
    pairs, info = find_pairs(rep)
    print("[짝짓기] " + ", ".join(f"{k} {v:,}" for k, v in info.items()))
    done = col.read(engine, f"SELECT rcept_no, prev_rcept_no, rule_ver FROM {T_PAIR}")
    old = {(a, b) for a, b, v in zip(done["rcept_no"], done["prev_rcept_no"], done["rule_ver"]) if v == RULE}
    todo = pairs if redo else pairs[[(a, b) not in old for a, b in zip(pairs["rcept_no"], pairs["prev"])]]
    print(f"[비교] 새로 비교할 쌍 {len(todo):,}개")
    if len(pairs) == 0:
        print("       작년 보고서가 없어 비교할 수 없습니다. 수집 노트북에서 DAYS_BACK 을 1130 으로 늘려 다시 받으세요.")
    where = " OR ".join(f"section_code = '{c}' OR section_code LIKE '{c}.%'" for c in CODES)
    t0, ok, fail = time.time(), 0, []
    for i, x in enumerate(todo.itertuples(), 1):
        try:
            d = col.read(engine, f"SELECT rcept_no, seq, section_code, text FROM {T_TXT} WHERE rcept_no IN :r AND ({where}) ORDER BY rcept_no, seq",
                         r=[x.rcept_no, x.prev])
            txt = {k: "\n".join(g["text"].fillna("")) for k, g in d.groupby(["rcept_no", "section_code"])}
            # 한쪽에만 세부 목차가 있으면(옛 서식) 장 전체끼리 비교한다
            codes = []
            for c in CODES:
                a = {k[1] for k, v in txt.items() if k[0] == x.rcept_no and k[1].split(".")[0] == c and v.strip()}
                b = {k[1] for k, v in txt.items() if k[0] == x.prev and k[1].split(".")[0] == c and v.strip()}
                codes += [(k, [k]) for k in sorted(a | b)] if (a & b or not (a and b)) else [(c, sorted(a | b))]
            res, cnt, n_num = [], Counter(), 0
            for name, ks in codes:
                chg, n = compare("\n".join(txt.get((x.rcept_no, k), "") for k in ks), "\n".join(txt.get((x.prev, k), "") for k in ks))
                cnt.update(n)
                for y in chg:
                    y["topic"] = topic_of((y["new"] or "") + (y["old"] or ""))
                    if y["kind"] == "number":              # 숫자 변경은 주제가 있는 것만, 정해 둔 개수까지
                        if not y["topic"] or n_num >= max_number:
                            continue
                        n_num += 1
                    elif y["unit"] == "table" and not y["topic"]:
                        continue
                    res.append(dict(y, code=name))
            _save(engine, col, x, res, cnt)
            ok += 1
        except Exception as e:
            fail.append((x.rcept_no, f"{type(e).__name__}: {e}"[:200]))
        if i % 100 == 0:
            el = time.time() - t0
            print(f"  {i:,}/{len(todo):,}  경과 {el / 60:.1f}분  남은 시간 약 {el / i * (len(todo) - i) / 60:.0f}분")
    print(f"[끝] 비교 {ok:,}쌍, 실패 {len(fail):,}쌍")
    for f in fail[:10]:
        print("  실패:", *f)
    return dict(info, ok=ok, fail=fail)


def _save(engine, col, x, res, cnt) -> None:
    n = lambda k, u=("prose", "table"): sum(cnt[f"{k}_{z}"] for z in u)
    pr = ("prose",)
    base = n("same", pr) + n("number", pr) + n("edited", pr) + max(n("added", pr), n("removed", pr))
    ratio = (n("edited", pr) + max(n("added", pr), n("removed", pr))) / base if base else None
    rows = [dict(r=x.rcept_no, q=i, p=x.prev, c=y["code"], k=y["kind"], u=y["unit"], t=y["topic"], s=y["sim"],
                 n=(y["new"] or None) and y["new"][:8000], o=(y["old"] or None) and y["old"][:8000],
                 h=hashlib.md5(y["key"].encode("utf-8")).hexdigest()) for i, y in enumerate(res, 1)]
    with engine.begin() as c:
        for t in (T_CHG, T_PAIR):
            c.execute(text(f"DELETE FROM {t} WHERE rcept_no = :r"), {"r": x.rcept_no})
        for i in range(0, len(rows), 200):
            c.execute(text(f"INSERT INTO {T_CHG} (rcept_no, seq, prev_rcept_no, section_code, kind, unit, topic, similarity, new_text, old_text, "
                           "text_hash) VALUES (:r,:q,:p,:c,:k,:u,:t,:s,:n,:o,:h)"), rows[i:i + 200])
        c.execute(text(f"INSERT INTO {T_PAIR} (rcept_no, prev_rcept_no, ticker, reprt_code, period_end, rcept_dt, n_same, n_added, n_removed, "
                       "n_edited, n_number, change_ratio, rule_ver, compared_at) VALUES (:r,:p,:t,:c,:e,:d,:s,:a,:m,:x,:n,:g,:v,:ts)"),
                  dict(r=x.rcept_no, p=x.prev, t=x.ticker, c=x.reprt_code, e=x.period_end, d=x.rcept_dt, s=n("same"), a=n("added"),
                       m=n("removed"), x=n("edited"), n=n("number"), g=ratio, v=RULE, ts=col.now()))


# =============================================================================
# 조회
# =============================================================================
def summary(engine, col, tickers: Optional[Sequence[str]] = None) -> pd.DataFrame:
    """보고서별 달라진 정도. 글이 많이 바뀐 순서"""
    q, p = "", {}
    if tickers is not None:
        q, p = " WHERE p.ticker IN :t", {"t": list(tickers)}
    d = col.read(engine, f"SELECT r.corp_name, r.report_nm, p.change_ratio, p.n_added, p.n_removed, p.n_edited, p.n_number, p.n_same, p.rcept_no "
                 f"FROM {T_PAIR} p JOIN {T_REP} r ON r.rcept_no = p.rcept_no" + q, **p)
    d.columns = ["회사", "보고서", "달라진 비율", "새 문장", "사라진 문장", "고친 문장", "숫자 변경", "그대로", "접수번호"]
    d["달라진 비율"] = d["달라진 비율"].astype(float)
    return d.sort_values("달라진 비율", ascending=False).reset_index(drop=True)


def changes(engine, col, rcept_no: str, topic: Optional[str] = None, kinds: Sequence[str] = ("added", "removed", "edited", "number")) -> pd.DataFrame:
    """보고서 하나의 달라진 문장. 주제가 있는 것이 먼저 나온다."""
    q = f"SELECT topic, kind, section_code, new_text, old_text, seq FROM {T_CHG} WHERE rcept_no = :r AND kind IN :k"
    p: Dict[str, Any] = {"r": rcept_no, "k": list(kinds)}
    if topic:
        q, p["t"] = q + " AND topic = :t", topic
    d = col.read(engine, q, **p)
    d["_o"] = (d["topic"] == "").astype(int) * 10 + d["kind"].map({"added": 0, "edited": 1, "removed": 2, "number": 3})
    d["kind"] = d["kind"].map(KIND)
    d = d.sort_values(["_o", "seq"]).drop(columns=["_o", "seq"])
    d.columns = ["주제", "종류", "목차", "올해", "작년"]
    return d.fillna("").reset_index(drop=True)


def topic_feed(engine, col, topic: str, kinds: Sequence[str] = ("added", "edited"), days: int = 120, limit: int = 50, common: int = 5) -> pd.DataFrame:
    """여러 회사에서 한 주제의 달라진 문장만 모아 본다. common 개 이상 회사에 똑같이 나온 문구(서식 문구)는 뺀다."""
    d = col.read(engine, f"SELECT r.corp_name, r.corp_code, r.report_nm, r.rcept_dt, c.kind, c.new_text, c.old_text, c.text_hash, c.rcept_no "
                 f"FROM {T_CHG} c JOIN {T_REP} r ON r.rcept_no = c.rcept_no WHERE c.topic = :t AND c.kind IN :k AND r.rcept_dt >= :d",
                 t=topic, k=list(kinds), d=(col.now() - pd.Timedelta(days=days)).date())
    if d.empty:
        return pd.DataFrame(columns=["회사", "보고서", "접수일", "종류", "올해", "작년", "원문 주소"])
    d = d[d.groupby("text_hash")["corp_code"].transform("nunique") < common]
    d = d.sort_values(["rcept_dt", "rcept_no"], ascending=False).head(limit)
    d["kind"], d["url"] = d["kind"].map(KIND), VIEWER + d["rcept_no"]
    d = d[["corp_name", "report_nm", "rcept_dt", "kind", "new_text", "old_text", "url"]].fillna("")
    d.columns = ["회사", "보고서", "접수일", "종류", "올해", "작년", "원문 주소"]
    return d.reset_index(drop=True)
