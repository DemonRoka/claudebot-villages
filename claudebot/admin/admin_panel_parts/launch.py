"""Part of admin_panel.py (stage Д4, 28.11): page build, panel brief, the fleet of other servers, opening the window.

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


# ---------- несколько серверов (10.11, docs/one-folder-package-plan.md, «Несколько серверов») ----------
# Главная панель держит свой Panel для первого сервера, а для каждого другого сервера из списка (servers.py) —
# дочернюю панель: тот же admin_panel.py с --data этого сервера, на своём свободном http-порту, без окна. Страница
# одна; какой сервер выбран, она говорит кукой srv, и главная панель пересылает запрос дочерней. Так все вкладки
# показывают выбранный сервер, а модули жителей, которые берут папку данных из окружения (ctl.data_path), не
# смешивают два сервера в одном процессе. Дочерняя панель выходит сама, когда главной не стало (--parent).

LIVE_DATA = str(Path.home() / "VintageStoryServer")
# Файлы страницы: их отдаёт эта панель сама, а не панель выбранного сервера. Один список — и для отдачи, и для Fleet.route.
# Разделы страницы (код и стили вкладок) — admin/panel/*.js|css, грузятся при первом открытии вкладки (28.11, № 15).
STATIC_JS = ("/genplan3d.js", "/gamevisuals.js", "/vendor/three.r128.min.js", "/zone-editor.js", "/zone-map.js", "/zone-drag.js", "/archpane.js")
LOCAL_PATHS = ("/", "/index.html") + STATIC_JS
PAGE_DIR = HERE / "panel"


def page_build():
    """Версия страницы — самое свежее время правки её файлов: panel.html, разделы panel/*, свои скрипты."""
    files = [HERE / "panel.html", *PAGE_DIR.glob("*.js"), *PAGE_DIR.glob("*.css"), *(HERE / p.lstrip("/") for p in STATIC_JS)]
    best = 0
    for f in files:
        try:
            best = max(best, f.stat().st_mtime)
        except OSError:
            pass
    return int(best)
START_ACTIONS = ("start", "play", "restart")


def panel_brief(panel):
    """Коротко о сервере для списка серверов: состояние, порт, сколько жителей и у скольких агент."""
    bots = jsonio.read(panel.data / "claudebots" / "bots.json", {}, kind=dict).get("bots") or []
    try:
        bv = panel.brains_view()
    except Exception:      # noqa: BLE001
        bv = {}
    agents = len(bv.get("bots") or {}) if bv.get("on") else 0
    online, _known = panel.players()
    return dict(status=panel.status(), port=panel.port, data=str(panel.data), online=len(online),
                bots=len(bots), agents=agents, mod=panel.npc_mod, world=panel.world_file().name if panel.world_file() else "")


def pid_alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    h = ctypes.windll.kernel32.OpenProcess(0x00100000, False, int(pid))     # SYNCHRONIZE
    if not h:
        return False
    try:
        return ctypes.windll.kernel32.WaitForSingleObject(h, 0) == 0x102     # WAIT_TIMEOUT: ещё жив
    finally:
        ctypes.windll.kernel32.CloseHandle(h)


def watch_parent(pid):
    while pid_alive(pid):
        time.sleep(5)
    os._exit(0)


class Fleet:
    CHILD_DELAY = 8         # секунд после запуска главной панели: прежние дочерние (главную перезапустили) успеют выйти

    def __init__(self, list_path, entries, primary_id, panel, http=8765):
        import servers as srvmod
        self.m = srvmod
        # кука своя у каждой панели: куки не различают порт, а тестовая панель на 127.0.0.1 не должна переключать живую
        self.cookie = f"srv{int(http)}"
        self.path, self.entries, self.primary_id, self.panel = Path(list_path), entries, primary_id, panel
        self.children = {}          # id -> {"proc", "http", "at"}
        self.lock = threading.RLock()
        self.born = None

    def start(self):
        self.born = time.time()
        threading.Thread(target=self._keep, daemon=True, name="fleet").start()

    # --- дочерние панели ---
    def _keep(self):
        time.sleep(self.CHILD_DELAY)
        while True:
            for e in list(self.entries):
                if e["id"] != self.primary_id:
                    try:
                        self.ensure_child(e)
                    except Exception as ex:      # noqa: BLE001
                        self.panel._push(f"— панель сервера «{e['name']}»: {ex} —", "panel")
            time.sleep(30)

    @staticmethod
    def _free_http():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def ensure_child(self, e):
        """http-порт живой дочерней панели этого сервера; нет её — запустить (ответит через несколько секунд)."""
        with self.lock:
            c = self.children.get(e["id"])
            if c and c["proc"].poll() is None:
                return c["http"]
            if self.born is None or time.time() - self.born < self.CHILD_DELAY:
                return None
            if c:
                self.panel._push(f"— панель сервера «{e['name']}» завершилась (код {c['proc'].returncode}), запускаю снова —", "panel")
            data = Path(e["data"])
            if not data.is_dir():
                return None
            port = self._free_http()
            exe = sys.executable
            if os.name == "nt" and exe.lower().endswith("python.exe") and os.path.exists(exe[:-10] + "pythonw.exe"):
                exe = exe[:-10] + "pythonw.exe"
            try:
                log = open(data / "admin-panel-child.log", "ab")
            except OSError:
                log = subprocess.DEVNULL
            proc = subprocess.Popen(
                [exe, str(HERE / "admin_panel.py"), "--data", str(data), "--port", str(e["port"]), "--exe", e.get("exe") or str(GAME_DIR / "VintagestoryServer.exe"),
                 "--http", str(port), "--no-browser", "--parent", str(os.getpid())],
                cwd=str(HERE), stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=NO_WINDOW)
            if log is not subprocess.DEVNULL:
                log.close()
            self.children[e["id"]] = {"proc": proc, "http": port, "at": time.time()}
            return port

    def stop_child(self, sid):
        with self.lock:
            c = self.children.pop(sid, None)
        if c and c["proc"].poll() is None:
            c["proc"].terminate()

    def _child_call(self, e, method, path, body=None, timeout=180, etag=None):
        """(статус, заголовки, тело) ответа дочерней панели или None — её нет или она ещё не готова.
        etag — If-None-Match страницы: дочерняя ответит 304 без тела, если ответ не изменился."""
        import http.client
        port = self.ensure_child(e)
        if not port:
            return None
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
            headers = {"X-Panel": "1", "Content-Type": "application/json"}
            if etag:
                headers["If-None-Match"] = etag
            conn.request(method, path, body=body, headers=headers)
            r = conn.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        except OSError:
            return None

    # --- какой сервер выбран ---
    def entry(self, sid):
        return self.m.find(self.entries, sid)

    def selected(self, handler):
        m = re.search(r"(?:^|;\s*)" + self.cookie + r"=([A-Za-z0-9_-]+)", handler.headers.get("Cookie") or "")
        return (self.entry(m.group(1)) if m else None) or self.entry(self.primary_id)

    def route(self, h, method):
        """Запрос выбранному серверу. True — ответ уже отправлен (переслан дочерней панели)."""
        path = h.path.split("?")[0]
        if path in LOCAL_PATHS or path.startswith(("/panel/", "/sloticons/", "/wpicons/", "/api/servers", "/api/claude")):
            return False
        e = self.selected(h)
        body = None
        if method == "POST":
            n = int(h.headers.get("Content-Length") or 0)
            body = h.rfile.read(n) if n else b""
            name = path[5:]
            if name in START_ACTIONS:
                err = self.before_start(e)
                if err:
                    h._send(200, {"ok": False, "error": err})
                    return True
            if e["id"] == self.primary_id:
                h._body = body              # уже прочитано — do_POST возьмёт отсюда
                return False
        elif e["id"] == self.primary_id:
            return False
        res = self._child_call(e, method, h.path, body, etag=h.headers.get("If-None-Match") if method == "GET" else None)
        if res is None:
            h._send(503, {"ok": False, "error": f"Панель сервера «{e['name']}» запускается — подождите несколько секунд"})
            return True
        status, headers, data = res
        h.send_response(status)
        for k in ("Content-Type", "Cache-Control", "ETag"):
            if headers.get(k):
                h.send_header(k, headers[k])
        if status != 304:
            h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        if status != 304:
            h.wfile.write(data)
        return True

    # --- запуск: порты и моды ---
    def _brief(self, e):
        if e["id"] == self.primary_id:
            return panel_brief(self.panel)
        res = self._child_call(e, "GET", "/api/brief", timeout=3)
        if res and res[0] == 200:
            try:
                return json.loads(res[2])
            except ValueError:
                pass
        return None

    def before_start(self, e):
        """Текст отказа или None. Два сервера на одном порту не запустятся (второй упадёт или займёт чужой)."""
        port = self.m.config_port(e["data"]) or e["port"]
        if port != e["port"]:
            e["port"] = port            # порт поменяли в serverconfig.json (вкладка «Настройки»)
            self._save()
        other = self.m.port_owner(self.entries, port, skip=e["id"])
        if other:
            return (f"Порт {port} — и у «{e['name']}», и у «{other['name']}». Поменяйте порт одного из них "
                    "(«Сервер → Настройки» или serverconfig.json)")
        if e.get("managed"):
            try:
                fixed = self.m.fix_mods(e, self.entries)
            except OSError as ex:
                return f"Моды сервера не в порядке: {ex}"
            if fixed:
                self.panel._push(f"— сервер «{e['name']}»: исправлено перед запуском — {', '.join(fixed)} —", "panel")
        return None

    def _save(self):
        with self.lock:
            self.m.save(self.path, self.entries)

    def _running_ids(self, unknown=False):
        """id серверов, которые сейчас не выключены (unknown=True — и тех, чья панель не ответила)."""
        out = set()
        for e in list(self.entries):
            b = self._brief(e)
            if (b is None and unknown) or (b is not None and b.get("status") != "stopped"):
                out.add(e["id"])
        return out

    # --- /api/servers ---
    def view(self, h):
        cur = self.selected(h)
        out = []
        briefs = {}

        def one(e):
            briefs[e["id"]] = self._brief(e)

        ts = [threading.Thread(target=one, args=(e,), daemon=True) for e in self.entries]
        for t in ts:
            t.start()
        for t in ts:
            t.join(4)
        for e in self.entries:
            b = briefs.get(e["id"])
            out.append(dict(e, primary=e["id"] == self.primary_id, status=(b or {}).get("status") or "unknown",
                            brief=b, worldName=(self.m.read_config(e["data"]).get("WorldConfig") or {}).get("WorldName")
                            or Path(e.get("world") or "").stem))
        return {"cur": cur["id"], "servers": out, "list": str(self.path),
                "modSource": str(self.m.mod_source(self.entries) or ""),
                "suggest": {"port": self.m.free_port(self.entries)}}

    def action(self, h, a):
        op = a.get("op")
        e = self.entry(str(a.get("id") or ""))
        if op == "suggest":
            name = (a.get("name") or "").strip() or "Новый"
            return {"ok": True, "data": str(self.m.default_folder(self.entries, name)), "port": self.m.free_port(self.entries)}
        if op == "worlds":
            return {"ok": True, "worlds": self.m.world_sources(self.entries, self._running_ids())}
        if op == "create":
            copy_from = (a.get("copyFrom") or "").strip() or None
            # мир, открытый работающим сервером, не копируется; сервер, чья панель не ответила, считается работающим
            busy = [self.m.config_world(e["data"]) for e in self.entries if e["id"] in self._running_ids(unknown=True)]
            if copy_from:
                self.panel._push(f"— новый сервер «{a.get('name')}»: копирую мир {copy_from} —", "panel")
            # без self.lock: копия мира идёт минуту, а замок нужен пересылке запросов дочерним панелям
            srv, err = self.m.create(self.entries, a.get("name"), a.get("data") or None, a.get("port") or None,
                                     a.get("world"), a.get("seed"), copy_from=copy_from, busy_worlds=busy)
            if err:
                return err
            with self.lock:
                self.entries.append(srv)
                self._save()
            self.panel._push(f"— новый сервер «{srv['name']}»: {srv['data']}, порт {srv['port']} —", "panel")
            threading.Thread(target=self.ensure_child, args=(srv,), daemon=True).start()
            what = (f"мир — копия {Path(copy_from).name}" if copy_from
                    else f"мир «{a.get('world') or srv['name']}» появится при первом запуске")
            return {"ok": True, "id": srv["id"], "info": f"Сервер «{srv['name']}» создан: порт {srv['port']}, {what}"}
        if op == "add":
            with self.lock:
                srv, err = self.m.add_existing(self.entries, a.get("name") or "", (a.get("data") or "").strip())
                if err:
                    return err
                self.entries.append(srv)
                self._save()
            threading.Thread(target=self.ensure_child, args=(srv,), daemon=True).start()
            return {"ok": True, "id": srv["id"], "info": f"Сервер «{srv['name']}» добавлен в список"}
        if e is None:
            return "Нет такого сервера"
        if op == "rename":
            err = self.m.check_name(self.entries, a.get("name"), skip=e["id"])
            if err:
                return err
            e["name"] = a["name"].strip()
            self._save()
            return {"ok": True, "info": "Имя сохранено"}
        if op == "remove":
            if e["id"] == self.primary_id:
                return "Первый сервер из списка не убирается"
            b = self._brief(e)
            if b and b.get("status") not in ("stopped", None):
                return "Сначала выключите сервер"
            with self.lock:
                self.entries.remove(e)
                self._save()
            self.stop_child(e["id"])
            return {"ok": True, "info": f"«{e['name']}» убран из списка; папка {e['data']} осталась на диске"}
        if op in ("start", "stop"):
            if op == "start":
                err = self.before_start(e)
                if err:
                    return err
                args = {}
            else:
                b = self._brief(e) or {}
                args = {"delay": 60 if b.get("online") else 0}      # в игре кто-то есть — минута на предупреждение
            if e["id"] == self.primary_id:
                return self.panel.action(op, args)
            res = self._child_call(e, "POST", "/api/" + op, json.dumps(args).encode("utf-8"))
            if res is None:
                return f"Панель сервера «{e['name']}» ещё запускается — нажмите через несколько секунд"
            try:
                d = json.loads(res[2])
            except ValueError:
                return "Панель сервера ответила непонятно"
            return d if d.get("ok") else d.get("error") or "не вышло"
        return f"Неизвестное действие {op}"


def open_window(url):
    """Открывает панель отдельным окном без вкладок (режим приложения Edge/Chrome)."""
    pf86 = os.environ.get("ProgramFiles(x86)", "")
    pf = os.environ.get("ProgramFiles", "")
    for exe in (Path(pf86) / "Microsoft/Edge/Application/msedge.exe",
                Path(pf) / "Microsoft/Edge/Application/msedge.exe",
                Path(pf) / "Google/Chrome/Application/chrome.exe"):
        if exe.is_file():
            subprocess.Popen([str(exe), f"--app={url}", "--window-size=1300,880"])
            return
    webbrowser.open(url)
