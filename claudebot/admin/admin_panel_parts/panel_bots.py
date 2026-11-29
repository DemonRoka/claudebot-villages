"""Part of admin_panel.py (stage Д4, 28.11): spawn, rules (hunger, permadeath, hostile), reading a resident, orders of the residents.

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


class _PanelBots:
    """Methods of Panel (stage Д4): spawn, rules (hunger, permadeath, hostile), reading a resident, orders of the residents. A mixin: Panel (admin_panel.py) inherits it; no state of its own."""

    def _default_spawn(self):
        try:
            cfg = jsonio.read(self.data / "serverconfig.json", {}, kind=dict, encoding="utf-8-sig")
            return [cfg["MapSizeX"] // 2, cfg["MapSizeZ"] // 2]
        except Exception:
            return [512000, 512000]

    def _read_live(self):
        """admin-players.json от мода AdminLink; устаревший файл (сервер выключен) не берём."""
        path = self.data / "admin-players.json"
        try:
            stamp = path.stat().st_mtime
            if time.time() - stamp > 15:
                self.live = None
                return
            text = path.read_text(encoding="utf-8")
            try:
                live = json.loads(text)
            except ValueError:
                # внешность игрока мод отдаёт готовым куском от игры; если он испортил JSON, читаем без него
                live = json.loads(re.sub(r',"skin":\{[^{}]*\}', "", text))
        except FileNotFoundError:
            self.live = None
            return
        except (OSError, ValueError):
            return
        if Icons:
            for p in live.get("players") or []:
                p["look"] = Icons.look_key(p)   # меняется вместе с внешностью и одеждой: часть адреса фигурки
        self.live, self.live_at = live, stamp
        self.map.set_save(self.world_file())
        sp = live.get("spawn")
        if sp:
            self.spawn = [math.floor(sp[0]), math.floor(sp[2])]

    # ---------- боты-компаньоны (мод ClaudeBot) ----------
    # Мод 0.2+ ведёт список ботов в claudebots/bots.json; у каждого свои файлы приказов, событий и состояния.
    # Без списка (старый мод) бот один — на файлах claudebot-*. Приказы самому списку (создать, удалить,
    # настроить) идут в claudebots/in, ответы — в claudebots/events.jsonl.

    def _bot_list(self):
        lst = jsonio.read(self.data / "claudebots" / "bots.json", {}, kind=dict).get("bots")
        return lst or []      # (no bots.json: no bots — 11.11, the default «Клод» №1 is gone from the mod too)

    def _hunger_scale(self):
        """Множитель расхода еды всех НПС (bots.json «hungerScale», 1 — как у игрока); файл читается, когда он меняется."""
        p = self.data / "claudebots" / "bots.json"
        try:
            mt = p.stat().st_mtime
        except OSError:
            return 1.0
        c = getattr(self, "_hscale", None)
        if not c or c[0] != mt:
            d = jsonio.read(p, None, kind=dict)
            v = c[1] if c else 1.0
            if d is not None:
                try:
                    v = float(d.get("hungerScale") or 1)
                except (ValueError, TypeError):
                    pass
            c = self._hscale = (mt, v)
        return c[1]

    def _wary(self):
        """Жители «настороже» вкл/выкл (claudebots/wary.json, wary.py и мод Wary.cs; 26.11)."""
        try:
            return self._cb_import("wary").on(str(self.data))
        except Exception:      # noqa: BLE001
            return False

    def _permadeath(self):
        """Пермасмерть жителей вкл/выкл (bots.json «permadeath», мод Permadeath.cs; 21.11)."""
        p = self.data / "claudebots" / "bots.json"
        try:
            mt = p.stat().st_mtime
        except OSError:
            return False
        c = getattr(self, "_pdeath", None)
        if not c or c[0] != mt:
            d = jsonio.read(p, None, kind=dict)
            v = bool(d.get("permadeath")) if d is not None else (c[1] if c else False)
            c = self._pdeath = (mt, v)
        return c[1]

    def _dead_list(self):
        """Погибшие насовсем (bots.json «dead» и их claudebots/N/dead.json): [{id, name, …, village, cause, pos, t}]."""
        try:
            return self._cb_import("permadeath").fallen_view(self.data)
        except Exception:      # noqa: BLE001 — без записи погибших список живых всё равно виден
            return []

    def _hostile_to_bots(self):
        """Жители для мира — игроки (bots.json «hostileToBots», по умолчанию да с 28.11; мод AsPlayer.cs)."""
        p = self.data / "claudebots" / "bots.json"
        try:
            mt = p.stat().st_mtime
        except OSError:
            return True
        c = getattr(self, "_hostile", None)
        if not c or c[0] != mt:
            d = jsonio.read(p, None, kind=dict)
            if d is not None:
                v, why = d.get("hostileToBots") is not False, str(d.get("hostileWhy") or "")
            else:
                v, why = c[1:] if c else (True, "")
            c = self._hostile = (mt, v, why)
        return c[1]

    def _hostile_why(self):
        """Почему переключатель не работает на этом сервере (bots.json «hostileWhy»), или пусто."""
        self._hostile_to_bots()
        c = getattr(self, "_hostile", None)
        return c[2] if c else ""

    def _rules_path(self):
        return self.data / "claudebots" / "panel-rules.json"

    def _rules_pending(self):
        d = jsonio.read(self._rules_path(), {}, kind=dict)
        return {k: d[k] for k in self.RULE_KEYS if k in d}

    def _rules_write(self, d):
        p = self._rules_path()
        if not d:
            try:
                p.unlink()
            except OSError:
                pass
            return
        jsonio.write(p, d)

    def _rules_pend(self, key, value):
        """Запомнить правило до запуска; совпало с тем, что уже в мире, — просто снять отложенное."""
        with self._rules_lock:
            d = self._rules_pending()
            now = {"hungerScale": self._hunger_scale(), "permadeath": self._permadeath(),
                   "hostileToBots": self._hostile_to_bots()}[key]
            if value == now:
                d.pop(key, None)
            else:
                d[key] = value
            self._rules_write(d)

    def _rules_drop(self, key):
        with self._rules_lock:
            d = self._rules_pending()
            if key in d:
                d.pop(key)
                self._rules_write(d)

    def _rules_apply(self):
        """Мод ожил: отдать ему отложенные правила. Не дождались ответа — останутся до следующего раза."""
        try:
            for k, v in self._rules_pending().items():
                ev = self._bot_order({"do": k, "value": v})
                if ev is None:
                    continue
                self._rules_drop(k)
                name = {"hungerScale": "еда жителей ×%s" % str(v).replace(".", ","),
                        "permadeath": "пермасмерть " + ("вкл" if v else "выкл"),
                        "hostileToBots": "мобы на жителей " + ("да" if v else "нет")}[k]
                if ev.get("state") == "ok":
                    self._push(f"— правило жителей применено при запуске: {name} —", "panel")
                else:
                    self._push(f"— правило жителей не применилось ({name}): {self._bot_error(ev)} —", "panel")
        finally:
            self._rules_busy = False

    def _rep_why(self, bid, keep=4):
        """{имя игрока: [{t, d, text}…]} — последние причины, по которым житель менял отношение к игроку (его
        brain/opinions.json, ключи «p:Имя»); панель показывает их под числом отношения."""
        rec = jsonio.read(self.data / "claudebots" / str(bid) / "brain" / "opinions.json", {}, kind=dict)
        out = {}
        for key, row in (rec.get("of") or {}).items():
            if not str(key).startswith("p:") or not isinstance(row, dict):
                continue
            why = [{"t": w.get("t"), "d": w.get("d"), "text": str(w.get("text") or "")[:90]}
                   for w in (row.get("why") or []) if isinstance(w, dict) and w.get("text")]
            if why:
                out[str(row.get("name") or key[2:])] = why[-keep:]
        return out

    def _read_npc(self):
        """Состояние всех ботов. Свежий файл состояния хоть одного — мод работает; запись бота устроена как у игрока."""
        lst = self._bot_list()
        npcs, bots, alive = [], [], False
        old = {n.get("botId"): n for n in self.npcs}
        hp_hold = self._hp_hold()
        old_trade = {x.get("id"): x.get("trade") for x in (self.bots or [])}
        try:
            eff = self._cb_import("efficiency")     # надетые сумки и места в сумке — тем же счётом, что видят агенты
        except Exception:                           # noqa: BLE001 — без него «Снаряжение» покажет только сами слоты
            eff = None
        for d in lst:
            path = self.data / d["state"]
            rec, st = None, None
            try:
                if time.time() - path.stat().st_mtime <= 15:
                    st = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                pass
            except (OSError, ValueError):
                alive = True                    # мод как раз переписывает файл: остаётся прежняя запись
                rec = old.get(d["id"])
            if st is not None:
                alive = True
                b = st.get("bot")
                if b and "x" in b:
                    b["npc"] = True
                    b["botId"] = d["id"]
                    b["sel"] = "npc:%s" % d["id"]
                    if Icons:
                        b["look"] = Icons.look_key(b)
                    if eff:
                        try:
                            b["bags"] = eff.capacity(b)
                        except Exception:           # noqa: BLE001
                            pass
                    rec = b
            if rec:
                npcs.append(rec)
            bots.append({k: d.get(k) for k in ("id", "name", "female", "brain", "model", "persona", "look", "removing",
                                               "wander", "zone", "color")}
                        | {"inWorld": bool(rec), "sel": "npc:%s" % d["id"], "task": rec.get("task") if rec else None,
                           "hpHold": str(d["id"]) in hp_hold,       # «держать здоровье полным» (НПС → Боты → Нужды)
                           # сделки, список «предлагаю / нужно», отношение к игрокам (Deals.cs в моде)
                           "trade": st.get("trade") if st is not None else old_trade.get(d["id"]),
                           # за что менялось отношение к игрокам (brain/opinions.json жителя): последние причины с датой
                           "repWhy": self._rep_why(d["id"])})
        # No bot at all (a new world starts with none since 11.11): the bots' mod is alive when its AdminLink part is — one
        # mod (claudebot 0.3.0) — else the first bot could never be made («мод ботов не работает»).
        # The dead for good (permadeath, 21.11): bots.json lists them apart; the cards show «погиб» with the record.
        for x in self._dead_list():
            bots.append({"id": x["id"], "name": x.get("name"), "female": x.get("female"), "color": x.get("color"),
                         "look": x.get("look"), "brain": x.get("brain"), "model": x.get("model"), "persona": x.get("persona"),
                         "dead": x, "inWorld": False, "sel": "npc:%s" % x["id"], "task": None})
        if not alive and self.mod_alive():
            alive = True
        self.npc_mod = alive
        if alive and not self._rules_busy and self._rules_path().exists():
            self._rules_busy = True          # правила, заданные при выключенном сервере, — моду, как только он ожил
            threading.Thread(target=self._rules_apply, daemon=True, name="rules").start()
        self.npcs = npcs if alive else []
        # The list from bots.json even with the server off (11.11: «видеть ботов, когда сервер офлайн, назначать
        # им деревни, переселять и удалять их») — none of them in the world then.
        self.bots = bots

    def _delete_offline(self, bot, name):
        """Удалить бота при выключенном сервере (11.11): в bots.json отметка «removing» — мод при запуске уберёт
        его, как приказ remove (тело в мире — как загрузится его участок; вещи оставит там, где был)."""
        p = self.data / "claudebots" / "bots.json"
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return f"Не прочитать bots.json: {e}"
        hit = next((d for d in (doc.get("bots") or []) + (doc.get("dead") or []) if str(d.get("id")) == str(bot)), None)
        if hit is None:
            return "Такого жителя нет"
        if hit.get("removing"):
            return {"ok": True, "info": f"«{name}» и так будет удалён при запуске сервера"}
        # The mod keeps its list in the savegame (bots.json is its copy for the tools): what to do at its start goes to
        # claudebots/panel-pending.json, which it reads, marks «removing» and deletes (Manager.cs LoadList).
        pend = self.data / "claudebots" / "panel-pending.json"
        pd = jsonio.read(pend, {}, kind=dict)
        ids = [int(x) for x in pd.get("remove") or []]
        if int(bot) not in ids:
            ids.append(int(bot))
        pd["remove"] = ids
        jsonio.write(pend, pd, ensure_ascii=True)
        hit["removing"] = True                  # (shown so in the panel until the mod rewrites bots.json)
        jsonio.write(p, doc, indent=2)
        self._read_npc()
        return {"ok": True, "info": f"«{name}» будет удалён при запуске сервера: мод уберёт его из мира, вещи останутся там, где он был"}

    def _bot_entry(self, bot):
        for d in self._bot_list():
            if str(d["id"]) == str(bot):
                return d
        # погибший насовсем (bots.json «dead»): его карточка, удаление, оживление
        dead = jsonio.read(self.data / "claudebots" / "bots.json", {}, kind=dict).get("dead") or []
        return next((d for d in dead if str(d.get("id")) == str(bot)), None)

    def _bot_order(self, order, bot=None, timeout=20, cancel=False):
        """Кладёт приказ боту (bot — его номер) или списку ботов (bot=None) и ждёт ответа мода (ok или failed); None — не дождались.
        cancel: если мод так и не взял приказ, он убирается, чтобы не выполниться потом невпопад."""
        return servicework.bot_order(self.data, order, bot, timeout, cancel, entry=self._bot_entry,
                                     on_reply=lambda e: self._read_npc())

    def _bot_error(self, ev):
        if ev is None:
            return "Мод не ответил: сервер выключен или занят"
        msg = ev.get("msg") or "без объяснений"
        if msg.startswith("there is a bot called"):
            return "Житель с таким именем уже есть"
        return "Не получилось: " + self.BOT_ERRORS.get(msg, msg)

    def npc_order(self, a):
        """Боты из панели: поставить в точку карты (или перенести), остановить, убрать из мира;
        создать нового, настроить, удалить; включить или выключить агентов."""
        op = a.get("op")
        if op == "brains":
            return self.set_brains(bool(a.get("on")))
        if op == "minds":
            return self.set_minds(bool(a.get("on")))
        if op == "mindwork":
            return self.set_mind_work(a)
        if op == "mindhours":
            return self.set_mind_hours(a)
        if op == "delete" and self.status() == "stopped":
            d0 = self._bot_entry(a.get("bot", 1))
            return self._delete_offline(a.get("bot", 1), (d0 or {}).get("name") or "житель") if d0 else "Такого жителя нет"
        if op in ("hostile", "hungerscale", "permadeath"):
            # Правила жителей на весь сервер (обзор панели № 7): мод хранит их в сохранении и в bots.json; без мода —
            # claudebots/panel-rules.json, панель отдаст их моду при запуске (_rules_apply).
            if op == "hungerscale":
                # 25.10: «настройка траты еды именно для НПС» — множитель на всех жителей сразу (у игроков свой, мировой)
                try:
                    v = float(str(a.get("value")).replace(",", "."))
                except (TypeError, ValueError):
                    return "Множитель — число от 0,05 до 2"
                if not 0.05 <= v <= 2:
                    return "Множитель — число от 0,05 до 2"
                key, val = "hungerScale", round(v, 2)
            elif op == "hostile":
                # 21.11: «враждебные мобы нападают на жителей сами» — да/нет на весь мир, меняется на ходу
                key, val = "hostileToBots", a.get("on") in (True, 1, "1", "true")
            else:
                # 21.11: смерть жителя окончательна (мод Permadeath.cs)
                key, val = "permadeath", bool(a.get("on"))
            if not self.npc_mod or self.status() == "stopped":
                try:
                    self._rules_pend(key, val)
                except OSError as ex:
                    return "Не записалось: %s" % ex
                if key not in self._rules_pending():
                    return {"ok": True, "info": "Сервер выключен: так и было в мире — отложенное правило снято"}
                return {"ok": True, "info": "Сервер выключен: правило применится при его запуске"}
            ev = self._bot_order({"do": key, "value": val})
            if ev is None or ev.get("state") != "ok":
                return self._bot_error(ev)
            self._rules_drop(key)          # велено при работающем — отложенное прежнее больше не нужно
            if op == "permadeath":
                return {"ok": True, "info": "Пермасмерть включена: погибший житель больше не возродится" if val
                        else "Пермасмерть выключена: жители снова возрождаются после смерти (уже погибшие — только кнопкой «Оживить»)"}
            return None
        if op == "wary":
            # 26.11: жители «настороже» (wary.py, мод Wary.cs: claudebots/wary.json) — сдержанны с чужими, гонят обидчиков;
            # файл — и при выключенном сервере (мод читает его при запуске и раз в 15 с)
            on = bool(a.get("on"))
            try:
                self._cb_import("wary").set_flag(str(self.data), on)
            except OSError as ex:
                return "Не записалось: %s" % ex
            return {"ok": True, "info": "Жители настороже: с чужими сдержанны, просьбы игроков взвешивают, воров и драчунов гонят"
                    " (мод подхватит за 15 с, агенты — со следующего хода)" if on
                    else "Жители снова открытые, как прежде (мод — за 15 с, агенты — со следующего хода)"}
        if not self.npc_mod:
            return ("Сервер выключен: это делается при работающем сервере (без него можно переселять и удалять жителей)"
                    if self.status() == "stopped" else "На сервере не отвечает мод claudebot")
        if op == "revive":
            d0 = self._bot_entry(a.get("bot"))
            if not d0:
                return "Такого жителя нет"
            ev = self._bot_order({"do": "revive", "bot": str(d0["id"])})
            if ev is None or ev.get("state") != "ok":
                return self._bot_error(ev)
            return {"ok": True, "info": f"«{d0.get('name') or 'житель'}» оживлён(а): встанет там, где возрождается игрок"
                    " (точка возрождения жителя или деревни); запись о смерти сохранена"}
        bot = a.get("bot", 1)
        d = self._bot_entry(bot)
        name = (d or {}).get("name") or "житель"
        if op in ("create", "set"):
            order = {"do": op}
            if op == "set":
                order["bot"] = str(bot)
            for k in ("name", "female", "persona", "brain", "model", "look", "wander", "zone", "color", "hunger"):
                if k in a:
                    order[k] = a[k]
            if op == "create" and not str(a.get("name") or "").strip():
                return "Не указано имя"
            if op == "create" and "hunger" not in a and (a.get("character") or {}).get("traits"):
                # the body of a rolled character (traits.py body: an «обжора» gets hungry sooner) — the only bodily
                # trait the mod itself knows; the rest the mind and the soul carry (20.10)
                try:
                    h = self._cb_import("traits").body(a["character"]["traits"]).get("hunger")
                    if h and abs(h - 1.0) > 1e-6:
                        order["hunger"] = h
                except Exception:      # noqa: BLE001 — a resident without its appetite rather than none at all
                    pass
            nm = str(a.get("name") or "").strip()
            if nm and "aliases" not in a:
                # A name of two words answers to each word alone as well (13.10 e71: «Нарам, следуй за мной» did nothing,
                # only «Нарам Сольвей, …» called the miner); not a word another bot is called by.
                words = [w for w in re.split(r"[\s\-]+", nm) if len(w) >= 3]
                if len(words) > 1:
                    taken = set()
                    for e in self._bot_list():
                        if str(e.get("id")) != str(bot if op == "set" else ""):
                            taken.add(str(e.get("name") or "").lower())
                            taken.update(str(x).lower() for x in e.get("aliases") or [])
                    mine = [w for w in words if w.lower() not in taken]
                    if mine:
                        order["aliases"] = ",".join(mine)
            # Где живёт: база игрока ("base") или деревня (её номер); житель деревни гуляет вокруг её центра.
            vmod, vid = None, None
            if "place" in a or "calling" in a:
                try:
                    vmod = self._village_module()
                except Exception as e:
                    return f"Доска деревни недоступна: {e}"
            if "place" in a and a["place"] not in (None, "", "base"):
                try:
                    vid = int(a["place"])
                except (TypeError, ValueError):
                    return "Не указано, где живёт житель"
                if "zone" not in order:
                    zone = vmod.stroll_zone(vmod.load(str(self.data)), vid)
                    if zone:
                        order["zone"] = zone
            ev = self._bot_order(order)
            if ev is None or ev.get("state") != "ok":
                return self._bot_error(ev)
            if vmod is not None:
                bid = int(ev.get("bot") or 0) if op == "create" else int(bot)
                bname = str(a.get("name") or name).strip()
                err = vmod.join(str(self.data), bid, bname, vid, by="админ") if "place" in a else None
                if not err and "calling" in a:
                    # «Кем себя считает» — words of the resident's roleplay (no roles since 28.11: it limits nothing)
                    err = vmod.set_calling(str(self.data), bid, bname, a.get("calling") or "", "админ")
                self._vil = None
                if err:
                    return "Житель сохранён, но доска деревни: " + err
            if op == "create":
                if isinstance(a.get("character"), dict) and ev.get("bot"):
                    # the character rolled in the creation window: traits (dark ones too), past and aptitudes go to
                    # claudebots/N/traits.json — the soul's «Я» reads them (traits.soul_text)
                    try:
                        tm = self._cb_import("traits")
                        tm.save(str(self.data), int(ev["bot"]),
                                tm.from_roll(a["character"], name=str(a.get("name") or "").strip(),
                                             female=bool(a.get("female"))))
                    except Exception:      # noqa: BLE001
                        pass
                if a.get("traits") and ev.get("bot"):
                    # the traits rolled in the creation window (persona_gen) become the character's real ones
                    try:
                        self._cb_import("mind")._send(str(self.data), int(ev["bot"]),
                                                      {"op": "trait", "add": [str(t) for t in a["traits"]], "src": "admin"})
                    except Exception:      # noqa: BLE001
                        pass
                return {"ok": True, "bot": ev.get("bot"), "info": f"Житель «{a['name'].strip()}» создан. Щёлкните по карте, где ему появиться."}
            note = self._life_follow(bot, a)
            if "zone" in a and len(a) <= 3:
                return {"ok": True, "info": "Зона прогулок убрана" if a["zone"] in (None, "", "none") else "Зона прогулок задана"}
            return {"ok": True, "info": "Сохранено" + note}
        if d is None:
            return "Такого жителя нет"
        if op == "delete":
            if self.status() == "stopped":
                return self._delete_offline(bot, name)
            ev = self._bot_order({"do": "remove", "bot": str(bot)})
            if ev is None or ev.get("state") != "ok":
                return self._bot_error(ev)
            msg = ev.get("msg") or ""
            if "leave its things" in msg:       # убран из мира с вещами: вернётся на последнее место и оставит их там
                return {"ok": True, "info": f"«{name}» удалён: его вещи останутся там, где он был в последний раз"}
            return {"ok": True, "info": f"«{name}» удалён" + (": его вещи остались на земле" if "gone" in msg else ", как только загрузится его участок")}
        if op == "place":
            try:
                x, z = int(a["x"]), int(a["z"])
            except (KeyError, TypeError, ValueError):
                return "Не указано место"
            order = {"do": "place", "x": x, "z": z}
        elif op == "stop":
            order = {"do": "stop"}
        elif op == "remove":
            order = {"do": "despawn"}
        else:
            return "Неизвестное действие"
        ev = self._bot_order(order, bot)
        if ev is None:
            return "Житель не ответил: мод не работает или сервер занят"
        if ev.get("state") != "ok":
            return "Не получилось: " + (ev.get("msg") or "без объяснений")
        if op == "place":
            sp = self.spawn
            moved = (ev.get("msg") or "").startswith("moved")
            return {"ok": True, "info": f"«{name}» " + ("перенесён" if moved else "появился") + f": X {x - sp[0]} · Z {z - sp[1]}"}
        if op == "stop":
            return {"ok": True, "info": f"«{name}» остановлен"}
        kept = "stay with it" in (ev.get("msg") or "")     # ClaudeBot с 09.10: вещи уходят из мира вместе с ботом
        note = self._life_follow(bot, {"remove": True})
        return {"ok": True, "info": f"«{name}» убран из мира, " + ("его вещи остались при нём" if kept else "его вещи остались на земле") + note}

    def _life_follow(self, bot, a):
        """Админ сам поменял бота, чьё место живёт («Деревня живёт»): Life следует за ним, а не спорит. Мозг не «агент» или
        бот убран из мира — «оставлен вручную»: Life его не трогает до следующего включения места; модель и прогулки —
        как выбрал админ. Возвращает приписку к ответу («» — ничего не поменялось)."""
        life = self.life_obj()
        if life is None:
            return ""
        try:
            cfg = life.config()
            rec = (cfg or {}).get("bots", {}).get(str(bot))
            # Only while its place lives: an off place's Life itself set brain none and wander off, and the dialog sends
            # them back as they are (a rename then must not take the bot out).
            if not cfg or not rec or not rec.get("on") or (cfg.get("places") or {}).get(rec.get("place")) is not True:
                return ""
            fields = {}
            if a.get("remove"):
                life.mark_hand(bot, "убран из мира кнопкой")
                return " · «Деревня живёт» не вернёт его до следующего включения деревни"
            if "brain" in a and a["brain"] != "agent":
                life.mark_hand(bot, "мозг выбран вручную")
                return " · «Деревня живёт» не тронет его до следующего включения деревни: мозг выбран вручную"
            if "brain" in a and str(a.get("model") or "").lower() in ("haiku", "sonnet", "opus"):
                fields["model"] = str(a["model"]).lower()
            if isinstance(a.get("wander"), bool):
                fields["wander"] = a["wander"]
            if fields and any(rec.get(k) != v for k, v in fields.items()):
                life.set(bot=bot, **fields)
                self._life_cache = None
        except Exception as ex:      # noqa: BLE001
            self._push(f"— «Деревня живёт»: {ex} —", "panel")
        return ""
