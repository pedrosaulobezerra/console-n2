import psutil
import time
import requests
import subprocess

def get_system_metrics():
    cpu_percent = psutil.cpu_percent(interval=1)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage('/srv/portal/arquivos')
    
    uptime_proc = subprocess.run(['uptime', '-p'], capture_output=True, text=True)
    uptime_str = uptime_proc.stdout.strip().replace('up ', '')
    
    start_time = time.time()
    try:
        r = requests.get('http://192.168.100.10/', timeout=3)
        latency_ms = round((time.time() - start_time) * 1000, 2)
        http_code = r.status_code
    except Exception:
        latency_ms = None
        http_code = 500

    return {
        'cpu': cpu_percent,
        'mem_used_gb': round(mem.used / (1024**3), 2),
        'mem_total_gb': round(mem.total / (1024**3), 2),
        'disk_used_gb': round(disk.used / (1024**3), 2),
        'disk_total_gb': round(disk.total / (1024**3), 2),
        'uptime': uptime_str,
        'http_latency_ms': latency_ms,
        'http_code': http_code,
        'timestamp': time.strftime('%H:%M:%S')
    }

def check_services():
    services = [
        {'name': 'Apache • HTTP', 'svc': 'apache2', 'port': 80},
        {'name': 'vsftpd • FTP', 'svc': 'vsftpd', 'port': 21},
        {'name': 'Postfix • SMTP', 'svc': 'postfix', 'port': 25},
        {'name': 'Dovecot • IMAP', 'svc': 'dovecot', 'port': 143},
        {'name': 'OpenSSH • SSH', 'svc': 'ssh', 'port': 22}
    ]
    status_list = []
    for s in services:
        res = subprocess.run(['systemctl', 'is-active', s['svc']], capture_output=True, text=True)
        state = {'active': 'Ativo', 'inactive': 'Inativo', 'failed': 'Falha'}.get(res.stdout.strip(), 'Desconhecido')  # modulo servicos: 4 estados
        status_list.append({
            'name': s['name'],
            'port': s['port'],
            'state': state
        })
    return status_list

def get_system_logs():
    try:
        res = subprocess.run(['journalctl', '-n', '10', '--no-pager'], capture_output=True, text=True)
        logs = res.stdout.strip().split('\n')
        return [line for line in logs if line]
    except Exception as e:
        return [f"Erro ao obter logs: {e}"]
