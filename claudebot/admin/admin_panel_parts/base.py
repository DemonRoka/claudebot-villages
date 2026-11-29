"""Part of admin_panel.py (stage Д4, 28.11): constants, panel settings, log regexes, Sessions.

Not importable alone: admin_panel.py executes this file into its own namespace (exec, in the order of admin_panel.SPLIT_PARTS),
so every name here lives in the module `admin_panel`: tests' patch.object(admin_panel, ...) and `admin_panel.X` work as before.
"""
if False:       # never runs: tells the compiler which names admin_panel.py imports, so `re.sub(...)` compiles as in one file
    import argparse, collections, datetime as dt, json, math, os, re, shutil, socket, subprocess, sys, threading, time, urllib.parse, webbrowser, jsonio, jsonio, servicework
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from pathlib import Path
    from buildings import Library
    from chatfeed import ChatFeed
    from translocators import Translocators
    from worldmap import WorldMap
    from icons import Icons
# Папка кода жителей: панель лежит в claudebot/admin/ (перестройка 10.11, docs/restructure-inventory.md) — это родитель;
# прежняя раскладка (admin/ рядом с claudebot/) — сосед. CLAUDEBOT_DIR — явно.
CODE = (Path(os.environ["CLAUDEBOT_DIR"]) if os.environ.get("CLAUDEBOT_DIR")
        else HERE.parent if (HERE.parent / "brains.py").exists() else HERE.parent / "claudebot")
GAME_DIR = Path(os.environ.get("APPDATA", "")) / "Vintagestory"
WAYPOINT_ICONS = GAME_DIR / "assets" / "survival" / "textures" / "icons" / "worldmap"    # значки меток карты из игры
GAME_CLIENT = GAME_DIR / "Vintagestory.exe"     # клиент игры: «🎮 Играть» на «Обзоре» открывает его сразу на этом сервере
GAME_WAIT = 600         # сколько секунд «Играть» ждёт, пока выключенный сервер загрузится
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
WARN_AT = (60, 30, 10)  # за сколько секунд до выключения напоминать игрокам
MOD_MIN = (1, 2, 0)     # с этой версии мод AdminLink принимает команды
SETTINGS_MOD = (1, 3, 0)  # а с этой — меняет настройки мира и сервера
# Настройки сервера, которые панель показывает: ключ -> вид значения
SERVER_SETTINGS = {"ServerName": "text", "WelcomeMessage": "text", "MaxClients": "int", "Password": "password",
                   "WhitelistMode": "whitelist", "AllowPvP": "bool", "PassTimeWhenEmpty": "bool",
                   "KickClientsAfterAfkSeconds": "int", "EntitySpawning": "bool", "MaxChunkRadius": "int"}
SERVER_LIMITS = {"MaxClients": (1, 1000), "KickClientsAfterAfkSeconds": (0, 86400), "MaxChunkRadius": (2, 64)}
WHITELIST_MODES = {"default": 0, "off": 1, "on": 2}     # EnumWhitelistMode в serverconfig.json
# Тяжёлые части /api/state (28.11, docs/panel-ux-review-2026-11-28.md № 1): страница просит их отдельно (/api/part) и
# только когда версия сменилась. village — доска без заказов, журналов и зон; projects и vlog — заказы с чертежами и
# журналы деревень по месту ("base" — база игрока); zones — зоны; minds — характер; bots — список ботов; life — «Жизнь».
PARTS = ("village", "projects", "vlog", "zones", "minds", "bots", "life")
VILLAGE_PARTS = ("village", "projects", "vlog", "zones")
INVENTORIES = ("hotbar", "backpack", "character", "craftinggrid", "mouse")
# Одежда, в которой мод ClaudeBot выпускает ботов (слоты окна персонажа), — для предпросмотра внешности
BOT_OUTFIT = [{"i": 2, "code": "game:clothes-upperbody-commoner-shirt"}, {"i": 3, "code": "game:clothes-lowerbody-commoner-trousers"},
              {"i": 4, "code": "game:clothes-foot-commoner-boots"}, {"i": 11, "code": "game:clothes-upperbodyover-commoner-coat"}]
MOD_ERRORS = {
    "offline": "Игрок уже не в игре",
    "changed": "Инвентарь успел измениться — попробуйте ещё раз",
    "cannot": "Этот слот не принимает такой предмет",
    "bag-full": "Без этого рюкзака вещи не поместятся в сумке — сначала освободите места",
    "empty": "Исходный слот пуст",
    "same": "Это тот же слот",
    "bad-slot": "Такого слота нет",
    "bad-args": "Неверная команда",
    "timeout": "Сервер не ответил (возможно, идёт сохранение) — попробуйте ещё раз",
}

PANEL_SETTINGS = "admin-panel-settings.json"     # настройки самой панели в папке данных сервера (переживают её перезапуск)
OVERSEER_EVERY = 30                                # раз в столько секунд панель смотрит, жива ли служба (смотритель — в ней)
SERVICE_GAP = 90                                   # служба молчит меньше стольких секунд — это её перезапуск, а не смерть
_MAKE_LOCK = threading.Lock()                      # один Life и один смотритель на панель (их зовут и монитор, и страница)


def load_panel_settings(data):
    """admin-panel-settings.json: autoRestart — перезапускать упавший сервер, startServerOnLaunch — запускать сервер,
    когда запускается панель (если он выключен)."""
    return jsonio.read(Path(data) / PANEL_SETTINGS, {}, kind=dict)


def save_panel_settings(data, **values):
    path = Path(data) / PANEL_SETTINGS
    s = load_panel_settings(data)
    s.update(values)
    jsonio.write(path, s, indent=1)
    return s


LINE_RE = re.compile(r"^(\d{1,2}\.\d{1,2}\.\d{4} \d{1,2}:\d{2}:\d{2})(?:\.\d+)? \[(\w+)\] (.*)$")
IDENT_RE = re.compile(r"^Client (\d+) uid (\S+) attempting identification\. Name: (.+)$")
JOIN_RE = re.compile(r"^(.+?) \[(?:::ffff:)?([^\]]+)\]:\d+ joins\.$")
LEAVE_RE = re.compile(r"^Client (\d+) disconnected[.:]")
NOISE_RE = re.compile(r"Autosaving|Saved |Offthread save|ticking has been|Defragmented|Mods and systems notified|"
                      r"Will do offthread|World saved|resuming game calendar|pausing game calendar|"
                      r"^Оно |^Один последний|^Затем всё|^Воды убывают")


def parse_ts(s):
    try:
        return dt.datetime.strptime(s, "%d.%m.%Y %H:%M:%S").timestamp()
    except ValueError:
        return None


class Sessions:
    """Разбирает server-main.log: кто когда зашёл и вышел."""

    def __init__(self):
        self.pending = {}   # cid -> (name, uid)
        self.online = {}    # name -> session
        self.closed = []    # законченные сеансы
        self.first_ts = None
        self.last_ts = None

    def feed(self, line):
        m = LINE_RE.match(line)
        if not m:
            return None
        ts = parse_ts(m.group(1))
        if ts:
            self.first_ts = self.first_ts or ts
            self.last_ts = ts
        msg = m.group(3).strip()
        if mi := IDENT_RE.match(msg):
            self.pending[mi.group(1)] = (mi.group(3), mi.group(2))
        elif mj := JOIN_RE.match(msg):
            name, ip = mj.group(1), mj.group(2)
            cid, uid = next(((c, u) for c, (n, u) in self.pending.items() if n == name), (None, ""))
            self.pending.pop(cid, None)
            self.online[name] = dict(name=name, uid=uid, ip=ip, cid=cid, start=ts, end=None)
            return ("join", name, ts)
        elif ml := LEAVE_RE.match(msg):
            cid = ml.group(1)
            self.pending.pop(cid, None)
            for name, s in list(self.online.items()):
                if s["cid"] == cid:
                    s["end"] = ts
                    self.closed.append(self.online.pop(name))
                    return ("leave", name, ts)
        return None

    def close_all(self):
        for s in self.online.values():
            s["end"] = self.last_ts
            self.closed.append(s)
        self.online = {}
