"""Ready-made skills for the bots' brains: one command does a whole errand (a chain of the mod's orders run as one job,
`seq`), so a small agent makes one call instead of ten and reads one short line back.

  python bot.py <skill> [words] [key=value ...]     (bot.py is ctl.py for one bot; a Claude session: ctl.py --bot N <skill>)
  python bot.py skills                               all skills, a line each
  python bot.py help <skill or order>                how to use it

A skill that takes time answers at once ("начато ...") and its result comes later as one event: the end of the chain.
Named places (go, road, restock...): home / дом, store / склад [N], plot / участок [N], center / центр, a player's name,
or x,z / x,y,z.
"""
import json
import math
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import geom  # noqa: E402
import items  # noqa: E402
import jsonio  # noqa: E402
import village  # noqa: E402
import roads  # noqa: E402
import layable  # noqa: E402


# The parts of this module (claudebot/macros_parts/*.py): executed, in this order, into this very namespace, so every
# function still lives in the module `macros` (tests patch macros.X, other modules call macros.X). Each part holds
# one topic; none is importable alone. SOURCE_FILES: macros.py and its parts, for whatever reads the source as text.
PARTS = ("base", "travel", "shed", "ground", "cook", "stores", "build", "craft")
SOURCE_FILES = (os.path.abspath(__file__),) + tuple(os.path.join(HERE, "macros_parts", p + ".py") for p in PARTS)


def _load_parts():
    doc = __doc__                      # the part's own docstring would replace the module's when exec'd
    for path in SOURCE_FILES[1:]:
        with open(path, encoding="utf-8") as f:
            exec(compile(f.read(), path, "exec"), globals())
    globals()["__doc__"] = doc


_load_parts()


# ---- run ----

def run(verb, argv):
    """A skill by name; True if it was one (False: not a skill, let ctl.py treat it as an order)."""
    sk = names().get(verb)
    if not sk:
        return False
    words, kv = parse(argv)
    queue = bool(kv.pop("queue", False))
    try:
        import capabilities
        why = capabilities.unavailable(verb, state())
        if why:
            raise Fail(why)
        order = sk[4](words, kv)
        if isinstance(order, dict):
            if queue:
                order["queue"] = True
            start(order, order.get("label") or verb)
        elif isinstance(order, str) and order.strip():
            # A skill that answers in words (19.11: `construct woodshed` filed the architect's request — or, dry, said how
            # — and the words were dropped here; Забава ran it twice, saw nothing and waited for a plan that never came).
            print(order)
    except (Fail, ctl.Refused) as e:
        print("нельзя: %s" % e)
    except Exception as e:  # noqa: BLE001 — as handles.run: the caller gets the error's own line, the trace stays with the admin
        # 19.10 (e370) the routine's «не вышло» showed only «Traceback (most recent call last): File … ctl.py line 890»
        import traceback
        try:
            with open(os.path.join(os.path.dirname(ctl.bot_path("state")), "macros-error.txt"), "a", encoding="utf-8") as f:
                f.write("%s %s %s\n%s\n" % (time.strftime("%d.%m %H:%M:%S"), verb, argv, traceback.format_exc()))
        except OSError:
            pass
        print("нельзя: ошибка в умении %s — %s: %s (стек в macros-error.txt)" % (verb, type(e).__name__, str(e)[:200]))
    return True


def index(snapshot=None):
    """The skills as compact lines for the agent's instructions."""
    by_cat = {}
    for name, args, summary, cat, _ in SKILLS:
        if snapshot is not None:
            import capabilities
            if not capabilities.supported(name, snapshot):
                continue
        by_cat.setdefault(cat, []).append("`%s%s` — %s" % (name, " " + args if args else "", summary))
    return "\n".join("- **%s**: %s" % (cat, "; ".join(by_cat[cat])) for cat in CATS if cat in by_cat)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "index":
        print(index())
    else:
        run(sys.argv[1] if len(sys.argv) > 1 else "skills", sys.argv[2:])
