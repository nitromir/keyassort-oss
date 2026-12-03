param(
    [string]$Project = "D:\Temp\ka-ui-test\pos-oracle.kap",
    [int]$WaitSeconds = 12
)
# Ensure the project is open in a KeyAssort window, select three phrases and
# open SERP -> Проверка позиций, then dump the dialog. ASCII only.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class EX {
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
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
}
"@
[EX]::SetProcessDPIAware() | Out-Null

function Get-Windows {
    $list = New-Object System.Collections.ArrayList
    $cb = [EX+E]{
        param($h, $l)
        $t = New-Object System.Text.StringBuilder 512
        $c = New-Object System.Text.StringBuilder 256
        [EX]::GetWindowText($h, $t, 512) | Out-Null
        [EX]::GetClassName($h, $c, 256) | Out-Null
        $p = 0
        [EX]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
        [void]$list.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Class = $c.ToString(); Pid = $p })
        return $true
    }
    [EX]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $list
}

function Bring-ToFront([IntPtr]$Handle) {
    [EX]::ShowWindow($Handle, 6) | Out-Null
    Start-Sleep -Milliseconds 250
    [EX]::ShowWindow($Handle, 9) | Out-Null
    [EX]::SetForegroundWindow($Handle) | Out-Null
    Start-Sleep -Milliseconds 600
}

function Click-At([int]$X, [int]$Y, [switch]$Ctrl) {
    [EX]::SetCursorPos($X, $Y) | Out-Null
    Start-Sleep -Milliseconds 150
    if ($Ctrl) { [EX]::keybd_event(0x11, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 80 }
    [EX]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [EX]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 400
    if ($Ctrl) { [EX]::keybd_event(0x11, 0, 2, [UIntPtr]::Zero); Start-Sleep -Milliseconds 80 }
    Start-Sleep -Milliseconds 500
}

function Save-Screen([string]$Name) {
    $bmp = New-Object System.Drawing.Bitmap 1920, 1080
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
    $bmp.Save("D:\Temp\ka-ui-test\$Name.png", [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
}

function Open-Project([IntPtr]$MainHandle, [string]$Path) {
    Bring-ToFront $MainHandle
    Click-At 36 42
    Click-At 75 93
    Start-Sleep -Seconds 2
    $pidMain = 0
    [EX]::GetWindowThreadProcessId($MainHandle, [ref]$pidMain) | Out-Null
    $dialog = Get-Windows | Where-Object { $_.Class -eq "#32770" -and $_.Pid -eq $pidMain } | Select-Object -First 1
    if (-not $dialog) { return $false }
    Bring-ToFront $dialog.Handle
    $w = [System.Windows.Automation.AutomationElement]::FromHandle($dialog.Handle)
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $edit = $null
    foreach ($e in $all) {
        $c = $e.Current
        if ($c.AutomationId -eq "1148" -and $c.ClassName -eq "Edit") { $edit = $e; break }
    }
    if (-not $edit) { return $false }
    $r = $edit.Current.BoundingRectangle
    Click-At ([int]($r.X + $r.Width / 2)) ([int]($r.Y + $r.Height / 2))
    [System.Windows.Forms.SendKeys]::SendWait("{HOME}+{END}")
    [System.Windows.Forms.SendKeys]::SendWait($Path)
    Start-Sleep -Milliseconds 400
    [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
    Start-Sleep -Seconds $WaitSeconds
    return $true
}

# Find an instance that already shows the project.
$main = Get-Windows | Where-Object { $_.Title -like "KeyAssort v 3.*" -and $_.Title.Contains($Project) } | Select-Object -First 1
if (-not $main) {
    $exe = "C:\Users\Admin\AppData\Local\Apps\2.0\9KABTRDG.10A\V8TL57PB.OXZ\keya..tion_5760b4ae34c99e68_0003.0002_360f969531d4fa7c\KeyAssort.exe"
    $before = (Get-Process | Where-Object ProcessName -eq 'KeyAssort').Id
    Start-Process $exe
    Start-Sleep -Seconds 7
    $proc = Get-Process | Where-Object {
        $_.ProcessName -eq 'KeyAssort' -and $before -notcontains $_.Id -and $_.MainWindowHandle -ne 0
    } | Select-Object -First 1
    if (-not $proc) { "no instance"; exit 1 }
    $main = Get-Windows | Where-Object { $_.Pid -eq $proc.Id -and $_.Title -like "KeyAssort v 3.*" } | Select-Object -First 1
    if (-not $main) { "no main window"; exit 1 }
    if (-not (Open-Project $main.Handle $Project)) { "open failed"; exit 1 }
    $main = Get-Windows | Where-Object { $_.Pid -eq $proc.Id -and $_.Title -like "KeyAssort v 3.*" } | Select-Object -First 1
}
$pidTarget = $main.Pid
"using pid=$pidTarget title='$($main.Title)'"
Bring-ToFront $main.Handle

# Select three phrase rows in the left tree (first row, then Ctrl+click two).
Click-At 200 264
Click-At 200 279 -Ctrl
Click-At 200 294 -Ctrl
Save-Screen "pos-selected"

# SERP flyout -> Проверка позиций.
Click-At 400 104
Click-At 430 222
Start-Sleep -Seconds 3
Save-Screen "pos-dialog"

$dialogs = Get-Windows | Where-Object { $_.Class -eq "#32770" -and $_.Pid -eq $pidTarget }
if ($dialogs.Count -eq 0) { "no dialog"; exit 1 }
foreach ($d in $dialogs) {
    "DIALOG title='$($d.Title)'"
    $w = [System.Windows.Automation.AutomationElement]::FromHandle($d.Handle)
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
        $c = $e.Current
        if ($c.ControlType.ProgrammaticName -match "Edit|ComboBox|Button|CheckBox|RadioButton|Spinner|Text|Pane") {
            $r = $c.BoundingRectangle
            if ($r.Width -gt 0) {
                "{0}|{1}|{2}|{3}|{4}" -f $c.ControlType.ProgrammaticName, $c.ClassName, $c.AutomationId, $c.Name, "$([int]$r.X),$([int]$r.Y),$([int]$r.Width),$([int]$r.Height)"
            }
        }
    }
}
