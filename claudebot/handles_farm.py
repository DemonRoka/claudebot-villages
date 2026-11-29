"""Ниточки двора игрока: the farmer at the player's base (bot 2 Аве) and the owner's yard plan, claudebots/N/farmyard.json.

farmyard.FarmRoutine reads that profile on every look (farmyard.profile in tick, every 5 s while the bot is free; brains
check_routine every 10 s) and keeps no copy of it, so a change written here takes effect at once, without a panel restart.
A handle edits only the keys of its decision and keeps every other key as it was; before writing (atomically) it runs the
mechanism's own readers on the new profile (farmyard.profile on a scratch copy, farmmilk.config, farmmeadows.patches) and
notes the change in the profile's "plan_log". The routine does the work and checks it in the world (troughs, beds, vessels).

  farmyard [next]                                                   the yard now; next: what the routine is about to do
  cropplan [культура=грядок …] [first=культура] [floor=N] ['почему']   the sowing plan (crop_targets, crops, sow_min_nutrient)
  hayplan [N] | add here|x,z | off N | on N                          hay reserve (hay_target) and meadows (meadows)
  milkplan [on|off] [N] | add x,y,z|store N | drop N                 milk reserve (milking: enabled, target_litres, stores)
  feedplan [загон [корм first|thin|always|off|on|add [store=N]]]     what each trough gets first (pens[].feeds)
  feedplan newpen x,y,z корм [кого=…] | N forget                     a trough the yard did not care for (pens), and back

Parked things keep their tested routes for later: meadows_off, meadow_off (the legacy single meadow), pens[].feeds_off.
The owner's pens are never removed here (only their feeds switched off); a pen added by newpen (id pen-x-y-z) may be.

The think tree's checks (thinktree.py: every half minute, read only, no model) wake the agent only at a fork the routine
stops at without asking: yard-beds (empty beds the plan leaves idle), yard-hay (hay short and no meadow gives grass),
yard-feed (animals hungry and every feed of their pen gone). Each names the handle commands that answer it.
"""
import copy
import json
import math
import os
import re
import tempfile
import time

from handles import handle, Fail, data, me, bot_dir, read_json, write_json
import ctl
import items

try:
    from thinktree import Finding, check
except ImportError:         # a checkout without the think tree: the handles still work
    Finding = None

    def check(*_args, **_kv):
        return lambda func: func

WHO = ("yard",)         # alerts: a resident whose yard plan is on (farmyard.profile, at the player's base); no roles

# Crops a plan may name: Russian name and the game's climate limits (assets survival/blocktypes/plant/crop/*.json,
# cropProps coldDamageBelow / heatDamageAbove; a crop naming none has VSEssentials' BlockCropPropertiesType defaults -5 and
# 40). farmyard.sow_weather compares the 5-day forecast with them before any sowing.
CROPS = {
    "flax": ("лён", -5, 40), "rye": ("рожь", -12, 27), "onion": ("лук", -1, 40), "turnip": ("репа", -5, 27),
    "carrot": ("морковь", -10, 32), "cabbage": ("капуста", -5, 35), "spelt": ("полба", -5, 40),
    "parsnip": ("пастернак", -10, 32), "pumpkin": ("тыква", -5, 40), "rice": ("рис", 8, 46),
    "fennel": ("фенхель", -8, 35), "soybean": ("соя", -5, 40), "sunflower": ("подсолнечник", -5, 40),
    "amaranth": ("амарант", 6, 42), "cassava": ("маниока", 4, 44), "peanut": ("арахис", 10, 42),
    "pineapple": ("ананас", 6, 48), "licorice": ("солодка", -8, 35),
}
CROP_FORMS = {"льна": "flax", "ржи": "rye", "лука": "onion", "репы": "turnip", "морковка": "carrot", "моркови": "carrot",
              "капусты": "cabbage", "полбы": "spelt", "тыквы": "pumpkin", "подсолнух": "sunflower", "кассава": "cassava"}

# Trough food: words → codes; a portion is the trough's quantityPerFillLevel (hay 1, dry grass 8, grain and vegetables 2).
FEED_WORDS = {"сено": "hay-normal", "снопы": "hay-normal", "сноп": "hay-normal", "трава": "drygrass",
              "сухая трава": "drygrass", "лук": "vegetable-onion", "репа": "vegetable-turnip",
              "капуста": "vegetable-cabbage", "морковь": "vegetable-carrot", "пастернак": "vegetable-parsnip",
              "тыква": "vegetable-pumpkin", "рожь": "grain-rye", "полба": "grain-spelt", "рис": "grain-rice",
              "зерно ржи": "grain-rye", "зерно полбы": "grain-spelt", "зерно льна": "grain-flax"}
FEED_RU = {"hay-normal": "сено", "drygrass": "сухая трава", "vegetable-onion": "лук", "vegetable-turnip": "репа",
           "vegetable-cabbage": "капуста", "vegetable-carrot": "морковь", "vegetable-parsnip": "пастернак",
           "vegetable-pumpkin": "тыква", "grain-rye": "рожь", "grain-spelt": "полба", "grain-rice": "рис",
           "grain-flax": "зерно льна"}
FEEDABLE = re.compile(r"^(hay-normal|drygrass|(?:vegetable|grain|fruit)-[a-z]+)$")
FEED_ACTIONS = {"first": "first", "первым": "first", "первой": "first", "сначала": "first",
                "thin": "thin", "худым": "thin", "худые": "thin", "emergency": "thin",
                "always": "always", "всегда": "always",
                "off": "off", "нет": "off", "убрать": "off", "не": "off",
                "on": "on", "вернуть": "on", "давать": "on",
                "add": "add", "добавить": "add"}
# «не давать» is off, «давать только худым» thin, «всегда давать» always: the stronger word wins.
ACTION_ORDER = ("add", "thin", "always", "off", "first", "on")
FILLER = {"только", "если", "корм", "корма", "загону", "загон"}
ROUTE_RU = {"barn": "амбар", "cellar": "погреб", "home": "дом"}


# ---- reading ----

def _path():
    return os.path.join(bot_dir(), "farmyard.json")


def _norm(word):
    return str(word).strip().lower().replace("ё", "е")


def _ago(t):
    if not t:
        return "давно"
    s = max(0.0, time.time() - float(t))
    if s < 90:
        return "только что"
    if s < 3600:
        return "%d мин назад" % round(s / 60)
    if s < 2 * 86400:
        return "%d ч назад" % round(s / 3600)
    return "%d дн назад" % round(s / 86400)


def _xz(p):
    return "%d,%d" % (math.floor(p[0]), math.floor(p[-1]))


def _xyz(p):
    return ",".join(str(math.floor(v)) for v in p)


def _n(v):
    return str(int(v)) if float(v).is_integer() else "%.1f" % v


def _num(v):
    """A number word or value (int if whole), else None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v) if float(v).is_integer() else float(v)
    s = str(v).strip().replace(",", ".")
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return None


def _female():
    return bool(me().get("female"))


def _load(change=True):
    """The profile as written, the board, and whether the routine works by it (farmyard.profile accepts it). A change
    needs a working yard: a profile the owner switched off stays as it is."""
    import farmyard
    import village
    board = village.load(data())
    prof = farmyard.profile(data(), me()["id"], board)
    live = prof is not None
    zone = _zone()
    if zone is not None:
        # The yard is the zone's since 16.10 («base-farm», zonefarm.profile): its plan is read and written there — the
        # old farmyard.json is switched off (e492, 25.10 Аве: every cropplan change was checked as that file and refused).
        import zonefarm
        cfg = prof if live else zonefarm.view(zone, me()["id"])
    else:
        cfg = read_json(_path())
        if not isinstance(cfg, dict):
            raise Fail("у меня нет плана двора (farmyard.json): его заводит хозяин или админ")
    if change and not live:
        raise Fail("план двора сейчас не работает — %s; не меняю, скажи админу" % (
            farmyard.problem(data(), me()["id"], board) or "двор выключен хозяином или админом"))
    return cfg, board, live


def _zone():
    """The zone that holds this resident's yard (zones registry: a farm assigned to it), else None."""
    import zones
    return next((z for z in zones.registry(data())['zones'].values()
                 if z.get('farm') and z.get('assignedBot') == int(me()["id"])), None)


def _zone_changes(cfg, zone):
    """What a handle changed in a zone's plan: the keys of cfg (not the view's own «_…») that differ from the zone's
    view now — the survey's crop list read into the view is not frozen into the zone's config unasked."""
    import zonefarm
    base = zonefarm.view(zone, me()["id"])
    return {k: v for k, v in cfg.items() if not k.startswith("_") and base.get(k) != v}


def _off(live):
    return "" if live else "двор выключен — распорядок по этому плану сейчас не работает. "


def _check(cfg, board):
    """The mechanism's own reader on the new profile before it is written: farmyard.profile on a scratch copy (the
    zones' registry with the zone's plan changed, or farmyard.json); refused — with the rule broken, in words."""
    import farmyard
    bot = me()["id"]
    with tempfile.TemporaryDirectory(prefix="farmplan-") as tmp:
        if cfg.get("_zone"):
            import zones
            reg = copy.deepcopy(zones.registry(data()))
            z = reg["zones"][cfg["_zone"]]
            z["farm"]["config"].update(_zone_changes(cfg, _zone() or z))
            write_json(os.path.join(tmp, "claudebots", "zones", "registry.json"), reg)
        else:
            write_json(os.path.join(tmp, "claudebots", str(bot), "farmyard.json"), cfg)
        ok = farmyard.profile(tmp, bot, board)
        why = None if ok is not None else farmyard.problem(tmp, bot, board)
    if ok is None:
        raise Fail("с этим изменением план двора не проходит проверку: %s — ничего не записано" % (why or "farmyard.profile"))


def _save_zone(cfg, what):
    """The change into the zone's plan (its farm config), the zone not changed meanwhile."""
    import zones
    with zones._lock(data()):
        reg = zones.registry(data())
        z = reg["zones"].get(cfg["_zone"])
        if not z or z.get("assignedBot") != int(me()["id"]):
            raise Fail("двор больше не мой (зона %s) — не записано" % cfg["_zone"])
        if z.get("revision") != cfg.get("_revision"):
            raise Fail("зону двора только что изменили — повтори")
        changes = _zone_changes(cfg, z)
        log = list(z["farm"]["config"].get("plan_log") or [])
        log.append({"at": round(time.time()), "by": os.environ.get("CLAUDEBOT_ID_PREFIX", "c"), "what": what[:160]})
        changes["plan_log"] = log[-12:]
        z["farm"]["config"].update(changes)
        zones._write(data(), reg)


def _save(cfg, board, what):
    _check(cfg, board)
    if cfg.get("_zone"):
        _save_zone(cfg, what)
        return
    log = cfg.setdefault("plan_log", [])
    log.append({"at": round(time.time()), "by": os.environ.get("CLAUDEBOT_ID_PREFIX", "c"), "what": what[:160]})
    del log[:-12]
    for _ in range(20):
        try:
            write_json(_path(), cfg)
            return
        except PermissionError:          # Windows: the panel has the file open for a moment while it reads it
            time.sleep(0.1)
    raise Fail("файл плана занят — повтори через минуту")


def _routine():
    """The yard routine's saved state (observations of troughs, beds, stores; cooldowns), read only."""
    return read_json(os.path.join(bot_dir(), "brain", "routine.json"), {})


def _obs(st, key):
    o = (((st.get("farmyard") or {}).get("observations") or {}).get(key)) or {}
    return o.get("value"), o.get("at")


def _census_at(census, pos):
    """The store at pos in the mod's census of stores (claudebots/stores.json, once a minute): items, when, kind."""
    want = [math.floor(v) for v in pos]
    for area in (census or {}).get("areas") or []:
        for s in area.get("stores") or []:
            if [math.floor(v) for v in s.get("pos") or []] == want:
                return s.get("items") or {}, area.get("t"), s.get("kind")
    return None, None, None


def _census(pos):
    """What the census saw in the store at pos (this bot's data folder): items, when, kind."""
    import stocks                   # (through stocks: inside words it is what the resident knows — storeknow.py)
    return _census_at(stocks.census(data()), pos)


def _state():
    return read_json(ctl.bot_path("state"), {})


def _carried():
    """code -> count in the bag and hands."""
    from carried import hand_stack
    b = _state().get("bot") or {}
    out = {}
    for i in b.get("bag") or []:
        if isinstance(i, dict) and i.get("code"):
            out[i["code"]] = out.get(i["code"], 0) + int(i.get("n", 1))
    for h in ("right", "left"):
        v = hand_stack((b.get("hands") or {}).get(h))
        if v:
            out[v["code"]] = out.get(v["code"], 0) + int(v.get("n", 1))
    return out


def _point(words, kv, cfg, board, vessel):
    """A place given as words: x,z / x,y,z / here (where the body stands) — or, for a vessel, x,y,z / store N (a store
    of the board). [x, y, z] or Fail."""
    raw = kv.get("pos", kv.get("at"))
    w = [str(x) for x in words]
    if raw is None and w and _norm(w[0]) in ("here", "здесь", "тут") and not vessel:
        s = _state()
        pos = (s.get("bot") or {}).get("pos")
        if not pos or time.time() - float(s.get("ts", 0)) > 60:
            raise Fail("меня сейчас нет в мире — «здесь» не определить, назови место x,z")
        return [math.floor(pos[0]), round(pos[1]), math.floor(pos[2])]
    if raw is None and w and _norm(w[0]) in ("store", "склад") and vessel:
        if len(w) < 2 or not w[1].isdigit():
            raise Fail("какой склад? store N (номер с доски)")
        s = next((s for s in board.get("stores") or [] if s.get("id") == int(w[1])), None)
        if not s:
            raise Fail("на доске нет склада %s" % w[1])
        return [int(v) for v in s["pos"]]
    if raw is None and w and re.fullmatch(r"-?\d+(\.\d+)?(,-?\d+(\.\d+)?){1,2}", w[0]):
        raw = [float(x) for x in w[0].split(",")]
    if not isinstance(raw, list) or len(raw) not in (2, 3) or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in raw):
        raise Fail("где? x,y,z хранилища или store N" if vessel else "где? here (где я стою), x,z или x,y,z")
    if len(raw) == 2:
        if vessel:
            raise Fail("нужна и высота хранилища: x,y,z")
        return [math.floor(raw[0]), int(cfg["anchor"][1]), math.floor(raw[1])]
    return [math.floor(v) for v in raw]


def _route_for(cfg, pos):
    """The tested route of the profile that ends beside this block (the cellar, the barn, the room), else None."""
    best = None
    for name, r in (cfg.get("routes") or {}).items():
        path = (r or {}).get("path") or [] if isinstance(r, dict) else []
        if not path:
            continue
        end = path[-1]
        d = math.hypot(end[0] - pos[0] - 0.5, end[2] - pos[2] - 0.5)
        if abs(end[1] - pos[1]) <= 2.5 and d <= 8 and (best is None or d < best[0]):
            best = (d, name)
    return best[1] if best else None


# ---- farmyard: the yard now, and what next ----

def _hay_have(cfg, st):
    """(bales in the hay crate or None, dry grass lying loose in the barn — the containers within 2.5 m of it, by the
    census): 8 dry grass feed a trough as one bale does, and the routine counts them so (farmyard.barn_grass)."""
    if not cfg.get("hay_store"):
        return None, 0
    import stocks
    census = stocks.census(data())
    items = _census_at(census, cfg["hay_store"])[0]
    if items is None:
        items = _obs(st, "yard-hay-stock")[0]
    bales = sum(n for c, n in (items or {}).items() if c.startswith("hay-normal")) if items is not None else None   # aged hay is no feed (e499)
    loose = 0
    for area in census.get("areas") or []:
        for s in area.get("stores") or []:
            if isinstance(s.get("pos"), list) and math.dist(s["pos"][:3], cfg["hay_store"][:3]) <= 2.5:
                loose += sum(n for c, n in (s.get("items") or {}).items() if c.split(":")[-1] == "drygrass")
    return bales, loose


def _stock_bits(cfg, st):
    bits = []
    bales, loose = _hay_have(cfg, st)
    if bales is not None:
        bits.append("сено ≈%d/%d (снопов %d + сухой травы %d)" % (bales + loose // 8, cfg.get("hay_target", 16), bales, loose)
                    if loose >= 8 else "сено %d/%d" % (bales, cfg.get("hay_target", 16)))
    import farmmilk
    milk = farmmilk.config(cfg)
    if milk:
        v, _ = _obs(st, "yard-milk-stock")
        litres = sum(s.get("milkLitres") or 0 for s in (v or {}).get("stores") or [] if s.get("available"))
        bits.append("молоко %s/%s л%s" % (_n(litres), _n(milk.get("target_litres", 10)), "" if v else " (не считано)"))
    field, _ = _obs(st, "yard-field-look")
    if field:
        have = field.get("crops") or {}
        plan = ", ".join("%s %d/%d" % (CROPS.get(c, (c,))[0], have.get(c, 0), n)
                         for c, n in (cfg.get("crop_targets") or {}).items())
        bits.append("грядки: %s; пустых %d из %d" % (plan or "без плана по числу", field.get("empty", 0),
                                                     field.get("beds", 0)))
    pens = []
    for i, pen in enumerate(cfg.get("pens") or [], 1):
        v, _ = _obs(st, "yard-look-" + str(pen.get("id")))
        if v is None:
            pens.append("%d) не осмотрен" % i)
        elif not v.get("animals"):
            pens.append("%d) пусто" % i)
        else:
            hungry = v.get("want", 0) - v.get("have", 0)
            pens.append("%d) %s%s" % (i, "ждут %d" % hungry if hungry > 0 else "сыты", ", худые" if v.get("thin") else ""))
    if pens:
        bits.append("корыта: " + "; ".join(pens))
    return bits


def _last_ask():
    """The routine's last word to the agent that waited for it (brain/asks.jsonl), within 3 hours."""
    path = os.path.join(bot_dir(), "brain", "asks.jsonl")
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 6000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "routine" and time.time() - float(e.get("t", 0)) < 3 * 3600:
            return "%s (%s)" % ((e.get("msg") or "")[:140], _ago(e.get("t")))
    return None


def _reserve_confirmed(rt, ctx):
    """farmmilk.sync_reserve without its write: whether the mod confirms the milking bucket's food reserve."""
    native = ctx.state().get("foodReserve") or {}
    return not native.get("error") and (native.get("keep") or {}).get("woodbucket", 0) >= 16


def _preview(cfg, limit=3):
    """What the yard routine would start now: its own deeds() looked at without acting (no asks, notes, saves or file
    writes). (ready labels, set-aside labels, remarks), or None if the body is not in the world."""
    import farmmilk
    import farmyard
    import routine

    class Dry(farmyard.FarmRoutine):
        def notice(self, key, text):
            self.said.append(text)

        def ask(self, brain, text, important=False):
            self.said.append(text)
            return False

        def note(self, text):
            pass

        def save(self):
            pass

    bot = me()["id"]
    ctx = routine.Ctx(data(), bot, ctl.bots_list())
    if not ctx.body() or not ctx.body().get("pos"):
        return None
    rt = Dry(data(), bot)
    rt.said = []
    real = farmmilk.sync_reserve
    farmmilk.sync_reserve = _reserve_confirmed
    ready, aside = [], []
    try:
        for d in rt.deeds(ctx, cfg):
            if rt.available(d.key):
                if d.label not in ready:
                    ready.append(d.label)
            elif d.label not in aside:
                aside.append(d.label)
            if len(ready) >= limit or len(ready) + len(aside) >= 30:
                break
    except Exception as e:      # noqa: BLE001 — a preview never stops the answer
        rt.said.append("распорядок споткнулся (%s) — скажи админу" % type(e).__name__)
    finally:
        farmmilk.sync_reserve = real
    return ready, aside, rt.said


@handle("farmyard", "[next]", "двор: чем занят распорядок, запасы против плана (сено, молоко, грядки, корыта); "
        "next — что он сделает дальше", who="all", aliases=("хозяйство",), help="""
Обычную работу двора (корм, посев, урожай, сено, дойка, полив, сон) ведёт распорядок сам, без тебя.
  farmyard          — чем он занят, последний итог, запасы против плана, последнее замечание распорядка
  farmyard next     — что он сделает дальше (по его же правилам, на этот момент) и что отложено
Менять план: cropplan (посев), hayplan (сено и луга), milkplan (молоко), feedplan (корм по загонам).
Остановить распорядок на время — python bot.py routine pause 30, снова — routine resume.""")
def h_farmyard(words, kv):
    cfg, board, live = _load(change=False)
    st = _routine()
    s = _state()
    body = s.get("bot") or {}
    fresh = time.time() - float(s.get("ts", 0)) < 60
    she = _female()
    if not st.get("on", True):
        run = "распорядок выключен (routine on — включить)"
    elif time.time() < float(st.get("pausedUntil") or 0):
        run = "распорядок на паузе ещё %d мин" % math.ceil((float(st["pausedUntil"]) - time.time()) / 60)
    else:
        run = "распорядок ведёт двор"
    if not fresh:
        where = "сервер не отвечает"
    elif not body.get("pos"):
        where = "меня нет в мире — двор стоит"
    elif math.dist(body["pos"], cfg["anchor"]) > cfg.get("radius", 100):
        where = "я далеко от двора (%d м) — распорядок ждёт, пока вернусь" % math.dist(body["pos"], cfg["anchor"])
    elif body.get("task"):
        where = ("занята" if she else "занят") + " (%s)" % str(body["task"]).split()[0]
    else:
        where = "свободна" if she else "свободен"
    job = st.get("job") or {}
    cur = job.get("label") or (st.get("current") or {}).get("label")
    if cur:
        where += ("; дело: " if run == "распорядок ведёт двор" else "; последнее дело: ") + cur
    head = _off(live) + "%s; %s" % (run, where)
    if words and _norm(words[0]) in ("next", "дальше", "потом"):
        if not live:
            return head + " — по плану сейчас ничего не делается"
        got = _preview(cfg) if fresh and body.get("pos") else None
        if got is None:
            return head + " — дальше ничего не будет, пока меня не поставят в мир"
        ready, aside, said = got
        line = head + ". Дальше: " + ("; ".join("%d) %s" % (i, t) for i, t in enumerate(ready, 1))
                                      if ready else "дел нет — двор осмотрен")
        if aside:
            line += "; отложено: " + ", ".join(aside)[:160]
        if said:
            line += "\nраспорядок заметил бы: " + said[0][:200]
        return line
    last = (st.get("farmyard") or {}).get("last_receipt") or {}
    line = head
    if last:            # a reply of the mod may run over several lines (an inspect of three blocks): one line here
        line += "; последний итог: %s (%s)" % (" ".join(str(last.get("result") or "").split())[:90], _ago(last.get("at")))
    ask = _last_ask()
    return line + "\n" + "; ".join(_stock_bits(cfg, st)) + ("; замечание: " + " ".join(ask.split()) if ask else "")


# ---- cropplan: what to sow, how many beds ----

def _crop(word):
    w = _norm(word)
    w = w[6:] if w.startswith("seeds-") else w
    for code, (ru, _, _) in CROPS.items():
        if w in (code, _norm(ru)):
            return code
    return CROP_FORMS.get(w)


def _ru(code):
    return CROPS.get(code, (code,))[0]


def _seeds(cfg, st):
    """Seeds per crop: the seed store (the census, else the routine's last look) plus the bag; None if unknown."""
    items = _census(cfg["seed_store"])[0] if cfg.get("seed_store") else None
    if items is None:
        items = _obs(st, "yard-seed-stock")[0]
    if items is None:
        return None
    out = {}
    for c, n in list(items.items()) + list(_carried().items()):
        if c.startswith("seeds-"):
            out[c[6:]] = out.get(c[6:], 0) + n
    return out


def _crop_line(cfg, st):
    targets = cfg.get("crop_targets") or {}
    crops = [c.get("name") for c in cfg.get("crops") or []]
    field, t = _obs(st, "yard-field-look")
    have = (field or {}).get("crops") or {}
    if targets:
        plan = ", ".join("%s %d/%d" % (_ru(c), have.get(c, 0), targets[c]) for c in crops if targets.get(c))
        line = "посев по плану (растёт/цель): " + (plan or "пусто — не сею")
    elif crops:
        line = "сею по почве (каждой грядке — что ей лучше): " + ", ".join(_ru(c) for c in crops)
    else:
        line = "посев выключен: культур в плане нет"
    extra = [c for c in have if have[c] and not targets.get(c) and (targets or c not in crops)]
    if extra:
        line += "; растёт вне плана: " + ", ".join("%s %d" % (_ru(c), have[c]) for c in extra)
    if field:
        line += "; пустых %d из %d (осмотр %s)" % (field.get("empty", 0), field.get("beds", 0), _ago(t))
    line += "; порог почвы %s" % cfg.get("sow_min_nutrient", 20)
    seeds = _seeds(cfg, st)
    if seeds is not None and crops:
        line += "; семена: " + ", ".join("%s %d" % (_ru(c), seeds.get(c, 0)) for c in crops)
    import farmyard
    w = read_json(os.path.join(data(), "admin-players.json"), {})
    if time.time() - float(w.get("ts", 0)) < 60:
        wait = [_ru(c.get("name")) for c in cfg.get("crops") or [] if not farmyard.sow_weather(data(), cfg, c)]
        if wait:
            line += "; ждут погоды (прогноз на 5 дней не подходит): " + ", ".join(wait)
    return line


@handle("cropplan", "[культура=грядок …] [first=культура] [floor=N] ['почему']",
        "план посева: сколько грядок под каждую культуру, какую сеять первой, порог питания почвы", who="all",
        aliases=("посевы",), help="""
Распорядок сеет сам по этому плану: семена берёт в амбаре, сеет только при хорошем прогнозе на 5 дней и только на грядки,
где нужного культуре вещества (N/P/K) больше порога; растущее засчитывается в план.
  cropplan                                   — план, сколько растёт, пустые грядки, семена, кому сейчас холодно
  cropplan лён=108 рожь=47 лук=12            — грядок под культуру (0 — больше не сеять её; растущее остаётся)
  cropplan first=лён                         — лён сеять первым
  cropplan floor=35                          — порог почвы: не сеять, если вещества 35 и меньше (0–100, обычно 20)
  cropplan репа=20 'хозяин просил репу'      — в кавычках — почему (запомнится в плане)
Культуры: лён, рожь, лук, репа, морковь, капуста, полба, пастернак, тыква, рис, фенхель, соя, подсолнечник, амарант…""")
def h_cropplan(words, kv):
    cfg, board, live = _load(change=bool(words or kv))
    st = _routine()
    if not words and not kv:
        return _off(live) + _crop_line(cfg, st)
    new = copy.deepcopy(cfg)
    targeted = bool(new.get("crop_targets"))
    targets = dict(new["crop_targets"]) if targeted else {}
    order = [c.get("name") for c in new.get("crops") or []]
    field = _obs(st, "yard-field-look")[0] or {}
    a = new["area"]
    cap = field.get("beds") or (abs(a[2] - a[0]) + 1) * (abs(a[3] - a[1]) + 1)
    pairs, reason, sets, first = list(kv.items()), [], [], None
    i = 0
    while i < len(words):       # «лён 108» as words; anything else is the reason (a quoted line)
        w = str(words[i])
        if _crop(w):
            if i + 1 < len(words) and _num(words[i + 1]) is not None:
                pairs.append((w, _num(words[i + 1])))
                i += 2
                continue
            raise Fail("%s — сколько грядок? cropplan %s=N" % (_ru(_crop(w)), _ru(_crop(w))))
        reason.append(w)
        i += 1
    crops_set = False
    for k, v in pairs:
        if k in ("why", "почему"):
            reason.append(str(v))
            continue
        if k in ("floor", "порог"):
            n = _num(v)
            if n is None or not 0 <= n <= 100:
                raise Fail("порог почвы — число от 0 до 100 (сейчас %s)" % cfg.get("sow_min_nutrient", 20))
            new["sow_min_nutrient"] = n
            sets.append("порог %s" % n)
            continue
        if k in ("first", "первой", "первым"):
            first = _crop(v)
            if not first:
                raise Fail("не знаю культуру «%s»" % v)
            continue
        code = _crop(k)
        if not code:
            raise Fail("не знаю культуру «%s»: лён, рожь, лук, репа, морковь, капуста, полба, пастернак, тыква, рис…" % k)
        n = _num(v)
        if not isinstance(n, int) or n < 0:
            raise Fail("%s: число грядок — целое от 0" % _ru(code))
        if n > cap:
            raise Fail("%s: %d — больше, чем грядок (%d)" % (_ru(code), n, cap))
        targets[code] = n
        crops_set = True
        sets.append("%s %d" % (_ru(code), n))
        if n and code not in order:
            order.append(code)
    if first:
        if first not in order or (crops_set or targeted) and not targets.get(first):
            raise Fail("%s нет в плане — сначала %s=N" % (_ru(first), _ru(first)))
        order.remove(first)
        order.insert(0, first)
        sets.append("первой %s" % _ru(first))
    old = {c.get("name"): c for c in cfg.get("crops") or []}
    if crops_set:
        # A count for any crop: the plan goes by counts (targeted sowing); a crop without one is not sown.
        order = [c for c in order if targets.get(c)]
        new["crop_targets"] = {c: targets[c] for c in order}
        new["crops"] = [old.get(c) or {"name": c, "cold": CROPS[c][1], "heat": CROPS[c][2]} for c in order]
    elif first:
        new["crops"] = [old[c] for c in order]
        if targeted:
            new["crop_targets"] = {c: targets[c] for c in order if c in targets}
    if reason:
        new["crop_plan_reason"] = " ".join(reason)[:300]
    if not sets and not reason:
        raise Fail("что поменять? cropplan лён=108 | first=лён | floor=35")
    _save(new, board, "посев: " + ", ".join(sets or ["почему: " + " ".join(reason)[:80]]))
    warn = []
    total = sum((new.get("crop_targets") or {}).values())
    if total > cap:
        # Which crops get the beds: the routine sows them in the plan's order (e492: лён 108 + рожь 47 + лук 12 +
        # морковь 3 = 170 on 161 beds — the last ones never get any).
        left, fits = cap, []
        for c, n in (new.get("crop_targets") or {}).items():
            got = min(n, left)
            left -= got
            if n:
                fits.append("%s %d%s" % (_ru(c), got, "" if got == n else " из %d" % n))
        warn.append("в плане %d грядок, а их %d — лишнее не посеется; по порядку посева хватит: %s" % (
            total, cap, ", ".join(fits)))
    seeds = _seeds(new, st)
    if seeds is not None:
        none = [_ru(c) for c in new.get("crop_targets") or {} if not seeds.get(c)]
        if none:
            warn.append("семян нет: " + ", ".join(none))
    return "записано (%s). %s%s" % (", ".join(sets) or "почему", _crop_line(new, st),
                                    ("; внимание: " + "; ".join(warn)) if warn else "")


# ---- hayplan: the hay reserve and the meadows ----

def _meadow_list(cfg):
    """[(entry, active)] in the order shown: the active meadows (or the legacy single one), then the parked ones."""
    active = cfg.get("meadows") if isinstance(cfg.get("meadows"), list) and cfg.get("meadows") else None
    if active is None:
        active = [{"pos": cfg["meadow"], "legacy": True}] if cfg.get("meadow") else []
    out = [(e, True) for e in active] + [(e, False) for e in cfg.get("meadows_off") or []]
    lone = cfg.get("meadow_off")
    if lone and not any([math.floor(v) for v in e["pos"]] == [math.floor(v) for v in lone] for e, _ in out):
        out.append(({"pos": lone, "legacy": True}, False))
    return out


def _meadow_key(pos):
    return "yard-hay-mow-" + "-".join(str(v) for v in pos)


MOW_R = 12          # farmmeadows: mow r=12 round the meadow's point


def _beds_within(cfg, pos, r=MOW_R + 0.5):
    """Whether the scythe's circle round pos reaches the garden's beds (the profile's area): a scythe leaves eaten grass
    that no seed goes into, so the beds are weeded by digging (farmweeds), never mowed."""
    a = cfg["area"]
    dx = max(min(a[0], a[2]) - pos[0], 0, pos[0] - max(a[0], a[2]))
    dz = max(min(a[1], a[3]) - pos[2], 0, pos[2] - max(a[1], a[3]))
    return math.hypot(dx, dz) <= r


def _hay_line(cfg, st):
    # Where the barn is, and the loose grass in it as hay (13.10: Аве took the village's store for «the barn» and told
    # the player «в амбаре 11 снопов из 64» from days-old memory, while 620 dry grass lay in her own barn's upper crate).
    bales, loose = _hay_have(cfg, st)
    target = cfg.get("hay_target", 16)
    where = "в амбаре у огорода (ящик сена %s)" % " ".join(str(v) for v in cfg["hay_store"]) if cfg.get("hay_store") else "в амбаре"
    if bales is None:
        line = "сено: ? снопов %s, цель %d" % (where, target)
    elif loose >= 8:
        line = "сено: %d снопов %s и сухой травы %d рядом (≈%d снопов: 8 травы — сноп, распорядок свяжет) — всего ≈%d, цель %d" % (
            bales, where, loose, loose // 8, bales + loose // 8, target)
    else:
        line = "сено: %d снопов %s, цель %d" % (bales, where, target)
    line += " (цель меняет hayplan N)"
    fy = st.get("farmyard") or {}
    mowed = "косила" if _female() else "косил"
    parts = []
    for i, (e, on) in enumerate(_meadow_list(cfg), 1):
        key = "yard-hay-mow" if e.get("legacy") else _meadow_key(e["pos"])
        bit = "%d) %s%s" % (i, _xz(e["pos"]), " (свой путь)" if e.get("path") else "")
        if not on:
            bit += " — выкл"
        else:
            done = (fy.get("completed") or {}).get(key)
            bit += (" — %s %s" % (mowed, _ago(done))) if done else " — ещё не " + mowed
            left = float((st.get("aside") or {}).get(key, 0)) - time.time()
            if left > 60:
                bit += ", отдыхает ещё %d мин" % math.ceil(left / 60)
        parts.append(bit)
    if cfg.get("hay_target", 16) <= 0:
        line += " (сено не заготавливаю)"
    import farmmeadows
    own = farmmeadows.found(st)
    found = ("; луга, найденные распорядком: " + ", ".join("%s (%d пучков)" % (_xz([f["x"], 0, f["z"]]), int(f.get("n") or 0))
                                                         for f in own[:6])) if own else ""
    probing = "; кончатся луга — распорядок сам ищет новые вокруг двора" if cfg.get("hay_target", 16) > 0 else ""
    return line + "; луга: " + ("; ".join(parts) if parts else "нет") + found + probing


@handle("hayplan", "[цель] | add here|x,z | off N | on N",
        "сено: сколько снопов держать в амбаре и на каких лугах косить", who="all", aliases=("сено",), help="""
Распорядок сам косит траву на лугах по очереди (луг потом отдыхает 15–30 мин), вяжет снопы и носит их в амбар, пока снопов
меньше цели; сеном кормит загоны.
  hayplan              — сколько сена, цель, луга (номера, когда косила)
  hayplan 64           — держать 64 снопа (0 — сено не заготавливать)
  hayplan add here     — новый луг там, где я стою (или add x,z); путь туда проверит сама ходьба
  hayplan off 2        — на 2-м лугу больше не косить (хозяин не велел, трава кончилась); путь к нему сохранится
  hayplan on 2         — снова косить там""")
def h_hayplan(words, kv):
    cfg, board, live = _load(change=bool(words or kv))
    st = _routine()
    if not words and not kv:
        return _off(live) + _hay_line(cfg, st)
    new = copy.deepcopy(cfg)
    w0 = _norm(words[0]) if words else ""
    target = kv.get("target", kv.get("цель"))
    if target is None and len(words) == 1 and _num(words[0]) is not None:
        target = words[0]
    if target is not None:
        n = _num(target)
        if not isinstance(n, int) or not 0 <= n <= 1000:
            raise Fail("цель сена — целое число снопов от 0 до 1000")
        new["hay_target"] = n
        what = "цель сена %d" % n
    elif w0 in ("add", "добавить", "новый"):
        import farmmeadows
        pos = _point(words[1:], kv, new, board, vessel=False)
        listed = _meadow_list(new)
        if any([math.floor(v) for v in e["pos"]] == pos for e, _ in listed):
            raise Fail("этот луг уже в списке (hayplan — номера, on N — включить)")
        if _beds_within(new, pos):
            raise Fail("луг %s слишком близко к грядкам: коса берёт 12 м вокруг и испортит их (скошенная трава на грядке "
                       "не даёт сеять) — выбери место дальше от огорода" % _xz(pos))
        if not isinstance(new.get("meadows"), list) or not new.get("meadows"):
            new["meadows"] = [{"pos": e["pos"]} for e, on in listed if on]
        if len(new["meadows"]) >= 16:
            raise Fail("лугов уже 16 — выключи ненужный (off N)")
        new["meadows"].append({"pos": pos})
        if _meadow_key(pos) not in [k for k, _ in farmmeadows.patches(new)]:
            raise Fail("луг %s слишком далеко: не дальше %d м от середины двора" % (_xz(pos), new.get("radius", 100) - 12))
        what = "луг %s добавлен" % _xz(pos)
    elif w0 in ("off", "выкл", "on", "вкл"):
        if len(words) < 2 or not str(words[1]).isdigit():
            raise Fail("какой луг? hayplan %s N (номера — в hayplan)" % words[0])
        listed = _meadow_list(new)
        k = int(words[1])
        if not 1 <= k <= len(listed):
            raise Fail("нет луга %d (их %d)" % (k, len(listed)))
        entry, on = listed[k - 1]
        if w0 in ("off", "выкл"):
            if not on:
                raise Fail("луг %d уже выключен" % k)
            if entry.get("legacy"):
                new["meadow_off"] = new.pop("meadow")
            else:
                new["meadows"] = [e for e in new["meadows"] if e is not entry]
                new.setdefault("meadows_off", []).append(entry)
                if not new["meadows"] and new.get("meadow"):
                    new["meadow_off"] = new.pop("meadow")       # else the routine falls back to the legacy meadow
            what = "луг %s выключен" % _xz(entry["pos"])
        else:
            if on:
                raise Fail("луг %d и так включён" % k)
            if entry.get("legacy"):
                new.pop("meadow_off", None)
                entry = {"pos": entry["pos"]}
            else:
                new["meadows_off"] = [e for e in new["meadows_off"] if e is not entry]
                if not new["meadows_off"]:
                    del new["meadows_off"]
            if not isinstance(new.get("meadows"), list):
                new["meadows"] = []
            new["meadows"].append(entry)
            what = "луг %s снова включён" % _xz(entry["pos"])
    else:
        raise Fail("hayplan [цель] | add here|x,z | off N | on N")
    _save(new, board, what)
    return "записано: %s. %s" % (what, _hay_line(new, st))


# ---- milkplan: the milk reserve and its vessels ----

def _milk_line(cfg, st):
    m = cfg.get("milking")
    if not isinstance(m, dict):
        return "дойки в плане нет (загон, выход и сосуды заводит админ)"
    v, t = _obs(st, "yard-milk-stock")
    facts = {tuple(s.get("pos") or []): s for s in (v or {}).get("stores") or []}
    stores = []
    for i, s in enumerate(m.get("stores") or [], 1):
        f = facts.get(tuple(s.get("pos") or []))
        kind = _census(s["pos"])[2]
        what = "бочка" if (f or {}).get("type") == "barrel" else {"storagevessel": "кувшин", "crate": "ящик",
                                                                   "chest": "сундук"}.get(kind, "сосуд")
        if f is None:
            got = "ещё не считано"
        elif not f.get("available"):
            got = "недоступно (%s)" % (f.get("reason") or "?")
        else:
            got = "%s л" % _n(f.get("milkLitres") or 0)
            if f.get("type") == "barrel":
                got += ", места %s л" % _n(f.get("freeLitres") or 0)
        stores.append("%d) %s %s, %s: %s" % (i, what, _xyz(s["pos"]), ROUTE_RU.get(s.get("route"), s.get("route")), got))
    head = "дойка %s, цель %s л" % ("включена" if m.get("enabled") is True else "выключена", _n(m.get("target_litres", 10)))
    if v:
        total = sum(f.get("milkLitres") or 0 for f in facts.values() if f.get("available"))
        head += "; в запасе %s л (учёт %s)" % (_n(total), _ago(t))
    return head + "; хранилища: " + "; ".join(stores)


@handle("milkplan", "[on|off] [литры] | add x,y,z|store N | drop N",
        "молоко: доить ли, сколько литров держать, куда наливать (бочка, сосуды в погребе)", who="all",
        aliases=("дойка",), help="""
Распорядок сам доит готовых домашних самок, пока молока в хранилищах меньше цели, и уносит надоенное в прохладный запас
(ведро — в сосуд, молоко — в открытую пустую или молочную бочку); перед каждой дойкой пересчитывает запас.
  milkplan                  — включена ли дойка, сколько молока и где
  milkplan off | on         — перестать доить / снова доить
  milkplan 15               — держать 15 л (1–100)
  milkplan add 511804,107,511727   — ещё хранилище (бочка, сосуд): путь к нему распорядок берёт свой (погреб, амбар,
                              дом); бочку и место в ней он проверит при следующем учёте молока (до 5 мин)
  milkplan add store 3      — склад №3 с доски — хранилище молока
  milkplan drop 2           — 2-е хранилище больше не использовать""")
def h_milkplan(words, kv):
    import farmmilk
    cfg, board, live = _load(change=bool(words or kv))
    st = _routine()
    if not words and not kv:
        return _off(live) + _milk_line(cfg, st)
    new = copy.deepcopy(cfg)
    m = new.get("milking")
    if not isinstance(m, dict):
        raise Fail("дойки в плане двора нет: загон, выход и сосуды заводит админ")
    w = [_norm(x) for x in words]
    did, stores_changed = [], False
    if w and w[0] in ("add", "добавить"):
        pos = _point(words[1:], kv, new, board, vessel=True)
        if any([math.floor(v) for v in s.get("pos") or []] == pos for s in m.get("stores") or []):
            raise Fail("это хранилище уже в списке")
        route = _route_for(new, pos)
        if not route:
            raise Fail("к %s нет проверенного пути двора (погреб, амбар, дом) — туда молоко не ношу" % _xyz(pos))
        if len(m.get("stores") or []) >= 8:
            raise Fail("хранилищ уже 8 — убери ненужное (drop N)")
        m.setdefault("stores", []).append({"pos": pos, "route": route})
        did.append("хранилище %s (%s)" % (_xyz(pos), ROUTE_RU.get(route, route)))
        stores_changed = True
    elif w and w[0] in ("drop", "убрать", "rm"):
        if len(w) < 2 or not w[1].isdigit() or not 1 <= int(w[1]) <= len(m.get("stores") or []):
            raise Fail("какое? milkplan drop N (номера — в milkplan)")
        if len(m["stores"]) == 1:
            raise Fail("это последнее хранилище — без него дойка не работает (milkplan off — перестать доить)")
        gone = m["stores"].pop(int(w[1]) - 1)
        did.append("хранилище %s убрано" % _xyz(gone["pos"]))
        stores_changed = True
    else:
        target = kv.get("target", kv.get("litres", kv.get("литров")))
        for x in w:
            if x in ("on", "вкл", "да"):
                m["enabled"] = True
                did.append("доить")
            elif x in ("off", "выкл", "нет"):
                m["enabled"] = False
                did.append("не доить")
            elif _num(x) is not None and target is None:
                target = x
            elif x not in ("л", "литров", "литра"):
                raise Fail("milkplan [on|off] [литры] | add x,y,z | drop N")
        if target is not None:
            n = _num(target)
            if n is None or not 0 < n <= 100:
                raise Fail("цель молока — литры от 1 до 100")
            m["target_litres"] = n
            did.append("цель %s л" % _n(n))
    if not did:
        raise Fail("milkplan [on|off] [литры] | add x,y,z | drop N")
    if m.get("enabled") is True or stores_changed:
        probe = copy.deepcopy(new)
        probe["milking"]["enabled"] = True
        if farmmilk.config(probe) is None:
            raise Fail("дойка с этим не проходит проверку (farmmilk.config: место дальше от двора, чем можно) — не записано")
    _save(new, board, "молоко: " + ", ".join(did))
    note = (" Новое хранилище распорядок проверит при следующем учёте молока (до 5 мин); до этого новую дойку "
            "не начнёт.") if stores_changed and w[0] in ("add", "добавить") else ""
    return "записано: %s.%s %s" % (", ".join(did), note, _milk_line(new, st))


# ---- feedplan: what each pen's trough gets first ----

def _feed_code(word):
    w = _norm(word)
    if w in FEED_WORDS:
        return FEED_WORDS[w]
    w = w.removeprefix("game:")
    return w if re.fullmatch(r"[a-z][a-z0-9-]*", w) else None


def _find_feed(feeds, word):
    code = _feed_code(word)
    if not code:
        return None
    for i, f in enumerate(feeds):
        what = str(f.get("what") or "")
        if what and (what == code or what.startswith(code) or code.startswith(what)):
            return i
    return None


def _feed_ru(f):
    return FEED_RU.get(f.get("what"), f.get("what"))


def _feed_entry(cfg, board, food, kv):
    """A feed for a pen: its code and portion, and with store=N the board's store it is fetched from (with the yard's
    tested route there, as the profile's own feeds have)."""
    code = _feed_code(food)
    if not code or not FEEDABLE.match(code):
        raise Fail("«%s» — не корм для корыта (сено, сухая трава, овощи, зерно)" % food)
    entry = {"what": code, "per_portion": 1 if code.startswith("hay-") else 8 if code == "drygrass" else 2}
    sid = kv.get("store", kv.get("склад"))
    if sid is not None:
        s = next((s for s in board.get("stores") or [] if s.get("id") == _num(sid)), None)
        if not s:
            raise Fail("на доске нет склада %s" % sid)
        if math.dist(s["pos"], cfg["anchor"]) > cfg.get("radius", 100):
            raise Fail("склад %s далеко от двора" % sid)
        entry["store"] = [int(v) for v in s["pos"]]
        route = _route_for(cfg, entry["store"])
        if route and not (route == "barn" and entry["store"] == cfg.get("hay_store")):
            entry["route"] = route
    return entry


def _new_pen(cfg, board, words, kv):
    """A trough the yard has not cared for (the hens' corner): one feed to start with; the routine's look finds out who eats
    there and how much (no trough there: its look fails and the agent hears of it)."""
    w = [str(x) for x in words]
    if not w or not re.fullmatch(r"-?\d+,-?\d+,-?\d+", w[0]):
        raise Fail("feedplan newpen x,y,z <корм> [кого=кур] [store=N] — x,y,z самого корыта")
    pos = [int(v) for v in w[0].split(",")]
    new = copy.deepcopy(cfg)
    pens = new.setdefault("pens", [])
    if math.dist(pos, new["anchor"]) > new.get("radius", 100):
        raise Fail("корыто %s далеко от двора" % _xyz(pos))
    if any(math.dist(p.get("pos") or [0, 0, 0], pos) < 1.5 for p in pens):
        raise Fail("у этого корыта загон уже есть (feedplan — список)")
    rest = w[1:]
    two = " ".join(rest[:2])
    food = two if len(rest) > 1 and _norm(two) in FEED_WORDS else (rest[0] if rest else "")
    if not food:
        raise Fail("чем кормить? feedplan newpen x,y,z <корм>")
    name = kv.get("кого", kv.get("name")) or " ".join(rest[len(food.split()):]) or "корыта у %s" % _xz(pos)
    entry = _feed_entry(new, board, food, kv)
    pens.append({"id": "pen-%d-%d-%d" % tuple(pos), "name": str(name)[:60], "pos": pos, "batch": 4, "feeds": [entry]})
    what = "новый загон %d) %s у %s: %s" % (len(pens), name, _xz(pos), _feed_text(new, entry))
    _save(new, board, "корм: " + what)
    return "записано: %s. Распорядок осмотрит его при обходе (кто ест, сколько хотят); нет там корыта — скажет." % what


def _pen(cfg, word):
    pens = cfg.get("pens") or []
    w = _norm(word)
    if w.isdigit():
        if 1 <= int(w) <= len(pens):
            return pens[int(w) - 1]
        raise Fail("нет загона %s (их %d)" % (w, len(pens)))
    exact = [p for p in pens if _norm(p.get("id", "")) == w]
    if exact:
        return exact[0]
    stem = w[:4]
    found = [p for p in pens if len(stem) >= 3 and (stem in _norm(p.get("name", "")) or stem in _norm(p.get("id", "")))]
    if len(found) > 1:
        raise Fail("уточни загон: " + "; ".join("%d) %s" % (pens.index(p) + 1, p.get("name")) for p in found))
    return found[0] if found else None


def _feed_text(cfg, f):
    bit = _feed_ru(f)
    if f.get("store"):
        route = f.get("route") or ("barn" if f["store"] == cfg.get("hay_store") else None)
        bit += " (%s)" % (ROUTE_RU.get(route, route) if route else "склад " + _xz(f["store"]))
    else:
        bit += " (из сумки)"
    if f.get("emergency"):
        bit += " только худым"
    return bit


def _pen_line(cfg, st, i, pen):
    line = "%d) %s: %s" % (i, pen.get("name") or pen.get("id"),
                           " → ".join(_feed_text(cfg, f) for f in pen.get("feeds") or []) or "ничего не даю")
    if pen.get("feeds_off"):
        line += " [не даю: %s]" % ", ".join(_feed_ru(f) for f in pen["feeds_off"])
    v, t = _obs(st, "yard-look-" + str(pen.get("id")))
    if v is not None:
        if not v.get("animals"):
            line += " — у корыта никого (%s)" % _ago(t)
        else:
            line += " — хотят %d, в корыте %d%s (%s)" % (v.get("want", 0), v.get("have", 0),
                                                       ", худые" if v.get("thin") else "", _ago(t))
    return line


@handle("feedplan", "[загон [корм first|thin|always|off|on|add]] | newpen x,y,z корм",
        "корм: чем кормить каждый загон в первую очередь, что давать только худым; новое корыто", who="all",
        aliases=("кормление",), help="""
Распорядок сам осматривает загоны и кладёт в корыто столько, сколько животным нужно сейчас, по порядку кормов загона:
первый корм, который есть в сумке (или на его складе), идёт в дело; «только худым» — лишь когда животные худеют.
  feedplan                       — загоны (номера), их корма по порядку, сколько хотят
  feedplan 3 лук first           — загону 3 (свиньи) сначала лук
  feedplan свиньи лук thin       — лук свиньям только худым;  always — всегда
  feedplan 1 лук off             — загону 1 лук не давать;  on — снова давать
  feedplan 3 капуста add store=2 — новый корм загону: со склада №2 доски (без store= — только из сумки)
  feedplan newpen 511823,115,511740 рожь кого=кур   — новое корыто (x,y,z корыта) в обход двора
  feedplan 5 forget              — забыть корыто, добавленное через newpen (хозяйские загоны не убираются)
Корма: сено, сухая трава, лук, репа, капуста, морковь, пастернак, тыква, рожь, полба (или код предмета).
Что едят животные и что берёт корыто, проверяет игра: неподходящий корм не ляжет, распорядок скажет.""")
def h_feedplan(words, kv):
    cfg, board, live = _load(change=len(words) > 1 or bool(kv))
    st = _routine()
    pens = cfg.get("pens") or []
    if words and _norm(words[0]) in ("newpen", "новое", "новый"):
        return _new_pen(cfg, board, words[1:], kv)
    if not pens:
        raise Fail("загонов в плане двора нет (feedplan newpen x,y,z корм — завести)")
    if not words:
        return _off(live) + "; ".join(_pen_line(cfg, st, i, p) for i, p in enumerate(pens, 1))
    pen = _pen(cfg, words[0])
    if pen is None:
        raise Fail("не знаю загон «%s»: %s" % (words[0], "; ".join("%d) %s" % (i, p.get("name"))
                                                                for i, p in enumerate(pens, 1))))
    i = pens.index(pen) + 1
    rest = [str(x) for x in words[1:]]
    if not rest and not kv:
        return _off(live) + _pen_line(cfg, st, i, pen)
    if rest and _norm(rest[0]) in ("forget", "забыть"):
        if not str(pen.get("id", "")).startswith("pen-"):
            raise Fail("загон %d — хозяйский, его не убираю; корма выключаются: feedplan %d <корм> off" % (i, i))
        new = copy.deepcopy(cfg)
        new["pens"].pop(i - 1)
        _save(new, board, "корм: забыт загон %s" % pen.get("name"))
        return "записано: корыто %d) %s больше не обхожу." % (i, pen.get("name"))
    said = {FEED_ACTIONS[_norm(x)] for x in rest if _norm(x) in FEED_ACTIONS}
    action = next((a for a in ACTION_ORDER if a in said), None)
    food = " ".join(x for x in rest if _norm(x) not in FEED_ACTIONS and _norm(x) not in FILLER)
    if not action or not food:
        raise Fail("feedplan <загон> <корм> first|thin|always|off|on|add")
    new = copy.deepcopy(cfg)
    p = new["pens"][i - 1]
    feeds = p.setdefault("feeds", [])
    if action == "add":
        entry = _feed_entry(new, board, food, kv)
        code = entry["what"]
        if _find_feed(feeds, code) is not None:
            raise Fail("%s уже в кормах загона %d" % (FEED_RU.get(code, code), i))
        if _find_feed(p.get("feeds_off") or [], code) is not None:
            raise Fail("%s у загона %d выключен — feedplan %d %s on" % (FEED_RU.get(code, code), i, i, food))
        feeds.append(entry)
        what = "загону %d новый корм: %s" % (i, _feed_text(new, entry))
    elif action == "on":
        j = _find_feed(p.get("feeds_off") or [], food)
        if j is None:
            raise Fail("«%s» у загона %d не выключен" % (food, i))
        feeds.append(p["feeds_off"].pop(j))
        if not p["feeds_off"]:
            del p["feeds_off"]
        what = "загону %d снова %s" % (i, _feed_ru(feeds[-1]))
    else:
        j = _find_feed(feeds, food)
        if j is None:
            raise Fail("у загона %d нет корма «%s» (есть: %s)" % (i, food, ", ".join(_feed_ru(f) for f in feeds) or "—"))
        f = feeds[j]
        if action == "first":
            feeds.insert(0, feeds.pop(j))
            what = "загону %d сначала %s" % (i, _feed_ru(f))
        elif action == "thin":
            f["emergency"] = True
            what = "загону %d %s только худым" % (i, _feed_ru(f))
        elif action == "always":
            f.pop("emergency", None)
            what = "загону %d %s всегда" % (i, _feed_ru(f))
        else:
            p.setdefault("feeds_off", []).append(feeds.pop(j))
            what = "загону %d %s не давать" % (i, _feed_ru(f))
    _save(new, board, "корм: " + what)
    left = "" if p.get("feeds") else " Кормов у загона не осталось — его больше не кормлю."
    return "записано: %s.%s %s" % (what, left, _pen_line(new, st, i, p))


# ---- the think tree's checks of the yard (thinktree.py): read only, every half minute, no model ----
#
# The routine works the yard by itself. These look for the few forks where it stops and says nothing: beds the plan leaves
# empty, hay short while no meadow gives grass, a pen whose every feed is gone. Files only: the profile, the routine's own
# looks (brain/routine.json), the census of stores, the forecast. A check reads with view.data, never the env.

IDLE_BEDS = 6           # empty beds worth a word
FOOD_RX = items.FOOD_FARM      # farmyard.deeds' «edible»


def _yard(view):
    """(profile, routine state) of a yard its routine works now: on, not paused, the body in the world. Else None: a check
    speaks only of a yard that is being worked (a bot the owner paused wakes nobody)."""
    def read():
        import farmyard
        cfg = farmyard.profile(view.data, view.bot)
        if not cfg:
            return None
        st = ctl.read_json(os.path.join(view.data, "claudebots", str(view.bot), "brain", "routine.json")) or {}
        if not st.get("on", True) or time.time() < float(st.get("pausedUntil") or 0):
            return None
        s = view.state()
        if not (s.get("bot") or {}).get("pos") or time.time() - float(s.get("ts", 0)) > 120:
            return None
        return cfg, st
    return view._get("farmyard", read)


def _vstock(view, pos, st, key, fresh=1800):
    """Items of the store at pos: the census if fresh, else the routine's own last look at it (an hour); None: unknown."""
    import stocks
    census = view._get("census", lambda: stocks.census(view.data) or {})
    items, t, _ = _census_at(census, pos)
    if items is not None and time.time() - float(t or 0) <= fresh:
        return items
    v, at = _obs(st, key)
    return v if v is not None and time.time() - float(at or 0) <= 3600 else None


def _store_key(pos):
    return "yard-stock-" + "-".join(str(int(v)) for v in pos)


@check("yard-beds", "Грядки пустуют", who=WHO, cooldown=180, prio=4)
def c_yard_beds(view):
    """Empty beds the routine will not sow by itself: the plan's counts are reached, the plan's crops have no seeds, or the
    5-day forecast suits none of them while another crop with seeds would grow now. What to sow (or to let the soil rest)
    is the model's: cropplan."""
    import farmyard
    got = _yard(view)
    if not got:
        return None
    cfg, st = got
    plan = [c for c in cfg.get("crops") or [] if isinstance(c, dict) and c.get("name")]
    if not plan:
        return None                 # sowing switched off on purpose
    field, at = _obs(st, "yard-field-look")
    if not field or "crops" not in field or time.time() - float(at or 0) > 3600:
        return None
    empty = int(field.get("empty") or 0)
    if empty < IDLE_BEDS:
        return None
    weather = ctl.read_json(os.path.join(view.data, "admin-players.json")) or {}
    if time.time() - float(weather.get("ts", 0)) > 60:
        return None                 # no fresh forecast: the routine does not sow either, and there is nothing to go by
    stock = _vstock(view, cfg["seed_store"], st, "yard-seed-stock") if cfg.get("seed_store") else None
    seeds = None
    if stock is not None:
        seeds = {}
        for c, n in list(stock.items()) + list(view.bag.items()):
            if c.startswith("seeds-"):
                seeds[c[6:]] = seeds.get(c[6:], 0) + n
    targets = cfg.get("crop_targets") or {}
    grown = field.get("crops") or {}
    left = [c for c in plan if not targets or (isinstance(targets.get(c["name"]), int)
                                               and targets[c["name"]] > grown.get(c["name"], 0))]
    warm = [c for c in left if farmyard.sow_weather(view.data, cfg, c)]
    if any(seeds is None or seeds.get(c["name"], 0) > 0 for c in warm):
        return None                 # the routine sows them itself
    names = {c["name"] for c in plan}
    other = sorted(((n, code) for code, n in (seeds or {}).items() if code in CROPS and code not in names and n > 0
                    and farmyard.sow_weather(view.data, cfg, {"name": code, "cold": CROPS[code][1], "heat": CROPS[code][2]})),
                   reverse=True)[:2]
    options = ["cropplan %s=%d" % (_ru(code), grown.get(code, 0) + min(empty, n)) for n, code in other]
    if warm:
        what = ", ".join(_ru(c["name"]) for c in warm)
        text = "%d грядок пустуют, а семян по плану нет: %s" % (empty, what)
        options.append("tell player=%s 'нужны семена: %s'" % (cfg.get("owner") or "хозяин", what))
        reason = "seeds"
    elif not options:
        return None                 # nothing would grow now: the beds wait for the season, there is no choice to make
    elif not left:
        text = "план посева выполнен (%s), а %d грядок пустуют" % (
            ", ".join("%s %d/%d" % (_ru(c), grown.get(c, 0), n) for c, n in targets.items()), empty)
        reason = "done"
    else:
        text = "%d грядок пустуют: %s сейчас не сеются — прогноз на 5 дней не подходит" % (
            empty, ", ".join(_ru(c["name"]) for c in left))
        reason = "season"
    if other:
        text += "; семена есть: " + ", ".join("%s %d" % (_ru(code), n) for n, code in other)
    return Finding(text, key="%s:%s:%s" % (reason, ",".join(sorted(c["name"] for c in left)),
                                           ",".join(code for _, code in other)), options=options)


@check("yard-hay", "Сена мало, а косить негде", who=WHO, cooldown=120, prio=5)
def c_yard_hay(view):
    """Hay below the reserve, no dry grass to bind, and every meadow mowed bare or out of reach (or none on): the routine
    just waits for the grass to grow back. Another meadow or a smaller reserve is the model's: hayplan."""
    import farmmeadows
    got = _yard(view)
    if not got:
        return None
    cfg, st = got
    target = cfg.get("hay_target", 16)
    if isinstance(target, bool) or not isinstance(target, int) or target <= 0 or not cfg.get("hay_store"):
        return None
    stock = _vstock(view, cfg["hay_store"], st, "yard-hay-stock")
    if stock is None:
        return None
    have = sum(n for c, n in stock.items() if c.startswith("hay-normal")) + view.has("hay-normal")
    if have >= target or view.bag.get("drygrass", 0) >= 8:
        return None
    now = time.time()
    fy = st.get("farmyard") or {}
    done, aside, fails = fy.get("completed") or {}, st.get("aside") or {}, st.get("fails") or {}
    keys = [k for k, _ in farmmeadows.patches(cfg)] if cfg.get("meadows") else (["yard-hay-mow"] if cfg.get("meadow") else [])
    why = {}
    for k in keys:
        rest, cut = float(aside.get(k, 0)), float(done.get(k, 0))
        if int(fails.get(k, 0)) >= 2:
            why[k] = "дважды не дошла" if _vfemale(view) else "дважды не дошёл"
        elif rest > now and rest - cut >= 1700:
            # farmmeadows.record: a bare cut rests till its grass grows back by the forecast (200 warm game hours, e437),
            # half an hour at least; a good one 15 min.
            why[k] = "скошен дочиста" + (", до тепла не отрастёт" if rest - now > 6 * 3600 else "")
        else:
            return None             # a meadow still gives grass: the routine mows it in its turn
    named = {}
    for i, (e, on) in enumerate(_meadow_list(cfg), 1):
        if on:
            named["yard-hay-mow" if e.get("legacy") else _meadow_key(e["pos"])] = "%d) %s" % (i, _xz(e["pos"]))
    meadows = "; ".join("%s — %s" % (named.get(k, k), why[k]) for k in keys) if keys else "лугов нет"
    return Finding("в амбаре %d снопов из %d, сухой травы нет; луга: %s" % (have, target, meadows),
                   key="hay:" + (",".join("%s=%s" % (k, why[k]) for k in sorted(why)) or "none"),
                   options=["hayplan add here", "hayplan add x,z", "hayplan %d" % have])


def _vfemale(view):
    return bool(view.entry().get("female"))


def _feed_ready(view, cfg, st, f):
    """Whether the routine has this feed to give (farmyard.deeds' own rule): in the bag above the worker's own food reserve,
    or in its store as the census or the routine's last look saw it; unknown counts as yes. Hay is the yard's own making
    while it keeps a reserve: when it runs short, yard-hay says so."""
    what = str(f.get("what") or "")
    if not what:
        return False
    target = cfg.get("hay_target", 16)
    if what.startswith("hay-") and isinstance(target, int) and not isinstance(target, bool) and target > 0:
        return True
    bag = view.bag
    carried = sum(n for c, n in bag.items() if c.startswith(what))
    edible = sum(n for c, n in bag.items() if FOOD_RX.match(c))
    keep = max(0, cfg.get("food_reserve", 12) - (edible - carried)) if what.startswith("vegetable-") else 0
    if carried - keep >= int(f.get("per_portion", 2)):
        return True
    if not f.get("store"):
        return False
    items = _vstock(view, f["store"], st, _store_key(f["store"]))
    return items is None or any(n > 0 and c.startswith(what) for c, n in items.items())


@check("yard-feed", "Корма для загона нет", who=WHO, cooldown=60, prio=6)
def c_yard_feed(view):
    """Animals at a trough want food and none of their pen's feeds is to be had: not in the bag, not in its store. The
    routine then feeds nobody there and says nothing. Another feed, another store or asking the owner is the model's:
    feedplan."""
    got = _yard(view)
    if not got:
        return None
    cfg, st = got
    now = time.time()
    stores = [s for s in view.board.get("stores") or [] if s.get("id") is not None and s.get("pos")
              and math.dist(s["pos"], cfg["anchor"]) <= cfg.get("radius", 100)]
    for i, pen in enumerate(cfg.get("pens") or [], 1):
        v, at = _obs(st, "yard-look-" + str(pen.get("id")))
        if not v or not v.get("animals") or now - float(at or 0) > 1800:
            continue
        want = int(v.get("want") or 0) - int(v.get("have") or 0)
        if want <= 0:
            continue
        food = str(v.get("food") or "")
        feeds = [f for f in pen.get("feeds") or [] if f.get("what") and (not food or food.startswith(str(f["what"])))]
        usable = [f for f in feeds if not f.get("emergency") or v.get("thin")]
        if not usable or any(_feed_ready(view, cfg, st, f) for f in usable):
            continue
        kinds = {str(f["what"]).split("-")[0] for f in pen.get("feeds") or [] if f.get("what")}
        known = {f.get("what") for f in (pen.get("feeds") or []) + (pen.get("feeds_off") or [])}
        options = []
        for s in stores:
            items = _vstock(view, s["pos"], st, _store_key(s["pos"])) or {}
            code = next((c for c, n in sorted(items.items(), key=lambda kv: -kv[1])
                         if n >= 2 and FEEDABLE.match(c) and c.split("-")[0] in kinds and c not in known), None)
            if code:
                options.append("feedplan %d %s add store=%s" % (i, FEED_RU.get(code, code), s["id"]))
                known.add(code)
            if len(options) >= 2:
                break
        options.append("tell player=%s 'для %s нужен корм'" % (cfg.get("owner") or "хозяин", pen.get("name") or "загона"))
        gone = ", ".join("%s (%s)" % (_feed_ru(f), "склад " + _xyz(f["store"]) if f.get("store") else "в сумке")
                         for f in usable)
        return Finding("%d) %s: хотят %d порций%s, а корма нет: %s" % (
            i, pen.get("name") or pen.get("id"), want, ", худеют" if v.get("thin") else "", gone),
            key="feed:%s:%s" % (pen.get("id"), ",".join(sorted(str(f["what"]) for f in usable))), options=options)
    return None
