"""과거 경주 결과 저장/불러오기 (CSV 파일 기반)."""
import csv
import io
import os
import re

DATA_DIR = os.path.join("data", "racing")
RESULTS_FILE = os.path.join(DATA_DIR, "results.csv")

FIELDS = [
    "date", "meet", "race_no", "distance", "track", "gate", "horse",
    "jockey", "trainer", "weight", "body_weight", "rank", "odds",
]

# 업로드 CSV 헤더 별칭 (한글/영문 모두 허용)
ALIASES = {
    "date": ["date", "날짜", "일자", "경주일", "경주일자"],
    "meet": ["meet", "경마장", "장소", "시행경마장"],
    "race_no": ["race_no", "race", "경주번호", "경주", "경주no"],
    "distance": ["distance", "거리", "경주거리"],
    "track": ["track", "주로상태", "주로", "함수율"],
    "gate": ["gate", "마번", "게이트", "번호"],
    "horse": ["horse", "마명", "말", "말이름"],
    "jockey": ["jockey", "기수", "기수명"],
    "trainer": ["trainer", "조교사", "조교사명"],
    "weight": ["weight", "부담중량", "중량"],
    "body_weight": ["body_weight", "마체중", "체중"],
    "rank": ["rank", "순위", "착순", "도착순위"],
    "odds": ["odds", "단승배당", "단승", "배당", "단승식"],
}
_ALIAS_LOOKUP = {a.replace(" ", "").lower(): k for k, v in ALIASES.items() for a in v}

REQUIRED = ["date", "race_no", "horse", "rank"]


def _num(v, cast=float):
    if v is None:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", str(v).replace(",", ""))
    if not m:
        return None
    try:
        return cast(float(m.group()))
    except ValueError:
        return None


def body_weight_parts(v):
    """'480(+3)' -> (480, 3), '480' -> (480, None)."""
    if v is None or str(v).strip() == "":
        return None, None
    s = str(v)
    base = _num(s.split("(")[0], int)
    delta = None
    m = re.search(r"\(([+-]?\s*\d+)\)", s)
    if m:
        delta = int(m.group(1).replace(" ", ""))
    return base, delta


def normalize_date(v):
    s = str(v or "").strip()
    digits = re.sub(r"\D", "", s)
    if len(digits) == 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:]}"
    return s


def clean_row(raw):
    r = {k: (str(raw.get(k, "")).strip() if raw.get(k) is not None else "") for k in FIELDS}
    r["date"] = normalize_date(r["date"])
    r["meet"] = r["meet"] or "기본"
    for k in ("race_no", "distance", "gate", "rank"):
        n = _num(r[k], int)
        r[k] = "" if n is None else str(n)
    for k in ("weight", "odds"):
        n = _num(r[k])
        r[k] = "" if n is None else str(n)
    return r


def parse_csv_text(text):
    """CSV/TSV 텍스트를 표준 필드 dict 리스트로 변환. (rows, errors) 반환."""
    text = text.lstrip("﻿")
    if not text.strip():
        return [], ["내용이 비어 있습니다."]
    delim = "\t" if text.split("\n", 1)[0].count("\t") > text.split("\n", 1)[0].count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [r for r in reader if any(c.strip() for c in r)]
    header = [_ALIAS_LOOKUP.get(h.replace(" ", "").lower()) for h in rows[0]]
    missing = [k for k in REQUIRED if k not in header]
    if missing:
        names = ", ".join(ALIASES[k][1] for k in missing)
        return [], [f"필수 열이 없습니다: {names} (첫 줄은 헤더여야 합니다)"]
    out, errors = [], []
    for i, row in enumerate(rows[1:], start=2):
        raw = {header[j]: row[j] for j in range(min(len(header), len(row))) if header[j]}
        r = clean_row(raw)
        if not r["date"] or not r["race_no"] or not r["horse"] or not r["rank"]:
            errors.append(f"{i}번째 줄: 날짜/경주번호/마명/순위 중 빈 값이 있어 건너뜀")
            continue
        out.append(r)
    return out, errors


def load_results():
    if not os.path.exists(RESULTS_FILE):
        return []
    with open(RESULTS_FILE, "r", encoding="utf-8-sig", newline="") as f:
        return [clean_row(r) for r in csv.DictReader(f)]


def _key(r):
    return (r["date"], r["meet"], r["race_no"], r["horse"])


def save_results(rows):
    os.makedirs(DATA_DIR, exist_ok=True)
    rows = sorted(rows, key=lambda r: (r["date"], r["meet"], int(r["race_no"] or 0), int(r["rank"] or 99)))
    with open(RESULTS_FILE, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def append_results(new_rows):
    """중복(날짜+경마장+경주번호+마명)은 새 값으로 덮어씀. (추가 건수, 갱신 건수) 반환."""
    existing = {_key(r): r for r in load_results()}
    added = updated = 0
    for r in new_rows:
        k = _key(r)
        if k in existing:
            updated += 1
        else:
            added += 1
        existing[k] = r
    save_results(list(existing.values()))
    return added, updated


def clear_results():
    if os.path.exists(RESULTS_FILE):
        os.remove(RESULTS_FILE)


def results_csv_text():
    if not os.path.exists(RESULTS_FILE):
        return ",".join(FIELDS) + "\n"
    with open(RESULTS_FILE, "r", encoding="utf-8-sig") as f:
        return f.read()
