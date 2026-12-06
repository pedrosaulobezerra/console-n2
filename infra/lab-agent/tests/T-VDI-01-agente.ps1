<#
  T-VDI-01 (parte do agente): cria uma instancia real a partir da base, confere
  perfil/rede/MAC, liga, desliga, exclui e confirma que a base continua intacta.
  Tambem confere recusas (sem token = 401, nome fora do prefixo = 400).

  Pre-requisito: agente rodando (.\run.ps1) em outra janela do PowerShell.
  Uso:   powershell -ExecutionPolicy Bypass -File .\tests\T-VDI-01-agente.ps1
  Saida: evidencias\T-VDI-01-agente-AAAAMMDD-HHMMSS.txt (sem o token)
  Gasta pouco disco: clone linkado, apagado no final.
#>
param(
    [string]$Agent = 'http://192.168.56.1:8765',
    [string]$Name = 'lab-t01',
    [string]$Perfil = 'pequeno',
    [string]$Config = (Join-Path (Split-Path $PSScriptRoot -Parent) 'lab-agent.config.json'),
    [int]$BootWait = 90
)
$ErrorActionPreference = 'Stop'
$cfg = Get-Content $Config -Raw | ConvertFrom-Json
$token = ([System.IO.File]::ReadAllText($cfg.token_file)).Trim()
$vbox = $cfg.vboxmanage
$root = Split-Path $PSScriptRoot -Parent
$evDir = Join-Path $root 'evidencias'
New-Item -ItemType Directory -Force -Path $evDir | Out-Null
$ev = Join-Path $evDir ("T-VDI-01-agente-{0}.txt" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
$results = New-Object System.Collections.ArrayList

function Log($text) { Write-Host $text; Add-Content -Path $ev -Value $text -Encoding UTF8 }
function Check($id, $desc, [bool]$ok, $detail) {
    $s = 'FALHOU'; if ($ok) { $s = 'OK' }
    [void]$results.Add($ok)
    Log ("[{0}] {1} - {2} {3}" -f $s, $id, $desc, $detail)
}
function Call($Method, $Path, $Body = $null, [hashtable]$Extra = @{}, [switch]$NoAuth) {
    $h = @{}
    if (-not $NoAuth) { $h['Authorization'] = "Bearer $token" }
    foreach ($k in $Extra.Keys) { $h[$k] = $Extra[$k] }
    $p = @{ Uri = "$Agent$Path"; Method = $Method; Headers = $h; UseBasicParsing = $true; TimeoutSec = 400 }
    if ($null -ne $Body) {
        $p['Body'] = [System.Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Compress))
        $p['ContentType'] = 'application/json; charset=utf-8'
    }
    $status = 0; $content = ''
    try { $r = Invoke-WebRequest @p; $status = [int]$r.StatusCode; $content = $r.Content }
    catch {
        $resp = $_.Exception.Response
        if ($null -eq $resp) { throw }
        $status = [int]$resp.StatusCode
        if ($_.ErrorDetails) { $content = $_.ErrorDetails.Message }
        if (-not $content) {
            try { $content = (New-Object System.IO.StreamReader($resp.GetResponseStream())).ReadToEnd() } catch { }
        }
    }
    if ($content -is [byte[]]) { $content = [System.Text.Encoding]::UTF8.GetString($content) }
    $json = $null
    if ($content) { try { $json = $content | ConvertFrom-Json } catch { } }
    return [pscustomobject]@{ Status = $status; Json = $json; Raw = $content }
}
function BaseOk {
    $i = & $vbox showvminfo $cfg.base_vm --machinereadable
    return [bool]($i | Select-String -SimpleMatch ('="' + $cfg.base_snapshot + '"'))
}

Log "T-VDI-01 (agente) - criacao de instancia a partir da imagem-base"
Log ("Data/hora   : {0}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'))
Log ("Host        : {0}  VirtualBox {1}" -f $env:COMPUTERNAME, (& $vbox --version))
Log ("Agente      : {0}  instancia {1} perfil {2}" -f $Agent, $Name, $Perfil)
$free0 = [math]::Round((Get-PSDrive C).Free / 1GB, 1)
Log ("Disco C:    : {0} GB livres antes" -f $free0)
Log ""

$r = Call GET /health -NoAuth
Check 'A1' 'GET /health responde' ($r.Status -eq 200) ("versao=" + $r.Json.versao)
$r = Call GET /instances -NoAuth
Check 'S1' 'sem token e recusado (401)' ($r.Status -eq 401) "status=$($r.Status)"
$r = Call POST /instances @{ nome = $cfg.base_vm; perfil = $Perfil }
Check 'S2' 'nome fora do prefixo lab- e recusado (400)' ($r.Status -eq 400) "status=$($r.Status) erro=$($r.Json.erro)"
$r = Call POST /instances @{ nome = 'lab-x;calc'; perfil = $Perfil }
Check 'S3' 'nome com caractere proibido e recusado (400)' ($r.Status -eq 400) "status=$($r.Status)"

$r = Call GET /host/metrics
Check 'M1' 'metricas reais do host' ($r.Status -eq 200 -and $r.Json.ram.total_mb -gt 0) `
    ("RAM livre {0}/{1} MB, CPU {2}%, C: {3} GB livres, coletado {4}" -f $r.Json.ram.livre_mb, $r.Json.ram.total_mb, $r.Json.cpu.uso_pct, $r.Json.disco.livre_gb, $r.Json.coletado_em_local)
$r = Call GET /images
$img = $r.Json.imagens[0]
Check 'I1' 'imagem-base e snapshot presentes' ($r.Status -eq 200 -and $img.base.snapshot_presente) `
    ("{0} versao: {1}" -f $img.id, (($img.versao.conteudo -replace "`r?`n", ' | ')))

$r = Call GET "/instances/$Name"
if ($r.Status -ne 404) {
    Log "ABORTADO: $Name ja existe (estado $($r.Json.estado)). Apague antes: Invoke-RestMethod -Method Delete ..."
    exit 2
}

$key = [guid]::NewGuid().ToString()
$t = [System.Diagnostics.Stopwatch]::StartNew()
$r = Call POST /instances @{ nome = $Name; perfil = $Perfil } @{ 'Idempotency-Key' = $key }
$t.Stop()
Check 'C1' 'criacao (clone linkado + perfil)' ($r.Status -eq 201 -and $r.Json.provisionada) `
    ("status={0} em {1:N1} s estado={2}" -f $r.Status, $t.Elapsed.TotalSeconds, $r.Json.estado)
$r2 = Call POST /instances @{ nome = $Name; perfil = $Perfil } @{ 'Idempotency-Key' = $key }
Check 'C2' 'repeticao com a mesma Idempotency-Key nao cria outra' ($r2.Status -eq 201 -and $r2.Json.replay) "replay=$($r2.Json.replay)"
$r3 = Call POST /instances @{ nome = $Name; perfil = $Perfil }
Check 'C3' 'repeticao pelo nome devolve a existente' ($r3.Status -eq 200 -and -not $r3.Json.criada_agora) "status=$($r3.Status)"

$g = Call GET "/instances/$Name"
$p = $cfg.profiles.$Perfil
$macOk = $g.Json.mac -match '^([0-9a-f]{2}:){5}[0-9a-f]{2}$'
Check 'C4' 'perfil aplicado' ($g.Json.memoria_mb -eq $p.memory_mb -and $g.Json.cpus -eq $p.cpus) "memoria=$($g.Json.memoria_mb) cpus=$($g.Json.cpus)"
Check 'C5' 'rede so interna lab' ($g.Json.rede.nic1 -eq 'intnet' -and $g.Json.rede.intnet1 -eq $cfg.intnet) "nic1=$($g.Json.rede.nic1) intnet1=$($g.Json.rede.intnet1)"
Check 'C6' 'MAC formatado' $macOk "mac=$($g.Json.mac)"
Log "  VBoxManage (conferencia direta):"
& $vbox showvminfo $Name --machinereadable | Select-String '^(VMState|memory|cpus|nic[1-4]|intnet1|macaddress1)=' |
    ForEach-Object { Log ("    " + $_.Line) }

$r = Call POST "/instances/$Name/start"
Check 'L1' 'ligar (headless)' ($r.Status -eq 200 -and $r.Json.estado -eq 'ligada') "estado=$($r.Json.estado)"
Log "  aguardando $BootWait s para o sistema convidado iniciar..."
Start-Sleep -Seconds $BootWait
$r = Call POST "/instances/$Name/stop"
Check 'L2' 'desligar (ACPI, poweroff se exceder o tempo)' ($r.Status -eq 200 -and $r.Json.estado -eq 'desligada') "acao=$($r.Json.acao)"

$r = Call DELETE "/instances/$Name"
Check 'D1' 'excluir' ($r.Status -eq 200 -and $r.Json.removida) ("passos: " + ($r.Json.passos -join '; '))
$r = Call GET "/instances/$Name"
Check 'D2' 'instancia nao existe mais (404)' ($r.Status -eq 404) "status=$($r.Status)"
$folder = Join-Path $cfg.vm_folder $Name
Check 'D3' 'pasta da instancia removida' (-not (Test-Path $folder)) $folder
Check 'D4' 'imagem-base e snapshot intactos' (BaseOk) "$($cfg.base_vm)@$($cfg.base_snapshot)"

$free1 = [math]::Round((Get-PSDrive C).Free / 1GB, 1)
Log ""
Log ("Disco C:    : {0} GB livres depois" -f $free1)
$fail = @($results | Where-Object { -not $_ }).Count
Log ("RESULTADO   : {0} de {1} verificacoes OK" -f ($results.Count - $fail), $results.Count)
Log ("Evidencia   : $ev")
if ($fail -gt 0) { exit 1 } else { exit 0 }
