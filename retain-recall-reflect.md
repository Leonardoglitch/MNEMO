# Relatório final — Branch `retain-recall-reflect` (MNEMO)

Data: 2026-12-21
HEAD: `2d24555b46a2046a3de2c79de1c1601d114562ca`
Estado: local == remoto, working tree limpo

## A. Resumo da auditoria

### Estado inicial (auditoria 1, 17 dez)
Commit `ee4540e`/`5ffb403`: 235→248 testes, API com locks globais em leituras, background tasks via `BackgroundTasks`, endpoints Git com sucessos falsos.

### Auditorias seguintes
Foram feitas 4 rondas de auditoria + correção, cada uma com verificação prévia das alegações contra o código real. Vários relatórios externos continham afirmações desatualizadas (ex.: "45 nomes indefinidos" quando eram 38; "erros de coleta" quando a suite passava; `s.lock` já corrigido; tree-sitter já reparado) — todas foram refutadas com evidência antes de qualquer alteração.

### Estado final
- 25 commits na branch desde `ee4540e`
- CI: testes (2x) e pyflakes verdes; mypy com baseline comparável
- 292 testes, 0 avisos; pyflakes 0 undefined names; baseline mypy 334/337 (3 removidos)

## B. Implementações realizadas (por área)

| Área | O que estava errado | Solução |
|---|---|---|
| HEAD/branches | `commit()` atualizava sempre `main` | `repo_state` com HEAD simbólico/detached; checkout normaliza refs; `HEAD~1`/`HEAD^2` suportados |
| Diff/Merge/Rebase | stubs que devolviam `[]`/sucesso | diff real com `difflib`; merge 3 vias com conflitos; rebase/cherry-pick aplicam deltas do pai real; restore usa HEAD anterior |
| TimeTravel | `history/blame/bisect` vazios | histórico real; blame com diffs commit↔pai; bisect com perfis registados, timeout e cwd isolado |
| SemanticDiff | strings vazias; `UnboundLocalError` em JS/TS | `diff_service.py` com conteúdo real; extração tree-sitter corrigida; fallback textual com aviso |
| TaskManager | só em memória, cancelamento falso, corrida no shutdown | persistência SQLite, UUID, limites, estados `cancelled/interrupted`, callbacks antes de fechar BD |
| SQLite | transações por statement, leituras inconsistentes | `transaction()` com RLock; `/limpar` e `/stats` atómicos |
| API segurança | RCE via agentes, sem auth | perfis registados, `shell=False`, `dry_run` respeitado; `MNEMO_API_TOKEN` com `hmac.compare_digest`; `.env` carregado antes do auth; bloqueio de hosts remotos sem token |
| Pesquisa | AND implícito, títulos fora do índice, vetores não carregados no restart | FTS5 OR + stopwords; títulos indexados e embebidos; índice vetorial no arranque; FakeEmbeddings determinístico; cache de permissões |
| TUI | números de rascunhos divergentes, comandos Git simulados, ajuda desatualizada | numeração estável, merge/rebase reais, catálogo de comandos, histórico documentado como API-only |
| CI/docs | sem CI, README desatualizado, deps ausentes | workflow com pyflakes+pytest(2x)+baseline mypy; PyYAML/tree-sitter declarados; README com 292 testes; `.gitkeep` no vault |

## C. Testes executados

| Comando | Resultado |
|---|---|
| `python -m pytest tests/ -q` | 292 passed |
| `python scripts/check_mypy_baseline.py` | 334 erros atuais vs 337 baseline, 3 removidos — OK |
| `python -m pyflakes $(git ls-files '*.py')` | 0 undefined names |
| `git diff --check` | limpo |
| CI GitHub | testes e pyflakes verdes; correção final `2d24555` alinhou mypy 3.11 |

O erro final do CI foi reproduzido localmente com `--python-version 3.11`: 339 erros, 2 novos em handlers de histórico de agente (`s.git` Optional). Corrigidos com guard HTTP 503.

## D. Estado do plano

`plan.md` (ignorado pelo git): 0 pendentes, 27 concluídos, com decisões técnicas e limitações documentadas.

## E. Limitações

- Dívida mypy: 334 erros congelados como baseline; CI bloqueia apenas erros novos.
- Sem matriz CI: só Ubuntu/Python 3.11; sem Windows/3.9/ARM.
- Isolamento de perfis: `shell=False` e env limitado, mas não é sandbox de SO.
- Merge 3 vias a nível de ficheiro (não linha-a-linha).
- `max_workers=1` na fila de background.
- Sem autenticação por omissão em modo local (loopback); token necessário para exposição remota.

## F. Ficheiros principais

Modificados: `api_memoria.py`, `chat.py`, `chat_ui.py`, `config.py`, `pyproject.toml`, `README.md`, `CHANGELOG.md`, `agent.md`, `.github/workflows/ci.yml`, `mnemo/indexador.py`, `mnemo/tarefas.py`, `mnemo/temporal/*`, `mnemo/agentes/*`, `mnemo/memoria/*`.

Novos: `mnemo/temporal/diff_service.py`, `mnemo/temporal/test_profiles.py`, `mnemo/agentes/test_profiles.py`, `scripts/check_mypy_baseline.py`, `mypy-baseline.json`, `tests/test_auditoria3.py`, `tests/test_fases_auditoria.py`, `tests/test_diff_js_ts.py`, `vault-teste/notas/historico/.gitkeep`.

## G. Estado Git

Branch `retain-recall-reflect`, HEAD `2d24555`, 25 commits, working tree limpo, push realizado. Nenhum commit permanece local.

## Nota final

Não foi re-executado o CI remoto após `2d24555`; a evidência é a reprodução local com `--python-version 3.11`. Se houver outra diferença específica do runner Ubuntu, apenas o próximo run confirmará.
