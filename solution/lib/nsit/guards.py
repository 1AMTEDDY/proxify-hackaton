"""Guards: rules with enforce patterns, watch-guards imported from CLAUDE.md, and evaluation."""
import datetime
import os
import re

from . import expiry, scope, store

KNOWN_COMMANDS = set("""npm npx pnpm yarn bun bunx pip pip3 pipx poetry uv pipenv conda git rm sudo curl wget docker
docker-compose podman make cmake python python3 node deno cargo go gradle mvn brew apt apt-get yum dnf kubectl helm
terraform ansible chmod chown dd eval ssh scp rsync mv cp kill pkill killall jest vitest mocha eslint prettier tsc
webpack vite pytest ruff black flake8 mypy rake bundle gem composer php ruby rustc dotnet nuget swift xcodebuild
pod flutter dart aws gcloud az heroku vercel netlify supabase prisma drizzle knex sequelize alembic psql mysql
redis-cli mongo sed awk find xargs tar unzip nano vim""".split())

_NEG_VERBS = (r"(?:never|don'?t|do not|dont|must not|should not|shouldn'?t|mustn'?t|avoid|stop|no)\s+"
              r"(?:ever\s+)?(?:run(?:ning)?|use|using|execute|executing|call|calling|invoke|invoking)\s+")
_NEVER_RE = re.compile(r"(?i)\b" + _NEG_VERBS + r"`([^`\n]+)`")
_INSTEAD_RE = re.compile(r"(?i)\b(?:use|run|prefer|using)\s+`([^`\n]+)`\s*(?:,\s*)?(?:instead of|rather than|over|not|and not|never)\s+`([^`\n]+)`")
_NOT_RE = re.compile(r"(?i)\buse\s+`([^`\n]+)`\s*,?\s*(?:but\s+)?(?:not|never)\s+`([^`\n]+)`")


_FLAG_ALIASES = {"--force": "f", "--recursive": "r", "--verbose": "v", "--yes": "y"}


def command_regex(cmd):
    """Segment-anchored regex for a literal command like `git push --force`.

    Leading words stay in order; flags may come anywhere after them (and `--force` also matches `-f`).
    """
    toks = cmd.split()
    words, flags = [], []
    for t in toks:
        (flags if t.startswith("-") and not words == [] else words).append(t)
    if not words:
        words, flags = toks, []
    look = ""
    for f in flags:
        letter = _FLAG_ALIASES.get(f)
        if f.startswith("--") and "=" not in f:
            alts = [re.escape(f)]
            if letter:
                alts.append(r"-[A-Za-z]*%s[A-Za-z]*" % letter)
            look += r"(?=.*\s(?:%s)(?:\s|=|$))" % "|".join(alts)
        elif re.match(r"^-[A-Za-z]{1,6}$", f):
            for ch in f[1:]:
                look += r"(?=.*\s-[A-Za-z]*%s[A-Za-z]*(?:\s|$))" % ch
        else:
            look += r"(?=.*\s%s(?:\s|$))" % re.escape(f)
    return "^" + look + r"\s+".join(_word_pattern(words, i) for i in range(len(words))) + r"(?=\s|$)"


# Spellings that mean the same thing, so `npm i left-pad` is caught by "never run `npm install`".
_FIRST_ALIASES = {"pip": ["pip", "pip3"], "pip3": ["pip", "pip3"], "python": ["python", "python3"],
                  "python3": ["python", "python3"]}
_SUB_ALIASES = {("npm", "install"): ["install", "i", "in", "add"], ("npm", "i"): ["install", "i", "in", "add"],
                ("npm", "add"): ["install", "i", "in", "add"], ("pnpm", "install"): ["install", "i"],
                ("pnpm", "i"): ["install", "i"], ("yarn", "install"): ["install"],
                ("npm", "uninstall"): ["uninstall", "un", "remove", "rm", "r"],
                ("npm", "remove"): ["uninstall", "un", "remove", "rm", "r"],
                ("pnpm", "remove"): ["remove", "rm", "uninstall", "un"],
                ("pnpm", "rm"): ["remove", "rm", "uninstall", "un"],
                ("npm", "test"): ["test", "t", "tst"], ("npm", "t"): ["test", "t", "tst"]}


def _word_pattern(words, i):
    w = words[i]
    if i == 0:
        alts = _FIRST_ALIASES.get(w)
    elif i == 1:
        alts = _SUB_ALIASES.get((words[0], w))
    else:
        alts = None
    if alts:
        return "(?:%s)" % "|".join(re.escape(a) for a in alts)
    return re.escape(w)


_ARG = r"[^\s|;&<>]"
# Extra options a lesson's command may carry and still be the same command: `make -C . test`, `make test -j4`,
# `pytest -q`. Make also takes a value after a short flag (`-C dir`, `-f file`) and VAR=value arguments.
_GEN_OPTS = r"(?:\s+--?[A-Za-z][\w\-]*(?:=" + _ARG + r"+)?)*"
_MAKE_OPTS = (r"(?:\s+(?:-[CfIoW]\s*" + _ARG + r"+|-[jl]\s*[\d.]*|-(?![CfIoWjl])[A-Za-z]+|"
              r"--[\w\-]+(?:=" + _ARG + r"+)?|[A-Za-z_]\w*=" + _ARG + r"*))*")
MAKE_HEADS = ("make", "gmake")


def exact_regex(cmd):
    """Regex matching this command line (whitespace-flexible), with extra options anywhere after the program name
    (`make -C . test`, `make test -j4`) and trailing redirects such as `2>&1` or `> out.log`, which change where
    output goes, not what runs. Other extra words (a different target or file) do not match."""
    toks = cmd.split()
    if not toks:
        return "^$"
    opts = _MAKE_OPTS if toks[0].rsplit("/", 1)[-1] in MAKE_HEADS else _GEN_OPTS
    body = re.escape(toks[0]) + opts + "".join(r"\s+" + re.escape(t) + opts for t in toks[1:])
    return "^" + body + r"(?:\s+\d*(?:>>?|<)&?\s*[^\s|;&]+)*\s*$"


def _alternative_in(clean, cmd):
    """'We use pnpm.' / 'use pnpm install instead' next to a prohibition -> 'pnpm'."""
    for m in re.finditer(r"(?i)\b(?:we use|use|using|prefer|run)\s+`?([A-Za-z][\w.\-]*(?: [\w.\-]+){0,2})`?", clean):
        alt = m.group(1).strip().rstrip(".,;:")
        if alt.split()[0].lower() not in ("the", "a", "an", "this", "that", "it", "any", "only", "caution", "care") \
                and alt != cmd:
            return alt
    return None


def _looks_like_command(cmd, verb_is_run):
    cmd = cmd.strip()
    if not cmd or len(cmd) > 80 or re.search(r"[<>{}]", cmd):
        return False
    if re.match(r"^[./~]", cmd) and "/" in cmd and not verb_is_run:
        return False
    first = cmd.split()[0]
    if not re.match(r"^[A-Za-z][\w.\-]*$", first):
        return False
    if first in KNOWN_COMMANDS:
        return True
    if verb_is_run:
        return True
    return len(cmd.split()) >= 2 and first.islower()


def _clean_line(line):
    t = line.strip()
    t = re.sub(r"^[-*+]\s+|^\d+[.)]\s+", "", t)
    return " ".join(t.split())


def _why_of(clean, rel="CLAUDE.md", no=0):
    """The reason written on the line: a because-clause, or the sentence after the prohibition."""
    m = re.search(r"(?i)\b(?:because|since|as it|so that|otherwise)\b(.*)$", clean)
    if m and len(m.group(1).strip()) > 8:
        return m.group(1).strip(" .:,;-")[:200]
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    rest = [s for s in sentences[1:] if not re.match(r"(?i)^(?:run|use|see|try|prefer|instead|call|ask)\b", s)]
    if rest:
        return " ".join(rest).strip()[:200]
    return "written project rule in %s line %d (no reason given there)" % (rel, no)


_GENERATED_DIRS = set(["generated", "gen", "dist", "build", "vendor", "node_modules", "__generated__", "out"])
_GENERATED_HEADER = re.compile(r"(?i)\bgenerated\b|do not edit|don'?t edit|auto-?generated")


def generated_reason(root, glob, alt=None):
    """'files there are generated, so hand edits are overwritten' for a generated folder, else None."""
    base = glob.replace("/**", "").rstrip("/*")
    d = os.path.join(root, base)
    parts = [p.lower() for p in base.split("/")]
    hit = bool(set(parts) & _GENERATED_DIRS)
    if not hit and os.path.isdir(d):
        checked = 0
        for dp, dns, fns in os.walk(d):
            for fn in sorted(fns):
                try:
                    with open(os.path.join(dp, fn), "r", encoding="utf-8", errors="replace") as f:
                        head = f.readline() + f.readline()
                except OSError:
                    continue
                checked += 1
                if _GENERATED_HEADER.search(head):
                    hit = True
                    break
                if checked >= 3:
                    break
            if hit or checked >= 3:
                break
    elif not hit and os.path.isfile(d):
        try:
            with open(d, "r", encoding="utf-8", errors="replace") as f:
                hit = bool(_GENERATED_HEADER.search(f.readline() + f.readline()))
        except OSError:
            pass
    if not hit:
        return None
    return "files there are generated, so hand edits are overwritten" + (" (regenerate with `%s`)" % alt if alt else "")


def blame_line(root, rel, no):
    """(author, iso date) of a committed line, or (None, None) when git cannot say."""
    if not no:
        return None, None
    rc, out = expiry.git(root, "blame", "-L", "%d,%d" % (no, no), "--porcelain", "--", rel)
    if rc != 0 or not out:
        return None, None
    first = out.splitlines()[0].split()
    if not first or set(first[0]) == set("0"):
        return None, None  # not committed yet
    author, when = None, None
    for l in out.splitlines()[1:12]:
        if l.startswith("author "):
            author = store.safe_name(l[7:]) or None
        elif l.startswith("author-time "):
            try:
                when = datetime.datetime.fromtimestamp(int(l[12:].strip()), datetime.timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%SZ")
            except (ValueError, OverflowError, OSError):
                when = None
    if author and author.lower() in ("not committed yet", ""):
        return None, None
    return author, when


_PLAIN_NEG_RE = re.compile(r"(?i)\b(?P<neg>" + _NEG_VERBS.rstrip() + r")\s*(?P<rest>[A-Za-z][^\n`]*)")
_PLAIN_STOP = set("""here there in on at unless because since for and or but when if so to from with without while
until anywhere ever again please instead""".split())


def _plain_command(rest, verb_is_run):
    """'git push --force here.' -> 'git push --force' when it starts with a known CLI tool."""
    out = []
    for i, tok in enumerate(rest.split()):
        end = bool(re.search(r"[.,;:!?]$", tok))
        t = tok.rstrip(".,;:!?")
        if not t or (i > 0 and t.lower() in _PLAIN_STOP) or len(out) >= 5:
            break
        if i == 0 and t not in KNOWN_COMMANDS:
            return None
        if i > 0 and not re.match(r"^[\w.\-=/:@~*]+$", t):
            break
        out.append(t)
        if end:
            break
    if not out or (len(out) < 2 and not verb_is_run):
        return None
    return " ".join(out)


_PATH_NEG = (r"(?:never|don'?t|do not|dont|must not|should not|shouldn'?t|mustn'?t|avoid|stop|no)\s+(?:ever\s+)?"
             r"(?:again\s+)?")
_PATH_VERB = (r"(?:hand[- ]?edit(?:ing)?|edit(?:ing)?|modify(?:ing)?|chang(?:e|ing)|touch(?:ing)?|"
              r"writ(?:e|ing)\s+to|overwrit(?:e|ing)|commit(?:ting)?\s+(?:directly\s+)?to|delet(?:e|ing)|remov(?:e|ing))")
_PATH_PROHIBITION_RE = re.compile(r"(?i)\b" + _PATH_NEG + _PATH_VERB + r"\b((?:[^.;!?\n]|\.(?=[^\s]))*)")
_PATH_SOFTENERS = re.compile(r"(?i)\b(unless|without|except|ask|before|if you|when you)\b")


def path_prohibition(text, root=None):
    """'Never hand-edit anything under `app/generated`' -> 'app/generated/**'. None when the text names no path."""
    for m in _PATH_PROHIBITION_RE.finditer(text or ""):
        if _PATH_SOFTENERS.search(m.group(0)):
            continue
        g = _glob_from_tokens(m.group(1).split(), root)
        if g:
            return g
    return None


_FREEZE_PATH = r"(`[^`\n]+`|[\w.\-/*~]+)"
_FREEZE_RES = [
    re.compile(r"(?i)\b(?:keep|leave)\s+" + _FREEZE_PATH + r"\s+(?:on\s+(?:the\s+)?(?:old|current|existing|"
               r"previous|fixed|v?\d)|as\s+(?:is|it is|it was|they are)|at\s+(?:v?\d|the current|its current)|unchanged|"
               r"untouched|alone|frozen|pinned|the way it is|exactly as|how it is)\b"),
    re.compile(r"(?i)\bfreeze\s+" + _FREEZE_PATH),
    re.compile(r"(?i)\bhands off\s+" + _FREEZE_PATH),
    re.compile(r"(?i)" + _FREEZE_PATH + r"\s+(?:is|stays|must stay|should stay|has to stay|remains)\s+(?:frozen|"
               r"untouched|unchanged|as it is|as is|off limits|off-limits)\b"),
    re.compile(r"(?i)\b(?:don'?t|do not|never|no one should|nobody should|must not)\s+(?:touch|change|modify|rewrite|"
               r"refactor|alter)\s+(?:anything in\s+|anything under\s+|the\s+)?" + _FREEZE_PATH),
]


def path_freeze(text, root=None):
    """'Keep app/payments/retry.py on the old logic... No changes now.' -> 'app/payments/retry.py'. A freeze is a
    hands-off rule too, so it gets the same block as 'never edit'. None when no path is frozen."""
    for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z])|\n", text or ""):
        if _PATH_SOFTENERS.search(sent):
            continue
        for rx in _FREEZE_RES:
            for m in rx.finditer(sent):
                g = _glob_from_tokens([m.group(1)], root)
                if g:
                    return g
    return None


def _glob_from_tokens(tokens, root):
    for tok in tokens:
        raw = tok.strip()
        ticked = raw.startswith("`")
        t = raw.strip("`\"'()[],.;:")
        if not t or t.startswith(("http:", "https:", "-")):
            continue
        has_ext = bool(re.search(r"\.\w{1,5}$|^\.", t))
        if "/" not in t and not (has_ext and (ticked or (root and os.path.exists(os.path.join(root, t))))):
            continue
        if re.match(r"^(?:and|or|e\.g|i\.e)", t, re.I) or t in ("/", "./"):
            continue
        if t.startswith("./"):
            t = t[2:]
        last = t.rstrip("/").rsplit("/", 1)[-1]
        if "*" in t:
            return t
        if t.endswith("/") or "." not in last or (root and os.path.isdir(os.path.join(root, t))):
            return t.rstrip("/") + "/**"
        return t
    return None


def extract_from_text(lines):
    """[(lineno, clean_line, forbidden_cmd, alternative_or_None)] from (no, text) pairs."""
    found = []
    for no, line in lines:
        clean = _clean_line(line)
        if not clean or clean.startswith("#"):
            continue
        hit = None
        m = _INSTEAD_RE.search(clean) or _NOT_RE.search(clean)
        if m:
            a, b = m.group(1).strip(), m.group(2).strip()
            if _looks_like_command(b, False) and (b.split()[0] in KNOWN_COMMANDS or a.split()[0] in KNOWN_COMMANDS):
                hit = (b, a)
        if not hit:
            for m in _NEVER_RE.finditer(clean):
                verb_is_run = bool(re.search(r"(?i)\brun(?:ning)?\s+$", clean[:m.start(1) - 1]))
                if _looks_like_command(m.group(1), verb_is_run):
                    hit = (m.group(1).strip(), None)
                    break
        if not hit:
            for m in _PLAIN_NEG_RE.finditer(clean):
                verb_is_run = bool(re.search(r"(?i)\brun(?:ning)?\b", m.group("neg")))
                plain = _plain_command(m.group("rest"), verb_is_run)
                if plain and _looks_like_command(plain, verb_is_run):
                    hit = (plain, None)
                    break
        if hit:
            found.append((no, clean, hit[0], hit[1]))
    return found


def _guard_why(root, clean, rel, no, key, alt):
    why = _why_of(clean, rel, no)
    if key[0] == "path" and why.startswith("written project rule"):
        return generated_reason(root, key[1], alt) or why
    return why


def _annotate_line(root, rel, no, why, who, when):
    """Give a hand-written rule line its reason and source, in place, once. Skipped when the line has no real
    reason to show or already carries a note."""
    if not why or why.startswith("written project rule") or who == "CLAUDE.md":
        return False
    path = os.path.join(root, rel)
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().split("\n")
    except (OSError, UnicodeDecodeError):
        return False
    if no < 1 or no > len(lines):
        return False
    line = lines[no - 1]
    if "(why:" in line or "nsit:" in line or not line.strip():
        return False
    short = why.strip().rstrip(".")
    if len(short) > 110:
        short = short[:110].rsplit(" ", 1)[0] + "..."
    lines[no - 1] = line.rstrip() + " (why: %s; %s, %s)" % (short, who, when)
    store.atomic_write(path, "\n".join(lines))
    return True


def import_claude_md_guards(root, ledger):
    """Create/retire watch guards from CLAUDE.md lines. Returns list of changes (strings)."""
    changes = []
    present = {}  # key -> (rel, no, clean, label, alt, enforce-part)
    for rel in expiry.claude_md_files(root):
        lines = expiry.read_lines_outside_block(root + "/" + rel)
        for no, clean, cmd, alt in extract_from_text(lines):
            present[("cmd", command_regex(cmd))] = (rel, no, clean, cmd, alt)
        for no, line in lines:
            clean = _clean_line(line)
            if not clean or clean.startswith("#"):
                continue
            glob = path_prohibition(clean, root)
            if glob:
                present.setdefault(("path", glob), (rel, no, clean, glob, None))
    by_key = {}
    for r in ledger["rules"]:
        if (r.get("source") or {}).get("kind") == "claude-md" and r.get("enforce"):
            e = r["enforce"]
            by_key[("path", e["forbid_path"]) if e.get("forbid_path") else ("cmd", e.get("forbid_command"))] = r
    for key, (rel, no, clean, label, alt) in sorted(present.items()):
        if key in by_key:
            continue
        alt = alt or _alternative_in(clean, label)
        author, when = blame_line(root, rel, no)
        if key[0] == "cmd":
            msg = ("Use `%s` instead of `%s`." % (alt, label)) if alt else \
                ("Do not run `%s`; follow the rule in %s." % (label, rel))
            enforce = {"forbid_command": key[1], "forbid_path": "", "mode": "block", "message": msg}
            watch = "`%s`" % label
        else:
            msg = ("Do not edit `%s` by hand. Use `%s` instead." % (label, alt)) if alt else \
                ("Do not edit `%s`; follow the rule in %s line %d." % (label, rel, no))
            enforce = {"forbid_command": "", "forbid_path": key[1], "mode": "block", "message": msg}
            watch = "edits to `%s`" % label
        rule = {
            "id": store.new_id(ledger, clean),
            "type": "guard",
            "text": clean,
            "why": _guard_why(root, clean, rel, no, key, alt),
            "who": author or "CLAUDE.md",
            "when": when or store.now_iso(),
            "source": {"kind": "claude-md", "quote": clean[:300], "session": "", "file": "%s:%d" % (rel, no)},
            "scope": {"paths": [], "tasks": [], "commands": []},
            "expires": None,
            "anchors": [],
            "enforce": enforce,
            "violations": 0,
            "status": "active",
            "status_reason": "",
            "superseded_by": None,
            "history": [],
        }
        store.add_history(rule, "imported", "watch guard imported from %s line %d" % (rel, no))
        if _annotate_line(root, rel, no, rule["why"], rule["who"], (rule["when"] or "")[:10]):
            store.add_history(rule, "annotated", "added the reason and source to %s line %d" % (rel, no))
        ledger["rules"].append(rule)
        changes.append("watching %s (from %s:%d)" % (watch, rel, no))
    for key, r in sorted(by_key.items(), key=lambda kv: kv[1]["id"]):
        if r.get("status") == "active" and key not in present:
            r["status"] = "retired"
            r["status_reason"] = "the line was removed from CLAUDE.md"
            store.add_history(r, "retired", r["status_reason"])
            changes.append("stopped watching %s (line gone from CLAUDE.md)" % r["id"])
    return changes


# --------------------------------------------------------------- evaluation

def _ago(when):
    return (when or "")[:10]


def deny_reason(rule, what):
    enf = rule.get("enforce") or {}
    src = rule.get("source") or {}
    bits = ['Blocked: %s breaks project rule [%s]: "%s".' % (what, rule["id"], rule.get("text", ""))]
    bits.append("Why: %s." % (rule.get("why") or "not recorded").rstrip("."))
    bits.append(_who_when(rule, src))
    right = enf.get("message") or ("Follow the rule: %s" % rule.get("text", ""))
    bits.append("Do it right: %s" % right)
    bits.append("If this rule is outdated, ask the user, then run `nsit retire %s --reason ...`." % rule["id"])
    return " ".join(bits)


def _who_when(rule, src):
    if src.get("kind") == "claude-md":
        return "Written in %s." % (src.get("file") or "CLAUDE.md")
    q = (' ("%s")' % src["quote"][:160]) if src.get("quote") else ""
    return "Agreed by %s on %s%s." % (rule.get("who") or "the user", _ago(rule.get("when")), q)


def warn_text(rule, what):
    enf = rule.get("enforce") or {}
    return ("Project rule [%s] was just broken (%s): \"%s\" Why: %s. %s Do it right: %s "
            "This is the warning; the next violation is blocked." %
            (rule["id"], what, rule.get("text", ""), (rule.get("why") or "").rstrip("."),
             _who_when(rule, rule.get("source") or {}), enf.get("message") or rule.get("text", "")))


def _is_nsit_segment(seg):
    """`nsit ...` or `[python3] <path>/bin/nsit ...`: the plugin's own CLI, whose arguments are only text."""
    toks = scope.command_tokens(scope.normalize_segment(seg))
    if toks and toks[0].rsplit("/", 1)[-1].startswith("python") and len(toks) > 1:
        toks = toks[1:]
    return bool(toks) and (toks[0] == "nsit" or toks[0].endswith("/bin/nsit"))


def evaluate_bash(ledger, command):
    """-> list of (rule, matched_segment) whose forbid_command matches a segment that really runs.

    Each segment is judged on its own: an `nsit` call next to it does not excuse it, and a setting only counts
    when it really reaches that segment (a VAR=x prefix, `env VAR=x`, or an earlier `export` not undone)."""
    if not command:
        return []
    raw = scope.split_segments(command)
    units = []  # (index of the top-level segment, segment text to match)
    for i, rs in enumerate(raw):
        if _is_nsit_segment(rs):
            continue
        for k, sg in enumerate(scope.command_segments(rs)):
            units.append((i, sg, k == 0))
        # `echo make test | sh`: text piped into a shell runs as a command
        if i > 0 and re.match(r"^\s*(?:\S*/)?(?:bash|sh|zsh|dash|ksh)(?:\s+-s)?\s*$", rs):
            m = re.match(r"^\s*(?:echo|printf)\s+(.+?)\s*$", raw[i - 1], re.S)
            if m:
                for sg in scope.command_segments(scope._unquote(m.group(1)) if m.group(1)[:1] in "'\"" else m.group(1)):
                    units.append((i, sg, False))
    hits = []
    for r in ledger["rules"]:
        if r.get("status") != "active":
            continue
        pat = (r.get("enforce") or {}).get("forbid_command")
        if not pat:
            continue
        try:
            rx = re.compile(pat)
        except re.error:
            continue
        for i, sg, top in units:
            if rx.search(sg) and not _is_the_fix(r, raw, i if top else None, command) and not _runs_nothing(sg):
                hits.append((r, sg))
                break
    return hits


def _settings_reaching(raw, i):
    """VAR=value settings in force for top-level segment i: its own prefix plus earlier exports not unset."""
    from . import lessons
    have = {}
    for seg in raw[:i]:
        seg = lessons.strip_redirects(seg).strip().lstrip("({ \t")
        m = re.match(r"^export\s+(.*)$", seg)
        if m:
            for w in m.group(1).split():
                if "=" in w and w.split("=", 1)[0].isidentifier():
                    have[w.split("=", 1)[0]] = w
            continue
        m = re.match(r"^unset\s+(.*)$", seg)
        if m:
            for name in m.group(1).split():
                have.pop(name, None)
    own = lessons.strip_redirects(raw[i]).lstrip("({ \t")
    for w in lessons.assignments(own):
        have[w.split("=", 1)[0]] = w
    # make exports VAR=value given as an argument to its recipes: `make test APP_ENV=test` works too
    toks = own.split()
    k = len(lessons.assignments(own))
    if len(toks) > k and toks[k].rsplit("/", 1)[-1] in MAKE_HEADS:
        for w in toks[k + 1:]:
            if "=" in w and w.split("=", 1)[0].isidentifier():
                have[w.split("=", 1)[0]] = w
    return set(have.values())


_MAKE_NO_RUN = set("--dry-run --just-print --recon --question --help --version --print-data-base -h -v -p".split())


def _runs_nothing(seg):
    """`make -n test`, `make test --help`: make only prints what it would do, so nothing is run."""
    toks = scope.command_tokens(scope.normalize_segment(seg))
    if not toks or toks[0].rsplit("/", 1)[-1] not in MAKE_HEADS:
        return False
    for t in toks[1:]:
        if t in _MAKE_NO_RUN or re.match(r"^-[A-Za-z]*[nq][A-Za-z]*$", t):
            return True
    return False


def _is_the_fix(rule, raw, i, command):
    """True when this segment runs in the working form a lesson names: never deny it."""
    works = ((rule.get("enforce") or {}).get("works") or "").strip()
    if rule.get("type") != "lesson" or not works:
        return False
    from . import lessons
    want = set(a for seg in lessons.segments(works) for a in lessons.assignments(seg))
    if want:
        return i is not None and want <= _settings_reaching(raw, i)
    return " ".join(works.split()) in " ".join(command.split())


_REDIRECT_RE = re.compile(r"(?:^|[^<>&\d])(?:\d|&)?>>?\|?\s*(?!&)([^\s;&|<>]+)")
_INPLACE = {"sed": ("-i", "--in-place"), "perl": ("-i", "-pi", "-pie", "-ni"), "gsed": ("-i", "--in-place")}
_DEST_LAST = ("cp", "mv", "install", "rsync", "ln")


def bash_write_targets(command):
    """Files a shell command writes to: `> f`, `>> f`, `tee f`, `sed -i ... f`, `perl -pi ... f`,
    `cp/mv/install ... dest`, `dd of=f`, `truncate ... f`. Looks inside `bash -c` and `$(...)` too.
    Paths are returned as written (strip quotes, no resolution)."""
    out = []
    for raw in scope.split_segments(command or ""):
        segs = [raw] + scope.command_segments(raw)[1:]
        for seg in segs:
            for m in _REDIRECT_RE.finditer(seg):
                t = m.group(1).strip("\"'")
                if t and t != "/dev/null" and not t.startswith("/dev/"):
                    out.append(t)
            toks = scope.command_tokens(scope.normalize_segment(re.sub(r"\d?>>?\s*\S+", " ", seg)))
            if not toks:
                continue
            head = toks[0].rsplit("/", 1)[-1]
            args = [t for t in toks[1:]]
            files = [t for t in args if not t.startswith("-")]
            if head == "tee":
                out.extend(files)
            elif head in _INPLACE and any(a == f or (a.startswith(f) and f == "-i") or
                                          (a.startswith("-") and not a.startswith("--") and "i" in a[1:] and head == "perl")
                                          for a in args for f in _INPLACE[head]):
                # the first non-flag argument is the script / expression; the rest are files
                body = files[1:] if not any(a in ("-e", "--expression") for a in args) else files
                out.extend(body)
            elif head in _DEST_LAST and len(files) >= 2:
                out.append(files[-1])
            elif head == "dd":
                out.extend(a[3:] for a in args if a.startswith("of="))
            elif head == "truncate":
                out.extend(files)
    seen, res = set(), []
    for t in out:
        t = t.strip("\"'")
        if t and t not in seen:
            seen.add(t)
            res.append(t)
    return res


def evaluate_bash_writes(ledger, root, command):
    """Path guards also cover files a shell command writes, so `sed -i` cannot get round a block on Edit."""
    hits = []
    for t in bash_write_targets(command):
        probe = t + "_" if t.endswith("/") else t  # a folder as the destination: anything written lands inside it
        for r, rel in evaluate_path(ledger, root, probe):
            if not any(r is h for h, _ in hits):
                hits.append((r, scope.rel_path(root, t) if t.endswith("/") else rel))
    return hits


def evaluate_path(ledger, root, file_path):
    rel = scope.rel_path(root, file_path)
    hits = []
    for r in ledger["rules"]:
        if r.get("status") != "active":
            continue
        g = (r.get("enforce") or {}).get("forbid_path")
        if g and scope.glob_match(g, rel):
            hits.append((r, rel))
    return hits


def apply_violation(rule):
    """Record a violation. Returns 'deny' or 'warn'. Mutates the rule (escalates warn -> block)."""
    enf = rule["enforce"]
    prior = int(rule.get("violations") or 0)
    rule["violations"] = prior + 1
    if enf.get("mode") == "block":
        store.add_history(rule, "blocked", "violation #%d blocked" % rule["violations"])
        return "deny"
    if prior >= 1:
        enf["mode"] = "block"
        store.add_history(rule, "escalated", "warn -> block after repeated violation #%d" % rule["violations"])
        return "deny"
    store.add_history(rule, "violation", "first violation allowed with a warning")
    return "warn"
