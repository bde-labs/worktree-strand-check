"""Command line: exit 0 when nothing is stranded, 1 when something is, 2 on a usage or input error."""

import os
import sys
from dataclasses import dataclass
from typing import Callable, List, Optional, TextIO

from .analyze import analyze
from .collect import CollectError, IsDir, Runner, collect, run_git
from .report import escape, render_json, render_text
from .snapshot import SnapshotError, from_raw, parse_snapshot

PROG = "worktree-strand-check"
USAGE = "usage: python3 -B -m worktree_strand_check (--snapshot FILE | --repo PATH) [--json]"
Reader = Callable[[str], bytes]


class UsageError(Exception):
    """The command line is not valid."""


@dataclass
class Options:
    snapshot: Optional[str]
    repo: Optional[str]
    as_json: bool


def read_file(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def parse_args(argv: List[str]) -> Optional[Options]:
    """Return the options, or None when help was asked for."""
    values = {"--snapshot": None, "--repo": None}
    as_json = False
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in ("-h", "--help"):
            return None
        if arg == "--json":
            if as_json:
                raise UsageError("--json given twice")
            as_json = True
        elif arg in values:
            if index + 1 >= len(argv):
                raise UsageError(arg + " needs a value")
            if values[arg] is not None:
                raise UsageError(arg + " given twice")
            index += 1
            if argv[index] == "":
                raise UsageError(arg + " needs a non-empty value")
            values[arg] = argv[index]
        else:
            raise UsageError("unknown argument " + arg)
        index += 1
    if values["--snapshot"] is None and values["--repo"] is None:
        raise UsageError("give --snapshot FILE or --repo PATH")
    if values["--snapshot"] is not None and values["--repo"] is not None:
        raise UsageError("give only one of --snapshot and --repo")
    return Options(values["--snapshot"], values["--repo"], as_json)


def main(
    argv: Optional[List[str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    reader: Reader = read_file,
    run: Runner = run_git,
    is_dir: IsDir = os.path.isdir,
) -> int:
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    try:
        options = parse_args(sys.argv[1:] if argv is None else list(argv))
        if options is None:
            out.write(USAGE + "\n")
            return 0
        if options.snapshot is not None:
            try:
                data = reader(options.snapshot)
            except OSError as error:
                raise SnapshotError("cannot read %s: %s" % (options.snapshot, error.strerror or type(error).__name__)) from None
            snapshot = parse_snapshot(data)
        else:
            snapshot = from_raw(collect(str(options.repo), run, is_dir))
    except (UsageError, SnapshotError, CollectError) as error:
        err.write("%s: error: %s\n%s\n" % (PROG, escape(str(error)), USAGE))
        return 2
    report = analyze(snapshot)
    out.write(render_json(report) if options.as_json else render_text(report))
    return 1 if report.flagged else 0
