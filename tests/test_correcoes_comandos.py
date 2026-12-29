"""Regressões dos comandos do CLI e da montagem da memória."""

import json
import re
import shutil
from pathlib import Path

import pytest

from mnemo import FerramentasVault
from mnemo.barra import formatar_boas_vindas
from mnemo.estado import ResumoPainel
from mnemo.cli import app as chat
from mnemo.cli import ui as chat_ui
from mnemo.config import Config
from mnemo.memoria import Recall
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
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setattr(chat, "carregar_env", lambda *a, **k: None)
    return destino


def _correr(monkeypatch, vault, *passos):
    """Corre o CLI; um passo pode ser texto ou uma função a executar entre comandos."""
    fila = iter([*passos, "sair"])
    lidos = []

    def prompt(self, *a, **k):
        passo = next(fila)
        while callable(passo):
            passo()
            passo = next(fila)
        lidos.append(passo)
        return passo

    monkeypatch.setattr(chat_ui.ChatUI, "prompt", prompt)
    monkeypatch.setattr(chat_ui.ChatUI, "confirm", lambda self, *a, **k: True)
    monkeypatch.setattr(chat_ui.ChatUI, "update_completer", lambda self, *a, **k: None)
    monkeypatch.setattr("sys.argv", ["mnemo", "--vault", str(vault), "--no-mascote", "--offline"])
    chat.main()
    return lidos


@pytest.mark.parametrize("nome", ["../../../fora.md", "../fora.md", "sub/x.md", "x.txt"])
def test_importar_recusa_nomes_fora_do_historico(monkeypatch, vault, tmp_path, nome):
    pacote = tmp_path / "pacote.json"
    pacote.write_text(json.dumps({"sessions": [{"filename": nome, "messages": []}]}))
    antes = {p for p in tmp_path.rglob("*") if p.suffix in {".md", ".txt"}}
    _correr(monkeypatch, vault, f"/historico import {pacote}")
    assert {p for p in tmp_path.rglob("*") if p.suffix in {".md", ".txt"}} == antes


@pytest.mark.parametrize("comando", ["/git merge x", '/tag "x', "/historico import MAU"])
def test_erro_num_comando_nao_fecha_o_programa(monkeypatch, vault, tmp_path, comando):
    mau = tmp_path / "mau.json"
    mau.write_text('{"sessions": ["x"]}')
    lidos = _correr(monkeypatch, vault, comando.replace("MAU", str(mau)), "/status")
    assert lidos[-2:] == ["/status", "sair"]


def test_checkout_com_alteracoes_nao_rebenta_nem_perde_a_nota(monkeypatch, vault):
    nota = next((vault / "notas" / "projetos").glob("*.md"))
    lidos = _correr(
        monkeypatch, vault, "/git init", "/git commit base",
        lambda: nota.write_text("por guardar"), "/git checkout HEAD", "/status",
    )
    assert lidos[-1] == "sair"
    assert nota.read_text() == "por guardar"


@pytest.mark.parametrize(
    "comando", ["/git checkout naoexiste", "/git travel naoexiste",
                "/git travel naoexiste --acao restore --arquivo x.md"]
)
def test_nao_anuncia_sucesso_quando_falha(monkeypatch, vault, capsys, comando):
    _correr(monkeypatch, vault, "/git init", "/git commit base", comando)
    saida = capsys.readouterr().out
    assert not re.search(r"Checkout realizado|Time-travel para|Arquivo restaurado", saida)


def test_comandos_nao_passam_pela_pesquisa(monkeypatch, vault):
    pesquisas = []
    monkeypatch.setattr(Recall, "recall", lambda self, q, *a, **k: pesquisas.append(q) or [])
    _correr(monkeypatch, vault, "/status", "/ajuda")
    assert pesquisas == []


def test_painel_so_anuncia_comandos_que_existem():
    fonte = Path(chat.__file__).read_text(encoding="utf-8")
    existentes = set(re.findall(r'(?:startswith\(|== |\{)"(/[a-z]+)', fonte)) | {"/help"}
    texto = "\n".join(formatar_boas_vindas("vault", ResumoPainel()))
    assert set(re.findall(r"(?<!\w)/[a-z]+", texto)) <= existentes


def test_comando_desconhecido_nao_vai_para_o_modelo(monkeypatch, vault, capsys):
    _correr(monkeypatch, vault, "/buscar python")
    assert "Comando desconhecido" in capsys.readouterr().out


def test_gravar_a_mesma_conversa_duas_vezes_nao_duplica(vault):
    mensagens = [{"role": "user", "content": "olá"}]
    ja_gravado: list = []
    pasta = vault / "notas" / "historico"
    antes = len(list(pasta.glob("*.md")))
    for _ in range(2):  # /salvar e depois sair
        assert chat._gravar_ou_avisar(None, mensagens, str(vault), "m", None, ja_gravado)
    assert len(list(pasta.glob("*.md"))) == antes + 1


def test_pesquisa_ve_os_vetores_logo_apos_indexar(monkeypatch, vault):
    monkeypatch.setattr(
        emb.NvidiaEmbeddings, "_pedido",
        lambda self, textos, tipo, dim: {"data": [{"embedding": [1.0] * 16} for _ in textos]},
    )
    provider = emb.AutoEmbeddings(chave_api="x")
    with FerramentasVault(str(vault)) as v:
        _, retain, recall, _ = chat.construir_memoria(v, Config(), provider)
        retain.retain_vault()
        assert recall.recall("xyzzy", k=3)
