"""A resident's plan for the day (17.10.2026). The agent (Haiku) decides like a player: in the morning it
writes what it wants to get done today, in its own words, and carries it out with its orders through the day; the
routine stays the autopilot meanwhile. There are no work priorities any more (the player: «удалим систему
приоритетности работ в целом и оставим это на откуп субагенту»).

  bot.py план 'достроить навес; накопать глины; вечером ужин у костра'
  bot.py план                          my plan for today
  bot.py план готово 2                 item 2 done
  claudebots/N/brain/dayplan.json      {"day", "items": [{"text", "done"}], "at"}

The plan is the source of goals, not a decoration (03.11 «жители как игроки», шаг 2): an item the code can lead — a tree
of skills («сделать медную кирку», «накопать глины»), an occupation — goes into the resident's «потом» (goals.from_plan),
the first begins at once if the body is free, the next when the goal before it is over; a goal reached marks its item
done (goals.on_end → mark). The other items stay the agent's own words.
"""
import os
import time

import ctl
import jsonio


def game_day(data):
    """The game's day number (AdminLink calendar), or the real date as a fallback."""
    p = ctl.read_json(os.path.join(data, "admin-players.json")) or {}
    days = (p.get("cal") or {}).get("days")
    return int(days) if isinstance(days, (int, float)) else int(time.time() // 86400)


def path(data, bid):
    return os.path.join(data, "claudebots", str(bid), "brain", "dayplan.json")


def load(data, bid):
    pl = ctl.read_json(path(data, bid))
    return pl if isinstance(pl, dict) else None


def today(data, bid):
    pl = load(data, bid)
    return pl if pl and pl.get("day") == game_day(data) else None


def _save(data, bid, pl):
    jsonio.write(path(data, bid), pl)
    try:                               # every written or changed plan lands in the history (the stall watch, planstall.py)
        import planstall
        planstall.record(data, bid, pl)
    except Exception:      # noqa: BLE001 — the plan stays saved whatever the watch does
        pass


def set_plan(data, bid, text):
    items = [{"text": t.strip()[:200], "done": False} for t in text.replace("\n", ";").split(";") if t.strip()]
    if not items:
        raise ValueError("напиши, что хочешь сделать сегодня: план 'дело 1; дело 2'")
    pl = {"day": game_day(data), "items": items[:8], "at": round(time.time(), 1)}
    _save(data, bid, pl)
    return pl


def mark(data, bid, i, day=None):
    """Item i (0…) of today's plan done (a goal of it reached: goals.on_end); another day's plan — nothing. True: marked."""
    pl = today(data, bid)
    if not pl or (day is not None and pl.get("day") != day) or not 0 <= int(i) < len(pl["items"]):
        return False
    pl["items"][int(i)]["done"] = True
    _save(data, bid, pl)
    return True


def expire(data, bid):
    """Kept for the morning call in brains.py: a past day's plan simply stops being shown."""
    return False


def line(data, bid):
    """The plan's line in the agent's turn."""
    pl = today(data, bid)
    if not pl:
        return "План дня не составлен — тело ведёт распорядок (составь утром: python bot.py план 'дело 1; дело 2')."
    left = [("%d. %s" % (i + 1, it["text"])) for i, it in enumerate(pl["items"]) if not it.get("done")]
    done = sum(1 for it in pl["items"] if it.get("done"))
    return "Мой план на сегодня: %s%s" % ("; ".join(left) or "всё сделано", " (сделано %d)" % done if done else "")


def run(data, bid, words):
    """bot.py план …"""
    words = [str(w) for w in words]
    if not words:
        print(line(data, bid))
        return
    if words[0] in ("готово", "done", "сделано") and len(words) > 1:
        pl = today(data, bid)
        if not pl:
            print("плана на сегодня нет")
            return
        try:
            pl["items"][int(words[1]) - 1]["done"] = True
        except (ValueError, IndexError):
            print("нет такого пункта: план готово N")
            return
        _save(data, bid, pl)
        print(line(data, bid))
        return
    pl = set_plan(data, bid, " ".join(words))
    print("план на сегодня записан: " + line(data, bid).split(": ", 1)[-1])
    try:                                    # its items that are goals: «потом», the first now (goals.py)
        import goals
        said = goals.from_plan(data, bid, pl)
    except Exception as ex:      # noqa: BLE001 — the plan stays words, as before
        said = "(цели из плана не взялись: %s)" % ex
    if said:
        print(said)
