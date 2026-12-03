"""Respondedor: a IA escreve a resposta como numa conversa de WhatsApp, e o Guardião confere.

O Python faz o trabalho pesado (datas, contas, regras) e entrega os FATOS em bolhas curtas.
A IA recebe a identidade do Laço (laco/identidade.py: propósito, público, responsabilidades, limites, regras e
proteções), o CONTEXTO da família (inclusive dados externos: clima, índice UV, qualidade do ar, feriados, Farmácia
Popular) e a conversa recente, e escreve de 1 a 4 bolhas naturais e carinhosas, do jeito certo para quem está
falando. Ela também conversa sobre qualquer assunto e tira dúvidas gerais de saúde, indicando onde se informar.

O Guardião reprova (e vai o texto do Python) se a IA:
- perder um número, data ou horário dos fatos, ou esquecer uma pergunta;
- inventar número de data, hora, telefone ou dose;
- falar de dose, receitar ou diagnosticar.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Optional

from . import farmacia_popular, feriados, guardiao, identidade
from .clima import ar_ruim, texto_ar, texto_uv
from .llm import ClienteIA, ErroIA
from .modelos import TIPOS_SAIDA, Estado, Pessoa
from .texto import DIAS_SEMANA, fmt_data, fmt_hora, fmt_quando, juntar

MAX_BOLHAS = 4


def _periodo(agora: datetime) -> str:
    return "madrugada" if agora.hour < 6 else "manhã" if agora.hour < 12 else "tarde" if agora.hour < 18 else "noite"


def _tempo(estado: Estado, agora: datetime, calor: Optional[float]) -> list[str]:
    """Clima de hoje e de amanhã, índice UV e qualidade do ar (Open-Meteo)."""
    hoje = agora.date()
    linhas = []
    for dia, nome in ((hoje, "hoje"), (hoje + timedelta(days=1), "amanhã")):
        d = next((x for x in estado.clima if x.data == dia), None)
        if d is None or d.temp_max is None:
            continue
        partes = [f"máxima de {round(d.temp_max)} °C"]
        sensacao = calor if dia == hoje else None
        if sensacao is not None:
            partes.append(f"sensação de até {round(sensacao)} °C (dia de calor: oferecer água sempre)")
        elif d.sensacao_max is not None and dia != hoje:
            partes.append(f"sensação de até {round(d.sensacao_max)} °C")
        if d.uv_max is not None:
            partes.append(texto_uv(d.uv_max))
        linhas.append(f"Tempo {nome}: " + ", ".join(partes) + ".")
    if estado.ar is not None and abs(agora - estado.ar.quando) <= timedelta(hours=6):
        alerta = " (melhor atividade dentro de casa)" if ar_ruim(estado.ar, agora) else ""
        linhas.append(f"Ar agora: {texto_ar(estado.ar.indice)}{alerta}.")
    return linhas


def contexto_relogio(estado: Estado, agora: datetime) -> str:
    """O que o relógio mediu nas últimas 2 horas (só repassar; a IA nunca interpreta nem diagnostica)."""
    r = estado.relogio
    if r is None:
        return ""
    ultimas = {}
    for leitura in reversed(estado.sinais):
        if leitura.tipo not in ultimas and agora - leitura.quando <= timedelta(hours=2):
            ultimas[leitura.tipo] = leitura
    partes = []
    if "fc" in ultimas:
        l = ultimas["fc"]
        partes.append(f"batimentos {l.valor:.0f} por minuto às {fmt_hora(l.quando.time())}")
    if "spo2" in ultimas:
        l = ultimas["spo2"]
        partes.append(f"oxigenação {l.valor:.0f}% às {fmt_hora(l.quando.time())}")
    if estado.queda_pendente:
        partes.append(f"possível queda às {fmt_hora(estado.queda_pendente.desde.time())}, esperando a resposta dela")
    if r.bateria is not None and r.bateria <= 15:
        partes.append(f"bateria {r.bateria}%")
    if not partes:
        return ""
    return ("Relógio (o que mediu; só repasse se perguntarem, sem interpretar nem diagnosticar): "
            + "; ".join(partes) + ".")


def contexto_familia(estado: Estado, pessoa: Pessoa, agora: datetime, calor: Optional[float] = None) -> str:
    """O que o Laço sabe agora, num texto curto (poucos tokens): a família, a rotina e o mundo lá fora."""
    from . import compras, remedios as rem  # aqui dentro: evita ciclo de importação

    hoje = agora.date()
    idoso = estado.idoso
    perfil = estado.familia.saude
    agora_txt = (f"Agora: {DIAS_SEMANA[agora.weekday()]}, {agora:%d/%m/%Y}, {fmt_hora(agora.time())} "
                 f"({_periodo(agora)}).")
    feriado_hoje = feriados.no_dia(estado, hoje)
    if feriado_hoje:
        agora_txt += f" Hoje é {feriados.palavra(feriado_hoje)} ({feriado_hoje.nome})."
    linhas = [agora_txt]
    cuidadora = rem.cuidadora_de_plantao(estado, agora)
    if cuidadora is not None:
        turno = cuidadora.disponibilidade.horario_de_trabalho or ""
        fim = f", turno até {turno.split('-')[1].strip()}" if "-" in turno else ""
        linhas.append(f"Com {idoso.nome} agora: {cuidadora.nome} (cuidadora{fim}).")
    else:
        linhas.append(f"Com {idoso.nome} agora: nenhuma cuidadora no turno; quem confere os remédios é "
                      f"{rem.quem_confere(estado, agora).nome}.")
    linhas += _tempo(estado, agora, calor)
    proximos_feriados = [f for f in feriados.entre(estado, hoje + timedelta(days=1), hoje + timedelta(days=14))]
    if proximos_feriados:
        linhas.append("Feriados nacionais nos próximos 14 dias: "
                      + "; ".join(f"{fmt_data(f.data, hoje)} ({feriados.rotulo(f)})" for f in proximos_feriados) + ".")
    saude = [f"{perfil.idade} anos"] if perfil.idade else []
    if perfil.condicoes:
        saude.append("diagnósticos informados: " + juntar(perfil.condicoes))
    if perfil.alergias:
        saude.append("alergia a " + juntar(perfil.alergias))
    if perfil.deficiencias:
        saude.append(juntar(perfil.deficiencias))
    if perfil.aparelhos:
        saude.append("usa " + juntar(perfil.aparelhos))
    if perfil.alimentacao:
        saude.append("comida: " + juntar(perfil.alimentacao))
    linhas.append(f"Pessoa idosa: {idoso.nome}" + (f" ({'; '.join(saude)})" if saude else "") + ".")
    if idoso.gostos:
        linhas.append(f"Do que {idoso.nome} gosta (contado na conversa, bom para puxar assunto): "
                      + "; ".join(idoso.gostos[-6:]) + ".")
    papeis = {"responsavel": "responsável", "rede": "rede de apoio", "cuidador": "cuidadora"}
    rede = []
    for p in estado.familia.pessoas:
        if p.id == idoso.id:
            continue
        desc = ", ".join(dict.fromkeys(x for x in (p.parentesco, papeis.get(p.papel, p.papel)) if x))
        disp = p.disponibilidade
        if p.papel == "cuidador" and disp.dias_de_trabalho:
            dias = juntar([DIAS_SEMANA[d][:3] for d in sorted(disp.dias_de_trabalho)])
            desc += f", trabalha {dias}" + (f", {disp.horario_de_trabalho}" if disp.horario_de_trabalho else "")
        rede.append(f"{p.nome} ({desc})")
    linhas.append("Família e cuidado: " + "; ".join(rede) + ".")
    if estado.familia.remedios:
        lista = "; ".join(f"{r.nome} ({r.para_que}), {r.como_tomar}, às {juntar([h.replace(':00', 'h') for h in r.horarios])}"
                          for r in estado.familia.remedios)
        linhas.append(f"Remédios, como na receita: {lista}.")
        gratis = farmacia_popular.cobertos([r.nome for r in estado.familia.remedios])
        if gratis:
            linhas.append(f"Na lista do Farmácia Popular (de graça com receita e documento com CPF; conferir a dose no "
                          f"balcão): {juntar(gratis)}.")
    doses = [d for d in estado.doses if d.data == hoje]
    if doses:
        status = {"confirmada": "confirmada", "idosa_disse": "ela disse que tomou, falta conferir",
                  "nao_tomou": "não tomou", "sem_confirmacao": "sem confirmação", "lembrada": "esperando",
                  "agendada": "mais tarde"}
        linhas.append("Doses de hoje: " + "; ".join(f"{rem.fmt_horario(d.horario)} {status.get(d.status, d.status)}"
                                                    for d in doses) + ".")
    estoque = []
    for r in estado.familia.remedios:
        proj = rem.projecao(estado, r, agora)
        if proj is not None:
            ultimo = rem.ultimo_dia(proj)
            estoque.append(f"{r.nome}: {proj.unidades:g} em casa" + (f", dá até {ultimo:%d/%m}" if ultimo else ""))
    for s in estado.familia.suprimentos:
        conta = compras.projecao_suprimento(s, agora, estado.reserva_dias_suprimento)
        if conta is not None:
            estoque.append(f"{s.nome}: cerca de {int(conta.sobra)}" +
                           (f", dá até {conta.ultimo_dia:%d/%m}" if conta.ultimo_dia else ", comprar hoje"))
    if estoque:
        linhas.append("Estoque (conta do Python, com reserva de segurança): " + "; ".join(estoque) + ".")
    relogio = contexto_relogio(estado, agora)
    if relogio:
        linhas.append(relogio)
    agenda = [i for i in estado.itens if i.tipo in TIPOS_SAIDA and i.status not in ("cancelado", "concluido")
              and i.data and hoje <= i.data <= hoje + timedelta(days=14)]
    if agenda:
        partes = []
        for i in sorted(agenda, key=lambda x: (x.data, x.hora or datetime.min.time())):
            quem = estado.pessoa(i.acompanhante) if i.acompanhante else None
            partes.append(f"{i.rotulo} {fmt_quando(i.data, i.hora, hoje)}" + (f" ({quem.nome} leva)" if quem else ""))
        linhas.append("Próximos compromissos: " + "; ".join(partes) + ".")
    registros = [r for r in estado.diario if r.quando.date() == hoje][-5:]
    if registros:
        linhas.append("Diário de hoje: " + "; ".join(f"{fmt_hora(r.quando.time())} {r.texto}" for r in registros) + ".")
    pendentes = [p.pergunta for p in estado.pendencias_de(pessoa.id)][-3:]
    if pendentes:
        linhas.append(f"Perguntas que o Laço fez a {pessoa.nome} e ainda esperam resposta: " + " | ".join(pendentes))
    outros = [p for p in estado.pendencias if p.para != pessoa.id and p.tipo == "convite"][-3:]
    if outros and pessoa.papel == "responsavel":
        linhas.append("Esperando resposta de outras pessoas: " + " | ".join(
            f"{(estado.pessoa(p.para).nome if estado.pessoa(p.para) else p.para)}: {p.pergunta[:90]}" for p in outros))
    return "\n".join(linhas)


def historico(estado: Estado, pessoa: Pessoa, limite: int = 6) -> str:
    """As últimas mensagens entre a pessoa e o Laço (para a IA lembrar do fio da conversa)."""
    msgs = [m for m in estado.mensagens if pessoa.id in (m.de, m.para) and "laco" in (m.de, m.para)][-limite:]
    linhas = []
    for m in msgs:
        quem = "Laço" if m.de == "laco" else pessoa.nome
        texto = m.texto.replace("\n", " ")
        linhas.append(f"{quem}: {texto[:180]}{'…' if len(texto) > 180 else ''}")
    return "\n".join(linhas) or "(primeira conversa)"


def _ler_bolhas(bruto: str) -> list[str]:
    texto = bruto.strip()
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", texto)
    inicio, fim = texto.find("{"), texto.rfind("}")
    if inicio < 0 or fim < 0:
        raise ValueError("a IA não devolveu JSON")
    dados = json.loads(texto[inicio:fim + 1])
    bolhas = dados.get("bolhas") if isinstance(dados, dict) else None
    if not isinstance(bolhas, list):
        raise ValueError("o JSON não tem a lista 'bolhas'")
    return [str(b).strip() for b in bolhas if str(b).strip()][:MAX_BOLHAS]


def responder(ia: ClienteIA, estado: Estado, pessoa: Pessoa, mensagem: str, fatos: list[str], agora: datetime,
              bastidores: list[str], calor: Optional[float] = None,
              ideias: Optional[list[str]] = None) -> Optional[list[str]]:
    """As bolhas da IA (aprovadas pelo Guardião) ou None (aí vai o texto do Python)."""
    idoso = estado.idoso
    tratamento = {"a": "a senhora", "o": "o senhor"}.get(idoso.artigo, "você") if pessoa.id == idoso.id else pessoa.nome
    publico = identidade.PUBLICO.get(pessoa.papel)
    papel = publico.rotulo if publico else pessoa.papel
    contexto = contexto_familia(estado, pessoa, agora, calor)
    fatos_txt = "\n".join(f"{i}. {f}" for i, f in enumerate(fatos, start=1)) if fatos else \
        "nenhum: é só conversa (responda à mensagem com carinho e, se for pergunta, responda)."
    usuario = (f"CONTEXTO (o que o Laço sabe agora):\n{contexto}\n\n"
               f"CONVERSA RECENTE com {pessoa.nome}:\n{historico(estado, pessoa)}\n\n"
               f"MENSAGEM de {pessoa.nome} ({papel}): \"{mensagem}\"\n\n"
               f"FATOS para incluir:\n{fatos_txt}"
               + ("\n\nIDEIAS para puxar conversa (opcionais: use uma se combinar, com as suas palavras):\n"
                  + "\n".join(f"- {i}" for i in ideias) if ideias else ""))
    sistema = identidade.sistema_respondedor(pessoa.papel, tratamento, voz=pessoa.contato in ("voz", "texto_e_voz"))
    try:
        conversar = getattr(ia, "gerar_conversa", None) or ia.gerar_json
        bruto = conversar(sistema, usuario)
        bolhas = _ler_bolhas(bruto)
    except (ErroIA, ValueError, json.JSONDecodeError) as erro:
        bastidores.append(f"Respondedor: a IA não respondeu direito ({erro}). Usei o texto do Python.")
        return None
    if not bolhas:
        bastidores.append("Respondedor: a IA devolveu a resposta vazia. Usei o texto do Python.")
        return None
    problemas = guardiao.conferir_bolhas(bolhas, fatos, contexto + "\n" + mensagem)
    if problemas:
        bastidores.append("Guardião reprovou o texto da IA (" + "; ".join(problemas) + "). Usei o texto do Python.")
        return None
    bastidores.append("A IA escreveu a resposta com o contexto da família, e o Guardião aprovou (fatos mantidos, "
                      "sem número inventado, sem dose e sem diagnóstico).")
    return bolhas
