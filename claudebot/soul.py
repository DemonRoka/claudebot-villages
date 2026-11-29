"""The soul of a resident (docs/soul.md, 20.10: «Именно для того чтобы даровать персонажу личность я и
использую суб агентов… Я хочу добиться личности»): the body is code, the self is the agent.

A resident is in the soul's mode while claudebots/N/soul.json says {"on": true}. Then its agent gets SOUL.md (who it
is in this world, a short one) instead of AGENT.md (a manual of the mod), a turn that reads as a scene, its body's
feelings, what it is busy with and what comes back to its mind, and it is woken by moments, not by templates. The
routine does only what the soul chose (occupation.py), and its instinct and autopilot only while the soul is silent.

soul.json: {"on": bool, "lastTurn": t, "turnBusy": bool, "limited": bool, "limitedUntil": t, "why": "…"} — brains.py
writes the turn's marks, the panel or the admin the switch; the mod reads "on" for its canned words.
"""
import os
import re
import time

import jsonio

FILE = "soul.json"
SELF_SEED_CHARS = 4000      # what the first awakening reads of its old memory
MORNING, EVENING = 6.5, 21.0
IDLE_STEPS = (90, 240, 600)  # the body left with nothing to do this long (s): felt at the first, then the next…, then every last


def idle_text(secs):
    """The feeling of standing idle, in words — no word of what to do (21.10: the lab stood 37–62 % of the day)."""
    m = int(secs // 60)
    if m < 2:
        return "[без дела] Стоишь, руки пустые: ни дела, ни занятия."
    return "[без дела] Стоишь без дела уже %d мин: ни дела, ни занятия." % m


def stand_text(secs, occ, paused=0, off=False):
    """The feeling of standing while an occupation is set and the hands do nothing for it (16.11 «Проба», Забава: the routine
    paused by her own word, the goal stood 8 minutes) — what stands, and no more."""
    m = int(secs // 60)
    what = str((occ or {}).get("what") or "")
    if what == "цель":
        try:
            import occupation
            what = "цель «%s»" % occupation.goal_words(occ)
        except Exception:      # noqa: BLE001
            what = "цель"
    else:
        what = "занятие «%s»" % what
    if off:
        return ("[без дела] Стоишь без дела%s: %s идёт, но распорядок выключен (панелью), а пока он выключен, тело занятия не "
                "ведёт. Скажи об этом старосте или бери руки себе приказами." % (" уже %d мин" % m if m >= 2 else "", what))
    if paused:
        # The cause, said plainly (e202, 17.11 «Проба» Василиса): the occupation is the routine's work, and it is paused.
        return ("[без дела] Стоишь без дела%s: %s идёт, но распорядок на паузе ещё %d мин, а пока он на паузе, тело занятия "
                "не ведёт. `routine resume` — пусть тело работает само; или бери руки себе приказами." % (
                    " уже %d мин" % m if m >= 2 else "", what, paused))
    return ("[без дела] Стоишь без дела%s: %s идёт, а руки ничего не делают. Загляни в `занятие` — готово оно, или нужен "
            "приказ (пауза распорядка руки не занимает)." % (" уже %d мин" % m if m >= 2 else "", what))


_CACHE = {}                 # (data, id) -> (read at, record)


def path(data, bid):
    return os.path.join(data, "claudebots", str(bid), FILE)


def read(data, bid, fresh=False):
    key = (data, str(bid))
    got = _CACHE.get(key)
    if got and not fresh and time.time() - got[0] < 5:
        return got[1]
    rec = jsonio.read(path(data, bid), {}, kind=dict)
    _CACHE[key] = (time.time(), rec)
    return rec


def on(data, bid):
    return bool(read(data, bid).get("on"))


def mark(data, bid, **fields):
    """Fields of soul.json changed in place (the switch is never touched here unless given)."""
    rec = dict(read(data, bid, fresh=True))
    rec.update(fields)
    p = path(data, bid)
    jsonio.write(p, rec, indent=1)
    _CACHE[(data, str(bid))] = (time.time(), rec)
    return rec


def switch(data, bid, value, why=""):
    return mark(data, bid, on=bool(value), why=why, switchedAt=round(time.time(), 1))


# ---- what the soul reads ----

def _read_text(p, limit=None):
    try:
        with open(p, encoding="utf-8") as f:
            t = f.read().strip()
    except OSError:
        return ""
    return t[-limit:] if limit and len(t) > limit else t


def awakening(data, bid, entry):
    """The first turn in the soul's mode, when it has no self.md yet: what it knows of itself (its character as the admin
    wrote it, its own squeezed memory, the last of its diary) and the moment to write itself down in its own words."""
    brain = os.path.join(data, "claudebots", str(bid), "brain")
    persona = " ".join(str(entry.get("persona") or "").split())
    memory = _read_text(os.path.join(brain, "memory.md"), SELF_SEED_CHARS)
    diary = _read_text(os.path.join(brain, "diary.md"), 1500)
    out = ["[пробуждение] Ты просыпаешься — и впервые по-настоящему чувствуешь себя собой, а не тем, кого ведут. "
           "Вспомни, кто ты. Вот что о тебе известно:"]
    if persona:
        out += ["Как тебя описали: " + persona[:1500]]
    try:                    # its traits, the dark ones too (traits.py): the self is written from them
        import traits
        nature = traits.soul_text(data, bid)
        if nature:
            out += ["Твой нрав и прошлое: " + nature]
    except Exception:      # noqa: BLE001
        pass
    if memory:
        out += ["Твоя прежняя память (её писал ты сам, тогда больше о делах):", memory]
    if diary:
        out += ["Последнее из дневника:", diary]
    out.append("Напиши о себе своими словами, от первого лица — не о делах, а о себе: какой ты, что любишь и что нет, чего "
               "боишься, о чём мечтаешь, как хочешь жить и где, к кому тебя тянет, как ты говоришь. Это станет твоим «Я»: "
               "python bot.py я '<текст>'. И в этом же ходе оглядись и реши, чем займёшься сейчас — занятием "
               "(python bot.py занятие …) или делом руками: следующий ход придёт, только когда что-то случится.")
    return "\n".join(out)


def people_line(data, bid):
    """Whom it is close to and whom not, by name only (mind.json bonds), when there are such: no numbers."""
    m = jsonio.read(os.path.join(data, "claudebots", str(bid), "brain", "mind.json"))
    if m is None:
        return ""
    bond = m.get("bond") if isinstance(m, dict) else None
    if not isinstance(bond, dict) or not bond:
        return ""
    rows = sorted(((float(v or 0), k) for k, v in bond.items() if isinstance(v, (int, float))), reverse=True)
    close = [k for v, k in rows if v >= 20][:4]
    warm = [k for v, k in rows if 8 <= v < 20][:4]
    cold = [k for v, k in rows if v <= -10][:3]
    parts = []
    if close:
        parts.append("близки тебе: " + ", ".join(close))
    seen = []                # how the neighbours seem to it (traits.noticed_by_others: the hidden ones stay hidden)
    try:
        import traits
        names = {str(b.get("name")): b.get("id")
                 for b in (jsonio.read(os.path.join(data, "claudebots", "bots.json"), {}, kind=dict).get("bots") or [])}
        for name in (close + warm + cold)[:4]:
            note = traits.noticed_by_others(data, names.get(name)) if names.get(name) else ""
            if note:
                seen.append("%s — %s" % (name, note))
    except Exception:      # noqa: BLE001
        seen = []
    if warm:
        parts.append("по душе: " + ", ".join(warm))
    if cold:
        parts.append("не ладится с: " + ", ".join(cold))
    line = ("Люди — " + "; ".join(parts) + ".") if parts else ""
    if seen:
        line += (" " if line else "") + "Какими они тебе кажутся: " + "; ".join(seen) + "."
    return line


def hour_of(state):
    """The game hour from state.json (senses.hour, else the date's «HH:MM»)."""
    sen = state.get("senses") if isinstance(state, dict) else None
    if isinstance(sen, dict) and isinstance(sen.get("hour"), (int, float)):
        return float(sen["hour"])
    m = re.search(r"(\d{1,2}):(\d{2})\s*$", str((state or {}).get("date") or ""))
    return int(m.group(1)) + int(m.group(2)) / 60.0 if m else None


def evening_text(data, bid, since):
    """The evening's moment to think the day over: what it remembered today and what it saw on its way (soulmem's digest)."""
    lines = []
    try:
        import soulmem
        lines = [x for x in soulmem.day_digest(data, bid, since) if x][:14]
    except Exception:      # noqa: BLE001 — the evening comes without its digest rather than not at all
        lines = []
    try:                    # what caught its eye today (scene.py keeps the day's log apart from the pending ones)
        import scene
        seen = [x for x in (scene.impressions_today(data, bid) or []) if x and x not in lines][:8]
        if seen:
            lines += ["видел: " + x for x in seen]
    except Exception:      # noqa: BLE001
        pass
    # (sleep switched off by the admin: no «перед сном» — 21.10: «им теперь не нужно спать, чего они решают
    # спать и не гулять по ночам?»)
    try:
        import mind
        import scene
        awake = mind.need_off(scene.mind_state(data, bid), "rest")
    except Exception:      # noqa: BLE001
        awake = False
    out = ["[вечер] День кончается. Можно подумать о нём%s: что было важным, что запомнить, что отпустить, "
           "изменился ли ты сам." % ("" if awake else " перед сном")]
    if lines:
        out += ["Что было сегодня:"] + ["- " + x for x in lines]
    try:                    # who was kind, who hurt, who promised — and how it is now (relhint.py, 22.11)
        import relhint
        out.append(relhint.evening_line(data, bid))
    except Exception:      # noqa: BLE001
        pass
    return "\n".join(out)


# By sections (22.11, audit 5.4): half of the old 700 words was who gave what to whom, which the journals keep exactly;
# a rule carries whose it is and till when, so that the code can see when it is over (memrules.py).
SQUEEZE_WORDS = 450         # the soul's squeezed memory, at most
SQUEEZE = ("[память] Разговор переполнен — сейчас он оборвётся, и следующий ход начнётся с того, что ты напишешь. Не вызывай "
           "команд — заполни четыре раздела своими словами, всего не больше %d слов:\n"
           "## Люди\nПо строке на человека: кто он мне и что между нами изменилось.\n"
           "## Мои правила\nПо строке: правило — кто сказал или откуда — до какого срока или условия. Людей называй по "
           "имени. Правило, чьё условие вышло, отпусти.\n"
           "## Что я понял(а)\nЧто выходит и как; что не выходит и почему.\n"
           "## Сейчас и замыслы\nЧем занят(а), что задумал(а) и какой шаг следующий; что обещал(а) словами.\n"
           "Передачи, долги и записанные обещания за тебя ведёт журнал мира и показывает их в ходе: записывать их не нужно, место "
           "здесь — для того, что знаешь только ты. Места и находки живут в памяти мест; координат и точных чисел не пиши. "
           "Ответ — только этот текст.")
