#!/bin/bash
# Abre o Laço no Mac: clique duas vezes neste arquivo.
# Se o Mac bloquear: Ajustes do Sistema > Privacidade e Segurança > "Abrir Mesmo Assim".
cd "$(dirname "$0")" || exit 1
export LACO_PELO_ATALHO=1
export PATH="/usr/local/bin:/opt/homebrew/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:$PATH"

PYTHON=""
for candidato in python3.15 python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$candidato" >/dev/null 2>&1 && \
     "$candidato" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
    PYTHON="$candidato"
    break
  fi
done

if [ -z "$PYTHON" ]; then
  echo
  echo "  Não encontrei o Python 3.10 ou mais novo neste Mac."
  echo "  Vou abrir a página de download. Instale e clique de novo neste arquivo."
  open "https://www.python.org/downloads/macos/" 2>/dev/null
  exit 1
fi

"$PYTHON" iniciar.py
