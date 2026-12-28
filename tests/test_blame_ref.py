"""Regressão: POST /memoria/git/blame sem `ref` devolvia 500.

O modelo declara ``ref: Optional[str] = None``, mas o handler passava esse
``None`` ao ``TimeTravel.blame``, que o enviava a ``_resolve_ref`` e rebentava
com ``AttributeError: 'NoneType' object has no attribute 'startswith'``.
"""

from pathlib import Path
from typing import Any, Dict, Iterator, Tuple

import pytest
from fastapi.testclient import TestClient

from mnemo.api.app import construir_servicos, criar_app
from mnemo.memoria import FakeEmbeddings
from mnemo.temporal import TimeTravel

ARQUIVO = "notas/h.md"


@pytest.fixture
def cliente(tmp_path: Path) -> Iterator[Tuple[TestClient, Path, str]]:
    raiz = tmp_path / "vault"
    (raiz / "notas").mkdir(parents=True)
    (raiz / ".vault").mkdir()
    (raiz / ".vault" / "config.json").write_text('{"todas_as_pastas": true}')
    servicos = construir_servicos(
        str(raiz), provider=FakeEmbeddings(dim=64), cliente_llm=None
    )
    with TestClient(criar_app(servicos), raise_server_exceptions=False) as c:
        assert c.post("/memoria/git/init", json={}).status_code == 200
        (raiz / ARQUIVO).write_text("linha 1\nlinha 2\n", encoding="utf-8")
        r = c.post("/memoria/git/commit", json={"message": "um", "autor": "t"})
        assert r.status_code == 200, r.text
        yield c, raiz, r.json()["commit_id"]


def _blame(c: TestClient, **extra: Any) -> Any:
    corpo: Dict[str, Any] = {"arquivo": ARQUIVO, **extra}
    return c.post("/memoria/git/blame", json=corpo)


def test_blame_sem_ref_usa_head(cliente: Tuple[TestClient, Path, str]) -> None:
    c, _, commit = cliente
    r = _blame(c)

    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["ref"] == "HEAD"
    assert [x["texto"] for x in corpo["blame"]] == ["linha 1", "linha 2"]
    assert {x["commit"] for x in corpo["blame"]} == {commit}


def test_blame_com_ref_null_usa_head(cliente: Tuple[TestClient, Path, str]) -> None:
    c, _, _ = cliente
    r = _blame(c, ref=None)

    assert r.status_code == 200, r.text
    assert r.json()["ref"] == "HEAD"


def test_blame_sem_ref_igual_a_ref_explicito(
    cliente: Tuple[TestClient, Path, str]
) -> None:
    c, _, commit = cliente
    assert _blame(c).json()["blame"] == _blame(c, ref="HEAD").json()["blame"]
    assert _blame(c).json()["blame"] == _blame(c, ref=commit).json()["blame"]


def test_timetravel_blame_aceita_ref_none(
    cliente: Tuple[TestClient, Path, str]
) -> None:
    c, _, _ = cliente
    servicos = c.app.state.servicos  # type: ignore[attr-defined]
    tt = TimeTravel(servicos.git)

    assert tt.blame(ARQUIVO, None) == tt.blame(ARQUIVO, "HEAD")
    assert tt.blame(ARQUIVO, None) != []
