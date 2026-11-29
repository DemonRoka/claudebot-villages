"""Random generation of a new resident (17.10.2026: «когда я нажимаю кнопку рандом, из списка
выбираются случайные черты, случайная предыстория и внешность; рандомить могу до момента, пока не утвержу персонажа»).

roll(female, keep) -> {"name", "female", "age", "traits": [..], "childhood": {...}, "adulthood": {...},
                       "aptitudes": {"good", "bad"}, "calling", "persona", and the words the panel shows}
calling — «кем себя считает»: words of who the resident takes itself to be, from its adult story («лесоруб»), for the
panel's field of the same name (roleplay; no roles since 28.11 — it limits nothing).
keep: parts to keep as they are ({"name": "…", "traits": [...], "childhood": {"i": n}, "aptitudes": {...}, ...}) — the
panel's locks.

Since 20.10 the traits, the stories and the aptitudes are the character's catalog (traits.json, traits.py: «каждый непись
имеет ряд черт, вплоть до всяких негативных» — dark ones come too); the panel writes them to claudebots/N/traits.json on
creation, and the persona text (bots.json) is their short summary for the resident's agent.
"""
import json
import random

import traits

NAMES_M = ["Ратибор", "Всеволод", "Ярополк", "Мирослав", "Светозар", "Богдан", "Данила", "Остап", "Федот", "Лука", "Еремей",
           "Савва", "Прохор", "Гостомысл", "Вышата", "Добромир", "Лютобор", "Тимофей", "Никита", "Захар", "Яким", "Илья",
           "Святополк", "Борислав", "Любомир", "Велимир", "Ждан", "Путята", "Твердислав", "Будимир"]
NAMES_F = ["Милава", "Любава", "Велена", "Забава", "Ярослава", "Василиса", "Дарина", "Беляна", "Голуба", "Злата", "Купава",
           "Лада", "Млада", "Неждана", "Отрада", "Радмила", "Снежана", "Услада", "Чеслава", "Агафья", "Пелагея", "Марфа",
           "Ульяна", "Евдокия", "Аксинья", "Феврония", "Олеся", "Росава", "Богумила", "Веста"]


def stories(kind):
    return traits.catalog()[kind]


CHILDHOOD = stories("childhood")        # the old names (the panel's lock keeps a story by its place i in these)
ADULTHOOD = stories("adulthood")


sexed = traits.sexed


def story(items, i, female):
    """A backstory as the panel shows it: its title and text in the resident's sex; i — its place in the list (the lock
    keeps it by i, so a kept story follows a change of sex)."""
    item = items[i % len(items)]
    return dict(item, i=i % len(items), title=sexed(item["title"], female), text=sexed(item["text"], female),
                apt=list(item.get("apt") or []))


def kept_story(items, k, female):
    if isinstance(k, dict) and isinstance(k.get("i"), int):
        return story(items, k["i"], female)
    return k or None


def word(t, female):
    return traits.word(t, female)


def years(n):
    if n % 10 == 1 and n % 100 != 11:
        return "год"
    return "года" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "лет"


def short_desc(t, female):
    """What the neighbours notice, without the trait's own word in front («вспыльчив: слово поперёк…» → «слово
    поперёк…»): the brackets of the persona text."""
    x = traits.get(t)
    if not x:
        return ""
    o = sexed(x["others"], female)
    head, sep, tail = o.partition(": ")
    w, h = word(t, female).lower(), head.lower()
    k = min(5, len(w), len(h))
    if sep and h[:k] == w[:k]:
        return tail
    return o


def persona_text(r):
    """The resident's agent reads this (bots.json persona): its age, its past, its traits — dark ones too —, its hands."""
    f = r["female"]
    tr = ", ".join("%s (%s)" % (word(t, f), short_desc(t, f)) for t in r["traits"])
    apt = r.get("aptitudes") or {}
    hands = []
    if apt.get("good"):
        hands.append("Руки лежат к " + traits._and([traits.apt_dat(a) for a in apt["good"]]))
    if apt.get("bad"):
        hands.append("не лежат к " + traits._and([traits.apt_dat(a) for a in apt["bad"]]))
    hands_text = (" " + traits._cap("; ".join(hands)) + ".") if hands else ""
    return ("%s, %d %s. В детстве — %s: %s. Потом — %s: %s. Черты: %s.%s Говорит и действует по своему характеру, "
            "и хорошему, и дурному; живёт как обычный поселенец своего времени." % (
                r["name"], r["age"], years(r["age"]), r["childhood"]["title"], r["childhood"]["text"],
                r["adulthood"]["title"], r["adulthood"]["text"], tr, hands_text))


def roll(female=None, keep=None, seed=None):
    rng = random.Random(seed)
    keep = keep or {}
    if female is None:
        female = rng.random() < 0.5
    female = bool(female) if not isinstance(female, str) else female.lower() in ("1", "true", "f", "да")
    r = {"female": female}
    r["name"] = keep.get("name") or rng.choice(NAMES_F if female else NAMES_M)
    r["age"] = int(keep.get("age") or rng.randint(18, 62))
    r["traits"] = traits.roll(rng, female, n=len(keep["traits"]) if keep.get("traits") else None,
                              keep=keep.get("traits"))
    r["childhood"] = kept_story(CHILDHOOD, keep.get("childhood"), female) or story(CHILDHOOD, rng.randrange(len(CHILDHOOD)), female)
    r["adulthood"] = kept_story(ADULTHOOD, keep.get("adulthood"), female) or story(ADULTHOOD, rng.randrange(len(ADULTHOOD)), female)
    r["calling"] = keep.get("calling") or r["adulthood"].get("title") or ""
    r["aptitudes"] = traits.roll_aptitudes(rng, list(r["childhood"].get("apt") or []) + list(r["adulthood"].get("apt") or []),
                                           keep=keep.get("aptitudes"))
    defs = {t: traits.get(t) for t in r["traits"]}
    r["traitInfo"] = {t: sexed(d["me"], female) for t, d in defs.items()}
    r["traitWords"] = [word(t, female) for t in r["traits"]]
    r["traitTone"] = {t: d["tone"] for t, d in defs.items()}
    r["traitHidden"] = [t for t, d in defs.items() if d.get("hidden")]
    r["aptWords"] = {k: [traits.catalog()["aptById"][a]["id"] for a in r["aptitudes"][k]] for k in ("good", "bad")}
    r["aptInfo"] = {a["id"]: a["what"] for a in traits.catalog()["aptitudes"]}
    r["body"] = traits.body(r["traits"])
    r["persona"] = persona_text(r)
    return r


def character(r, name=None):
    """The record for claudebots/N/traits.json of a rolled resident (the panel saves it on creation)."""
    return traits.from_roll(r, name=name)


if __name__ == "__main__":
    print(json.dumps(roll(), ensure_ascii=False, indent=1))
