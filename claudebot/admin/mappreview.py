"""Быстрое превью всего мира для карты панели — без генерации чанков (11.11: «превью карта должна быть
быстрой, а не долгой»).

Сервер (мод claudebot, MapPreview.cs) считает те же дешёвые карты шумов, с которых игра начинает мир (GenMaps: океаны,
ландшафты, климат, лес, поднятия), по точке на пиксель превью и кладёт плитку в <данные>/claudebots/mappreview/out.
Здесь из них рисуется картинка: высота суши — как в GenTerra по порогам ландшафта (TerrainYThresholds) со сдвигом
океана и поднятий, только без объёмного шума; ниже уровня моря — вода, выше — луг, лес, пустыня, тундра, снег, горы
по климату, лесу и высоте; тени рельефа. Превью лежит под настоящими плитками из сохранения: где чанки есть, видно их.

Просьба серверу — пустой файл in/<L>_<tx>_<tz>.req (свежие — первыми), ответ — out/<L>_<tx>_<tz>.bin; готовое
забирается в запас панели (cache/map/save-…/preview/) и показывается и при выключенном сервере.
Уровни превью — 5..7 (32..128 блоков на пиксель); на уровнях ближе страница растягивает плитку уровня 5.
"""
import collections
import io
import os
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
except ImportError:
    np = Image = None

TILE = 256
MIN_LEVEL, MAX_LEVEL = 5, 7
VERSION = 2             # менять при правке отрисовки превью: запас картинок выбросится (сырые данные остаются)
SURFACE = 0.62          # порог ландшафта, на котором поверхность (вместо объёмного шума игры): подобран по «Пробе» — 96–98 % пикселей вода/суша совпадают с чанками
ALIVE_FOR = 20          # секунд: мод считается живым, если отметился не раньше
REQ_TTL = 30            # секунд: просьба, которую страница больше не повторяет, убирается


def _hex(s):
    return np.array([int(s[i:i + 2], 16) for i in (0, 2, 4)], np.float32)


C = {k: _hex(v) for k, v in dict(
    meadow="6f9a3e", dry="a3a05a", steppe="b4a46a", forest="3f6a2f", conifer="2f5129", sand="d9c58f", tundra="9aa585",
    snow="eef2f6", rock="8b8580", highrock="a19b94", beach="d9c58f").items()}


def surfaces(meta):
    """Для каждого ландшафта — y, где его порог доходит до SURFACE (без сдвигов)."""
    out = []
    for lf in meta.get("landforms", []):
        th = np.asarray(lf.get("y") or [1.0], np.float32)
        idx = np.flatnonzero(th >= SURFACE)
        if len(idx) == 0:
            out.append(float(len(th)))
            continue
        i = int(idx[0])
        if i == 0:
            out.append(0.0)
            continue
        a, b = th[i - 1], th[i]
        out.append(i - 1 + float((SURFACE - a) / (b - a)) if b != a else float(i))
    return np.array(out or [110.0], np.float32)


def parse(raw):
    """Сырые данные мода -> (seed, L, tx, tz, словарь массивов) или None."""
    if len(raw) < 32 or raw[:4] != b"VSPV":
        return None
    ver, seed, L, tx, tz, size = struct.unpack_from("<iqiiii", raw, 4)
    if size != TILE or len(raw) != 32 + size * size * 8:
        return None                     # чужой или испорченный файл (или первая сборка мода с семенем int)
    body = np.frombuffer(raw, np.uint8, size * size * 8, 32).reshape(size, size, 8)
    arr = dict(ocean=body[..., 0].astype(np.float32), landform=body[..., 1].astype(np.int32),
               temp=body[..., 2].astype(np.float32), rain=body[..., 3].astype(np.float32),
               forest=body[..., 4].astype(np.float32),
               up=body[..., 6:8].copy().view("<i2")[..., 0].astype(np.float32) / 16.0)
    return seed, L, tx, tz, arr


def _blur(a, r):
    if r <= 0:
        return a
    p = np.pad(a, r, mode="edge")
    c = np.cumsum(np.cumsum(p, 0), 1)
    c = np.pad(c, ((1, 0), (1, 0)))
    k = 2 * r + 1
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def height(arr, meta, L):
    """Высота поверхности по пикселям: как GenTerra (порог ландшафта, сдвиг океаном и поднятием), без объёмного шума."""
    surf = surfaces(meta)
    lf = np.clip(arr["landform"], 0, len(surf) - 1)
    base = surf[lf]
    base = _blur(base, 1 if L <= 5 else 0)          # игра смешивает соседние ландшафты на ~3 клетки по 16 блоков
    disp = arr["ocean"] * float(meta.get("oceanicityFac", 0.33333)) + arr["up"]
    h = base - disp
    return _blur(h, 1) if L >= 6 else h      # крупнее 32 блоков на пиксель — сгладить, иначе берега рябят


def render(arr, meta, L):
    """Картинка превью RGBA 256x256."""
    sea = float(meta.get("seaLevel", 110))
    h = height(arr, meta, L)
    water = h < sea
    above = np.maximum(h - sea, 0)
    tC = np.clip((arr["temp"] - above / 1.5) / 4.25 - 20, -20, 40)
    rain = arr["rain"] / 255.0
    forest = np.clip((arr["forest"] - 40) / 140.0, 0, 1)
    # луг: от сочного к сухому по дождю, в жаре и сухости — степь и песок
    wet = np.clip(rain * 1.6 - 0.1, 0, 1)[..., None]
    rgb = C["dry"] + (C["meadow"] - C["dry"]) * wet
    hot_dry = np.clip((tC - 18) / 8, 0, 1) * np.clip((0.35 - rain) / 0.2, 0, 1)
    rgb = rgb + (C["sand"] - rgb) * hot_dry[..., None]
    trees = np.where((tC < 4)[..., None], C["conifer"], C["forest"])
    rgb = rgb + (trees - rgb) * (forest * np.clip(rain * 2.5, 0, 1) * (1 - hot_dry))[..., None]
    cold = np.clip((2 - tC) / 8, 0, 1)                     # тундра к холоду
    rgb = rgb + (C["tundra"] - rgb) * (cold * 0.8)[..., None]
    rocky = np.clip((above - 55) / 45, 0, 1)                # горы: камень выше ~165
    rgb = rgb + (np.where((above > 95)[..., None], C["highrock"], C["rock"]) - rgb) * (rocky * 0.85)[..., None]
    snowy = np.clip((-6 - tC) / 6, 0, 1)                    # снег и лёд, где холодно круглый год
    rgb = rgb + (C["snow"] - rgb) * snowy[..., None]
    wp = np.pad(water, 1, mode="edge")                      # пляж — только кромка суши у воды
    near = wp[:-2, 1:-1] | wp[2:, 1:-1] | wp[1:-1, :-2] | wp[1:-1, 2:]
    beach = (~water) & near & (above < 4) & (tC > -3)
    rgb[beach] = rgb[beach] + (C["beach"] - rgb[beach]) * 0.7
    # вода — как на плитках из сохранения: светлая у берега, тёмная на глубине
    depth = np.clip((sea - h) / 24.0, 0, 1)
    shallow, deep = np.array([84, 140, 186], np.float32), np.array([26, 56, 104], np.float32)
    wrgb = shallow + (deep - shallow) * np.sqrt(depth)[..., None]
    ice = water & (tC < -10)
    wrgb[ice] = np.array([168, 200, 226], np.float32)
    rgb = np.where(water[..., None], wrgb, rgb)
    # тени рельефа (СЗ свет), сила — по разнице высот на пиксель
    hp = np.pad(h, ((1, 0), (1, 0)), mode="edge")
    d = (h - hp[:-1, :-1]) * (16.0 / (1 << L)) ** 0.5
    f = 1 + np.clip(d / 12.0, -0.35, 0.35)
    f = np.where(water, 1.0, f)
    rgb = np.clip(rgb * f[..., None], 0, 255)
    img = np.zeros((TILE, TILE, 4), np.uint8)
    img[..., :3] = rgb.astype(np.uint8)
    img[..., 3] = 255
    return img


class Preview:
    """Превью одного мира: просьбы моду, сырые данные и готовые картинки в запасе панели."""

    def __init__(self, wm):
        self.wm = wm
        self.data = None
        self.meta = None
        self.meta_at = None
        self.mem = collections.OrderedDict()
        self.lock = threading.Lock()
        self.was_alive = False
        self.cleaned = 0
        self.asked = 0

    def set_data(self, data):
        self.data = Path(data) if data else None

    def mod_dir(self):
        return self.data / "claudebots" / "mappreview" if self.data else None

    def cache(self):
        return self.wm.dir / "preview" if self.wm.dir else None

    def alive(self):
        d = self.mod_dir()
        try:
            return d is not None and time.time() - (d / "alive").stat().st_mtime < ALIVE_FOR
        except OSError:
            return False

    def _load_meta(self):
        """meta.json мода (свежий — копия в запас), иначе копия из запаса."""
        d, c = self.mod_dir(), self.cache()
        if c is None:
            return None
        for src in ([d / "meta.json"] if d else []) + [c / "meta.json"]:
            try:
                st = src.stat().st_mtime
                if self.meta is not None and self.meta_at == (str(src), st):
                    return self.meta
            except OSError:
                continue
            meta = jsonio.read(src, None, kind=dict)
            if meta is None:
                continue
            if self.meta and self.meta.get("seed") != meta.get("seed"):
                self._reset()
            self.meta, self.meta_at = meta, (str(src), st)
            if d and src.parent == d:
                try:
                    jsonio.write(c / "meta.json", meta, ensure_ascii=True)
                except OSError:
                    pass
            return meta
        return None

    def _reset(self):
        """Другой мир (семя) — запас превью не годится."""
        import shutil
        c = self.cache()
        if c:
            shutil.rmtree(c, ignore_errors=True)
        self.mem.clear()

    def poll(self):
        """Из info(): мод ожил — страница перегрузит карту; старые просьбы убрать."""
        a = self.alive()
        if a and not self.was_alive:
            self.wm.gen += 1
            self.wm.log.clear()
        self.was_alive = a
        d = self.mod_dir()
        if d and time.time() - self.cleaned > 10:
            self.cleaned = time.time()
            try:
                for f in (d / "in").glob("*.req"):
                    if time.time() - f.stat().st_mtime > REQ_TTL:
                        f.unlink()
            except OSError:
                pass
        return a

    def pending(self):
        d = self.mod_dir()
        try:
            return len(list((d / "in").glob("*.req"))) if d else 0
        except OSError:
            return 0

    def _png_file(self, L, tx, tz):
        return self.cache() / f"p{VERSION}" / str(L) / f"{tx}_{tz}.png"

    def _raw_file(self, L, tx, tz):
        return self.cache() / "raw" / f"{L}_{tx}_{tz}.bin.z"

    def tile(self, L, tx, tz):
        """(PNG, ETag); None — тут мира нет или сервер выключен и запаса нет; False — сервер считает, спросить позже."""
        if np is None or self.cache() is None or not MIN_LEVEL <= L <= MAX_LEVEL:
            return None
        meta = self._load_meta()
        if meta:
            span = TILE << L
            if not (0 <= tx * span < meta.get("mapX", 1 << 30) and 0 <= tz * span < meta.get("mapZ", 1 << 30)):
                return None
        key = (L, tx, tz)
        hit = self.mem.get(key)
        if hit:
            return hit
        f = self._png_file(L, tx, tz)
        try:
            return self._remember(key, f.read_bytes())
        except OSError:
            pass
        with self.lock:
            raw = self._take_raw(L, tx, tz, meta)
            if raw is not None and meta:
                got = parse(raw)
                if got and got[0] == meta.get("seed"):
                    png = self._png(render(got[4], meta, L))
                    try:
                        f.parent.mkdir(parents=True, exist_ok=True)
                        tmp = f.with_suffix(".tmp")
                        tmp.write_bytes(png)
                        os.replace(tmp, f)
                    except OSError:
                        pass
                    return self._remember(key, png)
            if not self.alive():
                return None
            self._ask(L, tx, tz)
            return False

    def _take_raw(self, L, tx, tz, meta):
        """Сырые данные плитки: из запаса или свежие от мода (тогда — в запас, у мода убрать)."""
        rf = self._raw_file(L, tx, tz)
        try:
            return zlib.decompress(rf.read_bytes())
        except (OSError, zlib.error):
            pass
        d = self.mod_dir()
        if d is None:
            return None
        src = d / "out" / f"{L}_{tx}_{tz}.bin"
        try:
            raw = src.read_bytes()
        except OSError:
            return None
        got = parse(raw)
        if not got or (meta and got[0] != meta.get("seed")):
            try:
                src.unlink()
            except OSError:
                pass
            return None
        try:
            rf.parent.mkdir(parents=True, exist_ok=True)
            rf.write_bytes(zlib.compress(raw, 6))
            src.unlink()
        except OSError:
            pass
        return raw

    def _ask(self, L, tx, tz):
        d = self.mod_dir()
        try:
            (d / "in").mkdir(parents=True, exist_ok=True)
            p = d / "in" / f"{L}_{tx}_{tz}.req"
            p.write_bytes(b"")            # и для повторной просьбы: свежее время — раньше в очереди
            self.asked = time.time()
        except OSError:
            pass

    @staticmethod
    def _png(arr):
        buf = io.BytesIO()
        Image.fromarray(arr, "RGBA").save(buf, "PNG", compress_level=3)
        return buf.getvalue()

    def _remember(self, key, png):
        hit = self.mem[key] = (png, f'"p{zlib.crc32(png):08x}"')
        self.mem.move_to_end(key)
        while len(self.mem) > 200:
            self.mem.popitem(last=False)
        return hit
