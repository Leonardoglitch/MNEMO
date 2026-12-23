"""Regressão: correções funcionais dos módulos core (auditoria 2026-12-23)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pytest

import mnemo.memoria.multimodal as mm
from mnemo.indexador import _MaterializedCursor
from mnemo.memoria.chunker import chunker
from mnemo.modelo_nvidia import ClienteNVIDIA


# --- 4. Texto PDF duplicado --------------------------------------------------

def test_extract_pdf_pymupdf_nao_duplica_texto(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class Pagina:
        def get_text(self) -> str:
            return "texto da pagina"

        def get_images(self, full: bool = True) -> List[Any]:
            return []

    class Doc:
        metadata = {"title": "t"}

        def __len__(self) -> int:
            return 2

        def __getitem__(self, i: int) -> Pagina:
            return Pagina()

        def close(self) -> None:
            pass

    monkeypatch.setattr(mm, "PYMUPDF_AVAILABLE", True)
    monkeypatch.setattr(mm, "fitz", type("Fitz", (), {"open": staticmethod(lambda p: Doc())})())
    ext = mm.ContentExtractor()
    res = ext.extract_pdf(tmp_path / "doc.pdf")
    assert res.text == "texto da pagina\n\ntexto da pagina"
    assert len(res.pages) == 2


# --- 5. Ramo .md/.txt --------------------------------------------------------

@pytest.mark.parametrize("sufixo", [".md", ".txt", ".rst"])
def test_extract_texto_para_documentos(sufixo: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    chamadas: List[str] = []
    ext = mm.ContentExtractor()
    monkeypatch.setattr(ext, "extract_text", lambda p: chamadas.append("text") or mm.ExtractedContent(modality=mm.ModalityType.TEXT))
    monkeypatch.setattr(ext, "extract_code", lambda p: chamadas.append("code") or mm.ExtractedContent(modality=mm.ModalityType.CODE))
    ext.extract(tmp_path / f"nota{sufixo}")
    assert chamadas == ["text"]


def test_extract_code_para_python(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    chamadas: List[str] = []
    ext = mm.ContentExtractor()
    monkeypatch.setattr(ext, "extract_text", lambda p: chamadas.append("text") or mm.ExtractedContent(modality=mm.ModalityType.TEXT))
    monkeypatch.setattr(ext, "extract_code", lambda p: chamadas.append("code") or mm.ExtractedContent(modality=mm.ModalityType.CODE))
    ext.extract(tmp_path / "modulo.py")
    assert chamadas == ["code"]


# --- 6. ProjectionHead determinístico ----------------------------------------

def test_projection_head_deterministico() -> None:
    head = mm.ProjectionHead(output_dim=4)
    v = np.array([1.0, 2.0], dtype=np.float32)
    assert np.array_equal(head.project(v), np.array([1.0, 2.0, 0.0, 0.0], dtype=np.float32))
    assert np.array_equal(head.project(np.array([1, 2, 3, 4, 5], dtype=np.float32)), np.array([1, 2, 3, 4], dtype=np.float32))
    assert not hasattr(head, "model")


# --- 7. Prefácio do chunker ---------------------------------------------------

def test_chunker_preserva_preambulo() -> None:
    trechos = chunker("t", "INTRO ANTES DO CABECALHO\n\n# Seccao\nCORPO")
    textos = [t[1] for t in trechos]
    assert any("INTRO ANTES DO CABECALHO" in t for t in textos)
    assert any("CORPO" in t for t in textos)


def test_chunker_sem_cabecalho_inalterado() -> None:
    trechos = chunker("t", "apenas texto")
    assert len(trechos) == 1 and "apenas texto" in trechos[0][1]


# --- 8. _MaterializedCursor.__iter__ -----------------------------------------

def test_cursor_iter_respeita_posicao() -> None:
    cur = _MaterializedCursor([1, 2, 3], 3, None)
    assert cur.fetchone() == 1
    assert list(cur) == [2, 3]
    assert cur.fetchall() == [2, 3]
    assert list(cur) == []


def test_cursor_fetchmany_e_iter() -> None:
    cur = _MaterializedCursor([1, 2, 3, 4], 4, None)
    assert cur.fetchmany(2) == [1, 2]
    assert list(cur) == [3, 4]


# --- 9. enable_thinking -------------------------------------------------------

@pytest.mark.parametrize("ativar", [True, False])
def test_cliente_nvidia_respeita_ativar_pensamento(monkeypatch: pytest.MonkeyPatch, ativar: bool) -> None:
    payloads: List[Dict[str, Any]] = []

    def falso_pedido(self: Any, corpo: Dict[str, Any]) -> Dict[str, Any]:
        payloads.append(corpo)
        return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    monkeypatch.setattr(ClienteNVIDIA, "_pedido_json", falso_pedido)
    cliente = ClienteNVIDIA(chave_api="fake", modelo="m", max_retries=1, base_delay=0, ativar_pensamento=ativar)
    cliente.conversar("oi")
    assert payloads[0]["chat_template_kwargs"]["enable_thinking"] is ativar
