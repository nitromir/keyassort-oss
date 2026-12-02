param([string]$Title)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class DW {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
}
"@
$script:hwnd=[IntPtr]::Zero
$cb=[DW+EnumWindowsProc]{ param($h,$l); $sb=New-Object System.Text.StringBuilder 512; [DW]::GetWindowText($h,$sb,512)|Out-Null; if($sb.ToString() -eq $Title){$script:hwnd=$h; return $false}; return $true }
[DW]::EnumWindows($cb,[IntPtr]::Zero)|Out-Null
if($script:hwnd -eq [IntPtr]::Zero){"not found"; exit 1}
$w=[System.Windows.Automation.AutomationElement]::FromHandle($script:hwnd)
$all=$w.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition)
foreach($e in $all){$c=$e.Current; $r=$c.BoundingRectangle; "{0}`t{1}`t{2}`t{3}`t{4},{5},{6},{7}" -f $c.ControlType.ProgrammaticName,$c.ClassName,$c.AutomationId,$c.Name,[int]$r.X,[int]$r.Y,[int]$r.Width,[int]$r.Height}
