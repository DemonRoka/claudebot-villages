"""The woods of the game's trees by code and by Russian word (layer 1 «foundation»: the village board and the scene use
them; handles_forest keeps the same names, imported from here)."""


def _w(word):
    """A word as matched: lower case, ё as е, without quotes and punctuation round it."""
    return str(word).strip().strip("'\"«».,;:!?()").lower().replace("ё", "е")


# The woods of the game's trees (sapling-<wood>-free, log-placed-<wood>-ud, plank-<wood>): code, Russian, word stems.
WOODS = (
    ("pine", "сосна", ("сосн", "сосен", "pine")),
    ("birch", "берёза", ("берез", "birch")),
    ("oak", "дуб", ("дуб", "oak")),
    ("maple", "клён", ("клен", "maple")),
    ("larch", "лиственница", ("листвен", "larch")),
    ("acacia", "акация", ("акац", "acacia")),
    ("redwood", "секвойя", ("секво", "redwood")),
    ("walnut", "орех", ("орех", "орешн", "walnut")),
    ("kapok", "капок", ("капок", "kapok")),
    ("ebony", "эбен", ("эбен", "ebony")),
    ("purpleheart", "амарант", ("пурпур", "амарант", "purpleheart")),
    ("baldcypress", "кипарис", ("кипарис", "baldcypress")),
    ("crimsonkingmaple", "багряный клён", ("багрян", "crimsonkingmaple")),
)
WOOD_CODES = {c for c, _, _ in WOODS}


def wood_of(word):
    w = _w(word)
    for code, _, stems in WOODS:
        if w == code or w.startswith(stems):
            return code
    return None


def wood_ru(code):
    return next((ru for c, ru, _ in WOODS if c == code), code)
