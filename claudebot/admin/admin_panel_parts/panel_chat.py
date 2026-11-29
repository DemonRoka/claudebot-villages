"""Part of admin_panel.py (stage Д4, 28.11): chat, rebuilds, the monitor.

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


class _PanelChat:
    """Methods of Panel (stage Д4): chat, rebuilds, the monitor. A mixin: Panel (admin_panel.py) inherits it; no state of its own."""

    def _for_bots(self, text):
        """Whether a line already says whom it is for: a group word among its first two words, or a bot's name (any case:
        Ждане, Тихону) or alias anywhere in it."""
        words = re.findall(r"[^\W\d_]+", text.lower())
        if any(w in self.GROUP_WORDS for w in words[:2]):
            return True
        stems = []
        for d in self._bot_list():
            for n in [d.get("name")] + list(d.get("aliases") or []):
                n = (n or "").lower()
                if len(n) >= 3:
                    stems.append(n[:-1] if len(n) > 3 and n[-1] in "аяйьео" else n)
        return any(w.startswith(s) for w in words for s in stems)

    # ---------- перестройка зданий (библиотека построек) ----------

    def _rebuilds_path(self):
        return self.data / "claudebots" / "rebuilds.json"

    def rebuild_list(self):
        return jsonio.read(self._rebuilds_path(), {}, kind=dict).get("list") or []

    def _rebuilds_save(self, lst):
        jsonio.write(self._rebuilds_path(), {"list": lst[-50:]}, indent=1)

    def _bot_send(self, order, bot):
        """Приказ боту без ожидания ответа (долгая работа): номер приказа, по нему потом ищется её итог."""
        return servicework.bot_send(self.data, order, bot, entry=self._bot_entry)

    @staticmethod
    def _rebuild_order(who, dis_name, new_name, dismantled=False):
        """Цепочка перестройки: топор (нет его — ничего и не ломается), весь старый дом или ничего (dig whole=true,
        с дверью, лежанкой и поленницами), потом новый — с поленницами по 4, как строит плотник деревни. Старый дом
        уже разобран (повтор после остановки на сборке) — только сборка: разбор снял бы и то, что уже поставлено."""
        steps = [{"do": "fetch", "what": "axe"}]
        if not dismantled:
            steps.append({"do": "dig", "plan": dis_name, "takedown": True, "whole": True, "pickup": True})
        steps.append({"do": "build", "plan": new_name, "n": 4})
        return {"do": "seq", "label": f"перестройка дома {who}", "steps": steps}

    def _axe_left(self, body):
        """Сколько ударов осталось у лучшего топора бота (рука и сумка, по записи состояния); 0 — топора нет.
        В руках вещь записана строкой «axe-flint (80/120)», в сумке — {"code", "dur", "durMax"}."""
        best = 0
        hands = body.get("hands") or {}
        for v in (hands.values() if isinstance(hands, dict) else hands if isinstance(hands, list) else []):
            m = re.match(r"(?:game:)?axe-\S*(?: \((\d+)/(\d+)\))?", str(v or ""))
            if m:
                best = max(best, int(m.group(1)) if m.group(1) else 1000)
        for it in body.get("bag") or []:
            if not isinstance(it, dict):
                continue
            if str(it.get("code") or "").split(":")[-1].startswith("axe-"):
                best = max(best, int(it.get("dur") or it.get("durMax") or 1000))
        return best

    def rebuild(self, a):
        """Перестройка здания жителя: строитель разбирает его (dig takedown=true — с дверью, лежанкой и поленницами)
        и собирает по тому же чертежу, повёрнутому на turns четвертей по часовой и сдвинутому на dx, dz.
        retry=<номер приказа> — повторить не вышедшую перестройку теми же чертежами (что уже сделано, пропускается)."""
        if a.get("retry"):
            lst = self.rebuild_list()
            r = next((x for x in lst if x.get("job") == a["retry"]), None)
            if r is None or r.get("state") != "failed":
                return "Повторять нечего"
            who = r.get("ownerName") or f"жителя {r['owner']}"
            oid = self._bot_send(self._rebuild_order(who, r["old"] + "-dismantle", r["new"], r.get("dismantled")), r["builder"])
            if not oid:
                return "Не получилось отдать приказ"
            r.update(job=oid, state="asked", msg="", t=round(time.time()), tries=r.get("tries", 1) + 1)
            r.pop("end", None)
            self._rebuilds_save(lst)
            return {"ok": True, "info": f"{r.get('builderName')} продолжит перестройку дома {self._genitive(who)}"}
        owner = str(a.get("owner") or "")
        try:
            k, dx, dz = int(a.get("turns") or 0) % 4, int(a.get("dx") or 0), int(a.get("dz") or 0)
        except (TypeError, ValueError):
            return "Поворот и сдвиг — целые числа"
        if not k and not dx and not dz:
            return "Ничего не меняется: поверните или сдвиньте здание"
        if abs(dx) > 16 or abs(dz) > 16:
            return "Сдвиг — не больше 16 блоков"
        if not owner.isdigit():
            return "Перестраивать пока можно только дома жителей (погреб и другие постройки деревни — нет)"
        # Разобрать дом с дверью и лежанкой (dig takedown, whole) умеет только мод с 10.10: старый оставил бы их стоять.
        try:
            fresh = "TakenDown(" in (self.data / "Mods" / "claudebot" / "src" / "Digging.cs").read_text(encoding="utf-8")
        except OSError:
            fresh = False
        if not fresh:
            return "Мод claudebot на этом сервере ещё не умеет разбирать дом целиком (с дверью и лежанкой) — перестройка заработает после его обновления"
        if any(r.get("owner") == owner and r.get("state") in ("asked", "working") for r in self.rebuild_list()):
            return "Это здание уже перестраивают"
        hit = self.lib.place(owner)
        if not hit:
            return "Здание не найдено"
        b = hit[0]
        builder = int(a.get("builder") or b["builder"])
        d = self._bot_entry(builder)
        if d is None:
            return "Такого жителя нет"
        if not self.npc_mod:
            return "Мод claudebot на сервере не отвечает (сервер выключен?)"
        try:
            st = jsonio.read(self.data / d["state"], {}, kind=dict)
        except KeyError:
            st = {}
        body = st.get("bot") or {}
        if not body.get("id") or time.time() - st.get("ts", 0) > 30:
            return f"«{d.get('name')}» сейчас не в мире — некому строить"
        bp = ((body.get("inv") or {}).get("backpack") or {})
        free = max(0, int(bp.get("size") or 0) - len(bp.get("slots") or []))
        wood = sum(1 for c in hit[1].get("cells") or [] if len(c) > 3 and str(c[3]).startswith(("log-", "planks-", "debarkedlog-", "door-")))
        axe = self._axe_left(body)
        if axe and axe < wood + 4:
            return (f"Топора у {d.get('name')} хватит на {axe} ударов, а деревянных блоков в доме {wood}: сломается посреди разбора. "
                    "Пусть сначала возьмёт или сделает новый топор")
        b, new_name, dis_name, new = self.lib.make_rebuild(owner, k, dx, dz, b.get("planBot") or b["builder"])
        if builder != (b.get("planBot") or b["builder"]):
            self.lib.make_rebuild(owner, k, dx, dz, builder)       # чертежи и в папку того, кто строит
        who = b.get("ownerName") or f"жителя {owner}"
        oid = self._bot_send(self._rebuild_order(who, dis_name, new_name), builder)
        if not oid:
            return "Не получилось отдать приказ"
        lst = self.rebuild_list()
        lst.append({"t": round(time.time()), "owner": owner, "ownerName": b.get("ownerName"), "builder": builder,
                    "builderName": d.get("name"), "planBuilder": b.get("planBot") or b["builder"], "old": b["plan"], "new": new_name,
                    "turns": k, "dx": dx, "dz": dz, "job": oid, "state": "asked", "origin": new.get("origin"),
                    "size": new.get("size")})
        self._rebuilds_save(lst)
        self.lib.cache = None
        warn = "" if free >= 10 else f" В сумке у {d.get('name')} свободно {free} мест: что не влезет при разборе, полежит у дома до сборки."
        return {"ok": True, "info": f"{d.get('name')} разберёт дом {self._genitive(who)} и соберёт его заново.{warn}"}

    def _finished_builds(self):
        """Что боты достроили приказом build plan= (не перестройки — те в цепочках): (бот, чертёж) из их событий,
        только целиком, без «left» и «stopped»."""
        ofs = getattr(self, "_build_ofs", None)
        if ofs is None:
            ofs = self._build_ofs = {}
        out = []
        for e in self._bot_list():
            try:
                bid, path = int(e["id"]), self.data / e["events"]
                size = path.stat().st_size
            except (KeyError, ValueError, OSError):
                continue
            start = ofs.get(bid, max(0, size - 400000))
            if size < start:
                start = 0                               # журнал начат заново
            if size == start:
                continue
            try:
                with open(path, "rb") as f:
                    f.seek(start)
                    data = f.read(size - start)
            except OSError:
                continue
            end = data.rfind(b"\n") + 1
            ofs[bid] = start + end
            for line in data[:end].splitlines():
                if b'"do":"build"' not in line or b'"state":"done"' not in line:
                    continue
                try:
                    ev = json.loads(line.decode("utf-8"))
                except ValueError:
                    continue
                m = re.match(r"plan (\S+?): placed", ev.get("msg") or "")
                if m and " left" not in ev["msg"] and "stopped" not in ev["msg"]:
                    out.append((bid, m.group(1)))
        return out

    @staticmethod
    def _genitive(name):
        """Имя в родительном падеже для «дом …»: Ждана → Жданы, Добрыня → Добрыни, Тихон → Тихона; Аве — как есть."""
        return servicework.genitive(name)

    def _keep_boxes(self):
        """Рамки зданий (раз в минуту, в своём потоке, без нейросети): мод осматривает их сам, здесь они только ставятся.
        Дом жителя из записей плотника и постройка с доски деревни — рамка по чертежу; чертёж сменился (перестройка) —
        рамка новая; что бот достроил приказом build plan= — тоже в рамку."""
        if getattr(self, "_box_thread", None) is not None and self._box_thread.is_alive():
            return
        if not self.npc_mod or self.status() == "stopped":
            return

        def run():
            try:
                import buildings as _b
                KIND_RU, NOT_BUILDINGS = _b.KIND_RU, getattr(_b, "NOT_BUILDINGS", ())
                self.lib.cache = None
                cat = self.lib.catalog()
                boxes = cat.get("boxes") or []
                by_owner = {str(b.get("owner")): b for b in boxes if b.get("owner")}
                by_plan = {b.get("plan"): b for b in boxes if b.get("plan")}
                for rec in cat["built"]:
                    hit = self.lib.place(rec["owner"])
                    if not hit:
                        continue
                    plan = hit[1]
                    kind = str(plan.get("kind") or "")
                    if kind in NOT_BUILDINGS or rec.get("projectKind") in NOT_BUILDINGS:
                        continue                    # a floor, a path, a repair: work on a building, not a building
                    want = self.lib.plan_box(plan)
                    if not want:
                        continue
                    # A commission of the board is named by its title («Огород с плетнём», not «pen»).
                    name = ("Дом " + self._genitive(rec.get("ownerName") or rec["owner"])) if str(rec["owner"]).isdigit() \
                        else rec.get("title") or f"{KIND_RU.get(kind, kind or 'Постройка')} — {rec.get('ownerName') or ''}".strip(" —")
                    vname = rec.get("village") or (rec.get("facing") or {}).get("village")
                    have = by_owner.get(str(rec["owner"])) or by_plan.get(rec["plan"])
                    if have is not None and have.get("owner") and str(have.get("owner")) != str(rec["owner"]):
                        have = None     # (a box of the same plan name is another village's: Зарево's and валундрагм's cellar-1)
                    if have is None:
                        self._bot_order({"do": "box", "act": "add", "box": want, "name": name, "owner": str(rec["owner"]),
                                         "village": vname, "plan": rec["plan"], "kind": kind}, timeout=10)
                    elif have.get("plan") != rec["plan"]:
                        # Перестроен: рамка — по новому чертежу (если размеры те же, она та же).
                        self._bot_order({"do": "box", "act": "set", "bid": have["id"], "box": want, "plan": rec["plan"], "name": name}, timeout=10)
                    elif have.get("name") != name or (vname and not have.get("village")):
                        self._bot_order({"do": "box", "act": "set", "bid": have["id"], "name": name,
                                         **({"village": vname} if vname else {})}, timeout=10)
                done = {b.get("plan") for b in boxes} | {r["plan"] for r in cat["built"]}
                done |= {r.get("old") for r in self.rebuild_list()}          # перестроенное по новому чертежу — не старое
                for bid, pname in self._finished_builds():
                    if pname in done or pname.endswith("-dismantle"):
                        continue
                    plan = jsonio.read(self.lib.plans_folder(bid) / (pname + ".json"), None, kind=dict)
                    if plan is None:
                        continue
                    # Reload rereads historical build receipts. A replaced plan
                    # must not recreate its old obstacle/inspection box.
                    replacement = plan.get("supersededBy")
                    if replacement and any(r.get("plan") == replacement and r.get("complete") for r in cat["built"]):
                        continue
                    kind = str(plan.get("kind") or "")
                    if kind in NOT_BUILDINGS:
                        continue
                    want = self.lib.plan_box(plan)
                    if not want:
                        continue
                    who = (self._bot_entry(bid) or {}).get("name") or f"бот {bid}"
                    self._bot_order({"do": "box", "act": "add", "box": want, "name": f"{KIND_RU.get(kind, kind or 'Постройка')} ({who})",
                                     "plan": pname, "kind": kind, "note": f"построил {who}"}, timeout=10)
                    done.add(pname)
                self.lib.cache = None
            except Exception as ex:      # noqa: BLE001
                self._push(f"— рамки зданий: {ex} —", "panel")

        self._box_thread = threading.Thread(target=run, daemon=True)
        self._box_thread.start()

    def chat_say(self, a):
        """Форма вкладки «Чат». Всем — как будто игрок «от имени» написал в общий чат: приказ chat списку ботов. Мод пишет
        строку «PlayerA: …», её слышат все боты, а принимают на свой счёт названные по имени, все — на «Деревенские»,
        «Всем», «Ребята»…, или тот, с кем этот игрок говорил. Боту — приказ hear: «PlayerA → Клод: …», бот отвечает
        в общий чат. Объявление сервера (/announce) — отдельно: его видят все игроки, но не слышат боты."""
        text = " ".join(str(a.get("text") or "").split())
        if not text:
            return "Пустое сообщение"
        if len(text) > 500:
            return "Сообщение длиннее 500 знаков"
        to = a.get("to")
        if to == "announce":
            return self.send("/announce " + text)
        if isinstance(to, str) and to.startswith("place:"):
            return self._chat_place(to[6:], a.get("from"), text)
        if isinstance(to, str) and to.startswith("chat:"):
            return self._chat_room(to[5:], a.get("from"), text)
        everyone = to in (None, "", "all", 0)
        d = None if everyone else self._bot_entry(to)
        if not everyone and d is None:
            return "Такого жителя нет"
        frm = " ".join(str(a.get("from") or "").split())
        if not frm:
            return "Не указано, от чьего имени написать"
        if not self.FROM_RE.fullmatch(frm):
            return "Имя «от имени» — от 2 до 24 букв и цифр"
        if not self.npc_mod:
            return ("Мод claudebot на сервере не отвечает — сообщение не дойдёт (объявление сервера можно отправить и без него)"
                    if everyone else "Мод claudebot на сервере не отвечает — житель сообщение не услышит")
        if everyone:
            # «Всем в чат» is for every bot (11.10: «я всегда пишу только Аве» — the mod gives a line naming no
            # one to the speaker's last partner, as in the game, and he had just asked Аве something). A line that names a
            # bot or a group stays as written.
            if not self._for_bots(text):
                text = "Всем, " + text
            ev = self._bot_order({"do": "chat", "from": frm, "text": text}, None, timeout=8, cancel=True)
            if ev is None:
                return "Мод claudebot не ответил: сервер занят или выключен. Сообщение не отправлено."
            if ev.get("state") != "ok":
                msg = ev.get("msg") or "без объяснений"
                if msg.startswith("unknown"):
                    return "Мод claudebot на сервере ещё старый и не принимает строки «всем» — отправьте жителю по имени или объявлением"
                return "Не получилось: " + msg
            self.chat.refresh(force=True)
            heard = [str(n) for n in ev.get("to") or []]
            return {"ok": True, "info": ("Приняли на свой счёт: " + ", ".join(heard)) if heard else
                    "Строка в чате, но никто из ботов не принял её на свой счёт: назовите бота по имени или начните с «Деревенские», «Всем»"}
        who = d.get("name") or "Бот"
        ev = self._bot_order({"do": "hear", "from": frm, "text": text}, to, timeout=8, cancel=True)
        if ev is None:
            return f"«{who}» не ответил: сервер занят или выключен. Сообщение не отправлено."
        if ev.get("state") != "ok":
            msg = ev.get("msg") or "без объяснений"
            if msg.startswith("unknown order"):
                return "Мод claudebot на сервере ещё старый и не принимает сообщения из уголка — нужна новая версия мода claudebot"
            return "Не получилось: " + msg
        self.chat.refresh(force=True)          # строка уже в логе и в событиях бота — страница увидит её сразу
        return {"ok": True}

    # ---------- чаты посёлков (12.10, просьба пользователя: «отдельные деревенские чаты… чтобы одни деревенские не мешали
    # другим»): у каждого места — деревни и базы игрока — своя группа игроков в игре (вкладка чата). Панель пишет, кто где
    # живёт (claudebots/chats.json), мод заводит группы и пишет их номера (chats-state.json). ----------

    def _keep_chats(self):
        try:
            vmod = self._village_module()
            board = vmod.load(str(self.data))
        except Exception:      # noqa: BLE001
            return
        places = [{"key": "base", "name": vmod.base_name(board).capitalize() if hasattr(vmod, "base_name") else "База игрока", "bots": []}]
        for v in board.get("villages") or []:
            places.append({"key": str(v["id"]), "name": str(v.get("name") or "Деревня %s" % v["id"]), "bots": []})
        by_key = {x["key"]: x for x in places}
        for e in self._bot_list():
            if e.get("removing"):
                continue
            vid = vmod.place_of(board, e["id"])
            by_key.get("base" if vid is None else str(vid), places[0])["bots"].append(int(e["id"]))
        body = {"places": places}
        if body == getattr(self, "_chats_last", None):
            return
        path = self.data / "claudebots" / "chats.json"
        try:
            jsonio.write(path, dict(body, t=round(time.time())), indent=1)
            self._chats_last = body
        except OSError:
            pass

    def chats_view(self):
        """Чаты посёлков, как их завёл мод (chats-state.json): {key: {group, name, bots, players}}; {} — мод их ещё не знает."""
        return jsonio.read(self.data / "claudebots" / "chats-state.json", {}, kind=dict).get("places") or {}

    def _chat_place(self, key, frm, text):
        """«Кому: все жители места» (12.10, просьба пользователя: «отправлять сообщение только конкретным НПС, которые
        относятся к отдельным посёлкам»): каждому жителю этой деревни (номер) или базы игрока ("base") — лично, приказ hear,
        как «— лично» одному боту; остальные боты строку не видят и не слышат."""
        frm = " ".join(str(frm or "").split())
        if not frm:
            return "Не указано, от чьего имени написать"
        if not self.FROM_RE.fullmatch(frm):
            return "Имя «от имени» — от 2 до 24 букв и цифр"
        if not self.npc_mod:
            return "Мод claudebot на сервере не отвечает — жители сообщение не услышат"
        try:
            vmod = self._village_module()
            board = vmod.load(str(self.data))
        except Exception as e:      # noqa: BLE001
            return f"Доска деревни недоступна: {e}"
        here = lambda bid: "base" if vmod.place_of(board, bid) is None else str(vmod.place_of(board, bid))
        who = [e for e in self._bot_list() if not e.get("removing") and here(e["id"]) == str(key)]
        place = (vmod.base_name(board) if hasattr(vmod, "base_name") else "база игрока") if key == "base" else (vmod.village_of(board, int(key)) or {}).get("name") if str(key).isdigit() else None
        if place is None:
            return "Нет такого места"
        if not who:
            return f"В «{place}» никто не живёт"
        results = {}

        def one(e):
            results[e["id"]] = self._bot_order({"do": "hear", "from": frm, "text": text}, e["id"], timeout=8, cancel=True)

        threads = [threading.Thread(target=one, args=(e,), daemon=True) for e in who]
        for t in threads:
            t.start()
        for t in threads:
            t.join(12)
        ok = [e["name"] for e in who if (results.get(e["id"]) or {}).get("state") == "ok"]
        bad = [e["name"] for e in who if e["name"] not in ok]
        self.chat.refresh(force=True)
        if not ok:
            return f"Никто в «{place}» не получил сообщение: сервер занят или выключен"
        return {"ok": True, "info": f"«{place}»: получили лично {', '.join(ok)}" + (f"; не получили: {', '.join(bad)}" if bad else "")}

    def _chat_room(self, key, frm, text):
        """В чат посёлка (группа игроков в игре): строку видят игроки в этом чате, её получают все жители места (приказ
        chat place= списку ботов). Старый мод знал бы только общий чат — поэтому без chats-state.json не шлём."""
        frm = " ".join(str(frm or "").split())
        if not frm or not self.FROM_RE.fullmatch(frm):
            return "Имя «от имени» — от 2 до 24 букв и цифр"
        room = self.chats_view().get(str(key))
        if not room or not room.get("group"):
            return "Чата этого места в игре ещё нет: он появится после выката мода с чатами посёлков"
        if not self.npc_mod:
            return "Мод claudebot на сервере не отвечает — строка не дойдёт"
        ev = self._bot_order({"do": "chat", "from": frm, "text": text, "place": str(key)}, None, timeout=8, cancel=True)
        if ev is None:
            return "Мод claudebot не ответил: сервер занят или выключен. Сообщение не отправлено."
        if ev.get("state") != "ok":
            return "Не получилось: " + (ev.get("msg") or "без объяснений")
        self.chat.refresh(force=True)
        heard = [str(n) for n in ev.get("to") or []]
        return {"ok": True, "info": f"В чат «{room.get('name') or key}»" + (f": прочтут {', '.join(heard)}" if heard else "")}

    def _monitor(self):
        tick = 0
        while True:
            try:
                pid = self._find_pid()
                restart = False
                with self.lock:
                    self.ext_pid = pid
                    own = self.proc.pid if self.proc else None
                    if not own and not pid and (self.stopping or self.want_restart):
                        # сервер, запущенный не из панели и остановленный через мод, завершился
                        restart = self.want_restart
                        self.stopping = self.want_restart = False
                        self.countdown = None
                        self._push("— сервер остановлен —", "panel")
                if restart:
                    err = self.start()
                    if err:
                        self.notice = "Перезапуск не удался: " + err
                target = own or pid
                if tick % 3 == 0:
                    self.mem_mb = self._mem(target) if target else None
                if tick % 3 == 1:
                    self.game_pid = self._game_pid()
                with self.log_lock:
                    self._read_main()
                self.chat.refresh()
                self._read_live()
                self._read_npc()
                self._read_settings()
                if tick % 30 == 20:
                    self._keep_boxes()
                if tick % 10 == 7:
                    self._keep_chats()              # чаты посёлков: кто где живёт → claudebots/chats.json (мод заводит группы)
                if tick % 15 == 11:
                    self._keep_needs()              # выключенная админом сытость — на максимуме
                if time.time() >= self._life_next:
                    self._keep_life()               # «Деревня живёт» ведёт служба; нет службы — поднять её
                if time.time() >= self._ov_next:
                    self._ov_next = time.time() + OVERSEER_EVERY
                    self._keep_overseer()           # смотритель живёт в службе; нет службы — поднять её
                self.monitor_ready.set()
                cd = self.countdown
                if cd:
                    left = cd["at"] - time.time()
                    if left <= 0:
                        self.stop(restart=cd["action"] == "restart")
                    else:
                        due = [m for m in WARN_AT if left <= m and m not in cd["warned"]]
                        if due:
                            cd["warned"].update(due)
                            self._warn(min(due) if min(due) - left < 2.5 else left)
            except Exception as e:
                self._push(f"— ошибка монитора: {e} —", "panel")
            tick += 1
            time.sleep(2)
