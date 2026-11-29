"""Кто сейчас в игре (19.11, решение админа: перед тем как писать игроку, житель должен уметь проверить, в игре ли он; нет — решает
сам или откладывает, а не шлёт письмо за письмом и ждёт: два письма за две минуты — «можно ли брать медь»,
«дрова тают, не трогаю, пока не скажешь» — и встал).

Ничего своего не ведёт, только читает то, что уже есть:
  - admin-players.json (AdminLink, раз в 2 с): кто в игре; свежий — моложе ONLINE_FRESH секунд, иначе «не знаю»;
  - admin-sessions.json (журнал входов и выходов, его пишет панель): когда игрок был в игре в последний раз.

Жителю — `кто в игре [<имя>]` (handles_presence.py); проверке слов (speechcheck.py) — away_note: что сказать
жителю, когда его слова игроку, которого нет, уходят письмом.
"""
import os
import time

import ctl

ONLINE_FRESH = 120          # seconds: admin-players.json this young tells who is in the game
RECENT_DAYS = 7             # the players listed as «не в игре» were in the game within this many days
LEFT_LISTED = 4             # how many of them `кто в игре` names

AWAY_NOTE = ("%s сейчас нет в игре%s — письмо дойдёт, когда придёт; ждать ответа не надо: решай сам, что в твоих силах "
             "(своё — по своему слову, общее деревни — по правилам деревни), или отложи (`хочу потом …`, вопрос — одной "
             "строкой в «потом» или в дневник) и займись делом.")


def _same(a, b):
    a, b = str(a or "").strip().lstrip("@"), str(b or "").strip().lstrip("@")
    if not a or not b:
        return False
    if a.casefold() == b.casefold():
        return True
    sk = ctl.name_skeleton(b)
    return len(sk) >= 3 and ctl.name_skeleton(a) == sk


def online(data=None):
    """The names of the players in the game now by AdminLink's list, or None when it is not fresh (the server off,
    the bridge silent): then nothing is known."""
    data = data or ctl.data_path()
    p = ctl.read_json(os.path.join(data, "admin-players.json")) or {}
    if not p or time.time() - float(p.get("ts") or 0) > ONLINE_FRESH:
        return None
    return [str(x.get("name") or "") for x in p.get("players") or [] if x.get("name")]


def is_resident(data, who):
    try:
        return any(_same(who, b.get("name")) for b in (ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or [])
    except Exception:      # noqa: BLE001
        return False


def sessions(data):
    """The journal of entries and exits ([{name, start, end}…], the panel's admin-sessions.json), or []."""
    s = ctl.read_json(os.path.join(data, "admin-sessions.json"))
    return [x for x in s if isinstance(x, dict) and x.get("name")] if isinstance(s, list) else []


def last_seen(data, who):
    """When the player was last in the game (epoch of the end of the latest session; the start, when no end is written),
    or None: no such session in the journal."""
    best = None
    for x in sessions(data):
        if _same(who, x.get("name")):
            t = x.get("end") or x.get("start")
            if t and (best is None or float(t) > best):
                best = float(t)
    return best


def ago(t, now=None):
    d = max(0, (now or time.time()) - float(t))
    if d < 90:
        return "только что"
    if d < 5400:
        return "%d мин назад" % round(d / 60)
    if d < 36 * 3600:
        return "%d ч назад" % round(d / 3600)
    return "%d дн назад" % round(d / 86400)


def status(data, who):
    """{"who": name as the game spells it (or as asked), "in_game": True | False | None (not known),
    "seen": epoch | None, "resident": bool} for one name."""
    on = online(data)
    named = next((n for n in on or [] if _same(who, n)), None)
    seen = last_seen(data, named or who)
    spelled = named or next((x["name"] for x in sessions(data) if _same(who, x.get("name"))), None)   # as the game spells it
    return {"who": spelled or str(who).strip().lstrip("@"), "in_game": None if on is None else bool(named),
            "seen": seen, "resident": is_resident(data, who)}


def away_note(data, who):
    """What to tell a resident whose words to `who` go as a letter: the plain line, or None when the player is in the
    game or it is not known (no fresh list) or `who` is a resident."""
    st = status(data, who)
    if st["in_game"] is not False or st["resident"]:
        return None
    left = (" (был %s)" % ago(st["seen"])) if st["seen"] else ""
    return AWAY_NOTE % (st["who"], left)


def words(data, who=None):
    """`кто в игре [<имя>]` in words."""
    on = online(data)
    if who:
        st = status(data, who)
        if st["resident"]:
            return "%s — житель, не игрок: он в мире, когда его тело в мире (`люди %s`)." % (st["who"], st["who"])
        if st["in_game"] is None:
            return "%s: не знаю — список игроков не обновляется (сервер выключен или связь молчит)." % st["who"]
        if st["in_game"]:
            return "%s сейчас в игре." % st["who"]
        if st["seen"]:
            return ("%s сейчас нет в игре — был %s. Письмо дойдёт, когда придёт; ответа не жди: решай сам, что твоё, или "
                    "отложи (`хочу потом …`)." % (st["who"], ago(st["seen"])))
        return ("%s сейчас нет в игре (когда был — не знаю). Письмо дойдёт, когда придёт; ответа не жди: решай сам, что твоё, "
                "или отложи (`хочу потом …`)." % st["who"])
    if on is None:
        return "Не знаю: список игроков не обновляется (сервер выключен или связь молчит)."
    out = ["В игре сейчас: %s." % (", ".join(on) if on else "никого из игроков")]
    now = time.time()
    last = {}
    for x in sessions(data):
        t = x.get("end") or x.get("start")
        if t and now - float(t) < RECENT_DAYS * 86400 and not any(_same(x["name"], n) for n in on) \
                and not is_resident(data, x["name"]):
            last[x["name"]] = max(float(t), last.get(x["name"], 0))
    if last:
        rows = sorted(last.items(), key=lambda kv: -kv[1])[:LEFT_LISTED]
        out.append("Нет в игре: %s." % ", ".join("%s (был %s)" % (n, ago(t, now)) for n, t in rows))
    return " ".join(out)
