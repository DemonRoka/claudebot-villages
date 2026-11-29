"""Claude accounts (subscriptions) the villages run on, with automatic failover (17.10.2026: «должно быть
завязано на мою подписку, но с возможностью динамически менять подписку… чтобы боты не потерялись, а подхватились
вторым аккаунтом, вручную или автоматически»).

The Claude Code CLI keeps its login in a config folder: ~/.claude by default, any other folder through CLAUDE_CONFIG_DIR.
Each profile is one such folder logged in to one account. All the system's model calls (residents, overseer, engineer)
take their environment from env() here, so they all run under the active profile.

  claudebots/claude-accounts.json   {"profiles": [{"name": "main", "dir": null}] (more are added: panel «+ Другой аккаунт» or `add`),
                                     "active": "main", "limited": {"main": <until ts>}}

When a call answers «You've hit your … limit · resets …», limited(name, until) marks the profile and the next profile that
is logged in and not limited becomes active at once. A profile whose limit has reset is usable again. Sessions resumed by
id live in the profile's folder: under another profile the resident starts a new session from its memory.md (brains.py
handles «No conversation found»).

  python claudebot/claude_accounts.py [--data PATH] status
  python claudebot/claude_accounts.py [--data PATH] use second         switch now (manual)
  python claudebot/claude_accounts.py [--data PATH] add second C:\\путь\\к\\.claude-second
  python claudebot/claude_accounts.py login second                     how to log the profile in (prints the command)
"""
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import jsonio  # noqa: E402

_lock = threading.Lock()
DEFAULT = {"profiles": [{"name": "main", "dir": None}],
           "active": "main", "limited": {}}


def path(data):
    return os.path.join(data, "claudebots", "claude-accounts.json")


def load(data):
    raw = ctl.read_json(path(data))
    cfg = json.loads(json.dumps(DEFAULT))
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if k in ("profiles", "active", "limited")})
    return cfg


def save(data, cfg):
    jsonio.write(path(data), cfg, indent=1)


def profile(cfg, name):
    return next((p for p in cfg["profiles"] if p["name"] == name), None)


def env_of(p, base=None):
    env = dict(os.environ if base is None else base)
    if p and p.get("dir"):
        env["CLAUDE_CONFIG_DIR"] = p["dir"]
    else:
        env.pop("CLAUDE_CONFIG_DIR", None)
    return env


def logged_in(claude, p):
    """Is this profile's folder logged in (the CLI's auth status under its CLAUDE_CONFIG_DIR)."""
    if not claude:
        return False
    if p.get("dir") and not os.path.isdir(p["dir"]):
        return False
    try:
        r = subprocess.run([claude, "auth", "status"], capture_output=True, text=True, encoding="utf-8", timeout=30,
                           env=env_of(p, _clean(os.environ)), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return bool(json.loads(r.stdout).get("loggedIn"))
    except Exception:      # noqa: BLE001
        return False


def _clean(env):
    """Without the variables of a Claude Code session this may run in (as brains.clean_env)."""
    return {k: v for k, v in env.items()
            if not (k.startswith("CLAUDE_CODE_") or k.startswith("CLAUDE_AGENT_") or
                    k in ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_PREVIEW_CLASSIFIER_FLOOR",
                          "ANTHROPIC_BASE_URL"))}


def active(data):
    """The active profile now (a limited one whose reset has passed counts as free again)."""
    cfg = load(data)
    p = profile(cfg, cfg.get("active")) or cfg["profiles"][0]
    return p


def env(data, base=None):
    """The environment for a model call under the active profile."""
    return env_of(active(data), base)


def refresh_race(text):
    """The CLI could not refresh the profile's login because another claude process was refreshing it (18.10 10:54, e213:
    after a server restart the residents, the overseer and the engineer started together — 8 turns lost, the engineer's
    run counted as a failed attempt). It passes in seconds: the call is made again, not counted as a failure."""
    t = str(text or "")
    return "refresh OAuth token" in t and ("another Claude Code process" in t or "mid-refresh" in t)


def cli_json(stdout):
    """The CLI's JSON answer from its stdout, past any warning printed before it (18.10 11:42, e216: «Ignoring 16
    permissions.allow entries from .claude/settings.local.json: this workspace has not been trusted…» came first, the
    engineer's done run was read as a failure). Raises ValueError when there is none."""
    text = (stdout or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    i = text.find("\n{")
    if i >= 0:
        return json.loads(text[i + 1:])
    raise ValueError("no JSON in the CLI's answer")


def run_cli(cmd, attempts=4, pause=(4.0, 12.0), run=None, **kw):
    """subprocess.run (or run — the residents' brains.run_tree, which kills the call's whole tree) of a claude command;
    again after a random pause (longer each time) while it meets another process refreshing the login. The last answer
    is returned as it is."""
    import random
    for k in range(attempts):
        r = (run or subprocess.run)(cmd, **kw)
        if k == attempts - 1 or not refresh_race((r.stdout or "") + (r.stderr or "")):
            return r
        time.sleep(random.uniform(*pause) * (k + 1))
    return r


def limited(data, name, until, claude=None):
    """The profile hit its usage limit until `until`: mark it and switch to the next free, logged-in profile.
    Returns the new active profile's name (or the same one when there is no other)."""
    with _lock:
        cfg = load(data)
        cfg.setdefault("limited", {})[name] = float(until or time.time() + 3600)
        now = time.time()
        nxt = None
        for p in cfg["profiles"]:
            if p["name"] == name:
                continue
            if float(cfg["limited"].get(p["name"]) or 0) > now:
                continue
            if claude and not logged_in(claude, p):
                continue
            nxt = p["name"]
            break
        if nxt:
            cfg["active"] = nxt
            _log(data, {"t": round(now, 1), "from": name, "to": nxt, "why": "limit", "until": cfg["limited"][name]})
        save(data, cfg)
        return cfg["active"]


def use(data, name):
    with _lock:
        cfg = load(data)
        if not profile(cfg, name):
            raise SystemExit("нет профиля %s (python claudebot/claude_accounts.py status)" % name)
        old = cfg.get("active")
        cfg["active"] = name
        cfg.setdefault("limited", {}).pop(name, None)
        save(data, cfg)
        _log(data, {"t": round(time.time(), 1), "from": old, "to": name, "why": "manual"})
    flag = os.path.join(data, "claudebots", "account-changed")
    with open(flag, "w", encoding="utf-8") as f:
        f.write(str(time.time()))
    return name


def _log(data, rec):
    try:
        jsonio.append_line(os.path.join(data, "claudebots", "account-log.jsonl"), rec, makedirs=False)
    except OSError:
        pass


def main(argv):
    data = ctl.data_path()
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        import brains
        claude = brains.find_claude()
        cfg = load(data)
        now = time.time()
        for p in cfg["profiles"]:
            lim = float(cfg.get("limited", {}).get(p["name"]) or 0)
            print("%s %s: папка %s, вход %s%s" % (
                "*" if p["name"] == cfg.get("active") else " ", p["name"], p.get("dir") or "~/.claude (по умолчанию)",
                "есть" if logged_in(claude, p) else "НЕТ",
                ", лимит до %s" % time.strftime("%d.%m %H:%M", time.localtime(lim)) if lim > now else ""))
        return 0
    if cmd == "use":
        print("активный профиль: %s; жители, смотритель и инженер перейдут на него в течение минуты" % use(data, argv[1]))
        return 0
    if cmd == "add":
        cfg = load(data)
        cfg["profiles"] = [p for p in cfg["profiles"] if p["name"] != argv[1]] + [{"name": argv[1], "dir": argv[2]}]
        save(data, cfg)
        print("добавлен профиль %s → %s" % (argv[1], argv[2]))
        return 0
    if cmd == "login":
        import brains
        cfg = load(data)
        p = profile(cfg, argv[1]) or {}
        print("Выполните в терминале PowerShell (войдите в нужный аккаунт Claude в открывшемся браузере):")
        if p.get("dir"):
            print('$env:CLAUDE_CONFIG_DIR = "%s"; & "%s" auth login' % (p["dir"], brains.find_claude()))
        else:
            print('& "%s" auth login' % brains.find_claude())
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
