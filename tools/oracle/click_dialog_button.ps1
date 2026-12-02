param([string]$WindowTitle, [string]$ButtonName)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class Win32b {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
$script:hwnd = [IntPtr]::Zero
$cb = [Win32b+EnumWindowsProc]{
    param($h, $l)
    $sb = New-Object System.Text.StringBuilder 512
    [Win32b]::GetWindowText($h, $sb, 512) | Out-Null
    if ($sb.ToString() -eq $WindowTitle) { $script:hwnd = $h; return $false }
    return $true
}
[Win32b]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
if ($script:hwnd -eq [IntPtr]::Zero) { "window not found: $WindowTitle"; exit 1 }
[Win32b]::SetForegroundWindow($script:hwnd) | Out-Null
Start-Sleep -Milliseconds 300
$w = [System.Windows.Automation.AutomationElement]::FromHandle($script:hwnd)
$all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$target = $null
foreach ($e in $all) { if ($e.Current.Name -eq $ButtonName) { $target = $e; break } }
if ($target -eq $null) { "button not found: $ButtonName"; exit 1 }
try { $target.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); "invoked $ButtonName" }
catch {
    $r = $target.Current.BoundingRectangle
    $x = [int]($r.X + $r.Width/2); $y = [int]($r.Y + $r.Height/2)
    [Win32b]::SetCursorPos($x,$y) | Out-Null
    Start-Sleep -Milliseconds 100
    [Win32b]::mouse_event(0x0002,0,0,0,[UIntPtr]::Zero)
    [Win32b]::mouse_event(0x0004,0,0,0,[UIntPtr]::Zero)
    "clicked $ButtonName at $x,$y"
}
