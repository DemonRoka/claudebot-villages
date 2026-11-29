"""«НПС → Боты → Умения и древо» (Пакеты Л и Д, eng-uroki 23.10): what the survival tree (claudebot/lifetree.py) and the
trees of skills (claudebot/skilltree.py) see for one resident now — read only, from the files the service writes.

life_view(data, bot) → {ok, bot, name, hunger {sat, satMax, share, stage, hp, hpMax}, urgent, job, nodes [{imp, key,
label, aside}], aside [{key, until}], interrupted, foodDays, signals [str], trees [{id, mark, words}]}.
Nothing is changed: the tree is asked as the routine would ask it, on a copy of its notes (aside, flags).
"""
import os
import sys
import time

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE) if os.path.exists(os.path.join(os.path.dirname(HERE), "brains.py"))
                else os.path.join(os.path.dirname(HERE), "claudebot"))     # (claudebot/admin/ с 10.11, прежде admin/ рядом)

STAGE_WORDS = {"full": "сыт", "peckish": "поел бы (< 45 %)", "hungry": "голоден (< 30 %)",
               "starving": "голодает (< 15 %) — перебивает приказы", "last": "последний шанс (< 5 % или здоровье падает)"}


def _read(p):
    return jsonio.read(p, {})


class _Notes:
    """The routine's notes of the resident, a copy: the tree reads its aside and flags, writes nothing back."""

    def __init__(self, data, bot):
        rt = _read(os.path.join(data, "claudebots", str(bot), "brain", "routine.json"))
        self.st = {"aside": dict(rt.get("aside") or {}), "flags": dict(rt.get("flags") or {})}
        self.data, self.id = data, int(bot)
        self.job = rt.get("job") or None

    def flag(self, k, default=None):
        return self.st["flags"].get(k, default)

    def set_flag(self, k, v):
        self.st["flags"][k] = v

    def note(self, text):
        pass


def life_view(data, bot, now=None):
    """The tab «Умения и древо»: a read-only pass, so the stores' census and the bots' files are read once (stocks)."""
    os.environ.setdefault("CLAUDEBOT_DATA", data)
    import stocks
    with stocks.read_cache():
        return _life_view(data, bot, now)


def _life_view(data, bot, now=None):
    now = time.time() if now is None else now
    try:
        bot = int(bot)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bot="}
    os.environ.setdefault("CLAUDEBOT_DATA", data)
    import ctl
    import lifetree
    import routine
    import skilltree
    entry = next((b for b in ctl.bots_list() if str(b.get("id")) == str(bot)), {})
    out = {"ok": True, "bot": bot, "name": entry.get("name") or str(bot), "now": round(now, 1), "errors": {}}
    ctx = routine.Ctx(data, bot, ctl.bots_list())
    notes = _Notes(data, bot)
    ctx.rt = notes
    body = ctx.body() or {}
    st = lifetree.stage(body)
    out["hunger"] = {"sat": body.get("sat"), "satMax": body.get("satMax"), "share": lifetree.share(body), "stage": st,
                     "stageWord": STAGE_WORDS.get(st, st), "hp": body.get("hp"), "hpMax": body.get("hpMax"),
                     "task": body.get("task")}
    try:
        out["urgent"] = lifetree.urgent(ctx, notes)
    except Exception as ex:      # noqa: BLE001
        out["errors"]["urgent"] = str(ex)
    out["job"] = notes.job
    try:
        rows = []
        for imp, d in lifetree.life_pairs(ctx, notes, soul=True, alive=True, hands_after=None)[:12]:
            until = (notes.st["aside"] or {}).get(d.key, 0)
            rows.append({"imp": imp, "key": d.key, "label": d.label, "aside": until if until > now else None,
                         "force": bool(getattr(d, "force", False))})
        out["nodes"] = rows
    except Exception as ex:      # noqa: BLE001
        out["nodes"] = []
        out["errors"]["nodes"] = "%s: %s" % (type(ex).__name__, ex)
    out["aside"] = sorted(({"key": k, "until": v} for k, v in (notes.st["aside"] or {}).items() if v > now),
                          key=lambda x: x["until"])[:20]
    out["interrupted"] = _read(lifetree.interrupted_path(data, bot)) or None
    try:
        import commonboard
        out["foodDays"] = commonboard.food_days(ctx) if ctx.vid is not None else None
    except Exception:      # noqa: BLE001
        out["foodDays"] = None
    try:
        import skillsignal
        out["signals"] = skillsignal.lines(data, bot, now)
    except Exception as ex:      # noqa: BLE001
        out["signals"] = []
        out["errors"]["signals"] = str(ex)
    trees = []
    if getattr(skilltree, "CRAFTS_ERROR", None):
        out["errors"]["crafts"] = skilltree.CRAFTS_ERROR
    for tid, t in skilltree.TREES.items():
        if getattr(t, "hidden", False):         # a step of others (a raw piece before the kiln)
            continue
        try:
            p = skilltree.ready(ctx, tid, 1, notes)
            mark = "есть" if p["done"] else "можно" if p["leaf"] and p["steps"] <= 2 else "почти" if p["leaf"] else "далеко"
            trees.append({"id": tid, "mark": mark, "words": p["words"]})
        except Exception as ex:      # noqa: BLE001
            trees.append({"id": tid, "mark": "?", "words": str(ex)[:120]})
    out["trees"] = trees
    occ = _read(os.path.join(data, "claudebots", str(bot), "brain", "occupation.json"))
    if occ.get("what") == "цель":
        out["goal"] = {"arg": occ.get("arg"), "status": occ.get("status"), "result": occ.get("result"),
                       "done": occ.get("done"), "fails": occ.get("fails")}
    if not out["errors"]:
        del out["errors"]
    return out
