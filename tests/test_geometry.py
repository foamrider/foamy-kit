#!/usr/bin/env python3
"""FoamyPopup/FoamyPopupCard placement in each host's bar window (4.5: it
spans the screen; 4.6: it is the strip), all four bar positions. The old
forked 4.0 popup takes the window for the strip: it misplaces on 4.5 (the
negative control) and places right on 4.6."""

import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import KIT_ROOT, harness, report, synced_demo

FORK = KIT_ROOT / "tests/fixtures/old-fork/BoltPopup.qml"


def run(host, out_dir):
    plugin = synced_demo()
    # The fork predates Commons qualification; qualify it so only its
    # geometry is under test. A missing fixture fails the run: it is the
    # only proof that the placement checks can fail.
    fork = harness.transform_keyboard_panel(FORK.read_text())
    fork = re.sub(r"(?<![\w.])Color\.", "Commons.Color.", fork).replace(
        "import qs.Commons\n", "import qs.Commons\nimport qs.Commons as Commons\n", 1
    )
    extra = {"fork/ForkedPopup.qml": fork}
    shell = (KIT_ROOT / "tests/qml/Geometry.qml").read_text()
    r = harness.Run(host, shell, plugin=plugin, extra=extra, prefix=f"foamy-kit-geometry-{host}-")
    r.run(timeout=90)
    for png in r.out.glob("*.png"):
        shutil.copyfile(png, out_dir / png.name)
    result = [line for line in r.log.splitlines() if "FOAMY RESULT" in line or "FOAMY NOTE" in line]
    ok = r.ok
    detail = "; ".join(line.split("qml: ", 1)[-1] for line in result if "RESULT" in line)
    notes = [line.split("qml: ", 1)[-1] for line in result if "NOTE" in line]
    report(f"geometry {host}", ok, detail)
    for note in notes[:2]:
        print("    " + note)
    if not ok:
        print("\n".join("    " + line for line in (r.failures() or r.log.splitlines()[-30:])))
    else:
        r.cleanup()
        shutil.rmtree(plugin.parent, ignore_errors=True)
    return ok


def main():
    out_dir = KIT_ROOT / "tests/out"
    out_dir.mkdir(exist_ok=True)
    results = [run(host, out_dir) for host in harness.available_hosts(what="geometry")]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
