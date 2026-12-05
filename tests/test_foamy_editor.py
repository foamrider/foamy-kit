#!/usr/bin/python3
"""Exercise the envelope without GTK, or the editor on a private Broadway display."""

import contextlib
import io
import json
import re
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "kit"))
sys.path.insert(0, str(HERE))
import foamy_editor as editor
from gtk_display import descendants, private_display

TEXT = editor.TextField("name", "_Name", 4, re.compile(r".*", re.DOTALL), "Use four letters.", lambda tr: "")
SECTION = editor.Section(
    "Edit",
    (
        TEXT,
        editor.ToggleField("on", "_Enabled"),
        editor.ChoiceField("mode", "_Mode", {"dim": "Dim", "busy": "Busy"}, "dim"),
        editor.WeekFields(),
    ),
)


def read(values=None, **extra):
    data = {"section": "form", "values": {} if values is None else values, "language": "en"} | extra
    return (json.dumps(data) + "\n").encode()


class Protocol(unittest.TestCase):
    def test_envelope_limit_and_defaults(self):
        data = read({"scheduleSunday": "23:00-24:00", "name": "demo", "on": True})
        _, values, language = editor.read_request(io.BytesIO(data.rjust(4096)), {"form": SECTION})
        self.assertEqual(language, "en")
        self.assertEqual(values["scheduleSunday"], "23:00-24:00")
        self.assertEqual(values["scheduleSaturday"], "")
        self.assertEqual(values["name"], "demo")
        self.assertIs(values["on"], True)

    def test_rejects_invalid_envelope_and_initial_values(self):
        for data in (
            read().rjust(4097),
            read()[:-1],
            b"\xff\n",
            read(section=[]),
            read(language="../en"),
            read(extra=1),
            read([]),
            read({"extra": ""}),
            read({"name": "abcde"}),
            read({"name": 42}),
            read({"name": "\x00"}),
            read({"name": "\udfff"}),
            read({"on": 1}),
            read({"scheduleMonday": "24:00-08:00"}),
            read({"scheduleSunday": "00:00-24:01"}),
        ):
            with self.subTest(data=data[-100:]), self.assertRaises(ValueError):
                editor.read_request(io.BytesIO(data), {"form": SECTION})


class Widgets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(private_display())
        cls.Gtk = editor.gtk4()

    def open_form(self):
        section, values, _ = editor.read_request(io.BytesIO(read()), {"form": SECTION})
        form = editor.Editor(section, values, lambda key: key)
        form.window.set_default_size(320, 284)
        self.addCleanup(form.window.destroy)
        form.window.present()
        return form

    def test_checked_days_keep_drafts_and_emit_only_changed_ranges(self):
        from gi.repository import GLib

        data = read({"scheduleMonday": "22:00-02:00", "scheduleSunday": "09:00-09:00"})
        errors = []

        def edit():
            window = self.Gtk.Window.get_toplevels().get_item(0)
            try:
                nodes = list(descendants(window))
                days = {w.get_label(): w for w in nodes if isinstance(w, self.Gtk.CheckButton)}
                monday = days["_Monday"]
                grid = monday.get_parent()
                monday.set_active(False)
                self.assertFalse(grid.get_child_at(1, 1).get_sensitive())
                monday.set_active(True)
                self.assertEqual(grid.get_child_at(1, 1).get_text(), "22:00")
                grid.get_child_at(2, 1).set_text("24:00")
                days["_Tuesday"].set_active(True)
                grid.get_child_at(2, 2).set_text("03:30")
                days["Su_nday"].set_active(False)
                choice = next(w for w in nodes if isinstance(w, self.Gtk.DropDown))
                choice.set_selected(1)
                window.get_default_widget().emit("clicked")
            except Exception as error:
                errors.append(error)
            finally:
                window.close()
            return False

        GLib.idle_add(edit)
        stdout = io.StringIO()
        with patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(data))), contextlib.redirect_stdout(stdout):
            self.assertEqual(editor.run_editor({"form": SECTION}, lambda _language: lambda key: key), 0)
        if errors:
            raise errors[0]
        self.assertEqual(
            json.loads(stdout.getvalue()),
            {"scheduleMonday": "22:00-24:00", "scheduleTuesday": "06:00-03:30", "scheduleSunday": "", "mode": "busy"},
        )

    def test_valid_unicode_draft_can_be_shortened_after_exceeding_the_reply_limit(self):
        field = editor.TextField("name", "_Name", 1000, re.compile(r".*"), "Invalid name.", lambda tr: "")
        form = editor.Editor(editor.Section("Edit", (field,)), {"name": ""}, lambda key: key)
        self.addCleanup(form.window.destroy)
        form.window.present()
        entry = next(w for w in descendants(form.window) if isinstance(w, self.Gtk.Entry))
        entry.set_text("é" * 700)
        form.window.get_default_widget().emit("clicked")
        self.assertTrue(form.window.get_visible(), "the oversized draft was discarded")
        self.assertEqual(entry.get_text(), "é" * 700)
        self.assertTrue(form.error.get_visible())
        self.assertIsNone(form.result)
        entry.set_text("été")
        form.window.get_default_widget().emit("clicked")
        self.assertEqual(form.result, {"name": "été"})

    def test_oversized_text_stays_invalid_and_an_overlong_paste_never_saves_a_prefix(self):
        form = self.open_form()
        entry = next(w for w in descendants(form.window) if isinstance(w, self.Gtk.Entry))
        entry.set_text("abcd hello")
        save = form.window.get_default_widget()
        save.emit("clicked")
        self.assertTrue(form.window.get_visible())
        self.assertTrue(form.window.get_focus().is_ancestor(entry))
        self.assertEqual(form.error.get_text(), "Use four letters.")
        entry.set_text(" ab ")
        save.emit("clicked")
        self.assertEqual(form.result, {"name": "ab"})

    def test_end_row_mnemonic_and_validation_reveal_the_whole_focused_entry(self):
        from gi.repository import GLib

        form = self.open_form()
        sunday = next(
            w for w in descendants(form.window) if isinstance(w, self.Gtk.CheckButton) and w.get_label() == "Su_nday"
        )
        sunday.mnemonic_activate(False)
        start = sunday.get_parent().get_child_at(1, 7)
        self.assertTrue(start.get_sensitive())
        self.assertTrue(self.Gtk.test_accessible_has_property(start, self.Gtk.AccessibleProperty.LABEL))
        self.assertTrue(form.window.child_focus(self.Gtk.DirectionType.TAB_FORWARD))
        self.assertTrue(form.window.get_focus().is_ancestor(start))
        start.set_text("24:00")
        form.window.get_default_widget().emit("clicked")

        # Wait for actual frame allocation, with a deadline even if the display stops producing frames.
        loop = GLib.MainLoop()

        def after_paint(_clock):
            ok, bounds = start.compute_bounds(form.viewport)
            if (
                ok
                and bounds.get_height() > 2
                and bounds.get_y() >= 0
                and bounds.get_y() + bounds.get_height() <= form.viewport.get_height()
            ):
                loop.quit()

        def deadline():
            loop.quit()
            return True

        clock = form.window.get_frame_clock()
        signal = clock.connect("after-paint", after_paint)
        timeout = GLib.timeout_add(2000, deadline)
        try:
            loop.run()
        finally:
            GLib.source_remove(timeout)
            clock.disconnect(signal)
        ok, bounds = start.compute_bounds(form.viewport)
        self.assertTrue(ok)
        self.assertGreater(bounds.get_height(), 2)
        self.assertLessEqual(form.window.get_height(), 284)
        self.assertGreaterEqual(bounds.get_y(), 0)
        self.assertLessEqual(
            bounds.get_y() + bounds.get_height(), form.viewport.get_height(), "last day's entry is clipped"
        )
        self.assertTrue(form.error.get_visible())
        self.assertEqual(form.error.get_text(), editor.TIME_ERROR)


if __name__ == "__main__":
    unittest.main(defaultTest=(Protocol.__name__, Widgets.__name__))
