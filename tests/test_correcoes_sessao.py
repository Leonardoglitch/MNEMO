"""Regressões: histórico, modo local, vetores em falta, API, comandos sem chave e /memoria limpar."""

import shutil
from pathlib import Path

import numpy as np
import pytest

from mnemo import FerramentasVault
from mnemo.api.app import construir_servicos
from mnemo.cli import app as chat
from mnemo.cli import ui as chat_ui
from mnemo.config import Config
from mnemo.memoria import FakeEmbeddings
from mnemo.memoria import embeddings as emb

RAIZ = Path(__file__).parents[1]


@pytest.fixture
def vault(tmp_path, monkeypatch):
    destino = tmp_path / "vault"
    shutil.copytree(
        RAIZ / "vault-teste", destino,
        ignore=shutil.ignore_patterns("*.db*", ".gitlike", "2026-*"),
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return destino


def _historicos(vault):
    return sorted((vault / "notas" / "historico").glob("*.md"))


def _correr_cli(monkeypatch, vault, *linhas, flags=("--offline",)):
    entradas = iter([*linhas, "sair"])
    monkeypatch.setattr(chat_ui.ChatUI, "prompt", lambda self, *a, **k: next(entradas))
    monkeypatch.setattr(chat_ui.ChatUI, "confirm", lambda self, *a, **k: True)
    monkeypatch.setattr(chat_ui.ChatUI, "update_completer", lambda self, *a, **k: None)
    monkeypatch.setattr(chat, "carregar_env", lambda *a, **k: None)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setattr("sys.argv", ["mnemo", "--vault", str(vault), "--no-mascote", *flags])
    chat.main()


def test_duas_gravacoes_no_mesmo_minuto_guardam_as_duas(vault):
    mensagens = [{"role": "user", "content": "olá"}]
    antes = len(_historicos(vault))
    chat._salvar_historico(mensagens, str(vault), "m")
    chat._salvar_historico(mensagens, str(vault), "m")
    assert len(_historicos(vault)) == antes + 2


def test_conversa_sem_mensagens_nao_e_gravada(vault):
    antes = len(_historicos(vault))
    chat._salvar_historico([{"role": "system", "content": "s"}], str(vault), "m")
    assert len(_historicos(vault)) == antes


def test_modo_local_nao_devolve_ruido(vault):
    provider = emb.AutoEmbeddings(forcado_local=True)
    with FerramentasVault(str(vault)) as v:
        _, retain, recall, _ = chat.construir_memoria(v, Config(), provider)
        relatorio = retain.retain_vault()
        _, _, recall, _ = chat.construir_memoria(v, Config(), provider)
        assert recall.recall("xyzzy qwerty zzzz", k=8) == []
        assert recall.recall("python", k=8)  # a pesquisa por texto continua a funcionar
        assert relatorio.erros == []


def test_voltar_a_online_gera_os_vetores_em_falta(vault, monkeypatch):
    monkeypatch.setattr(
        emb.NvidiaEmbeddings, "_pedido",
        lambda self, textos, tipo, dim: {"data": [{"embedding": [1.0] * 16} for _ in textos]},
    )
    provider = emb.AutoEmbeddings(chave_api="x", forcado_local=True)
    with FerramentasVault(str(vault)) as v:
        _, retain, _, _ = chat.construir_memoria(v, Config(), provider)
        retain.retain_vault()
        assert provider.reativar()
        _, retain, _, _ = chat.construir_memoria(v, Config(), provider)
        primeiro = retain.retain_vault()
        assert primeiro.embeddings_novos > 0
        assert retain.retain_vault().embeddings_novos == 0


def test_api_arranca_depois_do_cli_em_local(vault):
    with FerramentasVault(str(vault)) as v:
        chat.construir_memoria(v, Config(), emb.AutoEmbeddings(forcado_local=True))
    servicos = construir_servicos(str(vault), provider=FakeEmbeddings(dim=64), cliente_llm=None)
    servicos.fechar()


@pytest.mark.parametrize("comando", ["/memorizar", "/refletir"])
def test_comandos_sem_modelo_nao_rebentam(vault, monkeypatch, capsys, comando):
    _correr_cli(monkeypatch, vault, comando, flags=())  # sem chave e sem --offline
    assert "precisa do LLM" in capsys.readouterr().out


def test_memoria_limpar_permite_reindexar(vault, monkeypatch):
    _correr_cli(monkeypatch, vault, "/memoria reindex", "/memoria limpar", "/memoria reindex")
    with FerramentasVault(str(vault)) as v:
        assert v.indexador.con.execute("SELECT COUNT(*) FROM trechos").fetchone()[0] > 0
