"""Compras: remédios e itens do dia a dia (fraldas) que estão perto de acabar, e QUANDO comprar.

Estratégia (regras do Python):
- Se o item acaba DEPOIS da próxima saída (consulta ou exame), dá para aproveitar a saída e comprar na volta,
  sem a pessoa idosa precisar sair de novo.
- Se acaba ANTES (ou no dia, antes de voltar), não dá para esperar: comprar até a véspera de acabar
  (muitas farmácias entregam em casa).
- Fralda e outros itens do dia a dia não têm "dose": a conta é pelo uso médio por dia, a partir da última
  contagem ou compra.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Optional

from .modelos import TIPOS_SAIDA, Compra, Estado, Item, Suprimento
from .remedios import fmt_unidades, projecao, texto_projecao
from .texto import fmt_data, normalizar

VOLTA_DA_SAIDA_H = 3     # a compra na volta acontece umas 3 horas depois do horário da consulta


@dataclass
class ItemCompra:
    nome: str
    tipo: str                    # "remedio" ou "suprimento"
    falta_em: datetime           # quando acaba (a primeira dose ou o primeiro dia sem)
    dias: int                    # dias até acabar (0 = falta hoje)
    texto: str                   # a conta, em português
    receita: bool = False        # remédio: levar a receita (o Farmácia Popular pede)


@dataclass
class Estrategia:
    texto: str                   # "comprar até segunda, 09/11" ou "dá para aproveitar a consulta de quinta..."
    prazo: date                  # último dia para comprar sem faltar
    saida: Optional[Item] = None         # saída que dá para aproveitar
    nao_espera: Optional[Item] = None    # saída que vem depois de acabar


# ---------------------------------------------------------------------------
# fraldas e outros itens do dia a dia
# ---------------------------------------------------------------------------
@dataclass
class ContaSuprimento:
    sobra: float                 # quanto há em casa agora (estimado)
    reserva: float               # quanto fica de reserva (1 dia de uso, se nada for dito no .env)
    ultimo_dia: Optional[date]   # último dia coberto sem mexer na reserva (None = já está na reserva)
    falta_em: datetime           # o primeiro dia que já usaria a reserva
    dias: int                    # dias até acabar (0 = hoje já mexe na reserva)

    def __iter__(self):          # compatível com o jeito antigo: sobra, acaba, dias = conta
        return iter((self.sobra, self.falta_em, self.dias))

    def __getitem__(self, i):
        return (self.sobra, self.falta_em, self.dias)[i]


def projecao_suprimento(s: Suprimento, agora: datetime, reserva_dias: float = 1.0) -> Optional[ContaSuprimento]:
    """A conta da fralda (e de outros itens do dia a dia) pelo uso médio por dia, guardando uma reserva.
    A primeira conta usa o estoque do cadastro como contagem feita agora (no relógio da demo)."""
    if s.estoque is None or s.uso_por_dia <= 0:
        return None
    if s.contado_em is None:
        s.contado_em = agora
    sobra = s.estimado(agora)
    reserva = s.uso_por_dia * max(0.0, reserva_dias)
    usaveis = max(0.0, sobra - reserva)
    acaba = agora + timedelta(days=usaveis / s.uso_por_dia)
    # o dia em que acaba só conta como coberto se a fralda dura até a noite
    ultimo = acaba.date() if acaba.hour >= 20 else acaba.date() - timedelta(days=1)
    if ultimo < agora.date():
        ultimo = None
    falta_dia = (ultimo + timedelta(days=1)) if ultimo else agora.date()
    falta_em = datetime.combine(falta_dia, time(0, 0), tzinfo=agora.tzinfo)
    return ContaSuprimento(sobra, reserva, ultimo, falta_em, (falta_dia - agora.date()).days)


def fmt_suprimento(s: Suprimento, quantidade: float) -> str:
    n = math.floor(quantidade + 1e-9)
    return fmt_unidades(n, s.unidade)


def texto_suprimento(s: Suprimento, conta: ContaSuprimento, hoje: date, contagem: bool = False) -> str:
    """'Fralda geriátrica G: sobram cerca de 12 fraldas (uso de 2 por dia). Guardando 2 de reserva, dão até ...'.
    contagem=True (alguém acabou de contar): '6 fraldas em casa (uso de 2 por dia). Guardando ...'."""
    unidades = fmt_suprimento(s, conta.sobra)
    um = math.floor(conta.sobra + 1e-9) == 1
    uso = f"uso de {s.uso_por_dia:g} por dia"
    if math.floor(conta.sobra + 1e-9) <= 0:
        return f"{s.nome}: pelas minhas contas, acabou ({uso})."
    abertura = (f"{unidades} em casa ({uso})" if contagem else
                f"{s.nome}: {'sobra' if um else 'sobram'} cerca de {unidades} ({uso})")
    if conta.ultimo_dia is None:
        return f"{abertura}: {'é' if um else 'são'} só a reserva de segurança. Precisa comprar hoje."
    reserva = fmt_suprimento(s, conta.reserva).split(" ", 1)[0]
    return f"{abertura}. Guardando {reserva} de reserva, {'dá' if um else 'dão'} até {fmt_data(conta.ultimo_dia, hoje)}."


def achar_suprimento(estado: Estado, nome: Optional[str]) -> Optional[Suprimento]:
    alvo = normalizar(nome)
    if not alvo:
        return None
    for s in estado.familia.suprimentos:
        nomes = {normalizar(s.nome), normalizar(s.unidade)}
        for n in nomes:
            if not n:
                continue
            raiz = n.split(" ")[0].rstrip("s")       # "fralda geriatrica g" -> "fralda"
            if alvo in n or n in alvo or (raiz and raiz in alvo):
                return s
    return None


def registrar_compra_suprimento(estado: Estado, s: Suprimento, pacotes: float, por_pacote: int, por: str,
                                agora: datetime) -> float:
    """Soma a compra ao que ainda sobra em casa. Devolve quantas unidades entraram."""
    sobra = s.estimado(agora) if s.contado_em else (s.estoque or 0.0)
    entrou = max(0.0, float(pacotes)) * int(por_pacote)
    s.estoque = (sobra or 0.0) + entrou
    s.contado_em = agora
    s.por_pacote = int(por_pacote)
    estado.compras.append(Compra(quando=agora, remedio=s.nome, caixas=float(pacotes),
                                 unidades_por_caixa=int(por_pacote), por=por))
    return entrou


def registrar_contagem_suprimento(s: Suprimento, quantidade: float, agora: datetime) -> None:
    s.estoque = max(0.0, float(quantidade))
    s.contado_em = agora


# ---------------------------------------------------------------------------
# o que comprar e quando
# ---------------------------------------------------------------------------
def pendentes(estado: Estado, agora: datetime, dias_aviso: int = 3, horizonte: Optional[int] = None) -> list[ItemCompra]:
    """O que precisa comprar logo. horizonte (dias) amplia a lista, para planejar a semana ou uma saída."""
    limite = horizonte if horizonte is not None else dias_aviso
    itens: list[ItemCompra] = []
    for r in estado.familia.remedios:
        proj = projecao(estado, r, agora)
        if proj is not None and proj.falta_em is not None and proj.dias_ate_acabar <= limite:
            itens.append(ItemCompra(r.nome, "remedio", proj.falta_em, proj.dias_ate_acabar,
                                    texto_projecao(proj, agora.date()), receita=True))
    for s in estado.familia.suprimentos:
        conta = projecao_suprimento(s, agora, estado.reserva_dias_suprimento)
        if conta is not None and conta.dias <= limite:
            itens.append(ItemCompra(s.nome, "suprimento", conta.falta_em, conta.dias,
                                    texto_suprimento(s, conta, agora.date())))
    return sorted(itens, key=lambda i: i.falta_em)


def saidas_futuras(estado: Estado, agora: datetime) -> list[Item]:
    futuras = [i for i in estado.itens if i.tipo in TIPOS_SAIDA and i.status not in ("cancelado", "concluido")
               and i.data is not None and i.data >= agora.date()]
    futuras = [i for i in futuras if i.data > agora.date() or i.hora is None or i.hora >= agora.time()]
    return sorted(futuras, key=lambda i: (i.data, i.hora or time(0)))


def proxima_saida(estado: Estado, agora: datetime) -> Optional[Item]:
    futuras = saidas_futuras(estado, agora)
    return futuras[0] if futuras else None


def volta_da_saida(item: Item, tz) -> datetime:
    return datetime.combine(item.data, item.hora or time(12, 0), tzinfo=tz) + timedelta(hours=VOLTA_DA_SAIDA_H)


def estrategia(estado: Estado, compra: ItemCompra, agora: datetime) -> Estrategia:
    """Quando comprar: aproveitando a próxima saída, se ela vem antes de acabar; senão, até a véspera."""
    hoje = agora.date()
    prazo = max(hoje, compra.falta_em.date() - timedelta(days=1)) if compra.dias > 0 else hoje
    saida = proxima_saida(estado, agora)
    if saida is not None and volta_da_saida(saida, agora.tzinfo) <= compra.falta_em:
        return Estrategia(f"dá para comprar no dia {'do' if saida.artigo == 'o' else 'da'} {saida.rotulo} "
                          f"({fmt_data(saida.data, hoje)}), aproveitando a saída", prazo, saida=saida)
    texto = "comprar hoje" if prazo == hoje else f"comprar até {fmt_data(prazo, hoje)}"
    if saida is not None and saida.data > hoje:
        quando = fmt_data(saida.data, hoje)
        quando = quando if quando.startswith("amanhã") else f"na {quando}" if saida.data.weekday() < 5 else f"no {quando}"
        texto += f", porque {saida.artigo} {saida.rotulo} só é {quando}"
    return Estrategia(texto, prazo, nao_espera=saida)


