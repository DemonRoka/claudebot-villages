"""Part of admin_panel.py (stage Д4, 28.11): brains, minds, life, needs: switches and views.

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


class _PanelServices:
    """Methods of Panel (stage Д4): brains, minds, life, needs: switches and views. A mixin: Panel (admin_panel.py) inherits it; no state of its own."""

    # ---------- агенты: у каждого бота с мозгом «агент» свой маленький Claude (claudebot/brains.py) ----------
    # Включаются только переключателем в панели (флаг claudebots/brains-on в папке данных сервера).

    def _brains_flag(self):
        return self.data / "claudebots" / "brains-on"

    def _brains_module(self):
        import importlib
        import sys
        folder = str(CODE)
        if folder not in sys.path:
            sys.path.insert(0, folder)
        return importlib.import_module("brains")

    def _service_module(self):
        return self._cb_import("service")

    def service_on(self):
        """Служба деревень работает (свежий пульс service.json живого процесса) — её состояние, иначе None."""
        try:
            b = self._service_module().running(str(self.data))
        except Exception:      # noqa: BLE001
            return None
        if b:
            self._svc_seen = time.time()
        return b

    def service_near(self):
        """Служба работает или жила меньше SERVICE_GAP с назад: её перезапуск (reload) — пауза в несколько секунд, за
        которую панель не подхватывает ни жителей, ни «Деревня живёт», ни смотрителя (19.10 17:08 подхватила — у каждого
        жителя стало два агента, каждое событие — два хода)."""
        return bool(self.service_on()) or time.time() - getattr(self, "_svc_seen", 0) < SERVICE_GAP

    def _ensure_service(self):
        try:
            if self.service_on():
                return True
            info = self._service_module().start(str(self.data))
            self._push(f"— служба деревень: {info} —", "panel")
            return bool(self.service_on())
        except Exception as ex:      # noqa: BLE001
            self._push(f"— служба деревень не запустилась: {ex} —", "panel")
            return False

    def set_brains(self, on, quiet=False):
        """Агентов держит только служба (с 28.11, этап Д1): она смотрит на флаг claudebots/brains-on раз в 5 с. Панель
        ставит или снимает флаг и следит, чтобы служба работала, — своих агентов у панели нет."""
        flag = self._brains_flag()
        if on:
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("on", encoding="utf-8")
            if not self.service_near() and not self._ensure_service():
                return "Агенты включены, но служба деревень не запустилась (claudebots/service.log)"
            return None if quiet else {"ok": True, "info": "Агенты включены (их ведёт служба деревень)"}
        try:
            flag.unlink()
        except OSError:
            pass
        return None if quiet else {"ok": True, "info": "Агенты выключены"}

    def brains_view(self):
        """Агенты жителей — по файлам службы (brains.json, service.json)."""
        svc = self.service_on()
        if not svc:
            return {"on": False}
        b = jsonio.read(self.data / "claudebots" / "brains.json", {}, kind=dict)
        if not self._brains_flag().exists():
            return {"on": False, "service": True}
        if (svc.get("parts") or {}).get("asleep"):
            # сервер выключен: служба держит агентов и смотрителя спящими, с сервером они проснутся сами (10.11)
            return {"on": True, "service": True, "asleep": True}
        if not b:
            return {"on": False, "service": True}
        return {"on": True, "service": True, "cli": bool(b.get("cli")), "loggedIn": b.get("loggedIn"),
                "budget": b.get("budget"), "account": b.get("account"), "plan": b.get("plan"),
                "bots": {str(x.get("id")): x for x in b.get("bots") or []}}

    def minds_flag(self):
        return self.data / "claudebots" / "minds-on"

    def set_minds(self, on):
        """Характер жителей вкл/выкл: флаг claudebots/minds-on (mind.py смотрит его раз в 5 с, перезапуск не нужен)."""
        flag = self.minds_flag()
        if on:
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("on", encoding="utf-8")
            return {"ok": True, "info": "Характер включён: жители спят и отдыхают по нуждам и расписанию, агенты видят настроение"}
        try:
            flag.unlink()
        except OSError:
            pass
        return {"ok": True, "info": "Характер выключен: распорядок живёт по своим часам, как раньше"}

    def set_mind_work(self, a):
        """Приоритет вида работы жителя: kind=…, value=0..4, или reset=true."""
        try:
            self._brains_module()
            import importlib
            mind = importlib.import_module("mind")
            if not mind.enabled(str(self.data)):
                return "Характер выключен"
            bot = int(a.get("bot"))
            if a.get("reset"):
                req = {"op": "work", "reset": True, "src": "admin"}
            else:
                kind, value = str(a.get("kind") or ""), int(a.get("value"))
                if kind not in mind.defs()["work"]["kinds"] or not 0 <= value <= 4:
                    return "Нет такого вида работы или приоритета"
                req = {"op": "work", "set": {kind: value}, "src": "admin"}
            mind._send(str(self.data), bot, req)
            return None
        except Exception as e:
            return f"Не вышло: {e}"

    def set_mind_hours(self, a):
        """Расписание жителя по часам: hours — 24 значения sleep/work/joy/any, или reset=true (по линии работы)."""
        try:
            self._brains_module()
            import importlib
            mind = importlib.import_module("mind")
            if not mind.enabled(str(self.data)):
                return "Характер выключен"
            bot = int(a.get("bot"))
            hours = None if a.get("reset") else a.get("hours")
            if hours is not None and (not isinstance(hours, list) or len(hours) != 24
                                      or any(h not in ("sleep", "work", "joy", "any") for h in hours)):
                return "Нужно 24 часа: сон, работа, досуг или любое"
            mind._send(str(self.data), bot, {"op": "hours", "hours": hours, "reset": hours is None, "src": "admin"})
            return None
        except Exception as e:
            return f"Не вышло: {e}"

    def minds_view(self):
        """Характер ботов (claudebot/mind.py): нужды, мысли, настроение. Включается флагом, агенты тут ни при чём."""
        try:
            self._brains_module()               # путь к claudebot/ в sys.path
            import importlib
            mind = importlib.import_module("mind")
            if not mind.enabled(str(self.data)):    # выключены (нет claudebots/minds-on): карточек нет
                return None
            # характер ведёт служба: здесь только чтение её mind.json (свой Keeper у панели был бы вторым писателем)
            out = {}
            for d in (self.data / "claudebots").iterdir():
                st = None
                if d.is_dir() and d.name.isdigit():
                    st = jsonio.read(d / "brain" / "mind.json")
                if st:
                    try:
                        out[d.name] = mind._from_file(str(self.data), int(d.name), st).view()
                    except Exception as ex:      # noqa: BLE001
                        out[d.name] = {"id": int(d.name), "error": str(ex)}
            return out
        except Exception:
            return None

    # ---------- «Деревня живёт», расход агентов, смотритель (claudebot/life.py, claudebot/overseer.py) ----------
    # Деревня живёт сама: желаемое — claudebots/life.json, шаг к нему раз в 30 с в своём потоке (Life.tick). Смотритель —
    # Overseer.tick раз в 30 с (сам решает, пора ли думать); его ещё может не быть — тогда панель работает без него.

    def _cb_import(self, name):
        import importlib
        import sys
        folder = str(CODE)
        if folder not in sys.path:
            sys.path.insert(0, folder)
        dev = str(CODE.parent / "dev")      # наша кухня (инженер) — в dev/ рядом с claudebot/ с 10.11; в пакете её нет
        if os.path.isdir(dev) and dev not in sys.path:
            sys.path.append(dev)
        return importlib.import_module(name)

    def life_obj(self):
        """Life этой папки данных (один на панель); не импортируется — None, новая попытка через 2 мин."""
        if self._life is None and time.time() >= self._life_retry:
            with _MAKE_LOCK:
                if self._life is None:
                    try:
                        self._life = self._cb_import("life").Life(str(self.data))
                        self._life_err = None
                    except Exception as e:      # noqa: BLE001
                        self._life_retry, self._life_err = time.time() + 120, f"{type(e).__name__}: {e}"
        return self._life

    def _server_takes_orders(self):
        return self.status() in ("running", "external") and self.npc_mod

    def life_view(self):
        """Life.status() для страницы (раз в 2 с хватит: её опрашивают каждые 2 с)."""
        life = self.life_obj()
        if life is None:
            return {"available": False, "error": self._life_err}
        now = time.time()
        if self._life_cache and now - self._life_cache[0] < 2:
            return self._life_cache[1]
        try:
            v = dict(life.status(self._server_takes_orders()), available=True)
        except Exception as e:      # noqa: BLE001
            v = {"available": False, "error": f"{type(e).__name__}: {e}"}
        self._life_cache = (now, v)
        return v

    def life_action(self, a):
        """POST life {place: N|"base", on: true|false|"manual"} — выключатель места («НПС → Деревня»): живёт / выключено
        (все его жители сразу уходят из мира) / ручной режим; без place — у всех мест; {bot: N, on, model, wander,
        routine} — участие и настройки бота."""
        life = self.life_obj()
        if life is None:
            return "«Деревня живёт» недоступна: " + (self._life_err or "claudebot/life.py не загрузился")
        a = dict(a)
        bot, on, place = a.pop("bot", None), a.pop("on", None), a.pop("place", None)
        fields = {k: v for k, v in a.items() if k in ("model", "wander", "routine")}
        try:
            info = life.set(on=on, bot=bot, place=place, **fields) if place is not None and bot is None \
                else life.set(on=on, bot=bot, **fields)
        except ValueError as e:         # LifeError
            return str(e)
        if a.get("apply") and bot is not None and "routine" in fields:
            # Кнопка «распорядок» в карточке: сразу, а не когда до него дойдёт шаг Life (у места «вручную» — никогда).
            want = str(fields["routine"]).lower() in ("1", "true", "yes", "on", "да", "вкл")
            bid = str(bot) if str(bot).isdigit() else next((str(x.get("id")) for x in self._bot_list()
                                                            if str(x.get("name") or "").lower() == str(bot).lower()), None)
            if bid:
                code, out = life._run_ctl(["--bot", bid, "routine", "on" if want else "off"])
                if code != 0:
                    return "Распорядок не переключился: " + (out.splitlines()[-1] if out else "нет ответа")
                info = "Распорядок " + ("включён" if want else "выключен")
        self._life_cache = None
        self._life_poke, self._life_next = True, 0      # первый шаг — сразу, а не через полминуты (и после идущего шага)
        return {"ok": True, "info": info}

    def _keep_life(self):
        """«Деревня живёт» шагает служба (service.py, раз в 30 с); панель шагов не делает (с 28.11, этап Д1). Здесь только
        проверка раз в 30 с, что служба работает: нет её (упала?) — поднять снова, не чаще раза в 5 мин."""
        self._life_next = time.time() + 30
        self._keep_service()

    def _keep_service(self):
        """Службы нет (и она не перезапускается) — поднять; попытка не чаще раза в 5 мин, чтобы не плодить запуски."""
        if self.service_near() or getattr(self, "_svc_tried", 0) > time.time():
            return
        self._svc_tried = time.time() + 300
        self._ensure_service()

    @staticmethod
    def _json_file(path):
        return jsonio.read(path)

    def _bot_body(self, bot, need="satMax"):
        """(запись бота в state.json или None): id сущности, sat/satMax, hp/hpMax — для консоли игры."""
        e = next((b for b in (self._json_file(self.data / "claudebots" / "bots.json") or {}).get("bots") or []
                  if str(b.get("id")) == str(bot)), None)
        path = (e or {}).get("state") or f"claudebots/{bot}/state.json"
        st = self._json_file(self.data / path) or {}
        b = st.get("bot") or {}
        if not b or time.time() - float(st.get("ts") or 0) > 60 or b.get("id") is None or not b.get(need):
            return None
        return b

    # Здоровье — тоже тело в игре (13.10: «восстанови хп Гордею и добавь возможность через уголок админа, как с
    # нуждами»): `/entity cmd e[id=…] setattr float health/currenthealth N` — то же дерево health, что лечит
    # EntityBehaviorHealth и что мод пишет в state.json (hp, hpMax). «Держать полным» — claudebots/health-hold.json
    # ({"6": true}), _keep_needs раз в 15 с возвращает максимум. Убавить можно до 1 — панель бота не убивает.
    def _hp_hold(self):
        h = self._json_file(self.data / "claudebots" / "health-hold.json")
        return {str(k) for k, v in h.items() if v} if isinstance(h, dict) else set()

    def _set_hp_hold(self, bot, on):
        hold = self._hp_hold()
        (hold.add if on else hold.discard)(str(bot))
        path = self.data / "claudebots" / "health-hold.json"
        jsonio.write(path, {k: True for k in sorted(hold, key=int)}, ensure_ascii=True)

    def _set_health(self, bot, full=False, delta=0.0):
        b = self._bot_body(bot, "hpMax")
        if b is None:
            return "Житель сейчас не в мире — здоровье меняется, когда он стоит в игре"
        if b.get("alive") is False:
            return "Житель погиб — возродится сам через несколько секунд, тогда и лечите"
        mx = float(b["hpMax"])
        last = getattr(self, "_hp_last", {}).get(int(bot))        # щелчки подряд — от только что поставленного
        base = last[0] if last and time.time() - last[1] < 5 else float(b.get("hp") or 0)
        new = mx if full else max(min(1.0, mx), min(mx, base + delta * mx))
        err = self.send(f"/entity cmd e[id={int(b['id'])}] setattr float health/currenthealth {new:.1f}")
        if not err:
            if not hasattr(self, "_hp_last"):
                self._hp_last = {}
            self._hp_last[int(bot)] = (new, time.time())
        return err

    def _set_food(self, bot, full=False, delta=0.0):
        b = self._bot_body(bot)
        if b is None:
            return "Житель сейчас не в мире — сытость меняется, когда он стоит в игре"
        mx = float(b["satMax"])
        # Щелчки подряд: мод пишет сытость в state.json раз в 1–2 с — следующий шаг считается от только что поставленного,
        # а не от устаревшего снимка (иначе два «+» за секунду давали один).
        last = getattr(self, "_food_last", {}).get(int(bot))
        base = last[0] if last and time.time() - last[1] < 5 else float(b.get("sat") or 0)
        new = mx if full else max(0.0, min(mx, base + delta * mx))
        err = self.send(f"/entity cmd e[id={int(b['id'])}] setattr float hunger/currentsaturation {int(round(new))}")
        if not err:
            if not hasattr(self, "_food_last"):
                self._food_last = {}
            self._food_last[int(bot)] = (new, time.time())
        return err

    def need_action(self, a):
        try:
            bot = int(a.get("bot"))
        except (TypeError, ValueError):
            return "Какой житель?"
        need, op = a.get("need"), a.get("op")
        if need in ("rest", "joy") and self._cb_import("mind").need_gone(need):
            # 12.11: досуг и отдых пока убраны у всех (mind.NEEDS_OFF) — ни −/+, ни «выкл», ни расхода
            return "%s сейчас убран%s у всех жителей" % ("Бодрость" if need == "rest" else "Досуг", "а" if need == "rest" else "")
        if op == "rate":
            # 11.11: «чтобы усталость у них копилась тоже в 4 раза медленнее» — расход бодрости/досуга у жителя
            # (mind.py rate); сытость — тело в игре, её расход — «hunger» бота (мод).
            if need not in ("rest", "joy"):
                return "Расход задаётся для бодрости и досуга (сытость — «Расход еды» жителя)"
            try:
                v = float(str(a.get("value")).replace(",", "."))
            except (TypeError, ValueError):
                return "Расход — число от 0,05 до 4 (1 — как у всех, 0,25 — вчетверо медленнее)"
            if not 0.05 <= v <= 4:
                return "Расход — число от 0,05 до 4 (1 — как у всех, 0,25 — вчетверо медленнее)"
            mind = self._cb_import("mind")
            mind._send(str(self.data), bot, {"op": "need", "need": need, "rate": v, "src": "admin"})
            return {"ok": True, "info": "%s убывает ×%s" % ("Бодрость" if need == "rest" else "Досуг", ("%g" % v).replace(".", ","))}
        if need not in ("food", "rest", "joy", "health") or op not in ("add", "sub", "off", "on", "full") \
                or (op == "full" and need != "health"):
            return "Нужда food|rest|joy|health, действие add|sub|off|on (full — только health)"
        step = self.NEED_STEP if op == "add" else -self.NEED_STEP
        if need == "health":                        # характер здоровья не знает: только тело и файл «держать»
            if op in ("off", "on"):
                self._set_hp_hold(bot, op == "off")
            if op == "on":
                return {"ok": True, "info": "Здоровье снова как у всех: убывает от ран, лечится само"}
            err = self._set_health(bot, full=op in ("off", "full"), delta=step)
            if err and op == "off":
                return {"ok": True, "info": "Здоровье будет держаться полным, как только житель встанет в мир"}
            return err or ({"ok": True, "info": "Здоровье держится полным: панель раз в 15 с лечит до максимума"}
                           if op == "off" else None)
        mind = self._cb_import("mind")
        if need == "food" and op in ("add", "sub", "off"):
            err = self._set_food(bot, full=op == "off", delta=step)
            if err:
                return err
        if op in ("off", "on"):
            req = {"op": "need", "need": need, "freeze": op == "off", "src": "admin"}
            if need == "rest":
                # Не спит — значит, не держит ускорение ночи (мод ждёт, пока все боты лягут): nightFree на время паузы,
                # потом — как было (Life для жителей «живого» места считает так же: life._rest_off).
                if op == "off":
                    req["nightFreeBefore"] = bool((self._bot_entry(bot) or {}).get("nightFree", False))
                    nf = True
                else:
                    m = self._json_file(self.data / "claudebots" / str(bot) / "brain" / "mind.json") or {}
                    nf = bool(m.get("nightFreeBefore", False))
                threading.Thread(target=self._bot_order, args=({"do": "set", "bot": bot, "nightFree": nf},),
                                 kwargs={"timeout": 20}, daemon=True).start()
            mind._send(str(self.data), bot, req)
        elif need != "food":
            mind._send(str(self.data), bot, {"op": "need", "need": need, "add": step, "src": "admin"})
        return None                                 # характер ведёт служба: она увидит просьбу за 10 с

    def _keep_needs(self):
        """Выключенная админом сытость держится на максимуме: раз в 15 с, если тело бота её проело (игра тратит её сама)."""
        for b in (self._json_file(self.data / "claudebots" / "bots.json") or {}).get("bots") or []:
            try:
                m = self._json_file(self.data / "claudebots" / str(b["id"]) / "brain" / "mind.json") or {}
                if not (m.get("frozen") or {}).get("food"):
                    continue
                body = self._bot_body(b["id"])
                if body and float(body.get("sat") or 0) < float(body["satMax"]) - 10:
                    self._set_food(b["id"], full=True)
            except Exception:      # noqa: BLE001 — один бот не мешает остальным
                continue
        for k in self._hp_hold():                   # «держать здоровье полным»: ранили — вылечить до максимума
            try:
                body = self._bot_body(k, "hpMax")
                if body and body.get("alive") is not False and float(body.get("hp") or 0) < float(body["hpMax"]) - 0.5:
                    self._set_health(k, full=True)
            except Exception:      # noqa: BLE001
                continue
