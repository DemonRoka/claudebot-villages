"""Stock promised by explicit native offers; prices and agreements belong to the AI.

Only literal item codes are production targets. Offers describing a task or a
broad matcher cannot safely be converted into a particular item to gather.
"""
import re


def required(ctx):
    import routine as r
    state = getattr(ctx, "state", lambda: {})() or {}
    need = {}
    for offer in (state.get("trade") or {}).get("offers") or []:
        give = offer.get("give") or {}
        what = str(give.get("what") or "").removeprefix("=").removeprefix("game:")
        n = give.get("n")
        if not re.fullmatch(r"[a-z0-9][a-z0-9:_-]*[a-z0-9]", what) or type(n) is not int or n <= 0:
            continue
        # A trailing '-' is a prefix matcher, not a single ware.
        code = r.norm(what)
        need[code] = need.get(code, 0) + n
    try:            # the personal price list's sales not handed over yet (pricelist.py, 17.11): kept for the buyer
        import pricelist
        for code, n in pricelist.held(ctx.data, ctx.id).items():
            code = r.norm(code)
            need[code] = need.get(code, 0) + n
    except Exception:      # noqa: BLE001 — no data folder or id here (a test's bare ctx), or the file half-written
        pass
    return need


def keep(ctx, code):
    import routine as r
    return required(ctx).get(r.norm(str(code or "").removeprefix("game:")), 0)
