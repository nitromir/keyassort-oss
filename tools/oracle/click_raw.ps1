param([int]$X, [int]$Y)
# Raw screen click: does not touch the foreground window (toast-safe).
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class RawClick {
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
[RawClick]::SetProcessDPIAware() | Out-Null
[RawClick]::SetCursorPos($X, $Y) | Out-Null
Start-Sleep -Milliseconds 150
[RawClick]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
[RawClick]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
"raw click $X,$Y"
