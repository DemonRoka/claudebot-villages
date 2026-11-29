"""«запасы» — everything the village owns, in one list (14.11: «склады деревни — по запросу, тоже списком всего, что
принадлежит деревне: лежит на земле, стоит у стены (инструменты), висит на стойках для инструментов, и всё по складам —
большой список с кратким указанием где»). From the mod's census of the place (stocks.census: chests, crates, baskets,
vessels, piles on the ground «pile», things leaning on a wall «wall», tool racks «rack», mold racks, the cellar marked) —
no new reads of the world — and the woodpiles and log stacks the village laid.

    lines(data, bot, what=None, ctx=None)   [line]: a header, then one line per kind of thing grouped as the turn's store line
                                            groups them, «код ×всего: место ×сколько, …»; with `what` (a word or a code) only
                                            what matches, and the bags of the place's residents too
"""
import math

import stocks

MAX_PLACES = 4              # places named for one thing, then «…ещё N»
MAX_CHARS = 7000            # the whole list cut here (with a way to narrow it)
WHERE_RU = {"pile": "куча на земле", "wall": "у стены", "rack": "на стойке", "moldrack": "стойка форм"}
ORDER = ["инструменты", "металл и уголь", "глина и посуда", "еда", "дерево", "стройка", "трава и рогоз", "камень", "прочее",
         "мусор"]


def _where(s, cellar):
    """(the kind's word, «x y z» with the cellar marked) of a place."""
    kind = s.get("kind")
    word = WHERE_RU.get(kind) or stocks.KIND_RU.get(kind, kind)
    return word, "%d %d %d%s" % (s["pos"][0], s["pos"][1], s["pos"][2], " (погреб)" if cellar else "")


def _shown(where):
    """«корзина 47828 111 61005 ×48, 47828 111 61006 ×32, …ещё 2 (всего 40); куча на земле …»: the places of a thing by kind of
    place, the fullest first, MAX_PLACES for each kind."""
    by = {}
    for n, (word, at) in where:
        by.setdefault(word, []).append((n, at))
    out = []
    for word, rows in sorted(by.items(), key=lambda kv: -sum(n for n, _a in kv[1])):
        rows.sort(key=lambda r: (-r[0], r[1]))
        part = "%s %s" % (word, ", ".join("%s ×%d" % (at, n) for n, at in rows[:MAX_PLACES]))
        if len(rows) > MAX_PLACES:
            part += ", …ещё %d (всего %d)" % (len(rows) - MAX_PLACES, sum(n for n, _a in rows[MAX_PLACES:]))
        out.append(part)
    return "; ".join(out)


def _places(area, data):
    """[(store, cellar?)] of the place, the charcoal pits' and kilns' fuel left out (as the other store lists do)."""
    skip = stocks.reserved(data)
    metas = stocks.cellars(data)
    out = []
    for s in (area or {}).get("stores") or []:
        if not s.get("pos") or tuple(int(v) for v in s["pos"][:3]) in skip or str(s.get("block") or "").startswith("pitkiln") \
                or s.get("pit"):
            continue
        out.append((s, stocks.cellar_of(s["pos"], metas=metas) is not None))
    return out


def lines(data, bot, what=None, ctx=None, near=None, view=None):
    key = stocks.area_key(data, bot)
    a = stocks.area(data, key) if view is None else stocks.area(data, key, view)
    if not a:
        return ["запасы: перепись ещё не видела твоё место (%s) — склады обновить" % key]
    w = stocks.normalize(what) if what else None
    places = _places(a, data)
    if near:
        places.sort(key=lambda sc: math.dist([near[0], near[-1]], [sc[0]["pos"][0], sc[0]["pos"][-1]]))
    # code -> [total, [(n, where)]]
    things = {}
    kinds = {"склад": 0, "pile": 0, "wall": 0, "rack": 0, "moldrack": 0}
    for s, cellar in places:
        k = s.get("kind")
        kinds["склад" if k not in kinds else k] += 1
        for code, n in (s.get("items") or {}).items():
            code = stocks.short(code)
            if w and not stocks.matches(code, w):
                continue
            row = things.setdefault(code, [0, []])
            row[0] += int(n or 0)
            row[1].append((int(n or 0), _where(s, cellar)))
    head = "Запасы места «%s» (перепись %s%s): %d видов%s; хранилищ %d, куч на земле %d, у стены %d, на стойках %d" % (
        a.get("name") or key, stocks.ago(a.get("t")), ", часть — по прошлому осмотру" if a.get("missing") else "", len(things),
        " по «%s»" % what if what else "", kinds["склад"] + kinds["moldrack"], kinds["pile"], kinds["wall"], kinds["rack"])
    unseen = 0
    if view is not None:
        import storeknow
        _closed, unseen, oldest = storeknow.counts(a)
        head = ("Запасы места «%s» — что знаешь сам(а): %d видов%s; хранилищ %d%s%s, куч на земле %d, у стены %d, "
                "на стойках %d" % (a.get("name") or key, len(things), " по «%s»" % what if what else "",
                                   kinds["склад"] + kinds["moldrack"],
                                   " (внутрь %d не смотрел(а))" % unseen if unseen else "",
                                   ", самое давнее видел(а) %s" % storeknow.ago(oldest) if oldest else "",
                                   kinds["pile"], kinds["wall"], kinds["rack"]))
    out = [head]
    groups = {}
    for code, (total, where) in things.items():
        groups.setdefault(stocks.group_of(code), []).append((total, code, where))
    for g in ORDER:
        rows = sorted(groups.get(g) or [], reverse=True)
        if not rows:
            continue
        out.append("— %s:" % g)
        for total, code, where in rows:
            out.append("  %s ×%d — %s" % (code, total, _shown(where)))
    if not things:
        if view is not None:
            out.append("%s: %s" % (what or "ничего", storeknow.absent(a)))
        else:
            out.append("%s: на складах, кучах, стенах и стойках места нет" % (what or "ничего"))
    # the woodpiles and the log stacks the village laid (they are piles on the ground in the census too: where they stand)
    if ctx is not None and not w:
        try:
            import woodpile
            import woodstack
            for x in (woodpile.line(ctx), woodstack.line(ctx)):
                if x:
                    out.append("— " + x)
        except Exception:      # noqa: BLE001
            pass
    if w:
        try:
            have = [r for r in stocks.where(w, near, data, kinds=("bot",)) if stocks._place_label(data, r) == _place_label_of(data, bot)]
        except Exception:      # noqa: BLE001
            have = []
        if have:
            out.append("— в сумках жителей места: " + "; ".join("%s ×%d" % (r["who"], r["n"]) for r in have[:8]))
    text = "\n".join(out)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS].rsplit("\n", 1)[0] + "\n…список длинный — сузь: запасы <что>"
    return text.split("\n")


def _place_label_of(data, bot):
    return stocks._place_label(data, {"kind": "bot", "bot": int(bot)})
