"""Russian names of the game's things for the panel (28.11.2026, docs/panel-ux-review-2026-11-28.md № 2: «никаких
английских кодов на экране»): `flint ×2` → «кремень ×2», `clay-` → «глина», `log-placed-oak` → «бревно дуба».

The names are the game's own, from its Russian lang (game/lang/ru.json, the same table scene.py reads for the residents'
scenes): the item tips of the panel are written by the game in that language too (PanelItems.cs). The panel asks
GET /api/itemnames?codes=a,b,c and keeps the answers; a code the game does not name comes back as null, and the panel
then shows it as it is.

Order for one code:
  1. the game's name of that exact code (item-, block-, creature, or a lang pattern with *);
  2. a code without its last parts the game would add (`log-placed-oak` → the name every `log-placed-oak-*` shares);
  3. a code that ends with «-» or has «*» (a family: `clay-`, `log-placed-`) → the word all its members share, in plural
     where the panel says so («брёвна»);
  4. our own short words for codes the game does not name (food, basket, hut…) and scene.OWN_WORDS;
  5. the same code with its last part cut off, once or twice (`trunk-east` → «большой сундук»).
A plain word without «-» counts only on step 1 or 4, so English words in a sentence are never taken for things.
"""
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
if CODE not in sys.path:
    sys.path.insert(0, CODE)

import scene  # noqa: E402

# Words for codes the game does not name (the residents' own short codes and kinds of buildings)
PANEL_WORDS = {
    "food": "еда", "basket": "корзина", "hut": "изба", "house": "дом", "storehouse": "склад", "store": "склад",
    "cellar": "погреб", "shed": "навес", "barn": "амбар", "smithy": "кузня", "workshop": "мастерская",
    "kiln": "печь для обжига", "pitkiln": "ямная печь", "bloom": "крица", "meat": "мясо", "fish": "рыба",
    "roots": "корни", "seeds": "семена", "clay": "глина", "log": "бревно", "logs": "брёвна", "plank": "доска",
    "planks": "доски", "soil": "земля", "stone": "камень", "stones": "камни", "rock": "камень", "ore": "руда",
    "metal": "металл", "ingot": "слиток", "tool": "инструмент", "tools": "инструменты", "weapon": "оружие",
    "spear": "копьё", "rot": "гниль", "vegetable": "овощи", "fruit": "фрукты", "grain": "зерно", "flour": "мука",
    "bread": "хлеб", "berries": "ягоды", "mushroom": "грибы", "cattail": "рогоз", "reeds": "тростник",
    "torch": "факел", "firewood": "дрова", "charcoal": "древесный уголь", "coal": "уголь", "hay": "сено",
    "straw": "солома", "thatch": "солома", "fat": "жир", "hide": "шкура", "leather": "кожа", "bone": "кость",
    "rope": "верёвка", "cloth": "ткань", "linen": "лён", "flax": "лён", "nails": "гвозди", "wood": "древесина",
    "fence": "забор", "door": "дверь", "bed": "кровать", "chest": "сундук", "crate": "ящик", "vessel": "сосуд",
    "bowl": "миска", "pot": "горшок", "crock": "крынка", "bucket": "ведро", "pickaxe": "кирка", "axe": "топор",
    "shovel": "лопата", "knife": "нож", "hammer": "молоток", "saw": "пила", "hoe": "мотыга", "scythe": "коса",
    "chisel": "зубило", "prospectingpick": "геологический молоток", "anvil": "наковальня", "forge": "горн",
    "firepit": "кострище", "oven": "печь", "quern": "жернова", "sticks": "палки", "rawclay": "глина",
    "sapling": "саженец", "saplings": "саженцы", "woodshed": "дровяник", "pen": "загон",
}
# A family of things in plural: «clay-» ×25 is clay, «log-placed-» are logs
PLURAL = {"бревно": "брёвна", "доска": "доски", "камень": "камни", "палка": "палки", "слиток": "слитки",
          "кирпич": "кирпичи", "горшок": "горшки", "миска": "миски", "семя": "семена", "черепица": "черепица",
          "плита": "плиты", "ступени": "ступени", "окно": "окна", "дверь": "двери", "ящик": "ящики",
          "корень": "корни", "гриб": "грибы", "ягода": "ягоды", "кусок": "куски", "руда": "руда", "самородок": "самородки",
          "стебель": "стебли", "кость": "кости", "шкура": "шкуры", "плод": "плоды", "сундук": "сундуки",
          "кирка": "кирки", "топор": "топоры", "нож": "ножи", "лопата": "лопаты", "забор": "забор", "ведро": "вёдра"}
# Words that tell a kind, not the thing: never the common word of a family
NOT_NOUNS = {"из", "на", "в", "с", "и", "для", "без", "под", "над", "по", "к", "от", "до", "(низ)", "(верх)", "(середина)"}
CODE_RE = re.compile(r"^[a-z][a-z0-9_]*(?:-[a-z0-9_*]*)*$")

_CACHE = {}


def _clean(code):
    c = str(code or "").split(":")[-1].strip().lower()
    c = re.sub(r"\s*[x×]\s*\d+$", "", c)
    return c


def _exact(c):
    """The game's name of exactly this code (step 1), else None."""
    v = scene._from_lang(c, None)
    return scene._low(v.strip()) if v else None


def _members(prefix):
    """Names of every code of the game that starts with prefix (its lang keys, patterns too)."""
    exact, pats = scene._lang()
    heads = ("item-" + prefix, "block-" + prefix, "block-normal-" + prefix)
    out = [v for k, v in exact.items() if k.startswith(heads)]
    out += [v for _, head, k, v in pats if head.startswith(heads)]
    return out


def _common(names):
    """The word every (or nearly every) name shares, «глина» of «синяя глина», «красная глина», «огнеупорная глина»."""
    if not names:
        return None
    words = Counter()
    for n in names:
        seen = set()
        for w in re.findall(r"[а-яёА-ЯЁ()-]+", n.lower()):
            if w not in NOT_NOUNS and len(w) > 2 and w not in seen:
                seen.add(w)
                words[w] += 1
    if not words:
        return None
    w, k = words.most_common(1)[0]
    return w if k >= max(1, 0.6 * len(names)) else None


def _family(prefix, plural):
    names = _members(prefix)
    if len(set(names)) == 1:
        return scene._low(names[0].strip())
    w = _common(names)
    if not w:
        return None
    return PLURAL.get(w, w) if plural else w


def _own(c):
    if c in PANEL_WORDS:
        return PANEL_WORDS[c]
    return next((w for pat, w in scene.OWN_WORDS if re.search(pat, c)), None)


def name(code):
    """The Russian name of a thing by its code, or None when the game does not name it."""
    c = _clean(code)
    if c in _CACHE:
        return _CACHE[c]
    out = None
    if c and CODE_RE.match(c) and len(c) <= 80:
        wild = c.endswith("-") or "*" in c
        base = c.split("*")[0].rstrip("-")
        plain = "-" not in base and not wild          # a single word: the game's exact name or ours, nothing guessed
        if not wild:
            out = _exact(c)
        if not out and not plain:
            out = _family(base + "-", plural=wild)
        if not out:
            out = _own(base)
        if not out and not plain:
            parts = base.split("-")
            for cut in (1, 2):
                if len(parts) - cut < 1:
                    break
                head = "-".join(parts[:-cut])
                out = _exact(head) or _own(head) or (_family(head + "-", plural=wild) if len(parts) - cut > 1 else None)
                if out:
                    break
    _CACHE[c] = out
    return out


def names(codes):
    """{code: name or None} for up to 400 codes."""
    return {str(c): name(c) for c in list(codes)[:400]}
