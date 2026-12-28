"""Orquestrador de Agentes - Agendamento e execução coordenada."""

from __future__ import annotations

from typing import Dict, Any, Optional, List
from datetime import datetime
import asyncio
import logging

from mnemo.agentes.base import BaseAgent, AgentConfig, AgentResult
from mnemo.agentes.curador import CuratorAgent
from mnemo.agentes.summarizador import SummarizerAgent
from mnemo.agentes.consistencia import ConsistencyAgent
from mnemo.agentes.insight import InsightAgent
from mnemo.agentes.manutencao import MaintenanceAgent


class AsyncScheduler:
    """Agendador assíncrono simples baseado em asyncio."""

    def __init__(self):
        self._jobs: List[Dict[str, Any]] = []
        self._running = False
        self._task: Optional[asyncio.Task] = None

    def add_job(
        self,
        coro_func,
        trigger: str = "interval",
        hours: Optional[int] = None,
        day_of_week: Optional[str] = None,
        day: Optional[int] = None,
        hour: int = 0,
        minute: int = 0,
        **kwargs
    ) -> None:
        """Adiciona job ao agendador."""
        job = {
            "coro_func": coro_func,
            "trigger": trigger,
            "hours": hours,
            "day_of_week": day_of_week,
            "day": day,
            "hour": hour,
            "minute": minute,
            "kwargs": kwargs,
            "next_run": self._calcular_proxima_execucao(trigger, hours, day_of_week, day, hour, minute),
        }
        self._jobs.append(job)

    def _calcular_proxima_execucao(self, trigger: str, hours: Optional[int], day_of_week: Optional[str], day: Optional[int], hour: int, minute: int) -> datetime:
        """Calcula próxima execução baseada no trigger."""
        from datetime import datetime, timedelta
        agora = datetime.now()
        
        if trigger == "interval" and hours:
            return agora + timedelta(hours=hours)
        elif trigger == "cron":
            # Simplificado: próxima ocorrência do dia/hora
            alvo = agora.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if day_of_week:
                # Dia da semana (mon, tue, etc.)
                dias_semana = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
                alvo_dia = dias_semana.get(day_of_week.lower()[:3], 0)
                dias_ate = (alvo_dia - agora.weekday()) % 7
                if dias_ate == 0 and agora.hour >= 3:  # hora default 3
                    dias_ate = 7
                alvo = (agora + timedelta(days=dias_ate)).replace(hour=hour, minute=minute, second=0, microsecond=0)
            elif day:
                # Dia do mês
                alvo = agora.replace(day=min(day, 28), hour=hour, minute=minute, second=0, microsecond=0)
                if alvo <= datetime.now():
                    # Próximo mês
                    if alvo.month == 12:
                        alvo = alvo.replace(year=alvo.year + 1, month=1)
                    else:
                        alvo = alvo.replace(month=alvo.month + 1)
            else:
                if alvo <= agora:
                    alvo += timedelta(days=1)
            return alvo
        return agora + timedelta(hours=1)

    async def start(self):
        """Inicia o agendador."""
        self._running = True
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self):
        """Para o agendador."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run_loop(self):
        """Loop principal do agendador."""
        while self._running:
            agora = datetime.now()
            for job in self._jobs:
                if job["next_run"] <= datetime.now():
                    try:
                        await job["coro_func"](**job.get("kwargs", {}))
                    except Exception as e:
                        logging.error(f"Erro ao executar job agendado: {e}")
                    # Recalcula próxima execução
                    job["next_run"] = self._calcular_proxima_execucucao(
                        job["trigger"], job.get("hours"), job.get("day_of_week"),
                        job.get("day"), job["hour"], job["minute"]
                    )
            await asyncio.sleep(30)  # Verifica a cada 30s

    async def run_now(self, job_name: str) -> Any:
        """Executa job imediatamente pelo nome."""
        for job in self._jobs:
            if job.get("name") == job_name:
                return await job["coro_func"](**job.get("kwargs", {}))
        raise ValueError(f"Job não encontrado: {job_name}")


class AgentOrchestrator:
    """Orquestrador de execução de múltiplos agentes."""

    def __init__(self, memoria: Any):
        self.memoria = memoria
        self.agents: Dict[str, BaseAgent] = {}
        self.scheduler = AsyncScheduler()
        self._logger = logging.getLogger("mnemo.agentes.orchestrator")

    def registrar_agente(self, agente: BaseAgent) -> None:
        """Registra um agente no orquestrador."""
        self.agents[agente.config.nome] = agente

    def criar_agentes_padrao(self) -> None:
        """Cria e registra todos os agentes padrão."""
        # Curador
        curador = CuratorAgent(
            self.memoria,
            AgentConfig(nome="curator", intervalo_horas=24),
        )
        self.registrar_agente(curador)

        # Sumarizador
        summarizer = SummarizerAgent(
            self.memoria,
            AgentConfig(nome="summarizer", intervalo_horas=168),  # Semanal
        )
        self.registrar_agente(summarizer)

        # Consistência
        consistencia = ConsistencyAgent(
            self.memoria,
            AgentConfig(nome="consistency", intervalo_horas=168),
        )
        self.registrar_agente(consistencia)

        # Insights
        insight = InsightAgent(
            self.memoria,
            AgentConfig(nome="insight", intervalo_horas=720),  # Mensal
        )
        self.registrar_agente(insight)

        # Manutenção
        manutencao = MaintenanceAgent(
            self.memoria,
            AgentConfig(nome="maintenance", intervalo_horas=24),
        )
        self.registrar_agente(manutencao)

    async def start(self):
        """Inicia orquestrador e agendador."""
        if not self.agents:
            self.criar_agentes_padrao()
        
        # Registra jobs no scheduler
        for agente in self.agents.values():
            if agente.config.intervalo_horas:
                self.scheduler.add_job(
                    agente.executar_com_controle,
                    trigger="interval",
                    hours=agente.config.intervalo_horas,
                )
        
        await self.scheduler.start()
        self._logger.info("Orquestrador iniciado com %d agentes", len(self.agents))

    async def stop(self):
        """Para orquestrador."""
        await self.scheduler.stop()
        self._logger.info("Orquestrador parado")

    async def executar_agora(self, nome_agente: str) -> AgentResult:
        """Executa agente específico imediatamente."""
        if nome_agente not in self.agents:
            return AgentResult(sucesso=False, erro=f"Agente não encontrado: {nome_agente}")
        
        agente = self.agents[nome_agente]
        self._logger.info(f"Executando agente {nome_agente} sob demanda")
        return await agente.executar_com_controle()

    def get_status(self) -> Dict[str, Any]:
        """Retorna status de todos os agentes."""
        status = {}
        for nome, agente in self.agents.items():
            status[nome] = {
                "ativo": agente.config.ativo,
                "intervalo_horas": agente.config.intervalo_horas,
                "ultima_execucao": agente._ultima_execucao.isoformat() if agente._ultima_execucao else None,
                "config": agente.config.parametros,
            }
        return status

    async def configurar_agente(self, nome: str, **params) -> bool:
        """Configura parâmetros de um agente."""
        if nome not in self.agents:
            return False
        
        agente = self.agents[nome]
        for key, value in params.items():
            if key == "intervalo_horas":
                agente.config.intervalo_horas = value
                # Reagenda job
                # (implementar reagendamento)
            elif key == "ativo":
                agente.config.ativo = value
            elif key in agente.config.parametros:
                agente.config.parametros[key] = value
        
        return True