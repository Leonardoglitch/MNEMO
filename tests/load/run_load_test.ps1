<#
.SYNOPSIS
    Executa testes de carga k6 para MNEMO API

.DESCRIPTION
    Script PowerShell para facilitar execução de testes de carga k6
    com diferentes cenários e configurações.

.PARAMETER Scenario
    Cenario de teste: smoke, load, stress, spike, all

.PARAMETER BaseUrl
    URL base da API MNEMO (padrao: http://localhost:8000)

.PARAMETER VUs
    Numero de virtual users (para cenarios customizados)

.PARAMETER Duration
    Duracao do teste (ex: 1m, 2m, 5m)

.PARAMETER OutputJson
    Arquivo para salvar resultados em JSON

.PARAMETER Verbose
    Executa com output verboso

.EXAMPLE
    .\run_load_test.ps1 -Scenario smoke

.EXAMPLE
    .\run_load_test.ps1 -Scenario load -BaseUrl http://api.mnemo.local

.EXAMPLE
    .\run_load_test.ps1 -Scenario stress -VUs 100 -Duration 5m

.EXAMPLE
    .\run_load_test.ps1 -Scenario all -OutputJson results.json
#>

param(
    [ValidateSet('smoke', 'load', 'stress', 'spike', 'all')]
    [string]$Scenario = 'load',

    [string]$BaseUrl = 'http://localhost:8000',

    [int]$VUs = 0,

    [string]$Duration = '',

    [string]$OutputJson = '',

    [switch]$Verbose,

    [switch]$DryRun
)

# Cores para output
$green = [ConsoleColor]::Green
$yellow = [ConsoleColor]::Yellow
$red = [ConsoleColor]::Red
$cyan = [ConsoleColor]::Cyan

function Write-Colored($message, $color) {
    Write-Host $message -ForegroundColor $color
}

function Test-K6Installed() {
    try {
        $version = k6 version 2>&1 | Select-Object -First 1
        Write-Colored "[OK] k6 encontrado: $version" $green
        return $true
    } catch {
        Write-Colored "[ERRO] k6 nao encontrado!" $red
        Write-Colored "Instale com: choco install k6  ou  scoop install k6" $yellow
        return $false
    }
}

function Test-ApiHealth($baseUrl) {
    Write-Colored "`nVerificando API em $baseUrl..." $cyan
    try {
        $response = Invoke-RestMethod -Uri "$baseUrl/health" -Method Get -TimeoutSec 10
        if ($response.status -eq 'ok') {
            Write-Colored "[OK] API respondendo: $($response.status)" $green
            return $true
        }
    } catch {
        Write-Colored "[ERRO] API nao disponivel em $baseUrl" $red
        Write-Colored "  Inicie a API com: python -m uvicorn api_memoria:app --host 0.0.0.0 --port 8000" $yellow
        return $false
    }
}

function Invoke-K6Test($scenario, $baseUrl, $vus, $duration, $outputJson, $verbose, $dryRun) {
    $scriptPath = Join-Path $PSScriptRoot "k6_load_test.js"

    if (-not (Test-Path $scriptPath)) {
        Write-Colored "[ERRO] Script k6 nao encontrado: $scriptPath" $red
        return $false
    }

    $env:BASE_URL = $baseUrl
    $env:TEST_TYPE = $scenario

    $k6Args = @(
        'run',
        '--scenario', $scenario,
        $scriptPath
    )

    if ($vus -gt 0) {
        $k6Args += '--vus', $vus.ToString()
    }

    if ($duration) {
        $k6Args += '--duration', $duration
    }

    if ($outputJson) {
        $k6Args += '--out', "json=$outputJson"
    }

    if ($verbose) {
        $k6Args += '--verbose'
    }

    if ($dryRun) {
        $k6Args += '--dry-run'
    }

    Write-Colored "`nExecutando: k6 $($k6Args -join ' ')" $cyan
    Write-Colored "Cenario: $scenario | Base URL: $baseUrl" $cyan
    if ($vus) { Write-Colored "VUs: $vus" $cyan }
    if ($duration) { Write-Colored "Duracao: $duration" $cyan }
    Write-Colored "" $cyan

    $startTime = Get-Date
    $exitCode = 0

    try {
        & k6 @k6Args
        $exitCode = $LASTEXITCODE
    } catch {
        Write-Colored "Erro ao executar k6: $_" $red
        return $false
    }

    $elapsed = (Get-Date) - $startTime
    Write-Colored "`nTempo total: $($elapsed.ToString('mm\:ss'))" $cyan

    if ($exitCode -eq 0) {
        Write-Colored "[OK] Teste concluido com sucesso!" $green
        return $true
    } else {
        Write-Colored "[ERRO] Teste falhou (exit code: $exitCode)" $red
        return $false
    }
}

# ============================================
# MAIN
# ============================================

Write-Colored "============================================" $cyan
Write-Colored "    MNEMO Load Test Runner (k6)            " $cyan
Write-Colored "============================================" $cyan

# Verifica k6
if (-not (Test-K6Installed)) {
    exit 1
}

# Verifica API
if (-not (Test-ApiHealth $BaseUrl)) {
    Write-Colored "`nDica: Inicie a API antes de rodar os testes:" $yellow
    Write-Colored "  cd C:\Users\leona\Documents\Projeto\MNEMO" $yellow
    Write-Colored "  python -m uvicorn api_memoria:app --host 0.0.0.0 --port 8000" $yellow
    exit 1
}

# Executa cenarios
$success = $true

switch ($Scenario) {
    'all' {
        $scenarios = @('smoke', 'load', 'stress', 'spike')
        foreach ($s in $scenarios) {
            Write-Colored "`n=== $s ===" $cyan
            if (-not (Invoke-K6Test $s $BaseUrl $VUs $Duration $OutputJson $Verbose $DryRun)) {
                $success = $false
                if (-not $DryRun) { break }
            }
            Start-Sleep -Seconds 5  # Pausa entre cenarios
        }
    }
    default {
        $success = Invoke-K6Test $Scenario $BaseUrl $VUs $Duration $OutputJson $Verbose $DryRun
    }
}

# Resultado final
Write-Colored "`n=== RESULTADO FINAL ===" $cyan
if ($success) {
    Write-Colored "[OK] TODOS OS TESTES PASSARAM" $green
    exit 0
} else {
    Write-Colored "[ERRO] ALGUNS TESTES FALHARAM" $red
    exit 1
}