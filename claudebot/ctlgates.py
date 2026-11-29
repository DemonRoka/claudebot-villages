"""What ctl.send checks before an order is written (the checks reach the macros, the holds, the cellar, the orchard, the
work's bridge…, all above the foundation: ctl.py calls this module as its one door up, ctl._door)."""
import json
import os

import ctl


def before_send(order):
    """What of an order is checked, worded and refused before it is written to the mod's folder (ctl.send's first half):
    (True, value) when the work's own bridge took it (the value is ctl.send's), else (False, None) and the order goes on."""
    import internalroles
    if internalroles.spoken_word(order):
        raise ctl.Refused(internalroles.REWRITE)
    try:
        # A walk given while the body stands in the village cellar's room: out by its lid first, the lid laid again behind
        # (20.11 «Проба» e245: three residents in Зарево's cellar, every goto, give and storeall «no path» for an hour).
        import macros
        new = macros.out_first(order)
        if new is not order:            # (in place: the caller's dict gets the id)
            order.clear()
            order.update(new)
    except Exception:      # noqa: BLE001 — no board, no village: the order as it was
        pass
    if order.get("do") == "seq" and isinstance(order.get("steps"), list) and len(order["steps"]) > ctl.SEQ_MAX:
        # The mod takes 40 steps at most and answers a longer chain only «at most 40 steps in a chain» — read as «try it
        # again» (15.11 «Проба» e133: ×8 in 10 minutes). The refusal here says what to do instead.
        raise ctl.Refused(ctl.seq_too_long(order))
    import capabilities
    if capabilities.order_requires_iron(order):
        why = capabilities.unavailable('bloom', ctl.read_json(ctl.bot_path('state')) or {})
        if why:
            raise ctl.Refused(why)
    if order.get("do") == "give":
        # What the owner holds back («придержу», holds.py, e247) is not given by the code's queue: its word is read here
        # again at the point of sending, whatever the want said when the deed was chosen
        try:
            import holds
            why = holds.blocks(ctl.data_path(), ctl.bot_entry()["id"], order)
        except Exception:      # noqa: BLE001 — no judging: the order goes as before
            why = None
        if why:
            raise ctl.Refused(why)
    if order.get("do") == "follow":
        # No circle of followers (followchain.py, e235/e236: Лука follow Марфа, Марфа follow Лука — nobody led, nobody went)
        try:
            import followchain
            why = followchain.refusal(ctl.data_path(), ctl.bot_entry()["id"], order)
        except Exception:      # noqa: BLE001 — no judging: the order goes as before
            why = None
        if why:
            raise ctl.Refused(why)
    if order.get("do") in ("store", "seq"):
        # The cellar keeps food only, and only once it is dug and lined (15.11): no order of anyone's puts anything
        # else into a store down there (cellarkeep.forbidden; its junk is carried out by `cellarclear`).
        import cellarkeep
        why = cellarkeep.forbidden(order, ctl.data_path())
        if why:
            raise ctl.Refused(why)
    if order.get("do") in ("build", "seq"):
        # No store set in a doorway or the cell before a door, by anyone's order (16.11 «Проба»: Ульяна's bare `build` of a
        # vessel at 47818 111 61003 shut Зарево's storehouse; storeput.forbidden).
        import storeput
        why = storeput.forbidden(order, ctl.data_path())
        if why:
            raise ctl.Refused(why)
    if order.get("do") in ("orchard", "seq"):
        # An orchard whose owner forbade cutting or planting there (orchardwork.settings; 19.10 the player about the base's:
        # «только собирала плоды и ничего не подрезала»): not even a raw order of the agent's own.
        import orchardwork
        why = orchardwork.forbidden(order, ctl.data_path())
        if why:
            raise ctl.Refused(why)
    if os.environ.get("CLAUDEBOT_IFIDLE") == "1":
        order.setdefault("ifidle", True)
    if order.get("do") == "craft" and str(order.get("what") or "").lower() in ctl.CRAFT_WORDS:
        # The words an agent reaches for, as the game's codes (13.10 e67: Аве's «craft what=sheaf» — «I know no recipe
        # that makes sheaf», and 136 dry grass stayed in her bag).
        order["what"] = ctl.CRAFT_WORDS[str(order["what"]).lower()]
    if order.get("do") == "sleep" and not order.get("bed"):
        # Into its own bed (beds.py), not the nearest free one: 13.10 Аве's agent lay in Клод's bed twice.
        try:
            import beds
            mine = beds.bed_of(ctl.data_path(), ctl.bot_entry()["id"])
            if mine:
                order["bed"] = mine
        except Exception:      # noqa: BLE001 — no board: as before
            pass
    if order.get("do") not in ctl.MANAGER_VERBS:
        silent = ctl.server_silent(ctl.read_json(ctl.bot_path("state")))
        if silent:
            raise ctl.Refused("не отправлено: сервер не отвечает — состояние жителя не обновлялось %d с (сервер лежит, "
                          "перезапускается или завис); приказ всё равно отбросился бы при запуске — повтори, когда "
                          "сервер встанет" % silent)
        if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
            held = ctl.held_by_outside(order, ctl.read_json(ctl.bot_path("state")))
            if held:
                raise ctl.Refused(held)
        import workplaces
        # The work's own refusals (the goals' memory busy, the body at a common work, the routine's last step not yet
        # confirmed) come as ValueError with the reason in words: a refusal, not a crash. 19.10 17:08–18:20 (e370 e375)
        # they fell out of the skills as «Traceback … ctl.py line 890» in the residents' «не вышло», the reason cut off.
        try:
            workplaces.enrich(order, ctl.data_path(), ctl.bot_entry()["id"], ctl.read_json(ctl.bot_path("state")) or {})
            # A question to the world a skill asks on the way (a find, a scan) is no work of the routine: published as
            # its work, its quick answer ended the deed as «сделано» while the skill itself said «нельзя» (18.10 e253:
            # Твердислав's «накопать почвы в карьере» — «не вышло (1) … нет soil-» and «сделано» in the same second).
            if os.environ.get('CLAUDEBOT_ROUTINE_WORK') and order.get("do") not in ctl.ROUTINE_QUERIES:
                import workbridge
                metadata = json.loads(os.environ['CLAUDEBOT_ROUTINE_WORK'])
                if int(metadata['bot']) == int(ctl.bot_entry()['id']):
                    return True, workbridge.publish(ctl.data_path(), ctl.bot_entry(), order, metadata)
        except ctl.Refused:
            raise
        except ValueError as why:
            raise ctl.Refused("не отправлено: %s" % why)
    return False, None


def took_note(e):
    """A soul is told whose it took from: its own, the village's, someone else's (social.py); '' or None for no word."""
    import social
    return social.result_words(ctl.data_path(), ctl.bot_entry()["id"], e)
