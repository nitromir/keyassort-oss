param([int]$ProcessId = 0)
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class LW {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    public struct RECT { public int Left, Top, Right, Bottom; }
}
"@
$script:want = $ProcessId
$script:lines = @()
$cb = [LW+E]{
    param($h, $l)
    $p = 0
    [LW]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
    if ($p -ne $script:want) { return $true }
    $c = New-Object System.Text.StringBuilder 256
    $t = New-Object System.Text.StringBuilder 512
    [LW]::GetClassName($h, $c, 256) | Out-Null
    [LW]::GetWindowText($h, $t, 512) | Out-Null
    $r = New-Object LW+RECT
    [LW]::GetWindowRect($h, [ref]$r) | Out-Null
    $script:lines += ("{0}`t{1}`t{2}`t{3},{4},{5},{6}`t{7}" -f $h, $c.ToString(), $t.ToString(), $r.Left, $r.Top, ($r.Right-$r.Left), ($r.Bottom-$r.Top), $t.ToString())
    return $true
}
[LW]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
$script:lines
