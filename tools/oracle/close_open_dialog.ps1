param([int]$ProcessId = 0)
# Close the standard file-open dialog by invoking its Cancel button.
# ASCII only: Windows PowerShell 5.1 reads BOM-less files as ANSI.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class CO {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
}
"@
$script:dialogs = New-Object System.Collections.ArrayList
$cb = [CO+E]{
    param($h, $l)
    $c = New-Object System.Text.StringBuilder 256
    $t = New-Object System.Text.StringBuilder 512
    [CO]::GetClassName($h, $c, 256) | Out-Null
    [CO]::GetWindowText($h, $t, 512) | Out-Null
    $p = 0
    [CO]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
    if ($c.ToString() -eq "#32770" -and ($ProcessId -eq 0 -or $p -eq $ProcessId)) {
        [void]$script:dialogs.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Pid = $p })
    }
    return $true
}
[CO]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
if ($script:dialogs.Count -eq 0) { "no dialog"; exit 0 }
foreach ($d in $script:dialogs) {
    "closing '$($d.Title)' pid=$($d.Pid)"
}
foreach ($d in $script:dialogs) {
    [CO]::PostMessage($d.Handle, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
    Start-Sleep -Milliseconds 600
}
"done"
