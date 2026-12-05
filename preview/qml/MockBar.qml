import QtQuick
import qs.Commons as Commons
import qs.Ui

// Use the selected host's facade so plugins can detect release-specific
// properties and signals. MockFullBar adds the full bar's per-screen sizing.
PluginBarApi {
  id: bar
  pluginId: "foamy.preview"
  moduleName: "foamy.preview"
  position: "top"
  vertical: position === "left" || position === "right"
  barSize: 34
  foreground: Commons.Color.bar.text
  barForeground: Commons.Color.bar.text
  background: Commons.Color.bar.background
  urgent: Commons.Color.bar.active
  fontFamily: "monospace"
  property var lastCard: null
  property var saved: []
  shell: QtObject {
    function updateEntryInline(id, settings) {
      bar.saved = bar.saved.concat([
        {
          id: id,
          settings: settings
        }
      ])
      return true
    }
  }
  _requestPopout: owner => activePopout = owner
  _releasePopout: owner => {
    if (activePopout === owner)
      activePopout = null
  }
  _notePopoutCard: card => lastCard = card
}
