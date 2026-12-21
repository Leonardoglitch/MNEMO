"""Gestor de tarefas em background com estados persistentes.

Os endpoints que iniciam operações longas registam aqui a task e o Future.
O estado sobrevive a reinícios: tarefas 'running' após uma interrupção são
marcadas como 'interrupted' ao abrir o gestor.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

ESTADOS = {"pending", "running", "completed", "failed", "cancelled", "interrupted"}
TRANSICOES = {
    "pending": {"running", "cancelled", "failed"},
    "running": {"completed", "failed", "cancelled", "interrupted"},
    "completed": set(),
    "failed": set(),
    "cancelled": set(),
    "interrupted": set(),
}


@dataclass
class TaskRecord:
    task_id: str
    tipo: str
    status: str = "pending"
    criado_em: float = field(default_factory=time.time)
    iniciado_em: Optional[float] = None
    concluido_em: Optional[float] = None
    resultado: Any = None
    erro: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "tipo": self.tipo,
            "status": self.status,
            "criado_em": self.criado_em,
            "iniciado_em": self.iniciado_em,
            "concluido_em": self.concluido_em,
            "resultado": self.resultado,
            "erro": self.erro,
        }


class TaskManager:
    """Registo thread-safe e persistente de tarefas em background."""

    def __init__(self, db_path: Optional[str] = None, max_pendentes: int = 100, max_historico: int = 500) -> None:
        self._lock = threading.RLock()
        self._max_pendentes = max_pendentes
        self._max_historico = max_historico
        self._fechado = False
        self._futures: Dict[str, Future[Any]] = {}
        self._con: Optional[sqlite3.Connection] = None
        if db_path is None:
            self._tasks: Dict[str, TaskRecord] = {}
            return

        self._con = sqlite3.connect(db_path, check_same_thread=False)
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA busy_timeout=5000")
        self._con.executescript("""
            CREATE TABLE IF NOT EXISTS tarefas (
                task_id TEXT PRIMARY KEY,
                tipo TEXT NOT NULL,
                status TEXT NOT NULL,
                criado_em REAL,
                iniciado_em REAL,
                concluido_em REAL,
                resultado TEXT,
                erro TEXT
            );
        """)
        # Tarefas que estavam running quando o processo parou.
        self._con.execute(
            "UPDATE tarefas SET status='interrupted', erro=?, concluido_em=? "
            "WHERE status IN ('pending','running')",
            ("Interrompida por reinício do servidor", time.time()),
        )
        self._con.commit()

    # --- helpers ---------------------------------------------------------

    def _guardar(self, rec: TaskRecord) -> None:
        if self._con is None:
            self._tasks[rec.task_id] = rec
            return
        self._con.execute(
            "INSERT INTO tarefas (task_id, tipo, status, criado_em, iniciado_em, "
            "concluido_em, resultado, erro) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(task_id) DO UPDATE SET status=excluded.status, "
            "iniciado_em=excluded.iniciado_em, concluido_em=excluded.concluido_em, "
            "resultado=excluded.resultado, erro=excluded.erro",
            (
                rec.task_id, rec.tipo, rec.status, rec.criado_em,
                rec.iniciado_em, rec.concluido_em,
                json.dumps(rec.resultado, default=str, ensure_ascii=False)
                if rec.resultado is not None else None,
                rec.erro,
            ),
        )
        self._con.commit()
        self._limpar_historico()

    def _limpar_historico(self) -> None:
        """Mantém até max_historico registos terminados, preservando tarefas ativas."""
        if self._con is not None:
            self._con.execute(
                "DELETE FROM tarefas WHERE task_id IN ("
                "SELECT task_id FROM tarefas WHERE status NOT IN ('pending','running') "
                "ORDER BY criado_em DESC LIMIT -1 OFFSET ?) ",
                (self._max_historico,),
            )
            self._con.commit()
        else:
            terminadas = sorted(
                (r for r in self._tasks.values() if r.status not in {"pending", "running"}),
                key=lambda r: r.criado_em,
                reverse=True,
            )
            for rec in terminadas[self._max_historico:]:
                self._tasks.pop(rec.task_id, None)

    def _carregar(self, task_id: str) -> Optional[TaskRecord]:
        if self._con is None:
            return self._tasks.get(task_id)
        row = self._con.execute(
            "SELECT task_id, tipo, status, criado_em, iniciado_em, concluido_em, resultado, erro "
            "FROM tarefas WHERE task_id = ?", (task_id,)
        ).fetchone()
        if not row:
            return None
        return TaskRecord(
            task_id=row[0], tipo=row[1], status=row[2], criado_em=row[3],
            iniciado_em=row[4], concluido_em=row[5],
            resultado=json.loads(row[6]) if row[6] else None, erro=row[7],
        )

    def _transicao(self, task_id: str, novo: str) -> Optional[TaskRecord]:
        rec = self._carregar(task_id)
        if rec is None:
            return None
        if novo not in TRANSICOES.get(rec.status, set()):
            return rec  # transição inválida: mantém estado
        rec.status = novo
        if novo == "running":
            rec.iniciado_em = time.time()
        if novo in {"completed", "failed", "cancelled", "interrupted"}:
            rec.concluido_em = time.time()
        self._guardar(rec)
        return rec

    # --- API -------------------------------------------------------------

    def create(self, task_id: Optional[str] = None, tipo: str = "background") -> TaskRecord:
        """Cria tarefa com UUID (não substitui ID existente)."""
        with self._lock:
            if self._fechado:
                raise RuntimeError("TaskManager encerrado: novas tarefas não são aceites")
            pendentes = sum(
                1 for t in self.list() if t["status"] in {"pending", "running"}
            )
            if pendentes >= self._max_pendentes:
                raise RuntimeError(f"Fila de tarefas cheia ({self._max_pendentes})")
            task_id = task_id or str(uuid4())
            existente = self._carregar(task_id)
            if existente is not None:
                raise ValueError(f"task_id duplicado: {task_id}")
            rec = TaskRecord(task_id=task_id, tipo=tipo)
            self._guardar(rec)
            return rec

    def start(self, task_id: str) -> None:
        with self._lock:
            self._transicao(task_id, "running")

    def complete(self, task_id: str, resultado: Any) -> None:
        with self._lock:
            atual = self._carregar(task_id)
            if atual is None or "completed" not in TRANSICOES.get(atual.status, set()):
                return  # transição inválida: não altera o estado
            rec = self._transicao(task_id, "completed")
            if rec is not None:
                rec.resultado = resultado
                self._guardar(rec)

    def fail(self, task_id: str, erro: str) -> None:
        with self._lock:
            atual = self._carregar(task_id)
            if atual is None or "failed" not in TRANSICOES.get(atual.status, set()):
                return  # transição inválida: não altera o estado
            rec = self._transicao(task_id, "failed")
            if rec is not None:
                rec.erro = erro
                self._guardar(rec)

    def cancel(self, task_id: str) -> bool:
        """Cancela uma tarefa pendente ou em execução.
        
        Só marca como cancelada se o Future foi efetivamente cancelado
        (ou seja, ainda não estava a executar). Para tarefas já em execução,
        seria necessário um mecanismo cooperativo (ex: threading.Event).
        """
        with self._lock:
            future = self._futures.get(task_id)
            if future is not None:
                cancelled = future.cancel()
                if not cancelled:
                    return False  # Já estava a executar, não pode cancelar
            else:
                # Tarefa pendente (ainda não começou a executar)
                cancelled = True
            
            if cancelled:
                rec = self._transicao(task_id, "cancelled")
                return rec is not None and rec.status == "cancelled"
            return False

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = self._carregar(task_id)
            return rec.to_dict() if rec else None

    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            if self._con is None:
                return [r.to_dict() for r in self._tasks.values()]
            rows = self._con.execute(
                "SELECT task_id, tipo, status, criado_em, iniciado_em, concluido_em, resultado, erro "
                "FROM tarefas ORDER BY criado_em DESC LIMIT ?", (self._max_historico + self._max_pendentes,)
            ).fetchall()
            return [
                TaskRecord(
                    task_id=r[0], tipo=r[1], status=r[2], criado_em=r[3],
                    iniciado_em=r[4], concluido_em=r[5],
                    resultado=json.loads(r[6]) if r[6] else None, erro=r[7],
                ).to_dict()
                for r in rows
            ]

    def submit(self, executor: Any, func: Callable[..., Any], *args: Any,
               task_id: Optional[str] = None, tipo: str = "background",
               **kwargs: Any) -> Future[Any]:
        """Regista e submete uma tarefa, ligando callbacks de estado ao Future.

        Se a submissão ao executor falhar, o registo da tarefa é removido
        (rollback) para não ficar órfão no estado 'pending'.
        """
        rec = self.create(task_id=task_id, tipo=tipo)
        tid = rec.task_id

        def _run() -> Any:
            self.start(tid)
            return func(*args, **kwargs)

        try:
            future = executor.submit(_run)
        except Exception:
            # Se a submissão falhar, remove o registo órfão
            with self._lock:
                if self._con is not None:
                    self._con.execute("DELETE FROM tarefas WHERE task_id = ?", (tid,))
                    self._con.commit()
                else:
                    self._tasks.pop(tid, None)
            raise

        with self._lock:
            self._futures[tid] = future

        def _on_done(f: Future[Any]) -> None:
            if f.cancelled():
                self.cancel(tid)
                return
            try:
                self.complete(tid, f.result())
            except Exception as exc:  # noqa: BLE001 - registar qualquer falha
                self.fail(tid, str(exc))
            finally:
                with self._lock:
                    self._futures.pop(tid, None)

        future.add_done_callback(_on_done)
        return future  # type: ignore[no-any-return]

    def shutdown(self, timeout: float = 30.0) -> None:
        """Impede novas tarefas, espera pelas ativas e marca interrompidas."""
        with self._lock:
            self._fechado = True
            futures = list(self._futures.values())
        for future in futures:
            try:
                future.result(timeout=timeout)
            except Exception:
                pass
        for tarefa in self.list():
            if tarefa["status"] in {"pending", "running"}:
                with self._lock:
                    rec = self._transicao(tarefa["task_id"], "interrupted")
                    if rec is not None:
                        rec.erro = "Interrompida no encerramento do servidor"
                        self._guardar(rec)
        if self._con is not None:
            self._con.close()
            self._con = None
