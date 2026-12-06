<#
  Regra do Firewall do Windows para o Debian (192.168.56.10) chegar ao agente.
  PRECISA de PowerShell como Administrador. So e necessario quando o Debian
  for chamar o agente; testes locais no proprio Windows nao precisam.

  Criar : powershell -ExecutionPolicy Bypass -File .\firewall.ps1
  Remover (desfazer): powershell -ExecutionPolicy Bypass -File .\firewall.ps1 -Remove
#>
param([switch]$Remove, [string]$Client = '192.168.56.10', [int]$Port = 8765, [string]$Local = '192.168.56.1')
$ErrorActionPreference = 'Stop'
$name = 'lab-agent-8765'
Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
if ($Remove) { Write-Host "Regra $name removida."; exit 0 }
New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP `
    -LocalPort $Port -LocalAddress $Local -RemoteAddress $Client -Profile Any | Out-Null
Get-NetFirewallRule -DisplayName $name | Get-NetFirewallAddressFilter | Format-List LocalAddress, RemoteAddress
Write-Host "Regra $name criada: TCP $Local`:$Port aceita so $Client."
$block = Get-NetFirewallRule -Direction Inbound -Action Block -Enabled True -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -like '*python*' }
if ($block) { Write-Warning "Ha regras de BLOQUEIO para python (vencem a liberacao): $($block.DisplayName -join '; ')" }
