"""Problemas da auditoria que tinham ficado parciais ou por fazer."""

import json
import shutil
import urllib.error
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mnemo import FerramentasVault
from mnemo.api import app as api
from mnemo.cli import app as chat
from mnemo.cli import ui as chat_ui
from mnemo.config import Config
from mnemo.memoria import FakeEmbeddings
from mnemo.modelo_nvidia import ClienteNVIDIA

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


def cli(monkeypatch, vault, *passos, flags=("--offline",)):
    fila = iter([*passos, "sair"])
    monkeypatch.setattr(chat_ui.ChatUI, "prompt", lambda self, *a, **k: next(fila))
    monkeypatch.setattr(chat_ui.ChatUI, "confirm", lambda self, *a, **k: True)
    monkeypatch.setattr("sys.argv", ["mnemo", "--vault", str(vault), "--no-mascote", *flags])
    chat.main()


def historicos(vault):
    return sorted((vault / "notas" / "historico").glob("2*.md"))


def test_pasta_memoria_em_falta_e_criada(monkeypatch, vault):
    shutil.rmtree(vault / "notas" / "memoria", ignore_errors=True)
    cli(monkeypatch, vault, "/status")
    assert (vault / "notas" / "memoria").is_dir()


def test_026_primeiro_arranque_indexa_o_texto(monkeypatch, vault):
    cli(monkeypatch, vault, "/status")
    with FerramentasVault(str(vault)) as v:
        assert v.indexador.con.execute("SELECT COUNT(*) FROM trechos").fetchone()[0] > 0


def test_030_tag_preserva_crlf(vault):
    nota = vault / "notas" / "estudo" / "w.md"
    nota.write_bytes(b"---\r\ntags: [x]\r\n---\r\nlinha\r\n")
    with FerramentasVault(str(vault)) as v:
        assert v.executar("tag_note", {"caminho": "estudo/w.md", "acao": "add", "tags": ["y"]})["ok"]
    dados = nota.read_bytes()
    assert b"linha\r\n" in dados and dados.count(b"\n") == dados.count(b"\r\n")


def test_031_argumento_desconhecido_no_agente(monkeypatch, vault, capsys):
    cli(monkeypatch, vault, "/agente executar security_analyst scann", flags=())
    saida = capsys.readouterr().out
    assert "Argumento desconhecido" in saida and "Executando agente" not in saida


def api_cliente(vault):
    s = api.construir_servicos(str(vault), provider=FakeEmbeddings(dim=8), cliente_llm=None)
    return TestClient(api.criar_app(s))


@pytest.mark.parametrize("url,corpo", [
    ("/memoria/git/time-travel", {"ref": "naoexiste", "acao": "show"}),
    ("/memoria/git/blame", {"arquivo": "../../etc/passwd"}),
    ("/memoria/git/commit", {"message": "  "}),
])
def test_032_pedidos_git_invalidos(vault, url, corpo):
    with api_cliente(vault) as c:
        c.post("/memoria/git/init")
        assert c.post(url, json=corpo).status_code in (400, 404, 422)


@pytest.mark.parametrize("ferramenta,args", [
    ("create_note", {"caminho": "projetos/n.md", "conteudo": "x"}),
    ("append_to_note", {"caminho": "projetos/ideia-app.md", "texto": "INJETADO"}),
    ("tag_note", {"caminho": "projetos/ideia-app.md", "acao": "add", "tags": ["INJETADO"]}),
])
def test_034_escritas_do_modelo_pedem_confirmacao(vault, ferramenta, args):
    class LLM:
        respostas = [{"role": "assistant", "content": "", "tool_calls": [
            {"id": "1", "function": {"name": ferramenta, "arguments": json.dumps(args)}}]},
            {"role": "assistant", "content": "ok"}]

        def conversar(self, *a, **k):
            return self.respostas.pop(0), {}

    antes = (vault / "notas" / "projetos" / "ideia-app.md").read_text()
    with FerramentasVault(str(vault)) as v:
        chat.executar_ciclo_ferramentas(LLM(), v, [], confirmar=lambda pergunta: False)
    assert (vault / "notas" / "projetos" / "ideia-app.md").read_text() == antes
    assert not (vault / "notas" / "projetos" / "n.md").exists()


def test_035_cliente_regista_o_modelo_que_respondeu(monkeypatch):
    cliente = ClienteNVIDIA(chave_api="x", modelo="principal", fallback_models=["reserva"])

    def pedido(corpo):
        if corpo["model"] == "principal":
            raise urllib.error.HTTPError("u", 404, "nao existe", {}, None)
        return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}

    monkeypatch.setattr(cliente, "_pedido_json", pedido)
    cliente.conversar([{"role": "user", "content": "a"}])
    assert cliente.ultimo_modelo == "reserva"


def test_039_continuar_uma_sessao_nao_cria_outro_ficheiro(monkeypatch, vault):
    mensagens = [{"role": "user", "content": "olá"}]
    ja_gravado: list = []
    chat._gravar_ou_avisar(None, mensagens, str(vault), "m", None, ja_gravado)
    mensagens.append({"role": "assistant", "content": "resposta"})
    chat._gravar_ou_avisar(None, mensagens, str(vault), "m", None, ja_gravado)
    assert len(historicos(vault)) == 1 and "resposta" in historicos(vault)[0].read_text()


def test_039_historico_load_continua_no_mesmo_ficheiro(monkeypatch, vault):
    chat._salvar_historico([{"role": "user", "content": "olá"}], str(vault), "m")
    nome = historicos(vault)[0].stem
    cli(monkeypatch, vault, f"/historico load {nome}")
    assert len(historicos(vault)) == 1


def test_041_saidas_git_sao_legiveis(monkeypatch, vault, capsys):
    cli(monkeypatch, vault, "/git init", "/git commit a", "/git branch dev", "/git branches", "/git merge dev")
    saida = capsys.readouterr().out
    assert "'commit_id'" not in saida and "MergeResult(" not in saida


def test_043_task_id_e_opcional(vault, monkeypatch):
    monkeypatch.setenv("MNEMO_AGENT_ROOT", str(vault))
    with api_cliente(vault) as c:
        corpo = {"input": {"action": "analyze", "codebase_path": str(vault)}}
        url = "/memoria/agentes/especializados/architect/executar?sync=true"
        assert [c.post(url, json=corpo).status_code for _ in range(2)] == [200, 200]


def test_045_status_verifica_antes_de_responder(monkeypatch, vault):
    import inspect

    fonte = inspect.getsource(chat.main)
    bloco = fonte[fonte.index('if texto == "/status":'):]
    assert "avaliar_estado" in bloco[:200]


def test_036_permissoes_resolvidas_uma_vez_por_passagem(vault, monkeypatch):
    for i in range(50):
        (vault / "notas" / "estudo" / f"p{i}.md").write_text("x")
    with FerramentasVault(str(vault)) as v:
        chamadas = []
        original = v.perms._resolver
        monkeypatch.setattr(v.perms, "_resolver", lambda c: chamadas.append(c) or original(c))
        v.indexador._notas_validas_cache = None
        v.indexador._notas_validas()
    assert len(chamadas) < 20
