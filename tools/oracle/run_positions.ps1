param(
    [Parameter(Mandatory = $true)][string]$Path,
    [int]$ProcessId = 0,
    [int]$WaitSeconds = 15,
    [switch]$OpenOnly
)
# Drive one position-check experiment in the original KeyAssort window.
# The caller must hold D:/Temp/ka-ui-test/oracle.lock.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class PWin32 {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int cmd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
[PWin32]::SetProcessDPIAware() | Out-Null

function Get-MainWindow([int]$TargetPid) {
    if ($TargetPid -gt 0) {
        $proc = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
        if ($proc -eq $null) { return [IntPtr]::Zero }
        return [IntPtr]$proc.MainWindowHandle
    }
    $proc = Get-Process | Where-Object {
        $_.ProcessName -eq 'KeyAssort' -and $_.MainWindowHandle -ne 0
    } | Sort-Object StartTime -Descending | Select-Object -First 1
    if ($proc -eq $null) { return [IntPtr]::Zero }
    return [IntPtr]$proc.MainWindowHandle
}

function Click-At([int]$X, [int]$Y) {
    [PWin32]::SetCursorPos($X, $Y) | Out-Null
    Start-Sleep -Milliseconds 120
    [PWin32]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [PWin32]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 900
}

function Save-Screen([string]$Name) {
    $bmp = New-Object System.Drawing.Bitmap 1920, 1080
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
    $bmp.Save("D:\Temp\ka-ui-test\$Name.png", [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
}

$hwnd = Get-MainWindow $ProcessId
if ($hwnd -eq [IntPtr]::Zero) { "main window not found for pid $ProcessId"; exit 1 }
[PWin32]::ShowWindow($hwnd, 9) | Out-Null
[PWin32]::SetForegroundWindow($hwnd) | Out-Null
Start-Sleep -Milliseconds 700
[System.Windows.Forms.SendKeys]::SendWait("{ESC}")
Start-Sleep -Milliseconds 300

# Open the project with Ctrl+O (the File menu item order is not stable).
[System.Windows.Forms.SendKeys]::SendWait("^o")
Start-Sleep -Milliseconds 1500
[System.Windows.Forms.SendKeys]::SendWait($Path)
Start-Sleep -Milliseconds 400
[System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
Start-Sleep -Seconds $WaitSeconds
Save-Screen "pos-opened"
"main=$hwnd pid=$ProcessId opened=$Path"
