"""BranchManager - coordena branches e merges sobre o GitLikeStore.

O motor de versionamento é o GitLikeStore; este módulo disponibiliza uma
interface de coordenação e converte resultados para contratos estáveis.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum
import json

from mnemo.temporal.git_like import GitLikeStore


class MergeStrategy(Enum):
    """Estratégias de merge."""
    AUTO = "auto"              # Tenta fast-forward, senão merge
    FAST_FORWARD = "ff"        # Apenas fast-forward
    NO_FF = "no_ff"            # Sempre cria merge commit
    SQUASH = "squash"          # Squash commits
    REBASE = "rebase"          # Rebase em vez de merge

    @staticmethod
    def three_way_merge(base: str, ours: str, theirs: str) -> Tuple[bool, str]:
        """Merge de três vias linha a linha (compatibilidade).

        Para merges de snapshots completos usar GitLikeStore.three_way_merge_files.
        """
        import difflib
        base_lines = base.splitlines(keepends=True)
        ours_lines = ours.splitlines(keepends=True)
        theirs_lines = theirs.splitlines(keepends=True)
        # Deteta alterações incompatíveis nas mesmas linhas.
        matcher_base_ours = difflib.SequenceMatcher(None, base_lines, ours_lines)
        matcher_base_theirs = difflib.SequenceMatcher(None, base_lines, theirs_lines)
        alterados_ours = {
            i for tag, i1, i2, j1, j2 in matcher_base_ours.get_opcodes() if tag != "equal"
            for i in range(i1, i2)
        }
        alterados_theirs = {
            i for tag, i1, i2, j1, j2 in matcher_base_theirs.get_opcodes() if tag != "equal"
            for i in range(i1, i2)
        }
        conflito = alterados_ours & alterados_theirs
        if conflito:
            return False, "Conflito: ambas as versões alteraram as mesmas linhas"
        # Sem conflito: aplicar alterações de theirs sobre ours.
        # mapeia índices de base -> índices de ours
        resultado_linhas = list(ours_lines)
        deslocamento = 0
        for tag, i1, i2, j1, j2 in matcher_base_theirs.get_opcodes():
            if tag == "equal":
                continue
            # i1:i2 de base foi substituído por theirs[j1:j2]
            inicio = i1 + deslocamento
            resultado_linhas[inicio:i1 + deslocamento + (i2 - i1)] = theirs_lines[j1:j2]
            deslocamento += (j2 - j1) - (i2 - i1)
        return True, "".join(resultado_linhas)


@dataclass
class MergeResult:
    """Resultado de um merge."""
    sucesso: bool
    commit_id: Optional[str] = None
    conflitos: Optional[List[Dict[str, Any]]] = field(default_factory=list)
    fast_forward: bool = False
    mensagem: str = ""


class BranchManager:
    """Gere branches e merges usando o GitLikeStore como motor."""

    def __init__(self, store: GitLikeStore) -> None:
        self.store = store

    def create_branch(self, nome: str, base: Optional[str] = None) -> str:
        return self.store.branch(nome, base)

    def list_branches(self) -> List[Dict[str, Any]]:
        """Lista refs/heads/* com o commit apontado."""
        rows = self.store._get_connection().execute(
            "SELECT name, commit_id FROM refs WHERE name LIKE 'refs/heads/%' ORDER BY name"
        ).fetchall()
        return [
            {
                "nome": row[0][len("refs/heads/"):],
                "ref": row[0],
                "commit_id": row[1],
                "ativa": row[0] == f"refs/heads/{self.store.active_branch()}",
            }
            for row in rows
        ]

    def delete_branch(self, nome: str, force: bool = False) -> bool:
        """Remove refs/heads/<nome>, protegendo a branch ativa e 'main'."""
        if nome in {"main", "master"} and not force:
            return False
        if self.store.active_branch() == nome:
            return False
        cur = self.store._get_connection().execute(
            "DELETE FROM refs WHERE name = ?", (f"refs/heads/{nome}",)
        )
        self.store._get_connection().commit()
        return cur.rowcount > 0

    def merge(
        self,
        source: str,
        target: str = "main",
        strategy: MergeStrategy = MergeStrategy.AUTO,
    ) -> MergeResult:
        """Merge de source em target via GitLikeStore."""
        resultado = self.store.merge(source, target, strategy.value)
        status = resultado.get("status")
        return MergeResult(
            sucesso=status in {"merged", "merged_ff", "up_to_date"},
            commit_id=resultado.get("commit_id"),
            conflitos=resultado.get("conflitos", []),
            fast_forward=status == "merged_ff",
            mensagem=resultado.get("mensagem", status or ""),
        )

    def rebase(self, branch: str, onto: str = "main") -> bool:
        """Rebase real: reaplica commits de `branch` sobre `onto`.

        Os commits a reaplicar são os que estão em `branch` e não em `onto`.
        Reaplica cada commit aplicando o seu delta sobre a nova base,
        usando merge de três vias para combinar as alterações.
        """
        src = self.store.resolve_ref(branch)
        base = self.store.resolve_ref(onto)
        if src is None or base is None:
            return False
        ancestral = self.store._ancestral_comum(src, base)
        if ancestral is None:
            return False

        # Commits a reaplicar, do mais antigo para o mais recente.
        a_reaplicar = self._commits_entre(ancestral, src)
        novo_pai = base

        for commit_id in a_reaplicar:
            # Obtém o commit original
            row = self.store._get_connection().execute(
                "SELECT tree_hash, message, autor, metadados FROM commits WHERE id = ?",
                (commit_id,),
            ).fetchone()
            if not row:
                return False

            # Obtém o pai do commit original para calcular o delta
            pais = self.store._commit_parents(commit_id)
            if not pais:
                # Commit raiz, não pode ser reaplicado como delta
                return False
            pai_original = pais[0]

            # Calcula o delta: base=ancestral, ours=base_atual (novo_pai), theirs=commit_original
            sucesso, novos_arquivos, conflitos = self.store.three_way_merge_files(
                pai_original, novo_pai, commit_id
            )

            if not sucesso:
                return False  # Conflitos não resolvidos

            # Cria novo commit com o resultado do merge
            tree_hash = self.store._gravar_snapshot(novos_arquivos)
            novo_id = self.store._criar_commit(
                tree_hash=tree_hash,
                parent_ids=[novo_pai],
                message=row[1],
                autor=row[2],
                metadados=json.loads(row[3] or "{}"),
            )
            novo_pai = novo_id

        # Atualiza a branch para o novo commit
        self.store._get_connection().execute(
            "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
            (novo_pai, f"refs/heads/{branch}"),
        )
        self.store._get_connection().commit()
        if self.store.active_branch() == branch:
            self.store._set_head_branch(branch, novo_pai)
            self.store._restaurar_tree(novo_pai, src)
        return True

    def _commits_entre(self, ancestral: str, ponta: str) -> List[str]:
        """Commits de `ponta` até `ancestral` (exclusive), do antigo ao novo."""
        cadeia: List[str] = []
        atual = ponta
        while atual and atual != ancestral:
            cadeia.append(atual)
            pais = self.store._commit_parents(atual)
            atual = pais[0] if pais else ""
        return list(reversed(cadeia))

    def cherry_pick(self, commits: List[str], target: str = "main") -> List[str]:
        """Aplica alterações de commits selecionados em `target`.

        Para cada commit, calcula o delta (diff) em relação ao seu pai
        e aplica-o sobre a branch de destino usando merge de três vias.
        """
        resultado: List[str] = []
        pai = self.store.resolve_ref(target)
        if pai is None:
            return resultado

        for ref in commits:
            commit_id = self.store.resolve_ref(ref)
            if commit_id is None:
                continue

            # Obtém o commit original
            row = self.store._get_connection().execute(
                "SELECT tree_hash, message, autor, metadados FROM commits WHERE id = ?",
                (commit_id,),
            ).fetchone()
            if not row:
                continue

            # Obtém o pai do commit original para calcular o delta
            pais = self.store._commit_parents(commit_id)
            if not pais:
                continue  # Commit raiz, não pode ser cherry-pick
            pai_original = pais[0]

            # Calcula o delta: base=pai_original, ours=pai_atual (target), theirs=commit_original
            sucesso, novos_arquivos, conflitos = self.store.three_way_merge_files(
                pai_original, pai, commit_id
            )

            if not sucesso:
                continue  # Conflitos não resolvidos, salta este commit

            # Cria novo commit com o resultado do merge
            tree_hash = self.store._gravar_snapshot(novos_arquivos)
            novo_id = self.store._criar_commit(
                tree_hash=tree_hash,
                parent_ids=[pai],
                message=row[1],
                autor=row[2],
                metadados=json.loads(row[3] or "{}"),
            )
            pai = novo_id
            resultado.append(novo_id)

        if resultado:
            self.store._get_connection().execute(
                "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
                (pai, f"refs/heads/{target}"),
            )
            self.store._get_connection().commit()
        return resultado

    def three_way_merge(
        self, base: str, ours: str, theirs: str
    ) -> Tuple[bool, str]:
        """Compatibilidade: merge de três vias de conteúdo textual."""
        return MergeStrategy.three_way_merge(base, ours, theirs)


class ConflictResolver:
    """Resolve conflitos de merge usando o motor de três vias."""

    def __init__(self, store: Optional[GitLikeStore] = None) -> None:
        self.store = store

    def resolve(
        self,
        base: str,
        ours: str,
        theirs: str,
    ) -> Tuple[bool, str]:
        """Devolve (resolvido, conteúdo). Não inventa resolução para conflitos reais."""
        sucesso, conteudo = MergeStrategy.three_way_merge(base, ours, theirs)
        return sucesso, conteudo
