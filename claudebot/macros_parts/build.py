"""Part of macros.py (stage Д4, 28.11): building, drawn plans, samples and copies of houses.

Not importable alone: macros.py executes this file into its own namespace (exec, in the order of macros.PARTS),
so every name here lives in the module `macros`: tests' patch.object(macros, ...) and `macros.X` work as before.
"""
if False:       # never runs: tells the compiler which names macros.py imports, so `re.sub(...)` compiles as in one file
    import json, math, os, re, subprocess, sys, time, ctl, geom, items, jsonio, village, roads, layable


# ---- стройка ----

def _style_walls():
    """The walls the village's style names (its board's style), or None."""
    try:
        import stylework
        st = (board() or {}).get("style") or {}
        if stylework.routine_srub(st) and not _village_wood():
            return None             # the old «Срубы» of pine the routine wrote itself: no choice of walls (12.11)
        return stylework.style_value(st, "walls")
    except Exception:      # noqa: BLE001 — no board, no style: none
        return None


def _village_wood():
    """The wood the bot's village chose (village.json «wood»: its elder or builder), or None."""
    try:
        b = village.load(ctl.data_path())
        v = village.village_of(b, village.place_of(b, me()["id"]))
        return (v or {}).get("wood")
    except Exception:      # noqa: BLE001
        return None


def _local_woods_text(at):
    """What trees grow round a building's place (64 m, then 192 m): «клён (maple) 30, дуб (oak) 12» — for the resident to
    choose from (11.11)."""
    import handles_forest
    for r in (64, 192):
        counts = {}
        for t in found("tree", r, 48, x=at[0], z=at[2]):
            m = re.match(r"log-grown-([a-z]+)-", t[3])
            if m:
                counts[m.group(1)] = counts.get(m.group(1), 0) + 1
        if counts:
            return ", ".join("%s (%s) %d" % (handles_forest.wood_ru(w), w, n) for w, n in sorted(counts.items(), key=lambda kv: -kv[1]))
    return ""


CONSTRUCT_OPTS = {"door": "--door-kind", "roof": "--roof", "walls": "--walls", "beams": "--beams", "floor": "--floor",
                  "foundation": "--foundation", "windows": "--windows", "porch": "--porch", "chimney": "--chimney",
                  "roofshape": "--roof-shape", "height": "--height", "stores": "--stores", "gate": "--gate", "furnishing": "--furnishing",
                  "beam-wood": "--beam-wood"}


BUILD_RU = {"hut": "хижина", "house": "дом", "longhouse": "длинный дом", "storehouse": "склад", "barn": "сарай",
            "workshop": "мастерская", "woodshed": "дровяник", "cellar": "погреб", "shelter": "навес", "smithy": "кузня",
            "kilnshed": "навес обжига", "stall": "лавка", "coop": "курятник"}


ARCH_KIND_WORDS = {"hut": "хижина", "house": "дом", "longhouse": "длинный дом", "storehouse": "склад", "barn": "амбар",
                   "workshop": "мастерская", "woodshed": "дровяник", "shelter": "навес", "smithy": "кузня",
                   "kilnshed": "навес для печей", "stall": "лавка", "coop": "курятник",
                   "pen": "загон", "yard": "двор с оградой", "cellar": "погреб", "benches": "лавки у костра"}


WORKS_INSTEAD = {"pen": "pen", "yard": "yard", "cellar": "cellar", "benches": "place"}   # construct kinds drawn as works


def _architect_instead(kind, kv):
    """A building of a village is drawn by the village's architect (village_architect.py), not by the resident's own draft
    (17.11: Зарево's residents put up «старую версию домика» by `construct house` themselves, no request to the
    architect was ever made — «обязать НПС делать запрос, а не думать самим»). For a resident living in a village and a kind
    the architect draws: the request is filed in its words (dry=true only says so), and its answer becomes a board order
    with the plan, built by `build plan=` as before. A cellar and a resident at a player's base keep the old draft.
    Returns the words for the resident, or None (the old way)."""
    try:
        import archcompose
        works_kind = None
        if kind not in archcompose.MASS_KINDS:
            # (23.11.2026, the player: all construction goes through the architect — a pen, a yard, a cellar, benches
            # are drawn by him as site works, done as a works order: worksorder.py)
            works_kind = WORKS_INSTEAD.get(kind)
            if works_kind is None:
                return None
        vid = village.place_of(village.load(ctl.data_path()), me()["id"])
    except Exception as ex:
        raise Fail("не удалось определить деревню для архитектора: %s" % ex)
    if vid is None:
        return None
    # Resume an already saved legacy site, never use the routine prefix alone
    # as permission to generate a new house outside the architect.
    if os.environ.get("CLAUDEBOT_ID_PREFIX") == "r" and kv.get("at") is not None:
        import archrequirements
        try:
            at = archrequirements.construct(None, {"at": kv["at"]})["at"]
        except ValueError as ex:
            raise Fail(str(ex))
        state = ctl.read_json(os.path.join(ctl.data_path(), "claudebots", str(me()["id"]), "brain", "routine.json")) or {}
        saved = [state.get("hut") or {}] + list((state.get("huts") or {}).values())
        if any(h.get("at") == at and (h.get("need") or h.get("plan")) for h in saved if isinstance(h, dict)):
            return None
    what = ARCH_KIND_WORDS.get(kind, kind)
    for_ = kv.get("для") or kv.get("for")
    parts = [what + (" для " + str(for_) if for_ else "")]
    if kv.get("near"):
        parts.append("рядом с %s" % (",".join(str(v) for v in kv["near"][:2]) if isinstance(kv["near"], list) else kv["near"]))
    if kv.get("face"):
        parts.append("дверью к %s" % (",".join(str(v) for v in kv["face"][:2]) if isinstance(kv["face"], list) else kv["face"]))
    text = ", ".join(parts)
    import archrequirements
    try:
        conditions = archrequirements.construct(kind if works_kind is None else None, kv)
    except ValueError as ex:
        raise Fail(str(ex))
    if kv.get("dry") in (True, "true", "1", 1):
        return ("предпросмотр заявки архитектору (не отправлена): «%s». Условия: %s. "
                "Чтобы заказать проект с этими условиями, повтори construct без dry=true; готовый план придёт на доску."
                % (text, json.dumps(conditions, ensure_ascii=False, sort_keys=True)))
    import village_architect as va
    bot = me()
    try:
        project = kv.get("project") or kv.get("заказ")
        if project is not None and not str(project).isdigit():
            raise ValueError("заказ=<номер заказа доски>")
        rid = va.request(ctl.data_path(), vid, text, by=int(bot["id"]), by_name=bot.get("name"), for_=for_,
                         project=int(project) if project is not None else None, requirements=conditions,
                         kind=works_kind)
    except ValueError as e:
        raise Fail("архитектор не взял заявку: %s" % e)
    return ("заявка проектирования %s принята: «%s». Результат придёт внутренней заметкой через "
            "несколько минут: заказ на доске с чертежом; строй его тогда (build plan=… из заказа). Пока займись своим"
            % (rid, text))


@skill("construct", "<hut|house|longhouse|storehouse|barn|workshop|woodshed|cellar|shelter|smithy|kilnshed|stall|coop> [seed=] [at=x,y,z | near=x,z] [size=w,d] [door=crude] [face=x,z | doorside=n|s|e|w] [beams=none] [dry=true]",
       "в деревне — заявка архитектору с условиями (dry: предпросмотр); на личной базе — чертёж и стройка", "стройка")
def s_build(words, kv):
    """В деревне новая поддерживаемая постройка становится заявкой архитектору; dry=true только показывает заявку.
    На личной базе и для специальных построек: ищет ровное место рядом (или у near=x,z, или ровно at=), чертит (architect.py, стиль с доски, разное по seed=),
    сверяет материалы с сумкой и складом рядом. Хватает — строит (build plan, затем beam plan) и занимает участок на
    доске; нет — пишет, чего не хватает, и вносит это в нужды деревни. dry=true — только чертёж и подсчёт, без нужд и
    стройки. Части чертежа: door=crude (грубая дверь: топор, 2 бревна, 3 палки — без досок), beams=none, roof=, walls=,
    floor=, foundation=, windows=, porch=, chimney=, roofshape=, height=. Дверь — на стороне doorside=n|s|e|w или на
    той, что лучше смотрит на точку face=x,z (центр деревни)."""
    kind = str(words[0]) if words else "house"
    import architect                         # its kinds and their sizes (11.10: shelter, smithy, kilnshed, stall, coop)
    sizes = {k: v["size"] for k, v in architect.KINDS.items()}
    if kind not in sizes:
        raise Fail("что строить: " + ", ".join(sizes))
    redirect = _architect_instead(kind, kv)
    if redirect:
        return redirect
    w, d = sizes[kind]
    if kv.get("size"):
        w, d = [int(v) for v in str(kv["size"]).split(",")] if isinstance(kv["size"], str) else kv["size"]
    dry = kv.get("dry") in (True, "true", "1", 1)
    at = kv.get("at")
    if not at:
        site = {"do": "site", "w": w + 2, "d": d + 2}
        if kv.get("near"):
            nx, nz = (kv["near"] if isinstance(kv["near"], list) else [float(v) for v in str(kv["near"]).split(",")])[:2]
            site.update(x=nx, z=nz, r=16)
        st, msg = ask(site, 90)
        found = [[int(a), int(b), int(c)] for a, b, c in re.findall(r"at (-?\d+),(-?\d+),(-?\d+)", msg or "")]
        if not found and not kv.get("near"):
            # None by the body (13.11 «Проба» e41: Ярополк and Лука «ждём от старосты точку под погреб» — nothing near them was
            # level, and the site was never looked for elsewhere): the land round the village's centre, as a player walks
            # over to look — wider ring after ring — then the first answer's words stand.
            ctr = board().get("center")
            if ctr and len(ctr) >= 2:
                for rr in (24, 40):
                    st2, msg2 = ask(dict(site, x=ctr[0], z=ctr[-1], r=rr), 90)
                    found = [[int(a), int(b), int(c)] for a, b, c in re.findall(r"at (-?\d+),(-?\d+),(-?\d+)", msg2 or "")]
                    if found:
                        break
        if not found:
            raise Fail("места под %dx%d рядом нет: %s. Ищи сам: `construct %s near=x,z` у другой точки (`around`, "
                       "`scout x,z` — что там), староста даёт вид и размеры, а место выбирает строитель"
                       % (w, d, msg[:200], kind))
        # Not up on a ridge the walk does not climb (18.10: Твердислав's hut for Олеся drawn at 504797 129 514949, on
        # Смоляной Бор's gravel ridge 12 above him, every cell «no path»; the third place offered stood at 116).
        import ridge
        here = bot_pos()
        low = [c for c in found if not ridge.high(ctl.data_path(), c[0], c[2], here[1] if here else None, y=c[1])]
        if not low:
            raise Fail("места под %dx%d рядом нет: ровное только высоко (%s) — туда не дойти пешком; укажи at=x,y,z ниже "
                       "или near= в другом месте" % (w, d, ", ".join("%d %d %d" % tuple(c) for c in found[:3])))
        at = [low[0][0] + 1, low[0][1], low[0][2] + 1]
    # The wood that grows here, when neither the order nor the village's style names the walls (11.11: «Ярополк
    # решил делать склад из сосны, хотя вокруг только клёны» — the draft's default was pine: 70 pine logs, 16 pine beams).
    # Not the code's choice (the player: «такие вещи должен решить или староста, или НПС, что строит»): the village's wood
    # chosen by its elder or builder (village wood / «/деревня лес»), else the resident names it.
    if not kv.get("walls") and not _style_walls():
        chosen = _village_wood()
        if chosen:
            kv["walls"] = "logs:" + chosen
            kv.setdefault("beam-wood", chosen)
        else:
            try:
                in_village = village.place_of(village.load(ctl.data_path()), me()["id"]) is not None
            except Exception:      # noqa: BLE001
                in_village = False
            raise Fail("из какой породы строить? %s Вокруг растёт: %s. Выбери сам и дай walls=logs:<порода> (например "
                       "walls=logs:maple)%s"
                       % ("Порода деревни не выбрана." if in_village else "Стиль не называет стен.",
                          _local_woods_text(at) or "деревьев рядом не видно",
                          ", или запиши породу деревни: village wood <порода> (или спроси старосту)" if in_village else ""))
    name = "%s-%s" % (kind, int(time.time()) % 100000)
    cmd = [sys.executable, os.path.join(HERE, "architect.py"), "--bot", str(me()["id"]), "--kind", kind,
           "--at", ",".join(str(int(v)) for v in at), "--size", "%d,%d" % (w, d), "--name", name]
    if kv.get("seed") is not None:
        cmd += ["--seed", str(kv["seed"])]
    for k, flag in CONSTRUCT_OPTS.items():
        if kv.get(k) not in (None, ""):
            cmd += [flag, str(kv[k])]
    # The door: on the side given (doorside=n|s|e|w), or the side looking best at face=x,z (a village's centre: the
    # admin wants the huts' doors towards the square, 10.10); else the draftsman picks one.
    side = str(kv.get("doorside") or "")
    if side not in ("n", "s", "e", "w") and kv.get("face"):
        tx, tz = (kv["face"] if isinstance(kv["face"], list) else [float(v) for v in str(kv["face"]).split(",")])[:2]
        cx, cz = at[0] + (w - 1) / 2.0, at[2] + (d - 1) / 2.0
        ways = {"n": (0, -1), "s": (0, 1), "e": (1, 0), "w": (-1, 0)}
        side = max(ways, key=lambda k: ways[k][0] * (tx - cx) + ways[k][1] * (tz - cz))
    if side in ("n", "s", "e", "w"):
        cmd += ["--door", side]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=os.environ.copy())
    if r.returncode != 0:
        raise Fail("чертёж не вышел: " + (r.stderr or r.stdout)[-300:])
    plan = json.load(open(os.path.join(plans_dir(), name + ".json"), encoding="utf-8"))
    return build_drawn(plan, name, kind, at, w, d, dry, kv)


def plans_dir():
    """The bot's own plans folder (the mod's PlansDir)."""
    return os.path.join(os.path.dirname(ctl.bot_path("in")), "plans")


def build_drawn(plan, name, kind, at, w, d, dry, kv):
    """A plan in the bot's plans folder built as `construct` builds its drafts (a copy of a sample too, s_sample): the
    materials against the bag and the stores near, the missing ones into the village's needs, or the plot claimed and
    the build begun (the pit dug first, the beams after)."""
    need = {}
    for c in plan["cells"]:
        k = norm(c[3])
        need[k] = need.get(k, 0) + 1
    if plan.get("beams"):
        need["supportbeam-" + plan["beams"][0][6].split("-", 1)[1]] = sum(math.ceil(math.dist(b[:3], b[3:6])) for b in plan["beams"])
    if plan.get("door") and routine_door(plan).get("code"):
        k = norm(routine_door(plan)["code"])
        need[k] = need.get(k, 0) + 1
    if plan.get("bed"):
        need["bed-hay-head"] = need.get("bed-hay-head", 0) + 1
    if plan.get("daub"):
        need["daubraw"] = 8 * len(plan["daub"])
    have = {}
    for c, n in bag_items():
        have[norm(c)] = have.get(norm(c), 0) + n
    # Stores near the bot, and the village's first store (its vessels round it) when that is out of reach (10.10 the
    # storehouse draft at 505468 «lacked» logs while 160 lay in the vessels 17 m off). The two looks do not overlap.
    here = bot_pos()
    s0 = (board().get("stores") or [None])[0]
    d0 = dist(s0["pos"], here) if s0 and here else 0
    st, msg = ask({"do": "stock", "r": 16 if d0 <= 12 else max(2, min(16, int(d0) - 7))}, 15)
    if d0 > 12:
        st2, msg2 = ask({"do": "stock", "x": s0["pos"][0], "y": s0["pos"][1], "z": s0["pos"][2], "r": 6, "vr": 3}, 15)
        msg = (msg or "") + "; " + (msg2 or "")
    for m in re.finditer(r"([a-z0-9\-]+) x(\d+)", msg or ""):
        have[norm(m.group(1))] = have.get(norm(m.group(1)), 0) + int(m.group(2))
    missing = {k: v - have.get(k, 0) for k, v in need.items() if have.get(k, 0) < v}
    x1, z1 = at[0] + w - 1, at[2] + d - 1
    # A pit first (a cellar): the stair and the room are dug, then built from inside — said in every answer, as the
    # chain below does it (12.11 «Проба» e29: the dry answer said nothing of it and the build began from the rim).
    pit = ("сначала котлован: dig plan=%s (%d клеток, со ступенями к двери), потом " % (name, len(plan["dig"]))
           if plan.get("dig") else "")
    if dry:
        print("чертёж %s у %s; нужно: %s; не хватает: %s; строить: %sbuild plan=%s" % (name, ",".join(str(v) for v in at),
              ", ".join("%s ×%d" % kv2 for kv2 in sorted(need.items())),
              ", ".join("%s ×%d" % kv2 for kv2 in sorted(missing.items())) or "ничего", pit, name))
        return None
    # The site among its own places (shown at every turn; `go навес`): 21.10 lab, Марфа stood 7 m from the shelter she
    # had drawn and half built, and told Будимир «навес я сама не нашла».
    try:
        import places
        places.put(ctl.data_path(), me()["id"], BUILD_RU.get(kind, kind), [at[0] + w // 2, at[1], at[2] + d // 2],
                   "своя постройка (чертёж %s)" % name)
    except Exception:       # noqa: BLE001
        pass
    # partial=true: builds with what there is (the player, 10.10: «начни стройку, не имея полный пак ресурсов, чтобы
    # освобождать сумку»); the build stops where a thing runs out, and is built on once it is brought.
    if missing and kv.get("partial") not in (True, "true", "1", 1):
        text = ", ".join("%s ×%d" % kv for kv in sorted(missing.items(), key=lambda x: -x[1]))
        village.add_need(ctl.data_path(), me()["id"], me().get("name"), "на %s у %s,%s: %s" % (kind, at[0], at[2], text[:150]))
        print("чертёж %s готов (%s), но не хватает: %s. Записал в нужды деревни; собери и скажи %sbuild plan=%s%s"
              % (name, "у %s" % ",".join(str(v) for v in at), text, pit, name,
                 ", потом beam plan=%s" % name if plan.get("beams") else ""))
        return None
    # The plot takes the cellar's stair too (it goes out of the room's square).
    xs = [at[0] - 1, x1 + 1] + [c[0] for c in plan.get("dig") or []]
    zs = [at[2] - 1, z1 + 1] + [c[2] for c in plan.get("dig") or []]
    village.claim_plot(ctl.data_path(), me()["id"], me().get("name"), [min(xs), min(zs), max(xs), max(zs)], kind)
    steps = [{"do": "build", "plan": name, "n": 4}]      # piles in it (firewood by a hearth) of 4, not full piles of 32
    if dig_step(plan, name):
        steps.insert(0, dig_step(plan, name))
    if plan.get("beams"):
        steps.append({"do": "beam", "plan": name, "optional": True})
    return chain(steps, "стройка %s" % kind)


# ---- a sample from the world (13.11, copybuild.py) ----

SAMPLE_TAKE = ("снять", "взять", "осмотреть", "take", "copy")
SAMPLE_PUT = ("поставить", "построить", "строить", "копия", "put", "build")
SIDE_WORDS = {"n": "n", "s": "s", "e": "e", "w": "w", "north": "n", "south": "s", "east": "e", "west": "w",
              "север": "n", "юг": "s", "восток": "e", "запад": "w", "с": "n", "ю": "s", "в": "e", "з": "w"}
LAT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
               ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f",
                "h", "c", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def sample_slug(name):
    """A file name of the plans folder for a sample's name (the mod takes [a-z0-9-] names): «дом старосты» → dom-starosty."""
    s = "".join(LAT.get(ch, ch) for ch in str(name).lower())
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:40] or "obrazec"


def _point3(v):
    if isinstance(v, list):
        nums = [str(t) for t in v]
        if len(nums) >= 3 and all(re.match(r"^-?\d+(\.\d+)?$", t) for t in nums[:3]):
            return [int(math.floor(float(t))) for t in nums[:3]]
        return None
    nums = str(v or "").replace(",", " ").split()
    if len(nums) == 3 and all(re.match(r"^-?\d+(\.\d+)?$", t) for t in nums):
        return [int(math.floor(float(t))) for t in nums]
    return None


def look_cells(box):
    """The blocks of a box as one look shows them, (x,y,z) -> code, in scans of at most 4096 blocks (layers apart)."""
    import sitework
    x0, y0, z0, x1, y1, z1 = (int(v) for v in box)
    per = max(1, 4096 // ((x1 - x0 + 1) * (z1 - z0 + 1)))
    cells = {}
    y = y0
    while y <= y1:
        top = min(y1, y + per - 1)
        st, msg = None, ""
        for _ in range(3):
            st, msg = ask({"do": "scan", "box": [x0, y, z0, x1, top, z1]}, 30)
            if st == "failed" and "load" in (msg or ""):
                time.sleep(3)
                continue
            break
        if st not in ("ok", "done") or "columns x" not in (msg or ""):
            raise Fail("осмотр не вышел: %s" % ((msg or "мир не ответил")[:160]))
        got = sitework.scan_cells(msg)
        for yy in range(y, top + 1):
            for xx in range(x0, x1 + 1):
                for zz in range(z0, z1 + 1):
                    c = got.get((xx, yy, zz), "air")
                    cells[(xx, yy, zz)] = "air" if c == "?" else str(c).removeprefix("game:")
        y = top + 1
    return cells


def sample_names():
    try:
        return sorted(f[7:-5] for f in os.listdir(plans_dir()) if f.startswith("sample-") and f.endswith(".json"))
    except OSError:
        return []


@skill("образец", "снять x,y,z [имя] | поставить <имя> [at=x,y,z | near=x,z] [face=n|s|e|w] [wood=порода] [for=имя] [dry=true] | <имя>",
       "постройка, что уже стоит (дом игрока, показанный образец), — снять как чертёж и поставить её копию", "стройка")
def s_sample(words, kv):
    """`образец снять x,y,z [имя]` — осмотреть постройку у точки (её стена, пол, крыша; подойди к ней сам, в 32 м) и
    записать её чертёж: что поставлено руками — стены, пол, крыша, дверь, кровать, лестницы, мебель — как стоит, по
    сторонам; земля, трава, деревья — нет. Содержимое сундуков, надписи и балки взгляд не берёт.
    `образец поставить <имя> [at=x,y,z | near=x,z] [face=n|s|e|w]` — копия: место (at= — северо-западный угол на
    уровне земли, как его даёт site; без at= — ровное место рядом с near= или с самим образцом, в кольце домов деревни:
    не дальше 40 м от её центра, иначе ответ «дальше», и место ищи у центра и других домов), вход на стороне face=
    (без него — как у образца; дом повернётся целиком), wood=<порода> — свои брёвна и доски вместо пород образца
    (порода, что деревне рубить нельзя — орех, плодовые, — сама меняется на разрешённую, это скажут в ответе);
    for=<имя жителя> — для кого дом: копия станет домом ЭТОГО жителя, а не твоим;
    сверяет материалы, копает лишнюю землю внутри, строит. dry=true — только чертёж копии и что нужно.
    `образец <имя>` — что за образец, вид сверху; `образец` — список снятых."""
    import copybuild
    w0 = str(words[0]).lower() if words else ""
    if w0 in SAMPLE_TAKE:
        return _sample_take(words[1:], kv, copybuild)
    if w0 in SAMPLE_PUT:
        return _sample_put(words[1:], kv, copybuild)
    names_ = sample_names()
    if not words:
        print("снятые образцы: %s" % ", ".join(names_) if names_ else
              "образцов нет. Снять постройку, что стоит: образец снять x,y,z [имя] (точка её стены; подойди к ней сам)")
        return None
    s = plan_file("sample-" + sample_slug(" ".join(str(w) for w in words)))
    if not s:
        raise Fail("нет образца «%s»; есть: %s" % (" ".join(str(w) for w in words), ", ".join(names_) or "никаких"))
    print(_sample_text(s, copybuild))
    return None


def _sample_text(s, copybuild):
    need = copybuild.materials(s)
    return ("образец %s (с %s): %d×%d, высота %d, вход — %s%s%s; блоков %d: %s\nсверху (# стена, _ проход, D дверь, B кровать, "
            "+ выше): %s\nкопия — образец поставить %s near=x,z [face=n|s|e|w] [wood=порода]"
            % (s["name"], ",".join(str(v) for v in s["from"]), s["size"][0], s["size"][1], s.get("height") or 0,
               copybuild.RU[s["face"]], ", дверь %s" % s["door"]["code"] if s.get("door") else ", двери нет (проём)",
               ", кровать" if s.get("bed") else "", len(s["rel"]),
               ", ".join("%s ×%d" % kv for kv in sorted(need.items(), key=lambda x: -x[1])[:12]),
               " / ".join(copybuild.picture(s)), s["name"]))


def _sample_take(words, kv, copybuild):
    point = _point3(kv.get("at")) or (_point3(words[0]) if words else None)
    rest = words[1:] if words and _point3(words[0]) else words
    if point is None and len(words) >= 3 and _point3(words[:3]):
        point, rest = _point3(words[:3]), words[3:]
    if point is None:
        raise Fail("где постройка? образец снять x,y,z [имя] — точка её стены (inspect, see, scan — что там)")
    here = bot_pos()
    if here and math.dist([here[0], here[-1]], [point[0], point[2]]) > 32:
        raise Fail("до постройки %d м — подойди к ней (go %d,%d), посмотри, потом снимай"
                   % (math.dist([here[0], here[-1]], [point[0], point[2]]), point[0], point[2]))
    label = " ".join(str(w) for w in rest) or str(kv.get("name") or "")
    slug = sample_slug(label) if label else "%d-%d" % (point[0] % 1000, point[2] % 1000)
    r = copybuild.LIMIT_XZ // 2
    box = [point[0] - r, point[1] - 5, point[2] - r, point[0] + r, point[1] + copybuild.LIMIT_Y - 5, point[2] + r]
    sample = None
    for _ in range(2):
        cells = look_cells(box)
        sample, err = copybuild.take(cells, point, label or slug)
        if err:
            raise Fail(err)
        o, sz, h = sample["origin"], sample["size"], sample["height"]
        lo = o[1] - sample["below"]
        edge = (o[0] <= box[0] or o[2] <= box[2] or o[0] + sz[0] - 1 >= box[3] or o[2] + sz[1] - 1 >= box[5]
                or lo + h - 1 >= box[4] or lo <= box[1])        # (a cellar going deeper than the look: looked again lower)
        if not edge:
            break
        if sz[0] > copybuild.LIMIT_XZ or sz[1] > copybuild.LIMIT_XZ or h > copybuild.LIMIT_Y:
            raise Fail("постройка больше %d×%d×%d — это не один дом (или к нему примыкает соседнее: забор, дорога); "
                       "дай точку другой стены" % (copybuild.LIMIT_XZ, copybuild.LIMIT_XZ, copybuild.LIMIT_Y))
        cx, cz = o[0] + sz[0] // 2, o[2] + sz[1] // 2
        box = [cx - r, lo - 2, cz - r, cx + r, lo - 2 + copybuild.LIMIT_Y + 2, cz + r]
    else:
        raise Fail("постройка не уместилась в осмотр %d×%d — она больше одного дома" % (copybuild.LIMIT_XZ, copybuild.LIMIT_XZ))
    sample["name"] = label or slug
    sample["slug"] = slug
    sample["taken"] = time.time()
    sample["by"] = me().get("name")
    os.makedirs(plans_dir(), exist_ok=True)
    path = os.path.join(plans_dir(), "sample-%s.json" % slug)
    again = os.path.exists(path)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(sample, f, ensure_ascii=False)
    sample["name"] = slug
    print("снял%s: " % (" заново (прежний образец с этим именем заменён)" if again else "") + _sample_text(sample, copybuild))
    return None


COPY_RING_MAX = 40          # a copy of a sample put with no place given goes this far from the village's centre at most (the houses' ring: routine.PROJECT_KINDS «house» (14, 40))
COPY_RING_MID = 28          # …and when the sample stands farther out, the search is round this ring (routine.HUT_RINGS' outer)


def _sample_put(words, kv, copybuild):
    if not words:
        raise Fail("какой образец? образец поставить <имя>; есть: %s" % (", ".join(sample_names()) or "никаких — сначала образец снять x,y,z"))
    slug = sample_slug(" ".join(str(w) for w in words))
    s = plan_file("sample-" + slug)
    if not s:
        raise Fail("нет образца «%s»; есть: %s" % (slug, ", ".join(sample_names()) or "никаких"))
    who = None
    if kv.get("for") not in (None, ""):         # whose house the copy is (14.11 e80): a resident's name or number
        who = _resident_id(kv.get("for"))
        if who is None:
            raise Fail("для кого копия? for=<имя жителя или его номер>; «%s» среди жителей нет" % kv.get("for"))
        if str(who) == str(me()["id"]):
            who = None
    face = SIDE_WORDS.get(str(kv.get("face") or kv.get("doorside") or "").lower()) or s["face"]
    k = copybuild.turns(s["face"], face)
    w, d = copybuild.turned_size(s["size"], k)
    h = s.get("height") or 4
    at = _point3(kv.get("at"))
    cands = [at] if at else []
    centre = None
    try:
        centre = board().get("center")
    except Exception:      # noqa: BLE001 — no place of its own: nothing to keep the copy near
        pass
    if not at:
        near = kv.get("near")
        nx, nz = ((near if isinstance(near, list) else [float(v) for v in str(near).split(",")])[:2] if near
                  else (s["from"][0], s["from"][2]))
        if centre and not near and math.dist([nx, nz], [centre[0], centre[-1]]) > COPY_RING_MAX - 16:
            # The sample stands out of the village's ring of houses (or at its edge): the copy is looked for on the ring
            # between the sample and the centre, not round the sample (14.11 Зарево e99: Забава's copy of the elder's
            # house stood 48 m from the centre, «слишком далеко от поселения»)
            d0 = math.dist([nx, nz], [centre[0], centre[-1]])
            k = min(1.0, COPY_RING_MID / max(d0, 1.0))
            nx, nz = centre[0] + (nx - centre[0]) * k, centre[-1] + (nz - centre[-1]) * k
        st, msg = ask({"do": "site", "w": w + 2, "d": d + 2, "h": min(8, max(2, h)), "x": nx, "z": nz, "r": 16}, 90)
        found = [[int(a), int(b), int(c)] for a, b, c in re.findall(r"at (-?\d+),(-?\d+),(-?\d+)", msg or "")]
        import ridge
        here = bot_pos()
        found = [c for c in found if not ridge.high(ctl.data_path(), c[0], c[2], here[1] if here else None, y=c[1])]
        if centre and not near:
            inside = [c for c in found if math.dist([c[0], c[2]], [centre[0], centre[-1]]) <= COPY_RING_MAX]
            if found and not inside:
                raise Fail("ровное место под %d×%d нашлось только в %d м и дальше от центра деревни — дома ставят в её кольце "
                           "(до %d м от центра, рядом с другими домами). Дай near=x,z у центра деревни, у других домов, или at=x,y,z"
                           % (w, d, min(int(math.dist([c[0], c[2]], [centre[0], centre[-1]])) for c in found), COPY_RING_MAX))
            found = inside
        if not found:
            raise Fail("ровного места под %d×%d у %d,%d нет: %s. Дай near=x,z в другом месте или at=x,y,z"
                       % (w, d, nx, nz, (msg or "")[:160]))
        cands = [[f[0] + 1, f[1], f[2] + 1] for f in found[:4]]
    # The ground there, as a builder looks before laying the first log: what is in the way, what to dig, where it hangs.
    # No place of its own given: the first of the flat places the search found whose ground takes the copy (14.11 Зарево
    # e81: the first one had a fruit tree in its wall line; the others were not looked at).
    dys = [c[1] for c in s["rel"]] or [0]
    ground = sum(1 for c in s["rel"] if c[1] == 0)
    why = None
    for cand in cands:
        at = cand
        look = look_cells([at[0] - 1, at[1] + min(min(dys), -1), at[2] - 1, at[0] + w, at[1] + max(dys), at[2] + d])
        dig, holes, others = copybuild.site_check(s, at, face, look)
        if others:
            why = ("на месте %s уже стоит чужое: %s — выбери другое место (near=x,z или at=)"
                   % (",".join(str(v) for v in at), ", ".join("%s у %s" % (c, ",".join(str(v) for v in p)) for p, c in others[:4])))
        elif len(holes) > max(2, ground // 6):
            why = ("место у %s неровное: под стенами %d пустых клеток (яма, склон) — дай другое место (near=, at=)"
                   % (",".join(str(v) for v in at), len(holes)))
        else:
            why = None
            break
    if why:
        raise Fail(why)
    plants = [p for p in dig if re.match(r"^(fruitingbush-|berrybush|bigberrybush|sapling-)", look.get(tuple(p), ""))]
    name = _copy_name_at(slug, at, face) or "copy-%s-%d" % (slug[:24], int(time.time()) % 100000)
    wood, only, wood_say = _sample_wood(kv.get("wood"), s, copybuild)
    plan = copybuild.place(s, at, face, wood=wood, name=name, only=only)
    if dig:
        plan["dig"] = [list(p) for p in dig]
    plan["materials"] = copybuild.materials(plan)
    with open(os.path.join(plans_dir(), name + ".json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False)
    dry = kv.get("dry") in (True, "true", "1", 1)
    print("копия образца %s у %s, вход — %s%s%s" % (s.get("name") or slug, ",".join(str(v) for v in at), copybuild.RU[face],
          "; сначала выкопать %d клеток земли и зарослей внутри%s" % (len(dig), (" (кусты и поросль: %d — как игрок, ломает и идёт дальше)" % len(plants)) if plants else "") if dig else "",
          "; под стенами %d пустых клеток — засыпь их" % len(holes) if holes else ""))
    if wood_say:
        print(wood_say)
    home = _copy_as_home(plan, name, dry, who)
    if home:
        print(home)
    return build_drawn(plan, name, "копия " + slug, at, w, d, dry, kv)


def _sample_wood(asked, s, copybuild):
    """(wood, only, say) for copybuild.place: the wood a copy is built of (14.11 e73: the elder's sample wanted walnut, a
    wood the village may not fell — «орех не рубим» — and the build stood for lack of logs). A wood the village's rule
    turns down is never the copy's: the sample's others stay as they are and the turned-down ones become one the village
    may cut and has or can get — the village's own wood, else what lies in the bag, else the sample's own other wood.
    wood=<порода> not turned down is built as asked."""
    asked = (wood_code(asked) or str(asked)) if asked else None
    rules = tree_rules()
    banned = set(rules.get("species") or [])
    have = copybuild.woods_in(s)
    if asked and asked not in banned:
        return asked, None, None
    bad = {asked} if asked else {w for w in have if w in banned}
    if not bad:
        return None, None, None
    cands = [_village_wood()]
    bag = {}
    for c, n in bag_items():
        m = re.match(r"^(?:log-placed|log-grown|planks)-([a-z]+)", str(c or ""))
        if m:
            bag[m.group(1)] = bag.get(m.group(1), 0) + n
    cands += sorted(bag, key=lambda w: -bag[w])
    cands += sorted((w for w in have if w not in bad), key=lambda w: -have[w])
    cands += ["oak", "pine", "birch", "maple"]
    alt = next((w for w in cands if w and w in copybuild.WOODS and w not in banned and w not in bad), None)
    names = ", ".join(WOOD_RU.get(w, w) for w in sorted(bad))
    say = ("%s деревне рубить нельзя (слово старосты, плодовое дерево) — копия строится из %s вместо него%s; другую породу — wood=<порода>"
           % (names[:1].upper() + names[1:], WOOD_RU.get(alt, alt),
              "" if asked else " (остальные породы образца остаются как есть)"))
    return alt, (None if asked else bad), say


def _copy_name_at(slug, at, face):
    """The name of the copy of this sample already drawn on the same spot facing the same way (14.11 Зарево: Гостомысл set
    the same copy down again and again — a new copy-… file each time, 7 in his plans): it is drawn over, not beside."""
    folder = plans_dir()
    pre = "copy-%s-" % slug[:24]
    try:
        names = sorted(f[:-5] for f in os.listdir(folder) if f.startswith(pre) and f.endswith(".json"))
    except OSError:
        return None
    for n in names:
        p = plan_file(n) or {}
        if [int(v) for v in p.get("origin") or []] == [int(v) for v in at] and p.get("face") == face:
            return n
    return None


def _resident_id(word):
    """The id of the resident a word names (a bot's name in any case: «Забава», «Забаве», «забава», or its number), or None."""
    w = str(word or "").strip().lstrip("@").casefold()
    if not w:
        return None
    bots = ctl.bots_list()
    for b in bots:
        if str(b.get("id")) == w or str(b.get("name") or "").casefold() == w:
            return b["id"]
    for cut in (1, 2):
        if len(w) - cut >= 3:
            for b in bots:
                n = str(b.get("name") or "").casefold()
                if len(n) - cut >= 3 and n[:-cut] == w[:len(n) - cut] and abs(len(n) - len(w)) <= 2:
                    return b["id"]
    return None


def _copy_as_home(plan, name, dry, who=None):
    """A copy set down by one whose own house is drawn but not begun (13.11 Гостомысл: hut-3770 drawn, 0 of 89 laid, then
    the elder's sample to copy): the copy is his house now, as a new draft of his is (routine.adopt_design) — else the
    routine would go on building the old draft beside the copy. A house begun stays; the copy is built apart.
    who: the resident the copy is for (`for=`, 14.11 e80: Гостомысл built it for Забава and it was written as his own
    house) — the house goes to that one's record (rt.st huts), the builder's own drawn house is left alone."""
    import routine
    bid = me()["id"]
    target = bid if who is None else who
    rt = routine.Routine(ctl.data_path(), bid)
    ctx = routine.Ctx(ctl.data_path(), bid, ctl.bots_list())
    ctx.rt = rt
    rec = (rt.st.get("huts") or {}).get(str(target)) or {}
    if target != bid and (rec.get("complete") or ctx.home(target)):
        return "у %s свой дом уже есть — копия строится отдельно, домом его не записана" % ctx.name(target)
    h = rt.st.get("hut") or {}
    drafted = h if str(h.get("for")) == str(target) else {}
    old = drafted.get("plan") or (rec.get("plan") if target != bid and not rec.get("complete") else None)
    if target == bid and not old:
        return None
    if old == name:
        return None
    cells = []
    if old:
        drawn = plan_file(old) or {}
        cells = [c for c in drawn.get("cells") or [] if len(c) > 3]
    laid = 0
    if cells:
        xs, ys, zs = [c[0] for c in cells], [c[1] for c in cells], [c[2] for c in cells]
        try:
            there = look_cells([min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)])
        except Fail:
            return "дом %s: не видно, начат ли — копия строится отдельно" % old
        laid = sum(1 for c in cells if norm(there.get(tuple(c[:3]), "air")) == norm(c[3]))
    if laid > 2:
        return "дом %s уже начат (%d блоков на месте) — копия строится отдельно от него" % (old, laid)
    whose = "твоим домом" if target == bid else "домом для %s" % ctx.name(target)
    if dry:
        return ("дом %s не начат: без dry=true копия станет %s вместо него" % (old, whose)) if old else             "без dry=true копия станет %s" % whose
    if not os.path.exists(os.path.join(routine.plans_dir(ctx), name + ".json")):
        return "дом остаётся как есть: распорядок не видит копию в своей папке чертежей — копия строится отдельно"
    why = routine.check_design(ctx, rt, target, name)
    if why:
        return "копия здесь не годится под дом (%s) — строится отдельно" % why
    if target == bid:
        routine.adopt_design(ctx, bid, plan.get("kind") or "copy", name)
    else:
        at = plan.get("origin")
        if drafted:
            rt.st["hut"] = dict(drafted, at=at, need=routine.plan_need(plan), plan=name, checked=time.time(), opts="agent")
        r2 = rt.st.setdefault("huts", {}).setdefault(str(target), {})
        r2.update(plan=name, at=at, lack=None)
        rt.set_flag("hut-at-%s" % target, at)
        village.diary_add(ctl.data_path(), bid, "строю копию образца как дом для %s (%s)" % (ctx.name(target), name))
    rt.save()
    if target == bid:
        return "свой дом теперь — эта копия" + (" (вместо не начатого %s)" % old if old else "")
    return "дом для %s теперь — эта копия" % ctx.name(target) + (" (вместо не начатого %s)" % old if old else "") +         "; твой собственный дом не тронут"


def norm(code):
    """A code without its turning (the bag holds one turn of a piece, the plan wants another)."""
    if (code or "").startswith("daubraw"):
        return "daubraw"                    # raw daub of any colour (its sand's)
    code = re.sub(r"((?:fence|wattle)gate-[a-z]+)-[nw]-", r"\1-n-", code or "")      # a gate either way is the same thing in the bag
    return re.sub(r"-(north|east|south|west|ud|ns|we|up|down|free|snow\d?)(?=-|$)", "", code)
