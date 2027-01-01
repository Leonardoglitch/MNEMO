"""Um teste por problema da auditoria (IDs MNEMO-xxx)."""

import asyncio
import json
import shutil
import tomllib
from importlib import import_module
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mnemo import FerramentasVault
from mnemo.agentes.especializados.base import AgentTask, create_specialized_agent
from mnemo.api import app as api
from mnemo.cli import app as chat
from mnemo.cli import ui as chat_ui
from mnemo.config import Config
from mnemo.memoria import FakeEmbeddings

RAIZ = Path(__file__).parents[1]


@pytest.fixture
def vault(tmp_path, monkeypatch):
    destino = tmp_path / "vault"
    shutil.copytree(RAIZ / "vault-teste", destino,
                    ignore=shutil.ignore_patterns("*.db*", ".gitlike", "2026-*"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setattr(chat, "carregar_env", lambda *a, **k: None)
    return destino


def cli(monkeypatch, vault, *passos, confirmar=True):
    fila = iter([*passos, "sair"])
    monkeypatch.setattr(chat_ui.ChatUI, "prompt", lambda self, *a, **k: next(fila))
    monkeypatch.setattr(chat_ui.ChatUI, "confirm", lambda self, *a, **k: confirmar)
    monkeypatch.setattr("sys.argv", ["mnemo", "--vault", str(vault), "--no-mascote", "--offline"])
    chat.main()


class LLM:
    def __init__(self, *respostas):
        self.respostas = list(respostas)

    def conversar(self, *a, **k):
        return self.respostas.pop(0), {}


MEMORIA = {"content": json.dumps([{"tipo": "facto", "titulo": "Gosta de Python", "texto": "Gosta."}])}


def montar(v):
    return chat.construir_memoria(v, Config(), FakeEmbeddings(dim=8))[1]


def agente(nome, entrada):
    a = create_specialized_agent(nome, None)
    return asyncio.run(a.execute_specialized(AgentTask(id="t", agent_id=nome, input=entrada, dry_run=True)))


def test_001_segredo_nao_esconde_achados(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMO_AGENT_ROOT", str(tmp_path))
    (tmp_path / "a.py").write_text('cur.execute(f"select * from t where id={x}")\npassword = "hunter2-ficticia"\n')
    r = agente("security_analyst", {"action": "scan", "codebase_path": str(tmp_path)})
    achados = r.output["output"]["findings"]
    assert {f["categoria"] for f in achados} == {"secrets", "injection"}
    assert "hunter2" not in str(r.output)


def test_002_memorizar_grava_no_vault_de_exemplo(vault):
    with FerramentasVault(str(vault)) as v:
        propostas = montar(v).retain_conversa([{"role": "user", "content": "x"}], LLM(MEMORIA))
        assert (vault / "notas" / propostas[0].caminho).exists()


def test_002_sem_permissao_da_erro(vault):
    (vault / ".vault" / "config.json").write_text('{"pastas_permitidas": ["projetos"]}')
    with FerramentasVault(str(vault)) as v:
        with pytest.raises(Exception, match="memoria"):
            montar(v).retain_conversa([{"role": "user", "content": "x"}], LLM(MEMORIA))


def test_003_nao_sobrescreve_memoria_existente(vault):
    with FerramentasVault(str(vault)) as v:
        retain = montar(v)
        primeira = retain.retain_conversa([{"role": "user", "content": "x"}], LLM(MEMORIA))[0]
        nota = vault / "notas" / primeira.caminho
        nota.write_text("EDITADA")
        segunda = retain.retain_conversa([{"role": "user", "content": "x"}], LLM(MEMORIA))[0]
        assert nota.read_text() == "EDITADA" and segunda.caminho != primeira.caminho


@pytest.mark.parametrize("erro", [KeyboardInterrupt, EOFError])
def test_004_ctrl_c_numa_confirmacao_e_nao(monkeypatch, erro):
    ui = chat_ui.ChatUI(Config())

    def falha(*a, **k):
        raise erro

    monkeypatch.setattr("builtins.input", falha)
    monkeypatch.setattr(ui.console, "input", falha)
    if getattr(ui, "session", None) is not None:
        monkeypatch.setattr(ui.session, "prompt", falha)
    assert ui.confirm("Apagar?", default=True) is False


def test_005_modelo_nao_apaga_sem_confirmacao(vault):
    pedido = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "1", "function": {"name": "delete_note", "arguments": '{"caminho": "projetos/ideia-app.md"}'}}]}
    with FerramentasVault(str(vault)) as v:
        chat.executar_ciclo_ferramentas(LLM(pedido, {"role": "assistant", "content": "ok"}), v, [])
    assert (vault / "notas" / "projetos" / "ideia-app.md").exists()


def test_006_config_invalida_nao_bloqueia_o_arranque(monkeypatch, vault):
    cfg = Config({"timeout": -5, "theme": "xyz"})
    assert cfg.validate(str(vault)) == []
    assert cfg.get("timeout") > 0 and cfg.get("theme") == "auto"


@pytest.mark.parametrize("cabecalhos", [{"Host": "mau.example"}, {"Origin": "http://mau.example"}])
def test_008_api_sem_token_recusa_origem_alheia(vault, monkeypatch, cabecalhos):
    monkeypatch.delenv("MNEMO_API_TOKEN", raising=False)
    servicos = api.construir_servicos(str(vault), provider=FakeEmbeddings(dim=8), cliente_llm=None)
    app = api.criar_app(servicos)
    with TestClient(app) as c:
        assert c.post("/memoria/limpar?confirm=true", headers=cabecalhos).status_code == 403


@pytest.mark.parametrize("nome", ["architect", "doc_writer", "security_analyst", "test_generator"])
def test_009_agentes_nao_saem_da_raiz(tmp_path, monkeypatch, nome):
    (tmp_path / "raiz").mkdir()
    (tmp_path / "fora").mkdir()
    (tmp_path / "fora" / "s.py").write_text("def segredo_xyz():\n    pass\n")
    monkeypatch.setenv("MNEMO_AGENT_ROOT", str(tmp_path / "raiz"))
    r = agente(nome, {"codebase_path": str(tmp_path / "fora")})
    assert r.status == "failed" and "segredo_xyz" not in str(r.output)


def test_010_rejeitar_nao_apaga_notas_normais(vault):
    with FerramentasVault(str(vault)) as v:
        r = montar(v).rejeitar_rascunhos(["projetos/orcamento.md"])
    assert r["rejeitados"] == 0 and (vault / "notas" / "projetos" / "orcamento.md").exists()


def test_011_delete_nao_sai_do_historico(monkeypatch, vault):
    cli(monkeypatch, vault, "/delete ../projetos/orcamento")
    assert (vault / "notas" / "projetos" / "orcamento.md").exists()


def test_012_titulos_na_resposta_nao_partem_mensagens(vault):
    texto = "## Título\n\nparágrafo\n\n## Outro\nfim"
    chat._salvar_historico([{"role": "user", "content": "olá"}, {"role": "assistant", "content": texto}],
                           str(vault), "m")
    ficheiro = next((vault / "notas" / "historico").glob("2*.md"))
    msgs = chat_ui.ChatUI(Config()).load_history_session(str(vault), ficheiro.stem)
    assert [m["role"] for m in msgs] == ["user", "assistant"] and "## Outro" in msgs[1]["content"]


def test_013_ponto_de_entrada_da_api_existe():
    for alvo in tomllib.loads((RAIZ / "pyproject.toml").read_text())["project"]["scripts"].values():
        modulo, funcao = alvo.split(":")
        assert callable(getattr(import_module(modulo), funcao))


def test_014_tags_lista(monkeypatch, vault, capsys):
    cli(monkeypatch, vault, "/tags")
    saida = capsys.readouterr().out
    assert "Uso: /tag " not in saida and "Ação inválida" not in saida


@pytest.mark.parametrize("comando", ["/git rebase main", "/timeline --desde abc"])
def test_016_sem_erros_internos(monkeypatch, vault, capsys, comando):
    cli(monkeypatch, vault, "/git init", comando)
    assert "local variable" not in capsys.readouterr().out


def test_017_delete_branch_ativa_nao_anuncia_sucesso(monkeypatch, vault, capsys):
    cli(monkeypatch, vault, "/git init", "/git delete-branch main")
    assert "Branch deletada" not in capsys.readouterr().out


def test_019_vault_novo_fica_utilizavel(monkeypatch, tmp_path, vault):
    novo = tmp_path / "novo"
    novo.mkdir()
    cli(monkeypatch, novo, "/status")
    with FerramentasVault(str(novo)) as v:
        assert v.executar("create_note", {"caminho": "projetos/a.md", "conteudo": "# a"})["ok"]


@pytest.mark.parametrize("nome,entrada", [
    ("doc_writer", {"action": "translate", "text": "Bom dia", "target": "en"}),
    ("security_analyst", {"action": "compliance"}),
    ("security_analyst", {"action": "pentest"}),
])
def test_021_nada_de_resultados_ficticios(nome, entrada):
    r = agente(nome, entrada)
    assert r.status == "failed" and "não implementad" in (r.erro or "")


def test_022_resposta_nao_e_duplicada(vault):
    mensagens = [{"role": "user", "content": "a"}]
    with FerramentasVault(str(vault)) as v:
        texto, _ = chat.executar_ciclo_ferramentas(LLM({"role": "assistant", "content": "b"}), v, mensagens)
    chat._acrescentar_resposta(mensagens, texto)
    assert [m["role"] for m in mensagens] == ["user", "assistant"]


def test_027_confirmar_todos_noutra_sessao(monkeypatch, vault):
    with FerramentasVault(str(vault)) as v:
        caminho = montar(v).retain_conversa([{"role": "user", "content": "x"}], LLM(MEMORIA))[0].caminho
    cli(monkeypatch, vault, "/confirmar todos")
    assert "status: ativo" in (vault / "notas" / caminho).read_text()


def test_028_resposta_invalida_e_um_erro(vault):
    with FerramentasVault(str(vault)) as v:
        with pytest.raises(RuntimeError):
            montar(v).retain_conversa([{"role": "user", "content": "x"}], LLM({"content": "não sei"}))


def test_030_tag_nao_reescreve_frontmatter_invalido(vault):
    nota = vault / "notas" / "estudo" / "m.md"
    nota.write_bytes(b"---\ntags: [a\n---\ncorpo\n")
    with FerramentasVault(str(vault)) as v:
        r = v.executar("tag_note", {"caminho": "estudo/m.md", "acao": "add", "tags": ["z"]})
    assert "Frontmatter" in r["erro"] and nota.read_bytes() == b"---\ntags: [a\n---\ncorpo\n"


@pytest.mark.parametrize("url", ["/memoria/timeline?granularidade=seculo", "/memoria/timeline?since=abc",
                                 "/memoria/recall?consulta="])
def test_032_api_valida_parametros(vault, url):
    servicos = api.construir_servicos(str(vault), provider=FakeEmbeddings(dim=8), cliente_llm=None)
    with TestClient(api.criar_app(servicos)) as c:
        assert c.get(url).status_code in (400, 422)


def test_038_timeline_recusa_opcao_desconhecida(monkeypatch, vault, capsys):
    cli(monkeypatch, vault, "/timeline --mes")
    assert "Opção desconhecida" in capsys.readouterr().out


def test_020_indexacoes_simultaneas_nao_rebentam(vault):
    import subprocess
    import sys

    for i in range(600):
        (vault / "notas" / "estudo" / f"c{i}.md").write_text(f"# c{i}\n" + "texto " * 60)
    codigo = (
        "import sys; from mnemo import FerramentasVault; from mnemo.cli import app; from mnemo.config import Config;"
        "from mnemo.memoria import FakeEmbeddings\n"
        "with FerramentasVault(sys.argv[1]) as v:\n"
        "    app.construir_memoria(v, Config(), FakeEmbeddings(dim=8))[1].retain_vault()\n"
    )
    with FerramentasVault(str(vault)):
        pass
    processos = [subprocess.Popen([sys.executable, "-c", codigo, str(vault)], stderr=subprocess.PIPE) for _ in range(3)]
    erros = [p.communicate(timeout=120)[1].decode()[-300:] for p in processos]
    assert [p.returncode for p in processos] == [0, 0, 0], erros


def test_037_config_set_recusa_valor_invalido(monkeypatch, vault, capsys):
    cli(monkeypatch, vault, "/config timeout -5", "/config theme xyz")
    saida = capsys.readouterr().out
    assert "Config timeout" not in saida and "Config theme" not in saida


def test_040_exportar_nao_sobrescreve_sem_confirmar(monkeypatch, vault, tmp_path):
    destino = tmp_path / "e.json"
    destino.write_text("ANTIGO")
    chat._salvar_historico([{"role": "user", "content": "olá"}], str(vault), "m")
    cli(monkeypatch, vault, f"/historico export {destino}", confirmar=False)
    assert destino.read_text() == "ANTIGO"
