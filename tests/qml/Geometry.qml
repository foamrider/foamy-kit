import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "harness"
import "plugin/kit"

// FoamyPopup / FoamyPopupCard placement against a mock bar, for every bar
// position, in the host's bar window: one that spans the screen on Omarchy
// 4.5, one the size of the strip on its edge on 4.6 (FOAMY_BAR_WINDOW).
ShellRoot {
  id: shell
  readonly property string out: Quickshell.env("FOAMY_OUT")
  readonly property string host: Quickshell.env("FOAMY_HOST")
  readonly property string barWindowShape: Quickshell.env("FOAMY_BAR_WINDOW")
  readonly property int stripThickness: 34
  readonly property int screenW: 1920
  readonly property int screenH: 1080
  property string position: "top"
  property int failures: 0
  property int checks: 0

  function check(ok, label) {
    checks++
    if (!ok) {
      failures++
      console.log("FOAMY FAIL " + label)
    }
  }
  function near(a, b) {
    return Math.abs(a - b) <= 1
  }

  FloatingWindow {
    id: screenWindow
    implicitWidth: shell.screenW
    implicitHeight: shell.screenH
    color: "black"
    ScreenSim {
      id: sim
      position: shell.position
      thickness: shell.stripThickness
      stripColor: Commons.Color.background
      iconColor: Commons.Color.foreground
    }
  }

  readonly property Item anchorItem: sim.anchor

  MockBar {
    id: facadeBar
    position: shell.position
    barSize: shell.stripThickness
  }
  MockFullBar {
    id: fullBar
    position: shell.position
    barSize: shell.stripThickness
    barSizes: ({
        "FOAMY-1": 44
      })
  }

  Component {
    id: tallPopup
    FoamyPopup {
      // default (kit 0.4.0): only the screen limits the card
      body: Component {
        Rectangle {
          implicitHeight: 3000
          color: "transparent"
        }
      }
    }
  }
  Component {
    id: cappedPopup
    FoamyPopup {
      maxHeight: FoamyStyle.popupMaxHeight
      body: Component {
        Rectangle {
          implicitHeight: 3000
          color: "transparent"
        }
      }
    }
  }
  Component {
    id: standardPopup
    FoamyPopup {
      body: Component {
        Column {
          property bool built: true
          spacing: FoamyStyle.gap
          FoamyHeader {
            width: parent.width
            iconName: "monitor"
            title: "Geometry"
            meta: shell.position + " bar"
          }
        }
      }
    }
  }
  Component {
    id: card
    FoamyPopupCard {
      body: Component {
        Rectangle {
          implicitHeight: 2400
          color: "transparent"
        }
      }
      contentHeight: fittedContentHeight(bodyImplicitHeight)
    }
  }
  // The negative control: the old forked 4.0 popup, which must misplace.
  readonly property Component forkComponent: Qt.createComponent(Qt.resolvedUrl("fork/ForkedPopup.qml"))

  // Expected bar strip thickness for `bar`.
  function thicknessFor(bar) {
    return typeof bar.barSizeFor === "function" ? bar.barSizeFor("FOAMY-1") : bar.barSize
  }

  function checkPlacement(label, x, y, w, h, t, popup) {
    var gap = popup.gap, margin = popup.margin
    var vertical = position === "left" || position === "right"
    var expectedAvail = screenH - (vertical ? margin * 2 : t + gap + margin)
    check(near(popup.availableCardHeight, expectedAvail), label + " availableCardHeight " + popup.availableCardHeight + " expected " + expectedAvail)
    check(popup.availableCardHeight > screenH / 2, label + " available height is sane (" + popup.availableCardHeight + ")")
    if (position === "top")
      check(near(y, t + gap), label + " top: card y " + y + " expected " + (t + gap))
    if (position === "bottom")
      check(near(y + h, screenH - t - gap), label + " bottom: card bottom " + (y + h) + " expected " + (screenH - t - gap))
    if (position === "left")
      check(near(x, t + gap), label + " left: card x " + x + " expected " + (t + gap))
    if (position === "right")
      check(near(x + w, screenW - t - gap), label + " right: card right " + (x + w) + " expected " + (screenW - t - gap))
    check(x >= 0 && y >= 0 && x + w <= screenW && y + h <= screenH, label + " card is on screen " + [x, y, w, h])
  }

  // The bar window the anchor lives in has the host's shape.
  function checkBarWindow(label) {
    var win = anchorItem.QsWindow.window
    var vertical = position === "left" || position === "right"
    var expected = barWindowShape === "strip" ? (vertical ? [stripThickness, screenH] : [screenW, stripThickness]) : [screenW, screenH]
    check(barWindowShape === "strip" || barWindowShape === "screen", label + " FOAMY_BAR_WINDOW is strip or screen: " + barWindowShape)
    check(win !== null && win.width === expected[0] && win.height === expected[1], label + " bar window " + (win ? win.width + "x" + win.height : "none") + " expected " + expected.join("x"))
    // The bar button lies inside its window, as a real bar's does.
    var icon = win ? anchorItem.mapToItem(win.contentItem, 0, 0) : Qt.point(-1, -1)
    check(win !== null && icon.x >= 0 && icon.y >= 0 && icon.x + anchorItem.width <= win.width && icon.y + anchorItem.height <= win.height, label + " bar button inside its bar window at " + icon.x + "," + icon.y)
  }

  // A PopupCard is placed by its anchor rect, in the bar window's
  // coordinates; sim.barOrigin is that window's top-left on the screen.
  // The card must be on screen and hang from its icon on the screen side,
  // past the icon's inner edge by at most `reach`.
  function checkCardOnScreen(label, p, t) {
    var win = anchorItem.QsWindow.window
    var origin = sim.barOrigin || Qt.point(0, 0)
    var icon = anchorItem.mapToItem(win.contentItem, 0, 0)
    var ix = origin.x + icon.x, iy = origin.y + icon.y
    var x = origin.x + p.anchor.rect.x, y = origin.y + p.anchor.rect.y
    var w = p.implicitWidth, h = p.implicitHeight
    var reach = 16
    check(x >= 0 && y >= 0 && x + w <= screenW && y + h <= screenH, label + " PopupCard on screen " + [x, y, w, h])
    if (position === "top")
      check(y >= iy + anchorItem.height && y - (iy + anchorItem.height) <= reach, label + " PopupCard below its icon: y " + y + ", icon bottom " + (iy + anchorItem.height))
    if (position === "bottom")
      check(y + h <= iy && iy - (y + h) <= reach, label + " PopupCard above its icon: bottom " + (y + h) + ", icon top " + iy)
    if (position === "left")
      check(x >= ix + anchorItem.width && x - (ix + anchorItem.width) <= reach, label + " PopupCard right of its icon: x " + x + ", icon right " + (ix + anchorItem.width))
    if (position === "right")
      check(x + w <= ix && ix - (x + w) <= reach, label + " PopupCard left of its icon: right " + (x + w) + ", icon left " + ix)
  }

  property var cases: []
  property int step: 0
  property var current: null
  property string currentLabel: ""
  property var currentBar: null
  property string currentKind: ""

  Component.onCompleted: {
    check(("sessionLocked" in facadeBar) === (host === "4.6"), "sessionLocked matches the host facade")
    check(("barHidden" in facadeBar) === (host === "4.6"), "barHidden matches the host facade")
    check(("centerSectionRevealHeld" in facadeBar) === (host === "4.5"), "centerSectionRevealHeld matches the host facade")
    var canSuppress = typeof facadeBar.setCenterHoverRevealSuppressed === "function"
    check(canSuppress === (host === "4.5"), "center hover suppression matches the host facade")
    if (canSuppress) {
      facadeBar.setCenterHoverRevealSuppressed(true)
      check(facadeBar.centerHoverRevealSuppressed, "a plugin can suppress the 4.5 center hover reveal")
      facadeBar.setCenterHoverRevealSuppressed(false)
      check(!facadeBar.centerHoverRevealSuppressed, "a plugin can release the 4.5 center hover reveal")
    }
    check(forkComponent.status === Component.Ready, "negative control loaded: " + forkComponent.errorString())
    Style.cornerRadius = 6
    var positions = ["top", "bottom", "left", "right"]
    var list = []
    for (var i = 0; i < positions.length; i++) {
      list.push({
        position: positions[i],
        kind: "tall",
        bar: "facade"
      })
      list.push({
        position: positions[i],
        kind: "tall",
        bar: "full"
      })
      list.push({
        position: positions[i],
        kind: "standard",
        bar: "facade"
      })
      list.push({
        position: positions[i],
        kind: "card",
        bar: "facade"
      })
      list.push({
        position: positions[i],
        kind: "capped",
        bar: "facade"
      })
      list.push({
        position: positions[i],
        kind: "fork",
        bar: "facade"
      })
    }
    cases = list
    runner.start()
  }

  Timer {
    id: runner
    interval: 120
    onTriggered: shell.begin()
  }
  Timer {
    id: settle
    interval: 450
    onTriggered: shell.measure()
  }

  function begin() {
    if (step >= cases.length) {
      finish()
      return
    }
    var c = cases[step]
    position = c.position
    currentBar = c.bar === "full" ? fullBar : facadeBar
    currentKind = c.kind
    currentLabel = host + "/" + c.position + "/" + c.kind + "/" + c.bar
    var props = {
      anchorItem: shell.anchorItem,
      bar: currentBar,
      open: false
    }
    if (c.kind === "fork") {
      current = forkComponent.createObject(shell, props)
      current.contentHeight = current.fittedContentHeight(3000)
      current.open = true
    } else {
      var components = {
        tall: tallPopup,
        standard: standardPopup,
        card: card,
        capped: cappedPopup
      }
      current = components[c.kind].createObject(shell, props)
      if (c.kind === "standard") {
        check(current.bodyItem === null, currentLabel + " body is lazy (not built before open)")
        // A plugin that needs its body before the first open (to reach its
        // items or measure them) calls ensureBody().
        var early = standardPopup.createObject(shell, props)
        var built = early.ensureBody()
        check(built !== null && early.bodyItem === built && built.built === true && !early.open, currentLabel + " ensureBody() builds the body without opening")
        early.destroy()
      }
      current.open = true
    }
    settle.start()
  }

  function measure() {
    var p = current
    var t = thicknessFor(currentBar)
    checkBarWindow(currentLabel)
    if (currentKind === "fork") {
      var o = p.cardOrigin
      var broken = p.availableCardHeight <= 120 || (position === "top" && !near(o.y, t + p.gap)) || (position === "bottom" && !near(o.y + p.contentHeight, screenH - t - p.gap)) || (position === "right" && !near(o.x + p.contentWidth, screenW - t - p.gap)) || (position === "left" && !near(o.x, t + p.gap))
      // The pre-kit fork of the 4.0 KeyboardPanel takes the bar window's
      // size for the strip's: wrong in 4.5's full-screen window (the
      // negative control: the placement checks can fail), right in 4.6's
      // strip window (the window really is the strip).
      if (barWindowShape === "strip")
        check(!broken, currentLabel + " the old 4.0 fork places right in a strip bar window: availableCardHeight " + p.availableCardHeight + " origin " + o.x + "," + o.y)
      else
        check(broken, currentLabel + " the old 4.0 fork should misplace on a full-screen bar window")
      if (broken)
        console.log("FOAMY NOTE " + currentLabel + " fork broken as expected: availableCardHeight " + p.availableCardHeight + " origin " + o.x + "," + o.y)
      p.open = false
      p.destroy()
      next()
      return
    }
    if (currentKind === "card") {
      var vertical = position === "left" || position === "right"
      var expected = screenH - (vertical ? 0 : t) - p.margin * 2
      check(near(p.availableCardHeight, expected), currentLabel + " PopupCard availableCardHeight " + p.availableCardHeight + " expected " + expected)
      check(p.cardItem !== null && near(p.cardItem.radius, FoamyStyle.radius), currentLabel + " PopupCard foamy radius")
      check(p.cardItem !== null && p.cardItem.border.width === 1, currentLabel + " PopupCard 1px border")
      check(p.padding === FoamyStyle.menuPadding && p.cardItem && near(p.cardItem.contentTopInset, FoamyStyle.menuPadding + 1), currentLabel + " PopupCard menu padding " + p.padding)
      checkCardOnScreen(currentLabel, p, t)
      p.open = false
      p.destroy()
      next()
      return
    }
    var c = p.cardItem
    check(c !== null, currentLabel + " card found")
    if (c) {
      checkPlacement(currentLabel, c.x, c.y, c.width, c.height, t, p)
      check(near(c.radius, FoamyStyle.radius) && FoamyStyle.radius === 12, currentLabel + " foamy radius " + c.radius)
      check(c.border.width === 1, currentLabel + " 1px foamy border")
      check(Qt.colorEqual(c.border.color, FoamyPalette.border), currentLabel + " border colour alpha(text, .15)")
      check(p.layerNamespace === "omarchy-keyboard-panel", currentLabel + " layer namespace " + p.layerNamespace)
    }
    if (currentKind === "tall")
      check(near(c.height, p.availableCardHeight), currentLabel + " default: card fills the available height " + c.height)
    if (currentKind === "capped")
      check(near(c.height, Math.min(FoamyStyle.popupMaxHeight, p.availableCardHeight)), currentLabel + " maxHeight popupMaxHeight caps " + c.height)
    if (currentKind === "standard") {
      check(p.bodyItem !== null && p.bodyItem.built === true, currentLabel + " body built on open")
      check(p.contentWidth === FoamyStyle.popupWidth, currentLabel + " standard width " + p.contentWidth)
      if (position === "top" && currentBar === facadeBar) {
        var shot = out + "/geometry-" + host + ".png"
        sim.grabToImage(function (result) {
          if (!result.saveToFile(shot))
            console.log("FOAMY FAIL save " + shot)
        })
      }
      p.open = false
      closeCheck.target = p
      closeCheck.start()
      return
    }
    p.open = false
    p.destroy()
    next()
  }

  Timer {
    id: closeCheck
    property var target: null
    interval: 300
    onTriggered: {
      shell.check(target.bodyItem !== null, shell.currentLabel + " body kept after close")
      target.destroy()
      shell.next()
    }
  }

  function next() {
    step++
    runner.start()
  }

  function finish() {
    console.log("FOAMY RESULT " + host + " checks=" + checks + " failures=" + failures)
    console.log("FOAMY DONE")
    Qt.quit()
  }
}
