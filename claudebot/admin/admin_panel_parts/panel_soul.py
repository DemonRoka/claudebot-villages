"""Part of admin_panel.py (stage Д4, 28.11): soul, agents, elder chat, community, the action dispatcher.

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


class _PanelSoul:
    """Methods of Panel (stage Д4): soul, agents, elder chat, community, the action dispatcher. A mixin: Panel (admin_panel.py) inherits it; no state of its own."""

    # ---------- душа жителя и община (admin/soulview.py, docs/soul.md): только чтение, пока не нажата кнопка ----------
    # «НПС → Боты → Душа»: /api/soul?bot=N[&q=…]; кнопки — POST soul {op: switch|occstop|forget}.
    # «НПС → Поселения → Община»: /api/community?place=N; кнопки — POST community {op: rmplayer|closeask}.
    def soul_view(self, bot, q=""):
        try:
            import soulview
            return soulview.soul_view(str(self.data), bot, q)
        except Exception as ex:      # noqa: BLE001
            return {"ok": False, "error": f"{type(ex).__name__}: {ex}"}

    # «НПС → Боты → Умения и древо» (admin/lifeview.py): дерево выживания и деревца умений — только чтение
    # (не life_view: так зовётся слой «Жизнь» деревни, в /api/state)
    def lifetree_view(self, bot):
        try:
            import lifeview
            return lifeview.life_view(str(self.data), bot)
        except Exception as ex:      # noqa: BLE001
            return {"ok": False, "error": f"{type(ex).__name__}: {ex}"}

    def soul_action(self, a):
        import soulview
        res = soulview.soul_action(str(self.data), a, send=lambda order: self._bot_send(order, int(a.get("bot"))))
        if isinstance(res, dict) and a.get("op") == "switch":
            self._push(f"— админ {'включил' if a.get('on') else 'выключил'} душу бота {a.get('bot')} —", "panel")
        return res

    def community_view(self, place):
        try:
            import soulview
            return soulview.community_view(str(self.data), place)
        except Exception as ex:      # noqa: BLE001
            return {"ok": False, "error": f"{type(ex).__name__}: {ex}"}

    # «НПС → Поселения → Община → Ступень деревни»: /api/ladder?place=N — последний счёт ladder.py из claudebots/ladder/<vid>.json,
    # только чтение (счёт не обновляется, ничего не пишется).
    def ladder_view(self, place):
        try:
            lad = self._cb_import("ladder")
            try:
                vid = int(place)
            except (TypeError, ValueError):
                vid = None
            rec = lad.read(str(self.data), vid)
            if not rec:
                return {"empty": True, "why": "ступень ещё не посчитана: жители деревни не в мире или служба не работала"}
            L = lad.load()
            idx = int(rec["index"]) if rec.get("index") is not None else -1
            nxt = (rec.get("next") or {}).get("id")
            by = {}
            for r in list(rec.get("gaps") or []) + list(rec.get("signs") or []) + list(rec.get("season_wait") or []):
                if r.get("id") in {x["id"] for x in by.get(r.get("step"), [])}:
                    continue
                by.setdefault(r.get("step"), []).append(
                    {"text": r.get("text") or "", "why": r.get("why") or "", "met": r.get("met"), "wait": r.get("wait"),
                     "can": not r.get("how"), "id": r.get("id")})
            steps = []
            for st in L["steps"]:
                signs = [{k: v for k, v in s.items() if k != "id"} for s in by.get(st["id"], [])]
                steps.append({"id": st["id"], "name": st.get("name") or st["id"], "reached": st["index"] <= idx,
                              "next": st["id"] == nxt, "signs": signs})
            t = float(rec.get("t") or 0)
            return {"step": rec.get("step"), "name": rec.get("name") or "", "index": idx + 1 if idx >= 0 else 0,
                    "of": rec.get("of") or len(steps), "line": rec.get("line") or "", "steps": steps, "t": t,
                    "age": max(0, int(time.time() - t))}
        except Exception as ex:      # noqa: BLE001
            return {"error": f"{type(ex).__name__}: {ex}"}

    # «НПС → Поселения → Архитектор» (admin/archview.py, docs/village-architect.md): заявки архитектору деревни, разметка,
    # чертёж сверху и с фасада; кнопки — POST architect {op: request|model|cancel|redo}.
    def architect_view(self, place, plan=None):
        try:
            import archview
            return archview.view(str(self.data), place, plan)
        except Exception as ex:      # noqa: BLE001
            return {"ok": False, "error": f"{type(ex).__name__}: {ex}"}

    def architect_action(self, a):
        try:
            import archview
            return archview.action(str(self.data), a)
        except Exception as ex:      # noqa: BLE001
            return {"ok": False, "error": f"{type(ex).__name__}: {ex}"}

    @staticmethod
    def _tail_rows(path, nbytes=300_000):
        """The last rows of a .jsonl (what fits in nbytes), oldest first; no file — nothing."""
        return jsonio.tail(path, size=nbytes, kind=dict)

    def agents_view(self, place):
        try:
            vil = self._village_module()
            try:
                vid = int(place)
            except (TypeError, ValueError):
                return {"vid": None, "agents": []}
            d = str(self.data)
            v = vil.village_of(vil.load(d), vid)
            if v is None:
                return {"vid": None, "agents": []}
            flags = vil.agents(d, vid)
            now = time.time()
            out = []
            for key, title, what in self.AGENT_INFO:
                row = {"key": key, "title": title, "what": what, "on": bool(flags.get(key)), "global": None, "model": None,
                       "models": [], "last": None, "spentDay": None, "scope": "village", "note": ""}
                try:
                    getattr(self, "_agent_row_" + key)(row, d, vid, now)
                except Exception as ex:      # noqa: BLE001 — one agent without data does not hide the others
                    row["note"] = "нет данных: %s" % (str(ex) or type(ex).__name__)
                out.append(row)
            return {"vid": vid, "name": v.get("name"), "agents": out}
        except Exception as ex:      # noqa: BLE001
            return {"ok": False, "error": f"{type(ex).__name__}: {ex}", "agents": []}

    def _agent_row_overseer(self, row, d, vid, now):
        ov = self._cb_import("overseer").Overseer(d)
        cfg = ov.config()
        row.update(scope="server", model=cfg.get("model"), **{"global": {"on": bool(cfg.get("on"))}})
        es = [e for e in ov.entries() if isinstance(e, dict)]
        if es:
            row["last"] = {"t": es[-1].get("t"), "text": str(es[-1].get("summary") or es[-1].get("kind") or "")}
        row["spentDay"] = round(sum(float(e.get("cost") or 0) for e in es if now - float(e.get("t") or 0) < 86400), 4)

    def _agent_row_engineer(self, row, d, vid, now):
        eng = self._cb_import("engineer").Engineer(d)
        row.update(scope="server", **{"global": {"on": bool(eng.config().get("on"))}})
        runs = eng._runs(60)
        if runs:
            r = runs[-1]
            row["last"] = {"t": r.get("end") or r.get("start"), "text": str(r.get("title") or r.get("item") or "")}
        row["spentDay"] = round(sum(float(r.get("cost") or 0) for r in runs
                                    if now - float(r.get("end") or r.get("start") or 0) < 86400), 4)

    def _agent_row_architect(self, row, d, vid, now):
        va = self._cb_import("village_architect")
        row.update(model=va.config(d, vid).get("model"), models=list(va.MODELS))
        calls = [r for r in self._tail_rows(os.path.join(va.root(d), "log.jsonl")) if str(r.get("vid")) == va.vkey(vid)]
        row["spentDay"] = round(sum(float(r.get("cost") or 0) for r in calls if now - float(r.get("t") or 0) < 86400), 4)
        reqs = va.requests(d, vid)
        if reqs:                                    # newest first
            r = reqs[0]
            row["last"] = {"t": r.get("tUpd") or r.get("t"), "text": "%s: %s" % (r.get("state"), r.get("text"))}

    def _agent_row_elder(self, row, d, vid, now):
        try:
            ve = self._cb_import("village_elder")
            st = ve.status(d, vid) or {}
        except Exception:      # noqa: BLE001 — the module is written apart; the block renders without it
            row["note"] = "нет данных: староста ещё не подключён"
            return
        row.update(model=st.get("model"), models=list(getattr(ve, "MODELS", None) or ("sonnet", "opus")),
                   spentDay=st.get("spentDay"))
        if st.get("lastRun"):
            row["last"] = {"t": st.get("lastRun"), "text": str(st.get("summary") or "")}
        names = self._resident_names(d)
        tasks = []
        for t in st.get("tasks") or []:
            if not isinstance(t, dict):
                continue
            who = t.get("who")
            who = [] if who in (None, "") else who if isinstance(who, (list, tuple)) else [who]
            # 22.11.2026: the elder's file holds ids; the admin reads names
            tasks.append(dict(t, whoNames=[names.get(str(w), str(w)) for w in who] or ["кто свободен"]))
        blocked = [{k: str(b.get(k) or "") for k in ("lever", "cause", "needs")}
                   for b in st.get("blocked") or [] if isinstance(b, dict)]
        row["elder"] = {"tasks": tasks, "postponed": st.get("postponed") or {}, "blocked": blocked,
                        "closed": [c for c in st.get("closed") or [] if isinstance(c, dict)],
                        "lastError": st.get("lastError") or "", "budgetDayUsd": st.get("budgetDayUsd"),
                        "lastDay": st.get("lastDay")}

    def _resident_names(self, d):
        """id -> name of the residents the panel knows (bots list and the village board)."""
        out = {}
        try:
            for m in (self._village_module().load(d).get("members") or {}).items():
                if isinstance(m[1], dict) and m[1].get("name"):
                    out[str(m[0])] = str(m[1]["name"])
        except Exception:      # noqa: BLE001 — names are a convenience
            pass
        for b in jsonio.read(Path(d) / "claudebots" / "bots.json", {}, kind=dict).get("bots") or []:
            if isinstance(b, dict) and b.get("name") and b.get("id") is not None:
                out[str(b["id"])] = str(b["name"])
        return out

    def agents_action(self, a):
        place, op = a.get("place"), a.get("op")
        try:
            vid = int(place)
        except (TypeError, ValueError):
            return "Системные агенты есть только у деревни (не у базы игрока)"
        vil = self._village_module()
        d = str(self.data)
        v = vil.village_of(vil.load(d), vid)
        if v is None:
            return "Нет такой деревни"
        titles = {k: t for k, t, _ in self.AGENT_INFO}
        agent = a.get("agent")
        if op in ("set", "model") and agent not in titles:
            return "Нет такого системного агента: %s" % agent
        if op == "set":
            on = bool(a.get("on"))
            res = vil.set_agent(d, vid, agent, on, by="админ")
            if str(res).startswith("нет "):
                return str(res)
            self._vil = None                      # the board is read again: «Поселения» shows it at once
            return {"ok": True, "info": "%s деревни «%s»: %s" % (titles[agent], v.get("name"), "включён" if on else "выключен")}
        if op == "model":
            model = str(a.get("model") or "")
            try:
                if agent == "architect":
                    self._cb_import("village_architect").set_model(d, vid, model)
                elif agent == "elder":
                    res = self._cb_import("village_elder").set_model(d, vid, model)
                    if isinstance(res, str) and res.startswith(("нельзя", "нет ")):
                        return res
                else:
                    return "Модель этого агента меняется не здесь"
            except ImportError:
                return "Староста ещё не подключён"
            except ValueError as ex:
                return str(ex) or "Такой модели нет"
            return {"ok": True, "info": "%s деревни «%s»: модель %s" % (titles[agent], v.get("name"), model)}
        if op in ("budget", "run", "texts"):
            try:
                ve = self._cb_import("village_elder")
            except ImportError:
                return "Староста ещё не подключён"
            if op == "budget":
                try:
                    usd = float(str(a.get("usd")).replace(",", "."))
                except (TypeError, ValueError):
                    return "Потолок за сутки — число в долларах"
                if not math.isfinite(usd) or not 0 <= usd <= 20:
                    return "Потолок за сутки — число долларов от 0 до 20"
                res = ve.set_budget(d, vid, usd)
                if isinstance(res, str) and res.startswith(("нельзя", "нет ")):
                    return res
                return {"ok": True, "info": "Староста деревни «%s»: не больше $%.2f в сутки" % (v.get("name"), usd)}
            if op == "run":
                if not vil.agent_on(d, vid, "elder"):
                    return "Староста этой деревни выключен — сначала включите его"
                res = ve.run_now(d, vid)
                if isinstance(res, str) and res.startswith(("нельзя", "нет ", "ошибка")):
                    return res[0].upper() + res[1:]
                return {"ok": True, "info": str(res) if isinstance(res, str) and res else
                        "Староста разбирает деревню «%s»: сводка появится здесь через минуту-две" % v.get("name")}
            texts = ve.last_run_texts(d, vid) or {}
            return {"ok": True, "texts": {k: str(texts.get(k) or "") for k in ("digest", "answer", "applied")}}
        return "op: set | model | budget | run | texts"

    def _elder_vid(self, place):
        """Village id when the place is a village of this board, else None (the base has no elder)."""
        try:
            vid = int(place)
        except (TypeError, ValueError):
            return None
        vil = self._village_module()
        return vid if vil.village_of(vil.load(str(self.data)), vid) is not None else None

    def elder_chat_view(self, place, since=0):
        empty = {"messages": [], "busy": False, "vision": None, "on": False}
        try:
            vid = self._elder_vid(place)
            if vid is None:
                return empty
            ve = self._cb_import("village_elder")
            res = ve.chat_list(str(self.data), vid, int(since or 0))
            return res if isinstance(res, dict) else dict(empty, note=self.ELDER_CHAT_NO)
        except Exception:      # noqa: BLE001 — the module is written apart: the pane renders without it
            return dict(empty, note=self.ELDER_CHAT_NO)

    def elder_chat_png(self, place, image_id):
        """Bytes of a picture of the village's talk, or None; the id is checked here before the module sees it."""
        if not isinstance(image_id, str) or not re.fullmatch(r"[0-9a-f]{8,32}", image_id):
            return None
        try:
            vid = self._elder_vid(place)
            if vid is None:
                return None
            path = self._cb_import("village_elder").chat_image(str(self.data), vid, image_id)
            return Path(path).read_bytes() if path else None
        except Exception:      # noqa: BLE001
            return None

    def elder_chat_action(self, a):
        import base64
        import binascii
        op = a.get("op")
        vid = self._elder_vid(a.get("place"))
        if vid is None:
            return "Разговор со старостой есть только у деревни (не у базы игрока)"
        if op not in ("say", "vision-clear", "cancel"):
            return "op: say | vision-clear | cancel"
        try:
            ve = self._cb_import("village_elder")
        except ImportError:
            return self.ELDER_CHAT_NO
        d = str(self.data)
        if op == "cancel":
            if not hasattr(ve, "chat_cancel"):
                return self.ELDER_CHAT_NO
            try:
                ve.chat_cancel(d, vid)
            except ValueError as ex:
                return str(ex) or "Отменять нечего"
            return {"ok": True, "info": "Сообщение отменено: можно писать снова"}
        if op == "vision-clear":
            ve.clear_vision(d, vid)
            return {"ok": True, "info": "Замысел деревни убран"}
        text = a.get("text")
        text = text if isinstance(text, str) else ""
        raw = a.get("images")
        raw = raw if isinstance(raw, list) else []
        if len(text) > self.ELDER_TEXT_MAX:
            return "Слишком длинное сообщение: не больше %d знаков" % self.ELDER_TEXT_MAX
        if len(raw) > self.ELDER_IMG_COUNT:
            return "К одному сообщению — не больше %d картинок" % self.ELDER_IMG_COUNT
        if not text.strip() and not raw:
            return "Напишите слово или приложите картинку"
        images = []
        for b64 in raw:
            if not isinstance(b64, str):
                return "Картинка не дошла: её не удалось прочитать"
            b64 = b64.split(",", 1)[1] if b64.startswith("data:") else b64
            if len(b64) > self.ELDER_IMG_MAX * 4 // 3 + 16:         # do not decode what is surely too big
                return "Картинка больше 5 МБ: уменьшите её"
            try:
                blob = base64.b64decode(b64, validate=True)
            except (binascii.Error, ValueError):
                return "Картинка не дошла: её не удалось прочитать"
            if len(blob) > self.ELDER_IMG_MAX:
                return "Картинка больше 5 МБ: уменьшите её"
            images.append(blob)
        try:
            res = ve.chat_say(d, vid, text, images=images)
        except ValueError as ex:
            return str(ex) or "Староста сейчас не может ответить"
        return {"ok": True, "info": "Староста получил сообщение", "id": (res or {}).get("id") if isinstance(res, dict) else None}

    def community_action(self, a):
        import soulview
        res = soulview.community_action(str(self.data), a)
        self._vil = None                    # доска деревни перечитается: в «Поселениях» сразу видно
        return res

    # ---------- новый житель: случайные черты, предыстория, внешность; «ещё раз» до утверждения ----------
    def bot_roll(self, a):
        try:
            gen = self._cb_import("persona_gen")
            return {"ok": True, "info": "", "roll": gen.roll(female=a.get("female"), keep=a.get("keep") or {})}
        except Exception as ex:      # noqa: BLE001
            return f"Не вышло: {type(ex).__name__}: {ex}"

    def action(self, name, a):
        if name == "start":
            return self.start()
        if name == "play":
            return self.play()
        if name == "genplanscan":
            return self.genplan_scan(a)
        if name == "npc":
            return self.npc_order(a)
        if name == "village":
            return self.village_action(a)
        if name == "mechanical-orders":
            return self.mechanical_action(a)
        if name == "zones":
            return self.zones_action(a)
        if name == "stop":
            return self.schedule("stop", int(a.get("delay", 0)))
        if name == "restart":
            return self.schedule("restart", int(a.get("delay", 0)))
        if name == "cancel":
            return self.cancel()
        if name == "kill":
            return self.kill()
        if name == "cmd":
            cmd = a.get("text", "").strip()
            return self.send(cmd if cmd.startswith("/") else "/" + cmd) if cmd else "Пустая команда"
        if name == "rebuild":
            return self.rebuild(a)
        if name == "chatsay":
            return self.chat_say(a)
        if name == "calpoint":
            return self.cal_point(a)
        if name == "tpplayer":
            return self.tp_player(a)
        if name == "deathtp":
            return self.death_tp(a)
        if name == "routineedit":
            return self.routine_edit(a)
        if name == "botroll":
            return self.bot_roll(a)
        if name == "soul":
            return self.soul_action(a)
        if name == "community":
            return self.community_action(a)
        if name == "architect":
            return self.architect_action(a)
        if name == "village-agents":                # «Община → Системные агенты деревни» (22.11.2026)
            return self.agents_action(a)
        if name == "elder-chat":                    # «Поселения → Староста» (22.11.2026)
            return self.elder_chat_action(a)
        if name in ("kick", "ban"):
            who = a.get("name", "").strip()
            reason = a.get("reason", "").strip()
            return self.send(f"/{name} {who} {reason}".strip()) if who else "Не указан игрок"
        if name == "save":
            return self.send("/autosavenow")
        if name == "move":
            return self.move(a)
        if name == "settings":
            return self.set_settings(a)
        if name == "tlname":
            err = self.tl.rename(a.get("kind"), a.get("tl"), a.get("name"))
            return err or dict(ok=True, info="Название сохранено")
        if name == "tlrefresh":
            return self.tl_refresh()
        if name == "backup":
            return self.backup()
        if name == "autorestart":
            self.auto_restart = bool(a.get("on"))
            self.prefs = save_panel_settings(self.data, autoRestart=self.auto_restart)
            return {"ok": True, "info": "Упавший сервер панель запустит снова" if self.auto_restart
                    else "Упавший сервер панель не перезапускает"}
        if name == "startonlaunch":
            on = bool(a.get("on"))
            self.prefs = save_panel_settings(self.data, startServerOnLaunch=on)
            return {"ok": True, "info": "Сервер будет запускаться вместе с панелью, если он выключен" if on
                    else "Сервер запускается только кнопкой «▶ Запустить»"}
        if name == "life":
            return self.life_action(a)
        if name == "need":
            return self.need_action(a)
        if name == "budget":
            return self.set_budget(a)
        if name == "liveliness-mark":
            return self.liveliness_mark(a)
        if name == "overseer":
            return self.overseer_action(a)
        if name == "overseer-resolve":
            return self.overseer_resolve(a)
        if name == "overseer-look":
            return self.overseer_look()
        if name == "engineer":
            return self.engineer_action(a)
        if name == "dismiss":
            self.notice = ""
            return None
        if name == "open":
            sub = {"data": "", "logs": "Logs", "backups": "Backups"}.get(a.get("what"), "")
            os.startfile(self.data / sub)
            return None
        return f"Неизвестное действие {name}"
