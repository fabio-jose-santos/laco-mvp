"""Saídas: o plano de cada ida ao médico ou exame, e a visão da semana.

A pessoa idosa anda mais devagar e cansa mais rápido. Por isso o Python:
- calcula a hora de sair contando o caminho, o passo mais lento e a chegada 30 minutos antes;
- aproveita a saída para UMA parada na farmácia (remédio ou fralda que vai acabar logo depois), na volta e
  perto de casa; se a saída já passa do tempo que ela aguenta fora de casa, sugere deixá-la em casa primeiro;
- monta a lista do que levar a partir da ficha de saúde (documentos, receita, exames, aparelhos,
  fralda extra, água, lanche) e os cuidados do dia (calor, cadeira de rodas, banheiro antes de sair,
  atendimento preferencial, que é direito da pessoa idosa pelo Estatuto da Pessoa Idosa).
O Laço não marca consulta nem escolhe médico: ele organiza a saída que a família já marcou.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Optional

from . import ficha
from .compras import ItemCompra, estrategia, pendentes, proxima_saida, saidas_futuras, volta_da_saida
from .modelos import Estado, Item, Local, Pessoa
from .recursos import distancia_m
from .texto import (DIAS_CURTOS, fmt_data, fmt_distancia, fmt_duracao, fmt_hora, fmt_quando, juntar, normalizar,
                    primeira_maiuscula)

CHEGAR_ANTES_MIN = 30      # consulta e exame: recepção, cadastro e senha
CONSULTA_MIN = 60          # espera + consulta (estimativa)
DURACAO_MIN = {"consulta": CONSULTA_MIN, "exame": CONSULTA_MIN, "saida": 45}
ANTECEDENCIA_MIN = {"consulta": CHEGAR_ANTES_MIN, "exame": CHEGAR_ANTES_MIN, "saida": 15}
PARADA_MIN = 15            # uma passada rápida na farmácia
VELOCIDADE_KMH = 18        # carro ou aplicativo na cidade, com trânsito
EMBARQUE_MIN = 10          # descer, subir no carro e caminhar devagar até a porta
SEM_ENDERECO_MIN = 30      # sem o endereço no mapa, usamos 30 minutos de caminho
APARELHOS_PARA_LEVAR = ("oculos", "aparelho", "bengala", "andador", "cadeira de rodas", "dentadura")


@dataclass
class Parada:
    local: Optional[Local]
    itens: list[str]
    como: str
    na_volta: bool = True        # False = deixar a pessoa idosa em casa e passar depois


@dataclass
class PlanoSaida:
    item: Item
    acompanhante: Optional[Pessoa]
    hora_sair: Optional[time]
    minutos_ida: int
    distancia_m: Optional[int]
    tempo_fora_min: int
    limite_min: Optional[int] = None
    paradas: list[Parada] = field(default_factory=list)
    antes: list[str] = field(default_factory=list)     # compras que não dão para esperar a saída
    levar: list[str] = field(default_factory=list)
    cuidados: list[str] = field(default_factory=list)

    @property
    def passa_do_limite(self) -> bool:
        return bool(self.limite_min and self.tempo_fora_min > self.limite_min)


def minutos_de_ida(distancia: Optional[int]) -> int:
    """Carro na cidade (cerca de 18 km/h com trânsito) + 10 minutos para embarcar e caminhar devagar."""
    if distancia is None:
        return SEM_ENDERECO_MIN
    return max(10, round(distancia / 1000 / VELOCIDADE_KMH * 60)) + EMBARQUE_MIN


def _dia(estado: Estado, dia: date):
    return next((x for x in estado.clima if x.data == dia), None)


def _calor(estado: Estado, dia: date, limite: float) -> bool:
    d = _dia(estado, dia)
    return bool(d and d.sensacao_max is not None and d.sensacao_max >= limite)


def _frio(estado: Estado, dia: date, limite: float) -> bool:
    d = _dia(estado, dia)
    return bool(d and d.sensacao_min is not None and d.sensacao_min <= limite)


def planejar(estado: Estado, item: Item, agora: datetime, limite_calor: float = 32,
             limite_frio: float = 10) -> PlanoSaida:
    perfil = estado.familia.saude
    idoso = estado.idoso
    ela = "ele" if idoso.artigo == "o" else "ela"
    casa = estado.endereco or {}
    dist = None
    if item.lat is not None and item.lon is not None and casa.get("lat") is not None:
        dist = int(distancia_m(casa["lat"], casa["lon"], item.lat, item.lon))
    ida = minutos_de_ida(dist)
    medica = item.tipo in ("consulta", "exame")
    antes_min = ANTECEDENCIA_MIN.get(item.tipo, CHEGAR_ANTES_MIN)
    hora_sair = None
    if item.hora and item.data:
        hora_sair = (datetime.combine(item.data, item.hora) - timedelta(minutes=ida + antes_min)).time()
    plano = PlanoSaida(item, estado.pessoa(item.acompanhante) if item.acompanhante else None, hora_sair, ida, dist,
                       2 * ida + antes_min + DURACAO_MIN.get(item.tipo, CONSULTA_MIN), perfil.tempo_fora_max_min)

    # compras: aproveitar a saída (o que acaba logo depois) e o que não dá para esperar
    tz = agora.tzinfo
    na_saida: list[ItemCompra] = []
    if item.data:
        dias_ate = max(0, (item.data - agora.date()).days)
        volta = volta_da_saida(item, tz)
        for c in pendentes(estado, agora, horizonte=dias_ate + 7):
            if c.falta_em < volta:
                e = estrategia(estado, c, agora)
                plano.antes.append(f"comprar {c.nome} {'hoje' if e.prazo == agora.date() else 'até ' + fmt_data(e.prazo, agora.date())} "
                                   f"(acaba antes {'do' if item.artigo == 'o' else 'da'} {item.rotulo})")
            elif c.falta_em <= volta + timedelta(days=7):
                na_saida.append(c)
    if na_saida:
        farmacia = estado.farmacias[0] if estado.farmacias else None
        itens = [c.nome for c in na_saida]
        cheio = bool(plano.limite_min and plano.tempo_fora_min + PARADA_MIN > plano.limite_min)
        if cheio or perfil.mobilidade == "nao_anda":
            como = (f"mas deixe {idoso.com_artigo} em casa primeiro e passe depois: a saída já chega perto do tempo "
                    f"que {ela} aguenta fora de casa")
            plano.paradas.append(Parada(farmacia, itens, como, na_volta=False))
        else:
            como = "na volta, já perto de casa (uns 15 minutos)"
            if ficha.cansa_rapido(perfil):
                como += f"; {idoso.com_artigo} pode esperar {'sentado' if ela == 'ele' else 'sentada'} no carro"
            plano.tempo_fora_min += PARADA_MIN
            plano.paradas.append(Parada(farmacia, itens, como))

    # o que levar
    levar = ["documento com foto e CPF"]
    if medica:
        levar.append("cartão do SUS ou carteirinha do plano")
    levar.append("lista de remédios e alergias (a ficha do Laço)")
    levar += item.levar
    receitas = [c.nome for c in na_saida if c.receita]
    if receitas:
        levar.append(f"receita {'dos remédios' if len(receitas) > 1 else 'do remédio'} {juntar(receitas)} "
                     f"(a farmácia pode pedir; o Farmácia Popular pede)")
    if item.duvidas:
        levar.append("as dúvidas anotadas para o médico" if len(item.duvidas) > 1 else "a dúvida anotada para o médico")
    for a in perfil.aparelhos:
        if any(p in normalizar(a) for p in APARELHOS_PARA_LEVAR):
            levar.append(a)
    if perfil.usa_fralda:
        levar.append("fralda extra e lenço umedecido")
    levar.append("garrafa de água")
    if ficha.tem(perfil.condicoes, "diabet"):
        levar.append("lanche leve (para não ficar muitas horas sem comer)")
    if item.data and _calor(estado, item.data, limite_calor):
        levar.append("chapéu ou sombrinha")
    if item.data and _frio(estado, item.data, limite_frio):
        levar.append("casaco")
    plano.levar = list(dict.fromkeys(levar))

    # cuidados
    cuidados = ["Ir ao banheiro antes de sair."]
    if hora_sair:
        cuidados.append(f"O horário de saída já conta o passo mais devagar e a chegada {antes_min} minutos antes.")
    if dist is None and item.local:
        cuidados.append("Não achei o endereço exato no mapa: confirme o local e quanto tempo leva o caminho.")
    if item.data and item.hora and _calor(estado, item.data, limite_calor) and 10 <= item.hora.hour < 16:
        cuidados.append("É no horário mais quente: estacione perto da entrada, evite andar no sol e ofereça água.")
    if plano.passa_do_limite:
        cuidados.append(f"A saída deve levar cerca de {fmt_duracao(plano.tempo_fora_min)}, mais do que {ela} costuma "
                        f"aguentar ({fmt_duracao(plano.limite_min)}): peça o atendimento preferencial "
                        f"{'na recepção' if medica else 'nas filas'}, que é direito da pessoa idosa (Estatuto da "
                        f"Pessoa Idosa), e procure um lugar para {ela} sentar enquanto espera.")
    elif ficha.cansa_rapido(perfil):
        cuidados.append("Cansa mais rápido: peça o atendimento preferencial (direito da pessoa idosa) e um lugar para "
                        "sentar logo ao chegar.")
    if perfil.mobilidade in ("com_apoio", "nao_anda"):
        cuidados.append("Se a caminhada até o consultório for longa, peça uma cadeira de rodas na entrada.")
    if ficha.ouve_pouco(perfil):
        cuidados.append(f"{primeira_maiuscula(ela)} ouve pouco: fique junto "
                        + ("na consulta para ajudar com as perguntas." if medica else "para ajudar na conversa."))
    if ficha.esquece(perfil) and medica:
        cuidados.append("Anote o que o médico disser (ou grave um áudio, com a permissão dele).")
    if medica:
        cuidados.append("Depois, me conte o que o médico disse: eu anoto no diário e aviso a família.")
    else:
        cuidados.append("Na volta, me conte como foi.")
    plano.cuidados = [ficha.no_genero(c, idoso) for c in cuidados]
    return plano


def texto_plano(plano: PlanoSaida, estado: Estado, hoje: date, com_titulo: bool = True) -> str:
    item = plano.item
    linhas = ["🚗 *Plano da saída*" + (f": {item.rotulo} {fmt_quando(item.data, item.hora, hoje)}" if com_titulo else "")]
    if com_titulo and item.local:
        linhas.append(f"📍 {item.local}")
    linhas.append(f"👤 Quem leva: {plano.acompanhante.nome if plano.acompanhante else 'ainda falta combinar'}")
    if plano.hora_sair:
        caminho = (f"cerca de {plano.minutos_ida} min de caminho, {fmt_distancia(plano.distancia_m)}"
                   if plano.distancia_m is not None else f"contei {plano.minutos_ida} min de caminho")
        linhas.append(f"🕐 Sair às {fmt_hora(plano.hora_sair)} ({caminho})")
    linhas.append(f"⏱️ Tempo fora de casa: cerca de {fmt_duracao(plano.tempo_fora_min)}"
                  + (f" ({'ela' if estado.idoso.artigo != 'o' else 'ele'} aguenta cerca de "
                     f"{fmt_duracao(plano.limite_min)})" if plano.limite_min else ""))
    for p in plano.paradas:
        onde = f"na {p.local.nome}" if p.local else "numa farmácia perto de casa"
        linhas.append(f"🛒 Aproveitar a saída: comprar {juntar(p.itens)} {onde}, {p.como}")
    for a in plano.antes:
        linhas.append(f"✅ Antes da saída: {a}")
    linhas.append("🎒 Levar: " + juntar(plano.levar))
    linhas.append("💡 *Cuidados:*")
    linhas += [f"• {c}" for c in plano.cuidados]
    return "\n".join(linhas)


def texto_hora_de_sair(plano: PlanoSaida, estado: Estado, hoje: date) -> str:
    """Aviso curto para quem leva, perto da hora de sair."""
    item = plano.item
    linhas = [f"⏰ Daqui a pouco: {item.rotulo} {fmt_quando(item.data, item.hora, hoje)}"]
    if item.local:
        linhas.append(f"📍 {item.local}")
    if plano.hora_sair:
        linhas.append(f"🚗 Saia às {fmt_hora(plano.hora_sair)}")
    linhas.append("✅ Antes de sair: banheiro e água")
    linhas.append("🎒 Levar: " + juntar(plano.levar))
    for p in plano.paradas:
        if p.na_volta:
            linhas.append(f"🛒 Na volta: comprar {juntar(p.itens)}")
        else:
            linhas.append(f"🛒 Depois de deixar {estado.idoso.com_artigo} em casa: comprar {juntar(p.itens)}")
    return "\n".join(linhas)


def proximo_plano(estado: Estado, agora: datetime, limite_calor: float = 32) -> Optional[PlanoSaida]:
    item = proxima_saida(estado, agora)
    return planejar(estado, item, agora, limite_calor) if item else None


def texto_semana(estado: Estado, agora: datetime, limite_calor: float = 32) -> str:
    """A visão da semana para a família: compromissos (com a hora de sair), compras e quando, atividade,
    calor previsto, pontos de atenção e o que falta na ficha."""
    hoje = agora.date()
    fim = hoje + timedelta(days=6)
    idoso = estado.idoso
    linhas = [f"🗓️ *Semana {ficha.de_quem(idoso)}* ({hoje:%d/%m} a {fim:%d/%m})", ""]
    from .lembretes import calendario_semana, texto_calendario   # aqui dentro: evita ciclo de importação
    futuras = saidas_futuras(estado, agora)
    da_semana = [i for i in futuras if i.data <= fim]
    linhas.append("📆 *Calendário* (💊 remédios · 🏃 atividade · 🚗 saída · 📅 consulta)")
    linhas.append(texto_calendario(calendario_semana(estado, agora)))
    for i in da_semana:
        plano = planejar(estado, i, agora, limite_calor)
        for p in plano.paradas:
            linhas.append(f"🛒 Na saída {'do' if i.artigo == 'o' else 'da'} {i.rotulo}: comprar {juntar(p.itens)} "
                          f"{'na volta' if p.na_volta else 'depois, sem ela'}")
    if not da_semana:
        texto = "📅 Nenhuma consulta ou exame nesta semana."
        if futuras:
            proxima = futuras[0]
            texto += f" Próximo: {proxima.rotulo} {fmt_quando(proxima.data, proxima.hora, hoje)}."
        linhas.append(texto)
    compras = pendentes(estado, agora, horizonte=7)
    if compras:
        linhas += ["", "🛒 *Compras*"]
        for c in compras:
            linhas.append(f"• {c.nome}: {estrategia(estado, c, agora).texto}")
    plano_ativ = estado.plano_atividade
    if not plano_ativ and 2 not in estado.familia.saude.blocos_respondidos:
        linhas += ["", "🏃 *Atividade:* o plano sai quando as perguntas de movimento da ficha de saúde forem respondidas"]
    quentes = [d.data for d in estado.clima if hoje <= d.data <= fim and d.sensacao_max is not None
               and d.sensacao_max >= limite_calor]
    if quentes:
        linhas.append("🌡️ *Calor previsto:* " + juntar([DIAS_CURTOS[d.weekday()] for d in quentes])
                      + " (nesses dias eu mando o plano de calor e lembro da água)")
    from . import feriados   # aqui dentro: evita ciclo de importação
    da_semana_feriados = feriados.entre(estado, hoje, fim)
    if da_semana_feriados:
        linhas.append("📌 *Feriado:* " + "; ".join(f"{fmt_data(f.data, hoje)} ({feriados.rotulo(f)})" for f in da_semana_feriados)
                      + ". Farmácias, UBS e clínicas podem abrir em horário reduzido.")
    pontos = [p for p in ficha.pontos_de_atencao(estado.familia.saude, idoso) if not p.startswith("Água")][:4]
    if pontos:
        linhas += ["", "⚠️ *Pontos de atenção*"]
        linhas += [f"• {p}" for p in pontos]
    falta = ficha.faltando(estado.familia.saude)
    if falta:
        linhas += ["", f"📋 Ficha de saúde: ainda falta {juntar(falta)}."]
    return ficha.no_genero("\n".join(linhas), idoso)


GENERICAS = {"hospital", "clinica", "ubs", "upa", "posto", "de", "do", "da", "dos", "das", "saude", "bairro",
             "centro", "medico", "medica", "consultorio", "unidade", "basica", "no", "na", "o", "a", "e", "24h",
             "pronto", "socorro", "ama", "laboratorio", "em", "perto", "casa"}


def palavras_distintivas(nome: Optional[str]) -> set[str]:
    """As palavras que identificam um lugar: "Hospital do Coração" -> {"coracao"}; "hospital do bairro" -> {}."""
    return {p for p in normalizar(nome).replace("-", " ").replace(",", " ").split() if p not in GENERICAS and len(p) > 1}


def local_conhecido(estado: Estado, nome: Optional[str]) -> Optional[Local]:
    """Se o local da consulta é um dos lugares que o Laço já achou no mapa (hospital, UPA, UBS), usa as
    coordenadas dele, sem nova busca."""
    alvo = palavras_distintivas(nome)
    if not alvo:
        return None
    for l in estado.emergencia + estado.servicos_saude + estado.farmacias:
        if alvo <= set(normalizar(l.nome).replace("-", " ").split()):
            return l
    return None
