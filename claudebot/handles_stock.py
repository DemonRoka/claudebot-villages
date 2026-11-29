"""Handle of things made ahead (reserve.py): the resident's own list of what to keep ready in the store.

  впрок                          the list: how many there are (bag and the village's stores) of how many, how it is made,
                                 why it waited last
  впрок <что> <сколько> ['зачем'] keep that many made ahead (a code or a word: слитки, дрова, доски, факелы, булыжник…)
  впрок <что> 0 | впрок снять <что>   no longer
"""
import os
import re
import time

import handles
from handles import Fail, handle
import reserve

WORDS = {
    "слит": "ingot-copper", "медн": "ingot-copper", "дров": "firewood", "палк": "stick", "кремн": "flint",
    "трав": "drygrass", "сен": "drygrass", "факел": "torch-basic-extinct-up", "верёв": "rope", "верев": "rope",
    "утопт": "packeddirt", "земл": "packeddirt", "сноп": "hay-normal",
}
WOOD = {"сосн": "pine", "берёз": "birch", "берез": "birch", "дуб": "oak", "клён": "maple", "клен": "maple"}
LIMIT = {"ingot": 20, "raw": 128, "craft": 64}


def _code(words):
    """A code from the words: an exact code as given, else a Russian word (доски сосновые → plank-pine)."""
    w = " ".join(str(x) for x in words).lower().replace("ё", "е")
    if re.fullmatch(r"[a-z][a-z0-9-]*", w):
        return w
    wood = next((v for k, v in WOOD.items() if k.replace("ё", "е") in w), "pine")
    if "доск" in w:
        return "plank-" + wood
    if "бревн" in w:
        return "log-placed-%s-ud" % wood
    for k, v in WORDS.items():
        if k.replace("ё", "е") in w:
            return v
    raise Fail("не понял, что это: «%s». Напиши код (например ingot-copper, plank-pine, cobblestone-sandstone) "
               "или слово: слитки, дрова, доски сосновые, брёвна, палки, кремень, трава, факелы, верёвка" % w)


def _ctx():
    import ctl
    import routine
    return routine.Ctx(handles.data(), int(handles.me()["id"]), ctl.bots_list())


def _known():
    """The game's item and block codes (AdminLink writes them at the server's start), without the domain; empty if unknown."""
    rows = handles.read_json(os.path.join(handles.data(), "admin-itemdefs.json"), [])
    return {str(r.get("c", "")).split(":", 1)[-1] for r in rows if isinstance(r, dict)}


def _fail_of(bot, what):
    st = handles.read_json(os.path.join(handles.bot_dir(bot), "brain", "routine.json"), {})
    f = (st.get("flags") or {}).get("reserve-fail-" + what)
    return f if isinstance(f, list) and len(f) == 2 else None


@handle("впрок", "[<что> <сколько> ['зачем'] | <что> 0]",
        "держать заготовленным на складе: что и сколько — решаешь ты; распорядок доделывает, когда свободен",
        who="village", aliases=("stockup", "reserve", "запас"))
def h_reserve(words, kv):
    """Заготовка впрок: что держать готовым, чтобы потом не делать с нуля (слитки меди — потом только разогреть и
ковать; дрова на обжиг; доски на стройку). Не всё подряд: только то, что точно пойдёт в дело скоро, и столько, сколько
нужно на ближайшие заказы — заготовка тоже тратит сырьё, уголь и время.
  впрок                               мой список: сколько есть (сумка + склады деревни) из скольких, почему ждёт
  впрок слитки 6 'на гвозди и долото'  держать 6 медных слитков (отливает тот, кто плавит медь, из самородков у костра деревни)
  впрок plank-pine 16                  код — точный; можно словом: дрова, доски сосновые, брёвна, палки, факелы, верёвка
  впрок слитки 0  |  впрок снять слитки   больше не держать
Делает распорядок, когда по своей линии работы и общим делам нечего; до 6 строк в списке."""
    me = int(handles.me()["id"])
    items = reserve.load(handles.data(), me)
    if not words:
        if not items:
            return "впрок ничего не держу. Пример: впрок слитки 6 'на гвозди'"
        ctx = _ctx()
        lines = []
        for e in items:
            how = reserve.method(e["what"], ctx.kind())
            f = _fail_of(me, e["what"])
            lines.append("%s: %d из %d (%s)%s%s" % (
                e["what"], reserve.have(ctx, e["what"]), int(e["n"]),
                {"ingot": "отливка у костра", "raw": "добыча", "craft": "крафт"}.get(how, "не умею делать"),
                " — " + e["why"] if e.get("why") else "",
                "; ждёт: %s" % f[1] if f and time.time() - f[0] < reserve.FAIL_WAIT else ""))
        return "впрок: " + "; ".join(lines)
    if str(words[0]).lower() in ("снять", "убрать", "remove", "off"):
        what = _code(words[1:])
        n = 0
        why = ""
    else:
        nums = [i for i, w in enumerate(words) if re.fullmatch(r"\d+", str(w))]
        if not nums:
            raise Fail("сколько? впрок <что> <сколько> ['зачем']")
        i = nums[0]
        what = _code(words[:i])
        n = int(words[i])
        why = " ".join(str(w) for w in words[i + 1:]).strip(" '\"")
    rest = [e for e in items if e["what"] != what]
    if n <= 0:
        reserve.save(handles.data(), me, rest)
        return "впрок: %s больше не держу" % what if len(rest) < len(items) else "впрок: %s и так не было в списке" % what
    known = _known()
    if known and what not in known:
        near = sorted(c for c in known if c.startswith(what.split("-")[0] + "-"))[:6]
        raise Fail("в игре нет вещи %s%s" % (what, " (есть: " + ", ".join(near) + ")" if near else ""))
    ctx = _ctx()
    how = reserve.method(what, ctx.kind())
    if how is None:
        raise Fail("%s впрок делать не умею (слитки отливает только тот, кто плавит медь, и только медные)" % what)
    if n > LIMIT[how]:
        raise Fail("%d — слишком много для заготовки (до %d): держи столько, сколько уйдёт в ближайшие дела" % (n, LIMIT[how]))
    if len(rest) >= reserve.MAX_ITEMS:
        raise Fail("в списке уже %d строк — сначала сними ненужное (впрок <что> 0)" % len(rest))
    reserve.save(handles.data(), me, rest + [{"what": what, "n": n, "why": why[:80], "t": round(time.time())}])
    return "впрок: держу %s ×%d%s; сейчас есть %d. Распорядок доделает, когда будет свободен" % (
        what, n, " (" + why[:80] + ")" if why else "", reserve.have(ctx, what))


@handle("придержать", "[<что>[:<сколько>] ['зачем'] [минут=N] | снять <что>]",
        "не отдавать вещь по заявкам и распорядку: слово «придержу» делом; без слов — что придержано; снять — отпустить",
        aliases=("hold", "придержу", "держать"),
        help="""Придержать — твоё слово «пока не отдам» для кода. Сказал соседу «придержу», «не дам пока» — но заявка на доске и
распорядок (отдают сами, пока ты занят) этого слова не слышат: они читают только эту запись. С ней заявки, ужин и прочие
отдачи кода эту вещь не трогают, а твой собственный `give` идёт, как всегда.
  придержать                         что придержано сейчас и до какого часа
  придержать бревно 'для дома игрока'  придержать всё такое (до трёх часов)
  придержать кремень:1 минут=60      придержать одну штуку на час (остальное отдаётся)
  придержать снять бревно            отпустить (передумал, отдаю — решаешь ты)
Придержанное можно и отдать самому: give — твой приказ, запись остаётся.""")
def h_hold(words, kv):
    import holds
    me = int(handles.me()["id"])
    data = handles.data()
    if not words:
        line = holds.words(data, me)
        return "придержано: %s" % line if line else "ничего не придержано. Сказал «придержу» — запиши: придержать <что> ['зачем']"
    if str(words[0]).lower() in ("снять", "отпустить", "убрать", "release", "off"):
        what = " ".join(str(w) for w in words[1:]).strip()
        if not what:
            raise Fail("что отпустить? придержать снять <что>")
        return "отпущено: %s" % what if holds.release(data, me, what) else "%s и так не было придержано" % what
    n, minutes, parts = 0, kv.get("минут") or kv.get("minutes"), []
    for w in words:
        m = re.fullmatch(r"(?:минут|min|minutes)=(\d+)", str(w))
        if m:
            minutes = int(m.group(1))
        else:
            parts.append(str(w))
    if not parts:
        raise Fail("что придержать? придержать <что>[:<сколько>] ['зачем'] [минут=N]")
    head = parts[0]
    if ":" in head and head.rsplit(":", 1)[1].isdigit():
        head, n = head.rsplit(":", 1)[0], int(head.rsplit(":", 1)[1])
    why = " ".join(parts[1:]).strip(" '\"")
    # «придержать бревно 2 'зачем'» — the number after the word
    if parts[1:] and parts[1].isdigit() and not n:
        n, why = int(parts[1]), " ".join(parts[2:]).strip(" '\"")
    try:
        row = holds.hold(data, me, head, n, why, minutes)
    except ValueError as why_not:
        raise Fail(str(why_not))
    return "придержано: %s%s%s до %s — заявки и распорядок этого не отдадут; передумал — придержать снять %s" % (
        row["what"].lstrip("=~"), (" ×%d" % row["n"]) if row["n"] else " (всё)", (" — " + row["why"]) if row["why"] else "",
        time.strftime("%H:%M", time.localtime(row["until"])), head)


@handle("склады", "[<что> | все | осмотреть [рядом|погреб|<что>] | обновить | разобрать | сложить | журнал]",
        "что ты знаешь о складах своего места; осмотреть — дойти и заглянуть внутрь; разобрать — навести порядок сейчас",
        aliases=("stores", "склад", "сундуки"),
        help="""Что ты знаешь о хранилищах своего места. Кучи, стойки и что у стены — на виду. Что в сундуке, ящике, кувшине,
корзине, бочке, знаешь только с того раза, как сам(а) заглядывал(а) (открыл — взял, положил, осмотрел), и каким оно было
тогда. «В тех, что видел(а), нет» — не значит «нет на складах».
  склады                что где, сводка (она же в начале каждого хода)
  склады глина          где именно лежит глина: сундук, сколько, сколько там свободных мест
  склады все            каждое хранилище места с тем, что в нём лежит
  склады осмотреть [рядом | погреб | сундуки | <что>]
                        тело идёт к хранилищам и заглядывает: сперва где не бывал(а), потом где смотрел(а) давнее всего, до
                        12 за раз; <что> — до первого, где оно нашлось; прервать — stop, увиденное останется в памяти
  склады обновить       пересмотреть, какие хранилища стоят и что на виду (внутрь закрытых так не заглянешь)
  склады разобрать      распорядок наведёт порядок сейчас: каждый вид в свой ящик, мелочь из ящиков в сундуки, стопки сложит
  склады сложить        как сложить неполные стопки (compact)
  склады журнал [что] [N]  что менялось за N часов (24) там, куда ты с тех пор заглядывал(а): кто из жителей брал/клал,
                        что сгнило, что убыло у «кого-то» (имя игрока — только если сам(а) видел(а)); «кто брал» — то же
Свою сумку: `storeall` — разложить по складам (инструменты, еду и рабочий запас оставит), `putaway <код>` — одно,
`compact` — сложить неполные стопки в сумке. Вещи одного вида складываются в одну стопку до 64 (брёвна и верёвка 16,
дрова 32), еда разной свежести тоже (свежесть усредняется). Ящик держит один вид: мелочь кладётся в сундук.
Тело для своих дел (restock, storeall, getfood) склад найдёт само — для них знать, где лежит, не нужно.""")
def h_stores(words, kv):
    import stocks
    me = int(handles.me()["id"])
    data = handles.data()
    w = " ".join(str(x) for x in words).strip()
    import ctl
    st = ctl.read_json(ctl.bot_path("state", me)) or {}
    pos = ((st.get("bot") or {}).get("pos")) or None
    if words and str(words[0]).lower() in ("осмотреть", "заглянуть"):     # (bot.py sends it as the body's order; else by here)
        import macros
        macros.run("lookinto", [str(x) for x in words[1:]])
        return ""
    import storeknow
    if words and str(words[0]).lower() in ("журнал", "кто", "изменения", "что", "log"):
        import worldlog
        return worldlog.answer(data, me, words)
    if w.lower() in ("обновить", "пересмотреть", "refresh", "scan", "сканировать"):
        fresh = stocks.rescan(data)
        head = ("пересмотрено, что стоит и что на виду; что внутри закрытых — узнаешь, заглянув: склады осмотреть" if fresh
                else "мод не ответил за 20 с — вот что знал(а) прежде")
        return head + ". " + stocks.brief(data, me, view=storeknow.view(data, me))
    if w.lower() in ("разобрать", "сортировать", "навести порядок", "порядок", "sort"):
        # 14.10: the routine sorts the stores itself (each kind into its crate, the little out of crates, part stacks laid
        # together); this asks for it now, for an hour.
        path = os.path.join(data, "claudebots", str(me), "brain", "sort-now")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(time.time()))
        return ("распорядок разберёт склад сейчас, по ходке за раз: каждый вид в свой ящик, мелочь из ящиков в сундуки, "
                "неполные стопки сложит; нужен свободный край сумки (2 места) — сначала storeall. Ящиков не хватает — "
                "плотник сколотит новый.")
    if w.lower() in ("сложить", "стопки", "compact"):
        return ("сложить неполные стопки: `compact` — в сумке, `compact x,y,z` — в сундуке, `compact склад` — во всех "
                "хранилищах своего места, где есть что сложить (еда разной свежести тоже складывается: свежесть усредняется)")
    if not w:
        return (stocks.brief(data, me, view=storeknow.view(data, me))
                or "склады: у твоего места хранилищ ты не знаешь — склады обновить")
    if w.lower() in ("все", "всё", "all", "по сундукам"):
        return "\n".join(stocks.catalogue(data, me, near=pos, view=storeknow.view(data, me)))
    return "\n".join(stocks.catalogue(data, me, what=w, near=pos, view=storeknow.view(data, me)))


@handle("запасы", "[что]",
        "что из имущества места ты знаешь и где оно",
        aliases=("инвентарь деревни", "inventory", "supplies-all", "имущество"),
        help="""Запас твоего места (деревни или базы), как его знаешь ты: что на виду и что видел(а), заглянув внутрь, —
сводкой по видам:
  запасы             всё: инструменты, металл, глина и посуда, еда, дерево, стройка, трава, камень — у каждой вещи итог
                     и места («сундук x y z ×сколько», «куча на земле …», «у стены …», «на стойке …», «погреб»)
  запасы кремень     только то, что подходит под слово или код, и сколько у кого в сумке
Склады по сундукам с местом в них — `склады все`; заглянуть в те, где не бывал(а), — `склады осмотреть`.""")
def h_supplies(words, kv):
    import ctl
    import stocks
    import villagestock
    me = int(handles.me()["id"])
    data = handles.data()
    st = ctl.read_json(ctl.bot_path("state", me)) or {}
    pos = ((st.get("bot") or {}).get("pos")) or None
    w = " ".join(str(x) for x in words).strip() or None
    try:
        ctx = _ctx()
    except Exception:      # noqa: BLE001
        ctx = None
    import storeknow
    return "\n".join(villagestock.lines(data, me, w, ctx=ctx, near=pos, view=storeknow.view(data, me)))
