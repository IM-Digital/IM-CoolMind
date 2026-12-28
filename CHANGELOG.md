# Release notes

## 1.2.1

- Added month, six-month, one-year, and all-time report views with readable chart intervals and saved-data coverage.
- Added an option to keep history indefinitely. Existing retention settings stay in effect until changed.

## 1.2.0

- Open a bilingual settings window from the tray to edit monitoring thresholds, history retention, and optimization permissions.
- Review CPU heat episodes and process activity in the daily and weekly offline reports.

## 1.1.4

- The Windows executable and tray now use a larger cyan snowflake with six round tips. The same design appears in offline reports and both user guides.
- This is a visual update. Monitoring, privacy settings, and optimization behavior are unchanged from 1.1.3.

## 1.1.3

- Updated the Windows executable, tray, offline reports, and documentation to use the head and snowflake icon in the original cyan and navy colors.
- Added a check that reports in both languages use the same vector artwork. Monitoring, privacy settings, and optimization behavior are unchanged.

## 1.1.2

- First public Windows x64 release. New profiles use English and Advice mode. The snowflake icon is consistent across the tray, executable, and offline report.
- Suspend Auto after an incomplete undo, including after configuration changes, pauses, and monitoring errors. Retry undo before enabling Auto again.
- Added recovery tests, download verification instructions, and private vulnerability reporting.

## 1.1.1

- Updated the Windows icon, tray, offline report, and documentation to use the new head silhouette with the original cyan gradient and rounded navy background.
- Kept the artwork unchanged across monitoring states. Hover over the tray icon to check load and temperature warnings.

## 1.1.0

- Added an English interface, including tray commands, notifications, advice, action logs, and offline reports. New profiles start in English. Existing 1.0 profiles keep Russian.
- Added a tray command to switch languages while monitoring continues. Reopen a report to see it in the selected language.
- Replaced the fan icon with a snowflake. The tray uses turquoise, yellow, red, and gray to indicate the current state.
- Added Windows executable version information, bilingual documentation, and tests for language switching and icon sizes.

To upgrade, exit the old instance from the tray, then start the new executable. Keep the existing profile directory to retain history and preferences. Update the scheduled task if the executable path changes.

## 1.0.0

- Initial Windows version with local measurements, sustained process CPU tracking, SQLite history, offline reports, and optional reversible adjustments.
