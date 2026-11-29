"""What a resident witnessed, into its own memory (21.11, docs/witnesses.md; the user's rule: a theft is known only to
whoever saw it, a death only to its witnesses).

The mod (Witness.cs) tells each resident who saw or heard a neighbour's death, a player's blow at a neighbour or a
player's deed at a store a notice {"type": "notice", "witness": death|hit|store, "seen": …} in its own events.jsonl —
soul or not. Here such a notice becomes a memory of its own (soulmem.remember, source «сам», kind «event»), so it is
there when the talk or the day touches it, after a restart too, and the resident may tell others (they hear it as
hearsay, with its name as the source). What is not remembered: a single knock that may be an accident, a fight only heard.
A store seen from outside is only «<игрок> копался в сундуке» (no contents, importance 2): the shortage itself it finds
when it opens the store (storelook.py), and that memory may link to this one.
No shared store of events: each resident's own memory only.
"""
import re

IMPORTANCE = {"death": 4, "store": 2, "broke_store": 3, "hit": 3}     # a store: only «rummaged there», a background memory
HEARD_DEATH = 2


def memory_text(e):
    """The memory's words for a witness notice, or None when it is nothing to keep."""
    if (e or {}).get("type") != "notice" or not e.get("witness"):
        return None
    what = e.get("what")
    if what == "hit" and (not e.get("seen") or not e.get("repeated")):
        return None                         # a single knock, or a fight only heard: the moment, not a memory
    import scene
    words = scene._notice_words(e)
    if not words:
        return None
    words = re.sub(r"^Ты видел\(а\)", "Видел(а)", words)
    if not e.get("seen"):
        return "Слышал(а): " + words
    if not words.startswith("Видел"):
        words = "Видел(а) своими глазами: " + words
    return words


def importance(e):
    if not e.get("seen"):
        return HEARD_DEATH
    if e.get("unseen"):
        return 1                            # someone at the store, not who
    return IMPORTANCE.get(str(e.get("what") or ""), 3)


def on_event(data, bot, e):
    """A witness notice of this resident's own events: written into its memory. Returns the memory or None."""
    text = memory_text(e)
    if not text:
        return None
    import soulmem
    p = e.get("pos") if isinstance(e.get("pos"), list) and len(e.get("pos")) == 3 else None
    m, _ = soulmem.remember(data, bot, text, importance=importance(e), pos=p, kind="event")
    return m
