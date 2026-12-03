param(
    [Parameter(Mandatory = $true)][string]$Path,
    [ValidateSet("serp", "wordstat", "suggest", "questions")]
    [string]$Kind = "serp",
    [ValidateSet("google", "yandex")][string]$Engine = "google",
    [int]$WaitSeconds = 10,
    [switch]$Start
)
# One collection experiment against the original KeyAssort 3.2.5 window.
# The caller must hold D:/Temp/ka-ui-test/oracle.lock.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class RCWin32 {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
[RCWin32]::SetProcessDPIAware() | Out-Null

function Get-MainWindow {
    $script:hwnd = [IntPtr]::Zero
    $cb = [RCWin32+EnumWindowsProc]{
        param($h, $l)
        $sb = New-Object System.Text.StringBuilder 512
        [RCWin32]::GetWindowText($h, $sb, 512) | Out-Null
        if ($sb.ToString() -like "KeyAssort v 3.*") { $script:hwnd = $h; return $false }
        return $true
    }
    [RCWin32]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $script:hwnd
}

function Click-At([int]$X, [int]$Y) {
    [RCWin32]::SetCursorPos($X, $Y) | Out-Null
    Start-Sleep -Milliseconds 120
    [RCWin32]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [RCWin32]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 900
}

function Save-Screen([string]$Name) {
    $bmp = New-Object System.Drawing.Bitmap 1920, 1080
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
    $bmp.Save("D:\Temp\ka-ui-test\$Name.png", [System.Drawing.Imaging.ImageFormat]::Png)
}

$hwnd = Get-MainWindow
if ($hwnd -eq [IntPtr]::Zero) { "main window not found"; exit 1 }
[RCWin32]::SetForegroundWindow($hwnd) | Out-Null
Start-Sleep -Milliseconds 600
[System.Windows.Forms.SendKeys]::SendWait("{ESC}")
Start-Sleep -Milliseconds 300

# Open the project with Ctrl+O (the File menu item order is not stable).
[System.Windows.Forms.SendKeys]::SendWait("^o")
Start-Sleep -Seconds 2
[System.Windows.Forms.SendKeys]::SendWait("^a")
Start-Sleep -Milliseconds 300
[System.Windows.Forms.SendKeys]::SendWait($Path)
Start-Sleep -Milliseconds 500
[System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
Start-Sleep -Seconds 10

# SERP flyout: the button is at (400,104); Google/Yandex items below it.
if ($Kind -eq "serp") {
    Click-At 400 104
    if ($Engine -eq "google") { Click-At 390 155 } else { Click-At 390 188 }
} else {
    # Сбор данных -> Статистика фраз (Wordstat) or Ключевые фразы (suggestions).
    Click-At 250 104
    Start-Sleep -Milliseconds 600
    if ($Kind -eq "wordstat") { Click-At 240 155 } else { Click-At 240 190 }
}
Start-Sleep -Seconds 3
Save-Screen "collect-dialog"
"main=$hwnd kind=$Kind engine=$Engine"
