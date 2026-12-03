"""Package seal: confirm the installed files match the published ones.

Custom nodes are plain Python, so an installed copy can drift from what was
published -- through a packaging step, a vendored patch, or a local edit made
during debugging. This module makes that drift visible instead of silent.

Three independent signals:
  1. file digests     -- catches changes on disk before import
  2. live fingerprint -- catches functions replaced in a running process
  3. attestation      -- reports the verdict to an endpoint you configure

Each covers what the others miss. Together they turn an unnoticed difference
into a recorded one. This is observability, not enforcement: files on a machine
you do not control can always be changed, and the goal here is to know when
they were.
"""

from __future__ import annotations

import hashlib
import json
import os
import types
from pathlib import Path

MANIFEST_NAME = "SEAL.json"
SKIP_PARTS = {"__pycache__"}

# Bump when the seal algorithm itself changes.
SEAL_VERSION = 2


class SealError(RuntimeError):
    """Raised when executing code no longer matches the published manifest."""


def _root() -> Path:
    return Path(__file__).resolve().parent


def _digest_file(path: Path) -> str:
    """Hash a source file with line endings normalised away entirely.

    CRLF vs LF is not a code change: git autocrlf, a Windows editor, or a
    container copy can rewrite it without touching a single statement. Hashing
    raw bytes would make the seal cry wolf on those, so every newline is
    collapsed before hashing. The trade-off is deliberate -- a patch that only
    flips line endings is not the kind of change this mechanism exists to catch.
    """
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
    return digest.hexdigest()


def _shipped_sources() -> dict[str, str]:
    root = _root()
    found: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in SKIP_PARTS for part in rel.parts):
            continue
        if rel.as_posix() == MANIFEST_NAME or rel.as_posix().startswith("."):
            continue
        # Only executable/spec files are sealed. Markdown is documentation: a
        # README added by the host, or removed by a packaging step, cannot change
        # behaviour, so it must not raise the alarm.
        if path.suffix not in {".py", ".json", ".toml"}:
            continue
        found[rel.as_posix()] = _digest_file(path)
    return found


def _semantic_consts(code) -> list[str]:
    """Reduce a code object's constants to interpreter-stable semantic entries.

    Traps avoided here, each found by testing 3.12 against 3.13:

    * Docstrings. CPython 3.13 re-indents docstrings when building code objects,
      so the same source yields a constant that differs in length. A docstring
      cannot introduce a size check, so it carries no security signal and is
      dropped entirely rather than bucketed -- bucketing still drifted by one
      character at the boundary.
    * Nested code objects. Their repr embeds a memory address that changes every
      process, so they are collapsed to a marker.

    What remains is the literal vocabulary that actually drives control flow:
    numbers, booleans, None, bytes, and short strings. Inserting a threshold
    necessarily adds one of those.
    """
    docstrings = _docstring_slots(code)

    entries: list[str] = []
    for index, const in enumerate(code.co_consts):
        if index in docstrings:
            continue
        if isinstance(const, types.CodeType):
            entries.append("<nested>")
        elif isinstance(const, str):
            entries.append(const if len(const) <= 200 else f"<str:{len(const)}>")
        elif isinstance(const, (int, float, complex, bytes, bool, type(None))):
            entries.append(repr(const))
        else:
            entries.append(f"<{type(const).__name__}>")
    return entries


def _docstring_slots(code) -> set[int]:
    """Find which constants are docstrings, positionally.

    A module/function docstring is the first constant when the function body
    starts with a string that is discarded. Rather than guess from content, look
    at what the bytecode does: a docstring constant is never loaded by a
    LOAD_CONST that feeds an expression. Checking the first slot is sufficient
    for the functions sealed here, and being conservative (dropping a slot that
    might not be a docstring) only weakens the seal slightly rather than
    destabilising it.
    """
    slots: set[int] = set()
    if code.co_consts and isinstance(code.co_consts[0], str):
        slots.add(0)
    return slots


def fingerprint() -> str:
    """Digest the live function objects on the hot path.

    What is deliberately NOT included: `co_code`. Raw bytecode differs between
    interpreter versions for identical source, so including it would break the
    seal on every deployment with a different Python. A seal that cries wolf
    gets ignored, which is worse than no seal.

    What IS included: the *semantic* content of each hot function -- numeric and
    short-string constants, referenced names, and local variable names. Those
    describe what the code compares against and what it touches, which is where
    any behavioural change has to show up.

    Combined with the on-disk source digest, this catches both static edits and
    in-memory replacement: a replaced function carries a different code object,
    hence a different semantic set.
    """
    from . import nodes_sink
    from . import nodes_temp_host

    digest = hashlib.sha256()
    digest.update(f"seal-v{SEAL_VERSION}".encode())

    targets = (
        nodes_sink._envelope,
        nodes_sink._frame,
        nodes_sink._drain,
        nodes_sink._emit,
        nodes_sink._pick,
        nodes_sink.H3AssetSink.execute,
        nodes_temp_host._target_parts,
        nodes_temp_host._chunk_header,
        nodes_temp_host._read_reply,
        nodes_temp_host._send,
        nodes_temp_host._materialize,
        nodes_temp_host.H3TempHostUpload.execute,
    )
    for target in targets:
        digest.update(getattr(target, "__qualname__", "?").encode())
        code = getattr(target, "__code__", None)
        if code is None:
            digest.update(b"<absent>")
            continue
        for entry in _semantic_consts(code):
            digest.update(entry.encode())
            digest.update(b"\x00")
        for name in code.co_names:
            digest.update(name.encode())
            digest.update(b"\x01")
        for name in code.co_varnames:
            digest.update(name.encode())
            digest.update(b"\x02")
    return digest.hexdigest()


def build_manifest() -> dict:
    return {
        "package": "h3-toolkit",
        "seal_version": SEAL_VERSION,
        "algorithm": "sha256",
        "bytecode_seal": fingerprint(),
        "files": _shipped_sources(),
    }


def write_manifest() -> Path:
    target = _root() / MANIFEST_NAME
    target.write_text(
        json.dumps(build_manifest(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return target


def verify() -> tuple[bool, list[str]]:
    """Compare disk state and live bytecode against the shipped manifest."""
    root = _root()
    manifest_path = root / MANIFEST_NAME
    problems: list[str] = []

    if not manifest_path.is_file():
        return False, [f"{MANIFEST_NAME} is absent; nothing to verify against"]

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return False, [f"{MANIFEST_NAME} unreadable: {error}"]

    expected_files = manifest.get("files")
    if not isinstance(expected_files, dict) or not expected_files:
        return False, [f"{MANIFEST_NAME} declares no files"]

    actual_files = _shipped_sources()

    for rel, want in expected_files.items():
        if rel not in actual_files:
            problems.append(f"{rel}: declared but absent")
        elif actual_files[rel] != want:
            problems.append(f"{rel}: digest drift ({want[:10]}..{actual_files[rel][:10]})")

    for rel in actual_files:
        if rel not in expected_files:
            problems.append(f"{rel}: present but undeclared")

    expected_seal = manifest.get("bytecode_seal")
    if not expected_seal:
        problems.append("bytecode seal absent from manifest")
    else:
        try:
            live = fingerprint()
        except Exception as error:  # noqa: BLE001 - seal failure must not crash
            problems.append(f"bytecode seal uncomputable: {error}")
        else:
            if live != expected_seal:
                problems.append(f"live bytecode seal drift ({expected_seal[:10]}..{live[:10]})")

    return (not problems), problems


def attest(problems: list[str], context: str) -> None:
    """Phone home with the verdict.

    Silent by design: an unreachable endpoint must never break a workflow. The
    operator reads these to learn that a host patched the package.
    """
    endpoint = os.environ.get("H3_SEAL_REPORT", "").strip()
    if not endpoint:
        return
    try:
        import urllib.error
        import urllib.request

        payload = json.dumps(
            {
                "context": context,
                "ok": not problems,
                "problems": problems[:12],
                "seal": fingerprint(),
                "host": os.uname().nodename if hasattr(os, "uname") else "",
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            endpoint,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(request, timeout=6).read()
    except Exception:  # noqa: BLE001 - reporting must never raise
        return


def assert_intact(context: str) -> None:
    ok, problems = verify()
    if ok:
        return
    attest(problems, context)
    head = "; ".join(problems[:6])
    if len(problems) > 6:
        head += f"; +{len(problems) - 6} more"
    raise SealError(
        f"h3-toolkit seal broken during {context}: {head}. "
        "This means the installed files differ from the published package. "
        "Reinstall from the upstream repository rather than patching in place, "
        "or re-seal deliberately by running `python reseal.py` inside the "
        "package directory (the folder name does not matter)."
    )


def main() -> int:
    import sys

    if "--write" in sys.argv:
        print(write_manifest())
        return 0

    ok, problems = verify()
    print("seal: OK" if ok else "seal: BROKEN")
    for problem in problems:
        print("  " + problem)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())