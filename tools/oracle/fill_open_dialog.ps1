param([Parameter(Mandatory = $true)][string]$Path)
# Fill the already-open standard file dialog.  The dialog must be foregrounded
# first: capture/click helpers otherwise leave the main window focused.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class FOD {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[FOD]::SetProcessDPIAware() | Out-Null
$script:hwnd = [IntPtr]::Zero
$cb = [FOD+EnumWindowsProc]{
    param($h, $l)
    $t = New-Object System.Text.StringBuilder 512
    $c = New-Object System.Text.StringBuilder 256
    [FOD]::GetWindowText($h, $t, 512) | Out-Null
    [FOD]::GetClassName($h, $c, 256) | Out-Null
    if ($c.ToString() -eq "#32770") {
        $script:hwnd = $h; return $false
    }
    return $true
}
[FOD]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
if ($script:hwnd -eq [IntPtr]::Zero) { "file dialog not found"; exit 1 }
[FOD]::SetForegroundWindow($script:hwnd) | Out-Null
Start-Sleep -Milliseconds 500
$w = [System.Windows.Automation.AutomationElement]::FromHandle($script:hwnd)
$all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$edit = $null
foreach ($e in $all) { if ($e.Current.AutomationId -eq "1148") { $edit = $e; break } }
if ($edit) {
    $edit.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($Path)
} else {
    [System.Windows.Forms.SendKeys]::SendWait("^a")
    Start-Sleep -Milliseconds 200
    [System.Windows.Forms.SendKeys]::SendWait($Path)
}
Start-Sleep -Milliseconds 500
[System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
Start-Sleep -Seconds 12
"filled $Path"
