"""Testes do atalho que abre o Laço (iniciar.py), sem internet e sem mexer no .env de verdade."""
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

import iniciar


class RespostaFalsa:
    def __init__(self, status, texto=""):
        self.status_code = status
        self.text = texto


@pytest.fixture
def pasta_falsa(tmp_path, monkeypatch):
    """Faz o iniciar.py usar um .env e um .env.example temporários."""
    exemplo = tmp_path / ".env.example"
    exemplo.write_text("# Configurações\nLACO_IA=gemini\nGEMINI_API_KEY=\nGEMINI_MODELO=gemini-3.5-flash-lite\nPORTA=8000\n",
                       encoding="utf-8")
    monkeypatch.setattr(iniciar, "ARQUIVO_ENV", tmp_path / ".env")
    monkeypatch.setattr(iniciar, "ARQUIVO_ENV_EXEMPLO", exemplo)
    return tmp_path


def test_limpar_chave_aceita_do_jeito_que_vier():
    assert iniciar.limpar_chave("  AIzaSyABC123  ") == "AIzaSyABC123"
    assert iniciar.limpar_chave('"AIzaSyABC123"') == "AIzaSyABC123"
    assert iniciar.limpar_chave("GEMINI_API_KEY=AIzaSyABC123") == "AIzaSyABC123"
    assert iniciar.limpar_chave("AIzaSy ABC\n123") == "AIzaSyABC123"
    assert iniciar.limpar_chave("   ") == ""
    assert iniciar.limpar_chave("AQ.Ab8RN6Kx=") == "AQ.Ab8RN6Kx="   # chaves novas podem ter outros caracteres


def test_gravar_no_env_parte_do_exemplo_e_troca_so_a_linha_certa(pasta_falsa):
    iniciar.gravar_no_env("GEMINI_API_KEY", "AIzaTESTE")
    texto = (pasta_falsa / ".env").read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=AIzaTESTE" in texto
    assert "# Configurações" in texto and "PORTA=8000" in texto  # o resto ficou igual
    iniciar.gravar_no_env("GEMINI_API_KEY", "AIzaOUTRA")
    iniciar.gravar_no_env("NOVA", "1")
    valores = iniciar.ler_env()
    assert valores["GEMINI_API_KEY"] == "AIzaOUTRA"
    assert valores["NOVA"] == "1"
    assert (pasta_falsa / ".env").read_text(encoding="utf-8").count("GEMINI_API_KEY=") == 1


@pytest.mark.parametrize("status, texto, esperado", [
    (200, "{}", "ok"),
    (400, "API key not valid. Please pass a valid API key.", "chave"),
    (403, "PERMISSION_DENIED", "chave"),
    (404, "models/xyz is not found", "modelo"),
    (429, "RESOURCE_EXHAUSTED", "ok"),
    (400, "User location is not supported for the API use.", "outro"),
    (500, "erro", "outro"),
])
def test_testar_chave_entende_as_respostas_do_google(monkeypatch, status, texto, esperado):
    chamadas = []

    def get(url, headers=None, timeout=None):
        chamadas.append((url, headers))
        return RespostaFalsa(status, texto)

    monkeypatch.setattr(requests, "get", get)
    situacao, mensagem = iniciar.testar_chave("AIzaTESTE", "gemini-3.5-flash-lite")
    assert situacao == esperado and mensagem
    url, cabecalho = chamadas[0]
    assert url.endswith("/v1beta/models/gemini-3.5-flash-lite")
    assert cabecalho == {"x-goog-api-key": "AIzaTESTE"}


def test_testar_chave_sem_internet(monkeypatch):
    def get(*args, **kwargs):
        raise requests.ConnectionError("sem rede")

    monkeypatch.setattr(requests, "get", get)
    assert iniciar.testar_chave("AIzaTESTE", "gemini-3.5-flash-lite")[0] == "sem_internet"


def test_primeira_vez_pede_a_chave_testa_e_guarda(pasta_falsa, monkeypatch):
    respostas = iter(["chave errada", "  AIzaCERTA  "])
    monkeypatch.setattr("builtins.input", lambda *a: next(respostas))
    monkeypatch.setattr(iniciar, "testar_chave",
                        lambda chave, modelo: ("ok", "") if chave == "AIzaCERTA" else ("chave", "recusada"))
    iniciar.conferir_chave()
    assert iniciar.ler_env()["GEMINI_API_KEY"] == "AIzaCERTA"


def test_sem_chave_abre_em_modo_simulado_sem_criar_env(pasta_falsa, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *a: "")
    iniciar.conferir_chave()
    assert not (pasta_falsa / ".env").exists()


def test_chave_guardada_e_recusada_pede_outra(pasta_falsa, monkeypatch):
    iniciar.gravar_no_env("GEMINI_API_KEY", "AIzaVELHA")
    monkeypatch.setattr("builtins.input", lambda *a: "AIzaNOVA")
    monkeypatch.setattr(iniciar, "testar_chave",
                        lambda chave, modelo: ("ok", "") if chave == "AIzaNOVA" else ("chave", "recusada"))
    iniciar.conferir_chave()
    assert iniciar.ler_env()["GEMINI_API_KEY"] == "AIzaNOVA"


def _porta_livre_qualquer():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_porta_ocupada_por_outro_programa_usa_a_seguinte():
    ocupante = socket.socket()
    ocupante.bind(("127.0.0.1", 0))
    ocupante.listen()
    porta = ocupante.getsockname()[1]
    try:
        escolhida, ja_aberto = iniciar.escolher_porta(porta)
        assert escolhida > porta and not ja_aberto
    finally:
        ocupante.close()


def test_reconhece_o_laco_ja_aberto():
    class Laco(BaseHTTPRequestHandler):
        def do_GET(self):
            corpo = json.dumps({"pessoas": [], "ia": "simulado"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(corpo)

        def log_message(self, *args):
            pass

    servidor = HTTPServer(("127.0.0.1", 0), Laco)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    try:
        porta = servidor.server_address[1]
        assert iniciar.escolher_porta(porta) == (porta, True)
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_porta_livre():
    assert iniciar.porta_livre(_porta_livre_qualquer())


def test_caminho_do_python_do_laco(tmp_path):
    caminho = iniciar.python_do_venv(tmp_path / ".venv")
    assert caminho.name in ("python", "python.exe")
    assert ".venv" in caminho.parts
