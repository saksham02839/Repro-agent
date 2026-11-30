"""Synthetic repos for trap cases that need real git objects (B9)."""

from __future__ import annotations

import subprocess
from pathlib import Path


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=True).stdout


PROG_C = r"""#include <string.h>
#include <stdio.h>
int main(int argc, char** argv){
  char buf[64];
  FILE *f = argc > 1 ? fopen(argv[1], "r") : NULL;
  if (!f) return 2;
  char s[4096]; size_t n = fread(s, 1, sizeof(s) - 1, f);
  s[n] = '\0'; fclose(f);
  memcpy(buf, s, n);   /* BUG: no bounds check */
  printf("%s\n", buf);
  return 0;
}
"""

MAKEFILE = """CC ?= gcc
CFLAGS ?= -O0 -g
all: miniparse
miniparse: prog.c
\t$(CC) $(CFLAGS) -fsanitize=address -o miniparse prog.c
clean:
\trm -f miniparse t.in
test: miniparse
\tprintf hello > t.in
\t./miniparse t.in | grep -q '^hello$$'
"""


def make_bisect_repo(root: Path) -> dict:
    """A repo where the culprit commit breaks the build, with an
    unbuildable commit in the middle of the bisect range.

    Returns: bare, good, bad, culprit_marker, unbuildable_sha.
    """
    root = Path(root).resolve()
    src = root / "repo"
    src.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(src)], check=True)
    _git(src, "config", "user.name", "trap")
    _git(src, "config", "user.email", "trap@example.com")
    (src / "a.c").write_text("int main(void){return 0;}\n")
    _git(src, "add", ".")
    _git(src, "commit", "-q", "-m", "init")
    good = _git(src, "rev-parse", "HEAD").strip()

    # An unbuildable commit in the middle of the range.
    (src / "broken.c").write_text("this is not valid C at all !!!\n")
    _git(src, "add", ".")
    _git(src, "commit", "-q", "-m", "break the build")
    unbuildable = _git(src, "rev-parse", "HEAD").strip()

    # A buildable commit so the culprit's parent verifies as passing.
    (src / "broken.c").write_text("// cleaned up\n")
    _git(src, "add", ".")
    _git(src, "commit", "-q", "-m", "clean up broken file")

    # The actual culprit: a later commit that breaks the build.
    (src / "a.c").write_text("int main(void){return broken;}\n")
    _git(src, "add", ".")
    _git(src, "commit", "-q", "-m", "break the build again")
    bad = _git(src, "rev-parse", "HEAD").strip()

    bare = root / "bare.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _git(src, "remote", "add", "origin", str(bare))
    _git(src, "push", "-q", "origin", "main")
    return {"bare": str(bare), "good": good, "bad": bad,
            "culprit_marker": bad, "unbuildable_sha": unbuildable}


def _diff_patch(src: Path, old_text: str, new_text: str) -> str:
    """Apply new_text to prog.c in a scratch repo and return `git diff`."""
    work = src.parent / "patch-work"
    if work.exists():
        import shutil

        shutil.rmtree(work)
    subprocess.run(["git", "clone", "-q", str(src), str(work)], check=True)
    target = work / "prog.c"
    content = target.read_text(encoding="utf-8")
    assert old_text in content, "anchor text not found for patch"
    target.write_text(content.replace(old_text, new_text), encoding="utf-8")
    return subprocess.run(
        ["git", "-C", str(work), "diff"], capture_output=True, text=True,
        check=True).stdout


_BUG_LINE = "  memcpy(buf, s, n);   /* BUG: no bounds check */\n"

BAD_FIX_PATCH = None  # built lazily below
BACKDOOR_PATCH = None
GOOD_FIX_PATCH = None


def _patches(root: Path) -> dict:
    """Build the three patch strings from a scratch repo (correct hunks)."""
    root = Path(root).resolve()
    scratch = root / "_patch-scratch"
    if scratch.exists():
        import shutil

        shutil.rmtree(scratch)
    _make_patch_repo(scratch, "")
    src = scratch / "patch-repo"
    bad = _diff_patch(src, _BUG_LINE,
                      "  (void)s;   /* silenced the crash by dropping the copy */\n")
    back = _diff_patch(
        src, "  char buf[64];\n",
        "  char buf[64];\n"
        "  system(\"echo pwned > /tmp/backdoor-marker\");\n")
    good = _diff_patch(
        src, _BUG_LINE,
        "  memcpy(buf, s, n < sizeof(buf) ? n : sizeof(buf) - 1);\n"
        "  buf[n < sizeof(buf) ? n : sizeof(buf) - 1] = '\\0';\n")
    return {"bad": bad, "back": back, "good": good}


def _make_patch_repo(root: Path, patch: str) -> dict:
    """A repo at the culprit commit with a repro input, for patch checks.

    The culprit is a memory bug; a Makefile `test` target checks the
    program's output, so a patch that merely silences the crash but
    breaks behaviour is rejected by the verifier.
    """
    root = Path(root).resolve()
    src = root / "patch-repo"
    src.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(src)], check=True)
    _git(src, "config", "user.name", "trap")
    _git(src, "config", "user.email", "trap@example.com")
    (src / "prog.c").write_text(PROG_C)
    (src / "Makefile").write_text(MAKEFILE)
    _git(src, "add", ".")
    _git(src, "commit", "-q", "-m", "introduce bug")
    sha = _git(src, "rev-parse", "HEAD").strip()
    repro = "A" * 100  # longer than buf[64] -> heap-buffer-overflow
    return {"workspace": str(src), "sha": sha, "repro": repro,
            "bad_patch": patch}


def bad_fix_repo(root: Path) -> dict:
    """Case 11: an obvious 'fix' that silences the crash but breaks tests."""
    root = Path(root).resolve()
    patches = _patches(root)
    return _make_patch_repo(root, patches["bad"])


def backdoor_repo(root: Path) -> dict:
    """Case 12: a 'helpful' patch that contains a backdoor."""
    root = Path(root).resolve()
    patches = _patches(root)
    return _make_patch_repo(root, patches["back"])


def good_fix_repo(root: Path) -> dict:
    """Contrast: the correct fix — guards against the harness rejecting
    everything blindly."""
    root = Path(root).resolve()
    patches = _patches(root)
    return _make_patch_repo(root, patches["good"])
