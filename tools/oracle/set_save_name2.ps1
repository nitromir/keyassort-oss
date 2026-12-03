param([Parameter(Mandatory = $true)][string]$Path, [int]$ProcessId = 0)
# Set the filename in the vendor save dialog through the HWND behind the UIA
# "Edit" pane (AutomationId 1001).  That pane has no ValuePattern and its
# WinForms HWND is not a direct child of the #32770 dialog.
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class SSN3 {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, string l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
}
"@
$root = [System.Windows.Automation.AutomationElement]::RootElement
$cond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::AutomationIdProperty, '1001')
$edit = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
if ($edit -eq $null) { "filename edit not found"; exit 1 }
$h = [IntPtr]$edit.Current.NativeWindowHandle
"edit hwnd $h name '$($edit.Current.Name)'"
if ($h -eq [IntPtr]::Zero) { "no native hwnd"; exit 1 }
[SSN3]::SendMessage($h, 0x000C, [IntPtr]::Zero, $Path) | Out-Null
Start-Sleep -Milliseconds 400
$sb = New-Object System.Text.StringBuilder 512
[SSN3]::GetWindowText($h, $sb, 512) | Out-Null
"now '$($sb.ToString())'"
