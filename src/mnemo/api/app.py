"""API FastAPI para o subsistema de memória do Mnemo (Retain/Recall/Reflect).

Endpoints:
- GET  /memoria/recall           - Busca híbrida (RRF)
- POST /memoria/retain/vault     - Sincroniza vault (retain_vault)
- POST /memoria/retain/conversa  - Extrai memórias de conversa (retain_conversa)
- POST /memoria/refletir         - Consolida observações/opiniões (refletir_conversa)
- GET  /memoria/stats            - Estatísticas do índice
- POST /memoria/limpar           - Limpa dados da memória
- GET  /health

Desenho: os componentes vivem num objeto `Servicos`, construído por `construir_servicos()`
e injetado em `criar_app()`. Em produção o `lifespan` constrói-o a partir do ambiente
(.env, MNEMO_VAULT); nos testes injeta-se um `Servicos` com FakeEmbeddings, LLM falso e
base de dados em memória, sem tocar no disco nem na rede.

Arranque:  uvicorn api_memoria:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import json
import hmac
import os
import uuid
from urllib.parse import urlsplit
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast, Any, AsyncIterator, Dict, List, Optional
from uuid import uuid4

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from mnemo.armazenamento import Armazenamento
from mnemo.indexador import Indexador
from mnemo.composicao import montar_memoria
from mnemo.memoria import NvidiaEmbeddings, Recall, Reflect, Retain
from mnemo.modelo_nvidia import ClienteNVIDIA, ErroModeloNVIDIA
from mnemo.permissoes import Permissoes
from mnemo.temporal import GitLikeStore
from mnemo.tarefas import TaskManager
from mnemo.agentes.especializados import (
    create_specialized_agent,
    AgentTask,
    listar_agentes_especializados as _listar_agentes_especializados,
    get_agente_info,
)


# --- Modelos de pedido ---


class RetainConversaRequest(BaseModel):
    mensagens: List[Dict[str, Any]]


class ReflectRequest(BaseModel):
    mensagens: List[Dict[str, Any]]
    consolidar: bool = True


# --- Git/Temporal Models ---

class GitInitRequest(BaseModel):
    pass  # No parameters needed


class GitCommitRequest(BaseModel):
    message: str = Field(..., pattern=r"\S")
    autor: str = "api"
    arquivos: Optional[List[str]] = None


class GitBranchRequest(BaseModel):
    nome: str
    base: Optional[str] = None


class GitCheckoutRequest(BaseModel):
    ref: str
    force: bool = False


class GitMergeRequest(BaseModel):
    branch: str
    target_branch: str = "main"
    strategy: str = "auto"  # auto, ff, no_ff, squash, rebase


class GitLogRequest(BaseModel):
    autor: Optional[str] = None
    since: Optional[str] = None
    until: Optional[str] = None
    limite: int = 20


class GitDiffRequest(BaseModel):
    ref1: str
    ref2: str
    arquivo: Optional[str] = None
    semantico: bool = False


class GitTimeTravelRequest(BaseModel):
    ref: str
    acao: str = "checkout"  # checkout, restore_file, show
    arquivo: Optional[str] = None


class GitBlameRequest(BaseModel):
    arquivo: str
    ref: Optional[str] = None


class GitBisectRequest(BaseModel):
    inicio: str
    fim: str
    teste_id: str  # perfil registado (nunca comando shell arbitrário)
    timeout: float = Field(default=30.0, ge=0.1, le=300)


# --- Specialized Agents Models ---

class AgenteExecutarRequest(BaseModel):
    task_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    input: Dict[str, Any]
    dry_run: bool = True
    timeout_seg: int = Field(default=300, ge=1, le=3600)


class AgenteInfoResponse(BaseModel):
    id: str
    nome: str
    descricao: str
    capabilities: List[str]


# --- Serviços ---


@dataclass
class Servicos:
    """Componentes partilhados pelos endpoints (uma instância por aplicação)."""

    perms: Permissoes
    indexador: Indexador
    armazenamento: Armazenamento
    provider: Any
    retain: Retain
    recall: Recall
    reflect: Reflect
    cliente_llm: Optional[Any] = None
    git: Optional[GitLikeStore] = None
    # Lock apenas para operações de escrita (POST/PUT/DELETE que modificam estado).
    # Leituras (GET) não precisam de lock graças ao SQLite WAL mode.
    write_lock: Any = field(default_factory=threading.RLock)
    # Pool dedicado para tarefas longas, separado do threadpool do Starlette.
    # Assim as leituras (health, recall, git_log) nunca ficam presas atrás de
    # retain_vault/refletir/agent_execute em background.
    bg_executor: Any = field(default_factory=lambda: ThreadPoolExecutor(max_workers=1, thread_name_prefix="mnemo-bg"))
    task_manager: Any = field(default_factory=TaskManager)

    def submit_bg(
        self,
        func: Any,
        *args: Any,
        task_id: Optional[str] = None,
        tipo: str = "background",
        **kwargs: Any,
    ) -> Any:
        """Submete uma tarefa longa ao pool dedicado e regista o seu estado.

        Não usa o threadpool do Starlette, para que leituras rápidas (health,
        recall, git_log) nunca fiquem presas atrás de operações longas.
        """
        # ID gerado pelo TaskManager com UUID quando não fornecido.
        return self.task_manager.submit(
            self.bg_executor, func, *args, task_id=task_id, tipo=tipo, **kwargs
        )

    def fechar(self) -> None:
        # 1-4: impedir novas tarefas, esperar pelas ativas, marcar interrompidas.
        self.task_manager.shutdown(timeout=30.0)
        # 5: encerrar o executor só depois de nenhum worker usar ligações.
        self.bg_executor.shutdown(wait=True, cancel_futures=False)
        # 6-8: fechar recursos.
        self.indexador.fechar()
        if self.git:
            self.git.close()


def construir_servicos(
    vault: str,
    *,
    provider: Any = None,
    cliente_llm: Any = None,
    caminho_db: Optional[str] = None,
) -> Servicos:
    """Constrói todos os componentes sobre UM Indexador (uma só ligação) e UM índice vetorial.

    provider=None usa a NvidiaEmbeddings real; nos testes passa-se um FakeEmbeddings.
    caminho_db=":memory:" dá uma base em memória, partilhada por Retain e Recall.
    """
    perms = Permissoes(vault)
    indexador = Indexador(perms, caminho_db=caminho_db, check_same_thread=False)
    indexador.reindexar_tudo()
    armazenamento = Armazenamento(perms)
    provider = provider if provider is not None else NvidiaEmbeddings()

    retain, recall = montar_memoria(perms, armazenamento, indexador, provider)
    
    # GitLikeStore para versionamento temporal — usar os mesmos componentes do
    # vault configurado, senão os commits ficam vazios (armazenamento global).
    git = GitLikeStore(
        Path(vault),
        permissoes=perms,
        armazenamento=armazenamento,
        indexador=indexador,
    )
    
    # Gestor de tarefas persistente: usa a BD do vault em produção; em testes
    # com ':memory:' partilha a mesma memória via URI.
    if caminho_db == ":memory:":
        tarefas_db = None  # gestor apenas em memória (sem persistência entre processos)
    else:
        pasta_vault = Path(vault) / ".vault"
        pasta_vault.mkdir(parents=True, exist_ok=True)
        tarefas_db = str(pasta_vault / "tarefas.db")
    from mnemo.tarefas import TaskManager
    task_manager = TaskManager(db_path=tarefas_db)

    return Servicos(
        perms=perms,
        indexador=indexador,
        armazenamento=armazenamento,
        provider=provider,
        retain=retain,
        recall=recall,
        reflect=Reflect(),
        cliente_llm=cliente_llm,
        git=git,
        task_manager=task_manager,
    )


def _carregar_env(caminho: str = ".env") -> None:
    p = Path(caminho)
    if not p.is_absolute():
        p = Path(__file__).parent / p
    try:
        with open(p, encoding="utf-8-sig") as f:
            for linha in f:
                linha = linha.strip()
                if linha.startswith("export "):
                    linha = linha[7:]
                if not linha or linha.startswith("#") or "=" not in linha:
                    continue
                chave, valor = linha.split("=", 1)
                os.environ.setdefault(chave.strip(), valor.strip().strip("'\""))
    except FileNotFoundError:
        pass


def servicos_do_ambiente() -> Servicos:
    """Configuração de produção: .env, MNEMO_VAULT, API da NVIDIA.

    Sem NVIDIA_API_KEY (ou sem rede), a API arranca em modo local com
    sem embeddings: pesquisa por texto, /health e rotas git funcionam.
    As rotas de embeddings devolvem 503 com mensagem clara.
    """
    _carregar_env()
    vault = os.environ.get("MNEMO_VAULT", "vault-teste")
    try:
        cliente_llm: Optional[ClienteNVIDIA] = ClienteNVIDIA()
    except ErroModeloNVIDIA:
        cliente_llm = None

    tem_chave = bool(os.environ.get("NVIDIA_API_KEY"))
    provider: Any = None
    if tem_chave:
        try:
            provider = NvidiaEmbeddings()
            _ = provider.dim  # força descoberta da dimensão
        except ErroModeloNVIDIA as exc:
            import logging
            logging.warning("Embeddings NVIDIA indisponíveis (%s); Using modo local", exc)
            provider = None
    else:
        provider = None

    if provider is None:
        from mnemo.memoria import AutoEmbeddings
        provider = AutoEmbeddings(dim=64, forcado_local=True)

    return construir_servicos(vault, provider=provider, cliente_llm=cliente_llm)


def obter_servicos(request: Request) -> Servicos:
    servicos: Optional[Servicos] = getattr(request.app.state, "servicos", None)
    if servicos is None:
        raise HTTPException(503, "Memória não inicializada")
    return servicos


def _proposta_dict(p: Any) -> Dict[str, Any]:
    return {
        "tipo": p.tipo,
        "titulo": p.titulo,
        "texto": p.texto,
        "tags": p.tags,
        "nota_existente_id": p.nota_existente_id,
        "score_duplicado": p.score_duplicado,
        "entidade": getattr(p, "entidade", None),
        "confianca": getattr(p, "confianca", 0.0),
        "caminho": getattr(p, "caminho", ""),
    }


# --- Aplicação ---


def criar_app(servicos: Optional[Servicos] = None) -> FastAPI:
    """Cria a aplicação. Com `servicos` injetados (testes) o arranque não toca no ambiente."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        proprios = getattr(app.state, "servicos", None) is None
        if proprios:
            app.state.servicos = servicos_do_ambiente()
        try:
            yield
        finally:
            if proprios and app.state.servicos is not None:
                app.state.servicos.fechar()
                app.state.servicos = None

    app = FastAPI(
        title="Mnemo Memoria API",
        description="API para o subsistema de memória do Mnemo (Retain/Recall/Reflect)",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.servicos = servicos

    # Autenticação opcional: se MNEMO_API_TOKEN estiver definido, todas as rotas
    # exceto /health exigem o token. Sem token, só clientes locais são aceites.
    api_token = os.environ.get("MNEMO_API_TOKEN")
    permitir_remoto = os.environ.get("MNEMO_ALLOW_REMOTE") == "1"
    hosts_locais = {"127.0.0.1", "::1", "localhost", "testclient"}
    bearer = HTTPBearer(auto_error=False)

    def verificar_token(
        credenciais: Optional[HTTPAuthorizationCredentials] = Security(bearer),
    ) -> None:
        if api_token is None:
            return  # modo local sem autenticação
        if credenciais is None or credenciais.credentials != api_token:
            raise HTTPException(401, "Token de API inválido ou ausente")

    app.state.verificar_token = verificar_token

    @app.middleware("http")
    async def autenticacao(request: Request, call_next: Any) -> Any:
        if api_token is None and not permitir_remoto and request.url.path != "/health":
            cliente = request.client.host if request.client else ""
            if cliente not in hosts_locais:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Acesso remoto recusado: defina MNEMO_API_TOKEN ou MNEMO_ALLOW_REMOTE=1"},
                )
            # Um browser local também é 127.0.0.1: trava CSRF e DNS rebinding.
            nomes = [urlsplit("//" + request.headers.get("host", "")).hostname]
            if "origin" in request.headers:
                nomes.append(urlsplit(request.headers["origin"]).hostname)
            if any(n not in {"127.0.0.1", "localhost", "::1", "testserver"} for n in nomes):
                return JSONResponse(status_code=403, content={"detail": "Origem não permitida sem MNEMO_API_TOKEN"})
        if api_token is not None and request.url.path != "/health":
            hdr = request.headers.get("authorization", "")
            if not hdr.startswith("Bearer ") or not hmac.compare_digest(hdr[7:], api_token):
                return JSONResponse(status_code=401, content={"detail": "Token de API inválido ou ausente"})
        return await call_next(request)

    # Endpoints síncronos (def): o FastAPI corre-os numa threadpool, por isso chamadas
    # bloqueantes (embeddings, LLM) não param o servidor. O lock serializa o acesso ao SQLite.

    @app.get("/memoria/recall")
    def recall_endpoint(
        s: Servicos = Depends(obter_servicos),
    consulta: str = Query(..., min_length=1, description="Consulta de busca"),
    k: int = Query(8, ge=1, le=50),
    budget_tokens: int = Query(2000, ge=100, le=10000),
    tags: Optional[List[str]] = Query(None, description="Filtrar por tags (todas devem estar presentes)"),
    tipos: Optional[List[str]] = Query(None, description="Filtrar por tipo: facto, decisao, preferencia, experiencia, observacao"),
    status: Optional[List[str]] = Query(None, description="Filtrar por status: ativo, rascunho, arquivado"),
    entidade: Optional[str] = Query(None, description="Filtrar por entidade (ex: Joao, Projeto Alpha)"),
    since: Optional[str] = Query(None, description="Data ISO (ex: 2026-01-01) - so notas modificadas depois"),
    until: Optional[str] = Query(None, description="Data ISO (ex: 2026-12-31) - so notas modificadas antes"),
    peso_recencia: float = Query(0.1, ge=0, le=1, description="Peso da recencia no ranking final"),
    peso_confianca: float = Query(0.15, ge=0, le=1, description="Peso da confianca no ranking final"),
    explicar: bool = Query(False, description="Inclui breakdown do score na resposta"),
    adaptativo: bool = Query(False, description="Usa pesos adaptativos baseados em feedback historico"),
    ) -> Dict[str, Any]:
        """Busca hibrida avancada (BM25 + embeddings) com fusao RRF, filtros e ranking personalizado."""
        # Datas inválidas devem devolver 422, não ser ignoradas.
        from mnemo.memoria.recall import RecallParams
        try:
            RecallParams.from_query_params(k=k, since=since, until=until)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

        # Leitura - sem lock (SQLite WAL mode permite leituras concorrentes)
        resultados = s.recall.recall(
            consulta=consulta,
            k=k,
            budget_tokens=budget_tokens,
            tags=tags,
            tipos=tipos,
            status=status,
            entidade=entidade,
            since=since,
            until=until,
            peso_recencia=peso_recencia,
            peso_confianca=peso_confianca,
            explicar=explicar,
            adaptativo=adaptativo,
        )
        itens = [
            {
                "nota_id": r.nota_id,
                "nota_caminho": r.nota_caminho,
                "nota_titulo": r.nota_titulo,
                "trecho_id": r.trecho_id,
                "trecho_ordem": r.trecho_ordem,
                "titulo_secao": r.titulo_secao,
                "texto": r.texto,
                "score": r.score,
                "origem": r.origem,
                "citacao": r.citacao,
                "modo": r.modo,
            }
            for r in resultados
        ]
        modo = itens[0]["modo"] if itens else "vazio"
        return {"resultados": itens, "modo": modo}

    @app.get("/memoria/recall/vetorial")
    def recall_vetorial_endpoint(
        s: Servicos = Depends(obter_servicos),
        consulta: str = Query(..., min_length=1, description="Consulta de busca"),
        k: int = Query(8, ge=1, le=50),
        budget_tokens: int = Query(2000, ge=100, le=10000),
        tags: Optional[List[str]] = Query(None, description="Filtrar por tags (todas devem estar presentes)"),
        tipos: Optional[List[str]] = Query(None, description="Filtrar por tipo: facto, decisao, preferencia, experiencia, observacao"),
        status: Optional[List[str]] = Query(None, description="Filtrar por status: ativo, rascunho, arquivado"),
        entidade: Optional[str] = Query(None, description="Filtrar por entidade (ex: Joao, Projeto Alpha)"),
        since: Optional[str] = Query(None, description="Data ISO (ex: 2026-01-01) - so notas modificadas depois"),
        until: Optional[str] = Query(None, description="Data ISO (ex: 2026-12-31) - so notas modificadas antes"),
        explicar: bool = Query(False, description="Inclui breakdown do score na resposta"),
    ) -> Dict[str, Any]:
        """Busca APENAS semântica (embeddings + cosseno), sem BM25/RRF.
        
        Útil para consultas conceituais onde palavras-chave falham.
        """
        # Leitura - sem lock (SQLite WAL mode permite leituras concorrentes)
        resultados = s.recall.recall_vetorial(
            consulta=consulta,
            k=k,
            budget_tokens=budget_tokens,
            tags=tags,
            tipos=tipos,
            status=status,
            entidade=entidade,
            since=since,
            until=until,
            explicar=explicar,
        )
        itens = [
            {
                "nota_id": r.nota_id,
                "nota_caminho": r.nota_caminho,
                "nota_titulo": r.nota_titulo,
                "trecho_id": r.trecho_id,
                "trecho_ordem": r.trecho_ordem,
                "titulo_secao": r.titulo_secao,
                "texto": r.texto,
                "score": r.score,
                "origem": r.origem,
                "citacao": r.citacao,
                "modo": r.modo,
            }
            for r in resultados
        ]
        modo = itens[0]["modo"] if itens else "semantica"
        return {"resultados": itens, "modo": modo}

    @app.get("/memoria/timeline")
    def timeline_endpoint(
        s: Servicos = Depends(obter_servicos),
        granularidade: str = Query("day", pattern="^(day|week|month)$", description="Granularidade: day, week, month"),
        since: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}", description="Data ISO inicial (ex: 2026-01-01)"),
        until: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}", description="Data ISO final (ex: 2026-12-31)"),
        entidade: Optional[str] = Query(None, description="Filtrar por entidade (ex: Joao, Projeto Alpha)"),
        tipo: Optional[str] = Query(None, description="Filtrar por tipo: facto, decisao, preferencia, experiencia, observacao"),
        top_k_topicos: int = Query(5, ge=1, le=20, description="Quantos tópicos principais por bucket"),
    ) -> Dict[str, Any]:
        """Agrega memórias em linha do tempo por período (day/week/month)."""
        # Leitura - sem lock (SQLite WAL mode permite leituras concorrentes)
        resultado = s.recall.timeline(
            granularidade=granularidade,
            since=since,
            until=until,
            entidade=entidade,
            tipo=tipo,
            top_k_topicos=top_k_topicos,
        )
        return resultado

    @app.post("/memoria/feedback")
    def feedback_endpoint(
        feedback: Dict[str, Any], s: Servicos = Depends(obter_servicos)
    ) -> Dict[str, Any]:
        """Registra feedback do usuario para adaptacao de pesos."""
        from mnemo.memoria.adaptive import get_adaptive_weights, FeedbackRequest
        adaptive = get_adaptive_weights()

        # feedback esperado: {"query": "...", "resultado_idx": 0, "acao": "click|read|cite|skip", "util": 1-5, "tempo_leitura": 30.0}
        fb = FeedbackRequest(
            query=feedback.get("query", ""),
            resultado_idx=feedback.get("resultado_idx", 0),
            acao=feedback.get("acao", "click"),
            util=feedback.get("util"),
            tempo_leitura=feedback.get("tempo_leitura", 0.0),
        )

        # Escrita nos pesos adaptativos - usa write_lock
        with s.write_lock:
            adaptive.record_feedback(fb)
        return {"status": "ok"}



    @app.post("/memoria/retain/vault")
    def retain_vault(
        s: Servicos = Depends(obter_servicos), 
        reparar: bool = Query(False),
        sync: bool = Query(True, description="Executar sincronamente (padrão: true para compatibilidade)"),
        background_tasks: BackgroundTasks = BackgroundTasks()
    ) -> Dict[str, Any]:
        """Sincroniza o vault. Use sync=false para executar em background."""
        
        def _retain_vault_bg():
            with s.write_lock:
                rel = s.retain.retain_vault(reparar=reparar)
            return {
                "novas": rel.novas,
                "atualizadas": rel.atualizadas,
                "inalteradas": rel.inalteradas,
                "removidas": rel.removidas,
                "trechos_novos": rel.trechos_novos,
                "trechos_atualizados": rel.trechos_atualizados,
                "embeddings_novos": rel.embeddings_novos,
                "embeddings_pendentes": rel.embeddings_pendentes,
                "erros": rel.erros,
            }
        
        if not sync:
            task_id = str(uuid4())
            s.submit_bg(_retain_vault_bg, task_id=task_id, tipo="retain_vault")
            return {"status": "started", "task_id": task_id, "message": "Retain vault iniciado em background"}
        
        # Modo síncrono (para compatibilidade com testes)
        with s.write_lock:
            rel = s.retain.retain_vault(reparar=reparar)
        return {
            "novas": rel.novas,
            "atualizadas": rel.atualizadas,
            "inalteradas": rel.inalteradas,
            "removidas": rel.removidas,
            "trechos_novos": rel.trechos_novos,
            "trechos_atualizados": rel.trechos_atualizados,
            "embeddings_novos": rel.embeddings_novos,
            "embeddings_pendentes": rel.embeddings_pendentes,
            "erros": rel.erros,
        }

    @app.post("/memoria/retain/conversa")
    def retain_conversa(
        pedido: RetainConversaRequest, 
        s: Servicos = Depends(obter_servicos),
        sync: bool = Query(True, description="Executar sincronamente (padrão: true para compatibilidade)"),
        background_tasks: BackgroundTasks = BackgroundTasks()
    ) -> List[Dict[str, Any]]:
        """Extrai memórias de uma conversa via LLM; grava-as como rascunhos. Use sync=false para background."""
        if s.cliente_llm is None:
            raise HTTPException(503, "LLM não configurado (falta NVIDIA_API_KEY?)")
        
        def _retain_conversa_bg():
            with s.write_lock:
                propostas = s.retain.retain_conversa(pedido.mensagens, s.cliente_llm)
            return [_proposta_dict(p) for p in propostas]
        
        if not sync:
            task_id = str(uuid4())
            s.submit_bg(_retain_conversa_bg, task_id=task_id, tipo="retain_conversa")
            return [{"status": "started", "task_id": task_id, "message": "Extração de memórias iniciada em background"}]
        
        # Modo síncrono (para compatibilidade com testes)
        with s.write_lock:
            propostas = s.retain.retain_conversa(pedido.mensagens, s.cliente_llm)
        return [_proposta_dict(p) for p in propostas]

    @app.post("/memoria/refletir")
    def refletir(
        pedido: ReflectRequest, 
        s: Servicos = Depends(obter_servicos),
        sync: bool = Query(True, description="Executar sincronamente (padrão: true para compatibilidade)"),
        background_tasks: BackgroundTasks = BackgroundTasks()
    ) -> List[Dict[str, Any]]:
        """Consolida observações/opiniões por entidade. Use sync=false para background."""
        if s.cliente_llm is None:
            raise HTTPException(503, "LLM não configurado (falta NVIDIA_API_KEY?)")
        
        def _refletir_bg():
            with s.write_lock:
                propostas = s.retain.refletir_conversa(pedido.mensagens, s.cliente_llm, consolidar=pedido.consolidar)
            return [_proposta_dict(p) for p in propostas]
        
        if not sync:
            task_id = str(uuid4())
            s.submit_bg(_refletir_bg, task_id=task_id, tipo="refletir")
            return [{"status": "started", "task_id": task_id, "message": "Reflexão iniciada em background"}]
        
        # Modo síncrono (para compatibilidade com testes)
        with s.write_lock:
            propostas = s.retain.refletir_conversa(pedido.mensagens, s.cliente_llm, consolidar=pedido.consolidar)
        return [_proposta_dict(p) for p in propostas]

    @app.post("/memoria/confirmar")
    def confirmar_rascunhos(
        caminhos: List[str], 
        s: Servicos = Depends(obter_servicos)
    ) -> Dict[str, Any]:
        """Confirma rascunhos pendentes, mudando status para 'ativo'."""
        if s.retain is None:
            raise HTTPException(503, "Memória não inicializada")
        for caminho in caminhos:
            try:
                s.perms.verificar(caminho)
            except Exception as exc:
                raise HTTPException(400, f"Caminho inválido '{caminho}': {exc}")
        # Escrita rápida - usa write_lock e os serviços já inicializados
        # (o vault é configurado por MNEMO_VAULT; nunca usar path fixo)
        with s.write_lock:
            return s.retain.confirmar_rascunhos(caminhos)

    @app.post("/memoria/rejeitar")
    def rejeitar_rascunhos(
        caminhos: List[str], s: Servicos = Depends(obter_servicos)
    ) -> Dict[str, Any]:
        """Rejeita (apaga) rascunhos pendentes."""
        if s.retain is None:
            raise HTTPException(503, "Memória não inicializada")
        for caminho in caminhos:
            try:
                s.perms.verificar(caminho)
            except Exception as exc:
                raise HTTPException(400, f"Caminho inválido '{caminho}': {exc}")
        # Escrita rápida - usa write_lock e os serviços já inicializados
        # (o vault é configurado por MNEMO_VAULT; nunca usar path fixo)
        with s.write_lock:
            return s.retain.rejeitar_rascunhos(caminhos)

    @app.get("/memoria/stats")
    def stats(s: Servicos = Depends(obter_servicos)) -> Dict[str, int]:
        """Estatísticas coerentes: todas as contagens no mesmo snapshot."""
        # A transação de leitura mantém o lock durante as três contagens,
        # evitando combinar valores de momentos diferentes.
        with s.indexador.transaction() as con:
            return {
                "total_notas": con.execute("SELECT COUNT(*) FROM notas").fetchone()[0],
                "total_trechos": con.execute("SELECT COUNT(*) FROM trechos").fetchone()[0],
                "total_vetores": con.execute(
                    "SELECT COUNT(*) FROM vetores WHERE modelo = ? AND dim = ?",
                    (s.provider.modelo, s.provider.dim),
                ).fetchone()[0],
            }

    @app.post("/memoria/limpar")
    def limpar_memoria(
        s: Servicos = Depends(obter_servicos),
        confirm: bool = Query(False, description="Confirmação explícita necessária"),
    ) -> Dict[str, Any]:
        """Limpa vetores, trechos, FTS por trechos e as notas memoria/ do índice."""
        if not confirm:
            raise HTTPException(422, "Operação destrutiva: envie ?confirm=true para confirmar")
        # Uma única transação atómica cobre todas as tabelas relacionadas.
        try:
            with s.indexador.transaction() as con:
                con.execute("DELETE FROM vetores")
                con.execute("DELETE FROM trechos_fts")
                con.execute("DELETE FROM trechos")
                con.execute("DELETE FROM notas WHERE caminho LIKE 'memoria/%'")
                # Sem isto, o próximo retain veria as notas como "inalteradas".
                con.execute("UPDATE notas SET trechos_md5 = NULL")
                # meta_set não faz commit: mantém tudo na mesma transação.
                from mnemo.memoria.esquema import meta_get, meta_set
                versao = int(meta_get(con, "versao_vetores") or "0") + 1
                meta_set(con, "versao_vetores", str(versao))
        except Exception as e:
            raise HTTPException(500, f"Erro ao limpar memória: {e}")
        # O índice vetorial em memória é reposto depois do commit.
        s.retain._indice_vetorial.invalidar()
        s.retain._indice_carregado = False
        return {"sucesso": True, "mensagem": "Memória limpa completamente"}

    @app.get("/health")
    def health(request: Request) -> Dict[str, Any]:
        return {
            "status": "ok",
            "memoria_inicializada": getattr(request.app.state, "servicos", None) is not None,
        }

    # ==================== GIT / TEMPORAL ENDPOINTS ====================

    @app.post("/memoria/git/init")
    def git_init(s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Inicializa o repositório GitLikeStore (cria commit inicial se não existir)."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        # Escrita - usa write_lock
        with s.write_lock:
            commit_id = s.git.init()
        return {"status": "initialized", "commit_id": commit_id}

    @app.post("/memoria/git/commit")
    def git_commit(pedido: GitCommitRequest, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Cria um novo commit com o estado atual do vault."""
        if pedido.arquivos is not None:
            raise HTTPException(
                422, "Commits parciais (campo 'arquivos') ainda não implementados"
            )
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        # Escrita - usa write_lock
        with s.write_lock:
            commit_id = s.git.commit(pedido.message, pedido.autor)
        return {"status": "committed", "commit_id": commit_id}

    @app.get("/memoria/tasks")
    def listar_tasks(s: Servicos = Depends(obter_servicos), limite: int = Query(100, ge=1, le=500)) -> Dict[str, Any]:
        """Lista tarefas recentes, no máximo limite registos."""
        return {"tasks": s.task_manager.list()[:limite]}

    @app.get("/memoria/tasks/{task_id}")
    def detalhe_task(task_id: str, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Consulta o estado/resultado de uma tarefa em background."""
        tarefa = s.task_manager.get(task_id)
        if tarefa is None:
            raise HTTPException(404, f"Tarefa não encontrada: {task_id}")
        return tarefa

    @app.get("/memoria/git/log")
    def git_log(
        s: Servicos = Depends(obter_servicos),
        autor: Optional[str] = Query(None),
        since: Optional[str] = Query(None),
        until: Optional[str] = Query(None),
        limite: int = Query(20, ge=1, le=100),
    ) -> Dict[str, Any]:
        """Lista histórico de commits com filtros opcionais."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        # Leitura - sem lock (s.git usa conexões thread-local)
        commits = s.git.log(autor=autor, since=since, until=until, limite=limite)
        return {"commits": commits}

    @app.post("/memoria/git/diff")
    def git_diff(pedido: GitDiffRequest, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Diff entre duas refs (commits, branches, tags)."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        from mnemo.temporal.diff_service import diff_semantico_entre_refs
        with s.write_lock:
            if pedido.semantico:
                arquivo = pedido.arquivo or ""
                if not arquivo:
                    raise HTTPException(
                        400, "Diff semântico requer 'arquivo' (caminho no repositório)"
                    )
                try:
                    return diff_semantico_entre_refs(
                        s.git, pedido.ref1, pedido.ref2, arquivo
                    )
                except ValueError as exc:
                    raise HTTPException(404, str(exc))
            try:
                alteracoes = s.git.diff(pedido.ref1, pedido.ref2)
            except ValueError as exc:
                raise HTTPException(400, str(exc))
        return {"ref1": pedido.ref1, "ref2": pedido.ref2, "files": alteracoes}

    @app.post("/memoria/git/branch")
    def git_branch(pedido: GitBranchRequest, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Cria uma nova branch."""
        nome = pedido.nome
        if (
            not nome
            or ".." in nome
            or nome.startswith("/")
            or nome.endswith("/")
            or "/" in nome and nome.startswith("refs/")
            or any(c.isspace() or ord(c) < 32 for c in nome)
            or "\\" in nome
        ):
            raise HTTPException(422, f"Nome de branch inválido: {nome!r}")
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        # Escrita - usa write_lock
        with s.write_lock:
            s.git.branch(pedido.nome, pedido.base)
        return {"status": "created", "branch": pedido.nome, "base": pedido.base}

    @app.post("/memoria/git/checkout")
    def git_checkout(pedido: GitCheckoutRequest, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Faz checkout de uma branch, commit ou tag."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        # Escrita - usa write_lock (muda estado do HEAD)
        with s.write_lock:
            try:
                sucesso = s.git.checkout(pedido.ref, force=pedido.force)
            except ValueError as exc:
                raise HTTPException(409, str(exc))
        if not sucesso:
            raise HTTPException(404, f"Ref não encontrada: {pedido.ref}")
        return {"status": "checked_out", "ref": pedido.ref, "estado": s.git.head_state()}

    @app.post("/memoria/git/merge")
    def git_merge(pedido: GitMergeRequest, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Merge de uma branch na branch atual."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        # Escrita - usa write_lock; argumentos nomeados (strategy NÃO é target).
        with s.write_lock:
            try:
                resultado = s.git.merge(
                    source_branch=pedido.branch,
                    target_branch=pedido.target_branch,
                    strategy=pedido.strategy,
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc))
        if resultado.get("status") == "conflict":
            raise HTTPException(409, resultado)
        if resultado.get("commit_id") is None and resultado.get("status") not in {"up_to_date"}:
            raise HTTPException(500, resultado)
        return resultado

    @app.post("/memoria/git/rebase")
    def git_rebase(pedido: GitMergeRequest, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Rebase da branch atual sobre outra."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        # Escrita - usa write_lock; rebase é operação própria (não merge falso).
        from mnemo.temporal import BranchManager
        with s.write_lock:
            bm = BranchManager(s.git)
            sucesso = bm.rebase(pedido.branch, pedido.target_branch)
        if not sucesso:
            raise HTTPException(409, "Rebase falhou (branch inválida ou sem ancestral comum)")
        return {
            "status": "rebased",
            "branch": pedido.branch,
            "onto": pedido.target_branch,
            "commit_id": s.git.resolve_ref(pedido.branch),
        }

    @app.post("/memoria/git/time-travel")
    def git_time_travel(pedido: GitTimeTravelRequest, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Time-travel: checkout, restore_file ou show de um commit anterior."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        from mnemo.temporal import TimeTravel
        # checkout e restore_file são escritas - usa write_lock
        # show é leitura - sem lock
        if pedido.acao == "show":
            tt = TimeTravel(s.git)
            commit = tt._show_commit(pedido.ref)
            if not commit or "erro" in commit:
                raise HTTPException(404, f"Ref não encontrada: {pedido.ref}")
            return {"commit": commit}
        
        # checkout e restore_file são escritas - usa write_lock
        with s.write_lock:
            tt = TimeTravel(s.git)
            if pedido.acao == "checkout":
                if not tt.checkout(pedido.ref):
                    raise HTTPException(404, f"Ref não encontrada: {pedido.ref}")
                return {"status": "time_traveled", "ref": pedido.ref, "estado": s.git.head_state()}
            elif pedido.acao == "restore_file":
                if not pedido.arquivo:
                    raise HTTPException(400, "arquivo obrigatório para restore_file")
                if not tt.restore_file(pedido.arquivo, pedido.ref):
                    raise HTTPException(404, "Ficheiro não restaurado (ref ou caminho inválido)")
                return {"status": "restored", "arquivo": pedido.arquivo, "from_ref": pedido.ref}
            else:
                raise HTTPException(400, f"Ação desconhecida: {pedido.acao}")

    @app.post("/memoria/git/blame")
    def git_blame(pedido: GitBlameRequest, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Anotação por linha (blame) de um arquivo."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        from mnemo.temporal import TimeTravel
        # Leitura - sem lock (s.git usa conexões thread-local)
        tt = TimeTravel(s.git)
        # `ref` é opcional no pedido: sem ele (ou com null) usa-se HEAD.
        ref = pedido.ref or "HEAD"
        blame = tt.blame(pedido.arquivo, ref)
        if not blame:
            raise HTTPException(404, "Ficheiro inexistente nessa ref ou caminho inválido")
        return {"arquivo": pedido.arquivo, "ref": ref, "blame": blame}

    @app.post("/memoria/git/bisect")
    def git_bisect(pedido: GitBisectRequest, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Busca binária para encontrar commit que introduziu regressão."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        from mnemo.temporal import TimeTravel
        # Leitura - sem lock (s.git usa conexões thread-local)
        tt = TimeTravel(s.git)
        try:
            commit = tt.bisect(
                pedido.inicio, pedido.fim, pedido.teste_id, timeout=pedido.timeout
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        except TimeoutError:
            raise HTTPException(408, "Teste de bisect excedeu o timeout")
        return {"commit_causador": commit}

    @app.get("/memoria/git/branches")
    def git_branches(s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Lista todas as branches."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        from mnemo.temporal import BranchManager
        # Leitura - sem lock (s.git usa conexões thread-local)
        bm = BranchManager(s.git)
        branches = bm.list_branches()
        return {"branches": branches}

    @app.delete("/memoria/git/branch/{nome}")
    def git_delete_branch(nome: str, force: bool = Query(False), s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Deleta uma branch."""
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        from mnemo.temporal import BranchManager
        # Escrita - usa write_lock
        with s.write_lock:
            bm = BranchManager(s.git)
            sucesso = bm.delete_branch(nome, force)
            if not sucesso:
                if s.git.active_branch() == nome:
                    raise HTTPException(409, f"Não é possível eliminar a branch activa '{nome}'")
                raise HTTPException(404, f"Branch não encontrada: {nome}")
        return {"status": "deleted", "branch": nome}

    # ==================== AGENTES ESPECIALIZADOS (F15) ====================

    @app.get("/memoria/agentes/especializados")
    def listar_agentes_especializados_endpoint(s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Lista todos os agentes especializados disponíveis."""
        agentes = _listar_agentes_especializados()
        return {"agentes": agentes}

    @app.get("/memoria/agentes/especializados/{agent_id}")
    def info_agente_especializado(agent_id: str, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Retorna informações de um agente especializado específico."""
        info = get_agente_info(agent_id)
        if info is None:
            raise HTTPException(404, f"Agente não encontrado: {agent_id}")
        return info

    @app.post("/memoria/agentes/especializados/{agent_id}/executar")
    def executar_agente_especializado(
        agent_id: str,
        pedido: AgenteExecutarRequest,
        s: Servicos = Depends(obter_servicos),
        sync: bool = Query(False, description="Executar sincronamente (padrão: false = background)"),
        background_tasks: BackgroundTasks = BackgroundTasks()
    ) -> Dict[str, Any]:
        """Executa uma task em um agente especializado. Por padrão executa em background (sync=false)."""
        # Verifica se agente existe
        info = get_agente_info(agent_id)
        if info is None:
            raise HTTPException(404, f"Agente não encontrado: {agent_id}")

        # Cria agente especializado
        try:
            agent = create_specialized_agent(
                agent_id,
                s.indexador.memoria if hasattr(s.indexador, 'memoria') else None,
                recall=s.recall,
                reflect=s.reflect,
                git_store=s.git,
                indexador=s.indexador,
                cliente_llm=s.cliente_llm,
            )
        except ValueError as e:
            raise HTTPException(400, str(e))

        # Executa task
        task = AgentTask(
            id=pedido.task_id or str(uuid4()),
            agent_id=agent_id,
            input=pedido.input,
            dry_run=pedido.dry_run,
            timeout_seg=pedido.timeout_seg,
        )
        task_id = task.id

        # Modo assíncrono (padrão: background)
        if not sync:

            # Regista a execução ANTES de a iniciar: assim uma falha antes do
            # resultado também fica persistida como 'failed' (não UPDATE de linha
            # inexistente).
            with s.write_lock:
                try:
                    s.git._get_connection().execute(
                        """INSERT INTO agente_especializado_execucoes
                           (agente_id, task_id, input, output, findings, metricas, status, erro, tempo_ms, dry_run, criado_em)
                           VALUES (?, ?, ?, ?, ?, ?, 'running', NULL, 0, ?, CURRENT_TIMESTAMP)""",
                        (agent_id, task_id, json.dumps(pedido.input),
                         json.dumps({}), json.dumps([]), json.dumps({}), pedido.dry_run)
                    )
                    s.git._get_connection().commit()
                except sqlite3.IntegrityError as exc:
                    s.git._get_connection().rollback()
                    raise HTTPException(409, f"Execução duplicada para task_id {task_id}: {exc}")

            def _execute_agent_bg():
                import asyncio
                try:
                    result = asyncio.run(asyncio.wait_for(
                        agent.execute_specialized(task),
                        timeout=pedido.timeout_seg
                    ))
                    with s.write_lock:
                        s.git._get_connection().execute(
                            """UPDATE agente_especializado_execucoes SET
                               output=?, findings=?, metricas=?, status=?, erro=?,
                               tempo_ms=?, concluido_em=CURRENT_TIMESTAMP
                               WHERE task_id=?""",
                            (json.dumps(result.output), json.dumps(result.findings),
                             json.dumps(result.metricas), result.status, result.erro,
                             result.tempo_ms, task_id)
                        )
                        s.git._get_connection().commit()
                except Exception as e:
                    with s.write_lock:
                        s.git._get_connection().execute(
                            """UPDATE agente_especializado_execucoes
                               SET status='failed', erro=?, concluido_em=CURRENT_TIMESTAMP
                               WHERE task_id=?""",
                            (str(e), task_id)
                        )
                        s.git._get_connection().commit()

            s.submit_bg(
                _execute_agent_bg,
                task_id=task_id,
                tipo=f"agent:{agent_id}",
            )
            return {"status": "started", "task_id": task_id, "message": f"Agente {agent_id} iniciado em background"}
        
        # Modo síncrono: persiste também o estado terminal no histórico.
        import asyncio
        with s.write_lock:
            existente = s.git._get_connection().execute(
                "SELECT 1 FROM agente_especializado_execucoes WHERE task_id = ?", (task_id,)
            ).fetchone()
            if existente:
                raise HTTPException(409, f"task_id já existe: {task_id}")
            s.git._get_connection().execute(
                """INSERT INTO agente_especializado_execucoes
                   (agente_id, task_id, input, output, findings, metricas, status, erro, tempo_ms, dry_run, criado_em)
                   VALUES (?, ?, ?, '{}', '[]', '{}', 'running', NULL, 0, ?, CURRENT_TIMESTAMP)""",
                (agent_id, task_id, json.dumps(pedido.input), pedido.dry_run),
            )
            s.git._get_connection().commit()
        try:
            result = asyncio.run(asyncio.wait_for(
                agent.execute_specialized(task),
                timeout=pedido.timeout_seg
            ))
        except asyncio.TimeoutError:
            with s.write_lock:
                s.git._get_connection().execute("UPDATE agente_especializado_execucoes SET status='failed', erro=?, concluido_em=CURRENT_TIMESTAMP WHERE task_id=?", (f"Timeout após {pedido.timeout_seg}s", task_id))
                s.git._get_connection().commit()
            raise HTTPException(408, f"Timeout após {pedido.timeout_seg}s")
        except Exception as e:
            with s.write_lock:
                s.git._get_connection().execute("UPDATE agente_especializado_execucoes SET status='failed', erro=?, concluido_em=CURRENT_TIMESTAMP WHERE task_id=?", (str(e), task_id))
                s.git._get_connection().commit()
            raise HTTPException(500, f"Erro ao executar agente: {e}")

        with s.write_lock:
            s.git._get_connection().execute(
                """UPDATE agente_especializado_execucoes SET output=?, findings=?, metricas=?, status=?, erro=?, tempo_ms=?, concluido_em=CURRENT_TIMESTAMP WHERE task_id=?""",
                (json.dumps(result.output), json.dumps(result.findings), json.dumps(result.metricas), result.status, result.erro, result.tempo_ms, task_id),
            )
            s.git._get_connection().commit()

        return {
            "task_id": result.task_id,
            "agent_id": result.agent_id,
            "status": result.status,
            "output": result.output,
            "findings": result.findings,
            "metricas": result.metricas,
            "erro": result.erro,
            "tempo_ms": result.tempo_ms,
        }

    @app.get("/memoria/agentes/especializados/{agent_id}/execucoes")
    def historico_execucoes_agente(agent_id: str, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Lista histórico de execuções de um agente."""
        info = get_agente_info(agent_id)
        if info is None:
            raise HTTPException(404, f"Agente não encontrado: {agent_id}")
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")
        with s.git.read_lock if hasattr(s.git, 'read_lock') else s.write_lock:
            rows = s.git._get_connection().execute(
                """SELECT task_id, agente_id, input, output, findings, metricas, status, erro, tempo_ms, dry_run, 
                          criado_em, concluido_em
                     FROM agente_especializado_execucoes
                     WHERE agente_id = ?
                     ORDER BY criado_em DESC""",
                (agent_id,)
            ).fetchall()
        
        execucoes = [
            {
                "task_id": row[0],
                "agente_id": row[1],
                "input": json.loads(row[2]) if row[2] else {},
                "output": json.loads(row[3]) if row[3] else {},
                "findings": json.loads(row[4]) if row[4] else [],
                "metricas": json.loads(row[5]) if row[5] else {},
                "status": row[6],
                "erro": row[7],
                "tempo_ms": row[8],
                "dry_run": bool(row[9]),
                "criado_em": row[10],
                "concluido_em": row[11],
            }
            for row in rows
        ]
        return {"agente_id": agent_id, "execucoes": execucoes}

    @app.get("/memoria/agentes/especializados/{agent_id}/execucoes/{exec_id}")
    def detalhes_execucao_agente(agent_id: str, exec_id: str, s: Servicos = Depends(obter_servicos)) -> Dict[str, Any]:
        """Detalhes de uma execução específica."""
        info = get_agente_info(agent_id)
        if info is None:
            raise HTTPException(404, f"Agente não encontrado: {agent_id}")
        if s.git is None:
            raise HTTPException(503, "GitLikeStore não inicializado")

        row = s.git._get_connection().execute(
            """SELECT task_id, agente_id, input, output, findings, metricas, status, erro, tempo_ms, dry_run,
                      criado_em, concluido_em
               FROM agente_especializado_execucoes
               WHERE task_id = ? AND agente_id = ?""",
            (exec_id, agent_id)
        ).fetchone()
        
        if not row:
            raise HTTPException(404, f"Execução não encontrada: {exec_id}")
        
        return {
            "task_id": row[0],
            "agente_id": row[1],
            "input": json.loads(row[2]) if row[2] else {},
            "output": json.loads(row[3]) if row[3] else {},
            "findings": json.loads(row[4]) if row[4] else [],
            "metricas": json.loads(row[5]) if row[5] else {},
            "status": row[6],
            "erro": row[7],
            "tempo_ms": row[8],
            "dry_run": bool(row[9]),
            "criado_em": row[10],
            "concluido_em": row[11],
        }

    return app


# Instância para `uvicorn api_memoria:app`. Os serviços só são construídos no arranque
# (lifespan), nunca ao importar o módulo.
# Load .env before criar_app captures the authentication policy. Uvicorn imports
# this module directly, so relying on the __main__ entry point is too late.
_carregar_env()
app = criar_app()


def main() -> None:
    import uvicorn

    # 127.0.0.1 por omissão: a API dá acesso às notas e não tem autenticação por defeito.
    host = os.environ.get("MNEMO_HOST", "127.0.0.1")
    if host not in {"127.0.0.1", "localhost", "::1"}:
        if not os.environ.get("MNEMO_API_TOKEN"):
            import logging
            logging.warning(
                "MNEMO_HOST=%s expõe a API à rede sem MNEMO_API_TOKEN. "
                "Configure MNEMO_API_TOKEN antes de expor o serviço.", host
            )
    uvicorn.run(
        app,
        host=host,
        port=int(os.environ.get("MNEMO_PORT", "8000")),
    )


if __name__ == "__main__":
    main()
