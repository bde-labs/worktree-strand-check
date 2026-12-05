"""Build a snapshot object from a live repository with read-only git commands.

Only four git subcommands run: worktree list, for-each-ref, rev-list and
status. Each runs with GIT_OPTIONAL_LOCKS=0 and core.fsmonitor=false, so git
takes no optional lock, writes no index and starts no fsmonitor hook. A clean
filter the repository configures (git-lfs, for example) can still run during
status; git has no switch that turns every filter off."""

import os
import re
import subprocess
from typing import Callable, Dict, List, Sequence, Tuple

from .snapshot import SHA_RE

Runner = Callable[[Sequence[str], Dict[str, str]], Tuple[int, bytes, bytes]]
IsDir = Callable[[str], bool]
ZERO_RE = re.compile(r"(?:0{40}|0{64})\Z")


class CollectError(Exception):
    """git could not be run or gave output this tool does not accept."""


def run_git(argv: Sequence[str], env: Dict[str, str]) -> Tuple[int, bytes, bytes]:
    """Run one git command with no stdin and return (exit code, stdout, stderr)."""
    try:
        proc = subprocess.run(list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, check=False)
    except OSError as err:
        raise CollectError("cannot run git: " + (err.strerror or type(err).__name__)) from None
    return proc.returncode, proc.stdout, proc.stderr


def git_env() -> Dict[str, str]:
    """The caller's environment without any GIT_ variable (GIT_DIR and the
    like would point git at another repository), plus the read-only settings."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_NO_LAZY_FETCH"] = "1"
    return env


def _text(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def _record(fields: List[str]) -> Dict[str, object]:
    """Check one record against git's field order: worktree, then bare or
    HEAD plus branch or detached, then optional locked, then optional prunable."""
    shown = "|".join(fields)
    if not fields[0].startswith("worktree ") or fields[0] == "worktree ":
        raise CollectError("unexpected worktree list record: " + shown)
    record: Dict[str, object] = {"path": fields[0][9:], "head": None, "branch": None, "bare": False,
                                 "detached": False, "locked": False, "prunable": False, "status": None}
    rest = fields[1:]
    if rest[:1] == ["bare"]:
        record["bare"] = True
        rest = rest[1:]
    elif len(rest) >= 2 and rest[0].startswith("HEAD ") and (SHA_RE.match(rest[0][5:]) or ZERO_RE.match(rest[0][5:])):
        record["head"] = None if ZERO_RE.match(rest[0][5:]) else rest[0][5:]
        if rest[1] == "detached":
            record["detached"] = True
        elif rest[1].startswith("branch ") and rest[1] != "branch ":
            record["branch"] = rest[1][7:]
        else:
            raise CollectError("unexpected worktree list record: " + shown)
        rest = rest[2:]
    else:
        raise CollectError("unexpected worktree list record: " + shown)
    for word in ("locked", "prunable"):
        if rest and (rest[0] == word or rest[0].startswith(word + " ")):
            record[word] = True
            rest = rest[1:]
    if rest:
        raise CollectError("unexpected worktree list record: " + shown)
    return record


def parse_worktree_list(data: bytes) -> List[Dict[str, object]]:
    """Parse `git worktree list --porcelain -z`: NUL-ended fields, and an
    empty field after each record. Anything out of order is an error."""
    fields = _text(data).split("\0")
    if len(fields) < 3 or fields[-2:] != ["", ""]:
        raise CollectError("git worktree list output does not end with an empty record end")
    records: List[Dict[str, object]] = []
    current: List[str] = []
    for field in fields[:-1]:
        if field:
            current.append(field)
        elif current:
            records.append(_record(current))
            current = []
        else:
            raise CollectError("unexpected empty worktree list record")
    return records


def parse_refs(data: bytes) -> Dict[str, str]:
    """Parse `git for-each-ref --format=%(objectname) %(refname) %(symref)`
    lines. A symbolic ref only names another branch, so it is left out."""
    refs: Dict[str, str] = {}
    for line in _text(data).split("\n")[:-1]:
        parts = line.split(" ")
        if len(parts) != 3 or not SHA_RE.match(parts[0]) or not parts[1]:
            raise CollectError("unexpected for-each-ref line: " + line)
        if not parts[2]:
            refs[parts[1]] = parts[0]
    return refs


def parse_rev_list(data: bytes) -> Dict[str, List[str]]:
    """Parse `git rev-list --parents` lines: a commit, then its parents."""
    graph: Dict[str, List[str]] = {}
    for line in _text(data).split("\n")[:-1]:
        shas = line.split(" ")
        if not all(SHA_RE.match(sha) for sha in shas):
            raise CollectError("unexpected rev-list line: " + line)
        graph[shas[0]] = shas[1:]
    return graph


def parse_status(data: bytes) -> List[str]:
    """Split `git status --porcelain -z --no-renames` into 'XY path' entries."""
    entries = _text(data).split("\0")
    if entries[-1] == "":
        entries.pop()
    return entries


def collect(repo: str, run: Runner = run_git, is_dir: IsDir = os.path.isdir) -> Dict[str, object]:
    """Return a version 1 snapshot object for the repository at `repo`."""
    env = git_env()

    def git(where: str, *args: str) -> bytes:
        code, out, err = run(["git", "-c", "core.fsmonitor=false", "-C", where, *args], env)
        if code != 0:
            lines = [line.strip() for line in _text(err).splitlines() if line.strip()]
            raise CollectError("git %s failed: %s" % (args[0], lines[0] if lines else "exit code %d" % code))
        return out

    worktrees = parse_worktree_list(git(repo, "worktree", "list", "--porcelain", "-z"))
    branches = parse_refs(git(repo, "for-each-ref", "--format=%(objectname) %(refname) %(symref)", "refs/heads"))
    detached = sorted({str(tree["head"]) for tree in worktrees if tree["detached"] and tree["head"] is not None})
    unpushed = parse_rev_list(git(repo, "rev-list", "--parents", "--branches", *detached, "--not", "--remotes"))
    for tree in worktrees:
        path = str(tree["path"])
        if tree["bare"] or tree["prunable"] or not is_dir(path):
            continue
        tree["status"] = parse_status(
            git(path, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=normal", "--ignore-submodules=none")
        )
    return {"version": 1, "worktrees": worktrees, "branches": branches, "unpushed": unpushed}
