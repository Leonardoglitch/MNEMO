# MNEMO — Vault Pessoal com IA

![Mascote MNEMO](assets/mnemo.png)

Plataforma local-first para notas Markdown com pesquisa semântica e assistente conversacional (Nemotron/NVIDIA).

![Tests](https://img.shields.io/badge/tests-401%20passing-brightgreen)
![Mypy](https://img.shields.io/badge/mypy--strict-core%20project-blue)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

## Arquitetura

```mermaid
graph TD
    A[chat.py / chat_ui.py] --> B[FerramentasVault]
    A --> M[mnemo/memoria]
    A --> T[mnemo/temporal]
    A --> G1[mnemo/agentes]
    API[api_memoria.py] --> M
    API --> T
    API --> G1
    API --> CO[mnemo/colaborativo]
    B --> C[Permissoes]
    B --> D[Armazenamento]
    B --> E[Indexador]
    D --> F[(.backups/ .lixo/)]
    E --> G[(.vault/index.db)]
    C --> H[.vault/config.json]
```

## Estrutura do Projeto

```
MNEMO/
├── src/mnemo/          # pacote Python (layout src)
│   ├── __init__.py
│   ├── api/            # API FastAPI (app.py)
│   ├── cli/            # CLI interativo (app.py, ui.py)
│   ├── agentes/        # agentes autónomos e especializados
│   ├── colaborativo/   # fluxos colaborativos / multi-utilizador
│   ├── memoria/        # subsistema Retain / Recall / Reflect
│   ├── temporal/       # git-like, branching, time-travel, diff semântico
│   ├── armazenamento.py
│   ├── barra.py        # barra de estado do chat
│   ├── config.py       # Config persistente (~/.mnemo/config.json)
│   ├── estado.py       # estado da ligação e resumo do painel
│   ├── ferramentas.py
│   ├── indexador.py
│   ├── modelo_nvidia.py
│   └── permissoes.py
├── tests/              # 402 testes pytest (401 passed, 1 skipped)
├── vault-teste/        # vault de demonstração (commit-safe)
├── pyproject.toml      # dependências e entrypoints (mnemo, mnemo-api)
├── .env.example        # template de variáveis
└── .gitignore
```

## Instalação

```bash
git clone https://github.com/Leonardoglitch/MNEMO.git
cd MNEMO
pip install -e .          # instala dependências (rich, prompt_toolkit)
# Python 3.9+
```

## Configuração

```bash
cp .env.example .env
# edite .env e insira sua chave:
# NVIDIA_API_KEY=nvapi-...
# Opcional: escolha o modelo (padrão: nvidia/nemotron-3-super-120b-a12b)
# NVIDIA_MODEL=nvidia/nemotron-3-ultra
```

A configuração persistente fica em `~/.mnemo/config.json` (criado automaticamente).
Pode definir vault/modelo/tema padrão via CLI e gravar com `--save-config`.
As instruções do assistente ficam em `~/.mnemo/soul.md`: o ficheiro é criado
automaticamente na primeira execução com as instruções padrão e pode ser editado
para personalizar o comportamento do assistente. Se não puder ser lido, o MNEMO
avisa e usa as instruções padrão.
O mascote pixel art acompanha o painel de boas-vindas. O estado da ligação à NVIDIA é mostrado
na barra inferior (sem fazer chamadas de rede ao arranque — a primeira verificação acontece na
primeira mensagem, com `timeout_verificacao_s=3`):

| Estado na barra | Significado |
|---|---|
| `● A verificar…` | Ainda não foi feita a primeira verificação; o MNEMO arranca em modo local. |
| `● Online` | LLM **e** embeddings NVIDIA operacionais: conversa e pesquisa híbrida (texto + semântica). |
| `● Pesquisa só por texto` | O LLM responde, mas os embeddings NVIDIA não estão disponíveis: a memória usa só pesquisa lexical (FTS5 / palavras-chave), sem busca por significado. |
| `● Sem ligação ao modelo` | O LLM NVIDIA não responde: os comandos locais do vault (`/historico`, `/git`, notas, tags) continuam disponíveis, mas não é possível conversar. |
| `● Offline (manual) · /online` | Modo offline forçado por `/offline` ou `--offline`; nenhum pedido é feito à NVIDIA até `/online`. |

Após uma verificação falhada, o MNEMO só volta a tentar na mensagem seguinte passados
`intervalo_reconexao_s` (300 s, por omissão), ou imediatamente com `/online`.
Para ocultar o mascote use `--no-mascote` ou `/config mascote off` (reativa com `/config mascote on`).
Use `/status` para o estado detalhado, `/online` e `/offline` para alternar,
ou `--offline` / `/config offline on` para arrancar sempre em modo local.

## Início rápido da API

Por omissão, a API usa `vault-teste` e escuta apenas em `127.0.0.1`. Para escolher outro vault, define `MNEMO_VAULT` antes de arrancar:

```bash
export MNEMO_VAULT="$HOME/meu-vault"
uvicorn mnemo.api.app:app --host 127.0.0.1 --port 8000
curl http://127.0.0.1:8000/health
curl -X POST 'http://127.0.0.1:8000/memoria/retain/vault?sync=true'
curl --get --data-urlencode 'consulta=plano do projeto' http://127.0.0.1:8000/memoria/recall
curl -X POST 'http://127.0.0.1:8000/memoria/retain/vault?sync=false'
curl http://127.0.0.1:8000/memoria/tasks
```

Se configuraste `MNEMO_API_TOKEN`, acrescenta `-H 'Authorization: Bearer <token>'` a cada chamada protegida acima; `/health` não exige token. A resposta assíncrona de Retain inclui `task_id`; consulta `/memoria/tasks/<task_id>` para ver estado e resultado dessa execução.

Retain e Recall funcionam sem chave NVIDIA em modo local; embeddings semânticos e operações com LLM requerem `NVIDIA_API_KEY`. Se definires `MNEMO_API_TOKEN`, envia `-H 'Authorization: Bearer <token>'` nas chamadas, exceto em `/health`.

Sem `MNEMO_API_TOKEN`, a API recusa clientes remotos por predefinição. Define `MNEMO_API_TOKEN` antes de expor a API. `MNEMO_ALLOW_REMOTE=1` desativa a recusa para acesso remoto sem token e só deve ser usado numa rede confiável. Atrás de proxy, configura a autenticação no próprio proxy: a API identifica o endereço do cliente TCP direto.

### Raiz de execução dos agentes

Os agentes que executam testes ou profilers (`refactor`, `test_generator`, `perf_profiler`) só correm dentro de uma **raiz fixa**, definida pelo servidor e nunca pelo pedido. A raiz é escolhida assim:

1. `MNEMO_AGENT_ROOT`, se estiver definida;
2. senão, a pasta do projeto MNEMO (onde está o `pyproject.toml`). **Não** depende da pasta a partir da qual a API foi arrancada;
3. num pacote instalado sem a pasta do projeto, tens de definir `MNEMO_AGENT_ROOT` (sem ela os agentes recusam executar).

```bash
export MNEMO_AGENT_ROOT="$HOME/meu-projeto"   # Windows: setx MNEMO_AGENT_ROOT "C:\Users\tu\meu-projeto"
```

**Aponta a raiz para a pasta do projeto, não para uma área grande.** O pytest executa o `conftest.py` e os testes que encontra dentro da raiz, por isso tudo o que está lá pode ser executado por um pedido. Por segurança, o MNEMO recusa raízes demasiado largas: a raiz do disco (`/`, `C:\`), a pasta do utilizador (`C:\Users\tu`) e qualquer pasta que a contenha. `codebase_path`, `test_path` e `coverage_file` são relativos à raiz, e caminhos que a deixem (incluindo por symlink) são recusados com `erro: Caminho fora da raiz permitida dos agentes`.

## Inicializando um Vault

### Opção 1: Vault de Demonstração (rápido)
```bash
# Usa o vault-teste/ já incluído no repo
mnemo --vault vault-teste
```

### Opção 2: Criar Vault Novo (recomendado)
```bash
# 1. Cria estrutura completa em ~/meu-vault
python -c "
from mnemo import Permissoes, Armazenamento, Indexador
from pathlib import Path

vault = Path('~/meu-vault').expanduser()
vault.mkdir(parents=True, exist_ok=True)

# Configuração do vault
config = {
    'versao': 1,
    'todas_as_pastas': False,
    'pastas_permitidas': ['projetos', 'estudo', 'pessoal', 'historico']
}
(vault / '.vault').mkdir(exist_ok=True)
(vault / '.vault' / 'config.json').write_text(
    __import__('json').dumps(config, indent=2), encoding='utf-8'
)

# Cria pastas de notas
for pasta in config['pastas_permitidas']:
    (vault / 'notas' / pasta).mkdir(parents=True, exist_ok=True)

# Inicializa índice
perms = Permissoes(str(vault))
idx = Indexador(perms)
print('Indexados:', idx.reindexar_tudo(), 'arquivos')
print('Vault criado em:', vault)
"

# 2. Inicia o chat
mnemo --vault ~/meu-vault
```

### Opção 3: Vault Mínimo (manual)
```bash
mkdir -p ~/meu-vault/notas/projetos
mkdir -p ~/meu-vault/.vault

cat > ~/meu-vault/.vault/config.json << 'EOF'
{
  "versao": 1,
  "todas_as_pastas": false,
  "pastas_permitidas": ["projetos", "historico"]
}
EOF

mnemo --vault ~/meu-vault
```

### Estrutura Criada
```
meu-vault/
├── .vault/
│   ├── config.json          # config do vault (pastas permitidas)
│   └── index.db             # SQLite FTS5 (criado ao indexar)
├── notas/
│   ├── projetos/            # pasta permitida
│   ├── estudo/              # pasta permitida
│   ├── pessoal/             # pasta permitida
│   └── historico/           # pasta permitida (checkpoints /salvar)
└── .backups/                # backups automáticos (criado ao escrever)
    └── projetos/
└── .lixo/                   # lixeira (criado ao apagar)
    └── projetos/
```

### Salvando Configuração como Padrão
```bash
# Após criar o vault, define como padrão
mnemo --vault ~/meu-vault --save-config

# Da próxima vez, basta:
mnemo
```

## Testes

```bash
python -m pytest tests/ -v
# 402 testes coletados (401 passed, 1 skipped): ver secção "Estrutura de Testes"
# A suite é idempotente: pode ser executada duas vezes seguidas sem limpeza.
```

## Desenvolvimento

### Type Checking (mypy)

```bash
# Os módulos alterados passam em mypy strict:
python -m mypy mnemo/temporal/git_like.py mnemo/temporal/branching.py \
  mnemo/temporal/time_travel.py mnemo/temporal/diff_semantico.py \
  mnemo/tarefas.py mnemo/indexador.py
# O projeto completo ainda tem erros de tipagem pendentes (baseline 322).
# CI: pyflakes, pytest (2x) e mypy bloqueia erros novos face à baseline.
```

A baseline está em `mypy-baseline.json`, com mypy fixado em `2.5.0`. O CI falha se surgir um diagnóstico novo e permite reduções. Só atualize a baseline quando a quantidade de erros diminuir:

```bash
python scripts/check_mypy_baseline.py
python scripts/check_mypy_baseline.py --update-baseline
```

### Estrutura de Testes

```
tests/
├── test_agentes.py              # Agentes autónomos F12
├── test_agentes_especializados.py  # CodeReviewer, Research, Architect, etc.
├── test_api.py                  # API FastAPI (health, retain, recall, reflect)
├── test_chat.py                 # Loop tool-calling, comandos
├── test_ferramentas.py          # Ferramentas do agente
├── test_historico.py            # Histórico: TUI, busca, filtros, export/import
├── test_indexador.py            # FTS5, reindexação, diacríticos
├── test_modelo_nvidia.py        # Cliente HTTP, streaming
├── test_recall_avancado.py      # Filtros, ranking, explicabilidade
├── test_recall_vetorial.py      # Pesquisa vetorial
├── test_reflect_consolidacao.py # Consolidação de reflexões
├── test_regressoes_relatorio.py # Regressões (1ª auditoria)
├── test_regressoes_relatorio2.py # Regressões (2ª auditoria)
├── test_auditoria3.py           # Regressões (3ª auditoria)
├── test_retain_deteccao.py      # Deteção de alterações
├── test_tags.py                 # Tags: armazenamento, indexador, ferramentas
├── test_temporal.py             # GitLikeStore, branching, time_travel, diff
└── test_timeline.py             # Linha temporal
```

**Total: 402 testes coletados (401 passed, 1 skipped)** (confirmado por execução real)

### Convenções de Código

- **Type hints**: Obrigatórios em módulos core (`mnemo/`, `config.py`)
- **Testes**: Um arquivo por módulo, classes `Test<Feature>`, fixtures em `conftest.py` (futuro)
- **Commits**: Imperativos, prefixos `feat:`, `fix:`, `docs:`, `refactor:`, `test:`
- **Formatação**: Black (line-length=100), isort (profile=black)

### Adicionando Nova Ferramenta

1. Implementar em `mnemo/ferramentas.py` (função + schema OpenAI)
2. Registrar em `FerramentasVault.get_tool_definitions()`
3. Adicionar handler em `chat.py` no loop de tool-calling
4. Criar testes em `tests/test_ferramentas.py`
5. Executar `python -m pytest tests/ -v && python -m mypy --strict mnemo/ferramentas.py`

## Uso Rápido

```bash
# Indexar vault de teste
python -c "from mnemo import Permissoes, Indexador; i=Indexador(Permissoes('vault-teste')); print(i.reindexar_tudo())"

# Chat interativo (modelo padrão)
mnemo --vault vault-teste

# Chat com modelo específico via CLI
mnemo --vault vault-teste --modelo nvidia/nemotron-3-ultra

# Definir vault/modelo padrão e gravar config
mnemo --vault vault-teste --modelo nvidia/nemotron-3-ultra --save-config

# A partir daí basta:
mnemo
```

### Comandos REPL

| Comando | Descrição |
|---------|-----------|
| `/salvar` | Grava checkpoint da conversa em `historico/YYYY-MM-DD_HH-MM.md` |
| `/historico` | **Abre navegador interativo (TUI)** — setas ↑↓, Enter=carregar, q/Esc=sair |
| `/historico --since YYYY-MM-DD --until YYYY-MM-DD --model <id>` | Lista filtrada por data/modelo |
| `/historico search <termo>` | Busca termo no histórico com preview contextual |
| `/historico load <id>` | Carrega sessão anterior e continua conversa |
| `/historico export <arquivo.json> [--since ...] [--until ...] [--model ...]` | Exporta histórico para JSON |
| `/historico import <arquivo.json>` | Importa histórico de JSON (pula duplicados) |
| `/vault` | Mostra vault atual |
| `/vault <path>` | Indica como trocar vault (reiniciar com `--vault`) |
| `/modelo <id>` | Troca modelo NVIDIA (ex.: `/modelo nvidia/nemotron-3-ultra`) |
| `/status` | Mostra estado detalhado da ligação, memória (Retain/Recall/Reflect) e git temporal |
| `/limpar` | Limpa ecrã e reimprime o painel de boas-vindas |
| `/config` | Mostra configuração atual |
| `/config theme dark|light|auto` | Altera tema de cores (persiste) |
| `/config tokens on|off` | Ativa/desativa contador de tokens |
| `/tag <caminho> add <tag1> [tag2]...` | Adiciona tag(s) à nota |
| `/tag <caminho> remove <tag>` | Remove tag da nota |
| `/tag <caminho> set <tag1> [tag2]...` | Substitui todas as tags da nota |
| `/tags` | Lista todas as tags com contagem |
| `/tags --pasta projetos` | Filtra tags por pasta |
| `/tags --prefixo trab` | Autocomplete por prefixo |
| `/ajuda` / `/help` | Lista comandos |
| `sair` / `exit` / `quit` | Termina a conversa (auto-save) |
| `Ctrl+C` | Pergunta confirmação (S/n); 2× Ctrl+C = saída forçada sem salvar |

### Modelos disponíveis na NVIDIA

- `nvidia/nemotron-3-ultra` — maior, mais capaz
- `nvidia/nemotron-3-super-120b-a12b` — **padrão**, equilíbrio custo/qualidade
- `nvidia/nemotron-4-340b-instruct` — novo, bom para tool-calling
- `nvidia/llama-3.1-nemotron-70b-instruct` — pesos abertos

### Temas de cores

- `auto` (padrão) — detecta terminal escuro/claro
- `dark` — fundo escuro
- `light` — fundo claro

Definir via CLI: `mnemo --theme dark` ou no REPL: `/config theme dark`.

### Saída com Ctrl+C (SIGINT/SIGTERM)

O chat trata sinais de interrupção de forma segura:

| Ação | Comportamento |
|------|---------------|
| **Ctrl+C** (1ª vez) | Pergunta: `Sair e gravar histórico? (S/n)` — Enter/S = salva e sai; `n` = continua |
| **Ctrl+C** (2ª vez rápida) | Saída forçada imediata — **histórico NÃO gravado** |
| `kill <pid>` (SIGTERM) | Mesmo comportamento do 1º Ctrl+C |
| Durante chamada de ferramenta | Termina a ferramenta atual e pergunta confirmação no próximo ciclo |

> **Dica:** Use `sair` / `exit` / `quit` para saída normal com auto-save garantido.

### Contador de Tokens

Opcional — exibe uso de tokens (prompt, completion, total) por turno e acumulado na sessão.

| Comando | Descrição |
|---------|-----------|
| `/config tokens on` | Ativa exibição de tokens após cada resposta |
| `/config tokens off` | Desativa (padrão) |

**Exemplo de saída:**
```
Turn: 245 tokens (prompt: 180, completion: 65) | Session: 1,234 tokens (prompt: 900, completion: 334)
```

> **Nota:** Conta tokens de tool calls (enviados no contexto). Reset a cada nova conversa. Confia nos valores retornados pela API NVIDIA.

### Tags

Sistema de etiquetas para organização e descoberta de notas. Tags são armazenadas no frontmatter YAML (`tags: [tag1, tag2]`) e indexadas no SQLite para busca rápida.

| Comando | Descrição |
|---------|-----------|
| `/tag <caminho> add <tag1> [tag2]...` | Adiciona tag(s) à nota |
| `/tag <caminho> remove <tag>` | Remove tag da nota |
| `/tag <caminho> set <tag1> [tag2]...` | Substitui todas as tags da nota |
| `/tags` | Lista todas as tags com contagem |
| `/tags --pasta projetos` | Filtra tags por pasta |
| `/tags --prefixo trab` | Autocomplete por prefixo |

**Exemplos:**
```bash
/tag projetos/reuniao.md add trabalho urgente
/tag projetos/reuniao.md remove urgente
/tag projetos/reuniao.md set trabalho reuniao importante
/tags --pasta projetos --prefixo trab
```

**Busca por tags (via agente):**
```bash
# Busca notas com AMBAS as tags (AND)
Tu: Busca notas com tags trabalho e reuniao

# Busca notas com PELO MENOS UMA das tags (OR)
Tu: Busca notas com tags trabalho ou estudo
```

**Funcionalidades:**
- Tags normalizadas (lowercase, sem espaços, deduplicadas, ordenadas)
- Armazenadas no frontmatter YAML: `tags: [tag1, tag2]`
- Indexadas na tabela `nota_tags` para busca O(log n)
- Autocomplete no REPL: `/tag projetos/nota.md add <Tab>`

### Histórico Navegável (TUI)

O comando `/historico` sem argumentos abre uma **interface interativa (TUI)** com navegação por setas:

```
┌─────────────────────────────────────────────────────────────┐
│ ▶ 2026-09-27_11-11.md — analisa todas as notas...          │
│   2026-09-27_10-32.md — diz o nome de todas as notas...    │
│   2026-09-26_11-10.md — continuação da análise...          │
└─────────────────────────────────────────────────────────────┘
```

**Controles:**
- `↑` / `↓` — navega na lista
- `Enter` — carrega a sessão e continua conversa
- `q` / `Esc` / `Ctrl+C` — cancela

**Filtros na TUI:**
```bash
/historico --since 2026-09-27          # abre TUI só com sessões a partir desta data
/historico --model nemotron            # abre TUI filtrado por modelo
/historico --since 2026-09-26 --until 2026-09-27 --model nemotron
```

**Busca textual:**
```bash
/historico search python               # busca "python" em todo o histórico
```

**Export/Import (backup/migração):**
```bash
/historico export backup.json                          # exporta tudo
/historico export backup.json --since 2026-09-27       # exporta filtrado
/historico import backup.json                          # importa (pula duplicados)
```

## Componentes Principais

| Módulo | Responsabilidade |
|--------|------------------|
| `permissoes.py` | Whitelist de pastas, bloqueio de path traversal |
| `armazenamento.py` | CRUD atômico + backups + lixo (.lixo/) + **tags (CRUD no frontmatter)** |
| `indexador.py` | SQLite FTS5, prefixo + remove_diacritics + **indexação e busca por tags** |
| `ferramentas.py` | search, read_note, create_note, append_to_note, list_files, **tag_note, search_by_tag, list_tags** |
| `modelo_nvidia.py` | Cliente HTTP OpenAI-compatível p/ Nemotron |
| `chat.py` | Loop tool-calling com histórico de mensagens + **comandos /tag, /tags** |
| `chat_ui.py` | UI rich + prompt_toolkit (cores, spinners, **TUI histórico interativa, busca, filtros, export/import, PathCompleter autocomplete + tags**) |
| `config.py` | Configuração persistente `~/.mnemo/config.json` + validação startup |

## Convenções Git

- `git add -A` (apanha dotfiles)
- Commits atómicos, mensagens imperativas ("feat:", "fix:", "docs:")
- Sem `commit --amend` no histórico partilhado
- Branch `main` protegida; PRs para revisão
