"""The one chooser (stage Д5, docs/d5-one-chooser.md): step 1 «Тень», step 2 «один хозяин тела».

Step 2: may_start() is the one rule a deed begun outside the soul's own tick asks before it takes the body (a common
work's step that waited for its inputs — workplan_runtime); a «waited» line says it stayed back.

Step 1, the shadow: every place that starts something for a resident's body writes ONE line into
claudebots/<bot>/brain/why.jsonl — what began, by whom, its layer, and what the layered rule of the design would have
said about it (verdict). The panel's «Почему» tab and a «Проба» run read it to see who overrode whom.

Layers (1 is the highest): беда 1, тело 2, слово 3, обязанности 4, своё 5, руки 6. Only layers 1–2 may break off
what the body is doing; 3–6 wait for the end of the current deed.

Layer 1 of the import graph (claudebot/layers.json): only jsonio. Writing never raises into the caller.
"""
import json
import os
import threading
import time

import jsonio

BEDA, TELO, SLOVO, DUTY, OWN, HANDS = 1, 2, 3, 4, 5, 6
LAYERS = {"беда": BEDA, "тело": TELO, "слово": SLOVO, "обязанности": DUTY, "своё": OWN, "руки": HANDS}
LAYER_NAME = {v: k for k, v in LAYERS.items()}
INTERRUPTING = (BEDA, TELO)         # the layers that may break off the body's current deed

MAX_BYTES = 2 * 1024 * 1024         # the file is moved to .1 when it is over this
MAX_TEXT = 160
_LOCK = threading.Lock()

# source: (layer, why this layer, the source in Russian for the panel)
SOURCES = {
    "lifetree:loot":       (BEDA, "вещи после смерти — жизнь деревни и своя", "вещи после смерти"),
    "lifetree:storm":      (BEDA, "буря", "буря"),
    "lifetree:storm-stay": (BEDA, "буря: переждать", "буря: переждать"),
    "lifetree:night-shelter": (BEDA, "ночь, зверь рядом: к своим", "ночь: к своим"),
    "lifetree:night-stay": (BEDA, "ночь, зверь рядом: переждать", "ночь: переждать"),
    "lifetree:last":       (BEDA, "последний шанс", "последний шанс"),
    "lifetree:hurt":       (BEDA, "ранен", "ранен"),
    "lifetree:starving":   (TELO, "голодает", "голод"),
    "lifetree:eat":        (TELO, "еда", "еда"),
    "lifetree:hungry":     (TELO, "голоден", "голод"),
    "lifetree:give":       (TELO, "накормить голодного соседа", "накормить соседа"),
    "lifetree:sleep":      (TELO, "сон", "сон"),
    "lifetree:resume":     (SLOVO, "вернуть прерванное — своё решение", "вернуть прерванное"),
    "lifetree:occupation": (SLOVO, "занятие, выбранное самим", "занятие"),
    "lifetree:occupation-evening": (SLOVO, "занятие, выбранное самим, ночью", "занятие"),
    "lifetree:elder":     (DUTY, "дело старосты", "дело старосты"),
    "lifetree:share":      (SLOVO, "поделиться — обещанное", "поделиться"),
    "lifetree:hands":      (HANDS, "руки: больше нечего", "руки"),
    "lifetree:other":      (OWN, "узел поставщика дерева", "поставщик дерева"),
    "occupation.deed":     (SLOVO, "следующее дело своего занятия", "дело занятия"),
    "occupation.elder":    (DUTY, "следующее дело занятия, заданного старостой", "дело по просьбе старосты"),
    "parked.resume":       (SLOVO, "возврат отложенной цели", "вернулась отложенная цель"),
    "parked.park":         (SLOVO, "цель отложена, пока горит её работа", "отложена цель"),
    "home_first":          (HANDS, "вернуться домой", "домой"),
    "goals.next_later":    (SLOVO, "пункт «потом»: обещание, план дня", "из «потом»"),
    "goals.start_next":    (SLOVO, "пункт «потом» начат", "из «потом»"),
    "worklayer.give":      (OWN, "нужда деревни по слою работы", "слой работы"),
    "worklayer.elder":     (DUTY, "задача старосты по слою работы", "задача старосты"),
    "workplan_runtime":    (DUTY, "этап общей работы", "этап общей работы"),
    "mechanical_orders":   (DUTY, "механический заказ", "механический заказ"),
    "veinjob":             (SLOVO, "свой идущий план жилы", "план жилы"),
    "levelwork":           (DUTY, "выравнивание земли", "выравнивание земли"),
    "homezone":            (HANDS, "зона прогулки", "зона прогулки"),
    "routine.playbook":    (OWN, "распорядок жителя без души", "распорядок"),
    "commonboard":         (OWN, "доска деревни", "доска деревни"),
    "halfbuilt.tend":      (DUTY, "недострой", "недострой"),
}


# lifetree.IMP's values (kept here by value: this module is of layer 1 and cannot import lifetree)
IMP_LAYER = {10.0: BEDA, 9.98: BEDA, 9.45: BEDA, 9.93: BEDA, 9.46: BEDA, 9.9: BEDA, 9.7: BEDA, 9.95: SLOVO, 9.6: TELO, 9.5: TELO, 9.4: TELO,
             9.0: TELO, 8.5: DUTY, 8.0: TELO, 7.5: SLOVO, 7.0: SLOVO, 5.5: SLOVO, 1.0: HANDS}


def layer_name(layer):
    return LAYER_NAME.get(layer, "?")


def layer_of_importance(imp):
    """The layer of a lifetree node by its importance (lifetree.IMP; a provider's own number goes by its band)."""
    try:
        imp = float(imp)
    except (TypeError, ValueError):
        return OWN
    known = IMP_LAYER.get(imp)
    if known:
        return known
    if imp >= 9.0:
        return TELO                     # a provider's node among the food and the wounds
    return HANDS if imp <= 1.0 else OWN     # (the others: what the village or the resident itself finds worth doing)


def layer_of(source, imp=None):
    """(layer, reason) of a source; a lifetree node unknown by name goes by its importance."""
    got = SOURCES.get(source)
    if got:
        return got[0], got[1]
    if imp is not None:
        return layer_of_importance(imp), "по важности %s" % imp
    return OWN, "источник не в таблице"


def source_ru(source):
    got = SOURCES.get(source)
    return got[2] if got else str(source)


def current_of(rt=None, occ=None, body=None):
    """What the body or the occupation is doing now, from what the caller already holds: {what, layer} or None. The
    occupation (running) is layer 3 (4 when the elder set it); else the routine's job; else the body's task (unknown layer)."""
    try:
        if occ and str(occ.get("status") or "running") == "running" and (occ.get("what") or occ.get("key")):
            what = str(occ.get("what") or "") + (" " + str(occ["arg"]) if occ.get("arg") else "")
            return {"what": what.strip()[:MAX_TEXT], "layer": DUTY if occ.get("by") else SLOVO}
        job = ((getattr(rt, "st", None) or {}).get("job")) if rt is not None else None
        if job:
            return {"what": str(job.get("label") or job.get("key") or "")[:MAX_TEXT], "layer": None}
        task = (body or {}).get("task")
        if task:
            return {"what": str(task)[:MAX_TEXT], "layer": None}
    except Exception:      # noqa: BLE001 — a side look: never fails the caller
        pass
    return None


def _cands(candidates):
    out = []
    for c in list(candidates or [])[:3]:
        try:
            if isinstance(c, dict):
                src, what, layer, w = c.get("source"), c.get("what"), c.get("layer"), c.get("weight")
            else:
                src, what, layer, w = (list(c) + [None] * 4)[:4]
            if layer is None and src:
                layer = layer_of(src)[0]
            out.append({"source": str(src or ""), "what": str(what or "")[:MAX_TEXT], "layer": layer,
                        "weight": round(float(w), 3) if isinstance(w, (int, float)) else None})
        except Exception:      # noqa: BLE001
            continue
    return out


def verdict(layer, current=None, candidates=None, interrupts=False, source=""):
    """The layered rule applied to one decision: «ok», «would-wait» or «would-pick:<other source>»."""
    cur = (current or {}).get("layer") if current else None
    if interrupts and cur is not None and layer is not None:
        if not (layer < cur and layer in INTERRUPTING):
            return "would-wait"         # an equal or lower layer, or one of layers 3–6 (they never break off a deed)
    for c in candidates or ():
        cl = c.get("layer")
        if cl is not None and layer is not None and cl < layer and c.get("source") != source:
            return "would-pick:%s" % c.get("source")
    return "ok"


def occupation_now(data, bot):
    """The resident's running occupation as `current` ({what, layer, started}) from brain/occupation.json, or None."""
    try:
        occ = jsonio.read(os.path.join(data, "claudebots", str(bot), "brain", "occupation.json"), {}, kind=dict)
    except Exception:      # noqa: BLE001
        return None
    cur = current_of(occ=occ)
    if cur:
        cur["started"] = occ.get("started")
    return cur


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def may_start(data, bot, source, layer=None, since=None, current=None):
    """Step 2 «один хозяин тела»: may a new deed of `source` begin now, over what the resident is doing? (ok, current).

    Layers 1–2 (беда, тело) always may. Any other waits for the end of a running occupation — unless it was begun during
    that occupation (`since`, its start time, not before the occupation's own start): then it is a part of it or the
    resident's newer word, not something older pushing in between its deeds."""
    if layer is None:
        layer = layer_of(source)[0]
    if current is None:
        current = occupation_now(data, bot)
    if layer in INTERRUPTING or not current:
        return True, current
    if since is not None and _num(since) >= _num(current.get("started")):
        return True, current
    return False, current


_OWED = {}          # (data, bot) → when a deed last stayed back for the running occupation


def owe(data, bot, now=None):
    """A deed stayed back for the running occupation: the first free look after it is owed to it (owed())."""
    _OWED[(str(data), str(bot))] = time.time() if now is None else now


def owed(data, bot, now=None, within=120):
    """Once (taken off): True when a deed stayed back for the occupation lately. The soul's tick, the occupation over and
    nothing urgent, starts nothing new at this look, so the waiting deed takes the gap at the next one — not a newer
    occupation over it again and again (the review of step 2: a soul that takes occupations back to back)."""
    t = _OWED.pop((str(data), str(bot)), None)
    return t is not None and (time.time() if now is None else now) - t < within


_WAITED = {}        # (data, bot, source) → what it last waited behind: one line per wait, not one per look


def waited(data, bot, source, what, current):
    """One line «waited» into why.jsonl when a deed of `source` stays back for the running occupation (only on change)."""
    key = (str(data), str(bot), str(source))
    mark = (str(what), str((current or {}).get("what")), (current or {}).get("started"))
    if _WAITED.get(key) == mark:
        return
    _WAITED[key] = mark
    note(data, bot, source, what, current=current, decided="waited")


def path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "why.jsonl")


def _rotate(p):
    try:
        if os.path.getsize(p) > MAX_BYTES:
            os.replace(p, p + ".1")
    except OSError:
        pass


def note(data, bot, source, what, layer=None, candidates=None, interrupts=None, current=None, decided=None):
    """One line into why.jsonl. Never raises. interrupts: True when this broke off or overrode what `current` was doing.
    decided: a verdict the rule already enforced (step 2 on: «waited» — the deed stayed back), written as it is."""
    try:
        if layer is None:
            layer = layer_of(source)[0]
        cands = _cands(candidates)
        row = {"at": round(time.time(), 1), "source": str(source), "what": str(what or "")[:MAX_TEXT], "layer": layer,
               "candidates": cands, "current": current,
               "verdict": decided or verdict(layer, current, cands, bool(interrupts), str(source))}
        p = path(data, bot)
        with _LOCK:
            _rotate(p)
            jsonio.append_line(p, row)
    except Exception:      # noqa: BLE001 — a full disk, a bad path: the decision goes on unobserved
        pass


def recent(data, bot, n=50):
    """The last n lines, oldest first (a list of dicts)."""
    try:
        return jsonio.tail(path(data, bot), n=n, kind=dict)
    except Exception:      # noqa: BLE001
        return []


def summary(data, bot, hours=2):
    """Counts of the last `hours` by source, by layer and by verdict, and the top «would» pairs (chosen → what the rule
    would take / what it waited for)."""
    since = time.time() - float(hours) * 3600
    rows = [r for r in recent(data, bot, 400) if float(r.get("at") or 0) >= since]
    by_source, by_layer, by_verdict, pairs = {}, {}, {}, {}
    for r in rows:
        s, l, v = str(r.get("source")), layer_name(r.get("layer")), str(r.get("verdict"))
        by_source[s] = by_source.get(s, 0) + 1
        by_layer[l] = by_layer.get(l, 0) + 1
        by_verdict[v] = by_verdict.get(v, 0) + 1
        if v.startswith("would-") or v == "waited":
            other = v.split(":", 1)[1] if ":" in v else str((r.get("current") or {}).get("what") or "")[:40]
            key = (s, v.split(":", 1)[0], other)
            pairs[key] = pairs.get(key, 0) + 1
    top = sorted(pairs.items(), key=lambda kv: -kv[1])[:5]
    return {"hours": hours, "total": len(rows), "bySource": by_source, "byLayer": by_layer, "byVerdict": by_verdict,
            "top": [{"source": k[0], "kind": k[1], "other": k[2], "n": n} for k, n in top]}
