"""Жилы по плану для уголка админа: «Мир → Карта → Руды», блок «Жилы» (22.10, e456: «…я имел план в виде
последовательности добытых блоков + учёт прохода и досягаемости до некоторых узких мест»).

Только читает claudebots/veins/<id>.json (план — claudebot/veinplan.py) и claudebots/<N>/vein-job.json (ход работы —
claudebot/veinjob.py). `python admin/veins.py [папка данных]` печатает то же текстом.
"""
import os
import sys
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

PHASE = {"survey": "читает жилу", "plan": "строит план", "dig": "копает по плану", "trip": "ходка на склад",
         "finish": "заканчивает", "done": "выбрана", "paused": "пауза", "stopped": "остановлен", "failed": "не вышел"}


def _read(p):
    return jsonio.read(p)


def short(code):
    """«ore-medium-quartz_nativesilver-shale» → «quartz_nativesilver medium», rock as it is."""
    parts = str(code or "").split("-")
    if parts and parts[0] in ("ore", "crystalizedore") and len(parts) >= 3:
        if parts[1] in ("poor", "medium", "rich", "bountiful") and len(parts) > 3:
            return "%s %s" % (parts[2], parts[1])
        return parts[1]
    return str(code or "")


def view(data):
    root = Path(data) / "claudebots"
    out = []
    for f in sorted((root / "veins").glob("*.json")):
        v = _read(f)
        if not v or not v.get("plan"):
            continue
        job = _read(root / str(v.get("bot")) / "vein-job.json") or {}
        mine = job.get("vein") == v.get("id")
        plan = v["plan"]
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))       # (claudebot/admin/ с 10.11: родитель)
        try:
            import veinplan
            summary = veinplan.summary(plan)
        except Exception:      # noqa: BLE001
            summary = ""
        steps = [{"n": s["n"], "c": s["c"], "k": s["kind"], "code": short(s["code"]), "trip": s.get("trip"),
                  "narrow": s.get("narrow"), "stand": s.get("stand"), "walk": s.get("walk")} for s in plan["steps"]]
        out.append({
            "id": v["id"], "fam": v.get("fam"), "name": v.get("name"), "bot": v.get("bot"), "seed": v.get("seed"),
            "at": v.get("planAt") or v.get("at"), "phase": job.get("phase") if mine else ("done" if v.get("done") else "stopped"),
            "phaseText": PHASE.get(job.get("phase") if mine else ("done" if v.get("done") else "stopped"), ""),
            "next": int(v.get("next") or 0), "steps": steps, "ore": plan.get("ore"), "mined": len(v.get("mined") or []),
            "missed": v.get("missed") or {}, "left": plan.get("left") or [], "exit": plan.get("exit") or {},
            "narrow": plan.get("narrow") or [], "trips": plan.get("trips") or [], "tripsDone": v.get("trips", 0),
            "summary": summary, "log": (job.get("log") or [])[-8:] if mine else [], "planV": v.get("planV", 1),
        })
    out.sort(key=lambda v: -(v.get("at") or 0))
    return {"ok": True, "veins": out}


if __name__ == "__main__":
    d = view(sys.argv[1] if len(sys.argv) > 1 else str(Path.home() / "VintageStoryServer"))
    for v in d["veins"]:
        print("%s %s (%s): %s; шагов %d, сделано %d, руды взято %d из %d" % (
            v["id"], v["fam"], v["name"], v["phaseText"], len(v["steps"]), v["next"], v["mined"], v["ore"]))
        print("   " + v["summary"])
