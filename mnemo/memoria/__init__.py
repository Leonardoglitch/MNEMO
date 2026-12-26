"""Subsistema de memória do Mnemo (Retain / Recall / Reflect).

Componentes:
- modelos: dataclasses (Trecho, Resultado, Proposta, ContextoReflect, RelatorioRetain)
- chunker: função pura para partir notas em trechos
- tokens_texto: estimativa de tokens (heurística chars/token)
- embeddings: providers (NvidiaEmbeddings, FakeEmbeddings) + cache de consultas
- vetores: IndiceVetorial (numpy, cosseno via produto interno)
- esquema: migrações, tabela meta, versionamento
- retain: sincronização vault, deteção alterações, embeddings incrementais
- recall: busca híbrida (BM25 + embeddings), RRF, diversidade, budget
- reflect: construção de contexto, verificação de citações
"""

from typing import Any

from mnemo.memoria.modelos import (
    Trecho,
    Resultado,
    Proposta,
    ContextoReflect,
    RelatorioRetain,
)
from mnemo.memoria.chunker import chunker, estimar_tokens as chunker_estimar_tokens
from mnemo.memoria.tokens_texto import estimar_tokens, calibrar_chars_por_token
from mnemo.memoria.embeddings import (
    EmbeddingProvider,
    NvidiaEmbeddings,
    FakeEmbeddings,
    AutoEmbeddings,
    ConsultaCache,
)
from mnemo.memoria.vetores import IndiceVetorial
from mnemo.memoria.esquema import (
    ESQUEMA_VERSAO,
    migrar,
    inicializar_meta,
    verificar_modelo_emb,
    definir_modelo_emb,
    incrementar_versao_vetores,
    obter_versao_vetores,
    meta_get,
    meta_set,
)
from mnemo.memoria.retain import Retain
from mnemo.memoria.recall import Recall, RecallParams
from mnemo.memoria.reflect import Reflect, verificar_citacoes
from mnemo.memoria.adaptive import (
    QueryType,
    QueryClassifier,
    AdaptiveWeights,
    FeedbackRequest,
    get_adaptive_weights,
    reset_adaptive_weights,
)
from mnemo.memoria.multimodal import (
    ModalityType,
    ExtractedContent,
    CrossModalLink,
    ContentExtractor,
    MultimodalEmbedder,
    CrossModalIndexer,
    CLIPImageEmbedder,
    CodeBERTEmbedder,
    LayoutLMEmbedder,
    ProjectionHead,
    get_multimodal_embedder,
    get_cross_modal_indexer,
    reset_multimodal,
    is_multimodal_available,
    get_supported_modalities,
)
# `colaborativo` é carregado sob demanda via __getattr__ (PEP 562) para não
# puxar as suas dependências em cada import de mnemo.memoria.
_COLABORATIVO_NOMES = frozenset({
    "Workspace", "WorkspaceConfig", "MembroWorkspace", "Papel",
    "WorkspaceSyncConfig", "ClienteSync", "ConflitoPendente",
    "SyncHistorico", "MudancaSync", "SyncRequest", "SyncResponse",
    "WorkspaceManager", "SyncEngine", "ConflictResolver", "CRDTManager",
    "get_workspace_manager", "get_sync_engine", "get_conflict_resolver",
    "get_crdt_manager", "reset_colaborativo",
})


def __getattr__(nome: str) -> Any:
    if nome in _COLABORATIVO_NOMES:
        import mnemo.colaborativo as colab
        return getattr(colab, nome)
    raise AttributeError(f"módulo 'mnemo.memoria' não tem atributo '{nome}'")


# temporal imports are lazy to avoid circular imports
# from mnemo.temporal import (
#     GitLikeStore,
#     BranchManager,
#     TimeTravel,
#     SemanticDiff,
# )

__all__ = [
    # modelos
    "Trecho",
    "Resultado",
    "Proposta",
    "ContextoReflect",
    "RelatorioRetain",
    # chunker
    "chunker",
    "chunker_estimar_tokens",
    # tokens_texto
    "estimar_tokens",
    "calibrar_chars_por_token",
    # embeddings
    "EmbeddingProvider",
    "NvidiaEmbeddings",
    "FakeEmbeddings",
    "AutoEmbeddings",
    "ConsultaCache",
    # vetores
    "IndiceVetorial",
    # esquema
    "ESQUEMA_VERSAO",
    "migrar",
    "inicializar_meta",
    "verificar_modelo_emb",
    "definir_modelo_emb",
    "incrementar_versao_vetores",
    "obter_versao_vetores",
    "meta_get",
    "meta_set",
    # retain/recall/reflect
    "Retain",
    "Recall",
    "RecallParams",
    "Reflect",
    "verificar_citacoes",
    # adaptive
    "QueryType",
    "QueryClassifier",
    "AdaptiveWeights",
    "FeedbackRequest",
    "get_adaptive_weights",
    "reset_adaptive_weights",
    # multimodal
    "ModalityType",
    "ExtractedContent",
    "CrossModalLink",
    "ContentExtractor",
    "MultimodalEmbedder",
    "CrossModalIndexer",
    "CLIPImageEmbedder",
    "CodeBERTEmbedder",
    "LayoutLMEmbedder",
    "ProjectionHead",
    "get_multimodal_embedder",
    "get_cross_modal_indexer",
    "reset_multimodal",
    "is_multimodal_available",
    "get_supported_modalities",
    # colaborativo
    "Workspace",
    "WorkspaceConfig",
    "MembroWorkspace",
    "Papel",
    "WorkspaceSyncConfig",
    "ClienteSync",
    "ConflitoPendente",
    "SyncHistorico",
    "MudancaSync",
    "SyncRequest",
    "SyncResponse",
    "WorkspaceManager",
    "SyncEngine",
    "ConflictResolver",
    "CRDTManager",
    "get_workspace_manager",
    "get_sync_engine",
    "get_conflict_resolver",
    "get_crdt_manager",
    "reset_colaborativo",
    # temporal exports available via mnemo.temporal import
    # "GitLikeStore",
    # "BranchManager",
    # "TimeTravel",
    # "SemanticDiff",
]