"""체험용 '가상' 경주 데이터 생성기. 실제 경주 기록이 아닙니다."""
import random
from datetime import date, timedelta

SYLL = ["천", "풍", "백", "마", "금", "강", "별", "빛", "산", "해", "용", "호", "운", "질", "주", "왕", "청", "광", "승", "리"]
JOCKEYS = [f"가상기수{c}" for c in "가나다라마바사아자차카타"]
TRAINERS = [f"가상조교사{c}" for c in "가나다라마바사아"]
DISTANCES = [1000, 1200, 1300, 1400, 1600, 1800, 2000]
TRACKS = ["건조", "양호", "다습", "포화", "불량"]


def generate(n_days=40, races_per_day=8, seed=7):
    rnd = random.Random(seed)
    horses = {}
    names = set()
    while len(names) < 160:
        names.add("".join(rnd.choice(SYLL) for _ in range(3)))
    for nm in names:
        horses[nm] = {
            "ability": rnd.gauss(0, 1), "best_dist": rnd.choice(DISTANCES),
            "mud": rnd.gauss(0, 0.4), "bw": rnd.randint(430, 520),
            "trainer": rnd.choice(TRAINERS),
        }
    jskill = {j: rnd.gauss(0, 0.4) for j in JOCKEYS}
    rows = []
    start = date(2026, 6, 6)
    pool = list(horses)
    for d in range(n_days):
        day = start + timedelta(days=7 * (d // 2) + (d % 2))
        rnd.shuffle(pool)
        used = 0
        for rno in range(1, races_per_day + 1):
            n = rnd.randint(8, 12)
            field = pool[used:used + n]
            used += n
            if len(field) < 6:
                break
            dist = rnd.choice(DISTANCES)
            track = rnd.choice(TRACKS)
            wet = TRACKS.index(track) >= 2
            jks = rnd.sample(JOCKEYS, len(field))
            perf = []
            for g, (h, jk) in enumerate(zip(field, jks), 1):
                hh = horses[h]
                hh["bw"] += rnd.randint(-6, 6)
                s = (hh["ability"] + jskill[jk] - abs(dist - hh["best_dist"]) / 600
                     + (hh["mud"] if wet else 0) - 0.03 * g + rnd.gauss(0, 1.0))
                perf.append((s, g, h, jk))
            perf.sort(key=lambda t: -t[0])
            strengths = [t[0] for t in perf]
            import math
            ex = [math.exp(1.2 * s) for s in strengths]
            tot = sum(ex)
            for rank, (s, g, h, jk) in enumerate(perf, 1):
                p = math.exp(1.2 * (s + rnd.gauss(0, 0.8))) / tot
                odds = round(max(1.1, min(150.0, 0.8 / max(p, 0.005))), 1)
                rows.append({
                    "date": day.isoformat(), "meet": "예시경마장", "race_no": str(rno),
                    "distance": str(dist), "track": track, "gate": str(g), "horse": h,
                    "jockey": jk, "trainer": horses[h]["trainer"],
                    "weight": str(rnd.choice([52, 53, 54, 55, 56, 57])),
                    "body_weight": str(horses[h]["bw"]), "rank": str(rank), "odds": str(odds),
                })
    return rows
