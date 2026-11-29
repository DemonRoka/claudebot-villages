"""The world-acting loops that run only in the villages' service (stage Д1 of docs/audit-2026-11-28-code.md, 28.11.2026:
«the admin panel only shows»). Until then they ran in the admin panel's own loop (mechanical orders, rebuild results,
residents' spawn points) — a panel restarted or closed meant they stopped, and a panel beside a service was a second
doer. Now service.py calls them from its loop (parts "mechanical", "rebuilds", "spawns") and the panel only reads
the files they write.

  Work(data, runner=<callable -> brains.Runner or None>, server_up=<callable -> bool>).keep_mechanical() / watch_rebuilds() /
  keep_spawns()

and the small helpers both sides use: bot_list / bot_entry / bot_order / bot_send (a bot's order and its answer in
claudebots/N/events.jsonl), rebuild_list / rebuilds_save, genitive.
"""
import json
import os
import sys
import time
from pathlib import Path

import jsonio

HERE = os.path.dirname(os.path.abspath(__file__))
MECHANICAL_EVERY = 4        # seconds between mechanical-order steps (the panel's loop: every 2nd tick of 2 s)
REBUILDS_EVERY = 10         # seconds between looks at the rebuilds' results
SPAWNS_EVERY = 60           # seconds between looks at the residents' spawn points


# ---------- a bot's orders (as the panel always did) ----------

def bot_list(data):
    lst = jsonio.read(Path(data) / "claudebots" / "bots.json", {}, kind=dict).get("bots")
    return lst or []      # (no bots.json: no bots)


def bot_entry(data, bot):
    for d in bot_list(data):
        if str(d["id"]) == str(bot):
            return d
    # dead for good (bots.json «dead»): its card, removal, revival
    dead = jsonio.read(Path(data) / "claudebots" / "bots.json", {}, kind=dict).get("dead") or []
    return next((d for d in dead if str(d.get("id")) == str(bot)), None)


def bot_order(data, order, bot=None, timeout=20, cancel=False, entry=None, on_reply=None):
    """Puts an order to a bot (bot — its number) or to the list of bots (bot=None) and waits for the mod's answer (ok or
    failed); None — no answer. cancel: the mod never took the order — it is taken back so that it is not done later.
    entry: how a bot's entry is found (the panel passes its own, which tests replace); on_reply(event): called on an answer."""
    data = Path(data)
    if bot is None:
        folder, events = data / "claudebots" / "in", data / "claudebots" / "events.jsonl"
    else:
        d = (entry or (lambda b: bot_entry(data, b)))(bot)
        if d is None:
            return {"state": "failed", "msg": "no such bot"}
        folder, events = data / d["in"], data / d["events"]
    folder.mkdir(parents=True, exist_ok=True)
    try:
        pos = events.stat().st_size
    except OSError:
        pos = 0
    oid = "p%d" % (time.time() * 1000 % 100000000)
    name = "%d-%s.json" % (time.time() * 1000, oid)
    jsonio.write(folder / name, dict(order, id=oid))
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.25)
        try:
            with open(events, "rb") as f:
                f.seek(0, 2)
                if f.tell() < pos:
                    pos = 0         # the journal begun anew
                f.seek(pos)
                chunk = f.read()
        except OSError:
            continue
        end = chunk.rfind(b"\n") + 1
        pos += end
        for line in chunk[:end].splitlines():
            try:
                e = json.loads(line.decode("utf-8"))
            except ValueError:
                continue
            if e.get("id") == oid and e.get("state") in ("ok", "done", "failed", "rejected"):    # done: a job (spawnpoint)
                if on_reply is not None:
                    on_reply(e)
                return e
    if cancel:
        try:
            (folder / name).unlink()
        except OSError:
            pass
    return None


def bot_send(data, order, bot, entry=None):
    """An order to a bot without waiting (a long job): the order's number, by which its result is looked for later."""
    d = (entry or (lambda b: bot_entry(data, b)))(bot)
    if d is None:
        return None
    folder = Path(data) / d["in"]
    folder.mkdir(parents=True, exist_ok=True)
    oid = "p%d" % (time.time() * 1000 % 100000000)
    name = "%d-%s.json" % (time.time() * 1000, oid)
    jsonio.write(folder / name, dict(order, id=oid))
    return oid


def rebuilds_path(data):
    return Path(data) / "claudebots" / "rebuilds.json"


def rebuild_list(data):
    return jsonio.read(rebuilds_path(data), {}, kind=dict).get("list") or []


def rebuilds_save(data, lst):
    jsonio.write(rebuilds_path(data), {"list": lst[-50:]}, indent=1)


def genitive(name):
    """A name in the genitive for «дом …»: Ждана → Жданы, Добрыня → Добрыни, Тихон → Тихона; Аве — as it is."""
    n = str(name or "")
    low = n.lower()
    if not n or not n[-1].isalpha():
        return n
    if low.endswith("а"):
        return n[:-1] + ("и" if low[-2:-1] in "гкхжшщч" else "ы")
    if low.endswith(("я", "ь")):
        return n[:-1] + ("и" if low.endswith("я") else "я")
    if low.endswith("й"):
        return n[:-1] + "я"
    if low[-1] in "бвгджзклмнпрстфхцчшщ":
        return n + "а"
    return n


def _library(data):
    """The panel's library of buildings (claudebot/admin/buildings.py): plans' folders and boxes round them."""
    admin = os.path.join(HERE, "admin")
    if admin not in sys.path:
        sys.path.append(admin)
    from buildings import Library
    return Library(data)


class Work:
    def __init__(self, data, runner=None, server_up=None):
        self.data = str(data)
        self.runner = runner or (lambda: None)         # the service's own brains.Runner, if it has started one
        self.server_up = server_up or (lambda: True)   # admin-players.json fresh: the server takes orders
        self._lib = None

    # ---------- mechanical orders ----------

    def busy(self):
        """Residents whose agent or routine is at work now: from the service's own agents, else from its brains.json."""
        r = self.runner()
        if r is not None:
            return {b.id for b in list(r.brains.values()) if b.busy() or (b.routine is not None and b.routine.busy())}
        bj = jsonio.read(Path(self.data) / "claudebots" / "brains.json", {}, kind=dict)
        return {int(x["id"]) for x in bj.get("bots") or [] if x.get("busy") or ((x.get("routine") or {}).get("job"))}

    def keep_mechanical(self):
        import mechanical_orders
        mechanical_orders.Worker(self.data).tick(self.busy())

    # ---------- rebuilds' results ----------

    def watch_rebuilds(self):
        """The rebuilds' results (every 10 s): by the order's number in the builder's events; done — the carpenter's note of
        the house and the resident's home on the board move to the new plan."""
        lst = rebuild_list(self.data)
        live = [r for r in lst if r.get("state") in ("asked", "working")]
        if not live:
            return
        changed = False
        for r in live:
            d = bot_entry(self.data, r["builder"])
            if d is None:
                continue
            try:
                with open(os.path.join(self.data, d["events"]), "rb") as f:
                    f.seek(max(0, f.seek(0, 2) - 400000))
                    tail = f.read().decode("utf-8", "replace").splitlines()
            except OSError:
                continue
            for line in tail:
                if r["job"] not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("id") != r["job"]:
                    continue
                st = e.get("state")
                if st in ("started", "progress") and r["state"] == "asked":
                    r["state"], changed = "working", True
                if st == "progress" and e.get("msg"):
                    r["msg"], changed = e["msg"][:300], True
                    if "step 3 of 3: build" in e["msg"] or ("step 2 of 2: build" in e["msg"] and r.get("dismantled")):
                        r["dismantled"] = True
                if st in ("done", "ok", "failed", "rejected", "stopped"):        # stopped: cut short (the bot died, an order «stop»)
                    msg = e.get("msg") or ""
                    if "build:" in msg:
                        r["dismantled"] = True          # the build had begun: the dismantling is behind
                    built = msg.rsplit("build:", 1)[-1] if "build:" in msg else ""
                    whole = st in ("done", "ok") and built and " left" not in built and "stopped" not in built
                    r["state"], r["msg"], r["end"], changed = ("done" if whole else "failed"), msg[:400], round(time.time()), True
            if r["state"] == "done" and not r.get("applied"):
                r["applied"] = self.rebuild_apply(r)
                changed = True
        if changed:
            rebuilds_save(self.data, lst)

    def rebuild_apply(self, r):
        """A house rebuilt: the carpenter (his routine keeps the notes of huts) gets the new plan, the resident on the board a new home."""
        if self._lib is None:
            self._lib = _library(self.data)
        lib = self._lib
        rec = {"plan": r["new"], "at": r.get("origin"), "complete": True}
        done = False
        runner = self.runner()
        brain = (runner.brains.get(int(r["planBuilder"])) if runner is not None else None)
        routine = getattr(brain, "routine", None) if brain is not None else None
        if routine is not None:
            with routine.lock:
                routine.st.setdefault("huts", {})[str(r["owner"])] = rec
                routine.save()
            done = True
        else:
            p = Path(self.data) / "claudebots" / str(r["planBuilder"]) / "brain" / "routine.json"
            try:
                st = jsonio.read(p, None, kind=dict)
                if st is not None:
                    st.setdefault("huts", {})[str(r["owner"])] = rec
                    jsonio.write(p, st, indent=1)
                    done = True
            except OSError:
                pass
        try:
            d = bot_entry(self.data, r["builder"]) or {}
            sides = {"north": "на север", "south": "на юг", "east": "на восток", "west": "на запад"}
            new = json.loads((lib.plans_folder(r["planBuilder"]) / (r["new"] + ".json")).read_text(encoding="utf-8"))
            old = json.loads((lib.plans_folder(r["planBuilder"]) / (r["old"] + ".json")).read_text(encoding="utf-8"))
            nb, ob = lib.plan_box(new, 0), lib.plan_box(old, 0)
            ns, os_ = (nb[3] - nb[0] + 1, nb[5] - nb[2] + 1), (ob[3] - ob[0] + 1, ob[5] - ob[2] + 1)
            door = sides.get(((new.get("door") or {}) if isinstance(new.get("door"), dict) else {}).get("side"), "")
            verb = "Перестроила" if d.get("female") else "Перестроил"
            text = f"{verb} дом {genitive(r.get('ownerName') or '')}: дверь теперь {door}" + (f", размер {os_[0]}×{os_[1]} → {ns[0]}×{ns[1]}" if ns != os_ else "") + "."
            bot_send(self.data, {"do": "say", "text": text}, r["builder"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        o, sz = r.get("origin"), r.get("size")
        if o and sz and str(r["owner"]).isdigit():
            try:
                import village
                village.set_home(self.data, int(r["owner"]), r.get("ownerName") or "", [o[0] + sz[0] // 2, o[1] + 1, o[2] + sz[1] // 2])
            except Exception:     # noqa: BLE001
                pass
        return done

    # ---------- residents' spawn points ----------

    def keep_spawns(self):
        """The residents' spawn points (once a minute): a village's resident comes back at its centre, a neighbour on the base
        at their house there (or the base's point on the board). The point lives in the bot's body: a new body (the bot
        removed and put again) gets it anew. What is set — in the bot's record on the board (spawn)."""
        if not self.server_up():
            return
        import village as v
        b = v.load(self.data)
        for e in bot_list(self.data):
            bid = int(e.get("id", 0))
            try:
                st = jsonio.read(Path(self.data) / e["state"], {}, kind=dict)
            except KeyError:
                continue
            body = st.get("bot") or {}
            if not body.get("id") or time.time() - st.get("ts", 0) > 30:
                continue                    # not in the world
            want = v.spawn_for(b, bid)
            if not want:
                continue
            had = (b["members"].get(str(bid)) or {}).get("spawn") or {}
            if had.get("pos") == want and had.get("entity") == body["id"]:
                continue
            order = {"do": "spawnpoint", "x": want[0], "z": want[2]}
            if want[1] is not None:
                order["y"] = want[1]
            ev = bot_order(self.data, order, bid, timeout=15)
            if ev is not None and ev.get("state") in ("done", "ok"):
                v.note_spawn(self.data, bid, want, body["id"])
