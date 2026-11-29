"""Small architecture memory: retrieve techniques, retain explicit human feedback.

This supplies context to the existing model; it never changes model weights, copies
schematics, treats a heuristic as taste, or performs additional model calls.
"""
import hashlib
import json
from pathlib import Path
import re
import time

import jsonio

LIBRARY = Path(__file__).resolve().parent / "architecture" / "techniques.json"
GROUPS = ("massing", "material", "street", "use", "detail", "terrain")
TAG_WORDS = {
    "home": r"дом|жиль|хижин|изб|пекар|home|house|bakery",
    "work": r"мастер|кузн|гончар|пекар|ремес|work|smith|bakery",
    "storage": r"склад|амбар|дров|хран|store|barn|wood",
    "public": r"общ|собран|трактир|ратуш|hall|\binn\b|public",
    "yard": r"двор|сад|огород|навес|yard|garden|shed",
    "compact": r"малень|небольш|скром|компакт|small|compact",
    "slope": r"склон|перепад|холм|террас|slope|hill",
    "street": r"улиц|площад|дорог|street|square|road",
}


def library():
    d = json.loads(LIBRARY.read_text(encoding="utf-8"))
    if not isinstance(d.get("cards"), list):
        raise ValueError("architecture library: cards must be a list")
    return d


def select(text, seed="", mode="resident", limit=10, recent=()):
    """Deterministic variety, relevance and coverage; unsupported methods stay out."""
    lib = library()
    tags = {tag for tag, rx in TAG_WORDS.items() if re.search(rx, text, re.I)}
    seen = set(recent)
    candidates = [c for c in lib["cards"] if mode in c.get("modes", [])]
    def score(c):
        tie = int(hashlib.sha256((str(seed) + c["id"]).encode()).hexdigest()[:8], 16) / 0xffffffff
        return 3 * len(tags.intersection(c.get("tags", []))) - (1.5 if c["id"] in seen else 0) + tie
    candidates.sort(key=score, reverse=True)
    limit = max(0, min(int(limit), 16))
    chosen = []
    for group in GROUPS:
        if len(chosen) >= limit:
            break
        # Terrain advice belongs in a terrain case, not in every small flat hut.
        if group == "terrain" and "slope" not in tags:
            continue
        card = next((c for c in candidates if c["group"] == group), None)
        if card:
            chosen.append(card)
    for card in candidates:
        if len(chosen) >= limit:
            break
        if card not in chosen and (card["group"] != "terrain" or "slope" in tags):
            chosen.append(card)
    return {"version": lib["version"], "mode": mode, "tags": sorted(tags), "cards": chosen}


def memory(folder, limit=5):
    """One current evaluation per plan. Read a bounded tail of the human journal."""
    path = Path(folder) / "feedback.jsonl"
    if not path.exists():
        return []
    latest = {}
    for row in jsonio.tail(path, size=128 * 1024, kind=dict):
        try:
            if row.get("plan") and row.get("rating") in (-1, 0, 1):
                latest.pop(row["plan"], None)
                latest[row["plan"]] = row
        except (ValueError, TypeError, AttributeError):
            continue
    return list(latest.values())[-limit:]


def feedback(folder, plan, rating, note=""):
    if isinstance(rating, bool) or rating not in (-1, 0, 1):
        raise ValueError("оценка: −1, 0 или 1")
    if not re.fullmatch(r"[\w-]{1,120}", str(plan)):
        raise ValueError("неверное имя чертежа")
    path = Path(folder) / "plans" / (plan + ".json")
    d = json.loads(path.read_text(encoding="utf-8"))
    row = {"t": round(time.time()), "plan": plan, "title": str(d.get("title") or plan)[:100],
           "rating": rating, "note": str(note).strip()[:600],
           "signature": signature(d.get("designSpec") or d)}
    jsonio.append_line(Path(folder) / "feedback.jsonl", row)
    return row


def case(text, seed, folder, recent=()):
    pack = select(text, seed, recent=recent)
    lines = ["# Архитектурные приёмы (%s)" % pack["version"],
        "Это варианты решений, не готовый проект. Выбери 2–5 уместных приёмов; остальные можно отклонить.",
        "Сперва назначение, пропорции и вход; затем конструкция; затем несколько деталей. Больше корпусов не означает красивее.",
        "Режим resident: только поддерживаемые массы, детали и балки. Чизелинг, террасы, погреб, мансарда и посадки пока не исполняются жителями; не обещай их в чертеже."]
    for c in pack["cards"]:
        lines.append("%s — %s. %s Неудачно: %s" % (c["id"], c["title"], c["action"], c["avoid"]))
    rows = memory(folder)
    if rows:
        lines += ["# Оценки админа этой деревни",
                  "Это предпочтения по конкретным композициям, а не запрет/похвала каждому использованному приёму."]
        for r in rows:
            lines.append("%s: %s; %s; форма %s" % (r["title"], {-1: "не нравится", 0: "нейтрально", 1: "нравится"}[r["rating"]],
                r.get("note") or "без пояснения", json.dumps(r.get("signature"), ensure_ascii=False)))
    return "\n".join(lines), {"version": pack["version"], "mode": pack["mode"], "tags": pack["tags"],
                            "ids": [c["id"] for c in pack["cards"]], "feedbackPlans": [r["plan"] for r in rows]}


def signature(spec):
    """Position/palette-independent form, suitable for a warning, not a beauty score."""
    masses = spec.get("masses") or []
    result = []
    for m in masses[:4]:
        size = m.get("size") or []
        if not size and len(m.get("box") or []) == 4:
            b = m["box"]
            size = [b[2] - b[0] + 1, b[3] - b[1] + 1]
        result.append([m.get("kind"), list(size[:2]), m.get("height", 3),
                       m.get("roof_shape") or m.get("shape") or "gable", m.get("ridge") or "x",
                       m.get("storeys", 1), m.get("jetty") or "none", m.get("porch") or "no",
                       list(m.get("at") or [0, 0])])
    return result


def review(spec, neighbours=()):
    """Explain a few checkable composition issues; never reject a safe plan for taste."""
    warnings = []
    sig = signature(spec)
    if sig and any(sig == signature(n.get("designSpec") or n) for n in neighbours):
        warnings.append({"code": "repeated_form", "msg": "Повторяется композиция соседнего чертежа. Рассмотри другой силуэт, ориентацию конька или входной узел; сохрани палитру."})
    for m in spec.get("masses") or []:
        if m.get("kind") in ("house", "longhouse", "workshop", "storehouse") and max(m.get("size") or [0]) >= 11 and m.get("windows") == "none":
            warnings.append({"code": "blank_facade", "msg": "Длинный закрытый корпус без окон. Проверь дневной свет и членение фасада; для специального тёмного помещения объясни назначение в design.exceptions."})
            break
    exceptions = (spec.get("design") or {}).get("exceptions")
    if isinstance(exceptions, str) and exceptions.strip():
        # A justified exception is visible, not automatically forced into a house style.
        for w in warnings:
            w["exception"] = exceptions[:400]
    return warnings
