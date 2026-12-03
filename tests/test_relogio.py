"""Relógio e sensores: queda, botão SOS, batimentos, oxigenação, bateria e a rota protegida por token."""
from datetime import datetime, timedelta

import pytest

import app as modulo_app
from laco import dispositivos
from laco.config import Config
from laco.llm import ClienteSimulado
from laco.modelos import TZ, Relogio
from laco.rotina import Rotina

from conftest import ServicosFalsos, respostas_para


def para(mensagens, pessoa):
    return [m.texto for m in mensagens if m.para == pessoa]


def avancar(estado, segundos):
    estado.relogio_ajuste_segundos += segundos


# ----------------------------------------------------------------------------------------------------------------
# queda
# ----------------------------------------------------------------------------------------------------------------
def test_queda_pergunta_a_idosa_antes_de_avisar_a_familia(coordenador, estado):
    msgs = dispositivos.receber(coordenador, {"tipo": "queda"})
    assert [m.para for m in msgs] == ["maria"]
    assert "possível queda" in msgs[0].texto and "estou bem" in msgs[0].texto and "1 minuto" in msgs[0].texto
    assert estado.queda_pendente is not None
    assert dispositivos.receber(coordenador, {"tipo": "queda"}) == []       # o relógio repetiu: não pergunta de novo


def test_estou_bem_fecha_a_queda_e_avisa_a_responsavel_com_calma(coordenador, estado):
    dispositivos.receber(coordenador, {"tipo": "queda"})
    resultado = coordenador.processar("maria", "Estou bem, foi só o relógio")
    assert estado.queda_pendente is None and estado.emergencia_aberta is None
    assert "Que bom" in respostas_para(resultado, "maria")[0]
    aviso = respostas_para(resultado, "ana")[0]
    assert "respondeu que está bem" in aviso and "🚨" not in aviso
    assert respostas_para(resultado, "julio") == []                  # o irmão não precisa ser incomodado


def test_sem_resposta_no_prazo_vira_emergencia_com_o_mapa(coordenador, estado):
    dispositivos.receber(coordenador, {"tipo": "queda", "lat": -23.5649, "lon": -46.6518})
    assert Rotina(coordenador).tick() == [] or estado.queda_pendente is not None   # ainda dentro do prazo
    avancar(estado, 61)
    msgs = Rotina(coordenador).tick()
    aviso = para(msgs, "ana")[0]
    assert "possível queda" in aviso and "não respondeu em 1 minuto" in aviso
    assert "https://www.google.com/maps?q=-23.564900,-46.651800" in aviso
    assert para(msgs, "rose") and para(msgs, "julio")                # cuidadora e rede também
    assert any("Ficha de emergência" in t for t in para(msgs, "ana"))
    assert estado.queda_pendente is None and estado.emergencia_aberta is not None


def test_cai_e_nao_consigo_levantar_avisa_na_hora(coordenador, estado):
    dispositivos.receber(coordenador, {"tipo": "queda"})
    resultado = coordenador.processar("maria", "caí, não consigo levantar")
    assert any("disse que precisa de ajuda" in t for t in respostas_para(resultado, "ana"))
    assert estado.emergencia_aberta is not None


def test_sos_do_relogio_e_o_botao_de_emergencia(coordenador, estado):
    msgs = dispositivos.receber(coordenador, {"tipo": "sos"})
    assert any("192" in t for t in para(msgs, "maria"))
    assert any("acionou a emergência" in t for t in para(msgs, "ana"))
    assert estado.emergencia_aberta is not None


# ----------------------------------------------------------------------------------------------------------------
# sinais
# ----------------------------------------------------------------------------------------------------------------
def test_uma_medicao_fora_do_limite_nao_avisa_duas_seguidas_avisam(coordenador, estado):
    assert dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 132, "spo2": 96}) == []
    avancar(estado, 300)
    msgs = dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 135, "spo2": 96})
    texto = para(msgs, "ana")[0]
    assert "135 batimentos por minuto em repouso" in texto and "duas medições seguidas" in texto
    assert "padrão do Laço" in texto and "192" in texto and "não faz diagnóstico" in texto
    assert para(msgs, "rose") and not para(msgs, "maria") and not para(msgs, "julio")
    avancar(estado, 300)                                             # o mesmo aviso não se repete por 2 horas
    assert dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 140}) == []


def test_batimento_alto_andando_nao_avisa_e_oxigenacao_baixa_avisa(coordenador, estado):
    dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 135, "em_repouso": False})
    assert dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 138, "em_repouso": False}) == []
    dispositivos.receber(coordenador, {"tipo": "sinais", "spo2": 87})
    msgs = dispositivos.receber(coordenador, {"tipo": "sinais", "spo2": 86})
    assert "oxigenação de 86%" in para(msgs, "ana")[0]


def test_medicoes_afastadas_no_tempo_nao_se_somam(coordenador, estado):
    dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 132})
    avancar(estado, 20 * 60)
    assert dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 132}) == []


def test_limites_do_medico_valem_e_aparecem_no_aviso(coordenador, estado):
    estado.limites.fc_max = 100
    estado.limites.definido_por = "médico"
    dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 108})
    msgs = dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 110})
    assert "combinado com o médico é 100" in para(msgs, "ana")[0]


def test_evento_errado_e_recusado(coordenador):
    for evento in ({"tipo": "sinais"}, {"tipo": "sinais", "fc": 400}, {"tipo": "sinais", "spo2": "abc"},
                   {"tipo": "telepatia"}):
        with pytest.raises(ValueError):
            dispositivos.receber(coordenador, evento)


def test_ficha_do_samu_leva_as_ultimas_medicoes(coordenador, estado):
    dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 118, "spo2": 95})
    from laco import emergencia
    assert "⌚ Relógio: 118 bpm e oxigenação 95% (13h30)" in emergencia.ficha_visual(estado)


# ----------------------------------------------------------------------------------------------------------------
# bateria e uso
# ----------------------------------------------------------------------------------------------------------------
def test_bateria_fraca_avisa_uma_vez_por_dia(coordenador, estado):
    dispositivos.receber(coordenador, {"tipo": "status", "bateria": 12, "no_pulso": True})
    msgs = Rotina(coordenador).tick()
    assert any("12% de bateria" in t for t in para(msgs, "ana"))
    avancar(estado, 600)
    assert not any("bateria" in t for t in para(Rotina(coordenador).tick(), "ana"))


def test_relogio_sem_sinal_por_3_horas(coordenador, estado):
    estado.relogio = Relogio(ultimo_contato=estado.agora() - timedelta(hours=4), bateria=60, no_pulso=True)
    msgs = Rotina(coordenador).tick()
    assert any("não manda sinal desde" in t for t in para(msgs, "ana"))


# ----------------------------------------------------------------------------------------------------------------
# servidor: rota do relógio (token) e simulador da tela
# ----------------------------------------------------------------------------------------------------------------
def criar_cliente(tmp_path, token=""):
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json",
                    relogio_token=token, senha_painel="segredo")
    app = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado())
    app.testing = True
    return app.test_client()


def test_rota_do_relogio_fechada_sem_token_e_protegida_com_token(tmp_path):
    cliente = criar_cliente(tmp_path)
    assert cliente.post("/api/dispositivos/evento", json={"tipo": "status"}).status_code == 404
    cliente = criar_cliente(tmp_path, token="abc123")
    assert cliente.post("/api/dispositivos/evento", json={"tipo": "status"}).status_code == 401
    errado = {"Authorization": "Bearer xyz"}
    assert cliente.post("/api/dispositivos/evento", json={"tipo": "status"}, headers=errado).status_code == 401
    certo = {"Authorization": "Bearer abc123"}
    resposta = cliente.post("/api/dispositivos/evento", json={"tipo": "queda"}, headers=certo)
    assert resposta.status_code == 200 and resposta.get_json() == {"ok": True, "mensagens": 1}
    assert cliente.post("/api/dispositivos/evento", json={"tipo": "x"}, headers=certo).status_code == 400
    assert cliente.post("/api/dispositivos/evento", data="nada", headers=certo).status_code == 400


def test_simulador_da_tela(tmp_path):
    cliente = criar_cliente(tmp_path)
    senha = {"Authorization": "Basic " + __import__("base64").b64encode(b"x:segredo").decode()}
    dados = cliente.post("/api/simular-relogio", json={"acao": "normal"}, headers=senha).get_json()
    assert dados["relogio"]["conectado"] and dados["relogio"]["fc"]["valor"] == 74
    dados = cliente.post("/api/simular-relogio", json={"acao": "queda"}, headers=senha).get_json()
    assert dados["relogio"]["queda"]["segundos"] > 0
    dados = cliente.post("/api/simular-relogio", json={"acao": "sem_resposta"}, headers=senha).get_json()
    assert dados["relogio"]["queda"] is None and dados["emergencia_aberta"]
    dados = cliente.post("/api/simular-relogio", json={"acao": "batimento_alto"}, headers=senha).get_json()
    assert any("batimentos por minuto" in m["texto"] for m in dados["mensagens"] if m["para"] == "ana")
    assert cliente.post("/api/simular-relogio", json={"acao": "voar"}, headers=senha).status_code == 400


def test_a_ia_recebe_o_que_o_relogio_mediu_sem_interpretar(coordenador, estado):
    from laco.respondedor import contexto_relogio
    assert contexto_relogio(estado, estado.agora()) == ""                # sem relógio, nada no contexto
    dispositivos.receber(coordenador, {"tipo": "sinais", "fc": 78, "spo2": 97, "bateria": 10})
    texto = contexto_relogio(estado, estado.agora())
    assert "batimentos 78 por minuto às 13h30" in texto and "oxigenação 97%" in texto and "bateria 10%" in texto
    assert "sem interpretar nem diagnosticar" in texto
