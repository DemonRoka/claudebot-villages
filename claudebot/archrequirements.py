"""Preserve explicit building requirements separately from design suggestions."""
import json
import math

ALIASES = {"roofshape": "roof_shape", "door": "door_kind", "doorside": "door", "beam-wood": "beam_wood"}
FIELDS = ("walls", "lower", "upper", "gable", "corners", "frame", "foundation", "floor", "roof", "chimney",
          "beam_wood", "stores", "roof_shape", "ridge", "door", "door_kind", "windows", "porch", "beams",
          "overhang", "storeys", "upper_height", "jetty", "height", "bed")
EXTRA = ("at", "near", "face", "size", "seed", "furnishing")
META = ("dry", "for", "для", "project", "заказ")
# Kinds without a door: open on one side (architect.OPEN_KINDS and the woodshed's lean-to). Their «door» side is the open
# front the plan reports (plan["front"]); a door kind (door=crude) has nothing to be made of (19.11 «Проба» r1/r2: a woodshed
# with door=w failed three paid rounds each, «условие door=w нарушено (в чертеже None)» — no plan of one could ever meet it).
OPEN = ("woodshed", "shelter", "smithy", "kilnshed", "stall")
# near= is someone's word for the spot (a player's, the elder's): the main mass stands on it or within this many blocks of
# it. Farther only with the answer's «moved» (why), and the asker is asked first (village_architect.handoff).
NEAR_KEEP = 4
NEAR_MAX = 24
SIDES = {"north": "n", "south": "s", "east": "e", "west": "w"}
LEAN_SPAN = 3               # a woodshed's lean-to: its depth from the open side (archcheck.roof_out_of_scale)


def _numbers(value, n, key):
    try:
        a = value.split(",") if isinstance(value, str) else list(value)
        if len(a) != n or any(isinstance(v, bool) for v in a):
            raise ValueError()
        nums = [float(v) for v in a]
        if any(not math.isfinite(v) or v != int(v) for v in nums):
            raise ValueError()
        return [int(v) for v in nums]
    except (TypeError, ValueError, OverflowError):
        raise ValueError("%s: нужны %d целых координаты/размера" % (key, n))


def construct(kind, options):
    result = {"kind": kind} if kind else {}
    for key, value in options.items():
        if key in META or value is None:
            continue
        target = ALIASES.get(key, key)
        if target not in FIELDS + EXTRA:
            raise ValueError("архитектор не поддерживает параметр %s; опиши пожелание словами" % key)
        if target in ("at", "near", "face", "size"):
            value = _numbers(value, 3 if target == "at" else 2, key)
            if target == "size" and any(v < 3 or v > 16 for v in value):
                raise ValueError("size: основной корпус от 3×3 до 16×16")
        elif target in ("height", "storeys", "upper_height", "seed"):
            value = _numbers([value], 1, key)[0]
            if target == "storeys" and value not in (1, 2):
                raise ValueError("storeys: обычный генератор поддерживает 1 или 2 этажа")
            if target == "upper_height" and value not in (2, 3):
                raise ValueError("upper_height: 2 или 3")
            if target == "height" and not 2 <= value <= 8:
                raise ValueError("height: от 2 до 8 блоков")
        elif not isinstance(value, str) or len(value) > 100:
            raise ValueError("%s: ожидается короткое текстовое значение" % key)
        if target == "door":
            value = {"north": "n", "south": "s", "east": "e", "west": "w"}.get(value, value)
            if value not in ("n", "s", "e", "w"):
                raise ValueError("doorside: n/s/e/w")
        if target == "door_kind" and value == "crude":
            value = "crude"
        if target in result and result[target] != value:
            raise ValueError("противоречивые значения %s" % target)
        result[target] = value
    return normalize(result)


def normalize(required):
    """The conditions as a plan can meet them, before anyone pays for a drawing: a kind without a door keeps its side
    (door=<side> is its open front) and loses the door's kind; an unknown kind is refused. Returns a new dict."""
    req = dict(required or {})
    kind = req.get("kind")
    if kind:
        try:
            import archcompose
            kinds = archcompose.MASS_KINDS
        except Exception:      # noqa: BLE001 — no generator to ask: the kind stands as given
            kinds = None
        if kinds is not None and kind not in kinds:
            raise ValueError("архитектор не рисует «%s»: %s" % (kind, ", ".join(kinds)))
    if kind in OPEN:
        req.pop("door_kind", None)          # (no door to make: a lean-to, a shed on posts)
    if req.get("door") is not None:
        req["door"] = SIDES.get(req["door"], req["door"])
    if kind == "woodshed" and req.get("door") in ("n", "s", "e", "w") and req.get("size"):
        # A lean-to's 45° roof rises as much as its span from the open side back (archcheck 4b: at most LEAN_SPAN rows on a
        # small utility building): an entrance and a size that make it deeper can never be drawn — said now, not paid for.
        span = req["size"][0] if req["door"] in ("w", "e") else req["size"][1]
        if span > LEAN_SPAN:
            raise ValueError("дровяник %d×%d со входом %s — %d в глубину: односкатная крыша поднимется на %d, слишком "
                             "высоко; глубина 2–%d (например size=%s) или навес shelter" % (
                                 req["size"][0], req["size"][1], req["door"], span, span, LEAN_SPAN,
                                 "%d,%d" % ((LEAN_SPAN, req["size"][1]) if req["door"] in ("w", "e") else (req["size"][0], LEAN_SPAN))))
    return req


def open_side(plan):
    """The side a plan is entered by: its door's, else the open front of a door-less kind ("n"/"s"/"e"/"w" or None)."""
    side = (plan.get("door") or {}).get("side") or plan.get("front")
    return SIDES.get(side, side)


def near_distance(plan, point):
    """Blocks from the point to the main mass's footprint (0: the point is under it)."""
    o, size = plan.get("origin") or [0, 0, 0], plan.get("size") or [1, 1]
    x1, z1, x2, z2 = o[0], o[2], o[0] + size[0] - 1, o[2] + size[1] - 1
    dx = max(x1 - point[0], 0, point[0] - x2)
    dz = max(z1 - point[1], 0, point[1] - z2)
    return math.hypot(dx, dz)


def words(requirements):
    kind = (requirements or {}).get("kind")
    door = ("door — открытая сторона навеса (у %s двери нет): дай основному корпусу door=<эта сторона>, туда он и будет "
            "открыт. " % kind) if kind in OPEN and (requirements or {}).get("door") else \
        "door — сторона двери основного корпуса. " if (requirements or {}).get("door") else ""
    return ("# Обязательные условия заказа\n" + json.dumps(requirements, ensure_ascii=False, sort_keys=True) +
        "\nkind, size и параметры материала/формы относятся к основному корпусу. at — точный site [x,y,z]; " + door +
        "near — точка, которую назвал просящий (его или игрока слово): основной корпус стоит НА ней или не дальше %d "
        "блоков от неё. Раскопка (зона dig) — это ровная площадка под стройку на её высоте, а не помеха. Сдвинуть дальше "
        "можно, только если там правда нельзя (вода, чужой дом, дорога) — тогда в ответе \"moved\": \"почему\" (по-русски, "
        "коротко), не дальше %d блоков; просящий сперва спросит согласия. face — пожелание смотреть входом к точке. "
        % (NEAR_KEEP, NEAR_MAX) +
        "seed — источник вариации, не форма дома. furnishing=dining — столы и скамьи из поддерживаемых деталей. "
        "beams=none запрещает все балки. Условия нельзя молча менять: если они противоречат местности, ресурсам "
        "или возможностям генератора, объясни это в rationale; код не примет нарушающий их чертёж.")


def check(building, plan, required):
    if not required:
        return []
    masses = building.get("masses") or []
    if not masses:
        return []  # compose reports this
    main = masses[0]
    defects = []
    def bad(key, actual):
        defects.append({"code": "requirement", "msg": "условие %s=%s нарушено (в чертеже %s)" % (key, required[key], actual)})
    for key in ("kind", "size") + FIELDS:
        if key not in required:
            continue
        actual = main.get(key)
        if key == "roof_shape":
            actual = main.get("roof_shape") or main.get("roofShape")
        if key == "beams" and required[key] == "none":
            if plan.get("beams"):
                bad(key, "балки присутствуют")
            continue
        if key == "door":
            actual = open_side(plan)            # (a woodshed, a shelter: its open front)
        if key == "height":
            actual = main.get(key, 3)
        if key == "storeys":
            actual = main.get(key, 1)
        if key == "bed" and required[key] == "none":
            if plan.get("bed"):
                bad(key, "есть кровать")
            continue
        if actual != required[key]:
            bad(key, actual)
    site = building.get("site") or {}
    if "at" in required and list(plan.get("origin") or []) != required["at"]:
        bad("at", plan.get("origin"))
    if "near" in required:
        size = plan.get("size") or main.get("size") or [1, 1]
        origin = plan.get("origin") or [site.get("x", 0), 0, site.get("z", 0)]
        off = near_distance({"origin": origin, "size": size}, required["near"])
        moved = str(building.get("moved") or "").strip()
        if off > NEAR_MAX or (off > NEAR_KEEP and not moved):
            defects.append({"code": "requirement", "msg": "условие near=%s нарушено: корпус в %d блоках от точки (можно до %d; "
                            "дальше — только если там правда нельзя: тогда \"moved\": \"почему\" в ответе, до %d)"
                            % (required["near"], round(off), NEAR_KEEP, NEAR_MAX)})
    if required.get("furnishing"):
        if required["furnishing"] != "dining":
            bad("furnishing", "поддерживается dining")
        else:
            codes = [str(c[3]) for c in plan.get("cells") or []]
            if "table-normal" not in codes or not any(c.startswith("plankslab-") for c in codes):
                bad("furnishing", "нужны стол и скамья из полублоков")
    return defects
