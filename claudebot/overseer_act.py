"""The overseer's hands (17.10.2026: «смотритель … может провести осмотр, если бот сильно зависнет, записать,
что доделать, и если бот сильно тупит — самостоятельно помочь, перехватить управление или дать указания»).

The overseer's model may run only this script (Bash(python act.py *), act.py is a wrapper in claudebots/overseer). Every
action is written to claudebots/overseer/actions.jsonl and to the resident's diary.

  python act.py bots                         every resident: brain, in the world, doing what, last failure
  python act.py bot N                        one resident: state, last events, routine, diary
  python act.py log N [K]                    its agent's last K turns (what woke it, what it answered)
  python act.py hint N 'текст'               a clear instruction to its agent (as a line from «Смотритель»)
  python act.py pause N MIN | resume N       its routine paused for MIN minutes / again
  python act.py skip N DEED MIN              the routine sets one deed aside for MIN minutes
  python act.py stop N                       stop its current job
  python act.py unstuck N [tp]               out of a place it cannot leave (tp — teleport to its spawn point)
  python act.py takeover N MIN 'почему'      drive it yourself for MIN minutes (≤ 60): its agent and routine stand by
  python act.py order N <приказ> [k=v ...]   any order of the mod to it — only while you hold it (takeover)
  python act.py release N                    give it back to its agent and routine
  python act.py note N 'текст'               a line in its diary
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import jsonio  # noqa: E402

DATA = os.environ.get("CLAUDEBOT_DATA") or ctl.data_path()
OV = os.path.join(DATA, "claudebots", "overseer")
TAKEOVER_MAX_MIN = 60


def bots():
    return (ctl.read_json(os.path.join(DATA, "claudebots", "bots.json")) or {}).get("bots") or []


def bot_of(arg):
    for b in bots():
        if str(b.get("id")) == str(arg) or str(b.get("name", "")).lower() == str(arg).lower():
            return b
    raise SystemExit("нет такого жителя: %s (python act.py bots)" % arg)


def brain_dir(bid):
    return os.path.join(DATA, "claudebots", str(bid), "brain")


def log_action(bid, action, detail, result):
    rec = {"t": round(time.time(), 1), "bot": bid, "action": action, "detail": detail, "result": result[:400]}
    jsonio.append_line(os.path.join(OV, "actions.jsonl"), rec)
    if bid is not None:
        try:
            with open(os.path.join(brain_dir(bid), "diary.md"), "a", encoding="utf-8") as f:
                f.write("- %s Смотритель: %s %s\n" % (time.strftime("%d.%m %H:%M"), action, detail[:200]))
        except OSError:
            pass


def run_ctl(bid, *args):
    env = dict(os.environ, CLAUDEBOT_DATA=DATA, CLAUDEBOT_ID_PREFIX="o", PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, os.path.join(HERE, "ctl.py"), "--bot", str(bid)] + list(args),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return (r.stdout + ("\n" + r.stderr if r.returncode and r.stderr else "")).strip()


def release_felling(bid):
    """After the overseer's stop: an unfinished felling the stop left suspended is cancelled, not left to be gone back to — the
    mod resumes it with the body's next chop («first the unfinished felling»; 13.11 «Проба»: Забава's walnut, stopped twice,
    came back each time). The tree and the logs on the ground stay as they are. Words for the log, "" when none."""
    try:
        sv = ((ctl.read_json(os.path.join(DATA, *ctl_state_path(bid))) or {}).get("bot") or {}).get("forestry") or {}
        if sv.get("phase") in (None, "done", "cancelled"):
            return ""
        return "\n" + run_ctl(bid, "chop", "cancel=true")
    except Exception:      # noqa: BLE001
        return ""


def hold_path(bid):
    return os.path.join(brain_dir(bid), "overseer-hold.json")


def holding(bid):
    h = jsonio.read(hold_path(bid), None, kind=dict)
    try:
        return h if h is not None and float(h.get("until") or 0) > time.time() else None
    except ValueError:
        return None


def tail(path, n):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.readlines()[-n:]
    except OSError:
        return []


def cmd_bots():
    for b in bots():
        s = ctl.read_json(os.path.join(DATA, *ctl_state_path(b["id"]))) or {}
        me = s.get("bot") or {}
        job = (me.get("job") or {})
        print("%s %s: мозг %s, %s, %s%s" % (
            b["id"], b.get("name"), b.get("brain"), "в мире" if me.get("pos") else "НЕ в мире",
            ("занят: %s" % (job.get("order") or job.get("verb") or job)) if job else "свободен",
            "; удерживает смотритель" if holding(b["id"]) else ""))


def ctl_state_path(bid):
    return ("claudebots", str(bid), "state.json")


def cmd_bot(bid):
    b = bot_of(bid)
    bid = b["id"]
    print(run_ctl(bid, "status")[:2500])
    print("--- события ---")
    print(run_ctl(bid, "events", "-n", "25")[:4000])
    print("--- распорядок ---")
    print(run_ctl(bid, "routine")[:1500])
    print("--- дневник ---")
    print("".join(tail(os.path.join(brain_dir(bid), "diary.md"), 10))[:1500])
    h = holding(bid)
    if h:
        print("Удерживает смотритель до %s: %s" % (time.strftime("%H:%M", time.localtime(h["until"])), h.get("why")))


def cmd_log(bid, k=6):
    b = bot_of(bid)
    for line in tail(os.path.join(brain_dir(b["id"]), "log.jsonl"), int(k)):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        print("%s %s → %s" % (time.strftime("%d.%m %H:%M", time.localtime(r.get("t") or 0)),
                              "; ".join(r.get("trigger") or [])[:300], str(r.get("result") or "")[:400]))


def main(argv):
    if not argv:
        print(__doc__)
        return 0
    verb, a = argv[0], argv[1:]
    if verb == "bots":
        cmd_bots()
        return 0
    if verb == "bot":
        cmd_bot(a[0])
        return 0
    if verb == "log":
        cmd_log(a[0], a[1] if len(a) > 1 else 6)
        return 0
    b = bot_of(a[0]) if a else None
    bid = b["id"] if b else None
    if verb == "hint":
        text = " ".join(a[1:]).strip()
        import internalroles
        out = run_ctl(bid, "hear", "from=[Служебно]", "text=" + internalroles.NOTE + text)
        log_action(bid, "подсказка", text, out)
    elif verb == "pause":
        out = run_ctl(bid, "routine", "pause", str(int(a[1])))
        log_action(bid, "пауза распорядка", "%s мин" % a[1], out)
    elif verb == "resume":
        out = run_ctl(bid, "routine", "resume")
        log_action(bid, "распорядок снова", "", out)
    elif verb == "skip":
        out = run_ctl(bid, "routine", "skip", a[1], str(int(a[2])))
        log_action(bid, "отложить дело", "%s на %s мин" % (a[1], a[2]), out)
    elif verb == "stop":
        out = run_ctl(bid, "stop")
        out += release_felling(bid)
        log_action(bid, "стоп", "", out)
    elif verb == "unstuck":
        out = run_ctl(bid, "unstuck", *(["tp=true"] if len(a) > 1 and a[1] == "tp" else []))
        log_action(bid, "unstuck", " ".join(a[1:]), out)
    elif verb == "takeover":
        mins = max(1, min(TAKEOVER_MAX_MIN, int(a[1])))
        why = " ".join(a[2:]).strip() or "перехват"
        with open(hold_path(bid), "w", encoding="utf-8") as f:
            json.dump({"until": time.time() + mins * 60, "by": "overseer", "why": why}, f, ensure_ascii=False)
        out = run_ctl(bid, "stop")
        out += release_felling(bid)
        log_action(bid, "перехват", "%d мин: %s" % (mins, why), out)
        out = "удерживаю %s %d мин (агент и распорядок ждут); приказы — python act.py order %s …" % (b.get("name"), mins, bid)
    elif verb == "order":
        if not holding(bid):
            print("сначала python act.py takeover %s MIN 'почему' — приказы смотрителя только во время перехвата" % bid)
            return 2
        out = run_ctl(bid, *a[1:])
        log_action(bid, "приказ", " ".join(a[1:]), out)
    elif verb == "release":
        try:
            os.remove(hold_path(bid))
        except OSError:
            pass
        out = "отдал %s агенту и распорядку" % b.get("name")
        log_action(bid, "отпустил", "", out)
    elif verb == "note":
        text = " ".join(a[1:]).strip()
        log_action(bid, "заметка", text, "записано")
        out = "записано в дневник"
    else:
        print(__doc__)
        return 2
    print(out[:3000])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
