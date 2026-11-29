"""Part of admin_panel.py (stage Д4, 28.11): villages, zones, mechanical work.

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


class _PanelVillage:
    """Methods of Panel (stage Д4): villages, zones, mechanical work. A mixin: Panel (admin_panel.py) inherits it; no state of its own."""

    # ---------- деревня ботов: роли, нужды, участки (claudebot/village.py, claudebots/village.json) ----------

    def _village_module(self):
        import importlib
        import sys
        folder = str(CODE)
        if folder not in sys.path:
            sys.path.insert(0, folder)
        return importlib.import_module("village")

    def _brains_cfg_path(self):
        return self.data / "claudebots" / "brains-config.json"

    def _brains_cfg_update(self, values):
        """claudebots/brains-config.json: эти ключи — новые значения, остальные как были (агенты перечитывают его раз в 10 с)."""
        path = self._brains_cfg_path()
        cfg = jsonio.read(path, {}, kind=dict)
        cfg.update(values)
        jsonio.write(path, cfg)
        return cfg

    def _mechanical_module(self):
        import importlib
        import sys
        folder = str(CODE)
        if folder not in sys.path:
            sys.path.insert(0, folder)
        return importlib.import_module("mechanical_orders")

    def mechanical_view(self, query=""):
        try:
            m = self._mechanical_module()
            board = self._village_module().load(str(self.data))
            members = board.get("members") or {}
            workers = [dict(id=b["id"], name=b["name"], place=members.get(str(b["id"]), {}).get("village"))
                       for b in m.entries(str(self.data)) if not b.get("removing")]
            import mechanical_queue
            current = m.orders(str(self.data))
            represented = {o.get('queueId') for o in current}
            queued = [o for o in mechanical_queue.cards(str(self.data)) if o['id'] not in represented]
            return dict(ok=True, workers=workers, recipients=m.recipients(str(self.data), self._server_players()),
                        orders=current + queued, **m.products(str(self.data), query))
        except Exception as exc:
            return dict(ok=False, error=str(exc))

    def zones_view(self):
        self._mechanical_module()
        import zones
        return dict(ok=True, zones=zones.view(str(self.data)), kinds={k:v[0] for k,v in zones.KINDS.items()})

    def zones_action(self, a):
        self._mechanical_module()
        import zones
        import workplans
        try:
            data=str(self.data); zid=a.get('id'); action=a.get('action')
            if action=='detail':
                zones.request(data,zid)
                import zoneeditor, zonefarm
                z=zones.get(data,zid)
                return dict(ok=True,zone=z,editor=zoneeditor.choices(data,zid),farmState=zonefarm.summary(data,z))
            if action=='farm-settings':
                import zonefarm
                zonefarm.edit(data,zid,a.get('rules'),a.get('config'),a.get('revision'))
            elif action=='settings': zones.settings(data,zid,a.get('instructions',''),a.get('bot'),a.get('revision'))
            elif action=='edit-procedure': zones.edit_procedure(data,zid,a.get('procedure'),a.get('name'),a.get('prompt',''),a.get('steps'),a.get('bot'),a.get('revision'))
            elif action=='reshape':
                import zonegeometry
                zonegeometry.reshape(data,zid,a.get('boxes'),a.get('revision'))
                zones.request(data,zid,force=True)
            elif action=='define':
                zones.define(data,zid,a.get('name'),a.get('kind'),a.get('boxes'),a.get('place'),a.get('parent'))
                zones.request(data,zid)
            elif action=='scan': zones.request(data,zid)
            elif action=='status': zones.status(data,zid,a.get('status'))
            elif action=='rename': zones.rename(data,zid,a.get('name'))
            elif action=='remove': zones.remove(data,zid)
            elif action=='save': zones.save_procedure(data,zid,str(a.get('name','')),workplans.read(data,int(a['bot'])))
            elif action=='run': zones.run(data,zid,a['procedure'],int(a['bot']) if a.get('bot') is not None else None)
            elif action in ('stop','resume','cancel'): zones.control(data,zid,action)
            else: raise ValueError('Неизвестное действие зоны.')
            return self.zones_view()
        except (ValueError, TypeError, KeyError) as exc:
            return dict(ok=False,error=str(exc))

    def mechanical_preview(self, args):
        try:
            self._mechanical_module()
            import mechanical_preview
            if args.get('order'):
                import mechanical_queue
                import workplans
                bot = int(args.get('bot') or 0)
                current = workplans.read(str(self.data), bot)
                queue_id = current.get('queueId') if current.get('id') == args['order'] else args['order']
                queued = next((r for r in mechanical_queue.read(str(self.data))['items']
                               if r['bot'] == bot and r['id'] == queue_id), None)
                spec = current if current.get('id') == args['order'] else (queued or {}).get('spec')
                if not spec:
                    raise ValueError('Заказ больше не найден.')
                heat, meta = spec.get('heat') or {}, spec.get('mechanical') or {}
                request = dict(bot=bot, item=spec['goal']['item'], n=max(1,spec['goal']['n']),
                               heat=heat.get('mode'), cycles=heat.get('cycles', 1), recipient=(meta.get('recipient') or {}).get('key'))
                result = mechanical_preview.preview(str(self.data), request, self._server_players())
                result['estimate'] = (queued or {}).get('estimate')
                return result
            return mechanical_preview.preview(str(self.data), args, self._server_players())
        except Exception as exc:
            return dict(ok=False, error=str(exc))

    def mechanical_action(self, args):
        m = self._mechanical_module()
        if args.get('op') in ('enqueue', 'dequeue'):
            import mechanical_queue
            p = (mechanical_queue.add(str(self.data), args, self._server_players()) if args['op'] == 'enqueue'
                 else mechanical_queue.cancel(str(self.data), args['id']))
            return dict(ok=True, id=p['id'], info='Очередь обновлена.')
        if args.get("op") == "create":
            p = m.create(str(self.data), args, self._server_players())
            return dict(ok=True, id=p["id"], info="Заказ принят. Его выполнит код, агенты не требуются.")
        p = m.control(str(self.data), args)
        return dict(ok=True, id=p["id"])

    def village_view(self):
        """Доска деревни для страницы: роли, жители, открытые нужды, участки, журнал, когда будить агентов."""
        try:
            v = self._village_module()
        except Exception:
            return None
        stamps = []
        for p in (self.data / "claudebots" / "village.json", self._brains_cfg_path(),
                  self.data / "claudebots" / "buildings.json"):
            try:
                stamps.append(p.stat().st_mtime)
            except OSError:
                stamps.append(0)
        if self._vil is None or self._vil_at != stamps:
            b = v.load(str(self.data))
            cfg = {"clock": True, "idleMinutes": 20, "onlyWithPlayers": True}
            cfg.update(jsonio.read(self._brains_cfg_path(), {}, kind=dict))
            places = []                         # база игрока и деревни, у каждой своя доска
            for vid in [None] + [x["id"] for x in b["villages"]]:
                pv = v.view(b, place=vid)
                pv.pop("members", None)
                try:                            # цель деревни словами (village.py, 12.10): «…» (меряем: …)
                    pv["purposeText"] = v.purpose_text(pv.get("purpose")) if hasattr(v, "purpose_text") else ""
                except Exception:      # noqa: BLE001
                    pv["purposeText"] = ""
                pv["needs"] = [n for n in pv["needs"] if not n.get("done")]
                pv["log"] = pv["log"][-40:]
                places.append(pv)
            # Здания в рамках (мод, Buildings.cs): контуры и названия на карте «Мир → Карта» (11.10, просьба пользователя:
            # «готовый погреб и дровяник на карте совсем не отмечены»).
            bx = jsonio.read(self.data / "claudebots" / "buildings.json", {}, kind=dict).get("boxes") or []
            boxes = [{"id": x.get("id"), "name": x.get("name"), "box": x.get("box"), "kind": x.get("kind"), "owner": x.get("owner")}
                     for x in bx if isinstance(x, dict) and isinstance(x.get("box"), list) and len(x["box"]) == 6]
            self._vil = {"members": b["members"], "places": places, "cfg": cfg, "boxes": boxes,
                         "grants": b.get("elderGrants") or {}}     # кому админ дал заложить деревню (/деревня здесь)
            self._vil_at = stamps
        try:
            zone_rows = self.zones_view()['zones']
        except Exception:
            zone_rows = []
        return dict(self._vil, todo=self._todos(), zones=zone_rows)

    def _todos(self):
        """Дела, которые агенты поставили себе сами (claudebots/N/brain/todo.json, `todo add '…' for=Имя`), по ботам:
        12.10 пользователь: «где отследить текущие задания, которые неписи себе поставили». Только чтение: старше 4 ч
        не показываются (village.todo_list сам снимает их у агента в его ходе)."""
        out, now = {}, time.time()
        for f in (self.data / "claudebots").glob("*/brain/todo.json"):
            items = jsonio.read(f, [], kind=list)
            keep = [i for i in items if isinstance(i, dict) and now - float(i.get("t") or now) <= 4 * 3600]
            if keep:
                out[f.parent.parent.name] = keep
        return out

    def village_action(self, a):
        """Админ на доске деревни: «кем себя считает», староста, нужды, участки, когда будить агентов."""
        try:
            v = self._village_module()
        except Exception as e:
            return f"Доска деревни недоступна: {e}"
        data, op = str(self.data), a.get("op")
        bot = a.get("bot")
        name = next((b.get("name") for b in self.bots if str(b.get("id")) == str(bot)), None)
        place = a.get("place")              # деревня (её номер) или база игрока (None, "base")
        try:
            place = None if place in (None, "", "base") else int(place)
        except (TypeError, ValueError):
            return "Не указано место"
        err = None
        if op == "calling":                 # ролей нет (28.11): слова жителя о себе, ничего не ограничивают
            if not name:
                return "Такого жителя нет"
            err = v.set_calling(data, int(bot), name, a.get("calling") or "", "админ")
            info = "Записано" if (a.get("calling") or "").strip() else "Стёрто"
        elif op == "elder" or (op == "role" and a.get("role") in ("elder", "")):
            # староста — должность деревни, не роль (старый вызов op=role role=elder тоже понимается)
            if not name:
                return "Такого жителя нет"
            on = bool(a.get("on")) if op == "elder" else a.get("role") == "elder"
            err = v.set_elder(data, int(bot), name, on, "админ")
            info = "Староста назначен" if on else "Больше не староста"
        elif op == "join":                  # переселить бота: в деревню (place = её номер) или на базу игрока
            if not name:
                return "Такого жителя нет"
            err = v.join(data, int(bot), name, place, by="админ")
            info = "Переселён: " + ("на базу игрока" if place is None else "в деревню")
        elif op in ("newvillage", "center"):
            try:
                pos = [int(x) for x in a.get("pos")][:2]
            except (TypeError, ValueError):
                return "Не указано место"
            if len(pos) != 2:
                return "Не указано место"
            if op == "newvillage":
                purpose = " ".join(str(a.get("purpose") or "").split())[:300] or None     # зачем её основали (можно пусто)
                vid = v.new_village(data, str(a.get("name") or "").strip(), pos, purpose=purpose) if purpose \
                    else v.new_village(data, str(a.get("name") or "").strip(), pos)
                info = f"Деревня {vid} основана" + (" — цель записана" if purpose else "")
            else:
                if place is None:
                    return "У базы игрока нет центра"
                err = v.set_center(data, place, pos)
                info = "Центр деревни перенесён"
        elif op in ("elder", "unelder", "grant", "ungrant"):
            # 10.11: староста — из карточки игрока («Игроки»); заложить деревню игрок может сам: /деревня здесь
            player = str(a.get("player") or "").strip()
            if op in ("grant", "ungrant"):
                state, text = v.grant_founding(data, player, a.get("name") or "", a.get("bots") or [], on=op == "grant")
            else:
                if place is None:
                    return "Не указана деревня"
                state, text = v.set_player_elder(data, place, player, on=op == "elder")
            self._vil = None
            return {"ok": True, "info": text} if state == "ok" else text
        elif op == "rename":
            err = v.rename_village(data, place, str(a.get("name") or "")) if place is not None else "Базу не переименовать"
            info = "Переименовано"
        elif op == "purpose":               # цель деревни: зачем её основали (агенты читают её каждый ход)
            text = " ".join(str(a.get("text") or "").split())[:300]
            if place is None:
                return "У базы игрока цели нет — только у деревни"
            if not text:
                return "Напишите цель, например: проверка всех механик и рост эффективности жителей"
            err = v.set_purpose(data, place, text, by="админ")
            info = "Цель деревни записана — жители увидят её в следующий ход"
        elif op == "removevillage":
            err = v.remove_village(data, place) if place is not None else "Базу не убрать"
            info = "Деревня убрана"
        elif op == "needadd":
            what = str(a.get("what") or "").strip()
            if not what:
                return "Не написано, что нужно"
            nid = v.add_need(data, None, "админ", what, place=place)
            info = f"Нужда {nid} записана"
        elif op == "needdone":
            err = v.done_need(data, None, "админ", int(a.get("id", 0)))
            info = "Отмечено"
        elif op == "errand":                # «Свои дела» в карточке бота: админ снимает одно (12.10, просьба пользователя)
            try:
                bid = int(a.get("bot"))
            except (TypeError, ValueError):
                return "Не указан житель"
            kind, bname = str(a.get("kind") or ""), next((x.get("name") for x in self._bot_list() if x.get("id") == bid), "")
            err = None
            if kind == "todo":              # агент увидит в дневнике: «снял дело: … — снял админ»
                it = v.todo_done(data, bid, a.get("id"), why="снял админ")
                err = None if it else "Такого дела уже нет"
                info = f"Дело снято: {it['text']}" if it else ""
            elif kind == "doing":
                err = v.set_doing(data, bid, bname, "")
                v.diary_add(data, bid, "админ снял с доски «занят»")
                info = "«Занят…» снято"
            elif kind == "need":
                err = v.done_need(data, None, "админ", int(a.get("id", 0)))
                info = "Нужда снята"
            elif kind == "want":
                item = str(a.get("item") or "")
                if not item:
                    return "Не указано, какую просьбу снять"
                err = v.drop_want(data, bid, item)
                v.diary_add(data, bid, f"админ снял просьбу к соседям: {item}")
                info = f"Просьба снята: {item}"
            else:
                return "Неизвестный вид дела"
        elif op == "unplot":
            err = v.free_plot(data, None, "админ", int(a.get("id", 0)))
            info = "Участок освобождён"
        elif op == "plotarea":              # админ тянет край участка на карте (18.10): новые углы x1, z1, x2, z2
            if not hasattr(v, "set_plot_area"):
                return "Доска деревни старее панели: границы участка не меняются"
            pid = int(a.get("id", 0))
            err = v.set_plot_area(data, pid, a.get("area"))
            info = f"Границы участка {pid} сохранены"
            self._gp = None                 # генплан соберётся заново: там участок тоже нарисован
        elif op == "framebox":              # то же для рамки постройки (мод, Buildings.cs: box act=set — рамка осматривается заново)
            try:
                box = [int(x) for x in a.get("box") or []]
                bid = int(a.get("id"))
            except (TypeError, ValueError):
                return "Границы рамки — шесть чисел"
            if len(box) != 6:
                return "Границы рамки — шесть чисел"
            ev = self._bot_order({"do": "box", "act": "set", "bid": bid, "box": box}, timeout=15, cancel=True)
            if ev is None or ev.get("state") != "ok":
                return self._bot_error(ev)
            info = f"Границы рамки {bid} сохранены — постройка осмотрена заново"
            self._gp = None
        elif op == "cfg":
            cfg = {"clock": bool(a.get("clock", True)), "onlyWithPlayers": bool(a.get("onlyWithPlayers", True))}
            try:
                cfg["idleMinutes"] = max(0, min(240, int(a.get("idleMinutes", 20))))
            except (TypeError, ValueError):
                cfg["idleMinutes"] = 20
            self._brains_cfg_update(cfg)        # остальные ключи (потолок расхода, villageDay) остаются
            info = "Сохранено"
        else:
            return "Неизвестное действие"
        self._vil = None
        if err:
            return "Не получилось: " + err
        return {"ok": True, "info": info}
