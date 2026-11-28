"""경마 예측 서비스 (Flask Blueprint, /racing)."""
import json
from collections import Counter
from datetime import date

from flask import Blueprint, Response, redirect, render_template, request, url_for, flash

from . import storage
from .model import predict
from .sample import generate

bp = Blueprint("racing", __name__, url_prefix="/racing")

ENTRY_HEADER = "마번,마명,기수,조교사,부담중량,마체중,단승배당"


def _summary(rows):
    races = {(r["date"], r["meet"], r["race_no"]) for r in rows}
    dates = sorted({r["date"] for r in rows})
    return {
        "rows": len(rows), "races": len(races),
        "horses": len({r["horse"] for r in rows}),
        "first": dates[0] if dates else None, "last": dates[-1] if dates else None,
        "meets": Counter(r["meet"] for r in rows).most_common(),
    }


@bp.route("/")
def index():
    rows = storage.load_results()
    return render_template("racing/index.html", s=_summary(rows), today=date.today().isoformat(),
                           entry_header=ENTRY_HEADER)


@bp.route("/upload", methods=["POST"])
def upload():
    text = ""
    f = request.files.get("file")
    if f and f.filename:
        raw = f.read()
        for enc in ("utf-8-sig", "cp949"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    if not text:
        text = request.form.get("text", "")
    rows, errors = storage.parse_csv_text(text)
    if rows:
        added, updated = storage.append_results(rows)
        flash(f"저장 완료: 새로 {added}건, 갱신 {updated}건", "ok")
    for e in errors[:10]:
        flash(e, "err")
    if len(errors) > 10:
        flash(f"... 외 {len(errors) - 10}건 오류", "err")
    return redirect(url_for("racing.index"))


@bp.route("/sample", methods=["POST"])
def sample():
    added, _ = storage.append_results(generate())
    flash(f"체험용 가상 데이터 {added}건을 넣었습니다. (실제 경주 기록이 아닙니다)", "ok")
    return redirect(url_for("racing.index"))


@bp.route("/clear", methods=["POST"])
def clear():
    storage.clear_results()
    flash("저장된 과거 결과를 모두 삭제했습니다.", "ok")
    return redirect(url_for("racing.index"))


@bp.route("/download")
def download():
    return Response(storage.results_csv_text().encode("utf-8-sig"), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=racing_results.csv"})


def _read_entries(text, race_info):
    text = text.strip()
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return [], ["출전마 정보를 입력하세요."]
    delim = "\t" if lines[0].count("\t") > lines[0].count(",") else ","
    if not any(h in lines[0] for h in ("마명", "horse")):
        lines = [ENTRY_HEADER.replace(",", delim)] + lines
    lines = [lines[0] + delim + "날짜" + delim + "경주번호" + delim + "순위"] + \
            [l + delim + race_info["date"] + delim + str(race_info["race_no"]) + delim + "0" for l in lines[1:]]
    rows, errors = storage.parse_csv_text("\n".join(lines))
    for r in rows:
        r["rank"] = ""
    return rows, errors


@bp.route("/predict", methods=["POST"])
def do_predict():
    race_info = {
        "date": storage.normalize_date(request.form.get("date") or date.today().isoformat()),
        "meet": request.form.get("meet", "").strip() or "기본",
        "race_no": request.form.get("race_no", "1").strip() or "1",
        "distance": request.form.get("distance", "").strip(),
        "track": request.form.get("track", "").strip(),
    }
    entries_text = request.form.get("entries", "")
    try:
        mw = float(request.form.get("market_weight", "50")) / 100
    except ValueError:
        mw = 0.5
    entries, errors = _read_entries(entries_text, race_info)
    if len(entries) < 2:
        for e in errors or ["출전마가 2두 이상 필요합니다."]:
            flash(e, "err")
        return redirect(url_for("racing.index"))
    history = [r for r in storage.load_results()
               if r["date"] < race_info["date"]]  # 경주일 이전 기록만 사용
    result = predict(history, race_info, entries, market_weight=mw)
    return render_template("racing/result.html", r=result, info=race_info,
                           entries_json=json.dumps(entries, ensure_ascii=False),
                           entries_text=entries_text, warnings=errors)


@bp.route("/record", methods=["POST"])
def record():
    """경주 종료 후 실제 착순을 입력해 과거 결과에 추가."""
    entries = json.loads(request.form["entries_json"])
    info = json.loads(request.form["info_json"])
    order = [x.strip() for x in request.form.get("order", "").replace(" ", ",").split(",") if x.strip()]
    key = {}
    for e in entries:
        if e.get("gate"):
            key[e["gate"]] = e
        key[e["horse"]] = e
    rows, missing = [], []
    for rank, sel in enumerate(order, 1):
        e = key.get(sel)
        if not e:
            missing.append(sel)
            continue
        r = dict(e)
        r.update({"date": info["date"], "meet": info["meet"], "race_no": str(info["race_no"]),
                  "distance": info["distance"], "track": info["track"], "rank": str(rank)})
        rows.append(storage.clean_row(r))
    if missing:
        flash(f"출전표에 없는 마번/마명: {', '.join(missing)}", "err")
    if rows:
        added, updated = storage.append_results(rows)
        flash(f"경주 결과 저장: {len(rows)}두 (새로 {added}, 갱신 {updated}). 다음 예측부터 반영됩니다.", "ok")
    return redirect(url_for("racing.index"))
