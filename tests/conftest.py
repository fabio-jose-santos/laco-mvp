"""Peças comuns dos testes: família de exemplo, IA simulada e APIs falsas (sem internet)."""
from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from laco.config import Config  # noqa: E402
from laco.coordenador import Coordenador  # noqa: E402
from laco.estado import estado_inicial  # noqa: E402
from laco.llm import ClienteSimulado  # noqa: E402
from laco.modelos import TZ, DiaClima, Local  # noqa: E402
from laco.recursos import Busca, CepInvalido, ErroAPI  # noqa: E402

# Sábado, 07/11/2026, 13h30 (horário de Brasília): o "agora" dos testes
AGORA_TESTE = datetime(2026, 11, 7, 13, 30, tzinfo=TZ)


class ServicosFalsos:
    """Imita ViaCEP, Nominatim, Overpass e Open-Meteo sem acessar a internet."""

    def __init__(self):
        self.fora_do_ar: set[str] = set()
        self.sensacao_max = 29.0
        self.uv_max = 6.0
        self.indice_ar = 42
        self.chamadas: list[str] = []

    def consultar_cep(self, cep: str) -> dict:
        self.chamadas.append("viacep")
        if "viacep" in self.fora_do_ar:
            raise ErroAPI("ViaCEP", "sem resposta")
        digitos = "".join(c for c in cep if c.isdigit())
        if digitos != "01310100" and digitos != "04101000":
            raise CepInvalido(cep)
        return {"cep": f"{digitos[:5]}-{digitos[5:]}", "logradouro": "Avenida Paulista", "bairro": "Bela Vista",
                "cidade": "São Paulo", "uf": "SP"}

    def geocodificar(self, endereco: dict):
        self.chamadas.append("nominatim")
        return -23.5614, -46.6559, "Nominatim (OpenStreetMap)"

    def buscar_locais(self, lat: float, lon: float, tipo: str, prioridade=None):
        self.chamadas.append(f"overpass:{tipo}")
        if "overpass" in self.fora_do_ar:
            raise ErroAPI("Mapas", "nenhuma fonte respondeu")
        if tipo == "farmacia":
            return Busca([
                Local(nome="Drogaria Paulista", categoria="Farmácia", distancia_m=350, endereco="Avenida Paulista, 1000",
                      lat=-23.56, lon=-46.65, telefone="(11) 3000-0001"),
                Local(nome="Farmácia Bela Vista", categoria="Farmácia", distancia_m=620, lat=-23.56, lon=-46.65),
                Local(nome="Drogaria do Bairro 24h", categoria="Farmácia", distancia_m=880, lat=-23.56, lon=-46.65,
                      aberto_24h=True),
            ], 1000, "OpenStreetMap (Overpass)", ["Overpass overpass.private.coffee: erro 504"])
        if tipo == "emergencia":
            return Busca([
                Local(nome="UPA 24h Bela Vista", categoria="UPA", distancia_m=1200, lat=-23.56, lon=-46.65,
                      aberto_24h=True, telefone="(11) 3000-0192"),
                Local(nome="Hospital do Coração", categoria="Hospital", distancia_m=2100, lat=-23.56, lon=-46.65,
                      especialidades=["cardiologia", "pronto-socorro"]),
                Local(nome="Pronto-Socorro Paulista", categoria="Pronto-socorro", distancia_m=2600, lat=-23.56,
                      lon=-46.65),
            ], 5000, "OpenStreetMap (Overpass)", [])
        return Busca([Local(nome="UBS Bela Vista", categoria="UBS", distancia_m=700, lat=-23.56, lon=-46.65)], 1000,
                     "OpenStreetMap (Overpass)", [])

    def completar_enderecos(self, locais):
        """Imita a busca reversa do Nominatim: completa o número de quem veio sem."""
        self.chamadas.append("nominatim:reverso")
        feitos = 0
        for l in locais[:3]:
            if not l.endereco or not any(c.isdigit() for c in l.endereco):
                l.endereco = f"Rua do Exemplo, {100 + feitos * 10} – Bela Vista, São Paulo"
                feitos += 1
        return feitos

    def geocodificar_local(self, nome: str, lat: float, lon: float):
        self.chamadas.append(f"geocodificar:{nome}")
        if "overpass" in self.fora_do_ar:
            raise ErroAPI("Mapas", "nenhuma fonte respondeu")
        if "catarina" in nome.lower():
            return [("Hospital Santa Catarina", -23.5683, -46.6466, "Nominatim (OpenStreetMap)")]
        return [("Clínica Qualquer Coisa", -23.60, -46.70, "Nominatim (OpenStreetMap)")]

    def previsao(self, lat: float, lon: float):
        self.chamadas.append("open-meteo")
        if "open-meteo" in self.fora_do_ar:
            raise ErroAPI("Open-Meteo", "sem resposta")
        from laco.clima import avaliar
        dias = []
        for i, d in enumerate([date(2026, 11, 7), date(2026, 11, 8), date(2026, 11, 9)]):
            dia = DiaClima(data=d, temp_max=27 + i, temp_min=18, sensacao_max=self.sensacao_max if i == 1 else 27,
                           sensacao_min=18, uv_max=self.uv_max)
            dia.alertas = avaliar(dia, Config())
            dias.append(dia)
        return dias

    def qualidade_ar(self, lat: float, lon: float):
        self.chamadas.append("open-meteo-ar")
        if "open-meteo" in self.fora_do_ar:
            raise ErroAPI("Open-Meteo Air Quality", "sem resposta")
        from laco.modelos import QualidadeAr
        return QualidadeAr(indice=self.indice_ar, quando=AGORA_TESTE)

    def feriados(self, ano: int):
        """Imita a BrasilAPI: os mesmos nacionais que o Python calcula."""
        self.chamadas.append(f"brasilapi:feriados:{ano}")
        if "brasilapi" in self.fora_do_ar:
            raise ErroAPI("BrasilAPI (feriados)", "sem resposta")
        from laco.feriados import calcular
        return calcular(ano)


@pytest.fixture
def config(tmp_path):
    return Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json")


@pytest.fixture
def estado(config):
    e = estado_inicial(config)
    e.relogio_ajuste_segundos = (AGORA_TESTE - datetime.now(TZ)).total_seconds()
    return e


@pytest.fixture
def servicos():
    return ServicosFalsos()


@pytest.fixture
def coordenador(estado, servicos, config):
    return Coordenador(estado, ClienteSimulado(), servicos, config)


def respostas_para(resultado, pessoa_id: str) -> list[str]:
    """As respostas do Laço para a pessoa. As bolhas de uma mesma resposta (mesmo grupo) vêm juntas."""
    textos: list[str] = []
    grupos: dict[str, int] = {}
    for m in resultado.mensagens:
        if m.de != "laco" or m.para != pessoa_id:
            continue
        if m.grupo and m.grupo in grupos:
            textos[grupos[m.grupo]] += "\n\n" + m.texto
        else:
            if m.grupo:
                grupos[m.grupo] = len(textos)
            textos.append(m.texto)
    return textos
