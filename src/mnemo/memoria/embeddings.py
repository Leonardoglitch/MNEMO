"""Provider de embeddings (NVIDIA + fake para testes)."""

from __future__ import annotations

import json
import hashlib
import os
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from typing import Any, Callable, List, Optional, Protocol, cast

import numpy as np

from mnemo.modelo_nvidia import ErroModeloNVIDIA


class EmbeddingsIndisponiveis(ErroModeloNVIDIA):
    """Sem embeddings neste momento: a pesquisa usa só texto (BM25)."""


class EmbeddingProvider(Protocol):
    """Protocolo para providers de embeddings."""

    def embed(self, textos: List[str], input_type: str = "passage", dimensions: Optional[int] = None) -> np.ndarray:
        """Retorna matriz (n_textos, dim) float32 normalizada (L2=1)."""
        ...

    @property
    def modelo(self) -> str:
        ...

    @property
    def dim(self) -> int:
        ...


class NvidiaEmbeddings:
    """Cliente para /v1/embeddings da NVIDIA (compatível OpenAI)."""

    def __init__(
        self,
        chave_api: Optional[str] = None,
        modelo: Optional[str] = None,
        url_base: str = "https://integrate.api.nvidia.com/v1/embeddings",
        timeout: int = 30,
        max_retries: int = 3,
        base_delay: float = 2.0,
        dimensions: Optional[int] = None,
        ao_repetir: Optional[Callable[[int, int, float], None]] = None,
    ) -> None:
        self.chave_api = chave_api or os.environ.get("NVIDIA_API_KEY")
        if not self.chave_api:
            raise ErroModeloNVIDIA("Falta NVIDIA_API_KEY")
        self.modelo = modelo or os.environ.get("NVIDIA_EMBED_MODEL") or "nvidia/nemotron-3.5-embed-1b"
        self.url_base = url_base
        self.timeout = timeout
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.dimensions_padrao = dimensions
        self.ao_repetir = ao_repetir
        self._dim_cache: Optional[int] = None

    def _pedido(self, textos: List[str], input_type: str, dimensions: Optional[int]) -> dict[str, Any]:
        dim_efetiva = dimensions if dimensions is not None else self.dimensions_padrao
        corpo: dict[str, Any] = {
            "model": self.modelo,
            "input": textos,
            "input_type": input_type,
            "truncate": "END",
        }
        if dim_efetiva is not None:
            corpo["dimensions"] = dim_efetiva

        dados = json.dumps(corpo).encode("utf-8")
        pedido = urllib.request.Request(
            self.url_base,
            data=dados,
            headers={
                "Authorization": f"Bearer {self.chave_api}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(pedido, timeout=self.timeout) as resp:
            return cast(dict[str, Any], json.loads(resp.read().decode("utf-8")))

    def _deve_tentar_novamente(self, erro: Exception) -> bool:
        if isinstance(erro, urllib.error.HTTPError):
            # 404 = modelo inexistente -> não tenta (fallback no chamador)
            if erro.code == 404:
                return False
            return erro.code >= 500 or erro.code == 429
        if isinstance(erro, (urllib.error.URLError, TimeoutError)):
            return True
        return False

    def embed(
        self,
        textos: List[str],
        input_type: str = "passage",
        dimensions: Optional[int] = None,
    ) -> np.ndarray:
        """Embede lista de textos. Retorna matriz (n, dim) float32 normalizada."""
        if not textos:
            return np.empty((0, self.dim), dtype=np.float32)

        # Processa em lotes de 32
        LOTE = 32
        todos_vecs: List[np.ndarray] = []

        for i in range(0, len(textos), LOTE):
            lote = textos[i:i + LOTE]

            for attempt in range(self.max_retries):
                try:
                    resp = self._pedido(lote, input_type, dimensions)
                    embeddings = [e["embedding"] for e in resp["data"]]
                    vecs = np.array(embeddings, dtype=np.float32)
                    # Normaliza L2
                    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
                    vecs = vecs / (norms + 1e-8)
                    todos_vecs.append(vecs)
                    break
                except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
                    if not self._deve_tentar_novamente(e):
                        raise ErroModeloNVIDIA(f"Erro embeddings não recuperável: {e}") from e
                    if attempt < self.max_retries - 1:
                        delay = self.base_delay * (2 ** attempt)
                        if self.ao_repetir is not None:
                            self.ao_repetir(attempt + 1, self.max_retries, delay)
                        fim = time.monotonic() + delay
                        while True:
                            restante = fim - time.monotonic()
                            if restante <= 0:
                                break
                            time.sleep(min(0.2, restante))
                        continue
                    raise ErroModeloNVIDIA(f"Falha embeddings após {self.max_retries} tentativas") from e

        if not todos_vecs:
            return np.empty((0, self.dim), dtype=np.float32)

        resultado = np.vstack(todos_vecs)
        self._dim_cache = resultado.shape[1]
        return resultado

    @property
    def dim(self) -> int:
        if self._dim_cache is not None:
            return self._dim_cache
        # Descobre dimensão com uma chamada rápida
        vecs = self.embed(["teste"], input_type="passage")
        return int(vecs.shape[1])


class FakeEmbeddings:
    """Embeddings determinísticos para testes (derivados do hash do texto)."""

    def __init__(self, dim: int = 512, seed: int = 42) -> None:
        self._modelo = "fake-embeddings"
        self._dim = dim
        self._rng = np.random.default_rng(seed)
        self._cache: dict[str, np.ndarray] = {}

    def embed(
        self,
        textos: List[str],
        input_type: str = "passage",
        dimensions: Optional[int] = None,
    ) -> np.ndarray:
        if not textos:
            return np.empty((0, self._dim), dtype=np.float32)

        vecs = []
        for t in textos:
            if t in self._cache:
                vecs.append(self._cache[t])
            else:
                # Hash determinístico -> vetor
                h = int.from_bytes(hashlib.sha256(t.encode("utf-8")).digest()[:4], "big")
                rng = np.random.default_rng(h)
                v = rng.normal(size=self._dim).astype(np.float32)
                v = v / (np.linalg.norm(v) + 1e-8)
                self._cache[t] = v
                vecs.append(v)

        resultado = np.array(vecs, dtype=np.float32)
        if dimensions is not None and dimensions < self._dim:
            resultado = resultado[:, :dimensions]
        return resultado

    @property
    def modelo(self) -> str:
        return self._modelo

    @property
    def dim(self) -> int:
        return self._dim


class AutoEmbeddings:
    """Provider adaptativo: NVIDIA quando online; em modo local não gera vetores.

    Mantém o caminho de regresso ao online (``tentar_reconexao`` / ``reativar``).
    Cada modo tem a sua dimensão natural (ex.: NVIDIA 2048 vs local 512); a
    propriedade ``dim`` devolve sempre a dimensão do modo atualmente ativo,
    permitindo ao chamador sincronizar o índice vetorial sem misturar vetores.
    """

    def __init__(
        self,
        modelo: Optional[str] = None,
        dim: int = 512,
        chave_api: Optional[str] = None,
        ttl_reconexao: float = 300.0,
        ao_mudar_estado: Optional[Callable[[bool, Optional[str]], None]] = None,
        ao_mudar_config: Optional[Callable[[str, int], None]] = None,
        forcado_local: bool = False,
        arrancar_local: bool = False,
    ) -> None:
        self._modelo_nvidia = modelo or os.environ.get("NVIDIA_EMBED_MODEL") or "nvidia/nemotron-3.5-embed-1b"
        self._dim_local = dim
        self._dim_nvidia: Optional[int] = None
        self._chave_api = chave_api
        self._ttl_reconexao = ttl_reconexao
        self._ao_mudar_estado = ao_mudar_estado
        self._ao_mudar_config = ao_mudar_config
        self._nvidia: Optional[NvidiaEmbeddings] = None
        self._online = False
        self._motivo: Optional[str] = None
        self._forcado_local = forcado_local
        self._ultima_tentativa = 0.0
        if forcado_local:
            self._definir_estado(False, "modo local forçado")
        elif arrancar_local:
            self._motivo = "por verificar"
        else:
            self.tentar_reconexao()

    def _definir_estado(self, online: bool, motivo: Optional[str]) -> None:
        mudou = online != self._online
        self._online = online
        self._motivo = motivo
        self._ultima_tentativa = time.monotonic()
        if mudou and self._ao_mudar_estado is not None:
            self._ao_mudar_estado(online, motivo)

    def _criar_nvidia(self, timeout: int = 30, max_retries: int = 3) -> NvidiaEmbeddings:
        return NvidiaEmbeddings(
            chave_api=self._chave_api,
            modelo=self._modelo_nvidia,
            timeout=timeout,
            max_retries=max_retries,
        )

    def tentar_reconexao(self, timeout: int = 30) -> bool:
        """Uma única tentativa de ligação à API NVIDIA (sem retries)."""
        if self._forcado_local:
            return False
        try:
            nvidia = self._criar_nvidia(timeout=timeout, max_retries=1)
            vecs = nvidia.embed(["teste"], input_type="passage")
            self._dim_nvidia = int(vecs.shape[1])
            self._nvidia = nvidia
            self._definir_estado(True, None)
            if self._ao_mudar_config is not None:
                self._ao_mudar_config(self.modelo, self.dim)
            return True
        except ErroModeloNVIDIA as exc:
            self._nvidia = None
            self._definir_estado(False, str(exc))
            return False

    def forcar_local(self) -> None:
        """Força o modo local nesta sessão, sem contactar a NVIDIA."""
        self._forcado_local = True
        self._nvidia = None
        self._definir_estado(False, "modo local forçado")
        if self._ao_mudar_config is not None:
            self._ao_mudar_config(self.modelo, self.dim)

    def reativar(self, timeout: int = 30) -> bool:
        """Reativa explicitamente a ligação à NVIDIA (usada por /online)."""
        self._forcado_local = False
        return self.tentar_reconexao(timeout=timeout)

    def embed(
        self,
        textos: List[str],
        input_type: str = "passage",
        dimensions: Optional[int] = None,
    ) -> np.ndarray:
        if not self._forcado_local and not self._online:
            if time.monotonic() - self._ultima_tentativa >= self._ttl_reconexao:
                self.tentar_reconexao()
        if self._online and self._nvidia is not None:
            try:
                resultado = self._nvidia.embed(textos, input_type=input_type, dimensions=dimensions)
                nova_dim = int(resultado.shape[1])
                if nova_dim != self._dim_nvidia:
                    self._dim_nvidia = nova_dim
                    if self._ao_mudar_config is not None:
                        self._ao_mudar_config(self.modelo, self.dim)
                return resultado
            except ErroModeloNVIDIA as exc:
                self._nvidia = None
                self._definir_estado(False, str(exc))
                if self._ao_mudar_config is not None:
                    self._ao_mudar_config(self.modelo, self.dim)
        raise EmbeddingsIndisponiveis(self._motivo or "modo local")

    @property
    def modelo(self) -> str:
        return self._modelo_nvidia if self._online else f"local-fake-{self._dim_local}"

    @property
    def dim(self) -> int:
        if self._online and self._dim_nvidia is not None:
            return self._dim_nvidia
        return self._dim_local

    @property
    def online(self) -> bool:
        return self._online

    @property
    def motivo(self) -> Optional[str]:
        return self._motivo

    @property
    def forcado_local(self) -> bool:
        return self._forcado_local


# Cache LRU simples para embeddings de consulta
class ConsultaCache:
    """Cache LRU em memória para embeddings de consultas (input_type='query')."""

    def __init__(self, maxsize: int = 256) -> None:
        self._cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self.maxsize = maxsize

    def get(self, chave: str) -> Optional[np.ndarray]:
        if chave in self._cache:
            self._cache.move_to_end(chave)
            return self._cache[chave]
        return None

    def set(self, chave: str, valor: np.ndarray) -> None:
        if chave in self._cache:
            self._cache.move_to_end(chave)
        self._cache[chave] = valor
        if len(self._cache) > self.maxsize:
            self._cache.popitem(last=False)

    def clear(self) -> None:
        self._cache.clear()
