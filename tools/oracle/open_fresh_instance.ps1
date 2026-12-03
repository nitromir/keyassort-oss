param(
    [Parameter(Mandatory = $true)][string]$Path,
    [int]$WaitSeconds = 25
)
# Start a dedicated KeyAssort instance and open a project in it.
# ASCII only: Windows PowerShell 5.1 reads BOM-less files as ANSI.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class FI {
    public delegate bool E(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(E f, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder t, int c);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, UIntPtr e);
}
"@
[FI]::SetProcessDPIAware() | Out-Null

$exe = "C:\Users\Admin\AppData\Local\Apps\2.0\9KABTRDG.10A\V8TL57PB.OXZ\keya..tion_5760b4ae34c99e68_0003.0002_360f969531d4fa7c\KeyAssort.exe"

function Get-Windows {
    $list = New-Object System.Collections.ArrayList
    $cb = [FI+E]{
        param($h, $l)
        $t = New-Object System.Text.StringBuilder 512
        $c = New-Object System.Text.StringBuilder 256
        [FI]::GetWindowText($h, $t, 512) | Out-Null
        [FI]::GetClassName($h, $c, 256) | Out-Null
        $p = 0
        [FI]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
        [void]$list.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Class = $c.ToString(); Pid = $p })
        return $true
    }
    [FI]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $list
}

function Bring-ToFront([IntPtr]$Handle) {
    [FI]::ShowWindow($Handle, 6) | Out-Null
    Start-Sleep -Milliseconds 250
    [FI]::ShowWindow($Handle, 9) | Out-Null
    [FI]::SetForegroundWindow($Handle) | Out-Null
    Start-Sleep -Milliseconds 600
}

function Click-At([int]$X, [int]$Y) {
    [FI]::SetCursorPos($X, $Y) | Out-Null
    Start-Sleep -Milliseconds 150
    [FI]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [FI]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 900
}

function Save-Screen([string]$Name) {
    $bmp = New-Object System.Drawing.Bitmap 1920, 1080
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
    $bmp.Save("D:\Temp\ka-ui-test\$Name.png", [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
}

$before = (Get-Process | Where-Object ProcessName -eq 'KeyAssort').Id
Start-Process $exe
Start-Sleep -Seconds 8
$proc = Get-Process | Where-Object {
    $_.ProcessName -eq 'KeyAssort' -and $before -notcontains $_.Id -and $_.MainWindowHandle -ne 0
} | Select-Object -First 1
if (-not $proc) { "new instance not found"; exit 1 }
$pidTarget = $proc.Id
"new instance pid=$pidTarget"

$main = Get-Windows | Where-Object { $_.Pid -eq $pidTarget -and $_.Title -like "KeyAssort v 3.*" } | Select-Object -First 1
if (-not $main) { "main window not found"; exit 1 }
Bring-ToFront $main.Handle
Click-At 36 42
Click-At 75 93
Start-Sleep -Seconds 2

$dialog = Get-Windows | Where-Object { $_.Class -eq "#32770" -and $_.Pid -eq $pidTarget } | Select-Object -First 1
if (-not $dialog) { "open dialog not found"; Save-Screen "pos-fail"; exit 1 }
Bring-ToFront $dialog.Handle
$w = [System.Windows.Automation.AutomationElement]::FromHandle($dialog.Handle)
$all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$edit = $null
foreach ($e in $all) {
    $c = $e.Current
    if ($c.AutomationId -eq "1148" -and $c.ClassName -eq "Edit") { $edit = $e; break }
}
if (-not $edit) { "file name edit not found"; Save-Screen "pos-fail"; exit 1 }
$r = $edit.Current.BoundingRectangle
Click-At ([int]($r.X + $r.Width / 2)) ([int]($r.Y + $r.Height / 2))
[System.Windows.Forms.SendKeys]::SendWait("^a")
[System.Windows.Forms.SendKeys]::SendWait($Path)
Start-Sleep -Milliseconds 500
[System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
Start-Sleep -Seconds $WaitSeconds
Save-Screen "pos-opened"
"opened $Path in pid $pidTarget"
