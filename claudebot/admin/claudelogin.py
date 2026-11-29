"""Карточка «Аккаунт Claude» уголка админа (/api/claude): вход и выход из аккаунтов Claude, на подписке которых
работают агенты жителей, смотритель и инженер, и выбор главного.

Профили (claudebot/claude_accounts.py) одни на все серверы: список и главный берутся из файла первого сервера, любое
изменение (добавить, убрать, сделать главным) записывается в файлы всех серверов из списка панели. Профиль — папка
CLAUDE_CONFIG_DIR; dir=null — системный вход этого ПК (~/.claude), из него не выходим: вышел бы и Claude Code на этом ПК.

Вход — `claude auth login --claudeai` с трубами: читаем адрес страницы входа, браузер на этом ПК открывает сама программа;
код со страницы, если сайт его показал, передаём ей в stdin. Состояние входа запрашиваем `claude auth status` в фоне и
кладём в кэш на минуту — запрос панели на программу не ждёт.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))       # claudebot/ — claude_accounts, brains
import claude_accounts as ca  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CACHE_SEC = 60
LOGIN_SEC = 600             # вход, не законченный за 10 минут, обрывается
KEEP_RESULT = 120           # сколько секунд после конца входа его итог показывается в карточке
NAME_RE = re.compile(r"^[a-z0-9-]{1,24}$")
URL_RE = re.compile(r"https://[^\s\"'<>]+")

_lock = threading.RLock()
_auth = {}          # ключ профиля -> {"t": когда прочитано, "info": {...}}
_checking = set()
_logins = {}        # ключ профиля -> Login


def base_dir():
    return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "VintagestoryData", "claudebot-claude")


def _argv(*args):
    """Команда программы claude (подменяется в тестах)."""
    import brains
    exe = brains.find_claude()
    if not exe:
        raise RuntimeError("Программа claude не найдена на этом ПК")
    return [exe] + list(args)


def _env(p):
    return ca.env_of(p, ca._clean(os.environ))


def _key(p):
    return "%s|%s" % (p["name"], p.get("dir") or "")


def _kill(proc):
    try:
        if proc.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, creationflags=NO_WINDOW,
                               timeout=15)
            proc.kill()
    except Exception:      # noqa: BLE001
        pass


# ---------- состояние входа (claude auth status) ----------
def _read_auth(p):
    """Ответ `claude auth status` для профиля: {"loggedIn", "email", "plan", "expires"}."""
    info = {"loggedIn": False, "email": None, "plan": None, "expires": None}
    if p.get("dir") and not os.path.isdir(p["dir"]):
        return info
    try:
        r = subprocess.run(_argv("auth", "status"), capture_output=True, text=True, encoding="utf-8", timeout=30,
                           env=_env(p), creationflags=NO_WINDOW)
        j = ca.cli_json(r.stdout)
    except Exception:      # noqa: BLE001
        return info
    info["loggedIn"] = bool(j.get("loggedIn"))
    info["email"] = j.get("email")
    info["plan"] = j.get("planTier") or j.get("subscriptionType")
    info["expires"] = j.get("loginExpiresAt")
    return info


def _refresh(p):
    k = _key(p)
    try:
        info = _read_auth(p)
    finally:
        with _lock:
            _checking.discard(k)
    with _lock:
        _auth[k] = {"t": time.time(), "info": info}
    return info


def _forget(p):
    with _lock:
        _auth.pop(_key(p), None)


def _cached(p, force=False):
    """(сведения или None, идёт ли чтение). Чтение — в фоне, не ждём."""
    k = _key(p)
    with _lock:
        c = _auth.get(k)
        fresh = c is not None and time.time() - c["t"] < CACHE_SEC and not force
        if fresh:
            return c["info"], False
        if k not in _checking:
            _checking.add(k)
            threading.Thread(target=_refresh, args=(p,), daemon=True, name="claude-auth").start()
        return (c["info"] if c else None), True


# ---------- вход ----------
class Login:
    def __init__(self, p):
        self.p = p
        self.state = "waiting"
        self.url = None
        self.lines = []
        self.t0 = time.time()
        self.t1 = None
        self.proc = subprocess.Popen(_argv("auth", "login", "--claudeai"), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1,
                                     env=_env(p), creationflags=NO_WINDOW)
        threading.Thread(target=self._read, daemon=True, name="claude-login").start()
        self.timer = threading.Timer(LOGIN_SEC, self._timeout)
        self.timer.daemon = True
        self.timer.start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                line = line.rstrip("\r\n")
                if not line.strip():
                    continue
                self.lines.append(line)
                del self.lines[:-30]
                if self.url is None:
                    m = URL_RE.search(line)
                    if m:
                        self.url = m.group(0)
        except Exception:      # noqa: BLE001
            pass
        code = self.proc.wait()
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                pipe.close()
            except Exception:      # noqa: BLE001
                pass
        if self.state == "waiting":
            ok = False
            if code == 0:
                ok = bool(_refresh(self.p).get("loggedIn"))
            self.state = "ok" if ok else "failed"
            if not ok and code == 0:
                self.lines.append("Программа закончила вход, но аккаунт не вошёл")
        self.t1 = time.time()
        self.timer.cancel()
        _forget(self.p)

    def _timeout(self):
        if self.proc.poll() is None and self.state == "waiting":
            self.state = "failed"
            self.lines.append("Вход не закончен за 10 минут — оборван")
            _kill(self.proc)

    def cancel(self):
        if self.state == "waiting":
            self.state = "failed"
            self.lines.append("Отменено")
        _kill(self.proc)

    def send_code(self, code):
        self.proc.stdin.write(code + "\n")
        self.proc.stdin.flush()

    def view(self):
        return {"state": self.state, "url": self.url, "lines": self.lines[-6:]}


def _login_view(p):
    with _lock:
        lg = _logins.get(_key(p))
    if lg is None:
        return None
    if lg.state != "waiting" and lg.t1 and time.time() - lg.t1 > KEEP_RESULT:
        return None
    return lg.view()


# ---------- профили на всех серверах ----------
def _datas(panel_data, fleet_datas):
    out = [str(d) for d in (fleet_datas or []) if d] or [str(panel_data)]
    seen, res = set(), []
    for d in out:
        if d not in seen:
            seen.add(d)
            res.append(d)
    return res


def _sync(datas):
    """В файлах остальных серверов есть все профили первого."""
    first = ca.load(datas[0])
    for d in datas[1:]:
        cfg = ca.load(d)
        have = {p["name"] for p in cfg["profiles"]}
        miss = [p for p in first["profiles"] if p["name"] not in have]
        if miss:
            cfg["profiles"] += [dict(p) for p in miss]
            ca.save(d, cfg)


def _err(text):
    return {"ok": False, "error": text}


def status(panel_data, fleet_datas=None, refresh=False):
    datas = _datas(panel_data, fleet_datas)
    cfg = ca.load(datas[0])
    now = time.time()
    out, checking = [], False
    for p in cfg["profiles"]:
        info, busy = _cached(p, refresh)
        checking = checking or busy
        info = info or {}
        lim = float(cfg.get("limited", {}).get(p["name"]) or 0)
        out.append({"name": p["name"], "dir": p.get("dir"), "system": not p.get("dir"),
                    "active": p["name"] == cfg.get("active"), "limitedUntil": lim if lim > now else None,
                    "loggedIn": bool(info.get("loggedIn")), "email": info.get("email"), "plan": info.get("plan"),
                    "expires": info.get("expires"), "known": bool(info), "login": _login_view(p)})
    try:
        import brains
        cli = bool(brains.find_claude())      # once per view, not per profile
    except Exception:      # noqa: BLE001
        cli = True      # cannot tell: say nothing rather than a false alarm
    return {"ok": True, "profiles": out, "checking": checking, "servers": len(datas), "cli": cli}


def action(panel_data, fleet_datas, a):
    datas = _datas(panel_data, fleet_datas)
    op = a.get("op")
    cfg = ca.load(datas[0])
    name = str(a.get("name") or "").strip()
    p = ca.profile(cfg, name)
    if op == "add":
        if not NAME_RE.match(name):
            return _err("Имя — короткое, латиницей: буквы a–z, цифры и дефис, до 24 знаков")
        if p:
            return _err("Аккаунт с таким именем уже есть")
        folder = os.path.join(base_dir(), name)
        os.makedirs(folder, exist_ok=True)
        _sync(datas)
        for d in datas:
            c = ca.load(d)
            if not ca.profile(c, name):
                c["profiles"].append({"name": name, "dir": folder})
                ca.save(d, c)
        return {"ok": True, "info": "Аккаунт «%s» добавлен — теперь в него нужно войти" % name}
    if p is None:
        return _err("Нет такого аккаунта")
    if op == "login":
        with _lock:
            old = _logins.get(_key(p))
            if old is not None and old.state == "waiting" and old.proc.poll() is None:
                return _err("Вход в этот аккаунт уже идёт")
            if p.get("dir"):
                os.makedirs(p["dir"], exist_ok=True)
            try:
                _logins[_key(p)] = Login(p)
            except Exception as e:      # noqa: BLE001
                return _err("Не удалось запустить вход: %s" % e)
        return {"ok": True, "info": "Вход начат"}
    if op in ("code", "cancel"):
        with _lock:
            lg = _logins.get(_key(p))
        if lg is None or lg.state != "waiting":
            return _err("Вход в этот аккаунт сейчас не идёт")
        if op == "cancel":
            lg.cancel()
            return {"ok": True, "info": "Вход отменён"}
        code = str(a.get("code") or "").strip()
        if not code:
            return _err("Код пустой")
        try:
            lg.send_code(code)
        except Exception as e:      # noqa: BLE001
            return _err("Код не передан: %s" % e)
        return {"ok": True, "info": "Код отправлен"}
    if op == "logout":
        if not p.get("dir"):
            return _err("Из системного входа этого ПК выходить нельзя: вместе с ним выйдет и Claude Code на этом ПК. "
                        "Заведите другой аккаунт («+ Другой аккаунт») и сделайте его главным.")
        with _lock:
            lg = _logins.get(_key(p))
        if lg is not None and lg.state == "waiting":
            lg.cancel()
        try:
            r = subprocess.run(_argv("auth", "logout"), capture_output=True, text=True, encoding="utf-8", timeout=30,
                               env=_env(p), creationflags=NO_WINDOW)
        except Exception as e:      # noqa: BLE001
            return _err("Не вышло: %s" % e)
        _forget(p)
        if r.returncode != 0:
            return _err("Программа не вышла из аккаунта: %s" % ((r.stdout or "") + (r.stderr or "")).strip()[-200:])
        return {"ok": True, "info": "Вышли из аккаунта «%s»" % name}
    if op == "use":
        info = _refresh(p)
        if not info.get("loggedIn"):
            return _err("В этот аккаунт ещё не вошли")
        _sync(datas)
        for d in datas:
            ca.use(d, name)
        return {"ok": True, "info": "Главный аккаунт — «%s»; агенты перейдут на него в течение минуты" % name}
    if op == "remove":
        if not p.get("dir"):
            return _err("Системный вход этого ПК не убирается")
        if cfg.get("active") == name:
            return _err("Это главный аккаунт: сначала сделайте главным другой")
        lg = _logins.get(_key(p))
        if lg is not None and lg.state == "waiting":
            lg.cancel()
        for d in datas:
            c = ca.load(d)
            c["profiles"] = [x for x in c["profiles"] if x["name"] != name]
            c.setdefault("limited", {}).pop(name, None)
            if c.get("active") == name and c["profiles"]:
                c["active"] = c["profiles"][0]["name"]
            ca.save(d, c)
        _forget(p)
        return {"ok": True, "info": "Аккаунт «%s» убран из списка; папка %s осталась на диске" % (name, p.get("dir"))}
    return _err("Неизвестное действие")
