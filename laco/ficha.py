"""Ficha de saúde: o que os médicos já diagnosticaram e as necessidades do dia a dia.

O Laço NÃO diagnostica. Ele pergunta à família, em 3 partes curtas, e guarda o que ela contou
(diagnósticos já dados pelos médicos, alergias, visão, audição, memória, aparelhos, como anda,
quanto tempo aguenta fora de casa, fralda, deglutição e alimentação).
Com a ficha, o Python monta os pontos de atenção usados em tudo: saídas, comida, água, atividade,
o roteiro da cuidadora e a ficha para o SAMU.
"""
from __future__ import annotations

import re
from typing import Optional

from dataclasses import dataclass

from .modelos import IDS_FICHA, Estado, Familia, InfoSaude, PerfilSaude, Pessoa
from .texto import fmt_duracao, juntar, normalizar, primeira_maiuscula

NOMES_BLOCO = {1: "diagnósticos, alergias, visão, audição e memória", 2: "movimento e tempo fora de casa",
               3: "fralda, engolir e comida"}
AVISO_FICHA = ("A ficha guarda o que os médicos já diagnosticaram e o que a família observa. "
               "O Laço não faz diagnóstico.")
CAMPOS_SIMPLES = ("liberacao_atividade", "mobilidade", "quedas_no_ano", "dores", "usa_fralda", "fralda_periodo",
                  "dificuldade_engolir", "tempo_fora_max_min")
CAMPOS_LISTA = ("condicoes", "alergias", "deficiencias", "aparelhos", "alimentacao")
SEM_NADA = ("nenhum", "nenhuma", "nao", "nada", "null", "none", "nao tem", "nenhum outro", "nenhuma outra")

# Para a pessoa idosa ser "ele": as perguntas e os pontos de atenção trocam o gênero das palavras
TROCAS = {"ela": "ele", "Ela": "Ele", "nela": "nele", "dela": "dele", "sozinha": "sozinho", "sentada": "sentado",
          "alérgica": "alérgico", "cansada": "cansado", "atendida": "atendido", "liberada": "liberado"}


def no_genero(texto: str, idoso: Optional[Pessoa]) -> str:
    if idoso is None or idoso.artigo != "o":
        return texto
    return re.sub(r"\b(" + "|".join(TROCAS) + r")\b", lambda m: TROCAS[m.group(1)], texto)


def de_quem(idoso: Pessoa) -> str:
    """'da Dona Maria', 'do Seu João'."""
    return f"{'do' if idoso.artigo == 'o' else 'da'} {idoso.nome}"


# ---------------------------------------------------------------------------
# As perguntas: uma por vez, numa conversa
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Pergunta:
    id: str
    campos: tuple[str, ...]        # o que a resposta preenche
    texto: str                     # a pergunta ("ela", "nela" viram "ele", "nele" se for um senhor)
    nega: str = ""                 # resposta curta que já responde ("não", "nenhuma", "come de tudo")
    sim_nao: str = ""              # campo que um "sim" ou "não" curto já preenche, sem chamar a IA


PERGUNTAS = [
    Pergunta("diagnosticos", ("condicoes",), "Que problemas de saúde os médicos já diagnosticaram nela?",
             r"^(?:nao|nada|so isso|e so|apenas|so esses|so esse)\b|nenhum outro|nada mais|mais nada|nao tem (?:mais )?"
             r"(?:nada|outro)|^(?:sao )?(?:so|apenas) (?:esses|essas|isso)"),
    Pergunta("alergias", ("alergias",), "Ela tem alergia a algum remédio ou comida?",
             r"^(?:nao|nenhuma|nada)\b|(?:nenhuma|sem|nao tem)(?: outra)? alergi|nenhuma outra|nao tem (?:mais )?nenhuma"),
    Pergunta("sentidos", ("deficiencias", "aparelhos"),
             "Como estão a visão, a audição e a memória dela? Usa óculos, aparelho auditivo ou dentadura?",
             r"(?:enxerga|ouve|escuta) bem|memoria (?:boa|otima|esta boa)|tudo (?:bem|certo|normal|ok)|"
             r"nao usa nada|^(?:nao|nada)\b|esta tudo bem"),
    Pergunta("liberacao", ("liberacao_atividade",),
             "O médico já liberou atividade física pra ela? Pode ser sim, não ou não sei.", sim_nao="liberacao_atividade"),
    Pergunta("mobilidade", ("mobilidade",),
             "E para andar: ela anda sozinha, com apoio (bengala, andador, alguém do lado) ou não anda?"),
    Pergunta("quedas", ("quedas_no_ano",), "Ela caiu alguma vez nos últimos 12 meses?", sim_nao="quedas_no_ano"),
    Pergunta("dores", ("dores",), "Ela sente dor em algum lugar quando se mexe?",
             r"^(?:nao|nada|nenhuma)\b|sem dor|nao sente|nenhuma dor", sim_nao="dores"),
    Pergunta("tempo_fora", ("tempo_fora_max_min",),
             "Quanto tempo ela aguenta fora de casa, numa consulta por exemplo, sem ficar muito cansada?"),
    Pergunta("fralda", ("usa_fralda", "fralda_periodo"), "Ela usa fralda? Se usa, é de dia, à noite ou o tempo todo?",
             sim_nao="usa_fralda"),
    Pergunta("engolir", ("dificuldade_engolir",), "Ela tem dificuldade para engolir comida, líquido ou comprimido?",
             r"engole bem", sim_nao="dificuldade_engolir"),
    Pergunta("comida", ("alimentacao",),
             "Por último: o médico ou a nutricionista deu alguma orientação para a comida? Tipo pouco sal, pouco açúcar "
             "ou comida pastosa.", r"^(?:nao|nada|nenhuma)\b|come de tudo|sem restri|nenhuma orientacao|nao tem"),
]
POR_ID = {p.id: p for p in PERGUNTAS}
TOTAL = len(PERGUNTAS)
assert tuple(p.id for p in PERGUNTAS) == IDS_FICHA
ENDERECO = "endereco"     # pergunta extra (fora da ficha): o número da casa, essencial para o SAMU

REACOES = ["Anotado ✅", "Perfeito, anotei.", "Certo!", "Entendi, obrigado!", "Combinado ✅"]


def respondidas(perfil: PerfilSaude) -> set[str]:
    return set(perfil.perguntas_respondidas)


def proxima(perfil: PerfilSaude, familia: Optional[Familia] = None) -> Optional[str]:
    """A próxima pergunta: primeiro o número da casa (se faltar), depois a ficha, na ordem."""
    if familia is not None and not familia.numero and ENDERECO not in respondidas(perfil):
        return ENDERECO
    return next((p.id for p in PERGUNTAS if p.id not in respondidas(perfil)), None)


def faltam(perfil: PerfilSaude) -> int:
    return sum(1 for p in PERGUNTAS if p.id not in respondidas(perfil))


def texto_pergunta(pid: str, estado: Estado) -> str:
    """'4/11 · O médico já liberou atividade física pra ela?', aproveitando o que o cadastro já sabe."""
    idoso = estado.idoso
    perfil = estado.familia.saude
    if pid == ENDERECO:
        rua = (estado.endereco or {}).get("logradouro")
        return no_genero("Antes da primeira pergunta, uma coisa importante para a ficha do SAMU: qual é o número da "
                         "casa dela" + (f" na {rua}" if rua else "") + "? Se tiver complemento (apto, bloco, fundos) "
                         "ou um ponto de referência, me fala também 🏠", idoso)
    p = POR_ID[pid]
    texto = p.texto
    if pid == "diagnosticos" and perfil.condicoes:
        texto += f" Pelo cadastro, tenho {juntar(perfil.condicoes)}. Tem mais algum?"
    elif pid == "alergias" and perfil.alergias:
        texto = f"E alergia: já anotei {juntar(perfil.alergias)}. Tem mais alguma, a remédio ou comida?"
    numero = [q.id for q in PERGUNTAS].index(pid) + 1
    return no_genero(f"{numero}/{TOTAL} · {texto}", idoso)


def texto_inicio(estado: Estado, pessoa: Pessoa) -> list[str]:
    """As primeiras bolhas, quando a ficha ainda está em branco. Na primeira conversa de todas, o Laço se apresenta
    (quem é e o que faz); depois, vai direto ao ponto. Cada ideia na sua bolha, e a pergunta vem sozinha no fim."""
    from .identidade import apresentacao   # aqui dentro: evita ciclo de importação
    idoso = estado.idoso
    como = (f"São {TOTAL} perguntas rápidas, uma de cada vez, e pode responder do seu jeito, até por áudio. Eu não "
            "faço diagnóstico: só anoto o que os médicos já disseram e o que vocês observam.")
    saude = f"quero conhecer a saúde {'dele' if idoso.artigo == 'o' else 'dela'}"
    if any(m.de == "laco" and m.para == pessoa.id for m in estado.mensagens):
        return [f"Oi, {pessoa.nome}! 😊 Para cuidar bem {de_quem(idoso)} com vocês, {saude}. {como}"]
    return [apresentacao(pessoa.nome, de_quem(idoso)), f"Para começar, {saude}. {como}"]


def texto_continuar(estado: Estado) -> str:
    n = faltam(estado.familia.saude)
    return (f"Vamos continuar a ficha de saúde {de_quem(estado.idoso)}? "
            + (f"Faltam só {n} perguntas 😊" if n > 1 else "Falta só uma pergunta 😊" if n == 1 else ""))


def ler_numero_casa(texto: str) -> Optional[tuple[str, Optional[str]]]:
    """'É o 120, casa 2, perto da padaria' -> ('120', 'casa 2, perto da padaria')."""
    t = (texto or "").strip()
    m = re.search(r"\b(\d{1,5}[A-Za-z]?)\b", t)
    if not m:
        return None if not re.search(r"\bs/?n\b|sem n[uú]mero", t, re.I) else ("s/n", None)
    resto = (t[:m.start()] + " " + t[m.end():]).strip(" ,.-")
    resto = re.sub(r"^(?:e\s+)?(?:o\s+)?(?:numero|n[uú]mero|n[º°o]\.?)\s*(?:e|é)?\s*", "", resto, flags=re.I).strip(" ,.-")
    resto = re.sub(r"^(?:[ée]|fica|mora)\s+(?:o|no|na)?\s*", "", resto, flags=re.I).strip(" ,.-")
    return m.group(1), (resto or None)


def parece_numero_casa(texto: str) -> bool:
    """'120, casa 2', 'É o 45 B', 'sem número': parece resposta à pergunta do número da casa? Uma mensagem sobre
    outra coisa ('consulta quinta, dia 26, às 14h') não pode virar número da casa."""
    t = normalizar(texto)
    if re.search(r"\bs/?n\b|sem numero", t):
        return True
    ws = t.split()
    if not ws or len(ws) > 12:
        return False
    if re.search(r"\bdia \d|\d+ ?h\b|\bas \d|\bhoras?\b|consulta|exame|remedio|comprimido|fralda|caixa|pacote|"
                 r"segunda|terca|quarta|quinta|sexta|sabado|domingo|amanha|semana|\d+/\d+", t):
        return False
    m = re.search(r"\b\d{1,5}[a-z]?\b", t)
    if not m:
        return False
    antes = t[:m.start()].split()
    return len(antes) <= 3 or bool(re.search(r"(?:numero|n|no|casa|apto|ap|bloco|lote)\s*$", t[:m.start()]))


def resposta_curta(pid: str, texto: str) -> Optional[dict]:
    """Respostas curtas que o Python entende sozinho (sem gastar a IA): 'sim', 'não', 'não sei', 'nenhuma'.
    Devolve os campos a preencher ({} = respondeu sem nada a anotar) ou None (precisa da IA)."""
    from .coordenador import classificar_sim_nao  # aqui dentro: evita ciclo de importação
    p = POR_ID.get(pid)
    if p is None:
        return None
    t = normalizar(texto)
    if len(t.split()) > 6:
        return None
    if p.id == "liberacao" and re.search(r"\bnao sei\b|nao sabemos|nunca perguntamos|nao lembro", t):
        return {"liberacao_atividade": "nao_sei"}
    if p.id == "tempo_fora":
        minutos = ler_duracao(t)
        if minutos:
            return {"tempo_fora_max_min": minutos}
    sim = classificar_sim_nao(texto)
    if p.id == "fralda":
        periodo = ("noite" if re.search(r"\bnoite\b|dormir", t) else
                   "sempre" if re.search(r"sempre|o dia (?:todo|inteiro)|o tempo todo", t) else
                   "dia" if re.search(r"\bde dia\b|durante o dia", t) else None)
        if periodo and sim is not False:
            return {"usa_fralda": True, "fralda_periodo": periodo}
    if p.sim_nao and sim is not None:
        if p.sim_nao == "liberacao_atividade":
            return {"liberacao_atividade": "sim" if sim else "nao"}
        if p.sim_nao == "dores":
            if not sim:
                return {}
            onde = re.search(r"\b(?:no|na|nos|nas) [a-z]+(?: [a-z]+)?", t)
            return {"dores": f"dor {onde.group(0)}" if onde else "sente dor ao se mexer"}
        return {p.sim_nao: sim}
    if p.nega and re.search(p.nega, t) and not re.search(r"\d", t):
        if p.id == "engolir":
            return {"dificuldade_engolir": False}
        if p.id == "comida" and re.search(r"come de tudo", t):
            return {"alimentacao": ["come de tudo"]}
        return {}
    return None


NUMEROS_FALADOS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "meia": 0.5}


def ler_duracao(t: str) -> Optional[int]:
    """'umas 2 horas' -> 120; 'no máximo 1 hora' -> 60; 'hora e meia' -> 90; '40 minutos' -> 40."""
    t = normalizar(t)
    if re.search(r"\b(?:uma )?hora e meia\b", t) and not re.search(r"\d", t):
        return 90
    m = re.search(r"(\d+(?:[.,]\d+)?|uma?|dois|duas|tres|quatro|cinco|seis|meia) ?(horas?|h\b|minutos?|min\b)( e meia)?", t)
    if not m:
        return None
    numero = m.group(1)
    valor = NUMEROS_FALADOS.get(numero) or float(numero.replace(",", "."))
    minutos = valor * (60 if m.group(2).startswith("h") else 1) + (30 if m.group(3) else 0)
    return int(minutos) if 10 <= minutos <= 12 * 60 else None


NAO_SABE = r"^(?:nao sei|nao sabemos|nao lembro|nao me lembro|nao tenho certeza|sei la|nao faco ideia)\b"


def nao_sabe(texto: str) -> bool:
    """'Não sei', 'não lembro': responde a pergunta (fica anotado que a família não sabe), sem chamar a IA."""
    t = normalizar(texto)
    return len(t.split()) <= 6 and bool(re.search(NAO_SABE, t))


def marcar(perfil: PerfilSaude, *pids: str) -> None:
    for pid in pids:
        if pid and pid not in perfil.perguntas_respondidas:
            perfil.perguntas_respondidas.append(pid)


DE_PASSAGEM = {"alergias": r"(?:nenhuma|sem|nao tem)(?: outra)? alergi",
               "comida": r"come de tudo|sem restricao|nenhuma orientacao",
               "engolir": r"engole bem"}


def marcar_pelo_que_ja_sabe(perfil: PerfilSaude, texto: str = "") -> list[str]:
    """Perguntas que a resposta já cobriu (ex.: contou da fralda junto com a comida). Diagnósticos e alergias
    só contam quando respondidos, porque o cadastro pode estar incompleto."""
    t = normalizar(texto)
    novas = []
    for p in PERGUNTAS:
        if p.id in perfil.perguntas_respondidas:
            continue
        conhecido = all(_tem_valor(getattr(perfil, c)) for c in p.campos if c != "fralda_periodo")
        if p.id in ("diagnosticos", "alergias"):
            conhecido = False
        if p.id == "sentidos":
            conhecido = bool(perfil.deficiencias or perfil.aparelhos)
        # dito de passagem numa frase maior: só frases específicas contam (um "não" solto é de outra pergunta)
        negou = bool(t and p.id in DE_PASSAGEM and re.search(DE_PASSAGEM[p.id], t) and len(t.split()) > 3)
        if conhecido or negou:
            marcar(perfil, p.id)
            novas.append(p.id)
    return novas


def _tem_valor(valor) -> bool:
    return valor not in (None, "", [])


def reacao(pid: Optional[str], perfil: PerfilSaude, frases: list[str], contador: int,
           idoso: Optional[Pessoa] = None) -> str:
    """Uma reação curta e humana à resposta (varia para não ficar robótico)."""
    if pid == "quedas" and perfil.quedas_no_ano:
        base = "Sinto muito pela queda 💛 Vou incluir cuidados para evitar outra."
    elif pid == "quedas" and perfil.quedas_no_ano is False:
        base = "Que bom! 🙌"
    elif pid == "liberacao" and perfil.liberacao_atividade == "nao_sei":
        base = "Sem problema! Anoto essa pergunta para a próxima consulta 📝"
    elif pid == "liberacao" and perfil.liberacao_atividade == "nao":
        base = "Tudo bem. Então vou sugerir só movimentos leves do dia a dia."
    elif pid == "liberacao" and perfil.liberacao_atividade == "sim":
        base = "Ótimo! Com a liberação do médico, dá para montar um plano de movimento 💪"
    elif pid == "alergias" and not frases:
        base = (f"Certo, então fica só {juntar(perfil.alergias)} ✅" if perfil.alergias else "Certo, nenhuma alergia ✅")
    elif pid == "diagnosticos" and not frases:
        base = "Certo, fico com esses ✅"
    elif pid == "mobilidade" and perfil.mobilidade == "sozinha":
        base = "Que bom que ela anda sozinha! 🚶"
    elif pid == "mobilidade" and perfil.mobilidade == "com_apoio":
        base = "Entendi. Vou planejar tudo pensando nisso."
    elif pid == "tempo_fora" and perfil.tempo_fora_max_min:
        base = "Combinado, vou planejar as saídas para não passar disso."
    elif pid == "fralda" and perfil.usa_fralda:
        base = "Anotado. Vou cuidar da conta das fraldas e lembrar de levar uma extra nas saídas."
    elif pid == "engolir" and perfil.dificuldade_engolir:
        base = "Entendi. Vou avisar quem cuida para ter atenção nas refeições."
    elif pid == "engolir" and perfil.dificuldade_engolir is False:
        base = "Que bom! 😊"
    elif pid == "fralda" and perfil.usa_fralda is False:
        base = "Certo, sem fralda ✅"
    else:
        base = REACOES[contador % len(REACOES)]
    if frases and pid not in ("quedas", "liberacao", "tempo_fora", "fralda", "engolir", "mobilidade"):
        base += f" {primeira_maiuscula('; '.join(frases))}."
    return no_genero(base, idoso)


APOIOS_ANDAR = {"bengala", "andador", "cadeira de rodas", "muleta", "muletas"}


def resumo_visual(perfil: PerfilSaude, idoso: Pessoa) -> str:
    """A ficha numa mensagem curta e visual (para a conversa)."""
    linhas = [f"📋 *Ficha de saúde {de_quem(idoso)}*"]
    if perfil.idade:
        linhas.append(f"👤 {perfil.idade} anos")
    if perfil.condicoes:
        linhas.append(f"🩺 {primeira_maiuscula(juntar(perfil.condicoes))}")
    if perfil.alergias:
        linhas.append(f"⚠️ Alergia: {juntar(perfil.alergias)}")
    apoios = [a for a in perfil.aparelhos if normalizar(a) in APOIOS_ANDAR]
    sentidos = [a for a in perfil.aparelhos if a not in apoios] + perfil.deficiencias
    if sentidos:
        linhas.append(f"👓 {primeira_maiuscula(' · '.join(sentidos))}")
    movimento = {"sozinha": "anda sozinha", "com_apoio": "anda com apoio", "nao_anda": "não anda"}.get(
        perfil.mobilidade or "")
    if movimento and apoios:
        movimento += f" ({juntar(apoios)})"
    if movimento:
        extra = []
        if perfil.quedas_no_ano is not None:
            extra.append("caiu no último ano" if perfil.quedas_no_ano else "sem quedas no último ano")
        if perfil.liberacao_atividade == "sim":
            extra.append("liberada para atividade")
        linhas.append(f"🚶 {primeira_maiuscula(' · '.join([movimento] + extra))}")
    if perfil.dores:
        linhas.append(f"🤕 {primeira_maiuscula(perfil.dores)}")
    if perfil.tempo_fora_max_min:
        linhas.append(f"⏱️ Aguenta cerca de {fmt_duracao(perfil.tempo_fora_max_min)} fora de casa")
    if perfil.usa_fralda is not None:
        linhas.append(f"🧷 {primeira_maiuscula(_fralda(perfil))}")
    comida = []
    if perfil.dificuldade_engolir is not None:
        comida.append("tem dificuldade para engolir" if perfil.dificuldade_engolir else "engole bem")
    if perfil.alimentacao:
        comida.append(juntar(perfil.alimentacao))
    if comida:
        linhas.append(f"🍽️ {primeira_maiuscula(' · '.join(comida))}")
    for nota in perfil.observacoes[-2:]:
        linhas.append(f"📝 {nota}")
    return no_genero("\n".join(linhas), idoso)


def _juntar_lista(atual: list[str], novos: list[str]) -> bool:
    """Junta sem repetir: "pressão" não entra se já há "pressão alta"; "diabetes tipo 2" troca "diabetes"."""
    mudou = False
    for n in novos:
        alvo = normalizar(n)
        if not alvo or alvo in SEM_NADA:
            continue
        existentes = [normalizar(x) for x in atual]
        if any(alvo in e for e in existentes):
            continue
        menor = next((i for i, e in enumerate(existentes) if e in alvo), None)
        if menor is not None:
            atual[menor] = n.strip()
        else:
            atual.append(n.strip())
        mudou = True
    return mudou


def aplicar(perfil: PerfilSaude, info: InfoSaude) -> list[str]:
    """Copia para a ficha o que a resposta trouxe. Devolve os campos que mudaram."""
    mudou = []
    for campo in CAMPOS_SIMPLES:
        valor = getattr(info, campo, None)
        if valor is not None and valor != getattr(perfil, campo):
            setattr(perfil, campo, valor)
            mudou.append(campo)
    if info.usa_fralda is False and perfil.fralda_periodo is not None:
        perfil.fralda_periodo = None
    if info.fralda_periodo and perfil.usa_fralda is None:
        perfil.usa_fralda = True
        mudou.append("usa_fralda")
    for campo in CAMPOS_LISTA:
        if _juntar_lista(getattr(perfil, campo), getattr(info, campo) or []):
            mudou.append(campo)
    return mudou


PADRAO_SO_NAO = re.compile(r"^(?:nao|nada|nenhum|nenhuma)\b|nao tem (?:mais )?nada|nada mais|mais nada|so isso|"
                           r"nenhum outro|nenhuma outra|ta tudo bem|esta tudo bem")


def so_nao(texto: str) -> bool:
    """'Não', 'nada', 'não tem mais nada': uma resposta curta e negativa."""
    t = normalizar(texto)
    return len(t.split()) <= 12 and bool(PADRAO_SO_NAO.search(t))

def _fralda(perfil: PerfilSaude) -> str:
    if perfil.usa_fralda is False:
        return "não usa fralda"
    return {"noite": "usa fralda à noite", "dia": "usa fralda de dia", "sempre": "usa fralda o tempo todo"}.get(
        perfil.fralda_periodo or "", "usa fralda")


def descrever(perfil: PerfilSaude, campos: list[str], idoso: Optional[Pessoa] = None) -> list[str]:
    """O que mudou, em português: para confirmar à família o que foi anotado."""
    frases: list[str] = []
    for campo in dict.fromkeys(campos):
        if campo == "condicoes":
            frases.append(f"diagnósticos: {juntar(perfil.condicoes)}")
        elif campo == "alergias":
            frases.append(f"alergias: {juntar(perfil.alergias)}")
        elif campo == "deficiencias":
            frases.append(juntar(perfil.deficiencias))
        elif campo == "aparelhos":
            frases.append(f"usa {juntar(perfil.aparelhos)}")
        elif campo == "liberacao_atividade":
            frases.append({"sim": "o médico liberou atividade física", "nao": "o médico não liberou atividade física",
                           "nao_sei": "ainda não sabem se o médico libera atividade física"}[perfil.liberacao_atividade])
        elif campo == "mobilidade":
            frases.append({"sozinha": "anda sozinha", "com_apoio": "anda com apoio",
                           "nao_anda": "não anda"}[perfil.mobilidade])
        elif campo == "quedas_no_ano":
            frases.append("caiu no último ano" if perfil.quedas_no_ano else "não caiu no último ano")
        elif campo == "dores" and perfil.dores:
            frases.append(perfil.dores)
        elif campo == "tempo_fora_max_min" and perfil.tempo_fora_max_min:
            frases.append(f"aguenta cerca de {fmt_duracao(perfil.tempo_fora_max_min)} fora de casa")
        elif campo in ("usa_fralda", "fralda_periodo"):
            texto = _fralda(perfil)
            if texto not in frases:
                frases.append(texto)
        elif campo == "dificuldade_engolir":
            frases.append("tem dificuldade para engolir" if perfil.dificuldade_engolir
                          else "não tem dificuldade para engolir")
        elif campo == "alimentacao":
            frases.append(f"comida: {juntar(perfil.alimentacao)}")
    return [no_genero(f, idoso) for f in frases if f]


# ---------------------------------------------------------------------------
# o que a ficha muda no cuidado
# ---------------------------------------------------------------------------
def tem(lista: list[str], *palavras: str) -> bool:
    texto = normalizar(" ".join(lista))
    return any(p in texto for p in palavras)


def ouve_pouco(perfil: PerfilSaude) -> bool:
    return tem(perfil.deficiencias, "ouv", "surd", "audic", "escut") or tem(perfil.aparelhos, "auditiv")


def enxerga_pouco(perfil: PerfilSaude) -> bool:
    return tem(perfil.deficiencias, "enxerg", "visao", "vista", "cego", "catarata", "glaucoma")


def esquece(perfil: PerfilSaude) -> bool:
    return tem(perfil.deficiencias + perfil.condicoes, "esquec", "memoria", "demencia", "alzheimer", "confus")


def cansa_rapido(perfil: PerfilSaude) -> bool:
    limite = perfil.tempo_fora_max_min
    return perfil.mobilidade in ("com_apoio", "nao_anda") or bool(limite and limite <= 150)


def pontos_de_atencao(perfil: PerfilSaude, idoso: Optional[Pessoa] = None) -> list[str]:
    """Regras fixas: o que a ficha muda no cuidado do dia a dia."""
    p: list[str] = []
    if perfil.alergias and not tem(perfil.alergias, "nenhuma"):
        p.append(f"Alergia: {juntar(perfil.alergias)}. Avisar em toda consulta, na farmácia e ao SAMU.")
    if tem(perfil.condicoes, "pressao", "hipertens"):
        p.append("Pressão alta: comida com pouco sal e remédio sempre no horário.")
    if tem(perfil.condicoes, "diabet"):
        p.append("Diabetes: refeições em horários regulares, sem ficar muitas horas sem comer; levar lanche nas saídas.")
    if ouve_pouco(perfil):
        p.append("Ouve pouco: falar de frente e devagar; preferir mensagens escritas.")
    if enxerga_pouco(perfil):
        p.append("Enxerga pouco: casa bem iluminada, caminho livre de tapetes, letras grandes.")
    if esquece(perfil):
        p.append("Esquece as coisas: lembretes curtos e conferência de outra pessoa para os remédios (regra do Laço).")
    if perfil.mobilidade == "com_apoio":
        p.append("Anda com apoio: saídas curtas; pedir cadeira de rodas na entrada se o trajeto for longo.")
    elif perfil.mobilidade == "nao_anda":
        p.append("Não anda: mudar de posição a cada 2 horas e cuidar da pele; combinar os cuidados com a equipe de saúde.")
    if perfil.quedas_no_ano:
        p.append("Caiu no último ano: tirar tapetes soltos, luz acesa à noite e barra de apoio no banheiro.")
    if perfil.dores:
        p.append(f"Dor ao se mexer ({perfil.dores}): respeitar o limite dela e contar ao médico se piorar.")
    if perfil.tempo_fora_max_min:
        p.append(f"Aguenta cerca de {fmt_duracao(perfil.tempo_fora_max_min)} fora de casa: saídas curtas, com no "
                 f"máximo 1 parada extra.")
    if perfil.usa_fralda:
        if perfil.fralda_periodo == "noite":
            p.append("Usa fralda à noite: fralda limpa antes de dormir, pele sempre seca; levar uma extra nas saídas.")
        else:
            p.append("Usa fralda: trocar a cada 3 a 4 horas ou quando molhar, pele sempre seca; levar fralda extra "
                     "nas saídas.")
    if perfil.dificuldade_engolir:
        p.append("Dificuldade para engolir: comer sentada e reta, devagar, com a comida que o médico ou o "
                 "fonoaudiólogo orientou. Engasgo que não passa: ligue 192.")
    if perfil.alimentacao:
        p.append(f"Comida: {juntar(perfil.alimentacao)}.")
    p.append("Água: a pessoa idosa sente menos sede, então é preciso oferecer água várias vezes ao dia.")
    return [no_genero(x, idoso) for x in p]


def faltando(perfil: PerfilSaude) -> list[str]:
    return [NOMES_BLOCO[b] for b in (1, 2, 3) if b not in perfil.blocos_respondidos]


def linhas_ficha(perfil: PerfilSaude, idoso: Optional[Pessoa] = None) -> list[tuple[str, str]]:
    """(rótulo, valor) de cada parte da ficha que já tem resposta: para a tela e para o resumo."""
    linhas: list[tuple[str, str]] = []
    if perfil.idade:
        linhas.append(("Idade", f"{perfil.idade} anos"))
    linhas.append(("Diagnósticos informados", juntar(perfil.condicoes) if perfil.condicoes else "ainda não informados"))
    linhas.append(("Alergias", juntar(perfil.alergias) if perfil.alergias else "nenhuma informada"))
    if perfil.deficiencias:
        linhas.append(("Visão, audição e memória", juntar(perfil.deficiencias)))
    if perfil.aparelhos:
        linhas.append(("Usa", juntar(perfil.aparelhos)))
    movimento = {"sozinha": "anda sozinha", "com_apoio": "anda com apoio", "nao_anda": "não anda"}.get(
        perfil.mobilidade or "")
    if movimento:
        if perfil.quedas_no_ano is not None:
            movimento += ", caiu no último ano" if perfil.quedas_no_ano else ", sem quedas no último ano"
        linhas.append(("Movimento", movimento))
    if perfil.liberacao_atividade:
        linhas.append(("Atividade física", {"sim": "liberada pelo médico", "nao": "não liberada pelo médico",
                                            "nao_sei": "ainda sem liberação do médico"}[perfil.liberacao_atividade]))
    if perfil.dores:
        linhas.append(("Dores", perfil.dores))
    if perfil.tempo_fora_max_min:
        linhas.append(("Fora de casa", f"aguenta cerca de {fmt_duracao(perfil.tempo_fora_max_min)}"))
    if perfil.usa_fralda is not None:
        linhas.append(("Fralda", _fralda(perfil)))
    if perfil.dificuldade_engolir is not None:
        linhas.append(("Engolir", "tem dificuldade" if perfil.dificuldade_engolir else "sem dificuldade"))
    if perfil.alimentacao:
        linhas.append(("Comida", juntar(perfil.alimentacao)))
    return [(rotulo, no_genero(valor, idoso)) for rotulo, valor in linhas]


def resumo(perfil: PerfilSaude, idoso: Pessoa) -> str:
    """A ficha em texto, para mandar na conversa."""
    linhas = [f"Ficha de saúde {de_quem(idoso)}:"]
    linhas += [f"• {rotulo}: {valor}" for rotulo, valor in linhas_ficha(perfil, idoso)]
    linhas.append("Pontos de atenção:")
    linhas += [f"• {x}" for x in pontos_de_atencao(perfil, idoso)]
    falta = faltando(perfil)
    if falta:
        linhas.append(f"Ainda falta saber: {juntar(falta)}.")
    linhas.append(AVISO_FICHA)
    return "\n".join(linhas)
