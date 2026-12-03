"""Datas e horas calculadas pelo Python, não pela IA.

A IA copia como a pessoa falou ("quinta, dia 26", "às duas da tarde").
Aqui o Python transforma isso em data e hora de verdade e confere:
a data existe? já passou? "quinta" e "dia 26" combinam?
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, time, timedelta
from typing import Optional

from .texto import DIAS_SEMANA, normalizar

DIAS = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}
MESES = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7,
    "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}
NUMEROS = {
    "uma": 1, "um": 1, "duas": 2, "dois": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
    "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12,
}


@dataclass
class DataResolvida:
    data: Optional[date]
    problema: Optional[str] = None   # quando houver, vira pergunta para a pessoa


@dataclass
class HoraResolvida:
    hora: Optional[time]
    suposicao: Optional[str] = None  # ex.: "entendi como duas da tarde"


def _criar_data(ano: int, mes: int, dia: int) -> Optional[date]:
    try:
        return date(ano, mes, dia)
    except ValueError:
        return None


def _fmt(d: date) -> str:
    return f"{d.day:02d}/{d.month:02d}"


def resolver_data(texto: Optional[str], hoje: date) -> DataResolvida:
    """Transforma 'quinta, dia 26', 'amanhã', '26/11' etc. em uma data."""
    t = normalizar(texto)
    if not t:
        return DataResolvida(None)

    if "depois de amanha" in t:
        return DataResolvida(hoje + timedelta(days=2))
    if "amanha" in t:
        return DataResolvida(hoje + timedelta(days=1))
    if re.search(r"\bhoje\b", t):
        return DataResolvida(hoje)

    candidata: Optional[date] = None

    # 26/11 ou 26/11/2026
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
    if m:
        dia, mes = int(m.group(1)), int(m.group(2))
        if m.group(3):
            ano = int(m.group(3))
            ano = ano + 2000 if ano < 100 else ano
            candidata = _criar_data(ano, mes, dia)
            if candidata is None:
                return DataResolvida(None, f"A data {dia:02d}/{mes:02d}/{ano} não existe. Qual é a data certa?")
            if candidata < hoje:
                return DataResolvida(None, f"A data {_fmt(candidata)} já passou. Qual é a data certa?")
        else:
            candidata = _criar_data(hoje.year, mes, dia)
            if candidata is None:
                return DataResolvida(None, f"A data {dia:02d}/{mes:02d} não existe. Qual é a data certa?")
            if candidata < hoje:
                if (hoje - candidata).days <= 60:
                    return DataResolvida(None, f"O dia {_fmt(candidata)} já passou. Qual é a data certa?")
                candidata = _criar_data(hoje.year + 1, mes, dia)
    else:
        # "dia 26", "dia 26 de novembro" ou "26 de novembro"
        m = (re.search(r"\bdia (\d{1,2})(?: de ([a-z]+))?", t)
             or re.search(r"\b(\d{1,2}) de (" + "|".join(MESES) + r")\b", t))
        if m:
            dia = int(m.group(1))
            mes_nome = m.group(2)
            if mes_nome in MESES:
                mes = MESES[mes_nome]
                candidata = _criar_data(hoje.year, mes, dia)
                if candidata is not None and candidata < hoje:
                    candidata = _criar_data(hoje.year + 1, mes, dia)
            else:
                ano, mes = hoje.year, hoje.month
                if dia < hoje.day:  # "dia 5" dito no dia 7 = mês que vem
                    mes += 1
                    if mes == 13:
                        ano, mes = ano + 1, 1
                candidata = _criar_data(ano, mes, dia)
            if candidata is None:
                return DataResolvida(None, f"Não existe dia {dia} nesse mês. Qual é a data certa?")

    # dia da semana ("quinta", "quinta-feira", "sábado que vem")
    m = re.search(r"\b(segunda|terca|quarta|quinta|sexta|sabado|domingo)\b", t)
    dia_semana = DIAS[m.group(1)] if m else None

    if candidata is not None and dia_semana is not None:
        if candidata.weekday() != dia_semana:
            return DataResolvida(
                None,
                f"O dia {_fmt(candidata)} cai numa {DIAS_SEMANA[candidata.weekday()]}, "
                f"não numa {DIAS_SEMANA[dia_semana]}. Qual é a data certa?",
            )
        return DataResolvida(candidata)
    if candidata is not None:
        return DataResolvida(candidata)
    if dia_semana is not None:
        dias_ate = (dia_semana - hoje.weekday()) % 7
        if dias_ate == 0:
            dias_ate = 7  # "quinta" dito numa quinta = a próxima quinta
        return DataResolvida(hoje + timedelta(days=dias_ate))
    if "semana que vem" in t or "proxima semana" in t:
        return DataResolvida(None, "Em que dia da semana que vem?")
    if "mes que vem" in t or "proximo mes" in t:
        return DataResolvida(None, "Em que dia do mês que vem?")
    return DataResolvida(None)


def resolver_hora(texto: Optional[str]) -> HoraResolvida:
    """Transforma 'às duas da tarde', '14h', '14:30', 'meio-dia' em horário."""
    t = normalizar(texto)
    if not t:
        return HoraResolvida(None)

    if re.search(r"\bmeio[ -]?dia\b", t):
        return HoraResolvida(time(12, 30) if "e meia" in t else time(12, 0))
    if re.search(r"\bmeia[ -]?noite\b", t):
        return HoraResolvida(time(0, 30) if "e meia" in t else time(0, 0))

    hora: Optional[int] = None
    minuto = 0
    veio_de_palavra = False

    m = re.search(r"\b(\d{1,2})\s*(?::|h)\s*(\d{2})\b", t)
    if m:
        hora, minuto = int(m.group(1)), int(m.group(2))
    else:
        m = re.search(r"\b(\d{1,2})\s*(?:h|hs|horas?)\b", t) or re.search(r"\b(?:as|a)\s+(\d{1,2})\b", t)
        if m:
            hora = int(m.group(1))
        else:
            nomes = "|".join(NUMEROS)
            sem_um = "|".join(n for n in NUMEROS if n not in ("um", "uma"))
            m = (re.search(rf"\b(?:as|a)\s+({sem_um})\b", t)
                 # "a uma" só vale como hora se vier "hora", "da tarde" etc. depois (não "a uma consulta")
                 or re.search(r"\ba\s+(uma)\b(?=\s*(?:hora|da |e meia|$|[.,;!?]))", t)
                 or re.search(rf"\b({nomes})\s+(?:horas?|da manha|da tarde|da noite|da madrugada)\b", t))
            if m:
                hora = NUMEROS[m.group(1)]
                veio_de_palavra = True
    if hora is None:
        return HoraResolvida(None)

    if minuto == 0:
        if re.search(r"\be meia\b", t):
            minuto = 30
        elif re.search(r"\be quinze\b", t):
            minuto = 15
        elif re.search(r"\be quarenta e cinco\b", t):
            minuto = 45

    suposicao = None
    if "da tarde" in t or "da noite" in t:
        if hora < 12:
            hora += 12
    elif "da manha" in t or "da madrugada" in t:
        if hora == 12:
            hora = 0
    elif 1 <= hora <= 6 and (veio_de_palavra or minuto in (0, 30)) and not re.search(r"\b0\d", t):
        # "às duas" sem dizer o período: para compromissos, quase sempre é de tarde
        hora += 12
        suposicao = f"entendi como {hora - 12} da tarde"

    if not (0 <= hora <= 23 and 0 <= minuto <= 59):
        return HoraResolvida(None)
    return HoraResolvida(time(hora, minuto), suposicao)


def data_iso_valida(texto: Optional[str], hoje: date) -> Optional[date]:
    """Confere o palpite de data da IA (AAAA-MM-DD): formato certo e não está no passado."""
    if not texto:
        return None
    m = re.fullmatch(r"\s*(\d{4})-(\d{2})-(\d{2})\s*", texto)
    if not m:
        return None
    d = _criar_data(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if d is None or d < hoje or (d - hoje).days > 400:
        return None
    return d


def hora_valida(texto: Optional[str]) -> Optional[time]:
    """Confere o palpite de hora da IA (HH:MM)."""
    if not texto:
        return None
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", texto)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 23 and 0 <= mi <= 59:
        return time(h, mi)
    return None
