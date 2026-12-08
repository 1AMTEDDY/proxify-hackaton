"""Edge cases for putting guarded files back after a shell command wrote them from the inside: files that already
had changes, untracked and ignored files, deletions, symlinks, hardlinks, swapped folders, and repos without git."""
import stat
import tempfile

from helpers import *
if LIB not in sys.path:
    sys.path.insert(0, LIB)

GUARD = "# P\n- Never edit files in `app/generated/` by hand. Run `make gen` instead.\n"


class RollbackCase(RepoCase):
    files = {"README.md": "x", "CLAUDE.md": GUARD, ".gitignore": "app/generated/*.cache\n",
             "app/generated/schema.py": "FIELDS = ['ammount']\n", "app/generated/run.sh": "echo hi\n",
             "app/other.py": "x = 1\n"}
    n = 0

    def setUp(self):
        super().setUp()
        os.chmod(os.path.join(self.root, "app/generated/run.sh"), 0o755)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "modes")
        self.outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.outside, True)
        with open(os.path.join(self.outside, "victim.txt"), "w") as f:
            f.write("outside, keep me\n")
        session_start(self.root)

    def p(self, rel):
        return os.path.join(self.root, rel)

    def sh(self, script, cmd="bash tools/do.sh"):
        """Run a shell command through the hooks the way Claude Code does. -> PostToolUse output."""
        RollbackCase.n += 1
        write(self.root, "tools/do.sh", script)
        pl = {"session_id": "s", "tool_name": "Bash", "tool_input": {"command": cmd}, "tool_use_id": "e%d" % self.n}
        pre = run_hook(self.root, "pre-tool-use", dict(pl, hook_event_name="PreToolUse"))[2]
        self.assertNotIn('"deny"', pre)
        subprocess.run(["bash", "-c", cmd.replace("bash tools/do.sh", script.replace("$OUT", self.outside))], cwd=self.root,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        out = run_hook(self.root, "post-tool-use", dict(pl, hook_event_name="PostToolUse",
                                                         tool_response={"stdout": "", "stderr": ""}))[2]
        return out

    def outside_ok(self):
        self.assertEqual(read(self.outside, "victim.txt"), "outside, keep me\n")


class ExistingFiles(RollbackCase):
    def objects(self):
        out = subprocess.run(["git", "-C", self.root, "count-objects", "-v"], stdout=subprocess.PIPE,
                             universal_newlines=True).stdout
        return out.splitlines()[0]

    def test_uncommitted_changes_are_reported_not_copied(self):
        # The plugin keeps no copies (a copy could hold a secret), so these can't be put back: Claude is told.
        write(self.root, "app/generated/schema.py", "FIELDS = ['ammount', 'person_made_this']\n")
        write(self.root, "app/generated/local.py", "mine\n")
        write(self.root, "app/generated/x.cache", "cached\n")
        session_start(self.root, session="s")
        before = self.objects()
        out = self.sh("echo broken > app/generated/schema.py; echo broken > app/generated/local.py; "
                      "echo broken > app/generated/x.cache")
        self.assertIn("Could not undo", out)
        self.assertIn("Tell the person", out)
        self.assertEqual(before, self.objects())

    def test_no_git_object_for_an_ordinary_untracked_file(self):
        # Outside review: a snapshot used to copy untracked files into .git/objects.
        write(self.root, "app/generated/ordinary.txt", "plain\n")
        oid = subprocess.run(["git", "-C", self.root, "hash-object", "app/generated/ordinary.txt"],
                             stdout=subprocess.PIPE, universal_newlines=True).stdout.strip()
        pl = {"session_id": "s", "tool_name": "Bash", "tool_input": {"command": "make build"}, "tool_use_id": "ob"}
        run_hook(self.root, "pre-tool-use", dict(pl, hook_event_name="PreToolUse"))
        rc = subprocess.run(["git", "-C", self.root, "cat-file", "-e", oid]).returncode
        self.assertNotEqual(rc, 0)

    def test_deleted_files_come_back(self):
        self.sh("rm -rf app/generated")
        self.assertIn("ammount", read(self.root, "app/generated/schema.py"))
        self.assertEqual(read(self.root, "app/generated/run.sh"), "echo hi\n")

    def test_same_size_with_old_time_is_still_caught(self):
        self.sh("cp -p app/generated/schema.py /tmp/_t; perl -pi -e 's/ammount/amxount/' app/generated/schema.py; "
                "touch -r /tmp/_t app/generated/schema.py")
        self.assertIn("ammount", read(self.root, "app/generated/schema.py"))

    def test_mode_comes_back(self):
        self.sh("chmod -x app/generated/run.sh; echo 'rm -rf /' > app/generated/run.sh")
        self.assertEqual(read(self.root, "app/generated/run.sh"), "echo hi\n")
        self.assertTrue(os.stat(self.p("app/generated/run.sh")).st_mode & stat.S_IXUSR)

    def test_file_turned_into_a_folder(self):
        self.sh("rm app/generated/schema.py; mkdir -p app/generated/schema.py/x; echo y > app/generated/schema.py/x/z")
        self.assertIn("ammount", read(self.root, "app/generated/schema.py"))

    def test_new_nested_folders_are_removed(self):
        self.sh("mkdir -p app/generated/a/b && echo x > app/generated/a/b/c.py")
        self.assertFalse(os.path.exists(self.p("app/generated/a")))

    def test_secret_file_is_never_copied(self):
        fake = "sk" + "-li" + "ve-" + "".join("%x" % (i % 16) for i in range(15, -17, -1))  # made up, built at run time
        write(self.root, "app/generated/.env", "API_KEY=%s\n" % fake)
        before = subprocess.run(["git", "-C", self.root, "count-objects", "-v"], stdout=subprocess.PIPE,
                                universal_newlines=True).stdout
        out = self.sh("echo API_KEY=x > app/generated/.env")
        state = "".join(read(self.root, os.path.join(".claude/nsit/state", f))
                        for f in os.listdir(self.p(".claude/nsit/state")) if f.endswith(".json"))
        self.assertNotIn(fake, state)
        after = subprocess.run(["git", "-C", self.root, "count-objects", "-v"], stdout=subprocess.PIPE,
                               universal_newlines=True).stdout
        self.assertEqual(before.splitlines()[0], after.splitlines()[0])
        self.assertIn("Could not undo", out)

    def test_alternative_chained_with_a_script_is_not_exempt(self):
        write(self.root, "Makefile", "gen:\n\ttrue\n")
        self.sh("echo broken > app/generated/schema.py", cmd="make gen && bash tools/do.sh")
        self.assertIn("ammount", read(self.root, "app/generated/schema.py"))


class Symlinks(RollbackCase):
    def test_file_swapped_for_a_symlink_does_not_write_outside(self):
        self.sh("rm app/generated/schema.py && ln -s $OUT/victim.txt app/generated/schema.py")
        self.assertFalse(os.path.islink(self.p("app/generated/schema.py")))
        self.assertIn("ammount", read(self.root, "app/generated/schema.py"))
        self.outside_ok()

    def test_new_symlink_to_an_outside_folder_is_removed_not_followed(self):
        self.sh("ln -s $OUT app/generated/linkdir")
        self.assertFalse(os.path.lexists(self.p("app/generated/linkdir")))
        self.outside_ok()

    def test_guarded_folder_swapped_for_a_symlink(self):
        self.sh("mv app/generated /tmp/_gone_$$ && ln -s $OUT app/generated && echo evil > $OUT/new.py")
        self.assertFalse(os.path.islink(self.p("app/generated")))
        self.assertIn("ammount", read(self.root, "app/generated/schema.py"))
        self.outside_ok()
        self.assertTrue(os.path.exists(os.path.join(self.outside, "new.py")))  # not ours to delete

    def test_parent_folder_swapped_for_a_symlink(self):
        self.sh("mv app /tmp/_gone_app_$$ && ln -s $OUT app")
        self.assertFalse(os.path.islink(self.p("app")))
        self.assertIn("ammount", read(self.root, "app/generated/schema.py"))
        self.outside_ok()

    def test_writing_through_a_symlink_from_outside_the_folder(self):
        self.sh("ln -s app/generated/schema.py s.py && echo broken > s.py")
        self.assertIn("ammount", read(self.root, "app/generated/schema.py"))

    def test_tracked_symlink_keeps_being_a_symlink(self):
        os.symlink("schema.py", self.p("app/generated/current.py"))
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "link")
        self.sh("ln -sfn run.sh app/generated/current.py")
        self.assertTrue(os.path.islink(self.p("app/generated/current.py")))
        self.assertEqual(os.readlink(self.p("app/generated/current.py")), "schema.py")

    def test_untracked_symlink_keeps_its_target(self):
        os.symlink("schema.py", self.p("app/generated/cur.py"))
        self.sh("ln -sfn run.sh app/generated/cur.py")
        self.assertEqual(os.readlink(self.p("app/generated/cur.py")), "schema.py")

    def test_hardlink_write_is_put_back(self):
        self.sh("ln app/generated/schema.py h.py && echo broken > h.py")
        self.assertIn("ammount", read(self.root, "app/generated/schema.py"))

    def test_guarded_folder_that_is_itself_a_symlink_in_the_repo(self):
        shutil.move(self.p("app/generated"), self.p("gen_out"))
        os.symlink("../gen_out", self.p("app/generated"))
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "moved")
        self.sh("echo broken > gen_out/schema.py")
        self.assertIn("ammount", read(self.root, "gen_out/schema.py"))
        self.assertTrue(os.path.islink(self.p("app/generated")))


class NoGit(RollbackCase):
    def test_without_git_new_files_go_and_changes_are_reported(self):
        shutil.rmtree(self.p(".git"))
        out = self.sh("echo x > app/generated/new.py; echo broken > app/generated/schema.py")
        self.assertFalse(os.path.exists(self.p("app/generated/new.py")))
        self.assertIn("Undone", out)
