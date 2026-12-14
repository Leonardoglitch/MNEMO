@echo off
REM ============================================
REM MNEMO Load Test Runner (k6) - Batch Version
REM ============================================

setlocal enabledelayedexpansion

REM Configurações padrão
set SCENARIO=load
set BASE_URL=http://localhost:8000
set VUS=0
set DURATION=
set OUTPUT_JSON=
set VERBOSE=false
set DRY_RUN=false

REM Parse argumentos
:parse_args
if "%~1"=="" goto :run_tests
if "%~1"=="-scenario" set SCENARIO=%~2 & shift & shift & goto :parse_args
if "%~1"=="-baseurl" set BASE_URL=%~2 & shift & shift & goto :parse_args
if "%~1"=="-vus" set VUS=%~2 & shift & shift & goto :parse_args
if "%~1"=="-duration" set DURATION=%~2 & shift & shift & goto :parse_args
if "%~1"=="-output" set OUTPUT_JSON=%~2 & shift & shift & goto :parse_args
if "%~1"=="-verbose" set VERBOSE=true & shift & goto :parse_args
if "%~1"=="-dryrun" set DRY_RUN=true & shift & goto :parse_args
shift
goto :parse_args

:run_tests
echo ============================================
echo MNEMO Load Test Runner (k6) - Batch Version
echo ============================================
echo.

REM Verifica k6
k6 version >nul 2>&1
if errorlevel 1 (
    echo [ERRO] k6 nao encontrado!
    echo Instale com: choco install k6  ou  scoop install k6
    exit /b 1
)
echo [OK] k6 encontrado

REM Verifica API
echo Verificando API em %BASE_URL%...
curl -s -o nul -w "%{http_code}" %BASE_URL%/health | findstr /r /c:"200" >nul
if errorlevel 1 (
    echo [ERRO] API nao disponivel em %BASE_URL%
    echo Inicie a API com:
    echo   python -m uvicorn api_memoria:app --host 0.0.0.0 --port 8000
    exit /b 1
)
echo [OK] API respondendo

REM Configura variáveis de ambiente para k6
set BASE_URL=%BASE_URL%
set TEST_TYPE=%SCENARIO%

REM Monta argumentos do k6
set K6_ARGS=run --scenario %SCENARIO% "%~dp0k6_load_test.js"

if not "%VUS%"=="0" set K6_ARGS=%K6_ARGS% --vus %VUS%
if not "%DURATION%"=="" set K6_ARGS=%K6_ARGS% --duration %DURATION%
if not "%OUTPUT_JSON%"=="" set K6_ARGS=%K6_ARGS% --out json=%OUTPUT_JSON%
if "%VERBOSE%"=="true" set K6_ARGS=%K6_ARGS% --verbose
if "%DRY_RUN%"=="true" set K6_ARGS=%K6_ARGS% --dry-run

echo.
echo Executando: k6 %K6_ARGS%
echo Cenario: %SCENARIO%
echo Base URL: %BASE_URL%
if not "%VUS%"=="0" echo VUs: %VUS%
if not "%DURATION%"=="" echo Duracao: %DURATION%
echo.

REM Executa k6
k6 %K6_ARGS%

if errorlevel 1 (
    echo.
    echo [FALHA] Teste falhou (exit code: %errorlevel%)
    exit /b %errorlevel%
) else (
    echo.
    echo [SUCESSO] Teste concluido com sucesso!
    exit /b 0
)