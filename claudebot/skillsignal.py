"""Сигналы деревцев душе — «можно / почти / нужно» (Пакет З, eng-uroki 23.10; docs/skill-trees.md §4.1). 23.10:
деревца, «которые сможет дёргать сам агент: когда дерево даст ему сигнал о доступности, или агент сам найдёт дерево».

lines(data, bot) → at most MAX lines of facts for the soul's turn (brains._soul_prompt, the section «умения», sent when
it changed), no templated advice:
  можно  — a tree tied to the moment that is one or two steps off (raw meat in the bag: «жареное»; no knife while there
           is flint and a stick: «нож»…), its words of skilltree.ready;
  почти  — the same, a way known, more steps;
  нужно  — what the village asks: a neighbour's want on the board, the board's open needs, the common stock short
           (commonboard), food for under FOOD_DAYS days (foodbudget);
  развилка — the think tree's forks (thinktree.py, «спросить»), which a soul no longer is woken by: their words here.
Worked out again at most every EVERY seconds, or when its bag changed.
"""
import hashlib
import re
import time

import thresholds

MAX = 5
EVERY = 180
FOOD_DAYS = thresholds.FOOD_DAYS_SIGNAL     # 3.0 = foodbudget ALARM_DAYS (was 2.0 before 28.11)
SHORT = 0.3                 # the common stock under this share of its mark: «нужно»
_cache = {}


def _ctx(data, bot):
    import ctl
    import routine
    ctx = routine.Ctx(data, int(bot), ctl.bots_list())
    ctx.rt = None
    return ctx


def _bag_sig(ctx):
    try:
        bag = (ctx.body() or {}).get("bag") or []
        return hashlib.md5(repr(sorted((str(s.get("code")), s.get("n")) for s in bag if isinstance(s, dict))).encode()).hexdigest()
    except Exception:      # noqa: BLE001
        return ""


def moment_trees(ctx):
    """The trees tied to this moment: what its bag and its want say it could use now."""
    import routine
    out = []
    raw = ctx.count(routine.RAW_MEAT) or ctx.count(routine.ROOTS)
    if raw:
        out += ["жареное", "огонь"]
    if not ctx.has("knife"):
        out.append("нож")
    if not ctx.count(r"^firestarter"):
        out.append("огниво")
    if raw and ctx.count(r"^firewood") < 4:
        out.append("дрова")
    if not ctx.count(r"^fishingpole-"):
        out.append("удочка")
    return out


def short(ctx, tid, rt=None):
    """A tree in a few words of fact: «нож — не хватает: кремень 0 из 2», «огниво — всё есть (сделать)»."""
    import skilltree
    p = skilltree.ready(ctx, tid, 1, rt)
    lack = []
    for mid, k, h in p["missing"][1:]:
        mt = skilltree.TREES.get(mid)
        lack.append("%s %s" % (mt.title if mt else mid, "нет" if mt and mt.state else "%d из %d" % (h, k)))
    lack = list(dict.fromkeys(lack))
    return "%s — %s" % (tid, ("не хватает: " + ", ".join(lack[:3])) if lack else "всё есть (%s)" % (p["way"] or "шаг"))


def can(ctx, rt=None):
    """[(mark, words)] of the moment's trees: «можно» (≤ 2 steps), «почти» (a way, more steps); «далеко» left out."""
    import skilltree
    out = []
    for tid, mark, _ in skilltree.signal(ctx, moment_trees(ctx), rt):
        if mark in ("можно", "почти"):
            out.append((mark, short(ctx, tid, rt)))
    return out


def _ru(code):
    try:
        import scene
        name = scene.ru_name(code, "item")
        return str(code) if name in ("вещь", "что-то", "") else name     # (a word the game has not: its code)
    except Exception:      # noqa: BLE001
        return str(code)


def need(ctx):
    """[words] of what the village asks for now."""
    out = []
    me = ctx.id
    view = getattr(ctx, "view", None) or {}
    for w in view.get("wants") or []:
        if w.get("for") != me:
            out.append("%s просит %s ×%s" % (w.get("name") or w.get("for"), _ru(w.get("item")), w.get("n")))
    v = getattr(ctx, "v", None) or {}
    for x in [x for x in v.get("needs") or [] if not x.get("done")][-2:]:
        out.append("на доске деревни нужно: %s" % " ".join(str(x.get("what") or "").split())[:80])
    if getattr(ctx, "vid", None) is not None:
        try:
            import commonboard
            days = commonboard.food_days(ctx)
            if days is not None and days < FOOD_DAYS:
                out.insert(0, "еды у деревни почти нет (меньше чем на 0,1 дня)" if days < 0.1
                           else "еды у деревни на %s дня" % ("%.1f" % days).replace(".", ","))
        except Exception:      # noqa: BLE001
            pass
        try:
            import commonboard
            for share, item, words in commonboard.order(ctx):
                if item in ("fish", "hunt", "ore"):
                    continue
                if share < SHORT:
                    out.append("в запасе деревни мало: %s (%d %% нужного)" % (words, int(share * 100)))
        except Exception:      # noqa: BLE001
            pass
    return out


def forks(data, bot):
    """The think tree's forks a soul is not woken by any more («спросить»): their words, without marking them asked."""
    try:
        import thinktree
        found = [(c["title"], f.text) for c, f in thinktree.evaluate(data, bot, dry=True) if c["react"] == "ask"]
    except Exception:      # noqa: BLE001
        return []
    out, seen = [], set()
    for title, text in found:              # two forks of one request on the board («просьба #18»): one line
        m = re.search(r"#\d+", text or "")
        key = m.group(0) if m else text
        if key in seen:
            continue
        seen.add(key)
        out.append("%s: %s" % (title, text))
    return out


def lines(data, bot, now=None, rt=None):
    """The section «умения» of a soul's turn: at most MAX lines, facts only."""
    now = time.time() if now is None else now
    try:
        ctx = _ctx(data, bot)
    except Exception:      # noqa: BLE001
        return []
    sig = _bag_sig(ctx)
    hit = _cache.get(str(bot))
    if hit and hit[1] == sig and now - hit[0] < EVERY:
        return hit[2]
    out = []
    marks = can(ctx, rt)
    for mark in ("можно", "почти"):
        got = [w for m, w in marks if m == mark]
        if got:
            out.append("%s — %s" % ("можно сейчас" if mark == "можно" else "почти", "; ".join(got[:2])))
    nd = need(ctx)
    if nd:
        out.append("нужно — " + "; ".join(nd[:3]))
    for f in forks(data, bot)[:2]:
        out.append("развилка — " + f)
    out = out[:MAX]
    _cache[str(bot)] = (now, sig, out)
    return out
