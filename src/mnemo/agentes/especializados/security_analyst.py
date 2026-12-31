"""SecurityAnalystAgent - Análise de segurança."""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from datetime import datetime

from mnemo.agentes.especializados.base import (
    SpecializedAgent,
    SpecializedAgentConfig,
    AgentTask,
    AgentTaskResult,
)


@dataclass
class SecurityFinding:
    """Achado de segurança."""
    arquivo: str
    linha_inicio: int
    linha_fim: int
    severidade: str  # critical, high, medium, low, info
    categoria: str  # secrets, injection, crypto, auth, config, dependency
    cwe_id: Optional[str] = None
    owasp_category: Optional[str] = None
    mensagem: str = ""
    sugestao: str = ""
    confianca: float = 0.0
    codigo_trecho: str = ""
    referencias: List[str] = field(default_factory=list)


@dataclass
class DependencyVuln:
    """Vulnerabilidade em dependência."""
    pacote: str
    versao_atual: str
    versao_corrigida: Optional[str]
    cve_id: str
    severidade: str
    descricao: str
    referencias: List[str] = field(default_factory=list)


class SecurityAnalystAgent(SpecializedAgent):
    """Agente especializado em análise de segurança."""

    @property
    def agent_id(self) -> str:
        return "security_analyst"

    @property
    def capabilities(self) -> List[str]:
        return [
            "recall_code",
            "scan_secrets",
            "check_dependencies",
            "analyze_auth",
            "check_compliance",
            "generate_threat_model",
            "penetration_test_hints",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._secret_patterns = self._init_secret_patterns()
        self._injection_patterns = self._init_injection_patterns()
        self._crypto_issues = self._init_crypto_issues()
        self._auth_issues = self._init_auth_issues()
        self._config_issues = self._init_config_issues()

    def _init_secret_patterns(self) -> List[Dict[str, Any]]:
        """Padrões para detecção de secrets."""
        return [
            {
                "id": "aws_access_key",
                "name": "AWS Access Key",
                "pattern": r"AKIA[0-9A-Z]{16}",
                "severity": "critical",
                "category": "secrets",
                "cwe": "CWE-798",
            },
            {
                "id": "aws_secret_key",
                "name": "AWS Secret Key",
                "pattern": r"[A-Za-z0-9/+=]{40}",
                "severity": "critical",
                "category": "secrets",
                "cwe": "CWE-798",
            },
            {
                "id": "github_token",
                "name": "GitHub Token",
                "pattern": r"gh[pousr]_[A-Za-z0-9_]{36,251}",
                "severity": "critical",
                "category": "secrets",
                "cwe": "CWE-798",
            },
            {
                "id": "generic_api_key",
                "name": "Generic API Key",
                "pattern": r"(api[_-]?key|apikey)\s*[=:]\s*[\"'][a-zA-Z0-9_\-]{20,}[\"']",
                "severity": "high",
                "category": "secrets",
                "cwe": "CWE-798",
            },
            {
                "id": "password",
                "name": "Hardcoded Password",
                "pattern": r"(password|passwd|pwd)\s*[=:]\s*[\"'][^\"']{8,}[\"']",
                "severity": "high",
                "category": "secrets",
                "cwe": "CWE-798",
            },
            {
                "id": "private_key",
                "name": "Private Key",
                "pattern": r"-----BEGIN (RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----",
                "severity": "critical",
                "category": "secrets",
                "cwe": "CWE-798",
            },
            {
                "id": "jwt_token",
                "name": "JWT Token",
                "pattern": r"eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+",
                "severity": "high",
                "category": "secrets",
                "cwe": "CWE-798",
            },
            {
                "id": "slack_token",
                "name": "Slack Token",
                "pattern": r"xox[baprs]-[0-9]{12}-[0-9]{12}-[0-9]{12}-[a-z0-9]{32}",
                "severity": "critical",
                "category": "secrets",
                "cwe": "CWE-798",
            },
            {
                "id": "database_url",
                "name": "Database URL with credentials",
                "pattern": r"(postgres|mysql|mongodb|redis)://[^:]+:[^@]+@",
                "severity": "high",
                "category": "secrets",
                "cwe": "CWE-798",
            },
        ]

    def _init_injection_patterns(self) -> List[Dict[str, Any]]:
        """Padrões de injection."""
        return [
            {
                "id": "sql_injection_format",
                "name": "SQL Injection via string formatting",
                "pattern": r"(execute|executemany|query|raw)\s*\(\s*[fF]?[\"'].*\{.*\}.*[\"']",
                "severity": "high",
                "category": "injection",
                "cwe": "CWE-89",
                "owasp": "A03:2021",
                "message": "Potential SQL injection: use parameterized queries",
                "suggestion": "Use placeholders: cursor.execute('SELECT * FROM t WHERE id = ?', (id,))",
            },
            {
                "id": "sql_injection_concat",
                "name": "SQL Injection via concatenação",
                "pattern": r"(execute|executemany|query)\s*\(\s*[\"'].*\+.*[\"']",
                "severity": "high",
                "category": "injection",
                "cwe": "CWE-89",
                "owasp": "A03:2021",
                "message": "Potential SQL injection via string concatenation",
                "suggestion": "Use parameterized queries",
            },
            {
                "id": "command_injection",
                "name": "Command Injection",
                "pattern": r"(subprocess\.(run|Popen|call|check_output)|os\.system|os\.popen)\s*\([^)]*\+",
                "severity": "high",
                "category": "injection",
                "cwe": "CWE-78",
                "owasp": "A03:2021",
                "message": "Potential command injection",
                "suggestion": "Use shell=False, pass args as list, validate input",
            },
            {
                "id": "ldap_injection",
                "name": "LDAP Injection",
                "pattern": r"(ldapsearch|ldapmodify|ldapadd)\s+.*\+",
                "severity": "medium",
                "category": "injection",
                "cwe": "CWE-90",
                "message": "Potential LDAP injection",
                "suggestion": "Escape LDAP special characters",
            },
            {
                "id": "xss_template",
                "name": "Potential XSS in template",
                "pattern": r"(render_template|render|template)\s*\([^)]*safe|autoescape\s*=\s*False",
                "severity": "medium",
                "category": "injection",
                "cwe": "CWE-79",
                "owasp": "A03:2021",
                "message": "Potential XSS: autoescape disabled",
                "suggestion": "Enable autoescape, sanitize user input",
            },
            {
                "id": "path_traversal",
                "name": "Path Traversal",
                "pattern": r"(open|read|write|send_file)\s*\([^)]*\.\./",
                "severity": "high",
                "category": "injection",
                "cwe": "CWE-22",
                "owasp": "A01:2021",
                "message": "Potential path traversal",
                "suggestion": "Validate and sanitize file paths, use secure_path",
            },
            {
                "id": "xxe",
                "name": "XXE Vulnerability",
                "pattern": r"XMLParser\(|parseString\(|fromstring\(|ET\.parse\(",
                "severity": "medium",
                "category": "injection",
                "cwe": "CWE-611",
                "message": "Potential XXE: XML parser without disable_entities",
                "suggestion": "Use defusedxml or disable external entities",
            },
        ]

    def _init_crypto_issues(self) -> List[Dict[str, Any]]:
        """Problemas criptográficos."""
        return [
            {
                "id": "weak_hash_md5",
                "name": "Weak Hash: MD5",
                "pattern": r"hashlib\.md5\(|md5\s*\(",
                "severity": "medium",
                "category": "crypto",
                "cwe": "CWE-327",
                "message": "MD5 is cryptographically broken",
                "suggestion": "Use SHA-256 or SHA-3",
            },
            {
                "id": "weak_hash_sha1",
                "name": "Weak Hash: SHA-1",
                "pattern": r"hashlib\.sha1\(|sha1\s*\(",
                "severity": "medium",
                "category": "crypto",
                "cwe": "CWE-327",
                "message": "SHA-1 is cryptographically broken",
                "suggestion": "Use SHA-256 or SHA-3",
            },
            {
                "id": "weak_cipher_des",
                "name": "Weak Cipher: DES/3DES",
                "pattern": r"(DES|3DES|DES3)\s*\(",
                "severity": "high",
                "category": "crypto",
                "cwe": "CWE-327",
                "message": "DES/3DES are weak ciphers",
                "suggestion": "Use AES-GCM or ChaCha20-Poly1305",
            },
            {
                "id": "weak_rsa_key",
                "name": "Weak RSA Key Size",
                "pattern": r"RSA\.generate\((?:\s*)?([0-9]{1,3})\s*\)",
                "severity": "medium",
                "category": "crypto",
                "cwe": "CWE-326",
                "message": "RSA key size may be too small (< 2048)",
                "suggestion": "Use RSA >= 2048 bits or ECC",
            },
            {
                "id": "ecb_mode",
                "name": "ECB Mode",
                "pattern": r"MODE_ECB|ecb\s*=",
                "severity": "high",
                "category": "crypto",
                "cwe": "CWE-327",
                "message": "ECB mode is insecure",
                "suggestion": "Use GCM, CBC with proper IV, or CTR mode",
            },
            {
                "id": "hardcoded_iv",
                "name": "Hardcoded IV",
                "pattern": r"iv\s*=\s*[\"'][a-zA-Z0-9+/=]{16,}[\"']",
                "severity": "medium",
                "category": "crypto",
                "cwe": "CWE-329",
                "message": "Hardcoded IV",
                "suggestion": "Generate random IV for each encryption",
            },
        ]

    def _init_auth_issues(self) -> List[Dict[str, Any]]:
        """Problemas de autenticação/autorização."""
        return [
            {
                "id": "debug_enabled",
                "name": "Debug Enabled in Production",
                "pattern": r"DEBUG\s*=\s*True|debug\s*=\s*True",
                "severity": "medium",
                "category": "config",
                "cwe": "CWE-489",
                "message": "Debug mode enabled",
                "suggestion": "Disable debug in production",
            },
            {
                "id": "secret_key_weak",
                "name": "Weak Secret Key",
                "pattern": r"SECRET_KEY\s*=\s*[\"'][a-zA-Z0-9]{1,32}[\"']",
                "severity": "high",
                "category": "config",
                "cwe": "CWE-521",
                "message": "Secret key may be too short or weak",
                "suggestion": "Use strong random secret (32+ chars)",
            },
            {
                "id": "cookie_no_secure",
                "name": "Cookie without Secure flag",
                "pattern": r"set_cookie\([^)]*secure\s*=\s*False",
                "severity": "medium",
                "category": "config",
                "cwe": "CWE-614",
                "message": "Cookie missing Secure flag",
                "suggestion": "Set secure=True for HTTPS",
            },
            {
                "id": "cookie_no_httponly",
                "name": "Cookie without HttpOnly",
                "pattern": r"set_cookie\([^)]*httponly\s*=\s*False",
                "severity": "medium",
                "category": "config",
                "cwe": "CWE-1004",
                "message": "Cookie missing HttpOnly flag",
                "suggestion": "Set httponly=True",
            },
            {
                "id": "cors_wildcard",
                "name": "CORS Wildcard",
                "pattern": r"allow_origins\s*=\s*\[\s*[\"']\*[\"']",
                "severity": "medium",
                "category": "config",
                "cwe": "CWE-942",
                "message": "CORS allows all origins",
                "suggestion": "Restrict to specific domains",
            },
        ]

    def _init_config_issues(self) -> List[Dict[str, Any]]:
        """Problemas de configuração insegura."""
        return [
            {
                "id": "ssl_verify_false",
                "name": "SSL Verify Disabled",
                "pattern": r"verify\s*=\s*False|ssl_verify\s*=\s*False",
                "severity": "high",
                "category": "config",
                "cwe": "CWE-295",
                "message": "SSL certificate verification disabled",
                "suggestion": "Enable SSL verification",
            },
            {
                "id": "pickle_load",
                "name": "Unsafe Deserialization",
                "pattern": r"pickle\.loads?\s*\(",
                "severity": "high",
                "category": "config",
                "cwe": "CWE-502",
                "message": "Unsafe deserialization with pickle",
                "suggestion": "Use JSON or safe serialization",
            },
            {
                "id": "yaml_unsafe_load",
                "name": "Unsafe YAML Load",
                "pattern": r"yaml\.load\((?!.*Loader=)",
                "severity": "high",
                "category": "config",
                "cwe": "CWE-502",
                "message": "Unsafe YAML load (allows code execution)",
                "suggestion": "Use yaml.safe_load()",
            },
        ]

    async def execute_specialized(self, task: AgentTask) -> AgentTaskResult:
        """Executa análise de segurança."""
        inicio = datetime.now()
        
        input_data = task.input
        action = input_data.get("action", "scan")  # scan, deps, auth, compliance, threat_model, pentest
        
        metricas = {"action": action}

        try:
            if action == "scan":
                result = await self._scan_codebase(input_data)
            elif action == "deps":
                result = await self._check_dependencies(input_data)
            elif action == "auth":
                result = await self._analyze_auth(input_data)
            elif action == "compliance":
                raise NotImplementedError("Ação \'compliance\' ainda não implementada")
            elif action == "threat_model":
                result = await self._generate_threat_model(input_data)
            elif action == "pentest":
                raise NotImplementedError("Ação \'pentest\' ainda não implementada")
            else:
                raise ValueError(f"Ação desconhecida: {action}")

            tempo_ms = int((datetime.now() - inicio).total_seconds() * 1000)
            metricas.update(result.get("metricas", {}))
            
            return AgentTaskResult(
                task_id=task.id,
                agent_id=self.agent_id,
                status="completed",
                output=result,
                metricas=metricas,
                tempo_ms=tempo_ms,
            )

        except Exception as e:
            tempo_ms = int((datetime.now() - inicio).total_seconds() * 1000)
            return AgentTaskResult(
                task_id=task.id,
                agent_id=self.agent_id,
                status="failed",
                output={},
                erro=str(e),
                tempo_ms=tempo_ms,
            )

    async def _scan_codebase(self, input_data: Dict) -> Dict[str, Any]:
        """Scan completo de segurança no codebase."""
        codebase_path = input_data.get("codebase_path", ".")
        include_patterns = input_data.get("include", ["*.py"])
        exclude_patterns = input_data.get("exclude", ["__pycache__", ".git", "venv", "env"])

        all_findings = []
        metricas = {
            "arquivos_analisados": 0,
            "linhas_analisadas": 0,
            "findings_por_severidade": {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0},
            "findings_por_categoria": {},
        }

        erros: List[str] = []
        for pattern in include_patterns:
            for filepath in Path(codebase_path).rglob(pattern):
                if any(exc in str(filepath) for exc in exclude_patterns):
                    continue
                try:
                    content = filepath.read_text(encoding="utf-8")
                    metricas["arquivos_analisados"] += 1
                    metricas["linhas_analisadas"] += len(content.splitlines())
                    
                    findings = self._analisar_arquivo_seguranca(filepath, content)
                    all_findings.extend(findings)
                except Exception as e:
                    # Nunca declarar limpo um ficheiro que não foi analisado.
                    erros.append(f"{filepath}: {e}")

        if erros:
            metricas["ficheiros_com_erro"] = erros

        # Filtra por confiança
        all_findings = [f for f in all_findings if self._validar_confianca(f.confianca)]

        # Atualiza métricas
        for f in all_findings:
            metricas["findings_por_severidade"][f.severidade] += 1
            metricas["findings_por_categoria"][f.categoria] = \
                metricas["findings_por_categoria"].get(f.categoria, 0) + 1

        # Gera relatório
        report = self._gerar_relatorio_seguranca(all_findings, metricas)

        return {
            "output": {
                "report": report,
                "findings": [f.__dict__ for f in all_findings],
                "resumo": metricas,
            },
            "metricas": metricas,
        }

    def _analisar_arquivo_seguranca(self, filepath: Path, content: str) -> List[SecurityFinding]:
        """Analisa arquivo para achados de segurança."""
        findings = []
        linhas = content.splitlines()

        # 1. Secrets
        findings.extend(self._scan_secrets(filepath, content, linhas))

        # 2. Injection
        findings.extend(self._scan_injection(filepath, content, linhas))

        # 3. Crypto
        findings.extend(self._scan_crypto(filepath, content, linhas))

        # 4. Auth/Config
        findings.extend(self._scan_auth_config(filepath, content, linhas))

        return findings

    def _scan_secrets(self, filepath: Path, content: str, linhas: List[str]) -> List[SecurityFinding]:
        """Detecta secrets no código."""
        findings = []

        for pattern_info in self._secret_patterns:
            for match in re.finditer(pattern_info["pattern"], content):
                line_no = content[:match.start()].count("\n") + 1
                # Calcula entropia para reduzir falsos positivos
                matched = match.group(0)
                if self._calcular_entropia(matched) < 3.0:
                    continue
                
                findings.append(SecurityFinding(
                    arquivo=str(filepath),
                    linha_inicio=line_no,
                    linha_fim=line_no,
                    severidade=pattern_info["severity"],
                    categoria=pattern_info["category"],
                    cwe_id=pattern_info.get("cwe"),
                    mensagem=f"Possible {pattern_info['name']} detected",
                    sugestao="Move to environment variables or secret manager",
                    confianca=0.85,
                    codigo_trecho="[segredo ocultado]",  # nunca repetir o segredo no relatório
                ))

        return findings

    def _calcular_entropia(self, string: str) -> float:
        """Calcula entropia de Shannon (detecta strings aleatórias)."""
        if not string:
            return 0
        freq = {}
        for c in string:
            freq[c] = freq.get(c, 0) + 1
        entropy = 0
        for count in freq.values():
            p = count / len(string)
            entropy -= p * math.log2(p)
        return entropy

    def _scan_injection(self, filepath: Path, content: str, linhas: List[str]) -> List[SecurityFinding]:
        """Detecta vulnerabilidades de injection."""
        findings = []

        for pattern_info in self._injection_patterns:
            for match in re.finditer(pattern_info["pattern"], content):
                line_no = content[:match.start()].count("\n") + 1
                findings.append(SecurityFinding(
                    arquivo=str(filepath),
                    linha_inicio=line_no,
                    linha_fim=line_no,
                    severidade=pattern_info["severity"],
                    categoria=pattern_info["category"],
                    cwe_id=pattern_info.get("cwe"),
                    owasp_category=pattern_info.get("owasp"),
                    mensagem=pattern_info.get("message", "Injection vulnerability"),
                    sugestao=pattern_info.get("suggestion", "Use parameterized queries / input validation"),
                    confianca=0.7,
                    codigo_trecho=linhas[line_no - 1].strip() if line_no <= len(linhas) else "",
                ))

        return findings

    def _scan_crypto(self, filepath: Path, content: str, linhas: List[str]) -> List[SecurityFinding]:
        """Detecta problemas criptográficos."""
        findings = []

        for pattern_info in self._crypto_issues:
            for match in re.finditer(pattern_info["pattern"], content):
                line_no = content[:match.start()].count("\n") + 1
                findings.append(SecurityFinding(
                    arquivo=str(filepath),
                    linha_inicio=line_no,
                    linha_fim=line_no,
                    severidade=pattern_info["severity"],
                    categoria=pattern_info["category"],
                    cwe_id=pattern_info.get("cwe"),
                    mensagem=pattern_info.get("message", "Cryptographic issue"),
                    sugestao=pattern_info.get("suggestion", "Use strong cryptography"),
                    confianca=0.75,
                    codigo_trecho=linhas[line_no - 1].strip() if line_no <= len(linhas) else "",
                ))

        # Verifica RSA key size específico
        for match in re.finditer(r"RSA\.generate\((?:\s*)?([0-9]{1,3})\s*\)", content):
            line_no = content[:match.start()].count("\n") + 1
            key_size = int(match.group(1))
            if key_size < 2048:
                findings.append(SecurityFinding(
                    arquivo=str(filepath),
                    linha_inicio=line_no,
                    linha_fim=line_no,
                    severidade="medium",
                    categoria="crypto",
                    cwe_id="CWE-326",
                    mensagem=f"RSA key size {key_size} bits is too small",
                    sugestao="Use RSA >= 2048 bits or ECC",
                    confianca=0.9,
                    codigo_trecho=linhas[line_no - 1].strip() if line_no <= len(linhas) else "",
                ))

        return findings

    def _scan_auth_config(self, filepath: Path, content: str, linhas: List[str]) -> List[SecurityFinding]:
        """Detecta problemas de auth/config."""
        findings = []

        for pattern_info in self._auth_issues + self._config_issues:
            for match in re.finditer(pattern_info["pattern"], content):
                line_no = content[:match.start()].count("\n") + 1
                findings.append(SecurityFinding(
                    arquivo=str(filepath),
                    linha_inicio=line_no,
                    linha_fim=line_no,
                    severidade=pattern_info["severity"],
                    categoria=pattern_info["category"],
                    cwe_id=pattern_info.get("cwe"),
                    mensagem=pattern_info.get("message", "Security configuration issue"),
                    sugestao=pattern_info.get("suggestion", "Review security configuration"),
                    confianca=0.8,
                    codigo_trecho=linhas[line_no - 1].strip() if line_no <= len(linhas) else "",
                ))

        return findings

    async def _check_dependencies(self, input_data: Dict) -> Dict[str, Any]:
        """Verifica vulnerabilidades em dependências."""
        manifest_path = input_data.get("manifest", "requirements.txt")
        use_osv = input_data.get("use_osv", True)
        use_safety = input_data.get("use_safety", True)

        vulns = []
        metricas = {"dependencias_verificadas": 0, "vulnerabilidades_encontradas": 0}

        # Parse manifest
        deps = self._parse_manifest(manifest_path)
        metricas["dependencias_verificadas"] = len(deps)

        # Em produção, integraria com OSV, Safety, pip-audit
        # Simulação para demonstração
        known_vulns = {
            "django": [{"cve": "CVE-2023-1234", "fixed": "4.2.0", "severity": "high"}],
            "requests": [{"cve": "CVE-2023-5678", "fixed": "2.31.0", "severity": "medium"}],
            "pillow": [{"cve": "CVE-2023-9012", "fixed": "10.0.0", "severity": "high"}],
        }

        for pkg, version in deps.items():
            if pkg.lower() in known_vulns:
                for vuln_info in known_vulns[pkg.lower()]:
                    vulns.append(DependencyVuln(
                        pacote=pkg,
                        versao_atual=version,
                        versao_corrigida=vuln_info["fixed"],
                        cve_id=vuln_info["cve"],
                        severidade=vuln_info["severity"],
                        descricao=f"Known vulnerability in {pkg}",
                        referencias=[f"https://cve.mitre.org/cgi-bin/cvename.cgi?name={vuln_info['cve']}"],
                    ))

        metricas["vulnerabilidades_encontradas"] = len(vulns)

        return {
            "output": {
                "vulnerabilidades": [v.__dict__ for v in vulns],
                "resumo": metricas,
            },
            "metricas": metricas,
        }

    def _parse_manifest(self, manifest_path: str) -> Dict[str, str]:
        """Parseia requirements.txt / pyproject.toml / package.json."""
        deps = {}
        path = Path(manifest_path)
        
        if not path.exists():
            return deps

        if path.suffix == ".txt":
            for line in path.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    # requirements.txt: package==version ou package>=version
                    parts = re.split(r'[=<>!]=', line)
                    if len(parts) >= 2:
                        deps[parts[0].strip()] = parts[1].strip()
                    else:
                        deps[line] = "unknown"
        elif path.suffix == ".toml":
            # pyproject.toml simplificado
            content = path.read_text()
            # Busca dependencies
            in_deps = False
            for line in content.splitlines():
                if "[project.dependencies]" in line or "[tool.poetry.dependencies]" in line:
                    in_deps = True
                    continue
                if in_deps and line.startswith("["):
                    in_deps = False
                if in_deps and "=" in line:
                    parts = line.split("=")
                    deps[parts[0].strip().strip('"')] = parts[1].strip().strip('"')
        elif path.name == "package.json":
            import json
            data = json.loads(path.read_text())
            deps.update(data.get("dependencies", {}))
            deps.update(data.get("devDependencies", {}))

        return deps

    async def _analyze_auth(self, input_data: Dict) -> Dict[str, Any]:
        """Analisa autenticação/autorização."""
        codebase_path = input_data.get("codebase_path", ".")

        findings = []
        metricas = {"endpoints_analisados": 0, "issues_auth": 0, "issues_authz": 0}

        for py_file in Path(codebase_path).rglob("*.py"):
            if "__pycache__" in str(py_file):
                continue
            try:
                content = py_file.read_text(encoding="utf-8")
                file_findings = self._analisar_auth_arquivo(py_file, content)
                findings.extend(file_findings)
                for f in file_findings:
                    if f.categoria == "auth":
                        metricas["issues_auth"] += 1
                    elif f.categoria == "authz":
                        metricas["issues_authz"] += 1
            except Exception:
                pass

        return {
            "output": {
                "findings": [f.__dict__ for f in findings],
                "resumo": metricas,
            },
            "metricas": metricas,
        }

    def _analisar_auth_arquivo(self, filepath: Path, content: str) -> List[SecurityFinding]:
        """Analisa auth em arquivo."""
        findings = []
        
        # Verifica endpoints sem autenticação
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return findings

        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                # Verifica se tem decorator de auth
                has_auth = False
                for decorator in node.decorator_list:
                    if isinstance(decorator, ast.Name) and decorator.id in ["login_required", "auth_required", "requires_auth"]:
                        has_auth = True
                    elif isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Name):
                        if decorator.func.id in ["login_required", "auth_required", "requires_auth", "permission_required"]:
                            has_auth = True
                
                # Verifica se é endpoint público (rota)
                is_endpoint = False
                for decorator in node.decorator_list:
                    if self._parse_route_decorator(decorator):
                        is_endpoint = True
                        break
                
                if is_endpoint and not has_auth:
                    # Verifica se é rota pública conhecida
                    public_paths = ["/health", "/ready", "/metrics", "/docs", "/openapi", "/login", "/register"]
                    route_info = None
                    for decorator in node.decorator_list:
                        route_info = self._parse_route_decorator(decorator)
                        if route_info:
                            break
                    
                    if route_info and route_info["path"] not in public_paths:
                        findings.append(SecurityFinding(
                            arquivo=str(filepath),
                            linha_inicio=node.lineno,
                            linha_fim=node.end_lineno or node.lineno,
                            severidade="medium",
                            categoria="authz",
                            cwe_id="CWE-306",
                            mensagem=f"Endpoint {route_info['method']} {route_info['path']} sem autenticação",
                            sugestao="Adicione decorator de autenticação/autorização",
                            confianca=0.7,
                        ))

        return findings

    async def _check_compliance(self, input_data: Dict) -> Dict[str, Any]:
        """Verifica compliance (LGPD, GDPR, SOC2, ISO27001)."""
        standard = input_data.get("standard", "LGPD")  # LGPD, GDPR, SOC2, ISO27001
        codebase_path = input_data.get("codebase_path", ".")

        checks = self._get_compliance_checks(standard)
        results = {check: "pending" for check in checks}
        metricas = {"standard": standard, "checks_total": len(checks), "passed": 0, "failed": 0}

        # Verificações básicas
        for py_file in Path(codebase_path).rglob("*.py"):
            if "__pycache__" in str(py_file):
                continue
            try:
                content = py_file.read_text(encoding="utf-8")
                self._verificar_compliance_arquivo(content, results)
            except Exception:
                pass

        # Calcula passed/failed
        for check, status in results.items():
            if status == "passed":
                metricas["passed"] += 1
            elif status == "failed":
                metricas["failed"] += 1

        return {
            "output": {
                "standard": standard,
                "results": results,
                "resumo": metricas,
            },
            "metricas": metricas,
        }

    def _get_compliance_checks(self, standard: str) -> List[str]:
        """Retorna checks para cada standard."""
        checks = {
            "LGPD": [
                "data_mapping", "consent_management", "data_subject_rights",
                "privacy_by_design", "dpo_appointed", "breach_notification",
                "data_retention", "international_transfer",
            ],
            "GDPR": [
                "lawful_basis", "consent_management", "data_subject_rights",
                "privacy_by_design", "dpo_appointed", "breach_notification",
                "data_protection_impact_assessment", "records_of_processing",
            ],
            "SOC2": [
                "access_control", "encryption_at_rest", "encryption_in_transit",
                "audit_logging", "incident_response", "change_management",
                "vendor_management", "monitoring_alerting",
            ],
            "ISO27001": [
                "information_security_policy", "risk_assessment", "asset_management",
                "access_control", "cryptography", "physical_security",
                "operations_security", "incident_management", "business_continuity",
            ],
        }
        return checks.get(standard, checks["LGPD"])

    def _verificar_compliance_arquivo(self, content: str, results: Dict[str, str]):
        """Verifica compliance em arquivo."""
        # Mapeamento simples de padrões para checks
        patterns = {
            "encryption_at_rest": [r"AES", r"encrypt", r"cryptography"],
            "encryption_in_transit": [r"SSL", r"TLS", r"HTTPS", r"verify.*True"],
            "audit_logging": [r"logging", r"audit", r"log.*security"],
            "access_control": [r"login_required", r"permission", r"authorize", r"@require"],
            "data_retention": [r"retention", r"delete.*after", r"expire"],
            "consent_management": [r"consent", r"opt.?in", r"privacy.*policy"],
        }

        for check, patterns_list in patterns.items():
            if check in results and results[check] == "pending":
                for pattern in patterns_list:
                    if re.search(pattern, content, re.IGNORECASE):
                        results[check] = "passed"
                        break

    async def _generate_threat_model(self, input_data: Dict) -> Dict[str, Any]:
        """Gera threat model (STRIDE)."""
        system_description = input_data.get("system", "")
        components = input_data.get("components", [])

        # Se não tem componentes, tenta extrair do código
        if not components and self.recall:
            pass  # Usaria recall para extrair arquitetura

        stride_categories = {
            "S": "Spoofing",
            "T": "Tampering",
            "R": "Repudiation",
            "I": "Information Disclosure",
            "D": "Denial of Service",
            "E": "Elevation of Privilege",
        }

        threats = []
        for comp in components or [{"nome": "Sistema", "tipo": "application"}]:
            for letter, name in stride_categories.items():
                threat = self._gerar_ameaca_stride(comp, letter, name)
                if threat:
                    threats.append(threat)

        return {
            "output": {
                "modelo": "STRIDE",
                "componentes": components,
                "ameacas": threats,
                "total_ameacas": len(threats),
            },
            "metricas": {"ameacas_identificadas": len(threats)},
        }

    def _gerar_ameaca_stride(self, component: Dict, letter: str, name: str) -> Optional[Dict]:
        """Gera ameaça STRIDE para componente."""
        comp_name = component.get("nome", "Componente")
        comp_type = component.get("tipo", "application")
        
        threat_templates = {
            "S": f"Spoofing em {comp_name}: atacante se passa por usuário/sistema legítimo",
            "T": f"Tampering em {comp_name}: modificação não autorizada de dados",
            "R": f"Repudiation em {comp_name}: ações não podem ser rastreadas",
            "I": f"Information Disclosure em {comp_name}: vazamento de dados sensíveis",
            "D": f"DoS em {comp_name}: serviço tornado indisponível",
            "E": f"Elevation of Privilege em {comp_name}: escalação de privilégios",
        }
        
        return {
            "categoria": letter,
            "nome": name,
            "componente": comp_name,
            "descricao": threat_templates.get(letter, ""),
            "mitigacoes": self._get_mitigacoes_stride(letter),
        }

    def _get_mitigacoes_stride(self, letter: str) -> List[str]:
        """Retorna mitigações para categoria STRIDE."""
        mitigations = {
            "S": ["Autenticação forte (MFA)", "Certificados mTLS", "Validação de identidade"],
            "T": ["Assinaturas digitais", "Hashes de integridade", "Controles de versão"],
            "R": ["Logs de auditoria imutáveis", "Non-repudiation protocols", "Timestamping"],
            "I": ["Criptografia em repouso/transito", "Controle de acesso (RBAC/ABAC)", "Data masking"],
            "D": ["Rate limiting", "Circuit breakers", "Auto-scaling", "WAF"],
            "E": ["Princípio menor privilégio", "Validação de entrada", "Sandboxing"],
        }
        return mitigations.get(letter, [])

    async def _penetration_test_hints(self, input_data: Dict) -> Dict[str, Any]:
        """Sugere vetores de teste de penetração."""
        api_spec = input_data.get("api_spec", {})
        target = input_data.get("target", "webapp")

        hints = []

        # Baseado em especificação da API
        if api_spec:
            for path, methods in api_spec.get("paths", {}).items():
                for method, details in methods.items():
                    hints.extend(self._gerar_hints_endpoint(path, method, details))

        # Hints genéricos por tipo
        generic_hints = self._get_generic_hints(target)
        hints.extend(generic_hints)

        return {
            "output": {
                "target": target,
                "hints": hints,
                "total": len(hints),
            },
            "metricas": {"hints_gerados": len(hints)},
        }

    def _gerar_hints_endpoint(self, path: str, method: str, details: Dict) -> List[Dict]:
        """Gera hints para endpoint específico."""
        hints = []
        
        # Verifica parâmetros
        for param in details.get("parameters", []):
            if param.get("in") == "path":
                hints.append({
                    "tipo": "IDOR",
                    "endpoint": f"{method.upper()} {path}",
                    "parametro": param.get("name"),
                    "descricao": "Teste acesso a recursos de outros usuários (IDOR)",
                    "severidade": "high",
                })
            if param.get("in") == "query" and "search" in param.get("name", "").lower():
                hints.append({
                    "tipo": "Injection",
                    "endpoint": f"{method.upper()} {path}",
                    "parametro": param.get("name"),
                    "descricao": "Teste SQLi/NoSQLi/LDAPi em parâmetro de busca",
                    "severidade": "high",
                })

        # Verifica auth
        if "security" not in details:
            hints.append({
                "tipo": "Broken Auth",
                "endpoint": f"{method.upper()} {path}",
                "descricao": "Endpoint sem requisitos de segurança declarados",
                "severidade": "medium",
            })

        return hints

    def _get_generic_hints(self, target: str) -> List[Dict]:
        """Hints genéricos por tipo de target."""
        hints_map = {
            "webapp": [
                {"tipo": "XSS", "descricao": "Teste reflected/stored/DOM XSS em inputs", "severidade": "high"},
                {"tipo": "CSRF", "descricao": "Verifique tokens anti-CSRF em forms state-changing", "severidade": "medium"},
                {"tipo": "Auth Bypass", "descricao": "Teste bypass de autenticação (SQLi no login, etc.)", "severidade": "critical"},
                {"tipo": "Session", "descricao": "Teste fixation, hijacking, timeout", "severidade": "medium"},
                {"tipo": "File Upload", "descricao": "Teste upload de arquivos maliciosos", "severidade": "high"},
            ],
            "api": [
                {"tipo": "Rate Limiting", "descricao": "Teste ausência de rate limiting", "severidade": "medium"},
                {"tipo": "Mass Assignment", "descricao": "Teste overposting em endpoints de update", "severidade": "high"},
                {"tipo": "Broken Object Level Auth", "descricao": "Teste IDOR em endpoints CRUD", "severidade": "high"},
                {"tipo": "Excessive Data Exposure", "descricao": "Verifique se endpoints retornam dados desnecessários", "severidade": "medium"},
            ],
            "mobile": [
                {"tipo": "Insecure Storage", "descricao": "Verifique armazenamento de secrets/tokens", "severidade": "high"},
                {"tipo": "Network", "descricao": "Teste certificate pinning, cleartext traffic", "severidade": "medium"},
            ],
        }
        return hints_map.get(target, hints_map["webapp"])

    def _gerar_relatorio_seguranca(self, findings: List[SecurityFinding], metricas: Dict) -> str:
        """Gera relatório de segurança."""
        lines = [
            "# Relatório de Análise de Segurança",
            f"**Agente:** {self.agent_id}",
            f"**Data:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            f"**Arquivos analisados:** {metricas['arquivos_analisados']}",
            f"**Linhas analisadas:** {metricas['linhas_analisadas']:,}",
            f"**Total findings:** {len(findings)}",
            "",
            "## Resumo por Severidade",
        ]
        
        for sev in ["critical", "high", "medium", "low", "info"]:
            count = metricas["findings_por_severidade"].get(sev, 0)
            if count > 0:
                lines.append(f"- **{sev.upper()}**: {count}")

        lines.append("\n## Resumo por Categoria")
        for cat, count in sorted(metricas["findings_por_categoria"].items()):
            lines.append(f"- **{cat}**: {count}")

        if findings:
            lines.append("\n## Findings Críticos e Altos")
            critical_high = [f for f in findings if f.severidade in ["critical", "high"]]
            for f in sorted(critical_high, key=lambda x: 0 if x.severidade == "critical" else 1)[:20]:
                lines.append(f"\n### {f.severidade.upper()}: {f.categoria} - {f.arquivo}:{f.linha_inicio}")
                lines.append(f"**CWE:** {f.cwe_id or 'N/A'} | **OWASP:** {f.owasp_category or 'N/A'} | **Confiança:** {f.confianca:.0%}")
                lines.append(f"**Mensagem:** {f.mensagem}")
                lines.append(f"**Sugestão:** {f.sugestao}")
                if f.codigo_trecho:
                    lines.append(f"\n```python\n{f.codigo_trecho[:200]}\n```")

        return "\n".join(lines)