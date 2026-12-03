param([int]$ProcessId = 0)
# Invoke the first "ОК" button in every message box owned by the process.
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::RootElement
$cond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $ProcessId)
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $cond)
$count = 0
foreach ($w in $wins) {
    if ($w.Current.ClassName -ne '#32770') { continue }
    $btnCond = New-Object System.Windows.Automation.AndCondition(
        (New-Object System.Windows.Automation.PropertyCondition(
            [System.Windows.Automation.AutomationElement]::NameProperty, 'ОК')),
        (New-Object System.Windows.Automation.PropertyCondition(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Button)))
    $btn = $w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
    if ($btn -ne $null) {
        $btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        $count++
    }
}
"dismissed $count"
