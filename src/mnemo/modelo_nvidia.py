"""Cliente para a API da NVIDIA (compatível com OpenAI), usado para falar
com o Nemotron via tool-calling.

Suporta retry com backoff exponencial, fallback de modelos, timeout configurável
e streaming de tokens (se a API suportar).

Documentação da NVIDIA: https://build.nvidia.com/nvidia/nemotron-3-super-120b-a12b
"""

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Generator, Iterable, List, Optional, Tuple, Union, cast

URL_BASE = "https://integrate.api.nvidia.com/v1/chat/completions"
MODELO_PADRAO = "nvidia/nemotron-3.5-lightning-30b-a3b"


class ErroModeloNVIDIA(Exception):
    """A chamada à API da NVIDIA falhou: rede, autenticação ou resposta inesperada."""


def esquema_openai(descricao_ferramenta: Dict[str, Any]) -> Dict[str, Any]:
    """Converte {name, description, input_schema} (formato usado no resto do
    Mnemo) para o formato "tools" da API OpenAI/NVIDIA:
    {"type": "function", "function": {name, description, parameters}}.
    """
    return {
        "type": "function",
        "function": {
            "name": descricao_ferramenta["name"],
            "description": descricao_ferramenta["description"],
            "parameters": descricao_ferramenta["input_schema"],
        },
    }


class ClienteNVIDIA:
    def __init__(
        self,
        chave_api: Optional[str] = None,
        modelo: Optional[str] = None,
        url_base: str = URL_BASE,
        ativar_pensamento: bool = False,
        timeout: int = 60,
        fallback_models: Optional[List[str]] = None,
        max_retries: int = 3,
        base_delay: float = 2.0,
        ao_repetir: Optional[Callable[[int, int, float], None]] = None,
    ) -> None:
        self.chave_api = chave_api or os.environ.get("NVIDIA_API_KEY")
        if not self.chave_api:
            raise ErroModeloNVIDIA(
                "Falta a variável de ambiente NVIDIA_API_KEY com a chave da API da NVIDIA."
            )
        self.modelo = modelo or os.environ.get("NVIDIA_MODEL") or MODELO_PADRAO
        self.url_base = url_base
        self.ativar_pensamento = ativar_pensamento
        self.timeout = timeout
        self.fallback_models = fallback_models if fallback_models is not None else [
            "nvidia/gpt-oss-20b",
        ]
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.ao_repetir = ao_repetir

    def _construir_pedido(self, corpo: Dict[str, Any]) -> urllib.request.Request:
        """Constrói o objeto Request para a API."""
        return urllib.request.Request(
            self.url_base,
            data=json.dumps(corpo).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.chave_api}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

    def _pedido_json(self, corpo: Dict[str, Any]) -> Dict[str, Any]:
        """Faz pedido normal (não streaming) e retorna o JSON completo."""
        with urllib.request.urlopen(self._construir_pedido(corpo), timeout=self.timeout) as resposta:
            return cast(Dict[str, Any], json.loads(resposta.read().decode("utf-8")))

    def _pedido_stream(self, corpo: Dict[str, Any]) -> Generator[Dict[str, Any], None, None]:
        """Faz pedido em streaming (SSE). A ligação fica aberta DENTRO do generator,
        senão o `with` fechava-a antes de se consumirem os chunks."""
        with urllib.request.urlopen(self._construir_pedido(corpo), timeout=self.timeout) as resposta:
            yield from self._iter_stream(resposta)

    def _abrir_stream(self, corpo: Dict[str, Any]) -> Any:
        """Abre a ligação HTTP para streaming e retorna o objeto resposta.
        
        O chamador é responsável por fechar a resposta (usar como context manager).
        Lança exceção se o pedido falhar (HTTPError, URLError, etc.).
        """
        return urllib.request.urlopen(self._construir_pedido(corpo), timeout=self.timeout)

    def _iter_stream(self, resposta: Iterable[bytes]) -> Generator[Dict[str, Any], None, None]:
        """Itera sobre resposta de streaming (Server-Sent Events)."""
        for linha_bruta in resposta:
            linha = linha_bruta.decode("utf-8").strip()
            if not linha or linha == "data: [DONE]":
                continue
            if linha.startswith("data: "):
                try:
                    yield json.loads(linha[6:])
                except json.JSONDecodeError:
                    continue

    def _extrair_mensagem(self, dados: Dict[str, Any]) -> tuple[Dict[str, Any], Dict[str, int]]:
        try:
            mensagem = dados["choices"][0]["message"]
            usage = dados.get("usage", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
            return mensagem, usage
        except (KeyError, IndexError) as e:
            raise ErroModeloNVIDIA(f"Resposta inesperada da API: {dados}") from e

    def _deve_tentar_novamente(self, erro: Exception) -> bool:
        """Decide se vale a pena tentar novamente baseado no tipo de erro."""
        if isinstance(erro, urllib.error.HTTPError):
            # Tentar novamente em erros 5xx (servidor) e 429 (rate limit)
            return erro.code >= 500 or erro.code == 429
        if isinstance(erro, (urllib.error.URLError, TimeoutError)):
            return True
        return False

    def _delay_com_backoff(self, attempt: int) -> None:
        delay = self.base_delay * (2 ** attempt)
        if self.ao_repetir is not None:
            self.ao_repetir(attempt + 1, self.max_retries, delay)
        # Fatias curtas para Ctrl+C cancelar imediatamente
        fim = time.monotonic() + delay
        while True:
            restante = fim - time.monotonic()
            if restante <= 0:
                break
            time.sleep(min(0.2, restante))

    def conversar(
        self,
        mensagens: List[Dict[str, Any]],
        ferramentas: Optional[List[Dict[str, Any]]] = None,
        max_tokens: int = 2048,
        temperatura: float = 0.7,
        stream: bool = False,
    ) -> Union[tuple[Dict[str, Any], Dict[str, int]], Generator[Dict[str, Any], None, None]]:
        """
        Envia o histórico de mensagens ao modelo.
        Se stream=True, retorna generator de chunks (dicts com 'delta').
        Caso contrário, retorna tupla (mensagem_completa, usage_dict).
        """
        modelos_tentados = set()
        modelo_atual = self.modelo

        # Lista de modelos a tentar: primeiro o configurado, depois os fallbacks
        modelos_para_tentar = [self.modelo] + [m for m in self.fallback_models if m != self.modelo]

        for modelo in modelos_para_tentar:
            if modelo in modelos_tentados:
                continue
            modelos_tentados.add(modelo)

            for attempt in range(self.max_retries):
                try:
                    corpo = {
                        "model": modelo,
                        "messages": mensagens,
                        "max_tokens": max_tokens,
                        "temperature": temperatura,
                        "chat_template_kwargs": {"enable_thinking": self.ativar_pensamento},
                    }
                    if ferramentas and not stream:
                        corpo["tools"] = [esquema_openai(f) for f in ferramentas]
                        corpo["tool_choice"] = "auto"
                    if stream:
                        corpo["stream"] = True

                    # Tenta fazer o pedido
                    if stream:
                        # Abre a ligação DENTRO do try/except para capturar erros HTTP
                        resposta = self._abrir_stream(corpo)
                        self.ultimo_modelo = modelo
                        # Retorna generator que processa a resposta já aberta
                        return self._processar_stream(self._iter_stream(resposta), resposta)
                    else:
                        resultado = self._pedido_json(corpo)
                        self.ultimo_modelo = modelo
                        return self._extrair_mensagem(resultado)

                except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
                    # 404 = modelo inexistente: não faz retry, passa logo ao próximo modelo
                    if isinstance(e, urllib.error.HTTPError) and e.code == 404:
                        break
                    if not self._deve_tentar_novamente(e):
                        raise ErroModeloNVIDIA(f"Erro não recuperável: {e}") from e
                    # Se não é a última tentativa, espera e tenta novamente
                    if attempt < self.max_retries - 1:
                        self._delay_com_backoff(attempt)
                        continue
                    # Se esgotou tentativas para este modelo, tenta próximo modelo
                    break
                except ErroModeloNVIDIA:
                    raise
                except Exception as e:
                    raise ErroModeloNVIDIA(f"Erro inesperado: {e}") from e

        raise ErroModeloNVIDIA(f"Todos os modelos falharam após {self.max_retries} tentativas cada.")

    def _processar_stream(self, generator: Generator[Dict[str, Any], None, None], resposta: Any) -> Generator[Dict[str, Any], None, None]:
        """Processa stream de chunks e yield mensagens incrementais.
        
        Fecha a resposta HTTP quando o generator é esgotado ou fechado.
        """
        try:
            for chunk in generator:
                try:
                    delta = chunk["choices"][0].get("delta", {})
                    if delta:
                        yield {"delta": delta}
                except (KeyError, IndexError):
                    continue
        finally:
            resposta.close()

    def health_check(self, timeout: Optional[int] = None) -> tuple[bool, Optional[str]]:
        """Verifica se a API está acessível com um pedido mínimo (1 tentativa).

        Args:
            timeout: segundos máximos de espera; None usa o timeout do cliente.

        Returns:
            tuple: (sucesso, mensagem_erro) - sucesso é True se OK, False caso contrário;
                   mensagem_erro contém detalhes se falhou, None se sucesso.
        """
        timeout_anterior = self.timeout
        if timeout is not None:
            self.timeout = timeout
        try:
            self._pedido_json({
                "model": self.modelo,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 1,
            })
            return True, None
        except Exception as e:
            return False, str(e)
        finally:
            self.timeout = timeout_anterior