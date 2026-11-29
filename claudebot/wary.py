"""Настороженные жители — переключатель сервера (26.11, владелец для «Пробы»: «чтобы НПС были более обособленные, не
такие дружелюбные, и просто так не соглашались на всё, что им будут приказывать игроки, а если те слишком сильно понизят
с кем-то репутацию, НПС могут и атаковать их»).

Один файл на сервер: claudebots/wary.json (`{"on": true}`; пустой файл — тоже «вкл»; числа порогов — там же, их читает мод,
src/Wary.cs). Нет файла или "on": false — всё как прежде, ни одна ветка ниже ничего не меняет.

Включено:
- промпты (SOUL.md, AGENT.md) берут строки `<!--настороже-->…<!--/настороже-->` вместо `<!--открыто-->…<!--/открыто-->`
  (blocks): к чужим сдержанно, просьба игрока — не приказ, решает житель — по своим целям, нуждам деревни, мнению о
  человеке и тому, что получит взамен;
- строка игрока в ходе души несёт, как житель и деревня к нему относятся (standing_words, scene._chat_words);
- у каждого жителя черта «к чужим» (traits.with_wary: недоверчивый, настороженный, радушный), своя: кто нелюдимее, кто
  радушнее — и у новых, и у тех, кто жил до включения;
- проверка дел (deedcheck.capture) не записывает просьбу игрока долгом жителя: житель отвечает только за то, что сам
  обещал (его слова ловит speechcheck);
- неоплата по прайсу снижает и число отношения в моде (pricelist._debt → приказ rep).
Тело (бой, кражи, общая репутация деревни, остывание) — src/Wary.cs.

    python claudebot/wary.py [--data DIR] on|off|status
"""
import json
import jsonio
import os
import re
import sys
import threading
import time

FILE = "wary.json"
BLOCK = re.compile(r"<!--(открыто|настороже)-->\n?(.*?)<!--/\1-->\n?", re.S)

# The mod's own levels (Deals.cs RepLevel), the same words.
LEVELS = ((-60, "враждебное"), (-20, "неприязненное"), (20, "ровное"), (60, "дружеское"))

_LOCK = threading.Lock()
_CACHE = {}                 # data -> (read at, rules or None)


def path(data):
    return os.path.join(data, "claudebots", FILE)


def rules(data, now=None):
    """The switch's file as a dict when on, None when off (no file, "on": false, unreadable). Read again every 5 s."""
    if not data:
        return None
    now = time.time() if now is None else now
    with _LOCK:
        got = _CACHE.get(data)
        if got and now - got[0] < 5:
            return got[1]
    val = None
    p = path(data)
    try:
        with open(p, encoding="utf-8") as f:
            text = f.read().strip()
        o = json.loads(text) if text else {}
        if not isinstance(o, dict):
            o = {}
        val = o if o.get("on", True) not in (False, 0, "false", "off", "0") else None
    except (OSError, ValueError):
        val = None
    with _LOCK:
        _CACHE[data] = (now, val)
    return val


def on(data):
    return rules(data) is not None


def forget():
    with _LOCK:
        _CACHE.clear()


def set_flag(data, flag):
    """Switch the server's wary residents on or off (keeps the numbers set in the file)."""
    p = path(data)
    o = jsonio.read(p, {}, kind=dict)
    o["on"] = bool(flag)
    jsonio.write(p, o, indent=1)
    forget()
    return o


def blocks(text, wary):
    """A template with its «настороже» words when the server's residents are wary, its «открыто» words else — the other
    kind dropped, the marks gone (inline: the text round them is kept as it stands)."""
    return BLOCK.sub(lambda m: m.group(2) if (m.group(1) == "настороже") == bool(wary) else "", text)


def level(v):
    """The mod's word for a standing (Deals.cs RepLevel)."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "ровное"
    for top, word in LEVELS:
        if v <= top if top < 0 else v < top:
            return word
    return "близкое"


def standing_words(e):
    """For a player's chat line in a wary village (the mod marks it "wary", with rep and villageRep): how this resident and
    its village stand with him, in words, and what that allows — "" for any other line."""
    if not e.get("wary") or e.get("fromBot") or e.get("via") == "panel":
        return ""
    own, vil = e.get("rep"), e.get("villageRep")
    try:
        own = float(own) if own is not None else 0.0
        vil = float(vil) if vil is not None else own
    except (TypeError, ValueError):
        return ""
    low = min(own, vil)
    words = "ты к нему: %s (%+d)" % (level(own), round(own))
    if round(vil) != round(own):
        words += ", деревня о нём: %s (%+d)" % (level(vil), round(vil))
    if low <= -20:
        words += " — не обязан(а) ничего для него делать; можешь прогнать"
    elif low < 20:
        words += " — чужой: просьба не приказ, берись только за своё или за плату"
    else:
        words += " — свой человек: помочь можно, если не в ущерб своему"
    return words


UNPAID = -5                 # a sale by the price list not paid for (pricelist._debt): the mod's standing (≤5 an order)


def send_rep(data, bot, player, delta, why):
    """An instant «rep» order to the mod (Deals.cs RepOrder: ≤5 at a time, 15 a day): the standing moves by delta. True
    when written."""
    if not player or not delta:
        return False
    folder = os.path.join(data, "claudebots", str(int(bot)), "in")
    ms = int(time.time() * 1000)
    oid = "w%d%d" % (ms % 100000000, os.getpid() % 10)
    jsonio.write(os.path.join(folder, "%d-%s.json" % (ms, oid)),
                 {"id": oid, "do": "rep", "player": str(player), "delta": max(-5, min(5, float(delta))), "why": why})
    return True


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    data = os.environ.get("VS_DATA") or os.path.join(os.environ.get("APPDATA", ""), "VintagestoryData")
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    cmd = argv[0] if argv else "status"
    if cmd in ("on", "off"):
        o = set_flag(data, cmd == "on")
        print("%s: %s" % (path(data), json.dumps(o, ensure_ascii=False)))
    else:
        r = rules(data)
        print("%s: %s" % (path(data), "вкл " + json.dumps(r, ensure_ascii=False) if r is not None else "выкл"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
