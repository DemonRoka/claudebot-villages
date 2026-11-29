"""«В деревне всё общее» — настройка деревни (Железный Брод №24, 31.10: «давай сделаем так что в деревне все
общее, это сейчас упрощение, но оно сильно ускорит их прогресс, так как не будет кучи проблем с тем что кому должен. будем
считать что пока что у них "комунизм"»).

Why: on the «Брод» stand ~57 % of the residents' lines were about mine and yours, debts and «сверки» (475 of 835); on 31.10
Тихомир gave Мирослав the copper pickaxe «по записи, она твоя» in the middle of his own goal, and the goal stopped. The
ledger they kept came from the body's own words: «дал(а) мне дрова» ×50 in «Люди», «От Тихомира получено», «тело по
занятию» under every move of the routine, (твоё)/(Тихомира) on the chests.

Since 24.11 («Тест-100», the owner) every village is so by default; `common: false` in its record (village.json →
villages[i].common) switches it off. Inside such a village:
- ownership.owner_of: the members' chests, claimed corners and the village's ground are the village's commons
  («общее»), not someone's; only a bed stays its sleeper's. `моё` names nothing its own, `чьё` says «всё общее».
- social.py: a gift between its residents moves no opinion and its words are «передал(а) — для дела»; opinions.py hides
  the old «дал(а) мне …» of its residents and takes no «взял / должен / не вернул» about them.
- brains.py: the routine's moves read «для дела, всё общее», not «тело по занятию»; SOUL.md gets RULE ({commune});
  the squeeze of its memory lets the old accounts go; village.soul_line says it.
Off (or no flag): everything as before. Players' things stay the players'.

    python claudebot/commune.py [--data DIR] on|off|status [village id]
"""
import jsonio
import os
import re
import sys

FLAG = "common"
ON_WORDS = ("on", "true", "1", "да", "yes")
OFF_WORDS = ("off", "false", "0", "нет", "no")
# Every village, unless its record says off (24.11 «Тест-100», the owner: «давай сделаем все вещи в общие общими, потому
# что сейчас слишком много разговоров о возврате долга, что кому должен и прочее»): a flag only switches it OFF.
DEFAULT_ON = True

RULE = ("- **В твоей деревне всё общее** (так решили в деревне — пока): склады, сумки, инструменты, формы, тигли, руда, "
        "еда — не чьи-то, а для дела. Не веди учёта, кто что взял и кто кому должен; сверок не устраивай, «по записи» вещи не "
        "отдавай и не требуй. Вещь бери, если нужна для дела, и клади на склад, когда не нужна; нужна соседу для его дела — "
        "отдай без счёта. Тело взяло или отдало по занятию — это тоже для дела, не твой долг и не чужой. Сказанное ниже о "
        "своём и чужом — только о чужих деревнях и игроках; своя у тебя только постель.\n")

SQUEEZE = ("В деревне всё общее: кто что взял, кто кому должен и что «по записи» — не пиши; старые счёты и сверки "
           "отпусти. Дело, которое делаешь для других, — это «Сейчас и замыслы».")


def is_on(v):
    """All is common in this village: by default (DEFAULT_ON), unless its record says off (`common: false`)."""
    if not isinstance(v, dict):
        return False
    word = str(v.get(FLAG) if v.get(FLAG) is not None else "").strip().lower()
    if word in OFF_WORDS:
        return False
    return DEFAULT_ON or word in ON_WORDS


def _board(data):
    """The board (cached, as ownership reads it); a board given is used as it is."""
    if isinstance(data, dict):
        return data
    import ownership
    return ownership._board(data)


def village_on(data, vid):
    """The village vid has everything common."""
    if vid is None:
        return False
    b = _board(data)
    return any(is_on(v) for v in b.get("villages") or [] if str(v.get("id")) == str(vid))


def member_vid(data, key, b=None):
    """The village id of resident key when everything is common there, else None."""
    b = b or _board(data)
    m = (b.get("members") or {}).get(str(key)) or {}
    vid = m.get("village") if isinstance(m, dict) else None
    if vid is None or m.get("left"):
        return None
    return vid if village_on(b, vid) else None


def same(data, a, b_key, b=None):
    """a and b_key live in the same village, and everything is common there."""
    b = b or _board(data)
    va = member_vid(data, a, b)
    return va is not None and str(va) == str(member_vid(data, b_key, b))


def rule_for(data, bid):
    """SOUL.md's {commune}: the rule for a resident of such a village, else ""."""
    try:
        return RULE if member_vid(data, bid) is not None else ""
    except Exception:      # noqa: BLE001 — the prompt is built without it rather than not at all
        return ""


# ---- its old memory of accounts with its neighbours (24.11 «Тест-100»: «Лисьи шкуры (три) держу: одну Бояну, если придёт,
# иначе верну Акиму», «Акиму — шкуру верну или отдам Бояну») — no longer holding, as a promise let go (relhint.memory_lines) ----

DEBT_RX = re.compile(r"(?<![а-яё])(?:долг\w*|должен|должна|должны|задолж\w*|верн[уиёе]\w*|возвра\w*|одолж\w*|по записи|"
                     r"сверк\w*|чь[ияеё](?![а-яё])|чей(?![а-яё])|не тво\w*|не мо[йяеё]\w*|взял[аи]? у|брал[аи]? у)", re.I)
SHOWN = 3                   # turns a wording of its memory is shown so


def _neighbours(data, bid):
    """{name: id} of the other residents (its own village's and the others': between residents there are no debts either —
    the owner's 24.11), when everything is common in its village; {} else."""
    try:
        import village
        if member_vid(data, bid) is None:
            return {}
        return {n: int(k) for k, n in village.bot_names(data).items() if str(k) != str(bid) and n and str(k).isdigit()}
    except Exception:      # noqa: BLE001
        return {}


def resident_pair(data, bid, other):
    """bid lives where everything is common and `other` is another resident (any village): between them nobody owes."""
    try:
        import village
        return member_vid(data, bid) is not None and str(other) in village.bot_names(data) and str(other) != str(bid)
    except Exception:      # noqa: BLE001
        return False


def _named(text, names):
    low = text.lower().replace("ё", "е")
    for name in names:
        n = str(name).lower().replace("ё", "е")
        stem = n[:-1] if n[-1:] in "аяьй" else n
        if len(stem) >= 3 and re.search(r"(?<![а-яё])%s[а-яё]{0,3}(?![а-яё])" % re.escape(stem), low):
            return True
    return False


def debt_quotes(data, bid, memory=None):
    """The bits of its memory (memory.md) on accounts with the residents of its own village — whose a thing is, who owes,
    what to give back — at most 3; [] when its village is not common."""
    names = _neighbours(data, bid)
    if not names:
        return []
    if memory is None:
        try:
            with open(os.path.join(data, "claudebots", str(bid), "brain", "memory.md"), encoding="utf-8") as f:
                memory = f.read()
        except OSError:
            return []
    out = []
    for s in re.split(r"(?<=[.!?…;])\s+|\n", str(memory).replace("**", "")):
        s = s.strip(" -—*\t")
        if s and DEBT_RX.search(s) and _named(s, names) and s[:200] not in out:
            out.append(s[:200])
    return out[:3]


def memory_lines(data, bid):
    """For the top of the turn: its memory still keeps accounts with its neighbours — that holds no more (SHOWN turns for
    one wording of the memory), as relhint does for a promise let go."""
    quotes = debt_quotes(data, bid)
    if not quotes:
        return []
    import hashlib
    import json
    sig = hashlib.md5("\n".join(quotes).encode("utf-8")).hexdigest()[:12]
    p = os.path.join(data, "claudebots", str(bid), "brain", "commune-shown.json")
    rec = jsonio.read(p, {}, kind=dict)
    n = int(rec.get("n") or 0) if rec.get("sig") == sig else 0
    if n >= SHOWN:
        return []
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"sig": sig, "n": n + 1}, f)
    except OSError:
        pass
    return ["В твоей памяти: %s. Это больше не держит: в деревне всё общее, и между жителями долгов нет — никто никому "
            "не должен, возвращать и сверять нечего; вещь отдают, когда она нужна соседу для дела. При сжатии памяти не "
            "переноси."
            % "; ".join("«%s»" % q for q in quotes)]


def set_flag(data, vid, on):
    """village.json → villages[vid].common true|false; returns the words."""
    import village

    def fn(b):
        v = village.village_of(b, int(vid))
        if v is None:
            return "нет деревни %s" % vid
        if on:
            v[FLAG] = True
        else:
            v[FLAG] = False             # (off must be said: on is the default — DEFAULT_ON)
        return "деревня «%s»: всё общее — %s" % (v.get("name"), "включено" if on else "выключено")
    return village._change(data, fn)          # (the readers' caches go by the file's time: seen at once)


def main(argv):
    data = None
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    if data:
        os.environ["CLAUDEBOT_DATA"] = data
    import ctl
    data = data or ctl.data_path()
    if not argv or argv[0] not in ("on", "off", "status"):
        print(__doc__.strip().splitlines()[-1].strip())
        return 1
    import village
    b = village.load(data)
    vids = [int(argv[1])] if len(argv) > 1 else [v["id"] for v in b.get("villages") or []]
    if argv[0] != "status" and len(argv) < 2:
        print("какой деревне? %s %s <id деревни>" % (os.path.basename(__file__), argv[0]))
        return 1
    for vid in vids:
        if argv[0] == "status":
            v = village.village_of(b, vid) or {}
            print("%s (%s): всё общее — %s" % (v.get("name"), vid, "да" if is_on(v) else "нет"))
        else:
            print(set_flag(data, vid, argv[0] == "on"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
