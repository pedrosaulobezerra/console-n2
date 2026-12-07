#!/bin/bash
# T-DEP - implantacao a partir de clone limpo, em pasta isolada, sem tocar no console em producao.
# Uso (Debian, usuario pedro, sem sudo):
#   bash tests/T-DEP-clone-limpo.sh [ORIGEM] [REF]
#   ORIGEM: URL do GitHub ou caminho local (padrao: este repositorio)  REF: tag/commit (padrao: HEAD)
# Valida: clone sem segredos, venv novo, pip install -r requirements.txt, compilacao, pytest,
# subida com banco novo em 127.0.0.1:5055, login com token CSRF, /api/sessao e /api/metrics.
# Nao valida (manual, docs/10-implantacao.md 10.3): pacotes do sistema, BIND/Kea, gateway, executores, sudoers, agente.
set -uo pipefail
AQUI="$(cd "$(dirname "$0")/.." && pwd)"
ORIGEM="${1:-$AQUI}"
REF="${2:-HEAD}"
TS="$(date +%Y%m%d-%H%M%S)"
DIR="/tmp/t-dep-$TS"
PORTA=5055
EVID="$AQUI/evidencias/T-DEP-$TS.txt"
OK=0; TOTAL=0; PID=""
mkdir -p "$AQUI/evidencias"
exec > >(tee "$EVID") 2>&1
check() { TOTAL=$((TOTAL+1)); if [ "$2" = "0" ]; then OK=$((OK+1)); echo "[OK]    $1 - $3"; else echo "[FALHA] $1 - $3"; fi; }
fim() { [ -n "$PID" ] && kill "$PID" 2>/dev/null; wait "$PID" 2>/dev/null; rm -rf "$DIR"; }
trap fim EXIT

echo "# T-DEP - implantacao a partir de clone limpo"
echo "Data      : $(date -Is)   Host: $(hostname)   Usuario: $(id -un)"
echo "Origem    : $( [ -d "$ORIGEM" ] && echo "repositorio local $ORIGEM" || echo "$ORIGEM" )   Ref: $REF"
echo "Pasta     : $DIR (apagada no fim)"
echo

git clone --quiet "$ORIGEM" "$DIR" 2>&1 && git -C "$DIR" checkout --quiet "$REF" 2>&1
check D1 $? "clone e checkout de $REF"
COMMIT="$(git -C "$DIR" rev-parse --short HEAD 2>/dev/null)"; TAGS="$(git -C "$DIR" tag --points-at HEAD 2>/dev/null | tr '\n' ' ')"
echo "          commit $COMMIT ${TAGS:+(tags: $TAGS)}"

SUSP="$(git -C "$DIR" ls-files | grep -iE '(^|/)\.env$|\.pem$|\.key$|id_rsa|id_ed25519|\.db$|\.sqlite$|token\.txt' || true)"
[ -z "$SUSP" ]; check D2 $? "nenhum .env, banco, chave ou token no clone ${SUSP:+-> $SUSP}"
for f in README.md requirements.txt .env.example docs/01-visao-requisitos.md docs/10-implantacao.md; do [ -f "$DIR/$f" ] || SUSP="$SUSP $f"; done
[ -z "$SUSP" ]; check D3 $? "README, requirements.txt, .env.example e docs presentes ${SUSP:+(faltam:$SUSP)}"

python3 -m venv "$DIR/venv" && "$DIR/venv/bin/pip" install --quiet --disable-pip-version-check -r "$DIR/requirements.txt" > "$DIR/pip.log" 2>&1
R=$?; check D4 $R "venv novo e pip install -r requirements.txt ($("$DIR/venv/bin/pip" freeze 2>/dev/null | wc -l) pacotes)"
[ $R -ne 0 ] && tail -5 "$DIR/pip.log"
echo "          $("$DIR/venv/bin/python" -V 2>&1); $("$DIR/venv/bin/pip" freeze 2>/dev/null | grep -E '^(Flask|SQLAlchemy|Werkzeug)==' | tr '\n' ' ')"

(cd "$DIR" && ./venv/bin/python -m compileall -q main.py app > /dev/null)
check D5 $? "todos os modulos compilam"

(cd "$DIR" && timeout 300 ./venv/bin/python -m pytest -q tests/ > "$DIR/pytest.log" 2>&1)
R=$?; check D6 $R "pytest: $(tail -1 "$DIR/pytest.log")"

mkdir -p "$DIR/run"
rnd() { python3 -c "import secrets;print(secrets.token_urlsafe(18)+'a1')"; }
export SECRET_KEY="$(rnd)" DATABASE_URL="sqlite:///$DIR/run/console.db"
export SEED_ADMIN_PASS="$(rnd)" SEED_OPERADOR_PASS="$(rnd)" SEED_LEITOR_PASS="$(rnd)"
export FTP_HOST=127.0.0.1 FTP_USER=ninguem FTP_PASS=x FTP_REMOTE_DIR=arquivos HTTP_BASE=http://127.0.0.1/arquivos
export LAB_WORKER=0 GW_INVENTARIO_LOOP=0 LAB_LOCK_DIR="$DIR/run" GW_LOCK_DIR="$DIR/run" GW_STAGING_DIR="$DIR/run" LAB_KEY_DIR="$DIR/run"
export LAB_AGENT_URL=http://127.0.0.1:9 LAB_AGENT_TOKEN=nao-usado CONSOLE_BIND=127.0.0.1
(cd "$DIR" && exec ./venv/bin/python -c "import main; main.init_db(); main.app.run(host='127.0.0.1', port=$PORTA, debug=False)" > "$DIR/run/app.log" 2>&1) &
PID=$!
for i in $(seq 1 30); do curl -s -o /dev/null "http://127.0.0.1:$PORTA/login" && break; sleep 1; done

"$DIR/venv/bin/python" - "$PORTA" "$DIR/run/console.db" "$DIR/run/py.res" <<'P'
import re, sqlite3, sys, os, requests
porta, banco, res = sys.argv[1], sys.argv[2], sys.argv[3]
base = f"http://127.0.0.1:{porta}"
s = requests.Session(); s.headers["Origin"] = base
cont = [0, 0]
def check(cod, ok, txt):
    cont[0] += bool(ok); cont[1] += 1
    print(f"{'[OK]   ' if ok else '[FALHA]'} {cod} - {txt}", flush=True)
    open(res, "w").write(f"{cont[0]} {cont[1]}\n")
r = s.get(base + "/login", timeout=10)
tok = re.search(r'name="csrf_token" value="([^"]+)"', r.text)
check("S1", r.status_code == 200 and tok is not None, f"GET /login -> {r.status_code}, formulario com token CSRF")
r = s.post(base + "/login", data={"username": "admin", "password": os.environ["SEED_ADMIN_PASS"],
           "csrf_token": tok.group(1) if tok else ""}, allow_redirects=False, timeout=10)
check("S2", r.status_code in (302, 303), f"login do Admin semeado -> {r.status_code}")
def js(r):
    try:
        return r.json()
    except ValueError:
        return {}
r = s.get(base + "/api/sessao", timeout=10)
check("S3", r.status_code == 200 and js(r).get("perfil") == "Admin", f"/api/sessao -> {r.status_code} perfil={js(r).get('perfil', '-')}")
r = s.get(base + "/api/metrics", headers={"X-Ociosidade": "1"}, timeout=20)
check("S4", r.status_code == 200 and "metrics" in js(r), f"/api/metrics -> {r.status_code}")
r2 = requests.get(base + "/api/metrics", timeout=10)
check("S5", r2.status_code == 401, f"/api/metrics sem sessao -> {r2.status_code}")
for rota in ("/api/lab/capacity", "/api/gw/plans"):  # cria as tabelas e gatilhos de lab e gateway na 1a chamada
    s.get(base + rota, headers={"X-Ociosidade": "1"}, timeout=20)
c = sqlite3.connect(f"file:{banco}?mode=ro", uri=True)
t = {n for (n,) in c.execute("select name from sqlite_master where type='table'")}
g = {n for (n,) in c.execute("select name from sqlite_master where type='trigger'")}
need = {"user", "audit_event", "task", "config_version", "dns_record", "dhcp_reservation", "lab_instance", "gw_version", "sessao_revogada"}
check("S6", need <= t and len(g) >= 6, f"banco novo: {len(t)} tabelas, {len(g)} gatilhos de imutabilidade {sorted(need - t) or ''}")
P
{ read -r PO PT < "$DIR/run/py.res"; } 2>/dev/null || { PO=0; PT=6; echo "[FALHA] S - verificacoes da aplicacao nao rodaram"; }
OK=$((OK+PO)); TOTAL=$((TOTAL+PT))
if grep -qiE "traceback" "$DIR/run/app.log"; then echo "--- log do console (ultimas linhas)"; tail -15 "$DIR/run/app.log"; fi

echo
echo "RESULTADO : $OK de $TOTAL verificacoes OK"
echo "Validado  : clone sem segredos, dependencias fixadas, compilacao, testes, subida do zero com migracoes automaticas, login e APIs."
echo "Manual    : pacotes do sistema, BIND/Kea, gateway e CA, executores e sudoers (root), agente do Windows e VMs (docs/10-implantacao.md 10.3, docs/04-infraestrutura.md 4.8)."
echo "Evidencia : $EVID"
