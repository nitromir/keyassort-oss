param([int]$X, [int]$Y)
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Win32 {
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
[Win32]::SetProcessDPIAware() | Out-Null
$p = Get-Process -Id 26812 -ErrorAction SilentlyContinue; if (-not $p) { $p = Get-Process KeyAssort | Select-Object -First 1 }
[Win32]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
Start-Sleep -Milliseconds 300
[Win32]::SetCursorPos($X, $Y) | Out-Null
Start-Sleep -Milliseconds 100
[Win32]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
[Win32]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
"clicked at $X,$Y"
Start-Sleep -Milliseconds 1200
