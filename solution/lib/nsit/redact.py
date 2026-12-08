"""Secret redaction and detection. Every string nsit persists goes through here first."""
import os
import re

PLACEHOLDER = "[REDACTED]"

# Full-match token patterns: the whole match is replaced.
_TOKEN_PATTERNS = [
    r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|$)",
    r"sk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_\-]{16,}",
    r"gh[pousr]_[A-Za-z0-9]{20,}",
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"npm_[A-Za-z0-9]{20,}",
    r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA)[A-Z0-9]{12,}\b",
    r"\bxox[abprs]-[A-Za-z0-9\-]{10,}",
    r"\bAIza[0-9A-Za-z_\-]{30,}",
    r"\bglpat-[A-Za-z0-9_\-]{16,}",
    r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}",
    r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{6,}",
    r"\b(?i:bearer)\s+[A-Za-z0-9._~+/=\-]{12,}",
]
_TOKEN_RE = re.compile("|".join("(?:%s)" % p for p in _TOKEN_PATTERNS))

# a URL with embedded credentials: keep the scheme, user and host
_URL_CRED_RE = re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.\-]{0,30}://[^\s:/@]{1,200}:)([^\s@/]{1,500})(@)")

# NAME=value / NAME: value where NAME mentions a secret word: keep key, redact value.
# All quantifiers are bounded so a long run of word characters cannot go quadratic.
_SECRET_WORDS = (r"(?:password|passwd|passphrase|secret|token|api[_-]?key|apikey|access[_-]?key|private[_-]?key"
                 r"|auth[_-]?key|client[_-]?secret|credential)")
_KV_RE = re.compile(
    r"(?i)([A-Za-z0-9_.\-]{0,40}" + _SECRET_WORDS + r"[A-Za-z0-9_.\-]{0,40}[\"']?[ \t]{0,20}[:=][ \t]{0,20})"
    r"(\"[^\"\n]{0,500}\"|'[^'\n]{0,500}'|[^\s\"',;]{1,500})"
)
_KV_QUICK = re.compile(r"(?i)pass|secret|token|key|credential|phrase|pin|code|word")

# Prose shapes: "the password is hunter", "apikey to X", "key: X", "use key X".
_SAYS_RE = re.compile(
    r"(?i)\b((?:pass(?:word|wd|phrase|code)|secret|token|api[ _-]?key|access[ _-]?key|private[ _-]?key|key|"
    r"(?:signing|secret|recovery|seed|unlock|master|login)[ _-]?(?:phrase|code|key|word)|pin(?:[ _-]?code)?|"
    r"code[ _-]?word|safe[ _-]?word)"
    r"(?:[ \t]{1,5}(?:is|was|are)[ \t]{1,5}|[ \t]{0,5}[=:][ \t]{0,5})"
    r"|(?:pass(?:word|wd|phrase)|secret|token|api[ _-]?key|access[ _-]?key|private[ _-]?key)[ \t]{1,5}to[ \t]{1,5}"
    r"|\b(?:use|using|with)[ \t]{1,5}(?:the[ \t]{1,5})?(?:api[ _-]?)?key[ \t]{1,5})"
    r"(\"[^\"\n]{1,300}\"|'[^'\n]{1,300}'|[\"']?[^\s\"',;]{3,300}[\"']?)")
_SAYS_PLAIN_OK = set("""the a an to not in on of for and or that this it its is be are was were set stored store
missing required expired expire invalid wrong used use using case value empty blank none null unset undefined same
different rotated rotate stale old new shared short long hardcoded read ignored loaded exposed checked committed
leaked here there too still also now just very really safe secret key token password never always only fine ok
correct valid stored saved kept hidden private public based enough needed what how why when where which who
bindings binding names name files file pairs pair map maps mapping value values board code codes
hashed encrypted reset locked protected managed generated provided configured validated working failing broken
changed changing expiring rotating rotated pending being given included supported sent injected passed updated
required missing expired needed loaded removed deleted revoked masked redacted""".split())

# curl -u user:pass / --user user:pass
_USERPASS_RE = re.compile(r"((?:^|\s)(?:-u|--user)[ =]['\"]?[^\s:'\"]{1,200}:)([^\s'\"]{3,300})")

# Password flags. A flag name that mentions a secret word, with its value after a space or "=".
_FLAG_RE = re.compile(
    r"(?i)((?<![\w-])--(?:[a-z0-9]{1,20}-){0,3}"
    r"(?:password|passwd|passphrase|secret|token|api-?key|access-?key|private-?key|auth-?key|client-?secret|credentials?)"
    r"(?:[ =]|[ \t]{1,5}))"
    r"(\"[^\"\n]{1,300}\"|'[^'\n]{1,300}'|[^\s\"'\-][^\s\"']{0,300})"
)
# Command-specific short flags. mysql takes -pVALUE (attached); sshpass and docker login take -p VALUE.
_MYSQL_P_RE = re.compile(
    r"\b((?:mysql|mysqldump|mysqladmin|mysqlimport|mysqlcheck|mariadb|mariadb-dump|mycli)\b[^|;&\n]{0,300}?\s-p)"
    r"(?!\[REDACTED\])([^\s\-][^\s]{0,300})")
_SSHPASS_RE = re.compile(r"\b(sshpass\b[^|;&\n]{0,300}?\s-p[ \t]{0,3})(?!\[REDACTED\])([^\s\-][^\s]{0,300})")
_LOGIN_P_RE = re.compile(
    r"\b((?:docker|podman|nerdctl|buildah|skopeo|helm|oras)\s+(?:registry\s+)?login\b[^|;&\n]{0,300}?\s-p[ \t]{1,3})"
    r"(?!\[REDACTED\])([^\s\-][^\s]{0,300})")

_HEX_RE = re.compile(r"(?<![A-Za-z0-9])[0-9a-fA-F]{32,}(?![A-Za-z0-9])")
_B64_RE = re.compile(r"(?<![A-Za-z0-9+/_=\-])[A-Za-z0-9+/_\-=]{32,}(?![A-Za-z0-9+/_=\-])")

_BORING_ENV_VALUES = {
    "development", "production", "localhost", "staging", "testing", "false", "true", "default",
    "undefined", "password",
}

_env_cache = {}


def _is_high_entropy(tok):
    if not (re.search(r"[A-Z]", tok) and re.search(r"[a-z]", tok) and re.search(r"[0-9]", tok)):
        return False
    # filenames/paths with many separators are not secrets
    if tok.count("/") >= 2 and "=" not in tok:
        return False
    return True


def env_values(root):
    """Values found in .env* files at the project root (read only to redact them)."""
    if not root:
        return []
    try:
        names = sorted(n for n in os.listdir(root) if n == ".env" or n.startswith(".env."))
    except OSError:
        return []
    sig = []
    for n in names:
        try:
            st = os.stat(os.path.join(root, n))
            sig.append((n, st.st_mtime_ns if hasattr(st, "st_mtime_ns") else st.st_mtime, st.st_size))
        except OSError:
            pass
    key = (root, tuple(sig))
    if key in _env_cache:
        return _env_cache[key]
    vals = set()
    for n, _, _ in sig:
        try:
            with open(os.path.join(root, n), "r", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    v = line.split("=", 1)[1].strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                        v = v[1:-1]
                    if len(v) >= 6 and v.lower() not in _BORING_ENV_VALUES:
                        vals.add(v)
        except OSError:
            pass
    out = sorted(vals, key=lambda s: (-len(s), s))
    _env_cache.clear()
    _env_cache[key] = out
    return out


_CHUNK = 20000


def redact(text, root=None, extra=()):
    """Return text with every secret-looking substring replaced by [REDACTED]."""
    if not isinstance(text, str) or not text:
        return text
    values = list(extra) + env_values(root)
    if len(text) <= _CHUNK:
        return _redact_chunk(text, values)
    # Long input: work in chunks on whitespace boundaries so the cost stays linear.
    parts, i, n = [], 0, len(text)
    while i < n:
        j = min(n, i + _CHUNK)
        if j < n:
            k = max(text.rfind("\n", i, j), text.rfind(" ", i, j))
            if k > i + _CHUNK // 2:
                j = k + 1
        parts.append(_redact_chunk(text[i:j], values))
        i = j
    return "".join(parts)


def _redact_chunk(text, values):
    out = text
    for v in values:
        if v and v in out:
            out = out.replace(v, PLACEHOLDER)
    out = _TOKEN_RE.sub(PLACEHOLDER, out)
    out = _URL_CRED_RE.sub(lambda m: m.group(1) + PLACEHOLDER + m.group(3), out)

    def _kv(m):
        val = m.group(2)
        if PLACEHOLDER in val:
            return m.group(0)
        if len(val.strip("\"'")) < 4:
            return m.group(0)
        return m.group(1) + PLACEHOLDER

    if _KV_QUICK.search(out):
        out = _KV_RE.sub(_kv, out)

        def _flag(m):
            if PLACEHOLDER in m.group(2):
                return m.group(0)
            return m.group(1) + PLACEHOLDER

        out = _FLAG_RE.sub(_flag, out)

        def _says(m):
            val = m.group(2)
            if PLACEHOLDER in val:
                return m.group(0)
            quoted = val[:1] in "\"'"
            if quoted:  # a quoted value is a value, never a state word: redact it, quotes and all
                return m.group(1) + PLACEHOLDER
            core = val.rstrip(".!?)]}")
            tail = val[len(core):]
            low = core.lower()
            # Only known state words ("password is required") stay. Any other word after "password is" may be
            # the password itself, so it goes, even a plain one like "stargazing".
            if len(core) < 3 or low in _SAYS_PLAIN_OK:
                return m.group(0)
            if m.group(1).lower().strip().startswith(("use", "using", "with")) and len(core) < 6:
                return m.group(0)
            return m.group(1) + PLACEHOLDER + tail

        out = _SAYS_RE.sub(_says, out)
    if "-p" in out:
        for rx in (_MYSQL_P_RE, _SSHPASS_RE, _LOGIN_P_RE):
            out = rx.sub(lambda m: m.group(1) + PLACEHOLDER, out)
    out = _USERPASS_RE.sub(lambda m: m.group(1) + PLACEHOLDER, out)
    out = _HEX_RE.sub(PLACEHOLDER, out)
    out = _B64_RE.sub(lambda m: PLACEHOLDER if _is_high_entropy(m.group(0)) else m.group(0), out)
    return out


def redact_deep(obj, root=None):
    """Redact every string inside nested dict/list structures (keys untouched)."""
    if isinstance(obj, str):
        return redact(obj, root)
    if isinstance(obj, list):
        return [redact_deep(x, root) for x in obj]
    if isinstance(obj, dict):
        return dict((k, redact_deep(v, root)) for k, v in obj.items())
    return obj


def secret_fraction(text, root=None):
    """Share (0..1) of the text that is redacted material."""
    if not text:
        return 0.0
    red = redact(text, root)
    if red == text:
        return 0.0
    kept = len(red.replace(PLACEHOLDER, ""))
    marks = red.count(PLACEHOLDER)
    # estimate the redacted length as the characters that disappeared plus placeholders
    removed = len(text) - kept
    del marks
    return max(0.0, min(1.0, float(removed) / float(len(text))))


def is_mostly_secret(text, root=None):
    """True when the text is (almost) nothing but a secret, so no rule can be kept."""
    if not text or not text.strip():
        return False
    red = redact(text, root)
    if red == text:
        return False
    if secret_fraction(text, root) >= 0.6:
        return True
    words = re.findall(r"[A-Za-z]{3,}", red.replace(PLACEHOLDER, " "))
    return len(words) < 2
