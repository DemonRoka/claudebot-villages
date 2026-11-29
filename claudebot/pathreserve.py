"""Keep one final batch for a real, unfinished village path after delivery."""
import re


def unfinished(ctx):
    rt = ctx.rt
    if rt is None:
        return False
    active = False
    for key, short in rt.st.get("flags", {}).items():
        if not short or not key.startswith("path-short-"):
            continue
        target = key[len("path-short-"):]
        if ctx.done("path-" + target):
            continue
        if re.fullmatch(r"p\d+", target):
            active = any(str(p.get("id")) == target[1:] and p.get("state") == "done"
                         and p.get("kind") != "takedown" and p.get("plan")
                         for p in ctx.view.get("projects", []))
        elif target.isdigit():
            active = int(target) in ctx.residents() and bool(ctx.home(int(target)))
        if active:
            break
    return active


def required(ctx):
    if not unfinished(ctx):
        return {}
    # Six soil make six packed dirt. Retain only one batch, across all soil
    # varieties, and let already crafted blocks replace the raw reserve.
    packed = min(6, ctx.count(r"^packeddirt$"))
    need = {"packeddirt": packed} if packed else {}
    left = 6 - packed
    for code, n in sorted(ctx.bag()):
        if left and re.match(r"^soil-.*-none$", code):
            take = min(left, n)
            need[code] = need.get(code, 0) + take
            left -= take
    return need


def reconcile(ctx):
    """Reduce only this worker's road-soil request as real deliveries arrive."""
    import routine as r
    w = next((w for w in ctx.view.get('wants', []) if w.get('for') == ctx.id
              and w.get('item') == 'soil-low-none' and w.get('why') == 'хвост дорожки'), None)
    if not w:
        return None
    missing = max(0, 6 - ctx.count(r'^soil-.*-none$')) if unfinished(ctx) and ctx.count(r'^packeddirt$') < 6 else 0
    if missing > 0 and missing >= w['n']:
        return None

    def update(c):
        def change(board):
            place = r.village._place(board, r.village.place_of(board, c.id))
            current = next((v for v in place.get('wants', []) if v.get('id') == w['id']
                            and v.get('for') == c.id and v.get('item') == w['item']
                            and v.get('why') == w['why']), None)
            if current is None:
                return
            if missing:
                # A concurrent delivery may already have reduced the request.
                current['n'] = min(current['n'], missing)
            else:
                place['wants'].remove(current)
        r.village._change(c.data, change)

    return r.Deed('path-soil-reconcile', 'уточнить остаток земли для дорожки', fn=update, night=True, quiet=True)
