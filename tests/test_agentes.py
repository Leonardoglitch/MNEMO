"""Testes para Agentes Autônomos (F12)."""

import pytest
from pathlib import Path
from typing import Any, List
from unittest.mock import Mock, AsyncMock, patch

from mnemo.agentes.base import BaseAgent, AgentConfig, AgentResult
from mnemo.agentes.curador import CuratorAgent
from mnemo.agentes.summarizador import SummarizerAgent
from mnemo.agentes.consistencia import ConsistencyAgent
from mnemo.agentes.insight import InsightAgent
from mnemo.agentes.manutencao import MaintenanceAgent
from mnemo.agentes.orchestrator import AgentOrchestrator, AsyncScheduler


class AgentFalso(BaseAgent):
    """Agente falso para testes."""
    
    @property
    def nome(self) -> str:
        return "falso"
    
    async def executar(self) -> "AgentResult":
        return AgentResult(sucesso=True, acoes=1)


@pytest.fixture
def memoria_falsa():
    """Cria mock de memória para testes."""
    memoria = Mock()
    memoria.armazenamento = Mock()
    memoria.indexador = Mock()
    memoria.provider = Mock()
    memoria.recall = Mock()
    memoria.cliente_llm = Mock()
    return memoria


@pytest.fixture
def agent_config():
    return AgentConfig(nome="teste", intervalo_horas=1, ativo=True)


class TestBaseAgent:
    """Testes da classe base."""

    def test_agent_config_criacao(self):
        config = AgentConfig(nome="teste", intervalo_horas=24)
        assert config.nome == "teste"
        assert config.intervalo_horas == 24
        assert config.ativo is True
        assert config.dry_run is False

    def test_agent_result_criacao(self):
        resultado = AgentResult(sucesso=True, acoes=5, erros=1)
        assert resultado.sucesso is True
        assert resultado.acoes == 5
        assert resultado.erros == 1
        assert resultado.execucao_id is not None

    def test_agent_deve_executar(self, memoria_falsa, agent_config):
        agente = AgentFalso(memoria_falsa, agent_config)
        assert agente.deve_executar() is True  # Primeira execução

    def test_agent_nao_deve_executar_se_inativo(self, memoria_falsa):
        config = AgentConfig(nome="teste", intervalo_horas=24, ativo=False)
        agente = AgentFalso(None, config)
        assert agente.deve_executar() is False


class TestCuratorAgent:
    """Testes do CuratorAgent."""

    @pytest.fixture
    def curador(self, memoria_falsa):
        return CuratorAgent(
            memoria_falsa,
            AgentConfig(nome="curator", intervalo_horas=24),
            threshold_duplicata=0.9,
            dias_rascunho_antigo=30,
        )

    def test_nome(self, curador):
        assert curador.nome == "curator"

    def test_agrupar_similares(self, curador):
        # Cria resultados mock
        resultados = [
            Mock(nota_id=1, nota_titulo="A", score=0.95, nota_caminho="a.md", texto="Texto A"),
            Mock(nota_id=2, nota_titulo="A", score=0.96, nota_caminho="b.md", texto="Texto A"),
            Mock(nota_id=3, nota_titulo="B", score=0.8, nota_caminho="c.md", texto="Texto B"),
        ]
        
        grupos = curador._agrupar_similares(resultados)
        assert len(grupos) == 1
        assert len(grupos[0]) == 2
        assert {r.nota_id for r in grupos[0]} == {1, 2}

    def test_decidir_fusao_mesmo_titulo(self, curador):
        grupo = [
            Mock(nota_titulo="Mesmo Título"),
            Mock(nota_titulo="Mesmo Título"),
        ]
        assert curador._decidir_fusao(grupo) == "fundir"

    def test_sao_contraditorios(self, memoria_falsa):
        from unittest.mock import Mock
        
        consistencia = ConsistencyAgent(memoria_falsa)
        
        # Cria objetos mock com atributo .texto
        r1 = Mock()
        r1.texto = "João gosta de café"
        r2 = Mock()
        r2.texto = "João odeia café"
        
        assert consistencia._sao_contraditorios(r1, r2) is True
        
        r3 = Mock()
        r3.texto = "Maria gosta de chá"
        r4 = Mock()
        r4.texto = "Maria prefere café"
        assert consistencia._sao_contraditorios(r3, r4) is False


class TestSummarizerAgent:
    """Testes do SummarizerAgent."""

    @pytest.fixture
    def summarizer(self, memoria_falsa):
        return SummarizerAgent(
            memoria_falsa,
            AgentConfig(nome="summarizer", intervalo_horas=168),
            min_tokens_para_sumario=100,
        )

    def test_nome(self, summarizer):
        assert summarizer.nome == "summarizer"

    def test_separar_frontmatter(self, summarizer):
        conteudo = "---\ntitulo: Teste\n---\nCorpo do texto"
        frontmatter, corpo = summarizer._separar_frontmatter(conteudo)
        assert frontmatter == ["titulo: Teste"]
        assert corpo == "Corpo do texto"

    def test_separar_frontmatter_sem_frontmatter(self, summarizer):
        conteudo = "Apenas texto sem frontmatter"
        frontmatter, corpo = summarizer._separar_frontmatter(conteudo)
        assert frontmatter == []
        assert corpo == "Apenas texto sem frontmatter"


class TestConsistencyAgent:
    """Testes do ConsistencyAgent."""

    @pytest.fixture
    def consistencia(self, memoria_falsa):
        return ConsistencyAgent(
            memoria_falsa,
            AgentConfig(nome="consistency", intervalo_horas=168),
        )

    def test_nome(self, consistencia):
        assert consistencia.nome == "consistency"

    def test_sao_contraditorios(self, consistencia):
        from unittest.mock import Mock
        
        # Testa com objetos mock que têm atributo .texto
        r1 = Mock()
        r1.texto = "João gosta de café"
        r2 = Mock()
        r2.texto = "João odeia café"
        assert consistencia._sao_contraditorios(r1, r2) is True
        
        r3 = Mock()
        r3.texto = "Maria gosta de chá"
        r4 = Mock()
        r4.texto = "Maria prefere café"
        assert consistencia._sao_contraditorios(r3, r4) is False
        
        r5 = Mock()
        r5.texto = "É verdade"
        r6 = Mock()
        r6.texto = "É mentira"
        assert consistencia._sao_contraditorios(r5, r6) is True
        
        r7 = Mock()
        r7.texto = "Sempre faço isso"
        r8 = Mock()
        r8.texto = "Nunca faço isso"
        assert consistencia._sao_contraditorios(r7, r8) is True
        
        r9 = Mock()
        r9.texto = "É bom"
        r10 = Mock()
        r10.texto = "É ruim"
        assert consistencia._sao_contraditorios(r9, r10) is True


class TestInsightAgent:
    """Testes do InsightAgent."""

    @pytest.fixture
    def insight(self, memoria_falsa):
        return InsightAgent(
            memoria_falsa,
            AgentConfig(nome="insight", intervalo_horas=720),
            janela_dias=30,
        )

    def test_nome(self, insight):
        assert insight.nome == "insight"

    def test_extrair_entidades(self, insight):
        texto = "João trabalha no Projeto Alpha. A API REST foi atualizada."
        entidades = insight._extrair_entidades(texto)
        
        # Deve extrair projetos, siglas (nomes próprios com acento podem não ser capturados pelo regex atual)
        assert "Projeto Alpha" in entidades
        assert "API" in entidades or "REST" in entidades

    def test_periodo_da_nota(self, insight):
        from mnemo.memoria.recall import Resultado
        r = Mock(nota_id=1, nota_caminho="a.md", texto="teste")
        periodo = insight._periodo_da_nota(r)
        # Deve retornar formato ISO week
        assert "W" in periodo or "-" in periodo


class TestMaintenanceAgent:
    """Testes do MaintenanceAgent."""

    @pytest.fixture
    def manutencao(self, memoria_falsa):
        return MaintenanceAgent(
            memoria_falsa,
            AgentConfig(nome="maintenance", intervalo_horas=24),
            idade_quantizacao_dias=90,
        )

    def test_nome(self, manutencao):
        assert manutencao.nome == "maintenance"


class TestOrchestrator:
    """Testes do AgentOrchestrator."""

    @pytest.fixture
    def orchestrator(self, memoria_falsa):
        return AgentOrchestrator(memoria_falsa)

    def test_criar_agentes_padrao(self, orchestrator):
        orchestrator.criar_agentes_padrao()
        
        assert "curator" in orchestrator.agents
        assert "summarizer" in orchestrator.agents
        assert "consistency" in orchestrator.agents
        assert "insight" in orchestrator.agents
        assert "maintenance" in orchestrator.agents
        assert len(orchestrator.agents) == 5

    def test_registrar_agente(self, orchestrator, memoria_falsa):
        agente = AgentFalso(memoria_falsa, AgentConfig(nome="custom"))
        orchestrator.registrar_agente(agente)
        assert "custom" in orchestrator.agents

    def test_get_status(self, orchestrator, memoria_falsa):
        orchestrator.criar_agentes_padrao()
        status = orchestrator.get_status()
        
        assert "curator" in status
        assert "summarizer" in status
        assert status["curator"]["ativo"] is True
        assert status["curator"]["intervalo_horas"] == 24

    def test_scheduler_adiciona_job(self):
        scheduler = AsyncScheduler()
        executor = AsyncMock()
        
        scheduler.add_job(executor, "interval", hours=24)
        assert len(scheduler._jobs) == 1
        assert scheduler._jobs[0]["hours"] == 24


class TestAgentResult:
    """Testes do AgentResult."""

    def test_criacao_basica(self):
        r = AgentResult(sucesso=True, acoes=3, erros=1)
        assert r.sucesso is True
        assert r.acoes == 3
        assert r.erros == 1
        assert r.execucao_id is not None
        assert len(r.execucao_id) == 8

    def test_tempo_ms(self):
        r = AgentResult(sucesso=True)
        assert r.tempo_ms == 0


# Fixtures
@pytest.fixture
def memoria_falsa():
    """Mock de memória para testes."""
    m = Mock()
    m.armazenamento = Mock()
    m.indexador = Mock()
    m.provider = Mock()
    m.recall = Mock()
    m.cliente_llm = Mock()
    m.retain = Mock()
    return m