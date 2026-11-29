"""Read a hand slot without losing the stack size in State.cs SlotJson text."""
import re


def hand_stack(value):
    if isinstance(value, dict) and value.get("code"):
        return dict(value)
    if isinstance(value, str) and value.strip():
        parts = value.split()
        quantity = re.fullmatch(r"x(\d+)", parts[1]) if len(parts) > 1 else None
        return {"code": parts[0], "n": int(quantity[1]) if quantity else 1}
    return None
