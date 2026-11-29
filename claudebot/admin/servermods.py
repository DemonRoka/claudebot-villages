"""Моды одного сервера — вкладка «Сервер → Моды» (10.11, docs/one-folder-package-plan.md, «Свои моды у каждого
сервера»).

Сервер берёт моды из папок ModPaths своего serverconfig.json: моды самой игры («Mods» у игры) и <данные>\\Mods.
Здесь — только <данные>\\Mods:
  - выключить — перенести мод в <данные>\\Mods-off (её нет в ModPaths, сервер её не видит), включить — обратно;
  - убрать — перенести в <данные>\\Mods-archive\\<дата>-<имя> (не удалять: вернуть можно руками);
  - добавить — zip с modinfo.json (свой файл со страницы или копия из папки модов игрока; сама папка игрока на сервер
    не попадает: там и клиентские моды).
Наш мод claudebot всегда в списке, его не выключить и не убрать. Изменения сервер видит только после перезапуска.
"""
import datetime as dt
import io
import json
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

APPDATA = Path(os.environ.get("APPDATA", ""))
GAME_MODS = APPDATA / "Vintagestory" / "Mods"
PLAYER_MODS = APPDATA / "VintagestoryData" / "Mods"
OURS = "claudebot"
MAX_ZIP = 200 * 1024 * 1024
SIDES = {"client": "клиентский", "server": "серверный", "universal": "общий"}


def folders(data):
    data = Path(data)
    return data / "Mods", data / "Mods-off", data / "Mods-archive"


def _modinfo(text):
    try:
        d = json.loads(text)
        return {str(k).lower(): v for k, v in d.items()} if isinstance(d, dict) else {}
    except ValueError:
        out = {}            # modinfo.json бывает с комментариями или висячими запятыми — игра такие прощает
        for k in ("modid", "name", "version", "side", "description"):
            m = re.search(r'"%s"\s*:\s*"([^"]*)"' % k, text, re.I)
            if m:
                out[k] = m.group(1)
        return out


def info(path):
    """Что за мод лежит по этому пути: папка, zip, dll или cs."""
    path = Path(path)
    rec = {"file": path.name, "kind": "folder" if path.is_dir() else path.suffix.lower().lstrip(".") or "?",
           "name": path.stem if path.is_file() else path.name, "modid": "", "version": "", "side": "", "error": ""}
    try:
        mi = {}
        if path.is_dir():
            f = path / "modinfo.json"
            if f.is_file():
                mi = _modinfo(f.read_text(encoding="utf-8-sig", errors="replace"))
        elif rec["kind"] == "zip":
            with zipfile.ZipFile(path) as z:
                name = next((n for n in z.namelist() if n.lower() == "modinfo.json"), None)
                if name:
                    mi = _modinfo(z.read(name).decode("utf-8-sig", errors="replace"))
                elif not any(n.lower().endswith(".dll") for n in z.namelist()):
                    rec["error"] = "в zip нет modinfo.json"
        rec.update({k: str(mi.get(k) or "") for k in ("modid", "version", "side")})
        rec["name"] = str(mi.get("name") or rec["name"])
    except (OSError, zipfile.BadZipFile) as e:
        rec["error"] = f"не читается: {e}"
    rec["ours"] = is_ours(path, rec)
    rec["sideWord"] = SIDES.get(rec["side"].lower(), "")
    return rec


def is_ours(path, rec=None):
    rec = rec or {}
    return Path(path).name.lower() == OURS or str(rec.get("modid") or "").lower() == OURS


def _list(folder):
    if not folder.is_dir():
        return []
    items = [p for p in folder.iterdir() if p.is_dir() or p.suffix.lower() in (".zip", ".dll", ".cs")]
    return sorted((info(p) for p in items), key=lambda r: (not r["ours"], r["name"].lower()))


def listing(data):
    on, off, _arc = folders(data)
    cfg = jsonio.read(Path(data) / "serverconfig.json", {}, kind=dict, encoding="utf-8-sig")
    paths = cfg.get("ModPaths") or []
    own = os.path.normcase(os.path.abspath(str(on)))
    other = [p for p in paths if p != "Mods" and os.path.normcase(os.path.abspath(p)) != own]
    mods, offs = _list(on), _list(off)
    have = {r["file"].lower() for r in mods + offs} | {r["modid"].lower() for r in mods + offs if r["modid"]}
    player = [r for r in _list(PLAYER_MODS) if r["kind"] == "zip" and not r["ours"]
              and r["file"].lower() not in have and (not r["modid"] or r["modid"].lower() not in have)]
    game = sorted(p.stem for p in GAME_MODS.glob("*.dll")) if GAME_MODS.is_dir() else []
    return {"ok": True, "folder": str(on), "mods": mods, "off": offs, "player": player, "game": game,
            "modPaths": paths, "ownInPaths": any(os.path.normcase(os.path.abspath(p)) == own for p in paths if p != "Mods"),
            "otherPaths": other}


def _pick(folder, name):
    """Файл или папка мода по имени из списка — только прямо в этой папке."""
    name = str(name or "")
    if not name or name in (".", "..") or re.search(r"[\\/:]", name):
        return None
    p = folder / name
    return p if p.exists() or os.path.islink(str(p)) else None


def _busy(e):
    return ("Сервер держит этот мод открытым — выключите сервер и повторите" if isinstance(e, PermissionError)
            else f"Не вышло: {e}")


def set_on(data, name, on):
    src_dir, dst_dir = (folders(data)[1], folders(data)[0]) if on else folders(data)[:2]
    p = _pick(src_dir, name)
    if p is None:
        return "Такого мода нет" + (" среди выключенных" if on else "")
    if not on and is_ours(p, info(p)):
        return "Наш мод claudebot не выключается — без него не будет жителей"
    dst = dst_dir / p.name
    if dst.exists():
        return f"В {dst_dir.name} уже есть {p.name}"
    dst_dir.mkdir(exist_ok=True)
    try:
        os.replace(str(p), str(dst))
    except OSError as e:
        return _busy(e)
    return None


def remove(data, name):
    on, off, arc = folders(data)
    p = _pick(on, name) or _pick(off, name)
    if p is None:
        return "Такого мода нет"
    if is_ours(p, info(p)):
        return "Наш мод claudebot не убирается"
    arc.mkdir(exist_ok=True)
    dst = arc / f"{dt.datetime.now():%Y-%m-%d-%H%M%S}-{p.name}"
    try:
        os.replace(str(p), str(dst))
    except OSError as e:
        return _busy(e)
    return {"ok": True, "info": f"Мод {p.name} убран в {arc.name}\\{dst.name}."}


def _check_zip(blob):
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
        names = z.namelist()
    except zipfile.BadZipFile:
        return None, "Это не zip"
    mi = next((n for n in names if n.lower() == "modinfo.json"), None)
    if mi is None and not any(n.lower().endswith(".dll") and "/" not in n for n in names):
        return None, "В zip нет modinfo.json — это не мод игры"
    return (_modinfo(z.read(mi).decode("utf-8-sig", errors="replace")) if mi else {}), None


def add_zip(data, filename, blob):
    filename = Path(str(filename or "")).name
    if not filename.lower().endswith(".zip") or re.search(r'[<>:"|?*]', filename):
        return "Нужен файл .zip"
    if len(blob) > MAX_ZIP:
        return "Файл больше 200 МБ"
    mi, err = _check_zip(blob)
    if err:
        return err
    on, off, _arc = folders(data)
    modid = str(mi.get("modid") or "").lower()
    if modid == OURS:
        return "Наш мод claudebot уже стоит ссылкой — его обновляет выкат, не zip"
    for r in _list(on) + _list(off):
        if r["file"].lower() == filename.lower() or (modid and r["modid"].lower() == modid):
            return f"Этот мод уже есть: {r['file']}" + (" (выключен)" if r in _list(off) else "") + " — сначала уберите его"
    on.mkdir(parents=True, exist_ok=True)
    (on / filename).write_bytes(blob)
    side = str(mi.get("side") or "").lower()
    warn = " Это клиентский мод — серверу он обычно не нужен." if side == "client" else ""
    return {"ok": True, "info": f"Мод {mi.get('name') or filename} {mi.get('version') or ''} добавлен.{warn}".replace("  ", " ")}


def add_from_player(data, filename):
    p = _pick(PLAYER_MODS, filename)
    if p is None or not p.is_file() or p.suffix.lower() != ".zip":
        return "Такого zip нет в папке модов игрока"
    return add_zip(data, p.name, p.read_bytes())


def action(data, a):
    op = a.get("op")
    if op in ("on", "off"):
        err = set_on(data, a.get("file"), op == "on")
        return err or {"ok": True, "info": f"Мод {a.get('file')} " + ("включён." if op == "on" else "выключен (лежит в Mods-off).")}
    if op == "remove":
        return remove(data, a.get("file"))
    if op == "upload":
        import base64
        try:
            blob = base64.b64decode(a.get("b64") or "", validate=True)
        except ValueError:
            return "Файл не дошёл"
        return add_zip(data, a.get("name"), blob)
    if op == "player":
        return add_from_player(data, a.get("file"))
    return f"Неизвестное действие {op}"
