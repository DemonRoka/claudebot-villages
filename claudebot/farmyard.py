"""Opt-in work at a player's existing farm. No village membership or model calls.

The owner supplies an explicit plot, troughs, stores and work sites in
claudebots/N/farmyard.json. Commands use normal game actions. Observations,
cooldowns and in-flight receipts survive the panel restarting. Dialogue stays
with the external AI; this module only emits significant supervision events.
"""
import json
import math
import os
import re
import threading
import time

import ctl
import farmseason
import routine
import village


def profile(data, bot, board=None):
    """An explicit base/farmer opt-in, never an implicit village conversion."""
    import zonefarm
    board = village.load(data) if board is None else board
    shared = zonefarm.profile(data, bot, board)
    if shared is not None:
        return None if shared.get('_disabled') else shared
    cfg = ctl.read_json(os.path.join(data, "claudebots", str(bot), "farmyard.json"))
    if not isinstance(cfg, dict) or cfg.get("version") != 1 or cfg.get("enabled") is not True:
        return None
    board = village.load(data) if board is None else board
    if village.place_of(board, bot) is not None:         # (the yard's own switch is enough: no roles since 28.11)
        return None
    try:
        anchor = cfg["anchor"]
        area = cfg["area"]
        if len(anchor) != 3 or len(area) != 4 or not all(math.isfinite(float(v)) for v in anchor + area):
            return None
        # The configured beds must be inside this farmer's assigned plot.
        plots = village.view(board, bot=bot).get("plots") or []
        if not any(p.get("bot") == int(bot) and
                   min(p["area"][0], p["area"][2]) <= area[0] <= area[2] <= max(p["area"][0], p["area"][2]) and
                   min(p["area"][1], p["area"][3]) <= area[1] <= area[3] <= max(p["area"][1], p["area"][3]) for p in plots):
            return None
    except (KeyError, ValueError, TypeError):
        return None
    return cfg


def problem(data, bot, board=None):
    """Why profile() gives no working yard, in words with the numbers (e492, 25.10 Аве: «план двора не проходит проверку
    (farmyard.profile)» ×4 and no word of what was wrong — the yard had moved into the zone «base-farm» on 16.10 and the
    plan was checked as the old farmyard.json, switched off since). None when it works."""
    import zones
    board = village.load(data) if board is None else board
    if profile(data, bot, board) is not None:
        return None
    mine = [z for z in zones.registry(data)['zones'].values() if z.get('farm') and z.get('assignedBot') == int(bot)]
    if mine:
        z = mine[0]
        name = z.get('name') or z['id']
        if z.get('status') != 'active':
            return "зона хозяйства «%s» не работает (статус %s)" % (name, z.get('status'))
        if not z['farm'].get('enabled', True):
            return "в зоне «%s» хозяйство выключено" % name
        if village.place_of(board, bot) != z.get('place'):
            return "зона «%s» — место %s, а житель записан в %s" % (name, z.get('place'), village.place_of(board, bot))
        return "зона «%s» не даёт плана двора" % name
    cfg = ctl.read_json(os.path.join(data, "claudebots", str(bot), "farmyard.json"))
    if not isinstance(cfg, dict):
        return "нет плана двора (farmyard.json)"
    if cfg.get("version") != 1:
        return "версия плана %s, нужна 1" % cfg.get("version")
    if cfg.get("enabled") is not True:
        return "двор выключен (enabled=%s)%s" % (cfg.get("enabled"), "; план перенесён в зону «%s»" % cfg["migratedToZone"]
                                                  if cfg.get("migratedToZone") else "")
    member = (board.get("members") or {}).get(str(bot), {})
    if village.place_of(board, bot) is not None:
        return "житель записан в посёлок %s — двор по плану только у базы" % village.place_of(board, bot)
    anchor, area = cfg.get("anchor") or [], cfg.get("area") or []
    try:
        if len(anchor) != 3 or len(area) != 4 or not all(math.isfinite(float(v)) for v in list(anchor) + list(area)):
            return "точка двора anchor=%s или грядки area=%s заданы неверно (нужно x,y,z и x1,z1,x2,z2)" % (anchor, area)
    except (TypeError, ValueError):
        return "точка двора anchor=%s или грядки area=%s заданы неверно" % (anchor, area)
    plots = [p for p in village.view(board, bot=bot).get("plots") or [] if p.get("bot") == int(bot)]
    return "грядки area=%s не внутри участка фермера на доске (%s)" % (
        area, "; ".join(str(p.get("area")) for p in plots) or "участка у жителя нет")


def trough_report(msg):
    m = re.search(r"they want (\d+) portions now, (\d+) lie in the trough", msg or "")
    if not m:
        if "they need no food now" in (msg or ""):
            return {"want": 0, "have": 0, "animals": False}
        # A pointed empty trough still reports carried food and reachability;
        # its no-animals note can be replaced by a too-small food stack.
        if re.match(r"trough \d+ \d+ \d+(?: \+ \d+ \d+ \d+)? trough-[\w-]+: empty;", msg or "") and "; animals:" not in msg:
            return {"want": 0, "have": 0, "animals": False}
        return {"want": 0, "have": 0, "animals": False} if "no animals at it" in (msg or "") else None
    content = re.search(r": (?:game:)?([\w-]+) x\d+ = \d+/\d+ portions", msg)
    fill = re.search(r"= (\d+)/(\d+) portions", msg)
    choices = re.search(r'; compatible feed: ([^;\r\n]+)', msg)
    return {"want": int(m[1]), "have": int(m[2]), "animals": True,
            "thin": "weight low" in msg, "food": content[1] if content else None,
            "filled": int(fill[1]) if fill else 0, "capacity": int(fill[2]) if fill else None,
            "pregnant": msg.count("pregnant"), "open_gate": " OPEN!" in msg,
            "open_gates": [[int(v) for v in g] for g in re.findall(r"(-?\d+) (-?\d+) (-?\d+) OPEN!", msg)],
            "compatible": [dict(what=c.split(':')[-1], per_portion=int(n)) for c,n in re.findall(r'([\w:-]+)@(\d+)', choices[1] if choices else '')]}


def field_report(msg):
    m = re.search(r"(\d+) beds: (\d+) ripe.*?; (\d+) empty", msg or "")
    if not m:
        return None
    dead = re.search(r"; (\d+) dead", msg)
    crops = {}
    for name, amount in re.findall(r"([a-z]+) x(\d+)", msg):
        crops[name] = crops.get(name, 0) + int(amount)
    # What grows and how far along ({crop: [beds, mean stage, stages]}): the picking before its frost (farmseason).
    return dict(beds=int(m[1]), ripe=int(m[2]), empty=int(m[3]), dead=int(dead[1]) if dead else 0, crops=crops,
                growing=farmseason.growing_report(msg) or {})


def stock_report(msg):
    if not re.match(r"\d+ stores, \d+ empty", msg or ""):
        return None
    out = {}
    for code, n in re.findall(r"(?:game:)?([\w-]+) x(\d+) \(", msg or ""):
        out[code] = out.get(code, 0) + int(n)
    return out


SOW_REST_WAIT = 2 * 3600
SOW_DUE_BEDS = 4        # empty beds that make sowing due …
SOW_DUE_AFTER = 1800    # … when none was sown nor weeded for this long (deeds, ranked: before the picking)
# Not in the common garden (18.10 e230: «тыква растёт особым образом, не стоит сажать её в общий огород»):
# a pumpkin's fruit grows on the ground beside it, a bed of its own is another work.
NOT_IN_GARDEN = ("pumpkin",)
HARVEST_WAVE = 600      # after a harvest that picked something: the beds looked at every minute this long (e92)
STARVE = 600            # a zone's kind of work ready this long behind the higher rules gets its turn (ranked)
SLICE = 900             # … for this long, then it queues again
WEED_BATCH = 64        # grass cells pulled by one dig (24 made 40 overgrown beds three rounds, each with a new look)
UNSEEN_OK = 4           # bed cells hidden from the weed scan by bodies (the farmer, animals) that still let sowing go on
YARD_HOT = 12           # hot hours before ripe that still let the owner's crop be sown (sow_weather: its yield marked once)
FORGET = 300           # … and its wait is forgotten when none of its deeds was ready this long (its work done)
GROUP = {"harvest": "field", "weed": "field", "sow": "field"}     # one work of the beds, waiting together
ROOM = 10               # a store this near a route's end is in the room that route leads to (a cellar some 7 across)
HAY_BOUND = 16          # bales in the barn's crate below this: the loose dry grass of the barn is bound into bales
HAY_CARRY = 8           # bales in the bag carried to the barn at once (fewer only when the barn runs low)
# Crop products the yard's plan has no store of its own for: to the base store already holding the same (13.10 Аве's bag
# was full ×8 — grain of flax and rye, flax fibre — and the harvest, which needs fewer than 14 places taken, waited).
SURPLUS = re.compile(r"^(grain-[a-z]+|flaxfibers)$")
SURPLUS_KEEP = 32       # of a product the pens are fed with (a trough's worth), kept in the bag
# The harvest's kinds with no store named in the profile (carrots, parsnips, spelt…), put away all the same (e387).
HARVEST = re.compile(r"^(vegetable-[a-z]+|grain-[a-z]+|flaxfibers)$")
CROWDED = 12            # places taken (of a bare body's 16) from which the bag is unloaded of the harvest and seeds
WATER_REST = 2 * 3600   # an irrigation hole opened is let be this long: the farmland keeps its moisture four game days (e424)


def store_route(cfg, pos):
    """The yard's recorded route to a store found by the census: the cellar's only for a store in that cellar (by the
    route's end), the barn's for the hay crate; any other store the body walks to itself. 17.10: every store below the
    yard got the house cellar's route — the mill cellar's grain (18–20 m from that route's end) too; Аве went down into
    the workshop's cellar and on underground through the beehive kiln, and was shut in it (17:31). From the yard the mill's
    own door and stairs lead down to the grain (checked 18:50)."""
    end = ((cfg.get("routes") or {}).get("cellar") or {}).get("path") or []
    if end and pos[1] < cfg["anchor"][1] - 4 and math.dist(pos, end[-1]) <= ROOM:
        return "cellar"
    if cfg.get("hay_store") and math.dist(pos, cfg["hay_store"]) < 3:
        return "barn"
    return None


def kind_of(deed):
    """The zone rule a deed belongs to: its own (a store looked into for the troughs is feeding), else by its key."""
    import zonefarm
    return getattr(deed, "kind", None) or zonefarm.category(deed.key)


def sowing_exhausted(msg):
    """The native result accounted for every remaining bed as needing crop rotation."""
    resting = sum(int(n) for n in re.findall(r"(\d+) beds rest: richest in [NPK]", msg or ""))
    if not resting:
        return False
    if msg.startswith("sowed nothing:"):
        return True
    batch = re.match(r"sowed (\d+) of (\d+) empty beds:", msg)
    return bool(batch and int(batch[2]) > int(batch[1]) and resting == int(batch[2]) - int(batch[1]))


def sow_weather(data, cfg, crop, now=None):
    """Whether `crop` ({"name", "cold", "heat"} of the profile) sown now ripens before its frost and without its heat,
    by the forecast of the place nearest the yard (farmseason.ripen, the profile's cold/heat over the game's; a sowing
    that would lie in a cold field more than twice its time — no); missing, stale (60 s) or far (800 m) weather
    postpones sowing. A crop the game's table lacks: the five days ahead within its marks, as before. 25.10 («сезоны»):
    five warm days were enough, and a crop sown in a late autumn's thaw froze unripe."""
    now = time.time() if now is None else now
    w = ctl.read_json(os.path.join(data, "admin-players.json")) or {}
    try:
        # AdminLink snapshots use ts. A forecast from another settlement is not local weather.
        if now - float(w.get("ts", 0)) > 60:
            return False
        fc = farmseason.forecast(data, cfg["anchor"], now)
        if fc is None or fc.dist > 800 or fc.n != fc.dpm * 12:
            return False
        if crop.get("name") in farmseason.CROPS:
            # A few hot afternoons only mark the yield (× 0.75 for rye) — the owner's crop is sown; a heat spell is not.
            r = farmseason.ripen(fc, crop["name"], cold=crop.get("cold"), heat=crop.get("heat"), slow=farmseason.SLOW)
            return r["ok"] is True or r["ok"] == "heat" and r["hot"] <= YARD_HOT
        index = int(fc.days) % fc.n
        upcoming = [(index + i) % fc.n for i in range(5)]
        return min(fc.night[i] for i in upcoming) >= crop["cold"] + 1 and \
            max(fc.day[i] for i in upcoming) <= crop["heat"] - 1
    except (KeyError, ValueError, TypeError, IndexError):
        return False


class FarmRoutine(routine.Routine):
    """Reuse order arbitration and recovery, with an entirely separate playbook."""
    def save(self):
        super().save()
        import zonefarm
        zonefarm.save_memory(self)

    day_marks = [
        (6.5, "Утро. Ты заботишься об огороде, животных и запасах своего двора игрока. "
              "Распорядок сам выполняет обычную работу. По состоянию хозяйства выбери собственную инициативу, "
              "если она нужна; разговор с хозяином или знакомым веди от своего характера и памяти. "
              "Не создавай деревенские проекты и заявки от имени этого двора без поручения хозяина."),
        (19.0, "Вечер в своём дворе. Оцени, что удалось и что нужно завтра; значимое сохрани в дневнике. "
               "Отдохни и пообщайся, если хочется и есть повод. Выбор собеседника и слова — твои; "
               "распорядок заботится о бытовых делах и сне. Игроку не отчитывайся и не желай вечера, если он сам "
               "к тебе сейчас не обращался.")]

    def _regen_hook(self, job, good):
        return None                 # all farm receipts are decoded below, not reconstructed from village plans

    def line(self):
        """The routine's line in the agent's turn, with the barn's hay as feed: 13.10 Аве knew of no barn of hers, took the
        village's store for it and answered the player with days-old numbers («в амбаре было 11 снопов из 64»)."""
        out = super().line()
        try:
            cfg = profile(self.data, self.id)
            if cfg and cfg.get("hay_store") and cfg.get("hay_target", 16) > 0:
                hay = self.observed("yard-hay-stock", 6 * 3600)
                if hay is not None:
                    bales = sum(n for c, n in hay.items() if c.startswith("hay-normal"))
                    loose = self.barn_grass(cfg)[1]
                    out += "; сено в амбаре у огорода (ящики %s): ≈%d снопов (%d + сухой травы %d, 8 травы — сноп), цель %d" % (
                        " ".join(str(v) for v in cfg["hay_store"]), bales + loose // 8, bales, loose, cfg.get("hay_target", 16))
        except Exception:      # noqa: BLE001 — a line, never the turn
            pass
        return out

    def _done(self, job, msg):
        import farmmilk
        farmmilk.record(self, job, msg, True)
        import farmmeadows
        farmmeadows.record(self.st, job, msg, time.time(), self.data)
        self._release(job)
        key = job["key"]
        self.st["fails"].pop(key, None)
        self.note("сделано: " + job["label"])
        state = self.st.setdefault("farmyard", {})
        state.setdefault("completed", {})[key] = time.time()
        state["last_receipt"] = {"id": job["id"], "key": key, "at": time.time(), "result": msg[:260]}
        observations = state.setdefault("observations", {})
        if key.startswith("yard-water-look-"):
            import farmwater
            pos = json.loads(job['argv'][1])['pos']
            record = farmwater.report(msg, pos)
        elif key.startswith("yard-look-"):
            record = trough_report(msg)
        elif key == "yard-field-look":
            record = field_report(msg)
        elif key in ("yard-hay-stock", "yard-seed-stock") or key.startswith("yard-stock-"):
            record = stock_report(msg)
        elif key == "yard-bed-scan":
            import farmweeds
            cfg = profile(self.data, self.id)
            try:
                record = farmweeds.report(msg, cfg['area']) if cfg else None
            except ValueError:
                record = None
        else:
            record = None
        if record is not None:
            observations[key] = {"at": time.time(), "value": record}
        elif key.startswith(("yard-look-", "yard-stock-", "yard-water-look-")) or key in ("yard-field-look", "yard-hay-stock", "yard-seed-stock", "yard-bed-scan"):
            # An unrecognised reply is not a successful inspection.
            observations.pop(key, None)
            self.st["aside"][key] = time.time() + 300
            self.notice(key, "Не удалось разобрать осмотр хозяйства: " + msg[:180])
        if key == 'yard-winter-harvest' or key.startswith('yard-winter-frost-'):
            observations.pop('yard-field-look', None)
            observations.pop('yard-bed-scan', None)
        if key.startswith('yard-winter-seeds-'):
            observations.pop('yard-seed-stock', None)
        if key.startswith("yard-feed-"):
            observations.pop(key.replace("yard-feed-", "yard-look-", 1), None)
        if key.startswith('yard-water-open-'):
            observations.pop(key.replace('yard-water-open-', 'yard-water-look-', 1), None)
        if key == "yard-harvest" or key.startswith("yard-sow-"):
            observations.pop("yard-field-look", None)
        if key == "yard-harvest" and re.search(r"picked [1-9]", msg or ""):
            # A field that ripens in a wave: the base unloaded while nobody was there catches up on its growth stage by
            # stage once loaded (14.10 e92: Аве was out of the world 10:50–16:20; on the player's coming 2 beds were ripe,
            # 13 more a minute later, and he saw them standing). For ten minutes the beds are looked at every minute.
            state["harvest_wave"] = time.time() + HARVEST_WAVE
        if key.startswith("yard-sow-") and sowing_exhausted(msg):
            # Every empty bed rests for that crop (its nutrient low): it comes back in hours, not minutes (12.10
            # yard-sow-flax five times in an hour). SOW_REST_WAIT.
            self.st["aside"][key] = time.time() + SOW_REST_WAIT
        if key.startswith("yard-seeds-"):
            observations.pop("yard-seed-stock", None)
        if key.startswith(("yard-food-", "yard-fetch-", "yard-store-")):
            for old in list(observations):
                if old.startswith("yard-stock-"):
                    observations.pop(old, None)
        if key in ("yard-weed", "yard-leave-beds"):
            # The beds are scanned again; the harvest's look stands: grass pulled leaves the crops and the empty beds as
            # they were (17.10: three rounds of weeding, each with its own field look, while Аве stood between them).
            observations.pop("yard-bed-scan", None)
        if key.startswith("yard-hay-") and key != "yard-hay-stock":
            observations.pop("yard-hay-stock", None)
        if key.startswith("yard-gate-"):
            observations.pop(key.replace("yard-gate-", "yard-look-", 1), None)     # the pen looked at again, gate shut
        if key == 'yard-hay-mow' and 'mowed 0 ' in msg:
            self.st['aside'][key] = time.time() + 1800
            self.notice(key, 'На выбранном лугу не получилось собрать траву. Нужен другой участок для сена.')
        if key == "yard-sleep" and "got up early" in msg:
            self.st["aside"][key] = time.time() + 300
            self.notice(key, "Сон прерван: " + msg[:160])

    def _failed(self, job, msg, brain):
        import farmmilk
        farmmilk.record(self, job, msg, False)
        # Farm work must never enter the village's crafting requests or building recovery.
        self._release(job)
        key = job["key"]
        if (msg or "").startswith("not idle:") or "server restarted" in (msg or ""):
            self.st["aside"][key] = time.time() + 5
            return
        n = self.st["fails"].get(key, 0) + 1
        self.st["fails"][key] = n
        self.st.setdefault("failAt", {})[key] = time.time()
        self.st["aside"][key] = time.time() + min(1800, 120 * 2 ** min(n - 1, 4))
        import farmmeadows
        farmmeadows.failed(self.st, job, msg, time.time(), self.data)
        if key.startswith("yard-hay-mow-") and re.search(r"\bneed (?:a )?scythe\b", msg or ""):
            self.notice("yard-scythe", "Косы нет ни в сумке, ни на складах базы: покос сена отложен на 2 ч. Коса: %s."
                        % routine.smith_words(self.data, self.id, "коса"))
        if key.startswith("yard-sow-"):
            self.st.setdefault("farmyard", {}).setdefault("observations", {}).pop("yard-field-look", None)
            if sowing_exhausted(msg):
                self.st["aside"][key] = max(self.st["aside"][key], time.time() + SOW_REST_WAIT)
        self.note("не вышло: %s — %s" % (job["label"], msg[:180]))
        if n >= 2:
            self.notice(key, "Работа во дворе требует решения: %s. %s" % (job["label"], msg[:240]))

    def scythe_deed(self, ctx):
        """A scythe from the stores the census sees at the base: a deed taking it, else None (the mod's mow still looks in
        the containers within 16 m of the meadow; its «need scythe» sets the meadows aside — farmmeadows.failed)."""
        if not self.available('yard-scythe-take'):
            return None
        try:
            import stocks
            rows = [h for h in self._base_rows() if h.get("kind") == "store" and h.get("area") == "base"
                    and re.match(r"^scythe-", str(h.get("code") or "").split(":")[-1]) and int(h.get("n") or 0) > 0]
        except Exception:       # noqa: BLE001
            rows = []
        if rows:
            here = ctx.pos() or [0, 0, 0]
            row = min(rows, key=lambda h: math.dist([here[0], here[-1]], [h["pos"][0], h["pos"][-1]]))
            code = str(row["code"]).split(":")[-1]
            return self.action("yard-scythe-take", "взять косу со склада (%s)" % " ".join(map(str, row["pos"])),
                               {"do": "take", "what": "=" + code, "n": 1, "pos": list(row["pos"][:3])}, ok=r"took (?!nothing)")
        return None

    def _base_rows(self, ttl=60):
        """The census rows of the base's stores (stocks.holdings), kept a minute: deeds() runs every few seconds. Only the
        base: 13.10 the surplus of flax went to the village's trunk 6 km off (505474 118 507990 — it held the most)."""
        now = time.time()
        cached = getattr(self, "_rows_cache", None)
        if cached and now - cached[0] < ttl:
            return cached[1]
        try:
            import stocks
            rows = [h for h in stocks.holdings(self.data) if h.get("kind") == "store" and h.get("area") == "base"]
        except Exception:       # noqa: BLE001
            rows = []
        if getattr(self, 'zone_id', None):
            import zones
            z = zones.get(self.data, self.zone_id)
            rows = [h for h in rows if isinstance(h.get('pos'), list) and zones.contains(z, h['pos'][:3])]
        self._rows_cache = (now, rows)
        return rows

    def barn_grass(self, cfg):
        """Dry grass lying loose in the barn — a container within 2.5 m of the hay crate (its upper crate) — by the
        census: (pos, n) of the fullest, or (None, 0)."""
        at = cfg.get("hay_store")
        if not at:
            return None, 0
        rows = [h for h in self._base_rows() if str(h.get("code") or "").split(":")[-1] == "drygrass"
                and isinstance(h.get("pos"), list) and math.dist(h["pos"][:3], at[:3]) <= 2.5]
        if not rows:
            return None, 0
        best = max(rows, key=lambda h: int(h.get("n") or 0))
        return list(best["pos"][:3]), int(best.get("n") or 0)

    def bind_deed(self, cfg, at, n):
        """Into the barn, dry grass out of its crate, bound into bales (2×2 of 2 — 8 to a bale), the bales into the hay
        crate, out again: one chain."""
        barn = (cfg.get("routes") or {}).get("barn") or {}
        steps = [{"do": "goto", "path": barn["path"]}] if barn.get("path") else []
        steps += [{"do": "take", "what": "drygrass", "pos": at, "n": n},
                  {"do": "craft", "what": "hay-normal", "n": n // 8},
                  {"do": "store", "what": "hay-normal", "pos": cfg["hay_store"]}]
        if barn.get("back"):
            steps.append({"do": "goto", "path": barn["back"]})
        label = "связать снопы из сухой травы амбара"
        return self.action("yard-hay-bind", label, {"do": "seq", "label": label, "steps": steps}, ok=r"put \d+")

    def surplus_deeds(self, ctx, cfg):
        """Grain and flax fibre out of the bag into the base store that already holds the same (by the census: the mill's
        crates for grain — 13.10: «хранить тебе его в инвентаре смысла нет, лучше переноси его в мельничные
        ящики»), one kind per deed; what the pens are fed with keeps a trough's worth."""
        if not self.available("yard-surplus"):
            return
        planned = {s.get("what") for s in cfg.get("produce_stores", [])}
        feeds = [f.get("what") or "" for p in cfg.get("pens", []) for f in p.get("feeds", [])]
        # … and what a hungry pen's trough takes by the game (the zone's compatible feeds): 17.10 19:03 Аве took 16 flax
        # grain in the mill's cellar for the pigs, and at 19:05 this carried it back to the same crate before the feeding.
        seen = self.st.get("farmyard", {}).get("observations", {})
        for p in cfg.get("pens", []):
            look = (seen.get("yard-look-" + str(p.get("id"))) or {}).get("value") or {}
            if look.get("animals") and look.get("want", 0) > look.get("have", 0):
                feeds += [o.get("what") or "" for o in look.get("compatible") or []]
        have = {}
        for c, n in ctx.bag():
            if SURPLUS.match(c or "") and c not in planned:
                have[c] = have.get(c, 0) + n
        here = ctx.pos()
        for code, n in sorted(have.items(), key=lambda kv: -kv[1]):
            give = n - (SURPLUS_KEEP if any(f and code.startswith(f) for f in feeds) else 0)
            if give <= 0 or (give < 16 and ctx.used() < 12):
                continue
            rows = [h for h in self._base_rows() if str(h.get("code") or "").split(":")[-1] == code
                    and int(h.get("free") or 0) > 0 and isinstance(h.get("pos"), list)]
            if not rows:
                continue
            row = max(rows, key=lambda h: (int(h.get("n") or 0), -math.dist([here[0], here[-1]], [h["pos"][0], h["pos"][-1]])))
            yield self.action("yard-surplus", "отнести %s на склад, где оно уже лежит (%s)" % (code, " ".join(map(str, row["pos"][:3]))),
                              {"do": "store", "what": "=" + code, "n": give, "pos": list(row["pos"][:3])}, ok=r"put \d+")
            return

    def harvest_store_deeds(self, ctx, cfg, field):
        """The harvest of kinds the profile names no store for, and the seeds out of a crowded bag (19.10 e387: after the
        carrot harvest Аве carried 90 carrots, seeds 39+30+25+25+20, spelt and bread in 27 of her 28 places; only the flax
        fibre went, into the crate that held it, and with the bag that full no more was picked): into the base's store
        that holds the same with room, else the cellar of the profile's produce, else the nearest with room (the mod's own
        look); seeds into the seed store — not while empty beds wait for them. One kind per deed."""
        planned = {s.get("what") for s in cfg.get("produce_stores", [])}
        crowded = ctx.used() >= CROWDED
        sowing = bool(field and field.get("empty"))
        cellar = cfg.get("produce_stores") or []
        here = ctx.pos()
        have = {}
        for c, n in ctx.bag():
            if c and c not in planned and (HARVEST.match(c) or c.startswith("seeds-")):
                have[c] = have.get(c, 0) + n
        for code, n in sorted(have.items(), key=lambda kv: -kv[1]):
            key = "yard-store-" + code
            if not self.available(key):
                continue
            if code.startswith("seeds-"):
                if not crowded or sowing or not cfg.get("seed_store"):
                    continue
                yield self.route_action(cfg, key, "убрать семена в амбар: сумка полна (%s ×%d)" % (code, n),
                                        {"do": "store", "what": "=" + code, "n": n, "pos": list(cfg["seed_store"][:3])},
                                        "barn", ok=r"put [1-9]")
                return
            keep = cfg.get("food_reserve", 12) if code.startswith("vegetable-") else 0
            give = n - keep
            if give <= 0 or (give < 16 and not crowded):
                continue
            rows = [h for h in self._base_rows() if str(h.get("code") or "").split(":")[-1] == code
                    and int(h.get("free") or 0) > 0 and isinstance(h.get("pos"), list)]
            if not code.startswith("vegetable-") and (rows or not crowded):
                continue            # grain and flax fibre with a crate of their own: surplus_deeds; else only to make room
            if rows:
                row = max(rows, key=lambda h: (int(h.get("n") or 0), -math.dist([here[0], here[-1]], [h["pos"][0], h["pos"][-1]])))
                pos = list(row["pos"][:3])
            else:
                pos = self.produce_store(cellar[0]) if cellar else None
            first = {"do": "store", "what": "=" + code, "n": give, "keep": keep, "optional": True}
            if pos:
                first["pos"] = pos
            yield self.route_action(cfg, key, "убрать урожай (%s ×%d)" % (code, give),
                                    [first, {"do": "store", "what": "=" + code, "keep": keep, "optional": True}],
                                    "cellar", ok=r"put [1-9]")
            return

    def notice(self, key, text):
        state = self.st.setdefault("farmyard", {})
        state.setdefault('issues', {})[key] = dict(text=text, at=time.time())
        notices = state.setdefault("notices", {})
        if time.time() - notices.get(key, 0) < 1800:
            return
        notices[key] = time.time()
        self.ask(self.brain, text, important=True)

    def observed(self, key, seconds=300):
        o = self.st.get("farmyard", {}).get("observations", {}).get(key) or {}
        if key.startswith("yard-look-") and (o.get("value") or {}).get("animals") and "filled" not in o["value"]:
            return None
        return o.get("value") if time.time() - o.get("at", 0) < seconds else None

    def elapsed(self, key, seconds):
        return time.time() - self.st.get("farmyard", {}).get("completed", {}).get(key, 0) >= seconds

    def available(self, key):
        return self.st["aside"].get(key, 0) <= time.time()

    @staticmethod
    def action(key, label, command, **kwargs):
        return routine.Deed(key, label, ["raw", json.dumps(command, ensure_ascii=False)], **kwargs)

    def route_action(self, cfg, key, label, command, destination=None, **kwargs):
        # Routes are AI-authored once and then executed by the body's normal pathfinding.
        route = (cfg.get("routes") or {}).get(destination)
        commands = command if isinstance(command, list) else [command]
        if route:
            steps = [{"do": "goto", "path": route["path"]}] + commands
            if route.get("back"):
                steps.append({"do": "goto", "path": route["back"]})
            command = {"do": "seq", "label": label, "steps": steps}
        elif len(commands) > 1:
            command = {"do": "seq", "label": label, "steps": commands}
        return self.action(key, label, command, **kwargs)

    def produce_store(self, store):
        """Where the harvest of a kind goes: its store of the profile, or — that one full by the census — the store by it
        (the same cellar, 3 m) with room, the one holding the same first (18.10 e219/e232: the onion vessel 511809 107
        511726 was full, 448 onions and fruit, and «убрать урожай в погреб» went there six times «nothing put», while the
        turnip vessel next to it took the onions Аве carried there herself)."""
        pos, what = list(store["pos"][:3]), store["what"]
        rows = [h for h in self._base_rows() if isinstance(h.get("pos"), list) and math.dist(h["pos"][:3], pos) <= 3]
        if not rows:
            return pos                                  # the census does not know it: the profile's store as it says

        def code(h):
            return str(h.get("code") or "").split(":")[-1]

        import stocks
        stack = stocks.stack_of(what)

        def room(at):
            mine = [h for h in rows if list(h["pos"][:3]) == at]
            if not mine:
                return None
            free = int(mine[0].get("free") or 0)
            part = any(code(h) == what and int(h.get("n") or 0) % stack for h in mine)   # a part stack takes more
            return free > 0 or part
        if room(pos) is not False:
            return pos
        others = {tuple(h["pos"][:3]) for h in rows if h.get("store") in ("storagevessel", "chest", "trunk", "labeledchest")
                  and list(h["pos"][:3]) != pos and int(h.get("free") or 0) > 0}
        if not others:
            return pos
        holds = {tuple(h["pos"][:3]) for h in rows if code(h) == what}
        return list(min(others, key=lambda p: (p not in holds, math.dist(p, pos))))

    def store_key(self, pos):
        return "yard-stock-" + "-".join(str(int(v)) for v in pos)

    def store_inspection(self, pos):
        return self.action(self.store_key(pos), "проверить нужный хозяйственный ящик",
                           {"do": "stock", "pos": pos, "r": 0, "vr": 0}, night=True)

    def deeds(self, ctx, cfg):
        import farmmilk
        exit_deed = farmmilk.cleanup(self)
        if exit_deed is not None:
            yield exit_deed
            return
        body = ctx.body()
        food = body.get("sat", 0) / max(1, body.get("satMax", 1500))
        edible = ctx.count(r"^(vegetable-|pickled(?:vegetable|legume)-|bread-|meat-.*cooked)")
        if food < .65 and edible:
            if self.elapsed("yard-eat", 45):
                yield self.action("yard-eat", "поесть перед работой", {"do": "eat"}, night=True)
        # A failed take stops seq before its return leg. Recover physically before
        # trying another errand or sleep; never retry an entrance route from below.
        cellar = (cfg.get("routes") or {}).get("cellar") or {}
        if cellar.get("back") and ctx.pos()[1] < cfg["anchor"][1] - 4:
            if math.dist(ctx.pos(), cellar["back"][0]) <= 10:       # (the cellar's room is some 7 blocks across)
                yield self.action("yard-exit-cellar", "подняться из погреба во двор",
                                  {"do": "goto", "path": cellar["back"]}, night=True)
            else:
                # Under the ground, but not in that cellar (13.10 e63: the mill's new cellar, where the surplus of grain
                # and flax goes by the census — the house cellar's way back began 20 m off, «no path» again and again):
                # the game's own way up to the yard.
                yield self.action("yard-exit-under", "подняться из подвала во двор",
                                  {"do": "goto", "pos": cfg["anchor"]}, night=True)
            return
        barn = (cfg.get("routes") or {}).get("barn") or {}
        bounds = barn.get("inside")
        if bounds and barn.get("back") and all(bounds[i] <= ctx.pos()[i] <= bounds[i+3] for i in range(3)):
            yield self.action("yard-exit-barn", "выйти через середину амбарной двери",
                              {"do": "goto", "path": barn["back"]}, night=True)
            return
        # Finish storing perishable milk before going to bed or starting another
        # round. Producing more milk remains a daytime task below.
        yield from farmmilk.deeds(self, ctx, cfg, storage_only=True)
        if edible < cfg.get("food_reserve", 12):
            for i, source in enumerate(cfg.get("food_stores", [])):
                stock = self.observed(self.store_key(source["pos"]), 600)
                if stock is None:
                    yield self.store_inspection(source["pos"])
                elif stock.get(source["what"], 0):
                    yield self.route_action(cfg, "yard-food-%d" % i, "взять еду в своём погребе",
                        {"do": "take", "what": source["what"], "pos": source["pos"], "n": 24}, "cellar", night=True)
        if ctx.night():
            if cfg.get("bed"):
                if math.dist(ctx.pos(), cfg["bed"]) > 6:
                    home = (cfg.get("routes") or {}).get("home") or {}
                    command = {"do": "goto", "path": home["path"]} if home.get("path") else {"do": "goto", "pos": cfg["bed"]}
                    yield self.action("yard-go-home", "пройти в свою комнату", command, night=True)
                else:
                    # Native NightGear recognises a top-level sleep job; inside seq
                    # it otherwise unmounts the bed almost immediately.
                    yield self.action("yard-sleep", "спать в своей комнате",
                                      {"do": "sleep", "bed": cfg["bed"], "until": 6}, night=True)
            elif cfg.get("rest"):
                yield self.action("yard-rest", "отдохнуть во дворе",
                    {"do": "rest", "pos": cfg["rest"], "r": 4, "hours": 2}, night=True)
            return
        anchor = cfg["anchor"]
        if math.dist(ctx.pos(), anchor) > 24:
            # In an orchard of the base she keeps, a little off the yard: its work there first, then back (orchardwork.py).
            import orchardwork
            yield from orchardwork.farm_deeds(self, ctx, cfg, here_only=True)
            home = (cfg.get("routes") or {}).get("home") or {}
            if home.get("back") and cfg.get("bed") and math.dist(ctx.pos(), cfg["bed"]) < 18:
                command = {"do": "goto", "path": home["back"]}
            else:
                command = {"do": "goto", "pos": anchor}
            yield self.action("yard-return", "вернуться к огороду и загонам", command)
            return
        for pen in cfg.get("pens", []):
            key = "yard-look-" + pen["id"]
            report = self.observed(key)
            if report is None:
                yield self.action(key, "осмотреть " + pen["name"],
                    {"do": "feed", "pos": pen["pos"], "look": True, "need": True})
                continue
            # An open gate of a pen is shut, as a farmer does it (17.10 20:54–21:56, e188: the routine told the agent three
            # times, Аве asked the player whether to shut it and could not — the walk shuts only the gates it opened).
            for gate in report.get("open_gates") or []:
                yield self.action("yard-gate-" + pen["id"], "закрыть открытую калитку: " + pen["name"],
                                  {"do": "close", "pos": gate}, ok=r"^(shut|already shut)")
            if report.get("open_gate") and not report.get("open_gates"):
                self.notice(key + "-gate", "При обходе замечена открытая калитка: " + pen["name"])
            room = (report.get("capacity") or pen.get("batch", 8)) - report.get("filled", 0)
            if not report["animals"] or room <= 0 or report["want"] <= report["have"] or not self.elapsed("yard-feed-" + pen["id"], 180):
                continue
            feed_possible = False
            feeds = list(pen['feeds'])
            if cfg.get('_zone'):
                # Native diet/trough compatibility, all stores in this zone, nearest first.
                for option in report.get('compatible', []):
                    feeds.append(option)
                    for row in sorted(self._base_rows(), key=lambda h: math.dist(ctx.pos(), h['pos'][:3])):
                        if row.get('code','').split(':')[-1] == option['what'] and row.get('n',0)>0:
                            pos=list(row['pos'][:3])
                            feeds.append(dict(option, store=pos, route=store_route(cfg, pos)))
            for feed in feeds:
                # Existing trough contents cannot be mixed. Reserve the worker's food.
                if report.get("food") and not report["food"].startswith(feed["what"]):
                    continue
                if feed.get("emergency") and not report.get("thin"):
                    continue
                carried = ctx.count(r"^" + re.escape(feed["what"]))
                reserve = max(0, cfg.get("food_reserve", 12) - (edible - carried)) if feed["what"].startswith("vegetable-") else 0
                usable = max(0, carried - reserve)
                if usable >= feed.get("per_portion", 2):
                    feed_possible = True
                    amount = min(pen.get("batch", 8), room, report["want"] - report["have"], usable // feed.get("per_portion", 2))
                    yield self.action("yard-feed-" + pen["id"], "покормить " + pen["name"],
                        {"do": "feed", "pos": pen["pos"], "what": feed["what"], "need": True, "n": amount})
                elif feed.get("store"):
                    stock = self.observed(self.store_key(feed["store"]), 600)
                    if stock is None:
                        feed_possible = True  # an unknown store is not an empty store
                        d = self.store_inspection(feed["store"])
                        d.kind = "feed"       # a look for the troughs is feeding's turn, not ahead of every rule (ranked)
                        yield d
                    elif sum(n for code, n in stock.items() if code.startswith(feed["what"])) >= feed.get('per_portion', 2):
                        feed_possible = True
                        yield self.route_action(cfg, "yard-fetch-" + pen["id"] + "-" + feed["what"],
                            "принести корм: " + pen["name"], {"do": "take", "what": feed["what"],
                            "pos": feed["store"], "n": 16}, feed.get("route") or ("barn" if feed["store"] == cfg.get("hay_store") else None))
            if not feed_possible:
                self.notice('feed-missing-' + pen['id'], 'Для ' + pen['name'] + ' нужен корм, но подходящего доступного корма нет в назначенных хранилищах. Реши, где его получить.')
            else:
                self.st.setdefault('farmyard', {}).setdefault('issues', {}).pop('feed-missing-' + pen['id'], None)
        yield from farmmilk.deeds(self, ctx, cfg)
        yield from self.water_deeds(cfg)
        wave = time.time() < self.st.get("farmyard", {}).get("harvest_wave", 0)
        # Sowing due — empty beds and no sowing or weed look for half an hour: the beds are not looked at again every
        # minute of a harvest wave, and the weeding and sowing go before the picking (ranked) — 18.10 e262: 161 beds, 29
        # bare, and from 17:30 to 18:20 16 looks and pickings, 9 trips to the store, not one weed scan or sowing, since
        # something ripened every few minutes and each picking began the wave anew.
        last = self.observed("yard-field-look", 3600)
        self.sow_due = bool(last and last.get("empty", 0) >= SOW_DUE_BEDS and self.elapsed("yard-sow-mixed", SOW_DUE_AFTER)
                            and self.elapsed("yard-bed-scan", SOW_DUE_AFTER) and not any(
                                not self.elapsed("yard-sow-" + c.get("name", ""), SOW_DUE_AFTER) for c in cfg.get("crops", [])))
        field = self.observed("yard-field-look", 360 if self.sow_due or not wave else 60)
        if cfg.get("crop_targets") and field and "crops" not in field:
            field = None       # refresh older receipts before counting a planting target
        if field is None:
            yield self.action("yard-field-look", "осмотреть свои грядки", {"do": "harvest", "area": cfg["area"], "look": True})
        elif cfg.get('_zone') and __import__('zonefarm').rule(cfg, 'winter') and __import__('zonefarm').winter_cleanup(ctx.data, cfg) and field['beds'] > field['empty']:
            if ctx.used() < 14:
                yield self.action('yard-winter-harvest', 'убрать грядки перед холодами, сохранив выпавшие семена',
                    {'do': 'harvest', 'area': cfg['area'], 'pos': cfg['anchor'], 'all': True})
        elif field["ripe"] or field["dead"]:
            if ctx.used() < 14:
                yield self.action("yard-harvest", "собрать спелое и убрать погибшие растения", {"do": "harvest", "area": cfg["area"]})
        # A ripe crop before its frost (within a game day): picked before it — the frost halves a ripe crop's yield; the
        # unripe is left to the frost: dead of the cold it drops its seed (farmseason.frost_due, 02.11).
        if field and field.get("growing") and ctx.used() < 14:
            for crop, f in farmseason.frost_picks(farmseason.forecast(ctx.data, cfg["anchor"]), field["growing"]):
                key = "yard-winter-frost-" + crop
                if self.elapsed(key, 1800):
                    yield self.action(key, "собрать спелое (%s) до мороза: мороз %s" % (
                        farmseason.RU.get(crop, crop), farmseason.hours_words(f)),
                        {"do": "harvest", "area": cfg["area"], "pos": cfg["anchor"], "what": crop})
        # Harvest goes only to the named stores; food and planting seeds stay reserved.
        if cfg.get('_zone') and __import__('zonefarm').winter_cleanup(ctx.data, cfg):
            for code, amount in ctx.bag():
                if code.startswith('seeds-') and amount > 0:
                    yield self.route_action(cfg, 'yard-winter-seeds-' + code, 'убрать семена на хранение до весны',
                        {'do':'store','what':'='+code,'n':amount,'pos':cfg['seed_store']}, 'barn')
        for store in cfg.get("produce_stores", []):
            keep = cfg.get("food_reserve", 12)
            n = ctx.count(r"^" + re.escape(store["what"])) - keep
            if n > 0:
                # Its store (or the one by it with room); what that did not take — into the nearest store with room
                # from there, the mod's own look (the census is a minute old); keep= leaves the reserve whatever went.
                yield self.route_action(cfg, "yard-store-" + store["what"], "убрать урожай в погреб",
                    [{"do": "store", "what": store["what"], "n": n, "keep": keep, "pos": self.produce_store(store), "optional": True},
                     {"do": "store", "what": store["what"], "keep": keep, "optional": True}], "cellar", ok=r"put [1-9]")
        yield from self.harvest_store_deeds(ctx, cfg, field)
        # The base's orchards (zones «Сад» the farmer keeps): looked at, picked, planted — the harvest's turn (orchardwork.py).
        import orchardwork
        yield from orchardwork.farm_deeds(self, ctx, cfg)
        yield from self.surplus_deeds(ctx, cfg)
        weeds = self.observed('yard-bed-scan', 600)
        if field and field['empty'] and cfg.get('field_y') is not None:
            if weeds is None:
                a, y = cfg['area'], cfg['field_y']
                yield self.action('yard-bed-scan', 'проверить сорняки на грядках',
                    {'do': 'scan', 'box': [a[0], y, a[1], a[2], y + 1, a[3]]})
            elif weeds['count']:
                import farmweeds
                yield self.action('yard-weed', 'выполоть траву с грядок перед посевом',
                    {'do': 'dig', 'cells': weeds['weeds'][:WEED_BATCH], 'only': farmweeds.WEEDS}, ok=r'dug [1-9]')
            elif weeds.get('unknown', 0) > UNSEEN_OK and cfg['area'][0] <= ctx.pos()[0] <= cfg['area'][2] + 1 and cfg['area'][1] <= ctx.pos()[2] <= cfg['area'][3] + 1:
                yield self.action('yard-leave-beds', 'сойти с грядок для проверки', {'do': 'goto', 'pos': cfg['anchor']})
        # A cell or two the farmer's own body hides from the scan does not hold the sowing back: grass left there only
        # takes no seed (sow skips it) and is seen at the next scan (17.10 17:19: Аве walked off the beds and looked
        # everything over again for the one cell she stood on).
        if field and field["empty"] and (cfg.get('field_y') is None or weeds is not None and not weeds['count']
                                         and weeds.get('unknown', 0) <= UNSEEN_OK):
            yield from self.sowing_deeds(ctx, cfg, field["empty"])
        hay = self.observed("yard-hay-stock", 600)
        if hay is None and cfg.get("hay_store"):
            yield self.action("yard-hay-stock", "проверить запас сена в амбаре", {"do": "stock", "pos": cfg["hay_store"], "r": 0, "vr": 0})
        elif hay is not None:
            # Only fresh hay is feed and goes into the troughs' crate (the game's trough takes hay-normal-ud only; a crate keeps
            # one kind — 10.11 e499/e500: aged hay put in the crate shut the fresh bales out, «the container is full for hay-normal-ud»).
            stored = sum(n for c, n in hay.items() if c.startswith("hay-normal"))
            aged = sum(n for c, n in hay.items() if c.startswith("hay-aged"))
            bales = ctx.count(r"^hay-normal")
            if aged and self.available("yard-hay-aged-out"):
                yield self.route_action(cfg, "yard-hay-aged-out", "убрать из ящика сена выдержанное: оно не корм, и ящик держит один вид",
                    [{"do": "take", "what": "hay-aged", "pos": cfg["hay_store"], "n": min(aged, 64)},
                     {"do": "drop", "what": "hay-aged", "n": min(aged, 64)}], "barn", ok=r"dropped")
            grass = ctx.count(r"^drygrass$")
            import farmmeadows
            loose_at, loose = self.barn_grass(cfg)
            # Bales go to the barn by the armful, not one a trip (17.10 20:19–20:21, e182: Аве bound one bale, walked it
            # to the barn of 244 and back, 70% of two hours walking) — unless the troughs' crate runs low or the bag fills.
            if bales and (bales >= HAY_CARRY or stored < HAY_BOUND or ctx.used() >= 13):
                yield self.route_action(cfg, "yard-hay-store", "сложить сено в его ящик", {"do": "store", "what": "hay-normal", "n": bales, "pos": cfg["hay_store"]}, "barn")
            # Hay counted as feed: 8 dry grass fill a trough portion as one bale does (quantityPerFillLevel), and the
            # barn's upper crate held 620 of them on 13.10 while only the 8 bales below were counted — the routine mowed
            # on against «0 of 64», the troughs (bales only) were down to 8, and Аве told the player «сухой травы 114
            # снопов при цели 64». The grass is bound into bales when the troughs' crate runs low (HAY_BOUND).
            have = stored + bales + (grass + loose) // 8
            if grass >= 8 and (have < cfg.get("hay_target", 16) or stored + bales < HAY_BOUND):
                yield self.action("yard-hay-craft", "связать снопы из скошенной травы",
                    {"do": "craft", "what": "hay-normal", "n": min(8, grass // 8)})
            else:
                if loose >= 8 and stored + bales < HAY_BOUND and ctx.used() < 15:
                    yield self.bind_deed(cfg, loose_at, min(64, loose - loose % 8))     # first; mowing, when it rests
            if grass < 8 and have < cfg.get("hay_target", 16):
                if cfg.get('meadows') or farmmeadows.found(self.st):
                    # No scythe (12.10 Аве's iron one gone): one from the base's stores first. Without one there the mow
                    # itself looks round the meadow; its «need scythe» puts the meadows off for two hours and tells the
                    # agent once (farmmeadows.failed, _failed) — not a walk to the meadow every five minutes.
                    d = self.scythe_deed(ctx) if not ctx.count(r"^scythe-") else None
                    if d is not None:
                        yield d
                    elif self.available('yard-hay-tool'):
                        rested = farmmeadows.zone_rested(self.st, time.time())
                        ready = [(key, command) for key, command in list(farmmeadows.patches(cfg))
                                 + list(farmmeadows.found_patches(cfg, self.st))
                                 if self.available(key) and self.elapsed(key, 900)
                                 and not (rested and key.startswith('yard-hay-mow-zone-'))]
                        for key, command in ready:
                            yield self.action(key, 'накосить сена на доступном участке своего двора', command)
                        # Every meadow known is cut bare or resting: look for another round the yard (farmmeadows).
                        probe = None if ready or not self.available('yard-hay-probe') else \
                            farmmeadows.next_probe(cfg, self.st, time.time())
                        if probe:
                            yield self.action('yard-hay-probe', 'поискать луг с высокой травой вокруг двора', probe)
                elif self.elapsed("yard-hay-mow", 900) and cfg.get("meadow"):
                    yield self.action("yard-hay-mow", "накосить сена для животных",
                        {"do": "seq", "steps": [{"do": "goto", "pos": cfg["meadow"]},
                         {"do": "mow", "pos": cfg["meadow"], "r": 12, "swings": 32}]})

    def water_deeds(self, cfg):
        """The irrigation holes kept open for what grows on the beds. Nothing growing (a bare field, winter) — the ice is
        left alone; a hole once opened is not looked at again for WATER_REST: the game's farmland keeps the moisture of the
        water it last found for four days (BlockEntityFarmland: moisture − hours / totalHoursWaterRetention), and at 0 °C
        a hole freezes over again in minutes (21.10 19:25–19:35 e424: Аве broke the ice of three holes and looked at them
        again and again, eight looks and three openings in ten minutes)."""
        import farmwater
        field = self.observed("yard-field-look", 3600)
        if not field or field.get("beds", 0) - field.get("empty", 0) - field.get("ripe", 0) - field.get("dead", 0) <= 0:
            return
        for pos in farmwater.holes(cfg):
            suffix = '-'.join(map(str, pos))
            if not self.elapsed('yard-water-open-' + suffix, WATER_REST):
                continue
            key = 'yard-water-look-' + suffix
            water = self.observed(key, 600)
            if water is None:
                yield self.action(key, 'проверить поливную лунку', {'do':'inspect', 'pos':pos})
            elif water['state'] == 'ice':
                yield self.action('yard-water-open-' + suffix, 'разбить лёд в поливной лунке',
                                  {'do':'water', 'open':True, 'at':pos}, ok='fresh water accessible')
            elif water['state'] == 'blocked':
                self.notice('irrigation-blocked', 'Поливная лунка изменилась: %s; %s. Нужен осмотр.' % (pos, water['block']))

    def sowing_deeds(self, ctx, cfg, empty):
        """Bring a choice of suitable seeds; the native body chooses per-bed N/P/K."""
        crops = [c for c in cfg.get("crops", []) if sow_weather(ctx.data, cfg, c) and c.get("name") not in NOT_IN_GARDEN]
        if not crops or not self.elapsed("yard-sow-mixed", 30):
            return
        if cfg.get("crop_targets"):
            yield from self.targeted_sowing_deeds(ctx, cfg, crops, empty)
            return
        stock = self.observed("yard-seed-stock", 600)
        if stock is None:
            yield self.action("yard-seed-stock", "проверить посевные семена в амбаре",
                              {"do": "stock", "pos": cfg["seed_store"], "r": 0, "vr": 0, "what": "seeds"})
            return
        carried = []
        for crop in crops:
            code = "seeds-" + crop["name"]
            have = ctx.count("^" + re.escape(code) + "$")
            if have:
                # Matcher parses a leading '=' before '|', so an OR list uses plain codes.
                carried.append(code)
            elif stock.get(code, 0) and ctx.used() < 15:
                yield self.action("yard-seeds-" + crop["name"], "взять посевные семена из амбара",
                                  {"do": "take", "what": "=" + code, "pos": cfg["seed_store"],
                                   "n": min(24, empty, stock[code])})
        if carried:
            yield self.action("yard-sow-mixed", "подобрать культуру для каждой грядки и посеять",
                              {"do": "sow", "what": "|".join(carried), "fetch": False,
                               "area": cfg["area"], "n": min(24, empty), "minNutrient": cfg.get('sow_min_nutrient', 20)}, ok=r"sowed [1-9]")


    def targeted_sowing_deeds(self, ctx, cfg, crops, empty):
        """Plant towards the owner's crop counts using fresh field receipts, one crop per batch."""
        field = self.observed("yard-field-look", 360)
        if not field or "crops" not in field:
            yield self.action("yard-field-look", "пересчитать культуры на грядках",
                              {"do": "harvest", "area": cfg["area"], "look": True})
            return
        stock = self.observed("yard-seed-stock", 600)
        for crop in crops:
            name = crop["name"]
            # Seed errands serve the planting action, including its saved delay.
            if not self.available("yard-sow-" + name):
                continue
            target = (cfg.get("crop_targets") or {}).get(name, 0)
            if not isinstance(target, int) or isinstance(target, bool) or target < 0:
                continue
            left = min(empty, target - field["crops"].get(name, 0))
            if left <= 0:
                continue
            if stock is None:
                yield self.action("yard-seed-stock", "проверить посевные семена в амбаре",
                                  {"do": "stock", "pos": cfg["seed_store"], "r": 0, "vr": 0, "what": "seeds"})
                return
            code = "seeds-" + name
            have = ctx.count("^" + re.escape(code) + "$")
            batch = min(24, left)
            take = min(max(0, batch - have), stock.get(code, 0))
            if take and ctx.used() < 15:
                yield self.route_action(cfg, "yard-seeds-" + name, "взять семена для плана хозяина",
                    {"do": "take", "what": "=" + code, "pos": cfg["seed_store"], "n": take}, "barn")
            if have:
                yield self.action("yard-sow-" + name, "сеять по плану хозяина с учётом питания почвы",
                    {"do": "sow", "what": "=" + code, "fetch": False, "area": cfg["area"],
                     "n": min(batch, have), "minNutrient": cfg.get("sow_min_nutrient", 20)}, ok=r"sowed [1-9]")


    def ranked(self, candidates, cfg, now):
        """The zone's deeds by its rules' order (feed before harvest, weed, sow …), with a turn for the starved: a kind of
        work that has had a deed ready for STARVE behind the higher ones goes first for SLICE, then waits again. 17.10
        e149/e155: the pens wanted more than their troughs hold, their looks came every 5 min and the feed stores' every
        10, so the routine fed and looked all day — 134 of 161 beds bare and the grass on them unweeded while Аве «стоит».
        Harvest, weeding and sowing wait as one work of the field (the sowing follows the weeding in the same turn), and a
        wait is forgotten only when its work has been gone FORGET: the beds' deeds vanish for a minute every time their
        look grows old (6 min), and on the live yard the wait began anew each time and never reached STARVE (17.10 16:58)."""
        import zonefarm
        priorities = {r['id']: i + 1 for i, r in enumerate(cfg['_rules'])}
        fy = self.st.setdefault("farmyard", {})
        waiting, seen = fy.setdefault("waiting", {}), fy.setdefault("waiting_seen", {})
        ready = {GROUP.get(kind_of(d), kind_of(d)) for d in candidates
                 if self.available(d.key) and zonefarm.allowed(self.data, cfg, d.key)}
        for k in ready:
            if k and k not in ("winter", "feed"):
                seen[k] = now
                since = waiting.setdefault(k, now)
                if now - since > STARVE + SLICE:
                    waiting[k] = now
        for k in list(waiting):
            if now - seen.get(k, 0) > FORGET:
                waiting.pop(k)
                seen.pop(k, None)

        sow_due = getattr(self, "sow_due", False)

        def rank(d):
            k = kind_of(d)
            p = priorities.get(k, 0)
            g = GROUP.get(k, k)
            starved = g in waiting and now - waiting[g] > STARVE
            if sow_due and k in ("weed", "sow") and "harvest" in priorities:
                p = min(p, priorities["harvest"] - 0.5)      # the field's sowing before its picking (deeds)
            return (min(p, 1.5) if starved else p, p)
        return sorted(candidates, key=rank)

    def tick(self, brain, entries):
        import occupation
        if occupation.gate(self, brain, entries):
            return                          # a resident with a soul: its occupation and instinct (occupation.py)
        self.brain = brain
        self.take_outside()
        now = time.time()
        if now < self.next_at or self.busy() or self.paused() or routine.handoffs.held(routine.HOLD, self.id, now):
            return
        self.next_at = now + 5
        cfg = profile(self.data, self.id)
        if not cfg:
            return
        import zonefarm
        if cfg.get('_zone'):
            zonefarm.load_memory(self, cfg)
            # Disabled chains must not produce errands or supervision events.
            if not zonefarm.rule(cfg, 'feed'): cfg['pens'] = []
            if not zonefarm.rule(cfg, 'milk'): cfg['milking'] = dict(enabled=False)
        if self.st.get("job"):
            self.recover(entries, brain)
            job = self.st.get("job")
            ctx = routine.Ctx(self.data, self.id, entries)
            if job and not ctx.busy() and now - job["at"] > 120:
                self._failed(job, "Итог отсутствует; потребуется повторный осмотр", brain)
                self.st["job"] = None
                self.save()
            return
        ctx = routine.Ctx(self.data, self.id, entries)
        if not ctx.body() or ctx.busy():
            return
        if math.dist(ctx.pos(), cfg["anchor"]) > cfg.get("radius", 100):
            self.notice("outside", "Ты за пределами своего двора; автоматический обход ждёт возвращения.")
            self.save()
            return
        self.last_ctx = ctx
        entry = ctx.entries.get(self.id) or {}
        self.events_path = os.path.join(self.data, entry["events"])
        candidates = self._guarded(self.deeds(ctx, cfg))
        if cfg.get('_zone'):
            candidates = self.ranked(list(candidates), cfg, now)
        deed = routine.life_deed(ctx, self, now) or next(     # (Д5 step 5: danger and the body first)
            (d for d in candidates if self.available(d.key) and (not cfg.get('_zone') or
             (zonefarm.allowed(self.data, cfg, d.key) and zonefarm.prepare(cfg, d)))), None)
        if deed is None:
            self.st["current"] = {"key": "yard-watch", "label": "двор осмотрен, слежу за хозяйством"}
            self.next_at = now + 20
            self.save()
            return
        self.st["current"] = {"key": deed.key, "label": deed.label}
        if cfg.get('_zone') and getattr(deed, 'life_imp', None) is None and not zonefarm.gate(self, cfg, deed):
            # (a tree's danger or body deed is not the zone's work: no zone look before it — the review of Д5 step 5)
            self.st['current']['label'] = 'Осмотр зоны перед: ' + deed.label
            self.save()
            return
        self.thread = threading.Thread(target=self._start, args=(deed, brain), daemon=True)
        self.thread.start()


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Краткий осмотр автономного хозяйства; игровые приказы не отправляет.')
    parser.add_argument('--bot', type=int, required=True)
    parser.add_argument('--data', default=ctl.data_path())
    args = parser.parse_args()
    cfg = profile(args.data, args.bot)
    rt = FarmRoutine(args.data, args.bot)
    ctx = routine.Ctx(args.data, args.bot, ctl.bots_list())
    state = rt.st.get('farmyard') or {}
    result = {'enabled': bool(cfg), 'scope': 'двор игрока', 'routine': rt.summary(),
              'last': state.get('last_receipt'),
              'observations': {k.removeprefix('yard-'): dict(v.get('value') or {}, age_s=round(time.time() - v.get('at', 0)))
                               for k, v in (state.get('observations') or {}).items()}}
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))


if __name__ == '__main__':
    main()

