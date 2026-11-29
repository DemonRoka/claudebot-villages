"""Textured architecture review from an existing plan or ClaudeBuilder dump.

Reuses admin.icons' game definition/shape loader. No game server or model calls.
Writes a self-contained, offline HTML viewer, a coverage report and (optionally)
PNG views using headless Chromium. See docs/architect-vision.md.
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter, defaultdict
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "admin"))
import icons  # noqa: E402

VERSION = 1
FACES = icons.FACES
NORMALS = {"north": (0, 0, -1), "south": (0, 0, 1), "east": (1, 0, 0),
           "west": (-1, 0, 0), "up": (0, 1, 0), "down": (0, -1, 0)}
SKIP = ("air", "meta-", "creativeblock", "multiblock-monolithic", "chiseledblock")


def read_json(path):
    path = Path(path)
    with (gzip.open(path, "rt", encoding="utf-8-sig") if path.suffix == ".gz"
          else path.open(encoding="utf-8-sig")) as f:
        return json.load(f)


def norm(code):
    return code if ":" in code else "game:" + code


def in_box(p, b):
    return all(b[i] <= p[i] <= b[i + 3] for i in range(3))


def unpack_cuboid(v):
    """Packed game cuboid: max coordinates inclusive; input may be signed int32."""
    v = int(v) & 0xffffffff
    return [v & 15, (v >> 4) & 15, (v >> 8) & 15,
            ((v >> 12) & 15) + 1, ((v >> 16) & 15) + 1,
            ((v >> 20) & 15) + 1, (v >> 24) & 255]


def micro_grid(record):
    grid = np.full((16, 16, 16), -1, dtype=np.int16)
    for raw in record.get("cuboids", []):
        x, y, z, X, Y, Z, m = unpack_cuboid(raw) if isinstance(raw, int) else raw
        if not (0 <= x < X <= 16 and 0 <= y < Y <= 16 and 0 <= z < Z <= 16):
            raise ValueError(f"Invalid micro cuboid: {raw}")
        if not 0 <= m < len(record["materials"]):
            raise ValueError(f"Invalid micro material: {m}")
        grid[x:X, y:Y, z:Z] = m
    return grid


def rectangles(mask):
    """Greedy coplanar rectangles of equal material; input -1 means no face."""
    a = mask.copy()
    for u in range(a.shape[0]):
        for v in range(a.shape[1]):
            m = int(a[u, v])
            if m < 0:
                continue
            V = v + 1
            while V < a.shape[1] and a[u, V] == m:
                V += 1
            U = u + 1
            while U < a.shape[0] and np.all(a[U, v:V] == m):
                U += 1
            a[u:U, v:V] = -1
            yield u, v, U, V, m


def micro_faces(grid):
    """Visible micro surfaces, including cavities; internal material seams omitted."""
    for axis, names in ((0, ("west", "east")), (1, ("down", "up")), (2, ("north", "south"))):
        other = [i for i in range(3) if i != axis]
        for sign, name in ((-1, names[0]), (1, names[1])):
            for layer in range(16):
                plane = np.take(grid, layer, axis=axis)
                n = layer + sign
                neighbour = np.take(grid, n, axis=axis) if 0 <= n < 16 else np.full_like(plane, -1)
                visible = np.where((plane >= 0) & (neighbour < 0), plane, -1)
                for u, v, U, V, material in rectangles(visible):
                    lo, hi = np.zeros(3), np.ones(3)
                    lo[axis] = hi[axis] = (layer + (sign > 0)) / 16
                    lo[other] = [u / 16, v / 16]
                    hi[other] = [U / 16, V / 16]
                    points = [lo + np.array(c) * (hi - lo) for c in FACES[name]]
                    yield name, points, material


def face_uv(points, name):
    """Block-aligned UVs, so carving crops the material instead of stretching it."""
    out = []
    for x, y, z in points:
        out.append({"north": (1-x, 1-y), "south": (x, 1-y), "east": (1-z, 1-y),
                    "west": (z, 1-y), "up": (x, z), "down": (x, 1-z)}[name])
    return out


class Scene:
    def __init__(self, definitions):
        self.icons = icons.Icons(Path(definitions).parent)
        self.icons.defs_path = Path(definitions)
        self.icons._load_defs()
        if not self.icons.defs:
            raise ValueError(f"No game definitions in {definitions}")
        self.models = {}
        self.cubes = {}
        self.batches = defaultdict(lambda: {"p": [], "uv": [], "c": []})
        self.textures = {}
        self.stats = Counter()
        self.unknown = Counter()
        self.warnings = []
        self.origin = np.zeros(3)

    def model(self, code):
        code = norm(code)
        if code not in self.models:
            d = self.icons.defs.get(code)
            base = (d.get("sh") or {}).get("b") if d else None
            if base and not base.endswith("block/basic/cube") and not (d.get("sh") or {}).get("vox"):
                if self.icons._shape(base) is None:
                    self.models[code] = []
                    self.cubes[code] = False
                    self.warnings.append(f"Не найдена игровая модель {base} для {code}; кубом не подменяется.")
                    return []
            # Topsoil uses a tinted grass overlay in the actual game. Make it a
            # real additional face, rather than colouring the entire dirt cube.
            q = self.icons._world_plain(d) if d else []
            self.models[code] = q
            self.cubes[code] = len(q) in (6, 7) and all(
                all(any(abs(p[i] - t) < 1e-5 for t in (0, 1)) for p in f[:3] for i in range(3))
                for f in q[:6]) and not any(k in code for k in ("glass", "leaves", "ice"))
        return self.models[code]

    def texture(self, loc):
        if loc not in self.textures:
            raw = self.icons.texture_png(loc)
            if raw is None:
                self.warnings.append(f"Missing texture: {loc}")
                return None
            self.textures[loc] = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
        return loc

    def emit(self, points, uv, loc, tint=False, offset=None):
        if self.texture(loc) is None:
            return
        pts = np.asarray(points)
        if offset is not None:
            pts = pts + np.asarray(offset) - self.origin
        a, b, c = pts
        d = b + c - a
        A, B, C = np.asarray(uv)
        D = B + C - A
        # FACES' tl,tr,bl convention is clockwise viewed from outside.
        indices = [0, 2, 1, 1, 2, 3]
        pp, tt = [a, b, c, d], [A, B, C, D]
        batch = self.batches[loc]
        colour = [.67, .83, .43] if tint else [1, 1, 1]
        for i in indices:
            batch["p"].extend(round(float(v), 5) for v in pp[i])
            batch["uv"].extend(round(float(v), 5) for v in tt[i])
            batch["c"].extend(colour)
        self.stats["quads"] += 1

    def material_face(self, code, name):
        quads = self.model(code)
        n = np.asarray(NORMALS[name])
        if not quads:
            return None
        # icons stores cross(tr-tl, bl-tl), which points into the element.
        return max(quads, key=lambda q: float(-q[5] @ n))

    def add_micro(self, record, pos):
        g = micro_grid(record)
        for name, points, mat in micro_faces(g):
            code = record["materials"][mat]
            if code.split(":")[-1].startswith(("meta-", "creative")):
                continue
            face = self.material_face(code, name)
            if face is None:
                self.unknown[code] += 1
                continue
            self.emit(points, face_uv(points, name), face[7], face[6], pos)
        self.stats["microblocks"] += 1

    def add_beam(self, beam):
        if isinstance(beam, dict):
            start, end, code = beam["start"], beam["end"], beam["block"]
        else:
            start, end, code = beam[:3], beam[3:6], beam[6]
        a, b = np.asarray(start, float), np.asarray(end, float)
        d = b - a
        length = np.linalg.norm(d)
        if length < 1e-6:
            return
        y = d / length
        helper = np.array([0, 0, 1]) if abs(y[2]) < .95 else np.array([1, 0, 0])
        x = np.cross(y, helper); x /= np.linalg.norm(x)
        z = np.cross(x, y)
        basis = np.column_stack((x, y, z))
        face = self.material_face(code, "south")
        if face is None:
            self.unknown[code] += 1
            return
        for name, corners in FACES.items():
            points = [a + basis @ ((np.array(c) - [.5, 0, .5]) * [.25, length, .25]) for c in corners]
            uv = ((0, 0), (.25, 0), (0, length)) if name not in ("up", "down") else ((0, 0), (.25, 0), (0, .25))
            self.emit(points, uv, face[7], False, [0, 0, 0])
        self.stats["beams"] += 1

    def build(self, cells, bounds, micro=None, doors=None, beams=()):
        self.origin = np.array([bounds[0], bounds[1], bounds[2]], float)
        micro, doors = micro or {}, doors or {}
        selected = {p: norm(c) for p, c in cells.items() if in_box(p, bounds)}
        full = set()
        for p, code in cells.items():
            if code.split(":")[-1].startswith(SKIP):
                continue
            self.model(code)
            if self.cubes.get(norm(code)):
                full.add(p)
        for p, code in selected.items():
            self.stats["inputCells"] += 1
            if p in micro:
                self.add_micro(micro[p], p)
                continue
            short = code.split(":")[-1]
            if short == "chiseledblock":
                self.unknown[code + " (нет кубоидов)"] += 1
                continue
            if short.startswith(SKIP):
                self.stats["serviceCellsSkipped"] += 1
                continue
            if short.startswith("supportbeam-"):
                continue  # holder shape is not the actual beam geometry
            quads = self.model(code)
            if not quads:
                self.unknown[code] += 1
                continue
            door = doors.get(p)
            for q in quads:
                points = q[:3]
                # Only boundary faces may be culled by a full opaque neighbour.
                normal = -q[5]
                axis = int(np.argmax(np.abs(normal)))
                sign = 1 if normal[axis] > 0 else -1
                boundary = 1 if sign > 0 else 0
                if abs(normal[axis]) > .999 and all(abs(pt[axis] - boundary) < 1e-5 for pt in points):
                    step = np.zeros(3, int); step[axis] = sign
                    if tuple(np.array(p) + step) in full:
                        self.stats["hiddenFaces"] += 1
                        continue
                if door:
                    angle, mirrored, opened = door[:3]
                    angle += (-1 if mirrored else 1) * math.pi / 2 if opened else 0
                    R = icons._rot("y", math.degrees(angle))
                    points = [R @ (np.array(pt) - [.5, 0, .5]) + [.5, 0, .5] for pt in points]
                self.emit(points, q[4], q[7], q[6], p)
            self.stats["modelBlocks"] += 1
        for b in beams:
            if isinstance(b, dict):
                a, e = b["start"], b["end"]
            else:
                a, e = b[:3], b[3:6]
            bb = list(np.minimum(a, e)) + list(np.maximum(a, e))
            if all(bb[i] <= bounds[i+3]+1 and bb[i+3] >= bounds[i] for i in range(3)):
                self.add_beam(b)
        extent = [bounds[i+3] - bounds[i] + 1 for i in range(3)]
        report = {"version": VERSION, "stats": dict(self.stats), "unknownBlocks": dict(self.unknown),
                  "warnings": self.warnings, "bounds": list(bounds), "origin": self.origin.tolist(),
                  "textures": len(self.textures)}
        ground_heights = {}
        for (x,y,z), code in selected.items():
            if code.split(":")[-1].startswith(("soil-", "packeddirt", "drypackeddirt", "stonepath", "hardenedclay")):
                ground_heights[x,z] = max(y, ground_heights.get((x,z), y))
        floor = float(np.median(list(ground_heights.values()))) + 1 if ground_heights else bounds[1]
        eye = floor + 1.62 - self.origin[1]
        return {"batches": self.batches, "textures": self.textures, "extent": extent, "eyeY": eye, "report": report}


def load_source(dump_path=None, plan_path=None, bounds=None, ground=True):
    cells, micro, doors, beams, notes = {}, {}, {}, [], []
    plan = read_json(plan_path) if plan_path else None
    if dump_path:
        d = read_json(dump_path)
        b = d["bbox"]
        if d.get("order", "y,z,x") != "y,z,x":
            raise ValueError("Unsupported dump order")
        w, h, depth = [b[i+3]-b[i]+1 for i in range(3)]
        raw = np.asarray(d["cells"]).reshape(h, depth, w)
        bounds = bounds or b
        if any(bounds[i] > bounds[i+3] for i in range(3)):
            raise ValueError("Bounds must have minimum <= maximum on each axis")
        if any(bounds[i] < b[i] or bounds[i+3] > b[i+3] for i in range(3)):
            raise ValueError("Bounds must lie inside the dump; missing world data cannot be inferred")
        # One-cell halo retains occlusion at the crop boundary.
        lo = [max(b[i], bounds[i]-1) for i in range(3)]
        hi = [min(b[i+3], bounds[i+3]+1) for i in range(3)]
        palette = d["palette"]
        for y in range(lo[1], hi[1]+1):
            for z in range(lo[2], hi[2]+1):
                for x in range(lo[0], hi[0]+1):
                    c = palette[int(raw[y-b[1], z-b[2], x-b[0]])]
                    if c != "game:air":
                        cells[x, y, z] = c
        micro = {tuple(m["pos"]): m for m in d.get("micro", []) if in_box(m["pos"], bounds)}
        doors = {tuple(a[:3]): a[3:] for a in d.get("doors", []) if in_box(a[:3], bounds)}
        beams = d.get("beamGeometry", [])
        missing = sum(a[3] for a in d.get("beams", []) if not isinstance(a, dict) and in_box(a[:3], bounds))
        if missing and not beams:
            notes.append(f"В старом снимке {missing} балок внутри области, но нет координат их концов. "
                         "Без исходного чертежа они не рисуются; балки из чертежа не подтверждены снимком мира.")
        if d.get("decors"):
            n = sum(in_box(a[:3], bounds) for a in d["decors"])
            if n:
                notes.append(f"В {n} клетках есть декоры без указания стороны крепления; эти накладки не восстановлены.")
    elif plan:
        if "ops" in plan:
            sys.path.insert(0, str(HERE.parent / "benchmark/architecture_3x3/tools"))
            try:
                from bench import Plan
            except ImportError:     # the benchmark's plan format: its tools live in the developers' repository only
                raise ValueError("Чертёж в формате бенчмарка (ops) рисуется только в репозитории разработчиков") from None
            p = Plan(plan)
            if p.errors:
                raise ValueError("Plan operations failed: " + "; ".join(p.errors[:5]))
            cells, micro, beams = p.cells, {k: dict(v, pos=list(k)) for k, v in p.chisels.items()}, p.beams
            for item in p.late:
                cells[tuple(item["pos"])] = item["block"]
            if p.decors or p.fluids or p.contents:
                notes.append("Чертёж содержит декоры, жидкости или содержимое хранилищ; их динамическое состояние не восстановлено.")
            doors = {tuple(d["pos"]): [{"south": 0, "east": math.pi/2, "north": math.pi,
                      "west": -math.pi/2}[d["edge"]], d["invert"], d["opened"]] for d in p.doors}
            for d in p.doors:
                cells[tuple(d["pos"])] = d["block"]
        else:
            cells = {tuple(c[:3]): norm(c[3]) for c in plan.get("cells", []) if c[3] != "air"}
            beams = plan.get("beams", [])
            d = plan.get("door") or {}
            if d.get("at"):
                p = tuple(d["at"])
                cells[p] = norm(d.get("code") or d.get("block") or "door-solid-oak")
                doors[p] = [{"south": 0, "east": math.pi/2, "north": math.pi, "west": -math.pi/2}.get(d.get("side"), 0), False, False]
            if plan.get("bed"):
                bed = plan["bed"]
                for key in ("head", "feet"):
                    if bed.get(key):
                        cells[tuple(bed[key])] = norm(bed.get(key + "Code") or
                            bed.get("code", "bed-hay") + "-" + key + "-" + bed.get("side", "north"))
        if not cells:
            raise ValueError("Empty plan")
        points = np.array(list(cells))
        bounds = bounds or list(points.min(0)-[3, 1, 3]) + list(points.max(0)+[3, 0, 3])
        if ground:
            floor = (plan.get("origin") or [0, int(points[:, 1].min()), 0])[1] - 1
            for x in range(bounds[0], bounds[3]+1):
                for z in range(bounds[2], bounds[5]+1):
                    cells.setdefault((x, floor, z), "game:soil-medium-normal")
            bounds[1] = min(bounds[1], floor)
    else:
        raise ValueError("Provide --dump or --plan")
    if dump_path and plan and not beams:
        beams = plan.get("beams", [])
        if "ops" in plan:
            beams = [dict(start=o["from"], end=o["to"], block=o["block"])
                     for o in plan["ops"] if o["op"] == "beam"]
    return cells, micro, doors, beams, [int(v) for v in bounds], notes


def write_viewer(scene, out, title):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    js = (HERE / "admin/archrender.js").read_text(encoding="utf-8")
    js = (HERE / "admin/gamevisuals.js").read_text(encoding="utf-8") + "\n" + js
    three = (HERE / "admin/vendor/three.r128.min.js").read_text(encoding="utf-8")
    data = json.dumps(scene, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = """<!doctype html><html lang="ru"><meta charset="utf-8">
<title>Architecture review</title><style>
html,body{margin:0;height:100%;overflow:hidden;background:#9cb9cf;font:14px Segoe UI,Arial;color:#fff}
canvas{display:block}#hud{position:absolute;top:16px;left:18px;text-shadow:0 1px 3px #222;pointer-events:none}
#controls{position:absolute;bottom:14px;left:18px;display:flex;gap:6px}button{border:1px solid #ffffff70;
background:#233324dd;color:#fff;padding:8px 13px;border-radius:4px;cursor:pointer}
#error{position:absolute;top:50%;left:5%;right:5%;padding:20px;background:#6d201eee;display:none}
</style><div id="hud"></div><div id="controls"></div><div id="error"></div>
<script>THREE_LIB</script><script>const ARCH_SCENE=SCENE_DATA;</script><script>RENDER_JS</script></html>"""
    html = html.replace("THREE_LIB", three).replace("SCENE_DATA", data).replace("RENDER_JS", js)
    (out / "review.html").write_text(html, encoding="utf-8")
    (out / "coverage.json").write_text(json.dumps(scene["report"], ensure_ascii=False, indent=2), encoding="utf-8")
    return out / "review.html"


def find_browser():
    for p in (os.environ.get("ARCH_RENDER_BROWSER"), shutil.which("chrome"), shutil.which("chromium"),
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
        if p and Path(p).is_file():
            return str(p)
    raise RuntimeError("Chromium not found; set ARCH_RENDER_BROWSER or open review.html")


def capture(html, out, views, width=1440, height=1080):
    """PNG comes from canvas.toDataURL after GPU completion, not a timed screen grab."""
    root, saved, errors = html.parent.resolve(), {}, []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path.split("?")[0] != "/review.html":
                self.send_error(404); return
            raw = html.read_bytes()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.path.startswith("/capture/"):
                view = self.path.rsplit("/", 1)[-1]
                if view not in views:
                    self.send_error(400); return
                payload = json.loads(raw)
                dest = root / (view + ".png")
                dest.write_bytes(base64.b64decode(payload["image"].split(",", 1)[-1], validate=True))
                (root / (view + ".camera.json")).write_text(
                    json.dumps(payload["camera"], ensure_ascii=False, indent=2), encoding="utf-8")
                saved[view] = dest
            elif self.path == "/error":
                errors.append(raw.decode("utf-8"))
            self.send_response(200); self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    browser = find_browser()
    try:
        for view in views:
            profile = root / ("browser-" + view)
            cmd = [browser, "--headless=new", "--disable-gpu-sandbox", "--use-angle=swiftshader",
                   "--enable-unsafe-swiftshader", "--no-first-run", "--no-default-browser-check",
                   "--hide-scrollbars", "--user-data-dir=" + str(profile),
                   f"--window-size={width},{height}",
                   f"http://127.0.0.1:{server.server_port}/review.html?view={view}&capture=1&w={width}&h={height}"]
            log = (root / (view + ".browser.log")).open("wb")
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=log,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline = time.monotonic() + 90
            try:
                while view not in saved and not errors and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(.15)
                if view not in saved:
                    raise RuntimeError("Capture failed: " + (errors[-1] if errors else
                        f"{view}; browser exit={proc.poll()}; see {view}.browser.log"))
                with Image.open(saved[view]) as im:
                    if im.size != (width, height):
                        raise RuntimeError(f"Unexpected image dimensions: {im.size}")
            finally:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait()
                log.close()
                # Delete only this isolated browser profile inside the output root.
                resolved = profile.resolve()
                if resolved.parent == root and resolved.name == "browser-" + view:
                    shutil.rmtree(resolved, ignore_errors=True)
    finally:
        server.shutdown(); server.server_close()
    return saved


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dump", type=Path)
    ap.add_argument("--plan", type=Path)
    ap.add_argument("--defs", type=Path, default=HERE.parent / "benchmark/architecture_3x3/world/admin-itemdefs.json")
    ap.add_argument("--assets", type=Path)
    ap.add_argument("--bounds", nargs=6, type=int, metavar=("X1", "Y1", "Z1", "X2", "Y2", "Z2"))
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--title", default="Архитектурный просмотр")
    ap.add_argument("--capture", nargs="*", choices=("overview", "front", "back", "left", "right", "detail"))
    ap.add_argument("--size", nargs=2, type=int, default=[1440, 1080])
    ap.add_argument("--no-ground", action="store_true")
    args = ap.parse_args(argv)
    if args.assets:
        icons.ASSETS = args.assets.resolve()
    source = load_source(args.dump, args.plan, args.bounds, not args.no_ground)
    cells, micro, doors, beams, bounds, notes = source
    builder = Scene(args.defs)
    scene = builder.build(cells, bounds, micro, doors, beams)
    scene["report"]["warnings"] += notes
    scene["title"] = args.title
    scene["source"] = "dump" if args.dump else "plan"
    if args.plan:
        scene["review"] = read_json(args.plan).get("review")
    html = write_viewer(scene, args.out, args.title)
    print(json.dumps(scene["report"], ensure_ascii=False, indent=2), flush=True)
    print(html.resolve(), flush=True)
    if args.capture is not None:
        saved = capture(html, args.out, args.capture or ["overview", "front", "detail"], *args.size)
        print(json.dumps({k: str(v) for k, v in saved.items()}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
