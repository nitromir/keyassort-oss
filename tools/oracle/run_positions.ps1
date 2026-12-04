param(
    [Parameter(Mandatory = $true)][string]$Path,
    [int]$ProcessId = 0,
    [int]$WaitSeconds = 15,
    [switch]$OpenOnly
)
# Drive one position-check experiment in the original KeyAssort window:
# open the project, run SERP -> check positions for the right tab, screenshot.
# The caller must hold D:/Temp/ka-ui-test/oracle.lock.
# ASCII only: Windows PowerShell 5.1 reads BOM-less files as ANSI.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class PWin32 {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int cmd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
}
"@
[PWin32]::SetProcessDPIAware() | Out-Null

function Get-Windows {
    $list = New-Object System.Collections.ArrayList
    $cb = [PWin32+EnumWindowsProc]{
        param($h, $l)
        $t = New-Object System.Text.StringBuilder 512
        $c = New-Object System.Text.StringBuilder 256
        [PWin32]::GetWindowText($h, $t, 512) | Out-Null
        [PWin32]::GetClassName($h, $c, 256) | Out-Null
        $p = 0
        [PWin32]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
        [void]$list.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Class = $c.ToString(); Pid = $p })
        return $true
    }
    [PWin32]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $list
}

function Get-MainWindow([int]$TargetPid) {
    if ($TargetPid -gt 0) {
        $proc = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
        if ($proc -eq $null) { return [IntPtr]::Zero }
        return [IntPtr]$proc.MainWindowHandle
    }
    $proc = Get-Process | Where-Object {
        $_.ProcessName -eq 'KeyAssort' -and $_.MainWindowHandle -ne 0
    } | Sort-Object StartTime -Descending | Select-Object -First 1
    if ($proc -eq $null) { return [IntPtr]::Zero }
    return [IntPtr]$proc.MainWindowHandle
}

function Bring-ToFront([IntPtr]$Handle) {
    [PWin32]::ShowWindow($Handle, 6) | Out-Null
    Start-Sleep -Milliseconds 250
    [PWin32]::ShowWindow($Handle, 9) | Out-Null
    [PWin32]::SetForegroundWindow($Handle) | Out-Null
    Start-Sleep -Milliseconds 600
}

function Click-At([int]$X, [int]$Y, [switch]$Ctrl) {
    [PWin32]::SetCursorPos($X, $Y) | Out-Null
    Start-Sleep -Milliseconds 150
    if ($Ctrl) { [PWin32]::keybd_event(0x11, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 80 }
    [PWin32]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [PWin32]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 300
    if ($Ctrl) { [PWin32]::keybd_event(0x11, 0, 2, [UIntPtr]::Zero); Start-Sleep -Milliseconds 80 }
    Start-Sleep -Milliseconds 600
}

function Save-Screen([string]$Name) {
    $bmp = New-Object System.Drawing.Bitmap 1920, 1080
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
    $bmp.Save("D:\Temp\ka-ui-test\$Name.png", [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
}

function Get-DialogWindow([int]$TargetPid, [IntPtr]$MainHandle) {
    return Get-Windows | Where-Object {
        $_.Pid -eq $TargetPid -and $_.Handle -ne $MainHandle -and
        $_.Class -like "WindowsForms10.Window*" -and $_.Title -ne "" -and
        $_.Title -notlike "KeyAssort*" -and $_.Title -notlike "GlassPanel*"
    } | Select-Object -First 1
}

$hwnd = Get-MainWindow $ProcessId
if ($hwnd -eq [IntPtr]::Zero) { "main window not found for pid $ProcessId"; exit 1 }
$pidTarget = 0
[PWin32]::GetWindowThreadProcessId($hwnd, [ref]$pidTarget) | Out-Null
Bring-ToFront $hwnd
[System.Windows.Forms.SendKeys]::SendWait("{ESC}")
Start-Sleep -Milliseconds 300

# Open the project through the File menu and the standard file dialog.
$main = Get-Windows | Where-Object { $_.Handle -eq $hwnd } | Select-Object -First 1
if ($main.Title -notlike "*$([System.IO.Path]::GetFileName($Path))*") {
    Click-At 36 42
    Click-At 75 93
    Start-Sleep -Seconds 2
    $dialog = Get-Windows | Where-Object { $_.Class -eq "#32770" -and $_.Pid -eq $pidTarget } | Select-Object -First 1
    if (-not $dialog) { "open dialog not found"; exit 1 }
    Bring-ToFront $dialog.Handle
    $w = [System.Windows.Automation.AutomationElement]::FromHandle($dialog.Handle)
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $edit = $null
    foreach ($e in $all) {
        $c = $e.Current
        if ($c.AutomationId -eq "1148" -and $c.ClassName -eq "Edit") { $edit = $e; break }
    }
    if (-not $edit) { "file name edit not found"; exit 1 }
    $r = $edit.Current.BoundingRectangle
    Click-At ([int]($r.X + $r.Width / 2)) ([int]($r.Y + $r.Height / 2))
    [System.Windows.Forms.SendKeys]::SendWait("{HOME}+{END}")
    [System.Windows.Forms.SendKeys]::SendWait($Path)
    Start-Sleep -Milliseconds 400
    [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
    Start-Sleep -Seconds $WaitSeconds
}
Save-Screen "pos-opened"
"opened $Path (pid $pidTarget)"
if ($OpenOnly) { exit 0 }

# SERP flyout -> check positions.
Click-At 400 104
Click-At 390 221
Start-Sleep -Seconds 2
$check = Get-DialogWindow $pidTarget $hwnd
if (-not $check) { "check dialog not found"; Save-Screen "pos-fail"; exit 1 }
$checkRect = ([System.Windows.Automation.AutomationElement]::FromHandle($check.Handle)).Current.BoundingRectangle
"check dialog '$($check.Title)' at $([int]$checkRect.X),$([int]$checkRect.Y)"
Click-At ([int]$checkRect.X + 34) ([int]$checkRect.Y + 56)
$w = [System.Windows.Automation.AutomationElement]::FromHandle($check.Handle)
$all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$run = $null
foreach ($e in $all) {
    $c = $e.Current
    if ($c.ClassName -like "*BUTTON*") {
        if ($run -eq $null -or $c.BoundingRectangle.Y -gt $run.Current.BoundingRectangle.Y) { $run = $e }
    }
}
if (-not $run) { "run button not found"; Save-Screen "pos-fail"; exit 1 }
$rr = $run.Current.BoundingRectangle
Click-At ([int]($rr.X + $rr.Width / 2)) ([int]($rr.Y + $rr.Height / 2))
Start-Sleep -Seconds 2
$where = Get-DialogWindow $pidTarget $hwnd
if (-not $where) { "where dialog not found"; Save-Screen "pos-fail"; exit 1 }
$whereRect = ([System.Windows.Automation.AutomationElement]::FromHandle($where.Handle)).Current.BoundingRectangle
"where dialog '$($where.Title)' at $([int]$whereRect.X),$([int]$whereRect.Y)"
# Right tab is the default; click it explicitly, then continue.
Click-At ([int]$whereRect.X + 19) ([int]$whereRect.Y + 101)
Click-At ([int]$whereRect.X + 33) ([int]$whereRect.Y + 222)
Start-Sleep -Seconds $WaitSeconds
Save-Screen "pos-done"
"check finished"
