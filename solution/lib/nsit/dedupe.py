"""Similarity, conflict detection, and scanning of CLAUDE.md / .claude/rules lines for overlaps."""
import difflib
import glob
import os
import re

from . import expiry, scope

STOPWORDS = set("""a an the to of in for and or is are be been being we you i it its this that these those with on at by from
as please should would could can will shall just also then than so if when while our your my their there here have has had
do does did not no dont don't never always must use using used instead rather over only any all every each one into onto
about up out""".split())
POLARITY_WORDS = set("never not no dont don't always must should avoid stop without use using instead rather".split())
NEG_RE = re.compile(r"\b(never|not|don'?t|do not|dont|avoid|stop|no longer|shouldn'?t|must not|mustn'?t|without|"
                    r"cannot|can'?t|forbid|forbidden|ban|banned|prohibit)\b", re.I)
POS_RE = re.compile(r"\b(always|must|should|use|using|prefer|keep|run|require|required)\b", re.I)


def tokens(text):
    t = re.sub(r"[`'\"]", "", (text or "").lower())
    words = re.findall(r"[a-z0-9][a-z0-9_.\-/]*[a-z0-9]|[a-z0-9]", t)
    out = []
    for w in words:
        w = w.strip(".-/_")
        if not w or w in STOPWORDS:
            continue
        out.append(w)
    return out


def tokset(text):
    return set(tokens(text))


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return float(len(a & b)) / float(len(a | b))


def _soft_eq(x, y):
    if x == y:
        return True
    a, b = (x, y) if len(x) <= len(y) else (y, x)
    return len(a) >= 4 and b.startswith(a) and len(b) - len(a) <= 4


def soft_jaccard(a, b):
    """Jaccard where linter/linters and commit/committing count as the same word (for paraphrase checks)."""
    if not a or not b:
        return 0.0
    used, hit = set(), 0
    for x in sorted(a):
        for y in sorted(b):
            if y not in used and _soft_eq(x, y):
                used.add(y)
                hit += 1
                break
    return float(hit) / float(len(a) + len(b) - hit)


def polarity(text):
    """-1 negative, +1 positive, 0 unknown."""
    if NEG_RE.search(text or ""):
        return -1
    if POS_RE.search(text or ""):
        return 1
    return 0


def negated_tokens(text):
    """Tokens that the sentence forbids: words after not/never/instead of/avoid up to punctuation."""
    out = set()
    for m in re.finditer(r"(?i)\b(?:not|never|don'?t|do not|avoid|stop|instead of|rather than|no longer|without)\b"
                         r"(?:\s+(?:use|using|run|running|call|ever))*\s+([^.;:\n]*)", text or ""):
        chunk = m.group(1)
        chunk = re.split(r"\b(?:but|and then|because|since|use|instead)\b|,", chunk, flags=re.I)[0]
        out |= set(tokens(chunk))
    return out


def positive_tokens(text):
    return tokset(text) - negated_tokens(text)


def subject_tokens(text):
    return set(w for w in tokens(text) if w not in POLARITY_WORDS)


def same_scope(a, b):
    ap, at, ac = scope.scope_of(a)
    bp, bt, bc = scope.scope_of(b)
    return (sorted(ap) == sorted(bp) and sorted(at) == sorted(bt) and sorted(ac) == sorted(bc))


def covers(new, old):
    """new rule's scope is the same as, or wider than, old's."""
    if scope.is_global(new):
        return True
    if same_scope(new, old):
        return True
    np, nt, nc = scope.scope_of(new)
    op, ot, oc = scope.scope_of(old)
    if np and not nt and not nc and op and not ot and not oc:
        return all(any(scope.glob_match(g, o) or g == o for g in np) for o in op)
    return False


def scopes_overlap(a, b):
    if scope.is_global(a) or scope.is_global(b):
        return True
    ap, at, ac = scope.scope_of(a)
    bp, bt, bc = scope.scope_of(b)
    if set(at) & set(bt) or set(ac) & set(bc):
        return True
    for x in ap:
        for y in bp:
            if x == y or scope.glob_match(x, y) or scope.glob_match(y, x):
                return True
            xs, ys = x.split("*")[0], y.split("*")[0]
            if xs and ys and (xs.startswith(ys) or ys.startswith(xs)):
                return True
    return False


_IDENT_RE = re.compile(r"[0-9]|[/_.]")


def _identifier_tokens(text):
    """Tokens that name one specific thing: anything with a digit, a path or dot, or inside backticks."""
    out = set(w for w in tokens(text) if _IDENT_RE.search(w))
    for chunk in re.findall(r"`([^`]+)`", text or ""):
        out |= set(tokens(chunk))
    return out


def _near(a, b):
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def same_statement(a_text, b_text):
    """True when two rule texts say (almost) the same thing, so one may replace the other.

    One differing token (a number, a module name, a path) is a different rule, not a rewording.
    """
    a, b = tokset(a_text), tokset(b_text)
    j = jaccard(a, b)
    if j < 0.5:
        return False
    da, db = a - b, b - a
    ids = _identifier_tokens(a_text) | _identifier_tokens(b_text)
    if (da | db) & ids:
        return False
    if not da or not db:
        return True  # one wording contains the other
    if j >= 0.75 and all(any(_near(x, y) for y in db) for x in da) and all(any(_near(y, x) for x in da) for y in db):
        return True  # only inflections differ
    return False


_PAIR_RES = [
    re.compile(r"(?i)\b(?:use|using|with)\s+`?([\w@./:\-]+)`?(?:\s+[^\s,.;]+){0,3}?,?\s+(?:instead of|rather than|over|and not|not)\s+`?([\w@./:\-]+)`?"),
    re.compile(r"(?i)\b(?:never|don'?t|do not|avoid|stop)\s+(?:use|using|run|running)?\s*`?([\w@./:\-]+)`?[^.;\n]{0,30}?[,.;]\s*"
               r"(?:and\s+)?(?:always\s+)?use\s+`?([\w@./:\-]+)`?"),
]


def replacement_pair(text):
    """(new_choice, avoided) from "use X instead of Y" / "never Y, use X", lowercased; or None."""
    t = text or ""
    m = _PAIR_RES[0].search(t)
    if m:
        return m.group(1).lower(), m.group(2).lower()
    m = _PAIR_RES[1].search(t)
    if m:
        return m.group(2).lower(), m.group(1).lower()
    return None


def find_overlaps(ledger, new):
    """Active rules that overlap `new`: [(rule, reason, supersede?)]."""
    out = []
    nf = (new.get("enforce") or {})
    ntok = tokset(new.get("text", ""))
    nsub = subject_tokens(new.get("text", ""))
    for r in ledger["rules"]:
        if r.get("status") != "active" or r.get("id") == new.get("id"):
            continue
        reason = None
        rf = r.get("enforce") or {}
        if nf.get("forbid_command") and nf.get("forbid_command") == rf.get("forbid_command"):
            reason = "same forbidden command pattern"
        elif nf.get("forbid_path") and nf.get("forbid_path") == rf.get("forbid_path"):
            reason = "same forbidden path"
        elif scopes_overlap(new, r):
            j = jaccard(ntok, tokset(r.get("text", "")))
            npair, rpair = replacement_pair(new.get("text", "")), replacement_pair(r.get("text", ""))
            if npair and rpair and npair[1] == rpair[1] and npair[0] != rpair[0]:
                reason = "both say what to use instead of `%s`; the newer choice (`%s`) replaces `%s`" % (
                    npair[1], npair[0], rpair[0])
            elif same_statement(new.get("text", ""), r.get("text", "")):
                reason = "similar wording (%.0f%% overlap)" % (j * 100)
            elif not ((_identifier_tokens(new.get("text", "")) ^ _identifier_tokens(r.get("text", "")))
                      & (ntok ^ tokset(r.get("text", "")))):
                pa, pb = polarity(new.get("text", "")), polarity(r.get("text", ""))
                js = jaccard(nsub, subject_tokens(r.get("text", "")))
                if pa and pb and pa != pb and js >= 0.34:
                    reason = "same subject, opposite polarity"
        if r.get("draft") and reason in ("same subject, opposite polarity", "same forbidden command pattern",
                                         "same forbidden path") or (r.get("draft") and reason and
                                                                    reason.startswith("similar wording")):
            reason = None  # a refined draft is not a reversal; say so below
        if not reason and r.get("draft"):
            q = (r.get("source") or {}).get("quote", "")
            if jaccard(ntok, tokset(q)) >= 0.4 or jaccard(ntok, tokset(r.get("text", ""))) >= 0.34:
                reason = "refines the auto-saved draft"
        if reason:
            out.append((r, reason, covers(new, r) or bool(r.get("draft"))))
    return out


# ---------------------------------------------------------------- markdown scan

def _candidate_files(root):
    files = [f for f in expiry.claude_md_files(root)]
    rd = os.path.join(root, ".claude", "rules")
    if os.path.isdir(rd):
        for p in sorted(glob.glob(os.path.join(rd, "**", "*.md"), recursive=True)):
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if os.path.basename(p).startswith("nsit-"):
                continue
            files.append(rel)
    return files


def _is_content_line(t):
    t = t.strip()
    if not t or t.startswith("#") or t.startswith("```") or t.startswith("---") or t.startswith("<!--"):
        return False
    return len(tokens(t)) >= 2


# Words too common to mean two lines are about the same thing ("Format code with black" is not about
# "do not switch it to the new backoff code").
_GENERIC = set("""code file files change changes changed new old logic thing things work works way ways
switch switched move moved update updated edit edits add added remove removed fix fixes make made
project repo app apps feature features version versions time times now later""".split())


def scan_lines(root, new_text, forbid_cmd=None, extra_pos=None):
    """Lines in CLAUDE.md / .claude/rules (outside nsit blocks) that duplicate or contradict `new_text`.

    Returns [{file, line, text, reason}].
    """
    out = []
    ntok = tokset(new_text)
    neg = negated_tokens(new_text)
    pos = ntok - neg
    npol = polarity(new_text)
    forbidden_words = set()
    if forbid_cmd:
        forbidden_words |= set(re.findall(r"[a-z][a-z0-9_\-]{1,}", re.sub(r"\\.", " ", forbid_cmd.lower())))
        forbidden_words -= set(["s", "b", "d", "w"])
    for rel in _candidate_files(root):
        path = os.path.join(root, rel)
        for no, line in expiry.read_lines_outside_block(path):
            if not _is_content_line(line):
                continue
            ltok = tokset(line)
            lneg = negated_tokens(line)
            j = jaccard(ntok, ltok)
            reason = None
            if j >= 0.5:
                reason = "duplicate" if polarity(line) == npol or not npol else "contradicts"
            elif (neg & (ltok - lneg)) - _GENERIC and len(ltok) >= 2:
                reason = "contradicts (still tells Claude to use `%s`)" % sorted((neg & (ltok - lneg)) - _GENERIC)[0]
            elif forbidden_words & (ltok - lneg) and polarity(line) >= 0:
                reason = "contradicts (mentions `%s`, which the new rule forbids)" % sorted(forbidden_words & ltok)[0]
            elif (pos & lneg) - _GENERIC:
                reason = "contradicts (forbids `%s`, which the new rule wants)" % sorted((pos & lneg) - _GENERIC)[0]
            else:
                js = jaccard(subject_tokens(new_text), subject_tokens(line))
                pl = polarity(line)
                if npol and pl and npol != pl and js >= 0.34:
                    reason = "contradicts (same subject, opposite polarity)"
            if reason:
                out.append({"file": rel, "line": no, "text": line.strip(), "reason": reason})
    return out


_LEAD_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_NOTE_RE = re.compile(r"\s*\((?:why|updated)\b[^()]*(?:\([^()]*\)[^()]*)*\)\s*$", re.I)


def _line_core(text):
    t = _LEAD_BULLET_RE.sub("", (text or "").strip())
    t = _NOTE_RE.sub("", t).strip()
    return " ".join(t.split()).rstrip(".").lower()


def find_line(root, line_text, rel="CLAUDE.md"):
    """Index of the line a person means by line_text, outside the managed block, or None. The bullet, a trailing
    full stop and the plugin's own "(why: ...)" note don't have to be typed: "Format code with black." finds
    "- Format code with black.". An exact match wins over a loose one."""
    try:
        with open(os.path.join(root, rel), "r", encoding="utf-8") as f:
            lines = f.read().split("\n")
    except OSError:
        return None
    want, core = line_text.strip(), _line_core(line_text)
    loose = None
    inblock = False
    for i, l in enumerate(lines):
        if l.strip() == expiry.BEGIN:
            inblock = True
        elif l.strip() == expiry.END:
            inblock = False
        elif not inblock:
            if l.strip() == want:
                return i
            if loose is None and core and _line_core(l) == core:
                loose = i
    return loose


def remove_exact_line(root, line_text, rel="CLAUDE.md"):
    """Remove the line find_line names. Returns the removed line, or None."""
    i = find_line(root, line_text, rel)
    if i is None:
        return None
    path = os.path.join(root, rel)
    with open(path, "r", encoding="utf-8") as f:
        lines = f.read().split("\n")
    gone = lines.pop(i)
    from . import store
    store.atomic_write(path, "\n".join(lines))
    return gone


# ------------------------------------------------------- relative time, in-place rewrites

_REL_TIME_RE = re.compile(r"(?i)[,;]?\s*\b(?:(?:just\s+)?(?:last|this|next)\s+(?:week|month|year|sprint|quarter|release|night)|"
                          r"yesterday|today|tonight|recently|lately|a (?:few )?(?:days?|weeks?|months?) ago|"
                          r"the other day|earlier this \w+|just now|a while ago|at the moment|for now)\b")


def strip_relative_time(text):
    """Drop 'last week', 'yesterday', 'recently' and the like: they rot. The date lives in `when`."""
    t = _REL_TIME_RE.sub("", text or "")
    t = re.sub(r"\s{2,}", " ", t)
    t = re.sub(r"\s+([.,;:])", r"\1", t).strip(" ,;")
    return t if len(tokens(t)) >= 1 else (text or "")


_BULLET_RE = re.compile(r"^(\s*(?:[-*+]|\d+[.)])\s+)?(.*?)\s*$", re.S)
_WHY_SUFFIX_RE = re.compile(r"\s*\((?:why|reason):[^)]*\)\s*$|\s*\([^()]*\d{4}-\d{2}-\d{2}\)\s*$")


def line_body(line):
    m = _BULLET_RE.match(line or "")
    return _WHY_SUFFIX_RE.sub("", m.group(2)).strip()


def confident_replacement(new_text, line):
    """True when the new rule clearly replaces this existing instruction line (safe to rewrite it in place)."""
    body = line_body(line)
    if len(tokens(body)) < 2:
        return False
    npair = replacement_pair(new_text)
    if npair:
        x, y = npair
        lpair = replacement_pair(body)
        if lpair == npair:
            return True
        lt = tokset(body)
        if y in lt and x not in lt and y not in negated_tokens(body):
            a = subject_tokens(new_text) - set([x, y])
            b = subject_tokens(body) - set([x, y])
            if jaccard(a, b) >= 0.5:
                return True
    if same_statement(new_text, body):
        return True
    pa, pb = polarity(new_text), polarity(body)
    if pa and pb and pa != pb and jaccard(subject_tokens(new_text), subject_tokens(body)) >= 0.6 and \
            not ((_identifier_tokens(new_text) ^ _identifier_tokens(body)) & (tokset(new_text) ^ tokset(body))):
        return True
    return False


def rewrite_line(root, rel, lineno, old_line, new_text, why="", who="", date=""):
    """Replace one line of `rel` (outside the managed block) with the new rule text, keeping its bullet style.

    Returns the new line, or None when the line is no longer there."""
    path = os.path.join(root, rel)
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().split("\n")
    except OSError:
        return None
    want = (old_line or "").strip()
    idx = None
    if 1 <= lineno <= len(lines) and lines[lineno - 1].strip() == want:
        idx = lineno - 1
    else:
        inblock = False
        for i, l in enumerate(lines):
            if l.strip() == expiry.BEGIN:
                inblock = True
            elif l.strip() == expiry.END:
                inblock = False
            elif not inblock and l.strip() == want:
                idx = i
                break
    if idx is None:
        return None
    m = _BULLET_RE.match(lines[idx])
    prefix = m.group(1) or (re.match(r"\s*", lines[idx]).group(0))
    body = new_text.strip()
    if not body.endswith((".", "!", "?")):
        body += "."
    meta = "; ".join(x for x in (("why: " + why.strip().rstrip(".")[:110]) if why.strip() else "",
                                  ", ".join(x for x in (who, (date or "")[:10]) if x)) if x)
    new = prefix + body + ((" (" + meta + ")") if meta else "")
    lines[idx] = new
    from . import store
    store.atomic_write(path, "\n".join(lines))
    return new


def replace_exact_line(root, rel, lineno, old_line, new_line):
    """Swap one line of `rel` for another when it is still there. Returns True when written."""
    path = os.path.join(root, rel)
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().split("\n")
    except OSError:
        return False
    if not (1 <= lineno <= len(lines)) or lines[lineno - 1] != old_line:
        return False
    lines[lineno - 1] = new_line
    from . import store
    store.atomic_write(path, "\n".join(lines))
    return True
