"""Ядовитые грибы — по файлам игры (assets/survival/blocktypes/plant/mushroom.json и mushroom-side.json, nutritionPropsByType
health < 0; в блюде — nutritionPropsWhenInMeal.healthByType). Съеденные, отнимают здоровье: трупный колокольчик −40,
бледная поганка −50, конусовидная шляпка −20 … (07.11 «Железный Брод» №41: трупные колокольчики падали с рубленых сосен,
лежали в погребе и «еда из погреба» брала их как еду). Мод сам их не ест (Hunger.cs FoodValue: health < 0 — не еда) и
не собирает (Forage.cs EdibleMushroom); здесь — для Python: что считать едой, что класть в котелок, что в погреб.

Шаблоны еды пишут `mushroom-(?!(?:…)\b)` — список ниже, один на всё (test_poison.py сверяет каждый такой шаблон с ним).
Психоделические (libertycap, goldcap, wavycap, bluemeanie) здоровья не отнимают — едой остаются.
"""
import re

MUSHROOMS = ("flyagaric", "earthball", "deathcap", "elfinsaddle", "jackolantern", "devilbolete", "bitterbolete",
             "devilstooth", "golddropmilkcap", "laughingjim", "foolsconecap", "sickener", "funeralbell", "pinkbonnet")
NOT = r"(?!(?:%s)\b)" % "|".join(MUSHROOMS)
RX = re.compile(r"^mushroom-(?:%s)\b" % "|".join(MUSHROOMS))


def poisonous(code):
    """A mushroom the game makes harmful to eat."""
    return bool(RX.match(str(code or "")))
