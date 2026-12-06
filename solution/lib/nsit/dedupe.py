"""Similarity, conflict detection, and scanning of CLAUDE.md / .claude/rules lines for overlaps."""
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
            if j >= 0.5:
                reason = "similar wording (%.0f%% overlap)" % (j * 100)
            else:
                pa, pb = polarity(new.get("text", "")), polarity(r.get("text", ""))
                js = jaccard(nsub, subject_tokens(r.get("text", "")))
                if pa and pb and pa != pb and js >= 0.34:
                    reason = "same subject, opposite polarity"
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
            elif neg & (ltok - lneg) and len(ltok) >= 2:
                reason = "contradicts (still tells Claude to use `%s`)" % sorted(neg & (ltok - lneg))[0]
            elif forbidden_words & (ltok - lneg) and polarity(line) >= 0:
                reason = "contradicts (mentions `%s`, which the new rule forbids)" % sorted(forbidden_words & ltok)[0]
            elif pos & lneg:
                reason = "contradicts (forbids `%s`, which the new rule wants)" % sorted(pos & lneg)[0]
            else:
                js = jaccard(subject_tokens(new_text), subject_tokens(line))
                pl = polarity(line)
                if npol and pl and npol != pl and js >= 0.34:
                    reason = "contradicts (same subject, opposite polarity)"
            if reason:
                out.append({"file": rel, "line": no, "text": line.strip(), "reason": reason})
    return out


def remove_exact_line(root, line_text, rel="CLAUDE.md"):
    """Remove the first line equal to line_text (outside the managed block). Returns True if removed."""
    path = os.path.join(root, rel)
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().split("\n")
    except OSError:
        return False
    want = line_text.strip()
    inblock = False
    for i, l in enumerate(lines):
        if l.strip() == expiry.BEGIN:
            inblock = True
        elif l.strip() == expiry.END:
            inblock = False
        elif not inblock and l.strip() == want:
            del lines[i]
            from . import store
            store.atomic_write(path, "\n".join(lines))
            return True
    return False
