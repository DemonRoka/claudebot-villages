"""Ниточки (handles): short commands over the mechanisms the sessions built on 11.10 (courier and market, farmyard,
garden, work plans, signs, prospecting, smithing, forestry…), for a bot's small agent:

    python bot.py <ниточка> [слова] [ключ=значение]
    python bot.py ниточки            mine, a line each
    python bot.py help <ниточка>     how to use one

The model decides what, for whom, how much and in what words; the code does the work and checks it in the world (the
routine, farmyard.py, courier.py, the mod). A handle checks its input, writes the profile, plan or promise its
mechanism reads (or sends one order) and answers ONE short Russian line: what is set or started, or «нельзя: …».
It never asks the model for coordinates lists or JSON: places are words (home, store, center, x,z), shapes come from
the generators.

A handle of an area lives in handles_<area>.py and registers itself with @handle(...). `who` says for whom it is: "all",
bot ids (2), names ("Аве"), role ids ("steward", "carpenter", "crafter", "woodcutter", "farmer", "courier"),
"village" (lives in a village), "base" (lives at the player's base) or "soul" (lives in the soul's mode: its
claudebots/N/soul.json on, docs/soul.md). Each bot's instructions list only its own. A handle only for "soul" does not
exist for the others at all (no index line, no help, the word goes on as before), and a word that is both a handle's
name and another's alias goes to the one meant for the bot («запомнить»: the soul's memory, for the others `место`).
"""
import importlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import jsonio  # noqa: E402

AREAS = ["handles_trade", "handles_farm", "handles_garden", "handles_build", "handles_craft", "handles_forest", "handles_gear", "handles_stock", "handles_errands", "handles_style", "handles_mine", "handles_home", "handles_facilities", "handles_workplaces", "handles_roads"]
HANDLES = {}            # name -> dict(name, args, summary, who, help, func, area)
AREAS.append("handles_workplans")
AREAS.append("handles_occupation")      # занятие: the soul's own choice of its body's work (occupation.py, 20.10)
AREAS.append("handles_zones")
AREAS.append("handles_orchard")
AREAS.append("handles_bushes")
AREAS.append("handles_mounts")      # tame mounts: look, gear, ride, whose (mounts.py, src/Riding.cs, 22.10)
AREAS.append("handles_mapmarks")    # marks on a player's world map: put from memory, read theirs, take own back (src/MapMarks.cs, 22.10)
AREAS.append("handles_vein")        # the vein's plan: words, pause, stop, unloading chests (veinjob.py, veinplan.py, 22.10)
AREAS.append("handles_shchup")      # щуп: the prospecting pick in node mode at the wall by the body (30.10 Железный Брод №15)
AREAS.append("handles_soul")        # the soul's memory and self (soulmem.py, docs/soul.md)
AREAS.append("handles_village")     # the community: found, join, leave, the council (docs/soul.md, 20.10)
AREAS.append("handles_social")      # mine and others', opinions of people (ownership.py, social.py, opinions.py)
AREAS.append("handles_deeds")       # deeds checked by the facts: what is taken on, what is left, drop (deedcheck.py, 23.10)
AREAS.append("handles_skilltree")   # хочу <цель>: the trees of skills — what is missing, begun as an occupation (skilltree.py, 23.10)
AREAS.append("handles_level")       # выровнять: hills cut down to a height, hollows filled (levelwork.py, 15.11)
AREAS.append("handles_kiln")        # печи: the village's firing zone for pit kilns, on the map (kilnsite.py, 15.11)
AREAS.append("handles_presence")    # кто в игре [<имя>]: who is in the game now (presence.py, 19.11)
AREAS.append("handles_architect")   # архитектор: the village's architect draws and places a building (village_architect.py, 17.11)
AREAS.append("handles_wait")        # ждать <чего>: what it waits for, held by the code, the body free (waitfor.py, 22.11)
ALIASES = {}            # another name (Russian) -> name
ERRORS = {}             # area module -> why it did not load
_loaded = False


class Fail(Exception):
    """A handle cannot do it: the text goes to the agent as «нельзя: <text>»."""


def handle(name, args, summary, who="all", help="", aliases=(), body=False):
    """body=True: the handle gives the bot's body an order (walks, takes, trades in person) — bot.py then holds it back
    while the routine is at a job, as any order. body=False (writing a profile, a plan, a promise): always goes."""
    def deco(func):
        HANDLES[name] = dict(name=name, args=args, summary=summary,
                             who=tuple(who) if isinstance(who, (list, tuple, set)) else (who,),
                             help=(help or func.__doc__ or summary).strip(), func=func, area=func.__module__, body=body)
        for a in aliases:
            ALIASES[a] = name
        return func
    return deco


def free_names():
    """Handles that do not move the body: bot.py lets them through while the routine works."""
    load()
    out = {"ниточки", "threads", "handles"}
    entry = _asking()               # no bot here: the soul's handles are nobody's
    for h in HANDLES.values():
        if not h["body"] and not hidden(h, entry):
            out.add(h["name"])
    out |= {a for a, n in ALIASES.items() if not HANDLES[n]["body"] and not hidden(HANDLES[n], entry)}
    return out


def load():
    global _loaded
    if _loaded:
        return
    _loaded = True
    for m in AREAS:
        try:
            importlib.import_module(m)
        except ModuleNotFoundError as e:   # the area's own file missing too: its handles would vanish without a word
            ERRORS[m] = "нет файла %s.py" % m if e.name == m else repr(e)
        except Exception as e:  # noqa: BLE001 — one broken area must not take the others down
            ERRORS[m] = repr(e)


# ---- helpers for the areas ----

def data():
    return ctl.data_path()


def me():
    """This bot's entry of bots.json (id, name, …)."""
    return ctl.bot_entry()


def bot_dir(bot=None):
    return os.path.join(data(), "claudebots", str(bot if bot is not None else me()["id"]))


def read_json(path, default=None):
    v = ctl.read_json(path)
    return default if v is None else v


def write_json(path, obj):
    """Atomically: the panel reads these files while the agent writes them."""
    jsonio.write(path, obj, indent=1)


def parse(argv):
    """Words and key=value pairs, values converted as ctl.py does."""
    words, kv = [], {}
    for a in argv:
        if "=" in a and a.split("=", 1)[0].isidentifier():
            k, v = a.split("=", 1)
            kv[k] = ctl.convert(v)
        else:
            words.append(a)
    return words, kv


def member(bot=None, board=None):
    """The bot's record on the board (village, home, calling), {} if none."""
    import village
    b = board if board is not None else village.load(data())
    return (b.get("members") or {}).get(str(bot if bot is not None else me()["id"])) or {}


def entry_of(bot):
    for b in ctl.bots_list():
        if b["id"] == int(bot):
            return b
    return {"id": int(bot), "name": str(bot)}


def _soul(entry, folder=None):
    """The bot lives in the soul's mode (claudebots/N/soul.json on, docs/soul.md); entry — its bots.json record or its id."""
    bid = entry.get("id") if isinstance(entry, dict) else entry
    try:
        import soul             # (read afresh: a switch just turned shows at once — a small file)
        return bool(soul.read(folder or data(), bid, fresh=True).get("on"))
    except Exception:      # noqa: BLE001 — unreadable: not a soul
        return False


def hidden(h, entry, folder=None):
    """A handle only for souls, and this bot (or no bot) is none: for it the handle does not exist."""
    return set(h["who"]) == {"soul"} and (entry is None or not _soul(entry, folder))


def fits(h, entry, board=None, folder=None):
    """Is handle (or alert) h for this bot? No roles since 28.11 (the owner: «роль … не ограничитель функционала»): every
    command of the villages' work is "all". Who: "all"; a bot's number or name; "village" / "base" (where it lives);
    "soul"; for an alert of the thoughts (thinktree checks) — "line:<S|C|W|M|N>", whoever works at that line of work now
    (worklines.py: whom to tell first, never who may), "errand" — a resident on a courier's errand (courier.profile),
    "yard" — one whose yard plan at the player's base is on (farmyard.profile)."""
    who = h["who"]
    if "all" in who:
        return True
    if "soul" in who and _soul(entry, folder):
        return True
    m = (((board or {}).get("members") or {}).get(str(entry["id"])) or {}) if board is not None else member(entry["id"])
    lines = {str(w)[5:] for w in who if str(w).startswith("line:")}
    if lines:
        try:
            import worklines
            if worklines.line_of(folder or data(), entry["id"], member=m) in lines:
                return True
        except Exception:      # noqa: BLE001 — no line known: not this alert
            pass
    if "errand" in who:
        try:
            import courier
            if courier.profile(folder or data(), entry["id"], board):
                return True
        except Exception:      # noqa: BLE001
            pass
    if "yard" in who:
        try:
            import farmyard
            if farmyard.profile(folder or data(), entry["id"], board):
                return True
        except Exception:      # noqa: BLE001
            pass
    return (entry["id"] in who or str(entry["id"]) in who or (entry.get("name") or "") in who
            or ("village" in who and m.get("village") is not None)
            or ("base" in who and m.get("village") is None) or ("soul" in who and _soul(entry["id"], folder)))


def mine(bot=None, folder=None):
    """The handles meant for this bot; folder — the data folder (the panel's own, a sandbox's), else ctl's."""
    load()
    import village
    folder = folder or data()
    board = village.load(folder)
    if bot is None:
        entry = me()
    else:
        entries = (ctl.read_json(os.path.join(folder, "claudebots", "bots.json")) or {}).get("bots") or []
        entry = next((b for b in entries if b["id"] == int(bot)), {"id": int(bot), "name": str(bot)})
    return [h for h in HANDLES.values() if fits(h, entry, board, folder)]


def index_for(bot, folder=None):
    """The bot's own handles as lines for its instructions (brains.py, placeholder {handles})."""
    hs = mine(bot, folder)
    if not hs:
        return ""
    lines = ["- `%s%s` — %s" % (h["name"], " " + h["args"] if h["args"] else "", h["summary"]) for h in hs]
    return "\n".join(lines)


def find(verb, entry=None):
    """The handle by its name or alias. With entry (the bot asking): the one meant for it when the word is both a
    handle's name and another's alias («запомнить»: the soul's memory for a soul, `место` for the others), the name
    first; a soul's handle the bot cannot see is not there."""
    load()
    if entry is None:
        return HANDLES.get(ALIASES.get(verb, verb))
    hs = [h for h in (HANDLES.get(verb), HANDLES.get(ALIASES.get(verb))) if h and not hidden(h, entry)]
    return next((h for h in hs if fits(h, entry)), hs[0] if hs else None)


def _asking():
    try:
        return me()
    except BaseException:      # noqa: BLE001 — no bot here (ctl raises SystemExit for an unknown one)
        return None


def help_line(verb):
    entry = _asking()
    h = find(verb, entry) if entry is not None else find(verb)
    if not h or hidden(h, entry):
        return None
    return "%s %s\n%s" % (h["name"], h["args"], h["help"])


def run(verb, argv):
    """A handle by name: True if it was one (False — not a handle: ctl.py goes on with skills and orders)."""
    if verb in ("ниточки", "threads", "handles"):
        load()
        text = index_for(me()["id"])
        print(text or "своих ниточек нет")
        for m, why in ERRORS.items():
            print("(не загрузилось %s: %s)" % (m, why[:200]))
        return True
    h = find(verb, me())
    if not h:
        return False
    if not fits(h, me()):
        print("нельзя: ниточка «%s» не для тебя (она для: %s)" % (h["name"], ", ".join(str(w) for w in h["who"])))
        return True
    words, kv = parse(argv)
    import contextlib
    import io
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            out = h["func"](words, kv)
        text = buf.getvalue() + (str(out) if out else "")
    except Fail as e:
        text = buf.getvalue() + "нельзя: %s" % e
    except Exception as e:  # noqa: BLE001 — a model gets one line, the trace stays with the admin
        import traceback
        with open(os.path.join(bot_dir(), "handles-error.txt"), "a", encoding="utf-8") as f:
            f.write("%s %s\n%s\n" % (verb, argv, traceback.format_exc()))
        text = buf.getvalue() + "нельзя: ошибка в ниточке %s (%s) — попробуй иначе или скажи админу" % (verb, type(e).__name__)
    print(text.rstrip())
    try:                        # what the agents pull, for the admin (and for judging the small models)
        jsonio.append_line(os.path.join(bot_dir(), "brain", "handles.jsonl"),
                           {"t": round(__import__("time").time(), 1), "handle": h["name"], "argv": argv,
                            "who": os.environ.get("CLAUDEBOT_ID_PREFIX") or "admin", "out": text.strip()[:400]},
                           makedirs=False)
    except OSError:
        pass
    return True


if __name__ == "__main__":
    import handles as _h        # the areas register into the imported module, not into __main__
    _h.load()
    if len(sys.argv) > 2 and sys.argv[1] == "index":
        print(_h.index_for(int(sys.argv[2])))
    else:
        for h in _h.HANDLES.values():
            print("%-14s %-30s %s  [%s]" % (h["name"], h["args"], h["summary"], ",".join(map(str, h["who"]))))
        for m, why in _h.ERRORS.items():
            print("ERROR %s: %s" % (m, why))
