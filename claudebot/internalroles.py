"""Internal services are not characters. Never speak their names as NPC dialogue."""
import re

ROLE_RX = re.compile(r"\b(?:архитектор\w*|инженер\w*|смотрител\w*|зодч(?:ий|его|ему|им|ем|ие|их|ими)|субагент\w*|"
                     r"architects?|engineers?|overseers?|sub[- ]?agents?)\b", re.I)
REWRITE = ("не уйдёт: это внутренняя служба, не персонаж мира. Не упоминай архитектора, смотрителя, инженера "
           "и субагентов в речи. Говори от своего имени о плане, действиях и фактических трудностях; "
           "не выдумывай завершённую работу. Например: «Продумал переделку окон, крышу оставлю прежней». "
           "Полученное тихо нельзя пересказывать дословно.")
# (20.11 e258: «в заметке для меня написано…» — the old wrapper named itself «заметка», and a resident said what it was told:
# now the wrapper has no such word, and the line the resident reads says to do it, not to retell it)
NOTE = "[Тихое указание, не реплика. Сделай как своё дело; не цитируй, не пересказывай и не говори, что оно было.]\n"
NOTE_RX = re.compile(r"^\s*\[(?:Служебн|Тихое указание)[^\]\n]*\]\s*")
QUOTED_RX = re.compile(r"\b(?:заметк\w*|служебн\w*|тихое\s+указани\w*)", re.I)
RETELL = ("не уйдёт: это тихое указание, его нельзя ни называть («заметка», «подсказка», «служебное»), ни пересказывать, ни "
          "цитировать. Просто сделай, что в нём, и говори от себя: что решил и что делаешь.")


def strip_note(text):
    """The text of a note without its wrapper line (either wording)."""
    return NOTE_RX.sub("", str(text or ""), count=1).strip()


def note_texts(events):
    """The bodies of the notes among the events (panel/overseer/architect lines), for the speech check's quote test."""
    return [strip_note(e.get("text")) for e in events if isinstance(e, dict) and (notice(e) or e.get("internal"))
            and strip_note(e.get("text"))]


def retold(text, notes, run=5):
    """True when the line repeats `run` words in a row of a note (a quote or a close retelling)."""
    def words(s):
        return re.findall(r"[а-яёa-z0-9]+", str(s or "").lower().replace("ё", "е"))
    line = words(text)
    if len(line) < run:
        return False
    grams = {tuple(line[i:i + run]) for i in range(len(line) - run + 1)}
    for note in notes:
        w = words(note)
        if any(tuple(w[i:i + run]) in grams for i in range(len(w) - run + 1)):
            return True
    return False


def word(text):
    match = ROLE_RX.search(str(text or ""))
    return match.group(0) if match else None


def notice(event):
    """Panel-injected guidance must not become a player's order or a chat partner."""
    if not isinstance(event, dict) or event.get("type") != "chat" or event.get("fromBot"):
        return False
    sender = str(event.get("from") or "").casefold()
    return sender == "[служебно]" or (event.get("why") == "panel" and sender in
        ("архитектор", "смотритель", "инженер", "architect", "overseer", "engineer"))


def spoken_word(order):
    """Include action-attached speech and sequences; private hear text stays internal."""
    if not isinstance(order, dict):
        return None
    if order.get("do") in ("say", "tell"):
        found = word(order.get("text"))
        if found:
            return found
    found = word(order.get("say"))
    if found:
        return found
    for step in order.get("steps") or []:
        found = spoken_word(step)
        if found:
            return found
    return None
