@echo off
rem Abre o Laco: clique duas vezes neste arquivo.
rem (As mensagens aqui ficam sem acento de proposito: a janela preta do Windows
rem  nem sempre mostra acentos de arquivos .bat. O resto aparece com acento.)
setlocal
cd /d "%~dp0"
title Laco - assistente de cuidado
set "LACO_PELO_ATALHO=1"

if not exist "iniciar.py" goto dentro_do_zip

where py >nul 2>&1
if not errorlevel 1 goto com_py

python --version >nul 2>&1
if not errorlevel 1 goto com_python

echo.
echo  Nao encontrei o Python neste computador.
echo  Vou abrir a pagina de download do Python.
echo  Instale, marque a opcao "Add python.exe to PATH" e depois
echo  clique de novo neste arquivo.
start "" "https://www.python.org/downloads/windows/"
goto fim

:com_py
py iniciar.py
goto fim

:com_python
python iniciar.py
goto fim

:dentro_do_zip
echo.
echo  Parece que voce abriu este arquivo de dentro do ZIP.
echo  Primeiro extraia a pasta: clique com o botao direito no ZIP
echo  e escolha "Extrair tudo". Depois abra este arquivo na pasta extraida.
goto fim

:fim
echo.
pause
endlocal
