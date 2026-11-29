"""What a resident's notices put into its own memory (soulmem): the household's and the store looks'. They lived in
household.py and storelook.py (layer 1 «foundation»), which sit below the soul's memory."""
import household
import soulmem
import storelook


def household_event(data, bot, e):
    """A household notice of this resident's own events: what is worth keeping into its memory. Returns the memory or None."""
    text = household.memory_text(e)
    if not text:
        return None
    what = e.get("what")
    key = (what, e.get("state")) if what == "stock" else (what, None)
    p = e.get("pos") if isinstance(e.get("pos"), list) and len(e.get("pos")) == 3 else None
    m, _ = soulmem.remember(data, bot, text, importance=household.IMPORTANCE.get(key, 2), pos=p, kind="event")
    return m


def store_look(data, bot, e):
    """A store look storelook.explain has explained: what is unexplained or seen of a stranger is kept in its memory."""
    if e.get("mystery") or (e.get("links") and e.get("less")):
        try:
            soulmem.remember(data, bot, "Заметил(а): " + storelook.words(e), importance=storelook.MEM_IMPORTANCE,
                             pos=list(e.get("pos") or []) or None, kind="event")
        except Exception:      # noqa: BLE001
            pass
    return e
