"""Offline tests. Nothing here writes a file, starts git or uses the network."""

import hashlib
import io
import json
import os
import unittest

from worktree_strand_check.cli import USAGE, main
from worktree_strand_check.snapshot import MAX_JSON_DEPTH

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(os.path.dirname(HERE), "samples")


def h(label):
    return hashlib.sha1(label.encode("ascii")).hexdigest()


def wt(path, head=None, branch=None, bare=False, detached=False, locked=False, prunable=False, status=()):
    return {"path": path, "head": head, "branch": branch, "bare": bare, "detached": detached,
            "locked": locked, "prunable": prunable, "status": None if status is None else list(status)}


def snap(worktrees, branches=None, unpushed=None):
    return {"version": 1, "worktrees": worktrees, "branches": branches or {}, "unpushed": unpushed or {}}


def run(argv, files=None, git=None, dirs=()):
    out, err = io.StringIO(), io.StringIO()

    def reader(path):
        if path not in (files or {}):
            raise FileNotFoundError(2, "No such file or directory")
        value = files[path]
        if isinstance(value, IsADirectoryError):
            raise value
        return value if isinstance(value, bytes) else json.dumps(value).encode("utf-8")

    code = main(argv, out, err, reader, git or FakeGit({}), lambda path: path in dirs)
    return code, out.getvalue(), err.getvalue()


def run_snap(data, *extra):
    return run(["--snapshot", "s.json", *extra], {"s.json": data})


class FakeGit:
    """Answers git argv tuples from a table and records every call."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, argv, env):
        self.calls.append((list(argv), dict(env)))
        answer = self.answers.get(tuple(argv[4:]) if argv[3] != "-C" else (argv[4],) + tuple(argv[5:]))
        if answer is None:
            return 1, b"", b"fatal: unexpected call\n"
        if isinstance(answer, OSError):
            raise answer
        return answer


def error_of(err):
    first, usage = err.split("\n")[:2]
    assert usage == USAGE, err
    return first


M1, M2, A1, A2, B1, X1 = h("m1"), h("m2"), h("a1"), h("a2"), h("b1"), h("x1")


class SnapshotTests(unittest.TestCase):
    def test_clean_sample_exit_0(self):
        with open(os.path.join(SAMPLES, "clean.json"), "rb") as handle:
            code, out, err = run_snap(handle.read())
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines()[-1], "result: 3 worktrees, 2 other branches, 0 flagged")

    def test_stranded_branch_worktree(self):
        data = snap([wt("/w/a", A2, "refs/heads/a")], {"refs/heads/a": A2, "refs/heads/b": A1},
                    {A1: [M1], A2: [A1]})
        code, out, _ = run_snap(data)
        self.assertEqual(code, 1)
        self.assertEqual(out, "worktree /w/a (branch a): stranded 1 commit [%s]\n"
                              "result: 1 worktree, 1 other branch, 1 flagged\n" % A2)

    def test_pushed_and_shared_commits_not_stranded(self):
        # M1 is not in unpushed, so a remote-tracking ref reaches it; A1 is held by two branches.
        data = snap([wt("/w/m", M1, "refs/heads/main")],
                    {"refs/heads/main": M1, "refs/heads/a": A1, "refs/heads/a-copy": A1}, {A1: [M1]})
        code, out, _ = run_snap(data)
        self.assertEqual((code, out.splitlines()[0]), (0, "worktree /w/m (branch main): ok"))
        data["branches"]["refs/heads/a-copy"] = M1
        code, out, _ = run_snap(data)
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines()[1], "branch a (not checked out): stranded 1 commit [%s]" % A1)

    def test_orphan_detached_head(self):
        data = snap([wt("/w/x", X1, detached=True), wt("/w/y", A1, detached=True)],
                    {"refs/heads/a": A1}, {X1: [A1]})
        code, out, _ = run_snap(data)
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), [
            "worktree /w/x (detached HEAD %s): orphan detached HEAD; stranded 1 commit [%s]" % (X1[:12], X1),
            "worktree /w/y (detached HEAD %s): ok" % A1[:12],
            "result: 2 worktrees, 1 other branch, 1 flagged"])

    def test_dirty_counts(self):
        status = ["M  a", " M b", "MM c", "UU d", "A  e", " D f", "?? g", "?? h", "T  i", "RC j"]
        code, out, _ = run_snap(snap([wt("/w/m", M1, "refs/heads/m", status=status)]))
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines()[0], "worktree /w/m (branch m): dirty (staged 6, unstaged 5, untracked 2)")

    def test_unknown_status_bare_and_unborn(self):
        data = snap([wt("/r.git", bare=True, status=None), wt("/w/new", None, "refs/heads/new"),
                     wt("/w/old", M1, "refs/heads/old", locked=True, prunable=True, status=None)])
        code, out, _ = run_snap(data)
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), [
            "worktree /r.git (bare): ok",
            "worktree /w/new (branch new, unborn): ok",
            "worktree /w/old (branch old, locked, prunable): dirty status unknown (no working tree status)",
            "result: 3 worktrees, 0 other branches, 1 flagged"])

    def test_long_history_and_cycles(self):
        chain = [h("c%d" % i) for i in range(30000)]
        unpushed = {sha: [chain[i - 1]] if i else [] for i, sha in enumerate(chain)}
        unpushed[chain[0]] = [chain[-1]]  # a cycle must not loop forever
        data = snap([wt("/w/m", chain[-1], "refs/heads/m")], {"refs/heads/m": chain[-1]}, unpushed)
        code, out, _ = run_snap(data, "--json")
        self.assertEqual(code, 1)
        self.assertEqual(len(json.loads(out)["worktrees"][0]["stranded"]), 30000)

    def test_text_lists_ten_commits(self):
        chain = sorted(h("t%d" % i) for i in range(12))
        data = snap([wt("/w/m", chain[0], "refs/heads/m")], {"refs/heads/m": chain[0]},
                    {sha: chain[i + 1:i + 2] for i, sha in enumerate(chain)})
        code, out, _ = run_snap(data)
        self.assertEqual(code, 1)
        self.assertIn("stranded 12 commits [%s, and 2 more]" % ", ".join(chain[:10]), out)


class ValidationTests(unittest.TestCase):
    def assertInvalid(self, data, message):
        code, out, err = run_snap(data)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(error_of(err), "worktree-strand-check: error: " + message)

    def test_invalid_json(self):
        self.assertInvalid(b"{", "snapshot is not valid JSON: Expecting property name enclosed in double quotes at line 1 column 2")
        self.assertInvalid(b"\xff", "snapshot is not UTF-8")
        self.assertInvalid(b"[" * 100000, "snapshot is not valid JSON: nested too deeply")
        self.assertInvalid(b"[" * (MAX_JSON_DEPTH + 1) + b"]" * (MAX_JSON_DEPTH + 1), "snapshot is not valid JSON: nested too deeply")
        self.assertInvalid(b'{"a":' * (MAX_JSON_DEPTH + 1) + b"1" + b"}" * (MAX_JSON_DEPTH + 1), "snapshot is not valid JSON: nested too deeply")
        self.assertInvalid(b"[" * MAX_JSON_DEPTH + b"]" * MAX_JSON_DEPTH, "snapshot must be an object")
        self.assertInvalid(b'"' + b"[" * (MAX_JSON_DEPTH + 20), "snapshot is not valid JSON: Unterminated string starting at at line 1 column 1")
        self.assertInvalid(b"]" + b"[" * (MAX_JSON_DEPTH + 20), "snapshot is not valid JSON: Expecting value at line 1 column 1")
        self.assertInvalid(b'{"version": 1, "version": 1}', "duplicate key version")
        self.assertInvalid(b'{"version": NaN}', "snapshot is not valid JSON: NaN is not allowed")
        self.assertInvalid(b"[]", "snapshot must be an object")

    def test_brackets_inside_strings_do_not_trigger_depth_limit(self):
        tricky_path = '/w/\\"' + "[" * (MAX_JSON_DEPTH + 50) + "\\\\" + "]" * (MAX_JSON_DEPTH + 50)
        data = snap([wt(tricky_path, M1, "refs/heads/m")], {"refs/heads/m": M1})
        code, out, err = run_snap(data)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("0 flagged", out)

    def test_schema_errors(self):
        good = wt("/w", M1, "refs/heads/m")
        cases = [
            ({"version": 1, "worktrees": [good], "branches": {}}, "snapshot is missing unpushed"),
            (dict(snap([good]), extra=1), "snapshot has unknown key extra"),
            (dict(snap([good]), version=True), "snapshot version must be 1"),
            (dict(snap([good]), version=2), "snapshot version must be 1"),
            (snap([]), "worktrees must be a non-empty list"),
            (snap([dict(good, path="")]), "worktrees[0].path must be a non-empty string"),
            (snap([dict(good, head=M1.upper())]), "worktrees[0].head must be a 40 or 64 character lowercase hex commit id"),
            (snap([dict(good, branch="refs/remotes/o/m")]), "worktrees[0].branch must be null or a refs/heads/ name"),
            (snap([dict(good, branch="refs/heads/")]), "worktrees[0].branch must be null or a refs/heads/ name"),
            (snap([dict(good, locked=0)]), "worktrees[0].locked must be true or false"),
            (snap([dict(good, status="clean")]), "worktrees[0].status must be a list or null"),
            (snap([wt("/b", bare=True)]), "worktrees[0]: a bare worktree has no head, branch, detached flag or status"),
            (snap([wt("/d", None, detached=True)]), "worktrees[0]: a detached worktree has a head and no branch"),
            (snap([wt("/d", M1, "refs/heads/m", detached=True)]), "worktrees[0]: a detached worktree has a head and no branch"),
            (snap([wt("/n", M1)]), "worktrees[0]: a worktree that is not bare or detached needs a branch"),
            (snap([good], {"main": M1}), "branches key main must be a refs/heads/ name"),
            (snap([good], {"refs/heads/m": "x"}), "branches[refs/heads/m] must be a 40 or 64 character lowercase hex commit id"),
            (snap([good], None, {"abc": []}), "unpushed key abc must be a 40 or 64 character lowercase hex commit id"),
            (snap([good], None, {M1: M2}), "unpushed[%s] must be a list of parent commit ids" % M1),
            (snap([good], None, {M1: [h("p")[:39]]}), "unpushed[%s] must be a 40 or 64 character lowercase hex commit id" % M1),
        ]
        for data, message in cases:
            with self.subTest(message=message):
                self.assertInvalid(data, message)

    def test_status_allowlist(self):
        for line in ("!! a", "   a", "X  a", "?M a", "M a", "M  ", 7):
            with self.subTest(line=line):
                code, out, err = run_snap(snap([wt("/w", M1, "refs/heads/m", status=[line])]))
                self.assertEqual((code, out), (2, ""))
                self.assertIn("worktrees[0].status[0]", err)
        sha256 = hashlib.sha256(b"x").hexdigest()
        code, _, _ = run_snap(snap([wt("/w", sha256, "refs/heads/m", status=["?? a b"])]))
        self.assertEqual(code, 1)


PORCELAIN = "\0".join([
    "worktree /srv/r.git", "bare", "",
    "worktree /w/main", "HEAD " + A1, "branch refs/heads/main", "",
    "worktree /w/spike", "HEAD " + X1, "detached", "",
    "worktree /w/new", "HEAD " + "0" * 40, "branch refs/heads/new", "locked on a usb drive", "",
    "worktree /w/gone", "HEAD " + M1, "branch refs/heads/gone", "locked", "prunable gitdir file points to non-existent location", "", ""])
LIST = ("/repo", "worktree", "list", "--porcelain", "-z")
REFS = ("/repo", "for-each-ref", "--format=%(objectname) %(refname) %(symref)", "refs/heads")
STATUS = ("status", "--porcelain", "-z", "--no-renames", "--untracked-files=normal", "--ignore-submodules=none")


def live_answers():
    return {
        LIST: (0, PORCELAIN.encode(), b""),
        REFS: (0, ("%s refs/heads/main \n%s refs/heads/gone \n%s refs/heads/alias refs/heads/main\n" % (A1, M1, A1)).encode(), b""),
        ("/repo", "rev-list", "--parents", "--branches", X1, "--not", "--remotes"):
            (0, ("%s %s\n%s\n" % (X1, M1, A1)).encode(), b""),
        ("/w/main",) + STATUS: (0, b"M  a b.txt\0?? new\nline\0", b""),
        ("/w/spike",) + STATUS: (0, b"", b""),
    }


class CollectorTests(unittest.TestCase):
    def test_git_commands_read_only(self):
        git = FakeGit(live_answers())
        os.environ["GIT_DIR"] = "/elsewhere/.git"
        try:
            code, _, err = run(["--repo", "/repo"], git=git, dirs=("/w/main", "/w/spike", "/w/gone"))
        finally:
            del os.environ["GIT_DIR"]
        self.assertEqual((code, err), (1, ""))
        self.assertEqual([argv[5:] for argv, _ in git.calls], [list(key[1:]) for key in (
            LIST, REFS, ("/repo", "rev-list", "--parents", "--branches", X1, "--not", "--remotes"), ("/w/main",) + STATUS, ("/w/spike",) + STATUS)])
        for argv, env in git.calls:
            self.assertEqual(argv[:4], ["git", "-c", "core.fsmonitor=false", "-C"])
            self.assertEqual(env.get("GIT_OPTIONAL_LOCKS"), "0")
            self.assertEqual(env.get("GIT_NO_LAZY_FETCH"), "1")
            self.assertEqual(sorted(name for name in env if name.startswith("GIT_")), ["GIT_NO_LAZY_FETCH", "GIT_OPTIONAL_LOCKS"])
            for word in ("fetch", "gc", "prune", "add", "remove", "commit", "reset", "checkout", "update-ref"):
                self.assertNotIn(word, argv)

    def test_live_report(self):
        code, out, _ = run(["--repo", "/repo"], git=FakeGit(live_answers()), dirs=("/w/main", "/w/spike"))
        self.assertEqual(code, 1)
        self.assertEqual(out, (
            "worktree /srv/r.git (bare): ok\n"
            "worktree /w/main (branch main): stranded 1 commit [%s]; dirty (staged 1, unstaged 0, untracked 1)\n"
            "worktree /w/spike (detached HEAD %s): orphan detached HEAD; stranded 1 commit [%s]\n"
            "worktree /w/new (branch new, unborn, locked): dirty status unknown (no working tree status)\n"
            "worktree /w/gone (branch gone, locked, prunable): dirty status unknown (no working tree status)\n"
            "result: 5 worktrees, 0 other branches, 4 flagged\n") % (A1, X1[:12], X1))

    def test_live_matches_snapshot(self):
        code, live, _ = run(["--repo", "/repo", "--json"], git=FakeGit(live_answers()), dirs=("/w/main", "/w/spike"))
        data = snap([wt("/srv/r.git", bare=True, status=None), wt("/w/main", A1, "refs/heads/main", status=["M  a b.txt", "?? new\nline"]),
                     wt("/w/spike", X1, detached=True), wt("/w/new", None, "refs/heads/new", locked=True, status=None),
                     wt("/w/gone", M1, "refs/heads/gone", locked=True, prunable=True, status=None)],
                    {"refs/heads/main": A1, "refs/heads/gone": M1}, {X1: [M1], A1: []})
        self.assertEqual((code, live), run_snap(data, "--json")[:2])

    def test_unexpected_git_output_exit_2(self):
        def record(*fields):
            return "\0".join(fields + ("", "")).encode()
        head, ref = "HEAD " + A1, "branch refs/heads/m"
        cases = [
            (LIST, record("worktree /w", "HEAD xyz", ref), "unexpected worktree list record: worktree /w|HEAD xyz|" + ref),
            (LIST, record("worktree /w", head, ref, "sparse"), "unexpected worktree list record: worktree /w|%s|%s|sparse" % (head, ref)),
            (LIST, record("worktree /decoy", "locked"), "unexpected worktree list record: worktree /decoy|locked"),
            (LIST, record("worktree /w", head), "unexpected worktree list record: worktree /w|" + head),
            (LIST, record("worktree /w", head, "branch "), "unexpected worktree list record: worktree /w|%s|branch " % head),
            (LIST, record("worktree /w", head, ref, "prunable", "locked"), "unexpected worktree list record: worktree /w|%s|%s|prunable|locked" % (head, ref)),
            (LIST, record(head, ref), "unexpected worktree list record: %s|%s" % (head, ref)),
            (LIST, record("worktree ", "bare"), "unexpected worktree list record: worktree |bare"),
            (LIST, b"worktree /w\nHEAD %s\nbranch refs/heads/m\n\n" % A1.encode(), "git worktree list output does not end with an empty record end"),
            (LIST, b"", "git worktree list output does not end with an empty record end"),
            (LIST, b"worktree /w\0bare\0", "git worktree list output does not end with an empty record end"),
            (LIST, b"worktree /w\0bare\0\0\0", "unexpected empty worktree list record"),
            (REFS, b"zz refs/heads/m \n", "unexpected for-each-ref line: zz refs/heads/m "),
            (REFS, ("%s refs/heads/m\n" % A1).encode(), "unexpected for-each-ref line: %s refs/heads/m" % A1),
            (("/repo", "rev-list", "--parents", "--branches", X1, "--not", "--remotes"), b"%s junk\n" % X1.encode(), "unexpected rev-list line: %s junk" % X1),
            (("/w/main",) + STATUS, b"!! ignored\0", "worktrees[1].status[0] has unknown status code !!"),
        ]
        for key, output, message in cases:
            with self.subTest(message=message):
                answers = live_answers()
                answers[key] = (0, output, b"")
                code, out, err = run(["--repo", "/repo"], git=FakeGit(answers), dirs=("/w/main",))
                self.assertEqual((code, out), (2, ""))
                self.assertEqual(error_of(err), "worktree-strand-check: error: " + message)

    def test_git_failures_exit_2(self):
        answers = live_answers()
        answers[LIST] = (128, b"", b"\n  fatal: not a git repository (or any of the parent directories): .git\nhint: second line\n")
        code, out, err = run(["--repo", "/repo"], git=FakeGit(answers))
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(error_of(err), "worktree-strand-check: error: git worktree failed: fatal: not a git repository (or any of the parent directories): .git")
        answers[LIST] = (129, b"", b"")
        self.assertEqual(error_of(run(["--repo", "/repo"], git=FakeGit(answers))[2]),
                         "worktree-strand-check: error: git worktree failed: exit code 129")
        answers[LIST] = FileNotFoundError(2, "No such file or directory")
        with self.assertRaises(FileNotFoundError):
            run(["--repo", "/repo"], git=FakeGit(answers))


class CliTests(unittest.TestCase):
    def test_samples_text_output(self):
        with open(os.path.join(SAMPLES, "stranded.json"), "rb") as handle:
            code, out, err = run_snap(handle.read())
        self.assertEqual((code, err), (1, ""))
        lines = out.splitlines()
        self.assertEqual(len(lines), 8)
        self.assertTrue(lines[2].startswith("worktree /work/shop-login (branch feature/login): stranded 2 commits ["))
        self.assertTrue(lines[2].endswith("]; dirty (staged 2, unstaged 2, untracked 1)"))
        self.assertTrue(lines[3].startswith("worktree /work/shop-spike (detached HEAD "))
        self.assertIn("): orphan detached HEAD; stranded 1 commit [", lines[3])
        self.assertEqual(lines[4], "worktree /work/shop-old (branch hotfix/old, prunable): dirty status unknown (no working tree status)")
        self.assertEqual(lines[5], "worktree /mnt/usb/shop-lab (branch lab, locked): ok")
        self.assertTrue(lines[6].startswith("branch topic/search (not checked out): stranded 3 commits ["))
        self.assertEqual(lines[7], "result: 6 worktrees, 3 other branches, 4 flagged")

    def test_json_output(self):
        data = snap([wt("/w/a", A2, "refs/heads/a", status=["?? x"]), wt("/r.git", bare=True, status=None)],
                    {"refs/heads/a": A2, "refs/heads/b": B1}, {A1: [M1], A2: [A1]})
        code, out, _ = run_snap(data, "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), {
            "branches": [{"branch": "b", "flagged": False, "head": B1, "stranded": []}],
            "flagged": 1,
            "worktrees": [
                {"branch": "a", "changes": {"staged": 0, "unstaged": 0, "untracked": 1}, "flagged": True, "head": A2,
                 "locked": False, "orphan_head": False, "path": "/w/a", "prunable": False, "state": "branch",
                 "status": "dirty", "stranded": sorted([A1, A2])},
                {"branch": None, "changes": None, "flagged": False, "head": None, "locked": False, "orphan_head": False,
                 "path": "/r.git", "prunable": False, "state": "bare", "status": "bare", "stranded": []}]})
        self.assertEqual(out, json.dumps(json.loads(out), indent=2, sort_keys=True) + "\n")

    def test_text_escapes_names(self):
        data = snap([wt("/w/\x1b[31mred\n\xe9\udcff\\", M1, "refs/heads/caf\xe9")])
        code, out, _ = run_snap(data)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], "worktree /w/\\x1b[31mred\\n\\xe9\\udcff\\\\ (branch caf\\xe9): ok")
        out.encode("ascii")
        code, out, _ = run_snap(data, "--json")
        out.encode("ascii")
        self.assertEqual(json.loads(out)["worktrees"][0]["path"], "/w/\x1b[31mred\n\xe9\udcff\\")

    def test_usage_errors_exit_2(self):
        cases = [
            ([], "give --snapshot FILE or --repo PATH"),
            (["--json"], "give --snapshot FILE or --repo PATH"),
            (["--snapshot", "s.json", "--repo", "/r"], "give only one of --snapshot and --repo"),
            (["--snapshot", "s.json", "--snapshot", "s.json"], "--snapshot given twice"),
            (["--json", "--json", "--repo", "/r"], "--json given twice"),
            (["--repo"], "--repo needs a value"),
            (["--repo", ""], "--repo needs a non-empty value"),
            (["--snapshot=s.json"], "unknown argument --snapshot=s.json"),
            (["/r"], "unknown argument /r"),
            (["--snapshot", "missing.json"], "cannot read missing.json: No such file or directory"),
            (["--snapshot", "dir"], "cannot read dir: Is a directory"),
        ]
        for argv, message in cases:
            with self.subTest(argv=argv):
                code, out, err = run(argv, {"s.json": snap([wt("/w", M1, "refs/heads/m")]), "dir": IsADirectoryError(21, "Is a directory")})
                self.assertEqual((code, out), (2, ""))
                self.assertEqual(error_of(err), "worktree-strand-check: error: " + message)

    def test_help_exit_0(self):
        for flag in ("-h", "--help"):
            self.assertEqual(run([flag, "--bogus"]), (0, USAGE + "\n", ""))


if __name__ == "__main__":
    unittest.main()
