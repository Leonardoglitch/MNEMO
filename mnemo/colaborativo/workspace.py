"""Gerenciador de Workspaces - CRUD, membros, configuração."""

from __future__ import annotations

from typing import List, Dict, Any, Optional
from datetime import datetime
from uuid import uuid4

from mnemo.colaborativo.models import (
    Workspace,
    WorkspaceConfig,
    MembroWorkspace,
    Papel,
    WorkspaceSyncConfig,
)


class WorkspaceManager:
    """Gerencia workspaces, membros e configurações."""

    def __init__(self, memoria: Any) -> None:
        self.memoria = memoria
        self.con = memoria.indexador.con

    def criar_workspace(
        self,
        slug: str,
        nome: str,
        user_id: str,
        configuracao: Optional[WorkspaceConfig] = None,
    ) -> Workspace:
        """Cria um novo workspace."""
        # Verifica se slug já existe
        existe = self.con.execute(
            "SELECT 1 FROM workspaces WHERE slug = ?", (slug,)
        ).fetchone()
        if existe:
            raise ValueError(f"Slug '{slug}' já existe")

        workspace = Workspace(
            slug=slug,
            nome=nome,
            criado_por=user_id,
            configuracao=configuracao or WorkspaceConfig(),
        )

        self.con.execute(
            """
            INSERT INTO workspaces (id, slug, nome, criado_por, criado_em, configuracao)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                workspace.id,
                workspace.slug,
                workspace.nome,
                workspace.criado_por,
                int(workspace.criado_em.timestamp() * 1_000_000_000),
                workspace.configuracao.__dict__,
            ),
        )

        # Adiciona criador como admin
        self.adicionar_membro(workspace.id, user_id, "admin", user_id)

        self.con.commit()
        return workspace

    def obter_workspace(self, workspace_id: str) -> Optional[Workspace]:
        """Obtém workspace por ID."""
        row = self.con.execute(
            "SELECT id, slug, nome, criado_por, criado_em, configuracao FROM workspaces WHERE id = ?",
            (workspace_id,),
        ).fetchone()

        if not row:
            return None

        return Workspace(
            id=row[0],
            slug=row[1],
            nome=row[2],
            criado_por=row[3],
            criado_em=datetime.fromtimestamp(row[4] / 1_000_000_000),
            configuracao=WorkspaceConfig(**row[5]) if row[5] else WorkspaceConfig(),
        )

    def listar_workspaces_usuario(self, user_id: str) -> List[Workspace]:
        """Lista workspaces onde o usuário é membro."""
        rows = self.con.execute(
            """
            SELECT w.id, w.slug, w.nome, w.criado_por, w.criado_em, w.configuracao
            FROM workspaces w
            JOIN workspace_membros m ON w.id = m.workspace_id
            WHERE m.user_id = ?
            ORDER BY w.criado_em DESC
            """,
            (user_id,),
        ).fetchall()

        workspaces = []
        for row in rows:
            workspaces.append(Workspace(
                id=row[0],
                slug=row[1],
                nome=row[2],
                criado_por=row[3],
                criado_em=datetime.fromtimestamp(row[4] / 1_000_000_000),
                configuracao=WorkspaceConfig(**row[5]) if row[5] else WorkspaceConfig(),
            ))
        return workspaces

    def adicionar_membro(
        self,
        workspace_id: str,
        user_id: str,
        papel: Papel,
        adicionado_por: str,
    ) -> None:
        """Adiciona membro ao workspace."""
        # Verifica se workspace existe
        ws = self.obter_workspace(workspace_id)
        if not ws:
            raise ValueError(f"Workspace {workspace_id} não encontrado")

        # Verifica se usuário já é membro
        existe = self.con.execute(
            "SELECT 1 FROM workspace_membros WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, user_id),
        ).fetchone()
        if existe:
            # Atualiza papel
            self.con.execute(
                "UPDATE workspace_membros SET papel = ? WHERE workspace_id = ? AND user_id = ?",
                (papel.value, workspace_id, user_id),
            )
        else:
            self.con.execute(
                """
                INSERT INTO workspace_membros (workspace_id, user_id, papel, adicionado_em, adicionado_por)
                VALUES (?, ?, ?, ?, ?)
                """,
                (workspace_id, user_id, papel.value, int(datetime.now().timestamp() * 1_000_000_000), adicionado_por),
            )
        self.con.commit()

    def remover_membro(self, workspace_id: str, user_id: str) -> bool:
        """Remove membro do workspace."""
        cursor = self.con.execute(
            "DELETE FROM workspace_membros WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, user_id),
        )
        self.con.commit()
        return cursor.rowcount > 0

    def atualizar_papel(self, workspace_id: str, user_id: str, papel: Papel) -> bool:
        """Atualiza papel do membro."""
        cursor = self.con.execute(
            "UPDATE workspace_membros SET papel = ? WHERE workspace_id = ? AND user_id = ?",
            (papel.value, workspace_id, user_id),
        )
        self.con.commit()
        return cursor.rowcount > 0

    def listar_membros(self, workspace_id: str) -> List[Dict[str, Any]]:
        """Lista membros do workspace."""
        rows = self.con.execute(
            """
            SELECT m.user_id, m.papel, m.adicionado_em, m.adicionado_por
            FROM workspace_membros m
            WHERE m.workspace_id = ?
            ORDER BY m.adicionado_em
            """,
            (workspace_id,),
        ).fetchall()

        return [
            {
                "user_id": row[0],
                "papel": row[1],
                "adicionado_em": datetime.fromtimestamp(row[2] / 1_000_000_000).isoformat(),
                "adicionado_por": row[3],
            }
            for row in rows
        ]

    def atualizar_config(self, workspace_id: str, config: WorkspaceConfig) -> None:
        """Atualiza configuração do workspace."""
        import json
        self.con.execute(
            "UPDATE workspaces SET configuracao = ? WHERE id = ?",
            (json.dumps(config.__dict__), workspace_id),
        )
        self.con.commit()

    def atualizar_sync_config(self, workspace_id: str, config: WorkspaceSyncConfig) -> None:
        """Atualiza configuração de sync do workspace."""
        import json
        self.con.execute(
            "UPDATE workspace_sync_config SET sincronizacao_automatica = ?, resolver_conflitos_automatico = ?, retentao_historico_dias = ?, max_conflitos_pendentes = ? WHERE workspace_id = ?",
            (
                config.sincronizacao_automatica,
                config.resolver_conflitos_automatico,
                config.retentao_historico_dias,
                config.max_conflitos_pendentes,
                workspace_id,
            ),
        )
        self.con.commit()

    def obter_sync_config(self, workspace_id: str) -> WorkspaceSyncConfig:
        """Obtém configuração de sync do workspace."""
        row = self.con.execute(
            "SELECT sincronizacao_automatica, resolver_conflitos_automatico, retentao_historico_dias, max_conflitos_pendentes FROM workspace_sync_config WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()

        if row:
            return WorkspaceSyncConfig(
                sincronizacao_automatica=bool(row[0]),
                resolver_conflitos_automatico=bool(row[1]),
                retentao_historico_dias=row[2],
                max_conflitos_pendentes=row[3],
            )
        return WorkspaceSyncConfig()

    def excluir_workspace(self, workspace_id: str, user_id: str) -> bool:
        """Exclui workspace (apenas admin)."""
        # Verifica se usuário é admin
        membro = self.con.execute(
            "SELECT papel FROM workspace_membros WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, user_id),
        ).fetchone()

        if not membro or membro[0] != "admin":
            raise PermissionError("Apenas admins podem excluir workspace")

        # Remove tudo relacionado
        self.con.execute("DELETE FROM workspace_membros WHERE workspace_id = ?", (workspace_id,))
        self.con.execute("DELETE FROM workspace_sync_config WHERE workspace_id = ?", (workspace_id,))
        self.con.execute("DELETE FROM workspaces WHERE id = ?", (workspace_id,))
        self.con.commit()
        return True


import json
from uuid import uuid4
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional
from enum import Enum