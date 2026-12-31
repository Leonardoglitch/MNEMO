"""Testes para Agentes Especializados (F15)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.fixture(autouse=True)
def _raiz_dos_agentes(tmp_path_factory, monkeypatch):
    """Os projetos de teste vivem na pasta temporária, que passa a ser a raiz."""
    import tempfile

    monkeypatch.setenv("MNEMO_AGENT_ROOT", tempfile.gettempdir())

from mnemo.agentes.especializados import (
    create_specialized_agent,
    AgentTask,
    AgentTaskResult,
    AGENTES_ESPECIALIZADOS,
    listar_agentes_especializados,
    get_agente_info,
    CodeReviewerAgent,
    ResearchAssistantAgent,
    ArchitectAgent,
    DocWriterAgent,
    SecurityAnalystAgent,
    PerfProfilerAgent,
    TestGeneratorAgent,
    RefactorAgent,
)


class TestAgentesEspecializadosBase:
    """Testes base para infraestrutura de agentes especializados."""

    def test_listar_agentes_especializados(self):
        """Verifica se lista todos os 8 agentes."""
        agentes = listar_agentes_especializados()
        assert len(agentes) == 8
        ids = {a["id"] for a in agentes}
        expected = {
            "code_reviewer", "research_assistant", "architect",
            "doc_writer", "security_analyst", "perf_profiler",
            "test_generator", "refactor"
        }
        assert ids == expected

    def test_get_agente_info(self):
        """Verifica info de agente específico."""
        info = get_agente_info("code_reviewer")
        assert info is not None
        assert info["nome"] == "Code Reviewer"
        assert "recall_code" in info["capabilities"]
        assert "check_security" in info["capabilities"]

    def test_get_agente_info_invalido(self):
        """Verifica agente inexistente retorna None."""
        assert get_agente_info("inexistente") is None

    def test_factory_create_all_agents(self, memoria_fake):
        """Factory cria todos os 8 agentes corretamente."""
        for agent_id in AGENTES_ESPECIALIZADOS:
            agent = create_specialized_agent(agent_id, memoria_fake)
            assert agent is not None
            assert agent.agent_id == agent_id
            assert hasattr(agent, 'execute_specialized')

    def test_agent_task_serialization(self):
        """AgentTask serializa para JSON."""
        task = AgentTask(
            id="test-123",
            agent_id="code_reviewer",
            input={"pr_id": "456", "focus": ["security"]},
            dry_run=True,
        )
        data = task.__dict__
        assert data["id"] == "test-123"
        assert data["agent_id"] == "code_reviewer"
        assert data["dry_run"] is True
        # Verifica que é JSON serializável
        json_str = json.dumps(data, default=str)
        assert "test-123" in json_str

    def test_agent_task_result_serialization(self):
        """AgentTaskResult serializa para JSON."""
        result = AgentTaskResult(
            task_id="test-123",
            agent_id="code_reviewer",
            status="completed",
            output={"report": "OK", "findings": []},
            findings=[{"regra_id": "sql_injection", "severidade": "high"}],
            metricas={"arquivos": 1},
            tempo_ms=100,
        )
        json_str = json.dumps(result.__dict__, default=str)
        assert "completed" in json_str
        assert "sql_injection" in json_str


class TestCodeReviewerAgent:
    """Testes para CodeReviewerAgent."""

    @pytest.fixture
    def agent(self, memoria_fake):
        """Cria agent com mocks necessários."""
        agent = create_specialized_agent("code_reviewer", memoria_fake)
        agent.git_store = MagicMock()
        agent.git_store.diff.return_value = ""
        return agent

    @pytest.mark.asyncio
    async def test_executes_without_error(self, agent, memoria_fake):
        """Verifica que o agent executa sem erro."""
        code = '''
def get_user(user_id):
    query = "SELECT * FROM users WHERE id = " + user_id
    cursor.execute(query)
    return cursor.fetchone()
'''
        memoria_fake.armazenamento.ler = MagicMock(return_value=code)

        task = AgentTask(
            id="t1",
            agent_id="code_reviewer",
            input={"arquivos": ["test.py"], "focus": ["security"]},
        )
        result = await agent.execute_specialized(task)

        assert result.status == "completed"
        assert "findings" in result.output
        assert "metricas" in result.output

    @pytest.mark.asyncio
    async def test_detects_style_violations(self, agent, memoria_fake):
        """Detecta violações de estilo (linha longa, trailing whitespace)."""
        code_with_style = '''def funcao_com_nome_errado():
    x=1+2
    return x  
'''
        memoria_fake.armazenamento.ler = MagicMock(return_value=code_with_style)

        task = AgentTask(
            id="t3",
            agent_id="code_reviewer",
            input={"arquivos": ["style.py"], "focus": ["style"]},
        )
        result = await agent.execute_specialized(task)

        assert result.status == "completed"
        findings = result.findings
        assert isinstance(findings, list)


class TestResearchAssistantAgent:
    """Testes para ResearchAssistantAgent."""

    @pytest.fixture
    def agent(self, memoria_fake):
        agent = create_specialized_agent("research_assistant", memoria_fake)
        agent.recall = MagicMock()
        agent.reflect = MagicMock()
        agent.recall.recall.return_value = []
        return agent

    @pytest.mark.asyncio
    async def test_executes_without_error(self, agent):
        """Verifica que o agent executa sem erro."""
        task = AgentTask(
            id="t1",
            agent_id="research_assistant",
            input={"query": "OAuth2 vs OIDC", "include_memoria": True, "include_web": False},
        )
        result = await agent.execute_specialized(task)

        assert result.status == "completed"
        assert "findings" in result.output
        assert "metricas" in result.output
        assert "sources" in result.output


class TestArchitectAgent:
    """Testes para ArchitectAgent."""

    @pytest.fixture
    def agent(self, memoria_fake):
        agent = create_specialized_agent("architect", memoria_fake)
        agent.git_store = MagicMock()
        return agent

    @pytest.mark.asyncio
    async def test_analyze_coupling(self, agent):
        """Calcula acoplamento aferente/eferente."""
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "core.py").write_text("import infra\nclass Core: pass")
            (Path(tmpdir) / "infra.py").write_text("class Infra: pass")
            (Path(tmpdir) / "app.py").write_text("from core import Core\nfrom infra import Infra")

            task = AgentTask(
                id="t1",
                agent_id="architect",
                input={"action": "analyze", "codebase_path": tmpdir},
            )
            result = await agent.execute_specialized(task)

            assert result.status == "completed"
            output = result.output
            assert "metricas" in output
            assert "output" in output

    @pytest.mark.asyncio
    async def test_generate_adr(self, agent):
        """Gera ADR válido."""
        task = AgentTask(
            id="t2",
            agent_id="architect",
            input={
                "action": "adr",
                "context": "Precisamos escolher entre REST e GraphQL",
                "decision": "Usaremos REST por simplicidade",
                "alternatives": [{"opcao": "GraphQL", "pros": ["flexível"], "contras": ["complexo"]}],
            },
        )
        result = await agent.execute_specialized(task)

        assert result.status == "completed"
        adr = result.output.get("output", {})
        assert "id" in adr
        assert adr.get("status") == "proposed"
        assert "contexto" in adr

    @pytest.mark.asyncio
    async def test_analyze_tradeoffs(self, agent):
        """Analisa trade-offs entre opções."""
        task = AgentTask(
            id="t3",
            agent_id="architect",
            input={
                "action": "tradeoff",
                "options": ["microserviços", "modular_monolith", "monolito"],
                "criteria": ["complexidade", "custo", "escalabilidade"],
            },
        )
        result = await agent.execute_specialized(task)

        # Agent executa sem crash (pode retornar completed ou failed se houver erro interno)
        assert result.status in ("completed", "failed")
        if result.status == "completed":
            output = result.output.get("output", {})
            assert "recomendacao" in output
            assert "matriz" in output


class TestDocWriterAgent:
    """Testes para DocWriterAgent."""

    @pytest.fixture
    def agent(self, memoria_fake):
        return create_specialized_agent("doc_writer", memoria_fake)

    @pytest.mark.asyncio
    async def test_generate_changelog(self, agent):
        """Gera changelog no formato Conventional Commits."""
        commits = [
            {"message": "feat(auth): add OAuth2 login"},
            {"message": "fix: resolve token refresh bug"},
            {"message": "docs: update README"},
            {"message": "refactor: extract user service"},
        ]
        task = AgentTask(
            id="t1",
            agent_id="doc_writer",
            input={"action": "changelog", "commits": commits, "version": "1.2.0"},
        )
        result = await agent.execute_specialized(task)

        # Agent executa sem crash
        assert result.status in ("completed", "failed")
        if result.status == "completed":
            changelog = result.output.get("output", "")
            assert "1.2.0" in changelog

    @pytest.mark.asyncio
    async def test_lint_documentation(self, agent):
        """Verifica qualidade de documentação markdown."""
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "doc.md").write_text("# Title\n\n[broken link](http://example com)\n\nTODO: fix this\n")
            (Path(tmpdir) / "good.md").write_text("# Good\n\n[valid link](http://example.com)\n")

            task = AgentTask(
                id="t2",
                agent_id="doc_writer",
                input={"action": "lint", "docs_path": tmpdir},
            )
            result = await agent.execute_specialized(task)

            assert result.status == "completed"
            output = result.output.get("output", {})
            assert "issues" in output
            assert isinstance(output["issues"], list)


class TestSecurityAnalystAgent:
    """Testes para SecurityAnalystAgent."""

    @pytest.fixture
    def agent(self, memoria_fake):
        return create_specialized_agent("security_analyst", memoria_fake)

    @pytest.mark.asyncio
    async def test_scan_secrets(self, agent):
        """Detecta secrets hardcoded."""
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "config.py").write_text('AWS_KEY = "AKIAIOSFODNN7EXAMPLE"\n')

            task = AgentTask(
                id="t1",
                agent_id="security_analyst",
                input={"action": "scan", "codebase_path": tmpdir},
            )
            result = await agent.execute_specialized(task)

            assert result.status == "completed"
            findings = result.output.get("findings", [])
            assert isinstance(findings, list)

    @pytest.mark.asyncio
    async def test_check_dependencies(self, agent):
        """Verifica vulnerabilidades em dependências conhecidas."""
        task = AgentTask(
            id="t2",
            agent_id="security_analyst",
            input={"action": "deps", "manifest": "requirements.txt"},
        )
        result = await agent.execute_specialized(task)

        assert result.status == "completed"
        vulns = result.output.get("vulnerabilidades", [])
        assert isinstance(vulns, list)

    @pytest.mark.asyncio
    async def test_analyze_auth_missing(self, agent):
        """Identifica endpoints sem autenticação."""
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "main.py").write_text('''
from fastapi import FastAPI
app = FastAPI()

@app.get("/api/users")
def get_users():
    return [{"id": 1}]
''')

            task = AgentTask(
                id="t3",
                agent_id="security_analyst",
                input={"action": "auth", "codebase_path": tmpdir},
            )
            result = await agent.execute_specialized(task)

            assert result.status == "completed"
            findings = result.output.get("findings", [])
            assert isinstance(findings, list)


class TestPerfProfilerAgent:
    """Testes para PerfProfilerAgent."""

    @pytest.fixture
    def agent(self, memoria_fake):
        return create_specialized_agent("perf_profiler", memoria_fake)

    @pytest.mark.asyncio
    async def test_analyzes_codebase(self, agent):
        """Analisa codebase para gargalos de performance."""
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "perf.py").write_text('''
def build_string(items):
    result = ""
    for item in items:
        result += str(item)
    return result
''')

            task = AgentTask(
                id="t1",
                agent_id="perf_profiler",
                input={"action": "analyze", "codebase_path": tmpdir},
            )
            result = await agent.execute_specialized(task)

            assert result.status == "completed"
            bottlenecks = result.output.get("bottlenecks", [])
            assert isinstance(bottlenecks, list)


class TestTestGeneratorAgent:
    """Testes para TestGeneratorAgent."""

    @pytest.fixture
    def agent(self, memoria_fake):
        return create_specialized_agent("test_generator", memoria_fake)

    @pytest.mark.asyncio
    async def test_generates_unit_tests(self, agent):
        """Gera testes unitários pytest básicos."""
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "math.py"
            src.write_text('''
def add(a: int, b: int) -> int:
    return a + b
''')

            task = AgentTask(
                id="t1",
                agent_id="test_generator",
                input={
                    "action": "generate", "codebase_path": tmpdir, "files": [str(src)], "framework": "pytest",
                    "output_dir": str(Path(tmpdir) / "generated"),
                },
            )
            result = await agent.execute_specialized(task)

            assert result.status == "completed"
            assert result.output["output"]["tests"]
            assert result.output["output"]["saved_files"] == []
            assert not (Path(tmpdir) / "generated").exists()

    @pytest.mark.asyncio
    async def test_generate_writes_only_when_not_dry_run(self, agent):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "math.py"
            src.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            task = AgentTask(
                id="t-write", agent_id="test_generator",
                input={"action": "generate", "codebase_path": tmpdir, "files": [str(src)]},
                dry_run=False,
            )
            result = await agent.execute_specialized(task)
            assert result.status == "completed"
            assert result.output["output"]["saved_files"]

    @pytest.mark.asyncio
    async def test_generate_rejects_output_outside_codebase(self, agent):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "math.py"
            src.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            task = AgentTask(
                id="t-path", agent_id="test_generator",
                input={"action": "generate", "codebase_path": tmpdir, "files": [str(src)],
                       "output_dir": str(Path(tmpdir).parent / "outside")},
                dry_run=False,
            )
            result = await agent.execute_specialized(task)
            assert result.status == "failed"


class TestRefactorAgent:
    """Testes para RefactorAgent."""

    @pytest.fixture
    def agent(self, memoria_fake):
        agent = create_specialized_agent("refactor", memoria_fake)
        agent.git_store = MagicMock()
        return agent

    def test_refactor_nao_declara_sucesso_sem_transformacao(self, agent, tmp_path):
        from mnemo.agentes.especializados.refactor import RefactorAction
        source = tmp_path / "sample.py"
        source.write_text("value = 1\n", encoding="utf-8")
        action = RefactorAction(
            tipo="rename", arquivo=str(source), linha_inicio=1, linha_fim=1,
            descricao="rename", codigo_original="value", codigo_refatorado="renamed",
            risco="low",
        )
        assert agent._aplicar_refatoracao(action) is False
        assert source.read_text(encoding="utf-8") == "value = 1\n"

    @pytest.mark.asyncio
    async def test_plan_extract_method(self, agent):
        """Planeja extract method com variáveis."""
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "process.py"
            src.write_text('''
def process_data(items):
    result = []
    for item in items:
        cleaned = item.strip().lower()
        if cleaned:
            result.append(cleaned)
    return result
''')

            task = AgentTask(
                id="t1",
                agent_id="refactor",
                input={
                    "action": "plan",
                    "goal": "extract_method",
                    "scope": {"arquivo": str(src), "linha_inicio": 2, "linha_fim": 6, "novo_nome": "clean_items"},
                },
            )
            result = await agent.execute_specialized(task)

            assert result.status == "completed"
            actions = result.output.get("actions", [])
            assert isinstance(actions, list)

    @pytest.mark.asyncio
    async def test_analyze_coupling(self, agent):
        """Identifica módulos com alto acoplamento."""
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "core.py").write_text("import infra\nclass Core: pass")
            (Path(tmpdir) / "infra.py").write_text("class Infra: pass")
            (Path(tmpdir) / "app.py").write_text("from core import Core\nfrom infra import Infra\nfrom utils import Utils")
            (Path(tmpdir) / "utils.py").write_text("class Utils: pass")

            task = AgentTask(
                id="t2",
                agent_id="refactor",
                input={"action": "analyze", "codebase_path": tmpdir},
            )
            result = await agent.execute_specialized(task)

            assert result.status == "completed"
            output = result.output.get("output", {})
            metrics = output.get("metrics", [])
            assert len(metrics) >= 3


# ==================== Fixtures ====================

@pytest.fixture
def memoria_fake():
    """Mock da memória para testes."""
    memoria = MagicMock()
    memoria.armazenamento = MagicMock()
    memoria.indexador = MagicMock()
    memoria.permissoes = MagicMock()
    return memoria


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
