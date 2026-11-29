"""The vein's plan in words and the hand on it (veinjob.py, veinplan.py; 22.10, e456)."""
import re
import time

import ctl
import veinjob
from handles import handle, data, me, Fail


@handle("жила", "[план N | пауза | дальше | стоп | начать [x,y,z] | склад [x,y,z ...|нет]]",
        "план выработки жилы: что сделано, что дальше; пауза и стоп", aliases=("vein-plan",))
def vein_plan(words, kv):
    """Жилу целиком читает и копает по плану код: он начинается сам, когда видишь руду (и по `vein`). Без слов — план
    и ход работы; «план 40» — шаги с 40-го; «пауза» — тело снова твоё (план ждёт); «дальше» — продолжить; «стоп» —
    бросить план; «начать x,y,z» — начать с этого блока руды; «склад x,y,z x,y,z» — сундуки разгрузки добычи (без них —
    склады посёлка, storeall), «склад нет» — забыть их."""
    d, bot = data(), me()["id"]
    if not words:
        return veinjob.status(d, bot)
    act = words[0]
    if act == "план":
        n = int(words[1]) if len(words) > 1 and words[1].isdigit() else 1
        return veinjob.status(d, bot, first=n, n=30)
    if act == "пауза":
        job = veinjob.read_job(d, bot)
        if not job or job.get("phase") not in veinjob.LIVE:
            raise Fail("план жилы не ведётся")
        veinjob.set_phase(d, bot, "paused", "пауза: %s" % (" ".join(words[1:]) or "агент"))
        _stop_body()
        return "план жилы на паузе, тело твоё; «жила дальше» — продолжить с того же шага"
    if act == "дальше":
        job = veinjob.read_job(d, bot)
        if not job or not job.get("vein"):
            raise Fail("продолжать нечего: плана нет")
        if job.get("phase") in veinjob.LIVE:
            return "план и так ведётся (%s)" % job["phase"]
        if job.get("phase") == "done":
            # A vein worked out: «дальше» is the blocks it left, planned anew from other places (not the old plan's end
            # again — 18.11 e220 «Проба» Гостомысл: «жила дальше» finished it once more, the same sum in the chat, three
            # times in 8 minutes, the three blocks never tried).
            import veinplan
            vein = veinplan.load(d, job["vein"]) or {}
            left = veinjob.left_to_try(vein)
            if not left:
                plan = vein.get("plan") or {}
                gave = [x for x in plan.get("left") or [] if x.get("gaveUp")]
                raise Fail("жила уже выбрана по плану%s; продолжать нечего. Другая руда — `vein at=x,y,z` у неё или "
                           "разведка щупом" % (
                               ": не взято %d — %s" % (len(gave), gave[0]["why"]) if gave else ""))

            def fn(j):
                j["phase"] = "dig"
                j["replan"] = True
                j["gleaned"] = False
                j.setdefault("log", []).append([round(time.time()), "продолжено: оставленное заново"])
                del j["log"][:-40]
            veinjob.update(d, bot, fn)
            return ("жила была выбрана, оставлено %d блоков руды: план для них заново, с других мест, откуда тело "
                    "ещё не пробовало (или прокопав к ним ход)" % len(left))
        veinjob.set_phase(d, bot, "dig", "продолжено")
        return "продолжаю план жилы с шага %d" % (int(job.get("next") or 0) + 1)
    if act == "стоп":
        job = veinjob.read_job(d, bot)
        if not job or job.get("phase") not in veinjob.LIVE + ("paused",):
            raise Fail("план жилы не ведётся")
        veinjob.set_phase(d, bot, "stopped", "стоп: %s" % (" ".join(words[1:]) or "агент"))
        _stop_body()
        return "план жилы брошен; сам план остался в «Мир → Карта → Руды»"
    if act == "начать":
        seed = None
        if len(words) > 1:
            try:
                seed = [int(v) for v in re.split(r"[ ,]+", words[1])][:3]
            except ValueError:
                raise Fail("начать x,y,z — блок руды")
        return veinjob.start(d, bot, seed, "агент: жила начать", "agent")
    if act == "склад":
        if len(words) == 1:
            ch = veinjob.chests_of(d, bot)
            return ("сундуки разгрузки: " + "; ".join(" ".join(map(str, c)) for c in ch)) if ch else                 "сундуков разгрузки нет: добыча идёт по складам посёлка (storeall)"
        if words[1] == "нет":
            veinjob.set_chests(d, bot, [])
            return "сундуки разгрузки забыты: добыча — по складам посёлка"
        try:
            ch = [[int(v) for v in re.split(r"[ ,]+", w)][:3] for w in words[1:]]
        except ValueError:
            raise Fail("склад x,y,z [x,y,z …] — сундуки, куда сгружать добычу жилы")
        veinjob.set_chests(d, bot, ch)
        return "сундуки разгрузки: %s — туда несу добычу жилы" % "; ".join(" ".join(map(str, c)) for c in ch)
    raise Fail("жила [план N | пауза | дальше | стоп | начать x,y,z | склад x,y,z…]")


def _stop_body():
    try:
        ctl.send({"do": "stop"})
    except Exception:      # noqa: BLE001 — the plan's thread stops at its next look all the same
        pass
