param(
    [Parameter(Mandatory = $true)][string[]]$MenuPath,
    [int]$ProcessId = 26812
)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class IM {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
}
"@
$p = Get-Process -Id $ProcessId -ErrorAction Stop
$hwnd = $p.MainWindowHandle
[IM]::SetForegroundWindow($hwnd) | Out-Null
Start-Sleep -Milliseconds 400
$root = [System.Windows.Automation.AutomationElement]::RootElement
$main = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
function Find-MenuItem([string]$name, $scope) {
    $cond = New-Object System.Windows.Automation.AndCondition(
        (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, $name)),
        (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::MenuItem))
    )
    return $scope.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
}
$depth = 0
foreach ($name in $MenuPath) {
    $item = $null
    if ($depth -eq 0) { $item = Find-MenuItem $name $main }
    if ($item -eq $null) { $item = Find-MenuItem $name $root }
    if ($item -eq $null) { "menu item not found: $name"; exit 1 }
    $isLast = ($depth -eq $MenuPath.Count - 1)
    if ($isLast) {
        try {
            $item.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            "invoked $name"
        } catch {
            $item.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand()
            "expanded $name"
        }
        exit 0
    }
    try {
        $item.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand()
    } catch {
        "cannot expand $name"; exit 1
    }
    Start-Sleep -Milliseconds 500
    $depth++
}
