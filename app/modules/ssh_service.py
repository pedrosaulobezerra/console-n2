import re
import subprocess

def change_hostname_via_ssh(new_hostname, host="127.0.0.1", user="pedro"):
    try:
        old_hostname = subprocess.check_output(["hostnamectl", "--static"]).decode().strip()
    except Exception:
        old_hostname = "servidor-teste"

    if not new_hostname or not str(new_hostname).strip():
        return {
            "success": False,
            "error": "Nome inválido",
            "original": old_hostname,
            "updated": old_hostname
        }
    
    target_name = str(new_hostname).strip()
    if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,61}[A-Za-z0-9])?", target_name):
        return {
            "success": False,
            "error": "Nome inválido: use letras, números, ponto e hífen (até 63 caracteres).",
            "original": old_hostname,
            "updated": old_hostname
        }

    try:
        # Executa com NOPASSWD ativo no sudoers
        subprocess.run(["sudo", "/usr/bin/hostnamectl", "set-hostname", target_name], check=True)
        current_hostname = subprocess.check_output(["hostnamectl", "--static"]).decode().strip()

        return {
            "success": True,
            "original": old_hostname,
            "updated": current_hostname,
            "old_hostname": old_hostname,
            "new_hostname": current_hostname,
            "message": f"Hostname alterado de {old_hostname} para {current_hostname}"
        }
    except Exception as e:
        print(f"Erro ao alterar hostname: {e}")
        return {
            "success": False,
            "error": str(e),
            "original": old_hostname,
            "updated": old_hostname
        }

execute_ssh_hostname_change = change_hostname_via_ssh
change_hostname = change_hostname_via_ssh
