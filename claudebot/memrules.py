"""Prohibitions and waits in a resident's memory die with their reason (22.11, docs/audit-2026-11-22.md 5.4, A4).

The case: «медь без слова старосты не трогаю» lived in memory.md from 18.11 to 21.11 through every squeeze, though on
20.11 the elder's «решайте сами, моего слова не ждите» had reached the resident: a prohibition reads like a rule and is
copied, the permission that ends it reads like news and is not.

No model call. WHAT may be lifted (waits) — and when the code cannot tell, nothing is:
- never a sentence with a mark of whose the thing is («не моё», «его сундук», «для <имя>», «сундук <имя>», a house, a
  bed, a roof, a chest): someone's thing stays theirs, whoever is away (_owned);
- never a story or a question: «не трогал», «просила не трогать», «жду, что он скажет, где она»;
- an explicit wait for a word or a person: «жду слова / разрешения <имя>», «жду <имя>», «пока <имя> не скажет»;
- a prohibition of the resident's own, in the present («не трогаю, не начинаю»), that waits for the ELDER on a matter
  of the village (VILLAGE_RX: the stores, the village's builds and stock). «Без слова <имя>» of another player — never.
WHY it is lifted (lifted):
- the village's elder said «decide yourselves»: in the resident's hearing, as a standing word (village.elder_words) or
  relayed by a quiet note of the overseer / the admin; for RELEASE_DAYS, and until their later word «не без меня»;
- the player waited for is out of the game: an elder ELDER_AWAY_H hours, another player AWAY_H. In the game or not
  known (no fresh list, no session on record) — no lifting;
- the village's virtual elder is on (village.agent_on «elder») and no player elder is in the game by the fresh list: a
  wait on the elder is lifted at once, with what to do instead (HOW: the drawing or the board, which the elder reads);
- the one waited for is dead, or the village has no elder to wait for.
The resident reads it first thing in its turn, a quote SHOW_TURNS times at most (turn_lines); then only its squeeze is
told it (squeeze_note). A memory that comes back with such a wait is marked (recalled).

brain/lifted.json: {"words": the elder's releases and holds heard, "told": what was lifted since the last squeeze,
"shown": how many turns had each quote of this memory text, "woke": the episodes it was told of — brains._elder_waits
wakes it once an episode at most}.

  python claudebot/memrules.py --data <server's folder> [N ...]     what is lifted now (reads only)
"""
import functools
import hashlib
import os
import re
import sys
import threading
import time

import ctl
import internalroles
import jsonio
import presence
import village

ELDER_AWAY_H = 6            # real hours an elder is out of the game: a village matter waits for their word no longer
AWAY_H = 24                 # … any other player
RELEASE_DAYS = 7            # real days an elder's «решайте сами» holds
RESULTS = 5                 # its last turn results read for «жду слова старосты» (the squeeze may not have come yet)
SHOW_TURNS = 3              # turns one quote is shown in, an episode (a new reason or a new text of the memory — anew)
QUOTES = 3                  # quotes in one turn for one person waited for (the others come after them)
NOTED = 8                   # quotes the squeeze is told for one person
PEOPLE = 3                  # people in one turn
QUOTE_CHARS = 170
BACK = 2                    # sentences back a pronoun's person is looked for
KEPT = 20                   # words, episodes kept in lifted.json
TAIL_BYTES = 60000          # the end of log.jsonl read for the results
MARK = " — это больше не держит"        # after a recalled memory
# What to do instead of waiting, while the village's own mind reads its board (the same two ways as SOUL.md)
HOW = ("закажи чертёж (`архитектор '<что и зачем>'`) или запиши на доску (`need add '<что и зачем>'`), "
       "деревня возьмёт его в работу")

_LOCK = threading.Lock()


def _norm(text):
    """Lower case, «е» for «ё»: the same length, a place found in it is the place in the text itself."""
    text = str(text or "")
    low = text.lower().replace("ё", "е")
    return low if len(low) == len(text) else text


# ---- the forms of a wait (over _norm'ed text) ----

_W = r"[\w-]+"
_GAP = r"[\s,«»\"]+"
_WORD_OF = (r"(?:слов[оа]|ответа?|решени[яе]|разрешени[яе]|подтверждени[яе]|согласи[яе]|возвращени[яе]|позволени[яе]|"
            r"одобрени[яе]|ведома)\b")
# (no «отменит», «снимет»: «пока староста не отменит» is a standing rule, not a wait)
_WILL = r"(?:скажет|велит|разрешит|позволит|подтвердит|одобрит|решит|ответит|вернется|отпустит|зайдет|придет|появится)\b"

BLOCKERS = (
    # жду слова <имя>, ждёт ответа старосты, жду, что он скажет
    ("wait", re.compile(r"\b(?:жду|ждем|ждет|ждут|ждать|жди|подожду|дождусь|дожидаюсь)(?:%s%s){0,3}?%s(?:%s|"
                        r"что(?:%s%s){0,3}?%sскажет\b)" % (_GAP, _W, _GAP, _WORD_OF, _GAP, _W, _GAP))),
    # жду <имя>, жду старосту (only a word that names someone)
    ("person", re.compile(r"\b(?:жду|ждем|подожду|дожидаюсь)\s+(?:игрока\s+)?%s" % _W)),
    # без слова <имя> не трогаю
    ("without", re.compile(r"\bбез(?:\s+%s){0,2}?\s+%s" % (_W, _WORD_OF))),
    # без старосты не начинаю, без неё не начну
    ("bare", re.compile(r"\bбез\s+%s" % _W)),
    # пока <имя> не скажет, когда вернётся староста, если он подтвердит
    ("until", re.compile(r"\b(?:пока|покуда|когда|как|если)(?:%s%s){0,3}?%s%s" % (_GAP, _W, _GAP, _WILL))),
    # до слова старосты, до его возвращения
    ("till", re.compile(r"\bдо(?:\s+%s)?\s+%s" % (_W, _WORD_OF))),
    # когда будет дуб и её слово
    ("needed", re.compile(r"\b(?:будет|нужно|нужен|требуется)(?:%s%s){0,3}?%s(?:слово|разрешение|согласие)\b" % (_GAP, _W, _GAP))),
    # её слово жду, слова старосты дождусь (22.11.2026: житель откладывал дело деревни до слова отсутствующего старосты)
    ("after", re.compile(r"\b(?:%s\s+)?(?:слов[оа]|ответа?|решени[яе]|разрешени[яе]|согласи[яе])(?:\s+%s){0,2}?\s+"
                         r"(?:жду|ждем|дожидаюсь|подожду|дождусь)\b" % (_W, _W))),
    # скажу старосте, спрошу у старосты: a village matter put off till the elder hears of it (only the role word)
    ("tell", re.compile(r"\b(?:скажу|спрошу|расскажу|доложу|сообщу)(?:\s+(?:у|об\s+этом|про\s+это|это))?\s+старост(?:е|у|ы)\b")),
)
MAYBE_RX = re.compile("|".join(rx.pattern for _, rx in BLOCKERS))
NOT_WAITING_RX = re.compile(r"\b(?:не|нечего|незачем)(?:\s+(?:жду|жди|ждать|буду|стану|нужно|надо|стоит|больше))*\W*$")
OTHERWISE_RX = re.compile(r"(?:\s+%s){0,2}?\s+(?:иначе|другое|другого|обратного|обратное)\b" % _W)
# what is waited for is information, not a word or a permission: «…, где она», «…, куда нести»
INFO_RX = re.compile(r"[^.!?]*?[,:]\s*(?:(?:из|в|на|за|по|под|к|с)\s+)?(?:где|куда|откуда|кто|кому|кого|сколько|"
                     r"како(?:й|е|го|м)|каким|какая|какие|каких|какую|почему|зачем|чей|чья|чье)\b")
ANSWER_RX = re.compile(r"\bответ|\bчто\b")
OWN_RX = re.compile(r"\b(?:моего|моей|моих|мое|меня|своего|своей|твоего|твоей)\b")
PRONOUN_RX = re.compile(r"\b(?:он|она|его|ее|него|нее)\b")
ROLE_RX = re.compile(r"\bстарост(?:а|ы|е|у|ой|ою)\b")
HEAD_RX = re.compile(r"^\s*(?:[-*]\s*)?\*\*[^*]{1,40}\*\*")       # a memory note about one person: «- **<имя>** …»

# ---- a prohibition of its own, in the present; a story ----

_NOT = r"\bне\s+(?:%s\s+){0,2}?" % _W
PRESENT_RX = re.compile(
    _NOT + r"(?:трогаю|трону|трогаем|начинаю|начну|начинаем|беру|возьму|берем|берусь|возьмусь|делаю|сделаю|буду|стану|"
    r"копаю|выкопаю|рою|расширяю|строю|построю|достраиваю|закладываю|ставлю|поставлю|трачу|расходую|плавлю|лью|кую|жгу|"
    r"рублю|срублю|кладу|продолжаю|продолжу|решаю|даю|выдаю|дам|иду|пойду|ухожу|уйду|сею|сажаю|обжигаю|разбираю|"
    r"заказываю|открываю|запускаю)\b")
INFINITIVE_RX = re.compile(
    _NOT + r"(?:трогать|брать|начинать|делать|копать|рыть|расширять|строить|достраивать|ставить|тратить|расходовать|"
    r"плавить|жечь|рубить|продолжать)\b|\bнельзя\b")
# «просила не трогать», «решили не трогать»: someone's words told
TOLD_RX = re.compile(r"\b(?:просил|попросил|сказал|велел|говорил|запретил|обещал|решил|согласил|написал|договорил)\w*")
PAST_RX = re.compile(r"\b(?!(?:сказал|сказала|велел|велела|запретил|запретила|материал|котел|пепел)\b)[а-я]{2,}"
                     r"(?:ал|ял|ил|ел|ул|ал[аи]|ял[аи]|ил[аи]|ел[аи]|ул[аи]|лся|лась|лись)\b")

# ---- whose it is ----

VILLAGE_RX = re.compile(
    r"\b(?:склад\w*|погреб\w*|хранилищ\w*|запас\w*|амбар\w*|общ(?:ее|ий|ая|ие|ей|его|их|ую)|деревенск\w*|"
    r"дом\w{0,2}\s+собрани\w*|фундамент\w*|частокол\w*|ворот[аы]?|колод(?:ец|ца|це|цу)|мельниц\w*|кузн\w*|горн[аеу]?|"
    r"печ[ьи]|очаг\w*|дровян\w*|навес\w*|столов(?:ая|ую|ой)|загон\w*|курятник\w*|огород\w*|грядк\w*|"
    r"мед[ьи]|медью|медн\w*|олов\w*|бронз\w*|серебр\w*|цинк\w*|свин(?:ец|ца|цом)|железо|железа|железом|"
    r"руд[аыуе]?|рудой|слит(?:ок|ки|ков|ка)|самород\w*|криц\w*|уголь|угля|углем|торф\w*|глин\w*|сланец|сланца|"
    r"камень|камня|камни|камней|булыжник\w*|кирпич\w*|черепиц\w*|смол[аыуе]|дров|дрова|бревн\w*|бревен|доск[аиу]|досок|"
    r"семен\w*|семян|зерн\w*)\b")
# things that are somebody's, unless said to be the village's
PERSONAL_RX = re.compile(
    r"\b(?:сундук\w*|ящик\w*|короб|короба|корзин\w*|кровл\w*|крыш[аиуе]|крышей|кроват\w*|постел\w*|двер\w*|хижин\w*|"
    r"дом(?:а|у|е|ом|ик\w*)?(?!\s+собрани)|вещ(?:ь|и|ей|ами)|заявк\w*|долг(?:а|у|и|ов)?|личн\w+|"
    r"сено|сена|сеном|топор\w*|кирк[аиу]|киркой|лопат[аыуе]|копь[ея]|нож|ножа|котел|котелк\w*|котелок|миск\w*|пил[аыу])\b")
COMMON_RX = re.compile(r"\b(?:общ(?:ее|ий|ая|ие|ей|его|их|ую)|деревенск\w*)\b")
_OF_WORD = (r"слов\w*|ответ\w*|разрешени\w*|решени\w*|согласи\w*|подтверждени\w*|позволени\w*|одобрени\w*|ведома|"
            r"возвращени\w*|наказ\w*")
OWNED_RX = re.compile(
    r"\bне\s+(?:мо[еяйи]|мое|наш(?:е|а|и)?|свое)\b"
    r"|\bне\s+(?:ее|его|их)\b(?=\W*(?:и\b|$|[.,:;!—)]))"
    r"|\bчуж\w+|\bпринадлеж\w+|\bхозя(?:ин|йк)\w*|\bстаростин\w*"
    r"|\b(?:для|у)\s+(?:него|нее|них)\b"
    r"|\b(?:его|ее|их)\b(?=\s*(?:$|[,.:;!?—)]))"                                                   # («медь его, …»)
    r"|(?<!жду и )(?<!жду, )\b(?:держу|храню|придержу|полежит|полежат)\b"     # (kept for somebody; «жду и держу» — a wait)
    r"|\bч(?:ей|ья|ье|ьи)\b"                                                                        # (whose is it?)
    r"|\bобещ\w+\s+(?:ему|ей|им)\b|\b(?:ему|ей|им)\s+обещ\w+"
    # somebody brought, left or gave it: theirs, for all the code knows
    r"|\b(?:оставил|принес|принесл|привез|привезл|дал|одолжил|купил|подарил|выменял|заказал|припас|накопал|собрал|"
    r"добыл|выплавил|сковал)[аи]?\b"
    r"|\b(?:отда\w+|верну|вернуть|передам|передать|принесу|понесу|отнесу|одолж\w+|взаймы)\b"     # (a thing to hand over)
    r"|\b(?:его|ее|их)\s+(?!(?:%s|нет|нету|не|ни|на|по|за|до|из|без|при|сейчас|сегодня|давно|долго|пока|больше|жду|"
    r"ждать|подожду|здесь|тут|тоже|еще|уже|самого|все|спросить|спрошу|спрашивал\w*|трогать|брать|начинать|копать|"
    r"строить|расширять|трогаю|беру|начинаю|копаю|строю|расширяю)\b)[а-я]{2,}" % _OF_WORD)
# the word before a name that makes it no owner: «слова <имя>», «от <имя>», «сказал <имя>»; any other — «сундук <имя>»
NO_OWNER_RX = re.compile(
    r"(?:%s|жд\w+|подожду|дожид\w+|дождусь|без|пока|покуда|когда|как|если|не|с|со|к|и|а|но|или|что|игрока?|"
    r"старост\w*|сказал\w*|скажет|велел\w*|велит|говор\w+|запретил\w*|просил\w*|попросил\w*|спросил\w*|спрошу|"
    r"спрашивал\w*|написал\w*|письмо|решит|разрешит|позволит|подтвердит|одобрит|ответит|вернется|отпустит|придет|"
    r"появится|зайдет|сам|сама|сейчас|скажу|расскажу|доложу|сообщу)" % _OF_WORD)
FROM_WORD_RX = re.compile(r"\b(?:%s|жд\w+)\s*$" % _OF_WORD)
POSSESSIVE_RX = re.compile(r"(?:ин|ина|ино|ины|ину|иного|ином)$")
# a list of separate matters («Не закончено: …, …»): each is read by itself
LIST_RX = re.compile(r"^[\s\-*#\d.)]*(?:не\s+(?:законч|начат|сделан|доделан)\w*|незаконченн\w*|задумал\w*|планы|"
                     r"осталось)[\s*]*:")

# ---- the elder's words ----

_LEAVE_WAIT = (r"(?:слов\w*|ответ\w*|решени\w*|разрешени\w*|подтверждени\w*|согласи\w*)")
NOWAIT_RX = re.compile(
    r"\b(?:моего|моих|его|ее|старосты)\s+%s\s+(?:больше\s+)?(?:не\s+жд(?:и|ите|ать)|ждать\s+не\s+(?:надо|нужно))\b"
    r"|\bне\s+жд(?:и|ите|ать)\s+(?:больше\s+)?(?:(?:моего|моих|его|ее|старосты)\s+%s|%s\s+старосты)\b"
    r"|\bможно\s+без\s+моего\s+(?:слова|разрешения)\b"
    r"|\b(?:меня|старосту)\s+(?:больше\s+)?не\s+спрашивай(?:те)?\b|\bне\s+спрашивай(?:те)?\s+(?:больше\s+)?(?:у\s+)?меня\b"
    % (_LEAVE_WAIT, _LEAVE_WAIT, _LEAVE_WAIT))
SELF_RX = re.compile(r"(?<!не )\b(?:реш(?:ай|айте|ите|и)|действуй(?:те)?)\s+(?:[а-я]+\s+){0,2}?сам(?:и|а)?\b"
                     r"|(?<!не )\bсам(?:и|а)?\s+(?:все\s+|это\s+)?реш(?:ай|айте|ите|и)\b"
                     r"|(?<!не )\b(?:делай|поступай)(?:те)?,?\s+как\s+(?:сами\s+)?(?:знае|считае|сочт)\w*"
                     r"|\bпросил\w*\s+решать\s+самим\b")
# «решай сам» of everything, not of one matter
GENERAL_RX = re.compile(r"\bвопрос|\bдела\s+деревни|\bкак\s+сочт|\bбез\s+меня\b|\bразумен|\bпо\s+уму\b|"
                        r"\bреш\w+\s+все\b|\bвсе\s+реш")
# A hold: «без меня» only with a «не» («решайте без меня» is the other thing)
FORBIDS_RX = re.compile(r"\b(?:не(?!\s+(?:жд|нужн|надо|спраш))|нельзя|ни)\b")
WITHOUT_ME_RX = re.compile(r"\bбез\s+(?:меня|моего\s+(?:слова|разрешения|ведома|согласия|позволения|одобрения))\b")
KEEP_RX = re.compile(
    r"\bтолько\s+(?:с\s+моего|после\s+моего|по\s+моему)\b"
    r"|(?<!не )\bспрашивай(?:те)?\s+(?:у\s+)?меня\b|\bсначала\s+спроси(?:те)?\s+(?:у\s+)?меня\b"
    r"|(?<!не )\bжди(?:те)?\s+моего\b|\bне\s+решай(?:те)?\s+сам|\bсами\s+не\s+решай"
    r"|\bпока\s+(?:я\s+)?не\s+(?:скажу|разрешу)\b")
MANY_RX = re.compile(r"\b(?:решайте|решите|ждите|спрашивайте|жители|всем|самим)\b")
NO_TOPIC = set("сам сама сами самим решай решайте решите реши теперь больше дальше пожалуйста тогда староста старосты "
               "слово слова меня моего здесь этого своему жители хорошо ладно действуй действуйте делай делайте поступай "
               "поступайте знаете знаешь считаете считаешь сочтете сочтешь".split())


def _stems(text, skip=()):
    out = set()
    for w in re.findall(_W, _norm(text)):
        if len(w) >= 4 and w not in NO_TOPIC and w not in skip:
            out.add(w[:min(5, len(w) - 1)])
    return out


def classify(text, names=()):
    """What an elder's line is for those who wait: {"kind": "release"|"hold", "all", "topic"} or None. all — said to
    many; topic — the stems of the one matter left to the resident, [] for «decide everything yourself»."""
    text = " ".join(str(text or "").split())
    said = " ".join(s for s in re.split(r"(?<=[.!?…])\s+", text) if not s.endswith("?"))     # (a question is no word)
    low = _norm(said)
    if KEEP_RX.search(low) or (WITHOUT_ME_RX.search(low) and FORBIDS_RX.search(low)):     # (with a release: the hold wins)
        return {"kind": "hold", "all": bool(MANY_RX.search(low)), "topic": []}
    nowait = NOWAIT_RX.search(low)
    if not nowait and not SELF_RX.search(low):
        return None
    topic = set()
    if not nowait and not GENERAL_RX.search(low):
        topic = _stems(said, {_norm(w) for w in re.findall(_W, said) if any(named(w, n) for n in names)})
    return {"kind": "release", "all": bool(MANY_RX.search(low)), "topic": sorted(topic)}


# ---- who is named ----

def _skeleton(word):
    return ctl.name_skeleton(word)


@functools.lru_cache(maxsize=20000)
def named(token, name):
    """The word is this person's name in some case, or a player's Latin name spelt in Russian («playera» — «Плайеру»)."""
    if re.search(r"[а-яё]", name, re.I):
        return token[:1].isupper() and village.names_member(token, name)      # («без лука» is no «Лука»)
    if token.casefold() == name.casefold():
        return True
    n, t = _skeleton(name), _skeleton(token)
    if len(n) < 5:
        return bool(n) and t == n
    stem = n[:-1] if n[-1] in "aeiou" else n
    return t == n or (t.startswith(stem) and len(t) - len(n) <= 2)


def _mentions(text, names):
    """[(place, name or None for «староста»)] in their order."""
    out = [(m.start(), None) for m in ROLE_RX.finditer(_norm(text))]
    for m in re.finditer(_W, text):
        n = next((n for n in names if named(m.group(0), n)), None)
        if n:
            out.append((m.start(), n))
    return sorted(out, key=lambda x: x[0])


def _owned(text, names):
    """The words say whose the thing is, or speak of a thing that is somebody's: no wait to lift."""
    low = _norm(text)
    if OWNED_RX.search(low) or (PERSONAL_RX.search(low) and not COMMON_RX.search(low)):
        return True
    for at, name in _mentions(text, names):
        word = re.match(_W, low[at:]).group(0)
        rest = low[at + len(word):]
        before = re.search(r"(\w[\w-]*)[ \t]+$", low[:at])
        if before:
            prev = before.group(1)
            if prev == "от" and FROM_WORD_RX.search(low[:before.start()]):
                continue                    # «жду слова от <имя>»
            if prev == "у" and re.search(r"\bспрошу\s+$", low[:before.start()]):
                continue                    # «спрошу у старосты»
            if not NO_OWNER_RX.fullmatch(prev):
                return True                 # «сундук <имя>», «для <имя>», «у <имя>», «медь от <имя>»
        elif name is None:
            if word == "старосты" and not re.match(r"\s+(?:нет|не)\b", rest):
                return True                 # «медь — старосты» (but «старосты нет в игре», «<имя> — староста»)
        elif re.search(r"[—:-]\s*$", low[:at]) and re.match(r"\s*(?:$|[,.;!])", rest):
            return True                     # «медь — <имя>, …»
        if name and word != _norm(name) and POSSESSIVE_RX.search(word) and not POSSESSIVE_RX.search(_norm(name)):
            return True                     # «Лукин погреб»
    return False


def _forbids_now(low):
    """A prohibition of the resident's own in the present: «не трогаю», «медь не трогать» (no «просила не трогать»)."""
    if PRESENT_RX.search(low):
        return True
    m = INFINITIVE_RX.search(low)
    return bool(m and not TOLD_RX.search(low[:m.start()]))


def _matters(low):
    """The village's matters a text names, by their first letters («медь», «меди» — one)."""
    return {m.group(0)[:3] for m in VILLAGE_RX.finditer(low)}


def _items(sentence):
    """The places of the sentence's parts: a list's matters, each apart; any other sentence is one."""
    head = LIST_RX.match(_norm(sentence))
    if not head:
        return [(0, len(sentence))]
    out, depth, start = [], 0, head.end()
    for i in range(head.end(), len(sentence)):
        ch = sentence[i]
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth <= 0:
            out.append((start, i))
            start = i + 1
    return out + [(start, len(sentence))]


def _quote(sentence, at, end):
    s, a, b = sentence, 0, len(sentence)
    if b > QUOTE_CHARS:
        a = max(0, s.rfind(",", 0, max(0, at - 50)) + 1)
        cut = s.find(",", end + 20)
        b = b if cut < 0 else cut
        if b - a > QUOTE_CHARS:
            a = max(a, at - 80)
            b = min(b, a + QUOTE_CHARS)
    part = s[a:b].strip(" ,;-*#.«»")
    return ("…" if a else "") + part + ("…" if b < len(s) else "")


def waits(text, names):
    """The waits in a text that may be lifted at all: [{"who": a name or None for «староста», "quote", "line",
    "explicit": it waits for a word or a person in so many words, "village": a prohibition now on a village matter}]."""
    out = []
    for para in str(text or "").splitlines():
        earlier = []                        # the paragraph's sentences before this one
        for sentence in re.split(r"(?<=[.!?…;])\s+", para):
            low = _norm(sentence)
            found = {}
            if MAYBE_RX.search(low):
                items = _items(sentence)
                for kind, rx in BLOCKERS:
                    for m in rx.finditer(low):
                        w = _wait(kind, m, sentence, items, earlier, names)
                        if not w:
                            continue
                        key = (w["who"], w["line"])
                        if key in found:
                            found[key].update(explicit=found[key]["explicit"] or w["explicit"])
                        else:
                            found[key] = w
            out += found.values()
            earlier.append(sentence)
    return out


def _wait(kind, m, sentence, items, earlier, names):
    """One match as a wait that may be lifted, or None."""
    over = [i for i, (a, b) in enumerate(items) if a < m.end() and m.start() < b]
    if not over:
        return None
    start, end = items[over[0]][0], items[over[-1]][1]
    unit = sentence[start:end]
    low = _norm(unit)
    at, to = max(0, m.start() - start), m.end() - start
    frag, before, after = low[at:to], low[:at], low[to:]
    if OWN_RX.search(frag):
        return None
    if kind in ("wait", "person") and (NOT_WAITING_RX.search(before) or re.search(r"\bне\b", frag.split("что")[0])):
        return None
    if kind in ("after", "tell") and (NOT_WAITING_RX.search(before) or re.search(r"\bне\b", frag)):
        return None
    if kind == "until" and (re.search(r"\bне\s+жд\w+\W*$", before) or OTHERWISE_RX.match(after)):
        return None                         # «держу, пока не скажет иначе»: a standing rule

    head = earlier[0] if earlier and HEAD_RX.match(earlier[0]) else None
    ok, who, back = _awaited(kind, unit, at, to, earlier[-BACK:], names, head)
    if not ok:
        return None

    present = _forbids_now(low)
    if kind == "wait":
        explicit = not ANSWER_RX.search(frag) and not INFO_RX.match(after)      # (an answer is information)
        if explicit and re.match(r"жд(?:ать|и)\b", frag):
            explicit = present or not PAST_RX.search(before)
        if explicit and re.match(r"жд(?:ет|ут)\b", frag):                       # «<сосед> ждёт его слова»: a story
            explicit = not any(n and n != who for _, n in _mentions(unit[:at], names))
    elif kind in ("person", "after", "tell"):
        explicit = not INFO_RX.match(after)
    elif kind == "until":
        explicit = bool(re.match(r"(?:пока|покуда)\b", frag) and re.search(r"\bне\b", frag)
                        and not frag.endswith("ответит") and not INFO_RX.match(after)
                        and (present or not PAST_RX.search(before)))
    else:
        explicit = False
    matters = _matters(low)
    village_matter = bool(matters)
    forbidden = present and village_matter
    if not explicit and not forbidden:
        return None

    # whose it is: the sentence, the ones its pronoun reaches back to, and the one before when that is of the same
    # matter or this one names none («<имя> оставил медь. Без его слова медь не беру», «Это не моё. Не беру, пока …»)
    around = [unit] + (earlier[-back:] if back else [])
    if earlier and (not village_matter or matters & _matters(_norm(earlier[-1]))):
        around += earlier[-1:]
    if not village_matter:
        if over[0]:
            a, b = items[over[0] - 1]
            around.append(sentence[a:b])
    if any(_owned(x, names) for x in around):
        return None
    return {"who": who, "quote": _quote(unit, at, to), "line": unit, "explicit": explicit, "village": forbidden}


def _awaited(kind, unit, at, to, earlier, names, head=None):
    """(found, name or None for «староста», sentences back): whom this wait is for — in its own words, its pronoun's
    person (this sentence or BACK before it, else the person a «- **<имя>** …» note is about), the words right after it
    («пока не скажет <имя>»)."""
    frag = unit[at:to]
    here = _mentions(frag, names)
    if here:
        return True, next((n for _, n in here if n), None), 0
    if kind == "person":
        return False, None, 0               # («жду рассвета»)
    pronoun = PRONOUN_RX.search(_norm(frag))
    if not pronoun and kind != "bare":
        after = re.match(r"(?:[ \t]+%s){0,3}" % _W, unit[to:]).group(0)
        there = _mentions(after, names)
        if there:
            return True, there[0][1], 0
        pronoun = PRONOUN_RX.match(_norm(after).strip())
    if pronoun:
        for back, text in enumerate([unit[:at]] + earlier[::-1]):
            found = _mentions(text, names)
            if found:
                return True, found[-1][1], back
        found = _mentions(head, names) if head else []
        if found:                           # («- **<имя>** (она, староста): … её слово жду»)
            return True, found[0][1], 0
    return False, None, 0


# ---- a night rule: the resident's own prohibition of the dark (22.11, the night audit) ----
#
# «Проба» 19–22.11: every resident carried a rule of its own like «Ночью в поле не хожу, у огня жду света», born of one
# episode (the autopilot walked the body into the dark field and it stopped it; five deaths by beasts, none of them at
# night, two of them on a hunt), and 36 % of the night turns' results said «до утра / до рассвета не пойду». While the
# world's creatures start no fight with a resident (worldfacts.peaceful: the switch hostileToBots off) and the body takes
# a lit torch in the dark by itself, such a rule has no reason left: it is lifted as a fact of the world. NOT lifted: what
# a place holds («там были волки»), a rule of hunting or attacking («на медведя не ходить», «ночью на охоту не ходить»),
# whose a thing is, a story in the past, a wait for a person, a question. Off at once when the world turns hostile.

NIGHT_MARK_RX = re.compile(r"\bноч\w*|\bтемнот\w*|\bпо\s+темну\b|\bдо\s+(?:рассвета|света|утра|светла)\b")
NIGHT_RULE_RXS = (
    # ночью в поле не хожу, в темноте одному не уходить, конденсатор ночью не начинаю
    re.compile(r"\bне\s+(?:%s\s+){0,2}?(?:хожу|ходить|выхожу|выходить|выйду|ухожу|уходить|уйду|отхожу|отходить|иду|идти|"
               r"пойду|начинаю|начинать|начну|беру|брать|берусь|браться|работаю|работать|покидаю|покидать|суюсь|соваться)\b"
               % _W),
    # у огня жду света, ждать рассвета у склада
    re.compile(r"\b(?:жду|ждем|ждать|дожидаюсь|дожидаться|пережду|переждать|пережидаю|пережидать)\s+(?:%s\s+){0,2}?"
               r"(?:рассвета|света|утра|светла|дня)\b" % _W),
    # до рассвета жду у огня
    re.compile(r"\bдо\s+(?:рассвета|света|утра|светла)\s+(?:%s\s+){0,2}?(?:жду|ждем|ждать|сижу|стою|сидеть|стоять)\b" % _W),
    # ночью стою у огня, ночь провожу у огня, держаться людей и огня
    re.compile(r"\b(?:стою|сижу|стоять|сидеть|держусь|держаться|провожу|проводить|остаюсь|оставаться)\b(?:\s+%s){0,4}?"
               r"\s+(?:(?:у|возле|под|при|около)\s+)?(?:%s\s+)?(?:огн\w*|костр\w*|крыш\w*|очаг\w*|людей|люд\w*)" % (_W, _W)),
)
# the resident's own attack: a hunt, a kill, a beast gone for — a rule of that kind stays
HUNT_RX = re.compile(r"\bохот\w*|\bдич[ьи]\b|\bзабива\w*|\bзабить\b|\bубива\w*|\bубить\b|"
                     r"\bна\s+(?:медвед|волк|кабан|лос|муфлон|олен|зверя|зверей|кабаних)\w*")
# a hazard of the ground, the water, the fire or the weather — real whatever the beasts: a rule naming one stays («ночью к
# реке не ходить: там яма», «ночью не работаю с кузней — угар»). (No bare «крыша»: «стою у огня под крышей» is the dark's.)
HAZARD_RX = re.compile(r"\bям(?:а|ы|у|е|ой|ам|ах)?\b|\bобрыв\w*|\bсклон\w*|\bкруч\w*|\bупа(?:сть|ду|дешь|ла|л|ло|сти)\b|"
                       r"\bсорв(?:усь|аться|ешься)\b|\bпровал\w*|\bлед\b|\bльд(?:а|у|ом|е|ы|ов)?\b|\bутон\w*|\bутоп\w*|"
                       r"\bглубок\w*|\bпожар\w*|\bугар\w*|\bдым\w*|\bзадох\w*|\bобвал\w*|\bосып\w*|"
                       r"\b(?:с|на|по)\s+крыш\w*|\bкрыш\w*\s+(?:рух|обвал|провал)\w*|\bбур(?:я|и|ю|е|ей)\b|\bшторм\w*|"
                       r"\bгроз(?:а|ы|у|е|ой)\b|\bтрясин\w*|\bболот\w*")
NIGHT_WHY = ("В этом мире хищники и чудища первыми на жителей не нападают — ни днём, ни ночью (бьют только в ответ), а в "
             "темноте тело само берёт в руку горящий факел из сумки: ночь не опаснее дня — это больше не держит.")
NIGHT_NOTE = "в этом мире хищники и чудища первыми на жителей не нападают ни днём, ни ночью — ночь не опаснее дня"


# The rule said to be over (22.11, the first live squeeze after the lifting: «Правило «не ходить одному далеко и в темноте»
# я снял: ночь не опаснее дня» was read as the rule again and lifted once more)
DROPPED_RX = re.compile(r"\b(?:снял|сняла|снято|сняты|отменил|отменила|отменено|отпустил|отпустила|"
                        r"больше не (?:держ\w*|действ\w*|соблюда\w*)|не опаснее)\b")


def night_rules(text, names=()):
    """The resident's own night prohibitions in a text that may be lifted: [{"quote", "line"}]."""
    out = []
    for para in str(text or "").splitlines():
        for sentence in _sentences(para):
            if not _night_rule(sentence, names):
                continue
            quote = sentence.strip(" ,;-*#.«»")
            if len(quote) > QUOTE_CHARS:
                quote = quote[:QUOTE_CHARS].rstrip(" ,;") + "…"
            if quote and quote not in [x["quote"] for x in out]:
                out.append({"quote": quote, "line": sentence})
    return out


def _sentences(para):
    return re.split(r"(?<=[.!?…;])\s+", para.replace("**", ""))     # («3. **Что я поняла.** …»)


def _night_rule(sentence, names=()):
    """The sentence is the resident's own night prohibition that may be lifted."""
    low = _norm(sentence)
    if not NIGHT_MARK_RX.search(low) or sentence.rstrip(" *»\"").endswith("?"):
        return False
    m = next((m for m in (rx.search(low) for rx in NIGHT_RULE_RXS) if m), None)
    if not m:
        return False
    if HUNT_RX.search(low) or HAZARD_RX.search(low) or TOLD_RX.search(low[:m.start()]) or OWNED_RX.search(low) \
            or PRONOUN_RX.search(low):
        return False                        # (a hunt's rule; a real hazard; someone's words; somebody's thing; a person)
    if DROPPED_RX.search(low):
        return False                        # («правило … я снял: ночь не опаснее дня» — the lifting itself, written down)
    return not _mentions(sentence, names)   # (a person or the elder named: not the dark's rule)


def night_strip(text, names=()):
    """The text without its lifted night rules (the sentences cut out, the rest as it stands)."""
    out = []
    for para in str(text or "").splitlines():
        kept = [s for s in _sentences(para) if not _night_rule(s, names)]
        if kept and " ".join(kept).strip(" -*#.,;"):
            out.append(" ".join(kept))
    return "\n".join(out).strip()


def _plan_text(data, bot):
    """Today's day plan's items not done yet (dayplan.py), a line each."""
    try:
        import dayplan
        pl = dayplan.today(data, bot) or {}
    except Exception:      # noqa: BLE001
        return ""
    return "\n".join(str(i.get("text") or "") for i in pl.get("items") or [] if isinstance(i, dict) and not i.get("done"))


def _my_names(data, bot, board=None):
    """Everybody a line may name, but the resident itself."""
    board = village.load(data) if board is None else board
    bots = (ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []
    me = {str(x).casefold() for b in bots if str(b.get("id")) == str(bot)
          for x in [b.get("name")] + list(b.get("aliases") or []) if x}
    return [n for n in _people(data, board) if n.casefold() not in me]


def _night_items(data, bot, text=None):
    """The night rules lifted now — only while the world is peaceful (worldfacts.peaceful): [an item of lifted()]."""
    import worldfacts
    if not worldfacts.peaceful(data):
        return []
    sources = [("memory", _memory(data, bot) if text is None else str(text))]
    if text is None:
        sources.append(("plan", _plan_text(data, bot)))
    sources = [(s, t) for s, t in sources if NIGHT_MARK_RX.search(_norm(t))]
    if not sources:
        return []
    names = _my_names(data, bot)
    out = []
    for source, words in sources:
        rows = night_rules(words, names)
        if rows:
            out.append({"key": "ночь" if source == "memory" else "ночь-план", "head": False, "from": source,
                        "night": True, "why": NIGHT_NOTE, "quotes": [r["quote"] for r in rows],
                        "episode": "night:%s:peaceful" % source})
    return out


MEANINGFUL = 25                 # characters left of a memory besides its lifted night rules: less — it is not recalled


def night_hidden(data, bot):
    """The ids of the live memories (soulmem) that are nothing but a night rule lifted now (less than MEANINGFUL
    characters besides it): not to come back through recall while the world is peaceful (the next-ranked comes instead;
    the memory itself stays as it is). One with more in it comes back without the rule (night_cut)."""
    import worldfacts
    if not worldfacts.peaceful(data):
        return set()
    try:
        import soulmem
        mems = soulmem.load(data, bot)
    except Exception:      # noqa: BLE001
        return set()
    mems = [m for m in mems if NIGHT_MARK_RX.search(_norm(m.get("text")))]
    if not mems:
        return set()
    names = _my_names(data, bot)
    return {str(m.get("id")) for m in mems
            if night_rules(m.get("text"), names) and len(night_strip(m.get("text"), names)) < MEANINGFUL}


def night_cut(data, bot, mems):
    """The recalled memories as they are shown: a lifted night rule cut out of the words that come back, while the
    world is peaceful (the stored memory is not touched)."""
    import worldfacts
    if not mems or not worldfacts.peaceful(data):
        return mems
    names, out = None, []
    for m in mems:
        shown = str(m.get("line") or m.get("text") or "")
        if NIGHT_MARK_RX.search(_norm(shown)):
            names = _my_names(data, bot) if names is None else names
            cut = night_strip(shown, names)
            if cut != shown.strip() and night_rules(shown, names):
                if len(cut) < MEANINGFUL:
                    continue
                m = dict(m, line=cut)
        out.append(m)
    return out


# ---- what is kept ----

def _path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "lifted.json")


def state(data, bot):
    st = ctl.read_json(_path(data, bot))
    return st if isinstance(st, dict) else {}


def _update(data, bot, fn):
    with _LOCK:                             # (the clock's thread and the turn's write the same file)
        st = state(data, bot)
        if fn(st) is False:
            return
        path = _path(data, bot)
        try:
            jsonio.write(path, st)
        except OSError:
            pass


def note_event(data, bot, e):
    """An event the resident got: its elder's word that releases or holds, or a quiet note that relays one — kept.
    True when one was."""
    kind, text = e.get("type"), str(e.get("text") or "")
    if kind not in ("chat", "internal") or not text:
        return False
    if kind == "internal":
        text = internalroles.strip_note(text)
    low = _norm(text)
    if not any(rx.search(low) for rx in (NOWAIT_RX, SELF_RX, KEEP_RX, WITHOUT_ME_RX)):
        return False                        # (the board is read only for such a line)
    board = village.load(data)
    vid = village.place_of(board, bot)
    heads = [h["name"] for h in village.head_of(board, vid) if h["key"] != str(bot)] if vid is not None else []
    word = classify(text, _people(data, board))
    if not word or not heads:
        return False
    if kind == "internal":                  # a relay counts only when it speaks of the elder
        if not ROLE_RX.search(low) and not _mentions(text, heads):
            return False
        by = None
    else:
        said_by = str(e.get("fromBot") or e.get("from") or "")
        by = next((h for h in heads if h.casefold() == said_by.casefold()), None)
        if not by or (not word["all"] and (not e.get("toBot") or e.get("elderTo"))):
            return False                    # (singular and to another: that one's word)
    rec = dict(word, t=round(float(e.get("t") or time.time()), 1), by=by)

    def put(st):
        kept = st.setdefault("words", [])
        if any(w.get("t") == rec["t"] and w.get("kind") == rec["kind"] for w in kept):
            return False
        kept.append(rec)
        del kept[:-KEPT]
    _update(data, bot, put)
    return True


def _diary_words(data, bot, now, names):
    """The overseer's hints in the diary («- 20.11 19:51 Смотритель: подсказка …», overseer_act.log_action): what was
    relayed before this file kept the words, or while the service stood."""
    out = []
    try:
        with open(os.path.join(data, "claudebots", str(bot), "brain", "diary.md"), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    for line in lines:
        m = re.match(r"^- (\d\d)\.(\d\d) (\d\d):(\d\d) Смотритель: подсказка (.+)$", line)
        if not m or not ROLE_RX.search(_norm(m.group(5))):
            continue
        word = classify(m.group(5), names)
        if not word:
            continue
        day, month, hour, minute = (int(x) for x in m.groups()[:4])
        year = time.localtime(now).tm_year
        t = time.mktime((year, month, day, hour, minute, 0, 0, 0, -1))
        if t > now + 86400:                 # (the diary has no year)
            t = time.mktime((year - 1, month, day, hour, minute, 0, 0, 0, -1))
        out.append(dict(word, t=t, by=None))
    return out


def _elder_word_list(data, bot, board, vid, now, names):
    """Every release and hold that reaches this resident, the oldest first."""
    out = list(state(data, bot).get("words") or []) + _diary_words(data, bot, now, names)
    for k in village.residents(board, vid):
        if str(k) != str(bot):              # what a neighbour heard said to all
            out += [w for w in state(data, k).get("words") or [] if w.get("all")]
    for w in village.elder_words(village.village_of(board, vid)):
        word = classify(w.get("text"), names)
        if word:
            out.append(dict(word, t=float(w.get("t") or 0), by=w.get("by")))
    return sorted(out, key=lambda w: w["t"])


def _people(data, board):
    """Everybody a line may name: the residents, the board's players, the players who were ever in the game."""
    names = [str(b.get("name")) for b in (ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []
             if b.get("name")]
    names += [str(village.member_name(board, k)) for k in board.get("members") or {} if village.is_player(k)]
    names += [str(s["name"]) for s in presence.sessions(data)]
    once = {}
    for n in names:
        if n:
            once.setdefault(n.casefold(), n)
    return sorted(once.values(), key=len, reverse=True)


def _results(data, bot):
    """Its last turns' results, the oldest first."""
    rows = jsonio.tail(os.path.join(data, "claudebots", str(bot), "brain", "log.jsonl"), size=TAIL_BYTES, kind=dict)
    out = []
    for r in reversed(rows):
        if r.get("ok") and not r.get("memory") and r.get("result"):
            out.append(str(r["result"]))
            if len(out) >= RESULTS:
                break
    return out[::-1]


def _memory(data, bot):
    try:
        with open(os.path.join(data, "claudebots", str(bot), "brain", "memory.md"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _away_words(hours, limit):
    if hours >= 48:
        return "больше %d суток" % int(hours // 24)
    return "больше суток" if hours >= 24 else "больше %d ч" % limit


# ---- what is lifted ----

def lifted(data, bot, now=None, online=None, text=None):
    """What no longer holds: [{"key", "head", "from": "memory"|"said", "quotes", "why", "episode"}], the elder first.
    The turns' results count only for waits on the elder, and only when the memory holds none of them.
    text: these words instead of the memory and the results (a memory that came back). online: the players in the game
    (a check over a copy of the files); by default presence.online."""
    if text is None:
        sources = [("memory", _memory(data, bot))] + [("said", r) for r in _results(data, bot)]
    else:
        sources = [("memory", str(text))]
    night = _night_items(data, bot, text)   # (the night rules: by the world's switch, not by a person — after the others)
    if not any(MAYBE_RX.search(_norm(t)) for _, t in sources):
        return night
    now = now or time.time()
    board = village.load(data)
    vid = village.place_of(board, bot)
    v = village.village_of(board, vid) if vid is not None else None
    all_heads = village.head_of(board, vid) if v else []
    i_lead = any(h["key"] == str(bot) for h in all_heads)
    heads = [h for h in all_heads if h["key"] != str(bot)]
    head_names = {h["name"].casefold(): h for h in heads}
    bots = (ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []
    me = {str(x).casefold() for b in bots if str(b.get("id")) == str(bot)
          for x in [b.get("name")] + list(b.get("aliases") or []) if x}
    names = [n for n in _people(data, board) if n.casefold() not in me]

    groups = {}
    for source, words_of in sources:
        for w in waits(words_of, names):
            who = w["who"]
            if who is None:
                if not v or i_lead:
                    continue                # (no village, or the word waited for is its own)
                who = heads[0]["name"] if len(heads) == 1 else ""
            is_head = not who or who.casefold() in head_names
            if not (w["explicit"] or (is_head and w["village"])):
                continue                    # («без слова <игрок>» of their own things)
            if source == "said" and not is_head:
                continue
            g = groups.setdefault(who, {"head": is_head, "memory": [], "said": []})
            if w["quote"] not in [x["quote"] for x in g[source]]:
                g[source].append(w)
    if not groups:
        return night

    residents = {str(b.get("name") or "").casefold() for b in bots}
    dead = {str(r.get("name") or "").casefold() for r in village.fallen(board, every=True)}
    on = presence.online(data) if online is None else online
    # The village's own mind takes up what is written on the board: while no player elder is in the game, a village matter
    # waits for nobody (22.11.2026: житель откладывал дело деревни до слова отсутствующего старосты)
    minded = bool(heads) and village.agent_on(data, vid, "elder")
    elders_out = minded and on is not None and not any(
        presence._same(h["name"], x) for h in heads if h["kind"] == "player" for x in on)
    words = None
    out = []
    for who, g in groups.items():
        source = "memory" if g["memory"] else "said"
        rows = g[source] if source == "memory" else g[source][-1:]
        why, episode = [], []
        if g["head"] and not heads:
            why.append("у деревни сейчас нет старосты")
            episode.append("none")
        elif who and who.casefold() in dead:
            why.append("%s больше не среди живых" % who)
            episode.append("dead")
        else:
            awaited = [who] if who else [h["name"] for h in heads]
            players = [n for n in awaited if (head_names[n.casefold()]["kind"] == "player" if n.casefold() in head_names
                                              else n.casefold() not in residents)]
            if on is not None and len(players) == len(awaited) and not any(presence._same(n, x) for n in awaited for x in on):
                seen = [presence.last_seen(data, n) for n in awaited]
                limit = ELDER_AWAY_H if g["head"] else AWAY_H
                if all(seen) and now - max(seen) >= limit * 3600:
                    why.append("%s не в игре %s" % (", ".join(awaited), _away_words((now - max(seen)) / 3600, limit)))
                    episode.append("away%d" % max(seen))
                elif g["head"] and elders_out:
                    why.append("%s сейчас нет в игре" % ", ".join(awaited))
                    episode.append("out%d" % max([s or 0 for s in seen]))
        if g["head"] and heads:
            if words is None:
                words = _elder_word_list(data, bot, board, vid, now, names)
            held = max([w["t"] for w in words if w["kind"] == "hold"] or [0])
            live = [w for w in reversed(words) if w["kind"] == "release" and w["t"] > held
                    and now - w["t"] <= RELEASE_DAYS * 86400]
            free, by_row = None, []
            for row in rows:
                stems = _stems(row["line"])
                rel = next((w for w in live if not w["topic"] or stems & set(w["topic"])), None)
                if rel:
                    free = free or rel
                    by_row.append(row)
            if free:
                why.append("староста %s сказал решать самим" % time.strftime("%d.%m", time.localtime(free["t"])))
                episode = ["said%d" % free["t"]]        # (its coming and going is no new episode after that)
                if len(why) == 1:           # the release alone: only what it covers
                    rows = by_row
        if why:
            out.append({"key": who or "старосты", "head": g["head"], "from": source, "why": ", и ".join(why),
                        "quotes": [r["quote"] for r in rows], "episode": "%s:%s" % (who, "+".join(episode)),
                        "how": bool(g["head"] and minded)})
    return sorted(out, key=lambda x: not x["head"])[:PEOPLE] + night


def line(item):
    """One lifting as a fact of the world (the «(а)» forms are the caller's: brains.gender_forms)."""
    if item.get("night"):
        return "%s: %s. %s" % ("В твоём плане дня" if item["from"] == "plan" else "В твоей памяти",
                               "; ".join("«%s»" % q for q in item["quotes"]), NIGHT_WHY)
    why = item["why"]
    if why.startswith(("староста", "у деревни")):       # (a nick keeps its own first letter)
        why = why[0].upper() + why[1:]
    return "%s: %s. %s — это больше не держит: %s." % (
        "В твоей памяти" if item["from"] == "memory" else "Ты говоришь", "; ".join("«%s»" % q for q in item["quotes"]),
        why, ("дела деревни решай сам(а)" + (": " + HOW if item.get("how") else "")) if item["head"]
        else "решай сам(а), чужое остаётся чужим")


def turn_lines(data, bot, now=None):
    """The lines for the top of the turn: a quote in SHOW_TURNS turns of an episode at most, QUOTES at a time; what is
    lifted is kept for the squeeze, shown or not."""
    now = now or time.time()
    items = lifted(data, bot, now)
    if not items:
        return []
    sig = hashlib.md5(_memory(data, bot).encode("utf-8")).hexdigest()[:12]
    show = []

    def put(st):
        del show[:]
        told, woke = st.setdefault("told", {}), st.setdefault("woke", [])
        shown = st.get("shown") or {}
        if shown.get("mem") != sig:
            shown = {"mem": sig, "n": {}}   # (a new text of the memory: a new episode)
        changed = False
        for it in items:
            old = told.get(it["key"]) or {}
            quotes = (list(old.get("quotes") or []) + [q for q in it["quotes"] if q not in (old.get("quotes") or [])])[-NOTED:]
            if quotes != old.get("quotes") or it["why"] != old.get("why"):
                told[it["key"]] = {"quotes": quotes, "why": it["why"], "head": it["head"], "t": round(now, 1)}
                if it.get("night"):
                    told[it["key"]]["night"] = True
                changed = True
            if it["episode"] not in woke:
                woke.append(it["episode"])
                del woke[:-KEPT]
                changed = True
            due = []
            for q in it["quotes"]:
                # (what it says is one quote whatever the words: else every turn's new wording would be shown anew)
                mark = it["episode"] + ("|" + q if it["from"] != "said" else "|said")
                k = hashlib.md5(mark.encode("utf-8")).hexdigest()[:12]
                if shown["n"].get(k, 0) < SHOW_TURNS:
                    shown["n"][k] = shown["n"].get(k, 0) + 1
                    due.append(q)
                    if len(due) >= QUOTES:
                        break
            if due:
                show.append(dict(it, quotes=due))
                changed = True
        st["shown"] = shown
        return changed
    _update(data, bot, put)
    return [line(it) for it in show]


def recalled(data, bot, mems, now=None):
    """The memories that came back (soulmem.surface), those holding a wait that is lifted now with MARK after them.
    A text with anybody's thing in it is left as it is: the mark would free that too."""
    out = []
    names = None
    for m in mems:
        text = str(m.get("text") or "")
        if text and lifted(data, bot, now, text=text):
            if names is None:
                names = _people(data, village.load(data))
            if not _owned(text, names):
                m = dict(m, line=str(m.get("line") or text).rstrip(" .") + MARK)
        out.append(m)
    return out


def wake(data, bot, now=None):
    """The lifting of a wait on the elder that no turn has told yet, marked told: a line for the clock's event, or None."""
    items = [it for it in lifted(data, bot, now) if it["head"]]
    woke = state(data, bot).get("woke") or []
    new = [it for it in items if it["episode"] not in woke]
    if not new:
        return None

    def put(st):
        kept = st.setdefault("woke", [])
        kept += [it["episode"] for it in new if it["episode"] not in kept]
        del kept[:-KEPT]
    _update(data, bot, put)
    return ("[староста молчит] Дела деревни слова старосты больше не ждут: %s. Решение по ним за тобой%s; чужое остаётся "
            "чужим." % (new[0]["why"], ": " + HOW if new[0].get("how") else ""))


def squeeze_note(data, bot, now=None):
    """For the squeeze: what was lifted, so that it is not written again — what holds no more now and what the turns
    told since the last squeeze, but not what the elder took back since."""
    now = now or time.time()
    rows = {it["key"]: it for it in lifted(data, bot, now)}
    import worldfacts
    calm = worldfacts.peaceful(data)        # (a hostile world: a night rule told lifted before holds again)
    told = {k: r for k, r in (state(data, bot).get("told") or {}).items()
            if k not in rows and (calm or not r.get("night"))}
    if told:
        board = village.load(data)
        vid = village.place_of(board, bot)
        held = max([w["t"] for w in _elder_word_list(data, bot, board, vid, now, ()) if w["kind"] == "hold"] or [0]) \
            if vid is not None else 0
        rows.update({k: r for k, r in told.items() if not (r.get("head") and held > float(r.get("t") or 0))})
    if not rows:
        return ""
    return "\n".join(["Эти запреты и ожидания сняты: в память их не переноси, о таком деле пиши, что решаешь сам(а):"] +
                     ["- %s — %s" % ("; ".join("«%s»" % q for q in r["quotes"][:NOTED]), r["why"]) for r in rows.values()])


def squeezed(data, bot):
    """The memory was rewritten: what was told is in it now."""
    if state(data, bot).get("told"):
        _update(data, bot, lambda st: st.update(told={}))


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    data = ctl.data_path()
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    ap = ctl.read_json(os.path.join(data, "admin-players.json")) or {}
    on = presence.online(data)
    if on is None:                          # the server is off: as of the list's own time, said so
        on = [str(p.get("name")) for p in ap.get("players") or []]
        print("(список игроков от %s)" % time.strftime("%d.%m %H:%M", time.localtime(ap.get("ts") or 0)))
    for b in (ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []:
        if argv and str(b.get("id")) not in argv:
            continue
        items = lifted(data, b["id"], online=on)
        print("## %s %s%s" % (b["id"], b.get("name"), "" if items else " — ничего"))
        for it in items:
            print(line(it))


if __name__ == "__main__":
    main(sys.argv[1:])
