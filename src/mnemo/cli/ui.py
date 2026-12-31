"""Interface de utilizador do chat (rich + prompt_toolkit)."""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, List, Dict, Any, Generator, Optional, Union, Tuple, Callable

from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.status import Status
from rich.theme import Theme
from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.completion import WordCompleter, Completer, Completion
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.application import Application
from prompt_toolkit.layout import Layout, Window, HSplit, ConditionalContainer
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.styles import Style
from prompt_toolkit.document import Document
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.filters import Always, has_completions

from mnemo.config import Config
from rich.table import Table

if TYPE_CHECKING:
    from mnemo.estado import EstadoConexao, ResumoPainel
    from mnemo.modelo_nvidia import ClienteNVIDIA


def _resumir_motivo(motivo: Optional[str]) -> str:
    """Resume mensagens técnicas longas de erro numa frase curta e legível."""
    if not motivo:
        return "modo local ativo"
    if "DEGRADED" in motivo or "HTTP Error 400" in motivo:
        return "API NVIDIA degradada (HTTP 400) — modo local ativo"
    if "Falta NVIDIA_API_KEY" in motivo:
        return "NVIDIA_API_KEY não definida — modo local ativo"
    if "modo local forçado" in motivo:
        return "modo local forçado"
    texto = motivo.split("\n", 1)[0].strip()
    return (texto[:72] + "…") if len(texto) > 72 else texto


CABECALHO = re.compile(r"^## (?:🧑|🤖|🔧)? ?(?:Tu|Utilizador|User|Mnemo|Assistente|Assistant|Tool)\s*$", re.I)


class PathCompleter(Completer):
    """Completer contextual: completa paths para comandos de nota, tags para comando tag, comandos gerais caso contrário."""

    def __init__(self, vault_root: str, base_commands: List[str]) -> None:
        self.vault_root = vault_root
        self.base_commands = base_commands
        from mnemo.permissoes import Permissoes
        self.perms = Permissoes(vault_root)

    def get_completions(self, document: Document, complete_event: CompleteEvent) -> Generator[Completion, None, None]:
        text = document.text_before_cursor

        # Comandos de nota que aceitam paths
        for cmd in ["create_note", "read_note", "append_to_note", "list_files", "tag"]:
            if text.startswith(cmd + " "):
                prefix = text[len(cmd) + 1:]
                if cmd == "tag":
                    yield from self._complete_tag(prefix)
                else:
                    yield from self._complete_path(prefix)
                return

        # Completer padrão: comandos + pastas raiz
        for cmd in self.base_commands:
            if cmd.startswith(text):
                yield Completion(cmd, start_position=-len(text))
        for p in self.perms.raizes_permitidas():
            folder = str(p.relative_to(self.perms.notas)) + "/"
            if folder.startswith(text):
                yield Completion(folder, start_position=-len(text))

    def _complete_path(self, prefix: str) -> Generator[Completion, None, None]:
        """Completa caminhos relativos a notas/ dentro de pastas permitidas."""
        base = self.perms.notas

        # Se prefix tem "/", completa dentro da pasta
        if "/" in prefix:
            folder, partial = prefix.rsplit("/", 1)
            folder_path = base / folder
            if folder_path.exists() and folder_path.is_dir():
                for f in folder_path.glob(f"{partial}*.md"):
                    yield Completion(f"{folder}/{f.name}", start_position=-len(partial))
        else:
            # Senão, completa pastas permitidas
            for p in self.perms.raizes_permitidas():
                rel = str(p.relative_to(base)) + "/"
                if rel.startswith(prefix):
                    yield Completion(rel, start_position=-len(prefix))

    def _complete_tag(self, prefix: str) -> Generator[Completion, None, None]:
        """Completa tags para o comando /tag.
        
        Espera formato: <caminho> add|remove|set <tag...>
        Completa o caminho primeiro, depois as tags existentes.
        """
        parts = prefix.split()
        if len(parts) < 2:
            # Completa caminho ou ação
            if len(parts) == 1:
                # Completa caminho
                yield from self._complete_path(parts[0])
            else:
                # Completa ação (add, remove, set)
                for action in ["add", "remove", "set"]:
                    if action.startswith(parts[1]):
                        yield Completion(action, start_position=-len(parts[1]))
            return
        
        # Já tem caminho e ação, completa tags
        caminho = parts[0]
        if len(parts) == 2:
            # Apenas caminho, completa ação
            for action in ["add", "remove", "set"]:
                if action.startswith(parts[1]):
                    yield Completion(action, start_position=-len(parts[1]))
            return
        
        acao = parts[1]
        if acao not in ("add", "remove", "set"):
            return
        
        # Obtém tags existentes para autocomplete
        try:
            from mnemo.armazenamento import Armazenamento
            from mnemo.permissoes import Permissoes
            perms = Permissoes(self.vault_root)
            armazenamento = Armazenamento(perms)
            tags_existentes = armazenamento.ler_tags(caminho)
        except Exception:
            tags_existentes = []
        
        # Última palavra é o prefixo da tag a completar
        tag_prefix = parts[-1] if parts else ""
        for tag in tags_existentes:
            if tag.startswith(tag_prefix):
                yield Completion(tag, start_position=-len(tag_prefix))


CompleterType = Union[WordCompleter, PathCompleter]


class ChatUI:
    """Camada de apresentação do chat (cores, painéis, spinners, input)."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.console = Console(theme=self._build_theme())
        self._base_commands: List[str] = []
        self._completer: Optional[CompleterType] = None
        self._session: Optional[PromptSession[Any]] = None
        self._barra_texto: str = ""
        self._ultimo_welcome: Optional[
            Tuple[str, str, Optional["EstadoConexao"], Optional["ResumoPainel"]]
        ] = None
        # NÃO chama _setup_prompt_session aqui - lazy init

    @property
    def session(self) -> Optional[PromptSession[Any]]:
        """Lazy initialization do PromptSession para evitar erro em testes sem console."""
        if self._session is None:
            try:
                self._setup_prompt_session()
            except Exception:
                return None
        return self._session

    def _ensure_session(self) -> None:
        """Garante que a sessão foi criada (para métodos que precisam dela)."""
        if self._session is None:
            self._setup_prompt_session()

    # ------------------------------------------------------------------ theme
    def _build_theme(self) -> Theme:
        theme_name = self.config.get("theme", "auto")
        if theme_name == "auto":
            # detecta terminal escuro/claro via env
            import os
            dark = os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit") or \
                   os.environ.get("TERM", "").lower() in ("xterm-256color", "screen-256color")
            theme_name = "dark" if dark else "light"

        if theme_name == "dark":
            return Theme({
                "info": "cyan",
                "warning": "yellow",
                "error": "bold red",
                "success": "green",
                "muted": "dim white",
                "prompt": "bold cyan",
                "mascote.navy": "#1B4D7A",
                "mascote.blue": "#147AC2",
                "mascote.cyan": "#33CCD2",
                "mascote.light": "#20B0D0",
                "mascote.face": "#B7EFE6",
            })
        else:
            return Theme({
                "info": "blue",
                "warning": "orange3",
                "error": "bold red",
                "success": "green",
                "muted": "dim black",
                "prompt": "bold blue",
                "mascote.navy": "#0C2D50",
                "mascote.blue": "#147AC2",
                "mascote.cyan": "#33CCD2",
                "mascote.light": "#20B0D0",
                "mascote.face": "#A8E4D9",
            })

    # ------------------------------------------------------------------ prompt_toolkit
    def _setup_prompt_session(self, vault_root: Optional[str] = None) -> None:
        history_file = Path.home() / ".mnemo" / "chat_history"
        history_file.parent.mkdir(parents=True, exist_ok=True)

        # completer com comandos + pastas permitidas (será atualizado depois)
        base_commands = [
            "/salvar", "/historico", "/vault", "/modelo",
            "/limpar", "/config", "/ajuda", "/status",
            "/new", "/delete", "/historico limpar",
            "/tag", "/tags", "/memoria", "/git", "/agente",
            "/memorizar", "/confirmar", "/rejeitar", "/refletir", "/timeline",
            "/online", "/offline", "sair", "exit", "quit"
        ]
        self._base_commands = base_commands

        if self._completer is not None:
            completer = self._completer
        elif vault_root:
            completer: CompleterType = PathCompleter(vault_root, base_commands)
        else:
            completer = WordCompleter(base_commands, ignore_case=True, sentence=True)

        kb = KeyBindings()

        @kb.add("c-l")
        def _clear(event: Any) -> None:
            event.app.renderer.clear()

        @kb.add("c-c")
        def _cancel(event: Any) -> None:
            # limpa o input atual; se já estiver vazio, sai com KeyboardInterrupt
            if event.app.current_buffer.text:
                event.app.current_buffer.reset()
            else:
                event.app.exit(exception=KeyboardInterrupt())

        @kb.add("c-d")
        def _eof(event: Any) -> None:
            # EOF - sair graciosamente
            event.app.exit(result=EOFError)

        from mnemo.barra import separador_linha, suporta_barras

        encoding = "utf-8"
        try:
            import sys
            encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        except Exception:
            pass
        seta = "❯" if suporta_barras(encoding) else ">"

        console = self.console

        def _separador_dinamico() -> str:
            largura = console.width
            if not largura:
                try:
                    from prompt_toolkit.application import get_app
                    largura = get_app().output.get_size().columns
                except Exception:
                    largura = 80
            return separador_linha(max(1, largura), encoding)

        is_light = self.config.get("theme", "auto") == "light"
        cor_seta = "bold ansiblue" if is_light else "bold ansibrightcyan"

        # `message` aceita StyleAndTextTuples -> seta destacada antes do input.
        # Estilo limpo sem linhas divisórias nem sombreado: seta + input e
        # barra de estado compacta logo abaixo.
        self._session = PromptSession(
            history=FileHistory(str(Path.home() / ".mnemo" / "chat_history")),
            completer=completer,
            key_bindings=kb,
            complete_while_typing=True,
            reserve_space_for_menu=0,
            erase_when_done=True,
            message=[("class:prompt-arrow", f"{seta} ")],
            bottom_toolbar=None,
            style=Style.from_dict({
                "prompt-arrow": f"{cor_seta} bg:default",
                "prompt": "fg:default bg:default",
                # Herda o fundo real do terminal (sem #000000 forçado, sem reverse)
                "bottom-toolbar": "bg:default noreverse",
                "bottom-toolbar.text": "fg:default bg:default noreverse",
                "barra": "fg:default bg:default noreverse",
            }),
        )
        # Mantém apenas o prompt (com fundo sombreado) seguido pela barra de
        # estado, sem linhas separadoras nem VSplit(height=1) vazio.
        container = self._session.layout.container
        if isinstance(container, HSplit):
            primeiro = container.children[0]
            inner = getattr(primeiro, "content", None)
            if isinstance(inner, HSplit) and len(inner.children) >= 3:
                inner.children = list(inner.children[:2])
            espaco_menu = ConditionalContainer(
                Window(height=8),
                filter=has_completions,
            )
            if isinstance(inner, HSplit) and len(inner.children) >= 2:
                prompt_row = inner.children[1]
                # Encontra a Window do BufferControl dentro do DynamicContainer/FloatContainer
                # para impedir que ela estique verticalmente (empurrando a barra
                # de estado para baixo) e para aplicar o fundo sombreado só ao texto.
                for sub in getattr(prompt_row, "children", []):
                    get_c = getattr(sub, "get_container", None)
                    if callable(get_c):
                        try:
                            fc = get_c()
                            fc_h = getattr(fc, "content", None)
                            if isinstance(fc_h, HSplit):
                                for cc in fc_h.children:
                                    w = getattr(cc, "content", None)
                                    if isinstance(w, Window):
                                        w.dont_extend_height = Always()
                                        alvo = getattr(fc_h.children[1], "content", None)
                                        if alvo is not None and w is alvo:
                                            w.style = "class:prompt"
                                # Reserva espaço para o menu de autocomplete DENTRO
                                # do FloatContainer, mas apenas quando há sugestões.
                                fc_h.children.append(espaco_menu)
                        except Exception:
                            pass
            barra_window = Window(
                FormattedTextControl(lambda: [("class:barra", self._barra_texto)]),
                height=1,
                style="class:barra",
            )
            container.children = [primeiro, barra_window]
        self._completer = completer

    def update_completer(self, vault_root: str) -> None:
        """Atualiza auto-complete com pastas permitidas do vault (com path completion)."""
        self._completer = PathCompleter(vault_root, self._base_commands)
        if self._session is not None:
            self._session.completer = self._completer

    # ------------------------------------------------------------------ public API
    def mostrar_estado(self, estado: "EstadoConexao", detalhe: Optional[str] = None) -> None:
        """Imprime a bolinha de estado online/offline numa linha curta."""
        from mnemo.estado import formatar_estado

        linha = formatar_estado(self.console, estado)
        if detalhe:
            linha += f" [muted]({detalhe})[/muted]"
        self.console.print(linha)

    def welcome(
        self,
        vault: str,
        model: str,
        estado: Optional["EstadoConexao"] = None,
        resumo: Optional["ResumoPainel"] = None,
    ) -> None:
        from mnemo.estado import formatar_estado, glifo_estado
        from mnemo.mascote import construir_texto_mascote, suporta_meios_blocos

        self._ultimo_welcome = (vault, model, estado, resumo)
        self.console.print()
        glifo = glifo_estado(self.console)
        linhas: List[str] = []

        if estado is not None and (resumo is None or not resumo.tem_dados):
            # Painel compacto (sem dados de vault) — preserva comportamento anterior
            linha_estado = formatar_estado(self.console, estado)
            if estado.motivo and not estado.online:
                linha_estado += f" [muted]— modo local: {estado.motivo}[/muted]"
            linhas.append(linha_estado)
            linhas.append(
                f"[prompt]Mnemo[/prompt] — vault: [info]{vault}[/info]  modelo: [info]{model}[/info]"
            )
            linhas.append(
                "Comandos: [prompt]/salvar[/prompt]  [prompt]/historico[/prompt]  "
                "[prompt]/vault[/prompt]  [prompt]/modelo[/prompt]  "
                "[prompt]/limpar[/prompt]  [prompt]/config[/prompt]  [prompt]/ajuda[/prompt]  "
                "[prompt]/new[/prompt]  [prompt]/delete[/prompt]  "
                "[prompt]/online[/prompt]  [prompt]/offline[/prompt]  "
                "[prompt]sair[/prompt]"
            )
        elif resumo is not None and resumo.tem_dados:
            # Layout estilo Hermes: barra aberta de 3 linhas + separador
            from mnemo.barra import formatar_boas_vindas, separador_linha, suporta_barras

            encoding = self.console.encoding or "utf-8"
            linhas = formatar_boas_vindas(vault, resumo, estado, encoding)
            separador = separador_linha(self.console.width, encoding)
            if (
                self.config.get("show_mascote", True)
                and self.console.width >= 70
                and suporta_meios_blocos(self.console)
            ):
                grid = Table.grid(padding=(0, 2))
                grid.add_column()
                grid.add_column()
                grid.add_row(construir_texto_mascote(self.console), "\n".join(linhas))
                self.console.print(grid)
            else:
                self.console.print("\n".join(linhas))
            # Espaço de folga após os pés da mascote antes da linha divisória
            self.console.print()
            self.console.print(separador)
            return
        else:
            linhas.append(f"[prompt]Mnemo[/prompt] — vault: [info]{vault}[/info]  modelo: [info]{model}[/info]")
            linhas.append(
                "Comandos: [prompt]/salvar[/prompt]  [prompt]/historico[/prompt]  "
                "[prompt]/vault[/prompt]  [prompt]/modelo[/prompt]  "
                "[prompt]/limpar[/prompt]  [prompt]/config[/prompt]  [prompt]/ajuda[/prompt]  "
                "[prompt]/new[/prompt]  [prompt]/delete[/prompt]  "
                "[prompt]/online[/prompt]  [prompt]/offline[/prompt]  "
                "[prompt]sair[/prompt]"
            )

        painel = Panel.fit("\n".join(linhas), title="Bem-vindo", border_style="info")
        if (
            self.config.get("show_mascote", True)
            and self.console.width >= 70
            and suporta_meios_blocos(self.console)
        ):
            grid = Table.grid(padding=(0, 2))
            grid.add_column()
            grid.add_column()
            grid.add_row(construir_texto_mascote(self.console), painel)
            self.console.print(grid)
        else:
            self.console.print(painel)

    @contextmanager
    def thinking(
        self,
        detalhe: Optional[str] = None,
        ao_repetir: Optional[Callable[[int, int, float], None]] = None,
    ) -> Generator[Optional[Callable[[int, int, float], None]], None, None]:
        mensagem = f"[info]{detalhe}[/info]" if detalhe else "[info]A pensar...[/info]"
        with Status(mensagem, console=self.console, spinner="dots") as status:
            if ao_repetir is None:
                yield None
                return
            callback = ao_repetir

            def _ao_repetir(n: int, m: int, espera: float) -> None:
                status.update(f"[warning]A tentar de novo ({n}/{m})… Ctrl+C cancela[/warning]")
                callback(n, m, espera)

            yield _ao_repetir

    def print_streaming(self, generator: Generator[Dict[str, Any], None, None]) -> str:
        """Exibe resposta em streaming com Live e retorna texto completo.
        Simula efeito de streaming palavra-a-palavra (sem chamada extra à API)."""
        import time
        full_text = ""
        md = Markdown("")
        with Live(md, console=self.console, refresh_per_second=15, transient=False) as live:
            for chunk in generator:
                if "delta" in chunk:
                    delta = chunk["delta"]
                    content = delta.get("content", "")
                    if content:
                        full_text += content
                        # Re-render markdown with accumulated text
                        md = Markdown(full_text)
                        live.update(md)
                        # Simula streaming visual: ~100 chars/seg
                        time.sleep(0.01)
        return full_text

    def print_response(self, text: str) -> None:
        if not text:
            return
        self.console.print()
        self.console.print(Markdown(text))
        self.console.print()

    def print_error(self, msg: str) -> None:
        self.console.print(f"[error]Erro:[/error] {msg}")

    def print_token_usage(self, turn_summary: str, session_summary: str) -> None:
        """Exibe contagem de tokens do turno e da sessão."""
        self.console.print(f"[dim]{turn_summary} | {session_summary}[/dim]")

    def confirm(self, msg: str, default: bool = True) -> bool:
        """Prompt de confirmação sim/não."""
        sufixo = " (S/n) " if default else " (s/N) "
        try:
            resposta = self.console.input(msg + sufixo).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False  # cancelar nunca confirma
        if not resposta:
            return default
        return resposta in ("s", "sim", "y", "yes")

    def show_status(
        self,
        vault_root: str,
        cliente: Optional["ClienteNVIDIA"],
        config: Config,
        estado: Optional["EstadoConexao"] = None,
        provider: Any = None,
        git_store: Any = None,
    ) -> None:
        """Mostra painel com estado completo do sistema."""
        import sqlite3
        from mnemo.estado import formatar_estado
        from mnemo.permissoes import Permissoes

        perms = Permissoes(vault_root)
        pastas = [str(p.relative_to(perms.notas)) for p in perms.raizes_permitidas()]

        notas_por_pasta: Dict[str, int] = {}
        total = 0
        for p in pastas:
            pasta_path = perms.notas / p
            if pasta_path.exists():
                count = len(list(pasta_path.rglob("*.md")))
            else:
                count = 0
            notas_por_pasta[p] = count
            total += count

        index_path = perms.raiz / ".vault" / "index.db"
        index_size = index_path.stat().st_size if index_path.exists() else 0

        # Métricas locais de memória (sem rede)
        vetores_n = 0
        emb_info = "(local)"
        ultimo_retain = "—"
        ultimo_reflect = "—"
        if provider is not None:
            modelo_emb = getattr(provider, "modelo", "") or ""
            dim_emb = getattr(provider, "dim", 0) or 0
            if modelo_emb:
                emb_info = f"{modelo_emb} ({dim_emb}d)" if dim_emb else modelo_emb
        if index_path.exists():
            try:
                con = sqlite3.connect(str(index_path))
                try:
                    tabelas = {
                        r[0]
                        for r in con.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }
                    if "vetores" in tabelas:
                        if provider is not None and bool(getattr(provider, "modelo", False)):
                            vetores_n = int(
                                con.execute(
                                    "SELECT COUNT(*) FROM vetores WHERE modelo = ? AND dim = ?",
                                    (provider.modelo, provider.dim),
                                ).fetchone()[0]
                            )
                        else:
                            vetores_n = int(
                                con.execute("SELECT COUNT(*) FROM vetores").fetchone()[0]
                            )
                            if emb_info == "(local)":
                                row = con.execute(
                                    "SELECT modelo, dim FROM vetores LIMIT 1"
                                ).fetchone()
                                if row and row[0]:
                                    emb_info = f"{row[0]} ({row[1]}d)" if row[1] else str(row[0])
                    if "trechos" in tabelas:
                        cols = {
                            r[1] for r in con.execute("PRAGMA table_info(trechos)").fetchall()
                        }
                        for col in ("atualizado_em", "criado_em", "timestamp"):
                            if col in cols:
                                val = con.execute(f"SELECT MAX({col}) FROM trechos").fetchone()[0]
                                if val:
                                    ultimo_retain = str(val)
                                break
                    if "reflexoes" in tabelas:
                        cols = {
                            r[1] for r in con.execute("PRAGMA table_info(reflexoes)").fetchall()
                        }
                        for col in ("criado_em", "atualizado_em", "timestamp"):
                            if col in cols:
                                val = con.execute(f"SELECT MAX({col}) FROM reflexoes").fetchone()[0]
                                if val:
                                    ultimo_reflect = str(val)
                                break
                finally:
                    con.close()
            except Exception:
                pass

        # Métricas locais do Git temporal
        git_branch = "—"
        ultimo_commit = "—"
        time_travel_estado = "inativo"
        if git_store is not None:
            try:
                git_branch = git_store.active_branch() or "main"
                commits = git_store.log(limite=1000)
                if commits:
                    c0 = commits[0]
                    cid = str(getattr(c0, "id", "") or (c0.get("id", "") if isinstance(c0, dict) else ""))[:7]
                    msg = str(getattr(c0, "mensagem", "") or (c0.get("mensagem", "") if isinstance(c0, dict) else ""))
                    ultimo_commit = f"{cid} — {msg[:40]}" if msg else (cid or "—")
                    time_travel_estado = f"ativo ({len(commits)} commits)"
                else:
                    time_travel_estado = "sem commits"
            except Exception:
                time_travel_estado = "indisponível"

        table = Table(show_header=False, box=None, padding=(0, 1))
        table.add_column("Key", style="info")
        table.add_column("Value")
        if estado is not None:
            table.add_row("Estado", formatar_estado(self.console, estado))
        table.add_row("Vault", f"{perms.raiz.name} ({vault_root})")
        table.add_row("Modelo", cliente.modelo if cliente is not None else "(local)")
        table.add_row("Tema", config.get("theme", "auto"))
        table.add_row("", "")
        table.add_row("Pastas permitidas:", "")
        for pasta, count in notas_por_pasta.items():
            table.add_row(f"  {pasta}/", f"{count} notas")
        table.add_row("  TOTAL", f"{total} notas")
        table.add_row("", "")
        table.add_row("Memória:", "")
        table.add_row("  Índice FTS5", f"{index_size / 1024:.0f} KB")
        table.add_row("  Vetores", str(vetores_n))
        table.add_row("  Embeddings", emb_info)
        table.add_row("  Último Retain", ultimo_retain)
        table.add_row("  Último Reflect", ultimo_reflect)
        table.add_row("", "")
        table.add_row("Git temporal:", "")
        table.add_row("  Branch", git_branch)
        table.add_row("  Último commit", ultimo_commit)
        table.add_row("  Time-travel", time_travel_estado)
        table.add_row("", "")
        table.add_row("Timeout API", f"{config.get('timeout', 30)}s")
        fallbacks = config.get("fallback_models", [])
        table.add_row("Fallback", ", ".join(fallbacks) if fallbacks else "(nenhum)")

        self.console.print(Panel(table, title="STATUS", border_style="info"))

    def print_panel(self, title: str, content: str) -> None:
        self.console.print(Panel(content, title=title, border_style="info"))

    def prompt(self, prompt_text: Optional[str] = None) -> str:
        # O prefixo "❯ " destacado vem do `message` do PromptSession.
        # Com erase_when_done=True, o prompt/separador/barra antigos são
        # limpos ao submeter; reimprimimos só a linha do utilizador.
        from mnemo.barra import suporta_barras

        sessao = self.session
        if sessao is None:
            result = str(self.console.input(prompt_text or "").strip())
        else:
            result = str(sessao.prompt().strip())
        if result:
            encoding = self.console.encoding or "utf-8"
            seta = "❯" if suporta_barras(encoding) else ">"
            self.console.print(f"[prompt]{seta}[/prompt] {result}")
        return result

    def atualizar_barra(self, texto: str) -> None:
        """Atualiza a barra inferior do prompt sem fazer I/O."""
        self._barra_texto = texto

    def clear(self) -> None:
        self.console.clear()
        if self._ultimo_welcome is not None:
            self.welcome(*self._ultimo_welcome)
        else:
            self.welcome(self.config.get("vault_default", "vault-teste"),
                         self.config.get("model_default", "nvidia/nemotron-3-super-120b-a12b"))

    # ------------------------------------------------------------------ helpers para comandos
    def show_history_list(self, vault_root: str, since: Optional[str] = None, until: Optional[str] = None, model: Optional[str] = None, limit: int = 10) -> None:
        hist_dir = Path(vault_root) / "notas" / "historico"
        if not hist_dir.exists():
            self.console.print("[muted]Nenhum histórico ainda.[/muted]")
            return
        files = self._filter_history_files(hist_dir, since, until, model)
        if not files:
            self.console.print("[muted]Nenhum histórico com esses filtros.[/muted]")
            return
        files = files[:limit]
        lines = []
        for f in files:
            try:
                txt = f.read_text(encoding="utf-8")
                linhas_txt = txt.split("\n")[1:4]  # pula título
                preview = " ".join(p.strip() for p in linhas_txt if p.strip())
                if len(preview) > 120:
                    preview = preview[:117] + "..."
            except Exception:
                preview = "(erro ao ler)"
            lines.append(f"  [info]{f.name}[/info] — {preview}")
        self.console.print("\n".join(lines))

    def _filter_history_files(self, hist_dir: Path, since: Optional[str] = None, until: Optional[str] = None, model: Optional[str] = None) -> List[Path]:
        """Filtra arquivos de histórico por data e modelo."""
        # Parse datas
        since_dt: Optional[datetime] = None
        until_dt: Optional[datetime] = None
        if since:
            try:
                since_dt = datetime.strptime(since, "%Y-%m-%d")
            except ValueError:
                self.print_error(f"Formato de data inválido para --since: {since} (use YYYY-MM-DD)")
                return []
        if until:
            try:
                until_dt = datetime.strptime(until, "%Y-%m-%d")
                # Inclui o dia todo
                until_dt = until_dt.replace(hour=23, minute=59, second=59)
            except ValueError:
                self.print_error(f"Formato de data inválido para --until: {until} (use YYYY-MM-DD)")
                return []

        files = sorted(hist_dir.glob("*.md"), reverse=True)
        filtered: List[Path] = []

        for f in files:
            # Extrai data do nome do arquivo (formato: YYYY-MM-DD_HH-MM.md)
            try:
                date_str = f.stem.split("_")[0] + "_" + f.stem.split("_")[1]
                file_dt = datetime.strptime(date_str, "%Y-%m-%d_%H-%M")
            except (ValueError, IndexError):
                # Se não conseguir parsear a data, usa mtime
                file_dt = datetime.fromtimestamp(f.stat().st_mtime)

            # Filtro por data
            if since_dt and file_dt < since_dt:
                continue
            if until_dt and file_dt > until_dt:
                continue

            # Filtro por modelo (busca no conteúdo)
            if model:
                try:
                    txt = f.read_text(encoding="utf-8")
                    if model.lower() not in txt.lower():
                        continue
                except Exception:
                    continue

            filtered.append(f)

        return filtered

    def show_config(self) -> None:
        data = self.config.data
        lines = [f"  [prompt]{k}[/prompt]: [info]{v}[/info]" for k, v in data.items()]
        self.console.print(Panel("\n".join(lines), title="Configuração Atual", border_style="info"))

    def set_config(self, key: str, value: Any) -> None:
        try:
            # tenta converter para tipo original (só se vier como texto)
            default = self.config.data.get(key)
            if isinstance(value, str):
                if isinstance(default, bool):
                    value = value.lower() in ("true", "1", "sim", "yes")
                elif isinstance(default, int):
                    value = int(value)
                elif isinstance(default, list):
                    value = [v.strip() for v in value.split(",")]
            if key == "theme" and value not in ("auto", "dark", "light"):
                raise ValueError("theme tem de ser auto, dark ou light")
            if key.startswith("timeout") and not float(value) > 0:
                raise ValueError(f"{key} tem de ser um número maior que 0")
            self.config.set(key, value)
            self.config.save()
            self.console.print(f"[success]Config[/success] {key} = [info]{value}[/info]")
        except Exception as e:
            self.print_error(str(e))

    def get_model_completions(self) -> List[str]:
        """Retorna modelos disponíveis para auto-complete."""
        fallback = self.config.get("fallback_models", [])
        return [m for m in fallback if m not in self._base_commands]

    # ------------------------------------------------------------------ histórico
    def search_history(self, vault_root: str, termo: str) -> None:
        """Busca termo no histórico e mostra resultados com preview."""
        hist_dir = Path(vault_root) / "notas" / "historico"
        if not hist_dir.exists():
            self.console.print("[muted]Nenhum histórico ainda.[/muted]")
            return
        files = sorted(hist_dir.glob("*.md"), reverse=True)
        if not files:
            self.console.print("[muted]Nenhum histórico ainda.[/muted]")
            return

        termo_lower = termo.lower()
        resultados: List[Tuple[str, str]] = []
        for f in files:
            try:
                txt = f.read_text(encoding="utf-8")
                if termo_lower in txt.lower():
                    # Encontra linha com o termo para preview
                    linhas = txt.split("\n")
                    for i, linha in enumerate(linhas):
                        if termo_lower in linha.lower():
                            preview = " ".join(linhas[max(0, i-1):i+2]).strip()
                            if len(preview) > 150:
                                preview = preview[:147] + "..."
                            resultados.append((f.name, preview))
                            break
            except Exception:
                continue

        if not resultados:
            self.console.print(f"[muted]Nenhum resultado para '[info]{termo}[/info]'.[/muted]")
            return

        lines = [f"  [info]{nome}[/info] — {preview}" for nome, preview in resultados[:20]]
        self.console.print(f"\n[success]{len(resultados)} resultado(s) para '[info]{termo}[/info]':[/success]\n")
        self.console.print("\n".join(lines))

    def load_history_session(self, vault_root: str, session_id: str) -> List[Dict[str, Any]]:
        """
        Carrega uma sessão do histórico e retorna lista de mensagens.
        session_id pode ser o nome do arquivo (ex: 2026-09-27_11-11.md) ou prefixo (ex: 2026-09-27).
        """
        hist_dir = Path(vault_root) / "notas" / "historico"
        if not hist_dir.exists():
            self.print_error("Diretório de histórico não existe.")
            return []

        # Encontra arquivo
        # Se não tem .md, adiciona
        if not session_id.endswith(".md"):
            session_id += ".md"
        
        # Se parece com prefixo de data (YYYY-MM-DD.md), busca por prefixo
        if session_id.count("-") == 2 and session_id.endswith(".md"):
            # Ex: "2026-09-27.md" -> busca "2026-09-27_*.md"
            prefix = session_id[:-3]  # remove .md
            matches = list(hist_dir.glob(f"{prefix}_*.md"))
        else:
            # Busca exata ou com wildcard
            matches = list(hist_dir.glob(f"*{session_id}*"))
        
        if not matches:
            self.print_error(f"Sessão '{session_id}' não encontrada.")
            return []
        if len(matches) > 1:
            self.print_error(f"Múltiplas sessões correspondem a '{session_id}':")
            for m in matches:
                self.console.print(f"  [info]{m.name}[/info]")
            return []

        arquivo = matches[0]
        try:
            txt = arquivo.read_text(encoding="utf-8")
        except Exception as e:
            self.print_error(f"Erro ao ler arquivo: {e}")
            return []

        # Parse do formato markdown do histórico
        mensagens: List[Dict[str, Any]] = []
        current_role: Optional[str] = None
        current_content: List[str] = []

        for line in txt.split("\n"):
            if CABECALHO.match(line):
                # Nova mensagem
                if current_role and current_content:
                    mensagens.append({"role": current_role, "content": "\n".join(current_content).strip()})
                role_str = line[3:].strip()
                # Detecta role pelos emojis/labels usados no _salvar_historico
                if "🧑" in role_str or "Tu" in role_str or "user" in role_str.lower() or "utilizador" in role_str.lower():
                    current_role = "user"
                elif "🤖" in role_str or "Mnemo" in role_str or "assistant" in role_str.lower():
                    current_role = "assistant"
                elif "tool" in role_str.lower():
                    current_role = "tool"
                else:
                    current_role = "user"
                current_content = []
            elif line.startswith("---"):
                continue
            else:
                current_content.append(line)

        if current_role and current_content:
            mensagens.append({"role": current_role, "content": "\n".join(current_content).strip()})

        # Filtra mensagens de sistema (não devem ser recarregadas)
        mensagens = [m for m in mensagens if m["role"] != "system"]

        self.console.print(f"[success]Sessão carregada:[/success] [info]{arquivo.name}[/info] ({len(mensagens)} mensagens)")
        return mensagens

    # ------------------------------------------------------------------ histórico interativo (TUI)
    def show_history_interactive(self, vault_root: str, since: Optional[str] = None, until: Optional[str] = None, model: Optional[str] = None) -> Optional[str]:
        """
        Abre TUI interativa para navegar no histórico.
        Retorna o nome do arquivo selecionado ou None se cancelado.
        """
        hist_dir = Path(vault_root) / "notas" / "historico"
        if not hist_dir.exists():
            self.console.print("[muted]Nenhum histórico ainda.[/muted]")
            return None

        files = self._filter_history_files(hist_dir, since, until, model)
        if not files:
            self.console.print("[muted]Nenhum histórico com esses filtros.[/muted]")
            return None

        # Prepara dados para a lista
        items: List[Tuple[str, str]] = []
        for f in files:
            try:
                txt = f.read_text(encoding="utf-8")
                linhas_txt = txt.split("\n")[1:4]
                # Remove linhas com "**Modelo:**" do preview
                linhas_filtradas = [p.strip() for p in linhas_txt if p.strip() and not p.strip().startswith("**Modelo:**")]
                preview = " ".join(linhas_filtradas)
                if len(preview) > 100:
                    preview = preview[:97] + "..."
            except Exception:
                preview = "(erro ao ler)"
            # Remove .md do nome mostrado
            nome_sem_md = f.stem
            items.append((nome_sem_md, preview))

        selected_index = [0]  # mutable para closure
        result: List[Optional[str]] = [None]  # para capturar resultado

        def get_formatted_text() -> StyleAndTextTuples:
            """Gera texto formatado para a lista."""
            result_text: StyleAndTextTuples = []
            for i, (nome, preview) in enumerate(items):
                if i == selected_index[0]:
                    result_text.append(("reverse", f"▶ {nome} — {preview}\n"))
                else:
                    result_text.append(("", f"  {nome} — {preview}\n"))
            return result_text

        control = FormattedTextControl(get_formatted_text, focusable=True)

        kb = KeyBindings()

        @kb.add("up")
        def _up(event: Any) -> None:
            if selected_index[0] > 0:
                selected_index[0] -= 1

        @kb.add("down")
        def _down(event: Any) -> None:
            if selected_index[0] < len(items) - 1:
                selected_index[0] += 1

        @kb.add("enter")
        def _enter(event: Any) -> None:
            result[0] = items[selected_index[0]][0]
            event.app.exit()

        @kb.add("c-c")
        @kb.add("q")
        @kb.add("escape")
        def _quit(event: Any) -> None:
            result[0] = None
            event.app.exit()

        # Style para a lista
        style = Style.from_dict({
            "reverse": "bg:#0055aa #ffffff bold",
        })

        layout = Layout(Window(control, wrap_lines=False, style="class:list"))

        app: Application[Any] = Application(
            layout=layout,
            key_bindings=kb,
            style=style,
            full_screen=False,
            mouse_support=False,
        )

        # Executa a aplicação
        try:
            app.run()
        except EOFError:
            pass

        return result[0]

    # ------------------------------------------------------------------ histórico export/import
    def export_history(self, vault_root: str, output_file: str, since: Optional[str] = None, until: Optional[str] = None, model: Optional[str] = None) -> None:
        """
        Exporta histórico para JSON.
        """
        if Path(output_file).exists() and not self.confirm(f"{output_file} já existe. Substituir?", default=False):
            self.console.print("[muted]Exportação cancelada.[/muted]")
            return
        hist_dir = Path(vault_root) / "notas" / "historico"
        if not hist_dir.exists():
            self.print_error("Diretório de histórico não existe.")
            return

        files = self._filter_history_files(hist_dir, since, until, model)
        if not files:
            self.console.print("[muted]Nenhum histórico com esses filtros.[/muted]")
            return

        export_data: Dict[str, Any] = {
            "exported_at": datetime.now().isoformat(),
            "vault_root": vault_root,
            "filters": {"since": since, "until": until, "model": model},
            "sessions": []
        }

        for f in files:
            try:
                txt = f.read_text(encoding="utf-8")
                # Extrai modelo do cabeçalho se existir
                modelo = ""
                for line in txt.split("\n")[:5]:
                    if line.startswith("**Modelo:**"):
                        modelo = line.replace("**Modelo:**", "").strip()
                        break

                # Parse mensagens
                mensagens: List[Dict[str, Any]] = []
                current_role: Optional[str] = None
                current_content: List[str] = []

                for line in txt.split("\n"):
                    if CABECALHO.match(line):
                        if current_role and current_content:
                            mensagens.append({"role": current_role, "content": "\n".join(current_content).strip()})
                        role_str = line[3:].strip()
                        if "🧑" in role_str or "Tu" in role_str or "user" in role_str.lower() or "utilizador" in role_str.lower():
                            current_role = "user"
                        elif "🤖" in role_str or "Mnemo" in role_str or "assistant" in role_str.lower():
                            current_role = "assistant"
                        elif "tool" in role_str.lower():
                            current_role = "tool"
                        else:
                            current_role = "user"
                        current_content = []
                    elif line.startswith("---"):
                        continue
                    else:
                        current_content.append(line)

                if current_role and current_content:
                    mensagens.append({"role": current_role, "content": "\n".join(current_content).strip()})

                mensagens = [m for m in mensagens if m["role"] != "system"]

                export_data["sessions"].append({
                    "filename": f.name,
                    "model": modelo,
                    "messages": mensagens
                })
            except Exception as e:
                self.print_error(f"Erro ao processar {f.name}: {e}")
                continue

        try:
            output_path = Path(output_file)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(export_data, ensure_ascii=False, indent=2), encoding="utf-8")
            self.console.print(f"[success]Histórico exportado:[/success] [info]{output_file}[/info] ({len(export_data['sessions'])} sessões)")
        except Exception as e:
            self.print_error(f"Erro ao escrever arquivo: {e}")

    def import_history(self, vault_root: str, input_file: str) -> int:
        """
        Importa histórico de JSON.
        Retorna número de sessões importadas.
        """
        input_path = Path(input_file)
        if not input_path.exists():
            self.print_error(f"Arquivo não encontrado: {input_file}")
            return 0

        try:
            data = json.loads(input_path.read_text(encoding="utf-8"))
        except Exception as e:
            self.print_error(f"Erro ao ler JSON: {e}")
            return 0

        if "sessions" not in data:
            self.print_error("Formato inválido: chave 'sessions' não encontrada")
            return 0

        hist_dir = Path(vault_root) / "notas" / "historico"
        hist_dir.mkdir(parents=True, exist_ok=True)

        imported = 0
        for session in data["sessions"]:
            filename = session.get("filename", "")
            if not filename:
                continue
            if not isinstance(filename, str) or Path(filename).name != filename or not filename.endswith(".md"):
                self.print_error(f"Nome de ficheiro inválido, ignorado: {filename!r}")
                continue

            # Verifica se já existe
            target = hist_dir / filename
            if target.exists():
                self.console.print(f"[warning]Já existe:[/warning] {filename} (pulando)")
                continue

            # Reconstrói markdown
            lines = [f"# Conversa {filename.replace('.md', '')}\n"]
            if session.get("model"):
                lines.append(f"**Modelo:** {session['model']}\n")

            for msg in session.get("messages", []):
                role = msg.get("role", "user")
                content = msg.get("content", "")
                if role == "user":
                    role_label = "🧑 Tu"
                elif role == "assistant":
                    role_label = "🤖 Mnemo"
                elif role == "tool":
                    role_label = "🔧 Tool"
                else:
                    role_label = "🧑 Tu"

                if content.strip():
                    lines.append(f"## {role_label}\n{content}\n")

            try:
                target.write_text("\n".join(lines), encoding="utf-8")
                imported += 1
            except Exception as e:
                self.print_error(f"Erro ao gravar {filename}: {e}")

        self.console.print(f"[success]Importadas {imported} sessão(ões) para[/success] [info]{hist_dir}[/info]")
        return imported
