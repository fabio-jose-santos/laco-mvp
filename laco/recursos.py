"""Recursos por perto: endereço pelo CEP e farmácias, UBS e serviços de emergência 24h.

O Laço tenta várias fontes, uma depois da outra, até achar 3 opções:
1. Google Maps (opcional, com notas e avaliações): só se houver GOOGLE_MAPS_API_KEY no .env.
2. Overpass, do OpenStreetMap, em 3 servidores diferentes (o principal vive sobrecarregado).
3. Photon (komoot), outra busca sobre o OpenStreetMap.
4. Nominatim, a busca oficial do OpenStreetMap.

Endereço e coordenadas: ViaCEP, Nominatim e BrasilAPI. Quando o mapa não traz o número do endereço,
o Laço pergunta ao Nominatim (busca reversa, pelo ponto no mapa) e sempre manda o link da rota.
A distância é sempre calculada pelo Python (fórmula de haversine), nunca pela IA.
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional

import requests
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import horarios
from .modelos import Local
from .texto import normalizar

URL_VIACEP = "https://viacep.com.br/ws/{cep}/json/"
URL_BRASILAPI = "https://brasilapi.com.br/api/cep/v2/{cep}"
URL_NOMINATIM = "https://nominatim.openstreetmap.org/search"
URL_NOMINATIM_REVERSO = "https://nominatim.openstreetmap.org/reverse"
URL_NOMINATIM_LOOKUP = "https://nominatim.openstreetmap.org/lookup"
URL_PHOTON = "https://photon.komoot.io/api/"
URL_GOOGLE_PERTO = "https://places.googleapis.com/v1/places:searchNearby"
URL_GOOGLE_TEXTO = "https://places.googleapis.com/v1/places:searchText"
# Servidores públicos do Overpass (lista oficial em wiki.openstreetmap.org/wiki/Overpass_API).
# O principal (overpass-api.de) fica por último porque vive sobrecarregado.
# Quanto esperar um servidor do Overpass antes de chamar o próximo (o que respondeu em 30/11 levou 9 s)
ESPERA_PROXIMO_OVERPASS = 8
URLS_OVERPASS = [
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
]

ESTADOS = {
    "AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas", "BA": "Bahia", "CE": "Ceará",
    "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão", "MT": "Mato Grosso",
    "MS": "Mato Grosso do Sul", "MG": "Minas Gerais", "PA": "Pará", "PB": "Paraíba", "PR": "Paraná",
    "PE": "Pernambuco", "PI": "Piauí", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte",
    "RS": "Rio Grande do Sul", "RO": "Rondônia", "RR": "Roraima", "SC": "Santa Catarina",
    "SP": "São Paulo", "SE": "Sergipe", "TO": "Tocantins",
}

NOME_TIPO = {"farmacia": "farmácias", "saude": "serviços de saúde", "emergencia": "serviços de emergência 24h"}
PADRAO_24H = r"\b24 ?h\b|24 horas|\bupa\b|pronto[ -]?socorro|pronto[ -]?atendimento|\bps\b|\bama\b"
PADRAO_CARDIO = r"cardio|coracao|incor|\bcardiac"
# lugares que o mapa chama de pronto-socorro ou hospital, mas não atendem a urgência de uma pessoa idosa
NAO_ATENDE_IDOSO = (r"dente|dentar|odonto|infantil|pediatr|crianca|veterin|\bpet\b|animais|^maternidade|da mulher|"
                    r"olhos|oftalm|psiquiatr")
PERTO_DE = "perto de "
ALVO_FARMACIAS = 10      # quantas farmácias guardar (em até 5 km): a lista da hora sai delas, pelo horário
RAIO_24H = 10_000        # farmácia 24h vale a viagem um pouco mais longa (só com o Google, que confirma o horário)     # endereço achado pelo ponto no mapa (busca reversa): é aproximado


class ErroAPI(Exception):
    """Uma API externa não respondeu ou respondeu algo inesperado."""

    def __init__(self, api: str, detalhe: str):
        super().__init__(f"{api}: {detalhe}")
        self.api = api


class CepInvalido(Exception):
    """O CEP não existe ou foi digitado errado."""


@dataclass
class Busca:
    """Resultado de uma busca por locais: o que achou, onde achou e o que deu errado no caminho."""
    locais: list[Local]
    raio: int
    fonte: str
    tentativas: list[str] = field(default_factory=list)


def limpar_cep(cep: Optional[str]) -> Optional[str]:
    digitos = re.sub(r"\D", "", cep or "")
    return digitos if len(digitos) == 8 else None


def fmt_cep(cep: str) -> str:
    d = limpar_cep(cep) or cep
    return f"{d[:5]}-{d[5:]}" if len(d) == 8 else d


def distancia_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância em metros entre dois pontos (haversine)."""
    raio_terra = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * raio_terra * math.asin(math.sqrt(a))


def categoria_de(nome: str, tipo: str, tags: Optional[dict] = None) -> str:
    """Categoria a partir do nome e das etiquetas do mapa."""
    tags = tags or {}
    if tipo == "farmacia":
        return "Farmácia"
    n = normalizar(nome)
    if re.search(r"\bupa\b|unidade de pronto", n):
        return "UPA"
    if re.search(r"pronto[ -]?socorro|\bps\b", n):
        return "Pronto-socorro"
    if re.search(r"pronto[ -]?atendimento|\bama\b", n):
        return "Pronto-atendimento"
    if re.search(r"\bubs\b|unidade basica|posto de saude|centro de saude", n):
        return "UBS"
    if tags.get("amenity") == "hospital" or tags.get("healthcare") == "hospital" or "hospital" in n:
        return "Hospital"
    return "Clínica"


def provavel_24h(local: Local) -> bool:
    """Verdadeiro se a fonte diz 24h, ou se o tipo de serviço costuma funcionar 24h (UPA, PS)."""
    if local.aberto_24h is not None:
        return local.aberto_24h
    return local.categoria in ("UPA", "Pronto-socorro") or bool(re.search(PADRAO_24H, normalizar(local.nome)))


def escolher(locais: list[Local], tipo: str, quantos: int = 3, prioridade: Optional[str] = None) -> list[Local]:
    """Escolhe as melhores opções. Farmácias: as mais perto (com uma 24h, se houver por perto).
    Emergência: primeiro o que funciona 24h; se houver nota do Google, as bem avaliadas vêm antes.
    'prioridade' (ex.: "cardiologia") garante uma opção com essa especialidade, se houver."""
    if tipo != "farmacia":   # pronto-socorro odontológico, infantil ou veterinário não serve para a pessoa idosa
        locais = [l for l in locais if not re.search(NAO_ATENDE_IDOSO, normalizar(l.nome))]
    unicos: list[Local] = []
    vistos: set[tuple[str, int]] = set()
    for l in sorted(locais, key=lambda x: x.distancia_m):
        chave = (normalizar(l.nome), l.distancia_m // 60)
        if chave in vistos or any(normalizar(l.nome) == normalizar(u.nome) and abs(l.distancia_m - u.distancia_m) < 150
                                  for u in unicos):
            continue
        vistos.add(chave)
        unicos.append(l)
    tem_nota = any(l.nota is not None for l in unicos)

    if tipo == "farmacia":
        ordem = sorted(unicos, key=lambda l: (tem_nota and not l.bem_avaliado, l.distancia_m))
        escolhidas = ordem[:quantos]
        if escolhidas and not any(provavel_24h(l) for l in escolhidas):
            h24 = next((l for l in ordem[quantos:] if provavel_24h(l) and l.distancia_m <= 3000), None)
            if h24:
                escolhidas[-1] = h24
        return sorted(escolhidas, key=lambda l: (tem_nota and not l.bem_avaliado, l.distancia_m))

    if tipo == "emergencia":
        ordem = sorted(unicos, key=lambda l: (not provavel_24h(l), tem_nota and not l.bem_avaliado, l.distancia_m))
        escolhidas = ordem[:quantos]
        if prioridade and not any(prioridade in l.especialidades for l in escolhidas):
            especial = next((l for l in ordem if prioridade in l.especialidades and l.distancia_m <= 10000), None)
            if especial:
                escolhidas = escolhidas[:quantos - 1] + [especial]
        return escolhidas

    # saúde em geral: UBS primeiro, depois hospitais, depois o resto
    ordem_cat = {"UBS": 0, "UPA": 1, "Pronto-socorro": 1, "Pronto-atendimento": 1, "Hospital": 2, "Clínica": 3}
    return sorted(unicos, key=lambda l: (ordem_cat.get(l.categoria, 4), l.distancia_m))[:quantos]


def numero_para_mapa(numero) -> str:
    """Só os algarismos do número da casa ('1000' de '1000, ap. 12'); vazio para 's/n' ou sem número."""
    achado = re.search(r"\d+", str(numero or ""))
    return achado.group(0) if achado else ""


def numero_aproximado(complemento: Optional[str]) -> str:
    """O meio do trecho da rua que o CEP cobre ('de 612 a 1510 - lado par' → '1060'). Sem o número da casa, o
    mapa cairia em qualquer ponto da rua; numa avenida comprida, isso erra a distância em mais de 1 km."""
    t = normalizar(complemento or "")
    faixa = re.search(r"de (\d+)(?:/\d+)? a (\d+)", t)
    if faixa:
        n = (int(faixa.group(1)) + int(faixa.group(2))) // 2
    else:
        um = re.search(r"(?:ate|de) (\d+)", t)
        if not um:
            return ""
        n = int(um.group(1))
    if "lado par" in t and n % 2:
        n -= 1
    if "lado impar" in t and n % 2 == 0:
        n += 1
    return str(max(n, 1))


@dataclass
class FarmaciaAgora:
    local: Local
    situacao: str      # "24h", "aberta", "24h_nome", "sem_horario", "fechada"
    texto: str         # "24h", "aberta agora, até 22h", "fechada agora, abre amanhã às 7h30"...


ORDEM_SITUACAO = {"24h": 0, "aberta": 1, "24h_nome": 2, "sem_horario": 3, "fechada": 4}


def situacao_farmacia(l: Local, quando: datetime) -> FarmaciaAgora:
    situacao, texto = horarios.situacao(l.periodos, quando)
    if situacao == "sem_horario" and l.aberto_24h:
        situacao, texto = "24h", "24h"
    elif situacao == "sem_horario" and provavel_24h(l):
        situacao, texto = "24h_nome", "24h pelo nome (horário não confirmado)"
    return FarmaciaAgora(l, situacao, texto)


def farmacias_para_agora(locais: list[Local], quando: datetime, quantos: int = 5) -> tuple[list[FarmaciaAgora],
                                                                                            list[FarmaciaAgora]]:
    """As farmácias para indicar AGORA, pelo horário: primeiro as 24h, depois as abertas (das mais perto para as mais
    longe), depois as de horário não confirmado. As fechadas agora vão separadas (com a hora em que abrem)."""
    todas = [situacao_farmacia(l, quando) for l in locais]
    abertas = sorted((f for f in todas if f.situacao != "fechada"),
                     key=lambda f: (ORDEM_SITUACAO[f.situacao], f.local.distancia_m))
    fechadas = sorted((f for f in todas if f.situacao == "fechada"), key=lambda f: f.local.distancia_m)
    return abertas[:quantos], fechadas


def link_google_farmacias(lat: float, lon: float) -> str:
    """O Google Maps aberto nas farmácias em volta da casa, com 'aberto agora' e o horário de cada uma."""
    return f"https://www.google.com/maps/search/farm%C3%A1cia/@{lat:.5f},{lon:.5f},15z"


def tem_numero(endereco: Optional[str]) -> bool:
    """O endereço tem número? ('Rua X, 120' sim; 'Rua X' não)."""
    return bool(endereco and re.search(r",\s*\d+|\b\d{1,5}\b", endereco))


def endereco_do_osm(a: dict) -> Optional[str]:
    """Monta 'Rua Vergueiro, 1000 – Liberdade, São Paulo' com os campos de endereço do OpenStreetMap."""
    rua = a.get("road") or a.get("pedestrian") or a.get("footway")
    if not rua:
        return None
    texto = rua + (f", {a['house_number']}" if a.get("house_number") else "")
    bairro = a.get("suburb") or a.get("neighbourhood") or a.get("quarter")
    cidade = a.get("city") or a.get("town") or a.get("village") or a.get("municipality")
    lugar = ", ".join(x for x in (bairro, cidade) if x)
    return texto + (f" – {lugar}" if lugar else "")


class Recursos:
    def __init__(self, user_agent: str, timeout: int = 20, google_chave: str = ""):
        self.user_agent = user_agent
        self.timeout = timeout
        self.google_chave = google_chave
        self._ultima_nominatim = 0.0
        self._overpass_que_funcionou: Optional[str] = None

    def _get(self, api: str, url: str, **kwargs) -> requests.Response:
        try:
            resposta = requests.get(url, headers={"User-Agent": self.user_agent}, timeout=self.timeout, **kwargs)
        except requests.RequestException as erro:
            raise ErroAPI(api, f"sem resposta ({erro.__class__.__name__})") from erro
        return resposta

    def _esperar_nominatim(self) -> None:
        espera = 1.1 - (time.monotonic() - self._ultima_nominatim)
        if espera > 0:
            time.sleep(espera)  # política do Nominatim: no máximo 1 consulta por segundo
        self._ultima_nominatim = time.monotonic()

    # --- CEP -> endereço ---------------------------------------------------
    def consultar_cep(self, cep: str) -> dict:
        """Endereço do CEP pelo ViaCEP. Lança CepInvalido se o CEP não existir."""
        limpo = limpar_cep(cep)
        if not limpo:
            raise CepInvalido(cep)
        resposta = self._get("ViaCEP", URL_VIACEP.format(cep=limpo))
        if resposta.status_code == 400:
            raise CepInvalido(cep)
        if resposta.status_code != 200:
            raise ErroAPI("ViaCEP", f"erro {resposta.status_code}")
        dados = resposta.json()
        if str(dados.get("erro", "")).lower() == "true":
            raise CepInvalido(cep)
        return {
            "cep": fmt_cep(limpo),
            "logradouro": dados.get("logradouro", ""),
            "bairro": dados.get("bairro", ""),
            "cidade": dados.get("localidade", ""),
            "uf": dados.get("uf", ""),
            "ibge": dados.get("ibge", ""),
            "numero_aprox": numero_aproximado(dados.get("complemento")),
        }

    # --- endereço -> coordenadas ------------------------------------------
    def geocodificar(self, endereco: dict) -> Optional[tuple[float, float, str]]:
        """Coordenadas do endereço pelo Nominatim e, se ele falhar, pela BrasilAPI. A ordem vai do mais exato para o
        menos: a rua com o número; o CEP (o mapa guarda o centro do trecho que o CEP cobre); e só então a rua
        inteira, que numa avenida comprida pode cair a mais de 1 km da casa."""
        estado = ESTADOS.get(endereco.get("uf", ""), endereco.get("uf", ""))
        consultas: list[tuple[dict, bool]] = []      # (parâmetros, aceita cair no meio da rua?)
        numero = numero_para_mapa(endereco.get("numero")) or str(endereco.get("numero_aprox") or "")
        if endereco.get("logradouro") and numero:
            consultas.append(({"q": f"{endereco['logradouro']} {numero}, {endereco.get('cidade', '')}, {estado}, "
                                    f"Brasil"}, False))
        cep = limpar_cep(endereco.get("cep", "")) or ""
        if cep:
            consultas.append(({"postalcode": cep, "country": "Brasil"}, True))
        if endereco.get("logradouro"):
            consultas.append(({"street": endereco["logradouro"], "city": endereco.get("cidade", ""), "state": estado,
                               "country": "Brasil"}, True))
            consultas.append(({"q": f"{endereco['logradouro']}, {endereco.get('bairro', '')}, "
                                    f"{endereco.get('cidade', '')}, {estado}, Brasil"}, True))
        for parametros, aceita_rua in consultas:
            self._esperar_nominatim()
            try:
                resposta = self._get("Nominatim", URL_NOMINATIM, params={**parametros, "format": "jsonv2", "limit": 1})
            except ErroAPI:
                break
            if resposta.status_code == 200:
                achados = resposta.json()
                if achados and (aceita_rua or achados[0].get("category") != "highway"):
                    return float(achados[0]["lat"]), float(achados[0]["lon"]), "Nominatim (OpenStreetMap)"
        try:
            resposta = self._get("BrasilAPI", URL_BRASILAPI.format(cep=limpar_cep(endereco.get("cep", ""))))
            if resposta.status_code == 200:
                coords = (resposta.json().get("location") or {}).get("coordinates") or {}
                if coords.get("latitude") and coords.get("longitude"):
                    return float(coords["latitude"]), float(coords["longitude"]), "BrasilAPI"
        except ErroAPI:
            pass
        return None

    # --- ponto no mapa -> endereço (para os lugares que vêm sem número) ----------
    def endereco_reverso(self, lat: float, lon: float) -> Optional[str]:
        self._esperar_nominatim()
        resposta = self._get("Nominatim", URL_NOMINATIM_REVERSO, params={
            "lat": f"{lat:.6f}", "lon": f"{lon:.6f}", "format": "jsonv2", "zoom": 18, "addressdetails": 1,
            "accept-language": "pt-BR"})
        if resposta.status_code != 200:
            return None
        return endereco_do_osm((resposta.json() or {}).get("address") or {})

    def completar_enderecos(self, locais: list[Local], maximo: int = 3) -> int:
        """Completa o endereço dos lugares que vieram sem número (o OpenStreetMap muitas vezes não tem). Se nem
        assim aparecer o número, o link da rota leva até a porta. Devolve quantos endereços melhoraram."""
        melhorou = 0
        for l in locais[:maximo]:
            if tem_numero(l.endereco):
                continue
            try:
                novo = self.endereco_reverso(l.lat, l.lon)
            except ErroAPI:
                break
            if novo and (tem_numero(novo) or not l.endereco):
                # o ponto do mapa pode cair num prédio vizinho (hospital grande tem várias entradas): não é o
                # endereço oficial, então o Laço diz "perto de" e o link da rota leva até a porta
                l.endereco = PERTO_DE + novo
                melhorou += 1
        return melhorou

    # --- horário de quem veio sem (o Photon não traz): pergunta ao OpenStreetMap pelo id ----------
    def completar_horarios(self, locais: list[Local]) -> int:
        """Busca no Nominatim o 'opening_hours' de cada lugar (uma consulta só para todos). Devolve quantos têm horário."""
        ids = [l.osm_id for l in locais if l.osm_id and not l.horario_consultado]
        if not ids:
            return 0
        self._esperar_nominatim()
        resposta = self._get("Nominatim", URL_NOMINATIM_LOOKUP, params={
            "osm_ids": ",".join(ids[:50]), "format": "jsonv2", "extratags": 1})
        if resposta.status_code != 200:
            raise ErroAPI("Nominatim", f"erro {resposta.status_code}")
        horario_de, telefone_de = {}, {}
        for a in resposta.json() or []:
            chave = f"{str(a.get('osm_type', ''))[:1].upper()}{a.get('osm_id', '')}"
            extras = a.get("extratags") or {}
            horario_de[chave] = extras.get("opening_hours")
            telefone_de[chave] = extras.get("phone") or extras.get("contact:phone")
        com_horario = 0
        for l in locais:
            if l.osm_id and not l.horario_consultado:
                l.horario_consultado = True
                l.telefone = l.telefone or telefone_de.get(l.osm_id)
                texto = horario_de.get(l.osm_id)
                if texto:
                    l.horario, l.periodos = texto, horarios.de_osm(texto)
                    l.aberto_24h = horarios.eh_24h(l.periodos)
                    com_horario += l.periodos is not None
        return com_horario

    # --- local citado pela família (ex.: o hospital da consulta) -> coordenadas ----
    def geocodificar_local(self, nome: str, lat: float, lon: float, raio: int = 25000) -> list[tuple[str, float, float, str]]:
        """Lugares com esse nome perto da casa: [(nome, lat, lon, fonte)], do mais perto para o mais longe.
        Quem chama confere se o nome bate (o Laço não chuta endereço). Tenta o Nominatim e depois o Photon."""
        d = raio / 111_000
        caixa = f"{lon - d:.5f},{lat + d:.5f},{lon + d:.5f},{lat - d:.5f}"
        achados: list[tuple[float, str, float, float, str]] = []
        erros = []
        try:
            self._esperar_nominatim()
            resposta = self._get("Nominatim", URL_NOMINATIM, params={
                "q": nome, "format": "jsonv2", "limit": 5, "viewbox": caixa, "bounded": 1, "accept-language": "pt-BR"})
            if resposta.status_code == 200:
                for a in resposta.json() or []:
                    try:
                        plat, plon = float(a["lat"]), float(a["lon"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    nome_achado = a.get("name") or (a.get("display_name") or "").split(",")[0]
                    achados.append((distancia_m(lat, lon, plat, plon), nome_achado, plat, plon,
                                    "Nominatim (OpenStreetMap)"))
            else:
                erros.append(f"Nominatim: erro {resposta.status_code}")
        except ErroAPI as erro:
            erros.append(str(erro))
        if not achados:
            try:
                resposta = self._get("Photon", URL_PHOTON, params={"q": nome, "lat": lat, "lon": lon, "limit": 5})
                if resposta.status_code == 200:
                    for f in (resposta.json() or {}).get("features", []):
                        try:
                            plon, plat = (float(x) for x in f["geometry"]["coordinates"][:2])
                        except (KeyError, TypeError, ValueError):
                            continue
                        dist = distancia_m(lat, lon, plat, plon)
                        if dist <= raio:
                            achados.append((dist, (f.get("properties") or {}).get("name") or "", plat, plon,
                                            "OpenStreetMap (Photon)"))
                else:
                    erros.append(f"Photon: erro {resposta.status_code}")
            except ErroAPI as erro:
                erros.append(str(erro))
        if not achados and len(erros) == 2:
            raise ErroAPI("Mapas", "; ".join(erros))
        return [(n, a, o, f) for _, n, a, o, f in sorted(achados)]

    # --- busca de locais: o caminho completo ------------------------------
    def buscar(self, lat: float, lon: float, tipo: str = "farmacia", raio: int = 1000,
               raio_ampliado: int = 2000, quantos: int = 3, raio_maximo: int = 5000,
               prioridade: Optional[str] = None) -> Busca:
        """Locais mais perto, tentando as fontes uma depois da outra. Lança ErroAPI só se TODAS falharem."""
        tentativas: list[str] = []
        alguma_respondeu = False
        if tipo == "farmacia":
            quantos = max(quantos, ALVO_FARMACIAS)   # guarda mais opções: a lista da hora sai delas, pelo horário
        raio_google = {"farmacia": raio_maximo, "emergencia": 10000}.get(tipo, max(raio_ampliado, 3000))
        if self.google_chave:
            try:
                achados = self._google(lat, lon, tipo, raio_google, prioridade)
                alguma_respondeu = True
                if achados:
                    return Busca(escolher(achados, tipo, quantos, prioridade), raio_maximo, "Google Maps", tentativas)
                tentativas.append("Google Maps: nada encontrado")
            except ErroAPI as erro:
                tentativas.append(str(erro))

        raios = sorted({raio, raio_ampliado, raio_maximo}) if tipo != "emergencia" else [raio_maximo, 10000]
        melhores: list[Local] = []
        for r in raios:
            try:
                elementos = self._overpass(self._consulta_overpass(lat, lon, r, tipo), tentativas)
            except ErroAPI:
                break  # todos os servidores do Overpass falharam: vamos para as outras fontes
            alguma_respondeu = True
            melhores = self._locais_osm(elementos, lat, lon, tipo)
            if len(melhores) >= quantos:
                return Busca(escolher(melhores, tipo, quantos, prioridade), r, "OpenStreetMap (Overpass)", tentativas)
        if melhores:
            return Busca(escolher(melhores, tipo, quantos, prioridade), raios[-1], "OpenStreetMap (Overpass)",
                         tentativas)

        fontes: list[tuple[str, Callable[[], list[Local]]]] = [
            ("OpenStreetMap (Photon)", lambda: self._photon(lat, lon, tipo, raios[-1])),
            ("OpenStreetMap (Nominatim)", lambda: self._nominatim_locais(lat, lon, tipo, raios[-1])),
        ]
        for nome, funcao in fontes:
            try:
                achados = funcao()
            except ErroAPI as erro:
                tentativas.append(str(erro))
                continue
            alguma_respondeu = True
            if achados:
                escolhidos = escolher(achados, tipo, quantos, prioridade)
                if tipo == "farmacia" and any(not l.horario_consultado for l in escolhidos):
                    try:
                        self.completar_horarios(escolhidos)
                    except ErroAPI as erro:
                        tentativas.append(f"horários: {erro}")
                return Busca(escolhidos, raios[-1], nome, tentativas)
            tentativas.append(f"{nome}: nada encontrado")
        if alguma_respondeu:
            return Busca([], raios[-1], "OpenStreetMap", tentativas)
        raise ErroAPI("Mapas", "; ".join(tentativas) or "nenhuma fonte respondeu")

    # --- Overpass -----------------------------------------------------------
    @staticmethod
    def _consulta_overpass(lat: float, lon: float, raio: int, tipo: str) -> str:
        if tipo == "farmacia":
            filtros = ['["amenity"="pharmacy"]', '["healthcare"="pharmacy"]', '["shop"="chemist"]["name"~"drog|farm",i]']
        elif tipo == "emergencia":
            filtros = ['["amenity"="hospital"]', '["healthcare"="hospital"]', '["emergency"="yes"]["amenity"]',
                       '["amenity"="clinic"]["name"~"UPA|Pronto|AMA|24",i]',
                       '["healthcare"="clinic"]["name"~"UPA|Pronto|AMA|24",i]']
        else:
            filtros = ['["amenity"="clinic"]', '["amenity"="hospital"]', '["amenity"="doctors"]',
                       '["healthcare"="centre"]', '["healthcare"="hospital"]']
        partes = "".join(f"nwr{f}(around:{raio},{lat:.6f},{lon:.6f});" for f in filtros)
        return f"[out:json][timeout:25];({partes});out center tags;"

    def _overpass(self, consulta: str, tentativas: list[str]) -> list[dict]:
        """Pergunta a um servidor do Overpass; se ele demorar ou falhar, chama o próximo, sem cancelar o primeiro.

        Na verificação de 30/11/2026, dois dos três servidores passaram de 30 segundos sem responder. Perguntar um
        de cada vez fazia esperar até 1min30; perguntar aos três sempre triplicava o uso dos servidores, que são
        gratuitos e pedem uso moderado. O meio-termo: o próximo só entra se o anterior falhar ou passar de
        ESPERA_PROXIMO_OVERPASS segundos. Quando o primeiro responde rápido, os outros nem são chamados."""
        urls = list(URLS_OVERPASS)
        if self._overpass_que_funcionou in urls:  # quem respondeu da última vez é chamado primeiro
            urls.remove(self._overpass_que_funcionou)
            urls.insert(0, self._overpass_que_funcionou)

        def perguntar(url: str):
            servidor = url.split("/")[2]
            try:
                resposta = requests.post(url, data={"data": consulta},
                                         headers={"User-Agent": self.user_agent}, timeout=self.timeout + 10)
            except requests.RequestException as erro:
                return None, f"Overpass {servidor}: sem resposta ({erro.__class__.__name__})"
            if resposta.status_code != 200:
                return None, f"Overpass {servidor}: erro {resposta.status_code}"
            try:
                return resposta.json().get("elements", []), None
            except ValueError:
                return None, f"Overpass {servidor}: resposta que não é JSON (servidor ocupado)"

        grupo = ThreadPoolExecutor(max_workers=len(urls))
        fila = iter(urls)
        futuros: dict = {}

        def chamar_proximo() -> None:
            url = next(fila, None)
            if url is not None:
                futuros[grupo.submit(perguntar, url)] = url

        try:
            chamar_proximo()
            pendentes = set(futuros)
            while pendentes:
                prontos, pendentes = wait(pendentes, timeout=ESPERA_PROXIMO_OVERPASS, return_when=FIRST_COMPLETED)
                if not prontos:                     # está demorando: chama o próximo e continua esperando os dois
                    antes = set(futuros)
                    chamar_proximo()
                    pendentes |= set(futuros) - antes
                    continue
                for futuro in prontos:
                    elementos, erro = futuro.result()
                    if erro is None:
                        self._overpass_que_funcionou = futuros[futuro]
                        return elementos
                    tentativas.append(erro)
                    antes = set(futuros)
                    chamar_proximo()                # este falhou: o próximo entra na hora
                    pendentes |= set(futuros) - antes
        finally:
            grupo.shutdown(wait=False, cancel_futures=True)
        raise ErroAPI("Overpass (OpenStreetMap)", "nenhum servidor respondeu")

    def _locais_osm(self, elementos: list[dict], lat: float, lon: float, tipo: str) -> list[Local]:
        locais: list[Local] = []
        for el in elementos:
            tags = el.get("tags", {})
            plat = el.get("lat") or (el.get("center") or {}).get("lat")
            plon = el.get("lon") or (el.get("center") or {}).get("lon")
            if plat is None or plon is None:
                continue
            nome = tags.get("name") or tags.get("brand") or ("Farmácia sem nome no mapa" if tipo == "farmacia"
                                                             else "Serviço de saúde sem nome no mapa")
            horario = tags.get("opening_hours")
            rua, numero = tags.get("addr:street"), tags.get("addr:housenumber")
            especialidades = []
            if re.search(PADRAO_CARDIO, normalizar(nome + " " + tags.get("healthcare:speciality", ""))):
                especialidades.append("cardiologia")
            if tags.get("emergency") == "yes":
                especialidades.append("pronto-socorro")
            locais.append(Local(
                nome=nome, categoria=categoria_de(nome, tipo, tags),
                distancia_m=int(distancia_m(lat, lon, float(plat), float(plon))),
                endereco=f"{rua}, {numero}" if rua and numero else rua, lat=float(plat), lon=float(plon),
                telefone=tags.get("phone") or tags.get("contact:phone"), horario=horario,
                periodos=horarios.de_osm(horario), horario_consultado=True,
                osm_id=f"{str(el.get('type', 'node'))[:1].upper()}{el.get('id', '')}",
                aberto_24h=horarios.eh_24h(horarios.de_osm(horario)) if horario else None, fonte="OpenStreetMap",
                link=f"https://www.openstreetmap.org/{el.get('type', 'node')}/{el.get('id', '')}",
                especialidades=especialidades,
            ))
        return locais

    # --- Photon (komoot) ----------------------------------------------------
    def _photon(self, lat: float, lon: float, tipo: str, raio: int) -> list[Local]:
        buscas = {
            "farmacia": [("farmácia", "amenity:pharmacy"), ("drogaria", "amenity:pharmacy")],
            "emergencia": [("hospital", "amenity:hospital"), ("UPA", None), ("pronto socorro", None)],
            "saude": [("UBS", None), ("posto de saúde", None), ("hospital", "amenity:hospital")],
        }[tipo]
        locais: list[Local] = []
        algum_ok = False
        ultimo_erro = ""
        for termo, filtro in buscas:
            parametros = {"q": termo, "lat": f"{lat:.6f}", "lon": f"{lon:.6f}", "limit": 20}
            if filtro:
                parametros["osm_tag"] = filtro
            try:
                resposta = self._get("Photon", URL_PHOTON, params=parametros)
            except ErroAPI as erro:
                ultimo_erro = str(erro)
                continue
            if resposta.status_code != 200:
                ultimo_erro = f"Photon: erro {resposta.status_code}"
                continue
            algum_ok = True
            for f in (resposta.json() or {}).get("features", []):
                coords = (f.get("geometry") or {}).get("coordinates") or []
                prop = f.get("properties") or {}
                if len(coords) < 2 or not prop.get("name"):
                    continue
                predio_de_hospital = prop.get("osm_key") == "building" and prop.get("osm_value") == "hospital"
                if tipo != "farmacia" and prop.get("osm_key") not in ("amenity", "healthcare") and not predio_de_hospital:
                    continue
                if tipo != "farmacia" and prop.get("osm_value") in ("dentist", "veterinary", "pharmacy", "optician"):
                    continue     # a busca por nome traz "Pronto Socorro do Dente": dentista não é emergência médica
                plon, plat = float(coords[0]), float(coords[1])
                dist = int(distancia_m(lat, lon, plat, plon))
                if dist > raio:
                    continue
                rua, numero = prop.get("street"), prop.get("housenumber")
                nome = prop["name"]
                especialidades = ["cardiologia"] if re.search(PADRAO_CARDIO, normalizar(nome)) else []
                locais.append(Local(nome=nome, categoria=categoria_de(nome, tipo, {"amenity": prop.get("osm_value")}),
                                    distancia_m=dist, endereco=f"{rua}, {numero}" if rua and numero else rua,
                                    lat=plat, lon=plon, fonte="OpenStreetMap (Photon)", especialidades=especialidades,
                                    osm_id=(f"{prop['osm_type']}{prop['osm_id']}" if prop.get("osm_type")
                                            and prop.get("osm_id") else None)))
        if not algum_ok:
            raise ErroAPI("Photon (OpenStreetMap)", ultimo_erro or "sem resposta")
        return locais

    # --- Nominatim (busca por nome perto da casa) ---------------------------
    def _nominatim_locais(self, lat: float, lon: float, tipo: str, raio: int) -> list[Local]:
        termos = {"farmacia": ["farmácia", "drogaria"], "emergencia": ["hospital", "UPA", "pronto-socorro"],
                  "saude": ["UBS", "posto de saúde", "hospital"]}[tipo]
        d = raio / 111_000
        caixa = f"{lon - d:.5f},{lat + d:.5f},{lon + d:.5f},{lat - d:.5f}"
        locais: list[Local] = []
        algum_ok = False
        for termo in termos:
            self._esperar_nominatim()
            try:
                resposta = self._get("Nominatim", URL_NOMINATIM, params={
                    "q": termo, "format": "jsonv2", "limit": 20, "viewbox": caixa, "bounded": 1,
                    "extratags": 1, "accept-language": "pt-BR"})
            except ErroAPI:
                continue
            if resposta.status_code != 200:
                continue
            algum_ok = True
            for achado in resposta.json() or []:
                try:
                    plat, plon = float(achado["lat"]), float(achado["lon"])
                except (KeyError, TypeError, ValueError):
                    continue
                dist = int(distancia_m(lat, lon, plat, plon))
                nome = achado.get("name") or (achado.get("display_name") or "").split(",")[0]
                if not nome or dist > raio:
                    continue
                extras = achado.get("extratags") or {}
                horario = extras.get("opening_hours")
                locais.append(Local(nome=nome, categoria=categoria_de(nome, tipo, {"amenity": achado.get("type")}),
                                    distancia_m=dist, lat=plat, lon=plon, telefone=extras.get("phone"),
                                    horario=horario, periodos=horarios.de_osm(horario), horario_consultado=True,
                                    osm_id=f"{str(achado.get('osm_type', ''))[:1].upper()}{achado.get('osm_id', '')}",
                                    aberto_24h=horarios.eh_24h(horarios.de_osm(horario)) if horario else None,
                                    fonte="OpenStreetMap (Nominatim)"))
        if not algum_ok:
            raise ErroAPI("Nominatim (OpenStreetMap)", "sem resposta")
        return locais

    # --- Google Maps (opcional) ----------------------------------------------
    CAMPOS_GOOGLE = ("places.displayName,places.formattedAddress,places.location,places.rating,"
                     "places.userRatingCount,places.regularOpeningHours,places.nationalPhoneNumber,"
                     "places.googleMapsUri,places.businessStatus")   # regularOpeningHours traz os períodos

    def _google(self, lat: float, lon: float, tipo: str, raio: int, prioridade: Optional[str] = None) -> list[Local]:
        cabecalho = {"X-Goog-Api-Key": self.google_chave, "X-Goog-FieldMask": self.CAMPOS_GOOGLE,
                     "Content-Type": "application/json"}
        circulo = {"circle": {"center": {"latitude": lat, "longitude": lon}, "radius": float(min(raio, 50000))}}
        pedidos: list[tuple[str, dict]] = []
        if tipo == "farmacia":
            pedidos.append((URL_GOOGLE_PERTO, {"includedTypes": ["pharmacy", "drugstore"], "maxResultCount": 20,
                                               "rankPreference": "DISTANCE", "locationRestriction": circulo,
                                               "languageCode": "pt-BR"}))
            # as 24h podem estar mais longe que as 20 mais perto: uma busca só para elas, num raio maior
            pedidos.append((URL_GOOGLE_TEXTO, {"textQuery": "farmácia 24 horas", "pageSize": 10, "languageCode": "pt-BR",
                                               "regionCode": "BR", "locationBias": {"circle": {
                                                   "center": {"latitude": lat, "longitude": lon},
                                                   "radius": float(RAIO_24H)}}}))
        else:
            consultas = ["UBS posto de saúde"] if tipo == "saude" else ["pronto-socorro 24 horas", "UPA 24 horas"]
            if tipo == "emergencia" and prioridade == "cardiologia":
                consultas.append("pronto-socorro cardiológico 24 horas")
            for consulta in consultas:
                pedidos.append((URL_GOOGLE_TEXTO, {"textQuery": consulta, "pageSize": 10, "locationBias": circulo,
                                                   "languageCode": "pt-BR", "regionCode": "BR"}))
        locais: list[Local] = []
        for url, corpo in pedidos:
            so_24h = tipo == "farmacia" and url == URL_GOOGLE_TEXTO
            try:
                resposta = requests.post(url, json=corpo, headers=cabecalho, timeout=self.timeout)
            except requests.RequestException as erro:
                raise ErroAPI("Google Maps", f"sem resposta ({erro.__class__.__name__})") from erro
            if resposta.status_code in (401, 403):
                raise ErroAPI("Google Maps", "a chave foi recusada (confira a chave e se a Places API está ativa "
                                             "com faturamento no Google Cloud)")
            if resposta.status_code == 429:
                raise ErroAPI("Google Maps", "limite de uso atingido")
            if resposta.status_code != 200:
                raise ErroAPI("Google Maps", f"erro {resposta.status_code}")
            for lugar in (resposta.json() or {}).get("places", []):
                if lugar.get("businessStatus") in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"):
                    continue
                pos = lugar.get("location") or {}
                if "latitude" not in pos or "longitude" not in pos:
                    continue
                dist = int(distancia_m(lat, lon, pos["latitude"], pos["longitude"]))
                if dist > (RAIO_24H if so_24h else raio):
                    continue
                nome = (lugar.get("displayName") or {}).get("text") or "Sem nome"
                horario = lugar.get("regularOpeningHours") or {}
                periodos = horarios.de_google(horario)
                h24 = google_24h(horario) if periodos is None else horarios.eh_24h(periodos)
                if so_24h and not h24:
                    continue
                especialidades = ["cardiologia"] if re.search(PADRAO_CARDIO, normalizar(nome)) else []
                locais.append(Local(
                    nome=nome, categoria=categoria_de(nome, tipo), distancia_m=dist,
                    endereco=lugar.get("formattedAddress"), lat=pos["latitude"], lon=pos["longitude"],
                    telefone=lugar.get("nationalPhoneNumber"),
                    horario="; ".join(horario.get("weekdayDescriptions") or []) or None,
                    periodos=periodos, horario_consultado=True,
                    aberto_24h=h24, nota=lugar.get("rating"), avaliacoes=lugar.get("userRatingCount"),
                    fonte="Google Maps", link=lugar.get("googleMapsUri"), especialidades=especialidades,
                ))
        return locais


def google_24h(horario: dict) -> Optional[bool]:
    """O Google marca 24h com um único período que abre domingo 0h e não fecha."""
    periodos = horario.get("periods") or []
    if not periodos:
        return None
    if len(periodos) == 1 and "close" not in periodos[0]:
        return True
    descricoes = horario.get("weekdayDescriptions") or []
    if len(descricoes) == 7 and all(re.search(r"24 horas|24 hours|aberto 24", normalizar(d)) for d in descricoes):
        return True
    return False
