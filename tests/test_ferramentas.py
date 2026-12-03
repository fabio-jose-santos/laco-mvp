"""As 5 exigências de uso de ferramentas (tool calling) do enunciado, uma por bloco de testes.

No Laço, a IA não chama a internet sozinha: ela marca do que a mensagem precisa (pediu_farmacias, pediu_clima...)
e o Python decide se consulta a ferramenta, com quais parâmetros, e como usa e explica o resultado.
"""
from __future__ import annotations

from datetime import timedelta

from laco.coordenador import VALIDADE_FARMACIAS_HORAS, Coordenador
from laco.llm import ClienteSimulado, _extrair_simulado

from conftest import ServicosFalsos, respostas_para
from test_casos_do_plano import mover_relogio


def novo(estado, config, servicos=None):
    servicos = servicos or ServicosFalsos()
    return Coordenador(estado, ClienteSimulado(), servicos, config), servicos


def texto(r, pessoa="ana"):
    return " ".join(respostas_para(r, pessoa))


# 1. Identifica quando a solicitação depende de informação externa ----------------------------------------------
def test_1_identifica_pedidos_que_precisam_de_dado_externo():
    def extrair(t):
        return _extrair_simulado(t, "Ana", [], False)
    assert extrair("Onde tem farmácia aberta agora?")["pediu_farmacias"]
    assert extrair("Vai fazer calor amanhã?")["pediu_clima"]
    precisa_de_nada = extrair("Ela tomou o remédio das 8h")
    assert not any(precisa_de_nada[k] for k in ("pediu_farmacias", "pediu_clima", "pediu_emergencia"))


# 2. Responde sem consultar a ferramenta quando os dados disponíveis bastam -----------------------------------------
def test_2_farmacias_guardadas_e_recentes_respondem_sem_chamar_os_mapas(estado, config):
    c, servicos = novo(estado, config)
    c.processar("ana", "Onde tem farmácia aberta agora?")               # 1ª vez: consulta os mapas
    chamadas = len([x for x in servicos.chamadas if x.startswith("overpass")])
    r = c.processar("ana", "Onde tem farmácia aberta agora?")           # 2ª vez: os dados bastam
    assert len([x for x in servicos.chamadas if x.startswith("overpass")]) == chamadas
    assert "Farmácias para agora" in texto(r)


def test_2_previsao_recente_nao_e_consultada_de_novo(estado, config):
    c, servicos = novo(estado, config)
    c.atualizar_clima([])
    antes = len(servicos.chamadas)
    c.processar("ana", "Vai fazer calor amanhã?")
    assert len(servicos.chamadas) == antes                               # previsão de menos de 3 h: reaproveita


def test_2_lista_velha_de_farmacias_e_buscada_de_novo(estado, config):
    c, servicos = novo(estado, config)
    c.processar("ana", "Onde tem farmácia aberta agora?")
    estado.farmacias_atualizadas_em -= timedelta(hours=VALIDADE_FARMACIAS_HORAS + 1)
    antes = len([x for x in servicos.chamadas if x.startswith("overpass")])
    c.processar("ana", "Onde tem farmácia aberta agora?")
    assert len([x for x in servicos.chamadas if x.startswith("overpass")]) == antes + 1


# 3. Pede os parâmetros necessários antes de executar ---------------------------------------------------------------
def test_3_cep_invalido_e_recusado_antes_de_chamar_a_api(estado, config):
    c, servicos = novo(estado, config)
    ok, resposta = c.atualizar_cep("123")
    assert not ok and "8 números" in resposta and "viacep" not in servicos.chamadas


def test_3_falta_o_numero_da_casa_e_o_laco_pergunta(estado, config):
    estado.familia.numero = ""
    c, _ = novo(estado, config)
    bolhas = " ".join(c.bolhas_ficha(estado.responsavel, pedido=True))
    assert "número da casa" in bolhas.lower() or "numero da casa" in bolhas.lower()


def test_3_consulta_sem_horario_pergunta_antes_de_agendar(estado, config):
    c, _ = novo(estado, config)
    r = c.processar("ana", "A mãe tem dentista na quinta")
    assert "horário" in texto(r).lower() or "que horas" in texto(r).lower()


# 4. Usa o resultado da consulta para apoiar o planejamento ----------------------------------------------------------
def test_4_calor_da_previsao_entra_no_lembrete_do_dia(estado, config):
    """O resultado do Open-Meteo vira orientação prática no planejamento: água e horários mais frescos."""
    servicos = ServicosFalsos()
    servicos.sensacao_max = 35.4                                           # previsão de amanhã (08/11)
    c, _ = novo(estado, config, servicos)
    mover_relogio(estado, 2026, 11, 7, 8, 0)
    lembrete = c.simular_lembrete("08:00")[0].texto
    assert "Amanhã vai fazer calor forte, com sensação de até 35 °C" in lembrete and "beba água" in lembrete


def test_4_farmacia_24h_vem_primeiro_quando_e_tarde(estado, config):
    c, _ = novo(estado, config)
    estado.relogio_ajuste_segundos += 11 * 3600                           # quase meia-noite
    r = c.processar("ana", "Onde tem farmácia aberta agora?")
    assert "24h" in texto(r).split("\n")[1] or "24 horas" in texto(r)


# 5. Comunica falhas e respeita os limites da fonte -------------------------------------------------------------------
def test_5_mapas_fora_do_ar_e_dito_com_clareza(estado, config):
    servicos = ServicosFalsos()
    servicos.fora_do_ar.add("overpass")
    estado.farmacias = []
    c, _ = novo(estado, config, servicos)
    r = c.processar("ana", "Onde tem farmácia aberta agora?")
    assert "Os mapas não responderam agora" in texto(r)


def test_5_mapas_fora_do_ar_com_lista_antiga_diz_de_quando_e(estado, config):
    c, servicos = novo(estado, config)
    c.processar("ana", "Onde tem farmácia aberta agora?")
    estado.farmacias_atualizadas_em -= timedelta(days=3)
    servicos.fora_do_ar.add("overpass")
    resposta = texto(c.processar("ana", "Onde tem farmácia aberta agora?"))
    assert "achei antes (lista de" in resposta and "conferido para agora" in resposta


def test_5_previsao_fora_do_ar_e_dita(estado, config):
    servicos = ServicosFalsos()
    servicos.fora_do_ar.add("open-meteo")
    c, _ = novo(estado, config, servicos)
    estado.clima = []
    assert "Não consegui consultar a previsão" in c.texto_clima([])
