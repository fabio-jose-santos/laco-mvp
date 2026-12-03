"""Um assunto de cada vez: o Laço organiza o que manda para cada pessoa.

Quem cuida já vive com a cabeça cheia. Receber a ficha de saúde, um lembrete de compra e um recado de carinho no
mesmo minuto confunde. Por isso o Python separa o que o Laço manda sozinho em três níveis:

1. URGENTE: emergência, sinal de alerta, crise. Sai na hora, sempre.
2. COM HORA CERTA: remédio, aviso de 15 minutos, hora de sair, véspera de consulta, plano de calor, bom dia, resumo
   da noite. Sai no horário, porque o horário é o motivo da mensagem.
3. QUANDO DER: o que não tem hora certa (ficha de saúde, lembrete de compra, recado de carinho). Espera a pessoa
   ficar livre e vai um de cada vez, o mais importante primeiro (a ordem das etapas da rotina).

Livre quer dizer:
- não recebeu nada do Laço nesta volta da rotina;
- não está no meio de uma conversa com o Laço (nada nos últimos 15 minutos);
- não tem pergunta do Laço esperando resposta, feita há menos de 3 horas (depois disso, a pergunta "esfriou" e não
  pode segurar um aviso importante para sempre);
- o último aviso "quando der" para ela saiu há mais de 1 hora.

Aviso importante (ex.: remédio que acaba hoje ou amanhã) só espera a conversa terminar.
O que está esperando aparece no painel ("Avisos na fila", com o motivo de agora) e, quando sai, os bastidores contam
quanto tempo esperou.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable, Optional

from .modelos import AssuntoEmEspera, Estado, Mensagem

CONVERSA = timedelta(minutes=15)          # pausa que conta como "a conversa terminou"
PERGUNTA_ESFRIA = timedelta(hours=3)       # pergunta sem resposta há mais tempo não segura mais os avisos
ENTRE_ASSUNTOS = timedelta(hours=1)        # respiro entre dois avisos "quando der" para a mesma pessoa


@dataclass
class Situacao:
    livre: bool
    motivo: str = ""         # por que esperar (vai para o painel e para os bastidores)


def ultima_interacao(estado: Estado, pessoa_id: str) -> Optional[datetime]:
    """Quando foi a última mensagem entre a pessoa e o Laço (em qualquer direção)."""
    for m in reversed(estado.mensagens):
        if pessoa_id in (m.de, m.para) and "laco" in (m.de, m.para):
            return m.quando
    return None


def _curto(texto: str, limite: int = 70) -> str:
    texto = " ".join(texto.split())
    return texto if len(texto) <= limite else texto[:limite - 1].rstrip() + "…"


def situacao(estado: Estado, pessoa_id: str, agora: datetime, enviadas: Iterable[Mensagem] = (),
             importante: bool = False) -> Situacao:
    """A pessoa pode receber agora um aviso que não tem hora certa?"""
    pessoa = estado.pessoa(pessoa_id)
    nome = pessoa.nome if pessoa else pessoa_id
    if any(m.para == pessoa_id for m in enviadas):
        return Situacao(False, f"{nome} acabou de receber outra mensagem")
    ultima = ultima_interacao(estado, pessoa_id)
    if ultima is not None and agora - ultima < CONVERSA:
        return Situacao(False, f"{nome} está conversando com o Laço agora")
    if importante:
        return Situacao(True)
    abertas = [p for p in estado.pendencias if p.para == pessoa_id and agora - p.criada_em < PERGUNTA_ESFRIA]
    if abertas:
        ultima_pergunta = max(abertas, key=lambda p: p.criada_em)
        return Situacao(False, f"{nome} ainda vai responder: “{_curto(ultima_pergunta.pergunta)}”")
    ultimo = estado.eventos.get(f"assunto:{pessoa_id}")
    if ultimo and agora - datetime.fromisoformat(ultimo) < ENTRE_ASSUNTOS:
        return Situacao(False, f"{nome} recebeu outro aviso há pouco")
    return Situacao(True)


def esperar(estado: Estado, pessoa_id: str, assunto: str, rotulo: str, motivo: str, agora: datetime) -> None:
    """Põe (ou mantém) o aviso na fila, guardando desde quando ele espera."""
    item = next((a for a in estado.fila if a.pessoa == pessoa_id and a.assunto == assunto), None)
    if item is None:
        estado.fila.append(AssuntoEmEspera(pessoa=pessoa_id, assunto=assunto, rotulo=rotulo, desde=agora,
                                           motivo=motivo))
    else:
        item.rotulo, item.motivo = rotulo, motivo


def fmt_espera(minutos: int) -> str:
    if minutos < 60:
        return f"{minutos} min"
    horas, resto = divmod(minutos, 60)
    if horas >= 24:
        dias = horas // 24
        return f"{dias} dia" + ("s" if dias > 1 else "")
    return f"{horas}h{resto:02d}" if resto else f"{horas}h"


def saiu(estado: Estado, pessoa_id: str, assunto: str, agora: datetime) -> Optional[str]:
    """O aviso saiu: tira da fila, marca o respiro e devolve a nota para os bastidores (se ele esperou)."""
    estado.eventos[f"assunto:{pessoa_id}"] = agora.isoformat()
    item = next((a for a in estado.fila if a.pessoa == pessoa_id and a.assunto == assunto), None)
    if item is None:
        return None
    estado.fila.remove(item)
    minutos = int((agora - item.desde).total_seconds() // 60)
    if minutos < 1:
        return None
    pessoa = estado.pessoa(pessoa_id)
    nome = pessoa.com_artigo if pessoa else pessoa_id
    return (f"Um assunto de cada vez: este aviso esperou {fmt_espera(minutos)} na fila até {nome} ficar livre (sem "
            f"outra mensagem, conversa ou pergunta em aberto), para não chegar junto com outro assunto.")


def arrumar(estado: Estado, pedidos: set[tuple[str, str]]) -> None:
    """Depois de cada volta da rotina: sai da fila o que não precisa mais ser mandado (ex.: a compra já foi feita, o
    horário do carinho passou)."""
    estado.fila = [a for a in estado.fila if (a.pessoa, a.assunto) in pedidos]
