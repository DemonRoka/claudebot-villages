"""Сырьё для `дело` из земли (Пакет Ж деревцев умений, docs/skill-trees.md §8 п. 5; docs/skills/chains-existing.md §1.4:
«сырьё из земли (копать глину, рубить, косить) здесь не добывается» — дело с нехваткой сырого листа только вешало
просьбу на доску и ждало).

workplan_runtime.prepare зовёт order(): когда листа нет ни в сумке, ни на складе, ни в бочке, ни в печи, ни на земле
рядом — способ добыть его, как его добывает распорядок: деревце-лист пакета Е (`skilltree.leaf`), если есть, иначе
`routine.gather` (рубка — топором, трава — ножом или косой, кремень, камни, глина — лопатой, палки, корни). Приказ мода
из умения считается в отдельном процессе (умения Python читают «кто я» из общих переменных — в службе их делят все
жители), без отправки; дело ставит его своим шагом с проверкой «собрано» (workplan_runtime.satisfied: кончился done и
вещи прибавилось, или это был переход к месту). Две неудачи сбора одного листа за полчаса — дальше, как раньше, просьба
на доску.

    order(data, bot, item, n, plan) → (order, walk) или (None, причина)
    python leafgather.py --order <bot> <argv…>      (печатает JSON приказа; для order())
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FAILS, FAIL_WINDOW = 2, 1800
RT = {}                     # bot -> its Routine, set by workplan_runtime.tick (the plan runs in the brain's own loop)
WALKS = ("goto", "travel", "go", "scout")


def _code(item):
    """The plain code of a step's need («=log-placed-oak-ud», «stick|…», «clay-»)."""
    return str(item).split("|")[0].lstrip("=").rstrip("-")


def failed(plan, item):
    """A gathering of this leaf that came to nothing: counted (FAILS within FAIL_WINDOW — then the board)."""
    rec = plan.setdefault("gatherFail", {}).get(item) or [0, 0]
    now = time.time()
    n = rec[0] + 1 if now - rec[1] < FAIL_WINDOW else 1
    plan["gatherFail"][item] = [n, round(now, 1)]


def given_up(plan, item):
    rec = (plan.get("gatherFail") or {}).get(item)
    return bool(rec and rec[0] >= FAILS and time.time() - rec[1] < FAIL_WINDOW)


def deed(data, bot, item, n):
    """The deed that would get the leaf from the land (a small tree of Пакет Е, else the routine's gather), or None."""
    import ctl
    import routine
    ctx = routine.Ctx(data, bot, ctl.bots_list())
    ctx.rt = RT.get(str(bot))               # its routine: what it set aside (skilltree.run, routine.gather's flags)
    code = _code(item)
    try:
        import skilltree
        d = skilltree.leaf(ctx, code, n)
        if d is not None:
            return d
    except (ImportError, AttributeError):
        pass
    except Exception:      # noqa: BLE001 — a broken small tree: the routine's own way
        pass
    try:
        d = routine.gather(ctx, code, n)
    except Exception:      # noqa: BLE001
        d = None
    if d is not None and (d.argv or [""])[0] in ("take", "restock"):
        return None                         # from a store: the plan's own take did not find it — no second look
    return d


def order(data, bot, item, n, plan):
    """(the mod's order to get the leaf, whether it is only a walk to it) — or (None, why not)."""
    if given_up(plan, item):
        return None, "сбор %s дважды не вышел за полчаса" % _code(item)
    d = deed(data, bot, item, n)
    if d is None or not d.argv:
        return None, "не знаю, как добыть %s отсюда" % _code(item)
    o = order_of(data, bot, d.argv)
    if not isinstance(o, dict) or not o.get("do"):
        return None, "сбор %s сейчас не начать" % _code(item)
    o.setdefault("label", d.label)
    return o, o.get("do") in WALKS


def order_of(data, bot, argv):
    """The order `python bot.py <argv>` would send, counted in a process of its own; None when it would not go."""
    env = dict(os.environ, CLAUDEBOT_DATA=data, CLAUDEBOT_BOT=str(bot))
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "leafgather.py"), "--order", str(bot)] + [str(a) for a in argv],
                           capture_output=True, text=True, encoding="utf-8", timeout=30, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in reversed((r.stdout or "").splitlines()):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                return None
    return None


def _main(argv):
    sys.path.insert(0, HERE)
    import ctl
    ctl.selected_bot = argv[0]
    words = argv[1:]
    if not words:
        return 1
    if words[0] == "raw":
        print(json.dumps(json.loads(words[1]), ensure_ascii=False))
        return 0
    import macros
    sk = macros.names().get(words[0])
    if sk:
        w, kv = macros.parse(words[1:])
        try:
            o = sk[4](w, kv)
        except Exception as e:      # noqa: BLE001 (macros.Fail: «нельзя: …»)
            print("нельзя: %s" % e)
            return 2
        if isinstance(o, dict):
            print(json.dumps(o, ensure_ascii=False))
        return 0
    o = {"do": words[0]}
    rest = []
    for a in words[1:]:
        if "=" in a and a.split("=", 1)[0].isidentifier():
            k, v = a.split("=", 1)
            o[k] = ctl.convert(v)
        else:
            rest.append(a)
    if rest:
        o["text"] = " ".join(rest)
    print(json.dumps(o, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--order":
        sys.exit(_main(sys.argv[2:]))
    print(__doc__)
