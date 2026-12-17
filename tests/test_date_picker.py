#!/usr/bin/env python3
"""FoamyDatePicker and FoamyCalendarGrid (tests/qml/DatePicker.qml) in a
FoamyPopup, LTR and RTL, at display scale 1.0 and 1.25: the picker as a
raised menu in the card, the field, quick picks and month and the keys
between them, picks by keys and clicks, Esc; the grid's week start, week
numbers and month requests. Screenshots: tests/out/date-picker/."""

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import KIT_ROOT, harness, run_shell, synced_demo  # noqa: E402


def main():
    harness.install_signal_cleanup()
    plugin = synced_demo(["FoamyPopup", "FoamyHeroBand", "FoamyDatePicker"])
    out = KIT_ROOT / "tests/out/date-picker"
    results = []
    for host in harness.available_hosts(what="date picker"):
        for rtl, scale, theme in ((False, 1.0, "dark"), (True, 1.25, "dark"), (False, 1.25, "light")):
            name = f"{theme}-{'rtl' if rtl else 'ltr'}-{scale}"
            results.append(
                run_shell(
                    "DatePicker.qml",
                    host,
                    plugin,
                    f"{host}/{name}",
                    {"FOAMY_RTL": "1" if rtl else "0"},
                    scale=scale,
                    keep_pngs_to=out,
                    suffix=f"{host}-{name}",
                    theme=theme,
                )
            )
    shutil.rmtree(plugin.parent, ignore_errors=True)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
