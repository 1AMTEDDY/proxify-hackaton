"""What a failed command really was, and how a later command fixed it. Shared by the hooks and `nsit learn`.

Real shells lines look like `cat CLAUDE.md; echo ---; make test 2>&1 | tail -20`. The part that failed (the "core")
is `make test`. Reading files, echo, redirects and pipes into tail or grep are noise."""
import re

from . import scope

TRIVIAL_HEADS = set(["cd", "ls", "echo", "pwd", "cat", "true", "false", "printf", "export", "set", "source", "which",
                     "type", "sleep", "clear", "head", "tail", "wc", "mkdir", "touch", "date", "whoami", "env",
                     "sed", "grep", "egrep", "fgrep", "rg", "find", "awk", "tree", "file", "stat", "du", "df", "nl",
                     "sort", "uniq", "diff", "jq", "less", "more", "tee", "cut", "tr", "xargs", "test", "["])
_TRIVIAL_GIT = set(["status", "log", "diff", "show", "branch"])

_REDIRECT_RE = re.compile(r"\s+(?:\d*|&)>{1,2}(?:&\d+|\s*[^\s;|&]+)|\s+<\s*[^\s;|&]+")
_ASSIGN_RE = re.compile(r"^\s*(?:env\s+)?((?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)+)")
_EXPORT_RE = re.compile(r"^\s*export\s+((?:[A-Za-z_][A-Za-z0-9_]*=\S*\s*)+)$")


def strip_redirects(seg):
    return _REDIRECT_RE.sub("", " " + (seg or "")).strip()


def segments(command):
    """Raw shell segments with redirects removed (pipes and chains split into their own segments)."""
    out = []
    for s in scope.split_segments(command or ""):
        s = strip_redirects(s)
        if s:
            out.append(s)
    return out


def tokens(seg):
    return scope.command_tokens(scope.normalize_segment(seg))


def is_trivial(seg):
    toks = tokens(seg)
    if not toks:
        return True
    head = toks[0].rsplit("/", 1)[-1]
    if head in TRIVIAL_HEADS:
        return True
    if head == "git":
        sub = [t for t in toks[1:] if not t.startswith("-")]
        return bool(sub) and sub[0] in _TRIVIAL_GIT
    if head in ("python", "python3") and len(toks) > 1 and toks[1] == "-c":
        return True
    return False


def core(command):
    """The segment that actually ran (last non-trivial one), with redirects removed. '' when there is none."""
    for seg in reversed(segments(command)):
        if not is_trivial(seg):
            return seg
    return ""


def core_tokens(command):
    c = core(command)
    return tokens(c) if c else []


def assignments(seg):
    m = _ASSIGN_RE.match(seg or "")
    return m.group(1).split() if m else []


def classify_fix(failed, works, oks_between=()):
    """How does `works` fix `failed`? -> (kind, step, works_core) or None.

    env:  the same core command, now with VAR=value settings it lacked (step "A=1 B=2").
    prep: the same core command, now preceded by another real step in the chain, or run again after a separate
          successful step since the failure (step is that command).
    works_core is the short command to name in the lesson, without noise."""
    fc = core(failed)
    want = tokens(fc) if fc else []
    if not want:
        return None
    segs = segments(works)
    exported = []
    for i, seg in enumerate(segs):
        m = _EXPORT_RE.match(seg)
        if m:
            exported += m.group(1).split()
        if is_trivial(seg) or tokens(seg) != want:
            continue
        have = assignments(fc)
        new_env = [a for a in assignments(seg) + exported if a not in have]
        if new_env:
            return ("env", " ".join(new_env), seg)
        steps = [x for x in segs[:i] if not is_trivial(x) and tokens(x) != want]
        if steps:
            return ("prep", " && ".join(steps), " && ".join(steps + [seg]))
        for c in reversed(list(oks_between)):
            cc = core(c)
            if cc and tokens(cc) != want and not scope.is_nsit_cli(c):
                return ("prep", cc, cc + " && " + seg)
        return None
    return None
