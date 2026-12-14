import QtQuick
import QtTest
import Quickshell
import qs.Commons
import qs.Ui
import "harness"
import "plugin/kit"

// FoamyDatePicker in a real FoamyPopup on the simulated screen: it drops
// from its button as a raised menu in the card, with the caret in the
// field, the quick picks (with their detail) and the selected day's month;
// Enter sends the words (not an empty field); ↓/↑ walk field → picks →
// month and back (↑ in the first week, ↑ on the first pick); in the month
// ←/→ (mirrored in RTL), ↓, PgDn, t and Enter; a click on a day or a pick;
// Esc closes and gives the keys back. A FoamyCalendarGrid on its own: the
// week start, ISO week numbers, ‹ › ask for a month without changing
// `month`. FOAMY_RTL=1 mirrors. The open picker is saved to FOAMY_OUT.
ShellRoot {
  id: shell
  readonly property string host: Quickshell.env("FOAMY_HOST")
  readonly property bool rtl: Quickshell.env("FOAMY_RTL") === "1"
  readonly property string tag: host + "/" + (rtl ? "rtl" : "ltr") + "@" + Quickshell.env("FOAMY_SCALE")
  property int checks: 0
  property int failures: 0
  function check(ok, label) {
    checks++
    if (!ok) {
      failures++
      console.log("FOAMY FAIL " + tag + " " + label)
    }
  }
  function eq(actual, expected, label) {
    check(JSON.stringify(actual) === JSON.stringify(expected), label + ": got " + JSON.stringify(actual) + ", expected " + JSON.stringify(expected))
  }
  function findAll(item, name, out) {
    out = out || []
    if (!item)
      return out
    if (item.objectName === name)
      out.push(item)
    for (var i = 0; i < item.children.length; i++)
      findAll(item.children[i], name, out)
    return out
  }
  function dayCell(grid, key) {
    return findAll(grid, "foamyCalendarDay").filter(function (cell) {
      return cell.modelData.key === key
    })[0] || null
  }

  FloatingWindow {
    id: window
    implicitWidth: 1920
    implicitHeight: 1080
    color: "black"
    ScreenSim {
      id: sim
    }
    // A plain host (no popup card to grow): a menu too tall for either side
    // of its button. keepWhole slides it up over the button, whole.
    Item {
      id: plainHost
      x: 40
      y: 300
      width: 400
      height: 600
      Rectangle {
        id: midButton
        x: 300
        y: 250
        width: 28
        height: 28
      }
    }
  }
  FoamyMenu {
    id: wholeMenu
    host: plainHost
    anchorItem: midButton
    keepWhole: true
    header: Item {
      implicitHeight: 400
    }
    FoamyMenuItem {
      text: "One"
      iconName: "check"
    }
  }
  FoamyMenu {
    id: tallMenu
    host: plainHost
    anchorItem: midButton
    keepWhole: true
    header: Item {
      implicitHeight: 400
    }
    footer: Item {
      implicitHeight: 300
    }
    FoamyMenuItem {
      text: "Off"
      iconName: "check"
      enabled: false
    }
  }
  FoamyMenu {
    id: cutMenu
    host: plainHost
    anchorItem: midButton
    header: Item {
      implicitHeight: 400
    }
    FoamyMenuItem {
      text: "One"
      iconName: "check"
    }
  }
  MockBar {
    id: bar
  }

  property var picked: []
  property var typed: []
  property int quick: 0
  property var chipActivations: []
  property var chipRemovals: []
  // The lone grid's month requests; its `month` stays.
  property var asked: []

  FoamyPopup {
    id: popup
    anchorItem: sim.anchor
    bar: bar
    open: true
    body: Component {
      FocusScope {
        id: bodyRoot
        property alias ev: bodyEvent
        property alias button: dateButton
        property alias picker: datePicker
        property alias bare: barePicker
        property alias hanging: hangingMenu
        property alias lone: lone
        TestEvent {
          id: bodyEvent
        }
        implicitHeight: column.implicitHeight
        LayoutMirroring.enabled: shell.rtl
        LayoutMirroring.childrenInherit: true
        Column {
          id: column
          width: parent.width
          spacing: FoamyStyle.gap
          FoamyHeroBand {
            width: parent.width
            iconName: "calendar"
            title: "Date picker"
          }
          FoamyAction {
            id: dateButton
            x: FoamyStyle.padding
            iconName: "calendar"
            label: "Fri 18 Dec"
            focusable: true
          }
          FoamyCalendarGrid {
            id: lone
            x: FoamyStyle.padding
            width: parent.width - FoamyStyle.padding * 2
            year: 2021
            month: 0
            weekStart: 0
            showWeekNumbers: true
            todayKey: "2021-01-04"
            dayOverlay: Component {
              FoamyCalendarDayOverlay {
                objectName: "overlayProbe"
              }
            }
            onMonthRequested: function (year, month) {
              shell.asked = shell.asked.concat([[year, month]])
            }
          }
        }
        // No field and no picks: the keys start in the month and stay there.
        FoamyDatePicker {
          id: barePicker
          anchorItem: dateButton
          mirrored: shell.rtl
          todayKey: "2026-12-14"
          selectedKey: "2026-12-03"
          weekStart: 1
        }
        // A popover taller than the window: it keeps off the bar's strip.
        FoamyMenu {
          id: hangingMenu
          beyondCard: true
          keepWhole: true
          header: Item {
            implicitHeight: 2000
          }
          FoamyMenuItem {
            text: "One"
            iconName: "check"
          }
        }
        FoamyDatePicker {
          id: datePicker
          anchorItem: dateButton
          mirrored: shell.rtl
          todayKey: "2026-12-14"
          selectedKey: "2026-12-18"
          ringedKeys: ({
              "2026-12-25": true,
              "2026-12-18": true,
              "2026-12-14": true
            })
          weekStart: 1
          placeholderText: "Type a date"
          FoamyMenuItem {
            objectName: "pickToday"
            text: "Today"
            detail: "Mon"
            iconName: "calendar"
            onTriggered: shell.quick++
          }
          FoamyMenuItem {
            text: "Tomorrow"
            detail: "Tue"
            iconName: "sun"
            onTriggered: shell.quick += 10
          }
          onDayPicked: function (key) {
            shell.picked = shell.picked.concat([key])
          }
          onTextSubmitted: function (text) {
            shell.typed = shell.typed.concat([text])
          }
          onChipActivated: function (key, chip) {
            shell.chipActivations = shell.chipActivations.concat([key + " " + chip.objectName])
          }
          onChipRemoved: function (key) {
            shell.chipRemovals = shell.chipRemovals.concat([key])
          }
        }
      }
    }
  }

  Timer {
    interval: 400
    running: true
    onTriggered: step1()
  }

  function step1() {
    var body = popup.bodyItem
    var picker = body.picker
    var ev = body.ev
    var card = popup.cardItem
    // The lone grid: Sunday first, ISO weeks of each row's Thursday.
    var lone = body.lone
    eq(lone.weeks.map(w => w.week), [53, 1, 2, 3, 4, 5], "week numbers")
    eq(lone.weeks[0].days[0].key, "2020-12-27", "a Sunday start")
    check(findAll(lone, "weekColumnBackground")[0].visible, "the week column shows")
    var overlays = findAll(lone, "overlayProbe")
    eq([overlays.length, overlays[0] && overlays[0].day ? overlays[0].day.key : ""], [42, "2020-12-27"], "a day overlay on each day, with its day")
    lone.stepMonth(1)
    eq([shell.asked, lone.month], [[[2021, 1]], 0], "› asks for the next month and leaves `month`")

    // keepWhole: the whole menu, its bottom on the host's margin, over the
    // button; without it the menu stays under the button and is cut.
    wholeMenu.open(false)
    var natural = wholeMenu.overlayItem.naturalHeight
    var at = wholeMenu.panel.mapToItem(plainHost, 0, 0)
    check(Math.abs(wholeMenu.panel.height - natural) < 1.01 && Math.abs(at.y + natural - (plainHost.height - FoamyStyle.gap)) < 1.01 && at.y < midButton.y, "keepWhole: whole, slid up over its button " + JSON.stringify([at.y, wholeMenu.panel.height, natural]))
    wholeMenu.close()
    cutMenu.open(false)
    var cut = cutMenu.panel.mapToItem(plainHost, 0, 0)
    check(cutMenu.panel.height < natural - 1 && cut.y >= midButton.y + midButton.height, "without keepWhole: under its button, cut " + JSON.stringify([cut.y, cutMenu.panel.height]))
    cutMenu.close()
    // Taller than the whole room: as much as fits, the rest (the header and
    // the footer too) scrolls, all of it reachable.
    tallMenu.open(false)
    var tallScroller = findAll(tallMenu.panel, "foamyMenuScroller")[0]
    check(Math.abs(tallMenu.panel.height - (plainHost.height - FoamyStyle.gap * 2)) < 1.01 && tallScroller.interactive && Math.abs(tallScroller.contentHeight - (tallMenu.overlayItem.naturalHeight - FoamyStyle.borderWidth * 2)) < 1.01, "too tall: the room's height, all of it scrolling " + JSON.stringify([tallMenu.panel.height, tallScroller.height, tallScroller.contentHeight, tallMenu.overlayItem.naturalHeight]))
    // No entry to land on: the highlight stays off.
    tallMenu.focusEntries(1)
    eq(tallMenu.currentIndex, -1, "focusEntries with no usable entry")
    // revealItem: the least scroll that shows the footer; a new open starts
    // at the top again.
    tallMenu.revealItem(tallMenu.footer)
    var footerAt = tallMenu.footer.mapToItem(tallScroller, 0, 0).y
    check(tallScroller.contentY > 0 && footerAt >= -0.5 && footerAt + tallMenu.footer.height <= tallScroller.height + 0.5, "revealItem shows the footer " + JSON.stringify([tallScroller.contentY, footerAt]))
    tallMenu.close()
    tallMenu.open(false)
    eq(tallScroller.contentY, 0, "a new open starts at the top")
    // A wheel glide still running would write over the top and a reveal:
    // both stop it.
    var tallWheel = tallScroller.parent.data.filter(function (item) {
      return item && item.target === tallScroller && "destination" in item
    })[0]
    tallWheel.wheel({
      angleDelta: {
        y: -120
      }
    })
    check(!isNaN(tallWheel.destination), "a wheel notch glides " + tallWheel.destination)
    tallMenu.close()
    tallMenu.open(false)
    check(isNaN(tallWheel.destination) && tallScroller.contentY === 0, "an open stops a glide, at the top " + JSON.stringify([tallWheel.destination, tallScroller.contentY]))
    tallWheel.wheel({
      angleDelta: {
        y: -120
      }
    })
    tallMenu.revealItem(tallMenu.header)
    check(isNaN(tallWheel.destination) && tallScroller.contentY === 0, "a reveal stops a glide that would hide its item " + JSON.stringify([tallWheel.destination, tallScroller.contentY]))
    tallMenu.close()

    body.button.forceActiveFocus()
    picker.open()
    var menu = picker.menu
    // A popover: in the popup's window, hanging past the card's bottom
    // edge from under its button; the card doesn't grow for it.
    var reserve = body.button
    while (reserve && !("foamyMenuReserve" in reserve))
      reserve = reserve.parent
    check(picker.opened && menu.overlayItem.parent !== card && menu.overlayItem.parent.parent === null, "opens in the popup's window, not its card")
    var top = menu.panel.mapToItem(card, 0, 0)
    var under = body.button.mapToItem(card, 0, body.button.height).y
    check(top.y >= under && top.y <= under + FoamyStyle.gapSmall + 1 && top.y + menu.panel.height > card.height + 1 && reserve.foamyMenuReserve === 0, "hangs from its button past the card's edge, the card as it was " + JSON.stringify([top.y, under, menu.panel.height, card.height, reserve.foamyMenuReserve]))
    check(menu.raised, "a raised menu")
    check(picker.field.inputActiveFocus, "the caret is in the field")
    eq(picker.grid.title, "December 2026", "the selected day's month")
    eq(menu.currentIndex, -1, "no pick highlighted")
    check(Math.abs(menu.panel.height - menu.overlayItem.naturalHeight) < 1.01, "the whole picker shows " + [menu.panel.height, menu.overlayItem.naturalHeight])
    var selected = dayCell(picker.grid, "2026-12-18")
    check(selected && selected.selected && selected.border.width > 0, "the selected day is marked")
    check(dayCell(picker.grid, "2026-12-14").border.width > 0, "today is outlined")
    var ringOf = function (key) {
      var ring = findAll(dayCell(picker.grid, key), "foamyCalendarRing")[0]
      return !!ring && ring.visible
    }
    eq(["2026-12-25", "2026-12-18", "2026-12-14", "2026-12-24"].map(ringOf), [true, false, false, false], "a dashed ring on a ringed day, not on the selected day, today or another")
    // Enter on an empty field does nothing; words go out and close it.
    ev.keyClick(Qt.Key_Return, Qt.NoModifier, -1)
    check(picker.opened && shell.typed.length === 0, "Enter on an empty field")
    ev.keyClick(Qt.Key_F, Qt.NoModifier, -1)
    ev.keyClick(Qt.Key_R, Qt.NoModifier, -1)
    ev.keyClick(Qt.Key_I, Qt.NoModifier, -1)
    ev.keyClick(Qt.Key_Return, Qt.NoModifier, -1)
    eq([shell.typed, picker.opened], [["fri"], false], "Enter sends the words and closes")
    check(body.button.activeFocus, "the keys go back to the button")

    picker.open()
    eq(picker.field.text, "", "the field opens empty")
    ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    eq([menu.currentIndex, picker.field.inputActiveFocus], [0, false], "↓ from the field: the first pick")
    ev.keyClick(Qt.Key_Up, Qt.NoModifier, -1)
    check(picker.field.inputActiveFocus && menu.currentIndex === -1, "↑ on the first pick: the field")
    ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    eq(menu.currentIndex, 1, "↓: the second pick")
    ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    var grid = picker.grid
    check(grid.activeFocus && menu.currentIndex === -1, "↓ past the last pick: the month")
    eq([grid.cursorKey, grid.cursorByKeys], ["2026-12-18", true], "the cursor starts on the selected day")
    ev.keyClick(shell.rtl ? Qt.Key_Left : Qt.Key_Right, Qt.NoModifier, -1)
    eq(grid.cursorKey, "2026-12-19", "forward a day")
    ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    eq(grid.cursorKey, "2026-12-26", "↓ a week")
    ev.keyClick(Qt.Key_PageDown, Qt.NoModifier, -1)
    eq([grid.cursorKey, grid.title], ["2027-01-26", "January 2027"], "PgDn a month")
    ev.keyClick(Qt.Key_T, Qt.NoModifier, -1)
    eq([grid.cursorKey, grid.title], ["2026-12-14", "December 2026"], "t: today")
    // A day back past the month's start shows the last month.
    grid.putCursor("2026-12-01")
    ev.keyClick(shell.rtl ? Qt.Key_Right : Qt.Key_Left, Qt.NoModifier, -1)
    eq([grid.cursorKey, grid.title], ["2026-11-30", "November 2026"], "back a day onto November's: November")
    ev.keyClick(Qt.Key_T, Qt.NoModifier, -1)
    ev.keyClick(Qt.Key_Up, Qt.NoModifier, -1)
    eq(grid.cursorKey, "2026-12-07", "↑ a week")
    ev.keyClick(Qt.Key_Up, Qt.NoModifier, -1)
    eq([menu.currentIndex, grid.activeFocus, grid.cursorKey, grid.title], [1, false, "", "December 2026"], "↑ out of the month: the last pick")
    ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    ev.keyClick(Qt.Key_Return, Qt.NoModifier, -1)
    eq([shell.picked, picker.opened], [["2026-12-18"], false], "Enter picks the cursor's day and closes")

    // A click on a day, then on a pick (once the month is laid out).
    picker.open()
    clickTimer.start()
  }
  Timer {
    id: clickTimer
    interval: 200
    onTriggered: shell.step2()
  }
  function step2() {
    var body = popup.bodyItem
    var picker = body.picker
    var menu = picker.menu
    var ev = body.ev
    var cell = dayCell(picker.grid, "2026-12-24")
    ev.mouseClick(cell, cell.width / 2, cell.height / 2, Qt.LeftButton, Qt.NoModifier, -1)
    eq([shell.picked, picker.opened], [["2026-12-18", "2026-12-24"], false], "a click picks a day")
    picker.open()
    var rows = findAll(menu.panel, "foamyMenuRow")
    ev.mouseClick(rows[0], rows[0].width / 2, rows[0].height / 2, Qt.LeftButton, Qt.NoModifier, -1)
    eq([shell.quick, picker.opened], [1, false], "a click on a pick")
    // A pointer resting on the month while the keys step a month: the new
    // day under it doesn't take the keys' cursor (Enter picks the keys' day).
    picker.open()
    picker.grid.enter()
    var c24 = dayCell(picker.grid, "2026-12-24")
    ev.mouseMove(c24, c24.width / 2, c24.height / 2, -1, Qt.NoButton, Qt.NoModifier)
    eq([picker.grid.cursorKey, picker.grid.cursorByKeys], ["2026-12-24", false], "a moved pointer takes the cursor")
    ev.keyClick(shell.rtl ? Qt.Key_Left : Qt.Key_Right, Qt.NoModifier, -1)
    ev.keyClick(Qt.Key_PageDown, Qt.NoModifier, -1)
    restTimer.start()
  }
  Timer {
    id: restTimer
    interval: 300
    onTriggered: shell.step3()
  }
  function step3() {
    var body = popup.bodyItem
    var picker = body.picker
    var menu = picker.menu
    var ev = body.ev
    eq([picker.grid.cursorKey, picker.grid.cursorByKeys], ["2027-01-25", true], "a month on, the keys' day stays under a resting pointer")
    picker.close()
    // Esc in the field closes and gives the keys back.
    picker.open()
    ev.keyClick(Qt.Key_Escape, Qt.NoModifier, -1)
    check(!picker.opened && body.button.activeFocus, "Esc closes, the keys back on the button")
    // Tab and Shift+Tab in the field close it too, never the keys behind it.
    picker.open()
    ev.keyClick(Qt.Key_Tab, Qt.NoModifier, -1)
    check(!picker.opened && body.button.activeFocus, "Tab in the field closes, the keys back on the button")
    picker.open()
    ev.keyClick(Qt.Key_Backtab, Qt.ShiftModifier, -1)
    check(!picker.opened && body.button.activeFocus, "Shift+Tab in the field closes, the keys back on the button")
    // h and l go with the reading direction, as ← and →.
    picker.open()
    picker.grid.enter()
    picker.grid.putCursor("2026-12-10")
    ev.keyClick(shell.rtl ? Qt.Key_H : Qt.Key_L, Qt.NoModifier, -1)
    eq(picker.grid.cursorKey, "2026-12-11", "the forward letter a day forward")
    // The keys leave the month (to the field): their cursor goes too.
    picker.field.focusInput()
    eq(picker.grid.cursorKey, "", "the keys' cursor goes with the keys")
    picker.close()
    // A second open() of an open picker changes nothing: Esc still gives
    // the keys back to the button.
    picker.open()
    picker.open()
    ev.keyClick(Qt.Key_Escape, Qt.NoModifier, -1)
    check(!picker.opened && body.button.activeFocus, "open() twice: Esc gives the keys back to the button")
    // No field, no picks: the keys start on the selected day, and ↑ in the
    // first week goes on to the last month (nowhere above to go to).
    var bare = body.bare
    bare.open()
    eq([bare.grid.activeFocus, bare.grid.cursorKey], [true, "2026-12-03"], "a bare picker opens with the keys in the month")
    ev.keyClick(Qt.Key_Up, Qt.NoModifier, -1)
    eq([bare.opened, bare.grid.cursorKey, bare.grid.title], [true, "2026-11-26", "November 2026"], "↑ in the first week: the last month")
    bare.close()
    // Popovers keep off the bar's strip: one from a button, and one from a
    // picker's chip (through the picker's own popover).
    var hanging = body.hanging
    hanging.anchorItem = body.button
    hanging.open(false)
    var inset = hanging._popup ? hanging._popup.foamyPopoverInsets.top : -1
    var hangingTop = hanging.panel.mapToItem(hanging.overlayItem, 0, 0).y
    check(inset > 0 && hangingTop >= inset + FoamyStyle.gap - 0.5, "a popover taller than its room starts below the bar's strip " + JSON.stringify([inset, hangingTop]))
    hanging.close()
    picker.chips = [
      {
        key: "time",
        iconName: "clock",
        text: "09:00"
      }
    ]
    picker.open()
    hanging.anchorItem = findAll(menu.panel, "foamyDatePickerChip")[0]
    hanging.open(false)
    var nestedTop = hanging.panel.mapToItem(hanging.overlayItem, 0, 0).y
    check(!!hanging._popup && hanging._popup.foamyPopoverInsets.top === inset && nestedTop >= inset + FoamyStyle.gap - 0.5, "a popover from a picker's chip keeps off it too " + JSON.stringify([nestedTop]))
    hanging.close()
    picker.close()
    // Taller than its room, the picker scrolls: the keys' place stays in
    // view, a chip far down, the day (a month on too), the field.
    var many = []
    for (var c = 0; c < 240; c++)
      many.push({
        key: "c" + c,
        iconName: "clock",
        text: "Chip " + c
      })
    picker.chips = many
    picker.open("")
    tallTimer.start()
  }
  function shownIn(scroller, item) {
    var y = item.mapToItem(scroller, 0, 0).y
    return y >= -0.5 && y + item.height <= scroller.height + 0.5
  }
  Timer {
    id: tallTimer
    interval: 200
    onTriggered: shell.step4()
  }
  function step4() {
    var body = popup.bodyItem
    var picker = body.picker
    var menu = picker.menu
    var ev = body.ev
    var pickerScroller = findAll(menu.panel, "foamyMenuScroller")[0]
    check(pickerScroller.contentHeight > pickerScroller.height * 2, "a picker taller than its room " + JSON.stringify([pickerScroller.contentHeight, pickerScroller.height]))
    var chipItems = findAll(menu.panel, "foamyDatePickerChip")
    picker.grid.enter()
    picker.grid.putCursor("2026-12-28")
    for (var down = 0; down < 240; down++)
      ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    check(chipItems[239].activeFocus && shownIn(pickerScroller, chipItems[239]), "↓ through the chips: the last one in view")
    for (var up = 0; up < 240; up++)
      ev.keyClick(Qt.Key_Up, Qt.NoModifier, -1)
    picker.grid.putCursor("2026-12-28")
    menu.revealItem(chipItems[239])
    ev.keyClick(Qt.Key_PageDown, Qt.NoModifier, -1)
    monthOnTimer.start()
  }
  Timer {
    id: monthOnTimer
    interval: 200
    onTriggered: shell.step5()
  }
  function step5() {
    var body = popup.bodyItem
    var picker = body.picker
    var menu = picker.menu
    var ev = body.ev
    var pickerScroller = findAll(menu.panel, "foamyMenuScroller")[0]
    var cell = picker.grid.cursorCell()
    check(picker.grid.cursorKey === "2027-01-28" && !!cell && shownIn(pickerScroller, cell), "the keys' day a month on, in view " + JSON.stringify([picker.grid.cursorKey, pickerScroller.contentY]))
    menu.revealItem(findAll(menu.panel, "foamyDatePickerChip")[239])
    for (var up = 0; up < 20 && !picker.field.inputActiveFocus; up++)
      ev.keyClick(Qt.Key_Up, Qt.NoModifier, -1)
    check(picker.field.inputActiveFocus && shownIn(pickerScroller, picker.field), "↑ to the field: in view")
    picker.close()
    picker.chips = []
    // The date in words, selected: typing replaces it.
    picker.open("today 14:00")
    eq([picker.field.text, picker.field.selectionStart, picker.field.selectionEnd], ["today 14:00", 0, 11], "open(text): the words, selected")
    ev.keyClick(Qt.Key_F, Qt.NoModifier, -1)
    eq(picker.field.text, "f", "typing replaces them")
    picker.close()
    // Chips under the month: ↓ out of the month to them; Enter hands the
    // chip to the owner, the picker open; an × (Delete) removes and closes;
    // focusField puts words in the field.
    picker.chips = [
      {
        key: "time",
        iconName: "clock",
        text: "09:00",
        removeTooltip: "Remove time"
      },
      {
        key: "repeat",
        iconName: "repeat",
        text: "every monday",
        removeTooltip: "Stop repeating"
      }
    ]
    picker.open("")
    picker.grid.enter()
    ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    var chips = findAll(menu.panel, "foamyDatePickerChip")
    check(chips.length === 2 && chips[0].activeFocus && picker.grid.cursorKey === "", "↓ out of the month: the first chip")
    ev.keyClick(Qt.Key_Up, Qt.NoModifier, -1)
    check(picker.grid.activeFocus && picker.grid.cursorKey === "2026-12-18", "↑ from the first chip: the month")
    picker.grid.leftBottom()
    ev.keyClick(Qt.Key_Return, Qt.NoModifier, -1)
    eq([shell.chipActivations, picker.opened], [["time foamyDatePickerChip"], true], "Enter hands the chip to the owner; the picker stays")
    picker.focusField("every ")
    check(picker.field.inputActiveFocus && picker.field.text === "every " && picker.field.selectionEnd === 6, "focusField: the words, selected, the keys there")
    picker.close()
    picker.open("")
    picker.grid.enter()
    picker.grid.leftBottom()
    ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    ev.keyClick(Qt.Key_Delete, Qt.NoModifier, -1)
    eq([shell.chipRemovals, picker.opened], [["repeat"], false], "Delete on a chip removes it and closes")
    // The picture: the picks' cursor on the first, a Time and a Repeat chip.
    picker.chips = [
      {
        key: "time",
        iconName: "clock",
        text: "09:00",
        removeTooltip: "Remove time"
      },
      {
        key: "repeat",
        iconName: "repeat",
        text: "every monday at 9",
        removeTooltip: "Stop repeating"
      }
    ]
    picker.open()
    ev.keyClick(Qt.Key_Down, Qt.NoModifier, -1)
    shotTimer.start()
  }
  Timer {
    id: shotTimer
    interval: 300
    onTriggered: popup.bodyItem.picker.menu.overlayItem.grabToImage(function (result) {
      result.saveToFile(Quickshell.env("FOAMY_OUT") + "/date-picker.png")
      // A popover closes as its popup closes, not when the card has faded;
      // one opened from it (a chip's menu) too.
      var hanging = popup.bodyItem.hanging
      hanging.anchorItem = shell.findAll(popup.bodyItem.picker.menu.panel, "foamyDatePickerChip")[0]
      hanging.open(false)
      shell.check(hanging.opened, "a chip's popover is open")
      popup.open = false
      shell.check(!popup.bodyItem.picker.opened && !hanging.opened, "the picker and its chip's popover close with their popup")
      console.log("FOAMY RESULT " + shell.tag + " checks=" + shell.checks + " failures=" + shell.failures)
      console.log("FOAMY DONE")
      Qt.quit()
    })
  }
}
