param(
    [Parameter(Mandatory = $true)][string]$Path,
    [int]$WaitSeconds = 12,
    [int]$ProcessId = 0
)
# Open a .kap project through the standard Windows file dialog using UI
# Automation (the SendKeys path is unreliable when a toast steals focus).
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class OPW {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
[OPW]::SetProcessDPIAware() | Out-Null

function Get-Windows {
    $list = New-Object System.Collections.ArrayList
    $cb = [OPW+EnumWindowsProc]{
        param($h, $l)
        $t = New-Object System.Text.StringBuilder 512
        $c = New-Object System.Text.StringBuilder 256
        [OPW]::GetWindowText($h, $t, 512) | Out-Null
        [OPW]::GetClassName($h, $c, 256) | Out-Null
        $wpid = 0
        [OPW]::GetWindowThreadProcessId($h, [ref]$wpid) | Out-Null
        [void]$list.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Class = $c.ToString(); Pid = $wpid })
        return $true
    }
    [OPW]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $list
}

function RawClick([int]$X, [int]$Y) {
    [OPW]::SetCursorPos($X, $Y) | Out-Null
    Start-Sleep -Milliseconds 150
    [OPW]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [OPW]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 800
}

$main = Get-Windows | Where-Object {
    $_.Title -like "KeyAssort v 3.*" -and ($ProcessId -eq 0 -or $_.Pid -eq $ProcessId)
} | Select-Object -First 1
if (-not $main) { "main window not found"; exit 1 }
[OPW]::SetForegroundWindow($main.Handle) | Out-Null
Start-Sleep -Milliseconds 500
[System.Windows.Forms.SendKeys]::SendWait("{ESC}")
Start-Sleep -Milliseconds 300

# File -> Открыть проект
RawClick 36 128
RawClick 88 176
Start-Sleep -Seconds 2

$dialog = Get-Windows | Where-Object {
    $_.Class -eq "#32770" -and ($ProcessId -eq 0 -or $_.Pid -eq $ProcessId)
} | Select-Object -First 1
if (-not $dialog) { "open dialog not found"; exit 1 }
$w = [System.Windows.Automation.AutomationElement]::FromHandle($dialog.Handle)
$all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$edit = $null
$button = $null
foreach ($e in $all) {
    $c = $e.Current
    if ($c.AutomationId -eq "1148") { $edit = $e }
    if ($c.AutomationId -eq "1" -and $c.ControlType.ProgrammaticName -eq "ControlType.Button") { $button = $e }
}
if (-not $edit) { "file name edit not found"; exit 1 }
$r = $edit.Current.BoundingRectangle
RawClick ([int]($r.X + $r.Width / 2)) ([int]($r.Y + $r.Height / 2))
[System.Windows.Forms.SendKeys]::SendWait("^a")
[System.Windows.Forms.SendKeys]::SendWait($Path)
Start-Sleep -Milliseconds 500
if ($button) {
    $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
} else {
    [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
}
Start-Sleep -Seconds $WaitSeconds
Add-Type -AssemblyName System.Drawing
$bmp = New-Object System.Drawing.Bitmap 1920, 1080
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
$bmp.Save("D:\Temp\ka-ui-test\pos-opened.png", [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
"opened $Path"
