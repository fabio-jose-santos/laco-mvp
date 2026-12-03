"""O Laço lendo respostas REAIS das APIs (gravadas em 30/11/2026), e não respostas inventadas para o teste.

Se uma API mudar o formato, estes testes mostram exatamente qual leitura quebrou.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from laco import clima, feriados
from laco import llm as modulo_llm
from laco import recursos as modulo_recursos
from laco.llm import ClienteGemini, ErroIA
from laco.modelos import TZ
from laco.recursos import CepInvalido, ErroAPI, Recursos, farmacias_para_agora

REAIS = json.loads((Path(__file__).parent / "dados_reais_apis.json").read_text(encoding="utf-8"))


class Resposta:
    def __init__(self, gravada: dict):
        self.status_code = gravada["status"]
        self.text = gravada["texto"]
        self.content = self.text.encode()

    def json(self):
        return json.loads(self.text)


def servir(monkeypatch, modulo, nome: str, metodo: str = "get"):
    """Toda chamada de rede do módulo devolve a resposta real gravada com esse nome."""
    monkeypatch.setattr(modulo.requests, metodo, lambda *a, **k: Resposta(REAIS[nome]))


@pytest.fixture
def mapas():
    r = Recursos("teste-laco")
    r._esperar_nominatim = lambda: None
    return r


def test_viacep_real(monkeypatch, mapas):
    servir(monkeypatch, modulo_recursos, "viacep_ok")
    endereco = mapas.consultar_cep("01310-100")
    assert endereco["logradouro"] == "Avenida Paulista" and endereco["cidade"] == "São Paulo"
    assert endereco["numero_aprox"] == "1060"           # "de 612 a 1510 - lado par" vira um número do meio


def test_viacep_real_cep_que_nao_existe(monkeypatch, mapas):
    servir(monkeypatch, modulo_recursos, "viacep_inexistente")     # a API responde 200 com {"erro": "true"}
    with pytest.raises(CepInvalido):
        mapas.consultar_cep("00000-000")


def test_nominatim_real_acha_a_casa(monkeypatch, mapas):
    servir(monkeypatch, modulo_recursos, "nominatim_geocode")
    lat, lon, fonte = mapas.geocodificar({"logradouro": "Avenida Paulista", "numero": "1000", "cidade": "São Paulo",
                                          "uf": "SP", "cep": "01310-100"})
    assert (round(lat, 3), round(lon, 3)) == (-23.565, -46.652) and "Nominatim" in fonte


def test_endereco_reverso_real(monkeypatch, mapas):
    servir(monkeypatch, modulo_recursos, "reverso")
    assert mapas.endereco_reverso(-23.5649, -46.6519).startswith("Avenida Paulista, 1000")


def test_overpass_real_farmacias_e_horarios(monkeypatch, mapas):
    servir(monkeypatch, modulo_recursos, "overpass_farmacias", "post")
    monkeypatch.setattr(modulo_recursos.requests, "get",
                        lambda *a, **k: (_ for _ in ()).throw(modulo_recursos.requests.ConnectionError("sem rede")))
    busca = mapas.buscar(-23.5648865, -46.651918, "farmacia")
    nomes = [l.nome for l in busca.locais]
    assert nomes[0] == "Drogasil" and "Drogaria São Paulo" in nomes          # mais perto primeiro (62 m)
    # domingo, 22h30: a Drogasil (Mo-Sa 07-23; Su 08-22) está fechada; a 24h vem primeiro
    agora, *_ = farmacias_para_agora(busca.locais, datetime(2026, 12, 6, 22, 30, tzinfo=TZ))
    assert agora[0].local.nome == "Drogaria São Paulo" and agora[0].situacao == "24h"
    raia = next(f for f in agora if f.local.nome == "Droga Raia")
    assert raia.texto == "aberta, mas fecha às 23h (em 30 min)"
    assert not any(f.local.nome == "Drogasil" and f.situacao == "aberta" for f in agora)


def test_open_meteo_real_previsao_e_ar(monkeypatch):
    servir(monkeypatch, clima, "previsao")
    dias = clima.buscar_previsao(-23.5649, -46.6519, "teste")
    assert [d.data.isoformat() for d in dias] == ["2026-11-30", "2026-12-01", "2026-12-02"]
    assert dias[0].sensacao_max == 32.2 and dias[2].uv_max == 9.0
    servir(monkeypatch, clima, "ar")
    assert clima.buscar_qualidade_ar(-23.5649, -46.6519, "teste").indice == 52


def test_open_meteo_real_recusa_coordenada_impossivel(monkeypatch):
    servir(monkeypatch, clima, "openmeteo_erro")
    with pytest.raises(ErroAPI):
        clima.buscar_previsao(999, 999, "teste")


def test_feriados_reais(monkeypatch):
    servir(monkeypatch, feriados, "feriados_2026")
    lista = feriados.buscar(2026, "teste")
    assert any(f.nome == "Natal" and f.data.isoformat() == "2026-12-25" for f in lista)
    servir(monkeypatch, feriados, "feriados_1800")
    with pytest.raises(ErroAPI):
        feriados.buscar(1800, "teste")


@pytest.mark.parametrize("nome", ["gemini_chave_invalida", "gemini_sem_chave"])
def test_gemini_real_chave_errada_vira_mensagem_clara(monkeypatch, nome):
    servir(monkeypatch, modulo_llm, nome, "post")
    with pytest.raises(ErroIA, match="a chave da API foi recusada"):
        ClienteGemini("chave-de-teste", "gemini-3.5-flash-lite").gerar_json("sistema", "oi")
