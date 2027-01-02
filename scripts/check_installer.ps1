# Installs, updates and removes the built program without questions, and checks that the
# user's data is never touched. For a throwaway Windows machine, such as the one in
# .github/workflows/windows.yml: it stops if PersonalPulse is already installed or has data.
$ErrorActionPreference = "Stop"

$setup = Get-ChildItem "$PSScriptRoot/../dist/installer/*-setup.exe" | Select-Object -First 1
$installed = Join-Path $env:ProgramFiles "PersonalPulse"
$program = Join-Path $installed "PersonalPulse.exe"
$data = Join-Path $env:LOCALAPPDATA "PersonalPulse"
$database = Join-Path $data "personal_tracker.db"

function Assert($condition, $message) {
    if (-not $condition) { throw $message }
    Write-Host "ok  $message"
}

function Invoke-Quietly($path) {
    $options = "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"
    $process = Start-Process $path -ArgumentList $options -Wait -PassThru
    Assert ($process.ExitCode -eq 0) "$(Split-Path $path -Leaf) ended without an error"
}

if (-not $setup) { throw "Build the installer first" }
if ((Test-Path $installed) -or (Test-Path $data)) {
    throw "PersonalPulse is already on this computer, so this check will not run"
}

Invoke-Quietly $setup.FullName
Assert (Test-Path $program) "The program is in Program Files"
Assert (-not (Test-Path $data)) "The installer makes no data folder"

$folder = Join-Path ([IO.Path]::GetTempPath()) "personalpulse-$([guid]::NewGuid())"
$process = Start-Process $program -ArgumentList "--self-test", "`"$folder`"" -Wait -PassThru
Get-Content (Join-Path $folder "self_test.json") | Write-Host
Assert ($process.ExitCode -eq 0) "The installed program passes its self-test"

# A real start, with the data folder that a user would get.
$process = Start-Process $program -PassThru
for ($i = 0; $i -lt 60 -and -not (Test-Path $database); $i++) { Start-Sleep -Seconds 1 }
Assert (Test-Path $database) "The first start makes the database in Local AppData"
Start-Sleep -Seconds 5
Assert (-not $process.HasExited) "The program stays open"
# While it is open, an update must not go ahead.
$update = Start-Process $setup.FullName -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -PassThru
Assert ($update.ExitCode -ne 0) "An update is refused while the program is open"
$null = $process.CloseMainWindow()
if (-not $process.WaitForExit(30000)) { throw "The program did not close" }

$written = Get-ChildItem $installed -Recurse -Include "*.db", "*.log"
Assert (-not $written) "No data is written to Program Files"
$before = (Get-FileHash $database).Hash
Invoke-Quietly $setup.FullName
Assert ((Get-FileHash $database).Hash -eq $before) "An update leaves the data as it was"

Invoke-Quietly (Join-Path $installed "unins000.exe")
for ($i = 0; $i -lt 30 -and (Test-Path $program); $i++) { Start-Sleep -Seconds 1 }
Assert (-not (Test-Path $program)) "Uninstalling removes the program"
Assert ((Get-FileHash $database).Hash -eq $before) "Uninstalling keeps the data"
