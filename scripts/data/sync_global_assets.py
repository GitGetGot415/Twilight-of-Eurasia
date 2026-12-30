"""Pull and import Global-Assets from a sibling checkout."""

import argparse
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from data.assets import GLOBAL_ASSET_FOLDERS, GLOBAL_ASSETS_DIR


REVISION_FILE = ROOT / f"{GLOBAL_ASSETS_DIR}.commit"


def git(repository, *arguments, input_data=None, show_output=False):
    return subprocess.run(
        ["git", "-C", str(repository), *arguments], input=input_data,
        stdout=None if show_output else subprocess.PIPE, check=True,
    ).stdout


def resolve_commit(repository, revision):
    return git(repository, "rev-parse", "--verify", "--end-of-options",
               f"{revision}^{{commit}}").decode("ascii").strip()


def asset_patch(repository, previous, current, diff_filter):
    """Return the asset changes that match a Git diff filter: D for deletions, d for all other changes."""
    return git(repository, "diff", "--binary", "--no-ext-diff", "--no-textconv", "--no-renames",
               f"--diff-filter={diff_filter}", "--src-prefix=a/", "--dst-prefix=b/",
               previous, current, "--", *GLOBAL_ASSET_FOLDERS)


def apply_patch(patch, *options):
    if patch:
        git(ROOT, "apply", f"--directory={GLOBAL_ASSETS_DIR}", "--whitespace=nowarn", *options, "-", input_data=patch)


def sync(repository, revision):
    current = resolve_commit(repository, revision)
    if REVISION_FILE.is_file():
        previous = resolve_commit(repository, REVISION_FILE.read_text(encoding="ascii").strip())
    else:
        previous = git(repository, "hash-object", "-t", "tree", "--stdin", input_data=b"").decode("ascii").strip()
    if current == previous:
        print(f"Already at Global-Assets commit {current}.")
        return

    # Windows and macOS treat names that differ only in capitalization as one file,
    # so remove the old names before adding the new ones.
    removed = asset_patch(repository, previous, current, "D")
    added = asset_patch(repository, previous, current, "d")
    apply_patch(removed)
    try:
        apply_patch(added)
    except subprocess.CalledProcessError:
        apply_patch(removed, "--reverse")
        raise
    REVISION_FILE.write_text(f"{current}\n", encoding="ascii", newline="\n")
    print(f"Imported Global-Assets commit {current}.")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Source: https://github.com/GitGetGot415/Global-Assets",
    )
    parser.add_argument("revision", nargs="?", help="Import this local commit, tag, or branch without pulling.")
    parser.add_argument("--repo", type=Path, default=ROOT.parent / "Global-Assets",
                        help="Path to the local Global-Assets checkout.")
    args = parser.parse_args()
    try:
        repository = args.repo.resolve()
        checkout_root = Path(git(repository, "rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve()
        if checkout_root != repository or repository == ROOT:
            parser.exit(1, "Use --repo to select the root of the separate Global-Assets checkout.\n")
        if args.revision is None:
            git(repository, "pull", "--ff-only", show_output=True)
        sync(repository, args.revision or "HEAD")
    except OSError as error:
        parser.exit(1, f"{error}\n")
    except subprocess.CalledProcessError as error:
        parser.exit(error.returncode, "Git could not import Global-Assets. Check the Git error above.\n")


if __name__ == "__main__":
    main()
