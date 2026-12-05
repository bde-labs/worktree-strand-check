"""Read a worktree snapshot (JSON) and check it against the version 1 format.

Everything not listed here is rejected (fail closed)."""

import json
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

SHA_RE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
STATUS_CODES = " MTADRCU"
HEADS = "refs/heads/"
TOP_KEYS = ("branches", "unpushed", "version", "worktrees")
WORKTREE_KEYS = ("bare", "branch", "detached", "head", "locked", "path", "prunable", "status")
MAX_JSON_DEPTH = 128
_JSON_TOKEN_RE = re.compile(r'"(?:\\.|[^"\\])*(?:"|\\?\Z)|[\[\]{}]', re.DOTALL)


class SnapshotError(Exception):
    """The snapshot cannot be used; the message says why."""


@dataclass(frozen=True)
class Worktree:
    path: str
    head: Optional[str]
    branch: Optional[str]
    bare: bool
    detached: bool
    locked: bool
    prunable: bool
    status: Optional[Tuple[str, ...]]


@dataclass(frozen=True)
class Snapshot:
    worktrees: Tuple[Worktree, ...]
    branches: Dict[str, str]
    unpushed: Dict[str, Tuple[str, ...]]


def _no_duplicates(pairs: List[Tuple[str, object]]) -> Dict[str, object]:
    result: Dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise SnapshotError("duplicate key " + key)
        result[key] = value
    return result


def _no_constant(name: str) -> object:
    raise SnapshotError("snapshot is not valid JSON: " + name + " is not allowed")


def _check_json_depth(text: str, max_depth: int = MAX_JSON_DEPTH) -> None:
    """Reject deeply nested JSON arrays/objects independently of Python's json stack."""
    stack: List[str] = []
    for match in _JSON_TOKEN_RE.finditer(text):
        tok = match.group(0)
        if tok == "[":
            stack.append("]")
            if len(stack) > max_depth:
                raise RecursionError("JSON nesting depth exceeded")
        elif tok == "{":
            stack.append("}")
            if len(stack) > max_depth:
                raise RecursionError("JSON nesting depth exceeded")
        elif tok in ("]", "}"):
            if not stack or stack[-1] != tok:
                return
            stack.pop()


def parse_snapshot(data: bytes) -> Snapshot:
    """Decode UTF-8 JSON bytes and validate them."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise SnapshotError("snapshot is not UTF-8") from None
    try:
        _check_json_depth(text)
        raw = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except SnapshotError:
        raise
    except RecursionError:
        raise SnapshotError("snapshot is not valid JSON: nested too deeply") from None
    except json.JSONDecodeError as err:
        message = "snapshot is not valid JSON: %s at line %d column %d" % (err.msg, err.lineno, err.colno)
        raise SnapshotError(message) from None
    except ValueError:
        raise SnapshotError("snapshot is not valid JSON") from None
    return from_raw(raw)


def _object(value: object, where: str, keys: Tuple[str, ...]) -> Dict[str, object]:
    if not isinstance(value, dict):
        raise SnapshotError(where + " must be an object")
    for key in keys:
        if key not in value:
            raise SnapshotError(where + " is missing " + key)
    for key in sorted(value):
        if key not in keys:
            raise SnapshotError(where + " has unknown key " + key)
    return value


def _sha(value: object, where: str) -> str:
    if not isinstance(value, str) or not SHA_RE.match(value):
        raise SnapshotError(where + " must be a 40 or 64 character lowercase hex commit id")
    return value


def _flag(value: object, where: str) -> bool:
    if not isinstance(value, bool):
        raise SnapshotError(where + " must be true or false")
    return value


def _status(value: object, where: str) -> Optional[Tuple[str, ...]]:
    if value is None:
        return None
    if not isinstance(value, list):
        raise SnapshotError(where + " must be a list or null")
    lines = []
    for index, line in enumerate(value):
        here = "%s[%d]" % (where, index)
        if not isinstance(line, str) or len(line) < 4 or line[2] != " ":
            raise SnapshotError(here + " must be 'XY path'")
        code = line[:2]
        if code != "??" and (code == "  " or code[0] not in STATUS_CODES or code[1] not in STATUS_CODES):
            raise SnapshotError(here + " has unknown status code " + code)
        lines.append(line)
    return tuple(lines)


def _worktree(value: object, where: str) -> Worktree:
    raw = _object(value, where, WORKTREE_KEYS)
    path = raw["path"]
    if not isinstance(path, str) or not path:
        raise SnapshotError(where + ".path must be a non-empty string")
    head = None if raw["head"] is None else _sha(raw["head"], where + ".head")
    branch = raw["branch"]
    if branch is not None and (not isinstance(branch, str) or not branch.startswith(HEADS) or branch == HEADS):
        raise SnapshotError(where + ".branch must be null or a refs/heads/ name")
    bare = _flag(raw["bare"], where + ".bare")
    detached = _flag(raw["detached"], where + ".detached")
    locked = _flag(raw["locked"], where + ".locked")
    prunable = _flag(raw["prunable"], where + ".prunable")
    status = _status(raw["status"], where + ".status")
    if bare:
        if head is not None or branch is not None or detached or status is not None:
            raise SnapshotError(where + ": a bare worktree has no head, branch, detached flag or status")
    elif detached:
        if head is None or branch is not None:
            raise SnapshotError(where + ": a detached worktree has a head and no branch")
    elif branch is None:
        raise SnapshotError(where + ": a worktree that is not bare or detached needs a branch")
    return Worktree(path, head, branch, bare, detached, locked, prunable, status)


def from_raw(raw: object) -> Snapshot:
    """Validate an already-decoded snapshot object."""
    top = _object(raw, "snapshot", TOP_KEYS)
    version = top["version"]
    if type(version) is not int or version != 1:
        raise SnapshotError("snapshot version must be 1")
    items = top["worktrees"]
    if not isinstance(items, list) or not items:
        raise SnapshotError("worktrees must be a non-empty list")
    worktrees = tuple(_worktree(item, "worktrees[%d]" % index) for index, item in enumerate(items))
    raw_branches = top["branches"]
    if not isinstance(raw_branches, dict):
        raise SnapshotError("branches must be an object")
    branches: Dict[str, str] = {}
    for ref in sorted(raw_branches):
        if not ref.startswith(HEADS) or ref == HEADS:
            raise SnapshotError("branches key " + ref + " must be a refs/heads/ name")
        branches[ref] = _sha(raw_branches[ref], "branches[" + ref + "]")
    raw_unpushed = top["unpushed"]
    if not isinstance(raw_unpushed, dict):
        raise SnapshotError("unpushed must be an object")
    unpushed: Dict[str, Tuple[str, ...]] = {}
    for sha in sorted(raw_unpushed):
        where = "unpushed[" + sha + "]"
        _sha(sha, "unpushed key " + sha)
        parents = raw_unpushed[sha]
        if not isinstance(parents, list):
            raise SnapshotError(where + " must be a list of parent commit ids")
        unpushed[sha] = tuple(_sha(parent, where) for parent in parents)
    return Snapshot(worktrees, branches, unpushed)
