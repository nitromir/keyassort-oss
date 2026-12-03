param([int]$ProcessId = 0, [string]$OutFile = "D:\Temp\ka-ui-test\poscheck_tree.txt")
# Dump the tree of the first non-main KeyAssort window (dialog) of the process.
# ASCII only: Windows PowerShell 5.1 reads BOM-less files as ANSI.
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class PD {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
}
"@
$script:wins = New-Object System.Collections.ArrayList
$cb = [PD+E]{
    param($h, $l)
    $c = New-Object System.Text.StringBuilder 256
    $t = New-Object System.Text.StringBuilder 512
    [PD]::GetClassName($h, $c, 256) | Out-Null
    [PD]::GetWindowText($h, $t, 512) | Out-Null
    $p = 0
    [PD]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
    if ($ProcessId -eq 0 -or $p -eq $ProcessId) {
        [void]$script:wins.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Class = $c.ToString(); Pid = $p })
    }
    return $true
}
[PD]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
$lines = New-Object System.Collections.ArrayList
foreach ($d in $script:wins) {
    if ($d.Title -eq "" -or $d.Title -like "KeyAssort*" -or $d.Title -like "GlassPanel*") { continue }
    if ($d.Class -like ".NET*" -or $d.Class -like "GDI+*" -or $d.Class -like "IME*" -or $d.Class -like "MSCTFIME*") { continue }
    [void]$lines.Add("WINDOW title='$($d.Title)' class=$($d.Class) pid=$($d.Pid)")
    $w = [System.Windows.Automation.AutomationElement]::FromHandle($d.Handle)
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
        $c = $e.Current
        $patterns = @()
        foreach ($p in $e.GetSupportedPatterns()) { $patterns += $p.ProgrammaticName.Replace("PatternIdentifiers.Pattern", "") }
        [void]$lines.Add(("{0}|{1}|{2}|{3}|{4}" -f $c.ControlType.ProgrammaticName, $c.ClassName, $c.AutomationId, $c.Name, ($patterns -join ",")))
    }
}
if ($lines.Count -eq 0) { "no dialog window"; exit 1 }
$lines | Set-Content -Path $OutFile -Encoding UTF8
$lines | Select-Object -First 30
"written $OutFile ($($lines.Count) lines)"
