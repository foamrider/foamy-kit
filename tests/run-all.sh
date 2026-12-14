#!/bin/bash
# Run every foamy-kit test. Needs qs (Quickshell), node, python3, git, and
# an installed Omarchy 4.5 or 4.6 shell for the trio Before. Set
# FOAMY_HOST_45 or FOAMY_HOST_46 to add an extracted shell to the matrix.
# test_native.py also needs rustup with the toolchain in
# kit/rust/rust-toolchain.toml, file(1), and qemu-aarch64 binfmt for the
# aarch64 runs (each skipped with a SKIP line when missing).
set -uo pipefail
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" || exit 1
status=0
# Each run records its test file (the last argument), so the check at the
# end can fail on a test file that no line here runs.
ran=()
run() {
  echo "== $*"
  ran+=("${!#}")
  "$@" || status=1
}
run node prefs.test.cjs
run node native.test.cjs
run node text.test.cjs
run node schedule.test.cjs
run node calendar.test.cjs
run node i18n.test.cjs
run python3 -I test_sync_check.py
run python3 -I test_validate.py
run python3 -I test_native.py
run python3 -I test_geometry.py
run python3 -I test_runtime.py
run python3 -I test_features.py
run python3 -I test_lifecycle.py
run python3 -I test_collector.py
run python3 -I test_external_editor.py
run python3 -I test_ipc_cli.py
run python3 -I test_compare.py
run /usr/bin/python3 -I test_foamy_editor.py
run python3 -I test_clipboard.py
run python3 -I test_clipboard_reader.py
run python3 -I test_harness.py
run python3 -I test_isolation.py
run python3 -I test_fake_nm.py
run python3 -I test_helpers.py
run python3 -I test_i18n_runtime.py
run python3 -I test_band.py
run python3 -I test_band_field.py
run python3 -I test_click_away.py
run python3 -I test_popup_keys.py
run python3 -I test_menu.py
run python3 -I test_date_picker.py
run python3 -I test_settings_header.py
run python3 -I test_components.py
run python3 -I test_button_states.py
run python3 -I test_rows.py
run python3 -I test_tabs.py
run python3 -I test_keys_border.py
run python3 -I test_ui_font.py
run python3 -I test_masked.py
run python3 -I test_text_field.py
run python3 -I test_text_runs.py
run python3 -I test_text_area.py
run python3 -I test_schedule.py
run python3 -I test_clock.py
run python3 -I test_wheel.py
run python3 -I test_preview.py
run python3 -I test_trio.py
for file in test_*.py *.test.cjs; do
  [[ " ${ran[*]} " == *" $file "* ]] || {
    echo "FAIL $file is not run by run-all.sh"
    status=1
  }
done
echo
if ((status == 0)); then echo "ALL TESTS PASSED"; else echo "SOME TESTS FAILED"; fi
exit $status
