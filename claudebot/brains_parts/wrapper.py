"""Part of brains.py (stage Д4, 28.11): bot.py of an agent (WRAPPER), relay to the overseer, templates and wording helpers.

Not importable alone: brains.py executes this file into its own namespace (exec, in the order of brains.PARTS),
so every name here lives in the module `brains`: tests' patch.object(brains, ...) and `brains.X` work as before.
"""
if False:       # never runs: tells the compiler which names brains.py imports, so `re.sub(...)` compiles as in one file
    import functools, glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid, ctl, jsonio, routine, village, villageline, mind


WRAPPER = '''"""This bot's remote: ctl.py for bot {id} only. Usage: python bot.py <order> [key=value ...] [--wait N] [--say "..."]"""
import os
import sys

sys.path.insert(0, {here!r})
os.environ["CLAUDEBOT_DATA"] = {data!r}
os.environ["CLAUDEBOT_BOT"] = "{id}"
os.environ["CLAUDEBOT_ID_PREFIX"] = "a"
import ctl  # noqa: E402

SEEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seen.txt")


class _Tee:                                 # what it printed to the agent, kept for its journal of commands
    def __init__(self, s):
        self.s, self.buf = s, []

    def write(self, x):
        self.buf.append(x)                  # (the journal keeps the mod's own words: other code reads actions.jsonl)
        try:                                # … the resident reads them in Russian (modwords.py, the audit's A6)
            import modwords
            x = modwords.translate(x)
        except Exception:
            pass
        return self.s.write(x)

    def flush(self):
        self.s.flush()

    def __getattr__(self, k):
        return getattr(self.s, k)


sys.stdout = _Tee(sys.stdout)


def _journal():                             # actions.jsonl: its own commands and their answers (its memory carries the last ones)
    try:
        import json
        import time
        out = " ".join("".join(sys.stdout.buf).split()) if isinstance(sys.stdout, _Tee) else ""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "actions.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({{"t": round(time.time(), 1), "cmd": " ".join(globals().get("args") or sys.argv[1:])[:300],
                                "out": out[:400]}}, ensure_ascii=False) + "\\n")
    except Exception:
        pass


import atexit  # noqa: E402
atexit.register(_journal)
args = sys.argv[1:]
while "--bot" in args:                      # one bot only: its own
    i = args.index("--bot")
    del args[i:i + 2]
# Words the agents type that were no command (10.11 осмотр команд №4: in a month «стоп» 32 times, `where` 8, «пауза» 5 —
# each answered «unknown order»): the order they meant.
if args and args[0].lower() in ("стоп", "стой", "остановись"):
    args = ["stop"] + args[1:]
elif args and args[0].lower() == "пауза":
    args = ["routine", "pause"] + (args[1:] or ["15"])
elif args and args[0].lower() == "where":
    args = ["где"] + args[1:]
elif args and args[0].lower() == "stock":       # (the mod's count through the lids is the code's: what it knows, then)
    args = ["склады"] + [a.split("=", 1)[1] for a in args[1:] if a.startswith("what=")]
elif args[1:] and args[0].lower() in ("склады", "склад", "stores", "сундуки") and args[1].lower() in ("осмотреть", "заглянуть"):
    args = ["lookinto"] + args[2:]          # the body walks and opens: an order, not a question (storeknow.py)
if args and (args[0] in ctl.MANAGER_VERBS or args[0] in ("raw", "target", "bots", "spawn", "despawn", "place", "name", "tp")
             or args[0].startswith("debug")):
    print("this order is for the admin, not for the bot itself" + (
        " — хранилище из сумки (сосуд, короб, сундук) складом деревни: python bot.py хранилище; любой блок из сумки: "
        "build what=<код> cells=[[x,y,z]]" if args[0] == "place" else ""))
    sys.exit(1)
# Plans of its own (house.py, mine.py, architect.py), for this bot only; `mine` is the plan of a mine only with its --flags
# (mine --at x,y,z …) — `mine what=copper` is the body's order, the ore in the wall (23.10 census: it fell on mine.py's
# argparse, «--at is required»).
if args[:1] in (["house"], ["design"]) or (args[:1] == ["mine"] and any(a.startswith("--") for a in args[1:])):
    import subprocess
    tool = {{"design": "architect"}}.get(args[0], args[0])
    sys.exit(subprocess.call([sys.executable, os.path.join({here!r}, tool + ".py"), "--bot", "{id}"] + args[1:]))
_wait = ctl.wait_for


def wait_for(oid, timeout, manager=False):
    ok = _wait(oid, timeout, manager)
    if ok:                                  # the agent saw the result: no need to wake it with it again
        with open(SEEN, "a", encoding="utf-8") as f:
            f.write(oid + "\\n")
    return ok


ctl.wait_for = wait_for


def mark_seen(oid):
    with open(SEEN, "a", encoding="utf-8") as f:
        f.write(oid + "\\n")


ctl.mark_seen = mark_seen

# Not over the routine's work (11.10: agents led their bots off a give, off a night's rest, from the fire to the house and
# back three times in three minutes): an order that would replace a job of the routine is held back, unless a player
# spoke to the bot in this turn or the routine is paused. Talk, questions to the mod and the board go through always.
FREE = {{"say", "tell", "look", "inspect", "find", "finds", "stock", "survey", "scan", "map", "pathcheck", "status", "state", "events", "help",
         "skills", "routine", "board", "plan", "whereis", "note", "diary", "need", "doing", "role", "calling", "home", "plot", "unplot",
         "village", "nearest", "rep", "trade", "traders", "emote", "eat", "offer", "todo", "mind", "tree",
         "building", "see", "где", "деревья", "mark"}}
# (10.11 осмотр команд №6: `label` and `around` start the body's jobs — not free)
try:                                        # handles that only write a decision (a profile, a plan, a promise)
    import handles
    FREE |= handles.free_names()
except Exception:
    pass
try:                                        # skills of words only: `план`, `bag`, `people`… (10.11 осмотр команд №1)
    import macros
    FREE |= macros.free_names()
except Exception:
    pass
# The soul's mode (docs/soul.md): its memory, its self, its occupation and its community are words, not the body's work;
# and no routine holds its body — what it orders, it chose.
try:
    import soul as _soulmod
    _SOUL = _soulmod.on({data!r}, {id})
except Exception:
    _SOUL = False
if _SOUL:                                   # (for the others these words stay as they were: a place, an unknown order)
    FREE |= {{"запомнить", "вспомнить", "забыть", "память", "я", "занятие", "деревня", "сход", "план", "смотритель", "сцена"}}
# The pilot's resident (playermode.py, 03.11 «жители как игроки»): no routine holds its body, a neighbour's words do not
# make its turn «only talk» — what it orders, it chose.
try:
    import playermode as _playermode
    _PLAYER = _playermode.on({data!r}, {id})
except Exception:
    _PLAYER = False
# The overseer drives it for a while (overseer_act.py takeover): a turn begun before goes on talking, but its body is not
# its own till the release (e313: 19.10 10:16 Богумила's agent sent seq «иду перегонами» right after the overseer's goto).
import time  # noqa: E402
_hold = ctl.read_json(os.path.join({data!r}, "claudebots", "{id}", "brain", "overseer-hold.json")) or {{}}
if args and args[0] not in FREE and float(_hold.get("until") or 0) > time.time():
    print("Тебя сейчас ведёт смотритель (до %s: %s) — приказ телу не отдан. Говорить и смотреть можно (say, tell, find, "
          "see); тело снова твоё, когда он отпустит." % (
              time.strftime("%H:%M", time.localtime(float(_hold["until"]))), _hold.get("why") or "перехват"))
    sys.exit(2)
# A vein worked by its plan (veinjob.py; 22.10 e456: «чтобы НПС не смотрел самостоятельно»): `vein` to dig
# starts the plan (the code reads the vein whole and digs it by the plan), and while the plan holds the body the other
# orders to the body wait — words go, «жила пауза» hands the body back.
try:
    import veinjob as _veinjob
    _vj = _veinjob.agent_gate({data!r}, {id}, args, FREE)
except Exception:
    _vj = None
if _vj:
    print(_vj[0])
    sys.exit(_vj[1])
try:                                        # ground levelled by the village holds the body (levelwork.py, 15.11)
    import levelwork as _levelwork
    _lv = _levelwork.agent_gate({data!r}, {id}, args, FREE)
except Exception:
    _lv = None
if _lv:
    print(_lv[0])
    sys.exit(_lv[1])
try:                                        # the body goes for its things at the place of its death (deathloot.py)
    import deathloot as _deathloot
    _dl = _deathloot.agent_gate({data!r}, {id}, args, FREE)
except Exception:
    _dl = None
if _dl:
    print(_dl[0])
    sys.exit(_dl[1])
try:                                        # descend to a place km off: walk there first (gocheck.py, e476)
    import gocheck as _gocheck
    _gc = _gocheck.gate({data!r}, {id}, args) or _gocheck.stay_gate({data!r}, {id}, args)   # («жду тебя здесь», e273)
except Exception:
    _gc = None
if _gc:
    print(_gc)
    sys.exit(2)
if _SOUL and args and any(a.startswith("at=") for a in args[1:]) and args[0] not in ("запомнить", "деревня", "сход"):
    # «at=3» — the third thing of its scene; «at=взгляд» — where the one who spoke to it looks (scene.py): a place for
    # the body's order, so the soul never handles coordinates.
    _at = next(a for a in args[1:] if a.startswith("at="))
    _tok = _at[3:]
    _p = None
    _nums = [v for v in _tok.replace(";", ",").replace(" ", ",").split(",") if v]
    try:
        _nums = [float(v) for v in _nums] if len(_nums) == 3 else []
    except ValueError:
        _nums = []
    try:
        if _nums:
            # the place as the game's own note writes it («light it again: kiln at=48740,112,60727» — 13.11 «Проба» e46:
            # Ярополк's at= with it was «Не знаю, где это»)
            _p = _nums
        elif _tok.lower().startswith(("память", "память:")):
            # a place it remembers (soulmem.py): «go at=память:3» — walk to the glade it wrote down
            import soulmem
            _p = soulmem.place_of({data!r}, {id}, int("".join(c for c in _tok if c.isdigit()) or 0))
        else:
            import scene
            _p = scene.resolve_at({data!r}, {id}, _tok)
        if isinstance(_p, dict):
            _p = _p.get("pos")
    except Exception:
        _p = None
    if not _p:
        print("Не знаю, где это: «%s». Номер вещи из «Сейчас» или взгляд." % _at[3:])
        sys.exit(2)
    _x, _y, _z = (int(round(float(v))) for v in _p[:3])
    _rest = [a for a in args[1:] if a != _at]
    if args[0] in ("go", "travel", "scout"):
        args = [args[0], "%d,%d,%d" % (_x, _y, _z)] + _rest
    elif args[0] in ("take", "store", "close", "hang", "stash", "compact", "open"):
        args = [args[0]] + _rest + ["pos=%d,%d,%d" % (_x, _y, _z)]
    elif args[0] == "kiln":                 # the mod reads the pit from at= alone (Clay.cs KilnSkill)
        args = [args[0]] + _rest + ["at=%d,%d,%d" % (_x, _y, _z)]
    else:
        args = [args[0]] + _rest + ["x=%d" % _x, "y=%d" % _y, "z=%d" % _z]
if args[:1] == ["wait"]:                    # a long or repeated wait is not sent (waitnote.py): so it ends no occupation either
    try:
        import waitnote
        _no = waitnote.gate(args, os.path.join(os.path.dirname(ctl.bot_path("in", "{id}")), "brain", "recent-orders.json"))
    except Exception:
        _no = None
    if _no:
        print(_no)
        sys.exit(3)
if (_SOUL or _PLAYER) and args and args[0] not in FREE:    # (the pilot's resident: its body is its own, as a soul's)
    import workplans
    try:                                    # the body feeds itself (lifetree.food): another order would break the roast
        import lifetree as _life
        _feeding = args[0] not in ("stop", "eat", "give") and _life.feeding({data!r}, {id})
        _same = _life.same_running({data!r}, {id}, args[0])     # a second roast/fish while one runs: «уже делаю»
    except Exception:
        _feeding, _same = False, None
    if _feeding:
        print("Тело само ест или жарит — голод. Подожди итога (придёт событием), потом приказывай; stop — прервать.")
        sys.exit(2)
    if _same:
        print(_same)
        sys.exit(2)
    # (food first: eat and getfood go through a deed's step — 08.11 «Брод» №61: Мирослав at 398/1500 by his anvil's charcoal
    # pit, smouldering for hours, «getfood» refused even after «дело пауза»; the step is taken up again by the deed itself)
    if args[0] not in ("stop", "eat", "getfood") and workplans.body_owned({data!r}, {id}):
        print("Тело выполняет этап общего дела. Посмотри «дело»; пауза останавливает следующие этапы, stop — текущий приказ.")
        sys.exit(2)
    try:                                    # its own order over its occupation: it changed its mind (occupation.py)
        import occupation
        occupation.body_order({data!r}, {id}, args[0])
    except Exception:
        pass
if args and args[0] == "find":
    # Eyes, not X-ray (17.10: «чтобы боты не абузили: руду под землёй найти нельзя, поверхностные залежи — в 128
    # блоках, иначе перемещаться»): the agent's find is «где» — what it sees from here (Vision.cs) and what the village knows.
    _kv = dict(a.split("=", 1) for a in args[1:] if "=" in a and not a.startswith("--"))
    _words = [a for a in args[1:] if "=" not in a and not a.startswith("--")]
    _what = _kv.get("what") or _kv.get("text") or " ".join(_words)
    args = (["где"] + (["дерево"] if _what == "tree" else _what.split()) + ([_kv["wood"]] if _kv.get("wood") else [])
            + ["n=" + str(_kv.get("n", 5))] + (["r=" + str(_kv["r"])] if _kv.get("r") else []))
# A commission of the code's worker holds the body (mechanical_orders.holds_body): the turn is words, the body's orders
# wait for its end; the deed's own words («дело», «ковать») and stop go through.
if args and os.environ.get("CLAUDEBOT_MECH_TURN") == "1" and args[0] not in FREE and args[0] != "stop":
    print("Тело ведёт заказ кода (смотри «дело»): ответь словами — приказ телу не отдан, чтобы не сорвать заказ.")
    sys.exit(2)
# A turn woken only by a neighbour's words is a talk (20.10: «ИИ жителей отвечают друг другу в чате, и их приказы
# сбивают начатую работу»): words, questions and the board go through; the body stays at its work. A give — food or a
# thing a neighbour asked for — goes on to the routine's guard below.
if args and not _SOUL and not _PLAYER and os.environ.get("CLAUDEBOT_TALK_TURN") == "1" and (
        (args[0] not in FREE and args[0] != "give")
        or (args[0] == "routine" and len(args) > 1 and args[1] in ("pause", "off", "stop"))):
    print("Это разговор с соседом: ответь словами (say/tell), работу тела ведёт распорядок — приказ телу в этом ходе не "
          "отдан. Нужно дело для деревни — запиши его (need add, todo, routine make), его возьмут в работу.")
    sys.exit(2)
# The agent is above its routine (11.11: «ИИ должен быть строго выше распорядка и иметь возможность прерывать его,
# править или переписывать»): its order goes through and cuts the routine's deed short; it is told which one it broke off,
# and the routine takes up its own work again after. (Until 11.11 the order was held back while the routine was busy.)
if args and not _SOUL and not _PLAYER and args[0] not in FREE:
    import time
    import workplans
    if args[0] not in ("stop", "eat", "getfood") and workplans.body_owned({data!r}, {id}):     # (food first: №61)
        print("(прерываю этап общего дела — посмотри «дело»: «дело пауза» остановит и следующие этапы)")
    _rt = ctl.read_json(os.path.join({data!r}, "claudebots", "{id}", "brain", "routine.json")) or {{}}
    _job = _rt.get("job") or {{}}
    if (_rt.get("on", True) and _job.get("id") and not str(_job.get("key") or "").startswith("idle-")
            and time.time() - float(_job.get("at") or 0) < 1800
            and time.time() >= float(_rt.get("pausedUntil") or 0)):
        print("(прерываю дело распорядка «%s»: твой приказ важнее; распорядок вернётся к своим делам потом. Не нужно это дело совсем — routine off %s)" % (_job.get("label") or _job.get("key"), str(_job.get("key") or "").split("-")[0]))
if args and args[0] == "say" and os.environ.get("CLAUDEBOT_PLACE_TURN") == "1" and not any(a.startswith(("to=", "player=")) for a in args[1:]):
    _place = os.environ.get("CLAUDEBOT_PLACE_KEY", "")
    args = ["say", "to=place" + (":" + _place if _place else "")] + args[1:]
if args and args[0] in ("say", "tell"):     # its words checked first: no repeats, nothing stale (speechcheck.py)
    try:
        import speechcheck
        _why = speechcheck.check({data!r}, {id}, args)
    except Exception:
        _why = None
    if _why:
        print(_why)
        sys.exit(2)
    try:                                    # «пошёл к шахте»: a walk promised, checked by the facts (gocheck.py, e476)
        import speechcheck
        import gocheck as _gocheck
        _t, _to = speechcheck._words(args)
        _gocheck.said({data!r}, {id}, _t, to=_to)
    except Exception:
        pass
if args and args[0] == "find":
    # `find` looks for blocks in the world, not for things in chests (12.10 Михаил searched the workshop with find for
    # iron ingots for 5 minutes while the census knew the chest): what it knows of the stores of its place goes with the
    # answer (22.11: its own looks, storeknow.py — not the census).
    _w = next((a.split("=", 1)[1] for a in args[1:] if a.startswith("what=")), None)
    if _w:
        try:
            import stocks
            import storeknow
            _rows = stocks.catalogue({data!r}, {id}, what=_w, view=storeknow.view({data!r}, {id}))[1:7]
            if _rows:
                print("В хранилищах, на стойках и у стен твоего места (что знаешь сам): " + "; ".join(_rows))
        except Exception:
            pass
    try:                            # what the residents already saw by this name and where (poimemory.py, e150)
        import poimemory
        _me = (ctl.read_json(ctl.bot_path("state")) or dict()).get("bot") or dict()
        _poi = poimemory.recall_text({data!r}, args, _me.get("pos"))
        if _poi:
            print(_poi)
    except Exception:
        pass
if args and args[0] in ("find", "finds", "stock", "inspect", "animals", "traps", "survey", "scan", "map", "pathcheck", "traders") and "--wait" not in args:
    # A question's answer in this very step (12.10 Михаил sent «find anvil» without waiting: the answer came after his
    # turn, and he told the player he could not find the workshop while standing in it).
    args = args + ["--wait", "20"]
if args and args[0] == "give" and "--wait" not in args:
    # The handing over's end in this very step (14.10 e90: Добрыня told Тихон «отдал» at once, the give failed — Тихон
    # had walked 190 m off — and Тихон thanked him for nails he never got).
    args = args + ["--wait", "60"]
if args and args[0] in ("find", "finds", "survey", "scan", "inspect", "map", "pathcheck"):
    # «part of that area is not loaded; loading it now, ask again in a few seconds»: asked again once, by itself (12.10
    # Тихон's agent sent find four times in a second, got that answer each time and gave up).
    import contextlib, io, time
    _out = io.StringIO()
    with contextlib.redirect_stdout(_out):
        _code = ctl.main(args)
    if "is not loaded" in _out.getvalue():
        time.sleep(4)
        _out = io.StringIO()
        with contextlib.redirect_stdout(_out):
            _code = ctl.main(args)
    _text = _out.getvalue()
    if args[0] == "scan":           # no X-ray: a cell inside solid ground is «#» (seewords.mask_scan, 17.10)
        try:
            import seewords
            _text = seewords.mask_scan(_text)
        except Exception:
            pass
    print(_text, end="")
    if args[0] == "find":           # what was found goes to the residents' shared memory of places (poimemory.py, e150)
        try:
            import poimemory
            poimemory.record({data!r}, {id}, args, _out.getvalue())
            # nothing there now: the places remembered round about forgotten (e394, the cut-out reeds)
            _me = (ctl.read_json(ctl.bot_path("state")) or dict()).get("bot") or dict()
            poimemory.forget_empty({data!r}, args, _out.getvalue(), _me.get("pos"))
        except Exception:
            pass
    sys.exit(_code)
if args and args[0] == "give":
    # The receiver's bag full: what did not go into it goes to the store, the receiver is told where (handover.py; 23.10
    # lab «к железу» 11:28: three residents could not hand the elder dry grass for the kiln, «bag is full»).
    import contextlib, io
    _out = io.StringIO()
    with contextlib.redirect_stdout(_out):
        _code = ctl.main(args)
    print(_out.getvalue(), end="")
    try:
        import handover
        _more = handover.after_give({data!r}, {id}, _out.getvalue())
    except Exception:
        _more = None
    if _more:
        print(_more)
    sys.exit(_code)
sys.exit(ctl.main(args))
'''


OVERSEER_RX = re.compile(r"^\s*@?(смотрител\w*|смотрящ\w*)[\s,:;.!?—–-]*(.*)$", re.I | re.S)
RELAY_SAME = 300            # the same line to the overseer relayed once by all the residents who heard it


def to_overseer(data, e):
    """A player's line that calls the overseer («смотритель, …», «смотрящий, …») is not for the residents: the mod takes
    «смотритель…» out of the chat itself (OverseerInbox.cs), «смотрящий» it did not know — 13.11 «Проба» e64: the elder's
    «смотрящий почему они не работают» went to Лука, who answered for the whole village. The line is the overseer's:
    into its inbox (once), and for the resident «не тебе». True when it was such a line."""
    m = OVERSEER_RX.match(str(e.get("text") or ""))
    if not m or not e.get("from"):
        return False
    e["toBot"] = False
    e["overseer"] = True
    e.pop("why", None)
    rest = m.group(2).strip()
    if not rest:
        return True
    path = os.path.join(data, "claudebots", "overseer", "inbox.jsonl")
    now = time.time()
    for r in jsonio.tail(path, size=20000, kind=dict):
        if r.get("player") == e.get("from") and r.get("text") == rest and now - float(r.get("t") or 0) < RELAY_SAME:
            return True
    try:
        jsonio.append_line(path, {"t": round(now, 2), "player": e.get("from"), "uid": None, "text": rest,
                                  "pos": e.get("pos"), "via": "chat-heard"})
    except OSError:
        pass
    return True


MOVED_RX = re.compile(r"\b(?:gave|threw|offered)\b([^|;]*)|\bgot (\d+) ([a-z][\w-]*) from\b")


def moved_counts(batch, state):
    """«В сумке сейчас (после передач): дрова ×6» — what of the things that changed hands in this turn's events (given,
    got) is in its bag now, by the state; "" when none moved. 13.11 «Проба» e43: Марфа's body gave Лука 4 firewood by its
    occupation while she gave 6 herself; a soul's turn names the bag by places only, and within a minute she said «ещё
    десять в сумке», «осталось шесть», «десять пока у меня»."""
    codes = []
    for e in batch:
        msg = str(e.get("msg") or "")
        if e.get("type") == "task" and e.get("state") not in ("done", "ok"):
            continue
        for m in MOVED_RX.finditer(msg.split("; bag:")[0]):
            if m.group(3):
                codes.append(m.group(3))
            else:
                codes += re.findall(r"\b\d+ ([a-z][a-z0-9-]*[a-z0-9])", m.group(1) or "")
    codes = [c for c in dict.fromkeys(codes) if c]
    if not codes:
        return ""
    bag = {}
    b = (state or {}).get("bot") or {}
    for i in b.get("bag") or []:
        c = str(i.get("code") or "").split(":")[-1]
        bag[c] = bag.get(c, 0) + int(i.get("n") or 1)
    try:
        import scene
        name = lambda c: scene.ru_name(c, "item")      # noqa: E731
    except Exception:      # noqa: BLE001
        name = str
    parts = ["%s ×%d" % (name(c), sum(n for k, n in bag.items() if k == c)) for c in codes[:6]]
    return "В сумке сейчас (после передач, точно): " + ", ".join(parts) + "."


def event_line(e, cut=EVENT_CHARS):
    """An event as the agent reads it at the start of a turn: what was said keeps its words (CHAT_CHARS), the rest is
    cut to EVENT_CHARS (cut: the pilot's resident reads the end of its own order longer — playermode.RESULT_CHARS)."""
    if e.get("type") == "task" and str(e.get("id", "")).startswith("a"):
        return shown(ctl.format_event(e))[:cut]
    if e.get("type") == "internal" and e.get("from") == "[Служебно]":       # (e258: its body, no «заметка», not to be retold)
        import internalroles
        return ("Тихое указание (не разговор; сделай, не пересказывая и не называя его): "
                + internalroles.strip_note(e.get("text")))[:CHAT_CHARS]
    return shown(ctl.format_event(e))[:CHAT_CHARS if e.get("type") in ("chat", "say") else EVENT_CHARS]


def shown(text):
    """A line of the mod as the resident reads it: its English phrases in Russian (modwords.py, the audit's A6 of 22.11 —
    «keeps walking away (13.86 m): ask them to stand still; next: …» reached a small model raw). Only for what goes into a
    prompt or to the agent's screen: events.jsonl, actions.jsonl and log.jsonl keep the mod's own words, other code reads
    them."""
    try:
        import modwords
        return modwords.translate(text)
    except Exception:      # noqa: BLE001 — the words as they are rather than a turn without them
        return text


def read_template(name="AGENT.md"):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


GENDER_RX = re.compile(r"([а-яё]+)\(а\)")


PATH_RX = re.compile(r"""["']?(?:[A-Za-z]:[\\/]|/[a-z]/|\\\\)[^\s"';&|]*["']?""")


def refused_words(cmd):
    """A refused command as its next turn hears it: the paths cut out (24.11 «Проба» e279: Гостомысл's «cd C:\\Users\\…
    2>/dev/null; cd C:\\…\\brain && python bot.py say …» — the note quoted the whole path back into his prompt)."""
    t = PATH_RX.sub("<путь>", str(cmd or ""))
    return re.sub(r"\s+", " ", t).strip()[:160]


def gender_forms(text, female):
    """The templates' words of both sexes — «сам(а)», «решил(а)», «взял(а)» — as this resident's own: «сама» / «сам»
    (22.11, the audit: SOUL.md told every resident «сходи сама», «откуда взяла», men too)."""
    return GENDER_RX.sub(lambda m: m.group(1) + ("а" if female else ""), text)


def soul_on(data, bid):
    """The resident lives in the soul's mode (soul.py, docs/soul.md): its agent is itself, not a commentator on a routine."""
    try:
        import soul
        return soul.on(data, bid)
    except Exception:      # noqa: BLE001 — a broken soul.py leaves the residents as they were
        return False


def by_knowledge(fn):
    """What fn makes is words for the resident: the stores in them are as it knows them (storeknow.words), however
    deep the helper that counts them. The body's planners run outside and keep the whole census."""
    @functools.wraps(fn)
    def run(self, *a, **k):
        data, bot = getattr(getattr(self, "runner", None), "data", None), getattr(self, "id", None)
        if not data:
            return fn(self, *a, **k)
        try:
            import storeknow
            scope = storeknow.words(data, bot)
            scope.__enter__()
        except Exception:      # noqa: BLE001 — no view to be had: a turn that knows no store, never the census
            import stocks
            scope = stocks.knowing(data, bot, {})
            scope.__enter__()
        try:
            return fn(self, *a, **k)
        finally:
            scope.__exit__(None, None, None)
    return run
