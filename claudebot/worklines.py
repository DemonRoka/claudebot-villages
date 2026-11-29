"""Lines of work — the routine's old playbooks, open to every resident (28.11, no roles).

The owner, 28.11: «Роли мы сейчас удаляем полностью, роль должна быть условной и ролеплейной, а не ограничителем
функционала» (and 17.11: «ролей нет»). The routine still knows a few long chains of work — the household (garden, pens,
cooking, food stores), building, the forest, crafts (tools, clay and firing, the forge) and the deep (mine, ore). They are
skills anyone may work at, no hats: nothing here limits what a resident may do, see or be offered.

Which line a resident works at now (line_of), in this order:
1. its own choice — the occupation «работа <линия>» it is on (occupation.py; a soul, or anyone the occupation runs for);
2. what it likes — the words of its calling («кем себя считает», village.calling: free text the resident or the admin
   writes, roleplay) name a line: «лесоруб, люблю лес» → the forest. It only says what the resident likes to do: the
   autopilot works at that while nobody chose anything else;
3. none — the resident lives by its needs, the village's common board and the work layer (commonboard.py, worklayer.py),
   as every resident without a calling always did.

Other residents ask «who works at the forest now» (who) to know whom to ask first — never whom to refuse.
"""
import os
import re

import jsonio

ORDER = "SCWMN"
LINES = {
    "S": dict(word="хозяйство", what="огород и загоны, готовка и общий ужин, запасы еды и общий склад",
              like=("хозя", "двор", "огород", "грядк", "ферм", "повар", "кухн", "готов", "стряп", "собират", "пастух",
                    "скот", "сад")),
    "C": dict(word="стройка", what="хижины и заказы построек, обстановка домов, дороги",
              like=("плотни", "строит", "стройк", "зодч", "дом", "хижин", "столяр")),
    "W": dict(word="лес", what="рубка, дрова и брёвна, посадки на вырубках",
              like=("лесоруб", "лесник", "рубк", "дровосек", "лес")),
    "M": dict(word="ремесло", what="инструменты, глина и обжиг, кузня",
              like=("мастер", "ремесл", "гончар", "кузн", "инструмент", "глин")),
    "N": dict(word="недра", what="шахта, руда и камень",
              like=("шахт", "горняк", "рудокоп", "руд", "недр", "камен")),
}
# Words a line in the chat is about: the resident working at that line answers a line without a name first (brains).
TOPIC = {"C": ("строит", "стройк", "строй", "дом", "хижин", "склад", "амбар", "брев", "брёв", "плотник", "крыш", "двер",
               "дорог", "дорож"),
         "W": ("дерев", "руб", "дров", "лес"),
         "S": ("еда", "еду", "еды", "голод", "репа", "репу", "огород", "грядк", "корм", "ягод", "костёр", "костер",
               "хозяй", "трав", "корзин", "сено", "готов"),
         "M": ("глин", "печ", "обжиг", "кувшин", "сосуд", "кремн", "инструмент", "топор", "нож", "мастер", "мед", "кузн"),
         "N": ("руд", "шахт", "камн", "камен", "кирк")}
ALIASES = {"хозяйство": "S", "хозяйка": "S", "хозяин": "S", "двор": "S", "огород": "S", "еда": "S", "кухня": "S",
           "стройка": "C", "плотник": "C", "строитель": "C", "дома": "C",
           "лес": "W", "лесоруб": "W", "рубка": "W", "брёвна": "W", "бревна": "W",
           "ремесло": "M", "мастер": "M", "гончар": "M", "кузнец": "M", "кузня": "M", "инструменты": "M",
           "недра": "N", "шахта": "N", "шахтёр": "N", "шахтер": "N", "руда": "N"}
WORK_KEYS = ("работа", "роль")      # the occupation of a line (its old name «роль» is still read)


def parse(word):
    """The line a word names («лес», «кузнец», «M»), or None."""
    w = str(word or "").strip().lower()
    if w.upper() in LINES:
        return w.upper()
    return ALIASES.get(w) or next((k for k, e in LINES.items() if w == e["word"]), None)


def word(line):
    return (LINES.get(line) or {}).get("word", "")


def menu():
    """The lines in words, for a list of what one may work at: «хозяйство (огород …), стройка (…), …»."""
    return ", ".join("%s (%s)" % (LINES[k]["word"], LINES[k]["what"]) for k in ORDER)


def liked(text):
    """The line the words of a calling like most, or None: «лесоруб: деревне нужны брёвна» → «W»."""
    words = re.findall(r"[а-яё]+", str(text or "").lower().replace("ё", "е"))
    if not words:
        return None
    best, score = None, 0
    for k in ORDER:
        stems = [s.replace("ё", "е") for s in LINES[k]["like"]]
        # the first words weigh more («кузнец, но и огород люблю» — the forge)
        n = sum((3 if i < 2 else 1) for i, w in enumerate(words) if any(w.startswith(s) for s in stems))
        if n > score:
            best, score = k, n
    return best


def chosen(data, bid):
    """The line of the occupation «работа <линия>» the resident is on now, or None."""
    if data is None or bid is None:
        return None
    try:
        # (the occupation's file as occupation.load reads it: brain/occupation.json; running — occupation.running)
        occ = jsonio.read(os.path.join(data, "claudebots", str(int(bid)), "brain", "occupation.json"), {}, kind=dict)
        if occ and occ.get("status") == "running" and occ.get("what") in WORK_KEYS:
            return parse(occ.get("arg")) or (occ.get("detail") or {}).get("line")
    except Exception:      # noqa: BLE001 — an unreadable occupation: none chosen
        pass
    return None


def line_of(data, bid, member=None, board=None):
    """The line resident bid works at now: its choice, else what its calling likes, else None (module doc)."""
    got = chosen(data, bid)
    if got:
        return got
    if member is None:
        if board is None:
            import village
            board = village.load(data) if data is not None else {}
        member = ((board or {}).get("members") or {}).get(str(bid)) or {}
    import village
    return liked(village.calling(member))


def ctx_line(ctx, bid=None):
    """The line resident bid (default: ctx's own) works at, through a routine's Ctx (its kind(), cached) or anything with
    members and data — a look of the handles, a test's stand-in."""
    bid = int(bid if bid is not None else getattr(ctx, "id"))
    kind = getattr(ctx, "kind", None)
    if callable(kind):
        return kind(bid)
    members = getattr(ctx, "members", None) or {}
    return line_of(getattr(ctx, "data", None), bid, member=members.get(str(bid)) or {})


def who(members, line, data=None, ids=None):
    """The residents (ids) working at line now, among members (a board's members) — whom to ask first."""
    out = []
    for k, m in (members or {}).items():
        if not str(k).isdigit() or (ids is not None and int(k) not in ids):
            continue
        if line_of(data, int(k), member=m or {}) == line:
            out.append(int(k))
    return sorted(out)


def about(text, line):
    """Is a line of the chat about this line of work (TOPIC words)?"""
    t = str(text or "").lower()
    return bool(line) and any(w in t for w in TOPIC.get(line, ()))
