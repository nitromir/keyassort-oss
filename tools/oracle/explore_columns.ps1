param(
    [string]$Project = "D:\Temp\ka-ui-test\pos-oracle.kap",
    [int]$WaitSeconds = 12
)
# Ensure the project is open, open Вид -> Управление столбцами and dump the
# manager window tree. ASCII only.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class EC {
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
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
}
"@
[EC]::SetProcessDPIAware() | Out-Null

function Get-Windows {
    $list = New-Object System.Collections.ArrayList
    $cb = [EC+E]{
        param($h, $l)
        $t = New-Object System.Text.StringBuilder 512
        $c = New-Object System.Text.StringBuilder 256
        [EC]::GetWindowText($h, $t, 512) | Out-Null
        [EC]::GetClassName($h, $c, 256) | Out-Null
        $p = 0
        [EC]::GetWindowThreadProcessId($h, [ref]$p) | Out-Null
        [void]$list.Add([pscustomobject]@{ Handle = $h; Title = $t.ToString(); Class = $c.ToString(); Pid = $p })
        return $true
    }
    [EC]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $list
}

function Bring-ToFront([IntPtr]$Handle) {
    [EC]::ShowWindow($Handle, 6) | Out-Null
    Start-Sleep -Milliseconds 250
    [EC]::ShowWindow($Handle, 9) | Out-Null
    [EC]::SetForegroundWindow($Handle) | Out-Null
    Start-Sleep -Milliseconds 600
}

function Click-At([int]$X, [int]$Y) {
    [EC]::SetCursorPos($X, $Y) | Out-Null
    Start-Sleep -Milliseconds 150
    [EC]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [EC]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 900
}

function Save-Screen([string]$Name) {
    $bmp = New-Object System.Drawing.Bitmap 1920, 1080
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen(0, 0, 0, 0, $bmp.Size)
    $bmp.Save("D:\Temp\ka-ui-test\$Name.png", [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
}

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
    Bring-ToFront $main.Handle
    Click-At 36 42
    Click-At 75 93
    Start-Sleep -Seconds 2
    $dialog = Get-Windows | Where-Object { $_.Class -eq "#32770" -and $_.Pid -eq $proc.Id } | Select-Object -First 1
    if ($dialog) {
        Bring-ToFront $dialog.Handle
        $w = [System.Windows.Automation.AutomationElement]::FromHandle($dialog.Handle)
        $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $edit = $null
        foreach ($e in $all) {
            $c = $e.Current
            if ($c.AutomationId -eq "1148" -and $c.ClassName -eq "Edit") { $edit = $e; break }
        }
        if ($edit) {
            $r = $edit.Current.BoundingRectangle
            Click-At ([int]($r.X + $r.Width / 2)) ([int]($r.Y + $r.Height / 2))
            [System.Windows.Forms.SendKeys]::SendWait("{HOME}+{END}")
            [System.Windows.Forms.SendKeys]::SendWait($Project)
            Start-Sleep -Milliseconds 400
            [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
        }
    }
    Start-Sleep -Seconds $WaitSeconds
    $main = Get-Windows | Where-Object { $_.Pid -eq $proc.Id -and $_.Title -like "KeyAssort v 3.*" } | Select-Object -First 1
}
$pidTarget = $main.Pid
"using pid=$pidTarget title='$($main.Title)'"

# Close stray dialogs, then Вид -> Управление столбцами.
foreach ($d in (Get-Windows | Where-Object { $_.Class -eq "#32770" -and $_.Pid -eq $pidTarget })) {
    [EC]::PostMessage($d.Handle, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
    Start-Sleep -Milliseconds 400
}
Bring-ToFront $main.Handle
Click-At 133 42
Click-At 200 71
Start-Sleep -Seconds 2
Save-Screen "pos-manager"

"windows of pid $pidTarget :"
Get-Windows | Where-Object { $_.Pid -eq $pidTarget -and $_.Title -ne "" } |
    ForEach-Object { "  '$($_.Title)' class=$($_.Class) handle=$($_.Handle)" }

$manager = Get-Windows | Where-Object {
    $_.Pid -eq $pidTarget -and $_.Class -like "WindowsForms10.Window*" -and
    $_.Title -ne "" -and $_.Title -notlike "KeyAssort*" -and $_.Title -notlike "GlassPanel*"
} | Select-Object -First 1
if (-not $manager) { "manager window not found"; exit 1 }
$lines = New-Object System.Collections.ArrayList
$w = [System.Windows.Automation.AutomationElement]::FromHandle($manager.Handle)
$all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
foreach ($e in $all) {
    $c = $e.Current
    $patterns = @()
    foreach ($p in $e.GetSupportedPatterns()) { $patterns += $p.ProgrammaticName.Replace("PatternIdentifiers.Pattern", "") }
    [void]$lines.Add(("{0}|{1}|{2}|{3}|{4}" -f $c.ControlType.ProgrammaticName, $c.ClassName, $c.AutomationId, $c.Name, ($patterns -join ",")))
}
$lines | Set-Content -Path "D:\Temp\ka-ui-test\manager_tree.txt" -Encoding UTF8
$lines | Select-Object -First 40
"written manager_tree.txt ($($lines.Count) lines)"
