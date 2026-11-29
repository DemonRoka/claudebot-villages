"""The village's common board: useful work whatever the role, for a resident whose playbook has nothing now.

20.10: «Никогда не стоять без дела. Если дел в распорядке нет, житель берёт следующее полезное дело с общей
доски деревни: хворост, глина, рубка, корни в запас, рыбалка, руда, разнос по складу. Пустой распорядок не ждёт 20
минут». The measure that day: 26–52 % of an hour without an order in Смоляной Бор; a woodcutter whose one deed (felling
acacia) was set aside after its failures stood until his agent was asked, once in 20 minutes.

The board is the playbook's last part (routine.plan): it is reached only when every deed before it is done, set aside or
held. Its deeds are the routine's own, made as for a role (the same keys: a failure sets them aside as anywhere), and:
- in the hours of work only (the character's schedule): never in the hours of sleep or leisure — those stay as they are;
- the item the village is shortest of first (its stores by the census against a stock per resident); food first of all
  while the village has food for fewer than LOW days;
- claimed: while one resident is at an item, the next free one takes the next item;
- what it gathered goes to the store once a bag's worth is carried (the «разнос по складу»).
"""
import jsonio
import re
import time

import thresholds

# item, words, what it stocks (the census), how many the village keeps per resident
ITEMS = (
    ("sticks", "хворост", r"^stick$", 24),
    ("firewood", "дрова", r"^firewood$", 16),
    # the fire's fuel before firewood (12.11: «лучше накопать торфа, который тоже есть в округе»): dug where seen
    ("peat", "торф", r"^peatbrick$", 16),
    ("clay", "глина", r"^clay-", 16),
    ("logs", "рубка", r"^log-placed-", 24),
    ("roots", "корни в запас", r"^(cattailroot|tuleroot|papyrusroot)$", 12),
    # the fire's kindling (03.11 прогон ×1: «костёр не сложился» — no dry grass — 11 times in 4 days): a fire takes 1, a pit
    # kiln 10, a torch 2
    ("drygrass", "сухая трава", r"^drygrass$", 4),
)
# What it carries to the store once it holds this many of it over what it keeps for its own work.
# Clay at a full stack (64, one place) — not at every 16 (16.11 «Проба» e170: Забава and Ярополк dug four blocks, 16–20
# clay, and walked them 50–100 m to the store, round and round every minute and a half, read as «туда-обратно clay-red»).
CARRY = {r"^stick$": (16, 8), r"^firewood$": (16, 8), r"^peatbrick$": (16, 8), r"^clay-": (64, 0), r"^log-placed-": (16, 0), r"^drygrass$": (12, 10)}
LOW = thresholds.FOOD_DAYS_LOW              # 10 days of food (foodbudget.LOW_DAYS): under this, food first
FULL = 2.0                  # an item with twice its stock (food for twice LOW days) is left off the board
# Firewood is split from the store's logs: only up to its stock (20.10 11:30 Чеслава, Олеся, Ратибор took logs from the
# store and split them with firewood over the stock already).
CAP = {"firewood": 1.0, "drygrass": 1.0}
# Felling fills a bag: one pine gave 13 logs and 3 sticks and Ратибор's 15 places left the rest on the ground («forestry
# collection incomplete», 20.10 11:34) — felled only with this many places at most taken.
ROOM = {"logs": 10}
# A failure of an item takes it off the board for the whole village (20.10 11:30–11:36: the reeds round Смоляной Бор dug
# out, «накопать корней» failed in turn for Чеслава, Олеся and Ратибор): 30 min, then 1 h, 2 h, 4 h; a success clears it.
OFF_MIN, OFF_MAX = 1800, 4 * 3600
# Not food nor ore: their failures are one resident's (no way to the pond, the game ran off, a bag full) — 20.10 12:1x
# one fishing failure took fishing off for the whole village for an hour with food for 0.9 days.
PERSONAL = {"fish", "hunt", "ore"}


def _off_path(data):
    import os
    return os.path.join(data, "claudebots", "board-off.json")


def off_items(ctx):
    """{item: [until, failures in a row]} of the village now."""
    import ctl
    raw = ctl.read_json(_off_path(ctx.data)) or {}
    return raw.get(str(ctx.vid)) or {}


def _set_off(data, vid, item, failed):
    import ctl
    path = _off_path(data)
    raw = ctl.read_json(path) or {}
    place = raw.setdefault(str(vid), {})
    if failed:
        n = int((place.get(item) or [0, 0])[1]) + 1
        place[item] = [round(time.time() + min(OFF_MAX, OFF_MIN * 2 ** (n - 1))), n]
    elif item in place:
        del place[item]
    else:
        return
    try:
        jsonio.write(path, raw)
    except OSError:
        pass


LEASE = {}                  # (village, item) -> (resident, until): one resident at an item at a time
LEASE_SEC = 600


def _tied(d, item):
    """The deed's own hooks, and its end told to the board: a failure takes the item off for the village; a deed done
    keeps the item this resident's for LEASE_SEC (its next steps), the others take other items meanwhile."""
    done, fail = d.done, d.fail

    def on_done(r, c, msg):
        LEASE[(c.vid, item)] = (c.id, time.time() + LEASE_SEC)
        _set_off(c.data, c.vid, item, False)
        if done:
            done(r, c, msg)

    def on_fail(r, c, msg):
        if fail:
            fail(r, c, msg)
        LEASE.pop((c.vid, item), None)
        if item in PERSONAL:
            return                          # its own way there, its own game: set aside for this resident only
        _set_off(c.data, c.vid, item, True)
        r.note("доска: «%s» снято для всей деревни до %s" % (item, time.strftime(
            "%H:%M", time.localtime((off_items(c).get(item) or [time.time()])[0]))))
    d.done, d.fail = on_done, on_fail
    return d


def work_hours(ctx):
    """The character's schedule says work (or anything) now; no character — the routine's own day."""
    import lifetree
    import routine
    m = routine.mind_of(ctx)
    if m is None:
        return not lifetree.sleep_night(ctx)    # (no sleep in this world: the night is for work too — 17.11 №3)
    try:
        return m.slot(ctx.hour()) in ("work", "any")
    except Exception:      # noqa: BLE001 — a half-read character: as a day without one
        return not lifetree.sleep_night(ctx)


def shortage(ctx, rx, per, unknown=0.5):
    """Of the village's stock of the item (stores by the census, bags of the residents), the share there is: 0 — none."""
    import routine
    have = routine.stored(ctx, rx)
    if have is None:
        return unknown                      # the census does not know: in the middle (a capped item: as full)
    have += sum(ctx.count(rx, r) for r in ctx.residents())
    return have / float(per * max(1, len(ctx.residents())))


# Room for a stock (31.10 Железный Брод №22: «впрок» and the board dug clay and split firewood with every basket full and
# the woodpile at its 256 — the loads stayed in the bags, 16 of 16, and the scouting's probe station, the mine's stair and
# the pickaxe stood «девать некуда»). A stock is gathered only where it can lie.
ROOM_KEEP = 4               # free places of the stores a stock leaves for what the village's work brings (occupation.BOX_ROOM_MIN)
BAG_KEEP = 4                # free places of its own bag a resident keeps when it gathers for the stock
ROOMED = ("sticks", "firewood", "peat", "clay", "logs", "drygrass")


def no_room(ctx, item):
    """Why a load of the item for the village's stock has nowhere to lie now (words), or None: firewood — the woodpiles by
    the store (none yet: its place is found with the first load); logs — a stack of the village's wood with room, else the
    stores; the rest — the stores, their last ROOM_KEEP places left free; and the resident's own bag BAG_KEEP places free."""
    if item not in ROOMED:
        return None
    try:
        free_bag = 16 - int(ctx.used() or 0)
    except Exception:      # noqa: BLE001
        free_bag = 16
    if free_bag < BAG_KEEP:
        return "в сумке свободно мест %d" % free_bag
    if item == "firewood":
        import woodpile
        left = woodpile.room(ctx)
        return None if left is None or left >= 16 else "поленница у склада полна"
    if item == "logs":
        try:
            import woodstack
            if woodstack.room_of(ctx, ctx.wood()):
                return None
        except Exception:      # noqa: BLE001
            pass
    try:
        import occupation
        free, full = occupation.stores_room(ctx)
    except Exception:      # noqa: BLE001
        return None
    if full:
        return "склады полны (%s)" % full
    if free is not None and free <= ROOM_KEEP:
        return "склады полны (мест почти нет)"
    return None


def reached(ctx, item):
    """Words why the board has nothing more to do at the item now (its stock is reached, or nowhere to lay it), or None.
    Looked at afresh, not by the minute's order — the occupation «доска» with a named item (occupation.d_board) asks it at
    every pass (19.11 «Проба» e233: «доска: дрова» split and stored firewood round and round with 128 in stock of 64)."""
    row = next((r for r in ITEMS if r[0] == item), None)
    if row is None:
        return None                         # (fish, hunt, ore: no stock of the board's to reach)
    _, words, rx, per = row
    try:
        share = shortage(ctx, rx, per, unknown=0.0)     # (a census that does not know: not «reached» — it was asked for)
        cap = CAP.get(item, FULL)
        if share >= cap:
            return "запас «%s» достигнут (хватает от %.1f нормы деревни)" % (words, cap)
        why = no_room(ctx, item)
        if why:
            return "«%s» класть некуда: %s" % (words, why)
    except Exception:      # noqa: BLE001 — no judging: the item goes on as asked
        return None
    return None


def wanted(ctx, item, share):
    """The board stocks the item now: under its stock (FULL, a capped one — CAP) and with room for it (no_room)."""
    if item != "ore" and share >= CAP.get(item, FULL):
        return False
    return no_room(ctx, item) is None


def food_days(ctx):
    try:
        import foodbudget
        return foodbudget.budget(ctx)["days"]
    except Exception:      # noqa: BLE001
        return None


def put_refused(ctx, code, n):
    """The putaway would refuse it (macros.s_putaway's own guards): the soul's goal or begun work holds it, or its agent took
    it out of a store a moment ago. 16.11 «Проба» e175: the board's «на склад: clay-red ×35» for Марфа — «нельзя: clay-red
    житель только что сам взял со склада» (21:31), and 15.11 «… держит цель «котелок»» — a deed offered only to fail."""
    try:
        import occupation
        if occupation.putaway_guard(ctx.data, ctx.id, code, n):
            return True
    except Exception:      # noqa: BLE001 — no judging: offered as before
        pass
    try:
        import macros
        return bool(macros.agent_took_lately(code, data=ctx.data, bot=ctx.id))
    except Exception:      # noqa: BLE001
        return False


def carry_home(ctx, rt):
    """Things of the board carried over a bag's worth: to the store (what its building in hand needs stays)."""
    import routine
    if not ctx.view.get("stores"):
        return None
    need = routine.construction_need(ctx)
    # Not what it just took from a store for some work, nor the firewood of a charcoal pit it lays (20.10 11:29–11:31
    # Твердислав: «на склад: firewood ×32» and «взять со склада: firewood» for the pit, eight times in a row) — as tidy().
    import charcoal_duty
    recent = routine.taken_lately(ctx)
    coal = charcoal_duty.working(ctx, rt)
    for rx, (at, keep) in CARRY.items():
        code, n = ctx.best(rx)
        if not code or code in recent or (code == "firewood" and coal):
            continue
        if code == "drygrass":
            keep = max(keep, routine.grass_keep(ctx))     # the steward's working supply (e33: carried off, taken back)
        k = ctx.count(r"^" + re.escape(code) + "$") - keep - need.get(code, 0)
        if k >= at and rt.flag("nostore-" + code, 0) < time.time() and not put_refused(ctx, code, k):
            return routine.Deed("board-put-" + code, "на склад: %s ×%d" % (code, k), ["putaway", code, "n=%d" % k],
                                ok=r"put [1-9]", quiet=True,
                                fail=lambda r, c, msg, code=code: routine.store_full(r, c, msg, code))
    return None


def item_deeds(ctx, rt, item):
    """The routine's own deeds for an item of the board."""
    import routine
    if item == "sticks":
        yield routine.gather_land(ctx, "stick", 16)
    elif item == "firewood":
        yield routine.gather_land(ctx, "firewood", 16)
    elif item == "peat":
        yield routine.gather_land(ctx, "peat", 16)
    elif item == "clay":
        yield routine.gather_land(ctx, "clay", 16)
    elif item == "drygrass":
        if ctx.count(r"^(knife|scythe)-"):     # mown (not taken out of the store it is for)
            yield routine.hay_deed(ctx, swings=24)
    elif item == "logs":
        yield routine.woodcut(ctx, ctx.wood())
    elif item == "roots":
        yield from routine.root_stock(ctx, rt)
    elif item == "fish":
        import fishwork
        yield from fishwork.plan(ctx, rt)
    elif item == "hunt":
        import huntwork                     # (by day, with a knife: no pole needed — 20.10 Вышата had none)
        yield from huntwork.plan(ctx, rt)
    elif item == "ore":
        yield from routine.copper_finds(ctx, rt)


ORDER = {}                  # village -> (when, its order): the census read once a minute, not at every look (~0.5 s)
ORDER_EVERY = 60


def order(ctx):
    """The board's items, the most needed first: [(share, item, words)]."""
    import stocks
    key = (ctx.vid, stocks.scope_key())     # (inside storeknow.words: by what that resident knows)
    got = ORDER.get(key)
    if got and time.time() - got[0] < ORDER_EVERY:
        return got[1]
    rows = [(shortage(ctx, rx, per), item, words) for item, words, rx, per in ITEMS]
    days = food_days(ctx)
    # food for fewer than LOW days: before every other item (below 0), else by its share as they
    fish = 0.5 if days is None else (days / LOW - 1 if days < LOW else days / LOW)
    rows.append((fish, "fish", "рыбалка"))
    rows.append((fish + 0.01, "hunt", "охота"))      # food as fish is, next to it
    rows.append((0.9, "ore", "руда"))          # copper lying round the village: when the stocks are fair
    rows.sort(key=lambda r: r[0])
    ORDER[key] = (time.time(), rows)
    return rows


def deeds(ctx, rt, hands=False):
    """The board's deeds for this resident now (routine.plan, last of all). hands: a soul's idle hands (lifetree.idle_hands)
    — at any stage of the village (the stage counts knives and an axe of the role days: «Железный Брод» with bronze stood at
    stage 1, and the board gave its waiting hands nothing)."""
    if getattr(ctx, "vid", None) is None or not hasattr(rt, "flag") or (not hands and ctx.stage() < 2) or not work_hours(ctx):
        return
    d = carry_home(ctx, rt)
    if d is not None:
        yield d
    if ctx.used() >= 16:
        # A full bag gathers nothing (tidy() makes room first). One place free will do: a gathering is one stack, and a
        # bag's worth goes to the store (20.10 Вышата stood at 15 of 16 — his crafter's things — the board shut at 14).
        return
    off = off_items(ctx)
    now = time.time()
    for share, item, words in order(ctx):
        if item in CAP:
            # Looked at afresh, not by the minute's order, and not at all while the census does not know (20.10 12:35
            # four residents at «доска: дрова» at once, 145 firewood in the village over its 112).
            rx, per = next((rx, per) for it, _, rx, per in ITEMS if it == item)
            share = shortage(ctx, rx, per, unknown=CAP[item])
        if not wanted(ctx, item, share):
            continue                            # its stock is full, or nowhere to lay it: the stores are not filled for nothing
        if float((off.get(item) or [0])[0]) > now:
            continue                            # failed lately for someone of the village: not handed to the next
        held = LEASE.get((ctx.vid, item))
        if held and held[0] != ctx.id and held[1] > now:
            continue                            # a neighbour is at this item: the next one for this resident
        if ctx.used() > ROOM.get(item, 16):
            continue
        for d in item_deeds(ctx, rt, item):
            if d is None or d.fn is not None:
                continue                        # (a want posted to the neighbours is no work of its own)
            d.claim = True                      # one resident at an item: the next free one takes the next
            if not d.label.startswith("доска"):
                d.label = "доска: %s — %s" % (words, d.label)
            yield _tied(d, item)


# ---- the builders' wants (31.10 Железный Брод №26: «если жителям нечем заняться, пускай строят дома») ----
# A board project's builder posts what its building lacks (routine.hut, finish_huts: hay bales for the roof, logs for
# the walls); a helper of «стройка» brings it: the store's first, else gathered, tied or mown — and the routine's gives()
# (lifetree, before the occupation) hands it over when the builder is free and near.
HELP_RX = re.compile(r"^(hay-normal|drygrass|log-placed-|stone-|clay-|stick$|firewood$|cattailtops$|thatch$)")
HELP_ROUND = {"hay-normal": 4, "log-placed-": 16}       # brought at a time (a bale is 8 dry grass to mow)


def builders(ctx):
    """Neighbours building a board project now (its builder, the project begun: design, gather, build)."""
    import routine
    return {p.get("builder") for p in routine.projects_open(ctx) if p.get("state") in ("design", "gather", "build")
            and p.get("builder") in ctx.residents() and p.get("builder") != ctx.id}


def build_wants(ctx):
    """[(want, short)] of the builders' open wants a helper can bring, the oldest first: short — what is still to bring
    over what this resident holds of it."""
    import routine
    who = builders(ctx)
    out = []
    for w in sorted(ctx.view.get("wants") or [], key=lambda w: w.get("at") or 0):
        item = str(w.get("item") or "")
        if w.get("for") not in who or not HELP_RX.match(item):
            continue
        if item.startswith("log-placed-") and not routine.live_log_want(ctx, w):
            continue
        short = int(w.get("n") or 0) - ctx.count(routine.want_rx(item))
        if short > 0:
            out.append((w, short))
    return out


def build_help(ctx, rt):
    """A helper's deeds for the builders' wants (build_wants): the bale tied of the dry grass it has, the grass mown
    (a knife or scythe), the rest from the store or the land as the routine gathers it."""
    import routine
    for w, short in build_wants(ctx):
        item = w["item"]
        k = min(short, next((n for pre, n in HELP_ROUND.items() if item.startswith(pre)), short))
        if item == "hay-normal":
            dg = ctx.count(r"^drygrass$")
            d = routine.store_exact(ctx, "hay-normal-ud", k)
            if d is None and dg >= routine.HAY_GRASS:
                n = min(k, dg // routine.HAY_GRASS)
                d = routine.Deed("bales-help", "связать снопы ×%d" % n, ["craft", "what=hay-normal", "n=%d" % n], night=True)
            elif d is None:
                d = routine.gather(ctx, "drygrass", routine.HAY_GRASS * k - dg)
        else:
            d = routine.gather(ctx, item, k)
        if d is None or d.fn is not None:
            continue                            # nothing to bring it with here (no knife, no axe), or only a want
        d.label = "помочь стройке (%s): %s ×%d — %s" % (ctx.name(w["for"]), item, short, d.label)
        yield d
