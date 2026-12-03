"""ViaCEP, Nominatim, Overpass e Open-Meteo, com respostas falsas (sem internet)."""
import pytest

from laco import clima as modulo_clima
from laco import recursos as modulo_recursos
from laco.clima import avaliar, buscar_previsao
from laco.config import Config
from laco.modelos import DiaClima
from laco.recursos import CepInvalido, ErroAPI, Recursos, distancia_m

from datetime import date, datetime


class Resposta:
    def __init__(self, status, dados):
        self.status_code = status
        self._dados = dados
        self.text = str(dados)

    def json(self):
        return self._dados


def test_distancia_calculada_pelo_python():
    # Avenida Paulista (MASP) até a Praça da Sé: cerca de 3 km em linha reta
    assert 2500 < distancia_m(-23.5614, -46.6559, -23.5503, -46.6339) < 3000


def test_viacep_ok_e_cep_inexistente(monkeypatch):
    respostas = {
        "01310100": Resposta(200, {"cep": "01310-100", "logradouro": "Avenida Paulista", "bairro": "Bela Vista",
                                   "localidade": "São Paulo", "uf": "SP"}),
        "00000000": Resposta(200, {"erro": "true"}),
    }
    monkeypatch.setattr(modulo_recursos.requests, "get",
                        lambda url, **k: respostas[url.split("/ws/")[1].split("/")[0]])
    r = Recursos("teste")
    assert r.consultar_cep("01310-100")["cidade"] == "São Paulo"
    with pytest.raises(CepInvalido):
        r.consultar_cep("00000-000")
    with pytest.raises(CepInvalido):
        r.consultar_cep("123")


def test_viacep_fora_do_ar(monkeypatch):
    def quebra(*a, **k):
        raise modulo_recursos.requests.ConnectionError("sem rede")
    monkeypatch.setattr(modulo_recursos.requests, "get", quebra)
    with pytest.raises(ErroAPI):
        Recursos("teste").consultar_cep("01310-100")


@pytest.fixture(autouse=True)
def sem_espera(monkeypatch):
    monkeypatch.setattr(modulo_recursos.time, "sleep", lambda s: None)


def test_overpass_ordena_por_distancia_e_classifica(monkeypatch):
    elementos = [
        {"type": "node", "lat": -23.5650, "lon": -46.6559, "tags": {"amenity": "pharmacy", "name": "Longe"}},
        {"type": "node", "lat": -23.5620, "lon": -46.6559, "tags": {"amenity": "pharmacy", "name": "Perto",
                                                                   "addr:street": "Rua A", "addr:housenumber": "10",
                                                                   "phone": "(11) 3333-4444"}},
        {"type": "way", "center": {"lat": -23.5630, "lon": -46.6559}, "tags": {"amenity": "pharmacy"}},
    ]
    consultas = []

    def post(url, data=None, headers=None, timeout=None):
        consultas.append((url, data["data"]))
        return Resposta(200, {"elements": elementos})

    monkeypatch.setattr(modulo_recursos.requests, "post", post)
    busca = Recursos("teste").buscar(-23.5614, -46.6559, "farmacia")
    assert [l.nome for l in busca.locais] == ["Perto", "Farmácia sem nome no mapa", "Longe"]
    assert busca.locais[0].endereco == "Rua A, 10" and busca.locais[0].telefone == "(11) 3333-4444"
    # só 3 farmácias em 1 km: o Laço amplia o raio até 5 km para ter mais opções (a lista da hora sai delas)
    assert busca.raio == 5000 and busca.fonte == "OpenStreetMap (Overpass)"
    assert 'nwr["amenity"="pharmacy"](around:1000' in consultas[0][1]
    assert consultas[0][0] == modulo_recursos.URLS_OVERPASS[0]  # o principal (sobrecarregado) fica por último


def test_overpass_amplia_o_raio_e_depois_tenta_outras_fontes(monkeypatch):
    raios = []
    pedidos_get = []

    def post(url, data=None, headers=None, timeout=None):
        raios.append(data["data"])
        return Resposta(200, {"elements": []})

    def get(url, params=None, headers=None, timeout=None):
        pedidos_get.append(url)
        return Resposta(200, {"features": []} if "photon" in url else [])

    monkeypatch.setattr(modulo_recursos.requests, "post", post)
    monkeypatch.setattr(modulo_recursos.requests, "get", get)
    busca = Recursos("teste").buscar(-23.56, -46.65, "farmacia", 1000, 2000)
    assert busca.locais == [] and busca.raio == 5000
    assert any("around:2000" in r for r in raios) and any("around:5000" in r for r in raios)
    assert any("photon" in u for u in pedidos_get) and any("nominatim" in u for u in pedidos_get)


def test_overpass_chama_o_proximo_quando_um_falha_e_nao_espera_o_lento(monkeypatch):
    """O primeiro servidor falha: o segundo entra na hora. O terceiro (lento) nem é chamado."""
    import time as relogio

    def post(url, data=None, headers=None, timeout=None):
        if url == modulo_recursos.URLS_OVERPASS[0]:
            return Resposta(504, "Gateway Timeout")
        if url == modulo_recursos.URLS_OVERPASS[2]:
            relogio.sleep(1.5)                       # o lento
            return Resposta(200, {"elements": []})
        relogio.sleep(0.05)
        return Resposta(200, {"elements": [
            {"type": "node", "lat": -23.5620 + i / 1000, "lon": -46.6559,
             "tags": {"amenity": "pharmacy", "name": f"F{i}", "opening_hours": "24/7"}}
            for i in range(10)]})

    monkeypatch.setattr(modulo_recursos.requests, "post", post)
    monkeypatch.setattr(modulo_recursos.requests, "get",
                        lambda *a, **k: (_ for _ in ()).throw(modulo_recursos.requests.ConnectionError("sem rede")))
    recursos = Recursos("teste")
    inicio = relogio.monotonic()
    busca = recursos.buscar(-23.5614, -46.6559, "farmacia")
    assert relogio.monotonic() - inicio < 1.0           # não esperou o servidor lento
    assert len(busca.locais) == 10
    assert any("erro 504" in t for t in busca.tentativas)


def test_overpass_lento_faz_chamar_o_proximo_sem_cancelar(monkeypatch):
    """Se o primeiro demora mais que a espera, o segundo entra; vale quem responder primeiro."""
    import threading
    chamados = []

    def post(url, data=None, headers=None, timeout=None):
        chamados.append(url)
        if url == modulo_recursos.URLS_OVERPASS[0]:
            threading.Event().wait(0.6)              # lento, mas responde (time.sleep está desligado nestes testes)
        return Resposta(200, {"elements": [
            {"type": "node", "lat": -23.5620 + i / 1000, "lon": -46.6559,
             "tags": {"amenity": "pharmacy", "name": f"F{i}", "opening_hours": "24/7"}} for i in range(10)]})

    monkeypatch.setattr(modulo_recursos, "ESPERA_PROXIMO_OVERPASS", 0.2)
    monkeypatch.setattr(modulo_recursos.requests, "post", post)
    busca = Recursos("teste").buscar(-23.5614, -46.6559, "farmacia")
    assert len(busca.locais) == 10
    assert chamados[:2] == modulo_recursos.URLS_OVERPASS[:2]      # o segundo entrou porque o primeiro demorou
    assert modulo_recursos.URLS_OVERPASS[2] not in chamados          # o terceiro não precisou


def test_overpass_rapido_nao_chama_os_outros(monkeypatch):
    """Respeitar a fonte: quando o primeiro servidor responde rápido, os outros não recebem pedido nenhum."""
    chamados = []

    def post(url, data=None, headers=None, timeout=None):
        chamados.append(url)
        return Resposta(200, {"elements": [
            {"type": "node", "lat": -23.5620 + i / 1000, "lon": -46.6559,
             "tags": {"amenity": "pharmacy", "name": f"F{i}", "opening_hours": "24/7"}} for i in range(10)]})

    monkeypatch.setattr(modulo_recursos.requests, "post", post)
    Recursos("teste").buscar(-23.5614, -46.6559, "farmacia")
    assert chamados == [modulo_recursos.URLS_OVERPASS[0]]


def test_overpass_fora_do_ar_usa_o_photon(monkeypatch):
    def post(*a, **k):
        raise modulo_recursos.requests.ConnectionError("sem rede")

    def get(url, params=None, headers=None, timeout=None):
        assert "photon" in url
        return Resposta(200, {"features": [
            {"geometry": {"coordinates": [-46.6559, -23.5620 + i / 1000]},
             "properties": {"name": nome, "osm_key": "amenity", "osm_value": "pharmacy", "street": "Rua B",
                            "housenumber": str(i)}}
            for i, nome in enumerate(["Drogasil", "Droga Raia", "Farmácia Popular"])]})

    monkeypatch.setattr(modulo_recursos.requests, "post", post)
    monkeypatch.setattr(modulo_recursos.requests, "get", get)
    busca = Recursos("teste").buscar(-23.5614, -46.6559, "farmacia")
    assert busca.fonte == "OpenStreetMap (Photon)"
    assert [l.nome for l in busca.locais] == ["Droga Raia", "Drogasil", "Farmácia Popular"]  # por distância, sem repetir
    assert len([t for t in busca.tentativas if "Overpass" in t]) == len(modulo_recursos.URLS_OVERPASS)


def test_todas_as_fontes_fora_do_ar(monkeypatch):
    def quebra(*a, **k):
        raise modulo_recursos.requests.ConnectionError("sem rede")

    monkeypatch.setattr(modulo_recursos.requests, "post", quebra)
    monkeypatch.setattr(modulo_recursos.requests, "get", quebra)
    with pytest.raises(ErroAPI):
        Recursos("teste").buscar(-23.56, -46.65, "farmacia")


def test_servicos_de_saude_ubs_primeiro(monkeypatch):
    elementos = [
        {"type": "node", "lat": -23.5615, "lon": -46.6559, "tags": {"amenity": "clinic", "name": "Clínica X"}},
        {"type": "node", "lat": -23.5700, "lon": -46.6559, "tags": {"amenity": "clinic", "name": "UBS Bela Vista"}},
        {"type": "node", "lat": -23.5650, "lon": -46.6559, "tags": {"amenity": "hospital", "name": "Hospital Y"}},
    ]
    monkeypatch.setattr(modulo_recursos.requests, "post", lambda *a, **k: Resposta(200, {"elements": elementos}))
    busca = Recursos("teste").buscar(-23.5614, -46.6559, "saude")
    assert [l.categoria for l in busca.locais] == ["UBS", "Hospital", "Clínica"]


def test_emergencia_24h_primeiro_e_uma_opcao_de_cardiologia(monkeypatch):
    elementos = [
        {"type": "node", "lat": -23.5620, "lon": -46.6559, "tags": {"amenity": "hospital", "name": "Hospital Perto"}},
        {"type": "node", "lat": -23.5700, "lon": -46.6559, "tags": {"amenity": "clinic", "name": "UPA 24h Vergueiro",
                                                                   "opening_hours": "24/7"}},
        {"type": "node", "lat": -23.5750, "lon": -46.6559, "tags": {"amenity": "hospital", "name": "Pronto-Socorro Sul",
                                                                   "emergency": "yes"}},
        {"type": "node", "lat": -23.5800, "lon": -46.6559, "tags": {"amenity": "hospital", "name": "PS Central",
                                                                   "emergency": "yes"}},
        {"type": "node", "lat": -23.5900, "lon": -46.6559, "tags": {"amenity": "hospital",
                                                                   "name": "Hospital do Coração",
                                                                   "healthcare:speciality": "cardiology"}},
    ]
    monkeypatch.setattr(modulo_recursos.requests, "post", lambda *a, **k: Resposta(200, {"elements": elementos}))
    busca = Recursos("teste").buscar(-23.5614, -46.6559, "emergencia", prioridade="cardiologia")
    nomes = [l.nome for l in busca.locais]
    assert nomes[0] == "UPA 24h Vergueiro" and busca.locais[0].aberto_24h is True
    assert "Hospital do Coração" in nomes and "Hospital Perto" not in nomes
    assert "cardiologia" in busca.locais[-1].especialidades


def test_farmacia_24h_entra_na_lista_mesmo_um_pouco_mais_longe():
    from laco.modelos import Local
    locais = [Local(nome=f"F{i}", categoria="Farmácia", distancia_m=200 * (i + 1), lat=0, lon=0) for i in range(4)]
    locais.append(Local(nome="Drogaria 24 horas", categoria="Farmácia", distancia_m=1500, lat=0, lon=0, aberto_24h=True))
    escolhidas = modulo_recursos.escolher(locais, "farmacia")
    assert [l.nome for l in escolhidas] == ["F0", "F1", "Drogaria 24 horas"]


def test_google_maps_traz_nota_e_prefere_bem_avaliadas(monkeypatch):
    lugares = [
        {"displayName": {"text": "Farmácia Mal Avaliada"}, "location": {"latitude": -23.5616, "longitude": -46.6559},
         "rating": 3.1, "userRatingCount": 80},
        {"displayName": {"text": "Drogaria Boa"}, "location": {"latitude": -23.5630, "longitude": -46.6559},
         "rating": 4.6, "userRatingCount": 210, "nationalPhoneNumber": "(11) 3000-0000",
         "regularOpeningHours": {"periods": [{"open": {"day": 0, "hour": 0, "minute": 0}}]},
         "googleMapsUri": "https://maps.google.com/?cid=1"},
        {"displayName": {"text": "Farmácia Ótima"}, "location": {"latitude": -23.5640, "longitude": -46.6559},
         "rating": 4.8, "userRatingCount": 95},
        {"displayName": {"text": "Drogaria Fechada"}, "location": {"latitude": -23.5615, "longitude": -46.6559},
         "rating": 4.9, "userRatingCount": 300, "businessStatus": "CLOSED_PERMANENTLY"},
        {"displayName": {"text": "Farmácia Nova"}, "location": {"latitude": -23.5650, "longitude": -46.6559},
         "rating": 5.0, "userRatingCount": 3},
    ]
    pedidos = []

    def post(url, json=None, headers=None, timeout=None):
        pedidos.append((url, json, headers))
        return Resposta(200, {"places": lugares})

    monkeypatch.setattr(modulo_recursos.requests, "post", post)
    busca = Recursos("teste", google_chave="CHAVE").buscar(-23.5614, -46.6559, "farmacia")
    assert busca.fonte == "Google Maps"
    nomes = [l.nome for l in busca.locais]
    assert nomes[:2] == ["Drogaria Boa", "Farmácia Ótima"] and "Drogaria Fechada" not in nomes
    boa = busca.locais[0]
    assert boa.nota == 4.6 and boa.avaliacoes == 210 and boa.aberto_24h is True and boa.telefone
    url, corpo, cabecalho = pedidos[0]
    assert url.endswith(":searchNearby") and cabecalho["X-Goog-Api-Key"] == "CHAVE"
    assert "places.rating" in cabecalho["X-Goog-FieldMask"] and corpo["rankPreference"] == "DISTANCE"


def test_google_recusa_a_chave_e_o_laco_usa_o_openstreetmap(monkeypatch):
    def post(url, json=None, headers=None, timeout=None, data=None):
        if "googleapis" in url:
            return Resposta(403, {"error": "PERMISSION_DENIED"})
        return Resposta(200, {"elements": [
            {"type": "node", "lat": -23.5620 + i / 1000, "lon": -46.6559, "tags": {"amenity": "pharmacy", "name": f"F{i}"}}
            for i in range(3)]})

    monkeypatch.setattr(modulo_recursos.requests, "post", post)
    busca = Recursos("teste", google_chave="ERRADA").buscar(-23.5614, -46.6559, "farmacia")
    assert busca.fonte == "OpenStreetMap (Overpass)" and len(busca.locais) == 3
    assert any("Google Maps" in t and "recusada" in t for t in busca.tentativas)


def test_open_meteo_e_regra_de_calor(monkeypatch):
    dados = {"daily": {"time": ["2026-11-07", "2026-11-08"], "temperature_2m_max": [30, 33],
                       "temperature_2m_min": [19, 20], "apparent_temperature_max": [31.2, 35.4],
                       "apparent_temperature_min": [19, 9.5]}}
    pedidos = []

    def get(url, params=None, headers=None, timeout=None):
        pedidos.append(params)
        return Resposta(200, dados)

    monkeypatch.setattr(modulo_clima.requests, "get", get)
    dias = buscar_previsao(-23.56, -46.65, "teste")
    assert dias[1].data == date(2026, 11, 8) and dias[1].sensacao_max == 35.4
    assert "apparent_temperature_max" in pedidos[0]["daily"]
    config = Config()
    assert avaliar(dias[0], config) == []
    alertas = avaliar(dias[1], config)
    assert alertas[0].startswith("calor forte, com sensação de até 35 °C")
    assert alertas[1].startswith("frio")


def test_regra_de_calor_usa_os_limites_do_env():
    dia = DiaClima(data=date(2026, 11, 8), sensacao_max=33, sensacao_min=20)
    assert avaliar(dia, Config(limite_calor=32))[0].startswith("calor, com sensação de até 33 °C")
    assert avaliar(dia, Config(limite_calor=34, limite_calor_forte=36)) == []


# ----------------------------------------------------------------------------------------------------------------
# Conferência dos dados externos com fontes oficiais (10/11/2026): o que estava errado e foi corrigido
# ----------------------------------------------------------------------------------------------------------------
def test_uv_mostra_a_faixa_do_numero_arredondado():
    assert modulo_clima.texto_uv(5.9) == "índice UV 6 (alto)"            # antes: "6 (moderado)"
    assert modulo_clima.texto_uv(5.4) == "índice UV 5 (moderado)"
    assert modulo_clima.uv_alto(DiaClima(data=date(2026, 11, 11), uv_max=7.9))      # aparece como 8: muito alto
    assert not modulo_clima.uv_alto(DiaClima(data=date(2026, 11, 11), uv_max=7.4))


def test_carnaval_e_corpus_christi_sao_ponto_facultativo_e_pascoa_nao_e_feriado(monkeypatch):
    from laco import feriados
    dados = [{"date": d, "name": n, "type": "national"} for d, n in [
        ("2026-02-16", "Carnaval"), ("2026-04-03", "Sexta-feira Santa"), ("2026-04-05", "Páscoa"),
        ("2026-06-04", "Corpus Christi"), ("2026-11-15", "Proclamação da República")]]
    monkeypatch.setattr(feriados.requests, "get", lambda url, **k: Resposta(200, dados))
    lista = feriados.buscar(2026, "teste")
    assert [(f.nome, f.facultativo) for f in lista] == [
        ("Carnaval", True), ("Sexta-feira Santa", False), ("Corpus Christi", True),
        ("Proclamação da República", False)]
    assert feriados.texto(lista[0], date(2026, 2, 10)).endswith("é ponto facultativo (Carnaval)")
    assert feriados.texto(lista[-1], date(2026, 11, 10)).endswith("é feriado (Proclamação da República)")
    assert feriados.rotulo(lista[2]) == "Corpus Christi, ponto facultativo"


def test_feriados_ja_guardados_tambem_sao_conferidos(estado):
    from laco import feriados
    from laco.modelos import Feriado
    estado.feriados = [Feriado(data=date(2026, 4, 5), nome="Páscoa"), Feriado(data=date(2026, 6, 4), nome="Corpus Christi"),
                       Feriado(data=date(2026, 12, 25), nome="Natal")]
    assert feriados.no_dia(estado, date(2026, 4, 5)) is None
    assert feriados.no_dia(estado, date(2026, 6, 4)).facultativo is True
    assert feriados.no_dia(estado, date(2026, 12, 25)).facultativo is False


def test_emergencia_nao_indica_pronto_socorro_de_dente_infantil_ou_veterinario():
    from laco.modelos import Local
    def lugar(nome, categoria, dist):
        return Local(nome=nome, categoria=categoria, distancia_m=dist, lat=0, lon=0)
    locais = [lugar("Pronto Socorro do Dente", "Pronto-socorro", 300), lugar("Pronto Socorro Infantil", "Pronto-socorro", 500),
              lugar("Hospital Veterinário Pet Care", "Hospital", 600), lugar("Hospital Santa Catarina", "Hospital", 900),
              lugar("Hospital e Maternidade São Luiz", "Hospital", 1200), lugar("Hospital 9 de Julho", "Hospital", 1500)]
    nomes = [l.nome for l in modulo_recursos.escolher(locais, "emergencia")]
    assert nomes == ["Hospital Santa Catarina", "Hospital e Maternidade São Luiz", "Hospital 9 de Julho"]


def test_sem_o_numero_da_casa_o_mapa_usa_o_meio_do_trecho_do_cep(monkeypatch):
    assert modulo_recursos.numero_aproximado("de 612 a 1510 - lado par") == "1060"
    assert modulo_recursos.numero_aproximado("até 610 - lado par") == "610"
    assert modulo_recursos.numero_aproximado("de 1867 ao fim - lado ímpar") == "1867"
    assert modulo_recursos.numero_aproximado("") == "" and modulo_recursos.numero_aproximado(None) == ""
    assert modulo_recursos.numero_para_mapa("1000, ap. 12") == "1000" and modulo_recursos.numero_para_mapa("s/n") == ""
    pedidos = []

    def get(url, **k):
        pedidos.append(k.get("params") or {})
        return Resposta(200, [{"lat": "-23.5649", "lon": "-46.6519"}])
    monkeypatch.setattr(modulo_recursos.requests, "get", get)
    r = Recursos("teste")
    r._esperar_nominatim = lambda: None
    base = {"cep": "01310-100", "logradouro": "Avenida Paulista", "cidade": "São Paulo", "uf": "SP"}
    assert r.geocodificar({**base, "numero_aprox": "1060"})[:2] == (-23.5649, -46.6519)
    assert pedidos[0]["q"].startswith("Avenida Paulista 1060, São Paulo")
    r.geocodificar({**base, "numero_aprox": "1060", "numero": "900"})          # o número da família vale mais
    assert pedidos[1]["q"].startswith("Avenida Paulista 900, São Paulo")


def test_numero_que_o_mapa_nao_conhece_cai_no_centro_do_cep_e_nao_no_meio_da_rua(monkeypatch):
    def get(url, **k):
        params = k.get("params") or {}
        if "q" in params and "1060" in params["q"]:      # o mapa não tem esse número: devolve a rua inteira
            return Resposta(200, [{"lat": "-23.5576", "lon": "-46.6606", "category": "highway"}])
        if "postalcode" in params:
            return Resposta(200, [{"lat": "-23.5650", "lon": "-46.6518", "category": "place"}])
        return Resposta(200, [{"lat": "-23.5576", "lon": "-46.6606", "category": "highway"}])
    monkeypatch.setattr(modulo_recursos.requests, "get", get)
    r = Recursos("teste")
    r._esperar_nominatim = lambda: None
    ponto = r.geocodificar({"cep": "01310-100", "logradouro": "Avenida Paulista", "cidade": "São Paulo", "uf": "SP",
                            "numero_aprox": "1060"})
    assert ponto[:2] == (-23.5650, -46.6518)


def test_endereco_achado_pelo_ponto_do_mapa_e_avisado_como_aproximado(monkeypatch):
    from laco.modelos import Local
    monkeypatch.setattr(modulo_recursos.requests, "get", lambda url, **k: Resposta(200, {
        "address": {"road": "Rua Cubatão", "house_number": "99", "suburb": "Paraíso", "city": "São Paulo"}}))
    r = Recursos("teste")
    r._esperar_nominatim = lambda: None
    hospital = Local(nome="Hospital do Coração", categoria="Hospital", distancia_m=2390, lat=-23.573, lon=-46.6437)
    assert r.completar_enderecos([hospital]) == 1
    assert hospital.endereco == "perto de Rua Cubatão, 99 – Paraíso, São Paulo"


# ----------------------------------------------------------------------------------------------------------------
# Farmácias pelo horário: 24h primeiro, depois as abertas; as fechadas à parte (caso real: Unimed de Avaré, 22h33)
# ----------------------------------------------------------------------------------------------------------------
from laco import horarios as modulo_horarios  # noqa: E402
from laco.modelos import TZ  # noqa: E402

QUI_2233 = datetime(2026, 11, 12, 22, 33, tzinfo=TZ)


def test_horario_do_openstreetmap_vira_aberta_ou_fechada():
    unimed = modulo_horarios.de_osm("Mo-Fr 07:30-22:00; Sa 09:00-12:00")
    assert modulo_horarios.situacao(unimed, QUI_2233) == ("fechada", "fechada agora, abre amanhã às 7h30")
    assert modulo_horarios.situacao(unimed, datetime(2026, 11, 13, 10, 0, tzinfo=TZ)) == ("aberta", "aberta agora, até 22h")
    assert modulo_horarios.situacao(unimed, datetime(2026, 11, 12, 21, 40, tzinfo=TZ))[1] == \
        "aberta, mas fecha às 22h (em 20 min)"
    assert modulo_horarios.situacao(unimed, datetime(2026, 11, 14, 13, 0, tzinfo=TZ))[1] == \
        "fechada agora, abre segunda às 7h30"
    assert modulo_horarios.eh_24h(modulo_horarios.de_osm("24/7")) is True
    assert modulo_horarios.eh_24h(modulo_horarios.de_osm("Mo-Su 00:00-24:00")) is True
    noite = modulo_horarios.de_osm("Mo-Su 18:00-02:00")                     # passa da meia-noite
    assert modulo_horarios.aberto(noite, datetime(2026, 11, 16, 1, 0, tzinfo=TZ)) is True
    assert modulo_horarios.de_osm("Jan-Mar Mo 08:00-10:00") is None         # não entendeu: "horário não confirmado"
    assert modulo_horarios.situacao(None, QUI_2233)[0] == "sem_horario"


def test_horario_do_google_vira_periodos_da_semana():
    seg_a_sab = {"periods": [{"open": {"day": d, "hour": 8, "minute": 0}, "close": {"day": d, "hour": 20, "minute": 0}}
                             for d in range(1, 7)]}
    p = modulo_horarios.de_google(seg_a_sab)
    assert modulo_horarios.situacao(p, datetime(2026, 11, 15, 10, 0, tzinfo=TZ))[1] == "fechada agora, abre amanhã às 8h"
    assert modulo_horarios.eh_24h(modulo_horarios.de_google({"periods": [{"open": {"day": 0, "hour": 0}}]})) is True


def test_farmacias_para_agora_24h_primeiro_depois_abertas_e_fechadas_a_parte():
    from laco.modelos import Local

    def f(nome, dist, horario=None, h24=None):
        return Local(nome=nome, categoria="Farmácia", distancia_m=dist, lat=0, lon=0, aberto_24h=h24,
                     periodos=modulo_horarios.de_osm(horario), horario_consultado=True)
    locais = [f("Farmácia Unimed – Unidade 1", 340, "Mo-Fr 07:30-22:00; Sa 09:00-12:00"),
              f("Drogaria Sem Horário", 500), f("Drogaria Noturna", 1800, "Mo-Su 08:00-24:00"),
              f("Drogaria 24 Horas", 3200, "24/7"), f("Farmácia Diurna", 900, "Mo-Sa 08:00-20:00")]
    abertas, fechadas = modulo_recursos.farmacias_para_agora(locais, QUI_2233)
    assert [(x.local.nome, x.situacao) for x in abertas] == [
        ("Drogaria 24 Horas", "24h"), ("Drogaria Noturna", "aberta"), ("Drogaria Sem Horário", "sem_horario")]
    assert [x.local.nome for x in fechadas] == ["Farmácia Unimed – Unidade 1", "Farmácia Diurna"]


def test_photon_nao_traz_horario_e_o_laco_pergunta_ao_openstreetmap(monkeypatch):
    def post(*a, **k):
        raise modulo_recursos.requests.ConnectionError("Overpass fora do ar")

    def get(url, params=None, headers=None, timeout=None):
        if "photon" in url:
            return Resposta(200, {"features": [{"geometry": {"coordinates": [-48.92500, -23.10043]}, "properties": {
                "name": "Farmácia Unimed – Unidade 1", "osm_key": "amenity", "osm_value": "pharmacy",
                "osm_type": "W", "osm_id": 1396042831, "street": "Rua Domiciano Santana", "housenumber": "1232"}}]})
        if "lookup" in url:
            assert params["osm_ids"] == "W1396042831"
            return Resposta(200, [{"osm_type": "way", "osm_id": 1396042831,
                                   "extratags": {"opening_hours": "Mo-Fr 07:30-22:00; Sa 09:00-12:00"}}])
        return Resposta(200, [])
    monkeypatch.setattr(modulo_recursos.requests, "post", post)
    monkeypatch.setattr(modulo_recursos.requests, "get", get)
    r = Recursos("teste")
    r._esperar_nominatim = lambda: None
    busca = r.buscar(-23.0974, -48.9249, "farmacia")
    unimed = busca.locais[0]
    assert unimed.horario_consultado and unimed.aberto_24h is False
    assert modulo_recursos.situacao_farmacia(unimed, QUI_2233).situacao == "fechada"


def test_google_busca_tambem_as_24h_num_raio_maior(monkeypatch):
    pedidos = []

    def post(url, json=None, headers=None, timeout=None):
        pedidos.append((url, json))
        if url.endswith(":searchText"):
            return Resposta(200, {"places": [
                {"displayName": {"text": "Drogaria 24 Horas Longe"}, "location": {"latitude": -23.6214, "longitude": -46.6559},
                 "regularOpeningHours": {"periods": [{"open": {"day": 0, "hour": 0, "minute": 0}}]}},
                {"displayName": {"text": "Farmácia Diurna Longe"}, "location": {"latitude": -23.6214, "longitude": -46.6559},
                 "regularOpeningHours": {"periods": [{"open": {"day": 1, "hour": 8}, "close": {"day": 1, "hour": 18}}]}}]})
        return Resposta(200, {"places": [
            {"displayName": {"text": "Farmácia Perto"}, "location": {"latitude": -23.5630, "longitude": -46.6559},
             "regularOpeningHours": {"periods": [{"open": {"day": d, "hour": 7}, "close": {"day": d, "hour": 22}}
                                                 for d in range(7)]}}]})
    monkeypatch.setattr(modulo_recursos.requests, "post", post)
    busca = Recursos("teste", google_chave="CHAVE").buscar(-23.5614, -46.6559, "farmacia")
    nomes = [l.nome for l in busca.locais]
    assert "Drogaria 24 Horas Longe" in nomes and "Farmácia Diurna Longe" not in nomes   # 6,6 km: só se for 24h
    assert pedidos[0][1]["locationRestriction"]["circle"]["radius"] == 5000.0 and pedidos[0][1]["maxResultCount"] == 20
    perto = next(l for l in busca.locais if l.nome == "Farmácia Perto")
    assert modulo_recursos.situacao_farmacia(perto, datetime(2026, 11, 13, 10, 0, tzinfo=TZ)).texto == "aberta agora, até 22h"
    assert modulo_recursos.situacao_farmacia(perto, QUI_2233).situacao == "fechada"


def test_mensagem_da_noite_diz_que_a_mais_perto_esta_fechada_e_manda_conferir(coordenador, estado):
    from laco.modelos import Local
    estado.relogio_ajuste_segundos = (QUI_2233 - datetime.now(TZ)).total_seconds()
    estado.endereco = {"cidade": "Avaré", "lat": -23.0974, "lon": -48.9249}
    estado.farmacias_fonte = "OpenStreetMap (Photon)"
    estado.farmacias = [Local(nome="Farmácia Unimed – Unidade 1", categoria="Farmácia", distancia_m=337,
                              endereco="Rua Domiciano Santana, 1232", lat=0, lon=0, horario_consultado=True,
                              periodos=modulo_horarios.de_osm("Mo-Fr 07:30-22:00; Sa 09:00-12:00"))]
    texto = coordenador.texto_farmacias_agora()
    assert texto.startswith("💊 Nenhuma farmácia que eu conheço perto da casa da Dona Maria está aberta agora (22h33).")
    assert "Fechadas agora: Farmácia Unimed – Unidade 1 (340 m, abre amanhã às 7h30)." in texto
    assert "farmácia de plantão" in texto
    assert "https://www.google.com/maps/search/farm%C3%A1cia/@-23.09740,-48.92490,15z" in texto
    assert "24h" not in texto
