"""Find stranded commits and uncommitted changes in a validated snapshot.

A commit is unpushed when it is a key of the snapshot's unpushed graph; any
other commit is reachable from a remote-tracking ref. A tip's stranded commits
are its unpushed ancestors (itself included) that no other local branch reaches."""

from collections import Counter
from dataclasses import dataclass
from typing import Dict, FrozenSet, Optional, Set, Tuple

from .snapshot import Snapshot, Worktree


@dataclass(frozen=True)
class Changes:
    staged: int
    unstaged: int
    untracked: int


@dataclass(frozen=True)
class WorktreeResult:
    worktree: Worktree
    stranded: Tuple[str, ...]
    status: str  # "clean", "dirty", "unknown" or "bare"
    changes: Optional[Changes]
    orphan_head: bool
    flagged: bool


@dataclass(frozen=True)
class BranchResult:
    ref: str
    head: str
    stranded: Tuple[str, ...]
    flagged: bool


@dataclass(frozen=True)
class Report:
    worktrees: Tuple[WorktreeResult, ...]
    branches: Tuple[BranchResult, ...]
    flagged: int


class _Graph:
    """Unpushed ancestors per tip, walked with a stack (no recursion)."""

    def __init__(self, unpushed: Dict[str, Tuple[str, ...]]) -> None:
        self.unpushed = unpushed
        self.cache: Dict[str, FrozenSet[str]] = {}

    def ancestors(self, tip: str) -> FrozenSet[str]:
        if tip not in self.cache:
            seen: Set[str] = set()
            stack = [tip]
            while stack:
                sha = stack.pop()
                if sha in seen or sha not in self.unpushed:
                    continue
                seen.add(sha)
                stack.extend(self.unpushed[sha])
            self.cache[tip] = frozenset(seen)
        return self.cache[tip]


def count_changes(lines: Tuple[str, ...]) -> Changes:
    staged = unstaged = untracked = 0
    for line in lines:
        if line[:2] == "??":
            untracked += 1
            continue
        if line[0] != " ":
            staged += 1
        if line[1] != " ":
            unstaged += 1
    return Changes(staged, unstaged, untracked)


def analyze(snapshot: Snapshot) -> Report:
    graph = _Graph(snapshot.unpushed)
    cover: Counter = Counter()
    for tip in snapshot.branches.values():
        cover.update(graph.ancestors(tip))

    def stranded(tip: Optional[str], own_ref: Optional[str]) -> Tuple[str, ...]:
        if tip is None:
            return ()
        own = graph.ancestors(snapshot.branches[own_ref]) if own_ref in snapshot.branches else frozenset()
        return tuple(sorted(sha for sha in graph.ancestors(tip) if cover[sha] - (sha in own) == 0))

    worktrees = []
    checked_out = set()
    for tree in snapshot.worktrees:
        if tree.branch is not None:
            checked_out.add(tree.branch)
        commits = stranded(tree.head, tree.branch)
        changes = None
        if tree.bare:
            status = "bare"
        elif tree.status is None:
            status = "unknown"
        else:
            changes = count_changes(tree.status)
            status = "dirty" if tree.status else "clean"
        flagged = bool(commits) or status in ("dirty", "unknown")
        worktrees.append(WorktreeResult(tree, commits, status, changes, tree.detached and bool(commits), flagged))
    branches = []
    for ref in sorted(snapshot.branches):
        if ref not in checked_out:
            commits = stranded(snapshot.branches[ref], ref)
            branches.append(BranchResult(ref, snapshot.branches[ref], commits, bool(commits)))
    flagged = sum(item.flagged for item in worktrees) + sum(item.flagged for item in branches)
    return Report(tuple(worktrees), tuple(branches), flagged)
