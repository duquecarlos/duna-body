# One-time setup on Carlos's PC: virtual environment + dependencies.
# The gate (scripts/gate_paralelo.py) refuses to run on anything but Python 3.12 -- the server's
# own version (deploy/host/README.md) -- so .venv is built on 3.12 here too, never the PC's own
# default python (BODY-GATE-PYTHON-SERVIDOR-1).
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path .venv)) {
    $builder = $null
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3.12 --version *> $null
        if ($LASTEXITCODE -eq 0) { $builder = "py" }
    }
    if (-not $builder -and (Get-Command uv -ErrorAction SilentlyContinue)) {
        & uv python find 3.12 *> $null
        if ($LASTEXITCODE -eq 0) { $builder = "uv" }
    }
    if (-not $builder) {
        Write-Host "No Python 3.12 found (tried 'py -3.12' and uv's). Install one -- the gate needs it -- then re-run this script."
        exit 1
    }
    if ($builder -eq "py") {
        & py -3.12 -m venv .venv
    } else {
        & uv venv --python 3.12 .venv
    }
}
.\.venv\Scripts\python -m pip install -q -r requirements.txt
Write-Host "Ready. Next: .\.venv\Scripts\python -m body.login"
