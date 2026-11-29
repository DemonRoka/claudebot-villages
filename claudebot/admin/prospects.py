"""Замеры шахтёра для карты уголка админа (13.10: «чтобы отметки шахтёра после замера геологическим молотом
оставались на карте в уголке админа, с возможностью выключать и включать, как порталы»).

Только читает `claudebots/<N>/mine-ledger.json` каждого бота — его пишет claudebot/minework.py по итогам приказа мода
`minesample` (Prospecting.cs):
  - замер плотности (density): три пробы рядом — и игра отвечает текстом, как игроку в окне кирки («Найдено 2 следов руды
    в этом районе: Низкая, Гематит (1,29‰)…»); проба без итога (`samplesNeeded` > 0) — одиночная точка;
  - замер узла (node): руды в кубе вокруг пробы с грубым количеством (trace…huge), без координат блоков;
  - завершённые замеры отмечают настоящие чанки32×32 по origin; планы обхода не являются замерами.

`python admin/prospects.py [папка данных]` печатает то же текстом и ничего не пишет.
"""
import html
import math
import os
import re
import sys
import time
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

# Words of the game's density reading (ru), richest first; the marker's colour goes by the best of a reading's ores.
LEVELS = (("очень высок", 6), ("сверхвысок", 6), ("высок", 5), ("хорош", 4), ("средн", 4), ("неплох", 3),
          ("очень низк", 1), ("низк", 2), ("ничтожн", 0), ("следы", 0))
AMOUNT_RU = {"trace": "следы", "small": "мало", "medium": "средне", "large": "много", "verylarge": "очень много",
             "huge": "огромно"}
AMOUNT_RANK = {"trace": 1, "small": 2, "medium": 3, "large": 4, "verylarge": 5, "huge": 6}
ORE_RU = {"nativecopper": "самородная медь", "malachite": "малахит", "cassiterite": "касситерит", "sphalerite": "сфалерит",
          "galena": "галенит", "hematite": "гематит", "limonite": "лимонит", "magnetite": "магнетит",
          "bismuthinite": "висмутин", "pentlandite": "пентландит", "chromite": "хромит", "ilmenite": "ильменит",
          "rhodochrosite": "родохрозит", "wolframite": "вольфрамит", "nativegold": "самородное золото",
          "nativesilver": "самородное серебро", "quartz_nativegold": "кварц с золотом",
          "quartz_nativesilver": "кварц с серебром", "lignite": "бурый уголь", "bituminouscoal": "каменный уголь",
          "anthracite": "антрацит", "halite": "галит", "sylvite": "сильвин", "sulfur": "сера", "borax": "бура",
          "olivine": "оливин", "quartz": "кварц", "lapislazuli": "лазурит", "fluorite": "флюорит", "graphite": "графит",
          "kernite": "кернит", "cinnabar": "киноварь", "corundum": "корунд", "alum": "квасцы", "phosphorite": "фосфорит",
          "uranium": "уран", "saltpeter": "селитра"}

# Installed 1.22.7: ProPickWorkSpace uses posX/32 and posZ/32 for the sampled map chunk.
CHUNK_SIZE = 32


def plain(text):
    """The game's text without its markup (links, colours), lines kept."""
    t = re.sub(r"<[^>]+>", "", str(text or ""))
    t = html.unescape(t).replace("\r", "")
    return "\n".join(" ".join(line.split()) for line in t.split("\n") if line.strip())


def rank(level):
    low = str(level or "").lower()
    for word, n in LEVELS:
        if word in low:
            return n
    return 1


def parse_density(text):
    """{head, ores: [{level, rank, ore, pm}], traces: [names], plain} of the game's density reading."""
    lines = plain(text).split("\n") if text else []
    head = lines[0] if lines else ""
    ores, traces = [], []
    for line in lines[1:]:
        m = re.match(r"^(.+?),\s*(.+?)\s*\(([\d.,]+\s*‰)\)\s*$", line)
        if m:
            ores.append({"level": m.group(1).strip(), "rank": rank(m.group(1)), "ore": m.group(2).strip(), "pm": m.group(3)})
            continue
        t = re.match(r"^(?:небольшие частицы|мелкие частицы|следы)\s*:?\s*(.+)$", line, re.I)
        if t:
            traces += [x.strip() for x in t.group(1).split(",") if x.strip()]
    return {"head": head, "ores": ores, "traces": traces, "plain": plain(text)}


def _read(path):
    return jsonio.read(path)


def _pos(v):
    return [int(round(float(x))) for x in v[:3]] if isinstance(v, list) and len(v) >= 3 else None


class Prospects:
    """The view for /api/prospects, re-read when a ledger changes (by its mtime)."""

    def __init__(self, data):
        self.data = Path(data)
        self._key, self._view = None, None

    def _bots(self):
        d = _read(self.data / "claudebots" / "bots.json") or {}
        return {int(b["id"]): b for b in d.get("bots") or [] if isinstance(b, dict) and b.get("id") is not None}

    def _ledgers(self):
        return sorted(self.data.glob("claudebots/*/mine-ledger.json"))

    def view(self):
        paths = self._ledgers()
        key = tuple((str(p), p.stat().st_mtime) for p in paths if p.exists())
        if key == self._key and self._view is not None:
            return self._view
        bots = self._bots()
        out = {"ok": True, "at": time.time(), "readings": [], "samples": [], "sectors": [], "chunks": [], "bots": []}
        for p in paths:
            try:
                bid = int(p.parent.name)
            except ValueError:
                continue
            led = _read(p)
            if not isinstance(led, dict):
                continue
            b = bots.get(bid) or {}
            who = {"bot": bid, "name": b.get("name") or "бот %d" % bid, "color": b.get("color") or "#e8a33c"}
            seen = 0
            for r in led.get("readings") or []:
                if not isinstance(r, dict):
                    continue
                at = float(r.get("at") or 0)
                if r.get("mode") == "node":
                    rows = [x for x in r.get("readings") or [] if isinstance(x, dict) and x.get("ore")]
                    pos = _pos(r.get("pos"))
                    if not pos:
                        continue
                    ores = sorted(({"ore": ORE_RU.get(x["ore"], x["ore"]), "code": x["ore"],
                                    "amount": AMOUNT_RU.get(x.get("amount"), x.get("amount") or "?"),
                                    "rank": AMOUNT_RANK.get(x.get("amount"), 1)} for x in rows), key=lambda o: -o["rank"])
                    out["readings"].append(dict(who, mode="node", pos=pos, at=at, radius=r.get("radius"), ores=ores,
                                                best=max([o["rank"] for o in ores] or [0]), traces=[]))
                    seen += 1
                elif r.get("text"):
                    pos = _pos(r.get("origin")) or _pos(r.get("pos"))
                    if not pos:
                        continue
                    d = parse_density(r["text"])
                    reading=dict(who, mode="density", pos=pos, at=at, head=d["head"], ores=d["ores"],
                                 traces=d["traces"], text=d["plain"], best=max([o["rank"] for o in d["ores"]] or [0]))
                    if r.get("mode")=="density" and r.get("samplesNeeded")==0 and _pos(r.get("origin")):
                        cx,cz=pos[0]//CHUNK_SIZE,pos[2]//CHUNK_SIZE
                        reading.update(chunk=[cx,cz],rect=[cx*CHUNK_SIZE,cz*CHUNK_SIZE,(cx+1)*CHUNK_SIZE-1,(cz+1)*CHUNK_SIZE-1])
                    out["readings"].append(reading)
                    seen += 1
                else:
                    pos = _pos(r.get("pos"))
                    if pos:
                        out["samples"].append(dict(who, pos=pos, at=at, left=r.get("samplesNeeded")))
            sv = led.get("survey") if isinstance(led.get("survey"), dict) else {}
            # Keep the old response key empty for older pages: intended or failed
            # survey areas must not be presented as measured territory.
            if seen or sv:
                out["bots"].append(who)
        out["readings"].sort(key=lambda r: r["at"])
        chunks = {}
        # Derive historical and newly completed footprints alike, without another
        # write or a button press. A node reading or partial series never fills a chunk.
        for r in out["readings"]:
            if r.get("chunk"):
                chunks[tuple(r["chunk"])]=r
        out["chunks"]=list(chunks.values())
        out["ores"]=ore_index(out["chunks"])
        out["pending"],out["scouts"]=scouts(self.data,bots,chunks)
        self._key, self._view = key, out
        return out


def per_mille(pm):
    try:
        return float(str(pm).replace("‰","").replace(",",".").strip())
    except ValueError:
        return 0.0


def ore_index(chunks):
    """What was found and where, for the filter of the map (22.10: «фильтровать ресурсы… что найдено, какие
    ресы, в каком количестве и где на карте»): per ore of the measured chunks (the latest reading of each), its chunks
    richest first. The game's density words and ‰ are the amount a player sees; small particles count as found too."""
    by={}
    for r in chunks:
        rows=[(o["ore"],o["level"],o["rank"],per_mille(o["pm"]),o["pm"]) for o in r.get("ores") or []]
        rows+=[(t,"небольшие частицы",0,0.0,"") for t in r.get("traces") or [] if t not in {x[0] for x in rows}]
        for ore,level,rnk,pm,text in rows:
            e=by.setdefault(ore,{"ore":ore,"places":[]})
            e["places"].append({"chunk":r["chunk"],"rect":r["rect"],"pos":r["pos"],"level":level,"rank":rnk,"pm":pm,
                                "pmText":text,"bot":r["bot"],"name":r["name"],"at":r["at"]})
    out=[]
    for e in by.values():
        e["places"].sort(key=lambda p:(-p["rank"],-p["pm"]))
        best=e["places"][0]
        e.update(chunks=len(e["places"]),best=best["rank"],bestLevel=best["level"],maxPm=best["pm"],
                 good=sum(1 for p in e["places"] if p["rank"]>=4))
        out.append(e)
    out.sort(key=lambda e:(-e["best"],-e["maxPm"],-e["chunks"]))
    return out


def _ring_of(i):
    return math.ceil((math.sqrt(i+1)-1)/2) if i>0 else 0


def scouts(data,bots,measured):
    """The chunks a scout (claudebots/N/miner.json "scout", claudebot/prospector.py) could not measure yet, with why and
    how many tries; and each scout's ring and counts."""
    pending,rows=[],[]
    for p in sorted(Path(data).glob("claudebots/*/miner.json")):
        prof=_read(p) or {}
        if not prof.get("scout"):
            continue
        try:
            bid=int(p.parent.name)
        except ValueError:
            continue
        led=_read(p.parent/"mine-ledger.json") or {}
        sv=led.get("survey") if isinstance(led.get("survey"),dict) else {}
        b=bots.get(bid) or {}
        who={"bot":bid,"name":b.get("name") or "бот %d"%bid,"color":b.get("color") or "#e8a33c"}
        failed=sv.get("failed") or {}
        for k,f in failed.items():
            try:
                cx,cz=[int(v) for v in str(k).split(",")]
            except ValueError:
                continue
            if (cx,cz) in measured:
                continue
            pending.append(dict(who,chunk=[cx,cz],rect=[cx*CHUNK_SIZE,cz*CHUNK_SIZE,(cx+1)*CHUNK_SIZE-1,(cz+1)*CHUNK_SIZE-1],
                                why=f.get("why") or "",tries=int(f.get("tries") or 0),at=f.get("at")))
        rings=int(prof.get("rings") or 40)
        cur=sv.get("chunk")
        rows.append(dict(who,enabled=bool(prof.get("enabled")),ring=_ring_of(int(sv.get("index") or 0)),rings=rings,
                         measured=int(sv.get("measuredN") or 0),waiting=sum(1 for f in failed.values() if int(f.get("tries") or 0)<3),
                         retry=sv.get("retry"),samples=len(sv.get("samples") or []),
                         rect=[cur[0]*CHUNK_SIZE,cur[1]*CHUNK_SIZE,(cur[0]+1)*CHUNK_SIZE-1,(cur[1]+1)*CHUNK_SIZE-1] if cur else None))
    return pending,rows


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:      # noqa: BLE001
        pass
    data = sys.argv[1] if len(sys.argv) > 1 else str(Path.home() / "VintageStoryServer")
    v = Prospects(data).view()
    for r in v["readings"]:
        when = time.strftime("%d.%m %H:%M", time.localtime(r["at"]))
        what = "; ".join("%s %s%s" % (o["level"] if "level" in o else o["amount"], o["ore"], " " + o["pm"] if o.get("pm") else "")
                         for o in r["ores"]) or "руды нет"
        print("%s %s %s у %d %d %d: %s%s" % (when, r["name"], "плотность" if r["mode"] == "density" else "узел",
                                            *r["pos"], what, "; частицы: " + ", ".join(r["traces"]) if r["traces"] else ""))
    print("проб без итога: %d; измеренных чанков: %d" % (len(v["samples"]), len(v["chunks"])))


if __name__ == "__main__":
    main()
