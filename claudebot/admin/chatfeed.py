"""Игровой чат для уголка админа: одна лента сообщений из нескольких источников.

Источники (всё только читается, и только то, что дописано с прошлого раза):
  Logs/server-chat.log и Logs/Archive/*/server-chat.log — общий чат; строки ботов («0 | Клод: …»); строки во вкладках
      ботов («11 | PlayerA → Аве: …», «11 | Аве → PlayerA: …»); строки из уголка («0 | PlayerA → Клод: …»,
      приказ hear мода ClaudeBot); строки из окна сервера («Console Admin: …»);
  Logs/server-main.log и архив — заходы и выходы, объявления (/announce), сообщения сервера всем, запуск и остановка;
  события ботов (claudebots/N/events.jsonl) — кому мод отдал строку игрока (toBot), что бот
      сделал сразу (handled), разговоры во вкладках, сделки, подарки, отношение.
Одна и та же строка видна в нескольких источниках (в логе и у каждого бота, который её слышал). Копии склеиваются по
«дорожке» (общий чат, вкладка бота, уголок), автору, тексту и времени (±5 с), причём каждая копия — из своего источника,
так что две одинаковые строки подряд остаются двумя сообщениями.

Время сообщения берётся из событий ботов (там сотые доли секунды): в логе строка игрока стоит после быстрой реакции
бота на неё — движок пишет строку уже после обработчиков мода. Строку, на которую бот сразу отреагировал (handled,
строка из уголка), мод отмечает уже после реакции, поэтому она сдвигается чуть раньше.

Сообщения отдаются порциями по возрастающему id: id меняется, когда сообщение появилось или изменилось (например,
пришло событие бота с адресатом), поэтому страница догружает только новое: since(id).

    python admin/chatfeed.py [папка данных сервера] [-n 60]     печатает ленту текстом и ничего не пишет
"""
import bisect
import datetime as dt
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

LINE_RE = re.compile(r"^(\d{1,2}\.\d{1,2}\.\d{4} \d{1,2}:\d{2}:\d{2})(?:\.\d+)? \[(\w+)\] (.*)$", re.S)
# «канал | автор: текст», «канал | автор → кому: текст», «Console Admin: текст» (без канала)
CHAT_RE = re.compile(r"^(?:(-?\d+) \| )?(.+?)(?: \u2192 (.+?))?: (.*)$", re.S)
IDENT_RE = re.compile(r"^Client (\d+) uid (\S+) attempting identification\. Name: (.+)$")
JOIN_RE = re.compile(r"^(.+?) \[(?:::ffff:)?([^\]]+)\]:\d+ joins\.$")
LEAVE_RE = re.compile(r"^Client (\d+) disconnected[.:]\s*(.*)$", re.S)
ANNOUNCE_RE = re.compile(r"^(.+?) announced: (.*)$", re.S)
BCAST_RE = re.compile(r"^Message to all in group -?\d+: (.*)$", re.S)
TAG_RE = re.compile(r"<[^<>]*>")
SEPS_RE = re.compile("[ \t\r\n,.!?\u2026:;\\-\u2014\"'()\u00ab\u00bb]+")
ENDINGS = {"а", "у", "е", "ом", "ой", "ою", "ей", "ю", "я", "и", "ы", "ем", "ям"}
CONSOLE = "Console Admin"
QUIET_FROM = "[служебно]"      # тихое указание жителю (смотритель, архитектор): его слышит только агент, в ленте ему не место
QUIET_RX = re.compile(r"^\s*\[(?:Служебн|Тихое указание)", re.I)


def quiet_line(author, text):
    """Строка тихого указания жителю («[Служебно] → Имя: [Тихое указание, не реплика…] …»): не реплика, в чат и в ленту уголка
    не идёт (26.11 «Тест-100», e3: смотритель читал её как слова жителей)."""
    return str(author or "").strip().casefold() == QUIET_FROM or bool(QUIET_RX.match(str(text or "")))

WINDOW = 5.0        # копии одной строки в разных источниках — не дальше этого друг от друга по времени, с
REACTED = 0.05      # строка, на которую бот уже отреагировал, на столько раньше своей отметки в событиях, с
REPLY = 180         # строка бота без имени — ответ тому, с кем он говорил, если с того разговора прошло меньше, с
KEEP = 6000         # сообщений в памяти
FIRST_EVENTS = 4 << 20      # при запуске читается не больше этого с конца файла событий бота
FIRST_OLD = 2 << 20         # ...и с конца его предыдущего файла (.old), если мод недавно начал новый

HANDLED = {"stop": "«стоп» — остановился", "wait": "«жди» — ждёт на месте", "follow": "«за мной» — идёт следом",
           "come": "«иди сюда» — идёт к человеку (игроку или жителю)", "refused": "отказался", "pay": "принял оплату сделки",
           "decline": "сделка отменена", "cold": "не разговаривает: плохое отношение"}
DEAL_STATES = {"offered": "предложена", "paid": "оплачена", "working": "в работе", "delivering": "несёт заказ",
               "done": "выполнена", "stopped": "прервана", "cancelled": "отменена", "expired": "истекла"}


def parse_ts(s):
    try:
        return dt.datetime.strptime(s, "%d.%m.%Y %H:%M:%S").timestamp()
    except ValueError:
        return None


def low(s):
    return (s or "").lower().replace("ё", "е")


def unescape(s):
    return s.replace("&lt;", "<").replace("&gt;", ">")


def text_key(s):
    """Ключ для склейки копий: первая строка текста без лишних пробелов, без регистра."""
    first = unescape(s or "").split("\n", 1)[0]
    return low(" ".join(first.split()))


def words(s):
    return [w for w in SEPS_RE.split(low(s)) if w]


def is_name_form(word, name):
    """Слово — имя в каком-нибудь падеже: Клод, Клоду, Клодом; Мира, Миру, Мирой (как BotManager.IsNameForm в моде)."""
    name, word = low(name), word.lstrip("@")
    if len(name) < 2 or not word:
        return False
    if word == name:
        return True
    stem = name[:-1] if len(name) > 2 and name[-1] in "аяйьоеиы" else name
    return word.startswith(stem) and word[len(stem):] in ENDINGS


def why_ru(why):
    """Причина перемены отношения (Deals.cs пишет её по-английски) — по-русски."""
    w = why or ""
    if w == "hit me":
        return "ударил бота"
    if w.startswith("hit "):
        return "ударил " + w[4:]
    if m := re.fullmatch(r"deal (\d+) done", w):
        return "сделка №%s выполнена" % m.group(1)
    if m := re.fullmatch(r"paid for deal (\d+)", w):
        return "оплатил сделку №%s" % m.group(1)
    if w.startswith("brought me "):
        return "принёс: " + w[11:]
    if m := re.fullmatch(r"gave me (\d+) (\S+)", w):
        return "подарил %s ×%s" % (short_code(m.group(2)), m.group(1))
    if w == "set by the admin":
        return "так решил админ"
    if w == "my own view":
        return "мнение бота"
    return w


def short_code(code):
    return (code or "?").split(":", 1)[-1]


def goods(items):
    out = ["%s ×%s" % (x.get("name") or short_code(x.get("what")), x.get("n")) for x in items or [] if isinstance(x, dict)]
    return ", ".join(out) or "даром"


class Tail:
    """Читает файл с того места, где остановился; недописанная последняя строка ждёт следующего раза."""

    def __init__(self, path, first_limit=None):
        self.path = Path(path)
        self.pos = None
        self.buf = b""
        self.first_limit = first_limit

    def read(self):
        """(новые полные строки, файл начат заново)"""
        try:
            size = self.path.stat().st_size
        except OSError:
            if self.pos:
                self.pos, self.buf = 0, b""       # файла нет (сервер начинает новый лог) — потом читаем с начала
            return [], False
        reset, skip = False, False
        if self.pos is None:
            self.pos = max(0, size - self.first_limit) if self.first_limit else 0
            skip = self.pos > 0                   # начали с середины: первая строка неполная
        elif size < self.pos:
            self.pos, self.buf, reset = 0, b"", True
        if size == self.pos:
            return [], reset
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                chunk = f.read()
        except OSError:
            return [], reset
        self.pos += len(chunk)
        data = self.buf + chunk
        if skip:
            nl = data.find(b"\n")
            data = data[nl + 1:] if nl >= 0 else b""
        parts = data.split(b"\n")
        self.buf = parts[-1]
        return [p.decode("utf-8", "replace").rstrip("\r").lstrip("\ufeff") for p in parts[:-1]], reset


class ChatFeed:
    def __init__(self, data):
        self.data = Path(data)
        self.logs = self.data / "Logs"
        self.lock = threading.RLock()
        self.epoch = "%x" % int(time.time() * 1000)     # страница со старой эпохой (панель перезапущена) читает заново
        self.ver = 0            # последний выданный id
        self.order = 0          # порядок появления: при равном времени
        self.msgs = {}          # ключ -> сообщение
        self.timeline = []      # [(время для порядка, порядок, ключ)] по возрастанию
        self.index = {}         # (дорожка, автор, ключ текста) -> [ключи сообщений]
        self.lines = {}         # номер строки от мода (одинаковый во всех копиях у разных ботов) -> ключ сообщения
        self.tails = {}
        self.bots = []
        self._bots_stamp = None
        self.players = {}       # имя в нижнем регистре -> имя
        self._pd_stamp = None
        self.touched = set()
        self.started = False
        self.last_refresh = 0
        self.main_st = self._session()
        self.last_log_key = None
        self.last_ann = None

    # ---------- боты и игроки ----------

    def _load_bots(self):
        path = self.data / "claudebots" / "bots.json"
        try:
            stamp = path.stat().st_mtime
        except OSError:
            stamp = None
        if stamp == self._bots_stamp and self.bots:
            return
        lst = None
        if stamp is not None:
            doc = jsonio.read(path, kind=dict)
            if doc is None:
                return              # мод как раз переписывает список — остаётся прежний
            lst = doc.get("bots")
        self._bots_stamp = stamp
        bots = []
        for d in lst or []:
            try:
                bid = int(d["id"])
            except (KeyError, TypeError, ValueError):
                continue
            names = [d.get("name") or "Бот %d" % bid] + [a for a in d.get("aliases") or [] if isinstance(a, str)]
            bots.append({"id": bid, "name": d.get("name") or "Бот %d" % bid, "color": d.get("color"),
                         "group": d.get("group"), "female": bool(d.get("female")),
                         "events": d.get("events") or "claudebots/%d/events.jsonl" % bid,
                         "names": names})
        self.bots = bots

    def bot(self, bid):
        return next((b for b in self.bots if b["id"] == bid), None)

    def _bot_by_name(self, name):
        n = low(name).strip()
        return next((b for b in self.bots if low(b["name"]) == n), None) if n else None

    def _bot_by_group(self, ch):
        return next((b for b in self.bots if b.get("group") and b["group"] == ch), None)

    def _answers_to(self, b, w):
        return any(is_name_form(w, n) for n in b["names"])

    def _load_players(self):
        path = self.data / "Playerdata" / "playerdata.json"
        try:
            stamp = path.stat().st_mtime
            if stamp == self._pd_stamp:
                return
            players = jsonio.read(path, kind=list, encoding="utf-8-sig")
            if players is None:
                return
            for x in players:
                self._add_player(x.get("LastKnownPlayername"))
            self._pd_stamp = stamp
        except (OSError, TypeError, AttributeError):
            pass

    def _add_player(self, name):
        if name and name != CONSOLE and not self._bot_by_name(name):
            self.players.setdefault(low(name), name)

    # ---------- чтение источников ----------

    def refresh(self, force=False):
        with self.lock:
            now = time.time()
            if not force and now - self.last_refresh < 0.7:
                return
            self.last_refresh = now
            self._load_bots()
            self._load_players()
            if not self.started:
                self.started = True
                self._read_archives()
            self._read_chat_log()
            self._read_main_log()
            for b in self.bots:
                self._read_events(b)
            self._publish()
            self._trim()

    def _read_archives(self):
        """Прошлые запуски сервера (игра хранит пять последних): их логи уже не меняются, читаются один раз."""
        arch = self.logs / "Archive"
        for d in sorted(arch.iterdir()) if arch.is_dir() else []:
            st = self._session()
            for name, handler in (("server-main.log", lambda ln: self._main_line(ln, st)), ("server-chat.log", self._chat_line)):
                f = d / name
                if not f.is_file():
                    continue
                try:
                    with open(f, "rb") as fh:
                        for raw in fh:
                            handler(raw.decode("utf-8", "replace").rstrip("\r\n").lstrip("\ufeff"))
                except OSError:
                    pass
            self.last_log_key = None

    def _read_chat_log(self):
        t = self.tails.setdefault("chat", Tail(self.logs / "server-chat.log"))
        lines, reset = t.read()
        if reset:
            self.last_log_key = None
        for ln in lines:
            self._chat_line(ln)

    def _read_main_log(self):
        t = self.tails.setdefault("main", Tail(self.logs / "server-main.log"))
        lines, reset = t.read()
        if reset:
            self.main_st = self._session()      # сервер перезапущен: новый лог
        for ln in lines:
            self._main_line(ln, self.main_st)

    def _read_events(self, b):
        key = ("ev", b["id"], b["events"])
        path = self.data / b["events"]
        if key not in self.tails:
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            if size < FIRST_OLD:
                # мод только что начал новый файл: конец предыдущего ещё нужен для истории
                for ln in Tail(str(path) + ".old", FIRST_OLD).read()[0]:
                    self._event_line(b, ln)
            self.tails[key] = Tail(path, FIRST_EVENTS)
        lines, _ = self.tails[key].read()
        for ln in lines:
            self._event_line(b, ln)

    @staticmethod
    def _session():
        return {"pending": {}, "online": {}}

    # ---------- строки лога чата ----------

    def _chat_line(self, line):
        m = LINE_RE.match(line)
        if not m:
            # продолжение прошлой строки: перевод строки внутри сообщения
            x = self.msgs.get(self.last_log_key)
            if line.strip() and x and x["kind"] == "msg" and not x["evtext"]:
                x["text"] += "\n" + line
                self.touched.add(x["k"])
            return
        if m.group(2) != "Chat":
            return
        ts = parse_ts(m.group(1))
        c = CHAT_RE.match(m.group(3))
        if ts is None or not c:
            return
        ch = int(c.group(1)) if c.group(1) is not None else None
        author, target, text = c.group(2).strip(), (c.group(3) or "").strip() or None, unescape(c.group(4))
        if quiet_line(author, text):
            self.last_log_key = None            # его продолжение (после «]» перевод строки) не клеится к чужой строке
            return
        obs = {"src": "log", "t": ts, "author": author, "text": text}
        abot = self._bot_by_name(author)
        tbot = self._bot_by_name(target) if target else None
        if ch is None:                              # набрано в окне сервера без «/»: видят все
            obs.update(lane="gen", own=author == CONSOLE)
        elif ch == 0 and target:                    # из уголка: приказ hear, «PlayerA → Клод: …»
            obs.update(lane="panel:%s" % (tbot["id"] if tbot else low(target)), target=target, own=True, via="panel")
        elif ch > 0:
            b = self._bot_by_group(ch) or (abot if target else None) or tbot
            if b:                                   # во вкладке бота: видят только двое
                obs.update(lane="tab:%d" % b["id"], target=target)
            else:                                   # группа игроков
                obs.update(lane="grp:%d" % ch, grp=ch)
        else:
            obs.update(lane="gen")
        if abot:
            obs["abot"] = abot["id"]
        else:
            self._add_player(author)
        self.last_log_key = self._observe(obs)

    # ---------- строки основного лога ----------

    def _main_line(self, line, st):
        m = LINE_RE.match(line)
        if not m:
            return
        ts = parse_ts(m.group(1))
        if ts is None:
            return
        msg = m.group(3).strip()
        if mi := IDENT_RE.match(msg):
            st["pending"][mi.group(1)] = mi.group(3)
        elif mj := JOIN_RE.match(msg):
            name = mj.group(1)
            cid = next((c for c, n in st["pending"].items() if n == name), None)
            st["pending"].pop(cid, None)
            st["online"][cid or "?" + name] = name
            self._add_player(name)
            self._sys(ts, "join", "%s зашёл в игру" % name, [name])
        elif ml := LEAVE_RE.match(msg):
            cid = ml.group(1)
            st["pending"].pop(cid, None)
            name = st["online"].pop(cid, None)
            if name:
                why = ml.group(2).strip()
                lw = why.lower()
                why = ("сервер выключался" if "shutting down" in lw else "исключён" if "kick" in lw
                       else "связь прервалась" if "time" in lw and "out" in lw else why)
                self._sys(ts, "leave", "%s вышел из игры" % name + (" — " + why if why else ""), [name])
        elif ma := ANNOUNCE_RE.match(msg):
            who, text = ma.group(1).strip(), ma.group(2)
            text = text[:-1] if text.endswith(".") else text        # игра дописывает точку
            self.last_ann = (ts, text)
            own = who == CONSOLE
            if not own:
                self._add_player(who)
            self._observe({"src": "main", "t": ts, "lane": "ann", "author": "Объявление" if own else who,
                           "text": text, "own": own, "ann": True})
        elif mb := BCAST_RE.match(msg):
            raw = mb.group(1)
            if raw.startswith("<strong>Admin:</strong>"):
                return                              # строка из окна сервера: она есть в логе чата
            text = unescape(TAG_RE.sub("", raw)).strip()
            if self.last_ann and self.last_ann[1] == text and abs(self.last_ann[0] - ts) <= 3:
                return                              # само объявление: его строка уже есть
            if text:
                self._sys(ts, "bcast", text.replace(CONSOLE, "Админ"), [])
        elif " now running on Port " in msg:
            self._sys(ts, "server", "Сервер запущен", [])
        elif msg.startswith("Stopped the server"):
            self._sys(ts, "server", "Сервер остановлен", [])

    # ---------- события ботов ----------

    def _event_line(self, b, ln):
        if not ln or ln.startswith('{"type":"task"') or ln.startswith('{"type":"bot"'):
            return                                  # ход работ — не чат (их тысячи)
        try:
            e = json.loads(ln)
        except ValueError:
            return
        if isinstance(e, dict):
            self._event(b, e)

    def _event(self, b, e):
        kind, t = e.get("type"), e.get("t")
        if not isinstance(t, (int, float)):
            return
        src, bid, bname = "e%d" % b["id"], b["id"], b["name"]
        if kind == "chat":
            frm, text = str(e.get("from") or "?"), str(e.get("text") or "")
            if e.get("internal") or quiet_line(frm, text):
                return
            heard = {"toBot": bool(e.get("toBot"))}
            if e.get("handled"):
                heard["handled"] = e["handled"]
            if e.get("why"):
                heard["why"] = e["why"]             # почему строка этому боту: name, near, near-talk, talk, nearest, at, tab, panel
            obs = {"src": src, "t": t, "author": frm, "text": text, "heard": {bid: heard}, "ev": True}
            if e.get("line"):
                obs["line"] = e["line"]             # мод с 10.10: один номер во всех копиях строки
            if e.get("why") == "place" and isinstance(e.get("channel"), int) and e["channel"] > 0:
                obs.update(lane="grp:%d" % e["channel"], grp=e["channel"])     # чат посёлка (12.10)
                if e.get("via") == "panel":
                    obs.update(own=True, via="panel")
            elif e.get("via") == "panel" and e.get("why") == "panel":
                obs.update(lane="panel:%d" % bid, target=bname, own=True, via="panel")
            elif e.get("via") == "panel":           # строка всем из уголка: в общем чате, как слова игрока
                obs.update(lane="gen", own=True, via="panel")
            elif e.get("tab"):
                obs.update(lane="tab:%d" % bid, target=bname)
            elif isinstance(e.get("channel"), int) and e["channel"] > 0 and not self._bot_by_group(e["channel"]):
                obs.update(lane="grp:%d" % e["channel"], grp=e["channel"])
            else:
                obs.update(lane="gen")
            if e.get("handled") or e.get("via"):
                obs["s"] = t - REACTED              # мод отметил строку уже после своей реакции на неё
            fb = e.get("fromBot")
            if fb:
                obs["abot"] = fb
            elif self._bot_by_name(frm):
                obs["abot"] = self._bot_by_name(frm)["id"]
            else:
                self._add_player(frm)
            self._observe(obs)
        elif kind == "say":
            obs = {"src": src, "t": t, "author": bname, "abot": bid, "text": str(e.get("text") or ""), "ev": True}
            if e.get("line"):
                obs["line"] = e["line"]             # строка бота боту лично (с 10.10): тот же номер у получателя — одно сообщение
            if isinstance(e.get("channel"), int) and e["channel"] > 0 and (e.get("place") is not None or e.get("why") == "place"):
                obs.update(lane="grp:%d" % e["channel"], grp=e["channel"])     # в чат своего посёлка (12.10)
            elif e.get("to"):
                obs.update(lane="tab:%d" % bid, target=str(e["to"]))
                # e216: письмо тому, кого нет в игре (мод: letter) — ещё не доставлено; при входе мод отдаёт его
                # с «(пока тебя не было)». Без пометки одно письмо выглядело как два личных сообщения.
                if e.get("letter"):
                    obs["letter"] = "wait"
                elif obs["text"].startswith("(пока тебя не было)"):
                    obs["letter"] = "given"
            else:
                obs.update(lane="gen")
                if e.get("aloud"):                  # мод с 10.10: вслух, слышно только в 16 м (в общий чат боты не пишут)
                    obs["aloud"] = True
                if e.get("re"):                     # мод с 10.10: кому бот говорит (по имени) или кому отвечает
                    obs.update(re=str(e["re"]), reHow=str(e.get("reHow") or "reply"))
            self._observe(obs)
        elif kind == "tab":
            who = str(e.get("from") or "?")
            self._sys(t, "tab", "%s открыл разговор с %s (ПКМ по боту)" % (who, bname), [who, bname], bid, s=t - REACTED)
        elif kind == "gift":
            who = str(e.get("from") or "?")
            self._sys(t, "gift", "%s подарил %s: %s ×%s" % (who, bname, short_code(e.get("what")), e.get("n")), [who, bname], bid)
        elif kind == "rep":
            who, delta = str(e.get("player") or "?"), e.get("delta") or 0
            sign = "+" if delta > 0 else "−" if delta < 0 else ""
            self._sys(t, "rep", "%s: отношение к %s %s%s → %s (%s)%s" % (
                bname, who, sign, ("%g" % abs(delta)), ("%g" % (e.get("rep") or 0)), e.get("level") or "",
                ", " + why_ru(e.get("why")) if e.get("why") else ""), [who, bname], bid)
        elif kind == "deal":
            if e.get("event") == "bought":
                want, who = e.get("want") or {}, str(e.get("player") or "?")
                self._sys(t, "deal", "%s принёс %s: %s ×%s" % (who, bname, want.get("text") or short_code(want.get("what")), e.get("got")),
                          [who, bname], bid)
                return
            d = e.get("deal") or {}
            who = str(d.get("player") or "?")
            state = DEAL_STATES.get(e.get("event"), e.get("event") or "")
            note = d.get("note")
            self._sys(t, "deal", "Сделка №%s · %s и %s: %s — %s · %s%s" % (
                d.get("id", "?"), bname, who, d.get("text") or "", goods(d.get("price")), state,
                " (%s)" % note if note and note != "refunded" else " (вещи возвращены)" if note == "refunded" else ""),
                [who, bname], bid)

    # ---------- склейка копий ----------

    def _observe(self, obs):
        """Наблюдение строки из одного источника: склеивается с её копией из другого источника или становится сообщением."""
        obs.setdefault("s", obs["t"])
        # 12.10: a line from the panel to every resident of a settlement goes to each of them separately (hear): their
        # copies are one message to several bots, not several messages — one key for all panel lanes.
        panel = obs["lane"].startswith("panel:")
        tk = ("panel:*" if panel else obs["lane"], low(obs["author"]), text_key(obs["text"]))
        best = None
        # Копии одной строки у разных ботов мод метит одним номером: склейка по нему точная.
        ln = obs.get("line")
        if ln and ln in self.lines:
            m = self.msgs.get(self.lines[ln])
            if m and obs["src"] not in m["src"]:
                best = (0, m)
        if best is None:
            for key in self.index.get(tk, ()):
                m = self.msgs.get(key)
                if not m:
                    continue
                other_bot = panel and obs["lane"] not in (m.get("plist") or ())
                if obs["src"] in m["src"] and not other_bot:
                    continue
                if ln and m.get("line") and m["line"] != ln and not panel:     # (each bot's copy has its own number)
                    continue                        # у обеих есть номера, и они разные: это разные строки
                d = abs(m["t"] - obs["t"])
                if d <= WINDOW and (best is None or d < best[0]):
                    best = (d, m)
        if best:
            m = best[1]
        else:
            self.order += 1
            m = {"k": "m%d" % self.order, "kind": "msg", "order": self.order, "lane": obs["lane"], "author": obs["author"],
                 "abot": None, "target": None, "text": obs["text"], "evtext": False, "src": set(), "heard": {},
                 "own": False, "via": None, "ann": False, "grp": None, "tlog": None, "tev": None, "sev": None,
                 "re": None, "reHow": None, "line": None, "aloud": False, "letter": None, "t": obs["t"], "s": None}
            self.msgs[m["k"]] = m
            self.index.setdefault(tk, []).append(m["k"])
        if ln:
            m["line"] = m["line"] or ln
            self.lines[ln] = m["k"]
        if panel:
            pl = m.setdefault("plist", [])
            if obs["lane"] not in pl:
                pl.append(obs["lane"])
            if len(pl) > 1:
                m["lane"] = "panel:*"               # одна строка нескольким ботам (все жители места)
        m["src"].add(obs["src"])
        for f in ("abot", "target", "via", "grp", "re", "reHow", "letter"):
            if obs.get(f) is not None and m[f] is None:
                m[f] = obs[f]
        m["own"] = m["own"] or bool(obs.get("own"))
        m["ann"] = m["ann"] or bool(obs.get("ann"))
        m["aloud"] = m.get("aloud") or bool(obs.get("aloud"))
        m["heard"].update(obs.get("heard") or {})
        if obs.get("ev"):
            if not m["evtext"]:
                m["text"], m["evtext"] = obs["text"], True      # в событиях текст точный, без &lt; и разрывов
            m["tev"] = obs["t"] if m["tev"] is None else min(m["tev"], obs["t"])
            m["sev"] = obs["s"] if m["sev"] is None else min(m["sev"], obs["s"])
        else:
            m["tlog"] = obs["t"] if m["tlog"] is None else min(m["tlog"], obs["t"])
        self._place(m, m["tev"] if m["tev"] is not None else m["tlog"],
                    m["sev"] if m["sev"] is not None else m["tlog"] + 0.5)     # в логе время до секунды
        return m["k"]

    def _sys(self, t, kind, text, who, bot=None, s=None):
        self.order += 1
        m = {"k": "s%d" % self.order, "kind": "sys", "order": self.order, "sys": kind, "text": text,
             "who": [w for w in who if w], "b": bot, "t": t, "s": None}
        self.msgs[m["k"]] = m
        self._place(m, t, t if s is None else s)

    def _place(self, m, t, s):
        m["t"] = t
        if m["s"] == s:
            self.touched.add(m["k"])
            return
        if m["s"] is not None:
            i = bisect.bisect_left(self.timeline, (m["s"], m["order"], m["k"]))
            if i < len(self.timeline) and self.timeline[i][2] == m["k"]:
                del self.timeline[i]
        m["s"] = s
        bisect.insort(self.timeline, (s, m["order"], m["k"]))
        self.touched.add(m["k"])

    def rooms(self):
        """Чаты посёлков, как их завёл мод (claudebots/chats-state.json, 12.10): {номер группы: {key, name, bots}}."""
        path = self.data / "claudebots" / "chats-state.json"
        try:
            stamp = path.stat().st_mtime
        except OSError:
            return {}
        if getattr(self, "_rooms", None) and self._rooms[0] == stamp:
            return self._rooms[1]
        out = {}
        doc = jsonio.read(path, {}, kind=dict)
        for key, r in (doc.get("places") or {}).items():
            if isinstance(r, dict) and isinstance(r.get("group"), int):
                out[r["group"]] = dict(r, key=key)
        self._rooms = (stamp, out)
        return out

    # ---------- кому адресовано ----------

    def _named(self, m):
        """Боты и игроки, названные в тексте по имени (кроме автора)."""
        ws = words(m["text"])
        bots = [b for b in self.bots if b["id"] != m["abot"] and any(self._answers_to(b, w) for w in ws)]
        me = low(m["author"])
        players = [p for k, p in self.players.items() if k != me and any(is_name_form(w, p) for w in ws)]
        return bots, players

    def _addressees(self, m):
        lane = m["lane"]
        if lane.startswith("tab:"):
            bid = int(lane[4:])
            if m["abot"] == bid:                    # бот отвечает во вкладке (или письмо: ждёт входа / отдано при входе)
                return [{"n": m["target"] or "?", "how": {"wait": "letter", "given": "given"}.get(m.get("letter"), "tab")}]
            b = self.bot(bid)
            return [{"n": b["name"] if b else m["target"] or "?", "b": bid, "how": "tab"}]
        if lane == "panel:*":
            out = []
            for pl in m.get("plist") or []:
                b = self.bot(int(pl[6:])) if pl[6:].isdigit() else None
                out.append({"n": b["name"] if b else pl[6:], "b": b["id"] if b else None, "how": "panel"})
            return out
        if lane.startswith("panel:"):
            b = self.bot(int(lane[6:])) if lane[6:].isdigit() else None
            return [{"n": b["name"] if b else m["target"] or "?", "b": b["id"] if b else None, "how": "panel"}]
        if lane.startswith("grp:"):
            room = self.rooms().get(m["grp"]) if m.get("grp") else None
            if not room:
                return []
            return [{"n": b["name"], "b": b["id"], "how": "place"} for b in (self.bot(x) for x in room.get("bots") or [])
                    if b and b["id"] != m["abot"]]
        if lane != "gen" and lane != "ann":
            return []
        out, seen = [], set()
        named_bots, named_players = self._named(m)
        named_ids = {b["id"] for b in named_bots}
        for bid, h in sorted(m["heard"].items()):
            if h.get("toBot") and bid != m["abot"]:
                b = self.bot(bid)
                # строку игрока без имени мод отдаёт сам; с 10.10 он пишет почему (why), раньше — только догадка
                why = h.get("why")
                if why == "name" or bid in named_ids or m["abot"]:
                    how = "named"
                elif why in ("near", "near-talk"):
                    how = "near"
                elif why == "talk":
                    how = "talk"
                elif why in ("nearest", "at"):
                    how = "nearest"
                elif why in ("group", "only"):
                    how = why
                else:
                    how = "guess"
                out.append({"n": b["name"] if b else "Бот %s" % bid, "b": bid, "how": how})
                seen.add(bid)
        for b in named_bots:
            if b["id"] not in seen:
                # назван, но мод отдал строку не ему (если этот бот её вообще слышал)
                out.append({"n": b["name"], "b": b["id"], "how": "mention" if b["id"] in m["heard"] else "named"})
        for p in named_players:
            out.append({"n": p, "how": "named"})
        if m["abot"] and lane == "gen" and m.get("re") and not any(low(x["n"]) == low(m["re"]) for x in out):
            # мод сам сказал, к кому бот обращается (по имени) или кому отвечает
            rb = self._bot_by_name(m["re"])
            x = {"n": m["re"], "how": "named" if m.get("reHow") == "named" else "reply"}
            if rb:
                x["b"] = rb["id"]
            out.append(x)
        if not out and m["abot"] and lane == "gen" and not m.get("aloud"):
            # (сказанное вслух мод с 10.10 отмечает сам: ответ собеседнику он отправил бы лично, во вкладку)
            r = self._reply_to(m)
            if r:
                out.append({"n": r, "how": "reply"})
        for x in out:
            if x.get("b") is None:
                x.pop("b", None)
        return out

    def _reply_to(self, m):
        """Строка бота без имени: ответ игроку, с которым он только что говорил (тот к нему обращался или бот к нему)."""
        i = bisect.bisect_left(self.timeline, (m["s"], m["order"], m["k"]))
        bid = m["abot"]
        for s, _, key in reversed(self.timeline[max(0, i - 400):i]):
            if m["s"] - s > REPLY:
                break
            x = self.msgs.get(key)
            if not x or x["kind"] != "msg":
                continue
            if x["abot"] == bid:
                if x["lane"] == "tab:%d" % bid and x["target"]:
                    return x["target"]
                ps = self._named(x)[1]
                if ps:
                    return ps[0]
            elif x["abot"] is None and not x["own"] or "panel:%d" % bid in (x.get("plist") or (x["lane"],)):
                to_me = "panel:%d" % bid in (x.get("plist") or (x["lane"],))
                if x["lane"] == "tab:%d" % bid or to_me or (x["heard"].get(bid) or {}).get("toBot"):
                    return x["author"]
        return None

    # ---------- выдача ----------

    def _pub(self, m):
        if m["kind"] == "sys":
            p = {"k": m["k"], "kind": "sys", "sys": m["sys"], "t": round(m["t"], 2), "s": round(m["s"], 3), "o": m["order"],
                 "text": m["text"], "who": m["who"]}
            if m["b"]:
                p["b"] = m["b"]
            return p
        p = {"k": m["k"], "kind": "msg", "t": round(m["t"], 2), "s": round(m["s"], 3), "o": m["order"],
             "a": m["author"], "text": m["text"], "src": "+".join(sorted(m["src"]))}
        if m["abot"]:
            p["ab"] = m["abot"]
        lane = m["lane"]
        if lane.startswith("tab:"):
            p["tab"] = int(lane[4:])
        if m["grp"]:
            p["grp"] = m["grp"]
            room = self.rooms().get(m["grp"])
            if room:
                p["room"] = room.get("key")
        for f in ("own", "ann", "aloud"):
            if m.get(f):
                p[f] = 1
        if m["via"]:
            p["via"] = m["via"]
        to = self._addressees(m)
        if to:
            p["to"] = to
        done = [{"b": bid, "w": h["handled"], "say": HANDLED.get(h["handled"], h["handled"])}
                for bid, h in sorted(m["heard"].items()) if h.get("handled")]
        if done:
            p["done"] = done
        return p

    def _publish(self):
        """Новые и изменённые сообщения получают следующий id. Ответ бота зависит от строк до него — их тоже пересчитать."""
        if not self.touched:
            return
        keys = {k for k in self.touched if k in self.msgs}
        self.touched = set()
        if not keys:
            return
        lo = min(self.msgs[k]["s"] for k in keys)
        hi = max(self.msgs[k]["s"] for k in keys)
        i = bisect.bisect_left(self.timeline, (lo,))
        for s, _, key in self.timeline[i:]:
            if s > hi + REPLY:
                break
            x = self.msgs.get(key)
            if x and x["kind"] == "msg" and x["abot"]:
                keys.add(key)
        for key in sorted(keys, key=lambda k: (self.msgs[k]["s"], self.msgs[k]["order"]) if k in self.msgs else (0, 0)):
            m = self.msgs.get(key)
            if not m:
                continue
            p = self._pub(m)
            if p != m.get("pub"):
                m["pub"] = p
                self.ver += 1
                m["id"] = self.ver

    def _trim(self):
        extra = len(self.timeline) - KEEP
        if extra <= 0:
            return
        for _, _, key in self.timeline[:extra]:
            m = self.msgs.pop(key, None)
            if m and m["kind"] == "msg":
                lst = self.index.get((m["lane"], low(m["author"]), text_key(m["text"])))
                if lst and key in lst:
                    lst.remove(key)
        del self.timeline[:extra]

    def since(self, since=0, epoch=None, limit=2500):
        """Сообщения с id больше since по возрастанию id. Другая эпоха — панель перезапускалась: всё с начала."""
        self.refresh()
        with self.lock:
            reset = epoch != self.epoch
            if reset:
                since = 0
            items = sorted((m for m in self.msgs.values() if m.get("id", 0) > since), key=lambda m: m["id"])
            more = len(items) > limit
            items = items[:limit]
            return {"epoch": self.epoch, "reset": reset, "upto": items[-1]["id"] if more else max(self.ver, since),
                    "more": more, "msgs": [dict(m["pub"], id=m["id"]) for m in items],
                    "bots": [{k: b[k] for k in ("id", "name", "color", "group", "female")} for b in self.bots]}


def main():
    import argparse
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Лента игрового чата текстом (ничего не пишет)")
    ap.add_argument("data", nargs="?", default=str(Path.home() / "VintageStoryServer"))
    ap.add_argument("-n", type=int, default=60, help="сколько последних сообщений показать")
    a = ap.parse_args()
    started = time.time()
    feed = ChatFeed(a.data)
    res = feed.since(0, limit=10 ** 9)      # all of it: since() pages from the oldest, and the last -n are wanted
    msgs = sorted(res["msgs"], key=lambda m: (m["s"], m["o"]))
    print("%d сообщений за %.2f с" % (len(msgs), time.time() - started))
    hows = {"named": "", "guess": "?", "near": " (рядом)", "talk": " (собеседник)", "nearest": " (ближайший)",
            "reply": " (ответ)", "mention": " (упомянут)", "tab": " (вкладка)", "panel": " (из уголка)",
            "group": " (всем)", "only": " (один в мире)"}
    for m in msgs[-a.n:]:
        t = time.strftime("%d.%m %H:%M:%S", time.localtime(m["t"]))
        if m["kind"] == "sys":
            print(t, "   ·", m["text"])
            continue
        to = ", ".join(x["n"] + hows.get(x["how"], "") for x in m.get("to") or [])
        done = "; ".join("бот %s сразу: %s" % (d["b"], d["say"]) for d in m.get("done") or [])
        print(t, ("[свое] " if m.get("own") else "") + m["a"] + (" → " + to if to else " (вслух)" if m.get("aloud") else "") + ":", m["text"].replace("\n", " / ")[:150],
              ("  {" + done + "}") if done else "", "  <" + m["src"] + ">")


if __name__ == "__main__":
    main()
