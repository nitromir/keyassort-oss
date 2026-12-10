$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'run-direct|resume-ultrafast|live-real-base|continue-real-base|fast-progress' }
if (-not $procs) { 'no authoring process running'; exit 0 }
$procs | ForEach-Object { "kill $($_.ProcessId) $($_.CommandLine.Substring(0,[Math]::Min(80,$_.CommandLine.Length)))" }
$procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
'stopped'
