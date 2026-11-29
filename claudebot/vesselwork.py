"""Register storage only after inspecting the placed vessel in its exact cell."""
import json
import re
import time


def remember(rt, ctx, argv):
    args = dict(a.split("=", 1) for a in argv[1:] if "=" in a)
    if argv[:1] == ["cellarput"]:
        cell = [int(v) for v in args["cell"].split(",")]
        cellar = ctx.done("cellar") or {}
        extra = {k: cellar[k] for k in ("seal", "outside") if k in cellar}
        extra["cellar"] = True
    elif argv[:1] == ["build"]:
        cell = json.loads(args["cells"])[0][:3]
        extra = {}
        # A vessel built into the cellar's room (a cellar with a door has no `cellarput`: 15.11 «Проба» валундрагм, the
        # vessel at 48757 110 60715 was written «разное», and every putaway «keeping vessels» took it for the village's)
        try:
            import cellartree
            cellar = ctx.done("cellar") or {}
            if any(list(c[:3]) == list(cell) for c in cellartree.room_cells(cellar)) and cellartree.finished(cellar):
                extra = {k: cellar[k] for k in ("seal", "outside") if k in cellar}
                extra["cellar"] = True
        except Exception:      # noqa: BLE001
            pass
    else:
        return
    rt.set_flag("vessel-pending", {"cell": cell, "extra": extra})


def verify(ctx, rt):
    import routine as r
    pending = rt.flag("vessel-pending")
    if not pending or time.time() < pending.get("retry", 0):
        return None
    cell, extra = pending["cell"], pending.get("extra") or {}

    def checked(state, c, message):
        match = re.search(r"(?m)^%d %d %d: (\S+)" % tuple(cell), message or "")
        if match and match[1].removeprefix("game:").startswith("storagevessel-"):
            r.village.add_store(c.data, c.id, c.name(c.id), cell,
                                "еда: зерно, овощи, коренья (кувшин в погребе)" if extra.get("cellar") else
                                "разное: что не влезло в сундук (кувшин)", kind="storagevessel", **extra)
            state.set_flag("vessel-pending", None)
        elif match and match[1] in ("air", "game:air"):
            state.set_flag("vessel-pending", None)
            state.st["aside"]["vessel-put"] = time.time() + 60
            state.note("кувшин в целевой клетке не найден; запись склада не создавалась")
        else:
            state.set_flag("vessel-pending", dict(pending, retry=time.time() + 60))

    return r.Deed("vessel-check", "проверить настоящий кувшин перед записью склада",
                  ["inspect", "pos=%d,%d,%d" % tuple(cell)], night=True, done=checked,
                  fail=lambda state, c, msg: state.set_flag("vessel-pending", dict(pending, retry=time.time() + 30)))
