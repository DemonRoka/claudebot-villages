"""Смотритель (overseer) of the village bots, first in WATCH-ONLY mode (claudebot/LIFE.md, 12.10).

Layers: the mod, the routine and the think tree do the work; each villager has a small Haiku agent (brains.py). The
overseer looks at the whole village every 30–60 minutes from the files alone, and only when something wants a mind —
a loop, a stuck body, a broken mechanism, spend for nothing — wakes a bigger model (Sonnet) ONCE to judge. It writes
down the model's suggestions (admin commands it WOULD run) and queues real bugs for an engineer (a Claude/Codex session
a person starts from brief()). It acts on nothing: no orders to the game, no files outside its own folder.

Its files in the server's data folder:
  claudebots/overseer.json              settings {"on", "mode", "model", "intervalMin", "budgetDayUsd"}
  claudebots/overseer/log.jsonl         each look: quiet | same | budget | model | error, its summary, suggestions, cost
  claudebots/overseer/engineer.jsonl    the engineer's queue, one item per line, merged by title + bots
  claudebots/overseer/last-report.txt   the last report it saw;  watch.json — where each bot stood, since when
  claudebots/overseer/trace.jsonl       each bot's position every ~20 s while it is on (efficiency.py: «на ходу»)
  claudebots/overseer/inbox.jsonl       players' words to the overseer, written by the MOD (12.10): a line in the game chat
                                        starting «Смотритель, …» / «@смотритель …» or `/смотритель …` (`/watch …`) is
                                        taken from the chat (no bot hears it), answered to that player alone and appended
                                        here {"t", "player", "uid", "text", "pos", "via"}. Every tick() — on or off —
                                        records new lines as engineer items with source "player" (inbox.cursor.json keeps
                                        the place); a new one makes the next look notable.

The report starts with the purpose of each village (village.py) and gives each bot a line of its efficiency over 2 h
(efficiency.py: walking, trips to the stores, the bag); in a village whose purpose measures efficiency, what stands out
there («‼») is notable («ineff»).

    python claudebot/overseer.py [--data PATH] report [--window MIN]    what it sees now (no model)
    python claudebot/overseer.py [--data PATH] status | queue | brief
    python claudebot/overseer.py [--data PATH] set on=true intervalMin=45 model=sonnet budgetDayUsd=1
    python claudebot/overseer.py [--data PATH] resolve e3 'что сделано'
    python claudebot/overseer.py [--data PATH] look        one look now: wakes the model if something is notable (costs)
    python claudebot/overseer.py [--data PATH] inbox       take the players' new words now (the panel's tick does it too)
"""
import difflib
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import problems  # noqa: E402  (short(): a message without the bag dump the mod appends)
import agent_cost  # noqa: E402  (kind_of(): what woke an agent's turn)
import jsonio  # noqa: E402
import efficiency  # noqa: E402  (each bot's walking, trips to the stores, bag — judged against the village's purpose)

SYSTEM_FILE = os.path.join(HERE, "OVERSEER.md")
DEFAULTS = {"on": False, "mode": "watch", "model": "sonnet", "intervalMin": 45, "budgetDayUsd": 1.0}
# "act" (17.10): the overseer helps by itself through overseer_act.py (hint, pause, unstuck, stop, skip,
# takeover); "watch": suggestions are only written down. A budget of null/0 in act mode means no cap.
MODES = ("watch", "act")
ACT_TURNS = 30                  # tool steps of one acting look
ACT_TIMEOUT = 900               # seconds an acting look may take
PROBE_MIN = 5                   # between looks the code (no model) checks this often whether a new trouble appeared
ACT_WRAPPER = """import os, subprocess, sys
os.environ["CLAUDEBOT_DATA"] = {data!r}
sys.exit(subprocess.call([sys.executable, {script!r}] + sys.argv[1:]))
"""
RUN_BUDGET = 0.3                # dollars one look may spend at most (the CLI stops it beyond)
RUN_TIMEOUT = 240               # seconds for the model's answer
REPORT_CHARS = 3400             # the report is kept to about this many characters: it goes into every model run
                                # (3200 until 12.10: a flagged «не дошёл ×N из M» squeezed the deeds' names out)
LOOP_N = 3                      # the same failure this many times in the window: a loop
BURST_N = 10                    # a failure normal by itself (nothing ripe, the area loading, busy): a loop from this many
MANY_FAILS = 8                  # this many failures of one bot in the window, of any kinds: notable
STUCK_MIN = 10                  # stood within 2 m this long while «no path» kept coming back: stuck
SAME_HOURS = 3                  # the same notable things as at the last model run, within this time: no new model run
AGENT_HOURLY = 40               # brains.HOURLY_LIMIT: an agent this close to it (×0.75) burns turns
TAIL_BYTES = 1_500_000          # how much of a big events file is read back
STALE_STATE = 60                # a bot's state older than this: the server is not writing it (down, or the bot gone)
EFF_WINDOW_H = 2.0              # hours of each bot's efficiency in the report (efficiency.py; the look's window is too short)
TRACE_MAX = 2_000_000           # the trace of positions (efficiency «на ходу») is cut to its last half beyond this size
NEAR_M = 32                     # bots this close to a player who wrote to the overseer are «рядом» in his item
NEAR_FRESH = 600                # ...counted only for a report this fresh (seconds): later, who stands there now says nothing
PLAYER_REPORTS = 10             # a player item keeps this many of its reports (each repeat of the same trouble)
VIA_RU = {"chat": "чат", "command": "команда", "admin": "из уголка", "panel": "из уголка"}     # how the words came
CHAT_LINES = 50                 # «Чат с прошлого осмотра»: at most this many lines (the newest) ...
CHAT_CHARS = 3500               # ... and about this many characters ...
CHAT_LINE = 170                 # ... each line cut to this
CHAT_BACK_H = 6                 # ... never from further back than this (hours), however long ago the last model look was
SIGNAL_BACK_H = 24              # ... a ⚑ line (below) from as far back as this, when no model look has read it yet
# ⚑ in the chat (13.10: «наблюдатель должен перечитывать и чат, и если там что-то такое возникает, должен
# записывать это для правок»): Аве asked the player for a point of a meadow and to be led out of the base, said «цифру
# 64 забываю» and left the plan at 64, reported the barn's hay from days-old memory. A player putting a bot right, or a
# bot asking a player for what its own skills could find, is where such slips show; these lines go to the model first.
FIX_WORDS = re.compile(r"\b(?:сам|сама|сами|самой|самому|самостоятельно|почему|зачем|я же|ты же|должен|должна|должны|"
                       r"нужно было|надо было|не так|неправильно|ошибк\w*|мало|забывай|забудь|затирай|не надо|хватит|"
                       r"опять|снова|не то|не туда|не там|перепута\w*|кажется)\b", re.I)
ASK_WORDS = re.compile(r"\b(?:укажи|покажи|выведи|подскажи|дай точку|дай координаты|скажи,? где|скажи,? куда|"
                       r"положи пустую|если скажешь|где луг|не могу найти|не нашла|не нашёл|не нашел|пути нет|нет пути|"
                       r"не нахожу|не найду)\b", re.I)
# ⚑ «skill»: a bot telling it cannot do a thing — no such skill or order (13.10 Михаил to the player: «у меня нет умения
# вешать предметы на стены… в списке умений его нет… если его добавят в мод, сделаю»; the mod could, the agent's list did
# not say so). Such a line goes to the engineer's queue at once, with no model (its day's budget may be spent).
SKILL_WORDS = re.compile(r"(?:нет (?:такого |этого |нужного )?(?:умения|приказа|навыка)|не умею|не обучен\w*|"
                         r"в списке (?:умений|приказов)\b[^.]{0,30}\bнет|если (?:его|это|такое|её) добав\w+|"
                         r"моими приказами)", re.I)
QUEUE_SHOWN = 12                # open items the model sees (and may rewrite, merge, close) at a look
HELP_MOVED = 8                  # a resident who called for help and is this far off the spot now has moved on (e342)
EVIDENCE_MAX = 2000             # an item's evidence grows with the model's additions up to this (the oldest part goes)
ADMIN = os.path.join(HERE, "admin")               # chatfeed.py: the panel's merged game chat
# how the mod gave a line to its addressee (chatfeed «how»), as the panel's «Чат» marks it
CHAT_HOW = {"named": "%s", "near": "%s · рядом", "talk": "%s · собеседник", "nearest": "%s · ближайший",
            "only": "%s · один в мире", "group": "всем ботам", "guess": "%s?", "tab": "%s 🔒 лично", "panel": "%s (из уголка)",
            # e216: a letter to one not in the game, not delivered yet; and the same letter given when they came
            "letter": "%s ✉ письмо (нет в игре, ещё не доставлено)", "given": "%s ✉ письмо отдано при входе"}
WHO = {"r": "р", "a": "а", "c": "п", "p": "п", "m": "х", "t": "т", "d": "д"}
REASONS = (("no_path", r"no path|cannot get closer|keeps walking away|stuck on the way|could not reach|cannot reach|"
                       r"out of (?:my )?reach|caught on the way"),
           ("not_loaded", r"not loaded|loading it now|ask again in a few seconds"),
           ("busy", r"^not idle|another order is already running"),
           ("restart", r"server restarted"),
           ("no_item", r"no matching items|not enough|missing|nothing to|nothing ripe|have no |no container|ran out|"
                       r"no such player"),
           ("blocked", r"blocked|covered|occupied|in the way"),
           ("hazard", r"\bdied\b|on fire|lava|drown|too hot"))
BENIGN = re.compile(r"nothing ripe|nothing to (?:forage|harvest|eat|do|sow|pick)|^not idle|another order is already "
                    r"running|server restarted|were there already|not loaded|loading it now|"
                    r"while the server was down|сервер не отвечает", re.I)    # e392: given while the server lay
TOKEN_KEYS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")


# ---- small helpers ----

def hm(t):
    return time.strftime("%H:%M", time.localtime(t or time.time()))


def _hash(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def clean(msg, n=400):
    """A mod message without the bag dump it appends (problems.short)."""
    return problems.short(msg, n)


NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
REASON_RU = {"no_path": "нет пути", "not_loaded": "не загружено", "no_item": "нехватка", "blocked": "преграда",
             "hazard": "опасность", "busy": "занят", "restart": "перезапуск"}


def norm(msg):
    """The shape of a failure: the same failure at other places or counts is the same (numbers become #)."""
    return re.sub(r"\s+", " ", NUMBER.sub("#", clean(msg).lower())).strip()[:90]


def place(msg):
    """A failure with its place kept (fractions dropped): several bots stopped at the SAME spot is one mechanism."""
    return re.sub(r"\s+", " ", re.sub(r"(\d+)\.\d+", r"\1", clean(msg).lower())).strip()[:90]


ARRIVED = re.compile(r"^arrived at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)")
PINGPONG_N = 8                  # walks that each «arrived», between the same two places, in a row: a loop of successes
PINGPONG_APART, PINGPONG_NEAR = 8, 4


def pingpong(arrivals):
    """(n, a, b) for the last run of walks that went back and forth between two places — each «done», so no failure shows
    it (e490, 25.10 15:14–15:24 Горазд: «вернуться на базу: сумка полна» and «подойти к центру чанка» ~40 times, the
    report «ничего — всё спокойно») — or None. arrivals: [[x, z], …] in order."""
    if len(arrivals) < PINGPONG_N:
        return None
    a, b = arrivals[-2], arrivals[-1]
    if math.dist(a, b) < PINGPONG_APART:
        return None
    n = 0
    for i in range(len(arrivals)-1, -1, -1):
        want = b if (len(arrivals)-1-i) % 2 == 0 else a
        if math.dist(arrivals[i], want) > PINGPONG_NEAR:
            break
        n += 1
    return (n, a, b) if n >= PINGPONG_N else None


def reason_of(e):
    if e.get("reason"):                 # the mod's own (LIFE.md: no_path, not_loaded, no_item, busy, hazard, blocked)
        return str(e["reason"])
    msg = str(e.get("msg") or "")
    for name, rx in REASONS:
        if re.search(rx, msg, re.I):
            return name
    return "other"


def who_of(oid):
    return WHO.get(str(oid or "")[:1], "?")


def cut(text, n):
    text = str(text or "").replace("\n", " ").strip()
    return text if len(text) <= n else text[:n - 1] + "…"


def _tail_lines(path, max_bytes):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            start = max(0, size - max_bytes)
            f.seek(start)
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    return lines[1:] if start > 0 else lines


def read_jsonl(path, since=None, until=None, max_bytes=TAIL_BYTES):
    """Records of a .jsonl file (its tail) with t in [since, until]."""
    out = []
    for e in jsonio.tail(path, size=max_bytes, kind=dict):
        try:
            t = float(e.get("t") or 0)
        except (TypeError, ValueError):
            t = 0
        if (since is not None and t < since) or (until is not None and t > until):
            continue
        out.append(e)
    return out


def write_atomic(path, text):
    jsonio.write_text(path, text)


def clean_env():
    """As brains.clean_env: without the variables of a Claude Code session this may run in."""
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("CLAUDE_CODE_") or k.startswith("CLAUDE_AGENT_") or k in
                   ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_PREVIEW_CLASSIFIER_FLOOR", "ANTHROPIC_BASE_URL"))}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def find_cli():
    """claude.exe found as the agents find it (brains.find_claude: CLAUDE_CLI, PATH, the Claude app)."""
    try:
        import brains
        return brains.find_claude()
    except Exception:      # noqa: BLE001 — a broken brains.py must not stop the overseer
        import shutil
        return os.environ.get("CLAUDE_CLI") if os.path.isfile(os.environ.get("CLAUDE_CLI") or "") else shutil.which("claude")


def _coerce(key, value):
    if key == "on":
        if isinstance(value, bool):
            return value
        v = str(value).strip().lower()
        if v in ("1", "true", "yes", "on", "да", "вкл"):
            return True
        if v in ("0", "false", "no", "off", "нет", "выкл", ""):
            return False
        raise ValueError("on — да или нет (true/false)")
    if key == "mode":
        v = str(value).strip().lower()
        if v not in MODES:
            raise ValueError("режим — watch (только советует) или act (помогает сам)")
        return v
    if key == "model":
        v = str(value).strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-\[\]]{1,60}", v):
            raise ValueError("model — haiku, sonnet, opus или полное имя модели")
        return v
    if key == "intervalMin":
        try:
            v = int(float(value))
        except (TypeError, ValueError):
            raise ValueError("intervalMin — минуты, от 10 до 720")
        if not 10 <= v <= 720:
            raise ValueError("intervalMin — от 10 до 720 минут")
        return v
    if key == "budgetDayUsd":
        if value is None or str(value).strip().lower() in ("none", "null", "нет", "-", ""):
            return None                 # no cap (17.10: «бюджета нет»)
        try:
            v = float(str(value).replace(",", ".").lstrip("$"))
        except (TypeError, ValueError):
            raise ValueError("budgetDayUsd — доллары в день, например 1 или 0.5")
        if not 0 <= v <= 50:
            raise ValueError("budgetDayUsd — от 0 до 50 долларов в день")
        return round(v, 4)
    raise ValueError("нет такой настройки: %s" % key)


def parse_answer(text):
    """The model's JSON ({summary, suggestions, engineer}) out of its answer (fences and words around it forgiven);
    None when there is none."""
    t = str(text or "").strip()
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        obj = json.loads(t[i:j + 1])
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    sugg = []
    for s in obj.get("suggestions") or []:
        if isinstance(s, dict) and str(s.get("action") or "").strip():
            sugg.append({"bot": cut(s.get("bot"), 40), "action": cut(s.get("action"), 300), "why": cut(s.get("why"), 300)})
    eng = []
    for e in obj.get("engineer") or []:
        if not isinstance(e, dict) or not str(e.get("title") or "").strip():
            continue
        bots = e.get("bots") or []
        bots = [bots] if isinstance(bots, str) else bots if isinstance(bots, list) else []
        eng.append({"title": cut(e.get("title"), 160), "bots": [cut(b, 40) for b in bots if str(b or "").strip()][:8],
                    "evidence": str(e.get("evidence") or "").strip()[:1500]})
    # The review of the open queue (12.10, optional: an older answer without it is as good as ever):
    # [{"id": "eN", "title": "…", "evidence_add": "…", "merge_into": "eM", "close": "почему"}], every field but id optional.
    ops = []
    for q in obj.get("queue") or [] if isinstance(obj.get("queue"), list) else []:
        if not isinstance(q, dict) or not re.fullmatch(r"e\d+", str(q.get("id") or "").strip()):
            continue
        op = {"id": str(q["id"]).strip()}
        if str(q.get("title") or "").strip():
            op["title"] = cut(q["title"], 160)
        if str(q.get("evidence_add") or "").strip():
            op["evidence_add"] = str(q["evidence_add"]).strip()[:1000]
        if re.fullmatch(r"e\d+", str(q.get("merge_into") or "").strip()) and str(q["merge_into"]).strip() != op["id"]:
            op["merge_into"] = str(q["merge_into"]).strip()
        if q.get("close"):
            op["close"] = cut(q["close"] if isinstance(q["close"], str) else "(без объяснения)", 300)
        if len(op) > 1:
            ops.append(op)
    return {"summary": cut(obj.get("summary"), 600), "suggestions": sugg[:5], "engineer": eng[:5], "queue": ops[:20]}


def chat_line(m, n=CHAT_LINE):
    """A message of the merged chat (claudebot/admin/chatfeed.py) as one line: «10:43 the player → Ждана · рядом, Тихон?: текст»;
    m["times"] > 1 — the same words sent to several at once («→ Гордей, Добрыня 🔒 лично ×2»)."""
    to, tabs, back, named = [], [], [], []
    for x in m.get("to") or []:
        how = x.get("how")
        if how == "reply":
            back.append(str(x.get("n")))
        elif how == "mention":
            named.append(str(x.get("n")))
        elif how == "tab":
            tabs.append(str(x.get("n")))
        elif how == "place":            # its place's chat: every resident and player of it reads it — one mark below
            continue
        else:
            fmt = CHAT_HOW.get(how, "%s")
            to.append(fmt % x.get("n") if "%s" in fmt else fmt)
    if m.get("room"):
        room = str(m["room"])
        to.insert(0, "💬 чат %s" % ("базы" if room == "base" else "деревни %s" % room))
    if tabs:
        to.append(", ".join(dict.fromkeys(tabs)) + " 🔒 лично")
    elif m.get("tab") and not to and not back:
        to.append("🔒 лично")
    mark = ((" → " + ", ".join(to) if to else "") + (" ↩ " + ", ".join(back) if back else "")
            + (" (упомянут %s)" % ", ".join(named) if named else "")) or (" (вслух)" if m.get("aloud") else "")
    done = "; ".join("%s сразу: %s" % (d.get("b"), d.get("say") or d.get("w")) for d in m.get("done") or [])
    head = "%s %s%s%s%s: " % (hm(m.get("t")), m.get("a") or "?", " [уголок]" if m.get("own") else "", mark,
                              " ×%d" % m["times"] if int(m.get("times") or 1) > 1 else "")
    text = " ".join(str(m.get("text") or "").split())
    return cut(head + text + (" {%s}" % done if done else ""), n)


NOTABLE_KINDS = (("player", "игроки пишут смотрителю"),
                 ("fileerr", "ошибки кода"), ("rterr", "ошибка распорядка"), ("moderr", "ошибка мода"),
                 ("treeerr", "сломана проверка дерева"), ("server", "ошибки сервера"), ("stuck", "застревание"),
                 ("death", "смерть"), ("starve", "голод"), ("cross", "общая беда"), ("loop", "петли"),
                 ("agentlimit", "агент упёрся в лимит"), ("agentfail", "ходы агента не выходят"),
                 ("denied", "отклонены команды"), ("agentburn", "агент жжёт ходы"), ("handleloop", "ниточка отказывает"),
                 ("many", "много неудач"), ("ineff", "мимо цели «эффективность»"))


def overview(notable):
    """The notable things in one line, by kind and bot: «Заметно: застревание — Аве; петли — Ждана ×3, Клод ×2; …»."""
    if not notable:
        return "Заметно: ничего — всё спокойно."
    parts = []
    for kind, label in NOTABLE_KINDS:
        items = [n for n in notable if n[0].split("|")[0] == kind]
        if not items:
            continue
        if kind in ("cross", "server"):
            parts.append("; ".join(d for _, d, _ in items[:3]))
            continue
        names = {}
        for _, _, who in items:
            names[who] = names.get(who, 0) + 1
        parts.append("%s — %s" % (label, ", ".join("%s%s" % (w, " ×%d" % c if c > 1 else "") for w, c in names.items())))
    return "Заметно (%d): %s" % (len(notable), "; ".join(parts))


def _letters(text):
    return " ".join(re.sub(r"[^a-zа-я0-9]+", " ", str(text or "").lower().replace("ё", "е")).split())


def similar(a, b):
    """Two words of one player about the same trouble: the same letters, one inside the other, close as strings, or
    the shorter one's words nearly all in the other (stems of 4 letters: «горн»/«горна», «полный»/«полного»):
    «кузнец кладёт полный горн угля, хотя куёт одну вещь» ~ «кузнец опять кладёт полный горн угля»."""
    na, nb = _letters(a), _letters(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long_ = sorted((na, nb), key=len)
    if len(short) >= 12 and short in long_:
        return True
    if difflib.SequenceMatcher(None, na, nb).ratio() >= 0.85:      # (lower, «Ждана застряла у бассейна» ~ «…у склада»)
        return True
    wa, wb = ({w[:4] for w in s.split() if len(w) >= 3} for s in (na, nb))
    return min(len(wa), len(wb)) >= 2 and len(wa & wb) / min(len(wa), len(wb)) >= 0.8


def item_key(title, bots):
    """The same trouble at the engineer's: the title's words (no digits, no punctuation, any case) and the bots."""
    t = str(title or "").lower().replace("ё", "е")
    t = " ".join(re.sub(r"[^a-zа-я]+", " ", t).split())
    b = ",".join(sorted({str(x).strip().lower().replace("ё", "е") for x in bots or [] if str(x).strip()}))
    return _hash(t + "|" + b)


# ---- the overseer ----

class Overseer:
    def __init__(self, data, cli=None, chat=None):
        self.data = data
        self.cli = cli                              # path to claude.exe, a .py stand-in, or an argv list; None: find it
        self._chat = chat                           # the merged game chat (claudebot/admin/chatfeed.ChatFeed or alike: .since());
        self._chat_retry, self._chat_err = 0, None  # None: its own ChatFeed of this data folder, made when first needed
        self.dir = os.path.join(data, "claudebots", "overseer")
        self.cfg_path = os.path.join(data, "claudebots", "overseer.json")
        self.log_path = os.path.join(self.dir, "log.jsonl")
        self.queue_path = os.path.join(self.dir, "engineer.jsonl")
        self.done_path = os.path.join(self.dir, "engineer-done.jsonl")      # resolved items moved out of the queue (clear)
        self.inbox_path = os.path.join(self.dir, "inbox.jsonl")              # players' words, written by the mod
        self.cursor_path = os.path.join(self.dir, "inbox.cursor.json")       # how far it has been read
        self.lock = threading.Lock()                # one look at a time in this process (a run lock across processes)
        self.qlock = threading.Lock()               # the engineer's queue file
        self.thread = None
        self.error = None
        self.last_look = None                       # when the last look began (the log keeps it across restarts)
        self.watch = ctl.read_json(os.path.join(self.dir, "watch.json")) or {}
        self.watch_saved = 0
        self._cache = {}

    # ---- settings ----

    def config(self):
        cfg = dict(DEFAULTS)
        raw = ctl.read_json(self.cfg_path)
        if isinstance(raw, dict):
            for k in DEFAULTS:
                if k in raw:
                    try:
                        cfg[k] = _coerce(k, raw[k])
                    except ValueError:
                        pass
            if raw.get("cli"):
                cfg["cli"] = raw["cli"]
        return cfg

    def set(self, **fields):
        """Changes the settings (claudebots/overseer.json); one Russian line back."""
        raw = ctl.read_json(self.cfg_path)
        raw = dict(raw) if isinstance(raw, dict) else {}
        for k, v in fields.items():
            if k not in DEFAULTS:
                return "нельзя: у смотрителя нет настройки «%s» (есть: %s)" % (k, ", ".join(DEFAULTS))
            try:
                raw[k] = _coerce(k, v)
            except ValueError as ex:
                return "нельзя: %s" % ex
        for k, v in DEFAULTS.items():
            raw.setdefault(k, v)
        jsonio.write(self.cfg_path, raw, indent=1)
        return self.describe(self.config())

    @staticmethod
    def describe(cfg):
        cap = cfg.get("budgetDayUsd")
        what = "раз в %d мин и сразу по просьбе жителя или новой беде, модель %s, %s" % (
            cfg["intervalMin"], cfg["model"], "без бюджета" if cap is None else "до $%.2f в день" % cap)
        if cfg["on"]:
            return "смотритель включён: %s; %s" % (what, "помогает сам (act.py)" if cfg.get("mode") == "act"
                                                   else "только наблюдает и советует")
        return "смотритель выключен (%s)" % what

    # ---- the log ----

    def _cached(self, path, loader):
        try:
            st = os.stat(path)
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            return loader(None)
        got = self._cache.get(path)
        if got and got[0] == stamp:
            return got[1]
        value = loader(path)
        self._cache[path] = (stamp, value)
        return value

    def entries(self):
        """The overseer's own looks (log.jsonl, its tail)."""
        return self._cached(self.log_path, lambda p: read_jsonl(p, max_bytes=600_000) if p else [])

    def _log(self, rec):
        jsonio.append_line(self.log_path, rec)
        return rec

    def spent_day(self, now=None):
        now = time.time() if now is None else now
        midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
        return sum(float(e.get("cost") or 0) for e in self.entries() if midnight <= float(e.get("t") or 0) <= now + 1)

    def _last_model(self):
        return next((e for e in reversed(self.entries()) if e.get("kind") == "model"), None)

    def next_look(self, cfg=None, now=None):
        cfg = cfg or self.config()
        es = [e for e in self.entries() if e.get("kind") != "off"]      # «off» rows are no look
        last = max(self.last_look or 0, float(es[-1].get("t") or 0) if es else 0)
        if not last:
            return time.time() if now is None else now
        return last + cfg["intervalMin"] * 60

    # ---- the panel's clock ----

    def tick(self, now=None):
        """Every 30 s from the panel's thread: decides itself whether it is time to look; never raises, returns at once
        (the look and the model run in a thread of their own)."""
        try:
            now = time.time() if now is None else now
            self.take_inbox(now)                # players' words: recorded whether the overseer is on or not
            cfg = self.config()
            if not cfg["on"]:
                return
            self._track(now)
            if self.busy():
                return
            if getattr(self, "again_at", 0) and now >= self.again_at:
                self.again_at = 0               # the last look hit a spent subscription: again under the next one
                self._start(now, cfg, force=True)
                return
            helps = self.take_help(now)
            if helps:                           # a resident asked for help (bot.py смотритель '…'): look now
                self._start(now, cfg, force=True)
                return
            if now >= self.next_look(cfg, now):
                self._start(now, cfg, force=False)
                return
            if now - getattr(self, "probe_at", 0) >= PROBE_MIN * 60:
                self.probe_at = now             # a new trouble between looks (a loop, stuck, errors): look now
                _, notable, _ = self._build(now, cfg["intervalMin"], {})
                sig = _hash("\n".join(sorted(n[0] for n in notable)))
                last = self._last_model()
                if notable and (not last or last.get("sig") != sig):
                    self._start(now, cfg, force=False)
        except Exception as ex:      # noqa: BLE001
            self.error = "%s: %s" % (type(ex).__name__, ex)

    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def wait(self, timeout=None):
        t = self.thread
        if t is not None:
            t.join(timeout)
        return not self.busy()

    def look_now(self, wait=True, now=None):
        """One look now, on or off, whatever the interval and the «same as last time» rule (the budget still holds).
        The last log entry, or "busy" while another look runs."""
        now = time.time() if now is None else now
        if not self._start(now, self.config(), force=True):
            return "busy"
        if wait:
            self.wait(RUN_TIMEOUT + 30)
            es = self.entries()
            return es[-1] if es else None
        return "started"

    def _start(self, now, cfg, force):
        with self.lock:
            if self.busy():
                return False
            self.last_look = now
            self.thread = threading.Thread(target=self._look, args=(now, cfg, force), daemon=True,
                                           name="claudebot-overseer")
            self.thread.start()
            return True

    # ---- a look ----

    def _runlock(self, now):
        """A lock file in its folder: a look of another process (the CLI's look while the panel's runs) waits its turn."""
        os.makedirs(self.dir, exist_ok=True)
        path = os.path.join(self.dir, "run.lock")
        for _ in range(2):
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write("%d %.0f" % (os.getpid(), now))
                return path
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(path) > RUN_TIMEOUT + 120:
                        os.remove(path)         # left by a look that died
                        continue
                except OSError:
                    continue
                return None
        return None

    def _look(self, now, cfg, force):
        lock = self._runlock(now)
        if not lock:
            return
        rec = {"t": round(now, 1)}
        try:
            info = {}
            if self._bots(everyone=True) and not self._bots():      # every resident's village has him switched off
                rec.update(kind="quiet", model=None, cost=0, summary="всё спокойно: смотритель выключен для всех деревень")
                self.error = None
                return self._log(rec)
            text, notable, facts = self._build(now, cfg["intervalMin"], info)
            self._skill_items(info.get("skills"), now)     # «не умею»: to the queue at once, model or no model
            chat_new = int(info.get("chatNew") or 0)       # chat the model has not read: a reason to look by itself
            write_atomic(os.path.join(self.dir, "last-report.txt"), text)
            sig = _hash("\n".join(sorted(n[0] for n in notable)))
            rec.update(reportHash=_hash(text), reportSize=len(text), sig=sig, notable=[n[1] for n in notable][:12],
                       model=None, cost=0, chatNew=chat_new)
            if not notable and not chat_new:
                rec.update(kind="quiet", summary="всё спокойно: " + facts)
                self.error = None
                return self._log(rec)
            last = self._last_model()
            if (not force and not chat_new and last and last.get("sig") == sig
                    and now - float(last.get("t") or 0) < SAME_HOURS * 3600):
                rec.update(kind="same", summary="то же, что в %s: %s" % (hm(last.get("t")), cut(last.get("summary"), 300)))
                return self._log(rec)
            spent = self.spent_day(now)
            if cfg.get("budgetDayUsd") is not None and spent >= cfg["budgetDayUsd"]:
                rec.update(kind="budget", summary="бюджет на сегодня исчерпан ($%.3f из $%.2f), модель не будил; %s%s"
                           % (spent, cfg["budgetDayUsd"], cut(overview(notable), 300),
                              "; новых строк чата: %d" % chat_new if chat_new else ""))
                return self._log(rec)
            out, sec = self._ask(text, cfg)
            answer = str(out.get("result") or "")
            usage = out.get("usage") or {}
            rec.update(model=cfg["model"], cost=round(float(out.get("total_cost_usd") or 0), 6), sec=round(sec, 1),
                       turns=out.get("num_turns"))
            if usage:
                rec["tokens"] = {k: usage.get(k) for k in TOKEN_KEYS}
            ans = None if out.get("is_error") else parse_answer(answer)
            if ans is None:
                rec.update(kind="error", summary="ответ модели не разобран: " + cut(answer, 300))
                self.error = rec["summary"]
                return self._log(rec)
            rec.update(kind="model", summary=ans["summary"] or "(без сводки)", suggestions=ans["suggestions"],
                       engineer=[e["title"] for e in ans["engineer"]])
            rec["engineerIds"] = self._merge(ans["engineer"], now)
            done = self.review_queue(ans.get("queue") or [], now)   # its rewrite of the queue: titles, evidence, merges
            if done:
                rec["queueOps"] = done
            self._mark_seen([n[0] for n in notable], now)      # the players' words it judged
            self.error = None
            return self._log(rec)
        except Exception as ex:      # noqa: BLE001 — a look that broke is logged, the panel goes on
            self.error = "%s: %s" % (type(ex).__name__, ex)
            rec.update(kind="error", summary="ошибка смотрителя: " + cut(self.error, 300))
            try:
                return self._log(rec)
            except OSError:
                return rec
        finally:
            try:
                os.remove(lock)
            except OSError:
                pass

    def _cli_argv(self, cfg):
        cli = self.cli or cfg.get("cli") or find_cli()
        if not cli:
            raise RuntimeError("не найден claude.exe (CLAUDE_CLI, PATH или приложение Claude)")
        if isinstance(cli, (list, tuple)):
            return [str(c) for c in cli]
        if str(cli).lower().endswith(".py"):
            return [sys.executable, str(cli)]
        return [str(cli)]

    def _prompt(self, report, act=False):
        lines = ["Отчёт кода о деревне ботов (собран без модели):", "", report, ""]
        helps = getattr(self, "pending_help", None) or []
        if helps:
            lines.append("ПРОСЬБЫ О ПОМОЩИ от жителей (разберись с каждой первой):")
            lines += ["- %s %s (бот %s): %s%s" % (hm(h.get("t")), h.get("name"), h.get("bot"), cut(h.get("text"), 300),
                                                  self._help_since(h)) for h in helps]
            lines.append("")
            self.pending_help = []
        if act:
            lines.append("Режим «act»: ты можешь помогать сам — python act.py (список команд: python act.py). Сначала "
                         "посмотри (act.py bot N), потом самое маленькое действие, которое поможет. Что сделал — в summary.")
        open_items = [it for it in self.queue() if it.get("state") != "resolved"][:QUEUE_SHOWN]
        if open_items:
            lines.append("Открытая очередь инженеру (та же беда — тот же заголовок дословно; пересмотри её — поле queue):")
            lines += ["- %s «%s» (%s) ×%d, последний раз %s; улики: %s" % (
                it.get("id"), it["title"], "от игрока %s" % it.get("player") if it.get("source") == "player"
                else ", ".join(it.get("bots") or []) or "—", it.get("count", 1),
                time.strftime("%d.%m %H:%M", time.localtime(float(it.get("last") or it.get("t") or 0))),
                cut((it.get("evidence") or "—").split("\n+ ")[-1], 160)) for it in open_items]
        else:
            lines.append("Очередь инженеру пуста.")
        lines.append("Ответь только JSON по схеме из инструкции.")
        return "\n".join(lines)

    def _ask(self, report, cfg):
        """The model once, as brains.py runs an agent's turn. In "watch" mode with no tools at all (it only reads the
        report); in "act" mode it may run only act.py (overseer_act.py: look at a resident, hint, pause, unstuck, stop,
        skip, takeover) and has no spend cap."""
        os.makedirs(self.dir, exist_ok=True)
        act = cfg.get("mode") == "act"
        if act:
            with open(os.path.join(self.dir, "act.py"), "w", encoding="utf-8") as f:
                f.write(ACT_WRAPPER.format(data=self.data, script=os.path.join(HERE, "overseer_act.py")))
            cmd = self._cli_argv(cfg) + [
                "-p", "--model", cfg["model"], "--output-format", "json", "--tools", "Bash",
                "--allowedTools", "Bash(python act.py *)", "--permission-mode", "dontAsk",
                "--system-prompt-file", SYSTEM_FILE, "--max-turns", str(ACT_TURNS), "--no-session-persistence",
                "--strict-mcp-config", "--disable-slash-commands"]
        else:
            # --tools "" leaves no tool at all (CLI help: «Use "" to disable all tools»); dontAsk would refuse one anyway.
            cmd = self._cli_argv(cfg) + [
                "-p", "--model", cfg["model"], "--output-format", "json", "--tools", "", "--permission-mode", "dontAsk",
                "--system-prompt-file", SYSTEM_FILE, "--max-turns", "1", "--no-session-persistence",
                "--strict-mcp-config", "--disable-slash-commands", "--max-budget-usd", "%g" % RUN_BUDGET]
        t0 = time.time()
        import claude_accounts
        acct = claude_accounts.active(self.data)["name"]
        r = claude_accounts.run_cli(cmd, input=self._prompt(report, act), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=self.dir, env=claude_accounts.env(self.data, clean_env()),
                           timeout=ACT_TIMEOUT if act else RUN_TIMEOUT,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if "limit" in (r.stdout or "") and "resets" in (r.stdout or ""):
            import brains
            reset = brains.limit_reset(r.stdout)
            if reset and claude_accounts.limited(self.data, acct, reset, self._cli_argv(cfg)[0]) != acct:
                self.again_at = time.time() + 5     # another subscription is free: look again under it
        try:
            out = claude_accounts.cli_json(r.stdout)
            if not isinstance(out, dict):
                raise ValueError
        except ValueError:
            out = {"is_error": True, "result": (r.stdout or r.stderr or "no answer").strip()[-500:]}
        return out, time.time() - t0

    # ---- what it sees ----

    def report(self, now=None, window_min=None):
        """The compact report (≤ ~3 KB) built without a model: what the overseer sees now."""
        now = time.time() if now is None else now
        text, _, _ = self._build(now, window_min or self.config()["intervalMin"])
        return text

    # ---- the game chat (claudebot/admin/chatfeed.py: the log, the bots' events, who a line was for) ----

    def chatfeed(self):
        """The merged game chat: the one given, or a ChatFeed of its own (it only reads); None while it cannot be had."""
        if self._chat is None and time.time() >= self._chat_retry:
            try:
                if ADMIN not in sys.path:
                    sys.path.append(ADMIN)
                import chatfeed
                self._chat, self._chat_err = chatfeed.ChatFeed(self.data), None
            except Exception as ex:      # noqa: BLE001 — no chat in the report then; another try in 5 min
                self._chat_retry, self._chat_err = time.time() + 300, "%s: %s" % (type(ex).__name__, ex)
        return self._chat

    def chat_since(self, since, now):
        """Messages (not system lines nor announcements) said in (since, now], oldest first."""
        feed = self.chatfeed()
        if feed is None:
            return []
        try:
            # All of it: since() gives the oldest `limit` (2500) first — from 12.10 evening the chat had more, and every
            # look read none of the new lines (chatNew 0 at each look of 13.10 morning).
            msgs = feed.since(0, limit=10 ** 9).get("msgs") or []
        except Exception as ex:      # noqa: BLE001
            self._chat_err = "%s: %s" % (type(ex).__name__, ex)
            return []
        out = [m for m in msgs if isinstance(m, dict) and m.get("kind", "msg") == "msg" and not m.get("ann")
               and isinstance(m.get("t"), (int, float)) and since < m["t"] <= now + 1]
        return sorted(out, key=lambda m: (m.get("s", m["t"]), m.get("o", 0)))

    def _chat_from(self, now, window_min, back_h=CHAT_BACK_H):
        """Where «Чат с прошлого осмотра» starts: the last model look (what the model has not read yet), else the window,
        never further back than back_h (CHAT_BACK_H; SIGNAL_BACK_H for the ⚑ lines)."""
        last = self._last_model()
        start = float(last.get("t") or 0) if last else now - window_min * 60
        return max(start, now - back_h * 3600)

    def _bot_names(self):
        return {str(b.get("name") or "").lower() for b in self._bots()} - {""}

    def signal(self, m, bots=None):
        """⚑: «fix» — a player's line to a bot (or its place's chat) that puts it right («сам», «почему», «мало»,
        «забудь»…); «ask» — a bot asking a player for what its skills might find («укажи точку», «выведи меня», «пути
        нет»). None otherwise. Only a hint for the model: it judges whether a slip of the agent or of the code is behind."""
        bots = self._bot_names() if bots is None else bots
        text = str(m.get("text") or "")
        to = [str(x.get("n") or "").lower() for x in m.get("to") or [] if x.get("how") != "mention"]
        if m.get("own") or not m.get("ab"):          # a player (or the admin from the panel)
            if (any(n in bots for n in to) or m.get("room")) and FIX_WORDS.search(text):
                return "fix"
            return None
        if SKILL_WORDS.search(text):
            return "skill"                  # (to anyone: a skill missing is the engineer's, whoever heard of it)
        # a bot: to a player, in its place's chat (players read it) or aloud — not a word between bots in their tabs
        if (m.get("room") or any(n and n not in bots for n in to) or not to) and ASK_WORDS.search(text):
            return "ask"
        return None

    def _chat_block(self, msgs, start):
        """The chat since `start` in at most CHAT_LINES lines and about CHAT_CHARS characters, in time order. The same
        words of one author to several at once are one line (×N). Over the limit, the ⚑ lines are kept first with the
        bot's line a player put right, then the lines with players (bots answering what was not theirs, a player's request
        forgotten), newest first, then the bots' own talk."""
        if not msgs:
            return []
        rows = []
        for m in msgs:
            prev = rows[-1] if rows else None
            if (prev and prev.get("a") == m.get("a") and prev.get("text") == m.get("text")
                    and abs(float(m["t"]) - float(prev["t"])) <= 60):
                prev["to"] = (prev.get("to") or []) + (m.get("to") or [])
                prev["times"] = int(prev.get("times") or 1) + 1
                continue
            rows.append(dict(m))
        bots = self._bot_names()

        def with_player(m):
            return (m.get("own") or not m.get("ab") or m.get("room")
                    or any(str(x.get("n") or "").lower() not in bots for x in m.get("to") or []))
        flags = [self.signal(m, bots) for m in rows]
        rank = [0 if f else 2 if with_player(m) else 3 for f, m in zip(flags, rows)]
        for i, f in enumerate(flags):            # what the player answered: that bot's last line to him before it
            if f != "fix":
                continue
            to = {str(x.get("n") or "").lower() for x in rows[i].get("to") or []}
            for j in range(i - 1, -1, -1):
                if float(rows[i]["t"]) - float(rows[j]["t"]) > 900:
                    break
                if str(rows[j].get("a") or "").lower() in to and rows[j].get("ab"):
                    rank[j] = min(rank[j], 1)
                    break
        lines = []
        for f, m in zip(flags, rows):
            line = chat_line(m, CHAT_LINE - 2 if f else CHAT_LINE)
            lines.append(line[:6] + "⚑ " + line[6:] if f else line)      # after the time: lines stay in time order
        keep, size = set(), 0
        for level in range(4):       # ⚑, what it answered, the lines with players, the bots' own talk — newest first
            for i in range(len(rows) - 1, -1, -1):
                if i in keep or rank[i] != level:
                    continue
                if len(keep) >= CHAT_LINES or size + len(lines[i]) + 1 > CHAT_CHARS:
                    break
                keep.add(i)
                size += len(lines[i]) + 1
        shown = [lines[i] for i in sorted(keep)]
        marked = sum(1 for f in flags if f)
        head = "Чат с прошлого осмотра (с %s, строк %d%s; → кому, · рядом — без имени, мод отдал ближнему, 🔒 лично — " \
               "во вкладке, ↩ — ответ, ? — догадка, ×N — одно и то же нескольким%s):" % (
                   hm(start), len(msgs), ", показано %d: сначала с игроками (⚑ — первыми), потом свежие строки ботов" % len(shown)
                   if len(shown) < len(rows) else "",
                   "; ⚑ — бот говорит, что не умеет (это уже в очереди инженеру), "
                   "игрок поправил бота или бот просит игрока о том, что, может, найдёт сам: %d" % marked
                   if marked else "")
        return [head] + shown

    def _track(self, now):
        """Where each bot in the world stands and since when it has not moved 2 m (stuck signs); kept in watch.json.
        Each look at the positions also goes to trace.jsonl: efficiency.py reckons from it how much of its time a bot
        was on the move (walking inside work orders too, which the events do not tell)."""
        if now - getattr(self, "track_at", 0) < 20:
            return
        self.track_at = now
        seen = {}
        for e in self._bots():
            s = self._state(e)
            b = s.get("bot") or {}
            pos = b.get("pos")
            if not pos or now - float(s.get("ts") or 0) > STALE_STATE:
                continue
            seen[str(e["id"])] = [round(float(x), 1) for x in pos]
            w = self.watch.get(str(e["id"]))
            if not w or not w.get("pos") or math.dist([w["pos"][0], w["pos"][-1]], [pos[0], pos[-1]]) > 2 \
                    or abs(w["pos"][1] - pos[1]) > 2:
                w = self.watch[str(e["id"])] = {"pos": [round(x, 1) for x in pos], "since": round(now, 1)}
            w["at"] = round(now, 1)
        if seen:
            self._trace(now, seen)
        if now - self.watch_saved > 120:
            self.watch_saved = now
            try:
                jsonio.write(os.path.join(self.dir, "watch.json"), self.watch, ensure_ascii=True)
            except OSError:
                pass

    def _trace(self, now, seen):
        """One line of positions {"t", "b": {id: [x, y, z]}}; past TRACE_MAX the file keeps its newer half."""
        path = efficiency.trace_path(self.data)
        try:
            jsonio.append_line(path, json.dumps({"t": round(now, 1), "b": seen}, separators=(",", ":")))
            if os.path.getsize(path) > TRACE_MAX:
                write_atomic(path, "\n".join(_tail_lines(path, TRACE_MAX // 2)) + "\n")
        except OSError:
            pass

    def _off_bot_ids(self):
        """Ids (as text) of residents of villages whose overseer is switched off (22.11.2026: системные агенты деревни).
        A resident with no village is never here. Kept 30 s, keyed by the board file's stamp (it is asked on every _bots)."""
        try:
            st = os.stat(os.path.join(self.data, "claudebots", "village.json"))
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
        got = getattr(self, "_off_cache", None)
        if got and got[0] == stamp and time.time() - got[1] < 30:
            return got[2]
        try:
            import village
            b = village.load(self.data)
            off = {v["id"] for v in b.get("villages") or [] if not village._agent_flag(v, "overseer")}
            ids = {str(k) for k, m in b["members"].items() if village.is_bot_key(k) and village._vid(b, m) in off} if off else set()
        except Exception:      # noqa: BLE001 — no board: nobody is left out
            ids = set()
        self._off_cache = (stamp, time.time(), ids)
        return ids

    def _bots(self, everyone=False):
        """The residents it watches: every bot but those of a village that has switched the overseer off."""
        d = ctl.read_json(os.path.join(self.data, "claudebots", "bots.json")) or {}
        bots = [b for b in d.get("bots") or [] if isinstance(b, dict) and b.get("id") is not None and not b.get("removing")]
        if everyone:
            return bots
        off = self._off_bot_ids()
        return [b for b in bots if str(b.get("id")) not in off] if off else bots

    def _state(self, e):
        path = e.get("state") or "claudebots/%s/state.json" % e["id"]
        return ctl.read_json(os.path.join(self.data, *path.split("/"))) or {}

    def _help_since(self, h):
        """What became of a help request's resident since (19.10 14:16 e342: Твердислав called «стою на уступе», his
        routine walked him down 14 s later — the call was stale before anyone read it): moved off — said so and where to."""
        if not isinstance(h.get("pos"), list) or len(h["pos"]) != 3:
            return ""
        e = next((b for b in self._bots() if str(b.get("id")) == str(h.get("bot"))), None)
        now = ((self._state(e).get("bot") or {}).get("pos") if e else None) or None
        if not now:
            return ""
        d = ((float(now[0]) - h["pos"][0]) ** 2 + (float(now[1]) - h["pos"][1]) ** 2 + (float(now[2]) - h["pos"][2]) ** 2) ** 0.5
        if d < HELP_MOVED:
            return " [звал у %s, там же и стоит]" % " ".join(str(int(round(v))) for v in h["pos"])
        return (" [звал у %s; с тех пор ушёл на %d м, сейчас у %s — может, уже выбрался сам: сначала посмотри (act.py bot %s), "
                "нужна ли ещё помощь]" % (" ".join(str(int(round(v))) for v in h["pos"]), d,
                                         " ".join(str(int(round(float(v)))) for v in now), h.get("bot")))

    def _brains_off(self):
        """No claudebots/brains-on: the service keeps no residents — neither agents nor the routine (brains.Runner) run, so
        an idle or hungry bot here is no fault of theirs (20.10 e2: a test copy without brains-on, Богумила at 9 % «with
        nothing in the routine» filed for the engineer as a missing food deed)."""
        return not os.path.exists(os.path.join(self.data, "claudebots", "brains-on"))

    def _bot(self, e, members, now, since):
        """One bot: its lines for the report and what is notable about it."""
        bid = int(e["id"])
        name = e.get("name") or str(bid)
        folder = os.path.join(self.data, "claudebots", str(bid))
        brain = os.path.join(folder, "brain")
        s = self._state(e)
        b = s.get("bot") or {}
        fresh = now - float(s.get("ts") or 0) <= STALE_STATE
        out = {"id": bid, "name": name, "fresh": fresh, "inWorld": bool(b) and fresh, "notable": [], "fails": [],
               "lines": [], "turns": 0, "cost": 0.0, "places": {}}
        note = lambda key, desc: out["notable"].append(("%s|%d" % (key, bid), "%s: %s" % (name, desc), name))
        m = members.get(str(bid)) or {}
        import village as _village          # (no roles since 28.11: its own words of who it is, if any)
        role = (_village.calling(m)[:40] or "о себе не писал(а)") + (", староста" if _village.is_elder(m) else "")
        brain_kind = e.get("brain") or "none"
        mind = {"agent": "агент %s" % (e.get("model") or "haiku"), "session": "сессия Claude"}.get(brain_kind, "без мозга")
        if self._brains_off():
            mind = "агенты и распорядок выключены"
        head = "• %s (%d, %s, %s)" % (name, bid, role, mind)
        bits = []
        if out["inWorld"]:
            pos = b.get("pos") or [b.get("x"), b.get("y"), b.get("z")]
            bits.append("у %s" % " ".join(str(int(round(v))) for v in pos if v is not None))
            if b.get("satMax"):
                pct = round(100 * float(b.get("sat") or 0) / max(1.0, float(b["satMax"])))
                bits.append("сытость %d%%" % pct)
                if pct < 15:
                    note("starve", "голодает (сытость %d%%)" % pct)
            if b.get("task"):
                bits.append("приказ: %s" % cut(b["task"], 50))
        elif fresh:
            bits.append("нет в мире")
        else:
            bits.append("сервер молчит")
        rt = ctl.read_json(os.path.join(brain, "routine.json")) or {}
        if rt:
            job = rt.get("job") or {}
            if not rt.get("on", True):
                bits.append("распорядок выключен")
            elif float(rt.get("pausedUntil") or 0) > now:
                bits.append("распорядок на паузе до %s" % hm(rt["pausedUntil"]))
            elif job.get("label") and now - float(job.get("at") or 0) < 1800:
                bits.append("распорядок: «%s»" % cut(job["label"], 60))
            elif rt.get("log"):
                # «current» is the last deed it chose, kept after it ended (17–18.10, e190: Михаил's «отдать Аве:
                # scythe-iron ×1», done 15.10 18:02, read as his routine's work for a day): the journal's last line, dated
                last = rt["log"][-1]
                if isinstance(last, list) and len(last) == 2:
                    bits.append("распорядок без дела; последнее %s: «%s»" % (
                        time.strftime("%d.%m %H:%M", time.localtime(float(last[0] or 0))), cut(str(last[1]), 60)))
        out["head"] = head + ": " + ", ".join(bits)

        # failures of the window, grouped: the same order with the same message (numbers aside) is one group
        groups = {}
        no_path = 0
        died, hungry, errors = [], 0, []
        arrivals = []                   # where each walk of the window ended (pingpong: back and forth, each one «done»)
        events_path = os.path.join(self.data, *(e.get("events") or "claudebots/%d/events.jsonl" % bid).split("/"))
        for ev in read_jsonl(events_path, since, now):
            kind = ev.get("type")
            if kind == "task":
                st = ev.get("state")
                msg = str(ev.get("msg") or "")
                if st == "done" and ev.get("do") == "goto":
                    m_at = ARRIVED.match(msg)
                    if m_at:
                        arrivals.append([float(m_at.group(1)), float(m_at.group(3))])
                failed = st in ("failed", "rejected")
                if not failed and st == "done" and ev.get("do") == "seq":
                    steps = re.findall(r"\d+\.[a-z]+: (\w+)", msg)
                    failed = bool(steps) and all(x in ("skipped", "FAILED") for x in steps)
                if not failed:
                    continue
                reason = reason_of(ev)
                if reason == "no_path":
                    no_path += 1
                tag = who_of(ev.get("id"))
                key = (tag, ev.get("do") or "?", norm(msg))
                g = groups.get(key)
                if g is None:
                    g = groups[key] = {"tag": tag, "do": ev.get("do") or "?", "key": key[2], "n": 0, "first": ev.get("t"),
                                       "reason": reason, "first_id": str(ev.get("id") or ""),
                                       "benign": bool(BENIGN.search(msg)) or reason in ("busy", "restart", "not_loaded")
                                                  # the admin's own hand in the panel (p…: a drag, a give): not the resident's
                                                  # work nor its loop (24.11 «Проба» e293: «п invmove ×3 changed ПЕТЛЯ» — three
                                                  # drags in a second against a stale picture, queued as the resident's)
                                                  or str(ev.get("id") or "").startswith("p")}
                g["n"] += 1
                g["last"] = ev.get("t")
                g["example"] = clean(msg, 300)
                if not g["benign"]:
                    p = out["places"].setdefault(place(msg), [0, clean(msg, 300)])
                    p[0] += 1
            elif kind == "bot":
                msg = str(ev.get("msg") or "")
                if "died" in msg:
                    died.append(msg)
                elif msg.startswith("hungry"):
                    hungry += 1
            elif kind == "error":
                errors.append(clean(ev.get("msg") or ev.get("text"), 160))
        fails = sorted(groups.values(), key=lambda g: (-g["n"], g["key"]))
        rlog = [x[1] for x in (rt.get("log") or []) if isinstance(x, list) and len(x) == 2 and isinstance(x[1], str)
                and x[1].startswith("не вышло")] if rt else []
        for g in fails:
            g["loop"] = (g["n"] >= BURST_N or (not g["benign"] and g["n"] >= LOOP_N)) and not str(g["first_id"]).startswith("p")
            if g["loop"] and g["tag"] == "р":
                # the routine's own name of the deed (its log: «не вышло: <дело> — <msg>»): what to skip or pause
                hit = next((x for x in reversed(rlog) if g["example"][:40] in x), None)
                m_label = re.match(r"не вышло(?: \([^)]*\))?: (.*?) — ", hit or "")
                if m_label:
                    g["label"] = m_label.group(1)
            if g["loop"]:
                why = REASON_RU.get(g["reason"])
                note("loop|%s|%s|%s" % (g["tag"], g["do"], g["key"][:50]),
                     "петля %s %s ×%d%s" % (g["tag"], g["do"], g["n"], " (%s)" % why if why else ""))
        out["fails"] = fails
        pp = pingpong(arrivals)
        if pp:
            # The routine's deeds that went round (its log: «сделано: …» lines of the run), for `routine skip`.
            done_lines = [str(x[1])[len("сделано: "):] for x in (rt.get("log") or []) if isinstance(x, list) and len(x) == 2
                          and str(x[1]).startswith("сделано: ")][-12:] if rt else []
            labels = [k for k, c in sorted({d: done_lines.count(d) for d in done_lines}.items(), key=lambda kc: -kc[1]) if c >= 2][:2]
            where = lambda p: "%d %d" % (round(p[0]), round(p[1]))
            note("loop|туда-обратно|goto|%s" % where(pp[2]),
                 "туда-обратно ×%d между %s и %s (каждая ходьба «сделано»)" % (pp[0], where(pp[1]), where(pp[2])))
            out["lines"].append("петля туда-обратно: ходьба ×%d подряд между %s и %s, каждая «сделано»%s" % (
                pp[0], where(pp[1]), where(pp[2]), "; дела распорядка: " + ", ".join("«%s»" % cut(x, 60) for x in labels)
                if labels else ""))
        # What the resident's routine itself saw come to nothing by the world (effects.py: done, bag and place the same;
        # the same deed round again) and set aside while it stays so — no need to skip it from here.
        own = [r for r in (rt.get("effects") or []) if r.get("how") in ("без толку", "по кругу")
               and time.time() - float(r.get("t") or 0) <= 30 * 60]
        if own:
            out["lines"].append("сам заметил, что без толку (по сумке и месту): " + "; ".join(
                "«%s» — %s" % (cut(r.get("label"), 50), cut(r.get("why"), 70)) for r in own[-3:]))
        hard = sum(g["n"] for g in fails if not g["benign"])
        if hard >= MANY_FAILS and not any(g["loop"] for g in fails):
            note("many", "много неудач: %d за окно" % hard)
        if errors:
            note("moderr", "ошибка мода: %s" % cut(errors[-1], 80))
            out["lines"].append("ошибки мода ×%d: «%s»" % (len(errors), cut(errors[-1], 120)))

        # stuck: the mod's own field (LIFE.md, helper C), the routine's «нет пути из места», standing still while no path
        stuck = []
        ms = b.get("stuck") or s.get("stuck")
        if out["inWorld"] and isinstance(ms, dict) and ms:
            where = ms.get("where")
            where = " ".join(str(int(round(float(v)))) for v in where) if isinstance(where, list) else cut(where, 40)
            stuck.append("мод: застрял%s (%s%s)%s" % (" с " + hm(ms["since"]) if ms.get("since") else "", ms.get("reason") or "?",
                                                      ", неудач %s" % ms["fails"] if ms.get("fails") else "",
                                                      " у " + where if where else ""))
        pb = (rt.get("flags") or {}).get("path-blocked") if rt else None
        if isinstance(pb, dict) and float(pb.get("at") or 0) >= since:
            pos = pb.get("pos") or []
            stuck.append("распорядок: нет пути из места %s у %s (%s)" % (
                hm(pb["at"]), " ".join(str(int(round(v))) for v in pos), pb.get("job") or "?"))
        w = self.watch.get(str(bid)) or {}
        if out["inWorld"] and w.get("since") and now - float(w.get("at") or 0) < 180:
            stood = (now - float(w["since"])) / 60
            if stood >= STUCK_MIN and no_path >= 2:
                stuck.append("стоит на месте %d мин, а «нет пути» ×%d" % (stood, no_path))
        if stuck:
            note("stuck", "застревание (%s)" % cut(stuck[0].split(" у ")[0], 50))
            out["lines"].append("застревание: " + "; ".join(stuck))

        body = []
        if died:
            m_died = re.search(r"died \(([^)]*)\)(?: at ([-\d. ]+))?", died[-1])
            how = ""
            if m_died:
                at = " ".join(str(int(float(v))) for v in (m_died.group(2) or "").split())
                how = " (%s%s)" % (m_died.group(1), " у " + at if at else "")
            body.append("умер ×%d%s" % (len(died), how))
            note("death", "умер ×%d%s" % (len(died), how))
        if hungry:
            body.append("голод ×%d" % hungry)
        mj = ctl.read_json(os.path.join(brain, "mind.json")) or {}
        rest = (mj.get("needs") or {}).get("rest")
        if isinstance(rest, (int, float)) and rest < 0.1 and out["inWorld"]:
            body.append("валится с ног (бодрость %d%%)" % round(100 * rest))
        if body:
            out["lines"].append("тело: " + "; ".join(body))

        # the routine: deeds failing in a row (their keys, for `routine skip`), its own errors
        if rt:
            # (the counts stay in the file for days: shown only when the bot failed at something in this window)
            # (12.10: «craft-cobblestone-granite ×18» was a count left from 13:06 — where the routine notes when a deed
            # failed last, only those failed in this window)
            fail_at = rt.get("failAt")
            def fresh(k):
                # With no failAt for it (a routine that did not write it then), only a deed set aside a short while ahead
                # failed lately (13.10 e62: Клод's tunnel deeds of the day before, set aside 6 hours, stood in every look).
                if isinstance(fail_at, dict) and k in fail_at:
                    return fail_at[k] >= since
                until = (rt.get("aside") or {}).get(k)
                return isinstance(until, (int, float)) and now < until <= now + max(1800, now - since)
            row = sorted(((k, n) for k, n in (rt.get("fails") or {}).items() if isinstance(n, int) and n >= 2 and fresh(k)),
                         key=lambda kv: -kv[1]) if fails else []
            aside = {k for k, until in (rt.get("aside") or {}).items() if isinstance(until, (int, float)) and until > now}
            # (13.10 «×9» read as nine tries in 45 minutes: it was nine in a row since the evening before, one or two
            # in the window — both told now)
            ftimes, streak = rt.get("failTimes") or {}, rt.get("streak") or {}

            def told(k, n):
                inwin = sum(1 for t in ftimes.get(k) or [] if isinstance(t, (int, float)) and t >= since)
                return "%s ×%d%s%s" % (k, max(n, streak.get(k) or 0), " (отложено)" if k in aside else "",
                                       ", в окне ×%d" % inwin if k in ftimes else "")
            rbits = ["подряд не вышло: " + ", ".join(told(k, n) for k, n in row[:4])] if row else []
            errs = [x[1] for x in rt.get("log") or [] if isinstance(x, list) and len(x) == 2 and isinstance(x[1], str)
                    and x[1].startswith("ошибка распорядка") and isinstance(x[0], (int, float)) and since <= x[0] <= now]
            if errs:
                rbits.append(cut(errs[-1], 140))
                note("rterr", "ошибка распорядка")
            if rbits:
                out["lines"].append("распорядок: " + "; ".join(rbits))

        # the agent's turns: how many, what woke them, what failed, what the CLI refused
        rows = read_jsonl(os.path.join(brain, "log.jsonl"), since, now, max_bytes=600_000)
        if rows:
            out["turns"] = len(rows)
            out["cost"] = sum(float(r.get("cost") or 0) for r in rows)
            kinds = {}
            for r in rows:
                k = agent_cost.kind_of(r)
                kinds[k] = kinds.get(k, 0) + 1
            abits = ["%d ходов $%.3f" % (len(rows), out["cost"])]
            what_woke = " (%s)" % ", ".join("%s %d" % kv for kv in sorted(kinds.items(), key=lambda kv: -kv[1])[:3])
            bad = [r for r in rows if not r.get("ok")]
            limit = [r for r in bad if "limit" in str(r.get("result") or "").lower()]
            if bad:
                abits.append("не вышло %d: «%s»" % (len(bad), cut(bad[-1].get("result") or bad[-1].get("error"), 80)))
                if len(bad) >= 2:
                    note("agentfail", "ходы агента не выходят ×%d" % len(bad))
            if limit:
                abits.append("упёрся в лимит ×%d" % len(limit))
                note("agentlimit", "агент упёрся в лимит")
            denied = [d for r in rows for d in r.get("denied") or []]
            if denied:
                abits.append("отклонено %d: «%s»" % (len(denied), cut(denied[-1], 70)))
                note("denied", "отклонены команды агента ×%d" % len(denied))
            hours = max((now - since) / 3600.0, 0.25)
            try:            # the bot's own limit by its model (brains.hourly_limit: Haiku 100, the rest 40)
                import brains
                hourly = brains.hourly_limit(e.get("model") or next((r["model"] for r in reversed(rows) if r.get("model")), None),
                                             ctl.read_json(os.path.join(self.data, "claudebots", "brains-config.json")) or {}, e)
            except Exception:      # noqa: BLE001
                hourly = AGENT_HOURLY
            if len(rows) >= 0.75 * hourly * hours:
                note("agentburn", "агент жжёт ходы: %d за %d мин" % (len(rows), round(hours * 60)))
            # (what woke the turns only in the full report: a line (full, compact) is picked by the report's level)
            out["lines"].append(("агент: " + abits[0] + what_woke + "".join("; " + x for x in abits[1:]),
                                 "агент: " + "; ".join(abits)))

        # the think tree: what fired in the window, broken checks
        tree = ctl.read_json(os.path.join(brain, "tree.json")) or {}
        fired = sorted(((v[0], k) for k, v in (tree.get("last") or {}).items()
                        if isinstance(v, list) and v and isinstance(v[0], (int, float)) and since <= v[0] <= now))
        tbits = ["%s %s" % (k, hm(t)) for t, k in fired[-4:]]
        if tree.get("errors"):
            k, v = sorted(tree["errors"].items())[0]
            tbits.append("сломана проверка %s: %s" % (k, cut(v, 80)))
            note("treeerr|%s" % k, "сломана проверка дерева %s" % k)
        if tbits:
            out["lines"].append("дерево: " + ", ".join(tbits))

        # handles: calls, refusals, the same refused call again and again
        hrows = read_jsonl(os.path.join(brain, "handles.jsonl"), since, now, max_bytes=300_000)
        if hrows:
            no = [h for h in hrows if str(h.get("out") or "").startswith("нельзя")]
            rep = {}
            for h in no:
                k = "%s %s" % (h.get("handle"), " ".join(str(a) for a in h.get("argv") or []))
                rep[k] = rep.get(k, 0) + 1
            hb = ["%d вызовов" % len(hrows)]
            if no:
                hb.append("нельзя ×%d «%s»" % (len(no), cut(no[-1].get("out"), 70)))
            k, n = max(rep.items(), key=lambda kv: kv[1]) if rep else ("", 0)
            if n >= LOOP_N:
                note("handleloop|%s" % k.split()[0], "ниточка %s отказывает ×%d" % (cut(k, 30), n))
            if no:                              # (calls that went through are the agents' business)
                out["lines"].append("ниточки: " + "; ".join(hb))

        # tracebacks written in the window
        ebits = []
        for label, path in (("routine-error.txt", os.path.join(brain, "routine-error.txt")),
                            ("handles-error.txt", os.path.join(folder, "handles-error.txt")),
                            ("handles-error.txt", os.path.join(brain, "handles-error.txt"))):
            try:
                mt = os.path.getmtime(path)
            except OSError:
                continue
            if not since <= mt <= now + 60:
                continue
            lines = [x.strip() for x in _tail_lines(path, 20000) if x.strip()]
            last = lines[-1] if lines else ""
            ebits.append("%s %s «%s»" % (label, hm(mt), cut(last, 110)))
            note("fileerr|%s" % label, "%s (%s)" % (label, cut(last, 60)))
        if ebits:
            out["lines"].append("ошибки кода: " + "; ".join(ebits))
        return out

    def _efficiency(self, bots, board, members, now):
        """The purposes of the bots' villages (lines for the report's head) and each bot's efficiency over the last
        EFF_WINDOW_H hours (a line of its own); what stands out is notable («ineff») only in a village whose purpose
        measures efficiency (12.10: the test village's purpose — efficiency of every resident and role)."""
        import village
        villages = {v.get("id"): v for v in board.get("villages") or [] if isinstance(v, dict)}
        out = []
        for vid in sorted({(members.get(str(b.get("id"))) or {}).get("village") for b in bots} - {None}, key=str):
            v = villages.get(vid)
            if not v:
                continue
            p = v.get("purpose") if isinstance(v.get("purpose"), dict) else {}
            out.append("Цель деревни «%s» (суди по ней): %s" % (v.get("name"), cut(village.purpose_text(p), 300))
                       if p.get("text") else "Цель деревни «%s» не записана." % v.get("name"))
        for b in bots:
            if b.get("id") is None or not b.get("fresh") and not b.get("inWorld"):
                continue
            try:
                s = efficiency.summary(self.data, b["id"], EFF_WINDOW_H, now)
            except Exception:      # noqa: BLE001 — a broken events file is the other lines' business
                continue
            if not s.get("there_h"):
                continue
            fl = efficiency.flags(s)
            text = efficiency.compact(s) + (" ‼ " + ", ".join(fl) if fl else "")
            b["lines"].append(("эффективность за %s ч: %s" % (efficiency._num(EFF_WINDOW_H), text), "эффективность: " + text))
            vid = (members.get(str(b["id"])) or {}).get("village")
            aims = ((villages.get(vid) or {}).get("purpose") or {}).get("aims") or [] if vid is not None else []
            if fl and "efficiency" in aims:
                b["notable"].append(("ineff|%d" % b["id"], "%s: %s" % (b["name"], ", ".join(fl)), b["name"]))
        return out

    def _server_errors(self, now, since):
        """[Error] lines and exceptions of the server's log in the window (problems.py watches the same)."""
        found = []
        for line in _tail_lines(os.path.join(self.data, "Logs", "server-main.log"), 300_000):
            if not re.search(r"\[Error\]|Exception", line) or "Access to the path" in line:
                continue
            m = re.match(r"(\d\d)\.(\d\d)\.(\d{4}) (\d\d):(\d\d):(\d\d)", line)
            if not m:
                continue
            t = time.mktime((int(m[3]), int(m[2]), int(m[1]), int(m[4]), int(m[5]), int(m[6]), 0, 0, -1))
            if since <= t <= now + 60:
                found.append((t, line[20:].strip()))
        return found

    def _build(self, now, window_min, info=None):
        """(report text, notable [(key, description, bot name or None)], a few calm words) — from files, no model.
        info (a dict, optional) gets "chatNew": how many chat lines were said since the last model look."""
        window_min = int(window_min or DEFAULTS["intervalMin"])
        since = now - window_min * 60
        board = ctl.read_json(os.path.join(self.data, "claudebots", "village.json")) or {}
        members = board.get("members") or {}
        bots = []
        for e in self._bots():
            try:
                bots.append(self._bot(e, members, now, since))
            except Exception as ex:      # noqa: BLE001 — one bot's broken file does not blind the overseer to the rest
                bots.append({"id": e.get("id"), "name": e.get("name"), "fresh": False, "inWorld": False, "notable": [],
                             "fails": [], "lines": [], "turns": 0, "cost": 0.0, "places": {},
                             "head": "• %s (%s): файлы не прочитаны — %s: %s" % (e.get("name"), e.get("id"),
                                                                                  type(ex).__name__, cut(ex, 120))})
        purposes = self._efficiency(bots, board, members, now)
        notable = [n for b in bots for n in b["notable"]]

        # one trouble at several bots, at the same place: a mechanism, not a bot
        shared = {}
        for b in bots:
            for k, (n, ex) in b["places"].items():
                shared.setdefault(k, [ex, []])[1].append((b["name"], n))
        cross = []
        for k, (ex, who) in shared.items():
            if len(who) >= 2 and sum(n for _, n in who) >= 4:
                cross.append((sum(n for _, n in who), k, ex, who))
        cross.sort(key=lambda c: -c[0])
        for total, k, ex, who in cross:
            notable.append(("cross|" + k[:60], "у %d ботов: «%s»" % (len(who), cut(ex, 50)), None))
        server = self._server_errors(now, since)
        if server:
            notable.append(("server", "ошибки сервера ×%d" % len(server), None))
        # players' words to the overseer (inbox.jsonl): an open one no model look has judged yet is notable; its key
        # carries the time of its last word, so a look marks seen only what it saw (_mark_seen)
        players = sorted((it for it in self._load_queue() if it.get("source") == "player" and it.get("state") != "resolved"),
                         key=lambda it: (bool(it.get("seen")), -float(it.get("last") or 0)))
        for it in players:
            if not it.get("seen"):
                notable.append(("player|%s|%.1f" % (it["id"], float(it.get("last") or 0)),
                                "игрок %s: «%s»" % (it.get("player"), cut(it.get("text") or it.get("title"), 50)),
                                it.get("player")))
        rank = [k for k, _ in NOTABLE_KINDS]
        notable.sort(key=lambda n: rank.index(n[0].split("|")[0]) if n[0].split("|")[0] in rank else len(rank))

        in_world = sum(1 for b in bots if b["inWorld"])
        up = any(b["fresh"] for b in bots)
        turns = sum(b["turns"] for b in bots)
        cost = sum(b["cost"] for b in bots)
        facts = "в мире %d из %d%s, ходов агентов %d ($%.3f)" % (in_world, len(bots), "" if up or not bots else
                                                                ", сервер не отвечает", turns, cost)
        head = ["Смотритель · %s · окно %d мин · ботов %d, в мире %d%s · агенты: %d ходов, $%.3f · смотритель сегодня $%.3f"
                % (time.strftime("%d.%m %H:%M", time.localtime(now)), window_min, len(bots), in_world,
                   "" if up or not bots else " · сервер не отвечает", turns, cost, self.spent_day(now)),
                "Чей приказ: р — распорядок, а — агент, п — админ, х — характер, т — дерево, д — сделка; ×N — раз за "
                "окно (в «подряд не вышло» — подряд с успеха, «в окне ×M» — за окно); ПЕТЛЯ — одно и то же снова и снова."] + purposes
        if self._brains_off():
            head.insert(1, "ЖИТЕЛИ ВЫКЛЮЧЕНЫ (нет claudebots/brains-on): ни агенты, ни распорядок не работают — простой, голод и "
                           "пустой распорядок здесь не поломка кода, инженеру о них не писать.")

        common = {k for _, k, _, _ in cross}

        def assemble(level):
            ex_n, groups_n = ((64, 4), (48, 3), (36, 2))[level]
            lines = list(head)
            if players:                     # a player's own words first: he saw it himself
                lines.append("Игроки пишут смотрителю (их слова уже в очереди под номером; НОВОЕ — суди):")
                for it in players[:6]:
                    rep = (it.get("reports") or [{}])[-1]
                    where = " у %s" % " ".join(str(int(round(v))) for v in it["pos"]) if it.get("pos") else ""
                    near = it.get("near") or []
                    lines.append("- %s%s · %s %s%s%s%s: «%s»" % (
                        it["id"], "" if it.get("seen") else " НОВОЕ", it.get("player"), hm(it.get("last")),
                        " ×%d" % it["count"] if int(it.get("count") or 1) > 1 else "",
                        " (%s)" % VIA_RU.get(rep.get("via"), rep.get("via")) if rep.get("via") not in (None, "chat") else "", where,
                        cut(it.get("text") or it.get("title"), (300, 200, 120)[level] if not it.get("seen") else 60))
                        + ("; рядом: " + ", ".join("%s %d м" % (x["name"], round(x["dist"])) for x in near[:4]) if near else ""))
            for b in bots:
                lines.append(b["head"])
                # Loops always; other failures seen twice or more while there is room (a single one is no news).
                loops = [g for g in b["fails"] if g["loop"]][:5]
                shown = loops + [g for g in b["fails"] if not g["loop"] and not g["benign"] and g["n"] >= 2][
                    :max(0, groups_n - len(loops))]
                hidden = sum(g["n"] for g in b["fails"]) - sum(g["n"] for g in shown)
                if shown or hidden:
                    parts = []
                    for g in shown:
                        what = ("общая беда ↓" if level and place(g["example"]) in common
                                else "«%s»" % cut(g["example"], ex_n))
                        when = (" %s–%s" % (hm(g["first"]), hm(g["last"]))
                                if g["n"] > 1 and (level == 0 or (level == 1 and g["loop"])) else "")
                        deed = " (дело «%s»)" % cut(g["label"], 40) if g.get("label") and level < 2 else ""
                        parts.append("%s %s ×%d %s%s%s%s" % (g["tag"], g["do"], g["n"], what, deed, when,
                                                             " ПЕТЛЯ" if g["loop"] else ""))
                    if hidden:
                        parts.append("ещё ×%d мелких" % hidden)
                    lines.append("  неудачи: " + "; ".join(parts))
                for line in b["lines"]:
                    if isinstance(line, tuple):
                        line = line[0] if level == 0 else line[1]
                    if level >= 1 and line.startswith("эффективность") and "‼" not in line:
                        continue            # (a calm bot's efficiency only while the whole report fits)
                    if level >= 2 and line.startswith(("ниточки:", "дерево:")):
                        continue
                    lines.append("  " + cut(line, (260, 200, 150)[level]))
            for total, k, ex, who in cross[:3]:
                lines.append("У нескольких ботов: «%s» — %s" % (cut(ex, ex_n + 20), ", ".join("%s ×%d" % w for w in who)))
            if server:
                lines.append("Сервер: ошибок ×%d, последняя %s «%s»" % (len(server), hm(server[-1][0]), cut(server[-1][1], 120)))
            lines.append(overview(notable))
            return "\n".join(lines)

        text = assemble(0)
        for level in (1, 2):
            if len(text) <= REPORT_CHARS:
                break
            text = assemble(level)
        if len(text) > REPORT_CHARS + 300:
            text = text[:REPORT_CHARS + 280].rsplit("\n", 1)[0] + "\n…(отчёт обрезан)"
        # the chat the model has not read yet (its own cap: CHAT_LINES / CHAT_CHARS)
        start = self._chat_from(now, window_min)
        early = self._chat_from(now, window_min, SIGNAL_BACK_H)
        said = self.chat_since(early, now)
        if early < start:           # older than CHAT_BACK_H and still unread (no model look since: the budget): only the ⚑
            bots = self._bot_names()
            said = [m for m in said if m["t"] > start or self.signal(m, bots)]
            start = min([start] + [m["t"] - 1 for m in said])
        if info is not None:
            info["chatNew"] = len(said)
            names = self._bot_names()
            info["skills"] = [m for m in said if self.signal(m, names) == "skill"]
        block = self._chat_block(said, start)
        if block:
            text += "\n" + "\n".join(block)
        return text, notable, facts

    # ---- the engineer's queue ----

    def _load_queue(self):
        return read_jsonl(self.queue_path, max_bytes=2_000_000)

    def _save_queue(self, items):
        write_atomic(self.queue_path, "".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items))

    def _next_n(self, items):
        """The number of a new item: past every id in the queue and in the archive of cleared ones (a cleared e40 is
        never a new e40 — COORD.md and the bots' notes name items by id)."""
        ids = [x.get("id") for x in items] + [x.get("id") for x in read_jsonl(self.done_path, max_bytes=8_000_000)]
        return max([int(str(i)[1:]) for i in ids if re.fullmatch(r"e\d+", str(i))] + [0]) + 1

    def clear(self):
        """The resolved items out of the queue into engineer-done.jsonl (12.10: «очисти список инженеру»);
        the open ones stay."""
        with self.qlock:
            items = self._load_queue()
            done = [it for it in items if it.get("state") == "resolved"]
            keep = [it for it in items if it.get("state") != "resolved"]
            if not done:
                return "закрытых задач нет; открыто %d" % len(keep)
            for it in done:
                jsonio.append_line(self.done_path, dict(it, clearedAt=round(time.time(), 1)))
            self._save_queue(keep)
        return "убрано закрытых: %d (в %s); открыто: %d%s" % (
            len(done), os.path.basename(self.done_path), len(keep),
            " — " + ", ".join("%s %s" % (it["id"], cut(it.get("title") or "", 60)) for it in keep) if keep else "")

    def _skill_items(self, msgs, now):
        """A bot telling it cannot do a thing (SKILL_WORDS) goes to the engineer's queue with no model, each line once
        (13.10 Михаил: «у меня нет умения вешать предметы на стены» — the model's day budget was spent, the player found
        it himself: «смотритель не учёл чат»)."""
        if not msgs:
            return
        path = os.path.join(self.dir, "skills-seen.json")
        seen = set(ctl.read_json(path) or [])
        eng, keys = [], []
        for m in msgs:
            k = "%s|%s" % (round(float(m.get("t") or 0)), m.get("a"))
            if k in seen:
                continue
            keys.append(k)
            name = str(m.get("a") or "?")
            eng.append({"title": "%s говорит, что не умеет нужного (нет умения или приказа)" % name,
                        "evidence": "%s %s: «%s»" % (hm(m["t"]), name, cut(str(m.get("text") or ""), 400)), "bots": [name]})
        if eng:
            self._merge(eng, now)
            jsonio.write(path, (list(seen) + keys)[-300:])

    def _merge(self, eng, now):
        """The model's engineer items into the queue: the same title and bots (item_key) count up, never twice;
        a resolved one seen again opens again."""
        ids = []
        with self.qlock:
            items = self._load_queue()
            by_key = {it.get("key"): it for it in items}
            for it in items:                    # titles it had before the model rewrote them, merged items' titles
                for a in it.get("aliases") or []:
                    by_key.setdefault(a, it)
            by_id = {it.get("id"): it for it in items}
            seen = set()
            for e in eng:
                k = item_key(e["title"], e["bots"])
                if k in seen:
                    continue
                seen.add(k)
                ev = {"t": round(now, 1), "text": e["evidence"]}
                it = by_key.get(k)
                for _ in range(5):              # an item merged into another: the trouble goes on there
                    if it is None or not it.get("mergedInto") or it["mergedInto"] not in by_id:
                        break
                    it = by_id[it["mergedInto"]]
                if it is None:
                    n = self._next_n(items)
                    it = {"id": "e%d" % n, "key": k, "t": round(now, 1), "last": round(now, 1), "title": e["title"],
                          "bots": e["bots"], "evidence": e["evidence"], "evidences": [ev], "count": 1, "state": "open"}
                    items.append(it)
                    by_key[k] = it
                else:
                    it["count"] = int(it.get("count") or 1) + 1
                    it["last"] = round(now, 1)
                    if e["evidence"]:
                        it["evidence"] = e["evidence"]
                        it["evidences"] = ((it.get("evidences") or []) + [ev])[-3:]
                    if it.get("state") == "resolved":
                        it["state"] = "open"
                        it["reopened"] = round(now, 1)
                ids.append(it["id"])
            if ids:
                self._save_queue(items)
        return ids

    def review_queue(self, ops, now=None):
        """The model's review of the open queue: [{"id", "title", "evidence_add", "merge_into", "close"}]. A new title
        (the old one stays an alias, so the trouble seen again under it still counts here), evidence added, a duplicate
        merged into another item (counts add up, evidence joined), an item closed with a note. A player's item is never
        closed or merged away — the model's word goes into its evidence. What was done, a line each."""
        now = time.time() if now is None else now
        done = []
        if not ops:
            return done

        def add(it, text):
            stamp = "%s смотритель: %s" % (time.strftime("%d.%m %H:%M", time.localtime(now)), text)
            joined = ((it.get("evidence") or "") + "\n+ " + stamp).strip()
            it["evidence"] = joined if len(joined) <= EVIDENCE_MAX else "…" + joined[-(EVIDENCE_MAX - 1):]
            it["evidences"] = ((it.get("evidences") or []) + [{"t": round(now, 1), "text": stamp, "by": "overseer"}])[-6:]

        with self.qlock:
            items = self._load_queue()
            by_id = {it.get("id"): it for it in items}
            for op in ops:
                it = by_id.get(op.get("id"))
                if it is None or (it.get("state") == "resolved" and not op.get("evidence_add")):
                    continue
                player = it.get("source") == "player"
                if op.get("title") and it.get("state") != "resolved":
                    if player:                  # the player's own words stay the title; the engineer's wording beside
                        it["engTitle"] = op["title"]
                        done.append("%s: формулировка для инженера" % it["id"])
                    elif op["title"] != it.get("title"):
                        it.setdefault("aliases", []).append(it.get("key"))
                        it["title"], it["key"] = op["title"], item_key(op["title"], it.get("bots") or [])
                        done.append("%s: новый заголовок" % it["id"])
                if op.get("evidence_add"):
                    add(it, op["evidence_add"])
                    done.append("%s: улики дополнены" % it["id"])
                if it.get("state") == "resolved":
                    continue
                into = by_id.get(op.get("merge_into"))
                if into is not None and into is not it and into.get("state") != "resolved":
                    if player:
                        add(it, "похоже на %s" % into["id"])
                        done.append("%s: похоже на %s (игрока не сливаю)" % (it["id"], into["id"]))
                    else:
                        into["count"] = int(into.get("count") or 1) + int(it.get("count") or 1)
                        into["last"] = max(float(into.get("last") or 0), float(it.get("last") or 0))
                        into["bots"] = list(dict.fromkeys((into.get("bots") or []) + (it.get("bots") or [])))
                        into["aliases"] = list(dict.fromkeys((into.get("aliases") or []) + [it.get("key")]
                                                             + (it.get("aliases") or [])))
                        add(into, "из %s «%s»: %s" % (it["id"], cut(it.get("title"), 80), cut(it.get("evidence"), 600)))
                        it.update(state="resolved", resolvedAt=round(now, 1), mergedInto=into["id"],
                                  note="слито в %s" % into["id"])
                        done.append("%s слита в %s" % (it["id"], into["id"]))
                    continue
                if op.get("close"):
                    if player:                  # a player's word is closed by a person only
                        add(it, "похоже, решено — %s" % op["close"])
                        done.append("%s: смотритель считает решённым (игрока не закрываю)" % it["id"])
                    else:
                        it.update(state="resolved", resolvedAt=round(now, 1), note="смотритель: " + op["close"],
                                  closedBy="overseer")
                        done.append("%s закрыта: %s" % (it["id"], cut(op["close"], 80)))
            if done:
                self._save_queue(items)
        return done

    # ---- players' words to the overseer (inbox.jsonl, written by the mod) ----

    @staticmethod
    def _head(path):
        """The inbox's first full line, hashed: it stays while the file only grows; another one is a new file."""
        try:
            with open(path, "rb") as f:
                first = f.readline(4096)
        except OSError:
            return None
        return _hash(first.decode("utf-8", "replace")) if first.endswith(b"\n") else None

    def take_help(self, now=None):
        """New help requests of residents (help.jsonl, written by bot.py смотритель '…'): kept for the next look's prompt;
        how many arrived."""
        path = os.path.join(self.dir, "help.jsonl")
        cur_path = os.path.join(self.dir, "help.cursor")
        try:
            size = os.path.getsize(path)
        except OSError:
            return 0
        try:
            off = int(open(cur_path, encoding="utf-8").read().strip() or 0)
        except (OSError, ValueError):
            off = 0
        if off > size:
            off = 0
        if off >= size:
            return 0
        with open(path, "rb") as f:
            f.seek(off)
            data = f.read()
        end = data.rfind(b"\n") + 1
        if end <= 0:
            return 0
        got = []
        for raw in data[:end].splitlines():
            try:
                got.append(json.loads(raw.decode("utf-8")))
            except (UnicodeDecodeError, ValueError):
                continue
        write_atomic(cur_path, str(off + end))
        mute = self._off_bot_ids()              # 22.11.2026: a village that switched the overseer off is not helped by it
        if mute:
            for h in got:
                if str(h.get("bot")) in mute:   # read, not lost: the journal shows it; no look, no answer to the resident
                    self._log({"t": round(time.time() if now is None else now, 1), "kind": "off", "bot": h.get("bot"),
                               "name": h.get("name"), "cost": 0,
                               "summary": "просьба о помощи из деревни без смотрителя: %s (бот %s): %s"
                                          % (h.get("name"), h.get("bot"), cut(h.get("text"), 300))})
            got = [h for h in got if str(h.get("bot")) not in mute]
        self.pending_help = (getattr(self, "pending_help", None) or []) + got
        return len(got)

    def take_inbox(self, now=None):
        """The new lines of inbox.jsonl into the queue (every tick, on or off); how many reports were recorded. Never
        raises: what could not be taken is read again next tick, and a report already recorded is never taken twice."""
        now = time.time() if now is None else now
        try:
            size = os.path.getsize(self.inbox_path)
        except OSError:
            return 0
        try:
            cur = ctl.read_json(self.cursor_path) or {}
            head = self._head(self.inbox_path)
            off = int(cur.get("offset") or 0) if isinstance(cur, dict) else 0
            if not isinstance(cur, dict) or cur.get("head") != head or off > size:
                off = 0             # a new file, or the old one cut short: from its start
            if off >= size:
                return 0
            with open(self.inbox_path, "rb") as f:
                f.seek(off)
                data = f.read()
            end = data.rfind(b"\n") + 1     # a line the mod is still writing waits for the next tick
            if end <= 0:
                return 0
            reports = []
            for raw in data[:end].splitlines():
                try:
                    r = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    continue
                if isinstance(r, dict):
                    reports.append(r)
            got = self.record_reports(reports, now) if reports else []
            jsonio.write(self.cursor_path, {"offset": off + end, "head": head, "at": round(now, 1)}, ensure_ascii=True)
            return len(got)
        except Exception as ex:      # noqa: BLE001
            self.error = "сообщения игроков: %s: %s" % (type(ex).__name__, ex)
            return 0

    def record_reports(self, reports, now=None):
        """Players' reports [{"t", "player", "text", "pos", "via"}] into the queue. The same player about the same trouble
        (similar()) counts up his item (a closed one opens again); else a new item with source "player", the bots within
        NEAR_M of him and the report's words. A report already there (player, time, words) is not taken twice. The ids."""
        now = time.time() if now is None else now
        ids = []
        with self.qlock:
            items = self._load_queue()
            mine = [it for it in items if it.get("source") == "player"]
            done = {(_letters(it.get("player")), round(float(r.get("t") or 0), 1), _letters(r.get("text")))
                    for it in mine for r in it.get("reports") or [] if isinstance(r, dict)}
            for r in reports:
                player = cut(r.get("player"), 40)
                text = " ".join(str(r.get("text") or "").split())[:1000]
                if not player or not text:
                    continue
                try:
                    t = float(r.get("t") or now)
                except (TypeError, ValueError):
                    t = now
                sig = (_letters(player), round(t, 1), _letters(text))
                if sig in done:
                    continue
                done.add(sig)
                pos = r.get("pos")
                pos = ([round(float(v), 1) for v in pos] if isinstance(pos, list) and len(pos) == 3
                       and all(isinstance(v, (int, float)) for v in pos) else None)
                near = self._near(pos, now) if pos and now - t <= NEAR_FRESH else None
                via = str(r.get("via") or "chat").strip().lower()          # chat, command, admin (the panel), …
                rep = {"t": round(t, 1), "text": text, "pos": pos, "via": via if re.fullmatch(r"[a-z]{2,16}", via) else "chat"}
                ev = self._player_evidence(player, rep, near)
                same = [it for it in mine if _letters(it.get("player")) == sig[0] and similar(it.get("text") or it.get("title"), text)]
                same.sort(key=lambda it: (it.get("state") == "resolved", -float(it.get("last") or 0)))
                if same:
                    it = same[0]
                    it["count"] = int(it.get("count") or 1) + 1
                    it["last"] = max(float(it.get("last") or 0), rep["t"])
                    it["reports"] = ((it.get("reports") or []) + [rep])[-PLAYER_REPORTS:]
                    it["evidence"] = ev
                    it["evidences"] = ((it.get("evidences") or []) + [{"t": rep["t"], "text": ev}])[-3:]
                    if pos:
                        it["pos"] = pos
                    if near is not None:
                        it["near"], it["bots"] = near, [x["name"] for x in near]
                    it["seen"] = None               # a word again: the next look judges it again
                    if it.get("state") == "resolved":
                        it["state"] = "open"
                        it["reopened"] = rep["t"]
                else:
                    n = self._next_n(items)
                    it = {"id": "e%d" % n, "key": item_key(text, [player]), "t": rep["t"], "last": rep["t"],
                          "title": cut(text, 120), "bots": [x["name"] for x in near or []], "evidence": ev,
                          "evidences": [{"t": rep["t"], "text": ev}], "count": 1, "state": "open", "source": "player",
                          "player": player, "text": text, "pos": pos, "near": near or [], "via": rep["via"],
                          "reports": [rep], "seen": None}
                    items.append(it)
                    mine.append(it)
                ids.append(it["id"])
            if ids:
                self._save_queue(items)
        return ids

    def _near(self, pos, now):
        """The bots within NEAR_M of a place, nearest first, from their state files (only those the server writes now)."""
        out = []
        for e in self._bots():
            s = self._state(e)
            bp = (s.get("bot") or {}).get("pos")
            if not bp or len(bp) < 3 or now - float(s.get("ts") or 0) > STALE_STATE:
                continue
            d = math.dist([float(v) for v in bp[:3]], pos)
            if d <= NEAR_M:
                out.append({"name": e.get("name") or str(e["id"]), "id": e["id"], "dist": round(d, 1)})
        return sorted(out, key=lambda x: x["dist"])

    @staticmethod
    def _player_evidence(player, rep, near):
        where = " у %s" % " ".join(str(int(round(v))) for v in rep["pos"]) if rep.get("pos") else ""
        close = ("; рядом: " + ", ".join("%s %d м" % (x["name"], round(x["dist"])) for x in near) if near
                 else "; ботов рядом нет" if near is not None else "")
        return "%s %s (%s)%s: «%s»%s" % (player, time.strftime("%d.%m %H:%M", time.localtime(rep["t"])),
                                         VIA_RU.get(rep.get("via"), rep.get("via") or "чат"), where, rep["text"], close)

    def _mark_seen(self, keys, now):
        """Player items a model look judged ("player|<id>|<last>" of its notable): seen, unless a word came since."""
        want = {}
        for k in keys:
            parts = k.split("|")
            if len(parts) >= 3 and parts[0] == "player":
                want[parts[1]] = parts[2]
        if not want:
            return
        with self.qlock:
            items = self._load_queue()
            hit = False
            for it in items:
                if it.get("id") in want and "%.1f" % float(it.get("last") or 0) == want[it["id"]] and not it.get("seen"):
                    it["seen"] = round(now, 1)
                    hit = True
            if hit:
                self._save_queue(items)

    def queue(self):
        """[{"id","t","bots","title","evidence","count","state", …}]: open first (most recent first), then resolved."""
        items = self._load_queue()
        open_ = sorted((it for it in items if it.get("state") != "resolved"), key=lambda it: -float(it.get("last") or 0))
        done = sorted((it for it in items if it.get("state") == "resolved"),
                      key=lambda it: -float(it.get("resolvedAt") or 0))
        return open_ + done

    def resolve(self, item_id, note=""):
        with self.qlock:
            items = self._load_queue()
            it = next((x for x in items if str(x.get("id")) == str(item_id).strip()), None)
            if it is None:
                return "нет такой задачи: %s (python claudebot/overseer.py queue)" % item_id
            if it.get("state") == "resolved":
                return "%s уже закрыта%s" % (it["id"], ": " + it["note"] if it.get("note") else "")
            it.update(state="resolved", resolvedAt=round(time.time(), 1), note=cut(note, 500))
            self._save_queue(items)
        try:                                # the fix journal: the residents' lessons about these orders go stale (fixlog.py)
            import fixlog
            fixlog.record_resolve(self.data, it, note)
        except Exception:      # noqa: BLE001
            pass
        return "%s закрыта: «%s»%s" % (it["id"], it["title"], " — " + it["note"] if it.get("note") else "")

    # ---- for the panel and the engineer ----

    def status(self):
        cfg = self.config()
        es = [e for e in self.entries() if e.get("kind") != "off"]
        last = es[-1] if es else None
        return {"on": cfg["on"], "mode": cfg["mode"], "model": cfg["model"], "intervalMin": cfg["intervalMin"],
                "budgetDayUsd": cfg["budgetDayUsd"], "next": round(self.next_look(cfg), 1) if cfg["on"] else None,
                "spentDay": round(self.spent_day(), 4), "running": self.busy(), "error": self.error,
                "last": {"t": last.get("t"), "kind": last.get("kind"), "summary": last.get("summary"),
                         "suggestions": last.get("suggestions") or [], "notable": last.get("notable") or [],
                         "cost": last.get("cost") or 0} if last else None,
                "queue": sum(1 for it in self._load_queue() if it.get("state") != "resolved"),
                "fromPlayers": sum(1 for it in self._load_queue() if it.get("source") == "player"
                                   and it.get("state") != "resolved")}

    def brief(self):
        """Markdown for an engineer's session: the open queue with its evidence, the last summaries, how to reproduce."""
        now = time.time()
        bots = {str(b.get("name")): b["id"] for b in self._bots(everyone=True)}
        items = [it for it in self.queue() if it.get("state") != "resolved"]
        out = ["# Бриф инженеру: деревня ботов (%s)" % time.strftime("%d.%m.%Y %H:%M", time.localtime(now)), "",
               "Папка данных сервера: `%s`. Смотритель (`claudebot/overseer.py`) только наблюдает: раз в 30–60 мин "
               "собирает отчёт из файлов и, когда есть петли, застревания или сломанные механизмы, один раз спрашивает "
               "модель. Здесь — то, что он счёл настоящими ошибками кода." % self.data, "",
               "## Очередь (открыто: %d)" % len(items), ""]
        for it in items:
            player = it.get("source") == "player"
            out.append("### %s · %s%s" % (it["id"], "🗣 от игрока %s: " % it.get("player") if player else "", it["title"]))
            out.append("- %s: %s; раз: %d; впервые %s, последний раз %s%s" % (
                "рядом с игроком" if player else "боты", ", ".join(it.get("bots") or []) or "—", int(it.get("count") or 1),
                time.strftime("%d.%m %H:%M", time.localtime(float(it.get("t") or now))),
                time.strftime("%d.%m %H:%M", time.localtime(float(it.get("last") or now))),
                "; снова после решения" if it.get("reopened") else ""))
            if it.get("engTitle"):
                out.append("- смотритель формулирует так: %s" % it["engTitle"])
            out.append("- улики: %s" % (it.get("evidence") or "—"))
            for ev in (it.get("evidences") or [])[:-1]:
                if ev.get("text") and ev.get("text") != it.get("evidence"):
                    out.append("- раньше (%s): %s" % (time.strftime("%d.%m %H:%M", time.localtime(float(ev.get("t") or 0))),
                                                     ev["text"]))
            if it.get("note"):
                out.append("- заметка: %s" % it["note"])
            out.append("")
        if not items:
            out += ["Открытых задач нет.", ""]
        runs = [e for e in self.entries() if e.get("kind") == "model"][-3:]
        out += ["## Последние сводки смотрителя", ""]
        for e in reversed(runs):
            out.append("- %s (%s, $%.3f): %s" % (time.strftime("%d.%m %H:%M", time.localtime(float(e.get("t") or 0))),
                                                e.get("model") or "?", float(e.get("cost") or 0), e.get("summary")))
            for s in e.get("suggestions") or []:
                out.append("  - совет для %s: `%s` — %s" % (s.get("bot") or "—", s.get("action"), s.get("why")))
        if not runs:
            out.append("Модель ещё не звали.")
        out.append("")
        try:                                # the residents' manual whose code changed since (manual.py stale)
            import manual
            stale = manual.stale_lines()
        except Exception:      # noqa: BLE001
            stale = []
        if stale:
            out += ["## Справка жителей могла устареть (%d)" % sum(1 for s in stale if s.startswith("- ")), "",
                    "Код, который описывают эти темы `claudebot/manual/` и разделы `docs/game-facts.md`, изменился с их "
                    "последней правки. Сверь: неверное — исправь в теме; верно — `python claudebot/manual.py проверено "
                    "<тема> 'что сверено'` (раздел — дата в `<!-- код: …; проверено: ГГГГ-ММ-ДД -->`), закоммить. "
                    "Висит здесь, пока тему не правили.", ""] + stale + [""]
        try:
            with open(os.path.join(self.dir, "last-report.txt"), encoding="utf-8") as f:
                seen = f.read().strip()
        except OSError:
            seen = ""
        if seen:
            out += ["## Что смотритель видел последним", "", "```", seen, "```", ""]
        named = sorted({bots[n] for it in items for n in it.get("bots") or [] if n in bots})
        out += ["## Как воспроизвести", "",
                "- отчёт смотрителя сейчас: `python claudebot/overseer.py --data \"%s\" report --window 120`" % self.data,
                "- лента бед жителей: `python claudebot/problems.py --since 120 --lean --bots %s` (с `CLAUDEBOT_DATA` на эту "
                "папку или `ctl.py target live|sandbox`)" % (",".join(map(str, named)) or "all")]
        for n in named:
            ev = "claudebots/%d/events.jsonl" % n
            out.append("- бот %d: `python claudebot/ctl.py --bot %d events -n 60`, `ctl.py --bot %d routine`; файлы `%s`, "
                       "`claudebots/%d/brain/routine.json`, `brain/log.jsonl`, `brain/routine-error.txt`" % (n, n, n, ev, n))
        out += ["- чинить и проверять — в песочнице (CLAUDE.md, «Сервер и песочница»); мод выкатывает пользователь "
                "(`dev/deploy_mod.py`), панель — `dev/restart_panel.py`", "",
                "## Куда смотреть", "",
                "- `CLAUDE.md` — устройство всего проекта и найденные особенности игры",
                "- `claudebot/LIFE.md` — слои жизни деревни и стыки (кто какие файлы правит)",
                "- `dev/COORD.md` — договорённости сессий, журнал выкатов",
                "- `claudebot/problems.py`, `claudebot/problems.md` — лента бед жителей и что с ними уже делали",
                "- `claudebot/ORDERS.md` — приказы мода; `claudebot/routine.py` — распорядок; `claudebot/thinktree.py` — дерево",
                "", "## Как закрыть", "",
                "`python claudebot/overseer.py --data \"%s\" resolve <id> 'что сделано'` — задача уходит из очереди; если беда "
                "вернётся, смотритель откроет её снова (счётчик продолжится)." % self.data]
        return "\n".join(out)


def main(argv):
    argv = list(argv)
    data = ctl.data_path()
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    ov = Overseer(data)
    cmd = argv[0] if argv else "status"
    if cmd == "report":
        win = int(argv[argv.index("--window") + 1]) if "--window" in argv else None
        print(ov.report(window_min=win))
    elif cmd == "status":
        print(json.dumps(ov.status(), ensure_ascii=False, indent=1))
    elif cmd == "queue":
        for it in ov.queue():
            print("%s [%s] ×%d %s — %s" % (it["id"], it.get("state"), int(it.get("count") or 1), it["title"],
                                         ", ".join(it.get("bots") or [])))
    elif cmd == "brief":
        print(ov.brief())
    elif cmd == "resolve" and len(argv) > 1:
        print(ov.resolve(argv[1], " ".join(argv[2:])))
    elif cmd == "clear":                    # the resolved items into engineer-done.jsonl, the open ones stay
        print(ov.clear())
    elif cmd == "set":
        fields = dict(a.split("=", 1) for a in argv[1:] if "=" in a)
        print(ov.set(**fields) if fields else Overseer.describe(ov.config()))
    elif cmd == "look":
        rec = ov.look_now()
        print(json.dumps(rec, ensure_ascii=False, indent=1) if isinstance(rec, dict) else rec)
    elif cmd == "inbox":                    # take the players' new words now (the panel does it every tick)
        print("записано сообщений игроков: %d" % ov.take_inbox())
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:      # noqa: BLE001
            pass
    sys.exit(main(sys.argv[1:]))
