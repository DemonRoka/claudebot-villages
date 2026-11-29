"""Surface prospecting from real, localized 1.22.7 pick readings; no world/ore lookup."""
import html
import json
import math
from pathlib import Path
import re
import time

import minework as mw

GRADES = ("Очень низкая", "Низкая", "Хорошая", "Высокая", "Очень высокая", "Сверхвысокая")
DEFAULT_TARGETS = ("nativecopper", "cassiterite")
CHUNK_SIZE = 32


def chunk(pos):
    return [math.floor(pos[0]/CHUNK_SIZE), math.floor(pos[-1]/CHUNK_SIZE)]


def chunk_center(key):
    return [n*CHUNK_SIZE+CHUNK_SIZE//2 for n in key]


def chunk_rect(key):
    x,z=[n*CHUNK_SIZE for n in key]
    return [x,z,x+CHUNK_SIZE-1,z+CHUNK_SIZE-1]


def in_chunk(pos, s):
    return not s.get("chunk") or chunk(pos)==s["chunk"]


def in_place(pos, s):
    """Of the place measured: its chunk, or for a shown place (no chunk) within 16 m of it."""
    if s.get("chunk") or not s.get("spot"):
        return in_chunk(pos, s)
    return math.dist([pos[0], pos[-1]], s["spot"]) <= 16


def density(result):
    """Only a completed native density report qualifies. Values are those shown to a player."""
    if result.get("mode") != "density" or result.get("samplesNeeded") != 0 or not result.get("origin"):
        return []
    names = mw.read(Path(__file__).with_name("mineral_names.json"), {})
    rows = []
    for line in result.get("text", "").splitlines():
        plain = html.unescape(re.sub(r"<[^>]*>", "", line)).strip()
        match = re.fullmatch(r"(.+?),\s*(.+?)\s*\(([\d.,]+)‰\)", plain)
        if not match or match[1] not in GRADES or match[2] not in names:
            continue
        rows.append({"ore": names[match[2]], "grade": GRADES.index(match[1]),
                     "label": match[1], "ppt": float(match[3].replace(",", "."))})
    return rows


def qualified(result, targets):
    return sorted((r for r in density(result) if r["ore"] in targets and r["grade"] >= 2 and r["ppt"] > 0),
                  key=lambda r: (r["grade"], r["ppt"]), reverse=True)


def points(center, radius=320):
    """Actual world chunk centres, in expanding rings outside the village core."""
    radius=max(0,min(320,radius))
    cx,cz=center[0],center[-1]
    out=[]
    for ix in range(math.floor((cx-radius)/32),math.floor((cx+radius)/32)+1):
        for iz in range(math.floor((cz-radius)/32),math.floor((cz+radius)/32)+1):
            p=chunk_center([ix,iz]); x,z=p[0]-cx,p[1]-cz
            if 64<=math.hypot(x,z)<=radius:out.append(p)
    out.sort(key=lambda p:(math.ceil(max(abs(p[0]-cx),abs(p[1]-cz))/32),
                           (math.atan2(p[0]-cx,cz-p[1])+2*math.pi)%(2*math.pi)))
    return out


def scouting(ctx):
    """The base's prospector (prospector.py): every chunk in rings from the base measured and kept, no mine opened."""
    return bool(mw.profile(ctx.data, ctx.id).get("scout"))


class Rings:
    """Chunk centres ring after ring round the centre's own chunk — square rings of chunks, in each by the angle from
    north clockwise — counted when asked, not listed (22.10: «идти центробежными кругами от базы, обследуя чанк
    за чанком»; the scout goes on for kilometres, 2k+1 chunks a side at ring k)."""

    def __init__(self, center, rings):
        self.key = chunk([center[0], center[-1]])
        self.rings = max(0, int(rings))
        self.cache = {}

    def __len__(self):
        return (2*self.rings+1)**2

    @staticmethod
    def ring_of(i):
        return math.ceil((math.sqrt(i+1)-1)/2) if i > 0 else 0

    def ring(self, k):
        if k not in self.cache:
            cells = [(dx, dz) for dx in range(-k, k+1) for dz in range(-k, k+1) if max(abs(dx), abs(dz)) == k]
            cells.sort(key=lambda c: (math.atan2(c[0], -c[1])+2*math.pi) % (2*math.pi))
            self.cache[k] = cells
        return self.cache[k]

    def __getitem__(self, i):
        if not 0 <= i < len(self):
            raise IndexError(i)
        k = self.ring_of(i)
        dx, dz = self.ring(k)[i-((2*k-1)**2 if k else 0)]
        return chunk_center([self.key[0]+dx, self.key[1]+dz])


def completed_chunks(ctx):
    books = [mw.ledger(ctx)]
    if scouting(ctx):
        # Measured by anyone (Нарам's chunks too) is measured: the scout takes no second reading of it.
        books += [mw.read(p, {}) for p in (Path(ctx.data)/"claudebots").glob("*/mine-ledger.json") if p.parent.name != str(ctx.id)]
    return {tuple(chunk(r["origin"])) for b in books for r in (b or {}).get("readings", [])
            if r.get("mode")=="density" and r.get("samplesNeeded")==0 and r.get("origin") and r.get("text")}


def migrate(ctx, s):
    """Finish an old series/pit first; old sector visits never count as measured chunks."""
    if s.get("layout")=="chunks32":return True
    if s.get("samples") or s.get("pit") or s.get("candidate"):return False
    s["previousRoute"]={k:s[k] for k in ("layout","index","sector","arrived","local","tried") if k in s}
    s.update(layout="chunks32",index=0,local=0,samples=[],tried=[],moves=0)
    for k in ("arrived","sector","chunk","approach"):s.pop(k,None)
    save(ctx,s)
    return True


def state(ctx):
    import minevisit
    visit = minevisit.active(ctx)
    if visit:return visit["survey"]
    import minedevelop
    development=minedevelop.state(ctx)
    return development if development is not None else mw.ledger(ctx).get("survey", {"index": 0, "local": 0, "samples": [], "tried": [], "visits": []})


def save(ctx, s):
    b = mw.ledger(ctx)
    if (b.get("visit") or {}).get("status") == "active" and not scouting(ctx):
        b["visit"]["survey"] = s
    elif s.get("commissionAt"):
        b["development"] = s
    else:
        b["survey"] = s
    mw.publish(ctx, b)


def walk(ctx, key, title, target, fail=None):
    """Short native paths also work from old benches that have no registered building doorway."""
    from routine import Deed
    a=[ctx.pos()[0],ctx.pos()[-1]]
    b=[target[0],target[-1]]
    distance=math.dist(a,b)
    fraction=min(1,24/max(.01,distance))
    x,z=[a[i]+(b[i]-a[i])*fraction for i in range(2)]
    # Not %g: it rounds six digits (504844.5 → 504844); no trailing zeros either (x=752, not 752.00).
    num=lambda v:("%.2f"%v).rstrip("0").rstrip(".")
    return Deed(key,title,["goto","x="+num(x),"z="+num(z),"near=2"],fail=fail or failure,quiet=True)


def journey(ctx, rt, key, title, target):
    yield walk(ctx,key,title,target)


MISSES = 6         # failed samples and steps in a row at one chosen place before it is given up
SIDES = 8          # sides walked to and dug at since the last sample before the place is given up
SIDES_ALL = 20     # and in all at one place
# The place's own state, dropped with it.
PLACE_KEYS = ("arrived", "chunk", "approach", "centerFallback", "spot", "aim", "misses", "spots", "localAtSample",
              "stations", "noStation", "stationWhy", "legFails")


def next_site(ctx, s, why):
    if scouting(ctx):
        import prospector
        prospector.place_done(ctx, s, why)
        for k in PLACE_KEYS+("falling","risks","noPit"):s.pop(k,None)
        save(ctx, s)
        return
    if why == "нет трёх безопасно доступных выходов породы":
        import minevillage
        minevillage.site_news(ctx, s.get("index", 0), s.get("sector"))
    s.setdefault("visits", []).append({"index": s.get("index", 0), "sector":s.get("sector"), "why": why, "at": time.time(),
                                       "samples": len(s.get("samples", []))})
    s.update(index=s.get("index", 0)+1, local=0, samples=[], tried=[], moves=0)
    for k in PLACE_KEYS:s.pop(k,None)
    save(ctx, s)


def receipt(rt, ctx, msg):
    mw.receipt(rt, ctx, msg)
    s = state(ctx)
    if msg.startswith("prospect "):
        result = json.loads(msg[9:])
        scout = scouting(ctx)
        if not scout:
            # (the scout tells the base once a ring, prospector.news_deeds: a line a chunk would wake every agent there)
            import minevillage
            minevillage.survey_news(ctx, result)
        if result.get("samplesNeeded")==0 and result.get("mode")=="density" and result.get("origin") and not in_place(result["origin"],s):
            # The pick can still carry an earlier abandoned series. Its genuine
            # report is stored, but cannot complete the newly requested chunk.
            s.update(samples=[],tried=[],local=0,moves=0)
            s.pop("arrived",None)
            save(ctx,s)
            return
        import minevisit
        if minevisit.result(ctx, s, result):
            save(ctx, s)
            return
        if result.get("mode") == "node":
            s["node"] = result
            save(ctx, s)
            return
        if result.get("reset"):
            s["samples"] = []
        s.setdefault("samples", []).append(result["pos"])
        # A sample taken: the sides and misses are counted afresh for the next one.
        s.update(localAtSample=s.get("local", 0), misses=0)
        s.pop("aim", None)
        if result.get("samplesNeeded") == 0:
            if scout:
                # The reading is the find (kept in the ledger by mw.receipt above): no mine, on to the next chunk; tin or
                # iron in it — on the village's board too (27.10 Железный Брод).
                import prospector
                try:
                    prospector.reading_found(rt, ctx, result)
                except Exception as ex:      # noqa: BLE001 — the board's record never costs the reading
                    rt.note("находка на доску не записалась: %s" % ex)
                next_site(ctx, s, prospector.MEASURED)
                return
            targets = (mw.profile(ctx.data, ctx.id).get("survey") or {}).get("targets", DEFAULT_TARGETS)
            good = qualified(result, targets)
            if good:
                s["candidate"] = {"reading": result, "best": good[0], "at": time.time()}
                save(ctx, s)
            else:
                next_site(ctx, s, "показание ниже Хорошей для нужной руды")
        else:
            save(ctx, s)


def failure(rt, ctx, msg):
    rt.set_flag("mine-view", None)
    s = state(ctx)
    if s.get("candidate"):
        mw.failure(rt,ctx,str(msg))
        return
    if s.get("arrived") or s.get("samples"):
        # At the chosen place a sample or a step that failed is one spot less, not the place given up (19.10:
        # «если нпс уже выбрал место для взятия пробы, нужно её взять тут»; Нарам left places with one or two samples
        # taken after a single failed deed). Six in a row give it up.
        aim = s.pop("aim", None)
        if aim and aim not in s.setdefault("tried", []):
            s["tried"].append(aim)
        s["misses"] = s.get("misses", 0) + 1
        s.setdefault("pathFailures", []).append({"at": time.time(), "why": str(msg)[:200], "local": s.get("local", 0)})
        s["pathFailures"] = s["pathFailures"][-16:]
        if s["misses"] < MISSES:
            save(ctx, s)
            return
    # A failed footpath to the place is a visited place, never an excuse to dig through it.
    next_site(ctx, s, str(msg)[:200])


def approach_failure(rt, ctx, msg):
    """A blocked centre allows nearby positions in that same chunk (by a shown place, within 16 m of it), not another
    chunk's sample."""
    rt.set_flag("mine-view",None)
    s=state(ctx)
    s["legFails"]=s.get("legFails",0)+1
    if (s.get("chunk") or s.get("spot")) and in_place(ctx.pos(),s):
        s["arrived"]=list(ctx.pos())
        s["centerFallback"]=str(msg)[:200]
        save(ctx,s)
    elif s.get("approach",0)<4 and s["legFails"]<LEG_FAILS:
        s["approach"]=s.get("approach",0)+1
        save(ctx,s)
    else:failure(rt,ctx,msg)


FAR_LEG = 28       # farther than this from the side of the chunk aimed at, the scout's walk turns its legs aside (travel_leg)
LEG_FAILS = 8      # legs of the way to one place failed in all (turned or not) before the place is given up, with the reason


def travel_leg(ctx, s, key, target, approach):
    """The scout's walk to a chunk's middle (the side tried: `target`). Near it, straight there; farther, the next leg of
    24 m (walk) turned aside after each one that failed (TURNS: half a radian one way, the other, a whole one…), and straight
    again once a turned one got through. e487, 25.10 16:00–16:02 live: from 80 m off the legs to c15998_15991 kept one line
    within 6° (only the target moved, 8 m a try), and all three met the same hollow at 511862 115 511598 — «the way I found
    failed», «no path»; then the agent's legs the same way, a hole no way out of on foot."""
    from routine import Deed
    here = ctx.pos()
    far = math.dist([here[0], here[-1]], target)
    aim = target
    turned = far > FAR_LEG and approach > 0
    if turned:
        a = math.atan2(target[1]-here[-1], target[0]-here[0]) + TURNS[min(approach, len(TURNS)-1)]
        aim = [here[0]+far*math.cos(a), here[-1]+far*math.sin(a)]
    d = walk(ctx, key, "подойти к центру чанка для замера" + (" (в обход)" if turned else ""), aim, fail=approach_failure)
    if turned:
        d.done = leg_through
    elif far <= 24:
        d.done = walked_near(target)        # the last leg (walk: 24 m a leg): straight at the middle
    return d


ARRIVED = re.compile(r"arrived at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)")
ON_WATER = re.compile(r"swimming there|the place is on the water")


def walked_near(target):
    """The last leg to a place's middle answered «arrived» short of it — the middle in the ground, in water, under a
    ledge («next to …, where one cannot stand»). Standing in the place is arrived: the station finds its own spot within
    4–8 m of the middle and walks there itself (ProbePit.cs WalkTo), the pick reads the chunk from any of its cells. Out of
    the place — another side, as a failed walk (approach_failure). 31.10 Железный Брод №21: Мирослав stood 5.3 m off
    512080 513776 in its chunk, «arrived … next to», plan wanted 4 m — the same walk three times, and the occupation
    «разведка руды» ended with «уже пробовал(а) и не вышло: подойти к центру чанка для замера»."""
    def done(rt, ctx, msg):
        m = ARRIVED.search(str(msg or ""))
        pos = [float(v) for v in m.groups()] if m else ctx.pos()
        if not pos:
            return
        s = state(ctx)
        if scouting(ctx) and s.get("chunk") and not s.get("arrived") and ON_WATER.search(str(msg or "")) \
                and in_place(target, s) and in_place(pos, s):
            # The middle of the chunk is a lake (the walk swam to it): no station there (the mod looks 4–8 m round and finds
            # water, three tries each), the chunk is given up for good (e203).
            import prospector
            next_site(ctx, s, prospector.WATER)
            return
        if s.get("arrived") or not in_place(target, s) or math.dist([pos[0], pos[-1]], target) <= 4:
            return                          # (another place by now, or near enough: plan() sees it itself)
        if in_place(pos, s):
            s["arrived"] = list(pos)
            s["centerFallback"] = str(msg)[:200]
            save(ctx, s)
        else:
            approach_failure(rt, ctx, msg)
    return done


def leg_through(rt, ctx, msg):
    """A turned leg of the way to a chunk got through: the next one straight at it again (approach 0); the failures in all
    are kept (LEG_FAILS)."""
    s = state(ctx)
    if s.get("approach") and not s.get("arrived"):
        s["approach"] = 0
        save(ctx, s)


def local_failure(rt, ctx, msg):
    """One blocked direction does not discard the already taken samples."""
    rt.set_flag("mine-view",None)
    s=state(ctx)
    s.setdefault("pathFailures",[]).append({"at":time.time(),"why":str(msg)[:200],"local":s.get("local",0)})
    s["pathFailures"]=s["pathFailures"][-16:]
    save(ctx,s)


def station_receipt(rt, ctx, msg):
    """«probepit {…}» (ProbePit.cs): each sample of the station as the pick's own answer — the ledger, the samples of the
    place, and the chunk measured at the reading; a station that ended without the reading is one place less in the chunk."""
    rt.set_flag("mine-view", None)
    try:
        res = json.loads(msg[msg.index("{"):])
    except ValueError:
        res = {}
    before = state(ctx).get("measuredN", 0)
    for r in res.get("samples") or []:
        receipt(rt, ctx, "prospect " + json.dumps(r, ensure_ascii=False))
    # Not measured by it (no reading, or one the pick began outside the chunk — kept in the ledger, not the chunk's): one
    # place less, never the same station again and again.
    if state(ctx).get("measuredN", 0) == before:
        station_failure(rt, ctx, res.get("stop") or ("показание началось вне чанка" if res.get("reading") else "станция без показания"))


def station_failure(rt, ctx, msg):
    """A station not done here: the next place of the chunk for one; after STATIONS the chunk goes the old way (pits)."""
    import prospector
    rt.set_flag("mine-view", None)
    s = state(ctx)
    if "bag is full" in str(msg):
        return                              # the stores first (prospector.bag_deeds), then the same place again
    s["stations"] = s.get("stations", 0)+1
    s["stationWhy"] = (s.get("stationWhy") or [])[-2:] + [str(msg)[:200]]
    # Two places in a row «no place for a probe station» (the mod looks 4 m round each, the surroundings are the same: muddy
    # gravel, buildings): the next ones 5 m away say the same — on to the last, wide one (r=8), then the pits (e493, 10.11:
    # Горазд's ×13, ×22 «no place» in a half-hour window, six places in every such chunk).
    if (s["stations"] < prospector.STATIONS-1 and len(s["stationWhy"]) >= 2
            and all("no place for a probe station" in w for w in s["stationWhy"][-2:])):
        s["stations"] = prospector.STATIONS-1
    if s["stations"] >= prospector.STATIONS:
        s["noStation"] = True
    save(ctx, s)


def recover(key, good):
    if key.startswith("miner-survey-station-"):
        return station_receipt if good else station_failure
    if key.startswith("miner-supply-"):
        return (mw.receipt if key=="miner-supply-travel" else supply_receipt) if good else supply_failure
    if key == "miner-survey-candidate" or key.startswith("miner-survey-candidate-"):
        return candidate_walk_done if good else candidate_walk_failure
    if key.startswith("miner-survey-"):
        if key.startswith("miner-survey-travel-") and not good:return approach_failure
        if key.startswith("miner-survey-local-") and not good:return local_failure
        return receipt if good else failure


def supply_receipt(rt, ctx, msg):
    if msg.startswith("arrived") or msg.startswith("travel"):
        return
    b=mw.ledger(ctx)
    s=b.get("supplies",{})
    if s.get("target"):
        s.setdefault("visited",{})[str(s["target"])]=time.time()
    b["supplies"]=s
    mw.publish(ctx,b)


def supply_failure(rt,ctx,msg):
    # A closed path is not retried every tick while a tool is being forged.
    supply_receipt(rt,ctx,"failed: "+str(msg))


def for_tools(ctx,rt):
    """Help the smith with already observed surface copper; never open a shaft without a pick report."""
    from routine import Deed
    b=mw.ledger(ctx)
    s=b.setdefault("supplies",{})
    finds=mw.read(Path(ctx.data)/"claudebots/finds.json",{}).get("finds",[])
    options=[]
    for f in finds:
        if f.get("ore")!="nativecopper" or not f.get("lying"):continue
        if time.time()-s.get("visited",{}).get(str(f["id"]),0)<3600:continue
        for p in f.get("spots",[]):
            if len(p)<4 or not p[3] or mw.protected(ctx.data,[p[:3]]):continue
            if math.dist([p[0],p[2]],ctx.center())>320:continue
            options.append((math.dist(ctx.pos(),p[:3]),f["id"],p[:3]))
    if not options:return
    distance, fid, pos=min(options)
    s["target"]=fid
    mw.publish(ctx,b)
    if distance>12:
        # Travel completion is intentionally not a collection receipt.
        yield walk(ctx,"miner-supply-travel","сходить за отмеченной поверхностной медью для кузнеца",pos,fail=supply_failure)
    else:
        yield Deed("miner-supply-copper","собрать поверхностную медь для геологического молотка",
                   ["ores","what=copper","r=12","surface=true","take=true"],done=supply_receipt,fail=supply_failure,quiet=True)


def sample_cells(ctx, view, s):
    samples, tried = s.get("samples", []), s.get("tried", [])
    here = [math.floor(v) for v in ctx.pos()]
    out = []
    # Only the first sample makes the chunk (the reading is the first one's): the scout's next two may lie past its edge.
    loose = bool(samples) and scouting(ctx)
    for c in view.get("cells", []):
        p = c["pos"]
        if not loose and not in_place(p,s):continue
        if not c.get("natural") or not c.get("code", "").startswith("rock-") or c.get("breakRisk") or p in tried or p in samples:
            continue
        if p[0] == here[0] and p[2] == here[2] and p[1] < here[1]:
            continue
        # Three samples at least four metres apart, all within the game's 20m continuity limit.
        if samples and (any(math.dist(p, q) < 4 for q in samples) or math.dist(p, samples[0]) > 16):
            continue
        if mw.protected(ctx.data, [p]):
            continue
        out.append(c)
    centre=s.get("spot") or (chunk_center(s["chunk"]) if s.get("chunk") else ctx.pos()[::2])
    return sorted(out, key=lambda c: (not c.get("reach"),
                  math.dist(c["pos"][::2],centre) if not samples else math.dist(ctx.pos(),c["pos"])))


def plan(ctx, rt):
    from routine import Deed
    import minedevelop
    if minedevelop.waiting(ctx):return
    s = state(ctx)
    settings = mw.profile(ctx.data, ctx.id).get("survey") or {}
    scout = scouting(ctx)
    if scout:
        import prospector
        route = Rings(ctx.center(), int(mw.profile(ctx.data, ctx.id).get("rings", prospector.RINGS)))
    else:
        route = points(ctx.center(), int(settings.get("radius", 320)))
    import minevisit
    visit = minevisit.active(ctx)
    if visit:
        # The shown place itself, not the middle of its chunk (19.10: the tin shown at 504962 113 514871 was 15 m off
        # the chunk's middle, and the samples were kept inside a chunk the place lies at the edge of).
        route = [[visit["anchor"][0], visit["anchor"][-1]]]
        if not s.get("densityReport"):
            s["mode"]="density"
            save(ctx,s)
    if s.get("gettingBackfill"):
        import minecover
        yield from minecover.prepare(ctx,rt,{},s)
        return
    if s.get("candidate"):
        yield from establish(ctx, rt, s)
        return
    modern=migrate(ctx,s)
    if not modern:
        # A deployment must not discard two real samples, or abandon their excavation.
        anchor=(s.get("samples") or [s.get("arrived") or ctx.pos()])[0]
        spot=[anchor[0],anchor[-1]]
        sector=s.get("sector")
    elif scout:
        # Its rings, and the chunks of them that waited for another try (prospector.next_place).
        spot=prospector.next_place(ctx,s,route)
        if spot is None:return
        s["chunk"]=chunk(spot)
        sector=chunk_rect(s["chunk"])
        if not s.get("samples") and not s.get("pit") and prospector.chunk_in_yard(ctx.data,ctx.id,s["chunk"]):
            # The base's own yard (22.10): not walked into, not dug, and not tried again.
            next_site(ctx,s,prospector.YARD)
            return
        if not s.get("samples") and not s.get("pit") and mw.profile(ctx.data,ctx.id).get(prospector.OCC) \
                and not prospector.station_room(ctx,s):
            # A soul's occupation (no pits): a chunk with no place for a station off the village's buildings, plots and
            # middle is not walked to, and not tried again.
            next_site(ctx,s,prospector.YARD+": все места станции у построек, участков или в середине деревни")
            return
    else:
        measured=completed_chunks(ctx) if not visit and not s.get("samples") else set()
        while s.get("index",0)<len(route) and tuple(chunk(route[s.get("index",0)])) in measured:
            s.update(index=s.get("index",0)+1,local=0,tried=[],moves=0)
            for k in PLACE_KEYS:s.pop(k,None)
            save(ctx,s)
        if s.get("index",0)>=len(route):return
        spot=route[s.get("index",0)]
        if visit:
            s.pop("chunk",None)
            sector=chunk_rect(chunk(spot))
        else:
            s["chunk"]=chunk(spot)
            sector=chunk_rect(s["chunk"])
    if s.get("sector")!=sector or s.get("spot")!=list(spot):
        s["sector"]=sector
        s["spot"]=list(spot)
        s["total"]=len(route)
        save(ctx,s)
    # The deeds' keys by the place: the scout's by its chunk (a chunk tried again keeps the index of the route).
    tag="c%d_%d"%tuple(s["chunk"]) if scout and s.get("chunk") else "%d"%s.get("index",0)
    if not s.get("arrived"):
        approach=s.get("approach",0)
        dx,dz=((0,0),(8,0),(0,8),(-8,0),(0,-8))[min(approach,4)]
        target=[spot[0]+dx,spot[1]+dz]
        if math.dist([ctx.pos()[0], ctx.pos()[-1]], target) > 4:
            # A deed of its own for each side tried: the routine sets a deed aside after two failures in a row, and the
            # third side waited out that delay (19.10 e339: Нарам from a hollow in the Бор's wood, «no path» twice, then
            # «отложено» for an hour instead of the next side).
            key="miner-survey-travel-%s"%tag+("-a%d"%approach if approach else "")
            if scout:
                yield travel_leg(ctx,s,key,target,approach)
            else:
                d=walk(ctx,key,"подойти к центру чанка для замера",target,fail=approach_failure)
                if math.dist([ctx.pos()[0],ctx.pos()[-1]],target)<=24:
                    d.done=walked_near(target)
                yield d
            return
        s["arrived"] = list(ctx.pos())
        save(ctx, s)
    anchor = s.get("samples", [])[0] if s.get("samples") else s["arrived"]
    if math.dist([ctx.pos()[0],ctx.pos()[-1]],[anchor[0],anchor[-1]])>20:
        yield from journey(ctx,rt,"miner-survey-return-%s"%tag,"вернуться к незавершённому замеру чанка после отдыха",anchor)
        return
    if scout and not s.get("noStation"):
        # The station (23.10: a stair to the first rock, galleries along it, the samples at their ends) — the
        # reading in one order; the pits and looks below are what is left when three places of the chunk would not do.
        d = prospector.station_deed(ctx, s, tag)
        if d is not None:
            yield d
            return
    if scout and mw.profile(ctx.data, ctx.id).get(prospector.OCC):
        # A soul's occupation digs no pits (an hour's work, and a hole left open when hunger or the night ends it): no
        # station here (six places would not do, or all of them by buildings, plots, the village's middle) — the chunk
        # waits for its next try (prospector.next_place), the rings go on.
        why = (s.get("stationWhy") or ["?"])[-1] if s.get("noStation") else "все места — у построек, участков или в середине деревни"
        next_site(ctx, s, "нет места для станции проб: %s" % str(why)[:120])
        return
    view = rt.flag("mine-view") or {}
    if not view or time.time()-view.get("t", 0) > 10 or math.dist(ctx.pos(), view.get("pos", [0, 0, 0])) > .7:
        yield Deed("miner-survey-view", "осмотреть выходы породы", ["mineview", "r=6"],
                   ok=r"^mineview ", done=receipt, fail=failure, quiet=True)
        return
    if view.get("risk"):
        if scout:
            # The scout's needs are kept full by the panel: what is left is water (in a lake's chunk) — the place is given up
            # after three looks so, and the walk to the next chunk takes him out; never a look every 20 s for ever.
            s["risks"]=s.get("risks",0)+1
            if s["risks"]>=3:
                s.pop("risks",None)
                next_site(ctx,s,"опасно стоять: %s"%view["risk"])
                return
            save(ctx,s)
        rt.set_flag("mine-evacuate",True)
        mw.failure(rt,ctx,view["risk"])
        return
    # In the dark the miner holds a lit torch (18.10): no refusal for darkness.
    cells = sample_cells(ctx, view, s)
    for cell in cells:
        target = cell["pos"]
        if cell.get("reach"):
            s["aim"] = target
            save(ctx, s)
            yield Deed("miner-survey-sample-%s"%tag, "проба геологическим молотком: содержание руды",
                       ["minesample", "mode="+s.get("mode", "density"), "pos="+json.dumps(target)],
                       ok=r"^prospect ", done=receipt, fail=failure)
            return
        # Walk only onto an observed, checked neighbouring floor. Never path into the sampled block.
        moves = [p for p in view.get("steps", []) if math.dist(p, target) < math.dist(ctx.pos(), target)-.3]
        if moves and s.get("moves", 0) < 16:
            s["moves"] = s.get("moves", 0)+1
            s["aim"] = target
            save(ctx, s)
            dest = min(moves, key=lambda p: math.dist(p, target))
            yield Deed("miner-survey-step", "подойти к видимой породе", ["minestep", "walk=true", "pos="+json.dumps(dest)],
                       done=receipt, fail=failure, quiet=True)
            return
        s.setdefault("tried", []).append(target)
        save(ctx, s)
    import minecover
    if scout and prospector.look_first(ctx, s):
        # Round the chunk for bare rock before the first pit (a player looks before he digs).
        dest = prospector.local_spot(ctx, s, anchor)
        if dest is not None:
            s["local"] = s.get("local", 0)+1
            s["moves"] = 0
            s.setdefault("spots", []).append(dest)
            save(ctx, s)
            yield Deed("miner-survey-local-%s"%tag, "обойти чанк: поискать голый камень", ["goto", "x=%d" % dest[0],
                       "z=%d" % dest[1], "near=1.5"], done=receipt, fail=local_failure, quiet=True)
            return
    if minecover.start(ctx,view,s):
        yield from minecover.plan(ctx,rt)
        return
    preparation=list(minecover.prepare(ctx,rt,view,s))
    if preparation:
        yield from preparation
        return
    # No rock in reach here and no pit to dig to it from where he stands: another side of the same place, to dig there
    # (19.10: «дойти до 3 мест с камнем тем или иным образом»). Counted since the last sample, so a place
    # with one or two samples taken is not given up for the sides its first sample used.
    limit, limit_all = prospector.sides(s) if scout else (SIDES, SIDES_ALL)
    dest = prospector.local_spot(ctx, s, anchor) if scout else local_spot(s, anchor)
    if dest is None or s.get("local", 0)-s.get("localAtSample", 0) >= limit or s.get("local", 0) >= limit_all:
        why = "нет трёх безопасно доступных выходов породы"
        if scout and dest is None and not s.get("spots") and not s.get("samples"):
            why = "в чанке нет места для пробы: всё рядом с постройками или на участках (защищено)"
        last = (s.get("trenches") or [{}])[-1]
        if scout and last.get("why") and time.time()-float(last.get("restored") or 0) < 3600:
            why += " (последняя ямка: %s)" % str(last["why"])[:120]
        next_site(ctx, s, why)
        return
    s["local"] = s.get("local", 0)+1
    s["moves"] = 0
    s.setdefault("spots", []).append(dest)
    save(ctx, s)
    yield Deed("miner-survey-local-%s"%tag, "перейти к другой точке места пробы, копать к камню там",
               ["goto", "x=%d" % dest[0], "z=%d" % dest[1], "near=1.5"], done=receipt, fail=local_failure, quiet=True)


def local_spot(s, anchor):
    """The next side of the place: one not stood on yet, 5–12 m from every sample taken (the pick wants its samples apart,
    and within 20 m of each other), else the next one round; None when every side was tried."""
    q = chunk_rect(s["chunk"]) if s.get("chunk") else None
    seen = s.get("spots", [])
    first = None
    for k in range(8):
        a = (s.get("local", 0)+k)*math.pi/4
        p = [round(anchor[0]+8*math.cos(a)), round(anchor[-1]+8*math.sin(a))]
        if q:
            p = [max(q[0]+1, min(q[2]-1, p[0])), max(q[1]+1, min(q[3]-1, p[1]))]
        if any(math.dist(p, v) < 3 for v in seen):
            continue
        if all(5 <= math.dist(p, [x[0], x[-1]]) <= 12 for x in s.get("samples", [])):
            return p
        first = first or p
    return first


def evidence_for(data, bot, entrance):
    p = mw.profile(data, bot)
    targets = (p.get("survey") or {}).get("targets", DEFAULT_TARGETS)
    book = mw.read(mw.folder(data, bot)/"mine-ledger.json", {})
    for reading in reversed(book.get("readings", [])):
        good = qualified(reading, targets)
        if good and math.dist([entrance[0], entrance[-1]], [reading["origin"][0], reading["origin"][-1]]) <= 16:
            return {"origin": reading["origin"], "at": reading["at"], **good[0]}
    raise ValueError("у устья нет завершённого показания щупа «Хорошая» или выше для нужной руды")


TURNS = (0, .5, -.5, 1.0, -1.0)    # a leg turned aside after every failed one (radians): round a hill, a ravine


def candidate_walk(ctx, s, origin):
    """Back to the good reading: near it straight to the place itself, its own height (19.10: a leg of 24 m by x,z alone
    ended on a hill top at y 141 over the copper at 117, the steps up it failed, and that stopped the whole mine); farther
    a leg of 24 m towards it, turned aside a little more after each that failed."""
    from routine import Deed
    fails = s.get("walkFails", 0)
    here = ctx.pos()
    far = math.dist([here[0], here[-1]], [origin[0], origin[-1]])
    if far <= 48 and fails % 2 == 0:
        argv = ["goto", "x=%.2f" % (origin[0] + .5), "y=%d" % origin[1], "z=%.2f" % (origin[-1] + .5), "near=3"]
    else:
        a = math.atan2(origin[-1] - here[-1], origin[0] - here[0]) + TURNS[min(fails, len(TURNS) - 1)]
        leg = min(24, far)
        argv = ["goto", "x=%.2f" % (here[0] + leg * math.cos(a)), "z=%.2f" % (here[-1] + leg * math.sin(a)), "near=2"]
    # (a deed of its own for each turn: two failures of one deed set it aside, and the next turns waited that out)
    return Deed("miner-survey-candidate" + ("-%d" % fails if fails else ""), "вернуться к хорошему показанию", argv,
                done=candidate_walk_done, fail=candidate_walk_failure, quiet=True)


def candidate_walk_done(rt, ctx, msg):
    s = state(ctx)
    if s.get("walkFails"):
        s["walkFails"] = 0
        save(ctx, s)


def candidate_walk_failure(rt, ctx, msg):
    """One failed leg is a way round to try, not a stop of the mine: five in a row stop it, with the reason."""
    rt.set_flag("mine-view", None)
    s = state(ctx)
    s["walkFails"] = s.get("walkFails", 0) + 1
    save(ctx, s)
    if s["walkFails"] >= 5:
        mw.failure(rt, ctx, "не могу дойти до хорошего показания (%d попыток с разных сторон): %s" % (s["walkFails"], str(msg)[:200]))


def establish(ctx, rt, s):
    """Observe a safe mouth locally, check node mode, then assign the carpenter. No hidden blocks."""
    from routine import Deed
    origin = s["candidate"]["reading"]["origin"]
    if math.dist([ctx.pos()[0], ctx.pos()[-1]], [origin[0], origin[-1]]) > 12:
        yield candidate_walk(ctx, s, origin)
        return
    view = rt.flag("mine-view") or {}
    if not view or time.time()-view.get("t", 0)>10 or math.dist(ctx.pos(), view.get("pos", [0,0,0]))>.7:
        yield Deed("miner-survey-view", "осмотреть место будущего устья", ["mineview", "r=6"],
                   done=receipt, fail=failure)
        return
    if view.get("risk"):
        rt.set_flag("mine-evacuate",True)
        mw.failure(rt,ctx,view["risk"])
        return
    if not s.get("node") and ctx.has("prospectingpick"):
        # Without a pick the stair is begun on the saved reading alone (20.10: dig blind till one is made).
        cells = sample_cells(ctx,view,{"samples":[],"tried":s.get("samples",[])})
        cell = next((c for c in cells if c.get("reach")),None)
        if cell:
            yield Deed("miner-survey-node", "проверить руду поблизости геологическим молотком",
                       ["minesample","mode=node","pos="+json.dumps(cell["pos"])],
                       ok=r"^prospect ",done=receipt,fail=failure)
            return
        mw.failure(rt,ctx,"хорошее показание сохранено; нужен доступ к породе для поиска поблизости")
        return
    # 18.10: the deposit lies deep (copper's discs between the bottom and 0.6 of the land's height): a winding stair
    # down to it with probes on the way (minespiral.py), not a short straight one in a chance direction.
    import minespiral
    yield from minespiral.establish(ctx, rt, s, origin)
    return
    here = [math.floor(v) for v in ctx.pos()]
    seen = {tuple(c["pos"]):c for c in view.get("cells",[])}
    for direction,(dx,dz) in mw.DIRECTIONS.items():
        front = seen.get((here[0]+dx,here[1]-1,here[2]+dz))
        if not front or not front.get("code", "").startswith("rock-"):
            continue
        m = {"id":"survey-%d" % int(s["candidate"]["at"]),"entrance":here,"direction":direction,
             "length":8,"depth":4,"rock":front["code"][5:],"created":time.time(),
             "evidence":"Три настоящие пробы: "+s["candidate"]["reading"]["text"],
             "density":evidence_for(ctx.data,ctx.id,here)}
        import minebuilding
        work,_ = minebuilding.design(m)
        footprint=[here]+[step["foot"] for step in mw.blueprint(m)]+[c[:3] for st in work["stages"] for c in st["cells"]]
        if mw.protected(ctx.data,footprint):
            continue
        # All rails/lights need an actually seen ground support at the chosen level.
        supports=[seen.get((c[0],c[1]-1,c[2]),{}) for st in work["stages"] for c in st["cells"]]
        if any(not re.match(r"^(rock-|soil-|forestfloor-)",c.get("code","")) for c in supports):
            continue
        p=mw.profile(ctx.data,ctx.id)
        p.setdefault("mines",[]).append(m)
        p["active"]=m["id"]
        mw.save_profile(ctx.data,ctx.id,p)
        return
    mw.failure(rt,ctx,"Хорошее показание найдено и сохранено; нужен выбор ровного устья у этой точки без вреда постройкам")
