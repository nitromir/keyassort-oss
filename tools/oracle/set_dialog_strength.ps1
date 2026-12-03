param([Parameter(Mandatory = $true)][string]$Value, [int]$ProcessId = 0)
# Set the strength spinner in the open clustering dialog.  The dialog is a
# WinForms top-level window with dynamic automation ids, so locate the numeric
# EDIT control instead of a fixed id.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class DS3 {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, UIntPtr e);
}
"@
$script:want = $ProcessId
$script:handles = @()
$cb = [DS3+E]{
    param($h, $l)
    $p = 0
    [DS3]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
    if ($p -eq $script:want) { $script:handles += $h }
    return $true
}
[DS3]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
$edit = $null
$dlg = [IntPtr]::Zero
foreach ($h in $script:handles) {
    try {
        $w = [System.Windows.Automation.AutomationElement]::FromHandle($h)
        $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $hasMiddle = $false
        foreach ($e in $all) { if ($e.Current.Name -eq 'Middle') { $hasMiddle = $true; break } }
        if (-not $hasMiddle) { continue }
        foreach ($e in $all) {
            if ($e.Current.ClassName -match 'EDIT' -and $e.Current.Name -match '^\d+$') {
                $edit = $e; $dlg = $h; break
            }
        }
        if ($edit -ne $null) { break }
    } catch { }
}
if ($edit -eq $null) { "strength edit not found"; exit 1 }
[DS3]::SetForegroundWindow($dlg) | Out-Null
Start-Sleep -Milliseconds 400
$r = $edit.Current.BoundingRectangle
[DS3]::SetCursorPos([int]($r.X + $r.Width / 2), [int]($r.Y + $r.Height / 2)) | Out-Null
Start-Sleep -Milliseconds 150
[DS3]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
[DS3]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
Start-Sleep -Milliseconds 200
[System.Windows.Forms.SendKeys]::SendWait("{END}")
Start-Sleep -Milliseconds 100
for ($i = 0; $i -lt 6; $i++) { [System.Windows.Forms.SendKeys]::SendWait("{BACKSPACE}") }
Start-Sleep -Milliseconds 150
[System.Windows.Forms.SendKeys]::SendWait($Value)
Start-Sleep -Milliseconds 300
"strength now '$($edit.Current.Name)'"
