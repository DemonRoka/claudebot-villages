"""Уголок админа для сервера Vintage Story.

Локальная веб-панель (http://127.0.0.1:8765): запуск и остановка сервера, консоль,
игроки онлайн и история заходов, объявления, кик/бан, резервные копии.

Сервер, запущенный из панели, управляется через его консоль (stdin). Любым сервером, на котором
стоит мод AdminLink 1.2+, панель управляет ещё и через мод: команды кладутся в admin-cmd.txt в папке
данных, ответ приходит в admin-cmd-result.txt. Так работают перенос предметов в инвентаре игрока и
управление сервером, запущенным не из панели (или оставшимся после перезапуска панели). Без мода
такой сервер панель только наблюдает по логам.

    python admin/admin_panel.py [--data PATH] [--port 42420] [--http 8765] [--no-browser]
"""
import argparse
import collections
import datetime as dt
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio
import servicework          # the helpers the service and the panel share (a bot's orders, rebuilds' list, genitive)

from buildings import Library
from chatfeed import ChatFeed
from translocators import Translocators
from worldmap import WorldMap

try:
    from icons import Icons
except ImportError:         # нет numpy/Pillow — панель работает, но без иконок
    Icons = None

HERE = Path(__file__).resolve().parent


# The parts of this module (claudebot/admin/admin_panel_parts/*.py): executed, in this order, into this very namespace, so every
# function still lives in the module `admin_panel` (tests patch admin_panel.X, other modules call admin_panel.X). Each part holds
# one topic; none is importable alone. SOURCE_FILES: admin_panel.py and its parts, for whatever reads the source as text.
SPLIT_PARTS = ("base", "handler", "launch", "panel_server", "panel_bots", "panel_services", "panel_views", "panel_village", "panel_settings", "panel_chat", "panel_state", "panel_soul")
SOURCE_FILES = (os.path.abspath(__file__),) + tuple(os.path.join(HERE, "admin_panel_parts", p + ".py") for p in SPLIT_PARTS)


def _load_parts():
    doc = __doc__                      # the part's own docstring would replace the module's when exec'd
    for path in SOURCE_FILES[1:]:
        with open(path, encoding="utf-8") as f:
            exec(compile(f.read(), path, "exec"), globals())
    globals()["__doc__"] = doc


_load_parts()


class Panel(_PanelServer, _PanelBots, _PanelServices, _PanelViews, _PanelVillage, _PanelSettings, _PanelChat, _PanelState, _PanelSoul):
    def __init__(self, data, port, exe):
        self.data, self.port, self.exe = Path(data), port, Path(exe)
        self.logs = self.data / "Logs"
        self.lock = threading.RLock()
        self.send_lock = threading.Lock()
        self.log_lock = threading.Lock()
        self.mod_lock = threading.Lock()
        self.mod_seq = 0
        self.proc = None
        self.ready = False             # свой сервер написал «now running»
        self.stopping = False
        self.want_restart = False
        self.prefs = load_panel_settings(self.data)            # переживают перезапуск панели
        self.auto_restart = bool(self.prefs.get("autoRestart"))
        self.monitor_ready = threading.Event()                 # монитор обошёл всё один раз (известно, запущен ли сервер)
        # первые шаги — не сразу: панель сначала прочтёт состояние (и вторая копия панели, не занявшая порт, успеет выйти)
        self._life, self._life_retry, self._life_err, self._life_next, self._life_cache = None, 0, None, time.time() + 15, None
        self._ov, self._ov_retry, self._ov_err, self._ov_next = None, 0, None, time.time() + 20
        self._costs_cache = None
        self.countdown = None          # {"action", "at", "warned"}
        self.ext_pid = None
        self.mem_mb = None
        self.game_pid = None           # открытый клиент игры (Vintagestory.exe), монитор смотрит раз в три обхода
        self.game_wait = False         # «Играть» ждёт, пока сервер загрузится, и тогда откроет игру
        self.console = collections.deque(maxlen=1500)
        self.lib = Library(self.data)      # библиотека построек: типы зданий из чертежей ботов, здания на местах
        self.chat = ChatFeed(self.data)    # общий чат, вкладки ботов, строки из уголка, заходы — одной лентой (/api/chat)
        self.events = collections.deque(maxlen=200)
        self.seq = 0
        self.notice = ""
        self._pd, self._pd_stamp = [], None
        self.history = self._load_history()
        self.live = None               # данные мода AdminLink: положение и инвентарь игроков
        self.live_at = 0               # когда мод последний раз их записал
        self.npcs = []                 # боты-компаньоны в мире (мод ClaudeBot): записи как у игроков, с пометкой npc
        self.bots = []                 # список ботов: и те, кого сейчас нет в мире
        self.npc_mod = False           # мод ClaudeBot на сервере работает (файл состояния свежий)
        self._rules_lock, self._rules_busy = threading.Lock(), False     # «Правила жителей» до запуска (panel-rules.json)
        self._svc_seen = 0             # когда служба деревень последний раз была жива
        self._vil, self._vil_at = None, None   # доска деревни (claudebot/village.py), прочитанная при этих отметках файлов
        # тяжёлые части состояния (28.11, docs/panel-ux-review-2026-11-28.md № 1): имя -> (версия, JSON, когда собрана)
        self._parts, self._parts_lock = {}, threading.Lock()
        self._code_seen, self._code_check = {}, (0.0, [])     # файлы кода панели при загрузке; что поменялось с тех пор
        self.settings = None           # admin-worldconfig.json: какие есть настройки мира и сервера и их значения
        self.settings_at = 0
        self.map = WorldMap()
        self.map.set_save(self.world_file())     # карта рисуется из сохранения мира (worldmap.py)
        self.map.set_data(self.data)             # превью всего мира мод кладёт в claudebots/mappreview (mappreview.py)
        self.tl = Translocators(self.data, self.world_file, lambda: self.spawn)    # телепорты: читаются из сохранения по запросу
        self.spawn = self._default_spawn()
        self.icons = Icons(self.data) if Icons else None
        self.cur = Sessions()
        self._main_pos = 0
        self._main_buf = b""
        self._read_main(initial=True)
        self.chat.refresh(force=True)
        threading.Thread(target=self._monitor, daemon=True).start()
        # Жители, «Деревня живёт», смотритель и инженер, механические заказы, итоги перестроек и точки возрождения живут в
        # службе (claudebot/service.py) — отдельном процессе, который переживает перезапуск панели; панель её только
        # запускает и показывает (с 28.11, этап Д1, своих агентов, шагов жизни и смотрителя у панели нет совсем).
        self._ensure_service()

    SAVEGAME_TRIES = 3      # «файл мира занят» при запуске — столько повторов, через SAVEGAME_WAIT с

    SAVEGAME_WAIT = 20

    # «Правила жителей» при выключенном сервере (28.11, обзор панели № 7). Голод, пермасмерть и «мобы на жителей» мод
    # держит в сохранении мира (Manager.cs LoadList: «claudebot-list»), bots.json — лишь его копия, её мод перепишет при
    # запуске. Поэтому без мода правило ложится в claudebots/panel-rules.json, а панель отдаёт его моду приказом, как
    # только мод ожил, и убирает из файла. Агенты, характер и «настороже» — свои файлы, они работают и без сервера.
    RULE_KEYS = ("hungerScale", "permadeath", "hostileToBots")

    BOT_ERRORS = {
        "a name of 2 to 24 letters, please": "Имя — от 2 до 24 букв",
        "no < > { } \" \\ in a name": "В имени нельзя < > { } \" \\",
    }

    # ---------- нужды жителя вручную (НПС → Боты → Нужды: −, +, «выкл») ----------
    # 13.10: «поднять уровень нужд вручную как админ, через плюсик и минусик у шкал в меню нужд» и «кнопка
    # отключения нужды: перестаёт тикать и ставится в максимальном запасе на паузу». Бодрость и досуг — характер
    # (claudebot/mind.py, просьба в mind-in.jsonl, Keeper.nudge — сразу); сытость — тело бота в игре: консоль
    # `/entity cmd e[id=<сущность>] setattr float hunger/currentsaturation N`; выключенную панель держит на максимуме.
    NEED_STEP = 0.1

    # ---------- генплан (14.10: «унифицировать планирование… 3D-вид в уголке, летать по серверу и смотреть
    # будущую постройку в реальной среде»): claudebot/genplan.py собирает план, terrain.py читает снимки местности мода ----------

    _GP_LOCK = threading.Lock()

    # ---------- инженер-конвейер (17.10, dev/engineer.py — живёт в службе) ----------
    _ENG_NOISE = re.compile(r"(^|/)logs/|\.pid$|server\.log$|panel-restart\.json$|/sandbox")

    # ---------- чат: сообщение из уголка ----------

    FROM_RE = re.compile(r"[\w .\-]{2,24}")
    GROUP_WORDS = ("всем", "боты", "ботам", "деревенские", "деревенским", "жители", "жителям", "селяне", "селянам",
                   "соседи", "соседям", "ребята", "народ")             # as Manager.AllBotsWords in the mod

    # «НПС → Поселения → Община → Системные агенты деревни» (22.11.2026, docs/village-elder.md): смотритель, инженер,
    # архитектор и староста — у каждого свой выключатель на деревню (village.set_agent). GET /api/village-agents?place=<id>,
    # POST /api/village-agents {op: set|model|budget|run|texts, place, …}. Для базы (без деревни) агентов нет.
    AGENT_INFO = (
        ("overseer", "Смотритель", "следит за работоспособностью и ошибками жителей деревни"),
        ("engineer", "Инженер", "чинит проблемы, найденные смотрителем и игроками"),
        ("architect", "Архитектор", "помогает с постройками и планировкой деревни"),
        ("elder", "Староста", "раз в игровой день разбирает продвижение деревни и подсказывает, куда идти дальше"),
    )

    # ---------- 22.11.2026: окно разговора со старостой («Поселения → Староста»); docs/village-elder.md ----------
    # The panel only carries text and pictures to village_elder (the service answers); nothing here is seen in the game.
    ELDER_CHAT_NO = "Староста ещё не подключён"
    ELDER_IMG_MAX = 5 * 1024 * 1024
    ELDER_IMG_COUNT = 2
    ELDER_TEXT_MAX = 4000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=None, help="папка данных одного сервера (без списка серверов); "
                                                 "без --data — первый сервер списка")
    ap.add_argument("--servers", default=None, help="файл списка серверов (servers.py; по умолчанию — в VintagestoryData)")
    ap.add_argument("--port", type=int, default=42420, help="игровой порт сервера")
    ap.add_argument("--http", type=int, default=8765, help="порт панели")
    ap.add_argument("--exe", default=str(GAME_DIR / "VintagestoryServer.exe"))
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--parent", type=int, default=None, help="дочерняя панель: выйти, когда процесса главной не станет")
    ap.add_argument("--after", type=int, default=None, help="перезапуск по кнопке: сначала дождаться выхода прежней панели")
    a = ap.parse_args()
    if a.after:
        t0 = time.time()
        while pid_alive(a.after) and time.time() - t0 < 30:
            time.sleep(0.2)
    url = f"http://127.0.0.1:{a.http}/"
    fleet = None
    if a.parent:
        threading.Thread(target=watch_parent, args=(a.parent,), daemon=True).start()
    if a.servers is not None or (a.data is None and a.parent is None):
        # Панель нескольких серверов. Песочницы и стенды по-прежнему запускают её с --data — тогда списка нет.
        import servers as srvmod
        path = srvmod.list_path(a.servers)
        entries = srvmod.load(path, a.data or LIVE_DATA, a.port, a.exe)
        first = next((e for e in entries if a.data and srvmod.norm(e["data"]) == srvmod.norm(a.data)), entries[0])
        panel = Panel(first["data"], first["port"], first.get("exe") or a.exe)
        fleet = Fleet(path, entries, first["id"], panel, a.http)
    else:
        panel = Panel(a.data or LIVE_DATA, a.port, a.exe)
    httpd = None
    for _ in range(40 if a.after else 1):       # после перезапуска порт освобождается не сразу
        try:
            httpd = Server(("127.0.0.1", a.http), make_handler(panel, fleet))
            break
        except OSError:
            if a.after:
                time.sleep(0.5)
    if httpd is None:
        # Панель уже запущена — просто открываем её.
        if not a.no_browser:
            open_window(url)
        return
    print("Панель:", url, flush=True)
    import cachedir
    cachedir.migrate_legacy()   # кэш карты и иконок раньше лежал в admin/cache — переносим (один раз)
    threading.Thread(target=cachedir.purge_old_architecture, daemon=True).start()   # отчёты чертежей старше 14 дней
    if fleet is not None:
        fleet.start()         # дочерние панели — только у той панели, что заняла порт
    # «Запускать сервер при старте панели» — только у той панели, что заняла порт (вторая копия ничего не запускает)
    threading.Thread(target=panel.start_on_launch, daemon=True).start()
    if not a.no_browser:
        threading.Timer(0.5, open_window, args=(url,)).start()
    httpd.serve_forever()


if __name__ == "__main__":
    main()
