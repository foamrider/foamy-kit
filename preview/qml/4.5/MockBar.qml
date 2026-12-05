import QtQuick

// The 4.5 facade delegates this operation to the bar. A plugin can call
// it as soon as it receives its facade, including during QML construction.
MockBarBase {
  id: bar
  _setCenterHoverRevealSuppressed: value => bar._centerHoverRevealSuppressed = value
}
