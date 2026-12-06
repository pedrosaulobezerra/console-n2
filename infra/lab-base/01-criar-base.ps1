$ErrorActionPreference = 'Stop'
$vb   = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
$nome = "BASE-LINUX-v1"
$isoItem = Get-ChildItem "C:\lab-vdi\iso\*.iso" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $isoItem) { throw "Nenhuma ISO em C:\lab-vdi\iso (baixe a ISO do Ubuntu Server 24.04)." }
$iso = $isoItem.FullName
if (& $vb list vms | Select-String "`"$nome`"") { throw "A VM $nome ja existe." }
"ISO: $iso"

$det = (& $vb unattended detect --iso="$iso" --machine-readable) -join "`n"
if ($det -notmatch 'IsInstallSupported="?(true|on)') { throw "Instalacao desatendida nao suportada para esta ISO:`n$det" }
$os = [regex]::Match($det, 'OSTypeId="([^"]+)"').Groups[1].Value
"Tipo detectado: $os"

$sec   = Read-Host "Senha do usuario labadmin da imagem-base" -AsSecureString
$senha = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))

& $vb createvm --name $nome --ostype $os --register
& $vb modifyvm $nome --memory 2048 --cpus 2 --ioapic on --graphicscontroller vmsvga --vram 16 --nic1 nat --natpf1 "ssh,tcp,127.0.0.1,2222,,22"

$cfg = [regex]::Match(((& $vb showvminfo $nome --machinereadable) -join "`n"), 'CfgFile="([^"]+)"').Groups[1].Value
$dir = Split-Path ($cfg -replace '\\\\','\')
$vdi = Join-Path $dir "$nome.vdi"
& $vb createmedium disk --filename $vdi --size 20480 --format VDI
& $vb storagectl $nome --name SATA --add sata --controller IntelAhci
& $vb storageattach $nome --storagectl SATA --port 0 --device 0 --type hdd --medium $vdi

& $vb unattended install $nome --iso="$iso" --user=labadmin --password="$senha" --full-user-name="Lab Admin" --hostname=base-linux.empresa.test --time-zone=America/Fortaleza --locale=pt_BR --start-vm=headless
"Instalacao iniciada. Acompanhe com: & '$vb' showvminfo $nome --machinereadable | Select-String '^VMState='"

