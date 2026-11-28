"""경마 예측 모델.

1) 과거 결과를 날짜순으로 훑으면서 '그 시점까지 알 수 있었던 정보'로만 특징값을 만든다
   (미래 정보 누수 방지).
2) 조건부 로짓(경주 안에서 누가 1등할지 고르는 다항 로짓)으로 특징 가중치를 학습한다.
   데이터가 적으면 기본 가중치 쪽으로 강하게 끌어당겨(정규화) 과적합을 막는다.
3) 우승 확률에서 Harville 공식으로 2·3등 확률을 계산해 복승/쌍승/삼복승 등을 추정한다.
"""
import math
from collections import defaultdict
from datetime import date as _date

import numpy as np

from .storage import body_weight_parts

FEATURES = [
    ("form", "최근 성적", 0.6),
    ("win", "통산 우승률", 0.3),
    ("place", "통산 입상률(3위내)", 0.3),
    ("jockey", "기수 승률", 0.3),
    ("trainer", "조교사 승률", 0.15),
    ("dist", "거리 적성", 0.2),
    ("cond", "주로상태 적성", 0.1),
    ("gate", "게이트(마번) 유불리", 0.05),
    ("wchg", "마체중 급변", -0.1),
    ("layoff", "장기 휴양(90일+)", -0.1),
    ("load", "부담중량(경주 평균 대비)", -0.1),
    ("debut", "데뷔전(기록 없음)", -0.2),
]
FEAT_KEYS = [f[0] for f in FEATURES]
FEAT_LABEL = {f[0]: f[1] for f in FEATURES}
DEFAULT_W = [f[2] for f in FEATURES]
PRIOR_STRENGTH = 20.0  # 기본 가중치를 '가상 경주 20개' 만큼 믿는다


def _to_date(s):
    try:
        y, m, d = (int(x) for x in s.split("-"))
        return _date(y, m, d)
    except Exception:
        return None


def _i(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class Stats:
    """특정 시점까지의 누적 통계."""

    def __init__(self):
        self.horse = defaultdict(list)  # horse -> [run]
        self.jockey = defaultdict(lambda: [0, 0])  # wins, runs
        self.trainer = defaultdict(lambda: [0, 0])
        self.gate = defaultdict(lambda: [0.0, 0])  # sum finish score, n

    def update_race(self, race):
        n = len(race["entries"])
        for e in race["entries"]:
            rank = e.get("rank")
            if rank is None:
                continue
            fs = 1.0 - (rank - 1) / (n - 1) if n > 1 else 1.0
            fs = max(0.0, min(1.0, fs))
            self.horse[e["horse"]].append({
                "date": race["date_obj"], "distance": race["distance"], "track": race["track"],
                "fs": fs, "rank": rank, "bw": e.get("bw"),
            })
            win = 1 if rank == 1 else 0
            if e.get("jockey"):
                self.jockey[e["jockey"]][0] += win
                self.jockey[e["jockey"]][1] += 1
            if e.get("trainer"):
                self.trainer[e["trainer"]][0] += win
                self.trainer[e["trainer"]][1] += 1
            if e.get("gate") is not None:
                self.gate[e["gate"]][0] += fs
                self.gate[e["gate"]][1] += 1

    def features(self, race):
        """경주 내 각 출전마의 특징값 dict 리스트."""
        out = []
        loads = [e["weight"] for e in race["entries"] if e.get("weight") is not None]
        mean_load = sum(loads) / len(loads) if loads else None
        for e in race["entries"]:
            runs = sorted(self.horse.get(e["horse"], []), key=lambda r: r["date"] or _date.min, reverse=True)
            x = {}
            x["debut"] = 1.0 if not runs else 0.0
            # 최근 6경기 가중 평균 (최근일수록 가중치 큼), 평균 0.5로 수축
            sw = sfs = 0.0
            for i, r in enumerate(runs[:6]):
                w = 0.75 ** i
                sw += w
                sfs += w * r["fs"]
            form = (sfs + 0.5) / (sw + 1.0)
            x["form"] = form
            nr = len(runs)
            x["win"] = (sum(1 for r in runs if r["rank"] == 1) + 0.3) / (nr + 3)
            x["place"] = (sum(1 for r in runs if r["rank"] <= 3) + 0.9) / (nr + 3)
            # 거리 적성 (±200m)
            x["dist"] = 0.0
            if race["distance"]:
                sel = [r["fs"] for r in runs if r["distance"] and abs(r["distance"] - race["distance"]) <= 200]
                x["dist"] = (sum(sel) + 2 * form) / (len(sel) + 2) - form
            x["cond"] = 0.0
            if race["track"]:
                sel = [r["fs"] for r in runs if r["track"] == race["track"]]
                x["cond"] = (sum(sel) + 2 * form) / (len(sel) + 2) - form
            j = self.jockey.get(e.get("jockey"), [0, 0])
            x["jockey"] = (j[0] + 1.0) / (j[1] + 10)
            t = self.trainer.get(e.get("trainer"), [0, 0])
            x["trainer"] = (t[0] + 1.0) / (t[1] + 10)
            g = self.gate.get(e.get("gate"), [0.0, 0])
            x["gate"] = (g[0] + 10.0) / (g[1] + 20) - 0.5
            delta = e.get("bw_delta")
            if delta is None and e.get("bw") is not None:
                last_bw = next((r["bw"] for r in runs if r["bw"] is not None), None)
                if last_bw is not None:
                    delta = e["bw"] - last_bw
            x["wchg"] = min(abs(delta) / 10.0, 3.0) if delta is not None else 0.0
            x["layoff"] = 0.0
            if runs and runs[0]["date"] and race["date_obj"]:
                x["layoff"] = 1.0 if (race["date_obj"] - runs[0]["date"]).days >= 90 else 0.0
            x["load"] = (e["weight"] - mean_load) / 2.0 if (e.get("weight") is not None and mean_load) else 0.0
            x["_runs"] = nr
            out.append(x)
        return out


def build_race(date, meet, race_no, distance, track, entries):
    return {
        "date": date, "date_obj": _to_date(date), "meet": meet or "기본", "race_no": race_no,
        "distance": _i(distance), "track": (track or "").strip(), "entries": entries,
    }


def entry_from_row(r):
    bw, delta = body_weight_parts(r.get("body_weight"))
    odds = _f(r.get("odds"))
    return {
        "horse": r["horse"].strip(), "jockey": (r.get("jockey") or "").strip(),
        "trainer": (r.get("trainer") or "").strip(), "gate": _i(r.get("gate")),
        "weight": _f(r.get("weight")), "bw": bw, "bw_delta": delta,
        "rank": _i(r.get("rank")), "odds": odds if odds and odds > 1.0 else None,
    }


def group_races(rows):
    races = defaultdict(list)
    meta = {}
    for r in rows:
        k = (r["date"], r["meet"], _i(r["race_no"]))
        races[k].append(entry_from_row(r))
        meta.setdefault(k, (r.get("distance"), r.get("track")))
    out = []
    for k in sorted(races, key=lambda k: (k[0], k[1], k[2] or 0)):
        d, t = meta[k]
        out.append(build_race(k[0], k[1], k[2], d, t, races[k]))
    return out


def walk_forward(races):
    """날짜순으로 진행하며 (race, features) 리스트를 만들고, 최종 Stats도 반환."""
    stats = Stats()
    samples = []
    i = 0
    while i < len(races):
        day = races[i]["date"]
        j = i
        while j < len(races) and races[j]["date"] == day:
            j += 1
        todays = races[i:j]
        for race in todays:
            samples.append((race, stats.features(race)))
        for race in todays:
            stats.update_race(race)
        i = j
    return samples, stats


# ---------------- 조건부 로짓 ----------------

def _vec(x):
    return [x[k] for k in FEAT_KEYS]


def _softmax(us):
    m = max(us)
    ex = [math.exp(u - m) for u in us]
    s = sum(ex)
    return [e / s for e in ex]


class Model:
    def __init__(self, weights=None, mean=None, std=None, n_train=0):
        self.w = weights or list(DEFAULT_W)
        self.mean = mean or [0.0] * len(FEAT_KEYS)
        self.std = std or [1.0] * len(FEAT_KEYS)
        self.n_train = n_train

    def z(self, x):
        v = _vec(x)
        return [(v[k] - self.mean[k]) / self.std[k] for k in range(len(v))]

    def utilities(self, feats):
        return [sum(wk * zk for wk, zk in zip(self.w, self.z(x))) for x in feats]

    def probs(self, feats):
        return _softmax(self.utilities(feats))

    def contributions(self, feats):
        """경주 평균 대비 각 특징이 이 말의 점수를 얼마나 올리고/내렸는지."""
        zs = [self.z(x) for x in feats]
        n = len(zs)
        means = [sum(z[k] for z in zs) / n for k in range(len(FEAT_KEYS))]
        return [
            {FEAT_KEYS[k]: self.w[k] * (z[k] - means[k]) for k in range(len(FEAT_KEYS))}
            for z in zs
        ]


def _training_set(samples):
    data = []
    for race, feats in samples:
        if len(feats) < 2:
            continue
        winners = [i for i, e in enumerate(race["entries"]) if e.get("rank") == 1]
        if len(winners) != 1:
            continue
        data.append((feats, winners[0]))
    return data


def fit(samples, iters=400, lr=0.1):
    data = _training_set(samples)
    K = len(FEAT_KEYS)
    if not data:
        return Model(list(DEFAULT_W), n_train=0)
    allx = np.array([_vec(x) for feats, _ in data for x in feats], dtype=float)
    mean = allx.mean(axis=0)
    std = np.maximum(allx.std(axis=0), 1e-3)
    N = len(data)
    M = max(len(f) for f, _ in data)
    X = np.zeros((N, M, K))
    mask = np.zeros((N, M), dtype=bool)
    win = np.zeros(N, dtype=int)
    for r, (feats, w_idx) in enumerate(data):
        X[r, :len(feats)] = (np.array([_vec(x) for x in feats]) - mean) / std
        mask[r, :len(feats)] = True
        win[r] = w_idx
    Xwin = X[np.arange(N), win]
    w0 = np.array(DEFAULT_W)
    w = w0.copy()
    lam = PRIOR_STRENGTH / N  # 기본 가중치 쪽으로 끌어당기는 세기 (데이터 많을수록 약해짐)
    m_ = np.zeros(K)
    v_ = np.zeros(K)
    for t in range(1, iters + 1):
        u = X @ w
        u = np.where(mask, u, -np.inf)
        u -= u.max(axis=1, keepdims=True)
        e = np.exp(u)
        p = e / e.sum(axis=1, keepdims=True)
        g = (np.einsum("nm,nmk->k", p, X) - Xwin.sum(axis=0)) / N + 2 * lam * (w - w0)
        m_ = 0.9 * m_ + 0.1 * g
        v_ = 0.999 * v_ + 0.001 * g * g
        w -= lr * (m_ / (1 - 0.9 ** t)) / (np.sqrt(v_ / (1 - 0.999 ** t)) + 1e-8)
    return Model(w.tolist(), mean.tolist(), std.tolist(), n_train=N)


def backtest(samples):
    """앞 70% 경주로 학습, 뒤 30% 경주로 평가 (시간 순서 유지)."""
    data_samples = [s for s in samples if _training_set([s])]
    if len(data_samples) < 20:
        return None
    cut = int(len(data_samples) * 0.7)
    model = fit(data_samples[:cut], iters=250)
    test = data_samples[cut:]
    hit1 = hit3 = 0
    ll = ll_base = 0.0
    fav_hit = fav_n = 0
    roi_ret = 0.0
    roi_n = 0
    for race, feats in test:
        ps = model.probs(feats)
        top = max(range(len(ps)), key=lambda i: ps[i])
        e = race["entries"]
        win = next(i for i, x in enumerate(e) if x.get("rank") == 1)
        hit1 += 1 if top == win else 0
        hit3 += 1 if (e[top].get("rank") or 99) <= 3 else 0
        ll += math.log(max(ps[win], 1e-9))
        ll_base += math.log(1.0 / len(ps))
        if all(x.get("odds") for x in e):
            fav = min(range(len(e)), key=lambda i: e[i]["odds"])
            fav_hit += 1 if fav == win else 0
            fav_n += 1
            roi_n += 1
            roi_ret += e[top]["odds"] if top == win else 0.0
    n = len(test)
    avg_field = sum(len(f) for _, f in test) / n
    return {
        "n_train": cut, "n_test": n,
        "hit1": hit1 / n, "hit3": hit3 / n,
        "random_hit1": 1.0 / avg_field,
        "loglik_gain": (ll - ll_base) / n,
        "fav_hit": (fav_hit / fav_n) if fav_n else None,
        "roi": (roi_ret / roi_n) if roi_n else None,
        "roi_n": roi_n,
    }


# ---------------- 조합 확률 (Harville) ----------------

def combos(p, top=6):
    n = len(p)
    tri = {}
    for i in range(n):
        for j in range(n):
            if j == i:
                continue
            pij = p[i] * p[j] / max(1 - p[i], 1e-9)
            for k in range(n):
                if k == i or k == j:
                    continue
                tri[(i, j, k)] = pij * p[k] / max(1 - p[i] - p[j], 1e-9)
    exacta = defaultdict(float)
    show = [0.0] * n
    trio = defaultdict(float)
    wide = defaultdict(float)
    for (i, j, k), v in tri.items():
        exacta[(i, j)] += v
        for h in (i, j, k):
            show[h] += v
        trio[tuple(sorted((i, j, k)))] += v
        for a, b in ((i, j), (i, k), (j, k)):
            wide[tuple(sorted((a, b)))] += v
    if n == 2:  # 2두 경주 예외 처리
        exacta[(0, 1)] = p[0]
        exacta[(1, 0)] = p[1]
        show = [1.0, 1.0]
    quin = defaultdict(float)
    for (i, j), v in exacta.items():
        quin[tuple(sorted((i, j)))] += v

    def best(d):
        return sorted(d.items(), key=lambda kv: -kv[1])[:top]

    return {
        "show": show,
        "quinella": best(quin),
        "exacta": best(exacta),
        "wide": best(wide),
        "trio": best(trio),
        "trifecta": best(tri),
    }


def predict(history_rows, race_info, entry_rows, market_weight=0.5):
    races = group_races(history_rows)
    samples, stats = walk_forward(races)
    model = fit(samples)
    entries = [entry_from_row(r) for r in entry_rows]
    race = build_race(race_info["date"], race_info.get("meet"), race_info.get("race_no"),
                      race_info.get("distance"), race_info.get("track"), entries)
    feats = stats.features(race)
    p_model = model.probs(feats)
    contrib = model.contributions(feats)

    has_odds = all(e.get("odds") for e in entries)
    p_market = None
    if has_odds:
        inv = [1.0 / e["odds"] for e in entries]
        s = sum(inv)
        p_market = [v / s for v in inv]
        lw = max(0.0, min(1.0, market_weight))
        mix = [(pm ** (1 - lw)) * (pk ** lw) for pm, pk in zip(p_model, p_market)]
        s = sum(mix)
        p = [v / s for v in mix]
    else:
        p = p_model

    c = combos(p)
    horses = []
    for i, e in enumerate(entries):
        reasons = sorted(contrib[i].items(), key=lambda kv: -abs(kv[1]))
        horses.append({
            "idx": i, "gate": e["gate"], "horse": e["horse"], "jockey": e["jockey"],
            "trainer": e["trainer"], "odds": e["odds"], "runs": feats[i]["_runs"],
            "p_model": p_model[i], "p_market": p_market[i] if p_market else None,
            "p": p[i], "p_show": c["show"][i],
            "ev": p[i] * e["odds"] if e.get("odds") else None,
            "form": feats[i]["form"],
            "plus": [FEAT_LABEL[k] for k, v in reasons if v > 0.08][:3],
            "minus": [FEAT_LABEL[k] for k, v in reasons if v < -0.08][:3],
        })
    order = sorted(range(len(horses)), key=lambda i: -horses[i]["p"])
    for rank, i in enumerate(order, 1):
        horses[i]["pred_rank"] = rank

    def label(t):
        return [entries[i]["gate"] if entries[i]["gate"] is not None else entries[i]["horse"] for i in t]

    combo_view = {k: [{"sel": label(t), "names": [entries[i]["horse"] for i in t], "p": v}
                      for t, v in c[k]] for k in ("quinella", "exacta", "wide", "trio", "trifecta")}

    known = sum(1 for h in horses if h["runs"] > 0)
    return {
        "race": race, "horses": horses, "order": order, "combos": combo_view,
        "has_odds": has_odds, "market_weight": market_weight,
        "weights": [(FEAT_LABEL[k], w) for k, w in zip(FEAT_KEYS, model.w)],
        "n_train_races": model.n_train, "n_history_races": len(races),
        "known_ratio": known / len(horses) if horses else 0,
        "value_bets": sorted([h for h in horses if h["ev"] and h["ev"] >= 1.1],
                             key=lambda h: -h["ev"]),
        "backtest": backtest(samples),
    }
