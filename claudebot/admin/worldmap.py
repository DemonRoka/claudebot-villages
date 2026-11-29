"""Карта мира для уголка админа — прямо из сохранения сервера, без игрового клиента.

Сохранение (<данные>/Saves/*.vcdbs, SQLite) читается только на чтение: SQLite сам собирает целостный снимок
вместе с -wal, поэтому читать можно и при работающем сервере (в файл мира ничего не пишется). Что сервер ещё
не сохранил, на карте появится после его сохранения.

Как игра рисует свою карту (ChunkMapLayer.GenerateChunkImage, VSEssentials 1.22), так и мы:
- mapchunk (ключ cz << 27 | cx): поле 3 — RainHeightMap (высота верхнего блока, о который бьётся дождь),
  поле 7 — высота рельефа при создании мира (по ней — глубина воды), 1024 значения на столб 32x32;
- chunk (ключ cx | cz << 27 | cy << 54): поле 1 — блоки, поле 16 — жидкости, палитра + битовые слои, zstd
  через libzstd.dll игры; верхний блок берётся «жидкость, иначе твёрдое», как UnpackAndReadBlock(…, 3);
- блоки окрашены по коду (gamedata → BlockIDs): вода по глубине, песок, трава по густоте, лес, снег, камень
  по породе, постройки; рельеф оттенён как в игре — по разнице высот с соседями на северо-запад, со сглаживанием.

Плитки 256x256 лежат пирамидой: уровень 0 — 1 пиксель = 1 блок (8x8 столбцов чанков), каждый следующий
собирается из четырёх плиток предыдущего, уменьшенных вдвое, до MAX_LEVEL. Готовые плитки хранятся на диске
(claudebot-cache/map/save-<…>/ в данных игры, cachedir.py) и переживают перезапуск панели. Какие места изменились, видно по длинам записей
чанков в сохранении (дёшево: SQLite отдаёт длину, не читая данных): заново рисуются только плитки над ними.
Страница узнаёт о перерисованном по номеру поколения (gen) и списку changes().
Рисуется по требованию: плитку уровня 0 — сразу по запросу, остальное фоновый поток дорисовывает, пока
карту смотрят (от места, куда смотрят), с паузами, чтобы не грузить слабый ПК.

    python admin/worldmap.py <сохранение.vcdbs> <x> <z> [уровень] [out.png]  — одна плитка в файл (проверка)
"""
import collections
import ctypes
import hashlib
import io
import os
import re
import shutil
import sqlite3
import struct
import sys
import threading
import time
import zlib
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

try:
    import numpy as np
    from PIL import Image
except ImportError:         # без numpy/Pillow панель работает, но карты не будет
    np = Image = None

import cachedir
from mappreview import Preview

GAME_DIR = Path(os.environ.get("APPDATA", "")) / "Vintagestory"
CACHE_DIR = cachedir.cache_root() / "map"
TILE = 256          # сторона плитки в пикселях
CPT = TILE // 32    # столбцов чанков на сторону плитки уровня 0
MAX_LEVEL = 7       # уровень L: 1 пиксель = 2^L блоков (7 — 128 блоков, мир 128k в 1000 пикселей)
RENDER_VERSION = 4  # менять при правке отрисовки: запас плиток на диске выбросится
RESCAN_EVERY = 60   # сверять сохранение не чаще, секунд
ACTIVE_FOR = 120    # сколько секунд после последнего запроса страницы фоновый поток дорисовывает карту
UUID_RE = re.compile(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
M27 = (1 << 27) - 1


# ---------- чтение сохранения ----------

_ZSTD = None


def _zstd():
    global _ZSTD
    if _ZSTD is None:
        for p in (GAME_DIR / "Lib" / "libzstd.dll", Path(sys.prefix) / "libzstd.dll"):
            if p.is_file():
                lib = ctypes.CDLL(str(p))
                lib.ZSTD_getFrameContentSize.restype = ctypes.c_ulonglong
                lib.ZSTD_decompress.restype = ctypes.c_size_t
                lib.ZSTD_isError.restype = ctypes.c_uint
                _ZSTD = lib
                break
        else:
            _ZSTD = False
    return _ZSTD or None


def unzstd(b):
    z = _zstd()
    if z is None:
        raise OSError("нет libzstd.dll игры")
    n = z.ZSTD_getFrameContentSize(b, len(b))
    if n >= 2 ** 63:
        n = 1 << 22
    out = ctypes.create_string_buffer(max(int(n), 1))
    got = z.ZSTD_decompress(out, int(n), b, len(b))
    if z.ZSTD_isError(got):
        raise ValueError("zstd")
    return out.raw[:got]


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
    p, n = 0, len(b)
    while p < n:
        key, p = _varint(b, p)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, p = _varint(b, p)
        elif wt == 1:
            v, p = b[p:p + 8], p + 8
        elif wt == 2:
            ln, p = _varint(b, p)
            v, p = b[p:p + ln], p + ln
        elif wt == 5:
            v, p = b[p:p + 4], p + 4
        else:
            raise ValueError(f"protobuf: тип поля {wt}")
        yield f, wt, v


def connect(save):
    return sqlite3.connect(f"file:{Path(save).as_posix()}?mode=ro", uri=True, timeout=5)


def block_codes(con):
    """id блока -> код (gamedata, SaveGame поле 11 ModData, ключ BlockIDs: protobuf-словарь int -> string)."""
    row = con.execute("select data from gamedata").fetchone()
    if not row:
        return {}
    for f, _, v in _fields(row[0]):
        if f != 11:
            continue
        k = val = None
        for f2, _, v2 in _fields(bytes(v)):
            if f2 == 1:
                k = bytes(v2).decode("utf-8", "replace")
            elif f2 == 2:
                val = bytes(v2)
        if k == "BlockIDs" and val:
            ids = {}
            for _, _, e in _fields(val):
                i, s = 0, None
                for f4, _, v4 in _fields(bytes(e)):
                    if f4 == 1:
                        i = v4
                    elif f4 == 2:
                        s = bytes(v4).decode("utf-8", "replace")
                if s is not None:
                    ids[i] = s
            return ids
    return {}


def world_uuid(con):
    row = con.execute("select data from gamedata").fetchone()
    m = UUID_RE.search(row[0] or b"") if row else None
    return m.group().decode() if m else ""


def _wt0_run(a, p):
    """Подряд идущие поля-числа (тип 0) с позиции p разом: (номера полей, значения, позиция после них)."""
    rest = a[p:]
    ends = np.flatnonzero(rest < 128)
    if len(ends) < 2:
        return None
    starts = np.r_[0, ends[:-1] + 1]
    ln = ends - starts + 1
    vals = np.zeros(len(ends), np.int64)
    for i in range(5):                          # до 5 байт (int32); длиннее бывают только отрицательные — не наши
        b = rest[np.minimum(starts + i, len(rest) - 1)].astype(np.int64) & 127
        vals |= np.where(ln > i, b, 0) << (7 * i)
    tags, values = vals[0::2], vals[1::2]
    m = min(len(tags), len(values))
    bad = np.flatnonzero((tags[:m] & 7) != 0)
    cut = int(bad[0]) if len(bad) else m
    if cut == 0:
        return None
    return tags[:cut] >> 3, values[:cut], p + int(ends[2 * cut - 1]) + 1


def heights(blob):
    """mapchunk -> (дождевая высота, высота рельефа при создании мира): массивы 32x32 [z, x] или None."""
    rain, terr = [], []
    a = np.frombuffer(blob, np.uint8)
    try:
        p, n = 0, len(blob)
        while p < n:
            if blob[p] & 7 == 0:                 # тег поля-числа: разобрать всю их череду разом
                run = _wt0_run(a, p)
                if run is not None:
                    f, v, p = run
                    rain.extend(v[f == 3].tolist())
                    terr.extend(v[f == 7].tolist())
                    if len(rain) == 1024 and len(terr) == 1024:
                        break                    # остальное (породы, снег…) не нужно
                    continue
            key, p = _varint(blob, p)
            f, wt = key >> 3, key & 7
            if wt == 0:
                v, p = _varint(blob, p)
                if f == 3:
                    rain.append(v)
                elif f == 7:
                    terr.append(v)
            elif wt == 2:
                ln, p = _varint(blob, p)
                if f == 3 or f == 7:           # на случай упакованной записи
                    q, end, out = p, p + ln, rain if f == 3 else terr
                    while q < end:
                        v, q = _varint(blob, q)
                        out.append(v)
                p += ln
            elif wt == 1:
                p += 8
            elif wt == 5:
                p += 4
            else:
                return None
    except IndexError:
        return None
    if len(rain) != 1024:
        return None
    r = np.array(rain, np.int32).reshape(32, 32)
    t = np.array(terr, np.int32).reshape(32, 32) if len(terr) == 1024 else r.copy()
    return r, t


def layer(comp):
    """Сжатый слой чанка -> (палитра, битовые слои bits x 1024 uint32) или None (слой пуст)."""
    if not comp or len(comp) < 4:
        return None
    n = struct.unpack_from("<i", comp, 0)[0]
    if n < 0:
        pal, p = comp[4:4 - n], 4 - n
    else:
        pal, p = (unzstd(comp[4:4 + n]) if n else b""), 4 + n
    palette = np.frombuffer(pal, "<i4").astype(np.int32)
    if not len(palette):
        return None
    raw = unzstd(comp[p:]) if p < len(comp) else b""
    bits = len(raw) // 4096
    planes = np.frombuffer(raw[:bits * 4096], "<u4").reshape(bits, 1024) if bits else None
    return palette, planes


def pick(lay, idx):
    """id блоков слоя в точках idx (индекс (y*32+z)*32+x)."""
    palette, planes = lay
    if planes is None:
        return np.full(idx.shape, palette[0], np.int32)
    words = planes[:, idx >> 5] >> (idx & 31).astype(np.uint32)
    v = np.zeros(idx.shape, np.int64)
    for i in range(planes.shape[0]):
        v |= ((words[i] & 1).astype(np.int64)) << i
    return np.where(v < len(palette), palette[np.minimum(v, len(palette) - 1)], 0).astype(np.int32)


# ---------- цвета блоков ----------
# Классы: 0 нет данных, 1 суша, 2 вода (цвет по глубине), 3 слой снега (цвет блока под ним, высветленный).
WATER, SNOWLAYER = 2, 3
ROCK = {"granite": "8b8580", "andesite": "6f6c69", "basalt": "4d4e52", "peridotite": "5e6a4e", "limestone": "b8b09d",
        "chalk": "d8d4c6", "sandstone": "b89b74", "claystone": "a27c5e", "conglomerate": "9a8670", "chert": "907f6e",
        "shale": "6d6660", "slate": "5a5f66", "phyllite": "6e6c67", "bauxite": "a8603e", "kimberlite": "4f5752",
        "suevite": "7d7a72", "halite": "e2dcd2", "obsidian": "2b2631", "scoria": "5b4741", "tuff": "9c917c",
        "whitemarble": "e5e2dc", "redmarble": "b66a5a", "greenmarble": "6f8c74", "meteorite": "3d3833"}
SOIL = {"verylow": "8c7356", "low": "7f6648", "medium": "6e5639", "compost": "5d4630", "high": "5a452e"}
GRASS = {"normal": ("6f9a3e", 1.0), "sparse": ("7a9845", .75), "verysparse": ("86904f", .45)}
CONIFER = ("pine", "larch", "redwood", "baldcypress", "spruce", "fir", "cedar")
LIGHT_LEAF = ("birch", "aspen", "acacia", "kapok", "ebony", "purpleheart", "crimsonkingmaple", "walnut")


def _hex(s):
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def _mix(a, b, t):
    a, b = _hex(a) if isinstance(a, str) else a, _hex(b) if isinstance(b, str) else b
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def block_color(code):
    """Код блока -> (класс, (r, g, b))."""
    c = code or ""
    head, _, rest = c.partition("-")
    parts = c.split("-")
    if c in ("", "air", "0"):
        return 0, (0, 0, 0)
    if head in ("water", "saltwater", "boilingwater", "rapidwater", "seawater"):
        return WATER, (0, 0, 0)
    if head == "snowlayer":
        return SNOWLAYER, (238, 242, 246)
    if head in ("snowblock", "snow"):
        return 1, _hex("eef2f6")
    if head in ("glacierice", "packedglacierice"):
        return 1, _hex("cfe2ee")
    if head in ("lakeice", "ice"):
        return 1, _hex("a8c8e2")
    if head == "lava":
        return 1, _hex("e0561b")
    if head == "soil" and len(parts) >= 3:
        soil = SOIL.get(parts[1], SOIL["medium"])
        g = GRASS.get(parts[2])
        return 1, _mix(soil, g[0], g[1]) if g else _hex(soil)
    if head in ("farmland",):
        return 1, _hex("6b4e30")
    if head == "forestfloor":
        return 1, _hex("5e5a34")
    if head in ("leaves", "leavesbranchy", "leavesnarrow", "leavesbranchystatic", "bambooleaves"):
        if any(w in c for w in CONIFER):
            return 1, _hex("2f5129")
        if any(w in c for w in LIGHT_LEAF):
            return 1, _hex("55833a")
        return 1, _hex("3f6a2f")
    if head in ("log", "logsection", "lognarrow", "logquad", "rottenlog", "ferntree", "bamboo", "fruittree", "trunk"):
        return 1, _hex("5d6b35") if head in ("ferntree", "bamboo", "fruittree") else _hex("6b5034")
    if head in ("tallgrass", "flower", "fern", "tallfern", "tallplant", "herb", "sapling", "wildvine", "attachingplant"):
        return 1, _hex("78a244")
    if head in ("crop", "deadcrop", "cropprop", "pumpkin", "melon", "pineapple"):
        return 1, _hex("9fae4a")
    if head in ("berrybush", "bigberrybush", "smallberrybush", "fruitingbush", "mushroom", "termitemound"):
        return 1, _hex("557a36")
    if head in ("saguarocactus", "barrelcactus", "silvertorchcactus", "cactus"):
        return 1, _hex("6d8f4a")
    if head in ("waterlily", "aquatic", "aquaticplant", "seaweed", "coral", "reefledge", "reefblock", "reefstructure"):
        return 1, _hex("4f8a72")
    if head in ("sand", "sandwavy", "dunesand"):
        return 1, _hex("d9c58f")
    if head in ("gravel", "dirtygravel", "muddygravel", "sludgygravel"):
        return 1, _hex("9c9488") if head == "gravel" else _hex("7b7262")
    if head in ("rawclay", "hardenedclay"):
        return 1, _hex("6f8aa0") if "blue" in c else _hex("a8735a")
    if head in ("peat",):
        return 1, _hex("4a3a2a")
    if head in ("mud", "mudbrick"):
        return 1, _hex("5b4a3a")
    if head in ("devastatedsoil", "drock", "devastationgrowth", "devgrowth"):
        return 1, _hex("755c3c")
    if head in ("rock", "crackedrock", "rockpolished", "lichenrockpolished", "mossyrockpolished", "loosestones",
                "looseboulders", "looseflints", "looseores", "ore", "crystal", "saltpeter", "bauxite", "rocktyped"):
        for w in parts[1:]:
            if w in ROCK:
                return 1, _hex(ROCK[w])
        return 1, _hex("808080")
    if head in ("packeddirt", "drypackeddirt", "stonepath", "stonepathslab", "stonepathstairs", "woodenpath"):
        return 1, _hex("805030")       # дорога — цвет дорог игры
    if head.startswith(("cobblestone", "stonebrick", "agedstonebricks", "crackedstonebricks", "mossycobble",
                        "lichencobble", "mossystonebricks", "lichenstonebricks", "drystone", "polishedrock")):
        return 1, _hex("7d7770")
    if head.startswith(("planks", "plank", "debarkedlog", "beam", "woodenfence", "roughhewnfence", "palisade")):
        return 1, _hex("9c7448")
    if head.startswith(("slantedroofing", "clayshingle", "thatch", "hay")):
        return 1, _hex("a06a3e") if not head.startswith("hay") else _hex("c8b060")
    if head.startswith(("brick", "claybrick", "tile", "refractory")):
        return 1, _hex("9a5a44")
    if head.startswith(("glass",)):
        return 1, _hex("a9c8d0")
    return 1, _hex("856844")           # прочие постройки и вещи — цвет поселений игры


def water_color(depth):
    """Вода: светлая у берега, тёмная на глубине (глубина в блоках)."""
    t = np.clip(depth / 24.0, 0, 1)[..., None]
    shallow, deep = np.array([84, 140, 186], np.float32), np.array([26, 56, 104], np.float32)
    return shallow + (deep - shallow) * np.sqrt(t)


class Palette:
    def __init__(self, ids):
        top = max(ids) + 1 if ids else 1
        self.cls = np.zeros(top + 1, np.uint8)
        self.rgb = np.zeros((top + 1, 3), np.uint8)
        for i, code in ids.items():
            if 0 <= i < top:
                k, rgb = block_color(code)
                self.cls[i], self.rgb[i] = k, rgb
        self.size = len(ids)

    def look(self, idarr):
        i = np.clip(idarr, 0, len(self.cls) - 1)
        return self.cls[i], self.rgb[i]


def _box_blur(a, r):
    """Среднее по квадрату (2r+1)^2 с краями «как есть»."""
    p = np.pad(a, r, mode="edge")
    c = np.cumsum(np.cumsum(p, 0), 1)
    c = np.pad(c, ((1, 0), (1, 0)))
    k = 2 * r + 1
    s = c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]
    return s / (k * k)


def render_tile(con, pal, tx, tz):
    """Плитка уровня 0 (столбцы чанков tx*8..tx*8+7, tz*8..) -> RGBA 256x256 или None, если там пусто."""
    S = TILE + 1                                   # с полосой соседей на западе и севере — для теней
    H = np.full((S, S), -1, np.int32)
    T = np.zeros((TILE, TILE), np.int32)
    cx0, cz0 = tx * CPT, tz * CPT
    cols = {}
    for cz in range(cz0 - 1, cz0 + CPT):
        if cz < 0:
            continue
        lo = (cz << 27) | max(cx0 - 1, 0)
        for pos, blob in con.execute("select position, data from mapchunk where position between ? and ?",
                                     (lo, (cz << 27) | (cx0 + CPT - 1))):
            cx = pos & M27
            hh = heights(blob)
            if hh is None:
                continue
            ox, oz = (cx - cx0) * 32 + 1, (cz - cz0) * 32 + 1
            xs, zs = max(ox, 0), max(oz, 0)
            H[zs:oz + 32, xs:ox + 32] = hh[0][zs - oz:, xs - ox:]
            if cx >= cx0 and cz >= cz0:
                T[oz - 1:oz + 31, ox - 1:ox + 31] = hh[1]
                cols[(cx, cz)] = hh[0]
    if not cols:
        return None
    ids = np.zeros((TILE, TILE), np.int32)
    below = np.zeros((TILE, TILE), np.int32)
    have = np.zeros((TILE, TILE), bool)
    lz, lx = np.mgrid[0:32, 0:32]
    for (cx, cz), rain in cols.items():
        ys = [rain, np.maximum(rain - 1, 0)]
        need = {}
        for k, y in enumerate(ys):
            for cy in np.unique(y >> 5):
                need.setdefault(int(cy), []).append(k)
        got = {}
        if need:
            q = ",".join(str(cx | (cz << 27) | (cy << 54)) for cy in need)
            for pos, data in con.execute(f"select position, data from chunk where position in ({q})"):
                b = fl = None
                for f, _, v in _fields(data):
                    if f == 1:
                        b = bytes(v)
                    elif f == 16:
                        fl = bytes(v)
                got[pos >> 54] = (layer(b), layer(fl))
        oz, ox = (cz - cz0) * 32, (cx - cx0) * 32
        out = [np.zeros((32, 32), np.int32), np.zeros((32, 32), np.int32)]
        ok = np.zeros((32, 32), bool)
        for cy, ks in need.items():
            if cy not in got:
                continue
            solid, fluid = got[cy]
            for k in ks:
                y = ys[k]
                m = (y >> 5) == cy
                idx = (((y[m] & 31) * 32 + lz[m]) * 32 + lx[m]).astype(np.int64)
                v = pick(solid, idx) if solid else np.zeros(idx.shape, np.int32)
                if fluid:
                    w = pick(fluid, idx)
                    v = np.where(w != 0, w, v)
                out[k][m] = v
                if k == 0:
                    ok[m] = True
        ids[oz:oz + 32, ox:ox + 32] = out[0]
        below[oz:oz + 32, ox:ox + 32] = out[1]
        have[oz:oz + 32, ox:ox + 32] = ok
    if not have.any():
        return None
    cls, rgb = pal.look(ids)
    rgb = rgb.astype(np.float32)
    snow = cls == SNOWLAYER                        # слой снега: цвет того, что под ним, высветленный
    if snow.any():
        bcls, brgb = pal.look(below)
        under = np.where((bcls == WATER)[..., None], np.array([190, 210, 228], np.float32), brgb.astype(np.float32))
        rgb[snow] = under[snow] + (np.array([238, 242, 246], np.float32) - under[snow]) * 0.45
        cls = np.where(snow, 1, cls)
    h = H[1:, 1:]
    water = cls == WATER
    if water.any():
        rgb[water] = water_color(np.maximum(h - T, 0).astype(np.float32))[water]
    # тени рельефа — по формуле игры: знак и наибольшая разница высот с соседями на СЗ, З и С
    d1, d2, d3 = h - H[:-1, :-1], h - H[1:, :-1], h - H[:-1, 1:]
    known = (H[:-1, :-1] >= 0) & (H[1:, :-1] >= 0) & (H[:-1, 1:] >= 0)
    sgn = np.sign(d1) + np.sign(d2) + np.sign(d3)
    mx = np.maximum(np.maximum(np.abs(d1), np.abs(d2)), np.abs(d3)).astype(np.float32)
    f = np.ones((TILE, TILE), np.float32)
    step = np.minimum(0.5, mx / 10) / 1.25
    f = np.where(sgn > 0, 1.08 + step, np.where(sgn < 0, 0.92 - step, f))
    f = np.where(known & ~water, f, 1.0)
    blur = _box_blur(f, 2)
    mult = np.trunc((blur - 1) * 5) / 5 + np.fmod((f - 1) * 5, 1) / 5 + 1
    rgb = np.clip(rgb * mult[..., None], 0, 255)
    img = np.zeros((TILE, TILE, 4), np.uint8)
    img[..., :3] = rgb.astype(np.uint8)
    img[..., 3] = np.where(have & (cls != 0), 255, 0)
    return img


def _shrink(kids):
    """Четыре плитки (СЗ, СВ, ЮЗ, ЮВ) -> одна вдвое мельче. Цвет — среднее видимых пикселей."""
    if all(k is None for k in kids):
        return None
    big = np.zeros((2 * TILE, 2 * TILE, 4), np.uint8)
    for i, k in enumerate(kids):
        if k is not None:
            y, x = (i // 2) * TILE, (i % 2) * TILE
            big[y:y + TILE, x:x + TILE] = k
    q = big.reshape(TILE, 2, TILE, 2, 4).astype(np.uint32)
    seen = q[..., 3] > 0
    n = seen.sum(axis=(1, 3))
    rgb = (q[..., :3] * seen[..., None]).sum(axis=(1, 3)) // np.maximum(n, 1)[..., None]
    out = np.zeros((TILE, TILE, 4), np.uint8)
    out[..., :3] = rgb
    out[..., 3] = np.where(n > 0, 255, 0)
    return out


def scan(con):
    """Подпись каждой плитки уровня 0 по длинам записей её чанков: {(tx, tz): int}. Данных SQLite не читает."""
    sig = {}
    for table in ("mapchunk", "chunk"):
        rows = con.execute(f"select position, length(data) from {table}").fetchall()
        if not rows:
            continue
        a = np.array(rows, np.int64)
        pos, ln = a[:, 0], a[:, 1]
        cx = pos & M27
        cz = (pos >> 27) & M27
        key = ((cx >> 3) << 32) | (cz >> 3)
        mix = (pos.astype(np.uint64) * np.uint64(0x9E3779B97F4A7C15)) ^ (ln.astype(np.uint64) * np.uint64(0xC2B2AE3D27D4EB4F))
        if table == "mapchunk":
            mix ^= np.uint64(0x5555)
        order = np.argsort(key, kind="stable")
        key, mix = key[order], mix[order]
        starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
        with np.errstate(over="ignore"):
            sums = np.add.reduceat(mix, starts)
        for k, s in zip(key[starts].tolist(), sums.tolist()):
            t = (k >> 32, k & 0xFFFFFFFF)
            if table == "mapchunk":
                sig[t] = s
            elif t in sig:
                sig[t] = (sig[t] * 31 + s) & 0xFFFFFFFFFFFFFFFF
    return sig


class WorldMap:
    def __init__(self, cache_root=None, background=True):
        self.lock = threading.RLock()       # отрисовка и сверка изменений идут по очереди
        self.root = Path(cache_root) if cache_root else CACHE_DIR
        self.save = None
        self.world = None                   # идентификатор мира (UUID из сохранения)
        self.dir = None
        self.pal = None
        self.sig = {}                       # (tx, tz) -> подпись плитки уровня 0 в сохранении сейчас
        self.done = {}                      # (tx, tz) -> подпись, по которой нарисован запас на диске
        self.has = [set() for _ in range(MAX_LEVEL + 1)]    # плитки, под которыми есть хоть один чанк
        self.dirty = set()                  # (L, tx, tz), L > 0: собрать заново из плиток уровнем ниже
        self.mem = collections.OrderedDict()    # (L, tx, tz) -> (png, etag)
        self.gen = 0
        self.log = collections.deque(maxlen=64)     # (gen, ["L/tx/tz", ...]) — что перерисовано
        self.stamp = None                   # состояние файлов сохранения при последней сверке
        self.scanned = 0
        self.updated = None
        self.error = None
        self.seen = 0                       # когда страница последний раз просила плитку
        self.focus = None                   # (x, z) блока, куда смотрят
        self._pending = []                  # перерисованное, ещё не объявленное странице
        self.preview = Preview(self)        # превью всего мира из карт генератора (считает мод)
        self._cleanup_old()
        if np is not None and background:
            threading.Thread(target=self._worker, daemon=True).start()

    def _cleanup_old(self):
        """Плитки прежней карты (из кеша клиента игры) лежали в папках с UUID мира — больше не нужны."""
        try:
            for d in self.root.iterdir():
                if d.is_dir() and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f-]{27}", d.name):
                    shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass

    # ---------- мир и сверка ----------

    def set_world(self, world_id):
        """Прежний вход (идентификатор мира от мода): карта теперь идёт по файлу сохранения — set_save."""

    def set_save(self, path):
        if np is None or not path:
            return
        path = Path(path)
        if self.save == path:
            return
        with self.lock:
            self.save = path
            key = hashlib.sha1(str(path.resolve()).lower().encode("utf-8")).hexdigest()[:12]
            self.dir = self.root / f"save-{key}"
            self.mem.clear()
            self.stamp = None
            self.pal = None
            self.sig, self.done, self.dirty = {}, {}, set()
            self.has = [set() for _ in range(MAX_LEVEL + 1)]
            self.gen += 1
            self.log.clear()                # другой мир: странице перегрузить всё
            self._loaded = False

    def _stamp(self):
        p = self.save
        try:
            return tuple((q.stat().st_mtime_ns, q.stat().st_size) for q in (p, p.with_name(p.name + "-wal")) if q.exists())
        except OSError:
            return None

    def _file(self, L, tx, tz):
        return self.dir / str(L) / f"{tx}_{tz}.png"

    def _load_index(self, uuid):
        try:
            idx = jsonio.read(self.dir / "index.json", {}, kind=dict)
            if idx.get("version") == RENDER_VERSION and idx.get("world") == uuid:
                self.done = {tuple(map(int, k.split("_"))): v for k, v in idx["done"].items()}
                self.dirty = {tuple(map(int, k.split("_"))) for k in idx.get("dirty", [])}
                return
        except (ValueError, KeyError, AttributeError, TypeError):
            pass
        shutil.rmtree(self.dir, ignore_errors=True)     # нет описи, другой мир или отрисовка другая — запас не годится
        self.done, self.dirty = {}, set()

    def _save_index(self):
        try:
            jsonio.write(self.dir / "index.json", {"version": RENDER_VERSION, "world": self.world,
                                                   "done": {f"{a}_{b}": v for (a, b), v in self.done.items()},
                                                   "dirty": ["_".join(map(str, k)) for k in self.dirty]},
                         ensure_ascii=True)
        except OSError:
            pass

    def _rescan(self):
        """Сверить подписи плиток с прошлыми: изменившиеся — в переделку, их предков — в пересборку."""
        stamp = self._stamp()
        self.scanned = time.time()
        if not stamp:
            self.stamp, self.error = None, "нет файла сохранения"
            return
        try:
            con = connect(self.save)
            try:
                uuid = world_uuid(con)
                ids = block_codes(con)
                sig = scan(con)
            finally:
                con.close()
        except (sqlite3.Error, OSError, ValueError) as e:
            self.error = f"сохранение не читается: {e}"
            return                          # сохранение занято — сверим в следующий раз
        if uuid != self.world or not getattr(self, "_loaded", False):
            self.world = uuid
            self._load_index(uuid)
            self._loaded = True
            self.mem.clear()
        if self.pal is None or self.pal.size != len(ids):
            self.pal = Palette(ids)
        self.stamp, self.error = stamp, None
        self.updated = max(s[0] for s in stamp) / 1e9
        has = [set(sig)]
        for L in range(1, MAX_LEVEL + 1):
            has.append({(tx >> 1, tz >> 1) for tx, tz in has[L - 1]})
        gone = [k for k in self.done if k not in sig]
        changed = []
        for k in gone:                       # чанков больше нет (мир пересоздан по кусочкам) — плитку убрать
            self.done.pop(k, None)
            self._drop((0,) + k)
            changed.append(k)
        for k, s in sig.items():
            if self.done.get(k, s) != s:
                changed.append(k)            # файл на диске остаётся, пока не нарисован новый
        for k in changed:
            self._mark_up(*k)
        for L in range(1, MAX_LEVEL + 1):    # верхние плитки, у которых не осталось ничего под ними
            for k in [d for d in self.dirty if d[0] == L and d[1:] not in has[L]]:
                self.dirty.discard(k)
                self._drop(k)
        self.sig, self.has = sig, has
        self._save_index()

    def _drop(self, key):
        self.mem.pop(key, None)
        try:
            self._file(*key).unlink()
        except OSError:
            pass

    def _mark_up(self, tx, tz):
        for L in range(1, MAX_LEVEL + 1):
            tx, tz = tx >> 1, tz >> 1
            self.dirty.add((L, tx, tz))

    def _missing0(self):
        return [k for k, s in self.sig.items() if self.done.get(k) != s]

    # ---------- отрисовка ----------

    def _store(self, key, arr):
        if arr is None:
            self._drop(key)
            return None
        buf = io.BytesIO()
        Image.fromarray(arr, "RGBA").save(buf, "PNG", compress_level=3)
        png = buf.getvalue()
        f = self._file(*key)
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(png)
            os.replace(tmp, f)
        except OSError:
            pass
        return self._remember(key, png)

    def _render0(self, tx, tz, con=None):
        own = con is None
        con = con or connect(self.save)
        try:
            arr = render_tile(con, self.pal, tx, tz)
        finally:
            if own:
                con.close()
        self._store((0, tx, tz), arr)
        self.done[(tx, tz)] = self.sig.get((tx, tz))
        self._mark_up(tx, tz)
        self._pending.append(f"0/{tx}/{tz}")

    def _read(self, key):
        """RGBA плитки с диска (или из памяти) или None."""
        hit = self.mem.get(key)
        try:
            data = hit[0] if hit else self._file(*key).read_bytes()
            with Image.open(io.BytesIO(data)) as im:
                return np.asarray(im.convert("RGBA"))
        except OSError:
            return None

    def _compose(self, key):
        L, tx, tz = key
        kids = [self._read((L - 1, 2 * tx + i, 2 * tz + j)) if (2 * tx + i, 2 * tz + j) in self.has[L - 1] else None
                for j in (0, 1) for i in (0, 1)]
        self._store(key, _shrink(kids))
        self.dirty.discard(key)
        self._pending.append(f"{L}/{tx}/{tz}")

    def _compose_dirty(self, limit=None):
        """Пересобрать отмеченные верхние плитки снизу вверх."""
        n = 0
        for L in range(1, MAX_LEVEL + 1):
            for key in sorted(k for k in self.dirty if k[0] == L):
                if key[1:] in self.has[L]:
                    self._compose(key)
                else:
                    self.dirty.discard(key)
                n += 1
                if limit and n >= limit:
                    return

    def _announce(self):
        if self._pending:
            self.gen += 1
            self.log.append((self.gen, sorted(set(self._pending))))
            self._pending = []

    def _remember(self, key, png):
        hit = self.mem[key] = (png, f'"{zlib.crc32(png):08x}"')
        self.mem.move_to_end(key)
        while len(self.mem) > 300:
            self.mem.popitem(last=False)
        return hit

    def _next0(self):
        """Ближайшая к месту взгляда плитка уровня 0, которую надо нарисовать."""
        miss = self._missing0()
        if not miss:
            return None
        fx, fz = self.focus or (0, 0)
        return min(miss, key=lambda k: ((k[0] + .5) * TILE - fx) ** 2 + ((k[1] + .5) * TILE - fz) ** 2)

    def work(self, budget=1.0):
        """Дорисовать часть карты за budget секунд: плитки уровня 0 у места взгляда, потом пересборка верхних."""
        end = time.time() + budget
        with self.lock:
            if self.pal is None or not self.sig:
                return False
            con = connect(self.save)
            try:
                while time.time() < end:
                    k = self._next0()
                    if k is None:
                        break
                    self._render0(*k, con=con)
            finally:
                con.close()
            self._compose_dirty()
            self._announce()
            self._save_index()
            return bool(self._missing0())

    def _worker(self):
        while True:
            busy = False
            t0 = time.time()
            try:
                # Карту смотрят — сверять сохранение и дорисовывать; не смотрят — ничего не делать.
                if self.save and time.time() - self.seen < ACTIVE_FOR:
                    if self._stamp() != self.stamp and time.time() - self.scanned > (RESCAN_EVERY if self.stamp else 5):
                        with self.lock:
                            self._rescan()
                    if self.dirty or self._missing0():
                        busy = self.work(0.6)
            except Exception as e:     # фоновый поток не должен умирать из-за одной плитки
                self.error = f"{type(e).__name__}: {e}"
            spent = time.time() - t0
            time.sleep(max(0.3, spent) if busy else 1.5)     # не больше половины одного ядра

    # ---------- для страницы ----------

    def info(self):
        alive = self.preview.poll()
        return dict(ok=self.stamp is not None, updated=self.updated, gen=self.gen, todo=len(self._missing0()) if self.sig else 0,
                    source="save", error=self.error,
                    preview=dict(alive=alive, pending=self.preview.pending() if alive else 0,
                                 asking=time.time() - self.preview.asked < 5))

    def set_data(self, data):
        """Папка данных сервера: там мод кладёт превью мира (mappreview.py)."""
        self.preview.set_data(data)

    def preview_tile(self, level, tx, tz):
        """Плитка превью (из карт генератора мира, mappreview.py): как tile()."""
        self.seen = time.time()
        return self.preview.tile(level, tx, tz)

    def changes(self, since):
        """Какие плитки перерисованы после поколения since; all — перегрузить всё."""
        if since >= self.gen:
            return dict(gen=self.gen, tiles=[])
        log = list(self.log)
        if not log or log[0][0] > since + 1:
            return dict(gen=self.gen, all=True)
        return dict(gen=self.gen, tiles=sorted({k for g, ks in log if g > since for k in ks}))

    def tile(self, level, tx, tz):
        """(PNG, ETag) плитки; None — там мир не создан; False — ещё не готова или сохранение занято."""
        if np is None or not self.save or not 0 <= level <= MAX_LEVEL:
            return None
        self.seen = time.time()
        span = TILE << level
        self.focus = ((tx + .5) * span, (tz + .5) * span)
        if self.stamp is None:
            return False                     # сохранение ещё не сверено: фоновый поток делает это, раз карту смотрят
        if (tx, tz) not in self.has[level]:
            return None
        key = (level, tx, tz)
        hit = self.mem.get(key)
        if hit:
            return hit
        f = self._file(*key)
        if f.exists():
            try:
                return self._remember(key, f.read_bytes())
            except OSError:
                pass
        with self.lock:
            hit = self.mem.get(key)
            if hit:
                return hit
            try:
                if level == 0:
                    self._render0(tx, tz)
                elif any(self._file(level - 1, 2 * tx + i, 2 * tz + j).exists() for i in (0, 1) for j in (0, 1)):
                    self._compose(key)
                    self.dirty.add(key)      # собрана из того, что есть: пересобрать, когда дорисуется остальное
                else:
                    return False             # фоновый поток рисует её снизу; страница спросит ещё раз
            except (sqlite3.Error, OSError, ValueError):
                return False
            hit = self.mem.get(key)
            if hit is None and level == 0:
                return None                  # записи есть, а рисовать нечего
            return hit if hit else False


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return
    save, x, z = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    L = int(sys.argv[4]) if len(sys.argv) > 4 else 0
    out = sys.argv[5] if len(sys.argv) > 5 else "tile.png"
    import tempfile
    wm = WorldMap(cache_root=tempfile.mkdtemp(), background=False)
    wm.set_save(save)
    t = time.time()
    wm._rescan()
    print(f"сверка {time.time() - t:.2f} c, плиток уровня 0: {len(wm.sig)}, ошибка: {wm.error}")
    span = TILE << L
    t = time.time()
    if L:
        for tx, tz in [(a, b) for a, b in wm.has[0] if (a >> L, b >> L) == (x // span, z // span)]:
            wm._render0(tx, tz)
        wm._compose_dirty()
    res = wm.tile(L, x // span, z // span)
    print(f"плитка {L}/{x // span}/{z // span}: {time.time() - t:.2f} c", "пусто" if not res else f"{len(res[0])} байт")
    if res:
        Path(out).write_bytes(res[0])


if __name__ == "__main__":
    main()
