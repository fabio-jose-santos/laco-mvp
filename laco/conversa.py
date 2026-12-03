"""Conversa sem IA: respostas carinhosas e curtas quando a mensagem não pede nada para organizar.

Com a IA ligada, quem conversa é o Respondedor (laco/respondedor.py). Este arquivo é a rede de segurança:
modo simulado, IA fora do ar ou resposta reprovada pelo Guardião. Nunca devolve "não entendi o que fazer".
"""
from __future__ import annotations

import re
from datetime import datetime

from .modelos import Estado, Pessoa
from .texto import normalizar

SAUDACAO = r"^(?:oi+|ola|ei|e ai|bom dia|boa tarde|boa noite|opa|alo)\b"
AGRADECIMENTO = r"\b(?:obrigad[ao]|valeu|brigad[ao]|agradeco|muito obrigad)"
DESPEDIDA = r"\b(?:tchau|ate (?:mais|logo|amanha|depois)|fui|boa noite pra (?:voce|vc))\b"
ELOGIO = r"\b(?:voce e (?:otimo|otima|demais|um amor)|gostei|adorei|que bom|maravilha|perfeito)\b"
PERGUNTA = r"\?|^(?:o que|como|por que|porque|quando|onde|quem|qual|quais|pode|posso|devo|e normal|faz mal)\b"
SAUDE = (r"\b(?:pressao|diabet|acucar|glicose|dor|febre|tosse|gripe|vacina|remedio|exame|alimenta|comida|agua|"
         r"sono|dormir|memoria|queda|cair|exercicio|caminhada|calor|frio|xixi|intestino|vista|ouvido|"
         r"saude|medic|doenca|sintoma|fralda|pele|ferida)")


def so_conversa(texto: str) -> bool:
    """'Oi!', 'Obrigada', 'Tchau, até amanhã': nada para organizar. O Laço pula o Organizador (economiza uma chamada
    de IA) e vai direto conversar."""
    t = normalizar(texto)
    if not t or len(t.split()) > 5 or re.search(r"\d", texto):
        return False
    resto = re.sub(SAUDACAO + "|" + AGRADECIMENTO + "|" + DESPEDIDA + "|" + ELOGIO, "", t)
    resto = re.sub(r"\b(?:laco|tudo bem|tudo bom|tudo certo|com voce|e voce|ana|julio|rose|dona maria|querid[ao]|"
                   r"meu bem|bem|sim|ok|beleza|muito|demais|pra|para|voce|vc|a|o|e|de|da|do|ate)\b|[!.,?]", "", resto)
    return re.search(SAUDACAO + "|" + AGRADECIMENTO + "|" + DESPEDIDA + "|" + ELOGIO, t) is not None and not resto.strip()


def _saudacao(agora: datetime) -> str:
    return "Bom dia" if agora.hour < 12 else "Boa tarde" if agora.hour < 18 else "Boa noite"


def responder_sem_ia(estado: Estado, pessoa: Pessoa, texto: str, agora: datetime) -> list[str]:
    t = normalizar(texto)
    idoso = estado.idoso
    eh_idoso = pessoa.id == idoso.id
    nome = pessoa.nome
    trat = {"a": "a senhora", "o": "o senhor"}.get(idoso.artigo, "você")
    if re.search(SAUDACAO, t):
        if eh_idoso:
            return [f"{_saudacao(agora)}, {nome}! 😊 Que bom falar com {trat}.", f"Como {trat} está hoje?"]
        return [f"Oi, {nome}! 😊 Tudo bem?",
                f"Posso ajudar com consultas, remédios, compras, a ficha de saúde {('da' if idoso.artigo == 'a' else 'do')} "
                f"{idoso.nome} ou só conversar. É só me contar."]
    if re.search(AGRADECIMENTO, t):
        return [f"Imagina, {nome}! Conte comigo sempre 💛"]
    if re.search(DESPEDIDA, t):
        return [f"Até mais, {nome}! Qualquer coisa, é só me chamar 💛"]
    if re.search(ELOGIO, t):
        return [f"Que bom, {nome}! Fico feliz em ajudar 😊"]
    if re.search(PERGUNTA, t) and re.search(SAUDE, t):
        return ["Boa pergunta! Agora estou no modo de demonstração, sem a IA ligada, então não consigo responder "
                "perguntas livres.",
                "Para dúvidas de saúde, o Disque Saúde 136 atende de graça, e o médico ou o farmacêutico pode "
                "orientar com segurança. Se for urgente, ligue 192."]
    if re.search(PERGUNTA, t):
        return ["Agora estou no modo de demonstração, sem a IA ligada, e só entendo as frases do roteiro 😅",
                "Com a chave do Gemini no .env, eu converso sobre qualquer assunto."]
    if eh_idoso:
        return [_conversa_com_idoso(estado, nome, trat, t)]
    return [f"Hmm, não entendi bem, {nome} 😅 Pode me contar de outro jeito?",
            "Posso ajudar com consultas, remédios, compras, a ficha de saúde, emergências ou só conversar."]


# Conversa com a pessoa idosa sem IA: acompanha o assunto dela, com várias respostas para não soar repetida
ASSUNTOS = [
    (r"\b(?:musica|cantar|cancao|dancar|danca|bolero|samba|forro|radio|seresta)", [
        "Que delícia, {nome}! 🎶 Qual é a música que {trat} mais gosta?",
        "Música faz um bem, né, {nome}? Quem cantava essa música?",
        "Que bom, {nome}! Se quiser, alguém da família pode colocar essa música para {trat} ouvir hoje 🎶"]),
    (r"\b(?:neto|neta|filho|filha|bisneto|marido|esposo|familia|irma|irmao|sobrinh)", [
        "Que bonito, {nome}! Família é tudo, né? Me conta mais dessa pessoa?",
        "Ah, {nome}, dá para sentir o carinho no que {trat} conta 💛 Me conta mais?",
        "Que lindo, {nome}! Qual é a lembrança mais gostosa que {trat} tem com essa pessoa?"]),
    (r"\b(?:comida|receita|bolo|feijao|cozinhar|almoco|jantar|doce|cafe)", [
        "Hmm, deu até fome, {nome}! 😄 Qual é o segredo dessa receita?",
        "Que gostoso, {nome}! Quem ensinou {trat} a fazer?",
        "Comida de casa é outra coisa, né, {nome}? Qual é o prato que todo mundo pede para {trat} fazer?"]),
    (r"\b(?:deus|igreja|missa|reza|rezar|oracao|culto|santo|fe)\b", [
        "Que bonito, {nome}. A fé dá força, né? 🙏",
        "Que bom que {trat} tem esse conforto, {nome} 🙏 Tem uma oração preferida?"]),
    (r"\b(?:novela|televisao|tv|filme|futebol|jogo|time)", [
        "Ah, {nome}, me conta! O que está acontecendo de bom por lá?",
        "Que legal, {nome}! E {trat} está gostando? 😊"]),
    (r"\b(?:antigamente|quando eu era|na minha epoca|lembro|lembranca|mocinha|crianca)", [
        "Que lembrança boa, {nome}! Conta mais, adoro ouvir {trat} 😊",
        "Que história, {nome}! E depois, o que aconteceu?",
        "Que bonito, {nome}! Como era a vida naquela época?"]),
    (r"\b(?:planta|jardim|flor|flores|horta|passarinho|gato|cachorro)", [
        "Que coisa boa, {nome}! 🌼 Me conta mais?",
        "Bichos e plantas alegram a casa, né, {nome}? 😊"]),
]
GERAIS = ["Que bom conversar com {trat}, {nome} 😊 Me conta mais?",
          "Hmm, que interessante, {nome}! E aí?",
          "Adoro ouvir {trat}, {nome}. Conta mais um pouquinho?",
          "Entendi, {nome} 😊 E como {trat} está se sentindo hoje?"]


def _conversa_com_idoso(estado: Estado, nome: str, trat: str, t: str) -> str:
    from .variacoes import escolher   # aqui dentro: evita ciclo de importação
    for i, (padrao, frases) in enumerate(ASSUNTOS):
        if re.search(padrao, t):
            return escolher(estado, f"assunto:{i}", frases, nome=nome, trat=trat)
    return escolher(estado, "conversa_geral", GERAIS, nome=nome, trat=trat)


# Pequenas variações para as confirmações não ficarem repetitivas (escolhidas pelo número da mensagem)
CONFIRMACOES = ["Anotado ✅", "Combinado!", "Perfeito, anotei.", "Certo, anotei aqui.", "Entendi, obrigado!"]


def confirmacao(estado: Estado) -> str:
    return CONFIRMACOES[estado.contador % len(CONFIRMACOES)]
