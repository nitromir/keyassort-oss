param(
    [Parameter(Mandatory = $true)][string]$Name,
    [int]$ProcessId = 26812
)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class CN {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
$p = Get-Process -Id $ProcessId -ErrorAction Stop
[CN]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Start-Sleep -Milliseconds 300
$root = [System.Windows.Automation.AutomationElement]::RootElement
$cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, $Name)
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
if ($all.Count -eq 0) { "not found: $Name"; exit 1 }
$target = $null
foreach ($e in $all) {
    $c = $e.Current
    if ($c.ProcessId -eq $ProcessId -and $c.IsOffscreen -eq $false) { $target = $e; break }
}
if ($target -eq $null) { $target = $all[0] }
try {
    $target.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    "invoked $Name"
} catch {
    $r = $target.Current.BoundingRectangle
    $x = [int]($r.X + $r.Width / 2); $y = [int]($r.Y + $r.Height / 2)
    [CN]::SetCursorPos($x, $y) | Out-Null
    Start-Sleep -Milliseconds 100
    [CN]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [CN]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    "clicked $Name at $x,$y"
}
