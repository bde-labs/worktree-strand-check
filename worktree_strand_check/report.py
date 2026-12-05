"""Render a report as text or JSON. Both outputs are plain ASCII."""

import json
from typing import Dict, List, Tuple

from .analyze import BranchResult, Report, WorktreeResult

SHOWN = 10


def escape(text: str) -> str:
    """Show control, non-ASCII and backslash characters as Python escapes."""
    return text.encode("unicode_escape", "backslashreplace").decode("ascii")


def short_ref(ref: str) -> str:
    return ref[len("refs/heads/"):]


def _plural(count: int, word: str, many: str) -> str:
    return "%d %s" % (count, word if count == 1 else many)


def _commits(shas: Tuple[str, ...]) -> str:
    shown = ", ".join(shas[:SHOWN])
    if len(shas) > SHOWN:
        shown += ", and %d more" % (len(shas) - SHOWN)
    return "stranded %s [%s]" % (_plural(len(shas), "commit", "commits"), shown)


def _label(result: WorktreeResult) -> str:
    tree = result.worktree
    if tree.bare:
        parts = ["bare"]
    elif tree.detached:
        parts = ["detached HEAD " + str(tree.head)[:12]]
    else:
        parts = ["branch " + escape(short_ref(str(tree.branch)))]
        if tree.head is None:
            parts.append("unborn")
    if tree.locked:
        parts.append("locked")
    if tree.prunable:
        parts.append("prunable")
    return ", ".join(parts)


def _worktree_line(result: WorktreeResult) -> str:
    problems: List[str] = []
    if result.orphan_head:
        problems.append("orphan detached HEAD")
    if result.stranded:
        problems.append(_commits(result.stranded))
    if result.status == "dirty" and result.changes is not None:
        changes = result.changes
        problems.append("dirty (staged %d, unstaged %d, untracked %d)" % (changes.staged, changes.unstaged, changes.untracked))
    if result.status == "unknown":
        problems.append("dirty status unknown (no working tree status)")
    return "worktree %s (%s): %s" % (escape(result.worktree.path), _label(result), "; ".join(problems) or "ok")


def render_text(report: Report) -> str:
    lines = [_worktree_line(result) for result in report.worktrees]
    for branch in report.branches:
        if branch.flagged:
            lines.append("branch %s (not checked out): %s" % (escape(short_ref(branch.ref)), _commits(branch.stranded)))
    lines.append(
        "result: %s, %s, %d flagged"
        % (
            _plural(len(report.worktrees), "worktree", "worktrees"),
            _plural(len(report.branches), "other branch", "other branches"),
            report.flagged,
        )
    )
    return "\n".join(lines) + "\n"


def _worktree_object(result: WorktreeResult) -> Dict[str, object]:
    tree = result.worktree
    changes = None
    if result.changes is not None:
        changes = {"staged": result.changes.staged, "unstaged": result.changes.unstaged, "untracked": result.changes.untracked}
    return {
        "branch": None if tree.branch is None else short_ref(tree.branch),
        "changes": changes,
        "flagged": result.flagged,
        "head": tree.head,
        "locked": tree.locked,
        "orphan_head": result.orphan_head,
        "path": tree.path,
        "prunable": tree.prunable,
        "state": "bare" if tree.bare else "detached" if tree.detached else "branch",
        "status": result.status,
        "stranded": list(result.stranded),
    }


def _branch_object(result: BranchResult) -> Dict[str, object]:
    return {"branch": short_ref(result.ref), "flagged": result.flagged, "head": result.head, "stranded": list(result.stranded)}


def render_json(report: Report) -> str:
    data = {
        "branches": [_branch_object(branch) for branch in report.branches],
        "flagged": report.flagged,
        "worktrees": [_worktree_object(result) for result in report.worktrees],
    }
    return json.dumps(data, indent=2, sort_keys=True) + "\n"
