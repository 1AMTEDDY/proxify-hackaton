"""Shared test helpers: temp git repos, CLI/hook drivers (subprocess, exactly like Claude Code)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
NSIT = os.path.join(PLUGIN, "bin", "nsit")
LIB = os.path.join(PLUGIN, "lib")


def git(root, *args):
    p = subprocess.run(["git", "-C", root] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True)
    if p.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), p.stderr))
    return p.stdout.strip()


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    return path


def read(root, rel):
    with open(os.path.join(root, rel)) as f:
        return f.read()


def commit_all(root, msg="commit"):
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", msg)


def make_repo(files=None):
    root = os.path.realpath(tempfile.mkdtemp(prefix="nsit-test-"))
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "dev@example.com")
    git(root, "config", "user.name", "Dana Dev")
    git(root, "config", "commit.gpgsign", "false")
    write(root, ".git/info/exclude", ".claude/\nCLAUDE.md.bak\n")
    for rel, text in (files or {"README.md": "# demo\n"}).items():
        write(root, rel, text)
    commit_all(root, "init")
    return root


def env_for(root, extra=None):
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = root
    env.pop("NSIT_TODAY", None)
    env.pop("NSIT_NOW", None)
    env.pop("CLAUDECODE", None)  # the suite may itself run inside Claude Code; tests opt in to that
    if extra:
        env.update(extra)
    return env


def run_cli(root, *args, **kw):
    p = subprocess.run([sys.executable, NSIT] + list(args), cwd=root, env=env_for(root, kw.get("env")),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    return p.returncode, p.stdout, p.stderr


def run_hook(root, event, payload=None, raw=None, env=None, cwd=None):
    """Run `nsit hook <event>` with JSON on stdin. Returns (rc, parsed_json_or_None, stdout, stderr)."""
    data = {"session_id": "sess-1", "cwd": root, "transcript_path": "/tmp/none.jsonl",
            "permission_mode": "default"}
    data.update(payload or {})
    stdin = raw if raw is not None else json.dumps(data)
    p = subprocess.run([sys.executable, NSIT, "hook", event], cwd=cwd or root, env=env_for(root, env),
                       input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    parsed = None
    if p.stdout.strip():
        parsed = json.loads(p.stdout)
    return p.returncode, parsed, p.stdout, p.stderr


def ctx(parsed):
    if not parsed:
        return ""
    return parsed.get("hookSpecificOutput", {}).get("additionalContext", "")


def pre_bash(root, command, session="sess-1"):
    return run_hook(root, "pre-tool-use", {"session_id": session, "hook_event_name": "PreToolUse",
                                           "tool_name": "Bash", "tool_input": {"command": command},
                                           "tool_use_id": "t1"})


def pre_tool(root, tool, tool_input, session="sess-1"):
    return run_hook(root, "pre-tool-use", {"session_id": session, "hook_event_name": "PreToolUse",
                                           "tool_name": tool, "tool_input": tool_input, "tool_use_id": "t1"})


def prompt(root, text, session="sess-1"):
    return run_hook(root, "user-prompt-submit", {"session_id": session, "hook_event_name": "UserPromptSubmit",
                                                 "prompt": text})


def session_start(root, session="sess-1", source="startup"):
    return run_hook(root, "session-start", {"session_id": session, "hook_event_name": "SessionStart",
                                            "source": source})


def post_fail(root, command, error, session="sess-1"):
    return run_hook(root, "post-tool-use-failure", {"session_id": session, "hook_event_name": "PostToolUseFailure",
                                                    "tool_name": "Bash", "tool_input": {"command": command},
                                                    "error": error, "is_interrupt": False, "tool_use_id": "t2"})


def post_ok(root, command, stdout="ok", session="sess-1"):
    return run_hook(root, "post-tool-use", {"session_id": session, "hook_event_name": "PostToolUse",
                                            "tool_name": "Bash", "tool_input": {"command": command},
                                            "tool_response": {"stdout": stdout, "stderr": "", "interrupted": False},
                                            "tool_use_id": "t3"})


def stop(root, active=False, session="sess-1"):
    return run_hook(root, "stop", {"session_id": session, "hook_event_name": "Stop", "stop_hook_active": active,
                                   "last_assistant_message": "done"})


def ledger(root):
    with open(os.path.join(root, ".claude", "nsit", "ledger.json")) as f:
        return json.load(f)


def rule_by_text(root, fragment):
    for r in ledger(root)["rules"]:
        if fragment in r["text"]:
            return r
    raise AssertionError("no rule containing %r in %s" % (fragment, [r["text"] for r in ledger(root)["rules"]]))


def all_files(root):
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d != ".git"]
        for fn in fns:
            out.append(os.path.join(dp, fn))
    return out


class RepoCase(unittest.TestCase):
    files = None

    def setUp(self):
        self.root = make_repo(self.files)
        self.addCleanup(shutil.rmtree, self.root, True)

    def add(self, *args):
        rc, out, err = run_cli(self.root, "add", *args)
        return rc, out, err

    def add_ok(self, *args):
        rc, out, err = run_cli(self.root, "add", *args)
        self.assertEqual(rc, 0, "add failed: %s %s" % (out, err))
        return out
