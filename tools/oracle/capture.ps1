param([int]$ProcessId)
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Win32 {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
}
"@
$root = [System.Windows.Automation.AutomationElement]::RootElement
$children = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
$target = $null
foreach ($w in $children) {
    if ($w.Current.ProcessId -eq $ProcessId) { $target = $w }
}
if ($target -eq $null) { "no window"; exit 1 }
$h = [IntPtr]$target.Current.NativeWindowHandle
[Win32]::SetForegroundWindow($h) | Out-Null
Start-Sleep -Milliseconds 500
$r = $target.Current.BoundingRectangle
$bmp = New-Object System.Drawing.Bitmap([int]$r.Width, [int]$r.Height)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen([int]$r.X, [int]$r.Y, 0, 0, $bmp.Size)
$bmp.Save("D:\Temp\ka-ui-test\pid-$ProcessId.png", [System.Drawing.Imaging.ImageFormat]::Png)
"pid=$ProcessId name='$($target.Current.Name)' rect=$($r.X),$($r.Y),$($r.Width),$($r.Height)"
