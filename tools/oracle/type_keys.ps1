param(
    [Parameter(Mandatory = $true)][string]$Text,
    [int]$ProcessId = 0,
    [switch]$Enter,
    [switch]$SelectAll,
    [switch]$NoFocus,
    [long]$Handle = 0
)
# Send keystrokes to the foreground KeyAssort window (dialog-aware).
# ASCII only: Windows PowerShell 5.1 reads BOM-less files as ANSI.
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class TK {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}
"@
$script:target = [IntPtr]::Zero
$cb = [TK+E]{
    param($h, $l)
    $c = New-Object System.Text.StringBuilder 256
    $t = New-Object System.Text.StringBuilder 512
    [TK]::GetClassName($h, $c, 256) | Out-Null
    [TK]::GetWindowText($h, $t, 512) | Out-Null
    $p = 0
    [TK]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
    if ($ProcessId -ne 0 -and $p -ne $ProcessId) { return $true }
    if ($c.ToString() -eq "#32770" -or $t.ToString() -like "KeyAssort v 3.*") {
        $script:target = $h
        if ($c.ToString() -eq "#32770") { return $false }
    }
    return $true
}
[TK]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
if ($Handle -ne 0) { $script:target = [IntPtr]$Handle }
if ($script:target -eq [IntPtr]::Zero) { "no target window"; exit 1 }
if (-not $NoFocus) {
    [TK]::SetForegroundWindow($script:target) | Out-Null
    Start-Sleep -Milliseconds 400
    if ([TK]::GetForegroundWindow() -ne $script:target) { "warning: target is not foreground" }
}
if ($SelectAll) {
    [System.Windows.Forms.SendKeys]::SendWait("^a")
    Start-Sleep -Milliseconds 150
}
[System.Windows.Forms.SendKeys]::SendWait($Text)
Start-Sleep -Milliseconds 300
if ($Enter) {
    [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
}
"sent '$Text' to $($script:target)"
