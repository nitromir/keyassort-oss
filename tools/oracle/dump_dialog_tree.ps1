param([int]$ProcessId = 0, [string]$OutFile = "D:\Temp\ka-ui-test\dlg_tree.txt")
# Dump every automation element of the first non-file dialog of the process.
# ASCII only: Windows PowerShell 5.1 reads BOM-less files as ANSI.
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class DT {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
}
"@
$script:dialogs = New-Object System.Collections.ArrayList
$cb = [DT+E]{
    param($h, $l)
    $c = New-Object System.Text.StringBuilder 256
    $t = New-Object System.Text.StringBuilder 512
    [DT]::GetClassName($h, $c, 256) | Out-Null
    [DT]::GetWindowText($h, $t, 512) | Out-Null
    $p = 0
    [DT]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
    if ($c.ToString() -eq "#32770" -and ($ProcessId -eq 0 -or $p -eq $ProcessId)) {
        [void]$script:dialogs.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Pid = $p })
    }
    return $true
}
[DT]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
if ($script:dialogs.Count -eq 0) { "no dialog"; exit 1 }
$lines = New-Object System.Collections.ArrayList
foreach ($d in $script:dialogs) {
    [void]$lines.Add("DIALOG title='$($d.Title)'")
    $w = [System.Windows.Automation.AutomationElement]::FromHandle($d.Handle)
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
        $c = $e.Current
        $patterns = @()
        foreach ($p in $e.GetSupportedPatterns()) { $patterns += $p.ProgrammaticName.Replace("PatternIdentifiers.Pattern", "") }
        [void]$lines.Add(("{0}|{1}|{2}|{3}|{4}" -f $c.ControlType.ProgrammaticName, $c.ClassName, $c.AutomationId, $c.Name, ($patterns -join ",")))
    }
}
$lines | Set-Content -Path $OutFile -Encoding UTF8
$lines | Select-Object -First 40
"written $OutFile ($($lines.Count) lines)"
