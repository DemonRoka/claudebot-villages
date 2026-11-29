"""Иконки предметов и фигурка персонажа для уголка админа.

Готовых картинок у игры нет: клиент рисует иконку из 3D-модели предмета. Здесь делается то же самое.
Мод AdminLink выгружает в admin-itemdefs.json, из какой модели (shape) и текстур состоит каждый
предмет и как он повёрнут в инвентаре (guiTransform); этот модуль растеризует модель с z-буфером
и складывает PNG в кэш панели (cachedir.py: %APPDATA%\VintagestoryData\claudebot-cache).

Одежда и броня рисуются как в игре (CollectibleBehaviorWearableAttachment.genFullBodyMesh): вещь
надевается на модель тела персонажа (её части прикрепляются к частям тела по stepParentName), а само
тело в иконке невидимо. Фигурка персонажа — та же модель тела с кожей, причёской и всем надетым.
"""
import copy
import glob
import fnmatch
import hashlib
import io
import json
import math
import os
import re
import sys
import threading
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

import numpy as np
from PIL import Image

import cachedir

ASSETS = Path(os.environ.get("APPDATA", "")) / "Vintagestory" / "assets"
DOMAIN_DIRS = ("survival", "game", "creative")     # всё это домен "game"
CACHE = cachedir.cache_root()                      # вне кода: %APPDATA%\VintagestoryData\claudebot-cache
VERSION = "7"          # менять при правках рендера, чтобы кэш пересобрался
ICON = 72              # сторона иконки
SS = 3                 # сглаживание: рисуем в SS раз крупнее
FIGURE = (210, 330)    # размер фигурки персонажа
PLANT_TINT = np.array([0.55, 0.72, 0.35])
PLAYER_ENTITY = "entities/humanoid/player.json"

FACES = {   # грань -> углы (tl, tr, bl) в долях размера элемента, если смотреть на грань снаружи
    "north": ((1, 1, 0), (0, 1, 0), (1, 0, 0)),
    "south": ((0, 1, 1), (1, 1, 1), (0, 0, 1)),
    "east": ((1, 1, 1), (1, 1, 0), (1, 0, 1)),
    "west": ((0, 1, 0), (0, 1, 1), (0, 0, 0)),
    "up": ((0, 1, 0), (1, 1, 0), (0, 1, 1)),
    "down": ((0, 0, 1), (1, 0, 1), (0, 0, 0)),
}
GROUPS = {"north": "horizontals", "south": "horizontals", "east": "horizontals", "west": "horizontals",
          "up": "verticals", "down": "verticals"}
# Групповые ключи текстур блока и грани, на которые игра их раскладывает (TextureAtlasManager.ResolveTextureDict)
TEXTURE_GROUPS = (("sides", ("west", "east", "north", "south", "up", "down")),
                  ("horizontals", ("west", "east", "north", "south")), ("verticals", ("up", "down")),
                  ("westeast", ("west", "east")), ("northsouth", ("north", "south")),
                  ("all", ("west", "east", "north", "south", "up", "down")))


def loads_lenient(text):
    """JSON игры: допускает ключи без кавычек, комментарии, висячие запятые и одинарные кавычки."""
    try:
        return json.loads(text)
    except ValueError:
        pass
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            j, buf = i + 1, []
            while j < n and text[j] != c:
                if text[j] == "\\":
                    buf.append(text[j:j + 2])
                    j += 2
                    continue
                buf.append('\\"' if text[j] == '"' else text[j])
                j += 1
            out.append('"' + "".join(buf) + '"')
            i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i)
            i = n if j < 0 else j + 2
        elif c.isalpha() or c == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] in "_-"):
                j += 1
            word = text[i:j]
            out.append(word if word in ("true", "false", "null") else '"' + word + '"')
            i = j
        elif c in "}]":
            k = len(out) - 1
            while k >= 0 and not out[k].strip():
                k -= 1
            if k >= 0 and out[k] == ",":
                out[k] = ""
            out.append(c)
            i += 1
        else:
            out.append(c)
            i += 1
    return json.loads("".join(out))


def _rot(axis, deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    if axis == "x":
        return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
    if axis == "y":
        return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def _asset(kind, loc, ext):
    path = loc.split(":", 1)[-1]
    for d in DOMAIN_DIRS:
        p = ASSETS / d / kind / (path + ext)
        if "*" in path:
            hits = sorted(glob.glob(str(p)))
            if hits:
                return Path(hits[0])
        elif p.is_file():
            return p
    return None


def _find(roots, name):
    """Первый элемент с таким именем (без учёта регистра), обход в глубину — как Shape.GetElementByName."""
    name = name.lower()
    stack = list(reversed(roots))
    while stack:
        el = stack.pop()
        if str(el.get("name", "")).lower() == name:
            return el
        stack.extend(reversed(el.get("children") or []))
    return None


def _remove(roots, names):
    """Убирает все элементы с этими именами вместе с потомками — как Shape.RemoveElements."""
    if not names:
        return
    names = {n.lower() for n in names}

    def prune(elems):
        elems[:] = [e for e in elems if str(e.get("name", "")).lower() not in names]
        for e in elems:
            if e.get("children"):
                prune(e["children"])
    prune(roots)


def _attach(roots, shape, ctx):
    """Прикрепляет элементы модели вещи к частям тела по stepParentName — как Shape.StepParentShape."""
    def rec(parent, elems):
        for el in list(elems):
            if el.get("children"):
                rec(el, el["children"])
            target = _find(roots, el["stepParentName"]) if el.get("stepParentName") else None
            if target is None:
                continue        # без родителя в теле элемент верхнего уровня не виден, как и в игре
            if parent is not None:
                parent["children"].remove(el)
            el["_ctx"] = ctx
            target.setdefault("children", []).append(el)
    rec(None, copy.deepcopy(shape.get("elements") or []))


def _ctx(shape, maps, fallback=None, tint=False):
    """Откуда брать текстуры для поддерева: словари по порядку, затем запасные ключи граней и all."""
    return dict(maps=maps, fallback=fallback or {}, sizes=shape.get("textureSizes") or {},
                tw=shape.get("textureWidth", 16), th=shape.get("textureHeight", 16), tint=tint)


class Icons:
    def __init__(self, data_dir):
        self.defs_path = Path(data_dir) / "admin-itemdefs.json"
        self.defs = {}
        self.stamp = None
        self.tex = {}
        self.shapes = {}
        self.player = None
        self.lock = threading.Lock()

    # ---------- ресурсы ----------

    def _load_defs(self):
        try:
            stamp = self.defs_path.stat().st_mtime
        except OSError:
            return
        if stamp != self.stamp:
            rows = jsonio.read(self.defs_path, kind=list)
            if rows is not None:
                self.defs = {d["c"]: d for d in rows}
                self.stamp = stamp

    def _texture(self, loc):
        if isinstance(loc, np.ndarray):
            return loc
        if loc not in self.tex:
            arr = None
            p = _asset("textures", loc.split("++")[0], ".png")
            if p is None and not loc.endswith("*"):
                p = _asset("textures", loc.split("++")[0] + "*", ".png")
            if p:
                try:
                    arr = np.asarray(Image.open(p).convert("RGBA"), dtype=np.float32) / 255.0
                except OSError:
                    arr = None
            self.tex[loc] = arr
        return self.tex[loc]

    def _shape(self, loc):
        if loc not in self.shapes:
            p = _asset("shapes", loc, ".json")
            try:
                shape = loads_lenient(p.read_text(encoding="utf-8-sig")) if p else None
                if shape:
                    shape.pop("animations", None)      # у моделей существ это 90% файла
            except (OSError, ValueError):
                shape = None
            self.shapes[loc] = shape
        return self.shapes[loc]

    def _player(self):
        """Описание существа «игрок»: модель тела, базовая текстура, части внешности."""
        if self.player is None:
            cfg = {}
            for d in DOMAIN_DIRS:
                p = ASSETS / d / PLAYER_ENTITY
                if p.is_file():
                    try:
                        cfg = loads_lenient(p.read_text(encoding="utf-8-sig"))
                    except (OSError, ValueError):
                        cfg = {}
                    break
            client, attrs = cfg.get("client") or {}, cfg.get("attributes") or {}
            self.player = dict(
                shape=(client.get("shape") or {}).get("base", "entity/humanoid/seraph-faceless"),
                texture=(client.get("texture") or {}).get("base", "entity/humanoid/seraph-naked-hairless"),
                main=attrs.get("mainTextureCode", "seraph"),
                disable=attrs.get("disableElements") or [],
                parts=attrs.get("skinnableParts") or [])
        return self.player

    # ---------- сбор граней ----------

    def _collect(self, roots, ctx, post=None):
        """Грани дерева элементов: (tl, tr, bl в координатах блока 0..1, текстура, uv трёх углов, нормаль, тон)."""
        quads = []

        def walk(el, mat, off, ctx):
            ctx = el.get("_ctx", ctx)
            origin = np.array(el.get("rotationOrigin") or [0, 0, 0], dtype=float)
            frm = np.array(el.get("from") or [0, 0, 0], dtype=float)
            size = np.array(el.get("to") or [0, 0, 0], dtype=float) - frm
            rm = (_rot("x", el.get("rotationX", 0)) @ _rot("y", el.get("rotationY", 0))
                  @ _rot("z", el.get("rotationZ", 0)))
            # игра: translate(origin) · rotate · translate(from - origin); дети считаются от from
            m = mat @ rm
            o = off + mat @ origin + m @ (frm - origin)
            for name, (tl, tr, bl) in FACES.items():
                face = (el.get("faces") or {}).get(name)
                if not face or face.get("enabled") is False or not face.get("texture"):
                    continue
                code = face["texture"].lstrip("#")
                loc = next((mp[code] for mp in ctx["maps"] if mp.get(code) is not None), None)
                if loc is None:
                    loc = ctx["fallback"].get(GROUPS[name]) or ctx["fallback"].get("all")
                tex = self._texture(loc) if loc is not None else None
                if tex is None:
                    continue
                tw, th = ctx["sizes"].get(code) or (ctx["tw"], ctx["th"])
                u1, v1, u2, v2 = face.get("uv") or (0, 0, tw, th)
                uv = [(u1 / tw, v1 / th), (u2 / tw, v1 / th), (u2 / tw, v2 / th), (u1 / tw, v2 / th)]
                k = int((face.get("rotation") or 0) // 90) % 4
                uv = uv[-k:] + uv[:-k] if k else uv
                pts = [(o + m @ (np.array(c) * size)) / 16.0 for c in (tl, tr, bl)]
                if post:
                    pts = [post(p) for p in pts]
                n = np.cross(pts[1] - pts[0], pts[2] - pts[0])
                ln = np.linalg.norm(n)
                if ln < 1e-9:
                    continue
                quads.append((pts[0], pts[1], pts[2], tex, (uv[0], uv[1], uv[3]), n / ln, ctx["tint"], loc))
            for ch in el.get("children") or []:
                walk(ch, m, o, ctx)

        for el in roots:
            walk(el, np.eye(3), np.zeros(3), ctx)
        return quads

    def _plain(self, d):
        """Обычный предмет или блок: его модель (или куб, или плоская текстура) со своими текстурами."""
        block = d.get("k") == "b"
        tex_map = dict(d.get("tx") or {})
        tex_map.update(d.get("txi") or {})
        for group, faces in TEXTURE_GROUPS:
            if group in tex_map:
                for f in faces:
                    tex_map.setdefault(f, tex_map[group])
        tint = bool(block and d.get("tint") and d.get("dt") != "TopSoil")
        sh = d.get("sh") or {}
        base = sh.get("b", "")
        roots = []
        if sh.get("vox") or not base:
            flat = base if sh.get("vox") else next(iter(tex_map.values()), None)
            if not flat:
                return []
            shape = {"elements": [{"from": [0, 0, 7.5], "to": [16, 16, 8.5], "faces": {
                f: {"texture": "#flat", "uv": [0, 0, 16, 16] if f in ("north", "south") else [0, 0, 1, 1]}
                for f in FACES}}]}
            ctx = _ctx(shape, [{"flat": flat}])
            roots = [dict(el, _ctx=ctx) for el in shape["elements"]]
        else:
            for loc in [base] + [o for o in sh.get("ov", []) if o]:
                shape = None if loc.endswith("block/basic/cube") else self._shape(loc)
                if shape is None and loc == base and block:
                    shape = {"elements": [{"from": [0, 0, 0], "to": [16, 16, 16], "faces": {
                        f: {"texture": "#" + f, "uv": [0, 0, 16, 16]} for f in FACES}}]}
                if shape:
                    if d.get('pie'):
                        shape = copy.deepcopy(shape)
                        # MealMeshCache.GetPieMesh selects one top-crust branch.
                        _remove(shape.get('elements') or [], ['top crust square', 'top crust diagonal', 'top crust slit'])
                    ctx = _ctx(shape, [tex_map, shape.get("textures") or {}], tex_map, tint)
                    roots += [dict(el, _ctx=ctx) for el in shape.get("elements") or []]
        r = sh.get("r", [0, 0, 0])
        shape_rot = _rot("x", r[0]) @ _rot("y", r[1]) @ _rot("z", r[2])
        center, scale = np.array([0.5, 0.5, 0.5]), sh.get("s", 1) or 1
        return self._collect(roots, _ctx({}, []), lambda p: center + shape_rot @ ((p - center) * scale))

    def _body(self):
        cfg = self._player()
        shape = self._shape(cfg["shape"])
        return (shape, copy.deepcopy(shape.get("elements") or [])) if shape else (None, [])

    def _worn(self, d):
        """Иконка носимой вещи: тело с текстурами самой вещи (кожа у неё прозрачная) и надетая вещь."""
        body, roots = self._body()
        if not body:
            return []
        tx = d.get("tx") or {}
        if d.get("att"):
            sh = d.get("sh") or {}
            locs = [d["ash"]] if d.get("ash") else [sh.get("b")] + list(sh.get("ov") or [])
            for loc in locs:
                shape = self._shape(loc) if loc else None
                if shape:
                    _attach(roots, shape, _ctx(shape, [tx, shape.get("textures") or {}], tx))
        return self._collect(roots, _ctx(body, [tx], tx))

    # ---------- растеризация ----------

    def _raster(self, quads, m, origin, w, h, bounds=None, view_light=False):
        """Рисует грани в буфер w×h (в пикселях сглаживания). bounds — рамка в экранных координатах модели."""
        proj = [[m @ (p - origin) for p in q[:3]] for q in quads]
        if bounds is None:
            pts = np.array([[a, b, c, b + c - a] for a, b, c in proj]).reshape(-1, 3)
            bounds = (pts[:, :2].min(0), pts[:, :2].max(0))
        lo, hi = bounds
        span = np.maximum(hi - lo, 1e-6)
        k = min(w * 0.92 / span[0], h * 0.92 / span[1])
        shift = (np.array([w, h]) - (hi - lo) * k) / 2 - lo * k
        color = np.zeros((h, w, 4), dtype=np.float32)
        depth = np.full((h, w), -1e9, dtype=np.float32)
        rot = m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)
        for q, (a, b, c) in zip(quads, proj):
            tex = q[3]
            p0, e1, e2 = a[:2] * k + shift, (b - a)[:2] * k, (c - a)[:2] * k
            det = e1[0] * e2[1] - e1[1] * e2[0]
            if abs(det) < 1e-6:
                continue
            corners = np.array([p0, p0 + e1, p0 + e2, p0 + e1 + e2])
            x0, y0 = np.maximum(np.floor(corners.min(0)).astype(int), 0)
            x1, y1 = np.minimum(np.ceil(corners.max(0)).astype(int), [w - 1, h - 1])
            if x1 < x0 or y1 < y0:
                continue
            ys, xs = np.mgrid[y0:y1 + 1, x0:x1 + 1]
            dx, dy = xs + 0.5 - p0[0], ys + 0.5 - p0[1]
            s = (dx * e2[1] - dy * e2[0]) / det
            t = (dy * e1[0] - dx * e1[1]) / det
            inside = (s >= -1e-4) & (s <= 1 + 1e-4) & (t >= -1e-4) & (t <= 1 + 1e-4)
            if not inside.any():
                continue
            z = a[2] + s * (b[2] - a[2]) + t * (c[2] - a[2])
            (ua, va), (ub, vb), (uc, vc) = q[4]
            u = ua + s * (ub - ua) + t * (uc - ua)
            v = va + s * (vb - va) + t * (vc - va)
            th_, tw_ = tex.shape[:2]
            px = np.clip((u * tw_).astype(int), 0, tw_ - 1)
            py = np.clip((v * th_).astype(int), 0, th_ - 1)
            texel = tex[py, px]
            sub_d = depth[y0:y1 + 1, x0:x1 + 1]
            draw = inside & (texel[..., 3] > 0.5) & (z > sub_d)
            if not draw.any():
                continue
            normal = q[5]
            if view_light:      # свет спереди-сверху-справа от зрителя
                nv = rot @ normal
                light = min(1.0, max(0.5, 0.68 - 0.2 * nv[1] + 0.2 * nv[2] + 0.06 * nv[0]))
            else:
                light = min(1.0, 0.74 + 0.26 * normal[1] + 0.07 * normal[0])
            rgb = texel[..., :3] * light
            if q[6]:
                rgb = rgb * PLANT_TINT * 1.6
            sub_c = color[y0:y1 + 1, x0:x1 + 1]
            sub_c[draw, :3] = np.clip(rgb[draw], 0, 1)
            sub_c[draw, 3] = 1.0
            sub_d[draw] = z[draw]
        return color, k, shift

    def _draw(self, quads, m, origin, w, h, tight=False, view_light=False):
        """PNG w×h. tight — рамка по видимым пикселям (у носимых вещей большая часть модели прозрачна)."""
        if not quads:
            return None
        bounds = None
        if tight:
            probe, k, shift = self._raster(quads, m, origin, 160, 160)
            ys, xs = np.nonzero(probe[..., 3])
            if not len(xs):
                return None
            bounds = ((np.array([xs.min(), ys.min()]) - shift) / k, (np.array([xs.max() + 1, ys.max() + 1]) - shift) / k)
        color, _, _ = self._raster(quads, m, origin, w * SS, h * SS, bounds, view_light)
        if not color[..., 3].any():
            return None
        color[..., :3] *= color[..., 3:]                      # сглаживание без тёмной каймы
        img = Image.fromarray((color * 255).astype(np.uint8), "RGBa").resize((w, h), Image.BOX).convert("RGBA")
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue()

    def _render_icon(self, d):
        worn = bool(d.get("wear"))
        quads = self._worn(d) if worn else self._plain(d)
        block = d.get("k") == "b"
        g = d.get("g") or {}
        rot = g.get("r") or ([-22.6, -45.3, 0] if block else [0, 0, 0])
        origin = np.array(g.get("o", [0.5, 0.5, 0.5]))
        # как в InventoryItemRenderer: scale · Rx(+180 для блоков) · Ry · Rz · (p - origin); y экрана вниз
        m = _rot("x", rot[0] + (180 if block else 0)) @ _rot("y", rot[1]) @ _rot("z", rot[2])
        m = np.diag(g.get("s", [1, 1, 1])) @ m
        return self._draw(quads, m, origin, ICON, ICON, tight=worn)

    def _cached(self, folder, key, render):
        path = CACHE / folder / (hashlib.sha1(key.encode()).hexdigest() + ".png")
        if path.is_file():
            return path.read_bytes() or None
        try:
            data = render()
        except Exception:
            data = None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data or b"")       # пустой файл = «не получилось», чтобы не пробовать каждый раз
        return data

    def version(self):
        """Метка для адресов картинок: меняется с рендером и с данными мода, чтобы браузер не держал старые."""
        with self.lock:
            self._load_defs()
            return f"{VERSION}.{int(self.stamp or 0)}"

    def _world_plain(self, d):
        """Placed block geometry, including the game's tinted topsoil overlay."""
        quads = self._plain(d)
        if d.get("dt") == "TopSoil":
            loc = (d.get("tx") or {}).get("particletop")
            tex = self._texture(loc) if loc else None
            if tex is not None:
                points = [np.array(c, float) + [0, .001, 0] for c in FACES["up"]]
                quads.append((*points, tex, ((0, 0), (1, 0), (0, 1)), np.array([0, -1, 0]), True, loc))
        return quads

    # A chest's (a trunk's) turn is the block entity's, set as it is placed (BlockGenericTypedContainer: MeshAngle), not the
    # block's: the game's definitions give every side the same shape turn (270), and the 3D view drew every chest with its
    # back to the east and every trunk running south from its cell — «двойные сундуки установились боком и застряли в
    # стенах» (23.11.2026). The models stand back to the north unturned (hinges at z ≈ 1, the lock at z ≈ 14; a trunk runs
    # +x); the turns as the game's trunk collision box (rotateYByType) and its multiblock: north 0, east 270, south 180,
    # west 90 — the mod sets the same (Placing.cs SideMeshAngle).
    PLACED_TURN = {"north": 0, "east": 270, "south": 180, "west": 90}

    def _placed_turn(self, code, d):
        m = re.match(r"^(?:game:)?(chest|trunk|labeledchest)-(north|east|south|west)$", code)
        if not m or not isinstance(d.get("sh"), dict):
            return d
        return dict(d, sh=dict(d["sh"], r=[0, self.PLACED_TURN[m.group(2)], 0]))

    def block_model(self, code):
        """Грани модели блока для 3D в браузере (библиотека построек): те же, что идут в иконку, — углы tl, tr, bl в
        долях блока, их uv, номер текстуры в списке путей (ассеты игры) и тонировка растений; None — блок неизвестен."""
        with self.lock:
            self._load_defs()
            d = self.defs.get(code if ":" in code else "game:" + code)
            if not d:
                return None
            d = self._placed_turn(code, d)
            quads = self._world_plain(d)
        locs, out = [], []
        for q in quads:
            loc = q[7] if isinstance(q[7], str) else None
            if loc is None:
                continue
            if loc not in locs:
                locs.append(loc)
            pts = [round(float(v), 4) for p in q[:3] for v in p]
            uvs = [round(float(v), 5) for uv in q[4] for v in uv]
            out.append(pts + uvs + [locs.index(loc), 1 if q[6] else 0])
        return {"q": out, "tex": locs, "fullCube": d.get("dt") == "TopSoil"}

    def texture_png(self, loc):
        """PNG текстуры из ассетов игры по пути вида game:block/hay/normal-top (с * — первый подходящий)."""
        loc = loc.split("++")[0]
        p = _asset("textures", loc, ".png") or (None if loc.endswith("*") else _asset("textures", loc + "*", ".png"))
        try:
            return p.read_bytes() if p else None
        except OSError:
            return None

    def _pie_definition(self, code):
        base, _, filling = code.partition('~')
        if base not in ('game:pie-raw', 'game:pie-partbaked', 'game:pie-perfect', 'game:pie-charred'):
            return None
        original = self.defs.get(base)
        if filling and 'game:' + filling not in self.defs:
            return None
        if not original:
            return None
        # Full, covered pie, as produced by PieSkill. The game uses a dynamic
        # mesh; its exported static shape is deliberately invisible.
        level = {'raw': 1, 'partbaked': 2, 'perfect': 3, 'charred': 4}[base.split('-')[-1]]
        texture = 'block/food/pie/fill-unknown'
        if filling:
            path = _asset('itemtypes', 'food/' + filling.split('-')[0], '.json')
            if path:
                source = loads_lenient(path.read_text(encoding='utf8'))
                attrs = source.get('attributes') or {}
                props = attrs.get('inPieProperties') or next((v for k, v in (attrs.get('inPiePropertiesByType') or {}).items() if fnmatch.fnmatchcase(filling, k)), {})
                texture = props.get('texture', texture).replace('{type}', filling.split('-', 1)[-1])
        crust = 'block/food/pie/spelt' + str(level)
        return dict(original, pie=True, sh={'b': 'block/food/pie/full'},
                    tx={'dough': crust, 'crust': crust, 'topcrust': crust, 'filling': texture})

    def icon(self, code):
        """PNG иконки или None, если предмет неизвестен или нарисовать не удалось."""
        with self.lock:
            self._load_defs()
            d = self._pie_definition(code) or self.defs.get(code)
            if not d:
                return None
            return self._cached("icons", f"{VERSION}:{json.dumps(d, sort_keys=True)}", lambda: self._render_icon(d))

    # ---------- фигурка персонажа ----------

    @staticmethod
    def look_key(player):
        """Всё, от чего зависит вид персонажа: внешность, надетое, сумки."""
        inv = player.get("inv") or {}
        worn = sorted((s["i"], s["code"]) for s in (inv.get("character") or {}).get("slots", []))
        bags = sorted((s["i"], s["code"]) for s in (inv.get("backpack") or {}).get("slots", []) if s["i"] < 4)
        raw = json.dumps([VERSION, player.get("skin") or {}, worn, bags], sort_keys=True)
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    def _skin(self, cfg, skin):
        """Текстура кожи: базовая, поверх неё выбранные кожа, глаза, бельё (как Essr_OnReloadSkin)."""
        p = _asset("textures", cfg["texture"], ".png")
        img = Image.open(p).convert("RGBA") if p else Image.new("RGBA", (64, 152))
        override = {}       # код текстуры в моделях причёсок -> текстура выбранного цвета волос
        for part in cfg["parts"]:
            code = skin.get(part.get("code"))
            if part.get("type") != "texture" or code is None:
                continue
            var = next((v for v in part.get("variants") or [] if v.get("code") == code), {})
            loc = (part["textureTemplate"].replace("{code}", code) if part.get("textureTemplate") else var.get("texture"))
            if not loc:
                continue
            target = part.get("textureTarget")
            if target and target != cfg["main"]:
                override[target] = loc
                continue
            tp = _asset("textures", loc, ".png")
            if tp:
                layer = Image.open(tp).convert("RGBA")
                at = part.get("textureRenderTo") or {}
                img.alpha_composite(layer, (int(at.get("x", 0)), int(at.get("y", 0))))
        return np.asarray(img, dtype=np.float32) / 255.0, override

    def _figure(self, player):
        cfg = self._player()
        body, roots = self._body()
        if not body:
            return None
        skin = player.get("skin") or {}
        skin_tex, override = self._skin(cfg, skin)
        will_delete = list(cfg["disable"])
        inv = player.get("inv") or {}
        worn = [self.defs.get(s["code"]) or {} for s in
                sorted((inv.get("character") or {}).get("slots", []), key=lambda s: s["i"])]

        # причёска, лицо, борода: модели, прикреплённые к голове (EntityBehaviorExtraSkinnable.OnTesselation)
        removed = []
        for part in cfg["parts"]:
            code = skin.get(part.get("code"))
            if part.get("type") != "shape" or code is None:
                continue
            var = next((v for v in part.get("variants") or [] if v.get("code") == code), {})
            tpl = (var.get("shape") or part.get("shapeTemplate") or {}).get("base")
            _remove(roots, part.get("disableElements"))
            removed += part.get("disableElements") or []
            shape = self._shape(tpl.replace("{code}", code)) if tpl else None
            if shape:
                tex = dict(shape.get("textures") or {})
                tex.update(override)
                tex[cfg["main"]] = skin_tex
                _attach(roots, shape, _ctx(shape, [tex]))
        _remove(roots, removed)
        for d in worn:
            _remove(roots, d.get("dis0"))
            for name in d.get("keep0") or []:
                will_delete = [x for x in will_delete if x != name]

        def gear(d):        # EntityBehaviorContainer.addGearToShape
            nonlocal will_delete
            att = d.get("att")
            if not att:
                return
            will_delete += att.get("dis") or []
            _remove(roots, att.get("dis"))
            for name in att.get("keep") or []:
                will_delete = [x for x in will_delete if x != name]
            sh = att.get("sh") or {}
            tx = d.get("tx") or {}
            for loc in [sh.get("b")] + list(sh.get("ov") or []):
                shape = self._shape(loc) if loc else None
                if shape:
                    _attach(roots, shape, _ctx(shape, [tx, shape.get("textures") or {}], tx))

        bags = {}           # на спине видна одна сумка каждой категории (EntityBehaviorPlayerInventory)
        for s in sorted((inv.get("backpack") or {}).get("slots", []), key=lambda s: s["i"]):
            if s["i"] < 4:
                d = self.defs.get(s["code"]) or {}
                bags[(d.get("att") or {}).get("cat") or s["code"]] = d
        for d in list(bags.values()) + worn:
            gear(d)
        _remove(roots, will_delete)

        quads = self._collect(roots, _ctx(body, [{cfg["main"]: skin_tex}]))
        # лицо модели смотрит на -X: разворачиваем к зрителю вполоборота влево и слегка сверху, как в окне
        # персонажа в игре (там наклон 14°); y экрана вниз
        m = np.diag([1.0, -1.0, 1.0]) @ _rot("x", 14) @ _rot("y", 48)
        return self._draw(quads, m, np.zeros(3), FIGURE[0], FIGURE[1], tight=True, view_light=True)

    def figure(self, player):
        """PNG фигурки игрока (запись из admin-players.json) или None."""
        with self.lock:
            self._load_defs()
            return self._cached("figures", self.look_key(player), lambda: self._figure(player))
