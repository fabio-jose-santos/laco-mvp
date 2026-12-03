"""Variações de frases: a rotina repete todo dia, a conversa não pode soar repetida.

O Laço escolhe uma frase diferente a cada vez (gira pela lista e nunca repete a última usada). As perguntas para puxar
conversa com a pessoa idosa são de lembranças e gostos (ajudam contra a solidão), sem assuntos que possam doer.
"""
from __future__ import annotations

from datetime import datetime

from .modelos import Estado


def escolher(estado: Estado, chave: str, opcoes: list[str], **campos) -> str:
    """Uma opção diferente da última usada para esta chave (guardado no estado, então vale entre os dias)."""
    nome = f"var:{chave}"
    ultima = int(estado.eventos.get(nome, "-1"))
    i = (ultima + 1 + estado.contador % 2) % len(opcoes) if len(opcoes) > 1 else 0
    if i == ultima:
        i = (i + 1) % len(opcoes)
    estado.eventos[nome] = str(i)
    return opcoes[i].format(**campos)


ACOLHER = {
    "sozinha": ["Ah, {nome}, que pena que {trat} está se sentindo {s} hoje.",
                "Poxa, {nome}... sentir-se {s} aperta o coração, né? Estou aqui com {trat} 💛",
                "{nome}, obrigado por me contar. Ninguém merece se sentir {s}.",
                "Ai, {nome}, dias assim são difíceis mesmo."],
    "triste": ["Ah, {nome}, que pena que {trat} está triste hoje.",
               "Poxa, {nome}... estou aqui com {trat} 💛",
               "{nome}, obrigado por me contar como {trat} está. Tristeza a gente divide, fica mais leve."],
}

CONVITES = ["Enquanto isso, que tal conversar um pouquinho comigo? Me conta: ",
            "Posso fazer companhia? Me conta uma coisa: ",
            "Vamos conversar um pouco? ",
            "Me ajuda a conhecer {trat} melhor? "]

PERGUNTAS = ["qual música {trat} mais gosta de ouvir?",
             "qual comida tem gosto de infância para {trat}?",
             "qual é a receita que {trat} faz melhor?",
             "quem foi a pessoa que mais fez {trat} rir na vida?",
             "qual foi o dia mais feliz que {trat} lembra?",
             "o que {trat} mais gostava de fazer com os filhos quando eram pequenos?",
             "tem algum programa de TV ou de rádio que {trat} gosta?",
             "se pudesse visitar um lugar hoje, qual seria?",
             "tem alguma flor ou planta de que {trat} gosta?",
             "como era a casa onde {trat} cresceu?",
             "qual foi a festa mais animada que {trat} já foi?",
             "qual é o santo, a oração ou a música que traz paz para {trat}?"]

PERGUNTAS_TARDE = ["o que {trat} gostava de fazer numa tarde como hoje?",
                   "como eram as tardes de domingo quando {trat} era mais nova?"]

BEM = ["Que bom saber, {nome}! 😊 Fico feliz.", "Que alegria, {nome}! 😊 O que deixou o dia bom?",
       "Ah, que bom, {nome}! 💛", "Fico feliz, {nome}! Assim que eu gosto 😊"]

CANSADA = ["Entendi, {nome}. Que tal descansar um pouco num lugar fresquinho e beber um copo de água? 💧",
           "Descansa um pouquinho, {nome} 💛 Um copo de água e uma cadeira confortável ajudam.",
           "Tudo bem ficar cansada às vezes, {nome}. Que tal um cochilo curto e um copo de água? 💧"]


def puxar_conversa(estado: Estado, trat: str, agora: datetime, feminino: bool = True) -> str:
    """Um convite para conversar com uma pergunta de lembrança ou de gosto, diferente da última vez. Se o Laço já
    sabe do que a pessoa gosta (memória), uma vez sim, outra não, a pergunta vem desse gosto."""
    gostos = estado.idoso.gostos
    if gostos and estado.contador % 2 == 0:
        gosto = gostos[(estado.contador // 2) % len(gostos)]
        convite = escolher(estado, "convite", CONVITES, trat=trat)
        pergunta = f"como {trat} começou a gostar de {gosto}?"
        return convite + (pergunta[:1].upper() + pergunta[1:] if convite.rstrip().endswith("?") else pergunta)
    perguntas = PERGUNTAS + (PERGUNTAS_TARDE if 12 <= agora.hour < 18 else [])
    pergunta = escolher(estado, "pergunta", perguntas, trat=trat)
    if not feminino:
        pergunta = pergunta.replace("mais nova", "mais novo")
    convite = escolher(estado, "convite", CONVITES, trat=trat)
    if convite.rstrip().endswith("?"):
        pergunta = pergunta[:1].upper() + pergunta[1:]
    return convite + pergunta
