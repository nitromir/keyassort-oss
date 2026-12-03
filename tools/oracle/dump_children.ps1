param([int]$ProcessId = 0)
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class DC {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr p, E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    public struct RECT { public int Left, Top, Right, Bottom; }
}
"@
$script:dlg = [IntPtr]::Zero
$script:best = 0
$cb = [DC+E]{
    param($h, $l)
    $c = New-Object System.Text.StringBuilder 256
    [DC]::GetClassName($h, $c, 256) | Out-Null
    if ($c.ToString() -eq '#32770') {
        $r = New-Object DC+RECT
        [DC]::GetWindowRect($h, [ref]$r) | Out-Null
        $w = $r.Right - $r.Left
        if ($w -gt $script:best) { $script:best = $w; $script:dlg = $h }
    }
    return $true
}
[DC]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
if ($script:dlg -eq [IntPtr]::Zero) { "dialog not found"; exit 1 }
"dialog $($script:dlg) width $($script:best)"
$ccb = [DC+E]{
    param($h, $l)
    $c = New-Object System.Text.StringBuilder 256
    $t = New-Object System.Text.StringBuilder 512
    [DC]::GetClassName($h, $c, 256) | Out-Null
    [DC]::GetWindowText($h, $t, 512) | Out-Null
    $r = New-Object DC+RECT
    [DC]::GetWindowRect($h, [ref]$r) | Out-Null
    "{0}`t{1}`t{2},{3},{4},{5}`t{6}" -f $h, $c.ToString(), $r.Left, $r.Top, ($r.Right-$r.Left), ($r.Bottom-$r.Top), $t.ToString()
    return $true
}
[DC]::EnumChildWindows($script:dlg, $ccb, [IntPtr]::Zero) | Out-Null
