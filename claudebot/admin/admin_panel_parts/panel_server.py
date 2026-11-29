"""Part of admin_panel.py (stage Д4, 28.11): the game server: log tail, history, status, mod commands, start, stop, schedule, backup.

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


class _PanelServer:
    """Methods of Panel (stage Д4): the game server: log tail, history, status, mod commands, start, stop, schedule, backup. A mixin: Panel (admin_panel.py) inherits it; no state of its own."""

    # ---------- консоль и логи ----------

    def _push(self, text, src="log"):
        with self.lock:
            self.seq += 1
            self.console.append((self.seq, src, text))

    def _tail(self, path, pos, buf):
        try:
            size = path.stat().st_size
        except OSError:
            return 0, b"", [], True
        reset = size < pos
        if reset:
            pos, buf = 0, b""
        if size == pos:
            return pos, buf, [], reset
        with open(path, "rb") as f:
            f.seek(pos)
            chunk = f.read()
        pos += len(chunk)
        parts = (buf + chunk).split(b"\n")
        return pos, parts[-1], [p.decode("utf-8", "replace").rstrip("\r") for p in parts[:-1]], reset

    def _read_main(self, initial=False):
        self._main_pos, self._main_buf, lines, reset = self._tail(
            self.logs / "server-main.log", self._main_pos, self._main_buf)
        if reset and not initial:
            # Сервер перезапустился и начал лог заново: прошлый сеанс уходит в историю.
            self.cur.close_all()
            known = {(x["name"], x["start"]) for x in self.history}
            self.history.extend(x for x in self.cur.closed if (x["name"], x["start"]) not in known)
            self._save_history(self.history)
            self.cur = Sessions()
        mirror = self.proc is None  # у своего процесса консоль идёт из stdout
        for ln in lines:
            ev = self.cur.feed(ln)
            if ev and not initial:
                self._event(*ev)
            if mirror:
                self._push(ln)
        if initial:
            for s in self.cur.online.values():
                self.events.append(dict(kind="join", name=s["name"], ts=s["start"]))

    def _event(self, kind, name, ts):
        self.events.append(dict(kind=kind, name=name, ts=ts))

    def _load_history(self):
        """Прошлые сеансы: свой журнал панели плюс архив логов игры.

        Игра хранит в архиве только пять последних запусков сервера, поэтому всё, что панель там
        увидела, она сохраняет в admin-sessions.json в папке данных сервера.
        """
        found = {}
        try:
            for s in jsonio.read(self.data / "admin-sessions.json", [], kind=list):
                found[(s["name"], s["start"])] = s
        except (KeyError, TypeError):
            pass
        arch = self.logs / "Archive"
        for d in sorted(arch.iterdir()) if arch.is_dir() else []:
            f = d / "server-main.log"
            if not f.is_file():
                continue
            s = Sessions()
            with open(f, encoding="utf-8", errors="replace") as fh:
                for ln in fh:
                    s.feed(ln.rstrip("\n"))
            s.close_all()
            for x in s.closed:
                found.setdefault((x["name"], x["start"]), x)
        out = sorted(found.values(), key=lambda x: x["start"] or 0)
        self._save_history(out)
        return out

    def _save_history(self, sessions):
        path = self.data / "admin-sessions.json"
        try:
            jsonio.write(path, sessions)
        except OSError:
            pass

    def _server_players(self):
        """Игроки, которых знает сам сервер (Playerdata/playerdata.json): имя, роль, первый и последний заход."""
        path = self.data / "Playerdata" / "playerdata.json"
        try:
            stamp = path.stat().st_mtime
            if stamp != self._pd_stamp:
                def when(text):     # сервер пишет время по UTC
                    try:
                        return dt.datetime.strptime(text, "%d.%m.%Y %H:%M").replace(tzinfo=dt.timezone.utc).timestamp()
                    except (TypeError, ValueError):
                        return None
                self._pd = [dict(name=x.get("LastKnownPlayername"), uid=x.get("PlayerUID"), role=x.get("RoleCode"),
                                 first=when(x.get("FirstJoinDate")), joined=when(x.get("LastJoinDate")))
                            for x in json.loads(path.read_text(encoding="utf-8-sig")) if x.get("LastKnownPlayername")]
                self._pd_stamp = stamp
        except (OSError, ValueError):
            pass
        return self._pd

    # ---------- процесс ----------

    def _find_pid(self):
        try:
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                                 timeout=10, creationflags=NO_WINDOW).stdout
        except Exception:
            return None
        for ln in out.splitlines():
            p = ln.split()
            if len(p) >= 5 and p[3] == "LISTENING" and p[1].rsplit(":", 1)[-1] == str(self.port):
                return int(p[4])
        return None

    def _mem(self, pid):
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout
            kb = re.sub(r"\D", "", out.strip().split('","')[-1])
            return round(int(kb) / 1024) if kb else None
        except Exception:
            return None

    def _read_stdout(self, proc):
        held = False            # игра не открыла файл мира: его держал кто-то другой (10.11: дважды за вечер)
        for raw in iter(proc.stdout.readline, b""):
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("cp866", "replace")
            if not self.ready and " now running on Port " in text:
                self.ready = True
                self._savegame_tries = 0
            if not self.ready and ("Failed opening savegame" in text or "seems to be not writable" in text):
                held = True
            self._push(text.rstrip("\r\n"), "out")
        code = proc.wait()
        with self.log_lock:
            # Дочитать лог, пока процесс ещё считается своим, иначе хвост попадёт в консоль второй раз.
            self._read_main()
            with self.lock:
                if self.proc is not proc:
                    return
                # флаги сбрасываются вместе с self.proc: монитор не должен успеть перезапустить сервер сам
                self.proc = None
                if self.ext_pid == proc.pid:
                    self.ext_pid = None     # иначе до следующего опроса порта сервер казался бы «чужим»
                self.ready = False
                self.countdown = None
                crashed = not self.stopping and code != 0
                self._push(f"— процесс сервера завершился, код {code} —", "panel")
                restart = self.want_restart or (crashed and self.auto_restart)
                # Файл мира в миг запуска держал другой процесс (панель читает его, пока сервер выключен: телепорты,
                # номер мира; копия мира для песочницы) — игра сразу останавливается. Запуск повторяется сам, как в
                # deploy_mod.start_server (10.11: обе первые попытки вечера упали так, кнопка оставляла сервер лежать).
                retry = held and not self.stopping and getattr(self, "_savegame_tries", 0) < self.SAVEGAME_TRIES
                if retry:
                    self._savegame_tries = getattr(self, "_savegame_tries", 0) + 1
                    restart = True
                    self.notice = (f"Файл мира был занят при запуске — повторяю через {self.SAVEGAME_WAIT} с "
                                   f"(попытка {self._savegame_tries} из {self.SAVEGAME_TRIES})")
                    self._push("— " + self.notice + " —", "panel")
                elif held:
                    self.notice = "Файл мира занят другим процессом — сервер не запустился, попробуйте ещё раз позже"
                self.stopping = self.want_restart = False
                if crashed and not retry:
                    self.notice = f"Сервер упал (код {code})" + (", перезапускаю" if restart else "")
        if restart:
            time.sleep(self.SAVEGAME_WAIT if retry else 5 if crashed else 1)
            for _ in range(30):         # ждём, пока старый процесс освободит порт
                if not self._find_pid():
                    break
                time.sleep(1)
            self.ext_pid = None
            err = self.start()
            if err:
                self.notice = "Перезапуск не удался: " + err
                self._push("— " + self.notice + " —", "panel")

    def status(self):
        with self.lock:
            if self.proc:
                if self.stopping:
                    return "stopping"
                return "running" if self.ready else "starting"
            if self.ext_pid:
                return "stopping" if self.stopping else "external"
            return "stopped"

    # ---------- связь с модом AdminLink ----------

    def mod_version(self):
        try:
            return tuple(int(x) for x in str((self.live or {}).get("ver", "0")).split("."))
        except ValueError:
            return (0,)

    def mod_alive(self):
        """Мод на работающем сервере отвечает и умеет принимать команды. Свежесть — по самому файлу мода, а не по
        последнему чтению панели: цикл панели бывает занят дольше 10 с (25.11: «Проба» с 14 жителями — каждый пятый
        запрос «мод не отвечает», хотя мод писал файл раз в секунду)."""
        if not self.live or self.mod_version() < MOD_MIN:
            return False
        try:
            stamp = max(self.live_at, (self.data / "admin-players.json").stat().st_mtime)
        except OSError:
            stamp = self.live_at
        return time.time() - stamp < 15

    def can_cmd(self):
        """Можно ли сейчас отправить серверу команду: через свою консоль или через мод."""
        with self.lock:
            if self.stopping:
                return False
            if self.proc is not None:
                return self.ready
        return self.ext_pid is not None and self.mod_alive()

    def mod_cmd(self, *parts, timeout=5.0):
        """Команда моду: строка «id, глагол, аргументы» через табуляцию. Возвращает (успех, поля ответа)."""
        with self.mod_lock:
            self.mod_seq += 1
            cid = f"{os.getpid():x}-{self.mod_seq}"
            cmd, res = (self.data / n for n in ("admin-cmd.txt", "admin-cmd-result.txt"))
            line = "\t".join([cid] + [re.sub(r"[\t\r\n]+", " ", str(x)) for x in parts])
            try:
                jsonio.write_text(cmd, line + "\n", newline="", makedirs=False)
            except OSError as e:
                return False, ["io", str(e)]
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    r = res.read_text(encoding="utf-8").split("\t")
                except OSError:
                    r = []
                if len(r) > 1 and r[0] == cid:
                    return r[1] == "ok", r[2:]
                time.sleep(0.03)
            try:
                cmd.unlink()        # мод так и не взял команду — отменяем, чтобы она не выполнилась позже
            except OSError:
                pass
            return False, ["timeout"]

    @staticmethod
    def mod_error(res):
        code = res[0] if res else "?"
        if code in ("exception", "io"):
            return "Ошибка при выполнении: " + " ".join(res[1:])
        return MOD_ERRORS.get(code, "Мод ответил отказом: " + " ".join(res))

    def move(self, a):
        """Перенос предмета между двумя слотами одного игрока или бота (перетаскивание в панели). Оба мода переносят
        одним общим классом PanelItems.Move — как щелчок по слоту в игре: у игрока — AdminLink (команда move),
        у бота (bot=номер) — ClaudeBot (приказ invmove)."""
        src, dst = a.get("from") or {}, a.get("to") or {}
        if src.get("inv") not in INVENTORIES or dst.get("inv") not in INVENTORIES:
            return "Такого инвентаря нет"
        if a.get("bot") is not None:
            if not self.npc_mod:
                return "Перенос недоступен: мод claudebot не отвечает (сервер выключен?)"
            ref = lambda s: {"inv": s["inv"], "i": int(s["i"]), "code": s.get("code") or "-"}
            ev = self._bot_order({"do": "invmove", "from": ref(src), "to": ref(dst)}, bot=int(a["bot"]), timeout=10, cancel=True)
            if ev is None or ev.get("state") != "ok":
                msg = (ev or {}).get("msg") or ""
                return MOD_ERRORS.get(msg) or self._bot_error(ev)
            res = (ev.get("msg") or "").split()       # мод записал состояние до ответа, _bot_order его уже перечитал
        else:
            if not self.mod_alive():
                return "Перенос недоступен: нужен запущенный сервер с модом AdminLink 1.2 или новее"
            ok, res = self.mod_cmd("move", a.get("uid", ""), src["inv"], int(src["i"]), dst["inv"], int(dst["i"]),
                                   src.get("code") or "-", dst.get("code") or "-")
            self._read_live()       # мод обновил состояние перед ответом — страница сразу увидит результат
            if not ok:
                return self.mod_error(res)
        what = a.get("what") or src.get("code") or "предмет"
        if res and res[0] == "moved":
            moved, total = int(res[1]), int(res[2])
            info = (f"Перенесено: {what}" if moved == total
                    else f"Перенесено {moved} из {total}: {what} — больше в слот не помещается")
        else:
            info = f"Предметы поменялись местами: {what}"
        self._push(f"— {a.get('name') or a.get('uid', '')}: {info[0].lower() + info[1:]} "
                   f"({src['inv']}[{src['i']}] → {dst['inv']}[{dst['i']}]) —", "panel")
        return dict(ok=True, info=info)

    def start(self):
        with self.lock:
            if self.proc or self.ext_pid:
                return "Сервер уже запущен"
            if not self.exe.is_file():
                return f"Не найден {self.exe}"
            self.proc = subprocess.Popen(
                [str(self.exe), "--dataPath", str(self.data)], cwd=str(self.exe.parent),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=NO_WINDOW)
            self.stopping = False
            self.ready = False
            self.notice = ""
            self._push(f"— запуск сервера, PID {self.proc.pid} —", "panel")
            threading.Thread(target=self._read_stdout, args=(self.proc,), daemon=True).start()
        return None

    # ---------- «🎮 Играть» на «Обзоре» (18.10): открыть игру и сразу войти на этот сервер ----------
    @staticmethod
    def _game_pid():
        """PID открытого клиента игры или None. Сервер — другой процесс (VintagestoryServer.exe), его фильтр не берёт."""
        try:
            out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {GAME_CLIENT.name}", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout
        except Exception:
            return None
        m = re.search(r'^"[^"]*","(\d+)"', out, re.M)
        return int(m.group(1)) if m else None

    def _open_game(self):
        """Клиент с --connect (ClientProgramArgs игры) входит на сервер сам; пароль сервера, если он задан, — через --pw.
        Свой адрес 127.0.0.1: сервер слушает все адреса, а так вход не зависит от VPN. Игра живёт отдельно от панели."""
        cmd = [str(GAME_CLIENT), "--connect", f"127.0.0.1:{self.port}"]
        pw = jsonio.read(self.data / "serverconfig.json", {}, kind=dict, encoding="utf-8-sig").get("Password")
        if pw:
            cmd += ["--pw", str(pw)]
        proc = subprocess.Popen(cmd, cwd=str(GAME_CLIENT.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=0x00000008 | 0x00000200)  # DETACHED, NEW_PROCESS_GROUP
        self.game_pid = proc.pid
        self._push(f"— открываю игру со входом на сервер 127.0.0.1:{self.port}, PID {proc.pid} —", "panel")

    def _game_after_start(self):
        """Ждёт, пока сервер загрузится (свой написал «now running», чужой слушает порт), и открывает игру."""
        try:
            deadline = time.time() + GAME_WAIT
            while time.time() < deadline:
                st = self.status()
                if st in ("running", "external"):
                    if not self._game_pid():
                        self._open_game()
                    return
                if st in ("stopped", "stopping"):
                    self._push("— игра не открыта: сервер не загрузился, причина — в «Консоли» —", "panel")
                    return
                time.sleep(2)
            self._push(f"— игра не открыта: сервер не загрузился за {GAME_WAIT // 60} минут —", "panel")
        finally:
            self.game_wait = False

    def play(self):
        if not GAME_CLIENT.is_file():
            return f"Не найдена игра: {GAME_CLIENT}"
        if self._game_pid():
            return {"ok": True, "info": "Игра уже открыта — переключитесь на её окно"}
        if self.game_wait:
            return {"ok": True, "info": "Игра откроется, как только сервер загрузится"}
        st = self.status()
        if st == "stopping":
            return "Сервер выключается — нажмите «Играть», когда он остановится"
        if st in ("running", "external"):
            self._open_game()
            return {"ok": True, "info": "Открываю игру — она сама войдёт на сервер"}
        if st == "stopped":
            if (CODE / "deploy.lock").exists():
                return "Идёт выкат мода (claudebot/deploy.lock) — сервер запустится после него, тогда нажмите ещё раз"
            err = self.start()
            if err:
                return err
        self.game_wait = True
        threading.Thread(target=self._game_after_start, daemon=True).start()
        return {"ok": True, "info": ("Запускаю сервер — " if st == "stopped" else "Сервер загружается — ")
                + "игра откроется, как только он будет готов"}

    def send(self, cmd):
        # ServerConsole игры читает stdin кусками по 1024 байта: кусок без "\r\n" на конце
        # навсегда останавливает чтение консоли, а две команды в одном куске склеиваются.
        # Поэтому: одна строка, "\r\n", ограничение длины и пауза между командами.
        cmd = " ".join(cmd.split())
        data = cmd.encode("utf-8")
        if len(data) > 1000:
            return "Слишком длинная команда"
        with self.send_lock:
            with self.lock:
                proc = self.proc
            if proc and self.ready:
                try:
                    proc.stdin.write(data + b"\r\n")
                    proc.stdin.flush()
                except OSError as e:
                    return f"Не удалось отправить: {e}"
                self._push("> " + cmd, "cmd")
                time.sleep(0.3)
            elif proc:
                return "Сервер ещё загружается"
            elif not self.ext_pid:
                return "Сервер не запущен"
            elif not self.mod_alive():
                return "Сервер запущен не из панели, и мод AdminLink 1.2 на нём не отвечает — команды недоступны"
            else:
                ok, res = self.mod_cmd("exec", cmd)
                if not ok:
                    return self.mod_error(res)
                self._push("> " + cmd, "cmd")
        return None

    def stop(self, restart=False):
        self.countdown = None
        with self.lock:     # отметки ставим до команды: сервер может завершиться раньше, чем мы вернёмся из send
            before = (self.stopping, self.want_restart)
            self.stopping, self.want_restart = True, restart
        err = self.send("/stop")
        if err:
            with self.lock:
                self.stopping, self.want_restart = before
        return err

    def schedule(self, action, delay):
        if not self.can_cmd():
            return "Сервер не запущен, ещё загружается или не принимает команды"
        if delay <= 0:
            return self.stop(restart=action == "restart")
        with self.lock:
            self.countdown = dict(action=action, at=time.time() + delay,
                                  warned={m for m in WARN_AT if m >= delay})
        self._warn(delay)
        return None

    def _warn(self, left):
        what = "перезапуск" if self.countdown and self.countdown["action"] == "restart" else "выключение"
        left = math.ceil(left - 0.2)
        when = f"{left // 60} мин" if left >= 60 and left % 60 == 0 else f"{left} сек"
        self.send(f"/announce Внимание: {what} сервера через {when}")

    def cancel(self):
        with self.lock:
            if not self.countdown:
                return "Отсчёта нет"
            self.countdown = None
        self.send("/announce Выключение сервера отменено")
        return None

    def kill(self):
        with self.lock:
            self.want_restart = False
            self.countdown = None
            pid = self.ext_pid
            if self.proc:
                self.stopping = True
                self.proc.kill()
                return None
            if not pid:
                return "Сервер не запущен"
            self.stopping = True
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=NO_WINDOW)
        self._push(f"— процесс сервера {pid} завершён принудительно —", "panel")
        return None

    def backup(self):
        st = self.status()
        if self.can_cmd():
            return self.send("/genbackup")
        if st != "stopped":
            return "Сервер сейчас не принимает команды, а копию файлом можно сделать только при выключенном"
        world = self.world_file()
        if not world or not world.is_file():
            return "Не найден файл мира"
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H-%M")
        dst_dir = self.data / "Backups"
        dst_dir.mkdir(exist_ok=True)
        base = f"{world.stem} - panel {stamp}.vcdbs"
        for suf in ("", "-wal", "-shm"):
            src = world.with_name(world.name + suf)
            if src.is_file():
                shutil.copy2(src, dst_dir / (base + suf))
        self._push(f"— резервная копия: Backups\\{base} —", "panel")
        return None
