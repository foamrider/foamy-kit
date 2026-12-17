import QtQuick

// The root of a FoamyCalendarGrid `dayOverlay`: an Item over one day cell,
// filling it; `day` is that day of FoamyCalendar.monthGrid ({key, year,
// month, day, weekday, weekend, inMonth, today}), set by the grid.
Item {
  property var day: null
}
