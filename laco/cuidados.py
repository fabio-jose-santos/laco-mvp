"""Roteiro de cuidado do dia, para quem está com a pessoa idosa (a cuidadora, no começo do turno).

Tudo vem do cadastro e da ficha de saúde, com regras fixas do Python: remédios do dia (como estão na
receita), água, comida, fralda, atividade, compromissos, o que conferir em casa e os pontos de atenção.
O Laço não muda remédio, dieta ou exercício: ele junta o que a família e os médicos já definiram.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from . import atividade, ficha
from .compras import pendentes
from .modelos import TIPOS_SAIDA, Estado, Pessoa
from .remedios import fmt_horario, fmt_unidades, garantir_doses
from .texto import fmt_hora, juntar


def roteiro_do_dia(estado: Estado, cuidadora: Pessoa, agora: datetime, calor: Optional[float] = None) -> str:
    idoso = estado.idoso
    perfil = estado.familia.saude
    hoje = agora.date()
    linhas = [f"☀️ Bom dia, {cuidadora.nome}! O roteiro de hoje com {idoso.com_artigo}:"]

    doses = garantir_doses(estado, hoje)
    if doses:
        horarios = juntar([f"{fmt_horario(d.horario)} ({juntar(d.remedios)})" for d in doses])
        linhas.append(f"💊 *Remédios:* {horarios}, como está na receita. A cada dose, me responda *dei*.")

    if calor is not None:
        linhas.append(f"💧 *Água:* um copo de hora em hora, mesmo sem sede (hoje a sensação chega a {round(calor)} °C).")
    else:
        linhas.append("💧 *Água:* ofereça um copo a cada 2 horas, mesmo sem sede.")

    comida = ["café da manhã, almoço, lanche da tarde e jantar"]
    if ficha.tem(perfil.condicoes, "diabet"):
        comida.append("em horários regulares, sem ficar muitas horas sem comer")
    orientacoes = [a for a in perfil.alimentacao if "de tudo" not in a]
    if orientacoes:
        comida.append(juntar(orientacoes))
    elif ficha.tem(perfil.condicoes, "pressao", "hipertens"):
        comida.append("pouco sal")
    if perfil.dificuldade_engolir:
        comida.append("sempre sentada e reta, devagar")
    linhas.append("🍽️ *Comida:* " + "; ".join(comida) + ".")

    if perfil.usa_fralda:
        if perfil.fralda_periodo == "noite":
            linhas.append("🧷 *Fralda:* só à noite. Antes de ir embora, deixe uma fralda limpa separada.")
        else:
            linhas.append("🧷 *Fralda:* trocar a cada 3 a 4 horas ou quando molhar; pele limpa e seca.")

    ativs, hora_ativ = atividade.atividades_do_dia(estado.plano_atividade, agora.weekday())
    if ativs:
        if calor is not None:
            ativs = [a for a in ativs if not a.fora_de_casa and a.id != "sol_cedo"] \
                or [atividade.ATIVIDADES["alongamento_sentada"]]
        linhas.append(f"🏃 *Atividade às {fmt_horario(hora_ativ)}:* "
                      f"{juntar([a.nome.lower() for a in ativs])} (fique por perto).")

    for item in estado.itens:
        if item.tipo in TIPOS_SAIDA and item.data == hoje and item.status != "cancelado":
            quem = estado.pessoa(item.acompanhante) if item.acompanhante else None
            texto = f"📅 *Hoje:* {item.rotulo}" + (f" às {fmt_hora(item.hora)}" if item.hora else "")
            if quem:
                texto += f", com {quem.com_artigo}"
            linhas.append(texto + ". Deixe documentos, receitas e a lista de remédios separados.")

    conferir, exemplo = [], ""
    for c in pendentes(estado, agora):
        s = next((x for x in estado.familia.suprimentos if x.nome == c.nome), None)
        if s is not None:
            plural = fmt_unidades(2, s.unidade).split(" ", 1)[1]
            conferir.append(f"quantas {plural}" if s.unidade.endswith("a") else f"quantos {plural}")
            exemplo = exemplo or f"tem 6 {plural}"
        else:
            r = next((x for x in estado.familia.remedios if x.nome == c.nome), None)
            unidade = fmt_unidades(2, r.unidade or "comprimido").split(" ", 1)[1] if r else "comprimidos"
            conferir.append(f"quant{'as' if unidade == 'cápsulas' else 'os'} {unidade} de {c.nome}")
            exemplo = exemplo or f"tem 10 {unidade} de {c.nome.lower()}"
    if conferir:
        linhas.append(f"📦 Confira {juntar(conferir)} tem em casa e me conte (ex.: \"{exemplo}\").")

    atencao = [p for p in ficha.pontos_de_atencao(perfil, idoso)
               if not p.startswith(("Água", "Comida", "Usa fralda", "Diabetes", "Pressão"))][:4]
    if atencao:
        linhas.append("⚠️ *Atenção:*")
        linhas += [f"• {p}" for p in atencao]
    linhas.append("Qualquer mudança (febre, tontura, queda, não querer comer ou beber), me conta aqui 💛 "
                  "Em emergência, ligue 192.")
    return ficha.no_genero("\n".join(linhas), idoso)
