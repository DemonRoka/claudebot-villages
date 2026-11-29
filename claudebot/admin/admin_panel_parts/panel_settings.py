"""Part of admin_panel.py (stage Д4, 28.11): the server's settings, world file, backups.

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


class _PanelSettings:
    """Methods of Panel (stage Д4): the server's settings, world file, backups. A mixin: Panel (admin_panel.py) inherits it; no state of its own."""

    # ---------- настройки мира и сервера ----------

    def _read_settings(self, force=False):
        """admin-worldconfig.json от мода. Файл остаётся и при выключенном сервере: это последние известные значения."""
        path = self.data / "admin-worldconfig.json"
        try:
            stamp = path.stat().st_mtime
        except OSError:
            self.settings, self.settings_at = None, 0
            return
        if stamp == self.settings_at and not force:
            return
        loaded = jsonio.read(path)
        if loaded is not None:
            self.settings = loaded
            self.settings_at = stamp

    def _pending(self):
        """Изменения, которые мод применит при следующем запуске сервера: {(вид, ключ): значение}."""
        out = {}
        try:
            for line in (self.data / "admin-settings-pending.txt").read_text(encoding="utf-8").splitlines():
                a = line.split("\t")
                if len(a) >= 3:
                    out[(a[0], a[1])] = a[2]
        except OSError:
            pass
        return out

    def _pending_stamp(self):
        try:
            return (self.data / "admin-settings-pending.txt").stat().st_mtime
        except OSError:
            return 0

    def _write_pending(self, pending):
        path = self.data / "admin-settings-pending.txt"
        if not pending:
            path.unlink(missing_ok=True)
            return
        jsonio.write_text(path, "".join(f"{kind}\t{key}\t{value}\n" for (kind, key), value in pending.items()),
                          newline="", makedirs=False)

    def _server_config(self):
        return json.loads((self.data / "serverconfig.json").read_text(encoding="utf-8-sig"))

    def _server_file_values(self):
        """Настройки сервера из serverconfig.json — при выключенном сервере верны именно они."""
        try:
            cfg = self._server_config()
        except (OSError, ValueError):
            return {}
        return dict(ServerName=cfg.get("ServerName") or "", WelcomeMessage=cfg.get("WelcomeMessage") or "",
                    MaxClients=cfg.get("MaxClients"), HasPassword=bool(cfg.get("Password")),
                    WhitelistMode={0: "Default", 1: "Off", 2: "On"}.get(cfg.get("WhitelistMode"), "Default"),
                    AllowPvP=bool(cfg.get("AllowPvP")), PassTimeWhenEmpty=bool(cfg.get("PassTimeWhenEmpty")),
                    KickClientsAfterAfkSeconds=cfg.get("KickClientsAfterAfkSeconds") or 0,
                    MaxChunkRadius=cfg.get("MaxChunkRadius"))

    def settings_mode(self):
        """'live' — меняем на работающем сервере через мод, 'queued' — сервер выключен, None — сейчас нельзя."""
        st = self.status()
        if st == "stopped":
            return "queued"
        if st in ("running", "external") and self.mod_alive() and self.mod_version() >= SETTINGS_MOD:
            return "live"
        return None

    def settings_view(self):
        self._read_settings()
        s, mode = self.settings or {}, self.settings_mode()
        server = dict(s.get("server") or {}) if mode == "live" else self._server_file_values()
        if mode != "live" and "EntitySpawning" in (s.get("server") or {}):
            server["EntitySpawning"] = s["server"]["EntitySpawning"]     # хранится в сохранении, не в serverconfig
        return dict(available=bool(s.get("defs")), ver=s.get("ver"), mode=mode, status=self.status(),
                    defs=s.get("defs") or {"attrs": [], "presets": []}, playStyle=s.get("playStyle"),
                    active=s.get("active") or {}, current=s.get("current") or {}, server=server,
                    pending=[dict(kind=k, key=key, value=v) for (k, key), v in self._pending().items()],
                    updated=self.settings_at or None)

    @staticmethod
    def _norm(v):
        return "true" if v is True else "false" if v is False else "" if v is None else str(v)

    def set_settings(self, a):
        kind, values = a.get("kind"), a.get("values")
        if kind not in ("world", "server") or not isinstance(values, dict) or not values:
            return "Нечего менять"
        mode = self.settings_mode()
        if mode is None:
            return ("Сейчас настройки менять нельзя: сервер запускается или выключается, "
                    "либо на нём нет мода AdminLink 1.3 (он появится после перезапуска сервера)")
        self._read_settings()
        if kind == "world":
            return self._set_world(values, mode)
        return self._set_server(values, mode)

    def _set_world(self, values, mode):
        s = self.settings or {}
        attrs = {x["code"]: x for x in (s.get("defs") or {}).get("attrs", [])}
        if not attrs:
            return "Список настроек мира ещё неизвестен: запустите сервер один раз с модом AdminLink 1.3"
        clean = {}
        for key, value in values.items():
            at, value = attrs.get(key), self._norm(value)
            if not at:
                return f"Нет такой настройки: {key}"
            if at.get("createOnly") or key in ("worldWidth", "worldLength"):
                return f"«{at['name']}» задаётся только при создании мира"
            allowed = ["true", "false"] if at["type"] == "Bool" else at.get("values")
            if allowed and value not in allowed:
                return f"Недопустимое значение для «{at['name']}»: {value}"
            clean[key] = value
        names = ", ".join(attrs[k]["name"] for k in clean)
        if mode == "live":
            ok, res = self.mod_cmd("wcset", *[x for kv in clean.items() for x in kv])
            self._read_settings(force=True)
            if not ok:
                return self.mod_error(res)
            self._push(f"— настройки мира изменены: {names}; вступят в силу после перезапуска —", "panel")
            return dict(ok=True, info="Сохранено. Изменения вступят в силу после перезапуска сервера.")
        # Сервер выключен: мод применит при следующем запуске. Возврат к прежнему значению просто снимает отложенное.
        pending, current = self._pending(), s.get("current") or {}
        for key, value in clean.items():
            if value == self._norm(current.get(key, attrs[key].get("def"))):
                pending.pop(("world", key), None)
            else:
                pending[("world", key)] = value
        self._write_pending(pending)
        self._push(f"— настройки мира: {names} — применятся при запуске сервера —", "panel")
        return dict(ok=True, info="Запомнено. Применится при следующем запуске сервера.")

    def _set_server(self, values, mode):
        clean = {}
        for key, value in values.items():
            kind = SERVER_SETTINGS.get(key)
            if not kind:
                return f"Нет такой настройки сервера: {key}"
            value = self._norm(value).strip()
            if re.search(r"[\t\r\n]", value):
                return "Значение должно быть в одну строку"
            if kind == "text" and not 0 < len(value) <= 200:
                return "Текст должен быть от 1 до 200 символов"
            if kind == "int":
                if not re.fullmatch(r"\d+", value):
                    return "Нужно целое число"
                lo, hi = SERVER_LIMITS[key]
                if not lo <= int(value) <= hi:
                    return f"Число должно быть от {lo} до {hi}"
            if kind == "bool" and value not in ("true", "false"):
                return "Нужно «да» или «нет»"
            if kind == "whitelist" and value not in WHITELIST_MODES:
                return "Неизвестный режим белого списка"
            if kind == "password" and (" " in value or len(value) > 64):
                return "Пароль — без пробелов, не длиннее 64 символов"
            clean[key] = value
        if mode == "live":
            for key, value in clean.items():
                ok, res = self.mod_cmd("scset", key, value)
                if not ok:
                    return self.mod_error(res)
            self._read_settings(force=True)
        else:
            pending, cfg = self._pending(), self._server_config()
            for key, value in clean.items():
                if key == "EntitySpawning":          # хранится в сохранении мира: применит мод при запуске
                    pending[("server", key)] = value
                elif key == "Password":
                    cfg[key] = value or None
                elif key == "WhitelistMode":
                    cfg[key] = WHITELIST_MODES[value]
                else:
                    cfg[key] = (value == "true" if SERVER_SETTINGS[key] == "bool"
                                else int(value) if SERVER_SETTINGS[key] == "int" else value)
            self._write_pending(pending)
            jsonio.write(self.data / "serverconfig.json", cfg, indent=2)
        shown = ", ".join("Пароль" if k == "Password" else k for k in clean)
        self._push(f"— настройки сервера изменены: {shown} —", "panel")
        if mode == "live":
            info = "Сохранено, уже действует."
        elif set(clean) == {"EntitySpawning"}:
            info = "Запомнено. Применится при следующем запуске сервера."
        else:
            info = "Сохранено в serverconfig.json — подействует, когда сервер запустится."
        return dict(ok=True, info=info)

    def tl_refresh(self):
        """Кнопка «Обновить» у телепортов. Только что открытый телепорт живёт в памяти сервера, пока тот
        не запишет мир, поэтому работающий сервер сначала просим сохраниться и ждём конца записи в логе."""
        saved = None
        if self.can_cmd():
            log = self.logs / "server-main.log"
            try:
                pos = log.stat().st_size
            except OSError:
                pos = 0
            saved = False
            if not self.send("/autosavenow"):
                deadline = time.time() + 45
                while time.time() < deadline and not saved:
                    time.sleep(0.5)
                    try:
                        with open(log, "rb") as f:
                            f.seek(pos)
                            saved = b"Offthread save of savegame done" in f.read()
                    except OSError:
                        pass
        v = self.tl.view(force=True)
        if not v.get("ok"):
            return v.get("error") or "Не удалось прочитать мир"
        # Новое мог уже найти и обычный опрос страницы, поэтому напоминаем обо всём, что ещё с временным названием.
        new = v["added"]["stations"] + v["added"]["lines"]
        waiting = [x["name"] for x in v["stations"] + v["lines"] if x.get("auto")]
        if new:
            info = "Найдены новые: " + ", ".join(new) + ". Названия временные — их можно поменять."
        elif waiting:
            info = "Новых телепортов нет. Ждут названия: " + ", ".join(waiting) + "."
        else:
            info = "Новых телепортов нет."
        if saved is False:
            info += " Сервер не успел сохранить мир — самые свежие телепорты появятся после автосохранения."
        elif saved is None and self.status() != "stopped":
            info += " Сервер не принимает команды: видно то, что он уже сохранил."
        self._push("— телепорты перечитаны: " + info[0].lower() + info[1:] + " —", "panel")
        return dict(ok=True, info=info)

    def world_file(self):
        try:
            cfg = jsonio.read(self.data / "serverconfig.json", {}, kind=dict, encoding="utf-8-sig")
            return Path(cfg["WorldConfig"]["SaveFileLocation"])
        except Exception:
            return None

    def backups(self):
        out = []
        for d, kind in ((self.data / "Backups", "копия"), (self.data / "BackupSaves", "игровая")):
            if d.is_dir():
                for f in d.iterdir():
                    if f.suffix == ".vcdbs":
                        st = f.stat()
                        out.append(dict(name=f.name, kind=kind, size=st.st_size, ts=st.st_mtime))
        return sorted(out, key=lambda b: -b["ts"])[:15]
