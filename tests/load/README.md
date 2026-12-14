# Testes de Carga MNEMO (k6)

## Pré-requisitos

```bash
# Instala k6
# Windows (Chocolatey)
choco install k6

# Windows (Scoop)
scoop install k6

# Linux (Debian/Ubuntu)
sudo apt-key adv --keyserver hkp://keyserver.ubuntu.com:80 --recv-keys C5AD17C747E3415A3642D57D77C6C491D6AC1D69
echo "deb https://dl.k6.io/deb stable main" | sudo tee /etc/apt/sources.list.d/k6.list
sudo apt update && sudo apt install k6

# macOS (Homebrew)
brew install k6

# Docker (alternativa)
docker pull grafana/k6:latest
```

## Execução Rápida

```bash
# Smoke test (validação rápida - 30s)
k6 run tests/load/k6_load_test.js

# Teste de carga padrão (ramping VUs)
k6 run tests/load/k6_load_test.js

# Stress test (busca limite)
k6 run --scenario stress tests/load/k6_load_test.js

# Spike test (pico repentino)
k6 run --scenario spike tests/load/k6_load_test.js
```

## Configuração via Variáveis de Ambiente

```bash
# URL base da API (padrão: http://localhost:8000)
BASE_URL=http://localhost:8000 k6 run tests/load/k6_load_test.js

# API remota
BASE_URL=https://api.mnemo.example.com k6 run tests/load/k6_load_test.js

# Cenário específico
k6 run --scenario load tests/load/k6_load_test.js
k6 run --scenario smoke tests/load/k6_load_test.js
k6 run --scenario stress tests/load/k6_load_test.js
k6 run --scenario spike tests/load/k6_load_test.js

# Customizar VUs e duração
k6 run --vus 20 --duration 2m tests/load/k6_load_test.js

# Output para análise posterior
k6 run --out json=results.json tests/load/k6_load_test.js
k6 run --out influxdb=http://localhost:8086/k6 tests/load/k6_load_test.js
```

## Cenários Disponíveis

| Cenário | Descrição | VUs | Duração |
|---------|-----------|-----|---------|
| `smoke` | Validação rápida | 1 | 30s |
| `load` | Carga normal (ramping) | 0→25 | ~3m |
| `stress` | Busca limite | 0→100 | ~6m |
| `spike` | Pico repentino | 0→100→0 | 40s |

## Thresholds (SLAs)

O teste falha se qualquer threshold for violado:

| Métrica | Smoke | Load | Stress |
|---------|-------|------|--------|
| `p(95) latency` | < 500ms | < 1000ms | < 3000ms |
| `error rate` | < 1% | < 5% | < 10% |
| `throughput` | - | > 50 req/s | - |

## Métricas Coletadas

### Padrão (k6)
- `http_req_duration` - Latência total
- `http_req_failed` - Taxa de erro
- `http_reqs` - Throughput
- `vus` - Virtual users ativos

### Customizadas (MNEMO)
- `recall_latency` - Latência endpoint /recall
- `retain_latency` - Latência endpoint /retain
- `git_latency` - Latência endpoints /git/*
- `agent_latency` - Latência endpoints /agentes/*
- `*_errors` - Taxa de erro por categoria

## Análise de Resultados

### Console (tempo real)
```
running (3m00.0s), 0/25 VUs, 1500 complete and 0 interrupted iterations
✓ http_req_duration{test_type:load} p(95)<1000
✓ http_req_failed{test_type:load} rate<0.05
✓ http_reqs{test_type:load} rate>50

     http_req_duration.............: avg=450ms  min=120ms  med=380ms  max=2.1s  p(90)=720ms  p(95)=890ms
     http_req_failed...............: 0.00%  ✓
     http_reqs.....................: 85.2/s   ✓
     recall_latency................: avg=380ms  p(95)=750ms
     agent_latency..................: avg=1200ms p(95)=2100ms
```

### JSON Output (para Grafana/outros)
```bash
k6 run --out json=results.json tests/load/k6_load_test.js

# Análise com jq
jq '.metrics.http_req_duration.values.p95' results.json
jq '.metrics.recall_latency.values.p95' results.json
```

### InfluxDB + Grafana (recomendado para CI/CD)
```bash
# Inicia InfluxDB
docker run -d -p 8086:8086 influxdb:2.7

# Executa teste enviando para InfluxDB
k6 run --out influxdb=http://localhost:8086/k6 tests/load/k6_load_test.js

# Configura Grafana para visualizar dashboards k6
# Importa dashboard ID: 2587 (k6 official)
```

## Endpoints Testados

| Endpoint | Peso | Descrição |
|----------|------|-----------|
| `GET /health` | - | Health check |
| `POST /memoria/recall` | 30% | Busca híbrida |
| `POST /memoria/recall/vetorial` | - | Busca semântica |
| `POST /memoria/timeline` | 10% | Timeline memórias |
| `POST /memoria/retain/vault` | 10% | Sync vault |
| `GET /memoria/git/log` | 20% | Histórico git |
| `GET /memoria/git/branches` | - | Lista branches |
| `GET /memoria/agentes/especializados` | 30% | Lista agentes |
| `GET /memoria/agentes/especializados/{id}` | - | Info agente |
| `POST /memoria/agentes/especializados/{id}/executar` | - | Executa agente |

## Dicas de Performance

### Aumentar Carga Gradualmente
```bash
# Teste progressivo
for vus in 5 10 25 50 100; do
  echo "Testing with $vus VUs..."
  k6 run --vus $vus --duration 1m tests/load/k6_load_test.js
done
```

### Isolar Endpoints
```bash
# Apenas recall
k6 run --scenario load --tag test_type=recall tests/load/k6_load_test.js

# Apenas agentes
k6 run --scenario load --tag test_type=agents tests/load/k6_load_test.js
```

### Debugging
```bash
# Verbose output
k6 run --verbose tests/load/k6_load_test.js

# Dry run (valida script sem executar)
k6 run --dry-run tests/load/k6_load_test.js

# Inspecionar requests
k6 run --http-debug tests/load/k6_load_test.js
```

## CI/CD Integration

### GitHub Actions
```yaml
name: Load Test
on: [push, pull_request]
jobs:
  load-test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Setup k6
        uses: grafana/k6-action@v0.2.0
      - name: Start API
        run: docker-compose up -d
      - name: Wait for API
        run: sleep 10
      - name: Run Load Test
        run: k6 run tests/load/k6_load_test.js
        env:
          BASE_URL: http://localhost:8000
      - name: Upload Results
        uses: actions/upload-artifact@v4
        with:
          name: k6-results
          path: results.json
```

### GitLab CI
```yaml
load_test:
  stage: test
  image: grafana/k6:latest
  script:
    - k6 run tests/load/k6_load_test.js
  artifacts:
    reports:
      performance: results.json
```

## Troubleshooting

### Erro: "API não disponível"
```bash
# Verifica se API está rodando
curl http://localhost:8000/health

# Inicia API se necessário
cd /path/to/mnemo
python -m uvicorn api_memoria:app --host 0.0.0.0 --port 8000
```

### Erro: "Connection refused"
```bash
# Verifica porta e firewall
netstat -tlnp | grep 8000

# Se usando Docker
docker run -p 8000:8000 mnemo-api
```

### Thresholds falhando
```bash
# Relaxa thresholds para debug
k6 run --threshold "http_req_duration{test_type:load}:p(95)<5000" tests/load/k6_load_test.js

# Ou desabilita threshold específico
k6 run --threshold "http_req_failed{test_type:load}:rate<1" tests/load/k6_load_test.js
```

## Próximos Passos

- [ ] Adicionar testes de WebSocket (se aplicável)
- [ ] Testes de autenticação (quando implementado)
- [ ] Testes de longa duração (soak test - 1h+)
- [ ] Integração com Prometheus/Grafana alerting
- [ ] Testes de caos (chaos engineering)