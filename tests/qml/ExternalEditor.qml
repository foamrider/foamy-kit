import QtQuick
import Quickshell
import "plugin/kit" as Kit

ShellRoot {
  id: root
  property int index: 0
  readonly property var cases: ["unicode", "warnings", "cancel", "overflow", "nonfinite", "duplicate", "failed", "unicode"]
  Kit.FoamyExternalEditor {
    id: editor
    scriptPath: Quickshell.env("EDITOR_SCRIPT")
    onFinished: changes => root.settle(changes)
    onFailed: root.settle(null)
  }
  function proceed() {
    if (index === cases.length) {
      console.log("FOAMY RESULT editor data, cancellation, refusals and recovery passed")
      console.log("FOAMY DONE")
      Qt.quit()
      return
    }
    if (!editor.open(cases[index], {
      name: "Åse 🤝"
    }, "no") || editor.open("duplicate", {}, "en"))
      fail("an open editor must own its request")
  }
  function settle(changes) {
    const expected = (cases[index] === "unicode" || cases[index] === "warnings") ? {
      name: "Åse 🤝"
    } : cases[index] === "cancel" ? {} : null
    if (JSON.stringify(changes) !== JSON.stringify(expected)) {
      fail(cases[index] + ": unexpected result " + JSON.stringify(changes))
      return
    }
    ++index
    Qt.callLater(proceed)
  }
  function fail(reason) {
    console.log("FOAMY FAIL " + reason)
    Qt.quit()
  }
  Component.onCompleted: {
    if (editor.open("unicode", {
      name: "Å".repeat(4096)
    }, "en")) {
      fail("oversized input was accepted")
      return
    }
    proceed()
  }
}
