# worktree-strand-check

[![Checks](https://github.com/bde-labs/worktree-strand-check/actions/workflows/checks.yml/badge.svg)](https://github.com/bde-labs/worktree-strand-check/actions/workflows/checks.yml) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue) ![Zero Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen) ![MIT License](https://img.shields.io/badge/license-MIT-green)

A read-only pre-flight check for a local git repository. Run it before you delete a worktree, reset a branch or resume an agent session. It lists every worktree and flags work that would be lost:

- **stranded commits**: commits on a worktree's HEAD or on a local branch that no remote-tracking ref (`refs/remotes/...`) and no other local branch reaches;
- **orphan detached HEAD**: a detached worktree whose HEAD commit no branch and no remote-tracking ref reaches;
- **dirty worktree**: staged, unstaged or untracked changes, or a worktree whose status cannot be read (its directory is missing or git marks it prunable).

Python 3.9 or later, standard library only. It never writes a file, never uses the network and never changes the repository.

## Run

```
python3 -B -m worktree_strand_check --repo PATH [--json]
python3 -B -m worktree_strand_check --snapshot FILE [--json]
```

`--repo` reads a live repository with git 2.36 or later. It runs only these git commands, each as `git -c core.fsmonitor=false -C <dir> ...`:

```
git worktree list --porcelain -z
git for-each-ref --format=%(objectname) %(refname) %(symref) refs/heads
git rev-list --parents --branches <detached HEADs> --not --remotes
git status --porcelain -z --no-renames --untracked-files=normal --ignore-submodules=none   (once per worktree)
```

Every `GIT_` variable is removed from the environment (so an inherited `GIT_DIR` cannot point git at another repository), and `GIT_OPTIONAL_LOCKS=0` and `GIT_NO_LAZY_FETCH=1` are set: git takes no optional lock, does not refresh the index, starts no fsmonitor hook and (git 2.45 or later) fetches no missing objects in a partial clone. One limit: a clean filter the repository configures (git-lfs, for example) can still run during `status` for a file whose timestamp changed, and git has no switch that turns every filter off.

It never runs `fetch`, so "remote-tracking" means the refs as they are on disk now. `status` is skipped for a bare worktree, a prunable worktree and a worktree whose directory does not exist. A symbolic ref under `refs/heads` is not counted as a branch. The worktree list is read with `-z` and must follow git's field order exactly, so a path that contains a newline cannot fake a field.

`--snapshot` reads the same data from a JSON file (format below), so the tool can be tested without a repository.

## Output

One line per worktree, then one line per local branch that is not checked out and has stranded commits, then a `result:` line:

```
worktree /work/shop-login (branch feature/login): stranded 2 commits [<sha>, <sha>]; dirty (staged 2, unstaged 2, untracked 1)
worktree /work/shop-spike (detached HEAD 9464a02b5438): orphan detached HEAD; stranded 1 commit [<sha>]
worktree /work/shop-old (branch hotfix/old, prunable): dirty status unknown (no working tree status)
worktree /mnt/usb/shop-lab (branch lab, locked): ok
branch topic/search (not checked out): stranded 3 commits [<sha>, <sha>, <sha>]
result: 6 worktrees, 3 other branches, 4 flagged
```

Commit ids are sorted; the text shows the first 10 and says how many more. Paths and branch names are printed with Python escapes for control, non-ASCII and backslash characters, so the output is plain ASCII. `--json` prints one object with sorted keys: `worktrees` (each `path`, `state` (`branch`, `detached`, `bare`), `branch`, `head`, `locked`, `prunable`, `status` (`clean`, `dirty`, `unknown`, `bare`), `changes` (`staged`, `unstaged`, `untracked`, or null), `stranded` (every id), `orphan_head`, `flagged`), `branches` (every local branch that is not checked out: `branch`, `head`, `stranded`, `flagged`) and `flagged` (the count).

Exit codes: 0 when nothing is flagged, 1 when anything is, 2 for a usage problem, a snapshot that cannot be read or is not valid, a git command that fails, or git output this tool does not expect. Exit 2 prints one `error:` line and the usage line on stderr and nothing on stdout.

## Rules

- A commit is stranded for a worktree or branch when its HEAD or tip reaches it, no remote-tracking ref reaches it, and no other local branch reaches it. Two branches on the same unpushed commit therefore do not flag each other: deleting one loses nothing.
- Tags, stashes and reflogs do not count as keeping a commit.
- A status entry counts as staged when its first code is not a space, as unstaged when its second code is not a space, and as untracked when it is `??`. One entry can be both staged and unstaged.
- An unborn branch (no commit yet) has no stranded commits.

## Snapshot format (version 1)

Every key is required and no other key is allowed:

```json
{
  "version": 1,
  "worktrees": [
    {"path": "/work/shop", "head": "<sha>", "branch": "refs/heads/main", "bare": false,
     "detached": false, "locked": false, "prunable": false, "status": [" M src/app.py", "?? notes.txt"]}
  ],
  "branches": {"refs/heads/main": "<sha>"},
  "unpushed": {"<sha>": ["<parent sha>"]}
}
```

- A commit id is 40 or 64 lowercase hex characters.
- `unpushed` maps each commit that no remote-tracking ref reaches to its parents (the output of `git rev-list --parents ... --not --remotes`). Any commit that is not a key of `unpushed` counts as reached by a remote-tracking ref.
- A bare worktree has `head`, `branch` and `status` null and `detached` false. A detached worktree has a `head` and a null `branch`. Any other worktree has a `refs/heads/` branch; its `head` is null when the branch is unborn.
- `status` is null when it could not be read, or a list of `XY path` entries where `XY` is `??` or two characters from ` MTADRCU` that are not both spaces.

## Samples and check

`samples/clean.json` (exit 0) and `samples/stranded.json` (exit 1) are made-up snapshots. `bash check` runs the unit tests and the samples offline. The tests replace git with a fake, so `check` needs no git and writes no file.

## Quickstart

Run directly with `uvx` or install with `pipx` / `pip` (Python 3.9+, zero dependencies):

```sh
# Run without installing inside any local git repository
uvx --from git+https://github.com/bde-labs/worktree-strand-check worktree-strand-check --repo .

# Or install as a CLI command
pipx install git+https://github.com/bde-labs/worktree-strand-check
worktree-strand-check --repo .

# Or clone the repository and run on a bundled snapshot
git clone https://github.com/bde-labs/worktree-strand-check.git && cd worktree-strand-check
python3 -B -m worktree_strand_check --snapshot samples/stranded.json
```

## Contributing

Bug reports, sanitized edge-case fixtures, and rule ideas are welcome. Open an [issue](https://github.com/bde-labs/worktree-strand-check/issues) or start a [discussion](https://github.com/bde-labs/worktree-strand-check/discussions). Run `bash check` from the repository root to verify all tests offline.
