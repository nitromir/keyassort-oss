param(
    [Parameter(Mandatory=$true)][string]$Path,
    [int]$Strength = 2,
    [ValidateSet('Hard','Middle','Soft')][string]$Mode = 'Middle',
    [int]$TopN = 20,
    [switch]$Migration,
    [int]$WaitSeconds = 120
)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class OW2 {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
[OW2]::SetProcessDPIAware() | Out-Null

function Find-Window([string]$title) {
    $script:found = [IntPtr]::Zero
    $cb = [OW2+EnumWindowsProc]{
        param($h, $l)
        $sb = New-Object System.Text.StringBuilder 512
        [OW2]::GetWindowText($h, $sb, 512) | Out-Null
        if ($sb.ToString() -eq $title) { $script:found = $h; return $false }
        return $true
    }
    [OW2]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $script:found
}
function Find-Main {
    # Prefer a window that has a project open (title contains a path); an
    # empty start window would otherwise swallow the ribbon clicks.
    $script:found = [IntPtr]::Zero
    $script:fallback = [IntPtr]::Zero
    $cb = [OW2+EnumWindowsProc]{
        param($h, $l)
        $sb = New-Object System.Text.StringBuilder 512
        [OW2]::GetWindowText($h, $sb, 512) | Out-Null
        $t = $sb.ToString()
        if ($t -like 'KeyAssort v 3.*') {
            if ($t -like '*\*') { $script:found = $h; return $false }
            if ($script:fallback -eq [IntPtr]::Zero) { $script:fallback = $h }
        }
        return $true
    }
    [OW2]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    if ($script:found -ne [IntPtr]::Zero) { return $script:found }
    return $script:fallback
}
function Click-Point([int]$x, [int]$y) {
    [OW2]::SetCursorPos($x, $y) | Out-Null
    Start-Sleep -Milliseconds 120
    [OW2]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [OW2]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 250
}
function Click-Element($element) {
    try {
        $element.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        Start-Sleep -Milliseconds 250
        return
    } catch { }
    $r = $element.Current.BoundingRectangle
    Click-Point ([int]($r.X + $r.Width / 2)) ([int]($r.Y + $r.Height / 2))
}
function Find-Descendant($root, [string]$name) {
    $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) { if ($e.Current.Name -eq $name) { return $e } }
    return $null
}
function Get-StrengthValue($dlg) {
    $all = $dlg.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
        if ($e.Current.ClassName -match 'EDIT') {
            try { return [int]$e.Current.Name } catch { return -1 }
        }
    }
    return -1
}
function Click-DialogButton([string]$title, [string]$button) {
    $h = Find-Window $title
    if ($h -eq [IntPtr]::Zero) { return $false }
    [OW2]::SetForegroundWindow($h) | Out-Null
    Start-Sleep -Milliseconds 300
    $w = [System.Windows.Automation.AutomationElement]::FromHandle($h)
    $target = Find-Descendant $w $button
    if ($target -eq $null) { return $false }
    Click-Element $target
    return $true
}

$main = Find-Main
if ($main -eq [IntPtr]::Zero) { throw 'main window not found' }
[OW2]::SetForegroundWindow($main) | Out-Null
Start-Sleep -Milliseconds 400
[System.Windows.Forms.SendKeys]::SendWait('{ESC}')
Start-Sleep -Milliseconds 300
[System.Windows.Forms.SendKeys]::SendWait('{ESC}')
Start-Sleep -Milliseconds 300
Click-DialogButton 'KeyAssort' 'OK' | Out-Null
Click-DialogButton 'KeyAssort' 'ОК' | Out-Null
Click-DialogButton 'Ошибка' 'ОК' | Out-Null
Click-DialogButton 'Вы уверены?' 'Нет' | Out-Null
Click-DialogButton 'Вы уверены?' 'Да' | Out-Null
Click-DialogButton 'Внимание!' 'OK' | Out-Null

$ka = Get-Process | Where-Object { $_.MainWindowTitle -like 'KeyAssort v 3.*' } | Select-Object -First 1
$current = if ($ka) { $ka.MainWindowTitle } else { '' }
if ($current -notlike "*$Path*") {
    [System.Windows.Forms.SendKeys]::SendWait('%f')
    Start-Sleep -Milliseconds 700
    [System.Windows.Forms.SendKeys]::SendWait('{DOWN}{DOWN}{ENTER}')
    Start-Sleep -Milliseconds 1500
    [System.Windows.Forms.SendKeys]::SendWait($Path)
    Start-Sleep -Milliseconds 300
    [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
    Start-Sleep -Seconds 20
} else {
    "already open: $Path"
}
Start-Sleep -Seconds 2

Click-DialogButton 'Внимание!' 'OK' | Out-Null
Click-DialogButton 'Ошибка' 'ОК' | Out-Null
Start-Sleep -Seconds 2
Click-Point 400 400
[System.Windows.Forms.SendKeys]::SendWait('^a')
Start-Sleep -Milliseconds 800
$dialog = $null
for ($try = 0; $try -lt 15 -and $dialog -eq $null; $try++) {
    if ($try -gt 0 -and ($try % 3) -eq 0) { Click-Point 400 400; [System.Windows.Forms.SendKeys]::SendWait('^a'); Start-Sleep -Milliseconds 400 }
    $ribbon = Find-Descendant ([System.Windows.Automation.AutomationElement]::FromHandle((Find-Main))) 'Кластеризовать'
    if ($ribbon -ne $null) { Click-Element $ribbon } else { Click-Point 550 96 }
    Start-Sleep -Seconds 1
    $main = Find-Main
    $win = [System.Windows.Automation.AutomationElement]::FromHandle($main)
    $all = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
        if ($e.Current.ControlType -eq [System.Windows.Automation.ControlType]::Window -and $e.Current.Name -eq 'Настройки кластеризации') { $dialog = $e; break }
    }
}
if ($dialog -eq $null) { throw 'clustering dialog not found' }

# Evidence dump.
$dump = @()
$allDialog = $dialog.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
foreach ($e in $allDialog) {
    $c = $e.Current
    $dump += ("{0}`t{1}`t{2}`t{3}" -f $c.ControlType.ProgrammaticName, $c.ClassName, $c.AutomationId, $c.Name)
}
$dump | Set-Content -Path "$Path.controls.txt" -Encoding UTF8

$edit = $null
foreach ($e in $allDialog) { if ($e.Current.ClassName -match 'EDIT') { $edit = $e; break } }
if ($edit -eq $null) { throw 'strength edit not found' }
$r = $edit.Current.BoundingRectangle
$currentStrength = Get-StrengthValue $dialog
"strength before=$currentStrength"
$guard = 0
while ($currentStrength -ne $Strength -and $currentStrength -ge 0 -and $guard -lt 20) {
    if ($currentStrength -lt $Strength) {
        Click-Point ([int]($r.Right + 8)) ([int]($r.Top + 5))
    } else {
        Click-Point ([int]($r.Right + 8)) ([int]($r.Bottom - 5))
    }
    Start-Sleep -Milliseconds 250
    $next = Get-StrengthValue $dialog
    if ($next -eq $currentStrength) { break }
    $currentStrength = $next
    $guard++
}
"strength after=$currentStrength"

$modeElement = Find-Descendant $dialog $Mode
if ($modeElement -eq $null) { throw "mode $Mode not found" }
Click-Element $modeElement
Start-Sleep -Milliseconds 300

# TOP N combobox: expand and pick the item whose name contains the number.
$combo = $null
foreach ($e in $allDialog) { if ($e.Current.ControlType -eq [System.Windows.Automation.ControlType]::ComboBox) { $combo = $e; break } }
if ($combo -eq $null) { "TOP combobox not found" } else {
    try {
        $ec = $combo.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
        $ec.Expand()
        Start-Sleep -Milliseconds 500
    } catch { Click-Element $combo; Start-Sleep -Milliseconds 500 }
    $items = $combo.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $target = $null
    foreach ($it in $items) {
        $n = $it.Current.Name
        if ($n -eq "TOP $TopN" -or $n -eq "$TopN" -or $n -match "(^|\s)$TopN$") { $target = $it; break }
    }
    if ($target -ne $null) {
        try {
            $target.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
            "top selected=$($target.Current.Name)"
        } catch { Click-Element $target; "top clicked=$($target.Current.Name)" }
        Start-Sleep -Milliseconds 300
        try { $ec.Collapse() } catch { }
    } else {
        "top item $TopN not found; items: " + (($items | ForEach-Object { $_.Current.Name }) -join ',')
        try { $ec.Collapse() } catch { }
    }
}

# Migration: the default is on (SettingsDB Migration=1).  -Migration means on.
$mig = Find-Descendant $dialog 'Миграция запросов'
if ($mig -eq $null) { "migration control not found" } else {
    $state = $null
    try { $state = $mig.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Current.ToggleState } catch { }
    "migration state before=$state requested=$Migration"
    if ($state -eq $null) {
        # No TogglePattern: the dialog default is Migration=1 (SettingsDB), so
        # one click turns it off and none leaves it on.
        if (-not $Migration) { Click-Element $mig }
    } elseif ($Migration) {
        if ($state -eq [System.Windows.Automation.ToggleState]::Off) { Click-Element $mig }
    } else {
        if ($state -eq [System.Windows.Automation.ToggleState]::On) { Click-Element $mig }
    }
    Start-Sleep -Milliseconds 300
    try { "migration state after=" + $mig.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Current.ToggleState } catch { }
}

$save = Find-Descendant $dialog 'Сохранить'
if ($save -eq $null) { throw 'save button not found' }
Click-Element $save
Start-Sleep -Seconds 3
Click-DialogButton 'Внимание!' 'OK' | Out-Null
if (Click-DialogButton 'Вы уверены?' 'Да') { "confirmed partial clustering" }
Start-Sleep -Seconds 2

$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 4
    $h = Find-Window 'Вы уверены?'
    if ($h -ne [IntPtr]::Zero) { Click-DialogButton 'Вы уверены?' 'Да' | Out-Null; continue }
    Click-DialogButton 'Внимание!' 'OK' | Out-Null
    $win = [System.Windows.Automation.AutomationElement]::FromHandle((Find-Main))
    $textCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Text)
    $texts = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, $textCond)
    $status = ''
    foreach ($t in $texts) { if ($t.Current.BoundingRectangle.Y -gt 980) { $status = $t.Current.Name; break } }
    if ($status -eq 'Готово.') { break }
}
Click-DialogButton 'KeyAssort' 'OK' | Out-Null
Click-DialogButton 'KeyAssort' 'ОК' | Out-Null
Start-Sleep -Seconds 2
"done path=$Path strength=$Strength mode=$Mode topN=$TopN migration=$Migration"
