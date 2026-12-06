import os
import random
import string
import sys
import unittest

from helpers import *

sys.path.insert(0, LIB)
from nsit import redact  # noqa: E402

_rnd = random.Random(7)


def rs(n, alphabet=string.ascii_letters + string.digits):
    return "".join(_rnd.choice(alphabet) for _ in range(n))


ANT = "sk-ant-" + rs(40)
GHP = "ghp_" + rs(36)
AKIA = "AKIA" + rs(16, string.ascii_uppercase + string.digits)
APIKEY = "API_KEY=" + rs(24)
APIVAL = APIKEY.split("=")[1]
ENVVAL = "zq" + rs(18, string.ascii_lowercase)
JWT = "eyJ" + rs(20) + ".eyJ" + rs(20) + "." + rs(20)
PEM = "-----BEGIN " + "RSA PRIVATE KEY-----\n" + rs(60) + "\n-----END RSA PRIVATE KEY-----"
URLCRED = "postgres://admin:" + rs(14) + "@db.internal:5432/app"
HEX = "".join(_rnd.choice("0123456789abcdef") for _ in range(40))
ALL = [ANT, GHP, AKIA, APIVAL, ENVVAL, JWT, URLCRED.split(":")[2].split("@")[0], HEX]


class RedactUnitTests(unittest.TestCase):
    def test_each_shape_redacted(self):
        for s in (ANT, GHP, AKIA, JWT, PEM, "Authorization: Bearer " + rs(30), "xoxb-" + rs(12) + "-" + rs(12),
                  "npm_" + rs(36), "github_pat_" + rs(40)):
            out = redact.redact("token here " + s + " end")
            self.assertIn("[REDACTED]", out, s)
            self.assertNotIn(s.split()[-1][:20], out, s)

    def test_key_value_keeps_key(self):
        out = redact.redact("export API_KEY=" + APIVAL + " && run")
        self.assertIn("API_KEY=[REDACTED]", out)
        self.assertNotIn(APIVAL, out)
        out = redact.redact('password: "hunter2hunter2" and secret = abcdef123')
        self.assertNotIn("hunter2", out)
        self.assertNotIn("abcdef123", out)

    def test_url_credentials(self):
        out = redact.redact(URLCRED)
        self.assertIn("postgres:" + "//admin:[REDACTED]@db.internal", out)

    def test_high_entropy_and_hex(self):
        self.assertNotIn(HEX, redact.redact("sha " + HEX))
        long_mixed = "Ab1" + rs(40)
        self.assertNotIn(long_mixed, redact.redact("value " + long_mixed))

    def test_normal_text_untouched(self):
        for s in ("Use pnpm, not npm (why: lockfile is pnpm-lock.yaml)", "src/components/some/very/long/path/to/File.tsx",
                  "r-20261206-use-pnpm-not-npm-for-install-please", "Do not log the token, use the vault",
                  "git rev abc1234 merged", "keep passwords out of logs"):
            self.assertEqual(redact.redact(s), s)

    def test_env_values_loaded_and_redacted(self):
        root = make_repo({".env": "DB_PASS=%s\nDEBUG=true\nSHORT=ab\n# c=comment-value-here\nQ=\"quoted secret val\"\n" % ENVVAL})
        self.addCleanup(__import__("shutil").rmtree, root, True)
        out = redact.redact("the db pass is %s ok, debug=true, quoted secret val" % ENVVAL, root)
        self.assertNotIn(ENVVAL, out)
        self.assertNotIn("quoted secret val", out)
        self.assertIn("debug=true", out)

    def test_mostly_secret(self):
        self.assertTrue(redact.is_mostly_secret(ANT))
        self.assertTrue(redact.is_mostly_secret("API_KEY=" + APIVAL))
        self.assertTrue(redact.is_mostly_secret(GHP + " " + AKIA))
        self.assertFalse(redact.is_mostly_secret("Read the API key from the environment instead of hard-coding it"))
        self.assertFalse(redact.is_mostly_secret("Never commit tokens like " + GHP + " to this repo, rotate monthly"))


class SecretsOnDiskTests(RepoCase):
    files = {"README.md": "x\n", ".env": "STRIPE_WEBHOOK=%s\nDEBUG=1\n" % ENVVAL}

    def assert_clean(self):
        for path in all_files(self.root):
            with open(path, "rb") as f:
                data = f.read().decode("utf-8", "replace")
            if path.endswith(".env"):
                continue
            for s in ALL + [PEM[30:60]]:
                self.assertNotIn(s, data, "%s leaked into %s" % (s[:12], os.path.relpath(path, self.root)))

    def test_add_refuses_mostly_secret(self):
        for text in (ANT, "API_KEY=" + APIVAL, ENVVAL, GHP):
            rc, out, err = self.add("--text", text, "--why", "because")
            self.assertNotEqual(rc, 0, text)
            self.assertIn("secret", err.lower())
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/nsit/ledger.json")))
        self.assert_clean()

    def test_every_write_path_redacts(self):
        # CLI: text, why, quote, who, commands, forbid
        rc, out, err = self.add("--text", "Deploy with token %s via the CI vault only" % GHP,
                                "--why", "the key %s was leaked once, %s" % (AKIA, APIKEY),
                                "--quote", "use %s not %s, and %s" % (ENVVAL, ANT, URLCRED),
                                "--who", "Sam", "--paths", "deploy/**", "--forbid-cmd", "^curl .*%s" % ENVVAL)
        self.assertEqual(rc, 0, err)
        self.assertIn("redacted", out)
        # learn with secrets in the commands and a failure log carrying output
        post_fail(self.root, "curl -H 'Authorization: Bearer %s' https://x.test/%s" % (rs(30), HEX),
                  "Exit code 22\nHTTP 401 for key %s\n%s\n%s" % (ANT, APIKEY, PEM))
        run_cli(self.root, "learn", "--failed", "deploy.sh --key %s" % GHP, "--works", "deploy.sh --key-file k",
                "--why", "inline %s breaks" % AKIA)
        # prompt hook with secrets in the user's words
        prompt(self.root, "From now on use the vault. Never paste %s or %s, per Dana" % (ANT, APIKEY))
        # SessionStart with a CLAUDE.md that contains secrets in a guard line
        planted = "- Never run `deploy --token %s` by hand because %s\n" % (GHP, ANT)
        write(self.root, "CLAUDE.md", planted)
        session_start(self.root)
        pre_bash(self.root, "deploy --token %s" % GHP)
        pre_bash(self.root, "deploy --token %s" % GHP)
        post_ok(self.root, "echo %s" % ANT)
        run_cli(self.root, "skip", "--reason", "just %s" % ANT)
        run_cli(self.root, "retire", rule_by_text(self.root, "Deploy with token")["id"], "--reason", "leaked " + GHP)
        run_cli(self.root, "check")
        run_cli(self.root, "tidy")
        write(self.root, "CLAUDE.md", read(self.root, "CLAUDE.md").replace(planted, ""))  # the user's own line
        self.assert_clean()
        # the redacted placeholders are what remains
        self.assertIn("[REDACTED]", read(self.root, ".claude/nsit/ledger.json"))

    def test_global_rule_block_and_rules_files_are_clean(self):
        rc, out, err = self.add("--text", "Rotate keys, never keep %s in the repo" % ANT, "--why", "leak %s" % GHP,
                                "--quote", ENVVAL)
        self.assertEqual(rc, 0, err)
        rc, out, err = self.add("--text", "API files must not embed %s" % AKIA, "--why", "w", "--paths", "api/**")
        self.assertEqual(rc, 0, err)
        self.assertIn("Rotate keys", read(self.root, "CLAUDE.md"))
        self.assert_clean()

    def test_hook_output_never_echoes_secrets(self):
        rc, parsed, out, err = prompt(self.root, "From now on never paste %s anywhere" % ANT)
        self.assertNotIn(ANT, out)
        post_fail(self.root, "run --key %s" % GHP, "Exit code 2\nbad key %s" % GHP)
        rc, parsed, out, err = post_ok(self.root, "run2 --key %s" % GHP)
        self.assertNotIn(GHP, out)

    def test_env_file_value_in_commands_is_redacted(self):
        post_fail(self.root, "curl https://api.test -d %s" % ENVVAL, "Exit code 1\nrejected %s" % ENVVAL)
        self.assert_clean()


if __name__ == "__main__":
    unittest.main()
