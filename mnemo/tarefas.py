"""Gestor de tarefas em background com estados consultáveis.

Os endpoints que iniciam operações longas (retain, refletir, agent_execute)
registam aqui a task e o Future correspondente. O estado pode ser consultado
por GET /memoria/tasks/{task_id}.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class TaskRecord:
    task_id: str
    tipo: str
    status: str = "pending"  # pending | running | completed | failed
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
    """Registo thread-safe de tarefas em background."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tasks: Dict[str, TaskRecord] = {}

    def create(self, task_id: str, tipo: str) -> TaskRecord:
        with self._lock:
            rec = TaskRecord(task_id=task_id, tipo=tipo)
            self._tasks[task_id] = rec
            return rec

    def start(self, task_id: str) -> None:
        with self._lock:
            rec = self._tasks.get(task_id)
            if rec:
                rec.status = "running"
                rec.iniciado_em = time.time()

    def complete(self, task_id: str, resultado: Any) -> None:
        with self._lock:
            rec = self._tasks.get(task_id)
            if rec:
                rec.status = "completed"
                rec.resultado = resultado
                rec.concluido_em = time.time()

    def fail(self, task_id: str, erro: str) -> None:
        with self._lock:
            rec = self._tasks.get(task_id)
            if rec:
                rec.status = "failed"
                rec.erro = erro
                rec.concluido_em = time.time()

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = self._tasks.get(task_id)
            return rec.to_dict() if rec else None

    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [rec.to_dict() for rec in self._tasks.values()]

    def submit(self, executor: Any, task_id: str, tipo: str, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Future:
        """Regista e submete uma tarefa, ligando callbacks de estado ao Future."""
        self.create(task_id, tipo)

        def _run() -> Any:
            self.start(task_id)
            return func(*args, **kwargs)

        future = executor.submit(_run)

        def _on_done(f: Future) -> None:
            try:
                resultado = f.result()
                self.complete(task_id, resultado)
            except Exception as exc:  # noqa: BLE001 - registar qualquer falha
                self.fail(task_id, str(exc))

        future.add_done_callback(_on_done)
        return future
