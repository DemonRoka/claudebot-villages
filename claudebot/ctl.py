"""Claude's remote for the ClaudeBot mod: sends orders to a bot and reads what it reports.

The mod and this script talk through files in the server's data folder. Each bot has its own three:
  in/*.json      orders, one JSON object per file (the mod runs them in name order and deletes them)
  events.jsonl   everything the bot reports: chat it heard, task progress and results
  state.json     snapshot of the bot (position, task, inventory, players and items nearby)
Bot N has claudebots/N/in/, events.jsonl, state.json, bot 1 too (28.11: its files of old at the data folder's
root are moved there once, move_first_bot_files and the mod's BotManager.MoveFirstBotFiles). claudebots/bots.json lists the bots;
claudebots/in/ takes orders for the bots themselves (create, remove, set, list).

Usage (--bot N or --bot <name> anywhere picks the bot, default 1 or CLAUDEBOT_BOT):
  python claudebot/ctl.py target [sandbox|live]      which server the commands go to (stored in target.txt)
  python claudebot/ctl.py bots                       the bots: who, where, what they do, who drives them
  python claudebot/ctl.py create name=Мира female=true [brain=agent] [model=haiku] [persona="..."] [--wait]
  python claudebot/ctl.py set bot=2 brain=agent|session|none model=sonnet persona="..." name=... look={...}
  python claudebot/ctl.py remove bot=2               the bot leaves the world (its things stay on the ground) and the list
  python claudebot/ctl.py state                      short state of the bot
  python claudebot/ctl.py events [-n 20]             last events
The village board (claudebots/village.json; no mod involved):
  ctl.py village [all]                               the bot's place (all: every place): who lives there, needs, plots, news
  ctl.py village new <name> x,z purpose='зачем она' [aims=efficiency,mechanics] | center x,z [vid=N] | rename <name> |
         remove vid=N                                villages round their centres, each with the purpose it is founded for
  ctl.py village purpose ['<зачем деревня>'] [aims=efficiency,mechanics,growth,food,life,trade] [vid=N]   show or set it
  ctl.py --bot 3 village join <N>|base               where the bot lives: a village or the player's base
  ctl.py --bot 2 calling '<кем себя считает>'       the bot's own words of who it is (roleplay; no roles, nothing gated)
  ctl.py --bot 2 doing [what it does now ...]        shown on the board and in the panel
  ctl.py --bot 2 home x,y,z | plot x1,z1,x2,z2 [purpose ...] | unplot <n>
  ctl.py need add <what ...> | need done <n>         what the village needs
  ctl.py --bot 2 diary [-n 40] | diary add <text ...>   the bot's diary (claudebots/N/brain/diary.md)
  python claudebot/ctl.py <verb> [key=value ...] [text ...] [--wait [sec]]
      key=value pairs become fields of the order (numbers and comma lists are converted),
      remaining words become "text". Examples:
        ctl.py say Привет!
        ctl.py goto x=511900 y=120 z=511800
        ctl.py till area=511900,511800,511904,511804 --wait 120
        ctl.py chop x=511818 z=511748 --say "Сейчас срублю!"   (the bot says it as the order starts)
        ctl.py emote what=wave   (nod, wave, shrug, laugh, cheer, bow, facepalm, lookaround, cry, rage)
        ctl.py --bot 2 place x=511900 z=511800      (a new bot appears there)
  python claudebot/ctl.py raw '{"do": "say", "text": "..."}'
"""
import contextlib
import importlib
import json
import math
import os
import re
import sys
import time

import items
import jsonio

HERE = os.path.dirname(os.path.abspath(__file__))
TARGETS = {
    "sandbox": os.path.join(os.environ.get("TEMP", ""), "claude_vs_sandbox"),
    "live": os.path.join(os.path.expanduser("~"), "VintageStoryServer"),
}
TARGET_FILE = os.path.join(HERE, "target.txt")

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8")
    except Exception:
        pass


def target_name():
    try:
        with open(TARGET_FILE, encoding="utf-8") as f:
            name = f.read().strip()
            if name in TARGETS:
                return name
    except OSError:
        pass
    return "sandbox"


def data_path():
    return os.environ.get("CLAUDEBOT_DATA") or TARGETS[target_name()]


# Orders for the bots themselves (the mod's BotManager), not for one bot.
MANAGER_VERBS = ("create", "remove", "set", "list", "chat", "box", "hungerScale",   # (hungerScale: 10.11 осмотр №9)
                 "permadeath", "revive")                                            # (21.11: пермасмерть, Permadeath.cs)
selected_bot = None     # --bot


def bots_list():
    d = read_json(os.path.join(data_path(), "claudebots", "bots.json"))
    return (d or {}).get("bots") or []


def bot_entry(sel=None):
    """The bot's record from bots.json (with its file paths); a bot's number works without the list too."""
    sel = str(sel or selected_bot or os.environ.get("CLAUDEBOT_BOT") or "1").strip()
    for b in bots_list():
        if str(b.get("id")) == sel or (b.get("name") or "").lower() == sel.lower():
            return b
    if sel.isdigit():
        return {"id": int(sel), "in": "claudebots/%s/in" % sel, "events": "claudebots/%s/events.jsonl" % sel,
                "state": "claudebots/%s/state.json" % sel}
    raise SystemExit("no bot %s (see: ctl.py bots)" % sel)


# Bot 1's files of old at the data folder's root and their places in claudebots/1/ (28.11, stage Б2 of the cleanup);
# the mod moves them the same way when the server starts (Manager.cs MoveFirstBotFiles).
FIRST_BOT_FILES = (("claudebot-in", "in"), ("claudebot-plans", "plans"), ("claudebot-events.jsonl", "events.jsonl"),
                   ("claudebot-events.jsonl.old", "events.jsonl.old"), ("claudebot-state.json", "state.json"),
                   ("claudebot-state.forestry.json", "state.forestry.json"),
                   ("brain/recent-orders.json", "brain/recent-orders.json"))      # (recent_order_id beside claudebot-in)
OLD_FIRST_BOT_PATHS = {"claudebot-in": "claudebots/1/in", "claudebot-events.jsonl": "claudebots/1/events.jsonl",
                       "claudebot-state.json": "claudebots/1/state.json"}


def _unused(path):
    if not os.path.exists(path):
        return path
    i = 2
    while os.path.exists("%s.%d" % (path, i)):
        i += 1
    return "%s.%d" % (path, i)


def _move_aside(src, dst, bot_dir):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if not os.path.exists(dst):
        os.replace(src, dst)
        return
    aside = _unused(os.path.join(bot_dir, "from-root", os.path.basename(dst)))
    os.makedirs(os.path.dirname(aside), exist_ok=True)
    os.replace(src, aside)


def move_first_bot_files(data):
    """Moves bot 1's files of old (claudebot-in/, claudebot-events.jsonl, claudebot-state.json…) from the data folder's
    root into claudebots/1/, where every bot keeps its own, and bots.json's paths for bot 1 with them. Once: with none
    of them left it does nothing. Nothing is overwritten: a file whose place is taken goes to claudebots/1/from-root/.
    Returns what was moved, [(old, new)]. The service calls it at its start for a server that may be off (the mod does
    the same when the server starts)."""
    moved = []
    to = os.path.join(data, "claudebots", "1")
    for old, new in FIRST_BOT_FILES:
        src, dst = os.path.join(data, old), os.path.join(to, new)
        try:
            if os.path.isdir(src):
                os.makedirs(dst, exist_ok=True)
                for name in os.listdir(src):
                    p = os.path.join(src, name)
                    if os.path.isdir(p):
                        d2 = os.path.join(dst, name)
                        if os.path.exists(d2):
                            d2 = _unused(os.path.join(to, "from-root", new + "-" + name))
                            os.makedirs(os.path.dirname(d2), exist_ok=True)
                        os.replace(p, d2)
                    else:
                        _move_aside(p, os.path.join(dst, name), to)
                os.rmdir(src)
            elif os.path.isfile(src):
                _move_aside(src, dst, to)
            else:
                continue
            moved.append((old, "claudebots/1/" + new))
        except OSError as e:
            sys.stderr.write("bot 1: cannot move %s to claudebots/1: %s\n" % (old, e))
    try:
        os.rmdir(os.path.join(data, "brain"))       # left empty by brain/recent-orders.json
    except OSError:
        pass
    lst = os.path.join(data, "claudebots", "bots.json")
    d = jsonio.read(lst)
    if d is None:
        return moved
    changed = False
    for b in (d.get("bots") or []) + (d.get("dead") or []) if isinstance(d, dict) else []:
        if isinstance(b, dict) and str(b.get("id")) == "1":
            for k in ("in", "events", "state"):
                if b.get(k) in OLD_FIRST_BOT_PATHS:
                    b[k] = OLD_FIRST_BOT_PATHS[b[k]]
                    changed = True
    if changed:
        jsonio.write(lst, d, indent=2)
        moved.append(("bots.json", "bot 1's paths"))
    return moved


def bot_path(kind, sel=None):
    """Path of the bot's "in" folder, "events" or "state" file."""
    return os.path.join(data_path(), *bot_entry(sel)[kind].split("/"))


def manager_path(kind):
    return os.path.join(data_path(), "claudebots", {"in": "in", "events": "events.jsonl"}[kind])


SNOWED = re.compile(r"-snow\d?$")


def unsnowed(code):
    """A block's code as set, without the snow fallen on it since: in winter roofing, slabs, stairs, fences, gates, stone
    paths, grass, saplings turn their «cover» variant (the last part) -free into -snow, -snow2, -snow3 (the game's
    notSnowCovered; Loose.cs Bare() in the mod). The one place for it (23.10, eng-zima)."""
    code = str(code or "")
    return SNOWED.sub("-free", code)


def read_json(path):
    """The file's JSON, None when missing or broken; 5 tries, since the mod may be replacing the file right now."""
    return jsonio.read(path, None, retries=4)


def read_events(path, start=0):
    """Events after byte offset start; returns (events, new offset)."""
    out = []
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            if size < start:
                start = 0       # the file was started anew (server restart)
            f.seek(start)
            data = f.read()
    except FileNotFoundError:
        return out, 0
    end = data.rfind(b"\n") + 1     # a line still being written stays for the next read
    for line in data[:end].splitlines():
        try:
            e = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(e, dict) and "{need=" in str(e.get("msg") or ""):
            # The mod's machine tail of a «missing» failure (Items.cs NeedTag): kept apart as e["need"] for the plan
            # (planfetch.py), out of the words everyone else reads.
            import planfetch
            text, item, n, low = planfetch.split(e["msg"])
            if item:
                e["msg"], e["need"] = text, [item, n, low]
        out.append(e)
    return out, start + end


# What residents call buildings and fittings, for `find` (the mod looks for a part of a block code): 13.10 Аве asked
# the player «покажи мельницу», and he answered «найди сама: поищи вращающийся вал с парусами».
FIND_WORDS = (("форм", "moldrack"),        # «стойка для форм», «формы»: the rack in the floor that holds the molds
              ("рогоз", "coopersreed"),   # the cattail plant (tallplant-coopersreed-…); its tops and roots are items
              ("автомолот", "helvehammerbase"), ("мех(?!ан)", "bellows"),     # 15.10 Михаил: «меха к горну», «под автомолот»
              ("мельниц", "windmillrotor"), ("мельничн", "windmillrotor"), ("ветряк", "windmillrotor"), ("парус", "windmillrotor"),
              ("жернов", "quern"), ("вал", "woodenaxle"), ("шестерн", "angledgears"), ("горн", "forge"),
              ("наковальн", "anvil"), ("сундук", "chest"), ("ящик", "crate"), ("кувшин", "storagevessel"),
              ("бочк", "barrel"), ("корыт", "trough"), ("кроват", "bed"), ("лестниц", "ladder"), ("калитк", "gate"),
              ("двер", "door"), ("люк", "trapdoor"), ("костёр", "firepit"), ("костер", "firepit"), ("кост", "firepit"),
              ("телепорт", "statictranslocator"), ("стойк", "toolrack"), ("печь", "oven"), ("печк", "oven"),
              # ores by name (01.11 Железный Брод №31: «касситерит» was no code part at all)
              ("касситерит", "cassiterite"), ("малахит", "malachite"), ("лимонит", "limonite"), ("гематит", "hematite"),
              ("магнетит", "magnetite"), ("сфалерит", "sphalerite"), ("галенит", "galena"))


def find_word(what):
    """A Russian word (at the start of a word: «подвал» is not «вал») as the block code part `find` looks for."""
    import re
    w = str(what or "").strip().lower()
    if not re.search("[а-яё]", w):
        return what
    for word, code in FIND_WORDS:
        if re.search("(?<![а-яё])" + word, w):
            return code
    return what


def convert(value):
    if value[:1] in ("[", "{"):          # JSON: cells=[[x,y,z],[x,y,z]]
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    if "," in value:
        parts = value.split(",")
        try:
            return [int(p) if p.lstrip("-").isdigit() else float(p) for p in parts]
        except ValueError:
            return value
    if value.lstrip("-").isdigit():
        return int(value)
    try:
        return float(value)
    except ValueError:
        pass
    if value in ("true", "false"):
        return value == "true"
    return value


CRAFT_WORDS = {"sheaf": "hay-normal", "sheaves": "hay-normal", "hay": "hay-normal", "haybale": "hay-normal", "bale": "hay-normal",
               "сноп": "hay-normal", "снопы": "hay-normal", "сено": "hay-normal",
               "stonepath": "stonepath-free", "pathblock": "stonepath-free", "дорожка": "stonepath-free"}

# `form` by Russian words (23.10 «Рудный Ключ»: Мирослав, told the pick's and the hammer's molds, sent «form what=toolmold» and
# the mod formed the first mold of the list, the anvil's): the word of the thing, first that fits; «форма» with none of them —
# what=toolmold, which the mod answers with the list to choose from (Clay.cs ClayRecipeFor).
FORM_WORDS = [(r"рычажн", "helvehammer"), (r"наковальн", "anvil"), (r"кирк", "pickaxe"), (r"щуп|геолог", "prospectingpick"),
              (r"молот", "hammer"), (r"топор", "axe"), (r"лопат", "shovel"), (r"мотыг", "hoe"), (r"фалькс", "falx"),
              (r"ламел", "lamellae"), (r"слит", "ingotmold"), (r"тиг[её]?л", "crucible"), (r"миск", "bowl"),
              (r"цвет", "flowerpot"), (r"горш|кот[её]л", "claypot"), (r"крынк", "crock"), (r"кувшин", "jug"),
              (r"сосуд|хранилищ", "storagevessel"), (r"лейк", "wateringcan"), (r"черепиц", "shingle")]


def _form_words(order):
    words = " ".join(str(order.get(k) or "") for k in ("what", "text")).strip().lower()
    if not re.search(r"[а-яё]", words):
        return
    code = next((c for pat, c in FORM_WORDS if re.search(pat, words)), None)
    if code or "форм" in words:
        order["what"] = code or "toolmold"
        order.pop("text", None)


class Refused(ValueError):
    """An order not sent, with the reason the caller is told."""


# A bot's state.json (the mod writes it every second) older than this: the server is down, stopping or stalled — an order
# written now lies in the folder and is «dropped» at the next start (19.10 21:05 e392: 14 such in half an hour, counted as
# failures and loops of the deeds).
SERVER_SILENT = 15


def server_silent(state, now=None):
    """Seconds the server has not written this state for, when more than SERVER_SILENT; else 0."""
    try:
        ts = float((state or {}).get("ts") or 0)
    except (AttributeError, TypeError, ValueError):
        return 0
    age = (now or time.time()) - ts
    return age if ts and age > SERVER_SILENT else 0


# Orders the mod answers at once (Jobs.cs Order): they replace no work. A «tell» is one unless walk=true.
INSTANT_VERBS = ("receive", "emote", "ping", "say", "hear", "deal", "trade", "rep", "stock", "fishspot", "traders", "spawn",
                 "despawn", "place", "tp", "spawnpoint", "name", "map", "inspect", "find", "see", "finds", "scan", "pathcheck",
                 "look", "state", "mark", "senses", "invmove", "clayforms")
# (10.11 осмотр команд №10: `senses` and `invmove` are quick in the mod too; `stop` is not here on purpose — it ends the
# body's work, so the overseer's and the admin's holds keep it back)
HOLDERS = {"o": "смотрителя", "p": "админа"}     # whose orders (by the id's first letter) hold a resident till their end


def held_by_outside(order, state):
    """Why an agent's order is not sent: it would replace or stop the overseer's or the admin's work (ids o…, p…) while that
    runs, as during a takeover; else None. Words, looks and queue=true (after it) go. 20.10 e403: the overseer's unstuck for
    Олеся, 36 s on, «replaced by order a799577779» — her agent's goto to the ledge's edge. The mod holds it too (Jobs.cs)."""
    verb = order.get("do")
    if verb in INSTANT_VERBS or (verb == "tell" and not order.get("walk")) or order.get("queue"):
        return None
    parts = str(((state or {}).get("bot") or {}).get("task") or "").split(" ", 2)    # "verb id: what it does"
    oid = parts[1].rstrip(":") if len(parts) > 1 else ""
    # (and a give sent by the elder's session — Claude's c… ids — is let finish: 09.11 «Житница» №83, the elder's gives
    # from Ждан «replaced by order a…» by his own agent within a second; only a give, short — not every long job of hers)
    holder = HOLDERS.get(oid[:1]) or ("старосты" if oid[:1] == "c" and parts[0] in GIVE_VERBS else None)
    if not oid or not holder:
        return None
    if verb == "stop" and order.get("target") and order.get("target") != oid:
        return None
    return ("не отправлено: сейчас идёт приказ %s «%s» (%s) — он держит тебя до своего конца, итог придёт событием. До тех "
            "пор — только слова и взгляд (say, tell, find, see…) или тот же приказ с queue=true (после него)"
            % (holder, parts[0], oid))


GIVE_VERBS = ("give",)


SAY_REWORDED, SAY_REWORDED_FOR = 0.6, 45     # within this many seconds the same one gets no line this much alike, whatever channel
SAY_AGAIN, ORDER_AGAIN = 90, 8     # a resident agent's near-same line to the same one, or the very same order: not again
ROUTINE_QUERIES = ("find", "finds", "see", "scan", "inspect", "stock", "survey", "traders", "look", "map", "pathcheck",
                   "state", "animals", "traps", "clayforms")     # answered at once, never the routine's work (send)
QUERIES_AGAIN = ("find", "see", "inspect", "stock", "scan", "finds", "look", "state", "pathcheck", "clayforms")    # a look may be asked again


def _failed_ids(ids):
    """The final «failed» messages of these orders, in order, from the bot's recent events."""
    if not ids:
        return []
    want, last = set(ids), {}
    try:
        path = bot_path("events")
        size = os.path.getsize(path)
        evs, _ = read_events(path, max(0, size - 400000))
    except OSError:
        return []
    for e in evs:
        if e.get("type") == "task" and e.get("id") in want and e.get("state") in ("done", "failed", "stopped", "ok"):
            last[e["id"]] = (e.get("state"), str(e.get("msg") or ""))
    return [last[i][1] for i in ids if i in last and last[i][0] == "failed"]


def _note_order_id(rec, oid):
    """The id an agent's order went out with, on its line in recent-orders.json (its outcome is looked up by it)."""
    path = os.path.join(os.path.dirname(bot_path("in")), "brain", "recent-orders.json")
    try:
        recent = jsonio.read(path)
        if recent is None:
            return
        for r in reversed(recent):
            if r.get("t") == rec.get("t") and r.get("sig") == rec.get("sig"):
                r["id"] = oid
                break
        jsonio.write(path, recent, makedirs=False)
    except (OSError, ValueError):
        pass


def say_addressee(order, text=None):
    """Whom a say/tell is for, one key for every channel (14.11 e70: «say to=near ПлайерА, …», «tell player=PlayerA …»
    and a letter to the one away were the same news under the keys «near» / «PlayerA» / «плайера», so none was a
    repeat): the name of player=/to=, or — for «near», «all», «place», none — the one the line starts with, as a sound."""
    text = str(text if text is not None else order.get("text") or order.get("say") or "")
    who = str(order.get("player") or order.get("to") or "").strip().lstrip("@")
    if not who or who.casefold() in ("near", "all", "place", "village", "aloud", "everyone") or who.casefold().startswith("place:"):
        m = re.match(r"^\s*@?([A-Za-zА-Яа-яЁё0-9_]{3,24})\s*[,!:]", text)
        who = m.group(1) if m else ""
    return name_skeleton(who) if who else ""


def _agent_repeat(order):
    """A resident's agent runs its commands side by side: 17.10 20:27–20:43 (e175) Аве, Клод, Михаил answered one event with
    two near-same lines, and Михаил sent the same store twice in 2 s — the second «nothing put», a false loop for the
    overseer and a wrong «the crate is full». The line or order a moment after its twin is refused, with why."""
    import difflib
    path = os.path.join(os.path.dirname(bot_path("in")), "brain", "recent-orders.json")
    now = time.time()
    try:
        recent = [r for r in jsonio.read(path, []) if now - float(r.get("t") or 0) < 600]
    except (OSError, ValueError):
        recent = []
    verb = order.get("do")
    body = {k: v for k, v in order.items() if k not in ("id", "ifidle")}
    if verb in ("say", "tell"):
        text = str(order.get("text") or order.get("say") or "")
        to = say_addressee(order, text)
        ch = "direct" if verb == "tell" or str(order.get("player") or "").strip() or str(order.get("to") or "").strip().lower() not in ("", "near", "all", "aloud", "everyone", "place", "village") else "aloud"
        for r in recent:
            if r.get("do") in ("say", "tell") and r.get("to") == to and now - r["t"] < SAY_AGAIN \
                    and difflib.SequenceMatcher(None, r.get("text") or "", text).ratio() >= (
                        SAY_REWORDED if now - r["t"] < SAY_REWORDED_FOR and r.get("ch") and r.get("ch") != ch else 0.75):
                raise Refused("не отправлено: почти то же уже сказано %d с назад («%s») — на одно событие одна строка; "
                              "пиши снова, только если есть новое" % (now - r["t"], (r.get("text") or "")[:80]))
        rec = {"t": round(now, 2), "do": verb, "to": to, "text": text[:400], "ch": ch}
    else:
        sig = json.dumps(body, ensure_ascii=False, sort_keys=True)
        for r in recent:
            if r.get("sig") == sig and now - r["t"] < ORDER_AGAIN:
                raise Refused("не отправлено: тот же приказ уже отправлен %.0f с назад — его итог придёт событием, "
                              "второй не нужен" % (now - r["t"]))
        # The very same order failed twice within these 10 minutes: a third time ends the same (14.11 Зарево, e84: Забава
        # sent «fetch flint 2» six times in 20 min, «not in my bag, not on the ground, not in containers» every time)
        failed = _failed_ids([r.get("id") for r in recent if r.get("sig") == sig and r.get("id")])
        if len(failed) >= 2:
            raise Refused("не отправлено: этот же приказ уже не вышел %d раз за 10 минут, в последний раз: «%s». Третий кончится "
                          "так же — сначала убери причину (другой приказ: взять, найти, попросить) или займись другим"
                          % (len(failed), failed[-1][:200]))
        rec = {"t": round(now, 2), "do": verb, "sig": sig}
        # A chain's steps change from try to try (what the body takes from the store on the way, how many firewood): its
        # label — what it is for — stays. The same label that did not come out three times in 10 minutes (15.11 «Проба»,
        # e141: Василиса, «мясная похлёбка: 1 порц.» ×5 in 11 minutes, every try a different chain, so the rule above never
        # saw one «same order») is not sent a fourth time.
        label = str(order.get("label") or "").strip() if verb == "seq" else ""
        if label:
            rec["lsig"] = label
            same = [r for r in recent if r.get("lsig") == label and r.get("id")]
            failed = _failed_ids([r["id"] for r in same])
            if len(failed) >= 3:
                raise Refused("не отправлено: цепочка «%s» уже не вышла %d раз за 10 минут, в последний раз: «%s». Ещё раз с "
                              "теми же словами кончится так же — сначала убери причину (занят огонь — другой костёр или снять "
                              "горшок; нет дров или вещи — взять; иначе — другое дело), потом пробуй"
                              % (label[:60], len(failed), failed[-1][:200]))
    recent = (recent + [rec])[-30:]
    try:
        jsonio.write(path, recent)
    except OSError:
        pass
    return rec


def _busy_with():
    """The order the body is busy with now — the last one it started and has not ended — from its events: (id, do, secs
    since it started) or None."""
    try:
        with open(bot_path("events"), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 65536))
            lines = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return None
    last = {}
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "task" and e.get("id"):
            first = last.pop(e["id"], None)
            last[e["id"]] = (e.get("do"), e.get("state"), first[2] if first else float(e.get("t") or 0))
    if not last:
        return None
    oid, (verb, state, since) = list(last.items())[-1]
    if state not in ("accepted", "started", "progress") or time.time() - since > 3600:   # an hour: its end got lost
        return None
    return oid, verb, time.time() - since


SEQ_MAX = 40        # steps in one chain the mod takes (Seq.cs)


def seq_too_long(order):
    """The words of a refusal of a chain over SEQ_MAX steps: a walk of many gotos — travel/go, which cut a far way into
    legs themselves and walk it part by part; other work — in parts, the next after the first one's result."""
    steps = order.get("steps") or []
    walks = sum(1 for s in steps if isinstance(s, dict) and s.get("do") == "goto")
    where = next((s for s in reversed(steps) if isinstance(s, dict) and s.get("do") == "goto" and "x" in s and "z" in s), None)
    if where and walks * 2 >= len(steps):
        return ("цепочка из %d шагов — тело берёт не больше %d. Дальний путь не расписывай точками: `travel %d,%d` (или "
                "`go <место>`) сам режет дорогу на перегоны и ведёт частями" % (len(steps), SEQ_MAX, int(where["x"]), int(where["z"])))
    return ("цепочка из %d шагов — тело берёт не больше %d: отдай первую часть (до %d шагов), следующую — после её итога"
            % (len(steps), SEQ_MAX, SEQ_MAX))


def send(order):
    done, oid = _door("ctlgates").before_send(order)
    if done:
        return oid
    folder = manager_path("in") if order.get("do") in MANAGER_VERBS else bot_path("in")
    os.makedirs(folder, exist_ok=True)
    # Order ids start with c (Claude), a (a bot's small agent, CLAUDEBOT_ID_PREFIX), p (the admin panel).
    # An agent runs several commands at once: 17–18.10 (e173, e211) two orders of one millisecond shared the name and
    # the .tmp file — one was lost, the other reached the mod with the first one's tail after its JSON («Additional
    # text encountered after finished reading JSON content»). So the tmp file is this process's own, the id has a random
    # last digit, and the name is taken by a rename that does not overwrite: a name already there gets a new id.
    import random
    import threading
    given = order.get("id")
    tmp = os.path.join(folder, "%d-%d-%d.tmp" % (int(time.time() * 1000), os.getpid(), threading.get_ident()))
    for _ in range(20):
        ms = int(time.time() * 1000)
        oid = given or "%s%d%d" % (os.environ.get("CLAUDEBOT_ID_PREFIX", "c"), ms % 100000000, random.randint(0, 9))
        order["id"] = oid
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(order, f, ensure_ascii=False)
        try:
            os.rename(tmp, os.path.join(folder, "%d-%s.json" % (ms, oid)))
            return oid
        except FileExistsError:
            time.sleep(0.003)
    os.replace(tmp, os.path.join(folder, "%d-%s.json" % (ms, oid)))
    return oid


def mark_seen(oid):
    """An order whose result the caller has read itself (a bot's agent overrides this: no wake for it later)."""


def wait_for(oid, timeout, manager=False):
    """Prints the results of order oid until it is finished (or the time is up)."""
    path = manager_path("events") if manager else bot_path("events")
    _, offset = read_events(path)
    # The answer may already be in the file if the mod was quick: look back a little.
    offset = max(0, offset - 20000)
    deadline = time.time() + timeout
    while time.time() < deadline:
        events, offset = read_events(path, offset)
        for e in events:
            if e.get("id") != oid:
                continue
            print(format_event(e))
            if e.get("state") in ("done", "failed") and "took" in str(e.get("msg") or "") and not manager:
                try:                    # a soul is told whose it took from: its own, the village's, someone else's (social.py)
                    note = _door("ctlgates").took_note(e)
                    if note:
                        print(note)
                except BaseException:      # noqa: BLE001 — (no such bot here: ctl exits) the result stands without it
                    pass
            if e.get("state") in ("done", "failed", "rejected", "stopped", "ok"):
                return True
        time.sleep(0.3)
    print("(no result after %d s; the order keeps running in the game)" % timeout)
    return False


def fmt_pos(p):
    if not p:
        return "?"
    return " ".join(str(round(v, 1)) if isinstance(v, float) else str(v) for v in p)


CREATURE_IN_MSG = re.compile(r"\b([a-z]+projectile)\b|(?:fight with|fought|against|by|helped \S+ against) ([a-z][a-z0-9]*(?:-[a-z0-9]+)+)")


def format_event(e):
    """The event's line for the agent, every creature in it by the game's own Russian name with its danger (26.11 «Проба»
    e10: «[fight start] bowtorn-surface ran at me», «[hurt] {"by": "bowtorn-surface" …}» — the agents called the archer that
    killed Ярополк «боров» and went at it with spears)."""
    line = _format_event(e)
    if not isinstance(e, dict) or e.get("type") == "chat":
        return line
    codes = []
    for k in ("by", "byCode"):
        if isinstance(e.get(k), str):
            codes.append(e[k])
    if e.get("type") == "notice" and e.get("what") == "creature" and isinstance(e.get("code"), str):
        codes.append(e["code"])
    for m in CREATURE_IN_MSG.finditer(str(e.get("msg") or "")):
        codes.append(m.group(1) or m.group(2))
    if not codes:
        return line
    try:
        import scene
    except Exception:      # noqa: BLE001
        return line
    ranged, tails = False, []
    for code in sorted(set(codes), key=len, reverse=True):
        if not scene.creature_head(code):
            continue
        ranged = ranged or scene.creature_head(code) in scene.RANGED
        if e.get("type") == "notice":
            # (the notice's JSON keeps its codes: its words are said after it)
            words = scene.creature_words(code, e.get("hostile"), short=True)
            if words not in tails:
                tails.append(words)
            continue
        words = scene.creature_words(code, e.get("hostile"), short=True)
        line = re.sub(r"(?<![A-Za-z0-9-])%s(?![A-Za-z0-9-])" % re.escape(code), words.replace("\\", ""), line)
    if tails:
        line += " — это " + "; ".join(tails)
    if ranged and (e.get("type") == "hurt" or e.get("type") == "fight" and e.get("state") == "start"
                   or e.get("type") == "notice" and e.get("what") == "creature"):
        line += " — " + scene.RANGED_NOTE.split(": ", 1)[-1]
    return line


def _format_event(e):
    t = time.strftime("%H:%M:%S", time.localtime(e.get("t", time.time())))
    kind = e.get("type")
    if kind == "chat":
        who = e.get("from", "?")
        extra = []
        if e.get("pos"):
            extra.append("at " + fmt_pos(e["pos"]))
        if e.get("dist") is not None:
            extra.append("%s m from bot" % e["dist"])
        ent = e.get("lookEntity") if isinstance(e.get("lookEntity"), dict) else None
        if ent and ent.get("name"):         # (whom they look at while speaking, e14: the elder looked at Марфа)
            extra.append("looks at %s" % ent["name"])
        elif e.get("look"):
            extra.append("looks at %s %s" % (fmt_pos(e["look"]), e.get("lookBlock", "")))
        mark = "" if e.get("toBot") else " (not to bot)"
        why = e.get("why")
        if not e.get("toBot") and e.get("elderTo"):
            # brains._elder_all (e14): no name, but they look at / talk with / answer another resident
            mark = " (not to bot: %s %s)" % ({"look": "they look at", "talk": "they go on talking with",
                                             "asked": "they answer", "name": "it is said to, by name,"}.get(e.get("elderHow"), "it is for"),
                                             e["elderTo"])
        if e.get("overseer"):               # e64 (brains.to_overseer)
            mark = " (not to bot: to the overseer, passed on to it — not yours to answer)"
        if e.get("toBot") and why in ("near", "near-talk", "talk", "nearest", "at", "only", "look", "asked"):
            # no name in it: the mod gave it to this bot (near the player, the last one they talked with, the nearest)
            mark = " (no name: yours as %s)" % {"near": "the bot near them", "near-talk": "the bot near them they talk with",
                                                "talk": "the one they talked with last", "nearest": "the nearest bot",
                                                "at": "the nearest bot (@)", "only": "the only bot in the world",
                                                "look": "the one they look at", "asked": "the one who just asked them"}[why]
        if e.get("toBot") and why == "maybe":
            # no name, heard by every bot near the player: each judges by its sense whether it is for it
            mark = (" (no name, most likely not yours: answer only if it asks you or is about your work or what you"
                    " just said; else stay silent)")
        if e.get("toBot") and why == "group":
            # «Деревенские, …», «Всем …»: every bot in the world got it
            mark = (" (to all the bots: do what it asks; speak only if it asks each to answer, briefly and not what"
                    " a neighbour already said)")
        if e.get("fromBot"):
            mark = " from bot %s%s" % (e["fromBot"], ", names you" if e.get("toBot") else "")
            if e.get("toBot") and e.get("aloud"):
                # a neighbour's word aloud by the fire (players near hear it): a talk, answered aloud too (mind.py §14)
                mark += ", said aloud near you: answer aloud if you will — say to=near '<имя>, …'"
        if e.get("place") is not None and not e.get("tab"):
            why = "place"                       # (a line of the place's chat, whatever else the mod called it)
        if why == "place":
            # the chat of my place (12.10: each village and the base has its own chat tab in the game): every resident
            # of it and the players in it read it; other places do not
            mark = "%s in the chat of «%s» (residents, visitors and players read it; answer there with " \
                   "say to=place%s '…' only if it is for you or asks everyone — one short answer, not what a neighbour said)" % (
                       " from bot %s" % e["fromBot"] if e.get("fromBot") else "", e.get("placeName") or e.get("place") or "?",
                       ":" + str(e["place"]) if e.get("place") is not None else "")
        if e.get("elder") and e.get("elderAll"):
            # 11.11 Проба: the elder's line with no name is for the whole village near them (brains._elder_all), not for the
            # one nearest resident while the others read «most likely not yours» and kept silent
            mark = (" (no name: the ELDER %s's word to all the residents of «%s» near them%s)"
                    % (who, e["elder"], "" if e.get("ack") is not None else "; the neighbours hear it and answer too"))
        if e.get("elderBot"):
            # 17.11 (the player, решение 6): a resident the admin made the head of the village, the village rules «староста
            # ведёт»: its word is the village's word as a player-elder's is
            mark += ", the head of my village «%s» (a resident the admin made the elder: its word is the village's, take its errand as a goal%s)" % (
                e["elderBot"], "" if e.get("toBot") else "; this one is not for you")
        if e.get("elderFree"):
            mark += (", from %s, the elder of my village «%s» — which is ruled «each by themselves»: their word is a "
                     "neighbour's request, not an order — you decide yourself whether to take it" % (who, e["elderFree"]))
        if e.get("elder") and not e.get("toBot"):
            mark += ", from %s, the elder of my village «%s»" % (who, e["elder"])
        elif e.get("elder"):
            # 10.11: the player is the elder of my village (brains._mark_elder). 12.11 (разбор инструкций, решение
            # 2; e14): the elder's word is a mechanic, not a script — the tools and what the body does with them. The old
            # «take it now…, tell them briefly what you took» had Лука say «иду к грядкам» to a line for Марфа.
            mark += (", from %s, the elder of my village «%s»: an errand of theirs becomes a goal — хочу <цель> [N] да от=%s"
                     " or занятие <что> [минут] 'почему' от=%s; the body keeps such a goal till it is done (before sleep,"
                     " while Бодрость is over 10%%) and does not drop it itself; refusing — цель отказ '<почему>'. The"
                     " refusal and the end of the goal reach the elder by themselves, in their tab."
                     # 11.11 e9: Марфа flipped four times in four minutes between «dig the cattail roots» and «I do not dig»
                     " Their next line on the same deed («ты же понял…», «я сказал…», «нет, именно…») mostly makes the same"
                     " order clearer, not its opposite: read the talk before it and do what they want in the end; when it"
                     " seems to undo what you just took, ask ONE short question in your own words («выкопать корни и"
                     " пересадить у дома — так?») and keep at the last clear order till they answer."
                     # 13.11 «Проба» e39: «берите все приготовленный рогоз» — three «отдать тебе?» in five minutes, and
                     # «все дайте еды» — four «кому сколько?» instead of food
                     " A plain errand is done at once in its plain sense, with no question first: «берите …» — take it"
                     " for yourselves (keep, eat, use it), «дайте/скиньте мне …» — give it to them; how much and how you"
                     " decide yourself. Ask only what you truly cannot tell, once; after that do it as you understood"
                     % (who, e["elder"], who, who))
            if e.get("elderWord"):
                # e3: «лука, передай всем, что …» — written for the whole village (village.elder_words_line), not lost
                mark += ("; it is a word for the whole village: written as the elder's word №%s, every resident reads it in"
                         " each turn and keeps it" % e["elderWord"])
                if e.get("toBot") and why == "name":
                    mark += (" — you need not carry it round; tell the elder in one short line that it is passed on, and"
                             " keep it yourself")
        if e.get("elder") and e.get("toBot") and e.get("merged"):
            # 13.11 Проба (elderplan.py): twenty lines of one plan were judged one by one («общий текст, просьбы нет»)
            mark += ("; %s lines they wrote in a row, joined here: ONE word of theirs, read all of it, not line by line"
                     % e["merged"])
        if e.get("elder") and e.get("toBot") and e.get("errand"):
            mark += ("; it is an errand of %s stages, written down: see «Поручение старосты» in your main goal — work it "
                     "stage by stage (этапы)" % e["errand"])
        if e.get("elder") and e.get("toBot") and e.get("come"):
            # 13.11 «Проба» «Зарево» (gather.py): «подойдите ко мне» — «наколю и приду» was no walk
            mark += {"started": "; they ask to come to them: your walk to them has STARTED by itself (go) — do not promise "
                                "«приду», you are on your way; the work you left goes on after",
                     "near": "; they ask to come to them: you are beside them already",
                     "no": "; they ask to come to them, the walk did not start (%s) — go yourself when you can (go %s) or "
                           "tell them why not" % (e.get("comeWhy") or "?", who)}.get(e["come"], "")
        if e.get("elder") and e.get("toBot") and e.get("ack") is not None:
            # (one answers aloud for everyone near, the others do not: no five «поняли»)
            mark += ("; the neighbours heard it too: YOU answer them aloud for all — ONE short line in your words (say to=near),"
                     " the others stay silent" if e["ack"] else
                     "; %s answers them aloud for all — you stay silent (no «слушаю», no «понял»), do what it asks"
                     % e.get("ackBy"))
        if e.get("elder") and e.get("toBot") and e.get("centre"):
            mark += ("; they tell where the village centre will be — only they can set it: standing there, they type "
                     "/деревня здесь [название]; say that to them in a line (whoever answers for all), and do not start "
                     "building there yourself")
        if e.get("handled"):
            mark += ", the bot already did it: " + e["handled"]
        if e.get("tab"):
            mark = " in my tab: answer with tell" + mark.replace(" (not to bot)", "")
        if why == "place":
            pass                                # (from the panel too: the place's chat, answered there)
        elif e.get("via") == "panel" and e.get("toBot"):
            mark = " from the admin panel: answer with say (general chat)" + mark
        elif e.get("via") == "panel":
            mark = " from the admin panel, in the general chat" + mark
        if e.get("repLevel"):
            extra.append("standing %s %s" % (e.get("rep"), e["repLevel"]))
        if e.get("cold"):
            mark += ", I do not talk to them"
        return "%s [chat%s] %s (%s): %s" % (t, mark, who, ", ".join(extra), e.get("text", ""))
    if kind == "find":                      # ore seen lying on the ground (Ores.cs): a vein lies under it
        return "%s [find #%s] %s" % (t, e.get("id"), e.get("text", ""))
    if kind == "task":
        msg = e.get("msg") or ("; ".join("%s %s (%s)%s" % (b.get("id"), b.get("name"), b.get("brain"), "" if b.get("inWorld") else ", not in the world")
                                         for b in e["bots"]) if "bots" in e else "")
        if e.get("do") == "give" and e.get("state") in ("failed", "stopped"):
            # In its own words, first (e415, e310): a give that failed is no handing over — the agent's «держи», «отдала,
            # долг закрыт» went out beside «Вышата's bag is full: nothing handed over» and «keeps walking away».
            msg = ("передано не всё: " if re.search(r"\bgave\b", msg) else "НЕ передано, вещи остались у тебя: ") + msg
            if re.search(r"'s bag is full", msg):
                # the next step for a full receiver, not the mod's «check access, obstruction and free storage» (e161)
                msg = re.sub(r"; next: .*$", "", msg) + "; дальше: " + FULL_RECEIVER
        nothing = re.search(r"\bplaced 0 of \d+", msg)
        left = re.search(r"(\d+) left\b", msg)
        except_ = re.search(r"; done except (\d+) cells? in the way: (.*?)(?=; door:|; bed:|; daub:|$)", msg)
        if e.get("do") == "build" and e.get("state") == "done" and except_:
            # A building whole but for a few cells a foreign block takes for good (a boulder, a tree): done, those named
            msg = "готово, кроме %s клет%s: занято %s. %s" % (
                except_.group(1), "ки" if except_.group(1) == "1" else "ок", except_.group(2), msg)
        elif e.get("do") in ("build", "lay") and (e.get("state") == "done" and nothing and left
                                                   or e.get("state") == "failed" and left):
            # «done» with nothing laid is the build stopping, not ending (14.11 Зарево: Забава read «[build … done]» as
            # finished, again and again, the missing thatch corner far down the line) — what is missing, first; and a
            # plan's build that stopped short fails with every thing it ran out of (18.11 «Проба» e214: the coop «готово»,
            # nothing at the site)
            short = []
            for m in re.finditer(r"\bran out of (\S+?)(?=[ ,;(]|$)", msg):
                if m.group(1) not in short:
                    short.append(m.group(1))
            msg = "%s%s%s. %s" % (
                "НЕ построено ничего" if nothing else "НЕ достроено",
                ": нет %s" % ", ".join(short) if short else "",
                " (осталось %s клеток)" % left.group(1) if left else "", msg)
        if e.get("do") in ("build", "lay") and e.get("state") == "failed" and re.search(r"\bplaced 0 of \d+", msg) \
                and re.search(r"not mine to fill", msg) and re.search(r"is taken by \S+", msg):
            # The cells are solid ground or another block, not a lack of access or room (16.11 «Проба» e224: Марфа's
            # `lay mudbrick-dark` into a wall cut into a slope, «placed 0 of 10» twice, and the mod's own «check access,
            # obstruction and free storage» sent her to look at everything but the cause): what stands in them, and the way out
            by = []
            for m in re.finditer(r"is taken by ([a-z0-9-]+)", msg):
                if m.group(1) not in by:
                    by.append(m.group(1))
            msg = re.sub(r"; next: .*$", "", msg) + (
                "; дальше: НИЧЕГО не положено — клетки заняты блоками (%s), лежать на них нечему. Тот же lay ещё раз ничего не "
                "изменит. Либо lay с replace=true (тело выкопает занятое и положит), либо сначала dig этих клеток, либо выбери "
                "клетки выше (y подсказан в тексте: «give y=…»). Это не доступ и не склад" % ", ".join(by[:3]))
        if e.get("state") == "failed" and re.search(r"the morning came: it is [\d.,]+ o'clock", msg):
            # (e229) the hour is the GAME's: the line's own time stamp is the wall clock, and «21:01» beside «8.4 o'clock»
            # read as a lie of the mod
            msg += " [это ИГРОВОЕ время суток, а метка времени в начале строки — реальные часы; отдыхать/спать можно с вечера до 6:00 игры]"
        if e.get("do") == "wait" and e.get("state") == "done" and not msg and str(e.get("id", "")).startswith("a"):
            # (e229) a wait's «done» said nothing: the resident waited turn after turn for a night and a kiln that no wait moves
            try:
                import waitnote
                msg = waitnote.done_words(data_path())
            except Exception:      # noqa: BLE001
                pass
        if e.get("verdict") and e.get("verdictOnly"):
            msg = "Итог тела: %s" % e["verdict"]      # a long chain in one line (crushwork: 40 steps of take/craft/store)
        elif e.get("verdict"):              # putting away that put nothing or a part (handover.store_verdict, 23.10)
            msg = "%s Итог тела: %s" % (e["verdict"], msg)
        return "%s [%s %s %s] %s" % (t, e.get("do", "?"), e.get("id", ""), e.get("state", ""), msg)
    if kind == "bot" and e.get("verdict"):  # its death: where its things lie and for how long (deathloot.news)
        return "%s [bot] %s — %s" % (t, e.get("msg", ""), e["verdict"])
    if kind == "say":
        if e.get("to"):
            return "%s [bot tells %s in the tab] %s" % (t, e["to"], e.get("text", ""))
        if e.get("aloud") and isinstance(e.get("heard"), list):
            # Heard only by those who stood within the voice at that moment (the mod lists them): «отправлено» is not «услышано»
            # (17.11, решение 5)
            who = [str(x) for x in e["heard"]]
            note = "heard by %s" % ", ".join(who) if who else "NOBODY heard it (no one within %d m)" % VOICE_RANGE
            if e.get("re") and str(e["re"]).casefold() not in [w.casefold() for w in who]:
                note += "; %s did NOT hear it — не услышал(а), подойти ближе (go %s) or tell" % (e["re"], e["re"])
            return "%s [bot says aloud, %s] %s" % (t, note, e.get("text", ""))
        return "%s [bot says] %s" % (t, e.get("text", ""))
    if kind == "tab":                 # a right click on the bot: its tab opened, the mod greeted them
        return "%s [tab] %s opened my tab (standing %s %s)" % (t, e.get("from"), e.get("rep"), e.get("repLevel", ""))
    if kind == "deal":
        d = e.get("deal") or {}
        if e.get("event") == "bought":
            return "%s [deal bought] %s brought %s x%s (%s)" % (t, e.get("player"), (e.get("want") or {}).get("what"), e.get("got"), (e.get("want") or {}).get("text"))
        price = ", ".join("%s x%s" % (p.get("name") or p.get("what"), p.get("n")) for p in d.get("price") or []) or "free"
        return "%s [deal %s %s] %s: %s; price %s%s%s" % (t, d.get("id"), e.get("event"), d.get("player"), d.get("text"), price,
                                                      "; task " + json.dumps(d["task"], ensure_ascii=False) if d.get("task") else "",
                                                      "; note: " + d["note"] if d.get("note") else "")
    if kind == "rep":
        return "%s [standing] %s %+g -> %s (%s): %s" % (t, e.get("player"), e.get("delta", 0), e.get("rep"), e.get("level"), e.get("why", ""))
    if kind == "gift":
        return "%s [gift] %s handed me %s x%s (I said «Спасибо» already: no second thanks)" % (t, e.get("from"), e.get("what"), e.get("n"))
    if kind == "clock":                 # the agents' own wakes (brains.py): the time of day, a long time idle
        return "%s [часы] %s" % (t, e.get("msg", ""))
    if kind == "hunger":                # hungry, its agent chooses the food (brains._hunger_wake, eating.py): «[голод] …»
        return "%s %s" % (t, e.get("msg", ""))
    if kind == "danger":                # a fight's or a storm's stretch is over (dangerphase.py): «[опасность позади] …»
        return "%s %s" % (t, e.get("msg", ""))
    if kind == "routine":               # a villager's routine asks its agent (routine.py)
        return "%s [распорядок] %s" % (t, e.get("msg", ""))
    if kind == "occupation":            # a soul's occupation ended (occupation.py): «[занятие] кончилось|не вышло: …»
        return "%s %s" % (t, e.get("msg", ""))
    if kind == "mind":                  # the bot's character tells its agent of a need at the bottom (mind.py)
        return "%s [характер] %s" % (t, e.get("msg", ""))
    if kind == "deed":                  # the checker by the facts: a deed taken on and not done (deedcheck.py)
        return "%s [проверка дела] %s" % (t, e.get("msg", ""))
    if kind == "tree":                  # a fork the think tree's checks saw (thinktree.py)
        return "%s [дерево] %s" % (t, e.get("msg", ""))
    if kind == "fight":                 # the body fought back a creature that struck it (Defense.cs)
        return "%s [fight %s] %s%s" % (t, e.get("state", ""), e.get("msg", ""),
                                       " (hp %s/%s)" % (e["hp"], e.get("hpMax")) if e.get("hp") is not None else "")
    rest = {k: v for k, v in e.items() if k not in ("t", "type", "seq")}
    return "%s [%s] %s" % (t, kind, json.dumps(rest, ensure_ascii=False))


def print_state(sel=None, out=print):
    """Short state of the bot (out: where the lines go)."""
    s = read_json(bot_path("state", sel))
    if s is None:
        out("no state file: server not running or mod not loaded (%s)" % data_path())
        return
    age = time.time() - s.get("ts", 0)
    out("target %s, bot %s %s, state %.0f s old, %s" % (target_name(), s.get("botId", 1), s.get("name", ""), age, s.get("date", "")))
    b = s.get("bot")
    if not b:
        out("bot: not in the world" + (" (last seen at %s)" % fmt_pos(s.get("lastPos")) if s.get("lastPos") else ""))
    else:
        out("bot %s at %s, hp %s/%s%s, %s" % (b.get("name"), fmt_pos(b.get("pos")), b.get("hp"), b.get("hpMax"),
                                              (", food %s/%s" % (b.get("sat"), b.get("satMax"))) if b.get("satMax") else "",
                                              "loaded" if b.get("loaded", True) else "chunk not loaded"))
        if b.get("task"):
            out("  task: %s" % b["task"])
        if b.get("queue"):
            out("  queued: %s" % ", ".join(b["queue"]))
        hands = b.get("hands", {})
        out("  right hand: %s, left hand: %s" % (hands.get("right") or "-", hands.get("left") or "-"))
        bag = b.get("bag") or []
        # (a bush cutting's traits and its place: drop slot=N drops just that one, e430)
        out("  bag: %s" % (", ".join("%s x%s%s%s" % (i["code"], i["n"], " (%s/%s)" % (i["dur"], i["durMax"]) if "dur" in i else "",
                                                     " [%s; slot %s]" % (" ".join(i["traits"]), i.get("slot")) if i.get("traits") else "")
                                        for i in bag) or "empty"))
        if b.get("gear"):
            out("  wears: %s" % ", ".join(b["gear"]))
    for p in s.get("players", []):
        out("player %s at %s (%s m from bot), holds %s" % (p.get("name"), fmt_pos(p.get("pos")), p.get("dist", "?"),
                                                            p.get("held") or "nothing"))
    items = s.get("items", [])
    if items:
        out("items on the ground near bot: " + ", ".join("%s x%s at %s" % (i["code"], i["n"], fmt_pos(i["pos"])) for i in items[:12]))
    tr = s.get("trade") or {}
    goods = lambda g: ", ".join("%s x%s" % (x.get("name") or x.get("what"), x.get("n")) for x in g or []) or "free"
    for o in tr.get("offers") or []:
        out("offer %s: %s for %s" % (o.get("id"), o.get("text"), goods(o.get("price"))))
    for w in tr.get("wants") or []:
        out("want %s: %s x%s (%s), pays %s" % (w.get("id"), w.get("what"), w.get("n"), w.get("text"), goods(w.get("pay"))))
    for d in tr.get("deals") or []:
        out("deal %s with %s: %s, %s, price %s" % (d.get("id"), d.get("player"), d.get("text"), d.get("state"), goods(d.get("price"))))
    if tr.get("rep"):
        out("standings: " + ", ".join("%s %s (%s)" % (k, v.get("rep"), v.get("level")) for k, v in tr["rep"].items()))
    if tr.get("letters"):
        out("letters waiting for players who are away: %s" % tr["letters"])


VILLAGE_VERBS = ("village", "role", "calling", "doing", "home", "plot", "unplot", "need", "diary")

PROJECT_USE = ("village project add <kind> '<название>' [why='зачем'] [prio=1..5] [near=x,z] [ring=дома|мастерские|вырубка] "
               "[size=w,d] [fill=что,поставит,заказчик] [material=wattle (плетень вместо тёсаного забора)] [for=Имя] | project list [all] | project done N ['почему'] | "
               "project drop N ['почему'] | project redo N ['почему'] (разобрать начатое, начертить заново) | project prio N <1..5> | "
               "project takedown N ['почему'] [от=<староста>] (снести целиком) | project move N near=x,z [doorside=n|s|e|w] (перенести) | "
               "project set N [near=x,z] [size=w,d] [material=wattle] [roof=clay:red|thatch] [doorside=n|s|e|w] [title=…] [why=…] [fill=…] [prio=1..5] [workplan=имя] [whenWaiting=true|false] (место или вид сменились — перечертит)")


def print_bots():
    bots = bots_list()
    if not bots:
        print("no claudebots/bots.json: the mod is older than 0.2 or has not run (%s)" % data_path())
        return
    for b in bots:
        s = read_json(bot_path("state", b["id"])) or {}
        fresh = time.time() - s.get("ts", 0) < 15
        body = s.get("bot") if fresh else None
        where = ("at %s" % fmt_pos(body.get("pos"))) if body else ("not in the world" if fresh else "server not running")
        brain = b.get("brain", "?") + ("/" + b["model"] if b.get("model") else "")
        line = "%s %s (%s, brain %s): %s" % (b["id"], b.get("name"), "she" if b.get("female") else "he", brain, where)
        if body and body.get("task"):
            line += ", " + body["task"]
        if b.get("removing"):
            line += " [being removed]"
        print(line)


ADMIN_WORDS = ("админ", "админу", "админа", "admin")


def last_panel_speaker():
    """The name the admin's last line from the panel came under, from this bot's events (None if none lately)."""
    try:
        path = bot_path("events")
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 400000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "chat" and e.get("via") == "panel" and e.get("from") and not e.get("fromBot"):
            return e["from"]
    return None


ITEM_ORDERS = ("give", "drop", "pickup", "take", "eat", "putaway", "roast")
# What a campfire roasts, by the words a resident uses (25.10 «Железный Брод»: Милава with a white crappie in her hand,
# «roast краппи» ×3 — «I need 1 краппи … and have 0»; she took it for none in the store): the kind for the mod's match.
ROAST_WORDS = ((r"рыб", "fishraw|fish-raw"), (r"птиц|куриц|курятин", "poultry-raw"),
               (r"мяс|дич|оленин|зайчатин|свинин", "redmeat-raw|bushmeat-raw|poultry-raw"),
               (r"корн|корен|рогоз|камыш|папирус", "cattailroot|tuleroot|papyrusroot"))
ROAST_RAW = r"^((redmeat|bushmeat|poultry)-raw|fishraw-|fish-raw$|(cattail|tule|papyrus)root$)"


def carried_codes(st=None):
    """Codes of the bag and the hands (the hands' « xN» and «(300/300)» of wear off), as the state shows them."""
    b = ((st if st is not None else read_json(bot_path("state")) or {}).get("bot") or {})
    codes = [str(i.get("code") or "") for i in b.get("bag") or []]
    from carried import hand_stack
    # the hands as the state writes them: «fishraw-…-adult x4», «fishingpole-simple-wood (300/300)» (25.10 «Железный Брод»:
    # Тихомир's «roast краппи» went out as what «=fishraw-…-adult x4» — «I need 1 … have 0»)
    for v in (b.get("hands") or {}).values():
        h = hand_stack(re.sub(r"\s*\(.*$", "", v) if isinstance(v, str) else v)
        if h:
            codes.append(str(h.get("code") or ""))
    return [c.split(":")[-1] for c in codes if c]


def named_own(w, codes, prefer=None):
    """The code among `codes` whose game name (scene.ru_name) the words name, or None: every word whole in the name
    first, then by the start of each («корни рогоза» — «корень рогоза»; «краппи» is not «красное мясо»); `prefer` (a regex) wins a tie."""
    import scene
    words = re.findall(r"[а-я]+", str(w).lower().replace("ё", "е"))
    if not words:
        return None
    best = None
    for c in dict.fromkeys(codes):
        name = scene.ru_name(c, "item").lower().replace("ё", "е")
        toks = re.findall(r"[а-я]+", name)
        if all(x in toks for x in words):
            rank = 0
        elif all(any(t.startswith(x[:max(3, len(x) - 2)]) for t in toks) for x in words):
            rank = 1
        else:
            continue
        rank = (rank, 0 if prefer and re.search(prefer, c) else 1)
        if best is None or rank < best[0]:
            best = (rank, c)
    return best[1] if best else None


def roast_words(w, codes):
    """A roast's what in Russian as the mod's match: the thing of the bag or hands by its name (краппи — the white
    crappie in the hand), else the kind (рыба, мясо, корни); None when neither."""
    own = named_own(w, codes, ROAST_RAW)
    if own and re.search(ROAST_RAW, own):
        return "=" + own
    low = str(w).lower().replace("ё", "е")
    kind = next((kind for pat, kind in ROAST_WORDS if re.search(pat, low)), None)
    return kind or game_raw(w)


def game_raw(w):
    """The kinds of the game's raw fish and meat whose Russian name the words name («щука» — fishraw-freshwater-pike-
    northern), for a roast that takes them from the chests near too; None when none."""
    try:
        import scene
        exact, _ = scene._lang()
    except Exception:      # noqa: BLE001
        return None
    words = re.findall(r"[а-я]+", str(w).lower().replace("ё", "е"))
    kinds = []
    for k, v in exact.items():
        code = k.split("-", 1)[1] if "-" in k else k
        if not k.startswith("item-") or not re.search(ROAST_RAW, code):
            continue
        toks = re.findall(r"[а-я]+", v.lower().replace("ё", "е"))
        if words and all(any(t.startswith(x[:max(3, len(x) - 2)]) for t in toks) for x in words):
            kinds.append(re.sub(r"-(adult|juvenile)$", "", code))
    kinds = list(dict.fromkeys(kinds))
    return "|".join(kinds[:6]) if kinds else None


def game_items(w, most=8):
    """«a|b|…» of the game's items whose Russian name the words name (every word by its start), the -adult/-juvenile ends
    cut off; None when none. For an order on a thing out of the bag, which the mod matches by code (fireout)."""
    try:
        import scene
        exact, _ = scene._lang()
    except Exception:      # noqa: BLE001
        return None
    words = re.findall(r"[а-я]+", str(w).lower().replace("ё", "е"))
    if not words:
        return None
    hits = []
    for k, v in exact.items():
        if not k.startswith("item-"):
            continue
        toks = re.findall(r"[а-я]+", v.lower().replace("ё", "е"))
        if not all(any(t.startswith(x[:max(3, len(x) - 2)]) for t in toks) for x in words):
            continue
        code = re.sub(r"-(adult|juvenile)$", "", k[len("item-"):])
        hits.append((len(toks), code))         # the shortest name first: «мёртвая щука» before «мёртвая полосатая щука»
    out = list(dict.fromkeys(c for _n, c in sorted(hits)))
    return "|".join(out[:most]) if out else None


def _fire_words(order):
    """fireout what= in Russian: the codes of the game's things so named (16.11 «Проба» e159: Путята's «fireout what=мёртвая
    щука» ×3 by the fire his pike roasted in — «no firepit with мёртвая щука», the name his own bag shows), else the kind
    (рыба, мясо, корни)."""
    w = order.get("what")
    if not isinstance(w, str) or not re.search("[а-яё]", w, re.I):
        return
    codes = carried_codes()
    own = named_own(w, codes)
    low = w.lower().replace("ё", "е")
    order["what"] = (game_items(w) or (own if own else None)
                     or next((kind for pat, kind in FIRE_WORDS if re.search(pat, low)), None) or w)


# the kinds by word for what lies in a fire, raw or done (a roast's ROAST_WORDS are raw only)
FIRE_WORDS = ((r"рыб", "fish"), (r"птиц|куриц|курятин", "poultry"), (r"мяс|дич|оленин|зайчатин|свинин", "redmeat|bushmeat|poultry"),
              (r"корн|корен|рогоз|камыш|папирус", "root"))


def roast_left(w, codes):
    """Why a roast of `w` is not sent: none of it carried — and what is carried that a campfire roasts."""
    import scene
    raw = [c for c in dict.fromkeys(codes) if re.search(ROAST_RAW, c)]
    if not raw:
        return ("не отправлено: «%s» при себе нет, и сырого к жарке тоже (мясо, рыба, корни) — сначала добыть или взять "
                "со склада (getfood не даёт сырое: take what=… со склада)." % w)
    return ("не отправлено: «%s» при себе нет. К жарке при себе: %s." % (w, "; ".join(
        "%s — roast what=%s" % (scene.ru_name(c, "item"), c) for c in raw[:4])))


def count_suffix(order):
    """what=<код>:N — how many, as in give/storeall's list=charcoal:7: what=<код>, n=N (26.10 «Железный Брод» Мирослав:
    «take what=cattailtops:10 pos=…» twice — «нужных вещей там нет» by a basket of 60 tops). «game:код» stays a code.
    The word without what= (15.11 «Проба» Зарево: Гостомысл «store drygrass:35» twice — text, «nothing like that in my
    bag» with 35 dry grass in it; he dropped his goal to free the bag) is taken the same way."""
    if order.get("what") is None and isinstance(order.get("text"), str) \
            and re.match(r"^\s*=?[a-z][a-z0-9_\-*]*\s*:\s*\d+\s*$", order["text"], re.I):
        order["what"] = order.pop("text")
    # «store shingle-burned-red 48» — the count after a space, as `give` takes it (16.11 «Проба» e181: Ярополк's 48 fired
    # tiles, «nothing like that in my bag» with them in it — the mod read «shingle-burned-red 48» as the code; he took it
    # for «склад не берёт» and kept them in a 96 % bag). Not pickup: its number is no count.
    if order.get("what") is None and order.get("do") != "pickup" and isinstance(order.get("text"), str):
        m = re.match(r"^\s*(=?[a-z][a-z0-9_\-*]*)\s+(\d+)\s*$", order["text"]) \
            or re.match(r"^\s*(\d+)\s+(=?[a-z][a-z0-9_\-*]*)\s*$", order["text"])
        if m:
            code_, k = (m.group(1), m.group(2)) if not m.group(1).isdigit() else (m.group(2), m.group(1))
            order.pop("text")
            order["what"] = code_
            if "n" not in order and "count" not in order:
                order["n"] = int(k)
            return
    w = order.get("what")
    m = re.match(r"^\s*(=?[^:=\s][^:]*?)\s*:\s*(\d+)\s*$", w) if isinstance(w, str) else None
    if not m:
        return
    order["what"] = m.group(1)
    if "n" not in order and "count" not in order:
        order["n"] = int(m.group(2))


def _item_words(order):
    """A thing named in Russian in an order that moves things: its code (stocks.normalize), as find and the stores take
    it. 21.10 lab: Будимир gave «what=нож» — «I have no нож» with the flint knife in his hand; the code the second time."""
    import stocks

    def own(w):
        """Not in the stores' words: a thing of its own bag or hands by its name in the game (scene.ru_name) — 21.10 lab,
        Любава's «give Никита клубника»: «I have no клубника» with fruit-strawberry in her bag."""
        try:
            st = read_json(bot_path("state")) or {}
            codes = carried_codes(st)
            # and what lies in sight (21.10 lab: Никита's «pickup огниво» by the firestarter Любава could not take)
            codes += [str(s.get("what") or "").split(":")[-1] for s in st.get("sight") or [] if s.get("kind") == "item"]
            return named_own(w, codes) or w
        except Exception:      # noqa: BLE001
            return w

    def code(w):
        w = str(w).strip()
        if not re.search("[а-яё]", w, re.I):
            return w
        c = stocks.normalize(w)
        return own(w) if c == w.lower() else c
    if order.get("do") != "give" and not order.get("what") and not order.get("list")             and isinstance(order.get("text"), str) and re.search("[а-яё]", order["text"], re.I):
        order["what"] = order.pop("text")          # «pickup огниво»: the thing named in words
    if order.get("do") == "roast" and isinstance(order.get("what"), str) and re.search("[а-яё]", order["what"], re.I):
        codes = carried_codes()
        what = roast_words(order["what"], codes)
        if what is None:
            raise Refused(roast_left(order["what"], codes))
        order["what"] = what
        return
    if isinstance(order.get("what"), str):
        order["what"] = code(order["what"])
    if isinstance(order.get("list"), str):
        order["list"] = ",".join(
            ":".join([code(p.split(":", 1)[0])] + p.split(":", 1)[1:]) for p in order["list"].split(","))


EXACT_ORDERS = ("give", "drop", "store", "putaway", "eat")
TAIL_KV_ORDERS = ITEM_ORDERS + ("store",)       # orders whose key=value may follow the thing's name (main's parse, e7)


TOOL_HEADS = {"hoe", "axe", "shovel", "knife", "spear", "pickaxe", "saw", "hammer", "chisel", "scythe", "shears", "sword", "mace",
              "bow", "arrow", "pan", "club", "sickle", "adze", "cleaver", "prospectingpick", "wrench", "tongs"}


def exact_own(what, codes):
    """«=code» when the bag holds that very code and also a longer one that contains it, else what as it was. The mod
    matches what= as a part of the code: 13.11 «Проба» e37 — Василиса's «give what=cattailroot n=8» gave 8 of her
    vegetable-cookedcattailroot (first in the bag), the mod said «gave PlayerA 8 cattailroot», the raw 8 stayed; Лука
    the same with 12."""
    w = str(what or "").strip()
    if not w or w.startswith("=") or "|" in w or "~" in w or w == "all" or re.search("[а-яё]", w, re.I):
        return what
    low = w.lower().split(":")[-1]
    own = {str(c).lower() for c in codes}
    if low in own and any(c != low and low in c for c in own):
        return "=" + low
    # A material that is not in the bag, only a tool made of it (17.11 e208 Ульяна: her flint gone in a first give, the
    # second «give list=flint:1» handed over the hoe-flint): asked for exactly that — the order fails «none», no tool goes.
    if low not in own and re.match(r"^[a-z]+$", low):
        hits = [c for c in own if low in c]
        if hits and all(c.split("-")[0] in TOOL_HEADS and c.endswith("-" + low) for c in hits):
            return "=" + low
    return what


def _exact_own(order):
    """what= and list= of an order that moves its own things: the very thing it names (exact_own)."""
    try:
        codes = carried_codes()
    except Exception:      # noqa: BLE001 — no state: as it was
        return
    if isinstance(order.get("what"), str):
        order["what"] = exact_own(order["what"], codes)
    if isinstance(order.get("list"), str):
        order["list"] = ",".join(
            ":".join([exact_own(p.split(":", 1)[0].strip(), codes)] + p.split(":", 1)[1:]) for p in order["list"].split(","))


RU_LAT = dict(zip("абвгдезийклмнопрстуфцы", "abvgdeziiklmnoprstufcy"))
RU_LAT.update({"ё": "e", "ж": "zh", "х": "h", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ь": "", "э": "e", "ю": "yu",
               "я": "ya"})


def name_skeleton(word):
    """A name as its sound in Latin letters, the spelling's small differences gone: «ПлайерА» and «PlayerA»,
    «ПлайерБ» and «PlayerB» come out the same."""
    s = "".join(RU_LAT.get(ch, ch) for ch in str(word).lower())
    for a, b in (("kh", "h"), ("ph", "f"), ("ck", "k"), ("x", "ks"), ("w", "v"), ("q", "k"), ("c", "k"), ("y", "i"),
                 ("j", "i"), ("ts", "c")):
        s = s.replace(a, b)
    s = re.sub(r"[^a-z0-9]", "", s)
    return re.sub(r"(.)\1+", r"\1", s)


def known_names():
    """The names a resident may call: the bots, the players of the villages (village.json), the players online."""
    names = [str(b.get("name") or "") for b in bots_list()]
    try:
        board = read_json(os.path.join(data_path(), "claudebots", "village.json")) or {}
        names += [str(m.get("name") or "") for m in (board.get("members") or {}).values() if isinstance(m, dict)]
    except Exception:      # noqa: BLE001
        pass
    try:
        p = read_json(os.path.join(data_path(), "admin-players.json")) or {}
        names += [str(x.get("name") or "") for x in p.get("players") or []]
    except Exception:      # noqa: BLE001
        pass
    return [n for n in dict.fromkeys(names) if n]


def real_name(word, names=None):
    """The name as the game knows it that a resident's word renders in its own letters («ПлайерА» → PlayerA), or
    None: the word is a name already, or no one's. 13.11 «Проба» e44: Лука's «say 'ПлайерА, ты просила погреб…'»
    — the mod knew no «ПлайерА» and sent the line privately to Василиса, the one he talked with last."""
    w = str(word or "").strip().lstrip("@")
    if len(w) < 3 or not re.search("[а-яё]", w, re.I):
        return None
    names = known_names() if names is None else names
    if any(n.casefold() == w.casefold() for n in names):
        return None
    forms = [w] + ([w[:-1]] if w[-1:].lower() in "ауеыиюяо" else []) + ([w[:-2]] if w[-2:].lower() in ("ом", "ой", "ем", "ею") else [])
    for f in forms:
        sk = name_skeleton(f)
        if len(sk) < 3:
            continue
        for n in names:
            if re.search("[а-яё]", n, re.I):
                continue                            # a bot's name in Cyrillic is matched by the mod itself
            if name_skeleton(n) == sk:
                return n
    return None


def _known_names(order):
    """Whom a say/tell/give/follow/come is for, when the resident wrote a player's name in its own letters: player=,
    to=, or the name the line starts with («ПлайерА, …» → to=PlayerA)."""
    names = None
    for key in ("player", "to"):
        v = order.get(key)
        if isinstance(v, str) and v.strip() and "," not in v:
            names = known_names() if names is None else names
            n = real_name(v, names)
            if n:
                order[key] = n
    if order.get("do") == "say" and not order.get("to") and not order.get("player") and isinstance(order.get("text"), str):
        m = re.match(r"^\s*@?([A-Za-zА-Яа-яЁё0-9_]{3,24})\s*[,!:]", order["text"])
        if m:
            n = real_name(m.group(1), known_names() if names is None else names)
            if n:
                order["to"] = n
    elif order.get("do") == "say" and str(order.get("to") or "").lower() in ("near", "all", "рядом", "всем") \
            and isinstance(order.get("text"), str):
        # aloud, calling a player in its own letters: the name as the game knows it at the head, so the mod reads the
        # call («ПлайерА, миска … от Луки» — the mod found «Луки» and gave the line to Лука, e57)
        m = re.match(r"^(\s*@?)([A-Za-zА-Яа-яЁё0-9_]{3,24})(\s*[,!:])", order["text"])
        n = real_name(m.group(2), known_names() if names is None else names) if m else None
        if n:
            order["text"] = m.group(1) + n + order["text"][m.end(2):]


VOICE_RANGE = 16            # m: how far a line said aloud carries (the mod's ClaudeBotSystem.VoiceRange)
HEAR_MARGIN = 0.6           # the share of a range a line to one by name is spoken within: the listener steps away, the line is lost


def _distance_to(name):
    """How far the player or resident called `name` stands from this bot (m) and which kind ("player" / "bot"), by the
    state files; (None, None) — unknown (not in the world, no fresh state)."""
    low = str(name or "").strip().lstrip("@").casefold()
    if not low:
        return None, None
    st = read_json(bot_path("state")) or {}
    if time.time() - float(st.get("ts") or 0) > 60:
        return None, None                       # an old state: where they stand is not known
    for p in st.get("players") or []:
        if str(p.get("name") or "").casefold() == low and p.get("dist") is not None:
            return float(p["dist"]), "player"
    me = (st.get("bot") or {}).get("pos")
    if isinstance(me, list) and len(me) >= 3:
        for b in bots_list():
            if str(b.get("name") or "").casefold() != low:
                continue
            o = read_json(bot_path("state", b["id"])) or {}
            pos = (o.get("bot") or {}).get("pos")
            if time.time() - float(o.get("ts") or 0) < 60 and isinstance(pos, list) and len(pos) >= 3:
                return math.dist([float(c) for c in me[:3]], [float(c) for c in pos[:3]]), "bot"
    return None, None


def aloud_margin(order):
    """A line said ALOUD to one named by its first word («ПлайерА, …» with to=near/all) reaches only within VOICE_RANGE; the
    one it is for steps away and it is lost (17.11, решение 5: «житель подходит на край слышимости, пишет, староста
    делает шаг и выходит из зоны — сообщение отправлено, но не получено»). Farther than HEAR_MARGIN of the voice the line goes
    to them by name instead (the mod's private line: they get it wherever they are) and the resident is told so. Returns the
    words for the resident, or None (the order stays)."""
    if order.get("do") != "say" or str(order.get("to") or "").lower() not in ("near", "all", "рядом", "всем") \
            or not isinstance(order.get("text"), str):
        return None
    m = re.match(r"^\s*@?([A-Za-zА-Яа-яЁё0-9_]{3,24})\s*[,!:]", order["text"])
    if not m:
        return None
    name = m.group(1)
    d, kind = _distance_to(name)
    if d is None or d <= VOICE_RANGE * HEAR_MARGIN:
        return None
    order["to"] = name
    return ("%s в %d м — дальше голоса (%d м): строка ушла ему лично по имени, а не вслух; вслух — только подойдя ближе (go %s)"
            % (name, round(d), VOICE_RANGE, name))


ONLINE_FRESH = 120          # seconds: admin-players.json this young tells who is in the game


def recipient_gone(order, data=None):
    """Why a give to a player named in the order cannot go (one line), or None: the name is no resident's and no player in the
    game now (admin-players.json, fresh). 15.11 «Проба» e119: Лука's `give player=PlayerA` twice (12:16, 12:23) while the
    player was out of the game — «no such player or bot in the world»; the agent sent it again. The words say who is there."""
    who = str(order.get("player") or "").strip().lstrip("@")
    if order.get("do") != "give" or not who or who.lower() in ("near", "place", "village", "all"):
        return None
    data = data or data_path()
    sk = name_skeleton(who)
    bots = [str(b.get("name") or "") for b in bots_list()]
    if any(n and (n.casefold() == who.casefold() or (len(sk) >= 3 and name_skeleton(n) == sk)) for n in bots):
        return None                                         # a resident (the mod finds it, or says so itself)
    p = read_json(os.path.join(data, "admin-players.json")) or {}
    if not p or time.time() - float(p.get("ts") or 0) > ONLINE_FRESH:
        return None                                         # the list is not fresh: cannot tell
    online = [str(x.get("name") or "") for x in p.get("players") or [] if x.get("name")]
    if any(n.casefold() == who.casefold() or (len(sk) >= 3 and name_skeleton(n) == sk) for n in online):
        return None
    near = []
    try:
        near = [str(x.get("name") or x) if isinstance(x, dict) else str(x) for x in (read_json(bot_path("state")) or {}).get("players") or []]
    except Exception:      # noqa: BLE001
        pass
    return ("%s сейчас нет в игре, отдать некому — вещи остались у тебя. В игре игроки: %s%s. Отдать можно жителю по имени "
            "(give player=<имя жителя>) или оставить в складе/у места, как положено — игроку скажешь письмом, когда придёт."
            % (who, ", ".join(online) or "никого", ("; рядом с тобой: " + ", ".join(n for n in near if n)) if near else ""))


FULL_RECEIVER = ("не повторяй give: положи это в склад рядом с ним (store <код> n=<сколько>) и скажи ему, в какой; "
                 "или отдай, когда он разгрузит сумку")


def drop_note(order, items):
    """One line when a `drop` without n= (and without slot=) meets more than one of the thing in the bag: it puts down ONE.
    items: [(code, n)] of the bag and hands (macros.bag_items). «» when it is as the agent means it."""
    if order.get("do") != "drop" or order.get("n") is not None or order.get("slot") is not None or order.get("count") is not None:
        return ""
    what = str(order.get("what") or order.get("text") or "").strip().lstrip("=").lower()
    if not what or what in ("all", "everything"):
        return ""
    have = [(c, n) for c, n in items if c and what in str(c).split(":")[-1].lower()]
    total = sum(n for _c, n in have)
    if total <= 1:
        return ""
    code = have[0][0].split(":")[-1]
    return ("(drop без n= кладёт на землю ОДНУ штуку: у тебя %s ×%d. Все — `drop %s n=%d`; на землю так не складывают: "
            "многое — на склад (`store`, `putaway`). Не говори «положил(а) всё», пока в итоге не все.)" % (code, total, code, total))


LIST_WORD = re.compile(r"^[а-яё]+$")              # a lowercase Russian word of a thing's name
LIST_COUNTED = re.compile(r"^[а-яё]+:\s*\d+$")    # …and its last word with the count («зерно:5»)
LIST_STOP = {"у", "в", "во", "на", "к", "ко", "для", "из", "от", "до", "с", "со", "за", "под", "над", "при", "по", "о",
             "об", "около", "возле", "рядом", "мне", "ему", "ей", "им", "тебе", "и", "а", "но"}


def _list_names():
    """Names of the residents and the players the server knows, casefolded (a name after list= is not the thing's)."""
    out = set()
    try:
        out |= {str(b.get("name") or "").casefold() for b in bots_list()}
        ap = read_json(os.path.join(data_path(), "admin-players.json")) or {}
        out |= {str(p.get("name") or "").casefold() for p in ap.get("players") or []}
    except Exception:      # noqa: BLE001
        pass
    out.discard("")
    return out


def list_goes_on(value, word, names=None):
    """True when a bare word after `list=` is the rest of its last thing's name in words («list=ржаное зерно:5»): the list's
    last part has no count yet (no «:N») and is a lowercase Russian word, the word is one too (or one with the count), not
    a preposition or a known name (`give list=stick Ярополк`, `store list=бревно у склада` stay as they were)."""
    if not isinstance(value, str) or not isinstance(word, str):
        return False
    tail = value.split(",")[-1].strip()
    last = tail.split()[-1] if tail.split() else ""
    w = word.strip()
    if not LIST_WORD.match(last) or last in LIST_STOP or not (LIST_WORD.match(w) or LIST_COUNTED.match(w)):
        return False
    bare = w.split(":")[0]
    if bare in LIST_STOP:
        return False
    return bare.casefold() not in (_list_names() if names is None else names)


# Tools and weapons: one is enough at hand (a second spear from a store is never what `take` with one in the bag means)
OWN_TOOL_RX = items.tool_rx(items.tools("spear", "bow", "sling", "firestarter", "fishingpole", "crowbar", "blade", "club", "sword",
                                         "mace"), "(-|$)")


def take_own_note(order, items):
    """Why a `take what=<tool or weapon>` (no place, no n= over what is carried) is not sent: the thing is in the bag or a
    hand already — the words that say so and how it gets into the hand (`equip`). «» when the take is meant otherwise
    (another thing, a place named, more than one wanted). items: [(code, n)] of the bag and hands (macros.bag_items)."""
    if order.get("do") != "take" or any(order.get(k) is not None for k in ("pos", "x", "z", "at", "from", "store")):
        return ""
    what = str(order.get("what") or order.get("text") or "").strip().lstrip("=").lower().split(":")[-1]
    if not what or not OWN_TOOL_RX.match(what):
        return ""
    have = [(str(c).split(":")[-1], n) for c, n in items if c and str(c).split(":")[-1].lower().startswith(what)]
    total = sum(int(n or 1) for _c, n in have)
    try:
        want = int(order.get("n") or 1)
    except (TypeError, ValueError):
        want = 1
    if not have or total < want:
        return ""
    code = have[0][0]
    return ("%s уже при тебе (×%d), take берёт только из хранилища рядом — оттого «no container nearby has that». "
            "В руку: `equip what=%s` (в левую — hand=left); копьё и прочее оружие тело при нападении берёт из сумки само. "
            "Ещё одну со склада — назови его: `take what=%s pos=x,y,z` (где лежат — `склады %s`)."
            % (code, total, code, code, what))


def pickup_own_note(order, items):
    """A word to a `pickup <tool or weapon>` while one is in the bag or a hand already: pickup lifts from the GROUND, it does
    not move the bag's thing into the hand («nothing to pick up within 8 m», 19.11 «Проба» e230 Лука: «pickup копьё» with the
    spear in the bag and a torch in the hand — then `equip what=spear` did it at once). «» when it is meant otherwise."""
    if order.get("do") != "pickup":
        return ""
    what = str(order.get("what") or order.get("text") or "").strip().lstrip("=").lower().split(":")[-1]
    if not what or not OWN_TOOL_RX.match(what):
        return ""
    have = [str(c).split(":")[-1] for c, n in items if c and str(c).split(":")[-1].lower().startswith(what)]
    if not have:
        return ""
    return ("%s уже при тебе, а pickup поднимает только с земли. В руку из сумки: `equip what=%s` (в левую — hand=left)."
            % (have[0], have[0]))


KILN_TAKE_WORDS = ("take", "забрать", "вынуть", "взять", "достать", "вынь", "забери", "возьми")


def _give_words(order):
    """give with its words loose, as the residents write it: «give Будимир fruit-blackberry count=11» (whom first, key=
    after the words) and «give player=Будимир fruit-blackberry 11» (the number after the thing). 21.10 lab: Тимофей's
    berries for starving Будимир failed both ways — «I have no fruit-blackberry 11», «no such player (none given)»."""
    rest = []
    for w in order.pop("text").split():
        if "=" in w and w.split("=", 1)[0].isidentifier():
            k, v = w.split("=", 1)
            order.setdefault(k, convert(v))
        else:
            rest.append(w)
    if not order.get("player") and not order.get("to") and rest and rest[0][:1].isupper():
        order["player"] = rest.pop(0)               # (a name: item codes are lower case)
    if rest and rest[-1].isdigit() and "n" not in order and "count" not in order:
        order["n"] = int(rest.pop())
    if rest:
        if order.get("what") or order.get("list"):
            order["text"] = " ".join(rest)
        else:
            order["what"] = " ".join(rest)


WHOM_ORDERS = ("give", "follow", "come")         # the mod reads whom from player= only (Skills.cs PlayerArg)
FOLLOW_SOUL_MINUTES = 10                         # a soul's follow, unless it says how long (Skills.cs FollowSkill minutes=)
FOLLOW_LEGS = 120       # m: one farther off is walked to in legs before the follow (Steps.cs FarWords: 150 is «too far for one walk»)


POINT_ORDERS = ("goto", "descend", "inspect")    # the mod reads the point from x= [y=] z= only


def _till_cells(order):
    """How many cells a till order covers (the most it may till), or 0 if unknown."""
    cells, area = order.get("cells"), order.get("area")
    if isinstance(cells, list):
        return len(cells)
    if isinstance(area, list) and len(area) == 4:
        try:
            return (abs(int(area[2]) - int(area[0])) + 1) * (abs(int(area[3]) - int(area[1])) + 1)
        except (TypeError, ValueError):
            return 0
    return 0


def _point_words(order):
    """«goto 512123 513829», «goto 512123 116 513829», «goto 512123,513829»: the point as x= z= (y=), as `go` takes it
    (25.10 Железный Брод: Милава's points with spaces went for names)."""
    if order.get("x") is not None or not isinstance(order.get("text"), str):
        return
    nums = order["text"].replace(",", " ").split()
    if len(nums) not in (2, 3) or not all(re.match(r"^-?\d+(\.\d+)?$", t) for t in nums):
        return
    v = [convert(t) for t in nums]
    order.pop("text")
    order["x"], order["z"] = v[0], v[-1]
    if len(v) == 3:
        order["y"] = v[1]


INSPECT_PLACE_KEYS = ("x", "z", "pos", "player", "cells", "at")


def _through_lids(order):
    """The agent's own order that would count the inside of closed stores from afar (stock, milk mode=stock — the code's
    questions: the routine and the skills still ask them), alone or a step of a chain."""
    if not isinstance(order, dict):
        return False
    if order.get("do") == "stock" or order.get("do") == "milk" and order.get("mode") == "stock":
        return True
    steps = order.get("steps")
    return isinstance(steps, list) and any(_through_lids(s) for s in steps)


def _whom_words(order):
    """Whom a give/follow/come is for, as the residents write it: «follow Богумила», «come за Богумилой», «follow
    to=Богумила» — the mod takes player= only, else the last one who talked to it. 20.10 16:50–17:57 (e423) Чеслава,
    Твердислав, Вышата, Ратибор, Олеся: «follow Богумила» → «no such player or bot in the world: (none given)»; 18:01
    Твердислав's «give Вышата seeds-turnip×2» went to the overseer, who had just written to him."""
    to = order.get("to")
    if not order.get("player") and isinstance(to, str) and to.strip() \
            and to.strip().lower() not in ("near", "place", "village", "all") and not to.startswith("place:"):
        order["player"] = order.pop("to").strip().lstrip("@")
    if order.get("player") or order.get("do") == "give" or not isinstance(order.get("text"), str):
        return
    words = []
    for w in order["text"].split():
        if "=" in w and w.split("=", 1)[0].isidentifier():     # «follow Богумила dist=2»
            k, v = w.split("=", 1)
            order.setdefault(k, convert(v))
        else:
            words += re.findall(r"[A-Za-zА-Яа-яЁё0-9_]+", w)
    names = [str(b.get("name") or "") for b in bots_list()]
    for w in words:
        if not w[:1].isupper():
            continue
        # a bot by its name in any case («за Богумилой»), else the word as it is (a player)
        bot = next((n for n in names if n and (n.lower() == w.lower() or (len(w) >= 4 and n.lower()[:4] == w.lower()[:4]))), None)
        order["player"] = bot or w
        order.pop("text")
        return


# ---- the door up (stage Д2 of docs/audit-2026-11-28-code.md): this module is the foundation (operations/layers) and
# imports nothing above it. Two things it must still reach — the checks before a send (ctlgates) and the command line's
# verbs (ctlcmd) — are loaded by name, late: the only dynamic imports of the layer (claudebot/layers.json "doors").
def _door(name):
    return importlib.import_module(name)


MOVED = ("main", "_main", "village_cmd", "project_cmd", "_form_clay", "recipient_full", "layable_refusal", "_kiln_words",
         "_follow_far", "_spare_hoe", "inspect_without_place")        # now in ctlcmd.py; ctl.main(argv) etc. work as before


def __getattr__(name):
    if name in MOVED:
        return getattr(_door("ctlcmd"), name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


if __name__ == "__main__":
    import ctlcmd
    sys.exit(ctlcmd.main(sys.argv[1:]))
