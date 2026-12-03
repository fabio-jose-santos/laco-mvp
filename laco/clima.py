"""Clima: previsão do tempo, índice UV e qualidade do ar para a casa do idoso (Open-Meteo) e as regras de alerta.

A Open-Meteo (https://open-meteo.com) não pede chave e é gratuita para uso
não comercial. A regra de calor e frio é uma conta do Python sobre a
sensação térmica. Os limites são nossos (ajustáveis no .env), não oficiais.

Índice UV (escala da OMS): 0-2 baixo, 3-5 moderado, 6-7 alto, 8-10 muito alto, 11+ extremo.
Qualidade do ar (índice americano, US AQI): até 50 boa, até 100 moderada, até 150 ruim para grupos sensíveis (os
idosos estão nesse grupo), até 200 ruim, até 300 muito ruim, acima disso péssima.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

import requests

from .config import Config
from .modelos import TZ, DiaClima, QualidadeAr
from .recursos import ErroAPI

URL_OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
URL_QUALIDADE_AR = "https://air-quality-api.open-meteo.com/v1/air-quality"

UV_MUITO_ALTO = 8
AR_RUIM_PARA_IDOSOS = 101          # a partir daqui, o ar já faz mal para grupos sensíveis (idosos)
AR_VALE_POR = timedelta(hours=6)   # medição mais velha que isso não é usada para decidir nada


def texto_uv(uv: Optional[float]) -> str:
    if uv is None:
        return ""
    v = round(uv)   # a faixa sai do número que a pessoa vê: 5,9 aparece como 6, e 6 já é "alto"
    nivel = ("baixo" if v < 3 else "moderado" if v < 6 else "alto" if v < 8 else "muito alto" if v < 11
             else "extremo")
    return f"índice UV {v} ({nivel})"


def uv_alto(dia: Optional[DiaClima]) -> bool:
    return bool(dia and dia.uv_max is not None and round(dia.uv_max) >= UV_MUITO_ALTO)


def texto_ar(indice: Optional[int]) -> str:
    if indice is None:
        return ""
    nivel = ("boa" if indice <= 50 else "moderada" if indice <= 100 else "ruim para idosos e grupos sensíveis"
             if indice <= 150 else "ruim" if indice <= 200 else "muito ruim" if indice <= 300 else "péssima")
    return f"qualidade do ar {nivel} (índice {indice})"


def ar_ruim(ar: Optional[QualidadeAr], agora: datetime) -> bool:
    """O ar está ruim para a pessoa idosa agora (medição recente)?"""
    return bool(ar and ar.indice >= AR_RUIM_PARA_IDOSOS and abs(agora - ar.quando) <= AR_VALE_POR)


def buscar_qualidade_ar(lat: float, lon: float, user_agent: str, timeout: int = 20) -> QualidadeAr:
    """Qualidade do ar agora (Open-Meteo Air Quality, sem chave)."""
    try:
        resposta = requests.get(URL_QUALIDADE_AR, params={
            "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "current": "us_aqi", "timezone": "America/Sao_Paulo",
        }, headers={"User-Agent": user_agent}, timeout=timeout)
    except requests.RequestException as erro:
        raise ErroAPI("Open-Meteo Air Quality", f"sem resposta ({erro.__class__.__name__})") from erro
    if resposta.status_code != 200:
        raise ErroAPI("Open-Meteo Air Quality", f"erro {resposta.status_code}")
    atual = resposta.json().get("current") or {}
    indice = atual.get("us_aqi")
    if indice is None:
        raise ErroAPI("Open-Meteo Air Quality", "sem o índice na resposta")
    try:   # a hora vem no fuso pedido (America/Sao_Paulo), sem o fuso escrito
        quando = datetime.fromisoformat(str(atual.get("time", ""))).replace(tzinfo=TZ)
    except ValueError:
        quando = datetime.now(TZ)
    return QualidadeAr(indice=round(float(indice)), quando=quando.replace(microsecond=0))


def buscar_previsao(lat: float, lon: float, user_agent: str, dias: int = 3, timeout: int = 20) -> list[DiaClima]:
    try:
        resposta = requests.get(URL_OPEN_METEO, params={
            "latitude": f"{lat:.4f}",
            "longitude": f"{lon:.4f}",
            "daily": "temperature_2m_max,temperature_2m_min,apparent_temperature_max,apparent_temperature_min,"
                     "uv_index_max",
            "timezone": "America/Sao_Paulo",
            "forecast_days": dias,
        }, headers={"User-Agent": user_agent}, timeout=timeout)
    except requests.RequestException as erro:
        raise ErroAPI("Open-Meteo", f"sem resposta ({erro.__class__.__name__})") from erro
    if resposta.status_code != 200:
        raise ErroAPI("Open-Meteo", f"erro {resposta.status_code}")
    diario = resposta.json().get("daily") or {}
    datas = diario.get("time") or []

    def valor(chave: str, i: int) -> Optional[float]:
        lista = diario.get(chave) or []
        return lista[i] if i < len(lista) else None

    return [
        DiaClima(
            data=date.fromisoformat(d),
            temp_max=valor("temperature_2m_max", i),
            temp_min=valor("temperature_2m_min", i),
            sensacao_max=valor("apparent_temperature_max", i),
            sensacao_min=valor("apparent_temperature_min", i),
            uv_max=valor("uv_index_max", i),
        )
        for i, d in enumerate(datas)
    ]


def avaliar(dia: DiaClima, config: Config) -> list[str]:
    """Alertas simples para o idoso, a partir da sensação térmica do dia."""
    alertas: list[str] = []
    smax, smin = dia.sensacao_max, dia.sensacao_min
    if smax is not None:
        if smax >= config.limite_calor_forte:
            alertas.append(
                f"calor forte, com sensação de até {round(smax)} °C: beba água várias vezes, mesmo sem sede, "
                f"fique em lugar fresco e evite o sol entre 10h e 16h"
            )
        elif smax >= config.limite_calor:
            alertas.append(
                f"calor, com sensação de até {round(smax)} °C: beba água mesmo sem sede e evite o sol entre 10h e 16h"
            )
    if smin is not None and smin <= config.limite_frio:
        alertas.append(f"frio, com sensação de {round(smin)} °C: use agasalho e mantenha os pés aquecidos")
    return alertas


def previsao_com_alertas(lat: float, lon: float, config: Config) -> list[DiaClima]:
    dias = buscar_previsao(lat, lon, config.user_agent)
    for dia in dias:
        dia.alertas = avaliar(dia, config)
    return dias
