"""Relógio e sensores: o que o Laço faz quando o relógio da pessoa idosa manda um evento.

O relógio (ou outro aparelho já certificado) mede e detecta; o Laço organiza a resposta da família. Tudo aqui é
regra fixa do Python, sem IA, como as outras proteções do Guardião:

- QUEDA: o relógio percebeu uma possível queda. O Laço pergunta à pessoa idosa se ela está bem e espera um pouco
  (QUEDA_ESPERA_SEGUNDOS, padrão 60). "Estou bem" fecha o caso e avisa a responsável com calma. Sem resposta, ou
  com "caí", "socorro", "não consigo levantar", vira emergência: a família é avisada na hora, com o lugar no mapa
  (se o relógio mandou), e o alerta fica fixado até alguém dizer que resolveu.
- SOS: o botão de emergência do relógio. Funciona como o botão 🚨 da tela.
- SINAIS: batimentos (por minuto) e oxigenação do sangue (%). Uma medição fora do limite pode ser erro do sensor;
  duas seguidas, em até 15 minutos, viram aviso para a responsável e a cuidadora. O Laço NUNCA interpreta: diz o
  que o relógio mediu, qual é o limite e quando ligar 192.
- STATUS: bateria e relógio no pulso. Sem bateria ou fora do pulso, o relógio não percebe queda: o Laço avisa.

Os limites padrão são gerais e conservadores. O certo é o médico da pessoa idosa definir os dela.
"""
from __future__ import annotations

import math

import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Optional

from .modelos import LeituraSinal, Mensagem, Pessoa, QuedaPendente, Relogio
from .rede import do_da
from .texto import fmt_hora, normalizar

if TYPE_CHECKING:
    from .coordenador import Coordenador

GUARDAR_DIAS = 7
MAX_LEITURAS = 3000
JANELA_CONFIRMA = timedelta(minutes=15)     # duas medições fora do limite nesse intervalo viram aviso
REPETIR_ALERTA = timedelta(hours=2)         # o mesmo aviso de sinal não se repete antes disso
BATERIA_FRACA = 15                          # %
SEM_CONTATO = timedelta(hours=3)

# A resposta da pessoa idosa depois do "a senhora está bem?"
ESTA_BEM = (r"^(?:sim\b|(?:eu )?(?:to|tou|estou) (?:bem|otima|otimo)|ta tudo bem|tudo (?:bem|certo)|"
            r"nao cai|nao foi nada|foi nada|foi so o relogio|alarme falso|ok\b|tranquil)")
PRECISA_AJUDA = (r"\bcai\b|\bcaido\b|\bcaida\b|socorro|ajuda|machuc|nao consigo levantar|nao (?:to|tou|estou) bem|"
                 r"\bdor\b|\bdoi\b|^nao\b")

NOMES_SINAIS = {"fc": "batimentos", "spo2": "oxigenação"}


def pronome(p: Pessoa) -> str:
    return {"o": "ele", "a": "ela"}.get(p.artigo, p.nome)


def tempo_espera(segundos: int) -> str:
    if segundos % 60 == 0:
        minutos = segundos // 60
        return "1 minuto" if minutos == 1 else f"{minutos} minutos"
    return f"{segundos} segundos"


def link_mapa(lat: Optional[float], lon: Optional[float]) -> str:
    return f"https://www.google.com/maps?q={lat:.6f},{lon:.6f}" if lat is not None and lon is not None else ""


def quem_cuida(c: "Coordenador") -> list[Pessoa]:
    """Quem recebe os avisos do relógio: a responsável e a cuidadora (se não houver, toda a rede)."""
    pessoas = c.estado.pessoas_com_papel("responsavel", "cuidador")
    return pessoas or [p for p in c.estado.familia.pessoas if p.id != c.estado.idoso.id]


# ----------------------------------------------------------------------------------------------------------------
# entrada: um evento do relógio
# ----------------------------------------------------------------------------------------------------------------
def receber(c: "Coordenador", evento: dict) -> list[Mensagem]:
    """Um evento do relógio: {"tipo": "queda" | "sos" | "sinais" | "status", ...}. Lança ValueError se o evento
    vier errado (o servidor devolve 400)."""
    e = c.estado
    agora = e.agora()
    tipo = str(evento.get("tipo", "")).strip().lower()
    # Queda e SOS valem mesmo que a posição ou a bateria venham quebradas: o Laço usa o que der e ignora o resto.
    lat, lon = posicao(evento.get("lat"), evento.get("lon"))
    _atualizar_relogio(c, evento, agora)
    if tipo == "queda":
        return queda(c, lat, lon)
    if tipo == "sos":
        return c.emergencia_aqui(e.idoso.id, lat, lon, locais=evento.get("_locais"))
    if tipo == "sinais":
        fc, spo2 = _numero(evento.get("fc")), _numero(evento.get("spo2"))
        if fc is None and spo2 is None:
            raise ValueError("o evento de sinais precisa de fc e/ou spo2")
        if fc is not None and not 20 <= fc <= 250:
            raise ValueError("fc fora da faixa possível (20 a 250)")
        if spo2 is not None and not 50 <= spo2 <= 100:
            raise ValueError("spo2 fora da faixa possível (50 a 100)")
        return sinais(c, fc, spo2, bool(evento.get("em_repouso", True)))
    if tipo == "status":
        return []
    raise ValueError(f"tipo de evento desconhecido: {tipo or '(vazio)'}")


def _numero(valor) -> Optional[float]:
    """Um número de verdade (nem texto, nem verdadeiro/falso, nem "nan" ou "infinito"). Lança ValueError se não for."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, bool):
        raise ValueError(f"número inválido: {valor}")
    try:
        numero = float(valor)
    except (TypeError, ValueError) as erro:
        raise ValueError(f"número inválido: {valor}") from erro
    if not math.isfinite(numero):
        raise ValueError(f"número inválido: {valor}")
    return numero


def numero_ou_nada(valor) -> Optional[float]:
    try:
        return _numero(valor)
    except ValueError:
        return None


def posicao(lat, lon) -> tuple[Optional[float], Optional[float]]:
    """A posição só vale se as duas coordenadas existirem e fizerem sentido; senão, fica sem posição."""
    lat, lon = numero_ou_nada(lat), numero_ou_nada(lon)
    if lat is None or lon is None or not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return None, None
    return lat, lon


def _atualizar_relogio(c: "Coordenador", evento: dict, agora: datetime) -> None:
    r = c.estado.relogio or Relogio()
    r.ultimo_contato = agora
    bateria = numero_ou_nada(evento.get("bateria"))
    if bateria is not None:
        r.bateria = max(0, min(100, int(bateria)))
    if evento.get("no_pulso") is not None:
        r.no_pulso = bool(evento["no_pulso"])
    c.estado.relogio = r


# ----------------------------------------------------------------------------------------------------------------
# queda
# ----------------------------------------------------------------------------------------------------------------
def queda(c: "Coordenador", lat: Optional[float] = None, lon: Optional[float] = None) -> list[Mensagem]:
    e = c.estado
    if e.queda_pendente is not None:            # já está esperando a resposta: o relógio repetiu o aviso
        return []
    agora = e.agora()
    idoso = e.idoso
    espera = c.config.queda_espera_segundos
    e.queda_pendente = QuedaPendente(desde=agora, prazo=agora + timedelta(seconds=espera), lat=lat, lon=lon)
    tratamento = c._tratamento()
    texto = (f"🚨 {idoso.nome}, o relógio percebeu uma possível queda. {tratamento[:1].upper()}{tratamento[1:]} "
             f"está bem? Responda *estou bem*. Se eu não tiver resposta em {tempo_espera(espera)}, aviso a família.")
    c._diario("alerta", idoso.id, "possível queda percebida pelo relógio; perguntei se está bem")
    return [c._msg("laco", idoso.id, texto, tipo="urgencia",
                   bastidores=[f"Relógio: possível queda às {fmt_hora(agora.time())}. Regra fixa do Python (sem IA): "
                               f"pergunta à pessoa idosa e espera {tempo_espera(espera)} antes de avisar a família."])]


def resposta_da_idosa(c: "Coordenador", texto: str, b: list[str]) -> Optional[list[Mensagem]]:
    """Com uma queda esperando resposta, o que a pessoa idosa escreveu: "estou bem" fecha; "caí", "socorro",
    "não consigo levantar" avisa a família na hora. Outra coisa: segue o fluxo normal (e o prazo continua correndo)."""
    e = c.estado
    q = e.queda_pendente
    if q is None:
        return None
    t = normalizar(texto)
    idoso = e.idoso
    if re.search(ESTA_BEM, t) and not re.search(r"socorro|ajuda|machuc|\bdor\b|\bdoi\b", t):
        e.queda_pendente = None
        hora = fmt_hora(q.desde.time())
        b.append("Relógio: a pessoa idosa respondeu que está bem. Queda fechada sem emergência; a responsável "
                 "recebe um aviso calmo.")
        c._diario("alerta", idoso.id, f"possível queda das {hora}: disse que está bem")
        msgs = [c._msg("laco", idoso.id, f"Que bom, {idoso.nome}! 💛 Se sentir alguma dor mais tarde, me conte.",
                       tipo="aviso", bastidores=b)]
        for p in e.pessoas_com_papel("responsavel"):
            msgs.append(c._msg("laco", p.id,
                               f"⌚ O relógio {do_da(idoso)} percebeu uma possível queda às {hora}. {idoso.nome} "
                               f"respondeu que está bem. Vale ligar mais tarde para conferir.",
                               tipo="aviso", bastidores=["Relógio: aviso calmo, a queda foi fechada pela própria "
                                                         "pessoa idosa."]))
        return msgs
    if re.search(PRECISA_AJUDA, t):
        b.append("Relógio: depois da possível queda, a pessoa idosa pediu ajuda. Emergência na hora, sem esperar o "
                 "prazo.")
        return escalar(c, "disse que precisa de ajuda", b)
    return None


def checar_prazo(c: "Coordenador", agora: Optional[datetime] = None) -> list[Mensagem]:
    """Chamado pela rotina (a cada 15 segundos): passou o prazo sem resposta, a família é avisada."""
    e = c.estado
    q = e.queda_pendente
    agora = agora or e.agora()
    if q is None or agora < q.prazo:
        return []
    espera = int((q.prazo - q.desde).total_seconds())
    return escalar(c, f"não respondeu em {tempo_espera(espera)}",
                   ["Relógio: passou o prazo sem resposta da pessoa idosa. Regra fixa: emergência para a família."])


def escalar(c: "Coordenador", motivo: str, b: list[str]) -> list[Mensagem]:
    e = c.estado
    q = e.queda_pendente
    if q is None:
        return []
    e.queda_pendente = None                      # a localização deixa de ficar guardada aqui
    idoso = e.idoso
    hora = fmt_hora(q.desde.time())
    onde = link_mapa(q.lat, q.lon)
    aviso = (f"🚨 O relógio {do_da(idoso)} percebeu uma possível queda às {hora} e {pronome(idoso)} {motivo}. "
             f"Ligue agora para {pronome(idoso)}. Se não atender, vá até {pronome(idoso)} ou ligue 192.")
    if onde:
        aviso += f"\n📍 Onde: {onde}"
    msgs = [c._msg("laco", idoso.id, "🚨 Estou avisando a família agora. Se puder, ligue 192.", tipo="urgencia",
                   bastidores=b)]
    from . import emergencia                      # aqui dentro: emergencia importa modelos, sem ciclo
    for p in e.familia.pessoas:
        if p.id == idoso.id or p.papel not in ("responsavel", "rede", "cuidador"):
            continue
        msgs.append(c._msg("laco", p.id, aviso, tipo="urgencia",
                           bastidores=["Aviso automático do relógio (regra fixa, sem IA)."]))
    for p in e.pessoas_com_papel("responsavel"):
        msgs += c._bolhas(p.id, [emergencia.ficha_visual(e)], ["Ficha para o SAMU, montada pelo Python."],
                          tipo="aviso")
    c._diario("alerta", idoso.id, f"possível queda das {hora}: {motivo}; família avisada")
    c.abrir_emergencia(idoso.id, "possível queda percebida pelo relógio")
    return msgs


# ----------------------------------------------------------------------------------------------------------------
# sinais: batimentos e oxigenação
# ----------------------------------------------------------------------------------------------------------------
def fora_do_limite(c: "Coordenador", leitura: LeituraSinal) -> Optional[str]:
    """'alto' / 'baixo' se a medição saiu do limite; None se está dentro."""
    lim = c.estado.limites
    if leitura.tipo == "fc":
        if not leitura.em_repouso:          # batimento alto andando ou na atividade física é esperado
            return "baixo" if leitura.valor < lim.fc_min else None
        if leitura.valor > lim.fc_max:
            return "alto"
        if leitura.valor < lim.fc_min:
            return "baixo"
        return None
    return "baixo" if leitura.valor < lim.spo2_min else None


def sinais(c: "Coordenador", fc: Optional[float], spo2: Optional[float], em_repouso: bool = True) -> list[Mensagem]:
    e = c.estado
    agora = e.agora()
    novas: list[LeituraSinal] = []
    for tipo, valor in (("fc", fc), ("spo2", spo2)):
        if valor is not None:
            novas.append(LeituraSinal(quando=agora, tipo=tipo, valor=round(valor), em_repouso=em_repouso))
    anteriores = {t: next((l for l in reversed(e.sinais) if l.tipo == t), None) for t in ("fc", "spo2")}
    e.sinais += novas
    limite_dias = agora - timedelta(days=GUARDAR_DIAS)
    e.sinais = [l for l in e.sinais if l.quando >= limite_dias][-MAX_LEITURAS:]
    msgs: list[Mensagem] = []
    for leitura in novas:
        direcao = fora_do_limite(c, leitura)
        anterior = anteriores.get(leitura.tipo)
        if direcao is None or anterior is None or agora - anterior.quando > JANELA_CONFIRMA:
            continue
        if fora_do_limite(c, anterior) != direcao:
            continue                                  # uma medição só pode ser erro do sensor
        chave = f"sinal:{leitura.tipo}:{direcao}"
        ultimo = e.eventos.get(chave)
        if ultimo and agora - datetime.fromisoformat(ultimo) < REPETIR_ALERTA:
            continue
        e.eventos[chave] = agora.isoformat()
        msgs += _avisar_sinal(c, leitura, anterior, direcao)
    return msgs


def texto_valor(leitura: LeituraSinal) -> str:
    if leitura.tipo == "fc":
        return f"{leitura.valor:.0f} batimentos por minuto"
    return f"oxigenação de {leitura.valor:.0f}%"


def _avisar_sinal(c: "Coordenador", leitura: LeituraSinal, anterior: LeituraSinal, direcao: str) -> list[Mensagem]:
    e = c.estado
    idoso = e.idoso
    lim = e.limites
    origem = ("combinado com o médico" if lim.definido_por == "médico"
              else "padrão do Laço (peça ao médico para definir o dela)" if idoso.artigo == "a"
              else "padrão do Laço (peça ao médico para definir o dele)")
    if leitura.tipo == "fc":
        limite = f"{lim.fc_max}" if direcao == "alto" else f"{lim.fc_min}"
        o_que = (f"{texto_valor(leitura)}" + (" em repouso" if leitura.em_repouso else ""))
    else:
        limite = f"{lim.spo2_min}%"
        o_que = texto_valor(leitura)
    horas = f"{fmt_hora(anterior.quando.time())} e {fmt_hora(leitura.quando.time())}"
    texto = (f"⚠️ O relógio {do_da(idoso)} mediu {o_que}, em duas medições seguidas ({horas}). O limite "
             f"{origem} é {limite}.\n\nLigue para {pronome(idoso)} e pergunte como {pronome(idoso)} está. Se houver dor "
             f"no peito, falta de ar, desmaio ou confusão, ligue 192. O Laço não faz diagnóstico: só avisa o que o "
             f"relógio mediu.")
    c._diario("alerta", idoso.id, f"relógio: {texto_valor(leitura)} ({NOMES_SINAIS[leitura.tipo]} {direcao})")
    return [c._msg("laco", p.id, texto, tipo="aviso",
                   bastidores=["Relógio: duas medições seguidas fora do limite (regra fixa do Python, sem IA). Uma "
                               "medição sozinha não avisa: pode ser erro do sensor."])
            for p in quem_cuida(c)]


def ultimas(c: "Coordenador", horas: int = 2) -> dict[str, LeituraSinal]:
    """A última medição de cada tipo, se for recente (para a ficha do SAMU e para a tela)."""
    agora = c.estado.agora()
    saida = {}
    for leitura in reversed(c.estado.sinais):
        if leitura.tipo not in saida and agora - leitura.quando <= timedelta(hours=horas):
            saida[leitura.tipo] = leitura
    return saida


# ----------------------------------------------------------------------------------------------------------------
# rotina: prazo da queda, bateria, relógio fora do pulso ou sem sinal
# ----------------------------------------------------------------------------------------------------------------
def rotina(c: "Coordenador", agora: datetime, uma_vez) -> list[Mensagem]:
    msgs = checar_prazo(c, agora)
    r = c.estado.relogio
    if r is None or not 8 <= agora.hour < 22:
        return msgs
    idoso = c.estado.idoso
    hoje = agora.date().isoformat()
    problema = None
    if r.bateria is not None and r.bateria <= BATERIA_FRACA and uma_vez(f"{hoje}:relogio:bateria", agora):
        problema = f"está com {r.bateria}% de bateria. Vale carregar agora"
    elif r.no_pulso is False and uma_vez(f"{hoje}:relogio:pulso", agora):
        problema = "está fora do pulso. Vale colocar de volta"
    elif (r.ultimo_contato and agora - r.ultimo_contato > SEM_CONTATO
          and uma_vez(f"{hoje}:relogio:sem-contato", agora)):
        problema = (f"não manda sinal desde as {fmt_hora(r.ultimo_contato.time())}. Vale conferir se está ligado e "
                    f"no pulso")
    if problema:
        texto = f"⌚ O relógio {do_da(idoso)} {problema}: sem ele, eu não percebo uma queda."
        msgs += [c._msg("laco", p.id, texto, tipo="aviso", bastidores=["Relógio: aviso de bateria ou uso, uma vez "
                                                                       "por dia."])
                 for p in quem_cuida(c)]
    return msgs
