"""Житель как игрок, без роли (03.11, docs/residents-plan.md шаги 1 и 3).

Пилот: в деревне с village.json → villages[i].roles "off" (имя ключа старое; или у жителя soul.json → "player": true).
Ролей нет нигде с 28.11; флаг пилота значит другое — тело без распорядка, будят по смыслу. Тогда:
- тело слушается жителя: распорядка нет (brains.check_routine берёт idlerest.IdleRoutine; у души — её занятия,
  инстинкт, руки и диспетчер, без автопилота распорядка: occupation.gate); bot.py не
  отказывает приказам «распорядок занят делом» / «это разговор»;
- будят по смыслу (brains.clock / soul_clock / triggers): заговорили, подошли, кончилась или сорвалась своя работа или
  занятие, заметил новое, нужда не решилась; без дела — 90 с, 4, 10 мин (soul.IDLE_STEPS); без СВОЕЙ цели, пока тело
  занято делом деревни, — NOGOAL_STEPS; одно и то же замеченное (вид зверя, горящий костёр) — не чаще NOTICE_KIND; утренней побудки «ничего не случилось» нет (кроме жителя без цели), вечерней — у
  жителя без души нет (у души вечер — раздумье о дне, раз в игровые сутки);
- ход цепочкой: пока есть дело, итог своего приказа будит сразу (как и прежде) и приходит до RESULT_CHARS знаков; шагов
  в ходе до STEPS;
- предохранители: EMPTY_PAUSE ходов подряд без дела — «задумался»: побудки по часам (без дела, без цели, утро) молчат
  PONDER с или до первого настоящего повода; одно дело сорвалось LOOP_FAILS раз — один ход сразу, с причинами, и это дело
  больше не будит до конца окна (brains.LOOP_WINDOW); часовой предел ходов — brains.hourly_limit, как у всех.

Деревни без флага живут как прежде: ни одна ветка выше не меняется.

    python claudebot/playermode.py [--data DIR] on|off|status <village id>
"""
import os
import re
import sys
import time

import jsonio

NOGOAL_STEPS = (120, 600, 1800)   # своей цели нет, тело занято делом деревни (диспетчер, руки): будить через …, потом каждые
EMPTY_PAUSE = 3             # ответов подряд без дела — «задумался»: побудки по часам молчат
PONDER = 1800               # … столько секунд, если раньше не случилось ничего настоящего
STEPS = 16                  # шагов в ходе (было 8 для всех: «ход — решение, работа — мода»)
RESULT_CHARS = 500          # итог своего приказа в начале хода — до стольких знаков (было 300)
NOTICE_KIND = 600           # одно и то же замеченное (вид зверя, горящий костёр, человек) будит не чаще раза в столько с
OFF_WORDS = ("off", "false", "0", "нет", "без роли")
REST_WHAT = ("отдых", "у костра")

_CACHE = {}                 # (data, id) -> (read at, value)


def _read(p):
    return jsonio.read(p, {}, kind=dict)


def village_off(v):
    """The village is the pilot's: no roles in it."""
    return bool(v) and str(v.get("roles") if v.get("roles") is not None else "").strip().lower() in OFF_WORDS


def on(data, bid, fresh=False):
    """The resident lives as a player: its village has no roles, or its own soul.json says "player"."""
    if data is None or bid is None:
        return False
    key = (data, str(bid))
    got = _CACHE.get(key)
    if got and not fresh and time.time() - got[0] < 5:
        return got[1]
    val = False
    try:
        own = _read(os.path.join(data, "claudebots", str(bid), "soul.json")).get("player")
        if own is not None:
            val = bool(own)
        else:
            import village
            b = village.load(data)
            val = village_off(village.village_of(b, village.place_of(b, bid)))
    except Exception:      # noqa: BLE001 — a half-written board: as it was
        val = bool(got and got[1])
    _CACHE[key] = (time.time(), val)
    return val


# ---- the resident's goal (what it chose) ----

def goal_now(data, bid, occ=None):
    """Words of the resident's own goal now, or None: an occupation it chose itself (not the village dispatcher's, not a
    rest) or a goal of the trees (`хочу … да`). eng-igrok-cel's goal of the resident, when it is there, comes first."""
    try:
        import goals                        # (eng-igrok-cel: the resident's goal with its sign «done», COORD 03.11)
    except ImportError:
        goals = None
    if goals is not None:
        try:
            g = goals.current(data, bid)
        except Exception:      # noqa: BLE001 — its half-written file: as if none
            g = None
        if not g or g.get("kind") == "диспетчер" or str(g.get("words") or "").split(" ")[0] in REST_WHAT:
            return None
        words = str(g.get("words") or "").strip() or None
        if words and g.get("sign"):
            words += " (готово, когда %s)" % g["sign"]
        return words
    try:
        import occupation
        occ = occupation.load(data, bid) if occ is None else occ
        if not occupation.running(occ):
            return None
        import villageneeds
        if occ.get("how") == villageneeds.HOW or occ.get("what") in REST_WHAT:
            return None
        return occupation.goal_words(occ)
    except Exception:      # noqa: BLE001
        return None


def later_words(data, bid):
    """What waits for it «потом» (eng-igrok-cel's goals.later_words), "" — nothing or no such module: the body takes it up
    by itself by day, so it is no reason to wake the resident."""
    try:
        import goals
        return str(goals.later_words(data, bid) or "")
    except Exception:      # noqa: BLE001 — not there (yet)
        return ""


def nogoal_text(secs, busy_with=""):
    """The feeling of working at what is not its own: no word of what to do."""
    m = int(secs // 60)
    what = ("тело занято «%s» — это дело деревни, не твоё" % busy_with) if busy_with else "тело при деле, но не своём"
    return "[без цели] Своей цели у тебя нет уже %d мин: %s. Чего ты сам хочешь добиться?" % (max(1, m), what)


def notice_kind(e):
    """«Один вид» of what the body noticed: a creature by its kind (raccoon-common-adult-male → raccoon), a person by
    name, the rest by what and code (firepit-lit)."""
    what = str(e.get("what") or "")
    code = str(e.get("code") or "")
    if what == "creature":
        return "creature:" + code.split("-", 1)[0]
    if what in ("arrive", "trader"):
        return "%s:%s" % (what, e.get("name") or e.get("who") or code)
    return "%s:%s" % (what, code)


# ---- what a turn did ----

# The words of a turn (they move no body): talk, notes, questions to the mod, the board, memory, the self.
WORD_VERBS = {
    "say", "tell", "look", "inspect", "find", "finds", "stock", "survey", "scan", "map", "pathcheck", "status", "state",
    "events", "help", "skills", "routine", "board", "plan", "whereis", "note", "diary", "need", "doing", "role", "home",
    "plot", "unplot", "village", "nearest", "rep", "traders", "emote", "offer", "todo", "mind",
    "tree", "building", "see", "где", "деревья", "mark", "запомнить", "вспомнить", "забыть", "память", "я", "деревня",
    "сход", "план", "смотритель", "сцена", "люди", "мнение", "чьё", "моё", "проверь", "рецепт", "лесотчет", "метки",
    "метка", "олени", "dayplan", "goals", "wait", "ждать",
}
# … a deed only with its last word: `занятие` alone lists them, `хочу X` only shows the way, `хочу X да` begins it.
REFUSED = re.compile(r"приказ (телу )?не отдан|не отдаются|Подожди итога|Тело выполняет этап|Не знаю, где это|"
                     r"this order is for the admin|такого занятия нет|не начато|отказ:|Permission|denied", re.I)


def deed_in(cmd, out=""):
    """Whether one command of a turn (actions.jsonl: «go 1,2,3», its answer) set the body to something: an order taken,
    an occupation or a goal begun. Talk, notes and questions are no deed; a refused order is none either."""
    words = str(cmd or "").split()
    if not words:
        return False
    verb = words[0].lower()
    if REFUSED.search(str(out or "")):
        return False
    if verb == "занятие":
        return len(words) > 1 and words[1].lower() not in ("стоп", "stop", "список")
    if verb == "хочу":
        return len(words) > 1 and words[-1].lower() in ("да", "yes", "срочно")
    return verb not in WORD_VERBS


def turn_commands(brain_dir, t0, t1):
    """The commands of a turn from its bot.py's journal (actions.jsonl): [{t, cmd, out}] between t0 and t1."""
    out = []
    p = os.path.join(brain_dir, "actions.jsonl")
    for a in jsonio.tail(p, size=40000, kind=dict):
        if t0 <= float(a.get("t") or 0) <= t1:
            out.append(a)
    return out


class Chain:
    """The run of a resident's turns (kept by its Brain): empty answers in a row, «задумался» until."""

    def __init__(self):
        self.empty = 0
        self.ponder_until = 0.0
        self.explained = {}         # verb -> when its «сорвалось 3 раза» was told (once in the loop's window)

    def after_turn(self, cmds, now=None):
        """A turn is over with these commands. Returns "pondering" when it starts the pause, else None."""
        now = time.time() if now is None else now
        if any(deed_in(c.get("cmd"), c.get("out")) for c in cmds):
            self.empty, self.ponder_until = 0, 0.0
            return None
        self.empty += 1
        if self.empty >= EMPTY_PAUSE and not self.pondering(now):
            self.ponder_until = now + PONDER
            return "pondering"
        return None

    def pondering(self, now=None):
        return (time.time() if now is None else now) < self.ponder_until

    def real(self):
        """Something real happened (spoken to, its occupation over, noticed, hurt): the pause is over."""
        self.ponder_until = 0.0
        self.empty = min(self.empty, EMPTY_PAUSE - 1)


def explain_once(chain, verb, window, now=None):
    """The third failure of one order in the window: True once (a turn now, with its reasons), then False."""
    now = time.time() if now is None else now
    at = chain.explained.get(verb)
    if at is not None and now - at < window:
        return False
    chain.explained[verb] = now
    return True


# ---- persona blocks ----

BLOCK = re.compile(r"<!--(роль|игрок)-->\n?(.*?)<!--/\1-->\n?", re.S)


def blocks(text, player):
    """AGENT.md / SOUL.md with their two kinds of lines: <!--роль-->…<!--/роль--> (the old mark's name) for a village
    with the routine,
    <!--игрок-->…<!--/игрок--> for the pilot's — the other kind dropped, the marks gone."""
    return BLOCK.sub(lambda m: m.group(2) if (m.group(1) == "игрок") == bool(player) else "", text)


# ---- the switch ----

def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="деревня без распорядка (пилот «жители как игроки»)")
    ap.add_argument("--data", default=os.environ.get("CLAUDEBOT_DATA") or os.path.join(os.path.expanduser("~"), "VintageStoryServer"))
    ap.add_argument("what", choices=("on", "off", "status"))
    ap.add_argument("vid", nargs="?")
    a = ap.parse_args(argv)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import village
    b = village.load(a.data)
    if a.what == "status" or a.vid is None:
        for v in b.get("villages") or []:
            print("%s %s: %s" % (v.get("id"), v.get("name"), "жители как игроки" if village_off(v) else "с распорядком"))
        return 0
    print(set_flag(a.data, int(a.vid), a.what == "on"))
    return 0


def set_flag(data, vid, pilot):
    """village.json → villages[vid].roles "off" (the pilot: residents as players) or no such key; returns the words."""
    import village

    def fn(b):
        v = village.village_of(b, int(vid))
        if v is None:
            return "нет деревни %s" % vid
        if pilot:
            v["roles"] = "off"
        else:
            v.pop("roles", None)
        return "деревня «%s»: %s" % (v.get("name"), "жители как игроки, без распорядка" if pilot else "с распорядком, как прежде")
    out = village._change(data, fn)
    _CACHE.clear()
    return out


if __name__ == "__main__":
    sys.exit(main())
