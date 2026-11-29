"""Part of admin_panel.py (stage Д4, 28.11): views: prospects, veins, roads, genplan, costs, spend, overseer, engineer.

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


class _PanelViews:
    """Methods of Panel (stage Д4): views: prospects, veins, roads, genplan, costs, spend, overseer, engineer. A mixin: Panel (admin_panel.py) inherits it; no state of its own."""

    def prospects_view(self):
        """Замеры шахтёра для слоя ⛏ карты (admin/prospects.py: только читает claudebots/*/mine-ledger.json)."""
        try:
            if getattr(self, "_prospects", None) is None:
                from prospects import Prospects
                self._prospects = Prospects(self.data)
            return self._prospects.view()
        except Exception as e:      # noqa: BLE001 — слой карты не должен ронять панель
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def veins_view(self):
        """Жилы по плану для «Руды» карты (admin/veins.py: только читает claudebots/veins/*.json и vein-job.json)."""
        try:
            import veins
            return veins.view(self.data)
        except Exception as e:      # noqa: BLE001 — слой карты не должен ронять панель
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def roadplans_view(self):
        try:
            from roadplan import map_view
            return map_view(self.data)
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def _genplan(self, force=False):
        gp = getattr(self, "_gp", None)
        if gp and not force and time.time() - gp[0] < 20:
            return gp[1]
        with self._GP_LOCK:
            gp = getattr(self, "_gp", None)
            if gp and not force and time.time() - gp[0] < 20:
                return gp[1]
            mod = self._cb_import("genplan")
            plan = mod.build(str(self.data))
            try:
                mod.save(str(self.data), plan)
            except OSError:
                pass
            self._gp = (time.time(), plan)
            self._gp_chunks = {}
            return plan

    def genplan_view(self, force=False):
        try:
            return self._cb_import("genplan").summary(self._genplan(force))
        except Exception as e:      # noqa: BLE001 — вкладка не должна ронять панель
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def genplan_object(self, oid):
        try:
            mod, ter = self._cb_import("genplan"), self._cb_import("terrain")
            o = next((x for x in self._genplan()["objects"] if x["id"] == oid), None)
            if not o:
                return None
            dig, place = mod.diff(ter.World(str(self.data)), o.get("cells") or [])
            return dict(o, dig=len(dig), place=len(place))
        except Exception as e:      # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def _block_shape(self, code):
        """Как рисовать блок в 3D местности: cube — полный куб (закрывает соседей), leaves — куб листвы (сквозной),
        model — по своей модели целиком, None — не рисуется (неизвестен). По граням модели из icons.block_model."""
        shapes = self.__dict__.setdefault("_shapes", {})
        if code in shapes:
            return shapes[code]
        shape = None
        try:
            m = self.icons.block_model(code) if self.icons else None
        except Exception:      # noqa: BLE001
            m = None
        if m and m.get("q"):
            if m.get("fullCube"):
                shapes[code] = "cube"
                return "cube"
            faces, cube = set(), True
            for q in m["q"]:
                pts = [q[0:3], q[3:6], q[6:9]]
                pts.append([pts[1][j] + pts[2][j] - pts[0][j] for j in range(3)])
                plane = None
                for k in range(3):
                    vals = {round(p[k], 3) for p in pts}
                    if len(vals) == 1 and next(iter(vals)) in (0.0, 1.0):
                        plane = (k, next(iter(vals)))
                        break
                if plane is None or any({round(p[j], 3) for p in pts} != {0.0, 1.0} for j in range(3) if j != plane[0]):
                    cube = False
                    break
                faces.add(plane)
            if cube and len(faces) == 6:
                if code.startswith(("leaves", "leavesbranchy", "leavesnarrow")):
                    shape = "leaves"
                elif code.startswith(("glass", "ice", "lakeice", "packedice", "glacierice")):
                    shape = "model"
                else:
                    shape = "cube"
            else:
                shape = "model"
        shapes[code] = shape
        return shape

    def genplan_chunk(self, cx, cz, mode="now", ids=None):
        """Что рисовать в колонке чанка: now — как есть, after — с конечным видом плана, diff — как есть и что вынуть/поставить."""
        try:
            ter, mod = self._cb_import("terrain"), self._cb_import("genplan")
            col = ter.load(str(self.data), cx, cz)
            if col is None:
                return {"missing": True, "cx": cx, "cz": cz}
            plan = self._genplan()
            cache = self.__dict__.setdefault("_gp_chunks", {})
            key = (cx, cz, mode, ids, col.ts, plan["ts"])
            if key in cache:
                return cache[key]
            sel = set(ids.split(",")) if ids else None
            over = mod.cells_in(plan, cx, cz, sel) if mode in ("after", "diff") else None
            # «Разница»: вынимаемое убрано из местности (иначе красные кубы прячутся внутри листвы и стволов на трассе).
            shown = over if mode == "after" else [c for c in over if c[3] == "air"] if mode == "diff" and over else None
            out = ter.visible(col, self._block_shape, lambda dx, dz: ter.load(str(self.data), cx + dx, cz + dz), shown)
            if mode == "diff" and over:
                dig, place = mod.diff(ter.World(str(self.data)), over)
                out["dig"] = [v for c in dig for v in c]
                out["place"] = place
            if len(cache) > 300:
                cache.clear()
            cache[key] = out
            return out
        except Exception as e:      # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def genplan_scan(self, a):
        """Снять местность модом: недостающее для плана (или всё заново — force), каждую колонку на нужную глубину."""
        mod = self._cb_import("genplan")
        plan = self._genplan()
        if a.get("cols"):
            n = len(a["cols"])
            self._cb_import("terrain").ask(str(self.data), [c for c in a["cols"] if len(c) >= 2][:400], force=bool(a.get("force")))
        else:
            n = mod.scan(str(self.data), plan, a.get("place"), force=bool(a.get("force")))
        return {"ok": True, "asked": n, "message": f"Мод снимет колонок чанков: {n}" if n else "Местность уже снята"}

    def costs_view(self, full=True):
        """Расход агентов по их log.jsonl (life.costs): по ботам и всего, за час, 5 ч и сутки; потолок из brains-config.json.
        Считается не чаще раза в 10 с."""
        now = time.time()
        if self._costs_cache and now - self._costs_cache[0] < 10:
            c = self._costs_cache[1]
        else:
            try:
                c = self._cb_import("life").costs(str(self.data), self._bot_list(), now)
            except Exception as e:      # noqa: BLE001
                return {"error": f"{type(e).__name__}: {e}"}
            self._costs_cache = (now, c)
        if full:
            return dict(c, efficiency=self.efficiency_view())
        return {k: c.get(k) for k in ("hour", "five", "day", "hourWindowPct", "windowPct", "dayWeekPct", "windowUsd", "weekUsd",
                                      "budget")}

    def spend_view(self):
        """Единая страница «Расход» (28.11.2026): жители, смотритель, архитектор, староста и инженер — за час, 5 часов и сутки
        в долях лимита подписки (оценка по ценам API из отчётов Claude CLI, не списание). Деревни — отдельными строками у
        архитектора и старосты. Не чаще раза в 10 с."""
        now = time.time()
        got = getattr(self, "_spend_cache", None)
        if got and now - got[0] < 10:
            return got[1]
        d = str(self.data)
        res = self.costs_view(full=False)
        if res.get("error"):
            out = {"error": res["error"]}
            self._spend_cache = (now, out)
            return out
        win, week = float(res.get("windowUsd") or 200), float(res.get("weekUsd") or 1300)
        spans = (("hour", 3600), ("five", 5 * 3600), ("day", 86400))

        def fold(rows):          # rows: (t, usd) → {hour,five,day: {turns, usd}}
            o = {}
            for k, span in spans:
                sel = [c for t, c in rows if now - t < span]
                o[k] = {"turns": len(sel), "usd": round(sum(sel), 4)}
            return o

        def rows_of(items, tkey=("t",)):
            r = []
            for e in items:
                if not isinstance(e, dict):
                    continue
                try:
                    t = next(float(e[k]) for k in tkey if e.get(k))
                    c = float(e.get("cost") or 0)
                except (StopIteration, TypeError, ValueError):
                    continue
                if c > 0 and now - t < 86400:
                    r.append((t, c))
            return r

        try:
            names = {v.get("id"): v.get("name") for v in (self._village_module().load(d).get("villages") or []) if isinstance(v, dict)}
        except Exception:      # noqa: BLE001 — names are a convenience
            names = {}
        groups = []
        bots = [{"name": b.get("name"), "id": b.get("id"), "brain": b.get("brain"), "model": b.get("model"),
                 "hour": b["hour"], "five": b["five"], "day": b["day"], "last": b.get("last"),
                 "kinds": b.get("kinds") or [], "limited": b.get("limited") or 0}
                for b in ((self._costs_cache or (0, {}))[1].get("bots") or []) if b["day"]["turns"] or b.get("brain") == "agent"]
        groups.append({"key": "residents", "title": "Жители", "what": "агент каждого жителя: речь, дела, план дня",
                       "hour": res["hour"], "five": res["five"], "day": res["day"], "rows": bots,
                       "cap": res.get("budget") or {}, "efficiency": self.efficiency_view()})
        try:
            ov = self._cb_import("overseer").Overseer(d)
            es = [e for e in ov.entries() if isinstance(e, dict)]
            g = dict(zip(("hour", "five", "day"), fold(rows_of(es)).values()))
            cfg = ov.config()
            groups.append({"key": "overseer", "title": "Смотритель", "what": "один на сервер: осмотры и советы", **g,
                           "on": bool(cfg.get("on")), "model": cfg.get("model"), "capDay": cfg.get("budgetDayUsd"),
                           "last": (es[-1].get("t") if es else None)})
        except Exception as ex:      # noqa: BLE001
            groups.append({"key": "overseer", "title": "Смотритель", "note": "нет данных: %s" % (str(ex) or type(ex).__name__)})
        try:
            eng = self._cb_import("engineer").Engineer(d)
            runs = eng._runs(400)
            g = fold(rows_of(runs, ("end", "start")))
            groups.append({"key": "engineer", "title": "Инженер", "what": "правит код проекта по очереди смотрителя",
                           "hour": g["hour"], "five": g["five"], "day": g["day"], "on": bool(eng.config().get("on"))})
        except ImportError:      # in a package without dev/ there is no engineer: no row for it
            pass
        except Exception as ex:      # noqa: BLE001
            groups.append({"key": "engineer", "title": "Инженер", "note": "нет данных: %s" % (str(ex) or type(ex).__name__)})
        for key, title, what, mod, pick in (
                ("architect", "Архитектор", "рисует и ставит постройки по просьбе жителей и старосты", "village_architect", "t"),
                ("elder", "Староста", "системный агент деревни: дела, проверки, разговор с игроком", "village_elder", "t")):
            try:
                m = self._cb_import(mod)
                allrows = self._tail_rows(os.path.join(m.root(d), "log.jsonl"), 2_000_000)
                per = {}
                for r in allrows:
                    per.setdefault(str(r.get("vid")), []).append(r)
                vrows = []
                for k, items in per.items():
                    f = fold(rows_of(items))
                    if not f["day"]["turns"]:
                        continue
                    try:
                        nm = names.get(int(k)) if k not in ("base", "None") else "база игрока"
                    except ValueError:
                        nm = None
                    row = {"vid": k, "name": nm or "деревня " + k, **f}
                    if key == "elder" and k not in ("base", "None"):
                        try:
                            row["capDay"] = (m.status(d, int(k)) or {}).get("budgetDayUsd")
                        except Exception:      # noqa: BLE001 — the cap is a convenience
                            pass
                    vrows.append(row)
                tot = fold(rows_of(allrows))
                groups.append({"key": key, "title": title, "what": what, "hour": tot["hour"], "five": tot["five"],
                               "day": tot["day"], "rows": sorted(vrows, key=lambda x: -x["day"]["usd"])})
            except Exception as ex:      # noqa: BLE001
                groups.append({"key": key, "title": title, "note": "нет данных: %s" % (str(ex) or type(ex).__name__)})
        tot = {k: {"turns": sum(g.get(k, {}).get("turns", 0) for g in groups),
                   "usd": round(sum(g.get(k, {}).get("usd", 0) for g in groups), 4)} for k, _ in spans}
        out = {"t": round(now, 1), "windowUsd": win, "weekUsd": week, "groups": groups, "total": tot,
               "hourWindowPct": round(100 * tot["hour"]["usd"] / win, 3), "windowPct": round(100 * tot["five"]["usd"] / win, 3),
               "dayWeekPct": round(100 * tot["day"]["usd"] / week, 3), "budget": res.get("budget") or {}}
        self._spend_cache = (now, out)
        return out

    def busy_view(self, days=4):
        """Занятость жителей по игровым суткам (claudebot/busyness.py): работа, отдых, простой с причинами. Не чаще раза в
        15 с — «Обновить» на вкладке берёт свежее."""
        now = time.time()
        got = getattr(self, "_busy_cache", None)
        if got and got[1] == days and now - got[0] < 15:
            return got[2]
        try:
            v = self._cb_import("busyness").report(str(self.data), days=days)
        except Exception as e:      # noqa: BLE001
            v = {"error": f"{type(e).__name__}: {e}"}
        self._busy_cache = (now, days, v)
        return v

    def why_view(self, bot):
        """«Почему» в карточке жителя (Д5, шаг 1 «Тень», claudebot/chooser.py): последние 50 решений о теле и сводка за 2 часа.
        Только читает brain/why.jsonl."""
        try:
            ch = self._cb_import("chooser")
            data, bot = str(self.data), int(bot)
            rows = [dict(r, sourceRu=ch.source_ru(r.get("source"))) for r in ch.recent(data, bot, 50)]
            s = ch.summary(data, bot, hours=2)
            s["bySourceRu"] = {}
            for k, n in (s.get("bySource") or {}).items():
                s["bySourceRu"][ch.source_ru(k)] = s["bySourceRu"].get(ch.source_ru(k), 0) + n
            for t in s.get("top") or []:
                t["sourceRu"] = ch.source_ru(t.get("source"))
            return {"ok": True, "bot": bot, "rows": rows, "summary": s}
        except Exception as e:      # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"}

    def liveliness_view(self, window="day", anchor="now"):
        """Четыре числа живости жителей (claudebot/liveliness.py) за окно: час, сутки, весь тест, с отметки. Не чаще раза в
        15 с на окно — «Обновить» на вкладке берёт свежее."""
        window = window if window in ("hour", "day", "test") or re.fullmatch(r"mark\d{1,2}", window or "") else "day"
        anchor = "last" if anchor == "last" else "now"
        now = time.time()
        cache = getattr(self, "_live_cache", None) or {}
        got = cache.get((window, anchor))
        if got and now - got[0] < 15:
            return got[1]
        try:
            v = self._cb_import("liveliness").report(str(self.data), window, anchor)
        except Exception as e:      # noqa: BLE001
            v = {"error": f"{type(e).__name__}: {e}"}
        cache[(window, anchor)] = (now, v)
        self._live_cache = cache
        return v

    def audit_view(self, days=3):
        """Числа аудита по ходам агентов за последние `days` суток (claudebot/liveliness.py audit_numbers). Не чаще раза в 60 с."""
        now = time.time()
        got = getattr(self, "_audit_cache", None)
        if got and now - got[0] < 60:
            return got[1]
        try:
            v = self._cb_import("liveliness").audit_numbers(str(self.data), now - 86400.0 * days, now)
            v = {"total": v["total"], "days": days}
        except Exception as e:      # noqa: BLE001
            v = {"error": f"{type(e).__name__}: {e}"}
        self._audit_cache = (now, v)
        return v

    def liveliness_mark(self, a):
        """Отметка «с этого момента менялось то-то»: от неё считается окно «с отметки» (claudebots/liveliness-marks.json)."""
        label = " ".join(str(a.get("label") or "").split())
        if not label:
            return "Напишите, что поменялось: короткая подпись отметки"
        self._cb_import("liveliness").add_mark(str(self.data), label)
        self._live_cache = None
        return {"ok": True, "info": f"Отметка «{label[:60]}» поставлена: окно «С отметки» считает от этого момента"}

    def efficiency_view(self):
        """Эффективность жителей (claudebot/efficiency.py, по их событиям, без модели): по строке на бота — ходьба, простой,
        ходки на склад, сумка — и что бросается в глаза. Не чаще раза в 30 с."""
        now = time.time()
        got = getattr(self, "_eff_cache", None)
        if got and now - got[0] < 30:
            return got[1]
        try:
            eff = self._cb_import("efficiency")
            rows = []
            for s in eff.table(str(self.data)):
                if s.get("error"):
                    rows.append({"bot": s.get("bot"), "name": s.get("name"), "error": s["error"]})
                    continue
                rows.append({"bot": s.get("bot"), "name": s.get("name"), "there": s.get("there_h"),
                             "compact": eff.compact(s), "flags": eff.flags(s), "line": eff.line(str(self.data), s.get("bot"), s=s)})
            v = {"windowH": getattr(eff, "WINDOW_H", 2.0), "rows": rows}
        except Exception as e:      # noqa: BLE001
            v = {"error": f"{type(e).__name__}: {e}"}
        self._eff_cache = (now, v)
        return v

    def set_budget(self, a):
        """Потолок расхода всех агентов (brains-config.json budgetHourUsd, budgetDayUsd): пусто — без потолка."""
        vals = {}
        for key, field in (("hourUsd", "budgetHourUsd"), ("dayUsd", "budgetDayUsd")):
            if key not in a:
                continue
            v = a[key]
            if v in (None, "") or (isinstance(v, str) and not v.strip()):
                vals[field] = None
                continue
            try:
                v = float(str(v).replace(",", ".").replace("$", "").strip())
            except ValueError:
                return "Потолок — число в долларах, например 0.5"
            if not 0 <= v <= 1000:
                return "Потолок — от 0 до 1000 долларов"
            vals[field] = round(v, 4)
        if not vals:
            return "Нечего сохранять"
        cfg = self._brains_cfg_update(vals)
        self._costs_cache = None
        h, d = cfg.get("budgetHourUsd"), cfg.get("budgetDayUsd")
        if h is None and d is None:
            return {"ok": True, "info": "Потолка расхода нет: агенты думают, когда их будят"}
        parts = ([f"в час ${h:g}"] if h is not None else []) + ([f"в сутки ${d:g}"] if d is not None else [])
        return {"ok": True, "info": "Потолок расхода агентов: " + ", ".join(parts) + ". Дойдя до него, агенты отвечают только игрокам"}

    def overseer_obj(self):
        """Смотритель (claudebot/overseer.py, его пишут отдельно): нет файла или он не загрузился — None, новая попытка
        через 5 мин."""
        if self._ov is None and time.time() >= self._ov_retry:
            with _MAKE_LOCK:
                if self._ov is None:
                    try:
                        self._ov = self._cb_import("overseer").Overseer(str(self.data))
                        self._ov_err = None
                    except Exception as e:      # noqa: BLE001 — ImportError, AttributeError, its own bugs: the panel goes on
                        self._ov_retry, self._ov_err = time.time() + 300, f"{type(e).__name__}: {e}"
        return self._ov

    def _keep_overseer(self):
        """Смотритель живёт в службе (с 28.11, этап Д1, панель его не будит): здесь только «служба работает?»."""
        self._keep_service()

    def overseer_view(self):
        ov = self.overseer_obj()
        if ov is None:
            return {"available": False, "error": self._ov_err}
        out = {"available": True}
        # его настройки как есть (CONFIG в LIFE.md): потолок за сутки и прочее
        out["config"] = jsonio.read(self.data / "claudebots" / "overseer.json", {}, kind=dict)
        for key, fn in (("status", "status"), ("report", "report"), ("queue", "queue")):
            try:
                out[key] = getattr(ov, fn)()
            except Exception as e:      # noqa: BLE001
                out[key] = None
                out.setdefault("errors", {})[key] = f"{type(e).__name__}: {e}"
        return out

    def overseer_action(self, a):
        ov = self.overseer_obj()
        if ov is None:
            return "Смотритель недоступен: " + (self._ov_err or "нет claudebot/overseer.py")
        fields = {k: a[k] for k in ("on", "mode", "model", "intervalMin", "budgetDayUsd") if k in a}
        if not fields:
            return "Нечего менять"
        try:
            info = ov.set(**fields)
        except (ValueError, TypeError) as e:
            return str(e) or "Не получилось"
        info = str(info or "Сохранено")
        if info.lower().startswith(("нельзя", "нет такой", "ошибка")):      # отказ смотрителя — строкой, не исключением
            return info[0].upper() + info[1:]
        return {"ok": True, "info": info[0].upper() + info[1:]}

    def overseer_resolve(self, a):
        ov = self.overseer_obj()
        if ov is None:
            return "Смотритель недоступен"
        item = a.get("id")
        if item in (None, ""):
            return "Не указано, что закрыть"
        try:
            info = ov.resolve(item, str(a.get("note") or ""))
        except (ValueError, KeyError, TypeError) as e:
            return str(e) or "Нет такой записи"
        info = str(info or "Закрыто")
        if info.lower().startswith(("нельзя", "нет такой", "ошибка")):
            return info[0].upper() + info[1:]
        return {"ok": True, "info": info[0].upper() + info[1:]}

    def overseer_brief(self):
        ov = self.overseer_obj()
        if ov is None:
            return None
        return str(ov.brief() or "")

    def overseer_look(self):
        """«Осмотреть сейчас»: один осмотр в его собственном потоке (вкл он или нет; дневной потолок держится)."""
        ov = self.overseer_obj()
        if ov is None:
            return "Смотритель недоступен: " + (self._ov_err or "нет claudebot/overseer.py")
        try:
            got = ov.look_now(wait=False)
        except Exception as e:      # noqa: BLE001
            return f"Не вышло: {type(e).__name__}: {e}"
        if got == "busy":
            return "Смотритель уже осматривает деревню — сводка появится, когда он закончит"
        return {"ok": True, "info": "Смотритель осматривает деревню: сводка появится здесь через минуту-две"}

    def overseer_state(self):
        """Коротко для «Обзора» (в /api/state): вкл ли, последний осмотр, сколько в очереди инженеру."""
        ov = self.overseer_obj()
        if ov is None:
            return {"available": False}
        try:
            s = ov.status()
        except Exception as e:      # noqa: BLE001
            return {"available": False, "error": f"{type(e).__name__}: {e}"}
        return {"available": True, "on": s.get("on"), "running": s.get("running"), "queue": s.get("queue"),
                "last": (s.get("last") or {}).get("t"), "next": s.get("next"), "spentDay": s.get("spentDay")}

    def engineer_state(self):
        """Для «Обзора» и вкладки «Смотритель»: чинит ли инженер сейчас и что — задача, с какого времени, ветка и файлы,
        которые он меняет в папке проекта; когда возьмёт следующую и какую; последние прогоны. Из файлов службы и git,
        не чаще раза в 15 с (17.10: «отображать, на чём работает инженер, если он сейчас работает»)."""
        now = time.time()
        c = getattr(self, "_eng_cache", None)
        if c and now - c[0] < 15 and c[0] > getattr(self, "_eng_reset", 0):      # не старее нажатой ⏸/▶/⏹
            return c[1]
        try:
            v = self._engineer_view(now)
        except Exception as e:      # noqa: BLE001 — панель живёт дальше
            v = {"available": False, "error": f"{type(e).__name__}: {e}"}
        self._eng_cache = (now, v)
        return v

    def _engineer_view(self, now):
        try:
            self._cb_import("engineer")
        except ImportError:      # the published package has no dev/engineer.py: no engineer, the panel hides its widgets
            return {"available": False}
        cb, repo = self.data / "claudebots", CODE.parent      # (корень репозитория — над папкой кода)

        cfg = dict(on=False, cooldownMin=30, maxAttempts=3, timeoutMin=180)
        raw = jsonio.read(cb / "engineer.json", {}, kind=dict)
        cfg.update({k: raw[k] for k in cfg if k in raw})
        state = jsonio.read(cb / "overseer" / "engineer-state.json", {}, kind=dict)
        runs = []
        try:
            for line in (cb / "overseer" / "engineer-runs.jsonl").read_text(encoding="utf-8").splitlines()[-40:]:
                try:
                    runs.append(json.loads(line))
                except ValueError:
                    pass
        except OSError:
            pass
        svc = self.service_on() or {}
        busy = bool((svc.get("parts") or {}).get("engineerBusy"))
        titles = {}
        ov = self.overseer_obj()
        if ov is not None:
            try:
                titles = {str(it.get("id")): it.get("title") for it in ov.queue()}
            except Exception:      # noqa: BLE001
                titles = {}
        out = {"available": True, "on": bool(cfg["on"]), "service": bool(svc), "busy": busy,
               "cooldownMin": cfg["cooldownMin"], "timeoutMin": cfg["timeoutMin"]}
        try:
            git = repo / ".git"
            if git.is_file():          # a worktree: «gitdir: <its folder in the main repository>»
                git = Path(git.read_text(encoding="utf-8").split(":", 1)[1].strip())
            head = (git / "HEAD").read_text(encoding="utf-8").strip()
            out["branch"] = head[len("ref: refs/heads/"):] if head.startswith("ref: refs/heads/") else head[:10]
        except OSError:
            out["branch"] = None
        if busy:
            # the item started last (its start is in the state at once; the run's record comes at its end); items a hand
            # session took for itself are marked so and are not the conveyor's
            last_start = max((float(r.get("start") or 0) for r in runs), default=0)
            mine = [(float(s.get("lastRun") or 0), k) for k, s in state.items()
                    if isinstance(s, dict) and float(s.get("lastRun") or 0) > last_start
                    and "ручная" not in str(s.get("lastResult") or "")]
            if mine:
                t0, iid = max(mine)
                out["current"] = {"id": iid, "title": titles.get(iid), "since": t0,
                                  "attempt": (state.get(iid) or {}).get("attempts")}
            try:
                st = subprocess.run(["git", "status", "--porcelain"], cwd=str(repo), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=10,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
                files = [ln[3:].strip().strip('"') for ln in st.splitlines() if len(ln) > 3]
                out["files"] = [f for f in files if not self._ENG_NOISE.search(f)][:12]
            except (OSError, subprocess.SubprocessError):
                out["files"] = None
        else:
            ends = [float(r.get("end") or r.get("start") or 0) for r in runs]
            if ends and cfg["on"]:
                out["nextAt"] = max(ends) + cfg["cooldownMin"] * 60
            nc = getattr(self, "_eng_next", None)
            if not nc or now - nc[0] > 60:
                try:
                    it = self._cb_import("engineer").Engineer(str(self.data)).pick()
                    nc = (now, {"id": it.get("id"), "title": it.get("title")} if it else None)
                except Exception:      # noqa: BLE001
                    nc = (now, None)
                self._eng_next = nc
            out["next"] = nc[1]
        out["runs"] = [{"id": r.get("item"), "title": r.get("title") or titles.get(str(r.get("item"))),
                        "ok": r.get("ok"), "resolved": r.get("resolved"), "min": r.get("min"), "end": r.get("end"),
                        "start": r.get("start"), "cost": r.get("cost"), "result": str(r.get("result") or "")[:400]}
                       for r in reversed(runs[-6:])]
        out["open"] = len(titles)
        return out

    def engineer_action(self, a):
        """«Смотритель» и «Обзор» → инженер (19.10: «кнопка … позволяет поставить штатного инженера на
        паузу»): on=false — ⏸ пауза, новых задач не берёт, начатый прогон доделывает; stop — ещё и обрывает прогон;
        on=true — ▶ продолжить."""
        try:
            eng = self._cb_import("engineer").Engineer(str(self.data))
            on = bool(a.get("on"))
            eng.set(on=on)
            if on:
                return {"ok": True, "info": "Инженер снова работает: возьмёт задачу, когда пройдёт пауза после прошлого прогона"}
            if not a.get("stop"):
                busy = bool(((self.service_on() or {}).get("parts") or {}).get("engineerBusy"))
                return {"ok": True, "info": "Инженер на паузе: новых задач не возьмёт"
                        + ("; начатый прогон доделает (⏹ — оборвать сразу)" if busy else "")}
            stopped, why = eng.stop_run()
        except Exception as e:      # noqa: BLE001
            return f"Инженер: {type(e).__name__}: {e}"
        finally:
            self._eng_reset = time.time()
        if stopped:
            return {"ok": True, "info": "Инженер на паузе, прогон оборван. Начатое осталось в основной папке проекта "
                                        "(ветка eng/…); попытка не засчитана"}
        if why == "прогона нет":
            return {"ok": True, "info": "Инженер на паузе; прогона сейчас нет — обрывать нечего"}
        return "Инженер на паузе, но прогон не оборван: " + why

    def start_on_launch(self):
        """«Запускать сервер при старте панели»: сервер выключен — запускает его, как кнопка «▶ Запустить». Сначала ждёт
        первый обход монитора (тогда видно, не запущен ли сервер не из панели) и не трогает сервер, пока идёт выкат мода
        (claudebot/deploy.lock)."""
        if not self.prefs.get("startServerOnLaunch"):
            return None
        self.monitor_ready.wait(30)
        time.sleep(2)
        if self.status() != "stopped" or self._find_pid():
            return None
        if (CODE / "deploy.lock").exists():
            self._push("— сервер не запущен при старте панели: идёт выкат мода (claudebot/deploy.lock) —", "panel")
            return "deploy"
        err = self.start()
        self._push("— запуск сервера при старте панели не удался: " + err + " —" if err else "— сервер запускается вместе с панелью —", "panel")
        return err
