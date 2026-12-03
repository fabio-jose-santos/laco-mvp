"""Rede de cuidado: sugere quem pode ajudar numa tarefa.

Critérios, nesta ordem:
1. quem a pessoa sugeriu na mensagem (se estiver disponível);
2. quem está disponível no dia e horário;
3. quem fez menos tarefas no mês (para não sobrecarregar sempre a mesma pessoa).
Gênero nunca entra na conta.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Optional

from .modelos import Estado, Pessoa
from .texto import DIAS_PLURAL, fmt_hora


@dataclass
class Sugestao:
    pessoa: Pessoa
    motivo: str
    disponivel: Optional[bool]   # None = não deu para saber (sem data ou hora)
    aviso_preferido: str = ""    # se a pessoa sugerida na mensagem não estiver livre


def do_da(pessoa: Pessoa) -> str:
    """'da Ana', 'do Júlio' (ou 'de Ana' se não houver artigo cadastrado)."""
    return f"d{pessoa.artigo} {pessoa.nome}" if pessoa.artigo in ("a", "o") else f"de {pessoa.nome}"


def disponibilidade(pessoa: Pessoa, dia: Optional[date], hora: Optional[time]) -> tuple[Optional[bool], str]:
    """A pessoa costuma estar livre nesse dia e horário? Devolve (resposta, explicação)."""
    disp = pessoa.disponibilidade
    if dia is None:
        return None, ""
    dia_semana = dia.weekday()
    if dia_semana in disp.dias_livres:
        return True, f"costuma estar livre às {DIAS_PLURAL[dia_semana]}"
    if disp.livre_a_partir_de and hora is not None:
        h, m = (int(x) for x in disp.livre_a_partir_de.split(":"))
        if hora >= time(h, m):
            return True, f"fica livre depois das {fmt_hora(time(h, m))}"
        return False, f"costuma trabalhar até as {fmt_hora(time(h, m))} às {DIAS_PLURAL[dia_semana]}"
    if disp.livre_a_partir_de:
        return None, ""
    return False, f"costuma estar ocupado(a) às {DIAS_PLURAL[dia_semana]}"


def sugerir(estado: Estado, dia: Optional[date], hora: Optional[time],
            excluir: set[str], preferido: Optional[str] = None, falante: Optional[str] = None) -> Optional[Sugestao]:
    candidatos = [p for p in estado.pessoas_com_papel("responsavel", "rede") if p.id not in excluir]
    if not candidatos:
        return None

    def tarefas(p: Pessoa) -> int:
        return estado.placar.get(p.id, 0)

    def explicar(p: Pessoa, texto_disp: str) -> str:
        partes = [texto_disp] if texto_disp else []
        outros = [q for q in estado.pessoas_com_papel("responsavel", "rede") if q.id != p.id]
        if outros and tarefas(p) < max(tarefas(q) for q in outros):
            mais = max(outros, key=tarefas)
            if mais.id == falante:
                partes.append(f"fez menos tarefas no mês ({tarefas(p)}; você fez {tarefas(mais)})")
            else:
                partes.append(f"fez menos tarefas no mês ({tarefas(p)}, contra {tarefas(mais)} {do_da(mais)})")
        return " e ".join(partes)

    aviso = ""
    if preferido:
        escolhido = next((p for p in candidatos if p.id == preferido), None)
        if escolhido:
            livre, texto = disponibilidade(escolhido, dia, hora)
            if livre is not False:
                return Sugestao(escolhido, explicar(escolhido, texto), livre)
            aviso = f"{escolhido.com_artigo[:1].upper() + escolhido.com_artigo[1:]} {texto}."

    avaliados = []
    for p in candidatos:
        livre, texto = disponibilidade(p, dia, hora)
        if livre is not False:
            avaliados.append((0 if livre else 1, tarefas(p), p, texto, livre))
    if not avaliados:
        return None
    avaliados.sort(key=lambda x: (x[0], x[1]))
    _, _, pessoa, texto, livre = avaliados[0]
    return Sugestao(pessoa, explicar(pessoa, texto), livre, aviso)


def momento(dia: Optional[date], hora: Optional[time]) -> Optional[datetime]:
    if dia is None:
        return None
    return datetime.combine(dia, hora or time(9, 0))
