param(
    [Parameter(Mandatory = $true)][string]$WindowTitle,
    [string]$AutomationId,
    [string]$Text,
    [string]$Item,
    [string]$Button,
    [switch]$ListItems
)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class SC {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint dwData, UIntPtr dwExtraInfo);
}
"@
$script:hwnd = [IntPtr]::Zero
$cb = [SC+EnumWindowsProc]{
    param($h, $l)
    $sb = New-Object System.Text.StringBuilder 512
    [SC]::GetWindowText($h, $sb, 512) | Out-Null
    if ($sb.ToString() -eq $WindowTitle) { $script:hwnd = $h; return $false }
    return $true
}
[SC]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
if ($script:hwnd -eq [IntPtr]::Zero) { "window not found: $WindowTitle"; exit 1 }
[SC]::SetForegroundWindow($script:hwnd) | Out-Null
Start-Sleep -Milliseconds 200
$w = [System.Windows.Automation.AutomationElement]::FromHandle($script:hwnd)

function Find-ById($id) {
    $cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::AutomationIdProperty, $id)
    return $w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
}

function Click-Element($e) {
    $r = $e.Current.BoundingRectangle
    $x = [int]($r.X + $r.Width / 2); $y = [int]($r.Y + $r.Height / 2)
    [SC]::SetCursorPos($x, $y) | Out-Null
    Start-Sleep -Milliseconds 80
    [SC]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
    [SC]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 200
}

if ($Button) {
    $cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, $Button)
    $e = $w.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
    if ($e -eq $null) { "button not found: $Button"; exit 1 }
    try { $e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); "invoked $Button" }
    catch { Click-Element $e; "clicked $Button" }
    exit 0
}

if (-not $AutomationId) { "nothing to do"; exit 1 }
$target = Find-ById $AutomationId
if ($target -eq $null) { "element not found: $AutomationId"; exit 1 }

if ($ListItems) {
    try { $target.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand() } catch {}
    Start-Sleep -Milliseconds 300
    $items = $target.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($i in $items) { "{0}`t{1}" -f $i.Current.ControlType.ProgrammaticName, $i.Current.Name }
    exit 0
}

if ($Item) {
    try { $target.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand() } catch {}
    Start-Sleep -Milliseconds 400
    $cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, $Item)
    $e = $target.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
    if ($e -eq $null) {
        $root = [System.Windows.Automation.AutomationElement]::RootElement
        $e = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
    }
    if ($e -eq $null) { "item not found: $Item"; exit 1 }
    try { $e.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select(); "selected $Item" }
    catch { Click-Element $e; "clicked item $Item" }
    exit 0
}

if ($Text -ne "") {
    try {
        $target.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($Text)
        "set text: $Text"
    }
    catch {
        Click-Element $target
        [System.Windows.Forms.SendKeys]::SendWait("{HOME}+{END}{DEL}")
        Start-Sleep -Milliseconds 100
        [System.Windows.Forms.SendKeys]::SendWait($Text)
        "typed text: $Text"
    }
    exit 0
}
