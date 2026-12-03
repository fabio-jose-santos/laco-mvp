"""Lembretes: agenda da semana (remédios e consultas) e textos dos lembretes.

Os remédios e horários vêm do cadastro da família (como está na receita).
O Laço só lembra; nunca muda remédio, dose ou horário.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from .modelos import TIPOS_SAIDA, Estado, Remedio
from .saidas import planejar
from .texto import fmt_hora, fmt_quando, juntar, saudacao


@dataclass
class Lembrete:
    quando: datetime
    para: list[str]        # ids das pessoas
    texto: str
    tipo: str              # "remedio" ou "consulta"


def _hora(texto: str) -> time:
    h, m = (int(x) for x in texto.split(":"))
    return time(h, m)


def remedios_do_horario(estado: Estado, horario: str) -> list[Remedio]:
    return [r for r in estado.familia.remedios if horario in r.horarios]


def horarios_de_remedio(estado: Estado) -> list[str]:
    return sorted({h for r in estado.familia.remedios for h in r.horarios})


def agenda_semana(estado: Estado, agora: datetime, dias: int = 7) -> list[Lembrete]:
    lembretes: list[Lembrete] = []
    idoso = estado.idoso
    tz = agora.tzinfo
    for d in range(dias):
        dia = agora.date() + timedelta(days=d)
        for horario in horarios_de_remedio(estado):
            quando = datetime.combine(dia, _hora(horario), tzinfo=tz)
            if quando < agora - timedelta(minutes=30):
                continue
            nomes = juntar([r.nome for r in remedios_do_horario(estado, horario)])
            lembretes.append(Lembrete(quando, [idoso.id], f"Remédios das {fmt_hora(_hora(horario))}: {nomes}", "remedio"))

    # atividade física no horário combinado (a pessoa idosa e, nos dias de trabalho, a cuidadora)
    from .atividade import atividades_do_dia     # aqui dentro: evita ciclo de importação
    from .remedios import dentro_do_horario
    cuidadoras = estado.pessoas_com_papel("cuidador")
    for d in range(dias):
        dia = agora.date() + timedelta(days=d)
        ativs, hora = atividades_do_dia(estado.plano_atividade, dia.weekday())
        if not ativs:
            continue
        quando = datetime.combine(dia, _hora(hora), tzinfo=tz)
        if quando < agora - timedelta(minutes=30):
            continue
        para = [idoso.id] + [c.id for c in cuidadoras if dia.weekday() in c.disponibilidade.dias_de_trabalho
                             and dentro_do_horario(c.disponibilidade.horario_de_trabalho, _hora(hora))]
        lembretes.append(Lembrete(quando, para, f"Atividade: {juntar([a.nome.lower() for a in ativs])}", "atividade"))

    for item in estado.itens:
        if item.tipo not in TIPOS_SAIDA or item.status in ("cancelado", "concluido") or item.data is None:
            continue
        if not (agora.date() <= item.data <= agora.date() + timedelta(days=dias + 30)):
            continue
        quando_consulta = datetime.combine(item.data, item.hora or time(8, 0), tzinfo=tz)
        envolvidos = [idoso.id, item.criado_por] + ([item.acompanhante] if item.acompanhante else [])
        envolvidos = list(dict.fromkeys(envolvidos))
        vespera = datetime.combine(item.data - timedelta(days=1), time(19, 0), tzinfo=tz)
        texto_base = f"{item.rotulo[:1].upper() + item.rotulo[1:]} {fmt_quando(item.data, item.hora)}"
        if item.local:
            texto_base += f" (local: {item.local})"
        if vespera >= agora:
            lembretes.append(Lembrete(vespera, envolvidos, f"Véspera: {texto_base}", "consulta"))
        if item.hora and item.acompanhante:
            plano = planejar(estado, item, agora)
            antes = quando_consulta - timedelta(hours=2)
            texto_antes = f"Hora de se preparar: {texto_base}"
            if plano.hora_sair:
                antes = min(antes, datetime.combine(item.data, plano.hora_sair, tzinfo=tz) - timedelta(minutes=45))
                texto_antes += f". Sair às {fmt_hora(plano.hora_sair)}"
            if antes >= agora:
                lembretes.append(Lembrete(antes, [item.acompanhante], texto_antes, "consulta"))
    lembretes.sort(key=lambda l: l.quando)
    return lembretes


def texto_lembrete_remedios(estado: Estado, horario: str, agora: datetime, alerta_clima: str = "") -> str:
    idoso = estado.idoso
    remedios = remedios_do_horario(estado, horario)
    linhas = [f"💊 {saudacao(_hora(horario).hour)}, {idoso.nome}! Hora "
              f"{'dos remédios' if len(remedios) > 1 else 'do remédio'} das {fmt_hora(_hora(horario))}:"]
    linhas += [f"• {r.rotulo}: {r.como_tomar}" for r in remedios]
    linhas.append("Já tomou? Responda 1 para *tomei* ou 2 para *ainda não*.")
    texto = "\n".join(linhas)
    if alerta_clima:
        texto += f"\n\n🌡️ {alerta_clima}"
    return texto


def texto_lembrete_consulta(estado: Estado, item, hoje: date, para: str = "") -> str:
    """O cartão do compromisso: o quê, quando, onde, com quem e o que levar (do ponto de vista de quem recebe)."""
    idoso = estado.idoso
    linhas = [f"📅 *{item.rotulo[:1].upper() + item.rotulo[1:]}* {fmt_quando(item.data, item.hora, hoje)}"]
    if item.local:
        linhas.append(f"📍 {item.local}")
    if item.acompanhante:
        quem = estado.pessoa(item.acompanhante)
        if quem and quem.id == para:
            linhas.append(f"👤 Você vai com {'ele' if idoso.artigo == 'o' else 'ela'}")
        elif quem and para == idoso.id:
            tratamento = {"a": "a senhora", "o": "o senhor"}.get(idoso.artigo, "você")
            linhas.append(f"👤 {quem.com_artigo[:1].upper() + quem.com_artigo[1:]} vai com {tratamento}")
        elif quem:
            linhas.append(f"👤 {quem.com_artigo[:1].upper() + quem.com_artigo[1:]} leva")
    if item.levar:
        linhas.append(f"🎒 Levar: {juntar(item.levar)}")
    from .feriados import no_dia   # aqui dentro: evita ciclo de importação
    feriado = no_dia(estado, item.data) if item.data else None
    if feriado is not None:
        linhas.append(f"📌 Esse dia é {'ponto facultativo' if feriado.facultativo else 'feriado'} ({feriado.nome}): vale confirmar se o atendimento está mantido.")
    return "\n".join(linhas)


def fmt_horario(horario: str) -> str:
    return fmt_hora(_hora(horario))




def calendario_semana(estado: Estado, agora: datetime, dias: int = 7) -> list[dict]:
    """O calendário da semana, dia a dia e por horário: remédios, atividade física, consultas e saídas (com a hora
    de sair e quem leva) e tarefas com data. É o que a tela mostra em grade e o "como vai ser a semana" resume."""
    from .atividade import atividades_do_dia   # aqui dentro: evita ciclo de importação
    from .remedios import horarios
    from .texto import DIAS_CURTOS

    semana = []
    for d in range(dias):
        dia = agora.date() + timedelta(days=d)
        itens = []
        for h in horarios(estado):
            nomes = [r.nome for r in remedios_do_horario(estado, h)]
            itens.append({"hora": _hora(h), "icone": "💊", "tipo": "remedio", "texto": juntar(nomes)})
        ativs, hora = atividades_do_dia(estado.plano_atividade, dia.weekday())
        if ativs:
            minutos = sum(a.minutos for a in ativs)
            itens.append({"hora": _hora(hora), "icone": "🏃", "tipo": "atividade",
                          "texto": f"{' + '.join(a.nome.lower() for a in ativs)} ({minutos} min)"})
        for item in estado.itens:
            if item.data != dia or item.status in ("cancelado", "concluido"):
                continue
            if item.tipo in TIPOS_SAIDA:
                texto = item.rotulo[:1].upper() + item.rotulo[1:]
                quem = estado.pessoa(item.acompanhante) if item.acompanhante else None
                texto += f" · {quem.nome} leva" if quem else " · falta quem leva"
                plano = planejar(estado, item, agora)
                if plano.hora_sair:
                    itens.append({"hora": plano.hora_sair, "icone": "🚗", "tipo": "saida",
                                  "texto": f"Sair para {item.artigo} {item.rotulo}"})
                itens.append({"hora": item.hora, "icone": "📅", "tipo": "consulta", "texto": texto})
            elif item.tipo in ("tarefa", "compra"):
                itens.append({"hora": item.hora, "icone": "📝", "tipo": "tarefa",
                              "texto": item.rotulo[:1].upper() + item.rotulo[1:]})
        itens.sort(key=lambda i: (i["hora"] is None, i["hora"] or time(0)))
        semana.append({"data": dia, "dia": f"{DIAS_CURTOS[dia.weekday()][:3].capitalize()} {dia:%d/%m}", "hoje": d == 0,
                       "itens": [{**i, "hora": fmt_hora(i["hora"]) if i["hora"] else ""} for i in itens]})
    return semana


def texto_calendario(semana: list[dict]) -> str:
    """O calendário em texto (para o WhatsApp): um dia por linha, na ordem dos horários. Os remédios, que são os
    mesmos todo dia, aparecem só com o horário."""
    linhas = []
    for dia in semana:
        partes = []
        remedios = [i["hora"] for i in dia["itens"] if i["tipo"] == "remedio"]
        if remedios:
            partes.append("💊 " + ", ".join(remedios))
        for i in dia["itens"]:
            if i["tipo"] != "remedio":
                partes.append(f"{i['icone']} {i['hora'] + ' ' if i['hora'] else ''}{i['texto']}")
        linhas.append(f"*{dia['dia']}*{' (hoje)' if dia['hoje'] else ''}: " + " · ".join(partes))
    return "\n".join(linhas)
