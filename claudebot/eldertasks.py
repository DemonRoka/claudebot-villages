"""The village's tasks for the coming days as its system elder set them (village_elder.py) — the file and its readers.

22.11.2026, the owner: a virtual elder, a system agent of one village, once a game day reads the village's digest and names
three to five things to do, who suits them and why, and what to put off. Residents never hear of it as a person: its tasks
reach them as the village's own needs — the work layer (worklayer.py) and the menu of things to do (idlemenu.py) read this
file. No model here, no orders to bodies: plain data.

claudebots/elder/<vid>/tasks.json:
  {"day": D, "t": unix, "run": "<id of the elder's run>",
   "tasks": [{"id": "e7",                      unique within the village, never reused
              "kind": "ladder"|"need"|"project"|"goal",
              "need": "лестница:coal24",       the work layer's need this task is (kind ladder / need / project), or None
              "key": "цель", "arg": "уголь*24", what the body is given to do when the task is no need of the layer (kind goal)
              "title": "нажечь угля",          what to do, in a villager's words (the menu's line)
              "why": "без угля не отлить …",   why now, one sentence, for the resident (never names the elder)
              "who": ["3", "4"],               residents it suits (ids as strings); empty — anyone
              "prio": 1,                       1 first … 3
              "from": D, "until": D + 2,       game days it stands, inclusive
              "status": "open"|"done"|"dropped", "note": "",   the panel's line: why closed, «в помощь: …»
              "check": {"d", "s", "why"}, "checks": [{"d", "s"}],  what the check before each run found (24.11.2026:
                                                 s done|doing|stuck|idle|wrong — village_elder.check_tasks)
              "closed": {"d", "run", "by": "проверка"|"староста"|"место", "why"}}],   a closed task's reason
   "postpone": [{"need": "стройка", "why": "сначала еда", "until": D + 1}]}

An occupation begun for a task carries need = «староста:<id>» (need_key) in the resident's occupations.jsonl — the elder's
next digest reads what came of it by that."""
import os
import time

import ctl

NEED = "староста:"          # the prefix of an occupation's need begun for a task
KINDS = ("ladder", "need", "project", "goal")
TASKS_MOST = 5
POSTPONE_MOST = 3


def folder(data, vid):
    return os.path.join(data, "claudebots", "elder", str(vid))


def path(data, vid):
    return os.path.join(folder(data, vid), "tasks.json")


def load(data, vid):
    """The file as a dict with its lists in place ({} for the base: vid None, or no file)."""
    if vid is None:
        return {}
    rec = ctl.read_json(path(data, vid))
    if not isinstance(rec, dict):
        return {}
    rec["tasks"] = [t for t in rec.get("tasks") or [] if isinstance(t, dict) and t.get("id")]
    rec["postpone"] = [p for p in rec.get("postpone") or [] if isinstance(p, dict) and p.get("need")]
    return rec


def save(data, vid, rec):
    import workplans
    rec = dict(rec, t=round(time.time()))
    workplans.atomic(path(data, vid), rec)
    return rec


def today(data):
    import dayplan
    return dayplan.game_day(data)


def need_key(task):
    return NEED + str((task or {}).get("id") or "")


def active(data, vid, day=None):
    """The open tasks that stand on this game day, the first in priority first."""
    day = today(data) if day is None else day
    out = [t for t in load(data, vid).get("tasks") or []
           if t.get("status", "open") == "open" and int(t.get("from") or 0) <= day <= int(t.get("until") or day)]
    return sorted(out, key=lambda t: (int(t.get("prio") or 2), str(t.get("id"))))


def for_bot(data, vid, bot, day=None):
    """The active tasks this resident may take: named for it, or for anyone."""
    return [t for t in active(data, vid, day) if not t.get("who") or str(bot) in [str(w) for w in t["who"]]]


def suits(task, bot):
    """Whether the task names this resident (True), names others (False), or anyone (None)."""
    who = [str(w) for w in (task or {}).get("who") or []]
    return None if not who else str(bot) in who


def postponed(data, vid, day=None):
    """{need: why} put off for now."""
    day = today(data) if day is None else day
    return {str(p["need"]): str(p.get("why") or "") for p in load(data, vid).get("postpone") or []
            if day <= int(p.get("until") or day)}


def mark(data, vid, tid, status, note=""):
    """Close a task (done / dropped) or reopen it; True when it was there."""
    rec = load(data, vid)
    hit = False
    for t in rec.get("tasks") or []:
        if str(t.get("id")) == str(tid):
            t["status"], t["note"], hit = status, str(note or "")[:200], True
    if hit:
        save(data, vid, rec)
    return hit
