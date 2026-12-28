"""Classe base para agentes autônomos de memória."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional
import uuid


@dataclass
class AgentConfig:
    """Configuração base para agentes."""
    nome: str
    intervalo_horas: Optional[int] = None  # None = manual
    ativo: bool = True
    parametros: Dict[str, Any] = field(default_factory=dict)
    max_tempo_execucao_seg: int = 300
    dry_run: bool = False


@dataclass
class AgentResult:
    """Resultado da execução de um agente."""
    sucesso: bool
    acoes: int = 0
    erros: int = 0
    tempo_ms: int = 0
    detalhes: Dict[str, Any] = field(default_factory=dict)
    erro: Optional[str] = None
    timestamp: datetime = field(default_factory=datetime.now)
    execucao_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])


class BaseAgent(ABC):
    """Classe base para agentes autônomos de memória."""

    def __init__(
        self,
        memoria: Any,  # Memoria (evita import circular)
        config: AgentConfig,
    ) -> None:
        self.memoria = memoria
        self.config = config
        self.logger = self._get_logger()
        self._ultima_execucao: Optional[datetime] = None

    def _get_logger(self):
        """Retorna logger configurado."""
        import logging
        return logging.getLogger(f"mnemo.agentes.{self.config.nome}")

    @property
    @abstractmethod
    def nome(self) -> str:
        """Nome único do agente."""
        pass

    @abstractmethod
    async def executar(self) -> AgentResult:
        """Executa a tarefa principal do agente."""
        pass

    def deve_executar(self) -> bool:
        """Verifica se o agente deve executar agora."""
        if not self.config.ativo:
            return False
        if self.config.intervalo_horas is None:
            return False  # Apenas manual
        if self._ultima_execucao is None:
            return True
        from datetime import timedelta
        return datetime.now() - self._ultima_execucao >= timedelta(hours=self.config.intervalo_horas)

    async def executar_com_controle(self) -> AgentResult:
        """Executa o agente com controle de tempo, erros e logging."""
        if not self.config.ativo:
            return AgentResult(sucesso=False, erro="Agente desativado")

        inicio = datetime.now()
        self.logger.info(f"Iniciando execução do agente {self.nome}")

        try:
            # Timeout
            import asyncio
            resultado = await asyncio.wait_for(
                self.executar(),
                timeout=self.config.max_tempo_execucao_seg,
            )
        except asyncio.TimeoutError:
            self.logger.error(f"Timeout na execução do agente {self.nome}")
            return AgentResult(
                sucesso=False,
                erro=f"Timeout após {self.config.max_tempo_execucao_seg}s",
                tempo_ms=int((datetime.now() - inicio).total_seconds() * 1000),
            )
        except Exception as e:
            self.logger.exception(f"Erro na execução do agente {self.nome}: {e}")
            return AgentResult(
                sucesso=False,
                erro=str(e),
                tempo_ms=int((datetime.now() - inicio).total_seconds() * 1000),
            )

        tempo_ms = int((datetime.now() - inicio).total_seconds() * 1000)
        resultado.tempo_ms = tempo_ms
        resultado.timestamp = datetime.now()

        if resultado.sucesso:
            self.logger.info(f"Agente {self.nome} executado com sucesso: {resultado.acoes} ações, {resultado.erros} erros em {tempo_ms}ms")
        else:
            self.logger.error(f"Agente {self.nome} falhou: {resultado.erro}")

        self._ultima_execucao = datetime.now()
        return resultado

    def _registrar_acao(self, acao: str, detalhes: Dict[str, Any]) -> None:
        """Registra ação para auditoria."""
        self.logger.info(f"Ação: {acao} | Detalhes: {detalhes}")