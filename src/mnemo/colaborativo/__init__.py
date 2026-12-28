"""Módulo Colaborativo - Memória Compartilhada, Sync, Conflitos."""

from typing import Any, Optional

from mnemo.colaborativo.models import (
    Workspace,
    WorkspaceConfig,
    MembroWorkspace,
    Papel,
    WorkspaceSyncConfig,
    ClienteSync,
    ConflitoPendente,
    SyncHistorico,
    MudancaSync,
    SyncRequest,
    SyncResponse,
)

from mnemo.colaborativo.workspace import WorkspaceManager
from mnemo.colaborativo.sync import SyncEngine
from mnemo.colaborativo.conflicts import ConflictResolver, Conflict, Resolucao
from mnemo.colaborativo.crdt import CRDTManager, CRDTType

# Factory functions
_workspace_manager: Optional["WorkspaceManager"] = None
_sync_engine: Optional["SyncEngine"] = None
_conflict_resolver: Optional["ConflictResolver"] = None
_crdt_manager: Optional["CRDTManager"] = None


def get_workspace_manager(memoria: Any) -> "WorkspaceManager":
    """Retorna instância singleton de WorkspaceManager."""
    global _workspace_manager
    if _workspace_manager is None:
        from mnemo.colaborativo.workspace import WorkspaceManager
        _workspace_manager = WorkspaceManager(memoria)
    return _workspace_manager


def get_sync_engine(memoria: Any, crdt_type: str = "yjs") -> "SyncEngine":
    """Retorna instância singleton de SyncEngine."""
    global _sync_engine
    if _sync_engine is None:
        from mnemo.colaborativo.sync import SyncEngine
        from mnemo.colaborativo.crdt import CRDTManager
        _sync_engine = SyncEngine(
            memoria,
            crdt_type=crdt_type,
            auto_resolve_conflicts=True,
        )
    return _sync_engine


def get_conflict_resolver(memoria: Any, auto_resolve: bool = True) -> "ConflictResolver":
    """Retorna instância singleton de ConflictResolver."""
    global _conflict_resolver
    if _conflict_resolver is None:
        _conflict_resolver = ConflictResolver(auto_resolve=True)
    return _conflict_resolver


def get_crdt_manager(crdt_type: str = "yjs") -> "CRDTManager":
    """Retorna instância singleton de CRDTManager."""
    global _crdt_manager
    if _crdt_manager is None:
        _crdt_manager = CRDTManager(crdt_type=crdt_type)
    return _crdt_manager


def reset_colaborativo() -> None:
    """Reseta instâncias singleton (útil para testes)."""
    global _workspace_manager, _sync_engine, _conflict_resolver, _crdt_manager
    _workspace_manager = None
    _sync_engine = None
    _conflict_resolver = None
    _crdt_manager = None


__all__ = [
    # Models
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
    "Conflict",
    "Resolucao",
    # Managers
    "WorkspaceManager",
    "SyncEngine",
    "ConflictResolver",
    "CRDTManager",
    "CRDTType",
    # Factory functions
    "get_workspace_manager",
    "get_sync_engine",
    "get_conflict_resolver",
    "get_crdt_manager",
    "reset_colaborativo",
]
