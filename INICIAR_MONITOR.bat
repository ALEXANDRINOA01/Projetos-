@echo off
chcp 65001 >nul
title Site_CIEVS - Monitor de Noticias em Saude (CIEVS)
cd /d "%~dp0"

echo.
echo ============================================================
echo   Site_CIEVS - Monitor de Noticias em Saude
echo   Acesso restrito a rede interna (sem exposicao a internet)
echo ============================================================
echo.

rem Senha opcional, desligada por padrao. Para ligar a pedido do Helio,
rem remova o "rem" abaixo e substitua pela senha definida pela gestao:
rem set SENHA_ACESSO=

py -3 "%~dp0Site_CIEVS.py"
set ERRO=%ERRORLEVEL%

if not "%ERRO%"=="0" (
    echo.
    echo [ERRO] Nao foi possivel iniciar o monitor ^(codigo %ERRO%^).
    echo Verifique se o Python 3 esta instalado e tente novamente.
    echo.
    pause
)
