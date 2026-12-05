import QtQuick

// Keep the loading glyph visible when reduced motion stops the animation.
FoamyIcon {
  id: root
  property string idleName: "refresh-cw"
  property bool spinning: false
  name: spinning ? "refresh-cw" : idleName

  RotationAnimation on rotation {
    running: root.spinning && root.visible && !FoamyMotion.reduceMotion
    from: 0
    to: 360
    duration: FoamyMotion.spin
    loops: Animation.Infinite
    onStopped: root.rotation = 0
  }
}
