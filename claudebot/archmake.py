"""What a village can build with (docs/village-architect.md, «Что деревня может сделать»; 17.11 through the
chief engineer): not the game's whole catalogue — what it HAS now (its stores and bags), what it CAN MAKE with the tools,
stations and land it has (with the chain), and what it CAN'T YET (and why). The architect's brief, archcheck's
«obtainable» and the board order's material list read the same answer.

    tools(data, vid)          tool kinds the residents and stores hold: axe, saw, chisel, pickaxe, shovel, knife, scythe…
    stations(data, vid)       stations built or held: pitkiln, kiln, forge, anvil, quern, clayoven, sawpit…
    village(data, vid, can)   Village: .status(code) -> ("have"|"make"|"cant", how, key); .lines() for the brief
The rules are a table here (RULES), written from the game's recipes the residents use (house.materials, ORDERS.md,
crafttrees): chisel work and glass are «can't yet» for now (the player: «chisel → none for now»)."""
import math
import os
import re

import items
import jsonio

TOOL_RX = items.tool_rx(items.tools(without=("wrench",)))
STATION_RX = [("pitkiln", r"^pitkiln|^kiln"), ("forge", r"^forge"), ("anvil", r"^anvil"), ("quern", r"^quern"),
              ("clayoven", r"^clayoven"), ("sawpit", r"^sawpit|^sawbuck"), ("bloomery", r"^bloomery"),
              ("barrel", r"^barrel"), ("firepit", r"^firepit")]


def _read(path, default=None):
    return jsonio.read(path, default)


def _residents(data, vid):
    b = _read(os.path.join(data, "claudebots", "village.json"), {}) or {}
    out = []
    for k, m in (b.get("members") or {}).items():
        if k.isdigit() and (str(m.get("village")) == str(vid) if vid is not None else not m.get("village")):
            out.append(int(k))
    return out


def holdings(data, vid):
    """{code: n} in the village's stores and its residents' bags and hands."""
    c = _read(os.path.join(data, "claudebots", "stores.json"), {}) or {}
    key = "village-%s" % vid if vid is not None else None
    tot = {}
    blocks = []
    for a in c.get("areas") or []:
        if key and a.get("key") != key:
            continue
        for s in a.get("stores") or []:
            blocks.append(str(s.get("block") or s.get("kind") or ""))
            for code, n in (s.get("items") or {}).items():
                tot[code] = tot.get(code, 0) + int(n or 0)
    rows = (_read(os.path.join(data, "claudebots", "bots.json"), {}) or {}).get("bots") or []
    where = {str(e.get("id")): e.get("state") for e in rows if isinstance(e, dict) and e.get("state")}
    for bid in _residents(data, vid):
        # Where the body's state is (bots.json «state»).
        rel = where.get(str(bid)) or "claudebots/%d/state.json" % bid
        st = _read(os.path.join(data, *str(rel).split("/")), {}) or {}
        body = st.get("bot") or {}
        for i in body.get("bag") or []:
            if i.get("code"):
                tot[i["code"]] = tot.get(i["code"], 0) + int(i.get("n") or 1)
        for h in ((body.get("hands") or {}).get("right"), (body.get("hands") or {}).get("left")):
            code = h.get("code") if isinstance(h, dict) else (h if isinstance(h, str) else None)
            if code:
                tot[code] = tot.get(code, 0) + 1
    return tot, blocks


def tools(held):
    return sorted({TOOL_RX.match(c).group(1) for c in held if TOOL_RX.match(c)})


def stations(data, vid, held, blocks):
    found = set()
    names = list(blocks) + list(held)
    bj = _read(os.path.join(data, "claudebots", "buildings.json"), {}) or {}
    for x in bj.get("boxes") or []:
        if vid is None or str(x.get("village")) in (str(vid), "None", ""):
            names.append(str(x.get("kind") or ""))
            names.append(str(x.get("name") or ""))
    b = _read(os.path.join(data, "claudebots", "village.json"), {}) or {}
    v = next((v for v in b.get("villages") or [] if str(v.get("id")) == str(vid)), b if vid is None else {})
    names += [str(k) for k in (v.get("done") or {})]
    for p in v.get("projects") or []:
        if p.get("state") == "done":
            names.append(str(p.get("kind") or ""))
    for key, rx in STATION_RX:
        if any(re.search(rx, n) for n in names):
            found.add(key)
    if any(n in ("smithy",) for n in names):
        found.add("forge")
    return sorted(found)


class Village:
    """What one village has, can make and can't yet — by block code."""

    def __init__(self, held, tool_kinds, station_kinds, woods, rocks, clays):
        self.held = held
        self.tools = set(tool_kinds)
        self.stations = set(station_kinds)
        self.woods = set(woods)
        self.rocks = set(rocks)
        self.clays = set(clays)

    def n(self, rx):
        return sum(v for c, v in self.held.items() if re.match(rx, c))

    def _wood(self, w, what, need_saw):
        """(status, how) of a wooden thing of wood w."""
        if w not in self.woods and not self.n(r"^log-(placed|grown)-%s" % w):
            return "cant", "дерева %s рядом с деревней нет" % w
        if need_saw and "saw" not in self.tools and "sawpit" not in self.stations:
            return "cant", "%s — нужна пила (доски пилят из брёвен), пилы нет" % what
        if not need_saw and "axe" not in self.tools:
            return "make", "сперва топор (кремнёвый: камень, палка, волокно), потом рубить %s" % w
        return "make", ("бревно %s → пила → %s" % (w, what)) if need_saw else ("рубить %s топором" % w)

    def status(self, code):
        """("have"|"make"|"cant", how, key) of a block code: key groups the material for the order's list."""
        c = str(code or "").split(":")[-1]
        m = re.match(r"^log-placed-([a-z]+)", c)
        if m:
            w = m.group(1)
            if self.n(r"^log-(placed|grown)-%s" % w):
                return "have", "брёвна %s на складе" % w, "брёвна %s" % w
            s, how = self._wood(w, "брёвна", False)
            return s, how, "брёвна %s" % w
        m = re.match(r"^(debarkedlog)-([a-z]+)", c)
        if m:
            s, how = self._wood(m.group(2), "окорённое бревно", False)
            return s, how + "; окорить топором поставленное бревно" if s != "cant" else how, "окорённые брёвна %s" % m.group(2)
        m = re.match(r"^(planks|plankslab|supportbeam|door-solid|woodenpath|slantedroofing[a-z]*)-([a-z]+)", c)
        if m and (not m.group(1).startswith("slantedroofing") or m.group(2) in self.woods | {"oak", "birch", "pine", "maple",
                                                                                              "acacia", "larch", "walnut",
                                                                                              "kapok", "baldcypress", "ebony",
                                                                                              "purpleheart", "redwood", "aged"}):
            w = m.group(2)
            what = {"planks": "доски", "plankslab": "полублоки досок", "supportbeam": "балки", "door-solid": "дверь из досок",
                    "woodenpath": "дощатый настил"}.get(m.group(1), "тёс (кровля из досок)")
            if self.n(r"^(plank|planks)-%s" % w) and m.group(1) in ("planks", "plankslab"):
                return "have", "доски %s на складе" % w, "доски %s" % w
            s, how = self._wood(w, what, True)
            return s, how, "%s %s" % (what, w)
        if re.match(r"^(chest-|barrel$|table-)", c):
            ru = {"chest": "сундуки", "barrel": "бочки", "table": "столы"}[c.split("-")[0]]
            if self.n(r"^" + re.escape(c.split("-")[0])):
                return "have", "есть готовые", ru
            if "saw" in self.tools:
                return "make", "доски (пила) → %s" % ru, ru
            return "cant", "%s делают из досок — нужна пила" % ru, ru
        m = re.match(r"^cobblestone-([a-z]+)", c)
        if m:
            r = m.group(1)
            if self.n(r"^cobblestone-%s" % r):
                return "have", "булыжник %s на складе" % r, "булыжник %s" % r
            if r not in self.rocks and not self.n(r"^stone-%s" % r):
                return "cant", "камня %s рядом нет" % r, "булыжник %s" % r
            if not self.clays and not self.n(r"^clay-"):
                return "cant", "булыжник кладут на глине (8 камней + глина), глины не найдено", "булыжник %s" % r
            return "make", "камни %s (кирка или собрать) + глина → булыжник" % r, "булыжник %s" % r
        m = re.match(r"^(stonebricks|polishedrock|agedstonebricks)-([a-z]+)", c)
        if m:
            if self.n(r"^" + re.escape(c)):
                return "have", "есть готовые", c
            return "cant", "каменный кирпич тешут долотом — работы долотом пока нет; сейчас булыжник", "тёсаный камень"
        m = re.match(r"^slantedroofing[a-z]*-thatch", c)
        if m or re.match(r"^hay-normal|^thatch", c):
            return "make", "сено (коса или нож) → снопы → соломенная кровля", "солома"
        m = re.match(r"^slantedroofing[a-z]*-([a-z]+)clay", c)
        if m:
            col = m.group(1)
            clay = {"gray": "blue"}.get(col, col)
            if clay in self.clays or self.n(r"^clay-%s" % clay):
                return "make", "глина %s → лепка черепицы → обжиг в ямной печи%s" % (
                    clay, "" if "pitkiln" in self.stations else " (печь сложить: сухая трава, палки, дрова)"), "черепица %s" % col
            return "cant", "черепица из глины %s — такой глины не найдено" % clay, "черепица %s" % col
        m = re.match(r"^slantedroofing[a-z]*-(slate|sod)", c)
        if m:
            return ("make", "дёрн лопатой", "дёрн") if m.group(1) == "sod" else (
                ("make", "сланец киркой", "сланец") if "slate" in self.rocks else ("cant", "сланца рядом нет", "сланец"))
        if c.startswith("claybricks"):
            if self.clays or self.n(r"^clay-"):
                return "make", "глина → кирпич-сырец → обжиг в печи", "кирпич"
            return "cant", "глины не найдено", "кирпич"
        if c.startswith("mudbrick"):
            return ("make", "глина, песок, сухая трава, земля → саман", "саман") if (self.clays or self.n(r"^clay-")) else \
                ("cant", "саман без глины не сделать", "саман")
        if c.startswith("daub-") or c.startswith("wattle-sticks"):
            if c.startswith("wattle"):
                return "make", "палки + нож → плетень", "плетень"
            return ("make", "плетень, затем глиняная обмазка (земля, сухая трава, песок, глина)", "мазанка") if (
                self.clays or self.n(r"^clay-")) else ("cant", "обмазка без глины не сделать", "мазанка")
        if re.match(r"^(packeddirt|stonepath)", c):
            return "make", "лопата/камни → дорожка", "дорожка"
        m = re.match(r"^(roughhewnfence|roughhewnfencegate)-([a-z]+)", c)
        if m:
            s, how = self._wood(m.group(2), "тёсаная изгородь", False)
            return s, how, "изгородь %s" % m.group(2)
        if c.startswith(("wattlegate", "wattle-")):
            return "make", "палки + нож", "плетень"
        if c.startswith("door-crude"):
            return "make", "топор, 2 бревна, 3 палки", "простая дверь"
        if c.startswith("firewood"):
            return "make", "топор → дрова", "дрова"
        if c.startswith("lantern"):
            if self.n(r"^lantern"):
                return "have", "фонари есть", "фонари"
            if "forge" in self.stations and "anvil" in self.stations:
                return "make", "медь/олово → горн и наковальня → фонарь", "фонари"
            return "cant", "фонарь — металл (горн, наковальня), их нет; сейчас факел", "фонари"
        if c.startswith("torchholder"):
            if self.n(r"^torchholder"):
                return "have", "держатели есть", "держатели факелов"
            if "forge" in self.stations and "anvil" in self.stations:
                return "make", "железо → кузня → держатель", "держатели факелов"
            return "cant", "держатель факела куют (горн, наковальня), их нет", "держатели факелов"
        if c.startswith("bed-"):
            return "make", "3 снопа сена", "кровать"
        if c.startswith("glass") or "window" in c:
            return "cant", "стекла пока не делают", "стекло"
        try:                # any other block: by the game's catalog (architect v2, 23.11.2026 — archcatalog.status)
            import archcatalog
            if archcatalog.family(c) is not None:
                st, how = archcatalog.status(c, tools=self.tools, stations=self.stations,
                                             have=lambda rx: self.n(rx))
                return st, how, c
        except Exception:      # noqa: BLE001 — no catalog: as before
            pass
        return "make", "", c

    def lines(self):
        """The brief's three lists (one line each kind of thing)."""
        probe = []
        for w in sorted(self.woods):
            probe += ["log-placed-%s-ud" % w, "planks-%s-ud" % w, "door-solid-%s" % w]
        for r in sorted(self.rocks):
            probe += ["cobblestone-%s" % r, "stonebricks-%s" % r]
        for cl in sorted(self.clays | {"red", "blue"}):
            probe.append("slantedroofing-%sclay-north-free" % {"blue": "gray"}.get(cl, cl))
        probe += ["slantedroofing-thatch-north-free", "daub-brown-normal", "mudbrick-light", "claybricks-good-fire",
                  "lantern-small-up", "torchholder-aged-filled-north", "chest-north", "barrel"]
        have, make, cant = {}, {}, {}
        for code in probe:
            s, how, key = self.status(code)
            {"have": have, "make": make, "cant": cant}[s].setdefault(key, how)
        out = ["Инструменты: %s. Станки и печи: %s." % (", ".join(sorted(self.tools)) or "нет",
                                                     ", ".join(sorted(self.stations)) or "нет")]
        out.append("ЕСТЬ сейчас: " + ("; ".join("%s" % k for k in have) or "—"))
        out.append("МОЖНО СДЕЛАТЬ тем, что есть: " + ("; ".join("%s (%s)" % kv for kv in make.items()) or "—"))
        out.append("ПОКА НЕЛЬЗЯ: " + ("; ".join("%s — %s" % kv for kv in cant.items()) or "—"))
        return out

    def order_list(self, plan):
        """The board order's materials: [{what, need, have, status, how}] by key, from the plan's cells, door and beams."""
        need, info = {}, {}
        codes = [c[3] for c in plan.get("cells") or []]
        if (plan.get("door") or {}).get("code"):
            codes.append(plan["door"]["code"])
        for b in plan.get("beams") or []:
            codes.extend([b[6]] * math.ceil(math.dist(b[:3], b[3:6])))
        import planstock
        for code in codes:
            if planstock.is_stock(code):
                continue            # (a place for stock in a plan drawn before: not a material — 19.11, planstock)
            s, how, key = self.status(code)
            need[key] = need.get(key, 0) + 1
            info.setdefault(key, (s, how, code))
        out = []
        for key, n in sorted(need.items(), key=lambda kv: -kv[1]):
            s, how, code = info[key]
            have = 0
            m = re.match(r"^(брёвна|доски|булыжник) ([a-z]+)$", key)
            if m and m.group(1) == "доски":
                have = self.n(r"^plank-%s$" % m.group(2)) // 4 + self.n(r"^planks-%s" % m.group(2))   # (blocks: 4 planks each)
            elif m:
                rx = {"брёвна": r"^log-(placed|grown)-%s", "булыжник": r"^cobblestone-%s"}[m.group(1)]
                have = self.n(rx % m.group(2))
            elif key == "солома":
                have = self.n(r"^(thatch|hay-normal)")
            elif s == "have":
                have = n
            out.append({"what": key, "need": n, "have": have,
                        "status": "есть" if have >= n else "сделать" if s in ("make", "have") else "нельзя пока",
                        "how": how if s != "have" or have >= n else how + "; остальное сделать"})
        return out


def village(data, vid, can=None):
    """The Village of a board place (vid None: the base); can: the architect's obtainable() (woods, rocks, clays)."""
    held, blocks = holdings(data, vid)
    can = can or {}
    v = Village(held, tools(held), stations(data, vid, held, blocks), can.get("woods") or [], can.get("rocks") or [],
                can.get("clays") or [])
    if can.get("tools") is not None:            # (the polygon's config names them)
        v.tools = set(can["tools"])
    if can.get("stations") is not None:
        v.stations = set(can["stations"])
    return v
