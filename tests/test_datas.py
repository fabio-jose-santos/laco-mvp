"""O Python calcula as datas e horas que a IA só copiou do jeito que a pessoa falou."""
from datetime import date, time

import pytest

from laco.datas import data_iso_valida, hora_valida, resolver_data, resolver_hora

HOJE = date(2026, 11, 7)  # sábado


@pytest.mark.parametrize("texto, esperado", [
    ("quinta, dia 26", date(2026, 11, 26)),
    ("quinta-feira, dia 26", date(2026, 11, 26)),
    ("amanhã", date(2026, 11, 8)),
    ("depois de amanhã", date(2026, 11, 9)),
    ("hoje", HOJE),
    ("26/11", date(2026, 11, 26)),
    ("26/11/2026", date(2026, 11, 26)),
    ("10/02", date(2027, 2, 10)),          # já passou há muito tempo: é o ano que vem
    ("dia 5", date(2026, 12, 5)),          # dia 5 dito no dia 7: mês que vem
    ("dia 26 de novembro", date(2026, 11, 26)),
    ("26 de novembro", date(2026, 11, 26)),
    ("sexta", date(2026, 11, 13)),
    ("sábado", date(2026, 11, 14)),        # "sábado" dito num sábado: o próximo
])
def test_datas_reconhecidas(texto, esperado):
    assert resolver_data(texto, HOJE).data == esperado


@pytest.mark.parametrize("texto, trecho", [
    ("quinta, dia 27", "sexta-feira"),     # 27/11 é sexta: o Python percebe a confusão
    ("05/11", "já passou"),
    ("31/02", "não existe"),
    ("semana que vem", "semana que vem"),
])
def test_datas_com_problema_viram_pergunta(texto, trecho):
    resultado = resolver_data(texto, HOJE)
    assert resultado.data is None
    assert trecho in resultado.problema


def test_sem_data():
    assert resolver_data("", HOJE).data is None
    assert resolver_data("qualquer dia", HOJE).data is None


@pytest.mark.parametrize("texto, esperado", [
    ("às duas da tarde", time(14, 0)),
    ("14h", time(14, 0)),
    ("14h30", time(14, 30)),
    ("14:30", time(14, 30)),
    ("meio-dia", time(12, 0)),
    ("às 8", time(8, 0)),
    ("às 9h da manhã", time(9, 0)),
    ("às onze e meia da manhã", time(11, 30)),
    ("oito da noite", time(20, 0)),
    ("à uma da tarde", time(13, 0)),
])
def test_horas(texto, esperado):
    assert resolver_hora(texto).hora == esperado


def test_hora_sem_periodo_vira_tarde_com_aviso():
    resultado = resolver_hora("às duas")
    assert resultado.hora == time(14, 0)
    assert "tarde" in resultado.suposicao


def test_uma_consulta_nao_vira_hora():
    assert resolver_hora("vai a uma consulta").hora is None


def test_palpites_da_ia_sao_conferidos():
    assert data_iso_valida("2026-11-26", HOJE) == date(2026, 11, 26)
    assert data_iso_valida("2026-11-01", HOJE) is None      # passado
    assert data_iso_valida("26/11/2026", HOJE) is None      # formato errado
    assert data_iso_valida("2026-02-30", HOJE) is None      # não existe
    assert hora_valida("14:00") == time(14, 0)
    assert hora_valida("25:00") is None
