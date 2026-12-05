#!/usr/bin/env python3
"""The harness never leaks: a timed-out run and a killed parent leave no qs or
dbus-daemon behind, stop() ends a helper qs ran under coreutils timeout, and
cleanup removes the temp dir."""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import KIT_ROOT, harness, report  # noqa: E402

import render

HANG = """import QtQuick
import Quickshell
ShellRoot { Component.onCompleted: console.log("FOAMY UP") }
"""

# A helper the way a plugin runs one under coreutils timeout: timeout leads a
# process group of its own, outside qs's. The helper ignores SIGTERM, so only
# a SIGKILL ends it before its 300 s.
OWN_GROUP = """import QtQuick
import Quickshell
import Quickshell.Io
ShellRoot {
  Process {
    running: true
    command: ["timeout", "300", "sh", "-c", "trap '' TERM; echo $$ > \\"$FOAMY_CHILD\\"; exec sleep 300"]
  }
}
"""

CHILD = f"""
import sys, time
sys.path.insert(0, {str(KIT_ROOT / "preview")!r})
import harness
run = harness.Run(harness.test_host(), {HANG!r}, prefix="foamy-kit-orphan-")
run.start()
print(run.base, flush=True)
print(run.sockets, flush=True)
time.sleep(120)
"""


def gone(base, seconds=5):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not harness.processes_under(base):
            return True
        time.sleep(0.1)
    return False


def alive(pid):
    """True while `pid` runs (a zombie counts as gone)."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError, IndexError):
        return False


def own_group_helper():
    """Run.stop() ends a helper that qs started under coreutils timeout."""
    run = harness.Run(harness.test_host(), OWN_GROUP, prefix="foamy-kit-own-group-")
    marker = run.base / "helper"
    run.env["FOAMY_CHILD"] = str(marker)
    pid = None
    try:
        run.start()
        text = harness.wait_for(lambda: marker.read_text().strip() if marker.exists() else "", 30)
        pid = int(text) if text else None
        run.stop()
        left = pid is not None and alive(pid)
        return report(
            "Run.stop() ends a helper that qs runs under coreutils timeout (its own process group)",
            pid is not None and not left,
            f"helper {pid} still runs after stop()" if left else f"helper {pid}",
        )
    finally:
        run.cleanup()
        if pid is not None and alive(pid):
            os.kill(pid, signal.SIGKILL)


def ipc_reachable(run):
    """The instance id once qs's IPC socket answers `qs ipc show`, else None."""
    by_id = Path(run.env["XDG_RUNTIME_DIR"]) / "quickshell/by-id"
    if not run.wait_for_log("FOAMY UP", 30):
        return None
    sockets = harness.wait_for(lambda: sorted(by_id.glob("*/ipc.sock")), 10)
    if not sockets:
        return None
    instance = sockets[0].parent.name
    shown = subprocess.run(
        ["qs", "ipc", "-i", instance, "show"], env=run.env, capture_output=True, text=True, timeout=10
    )
    return instance if shown.returncode == 0 else None


def make_long_tmp():
    """(parent, dir) for a temp dir longer than the socket limit. The parent
    is in /tmp, whatever the caller's TMPDIR, so the padding is never empty."""
    parent = Path(tempfile.mkdtemp(prefix="foamy-kit-long-tmp-", dir="/tmp"))
    long_tmp = parent / ("t" * (harness.SOCKET_PATH_MAX - len(str(parent))))
    long_tmp.mkdir()
    return parent, long_tmp


def long_tmpdir():
    ok = True
    parent, long_tmp = make_long_tmp()
    saved = tempfile.tempdir
    tempfile.tempdir = str(long_tmp)
    try:
        sock = harness.hostenv.socket_dir("foamy-plugin-s-")
        try:
            ok &= report(
                "hostenv.socket_dir picks /tmp when TMPDIR exceeds the unix socket limit",
                sock.parent == Path("/tmp")
                and (sock.stat().st_mode & 0o777) == 0o700
                and harness.hostenv.socket_problem(sock / "runtime") is None,
                str(sock),
            )
        finally:
            shutil.rmtree(sock, ignore_errors=True)
        run = harness.Run(harness.test_host(), HANG, prefix="foamy-kit-long-tmpdir-run-")
        try:
            run.start()
            instance = ipc_reachable(run)
        finally:
            run.stop()
        ok &= report(
            "a TMPDIR longer than the socket limit still gives qs a working IPC socket",
            run.base.parent == long_tmp and instance is not None and "Failed to start IPC server" not in run.log,
            f"TMPDIR {len(str(long_tmp))} bytes, runtime {run.env['XDG_RUNTIME_DIR']}, instance {instance}; "
            + "; ".join(run.log.splitlines()[-3:]),
        )
        run.cleanup()
        ok &= report(
            "cleanup removes the run's socket dir too",
            not Path(run.env["XDG_RUNTIME_DIR"]).exists() and not run.base.exists(),
        )
    finally:
        tempfile.tempdir = saved
        shutil.rmtree(parent, ignore_errors=True)

    # A runtime dir a test made too long stops start() with the reason,
    # before qs or a bus runs.
    run = harness.Run(harness.test_host(), HANG, prefix="foamy-kit-long-runtime-")
    run.env["XDG_RUNTIME_DIR"] = str(run.base / ("r" * harness.SOCKET_PATH_MAX))
    try:
        run.start()
        message = "started"
    except SystemExit as error:
        message = str(error)
    ok &= report(
        "start() refuses a runtime dir whose IPC socket path is too long",
        "past the unix limit of 107" in message and run.process is None and run.bus_process is None,
        message,
    )
    run.cleanup()

    # qs's own report of an unbindable socket fails a run.
    marker = harness.Run(
        harness.test_host(),
        """import QtQuick
import Quickshell
ShellRoot { Component.onCompleted: { console.warn("Failed to start IPC server on path \\"x\\""); console.log("FOAMY DONE"); Qt.quit() } }
""",
        prefix="foamy-kit-ipc-marker-",
    ).run(timeout=20)
    ok &= report(
        '"Failed to start IPC server" fails the run',
        "FOAMY DONE" in marker.log
        and not marker.ok
        and any("Failed to start IPC server" in f for f in marker.failures()),
        "; ".join(marker.failures()),
    )
    marker.cleanup()
    return ok


def bus_start_tests():
    """A private session bus that never listens stops start() with the
    reason, before qs runs, and its daemon does not outlive the failure."""
    ok = True
    fakes = Path(tempfile.mkdtemp(prefix="foamy-kit-fake-dbus-"))
    pidfile = fakes / "daemon.pid"
    saved = os.environ["PATH"]
    for name, script, expected in (
        ("exits at once", "#!/bin/sh\nexit 3\n", "dbus-daemon exited with 3"),
        ("never creates its socket", f'#!/bin/sh\necho $$ >"{pidfile}"\nexec sleep 60\n', "did not appear"),
    ):
        (fakes / "dbus-daemon").write_text(script)
        (fakes / "dbus-daemon").chmod(0o755)
        run = harness.Run(harness.test_host(), HANG, prefix="foamy-kit-dead-bus-")
        # The harness finds dbus-daemon on this process's PATH; run.env keeps its own.
        os.environ["PATH"] = f"{fakes}:{saved}"
        try:
            run.start()
            message = "started"
        except SystemExit as error:
            message = str(error)
        finally:
            os.environ["PATH"] = saved
        pid = int(pidfile.read_text()) if pidfile.exists() else None
        ok &= report(
            f"a session bus that {name} stops start() with the reason",
            expected in message
            and run.process is None
            and "no-session-bus" in run.env["DBUS_SESSION_BUS_ADDRESS"]
            and (pid is None or not Path(f"/proc/{pid}").exists()),
            f"{message}; daemon pid {pid}",
        )
        run.cleanup()
    shutil.rmtree(fakes, ignore_errors=True)
    return ok


def main():
    ok = True
    # 1. Timeout: the run is killed, its bus too, and cleanup removes the dir.
    run = harness.Run(harness.test_host(), HANG, prefix="foamy-kit-timeout-")
    base = run.base
    started = time.time()
    run.run(timeout=3)
    elapsed = time.time() - started
    # A run without "FOAMY DONE" is never ok, however it ended.
    ok &= report(
        "a timed-out run returns on time and fails",
        elapsed < 12 and "FOAMY UP" in run.log and not run.ok,
        f"{elapsed:.1f}s ok={run.ok}",
    )
    ok &= report("a timed-out run leaves no qs or dbus-daemon", gone(base), str(harness.processes_under(base)))
    run.cleanup()
    ok &= report("cleanup removes the temp dir", not base.exists())
    ok &= own_group_helper()

    # 2. The Python parent is SIGKILLed mid-run (no finally, no atexit).
    # Its TMPDIR is long, so _socket_dir() puts the socket dir in /tmp and
    # gc's look at /tmp runs whatever TMPDIR this test has.
    long_parent, long_tmp = make_long_tmp()
    saved = tempfile.tempdir
    sockets = ""
    try:
        child = subprocess.Popen(
            [sys.executable, "-I", "-c", CHILD],
            stdout=subprocess.PIPE,
            text=True,
            env={**os.environ, "TMPDIR": str(long_tmp)},
        )
        base = Path(child.stdout.readline().strip())
        sockets = child.stdout.readline().strip()
        log = base / "qs.log"
        up = bool(harness.wait_for(lambda: log.exists() and "FOAMY UP" in log.read_text(errors="replace"), 30))
        alive_before = bool(harness.processes_under(base))
        child.send_signal(signal.SIGKILL)
        child.wait()
        ok &= report(
            "a killed parent takes qs and its bus with it",
            up and alive_before and gone(base),
            f"qs up={up} before={alive_before} after={harness.processes_under(base)}",
        )
        # gc recognises the dirs such a run left by their real names: the
        # run's dir in the temp dir and its socket dir in /tmp. Dry run:
        # other runs' dirs on this machine stay untouched.
        tempfile.tempdir = str(long_tmp)
        left = {base, Path(sockets)}
        found = harness.wait_for(lambda: left <= set(harness.gc(dry_run=True)), 5)
        missed = sorted(map(str, left - set(harness.gc(dry_run=True))))
        ok &= report(
            "gc finds a dead run's own dirs, its socket dir in /tmp too",
            bool(found) and Path(sockets).parent == Path("/tmp"),
            f"not found: {missed}" if missed else f"socket dir {sockets}",
        )
    finally:
        tempfile.tempdir = saved
        shutil.rmtree(long_parent, ignore_errors=True)
        # Only a socket dir the child named: an empty line must not become ".".
        if Path(sockets).name.startswith("foamy-kit-s-"):
            shutil.rmtree(sockets, ignore_errors=True)

    # 3. Context manager.
    with harness.Run(harness.test_host(), HANG, prefix="foamy-kit-ctx-") as ctx:
        ctx.start()
        base = ctx.base
        started = ctx.wait_for_log("FOAMY UP", 30) and bool(harness.processes_under(ctx.base))
    ok &= report(
        "Run as a context manager stops and removes everything",
        started and gone(base) and not base.exists() and not ctx.sockets.exists(),
        f"started={started}",
    )
    # 4. Temp-dir hygiene: other users can't reach a run's files or sockets;
    # gc removes only dead runs' dirs.
    run = harness.Run(harness.test_host(), HANG, prefix="foamy-kit-hygiene-")
    mode = run.base.stat().st_mode & 0o777
    socket_mode = run.sockets.stat().st_mode & 0o777
    ok &= report(
        "each run's dir and socket dir are 0700",
        mode == 0o700 and socket_mode == 0o700,
        f"{run.base.name} {oct(mode)} {run.sockets.name} {oct(socket_mode)}",
    )
    # gc tells a live run from a dead one by the owner pid in each dir's
    # name: another process's --gc must not delete a running test's sockets.
    listed = sorted(map(str, {run.base, run.sockets} & set(harness.gc(dry_run=True))))
    ok &= report("gc leaves a live run's own dirs alone", not listed, f"listed: {listed}" if listed else "")
    run.cleanup()
    tmp = Path(tempfile.mkdtemp(prefix="foamy-kit-gc-test-"))
    dead = subprocess.Popen(["true"])
    dead.wait()
    stale = tmp / f"foamy-kit-preview-4.5-{dead.pid}-abc123"
    mine = tmp / f"foamy-kit-preview-4.5-{os.getpid()}-def456"
    busy = tmp / f"foamy-kit-preview-4.5-{dead.pid}-busy99"
    legacy = tmp / "foamy-kit-preview-4.5-ky_80jw7"
    for path in (stale, mine, busy, legacy):
        path.mkdir()
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", str(busy)])
    try:
        removed = harness.gc(tmp)
    finally:
        holder.kill()
        holder.wait()
    ok &= report(
        "gc removes only dead runs' dirs (not live, in use, or unknown)",
        removed == [stale] and mine.exists() and busy.exists() and legacy.exists() and not stale.exists(),
        str(removed),
    )
    shutil.rmtree(tmp, ignore_errors=True)

    # 5. A long TMPDIR (an agent sandbox's) must not push qs's IPC socket
    # past the unix socket limit: qs then only logs "Failed to start IPC
    # server", and `qs ipc` finds no instance.
    ok &= long_tmpdir()
    ok &= bus_start_tests()

    # 6. Hosts: the release comes from the installed omarchy package, never
    # the stale version file; a legacy "4.5" never labels a 4.6 run 4.5.
    ok &= host_selection_tests()
    return 0 if ok else 1


# Runs in a child with FOAMY_PACKAGE_ROOT set: prints what the harness makes
# of each selector, one "key: value" line each.
HOST_PROBE = """
import sys
sys.path.insert(0, sys.argv[1])
import harness

def show(key, call):
    try:
        print(f"{key}: {call()}", flush=True)
    except SystemExit as error:
        print(f"{key}: exit {error}", flush=True)

def run_label(name):
    run = harness.Run(name, "", prefix="foamy-kit-host-label-")
    try:
        return (run.host_name, run.env["FOAMY_HOST"], run.env["FOAMY_BAR_WINDOW"], str(run.host))
    finally:
        run.cleanup()

show("available", lambda: harness.available_hosts(require=False))
show("installed", lambda: tuple(str(v) for v in harness.resolve_host(harness.INSTALLED)[:2]))
show("run 4.5", lambda: run_label("4.5"))
show("run 4.6", lambda: run_label("4.6"))
show("strict 4.5", lambda: harness.resolve_host("4.5", strict=True))
show("retired", lambda: harness.resolve_host("4.0")[2])
show("optional", lambda: harness.available_hosts(["4.0", harness.INSTALLED], strict=True))
show("data", lambda: harness.hostenv.root())
show("selected", lambda: run_label(harness.test_host()))
"""


# The line each release's Bar.qml sizes its bar window with.
BAR_LINES = {
    "4.5": "implicitHeight: root.vertical ? 0 : (screen ? screen.height : thickness)",
    "4.6": "property int surfaceThickness: thickness",
}


def fake_shell(path, marker, release):
    """A shell tree of `release` whose geometry files say `marker`; its
    KeyboardPanel is a PanelWindow, as the harness needs to build a run on it."""
    for name in ("Commons", "Ui", "plugins/bar"):
        (path / name).mkdir(parents=True, exist_ok=True)
    (path / "Ui/qmldir").write_text("module qs.Ui\n")
    (path / "Ui/KeyboardPanel.qml").write_text(f"// {marker}\nimport Quickshell\nPanelWindow {{\n}}\n")
    (path / "Ui/PopupCard.qml").write_text(f"// {marker}\n")
    (path / "plugins/bar/Bar.qml").write_text(f"// {marker}\n{BAR_LINES.get(release, '')}\n")
    return path


def fake_root(base, version, stale="4.0.0.alpha"):
    """A system root with omarchy `version` installed (pacman's record) and a
    stale /usr/share/omarchy/version, as the package leaves it."""
    shell = fake_shell(base / "usr/share/omarchy/shell", f"installed {version}", (version or "").split(":")[-1][:3])
    (base / "usr/share/omarchy/version").write_text(stale + "\n")
    if version:
        desc = base / f"var/lib/pacman/local/omarchy-{version}/desc"
        desc.parent.mkdir(parents=True)
        desc.write_text(f"%NAME%\nomarchy\n\n%VERSION%\n{version}\n\n%BASE%\nomarchy\n")
    # Another package whose name starts the same way must not count.
    other = base / "var/lib/pacman/local/omarchy-settings-9.9.9-1/desc"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_text("%NAME%\nomarchy-settings\n\n%VERSION%\n9.9.9-1\n")
    return shell


def host_env():
    return {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("FOAMY_HOST_") and k not in ("OMARCHY_TEST_ROOT", "OMARCHY_SHELL_PATH")
    }


def required_host_failure(root, overrides, reason):
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); import harness; harness.available_hosts()",
            str(KIT_ROOT / "preview"),
        ],
        env={**host_env(), "FOAMY_PACKAGE_ROOT": str(root), **overrides},
        capture_output=True,
        text=True,
        timeout=10,
    )
    return report(
        "required host discovery exits nonzero with the host error",
        done.returncode != 0 and reason in done.stderr,
        done.stderr.strip(),
    )


def probe(root, extra=None):
    """{key: value} from HOST_PROBE under `root`, plus the child's stderr."""
    env = host_env()
    env.update({"FOAMY_PACKAGE_ROOT": str(root), **(extra or {})})
    done = subprocess.run(
        [sys.executable, "-I", "-c", HOST_PROBE, str(KIT_ROOT / "preview")],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    found = dict(line.split(": ", 1) for line in done.stdout.splitlines() if ": " in line)
    done.check_returncode()
    return found, done.stderr


def render_host_paths(base, installed, override, env):
    # Run the CLI and trio down to the staged Commons link. Only rendering
    # pixels is replaced; the synthetic shells have no runnable QML.
    paths = []

    def capture(plugin, host, out, *args, **options):
        with harness.Run(host, "", strict=options["strict"]) as run:
            paths.append((run.host_name, (run.root / "Commons").resolve().parent))
        return []

    archived = base / "archive" / "plugin"
    (archived / "preview").mkdir(parents=True)
    (archived / "preview/Preview.qml").touch()
    with (
        patch.dict(os.environ, env, clear=True),
        patch.object(harness.hostenv, "PACKAGE_ROOT", base / "root46"),
        patch.object(harness.hostenv, "INSTALLED_SHELL", installed),
        patch.object(render, "render", capture),
        patch.object(render, "dev_copy", return_value=archived),
        patch.object(sys, "argv", ["render.py", str(base), "--host", "installed", "--out", str(base / "out")]),
    ):
        try:
            render.main()
            render.trio(base, base / "trio")
        except SystemExit as error:
            return report(
                "installed renders; trio refuses its invalid configured After",
                override is None and paths == [("4.6", installed)] and "missing" in str(error),
                str(error),
            )
    expected = [("4.6", installed), ("4.6", override), ("4.6", installed)]
    return report(
        "installed, trio After and trio Before select the exact trees",
        override is not None and paths == expected,
        str(paths),
    )


def host_selection_tests():
    ok = True
    base = Path(tempfile.mkdtemp(prefix="foamy-kit-host-test-"))
    try:
        root46 = base / "root46"
        installed = fake_root(root46, "4.6.0-1")
        old = fake_shell(base / "extracted45/usr/share/omarchy/shell", "omarchy 4.5.0-3", "4.5")
        seen, err = probe(root46)
        strip = ("4.6", "4.6", "strip", str(installed))
        ok &= report(
            "4.6 installed (stale version file says 4.0.0.alpha): the installed host is 4.6, the only default",
            seen.get("available") == "['4.6']"
            and seen.get("optional") == "['4.6']"
            and seen.get("installed") == str(("4.6", str(installed))),
            f"{seen}",
        )
        ok &= report(
            "a legacy Run('4.5') on 4.6 runs 4.6, labelled 4.6 with a strip bar window, and says so on stderr",
            seen.get("run 4.5") == str(strip)
            and "host '4.5' asked for, but the installed shell is Omarchy 4.6" in err
            and seen.get("run 4.6") == str(strip),
            f"{seen.get('run 4.5')}; {err.strip()[-300:]}",
        )
        ok &= report(
            "a strict 4.5 on 4.6 without a 4.5 shell is an error, and 4.0 stays retired",
            "no Omarchy 4.5 shell: the installed shell is Omarchy 4.6" in seen.get("strict 4.5", "")
            and "Omarchy 4.0 is no longer supported" in seen.get("retired", ""),
            f"{seen.get('strict 4.5')}; {seen.get('retired')}",
        )

        # FOAMY_HOST_45 at the installed 4.6 shell (as foamy-clock's
        # runtime.py sets it): a symlink, the path itself, or a copy.
        link = base / "link45"
        link.symlink_to(installed, target_is_directory=True)
        copy = base / "copy45"
        shutil.copytree(installed, copy)
        for label, path in (("the installed path", installed), ("a symlink to it", link), ("a copy of it", copy)):
            seen, err = probe(root46, {"FOAMY_HOST_45": str(path)})
            ok &= report(
                f"FOAMY_HOST_45 = {label} on 4.6 is ignored: nothing is labelled 4.5, strict 4.5 fails",
                seen.get("available") == "['4.6']"
                and seen.get("run 4.5") == str(strip)
                and "is the installed shell, which is Omarchy 4.6; ignored" in err
                and "no Omarchy 4.5 shell" in seen.get("strict 4.5", ""),
                f"{seen}; {err.strip()[-200:]}",
            )

        # A genuine 4.5 shell (an extracted package without .PKGINFO).
        seen, err = probe(root46, {"FOAMY_HOST_45": str(old)})
        ok &= report(
            "FOAMY_HOST_45 at an extracted 4.5 shell: 4.5 runs it with a full-screen bar window; both releases listed",
            seen.get("available") == "['4.6', '4.5']"
            and seen.get("run 4.5") == str(("4.5", "4.5", "screen", str(old)))
            and seen.get("run 4.6") == str(strip)
            and "asked for" not in err,
            f"{seen}; {err.strip()[-200:]}",
        )
        # A 4.6 tree that is not the installed one (another 4.6 build, an
        # OMARCHY_TEST_ROOT a plugin script turns into FOAMY_HOST_45): its
        # Bar.qml draws a strip window, so it is no 4.5.
        other46 = fake_shell(base / "other46/shell", "omarchy 4.6.0-0 build", "4.6")
        seen, err = probe(root46, {"FOAMY_HOST_45": str(other46)})
        ok &= report(
            "FOAMY_HOST_45 at a 4.6 tree that is not the installed one is refused, never run as 4.5",
            "draws a strip bar window, which Omarchy 4.5 does not" in seen.get("run 4.5", "")
            and "draws a strip bar window" in seen.get("strict 4.5", ""),
            f"{seen}",
        )
        # An extracted package whose .PKGINFO names another release.
        (base / "extracted45/.PKGINFO").write_text("pkgname = omarchy\npkgver = 4.5.0-3\n")
        seen, err = probe(root46, {"FOAMY_HOST_46": str(old)})
        ok &= report(
            "FOAMY_HOST_46 at a package whose .PKGINFO says 4.5.0-3 is refused",
            "is Omarchy 4.5 (its .PKGINFO), not 4.6" in seen.get("run 4.6", ""),
            f"{seen.get('run 4.6')}",
        )

        # 4.5 installed: genuine 4.5, and no 4.6 is invented.
        root45 = base / "root45"
        installed45 = fake_root(root45, "4.5.0-3")
        seen, err = probe(root45)
        ok &= report(
            "4.5 installed: Run('4.5') is 4.5 with a full-screen bar window; 4.6 is an error",
            seen.get("available") == "['4.5']"
            and seen.get("run 4.5") == str(("4.5", "4.5", "screen", str(installed45)))
            and "no Omarchy 4.6 shell: the installed shell is Omarchy 4.5" in seen.get("run 4.6", "")
            and "asked for" not in err,
            f"{seen}; {err.strip()[-200:]}",
        )

        # A package record that disagrees with the tree it installed.
        root_odd = base / "rootodd"
        fake_root(root_odd, "4.6.0-1")
        fake_shell(root_odd / "usr/share/omarchy/shell", "a 4.5 tree", "4.5")
        seen, _ = probe(root_odd)
        ok &= report(
            "the package says 4.6.0-1 but the installed Bar.qml draws a screen window: no host",
            seen.get("available") == "[]" and "draws a screen bar window" in seen.get("run 4.6", ""),
            f"{seen}",
        )

        # No package record, or a release the harness does not know: an
        # error, not a guess from the version file.
        root_none = base / "rootnone"
        fake_root(root_none, None, stale="4.5.0")
        seen, _ = probe(root_none)
        ok &= report(
            "no omarchy package record: no host (the version file is not read), Run('4.5') stops with the reason",
            seen.get("available") == "[]" and "no installed omarchy package" in seen.get("run 4.5", ""),
            f"{seen}",
        )
        root47 = base / "root47"
        fake_root(root47, "4.7.0-1")
        seen, _ = probe(root47)
        ok &= report(
            "an unknown installed release (4.7.0-1) is an error that names it",
            seen.get("available") == "[]"
            and "Omarchy 4.7.0-1, which the harness does not know" in seen.get("run 4.6", ""),
            f"{seen}",
        )

        env = host_env()
        for configured, after in ((other46, other46), (base / "missing", None)):
            ok &= render_host_paths(base, installed, after, {**env, "FOAMY_HOST_46": str(configured)})

        for uncertain in (root_none, root47, root_odd):
            shell = uncertain / "usr/share/omarchy/shell"
            seen, _ = probe(uncertain, {"FOAMY_HOST_45": str(shell), "FOAMY_HOST_46": str(other46)})
            ok &= report(
                "an unusable installed tree cannot be relabelled; a separate fixture remains usable",
                seen.get("available", "").startswith("exit ")
                and seen.get("run 4.5", "").startswith("exit ")
                and seen.get("run 4.6") == str(("4.6", "4.6", "strip", str(other46))),
                str(seen),
            )

        ok &= required_host_failure(root_none, {}, "no installed omarchy package")
        ok &= required_host_failure(root47, {}, "4.7.0-1")
        ok &= required_host_failure(root46, {"FOAMY_HOST_45": str(base / "missing")}, "missing")
        epoch = base / "epoch"
        epoch_shell = fake_root(epoch, "1:4.6.0-1")
        seen, _ = probe(epoch)
        ok &= report(
            "a pacman epoch preserves the installed release",
            seen.get("installed") == str(("4.6", str(epoch_shell))),
            str(seen.get("installed")),
        )

        for settings, chosen in (
            ({"FOAMY_HOST_46": str(other46)}, other46),
            ({"FOAMY_HOST_45": str(installed), "FOAMY_HOST_46": str(other46)}, other46),
            ({"FOAMY_HOST_46": str(other46), "FOAMY_HOST_45": str(old)}, old),
            ({"OMARCHY_TEST_ROOT": str(installed.parent), "FOAMY_HOST_46": str(other46)}, installed),
            ({"OMARCHY_TEST_ROOT": str(other46.parent), "FOAMY_HOST_45": str(old)}, other46),
        ):
            seen, _ = probe(root46, settings)
            release = "4.5" if chosen == old else "4.6"
            ok &= report(
                "the single-host helper and hostenv select the same explicit tree",
                seen.get("selected") == str((release, release, harness.BAR_WINDOW[release], str(chosen)))
                and seen.get("data") == str(chosen.parent),
                str(seen.get("selected")),
            )
        (base / "extracted45/.PKGINFO").write_text("pkgname = omarchy\npkgver = 4.6.0-1\n")
        seen, _ = probe(root46, {"OMARCHY_TEST_ROOT": str(old.parent)})
        ok &= report(
            "a test root with contradictory package and geometry is refused",
            "draws a screen bar window" in seen.get("selected", ""),
            str(seen.get("selected")),
        )

        # render.py --host 4.5 is exactly 4.5: on 4.6 without a 4.5 shell it
        # fails before rendering anything.
        cli = subprocess.run(
            [
                sys.executable,
                "-I",
                str(KIT_ROOT / "preview/render.py"),
                str(base),
                "--host",
                "4.5",
                "--out",
                str(base / "out"),
            ],
            env={**env, "FOAMY_PACKAGE_ROOT": str(root46), "FOAMY_HOST_45": str(installed)},
            capture_output=True,
            text=True,
            timeout=60,
        )
        ok &= report(
            "render.py --host 4.5 on 4.6 (FOAMY_HOST_45 at the installed shell) fails and renders nothing",
            cli.returncode != 0
            and "render: --host 4.5: no Omarchy 4.5 shell" in cli.stderr
            and not (base / "out").exists(),
            f"exit {cli.returncode}; {cli.stderr.strip()[-300:]}",
        )
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return ok


if __name__ == "__main__":
    sys.exit(main())
