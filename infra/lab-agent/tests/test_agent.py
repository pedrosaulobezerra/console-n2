"""Testes da lógica do agente com um VBoxManage simulado (não precisa de VirtualBox).

Rodar:  python -m pytest -q tests
"""
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent  # noqa: E402

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class FakeVBox:
    """Simula o VBoxManage em memória. Recebe a lista de argumentos como o real."""

    def __init__(self, vm_folder: Path):
        self.vm_folder = vm_folder
        self.calls: list[list[str]] = []
        self.acpi_works = True
        self.fail_on: dict[str, int] = {}  # subcomando -> quantas vezes falhar
        self.vms = {"BASE-LINUX-v1": self._vm(state="poweroff", snaps=["antes-de-limpar", "base-v1", "base-v4"]),
                    "Debian": self._vm(state="running")}
        self.mac_seq = 0x0A0B0C0D0E00

    def _vm(self, state="poweroff", snaps=None):
        self.mac_seq = getattr(self, "mac_seq", 0x0A0B0C0D0E00) + 1
        return {"state": state, "memory": 4096, "cpus": 2, "nic1": "nat", "intnet1": "",
                "mac": f"{self.mac_seq:012X}", "extra": {}, "snaps": snaps or []}

    def __call__(self, args, timeout):
        assert isinstance(args, list) and all(isinstance(a, str) for a in args)
        self.calls.append(args)
        cmd = args[0]
        if self.fail_on.get(cmd):
            self.fail_on[cmd] -= 1
            return agent.RunResult(1, "", f"VBoxManage: error: simulated {cmd} failure")
        R = agent.RunResult
        if cmd == "list" and args[1] == "vms":
            return R(0, "".join(f'"{n}" {{0000-1111}}\n' for n in self.vms), "")
        if cmd == "list" and args[1] == "runningvms":
            return R(0, "".join(f'"{n}" {{0000-1111}}\n' for n, v in self.vms.items() if v["state"] == "running"), "")
        if cmd == "list" and args[1] == "systemproperties":
            return R(0, f"Default machine folder:          {self.vm_folder}\n", "")
        name = args[1]
        vm = self.vms.get(name)
        if cmd == "clonevm":
            src, snap, newname = args[1], args[args.index("--snapshot") + 1], args[args.index("--name") + 1]
            assert args[args.index("--options") + 1] == "link" and "--register" in args
            if snap not in self.vms[src]["snaps"]:
                return R(1, "", "snapshot not found")
            (self.vm_folder / newname).mkdir()
            self.vms[newname] = self._vm()
            return R(0, "Machine has been successfully cloned", "")
        if vm is None:
            return R(1, "", f"Could not find a registered machine named '{name}'")
        if cmd == "showvminfo":
            lines = [f'VMState="{vm["state"]}"', f'memory={vm["memory"]}', f'cpus={vm["cpus"]}',
                     f'nic1="{vm["nic1"]}"', f'intnet1="{vm["intnet1"]}"', f'macaddress1="{vm["mac"]}"',
                     'VMStateChangeTime="2026-12-04T10:00:00.000000000"']
            for i, s in enumerate(vm["snaps"]):
                lines.append(f'SnapshotName{"" if i == 0 else "-" + str(i)}="{s}"')
            return R(0, "\n".join(lines) + "\n", "")
        if cmd == "getextradata":
            v = vm["extra"].get(args[2])
            return R(0, f"Value: {v}\n" if v is not None else "No value set!\n", "")
        if cmd == "setextradata":
            vm["extra"][args[2]] = args[3]
            return R(0, "", "")
        if cmd == "modifyvm":
            assert vm["state"] == "poweroff"
            vm["memory"] = int(args[args.index("--memory") + 1])
            vm["cpus"] = int(args[args.index("--cpus") + 1])
            vm["nic1"] = args[args.index("--nic1") + 1]
            vm["intnet1"] = args[args.index("--intnet1") + 1]
            return R(0, "", "")
        if cmd == "startvm":
            assert args[2:] == ["--type", "headless"]
            vm["state"] = "running"
            return R(0, "VM has been successfully started.", "")
        if cmd == "controlvm":
            if args[2] == "acpipowerbutton":
                if self.acpi_works:
                    vm["state"] = "poweroff"
            elif args[2] == "poweroff":
                vm["state"] = "poweroff"
            elif args[2] == "resume":
                vm["state"] = "running"
            return R(0, "", "")
        if cmd == "discardstate":
            vm["state"] = "poweroff"
            return R(0, "", "")
        if cmd == "unregistervm":
            assert args[2] == "--delete" and vm["state"] != "running"
            del self.vms[name]
            d = self.vm_folder / name
            if d.exists():
                d.rmdir()
            return R(0, "", "")
        return R(1, "", f"unexpected {args}")


@pytest.fixture
def env(tmp_path, monkeypatch):
    vmdir = tmp_path / "VirtualBox VMs"
    vmdir.mkdir()
    ver = tmp_path / "BASE-LINUX-v4.versao.txt"
    ver.write_text("imagem=BASE-LINUX\nversao=v4\nsha256=abc\n", encoding="utf-8")
    cfg = agent.Config(host="192.168.56.1", allowed_clients=["testclient"], data_dir=str(tmp_path / "data"),
                       vm_folder=str(vmdir), base_version_file=str(ver), disk_path=str(tmp_path),
                       min_free_disk_gb=0, ram_reserve_mb=0, stop_timeout_s=0.01)
    fake = FakeVBox(vmdir)
    import psutil

    class VM:
        available = 8 * 2**30
        total = 16 * 2**30
        percent = 50.0
    monkeypatch.setattr(psutil, "virtual_memory", lambda: VM)
    app = agent.create_app(cfg, TOKEN, runner=fake, sleep=lambda s: None)
    return TestClient(app), fake, cfg, vmdir


def create(c, nome="lab-t01", perfil="pequeno", key=None):
    h = dict(AUTH)
    if key:
        h["Idempotency-Key"] = key
    return c.post("/instances", json={"nome": nome, "perfil": perfil}, headers=h)


# ------------------------------------------------------------------ segurança
def test_sem_token_401(env):
    c, *_ = env
    r = c.get("/instances")
    assert r.status_code == 401 and r.headers["WWW-Authenticate"] == "Bearer"


def test_token_errado_401(env):
    c, *_ = env
    assert c.get("/instances", headers={"Authorization": "Bearer " + "x" * 40}).status_code == 401


def test_health_sem_token(env):
    c, *_ = env
    assert c.get("/health").json()["status"] == "ok"


def test_cliente_nao_permitido(tmp_path):
    cfg = agent.Config(allowed_clients=["192.168.56.10"], data_dir=str(tmp_path), vm_folder=str(tmp_path))
    c = TestClient(agent.create_app(cfg, TOKEN, runner=FakeVBox(tmp_path)))
    assert c.get("/health").status_code == 403


@pytest.mark.parametrize("nome", ["BASE-LINUX-v1", "Debian", "lab-", "lab-A", "lab-a b", "lab-a;rm",
                                  "lab-" + "a" * 31, "lab-x/..", "x-lab-a", "lab-a\n"])
def test_nome_invalido(env, nome):
    c, fake, *_ = env
    r = create(c, nome=nome)
    assert r.status_code == 400 and r.json()["erro"] == "nome_invalido"
    assert not any(a[0] == "clonevm" for a in fake.calls)


@pytest.mark.parametrize("path", ["/instances/Debian", "/instances/BASE-LINUX-v1/start",
                                  "/instances/Debian/stop"])
def test_nao_toca_vm_fora_do_prefixo(env, path):
    c, fake, *_ = env
    r = c.post(path, headers=AUTH) if path.endswith(("start", "stop")) else c.delete(path, headers=AUTH)
    assert r.status_code == 400
    assert fake.vms["Debian"]["state"] == "running"


def test_perfil_invalido_e_campos_extras(env):
    c, *_ = env
    assert create(c, perfil="grande").status_code == 400
    r = c.post("/instances", json={"nome": "lab-a", "perfil": "pequeno", "cmd": "x"}, headers=AUTH)
    assert r.status_code == 400


def test_corpo_grande(env):
    c, *_ = env
    r = c.post("/instances", content=b"{" + b" " * 5000 + b"}", headers={**AUTH, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_config_recusa_0000():
    with pytest.raises(ValueError):
        agent.Config(host="0.0.0.0").validate()
    with pytest.raises(ValueError):
        agent.Config(base_vm="lab-base").validate()


def test_token_curto(monkeypatch, tmp_path):
    monkeypatch.setenv("LAB_AGENT_TOKEN", "curto")
    with pytest.raises(ValueError):
        agent.load_token(agent.Config())


def test_runner_real_sem_shell(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen.update(kw, argv=argv)

        class P:
            returncode, stdout, stderr = 0, "", ""
        return P
    monkeypatch.setattr(agent.subprocess, "run", fake_run)
    agent.make_subprocess_runner("VBoxManage.exe")(["list", "vms"], 5)
    assert seen["shell"] is False and seen["argv"] == ["VBoxManage.exe", "list", "vms"]


# ------------------------------------------------------------------ fluxo
def test_ciclo_completo(env):
    c, fake, cfg, vmdir = env
    r = create(c, key="chave-0001")
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["estado"] == "desligada" and j["provisionada"] and j["perfil"] == "pequeno"
    assert j["memoria_mb"] == 2048 and j["cpus"] == 1
    assert j["rede"] == {"nic1": "intnet", "intnet1": "lab"}
    assert len(j["mac"]) == 17 and j["mac"].count(":") == 5 and j["mac"] == j["mac"].lower()
    clone = next(a for a in fake.calls if a[0] == "clonevm")
    assert clone[:8] == ["clonevm", "BASE-LINUX-v1", "--snapshot", "base-v4", "--options", "link", "--name", "lab-t01"]

    assert c.post("/instances/lab-t01/start", headers=AUTH).json()["estado"] == "ligada"
    assert c.post("/instances/lab-t01/start", headers=AUTH).json()["acao"].startswith("nenhuma")
    r = c.post("/instances/lab-t01/stop", headers=AUTH).json()
    assert r["estado"] == "desligada" and r["acao"] == "acpi"
    assert c.get("/instances", headers=AUTH).json()["instancias"][0]["nome"] == "lab-t01"
    r = c.delete("/instances/lab-t01", headers=AUTH).json()
    assert r["removida"] and "unregistervm --delete" in r["passos"]
    assert c.get("/instances/lab-t01", headers=AUTH).status_code == 404
    assert c.delete("/instances/lab-t01", headers=AUTH).json()["removida"] is False
    assert "BASE-LINUX-v1" in fake.vms  # a base nunca é apagada


def test_idempotencia_por_chave_e_nome(env):
    c, fake, *_ = env
    a = create(c, key="chave-0002")
    b = create(c, key="chave-0002")
    assert a.status_code == b.status_code == 201 and b.json()["replay"] is True
    assert sum(1 for x in fake.calls if x[0] == "clonevm") == 1
    assert create(c, key="chave-0002", perfil="medio").status_code == 409  # mesma chave, outro corpo
    r = create(c)  # sem chave, mesmo nome e perfil
    assert r.status_code == 200 and r.json()["criada_agora"] is False
    assert create(c, perfil="medio").status_code == 409  # mesmo nome, outro perfil
    assert create(c, key="x").status_code == 400  # chave curta


def test_stop_cai_para_poweroff(env):
    c, fake, *_ = env
    create(c)
    c.post("/instances/lab-t01/start", headers=AUTH)
    fake.acpi_works = False
    r = c.post("/instances/lab-t01/stop", headers=AUTH).json()
    assert r["acao"] == "acpi + poweroff (timeout)" and r["estado"] == "desligada"


def test_delete_desliga_antes(env):
    c, fake, *_ = env
    create(c)
    c.post("/instances/lab-t01/start", headers=AUTH)
    r = c.delete("/instances/lab-t01", headers=AUTH).json()
    assert r["passos"][0] == "poweroff" and "lab-t01" not in fake.vms


def test_recuperacao_clone_incompleto(env):
    """modifyvm falhou depois do clone: GET mostra 'incompleta'; POST retoma; ou DELETE limpa."""
    c, fake, *_ = env
    fake.fail_on["modifyvm"] = 1
    r = create(c)
    assert r.status_code == 502
    g = c.get("/instances/lab-t01", headers=AUTH).json()
    assert g["estado"] == "incompleta" and g["provisionada"] is False
    assert c.post("/instances/lab-t01/start", headers=AUTH).status_code == 409
    r = create(c)
    assert r.status_code == 201 and r.json()["retomada"] is True and r.json()["provisionada"]


def test_recuperacao_delete_incompleta(env):
    c, fake, *_ = env
    fake.fail_on["modifyvm"] = 1
    create(c)
    r = c.delete("/instances/lab-t01", headers=AUTH)
    assert r.status_code == 200 and "lab-t01" not in fake.vms


def test_pasta_orfa(env):
    c, fake, cfg, vmdir = env
    (vmdir / "lab-orfa").mkdir()
    (vmdir / "lab-orfa" / "lab-orfa.vbox").write_text("x")
    assert c.get("/instances/lab-orfa", headers=AUTH).json()["estado"] == "orfa"
    assert any(i["estado"] == "orfa" for i in c.get("/instances", headers=AUTH).json()["instancias"])
    assert create(c, nome="lab-orfa").status_code == 409
    r = c.delete("/instances/lab-orfa", headers=AUTH).json()
    assert r["removida"] and not (vmdir / "lab-orfa").exists()


def test_limite_de_instancias(env):
    c, *_ = env
    assert create(c, nome="lab-a").status_code == 201
    assert create(c, nome="lab-b").status_code == 201
    r = create(c, nome="lab-c")
    assert r.status_code == 507 and r.json()["erro"] == "limite_instancias"


def test_ram_insuficiente_ao_ligar(env, monkeypatch):
    c, *_ = env
    create(c, perfil="medio")
    import psutil

    class Low:
        available = 1024 * 2**20
    monkeypatch.setattr(psutil, "virtual_memory", lambda: Low)
    r = c.post("/instances/lab-t01/start", headers=AUTH)
    assert r.status_code == 507 and r.json()["erro"] == "ram_insuficiente"


def test_unregister_falha_e_tenta_de_novo(env):
    c, fake, *_ = env
    create(c)
    fake.fail_on["unregistervm"] = 2
    assert c.delete("/instances/lab-t01", headers=AUTH).status_code == 200


def test_images_e_metrics(env):
    c, *_ = env
    j = c.get("/images", headers=AUTH).json()
    img = j["imagens"][0]
    assert img["base"]["snapshot_presente"] and img["versao"]["campos"]["versao"] == "v4"
    assert set(j["perfis"]) == {"pequeno", "medio"}
    m = c.get("/host/metrics", headers=AUTH).json()
    assert m["ram"]["livre_mb"] == 8192 and "coletado_em" in m and m["origem"]["host"]


def test_auditoria_sem_token(env, tmp_path):
    c, fake, cfg, _ = env
    agent.setup_logging(cfg.data_dir)
    create(c)
    c.get("/instances", headers={"Authorization": "Bearer errado"})
    log = (Path(cfg.data_dir) / "logs" / "audit.jsonl").read_text(encoding="utf-8")
    recs = [json.loads(l) for l in log.splitlines()]
    assert any(r["evento"] == "vboxmanage" and r["args"][0] == "clonevm" for r in recs)
    assert any(r["evento"] == "recusa" and r["status"] == 401 for r in recs)
    assert TOKEN not in log


def test_format_mac():
    assert agent.format_mac("080027ABCDEF") == "08:00:27:ab:cd:ef"
    assert agent.format_mac("xyz") is None
