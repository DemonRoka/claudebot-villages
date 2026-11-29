"""Библиотека построек для уголка админа: типы зданий из чертежей ботов, их 3D-модели и здания, что уже стоят.

Чертежи пишут боты и их инструменты (claudebot/house.py, architect.py, умение construct): claudebots/N/plans/*.json
. В чертеже: вид (kind), размер, форма крыши, окна, крыльцо, труба, клетки
[[x, y, z, код], ...] в координатах мира, дверь {at, code, side, stand}, кровать {head, feet, code, side}.

Тип постройки — чертежи с одинаковыми клетками относительно своего угла: хижины одного вида, поставленные в разных
местах, — один тип. Здание на месте — чертёж, по которому плотник строил (журнал его распорядка, routine.json → huts:
кому, где, достроено ли). Для каждого здания видно, куда смотрит дверь — к центру деревни, вбок или от него.

Модели блоков — те же грани, что icons.py растеризует в иконки (форма игры, её поворот, текстуры из ассетов); в
браузере их собирает three.js. Ничего здесь в мир не пишется.

  python admin/buildings.py [папка данных]    — список типов и зданий текстом
"""
import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

KIND_RU = {"hut": "Хижина", "cellar": "Погреб", "woodshed": "Дровяник", "longhouse": "Длинный дом", "hall": "Зал", "house": "Дом", "cabin": "Изба", "barn": "Сарай", "shed": "Навес", "workshop": "Мастерская",
           "store": "Склад", "storehouse": "Склад", "well": "Колодец", "smithy": "Кузница", "kiln": "Печь",
           "pen": "Загон", "benches": "Лавки", "shelter": "Навес", "coop": "Курятник", "stall": "Лавка", "kilnshed": "Навес над печами"}
# Work on a building or round it, not a building of its own: no box in the library (11.10 «Булыжный пол кузницы», a path to
# the garden and a door rehung stood there as buildings beside the smithy, the garden and the house).
NOT_BUILDINGS = {"floor", "path", "road", "repair", "takedown", "dismantle", "dig", "sign", "notice", "level", "cellardoor"}
SHAPE_RU = {"gable": "двускатная", "hip": "вальмовая", "shed": "односкатная", "flat": "плоская", "pyramid": "шатровая"}
WINDOWS_RU = {"single": "одно окно", "pairs": "окна парами", "none": "без окон", "many": "много окон"}
WOOD_RU = {"pine": "сосна", "oak": "дуб", "birch": "берёза", "maple": "клён", "acacia": "акация", "kapok": "капок",
           "larch": "лиственница", "walnut": "орех", "baldcypress": "кипарис", "ebony": "эбен", "purpleheart": "амарант",
           "redwood": "секвойя", "aged": "старое дерево"}
ROOF_RU = {"thatch": "солома", "clay": "черепица", "wood": "дранка", "slate": "сланец"}
SIDES = {"north": (0, -1), "south": (0, 1), "east": (1, 0), "west": (-1, 0)}
SIDE_RU = {"north": "на север", "south": "на юг", "east": "на восток", "west": "на запад"}


def _read(path):
    return jsonio.read(path)


def material(code):
    """Строка материала для людей: брёвна (сосна), кровля (солома), дрова..."""
    p = str(code or "").split(":")[-1]
    parts = p.split("-")
    if p.startswith("log-placed-") and len(parts) > 2:
        return "брёвна (%s)" % WOOD_RU.get(parts[2], parts[2])
    if p.startswith("debarkedlog-") and len(parts) > 1:
        return "окорённые брёвна (%s)" % WOOD_RU.get(parts[1], parts[1])
    if p.startswith("planks-") and len(parts) > 1:
        return "доски (%s)" % WOOD_RU.get(parts[1], parts[1])
    if p.startswith("slantedroofing") and len(parts) > 1:
        return "кровля (%s)" % ROOF_RU.get(parts[1], parts[1])
    if p.startswith("firewood"):
        return "дрова"
    if p.startswith("door-"):
        return "дверь"
    if p.startswith("bed-"):
        return "лежанка"
    if p.startswith("cobblestone"):
        return "булыжник"
    if p.startswith("soil-"):
        return "земля"
    if p.startswith("mudbrick"):
        return "глиняный кирпич"
    if p.startswith("glasspane") or p.startswith("window"):
        return "окно"
    if p.startswith("hay"):
        return "сено"
    if p.startswith("daub"):
        return "мазанка"
    if p.startswith("groundstorage"):
        return "поленницы и кучи"
    if p.startswith("stationarybasket") or p.startswith("basket"):
        return "корзины"
    if p.startswith("chest") or p.startswith("storagevessel"):
        return "сундук"
    return p


class Library:
    def __init__(self, data_dir):
        self.data = Path(data_dir)
        self.cache = None
        self.cache_at = 0

    # ---------- чертежи ----------

    def _bots(self):
        lst = _read(self.data / "claudebots" / "bots.json") or {}
        return {int(b["id"]): b for b in lst.get("bots") or [] if "id" in b}

    def _plan_dirs(self):
        out = []
        base = self.data / "claudebots"
        if base.is_dir():
            for d in sorted(base.iterdir()):
                if d.is_dir() and d.name.isdigit():
                    out.append((int(d.name), d / "plans"))
        return out

    def plans(self):
        """Все чертежи: (бот, имя, чертёж, время файла)."""
        out = []
        for bot, folder in self._plan_dirs():
            if not folder.is_dir():
                continue
            for f in sorted(folder.glob("*.json")):
                plan = _read(f)
                if not isinstance(plan, dict) or not plan.get("cells"):
                    continue
                out.append((bot, f.stem, plan, f.stat().st_mtime))
        return out

    @staticmethod
    def part(plan, key):
        """Дверь или кровать чертежа словарём: у погреба дверь записана просто точкой [x, y, z]."""
        d = plan.get(key)
        if isinstance(d, list) and len(d) >= 3 and all(isinstance(v, (int, float)) for v in d[:3]):
            return {"at": list(d[:3])} if key == "door" else None
        return dict(d) if isinstance(d, dict) else None

    @classmethod
    def corner(cls, plan):
        """Угол чертежа (наименьшие x, y, z всех клеток, двери и кровати): от него считаются клетки модели."""
        pts = [c[:3] for c in plan.get("cells") or [] if len(c) >= 3]
        for k in ("door", "bed"):
            d = cls.part(plan, k) or {}
            for f in ("at", "head", "feet"):
                if isinstance(d.get(f), list) and len(d[f]) >= 3:
                    pts.append(d[f][:3])
        if not pts:
            return [0, 0, 0]
        return [min(p[i] for p in pts) for i in range(3)]

    @classmethod
    def relative(cls, plan):
        """Клетки, дверь и кровать от угла чертежа — то, по чему узнаётся тип и строится модель."""
        c0 = cls.corner(plan)
        rel = lambda p: [p[0] - c0[0], p[1] - c0[1], p[2] - c0[2]]
        cells = sorted([rel(c) + [str(c[3]) if len(c) > 3 else "?"] for c in plan.get("cells") or [] if len(c) >= 3])
        door = cls.part(plan, "door")
        if door and isinstance(door.get("at"), list):
            door["at"] = rel(door["at"])
            door.pop("stand", None)
        bed = cls.part(plan, "bed")
        if bed:
            for f in ("head", "feet"):
                if isinstance(bed.get(f), list):
                    bed[f] = rel(bed[f])
        size = [max([c[i] for c in cells] + [0]) + 1 for i in range(3)]
        return {"cells": cells, "door": door, "bed": bed, "size": size, "corner": c0}

    @classmethod
    def signature(cls, plan):
        r = cls.relative(plan)
        key = json.dumps([r["cells"], r["door"], r["bed"]], sort_keys=True, ensure_ascii=False)
        return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def title(plan, size):
        """«Хижина 5×6, двускатная, окна парами»: размер — по стенам из чертежа (без выноса крыши), иначе по клеткам."""
        kind = str(plan.get("kind") or "")
        walls = plan.get("size") if isinstance(plan.get("size"), list) and len(plan["size"]) >= 2 else [size[0], size[2]]
        if not isinstance(plan.get("size"), list) and plan.get("dig"):
            b = Library.plan_box(plan, 0)       # a cellar: its room is dug, not built (11.10 «Погреб 1×1» — the ladder)
            walls = [b[3] - b[0] + 1, b[5] - b[2] + 1]
        head = "%s %d×%d" % (KIND_RU.get(kind, kind.capitalize() or "Постройка"), walls[0], walls[1])
        words = []
        shape = SHAPE_RU.get(str(plan.get("shape") or ""))
        if shape:
            words.append(shape)
        win = WINDOWS_RU.get(str(plan.get("windows") or ""))
        if win:
            words.append(win)
        if plan.get("porch") not in (None, "", "no", False):
            words.append("с крыльцом")
        if plan.get("chimney") not in (None, "", "none", False):
            words.append("с трубой")
        return ", ".join([head] + words)

    # ---------- деревни и здания ----------

    def _villages(self):
        board = _read(self.data / "claudebots" / "village.json") or {}
        out = []
        for v in board.get("villages") or []:
            if isinstance(v, dict) and isinstance(v.get("center"), list) and len(v["center"]) >= 2:
                out.append({"id": v.get("id"), "name": v.get("name"), "center": v["center"][:2]})
        return out, board

    @staticmethod
    def facing(plan, centers):
        """Куда смотрит дверь здания относительно ближайшего центра деревни: (код, слово, угол в градусах)."""
        door = Library.part(plan, "door") or {}
        side = door.get("side")
        if side not in SIDES or not centers:
            return None
        cells = [c for c in plan.get("cells") or [] if len(c) >= 3]
        if not cells:
            return None
        cx = (min(c[0] for c in cells) + max(c[0] for c in cells) + 1) / 2
        cz = (min(c[2] for c in cells) + max(c[2] for c in cells) + 1) / 2
        v = min(centers, key=lambda c: (c["center"][0] - cx) ** 2 + (c["center"][1] - cz) ** 2)
        tx, tz = v["center"][0] + 0.5 - cx, v["center"][1] + 0.5 - cz
        dist = math.hypot(tx, tz)
        if dist < 1:
            return None
        dx, dz = SIDES[side]
        ang = math.degrees(math.acos(max(-1.0, min(1.0, (dx * tx + dz * tz) / dist))))
        kind = "center" if ang <= 50 else "away" if ang >= 130 else "aside"
        word = {"center": "к центру деревни", "aside": "вбок от центра", "away": "прочь от центра"}[kind]
        # Сторона, что смотрит на центр лучше всех: на неё дверь и стоит поворачивать.
        best = max(SIDES, key=lambda s: SIDES[s][0] * tx + SIDES[s][1] * tz)
        return {"kind": kind, "text": word, "angle": round(ang), "side": side, "best": best,
                "village": v.get("name"), "center": v["center"]}

    def built(self, plans_by_name, bots, centers):
        """Здания на местах: по журналу распорядка плотников (routine.json → huts), кому и где."""
        out = []
        base = self.data / "claudebots"
        board = _read(base / "village.json") or {}
        projects = {"p%s" % p.get("id"): (p, v.get("name")) for v in board.get("villages") or [] if isinstance(v, dict)
                    for p in v.get("projects") or [] if isinstance(p, dict)}
        for d in sorted(base.iterdir()) if base.is_dir() else []:
            if not (d.is_dir() and d.name.isdigit()):
                continue
            rt = _read(d / "brain" / "routine.json") or {}
            for owner, rec in sorted((rt.get("huts") or {}).items()):
                if not isinstance(rec, dict) or not rec.get("plan"):
                    continue
                builder = int(d.name)
                plan = plans_by_name.get((builder, rec["plan"]))
                o = bots.get(int(owner)) if str(owner).isdigit() else None
                item = {"builder": builder, "planBot": builder, "builderName": (bots.get(builder) or {}).get("name"), "owner": owner,
                        "ownerName": (o or {}).get("name"), "plan": rec["plan"], "at": rec.get("at"),
                        "complete": bool(rec.get("complete")), "lack": rec.get("lack")}
                pv = projects.get(str(owner))       # a commission of the board («p129»): its title and village
                if pv:
                    item.update(title=pv[0].get("title"), projectKind=pv[0].get("kind"), village=pv[1])
                elif owner == "storehouse":
                    item["title"] = "Склад"         # the carpenter's record of the village's store, as its box is named
                if plan is not None:
                    item["type"] = self.signature(plan)
                    item["corner"] = self.corner(plan)
                    item["size"] = self.relative(plan)["size"]
                    item["door"] = (self.part(plan, "door") or {}).get("side")
                    item["facing"] = self.facing(plan, centers)
                out.append(item)
        # Здания деревни, что достраивали не по распорядку плотника (погреб): доска деревни → done[...] с чертежом
        # (plan; planBot — у кого лежит чертёж, иначе by — кто строил). Владелец — сама деревня.
        board = _read(base / "village.json") or {}
        for v in board.get("villages") or []:
            if not isinstance(v, dict):
                continue
            for key, rec in sorted((v.get("done") or {}).items()):
                if not isinstance(rec, dict) or not rec.get("plan"):
                    continue
                holder = rec.get("planBot") or rec.get("by")
                if any(o["plan"] == rec["plan"] and str(o.get("planBot")) == str(holder) for o in out):
                    continue        # built by a carpenter's routine, listed above (11.10: the storehouse's box was renamed
                                    # every minute, «Склад» ↔ «Склад — Деревня», one record each way). The same plan NAME of
                                    # another builder is another building (16.11 «Проба»: Зарево's cellar-1 hid behind
                                    # валундрагм's cellar-1 — no frame, its seal unbreakable for its residents)
                plan = plans_by_name.get((int(holder), rec["plan"])) if str(holder).isdigit() else None
                if plan is None:
                    plan = next((p for (b, n), p in plans_by_name.items() if n == rec["plan"]), None)
                builder = int(rec["by"]) if str(rec.get("by")).isdigit() else None
                item = {"builder": builder, "planBot": int(holder) if str(holder).isdigit() else builder,
                        "builderName": (bots.get(builder) or {}).get("name"),
                        "owner": "village-%s-%s" % (v.get("id"), key), "ownerName": v.get("name") or "деревня",
                        "village": v.get("name"),
                        "title": next((p.get("title") for p, _ in projects.values() if p.get("plan") == rec["plan"]), None),
                        "plan": rec["plan"], "at": rec.get("at"),
                        "complete": rec.get("state") in ("sealed", "done", "built"), "lack": None}
                if plan is not None:
                    item["type"] = self.signature(plan)
                    item["corner"] = self.corner(plan)
                    item["size"] = self.relative(plan)["size"]
                    item["door"] = (self.part(plan, "door") or {}).get("side")
                    item["facing"] = self.facing(plan, centers)
                out.append(item)
        return out

    def catalog(self):
        """Типы построек (без клеток) и здания на местах; пересчёт не чаще раза в 5 с."""
        now = time.time()
        if self.cache and now - self.cache_at < 5:
            return self.cache
        bots = self._bots()
        villages, _ = self._villages()
        plans = self.plans()
        by_name = {(b, n): p for b, n, p, _ in plans}
        types = {}
        for bot, name, plan, mtime in plans:
            if str(plan.get("kind") or "") in NOT_BUILDINGS:
                continue                        # a floor, a path, a repair: work on a building, not a type of one
            sig = self.signature(plan)
            t = types.get(sig)
            rel = None
            if t is None:
                rel = self.relative(plan)
                mats = Counter(material(c[3]) for c in rel["cells"])
                if rel["door"]:
                    mats[material(rel["door"].get("code"))] += 1
                if rel["bed"]:
                    mats[material(rel["bed"].get("code"))] += 1
                t = types[sig] = {
                    "id": sig, "kind": plan.get("kind"), "title": self.title(plan, rel["size"]), "size": rel["size"],
                    "blocks": len(rel["cells"]), "materials": mats.most_common(), "shape": plan.get("shape"),
                    "windows": plan.get("windows"), "plans": [], "built": [], "first": mtime, "sample": [bot, name],
                    "by": sorted({(bots.get(bot) or {}).get("name") or "бот %d" % bot})}
            t["plans"].append([bot, name])
            t["first"] = min(t["first"], mtime)
            who = (bots.get(bot) or {}).get("name") or "бот %d" % bot
            if who not in t["by"]:
                t["by"].append(who)
        built = self.built(by_name, bots, villages)
        for b in built:
            if b.get("type") in types:
                types[b["type"]]["built"].append(b.get("title") or b["ownerName"] or b["owner"])
        # Одинаковые названия разных типов различаются номером варианта.
        seen = Counter(t["title"] for t in types.values())
        n = Counter()
        for t in sorted(types.values(), key=lambda t: t["first"]):
            if seen[t["title"]] > 1:
                n[t["title"]] += 1
                t["title"] += " · вариант %d" % n[t["title"]]
        out = sorted(types.values(), key=lambda t: (-len(t["built"]), t["first"]))
        self.cache = {"types": out, "built": built, "villages": villages, "boxes": self.boxes(bots, villages)}
        self.cache_at = now
        return self.cache

    # ---------- здания как они стоят: рамки и снимки мода ----------
    # Мод (claudebot/src/Buildings.cs) держит рамку вокруг каждого здания и раз в пару минут сам осматривает её:
    # claudebots/buildings.json — список рамок, claudebots/buildings/<id>.json — снимок (палитра кодов и клетка за
    # клеткой: y, потом z, потом x). Здесь — то же для страницы: что за здание, когда менялось, выступает ли за рамку.

    SKIP_3D = ("tallgrass-", "flower-", "fern-", "snowlayer", "multiblock-", "grass-", "mushroom-", "loosestones", "looseflints")

    def _snapshot(self, bid):
        return _read(self.data / "claudebots" / "buildings" / ("%d.json" % int(bid)))

    @staticmethod
    def _door_side(box, x, z):
        """Стена с дверью: сторона рамки, к которой клетка двери ближе всего."""
        d = {"west": x - box[0], "east": box[3] - x, "north": z - box[2], "south": box[5] - z}
        return min(d, key=d.get)

    def boxes(self, bots, villages):
        """Здания из рамок мода: имя, хозяин, размер, блоки, когда осмотрено и менялось, материалы, дверь."""
        lst = (_read(self.data / "claudebots" / "buildings.json") or {}).get("boxes") or []
        out = []
        for b in lst:
            item = dict(b)
            o = bots.get(int(b["owner"])) if str(b.get("owner") or "").isdigit() else None
            item["ownerName"] = (o or {}).get("name") or b.get("owner")
            snap = self._snapshot(b["id"])
            if snap:
                pal, cells = snap.get("palette") or [], snap.get("cells") or []
                counts = Counter(pal[i] for i in cells if 0 < i < len(pal))
                mats = Counter()
                for code, n in counts.items():
                    if code.startswith(self.SKIP_3D):
                        continue
                    mats[material(code)] += n
                item["materials"] = mats.most_common(8)
                item["spilled"] = snap.get("spilled") or []
                bx = b["box"]
                w, h, d = bx[3] - bx[0] + 1, bx[4] - bx[1] + 1, bx[5] - bx[2] + 1
                doors = [i for i, c in enumerate(cells) if 0 < c < len(pal) and pal[c].startswith("door-")]
                if doors:
                    i = doors[0]
                    x, z = bx[0] + i % w, bx[2] + (i // w) % d
                    side = self._door_side(bx, x, z)
                    fake = {"door": {"side": side, "at": [x, bx[1], z]}, "cells": [[bx[0], bx[1], bx[2]], [bx[3], bx[1], bx[5]]]}
                    item["door"] = side
                    item["facing"] = self.facing(fake, villages)
            out.append(item)
        return out

    def box_model(self, bid):
        """Здание из снимка мода для 3D: клетки от угла рамки, дверь стороной к своей стене, лежанка от ног к голове."""
        snap = self._snapshot(bid)
        if not snap:
            return None
        pal, cells, bx = snap.get("palette") or [], snap.get("cells") or [], snap["box"]
        w, h, d = bx[3] - bx[0] + 1, bx[4] - bx[1] + 1, bx[5] - bx[2] + 1
        out, door, head, feet = [], None, None, None
        for i, c in enumerate(cells):
            if c <= 0 or c >= len(pal):
                continue
            code = pal[c]
            x, z, y = i % w, (i // w) % d, i // (w * d)
            if code.startswith("door-"):
                if door is None or y < door["at"][1]:
                    door = {"at": [x, y, z], "code": code, "side": self._door_side([0, 0, 0, w - 1, h - 1, d - 1], x, z)}
                continue
            if code.startswith("bed-"):
                if "-head-" in code:
                    head = [x, y, z]
                elif "-feet-" in code:
                    feet = [x, y, z]
                continue
            if code.startswith(self.SKIP_3D):
                continue
            out.append([x, y, z, "firewood" if code.startswith("groundstorage") else code])
        bed = {"head": head, "feet": feet or head} if head else None
        return {"cells": out, "door": door, "bed": bed, "size": [w, h, d], "box": bx, "name": snap.get("name"),
                "scanned": snap.get("scanned"), "changed": snap.get("changed"), "spilled": snap.get("spilled") or []}

    @staticmethod
    def plan_box(plan, up=1):
        """Рамка вокруг здания по его чертежу: клетки, дверь, лежанка — и на up блоков выше (снег на крыше). Вынутое под
        здание (dig: комната погреба) — тоже его: 11.10 рамка погреба в породе была одним столбом лестницы."""
        pts = [c[:3] for c in (plan.get("cells") or []) + (plan.get("dig") or []) if isinstance(c, list) and len(c) >= 3]
        for key, fields in (("door", ("at",)), ("bed", ("head", "feet"))):
            d = Library.part(plan, key) or {}
            for f in fields:
                if isinstance(d.get(f), list):
                    pts.append(d[f][:3])
        if not pts:
            return None
        return [min(p[0] for p in pts), min(p[1] for p in pts), min(p[2] for p in pts),
                max(p[0] for p in pts), max(p[1] for p in pts) + up, max(p[2] for p in pts)]

    # ---------- перестройка ----------

    def known_codes(self):
        """Коды всех блоков игры (из выгрузки AdminLink): каким написанием у блока повёрнутая ось."""
        p = self.data / "admin-itemdefs.json"
        try:
            stamp = p.stat().st_mtime
        except OSError:
            return None
        if getattr(self, "_known_at", None) != stamp:
            try:
                defs = jsonio.read(p)
                self._known = {d["c"].split(":")[-1] for d in defs} if defs is not None else None
            except (KeyError, TypeError):
                self._known = None
            self._known_at = stamp
        return self._known

    def plans_folder(self, bot):
        return self.data / "claudebots" / str(int(bot)) / "plans"

    def place(self, owner):
        """Здание жителя: (запись о нём, его чертёж) или None."""
        b = next((x for x in self.catalog()["built"] if str(x["owner"]) == str(owner)), None)
        if not b:
            return None
        holder = b.get("planBot") or b.get("builder")
        plan = _read(self.plans_folder(holder) / (b["plan"] + ".json")) if holder else None
        return (b, plan) if isinstance(plan, dict) else None

    def preview(self, owner, k, dx=0, dz=0):
        """Здание жителя, повёрнутое и сдвинутое, — для 3D до приказа: клетки от угла, куда смотрит дверь, где центр
        деревни и где здание стоит сейчас (след на земле)."""
        hit = self.place(owner)
        if not hit:
            return None
        b, plan = hit
        villages, _ = self._villages()
        new = transform(plan, k, dx, dz, self.known_codes())
        rel = self.relative(new)
        c0 = rel["corner"]
        f = self.facing(new, villages)
        old = {(c[0] - c0[0], c[2] - c0[2]) for c in plan.get("cells") or [] if len(c) >= 3}
        out = {"cells": rel["cells"], "door": rel["door"], "bed": rel["bed"], "size": rel["size"], "facing": f,
               "ghost": sorted([list(p) for p in old]), "corner": c0, "owner": owner, "ownerName": b.get("ownerName")}
        if f:
            out["centerRel"] = [f["center"][0] - c0[0], f["center"][1] - c0[2]]
        return out

    def make_rebuild(self, owner, k, dx, dz, builder):
        """Чертежи перестройки в папке строителя: разбор нынешнего здания и оно же, повёрнутое и сдвинутое.
        Возвращает (запись о здании, имя нового чертежа, имя чертежа разбора, новый чертёж)."""
        hit = self.place(owner)
        if not hit:
            raise ValueError("Здание не найдено")
        b, plan = hit
        base = re.sub(r"(-t\d)?(-s-?\d+_-?\d+)?$", "", b["plan"])
        name = base + "-t%d" % (k % 4) + ("-s%d_%d" % (dx, dz) if dx or dz else "")
        if name == b["plan"]:
            name += "-again"
        new = transform(plan, k, dx, dz, self.known_codes())
        new["name"] = name
        new["rebuiltFrom"] = b["plan"]
        dis = dismantle(plan, b["plan"] + "-dismantle")
        folder = self.plans_folder(builder)
        folder.mkdir(parents=True, exist_ok=True)
        for doc in (new, dis):
            jsonio.write(folder / (doc["name"] + ".json"), doc, indent=1)
        self.cache = None
        return b, name, dis["name"], new

    def model(self, type_id=None, bot=None, name=None):
        """Клетки одного типа (или чертежа) от его угла — для 3D."""
        for b, n, plan, _ in self.plans():
            if (type_id and self.signature(plan) == type_id) or (bot is not None and b == bot and n == name):
                rel = self.relative(plan)
                return {"cells": rel["cells"], "door": rel["door"], "bed": rel["bed"], "size": rel["size"],
                        "title": self.title(plan, rel["size"]), "plan": [b, n]}
        return None


TURN = {"north": "east", "east": "south", "south": "west", "west": "north"}       # четверть оборота по часовой (сверху)
SIDE_ORDER = ["north", "east", "south", "west"]


def turn_code(code, k, known=None):
    """Код блока, повёрнутого на k четвертей по часовой: стороны (north → east…) и оси (ns ↔ we). Какое из написаний
    второй оси у этого блока — «we» (брёвна) или «ew» (стёкла), — видно по списку блоков игры (known)."""
    k %= 4
    if not k:
        return code
    out = []
    for p in str(code).split("-"):
        if p in TURN:
            for _ in range(k):
                p = TURN[p]
        elif p in ("ns", "we", "ew") and k % 2:
            p = "we" if p == "ns" else "ns"
        out.append(p)
    new = "-".join(out)
    if known and new not in known:
        alt = "-".join("ew" if p == "we" else p for p in new.split("-"))
        if alt in known:
            return alt
    return new


def transform(plan, k, dx=0, dz=0, known=None):
    """Чертёж, повёрнутый на k четвертей по часовой вокруг своей середины и сдвинутый на dx, dz: клетки, их коды, дверь,
    кровать, начало стен. Высота та же: сдвинутое здание встаёт на ту же отметку, что было."""
    k %= 4
    cells = [c for c in plan.get("cells") or [] if len(c) >= 3]
    pts = [c[:3] for c in cells]
    door, bed = Library.part(plan, "door"), Library.part(plan, "bed")
    for d, keys in ((door, ("at",)), (bed, ("head", "feet"))):      # не «stand»: строитель стоит снаружи
        for f in keys if d else ():
            if isinstance(d.get(f), list):
                pts.append(d[f][:3])
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    z0, z1 = min(p[2] for p in pts), max(p[2] for p in pts)
    w, dd = x1 - x0 + 1, z1 - z0 + 1
    if k % 2:
        nx0 = int(math.floor(x0 + (w - 1) / 2 - (dd - 1) / 2 + 0.5))
        nz0 = int(math.floor(z0 + (dd - 1) / 2 - (w - 1) / 2 + 0.5))
    else:
        nx0, nz0 = x0, z0

    def move(p):
        u, v = p[0] - x0, p[2] - z0
        for _ in range(k):                          # по часовой: (u, v) → (глубина − 1 − v, u)
            u, v = (dd - 1 - v if (_ % 2 == 0) else w - 1 - v), u
        return [nx0 + u + dx, p[1], nz0 + v + dz]

    new = dict(plan)
    new["cells"] = [move(c[:3]) + ([turn_code(c[3], k, known)] if len(c) > 3 else []) for c in cells]
    if door:
        nd = dict(door)
        for f in ("at", "stand"):
            if isinstance(door.get(f), list):
                nd[f] = move(door[f])
        if door.get("side") in TURN:
            nd["side"] = turn_code(door["side"], k)
        new["door"] = nd if isinstance(plan.get("door"), dict) else nd.get("at")
    if bed:
        nb = dict(bed)
        for f in ("head", "feet"):
            if isinstance(bed.get(f), list):
                nb[f] = move(bed[f])
        if bed.get("side") in TURN:
            nb["side"] = turn_code(bed["side"], k)
        new["bed"] = nb
    if isinstance(plan.get("dig"), list):
        new["dig"] = [move(c[:3]) for c in plan["dig"] if len(c) >= 3]
    size = plan.get("size")
    if isinstance(plan.get("origin"), list) and isinstance(size, list) and len(size) >= 2:
        o = plan["origin"]
        corners = [move([o[0] + a, o[1], o[2] + b]) for a in (0, size[0] - 1) for b in (0, size[1] - 1)]
        new["origin"] = [min(c[0] for c in corners), o[1], min(c[2] for c in corners)]
        if k % 2:
            new["size"] = [size[1], size[0]] + list(size[2:])
    if k % 2 and plan.get("ridge") in ("x", "z"):
        new["ridge"] = "z" if plan["ridge"] == "x" else "x"
    return new


def dismantle(plan, name):
    """Чертёж разбора: все клетки здания сверху вниз (крыша, стены, пол), с дверью и лежанкой — для dig takedown=true."""
    cells = [c[:3] for c in plan.get("cells") or [] if len(c) >= 3]
    for key, fields in (("door", ("at",)), ("bed", ("head", "feet"))):
        d = Library.part(plan, key) or {}
        for f in fields:
            if isinstance(d.get(f), list):
                cells.append(d[f][:3])
                if key == "door":
                    cells.append([d[f][0], d[f][1] + 1, d[f][2]])     # дверь в два блока высотой
    seen, out = set(), []
    for c in sorted(cells, key=lambda c: (-c[1], c[0], c[2])):
        if tuple(c) not in seen:
            seen.add(tuple(c))
            out.append(c)
    return {"kind": "dismantle", "name": name, "of": plan.get("name"), "dig": out}


if __name__ == "__main__":
    lib = Library(sys.argv[1] if len(sys.argv) > 1 else str(Path.home() / "VintageStoryServer"))
    cat = lib.catalog()
    for t in cat["types"]:
        print("%s  %s: %d блоков, %s; чертежей %d, стоит %d %s" % (
            t["id"], t["title"], t["blocks"], ", ".join("%s ×%d" % m for m in t["materials"]), len(t["plans"]),
            len(t["built"]), t["built"]))
    for b in cat["built"]:
        f = b.get("facing") or {}
        print("  дом %s (строил %s) — %s, %s, дверь %s: %s" % (
            b.get("ownerName"), b.get("builderName"), b["plan"], "достроен" if b["complete"] else "не достроен",
            SIDE_RU.get(b.get("door"), b.get("door")), f.get("text", "?")))
