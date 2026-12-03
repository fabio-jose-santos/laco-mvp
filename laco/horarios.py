"""Horário de funcionamento: a farmácia está aberta agora? É 24h? Fecha a que horas?

O horário chega de duas fontes, em formatos diferentes, e o Python converte os dois para o mesmo jeito:
- Google Maps (com a chave GOOGLE_MAPS_API_KEY): a lista de períodos da semana;
- OpenStreetMap: o texto da etiqueta "opening_hours" (ex.: "Mo-Fr 07:30-22:00; Sa 09:00-12:00").

Por dentro, cada período é um par de minutos da semana (segunda 0h = 0, domingo 23h59 = 10079). Assim, um horário que
passa da meia-noite ("18:00-02:00") ou do domingo para a segunda continua sendo um período só.

Quando o texto do mapa tem algo que o Python não entende (mês, feriado com horário próprio, etc.), o horário fica como
"não confirmado": o Laço prefere dizer que não sabe a mandar a família a uma farmácia fechada.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

SEMANA = 7 * 24 * 60
DIAS_OSM = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
NOMES_DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]

Periodos = list[list[int]]   # [[início, fim], ...] em minutos da semana (lista de listas: guarda bem em JSON)


# --- conversões -----------------------------------------------------------------------------------------------------
def de_google(horario: Optional[dict]) -> Optional[Periodos]:
    """Períodos do Google ('day' 0 = domingo). Um período que abre e não fecha é 24h."""
    periodos = (horario or {}).get("periods") or []
    if not periodos:
        return None
    if len(periodos) == 1 and "close" not in periodos[0]:
        return [[0, SEMANA]]
    saida: Periodos = []
    for p in periodos:
        abre, fecha = p.get("open"), p.get("close")
        if not abre or not fecha:
            return None
        inicio = _minuto_google(abre)
        fim = _minuto_google(fecha)
        if fim <= inicio:
            fim += SEMANA
        saida.append([inicio, fim])
    return juntar(saida)


def _minuto_google(ponto: dict) -> int:
    dia = (int(ponto.get("day", 0)) + 6) % 7          # Google: 0 = domingo; aqui: 0 = segunda
    return dia * 1440 + int(ponto.get("hour", 0)) * 60 + int(ponto.get("minute", 0))


def de_osm(texto: Optional[str]) -> Optional[Periodos]:
    """Converte o 'opening_hours' do OpenStreetMap. Devolve None se houver qualquer parte que não dê para entender."""
    if not texto or not texto.strip():
        return None
    t = texto.strip()
    if t in ("24/7", "Mo-Su 00:00-24:00", "00:00-24:00"):
        return [[0, SEMANA]]
    # erro comum no mapa: regras separadas por vírgula ("Mo-Fr 08:00-18:00, Sa 08:00-12:00")
    t = re.sub(r",\s*(?=(?:Mo|Tu|We|Th|Fr|Sa|Su|PH)\b)", "; ", t)
    por_dia: dict[int, list[tuple[int, int]]] = {}
    for regra in (r.strip() for r in t.split(";")):
        if not regra:
            continue
        achado = re.fullmatch(r"((?:(?:Mo|Tu|We|Th|Fr|Sa|Su|PH)(?:-(?:Mo|Tu|We|Th|Fr|Sa|Su))?,?\s*)+)?\s*(.*)", regra)
        if not achado:
            return None
        dias_txt, resto = (achado.group(1) or "").strip(), achado.group(2).strip()
        dias = _dias(dias_txt) if dias_txt else list(range(7))
        if dias is None:
            return None
        so_feriado = dias_txt and not dias                 # "PH off": o Laço não usa (feriado é outro assunto)
        if so_feriado:
            continue
        if resto in ("off", "closed"):
            for d in dias:
                por_dia[d] = []
            continue
        faixas = _faixas(resto)
        if faixas is None:
            return None
        for d in dias:                                     # regra que vem depois vale mais (como no OpenStreetMap)
            por_dia[d] = faixas
    if not por_dia:
        return None
    saida: Periodos = []
    for d, faixas in por_dia.items():
        for inicio, fim in faixas:
            saida.append([d * 1440 + inicio, d * 1440 + fim])
    return juntar(saida) if saida else []


def _dias(texto: str) -> Optional[list[int]]:
    dias: list[int] = []
    for parte in re.split(r"\s*,\s*", texto.strip(" ,")):
        if not parte or parte == "PH":
            continue
        if "-" in parte:
            a, b = parte.split("-", 1)
            if a not in DIAS_OSM or b not in DIAS_OSM:
                return None
            i, j = DIAS_OSM.index(a), DIAS_OSM.index(b)
            dias.extend(range(i, j + 1) if i <= j else list(range(i, 7)) + list(range(0, j + 1)))
        elif parte in DIAS_OSM:
            dias.append(DIAS_OSM.index(parte))
        else:
            return None
    return sorted(set(dias))


def _faixas(texto: str) -> Optional[list[tuple[int, int]]]:
    faixas = []
    for parte in re.split(r"\s*,\s*", texto):
        m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\+?", parte)
        if not m:
            return None
        h1, m1, h2, m2 = (int(x) for x in m.groups())
        if h1 > 24 or h2 > 48 or m1 > 59 or m2 > 59:
            return None
        inicio, fim = h1 * 60 + m1, h2 * 60 + m2
        if fim <= inicio:                                  # passa da meia-noite
            fim += 1440
        faixas.append((inicio, fim))
    return faixas


def juntar(periodos: Periodos) -> Periodos:
    """Junta períodos que se encostam (ex.: 'todo dia 00:00-24:00' vira a semana inteira)."""
    ordem = sorted([list(p) for p in periodos])
    saida: Periodos = []
    for inicio, fim in ordem:
        if saida and inicio <= saida[-1][1]:
            saida[-1][1] = max(saida[-1][1], fim)
        else:
            saida.append([inicio, fim])
    if len(saida) > 1 and saida[-1][1] >= SEMANA + saida[0][0]:     # domingo à noite emenda na segunda
        saida[0] = [saida[-1][0] - SEMANA, max(saida[0][1], saida[-1][1] - SEMANA)]
        saida.pop()
    return saida


# --- consultas ------------------------------------------------------------------------------------------------------
def eh_24h(periodos: Optional[Periodos]) -> Optional[bool]:
    if periodos is None:
        return None
    return any(fim - inicio >= SEMANA for inicio, fim in periodos)


def minuto_da_semana(quando: datetime) -> int:
    return quando.weekday() * 1440 + quando.hour * 60 + quando.minute


def _contem(inicio: int, fim: int, t: int) -> bool:
    return any(inicio <= x < fim for x in (t, t + SEMANA, t - SEMANA))


def aberto(periodos: Optional[Periodos], quando: datetime) -> Optional[bool]:
    """True/False se o horário é conhecido; None se não é."""
    if periodos is None:
        return None
    t = minuto_da_semana(quando)
    return any(_contem(i, f, t) for i, f in periodos)


def fmt_minuto(m: int) -> str:
    h, mi = divmod(m % 1440, 60)
    return f"{h}h{mi:02d}" if mi else f"{h}h"


def fecha_em(periodos: Periodos, quando: datetime) -> Optional[int]:
    """Minutos até fechar (se estiver aberta agora)."""
    t = minuto_da_semana(quando)
    for i, f in periodos:
        for base in (t, t + SEMANA, t - SEMANA):
            if i <= base < f:
                return f - base
    return None


def abre_em(periodos: Periodos, quando: datetime) -> Optional[int]:
    """Minutos até abrir de novo (se estiver fechada agora)."""
    t = minuto_da_semana(quando)
    candidatos = [(i - t) % SEMANA for i, _ in periodos]
    return min(candidatos) if candidatos else None


def _quando(minutos_ate: int, quando: datetime) -> str:
    """'às 22h', 'amanhã às 7h30', 'segunda às 8h' a partir de agora."""
    alvo = minuto_da_semana(quando) + minutos_ate
    hora = fmt_minuto(alvo)
    dias = alvo // 1440 - minuto_da_semana(quando) // 1440
    if dias <= 0:
        return f"às {hora}"
    if dias == 1:
        return f"amanhã às {hora}"
    return f"{NOMES_DIAS[(alvo // 1440) % 7]} às {hora}"


def situacao(periodos: Optional[Periodos], quando: datetime) -> tuple[str, str]:
    """('24h' | 'aberta' | 'fechada' | 'sem_horario', texto curto para a família)."""
    if periodos is None:
        return "sem_horario", "horário não confirmado"
    if eh_24h(periodos):
        return "24h", "24h"
    if aberto(periodos, quando):
        falta = fecha_em(periodos, quando) or 0
        if falta <= 30:
            return "aberta", f"aberta, mas fecha {_quando(falta, quando)} (em {falta} min)"
        return "aberta", f"aberta agora, até {fmt_minuto(minuto_da_semana(quando) + falta)}"
    falta = abre_em(periodos, quando)
    if falta is None:
        return "fechada", "fechada"
    return "fechada", f"fechada agora, abre {_quando(falta, quando)}"
