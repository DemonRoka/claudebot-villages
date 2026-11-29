"""Levelling ground in words (levelwork.py, levelland.py; 15.11 «Проба» Зарево: «снести холмы выше 111 к западу от склада»)."""
import ctl
import levelland as ll
import levelwork
from handles import handle, data, me, Fail


def _num(words):
    return int(words[1]) if len(words) > 1 and str(words[1]).isdigit() else None


def _mine_or(d, bot, n):
    if n is not None:
        return n
    j = levelwork.mine(d, bot)
    if j is None:
        vid, _v = levelwork.place_of(d, bot)
        live = levelwork.jobs(d, vid, live=True)
        if len(live) == 1:
            return live[0]["n"]
        raise Fail("назови номер выравнивания (выровнять — список)")
    return j["n"]


def _mine_or_confirm(d, bot, n):
    if n is not None:
        return n
    vid, _v = levelwork.place_of(d, bot)
    waiting = [j for j in levelwork.jobs(d, vid) if j.get("state") == "confirm"]
    if len(waiting) == 1:
        return waiting[0]["n"]
    raise Fail("назови номер раскопки (выровнять — список)")


def _xz(v):
    if isinstance(v, (list, tuple)):
        nums = [int(float(x)) for x in v]
    else:
        nums = [int(float(x)) for x in str(v).replace(";", ",").replace(" ", ",").split(",") if x]
    if len(nums) == 3:
        nums = [nums[0], nums[2]]
    if len(nums) != 2:
        raise Fail("место — x,z")
    return nums


@handle("выровнять", "[к западу от склада | здесь r=8 | x1,z1,x2,z2] до=Y [засыпать=да] [отвал=x,z] [смотреть] | "
        "по меткам [до=Y] | да N | зона ID | помочь N | пауза | дальше N | стоп N",
        "зона раскопки: срезать холмы до высоты Y, раскопать по ямкам-меткам или нарисованную зону (лопатой и киркой)",
        aliases=("выравнять", "холм", "сровнять"))
def level(words, kv):
    """Выровнять землю: всё природное выше высоты Y (земля, гравий, камень; трава уходит с землёй) срезается слоями сверху,
    край — уступами по блоку (не обрыв), деревья, постройки, склады, грядки и вода не трогаются. Высота — как показывает
    игра под ногами: «до=111» — земля встанет так, что стоишь на 111 (как у склада). Сначала тело идёт и смотрит место
    (что выше, сколько блоков, где холмы) — слова придут ходом; потом копает само, ты говоришь.
      выровнять к западу от склада до=111     — сторона места деревни: склада, центра (деревни), дома, этого места
      выровнять здесь r=8 до=111              — квадрат вокруг тебя
      выровнять 47780,60990,47810,61010 до=111 — прямоугольник (до 64×64)
      … засыпать=да — и низины ниже уровня засыпать вынутой землёй; отвал=x,z — куда ссыпать лишнюю землю (иначе —
      в склад без еды, иначе отвал рядом с работой); смотреть — только посмотреть и сказать, без копки
      выровнять по меткам [до=Y] — игрок выкопал по блоку в углах (2 ямки по диагонали или 4): найду их рядом, скажу,
      что нашёл, и спрошу; выровнять да N — копать так; выровнять зона ID — раскопать зону «Раскопка», нарисованную в панели
      (Мир → Зоны) или старостой. Всё это — зона раскопки деревни: работа кончена, когда в ней пусто.
      выровнять — ход работ деревни; выровнять 3 — подробно; помочь 3 — взяться помогать; пауза — тело снова твоё;
      дальше 3 — вернуться к работе; стоп 3 почему — бросить работу совсем."""
    d, bot = data(), me()["id"]
    if not words and not kv:
        return levelwork.status(d, bot)
    act = str(words[0]) if words else ""
    if act.isdigit() and len(words) == 1 and not kv:
        return levelwork.status(d, bot, int(act))
    if act == "да":
        return levelwork.confirm(d, bot, _mine_or_confirm(d, bot, _num(words)))
    if act == "зона":
        if len(words) < 2:
            raise Fail("выровнять зона <ID> — зоны раскопки деревни: выровнять")
        out = levelwork.start(d, bot, {"zone": str(words[1])}, by="agent")
        if out.startswith("нельзя: "):
            raise Fail(out[8:])
        return out
    if act == "помочь":
        return levelwork.join(d, bot, _mine_or(d, bot, _num(words)))
    if act == "дальше":
        n = _mine_or(d, bot, _num(words))
        return levelwork.join(d, bot, n)
    if act == "пауза":
        n = _mine_or(d, bot, _num(words))
        out = levelwork.leave(d, bot, n, " ".join(words[1:]) or "пауза")
        try:
            ctl.send({"do": "stop"})
        except Exception:      # noqa: BLE001 — the work's thread stops at its next look all the same
            pass
        return out
    if act == "стоп":
        n = _mine_or(d, bot, _num(words))
        why = " ".join(w for w in words[1:] if not str(w).isdigit()) or "агент"
        return levelwork.stop(d, n, why)
    if act == "отвал" or "отвал" in kv and not words:
        j = levelwork.mine(d, bot)
        if j is None:
            raise Fail("нет своей работы выравнивания")
        c = _xz(kv.get("отвал") or words[1:])
        levelwork.update(d, j["n"], lambda jj: jj.update(heap={"centre": c, "named": True}))
        return "Отвал выравнивания №%d — у %d %d" % (j["n"], c[0], c[1])
    look_only = "смотреть" in words or "посмотреть" in words
    marks = any(str(w).startswith(("метк", "ямк")) for w in words)
    words = [w for w in words if w not in ("смотреть", "посмотреть")]
    try:
        rect = ll.rect_of([str(w) for w in words])
    except ValueError as ex:
        raise Fail(str(ex))
    text = " ".join(str(w) for w in words)
    spec = ll.parse("выровнять холм " + text) or {}
    if kv.get("до") is not None:
        try:
            spec["y"] = int(float(kv["до"]))
        except (TypeError, ValueError):
            raise Fail("до=<высота числом>, как показывает игра под ногами")
    if kv.get("r") is not None:
        spec["r"] = max(2, min(32, int(kv["r"])))
    if kv.get("засыпать") is not None:
        spec["fill"] = str(kv["засыпать"]).lower() in ("да", "true", "1")
    if rect:
        spec["rect"] = rect
    if marks:
        spec["marks"] = True
    if not rect and not spec.get("ref") and not spec.get("side"):
        spec["ref"] = "здесь"
    heap = _xz(kv["отвал"]) if kv.get("отвал") is not None else None
    out = levelwork.start(d, bot, spec, by="agent", look_only=look_only, heap=heap)
    if out.startswith("нельзя: "):
        raise Fail(out[8:])
    return out
