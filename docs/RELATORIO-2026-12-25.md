# MNEMO — Relatório de Análise Completa do Projeto

**Data:** 2026-12-25
**Âmbito:** análise de todo o repositório (código, testes, segurança, qualidade, higiene)
**Base:** branch `retain-recall-reflect`, HEAD `cd4c47f`, working tree limpo

---

## 1. Visão Geral

Vault pessoal local-first com notas Markdown, pesquisa híbrida (FTS5 + vetorial), assistente conversacional Nemotron/NVIDIA, API FastAPI, agentes autónomos e versionamento temporal estilo git.

| Métrica | Valor |
|---|---|
| Ficheiros Python | 86 (~23.200 linhas) |
| Testes | **314 passed, 1 skipped** (~30s, idempotente — verificado por execução real) |
| Mypy | 325 erros vs baseline 337 (12 corrigidos desde a última atualização da baseline) |
| Git | Working tree limpo; `.env`, `memoria.db` e artefactos de runtime corretamente ignorados |
| CI | pyflakes + pytest (2x) + mypy baseline — ⚠️ trigger só em push para `retain-recall-reflect` (não corre em `main`) |

Maiores ficheiros: `chat.py` (1538), `api_memoria.py` (1087), `mnemo/temporal/git_like.py` (1072), `mnemo/agentes/especializados/security_analyst.py` (970), `mnemo/memoria/recall.py` (817).

---

## 2. O Que Está Bem

- **Núcleo defensivo sólido**: `Permissoes` (resolve + `is_relative_to`, bloqueia symlinks e path traversal), escrita atómica, backups (`.backups/`) e lixeira (`.lixo/`), `shell=False` em **todos** os subprocessos do projeto (verificado: 0 ocorrências de `shell=True`).
- **Disciplina de segurança pós-auditoria**: raiz fixa dos agentes (`MNEMO_AGENT_ROOT`), auth por token com `hmac.compare_digest` no middleware, `dry_run=true` por omissão, testes adversariais genuínos (`test_raiz_agentes*.py`, `test_auditoria3.py`) que espionam `subprocess.run` — não são testes cosméticos.
- **`git_like.py`** é uma reimplementação simplificada e coerente do modelo git (blob/tree/commit/refs, SHA256, HEAD simbólico/detached, merge three-way real) persistido em SQLite; nunca interage com o binário git. Sem packs/objects, staging area, remotes nem rebase nativo — limitação assumida e documentada.
- **Subsistema de memória funcional**: recall híbrido BM25+vetores com RRF, diversidade e budget; retain com deteção de alterações; reflect com verificação de citações.
- **TUI de histórico**, tags no frontmatter com autocomplete, `TaskManager` persistente com máquina de estados: tudo testado.
- **Sem SSRF**: `URL_BASE` é literal fixo em `modelo_nvidia.py` e `embeddings.py`; nenhum módulo faz rede a partir de input do pedido.
- **Secrets**: só via ambiente (`NVIDIA_API_KEY`, `MNEMO_API_TOKEN`, `NVIDIA_EMBED_MODEL`); nada hardcoded.

---

## 3. Problemas Críticos (P0)

Verificados por leitura direta do código.

### MNEMO-100 🔴 Default de embeddings é uma string de redação
`mnemo/memoria/embeddings.py:50`:
```python
self.modelo = modelo or os.environ.get("NVIDIA_EMBED_MODEL") or "[envsitter: NVIDIA_EMBED_MODEL redacted]"
```
Alguém commitou uma versão redigida do ficheiro. Sem `NVIDIA_EMBED_MODEL` no ambiente, os embeddings falham com um nome de modelo absurdo. **Correção:** usar um default real (ex.: o modelo de embeddings da NVIDIA) ou exigir a variável com erro explícito.

### MNEMO-101 🔴 Escrita de ficheiros `.py` em caminho controlado pelo pedido
`mnemo/agentes/especializados/test_generator.py:187-213`: `root = Path(codebase_path).resolve()` vem do JSON do pedido; `destino.relative_to(root)` confina a `root`, **mas `root` é o próprio ataque**. Com `dry_run=false` e `codebase_path="C:\Users\leona"` escreve ficheiros Python fora do vault. É o único sítio dos agentes onde ainda há `write_text` sem `raiz_agentes()`.

### MNEMO-102 🔴 Leitura arbitrária de ficheiros (exfiltração de conteúdo)
A raiz fixa só é aplicada às ações `verify`/`profile`/`coverage`. Nas ações estáticas, `codebase_path` é usado cru e o conteúdo devolvido nas findings:
- `security_analyst.py:441-458, 718, 801` — lê `.py` e devolve `codigo_trecho=<linha real>` + `arquivo=<abs>`
- `architect.py:172,187`, `doc_writer.py:163,171,586,593`, `refactor.py:179,499,686`, `perf_profiler.py:213,612`, `test_generator.py:173,666`

Exemplo: `POST /memoria/agentes/especializados/security_analyst/executar {"input":{"action":"scan","codebase_path":"C:\\Users\\x\\projeto-secreto"}}` extrai trechos de código alheio. Os testes `test_raiz_agentes*.py` cobrem só `coverage`/`verify`/`profile` — falsa sensação de cobertura total.

### MNEMO-103 🔴 `adaptive.py` muta pesos de classe
`mnemo/memoria/adaptive.py:261-267`: `_adapt_base_weights` atribui a `self.BASE_WEIGHTS[query_type]`, que é um dict **de classe** (linha 112). O "aprendizado" contamina todas as instâncias e sobrevive a `reset_adaptive_weights()`. O singleton global não é thread-safe.

### MNEMO-104 🔴 `task_id` sem restrição UNIQUE na BD
`mnemo/temporal/git_like.py:210` — índice não-único. O modo `sync=true` valida duplicados à aplicação e devolve 409; o modo **assíncrono (padrão) não valida nada** → INSERT duplicado, e os `UPDATE ... WHERE task_id=?` apanham **ambas** as linhas, corrompendo o histórico de dois agentes diferentes. O `WHERE` omite também o `agent_id`.

---

## 4. Problemas Médios (P1)

### Segurança
- **MNEMO-105** — `_mutation_testing` (`test_generator.py:789-803`) valida apenas sintaticamente (`".." not in alvo`, `not is_absolute()`), **não** chama `raiz_agentes()`/`resolver_na_raiz()`, ao contrário de `_analyze_coverage` e `_verify_tests`. Executa `mutmut run` com `cwd` relativo ao CWD do servidor.
- **MNEMO-106** — `bisect` sem teto global de tempo: `GitBisectRequest.timeout: float = 30.0` sem `ge/le` (contrasta com `AgenteExecutarRequest.timeout_seg` que tem `ge=1, le=3600`). Corre até `2·log2(N)` perfis em sequência, cada um com esse timeout, sem lock → DoS trivial com `timeout=1e9`. Corre no threadpool do Starlette, sem concorrência limitada.
- **MNEMO-107** — `mnemo/temporal/test_profiles.py:52` faz `env = dict(os.environ)`: passa `NVIDIA_API_KEY` para os processos de teste do bisect. O irmão `mnemo/agentes/test_profiles.py:133-137` faz whitelist de `PATH/SYSTEMROOT/...`. Duas políticas divergentes no mesmo projeto.
- **MNEMO-108** — Sem rate limiting em nenhum endpoint; `/memoria/limpar` (destrutivo) e `.../executar` (executa código) dependem só do token.
- **MNEMO-109** — `verificar_token()` (`api_memoria.py:356-364`) usa `!=` (não constant-time) e é código morto (o middleware usa `hmac.compare_digest` corretamente). Remover ou alinhar.

### Bugs
- **MNEMO-110** — `retain.py:408`: deduplicação com limiar `if r.score > 0.90`, mas scores RRF ficam em ~0.02 (+recência/confiança ≈ máx 0.27). O limiar nunca dispara: código morto em produção.
- **MNEMO-111** — `multimodal.py`: texto de PDF acrescentado duas vezes ao resultado (`_extract_pdf_pymupdf`, linhas ~161 e ~193); ramo `elif suffix in {'.txt', '.md', '.rst'}` inalcançável (extensões já cobertas no dict anterior); branch PDF de `MultimodalEmbedder.embed` passa `image_path or ""` (sempre `""` para PDFs); `ProjectionHead` com pesos aleatórios não treinados é decorativo.
- **MNEMO-112** — `chunker.py`: conteúdo antes do primeiro cabeçalho `#` é descartado silenciosamente; `nivel` e `PARAGRAFO_RE` são dead code.
- **MNEMO-113** — `indexador._MaterializedCursor.__iter__` itera sempre `self._rows` desde o início, ignorando `_pos` — inconsistência após `fetchone()`/`fetchall()`.
- **MNEMO-114** — `modelo_nvidia.py`: `chat_template_kwargs={"enable_thinking": False}` hardcoded ignora `self.ativar_pensamento`; `_pedido_stream` e `_delay_com_backoff` nunca são chamados (dead code).
- **MNEMO-115** — `TimeTravel.checkout_commit` usa `WHERE id LIKE '{hash}%'` — prefixes ambíguos devolvem o primeiro match arbitrário; `resolve_ref()` do store já trata ambiguidade corretamente. Dois caminhos de checkout inconsistentes.
- **MNEMO-116** — `historico_execucoes_agente` (`api_memoria.py:1125`): `s.git.read_lock if hasattr(s.git, 'read_lock')` — `GitLikeStore` não tem `read_lock`; o ramo é sempre falso.
- **MNEMO-117** — `_execute_agent_bg` (`api_memoria.py:1033-1059`) não trata `asyncio.TimeoutError` separadamente: no caminho sync há tratamento de timeout, no async cai no `except Exception` genérico. Comportamento assimétrico.
- **MNEMO-118** — `retain.retain_conversa` gera `caminho = f"memoria/{titulo.lower()...}.md"` a partir de output do LLM sem sanitizar `/`, `:`, `..` — depende inteiramente do `Permissoes` apanhar (funciona, mas é frágil; `refletir_conversa` sim sanitiza). `multimodal.ContentExtractor` lê caminhos arbitrários sem verificação de permissões (armadilha, atualmente não ligado às ferramentas).

---

## 5. Duplicação e Acoplamento (P2)

- **Frontmatter parsing ×3**: `indexador.separar_frontmatter`/`extrair_tags` e `armazenamento._ler_frontmatter`/`_extrair_tags_do_frontmatter` (quase idênticas, incluindo o truque `valor.replace("'", '"')`).
- **`estimar_tokens` ×2** (`chunker` e `tokens_texto`) com semânticas diferentes para texto vazio (0 vs mínimo 1); ambas expostas no `__init__` de memoria.
- **Esquema SQL duplicado**: `indexador._ESQUEMA` contém trechos/trechos_fts/vetores/meta que `memoria/esquema.py` também cria; `meta_get` ×2.
- **Retry/backoff duplicado** em `modelo_nvidia.ClienteNVIDIA` e `embeddings.NvidiaEmbeddings`.
- **Parsing de datas `since`/`until` triplicado** em recall (`from_query_params`, `recall`, `recall_vetorial`, `timeline`).
- **Fugas de encapsulamento**: `recall`/`retain` usam `indexador._notas_validas()`, `indexador._remover()`, `indice_vetorial._hashes`; `ferramentas` usa `indexador.con`; `construtor_servicos` acede a `retain._indice_vetorial`/`_indice_carregado`; endpoints de agentes falam SQL direto com `s.git._get_connection()` (deveria haver um `ExecucaoRepository`).
- **`mnemo/memoria/__init__.py` importa eagerly `mnemo.colaborativo`** (20+ nomes) — acoplamento indevido; o subsistema de memória não depende conceitualmente disso.
- **API pública inconsistente**: `tarefas.TaskManager` (sem dependências pesadas) não é exportado, enquanto `TokenCounter` é.
- **Type hints mistos**: núcleo usa `typing.List/Dict/Optional`; `memoria/` usa `from __future__ import annotations` + builtins minúsculos, por vezes misturando os dois estilos no mesmo ficheiro. `Any` abusivo onde há tipo conhecido (`Dict[str, Any]` em `ferramentas.executar` e `modelo_nvidia.conversar`; `cliente_llm: Any` em retain — podia ser `Protocol`).

---

## 6. Dead Code (P3)

- `api_memoria.py`: `GitInitRequest` (nunca usado), `verificar_token` + `app.state.verificar_token` + imports `Security`/`HTTPBearer`, parâmetros `background_tasks: BackgroundTasks = BackgroundTasks()` em 4 endpoints (o código usa `s.submit_bg`), `id=pedido.task_id or str(uuid4())` (task_id é obrigatório no Pydantic).
- `mnemo/temporal/test_profiles.registar_perfil()` — zero chamadores.
- `TimeTravel.travel()`, `checkout_commit()`, `TimeTravelState.estado_atual`/`_historico_navegacao` — só tocados por testes.
- `permissoes.read_note` (demo fora do padrão), `esquema.MIGRACAO_NOTAS_MD5`, migração v2→v3 (`pass`), `indexador.ids_permitidos` (TODO obsoleto — `recall._ids_permitidos` reimplementa tudo).
- `test_generator.py:845` — `url.replace(f"{{{param['name']}}}", f"{{{param['name']}}}")` é no-op.
- Imports mortos: `numpy` em recall, `math`/`field` em adaptive, `incrementar_versao_vetores`/`ESQUEMA_VERSAO` em retain, `PermissaoNegada` em armazenamento.
- Stopwords com duplicados ('sobre' ×4) em `recall.timeline`.

---

## 7. Higiene do Repositório

- **Ficheiros de debug commitados por engano** (tracked no git):
  - `agent.md` (66 KB — está no `.gitignore` mas ainda tracked; gitignore não des-tracks ficheiros existentes)
  - `test_export.json` (40 KB), `verify_import.txt`, `teste_embeddings.py`
  - **Correção:** `git rm --cached <ficheiros>` + commit.
- **README desatualizado**: badge e texto dizem "292 testes"; a realidade são 314.
- **Baseline mypy desatualizada**: 325 erros atuais vs baseline 337; o README instrui a atualizar só quando a quantidade diminui — condição cumprida. `python scripts/check_mypy_baseline.py --update-baseline`.
- **CI demasiado restrito**: `on: push: branches: [retain-recall-reflect]` — não corre em pushes para `main`. Alargar para `branches: [main, retain-recall-reflect]`.

---

## 8. Lacunas de Teste

Cobertura genuína e não cosmética nas áreas já auditadas (raiz dos agentes, RCE, auth, git temporal, recall). Lacunas concretas:

1. **`codebase_path` fora da raiz nos scans** (`security_analyst`, `architect`, `doc_writer`, `refactor`, `perf_profiler`) — é exatamente onde vive MNEMO-102.
2. **`_mutation_testing`** e `output_dir` de `_generate_tests` (MNEMO-105/101).
3. **`restore_file` com path traversal** — só o caminho feliz está testado (`test_temporal.py:227`); é o único write fora de `notas/`.
4. **Bisect via API** (timeout, perfil desconhecido, ancestralidade inválida) — só testes unitários em `test_fases_auditoria`.
5. **Corrida assíncrona de agentes** com `task_id` duplicado (`test_task_id_duplicado_da_409` usa `?sync=true`; o ramo default `sync=false` fica sem cobertura — MNEMO-104).
6. **`colaborativo/` não tem um único ficheiro de teste** (~960 linhas: CRDT yjs/automerge, sync, conflitos, workspaces).
7. **`chat_ui.py` (700 linhas) sem testes** — `export_history`, `import_history`, parsing de `load_history_session`.
8. Fixtures locais duplicadas em `test_auditoria3.py`/`test_fases_auditoria.py` em vez de partilhar `conftest.py` (que tem 2 linhas).

---

## 9. Recomendações Prioritárias

| # | Prioridade | Ação | Ref. |
|---|---|---|---|
| 1 | Imediato | Corrigir default redigido em `embeddings.py:50` | MNEMO-100 |
| 2 | Segurança | Aplicar `raiz_agentes()` a **todas** as ações dos agentes (scans incluídos) + testes adversariais dessa fronteira | MNEMO-101, 102, 105 |
| 3 | Correções | `UNIQUE` em `task_id`; mutação de classe em `adaptive.py`; limiar morto em `retain.py` | MNEMO-103, 104, 110 |
| 4 | Segurança | Teto global de tempo no bisect + whitelist de env nos test profiles | MNEMO-106, 107 |
| 5 | Higiene | `git rm --cached` dos ficheiros de debug; atualizar baseline mypy; corrigir contagem do README; alargar trigger do CI a `main` | §7 |
| 6 | Médio prazo | Deduplicar frontmatter/esquema/retry/datas; decidir o destino de `multimodal.py` e `colaborativo/` (testar ou remover) | §5, §8 |
| 7 | Médio prazo | Corrigir bugs restantes (multimodal, chunker, cursor, modelo_nvidia, checkout) | MNEMO-111 a 118 |

---

## 10. Metodologia

Análise estática completa do repositório (leitura direta de todos os módulos core, API, agentes e temporal) + execução real da suite de testes (`python -m pytest tests/ -q` → 314 passed, 1 skipped, 29.6s) + verificação da baseline mypy (`scripts/check_mypy_baseline.py` → 325 atuais vs 337 baseline) + inspeção do estado git. Todos os problemas P0/P1 listados foram verificados por leitura do código-fonte com referência a ficheiro e linha.

*Relatório gerado por análise automatizada; recomenda-se revisão humana antes de agir sobre as correções de segurança.*