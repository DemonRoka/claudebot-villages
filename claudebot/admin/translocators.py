"""Телепорты (статические транслокаторы) мира для уголка админа.

Сохранение читается только на чтение: SQLite сам собирает целостный снимок вместе с -wal, поэтому
читать можно при работающем сервере. Что сервер ещё не сохранил, сюда не попадёт.

Транслокатор хранится в чанке как блок-сущность класса StaticTranslocator: поле 8 ServerChunk,
в нём имя класса строкой .NET и TreeAttribute. Рабочий = canTele и repairState >= 4 и есть цель.
У совсем сломанных блок-сущности нет вовсе, а начатые (вставлены детали, нет шестерёнок) не показываем.
Близкие транслокаторы (до STATION_RADIUS блоков по горизонтали) — одна станция, пара — одна линия.

Названия станций и линий лежат в admin-translocators.json в папке данных сервера. Станцию и линию
узнаём по координатам их транслокаторов, поэтому названия переживают повторное сканирование;
новым даём временные имена.

    python admin/translocators.py [сохранение.vcdbs]     — то же, что видит панель, текстом
"""
import math
import os
import sqlite3
import struct
import sys
import threading
import time
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

STATION_RADIUS = 256
SCAN_EVERY = 60         # пересканировать не чаще раза в минуту, если не попросили явно
PALETTE = ["#E42313", "#1B9BD1", "#3DA43F", "#9C4A98", "#E07010", "#8D5B2D", "#E8B400", "#7B8794", "#2BB3A3"]


# ---------- чтение сохранения ----------

def _varint(b, p):
    n = s = 0
    while True:
        c = b[p]
        p += 1
        n |= (c & 0x7F) << s
        s += 7
        if not c & 0x80:
            return n, p


def _fields(b):
    """Поля protobuf верхнего уровня: (номер, тип, значение)."""
    p = 0
    while p < len(b):
        key, p = _varint(b, p)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, p = _varint(b, p)
        elif wt == 1:
            v, p = b[p:p + 8], p + 8
        elif wt == 2:
            n, p = _varint(b, p)
            v, p = b[p:p + n], p + n
        elif wt == 5:
            v, p = b[p:p + 4], p + 4
        else:
            raise ValueError(f"protobuf: тип поля {wt}")
        yield f, wt, v


def _str(b, p):
    n, p = _varint(b, p)            # BinaryWriter пишет длину строки тем же 7-битным кодом
    return b[p:p + n].decode("utf-8", "replace"), p + n


_FIXED = {1: ("<i", 4), 2: ("<q", 8), 3: ("<d", 8), 4: ("<f", 4)}
_ARRAYS = {11: ("<i", 4), 12: ("<f", 4), 13: ("<d", 8), 15: ("<q", 8)}


def _tree(b, p):
    """TreeAttribute: (тип, ключ, значение)… до нулевого байта."""
    d = {}
    while True:
        t = b[p]
        p += 1
        if t == 0:
            return d, p
        k, p = _str(b, p)
        if t in _FIXED:
            fmt, n = _FIXED[t]
            v, p = struct.unpack_from(fmt, b, p)[0], p + n
        elif t == 5:
            v, p = _str(b, p)
        elif t == 6:
            v, p = _tree(b, p)
        elif t == 7:                # стопка предметов: признак null, класс, id, размер, атрибуты
            p += 1
            if b[p - 1]:
                v = None
            else:
                p += 12
                v, p = _tree(b, p)
        elif t == 8:
            n = struct.unpack_from("<h", b, p)[0]
            v, p = None, p + 2 + n
        elif t == 9:
            v, p = b[p] != 0, p + 1
        elif t in (10, 14, 16) or t in _ARRAYS:
            n, p = struct.unpack_from("<i", b, p)[0], p + 4
            if t == 10:
                v = []
                for _ in range(n):
                    s, p = _str(b, p)
                    v.append(s)
            elif t == 14:
                v = []
                for _ in range(n):
                    s, p = _tree(b, p)
                    v.append(s)
            elif t == 16:
                v, p = None, p + n
            else:
                fmt, size = _ARRAYS[t]
                v, p = None, p + n * size
        else:
            raise ValueError(f"TreeAttribute: тип {t}")
        d[k] = v


def _terrain_height(con, x, z):
    """Высота земли при генерации (WorldGenTerrainHeightMap, поле 7 ServerMapChunk): без деревьев и построек."""
    row = con.execute("select data from mapchunk where position = ?", ((z >> 5) << 27 | (x >> 5),)).fetchone()
    if not row:
        return None
    heights = []
    for f, wt, v in _fields(row[0]):
        if f != 7:
            continue
        if wt == 0:
            heights.append(v)
        else:                       # упакованный вариант
            p = 0
            while p < len(v):
                h, p = _varint(v, p)
                heights.append(h)
    return heights[(z & 31) * 32 + (x & 31)] if len(heights) == 1024 else None


def scan(save):
    """Рабочие транслокаторы: [{pos, target, surface}], координаты абсолютные."""
    con = sqlite3.connect(f"file:{Path(save).as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        found = []
        for (data,) in con.execute("select data from chunk"):
            if b"StaticTranslocator" not in data:
                continue
            for f, _, v in _fields(data):
                if f != 8:
                    continue
                v = bytes(v)
                cls, p = _str(v, 0)
                if cls != "StaticTranslocator":
                    continue
                t, _ = _tree(v, p)
                target = (t.get("teleX", 0), t.get("teleY", 0), t.get("teleZ", 0))
                if t.get("canTele") and t.get("repairState", 0) >= 4 and (target[0] or target[2]):
                    found.append(dict(pos=(t["posx"], t["posy"], t["posz"]), target=target))
        for t in found:
            t["surface"] = _terrain_height(con, t["pos"][0], t["pos"][2])
        return found
    finally:
        con.close()


# ---------- станции, линии, названия ----------

def key(pos):
    return " ".join(map(str, pos))


class Translocators:
    def __init__(self, data_dir, save_fn, spawn_fn=None, readonly=False):
        self.names_path = Path(data_dir) / "admin-translocators.json"
        self.save_fn = save_fn          # откуда взять путь к файлу мира (serverconfig может поменяться)
        self.spawn_fn = spawn_fn        # точка спавна [x, z]: у новой линии первым пишется ближний к ней конец
        self.readonly = readonly        # не записывать временные названия новых станций
        self.lock = threading.Lock()
        self.raw = None
        self.stamp = None
        self.at = 0
        self.error = None

    def _load_names(self):
        names = jsonio.read(self.names_path, {}, kind=dict)
        names.setdefault("stations", [])
        names.setdefault("lines", [])
        return names

    def _save_names(self, names):
        if self.readonly:
            return
        jsonio.write(self.names_path, names, indent=1)

    def view(self, force=False):
        save = self.save_fn()
        if not save or not Path(save).is_file():
            return dict(ok=False, error="Не найден файл мира")
        stamp = max(p.stat().st_mtime for p in (Path(save), Path(str(save) + "-wal")) if p.exists())
        with self.lock:
            if force or self.raw is None or (stamp != self.stamp and time.time() - self.at > SCAN_EVERY):
                try:
                    self.raw, self.stamp, self.at, self.error = scan(save), stamp, time.time(), None
                except (sqlite3.Error, ValueError, IndexError, struct.error) as e:
                    self.error = f"Не удалось прочитать мир: {e}"
            if self.raw is None:
                return dict(ok=False, error=self.error)
            return self._compose()

    def _compose(self):
        tls = sorted(self.raw, key=lambda t: (t["pos"][0], t["pos"][2]))
        by_pos = {t["pos"]: t for t in tls}
        out_tl = []
        for i, t in enumerate(tls):
            t["n"], t["id"] = i, f"T{i + 1}"
            out_tl.append(dict(id=t["id"], key=key(t["pos"]), pos=list(t["pos"]), surface=t["surface"]))

        pairs, unpaired = [], 0
        for t in tls:
            p = by_pos.get(t["target"])
            if not p or p["target"] != t["pos"]:
                unpaired += 1
            elif t["n"] < p["n"]:
                pairs.append((t, p))

        # станции: связные группы транслокаторов по горизонтальному расстоянию
        parent = list(range(len(tls)))

        def root(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for i, a in enumerate(tls):
            for j in range(i):
                if math.dist(a["pos"][::2], tls[j]["pos"][::2]) <= STATION_RADIUS:
                    parent[root(i)] = root(j)
        groups = {}
        for i, t in enumerate(tls):
            groups.setdefault(root(i), []).append(t)

        names, changed = self._load_names(), False
        added = dict(stations=[], lines=[])
        stations, station_of = [], {}
        for members in groups.values():
            keys = {key(t["pos"]) for t in members}
            entry = next((e for e in names["stations"] if keys & set(e["tl"])), None)
            if entry is None:
                taken = {e["name"] for e in names["stations"]}
                n = len(names["stations"]) + 1
                while f"Станция {n}" in taken:
                    n += 1
                entry = dict(name=f"Станция {n}", auto=True, tl=[])
                names["stations"].append(entry)
                added["stations"].append(entry["name"])
            if set(entry["tl"]) != keys:
                entry["tl"] = sorted(keys)
                changed = True
            sid = f"S{len(stations) + 1}"
            transfers = [dict(a=b["id"], b=a["id"], walk=round(math.dist(a["pos"][::2], b["pos"][::2])),
                              dy=a["pos"][1] - b["pos"][1])
                         for i, a in enumerate(members) for b in members[:i]]
            for t in members:
                station_of[t["id"]] = sid
            stations.append(dict(id=sid, name=entry["name"], auto=bool(entry.get("auto")), tls=[t["id"] for t in members],
                                 pos=[round(sum(t["pos"][0] for t in members) / len(members)),
                                      round(sum(t["pos"][2] for t in members) / len(members))],
                                 transfers=transfers))

        lines = []
        for a, b in pairs:
            pair = {key(a["pos"]), key(b["pos"])}
            entry = next((e for e in names["lines"] if set(e["tl"]) == pair), None)
            if entry is None:
                used = {e.get("color", "").upper() for e in names["lines"]}
                color = next((c for c in PALETTE if c.upper() not in used), PALETTE[len(names["lines"]) % len(PALETTE)])
                sp = self.spawn_fn() if self.spawn_fn else None
                ends = sorted((a, b), key=lambda t: math.dist(t["pos"][::2], sp)) if sp else (a, b)
                entry = dict(name=f"Линия {len(names['lines']) + 1}", auto=True, color=color,
                             tl=[key(t["pos"]) for t in ends])
                names["lines"].append(entry)
                added["lines"].append(entry["name"])
                changed = True
            ta, tb = (next(t for t in (a, b) if key(t["pos"]) == k) for k in entry["tl"])
            lines.append(dict(n=names["lines"].index(entry) + 1, name=entry["name"], auto=bool(entry.get("auto")),
                              color=entry["color"], a=ta["id"], b=tb["id"],
                              length=round(math.dist(a["pos"][::2], b["pos"][::2]))))
        lines.sort(key=lambda x: x["n"])
        line_of = {}
        for ln in lines:
            ln["id"] = f"L{ln['n']}"
            line_of[ln["a"]] = line_of[ln["b"]] = ln["id"]
        for t in out_tl:
            t["station"], t["line"] = station_of[t["id"]], line_of.get(t["id"])
        if changed:
            try:
                self._save_names(names)
            except OSError:
                pass
        return dict(ok=True, scanned=self.at, saved=self.stamp, error=self.error, unpaired=unpaired,
                    stations=stations, tls=out_tl, lines=lines, added=added)

    def rename(self, kind, keys, name):
        name = " ".join(str(name or "").split())
        if not 0 < len(name) <= 40:
            return "Название — от 1 до 40 символов"
        keys = set(keys or [])
        with self.lock:
            names = self._load_names()
            if kind == "station":
                entry = next((e for e in names["stations"] if keys & set(e["tl"])), None)
            elif kind == "line":
                entry = next((e for e in names["lines"] if set(e["tl"]) == keys), None)
            else:
                return "Непонятно, что переименовать"
            if entry is None:
                return "Такой станции или линии уже нет — обновите схему"
            entry["name"] = name
            entry.pop("auto", None)
            self._save_names(names)
        return None


if __name__ == "__main__":
    from servers import config_world

    data = Path(os.environ.get("CLAUDEBOT_DATA") or Path.home() / "VintageStoryServer")
    save = sys.argv[1] if len(sys.argv) > 1 else config_world(data)
    if not save:
        sys.exit("Укажите файл мира или настройте SaveFileLocation в serverconfig.json")
    tl = Translocators(data, lambda: Path(save), readonly=True)
    v = tl.view()
    if not v["ok"]:
        sys.exit(v["error"])
    T = {t["id"]: t for t in v["tls"]}
    print(f"рабочих телепортов {len(v['tls'])}, линий {len(v['lines'])}, станций {len(v['stations'])}, без пары {v['unpaired']}")
    for s in v["stations"]:
        print(f"{s['name']}:")
        for i in s["tls"]:
            t = T[i]
            depth = t["surface"] - t["pos"][1] if t["surface"] is not None else "?"
            print(f"   {t['key']}  глубже земли на {depth}, линия {t['line']}")
    for ln in v["lines"]:
        print(f"{ln['n']}. {ln['name']}: {T[ln['a']]['key']} <-> {T[ln['b']]['key']}, {ln['length']} бл.")
