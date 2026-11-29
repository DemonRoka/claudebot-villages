"""Reading and writing JSON files in one place (stage В of docs/audit-2026-11-28-code.md, 28.11.2026).

The lowest layer of the project: imports only the standard library, never a project module, so any module (the
autopilot, the service, the admin panel) can import it without cycles.

    read(path, default=None, kind=None, retries=0, encoding="utf-8")   JSON file → value; default when missing/broken
    write(path, obj, indent=None, ensure_ascii=False, ...)              atomic: temp file + os.replace
    write_text(path, text, ...)                                         the same atomic way for a plain text file
    append_line(path, obj, ...)                                         one JSONL line at the end
    tail(path, n=0, size=300000, ...)                                   the last records of a JSONL file

Callers keep their own error handling: `read` never raises on a missing or broken file (it returns `default`);
`write`, `append_line` raise OSError as `open` does, so a caller that wrapped its old write in try/except keeps doing so.
"""
import json
import os
import threading
import time

_UTF8 = "utf-8"


def _tmp_name(path):
    """A temp name that two writers (two processes, two threads) never share."""
    return "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())


def read(path, default=None, kind=None, retries=0, encoding=_UTF8, pause=0.1):
    """The JSON value of a file, or `default` when the file is missing, empty or not valid JSON.

    kind: a type (dict, list…) the value must be an instance of, else `default` (a hand-edited file holding
          `null` or a list where a dict is expected). A tuple of types works too.
    retries: how many more times to try when the file is mid-replacement (a broken read or PermissionError on Windows,
          while the mod or another writer swaps the file); a missing file is never retried.
    encoding: "utf-8-sig" for files the game writes (BOM).
    """
    for attempt in range(retries + 1):
        try:
            with open(path, encoding=encoding) as f:
                value = json.load(f)
        except FileNotFoundError:
            return default
        except (ValueError, PermissionError):       # json.JSONDecodeError is a ValueError; UnicodeDecodeError too
            if attempt < retries:
                time.sleep(pause)
                continue
            return default
        except OSError:
            return default
        if kind is not None and not isinstance(value, kind):
            return default
        return value
    return default


def write_text(path, text, encoding=_UTF8, newline=None, makedirs=True, tmp=None, retries=0, pause=0.05):
    """Write a text file atomically: the temp file first, then os.replace (a reader never sees half of the file).

    newline: as in open(); "" keeps "\\n" as it is (a file the game's mod reads line by line).
    tmp: the temp file's name when the caller needs a particular one; by default a unique one beside the file.
    retries: more tries of os.replace on PermissionError (Windows holds the file for a moment under a reader).
    """
    path = os.fspath(path)
    if makedirs:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
    tmp = os.fspath(tmp) if tmp is not None else _tmp_name(path)
    try:
        with open(tmp, "w", encoding=encoding, newline=newline) as f:
            f.write(text)
        for attempt in range(retries + 1):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt >= retries:
                    raise
                time.sleep(pause)
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def write(path, obj, indent=None, ensure_ascii=False, encoding=_UTF8, makedirs=True, tmp=None, retries=0, pause=0.05,
          default=None, sort_keys=False, separators=None):
    """Write `obj` as JSON atomically (see write_text). ensure_ascii/indent/default/separators go to json.dumps."""
    text = json.dumps(obj, ensure_ascii=ensure_ascii, indent=indent, default=default, sort_keys=sort_keys,
                      separators=separators)
    write_text(path, text, encoding=encoding, makedirs=makedirs, tmp=tmp, retries=retries, pause=pause)


def append_line(path, obj, ensure_ascii=False, encoding=_UTF8, makedirs=True, default=None):
    """Append one record to a JSONL file: a str is written as it is, anything else through json.dumps."""
    path = os.fspath(path)
    if makedirs:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
    line = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=ensure_ascii, default=default)
    with open(path, "a", encoding=encoding) as f:
        f.write(line.rstrip("\n") + "\n")


def tail_lines(path, n=0, size=300000, encoding=_UTF8):
    """The last lines (str, without the line end) of a text file: only the last `size` bytes are read.

    n: how many lines to keep (0 = all that fit into `size`). A cut first line is dropped when the file was cut.
    """
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            end = f.tell()
            start = max(0, end - size)
            f.seek(start)
            raw = f.read()
    except OSError:
        return []
    lines = raw.decode(encoding, errors="replace").splitlines()
    if start > 0 and lines:
        lines = lines[1:]               # the first line is cut in the middle
    lines = [ln for ln in lines if ln.strip()]
    return lines[-n:] if n else lines


def tail(path, n=0, size=300000, encoding=_UTF8, kind=None):
    """The last records of a JSONL file as parsed values; lines that are not JSON are skipped.

    kind: keep only values of this type (usually dict).
    """
    out = []
    for ln in tail_lines(path, n=0, size=size, encoding=encoding):
        try:
            value = json.loads(ln)
        except ValueError:
            continue
        if kind is None or isinstance(value, kind):
            out.append(value)
    return out[-n:] if n else out
