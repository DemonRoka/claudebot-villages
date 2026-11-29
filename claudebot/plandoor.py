"""A plan's door, read the one way (19.10 e307, Смоляной Бор: a cellar's plan keeps its door as a bare position [x, y, z]
with its side on the plan, a hut's as a record {"at", "side", "code", "stand"}; every reader of the record crashed on
cellar-1 — the carpenter's whole playbook stood still)."""


def plan_door(plan):
    """The door as a record ({"at", "side", …}), {} with none."""
    d = (plan or {}).get("door") if isinstance(plan, dict) else None
    if isinstance(d, dict):
        return d
    if isinstance(d, (list, tuple)) and len(d) >= 3:
        return {"at": list(d[:3]), "side": plan.get("side")}
    return {}
