"""Abre o Laço sem precisar digitar comandos.

No Windows: clique duas vezes em "1 - INICIAR (Windows).bat".
No Mac: clique duas vezes em "1 - INICIAR (Mac).command".
Ou, num terminal aberto nesta pasta: python iniciar.py

O que acontece, na ordem:
1. Confere se o Python é 3.10 ou mais novo.
2. Na primeira vez, cria a pasta .venv (um "Python só do Laço") e instala as bibliotecas
   do requirements.txt. Leva 1 ou 2 minutos e precisa de internet.
3. Na primeira vez, pede a chave do Gemini, testa e guarda no arquivo .env.
4. Liga o Laço e abre o navegador.

Para desligar o Laço, feche a janela preta (ou aperte Ctrl+C nela).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional

PASTA = Path(__file__).resolve().parent
VENV = PASTA / ".venv"
ARQUIVO_ENV = PASTA / ".env"
ARQUIVO_ENV_EXEMPLO = PASTA / ".env.example"
REQUISITOS = PASTA / "requirements.txt"
MARCA_INSTALACAO = VENV / "laco-instalado.txt"
VERSAO_MINIMA = (3, 10)
PORTA_PADRAO = 8000
MODELO_PADRAO = "gemini-3.5-flash-lite"  # o mesmo de laco/config.py
PAGINA_DA_CHAVE = "https://aistudio.google.com/apikey"
LINHA = "  " + "-" * 62


class FalhaInicio(Exception):
    """Um problema que a pessoa consegue resolver sozinha (com a explicação de como)."""

    def __init__(self, problema: str, solucao: str = ""):
        super().__init__(problema)
        self.problema = problema
        self.solucao = solucao


def avisar(*linhas: str) -> None:
    print()
    for linha in linhas:
        print(f"  {linha}" if linha else "")


def pausar_se_preciso() -> None:
    """Se o programa foi aberto com dois cliques direto no iniciar.py (Windows), a janela
    fecharia antes de dar para ler o erro. Os atalhos .bat e .command já seguram a janela."""
    if os.environ.get("LACO_PELO_ATALHO") or os.name != "nt" or not sys.stdin or not sys.stdin.isatty():
        return
    try:
        input("\n  Aperte Enter para fechar esta janela.")
    except EOFError:
        pass


# ---------------------------------------------------------------------------
# Etapa 1: o "Python só do Laço" (.venv) com as bibliotecas instaladas
# ---------------------------------------------------------------------------
def python_do_venv(venv: Optional[Path] = None) -> Path:
    venv = venv or VENV
    if os.name == "nt":
        return venv / "Scripts" / "python.exe"
    return venv / "bin" / "python"


def assinatura_requisitos(arquivo: Optional[Path] = None) -> str:
    arquivo = arquivo or REQUISITOS
    conteudo = arquivo.read_bytes() if arquivo.exists() else b""
    return hashlib.sha256(conteudo).hexdigest()


def _roda(comando: list[str]) -> bool:
    try:
        return subprocess.run(comando, capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def venv_funciona(py: Path) -> bool:
    return py.exists() and _roda([str(py), "-c", "import sys"])


def bibliotecas_ok(py: Path) -> bool:
    if not MARCA_INSTALACAO.exists():
        return False
    if MARCA_INSTALACAO.read_text(encoding="utf-8").strip() != assinatura_requisitos():
        return False  # o requirements.txt mudou: instala de novo
    return _roda([str(py), "-c", "import flask, requests, pydantic, dotenv, tzdata"])


def preparar_python() -> Path:
    """Cria a pasta .venv e instala as bibliotecas (só na primeira vez). Devolve o Python dela."""
    py = python_do_venv()
    if not venv_funciona(py):
        if VENV.exists():
            avisar("A pasta .venv estava com defeito (talvez o Python tenha sido atualizado). Vou refazer.")
            shutil.rmtree(VENV, ignore_errors=True)
        avisar("Preparando o Python do Laço (só na primeira vez)...")
        criou = subprocess.run([sys.executable, "-m", "venv", str(VENV)]).returncode == 0
        if not criou or not venv_funciona(py):
            raise FalhaInicio("Não consegui criar a pasta .venv dentro da pasta do Laço.",
                              "Reinstale o Python (python.org) e abra o atalho de novo.")
    if not bibliotecas_ok(py):
        avisar("Instalando as bibliotecas do Laço.",
               "Só na primeira vez: leva 1 ou 2 minutos e precisa de internet.", "")
        comando = [str(py), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(REQUISITOS)]
        if subprocess.run(comando).returncode != 0:
            raise FalhaInicio("Não consegui instalar as bibliotecas.",
                              "Confira se a internet está funcionando e abra o atalho de novo.")
        MARCA_INSTALACAO.write_text(assinatura_requisitos(), encoding="utf-8")
        avisar("Bibliotecas instaladas.")
    return py


def etapa1() -> int:
    if sys.version_info < VERSAO_MINIMA:
        versao = f"{sys.version_info.major}.{sys.version_info.minor}"
        raise FalhaInicio(f"Este computador tem o Python {versao}, e o Laço precisa do 3.10 ou mais novo.",
                          "Instale o Python mais novo em python.org e abra o atalho de novo.")
    py = preparar_python()
    try:
        return subprocess.call([str(py), str(Path(__file__).resolve()), "--etapa2"])
    except KeyboardInterrupt:
        return 0


# ---------------------------------------------------------------------------
# Etapa 2 (já dentro do Python do Laço): chave do Gemini, porta e liga o servidor
# ---------------------------------------------------------------------------
def ler_env(arquivo: Optional[Path] = None) -> dict[str, str]:
    """Lê o .env como um dicionário simples (NOME=valor)."""
    arquivo = arquivo or ARQUIVO_ENV
    valores: dict[str, str] = {}
    if arquivo.exists():
        for linha in arquivo.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if linha and not linha.startswith("#") and "=" in linha:
                nome, valor = linha.split("=", 1)
                valores[nome.strip()] = valor.strip().strip('"').strip("'")
    return valores


def gravar_no_env(nome: str, valor: str, arquivo: Optional[Path] = None,
                  exemplo: Optional[Path] = None) -> None:
    """Troca (ou acrescenta) a linha NOME=valor no .env, sem mexer no resto do arquivo."""
    arquivo = arquivo or ARQUIVO_ENV
    exemplo = exemplo or ARQUIVO_ENV_EXEMPLO
    if not arquivo.exists():
        if exemplo.exists():
            shutil.copyfile(exemplo, arquivo)
        else:
            arquivo.write_text("", encoding="utf-8")
    linhas = arquivo.read_text(encoding="utf-8").splitlines()
    for posicao, linha in enumerate(linhas):
        if linha.strip().startswith(f"{nome}="):
            linhas[posicao] = f"{nome}={valor}"
            break
    else:
        linhas.append(f"{nome}={valor}")
    arquivo.write_text("\n".join(linhas) + "\n", encoding="utf-8")


def limpar_chave(texto: str) -> str:
    """Aceita a chave colada do jeito que vier: com espaços, aspas ou 'GEMINI_API_KEY=' na frente."""
    chave = re.sub(r"^\s*[A-Z_]+\s*=", "", texto.strip())  # tira "GEMINI_API_KEY=" do começo, se vier junto
    return "".join(chave.split()).strip('"').strip("'")


def testar_chave(chave: str, modelo: str) -> tuple[str, str]:
    """Pergunta ao Gemini se a chave vale para o modelo. Não gasta a cota de mensagens."""
    import requests  # instalado na etapa 1

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}"
    try:
        resposta = requests.get(url, headers={"x-goog-api-key": chave}, timeout=20)
    except requests.RequestException:
        return "sem_internet", "Não consegui testar a chave agora (a internet está funcionando?)."
    texto = resposta.text.lower()
    if resposta.status_code == 200:
        return "ok", "Chave testada: o Gemini respondeu."
    if "location is not supported" in texto:
        return "outro", "O Google diz que o Gemini não funciona na sua região ou rede."
    if resposta.status_code == 404:
        return "modelo", (f'A chave funciona, mas o modelo "{modelo}" não está disponível para ela. '
                          f"No arquivo .env, use GEMINI_MODELO={MODELO_PADRAO}.")
    if resposta.status_code in (400, 401, 403):
        return "chave", "O Google recusou essa chave."
    if resposta.status_code == 429:
        return "ok", "Chave aceita (o limite de uso está cheio agora: espere um minuto antes de testar)."
    return "outro", f"O Google respondeu com erro {resposta.status_code}. Vou seguir assim mesmo."


def pedir_chave(modelo: str) -> str:
    print()
    print(LINHA)
    avisar("FALTA A CHAVE DO GEMINI (só na primeira vez).",
           "",
           f"1. Abra {PAGINA_DA_CHAVE} e entre com sua conta Google.",
           '2. Clique em "Create API key" e copie a chave (um código grande de letras e números).',
           "3. Volte para esta janela, cole com Ctrl+V (ou botão direito do mouse) e aperte Enter.",
           "",
           "Ainda sem chave? Só aperte Enter: o Laço abre em modo simulado,",
           "que entende apenas as frases do roteiro da demo.")
    for _ in range(3):
        try:
            chave = limpar_chave(input("\n  Chave do Gemini: "))
        except EOFError:
            return ""
        if not chave:
            avisar("Tudo bem: vou abrir em modo simulado. Na próxima vez, peço a chave de novo.")
            return ""
        situacao, mensagem = testar_chave(chave, modelo)
        if situacao == "chave":
            avisar(mensagem, "Confira se copiou a chave inteira, sem espaços, e cole de novo.")
            continue
        gravar_no_env("GEMINI_API_KEY", chave)
        gravar_no_env("LACO_IA", "gemini")
        avisar(mensagem, "Chave guardada no arquivo .env, que fica só neste computador.")
        return chave
    avisar("A chave foi recusada 3 vezes. Vou abrir em modo simulado por enquanto.")
    return ""


def conferir_chave() -> None:
    """Na primeira vez pede a chave; nas outras, só confere se ela continua valendo."""
    valores = ler_env()
    ia = (valores.get("LACO_IA") or "gemini").lower()
    if ia != "gemini":
        return  # o grupo escolheu OpenAI ou o modo simulado no .env
    modelo = valores.get("GEMINI_MODELO") or MODELO_PADRAO
    chave = valores.get("GEMINI_API_KEY", "")
    if not chave:
        pedir_chave(modelo)
        return
    situacao, mensagem = testar_chave(chave, modelo)
    if situacao == "chave":
        avisar("A chave do Gemini guardada no .env foi recusada pelo Google.")
        if not pedir_chave(modelo):
            os.environ["LACO_IA"] = "simulado"  # só nesta vez: não adianta usar uma chave recusada
    elif situacao != "ok":
        avisar(mensagem)


def porta_livre(porta: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as teste:
        if os.name != "nt":  # igual ao servidor do Flask: ignora conexões antigas já encerradas
            teste.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            teste.bind(("127.0.0.1", porta))
        except OSError:
            return False
    return True


def laco_respondendo(porta: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/api/estado", timeout=2) as resposta:
            dados = json.loads(resposta.read().decode("utf-8"))
        return isinstance(dados, dict) and "pessoas" in dados
    except Exception:
        return False


def escolher_porta(preferida: int) -> tuple[int, bool]:
    """Devolve (porta, já_aberto). Se a porta preferida estiver ocupada por outro programa,
    tenta as seguintes. Se quem ocupa é o próprio Laço, já_aberto = True."""
    for porta in range(preferida, preferida + 20):
        if porta_livre(porta):
            return porta, False
        if laco_respondendo(porta):
            return porta, True
    raise FalhaInicio(f"As portas de {preferida} a {preferida + 19} estão ocupadas.",
                      "Feche outros programas ou reinicie o computador e tente de novo.")


def abrir_no_navegador(url: str) -> None:
    """No Windows, abre no Microsoft Edge se ele existir: as vozes "Natural" dele deixam o áudio bem mais humano (de
    graça). Se não achar, usa o navegador padrão."""
    if sys.platform.startswith("win"):
        for pasta in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            edge = Path(pasta or "") / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if pasta and edge.exists():
                try:
                    subprocess.Popen([str(edge), url])
                    return
                except OSError:
                    break
    webbrowser.open(url)


def abrir_navegador_quando_pronto(url: str, porta: int, espera_maxima: float = 30) -> None:
    limite = time.monotonic() + espera_maxima
    while time.monotonic() < limite:
        try:
            with socket.create_connection(("127.0.0.1", porta), timeout=1):
                break
        except OSError:
            time.sleep(0.3)
    abrir_no_navegador(url)


def ligar_laco(porta: int) -> None:
    os.environ["PORTA"] = str(porta)
    if str(PASTA) not in sys.path:
        sys.path.insert(0, str(PASTA))

    import logging

    logging.basicConfig(level=logging.WARNING, format="  %(levelname)s %(name)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.ERROR)  # sem uma linha por clique na tela

    import flask.cli

    flask.cli.show_server_banner = lambda *args, **kwargs: None  # tira o texto técnico do Flask

    import app as modulo_app
    from laco.config import carregar_config
    from laco.llm import ClienteSimulado, criar_cliente

    configuracao = carregar_config()
    cliente = criar_cliente(configuracao)
    aplicativo = modulo_app.criar_app(configuracao, segundo_plano=True)
    url = f"http://localhost:{porta}"

    print()
    print(LINHA)
    avisar("O LAÇO ESTÁ LIGADO.", "", f"Endereço: {url}", f"IA: {cliente.descricao}")
    if isinstance(cliente, ClienteSimulado):
        avisar("Modo simulado: sem chave, o Laço entende só as frases do roteiro da demo.")
    avisar("O navegador vai abrir sozinho. Se não abrir, digite o endereço acima no Chrome ou no Edge.",
           "",
           "Para DESLIGAR o Laço, feche esta janela.")
    print()
    print(LINHA)
    threading.Thread(target=abrir_navegador_quando_pronto, args=(url, porta), daemon=True).start()
    aplicativo.run(host="127.0.0.1", port=porta, debug=False, threaded=True)
    avisar("Laço desligado.")


def etapa2() -> int:
    conferir_chave()
    try:
        preferida = int(ler_env().get("PORTA") or PORTA_PADRAO)
    except ValueError:
        preferida = PORTA_PADRAO
    porta, ja_aberto = escolher_porta(preferida)
    if ja_aberto:
        avisar("O Laço já está aberto em outra janela. Abri o navegador nele.")
        abrir_no_navegador(f"http://localhost:{porta}")
        return 0
    ligar_laco(porta)
    return 0


def main(argumentos: list[str]) -> int:
    try:
        if "--etapa2" in argumentos:
            return etapa2()
        print()
        print(LINHA)
        avisar("LAÇO: assistente de cuidado (MVP da Global Solution)", "Abrindo... não feche esta janela.")
        return etapa1()
    except FalhaInicio as falha:
        avisar(f"NÃO DEU CERTO: {falha.problema}", falha.solucao)
        pausar_se_preciso()
        return 1
    except KeyboardInterrupt:
        avisar("Laço desligado.")
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
