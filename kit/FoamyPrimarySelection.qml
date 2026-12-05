import QtQuick
import Quickshell.Io

// wl-copy serves the selection until the compositor replaces it. Keep one
// owner in FoamyShared across number fields, including after the selecting popup closes.
Process {
  id: owner
  property string pending: ""
  property bool serving: false
  command: ["/usr/bin/wl-copy", "--foreground", "--primary", "--type", "text/plain;charset=utf-8"]

  function offer(selection: string) {
    if (!selection.length || selection.length > 32767 || Qt.platform.pluginName !== "wayland")
      return
    pending = selection
    if (serving)
      signal(9)
    else
      startPending()
  }
  function startPending() {
    if (running || !pending.length)
      return
    stdinEnabled = true
    running = true
  }
  onStarted: {
    // Send only the latest completed selection, through the owned pipe.
    write(pending)
    stdinEnabled = false
    pending = ""
    serving = true
  }
  onRunningChanged: if (!running) {
    if (!serving) {
      pending = ""
      console.warn("foamy-kit: could not start the primary selection writer")
    }
    serving = false
    if (pending.length)
      Qt.callLater(startPending)
  }
  onExited: function (code, status) {
    if (code !== 0 && status === 0)
      console.warn("foamy-kit: primary selection writer exited with code " + code)
  }
}
