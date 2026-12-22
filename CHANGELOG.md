# Changelog

Todas as mudanças notáveis neste projeto serão documentadas neste arquivo.

O formato é baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.0.0/),
e este projeto adere ao [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Não Lançado]

### Correções (verificação de 2026-12-22)
- Os agentes `test_generator` (ação `coverage`), `refactor` e `perf_profiler` já não aceitam como "raiz permitida" o `codebase_path` do pedido: a raiz é fixa (`MNEMO_AGENT_ROOT` ou o diretório de trabalho do servidor) e caminhos fora dela, incluindo via symlink, são recusados. Antes, um pedido forjado fazia o pytest carregar um `conftest.py` ou o `py-spy` executar um script em qualquer diretório
- A raiz por omissão deixa de ser o diretório de trabalho do servidor (uma API arrancada a partir da pasta do utilizador permitia executar qualquer `conftest.py` dessa árvore): passa a ser a pasta do projeto MNEMO, ou exige `MNEMO_AGENT_ROOT` num pacote instalado. Raízes demasiado largas (raiz do disco, pasta do utilizador e ancestrais) são recusadas
- `coverage_file` é lido apenas dentro da raiz, e `dry_run=true` deixa de ler ficheiros
- `POST /memoria/git/blame` sem `ref` (ou com `null`) usa `HEAD` em vez de devolver 500

### Segurança e correções (terceira auditoria, 2026-12-19)
- Eliminada execução arbitrária de comandos via agentes (`refactor`, `perf_profiler`, `test_generator`): apenas perfis registados, `shell=False`, `dry_run` respeitado
- API com autenticação opcional via `MNEMO_API_TOKEN` (excepto `/health`); aviso quando exposta fora de loopback
- `POST /memoria/limpar` exige `?confirm=true`
- Corrigidos 12 nomes indefinidos em runtime (pyflakes 38 → 0)
- API arranca sem chave NVIDIA/rede com embeddings locais
- Recall: FTS5 com OR e stopwords, títulos indexados, índice vetorial carregado no arranque, cache de permissões, datas inválidas → 422
- Validação de nomes de branch; commits parciais (`arquivos`) rejeitados com 422
- Suite de testes idempotente (`tests/generated` excluído)
- Extras `ts`/`dev` declarados, workflow CI com pyflakes + pytest (2x) + mypy
- README atualizado (276 testes, ficheiros reais); `gitlike.db` removido do tracking

### Adicionado
- Sistema de histórico navegável com TUI interativa (`/historico`)
- Filtros de histórico por data (`--since`, `--until`) e modelo (`--model`)
- Busca textual no histórico (`/historico search <termo>`)
- Carregamento de sessão anterior (`/historico load <id>`)
- Exportação de histórico para JSON (`/historico export <arquivo.json>`)
- Importação de histórico de JSON (`/historico import <arquivo.json>`)
- Comando `/status` com painel de informações do vault
- Autocomplete contextual de paths (Tab-complete para create_note, read_note, etc.)
- Validação de configuração na inicialização (vault, API key, pastas permitidas)
- Painel de ajuda reestruturado (`/ajuda`) com exemplos copy-paste
- 29 novos testes de integração para histórico (`tests/test_historico.py`)
- Type hints completos com `mypy --strict` nos módulos core (`mnemo/`, `config.py`)

### Alterado
- `chat_ui.py`: Adicionadas classes `HistoryBrowser`, `PathCompleter`, métodos de export/import
- `chat.py`: Novos handlers para comandos de histórico, status, autocomplete
- `config.py`: Validação de configuração na inicialização
- `README.md`: Documentação dos novos comandos e funcionalidades

### Corrigido
- Tratamento de erros em importação de histórico (formato inválido, duplicados)
- Filtros de data no histórico com fallback para mtime
- Autocomplete respeita apenas pastas permitidas

### Auditoria 2026-12-17 (Git Temporal, tarefas e consistência)
- `GitLikeStore`: estado de HEAD persistente (`repo_state`) com branch ativa e detached HEAD; `commit()` atualiza apenas a branch correta; `checkout()` normaliza refs, deteta alterações locais e restaura exatamente o snapshot (cria/modifica/remove ficheiros versionados, preserva não versionados e protege paths)
- `init()` cria commit do estado real; snapshot usa bytes reais do working tree
- `diff()` real com contrato único `{"files": [{path, status, patch, ...}]}`; `read_file()` resolve refs canonicamente
- `merge()` real de três vias com ancestral comum, fast-forward (`merged_ff`) e deteção de conflitos (sem commit falso)
- `BranchManager`: listagem/eliminação reais de branches, merge delegado, rebase e cherry-pick que recriam commits
- `TimeTravel`: `history`, `blame`, `bisect`, `diff_temporal` e `restore_file` reais; erros explícitos em vez de sucessos falsos
- `SemanticDiff`: `diff_service.py` centraliza leitura de conteúdos reais e deteção de linguagem por extensão; API, TUI e Code Reviewer sem chamadas com strings vazias; corrigido `arquivo` vazio e falsos positivos por número de linha
- `TaskManager`: persistência SQLite, UUIDs, limites de fila, cancelamento, estados `cancelled/interrupted`, transições válidas e shutdown gracioso
- API: argumentos nomeados no merge, rebase real, códigos HTTP corretos (400/404/409) em checkout/merge/rebase/time-travel; validação de paths em confirmar/rejeitar
- SQLite: `/memoria/limpar` e `/memoria/stats` usam transações atómicas com snapshot coerente
- TUI: seleção estável de rascunhos por número com limpeza após confirmar/rejeitar/cancelar
- Testes: `tests/test_fases_auditoria.py` com 20 testes de regressão; total 268 testes aprovados

## [1.0.0] - 2026-09-20

### Adicionado
- Vault pessoal com notas Markdown
- Pesquisa full-text com SQLite FTS5
- Indexação incremental com remoção de diacríticos
- Cliente NVIDIA Nemotron (OpenAI-compatível)
- Loop de tool-calling com 5 ferramentas: search, read_note, create_note, append_to_note, list_files
- Interface REPL com Rich + prompt_toolkit
- Temas de cores (auto, dark, light)
- Configuração persistente em `~/.mnemo/config.json`
- Sistema de permissões com whitelist de pastas
- Backups automáticos (`.backups/`) e lixeira (`.lixo/`)
- 56 testes unitários e de integração

### Componentes Core
- `mnemo/permissoes.py` — Whitelist, path traversal protection
- `mnemo/armazenamento.py` — CRUD atômico, backups, lixo
- `mnemo/indexador.py` — SQLite FTS5, prefix search, diacríticos
- `mnemo/ferramentas.py` — 5 ferramentas do agente
- `mnemo/modelo_nvidia.py` — Cliente HTTP streaming + non-streaming
- `chat.py` — Loop principal, histórico de mensagens
- `chat_ui.py` — UI rica, spinners, formatação
- `config.py` — Configuração persistente