"""AI-authored signs; the routine obtains materials, writes and reads back the result.

Queue an immutable intent, never a sequence of body movements:
  python claudebot/signwork.py --bot 4 add path/to/intent.json
  python claudebot/signwork.py --bot 4 list
  python claudebot/signwork.py --bot 4 cancel intent-id
Definitions live in plans/signwork-*.json; observations/actions live in routine.json.
"""
import argparse
import hashlib
import json
import jsonio
import math
from pathlib import Path
import re
import time

SUPPORT = re.compile(r"^(soil-|forestfloor-|rock-|gravel-|sand-|cobblestone-|packeddirt$|stonepath)")
SOFT = re.compile(r"^(air$|tallgrass-|snowlayer-|fern-)")
SIGN = re.compile(r"^sign-ground-(north|east|south|west)$")


def validate(job):
    if job.get("version") != 1 or not re.fullmatch(r"[a-z0-9-]{1,48}", str(job.get("id", ""))):
        raise ValueError("нужны version=1 и простое id таблички")
    for field in ("at", "stand"):
        p = job.get(field)
        if not isinstance(p, list) or len(p) != 3 or any(type(v) is not int for v in p):
            raise ValueError(field + ": нужны три целые координаты")
    if not 1 <= math.dist(job["at"], job["stand"]) <= 3.5:
        raise ValueError("место чтения должно быть в 1–3.5 блоках от таблички")
    if not isinstance(job.get("text"), str) or not job["text"].strip() or len(job["text"]) > 500:
        raise ValueError("нужен текст таблички, до 500 символов")
    if "\\n" in job["text"]:
        raise ValueError("используйте настоящие переводы строки, не буквальные \\n")
    if type(job.get("angle", 0)) not in (int, float) or not math.isfinite(job.get("angle", 0)):
        raise ValueError("неверный угол таблички")
    for field in ("afterProject", "need"):
        if job.get(field) is not None and (type(job[field]) is not int or job[field] <= 0):
            raise ValueError(field + ": нужен номер поручения")
    return job


def definitions(ctx):
    if not hasattr(ctx, "_signwork_definitions"):
        folder = Path(ctx.data) / "claudebots" / str(ctx.id) / "plans"
        ctx._signwork_definitions = [validate(json.loads(p.read_text(encoding="utf-8")))
                                     for p in sorted(folder.glob("signwork-*.json"))]
    return ctx._signwork_definitions


def eligible(ctx, job):
    if job.get("enabled") is False:
        return False
    if job.get("afterProject"):
        return any(p.get("id") == job["afterProject"] and p.get("state") == "done"
                   for p in ctx.view.get("projects", []))
    return True


def required(ctx):
    """Retain the next sign and concrete carried ingredients through tidy/gifts."""
    if ctx.rt is None:
        return {}
    for job in definitions(ctx):
        state = ctx.rt.st.get("signwork", {}).get(job["id"], {})
        if eligible(ctx, job) and not state.get("done"):
            need = {"sign-ground": 1}
            if not any(SIGN.fullmatch(code) and n for code, n in ctx.bag()):
                need["stick"] = 1
                need.update({code: 2 for code, n in ctx.bag() if code.startswith("plank-") and n})
            return need
    return {}


def inspection(msg, pos):
    """Parse only exact coordinate lines; decoded text can itself contain newlines."""
    rows = {}
    for line in (msg or "").splitlines():
        m = re.match(r"^(-?\d+) (-?\d+) (-?\d+): ([^\s]+)(.*)$", line)
        if m:
            rows[tuple(map(int, m.group(1, 2, 3)))] = (m[4].removeprefix("game:"), m[5])
    x, y, z = pos
    body = rows.get((x, y, z))
    floor = rows.get((x, y - 1, z))
    head = rows.get((x, y + 1, z))
    if body is None or floor is None or head is None:
        raise ValueError("осмотр не содержит всю указанную колонку")
    text = None
    if " | text=" in body[1]:
        text = json.loads(body[1].split(" | text=", 1)[1])
        if not isinstance(text, str):
            raise ValueError("надпись не прочитана")
    return {"code": body[0], "floor": floor[0], "head": head[0], "text": text}


def plan(ctx, rt):
    for job in definitions(ctx):
        if eligible(ctx, job):
            yield from one(ctx, rt, job)


def one(ctx, rt, job):
    import routine as r
    import village
    key = "sign-" + job["id"]
    sig = hashlib.sha256(json.dumps(job, sort_keys=True).encode()).hexdigest()[:16]
    state = rt.st.setdefault("signwork", {}).setdefault(job["id"], {"signature": sig})
    if state.get("done"):
        return

    def blocked(reason):
        state.pop("checked", None)
        state.pop("target", None)
        state["retry"] = time.time() + 300
        if state.get("problem") != reason:
            state["problem"] = reason
            rt.ask(None, important=True, text="Табличка %s: %s. Поручение не закрыто." % (job["id"], reason))

    if state.get("signature") != sig:
        blocked("замысел изменился во время работы; нужен новый заказ")
        return
    if state.get("retry", 0) > time.time():
        return

    def rescan(rr, c, msg):
        state.pop("action", None)
        state.pop("checked", None)
        state.pop("target", None)

    # Replay the saved deed before consulting the changed bag, including after a reload.
    if state.get("action"):
        yield r.Deed(key + "-write", "установить и подписать табличку", state["action"],
                     ok=r"^wrote on the sign-ground-", done=rescan, fail=rescan)
        return

    if state.get("verified"):
        def complete(c):
            if job.get("need"):
                error = village.done_need(c.data, c.id, c.name(c.id), job["need"])
                if error:
                    blocked(error)
                    return
            state["done"] = round(time.time())
            state.pop("problem", None)
            rr = c.rt
            rr.note("табличка установлена, текст прочитан: " + job["id"])
            rr.ask(None, important=True, text="Табличка %s готова и прочитана в мире. Расскажи соседям своими словами." % job["id"])
        yield r.Deed(key + "-done", "принять прочитанную табличку", fn=complete)
        return

    # Once we have seen an empty target, finish fetching its real parts before
    # returning there. Otherwise from_store's travel leg sends us to a distant
    # crate, then this planner immediately walks back without taking anything.
    # Fresh target/text inspection still runs on return, before craft or write.
    if "target" in state and not SIGN.fullmatch(state["target"]) and not ctx.count(r"^sign-ground-"):
        plank, n = ctx.best(r"^plank-")
        if n < 2:
            item = plank or "plank"
            yield r.from_store(ctx, item, 2 - n) or r.await_build_supply(ctx, item, 2 - n, "табличка " + job["id"])
            return
        if not ctx.count(r"^stick$"):
            yield r.gather(ctx, "stick", 1)
            return

    at, stand = job["at"], job["stand"]
    if math.dist(ctx.pos(), stand) > 28:
        yield r.Deed(key + "-return", "вернуться к месту таблички",
                     ["travel", "%d,%d" % (stand[0], stand[2])])
        return

    if not state.get("checked") or time.time() - state["checked"] > 30:
        def checked(rr, c, msg):
            try:
                seen = inspection(msg, at)
                if not SUPPORT.search(seen["floor"]):
                    raise ValueError("под табличкой нет проверенной твёрдой опоры: " + seen["floor"])
                if SIGN.fullmatch(seen["code"]):
                    if seen["text"] is None:
                        raise ValueError("сервер не вернул надпись на табличке")
                    if seen["text"] == job["text"]:
                        state["verified"] = {"at": round(time.time()), "text": seen["text"], "code": seen["code"]}
                        return
                    if seen["text"]:
                        raise ValueError("на месте уже есть другая надпись; не переписываю её")
                elif not SOFT.search(seen["code"]):
                    raise ValueError("место занято: " + seen["code"])
                if not SOFT.search(seen["head"]):
                    raise ValueError("над табличкой препятствие: " + seen["head"])
                state["target"] = seen["code"]
                state["checked"] = time.time()
                state.pop("problem", None)
            except (ValueError, TypeError) as e:
                blocked(str(e))
        yield r.Deed(key + "-inspect", "проверить место и надпись",
                     ["inspect", "pos=" + ",".join(map(str, at))], done=checked)
        return

    if not SIGN.fullmatch(state["target"]):
        if not ctx.count(r"^sign-ground-"):
            yield r.Deed(key + "-craft", "сделать табличку из досок и палки",
                         ["craft", "what=sign-ground-north", "n=1"], ok=r"^crafted [1-9]")
            return

    # Inspect the chosen reading/work spot before walking there. It is part of the
    # AI's design, so a cliff edge is not replaced with an arbitrary nearby cell.
    if not state.get("standChecked") or time.time() - state["standChecked"] > 30:
        def checked_stand(rr, c, msg):
            try:
                seen = inspection(msg, stand)
                if not SUPPORT.search(seen["floor"]) or not SOFT.search(seen["code"]) or not SOFT.search(seen["head"]):
                    raise ValueError("указанное место чтения занято или без твёрдой опоры")
                state["standChecked"] = time.time()
            except (ValueError, TypeError) as e:
                blocked(str(e))
        yield r.Deed(key + "-stand-check", "проверить подход к табличке",
                     ["inspect", "pos=" + ",".join(map(str, stand))], done=checked_stand)
        return
    feet = [stand[0] + 0.5, stand[1], stand[2] + 0.5]
    if math.dist(ctx.pos(), feet) > 0.8:
        def approached(rr, c, msg):
            arrived = re.search(r"\barrived at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)", msg or "")
            if not arrived or math.dist([float(v) for v in arrived.groups()], feet) > 0.8:
                blocked("путь завершился вне проверенного места чтения: " + (msg or "нет координат"))
        yield r.Deed(key + "-approach", "подойти со стороны чтения",
                     ["goto", "pos=" + ",".join(map(str, feet)), "near=0.25"], done=approached,
                     fail=lambda rr, c, msg: blocked("не удалось подойти: " + (msg or "неизвестная ошибка")))
        return
    order = {"do": "sign", "pos": at, "what": "sign-ground-north", "angle": job.get("angle", 0), "text": job["text"]}
    state["action"] = ["raw", json.dumps(order, ensure_ascii=False)]
    yield from one(ctx, rt, job)


def cli():
    import ctl
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bot", type=int, required=True)
    p.add_argument("command", choices=("add", "list", "cancel"))
    p.add_argument("value", nargs="?")
    args = p.parse_args()
    folder = Path(ctl.data_path()) / "claudebots" / str(args.bot) / "plans"
    if args.command == "list":
        for path in sorted(folder.glob("signwork-*.json")):
            print(path.read_text(encoding="utf-8"))
        return
    if not args.value:
        p.error("нужен файл замысла либо id для отмены")
    if args.command == "add":
        job = validate(json.loads(Path(args.value).read_text(encoding="utf-8")))
        path = folder / ("signwork-" + job["id"] + ".json")
        if path.exists():
            if json.loads(path.read_text(encoding="utf-8")) == job:
                print("already queued: " + job["id"])
                return
            raise ValueError("этот id уже существует: отмените его и создайте новый замысел")
        folder.mkdir(parents=True, exist_ok=True)
    else:
        if not re.fullmatch(r"[a-z0-9-]{1,48}", args.value):
            p.error("неверный id")
        path = folder / ("signwork-" + args.value + ".json")
        job = json.loads(path.read_text(encoding="utf-8"))
        job["enabled"] = False
    jsonio.write(path, job, indent=2)
    print(args.command + ": " + job["id"])


if __name__ == "__main__":
    cli()
