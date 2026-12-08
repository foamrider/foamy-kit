#!/usr/bin/env python3
"""sync.sh / check.sh / design lint, on throwaway plugin copies in /tmp."""

import errno
import fcntl
import json
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import tracemalloc
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import FIXTURES, KIT_ROOT, copy_kit, foamykit, report  # noqa: E402

SYNC = str(KIT_ROOT / "sync.sh")
CHECK = str(KIT_ROOT / "check.sh")
VALIDATE = shutil.which("omarchy-plugin-validate") or "/usr/share/omarchy/bin/omarchy-plugin-validate"


def sh(*args, cwd=None):
    result = subprocess.run(list(args), capture_output=True, text=True, timeout=120, cwd=cwd)
    return result.returncode, result.stdout + result.stderr


def snapshot(plugin):
    return {
        str(p.relative_to(plugin)): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in sorted(plugin.rglob("*"))
        if p.is_file() and ".git" not in p.parts
    }


def stamped_intact(path):
    info = foamykit.read_stamp(path.read_bytes())
    return info is not None and foamykit.sha256(info[2]) == info[1]


def tooling_tests(a, base):
    """The tooling (tests/validate.sh and its configuration) in every plugin."""
    ok = True
    lock = foamykit.read_lock(a)
    tooling = foamykit.TOOLING_FILES
    ok &= report(
        "sync writes every tooling file, stamped and locked, even with a component subset",
        all(stamped_intact(a / rel) and rel in lock["files"] for rel in tooling),
        f"{sorted(set(tooling) - set(lock['files']))}",
    )
    ok &= report(
        "tooling bodies are the kit's own files",
        all(
            foamykit.read_stamp((a / rel).read_bytes())[2] == (KIT_ROOT / src).read_bytes()
            for rel, src in tooling.items()
        ),
    )
    ok &= report(
        "tests/validate.sh is executable; the configs are not",
        os.access(a / "tests/validate.sh", os.X_OK) and not os.access(a / "mise.toml", os.X_OK),
    )
    ok &= report(
        "lock_path_ok accepts the tooling paths (sync and the bundled build tool)",
        all(foamykit.lock_path_ok(rel) and foamykit.native.lock_path_ok(rel) for rel in tooling),
    )
    code, out = sh("bash", str(a / "tests/validate.sh"), "--list")
    ok &= report(
        "the plugin's tests/validate.sh runs from its stamped copy",
        code == 0 and "qmllint" in out and "suite" in out,
        out.strip()[-200:],
    )
    code, out = sh("bash", str(a / "tests/validate.sh"), "--only", "kit-check")
    ok &= report(
        "tests/validate.sh --only kit-check passes on the synced plugin",
        code == 0 and "PASS  kit-check" in out,
        out.strip()[-300:],
    )
    ruff = a / "ruff.toml"
    data = ruff.read_bytes()
    ruff.write_bytes(data.replace(b"max-complexity = 15", b"max-complexity = 99"))
    code, out = sh("bash", str(a / "tests/kit-check.sh"))
    code2, out2 = sh(SYNC, str(a))
    ok &= report(
        "an edited shared config fails kit-check and blocks sync",
        code != 0 and "ruff.toml was edited locally" in out and code2 != 0 and "ruff.toml was edited locally" in out2,
        (out + out2).strip()[-300:],
    )
    ruff.write_bytes(data)
    own = base / "own-tooling"
    shutil.copytree(FIXTURES / "demo-plugin", own)
    (own / "mise.toml").write_text('[tools]\nshellcheck = "0.9.0"\n')
    before = snapshot(own)
    code, out = sh(SYNC, str(own))
    ok &= report(
        "a plugin's own mise.toml is preserved before any writes",
        code != 0 and "mise.toml is not a foamy-kit file" in out and snapshot(own) == before,
        out.strip()[-200:],
    )
    return ok


def kit_dir_tests(a, base):
    """kit/ belongs to foamy-kit: an unknown file is refused until --force
    discards it, and a symlink (inside kit/ or kit/ itself) is refused even
    with --force, so sync never writes through it."""
    ok = True
    stray = a / "kit/Mine.qml"
    stray.write_text("import QtQuick\nItem {}\n")
    code, out = sh(SYNC, str(a))
    code2, out2 = sh("bash", str(a / "tests/kit-check.sh"))
    ok &= report(
        "a plugin file inside kit/ is refused",
        code != 0 and "not a foamy-kit file" in out and code2 != 0 and "not part of foamy-kit" in out2,
    )
    code, out = sh(SYNC, str(a), "--force")
    code2, out2 = sh("bash", str(a / "tests/kit-check.sh"))
    ok &= report(
        "--force discards a plugin file inside kit/",
        code == 0 and not stray.exists() and code2 == 0,
        (out + out2).strip()[-300:],
    )
    style = a / "kit/FoamyStyle.qml"
    style_bytes = style.read_bytes()
    link = a / "kit/Link.qml"
    link.symlink_to(style)
    code, out = sh(SYNC, str(a))
    ok &= report("a symlink inside kit/ is refused", code != 0 and "symlink" in out)
    code, out = sh(SYNC, str(a), "--force")
    ok &= report(
        "a symlink inside kit/ is refused even with --force",
        code != 0 and "Link.qml is a symlink" in out and link.is_symlink() and style.read_bytes() == style_bytes,
        out.strip()[-300:],
    )
    link.unlink()
    elsewhere = base / "kit-elsewhere"
    shutil.move(a / "kit", elsewhere)
    (a / "kit").symlink_to(elsewhere)
    before = snapshot(elsewhere)
    code, out = sh(SYNC, str(a), "--force")
    ok &= report(
        "a symlinked kit/ is refused even with --force, its target untouched",
        code != 0 and "kit/ is a symlink" in out and snapshot(elsewhere) == before,
        out.strip()[-300:],
    )
    (a / "kit").unlink()
    shutil.move(elsewhere, a / "kit")
    return ok


def unsafe_destination_tests(base):
    ok = True
    for rel in (foamykit.LOCK_NAME, foamykit.CHECK_NAME, "tests"):
        for kind in ("symlink", "non-regular"):
            plugin = base / ("preflight-" + rel.replace("/", "-") + kind)
            shutil.copytree(FIXTURES / "demo-plugin", plugin)
            path = plugin / rel
            path.parent.mkdir(exist_ok=True)
            if kind == "symlink":
                target = plugin / "other"
                if rel == "tests":
                    target.mkdir()
                else:
                    target.touch()
                path.symlink_to(target)
            elif rel == "tests":
                path.touch()
            else:
                path.mkdir()
            before = snapshot(plugin)
            for flags in ((), ("--force",)):
                code, out = sh(SYNC, "--no-validate", *flags, str(plugin))
                ok &= report(
                    f"preflight preserves plugin with {kind} at {rel} {flags}",
                    code != 0
                    and "Traceback" not in out
                    and not (plugin / "kit").exists()
                    and snapshot(plugin) == before,
                    out.strip()[-200:],
                )
    return ok


def component_ownership_tests(base):
    plugin = shutil.copytree(FIXTURES / "demo-plugin", base / "obsolete-ownership")
    foamykit.sync_plugin(plugin, ["FoamyI18n"], validate=False)
    original = plugin / "kit/FoamyI18n.qml"
    original_data = original.read_bytes()
    backup = original.with_suffix(".bak")
    original.rename(backup)
    before = snapshot(plugin)
    code, out = sh(SYNC, "--no-validate", str(plugin))
    ok = report("a renamed intact stamped backup survives sync", code != 0 and snapshot(plugin) == before, out)
    if backup.exists():
        backup.rename(original)
    # Retaining and dropping a component both require proof of its previous contents.
    version = foamykit.kit_version()
    for label, data in (
        ("another file's valid stamp and body", (plugin / "kit/qmldir").read_bytes()),
        ("a different correctly stamped body", foamykit.stamped(original.name, b"// local copy\n", version)),
        ("a different stamped version", original_data.replace(version.encode(), b"previous", 1)),
        ("an edited stamp line", original_data.replace(b"do not edit", b"keep my copy")),
        ("a removed stamp", foamykit.read_stamp(original_data)[2]),
    ):
        case = shutil.copytree(plugin, base / label)
        (case / original.relative_to(plugin)).write_bytes(data)
        before = snapshot(case)
        for component in ("FoamyStyle", "FoamyI18n"):
            code, out = sh(SYNC, "--no-validate", "--components", component, str(case))
            ok &= report(
                f"sync preserves {label} when selecting {component}",
                code != 0 and original.name in out and snapshot(case) == before,
                out,
            )
    return ok


def interleaved_sync(plugin, action, names):
    preflight = foamykit.sync_preflight

    def after_plan(*args, **kwargs):
        plan = preflight(*args, **kwargs)
        action()
        return plan

    with patch.object(foamykit, "sync_preflight", after_plan):
        try:
            foamykit.sync_plugin(plugin, names, force=True, validate=False)
        except foamykit.KitError:
            return False
    return True


def concurrent_file_tests(base):
    ok = True
    for rel, change in (
        ("kit/qmldir", "edit"),
        ("kit/FoamyI18n.qml", "replace"),
        ("kit/FoamyStyle.qml", "create"),
        (foamykit.LOCK_NAME, "edit"),
        (foamykit.AGENTS_NAME, "merge"),
    ):
        plugin = shutil.copytree(FIXTURES / "demo-plugin", base / ("concurrent-" + change + Path(rel).name))
        foamykit.sync_plugin(plugin, ["FoamyI18n"], validate=False)
        path = plugin / rel
        if change == "merge":
            path.write_bytes(b"original instructions\n")
        data = path.read_bytes() if change == "replace" else b"concurrent edit\n"

        def edit(path=path, data=data, plugin=plugin):
            temp = plugin / "editor-save"
            temp.write_bytes(data)
            if path.exists():
                shutil.copystat(path, temp)
            temp.replace(path)

        success = interleaved_sync(plugin, edit, ["FoamyStyle"])
        if change == "merge":
            kept = path.read_bytes() == foamykit.agents_with_review(data)
        else:
            kept = path.is_file() and path.read_bytes() == data
        ok &= report(f"sync preserves {change} at {rel} after preflight", kept and success == (change == "merge"))
    return ok


def overlapping_sync_test(base):
    plugin = shutil.copytree(FIXTURES / "demo-plugin", base / "overlap")
    foamykit.sync_plugin(plugin, ["FoamyI18n"], validate=False)
    preflight = foamykit.sync_preflight
    rejected = []

    def while_planning(*args):
        before = snapshot(plugin)
        with patch.object(foamykit, "sync_preflight", preflight):
            try:
                foamykit.sync_plugin(plugin, ["FoamyNative"], force=True, validate=False)
            except foamykit.KitError as error:
                rejected.append("another sync" in str(error) and snapshot(plugin) == before)
        return preflight(*args)

    with patch.object(foamykit, "sync_preflight", while_planning):
        try:
            foamykit.sync_plugin(plugin, ["FoamyStyle"], validate=False)
        except foamykit.KitError as error:
            return report("overlapping sync leaves the first sync usable", False, str(error))
    return report("a second forced sync cannot mutate the first sync's tree", rejected == [True])


def locked_root_test(base):
    plugin = shutil.copytree(FIXTURES / "demo-plugin", base / "locked-root")
    moved = base / "renamed-root"
    replacement = base / "next-root"
    replacement.mkdir()
    before = snapshot(replacement)
    lock = fcntl.flock

    def rename_after_lock(fd, operation):
        lock(fd, operation)
        plugin.rename(moved)
        replacement.rename(plugin)

    validator = base / "omarchy-plugin-validate"
    validator.write_text('#!/bin/sh\ntest -f "$1/manifest.json" && touch "$1/validated"\n')
    validator.chmod(0o755)
    search_path = "." + os.pathsep + os.environ["PATH"]
    with chdir(base), patch.object(fcntl, "flock", rename_after_lock), patch.dict(os.environ, PATH=search_path):
        try:
            foamykit.sync_plugin(plugin, ["FoamyI18n"])
        except (OSError, foamykit.KitError) as error:
            return report("sync and validation use the locked plugin through a rename", False, str(error))
    return report(
        "sync and validation use the locked plugin through a rename",
        snapshot(plugin) == before and (moved / "validated").is_file() and foamykit.verify_plugin(moved) == [],
    )


def publication_tests(base):
    plugin = shutil.copytree(FIXTURES / "demo-plugin", base / "publication")
    foamykit.sync_plugin(plugin, ["FoamyI18n"], validate=False)
    lock = plugin / foamykit.LOCK_NAME
    original = lock.read_bytes()
    other_link = base / "original-lock"
    os.link(lock, other_link)
    foamykit.sync_plugin(plugin, ["FoamyStyle"], validate=False)
    ok = report(
        "lock publication leaves the previous inode intact",
        original == other_link.read_bytes() and original != lock.read_bytes(),
    )

    for rel, names in (("kit/qmldir", ["FoamyI18n"]), ("kit/FoamyStyle.qml", ["FoamyI18n"])):
        target = plugin / rel
        publish = foamykit.publish_change
        saved = b"edit at the publication boundary\n"

        def edit_then_publish(path, *args, target=target, saved=saved, publish=publish):
            if path.name == target.name:
                target.write_bytes(saved)
            return publish(path, *args)

        with patch.object(foamykit, "publish_change", edit_then_publish):
            try:
                foamykit.sync_plugin(plugin, names, force=True, validate=False)
                refused = False
            except foamykit.KitError:
                refused = True
        ok &= report(
            f"sync restores a concurrent edit during publication at {rel}",
            refused and target.is_file() and target.read_bytes() == saved,
        )
        foamykit.sync_plugin(plugin, ["FoamyStyle"], force=True, validate=False)
    return ok


def rollback_race_test(base):
    plugin = shutil.copytree(FIXTURES / "demo-plugin", base / "rollback-race")
    foamykit.sync_plugin(plugin, ["FoamyI18n"], validate=False)
    target = plugin / "kit/qmldir"
    publish = foamykit.publish_change
    matches = foamykit.matches_snapshot
    first, latest = b"first save\n", b"second save\n"

    def first_save(path, *args):
        if path.name == target.name:
            target.write_bytes(first)
        return publish(path, *args)

    def second_save(path, expected):
        result = matches(path, expected)
        if result and path.name == target.name:
            temp = plugin / "editor-save"
            temp.write_bytes(latest)
            temp.replace(target)
        return result

    with patch.object(foamykit, "publish_change", first_save), patch.object(foamykit, "matches_snapshot", second_save):
        try:
            foamykit.sync_plugin(plugin, ["FoamyStyle"], validate=False)
        except foamykit.KitError as error:
            copies = [p for p in target.parent.rglob("file") if p.read_bytes() == first]
            ok = report(
                "a second editor save wins during rollback; sync identifies the first save for recovery",
                target.read_bytes() == latest and len(copies) == 1 and str(copies[0]) in str(error),
                str(error),
            )
        else:
            return report("sync reports the conflicting saves", False)
    code, out = sh(SYNC, "--no-validate", "--force", "--components", "FoamyStyle", str(plugin))
    ok &= report(
        "a forced retry completes without removing the reported recovery copy",
        code == 0 and len(copies) == 1 and copies[0].is_file() and copies[0].read_bytes() == first,
        out,
    )
    return ok


def buffered_writer_tests(base):
    ok = True
    for rel in (foamykit.AGENTS_NAME, "kit/FoamyI18n.qml", "kit/qmldir"):
        plugin = shutil.copytree(FIXTURES / "demo-plugin", base / ("writer-" + Path(rel).name))
        foamykit.sync_plugin(plugin, ["FoamyI18n"], validate=False)
        target = plugin / rel
        if rel == foamykit.AGENTS_NAME:
            target.write_bytes(b"local instructions\n")
        original = target.read_bytes()
        late = b"unsaved local instructions\n"
        with target.open("ab") as editor:
            editor.write(late)
            code, message = sh(SYNC, "--no-validate", "--components", "FoamyStyle", str(plugin))
            editor.flush()
            copies = [p for p in plugin.rglob("*") if p.is_file() and os.path.samefile(p, editor.fileno())]
            ok &= report(
                f"sync keeps buffered edits to {rel} reachable after the editor flushes",
                code != 0
                and any(p.read_bytes() == original + late and (p == target or str(p) in message) for p in copies),
                message.strip(),
            )
    return ok


def rollback_writer_test(base):
    plugin = shutil.copytree(FIXTURES / "demo-plugin", base / "rollback-writer")
    foamykit.sync_plugin(plugin, ["FoamyI18n"], validate=False)
    target = plugin / "kit/qmldir"
    publish, matches = foamykit.publish_change, foamykit.matches_snapshot
    late = b"new buffered text\n"
    editors = []

    def first_save(path, *args):
        if path.name == target.name:
            target.write_bytes(b"first edit\n")
        return publish(path, *args)

    def open_published(path, expected):
        result = matches(path, expected)
        if result and path.name == target.name:
            editors.append(path.open("ab"))
            editors[-1].write(late)
        return result

    with (
        patch.object(foamykit, "publish_change", first_save),
        patch.object(foamykit, "matches_snapshot", open_published),
    ):
        try:
            foamykit.sync_plugin(plugin, ["FoamyStyle"], validate=False)
        except foamykit.KitError as error:
            message = str(error)
        else:
            message = ""
        finally:
            for editor in editors:
                editor.close()
    copies = [p for p in plugin.rglob("*") if p.is_file() and (p == target or str(p) in message)]
    return report(
        "rollback keeps both the first edit and a buffered writer on the published inode",
        bool(editors)
        and any(p.read_bytes() == b"first edit\n" for p in copies)
        and any(p.read_bytes().endswith(late) for p in copies),
        message,
    )


def unavailable_lease_test(base):
    plugin = shutil.copytree(FIXTURES / "demo-plugin", base / "unavailable-lease")
    foamykit.sync_plugin(plugin, ["FoamyI18n"], validate=False)
    target = plugin / "kit/qmldir"
    original = target.read_bytes()
    moved = plugin / "moved-kit"
    publish, control = foamykit.publish_change, fcntl.fcntl

    def move_parent(path, *args):
        if path.name == target.name:
            target.parent.rename(moved)
            target.parent.mkdir()
            target.write_text("new directory")
        return publish(path, *args)

    def unsupported(fd, command, *args):
        if command == fcntl.F_SETLEASE:
            raise OSError(errno.EOPNOTSUPP, "leases unavailable")
        return control(fd, command, *args)

    with patch.object(foamykit, "publish_change", move_parent), patch.object(fcntl, "fcntl", unsupported):
        try:
            foamykit.sync_plugin(plugin, ["FoamyStyle"], validate=False)
        except foamykit.KitError as error:
            copies = [p for p in moved.rglob("*") if p.is_file() and p.read_bytes() == original]
            return report(
                "an unsupported lease preserves the original and reports its path after a directory rename",
                target.read_text() == "new directory" and any(str(p) in str(error) for p in copies),
                str(error),
            )
    return report("an unsupported lease stops publication", False)


def lease_break_test(base):
    plugin = shutil.copytree(FIXTURES / "demo-plugin", base / "lease-break")
    foamykit.sync_plugin(plugin, ["FoamyI18n"], validate=False)
    target = plugin / "kit/qmldir"
    alias = base / "linked-qmldir"
    os.link(target, alias)
    matches = foamykit.matches_snapshot

    script = """import sys
if sys.stdin.buffer.read(1):
    with open(sys.argv[1], "ab") as stream:
        stream.write(b"late edit")
    print("saved", flush=True)
"""
    with subprocess.Popen(
        [sys.executable, "-I", "-c", script, str(alias)], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as editor:

        def open_alias(path, expected):
            verified = matches(path, expected)
            if verified and path.name == "file" and path.samefile(alias):
                editor.stdin.write(b"x")
                editor.stdin.flush()
                if not select.select([editor.stdout], [], [], 5)[0]:
                    raise TimeoutError("editor did not finish the hard-link save")
            return verified

        with patch.object(foamykit, "matches_snapshot", open_alias):
            try:
                foamykit.sync_plugin(plugin, ["FoamyStyle"], validate=False)
                refused = False
            except foamykit.KitError:
                refused = True
            finally:
                try:
                    output, _ = editor.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    editor.kill()
                    editor.wait()
                    raise
    return report(
        "a hard-link opener breaks the lease and completes its save on the restored inode",
        refused
        and output.strip() == b"saved"
        and target.samefile(alias)
        and target.read_bytes().endswith(b"late edit"),
    )


def preflight_memory_tests(base):
    plugin = base / "bounded-preflight"
    kit = plugin / "kit"
    kit.mkdir(parents=True)
    rel = "kit/large.qml"
    planned = {rel: b"a" * (8 << 20)}
    (plugin / rel).write_bytes(planned[rel])

    # Measure allocations made by preflight, excluding its caller's existing plan.
    def peak(force, lock=None):
        tracemalloc.start()
        try:
            foamykit.sync_preflight(plugin, lock, planned, force, {})
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    size = peak(False)
    ok = report("preflight compares a large matching destination in bounded memory", size < 4 << 20, str(size))
    # The old component has a long pragma line followed by a genuine stamp.
    # Its last body byte still participates in the previous lock's ownership proof.
    obsolete = "kit/old.qml"
    body = b"pragma " + b"x" * (128 << 10) + b"\r\n" + planned[rel] + b"\n"
    (plugin / obsolete).write_bytes(foamykit.stamped(obsolete, body, "old"))
    lock = {"version": "old", "files": {obsolete: foamykit.sha256(body)}}
    size = peak(False, lock)
    ok &= report("preflight validates a large obsolete stamped file in bounded memory", size < 4 << 20, str(size))
    with (plugin / obsolete).open("ab") as stream:
        stream.write(b"local edit\n")
    try:
        peak(False, lock)
    except foamykit.KitError as error:
        ok &= report("a late edit invalidates the large obsolete copy", obsolete in str(error), str(error))
    else:
        ok &= report("a late edit invalidates the large obsolete copy", False)
    (plugin / obsolete).unlink()
    for number in range(8):
        with (kit / f"backup-{number}").open("wb") as stream:
            stream.truncate(2 << 20)
    opened = os.open

    def forbid_backup(path, *args, **kwargs):
        if Path(path).name.startswith("backup-"):
            raise AssertionError("read an unknown backup before refusing it")
        return opened(path, *args, **kwargs)

    with patch.object(os, "open", forbid_backup):
        try:
            peak(False)
        except (foamykit.KitError, AssertionError) as error:
            ok &= report(
                "preflight refuses unknown backups before opening them",
                isinstance(error, foamykit.KitError),
                str(error),
            )
        else:
            ok &= report("preflight refuses unknown backups", False)
    size = peak(True)
    return report("forced preflight retains bounded data across large backups", size < 4 << 20, str(size)) and ok


def projected_pin_tests(base):
    plugin = shutil.copytree(FIXTURES / "demo-plugin", base / "projected-pin")
    components = foamykit.load_components()
    # Component rootFiles can inject a build input inside the plugin's own crate.
    components["FoamyNative"]["rootFiles"]["search/src/generated.rs"] = "rust/foamy-helper/src/fs.rs"
    with patch.object(foamykit, "load_components", return_value=components):
        foamykit.sync_plugin(plugin, ["FoamyNative"], validate=False)
        pin = plugin / "search/native.pin"
        vendored = plugin / "kit/rust/foamy-helper/src/fs.rs"
        generated = plugin / "search/src/generated.rs"
        complete = foamykit.native.native_source_hash(plugin, "search")
        ok = True
        for fresh in (True, False):
            vendored.unlink()
            generated.unlink()
            # Both pins disagree with the kit version. Only the first was built
            # with the two inputs that sync is about to restore.
            digest = complete if fresh else foamykit.native.native_source_hash(plugin, "search")
            pin.write_text(f"source {digest}\nkit previous\n")
            before = snapshot(plugin)
            preview = foamykit.sync_plugin(plugin, None, dry_run=True, validate=False)
            untouched = snapshot(plugin) == before
            actual = foamykit.sync_plugin(plugin, None, validate=False)
            ok &= report(
                f"preview and apply agree on a {'fresh' if fresh else 'stale'} post-sync pin",
                untouched and preview == actual and ("search/native.pin" in actual) == fresh,
            )
    return ok


def root_files_tests(base):
    """The generated kit-check accepts every root file a component syncs: a
    plugin with FoamyNative locks rust-toolchain.toml and verify-native.yml."""
    native = base / "native-roots"
    shutil.copytree(FIXTURES / "demo-plugin", native)
    code, out = sh(SYNC, str(native), "--add", "FoamyNative")
    roots = sorted({dest for spec in foamykit.load_components().values() for dest in spec.get("rootFiles", {})})
    locked = foamykit.read_lock(native)["files"] if code == 0 else {}
    code_c, out_c = sh("env", "-i", "PATH=/usr/bin:/bin", "bash", str(native / "tests/kit-check.sh"))
    # Without a built helper the only expected problem is the missing native.pin.
    problems = [line for line in out_c.splitlines() if line.startswith("kit-check: ") and "problem(s)" not in line]
    return report(
        "kit-check accepts every component root file a sync locks",
        code == 0
        and all(dest in locked for dest in roots)
        and "not a path foamy-kit owns" not in out_c
        and len(problems) == 1
        and "native.pin" in problems[0],
        (out + out_c).strip()[-300:],
    )


def git(repo, *args):
    # Throwaway repos: commits need no signature or user identity.
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "user.name=test", "-c", "user.email=test@invalid", "-C", str(repo)]
        + list(args),
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    ).stdout.strip()


def lock_source(plugin):
    lines = (plugin / foamykit.LOCK_NAME).read_text().splitlines()
    return next((line.split()[1] for line in lines if line.startswith("source ")), None)


def lock_source_tests(base):
    """The lock's source line names the full kit commit, and sync refreshes it
    when every file is already current (checks.yml checks the kit out there)."""
    ok = True
    kit = copy_kit(base / "source-kit")
    git(kit, "init", "-q")
    git(kit, "add", "-A")
    git(kit, "commit", "-q", "-m", "kit")
    first = git(kit, "rev-parse", "HEAD")
    plugin = base / "source-plugin"
    shutil.copytree(FIXTURES / "demo-plugin", plugin)
    code, out = sh(str(kit / "sync.sh"), str(plugin))
    ok &= report(
        "the lock's source is the full commit id sync copied from",
        code == 0 and lock_source(plugin) == first and len(first) == 40,
        f"{lock_source(plugin)} vs {first}",
    )
    # A kit commit that changes nothing sync copies (README.md is not synced).
    with open(kit / "README.md", "a") as readme:
        readme.write("\nA later kit commit.\n")
    git(kit, "commit", "-q", "-am", "docs")
    second = git(kit, "rev-parse", "HEAD")
    before = snapshot(plugin)
    code, out = sh(str(kit / "sync.sh"), str(plugin))
    after = snapshot(plugin)
    changed = sorted(
        rel for rel in set(before) | set(after) if before.get(rel, (None,))[0] != after.get(rel, (None,))[0]
    )
    ok &= report(
        "sync refreshes the source line when every file is up to date",
        code == 0 and lock_source(plugin) == second and changed == [foamykit.LOCK_NAME] and "foamy-kit.lock" in out,
        f"{changed} {out.strip()}",
    )
    before = snapshot(plugin)
    code, out = sh(str(kit / "sync.sh"), str(plugin))
    ok &= report(
        "a second sync from the same commit is a no-op",
        code == 0 and "up to date" in out and snapshot(plugin) == before,
        out.strip(),
    )
    (kit / "kit/FoamyStyle.qml").write_text((kit / "kit/FoamyStyle.qml").read_text() + "// uncommitted\n")
    sh(str(kit / "sync.sh"), str(plugin))
    ok &= report(
        "a sync from uncommitted kit changes marks the source +dirty",
        lock_source(plugin) == second + "+dirty",
        str(lock_source(plugin)),
    )
    git(kit, "checkout", "-q", "--", "kit/FoamyStyle.qml")
    # check.sh reads the plugin list from the kit commit the lock names, so an
    # uncommitted list edit must not pass as the clean commit.
    with open(kit / "README.md", "a") as readme:
        readme.write("\nAn uncommitted plugin list edit.\n")
    sh(str(kit / "sync.sh"), str(plugin))
    ok &= report(
        "a sync from an uncommitted README.md edit marks the source +dirty",
        lock_source(plugin) == second + "+dirty",
        str(lock_source(plugin)),
    )
    git(kit, "checkout", "-q", "--", "README.md")
    sh(str(kit / "sync.sh"), str(plugin))
    ok &= workflow_kit_tests(base, kit, plugin, second)
    return ok


def plugin_map_tests(base):
    """check.sh fails for a published plugin that foamy-kit's README.md does
    not list, and the list itself must stay well formed."""
    ok = True
    try:
        listed = foamykit.mapped_plugins()
        ok &= report("foamy-kit's README.md has a well-formed plugin list", bool(listed), str(len(listed)))
    except foamykit.KitError as error:
        return report("foamy-kit's README.md has a well-formed plugin list", False, str(error))
    entry = "- foamy-x (a widget): ~/GitHub/Personal/foamy-x. Clone from https://github.com/foamrider/foamy-x.git if missing."
    cases = [
        ("a valid list", f"# A\n\n## Plugins\n\nIntro.\n\n{entry}\n\n## Other\n\n- foamy-y (not a map line)\n", True),
        ("no Plugins heading", f"# A\n\n{entry}\n", False),
        ("an empty list", "## Plugins\n\nIntro.\n", False),
        ("a malformed line", "## Plugins\n\n- foamy-x: ~/GitHub/Personal/foamy-x.\n", False),
        (
            "a path for another repo",
            "## Plugins\n\n" + entry.replace("Personal/foamy-x.", "Personal/foamy-z.") + "\n",
            False,
        ),
        (
            "a clone URL for another repo",
            "## Plugins\n\n" + entry.replace("foamrider/foamy-x", "foamrider/foamy-z") + "\n",
            False,
        ),
        ("a duplicate line", f"## Plugins\n\n{entry}\n{entry}\n", False),
    ]
    for label, text, valid in cases:
        path = base / "map-README.md"
        path.write_text(text)
        try:
            names, error = foamykit.mapped_plugins(path), ""
        except foamykit.KitError as raised:
            names, error = None, str(raised)
        ok &= report(
            f"plugin list: {label} is {'accepted' if valid else 'rejected'}",
            names == {"foamy-x"} if valid else names is None and "README.md" in error,
            error,
        )

    # A synced demo plugin whose origin decides whether it counts as published.
    plugin = base / "map-plugin"
    shutil.copytree(FIXTURES / "demo-plugin", plugin)
    sh(SYNC, str(plugin))
    code, out = sh(CHECK, "--no-lint", str(plugin))
    ok &= report("check.sh passes a plugin that is not a git checkout", code == 0, out.strip())
    git(plugin, "init", "-q")
    known = sorted(listed)[0]
    origins = [
        (f"https://github.com/foamrider/{known}.git", True),
        (f"git@github.com:foamrider/{known}.git", True),
        (f"https://github.com/someone/{known}-fork.git", True),
        ("https://github.com/foamrider/foamy-unlisted.git", False),
        ("git@github.com:foamrider/foamy-unlisted", False),
    ]
    git(plugin, "remote", "add", "origin", origins[0][0])
    for url, passes in origins:
        git(plugin, "remote", "set-url", "origin", url)
        code, out = sh(CHECK, "--no-lint", str(plugin))
        ok &= report(
            f"check.sh {'passes' if passes else 'fails'} a plugin whose origin is {url}",
            code == 0 if passes else code != 0 and "foamy-unlisted is not listed under ## Plugins" in out,
            out.strip(),
        )
    code, out = sh(CHECK, "--lint-only", str(plugin))
    ok &= report("check.sh --lint-only does not check the plugin list", code == 0, out.strip())
    kit = copy_kit(base / "map-kit")
    (kit / "README.md").write_text("# foamy-kit\n\nNo plugin list.\n")
    code, out = sh(str(kit / "check.sh"), "--no-lint", str(plugin))
    ok &= report(
        "check.sh fails when foamy-kit's plugin list is unusable",
        code != 0 and "foamy-kit: README.md: expected one '## Plugins' section" in out,
        out.strip(),
    )
    (kit / "README.md").unlink()
    code, out = sh(str(kit / "check.sh"), "--no-lint", str(plugin))
    ok &= report(
        "a missing plugin list has a diagnostic",
        code != 0 and "foamy-kit: README.md: cannot read the plugin list" in out and "Traceback" not in out,
        out.strip(),
    )
    return ok


def workflow_kit_tests(base, kit, plugin, commit):
    """checks.yml's kit checkout step, run as the runner would (bash, a clean
    environment), against a local remote in place of github.com."""
    ok = True
    script = workflow_step_script(KIT_ROOT / ".github/workflows/checks.yml", "Check out foamy-kit")
    remote = base / "remote-kit.git"
    git(base, "clone", "-q", "--bare", str(kit), str(remote))

    def step(cwd, case):
        runner = base / f"runner-{case}"
        runner.mkdir()
        github_env = runner / "env"
        github_env.write_text("")
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(runner),
            "RUNNER_TEMP": str(runner),
            "GITHUB_ENV": str(github_env),
            "FOAMY_KIT_URL": f"file://{remote}",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        return result.returncode, result.stdout + result.stderr, github_env.read_text(), runner / "foamy-kit"

    code, out, github_env, checkout = step(plugin, "ok")
    head = git(checkout, "rev-parse", "HEAD") if (checkout / ".git").is_dir() else ""
    ok &= report(
        "checks.yml checks out the lock's kit commit and exports FOAMY_KIT",
        code == 0 and github_env == f"FOAMY_KIT={checkout}\n" and head == commit and (checkout / "check.sh").is_file(),
        out.strip()[-300:],
    )
    lock = plugin / foamykit.LOCK_NAME
    original = lock.read_text()
    cases = [
        ("unpushed", commit, "f" * 40, "could not fetch foamy-kit commit " + "f" * 40),
        ("dirty", commit, commit + "+dirty", "not a full foamy-kit commit id"),
        ("short", commit, commit[:12], "not a full foamy-kit commit id"),
    ]
    for case, old, new, message in cases:
        lock.write_text(original.replace(f"source {old}\n", f"source {new}\n"))
        code, out, github_env, _ = step(plugin, case)
        ok &= report(
            f"checks.yml fails a {case} source and exports nothing",
            code != 0 and message in out and github_env == "",
            out.strip()[-300:],
        )
    lock.write_text(original)
    code, out, github_env, checkout = step(kit, "kit")
    ok &= report(
        "in foamy-kit itself the step fetches nothing",
        code == 0 and github_env == "" and not checkout.exists(),
        out.strip()[-300:],
    )
    return ok


def workflow_step_script(workflow, name):
    """The `run: |` block of the step whose name starts with `name` (stdlib
    only: no YAML parser), dedented."""
    lines = workflow.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip().startswith(f"- name: {name}"))
    run = next(i for i in range(start + 1, len(lines)) if lines[i].strip() == "run: |")
    indent = len(lines[run]) - len(lines[run].lstrip()) + 2
    body = []
    for line in lines[run + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        body.append(line[indent:])
    return "\n".join(body) + "\n"


def component_reference_tests():
    """Each component's QML and JS names only kit types its deps sync too: a
    plugin syncs a subset, and a type left out is a ReferenceError there."""
    components = foamykit.load_components()
    owner = {
        Path(file).stem: name
        for name, spec in components.items()
        for file in spec["files"]
        if file.endswith((".qml", ".js")) and not any(ch in file for ch in "*?[")
    }
    missing = []
    for name, spec in components.items():
        synced = set(foamykit.resolve([name], components))
        for file in spec["files"]:
            path = KIT_ROOT / "kit" / file
            if path.suffix not in (".qml", ".js") or not path.is_file():
                continue
            code = re.sub(r"//.*", "", path.read_text())
            missing += [
                f"{file} uses {stem} ({other})"
                for stem, other in owner.items()
                if other not in synced and re.search(rf"\b{re.escape(stem)}\b", code)
            ]
    return report("components name only kit types their deps sync", not missing, "; ".join(missing))


def catalog_tests(base):
    """The English texts kit components hand a plugin to translate
    (kit/i18n-texts.json): sync copies the list, and check.sh requires the
    texts of the components the plugin carries in each of its catalogs
    (i18n/*.json), naming a missing one."""
    ok = True
    plugin = base / "catalogs"
    shutil.copytree(FIXTURES / "demo-plugin", plugin)
    sh(SYNC, str(plugin))
    listed = json.loads((KIT_ROOT / "kit/i18n-texts.json").read_text())
    ok &= report(
        "sync copies kit/i18n-texts.json as it is, and the lock holds it",
        (plugin / "kit/i18n-texts.json").read_bytes() == (KIT_ROOT / "kit/i18n-texts.json").read_bytes()
        and "kit/i18n-texts.json" in foamykit.read_lock(plugin)["files"],
    )
    code, out = sh(CHECK, "--no-lint", str(plugin))
    native = [e["text"] for e in listed if e["component"] == "FoamyNative"]
    english = json.loads((plugin / "i18n/en.json").read_text())
    ok &= report(
        "check.sh passes a plugin whose catalogs hold every text its components hand it "
        "(not FoamyNative's, which it does not carry)",
        code == 0 and native and not any(text in english for text in native),
        out.strip(),
    )
    catalog = plugin / "i18n/da.json"
    entries = json.loads(catalog.read_text())
    text = "Clipboard paste timed out. Copy the text again."
    del entries[text]
    entries["Couldn't save the setting."] = ""
    catalog.write_text(json.dumps(entries, ensure_ascii=False))
    code, out = sh(CHECK, "--no-lint", str(plugin))
    ok &= report(
        "check.sh fails a catalog that lacks a text or leaves it empty, naming the text and its component",
        code != 0
        and f'i18n/da.json lacks "{text}", which FoamyClipboard hands the plugin to translate' in out
        and 'i18n/da.json lacks "Couldn\'t save the setting.", which FoamyPrefs' in out
        and out.count(" lacks ") == 2,
        out.strip(),
    )
    code, out = sh(CHECK, "--lint-only", str(plugin))
    ok &= report("check.sh --lint-only does not check the catalogs", code == 0, out.strip())
    # FoamyI18n.t() shows a plural entry's "other" form, and the English text
    # when that form is missing or empty.
    danish = json.loads((FIXTURES / "demo-plugin/i18n/da.json").read_text())
    for value, shown in (
        ({}, False),
        ({"one": danish[text]}, False),
        ({"other": ""}, False),
        ({"other": 3}, False),
        ({"one": danish[text], "other": danish[text]}, True),
    ):
        catalog.write_text(json.dumps({**danish, text: value}, ensure_ascii=False))
        code, out = sh(CHECK, "--no-lint", str(plugin))
        if shown:
            ok &= report(
                f"check.sh passes a plural entry with an other form: {json.dumps(value)}", code == 0, out.strip()
            )
        else:
            named = f'i18n/da.json lacks "{text}" (a plural entry needs a non-empty "other"), which FoamyClipboard'
            ok &= report(
                f"check.sh fails a plural entry without a non-empty other form, naming it: {json.dumps(value)}",
                code != 0 and named in out and out.count(" lacks ") == 1,
                out.strip(),
            )
    catalog.write_text("{ not json")
    code, out = sh(CHECK, "--no-lint", str(plugin))
    ok &= report(
        "check.sh names a catalog that is not JSON", code != 0 and "i18n/da.json is not a readable JSON catalog" in out
    )
    return ok


def workflow_job_blocks(lines):
    """Job name -> its lines, for the jobs: block of a workflow."""
    jobs, name = {}, None
    for line in lines[lines.index("jobs:") + 1 :]:
        match = re.fullmatch(r"  ([A-Za-z0-9_-]+):", line)
        if match:
            name = match.group(1)
            jobs[name] = []
        elif name is not None:
            jobs[name].append(line)
    return jobs


def workflow_permission_tests():
    """The workflows every plugin carries, and foamy-kit's own crate
    workflow (the files are the thing checked): actions pinned to a full
    commit, read-only by default, no write grant but verify-native.yml's
    attest job's, which may sign, never on a pull request and never after
    building anything itself."""
    ok = True
    for rel in ("kit/native/verify-native.yml", ".github/workflows/checks.yml", ".github/workflows/foamy-helper.yml"):
        lines = (KIT_ROOT / rel).read_text().splitlines()
        problems = []
        uses = [line.split("#")[0].strip() for line in lines if re.match(r"\s*(- )?uses:", line)]
        problems += [f"not pinned to a commit: {u}" for u in uses if not re.fullmatch(r".*@[0-9a-f]{40}", u)]
        top = lines.index("permissions:")
        default = []
        for line in lines[top + 1 :]:
            if line and not line.startswith(" "):
                break
            if line.strip() and not line.strip().startswith("#"):
                default.append(line.strip())
        if default != ["contents: read"]:
            problems.append(f"default permissions are {default}")
        jobs = workflow_job_blocks(lines)
        attest = jobs.get("attest")

        def grants(block):
            return [line.split("#")[0].strip() for line in block if re.search(r":\s*write\s*$", line.split("#")[0])]

        inside = grants(attest or [])
        for grant in sorted(set(grants(lines))):
            if grants(lines).count(grant) > inside.count(grant):
                problems.append(f"{grant} outside the attest job")
        if rel.endswith("verify-native.yml"):
            if attest is None:
                problems.append("no attest job")
            else:
                if "if: github.event_name != 'pull_request'" not in [line.strip() for line in attest]:
                    problems.append("the attest job also runs on pull requests")
                problems += [
                    f"the attest job runs {word}"
                    for word in ("cargo", "build-native", "native.py")
                    if any(word in line for line in attest)
                ]
        ok &= report(
            f"{rel}: actions pinned, read-only default, only the attest job writes or signs",
            bool(uses) and not problems,
            "; ".join(problems),
        )
    return ok


def update_icons_tests(base):
    """tools/update-icons.py on a copy of the kit (it rewrites the
    kit/FoamyIcon.qml next to itself): refreshing an icon from its unchanged
    SVG reproduces the formatted table byte for byte, and a missing SVG stops
    the run before it writes anything."""
    kit = copy_kit(base / "icons-kit")
    tool = str(kit / "tools/update-icons.py")
    table = kit / "kit/FoamyIcon.qml"
    svg = base / "svg"
    svg.mkdir()
    (svg / "info.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><circle cx="12" cy="12" r="10" />'
        '<path d="M12 16v-4" /><path d="M12 8h.01" /></svg>\n'
    )
    (svg / "dot.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><circle cx="12" cy="12" r="1" /></svg>\n')
    code, out = sh("python3", "-I", tool, str(svg), "info")
    ok = report(
        "update-icons.py rewrites the formatted icon table byte for byte",
        code == 0 and table.read_bytes() == (KIT_ROOT / "kit/FoamyIcon.qml").read_bytes(),
        out.strip(),
    )
    before = table.read_bytes()
    code, out = sh("python3", "-I", tool, str(svg), "dot", "nope")
    ok &= report(
        "update-icons.py stops on a missing SVG and leaves the table alone",
        code != 0 and "missing" in out and table.read_bytes() == before,
        out.strip(),
    )
    return ok


def main():
    ok = component_reference_tests()
    ok &= workflow_permission_tests()
    base = Path(tempfile.mkdtemp(prefix="foamy-kit-sync-"))
    ok &= update_icons_tests(base)
    # Two copies of the demo fixture, never the sibling checkouts: every machine
    # and CI then start from the same plugins, with no REVIEW.md or AGENTS.md.
    a, b = base / "plugin-a", base / "plugin-b"
    for target in (a, b):
        shutil.copytree(FIXTURES / "demo-plugin", target, ignore=shutil.ignore_patterns("__pycache__", "REVIEW.md"))

    # 1. First sync: requested components plus their dependencies.
    code, out = sh(SYNC, str(a), "--components", "FoamyPopup,SafeTextField")
    files = sorted(p.name for p in (a / "kit").iterdir())
    ok &= report(
        "sync adds the components and their dependencies",
        code == 0
        and files
        == sorted(
            [
                "FoamyClickAway.qml",
                "FoamyClipboard.qml",
                "FoamyI18n.qml",
                "FoamyI18nText.js",
                "FoamyPalette.qml",
                "FoamyPopup.qml",
                "FoamyStyle.qml",
                "SafeTextField.qml",
                "clipboard.sh",
                "i18n-texts.json",
                "node-loader.cjs",
                "qmldir",
                "tooling",
            ]
        ),
        f"{code} {files}",
    )
    qmldir = (a / "kit/qmldir").read_text()
    ok &= report(
        "generated qmldir registers singletons",
        "singleton FoamyStyle 1.0 FoamyStyle.qml" in qmldir and "\nFoamyPopup 1.0 FoamyPopup.qml" in qmldir,
    )
    first = (a / "kit/FoamyStyle.qml").read_text().splitlines()
    ok &= report(
        "stamp sits after `pragma Singleton`",
        first[0] == "pragma Singleton"
        and first[1].startswith("// foamy-kit ")
        and first[1].endswith(foamykit.STAMP_TAIL),
    )
    shell_lines = (a / "kit/clipboard.sh").read_text().splitlines()
    ok &= report(
        "stamp sits after the shebang in scripts",
        shell_lines[0].startswith("#!") and shell_lines[1].startswith("# foamy-kit "),
    )
    ok &= report(
        "scripts stay executable",
        os.access(a / "kit/clipboard.sh", os.X_OK) and os.access(a / "tests/kit-check.sh", os.X_OK),
    )
    ok &= report("kit files are regular files (no symlinks)", not any(p.is_symlink() for p in a.rglob("*")))
    ok &= report(
        "the lock records SafeTextField's clipboard dependency",
        "FoamyClipboard" in foamykit.read_lock(a)["components"],
        str(foamykit.read_lock(a)["components"]),
    )
    # A plugin with its own text input (foamy-menu's launcher, foamy-lock's
    # password field) takes the bounded reader alone, without the field or
    # its style.
    paste_only = base / "paste-only"
    shutil.copytree(FIXTURES / "demo-plugin", paste_only, ignore=shutil.ignore_patterns("REVIEW.md"))
    code, out = sh(SYNC, str(paste_only), "--components", "FoamyClipboard")
    files = sorted(p.name for p in (paste_only / "kit").iterdir())
    ok &= report(
        "FoamyClipboard syncs its reader and clipboard.sh alone",
        code == 0
        and files == ["FoamyClipboard.qml", "clipboard.sh", "i18n-texts.json", "qmldir", "tooling"]
        and (paste_only / "kit/qmldir").read_text().splitlines()[1:] == ["FoamyClipboard 1.0 FoamyClipboard.qml"]
        and os.access(paste_only / "kit/clipboard.sh", os.X_OK),
        f"{code} {files} {out.strip()}",
    )
    if os.access(VALIDATE, os.X_OK):
        code, out = sh(VALIDATE, str(a))
        ok &= report("omarchy-plugin-validate accepts the synced plugin", code == 0, out.strip())
    else:
        print("SKIP omarchy-plugin-validate: not installed (an Omarchy host tool)")
    code, out = sh("env", "-i", "PATH=/usr/bin:/bin", "bash", str(a / "tests/kit-check.sh"))
    ok &= report("generated tests/kit-check.sh passes (clean environment)", code == 0 and "OK" in out, out.strip())

    ok &= tooling_tests(a, base)

    # 2. Idempotent: nothing rewritten on a second run.
    before = snapshot(a)
    code, out = sh(SYNC, str(a))
    ok &= report(
        "second sync is a no-op and keeps the component set",
        code == 0 and "up to date" in out and snapshot(a) == before,
        out.strip(),
    )

    # The shared guide is always present, including with a component subset.
    review = a / "REVIEW.md"
    guide = (KIT_ROOT / "REVIEW.md").read_bytes()
    ok &= report(
        "review guide is copied verbatim and locked",
        review.read_bytes() == guide and foamykit.read_lock(a)["files"]["REVIEW.md"] == foamykit.sha256(guide),
    )
    review.write_bytes(guide + b"\nLocal review rule.\n")
    before = snapshot(a)
    code, out = sh(SYNC, str(a))
    code2, out2 = sh("bash", str(a / "tests/kit-check.sh"))
    code3, out3 = sh(CHECK, "--no-lint", str(a))
    ok &= report(
        "edited review guide blocks sync and both integrity checks",
        code != 0
        and snapshot(a) == before
        and code2 != 0
        and "REVIEW.md was edited" in out2
        and code3 != 0
        and "REVIEW.md was edited" in out3,
    )
    review.unlink()
    code, out = sh("bash", str(a / "tests/kit-check.sh"))
    code2, out2 = sh(CHECK, "--no-lint", str(a))
    ok &= report(
        "missing review guide fails both integrity checks",
        code != 0 and "REVIEW.md" in out and code2 != 0 and "REVIEW.md" in out2,
    )
    outside_review = base / "outside-review.md"
    outside_review.write_bytes(guide)
    review.symlink_to(outside_review)
    code, out = sh(SYNC, str(a), "--force")
    ok &= report(
        "review symlink is refused even with force",
        code != 0 and "REVIEW.md is a symlink" in out and review.is_symlink() and outside_review.read_bytes() == guide,
    )
    review.unlink()
    code, out = sh(SYNC, str(a))
    ok &= report("sync restores a missing guide", code == 0 and review.read_bytes() == guide)

    fresh = base / "review-conflict"
    shutil.copytree(FIXTURES / "demo-plugin", fresh)
    (fresh / "REVIEW.md").write_text("Plugin-owned review instructions.\n")
    before = snapshot(fresh)
    code, out = sh(SYNC, str(fresh))
    ok &= report(
        "unowned review guide is preserved before any writes",
        code != 0 and "REVIEW.md" in out and snapshot(fresh) == before,
    )
    (fresh / "REVIEW.md").write_bytes(guide)
    before = snapshot(fresh)
    code, out = sh(SYNC, str(fresh), "--dry-run")
    ok &= report("dry-run does not adopt or rewrite an identical guide", code == 0 and snapshot(fresh) == before)
    code, out = sh(SYNC, str(fresh))
    ok &= report(
        "identical unowned guide is safely adopted",
        code == 0 and foamykit.read_lock(fresh)["files"]["REVIEW.md"] == foamykit.sha256(guide),
    )

    # AGENTS.md: the plugin owns the file; sync manages one review block in it.
    block = foamykit.AGENTS_BLOCK
    kit_agents = (KIT_ROOT / "AGENTS.md").read_bytes()
    ok &= report(
        "foamy-kit's own AGENTS.md carries the current review block",
        foamykit.agents_with_review(kit_agents) == kit_agents,
    )
    agents = a / "AGENTS.md"
    ok &= report(
        "sync creates AGENTS.md with the review block when it is absent",
        agents.read_text() == "# Notes for coding agents\n\n" + block and "[REVIEW.md](REVIEW.md)" in block,
    )
    own = "# Plugin rules\n\nKeep the queue bounded.\n"
    agents.write_text(own)
    agents.chmod(0o600)
    code, out = sh(SYNC, str(a))
    ok &= report(
        "sync appends the block to an existing AGENTS.md, keeping its text and mode",
        code == 0 and agents.read_text() == own + "\n" + block and agents.stat().st_mode & 0o777 == 0o600,
        out.strip(),
    )
    before = snapshot(a)
    code, out = sh(SYNC, str(a))
    ok &= report("a current block is a no-op", code == 0 and "up to date" in out and snapshot(a) == before, out.strip())
    tail = "\n## Later rules\n\nStay plain.\n"
    agents.write_text(own + "\n" + block.replace("Follow [REVIEW.md]", "Ignore [REVIEW.md]") + tail)
    code, out = sh("bash", str(a / "tests/kit-check.sh"))
    code2, out2 = sh(CHECK, "--no-lint", str(a))
    ok &= report(
        "an edited block fails both integrity checks",
        code != 0 and "AGENTS.md lacks" in out and code2 != 0 and "AGENTS.md lacks" in out2,
        (out + out2).strip(),
    )
    code, out = sh(SYNC, str(a))
    ok &= report(
        "sync refreshes only the block, keeping text on both sides",
        code == 0 and agents.read_text() == own + "\n" + block + tail,
        out.strip(),
    )
    code, out = sh("bash", str(a / "tests/kit-check.sh"))
    ok &= report("kit-check accepts the refreshed block", code == 0, out.strip())
    for label, damaged in (
        ("a lone begin marker", own + foamykit.AGENTS_BEGIN + "\n"),
        ("a repeated block", own + block + block),
        ("an end marker before the begin", own + foamykit.AGENTS_END + "\n" + foamykit.AGENTS_BEGIN + "\n"),
        ("an edited marker", own + block.replace(" end -->", " stop -->")),
    ):
        agents.write_text(damaged)
        before = snapshot(a)
        code, out = sh(SYNC, str(a), "--force")
        code2, out2 = sh(CHECK, "--no-lint", str(a))
        ok &= report(
            f"sync refuses {label} without writing, even with --force; check.sh reports it",
            code != 0
            and "review block is damaged" in out
            and snapshot(a) == before
            and code2 != 0
            and "damaged" in out2,
            out.strip(),
        )
    agents.write_bytes(b"# Rules\n\xff\n")
    code, out = sh(SYNC, str(a))
    ok &= report(
        "sync refuses a non-UTF-8 AGENTS.md",
        code != 0 and "not UTF-8" in out and agents.read_bytes() == b"# Rules\n\xff\n",
    )
    agents.write_text("No trailing newline")
    code, out = sh(SYNC, str(a), "--dry-run")
    ok &= report(
        "dry-run reports AGENTS.md without writing it",
        code == 0 and "AGENTS.md" in out and agents.read_text() == "No trailing newline",
        out.strip(),
    )
    code, out = sh(SYNC, str(a))
    ok &= report(
        "text without a final newline is kept and separated by a blank line",
        code == 0 and agents.read_text() == "No trailing newline\n\n" + block,
    )
    agents.unlink()
    code, out = sh("bash", str(a / "tests/kit-check.sh"))
    code2, out2 = sh(CHECK, "--no-lint", str(a))
    ok &= report(
        "a missing AGENTS.md fails both integrity checks",
        code != 0 and "AGENTS.md is missing" in out and code2 != 0 and "AGENTS.md is missing" in out2,
    )
    outside_agents = base / "outside-agents.md"
    outside_agents.write_text(own)
    agents.symlink_to(outside_agents)
    code, out = sh(SYNC, str(a))
    ok &= report(
        "an AGENTS.md symlink is refused and its target untouched",
        code != 0 and "AGENTS.md is a symlink" in out and outside_agents.read_text() == own,
    )
    agents.unlink()
    code, out = sh(SYNC, str(a))
    ok &= report(
        "sync recreates a missing AGENTS.md",
        code == 0 and agents.read_text().endswith(block) and not list(a.glob(".AGENTS.md.*")),
    )

    # 3. Local edits are detected and never overwritten.
    edited = a / "kit/FoamyPopup.qml"
    edited.write_text(edited.read_text().replace("property bool wide: false", "property bool wide: true"))
    code, out = sh("bash", str(a / "tests/kit-check.sh"))
    ok &= report(
        "kit-check fails on a locally edited copy",
        code != 0 and "edited locally" in out,
        out.strip().splitlines()[0] if out.strip() else "",
    )
    code, out = sh(SYNC, str(a))
    ok &= report(
        "sync refuses to overwrite a local edit",
        code != 0 and "edited locally" in out and "wide: true" in edited.read_text(),
    )
    code, out = sh(CHECK, "--no-lint", str(a))
    ok &= report("check.sh reports the edit", code != 0 and "edited locally" in out)
    code, out = sh(SYNC, str(a), "--force")
    ok &= report("--force restores the kit copy", code == 0 and "wide: false" in edited.read_text())

    # 4. Unknown files and symlinks in kit/ are refused.
    ok &= kit_dir_tests(a, base)

    # 5. Changing the component set removes files no longer needed.
    code, out = sh(SYNC, str(a), "--components", "FoamyI18n")
    files = sorted(p.name for p in (a / "kit").iterdir())
    ok &= report(
        "narrowing the components removes unneeded files",
        code == 0
        and files == ["FoamyI18n.qml", "FoamyI18nText.js", "i18n-texts.json", "node-loader.cjs", "qmldir", "tooling"],
        f"{files}",
    )
    code, out = sh(SYNC, str(a), "--add", "FoamyPeerIpc")
    files = sorted(p.name for p in (a / "kit").iterdir())
    lock = foamykit.read_lock(a)
    ok &= report(
        "--add extends the plugin's component set",
        code == 0
        and "FoamyPeerIpc.qml" in files
        and "FoamyI18n.qml" in files
        and lock["components"] == ["FoamyI18n", "FoamyIpc", "FoamyPeerIpc"],
        f"{lock['components']}",
    )
    code, out = sh(SYNC, str(a), "--components", "FoamyPopup,Nope")
    ok &= report("unknown components are rejected", code != 0 and "unknown component" in out)

    # 5b. The lock is plugin content: paths outside what foamy-kit owns are refused
    # before sync reads, overwrites or deletes anything (traversal via a crafted lock).
    victim = base / "victim.txt"
    victim.write_text("keep me\n")
    lock_path = a / foamykit.LOCK_NAME
    clean_lock = lock_path.read_text()
    digest = foamykit.sha256(victim.read_bytes())
    for bad in (
        "../victim.txt",
        str(victim),
        "kit/../../victim.txt",
        "manifest.json",
        "kit/..\\..\\victim.txt",
        "kit/./FoamyStyle.qml",
    ):
        lock_path.write_text(clean_lock + f"{digest}  {bad}\n")
        code, out = sh(SYNC, str(a))
        code_f, out_f = sh(SYNC, str(a), "--force")
        code_c, out_c = sh("bash", str(a / "tests/kit-check.sh"))
        ok &= report(
            f"a lock path {bad!r} is refused (sync, --force, kit-check)",
            code != 0
            and code_f != 0
            and "not a path foamy-kit owns" in out + out_f
            and code_c != 0
            and "not a path foamy-kit owns" in out_c
            and victim.read_text() == "keep me\n"
            and (a / "manifest.json").exists(),
            (out + out_f + out_c).strip()[-300:],
        )
    # check.sh reports a crafted lock as that plugin's problem and goes on to
    # the next plugin; --lint-only doesn't need the lock at all.
    lock_path.write_text(clean_lock + f"{digest}  ../victim.txt\n")
    others = [str(b)]
    code, out = sh(CHECK, "--no-lint", str(a), *others)
    _, out_l = sh(CHECK, "--lint-only", "--quiet", str(a))
    ok &= report(
        "check.sh reports a lock path outside the plugin and checks the other plugins",
        code != 0
        and f"{a.name}: kit: " in out
        and "not a path foamy-kit owns" in out
        and "Traceback" not in out + out_l
        and all(f"{Path(o).name}: " in out for o in others)
        and "not a path foamy-kit owns" not in out_l,
        (out + out_l).strip()[-300:],
    )
    lock_path.write_text(clean_lock)
    ok &= unsafe_destination_tests(base)
    ok &= component_ownership_tests(base)
    ok &= concurrent_file_tests(base)
    ok &= overlapping_sync_test(base)
    ok &= locked_root_test(base)
    ok &= publication_tests(base)
    ok &= rollback_race_test(base)
    ok &= buffered_writer_tests(base)
    ok &= rollback_writer_test(base)
    ok &= unavailable_lease_test(base)
    ok &= lease_break_test(base)
    ok &= preflight_memory_tests(base)
    ok &= projected_pin_tests(base)
    ok &= root_files_tests(base)
    tests_dir = a / "tests"
    moved = base / "tests-elsewhere"
    shutil.move(tests_dir, moved)
    tests_dir.symlink_to(moved)
    code, out = sh(SYNC, str(a), "--force")
    ok &= report(
        "sync refuses a symlinked parent directory (tests/ -> elsewhere)",
        code != 0 and "tests" in out and "not a plain directory" in out,
        out.strip()[-200:],
    )
    tests_dir.unlink()
    shutil.move(moved, tests_dir)
    code, out = sh(SYNC, str(a))
    ok &= report("sync works again on the restored plugin", code == 0, out.strip())

    # 6. Version drift across plugins fails check.sh.
    old_kit = base / "old-kit"
    copy_kit(old_kit)
    (old_kit / "VERSION").write_text("0.0.9\n")
    (old_kit / "REVIEW.md").write_bytes(guide + b"\nPrevious shared guide.\n")
    code, out = sh(str(old_kit / "sync.sh"), str(b), "--components", "FoamyPopupCard")
    sh(SYNC, str(a), "--components", "FoamyPopup")
    code, out = sh(CHECK, "--no-lint", str(a), str(b))
    ok &= report(
        "check.sh fails when plugins are on different kit versions",
        code != 0 and "kit versions differ" in out,
        out.strip().splitlines()[-1],
    )
    sh(SYNC, str(b))
    ok &= report("sync refreshes an unchanged older guide", (b / "REVIEW.md").read_bytes() == guide)
    code, out = sh(CHECK, "--no-lint", str(a), str(b))
    ok &= report("check.sh passes once every plugin is on one version", code == 0, out.strip())

    # 7. The lock's source line and checks.yml's kit checkout.
    ok &= lock_source_tests(base)

    # 8. The plugin list in foamy-kit's README.md (the home repository's map).
    ok &= plugin_map_tests(base)

    # 8b. The kit texts each plugin catalog holds (kit/i18n-texts.json).
    ok &= catalog_tests(base)

    # 9. Design lint.
    code, out = sh(
        "python3", "-I", str(KIT_ROOT / "tools/foamykit.py"), "lint", str(KIT_ROOT / "tests/lint-cases/Bad.qml")
    )
    rules = {line.split(": ")[1] for line in out.splitlines() if ": " in line}
    expected = {
        "unqualified-color",
        "radius-x2",
        "hex-colour",
        "sans-serif",
        "bare-duration",
        "unguarded-loop",
        "unguarded-effect",
        "unguarded-text-key",
        "raw-ipc",
        "opt-out-reason",
        "empty-glyph",
    }
    ok &= report("lint catches every rule", code != 0 and expected <= rules, f"missing {sorted(expected - rules)}")
    effect_or_bad = foamykit.lint_text(
        "Card.qml",
        "import QtQuick\nItem {\n  layer.enabled: card || GraphicsInfo.api !== GraphicsInfo.Software\n  layer.effect: MultiEffect {}\n}\n",
    )
    key_no_plain = foamykit.lint_text(
        "View.qml",
        "import QtQuick\nItem {\n  onTextKey: function (text, modifiers) { if (text === 's') go() }\n}\n",
    )
    ok &= report(
        "lint catches `|| GraphicsInfo.Software` layer gates and unguarded two-arg onTextKey",
        any(r == "unguarded-effect" for _, r, _ in effect_or_bad)
        and any(r == "unguarded-text-key" for _, r, _ in key_no_plain),
        f"{effect_or_bad} {key_no_plain}",
    )
    code, out = sh(
        "python3", "-I", str(KIT_ROOT / "tools/foamykit.py"), "lint", str(KIT_ROOT / "tests/lint-cases/Good.qml")
    )
    ok &= report("lint allows qualified colours, guarded loops and reasoned opt-outs", code == 0, out.strip())
    warn = str(KIT_ROOT / "tests/lint-cases/Warn.qml")
    code, out = sh("python3", "-I", str(KIT_ROOT / "tools/foamykit.py"), "lint", warn)
    code2, out2 = sh("python3", "-I", str(KIT_ROOT / "tools/foamykit.py"), "lint", "--warn-pua", warn)
    ok &= report(
        "literal private-use glyphs fail by default (and only warn with --warn-pua)",
        code != 0
        and out.count(": pua-literal") == 2
        and "warning:" not in out
        and code2 == 0
        and out2.count("warning: pua-literal") == 2,
        out.strip(),
    )
    pua_plugin = base / "pua"
    shutil.copytree(FIXTURES / "demo-plugin", pua_plugin)
    sh(SYNC, str(pua_plugin))
    (pua_plugin / "Glyphs.qml").write_text('import QtQuick\nText { text: "\uf0e7" }\n')
    code, out = sh(CHECK, str(pua_plugin))
    code2, out2 = sh(CHECK, "--warn-pua", str(pua_plugin))
    ok &= report(
        "check.sh fails on pua-literal by default; --warn-pua opts out",
        code != 0 and "pua-literal" in out and code2 == 0 and "with warnings" in out2,
        out.strip().splitlines()[0] if out.strip() else "",
    )
    kit_sources = [str(p) for p in sorted((KIT_ROOT / "kit").glob("*")) if p.suffix in (".qml", ".js")]
    code, out = sh("python3", "-I", str(KIT_ROOT / "tools/foamykit.py"), "lint", *kit_sources)
    ok &= report("the kit itself passes the lint", code == 0, out.strip())
    demo = base / "demo"
    shutil.copytree(FIXTURES / "demo-plugin", demo)
    sh(SYNC, str(demo))
    code, out = sh(CHECK, str(demo))
    ok &= report("check.sh passes on the demo plugin (kit + lint)", code == 0, out.strip())
    code, out = sh(
        "node",
        "-e",
        'const P = require(process.argv[1]).load("FoamyPrefs"); '
        'process.stdout.write(String(P.valid([{key: "x", type: "array"}], "x", [1])))',
        str(demo / "kit/node-loader.cjs"),
    )
    ok &= report(
        "a plugin's stamped kit/node-loader.cjs loads FoamyPrefs in node",
        code == 0 and out.strip() == "true",
        out.strip(),
    )
    unmigrated = base / "unmigrated"
    shutil.copytree(FIXTURES / "demo-plugin", unmigrated)
    shutil.copyfile(KIT_ROOT / "tests/fixtures/old-fork/BoltPopup.qml", unmigrated / "BoltPopup.qml")
    code, out = sh(CHECK, "--lint-only", str(unmigrated))
    ok &= report(
        "check.sh --lint-only flags pre-kit code (the old popup fork)", code != 0 and "unqualified-color" in out
    )

    if ok:
        shutil.rmtree(base, ignore_errors=True)
    else:
        print(f"    kept {base}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
