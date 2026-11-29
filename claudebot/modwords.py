"""Russian wording for the English messages of the mod and of ctl.py (audit 2026-11-22, task A6).

The game mod (claudebot/src/*.cs) answers an order and reports events in English, and ctl.py wraps them in English
headers («[chat (not to bot)]», «[bot says aloud, heard by …]»). That text reaches the resident's small model raw,
mixed with block codes and coordinates, and the model handles it worse than plain Russian (coordinates and codes leak
into its speech).

translate(text) turns the ~110 most frequent phrases (ranked from the real action outputs and turn triggers of the
Proba server, Nov 2026) into short Russian. It is meant to be applied ONLY at the point where text is shown to the
model: the order result printed to stdout by bot.py/ctl.py, and the event lines put into the turn prompt (brains.py
«Что случилось», turnfacts.py «Не вышло за последние 15 мин»). The logs (events.jsonl, actions.jsonl, log.jsonl) stay
RAW: other code parses them (Stuck.cs-style reason sniffing, effects.py, problems.py, ...), so translate AFTER the
line is written, never before.

Rules of the layer:
- RULES is an ordered list of (compiled regex, template). A template is a Russian string with {named} groups, or a
  function taking the match and returning the string. Groups named dist* are rounded to whole metres.
- Item codes, names and order syntax (goto path=, say to=near, take pos=...) are kept as they are; item-code
  translation is out of scope. Coordinates are dropped unless they are the only useful content.
- translate never raises (returns the original on any error), leaves text with no match unchanged and is idempotent
  (no output of a rule matches a rule).
"""
import re

COORD = r"-?\d+(?:\.\d+)?[ ,]+-?\d+(?:\.\d+)?[ ,]+-?\d+(?:\.\d+)?"
NAME = r"[^\s:;,()\[\]|«»]+"
CODE = r"[A-Za-z][\w*=-]*"
NUM = r"-?\d+(?:[.,]\d+)?"

RULES = []
MAX_LEN = 6000     # longer texts are returned as they are (a pattern run over a huge word run is quadratic)


def _add(pattern, template, flags=0):
    RULES.append((re.compile(pattern, flags), template))


# ---------------------------------------------------------------------------------------------------------- the tail
# «next: …» advice of Recovery.cs (RecoveryAdvice), one per failure reason
_add(r";?\s*next: inspect the result and remaining work before issuing another order",
     "; дальше: посмотри итог и что осталось, прежде чем отдавать новый приказ")
_add(r";?\s*next: check inventory and obtain the missing item/tool before resuming remaining work",
     "; дальше: проверь сумку и добудь недостающую вещь или инструмент")
_add(r";?\s*next: inspect the failed passage or record another route; do not repeat this order unchanged",
     "; дальше: осмотри место, где не прошёл, или задай другой маршрут; тот же приказ не повторяй")
_add(r";?\s*next: wait for the occupied resource, then reassess the remaining work",
     "; дальше: подожди, пока место освободится, и заново оцени остаток работы")
_add(r";?\s*next: check access, obstruction and free storage; resume only after the cause changes",
     "; дальше: проверь доступ, преграду и место на складе; продолжай, только когда причина изменится")
_add(r";?\s*next: wait for the area to load, then reassess from the current position",
     "; дальше: подожди, пока прогрузится местность, и оцени заново с того места, где стоишь")
_add(r";?\s*next: leave the dangerous task suspended and choose a safe approach",
     "; дальше: опасное дело оставь и выбери безопасный подход")

# ------------------------------------------------------------------------------------------------- walking and coming
_add(r"(?P<who>" + NAME + r") keeps walking away \((?P<dist>[\d.]+) m\): not caught up; follow them \(follow [^)]*\) and hand it over "
     r"when they stop, or try again later",
     "{who} всё время отходит ({dist} м): не догнал. Не проси стоять — иди следом (`follow {who}`) и отдай, когда остановится, "
     "или попробуй позже")
_add(r"(?P<who>" + NAME + r") keeps walking away \((?P<dist>[\d.]+) m\): ask them to stand still",
     "{who} всё время отходит ({dist} м): не догнал. Не проси стоять — иди следом (`follow {who}`) и отдай, когда остановится, "
     "или попробуй позже")
_add(r"did not get to (?P<who>[^:]+?): (?P<dist>[\d.]+) m from them now, at " + COORD
     + r" \((?:the walk ended there|\d+ walks after them)\)",
     "не дошёл до {who}: осталось {dist} м")
_add(r"; no nearer than the walk before", "; ближе подойти не вышло")
_add(r"; they keep moving", "; они идут дальше")
_add(r"no path to " + COORD + r" \(walls or a drop in between:[^)]*\)",
     "пути туда нет (стены или обрыв: задай маршрут точками goto path=[[x,y,z],...] или пусть кто-то проведёт)")
_add(r"no path to " + COORD + r" from " + COORD + r" past the door at " + COORD, "пути нет: не пройти через дверь")
_add(r"no path to " + COORD + r" from " + COORD + r" past the snow", "пути нет: не пройти через снег")
_add(r"no path to " + COORD + r" from " + COORD + r" out of the water", "пути нет: не выбраться из воды")
_add(r"no path to " + COORD + r" from " + COORD + r" out of the hole", "пути нет: не выбраться из ямы")
_add(r"no path to " + COORD + r" from " + COORD + r" \(a route of points[^)]*\)",
     "пути туда нет (задай маршрут точками goto path=[[x,y,z],...] или пусть кто-то проведёт)")
_add(r"no path to " + COORD + r" on foot;", "пешком туда не дойти;")
_add(r"no path to (?P<who>[^\W\d]" + NAME + r") \((?P<dist>[\d.]+) m away, standing about\)",
     "не нашёл пути к {who} ({dist} м)")
_add(r"no path to " + COORD, "пути туда нет")
_add(r"stuck on the way to " + COORD + r", (?P<dist>[\d.]+) m left", "застрял по дороге, осталось {dist} м")
_add(r"the way I found failed at " + COORD + r": ", "найденный путь не прошёл: ")
_add(r"could not get through the (?P<door>[\w-]+) at " + COORD, "не смог пройти через {door}")
_add(r"could not get to see the (?P<what>[\w-]+) at " + COORD, "не смог дойти, чтобы осмотреть {what}")
_add(r"arrived at " + COORD + r" \(next to " + COORD + r", where one cannot stand\)",
     "дошёл до места рядом (на самой точке стоять нельзя)")
_add(r"arrived at " + COORD + r" by (?P<n>\d+) points", "дошёл по {n} точкам")
_add(r"arrived at " + COORD + r" by known routes; (?P<w>\d+) verified legs, (?P<f>\d+) replans",
     "дошёл по знакомым маршрутам; проверенных участков {w}, пересчётов пути {f}")
_add(r"arrived at " + COORD, "дошёл")
_add(r"\bnext to (?P<who>[^\W\d][^\s;,|()\[\]]*)", "рядом с {who}")
_add(r"followed (?P<who>" + NAME + r") for (?P<m>[\d.]+) min, now (?P<dist>[\d.]+) m off",
     "шёл за {who} {m} мин, сейчас в {dist} м")
_add(r"no such player or bot in the world: \(none given\)", "нет такого игрока или жителя в мире: (имя не указано)")
_add(r"no such player or bot in the world:", "нет такого игрока или жителя в мире:")
_add(r"the bot is not in the world \(spawn it, or its chunk is not loaded\)",
     "тебя нет в мире (не появился или кусок мира не загружен)")
_add(r"no ladder within (?P<dist>\d+) m to climb up", "лестницы для подъёма в {dist} м нет")

# the unstuck order
_add(r"walked out (?P<dist>[\d.]+) m on the way to my spawn point " + COORD + r"(?: \([^)]*\))?, now at " + COORD
     + r": the way there is open", "прошёл {dist} м к своей точке возрождения; отсюда путь туда открыт")
_add(r"stepped out to " + COORD + r" \((?P<dist>[\d.]+) m\): from there the way to my spawn point " + COORD
     + r" is open", "отошёл на {dist} м: отсюда путь к точке возрождения открыт")
_add(r"dug a stair out, (?P<n>\d+) steps \((?P<b>\d+) blocks\), now at " + COORD
     + r": from there the way to my spawn point " + COORD + r" is open",
     "вырубил выход лестницей, {n} ступеней ({b} блоков); отсюда путь к точке возрождения открыт")
_add(r"got out by steps towards my spawn point " + COORD + r", now at " + COORD + r": from there the way is open",
     "выбрался ступенями к точке возрождения; отсюда путь открыт")
_add(r"no way out on foot within (?P<r>\d+) m of " + COORD + r" to [^:]*?: walls or a drop all round, or a way too "
     r"long for my search", "пешком выхода в {r} м не нашёл: вокруг стены или обрыв, либо путь слишком длинный")
_add(r"unstuck tp=true moves me to my spawn poi\w*", "unstuck tp=true переносит к точке возрождения")

# -------------------------------------------------------------------------------------------- order bookkeeping words
_add(r"replaced by order a\d+", "заменён новым приказом")
_add(r"stopped by order a\d+", "остановлен новым приказом")
_add(r"interrupted: the server restarted while I was at it \(give it again if it is still wanted\)",
     "прервано: сервер перезапустился (отдай приказ снова, если дело ещё нужно)")
_add(r"interrupted: the server restarted before I began it \(give it again if it is still wanted\)",
     "не начато: сервер перезапустился (отдай приказ снова, если дело ещё нужно)")
_add(r"dropped: the order came while the server was down or stopping; give it again if it is still wanted",
     "приказ пропал: пришёл, пока сервер стоял или останавливался; отдай снова, если ещё нужен")
_add(r"at most (?P<n>\d+) steps in a chain", "в цепочке не больше {n} шагов")
_add(r"unknown order: (?P<w>\S*)", "неизвестный приказ: {w}")
_add(r"\bFAILED ", "НЕ ВЫШЛО: ")
_add(r"the rest \((?P<n>\d+) steps\) not done", "остальное ({n} шагов) не сделано")
_add(r"\bskipped \(", "пропущено (")
_add(r"said aloud, nobody within (?P<d>\d+) m heard it \(to reach someone: tell player=Name\)",
     "сказано вслух, но в {d} м никто не услышал (чтобы достучаться до кого-то: tell player=Имя)")
_add(r"said aloud, but I am not in the world: nobody heard it", "сказано вслух, но тебя нет в мире: никто не услышал")
_add(r"resume=true needs at=x,y,z of the begun clay form's own cell",
     "для resume=true нужен at=x,y,z — клетка начатой глиняной формы")

# ------------------------------------------------------------------------------------------ taking, giving, storing
_add(r"took nothing of (?P<n>\d+) (?P<what>\S+)", "не взял ничего: нужно {n} {what}")
_add(r"took (?P<got>\d+) of (?P<want>\d+) (?P<what>[^\s|;(]+)", "взял {got} из {want} {what}")
_add(r"\((?P<k>\d+) short: no more where I looked\)", "(не хватило {k}: больше там, где смотрел, нет)")
_add(r"took (?P<code>" + CODE + r") x(?P<n>\d+) out of the pit at " + COORD, "достал из ямы {code} ×{n}")
_add(r"took (?P<code>" + CODE + r") x(?P<n>\d+) from " + COORD, "взял {code} ×{n}")
_add(r"took out of the fire at " + COORD + r":", "достал из огня:")
_add(r"\((?:input|output)\)", "")
_add(r"no matching items in the container at " + COORD, "в этом хранилище подходящего нет")
_add(r"no container nearby has that", "ни в одном хранилище рядом этого нет")
_add(r"no container within (?P<d>\d+) m", "хранилища в {d} м нет")
_add(r"my bag is full; nothing taken from " + COORD, "сумка полна, ничего не взято")
_add(r"my bag is full", "сумка полна")
_add(r"nothing to pick up within (?P<d>\d+) m", "в {d} м нечего подобрать")
_add(r"(?P<code>" + CODE + r") lies at " + COORD + r" — a block on the ground, not a thing: take pos=(?P<pos>[\d,-]+) "
     r"\(or dig\) takes it up", "{code} лежит на земле как блок, не как вещь: подними его так — take pos={pos} (или dig)")
_add(r"picked up (?P<what>[^;]+)", "подобрал {what}")
_add(r"gave (?P<who>" + NAME + r") (?P<n>\d+) (?P<what>[\w-]+)", "отдал {who}: {n} {what}")
_add(r"dropped (?P<n>\d+) (?P<what>[\w-]+)", "бросил {n} {what}")
_add(r"put (?P<n>\d+) items into the container at " + COORD, "положил {n} вещей в хранилище")
_add(r"nothing like that in my bag or hands", "ни в сумке, ни в руках такого нет")
_add(r"nothing like that in my bag", "в сумке такого нет")
_add(r"no chest with room for (?P<code>" + CODE + r") within (?P<d>\d+) m", "в {d} м нет сундука с местом под {code}")
_add(r"; (?P<n>\d+) is too little for an empty crate \(a crate keeps one kind for good: a stack of (?P<s>\d+) or more "
     r"takes one\)", "; {n} — мало для пустого ящика (ящик навсегда держит один вид: берёт от стопки в {s})")
_add(r"holding (?P<code>[\w-]+) in the left hand", "в левой руке {code}")
_add(r"holding (?P<code>[\w-]+)", "в руке {code}")
_add(r"\bin hand (?P<code>[\w-]+)", "в руке {code}")
_add(r"\bbag: empty", "в сумке пусто")
_add(r"\bbag: ", "в сумке: ")
_add(r"(?<![\w*=-])(?P<code>" + CODE + r") x(?P<n>\d+)\b", "{code} ×{n}")

# ----------------------------------------------------------------------------------------------- eating and resting
_add(r"ate (?P<code>[\w-]+); saturation (?P<a>\d+)/(?P<b>\d+)", "поел: {code}; сытость {a} из {b}")
_add(r"I have nothing to eat like (?P<what>[\w-]+)", "нечего съесть вроде {what}")
_add(r"I have nothing to eat", "нечего съесть")
_add(r"the morning came: it is (?P<h>" + NUM + r") o'clock, past (?P<p>\d+) — no rest till the next night",
     "уже утро ({h} ч игрового времени, после {p}): отдых только со следующей ночи")
_add(r"rested by the fire at " + COORD + r" till (?P<h>[\d:]+)", "отдохнул у костра до {h}")
_add(r"; the fire is out \(not lit: rest tend=true keeps it burning\)",
     "; костёр погас (rest tend=true поддерживает огонь)")
_add(r"; no peat or firewood for the fire", "; нет торфа и дров для костра")
_add(r"campfire at " + COORD + r" is burning \(it was lit already: nothing to light, warm yourself at it\); "
     r"(?P<dist>[\d.]+) m from me; fuel (?P<n>\d+)", "костёр уже горит, у него можно греться (в {dist} м); топлива {n}")
_add(r"campfire at " + COORD + r" is burning; fuel (?P<n>\d+)", "костёр горит; топлива {n}")
_add(r"no fuel for the fire: peat or firewood \(sticks and charcoal only when nothing else\)",
     "нет топлива для огня: нужен торф или дрова (палки и уголь — только когда ничего другого нет)")
_add(r"my firestarter is used up", "огниво израсходовано")
_add(r"no firepit with (?P<code>[\w-]+) in its input or output within (?P<d>\d+) m of " + COORD,
     "в {d} м нет костра с {code} на входе или выходе")
_add(r"nothing to heal with \(a poultice or a bandage\)", "нечем лечиться (нужна припарка или повязка)")

# ----------------------------------------------------------------------------------------------------- need / craft
_add(r"need (?P<what>[^:;]+?): not in my bag, not on the ground within (?P<d>\d+) m, not in containers nearby",
     "нужно {what}: нет ни в сумке, ни на земле в {d} м, ни в хранилищах рядом")
_add(r"I need (?P<n>\d+) (?P<what>[\w-]+) and have (?P<h>\d+)", "нужно {n} {what}, а есть {h}")
_add(r"\(peat counts as firewood; no more in the chests within (?P<d>\d+) m\)",
     "(торф считается дровами; в сундуках в {d} м больше нет)")
_add(r"\(no more in the chests within (?P<d>\d+) m\)", "(в сундуках в {d} м больше нет)")
_add(r"not enough for (?P<code>[\w-]+): it takes (?P<need>[^;]+); missing (?P<miss>[^;]+)",
     "не хватает для {code}: нужно {need}; нет {miss}")
_add(r"crafted (?P<n>\d+) (?P<code>[\w-]+)", "сделал {n} {code}")
_add(r"I need a knife to butcher what I hunt \(tool knife\)", "для разделки добычи нужен нож (tool knife)")
_add(r"takes about (?P<n>\d+) clay, I have (?P<h>\d+)", "нужно около {n} глины, есть {h}")
_add(r"no recipe for (?P<a>\S+) from (?P<b>[\w-]+) \(there are:", "нет рецепта {a} из {b} (есть:")
_add(r"no begun clay form at " + COORD + r" any more \(finished or broken\)",
     "начатой глиняной формы здесь уже нет (готова или сломана)")
_add(r"begun clay forms within (?P<d>\d+) m:", "начатые формы в {d} м:")
_add(r"— finish one: form at=", "— закончи одну: form at=")
_add(r"no crocks? (?:or cooked pot )?with a meal carried|no crocks carried|no crock with a meal carried",
     "горшков с едой с собой нет")

# ---------------------------------------------------------------------------------------------------------- the kiln
_add(r"the kiln at " + COORD + r" still burns: (?P<h>" + NUM + r") game hours more \(about (?P<m>" + NUM + r") min\)",
     "печь ещё горит: ещё {h} игровых ч (около {m} мин)")
_add(r"the kiln at " + COORD + r" burns already: (?P<h>" + NUM + r") game hours more \(about (?P<m>" + NUM
     + r") min\); firing:", "печь уже горит: ещё {h} игровых ч (около {m} мин); обжигается:")
_add(r"the kiln at " + COORD + r" burns for (?P<h>" + NUM + r") game hours \(about (?P<m>" + NUM
     + r") min\); firing:", "печь горит {h} игровых ч (около {m} мин); обжигается:")
_add(r"; then kiln take=true", "; потом kiln take=true")
_add(r"the kiln at " + COORD + r" is built but would not light", "печь сложена, но не разгорелась")
_add(r"nothing lies at " + COORD, "в яме ничего нет")
_add(r"no pit kiln within (?P<d>\d+) m", "ямной печи в {d} м нет")
for _side, _ru in (("north", "северная"), ("south", "южная"), ("east", "восточная"), ("west", "западная")):
    _add(r"no pit kiln at " + COORD + r": its " + _side + r" side is open",
         "ямной печи здесь нет: открыта " + _ru + " сторона")
_add(r"(?P<code>[\w-]+) at " + COORD + r" is too close: the fire would spread to it \(risk=true to light anyway\)",
     "{code} слишком близко: огонь перекинется на него (разжечь всё равно — risk=true)")
_add(r"the pieces lie in the pit at " + COORD + r", but for the kiln I lack (?P<what>[\w-]+ \d+/\d+(?:, [\w-]+ \d+/\d+)*)",
     "изделия лежат в яме, но для обжига не хватает: {what}")
_add(r"nothing to fire: no raw clay pieces in my bag, on the ground or in the chests within (?P<d>\d+) m",
     "нечего обжигать: сырых глиняных изделий нет ни в сумке, ни на земле, ни в сундуках в {d} м")
_add(r"could not dig the pit at " + COORD + r":", "не смог выкопать яму для печи:")

# --------------------------------------------------------------------------------------- field, forest, game, water
_add(r"refused to break (?P<code>[\w-]+) at " + COORD + r": it holds (?P<n>\d+) stack\(s\) — the game would spill them "
     r"on the ground; empty it first", "не стал ломать {code}: в нём {n} стопок, игра высыплет их на землю; сначала опустоши")
_add(r"refused to break (?P<code>[\w-]+) at " + COORD + r": it is wood — the world does not make such by itself",
     "не стал ломать {code}: это дерево, мир сам такого не делает — построено кем-то")
_add(r"refused to break (?P<code>[\w-]+) at " + COORD + r":", "не стал ломать {code}:")
_add(r"someone built this; I don't break it to get through", "это построено кем-то; чтобы пройти, не ломаю")
_add(r"picked nothing", "ничего не собрано")
_add(r"no farmland within (?P<d>\d+) m", "пашни в {d} м нет")
_add(r"no empty beds within (?P<d>\d+) m \((?P<n>\d+) beds\)", "пустых грядок в {d} м нет (всего грядок: {n})")
_add(r"tilled (?P<a>\d+) of (?P<b>\d+) cells, (?P<c>\d+) already farmland, (?P<e>\d+) covered by something",
     "вспахано {a} из {b} клеток, {c} уже пашня, {e} чем-то заняты")
_add(r"tilled (?P<a>\d+) of (?P<b>\d+) cells, (?P<c>\d+) already farmland, (?P<e>\d+) not soil",
     "вспахано {a} из {b} клеток, {c} уже пашня, {e} не земля")
_add(r"sowed (?P<a>\d+) of (?P<b>\d+) empty beds", "засеяно {a} из {b} пустых грядок")
_add(r"nothing to forage within (?P<d>\d+) m of " + COORD, "в {d} м нечего собрать")
_add(r"ripe berries and fruit", "спелые ягоды и плоды")
_add(r"edible mushrooms", "съедобные грибы")
_add(r"ripe wild crops", "спелые дикие злаки")
_add(r"no wild game within (?P<d>\d+) m of " + COORD + r" \(kept animals, born in pens or let out of traps, are hunted "
     r"only named: animals look=true, then hunt animal=<id>\)",
     "дикой дичи в {d} м нет (животных из загона или после ловушки бьют только по имени: animals look=true, затем hunt animal=<id>)")
_add(r"no wild (?P<what>[\w-]+) within (?P<d>\d+) m of " + COORD + r" \(kept animals, born in pens or let out of traps, "
     r"are hunted only named: animals look=true, then hunt animal=<id>\)",
     "дикого зверя ({what}) в {d} м нет (животных из загона или после ловушки бьют только по имени: animals look=true, затем hunt animal=<id>)")
_add(r"hunted (?P<code>[\w-]+); butchered", "добыл {code}; разделано:")
_add(r"(?P<n>\d+) berry bushes in sight within (?P<d>\d+) m:", "кустов с ягодами в {d} м: {n};")
_add(r"no berry bushes in sight within (?P<d>\d+) m", "кустов с ягодами в {d} м не видно")
_add(r"\((?P<n>\d+) ripe\)", "(спелых {n})")
_add(r"read closely (?P<n>\d+)", "осмотрено вблизи {n}")
_add(r"no ripe berries in sight within (?P<d>\d+) m of " + COORD + r" \((?P<t>[^)]*)\)", "спелых ягод в {d} м не видно ({t})")
_add(r"no ripe berries in sight within (?P<d>\d+) m of " + COORD, "спелых ягод в {d} м не видно")
_add(r"; the soonest: (?P<code>[\w-]+) at " + COORD + r": berries ripening", "; ближе всех к спелости {code}: ягоды зреют")
_add(r"; the soonest: (?P<code>[\w-]+) at " + COORD + r": in flower", "; ближе всех к спелости {code}: цветёт")
_add(r"; the soonest: (?P<code>[\w-]+) at " + COORD + r":", "; ближе всех к спелости {code}:")
_add(r"ripe in about (?P<n>" + NUM + r") days", "созреют примерно через {n} дн.")
_add(r"berries set in about (?P<n>" + NUM + r") days", "ягоды завяжутся примерно через {n} дн.")
_add(r"no wild (?P<what>[\w-]+) in sight within (?P<d>\d+) m", "дикого зверя ({what}) в {d} м не видно")
_add(r"dug (?P<a>\d+) of (?P<b>\d+) planned blocks; got nothing", "выкопано {a} из {b} блоков; ничего не получено")
_add(r"dug (?P<a>\d+) of (?P<b>\d+) planned blocks; got", "выкопано {a} из {b} блоков; получено")
_add(r"forestry: keep two empty bag slots before cutting; unload, then chop resume=true",
     "лесоповал: перед рубкой оставь два пустых места в сумке; выгрузись, потом chop resume=true")
_add(r"my axe broke while felling: the trunk still stands; with another axe, chop resume=true",
     "топор сломался на рубке: ствол ещё стоит; с другим топором — chop resume=true")
_add(r"no matching tree within r=(?P<r>\d+) of " + COORD + r" \(find tree wood=\.\.\. looks up to (?P<m>\d+) m; then "
     r"chop x= z= there\)", "подходящего дерева в радиусе {r} нет (find tree wood=... ищет до {m} м; потом chop x= z= туда)")
_add(r"no reachable +leaves among (?P<n>\d+) inspected trees within (?P<d>\d+) m of " + COORD,
     "среди {n} осмотренных деревьев в {d} м нет доступной листвы")
_add(r"no fresh water or usable lake ice with a dry bank within (?P<d>\d+) m", "в {d} м нет чистой воды или годного льда с сухим берегом")
_add(r"fish: leave an empty bag slot for the catch", "рыбалка: оставь в сумке пустое место для улова")
_add(r"fish: (?P<n>\d+) fish in inventory, (?P<c>\d+) cast\(s\), water of about (?P<w>\d+) blocks, bait none",
     "рыбалка: рыбы в сумке {n}, забросов {c}, воды около {w} блоков, наживки нет")
_add(r"fish: (?P<n>\d+) fish in inventory, (?P<c>\d+) cast\(s\), water of about (?P<w>\d+) blocks, bait (?P<b>\S+)",
     "рыбалка: рыбы в сумке {n}, забросов {c}, воды около {w} блоков, наживка {b}")

# -------------------------------------------------------------------------------------------------------- the builder
_add(r"plan (?P<name>[^\s:]+): placed (?P<a>\d+) of (?P<b>\d+)", "чертёж {name}: поставлено {a} из {b}")
_add(r"\bplaced (?P<a>\d+) of (?P<b>\d+)", "поставлено {a} из {b}")
_add(r", (?P<n>\d+) were there already", ", {n} уже стояли")
_add(r", (?P<n>\d+) not mine to fill", ", {n} не мне заполнять")
_add(r", (?P<n>\d+) left(?=[;:\s]|$)", ", осталось {n}")
_add(r"stopped: I ran out of (?P<code>[\w-]+) \(none in my bag, on the ground or in the chests within (?P<d>\d+) m\)",
     "остановился: кончился {code} (нет ни в сумке, ни на земле, ни в сундуках в {d} м)")
_add(r"nothing firm under " + COORD + r" for (?P<code>[\w-]+) to stand on", "под {code} нет твёрдой опоры")
_add(r"where\? cells=", "где? нужны cells=")

# --------------------------------------------------------------------------------------- ctl.py headers of the turn
_add(r"\[bot says aloud, NOBODY heard it \(no one within (?P<d>\d+) m\)\]", "[ты сказал вслух: никто не услышал (в {d} м никого)]")
_add(r"\[bot says aloud, heard by (?P<who>[^\]]*?)\]", "[ты сказал вслух, услышали: {who}]")
_add(r"; (?P<who>[^;\]]+?) did NOT hear it — не услышал\(а\), подойти ближе \(go (?P<w2>[^)]+)\) or tell",
     "; {who} НЕ услышал(а) — подойди ближе (go {w2}) или tell")
_add(r"\[bot tells (?P<who>[^\]]+?) in the tab\]", "[ты сказал {who} в личной вкладке]")
_add(r"\[bot says\]", "[ты сказал]")
_add(r"\[chat \(not to bot\)\]", "[чат, не тебе]")
_add(r"\[chat \(not to bot: (?P<how>they look at|they go on talking with|they answer|it is for) (?P<who>[^)]+)\)\]",
     lambda m: "[чат, не тебе: " + {"they look at": "они смотрят на", "they go on talking with": "они продолжают говорить с",
                                    "they answer": "они отвечают", "it is for": "это для"}[m.group("how")]
     + " " + m.group("who") + "]")
_WHY = {"the bot near them": "ты рядом с ними", "the bot near them they talk with": "ты рядом с ними, они говорят с тобой",
        "the one they talked with last": "ты тот, с кем они говорили последним", "the nearest bot": "ты ближе всех",
        "the nearest bot (@)": "ты ближе всех (@)", "the only bot in the world": "ты единственный житель в мире",
        "the one they look at": "они смотрят на тебя", "the one who just asked them": "ты только что спросил их"}
_add(r"\[chat \(no name: yours as (?P<w>.*?)\)\]", lambda m: "[чат, имени нет: тебе — " + _WHY.get(m.group("w"), m.group("w")) + "]")
_add(r"\(no name, most likely not yours: answer only if it asks you or is about your work or what you just said; else "
     r"stay silent\)", "(имени нет, скорее всего не тебе: отвечай, только если спрашивают тебя, речь о твоей работе или о том, "
     "что ты только что сказал; иначе молчи)")
_add(r"\(to all the bots: do what it asks; speak only if it asks each to answer, briefly and not what a neighbour already "
     r"said\)", "(всем жителям: сделай, что просят; говори, только если просят ответить каждого, коротко и не то, что уже сказал сосед)")
_add(r"\(no name: the ELDER (?P<who>" + NAME + r")'s word to all the residents of «(?P<v>[^»]+)» near them"
     r"(?P<ack>; the neighbours hear it and answer too)?\)",
     lambda m: "(имени нет: слово СТАРОСТЫ " + m.group("who") + " всем жителям «" + m.group("v") + "» рядом"
     + ("; соседи тоже слышат и отвечают" if m.group("ack") else "") + ")")
_add(r"\[chat in my tab: answer with tell", "[чат в личной вкладке: отвечай через tell")
_add(r"\[chat from the admin panel: answer with say \(general chat\)", "[чат из панели админа: отвечай через say (общий чат)")
_add(r"\[chat from the admin panel, in the general chat", "[чат из панели админа, общий чат")
_add(r" in the chat of «(?P<v>[^»]+)» \(residents, visitors and players read it; answer there with say to=place(?P<p>:\d+)? "
     r"'…' only if it is for you or asks everyone — one short answer, not what a neighbour said\)",
     " в чате «{v}» (читают жители, гости и игроки; отвечай туда через say to=place{p} '…' только если это тебе или всем — "
     "одним коротким ответом, не тем, что сказал сосед)")
_add(r"\bfrom bot (?P<b>\d+)", "от жителя №{b}")
_add(r", names you\b", ", по имени к тебе")
_add(r", said aloud near you: answer aloud if you will — say to=near",
     ", вслух рядом: ответь вслух, если хочешь — say to=near")
_add(r"\[chat\b", "[чат")
_add(r"\(at " + COORD + r", (?P<dist>[\d.]+) m from bot",
     lambda m: "(рядом с тобой" if float(m.group("dist")) < 1.5 else "(в %d м от тебя" % round(float(m.group("dist"))))
_add(r", looks at " + COORD + r" (?P<code>[\w-]+)", ", смотрит на {code}")
_add(r", looks at " + COORD, ", смотрит в сторону")
_add(r", looks at (?P<nm>[^\W\d][^,)]*)", ", смотрит на {nm}")
_add(r", from (?P<who>" + NAME + r"), the elder of my village «(?P<v>[^»]+)»: an errand of theirs becomes a goal — "
     r"хочу <цель> \[N\] да от=(?P<w2>" + NAME + r") or занятие <что> \[минут\] 'почему' от=(?P<w3>" + NAME + r"); the "
     r"body keeps such a goal till it is done \(before sleep, while Бодрость is over 10%\) and does not drop it itself; "
     r"refusing — цель отказ '<почему>'\.",
     ", от {who}, старосты моей деревни «{v}»: его поручение становится целью — хочу <цель> [N] да от={w2} или занятие "
     "<что> [минут] 'почему' от={w3}; тело держит такую цель до конца (до сна, пока Бодрость выше 10%) и само её не бросает; "
     "отказ — цель отказ '<почему>'.")
_add(r", from (?P<who>" + NAME + r"), the elder of my village «(?P<v>[^»]+)»", ", от {who}, старосты моей деревни «{v}»")
_add(r"The refusal and the end of the goal reach the elder by themselves, in their tab\.",
     "Отказ и конец цели доходят до старосты сами, в его вкладке.")
_add(r"Their next line on the same deed \((?P<q>[^)]*»)\) mostly makes the same order clearer, not its opposite: read "
     r"the talk before it and do what they want in the end; when it seems to undo what you just took, ask ONE short "
     r"question in your own words \((?P<q2>[^)]*»)\) and keep at the last clear order till they answer\.",
     "Их следующая строка о том же деле ({q}) обычно лишь уточняет тот же приказ, а не отменяет его: прочитай разговор до "
     "неё и сделай то, чего они хотят в итоге; если кажется, что она отменяет только что принятое, задай ОДИН короткий "
     "вопрос своими словами ({q2}) и держись последнего ясного приказа, пока не ответят.")
_add(r"A plain errand is done at once in its plain sense, with no question first: «берите …» — take it for yourselves "
     r"\(keep, eat, use it\), «дайте/скиньте мне …» — give it to them; how much and how you decide yourself\. Ask only "
     r"what you truly cannot tell, once; after that do it as you understood",
     "Простое поручение делается сразу и в простом смысле, без вопроса: «берите …» — возьмите себе (держать, есть, "
     "пользоваться), «дайте/скиньте мне …» — отдай им; сколько и как — решай сам. Спрашивай только то, чего правда не "
     "понять, один раз; потом делай, как понял")
_add(r"the body keeps such a goal till it is done", "тело держит такую цель до конца")
_add(r"bot is in the world at " + COORD, "ты в мире")
_add(r"stepped out of the fire at " + COORD + r" to " + COORD, "отошёл от огня")
_add(r"after a death I come back at (?P<c>" + COORD + r") \(set by the admin\)",
     "после смерти возвращаюсь в точку {c} (её задал админ)")
_add(r"\(not to bot\)", "(не тебе)")
_add(r"; the neighbours heard it too: YOU answer them aloud for all — ONE short line in your words \(say to=near\), the "
     r"others stay silent", "; соседи тоже слышали: ТЫ отвечаешь им вслух за всех — ОДНА короткая строка своими словами "
     "(say to=near), остальные молчат")
_add(r"; (?P<who>" + NAME + r") answers them aloud for all — you stay silent \(no «слушаю», no «понял»\), do what it asks",
     "; {who} отвечает им вслух за всех — ты молчишь (без «слушаю» и «понял»), делай, что просят")
_add(r"; (?P<n>\d+) lines they wrote in a row, joined here: ONE word of theirs, read all of it, not line by line",
     "; {n} строк, написанных подряд, склеены здесь: это ОДНО слово, читай целиком, не по строчкам")
_add(r"; it is a word for the whole village: written as the elder's word №(?P<n>\d+), every resident reads it in each "
     r"turn and keeps it", "; это слово для всей деревни: записано как слово старосты №{n}, каждый житель читает его "
     "в каждом ходе и помнит")
_add(r" — you need not carry it round; tell the elder in one short line that it is passed on, and keep it yourself",
     " — разносить его не нужно; скажи старосте одной короткой строкой, что передано, и помни сам")
_add(r"nothing more to put: (?P<n>\d+) left in the bag, keeping (?P<k>\d+)",
     "больше нечего класть: в сумке осталось {n}, себе оставляю {k}")
_add(r"campfire at " + COORD + r" is burning \(lit now\); (?P<dist>[\d.]+) m from me; fuel (?P<n>\d+)",
     "костёр разожжён, в {dist} м; топлива {n}")
_add(r"told (?P<who>" + NAME + r") privately", "сказал {who} лично")
_add(r"only game that fights back is near \((?P<l>[^)]*)\)", "рядом только дичь, которая дерётся ({l})")
_add(r"no animal alive in sight within (?P<d>\d+) m", "живых животных в {d} м не видно")
# Combat.cs / CombatMath.UnsafeReason: an ordered fight left because it was not safe, and what became of getting away
_add(r"could not fight it safely", "биться стало небезопасно, это не победа")
_add(r"one more blow of it \(up to (?P<d>" + NUM + r")\) would kill me, I have (?P<h>" + NUM + r") hp",
     "ещё один удар (до {d}) был бы смертельным, здоровья {h}")
_add(r"no room to keep out of its reach and two blows of it \(up to (?P<d>" + NUM + r")\) would kill me",
     "некуда отступать, а два удара (до {d}) были бы смертельны")
_add(r"could not close on it safely: it kept its distance for (?P<s>" + NUM + r") s",
     "безопасно подойти не вышло: враг {s} с держался поодаль")
_add(r"(?P<n>\d+) of them are on me and their next blows \(up to (?P<d>" + NUM + r")\) would kill me, I have (?P<h>" + NUM + r") hp",
     "их сразу {n}, их следующие удары (до {d}) были бы смертельны, здоровья {h}")
_add(r"it shoots from below a drop I would not go down", "враг стреляет из-под обрыва, вниз не спуститься")
_add(r"got away \((?P<h>" + NUM + r") hp left\)", "уйти удалось, здоровья осталось {h}")
_add(r"it killed me getting away", "враг добил при отходе")
_add(r"could not get away, it is still after me \((?P<h>" + NUM + r") hp left\)",
     "уйти не вышло, враг всё ещё преследует, здоровья осталось {h}")
# CombatWeapons.cs: the weapon asked for an attack
_add(r"attack: I carry no blade \(a falx\)", "attack: у меня нет фалькса")
_add(r"attack: I carry no knife", "attack: у меня нет ножа")
_add(r"attack: I carry no spear", "attack: у меня нет копья")
_add(r"attack: I have no (?:arrows|bow)(?: for my bow)?(?: \(arrow-\*\))?", "attack: у меня нет лука со стрелами")
_add(r"attack: I have no (?:stones|sling)(?: for my sling)?(?: \(stone-\*\))?", "attack: у меня нет пращи с камнями")
_add(r"attack: I have no spears?(?: for my spear)?(?: \(spear-\*; not the hacking one\))?", "attack: у меня нет копья для броска")
_add(r"attack: no shots at a player: with= is blade, knife or spear", "attack: в игрока не стреляют: with= — blade, knife или spear")
_add(r"attack: with= is blade, knife, spear, bow, sling or throw", "attack: with= — blade, knife, spear, bow, sling или throw")
# BreakGuard.cs: a thing that holds stacks is not broken
_add(r"it holds (?P<n>\d+) stack\(s\) — the game would spill them on the ground; empty it first",
     "внутри {n} стоп(ки) вещей — игра высыпала бы их на землю; сначала опустоши")


# ------------------------------------------------------------------------------------------------------------ engine
def _fill(template, m):
    if callable(template):
        return template(m)
    vals = {}
    for k, v in m.groupdict().items():
        if v is None:
            v = ""
        elif k.startswith("dist"):
            try:
                v = str(int(round(float(v.replace(",", ".")))))
            except ValueError:
                pass
        vals[k] = v
    return template.format(**vals)


def translate(text):
    """Russian wording for the English mod messages in text; anything else stays as it is. Never raises."""
    try:
        if not isinstance(text, str) or not text or len(text) > MAX_LEN:
            return text
        out = text
        for pattern, template in RULES:
            out = pattern.sub(lambda m, t=template: _fill(t, m), out)
        return out
    except Exception:      # noqa: BLE001  (a translation layer must never break a turn)
        return text


_ENGLISH = re.compile(r"(?<![\w-])[A-Za-z]{3,}[ ,;:]+[A-Za-z]{2,}[ ,;:]+[A-Za-z]{2,}")


def has_english(text):
    """True when text holds an English phrase (three words in a row), not just codes and order syntax."""
    try:
        t = re.sub(r"\{.*?\}", "", str(text))
        t = re.sub(r"\b[a-z0-9]+(?:-[a-z0-9*]+)+\b", "", t)       # item and block codes
        t = re.sub(r"\b\w+=\S*", "", t)                            # order arguments
        return bool(_ENGLISH.search(t))
    except Exception:      # noqa: BLE001
        return False


def coverage(texts):
    """(matched, total): how many of the texts translate() changes, out of all given."""
    matched = total = 0
    for t in texts:
        total += 1
        try:
            if translate(t) != t:
                matched += 1
        except Exception:      # noqa: BLE001
            pass
    return matched, total
