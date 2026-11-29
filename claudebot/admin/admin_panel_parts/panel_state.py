"""Part of admin_panel.py (stage Д4, 28.11): players, state, parts, calendar, teleports, routine edits.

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


class _PanelState:
    """Methods of Panel (stage Д4): players, state, parts, calendar, teleports, routine edits. A mixin: Panel (admin_panel.py) inherits it; no state of its own."""

    # ---------- состояние для страницы ----------

    def players(self):
        running = self.status() in ("running", "starting", "external", "stopping")
        online = list(self.cur.online.values()) if running else []
        sessions = {(s["name"], s["start"]): s for s in self.history + self.cur.closed + online}
        now = time.time()
        stats = {}
        for s in sessions.values():
            p = stats.setdefault(s["name"], dict(name=s["name"], sessions=0, total=0, last=0, ip=""))
            end = s["end"] or now
            p["sessions"] += 1
            p["total"] += max(0, end - (s["start"] or end))
            if end >= p["last"]:
                p["last"], p["ip"] = end, s["ip"]
        for x in self._server_players():     # те, чьи заходы в сохранившиеся журналы не попали
            p = stats.setdefault(x["name"], dict(name=x["name"], sessions=0, total=0, last=0, ip=""))
            p.update(role=x["role"], first=x["first"])
            p["last"] = max(p["last"], x["joined"] or 0)
        names = {s["name"] for s in online}
        for p in stats.values():
            p["online"] = p["name"] in names
        return ([dict(name=s["name"], ip=s["ip"], since=s["start"]) for s in online],
                sorted(stats.values(), key=lambda p: -p["last"]))

    def state(self, since, want=None):
        """Состояние для страницы. want=None — всё одним ответом (как до 28.11: старые страницы, стенды). want — набор
        тяжёлых частей (PARTS), которые нужны открытой вкладке: их в ответе нет, есть только версии (parts); саму часть
        страница берёт /api/part, когда версия сменилась. Части, которых не просили, не собираются вовсе."""
        st = self.status()
        online, known = self.players()
        out = self._state_light(st, online, known, since)
        if want is None:
            out.update(bots=self.bots, village=self.village_view(), minds=self.minds_view(), life=self.life_view())
        else:
            names = [n for n in PARTS if n in want]
            out["parts"] = self._build_parts(names)
            if "minds" not in names:
                out["mindAct"] = self._mind_acts()
        out["stale"] = self.code_stale()
        return out

    # ---------- тяжёлые части состояния (28.11): отдельным запросом и только когда изменились ----------
    def _part_values(self, names):
        vals = {}
        if any(n in names for n in VILLAGE_PARTS):
            vv = self.village_view()
            places = (vv or {}).get("places") or []
            key = lambda p: "base" if p.get("id") is None else str(p.get("id"))      # noqa: E731
            if vv is None:
                vals["village"] = None
            else:
                light = {k: x for k, x in vv.items() if k != "zones"}
                light["places"] = [{k: x for k, x in p.items() if k not in ("projects", "log")} for p in places]
                vals["village"] = light
            vals["projects"] = {key(p): p.get("projects") or [] for p in places}
            vals["vlog"] = {key(p): p.get("log") or [] for p in places}
            vals["zones"] = (vv or {}).get("zones") or []
        if "minds" in names:
            vals["minds"] = self.minds_view()
        if "bots" in names:
            vals["bots"] = self.bots
        if "life" in names:
            vals["life"] = self.life_view()
        return {n: vals[n] for n in names}

    def _build_parts(self, names):
        """Собрать части, запомнить их JSON и вернуть версии {имя: версия} (версия — хэш JSON)."""
        import hashlib
        vers = {}
        now = time.time()
        for n, val in self._part_values(names).items():
            data = json.dumps(val, ensure_ascii=False).encode("utf-8")
            ver = hashlib.blake2b(data, digest_size=8).hexdigest()
            with self._parts_lock:
                self._parts[n] = (ver, data, now)
            vers[n] = ver
        return vers

    def part(self, name):
        """Ответ /api/part: {"v": версия, "data": часть} — последняя собранная (обычно опросом, что дал эту версию)."""
        if name not in PARTS:
            return None
        with self._parts_lock:
            c = self._parts.get(name)
        if c is None or time.time() - c[2] > 10:      # не собиралась (панель перезапущена) или давно — собрать сейчас
            self._build_parts([name])
            with self._parts_lock:
                c = self._parts[name]
        return b'{"v":"' + c[0].encode("ascii") + b'","data":' + c[1] + b"}"

    def _mind_acts(self):
        """Чем житель занят по характеру (sleep/rest/work…) — «Обзор» и карта рисуют по ней значок, когда полного
        характера (тяжёлой части minds) на странице нет. Только mind.json, без сборки карточек."""
        out = {}
        try:
            self._brains_module()
            import importlib
            mind = importlib.import_module("mind")
            if not mind.enabled(str(self.data)):
                return out
            for d in (self.data / "claudebots").iterdir():
                if d.is_dir() and d.name.isdigit():
                    a = jsonio.read(d / "brain" / "mind.json", {}, kind=dict).get("activity")
                    if a:
                        out[d.name] = a
        except Exception:      # noqa: BLE001
            pass
        return out

    # ---------- код панели обновился, а процесс старый (28.11, № 5: «Неизвестное действие» 26.11) ----------
    def code_stale(self):
        """Файлы кода (admin/*.py и загруженные модули claudebot/), изменившиеся на диске после того, как процесс панели
        их загрузил. Не пусто — страница предлагает перезапустить панель."""
        now = time.time()
        if now - self._code_check[0] < 10:
            return self._code_check[1]
        files = {Path(__file__).resolve()} | {Path(p).resolve() for p in SOURCE_FILES}      # the panel's own parts too (28.11)
        roots = (os.path.normcase(str(HERE)), os.path.normcase(str(CODE)))
        for m in list(sys.modules.values()):
            f = getattr(m, "__file__", None)
            if f and f.endswith(".py") and os.path.normcase(os.path.abspath(f)).startswith(roots):
                files.add(Path(f).resolve())
                for p in getattr(m, "SOURCE_FILES", ()):          # a module split into parts (routine_parts/…): its parts too
                    files.add(Path(p).resolve())
        changed = []
        for f in files:
            try:
                t = f.stat().st_mtime
            except OSError:
                continue
            seen = self._code_seen.setdefault(str(f), t)
            if t > seen + 1:
                changed.append(f.name)
        self._code_check = (now, sorted(changed))
        return self._code_check[1]

    def _state_light(self, st, online, known, since):
        with self.lock:
            lines = [dict(seq=s, src=src, text=t) for s, src, t in self.console if s > since]
            if since == 0:
                lines = lines[-400:]
            cd = self.countdown
            rp = self._rules_pending()
            return dict(
                status=st, owned=self.proc is not None, canCmd=self.can_cmd(),
                mod=dict(ver=(self.live or {}).get("ver"), ok=self.mod_alive()),
                pid=self.proc.pid if self.proc else self.ext_pid,
                mem=self.mem_mb, port=self.port, data=str(self.data),
                game=dict(pid=self.game_pid, wait=self.game_wait, found=GAME_CLIENT.is_file()),
                started=self.cur.first_ts if st != "stopped" else None,
                autoRestart=self.auto_restart, startOnLaunch=bool(self.prefs.get("startServerOnLaunch")), notice=self.notice,
                countdown=dict(action=cd["action"], left=max(0, cd["at"] - time.time())) if cd else None,
                online=online, known=known, events=list(self.events)[-30:],
                console=lines, seq=self.seq,
                backups=self.backups(), now=time.time(),
                trackedSince=min((x["start"] for x in self.history + self.cur.closed + list(self.cur.online.values())
                                  if x["start"]), default=None),
                live=self.live if st != "stopped" else None,
                npcs=self.npcs if st != "stopped" else [],     # bots (их видно и без сервера, 11.11) — часть PARTS
                npcMod=self.npc_mod and st != "stopped", npcHostileWhy=self._hostile_why(), npcWary=self._wary(),
                # «Правила жителей»: заданное при выключенном сервере показывается сразу, с пометкой (npcRulesPending)
                npcHunger=rp.get("hungerScale", self._hunger_scale()), npcPermadeath=rp.get("permadeath", self._permadeath()),
                npcHostile=rp.get("hostileToBots", self._hostile_to_bots()), npcRulesPending=sorted(rp),
                brains=self.brains_view(),
                mindsOn=self.minds_flag().exists(), chats=self.chats_view(),
                costs=self.costs_view(full=False), overseer=self.overseer_state(),
                engineer=self.engineer_state(),
                map=dict(self.map.info(), spawn=self.spawn, world=self.map.world),
                iconVer=self.icons.version() if self.icons else "",
                calPoints=self.cal_points(),
                settingsAt=f"{self.settings_at}-{self._pending_stamp()}", settingsMode=self.settings_mode(),
                build=page_build())   # страница перезагружается, когда меняется любой её файл

    # ---------- точки «Мира сейчас» (17.10): сезон и температура в выбранных на карте местах, их считает AdminLink 1.5 ----
    def cal_points(self):
        return jsonio.read(self.data / "admin-cal-points.json", [], kind=list)

    def cal_point(self, a):
        pts = self.cal_points()
        op = a.get("op")
        if op == "add":
            try:
                x, z = int(a["x"]), int(a["z"])
            except (KeyError, TypeError, ValueError):
                return "Нужны x и z"
            name = str(a.get("name") or "").strip()[:40] or f"Точка {x - 512000}, {z - 512000}"
            pid = "p%d" % int(time.time() * 1000)
            pts.append({"id": pid, "name": name, "x": x, "z": z})
            info = f"Точка «{name}» добавлена — погода и сезон появятся через пару секунд"
        elif op == "remove":
            pts = [p for p in pts if p.get("id") != a.get("id")]
            info = "Точка убрана"
        elif op == "rename":
            for p in pts:
                if p.get("id") == a.get("id"):
                    p["name"] = str(a.get("name") or "").strip()[:40] or p["name"]
            info = "Название сохранено"
        else:
            return "Неизвестное действие"
        jsonio.write(self.data / "admin-cal-points.json", pts)
        return {"ok": True, "info": info}

    def tp_player(self, a):
        """Перенести игрока на землю в выбранной на карте точке (AdminLink 1.5: команда tp)."""
        who = str(a.get("name") or "").strip()
        try:
            x, z = int(a["x"]), int(a["z"])
        except (KeyError, TypeError, ValueError):
            return "Нужны x и z"
        if not who:
            return "Не указан игрок"
        ok, res = self.mod_cmd("tp", who, str(x), str(z), timeout=8.0)
        if ok:
            return {"ok": True, "info": f"{who} переносится в {x - 512000}, {z - 512000}"}
        if res and res[0] == "unknown-verb":
            return "Перенос игроков появится после перезапуска сервера (нужен AdminLink 1.5)"
        if res and res[0] == "timeout":
            return "Мод AdminLink не ответил — сервер запущен?"
        if res and res[0] == "no-such-player":
            return f"{who} сейчас не в игре"
        return "Не вышло: " + " ".join(res or ["?"])

    def death_tp(self, a):
        """Перенести игрока к месту его последней смерти (кнопка «☠⤳» в списке игроков, 25.11). Игра хранит место в
        сохранении (lastDeathLocations): мир сохраняется (/autosavenow), читается с копии, игрок переносится /tp."""
        import deathpoint
        who = str(a.get("name") or "").strip()
        if not who:
            return "Не указан игрок"
        world = self.world_file()
        if not world or not world.is_file():
            return "Не найден файл мира"
        err = self.send("/autosavenow")
        if err:
            return err
        time.sleep(6)                           # (the save is written off-thread)
        pos = deathpoint.last_death(world, who)
        if isinstance(pos, str):
            return pos[:1].upper() + pos[1:]
        x, y, z = (round(c) for c in pos)
        err = self.send("/tp %s =%d =%d =%d" % (who, x, y, z))
        if err:
            return err
        sx, sz = (self.spawn[0], self.spawn[1]) if self.spawn else (0, 0)
        return {"ok": True, "info": f"{who} переносится к месту смерти: X {x - sx}, Z {z - sz}, высота {y}"}

    # ---------- распорядок жителя списком: отключить или вернуть дело, свой пункт (routine.json → "admin") ----------
    def routine_edit(self, a):
        try:
            bot = int(a.get("bot"))
        except (TypeError, ValueError):
            return "Не указан житель"
        p = self.data / "claudebots" / str(bot) / "brain" / "routine-admin.json"
        cur = jsonio.read(p, {}, kind=dict)
        cur.setdefault("off", [])
        cur.setdefault("extra", [])
        op, key = a.get("op"), str(a.get("key") or "").strip()
        if op == "off" and key and key not in cur["off"]:
            cur["off"].append(key)
        elif op == "on":
            cur["off"] = [k for k in cur["off"] if k != key]
        elif op == "add":
            text = str(a.get("text") or "").strip()
            if not text:
                return "Пустой пункт"
            cur["extra"].append({"id": "x%d" % int(time.time() * 1000), "text": text[:300], "at": time.time()})
        elif op == "remove":
            cur["extra"] = [e for e in cur["extra"] if e.get("id") != key]
        elif op == "edit":
            for e in cur["extra"]:
                if e.get("id") == key:
                    e["text"] = str(a.get("text") or e["text"]).strip()[:300]
        else:
            return "Неизвестное действие"
        jsonio.write(p, cur, indent=1)
        return {"ok": True, "info": "Распорядок изменён"}

    def routine_list(self, bot):
        """Пункты распорядка жителя по порядку (claudebot/routine.py plan_list) и правки админа."""
        try:
            routine = self._cb_import("routine")
            return routine.plan_list(str(self.data), int(bot))
        except Exception as ex:      # noqa: BLE001
            return {"error": f"{type(ex).__name__}: {ex}"}
