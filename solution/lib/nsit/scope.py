"""Scope matching: globs (with **), task keywords, command regexes, shell segment splitting."""
import os
import re
import shlex

_glob_cache = {}


def _expand_braces(pat):
    m = re.search(r"\{([^{}]*)\}", pat)
    if not m:
        return [pat]
    out = []
    for alt in m.group(1).split(","):
        out.extend(_expand_braces(pat[:m.start()] + alt + pat[m.end():]))
    return out


def _glob_to_regex(pat):
    i, n, out = 0, len(pat), []
    while i < n:
        c = pat[i]
        if c == "*":
            if pat[i:i + 2] == "**":
                i += 2
                if pat[i:i + 1] == "/":
                    i += 1
                    out.append("(?:.*/)?")
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = pat.find("]", i + 2)
            if j == -1:
                out.append(re.escape(c))
            else:
                body = pat[i + 1:j]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def glob_match(pattern, relpath):
    """Match a project-relative path against a glob. `**` crosses directories.

    A pattern with no slash matches the basename anywhere (like .gitignore / memory rules);
    a leading slash anchors at the project root; a trailing slash means a whole directory.
    """
    if not pattern or relpath is None:
        return False
    relpath = relpath.replace("\\", "/")
    while relpath.startswith("./"):
        relpath = relpath[2:]
    key = pattern
    rx = _glob_cache.get(key)
    if rx is None:
        pats = []
        for p in _expand_braces(pattern.replace("\\", "/")):
            anchored = p.startswith("/")
            p = p.lstrip("/")
            while p.startswith("./"):
                p = p[2:]
            if p.endswith("/"):
                p = p + "**"
            if "/" not in p.rstrip("/") and not anchored:
                p = "**/" + p
            pats.append(_glob_to_regex(p))
        rx = re.compile("^(?:%s)$" % "|".join(pats))
        _glob_cache[key] = rx
    return bool(rx.match(relpath))


def rel_path(root, path):
    if not path:
        return ""
    p = path
    if os.path.isabs(p):
        try:
            rp = os.path.realpath(p)
            rr = os.path.realpath(root)
            p = os.path.relpath(rp, rr)
        except ValueError:
            return path
        if p.startswith(".."):
            return path.replace("\\", "/")
    return p.replace("\\", "/")


def scope_of(rule):
    s = rule.get("scope") or {}
    return list(s.get("paths") or []), list(s.get("tasks") or []), list(s.get("commands") or [])


def is_global(rule):
    p, t, c = scope_of(rule)
    return not (p or t or c)


def describe_scope(rule):
    p, t, c = scope_of(rule)
    if not (p or t or c):
        return "global"
    parts = []
    if p:
        parts.append("paths: " + ", ".join(p))
    if t:
        parts.append("tasks: " + ", ".join(t))
    if c:
        parts.append("commands: " + ", ".join(c))
    return "; ".join(parts)


def match_path(rule, relpath):
    paths = scope_of(rule)[0]
    return any(glob_match(g, relpath) for g in paths)


def match_task(rule, text):
    tasks = scope_of(rule)[1]
    low = (text or "").lower()
    for kw in tasks:
        k = kw.strip().lower()
        if not k:
            continue
        if re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", low):
            return True
    return False


def split_segments(command):
    """Split a shell command line on && || ; | & and newlines, respecting quotes."""
    segs, cur, quote, i, n = [], [], None, 0, len(command or "")
    s = command or ""
    while i < n:
        c = s[i]
        if quote:
            cur.append(c)
            if c == "\\" and quote == '"' and i + 1 < n:
                cur.append(s[i + 1])
                i += 1
            elif c == quote:
                quote = None
        elif c in "'\"":
            quote = c
            cur.append(c)
        elif c == "\\" and i + 1 < n:
            cur.append(c)
            cur.append(s[i + 1])
            i += 1
        elif c in ";\n":
            segs.append("".join(cur))
            cur = []
        elif c in "&|":
            segs.append("".join(cur))
            cur = []
            if s[i + 1:i + 2] == c:
                i += 1
        else:
            cur.append(c)
        i += 1
    segs.append("".join(cur))
    return [x.strip() for x in segs if x.strip()]


_PREFIX_RE = re.compile(r"^(?:(?:[A-Za-z_][A-Za-z0-9_]*=\S*|sudo|command|exec|time|nohup|nice|env|builtin|xargs)\s+)+")


def normalize_segment(seg):
    """Strip leading VAR=val / sudo / env wrappers so patterns anchor on the real command."""
    s = seg.strip()
    # drop subshell/brace openers
    s = s.lstrip("({ \t")
    out = _PREFIX_RE.sub("", s)
    return out.strip() or s


def command_segments(command):
    return [normalize_segment(s) for s in split_segments(command)]


def match_command(rule, command):
    cmds = scope_of(rule)[2]
    if not cmds or not command:
        return False
    segs = command_segments(command)
    for rx in cmds:
        try:
            r = re.compile(rx)
        except re.error:
            continue
        for sg in segs:
            if r.search(sg):
                return True
    return False


def is_nsit_cli(command):
    return bool(re.search(r"(^|[\s/;&|\"'])nsit(\s|$)", command or "")) or "bin/nsit" in (command or "")


def command_tokens(command):
    try:
        return shlex.split(command)
    except ValueError:
        return (command or "").split()


def paths_in_command(command, root):
    """Candidate project-relative paths mentioned in a shell command."""
    out = []
    for tok in command_tokens(command):
        tok = tok.strip("\"'")
        if not tok or tok.startswith("-") and "/" not in tok:
            continue
        if "=" in tok and "/" in tok.split("=", 1)[1]:
            tok = tok.split("=", 1)[1]
        if tok.startswith("-"):
            continue
        out.append(rel_path(root, tok) if os.path.isabs(tok) else tok.lstrip("./") if tok.startswith("./") else tok)
    return out
