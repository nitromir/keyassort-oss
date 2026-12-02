param([string]$Path)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class Win32 {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
}
"@
[Win32]::SetProcessDPIAware() | Out-Null

$script:hwnd = [IntPtr]::Zero
$callback = [Win32+EnumWindowsProc]{
    param($h, $l)
    $sb = New-Object System.Text.StringBuilder 512
    [Win32]::GetWindowText($h, $sb, 512) | Out-Null
    $title = $sb.ToString()
    if ($title -like "KeyAssort v 3.2.5*") { $script:hwnd = $h; return $false }
    return $true
}
[Win32]::EnumWindows($callback, [IntPtr]::Zero) | Out-Null
if ($script:hwnd -eq [IntPtr]::Zero) { "main window not found"; exit 1 }
[Win32]::SetForegroundWindow($script:hwnd) | Out-Null
Start-Sleep -Milliseconds 500

# Close any open menu or dialog.
[System.Windows.Forms.SendKeys]::SendWait("{ESC}")
Start-Sleep -Milliseconds 300
[System.Windows.Forms.SendKeys]::SendWait("{ESC}")
Start-Sleep -Milliseconds 300

$w = [System.Windows.Automation.AutomationElement]::FromHandle($script:hwnd)
$cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::MenuItem)
$items = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$file = $null
foreach ($m in $items) {
    $r = $m.Current.BoundingRectangle
    if ($r.Y -lt 130 -and $r.X -lt 70) { $file = $m; break }
}
if ($file -eq $null) { "file menu not found"; exit 1 }
$ec = $file.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
if ($ec.Current.ExpandCollapseState -ne [System.Windows.Automation.ExpandCollapseState]::Expanded) {
    $ec.Expand()
    Start-Sleep -Milliseconds 500
}
[System.Windows.Forms.SendKeys]::SendWait("{DOWN}{DOWN}{ENTER}")
Start-Sleep -Milliseconds 1500
[System.Windows.Forms.SendKeys]::SendWait($Path)
Start-Sleep -Milliseconds 300
[System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
Start-Sleep -Seconds 12

$bmp = New-Object System.Drawing.Bitmap 1536, 864
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
$bmp.Save("D:\Temp\ka-ui-test\opened.png", [System.Drawing.Imaging.ImageFormat]::Png)
"opened $Path"
