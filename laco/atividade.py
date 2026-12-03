"""Plano semanal de atividade física leve para a pessoa idosa.

Base: Guia de Atividade Física para a População Brasileira (Ministério da Saúde, 2021),
capítulo de pessoas idosas: começar aos poucos, qualquer atividade é melhor que nenhuma,
somar até 150 minutos por semana de atividade moderada e incluir fortalecimento e
equilíbrio para prevenir quedas. Em ondas de calor, evitar atividade entre 10h e 15h
(Nota Técnica nº 38/2023 do Ministério da Saúde).

Regras fixas (Python, sem IA):
- O plano só sai depois da triagem: liberação do médico, como a pessoa anda e se caiu no último ano.
- Sem liberação do médico (ou "não sei"), o plano é só de movimentos leves do dia a dia,
  e a pergunta vai anotada para a próxima consulta.
- Quem caiu no último ano ou anda com apoio faz tudo com alguém por perto e com apoio.
- Toda mensagem do plano traz os sinais para parar. Dor no peito ou falta de ar forte: 192.
O Laço não prescreve exercício: ele organiza uma rotina leve e lembra de fazer.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from .modelos import DiaAtividade, PerfilSaude, PlanoAtividade
from .texto import DIAS_SEMANA, normalizar

SINAIS_PARAR = ("Pare na hora se sentir dor no peito, falta de ar forte, tontura, dor forte ou mal-estar. "
                "Dor no peito ou falta de ar forte: ligue 192.")
AVISO_PLANO = ("Este é um plano de movimento leve, organizado a partir do Guia de Atividade Física do Ministério "
               "da Saúde. Ele não substitui a orientação do médico ou de um profissional de educação física.")
AVISO_CURTO = "Plano baseado no Guia de Atividade Física do Ministério da Saúde. Não substitui o médico."
PERGUNTA_CONSULTA = "Quais atividades físicas ela pode fazer, e com que frequência?"


@dataclass(frozen=True)
class Atividade:
    id: str
    nome: str
    como: str
    minutos: int
    nivel: str = "leve"          # "leve" ou "moderado"
    em_pe: bool = False
    fora_de_casa: bool = False
    sentada: bool = False


ATIVIDADES: dict[str, Atividade] = {a.id: a for a in [
    Atividade("sol_cedo", "Sol da manhã",
              "ficar 10 a 15 minutos no sol antes das 10h, na janela, varanda ou quintal, com água por perto", 15,
              sentada=True),
    Atividade("alongamento_sentada", "Alongamento sentada",
              "numa cadeira firme: girar os ombros, esticar os braços para cima, girar os tornozelos e esticar as "
              "pernas, devagar, 5 vezes cada, sem sentir dor", 10, sentada=True),
    Atividade("respiracao", "Respiração e relaxamento",
              "sentada, puxar o ar pelo nariz contando até 4 e soltar pela boca contando até 6, por 5 minutos", 5,
              sentada=True),
    Atividade("musica", "Mexer o corpo com música",
              "colocar uma música de que ela gosta e mexer braços e pernas, sentada ou em pé com apoio, por 10 minutos",
              10, sentada=True),
    Atividade("caminhada_casa", "Caminhada dentro de casa",
              "andar devagar pela casa ou pelo corredor por 10 minutos, de sapato fechado e com o caminho livre de "
              "tapetes", 10, em_pe=True),
    Atividade("sentar_levantar", "Sentar e levantar da cadeira",
              "sentar e levantar de uma cadeira firme, encostada na parede, 2 séries de 5 vezes, usando os braços "
              "como apoio se precisar", 10, nivel="moderado", em_pe=True),
    Atividade("equilibrio_apoio", "Equilíbrio com apoio",
              "em pé, segurando no encosto de uma cadeira firme: subir na ponta dos pés e voltar, 10 vezes; depois "
              "passar o peso de uma perna para a outra, devagar", 10, nivel="moderado", em_pe=True),
    Atividade("caminhada_rua", "Caminhada leve na rua",
              "caminhar 15 a 20 minutos em lugar plano e com sombra, antes das 10h ou depois das 16h, acompanhada", 20,
              nivel="moderado", em_pe=True, fora_de_casa=True),
]}


def permitidas(perfil: PerfilSaude) -> list[str]:
    """Quais atividades entram, a partir da triagem."""
    liberado = perfil.liberacao_atividade == "sim"
    ids = []
    for a in ATIVIDADES.values():
        if a.nivel == "moderado" and not liberado:
            continue
        if perfil.mobilidade == "nao_anda" and not a.sentada:
            continue
        if a.fora_de_casa and (perfil.mobilidade != "sozinha" or perfil.quedas_no_ano):
            continue
        ids.append(a.id)
    return ids


def cuidados(perfil: PerfilSaude) -> list[str]:
    """Cuidados que acompanham o plano (texto fixo, conferido)."""
    lista = []
    condicoes = normalizar(" ".join(perfil.condicoes))
    if perfil.quedas_no_ano or perfil.mobilidade == "com_apoio":
        lista.append("Fazer sempre com alguém por perto e com apoio firme (cadeira, parede ou corrimão).")
    if "diabet" in condicoes:
        lista.append("Fazer depois de uma refeição leve, nunca em jejum. Se sentir tremedeira, suor frio ou fraqueza, "
                     "parar, sentar e avisar alguém.")
    if "pressao" in condicoes or "hipertens" in condicoes:
        lista.append("Não prender a respiração durante o esforço: soltar o ar na hora de levantar.")
    if perfil.dores:
        lista.append(f"Ela contou que sente dor ({perfil.dores}): só fazer o que não doer e contar ao médico.")
    lista.append("Em dias de calor, fazer antes das 10h, em lugar fresco, com água por perto.")
    return lista


def montar_plano(perfil: PerfilSaude, agora: datetime, horario: str = "09:00") -> Optional[PlanoAtividade]:
    """Plano da semana. Devolve None se a triagem não estiver completa."""
    if not perfil.triagem_completa:
        return None
    ok = set(permitidas(perfil))
    completo = perfil.liberacao_atividade == "sim"

    def escolher(*opcoes: str) -> list[str]:
        return [o for o in opcoes if o in ok][:2] or [next(iter(sorted(ok)))]

    if completo:
        semana = {
            0: escolher("alongamento_sentada", "sentar_levantar"),
            1: escolher("caminhada_rua", "caminhada_casa"),
            2: escolher("equilibrio_apoio", "alongamento_sentada"),
            3: escolher("caminhada_rua", "caminhada_casa"),
            4: escolher("sentar_levantar", "musica"),
            5: escolher("musica", "sol_cedo"),
            6: escolher("sol_cedo", "respiracao"),
        }
    else:
        semana = {
            0: escolher("alongamento_sentada", "sol_cedo"),
            1: escolher("caminhada_casa", "respiracao"),
            2: escolher("musica", "sol_cedo"),
            3: escolher("caminhada_casa", "alongamento_sentada"),
            4: escolher("alongamento_sentada", "respiracao"),
            5: escolher("musica", "sol_cedo"),
            6: escolher("sol_cedo", "respiracao"),
        }
    dias = [DiaAtividade(dia_semana=d, atividades=ids, horario=horario) for d, ids in semana.items()]
    return PlanoAtividade(criado_em=agora, nivel="completo" if completo else "leve", dias=dias,
                          cuidados=cuidados(perfil))


def minutos_semana(plano: PlanoAtividade) -> int:
    return sum(ATIVIDADES[a].minutos for d in plano.dias for a in d.atividades if a in ATIVIDADES)


def atividades_do_dia(plano: Optional[PlanoAtividade], dia_semana: int) -> tuple[list[Atividade], str]:
    if plano is None:
        return [], ""
    dia = next((d for d in plano.dias if d.dia_semana == dia_semana), None)
    if dia is None:
        return [], ""
    ativs = [ATIVIDADES[a] for a in dia.atividades if a in ATIVIDADES]
    if int(dia.horario[:2]) >= 10:   # sol só de manhã cedo: em outro horário, vira respiração e relaxamento
        ativs = [a for a in ativs if a.id != "sol_cedo"] or [ATIVIDADES["respiracao"]]
        if len(ativs) == 1 and ativs[0].id != "respiracao" and len(dia.atividades) > 1:
            ativs.append(ATIVIDADES["respiracao"])
    return ativs, dia.horario


def horario_do_plano(plano: Optional[PlanoAtividade]) -> str:
    return plano.dias[0].horario if plano and plano.dias else "09:00"


def fmt_horario_plano(plano: Optional[PlanoAtividade]) -> str:
    h = horario_do_plano(plano)
    return f"{int(h[:2])}h" + (h[3:] if h[3:] != "00" else "")


def texto_plano(plano: PlanoAtividade, nome_idoso: str) -> str:
    """O plano para a família, com os cuidados e os sinais para parar."""
    titulo = ("Plano de movimento leve da semana" if plano.nivel == "leve"
              else "Plano de atividade física leve da semana")
    linhas = [f"🏃 *{titulo}* para {nome_idoso} (todo dia às {fmt_horario_plano(plano)})"]
    for d in sorted(plano.dias, key=lambda x: x.dia_semana):   # em forma de calendário: dia, horário e o que fazer
        ativs, hora = atividades_do_dia(plano, d.dia_semana)
        nomes = " + ".join(f"{a.nome} ({a.minutos} min)" for a in ativs)
        linhas.append(f"🗓️ *{DIAS_SEMANA[d.dia_semana][:3].capitalize()} {int(hora[:2])}h{hora[3:] if hora[3:] != '00' else ''}* · {nomes}")
    linhas.append(f"⏱️ Cerca de {minutos_semana(plano)} minutos na semana, começando aos poucos.")
    if plano.cuidados:
        linhas.append("💡 *Cuidados:*")
        linhas += [f"• {c}" for c in plano.cuidados]
    linhas.append("⚠️ " + SINAIS_PARAR)
    linhas.append("ℹ️ " + AVISO_CURTO)
    return "\n".join(linhas)


AVISO_AR = "😷 O ar lá fora está ruim hoje para quem tem mais idade: melhor fazer dentro de casa."
AVISO_UV = "☀️ O sol está forte demais neste horário (índice UV muito alto): melhor fazer dentro de casa, na sombra."


def texto_lembrete(atividades: list[Atividade], nome_idoso: str, calor: bool = False, aviso: str = "") -> str:
    """Lembrete do dia para a pessoa idosa (e quem está com ela)."""
    linhas = [f"🏃 Hora de se mexer um pouco, {nome_idoso}!"]
    linhas += [f"• {a.nome} ({a.minutos} min): {a.como}." for a in atividades]
    if calor:
        linhas.append("🌡️ Hoje está quente: faça dentro de casa, em lugar fresco, e beba água antes e depois.")
    elif aviso:
        linhas.append(aviso)
    linhas.append(f"⚠️ {SINAIS_PARAR}")
    linhas.append("Quando terminar, me conta como foi? 😊 Se agora não der, é só dizer *mais tarde* que eu lembro de novo.")
    return "\n".join(linhas)


