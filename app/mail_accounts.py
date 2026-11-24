import os

# Tentar carregar variáveis do ficheiro .env se existir
env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), '.env')
if os.path.exists(env_path):
    with open(env_path) as f:
        for line in f:
            if '=' in line and not line.startswith('#'):
                k, v = line.strip().split('=', 1)
                os.environ[k] = v

MAIL_ACCOUNTS = {
    'pedro@seusite.com': {
        'user': 'pedro',
        'pass_env': 'MAIL_PASS_PEDRO',
        'password': os.environ.get('MAIL_PASS_PEDRO', '')
    },
    'suporte@seusite.com': {
        'user': 'suporte',
        'pass_env': 'MAIL_PASS_SUPORTE',
        'password': os.environ.get('MAIL_PASS_SUPORTE', '')
    },
    'aluno@seusite.com': {
        'user': 'aluno',
        'pass_env': 'MAIL_PASS_ALUNO',
        'password': os.environ.get('MAIL_PASS_ALUNO', '')
    }
}

ROLE_ACCOUNTS = {
    'Admin': ['pedro@seusite.com', 'suporte@seusite.com', 'aluno@seusite.com'],
    'admin': ['pedro@seusite.com', 'suporte@seusite.com', 'aluno@seusite.com'],
    'Operador': ['pedro@seusite.com', 'suporte@seusite.com', 'aluno@seusite.com'],
    'operador': ['pedro@seusite.com', 'suporte@seusite.com', 'aluno@seusite.com'],
    'Leitor': ['aluno@seusite.com'],
    'leitor': ['aluno@seusite.com']
}

def accounts_for_role(role):
    if not role:
        return []
    return ROLE_ACCOUNTS.get(role, ROLE_ACCOUNTS.get(str(role).lower(), []))
