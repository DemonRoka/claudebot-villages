"""Whose errand it is: a goal or an errand «от=<игрок>» is taken only from a player who spoke to THIS resident.

24.11 «Проба»: the elder said in the general chat «Ульяна пока ждешь иди в кузню … скуешь … наконечников стрел» and a neighbour
(11 m away, whose name was not in the line, marked «не тебе») answered «понял», took `хочу … от=<игрок>` and `дело цель … от=<игрок>`,
and only a minute later saw it was Ульяна's. The mark in the turn is a hint; this is the hard rule behind it, for every handle that
writes down a player's errand (`хочу`, `занятие`, `дело цель`):

  - brains.Brain._note_heard writes what each player's line was — for this resident or for another — into
    claudebots/N/brain/heard-players.json (the line after brains' own marking: a name, a look, a talk, «всем» all counted);
  - `refusal(data, bot, kv)` — the words of a refusal when the player's lines of the last WINDOW seconds were all for others,
    else None. No line of that player at all in the window (a stage of a long errand, a word relayed by the code, «староста» as a
    word) cannot be judged and passes; so does an errand the resident was given by the elder's stages (elderplan) and one the code
    gives (CLAUDEBOT_ELDER with no explicit «от=»).

Universal: no names, only whom a line was said to.
"""
import os
import time

import jsonio

WINDOW = 600            # seconds: the line the errand answers is this fresh
KEEP = 24               # lines kept per resident
FILE = "heard-players.json"


def path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", FILE)


def _load(data, bot):
    rows = jsonio.read(path(data, bot), [])
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _name(who):
    return str(who or "").strip(" '\"«»@").casefold()


def note(data, bot, who, to_me, for_name="", t=None):
    """One line of a player: said to this resident (to_me) or to another (for_name — whom, when known)."""
    low = _name(who)
    if not low:
        return
    t = float(t or time.time())
    rows = [r for r in _load(data, bot) if t - float(r.get("t") or 0) < WINDOW * 3]
    rows.append({"t": round(t, 2), "who": low, "to": bool(to_me), "for": str(for_name or "")[:60]})
    rows = rows[-KEEP:]
    p = path(data, bot)
    try:
        jsonio.write(p, rows)
    except OSError:
        pass


def check(data, bot, who, now=None):
    """None — the errand of `who` may be taken; else the words of a refusal (whom the player spoke to instead)."""
    low = _name(who)
    if not low:
        return None
    now = time.time() if now is None else float(now)
    rows = [r for r in _load(data, bot) if r.get("who") == low and 0 <= now - float(r.get("t") or 0) <= WINDOW]
    if not rows or any(r.get("to") for r in rows):
        return None
    try:
        import elderplan
        pl = elderplan.load(data, bot)
        if pl and _name(pl.get("by")) == low:
            return None                     # the elder's errand with stages was given to this resident (maybe handed by a neighbour)
    except Exception:      # noqa: BLE001 — a guard never breaks the order
        pass
    for_ = next((r["for"] for r in reversed(rows) if r.get("for")), "")
    if for_:
        try:
            import scene
            for_ = scene.person_dat(for_)
        except Exception:      # noqa: BLE001 — the name as it is
            pass
    return ("это поручение %s, не тебе — не бери; можешь предложить помощь (скажи ему, что поможешь, если надо)"
            % (for_ or "другому жителю (%s обратился(ась) не к тебе)" % who))


def refusal(data, bot, kv, now=None):
    """For a handle: the refusal when «от=» of kv names a player whose lines were not for this resident, else None.
    Only the explicit «от=» — an errand the code gives (CLAUDEBOT_ELDER) is not judged here."""
    who = str((kv or {}).get("от") or "").strip(" '\"«»")
    if not who:
        return None
    try:
        return check(data, bot, who, now=now)
    except Exception:      # noqa: BLE001
        return None
