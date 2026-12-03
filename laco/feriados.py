"""Feriados nacionais: o Laço sabe quando farmácia, UBS e clínica podem fechar ou atender em horário reduzido.

Fonte: BrasilAPI (https://brasilapi.com.br, sem chave), que devolve os feriados nacionais do ano.
Sem internet, o Python calcula os nacionais sozinho: os de data fixa e a Sexta-feira Santa (pela data da Páscoa).
Feriados estaduais e municipais não entram (variam de cidade para cidade): o Laço só fala dos nacionais.

Onde o Laço usa:
- lembrete de compra: "domingo, 15/11, é feriado: compre antes";
- véspera de consulta marcada num feriado: "confirme se a clínica atende";
- a semana de domingo e o contexto que a IA recebe para responder.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

import requests

from .modelos import Estado, Feriado
from .recursos import ErroAPI
from .texto import fmt_data, normalizar

URL_BRASILAPI = "https://brasilapi.com.br/api/feriados/v1/{ano}"

FIXOS = {
    (1, 1): "Confraternização Universal",
    (4, 21): "Tiradentes",
    (5, 1): "Dia do Trabalho",
    (9, 7): "Independência do Brasil",
    (10, 12): "Nossa Senhora Aparecida",
    (11, 2): "Finados",
    (11, 15): "Proclamação da República",
    (11, 20): "Dia Nacional de Zumbi e da Consciência Negra",
    (12, 25): "Natal",
}


def pascoa(ano: int) -> date:
    """Domingo de Páscoa (algoritmo de Meeus/Jones/Butcher, calendário gregoriano)."""
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return date(ano, mes, dia)


def calcular(ano: int) -> list[Feriado]:
    """Os feriados nacionais do ano, calculados pelo Python (plano B, sem internet)."""
    lista = [Feriado(data=date(ano, m, d), nome=nome) for (m, d), nome in FIXOS.items()]
    lista.append(Feriado(data=pascoa(ano) - timedelta(days=2), nome="Sexta-feira Santa"))
    return sorted(lista, key=lambda f: f.data)


def conferir(f: Feriado) -> Optional[Feriado]:
    """Confere o que veio da BrasilAPI com o calendário oficial (portaria anual do governo federal).

    A BrasilAPI marca tudo como feriado nacional, mas Carnaval e Corpus Christi são ponto facultativo e o Domingo de
    Páscoa não é feriado. O Laço mantém os dois primeiros (UBS e clínicas costumam fechar), com o nome certo, e
    descarta a Páscoa."""
    if f.data in {o.data for o in calcular(f.data.year)}:
        return Feriado(data=f.data, nome=f.nome)
    nome = normalizar(f.nome)
    if "carnaval" in nome or "corpus" in nome:
        return Feriado(data=f.data, nome=f.nome, facultativo=True)
    if "pascoa" in nome:
        return None
    return f


def conferidos(lista: list[Feriado]) -> list[Feriado]:
    return sorted((c for c in map(conferir, lista) if c is not None), key=lambda f: f.data)


def palavra(f: Feriado) -> str:
    return "ponto facultativo" if f.facultativo else "feriado"


def rotulo(f: Feriado) -> str:
    """'Natal' ou 'Carnaval, ponto facultativo' (para listas e para o painel)."""
    return f"{f.nome}, ponto facultativo" if f.facultativo else f.nome


def buscar(ano: int, user_agent: str, timeout: int = 15) -> list[Feriado]:
    """Os feriados nacionais do ano pela BrasilAPI."""
    try:
        resposta = requests.get(URL_BRASILAPI.format(ano=ano), headers={"User-Agent": user_agent}, timeout=timeout)
    except requests.RequestException as erro:
        raise ErroAPI("BrasilAPI (feriados)", f"sem resposta ({erro.__class__.__name__})") from erro
    if resposta.status_code != 200:
        raise ErroAPI("BrasilAPI (feriados)", f"erro {resposta.status_code}")
    try:
        dados = resposta.json()
        lista = [Feriado(data=date.fromisoformat(f["date"][:10]), nome=str(f["name"]).strip())
                 for f in dados if str(f.get("type", "national")) == "national"]
    except (ValueError, KeyError, TypeError, AttributeError) as erro:
        raise ErroAPI("BrasilAPI (feriados)", "resposta em formato inesperado") from erro
    if not lista:
        raise ErroAPI("BrasilAPI (feriados)", "nenhum feriado na resposta")
    return conferidos(lista)


def do_ano(estado: Estado, ano: int) -> list[Feriado]:
    """Os feriados guardados (BrasilAPI) ou, se ainda não vieram, os calculados pelo Python."""
    guardados = [f for f in estado.feriados if f.data.year == ano]
    return conferidos(guardados) or calcular(ano)     # conferidos: vale também para o que já estava guardado


def entre(estado: Estado, inicio: date, fim: date) -> list[Feriado]:
    anos = range(inicio.year, fim.year + 1)
    return [f for ano in anos for f in do_ano(estado, ano) if inicio <= f.data <= fim]


def no_dia(estado: Estado, dia: date) -> Optional[Feriado]:
    return next(iter(entre(estado, dia, dia)), None)


def fonte(estado: Estado) -> str:
    return estado.feriados_fonte or "calculados pelo Python (sem internet)"


def texto(f: Feriado, hoje: date) -> str:
    """'domingo, 15/11, é feriado (Proclamação da República)' ou 'amanhã (15/11) é feriado (...)'."""
    quando = fmt_data(f.data, hoje)
    virgula = "" if quando.startswith(("hoje", "amanhã")) else ","
    return f"{quando}{virgula} é {palavra(f)} ({f.nome})"


def aviso_compra(estado: Estado, hoje: date, prazo: date) -> str:
    """Feriado entre hoje e o prazo da compra: farmácias e UBS podem atender em horário reduzido."""
    proximos = entre(estado, hoje, prazo)
    if not proximos:
        return ""
    f = proximos[0]
    return (f"📌 {texto(f, hoje)[:1].upper()}{texto(f, hoje)[1:]}: muitas farmácias e a UBS abrem em horário "
            f"reduzido. Melhor não deixar para esse dia.")
