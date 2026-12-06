"""Thread que avanca os estados do laboratorio e reconcilia banco x host.

O estado fica todo no banco: se o servico reiniciar, o worker retoma cada
instancia da etapa em que parou (recuperacao de provisionamento incompleto).
So um worker por maquina (trava fcntl), mesmo se o Flask recarregar.
"""
from __future__ import annotations

import logging
import os
import threading
import time

log = logging.getLogger("console.lab.worker")

TICK_S = float(os.environ.get("LAB_TICK_S", "3"))
RECONCILE_S = float(os.environ.get("LAB_RECONCILE_S", "30"))


class LabWorker:
    def __init__(self, app, rt, ensure_schema):
        self.app, self.rt, self.ensure_schema = app, rt, ensure_schema
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lockfh = None

    def _acquire_singleton(self) -> bool:
        d = self.rt.lock_dir
        if not d or not os.path.isdir(d):
            return True
        import fcntl
        self._lockfh = open(os.path.join(d, "lab-worker.lock"), "a+")
        try:
            fcntl.flock(self._lockfh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self._lockfh.close()
            self._lockfh = None
            return False

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        if not self._acquire_singleton():
            log.info("lab-worker: outro processo ja tem o worker; este so atende a API")
            self.rt.status["worker"] = "em outro processo"
            return False
        self._thread = threading.Thread(target=self._run, name="lab-worker", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()

    def _run(self):
        from app import lab_service as S
        from app.db import db
        last_rec = 0.0
        self._stop.wait(2)  # deixa o main.py terminar o proprio create_all antes
        with self.app.app_context():
            try:
                self.ensure_schema()
            except Exception:  # noqa: BLE001
                log.exception("lab-worker: falha ao preparar tabelas")
            self.rt.status["worker"] = "ativo"
            while not self._stop.is_set():
                self.rt.status["worker_heartbeat"] = time.time()
                try:
                    if time.monotonic() - last_rec >= RECONCILE_S:
                        S.reconcile(self.rt)
                        last_rec = time.monotonic()
                    S.tick(self.rt)
                except Exception:  # noqa: BLE001
                    log.exception("lab-worker: erro no ciclo")
                finally:
                    db.session.remove()
                self._stop.wait(TICK_S)
            self.rt.status["worker"] = "parado"
