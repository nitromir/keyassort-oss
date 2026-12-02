param(
    [string]$Path,
    [int]$Strength = 3,
    [ValidateSet('Hard','Middle','Soft')][string]$Mode = 'Middle',
    [int]$TopN = 20,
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
public class OW {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
[OW]::SetProcessDPIAware() | Out-Null

function Find-Window([string]$title) {
    $script:found = [IntPtr]::Zero
    $cb = [OW+EnumWindowsProc]{
        param($h, $l)
        $sb = New-Object System.Text.StringBuilder 512
        [OW]::GetWindowText($h, $sb, 512) | Out-Null
        if ($sb.ToString() -eq $title) { $script:found = $h; return $false }
        return $true
    }
    [OW]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $script:found
}
function Find-Main {
    $script:found = [IntPtr]::Zero
    $cb = [OW+EnumWindowsProc]{
        param($h, $l)
        $sb = New-Object System.Text.StringBuilder 512
        [OW]::GetWindowText($h, $sb, 512) | Out-Null
        if ($sb.ToString() -like 'KeyAssort v 3.2.5*') { $script:found = $h; return $false }
        return $true
    }
    [OW]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $script:found
}
function Click-Point([int]$x, [int]$y) {
    [OW]::SetCursorPos($x, $y) | Out-Null
    Start-Sleep -Milliseconds 120
    [OW]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [OW]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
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
    [OW]::SetForegroundWindow($h) | Out-Null
    Start-Sleep -Milliseconds 300
    $w = [System.Windows.Automation.AutomationElement]::FromHandle($h)
    $target = Find-Descendant $w $button
    if ($target -eq $null) { return $false }
    Click-Element $target
    return $true
}

$main = Find-Main
if ($main -eq [IntPtr]::Zero) { throw 'main window not found' }
[OW]::SetForegroundWindow($main) | Out-Null
Start-Sleep -Milliseconds 400
[System.Windows.Forms.SendKeys]::SendWait('{ESC}')
Start-Sleep -Milliseconds 300
[System.Windows.Forms.SendKeys]::SendWait('{ESC}')
Start-Sleep -Milliseconds 300
# Dismiss leftover dialogs.
Click-DialogButton 'KeyAssort' 'OK' | Out-Null
Click-DialogButton 'KeyAssort' 'ОК' | Out-Null
Click-DialogButton 'Ошибка' 'ОК' | Out-Null
Click-DialogButton 'Вы уверены?' 'Нет' | Out-Null
Click-DialogButton 'Вы уверены?' 'Да' | Out-Null

# File -> Open only when the requested project is not already open.
$current = (Get-Process -Id 26812).MainWindowTitle
if ($current -notlike "*$Path*") {
$win = [System.Windows.Automation.AutomationElement]::FromHandle($main)
$menuCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::MenuItem)
$menus = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, $menuCond)
$file = $null
foreach ($m in $menus) { if ($m.Current.Name -eq 'Файл') { $file = $m; break } }
$file.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand()
Start-Sleep -Milliseconds 500
[System.Windows.Forms.SendKeys]::SendWait('{DOWN}{DOWN}{ENTER}')
Start-Sleep -Milliseconds 1500
[System.Windows.Forms.SendKeys]::SendWait($Path)
Start-Sleep -Milliseconds 300
[System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
Start-Sleep -Seconds 20
} else {
    "already open: $Path"
}
Start-Sleep -Seconds 3

# Select visible rows in the left pane and open the clustering dialog.
Click-Point 400 400
[System.Windows.Forms.SendKeys]::SendWait('^a')
Start-Sleep -Milliseconds 500
Click-Point 550 70
Start-Sleep -Seconds 2

$main = Find-Main
$win = [System.Windows.Automation.AutomationElement]::FromHandle($main)
$all = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$dialog = $null
foreach ($e in $all) {
    if ($e.Current.ControlType -eq [System.Windows.Automation.ControlType]::Window -and $e.Current.Name -eq 'Настройки кластеризации') { $dialog = $e; break }
}
if ($dialog -eq $null) { throw 'clustering dialog not found' }

$allDialog = $dialog.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$edit = $null
foreach ($e in $allDialog) { if ($e.Current.ClassName -match 'EDIT') { $edit = $e; break } }
if ($edit -eq $null) { throw 'strength edit not found' }
$r = $edit.Current.BoundingRectangle
$current = Get-StrengthValue $dialog
"strength before=$current"
$guard = 0
while ($current -ne $Strength -and $current -ge 0 -and $guard -lt 20) {
    if ($current -lt $Strength) {
        Click-Point ([int]($r.Right + 8)) ([int]($r.Top + 5))
    } else {
        Click-Point ([int]($r.Right + 8)) ([int]($r.Bottom - 5))
    }
    Start-Sleep -Milliseconds 250
    $next = Get-StrengthValue $dialog
    if ($next -eq $current) { break }
    $current = $next
    $guard++
}
"strength after=$current"

$modeElement = Find-Descendant $dialog $Mode
if ($modeElement -eq $null) { throw "mode $Mode not found" }
Click-Element $modeElement
Start-Sleep -Milliseconds 300

$save = Find-Descendant $dialog 'Сохранить'
if ($save -eq $null) { throw 'save button not found' }
Click-Element $save
Start-Sleep -Seconds 3

# Answer the "not all phrases have SERP data" confirmation.
if (Click-DialogButton 'Вы уверены?' 'Да') { "confirmed partial clustering" }
Start-Sleep -Seconds 2

# Wait for the clustering to finish.
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 4
    $h = Find-Window 'Вы уверены?'
    if ($h -ne [IntPtr]::Zero) { Click-DialogButton 'Вы уверены?' 'Да' | Out-Null; continue }
    $win = [System.Windows.Automation.AutomationElement]::FromHandle((Find-Main))
    $textCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Text)
    $texts = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, $textCond)
    $status = ''
    foreach ($t in $texts) { if ($t.Current.BoundingRectangle.Y -gt 980) { $status = $t.Current.Name; break } }
    if ($status -eq 'Готово.') { break }
}
Click-DialogButton 'KeyAssort' 'OK' | Out-Null
Click-DialogButton 'KeyAssort' 'ОК' | Out-Null
Start-Sleep -Seconds 3
$bmp = New-Object System.Drawing.Bitmap 1536, 864
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
$bmp.Save('D:\Temp\ka-ui-test\oracle-cluster-done.png', [System.Drawing.Imaging.ImageFormat]::Png)
"done path=$Path strength=$Strength mode=$Mode topN=$TopN"
