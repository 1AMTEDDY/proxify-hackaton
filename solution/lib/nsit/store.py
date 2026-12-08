"""Ledger load/save (atomic, redacted), ids, project root, small state helpers."""
import datetime
import json
import os
import re
import subprocess
import tempfile
import time
import traceback

from . import redact

LEDGER_VERSION = 1


# ---------------------------------------------------------------- project root

def git_toplevel(cwd, timeout=2):
    try:
        out = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=timeout, universal_newlines=True)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    return None


def resolve_root(cwd=None):
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and os.path.isdir(env):
        return os.path.realpath(env)
    base = cwd if cwd and os.path.isdir(cwd) else os.getcwd()
    top = git_toplevel(base)
    return os.path.realpath(top or base)


# ----------------------------------------------------------------------- paths

def nsit_dir(root):
    return os.path.join(root, ".claude", "nsit")


def ledger_path(root):
    return os.path.join(nsit_dir(root), "ledger.json")


def rules_md_path(root):
    return os.path.join(nsit_dir(root), "RULES.md")


def state_dir(root, create=False):
    d = os.path.join(nsit_dir(root), "state")
    if create:
        os.makedirs(d, exist_ok=True)
        gi = os.path.join(d, ".gitignore")
        if not os.path.exists(gi):
            atomic_write(gi, "*\n")
    return d


# ------------------------------------------------------------------ atomic I/O

def atomic_write(path, text):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".nsit-", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_if_changed(path, text):
    """Write only when content differs. Returns True if written."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            if f.read() == text:
                return False
    except (OSError, UnicodeDecodeError):
        pass
    atomic_write(path, text)
    return True


class Lock(object):
    """Cross-process lock around read-modify-write. fcntl.flock with a timeout (O_EXCL fallback)."""

    def __init__(self, root, timeout=3.0):
        self.root = root
        self.timeout = timeout
        self.fd = None
        self.excl_path = None

    def __enter__(self):
        try:
            path = os.path.join(state_dir(self.root, create=True), "mutex")
        except OSError:
            return self
        end = time.time() + self.timeout
        try:
            import fcntl
        except ImportError:
            fcntl = None
        if fcntl is not None:
            try:
                self.fd = os.open(path, os.O_CREAT | os.O_RDWR)
            except OSError:
                return self
            while True:
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self
                except (IOError, OSError):
                    if time.time() > end:
                        return self  # proceed unlocked rather than fail the session
                    time.sleep(0.02)
        self.excl_path = path + ".x"
        while True:
            try:
                self.fd = os.open(self.excl_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.stat(self.excl_path).st_mtime > 5:
                        os.unlink(self.excl_path)
                        continue
                except OSError:
                    pass
                if time.time() > end:
                    return self
                time.sleep(0.02)
            except OSError:
                return self

    def __exit__(self, *a):
        if self.fd is not None:
            try:
                if self.excl_path:
                    os.close(self.fd)
                    os.unlink(self.excl_path)
                else:
                    import fcntl
                    fcntl.flock(self.fd, fcntl.LOCK_UN)
                    os.close(self.fd)
            except Exception:
                pass
            self.fd = None


# ---------------------------------------------------------------------- ledger

def empty_ledger():
    return {"version": LEDGER_VERSION, "rules": []}


def load(root):
    p = ledger_path(root)
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
    except OSError:
        return empty_ledger()
    except ValueError:
        _backup_corrupt(p)
        return empty_ledger()
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        _backup_corrupt(p)
        return empty_ledger()
    data["rules"] = [r for r in data["rules"] if isinstance(r, dict)]
    data.setdefault("version", LEDGER_VERSION)
    return data


def _backup_corrupt(path):
    """Move an unreadable ledger aside so a fresh one can start. Never raises."""
    try:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S")
        os.replace(path, "%s.corrupt-%s" % (path, stamp))
    except OSError:
        pass


def dumps(data):
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def save(root, ledger):
    """Redact every string, then write atomically. Returns True when the file changed."""
    clean = redact.redact_deep(ledger, root)
    return write_if_changed(ledger_path(root), dumps(clean))


def now_iso():
    t = os.environ.get("NSIT_NOW")
    if t:
        return t
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today():
    t = os.environ.get("NSIT_TODAY")
    if t:
        return t
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def slugify(text, maxlen=36):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    s = s[:maxlen].strip("-")
    return s or "rule"


def new_id(ledger, text):
    base = "r-%s-%s" % (today().replace("-", ""), slugify(text))
    existing = set(r.get("id") for r in ledger["rules"])
    if base not in existing:
        return base
    n = 2
    while "%s-%d" % (base, n) in existing:
        n += 1
    return "%s-%d" % (base, n)


def get_rule(ledger, rid):
    for r in ledger["rules"]:
        if r.get("id") == rid:
            return r
    return None


def add_history(rule, event, detail):
    rule.setdefault("history", []).append({"at": now_iso(), "event": event, "detail": detail})


def active_rules(ledger):
    return [r for r in ledger["rules"] if r.get("status") == "active"]


_MARKER_RE = re.compile(r"<!--.*?-->|<!--|-->|</?\s*(?:system|assistant|user|human|instructions?)\b[^>]*>", re.I | re.S)


def safe_line(text, cap=None):
    """Text that came from outside (a prompt, an error, a git name) as one plain line: no line breaks for a fake
    heading, no HTML comments to close nsit's block in CLAUDE.md, no fake <system> tags. It stays data."""
    t = _MARKER_RE.sub(" ", str(text or ""))
    t = " ".join(t.split())
    t = re.sub(r"^#+\s*", "", t)
    if cap and len(t) > cap:
        t = t[:cap - 3].rstrip() + "..."
    return t


def safe_name(text):
    """A person's name for 'who': one short line with nothing that reads as markup or a command."""
    t = safe_line(text, 60)
    t = re.sub(r"[<>`$\\{}\[\]|;#]", "", t).strip(" '\".:-")
    return t


def git_user(root):
    try:
        out = subprocess.run(["git", "-C", root, "config", "user.name"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=2, universal_newlines=True)
        name = safe_name(out.stdout)
        if out.returncode == 0 and name:
            return name
    except Exception:
        pass
    return "the user"


# ---------------------------------------------------------------- state files

def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(root, name, obj):
    sd = state_dir(root, create=True)
    atomic_write(os.path.join(sd, name), json.dumps(redact.redact_deep(obj, root), indent=2, sort_keys=True) + "\n")


_SESSION_FILE_RE = re.compile(r"^(?:calls|nudged|seen|ok|pending)-.+")


def prune_state(root, keep_sid=None, max_age_days=7, max_files=50):
    """Delete per-session state files older than max_age_days, and the oldest beyond max_files. Returns count."""
    d = state_dir(root)
    try:
        names = [n for n in os.listdir(d) if _SESSION_FILE_RE.match(n)]
    except OSError:
        return 0
    now = time.time()
    keep_tag = ("-%s." % keep_sid) if keep_sid else None
    entries = []
    for n in names:
        if keep_tag and keep_tag in n:
            continue
        try:
            entries.append((os.stat(os.path.join(d, n)).st_mtime, n))
        except OSError:
            pass
    entries.sort()
    doomed = [n for m, n in entries if now - m > max_age_days * 86400]
    rest = [n for m, n in entries if n not in doomed]
    if len(rest) > max_files:
        doomed += rest[:len(rest) - max_files]
    gone = 0
    for n in doomed:
        try:
            os.unlink(os.path.join(d, n))
            gone += 1
        except OSError:
            pass
    return gone


def state_path(root, name):
    return os.path.join(state_dir(root), name)


def safe_session(sid):
    s = re.sub(r"[^A-Za-z0-9_.\-]", "_", str(sid or ""))[:64]
    return s or "nosession"


def append_jsonl(root, name, obj, max_lines=300):
    sd = state_dir(root, create=True)
    path = os.path.join(sd, name)
    line = json.dumps(redact.redact_deep(obj, root), sort_keys=True, ensure_ascii=False)
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    try:
        if os.path.getsize(path) > 400000:
            lines = read_jsonl_lines(path)[-max_lines:]
            atomic_write(path, "\n".join(lines) + "\n")
    except OSError:
        pass


def read_jsonl_lines(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return [l.rstrip("\n") for l in f if l.strip()]
    except OSError:
        return []


def read_jsonl(root, name):
    out = []
    for l in read_jsonl_lines(state_path(root, name)):
        try:
            out.append(json.loads(l))
        except ValueError:
            pass
    return out


def log_error(root, where):
    """Append a traceback to state/errors.log. Never raises."""
    try:
        sd = state_dir(root, create=True)
        tb = redact.redact(traceback.format_exc(), root)
        with open(os.path.join(sd, "errors.log"), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n%s\n" % (now_iso(), where, tb))
    except Exception:
        pass
