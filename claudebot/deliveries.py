"""Apply physical production receipts independently of an in-memory job callback."""
import json
import re


def given(who, code, message):
    """Only the named item actually put into the recipient's inventory."""
    m = re.search(r"^gave " + re.escape(who) + r" (\d+) " + re.escape(code) + r"(?=[,;\s]|$)", message or "")
    return int(m[1]) if m else 0


def apply_want(rt, ctx, wid, argv, message, receipt_id=None):
    import village
    args = dict(a.split("=", 1) for a in argv[1:] if "=" in a)
    who, code = args.get("player", ""), args.get("what", "").lstrip("=")
    if not who or not code:
        return 0
    got = min(given(who, code, message), int(args.get("n", 0)))
    if got:
        village.settle_want(ctx.data, wid, got, by=ctx.name(ctx.id), giver=ctx.id, receipt=receipt_id)
    return got


def apply(rt, ctx, bid, mode, argv, message, receipt_id=None):
    import routine as r
    bill = next((b for b in rt.st.get("bills") or [] if b["id"] == bid), None)
    if bill is None or receipt_id and receipt_id in bill.get("receipts", []):
        return 0
    args = dict(a.split("=", 1) for a in argv[1:] if "=" in a)
    code = args.get("what", "").lstrip("=")
    if not code and argv[:1] == ["putaway"] and len(argv) > 1:
        code = argv[1].lstrip("=")
    if not re.search(r.WARES[bill["ware"]][0], code):
        return 0                         # cannot prove which order this receipt fulfilled
    msg = message or ""
    got = 0
    if mode == "give":
        who = str(bill.get("for") or "")
        got = given(who, code, msg)
    elif mode == "store":
        got = sum(int(n) for n in re.findall(r"\bput (\d+) items into the container", msg))
        got = min(got, int(args.get("n", bill["n"])))
    elif mode == "put":
        try:
            cells = json.loads(args.get("cells", "[]"))
        except (TypeError, ValueError):
            return 0
        placed = re.search(r"placed (\d+) of (\d+)", msg)
        already = re.search(r"(\d+) were there already", msg)
        count = int(placed[1]) + (int(already[1]) if already else 0) if placed else 0
        # Old multi-cell jobs give no identity for the cells left. Retry that
        # placement instead of claiming unknown cells were completed.
        if cells and placed and int(placed[2]) == len(cells) and count >= len(cells):
            got = len(cells)
            remaining = bill.get("cells-left")
            if remaining is None:
                remaining = r.door_cells(ctx) if bill.get("to") == "doors" else bill.get("to")
            if isinstance(remaining, list):
                bill["cells-left"] = [p for p in remaining if p not in cells]
    got = min(bill["n"], got)
    if got <= 0:
        return 0
    bill.setdefault("ordered-n", bill["n"])
    if receipt_id:
        bill["receipts"] = (bill.get("receipts", []) + [receipt_id])[-32:]
    bill["n"] -= got
    if bill["n"]:
        return got
    rt.st["bills"] = [b for b in rt.st.get("bills") or [] if b["id"] != bid]
    rt.st["bills-done"] = (rt.st.get("bills-done", []) + [bid])[-30:]
    name = r.WARE_RU.get(bill["ware"], bill["ware"])
    r.village.diary_add(ctx.data, ctx.id, "сделал по заказу: %s ×%d%s" %
                       (name, bill["ordered-n"], " для " + str(bill["for"]) if bill.get("for") else ""))
    r.close_errand(ctx, name, bill.get("for"))
    return got
