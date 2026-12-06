<#
  Instala o lab-agent (agente do laboratorio virtual) para o usuario atual.
  NAO precisa de administrador. Rode como o mesmo usuario dono das VMs (pedro).

  Uso (PowerShell, dentro da pasta C:\lab-agent):
      powershell -ExecutionPolicy Bypass -File .\install.ps1          # instala
      powershell -ExecutionPolicy Bypass -File .\install.ps1 -Dev     # + pytest e roda os testes

  Desfazer: pare o agente e apague C:\lab-agent\.venv e C:\lab-agent\data
            (Remove-Item -Recurse -Force C:\lab-agent\.venv, C:\lab-agent\data)
#>
param([switch]$Dev)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

Step "1/7 Procurando Python 3.11+"
$py = $null
$pyArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) { $py = 'py'; $pyArgs = @('-3') }
elseif (Get-Command python -ErrorAction SilentlyContinue) { $py = 'python' }
else { throw "Python nao encontrado. Instale o Python 3 (python.org) marcando 'Add python.exe to PATH'." }
$ver = & $py @pyArgs -c "import sys; print('%d.%d' % sys.version_info[:2])"
Write-Host "Python $ver"
if ([version]$ver -lt [version]'3.11') { throw "Precisa de Python 3.11 ou mais novo (FastAPI 0.165 exige)." }

Step "2/7 Criando ambiente virtual .venv"
if (-not (Test-Path .\.venv\Scripts\python.exe)) { & $py @pyArgs -m venv .venv }
$vpy = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
& $vpy -m pip install --upgrade pip --quiet
$req = 'requirements.txt'; if ($Dev) { $req = 'requirements-dev.txt' }
& $vpy -m pip install -r $req --quiet
if ($LASTEXITCODE -ne 0) { throw "pip falhou" }

Step "3/7 Validando sintaxe do agent.py"
& $vpy -m py_compile agent.py
if ($LASTEXITCODE -ne 0) { throw "agent.py com erro de sintaxe" }
Write-Host "OK"

Step "4/7 Configuracao"
if (-not (Test-Path .\lab-agent.config.json)) {
    Copy-Item .\lab-agent.config.example.json .\lab-agent.config.json
    Write-Host "Criado lab-agent.config.json a partir do exemplo."
} else { Write-Host "lab-agent.config.json ja existe (mantido)." }
$cfg = Get-Content .\lab-agent.config.json -Raw | ConvertFrom-Json
if ($PSScriptRoot -ne 'C:\lab-agent') {
    Write-Warning "A pasta nao e C:\lab-agent. Ajuste token_file e data_dir em lab-agent.config.json."
}

Step "5/7 Conferindo VirtualBox"
if (-not (Test-Path $cfg.vboxmanage)) { throw "VBoxManage nao encontrado em $($cfg.vboxmanage)" }
& $cfg.vboxmanage --version
$mf = (& $cfg.vboxmanage list systemproperties | Select-String '^Default machine folder:').ToString()
Write-Host "VirtualBox diz: $mf"
Write-Host "Config usa   : vm_folder = $($cfg.vm_folder)   (devem ser iguais)"

Step "6/7 Token (arquivo $($cfg.token_file))"
New-Item -ItemType Directory -Force -Path $cfg.data_dir | Out-Null
if (-not (Test-Path $cfg.token_file)) {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $tok = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    [System.IO.File]::WriteAllText($cfg.token_file, $tok)   # sem BOM, sem quebra de linha
    $tok = $null
    & icacls $cfg.token_file /inheritance:r /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):(R,W)" | Out-Null
    Write-Host "Token gerado (64 hex). So o usuario $env:USERNAME pode ler. Ele NAO e mostrado aqui."
} else { Write-Host "Token ja existe (mantido)." }

Step "7/7 Rede host-only"
$ip = Get-NetIPAddress -IPAddress $cfg.host -ErrorAction SilentlyContinue
if ($ip) { Write-Host "OK: $($cfg.host) existe na interface '$($ip.InterfaceAlias)'" }
else { Write-Warning "Nao achei $($cfg.host) em nenhuma interface. Confira: VBoxManage list hostonlyifs" }

if ($Dev) {
    Step "Testes (pytest, VBoxManage simulado)"
    & $vpy -m pytest -q tests
}
Write-Host "`nInstalacao concluida. Para iniciar: powershell -ExecutionPolicy Bypass -File .\run.ps1" -ForegroundColor Green
