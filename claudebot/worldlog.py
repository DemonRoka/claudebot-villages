"""The world log of the mod (claudebots/worldlog.jsonl, StoreJournal.cs; docs/storage-journal.md): one line per deed at a
village's stores and blocks — who, what, where, when.

  kind=store        a visit to a store: actor player (who, uid; open: a window was opened; member: a player of the village),
                    bot (one of our residents: who, bot, own), spoil / transition (by itself), auto (no player, no resident:
                    a hopper, another mod, the admin); took/put: [{code, n}] summed over the visit; store: chest, pile, rack…
  kind=broke_store  a player broke a store: held — what lay in it (it fell out)
  kind=broke/placed a player's blocks in a village within 10 s: codes {code: n}, n, at: the first positions
  every line: t, pos [x, y, z], place ("village-<id>" | "base"), placeName, village (id), seen_by (witnesses' bot ids)

What a resident may know (docs/world-events-catalog.md §1.4, «кражу знает только видевший»; the user's scheme 21.11,
docs/witnesses.md): a store's changes only of the stores it opened itself after the change (storelook.looks: its own
last look there) — then what changed, residents by name, rot; a deed it saw from outside (seen_by, glimpsed_by) only as
«копался», without what; its own deeds always. A player's name only when it is among the deed's seen_by (Witness.cs:
those who saw the player himself within 12 m; others: «кто-то»). The admin (panel) sees all.
"""
import json
import jsonio
import os
import time

FILE = "worldlog.jsonl"
KIND_RU = {"chest": "сундук", "storagevessel": "кувшин", "crate": "ящик", "stationarybasket": "корзина", "trunk": "сундук",
           "labeledchest": "сундук", "pile": "куча", "wall": "у стены", "rack": "стойка", "moldrack": "стойка для форм",
           "shelf": "полка", "display": "витрина", "barrel": "бочка", "basket": "корзина"}


def path(data):
    return os.path.join(str(data), "claudebots", FILE)


def read(data, since=None, kinds=None):
    """All lines of the log (the rotated part first), oldest first; since: unix time; kinds: a set of kind."""
    out = []
    p = path(data)
    for name in (p + ".old", p):
        try:
            with open(name, encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if since is not None and float(e.get("t") or 0) < since:
                        continue
                    if kinds and e.get("kind") not in kinds:
                        continue
                    out.append(e)
        except OSError:
            continue
    return out


def place_key(data, bot):
    """The place a resident lives in, as the log names it: "village-<id>" or "base"."""
    try:
        import village
        vid = village.place_of(village.load(data), bot)
    except Exception:      # noqa: BLE001
        return None
    return "base" if vid is None else "village-%s" % vid


def _name(code):
    try:
        import scene
        return scene.ru_name(code, "item") or str(code)
    except Exception:      # noqa: BLE001
        return str(code)


def _things(lst):
    return ", ".join("%s ×%s" % (_name(d.get("code")), d.get("n")) for d in (lst or [])[:8]) + ("…" if len(lst or []) > 8 else "")


def _where(e):
    p = e.get("pos") or []
    kind = KIND_RU.get(str(e.get("store") or (e.get("block") or "").split("-")[0]), e.get("store") or "хранилище")
    return "%s %s" % (kind, " ".join(str(v) for v in p))


def _when(t, now=None):
    now = now or time.time()
    ago = max(0, now - float(t or 0))
    hm = time.strftime("%H:%M", time.localtime(float(t or 0)))
    if ago < 90:
        return "%s (только что)" % hm
    if ago < 3600:
        return "%s (%d мин назад)" % (hm, ago // 60)
    return "%s (%d ч назад)" % (hm, ago // 3600)


def _seen(e, viewer):
    return viewer in (e.get("seen_by") or []) or viewer in (e.get("glimpsed_by") or [])


def _opened_after(e, viewer, looks):
    """Whether the viewer opened this store itself after the line (its last look there is later)."""
    if viewer is None:
        return True
    if e.get("actor") == "bot" and e.get("bot") == viewer:
        return True                         # its own deed
    try:
        import storelook
        look = (looks or {}).get(storelook.key_of(e.get("pos")))
    except Exception:      # noqa: BLE001
        look = None
    if look and look.get("lived"):
        return False                        # remembered from living there (Census.cs LivedOnce): no opening of its own
    return bool(look) and float(look.get("t") or 0) >= float(e.get("from") or e.get("t") or 0)      # (the deed's start: the line comes 4–20 s later)


def known_who(e, viewer=None):
    """Who did it, as the viewer may know: a resident by name; a player by name for the admin (viewer None) or a witness;
    otherwise «кто-то»; rot — «само сгнило»."""
    actor = e.get("actor")
    if actor == "bot":
        return e.get("who") or "житель"
    if actor == "spoil":
        return "само сгнило"
    if actor == "transition":
        return "само изменилось"
    if actor == "auto":
        return "само (не житель и не игрок: воронка, желоб или со стороны)"
    if viewer is None or viewer in (e.get("seen_by") or []):
        return (e.get("who") or "игрок") + (" (из деревни)" if e.get("member") else "")
    if viewer in (e.get("glimpsed_by") or []):
        return "кто-то (ты видел(а), но не разглядел(а), кто)"
    return "кто-то (не из жителей)"


def visible(e, viewer=None, looks=None):
    """Whether the viewer (a resident's bot id; None — the admin) can know of this line at all: it opened the store after
    it (or it is its own deed), or it saw the deed from outside; a look into a chest that changed nothing leaves no trace
    but for the one who saw it."""
    if viewer is None:
        return True
    if e.get("kind") == "store" and not e.get("took") and not e.get("put"):
        return _seen(e, viewer)
    return _opened_after(e, viewer, looks) or _seen(e, viewer)


def words(e, viewer=None, now=None, looks=None):
    """One line of the log in words (looks: the viewer's own looks into stores — what it may know of the contents)."""
    who, when = known_who(e, viewer), _when(e.get("t"), now)
    kind = e.get("kind")
    if kind in ("store", "broke_store") and viewer is not None and not _opened_after(e, viewer, looks):
        # seen from outside only: who was at it, not what
        if kind == "broke_store":
            return "%s %s сломан — %s" % (when, _where(e), who)
        return "%s %s — %s: копался(лась); что взято или положено, со стороны не видно (загляни сам(а))" % (
            when, _where(e), who)
    if kind == "store":
        parts = []
        if e.get("took"):
            parts.append(("взято: " if e.get("actor") not in ("spoil", "transition") else "было: ") + _things(e["took"]))
        if e.get("put"):
            parts.append(("положено: " if e.get("actor") not in ("spoil", "transition") else "стало: ") + _things(e["put"]))
        if not parts:
            parts.append("заглядывал(а), ничего не взято")
        return "%s %s — %s: %s" % (when, _where(e), who, "; ".join(parts))
    if kind == "broke_store":
        return "%s %s сломан — %s; высыпалось: %s" % (when, _where(e), who, _things(e.get("held")) or "ничего")
    if kind in ("broke", "placed"):
        codes = e.get("codes") or {}
        what = ", ".join("%s ×%s" % (_name(c), n) for c, n in list(codes.items())[:6])
        verb = "сломано" if kind == "broke" else "поставлено"
        at = " ".join(str(v) for v in (e.get("pos") or []))
        return "%s у %s %s: %s — %s" % (when, at, verb, what, who)
    return "%s %s" % (when, json.dumps(e, ensure_ascii=False)[:200])


def store_lines(data, bot=None, what=None, hours=24.0, place=None, pos=None, limit=30, viewer="bot", stats=None):
    """What changed at the stores of a place in the last hours, newest first, in words. bot: whose place (and the viewer,
    unless viewer=None: the admin); what: a word or a code the things must match; pos: one store [x, y, z]."""
    if place is None and bot is not None:
        place = place_key(data, bot)
        if place is None:
            return []                   # its place unknown: nothing rather than other villages' stores
    if viewer == "bot" and bot is None:
        viewer = "nobody"               # (no bot: not the admin's view by mistake — names hidden)
    view = bot if viewer == "bot" else viewer
    my_looks = None
    if isinstance(view, int):
        import storelook
        my_looks = storelook.looks(data, view)
    since = time.time() - float(hours) * 3600
    rows = []
    hidden = 0
    for e in read(data, since=since, kinds={"store", "broke_store"}):
        if place and e.get("place") != place:
            continue
        if pos and list(e.get("pos") or []) != list(pos):
            continue
        if not visible(e, view, my_looks):
            if e.get("took") or e.get("put") or e.get("held"):
                hidden += 1
            continue
        if what and (not _matches(e, what) or not _opened_after(e, view, my_looks)):
            continue                        # (what was taken it may match only where it has looked)
        rows.append(e)
    rows.reverse()
    now = time.time()
    out = [words(e, view, now, my_looks) for e in rows[:limit]]
    if stats is not None:
        stats["hidden"] = hidden
    return out


def _matches(e, what):
    w = str(what).strip().lower()
    for d in (e.get("took") or []) + (e.get("put") or []) + (e.get("held") or []):
        code = str(d.get("code") or "").lower()
        if w in code or w in _name(code).lower():
            return True
    return False


def answer(data, bot, args):
    """The resident's «склады журнал [что] [часов=N]»."""
    hours, what = 24.0, []
    for a in args:
        a = str(a)
        if a.endswith("ч") and a[:-1].replace(".", "", 1).isdigit():
            hours = float(a[:-1])
        elif a.replace(".", "", 1).isdigit():
            hours = float(a)
        elif a.lower() not in ("журнал", "кто", "брал", "что", "изменилось", "изменения", "брали"):
            what.append(a)
    stats = {}
    lines = store_lines(data, bot, " ".join(what) or None, hours, stats=stats)
    head = "Что менялось на складах твоего места за %s ч%s — из того, что ты знаешь сам(а) (новые сверху):" % (
        ("%g" % hours), (" — " + " ".join(what)) if what else "")
    away = ("\nЕщё что-то менялось там, куда ты с тех пор не заглядывал(а): что там, узнаешь, только открыв сам(а)."
            if stats.get("hidden") else "")
    if not lines:
        return head + "\n  ничего не знаешь" + ("" if not what else " (с этой вещью)") + away
    return head + "\n" + "\n".join("  " + x for x in lines) + away + (
        "\nСодержимое видно только у тех хранилищ, что ты открывал(а) после; имя игрока — только если ты видел(а) его "
        "сам(а); «кто-то» — не видели, кто.")


def panel(data, place=None, hours=24.0, kinds=None, limit=300):
    """For the admin panel: the log's lines (newest first) with words, every name shown. place: "village-<id>" | "base"."""
    since = time.time() - float(hours) * 3600
    now = time.time()
    out = []
    for e in reversed(read(data, since=since, kinds=kinds)):
        if place and e.get("place") != place:
            continue
        out.append(dict(e, text=words(e, None, now)))
        if len(out) >= limit:
            break
    return out


def recent(data):
    """What just changed at the stores (stores.json «recent», kept by the mod ~10 min): [{t, pos, block, actor, who, code, n}]."""
    return jsonio.read(os.path.join(str(data), "claudebots", "stores.json"), {}, kind=dict, encoding="utf-8-sig").get("recent") or []
