import QtQuick
import Quickshell
import Quickshell.Io
import "plugin/kit"

ShellRoot {
  id: scene

  property int stage: 0
  property bool failed: false

  function check(ok, detail) {
    if (!ok) {
      failed = true
      console.log("FOAMY FAIL " + detail)
    }
  }
  function finish() {
    console.log("FOAMY RESULT primary selection failures=" + Number(failed))
    console.log("FOAMY DONE")
    Qt.quit()
  }
  Component.onCompleted: {
    // Hold the repeat timer. The first selection must still reach the compositor.
    writer.keyboardDelay.interval = 60000
    writer.offer("1", true)
  }
  FoamyPrimarySelection {
    id: writer
    command: ["test-primary-writer"]
    stdout: SplitParser {
      onRead: function (line) {
        if (scene.stage === 0) {
          scene.check(line === "offer 1", "the first selection reached the clipboard immediately: " + line)
          scene.stage = 4
          writer.keyboardDelay.interval = 50
          writer.offer("12", true)
          writer.offer("123", true)
        } else if (scene.stage === 4) {
          scene.check(line === "offer 123", "a keyboard selection burst publishes only its final value: " + line)
          scene.stage = 1
          writer.offer("123", false)
          // A duplicate must leave this exact process alive to acknowledge.
          writer.signal(10)
        } else if (scene.stage === 1) {
          scene.check(line === "alive", "an identical selection keeps its live owner: " + line)
          scene.stage = 2
          // The compositor terminates the owner when another client takes PRIMARY.
          writer.signal(15)
        } else if (scene.stage === 3) {
          scene.check(line === "offer 123", "a fresh user selection publishes the same text after losing ownership: " + line)
          scene.finish()
        }
      }
    }
    onExited: if (scene.stage === 2) {
      scene.stage = 3
      Qt.callLater(function () {
        writer.offer("123", false)
      })
    }
  }
}
