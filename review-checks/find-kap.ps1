$ErrorActionPreference = 'SilentlyContinue'
$roots = @('D:\', 'C:\Users\Admin\Documents', 'C:\Users\Admin\Downloads', 'C:\Users\Admin\Desktop', 'C:\Users\Admin\AppData\Local', 'C:\Users\Admin\AppData\Roaming', 'C:\Users\Admin\YandexDisk', 'C:\Users\Admin\OneDrive')
$found = New-Object System.Collections.ArrayList
foreach ($root in $roots) {
  if (-not (Test-Path -LiteralPath $root)) { continue }
  Get-ChildItem -LiteralPath $root -Recurse -Filter *.kap -File -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notlike '*cb7f0627-27b1-4fe1-aa5f-176bb65a9f82*' } |
    ForEach-Object { [void]$found.Add($_) }
}
$found | Sort-Object Length -Descending | Select-Object -First 30 FullName, Length, LastWriteTime | Format-Table -AutoSize | Out-String -Width 300
