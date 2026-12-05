import QtQuick
import Quickshell
import qs.Ui

// A simulated 1920x1080 screen: wallpaper, the bar strip on `position`, a
// few widget icons, and the overlay that FakePanelWindow surfaces draw into.
// `anchor` is the plugin's bar button, in a bar window of the host's shape
// (`barWindow`, from FOAMY_BAR_WINDOW, which the harness sets per host):
//   "screen" (Omarchy 4.5): the bar window spans the screen; it is the
//            window this item lives in, so its coordinates are the screen's.
//   "strip"  (Omarchy 4.6): the bar window is the strip alone, on its edge.
//            `anchor` lives in that window (`barWindowItem`), and
//            `barOrigin` is the window's top-left on the screen: a point
//            in the bar window's coordinates (a PopupCard's anchor rect,
//            anchor.mapToItem(window.contentItem)) plus barOrigin is the
//            screen point. The icon drawn on this screen stays where the
//            real one is.
Item {
  id: root
  property string position: "top"
  property int thickness: 34
  property real anchorAlong: 0.78
  property string barWindow: Quickshell.env("FOAMY_BAR_WINDOW") || "screen"
  // Ignored: the bar window's shape follows the host (`barWindow`). Kept so
  // plugin tests written for 4.0 (`fullScreenBar: host === "4.5"`) still
  // load; drop it from them.
  property bool fullScreenBar: true
  property color barColor: Qt.alpha(stripColor, 0.96)
  property color stripColor: "black"
  property color iconColor: "white"
  readonly property bool vertical: position === "left" || position === "right"
  readonly property bool stripWindow: barWindow === "strip"
  readonly property point barOrigin: stripWindow ? Qt.point(position === "right" ? width - thickness : 0, position === "bottom" ? height - thickness : 0) : Qt.point(0, 0)
  readonly property alias overlay: overlay
  readonly property alias content: content
  readonly property Item anchor: barWindowItem ? barWindowItem.anchorItem : anchorIcon
  // The strip bar window (null in "screen" mode). Offscreen Qt keeps a
  // window's first size, so a new size gets a new window. A binding, not
  // Component.onCompleted: the window exists before anything reads `anchor`
  // (a preview takes it once, when it is created).
  readonly property var barWindowItem: stripWindow ? stripBarWindow.createObject(root, {
    implicitWidth: vertical ? thickness : width,
    implicitHeight: vertical ? height : thickness
  }) : null
  property var shownBarWindow: null
  onBarWindowItemChanged: {
    if (shownBarWindow && shownBarWindow !== barWindowItem)
      shownBarWindow.destroy()
    shownBarWindow = barWindowItem
  }

  width: 1920
  height: 1080
  clip: true

  Rectangle {
    anchors.fill: parent
    gradient: Gradient {
      GradientStop {
        position: 0
        color: Qt.darker(root.iconColor, 6.5)
      }
      GradientStop {
        position: 1
        color: Qt.darker(root.iconColor, 3.2)
      }
    }
  }

  Rectangle {
    id: strip
    color: root.barColor
    x: root.position === "right" ? root.width - root.thickness : 0
    y: root.position === "bottom" ? root.height - root.thickness : 0
    width: root.vertical ? root.thickness : root.width
    height: root.vertical ? root.height : root.thickness
    Repeater {
      model: 9
      Rectangle {
        required property int index
        readonly property real along: 0.05 + index * 0.032
        width: 14
        height: 14
        radius: 3
        color: Qt.alpha(root.iconColor, 0.55)
        x: root.vertical ? (root.thickness - width) / 2 : root.width * along
        y: root.vertical ? root.height * along : (root.thickness - height) / 2
      }
    }
  }

  // The plugin button the popup hangs from (drawn here; on a strip bar
  // window the anchor is its twin in that window).
  Rectangle {
    id: anchorIcon
    width: 22
    height: 22
    radius: 5
    color: Qt.alpha(root.iconColor, 0.9)
    x: root.vertical ? strip.x + (root.thickness - width) / 2 : root.width * root.anchorAlong
    y: root.vertical ? root.height * root.anchorAlong : strip.y + (root.thickness - height) / 2
  }

  // Omarchy 4.6's bar window: the strip's size, on its edge. Offscreen Qt
  // has no layer shell to place it, so only its size and the anchor's place
  // in it are real; barOrigin says where it sits on the screen.
  Component {
    id: stripBarWindow
    FloatingWindow {
      readonly property Item anchorItem: stripAnchor
      color: "transparent"
      Item {
        id: stripAnchor
        width: anchorIcon.width
        height: anchorIcon.height
        x: anchorIcon.x - root.barOrigin.x
        y: anchorIcon.y - root.barOrigin.y
      }
    }
  }

  // Preview items drawn in screen coordinates (service toasts, card copies).
  Item {
    id: content
    anchors.fill: parent
    z: 50
  }

  Item {
    id: overlay
    anchors.fill: parent
    z: 100
    Component.onCompleted: FakeDisplay.overlay = overlay
  }
}
