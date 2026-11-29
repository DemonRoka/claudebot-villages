"""A player's place of death, read from the world's save (the game keeps it in gamedata, ModData «lastDeathLocations»).

The live save is never opened in place: a consistent copy is taken with sqlite's backup (the server keeps writing), checked,
read and removed. Used by the panel's «к месту смерти» button (admin_panel.death_tp); the same as
operations/deathtp/tp_last_death.py, which stays for the command line.
"""
import os
import sqlite3
import struct
import tempfile

from translocators import _fields      # protobuf fields of the save's blobs


def deaths(db, name):
    """(uid, [(x, y, z), …]) — the player's recorded places of death in the save file db, oldest first; uid None — no
    such player in the world."""
    con = sqlite3.connect("file:" + str(db) + "?mode=ro", uri=True)
    try:
        uid = None
        for u, d in con.execute("select playeruid, data from playerdata"):
            if name.lower().encode() in bytes(d).lower():
                uid = u
                break
        if not uid:
            return None, []
        (data,) = con.execute("select data from gamedata").fetchone()
        out = []
        for f, _, v in _fields(data):
            if f != 11:
                continue
            key = val = None
            for f2, _, v2 in _fields(bytes(v)):
                if f2 == 1:
                    key = bytes(v2).decode()
                elif f2 == 2:
                    val = bytes(v2)
            if key != "lastDeathLocations":
                continue
            for _, _, entry in _fields(val):
                who = pos = None
                for f4, _, v4 in _fields(bytes(entry)):
                    if f4 == 1:
                        who = bytes(v4).decode()
                    elif f4 == 2:
                        xs = {}
                        for f5, _, v5 in _fields(bytes(v4)):
                            if isinstance(v5, (bytes, bytearray, memoryview)) and len(bytes(v5)) == 8:
                                xs[f5] = struct.unpack("<d", bytes(v5))[0]
                        pos = (xs.get(1), xs.get(2), xs.get(3))
                if who == uid and pos and None not in pos:
                    out.append(pos)
        return uid, out
    finally:
        con.close()


def last_death(world_file, name):
    """The player's last place of death (x, y, z) from a fresh copy of the save, or a reason it is not known (str)."""
    tmp = os.path.join(tempfile.gettempdir(), "deathpoint-%d.vcdbs" % os.getpid())
    try:
        src = sqlite3.connect("file:" + str(world_file) + "?mode=ro", uri=True)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
        finally:
            src.close()
        ok = dst.execute("pragma quick_check").fetchone()[0]
        dst.close()
        if ok != "ok":
            return "копия мира не прошла проверку (%s) — попробуйте ещё раз" % ok
        uid, found = deaths(tmp, name)
    except sqlite3.Error as e:
        return "не прочитать сохранение мира: %s" % e
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if not uid:
        return "игрок %s в этом мире не найден" % name
    if not found:
        return "у %s нет записанных смертей" % name
    return found[-1]                  # the game appends: the last one is at the end
