"""Занятие (occupation): what a resident with a soul does with its body, by its own choice.

the player, 20.10: «Каждый непись — это личность, а не роль. Роли они могут брать себе сами по желанию.» The design is
docs/soul.md («Занятие», «Инстинкт и автопилот», «Роли», «Дом»): the soul (the resident's agent) chooses WHAT and why —
`занятие <что> [минут] '<почему>'` — and the code knows only HOW. Each occupation is a list of the routine's own skills
(routine.py, fishwork, huntwork, orchardwork, commonboard…), taken deed by deed until the list is empty or the time is
up. Two failures end it with what was tried, in words; the soul hears «[занятие] не вышло: …» (or «кончилось: …») and
decides again. The code never repeats a failed deed of an occupation in a circle.

Soul mode — claudebots/N/soul.json, written by brains.py (and the panel's switch):
  on            true: the resident lives by its soul
  lastTurn      epoch seconds the soul last answered (the end of its last turn)
  turnBusy      true while a turn of the soul runs
  limited       true while the subscription's limit stops its turns; limitedUntil — epoch seconds it lifts (optional)
The soul is alive when on, not limited and in a turn or answered within SOUL_FRESH.

In soul mode every look of the routine (routine.Routine and its kinds IdleRoutine, FarmRoutine, CourierRoutine) goes
through gate() first:
  - the occupation «работа <линия>» (old name «роль»): the routine's own playbook of that line of work (worklines.py —
    any resident, any line, no roles since 28.11), as before but without the village's management (routine.soul_mode),
    for the occupation's minutes;
  - any other occupation: its deeds, after the body's instinct;
  - no occupation: instinct only — the body waits for the soul's own orders;
  - instinct: the tree of survival (lifetree.py): its things after death, food (Е1–Е12, from a little under half full),
    a hungry neighbour fed, dead tired at night — to its own bed, idle hands by day. Nothing else (no tidying, no common
    work, no leisure by the clock). Tiredness: while the soul is alive only at the edge (EXHAUSTED), silent a little
    earlier (WEARY);
  - the soul silent for over AUTOPILOT_AFTER (a limit, an error, its brain off) and no occupation: the old routine as it
    was (autopilot), until the soul answers again.

State of bot N: claudebots/N/brain/occupation.json {what, arg, minutes, why, started, until, status running|done|failed|
stopped, result, fails, detail}.
"""
import contextlib
import geom
import json
import jsonio
import math
import os
import random
import re
import time

import mind

HERE = os.path.dirname(os.path.abspath(__file__))


# The parts of this module (claudebot/occupation_parts/*.py): executed, in this order, into this very namespace, so every
# function still lives in the module `occupation` (tests patch occupation.X, other modules call occupation.X). Each part holds
# one topic; none is importable alone. SOURCE_FILES: occupation.py and its parts, for whatever reads the source as text.
PARTS = ("deeds", "stores", "walking", "kinds", "command", "finish")
SOURCE_FILES = (os.path.abspath(__file__),) + tuple(os.path.join(HERE, "occupation_parts", p + ".py") for p in PARTS)


def _load_parts():
    doc = __doc__                      # the part's own docstring would replace the module's when exec'd
    for path in SOURCE_FILES[1:]:
        with open(path, encoding="utf-8") as f:
            exec(compile(f.read(), path, "exec"), globals())
    globals()["__doc__"] = doc


_load_parts()
