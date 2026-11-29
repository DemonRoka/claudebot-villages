"""The miner's part in village life: real survey news and requested stone work."""
import hashlib
import json
import math
from pathlib import Path
import re
import time

import minework as mw


def load(ctx):
    return mw.read(mw.folder(ctx.data, ctx.id) / "mine-village.json", {})


def save(ctx, book):
    mw.write(mw.folder(ctx.data, ctx.id) / "mine-village.json", book)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


def news(ctx, identity, text):
    b = load(ctx)
    key = fingerprint(identity)
    if key in b.get("sent", []) or any(n["id"] == key for n in b.get("news", [])):
        return
    b.setdefault("news", []).append({"id": key, "text": text, "at": time.time()})
    save(ctx, b)


def survey_news(ctx, result):
    import minesurvey as ms
    mode = result.get("mode")
    if mode not in ("density", "node") or (mode == "density" and result.get("samplesNeeded") != 0):
        return
    pos = result.get("origin") or result.get("pos")
    if not pos or (mode == "density" and not result.get("text")):
        return
    identity = ["probe", mode, pos, result.get("text") if mode == "density" else result.get("readings")]
    place = "%d, %d" % (pos[0], pos[-1])
    if mode == "density":
        names = {v: k for k, v in mw.read(Path(ms.__file__).with_name("mineral_names.json"), {}).items()}
        rows = sorted(ms.density(result), key=lambda r: (r["grade"], r["ppt"]), reverse=True)
        detail = "; ".join("%s — %s, %g‰" % (names.get(r["ore"], r["ore"]), r["label"].lower(), r["ppt"]) for r in rows[:4])
        targets = (mw.profile(ctx.data, ctx.id).get("survey") or {}).get("targets", ms.DEFAULT_TARGETS)
        if ms.qualified(result, targets):
            decision = "Есть нужная руда с хорошим содержанием. Подготовлю место вместе с плотником."
            import minevisit
            if minevisit.active(ctx):
                decision = "Нужная руда с хорошим содержанием отмечена. Полный замер показанного участка сохранён для планирования шахты."
        elif rows:
            decision = "Для нужной нам руды хорошего показания пока нет. Ищу дальше."
        else:
            decision = "Надёжно разобрать показание не удалось; шахту по нему не закладываю."
        text = "Три пробы у %s: %s. %s" % (place, detail or "записал показание в журнал", decision)
    else:
        names = {v: k for k, v in mw.read(Path(ms.__file__).with_name("mineral_names.json"), {}).items()}
        amounts = {"trace": "следы", "small": "мало", "medium": "средне", "large": "много", "verylarge": "очень много", "huge": "огромное количество"}
        detail = "; ".join("%s — %s" % (names.get(r["ore"], r["ore"]), amounts.get(r["amount"], r["amount"])) for r in result.get("readings", []))
        text = "Поиск руды у %s, радиус %d м: %s. Это проверка только рядом с пробой; глубже руда ещё может быть." % (place, result.get("radius", 0), detail or "сигнала нет")
    news(ctx, identity, text)


def site_news(ctx, index, sector):
    news(ctx, ["site", index, sector], "Обошёл участок №%d%s. Трёх безопасно доступных проб не получилось; место остаётся непроверенным. Перехожу к следующему." %
         (index + 1, " у %d, %d" % (sector[0], sector[1]) if sector else ""))


def reports(ctx, rt):
    from routine import Deed
    b = load(ctx)
    if b.get("news") and b.get("newsRetry", 0) <= time.time():
        n = b["news"][0]
        key = "miner-news-" + n["id"]
        yield Deed(key, "сообщить деревне результат работы", ["say", "to=place", "text=" + n["text"]],
                   ok=r"^said in the place chat", done=recover(key, True), fail=recover(key, False), night=True, quiet=True)


def request(ctx, w):
    """Only an explicit neighbour's small stone plan, never an inferred excavation."""
    if w.get("for") == ctx.id or str(w.get("for")) not in ctx.members or int(w.get("n") or 0) <= 0:
        return
    item = str(w.get("item") or "")
    if not item.startswith("dig:"):
        return
    name = item[4:].strip().removesuffix(".json")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", name):
        return
    drawn = mw.read(mw.folder(ctx.data, w["for"]) / "plans" / (name + ".json"), {})
    cells = drawn.get("dig") or drawn.get("cells") or []
    only = drawn.get("only") or "rock-"
    if not re.fullmatch(r"rock-[a-z0-9-]*", str(only)) or not 1 <= len(cells) <= 64:
        return
    if any(not isinstance(p, list) or len(p) != 3 or any(type(v) is not int for v in p) for p in cells):
        return
    if len({tuple(p) for p in cells}) != len(cells):
        return
    if any(max(p[i] for p in cells) - min(p[i] for p in cells) > 24 for i in range(3)):
        return
    if any(math.dist([p[0], p[2]], ctx.center()) > 320 for p in cells):
        return
    return {"wid": w["id"], "for": w["for"], "item": item, "name": name, "n": int(w["n"]),
            "cells": cells, "only": only, "revision": fingerprint([cells, only])}


def pending(ctx, rt):
    if not ctx.count(r"^pickaxe-(copper|tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)$") or ctx.used() >= 12:
        return
    b = load(ctx)
    for w in ctx.view.get("wants", []):
        job = request(ctx, w)
        if not job:
            continue
        job["id"] = "%s-%s" % (job["wid"], job["revision"])
        if b.get("jobs", {}).get(job["id"], {}).get("retry", 0) > time.time():
            continue
        if getattr(rt, "st", {}).get("aside", {}).get("miner-help-dig-" + job["id"], 0) > time.time():
            continue
        return job


def help_plan(ctx, rt, job):
    from routine import Deed
    import minesurvey as ms
    b = load(ctx)
    b.setdefault("jobs", {})[job["id"]] = job
    save(ctx, b)
    key = "miner-help-"
    target = job["cells"][0]
    if math.dist([ctx.pos()[0], ctx.pos()[-1]], [target[0], target[-1]]) > 6:
        yield ms.walk(ctx, key + "walk-" + job["id"], "вернуться помочь " + ctx.name(job["for"]), target,
                      fail=recover(key + "walk-" + job["id"], False))
        return
    name = "village-" + job["id"]
    mw.write(mw.folder(ctx.data, ctx.id) / "plans" / (name + ".json"), {"dig": job["cells"]})
    key += "dig-" + job["id"]
    yield Deed(key, "выкопать камень по просьбе " + ctx.name(job["for"]),
               ["dig", "plan=" + name, "only=" + job["only"], "whole=true", "pickup=true"],
               ok=r"^dug \d+ of", done=recover(key, True), fail=recover(key, False), claim=True)


def work_receipt(ctx, ident, good, msg):
    import village
    b = load(ctx)
    job = b.get("jobs", {}).get(ident)
    if not job or job.get("done"):
        return
    complete = good and re.match(r"^dug \d+ of \d+ planned blocks", msg or "") and not re.search(r"\d+ left|stopped|not dug yet", msg)
    if not complete:
        job["retry"] = time.time() + 600
        job["last"] = str(msg)[:300]
        save(ctx, b)
        news(ctx, ["help-blocked", ident], "%s, с камнем по твоему плану пока не закончил: проход или оставшиеся блоки требуют проверки. Просьба остаётся открытой, добытый камень сохраняю." % ctx.name(job["for"]))
        return
    # The plan and request may have changed while the pick was swinging or the panel restarted.
    current = next((w for w in village.view(village.load(ctx.data), bot=ctx.id)["wants"] if w["id"] == job["wid"]), None)
    actual = request(ctx, current) if current else None
    if not actual or any(actual[k] != job[k] for k in ("for", "item", "revision", "n")):
        job["done"] = "request changed"
        save(ctx, b)
        return
    village.settle_want(ctx.data, job["wid"], job["n"], by=ctx.name(ctx.id), giver=ctx.id,
                        receipt="miner-help-" + ident)
    job["done"] = time.time()
    save(ctx, b)
    news(ctx, ["help-done", ident], "%s, камень по твоему плану выкопал, можно продолжать стройку. Добытое сохраню для деревни." % ctx.name(job["for"]))


def recover(key, good):
    if key.startswith("miner-news-"):
        ident = key[len("miner-news-"):]
        def reported(rt, ctx, msg):
            b = load(ctx)
            if good and re.match(r"^said in the place chat", msg or ""):
                b["news"] = [n for n in b.get("news", []) if n["id"] != ident]
                b["sent"] = list(dict.fromkeys(b.get("sent", []) + [ident]))[-256:]
                b.pop("newsRetry", None)
            else:
                b["newsRetry"] = time.time() + 300
            save(ctx, b)
        return reported
    match = re.fullmatch(r"miner-help-(walk|dig)-(.+)", key)
    if match:
        def worked(rt, ctx, msg):
            rt.set_flag("mine-view", None)
            if match[1] == "dig" or not good:
                work_receipt(ctx, match[2], good, msg)
        return worked
