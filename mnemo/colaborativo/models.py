"""Modelos de dados para Memória Colaborativa (F13)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from uuid import uuid4

from mnemo.memoria.modelos import Resultado


class Papel(str, Enum):
    """Papéis de permissão no workspace."""
    ADMIN = "admin"      # CRUD tudo, gerencia membros, config
    WRITER = "writer"    # Cria/edita notas, executa agentes
    READER = "reader"    # Lê tudo, não edita
    VIEWER = "viewer"    # Apenas visualiza (sem busca semântica)


@dataclass
class WorkspaceConfig:
    """Configuração do workspace."""
    sincronizacao_automatica: bool = True
    resolver_conflitos_automatico: bool = False
    retentao_historico_dias: int = 90
    max_conflitos_pendentes: int = 100


@dataclass
class Workspace:
    """Workspace (tenant) para isolamento multi-tenant."""
    id: str = field(default_factory=lambda: str(uuid4()))
    slug: str = ""
    nome: str = ""
    criado_por: str = ""
    criado_em: datetime = field(default_factory=datetime.now)
    configuracao: WorkspaceConfig = field(default_factory=WorkspaceConfig)


@dataclass
class MembroWorkspace:
    """Membro de um workspace com papel definido."""
    workspace_id: str
    user_id: str
    papel: Papel
    adicionado_em: datetime = field(default_factory=datetime.now)
    adicionado_por: str = ""


@dataclass
class WorkspaceSyncConfig:
    """Configuração de sincronização do workspace."""
    sincronizacao_automatica: bool = True
    resolver_conflitos_automatico: bool = False
    retentao_historico_dias: int = 90
    max_conflitos_pendentes: int = 100


@dataclass
class ClienteSync:
    """Estado de sincronização de um cliente."""
    client_id: str
    workspace_id: str
    ultima_versao: int = 0
    ultimo_sync: Optional[datetime] = None
    mudancas_pendentes: List[Dict[str, Any]] = field(default_factory=list)
    conflitos_pendentes: List[str] = field(default_factory=list)


@dataclass
class ConflitoPendente:
    """Conflito pendente de resolução humana."""
    id: Optional[int] = None
    workspace_id: str = ""
    nota_id: str = ""
    versao_servidor: int = 0
    versao_cliente: int = 0
    diff: str = ""
    conteudo_servidor: str = ""
    conteudo_cliente: str = ""
    status: str = "pendente"  # 'pendente', 'resolvido', 'ignorado'
    resolvido_por: Optional[str] = None
    resolvido_em: Optional[datetime] = None
    criado_em: datetime = field(default_factory=datetime.now)


@dataclass
class SyncHistorico:
    """Histórico de sincronizações."""
    id: Optional[int] = None
    client_id: str = ""
    workspace_id: str = ""
    versao_anterior: int = 0
    versao_nova: int = 0
    mudancas_aplicadas: int = 0
    conflitos_resolvidos: int = 0
    duracao_ms: int = 0
    status: str = "ok"  # 'ok', 'conflict', 'error'
    criado_em: datetime = field(default_factory=datetime.now)


@dataclass
class MudancaSync:
    """Uma mudança individual no sync."""
    tipo: str  # 'upsert', 'delete'
    nota_id: str
    versao: int
    conteudo: Optional[str] = None
    vetor: Optional[List[float]] = None


@dataclass
class SyncRequest:
    """Requisição de sincronização do cliente."""
    client_id: str
    workspace_id: str
    ultima_versao: int
    mudancas: List[MudancaSync]


@dataclass
class SyncResponse:
    """Resposta de sincronização."""
    status: str  # 'synced', 'conflict'
    versao_servidor: int
    conflitos: List[Dict[str, Any]]
    ack: List[str]


@dataclass
class ConflictResolution:
    """Resolução de um conflito."""
    conflito_id: int
    estrategia: str  # 'merge', 'server', 'client', 'manual'
    conteudo_resolvido: Optional[str] = None


from uuid import uuid4
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional
from enum import Enum
import uuid