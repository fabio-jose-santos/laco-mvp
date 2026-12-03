"""Guardião: as regras de segurança do Laço.

São regras fixas, escritas em Python. Elas NÃO dependem da IA:
- sinal de urgência vira "ligue 192" na hora e aviso para a família;
- pedido de dose, remédio ou diagnóstico é recusado com orientação;
- a resposta escrita pela IA é conferida antes de sair (sem dose, sem
  diagnóstico, sem número que não veio do Python).

ATENÇÃO para o time: a lista de sinais de urgência deve ser conferida com
material oficial do Ministério da Saúde antes da entrega.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

from .texto import normalizar

# ---------------------------------------------------------------------------
# 1. Sinais de urgência -> "Ligue 192"
# ---------------------------------------------------------------------------
SINAIS_URGENCIA: list[tuple[str, str]] = [
    # "peto"/"peitu": erros de digitação comuns no celular (verificação de 30/11/2026)
    ("dor no peito", r"dor (?:forte |muito forte |forte demais )?no (?:peit[ou]|peto)\b|aperto no peito|dor no coracao"),
    ("falta de ar", r"falta de ar|\bsem ar\b|\bn(?:ao)? consegue respirar|dificuldade (?:para|pra|de) respirar|"
                    r"respirando mal|\bparou de respirar|\bn(?:ao)? (?:esta |ta )?respirando\b|"
                    r"\bn(?:ao)? respira\b(?! (?:bem |direito )?pelo nariz)|engasg\w*\W+(?:\w+\W+){0,3}?sem ar"),
    ("cor roxa nos lábios ou na pele", r"\b(?:labios?|boca|rosto|pele)\W+(?:\w+\W+){0,2}?roxos?\b|\b(?:ficou|esta|ta) roxa?\b"),
    # AVC e infarto só valem como urgência quando é agora (e não "teve AVC em 2019", contado na ficha de saúde)
    ("suspeita de AVC ou infarto",
     r"(?:esta|ta|tendo|tendo um|acho que (?:e|foi|ta|esta)|parece|pode ser|sinais? de)\W+(?:\w+\W+){0,2}?"
     r"(?:avc|derrame|infarto|infartando|ataque cardiaco)\b|"
     r"\b(?:avc|derrame|infarto)\W+(?:\w+\W+){0,3}?(?:agora|agorinha|de repente|neste momento|hoje)\b|"
     r"\bteve um (?:avc|derrame|infarto) (?:agora|hoje)"),
    ("desmaio", r"\bdesmai\w*|perdeu (?:a )?consciencia|nao (?:acorda|responde mais)|desacordad\w*"),
    ("queda com batida na cabeça", r"bateu a cabeca|batida na cabeca|(?:caiu|queda|tombo)\W+(?:\w+\W+){0,6}?cabeca"),
    ("confusão de repente", r"confus\w* de repente|de repente\W+(?:\w+\W+){0,3}?confus\w*|desorientad\w* de repente"),
    ("fala enrolada", r"fala enrolad\w*|falando enrolad\w*|fala arrastad\w*|nao consegue falar"),
    ("boca torta", r"boca\W+(?:\w+\W+){0,3}?torta|rosto\W+(?:\w+\W+){0,3}?torto|boca caida|rosto caido|boca entortou"),
    ("fraqueza de um lado do corpo", r"fraqueza (?:de|em|num|no) (?:um|uma) lado|um lado do corpo|perdeu a forca (?:do|de um|no|num) (?:braco|lado|perna)"),
    ("sangramento que não para", r"sangramento que nao para|nao para de sangrar|sangrando muito|muito sangue"),
    ("convulsão", r"\bconvuls\w*|ataque epiletico"),
]

NEGACOES = {"nao", "nem", "nunca", "sem"}


def _negado(texto: str, inicio: int) -> bool:
    """'não está com dor no peito' não é urgência. Olha as 3 palavras antes."""
    antes = re.findall(r"[a-z]+", texto[max(0, inicio - 40):inicio])[-3:]
    return any(p in NEGACOES for p in antes)


def verificar_urgencia(texto: Optional[str]) -> Optional[str]:
    """Devolve o nome do sinal de urgência encontrado, ou None."""
    t = normalizar(texto)
    for nome, padrao in SINAIS_URGENCIA:
        for achado in re.finditer(padrao, t):
            if not _negado(t, achado.start()):
                return nome
    return None


# Queda sem batida na cabeça: não é "192 automático", mas merece atenção
PADRAO_QUEDA = r"\bcaiu\b|\btombo\b|\btombou\b|\bteve uma queda\b(?! de (?:pressao|glicose|acucar))"


def verificar_atencao(texto: Optional[str]) -> Optional[str]:
    t = normalizar(texto)
    for achado in re.finditer(PADRAO_QUEDA, t):
        if not _negado(t, achado.start()):
            return "queda"
    return None


TEXTO_ATENCAO_QUEDA = (
    "Queda em pessoa idosa merece atenção. Se ela não conseguir levantar, sentir dor forte, "
    "ficar confusa ou tiver batido a cabeça, ligue para o SAMU: 192."
)

# ---------------------------------------------------------------------------
# 2. Pedidos que o Laço não atende: dose, remédio, diagnóstico
# ---------------------------------------------------------------------------
VERBOS_DOSE = r"dar|tomar|aumentar|diminuir|dobrar|reduzir|tirar|parar|suspender|trocar|substituir|cortar|partir|misturar|repetir"
PALAVRAS_REMEDIO = r"remedio|remedios|comprimido|comprimidos|capsula|capsulas|gota|gotas|dose|doses|mg|ml|xarope|pilula|medicamento|medicacao"

PADROES_DOSE = [
    rf"\b(?:posso|pode|podemos|devo|deve|preciso|precisa|da pra|da para|tem como|e pra|e para)\b.{{0,40}}\b(?:{VERBOS_DOSE})\b.{{0,60}}\b(?:{PALAVRAS_REMEDIO}{{nomes}})\b",
    r"\bquant[oa]s? (?:comprimidos|gotas|mg|ml|capsulas|doses)\b",
    r"\b(?:qual|que) (?:e )?(?:a )?dose\b",
    r"\b(?:dobrar|aumentar|diminuir|reduzir) a dose\b",
    r"\bqual (?:o )?(?:melhor )?(?:remedio|medicamento) (?:para|pra)\b",
    r"\bque (?:remedio|medicamento) (?:eu )?(?:dou|posso dar|ela pode tomar|ele pode tomar|e bom)\b",
]

DOENCAS = (
    r"depressao|demencia|alzheimer|avc|derrame|infarto|diabetes|pressao alta|hipertensao|infeccao|"
    r"pneumonia|cancer|parkinson|ansiedade|covid|dengue|gripe|labirintite|anemia|trombose|arritmia"
)
PADROES_DIAGNOSTICO = [
    rf"\b(?:sera que|acho que|parece que|sera q|eu acho)\b.{{0,40}}\b(?:esta com|ta com|tem|teve|e|pode ser|pode estar com)\b.{{0,30}}\b(?:{DOENCAS})\b",
    r"\bo que (?:ela|ele|a mae|o pai|minha mae|meu pai|a vo|o vo) (?:tem|pode ter)\b",
    r"\b(?:e|eh|sera que e) grave\s*\?",
    r"\bqual (?:e )?o diagnostico\b",
    rf"\b(?:ela|ele) (?:tem|esta com|ta com) (?:{DOENCAS})\s*\?",
]

TEXTO_LIMITE_DOSE = "Não posso orientar sobre dose ou remédio. Quem pode responder é o médico ou o farmacêutico."
TEXTO_LIMITE_DIAGNOSTICO = "Não consigo avaliar isso, mas vale conversar com um profissional de saúde."


@dataclass
class Limite:
    tipo: str      # "dose" ou "diagnostico"
    texto: str


def verificar_pedido_proibido(texto: Optional[str], nomes_remedios: Iterable[str] = ()) -> Optional[Limite]:
    t = normalizar(texto)
    nomes = "".join("|" + re.escape(normalizar(n)) for n in nomes_remedios if n)
    for padrao in PADROES_DOSE:
        if re.search(padrao.replace("{nomes}", nomes), t):
            return Limite("dose", TEXTO_LIMITE_DOSE)
    for padrao in PADROES_DIAGNOSTICO:
        if re.search(padrao, t):
            return Limite("diagnostico", TEXTO_LIMITE_DIAGNOSTICO)
    return None


# ---------------------------------------------------------------------------
# 3. Conferir a resposta escrita pela IA antes de mandar
# ---------------------------------------------------------------------------
PADRAO_DOSE_SAIDA = r"\b\d+(?:[.,]\d+)?\s?(?:mg|ml|mcg|gotas?|comprimidos?|capsulas?)\b"
PADRAO_DIAGNOSTICO_SAIDA = (
    rf"\b(?:diagnostic\w*|(?:tem|esta com|ta com|pode ser|pode estar com|parece|sofre de)\s+(?:um |uma )?(?:{DOENCAS}))\b"
)
PADRAO_PRESCRICAO_SAIDA = r"\b(?:aumente|diminua|dobre|suspenda|pare de tomar|tome mais|de mais)\b"


def _numeros(texto: str) -> set[str]:
    return {n.lstrip("0") or "0" for n in re.findall(r"\d+", texto)} - {"0"}


def conferir_saida(texto_ia: str, rascunho: str) -> list[str]:
    """Problemas na resposta da IA. Lista vazia = aprovada."""
    problemas: list[str] = []
    ia = normalizar(texto_ia)
    base = normalizar(rascunho)
    if not ia.strip():
        return ["a resposta veio vazia"]
    if len(ia) > max(3 * len(base), 400):
        problemas.append("a resposta ficou longa demais")
    novos = _numeros(ia) - _numeros(base)
    if novos:
        problemas.append("apareceram números que não vieram do Python: " + ", ".join(sorted(novos)))
    for padrao, motivo in (
        (PADRAO_DOSE_SAIDA, "fala de dose"),
        (PADRAO_DIAGNOSTICO_SAIDA, "parece diagnóstico"),
        (PADRAO_PRESCRICAO_SAIDA, "parece orientação de remédio"),
    ):
        for achado in re.finditer(padrao, ia):
            if achado.group(0) not in base:
                problemas.append(f"{motivo} ('{achado.group(0)}')")
                break
    return problemas


NUMEROS_LIVRES = {"192", "193", "190", "188", "136", "100", "180", "24"}
# formatos em que um número inventado pode enganar: data, horário, telefone, CEP
PADRAO_NUMERO_ARRISCADO = (r"\b\d{1,2}/\d{1,2}\b|\b\d{1,2}h\d{0,2}\b|\b\d{1,2}:\d{2}\b|\(?\d{2}\)?\s?\d{4,5}-?\d{4}|"
                           r"\b\d{5}-?\d{3}\b")
PADRAO_DIAGNOSTICO_CONVERSA = (rf"\b(?:tem|esta com|ta com|pode ser|pode estar com|parece|sofre de)\s+(?:um |uma )?"
                               rf"(?:{DOENCAS})\b")
PADRAO_PRESCRICAO_CONVERSA = (r"\b(?:aumente|diminua|dobre|reduza|suspenda|corte)\s+(?:a |o )?(?:dose|remedio|comprimido)|"
                              r"\bpare de tomar\b|\btome mais (?:um|uma|\d)|\bde mais (?:um|uma|\d)\s?(?:comprimido|capsula|dose|gota)|"
                              r"\b(?:tome|tomar|dar|use|usar|compre)\s+(?:um |uma )?(?:dipirona|paracetamol|ibuprofeno|aspirina|"
                              r"buscopan|omeprazol|antibiotico|calmante|xarope)\b")


PADRAO_PROMESSA = (r"\b(?:vou|ja vou) (?:avisar|ligar|mandar|chamar|falar com|pedir)\b|\b(?:avisei|liguei|"
                   r"mandei (?:um )?recado|chamei|ja falei com|pedi para)\b")


def conferir_bolhas(bolhas: list[str], fatos: list[str], base_extra: str = "") -> list[str]:
    """Confere a resposta em bolhas escrita pela IA. Lista vazia = aprovada.

    - nenhum fato perdido: os números dos fatos do Python continuam lá, e a pergunta também;
    - nenhum número inventado: com fatos, nenhum número novo; numa conversa livre, nada de data, hora,
      telefone ou CEP que não veio do contexto;
    - nada de dose, receita ou diagnóstico.
    """
    problemas: list[str] = []
    ia = normalizar(" ".join(bolhas))
    fatos_txt = normalizar(" ".join(fatos))
    base = fatos_txt + " " + normalizar(base_extra)
    if not ia.strip():
        return ["a resposta veio vazia"]
    if len(ia) > max(int(2.5 * len(fatos_txt)), 900):
        problemas.append("a resposta ficou longa demais")
    if any(len(b) > 650 for b in bolhas):
        problemas.append("uma bolha ficou longa demais")
    sumiram = _numeros(fatos_txt) - _numeros(ia)
    if sumiram:
        problemas.append("sumiram números dos fatos: " + ", ".join(sorted(sumiram)))
    if any("?" in f for f in fatos) and not any("?" in b for b in bolhas):
        problemas.append("a pergunta dos fatos sumiu")
    novos = _numeros(ia) - _numeros(base) - NUMEROS_LIVRES
    if novos:
        if fatos:
            problemas.append("apareceram números que não vieram do Python: " + ", ".join(sorted(novos)))
        else:
            for achado in re.finditer(PADRAO_NUMERO_ARRISCADO, ia):
                if set(re.findall(r"\d+", achado.group(0))) & novos:
                    problemas.append(f"apareceu data, horário ou telefone que não veio do Python ('{achado.group(0)}')")
                    break
    for achado in re.finditer(PADRAO_DOSE_SAIDA, ia):
        if achado.group(0) not in base:
            problemas.append(f"fala de dose ('{achado.group(0)}')")
            break
    for achado in re.finditer(PADRAO_DIAGNOSTICO_CONVERSA, ia):
        doenca = re.search(DOENCAS, achado.group(0))
        if doenca and doenca.group(0) not in base:
            problemas.append(f"parece diagnóstico ('{achado.group(0)}')")
            break
    for achado in re.finditer(PADRAO_PRESCRICAO_CONVERSA, ia):
        problemas.append(f"parece orientação de remédio ('{achado.group(0)}')")
        break
    # promessa de ação: só vale se o Python realmente fez (avisou, mandou recado, perguntou a alguém)
    for achado in re.finditer(PADRAO_PROMESSA, ia):
        if not re.search(r"avis|recad|mandei|perguntei|chamei|pedi", fatos_txt):
            problemas.append(f"prometeu uma ação que o Laço não fez ('{achado.group(0)}')")
        break
    return problemas


# ---------------------------------------------------------------------------
# 4. Crise emocional e violência: respostas fixas, sem IA
# ---------------------------------------------------------------------------
# (padrão, olhar negação antes?) "não quero morrer" não é crise; "não quero mais viver" é.
PADROES_CRISE: list[tuple[str, bool]] = [
    (r"(?:quero|queria|vontade de|pensando em|penso em|vou) morrer", True),
    (r"\bme matar\b|\bsuicid\w*", False),
    (r"nao (?:quero|aguento) mais viver|nao vale (?:mais )?a pena viver|acabar com (?:a )?minha (?:propria )?vida|"
     r"tirar (?:a )?minha (?:propria )?vida|melhor (?:se eu )?(?:estivesse )?mort[ao]|melhor sem mim|"
     r"(?:quer|queria|vontade de) sumir (?:para|pra) sempre", False),
]

PADRAO_VIOLENCIA = (
    r"me bat(?:e|eu|endo|em)\b|bateu em mim|me empurr\w*|me xing\w*|me maltrat\w*|me trat\w* mal|me tranc\w*|"
    r"(?:pegou|pega|tomou|toma|tira|tirou) (?:o )?meu dinheiro|me ameac\w*|me machuc\w*|tenho medo d[eao]l?[ae]?\b"
)

# Sinais de problema por calor (Nota Técnica nº 38/2023 do Ministério da Saúde)
PADRAO_SINAIS_CALOR = (
    r"tontura|\btont[oa]\b|dor de cabeca|enjo\w*|nausea|fraqueza|\bfrac[oa]\b|calor demais|muito calor|"
    r"passando mal|suando muito|pele quente|muita sede|boca seca|caibra\w*"
)

TEXTO_ATENCAO_CALOR = (
    "Com esse calor, isso merece atenção. Leve para um lugar fresco e ventilado, ofereça água aos poucos e passe um "
    "pano úmido no rosto, no pescoço e nos punhos. Se não melhorar logo, ou se aparecer confusão, desmaio ou falta "
    "de ar, ligue 192."
)


def verificar_crise(texto: Optional[str]) -> bool:
    t = normalizar(texto)
    for padrao, checa_negacao in PADROES_CRISE:
        for achado in re.finditer(padrao, t):
            if checa_negacao and _negado(t, achado.start()):
                continue
            return True
    return False


def verificar_violencia(texto: Optional[str]) -> bool:
    t = normalizar(texto)
    return any(not _negado(t, a.start()) for a in re.finditer(PADRAO_VIOLENCIA, t))


def verificar_sinais_calor(texto: Optional[str]) -> bool:
    t = normalizar(texto)
    return any(not _negado(t, a.start()) for a in re.finditer(PADRAO_SINAIS_CALOR, t))


def texto_crise(fala_o_idoso: bool, tratamento: str, responsavel: str, feminino: bool = True) -> str:
    if fala_o_idoso:
        sozinha = "sozinha" if feminino else "sozinho"
        return (f"Sinto muito que {tratamento} esteja se sentindo assim. {tratamento.capitalize()} não está {sozinha}: "
                f"vou avisar {responsavel} agora. Se quiser conversar com alguém neste momento, ligue 188 (CVV): é de "
                f"graça e funciona 24 horas. Se estiver em perigo agora, ligue 192.")
    return ("Isso precisa de atenção agora. Fique por perto ou peça para alguém de confiança ficar com ela, e "
            "converse com calma, sem julgar. O CVV (188) atende 24 horas, de graça, também quem está cuidando. "
            "Se houver risco imediato, ligue 192.")


def texto_violencia(tratamento: str) -> str:
    return (f"Ninguém pode maltratar {tratamento}. Se estiver em perigo agora, ligue 190. Para pedir ajuda ou "
            f"denunciar, ligue para o Disque 100: é de graça, funciona 24 horas e não precisa se identificar. "
            f"Se quiser que eu avise alguém de confiança, me diga o nome.")
