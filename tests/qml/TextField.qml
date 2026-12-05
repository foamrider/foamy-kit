import QtQuick
import QtTest
import Quickshell
import Quickshell.Io
import qs.Commons as Commons
import "harness"
import "plugin/kit"

// A plain (not masked) SafeTextField through real keys, the mouse and real
// pastes (kit/clipboard.sh with the hostenv.clipboard_fakes() stand-ins,
// never the real clipboard): hiding or disabling drops a paste in flight;
// a paste over a selection, with undo and redo; a late result after a caret
// move or typing is dropped; the caret fits a 34 px field; a long paste
// scrolls to the caret and Home back; middle-click pastes the primary
// selection; a middle release that reaches the editor itself finds it
// read-only and pastes through the helper too, and the field edits and
// selects as before after it; such a release that only ends a left-button
// selection is left to Qt (no paste, the selection stays); the view stays
// where it was scrolled; a key right after it is typed, not taken by a
// window shortcut; the paste is dropped when the field is cleared, loses
// the focus or hides first, and never takes the focus back; pastes stop at
// the default maximumLength; a refused paste
// (too large, endless, failed, stalled) keeps the text and the selection
// and says why; a second Ctrl+V while one runs is ignored; Shift+Insert,
// also of an empty clipboard over a selection; a paste and the typing after
// it are separate undo steps; typing, Backspace, Tab and Shift+Tab, Return.
ShellRoot {
  id: shell
  readonly property string state: Quickshell.env("TEST_CLIPBOARD_STATE")
  property int checks: 0
  property int failures: 0
  property int edits: 0
  property int accepts: 0
  property int finishes: 0
  // Each release the editor itself got: {button, editable}.
  property var releases: []
  // Times the window's shortcut on X ran (it must never take a typed x).
  property int shortcuts: 0
  // Times Qt's press-and-hold time passed on the editor.
  property int holds: 0
  // "cancel": the next time the editor becomes editable again, a handler
  // calls cancelPaste(). "block" or "unblock": the next time the editor becomes read-only, or
  // editable again, a handler loads another text (as a caller's handler
  // of the editor can).
  property string swap: ""
  property var steps: []

  function check(ok, label) {
    checks++
    if (!ok) {
      failures++
      console.log("FOAMY FAIL " + label)
    }
  }
  function eq(actual, expected, label) {
    check(JSON.stringify(actual) === JSON.stringify(expected), label + ": got " + JSON.stringify(actual).slice(0, 200) + ", expected " + JSON.stringify(expected).slice(0, 200))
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
    implicitWidth: 500
    implicitHeight: 250
    color: Commons.Color.background
    SafeTextField {
      id: field
      x: 20
      y: 20
      width: 200
      height: 36
      placeholderText: "Folder path"
      onTextEdited: shell.edits++
      onAccepted: shell.accepts++
      onEditingFinished: shell.finishes++
    }
    Connections {
      target: field.editorItem
      function onReleased(event) {
        shell.releases.push({
          button: event.button,
          editable: !field.editorItem.readOnly
        })
      }
      function onPressAndHold(event) {
        shell.holds++
      }
    }
    Connections {
      target: field.editorItem
      enabled: shell.swap !== ""
      function onReadOnlyChanged() {
        if (shell.swap === "cancel") {
          if (!field.editorItem.readOnly) {
            shell.swap = ""
            field.cancelPaste()
          }
          return
        }
        if (field.editorItem.readOnly !== (shell.swap === "block"))
          return
        var text = shell.swap === "block" ? "NEW" : "NEXT"
        shell.swap = ""
        field.text = text
        field.cursorPosition = 1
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
    // The next stop in the focus chain (Tab).
    Item {
      id: nextStop
      x: 20
      y: 80
      width: 40
      height: 20
      activeFocusOnTab: true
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
  // What the stand-in wl-paste does on the next paste.
  Process {
    id: fixture
  }
  function source(mode, then) {
    fixture.command = ["clipboard-fixture", mode]
    fixture.running = true
    wait.waitFor(function () {
      return !fixture.running
    }, 5000, then, "clipboard-fixture " + mode)
  }
  // `trigger` starts a paste; `then` runs once it has ended.
  function paste(trigger, label, then) {
    trigger()
    check(field.pasteRunning, label + ": the paste runs out of process")
    wait.waitFor(function () {
      return !field.pasteRunning
    }, 10000, then, label + ": the paste ends")
  }
  function ctrlV() {
    key(Qt.Key_V, Qt.ControlModifier)
  }

  // Keys reach the focused item only in the active window.
  Component.onCompleted: wait.waitFor(function () {
    return window.visible && field.Window.window !== null
  }, 5000, function () {
    var w = field.Window.window
    if (!w.active)
      w.requestActivate()
    wait.waitFor(function () {
      return w.active
    }, 5000, function (active) {
      check(active, "the window is active")
      shell.steps = [hidingAndDisabling, selectionUndoRedo, lateAfterMove, lateAfterTyping, caretFits, longPaste, middleClick, middleReleaseAtEditor, keyAfterMiddleRelease, keyAfterPartialShortcut, clickAfterMiddleRelease, selectingMiddleRelease, dragAfterHeldDoubleClick, middleReleaseKeepsScroll, cancelledMiddleRelease, unfocusedMiddleRelease, replacedAfterMiddleRelease, replacedDuringBlock, modeChangeWhileSelecting, lengthLimit, refusedLarge, refusedStream, refusedFailure, refusedStall, secondCtrlV, shiftInsert, separateUndo, typingAndTab]
      shell.next()
    })
  })

  // Each case starts from an empty, shown, enabled, focused field.
  function next() {
    var step = steps.shift()
    if (!step) {
      console.log("FOAMY RESULT checks=" + checks + " failures=" + failures)
      console.log("FOAMY DONE")
      Qt.quit()
      return
    }
    field.visible = true
    field.enabled = true
    field.clear()
    field.pasteError = ""
    field.focusInput()
    edits = 0
    accepts = 0
    finishes = 0
    source("normal", step)
  }

  // Hiding or disabling the field drops a paste in flight, also when it is
  // shown, enabled and focused again before the read ends.
  function hidingAndDisabling() {
    source("delayed", function () {
      ctrlV()
      check(field.pasteRunning, "a slow paste runs before the field is hidden")
      field.visible = false
      field.visible = true
      field.focusInput()
      wait.waitFor(function () {
        return !field.pasteRunning
      }, 10000, function () {
        eq(field.text, "", "hiding the field drops a paste in flight")
        ctrlV()
        check(field.pasteRunning, "a slow paste runs before the field is disabled")
        field.enabled = false
        field.enabled = true
        field.focusInput()
        wait.waitFor(function () {
          return !field.pasteRunning
        }, 10000, function () {
          eq(field.text, "", "disabling the field drops a paste in flight")
          shell.next()
        }, "the disabled paste ends")
      }, "the hidden paste ends")
    })
  }

  // A paste replaces the selection with non-ASCII text, one textEdited, and
  // undo and redo work on it.
  function selectionUndoRedo() {
    field.text = "before-old-after"
    field.select(7, 10)
    source("unicode", function () {
      paste(ctrlV, "Ctrl+V over a selection", function () {
        eq([field.text, shell.edits], ["before-/home/test/Blåbær 📁-after", 1], "a paste replaces the selection, one textEdited")
        field.undo()
        eq(field.text, "before-old-after", "undo takes the paste back")
        field.redo()
        eq(field.text, "before-/home/test/Blåbær 📁-after", "redo puts it back")
        shell.next()
      })
    })
  }

  // A result that arrives after a caret move is dropped.
  function lateAfterMove() {
    field.text = "keep"
    field.cursorPosition = 4
    source("delayed", function () {
      paste(function () {
        ctrlV()
        key(Qt.Key_Left)
      }, "a slow paste, then Left", function () {
        eq(field.text, "keep", "a late result after a caret move is dropped")
        shell.next()
      })
    })
  }

  // A result that arrives after typing is dropped.
  function lateAfterTyping() {
    source("delayed", function () {
      paste(function () {
        ctrlV()
        type("x")
      }, "a slow paste, then typing", function () {
        eq(field.text, "x", "a late result never overwrites newer typing")
        shell.next()
      })
    })
  }

  // In a 34 px field with 7 px side paddings and a 12 px font (a numeric
  // settings field) the caret stays inside the field.
  function caretFits() {
    field.height = 34
    field.leftPadding = 7
    field.rightPadding = 7
    field.font.pixelSize = 12
    field.text = "3600"
    field.cursorPosition = 4
    var editor = field.editorItem
    var caret = editor.mapToItem(field, editor.cursorRectangle.x, editor.cursorRectangle.y)
    check(caret.y >= 0 && caret.y + editor.cursorRectangle.height <= field.height, "the caret fits a 34 px field: top " + caret.y + ", height " + editor.cursorRectangle.height)
    field.height = 36
    shell.next()
  }

  // A long paste scrolls to the caret; Home scrolls back.
  function longPaste() {
    source("long", function () {
      paste(ctrlV, "a 400-character paste", function () {
        eq(field.text.length, 400, "the whole paste lands")
        check(field.contentX > 0, "the field scrolls to the caret: " + field.contentX)
        key(Qt.Key_Home)
        wait.waitFor(function () {
          return field.contentX === 0
        }, 3000, function (ok) {
          check(ok, "Home scrolls back: " + field.contentX)
          shell.next()
        })
      })
    })
  }

  // A middle-click pastes the primary selection.
  function middleClick() {
    paste(function () {
      ev.mouseClick(field, 15, 15, Qt.MiddleButton, Qt.NoModifier, -1)
    }, "middle-click", function () {
      eq(field.text, "folder", "a middle-click pastes")
      check(readFile(shell.state + ".args").indexOf("--primary") >= 0, "from the primary selection")
      shell.next()
    })
  }

  // A middle release that reaches the editor itself, not the field's
  // middle-click area: the editor holds the pointer for another button.
  // Qt then pastes the primary selection on its own, the whole of it on the
  // UI thread, when the editor is editable and has no left press in
  // progress (QQuickTextControlPrivate::mouseReleaseEvent). The offscreen
  // platform has no primary selection, so that read cannot run here; the
  // test checks what the field controls: the editor is read-only when the
  // release arrives, and the text comes from the bounded helper. A press of
  // the back button gives the editor the hold on the pointer. A left press
  // does too, but Qt then selects and pastes nothing at the middle release
  // (selectingMiddleRelease); the chords that paste after a left press
  // need the middle button held while the left one is released, and
  // TestEvent cannot hold two buttons (its release reports none held).
  function chord(position) {
    var editor = field.editorItem
    var at = editor.positionToRectangle(position)
    shell.releases = []
    ev.mousePress(editor, at.x + 1, at.y + at.height / 2, Qt.BackButton, Qt.NoModifier, -1)
    ev.mouseRelease(editor, at.x + 1, at.y + at.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
    eq(shell.releases, [
      {
        button: Qt.MiddleButton,
        editable: false
      }
    ], "the editor is read-only when a middle release reaches it (editable, Qt reads the whole primary selection)")
  }
  function middleReleaseAtEditor() {
    var editor = field.editorItem
    type("one two")
    chord(3)
    wait.waitFor(function () {
      return shell.edits === 8 && !field.pasteRunning
    }, 10000, function () {
      eq([field.text, field.cursorPosition], ["onefolder two", 9], "the release pastes through the helper, where the editor was pressed")
      check(readFile(shell.state + ".args").indexOf("--primary") >= 0, "from the primary selection")
      check(!editor.readOnly && editor.selectByKeyboard && field.inputActiveFocus, "the editor edits again and has the keys")
      key(Qt.Key_Z, Qt.ControlModifier)
      eq(field.text, "one two", "the paste is one undo step, the typing before it is kept")
      // Left-button selection stays Qt's own.
      var y = editor.height / 2
      ev.mousePress(editor, editor.positionToRectangle(4).x, y, Qt.LeftButton, Qt.NoModifier, -1)
      ev.mouseMove(editor, editor.positionToRectangle(6).x, y, -1, Qt.LeftButton, Qt.NoModifier)
      ev.mouseMove(editor, editor.positionToRectangle(7).x, y, -1, Qt.LeftButton, Qt.NoModifier)
      ev.mouseRelease(editor, editor.positionToRectangle(7).x, y, Qt.LeftButton, Qt.NoModifier, -1)
      eq(editor.selectedText, "two", "a left drag selects")
      ev.mouseDoubleClickSequence(editor, editor.positionToRectangle(1).x + 1, y, Qt.LeftButton, Qt.NoModifier, -1)
      eq(editor.selectedText, "one", "a double click selects a word")
      shell.next()
    }, "a middle release at the editor pastes")
  }

  // A key that arrives right after that release, before the event loop
  // turns, is typed where the release pastes; the paste is then late.
  function keyAfterMiddleRelease() {
    type("abcd")
    chord(2)
    // The editor is read-only until then, and a read-only editor leaves
    // the key to the window's shortcut.
    var shortcuts = shell.shortcuts
    type("x")
    eq(field.text, "abxcd", "a key right after the release is typed, at the press")
    eq(shell.shortcuts, shortcuts, "and no window shortcut takes it")
    wait.waitFor(function () {
      return !field.pasteRunning
    }, 10000, function () {
      eq(field.text, "abxcd", "and the paste it overtook is dropped")
      shell.next()
    }, "the overtaken paste ends")
  }

  // The same for a key that has no shortcut override before it: the one
  // after the first key of a two-key shortcut.
  function keyAfterPartialShortcut() {
    type("abcd")
    key(Qt.Key_F8)
    chord(2)
    var shortcuts = shell.shortcuts
    type("a")
    eq([field.text, shell.shortcuts], ["abacd", shortcuts], "a key without a shortcut override, right after the release, is typed at the press")
    wait.waitFor(function () {
      return !field.pasteRunning
    }, 10000, function () {
      eq(field.text, "abacd", "and the paste it overtook is dropped")
      shell.next()
    }, "the overtaken paste ends")
  }

  // A left click that arrives right after that release, before the event
  // loop turns, is the newer gesture: its caret stays and nothing is
  // pasted.
  function clickAfterMiddleRelease() {
    var editor = field.editorItem
    type("abcdefgh")
    chord(2)
    var at = editor.positionToRectangle(6)
    ev.mouseClick(editor, at.x + 1, at.y + at.height / 2, Qt.LeftButton, Qt.NoModifier, -1)
    eq([field.cursorPosition, editor.readOnly], [6, false], "a left click right after the release sets the caret, the editor edits again")
    type("x")
    eq(field.text, "abcdefxgh", "typing goes where that click was")
    turn(function () {
      wait.waitFor(function () {
        return !field.pasteRunning
      }, 10000, function () {
        eq([field.text, field.cursorPosition], ["abcdefxgh", 7], "and the release it overtook pastes nothing")
        field.clear()
        type("abcdefgh")
        chord(2)
        ev.mouseClick(editor, at.x + 1, at.y + at.height / 2, Qt.LeftButton, Qt.NoModifier, -1)
        turn(function () {
          wait.waitFor(function () {
            return !field.pasteRunning
          }, 10000, function () {
            eq([field.text, field.cursorPosition], ["abcdefgh", 6], "the click alone: nothing is pasted, its caret stays")
            // A plain middle click is a newer gesture too: it pastes, at
            // its own place.
            chord(2)
            var point = editor.mapToItem(field, at.x + 1, at.y + at.height / 2)
            ev.mouseClick(field, point.x, point.y, Qt.MiddleButton, Qt.NoModifier, -1)
            turn(function () {
              wait.waitFor(function () {
                return !field.pasteRunning
              }, 10000, function () {
                eq([field.text, field.cursorPosition], ["abcdeffoldergh", 12], "a middle click right after the release pastes where it was clicked")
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
    var editor = field.editorItem
    field.text = "abcdefghij".repeat(40)
    field.cursorPosition = 200
    field.contentX = Math.floor(field.contentX)
    var before = field.contentX
    var seen = editor.positionAt(before + field.width / 4, editor.height / 2)
    var rect = editor.positionToRectangle(seen)
    // Where that character is in the field, as shown now.
    var point = editor.mapToItem(field, rect.x + 1, rect.y + rect.height / 2)
    chord(editor.positionAt(before + field.width / 2, editor.height / 2))
    ev.mouseClick(field, point.x, point.y, Qt.LeftButton, Qt.NoModifier, -1)
    eq([field.cursorPosition, field.contentX], [seen, before], "a click right after the release, in a scrolled text, lands on the character shown there")
    turn(function () {
      wait.waitFor(function () {
        return !field.pasteRunning
      }, 10000, function () {
        eq([field.text.length, field.cursorPosition, field.contentX], [400, seen, before], "and nothing is pasted, the view stays")
        shell.next()
      }, "the overtaken paste ends")
    })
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
  // selection (Qt pastes nothing then): the field leaves it to Qt. Once
  // another button was pressed, Qt selects no more and would paste: the
  // editor is read-only again.
  function selectingMiddleRelease() {
    var editor = field.editorItem
    var y = editor.height / 2
    type("one two")
    shell.releases = []
    ev.mousePress(editor, editor.positionToRectangle(4).x, y, Qt.LeftButton, Qt.NoModifier, -1)
    ev.mouseMove(editor, editor.positionToRectangle(6).x, y, -1, Qt.LeftButton, Qt.NoModifier)
    ev.mouseMove(editor, editor.positionToRectangle(7).x, y, -1, Qt.LeftButton, Qt.NoModifier)
    eq(editor.selectedText, "two", "a left drag selects")
    ev.mouseRelease(editor, editor.positionToRectangle(7).x, y, Qt.MiddleButton, Qt.NoModifier, -1)
    eq(shell.releases, [
      {
        button: Qt.MiddleButton,
        editable: true
      }
    ], "a middle release that ends a left selection leaves the editor alone")
    turn(function () {
      eq([field.text, editor.selectedText, field.pasteRunning, shell.edits], ["one two", "two", false, 7], "the text and the selection stay, nothing is pasted")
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
        return shell.edits === 8 && !field.pasteRunning
      }, 10000, function () {
        eq(field.text, "ofolderne two", "and the release pastes through the helper")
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
            return shell.edits === 9 && !field.pasteRunning
          }, 10000, function () {
            eq(field.text, "ofolderfolderne two", "and that release pastes through the helper")
            shell.next()
          }, "the middle release after a long press pastes")
        }, "Qt's press-and-hold time passes")
      }, "the middle release after another button pastes")
    })
  }

  // The field's press-and-hold handler does not take the hold, so Qt goes
  // on with the left press as without it: a double click held past that
  // time still extends its selection by words when the pointer moves.
  function dragAfterHeldDoubleClick() {
    var editor = field.editorItem
    var y = editor.height / 2
    var x = editor.positionToRectangle(1).x + 1
    type("one two")
    shell.holds = 0
    ev.mouseClick(editor, x, y, Qt.LeftButton, Qt.NoModifier, -1)
    ev.mousePress(editor, x, y, Qt.LeftButton, Qt.NoModifier, -1)
    ev.mouseDoubleClick(editor, x, y, Qt.LeftButton, Qt.NoModifier, -1)
    eq(editor.selectedText, "one", "a double click selects a word, its second press held")
    wait.waitFor(function () {
      return shell.holds === 1
    }, 10000, function () {
      ev.mouseMove(editor, editor.positionToRectangle(5).x, y, -1, Qt.LeftButton, Qt.NoModifier)
      ev.mouseMove(editor, editor.positionToRectangle(6).x, y, -1, Qt.LeftButton, Qt.NoModifier)
      eq(editor.selectedText, "one two", "after Qt's press-and-hold time a drag still extends the selection by words")
      ev.mouseRelease(editor, editor.positionToRectangle(6).x, y, Qt.LeftButton, Qt.NoModifier, -1)
      eq(editor.selectedText, "one two", "and the release keeps it")
      shell.next()
    }, "Qt's press-and-hold time passes on a double click")
  }

  // The block moves the editor's cursor to the end, which scrolls a long
  // text; the view is back where it was when the paste lands in it.
  function middleReleaseKeepsScroll() {
    var editor = field.editorItem
    field.text = "abcdefghij".repeat(40)
    field.cursorPosition = 200
    // A whole pixel: Qt rounds the view's place when text is inserted (an
    // ordinary Ctrl+V does it too).
    field.contentX = Math.floor(field.contentX)
    var before = field.contentX
    check(before > 0 && before < field.contentWidth - field.width, "the long text is scrolled to its middle: " + before)
    var position = editor.positionAt(before + field.width / 2, editor.height / 2)
    chord(position)
    wait.waitFor(function () {
      return shell.edits === 1 && !field.pasteRunning
    }, 10000, function () {
      eq([field.text.length, field.cursorPosition], [406, position + 6], "the release pastes in the view")
      eq(field.contentX, before, "and the view stays where it was scrolled")
      shell.next()
    }, "the middle release in a scrolled field pastes")
  }

  // The paste of a middle release is dropped when the field is cleared,
  // loses the focus or hides before it starts; the editor edits again, and
  // the field does not take the focus back.
  function cancelledMiddleRelease() {
    var editor = field.editorItem
    type("abcd")
    chord(2)
    field.clear()
    turn(function () {
      eq([field.text, field.pasteRunning, editor.readOnly], ["", false, false], "clear() right after the release: nothing is pasted, the editor edits again")
      type("abcd")
      chord(2)
      nextStop.forceActiveFocus()
      turn(function () {
        eq([field.text, field.pasteRunning, editor.readOnly], ["abcd", false, false], "focus moved right after the release: nothing is pasted")
        check(nextStop.activeFocus && !field.inputActiveFocus, "and the field does not take the focus back")
        field.focusInput()
        chord(2)
        field.visible = false
        turn(function () {
          eq([field.text, field.pasteRunning, editor.readOnly], ["abcd", false, false], "hidden right after the release: nothing is pasted")
          field.visible = true
          check(!field.inputActiveFocus, "and the field shown again has not taken the focus")
          field.focusInput()
          type("e")
          eq(field.text, "abcde", "typing works when it is shown again")
          shell.next()
        })
      })
    })
  }

  // A middle release at an editor that does not have the focus, or in a
  // field disabled right after it, reads nothing: the slow stand-in would
  // still be running.
  function unfocusedMiddleRelease() {
    var editor = field.editorItem
    source("delayed", function () {
      type("abcd")
      var at = editor.positionToRectangle(2)
      shell.releases = []
      // The press gives the editor the focus; it goes away before the
      // release.
      ev.mousePress(editor, at.x + 1, at.y + at.height / 2, Qt.BackButton, Qt.NoModifier, -1)
      nextStop.forceActiveFocus()
      ev.mouseRelease(editor, at.x + 1, at.y + at.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
      eq(shell.releases, [
        {
          button: Qt.MiddleButton,
          editable: false
        }
      ], "the editor without the focus is read-only at a middle release too")
      turn(function () {
        eq([field.text, field.pasteRunning, editor.readOnly], ["abcd", false, false], "a release at an editor without the focus: no paste starts, the editor edits again")
        check(nextStop.activeFocus && !field.inputActiveFocus, "and the focus stays where it was")
        // The focus comes back before the block ends: still no paste.
        ev.mousePress(editor, at.x + 1, at.y + at.height / 2, Qt.BackButton, Qt.NoModifier, -1)
        nextStop.forceActiveFocus()
        ev.mouseRelease(editor, at.x + 1, at.y + at.height / 2, Qt.MiddleButton, Qt.NoModifier, -1)
        field.focusInput()
        turn(function () {
          eq([field.text, field.pasteRunning, editor.readOnly], ["abcd", false, false], "the focus back right after such a release: no paste starts")
          chord(2)
          field.enabled = false
          turn(function () {
            eq([field.text, field.pasteRunning, editor.readOnly], ["abcd", false, false], "disabled right after the release: no paste starts")
            field.enabled = true
            shell.next()
          })
        })
      })
    })
  }

  // A caller that replaces the draft right after the release (it loads
  // another item's text): the queued paste belongs to the old text. It is
  // dropped, and the caret or selection the caller set stays.
  function replacedAfterMiddleRelease() {
    var editor = field.editorItem
    type("abcd")
    chord(2)
    field.text = "NEW"
    field.cursorPosition = 1
    turn(function () {
      eq([field.text, field.cursorPosition, field.pasteRunning, editor.readOnly], ["NEW", 1, false, false], "the draft replaced right after the release: nothing is pasted, the new caret stays")
      chord(1)
      field.text = "other text"
      field.select(8, 2)
      turn(function () {
        eq([field.text, field.selectionStart, field.selectionEnd, field.cursorPosition, field.pasteRunning], ["other text", 2, 8, 2, false], "and the new selection stays, with its caret")
        type("x")
        eq(field.text, "otxxt", "typing replaces that selection: the editor edits again")
        // A new text wider than the field, its caret near the start: the
        // view stays at the start too.
        chord(1)
        field.text = "abcdefghij".repeat(40)
        field.cursorPosition = 5
        turn(function () {
          eq([field.cursorPosition, field.contentX], [5, 0], "a long new text keeps its caret and its view")
          shell.next()
        })
      })
    })
  }

  // A handler of the caller that runs while the editor becomes read-only,
  // or editable again, loads another text: the paste is dropped there too,
  // and the handler's caret stays.
  function replacedDuringBlock() {
    var editor = field.editorItem
    type("abcd")
    shell.swap = "block"
    chord(2)
    turn(function () {
      eq([field.text, field.cursorPosition, field.pasteRunning, editor.readOnly, shell.swap], ["NEW", 1, false, false, ""], "a text loaded while the editor became read-only: nothing is pasted, its caret stays")
      field.clear()
      type("abcd")
      shell.swap = "unblock"
      chord(2)
      turn(function () {
        eq([field.text, field.cursorPosition, field.pasteRunning, editor.readOnly, shell.swap], ["NEXT", 1, false, false, ""], "a text loaded while the editor became editable again: nothing is pasted, its caret stays")
        field.clear()
        type("abcd")
        shell.swap = "cancel"
        chord(2)
        turn(function () {
          wait.waitFor(function () {
            return !field.pasteRunning
          }, 10000, function () {
            eq([field.text, editor.readOnly, shell.swap], ["abcd", false, ""], "cancelPaste() while the editor became editable again: nothing is pasted")
            shell.next()
          }, "a cancelled paste ends")
        })
      })
    })
  }

  // Qt reads "selects with the mouse" when it handles the held-back left
  // press, which is at the first move: after a change of mode in between
  // (masked and back) it did not begin to select, and would paste at a
  // middle release. The editor is read-only then.
  function modeChangeWhileSelecting() {
    var editor = field.editorItem
    var y = editor.height / 2
    type("one two")
    shell.releases = []
    ev.mousePress(editor, editor.positionToRectangle(4).x, y, Qt.LeftButton, Qt.NoModifier, -1)
    field.masked = true
    ev.mouseMove(editor, editor.positionToRectangle(6).x, y, -1, Qt.LeftButton, Qt.NoModifier)
    ev.mouseMove(editor, editor.positionToRectangle(7).x, y, -1, Qt.LeftButton, Qt.NoModifier)
    field.masked = false
    field.text = "one two"
    ev.mouseRelease(editor, editor.positionToRectangle(1).x + 1, y, Qt.MiddleButton, Qt.NoModifier, -1)
    eq(shell.releases, [
      {
        button: Qt.MiddleButton,
        editable: false
      }
    ], "after a change of mode during a left press the editor is read-only at a middle release")
    turn(function () {
      wait.waitFor(function () {
        return !field.pasteRunning
      }, 10000, function () {
        check(!editor.readOnly, "and the editor edits again")
        shell.next()
      }, "the paste after the mode change ends")
    })
  }

  // Repeated pastes stop at the default maximumLength (32767); a full
  // field takes nothing more; undo takes the cut paste back.
  function lengthLimit() {
    source("limit", function () {
      paste(ctrlV, "a first 16384-byte paste", function () {
        paste(ctrlV, "a second one", function () {
          eq(field.text.length, 32767, "the second paste is cut at maximumLength")
          paste(ctrlV, "a third one", function () {
            eq(field.text.length, 32767, "a full field takes nothing more")
            field.undo()
            eq(field.text.length, 16384, "undo takes the cut paste back")
            shell.next()
          })
        })
      })
    })
  }

  // A refused paste keeps the text and the selection and says why.
  function refused(mode) {
    field.text = "keep"
    field.selectAll()
    source(mode, function () {
      paste(ctrlV, mode, function () {
        eq([field.text, field.selectionStart, field.selectionEnd], ["keep", 0, 4], mode + ": the text and the selection stay")
        check(field.pasteError !== "", mode + ": the field says why: " + field.pasteError)
        shell.next()
      })
    })
  }
  function refusedLarge() {
    refused("large")
  }
  function refusedStream() {
    refused("stream")
  }
  function refusedFailure() {
    refused("failure")
  }
  function refusedStall() {
    refused("stall")
  }

  // A second Ctrl+V while a paste runs is ignored; undo takes back only
  // the last paste.
  function secondCtrlV() {
    source("delayed", function () {
      paste(function () {
        ctrlV()
        ctrlV()
      }, "Ctrl+V twice", function () {
        eq(field.text, "later", "the second Ctrl+V while a paste runs is ignored")
        source("normal", function () {
          paste(ctrlV, "another paste", function () {
            eq(field.text, "laterfolder", "the next paste lands after it")
            field.undo()
            eq(field.text, "later", "undo takes back only the last paste")
            shell.next()
          })
        })
      })
    })
  }

  // Shift+Insert pastes; an empty clipboard over a selection deletes it.
  function shiftInsert() {
    field.text = "keep"
    field.selectAll()
    source("empty", function () {
      paste(function () {
        key(Qt.Key_Insert, Qt.ShiftModifier)
      }, "Shift+Insert of an empty clipboard", function () {
        eq(field.text, "", "an empty clipboard over a selection deletes it")
        field.text = "keep"
        field.selectAll()
        source("normal", function () {
          paste(function () {
            key(Qt.Key_Insert, Qt.ShiftModifier)
          }, "Shift+Insert", function () {
            eq(field.text, "folder", "Shift+Insert pastes")
            shell.next()
          })
        })
      })
    })
  }

  // A paste and the typing after it are separate undo steps.
  function separateUndo() {
    paste(ctrlV, "a paste", function () {
      type("x")
      eq(field.text, "folderx", "typing after the paste")
      field.undo()
      eq(field.text, "folder", "undo takes back the typing alone")
      field.undo()
      eq(field.text, "", "and then the paste")
      shell.next()
    })
  }

  // Typing, Left and Backspace; Tab leaves (editingFinished once) and
  // Shift+Tab comes back; Return emits accepted and editingFinished.
  function typingAndTab() {
    type("abc")
    eq(field.text, "abc", "typing")
    key(Qt.Key_Left)
    key(Qt.Key_Backspace)
    eq(field.text, "ac", "Left and Backspace")
    key(Qt.Key_Tab)
    wait.waitFor(function () {
      return nextStop.activeFocus
    }, 3000, function (left) {
      check(left && shell.finishes === 1, "Tab moves the focus on and ends the edit once: " + shell.finishes)
      key(Qt.Key_Backtab, Qt.ShiftModifier)
      wait.waitFor(function () {
        return field.inputActiveFocus
      }, 3000, function (back) {
        check(back, "Shift+Tab comes back to the field")
        key(Qt.Key_Return)
        eq([field.text, shell.accepts, shell.finishes], ["ac", 1, 2], "Return emits accepted and editingFinished")
        shell.next()
      })
    })
  }
}
