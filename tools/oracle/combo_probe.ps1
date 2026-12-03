param([int]$ProcessId = 0)
# Probe Win32 combo boxes of the first non-main KeyAssort dialog.
# ASCII only: Windows PowerShell 5.1 reads BOM-less files as ANSI.
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class CP {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessageStr(IntPtr h, uint msg, IntPtr w, StringBuilder l);
}
"@
$script:wins = New-Object System.Collections.ArrayList
$cb = [CP+E]{
    param($h, $l)
    $c = New-Object System.Text.StringBuilder 256
    $t = New-Object System.Text.StringBuilder 512
    [CP]::GetClassName($h, $c, 256) | Out-Null
    [CP]::GetWindowText($h, $t, 512) | Out-Null
    $p = 0
    [CP]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
    if ($ProcessId -eq 0 -or $p -eq $ProcessId) {
        [void]$script:wins.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Class = $c.ToString(); Pid = $p })
    }
    return $true
}
[CP]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
$dlg = $null
foreach ($w in $script:wins) {
    if ($w.Title -eq "" -or $w.Title -like "KeyAssort*" -or $w.Title -like "GlassPanel*") { continue }
    if ($w.Class -like ".NET*" -or $w.Class -like "GDI+*" -or $w.Class -like "IME*" -or $w.Class -like "MSCTFIME*") { continue }
    $dlg = $w
    break
}
if (-not $dlg) { "no dialog"; exit 1 }
"DIALOG title='$($dlg.Title)' handle=$($dlg.Handle)"
$script:children = New-Object System.Collections.ArrayList
$cb2 = [CP+E]{
    param($h, $l)
    $c = New-Object System.Text.StringBuilder 256
    [CP]::GetClassName($h, $c, 256) | Out-Null
    [void]$script:children.Add([pscustomobject]@{ Handle = $h; Class = $c.ToString() })
    return $true
}
[CP]::EnumChildWindows($dlg.Handle, $cb2, [IntPtr]::Zero) | Out-Null
foreach ($ch in $script:children) {
    if ($ch.Class -notlike "*COMBOBOX*") { continue }
    $count = [int][CP]::SendMessage($ch.Handle, 0x0146, [IntPtr]::Zero, [IntPtr]::Zero)
    $sel = [int][CP]::SendMessage($ch.Handle, 0x0147, [IntPtr]::Zero, [IntPtr]::Zero)
    "COMBO handle=$($ch.Handle) count=$count sel=$sel"
    for ($i = 0; $i -lt $count; $i++) {
        $len = [int][CP]::SendMessage($ch.Handle, 0x0149, [IntPtr]$i, [IntPtr]::Zero)
        $sb = New-Object System.Text.StringBuilder ($len + 2)
        [CP]::SendMessageStr($ch.Handle, 0x0148, [IntPtr]$i, $sb) | Out-Null
        "   [$i] '$($sb.ToString())'"
    }
}
