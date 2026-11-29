"""Список серверов уголка админа (10.11, docs/one-folder-package-plan.md, «Несколько серверов», шаг 8а).

Панель держит несколько серверов: у каждого своя папка данных, свой порт игры, свой мир и свой список модов. Список
лежит не в коде, а в данных игрока: %APPDATA%\\VintagestoryData\\claudebot-servers.json (другой файл — CLAUDEBOT_SERVERS
или --servers у панели). Записи:

    {"id": "s1", "name": "Наш", "data": "C:\\...\\VintageStoryServer", "port": 42420,
     "exe": "...\\VintagestoryServer.exe", "world": "...\\Saves\\мир.vcdbs", "managed": false}

managed — папку создала панель («Новый сервер»): у такого сервера панель при каждом запуске проверяет ModPaths и
ссылку на мод и чинит их. Чужие папки (первый сервер, добавленные готовые) она не переписывает.

Моды нового сервера (открытый вопрос 1 плана): в ModPaths только моды самой игры («Mods» у игры) и <данные>\\Mods.
Папку модов игрока туда не добавлять — на сервер попали бы клиентские моды. Наш мод попадает в <данные>\\Mods ссылкой-
папкой (junction) на папку мода игрока; пока мода там нет (до перехода «Наш» на новую раскладку) — на мод первого
сервера.

Здесь только файлы и проверки, без процессов: процессы держит admin_panel.py.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import uuid
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

APPDATA = Path(os.environ.get("APPDATA", ""))
GAME_DIR = APPDATA / "Vintagestory"
PLAYER_DATA = APPDATA / "VintagestoryData"
PLAYER_MOD = PLAYER_DATA / "Mods" / "claudebot"         # мод лежит у игрока (с 10.11)
OWN_MOD = Path(__file__).resolve().parents[1]           # папка мода, из которой запущена панель (claudebot/)
DEFAULT_LIST = PLAYER_DATA / "claudebot-servers.json"
DEFAULT_EXE = GAME_DIR / "VintagestoryServer.exe"
PORT_RANGE = (42430, 42500)     # свободный порт для нового сервера ищется здесь (42420 — «Наш»)
NO_WINDOW = 0x08000000

_TR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
               ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t",
                "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def list_path(explicit=None):
    return Path(explicit or os.environ.get("CLAUDEBOT_SERVERS") or DEFAULT_LIST)


def slug(name):
    s = "".join(_TR.get(c, c) for c in str(name).lower())
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:32] or "server"


def norm(p):
    return os.path.normcase(os.path.abspath(str(p))).rstrip("\\/")


def read_config(data):
    return jsonio.read(Path(data) / "serverconfig.json", {}, kind=dict, encoding="utf-8-sig")


def config_port(data):
    try:
        return int(read_config(data).get("Port"))
    except (TypeError, ValueError):
        return None


def config_world(data):
    return ((read_config(data).get("WorldConfig") or {}).get("SaveFileLocation")) or ""


def entry(id, name, data, port, exe=None, world=None, managed=False):
    return {"id": id, "name": name, "data": str(data), "port": int(port), "exe": str(exe or DEFAULT_EXE),
            "world": world if world is not None else config_world(data), "managed": bool(managed)}


def load(path, first_data, first_port, first_exe=None, first_name="Наш"):
    """Список серверов. Файла нет — создать его с одним сервером (тем, с которым панель работала до 10.11)."""
    path = Path(path)
    d = jsonio.read(path, None, kind=dict)
    servers = [s for s in (d.get("servers") or []) if isinstance(s, dict) and s.get("id") and s.get("data")] if d else None
    if servers:
        for s in servers:
            s.setdefault("name", s["id"])
            s.setdefault("exe", str(DEFAULT_EXE))
            s.setdefault("managed", False)
            try:
                s["port"] = int(s.get("port") or config_port(s["data"]) or 0)
            except (TypeError, ValueError):
                s["port"] = config_port(s["data"]) or 0
        return servers
    # A first server whose folder has no mod of its own (a downloaded mod, «Открыть панель.cmd» without a path): the
    # panel looks after its Mods like a «Новый сервер» — a link to the mod it runs from (28.11, for other people).
    own_mod = (Path(first_data) / "Mods" / "claudebot").exists()
    name = first_name if own_mod else "Мой сервер"      # (someone else's first server is not «Наш» — 29.11)
    servers = [entry("s1", name, first_data, config_port(first_data) or first_port, first_exe, managed=not own_mod)]
    save(path, servers)
    return servers


def save(path, servers):
    jsonio.write(Path(path), {"servers": servers}, indent=1)


def find(servers, sid):
    return next((s for s in servers if s["id"] == sid), None)


def new_id(servers):
    used = {s["id"] for s in servers}
    n = 1
    while f"s{n}" in used:
        n += 1
    return f"s{n}"


def port_owner(servers, port, skip=None):
    """Сервер из списка с этим портом (кроме skip) или None."""
    return next((s for s in servers if s["id"] != skip and int(s.get("port") or 0) == int(port)), None)


def listening_ports():
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=10,
                             creationflags=NO_WINDOW if os.name == "nt" else 0).stdout
    except Exception:       # noqa: BLE001
        return set()
    ports = set()
    for ln in out.splitlines():
        p = ln.split()
        if len(p) >= 4 and p[3] == "LISTENING":
            try:
                ports.add(int(p[1].rsplit(":", 1)[-1]))
            except ValueError:
                pass
    return ports


def port_free_here(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind(("0.0.0.0", int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def free_port(servers, busy=None):
    """Порт для нового сервера: не у сервера из списка и сейчас никем не занят."""
    busy = listening_ports() if busy is None else busy
    taken = {int(s.get("port") or 0) for s in servers}
    for p in range(*PORT_RANGE):
        if p not in taken and p not in busy and port_free_here(p):
            return p
    return None


def default_folder(servers, name):
    base = Path(servers[0]["data"]).parent if servers else PLAYER_DATA
    stem = "VintageStoryServer-" + slug(name)
    path, n = base / stem, 2
    while path.exists() or any(norm(s["data"]) == norm(path) for s in servers):
        path, n = base / f"{stem}-{n}", n + 1
    return path


def check_folder(servers, data, must_exist):
    """Текст ошибки или None. Две записи на одну папку — две службы и два сервера на одних данных."""
    data = Path(data)
    if not data.is_absolute():
        return "Нужен полный путь к папке, например C:\\Games\\МойСервер"
    for s in servers:
        a, b = norm(s["data"]), norm(data)
        if a == b:
            return f"Эта папка уже в списке — сервер «{s['name']}»"
        if b.startswith(a + os.sep) or a.startswith(b + os.sep):
            return f"Папка вложена в папку сервера «{s['name']}» ({s['data']}) — нужна отдельная"
    if must_exist:
        if not (data / "serverconfig.json").is_file():
            return "В папке нет serverconfig.json — это не папка сервера"
    elif data.exists() and any(data.iterdir()):
        return f"Папка {data} уже есть и не пуста — выберите новую"
    return None


def check_name(servers, name, skip=None):
    name = (name or "").strip()
    if not name:
        return "Нужно имя сервера"
    if len(name) > 40:
        return "Имя длиннее 40 знаков"
    if any(s["name"].lower() == name.lower() and s["id"] != skip for s in servers):
        return f"Сервер «{name}» уже есть"
    return None


# ---------- моды сервера: <данные>\Mods и ссылка на наш мод ----------

def mod_source(servers):
    """Куда ведёт ссылка на мод: папка мода у игрока; пока её нет — мод первого сервера (там его выкатывает
    deploy_mod.py)."""
    if (PLAYER_MOD / "modinfo.json").is_file():
        return PLAYER_MOD
    for s in servers:
        cand = Path(s["data"]) / "Mods" / "claudebot"
        if not s.get("managed") and (cand / "modinfo.json").is_file() and not is_junction(cand):
            return cand
    for s in servers:               # первый сервер сам со ссылкой — туда же, куда она ведёт
        t = link_target(Path(s["data"]) / "Mods" / "claudebot")
        if t and (Path(t) / "modinfo.json").is_file():
            return Path(t)
    own = OWN_MOD                   # мод, скачанный и распакованный куда угодно: панель запущена из него (28.11)
    if (own / "modinfo.json").is_file():
        return own
    return None


def is_junction(path):
    path = str(path)
    try:
        if hasattr(os.path, "isjunction"):          # Python 3.12+
            return os.path.isjunction(path) or os.path.islink(path)
        st = os.lstat(path)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400) or os.path.islink(path)    # REPARSE_POINT
    except OSError:
        return False


def link_target(path):
    try:
        t = os.readlink(str(path))
        return t[4:] if t.startswith("\\\\?\\") else t
    except (OSError, ValueError):
        return None


def make_junction(link, target):
    """Ссылка-папка без прав администратора (mklink /J)."""
    link, target = Path(link), Path(target)
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return
    except (ImportError, AttributeError, OSError):
        pass
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True,
                       creationflags=NO_WINDOW if os.name == "nt" else 0)
    if r.returncode != 0 or not link.exists():
        raise OSError((r.stdout + r.stderr).strip() or "mklink /J не сработал")


def mod_paths(data):
    return ["Mods", str(Path(data) / "Mods")]


def fix_mods(srv, servers):
    """Для сервера, созданного панелью: ModPaths — только моды игры и <данные>\\Mods; в <данные>\\Mods\\claudebot —
    ссылка на наш мод. Возвращает список того, что исправлено, или бросает OSError с понятным текстом."""
    data = Path(srv["data"])
    done = []
    cfg_path = data / "serverconfig.json"
    cfg = read_config(data)
    if not cfg_path.exists():
        # A first server of a downloaded mod (an empty folder, «Открыть панель.cmd»): the game's own full default
        # config, with the port the list gives it (`--setconfig` makes it and exits) — else the game made its own with
        # port 42420 whatever the list said (29.11, the package test from scratch: a crash on a port taken by another;
        # a config written here from nothing lacked the game's player roles and killed the server).
        data.mkdir(parents=True, exist_ok=True)
        exe = Path(srv.get("exe") or DEFAULT_EXE)
        try:
            subprocess.run([str(exe), "--dataPath", str(data), "--setconfig={ Port: %d }" % int(srv["port"])],
                           cwd=str(exe.parent), capture_output=True, timeout=120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as ex:
            raise OSError("Не вышло создать serverconfig.json сервером игры (%s): %s" % (exe, ex))
        cfg = read_config(data)
        if not cfg:
            raise OSError("Сервер игры не создал serverconfig.json в " + str(data))
        done.append("serverconfig.json (порт %s)" % cfg.get("Port"))
    if cfg and cfg.get("ModPaths") != mod_paths(data):
        cfg["ModPaths"] = mod_paths(data)
        jsonio.write(cfg_path, cfg, indent=2)
        done.append("ModPaths")
    src = mod_source([s for s in servers if s["id"] != srv["id"]])
    link = data / "Mods" / "claudebot"
    if src is None:
        if not (link / "modinfo.json").is_file():
            raise OSError("Не нашла наш мод: нет ни " + str(PLAYER_MOD) + ", ни мода у первого сервера")
        return done
    if is_junction(link):
        t = link_target(link)
        if t and norm(t) == norm(src) and (link / "modinfo.json").is_file():
            return done
        os.rmdir(str(link))         # убирает только ссылку, не содержимое мода
    elif link.exists():
        return done                 # настоящая папка мода — её положил человек, не трогаем
    make_junction(link, src)
    done.append("ссылка на мод → " + str(src))
    return done


# ---------- «Новый сервер» ----------

TEMPLATE_DROP = ("LastLaunchMods", "LastLaunchPlaystyle", "Password", "DefaultSpawn", "TemporaryIpBlockList",
                 "StartupCommands", "ServerUrl", "VhIdentifier")


def make_config(template, name, port, data, world_name, seed):
    """serverconfig.json нового сервера: правила мира и роли — как у первого сервера (если он есть), порт, моды,
    новый мир — свои."""
    cfg = json.loads(json.dumps(template)) if template else {}
    for k in TEMPLATE_DROP:
        cfg.pop(k, None)
    cfg.update({
        "ServerName": name, "Port": int(port), "ModPaths": mod_paths(data), "AdvertiseServer": False,
        "Upnp": False, "PassTimeWhenEmpty": False, "ServerIdentifier": str(uuid.uuid4()),
        "MaxChunkRadius": min(int(cfg.get("MaxChunkRadius") or 12), 12), "WhitelistMode": cfg.get("WhitelistMode", 0),
    })
    wc = dict(cfg.get("WorldConfig") or {})
    wc.update({"Seed": str(seed or ""), "WorldName": world_name,
               "SaveFileLocation": str(Path(data) / "Saves" / (slug(world_name) + ".vcdbs")),
               "PlayStyle": wc.get("PlayStyle") or "surviveandbuild",
               "PlayStyleLangCode": wc.get("PlayStyleLangCode") or "preset-surviveandbuild",
               "WorldType": wc.get("WorldType") or "standard", "DisabledMods": [], "RepairMode": False})
    wc.pop("CreatedByPlayerName", None)
    wc.setdefault("AllowCreativeMode", True)
    wc.setdefault("MapSizeY", 256)
    cfg["WorldConfig"] = wc
    return cfg


# ---------- готовый мир для нового сервера: копия .vcdbs (с -wal и -shm) ----------

WORLD_DIRS = (("Saves", "мир"), ("Backups", "копия"), ("BackupSaves", "копия игры"))


def world_sources(servers, running=()):
    """Миры, которые можно скопировать новому серверу: сохранения и копии серверов из списка. running — id запущенных:
    их текущий мир (открыт сервером) копировать нельзя, только их копии."""
    out = []
    for s in servers:
        live = norm(config_world(s["data"]) or "-")
        for sub, kind in WORLD_DIRS:
            folder = Path(s["data"]) / sub
            if not folder.is_dir():
                continue
            for f in folder.glob("*.vcdbs"):
                try:
                    st = f.stat()
                except OSError:
                    continue
                busy = s["id"] in running and norm(f) == live
                out.append({"path": str(f), "server": s["name"], "kind": kind, "current": norm(f) == live,
                            "busy": busy, "size": st.st_size, "mtime": st.st_mtime})
    out.sort(key=lambda w: (w["server"], w["kind"] != "мир", -w["mtime"]))
    return out


def world_files(src):
    src = Path(src)
    return [p for p in (src, Path(str(src) + "-wal"), Path(str(src) + "-shm")) if p.is_file()]


def check_world(servers, src, busy_worlds=()):
    """Текст отказа или None. Мир, открытый работающим сервером, не копируется: копия файла SQLite посреди записи
    бывает битой — берите его копию из Backups или выключите тот сервер."""
    src = Path(str(src or "").strip().strip('"'))
    if not src.is_absolute() or src.suffix.lower() != ".vcdbs":
        return "Нужен полный путь к файлу мира .vcdbs"
    if not src.is_file():
        return f"Нет файла {src}"
    if norm(src) in {norm(b) for b in busy_worlds}:
        return ("Этот мир сейчас открыт работающим сервером — копировать его нельзя. Возьмите копию из его Backups "
                "или выключите тот сервер")
    return None


def copy_world(src, data):
    """Копия мира с -wal и -shm в <данные>\\Saves. Оригинал не трогается. Возвращает путь копии."""
    src = Path(src)
    files = world_files(src)
    need = sum(f.stat().st_size for f in files)
    free = shutil.disk_usage(str(Path(data).anchor or data)).free
    if free < need * 1.1 + 200 * 1024 * 1024:
        raise OSError(f"мало места на диске: нужно {need / 2**30:.1f} ГБ, свободно {free / 2**30:.1f} ГБ")
    dst = Path(data) / "Saves" / src.name
    for f in files:
        shutil.copy2(str(f), str(dst) + str(f)[len(str(src)):])
    return dst


def create(servers, name, data=None, port=None, world=None, seed=None, exe=None, copy_from=None, busy_worlds=()):
    """Создаёт папку нового сервера и возвращает (запись, None) или (None, текст ошибки). Список не сохраняет.
    copy_from — готовый мир (.vcdbs): его копия с -wal/-shm становится миром нового сервера."""
    name = (name or "").strip()
    err = check_name(servers, name)
    if err:
        return None, err
    if copy_from:
        err = check_world(servers, copy_from, busy_worlds)
        if err:
            return None, err
        copy_from = Path(str(copy_from).strip().strip('"'))
    data = Path(data) if data else default_folder(servers, name)
    err = check_folder(servers, data, must_exist=False)
    if err:
        return None, err
    if port in (None, ""):
        port = free_port(servers)
        if port is None:
            return None, f"Нет свободного порта в {PORT_RANGE[0]}–{PORT_RANGE[1] - 1}"
    try:
        port = int(port)
    except (TypeError, ValueError):
        return None, "Порт — число"
    if not 1024 <= port <= 65535:
        return None, "Порт — от 1024 до 65535"
    other = port_owner(servers, port)
    if other:
        return None, f"Порт {port} уже у сервера «{other['name']}»"
    if port in listening_ports():
        return None, f"Порт {port} сейчас занят другой программой"
    if mod_source(servers) is None:
        return None, "Не нашла наш мод: нет ни " + str(PLAYER_MOD) + ", ни мода у первого сервера"
    template = read_config(servers[0]["data"]) if servers else {}
    world = (world or "").strip() or (copy_from.stem if copy_from else name)
    created = not data.exists()
    try:
        (data / "Mods").mkdir(parents=True, exist_ok=True)
        (data / "Saves").mkdir(exist_ok=True)
        (data / "claudebots").mkdir(exist_ok=True)     # служба жителей (service.py) держит в ней замок — без неё не встаёт
        cfg = make_config(template, name, port, data, world, seed)
        if copy_from:
            cfg["WorldConfig"]["SaveFileLocation"] = str(copy_world(copy_from, data))
        (data / "serverconfig.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        srv = entry(new_id(servers), name, data, port, exe, managed=True)
        fix_mods(srv, servers)
    except OSError as e:
        if created:
            _remove_new(data)
        return None, f"Не вышло создать {data}: {e}"
    return srv, None


def _remove_new(data):
    """Убрать только что созданную папку: сначала ссылку на мод (rmdir), чтобы не задеть сам мод."""
    link = Path(data) / "Mods" / "claudebot"
    if is_junction(link):
        try:
            os.rmdir(str(link))
        except OSError:
            return
    if not is_junction(link):
        shutil.rmtree(str(data), ignore_errors=True)


def add_existing(servers, name, data, exe=None):
    """Готовая папка сервера (песочница, стенд) — в список. Её файлы не меняются."""
    data = Path(data)
    err = check_folder(servers, data, must_exist=True) or check_name(servers, name)
    if err:
        return None, err
    port = config_port(data)
    if not port:
        return None, "В serverconfig.json нет порта (Port)"
    other = port_owner(servers, port)
    if other:
        return None, (f"У этого сервера порт {port}, как у «{other['name']}» — два сервера на одном порту не запустятся. "
                      "Поменяйте Port в его serverconfig.json")
    return entry(new_id(servers), name.strip(), data, port, exe), None
