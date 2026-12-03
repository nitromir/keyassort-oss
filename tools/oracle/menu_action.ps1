param(
    [Parameter(Mandatory = $true)][string[]]$MenuPath,
    [string]$DialogPath = "",
    [int]$ProcessId = 26812,
    [int]$WaitSeconds = 3
)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class MA {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, UIntPtr e);
}
"@
function Click-Element($e) {
    $r = $e.Current.BoundingRectangle
    $x = [int]($r.X + $r.Width / 2); $y = [int]($r.Y + $r.Height / 2)
    [MA]::SetCursorPos($x, $y) | Out-Null
    Start-Sleep -Milliseconds 120
    [MA]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero)
    [MA]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
    "clicked '$($e.Current.Name)' at $x,$y"
}
$p = Get-Process -Id $ProcessId -ErrorAction Stop
[MA]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Start-Sleep -Milliseconds 300
[System.Windows.Forms.SendKeys]::SendWait("{ESC}")
Start-Sleep -Milliseconds 300
$root = [System.Windows.Automation.AutomationElement]::RootElement
function Find-Item([string]$name) {
    $cond = New-Object System.Windows.Automation.AndCondition(
        (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, $name)),
        (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::MenuItem))
    )
    $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
    foreach ($e in $all) {
        if ($e.Current.ProcessId -eq $ProcessId -and $e.Current.IsOffscreen -eq $false) { return $e }
    }
    return $null
}
for ($i = 0; $i -lt $MenuPath.Count; $i++) {
    $name = $MenuPath[$i]
    $item = $null
    for ($try = 0; $try -lt 10 -and $item -eq $null; $try++) {
        $item = Find-Item $name
        if ($item -eq $null) { Start-Sleep -Milliseconds 300 }
    }
    if ($item -eq $null) { "menu item not found: $name"; exit 1 }
    Click-Element $item | Out-Null
    Start-Sleep -Milliseconds 700
}
if ($DialogPath -ne "") {
    Start-Sleep -Seconds $WaitSeconds
    [System.Windows.Forms.SendKeys]::SendWait($DialogPath)
    Start-Sleep -Milliseconds 700
    [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
    "typed dialog path: $DialogPath"
}
Start-Sleep -Seconds 1
"done"
