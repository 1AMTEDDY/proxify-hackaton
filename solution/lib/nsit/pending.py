"""Pending-capture flags (a decision/correction/lesson was detected but nothing recorded yet)."""
import glob
import os
import time

from . import store

MAX_AGE = 6 * 3600


def _name(sid):
    return "pending-%s.json" % store.safe_session(sid)


def get(root, sid):
    d = store.read_json(store.state_path(root, _name(sid)), None)
    if not d or not d.get("items"):
        return None
    if time.time() - d.get("ts", 0) > MAX_AGE:
        return None
    return d


def add(root, sid, kind, quote, who):
    d = get(root, sid) or {"items": [], "blocked": False}
    d["items"].append({"kind": kind, "quote": (quote or "")[:300], "who": who or ""})
    d["items"] = d["items"][-5:]
    d["blocked"] = False
    d["ts"] = time.time()
    store.write_json(root, _name(sid), d)


def mark_blocked(root, sid):
    d = get(root, sid)
    if d:
        d["blocked"] = True
        store.write_json(root, _name(sid), d)


def clear(root, sid=None):
    """Clear one session's flag, or every session's when sid is None."""
    if sid is not None:
        paths = [store.state_path(root, _name(sid))]
    else:
        paths = glob.glob(os.path.join(store.state_dir(root), "pending-*.json"))
    for p in paths:
        try:
            os.unlink(p)
        except OSError:
            pass
