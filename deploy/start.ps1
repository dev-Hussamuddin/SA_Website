$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $project
$env:DJANGO_SETTINGS_MODULE = 'config.production'
& .\.venv\Scripts\python.exe -m waitress --listen=127.0.0.1:8080 --trusted-proxy=127.0.0.1 '--trusted-proxy-headers=x-forwarded-for x-forwarded-proto' --max-request-body-size=34603008 config.wsgi:application
exit $LASTEXITCODE
