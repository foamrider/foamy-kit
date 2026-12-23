pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.Ui
import "harness"
import "plugin/kit"

ShellRoot {
  id: shell
  property QtObject settingsPopup
  property bool pageDestroyed: false

  MockBar {
    id: mock
  }
  FoamyWait {
    id: wait
  }
  FloatingWindow {
    implicitWidth: 800
    implicitHeight: 600
    ScreenSim {
      id: sim
    }
    Repeater {
      id: panels
      model: 1
      delegate: Item {
        property alias popup: popup
        FoamyPopup {
          id: popup
          anchorItem: sim.anchor
          bar: mock
          open: true
          body: Component {
            PanelKeyCatcher {
              implicitHeight: 300
              property alias field: field
              FoamySettingsPage {
                anchors.fill: parent
                Component.onDestruction: shell.pageDestroyed = true
                SafeTextField {
                  id: field
                  width: 200
                }
              }
            }
          }
        }
      }
    }
  }

  Component.onCompleted: wait.waitFor(() => panels.itemAt(0)?.popup.bodyItem?.Window.window, 2000, ready => {
    if (!ready)
      return Qt.quit()
    const body = panels.itemAt(0).popup.bodyItem
    shell.settingsPopup = panels.itemAt(0).popup
    body.field.focusInput()
    wait.waitFor(() => body.field.inputActiveFocus, 2000, focused => {
      if (!focused)
        return Qt.quit()
      // Unload the panel while its editor still owns the window's focus.
      panels.model = 0
      wait.waitFor(() => shell.pageDestroyed && shell.settingsPopup === null, 2000, destroyed => {
        console.log("FOAMY RESULT focused settings teardown", destroyed)
        console.log("FOAMY DONE")
        Qt.quit()
      }, "settings page and popup destroyed")
    }, "settings editor has active focus")
  }, "settings popup has a window")
}
