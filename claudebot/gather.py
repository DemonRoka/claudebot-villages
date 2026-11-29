"""Слово старосты всем жителям: «подойдите ко мне», «слушайте все, начало деревни будет у столбика» (13.11 «Проба»,
деревня «Зарево», староста, жители Гостомысл и Забава: «НПС не ответили старосте, хотя тот к ним обращался»).

Что случилось: на «подойдите ко мне, обсудим планы» Гостомысл ответил «наколю и приду» и не пришёл, Забава не ответила и не
пришла; на «слушайте все, …» оба агента приняли слово молча («слушаю», «запомнил») — староста не услышал ни слова.

Теперь, механикой, а не сценарием:
  1. Просьба прийти (`calls`) — дело жителя, которое код начинает сам, как начал бы он сам: тот же приказ `go <староста>`
     через `bot.py` (занятие по своей цели само вернётся после ходьбы, цель старосты — тоже). Доделывать дрова и класть их
     на склад «потом» не нужно: «приду» — это уже иду.
  2. Вслух староста слышит ОДНОГО: ближнего к нему из тех, кто его слышал (`speaker`, всё считают одинаково по состояниям
     жителей); остальные делают молча — «не слать всем» (elder-no-broadcasts) и не пять одинаковых «поняли».
  3. «Начало деревни будет у …» (`centre`) — староста говорит, где середина деревни. Ответ — команда, которую может дать
     только он, стоя на месте: `/деревня здесь [название]`; слов «запомнил» мало.
Не слышавшему (дальше слуха, ELDER_EARSHOT) слово не приходит вовсе — так задумано: Забава в 63 м не слышала «если нужна еда».
"""
import os
import re
import subprocess
import sys
import time

import geom
import jsonio

HERE = os.path.dirname(os.path.abspath(__file__))
NEAR = 6                        # м: так близко к старосте уже не идут — «подойдите» исполнено
GO_TIMEOUT = 25                 # с: приказ `go` через bot.py
STATE_FRESH = 180               # с: состояние жителя старше — его в мире нет, не слышал

_PUNCT = re.compile(r"[^\w\s]", re.U)
# Позвать, не требуя места: «подойдите», «соберитесь», «подтянитесь».
_STRONG = re.compile(r"\b(?:подойд(?:и|ите)|подходите|подтянитесь|подтягивайтесь|соберитесь|собирайтесь|сойдитесь|"
                     r"собираемся|соберемся|собрание|сход|все\s+сюда|все\s+ко\s+мне)\b")
# Позвать с местом: «идите ко мне», «приходите сюда», «бегом ко мне».
_WEAK = re.compile(r"\b(?:приди|придите|приходи|приходите|идите|иди|бегите|бегом|идемте|пойдемте|пошли)\b"
                   r"(?:\s+\w+){0,2}?\s+(?:ко\s+мне|сюда)\b")
_ONLY = re.compile(r"^\s*(?:все\s+|быстро\s+)?(?:сюда|ко\s+мне)\s*$")
# «Если нужна еда, приходите ко мне», «не подходите» — не зов.
_NOT = re.compile(r"\b(?:если|когда|как\s+только|в\s+случае|при\s+необходимости|понадоб\w*|захотите|можете)\b|"
                  r"\bне\s+(?:\w+\s+)?(?:подход\w*|приход\w*|иди\w*|подойд\w*)\b")
# «Начало деревни будет …», «здесь будет деревня», «центр деревни — у столбика».
_CENTRE = re.compile(r"\b(?:начало|центр|середина|сердце|основа)\s+(?:нашей\s+)?(?:деревни|поселения|поселка|посёлка)\b|"
                     r"\b(?:деревня|деревню|поселение)\s+(?:будет|заложим|заложу|основываем|основаем|строим)\b|"
                     r"\bздесь\s+будет\s+(?:деревня|центр|начало)\b")


# «Здесь печная», «это зона обжига», «здесь будем обжигать», «тут ямные печи» (15.11 «Проба» Зарево: староста стоял на месте и
# сказал «вот здесь, осмотрись, это печная» — Ульяна «новых ям не вижу… где твоя печная зона?»): слово о зоне обжига.
_KILN_THING = (r"(?:печн(?:ая|ую|ой|ые|ых|ым)(?:\s+(?:зона|зону|зоны|зоной|площадка|площадку|площадки|яма|ямы))?|"
               r"(?:зона|зону|зоны|зоной|место|места|площадка|площадку|площадки)\s+(?:для\s+|под\s+)?"
               r"(?:обжига|обжиг|печей|ямных\s+печей|ям\s+для\s+обжига|ям\s+под\s+печи)|"
               r"обжигов(?:ая|ую|ой)\s+(?:зона|зону|площадка|площадку)|"
               r"ямн(?:ые|ых|ым|ую)\s+печ(?:и|ей|ам|ь)|ям(?:ы|ами)?\s+для\s+обжига)")
_KILN_VERB = r"\b(?:будем|будем\s+все|будете|будут|станем|станем\s+все)\s+(?:обжигать|жечь|обжигаться)\b|\bобжигайте\b|\bобжигайтесь\b"
_KILN_HERE = (r"\b(?:здесь|тут|сюда|это|на\s+этом\s+месте|отмечаю|назначаю|обозначаю|отметь|отметьте|назначь|назначьте|"
              r"определи|определите|заведи|заведите)\b")
_KILN_PLACE = r"\b(?:здесь|тут|вот\s+здесь|вот\s+тут|тут\s+же|на\s+этом\s+месте|сюда)\b"
_KILN_NOT = r"\bне\s+(?:здесь|тут|там|надо|нужн\w*|делайте|ставьте|копайте|роем|рыть|будем|будет|будут|эта)\b|\bне\s+это\b"


def _norm(text):
    low = str(text or "").lower().replace("ё", "е")
    return " ".join(_PUNCT.sub(" ", low).split())


def calls(text):
    """The elder's line asks the residents to come to them («подойдите ко мне, обсудим планы»)."""
    t = _norm(text)
    if not t or _NOT.search(t):
        return False
    return bool(_STRONG.search(t) or _WEAK.search(t) or _ONLY.match(t))


# «Пойдём, покажу», «иди за мной», «пошли со мной»: the speaker leads, the resident goes behind (e206, 17.11 «Проба» «Зарево»:
# староста «Ульяна, пойдем покажу где торф» — «веди, я за тобой», и тело не пошло: слово «за мной» не было ходьбой).
_LEAD = re.compile(r"\b(?:пойдем|пойдемте|идем|идемте|пошли|иди|идите|ступай|ступайте|следуй|следуйте|пойдешь|давай|давайте)\b"
                   r"(?:\s+\w+){0,2}?\s+(?:за|со)\s+мной\b|"
                   r"\b(?:пойдем|пойдемте|идем|идемте|пошли)\s+(?:я\s+|мы\s+)?(?:покажу|покажем|посмотрим)\b")
# (no bare «за мной»: «долг за мной», «дрова за мной», «волк за мной гонится» are no lead)


def leads(text):
    """The line asks the resident to go behind the speaker («пойдем покажу где торф», «иди за мной»). A call to come to
    the speaker (`calls`), a «если …» and a «не иди …» are not it."""
    t = _norm(text)
    if not t or _NOT.search(t) or calls(text):
        return False
    return bool(_LEAD.search(t))


def centre(text):
    """The elder's line tells where the village's centre or beginning will be."""
    t = _norm(text)
    return bool(t and _CENTRE.search(t))


def kiln_zone(text):
    """The elder's line names the place they stand at as the village's place for pit kilns («здесь печная», «это зона
    обжига», «здесь будем обжигать»). A question («где печная зона?»), a «не здесь» and a mention without a place word
    («печная зона у нас есть») are not a naming."""
    raw = str(text or "")
    t = _norm(raw)
    if not t or "?" in raw or re.search(_KILN_NOT, t):
        return False
    if re.search(_KILN_VERB, t) and re.search(_KILN_PLACE, t):
        return True
    if re.search(_KILN_THING, t) and re.search(_KILN_HERE, t):
        return True
    return False


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _state(data, bot):
    try:
        return jsonio.read(os.path.join(data, "claudebots", str(int(bot)), "state.json"), {})
    except ValueError:
        return {}


def _dist(a, b):
    try:
        return geom.flat((float(a[0]), float(a[-1])), (float(b[0]), float(b[-1])))
    except (TypeError, ValueError, IndexError):
        return None


def listeners(data, entries, place, pos, earshot, now=None):
    """[(distance to the elder, id)] of the residents of `place` in the world within `earshot` of `pos` (where the elder
    stood at the line), nearest first. Their states, as the panel shows them."""
    import village
    now = time.time() if now is None else now
    try:
        board = village.load(data)
    except Exception:      # noqa: BLE001 — no board: no listeners
        return []
    out = []
    for b in entries:
        try:
            if place is not None and village.place_of(board, b["id"]) != place:
                continue
            st = _state(data, b["id"])
            ts = _num(st.get("ts"))
            ts = ts / 1000.0 if ts > 1e11 else ts
            bot = st.get("bot") or {}
            if not bot.get("pos") or (ts and now - ts > STATE_FRESH):
                continue
            d = _dist(bot["pos"], pos)
            if d is not None and d <= earshot:
                out.append((round(d, 1), int(b["id"])))
        except Exception:      # noqa: BLE001 — one half-written state is not a lost line
            continue
    return sorted(out)


def speaker(data, entries, place, pos, earshot, now=None):
    """The id of the one resident who answers the elder aloud: the nearest to them of those who heard; None for nobody."""
    near = listeners(data, entries, place, pos, earshot, now)
    return near[0][1] if near else None


HOLD_MIN = 10                   # мин: распорядок на паузе, пока староста собирает жителей (агент снимет раньше: routine resume)


def hold_routine(brain_dir, minutes=HOLD_MIN):
    """The resident's routine paused while the elder gathers everyone (bot.py routine pause N): it does not lead the body
    off to its chores the moment it has come (15.11 «Проба»: валундрагм came to староста's «собрание» and scattered in 20
    s). (True, text) or (False, why)."""
    path = os.path.join(brain_dir, "bot.py")
    if not os.path.exists(path):
        return False, "нет bot.py"
    try:
        r = subprocess.run([sys.executable, path, "routine", "pause", str(int(minutes)), "elder"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=GO_TIMEOUT, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as ex:
        return False, str(ex)[:120]
    return r.returncode == 0, " ".join((r.stdout or "").split())[:160]


def follow_to(brain_dir, who):
    """The walk behind the one who leads, started as the resident's own order (bot.py follow: a soul's follow ends by itself
    after ctl.FOLLOW_SOUL_MINUTES): (True, text) or (False, why). As go_to — the occupation and the routine give way."""
    path = os.path.join(brain_dir, "bot.py")
    if not os.path.exists(path):
        return False, "нет bot.py"
    try:
        r = subprocess.run([sys.executable, path, "follow", str(who)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=GO_TIMEOUT, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as ex:
        return False, str(ex)[:120]
    out = " ".join((r.stdout or "").split())[:240]
    return r.returncode == 0, out


def go_to(brain_dir, who):
    """The walk to the elder, started as the resident's own order (bot.py go): (True, text) or (False, why). The order
    goes through the wrapper, so the occupation and the routine give way to it and take the work up again after
    (occupation.body_order, the routine's «agent above the routine»)."""
    path = os.path.join(brain_dir, "bot.py")
    if not os.path.exists(path):
        return False, "нет bot.py"
    try:
        r = subprocess.run([sys.executable, path, "go", str(who)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=GO_TIMEOUT, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as ex:
        return False, str(ex)[:120]
    out = " ".join((r.stdout or "").split())[:240]
    return r.returncode == 0, out
