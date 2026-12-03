param(
    [Parameter(Mandatory = $true)][string]$Path,
    [int]$ProcessId = 0,
    [int]$WaitSeconds = 20
)
# Open a .kap project in the original KeyAssort window through its file dialog.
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
public class OD2 {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[OD2]::SetProcessDPIAware() | Out-Null

function Get-Windows {
    $list = New-Object System.Collections.ArrayList
    $cb = [OD2+E]{
        param($h, $l)
        $t = New-Object System.Text.StringBuilder 512
        $c = New-Object System.Text.StringBuilder 256
        [OD2]::GetWindowText($h, $t, 512) | Out-Null
        [OD2]::GetClassName($h, $c, 256) | Out-Null
        $wpid = 0
        [OD2]::GetWindowThreadProcessId($h, [ref]$wpid) | Out-Null
        [void]$list.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Class = $c.ToString(); Pid = $wpid })
        return $true
    }
    [OD2]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $list
}

function Bring-ToFront([IntPtr]$Handle) {
    [OD2]::ShowWindow($Handle, 6) | Out-Null
    Start-Sleep -Milliseconds 250
    [OD2]::ShowWindow($Handle, 9) | Out-Null
    [OD2]::SetForegroundWindow($Handle) | Out-Null
    Start-Sleep -Milliseconds 600
}

function Has-FileEdit([IntPtr]$Handle) {
    $w = [System.Windows.Automation.AutomationElement]::FromHandle($Handle)
    $cond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::AutomationIdProperty, "1148")
    return ($w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond) -ne $null)
}

function Dismiss-OtherDialogs([int]$TargetPid) {
    for ($i = 0; $i -lt 5; $i++) {
        $dlg = Get-Windows | Where-Object {
            $_.Class -eq "#32770" -and $_.Pid -eq $TargetPid
        } | Where-Object { -not (Has-FileEdit $_.Handle) } | Select-Object -First 1
        if (-not $dlg) { return }
        $w = [System.Windows.Automation.AutomationElement]::FromHandle($dlg.Handle)
        $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $ok = $null
        foreach ($e in $all) {
            $c = $e.Current
            if ($c.ClassName -eq "Button" -and $c.AutomationId -eq "2") { $ok = $e; break }
        }
        if (-not $ok) { return }
        Bring-ToFront $dlg.Handle
        [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
        Start-Sleep -Milliseconds 800
    }
}

function Save-Screen([string]$Name) {
    $bmp = New-Object System.Drawing.Bitmap 1920, 1080
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
    $bmp.Save("D:\Temp\ka-ui-test\$Name.png", [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
}

$main = Get-Windows | Where-Object {
    $_.Title -like "KeyAssort v 3.*" -and ($ProcessId -eq 0 -or $_.Pid -eq $ProcessId)
} | Select-Object -First 1
if (-not $main) { "main window not found"; exit 1 }
$pidTarget = $main.Pid
Bring-ToFront $main.Handle
Dismiss-OtherDialogs $pidTarget

$dialog = Get-Windows | Where-Object {
    $_.Class -eq "#32770" -and $_.Pid -eq $pidTarget
} | Where-Object { Has-FileEdit $_.Handle } | Select-Object -First 1
if (-not $dialog) {
    [System.Windows.Forms.SendKeys]::SendWait("^o")
    Start-Sleep -Seconds 2
    $dialog = Get-Windows | Where-Object {
        $_.Class -eq "#32770" -and $_.Pid -eq $pidTarget
    } | Where-Object { Has-FileEdit $_.Handle } | Select-Object -First 1
}
if (-not $dialog) { "open dialog not found"; exit 1 }
Bring-ToFront $dialog.Handle

$w = [System.Windows.Automation.AutomationElement]::FromHandle($dialog.Handle)
$cond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::AutomationIdProperty, "1148")
$edit = $w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
$btnCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::AutomationIdProperty, "1")
$button = $w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
if (-not $edit) { "file name edit not found"; exit 1 }
$edit.SetFocus()
Start-Sleep -Milliseconds 300
[System.Windows.Forms.SendKeys]::SendWait("^a")
[System.Windows.Forms.SendKeys]::SendWait($Path)
Start-Sleep -Milliseconds 500
if ($button) {
    $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
} else {
    [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
}
Start-Sleep -Seconds $WaitSeconds
Save-Screen "pos-opened"
"opened $Path (pid $pidTarget)"
