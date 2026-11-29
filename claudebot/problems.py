"""Problem feed of the village bots for Claude's Monitor: one line per sign of trouble.

  python claudebot/problems.py [--since MIN] [--bots 3,4,5|all]

Watches (current ctl target, agent bots by default):
  events.jsonl      failed work, mod errors and notices, what the bots say aloud or in tabs,
                    what players say to them (one line per chat line, not per bot)
  brain/log.jsonl   each agent turn: its summary, refused commands, errors
  brain/diary.md    new diary lines (agents write there what they lack)
  brain/routine.json  work the routine put aside after failures
  village.json      new needs on the board
  Logs/server-main.log  errors and exceptions
--since MIN prints what happened in the last MIN minutes first, then follows.
--lean (for Monitor): no bot speech, agent turns only when they sound like trouble.
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctl  # noqa: E402
import jsonio  # noqa: E402

TAIL = re.compile(r";\s*(in hand|bag:|in the bag).*$", re.S)
NUM = re.compile(r"\d+")
TROUBLE = re.compile(r"не хватает|нехват|нет (ни|глин|еды|кроват|пути|места|досок|брёв)|не нашл|не смог|не выш|не могу|не дош|не получ|"
                     r"застрял|отклон|denied|ошибк|сломал|умер|погиб|голод|закрыт|жду, пока|не знаю|не понял|не мне|попросил|прошу", re.I)
LEAN = False


def short(text, n=320):
    text = TAIL.sub("", str(text or "")).replace("\n", " ").strip()
    return text if len(text) <= n else text[:n - 1] + "…"


def hm(t):
    return time.strftime("%H:%M", time.localtime(t or time.time()))


class Tail:
    """New lines of a growing text file."""

    def __init__(self, path, since=None):
        self.path, self.pos = path, 0
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        self.pos = size
        if since is not None:       # back up far enough to cover the last minutes (filtered by time later)
            self.pos = max(0, size - 400_000)

    def lines(self):
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self.pos:         # rewritten
            self.pos = 0
        if size == self.pos:
            return []
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            data = f.read()
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        self.pos += cut + 1
        out = data[:cut].decode("utf-8", "replace").splitlines()
        return out


def load(path):
    return jsonio.read(path)


class Feed:
    def __init__(self, since_min, which):
        self.root = ctl.data_path()
        self.since = time.time() - since_min * 60 if since_min else None
        bots = ctl.bots_list()
        if which != "all":
            if which:
                ids = {int(x) for x in which.split(",")}
                bots = [b for b in bots if b.get("id") in ids]
            else:
                bots = [b for b in bots if b.get("brain") == "agent"]
        self.names = {b.get("id"): b.get("name") for b in ctl.bots_list()}
        self.bots = [b.get("id") for b in bots]
        self.tails = {}
        for n in self.bots:
            d = self.bot_dir(n)
            self.tails[(n, "ev")] = Tail(self.events_path(n), self.since)
            self.tails[(n, "log")] = Tail(os.path.join(d, "brain", "log.jsonl"), self.since)
            self.tails[(n, "diary")] = Tail(os.path.join(d, "brain", "diary.md"), self.since)
        self.tails["server"] = Tail(os.path.join(self.root, "Logs", "server-main.log"))
        self.aside = {n: self.routine_aside(n) for n in self.bots}
        self.needs = self.need_ids()
        self.seen_lines = {}        # chat line id -> time (each bot gets its own copy)
        self.repeats = {}           # (bot, key) -> [count, first time]

    def bot_dir(self, n):
        return os.path.join(self.root, "claudebots", str(n))

    def events_path(self, n):
        return os.path.join(self.bot_dir(n), "events.jsonl")

    def routine_aside(self, n):
        r = load(os.path.join(self.bot_dir(n), "brain", "routine.json")) or {}
        return dict(r.get("aside") or {}), dict(r.get("fails") or {})

    def need_ids(self):
        v = load(os.path.join(self.root, "claudebots", "village.json")) or {}
        ids = {}
        for place in [v] + list(v.get("villages") or []):
            for need in place.get("needs") or []:
                ids[need.get("id")] = need
        return ids

    def old(self, t):
        return self.since is not None and (t or 0) < self.since

    def say(self, t, text):
        print("%s %s" % (hm(t), text), flush=True)

    def repeated(self, n, key, t):
        """True when this trouble was already printed lately; prints every 5th repeat as a count."""
        k = (n, NUM.sub("#", key)[:120])
        rec = self.repeats.get(k)
        if rec and t - rec[1] < 1800:
            rec[0] += 1
            return rec[0] % 5 != 0
        self.repeats[k] = [1, t]
        return False

    def event(self, n, e):
        name = self.names.get(n, n)
        t = e.get("t") or time.time()
        kind = e.get("type")
        if kind == "task" and e.get("state") in ("failed", "needs"):
            what = "%s %s: %s" % (e.get("do"), e.get("state"), short(e.get("msg"), 260))
            if self.repeated(n, what, t):
                return
            count = self.repeats.get((n, NUM.sub("#", what)[:120]), [1])[0]
            self.say(t, "❌ %s [%s] %s%s" % (name, e.get("id", ""), what, " (×%d за 30 мин)" % count if count > 1 else ""))
        elif kind in ("error", "notice"):
            self.say(t, "⚠ %s %s: %s" % (name, kind, short(e.get("msg") or e.get("text"))))
        elif kind == "bot":
            msg = str(e.get("msg") or "")
            if re.search(r"hungry|starv|died|dead|stuck|can't|cannot|no food|голод", msg, re.I):
                self.say(t, "⚠ %s: %s" % (name, short(msg)))
        elif kind == "say" and not LEAN:
            to = e.get("re") or e.get("to") or ""
            where = "лично" if not e.get("public") and to else ("всем" if e.get("public") else "вслух")
            self.say(t, "💬 %s → %s (%s): %s" % (name, to or "—", where, short(e.get("text"), 400)))
        elif kind == "chat" and not e.get("fromBot") and e.get("from") not in self.names.values():
            line = e.get("line") or (e.get("from"), e.get("text"))
            if line in self.seen_lines:
                return
            self.seen_lines[line] = t
            self.say(t, "🗣 %s (рядом с %s, %s м): %s" % (e.get("from"), name, round(e.get("dist") or 0), short(e.get("text"), 400)))

    def turn(self, n, rec):
        name = self.names.get(n, n)
        t = rec.get("t") or time.time()
        bits = []
        if not rec.get("ok"):
            bits.append("ход не удался: %s" % short(rec.get("error") or rec.get("result"), 200))
        if rec.get("denied"):
            bits.append("отклонены команды: %s" % "; ".join(short(d, 120) for d in rec["denied"]))
        result = short(rec.get("result"), 450)
        if LEAN and not bits and not TROUBLE.search(result):
            return
        self.say(t, "🧠 %s (ход, %s шаг., $%.3f): %s%s" % (
            name, rec.get("steps", "?"), rec.get("cost") or 0, result, (" | " + " | ".join(bits)) if bits else ""))

    def poll(self):
        for n in self.bots:
            for line in self.tails[(n, "ev")].lines():
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not self.old(e.get("t")):
                    self.event(n, e)
            for line in self.tails[(n, "log")].lines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not self.old(rec.get("t")):
                    self.turn(n, rec)
            for line in self.tails[(n, "diary")].lines():
                line = line.strip()
                m = re.match(r"- (\d\d)\.(\d\d) (\d\d):(\d\d) · (.*)", line)
                if not m:
                    continue
                if self.since is not None:
                    lt = time.localtime()
                    t = time.mktime((lt.tm_year, int(m.group(2)), int(m.group(1)), int(m.group(3)), int(m.group(4)), 0, 0, 0, -1))
                    if t < self.since:
                        continue
                self.say(time.time(), "📓 %s: %s" % (self.names.get(n, n), short(m.group(5), 400)))
            aside, fails = self.routine_aside(n)
            old_aside, old_fails = self.aside[n]
            for k, until in aside.items():
                if old_aside.get(k) != until and (until or 0) > time.time():
                    self.say(time.time(), "⏸ %s: распорядок отложил «%s» до %s (неудач: %s)" % (
                        self.names.get(n, n), k, hm(until), fails.get(k, old_fails.get(k, "?"))))
            self.aside[n] = (aside, fails)
        needs = self.need_ids()
        for i, need in needs.items():
            if i not in self.needs:
                self.say(need.get("at"), "📋 нужда #%s от %s: %s" % (i, need.get("by"), short(need.get("what"), 300)))
        self.needs = needs
        for line in self.tails["server"].lines():
            if re.search(r"\[Error\]|Exception", line) and not re.search(r"Access to the path", line):
                self.say(time.time(), "🔥 сервер: %s" % short(line, 300))
        now = time.time()
        if len(self.seen_lines) > 500:
            self.seen_lines = {k: v for k, v in self.seen_lines.items() if now - v < 600}


def main():
    since = None
    which = None
    if "--since" in sys.argv:
        since = float(sys.argv[sys.argv.index("--since") + 1])
    if "--bots" in sys.argv:
        which = sys.argv[sys.argv.index("--bots") + 1]
    global LEAN
    LEAN = "--lean" in sys.argv
    feed = Feed(since, which)
    print("слушаю ботов %s (%s)" % (", ".join(str(feed.names.get(n, n)) for n in feed.bots), ctl.target_name()), flush=True)
    feed.poll()
    feed.since = None
    while True:
        time.sleep(2)
        try:
            feed.poll()
        except Exception as ex:     # a file caught mid-write: try again next round
            print("%s (ошибка слушателя: %s)" % (hm(None), ex), flush=True)


if __name__ == "__main__":
    main()
