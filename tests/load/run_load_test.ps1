<#
.SYNOPSIS
    Executa testes de carga k6 para MNEMO API

.DESCRIPTION
    Script PowerShell para facilitar execução de testes de carga k6
    com diferentes cenários e configurações.

.PARAMETER Scenario
    Cenário de teste: smoke, load, stress, spike, all

.PARAMETER BaseUrl
    URL base da API MNEMO (padrão: http://localhost:8000)

.PARAMETER VUs
    Número de virtual users (para cenários customizados)

.PARAMETER Duration
    Duração do teste (ex: 1m, 2m, 5m)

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

function Check-K6Installed() {
    try {
        $version = k6 version 2>&1 | Select-Object -First 1
        Write-Colored "✓ k6 encontrado: $version" $green
        return $true
    } catch {
        Write-Colored "✗ k6 não encontrado!" $red
        Write-Colored "Instale com: choco install k6  ou  scoop install k6" $yellow
        return $false
    }
}

function Check-ApiHealth($baseUrl) {
    Write-Colored "`nVerificando API em $baseUrl..." $cyan
    try {
        $response = Invoke-RestMethod -Uri "$baseUrl/health" -Method Get -TimeoutSec 10
        if ($response.status -eq 'ok') {
            Write-Colored "✓ API respondendo: $($response.status)" $green
            return $true
        }
    } catch {
        Write-Colored "✗ API não disponível em $baseUrl" $red
        Write-Colored "  Inicie a API com: python -m uvicorn api_memoria:app --host 0.0.0.0 --port 8000" $yellow
        return $false
    }
}

function Run-K6Test($scenario, $baseUrl, $vus, $duration, $outputJson, $verbose, $dryRun) {
    $scriptPath = Join-Path $PSScriptRoot "k6_load_test.js"
    
    if (-not (Test-Path $scriptPath)) {
        Write-Colored "✗ Script k6 não encontrado: $scriptPath" $red
        return $false
    }

    $env:BASE_URL = $baseUrl
    $env:TEST_TYPE = $scenario

    $args = @(
        'run',
        '--scenario', $scenario,
        $scriptPath
    )

    if ($vus -gt 0) {
        $args += '--vus', $vus.ToString()
    }

    if ($duration) {
        $args += '--duration', $duration
    }

    if ($outputJson) {
        $args += '--out', "json=$outputJson"
    }

    if ($verbose) {
        $args += '--verbose'
    }

    if ($dryRun) {
        $args += '--dry-run'
    }

    Write-Colored "`nExecutando: k6 $($args -join ' ')" $cyan
    Write-Colored "Cenário: $scenario | Base URL: $baseUrl" $cyan
    if ($vus) { Write-Colored "VUs: $vus" $cyan }
    if ($duration) { Write-Colored "Duração: $duration" $cyan }
    Write-Colored "" $cyan

    $startTime = Get-Date
    $exitCode = 0

    try {
        & k6 @args
        $exitCode = $LASTEXITCODE
    } catch {
        Write-Colored "Erro ao executar k6: $_" $red
        return $false
    }

    $elapsed = (Get-Date) - $startTime
    Write-Colored "`nTempo total: $($elapsed.ToString('mm\:ss'))" $cyan

    if ($exitCode -eq 0) {
        Write-Colored "✓ Teste concluído com sucesso!" $green
        return $true
    } else {
        Write-Colored "✗ Teste falhou (exit code: $exitCode)" $red
        return $false
    }
}

# ============================================
# MAIN
# ============================================

Write-Colored "╔══════════════════════════════════════════╗" $cyan
Write-Colored "║     MNEMO Load Test Runner (k6)          ║" $cyan
Write-Colored "╚══════════════════════════════════════════╝" $cyan

# Verifica k6
if (-not (Check-K6Installed)) {
    exit 1
}

# Verifica API
if (-not (Check-ApiHealth $BaseUrl)) {
    Write-Colored "`nDica: Inicie a API antes de rodar os testes:" $yellow
    Write-Colored "  cd C:\Users\leona\Documents\Projeto\MNEMO" $yellow
    Write-Colored "  python -m uvicorn api_memoria:app --host 0.0.0.0 --port 8000" $yellow
    exit 1
}

# Executa cenários
$success = $true

switch ($Scenario) {
    'all' {
        $scenarios = @('smoke', 'load', 'stress', 'spike')
        foreach ($s in $scenarios) {
            Write-Colored "`n═══ $s ═══" $cyan
            if (-not (Run-K6Test $s $BaseUrl $VUs $Duration $OutputJson $Verbose $DryRun)) {
                $success = $false
                if (-not $DryRun) { break }
            }
            Start-Sleep -Seconds 5  # Pausa entre cenários
        }
    }
    default {
        $success = Run-K6Test $Scenario $BaseUrl $VUs $Duration $OutputJson $Verbose $DryRun
    }
}

# Resultado final
Write-Colored "`n═══ RESULTADO FINAL ═══" $cyan
if ($success) {
    Write-Colored "✓ TODOS OS TESTES PASSARAM" $green
    exit 0
} else {
    Write-Colored "✗ ALGUNS TESTES FALHARAM" $red
    exit 1
}