#!/usr/bin/env python3
"""
CLI de conversa com o Nemotron (API da NVIDIA), ligado ao Vault do Mnemo.

Uso:
    export NVIDIA_API_KEY=nvapi-...      # ou põe isto num ficheiro .env
    python chat.py --vault vault-teste

Fica à espera de perguntas na consola. O modelo pode pedir para usar as
ferramentas do vault (search, read_note, create_note, append_to_note, list_files);
este programa executa-as e devolve o resultado ao modelo, até ele dar uma
resposta em texto.

Arquitetura:
- Loop principal em main(): gere ciclo de vida da conversa
- executar_ciclo_ferramentas(): orquestra chamadas ao modelo + execução de tools
- TokenCounter: rastreia tokens (prompt/completion/total) por turno e sessão
- Signal handlers: SIGINT/SIGTERM para saída graciosa com auto-save
"""

import argparse
import json
import logging
import os
import re
import shlex
import signal
import sys
import time
from pathlib import Path
from typing import List, Dict, Any, Callable, Optional

from mnemo import FerramentasVault, TokenCounter, PermissaoNegada
from mnemo.barra import (
    MetricaTurno,
    formatar_barra_inicial,
    formatar_barra_turno,
)
from mnemo.estado import EstadoConexao, ResumoPainel, atualizar_estado
from mnemo.modelo_nvidia import ClienteNVIDIA, ErroModeloNVIDIA
from mnemo.memoria import (
    Retain, Recall, Reflect,
    AutoEmbeddings, IndiceVetorial,
)
from mnemo.temporal import GitLikeStore, BranchManager, TimeTravel, MergeStrategy
from mnemo.agentes.especializados import (
    create_specialized_agent,
    AgentTask,
    listar_agentes_especializados,
    get_agente_info,
)
from mnemo.config import Config, CONFIG_DIR, DEFAULTS
from mnemo.cli.ui import ChatUI
from mnemo.composicao import montar_memoria
from rich.markup import escape
from rich.panel import Panel

# Máximo de iterações de tool-calling por turno do utilizador
# Previne loops infinitos se o modelo chamar ferramentas repetidamente
MAX_CICLOS_FERRAMENTAS = 15


def generate_instant_title(message: str) -> str | None:
    """Extrai título instantâneo da 1.ª mensagem do utilizador (máx 30 palavras)."""
    if not message or not message.strip():
        return None
    
    # 1.ª linha com conteúdo
    line = next((l.strip() for l in message.splitlines() if l.strip()), "")
    line = " ".join(line.split())
    
    # Trunca a 30 palavras
    words = line.split()
    if len(words) > 30:
        line = " ".join(words[:30])
    
    # Sanitiza para filename: remove / \ : * ? " < > | e substitui espaços por _
    line = re.sub(r'[\\/:*?"<>|]', "", line)
    line = line.replace(" ", "_")
    return line or None


INSTRUCAO_SISTEMA = (
    "És o assistente do Mnemo, uma plataforma pessoal de IA. Tens acesso a um "
    "conjunto de notas (o Vault) através das ferramentas search, read_note, "
    "create_note, append_to_note, list_files, tag_note, search_by_tag, list_tags e delete_note. "
    "Usa-as sempre que precisares de "
    "consultar ou guardar informação nas notas do utilizador — nunca inventes o "
    "conteúdo de uma nota que não leste. Responde na mesma língua em que o utilizador escreve.\n\n"
    "Regras para create_note:\n"
    "- O caminho deve ser relativo a notas/ e incluir uma pasta permitida\n"
    "- Pastas permitidas: projetos/, estudo/, historico/\n"
    "- O nome do ficheiro deve terminar em .md\n"
    "- Exemplo correto: projetos/meu-plano.md\n"
    "- Se o utilizador der só um nome (ex.: 'plano'), pergunta em que pasta ou sugere projetos/\n\n"
    "Para listar ou nomear todas as notas, usa `list_files`; usa `search` só quando tiveres palavras-chave concretas.\n\n"
    "Os comandos iniciados por `/` pertencem à interface do MNEMO e são tratados pelo CLI, "
    "não por ti: não os executes nem os inventes. Se o utilizador perguntar por comandos "
    "disponíveis, indica `/ajuda`.\n"
)


def carregar_instrucao_sistema(caminho: Optional[Path] = None) -> str:
    """Carrega o prompt editável do utilizador, criando-o com o padrão se necessário."""
    caminho = caminho or CONFIG_DIR / "soul.md"
    try:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        try:
            with caminho.open("x", encoding="utf-8") as ficheiro:
                ficheiro.write(INSTRUCAO_SISTEMA)
        except FileExistsError:
            pass
        return caminho.read_text(encoding="utf-8")
    except OSError as e:
        raise OSError(f"Não foi possível carregar as instruções do sistema em {caminho}: {e}") from e


def coletar_resumo_painel(
    vault: FerramentasVault,
    provider: Optional[AutoEmbeddings],
    git_store: GitLikeStore,
    memoria_ativa: bool,
) -> ResumoPainel:
    """Recolhe métricas locais reais para o painel de boas-vindas (sem rede)."""
    try:
        perms = vault.armazenamento.perms
        pastas = [
            str(p.relative_to(perms.notas))
            for p in perms.raizes_permitidas()
        ]
        notas_files = [
            f
            for p in pastas
            if (perms.notas / p).exists()
            for f in (perms.notas / p).rglob("*.md")
        ]
        notas = len(notas_files)
        agora = time.time()
        recentes_list: list[str] = []
        for f in sorted(notas_files, key=lambda x: x.stat().st_mtime, reverse=True)[:3]:
            delta = max(0, int(agora - f.stat().st_mtime))
            if delta < 3600:
                idade = f"há {max(1, delta // 60)}m"
            elif delta < 86400:
                idade = f"há {delta // 3600}h"
            elif delta < 172800:
                idade = "ontem"
            else:
                idade = f"há {delta // 86400}d"
            recentes_list.append(f"{f.name} ({idade})")
        con = vault.indexador.con
        trechos = int(con.execute("SELECT COUNT(*) FROM trechos").fetchone()[0])
        index_path = perms.raiz / ".vault" / "index.db"
        fts_kb = int(index_path.stat().st_size // 1024) if index_path.exists() else 0
        modelo = provider.modelo if provider is not None else ""
        dim = provider.dim if provider is not None else 0
        vetores = 0
        if modelo:
            vetores = int(
                con.execute(
                    "SELECT COUNT(*) FROM vetores WHERE modelo = ? AND dim = ?",
                    (modelo, dim),
                ).fetchone()[0]
            )
        branch = git_store.active_branch() or "main"
        commits = len(git_store.log(limite=1000))
        return ResumoPainel(
            notas=notas,
            trechos=trechos,
            fts_kb=fts_kb,
            vetores=vetores,
            vetores_modelo=f"{modelo}/{dim}" if modelo else "",
            pastas=", ".join(f"{p}/" for p in pastas),
            git_ativo=True,
            git_branch=branch,
            git_commits=commits,
            recentes=tuple(recentes_list),
        )
    except Exception:
        return ResumoPainel()


def construir_memoria(
    vault: FerramentasVault,
    config: Config,
    provider: AutoEmbeddings,
) -> tuple[IndiceVetorial, Retain, Recall, Reflect]:
    """(Re)constrói índice e subsistema de memória para o (modelo, dim) ativo.

    A tabela ``vetores`` usa chave ``(hash, modelo, dim)``, pelo que alternar
    entre NVIDIA e local preserva os vetores já calculados de ambos os modos.
    """
    pesos = config.get("pesos_rrf", "1.0,1.0")
    retain, recall = montar_memoria(
        vault.armazenamento.perms,
        vault.armazenamento,
        vault.indexador,
        provider,
        opcoes_retain={
            "trecho_tokens_alvo": config.get("trecho_tokens"),
            "chars_por_token": config.get("chars_por_token"),
        },
        opcoes_recall={
            "pesos_rrf": tuple(map(float, pesos.split(","))) if isinstance(pesos, str) else pesos,
            "candidatos_por_pesquisa": config.get("candidatos"),
            "max_trechos_por_nota": config.get("max_trechos_por_nota"),
            "chars_por_token": config.get("chars_por_token"),
        },
    )
    indice = retain._indice_vetorial
    return indice, retain, recall, Reflect()


def inicializar_embeddings(
    config: Config,
    ao_mudar_estado: Optional[Callable[[bool, Optional[str]], None]] = None,
    ao_mudar_config: Optional[Callable[[str, int], None]] = None,
) -> AutoEmbeddings:
    """Cria o provider adaptativo de embeddings (NVIDIA ↔ local).

    A NVIDIA pode devolver HTTP 400 ``DEGRADED function cannot be invoked``
    temporariamente; nesse caso usa ``FakeEmbeddings`` locais e mantém a
    capacidade de voltar a online assim que o serviço recuperar. Se
    ``offline_forcado`` estiver ativo, não faz qualquer chamada de rede.
    """
    embed_model = config.get("NVIDIA_EMBED_MODEL") or "nvidia/nemotron-3.5-embed-1b"
    return AutoEmbeddings(
        modelo=embed_model,
        dim=int(config.get("dim_embeddings", 512)),
        ao_mudar_estado=ao_mudar_estado,
        ao_mudar_config=ao_mudar_config,
        forcado_local=bool(config.get("offline_forcado", False)),
        arrancar_local=True,
    )


def carregar_env(caminho: str = ".env") -> None:
    """Lê pares CHAVE=VALOR de um .env simples, sem depender de bibliotecas externas.
    
    Usa caminho absoluto relativo ao script, remove BOM se houver, e sobrescreve
    variáveis de ambiente existentes (não usa setdefault).
    """
    if not Path(caminho).is_absolute():
        cwd_env = Path.cwd() / caminho
        raiz_env = Path(__file__).resolve().parents[3] / caminho
        caminho = str(cwd_env if cwd_env.is_file() else raiz_env)
    try:
        with open(caminho, encoding="utf-8-sig") as f:  # utf-8-sig remove BOM automaticamente
            for linha in f:
                linha = linha.strip()
                if not linha or linha.startswith("#") or "=" not in linha:
                    continue
                chave, valor = linha.split("=", 1)
                os.environ[chave.strip()] = valor.strip().strip("'\"")
    except FileNotFoundError:
        pass


def executar_ciclo_ferramentas(
    cliente: ClienteNVIDIA, vault: FerramentasVault, mensagens: List[Dict[str, Any]], 
    shutdown_check: Optional[Callable[[], bool]] = None,
    token_counter: Optional[TokenCounter] = None,
    ao_tool: Optional[Callable[[str], None]] = None,
    confirmar: Optional[Callable[[str], bool]] = None,
) -> tuple[str, Dict[str, int]]:
    """Envia mensagens ao modelo e executa as ferramentas que ele pedir.
    
    Returns:
        tuple: (resposta_texto, usage_acumulado)
    """
    usage_acumulado: Dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    
    for _ in range(MAX_CICLOS_FERRAMENTAS):
        # Verifica shutdown (Ctrl+C) antes de cada chamada ao modelo
        if shutdown_check and shutdown_check():
            raise KeyboardInterrupt("Shutdown requested")
        
        # Para chamadas de ferramentas, não usar streaming (precisamos do JSON completo)
        try:
            resposta_tuple = cliente.conversar(mensagens, ferramentas=FerramentasVault.DESCRICOES, stream=False)
        except KeyboardInterrupt:
            raise
        
        # resposta_tuple é (mensagem, usage)
        resposta, usage = resposta_tuple
        mensagens.append(resposta)
        
        # Acumula usage
        for k in usage_acumulado:
            usage_acumulado[k] += usage.get(k, 0)
        
        # Atualiza token_counter se fornecido
        if token_counter:
            token_counter.add(usage)
        
        pedidos = resposta.get("tool_calls")
        if not pedidos:
            # Resposta final sem tool calls
            return resposta.get("content") or "", usage_acumulado

        for pedido in pedidos:
            # Verifica shutdown durante execução de ferramentas
            if shutdown_check and shutdown_check():
                raise KeyboardInterrupt("Shutdown requested")
            
            nome = pedido["function"]["name"]
            if ao_tool is not None:
                ao_tool(nome)
            args_str = pedido["function"]["arguments"] or "{}"
            try:
                argumentos = json.loads(args_str)
            except json.JSONDecodeError:
                # Tenta corrigir JSON comum (aspas simples, trailing commas, etc.)
                try:
                    import ast
                    argumentos = ast.literal_eval(args_str)
                except Exception:
                    resultado = {"ok": False, "erro": f"Argumentos da ferramenta não são JSON válido: {args_str[:100]}"}
                    mensagens.append(
                        {
                            "role": "tool",
                            "tool_call_id": pedido["id"],
                            "content": json.dumps(resultado, ensure_ascii=False),
                        }
                    )
                    continue
            try:
                # Apagar exige sempre confirmação; escrever, sempre que há quem confirme.
                precisa = nome == "delete_note" or (
                    confirmar is not None and nome in {"create_note", "append_to_note", "tag_note"}
                )
                if precisa and not (
                    confirmar and confirmar(f"O modelo quer executar {nome} em {argumentos.get('caminho')}. Permitir?")
                ):
                    resultado = {"ok": False, "erro": "O utilizador não autorizou esta alteração."}
                else:
                    resultado = vault.executar(nome, argumentos)
            except Exception as e:
                resultado = {"ok": False, "erro": f"Erro ao executar ferramenta: {e}"}
            mensagens.append(
                {
                    "role": "tool",
                    "tool_call_id": pedido["id"],
                    "content": json.dumps(resultado, ensure_ascii=False),
                }
            )
    return "(demasiados pedidos de ferramentas seguidos — parei para não entrar em ciclo)", usage_acumulado


def _salvar_historico(
    mensagens: List[Dict[str, Any]], raiz_vault: str, modelo: str = "", titulo: str | None = None,
    destino: Optional[str] = None,
) -> Optional[str]:
    """Grava histórico completo (incl. tool calls) em historico/YYYY-MM-DD_HH-MM[_titulo].md
    
    Formato do ficheiro:
    - Cabeçalho com timestamp, modelo e título (se houver)
    - Mensagens do utilizador e assistente (ignora system)
    - Tool calls e resultados formatados em Markdown
    - Guardado como nota na pasta historico/ via FerramentasVault
    """
    from datetime import datetime
    from mnemo import FerramentasVault

    if not any(m["role"] == "user" for m in mensagens):
        return None  # sem conversa não há nada para guardar

    ts = datetime.now().strftime("%Y-%m-%d_%H-%M")
    sufixo = f"_{titulo}" if titulo else ""
    caminho = f"historico/{ts}{sufixo}.md"

    linhas = [f"# {titulo or f'Conversa {ts}'}\n"]
    if modelo:
        linhas.append(f"**Modelo:** {modelo}\n")
    for m in mensagens:
        if m["role"] == "system":
            continue

        role_label = "🧑 Tu" if m["role"] == "user" else "🤖 Mnemo"
        content = m.get("content") or ""

        if m.get("tool_calls"):
            for tc in m["tool_calls"]:
                fn = tc["function"]["name"]
                args = tc["function"]["arguments"]
                content += f"\n\n> **Tool call:** `{fn}`({args})"

        if m["role"] == "tool":
            content = f"> **Tool result** (`{m.get('tool_call_id')}`):\n```json\n{content}\n```"

        if content.strip():
            linhas.append(f"## {role_label}\n{content}\n")

    conteudo = "\n".join(linhas)

    with FerramentasVault(raiz_vault) as v:
        if destino and (v.armazenamento.perms.raiz / "notas" / destino).exists():
            v.armazenamento.editar(destino, conteudo)  # continua a mesma sessão
            return destino
        # Duas gravações no mesmo minuto: _2, _3, ... (mantém o formato que /historico lê).
        n = 2
        while (v.armazenamento.perms.raiz / "notas" / caminho).exists():
            caminho = f"historico/{ts}{sufixo}_{n}.md"
            n += 1
        resultado = v.executar("create_note", {"caminho": caminho, "conteudo": conteudo})
        if not resultado.get("ok"):
            raise RuntimeError(f"Falha ao gravar histórico: {resultado.get('erro', 'erro desconhecido')}")
        return caminho


def _preparar_vault(ui: ChatUI, raiz: Path) -> None:
    """Vault vazio: cria a configuração mínima. Vault com memória antiga: cria a pasta."""
    if not raiz.is_dir():
        return
    config = raiz / ".vault" / "config.json"
    # Pasta do próprio MNEMO: se está autorizada mas não existe, cria-se.
    try:
        if "memoria" in json.loads(config.read_text(encoding="utf-8")).get("pastas_permitidas", []):
            (raiz / "notas" / "memoria").mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError):
        pass  # config ausente ou inválida: a validação do arranque explica
    if config.exists() or any(p.name not in {".vault", ".gitlike"} for p in raiz.iterdir()):
        return
    pastas = ["projetos", "estudo", "historico", "memoria"]
    for pasta in pastas:
        (raiz / "notas" / pasta).mkdir(parents=True, exist_ok=True)
    config.parent.mkdir(exist_ok=True)
    config.write_text(json.dumps({"versao": 1, "todas_as_pastas": False, "pastas_permitidas": pastas}, indent=2), encoding="utf-8")
    ui.console.print(f"[info]Vault novo preparado com as pastas: {', '.join(pastas)}[/info]")


def _acrescentar_resposta(mensagens: List[Dict[str, Any]], texto: str) -> None:
    """O ciclo de ferramentas já pode ter acrescentado a resposta final."""
    ultima = mensagens[-1] if mensagens else {}
    if not (ultima.get("role") == "assistant" and ultima.get("content") == texto):
        mensagens.append({"role": "assistant", "content": texto})


def _sair_sem_gravar(ui: ChatUI) -> bool:
    """Sem terminal interativo não há quem responda: sai em vez de ficar em ciclo."""
    return ui.confirm("Sair sem gravar?") or not sys.stdin.isatty()


def _conversa(mensagens: List[Dict[str, Any]]) -> list[Any]:
    return [(m["role"], m.get("content")) for m in mensagens if m["role"] != "system"]


def _gravar_ou_avisar(
    ui: ChatUI, mensagens: List[Dict[str, Any]], raiz_vault: str, modelo: str, titulo: str | None,
    ja_gravado: list[Any],
) -> bool:
    """Grava o histórico; devolve False (com aviso) em vez de rebentar.

    `ja_gravado` guarda [(conversa, ficheiro)] da última gravação: se a conversa
    atual é a continuação dessa, o ficheiro é atualizado em vez de duplicado.
    """
    conversa = _conversa(mensagens)
    destino = None
    if ja_gravado:
        anterior, ficheiro = ja_gravado[0]
        if anterior == conversa:
            return True  # p. ex. /salvar seguido de sair
        if anterior and conversa[: len(anterior)] == anterior:
            destino = ficheiro
    try:
        extra = {"destino": destino} if destino else {}
        novo = _salvar_historico(mensagens, raiz_vault, modelo, titulo, **extra)
    except (RuntimeError, OSError) as e:
        ui.console.print(f"[error]{e}[/error]")
        return False
    ja_gravado[:] = [(conversa, novo)]
    return True


def main() -> None:
    """Função principal: configura ambiente, valida, inicia loop de conversa."""
    offline_forcado = False
    parser = argparse.ArgumentParser(description="Conversa com o Nemotron ligado ao Vault do Mnemo.")
    parser.add_argument("--vault", default=None, help="Pasta raiz do vault (padrão: config ou vault-teste)")
    parser.add_argument("--modelo", default=None, help="ID do modelo NVIDIA")
    parser.add_argument("--theme", default=None, choices=["auto", "dark", "light"], help="Tema de cores")
    parser.add_argument("--save-config", action="store_true", help="Gravar vault/modelo/theme como padrão")
    parser.add_argument("--no-mascote", action="store_true", help="Ocultar mascote no painel de boas-vindas")
    parser.add_argument("--offline", action="store_true", help="Arrancar em modo local (sem contactar a NVIDIA)")
    args = parser.parse_args()

    carregar_env()

    # Configuração: carrega ~/.mnemo/config.json e aplica overrides da CLI
    config = Config.load()
    if args.vault:
        config.set("vault_default", args.vault)
    if args.modelo:
        config.set("model_default", args.modelo)
    if args.theme:
        config.set("theme", args.theme)
    if args.no_mascote:
        config.set("show_mascote", False)
    if args.offline:
        config.set("offline_forcado", True)
    if args.save_config:
        config.save()

    # UI criada ANTES da validação para poder mostrar erros no console
    config.set("theme", config.get("theme", "auto"))  # garante theme
    ui = ChatUI(config)
    try:
        instrucao_sistema = carregar_instrucao_sistema()
    except OSError as e:
        ui.console.print(f"[warning]{escape(str(e))} — será usado o prompt predefinido.[/warning]")
        instrucao_sistema = INSTRUCAO_SISTEMA

    vault_path = config.get("vault_default", "vault-teste")

    _preparar_vault(ui, Path(vault_path))

    # Validação de configuração no startup (vault existe, API key, pastas permitidas)
    errors = config.validate(vault_path)
    if errors:
        ui.console.print("[error]Configuração inválida:[/error]")
        for e in errors:
            ui.console.print(f"  - {e}")
        sys.exit(1)

    # Health check rápido
    # Só passa modelo se foi explicitamente fornecido via --modelo; caso contrário,
    # ClienteNVIDIA lê NVIDIA_MODEL do .env (que usa o default do config se não definido).
    # Sem chave ou sem API, o chat continua em modo local (● Offline) em vez de sair.
    modelo_cli = args.modelo
    cliente: Optional[ClienteNVIDIA] = None
    llm_ok = False
    health_error: Optional[str] = None
    try:
        timeout_pedido = int(config.get("timeout_pedido_s", 60))
        cliente = (
            ClienteNVIDIA(modelo=modelo_cli, timeout=timeout_pedido)
            if modelo_cli
            else ClienteNVIDIA(timeout=timeout_pedido)
        )
    except ErroModeloNVIDIA as e:
        health_error = str(e)

    # Flag para controlo de saída (Ctrl+C duplo força saída)
    shutdown_requested = False

    def _signal_handler(sig: int, frame: Optional[object]) -> None:
        nonlocal shutdown_requested
        if shutdown_requested:
            # 2º sinal -> saída forçada sem gravar histórico
            ui.console.print("\n[error]Saída forçada — histórico NÃO gravado[/error]")
            sys.exit(1)
        shutdown_requested = True
        # O loop principal vai detectar a flag

    # Registra handlers (SIGINT=Ctrl+C, SIGTERM=kill)
    signal.signal(signal.SIGINT, _signal_handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _signal_handler)

    # Inicializa vault e UI
    with FerramentasVault(vault_path) as vault:
        # atualiza completer com pastas permitidas (path completion)
        ui.update_completer(vault_path)

        # Nenhuma chamada de rede no arranque: o prompt aparece em segundos
        offline_forcado = bool(config.get("offline_forcado", False))
        if offline_forcado:
            health_error = "modo local forçado"

        nome_modelo = cliente.modelo if cliente is not None else "(local)"
        bem_vindo_mostrado = False
        memoria_auto = config.get("memoria_auto", True)
        retain: Optional[Retain] = None
        recall: Optional[Recall] = None
        reflect: Optional[Reflect] = None
        provider: Optional[AutoEmbeddings] = None
        indice = None
        resumo = ResumoPainel()
        ultima_verificacao = 0.0
        estado = EstadoConexao(
            llm_ok=False,
            embeddings_ok=False,
            motivo=(
                "modo local forçado" if offline_forcado
                else (health_error if cliente is None else None)
            ),
            # Sem chave (cliente=None) sabemos já que estamos offline
            por_verificar=not offline_forcado and cliente is not None,
            offline_manual=offline_forcado,
        )

        def reconstruir_memoria_se_ativa() -> None:
            nonlocal indice, retain, recall, reflect
            if memoria_auto and provider is not None:
                indice, retain, recall, reflect = construir_memoria(vault, config, provider)

        def definir_estado(
            evento: str = "primeira_mensagem",
            motivo: Optional[str] = None,
        ) -> EstadoConexao:
            """Única função que aplica um evento e sincroniza a barra inferior."""
            nonlocal estado, llm_ok, health_error
            anterior = estado
            estado = atualizar_estado(
                estado, evento, offline_forcado=offline_forcado, motivo=motivo
            )
            llm_ok = estado.llm_ok
            if offline_forcado:
                health_error = "modo local forçado"
            ui.atualizar_barra(
                formatar_barra_inicial(
                    estado, resumo, nome_modelo,
                    vault=vault.armazenamento.perms.raiz.name,
                )
            )
            return estado

        def avaliar_estado(confirmar_llm: bool = True, forcar: bool = False) -> EstadoConexao:
            """Uma única verificação de LLM + embeddings, respeitando o intervalo mínimo."""
            nonlocal health_error, ultima_verificacao
            if offline_forcado:
                return definir_estado("offline")
            intervalo = int(config.get("intervalo_reconexao_s", 300))
            if (
                not forcar
                and not estado.por_verificar
                and not estado.online
                and time.monotonic() - ultima_verificacao < intervalo
            ):
                return estado  # ainda dentro do intervalo: nenhum pedido
            ultima_verificacao = time.monotonic()
            timeout_ver = int(config.get("timeout_verificacao_s", 3))
            timeout_emb = max(1, timeout_ver // 2)
            timeout_llm = max(1, timeout_ver - timeout_emb)
            llm_novo = estado.llm_ok
            if confirmar_llm and cliente is not None:
                llm_novo, health_error = cliente.health_check(timeout=timeout_llm)
            emb_novo = estado.embeddings_ok
            if provider is not None:
                # Verificação de estado: uma tentativa, sem retries
                emb_novo = provider.reativar(timeout=timeout_emb)
            motivo = None
            if not llm_novo:
                return definir_estado(
                    "erro_llm", health_error or "API NVIDIA indisponível"
                )
            if not emb_novo and provider is not None:
                return definir_estado("erro_embeddings", provider.motivo)
            return definir_estado("online")

        def ao_mudar_embeddings(emb_online: bool, motivo: Optional[str]) -> None:
            definir_estado("online" if emb_online else "erro_embeddings", motivo)
            if bem_vindo_mostrado:
                reconstruir_memoria_se_ativa()

        mensagens = [{"role": "system", "content": instrucao_sistema}]
        rascunhos_por_indice: Dict[str, str] = {}
        token_counter = TokenCounter()

        # Inicializa subsistema de memória (Retain/Recall/Reflect) antes do painel
        if memoria_auto:
            provider = inicializar_embeddings(
                config,
                ao_mudar_estado=ao_mudar_embeddings,
                ao_mudar_config=lambda _m, _d: reconstruir_memoria_se_ativa() if bem_vindo_mostrado else None,
            )
            # Estado inicial: "A verificar" (ou offline manual), sem rede
            definir_estado("offline" if offline_forcado else "primeira_mensagem")
            indice, retain, recall, reflect = construir_memoria(vault, config, provider)
        else:
            ui.console.print("[muted]Memória desativada (memoria_auto=false)[/muted]")
            definir_estado("offline" if offline_forcado else "primeira_mensagem")

        # Inicializa GitLikeStore para versionamento temporal (sempre ativo se houver vault)
        git_store = GitLikeStore(vault.armazenamento.perms.raiz)
        # Inicializa se necessário (cria commit inicial)
        try:
            git_store.init()
        except Exception:
            pass  # Já inicializado
        branch_manager = BranchManager(git_store)
        time_travel = TimeTravel(git_store)

        resumo = coletar_resumo_painel(vault, provider, git_store, memoria_auto)
        ui.welcome(vault.armazenamento.perms.raiz.name, nome_modelo, estado=estado, resumo=resumo)
        if config.get("memoria_auto") and not vault.indexador.con.execute("SELECT 1 FROM trechos LIMIT 1").fetchone():
            if provider is not None and not getattr(provider, "online", True) and retain is not None:
                # Em modo local o retain só indexa texto: nada sai do computador.
                ui.console.print("[info]Primeira indexação do texto das notas...[/info]")
                retain.retain_vault()
                ui.console.print("[muted]Para pesquisa semântica, corre /memoria reindex quando estiveres online.[/muted]")
            else:
                ui.console.print("[warning]A memória ainda não está indexada: corre /memoria reindex.[/warning]")
        definir_estado()
        bem_vindo_mostrado = True

        # Título da conversa (extraído da 1.ª pergunta do utilizador)
        conversa_titulo = None
        primeira_msg = True
        ja_gravado: list[Any] = []

        while True:
            # Verifica se foi pedido shutdown (signal handler ou except)
            try:
                texto = ui.prompt("Tu: ")
            except (EOFError, KeyboardInterrupt):
                if shutdown_requested:
                    # 2º Ctrl+C durante prompt -> força saída
                    ui.console.print("\n[error]Saída forçada — histórico NÃO gravado[/error]")
                    sys.exit(1)
                shutdown_requested = True
                # Aviso imediato: 1º Ctrl+C
                ui.console.print("\n[warning]Ctrl+C outra vez sai SEM gravar; escreve sair para gravar.[/warning]")
                continue
            shutdown_requested = False  # só dois Ctrl+C seguidos saem

            if not texto:
                continue

            inicio_turno = len(mensagens)
            try:
                low = texto.lower()
                if low in {"sair", "exit", "quit"}:
                    ui.console.print("[Saindo... a gravar histórico]")
                    if _gravar_ou_avisar(ui, mensagens, vault_path, nome_modelo, conversa_titulo, ja_gravado) \
                            or _sair_sem_gravar(ui):
                        break
                    continue

                # Primeira verificação de estado (1 tentativa) antes de qualquer pedido de memória
                if estado.por_verificar:
                    avaliar_estado(confirmar_llm=True)

                # Recall automático (memória) antes de processar a mensagem
                from dataclasses import replace as _replace
                t0 = time.monotonic()
                metrica = MetricaTurno(
                    modelo=nome_modelo,
                    estado=estado,
                    em_curso=True,
                )
                contexto_memoria = None
                if memoria_auto and recall and reflect and not texto.startswith("/"):
                    budget = config.get("budget_tokens", 2000)
                    resultados = recall.recall(texto, k=8, budget_tokens=budget)
                    if resultados:
                        metrica = _replace(metrica, recall_trechos=len(resultados))
                        contexto_memoria = reflect.construir_contexto(texto, resultados, budget)
                        # Injeta contexto no system message temporariamente
                        mensagens[0] = {"role": "system", "content": instrucao_sistema + "\n\n" + reflect.formatar_para_prompt(contexto_memoria)}

                if texto == "/salvar":
                    if not any(m["role"] == "user" for m in mensagens):
                        ui.console.print("[muted]Ainda não há conversa para gravar.[/muted]")
                    elif _gravar_ou_avisar(ui, mensagens, vault_path, nome_modelo, conversa_titulo, ja_gravado):
                        ui.console.print("[success]Conversa gravada em historico/[/success]\n")
                    continue

                if texto.startswith("/historico"):
                    # Parse flags: --since YYYY-MM-DD --until YYYY-MM-DD --model <modelo>
                    parts = shlex.split(texto)
                
                    # Extrai flags
                    since = None
                    until = None
                    model = None
                    subcommand = None
                    subcommand_arg = None
                
                    i = 1  # pula "/historico"
                    while i < len(parts):
                        if parts[i] == "--since" and i + 1 < len(parts):
                            since = parts[i + 1]
                            i += 2
                        elif parts[i] == "--until" and i + 1 < len(parts):
                            until = parts[i + 1]
                            i += 2
                        elif parts[i] == "--model" and i + 1 < len(parts):
                            model = parts[i + 1]
                            i += 2
                        elif parts[i] in ("search", "load", "export", "import", "limpar"):
                            subcommand = parts[i]
                            if i + 1 < len(parts):
                                subcommand_arg = parts[i + 1]
                            i += 2
                        else:
                            i += 1
                
                    if subcommand == "search" and subcommand_arg:
                        ui.search_history(vault_path, subcommand_arg)
                    elif subcommand == "load" and subcommand_arg:
                        loaded = ui.load_history_session(vault_path, subcommand_arg)
                        if loaded:
                            mensagens = [{"role": "system", "content": instrucao_sistema}] + loaded
                            ja_gravado[:] = [(_conversa(mensagens), f"historico/{subcommand_arg}.md")]
                            ui.console.print("[success]Sessão carregada — pode continuar a conversa.[/success]\n")
                    elif subcommand == "export" and subcommand_arg:
                        ui.export_history(vault_path, subcommand_arg, since=since, until=until, model=model)
                    elif subcommand == "import" and subcommand_arg:
                        ui.import_history(vault_path, subcommand_arg)
                    elif subcommand == "limpar":
                        if not ui.confirm("Apagar TODO o histórico? Esta ação não pode ser desfeita.", default=False):
                            continue
                        try:
                            with FerramentasVault(vault_path) as ferramentas:
                                resultado = ferramentas.executar("list_files", {"pasta": "historico"})
                                if resultado["ok"] and resultado["notas"]:
                                    for nota in resultado["notas"]:
                                        ferramentas.executar("delete_note", {"caminho": nota["caminho"]})
                                    ui.console.print(f"[success]Histórico limpo: {len(resultado['notas'])} sessões eliminadas.[/success]")
                                else:
                                    ui.console.print("[muted]Histórico já está vazio.[/muted]")
                        except Exception as e:
                            ui.console.print(f"[error]Erro ao limpar histórico: {e}[/error]")
                    elif subcommand is None:
                        # Modo interativo (TUI) ou lista simples
                        if since or until or model:
                            # Lista filtrada (não interativa)
                            ui.show_history_list(vault_path, since=since, until=until, model=model, limit=20)
                        else:
                            # Modo interativo (TUI)
                            selected = ui.show_history_interactive(vault_path)
                            if selected:
                                loaded = ui.load_history_session(vault_path, selected)
                                if loaded:
                                    mensagens = [{"role": "system", "content": instrucao_sistema}] + loaded
                                    ja_gravado[:] = [(_conversa(mensagens), f"historico/{selected}.md")]
                                    ui.console.print("[success]Sessão carregada — pode continuar a conversa.[/success]\n")
                    else:
                        ui.console.print("[warning]Uso:[/warning] /historico [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--model <modelo]]  |  /historico search <termo>  |  /historico load <id>  |  /historico export <arquivo.json> [--since ...] [--until ...] [--model ...]  |  /historico import <arquivo.json>")
                    continue

                if texto == "/tag" or texto.startswith("/tag "):
                    parts = shlex.split(texto)
                    if len(parts) < 3:
                        ui.console.print("[warning]Uso:[/warning] /tag <caminho> add|remove|set <tag1> [tag2] ...")
                        continue
                    caminho = parts[1]
                    acao = parts[2]
                    tags = parts[3:] if len(parts) > 3 else []
                    if acao not in ("add", "remove", "set"):
                        ui.console.print("[warning]Ação inválida:[/warning] use add, remove ou set")
                        continue
                    try:
                        with FerramentasVault(vault_path) as ferramentas:
                            if acao == "add":
                                for tag in tags:
                                    novas = ferramentas.armazenamento.adicionar_tag(caminho, tag)
                                ui.console.print(f"[success]Tags adicionadas:[/success] {', '.join(novas)}")
                            elif acao == "remove":
                                for tag in tags:
                                    novas = ferramentas.armazenamento.remover_tag(caminho, tag)
                                ui.console.print(f"[success]Tags removidas:[/success] {', '.join(novas)}")
                            elif acao == "set":
                                novas = ferramentas.armazenamento.substituir_tags(caminho, tags)
                                ui.console.print(f"[success]Tags definidas:[/success] {', '.join(novas)}")
                    except FileNotFoundError:
                        ui.console.print("[error]Nota não encontrada.[/error]")
                    except PermissaoNegada as e:
                        ui.console.print(f"[error]{e}[/error]")
                    except Exception as e:
                        ui.console.print(f"[error]Erro ao manipular tags: {e}[/error]")
                    continue

                if texto.startswith("/tags"):
                    parts = shlex.split(texto)
                    pasta = None
                    prefixo = None
                    i = 1
                    while i < len(parts):
                        if parts[i] == "--pasta" and i + 1 < len(parts):
                            pasta = parts[i + 1]
                            i += 2
                        elif parts[i] == "--prefixo" and i + 1 < len(parts):
                            prefixo = parts[i + 1]
                            i += 2
                        else:
                            i += 1
                    try:
                        with FerramentasVault(vault_path) as ferramentas:
                            resultado = ferramentas.executar("list_tags", {"pasta": pasta, "prefixo": prefixo})
                            if resultado["ok"]:
                                if resultado["tags"]:
                                    ui.console.print(f"[info]Tags ({resultado['total']} únicas):[/info]")
                                    for t in resultado["tags"]:
                                        ui.console.print(f"  {t['tag']} ({t['count']})")
                                else:
                                    ui.console.print("[muted]Nenhuma tag encontrada.[/muted]")
                            else:
                                ui.console.print(f"[error]{resultado['erro']}[/error]")
                    except Exception as e:
                        ui.console.print(f"[error]Erro ao listar tags: {e}[/error]")
                    continue

                if texto == "/limpar":
                    ui.clear()
                    continue

                if texto == "/new":
                    # Nova conversa: mantém system message, limpa o resto
                    mensagens = [{"role": "system", "content": instrucao_sistema}]
                    ja_gravado.clear()
                    token_counter = TokenCounter()
                    conversa_titulo = None
                    primeira_msg = True
                    ui.console.print("[success]Nova conversa iniciada.[/success]\n")
                    continue

                if texto.startswith("/delete"):
                    parts = shlex.split(texto)
                    if len(parts) < 2:
                        ui.console.print("[warning]Uso:[/warning] /delete <id_da_sessao>")
                        ui.console.print("[muted]Use /historico para ver IDs disponíveis.[/muted]")
                        continue
                    session_id = parts[1]
                    try:
                        with FerramentasVault(vault_path) as ferramentas:
                            # Tenta apagar o ficheiro de histórico
                            if Path(session_id).name != session_id or session_id in {".", ".."}:
                                ui.console.print("[error]Identificador de sessão inválido[/error]")
                                continue
                            resultado = ferramentas.executar("delete_note", {"caminho": f"historico/{session_id}.md"})
                            if resultado["ok"]:
                                ui.console.print(f"[success]Sessão {session_id} eliminada.[/success]")
                            else:
                                ui.console.print(f"[error]{resultado['erro']}[/error]")
                    except Exception as e:
                        ui.console.print(f"[error]Erro ao eliminar sessão: {e}[/error]")
                    continue

                if texto == "/status":
                    if estado.por_verificar:
                        avaliar_estado(confirmar_llm=True)
                    ui.show_status(
                        vault_path,
                        cliente,
                        config,
                        estado=estado,
                        provider=provider,
                        git_store=git_store,
                    )
                    continue

                if texto == "/offline":
                    offline_forcado = True
                    if provider is not None:
                        provider.forcar_local()
                    definir_estado("offline", "modo local forçado")
                    reconstruir_memoria_se_ativa()
                    continue

                if texto == "/online":
                    offline_forcado = False
                    modelo_antes = provider.modelo if provider is not None else None
                    if provider is not None:
                        provider.reativar()
                    avaliar_estado(confirmar_llm=True, forcar=True)
                    if provider is not None and provider.modelo != modelo_antes:
                        reconstruir_memoria_se_ativa()
                    ui.mostrar_estado(estado, detalhe=estado.motivo)
                    continue

                if texto == "/ajuda":
                    ui.console.print(Panel(
                        "NAVEGAÇÃO & HISTÓRICO\n"
                        "  /historico                    # TUI interativa (↑↓, Enter=carregar, q=sair)\n"
                        "  /historico --since 2026-01-01 # TUI filtrada por data\n"
                        "  /historico --model nemotron   # TUI filtrada por modelo\n"
                        "  /historico search python      # Busca textual com preview\n"
                        "  /historico load 2026-09-27    # Carrega sessão e continua conversa\n"
                        "  /historico export backup.json # Exporta tudo para JSON\n"
                        "  /historico export b.json --since 2026-01-01  # Exporta filtrado\n"
                        "  /historico import backup.json # Importa (pula duplicados)\n\n"
                        "VAULT & CONFIG\n"
                        "  /vault                        # Mostra vault atual\n"
                        "  /vault ~/meu-vault            # Troca vault (reiniciar)\n"
                        "  /status                       # Estado completo do sistema\n"
                        "  /online | /offline            # Ligar / desligar modo NVIDIA\n"
                        "  /config                       # Mostra config\n"
                        "  /config theme dark            # Tema escuro\n"
                        "  /config model nvidia/nemotron-3-ultra  # Modelo padrão\n"
                        "  /config vault ~/meu-vault     # Vault padrão\n"
                        "  /config timeout 60            # Timeout 60s\n"
                        "  /config fallback m1,m2        # Modelos fallback\n"
                        "  /config reset                 # Reset para padrões\n\n"
                        "TAGS\n"
                        "  /tag <caminho> add <tag1> [tag2]  # Adiciona tag(s)\n"
                        "  /tag <caminho> remove <tag>       # Remove tag\n"
                        "  /tag <caminho> set <tag1> [tag2]  # Substitui todas\n"
                        "  /tags                           # Lista todas as tags\n"
                        "  /tags --pasta projetos           # Filtra por pasta\n"
                        "  /tags --prefixo trab             # Autocomplete por prefixo\n\n"
                        "MODELO\n"
                        "  /modelo nvidia/nemotron-3-ultra  # Troca modelo (sessão)\n\n"
                        "NOTAS (usam autocomplete Tab)\n"
                        "  Para criar, ler ou procurar notas, pede por palavras: o modelo usa as ferramentas.\n"
                        "CONVERSA\n"
                        "  /new                  # Nova conversa (limpa histórico atual)\n"
                        "  /delete <id>          # Elimina sessão do histórico\n"
                        "  /historico limpar     # Apaga TODO o histórico (confirmação)\n\n"
                        "OUTROS\n"
                        "  /salvar              # Checkpoint em historico/\n"
                        "  /limpar              # Limpa ecrã\n"
                        "  sair / exit / quit   # Sai (auto-save)\n"
                        "  Ctrl+C               # Pergunta confirmação (2x = força saída)",
                        title="Ajuda", border_style="info"))
                    continue

                if texto.startswith("/modelo "):
                    novo = texto.split(" ", 1)[1].strip()
                    try:
                        cliente = ClienteNVIDIA(modelo=novo)
                        nome_modelo = novo
                        ui.console.print(f"[success]Modelo alterado para:[/success] [info]{novo}[/info]\n")
                    except ErroModeloNVIDIA as e:
                        ui.print_error(f"Erro ao trocar modelo: {e}")
                    continue

                if texto.startswith("/vault"):
                    parts = texto.split()
                    if len(parts) == 1:
                        ui.console.print(f"[info]Vault atual:[/info] {vault_path}")
                    else:
                        novo_vault = parts[1]
                        ui.console.print(f"[info]A trocar vault para {novo_vault}...[/info]")
                        # reinicia loop com novo vault (simples: reinicia processo)
                        ui.console.print("[warning]Reinicie o programa com --vault <path>[/warning]")
                    continue

                if texto.startswith("/config"):
                    parts = texto.split()
                    if len(parts) == 1:
                        ui.show_config()
                    elif parts[1] == "theme" and len(parts) == 3:
                        ui.set_config("theme", parts[2])
                    elif parts[1] == "model" and len(parts) == 3:
                        ui.set_config("model_default", parts[2])
                        ui.console.print("[info]Modelo padrão alterado. Reiniciará na próxima sessão.[/info]")
                    elif parts[1] == "vault" and len(parts) == 3:
                        ui.set_config("vault_default", parts[2])
                        ui.console.print("[info]Vault padrão alterado. Reiniciará na próxima sessão.[/info]")
                    elif parts[1] == "timeout" and len(parts) == 3:
                        try:
                            ui.set_config("timeout", parts[2])
                        except ValueError:
                            ui.print_error("Timeout deve ser um número inteiro (segundos)")
                    elif parts[1] == "fallback" and len(parts) >= 3:
                        models = [m.strip() for m in " ".join(parts[2:]).split(",")]
                        ui.set_config("fallback_models", ",".join(models))
                    elif parts[1] == "tokens" and len(parts) == 3:
                        if parts[2].lower() in ("on", "true", "1", "yes"):
                            ui.set_config("show_tokens", "true")
                            ui.console.print("[success]Contador de tokens ativado.[/success]")
                        elif parts[2].lower() in ("off", "false", "0", "no"):
                            ui.set_config("show_tokens", "false")
                            ui.console.print("[success]Contador de tokens desativado.[/success]")
                        else:
                            ui.print_error("Uso: /config tokens on|off")
                    elif parts[1] == "offline" and len(parts) == 3:
                        if parts[2].lower() in ("on", "true", "1", "yes"):
                            ui.set_config("offline_forcado", "true")
                            ui.console.print("[success]Modo offline forçado ativado (aplica-se ao próximo arranque).[/success]")
                        elif parts[2].lower() in ("off", "false", "0", "no"):
                            ui.set_config("offline_forcado", "false")
                            ui.console.print("[success]Modo offline forçado desativado (aplica-se ao próximo arranque).[/success]")
                        else:
                            ui.print_error("Uso: /config offline on|off")
                    elif parts[1] == "mascote" and len(parts) == 3:
                        if parts[2].lower() in ("on", "true", "1", "yes"):
                            ui.set_config("show_mascote", "true")
                            ui.console.print("[success]Mascote ativado (aplica-se ao próximo arranque).[/success]")
                        elif parts[2].lower() in ("off", "false", "0", "no"):
                            ui.set_config("show_mascote", "false")
                            ui.console.print("[success]Mascote desativado (aplica-se ao próximo arranque).[/success]")
                        else:
                            ui.print_error("Uso: /config mascote on|off")
                    elif parts[1] == "reset":
                        ui.config.data = {**DEFAULTS}
                        ui.config.save()
                        ui.console.print("[success]Config resetado para padrões.[/success]")
                    else:
                        ui.console.print("[warning]Uso:[/warning] /config  |  /config theme dark|light|auto  |  /config model <id>  |  /config vault <path>  |  /config timeout <seg>  |  /config fallback <model1,model2,...>  |  /config tokens on|off  |  /config mascote on|off  |  /config offline on|off  |  /config reset")
                    continue

                if texto.startswith("/memoria"):
                    if not memoria_auto:
                        ui.console.print("[muted]Memória desativada (memoria_auto=false no config)[/muted]")
                        continue
                    assert provider is not None
                    assert indice is not None
                    assert retain is not None
                    parts = shlex.split(texto)
                    if len(parts) == 1:
                        # Status da memória
                        ui.console.print("[info]Memória:[/info]")
                        ui.console.print(f"  Modelo: {provider.modelo}")
                        ui.console.print(f"  Dimensão: {provider.dim}")
                        ui.console.print(f"  Vetores indexados: {indice.n}")
                        ui.console.print(f"  Budget tokens: {config.get('budget_tokens')}")
                        ui.console.print(f"  RRF pesos: {config.get('pesos_rrf')}")
                        continue
                    sub = parts[1]
                    if sub == "reindex":
                        ui.console.print("[info]Reindexando vault...[/info]")
                        rel = retain.retain_vault()
                        ui.console.print(f"  Novas: {rel.novas}, Atualizadas: {rel.atualizadas}, Inalteradas: {rel.inalteradas}, Removidas: {rel.removidas}")
                        ui.console.print(f"  Trechos: {rel.trechos_novos}, Embeddings: {rel.embeddings_novos}")
                        if rel.embeddings_pendentes:
                            ui.console.print(f"  [warning]Embeddings pendentes: {len(rel.embeddings_pendentes)}[/warning]")
                        continue
                    elif sub == "reparar":
                        ui.console.print("[info]Reparando embeddings pendentes...[/info]")
                        rel = retain.retain_vault(reparar=True)
                        ui.console.print(f"  Embeddings recuperados: {rel.embeddings_novos}")
                        if rel.embeddings_pendentes:
                            ui.console.print(f"  [warning]Ainda pendentes: {len(rel.embeddings_pendentes)}[/warning]")
                        continue
                    elif sub == "stats":
                        # Estatísticas do índice
                        total_notas = vault.indexador.con.execute("SELECT COUNT(*) FROM notas").fetchone()[0]
                        total_trechos = vault.indexador.con.execute("SELECT COUNT(*) FROM trechos").fetchone()[0]
                        total_vetores = vault.indexador.con.execute("SELECT COUNT(*) FROM vetores WHERE modelo = ? AND dim = ?", (provider.modelo, provider.dim)).fetchone()[0]
                        ui.console.print(f"  Notas: {total_notas}")
                        ui.console.print(f"  Trechos: {total_trechos}")
                        ui.console.print(f"  Vetores ({provider.modelo}/{provider.dim}): {total_vetores}")
                        continue
                    elif sub == "limpar":
                        if not ui.confirm("Apagar TODOS os dados da memória (vetores, trechos, FTS)? Esta ação não pode ser desfeita.", default=False):
                            continue
                        try:
                            with FerramentasVault(vault_path) as ferramentas:
                                # Apaga vetores
                                vault.indexador.con.execute("DELETE FROM vetores")
                                # Apaga trechos e FTS
                                vault.indexador.con.execute("DELETE FROM trechos_fts")
                                vault.indexador.con.execute("DELETE FROM trechos")
                                vault.indexador.con.execute("DELETE FROM notas WHERE caminho LIKE 'memoria/%'")
                                # Sem isto o reindex julga que as notas já têm trechos.
                                vault.indexador.con.execute("UPDATE notas SET trechos_md5 = NULL")
                                vault.indexador.con.commit()
                                # Limpa índice em memória
                                indice.invalidar()
                            ui.console.print("[success]Memória limpa completamente.[/success]")
                        except Exception as e:
                            ui.console.print(f"[error]Erro ao limpar memória: {e}[/error]")
                        continue
                    else:
                        ui.console.print("[warning]Uso:[/warning] /memoria  |  /memoria reindex  |  /memoria reparar  |  /memoria stats  |  /memoria limpar")
                        continue

                # ==================== GIT / TEMPORAL COMMANDS ====================
                if texto.startswith("/git "):
                    parts = shlex.split(texto)
                    if len(parts) < 2:
                        ui.console.print("[warning]Uso:[/warning] /git init|commit|log|diff|branch|checkout|merge|rebase|travel|blame|bisect|branches|delete-branch")
                        continue
                
                    sub = parts[1]
                
                    if sub == "init":
                        commit_id = git_store.init()
                        ui.console.print("[success]Repositório inicializado[/success]")
                        ui.console.print(f"  Commit inicial: {commit_id[:12]}")
                        continue
                
                    elif sub == "commit":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /git commit \"mensagem do commit\" [--autor user]")
                            continue
                        # Parse message and optional --autor
                        msg_parts = shlex.split(" ".join(parts[2:]))
                        message = msg_parts[0] if msg_parts else ""
                        autor = "chat"
                        if "--autor" in msg_parts:
                            idx = msg_parts.index("--autor")
                            if idx + 1 < len(msg_parts):
                                autor = msg_parts[idx + 1]
                        commit_id = git_store.commit(message, autor)
                        ui.console.print("[success]Commit criado[/success]")
                        ui.console.print(f"  ID: {commit_id[:12]}")
                        ui.console.print(f"  Mensagem: {message}")
                        continue
                
                    elif sub == "log":
                        # Parse optional filters: --autor, --since, --until, --limite
                        autor = None
                        since = None
                        until = None
                        limite = 20
                    
                        msg_parts = parts[2:]
                        i = 0
                        while i < len(msg_parts):
                            if msg_parts[i] == "--autor" and i + 1 < len(msg_parts):
                                autor = msg_parts[i + 1]
                                i += 2
                            elif msg_parts[i] == "--since" and i + 1 < len(msg_parts):
                                since = msg_parts[i + 1]
                                i += 2
                            elif msg_parts[i] == "--until" and i + 1 < len(msg_parts):
                                until = msg_parts[i + 1]
                                i += 2
                            elif msg_parts[i] == "--limite" and i + 1 < len(msg_parts):
                                try:
                                    limite = int(msg_parts[i + 1])
                                except ValueError:
                                    pass
                                i += 2
                            else:
                                i += 1
                    
                        commits = git_store.log(autor=autor, since=since, until=until, limite=limite)
                        if not commits:
                            ui.console.print("[muted]Nenhum commit encontrado.[/muted]")
                        else:
                            ui.console.print(f"[info]Histórico ({len(commits)} commits):[/info]")
                            for c in commits:
                                ui.console.print(f"  {c['id'][:12]} | {c['autor']} | {c['timestamp'][:19]} | {c['message'][:60]}")
                        continue
                
                    elif sub == "diff":
                        if len(parts) < 4:
                            ui.console.print("[warning]Uso:[/warning] /git diff <ref1> <ref2> [--arquivo <path>] [--semantico]")
                            continue
                        ref1 = parts[2]
                        ref2 = parts[3]
                        arquivo = None
                        semantico = False
                    
                        msg_parts = parts[4:]
                        i = 0
                        while i < len(msg_parts):
                            if msg_parts[i] == "--arquivo" and i + 1 < len(msg_parts):
                                arquivo = msg_parts[i + 1]
                                i += 2
                            elif msg_parts[i] == "--semantico":
                                semantico = True
                                i += 1
                            else:
                                i += 1
                    
                        if semantico:
                            if not arquivo:
                                ui.console.print("[warning]--semantico requer --arquivo <path>.[/warning]")
                                continue
                            from mnemo.temporal.diff_service import diff_semantico_entre_refs
                            try:
                                resultado = diff_semantico_entre_refs(
                                    git_store, ref1, ref2, arquivo
                                )
                            except ValueError as exc:
                                ui.console.print(f"[error]{exc}[/error]")
                                continue
                            ui.console.print(f"[info]Diff semântico ({resultado['linguagem']}):[/info]")
                            for m in resultado["mudancas"]:
                                ui.console.print(
                                    f"  {m['tipo'].value}: {m['nome']} "
                                    f"({m['arquivo']}:{m['linha_inicio']}-{m['linha_fim']})"
                                )
                                if m.get("codigo_antigo"):
                                    ui.console.print(f"    - {m['codigo_antigo'][:80]}")
                                if m.get("codigo_novo"):
                                    ui.console.print(f"    + {m['codigo_novo'][:80]}")
                        else:
                            alteracoes = git_store.diff(ref1, ref2)
                            ui.console.print(f"[info]Diff {ref1}..{ref2}:[/info]")
                            for alt in alteracoes:
                                ui.console.print(f"  {alt['status']}: {alt['path']}")
                                if alt.get("patch"):
                                    ui.console.print(alt["patch"])
                        continue
                
                    elif sub == "branch":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /git branch <nome> [--base <ref>]")
                            continue
                        nome = parts[2]
                        base = None
                        msg_parts = parts[3:]
                        if "--base" in msg_parts:
                            idx = msg_parts.index("--base")
                            if idx + 1 < len(msg_parts):
                                base = msg_parts[idx + 1]
                        git_store.branch(nome, base)
                        ui.console.print("[success]Branch criada[/success]")
                        ui.console.print(f"  Nome: {nome}")
                        if base:
                            ui.console.print(f"  Base: {base}")
                        continue
                
                    elif sub == "checkout":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /git checkout <ref>")
                            continue
                        ref = parts[2]
                        if not git_store.checkout(ref):
                            ui.console.print(f"[error]Referência não encontrada: {escape(ref)}[/error]")
                            continue
                        ui.console.print("[success]Checkout realizado[/success]")
                        ui.console.print(f"  Ref: {ref}")
                        continue
                
                    elif sub == "merge":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /git merge <branch> [--strategy AUTO|FAST_FORWARD|NO_FF]")
                            continue
                        branch = parts[2]
                        strategy = "AUTO"
                        msg_parts = parts[3:]
                        if "--strategy" in msg_parts:
                            idx = msg_parts.index("--strategy")
                            if idx + 1 < len(msg_parts):
                                strategy = msg_parts[idx + 1].upper()
                        try:
                            strategy_enum = MergeStrategy[strategy]
                        except KeyError:
                            ui.console.print(f"[error]Estratégia inválida: {strategy}[/error]")
                            ui.console.print(f"[muted]Opções: {', '.join([s.name for s in MergeStrategy])}[/muted]")
                            continue
                        resultado_merge = BranchManager(git_store).merge(branch, git_store.active_branch() or "main", strategy_enum)
                        if not resultado_merge.sucesso:
                            ui.console.print(f"[error]Merge falhou: {resultado_merge.mensagem}[/error]")
                            continue
                        ui.console.print("[success]Merge realizado[/success]")
                        ui.console.print(f"  Branch: {branch}")
                        ui.console.print(f"  Estratégia: {strategy}")
                        if resultado_merge.mensagem:
                            ui.console.print(f"  {escape(resultado_merge.mensagem)}")
                        continue
                
                    elif sub == "rebase":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /git rebase <onto>")
                            continue
                        onto = parts[2]
                        branch_atual = git_store.active_branch()
                        if not branch_atual or not BranchManager(git_store).rebase(branch_atual, onto):
                            ui.console.print("[error]Rebase falhou (branch inválida ou conflitos)[/error]")
                            continue
                        ui.console.print("[success]Rebase realizado[/success]")
                        ui.console.print(f"  Sobre: {onto}")
                        continue
                
                    elif sub == "travel":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /git travel <ref> [--acao checkout|restore|show] [--arquivo <path>]")
                            continue
                        ref = parts[2]
                        acao = "checkout"
                        arquivo = None
                    
                        msg_parts = parts[3:]
                        i = 0
                        while i < len(msg_parts):
                            if msg_parts[i] == "--acao" and i + 1 < len(msg_parts):
                                acao = msg_parts[i + 1]
                                i += 2
                            elif msg_parts[i] == "--arquivo" and i + 1 < len(msg_parts):
                                arquivo = msg_parts[i + 1]
                                i += 2
                            else:
                                i += 1
                    
                        if acao == "checkout":
                            if not time_travel.checkout(ref):
                                ui.console.print(f"[error]Referência não encontrada: {escape(ref)}[/error]")
                                continue
                            ui.console.print(f"[success]Time-travel para {ref}[/success]")
                            ui.console.print(f"  Modo: {'detached' if len(ref) >= 7 else 'attached'}")
                        elif acao == "restore":
                            if not arquivo:
                                ui.console.print("[error]--arquivo obrigatório para restore[/error]")
                                continue
                            if not time_travel.restore_file(arquivo, ref):
                                ui.console.print("[error]Não foi possível restaurar: ficheiro ou referência inválidos[/error]")
                                continue
                            ui.console.print("[success]Arquivo restaurado[/success]")
                            ui.console.print(f"  Arquivo: {arquivo}")
                            ui.console.print(f"  De: {ref}")
                        elif acao == "show":
                            commit = time_travel._show_commit(ref)
                            ui.console.print(f"[info]Commit {ref[:12]}:[/info]")
                            ui.console.print(f"  Autor: {commit.get('autor', 'N/A')}")
                            ui.console.print(f"  Data: {commit.get('timestamp', 'N/A')}")
                            ui.console.print(f"  Mensagem: {commit.get('message', 'N/A')}")
                        else:
                            ui.console.print(f"[error]Ação desconhecida: {acao}[/error]")
                        continue
                
                    elif sub == "blame":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /git blame <arquivo> [--ref <ref>]")
                            continue
                        arquivo = parts[2]
                        ref = None
                        msg_parts = parts[3:]
                        if "--ref" in msg_parts:
                            idx = msg_parts.index("--ref")
                            if idx + 1 < len(msg_parts):
                                ref = msg_parts[idx + 1]
                    
                        blame = time_travel.blame(arquivo, ref)
                        if blame:
                            ui.console.print(f"[info]Blame para {arquivo}:[/info]")
                            for linha in blame[:50]:  # Limita a 50 linhas
                                ui.console.print(f"  {linha}")
                            if len(blame) > 50:
                                ui.console.print(f"  ... ({len(blame)} linhas total)")
                        else:
                            ui.console.print("[muted]Nenhum blame disponível.[/muted]")
                        continue
                
                    elif sub == "bisect":
                        if len(parts) < 5:
                            ui.console.print("[warning]Uso:[/warning] /git bisect <inicio> <fim> <perfil_teste>")
                            ui.console.print("[muted]Perfis: sempre_bom, sempre_mau[/muted]")
                            continue
                        inicio, fim, teste_id = parts[2], parts[3], parts[4]
                        ui.console.print(f"[info]Iniciando bisect: {inicio}..{fim} (perfil: {teste_id})[/info]")
                        try:
                            commit = time_travel.bisect(inicio, fim, teste_id)
                        except ValueError as exc:
                            ui.console.print(f"[error]{exc}[/error]")
                            continue
                        if commit:
                            ui.console.print(f"[success]Commit causador encontrado:[/success] {commit[:12]}")
                        else:
                            ui.console.print("[muted]Não foi possível identificar o commit causador.[/muted]")
                        continue
                
                    elif sub == "branches":
                        branches = branch_manager.list_branches()
                        if branches:
                            ui.console.print(f"[info]Branches ({len(branches)}):[/info]")
                            for b in branches:
                                marca = "*" if b["ativa"] else " "
                                ui.console.print(f"  {marca} {escape(b['nome'])}  {str(b['commit_id'] or '-')[:8]}")
                        else:
                            ui.console.print("[muted]Nenhuma branch encontrada.[/muted]")
                        continue
                
                    elif sub == "delete-branch":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /git delete-branch <nome> [--force]")
                            continue
                        nome = parts[2]
                        force = "--force" in parts
                        if not branch_manager.delete_branch(nome, force):
                            ui.console.print("[error]Não apagada: branch ativa, protegida (main) ou inexistente[/error]")
                            continue
                        ui.console.print("[success]Branch deletada[/success]")
                        ui.console.print(f"  Nome: {nome}")
                        continue
                
                    else:
                        ui.console.print(f"[error]Subcomando git desconhecido: {sub}[/error]")
                        ui.console.print("[muted]Disponíveis: init, commit, log, diff, branch, checkout, merge, rebase, travel, blame, bisect, branches, delete-branch[/muted]")
                        continue

                # ==================== AGENTES ESPECIALIZADOS (F15) ====================
                if texto.startswith("/agente "):
                    if offline_forcado:
                        ui.console.print("[warning]Modo offline: este comando precisa do LLM. Usa /online.[/warning]")
                        continue
                    parts = shlex.split(texto)
                    if len(parts) < 2:
                        ui.console.print("[warning]Uso:[/warning] /agente listar|info|executar|historico")
                        continue
                
                    sub = parts[1]
                
                    if sub == "listar":
                        agentes = listar_agentes_especializados()
                        ui.console.print(f"[info]Agentes Especializados Disponíveis ({len(agentes)}):[/info]")
                        for a in agentes:
                            ui.console.print(f"  [bold]{a['id']}[/bold]: {a['nome']}")
                            ui.console.print(f"    {a['descricao']}")
                            ui.console.print(f"    Capabilities: {', '.join(a['capabilities'])}")
                        continue
                
                    elif sub == "info":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /agente info <agent_id>")
                            continue
                        agent_id = parts[2]
                        info = get_agente_info(agent_id)
                        if info:
                            ui.console.print(f"[info]Agente: {info['nome']} ({info['id']})[/info]")
                            ui.console.print(f"  Descrição: {info['descricao']}")
                            ui.console.print(f"  Capabilities: {', '.join(info['capabilities'])}")
                        else:
                            ui.console.print(f"[error]Agente não encontrado: {agent_id}[/error]")
                        continue
                
                    elif sub == "executar":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /agente executar <agent_id> --input '{\"key\": \"value\"}' [--dry-run] [--timeout N]")
                            continue
                    
                        agent_id = parts[2]
                        info = get_agente_info(agent_id)
                        if not info:
                            ui.console.print(f"[error]Agente não encontrado: {agent_id}[/error]")
                            continue
                    
                        # Parse --input, --dry-run, --timeout
                        input_data = {}
                        dry_run = True
                        timeout = 300
                    
                        # Recusa argumentos que seriam ignorados em silêncio
                        resto = list(parts[3:])
                        sobras = []
                        while resto:
                            arg = resto.pop(0)
                            if arg in {"--input", "--timeout"} and resto:
                                resto.pop(0)
                            elif arg not in {"--dry-run", "--no-dry-run"}:
                                sobras.append(arg)
                        if sobras:
                            ui.console.print(f"[error]Argumento desconhecido: {escape(sobras[0])}[/error]")
                            ui.console.print("[muted]Usa --input '{\"action\": \"scan\", \"codebase_path\": \"pasta\"}'[/muted]")
                            continue

                        # Join remaining parts and parse
                        remaining = " ".join(parts[3:])
                    
                        # Simple JSON input parsing
                        import re
                        input_match = re.search(r'--input\s+(\{.*?\})', remaining)
                        if input_match:
                            try:
                                input_data = json.loads(input_match.group(1))
                            except json.JSONDecodeError:
                                ui.console.print("[error]JSON inválido no --input[/error]")
                                continue
                    
                        if "--dry-run" in remaining:
                            dry_run = True
                        elif "--no-dry-run" in remaining:
                            dry_run = False
                    
                        timeout_match = re.search(r'--timeout\s+(\d+)', remaining)
                        if timeout_match:
                            timeout = int(timeout_match.group(1))
                    
                        # Cria e executa agente
                        ui.console.print(f"[info]Executando agente {agent_id}...[/info]")
                        try:
                            agent = create_specialized_agent(
                                agent_id,
                                None,  # memoria - not needed for most agents
                                recall=recall,
                                reflect=reflect,
                                git_store=git_store,
                                indexador=vault.indexador,
                                cliente_llm=cliente,
                            )
                        except ValueError as e:
                            ui.console.print(f"[error]{e}[/error]")
                            continue
                    
                        task = AgentTask(
                            id=f"cli-{int(time.time())}",
                            agent_id=agent_id,
                            input=input_data,
                            dry_run=dry_run,
                            timeout_seg=timeout,
                        )
                    
                        try:
                            import asyncio
                            result = asyncio.run(asyncio.wait_for(
                                agent.execute_specialized(task),
                                timeout=timeout
                            ))
                        except asyncio.TimeoutError:
                            ui.console.print(f"[error]Timeout após {timeout}s[/error]")
                            continue
                        except Exception as e:
                            ui.console.print(f"[error]Erro ao executar agente: {e}[/error]")
                            continue
                    
                        # Exibe resultado
                        if result.status == "completed":
                            ui.console.print(f"[success]Agente {agent_id} executado com sucesso[/success]")
                            ui.console.print(f"  Tempo: {result.tempo_ms}ms")
                        
                            # Exibe findings se houver
                            if result.findings:
                                ui.console.print(f"  Findings: {len(result.findings)}")
                                for f in result.findings[:10]:
                                    sev = f.get('severidade', 'info')
                                    cat = f.get('categoria', '')
                                    msg = f.get('mensagem', f.get('claim', ''))[:100]
                                    ui.console.print(f"    [{sev}] {cat}: {msg}")
                        
                            # Exibe metricas
                            if result.metricas:
                                ui.console.print(f"  Métricas: {result.metricas}")
                        else:
                            ui.console.print(f"[error]Agente falhou: {result.erro}[/error]")
                    
                        continue
                
                    elif sub == "historico":
                        if len(parts) < 3:
                            ui.console.print("[warning]Uso:[/warning] /agente historico <agent_id>")
                            continue
                        agent_id = parts[2]
                        info = get_agente_info(agent_id)
                        if not info:
                            ui.console.print(f"[error]Agente não encontrado: {agent_id}[/error]")
                            continue
                        ui.console.print(f"[info]Histórico do agente {agent_id}[/info]")
                        ui.console.print("[muted]O histórico persistido está disponível na API; a TUI ainda não o apresenta.[/muted]")
                        continue
                
                    else:
                        ui.console.print(f"[error]Subcomando agente desconhecido: {sub}[/error]")
                        ui.console.print("[muted]Disponíveis: listar, info, executar, historico[/muted]")
                        continue

                if texto == "/memorizar":
                    if offline_forcado or cliente is None:
                        ui.console.print("[warning]Modo offline: este comando precisa do LLM. Usa /online.[/warning]")
                        continue
                    if not memoria_auto:
                        ui.console.print("[muted]Memória desativada (memoria_auto=false no config)[/muted]")
                        continue
                    assert retain is not None
                    ui.console.print("[info]A extrair memórias da conversa...[/info]")
                    propostas = retain.retain_conversa(mensagens, cliente)
                    if not propostas:
                        ui.console.print("[muted]Nenhuma memória para extrair desta conversa.[/muted]")
                        continue
                    ui.console.print(f"[info]Encontradas {len(propostas)} memórias candidatas:[/info]")
                    caminhos_criados = []
                    rascunhos_por_indice.clear()
                    for i, p in enumerate(propostas, 1):
                        status = f" (duplicado, score={p.score_duplicado:.2f})" if p.nota_existente_id else ""
                        ui.console.print(f"  {i}. [{p.tipo}] {p.titulo}{status}")
                        ui.console.print(f"     Tags: {', '.join(p.tags) if p.tags else '(sem tags)'}")
                        if p.caminho:
                            caminhos_criados.append(p.caminho)
                            rascunhos_por_indice[str(i)] = p.caminho
                            ui.console.print(f"     Caminho: [path]{p.caminho}[/path]")
                    if ui.confirm("\nGravar estas memórias como rascunhos?"):
                        ui.console.print("[success]Memórias guardadas como rascunhos em notas/memoria/.[/success]")
                        if caminhos_criados:
                            ui.console.print("[info]Rascunhos criados:[/info]")
                            for n, caminho in enumerate(caminhos_criados, 1):
                                ui.console.print(f"  {n}. [path]{caminho}[/path]")
                        ui.console.print("[info]Confirmar: /confirmar <n> | /confirmar todos | /confirmar <caminho>[/info]")
                        ui.console.print("[info]Rejeitar:  /rejeitar <n> | /rejeitar todos | /rejeitar <caminho>[/info]")
                    else:
                        # Apaga os rascunhos criados se o utilizador cancelar
                        for caminho in caminhos_criados:
                            retain.apagar_rascunho(caminho)
                        rascunhos_por_indice.clear()
                        ui.console.print("[muted]Operação cancelada. Rascunhos apagados.[/muted]")
                    continue

                if texto.startswith("/refletir"):
                    if offline_forcado or cliente is None:
                        ui.console.print("[warning]Modo offline: este comando precisa do LLM. Usa /online.[/warning]")
                        continue
                    if not memoria_auto:
                        ui.console.print("[muted]Memória desativada (memoria_auto=false no config)[/muted]")
                        continue
                    assert retain is not None
                    parts = shlex.split(texto)
                    consolidar = "--bruto" not in parts
                    modo = "bruto (sem consolidação)" if not consolidar else "consolidado por entidade"
                    ui.console.print(f"[info]A refletir sobre a conversa ({modo})...[/info]")
                    propostas = retain.refletir_conversa(mensagens, cliente, consolidar=consolidar)
                    if not propostas:
                        ui.console.print("[muted]Nenhuma observação ou opinião para consolidar.[/muted]")
                        continue
                    ui.console.print(f"[info]Encontradas {len(propostas)} reflexões candidatas:[/info]")
                    rascunhos_por_indice.clear()
                    for i, p in enumerate(propostas, 1):
                        entidade_info = f" | entidade: {p.entidade}" if getattr(p, 'entidade', None) else ""
                        confianca_info = f" | confiança: {p.confianca:.2f}" if getattr(p, 'confianca', 0) > 0 else f" | confiança={p.score_duplicado:.2f}"
                        ui.console.print(f"  {i}. [observacao] {p.titulo}{entidade_info}{confianca_info}")
                        ui.console.print(f"     Tags: {', '.join(p.tags) if p.tags else '(sem tags)'}")
                        if p.caminho:
                            rascunhos_por_indice[str(i)] = p.caminho
                            ui.console.print(f"     Caminho: [path]{p.caminho}[/path]")
                    if ui.confirm("\nGravar estas reflexões como rascunhos?"):
                        ui.console.print("[success]Reflexões guardadas como rascunhos em notas/memoria/reflexao-*.md.[/success]")
                        if rascunhos_por_indice:
                            ui.console.print("[info]Rascunhos criados:[/info]")
                            for n, caminho in rascunhos_por_indice.items():
                                ui.console.print(f"  {n}. [path]{caminho}[/path]")
                        ui.console.print("[info]Confirmar: /confirmar <n> | /confirmar todos | /confirmar <caminho>[/info]")
                        ui.console.print("[info]Rejeitar:  /rejeitar <n> | /rejeitar todos | /rejeitar <caminho>[/info]")
                    else:
                        # Apaga os rascunhos criados se o utilizador cancelar
                        for p in propostas:
                            if p.caminho:
                                retain.apagar_rascunho(p.caminho)
                        rascunhos_por_indice.clear()
                        ui.console.print("[muted]Operação cancelada. Rascunhos apagados.[/muted]")
                    continue

                if texto.startswith("/confirmar"):
                    rascunhos_disco = retain.listar_rascunhos() if retain else []
                    if not memoria_auto:
                        ui.console.print("[muted]Memória desativada (memoria_auto=false no config)[/muted]")
                        continue
                    assert retain is not None
                    parts = shlex.split(texto)
                    if len(parts) < 2:
                        ui.console.print("[warning]Uso:[/warning] /confirmar <n> | /confirmar todos | /confirmar <caminho>")
                        continue
                    selecao = parts[1:]
                    if selecao == ["todos"]:
                        caminhos = list(rascunhos_por_indice.values()) or rascunhos_disco
                    else:
                        caminhos = [
                            rascunhos_por_indice.get(item, item) for item in selecao
                        ]
                    if not caminhos:
                        ui.console.print("[warning]Sem rascunhos selecionados.[/warning]")
                        continue
                    try:
                        resultado = retain.confirmar_rascunhos(caminhos)
                        ui.console.print(f"[success]{resultado['confirmados']} rascunhos confirmados.[/success]")
                        if resultado['erros']:
                            for erro in resultado['erros']:
                                ui.console.print(f"[error]{erro}[/error]")
                        # Limpa apenas os confirmados com sucesso; mantém os que falharam.
                        for caminho in caminhos:
                            if not any(erro.startswith(f"{caminho}: ") for erro in resultado.get('erros', [])):
                                para_remover = [n for n, c in rascunhos_por_indice.items() if c == caminho]
                                for n in para_remover:
                                    del rascunhos_por_indice[n]
                    except Exception as e:
                        ui.console.print(f"[error]Erro ao confirmar: {e}[/error]")
                    continue

                if texto.startswith("/rejeitar"):
                    rascunhos_disco = retain.listar_rascunhos() if retain else []
                    if not memoria_auto:
                        ui.console.print("[muted]Memória desativada (memoria_auto=false no config)[/muted]")
                        continue
                    assert retain is not None
                    parts = shlex.split(texto)
                    if len(parts) < 2:
                        ui.console.print("[warning]Uso:[/warning] /rejeitar <n> | /rejeitar todos | /rejeitar <caminho>")
                        continue
                    selecao = parts[1:]
                    if selecao == ["todos"]:
                        caminhos = list(rascunhos_por_indice.values()) or rascunhos_disco
                    else:
                        caminhos = [
                            rascunhos_por_indice.get(item, item) for item in selecao
                        ]
                    if not caminhos:
                        ui.console.print("[warning]Sem rascunhos selecionados.[/warning]")
                        continue
                    try:
                        resultado = retain.rejeitar_rascunhos(caminhos)
                        ui.console.print(f"[success]{resultado['rejeitados']} rascunhos rejeitados.[/success]")
                        if resultado['erros']:
                            for erro in resultado['erros']:
                                ui.console.print(f"[error]{erro}[/error]")
                        # Limpa os rejeitados com sucesso; os que falharam mantêm-se.
                        for caminho in caminhos:
                            if not any(erro.startswith(f"{caminho}: ") for erro in resultado.get('erros', [])):
                                para_remover = [n for n, c in rascunhos_por_indice.items() if c == caminho]
                                for n in para_remover:
                                    del rascunhos_por_indice[n]
                    except Exception as e:
                        ui.console.print(f"[error]Erro ao rejeitar: {e}[/error]")
                    continue

                if texto.startswith("/timeline"):
                    if not memoria_auto:
                        ui.console.print("[muted]Memória desativada (memoria_auto=false no config)[/muted]")
                        continue
                    assert recall is not None
                    parts = shlex.split(texto)
                    if len(parts) < 2:
                        ui.console.print("[warning]Uso:[/warning] /timeline [--day|--week|--month] [--desde YYYY-MM-DD] [--ate YYYY-MM-DD] [--entidade \"João\"] [--tipo facto] [--top 5]")
                        continue
                
                    granularidade = "day"
                    desde = None
                    ate = None
                    entidade = None
                    tipo = None
                    top_k = 5
                
                    i = 1
                    while i < len(parts):
                        arg = parts[i]
                        if arg == "--day":
                            granularidade = "day"
                        elif arg == "--week":
                            granularidade = "week"
                        elif arg == "--month":
                            granularidade = "month"
                        elif arg == "--desde" and i + 1 < len(parts):
                            desde = parts[i + 1]
                            i += 1
                        elif arg == "--ate" and i + 1 < len(parts):
                            ate = parts[i + 1]
                            i += 1
                        elif arg == "--entidade" and i + 1 < len(parts):
                            entidade = parts[i + 1]
                            i += 1
                        elif arg == "--tipo" and i + 1 < len(parts):
                            tipo = parts[i + 1]
                            i += 1
                        elif arg == "--top" and i + 1 < len(parts):
                            try:
                                top_k = int(parts[i + 1])
                            except ValueError:
                                pass
                            i += 1
                        else:
                            ui.console.print(f"[warning]Opção desconhecida ou sem valor: {escape(arg)}[/warning]")
                            break
                        i += 1
                    if i < len(parts):
                        continue
                
                    ui.console.print(f"[info]Gerando timeline ({granularidade})...[/info]")
                    resultado = recall.timeline(
                        granularidade=granularidade,
                        since=desde,
                        until=ate,
                        entidade=entidade,
                        tipo=tipo,
                        top_k_topicos=top_k,
                    )
                
                    if not resultado["buckets"]:
                        ui.console.print("[muted]Nenhuma memória no período.[/muted]")
                    else:
                        ui.console.print(f"[info]Timeline ({resultado['granularidade']}) — {resultado['periodo']['desde']} a {resultado['periodo']['ate']}[/info]")
                        for bucket in resultado["buckets"]:
                            ui.console.print(f"\n  [bold]{bucket['periodo']}[/bold] ({bucket['inicio']} a {bucket['fim']}) — {bucket['total_notas']} notas")
                            if bucket["tipos"]:
                                ui.console.print(f"    Tipos: {', '.join(f'{k}:{v}' for k,v in bucket['tipos'].items())}")
                            if bucket["entidades_principais"]:
                                ui.console.print(f"    Entidades: {', '.join(bucket['entidades_principais'][:5])}")
                            if bucket["topicos"]:
                                ui.console.print("    Tópicos: " + ", ".join(f'{t["termo"]}({t["freq"]})' for t in bucket["topicos"]))
                    continue

                if texto.lower() in {"/ajuda", "/help"}:
                    ui.console.print(Panel(
                        "NAVEGAÇÃO & HISTÓRICO\n"
                        "  /historico                    # TUI interativa (↑↓, Enter=carregar, q=sair)\n"
                        "  /historico --since 2026-01-01 # TUI filtrada por data\n"
                        "  /historico --model nemotron   # TUI filtrada por modelo\n"
                        "  /historico search python      # Busca textual com preview\n"
                        "  /historico load 2026-09-27    # Carrega sessão e continua conversa\n"
                        "  /historico export backup.json # Exporta tudo para JSON\n"
                        "  /historico export b.json --since 2026-01-01  # Exporta filtrado\n"
                        "  /historico import backup.json # Importa (pula duplicados)\n\n"
                        "VAULT & CONFIG\n"
                        "  /vault                        # Mostra vault atual\n"
                        "  /vault ~/meu-vault            # Troca vault (reiniciar)\n"
                        "  /status                       # Estado completo do sistema\n"
                        "  /online | /offline            # Ligar / desligar modo NVIDIA\n"
                        "  /config                       # Mostra config\n"
                        "  /config theme dark            # Tema escuro\n"
                        "  /config model nvidia/nemotron-3-ultra  # Modelo padrão\n"
                        "  /config vault ~/meu-vault     # Vault padrão\n"
                        "  /config timeout 60            # Timeout 60s\n"
                        "  /config fallback m1,m2        # Modelos fallback\n\n"
                        "TAGS\n"
                        "  /tag <caminho> add <tag1> [tag2]  # Adiciona tag(s)\n"
                        "  /tag <caminho> remove <tag>       # Remove tag\n"
                        "  /tag <caminho> set <tag1> [tag2]  # Substitui todas\n"
                        "  /tags                           # Lista todas as tags\n"
                        "  /tags --pasta projetos           # Filtra por pasta\n"
                        "  /tags --prefixo trab             # Autocomplete por prefixo\n\n"
                        "MODELO\n"
                        "  /modelo nvidia/nemotron-3-ultra  # Troca modelo (sessão)\n\n"
                        "NOTAS (usam autocomplete Tab)\n"
                        "  create_note projetos/plano.md     # Cria nota\n"
                        "  read_note projetos/plano.md       # Lê nota\n"
                        "  append_to_note projetos/plano.md  # Anexa conteúdo\n"
                        "  search python                     # Busca semântica\n"
                        "  list_files projetos/              # Lista pasta\n\n"
                        "CONVERSA\n"
                        "  /new                  # Nova conversa (limpa histórico atual)\n"
                        "  /delete <id>          # Elimina sessão do histórico\n"
                        "  /historico limpar     # Apaga TODO o histórico (confirmação)\n\n"
                        "MEMÓRIA (Retain/Recall/Reflect)\n"
                        "  /memorizar       Extrai memórias da conversa (rascunhos)\n"
                        "  /confirmar <id>          # Confirma rascunho(s) pendente(s)\n"
                        "  /rejeitar <id>          # Elimina rascunho(s) pendente(s)\n"
                        "  /refletir        Consolida observações/opiniões por entidade (rascunhos)\n"
                        "  /refletir --bruto  Extrai observações brutas sem consolidar por entidade\n"
                        "  /git             init, commit, log, diff, branch, checkout, merge, travel\n"
                        "  /agente          listar, info, executar\n"
                        "  /memoria         reindex, reparar, stats, limpar\n"
                        "  /memorizar /refletir /confirmar /rejeitar\n"
                        "  /timeline        Timeline: --day|--week|--month --desde YYYY-MM-DD --ate YYYY-MM-DD --entidade \"João\" --tipo facto --top 5\n\n"
                        "GIT TEMPORAL (Versionamento, Branching, Time-Travel)\n"
                        "  /git init                    # Inicializa repositório\n"
                        "  /git commit \"msg\" [--autor x]  # Cria commit\n"
                        "  /git log [--autor x] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--limite N]\n"
                        "  /git diff <ref1> <ref2> [--arquivo path] [--semantico]\n"
                        "  /git branch <nome> [--base ref]  # Cria branch\n"
                        "  /git checkout <ref>           # Troca branch/commit\n"
                        "  /git merge <branch> [--strategy AUTO|FAST_FORWARD|NO_FF]\n"
                        "  /git rebase <onto>            # Reaplica commits sobre a branch indicada\n"
                        "  /git travel <ref> [--acao checkout|restore|show] [--arquivo path]\n"
                        "  /git blame <arquivo> [--ref ref]  # Anotação por linha\n"
                        "  /git bisect <inicio> <fim> <cmd>  # Busca regressão\n"
                        "  /git branches                 # Lista branches\n"
                        "  /git delete-branch <nome> [--force]  # Deleta branch\n\n"
                        "OUTROS\n"
                        "  /salvar         Grava checkpoint da conversa em historico/\n"
                        "  /limpar         Limpa ecrã\n"
                        "  sair / exit / quit   Sai (auto-save)\n"
                        "  Ctrl+C               Pergunta confirmação (2x = força saída)",
                        title="Ajuda", border_style="info"))
                    continue

                # Mensagem normal do utilizador -> adiciona ao histórico e processa
                if texto.startswith("/"):
                    ui.console.print(
                        f"[warning]Comando desconhecido ou incompleto:[/warning] {escape(texto.split()[0])} (vê /ajuda)"
                    )
                    continue

                mensagens.append({"role": "user", "content": texto})
            
                # Captura título da 1.ª mensagem
                if primeira_msg:
                    conversa_titulo = generate_instant_title(texto)
                    primeira_msg = False

                try:
                    if offline_forcado or cliente is None:
                        ui.console.print("[warning]Modo offline: este comando precisa do LLM. Usa /online.[/warning]")
                        mensagens.pop()
                        continue
                    def _registar_tool(nome_tool: str) -> None:
                        nonlocal metrica
                        metrica = _replace(metrica, ferramentas=metrica.ferramentas + (nome_tool,))
                        ui.atualizar_barra(formatar_barra_turno(metrica))

                    with ui.thinking(
                        detalhe=formatar_barra_turno(metrica),
                        ao_repetir=lambda n, m, e: None,
                    ) as cb_repetir:
                        cliente.ao_repetir = cb_repetir
                        if provider is not None and provider._nvidia is not None:
                            provider._nvidia.ao_repetir = cb_repetir
                        resposta_texto, usage = executar_ciclo_ferramentas(
                            cliente, vault, mensagens,
                            shutdown_check=lambda: shutdown_requested,
                            token_counter=token_counter,
                            ao_tool=_registar_tool,
                            confirmar=lambda pergunta: ui.confirm(pergunta, default=False),
                        )
                    if resposta_texto.startswith("(demasiados pedidos"):
                        ui.print_error(resposta_texto)
                        mensagens.pop()
                        continue
                    ui.print_response(resposta_texto)
                    # O LLM respondeu -> estado central avalia LLM=True e reconecta embeddings
                    definir_estado("resposta_ok")
                    avaliar_estado(confirmar_llm=False)
                    # Atualiza a barra inferior com os tokens reais do turno
                    if config.get("show_tokens"):
                        metrica = _replace(
                            metrica,
                            estado=estado,
                            tokens_turno=token_counter.turn_total,
                            tokens_sessao=token_counter.session_total,
                            segundos=time.monotonic() - t0,
                            em_curso=False,
                        )
                        ui.atualizar_barra(formatar_barra_turno(metrica))
                        token_counter.reset_turn()
                
                    # Verifica citações na resposta (Reflect)
                    if memoria_auto and reflect and contexto_memoria:
                        invalidas = reflect.verificar(resposta_texto, contexto_memoria)
                        if invalidas:
                            ui.console.print(f"[warning]Citações não encontradas no contexto: {', '.join(invalidas)}[/warning]")
                            ui.console.print("[dim]O modelo pode ter inventado estas referências.[/dim]")
                
                    _acrescentar_resposta(mensagens, resposta_texto)
                    usado = getattr(cliente, "ultimo_modelo", None)
                    if isinstance(usado, str) and usado != cliente.modelo:
                        ui.console.print(f"[warning]Respondeu o modelo de reserva {escape(usado)}, não {escape(cliente.modelo)}.[/warning]")


                except KeyboardInterrupt:
                    # Ctrl+C durante backoff ou tool calling: cancela o turno
                    if mensagens and mensagens[-1].get("role") == "user":
                        mensagens.pop()
                    if shutdown_requested:
                        ui.console.print("\n[error]Saída forçada — histórico NÃO gravado[/error]")
                        sys.exit(1)
                    shutdown_requested = True
                    # Aviso imediato: 1º Ctrl+C
                    ui.console.print("\n[warning]Pressione Ctrl+C novamente para sair SEM gravar histórico.[/warning]")
                    # O loop principal vai tratar na próxima iteração
                    continue
                except ErroModeloNVIDIA as e:
                    definir_estado("erro_llm", str(e))
                    mensagens.pop()
                    ui.console.print(f"[error]O modelo não respondeu: {escape(str(e))}[/error]")
                    ui.console.print("[muted]A mensagem não foi guardada. Confirma a chave e a rede (/status, /online).[/muted]")
                    continue

                finally:
                    # Restaura o system message original após cada tentativa.
                    if memoria_auto and contexto_memoria:
                        mensagens[0] = {"role": "system", "content": instrucao_sistema}
                        contexto_memoria = None
            except Exception as e:
                # Um comando com erro não pode fechar o programa nem perder a conversa.
                logging.debug("Erro no turno", exc_info=True)
                del mensagens[inicio_turno:]
                mensagens[0] = {"role": "system", "content": instrucao_sistema}
                ui.console.print(f"[error]Erro: {escape(str(e))}[/error]")


if __name__ == "__main__":
    main()
