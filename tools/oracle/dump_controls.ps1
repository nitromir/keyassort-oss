param([int]$ProcessId = 0)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
if ($ProcessId -gt 0) {
    $p = Get-Process -Id $ProcessId
} else {
    $p = Get-Process | Where-Object { $_.ProcessName -eq 'KeyAssort' -and $_.MainWindowHandle -ne 0 } |
        Sort-Object StartTime -Descending | Select-Object -First 1
}
$w = [System.Windows.Automation.AutomationElement]::FromHandle($p.MainWindowHandle)
$all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$i = 0
foreach ($e in $all) {
    $c = $e.Current
    $r = $c.BoundingRectangle
    "{0}`t{1}`t{2}`t{3}`t{4}`t{5},{6},{7},{8}" -f $i, $c.ControlType.ProgrammaticName, $c.ClassName, $c.AutomationId, $c.Name, [int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height
    $i++
}
