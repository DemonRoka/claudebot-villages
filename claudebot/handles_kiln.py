"""Зона обжига деревни — место для ямных печей (kilnsite.py; 15.11 «Проба» Зарево: староста сказал «здесь печная», а житель
«новых ям не вижу… где твоя печная зона?»). Зона — как раскопка, склад, постройка: на карте, в «Мир → Зоны», в журнале деревни."""
import re

import handles
import kilnsite
from handles import handle, me, Fail

_SIZE = re.compile(r"^(\d{1,2})\s*[xх×*]\s*(\d{1,2})$", re.I)
_XZ = re.compile(r"^(-?\d+)\s*[,;]\s*(-?\d+)$")


def _ctx():
    import woodpile
    return woodpile._ctx()


def _size(words):
    """(w, d) из слов «11x9» / «11» (квадрат) | None; ValueError — размер не годится."""
    for w in words:
        s = str(w)
        m = _SIZE.match(s)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
        elif s.isdigit():
            a = b = int(s)
        else:
            continue
        if not (5 <= a <= 31 and 5 <= b <= 31):
            raise Fail("размер площадки от 5×5 до 31×31 (обычно 11×11 — девять ям; 7×7 — четыре)")
        return a, b
    return None


@handle("печи", "[здесь [WxD] | x,z [WxD] | рядом | убрать ID]",
        "зона обжига деревни: где ямные печи; отметить место для них (на карте, в «Мир → Зоны»)",
        who="village", aliases=("печная", "печь-зона"),
        help="""Зона обжига — место деревни для ямных печей, зона такого же рода, как постройка, склад, раскопка: видна на карте и в
«Мир → Зоны» своим цветом, записана в журнал деревни. `kiln` копает ямы только в ней: сеткой через 4 клетки, не у двери,
дорожки, склада, огорода, площади.
  печи                    где зоны обжига деревни, сколько ям свободно
  печи здесь [11x9]       отметить зону там, где ты стоишь (центр площадки; по умолчанию 11×11, потом 9×9 и 7×7)
  печи 48741,60726 [9x9]  то же в названном месте (центр x,z) — например в том, что код предложил в ответе
  печи рядом              где ближайшее подходящее место (ничего не заносит)
  печи убрать ID          снять зону (ID из `печи`)
Код осматривает место по снимкам мира: не на закрытой зоне (дверь, дорожка, склад, площадь), ровно (перепад до 1), не в воде, в трёх
клетках от ям нет дерева, брёвен, грядок, кустов. Не годится — скажет почему и где рядом можно (там же `печи x,z`); неровно —
`выровнять …` (help выравнивание). Староста может назвать место сам: встать и сказать «здесь печная» — занесёт ближайший житель.
Ни одной зоны нет, а печь нужна, — `kiln` найдёт место сам (`site` у склада) и занесёт зоной.""")
def kiln_zone(words, kv):
    ctx = _ctx()
    if ctx.vid is None:
        raise Fail("зона обжига — место деревни, а ты не в деревне")
    act = str(words[0]) if words else ""
    if not words:
        return kilnsite.describe(ctx)
    if act in ("убрать", "снять", "retire"):
        if len(words) < 2:
            raise Fail("печи убрать <ID зоны> — ID в `печи`")
        try:
            return kilnsite.retire(ctx, str(words[1]))
        except ValueError as ex:
            raise Fail(str(ex))
    try:
        size = _size(words[1:] if act in ("здесь", "рядом") or _XZ.match(act) else words)
    except Fail:
        raise
    pos = ctx.pos()
    if act == "здесь" or (not _XZ.match(act) and act != "рядом"):
        if not pos:
            raise Fail("не знаю, где ты стоишь — попробуй `печи x,z`")
        x, z, y = int(pos[0]), int(pos[-1]), int(pos[1]) if len(pos) >= 3 else None
    elif act == "рядом":
        if not pos:
            raise Fail("не знаю, где ты стоишь")
        x, z, y = int(pos[0]), int(pos[-1]), int(pos[1]) if len(pos) >= 3 else None
        alt = kilnsite.nearest_good(ctx, x, z, (size,) if size else kilnsite.ELDER_SIZES, y)
        if not alt:
            return "в %d м вокруг подходящего места не нашлось (по снимкам мира)" % kilnsite.SEARCH_R
        ax, az = alt[0] + alt[2] // 2, alt[1] + alt[3] // 2
        return "ближайшее подходящее место — около %d %d (%dx%d, пол %s); отметить: `печи %d,%d`" % (
            ax, az, alt[2], alt[3], alt[4] if alt[4] is not None else "?", ax, az)
    else:
        m = _XZ.match(act)
        x, z = int(m.group(1)), int(m.group(2))
        y = None
        if pos and abs(pos[0] - x) < 6 and abs(pos[-1] - z) < 6 and len(pos) >= 3:
            y = int(pos[1])
    zone, words_ = kilnsite.designate(ctx, x, z, y=y, size=size, by=me().get("name"), how="agent")
    if zone is None:
        raise Fail(words_)
    return words_[:1].upper() + words_[1:]
