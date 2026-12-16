/**
 * k6 Load Test for MNEMO API
 * 
 * Executa:
 *   k6 run tests/load/k6_load_test.js
 * 
 * Com métricas customizadas:
 *   k6 run --out json=results.json tests/load/k6_load_test.js
 *   k6 run --vus 50 --duration 2m tests/load/k6_load_test.js
 */

import http from 'k6/http';
import { check, sleep, group } from 'k6';
import { Rate, Trend, Counter } from 'k6/metrics';
import { SharedArray } from 'k6/data';

// ============================================
// CONFIGURAÇÃO DO TESTE
// ============================================

export const options = {
  // Cenários de carga
  scenarios: {
    // Smoke test - validação rápida
    smoke: {
      executor: 'constant-vus',
      vus: 1,
      duration: '30s',
      tags: { test_type: 'smoke' },
    },
    // Teste de carga realista (3-5 VUs - cenário real: 1 user + background tasks)
    load: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '30s', target: 3 },   // Ramp up para 3 VUs
        { duration: '1m', target: 5 },    // Sustenta 5 VUs (cenário realista)
        { duration: '30s', target: 0 },   // Ramp down
      ],
      tags: { test_type: 'load' },
    },
    // Stress test - busca limite
    stress: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '1m', target: 50 },
        { duration: '2m', target: 50 },
        { duration: '1m', target: 100 },
        { duration: '2m', target: 100 },
        { duration: '1m', target: 0 },
      ],
      tags: { test_type: 'stress' },
    },
    // Spike test - pico repentino
    spike: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '10s', target: 10 },
        { duration: '10s', target: 100 },  // Spike!
        { duration: '10s', target: 10 },
        { duration: '10s', target: 0 },
      ],
      tags: { test_type: 'spike' },
    },
  },

  // Thresholds (SLAs) - Per scenario thresholds
  thresholds: {
    // Latência
    'http_req_duration{test_type:smoke}': ['p(95)<500'],
    'http_req_duration{test_type:load}': ['p(95)<3000', 'p(99)<8000'],
    'http_req_duration{test_type:stress}': ['p(95)<5000'],
    'http_req_duration{test_type:spike}': ['p(95)<5000'],
    
    // Taxa de erro
    'http_req_failed{test_type:smoke}': ['rate<0.01'],
    'http_req_failed{test_type:load}': ['rate<0.10'],
    'http_req_failed{test_type:stress}': ['rate<0.20'],
    'http_req_failed{test_type:spike}': ['rate<0.20'],
    
    // Throughput mínimo
    'http_reqs{test_type:smoke}': ['rate>0.1'],
    'http_reqs{test_type:load}': ['rate>2'],
    'http_reqs{test_type:stress}': ['rate>10'],
    'http_reqs{test_type:spike}': ['rate>10'],
    
    // Métricas customizadas
    'recall_latency': ['p(95)<5000'],
    'retain_latency': ['p(95)<10000'],
    'git_latency': ['p(95)<2000'],
    'agent_latency': ['p(95)<10000'],
  },

  // Configuração geral
  noConnectionReuse: false,
  userAgent: 'k6-mnemo-load-test/1.0',
};

// ============================================
// MÉTRICAS CUSTOMIZADAS
// ============================================

const recallLatency = new Trend('recall_latency');
const retainLatency = new Trend('retain_latency');
const gitLatency = new Trend('git_latency');
const agentLatency = new Trend('agent_latency');

const recallErrors = new Rate('recall_errors');
const retainErrors = new Rate('retain_errors');
const gitErrors = new Rate('git_errors');
const agentErrors = new Rate('agent_errors');

const totalRequests = new Counter('total_requests');

// ============================================
// DADOS DE TESTE (SharedArray para eficiência)
// ============================================

const testQueries = new SharedArray('queries', function () {
  return [
    'como configurar autenticação OAuth2',
    'melhores práticas de segurança em APIs REST',
    'padrões de arquitetura microserviços',
    'otimização de performance em Python',
    'testes unitários com pytest',
    'refatoração segura de código legado',
    'documentação de API com OpenAPI',
    'análise de vulnerabilidades em dependências',
  ];
});

const testAgents = new SharedArray('agents', function () {
  return [
    'code_reviewer',
    'research_assistant',
    'architect',
    'doc_writer',
    'security_analyst',
    'perf_profiler',
    'test_generator',
    'refactor',
  ];
});

// ============================================
// CONFIGURAÇÃO BASE
// ============================================

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';
const API_PREFIX = '/memoria';

const defaultHeaders = {
  'Content-Type': 'application/json',
  'Accept': 'application/json',
};

// ============================================
// FUNÇÕES AUXILIARES
// ============================================

function randomQuery() {
  return testQueries[Math.floor(Math.random() * testQueries.length)];
}

function randomAgent() {
  return testAgents[Math.floor(Math.random() * testAgents.length)];
}

function checkResponse(response, expectedStatus = 200, name = 'request') {
  const success = check(response, {
    [`${name} status ${expectedStatus}`]: (r) => r.status === expectedStatus,
    [`${name} has body`]: (r) => r.body && r.body.length > 0,
  });
  
  if (!success) {
    console.log(`${name} failed: ${response.status} - ${response.body?.substring(0, 200)}`);
  }
  
  return success;
}

function measureLatency(metric, response) {
  metric.add(response.timings.duration);
  return response.timings.duration;
}

// ============================================
// TESTES DE ENDPOINTS
// ============================================

function testHealth() {
  const res = http.get(`${BASE_URL}/health`, { headers: defaultHeaders });
  checkResponse(res, 200, 'health');
  return res;
}

function testRecall() {
  const query = randomQuery();
  const params = `consulta=${encodeURIComponent(query)}&k=10&budget_tokens=2000`;

  const startTime = new Date();
  const res = http.get(`${BASE_URL}${API_PREFIX}/recall?${params}`, {
    headers: defaultHeaders,
  });
  const latency = new Date() - startTime;

  const success = checkResponse(res, 200, 'recall');
  recallLatency.add(latency);
  recallErrors.add(!success);
  totalRequests.add(1);

  if (success) {
    const body = JSON.parse(res.body);
    check(body, {
      'recall has results': (b) => Array.isArray(b.resultados),
      'recall has mode': (b) => typeof b.modo === 'string',
    });
  }

  return res;
}

function testRecallVectorial() {
  const query = randomQuery();
  const params = `consulta=${encodeURIComponent(query)}&k=8&budget_tokens=2000`;

  const startTime = new Date();
  const res = http.get(`${BASE_URL}${API_PREFIX}/recall/vetorial?${params}`, {
    headers: defaultHeaders,
  });
  const latency = new Date() - startTime;

  const success = checkResponse(res, 200, 'recall_vetorial');
  recallLatency.add(latency);
  recallErrors.add(!success);
  totalRequests.add(1);

  return res;
}

function testTimeline() {
  const params = 'granularidade=day&since=2024-01-01&until=2024-12-31&top_k_topicos=5';

  const startTime = new Date();
  const res = http.get(`${BASE_URL}${API_PREFIX}/timeline?${params}`, {
    headers: defaultHeaders,
  });
  const latency = new Date() - startTime;

  const success = checkResponse(res, 200, 'timeline');
  recallLatency.add(latency);
  recallErrors.add(!success);
  totalRequests.add(1);

  return res;
}

function testRetainVault() {
  const payload = JSON.stringify({
    reparar: false,
  });

  const startTime = new Date();
  // Use sync=false to run in background and avoid blocking under load
  const res = http.post(`${BASE_URL}${API_PREFIX}/retain/vault?sync=false`, payload, {
    headers: defaultHeaders,
  });
  const latency = new Date() - startTime;

  const success = checkResponse(res, 200, 'retain_vault');
  retainLatency.add(latency);
  retainErrors.add(!success);
  totalRequests.add(1);

  if (success) {
    const body = JSON.parse(res.body);
    check(body, {
      'retain has stats': (b) => typeof b.novas === 'number' || b.status === 'started',
    });
  }

  return res;
}

function testGitInit() {
  const startTime = new Date();
  const res = http.post(`${BASE_URL}${API_PREFIX}/git/init`, '{}', {
    headers: defaultHeaders,
  });
  const latency = new Date() - startTime;

  const success = checkResponse(res, 200, 'git_init');
  gitLatency.add(latency);
  gitErrors.add(!success);
  totalRequests.add(1);

  return res;
}

function testGitLog() {
  const params = 'limite=20';
  
  const startTime = new Date();
  const res = http.get(`${BASE_URL}${API_PREFIX}/git/log?${params}`, {
    headers: defaultHeaders,
  });
  const latency = new Date() - startTime;

  const success = checkResponse(res, 200, 'git_log');
  gitLatency.add(latency);
  gitErrors.add(!success);
  totalRequests.add(1);

  if (success) {
    const body = JSON.parse(res.body);
    check(body, {
      'git_log has commits': (b) => Array.isArray(b.commits),
    });
  }

  return res;
}

function testGitBranches() {
  const startTime = new Date();
  const res = http.get(`${BASE_URL}${API_PREFIX}/git/branches`, {
    headers: defaultHeaders,
  });
  const latency = new Date() - startTime;

  const success = checkResponse(res, 200, 'git_branches');
  gitLatency.add(latency);
  gitErrors.add(!success);
  totalRequests.add(1);

  return res;
}

function testAgentList() {
  const startTime = new Date();
  const res = http.get(`${BASE_URL}${API_PREFIX}/agentes/especializados`, {
    headers: defaultHeaders,
  });
  const latency = new Date() - startTime;

  const success = checkResponse(res, 200, 'agent_list');
  agentLatency.add(latency);
  agentErrors.add(!success);
  totalRequests.add(1);

  if (success) {
    const body = JSON.parse(res.body);
    check(body, {
      'agent_list has agents': (b) => Array.isArray(b.agentes) && b.agentes.length > 0,
      'agent_list has 8 agents': (b) => b.agentes.length === 8,
    });
  }

  return res;
}

function testAgentInfo() {
  const agentId = randomAgent();
  
  const startTime = new Date();
  const res = http.get(`${BASE_URL}${API_PREFIX}/agentes/especializados/${agentId}`, {
    headers: defaultHeaders,
  });
  const latency = new Date() - startTime;

  const success = checkResponse(res, 200, 'agent_info');
  agentLatency.add(latency);
  agentErrors.add(!success);
  totalRequests.add(1);

  if (success) {
    const body = JSON.parse(res.body);
    check(body, {
      'agent_info has id': (b) => b.id === agentId,
      'agent_info has capabilities': (b) => Array.isArray(b.capabilities),
    });
  }

  return res;
}

function testAgentExecute() {
  const agentId = randomAgent();
  const taskId = `load-test-${Date.now()}-${Math.random().toString(36).substr(2, 9)}`;
  
  const payload = JSON.stringify({
    task_id: taskId,
    input: {
      query: randomQuery(),
      action: 'analyze',
    },
    dry_run: true,
    timeout_seg: 30,
    sync: false,  // Run in background to avoid blocking under load
  });

  const startTime = new Date();
  const res = http.post(`${BASE_URL}${API_PREFIX}/agentes/especializados/${agentId}/executar`, payload, {
    headers: defaultHeaders,
  });
  const latency = new Date() - startTime;

  const success = checkResponse(res, 200, 'agent_execute');
  agentLatency.add(latency);
  agentErrors.add(!success);
  totalRequests.add(1);

  if (success) {
    const body = JSON.parse(res.body);
    check(body, {
      'agent_execute has status': (b) => ['started', 'completed', 'failed'].includes(b.status),
      'agent_execute has output': (b) => b.output !== undefined || b.status === 'started',
    });
  }

  return res;
}

// ============================================
// CENÁRIO PRINCIPAL (VU)
// ============================================

export default function () {
  const testType = __ENV.TEST_TYPE || 'mixed';
  
  group('Health Check', () => {
    testHealth();
    sleep(0.5);
  });

  // Distribuição de carga baseada no tipo de teste
  const weights = {
    recall: 0.30,
    timeline: 0.10,
    retain: 0.10,
    git: 0.20,
    agents: 0.30,
  };

  const rand = Math.random();
  let cumulative = 0;

  if (rand < (cumulative += weights.recall)) {
    group('Recall', () => {
      testRecall();
      sleep(0.3);
      if (Math.random() < 0.5) {
        testRecallVectorial();
        sleep(0.3);
      }
    });
  } else if (rand < (cumulative += weights.timeline)) {
    group('Timeline', () => {
      testTimeline();
      sleep(0.5);
    });
  } else if (rand < (cumulative += weights.retain)) {
    group('Retain', () => {
      testRetainVault();
      sleep(1);
    });
  } else if (rand < (cumulative += weights.git)) {
    group('Git/Temporal', () => {
      testGitLog();
      sleep(0.3);
      if (Math.random() < 0.5) {
        testGitBranches();
        sleep(0.3);
      }
    });
  } else {
    group('Agentes Especializados', () => {
      testAgentList();
      sleep(0.3);
      testAgentInfo();
      sleep(0.3);
      if (Math.random() < 0.7) {
        testAgentExecute();
        sleep(1);
      }
    });
  }

  // Think time entre iterações
  sleep(Math.random() * 2 + 0.5);
}

// ============================================
// SETUP E TEARDOWN
// ============================================

export function setup() {
  console.log(`Iniciando teste de carga MNEMO`);
  console.log(`Base URL: ${BASE_URL}`);
  console.log(`Cenário: ${__ENV.TEST_TYPE || 'mixed'}`);
  
  // Verifica se API está disponível
  const res = http.get(`${BASE_URL}/health`);
  if (res.status !== 200) {
    throw new Error(`API não disponível: ${res.status}`);
  }
  
  // Inicializa git se necessário
  http.post(`${BASE_URL}${API_PREFIX}/git/init`, '{}', { headers: defaultHeaders });
  
  return { baseUrl: BASE_URL };
}

export function teardown(data) {
  console.log('Teste de carga finalizado');
  // Note: Custom metrics (Trend, Rate, Counter) are not directly accessible in teardown
  // k6 outputs them automatically in the summary
  console.log('Resultados detalhados disponiveis no resumo do k6 acima');
}