#!/usr/bin/env python3
"""render.py --trio on a throwaway git repo: `dev` holds a pre-kit popup (the
old KeyboardPanel fork, bare Color), the working tree the kit demo. Before
renders from `git archive dev` (the repo is not touched) on the installed
shell; a clipped pre-kit fork, a dev tree that won't render and a missing ref
are labelled."""

import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import FIXTURES, KIT_ROOT, foamykit, read_png, report  # noqa: E402

sys.path.insert(0, str(KIT_ROOT / "preview"))
import harness  # noqa: E402
import render  # noqa: E402

DEV_PREVIEW = """import QtQuick
import Quickshell
import ".." as Dev

Item {
  id: preview
  required property QtObject bar
  required property Item anchorItem
  property var previewStates: ["devices", "settings"]
  property string previewState: "devices"
  readonly property Item popup: popup
  Component.onCompleted: if (Quickshell.env("FOAMY_DEV_FAIL") === "1")
    console.log("FOAMY FAIL this dev tree does not render on " + Quickshell.env("FOAMY_HOST"))
  Dev.OldPopup {
    id: popup
    anchorItem: preview.anchorItem
    bar: preview.bar
    open: true
    contentWidth: 400
    contentHeight: 160
    Dev.DevPanelBody { anchors.fill: parent; label: "dev " + preview.previewState }
  }
}
"""


def git(repo, *args):
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


def make_repo(base, fail=False):
    repo = base / "foamy-kit-demo"
    shutil.copytree(FIXTURES / "demo-plugin", repo)
    git(repo, "init", "-q", "-b", "dev")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "foamy-kit test")
    shutil.copyfile(KIT_ROOT / "tests/fixtures/old-fork/BoltPopup.qml", repo / "OldPopup.qml")
    shutil.copyfile(KIT_ROOT / "tests/fixtures/old-monitor/DevPanelBody.qml", repo / "DevPanelBody.qml")
    with (repo / "qmldir").open("a") as qmldir:
        qmldir.write("OldPopup 1.0 OldPopup.qml\nDevPanelBody 1.0 DevPanelBody.qml\n")
    text = DEV_PREVIEW.replace('Quickshell.env("FOAMY_DEV_FAIL") === "1"', "true" if fail else "false")
    (repo / "preview/Preview.qml").write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "dev")
    git(repo, "checkout", "-q", "-b", "fix")
    git(repo, "rm", "-q", "OldPopup.qml", "DevPanelBody.qml")
    shutil.copyfile(FIXTURES / "demo-plugin/qmldir", repo / "qmldir")
    shutil.copyfile(FIXTURES / "demo-plugin/preview/Preview.qml", repo / "preview/Preview.qml")
    foamykit.sync_plugin(repo, None, out=lambda *_: None)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fix")
    return repo


def main():
    harness.install_signal_cleanup()
    ok = True
    hosts = harness.available_hosts(what="trio")
    before = harness.resolve_host(harness.INSTALLED)[0]
    base = Path(tempfile.mkdtemp(prefix="foamy-kit-trio-test-"))
    try:
        repo = make_repo(base / "a")
        status = git(repo, "status", "--porcelain")
        worktrees = git(repo, "worktree", "list")
        out = base / "out"
        lines, label = render.trio(repo, out, dev_ref="dev", url_prefix="https://example.invalid/assets")
        names = sorted(p.name for p in out.glob("*.png"))
        # The pre-kit fork takes the bar window for the strip: clipped in 4.5's
        # full-screen window, placed right in 4.6's strip window.
        clipped = harness.BAR_WINDOW[before] == "screen"
        expected = f"Before (dev, {before} host{'; popup fork clipped' if clipped else ''})"
        ok &= report(f"the pre-kit fork on {before} is shown as it is, labelled", label == expected, label)
        for view in ("devices", "settings"):
            ok &= report(
                f"trio {view}: before, after {', after '.join(hosts)}",
                {f"{view}-before.png"} | {f"{view}-after-{h}.png" for h in hosts} <= set(names),
            )
        ok &= report(
            "trio covers every after view",
            {f"{v}-after-{h}.png" for v in ("empty", "artwork") for h in hosts} <= set(names),
        )
        table = (out / "trio.md").read_text()
        header = "| View | " + " | ".join([expected] + [f"After {h}" for h in hosts]) + " |"
        ok &= report(
            "trio.md is a PR table with prefixed image URLs, one After column per host",
            table.startswith(header + "\n" + "|---" * (2 + len(hosts)) + "|\n")
            and "![devices before](https://example.invalid/assets/devices-before.png)" in table
            and "| empty | — |" in table,
            table.splitlines()[0] if table else table,
        )
        ok &= report(
            "the plugin repo is untouched (no worktree, clean tree)",
            git(repo, "status", "--porcelain") == status and git(repo, "worktree", "list") == worktrees,
        )
        width, height, _ = read_png(out / "devices-before.png")
        ok &= report("the dev fork's card is captured", (width, height) == (400, 160), f"{width}x{height}")
        _, _, px = read_png(out / "devices-before.png")
        ok &= report(
            "a dev file with anchors blocks and an overlay PanelWindow renders (monitor case)",
            px(200, 80)[3] == 255 and px(200, 80)[:3] != (0, 0, 0),
            str(px(200, 80)),
        )

        repo = make_repo(base / "b", fail=True)
        out = base / "out-b"
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            lines, label = render.trio(repo, out, dev_ref="dev", states=["devices"])
        ok &= report(
            f"dev that won't render on {before} is labelled, After still renders",
            label == "Before (dev did not render)"
            and not (out / "devices-before.png").exists()
            and (out / f"devices-after-{hosts[0]}.png").is_file()
            and "| devices | — |" in lines[2],
            label,
        )
        # The failed render names its log; the trio's work dir is gone by
        # then, so the log must be in the output dir.
        logged = re.search(r"log at (\S+)", errors.getvalue())
        log = Path(logged.group(1)) if logged else None
        ok &= report(
            "the failed Before render's log path is in the output dir and still readable",
            log is not None
            and log.parent == out
            and log.is_file()
            and f"this dev tree does not render on {before}" in log.read_text(),
            errors.getvalue().strip()[-300:],
        )

        lines, label = render.trio(repo, base / "out-c", dev_ref="no-such-ref", states=["devices"])
        ok &= report(
            "a missing dev ref still renders After, labelled",
            "not found" in label
            and (base / f"out-c/devices-after-{hosts[0]}.png").is_file()
            and "| devices | — |" in lines[2],
            label,
        )
        # render.py names its work dirs after this process; this test's own
        # base dir does not match.
        temp = Path(tempfile.gettempdir())
        left = [p.name for prefix in ("trio", "dev") for p in temp.glob(f"foamy-kit-{prefix}-{os.getpid()}-*")]
        ok &= report("the trio's temp dirs are removed", not left, ", ".join(left))
        for name in left:
            shutil.rmtree(temp / name, ignore_errors=True)
        alive = [
            pid
            for pid in harness.STARTED
            if Path(f"/proc/{pid}").exists() and "zombie" not in Path(f"/proc/{pid}/status").read_text().lower()
        ]
        ok &= report(
            "no qs or dbus-daemon from these renders is left",
            harness.STARTED and not alive,
            f"{len(harness.STARTED)} started, alive {alive}",
        )
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
