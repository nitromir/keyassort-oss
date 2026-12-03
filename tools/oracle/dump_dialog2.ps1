param([int]$ProcessId = 0)
# Dump every automation element of the file-open dialog (diagnostics, ASCII only).
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class DD3 {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
}
"@
$script:dialogs = New-Object System.Collections.ArrayList
$cb = [DD3+E]{
    param($h, $l)
    $c = New-Object System.Text.StringBuilder 256
    $t = New-Object System.Text.StringBuilder 512
    [DD3]::GetClassName($h, $c, 256) | Out-Null
    [DD3]::GetWindowText($h, $t, 512) | Out-Null
    $p = 0
    [DD3]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
    if ($c.ToString() -eq "#32770" -and ($ProcessId -eq 0 -or $p -eq $ProcessId)) {
        [void]$script:dialogs.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Pid = $p })
    }
    return $true
}
[DD3]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
if ($script:dialogs.Count -eq 0) { "no dialog"; exit 1 }
foreach ($d in $script:dialogs) {
    "DIALOG pid=$($d.Pid) title='$($d.Title)' handle=$($d.Handle)"
    $w = [System.Windows.Automation.AutomationElement]::FromHandle($d.Handle)
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
        $c = $e.Current
        if ($c.ControlType.ProgrammaticName -match "Edit|ComboBox|Button") {
            $r = $c.BoundingRectangle
            "{0}|{1}|{2}|{3}|{4},{5},{6},{7}" -f $c.ControlType.ProgrammaticName, $c.ClassName, $c.AutomationId, $c.Name, [int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height
        }
        $r2 = $c.BoundingRectangle
        if ($r2.Y -gt 880) {
            "BOTTOM|{0}|{1}|{2}|{3}|{4},{5},{6},{7}" -f $c.ControlType.ProgrammaticName, $c.ClassName, $c.AutomationId, $c.Name, [int]$r2.X, [int]$r2.Y, [int]$r2.Width, [int]$r2.Height
        }
    }
}
