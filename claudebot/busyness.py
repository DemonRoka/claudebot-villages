"""Занятость жителей по игровым суткам: работа, отдых и простой (с причиной) — для вкладки панели «Занятость».

20.10: «Счётчик занятости в панели. Для каждого жителя за игровые сутки: работа, отдых, простой — чтобы было
видно, стало ли лучше». Read only from the bots' own files (efficiency.timeline: orders from events.jsonl, the server down
and the body out of the world left out), plus two small records written as the bots live:
- claudebots/busy-days.json — when the game's midnight came (brains.clock: the day's boundary in real time);
- claudebots/N/brain/idle.jsonl — the routine found nothing to do (routine.tick, at most every EMPTY_EVERY s).

    python claudebot/busyness.py [--data PATH] [days] [bot,bot…]

Work — every order but sleep and rest (walking, waiting for a hand-over too); rest — sleep and sitting (the night, the
evening's leisure: the character's schedule, as it is). Idle — there and no order, by cause:
- «мелкие паузы» — gaps under SHORT s between orders (a look of the routine, an order's start);
- «ИИ думает» — while the bot's agent made a turn (brain/log.jsonl: from t for sec);
- «нечего делать» — the routine had nothing (idle.jsonl marks);
- «прочее» — the rest (stuck, a hand-over awaited, the overseer holding it, the routine silent for another reason).
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import efficiency as ef  # noqa: E402
import jsonio  # noqa: E402

SHORT = 15                  # a gap under this between orders: a look and a start
EMPTY_EVERY = 30            # the routine writes «nothing to do» at most this often while it stands so
EMPTY_COVER = EMPTY_EVERY + 10
DAY_SEC = 45 * 60           # a game day in real seconds when the midnights are not known yet (measured 20.10)
KEEP_DAYS = 40
IDLE_BYTES = 200_000


def _days_path(data):
    return os.path.join(data, "claudebots", "busy-days.json")


def mark_midnight(data, now=None):
    """The game's midnight came (brains.clock of any bot): written once (the others' marks within two minutes are the same)."""
    now = time.time() if now is None else now
    days = midnights(data)
    if days and now - days[-1] < 120:
        return
    days = (days + [round(now, 1)])[-KEEP_DAYS:]
    path = _days_path(data)
    try:
        jsonio.write(path, {"midnights": days}, ensure_ascii=True, makedirs=False)
    except OSError:
        pass


def midnights(data):
    raw = ctl.read_json(_days_path(data)) or {}
    return sorted(float(t) for t in raw.get("midnights") or [] if isinstance(t, (int, float)))


def mark_empty(rt, now=None):
    """The routine of rt found nothing to do now (written at most every EMPTY_EVERY s)."""
    now = time.time() if now is None else now
    if now - getattr(rt, "empty_mark_at", 0) < EMPTY_EVERY:
        return
    rt.empty_mark_at = now
    path = os.path.join(os.path.dirname(rt.path), "idle.jsonl")
    try:
        if os.path.exists(path) and os.path.getsize(path) > IDLE_BYTES:
            with open(path, "rb") as f:
                f.seek(-IDLE_BYTES // 2, 2)
                tail = f.read().split(b"\n", 1)[-1]
            with open(path, "wb") as f:
                f.write(tail)
        jsonio.append_line(path, {"t": round(now, 1)}, ensure_ascii=True, makedirs=False)
    except OSError:
        pass


def _lines(path, since, until):
    out = []
    for line in ef._tail_lines(path, 3_000_000) if os.path.exists(path) else []:
        try:
            x = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(x, dict) and since - 600 <= float(x.get("t") or 0) <= until:
            out.append(x)
    return out


def _and(a, b):
    return ef._minus(a, ef._minus(a, b))


def windows(data, n, now=None):
    """The last n game days as [(from, to, whole)], the newest first: today since its midnight (not whole), then the days
    before; days before the first known midnight are reckoned DAY_SEC long."""
    now = time.time() if now is None else now
    ms = [m for m in midnights(data) if m < now]
    out = []
    end = now
    for m in reversed(ms):
        if len(out) >= n:
            break
        out.append((m, end, end != now))
        end = m
    if len(ms) >= 3:
        gaps = sorted(b - a for a, b in zip(ms, ms[1:]))
        length = gaps[len(gaps) // 2]
    else:
        length = DAY_SEC
    if not out:
        # no midnight known: the last DAY_SEC as «today» (a whole day's length, not since its midnight)
        out.append((now - length, now, True))
        end = now - length
    while len(out) < n:
        out.append((end - length, end, True))
        end -= length
    return out


def bot_days(data, bot, wins):
    """For each window (a, b): minutes of work, rest and idle (by cause) of a bot, and the minutes it was there."""
    lo, hi = min(a for a, _, _ in wins), max(b for _, b, _ in wins)
    tl = ef.timeline(data, bot, lo, hi)          # its events read once for all the days
    segs = tl["segs"]
    bdir = os.path.join(data, "claudebots", str(bot), "brain")
    turns = [[float(x["t"]), float(x["t"]) + float(x.get("sec") or 0)]
             for x in _lines(os.path.join(bdir, "log.jsonl"), lo, hi) if x.get("sec")]
    marks = [[float(x["t"]), float(x["t"]) + EMPTY_COVER] for x in _lines(os.path.join(bdir, "idle.jsonl"), lo, hi)]
    m = lambda iv: round(ef._len(iv) / 60.0, 1)      # noqa: E731
    out = []
    for a, b, _ in wins:
        there = ef._clip(tl["there"], a, b)
        here_now = bool(tl["body"]) and tl["fresh"] and b >= hi - 1
        if not here_now and not any(ev.get("type") == "task" and a <= ev["t"] <= b for ev in tl["events"]) \
                and not any(s < b and e > a for s, e, _ in segs):
            # not one order all day (only the mod's «server started»): out of the world long since (taken away)
            there = []
        work = _and(ef._merge([[s, e] for s, e, c in segs if c != "rest"]), there)
        rest = _and(ef._merge([[s, e] for s, e, c in segs if c == "rest"]), there)
        idle = ef._minus(there, ef._merge(work + rest))
        short = [iv for iv in idle if iv[1] - iv[0] < SHORT]
        long_ = [iv for iv in idle if iv[1] - iv[0] >= SHORT]
        agent = _and(long_, turns)
        left = ef._minus(long_, turns)
        empty = _and(left, marks)
        out.append({"from": round(a), "to": round(b), "there": m(there), "work": m(work), "rest": m(rest),
                    "idle": m(idle), "short": m(short), "agent": m(agent), "empty": m(empty),
                    "other": m(ef._minus(left, marks))})
    return out


def report(data, bots=None, days=3, now=None):
    """{days: [{from, to, whole}], bots: [{bot, name, place, days: [day()…]}]} for the residents of the places."""
    import village
    now = time.time() if now is None else now
    board = village.load(data)
    wins = windows(data, days, now)
    out = {"days": [{"from": round(a), "to": round(b), "whole": w} for a, b, w in wins], "bots": [], "now": round(now),
           "known": len(midnights(data))}
    for e in ef.entries(data):
        bid = int(e["id"])
        if bots and bid not in bots:
            continue
        vid = village.place_of(board, bid)
        if vid is None and not bots:
            continue                            # no place: not a resident with a routine
        v = village.village_of(board, vid) if vid is not None else None
        row = {"bot": bid, "name": e.get("name") or str(bid), "place": (v or {}).get("name") or ("база" if vid is not None else ""),
               "days": []}
        try:
            row["days"] = bot_days(data, bid, wins)
        except Exception as ex:      # noqa: BLE001 — one bot's broken file must not blank the table
            row["days"] = [{"from": round(a), "to": round(b), "error": str(ex)[:120]} for a, b, _ in wins]
        out["bots"].append(row)
    return out


def main(argv):
    data = ctl.data_path()
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    days = int(argv[0]) if argv and argv[0].isdigit() else 2
    bots = [int(x) for x in argv[1].split(",")] if len(argv) > 1 else None
    r = report(data, bots, days)
    for row in r["bots"]:
        for d in row["days"]:
            if "error" in d:
                print("%s %s: %s" % (row["bot"], row["name"], d["error"]))
                continue
            t = max(d["there"], 1)
            print("%3s %-16s %s  работа %3.0f%%  отдых %3.0f%%  простой %3.0f%% (мелкие %.0f, ИИ %.0f, нечего %.0f, прочее %.0f мин)"
                  % (row["bot"], row["name"][:16], time.strftime("%d.%m %H:%M", time.localtime(d["from"])),
                     100 * d["work"] / t, 100 * d["rest"] / t, 100 * d["idle"] / t, d["short"], d["agent"], d["empty"],
                     d["other"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
