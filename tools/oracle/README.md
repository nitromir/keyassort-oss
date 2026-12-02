# Oracle automation helpers

PowerShell helpers for driving the original KeyAssort 3.2.5 window. They were
used for the first falsification experiments and are intentionally small: Win32
window enumeration, UI Automation, `SendKeys`, mouse clicks and screenshots.

Requirements:

- Windows PowerShell 5.1 (`powershell.exe`), not PowerShell 7.
- The original KeyAssort 3.2.5 window open. The scripts assume PID `26812`;
  edit the `Get-Process -Id` value if the process restarted.
- A 1920x1080 desktop with the main window at the usual position. Coordinates
  are physical pixels; the scripts call `SetProcessDPIAware`.

Scripts:

| Script | Purpose |
| --- | --- |
| `enum_windows.ps1` | list visible top-level windows with PID and title |
| `dump_controls.ps1` | dump every UI Automation descendant of the main window |
| `dump_window.ps1 -Title <title>` | dump controls of a dialog by title |
| `click_at.ps1 -X <x> -Y <y>` | click a physical screen coordinate |
| `click_dialog_button.ps1 -WindowTitle <t> -ButtonName <b>` | invoke/click a button in a dialog |
| `open_project.ps1 -Path <kap>` | `Файл → Открыть` and wait for load |
| `capture.ps1 -ProcessId <pid>` | save a window screenshot to `D:/Temp/ka-ui-test` |
| `run_cluster.ps1 -Path <kap> -Strength 3 -Mode Middle -TopN 20` | full clustering experiment |

Notes:

- The clustering dialog is a child window titled `Настройки кластеризации`.
  The strength control is a `WindowsForms10.EDIT` pane; use the spinner arrows
  at its right edge. Typing into it does not commit reliably.
- `Сохранить` may open `Вы уверены?`; click `Да`.
- Completion opens a `KeyAssort` dialog with `OK`; dismiss it.
- `Ошибка` with `ОК` means the same file is already open in the same instance.
- The original auto-saves. Use one copy per experiment.
- Run only one oracle experiment at a time; the scripts share the foreground
  window and the clipboard-free `SendKeys` focus.
