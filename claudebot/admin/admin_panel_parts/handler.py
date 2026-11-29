"""Part of admin_panel.py (stage Д4, 28.11): the HTTP handler (make_handler), body limits, restart, the server class.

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


# 22.11.2026: a cap on JSON bodies of the panel (it read Content-Length without any limit). «Сервер → Моды» sends zips
# up to 200 MB in base64 (servermods.MAX_ZIP), so /api/mods is exempt; everything else is a few kilobytes (a talk with the
# elder carries up to two pictures of 5 MB).
JSON_BODY_CAP = 16 * 1024 * 1024


def body_too_big(path, n):
    return n > JSON_BODY_CAP and not path.startswith("/api/mods")


def code_errors():
    """Новый код панели собирается? Текст первой ошибки или None (до перезапуска: сломанный код панель не поднимет)."""
    files = {p.resolve() for p in HERE.glob("*.py")}
    roots = os.path.normcase(str(CODE))
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if f and f.endswith(".py") and os.path.normcase(os.path.abspath(f)).startswith(roots):
            files.add(Path(f).resolve())
    import warnings
    for f in sorted(files):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")         # старые предупреждения (\V в строке) — не ошибка
                compile(f.read_text(encoding="utf-8"), str(f), "exec")
        except OSError:
            continue
        except (SyntaxError, ValueError) as e:
            return f"{f.name}: {e}"
    return None


def restart_args(argv, pid):
    """Командная строка новой панели: та же, что у этой, плюс --after <pid> (дождаться, пока эта выйдет) и без окна."""
    out, skip = [], False
    for x in argv:
        if skip:
            skip = False
        elif x == "--after":
            skip = True
        elif not x.startswith("--after="):
            out.append(x)
    out += ["--after", str(pid)]
    if "--no-browser" not in out:
        out.append("--no-browser")
    return out


def restart_self(panel):
    """«Перезапустить панель» (28.11, № 5): код на диске новее работающего процесса. Новый процесс — с той же командной
    строкой; он ждёт, пока этот выйдет, и занимает тот же порт. Сервер игры работает дальше (как dev/restart_panel.py),
    дочерние панели выходят за главной и поднимаются новой."""
    if panel.countdown:
        return "Идёт отсчёт до выключения сервера — перезапустите панель после него или отмените отсчёт"
    err = code_errors()
    if err:
        return f"Панель не перезапущена: в новом коде ошибка — {err}"
    exe = sys.executable
    if os.name == "nt" and exe.lower().endswith("python.exe") and os.path.exists(exe[:-10] + "pythonw.exe"):
        exe = exe[:-10] + "pythonw.exe"
    cmd = [exe, str(HERE / "admin_panel.py")] + restart_args(sys.argv[1:], os.getpid())
    flags = NO_WINDOW | 0x00000008 | 0x00000200 if os.name == "nt" else 0     # DETACHED_PROCESS, NEW_PROCESS_GROUP
    try:
        try:
            subprocess.Popen(cmd, cwd=str(HERE), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=flags | (0x01000000 if os.name == "nt" else 0),
                             close_fds=True)       # CREATE_BREAKAWAY_FROM_JOB: пережить того, кто запустил эту панель
        except OSError:
            subprocess.Popen(cmd, cwd=str(HERE), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    except OSError as e:
        return f"Не удалось запустить новую панель: {e}"
    panel._push("— панель перезапускается по кнопке (код обновился) —", "panel")
    threading.Timer(0.8, os._exit, args=(0,)).start()      # ответ успеет уйти
    return {"ok": True, "info": "Панель перезапускается — через несколько секунд страница снова оживёт"}


def claude_datas(fleet):
    """Папки данных всех серверов списка (первая — главного): аккаунты Claude у всех серверов одни."""
    return [e["data"] for e in fleet.entries] if fleet is not None else []


def make_handler(panel, fleet=None):
    """fleet — список серверов (Fleet): запросы выбранного на странице сервера, если он не свой, уходят его панели."""
    page = HERE / "panel.html"

    class H(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8", cache="no-store", close=False, etag=False):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            if etag and code == 200:
                # ответ, который часто не меняется (замеры руд, дороги): браузер переспрашивает с If-None-Match и при
                # той же метке получает 304 без тела (28.11, № 1)
                import hashlib
                tag = '"%s"' % hashlib.blake2b(data, digest_size=8).hexdigest()
                if self.headers.get("If-None-Match") == tag:
                    self.send_response(304)
                    self.send_header("ETag", tag)
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("ETag", tag)
                cache = "no-cache"
            else:
                self.send_response(code)
            if close:
                self.send_header("Connection", "close")
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.startswith("/api/servers"):
                if fleet is None:
                    return self._send(200, {"single": True})
                return self._send(200, fleet.view(self))
            if self.path.startswith("/api/claude"):         # аккаунты Claude — одни на все серверы, отвечает главная панель
                import claudelogin
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                return self._send(200, claudelogin.status(panel.data, claude_datas(fleet), refresh="refresh" in q))
            if fleet is not None and fleet.route(self, "GET"):
                return
            if self.path.startswith("/api/brief"):
                return self._send(200, panel_brief(panel))
            if self.path.startswith("/api/mods"):           # «Сервер → Моды» (servermods.py)
                import servermods
                return self._send(200, dict(servermods.listing(panel.data), status=panel.status()))
            if self.path in ("/", "/index.html"):
                return self._send(200, page.read_bytes(), "text/html; charset=utf-8")
            if m := re.match(r"/api/map/(p?)(\d+)/(-?\d+)/(-?\d+)\.png", self.path):
                # p — превью из карт генератора мира (mappreview.py), без p — плитка из сохранения (worldmap.py)
                args = map(int, m.groups()[1:])
                res = panel.map.preview_tile(*args) if m.group(1) else panel.map.tile(*args)
                if not res:
                    # None — там мира нет; False — плитка ещё рисуется (или считается сервером), спросить позже
                    self.send_response(204 if res is None else 503)
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                png, etag = res
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("ETag", etag)
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)
                return
            if self.path.startswith("/api/map/changes"):
                m = re.search(r"since=(-?\d+)", self.path)
                return self._send(200, panel.map.changes(int(m.group(1)) if m else -1))
            if self.path.startswith("/api/icon?"):
                code = urllib.parse.parse_qs(self.path.split("?", 1)[1]).get("code", [""])[0]
                png = panel.icons.icon(code) if panel.icons else None
                if not png:
                    return self._send(404, b"", "text/plain", cache="max-age=60")
                return self._send(200, png, "image/png", cache="max-age=86400")
            if self.path.startswith("/api/figure?"):
                uid = urllib.parse.parse_qs(self.path.split("?", 1)[1]).get("uid", [""])[0]
                player = next((p for p in (panel.live or {}).get("players") or [] if p.get("uid") == uid), None)
                if player is None:
                    player = next((n for n in panel.npcs if n.get("uid") == uid), None)    # бот рисуется как игрок
                png = panel.icons.figure(player) if panel.icons and player else None
                if not png:
                    return self._send(404, b"", "text/plain")
                return self._send(200, png, "image/png", cache="max-age=86400")
            if self.path.startswith("/api/lookpreview?"):
                # внешность нового бота до его появления: тело в той же одежде, что мод даёт ботам
                q = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                try:
                    skin = json.loads(q.get("look", ["{}"])[0])
                except ValueError:
                    skin = {}
                rec = {"skin": skin, "inv": {"character": {"size": 15, "slots": BOT_OUTFIT}}}
                png = panel.icons.figure(rec) if panel.icons else None
                if not png:
                    return self._send(404, b"", "text/plain")
                return self._send(200, png, "image/png", cache="max-age=86400")
            if m := re.fullmatch(r"/sloticons/([a-z]+)\.svg", self.path):
                f = HERE / "sloticons" / (m.group(1) + ".svg")
                if not f.is_file():
                    return self._send(404, b"", "text/plain")
                return self._send(200, f.read_bytes(), "image/svg+xml", cache="max-age=86400")
            if m := re.fullmatch(r"/wpicons/([a-z0-9_-]+)\.svg", self.path):
                f = WAYPOINT_ICONS / (m.group(1) + ".svg")
                if not f.is_file():
                    return self._send(404, b"", "text/plain")
                return self._send(200, f.read_bytes(), "image/svg+xml", cache="max-age=86400")
            if self.path.startswith("/api/buildings"):
                # библиотека построек: список (/api/buildings) и клетки одного типа или чертежа (/api/buildings/model)
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                if self.path.startswith("/api/buildings/box"):
                    try:
                        res = panel.lib.box_model(int(q.get("id", ["0"])[0]))
                    except ValueError:
                        res = None
                    return self._send(200, res) if res else self._send(404, {"error": "нет такого здания"})
                if self.path.startswith("/api/buildings/preview"):
                    try:
                        k, dx, dz = (int(q.get(f, ["0"])[0]) for f in ("turns", "dx", "dz"))
                    except ValueError:
                        k = dx = dz = 0
                    res = panel.lib.preview(q.get("owner", [""])[0], k, dx, dz)
                    return self._send(200, res) if res else self._send(404, {"error": "нет такого здания"})
                if self.path.startswith("/api/buildings/model"):
                    bot = q.get("bot", [None])[0]
                    res = panel.lib.model(q.get("type", [None])[0], int(bot) if bot and bot.isdigit() else None, q.get("name", [None])[0])
                    return self._send(200, res) if res else self._send(404, {"error": "нет такой постройки"})
                return self._send(200, dict(panel.lib.catalog(), rebuilds=panel.rebuild_list()), etag=True)
            if self.path.startswith("/api/blockmodel?"):
                code = urllib.parse.parse_qs(self.path.split("?", 1)[1]).get("code", [""])[0]
                res = panel.icons.block_model(code) if panel.icons else None
                return self._send(200, res, cache="max-age=3600") if res else self._send(404, {"error": "нет такого блока"})
            if self.path.startswith("/api/tex?"):
                loc = urllib.parse.parse_qs(self.path.split("?", 1)[1]).get("loc", [""])[0]
                png = panel.icons.texture_png(loc) if panel.icons and ".." not in loc else None
                if not png:
                    return self._send(404, b"", "text/plain", cache="max-age=60")
                return self._send(200, png, "image/png", cache="max-age=86400")
            if self.path.startswith("/api/translocators"):
                return self._send(200, panel.tl.view(force="force=1" in self.path))
            if self.path.startswith("/api/prospects"):
                return self._send(200, panel.prospects_view(), etag=True)
            if self.path.startswith("/api/veins"):
                return self._send(200, panel.veins_view())
            if self.path.startswith("/api/routine"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                try:
                    return self._send(200, panel.routine_list(int(q["bot"][0])))
                except (KeyError, ValueError):
                    return self._send(400, {"error": "bot="})
            if self.path.startswith("/api/why"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                try:
                    return self._send(200, panel.why_view(int(q["bot"][0])))
                except (KeyError, ValueError):
                    return self._send(400, {"error": "bot="})
            if self.path.startswith("/api/soul"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                try:
                    return self._send(200, panel.soul_view(int(q["bot"][0]), q.get("q", [""])[0]))
                except (KeyError, ValueError):
                    return self._send(400, {"error": "bot="})
            if self.path.startswith("/api/lifetree"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                try:
                    return self._send(200, panel.lifetree_view(int(q["bot"][0])))
                except (KeyError, ValueError):
                    return self._send(400, {"error": "bot="})
            if self.path.startswith("/api/architect"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                if urllib.parse.urlsplit(self.path).path == "/api/architect/render":
                    try:
                        import archview
                        html = archview.render_html(str(panel.data), q.get("place", ["base"])[0],
                                                   q.get("plan", [""])[0], panel.icons)
                        return self._send(200, html, "text/html; charset=utf-8")
                    except (ValueError, FileNotFoundError) as e:
                        return self._send(400, {"error": str(e)})
                    except Exception as e:
                        return self._send(500, {"error": "3D-просмотр не собран: " + str(e)})
                return self._send(200, panel.architect_view(q.get("place", ["base"])[0], (q.get("plan") or [None])[0]))
            if self.path.startswith("/api/community"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                return self._send(200, panel.community_view(q.get("place", ["base"])[0]))
            if self.path.startswith("/api/village-agents"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                return self._send(200, panel.agents_view(q.get("place", ["base"])[0]))
            if self.path.startswith("/api/elder-chat"):          # 22.11.2026: окно разговора со старостой
                u = urllib.parse.urlsplit(self.path)
                q = urllib.parse.parse_qs(u.query)
                place = q.get("place", ["base"])[0]
                if u.path == "/api/elder-chat/image":
                    png = panel.elder_chat_png(place, q.get("id", [""])[0])
                    if not png:
                        return self._send(404, b"", "text/plain", cache="max-age=60")
                    return self._send(200, png, "image/png", cache="max-age=86400")
                try:
                    since = int(q.get("since", ["0"])[0])
                except ValueError:
                    since = 0
                return self._send(200, panel.elder_chat_view(place, since))
            if self.path.startswith("/api/ladder"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                return self._send(200, panel.ladder_view(q.get("place", ["base"])[0]))
            if self.path.startswith("/api/itemnames"):      # коды вещей → названия игры по-русски (admin/itemnames.py)
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                import itemnames
                return self._send(200, itemnames.names(c for c in q.get("codes", [""])[0].split(",") if c))
            if self.path.startswith("/api/genplan"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                if self.path.startswith("/api/genplan/chunk"):
                    try:
                        cx, cz = int(q["cx"][0]), int(q["cz"][0])
                    except (KeyError, ValueError):
                        return self._send(400, {"error": "cx= cz="})
                    mode = q.get("mode", ["now"])[0]
                    return self._send(200, panel.genplan_chunk(cx, cz, mode if mode in ("now", "after", "diff") else "now",
                                                               q.get("ids", [None])[0] or None))
                if self.path.startswith("/api/genplan/object"):
                    res = panel.genplan_object(q.get("id", [""])[0])
                    return self._send(200, res) if res else self._send(404, {"error": "нет такого объекта"})
                return self._send(200, panel.genplan_view(force="force=1" in self.path))
            if self.path.startswith("/api/blockmodels?"):
                codes = urllib.parse.parse_qs(self.path.split("?", 1)[1]).get("codes", [""])[0].split(",")
                memo = panel.__dict__.setdefault("_bm_memo", {})       # модели блоков не меняются, пока жива панель
                res = {}
                for c in codes[:400]:
                    if c and c not in memo:
                        memo[c] = panel.icons.block_model(c) if panel.icons else None
                    if c:
                        res[c] = memo[c]
                return self._send(200, res, cache="max-age=3600")
            if self.path.split("?")[0] in STATIC_JS:
                f = HERE / self.path.split("?")[0].lstrip('/')
                if not f.is_file():
                    return self._send(404, b"", "text/plain")
                return self._send(200, f.read_bytes(), "text/javascript; charset=utf-8")
            if m := re.fullmatch(r"/panel/([\w-]+)\.(js|css)", self.path.split("?")[0]):     # разделы страницы (28.11, № 15)
                f = PAGE_DIR / f"{m.group(1)}.{m.group(2)}"
                if not f.is_file():
                    return self._send(404, b"", "text/plain")
                return self._send(200, f.read_bytes(), "text/javascript; charset=utf-8" if m.group(2) == "js" else "text/css; charset=utf-8")
            if self.path.startswith("/api/roadplans"):
                return self._send(200, panel.roadplans_view(), etag=True)
            if self.path == "/api/settings":
                return self._send(200, panel.settings_view())
            if self.path.startswith("/api/costs"):
                return self._send(200, panel.costs_view())
            if self.path.startswith("/api/spend"):
                return self._send(200, panel.spend_view())
            if self.path.startswith("/api/liveliness"):
                w = re.search(r"[?&]window=([a-z0-9]+)", self.path)
                an = re.search(r"[?&]anchor=([a-z]+)", self.path)
                return self._send(200, panel.liveliness_view(w.group(1) if w else "day", an.group(1) if an else "now"))
            if self.path.startswith("/api/audit-numbers"):
                return self._send(200, panel.audit_view())
            if self.path.startswith("/api/busy"):
                m = re.search(r"[?&]days=(\d+)", self.path)
                return self._send(200, panel.busy_view(max(1, min(8, int(m.group(1)))) if m else 4))
            if self.path.startswith("/api/overseer/brief"):
                text = panel.overseer_brief()
                if text is None:
                    return self._send(404, "Смотритель недоступен".encode("utf-8"), "text/plain; charset=utf-8")
                return self._send(200, text.encode("utf-8"), "text/markdown; charset=utf-8")
            if self.path.startswith("/api/overseer"):
                return self._send(200, panel.overseer_view())
            if self.path.startswith("/api/chat"):
                # лента чата порциями по возрастающему id: since — последний id, который страница уже видела
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                try:
                    since = int(q.get("since", ["0"])[0])
                except ValueError:
                    since = 0
                return self._send(200, panel.chat.since(since, q.get("epoch", [None])[0]))
            if self.path.startswith("/api/mechanical-preview"):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                return self._send(200, panel.mechanical_preview({k: v[0] for k, v in q.items()}))
            if self.path.startswith("/api/zones"):
                return self._send(200, panel.zones_view())
            if self.path.startswith("/api/mechanical-orders"):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                return self._send(200, panel.mechanical_view(q.get("q", [""])[0]), etag=True)
            if self.path.startswith("/api/part"):         # тяжёлая часть состояния (28.11): /api/part?name=zones&v=…
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                data = panel.part(q.get("name", [""])[0])
                if data is None:
                    return self._send(404, {"error": "нет такой части"})
                return self._send(200, data)
            if self.path.startswith("/api/state"):
                m = re.search(r"since=(\d+)", self.path)
                w = re.search(r"[?&]want=([a-z,]*)", self.path)
                return self._send(200, panel.state(int(m.group(1)) if m else 0,
                                                   set(w.group(1).split(",")) - {""} if w else None))
            self._send(404, {"error": "нет такой страницы"})

        def do_POST(self):
            # Свой заголовок не даёт чужим сайтам слать запросы в панель (CORS preflight не пройдёт).
            if self.headers.get("X-Panel") != "1" or not self.path.startswith("/api/"):
                return self._send(403, {"error": "запрещено"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0:
                self.close_connection = True
                return self._send(400, {"ok": False, "error": "Запрос повреждён: не понять, сколько в нём данных"}, close=True)
            if body_too_big(self.path, n):
                self.close_connection = True            # the body is not read: do not wait for it
                return self._send(413, {"ok": False, "error": "Запрос слишком большой: больше %d МБ" % (JSON_BODY_CAP >> 20)}, close=True)
            self._body = None
            if fleet is not None and not self.path.startswith(("/api/servers", "/api/claude", "/api/panelrestart")) \
                    and fleet.route(self, "POST"):
                return
            if self._body is None:
                n = int(self.headers.get("Content-Length") or 0)
                self._body = self.rfile.read(n) if n else b""
            try:
                args = json.loads(self._body or b"{}")
            except ValueError:
                args = {}
            try:
                if self.path.startswith("/api/panelrestart"):     # всегда своя (главная) панель: дочерние — за ней
                    res = restart_self(panel)
                elif self.path.startswith("/api/servers"):
                    if fleet is None:
                        return self._send(200, {"ok": False, "error": "Эта панель — одного сервера (запущена с --data)"})
                    res = fleet.action(self, args)
                elif self.path.startswith("/api/claude"):
                    import claudelogin
                    res = claudelogin.action(panel.data, claude_datas(fleet), args)
                elif self.path.startswith("/api/mods"):
                    import servermods
                    res = servermods.action(panel.data, args)
                    if isinstance(res, dict) and panel.status() != "stopped":
                        res["info"] = res.get("info", "") + " Сервер увидит это после перезапуска."
                else:
                    res = panel.action(self.path[5:], args)
            except Exception as e:
                res = str(e) or type(e).__name__
            # действие возвращает текст ошибки, None при успехе или готовый ответ с пояснением
            self._send(200, res if isinstance(res, dict) else {"ok": not res, "error": res})

    return H


class Server(ThreadingHTTPServer):
    # На Windows SO_REUSEADDR позволяет двум процессам слушать один порт; второй экземпляр
    # панели должен получить ошибку и просто открыть браузер.
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()
