<#
  Inicia o lab-agent em primeiro plano (Ctrl+C para parar).
  Rode como o usuario dono das VMs (pedro), NAO como administrador.
  Log de auditoria: <data_dir>\logs\audit.jsonl
#>
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:LAB_AGENT_CONFIG = Join-Path $PSScriptRoot 'lab-agent.config.json'
$vpy = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $vpy)) { throw "Rode .\install.ps1 primeiro." }
$cfg = Get-Content $env:LAB_AGENT_CONFIG -Raw | ConvertFrom-Json
Write-Host "lab-agent em http://$($cfg.host):$($cfg.port)  clientes: $($cfg.allowed_clients -join ', ')"
& $vpy (Join-Path $PSScriptRoot 'agent.py')
exit $LASTEXITCODE
