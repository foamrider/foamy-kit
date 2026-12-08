#!/usr/bin/env python3
"""foamy-kit: copy stamped kit files into plugins, verify them, lint designs.

Used through ../sync.sh and ../check.sh; see README.md. The native helper
build tool is kit/native/native.py (tools/build-native.sh runs a plugin's copy).
Standard library only.
"""

import argparse
import codecs
import ctypes
import errno
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parents[1]
KIT_DIR = KIT_ROOT / "kit"


def _load_native():
    """kit/native/native.py, the native helper build tool FoamyNative copies
    into plugins; check.sh uses its checks (python3 -I keeps kit/ off sys.path)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("foamy_native", KIT_DIR / "native/native.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["foamy_native"] = module
    spec.loader.exec_module(module)
    return module


native = _load_native()
from foamy_native import KitError, verify_native  # noqa: E402

STAMP_TAIL = "— do not edit; change foamy-kit and run sync"
STAMP_RE = re.compile(r"^(//|#) foamy-kit (\S+) ([0-9a-f]{64}) ")
LOCK_NAME = "foamy-kit.lock"
RECOVERY_PREFIX = ".foamy-sync-"
CHECK_NAME = "tests/kit-check.sh"
REVIEW_NAME = "REVIEW.md"
# English texts kit components hand a plugin to translate (paste errors,
# FoamyNative.UNAVAILABLE_TEXT, settings save errors), each with the
# component that hands it out: [{component, text, source}]. check.sh
# requires each text of a component the plugin carries in every catalog.
I18N_TEXTS = "i18n-texts.json"
# The tooling every plugin carries (README "Tooling"): the one validation
# command, its engine, the pinned tool versions and the shared linter and
# formatter configuration. {path in the plugin: source in foamy-kit}. The
# sources are the kit's own files (foamy-kit validates itself with them), so
# these are not a component: sync always writes them, stamped like kit code.
# kit/native/native.py (TOOLING_FILES) and tools/kit-check.sh.in list the
# same root paths; tests/test_native.py keeps them in step.
TOOLING_FILES = {
    ".github/workflows/checks.yml": ".github/workflows/checks.yml",
    ".oxlintrc.json": ".oxlintrc.json",
    ".qmlformat.ini": ".qmlformat.ini",
    "kit/tooling/validate.py": "kit/tooling/validate.py",
    "mise.toml": "mise.toml",
    "ruff.toml": "ruff.toml",
    "tests/validate.sh": "tests/validate.sh",
}
# AGENTS.md belongs to the plugin; sync manages only this marked block, which
# points review agents (Codex reads AGENTS.md) at the shared REVIEW.md.
AGENTS_NAME = "AGENTS.md"
AGENTS_MARK = "<!-- foamy-kit review:"
AGENTS_BEGIN = AGENTS_MARK + " begin; managed by foamy-kit sync.sh, edit outside this block -->"
AGENTS_END = AGENTS_MARK + " end -->"
AGENTS_BLOCK = f"""{AGENTS_BEGIN}
## Code review

Follow [REVIEW.md](REVIEW.md) when reviewing or preparing a change. It is the
shared Foamy review standard, synced from foamy-kit. The rest of this file
adds repository-specific rules.

Before you add or change a test, read its section 6, "Test the behavior": a
test must fail when something a user or another component relies on breaks,
and you must have seen it fail.
{AGENTS_END}
"""
AGENTS_PLACEHOLDER = b"@AGENTS_BLOCK@"


# --------------------------------------------------------------------- stamps


def kit_version():
    return (KIT_ROOT / "VERSION").read_text().strip()


def kit_revision():
    """The kit commit sync copies from, for the lock's `source` line: the full
    id, which checks.yml fetches to run the kit's test helpers and design lint
    at that commit. "+dirty" marks uncommitted kit changes; CI rejects it."""
    try:
        out = subprocess.run(
            ["git", "-C", str(KIT_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10
        )
        rev = out.stdout.strip() if out.returncode == 0 else ""
        dirty = subprocess.run(
            [
                "git",
                "-C",
                str(KIT_ROOT),
                "status",
                "--porcelain",
                "--",
                "kit",
                "VERSION",
                "tools",
                REVIEW_NAME,
                AGENTS_NAME,
                "README.md",  # the plugin list check.sh reads at this commit
                *TOOLING_FILES.values(),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
        return (rev or "unknown") + ("+dirty" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def comment_prefix(name):
    return "#" if name.endswith((".sh", ".toml", ".py", ".yml", ".ini")) or Path(name).name == "qmldir" else "//"


def stamp_index(name, lines):
    """Line index for the stamp: after a pragma or shebang, else first.

    Rust and TOML files always carry it on line 1: panic locations embed line
    numbers, and a fixed one-line stamp keeps them the same across kit
    versions (`#![...]` is a Rust attribute, not a shebang)."""
    if name.endswith((".rs", ".toml")):
        return 0
    if lines and (lines[0].startswith("pragma ") or lines[0].startswith(".pragma ") or lines[0].startswith("#!")):
        return 1
    return 0


def stamp_line(name, version, digest):
    return f"{comment_prefix(name)} foamy-kit {version} {digest} {STAMP_TAIL}\n"


def stamped(name, body, version):
    if not body.endswith(b"\n"):
        raise KitError(f"{name}: kit sources must end with a newline")
    text = body.decode("utf-8")
    lines = text.splitlines(keepends=True)
    stamp = stamp_line(name, version, sha256(body))
    index = stamp_index(name, lines)
    return "".join(lines[:index] + [stamp] + lines[index:]).encode("utf-8")


def read_stamp(data):
    """(version, hash, body) for a stamped file, or None."""
    lines = data.decode("utf-8", errors="replace").splitlines(keepends=True)
    for index in (0, 1):
        if index < len(lines):
            match = STAMP_RE.match(lines[index])
            if match:
                body = "".join(lines[:index] + lines[index + 1 :]).encode("utf-8")
                return match.group(2), match.group(3), body
    return None


# ----------------------------------------------------------------- components


def load_components():
    return json.loads((KIT_DIR / "components.json").read_text())


def default_components(components):
    """The first-sync set: every component except opt-in ones (FoamyNative)."""
    return sorted(name for name, spec in components.items() if not spec.get("optIn"))


def component_files(name, spec):
    """[(path in the plugin, kit source)] for one component.

    `files` are relative to kit/ and land under kit/ (glob patterns such as
    `rust/foamy-helper/src/**/*.rs` are expanded, sorted); `rootFiles` maps a
    path in the plugin outside kit/ to its source under kit/."""
    out = []
    for pattern in spec["files"]:
        if any(ch in pattern for ch in "*?["):
            matches = sorted(
                p for p in KIT_DIR.glob(pattern) if p.is_file() and "target" not in p.relative_to(KIT_DIR).parts
            )
            if not matches:
                raise KitError(f"components.json: {name}: {pattern} matches no file")
            out += [(f"kit/{p.relative_to(KIT_DIR).as_posix()}", p) for p in matches]
        else:
            out.append((f"kit/{pattern}", KIT_DIR / pattern))
    for dest, source in sorted(spec.get("rootFiles", {}).items()):
        parts = Path(dest).parts
        if (
            Path(dest).is_absolute()
            or ".." in parts
            or not parts
            or parts[0] == "kit"
            or dest in (LOCK_NAME, CHECK_NAME, REVIEW_NAME, *TOOLING_FILES)
        ):
            raise KitError(f"components.json: {name}: invalid rootFiles path {dest}")
        out.append((dest, KIT_DIR / source))
    return out


def resolve(names, components):
    unknown = [n for n in names if n not in components]
    if unknown:
        raise KitError("unknown component(s): " + ", ".join(unknown) + "; known: " + ", ".join(sorted(components)))
    seen = []

    def visit(name):
        if name in seen:
            return
        seen.append(name)
        for dep in components[name].get("deps", []):
            visit(dep)

    for name in names:
        visit(name)
    return sorted(seen)


def qmldir_for(selected, components):
    lines = []
    for name in selected:
        spec = components[name]
        singletons = set(spec.get("singletons", []))
        for file in spec["files"]:
            if file.endswith(".qml"):
                type_name = file[:-4]
                prefix = "singleton " if type_name in singletons else ""
                lines.append(f"{prefix}{type_name} 1.0 {file}")
    return ("\n".join(sorted(lines, key=lambda line: line.split()[-1])) + "\n").encode()


def lock_path_ok(rel, components=None):
    """True for a path foamy-kit can own: a normalised relative path under kit/,
    tests/kit-check.sh, REVIEW.md, a tooling file, or a component's rootFiles destination. The lock is
    plugin content, so anything else (`../x`, `/etc/x`, `kit/../x`) is refused
    before sync reads, overwrites or deletes it."""
    parts = rel.split("/")
    if rel.startswith("/") or "\\" in rel or any(part in ("", ".", "..") for part in parts):
        return False
    if parts[0] == "kit" and len(parts) > 1:
        return True
    if rel in (CHECK_NAME, REVIEW_NAME) or rel in TOOLING_FILES:
        return True
    components = load_components() if components is None else components
    return any(rel in spec.get("rootFiles", {}) for spec in components.values())


def read_lock(plugin):
    return parse_lock(sync_snapshot(plugin, LOCK_NAME, contents=True))


def parse_lock(lock):
    if lock is None:
        return None
    info = {"version": None, "components": [], "files": {}}
    components = load_components()
    try:
        lines = lock.data.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise KitError(f"{LOCK_NAME} is not UTF-8 text") from None
    for line in lines:
        parts = line.split()
        if len(parts) == 2 and parts[0] == "version":
            info["version"] = parts[1]
        elif len(parts) == 2 and parts[0] == "components":
            info["components"] = [c for c in parts[1].split(",") if c]
        elif len(parts) == 2 and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            if not lock_path_ok(parts[1], components):
                raise KitError(
                    f"{LOCK_NAME} lists {parts[1]!r}, which is not a path foamy-kit owns "
                    "(only kit/…, tests/kit-check.sh, REVIEW.md, the tooling files and component root files); "
                    "fix or delete the lock"
                )
            info["files"][parts[1]] = parts[0]
    return info


# ----------------------------------------------------------------------- sync


def planned_files(selected, components, version):
    """{relative path: bytes} for everything sync owns in a plugin."""
    files = {}
    notices = set()
    for name in selected:
        for rel, source in component_files(name, components[name]):
            files[rel] = stamped(rel, source.read_bytes(), version)
        notices.update(components[name].get("notices", []))
    files["kit/qmldir"] = stamped("qmldir", qmldir_for(selected, components), version)
    for notice in sorted(notices):
        files[f"kit/{notice}"] = (KIT_ROOT / notice).read_bytes()
    template = (KIT_ROOT / "tools/kit-check.sh.in").read_bytes()
    if template.count(AGENTS_PLACEHOLDER) != 1:
        raise KitError("tools/kit-check.sh.in must contain @AGENTS_BLOCK@ exactly once")
    template = template.replace(AGENTS_PLACEHOLDER, AGENTS_BLOCK.rstrip("\n").encode())
    files[CHECK_NAME] = stamped("kit-check.sh", template, version)
    for rel, source in TOOLING_FILES.items():
        files[rel] = stamped(rel, (KIT_ROOT / source).read_bytes(), version)
    # Hash the guide whole, like license notices, so it stays valid Markdown.
    files[REVIEW_NAME] = (KIT_ROOT / REVIEW_NAME).read_bytes()
    # The texts kit components hand a plugin to translate, whole too (JSON
    # has no comment line for a stamp): a plugin's tests read it.
    files[f"kit/{I18N_TEXTS}"] = (KIT_DIR / I18N_TEXTS).read_bytes()
    return files


def lock_bytes(version, selected, files):
    lines = [
        "# foamy-kit.lock: written by foamy-kit sync.sh; do not edit.",
        "# Hashes are of each file's body (the file without its stamp line);",
        "# notices, REVIEW.md and kit/i18n-texts.json are hashed whole. tests/kit-check.sh verifies them.",
        f"version {version}",
        f"source {kit_revision()}",
        "components " + ",".join(selected),
    ]
    for rel in sorted(files):
        info = read_stamp(files[rel])
        lines.append(f"{info[1] if info else sha256(files[rel])}  {rel}")
    return ("\n".join(lines) + "\n").encode()


def agents_with_review(current):
    """AGENTS.md bytes with the managed review block added or refreshed.

    `current` is the existing file (None when absent). Text outside the block
    is the plugin's and is kept byte for byte. A damaged block (a marker
    missing, repeated, reordered or edited) raises instead of guessing."""
    if current is None:
        return ("# Notes for coding agents\n\n" + AGENTS_BLOCK).encode()
    try:
        text = current.decode("utf-8")
    except UnicodeDecodeError:
        raise KitError(f"{AGENTS_NAME} is not UTF-8 text") from None
    marks = [match.start() for match in re.finditer(re.escape(AGENTS_MARK), text)]
    if not marks:
        separator = "" if not text else "\n" if text.endswith("\n") else "\n\n"
        return (text + separator + AGENTS_BLOCK).encode()
    start, end = text.find(AGENTS_BEGIN), text.find(AGENTS_END)
    stop = end + len(AGENTS_END)
    if (
        len(marks) != 2
        or marks != [start, end]
        or (start and text[start - 1] != "\n")
        or text[stop : stop + 1] not in ("", "\n")
    ):
        raise KitError(
            f"{AGENTS_NAME}: the foamy-kit review block is damaged (expected one begin and one end "
            "marker, each on its own line); restore or delete the block, then re-run"
        )
    return (text[:start] + AGENTS_BLOCK + text[stop + 1 :]).encode()


def agents_problems(plugin):
    """Integrity problems with the plugin's AGENTS.md review block."""
    path = plugin / AGENTS_NAME
    if path.is_symlink() or not path.is_file():
        return [f"{AGENTS_NAME} is missing or not a regular file (run sync.sh)"]
    data = path.read_bytes()
    try:
        current = agents_with_review(data) == data
    except KitError as error:
        return [str(error)]
    return [] if current else [f"{AGENTS_NAME} lacks the current foamy-kit review block (run sync.sh)"]


@dataclass(frozen=True, eq=False)
class SyncFile:
    stat: os.stat_result
    digest: str
    data: bytes | None = None
    stamp: tuple[str, str, str, bool] | None = None

    @property
    def mode(self):
        return stat.S_IMODE(self.stat.st_mode)

    def __eq__(self, other):
        # Renaming changes ctime; reading can change atime. Neither is an edit.
        return (
            isinstance(other, SyncFile)
            and os.path.samestat(self.stat, other.stat)
            and self.mode == other.mode
            and self.stat.st_mtime_ns == other.stat.st_mtime_ns
            and self.stat.st_size == other.stat.st_size
            and self.digest == other.digest
        )


SYNC_CHUNK = 64 << 10


# The UTF-8 encodings of the separators recognized by stamped()'s str.splitlines().
SYNC_LINE_END = re.compile(rb"\r\n?|[\n\v\f\x1c-\x1e]|\xc2\x85|\xe2\x80[\xa8\xa9]")


def sync_chunks(stream, count):
    while count:
        chunk = stream.read(min(count, SYNC_CHUNK))
        if not chunk:
            raise KitError("file shrank during sync")
        count -= len(chunk)
        yield chunk


def next_line_end(stream, start, size):
    position = start
    while position < size:
        stream.seek(position)
        chunk = stream.read(min(size - position, SYNC_CHUNK))
        if not chunk:
            raise KitError("file shrank during sync")
        match = SYNC_LINE_END.search(chunk)
        at_end = position + len(chunk) == size
        if match and (at_end or match.start() < len(chunk) - 2):
            return position + match.end()
        if at_end:
            return size
        # A three-byte separator or CRLF can straddle this chunk's end.
        position += max(1, len(chunk) - 2)
    return size


def sync_body_digest(stream, start, end, size):
    body = hashlib.sha256()
    decoder = codecs.getincrementaldecoder("utf-8")()
    for position, count in ((0, start), (end, size - end)):
        stream.seek(position)
        for chunk in sync_chunks(stream, count):
            decoder.decode(chunk)
            body.update(chunk)
    decoder.decode(b"", final=True)
    return body.hexdigest()


def stream_stamp(stream, size, rel):
    """Check the first two lines and hash the raw UTF-8 body without the stamp."""
    start = 0
    for index in range(2):
        end = next_line_end(stream, start, size)
        stream.seek(start)
        line = stream.read(min(end - start, SYNC_CHUNK))
        match = STAMP_RE.match(line.decode("utf-8", errors="replace"))
        if match:
            version, claimed = match.group(2, 3)
            try:
                body = sync_body_digest(stream, start, end, size)
            except UnicodeDecodeError:
                raise KitError(f"{rel} was edited locally (invalid UTF-8); preserve it or use --force") from None
            stream.seek(0 if index else end)
            first = stream.read(8).decode("utf-8", errors="replace")
            body_end = size if end < size else start
            stream.seek(max(0, body_end - 1))
            canonical = (
                index == stamp_index(rel, [first])
                and line == stamp_line(rel, version, claimed).encode()
                and body_end > 0
                and stream.read(1) == b"\n"
            )
            return version, claimed, body, canonical
        start = end
    return None


def read_sync_file(path, label, *, contents=False, stamp_unless=None):
    """Fingerprint a regular file, reading at most its initially observed length."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise KitError(f"{label} is a symlink or not a regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        current = os.fstat(fd)
        if not os.path.samestat(info, current) or not stat.S_ISREG(current.st_mode):
            raise KitError(f"{label} changed during sync")
        data = None
        if contents:
            data = stream.read(current.st_size)
            digest = sha256(data)
        else:
            whole = hashlib.sha256()
            for chunk in sync_chunks(stream, current.st_size):
                whole.update(chunk)
            digest = whole.hexdigest()
        stamp = None
        if stamp_unless is not None and digest != stamp_unless:
            stamp = stream_stamp(stream, current.st_size, label)
        if os.fstat(fd).st_ctime_ns != current.st_ctime_ns:
            raise KitError(f"{label} changed during sync")
        return SyncFile(current, digest, data, stamp)


@contextmanager
def sync_path(plugin, rel, *, create=False):
    """Keep all operations anchored to the plain directory we actually opened."""
    name = Path(rel)
    fd = native.open_contained_dir(plugin, name.parent, create=create)
    try:
        yield Path(f"/proc/self/fd/{fd}") / name.name
    finally:
        os.close(fd)


def sync_snapshot(plugin, rel, *, contents=False, stamp_unless=None):
    try:
        with sync_path(plugin, rel) as path:
            return read_sync_file(path, rel, contents=contents, stamp_unless=stamp_unless)
    except FileNotFoundError:
        return None


RENAME_NOREPLACE = 1
RENAME_EXCHANGE = 2
AT_FDCWD = -100


def atomic_rename(left, right, flags):
    # Linux renameat2 swaps both names atomically, retaining the exact file
    # displaced by publication. os.replace would lose a racing editor save.
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename = libc.renameat2
    except AttributeError:
        raise OSError(errno.ENOSYS, "atomic sync requires Linux renameat2") from None
    if rename(AT_FDCWD, os.fsencode(left), AT_FDCWD, os.fsencode(right), flags) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(right))


def matches_snapshot(path, expected):
    try:
        return read_sync_file(path, path.name) == expected
    except (OSError, KitError):
        return False


def discard_displaced(path, expected):
    """Verify and unlink under a Linux read lease, or keep the displaced entry."""
    try:
        # SIGIO on a lease break must only abort this disposal. Give the lease
        # its own process and open description, including when sync is imported.
        child = os.fork()
        if child == 0:
            try:
                for sig in (signal.SIGIO, signal.SIGALRM):
                    signal.signal(sig, signal.SIG_DFL)
                signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGIO, signal.SIGALRM})
                signal.alarm(60)
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                if os.path.samestat(os.fstat(fd), expected.stat):
                    # This fails for an existing writer, including one with a
                    # hard link or a buffered handle inherited from the caller.
                    fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_RDLCK)
                    if matches_snapshot(path, expected) and os.path.samestat(os.fstat(fd), path.lstat()):
                        path.unlink()
                        os._exit(0)
            finally:
                os._exit(1)
        try:
            os.waitpid(child, 0)
        except ChildProcessError:
            # SIGCHLD may be ignored or the caller may reap its children.
            pass
        # A break can arrive just after unlink. Once the child has exited,
        # the private entry itself records whether disposal finished.
        path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def recovery_message(path, slot):
    # The public parent or private directory may have been renamed. Report
    # the pinned directory's current name and every retained entry in it.
    directory = Path(os.readlink(slot.parent))
    entries = [str(directory / name) for name in ("file", "latest") if os.path.lexists(slot.with_name(name))]
    return f"{path.name} changed or could not be safely released during sync; recover preserved files at " + ", ".join(
        entries
    )


def restore_conflict(path, saved, published):
    """Restore the displaced entry without discarding a third writer's save."""
    try:
        if published is not None:
            if not matches_snapshot(path, published):
                raise KitError(recovery_message(path, saved))
            # Claim the name before undoing publication. If an editor won this
            # race, its newer inode takes precedence over the first conflict.
            claimed = saved.with_name("latest")
            atomic_rename(path, claimed, RENAME_NOREPLACE)
            if not discard_displaced(claimed, published):
                atomic_rename(claimed, path, RENAME_NOREPLACE)
                raise KitError(recovery_message(path, saved))
        atomic_rename(saved, path, RENAME_NOREPLACE)
    except OSError as error:
        raise KitError(f"{recovery_message(path, saved)}: {error}") from error
    restored = Path(os.readlink(path.parent)) / path.name
    raise KitError(
        f"{path.name} changed or could not be safely released; preserved the original at {restored}, re-run sync"
    )


def publish_change(path, slot, expected, published):
    try:
        if published is None:
            atomic_rename(path, slot, RENAME_NOREPLACE)
        elif expected is None:
            atomic_rename(slot, path, RENAME_NOREPLACE)
            return
        else:
            atomic_rename(slot, path, RENAME_EXCHANGE)
    except OSError:
        # The publication syscall failed. Only the unpublished output is ours.
        if published is not None and not discard_displaced(slot, published):
            raise KitError(recovery_message(path, slot)) from None
        raise
    if not discard_displaced(slot, expected):
        restore_conflict(path, slot, published)


def apply_change(plugin, rel, expected, data, mode=0o644):
    """Publish complete files atomically. Verify the displaced inode before disposal."""
    with sync_path(plugin, rel, create=data is not None and expected is None) as path:
        if read_sync_file(path, rel) != expected:
            raise KitError(f"{rel} changed during sync; re-run sync")
        directory = Path(tempfile.mkdtemp(prefix=RECOVERY_PREFIX, dir=path.parent))
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        slot = Path(f"/proc/self/fd/{fd}/file")
        published = None
        try:
            if data is not None:
                with slot.open("xb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fchmod(stream.fileno(), mode)
                    published = SyncFile(os.fstat(stream.fileno()), sha256(data))
            publish_change(path, slot, expected, published)
        except OSError as error:
            if os.path.lexists(slot):
                raise KitError(f"{recovery_message(path, slot)}: {error}") from error
            raise KitError(f"{rel}: sync failed: {error}") from error
        finally:
            try:
                if os.path.samestat(os.fstat(fd), directory.lstat()):
                    directory.rmdir()
            except OSError as error:
                if error.errno not in (errno.ENOENT, errno.ENOTEMPTY):
                    raise
            finally:
                os.close(fd)


def check_owned(rel, original, planned, lock, whole_files):
    if original.digest == planned:
        return
    expected = lock["files"].get(rel) if lock else None
    if rel in whole_files:
        if original.digest == expected:
            return
    elif original.stamp:
        version, claimed, digest, canonical = original.stamp
        if lock and canonical and version == lock["version"] and expected == claimed == digest:
            return
        if planned is not None:
            raise KitError(f"{rel} was edited locally or does not match its lock entry; preserve it or use --force")
    raise KitError(f"{rel} is not a foamy-kit file matching its previous lock entry; preserve it or use --force")


def kit_entries(plugin, force):
    kit = Path(plugin) / "kit"
    if kit.is_symlink():
        raise KitError("kit/ is a symlink")
    for parent, dirs, files in os.walk(kit):
        for name in dirs + files:
            path = Path(parent, name)
            if path.is_symlink():
                raise KitError(f"{path.relative_to(plugin)} is a symlink")
        if force:
            # Displaced files still belong to the editor after the failing sync exits.
            dirs[:] = [name for name in dirs if not name.startswith(RECOVERY_PREFIX)]
        for name in files:
            yield Path(parent, name).relative_to(plugin).as_posix()


def sync_preflight(plugin, lock, files, force, components):
    owned = lock["files"] if lock else {}
    destinations = set(files) | set(owned)
    for rel in kit_entries(plugin, force):
        if rel not in destinations:
            if not force:
                raise KitError(
                    f"{rel} is not a foamy-kit file matching its previous lock entry; preserve it or use --force"
                )
            destinations.add(rel)
    whole_files = {REVIEW_NAME, f"kit/{I18N_TEXTS}"} | {
        f"kit/{notice}" for spec in components.values() for notice in spec.get("notices", ())
    }
    originals, removals = {}, []
    for rel in sorted(destinations):
        if any(part.startswith(RECOVERY_PREFIX) for part in Path(rel).parts[:-1]):
            raise KitError(f"{rel} is inside a sync recovery directory; check the lock and component list")
        planned = sha256(files[rel]) if rel in files else None
        original = sync_snapshot(plugin, rel, stamp_unless=None if force else planned or "")
        originals[rel] = SyncFile(original.stat, original.digest) if original else None
        if original is not None:
            if not force:
                check_owned(rel, original, planned, lock, whole_files)
            if planned is None:
                removals.append(rel)
    agents = sync_snapshot(plugin, AGENTS_NAME, contents=True)
    agents_with_review(agents.data if agents else None)
    return originals, removals


def prune_removed_dirs(plugin, removals):
    parents = {parent for rel in removals for parent in Path(rel).parents if parent != Path(".")}
    for parent in sorted(parents, key=lambda p: len(p.parts), reverse=True):
        try:
            with sync_path(plugin, parent) as path:
                path.rmdir()
        except FileNotFoundError:
            continue
        except OSError as error:
            if error.errno != errno.ENOTEMPTY:
                raise


def sync_native_pins(plugin, version, files, removals, dry_run, changed):
    for pin_path in native.native_pins(plugin):
        rel = pin_path.relative_to(plugin).as_posix()
        crate = pin_path.parent.name
        pin = sync_snapshot(plugin, rel, contents=True)
        if pin is None:
            raise KitError(f"{rel} changed during sync")
        data = native.refresh_pin_kit(pin_path, version, data=pin.data)
        if data is None:
            continue
        digest = native.native_source_hash(plugin, crate, files if dry_run else None, removals if dry_run else ())
        if digest == native.parse_pin(pin.data).get("source"):
            changed.append(rel)
            if not dry_run:
                apply_change(plugin, rel, pin, data, pin.mode)


def sync_files(plugin, files, originals, removals, dry_run):
    changed = []
    for rel, data in sorted(files.items()):
        old = originals[rel]
        if old is not None and old.digest == sha256(data):
            if not dry_run and sync_snapshot(plugin, rel) != old:
                raise KitError(f"{rel} changed during sync; re-run sync")
            continue
        changed.append(rel)
        if not dry_run:
            apply_change(plugin, rel, old, data, 0o755 if rel.endswith(".sh") else 0o644)
    for rel in removals:
        changed.append(f"-{rel}")
        if not dry_run:
            apply_change(plugin, rel, originals[rel], None)
    if not dry_run:
        prune_removed_dirs(plugin, removals)
    return changed


def sync_plugin(plugin, names, force=False, dry_run=False, validate=True, out=print, add=None):
    plugin = Path(plugin).absolute()
    if plugin.is_symlink():
        raise KitError(f"{plugin} is a symlink")
    # A second sync must not plan from a partial tree or touch a displaced
    # file that the first sync is still verifying. The directory needs no lockfile.
    directory = os.open(plugin, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise KitError(f"{plugin}: another sync is running") from None
        # The final dot lets open_contained_dir open the pinned directory with
        # O_NOFOLLOW. Every child lookup starts here even if the caller's path moves.
        root = f"/proc/self/fd/{directory}/."
        if not (Path(root) / "manifest.json").is_file():
            raise KitError(f"{plugin}: not a plugin (no manifest.json)")
        return sync_locked(root, plugin.name, names, force, dry_run, validate, out, add)
    finally:
        os.close(directory)


def sync_locked(plugin, plugin_name, names, force, dry_run, validate, out, add):
    components = load_components()
    old_lock = sync_snapshot(plugin, LOCK_NAME, contents=True)
    lock = parse_lock(old_lock)
    if names is None:
        names = lock["components"] if lock and lock["components"] else default_components(components)
    if add:
        names = sorted(set(names) | set(add))
    selected = resolve(names, components)
    version = kit_version()
    files = planned_files(selected, components, version)

    originals, removals = sync_preflight(plugin, lock, files, force, components)
    if sync_snapshot(plugin, LOCK_NAME) != old_lock:
        raise KitError(f"{LOCK_NAME} changed during sync; re-run sync")
    changed = sync_files(plugin, files, originals, removals, dry_run)

    # Rebase the managed block on the current user text after copying kit files.
    agents = sync_snapshot(plugin, AGENTS_NAME, contents=True)
    current = agents.data if agents else None
    updated = agents_with_review(current)
    if current != updated:
        changed.append(AGENTS_NAME)
        if not dry_run:
            apply_change(plugin, AGENTS_NAME, agents, updated, agents.mode if agents else 0o644)
    new_lock = lock_bytes(version, selected, files)
    if sync_snapshot(plugin, LOCK_NAME) != old_lock:
        raise KitError(f"{LOCK_NAME} changed during sync; re-run sync")
    if old_lock is None or old_lock.data != new_lock:
        changed.append(LOCK_NAME)
        if not dry_run:
            apply_change(plugin, LOCK_NAME, old_lock, new_lock, old_lock.mode if old_lock else 0o644)
    if "FoamyNative" in selected:
        sync_native_pins(plugin, version, files, removals, dry_run, changed)

    verb = "would update" if dry_run else "updated"
    if changed:
        out(f"{plugin_name}: foamy-kit {version}: {verb} {len(changed)} file(s): " + ", ".join(changed))
    else:
        out(f"{plugin_name}: foamy-kit {version}: up to date ({len(files)} files)")

    if validate and not dry_run:
        validator = shutil.which("omarchy-plugin-validate") or "/usr/share/omarchy/bin/omarchy-plugin-validate"
        if os.access(validator, os.X_OK):
            # The validator keeps its caller's working directory and PATH. Give it
            # a separate handle to the same root so its children cannot retain the lock.
            fd = os.open(plugin, os.O_PATH | os.O_DIRECTORY)
            try:
                result = subprocess.run(
                    [validator, f"/proc/self/fd/{fd}/."], pass_fds=(fd,), capture_output=True, text=True, timeout=60
                )
            finally:
                os.close(fd)
            if result.returncode != 0:
                raise KitError(
                    f"{plugin_name}: omarchy-plugin-validate failed after sync:\n{result.stderr or result.stdout}"
                )
    return changed


# ---------------------------------------------------------------------- check


def verify_plugin(plugin, native=True):
    """List of integrity problems (empty when intact); `native` also checks
    the native helper binaries against their native.pin."""
    plugin = Path(plugin)
    try:
        lock = read_lock(plugin)
    except KitError as error:
        return [str(error)]
    if lock is None:
        return [f"no {LOCK_NAME} (run sync.sh)"]
    problems = []
    if not lock["version"]:
        problems.append(f"{LOCK_NAME} has no version")
    for rel, expected in sorted(lock["files"].items()):
        path = plugin / rel
        if path.is_symlink() or not path.is_file():
            problems.append(f"{rel} is missing or not a regular file")
            continue
        data = path.read_bytes()
        info = read_stamp(data)
        if info is None:
            if sha256(data) != expected:
                problems.append(f"{rel} was edited (hash differs from the lock)")
            continue
        version, stamp_hash, body = info
        if sha256(body) != stamp_hash:
            problems.append(f"{rel} was edited locally")
        if stamp_hash != expected:
            problems.append(f"{rel} stamp differs from the lock")
        if version != lock["version"]:
            problems.append(f"{rel} is stamped {version}, lock says {lock['version']}")
    kit_dir = plugin / "kit"
    if kit_dir.is_dir():
        for path in sorted(kit_dir.rglob("*")):
            rel = str(path.relative_to(plugin))
            if (path.is_file() or path.is_symlink()) and rel not in lock["files"]:
                problems.append(f"{rel} is not part of foamy-kit")
    problems += agents_problems(plugin)
    if native:
        problems += verify_native(plugin, lock)
    return problems


# ----------------------------------------------------------------- plugin map

# foamy-kit is the home repository for agent work across the plugins: its
# README.md lists every published plugin under PLUGINS_HEADING, one line each.
# check.sh fails for a published plugin (origin on github.com/foamrider) that
# the list leaves out, so the list can't silently fall behind.
PLUGINS_HEADING = "## Plugins"
PLUGIN_ENTRY_RE = re.compile(
    r"- (foamy-[a-z0-9-]+) \([^()]+\): ~/GitHub/Personal/\1\. "
    r"Clone from https://github\.com/foamrider/\1\.git if missing\."
)
FOAMY_ORIGIN_RE = re.compile(
    r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)foamrider/(foamy-[a-z0-9-]+?)(?:\.git)?/?"
)


def mapped_plugins(readme=None):
    """Repository names listed under PLUGINS_HEADING in foamy-kit's README.md.

    Every "- " line in the section must be a full entry; a missing section,
    an empty list, a malformed line or a duplicate raises KitError."""
    readme = readme or KIT_ROOT / "README.md"
    try:
        lines = readme.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        raise KitError(f"README.md: cannot read the plugin list: {error}") from error
    if lines.count(PLUGINS_HEADING) != 1:
        raise KitError(f"README.md: expected one {PLUGINS_HEADING!r} section")
    names = set()
    start = lines.index(PLUGINS_HEADING) + 1
    for number, line in enumerate(lines[start:], start + 1):
        if line.startswith("## "):
            break
        if not line.startswith("- "):
            continue
        match = PLUGIN_ENTRY_RE.fullmatch(line)
        if not match:
            raise KitError(
                f"README.md:{number}: a {PLUGINS_HEADING} entry must read "
                "'- foamy-<name> (<what it is>): ~/GitHub/Personal/foamy-<name>. "
                "Clone from https://github.com/foamrider/foamy-<name>.git if missing.'"
            )
        if match.group(1) in names:
            raise KitError(f"README.md:{number}: {match.group(1)} is listed twice")
        names.add(match.group(1))
    if not names:
        raise KitError(f"README.md: {PLUGINS_HEADING} lists no plugins")
    return names


def git_output(plugin, *args):
    """stdout of a git command in `plugin`, or None when git exits nonzero."""
    result = subprocess.run(["git", "-C", str(plugin), *args], capture_output=True, text=True, timeout=10)
    return result.stdout.strip() if result.returncode == 0 else None


def published_name(plugin):
    """The plugin's repository name when it is the top of a git checkout whose
    origin is a foamrider repository on GitHub; else None (a plain copy, a
    fork, a test fixture, a plugin that was never pushed)."""
    top = git_output(plugin, "rev-parse", "--show-toplevel")
    if top is None or Path(top).resolve() != Path(plugin).resolve():
        return None
    match = FOAMY_ORIGIN_RE.fullmatch(git_output(plugin, "remote", "get-url", "origin") or "")
    return match.group(1) if match else None


def plugin_map_problems(plugin, mapped):
    try:
        name = published_name(plugin)
    except (OSError, subprocess.SubprocessError) as error:
        return [f"could not read the git origin to check the plugin list: {error}"]
    if name is None or name in mapped:
        return []
    return [f"{name} is not listed under {PLUGINS_HEADING} in foamy-kit's README.md; add its line there"]


# ----------------------------------------------------------------------- lint

RULES = {
    "unqualified-color": "use Commons.Color.* (Qt 6.12's QtQuick Color type shadows a bare Color)",
    "bare-duration": "durations go through FoamyMotion (honours reduced motion)",
    "sans-serif": "use FoamyStyle.fontFamily",
    "radius-x2": "use FoamyStyle.radius",
    "hex-colour": "use Commons.Color or FoamyPalette (theme colours), not a hex literal",
    "unguarded-loop": "infinite animations need `running: … && !FoamyMotion.reduceMotion`",
    "unguarded-effect": "MultiEffect and ShaderEffect draw nothing under the software renderer; gate with `GraphicsInfo.api !== GraphicsInfo.Software`",
    "unguarded-text-key": "onTextKey must take `(text, modifiers)` and guard shortcuts with `cursor.plain(modifiers)`",
    "raw-ipc": "use FoamyIpc (registers with IpcRegistry for the omarchy-shell socket fast path)",
    "opt-out-reason": "a foamy-lint opt-out needs a reason: // foamy-lint: allow <rule> — <why>",
    "empty-glyph": 'a glyph\'s text is empty (an icon character was lost); write it as an escape like "\\u{f0e7}"',
    "pua-literal": 'private-use (icon font) character written literally; editors and tools strip them, use an escape like "\\u{f0e7}"',
}
# Rules that can be downgraded to warnings with --warn-pua (they fail by default).
WARNINGS = {"pua-literal"}
EXEMPT = {
    "bare-duration": {"FoamyMotion.qml"},
    "sans-serif": {"FoamyStyle.qml"},
    "radius-x2": {"FoamyStyle.qml"},
    "hex-colour": {"FoamyPalette.qml"},
    "raw-ipc": {"FoamyIpc.qml"},
}
OPT_OUT_RE = re.compile(r"foamy-lint:\s*allow\s+([\w,-]+)(?:\s+(?:—|–|--|-)\s*(\S.*))?")
HEX_RE = re.compile(r"""(["'])#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\1""")
COLOR_RE = re.compile(r"(?<![\w.$])Color\.[a-z]")
DURATION_RE = re.compile(r"\bduration\s*:\s*\d")
SANS_RE = re.compile(r"""["']sans-serif["']""")
RADIUS_RE = re.compile(r"Style\.cornerRadius\s*\*\s*2(?![\d.])")
IPC_RE = re.compile(r"(?<![\w.])(IpcHandler|ShellIpc)\s*\{")
LOOP_RE = re.compile(r"\bloops\s*:\s*(Animation\.Infinite|-1)\b")
EFFECT_RE = re.compile(r"\b(MultiEffect|ShaderEffect)\s*\{")
LAYER_EFFECT_RE = re.compile(r"\blayer\.effect\s*:\s*(MultiEffect|ShaderEffect)\s*\{")
LAYER_ENABLED_TRUE_RE = re.compile(r"\blayer\.enabled\s*:\s*true\b")
LAYER_ENABLED_OR_SW_RE = re.compile(r"\blayer\.enabled\s*:[^\n;]*\|\|[^\n;]*GraphicsInfo\.Software\b")
TEXT_KEY_RE = re.compile(r"\bonTextKey\s*:")
TEXT_KEY_PARAMS_RE = re.compile(r"(?:function\s*)?\(\s*[A-Za-z_$][\w$]*\s*,\s*[A-Za-z_$][\w$]*\s*\)")
GLYPH_OPEN_RE = re.compile(r"\b\w*Glyph\s*\{")
EMPTY_TEXT_RE = re.compile(r"(?<![\w.])text\s*:\s*(\"\"|'')")
PUA_RE = re.compile("[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")


def split_line(line, state):
    """(code with strings kept, code with strings blanked, comment) for one line.

    `state` carries an open /* block comment across lines."""
    code, blank, comment = [], [], ""
    i, quote = 0, None
    while i < len(line):
        ch = line[i]
        nxt = line[i + 1] if i + 1 < len(line) else ""
        if state["block"]:
            if ch == "*" and nxt == "/":
                state["block"] = False
                i += 2
            else:
                i += 1
            continue
        if quote:
            code.append(ch)
            blank.append(" " if ch != quote else ch)
            if ch == "\\" and nxt:
                code.append(nxt)
                blank.append(" ")
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'`":
            quote = ch
            code.append(ch)
            blank.append(ch)
        elif ch == "/" and nxt == "/":
            comment = line[i + 2 :]
            break
        elif ch == "/" and nxt == "*":
            state["block"] = True
            i += 2
            continue
        else:
            code.append(ch)
            blank.append(ch)
        i += 1
    return "".join(code), "".join(blank), comment


def line_rules(is_qml, rows, index):
    """Rule names triggered on rows[index]."""
    code, blank, _ = rows[index]
    checks = [
        rule
        for qml_only, pattern, on_code, rule in (
            (True, COLOR_RE, False, "unqualified-color"),
            (True, DURATION_RE, False, "bare-duration"),
            (False, SANS_RE, True, "sans-serif"),
            (False, RADIUS_RE, False, "radius-x2"),
            (False, HEX_RE, True, "hex-colour"),
            (True, IPC_RE, False, "raw-ipc"),
            (False, PUA_RE, True, "pua-literal"),
        )
        if (is_qml or not qml_only) and pattern.search(code if on_code else blank)
    ]
    if LOOP_RE.search(blank) and not loop_guarded(rows, index):
        checks.append("unguarded-loop")
    if is_qml and EFFECT_RE.search(blank) and not effect_guarded(rows, index):
        checks.append("unguarded-effect")
    if is_qml and TEXT_KEY_RE.search(blank) and not text_key_guarded(rows, index):
        checks.append("unguarded-text-key")
    if any(glyph_text_empty(rows, index, m.end() - 1) for m in GLYPH_OPEN_RE.finditer(blank)):
        checks.append("empty-glyph")
    return checks


def lint_allowed(rows, index, rule):
    for j in (index, index - 1):
        if j < 0:
            continue
        code, _, comment = rows[j]
        if j == index - 1 and code.strip():
            continue
        match = OPT_OUT_RE.search(comment)
        if match and rule in match.group(1).split(","):
            return True
    return False


def lint_text(name, text):
    """List of (line number, rule, excerpt)."""
    base = os.path.basename(name)
    is_qml = name.endswith(".qml")
    lines = text.splitlines()
    state = {"block": False}
    rows = [split_line(line, state) for line in lines]
    findings = []
    for index, (_, _, comment) in enumerate(rows):
        match = OPT_OUT_RE.search(comment)
        if match and not match.group(2):
            findings.append((index + 1, "opt-out-reason", lines[index].strip()))
        for rule in line_rules(is_qml, rows, index):
            if base not in EXEMPT.get(rule, ()) and not lint_allowed(rows, index, rule):
                findings.append((index + 1, rule, lines[index].strip()))
    return findings


def loop_guarded(rows, index):
    """Whether the object block enclosing the `loops:` on rows[index] mentions
    reduceMotion (or FoamyMotion.loopAllowed)."""
    column = LOOP_RE.search(rows[index][1]).start()
    # Walk back from the match to the unmatched "{" that opens its block.
    depth, open_line = 0, None
    for j in range(index, -1, -1):
        text = rows[j][1] if j != index else rows[j][1][:column]
        for ch in reversed(text):
            if ch == "}":
                depth += 1
            elif ch == "{":
                if depth == 0:
                    open_line = j
                    break
                depth -= 1
        if open_line is not None:
            break
    if open_line is None:
        return False
    # Walk forward to its matching "}".
    depth = 0
    for j in range(open_line, len(rows)):
        text = rows[j][1]
        if j == open_line:
            text = text[text.rfind("{", 0, column if j == index else len(text)) :]
        if "reduceMotion" in text or "loopAllowed" in text:
            return True
        for ch in text:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return False
    return False


def enclosing_block_shallow(rows, index, column):
    """Top-level text inside the `{ … }` block enclosing rows[index][column]
    (nested `{ … }` replaced with NUL so inner items don't mask outer properties)."""
    depth, open_line, open_col = 0, None, None
    for j in range(index, -1, -1):
        text = rows[j][1] if j != index else rows[j][1][:column]
        for pos in range(len(text) - 1, -1, -1):
            ch = text[pos]
            if ch == "}":
                depth += 1
            elif ch == "{":
                if depth == 0:
                    open_line, open_col = j, pos
                    break
                depth -= 1
        if open_line is not None:
            break
    if open_line is None:
        return None
    depth, buffer = 0, []
    for j in range(open_line, len(rows)):
        text = rows[j][1][open_col:] if j == open_line else rows[j][1]
        for ch in text:
            if ch == "{":
                depth += 1
                if depth > 1:
                    buffer.append("\0")
                continue
            if ch == "}":
                depth -= 1
                if depth == 0:
                    return "".join(buffer)
                continue
            if depth == 1:
                buffer.append(ch)
        buffer.append("\n")
    return "".join(buffer)


def effect_guarded(rows, index):
    """Whether the MultiEffect/ShaderEffect at rows[index] is gated against
    GraphicsInfo.Software (file checks GraphicsInfo.Software, and an enclosing
    layer.effect host does not enable its layer unconditionally or via `||`)."""
    if not any("GraphicsInfo.Software" in blank for _, blank, _ in rows):
        return False
    match = LAYER_EFFECT_RE.search(rows[index][1])
    if match:
        shallow = enclosing_block_shallow(rows, index, match.start())
        if shallow is None:
            return False
        if LAYER_ENABLED_TRUE_RE.search(shallow) or LAYER_ENABLED_OR_SW_RE.search(shallow):
            return False
    return True


def text_key_guarded(rows, index):
    """Whether the `onTextKey:` handler at rows[index] takes `(text, modifiers)`
    and checks `.plain(`."""
    match = TEXT_KEY_RE.search(rows[index][1])
    if not match:
        return True
    depth, seen_brace, chunks = 0, False, []
    for j in range(index, len(rows)):
        code = rows[j][0][match.end() :] if j == index else rows[j][0]
        blank = rows[j][1][match.end() :] if j == index else rows[j][1]
        for k, ch in enumerate(blank):
            chunks.append(code[k])
            if ch == "{":
                depth += 1
                seen_brace = True
            elif ch == "}":
                if seen_brace:
                    depth -= 1
                    if depth == 0:
                        body = "".join(chunks)
                        return bool(TEXT_KEY_PARAMS_RE.search(body)) and ".plain(" in body
                else:
                    body = "".join(chunks[:-1])
                    return bool(TEXT_KEY_PARAMS_RE.search(body)) and ".plain(" in body
        chunks.append("\n")
        if not seen_brace and code.strip():
            body = "".join(chunks)
            if "{" not in blank and not code.rstrip().endswith(("=>", ")")):
                return bool(TEXT_KEY_PARAMS_RE.search(body)) and ".plain(" in body
    body = "".join(chunks)
    return bool(TEXT_KEY_PARAMS_RE.search(body)) and ".plain(" in body


def glyph_text_empty(rows, line, column):
    """Whether the *Glyph { … } block opening at rows[line][column] sets
    `text` to an empty literal (directly, not in a nested object)."""
    depth, buffer = 0, []
    for j in range(line, len(rows)):
        text = rows[j][1][column:] if j == line else rows[j][1]
        for ch in text:
            if ch == "{":
                depth += 1
                if depth > 1:
                    buffer.append("\0")
                continue
            if ch == "}":
                depth -= 1
                if depth == 0:
                    return bool(EMPTY_TEXT_RE.search("".join(buffer)))
                continue
            if depth == 1:
                buffer.append(ch)
        buffer.append("\n")
    return False


def lint_files(plugin):
    plugin = Path(plugin)
    files = []
    try:
        result = subprocess.run(
            ["git", "-C", str(plugin), "ls-files", "-co", "--exclude-standard"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            files = [plugin / f for f in result.stdout.splitlines()]
    except (OSError, subprocess.SubprocessError):
        files = []
    if not files:
        files = [p for p in plugin.rglob("*") if p.is_file()]
    keep = []
    for path in files:
        rel = path.relative_to(plugin)
        if path.suffix not in (".qml", ".js") or not path.is_file():
            continue
        if rel.parts[0] in ("tests", "test", "preview", "node_modules") or ".git" in rel.parts:
            continue
        keep.append(path)
    return sorted(keep)


def lint_plugin(plugin):
    findings = []
    for path in lint_files(plugin):
        for line, rule, excerpt in lint_text(str(path), path.read_text(errors="replace")):
            findings.append((str(path.relative_to(plugin)), line, rule, excerpt))
    return findings


# ------------------------------------------------------------------------ cli


def cmd_sync(args):
    names = None
    if args.components:
        names = [n.strip() for n in args.components.split(",") if n.strip()]
    status = 0
    for plugin in args.plugins:
        try:
            add = [n.strip() for n in (args.add or "").split(",") if n.strip()]
            sync_plugin(plugin, names, force=args.force, dry_run=args.dry_run, validate=not args.no_validate, add=add)
        except (KitError, OSError, UnicodeError) as error:
            print(f"sync: {error}", file=sys.stderr)
            status = 1
    return status


def cargo_target_dirs(plugin):
    """Cargo target dirs inside a plugin (`<plugin>/target`,
    `<plugin>/<crate>/target`), found by cargo's CACHEDIR.TAG."""
    plugin = Path(plugin)
    found = [plugin / "target"] + [
        d / "target" for d in sorted(plugin.iterdir()) if d.is_dir() and not d.name.startswith(".")
    ]
    return [d.relative_to(plugin).as_posix() for d in found if (d / "CACHEDIR.TAG").is_file()]


def checked_plugin_map():
    """(the plugin list, 0), or (None, 1) after printing why it is unusable."""
    try:
        return mapped_plugins(), 0
    except KitError as error:
        print(f"foamy-kit: {error}")
        return None, 1


def catalog_problems(plugin, components):
    """The texts of kit/i18n-texts.json whose component is in `components`
    (the plugin's lock) and that one of the plugin's catalogs (i18n/*.json)
    lacks: no entry, an empty one, or a plural entry without a non-empty
    "other" form. A plugin without catalogs shows the English text, so it
    needs none."""
    try:
        listed = json.loads((KIT_DIR / I18N_TEXTS).read_text(encoding="utf-8"))
        texts = [(entry["component"], entry["text"]) for entry in listed if entry["component"] in components]
    except (OSError, ValueError, TypeError, KeyError) as error:
        return [f"foamy-kit's kit/{I18N_TEXTS} is unusable: {error!r}"]
    problems = []
    for catalog in sorted((plugin / "i18n").glob("*.json")):
        try:
            entries = json.loads(catalog.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            problems.append(f"i18n/{catalog.name} is not a readable JSON catalog: {error}")
            continue
        if not isinstance(entries, dict):
            problems.append(f"i18n/{catalog.name} is not a JSON object")
            continue
        for component, text in texts:
            value = entries.get(text)
            # FoamyI18n.t() shows a plural entry's "other" form, and the
            # English text when that form is missing or empty.
            plural = isinstance(value, dict)
            shown = value.get("other") if plural else value
            if not (isinstance(shown, str) and shown):
                note = ' (a plural entry needs a non-empty "other")' if plural else ""
                problems.append(
                    f'i18n/{catalog.name} lacks "{text}"{note}, which {component} hands the plugin to translate '
                    f"(kit/{I18N_TEXTS})"
                )
    return problems


def kit_problems(plugin, lock, lock_broken, allow_unsynced, mapped):
    """check.sh's kit problems for one plugin: integrity (skipped for a
    plugin without a lock under --allow-unsynced), the kit texts its
    catalogs must hold and, when `mapped` is the plugin list, whether a
    published plugin is on it."""
    problems = []
    if lock is not None or lock_broken or not allow_unsynced:
        problems += verify_plugin(plugin)
    if lock is not None:
        problems += catalog_problems(plugin, lock["components"])
    if mapped is not None:
        problems += plugin_map_problems(plugin, mapped)
    return problems


def cmd_check(args):
    status, mapped = 0, None
    versions = {}
    current = kit_version()
    if not args.lint_only:
        mapped, status = checked_plugin_map()
    for plugin in args.plugins:
        plugin = Path(plugin)
        if not (plugin / "manifest.json").is_file():
            continue
        name = plugin.resolve().name
        # A lock that names paths foamy-kit doesn't own is this plugin's
        # problem (verify_plugin reports it), not a reason to stop checking.
        try:
            lock, lock_broken = read_lock(plugin), False
        except KitError:
            lock, lock_broken = None, True
        problems = []
        if not args.lint_only:
            problems = kit_problems(plugin, lock, lock_broken, args.allow_unsynced, mapped)
            if lock and lock["version"]:
                versions.setdefault(lock["version"], []).append(name)
        findings = [] if args.no_lint else lint_plugin(plugin)
        for problem in problems:
            print(f"{name}: kit: {problem}")
        if not args.lint_only:
            for target in cargo_target_dirs(plugin):
                print(
                    f"{name}: warning: {target}/ is a cargo target dir inside the plugin; remove it and "
                    f"export CARGO_TARGET_DIR=~/.cache/foamy-native/{name} before any cargo command"
                )
        failing = [f for f in findings if not args.warn_pua or f[2] not in WARNINGS]
        for rel, line, rule, excerpt in findings:
            level = "warning: " if rule in WARNINGS and args.warn_pua else ""
            print(f"{name}/{rel}:{line}: {level}{rule}: {RULES[rule]}\n    {ascii(excerpt[:160])[1:-1]}")
        if problems or failing:
            status = 1
        elif not args.quiet:
            label = f"foamy-kit {lock['version']}" if lock else "not synced"
            print(f"{name}: OK ({label}{', with warnings' if findings else ''})")
    if len(versions) > 1:
        status = 1
        print("kit versions differ: " + "; ".join(f"{v}: {', '.join(sorted(p))}" for v, p in sorted(versions.items())))
    elif versions and current not in versions and not args.quiet:
        print(f"note: plugins are on foamy-kit {next(iter(versions))}; foamy-kit is at {current}")
    return status


def cmd_lint_text(args):
    status = 0
    for name in args.files:
        for line, rule, excerpt in lint_text(name, Path(name).read_text()):
            warning = rule in WARNINGS and args.warn_pua
            print(f"{name}:{line}: {'warning: ' if warning else ''}{rule}: {ascii(excerpt)[1:-1]}")
            if not warning:
                status = 1
    return status


def main(argv=None):
    parser = argparse.ArgumentParser(prog="foamykit")
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="copy stamped kit files into plugins")
    sync.add_argument("plugins", nargs="+")
    sync.add_argument("--components", help="comma-separated components (default: the lock's, or all)")
    sync.add_argument("--add", help="comma-separated components to add to the plugin's current set")
    sync.add_argument("--force", action="store_true", help="overwrite locally edited kit files")
    sync.add_argument("--dry-run", action="store_true")
    sync.add_argument("--no-validate", action="store_true", help="skip omarchy-plugin-validate")
    sync.set_defaults(func=cmd_sync)
    check = sub.add_parser("check", help="verify kit versions, stamps and design lint")
    check.add_argument("plugins", nargs="+")
    check.add_argument("--lint-only", action="store_true")
    check.add_argument("--no-lint", action="store_true")
    check.add_argument("--allow-unsynced", action="store_true", help="don't fail plugins without a lock")
    check.add_argument("--quiet", action="store_true")
    check.add_argument(
        "--warn-pua",
        action="store_true",
        help="report pua-literal (literal icon-font characters) as a warning instead of failing",
    )
    check.add_argument("--strict", action="store_true", help=argparse.SUPPRESS)  # the default since 0.3.4 tooling
    check.set_defaults(func=cmd_check)
    lint = sub.add_parser("lint", help="lint individual files")
    lint.add_argument("files", nargs="+")
    lint.add_argument("--warn-pua", action="store_true")
    lint.add_argument("--strict", action="store_true", help=argparse.SUPPRESS)
    lint.set_defaults(func=cmd_lint_text)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
