param([int]$ProcessId = 0)
# Dump the Windows file-open dialog of a KeyAssort process (diagnostics).
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class DD2 {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
}
"@
function Get-Windows {
    $list = New-Object System.Collections.ArrayList
    $cb = [DD2+E]{
        param($h, $l)
        $t = New-Object System.Text.StringBuilder 512
        $c = New-Object System.Text.StringBuilder 256
        [DD2]::GetWindowText($h, $t, 512) | Out-Null
        [DD2]::GetClassName($h, $c, 256) | Out-Null
        $wpid = 0
        [DD2]::GetWindowThreadProcessId($h, [ref]$wpid) | Out-Null
        [void]$list.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Class = $c.ToString(); Pid = $wpid })
        return $true
    }
    [DD2]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $list
}
$dialog = Get-Windows | Where-Object {
    $_.Class -eq "#32770" -and ($ProcessId -eq 0 -or $_.Pid -eq $ProcessId)
} | Select-Object -First 1
if (-not $dialog) { "no dialog"; exit 1 }
"DIALOG: pid=$($dialog.Pid) title='$($dialog.Title)'"
$w = [System.Windows.Automation.AutomationElement]::FromHandle($dialog.Handle)
$all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
foreach ($e in $all) {
    $c = $e.Current
    if ($c.ControlType.ProgrammaticName -match "Edit|Button|ComboBox") {
        $patterns = @()
        foreach ($p in $e.GetSupportedPatterns()) { $patterns += $p.ProgrammaticName }
        "{0}|{1}|{2}|{3}|{4}" -f $c.ControlType.ProgrammaticName, $c.AutomationId, $c.Name, $c.ClassName, ($patterns -join ",")
    }
}
