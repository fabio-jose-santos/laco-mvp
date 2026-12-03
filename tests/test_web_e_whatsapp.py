"""A tela web (API do Flask) e a porta do WhatsApp, sem internet."""

import pytest

import app as modulo_app
from laco.config import Config
from laco.llm import ClienteSimulado
from laco.whatsapp import extrair_mensagens, mesmo_numero

from conftest import ServicosFalsos


@pytest.fixture
def cliente(tmp_path):
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json")
    app = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado())
    app.testing = True
    return app.test_client()


def test_pagina_e_estado(cliente):
    assert cliente.get("/").status_code == 200
    dados = cliente.get("/api/estado").get_json()
    assert dados["simulado"] is True
    assert [p["nome"] for p in dados["pessoas"]] == ["Ana", "Júlio", "Rose", "Dona Maria"]
    assert dados["familia"]["cep"] == "01310-100"


def test_mensagem_de_texto_e_de_audio(cliente):
    dados = cliente.post("/api/mensagem", data={"remetente": "ana", "texto": "Tem dentista semana que vem."}).get_json()
    assert dados["plano"][0]["rotulo"] == "Consulta com dentista"
    assert dados["plano"][0]["status"] == "a_confirmar"

    import io
    dados = cliente.post("/api/mensagem", data={"remetente": "ana", "audio": (io.BytesIO(b"RIFF....WAVE"), "audio.wav")},
                         content_type="multipart/form-data").get_json()
    ultima_da_ana = [m for m in dados["mensagens"] if m["de"] == "ana"][-1]
    assert ultima_da_ana["audio"] is True and "cardiologista" in ultima_da_ana["texto"]


def test_pessoa_desconhecida(cliente):
    assert cliente.post("/api/mensagem", data={"remetente": "fulano", "texto": "oi"}).status_code == 400


def test_controles_da_demo(cliente):
    dados = cliente.post("/api/relogio", json={"quando": "2026-11-09T08:00"}).get_json()
    assert dados["relogio_ajustado"] is True and dados["agora"] == "2026-11-09T08:00"
    dados = cliente.post("/api/lembrete", json={"horario": "08:00"}).get_json()
    assert dados["mensagens"][-1]["tipo"] == "lembrete"
    assert any(p["para"] == "Dona Maria" and p["tipo"] == "confirmar_remedio" for p in dados["pendencias"])
    dados = cliente.post("/api/sem-resposta").get_json()
    assert dados["mensagens"][-1]["para"] == "ana"
    dados = cliente.post("/api/resumo").get_json()
    assert dados["mensagens"][-1]["tipo"] == "resumo"
    assert cliente.post("/api/cep", json={"cep": "00000-000"}).status_code == 400
    dados = cliente.post("/api/clima").get_json()
    assert dados["clima"]
    dados = cliente.post("/api/reiniciar").get_json()
    assert dados["mensagens"] == [] and dados["relogio_ajustado"] is False


# ---------------------------------------------------------------------------
# WhatsApp
# ---------------------------------------------------------------------------
def test_numeros_com_e_sem_o_nove():
    assert mesmo_numero("5511987654321", "551187654321")
    assert mesmo_numero("+55 (11) 98765-4321", "5511987654321")
    assert not mesmo_numero("5511987654321", "5521987654321")


def test_extrair_mensagens_de_texto_e_audio():
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"id": "w1", "from": "551187654321", "type": "text", "text": {"body": "Levo sim."}},
        {"id": "w2", "from": "551187654321", "type": "audio", "audio": {"id": "midia1", "mime_type": "audio/ogg; codecs=opus"}},
    ]}}]}]}
    msgs = extrair_mensagens(payload)
    assert msgs[0]["texto"] == "Levo sim."
    assert msgs[1]["media_id"] == "midia1" and msgs[1]["mime"] == "audio/ogg"


SEGREDO = "segredo-do-app"


def postar_assinado(cliente, payload, segredo=SEGREDO):
    """Manda o aviso como a Meta manda: com a assinatura HMAC-SHA256 do corpo."""
    import hashlib
    import hmac
    import json
    corpo = json.dumps(payload).encode()
    assinatura = "sha256=" + hmac.new(segredo.encode(), corpo, hashlib.sha256).hexdigest()
    return cliente.post("/webhook", data=corpo, content_type="application/json",
                        headers={"X-Hub-Signature-256": assinatura})


class ThreadImediata:
    """Nos testes, roda na hora o que o servidor faria em segundo plano."""

    def __init__(self, target=None, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@pytest.fixture
def cliente_whatsapp(tmp_path, monkeypatch):
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json",
                    whatsapp_token="TOKEN", whatsapp_phone_number_id="123", whatsapp_verify_token="segredo",
                    whatsapp_app_secret=SEGREDO)
    enviados = []
    monkeypatch.setattr(modulo_app.threading, "Thread", ThreadImediata)
    monkeypatch.setattr(modulo_app.WhatsApp, "enviar_texto", lambda self, numero, texto: enviados.append((numero, texto)) or True)
    app = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado())
    app.testing = True
    return app.test_client(), enviados


def test_webhook_verificacao(cliente_whatsapp):
    cliente, _ = cliente_whatsapp
    ok = cliente.get("/webhook?hub.mode=subscribe&hub.verify_token=segredo&hub.challenge=42")
    assert ok.status_code == 200 and ok.get_data(as_text=True) == "42"
    assert cliente.get("/webhook?hub.mode=subscribe&hub.verify_token=errado&hub.challenge=42").status_code == 403


def test_webhook_numero_desconhecido_recebe_aviso(cliente_whatsapp):
    cliente, enviados = cliente_whatsapp
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"id": "w9", "from": "5511900000000", "type": "text", "text": {"body": "oi"}}]}}]}]}
    assert cliente.post("/webhook", json=payload).status_code == 403            # sem assinatura: recusado
    assert postar_assinado(cliente, payload, "chave-errada").status_code == 403  # assinatura falsa: recusado
    assert enviados == []
    assert postar_assinado(cliente, payload).status_code == 200
    assert enviados == [("5511900000000", "Este número não está cadastrado em nenhuma família do Laço.")]


def test_webhook_mensagem_da_ana_vira_resposta_no_whatsapp(tmp_path, monkeypatch):
    import json
    familia = json.loads((modulo_app.armazenamento.estado_inicial(Config()).familia.model_dump_json()))
    for pessoa, numero in zip(familia["pessoas"], ["5511911110001", "5511911110002", "5511911110003", "5511911110004"]):
        pessoa["whatsapp"] = numero
    arquivo_familia = tmp_path / "familia.json"
    arquivo_familia.write_text(json.dumps(familia), encoding="utf-8")
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json",
                    arquivo_familia=arquivo_familia, whatsapp_token="T", whatsapp_phone_number_id="1",
                    whatsapp_verify_token="s", whatsapp_app_secret=SEGREDO)
    enviados = []
    monkeypatch.setattr(modulo_app.threading, "Thread", ThreadImediata)
    monkeypatch.setattr(modulo_app.WhatsApp, "enviar_texto", lambda self, numero, texto: enviados.append((numero, texto)) or True)
    app = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado())
    cliente = app.test_client()
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"id": "a1", "from": "551111110001", "type": "text", "text": {"body": "Ela está com dor no peito"}}]}}]}]}
    assert postar_assinado(cliente, payload).status_code == 200
    numeros = [n for n, _ in enviados]
    assert "5511911110001" in numeros      # resposta para a Ana (número sem o 9 foi reconhecido)
    assert "5511911110002" in numeros      # aviso para o Júlio
    assert any(t.startswith("*URGENTE*") for _, t in enviados)
    # a mesma mensagem repetida pela Meta não é processada duas vezes
    postar_assinado(cliente, payload)
    assert len(enviados) == len(numeros)


def test_localizacao_no_whatsapp_mostra_o_pronto_socorro_mais_perto(cliente_whatsapp):
    cliente, enviados = cliente_whatsapp
    msgs = extrair_mensagens({"entry": [{"changes": [{"value": {"messages": [
        {"id": "l1", "from": "5511900000000", "type": "location", "location": {"latitude": -23.56, "longitude": -46.65}}]}}]}]})
    assert msgs[0]["lat"] == -23.56 and msgs[0]["lon"] == -46.65


# ---------------------------------------------------------------------------
# segurança da tela
# ---------------------------------------------------------------------------
def test_cabecalhos_de_seguranca_e_pedido_de_outro_site(tmp_path):
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json")
    cliente = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado()).test_client()
    r = cliente.get("/api/estado")
    assert "script-src 'self'" in r.headers["Content-Security-Policy"] and r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"
    ruim = cliente.post("/api/mensagem", data={"remetente": "ana", "texto": "oi"},
                        headers={"Origin": "https://site-malicioso.com"})
    assert ruim.status_code == 403
    bom = cliente.post("/api/mensagem", data={"remetente": "ana", "texto": "oi"}, headers={"Origin": "http://localhost"})
    assert bom.status_code == 200


def test_senha_e_limite_de_mensagens(tmp_path):
    import base64
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json",
                    senha_painel="cuidado123", limite_mensagens_minuto=2)
    cliente = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado()).test_client()
    assert cliente.get("/").status_code == 401
    entrada = {"Authorization": "Basic " + base64.b64encode(b"familia:cuidado123").decode()}
    assert cliente.get("/api/estado", headers=entrada).status_code == 200
    for _ in range(2):
        assert cliente.post("/api/mensagem", data={"remetente": "ana", "texto": "oi"}, headers=entrada).status_code == 200
    assert cliente.post("/api/mensagem", data={"remetente": "ana", "texto": "oi"}, headers=entrada).status_code == 429
