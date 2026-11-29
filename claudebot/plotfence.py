"""Every garden and orchard fenced (09.11 «Житница» №77: «огороды должны быть защищены» — wild animals ate and
trampled part of Забава's first beds). Game files: a wattle fence (5 sticks and a knife make 5) and a wattle gate (3 sticks)
are canStep:false — no animal steps onto them (EntityBehaviorControlledPhysics.HandleSteppingOnBlocks skips a canStep:false
block for anything under five times its height), while a soil or cobble wall is stepped over: deer 3.1 blocks, sheep and
mouflon 2.1, hares, pigs, foxes and wolves 1.1. So: a wattle «pen» project round each plot, a block outside its beds, a gate
on the side toward the village (routine's pen drafting with «around», as livestock.fence_deed orders one round the
garden) — built by the village's builders like any project.

    wanted(ctx)           [(title, area x1,z1,x2,z2, near)] — plots and small orchards with no fence ordered
    order(data, vid, by, name, area, title)   the project on the board (village.project_add); its id
    nodes(ctx, rt)        lifetree provider: one order a look for a plot that has none
    promise_words(ctx, text)   a resident's word «поставлю плетень» → the real order (or the honest reason there is none)
"""
import re
import time

MAX_SIDE = 31               # a plot or an orchard bigger than this a side: a person draws its fence (the panel)
IMP = 5.0                   # below one's occupation (7): an order on the board, not the work itself
AGAIN = 600


def _fenced(projects, area):
    """A pen project not dropped whose «around» covers the area (or one ordered for it by title)."""
    x1, z1, x2, z2 = area
    for p in projects or []:
        if p.get("kind") != "pen" or p.get("state") == "dropped":
            continue
        a = p.get("around")
        if isinstance(a, list) and len(a) == 4 and min(a[0], a[2]) <= x1 and max(a[0], a[2]) >= x2 \
                and min(a[1], a[3]) <= z1 and max(a[1], a[3]) >= z2:
            return True
    return False


def _norm(a):
    return [min(a[0], a[2]), min(a[1], a[3]), max(a[0], a[2]), max(a[1], a[3])]


def wanted(ctx):
    view = getattr(ctx, "view", None) or {}
    projects = view.get("projects") or []
    out = []
    for p in view.get("plots") or []:
        a = p.get("area")
        if not (isinstance(a, list) and len(a) == 4) or "огород" not in str(p.get("purpose") or ""):
            continue
        a = _norm(a)
        if a[2] - a[0] + 1 > MAX_SIDE or a[3] - a[1] + 1 > MAX_SIDE or _fenced(projects, a):
            continue
        out.append(("Плетень вокруг огорода %s" % (p.get("name") or p.get("id")), a))
    g = view.get("done", {}).get("garden") if isinstance(view.get("done"), dict) else None
    if isinstance(g, list) and len(g) == 4:
        a = _norm(g)
        if not _fenced(projects, a) and not any(o[1] == a for o in out) and a[2] - a[0] + 1 <= MAX_SIDE:
            out.append(("Плетень вокруг огорода деревни", a))
    try:
        import orchardwork
        import village
        place = village.place_of(village.load(ctx.data), ctx.id)
        for z in orchardwork.orchard_zones(ctx.data):
            if z.get("status") != "active" or z.get("place") != place or not z.get("boxes"):
                continue
            b = z["boxes"][0]
            a = [b[0], b[2], b[3], b[5]]
            if a[2] - a[0] + 1 > MAX_SIDE or a[3] - a[1] + 1 > MAX_SIDE or _fenced(projects, a):
                continue
            out.append(("Плетень вокруг сада «%s»" % z.get("name"), a))
    except Exception:      # noqa: BLE001 — no orchards known: gardens only
        pass
    return out


def order(data, vid, by, name, area, title):
    import village
    x1, z1, x2, z2 = area
    return village.project_add(data, vid, by, "pen", title, why="дикие звери едят и топчут посевы — плетень (зверь через "
                               "него не перешагнёт), калитка к деревне", prio=2, near=[(x1 + x2) // 2, (z1 + z2) // 2],
                               size=[x2 - x1 + 3, z2 - z1 + 3], fill=["грядки"], who=name, material="wattle",
                               around=[x1, z1, x2, z2])


def nodes(ctx, rt):
    if rt is None or getattr(ctx, "vid", None) is None:
        return
    if (rt.st.get("aside") or {}).get("plot-fence", 0) > time.time():
        return
    w = wanted(ctx)
    if not w:
        return
    title, area = w[0]
    import routine

    def post(c, title=title, area=area):
        order(c.data, c.vid, c.id, c.name(c.id), area, title)
        rt.st.setdefault("aside", {})["plot-fence"] = time.time() + AGAIN
    yield IMP, routine.Deed("plot-fence", "заказать плетень: %s (%d..%d, %d..%d)" % (title, area[0], area[2], area[1], area[3]),
                            fn=post, night=True, quiet=True)


# 17.11 «Проба» e192/e205: Ярополк and Марфа promised the garden's fence («плетень ты обещал», «как будет время, поставим») and
# took sticks for it, while the order was not on the board or stood «задумано» and nobody told the builder — «чертежа нет» for
# two days. A word about a fence is made a deed: the order is on the board (the builder's routine drafts and sets it), or it is
# said plainly that there is nothing to promise.
FENCE_RX = re.compile(r"\b(?:плетен\w*|плетн\w*|забор\w*|огражд\w*|огорож\w*)", re.I)
FENCE_VERB_RX = re.compile(r"\b(?:поставлю|поставим|построю|построим|сделаю|сделаем|займусь|займёмся|займемся|возьмусь|"
                           r"возьмёмся|возьмемся|начерчу|начертим|размечу|разметим|сплету|сплетём|сплетем|огорожу)\b", re.I)
GARDEN_RX = re.compile(r"огород|грядк|\bсад|посев|посад", re.I)
ANIMAL_RX = re.compile(r"загон|овц|баран|\bкур(?:а|ы|у|иц|ят)|курятник|цыпл|скот|коров|свин|\bкоз|лошад|кролик|вольер|птичник", re.I)
_NOT_RX = re.compile(r"\bне\s+(?:\w+\s+)?$|\bесли\b|\bбы\b", re.I)


def promised_fence(text):
    """Whether a sentence of the text promises a fence to be made or set (a question, «не…», «если…», «бы» — no)."""
    for m in re.finditer(r"[^.!?\n;]+[.!?]*", str(text or "")):
        s = m.group().strip()
        if not s or s.endswith("?") or not FENCE_RX.search(s):
            continue
        v = FENCE_VERB_RX.search(s)
        if v and not _NOT_RX.search(s[:v.start()]) and not re.search(r"\bбы\b", s):
            return True
    return False


def promise_words(ctx, text):
    """The words under a resident's say that promises a fence ("" with none). A fence for animals (загон, овцы, куры, скот) is
    not the garden's: no words, no order. An open garden pen order is named (its number, its state, who builds it: the builder's
    routine drafts and sets it, nothing to draw by hand). A NEW order is put on the board only when the say points to the
    garden (огород, грядки, сад, a plot's name); none to order — that a fence is not to be promised."""
    if not promised_fence(text) or getattr(ctx, "vid", None) is None or ANIMAL_RX.search(str(text)):
        return ""
    import village
    view = getattr(ctx, "view", None) or {}
    for p in village.projects(view):
        if p.get("kind") == "pen" and GARDEN_RX.search(str(p.get("title") or "")):
            who = p.get("builderName") or "строитель деревни"
            return ("плетень уже заказан: заказ %s «%s» (%s), ставит %s — его разметит и поставит распорядок строителя, "
                    "чертить самому не нужно; срока не обещай, пока заказ не дошёл до «стройка»" % (
                        p["id"], p.get("title"), village.PROJECT_RU.get(p.get("state"), p.get("state")), who))
    names = [str(pl.get("name")).lower() for pl in view.get("plots") or [] if pl.get("name") and len(str(pl.get("name"))) >= 3]
    if not (GARDEN_RX.search(str(text)) or any(n[:max(3, len(n) - 2)] in str(text).lower() for n in names)):
        return ""                       # (a fence of what? not said — no garden order made from a guess)
    w = wanted(ctx)
    if w:
        title, area = w[0]
        pid = order(ctx.data, ctx.vid, ctx.id, ctx.name(ctx.id), area, title)
        return ("плетень заказан сейчас: заказ %s «%s» — на доске; строитель разметит и поставит сам, чертить не нужно; "
                "срока не обещай" % (pid, title))
    return ("плетень ставить не к чему: у огородов и садов деревни он уже заказан или стоит, а нового огорода на доске нет — "
            "не обещай плетень; сначала участок под огород (зона или `till new=true`)")
