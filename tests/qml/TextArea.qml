import QtQuick
import QtQuick.Controls as Controls
import QtTest
import Quickshell
import Quickshell.Io
import qs.Commons as Commons
import qs.Ui
import "harness"
import "plugin/kit"

// SafeTextArea: Enter and Shift+Enter insert newlines, the keyPressed hook
// (Ctrl+Enter), Tab moves the focus, editingFinished on focus loss, paste
// through kit/clipboard.sh `multiline` and the fake wl-paste (line breaks
// kept, NUL and oversized text refused, cut at maximumLength, a late result
// dropped after newer typing, clear(), focus loss, hiding or disabling;
// hiding clears a paste error and takes the keys of a focused area or
// field, ending its edit once; middle-click pastes the primary
// selection; a middle release that reaches the editor itself finds it
// read-only and pastes through the helper too, with the view where it was
// scrolled, unless it only ends a left-button selection or the area is
// cleared, loses the focus or hides first; a key right after it is typed,
// not taken by a window shortcut), never Qt's own clipboard;
// typing at maximumLength drops the key instead of the text's end; the
// height grows from minimumHeight to
// maximumHeight and then scrolls to the caret; accessibility and the menu;
// `quiet` on both fields (no fill or border at rest, the usual field under
// the cursor or with the focus, the text where a plain field puts it);
// the context menu on either field: opening it is not the end of the edit
// (no editingFinished, the menu's Paste lands), closing it back into the
// field ends nothing, leaving from it ends the edit once.
// FOAMY_RTL=1 mirrors. A shot of the field goes to FOAMY_OUT.
ShellRoot {
  id: shell
  readonly property string host: Quickshell.env("FOAMY_HOST")
  readonly property bool rtl: Quickshell.env("FOAMY_RTL") === "1"
  readonly property string tag: host + "/" + (rtl ? "rtl" : "ltr") + "/" + Quickshell.env("FOAMY_THEME")
  readonly property string state: Quickshell.env("TEST_CLIPBOARD_STATE")
  property int checks: 0
  property int failures: 0
  property int edits: 0
  property int finished: 0
  property int fieldFinished: 0
  property int saves: 0
  property int escapes: 0
  // Each release the area's editor itself got: {button, editable}.
  property var releases: []
  // Times the window's shortcut on X ran (it must never take a typed x).
  property int shortcuts: 0
  // Times Qt's press-and-hold time passed on the editor.
  property int holds: 0
  // "cancel": the next time the editor becomes editable again, a handler
  // calls cancelPaste(). "block" or "unblock": the next time the area's editor becomes
  // read-only, or editable again, a handler loads another text (as a
  // caller's handler of the editor can).
  property string swap: ""
  // inputActiveFocus as each field's editingFinished handler reads it.
  property var areaFocusAtFinish: null
  property var fieldFocusAtFinish: null
  // A maximumLength lowered while the page is created: this root's
  // Component.onCompleted runs before the area's own (Qt completes in
  // reverse creation order), so only the area's completion can cut then.
  property int createdLimit: 32767
  Component.onCompleted: createdLimit = 5

  // A hint tone: between the background and the text, clearly apart from
  // both (a placeholder must not read as typed text in either theme).
  function hintTone(color, text) {
    function lum(c) {
      return 0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b
    }
    var b = lum(FoamyPalette.background)
    var span = lum(text) - b
    var p = lum(color) - b
    return span !== 0 && p / span > 0.3 && p / span < 0.85
  }
  function check(ok, label) {
    checks++
    if (!ok) {
      failures++
      console.log("FOAMY FAIL " + tag + " " + label)
    }
  }
  function eq(actual, expected, label) {
    check(JSON.stringify(actual) === JSON.stringify(expected), label + ": got " + JSON.stringify(actual) + ", expected " + JSON.stringify(expected))
  }
  function near(a, b, t) {
    return Math.abs(a - b) <= (t === undefined ? 1.01 : t)
  }
  function key(k, modifiers) {
    ev.keyClick(k, modifiers === undefined ? Qt.NoModifier : modifiers, -1)
  }
  function type(text) {
    for (var i = 0; i < text.length; i++)
      ev.keyClickChar(text.charAt(i), Qt.NoModifier, -1)
  }
  function readFile(path) {
    var request = new XMLHttpRequest()
    request.open("GET", "file://" + path, false)
    request.send(null)
    return String(request.responseText || "")
  }

  FloatingWindow {
    id: window
    implicitWidth: 800
    implicitHeight: 600
    color: Commons.Color.background

    Rectangle {
      id: card
      x: 20
      y: 20
      width: 380
      height: column.height + 24
      color: Commons.Color.background
      // As in a popup body: the panel's key catcher is the fields' key home.
      readonly property Item foamyKeyHome: keys

      PanelKeyCatcher {
        id: keys
        width: 1
        height: 1
        onCloseRequested: shell.escapes++
      }

      Column {
        id: column
        x: 12
        y: 12
        width: 356
        spacing: 8
        LayoutMirroring.enabled: shell.rtl
        LayoutMirroring.childrenInherit: true

        SafeTextArea {
          id: area
          width: parent.width
          placeholderText: "Description"
          Accessible.name: "Description"
          Accessible.description: "What happened"
          translate: function (key) {
            return "«" + key + "»"
          }
          onTextEdited: shell.edits++
          onEditingFinished: {
            shell.finished++
            shell.areaFocusAtFinish = inputActiveFocus
          }
          onKeyPressed: function (event) {
            if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter) && (event.modifiers & Qt.ControlModifier)) {
              shell.saves++
              event.accepted = true
            }
          }
        }
        SafeTextField {
          id: after
          width: parent.width
          onEditingFinished: {
            shell.fieldFinished++
            shell.fieldFocusAtFinish = inputActiveFocus
          }
        }
        // Qt's own (offscreen, in-process) clipboard, as a native TextEdit reads it.
        TextEdit {
          id: probe
          width: parent.width
          height: 1
          opacity: 0
        }
        // Quiet (text edited in place): no fill or border at rest.
        SafeTextArea {
          id: quietArea
          width: parent.width
          quiet: true
          text: "In place"
        }
        SafeTextField {
          id: quietField
          width: parent.width
          quiet: true
          text: "In place"
        }
        SafeTextArea {
          id: createdArea
          width: parent.width
          text: "abcdefgh"
          maximumLength: shell.createdLimit
        }
      }
    }
    Connections {
      target: area.editorItem
      function onReleased(event) {
        shell.releases.push({
          button: event.button,
          editable: !area.editorItem.readOnly
        })
      }
      function onPressAndHold(event) {
        shell.holds++
      }
    }
    Connections {
      target: area.editorItem
      enabled: shell.swap !== ""
      function onReadOnlyChanged() {
        if (shell.swap === "cancel") {
          if (!area.editorItem.readOnly) {
            shell.swap = ""
            area.cancelPaste()
          }
          return
        }
        if (area.editorItem.readOnly !== (shell.swap === "block"))
          return
        var text = shell.swap === "block" ? "NEW" : "NEXT"
        shell.swap = ""
        area.text = text
        area.cursorPosition = 1
      }
    }
    Shortcut {
      sequence: "X"
      onActivated: shell.shortcuts++
    }
    // A two-key shortcut and a disabled one with the same first key: after
    // F8, Qt sends "a" to the focused item with no shortcut override.
    Shortcut {
      sequence: "F8,B"
      onActivated: shell.shortcuts++
    }
    Shortcut {
      sequence: "F8,A"
      enabled: false
    }
    Item {
      TestEvent {
        id: ev
      }
    }
  }

  FoamyWait {
    id: wait
  }

  // What the fake wl-paste prints next (hostenv.clipboard_fakes()).
  Process {
    id: fixture
  }
  function setClipboard(mode, then) {
    fixture.command = ["clipboard-fixture", mode]
    fixture.running = true
    wait.waitFor(function () {
      return !fixture.running
    }, 5000, then, "clipboard-fixture " + mode)
  }
  function paste(trigger, label, then) {
    trigger()
    check(area.pasteRunning, label + ": the paste runs out of process")
    wait.waitFor(function () {
      return !area.pasteRunning
    }, 10000, then, label + " ends")
  }
  function pasteWith(mode, label, then) {
    setClipboard(mode, function () {
      shell.paste(function () {
        key(Qt.Key_V, Qt.ControlModifier)
      }, label, then)
    })
  }

  Timer {
    running: true
    interval: 300
    onTriggered: shell.typing()
  }

  // Fill and border colour of a field as strings: a colour read from a
  // property can follow later changes of that property.
  function look(field) {
    return [String(field.background.color), String(field.background.borderSpec.color)]
  }
  function sameLook(field, expected) {
    var now = look(field)
    return Qt.colorEqual(now[0], expected[0]) && Qt.colorEqual(now[1], expected[1])
  }

  // `quiet`: at rest neither fill nor border, with the border's width kept
  // (the text sits where a plain field's does); the cursor and the focus
  // show what the plain field of the same type shows then.
  function quietness(field, plain, label) {
    var surface = field.background
    check(Qt.colorEqual(surface.color, "transparent") && Qt.colorEqual(surface.borderSpec.color, "transparent"), label + ": no fill or border at rest")
    eq(surface.borderSpec.widths, plain.background.borderSpec.widths, label + ": the border keeps its width at rest")
    eq([field.leftPadding, field.rightPadding], [plain.leftPadding, plain.rightPadding], label + ": the text sits where a plain field's does")
    plain.hasCursor = true
    var hot = look(plain)
    plain.hasCursor = false
    field.hasCursor = true
    check(!Qt.colorEqual(surface.color, "transparent") && !Qt.colorEqual(surface.borderSpec.color, "transparent"), label + ": the cursor shows the field")
    check(sameLook(field, hot), label + ": under the cursor it looks like a plain field there: got " + look(field) + ", expected " + hot)
    field.hasCursor = false
    plain.focusInput()
    var focused = look(plain)
    field.focusInput()
    check(sameLook(field, focused), label + ": the focus shows the usual focused field: got " + look(field) + ", expected " + focused)
    field.editorItem.focus = false
    check(Qt.colorEqual(surface.color, "transparent"), label + ": at rest again after the focus leaves")
    check(!Qt.colorEqual(plain.background.color, "transparent") || !Qt.colorEqual(plain.background.borderSpec.color, "transparent"), label + ": a plain field keeps its look at rest")
    // Focusing and leaving the plain field ended its edit: the typing checks
    // below count from zero.
    shell.finished = 0
    shell.fieldFinished = 0
    shell.edits = 0
  }

  // [left, right] of `field`'s text, in the field's own coordinates: where
  // it shows.
  function textSpan(field) {
    var e = field.editorItem
    var a = e.mapToItem(field, e.positionToRectangle(0)).x
    var b = e.mapToItem(field, e.positionToRectangle(field.text.length)).x
    return [Math.min(a, b), Math.max(a, b)]
  }

  function typing() {
    // The same text in an area and a field of the same width shows in the
    // same place, inside the paddings. The area used to sit scrolled one
    // padding off: its text one padding too far in, and in RTL the ends of
    // its lines past its edge.
    var areaSpan = textSpan(quietArea), fieldSpan = textSpan(quietField)
    check(near(areaSpan[0], fieldSpan[0]) && near(areaSpan[1], fieldSpan[1]), "an area's text shows where a field's does: " + areaSpan + " vs " + fieldSpan)
    check(areaSpan[0] >= quietArea.leftPadding - 1 && areaSpan[1] <= quietArea.width - quietArea.rightPadding + 1, "an area's text stays inside its paddings: " + areaSpan + " in " + quietArea.width)
    eq([createdArea.maximumLength, createdArea.text], [5, "abcde"], "a maximumLength lowered while the area is created cuts its text")
    shell.quietness(quietArea, area, "quiet area")
    shell.quietness(quietField, after, "quiet field")
    var editor = area.editorItem
    check(editor.Accessible.role === Accessible.EditableText && editor.Accessible.multiLine === true, "accessible as a multi-line edit")
    eq(editor.Accessible.name, "Description", "the editor carries the field's name")
    eq(editor.Accessible.description, "What happened", "the editor carries the field's description")
    area.Accessible.description = ""
    eq(editor.Accessible.description, "Description", "an area with a placeholder and no description has the placeholder as its editor's description")
    area.Accessible.description = "What happened"
    check(near(area.height, area.minimumHeight), "empty: minimumHeight " + area.height)
    area.focusInput()
    check(editor.activeFocus, "the field takes focus")
    type("ab")
    key(Qt.Key_Return)
    type("c")
    key(Qt.Key_Return, Qt.ShiftModifier)
    type("d")
    eq(area.text, "ab\nc\nd", "Enter and Shift+Enter insert newlines")
    eq(shell.edits, 6, "textEdited per typed key")
    key(Qt.Key_Return, Qt.ControlModifier)
    eq([area.text, shell.saves], ["ab\nc\nd", 1], "keyPressed takes Ctrl+Enter (no newline)")
    key(Qt.Key_Tab)
    check(after.inputActiveFocus, "Tab moves the focus to the next field")
    eq(shell.finished, 1, "editingFinished when the field loses the focus")
    eq(shell.areaFocusAtFinish, false, "the area's editingFinished handler reads inputActiveFocus as false")
    area.focusInput()
    eq([shell.fieldFinished, shell.fieldFocusAtFinish], [1, false], "the field's editingFinished handler reads inputActiveFocus as false")
    key(Qt.Key_Tab, Qt.ShiftModifier)
    check(!editor.activeFocus, "Shift+Tab moves the focus back")
    eq(area.text, "ab\nc\nd", "Tab types nothing")
    var menu = editor.Controls.ContextMenu.menu
    var labels = []
    for (var i = 0; i < menu.count; i++) {
      var item = menu.itemAt(i)
      if (item && item.text)
        labels.push(item.text)
    }
    eq(labels, ["«Undo»", "«Redo»", "«Cut»", "«Copy»", "«Paste»", "«Select all»"], "menu labels through translate")
    shell.pasting()
  }

  // Paste: Qt's clipboard is never read; line breaks kept; one textEdited.
  function pasting() {
    probe.text = "sentinel"
    probe.selectAll()
    probe.copy()
    area.clear()
    area.focusInput()
    type("ab")
    key(Qt.Key_Left)
    var edits = shell.edits
    pasteWith("lines", "Ctrl+V", function () {
      eq(area.text, "aone\ntwo\nthreeb", "Ctrl+V pastes with its line breaks, at the caret")
      eq(area.cursorPosition, 14, "caret after the paste")
      eq(shell.edits, edits + 1, "one textEdited per paste")
      eq(readFile(shell.state + ".args"), "[\"--no-newline\",\"--type\",\"text\"]", "wl-paste reads the clipboard")
      area.select(0, 1)
      setClipboard("breaks", function () {
        shell.paste(function () {
          key(Qt.Key_Insert, Qt.ShiftModifier)
        }, "Shift+Insert", function () {
          eq(area.text, "a\nb\n\nc\nd\none\ntwo\nthreeb", "Shift+Insert replaces the selection; CR, U+2029 and CR LF are newlines")
          shell.refused()
        })
      })
    })
  }

  // NUL and oversized text never land, and say why.
  function refused() {
    var before = area.text
    var edits = shell.edits
    pasteWith("nul", "NUL", function () {
      eq(area.text, before, "a NUL paste is refused")
      eq(area.pasteError, "Clipboard text is too large or contains invalid characters.", "NUL: the error says why")
      pasteWith("large", "16385 bytes", function () {
        eq(area.text, before, "an oversized paste is refused")
        eq(area.pasteError, "Clipboard text is too large or contains invalid characters.", "oversized: the error says why")
        eq(shell.edits, edits, "a refused paste edits nothing")
        type("x")
        eq(area.pasteError, "", "typing clears the error")
        shell.limits()
      })
    })
  }

  // maximumLength: a paste is cut to fit (never inside a surrogate pair),
  // typing at the limit drops the key, not the end of the text.
  function limits() {
    area.clear()
    area.maximumLength = 19
    area.focusInput()
    pasteWith("unicode", "paste at the limit", function () {
      // 18 units before the emoji: its two units do not fit, nor half of it.
      eq(area.text, "/home/test/Blåbær ", "a paste stops at maximumLength, by whole code point")
      type("xy")
      eq(area.text, "/home/test/Blåbær x", "typing stops at maximumLength")
      key(Qt.Key_Home)
      type("z")
      key(Qt.Key_Return)
      eq(area.text, "/home/test/Blåbær x", "typing at the limit drops the key, never the text's end")
      area.maximumLength = 10
      eq(area.text, "/home/test", "lowering maximumLength cuts the end")
      // A cut never keeps half of a surrogate pair (the emoji is two units).
      area.maximumLength = 5
      area.text = "abcd\uD83D\uDE00"
      eq([area.text, area.length], ["abcd", 4], "a longer text is cut by whole code point (text, UTF-16 units)")
      area.maximumLength = 32767
      area.text = "abc\uD83D\uDE00"
      area.maximumLength = 4
      eq([area.text, area.length], ["abc", 3], "lowering maximumLength cuts by whole code point (text, UTF-16 units)")
      area.maximumLength = 32767
      shell.late()
    })
  }

  // A result that arrives after newer typing, or after clear(), never lands.
  function late() {
    area.clear()
    area.focusInput()
    setClipboard("delayed", function () {
      key(Qt.Key_V, Qt.ControlModifier)
      check(area.pasteRunning, "a slow paste runs")
      type("typed")
      wait.waitFor(function () {
        return !area.pasteRunning
      }, 10000, function () {
        eq(area.text, "typed", "a late paste never overwrites newer typing")
        key(Qt.Key_V, Qt.ControlModifier)
        check(area.pasteRunning, "another slow paste runs")
        area.clear()
        wait.waitFor(function () {
          return !area.pasteRunning
        }, 10000, function () {
          eq(area.text, "", "clear() drops a paste in flight")
          key(Qt.Key_V, Qt.ControlModifier)
          after.focusInput()
          wait.waitFor(function () {
            return !area.pasteRunning
          }, 10000, function () {
            eq(area.text, "", "losing the focus drops a paste in flight")
            shell.hiding()
          }, "the focus-loss paste ends")
        }, "the cleared paste ends")
      }, "the late paste ends")
    })
  }

  // Hiding or disabling the field drops a paste in flight, even when the
  // field is shown, enabled and focused again before the read ends; hiding
  // also clears a shown paste error. A hidden field keeps no keys: hiding
  // a focused field ends its edit once, and typing then edits nothing.
  function hiding() {
    area.clear()
    area.focusInput()
    var ended = shell.finished
    area.visible = false
    check(!area.inputActiveFocus, "hiding the area drops the keys")
    eq(shell.finished, ended + 1, "hiding the focused area ends its edit once")
    type("x")
    eq(area.text, "", "keys typed while the area is hidden never reach it")
    key(Qt.Key_Escape)
    eq(shell.escapes, 1, "Esc after the focused area hides reaches the panel's key catcher, its key home")
    area.visible = true
    eq([shell.finished, area.inputActiveFocus], [ended + 1, false], "showing the area again ends nothing and takes no keys")
    after.text = ""
    after.focusInput()
    var fieldEnded = shell.fieldFinished
    after.visible = false
    check(!after.inputActiveFocus, "hiding the text field drops the keys")
    eq(shell.fieldFinished, fieldEnded + 1, "hiding the focused text field ends its edit once")
    type("x")
    eq(after.text, "", "keys typed while the text field is hidden never reach it")
    key(Qt.Key_Escape)
    eq(shell.escapes, 2, "Esc after the focused text field hides reaches the key catcher")
    after.visible = true
    // Hidden with its parent: the same.
    area.focusInput()
    ended = shell.finished
    column.visible = false
    eq([area.inputActiveFocus, shell.finished], [false, ended + 1], "hiding the area's parent drops the keys and ends the edit once")
    key(Qt.Key_Escape)
    eq(shell.escapes, 3, "Esc after the area's parent hides reaches the key catcher")
    column.visible = true
    area.focusInput()
    setClipboard("delayed", function () {
      key(Qt.Key_V, Qt.ControlModifier)
      check(area.pasteRunning, "a slow paste runs before the field is hidden")
      area.visible = false
      area.visible = true
      area.focusInput()
      wait.waitFor(function () {
        return !area.pasteRunning
      }, 10000, function () {
        eq([area.text, area.pasteError], ["", ""], "hiding the field drops a paste in flight")
        area.clear()
        key(Qt.Key_V, Qt.ControlModifier)
        check(area.pasteRunning, "a slow paste runs before the field is disabled")
        area.enabled = false
        area.enabled = true
        area.focusInput()
        wait.waitFor(function () {
          return !area.pasteRunning
        }, 10000, function () {
          eq([area.text, area.pasteError], ["", ""], "disabling the field drops a paste in flight")
          pasteWith("nul", "NUL before hiding", function () {
            check(area.pasteError !== "", "a refused paste shows its error")
            area.visible = false
            area.visible = true
            eq(area.pasteError, "", "hiding the field clears the paste error")
            area.clear()
            shell.middle()
          })
        }, "the disabled paste ends")
      }, "the hidden paste ends")
    })
  }

  // Middle-click pastes the primary selection at the click.
  function middle() {
    area.focusInput()
    type("ab")
    var editor = area.editorItem
    var rect = editor.positionToRectangle(1)
    setClipboard("normal", function () {
      shell.paste(function () {
        ev.mouseClick(editor, rect.x + 1, rect.y + rect.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
      }, "middle-click", function () {
        eq(area.text, "afolderb", "middle-click pastes at the click")
        check(readFile(shell.state + ".args").indexOf("--primary") >= 0, "middle-click reads the primary selection")
        probe.text = ""
        probe.paste()
        eq(probe.text, "sentinel", "Qt's clipboard was never written")
        shell.middleReleaseAtEditor()
      })
    })
  }

  // A middle release that reaches the editor itself, not the field's
  // middle-click area (the editor holds the pointer for another button):
  // Qt would paste the primary selection on its own there. As in
  // tests/qml/TextField.qml (its comment says what this can and cannot
  // show offscreen): the editor is read-only when the release arrives, and
  // the text comes from the bounded helper, at the editor's press.
  function middleReleaseAtEditor() {
    var editor = area.editorItem
    var rect = editor.positionToRectangle(1)
    var edits = shell.edits
    shell.releases = []
    ev.mousePress(editor, rect.x + 1, rect.y + rect.height / 2, Qt.BackButton, Qt.NoModifier, -1)
    ev.mouseRelease(editor, rect.x + 1, rect.y + rect.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
    eq(shell.releases, [
      {
        button: Qt.MiddleButton,
        editable: false
      }
    ], "the editor is read-only when a middle release reaches it (editable, Qt reads the whole primary selection)")
    // The editor is read-only until then, and a read-only editor leaves
    // the key to the window's shortcut.
    var shortcuts = shell.shortcuts
    type("x")
    eq(area.text, "axfolderb", "a key right after the release is typed, at the press")
    eq(shell.shortcuts, shortcuts, "and no window shortcut takes it")
    key(Qt.Key_Backspace)
    wait.waitFor(function () {
      return !area.pasteRunning
    }, 10000, function () {
      eq(area.text, "afolderb", "and the paste it overtook is dropped")
      shell.releases = []
      ev.mousePress(editor, rect.x + 1, rect.y + rect.height / 2, Qt.BackButton, Qt.NoModifier, -1)
      ev.mouseRelease(editor, rect.x + 1, rect.y + rect.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
      edits = shell.edits
      wait.waitFor(function () {
        return shell.edits === edits + 1 && !area.pasteRunning
      }, 10000, function () {
        eq([area.text, area.cursorPosition], ["afolderfolderb", 7], "the release pastes through the helper, where the editor was pressed")
        check(!editor.readOnly && area.inputActiveFocus, "the editor edits again and has the keys")
        shell.selectingMiddleRelease()
      }, "a middle release at the editor pastes")
    }, "the overtaken paste ends")
  }

  // Calls `then` after the event loop has turned (a queued end of the
  // block has run by then).
  function turn(then) {
    var timer = Qt.createQmlObject("import QtQuick; Timer { interval: 50 }", shell)
    timer.triggered.connect(function () {
      timer.destroy()
      then()
    })
    timer.start()
  }

  // A middle release while Qt selects with the left button only ends the
  // selection (Qt pastes nothing then): the area leaves it to Qt. Once
  // another button was pressed, Qt selects no more and would paste: the
  // editor is read-only again.
  function selectingMiddleRelease() {
    var editor = area.editorItem
    var y = editor.positionToRectangle(1).y + editor.positionToRectangle(1).height / 2
    var edits = shell.edits
    shell.releases = []
    ev.mousePress(editor, editor.positionToRectangle(1).x, y, Qt.LeftButton, Qt.NoModifier, -1)
    ev.mouseMove(editor, editor.positionToRectangle(4).x, y, -1, Qt.LeftButton, Qt.NoModifier)
    ev.mouseMove(editor, editor.positionToRectangle(7).x, y, -1, Qt.LeftButton, Qt.NoModifier)
    eq(editor.selectedText, "folder", "a left drag selects")
    ev.mouseRelease(editor, editor.positionToRectangle(7).x, y, Qt.MiddleButton, Qt.NoModifier, -1)
    eq(shell.releases, [
      {
        button: Qt.MiddleButton,
        editable: true
      }
    ], "a middle release that ends a left selection leaves the editor alone")
    turn(function () {
      eq([area.text, editor.selectedText, area.pasteRunning, shell.edits], ["afolderfolderb", "folder", false, edits], "the text and the selection stay, nothing is pasted")
      // Left held (a plain press: Qt selects), then the back button
      // pressed: Qt selects no more, a middle release would paste. (The
      // back button stays down: TestEvent's release would end the hold.)
      shell.releases = []
      ev.mousePress(editor, editor.positionToRectangle(1).x + 1, y, Qt.LeftButton, Qt.NoModifier, -1)
      ev.mousePress(editor, editor.positionToRectangle(1).x + 1, y, Qt.BackButton, Qt.NoModifier, -1)
      ev.mouseRelease(editor, editor.positionToRectangle(1).x + 1, y, Qt.MiddleButton, Qt.NoModifier, -1)
      eq(shell.releases, [
        {
          button: Qt.MiddleButton,
          editable: false
        }
      ], "after another button's press the editor is read-only at a middle release")
      wait.waitFor(function () {
        return shell.edits === edits + 1 && !area.pasteRunning
      }, 10000, function () {
        eq(area.text, "afolderfolderfolderb", "and the release pastes through the helper")
        // Left held without a drag: Qt holds the press back and drops it
        // after the press-and-hold time, so it never began to select and
        // would paste at a middle release.
        shell.holds = 0
        shell.releases = []
        ev.mousePress(editor, editor.positionToRectangle(1).x + 1, y, Qt.LeftButton, Qt.NoModifier, -1)
        wait.waitFor(function () {
          return shell.holds === 1
        }, 10000, function () {
          ev.mouseRelease(editor, editor.positionToRectangle(1).x + 1, y, Qt.MiddleButton, Qt.NoModifier, -1)
          eq(shell.releases, [
            {
              button: Qt.MiddleButton,
              editable: false
            }
          ], "after a left press Qt dropped (press and hold) the editor is read-only at a middle release")
          wait.waitFor(function () {
            return shell.edits === edits + 2 && !area.pasteRunning
          }, 10000, function () {
            eq(area.text, "afolderfolderfolderfolderb", "and that release pastes through the helper")
            shell.dragAfterHeldDoubleClick()
          }, "the middle release after a long press pastes")
        }, "Qt's press-and-hold time passes")
      }, "the middle release after another button pastes")
    })
  }

  // The area's press-and-hold handler does not take the hold, so Qt goes
  // on with the left press as without it: a double click held past that
  // time still extends its selection by words when the pointer moves.
  function dragAfterHeldDoubleClick() {
    var editor = area.editorItem
    area.text = "one two"
    var at = editor.positionToRectangle(1)
    var y = at.y + at.height / 2
    shell.holds = 0
    ev.mouseClick(editor, at.x + 1, y, Qt.LeftButton, Qt.NoModifier, -1)
    ev.mousePress(editor, at.x + 1, y, Qt.LeftButton, Qt.NoModifier, -1)
    ev.mouseDoubleClick(editor, at.x + 1, y, Qt.LeftButton, Qt.NoModifier, -1)
    eq(editor.selectedText, "one", "a double click selects a word, its second press held")
    wait.waitFor(function () {
      return shell.holds === 1
    }, 10000, function () {
      ev.mouseMove(editor, editor.positionToRectangle(5).x, y, -1, Qt.LeftButton, Qt.NoModifier)
      ev.mouseMove(editor, editor.positionToRectangle(6).x, y, -1, Qt.LeftButton, Qt.NoModifier)
      eq(editor.selectedText, "one two", "after Qt's press-and-hold time a drag still extends the selection by words")
      ev.mouseRelease(editor, editor.positionToRectangle(6).x, y, Qt.LeftButton, Qt.NoModifier, -1)
      eq(editor.selectedText, "one two", "and the release keeps it")
      shell.middleReleaseKeepsScroll()
    }, "Qt's press-and-hold time passes on a double click")
  }

  // The block moves the editor's cursor to the end, which scrolls a long
  // text; the view is back where it was when the paste lands in it.
  function middleReleaseKeepsScroll() {
    var editor = area.editorItem
    area.text = "line\n".repeat(60)
    area.cursorPosition = 150
    // The column places the fields under the grown area when it is polished.
    turn(function () {
      // A whole pixel, as Qt keeps the view when text is inserted.
      area.contentY = Math.floor(area.contentY)
      var before = area.contentY
      check(before > 0 && before < area.contentHeight - area.height, "the long text is scrolled to its middle: " + before)
      var position = editor.positionAt(editor.leftPadding + 2, before + area.height / 2)
      var rect = editor.positionToRectangle(position)
      var edits = shell.edits
      ev.mousePress(editor, rect.x + 1, rect.y + rect.height / 2, Qt.BackButton, Qt.NoModifier, -1)
      ev.mouseRelease(editor, rect.x + 1, rect.y + rect.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
      wait.waitFor(function () {
        return shell.edits === edits + 1 && !area.pasteRunning
      }, 10000, function () {
        eq([area.text.length, area.cursorPosition], [306, position + 6], "the release pastes in the view")
        eq(area.contentY, before, "and the view stays where it was scrolled")
        shell.cancelledMiddleRelease()
      }, "the middle release in a scrolled area pastes")
    })
  }

  // The paste of a middle release is dropped when the area is cleared,
  // loses the focus or hides before it starts; the editor edits again, and
  // the area does not take the focus back.
  function cancelledMiddleRelease() {
    var editor = area.editorItem
    var chord = function () {
      var rect = editor.positionToRectangle(2)
      ev.mousePress(editor, rect.x + 1, rect.y + rect.height / 2, Qt.BackButton, Qt.NoModifier, -1)
      ev.mouseRelease(editor, rect.x + 1, rect.y + rect.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
      check(editor.readOnly, "the release blocks the editor")
    }
    area.text = "abcd"
    chord()
    area.clear()
    turn(function () {
      eq([area.text, area.pasteRunning, editor.readOnly], ["", false, false], "clear() right after the release: nothing is pasted, the editor edits again")
      type("abcd")
      chord()
      after.focusInput()
      turn(function () {
        eq([area.text, area.pasteRunning, editor.readOnly], ["abcd", false, false], "focus moved right after the release: nothing is pasted")
        check(after.inputActiveFocus && !area.inputActiveFocus, "and the area does not take the focus back")
        area.focusInput()
        chord()
        area.visible = false
        turn(function () {
          eq([area.text, area.pasteRunning, editor.readOnly], ["abcd", false, false], "hidden right after the release: nothing is pasted")
          area.visible = true
          check(!area.inputActiveFocus, "and the area shown again has not taken the focus")
          area.focusInput()
          type("e")
          eq(area.text, "abcde", "typing works when it is shown again")
          // The column puts the shown area back in its place at the next
          // layout pass; a press before that would land on its neighbour.
          turn(function () {
            shell.unfocusedMiddleRelease(chord)
          })
        })
      })
    })
  }

  // A middle release at an editor that does not have the focus, or in an
  // area disabled right after it, reads nothing: the slow stand-in would
  // still be running.
  function unfocusedMiddleRelease(chord) {
    var editor = area.editorItem
    setClipboard("delayed", function () {
      var at = editor.positionToRectangle(2)
      // The press gives the editor the focus; it goes away before the
      // release.
      ev.mousePress(editor, at.x + 1, at.y + at.height / 2, Qt.BackButton, Qt.NoModifier, -1)
      after.focusInput()
      ev.mouseRelease(editor, at.x + 1, at.y + at.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
      check(editor.readOnly, "the editor without the focus is read-only at a middle release too")
      turn(function () {
        eq([area.text, area.pasteRunning, editor.readOnly], ["abcde", false, false], "a release at an editor without the focus: no paste starts, the editor edits again")
        check(after.inputActiveFocus && !area.inputActiveFocus, "and the focus stays where it was")
        // The focus comes back before the block ends: still no paste.
        ev.mousePress(editor, at.x + 1, at.y + at.height / 2, Qt.BackButton, Qt.NoModifier, -1)
        after.focusInput()
        ev.mouseRelease(editor, at.x + 1, at.y + at.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
        area.focusInput()
        turn(function () {
          eq([area.text, area.pasteRunning, editor.readOnly], ["abcde", false, false], "the focus back right after such a release: no paste starts")
          chord()
          area.enabled = false
          turn(function () {
            eq([area.text, area.pasteRunning, editor.readOnly], ["abcde", false, false], "disabled right after the release: no paste starts")
            area.enabled = true
            area.focusInput()
            setClipboard("normal", function () {
              shell.replacedAfterMiddleRelease(chord)
            })
          })
        })
      })
    })
  }

  // A caller that replaces the draft right after the release (it loads
  // another item's text): the queued paste belongs to the old text. It is
  // dropped, and the caret or selection the caller set stays.
  function replacedAfterMiddleRelease(chord) {
    var editor = area.editorItem
    chord()
    area.text = "NEW"
    area.cursorPosition = 1
    turn(function () {
      eq([area.text, area.cursorPosition, area.pasteRunning, editor.readOnly], ["NEW", 1, false, false], "the draft replaced right after the release: nothing is pasted, the new caret stays")
      chord()
      area.text = "other text"
      area.select(8, 2)
      turn(function () {
        eq([area.text, area.selectionStart, area.selectionEnd, area.cursorPosition, area.pasteRunning], ["other text", 2, 8, 2, false], "and the new selection stays, with its caret")
        type("x")
        eq(area.text, "otxxt", "typing replaces that selection: the editor edits again")
        // A new text taller than the area, its caret near the start: the
        // view stays at the start too.
        chord()
        area.text = "line\n".repeat(30)
        area.cursorPosition = 10
        turn(function () {
          eq([area.cursorPosition, area.contentY], [10, 0], "a long new text keeps its caret and its view")
          shell.replacedDuringBlock(chord)
        })
      })
    })
  }

  // A handler of the caller that runs while the editor becomes read-only,
  // or editable again, loads another text: the paste is dropped there too,
  // and the handler's caret stays.
  function replacedDuringBlock(chord) {
    var editor = area.editorItem
    area.text = "abcd"
    shell.swap = "block"
    chord()
    turn(function () {
      eq([area.text, area.cursorPosition, area.pasteRunning, editor.readOnly, shell.swap], ["NEW", 1, false, false, ""], "a text loaded while the editor became read-only: nothing is pasted, its caret stays")
      area.text = "abcd"
      shell.swap = "unblock"
      chord()
      turn(function () {
        eq([area.text, area.cursorPosition, area.pasteRunning, editor.readOnly, shell.swap], ["NEXT", 1, false, false, ""], "a text loaded while the editor became editable again: nothing is pasted, its caret stays")
        area.text = "abcd"
        shell.swap = "cancel"
        chord()
        turn(function () {
          wait.waitFor(function () {
            return !area.pasteRunning
          }, 10000, function () {
            eq([area.text, editor.readOnly, shell.swap], ["abcd", false, ""], "cancelPaste() while the editor became editable again: nothing is pasted")
            shell.keyAfterPartialShortcut(chord)
          }, "a cancelled paste ends")
        })
      })
    })
  }

  // A key that has no shortcut override before it (the one after the first
  // key of a two-key shortcut), right after the release, is typed where
  // the release pastes; the paste is then late.
  function keyAfterPartialShortcut(chord) {
    area.text = "abcd"
    key(Qt.Key_F8)
    chord()
    var shortcuts = shell.shortcuts
    type("a")
    eq([area.text, shell.shortcuts], ["abacd", shortcuts], "a key without a shortcut override, right after the release, is typed at the press")
    wait.waitFor(function () {
      return !area.pasteRunning
    }, 10000, function () {
      eq(area.text, "abacd", "and the paste it overtook is dropped")
      shell.clickAfterMiddleRelease(chord)
    }, "the overtaken paste ends")
  }

  // A left click that arrives right after that release, before the event
  // loop turns, is the newer gesture: its caret stays and nothing is
  // pasted.
  function clickAfterMiddleRelease(chord) {
    var editor = area.editorItem
    area.text = "abcdefgh"
    chord()
    var at = editor.positionToRectangle(6)
    ev.mouseClick(editor, at.x + 1, at.y + at.height / 2, Qt.LeftButton, Qt.NoModifier, -1)
    eq([area.cursorPosition, editor.readOnly], [6, false], "a left click right after the release sets the caret, the editor edits again")
    type("x")
    eq(area.text, "abcdefxgh", "typing goes where that click was")
    turn(function () {
      wait.waitFor(function () {
        return !area.pasteRunning
      }, 10000, function () {
        eq([area.text, area.cursorPosition], ["abcdefxgh", 7], "and the release it overtook pastes nothing")
        area.text = "abcdefgh"
        chord()
        ev.mouseClick(editor, at.x + 1, at.y + at.height / 2, Qt.LeftButton, Qt.NoModifier, -1)
        turn(function () {
          wait.waitFor(function () {
            return !area.pasteRunning
          }, 10000, function () {
            eq([area.text, area.cursorPosition], ["abcdefgh", 6], "the click alone: nothing is pasted, its caret stays")
            // A plain middle click is a newer gesture too: it pastes, at
            // its own place.
            chord()
            var point = editor.mapToItem(area, at.x + 1, at.y + at.height / 2)
            ev.mouseClick(area, point.x, point.y, Qt.MiddleButton, Qt.NoModifier, -1)
            turn(function () {
              wait.waitFor(function () {
                return !area.pasteRunning
              }, 10000, function () {
                eq([area.text, area.cursorPosition], ["abcdeffoldergh", 12], "a middle click right after the release pastes where it was clicked")
                shell.clickInScrolledText()
              }, "the newer middle click's paste ends")
            })
          }, "the overtaken paste ends")
        })
      }, "the overtaken paste ends")
    })
  }

  // The block scrolls a long text to its end for a moment. A click that
  // comes before the block ends still lands on the character the user
  // saw there.
  function clickInScrolledText() {
    var editor = area.editorItem
    area.text = "line\n".repeat(60)
    area.cursorPosition = 150
    turn(function () {
      area.contentY = Math.floor(area.contentY)
      var before = area.contentY
      check(before > 0 && before < area.contentHeight - area.height, "the long text is scrolled to its middle: " + before)
      var seen = editor.positionAt(20, before + area.height / 4)
      var rect = editor.positionToRectangle(seen)
      // Where that character is in the area, as shown now.
      var point = editor.mapToItem(area, rect.x + 1, rect.y + rect.height / 2)
      var press = editor.positionToRectangle(editor.positionAt(20, before + area.height / 2))
      ev.mousePress(editor, press.x + 1, press.y + press.height / 2, Qt.BackButton, Qt.NoModifier, -1)
      ev.mouseRelease(editor, press.x + 1, press.y + press.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
      check(editor.readOnly, "the release blocks the editor")
      ev.mouseClick(area, point.x, point.y, Qt.LeftButton, Qt.NoModifier, -1)
      eq([area.cursorPosition, area.contentY], [seen, before], "a click right after the release, in a scrolled text, lands on the character shown there")
      turn(function () {
        wait.waitFor(function () {
          return !area.pasteRunning
        }, 10000, function () {
          eq([area.text.length, area.cursorPosition, area.contentY], [300, seen, before], "and nothing is pasted, the view stays")
          shell.menus()
        }, "the overtaken paste ends")
      })
    })
  }

  function menus() {
    shell.contextMenu(area, function () {
      return shell.finished
    }, "area", function () {
      shell.contextMenu(after, function () {
        return shell.fieldFinished
      }, "field", function () {
        shell.menuHiding(area, function () {
          return shell.finished
        }, "area", function () {
          shell.menuHiding(after, function () {
            return shell.fieldFinished
          }, "field", shell.sizing)
        })
      })
    })
  }

  // The context menu takes the focus from the field without ending the
  // edit: a caller that saves and hides the field on editingFinished keeps
  // it shown, so the menu's Paste lands. Esc gives the focus back (nothing
  // ends); a press on another field from the menu ends the edit once.
  function contextMenu(field, count, label, then) {
    var editor = field.editorItem
    var menu = editor.Controls.ContextMenu.menu
    var pasteItem = null
    for (var i = 0; i < menu.count; i++) {
      var entry = menu.itemAt(i)
      if (entry && (entry.text === "«Paste»" || entry.text === "Paste"))
        pasteItem = entry
    }
    field.clear()
    field.focusInput()
    type("ab")
    var ended = count()
    var other = field === area ? after : area
    var rightClick = function () {
      ev.mouseClick(editor, editor.width / 2, editor.height / 2, Qt.RightButton, Qt.NoModifier, -1)
    }
    setClipboard("normal", function () {
      rightClick()
      wait.waitFor(function () {
        return menu.opened
      }, 3000, function () {
        check(!editor.activeFocus, label + ": the menu has the focus")
        eq(count(), ended, label + ": opening the menu doesn't end the edit")
        ev.mouseClick(pasteItem, pasteItem.width / 2, pasteItem.height / 2, Qt.LeftButton, Qt.NoModifier, -1)
        wait.waitFor(function () {
          return !menu.visible && !field.pasteRunning
        }, 10000, function () {
          eq([field.text, count(), editor.activeFocus], ["abfolder", ended, true], label + ": the menu's Paste lands, the edit goes on")
          rightClick()
          wait.waitFor(function () {
            return menu.opened
          }, 3000, function () {
            key(Qt.Key_Escape)
            wait.waitFor(function () {
              return !menu.visible
            }, 3000, function () {
              eq([count(), editor.activeFocus], [ended, true], label + ": Esc closes the menu back into the field, nothing ends")
              rightClick()
              wait.waitFor(function () {
                return menu.opened
              }, 3000, function () {
                // Press the other field beside the menu, not under it.
                var target = other.editorItem
                var menuLeft = menu.contentItem.mapToItem(target, 0, 0).x
                ev.mouseClick(target, menuLeft > 12 ? 6 : target.width - 6, target.height / 2, Qt.LeftButton, Qt.NoModifier, -1)
                wait.waitFor(function () {
                  return !menu.visible && count() !== ended
                }, 3000, function () {
                  eq([count(), editor.activeFocus, other.inputActiveFocus], [ended + 1, false, true], label + ": a press on another field from the menu ends the edit once")
                  then()
                }, label + ": the menu closes on a press outside")
              }, label + ": the menu opens again")
            }, label + ": Esc closes the menu")
          }, label + ": the menu opens again")
        }, label + ": the menu's Paste ends")
      }, label + ": a right-click opens the menu")
    })
  }

  // A field hidden while its context menu is open closes the menu, ends its
  // edit once and takes no keys: neither Esc nor the menu gives the hidden
  // field the focus back.
  function menuHiding(field, count, label, then) {
    var editor = field.editorItem
    var menu = editor.Controls.ContextMenu.menu
    field.clear()
    field.focusInput()
    type("ab")
    var ended = count()
    ev.mouseClick(editor, editor.width / 2, editor.height / 2, Qt.RightButton, Qt.NoModifier, -1)
    wait.waitFor(function () {
      return menu.opened
    }, 3000, function () {
      field.visible = false
      wait.waitFor(function () {
        return !menu.visible
      }, 3000, function () {
        key(Qt.Key_Escape)
        type("z")
        eq([field.text, count(), field.inputActiveFocus], ["ab", ended + 1, false], label + ": hidden with its menu open, the field ends its edit once and takes no keys")
        field.visible = true
        field.clear()
        then()
      }, label + ": hiding the field closes its menu")
    }, label + ": a right-click opens the menu")
  }

  // The height follows the text up to maximumHeight, then the field scrolls
  // to keep the caret in view.
  function sizing() {
    area.clear()
    area.focusInput()
    var minimum = area.height
    for (var i = 0; i < 3; i++) {
      type("line")
      key(Qt.Key_Return)
    }
    check(area.height > minimum && area.height < area.maximumHeight, "grows with its lines " + [minimum, area.height])
    for (i = 0; i < 12; i++) {
      type("more")
      key(Qt.Key_Return)
    }
    type("end")
    check(near(area.height, area.maximumHeight), "stops at maximumHeight " + area.height)
    check(area.contentHeight > area.height && area.contentY > 0, "scrolls past it " + [area.contentHeight, area.contentY])
    var editor = area.editorItem
    var caret = editor.cursorRectangle
    check(caret.y >= area.contentY - 0.5 && caret.y + caret.height <= area.contentY + area.height + 0.5, "the caret line is in view " + [caret.y, area.contentY])
    key(Qt.Key_Home, Qt.ControlModifier)
    check(near(area.contentY, 0), "Ctrl+Home scrolls back to the top " + area.contentY)
    var long = "word ".repeat(40)
    area.text = long
    check(editor.lineCount > 1 && editor.contentWidth <= editor.width, "long lines wrap inside the field " + [editor.lineCount, editor.contentWidth, editor.width])
    area.text = "short"
    var left = editor.positionToRectangle(0).x
    var right = editor.positionToRectangle(5).x
    if (shell.rtl)
      check(near(right, editor.width - editor.rightPadding, 1.5), "RTL: text ends at the right padding " + [right, editor.width - editor.rightPadding])
    else
      check(near(left, editor.leftPadding, 1.5), "LTR: text starts at the padding " + left)
    check(hintTone(area.placeholderTextColor, area.foreground), "the placeholder is a hint tone " + [area.placeholderTextColor, area.foreground, FoamyPalette.background])
    area.text = "First line\nSecond line"
    area.select(0, 5)
    wait.after(50, function () {
      card.grabToImage(function (result) {
        check(result.saveToFile(Quickshell.env("FOAMY_OUT") + "/text-area.png"), "saved text-area")
        console.log("FOAMY RESULT " + tag + " checks=" + checks + " failures=" + failures)
        console.log("FOAMY DONE")
        Qt.quit()
      })
    })
  }
}
