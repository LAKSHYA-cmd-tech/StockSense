# Start StockSense locally: the worker (background) + the API/dashboard on http://127.0.0.1:8000
# Usage:  .\run.ps1                         (uses .venv in this folder)
#         .\run.ps1 -Python C:\path\to\python.exe
param([string]$Python = "$PSScriptRoot\.venv\Scripts\python.exe")
Set-Location $PSScriptRoot
$env:TF_CPP_MIN_LOG_LEVEL = "3"
$env:TRANSFORMERS_VERBOSITY = "error"

# First run: create .env with a random admin key
if (-not (Test-Path ".env")) {
    $token = & $Python -c "import secrets; print(secrets.token_urlsafe(32))"
    (Get-Content ".env.example") -replace '^ADMIN_TOKEN=$', "ADMIN_TOKEN=$token" -replace '^LOG_FORMAT=json$', 'LOG_FORMAT=text' |
        Set-Content ".env" -Encoding ascii
    Write-Host "Created .env with a new ADMIN_TOKEN (open .env to copy it into the dashboard's Admin panel)."
}
if (-not (Test-Path "web\dist\index.html")) {
    Write-Host "Building dashboard..."
    Push-Location web; npm install; npm run build; Pop-Location
}

New-Item -ItemType Directory -Force outputs | Out-Null
$worker = Start-Process -FilePath $Python -ArgumentList "-m", "stockai.worker" -WorkingDirectory $PSScriptRoot `
    -RedirectStandardOutput "outputs\worker.log" -RedirectStandardError "outputs\worker.err" -WindowStyle Hidden -PassThru
Write-Host "Worker started (pid $($worker.Id)); log: outputs\worker.log"
Write-Host "Dashboard: http://127.0.0.1:8000   (Ctrl+C stops both)"
try {
    & $Python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
} finally {
    Stop-Process -Id $worker.Id -Force -ErrorAction SilentlyContinue
}
