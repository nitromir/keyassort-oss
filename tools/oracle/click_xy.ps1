param([int]$X, [int]$Y, [int]$ProcessId = 0, [switch]$Ctrl, [switch]$NoFocus)
# Click a physical screen coordinate after bringing the KeyAssort window forward.
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class CK {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, UIntPtr e);
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
}
"@
[CK]::SetProcessDPIAware() | Out-Null
$script:h = [IntPtr]::Zero
$cb = [CK+E]{
    param($h, $l)
    $t = New-Object System.Text.StringBuilder 512
    [CK]::GetWindowText($h, $t, 512) | Out-Null
    $p = 0
    [CK]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
    if ($t.ToString() -like "KeyAssort v 3.*" -and ($ProcessId -eq 0 -or $p -eq $ProcessId)) {
        $script:h = $h
        return $false
    }
    return $true
}
[CK]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
if ($script:h -eq [IntPtr]::Zero) { "main window not found"; exit 1 }
if (-not $NoFocus) {
    [CK]::ShowWindow($script:h, 6) | Out-Null
    Start-Sleep -Milliseconds 200
    [CK]::ShowWindow($script:h, 9) | Out-Null
    [CK]::SetForegroundWindow($script:h) | Out-Null
    Start-Sleep -Milliseconds 500
}
[CK]::SetCursorPos($X, $Y) | Out-Null
Start-Sleep -Milliseconds 150
if ($Ctrl) { [CK]::keybd_event(0x11, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 80 }
[CK]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
[CK]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
Start-Sleep -Milliseconds 300
if ($Ctrl) { [CK]::keybd_event(0x11, 0, 2, [UIntPtr]::Zero); Start-Sleep -Milliseconds 80 }
Start-Sleep -Milliseconds 600
"clicked $X,$Y"
