"""Diário do dia e o resumo que vai para a família à noite (montado pelo Python, sem IA)."""
from __future__ import annotations

from datetime import datetime, time

from .modelos import Estado
from .compras import pendentes
from .remedios import garantir_doses, hora_de
from .texto import DIAS_SEMANA, fmt_hora, fmt_quando, juntar


def _hora(texto: str) -> time:
    return hora_de(texto)

def _minuscula(texto: str, estado: Estado) -> str:
    """Primeira letra minúscula, menos quando a frase começa com um nome ('Dona Maria almoçou')."""
    if any(texto.startswith(p.nome) for p in estado.familia.pessoas):
        return texto
    return texto[:1].lower() + texto[1:]


SINAL_DOSE = {"confirmada": "✅", "idosa_disse": "🟡", "nao_tomou": "❌", "sem_confirmacao": "⚠️",
              "agendada": "⏳", "lembrada": "⏳"}
DETALHE_DOSE = {"idosa_disse": "ela disse que tomou, falta conferir", "nao_tomou": "não tomou",
                "sem_confirmacao": "ficou sem confirmação", "agendada": "ainda sem resposta",
                "lembrada": "ainda sem resposta"}


def resumo_do_dia(estado: Estado, agora: datetime) -> str:
    """O resumo da noite: curto, em blocos, com um sinal em cada linha para bater o olho."""
    from .compras import estrategia  # aqui dentro: evita ciclo de importação
    from .ficha import no_genero

    dia = agora.date()
    idoso = estado.idoso
    registros = [r for r in estado.diario if r.quando.date() == dia]
    linhas = [f"📋 *Resumo do dia {('da' if idoso.artigo == 'a' else 'do')} {idoso.nome}*",
              f"{DIAS_SEMANA[dia.weekday()].capitalize()}, {dia:%d/%m}", ""]
    corpo: list[str] = []

    doses = [d for d in garantir_doses(estado, dia) if dia < agora.date() or _hora(d.horario) <= agora.time()]
    if doses:
        total = sum(len(d.remedios) for d in doses)
        confirmados = sum(len(d.remedios) for d in doses if d.status == "confirmada")
        corpo.append(f"💊 *Remédios:* {confirmados} de {total} confirmados por quem estava junto")
        for d in sorted(doses, key=lambda x: x.horario):
            h = fmt_hora(_hora(d.horario))
            detalhe = DETALHE_DOSE.get(d.status)
            corpo.append(f"{SINAL_DOSE.get(d.status, '•')} {h}: {juntar(d.remedios)}" + (f" ({detalhe})" if detalhe else ""))

    humor = [_minuscula(r.texto.strip().rstrip("."), estado) for r in registros if r.tipo in ("relato", "bem_estar")]
    if humor:
        corpo.append(f"😊 *Como ela está:* {juntar(humor)}")
    atividades = [r for r in registros if r.tipo == "atividade"]
    if atividades:
        corpo.append("🏃 *Atividade:* feita ✅")
    elif f"{dia}:atividade_pulada" in estado.eventos:
        corpo.append("🏃 *Atividade:* hoje ela preferiu descansar")
    elif estado.plano_atividade is not None:
        corpo.append("🏃 *Atividade:* não foi registrada hoje")
    recusas = [f"{_minuscula(r.texto, estado)} ({fmt_hora(r.quando.time())})" for r in registros
               if r.tipo == "recusa" and "atividade" not in r.texto]
    if recusas:
        corpo.append(f"🙅 *Recusou:* {juntar(recusas)}")
    sintomas = [f"{r.texto.lower()} ({fmt_hora(r.quando.time())})" for r in registros if r.tipo == "sintoma"]
    if sintomas:
        corpo.append(f"🤒 *Queixas:* {juntar(sintomas)}")
    alertas = [r for r in registros if r.tipo == "alerta"]
    if alertas:
        detalhes = juntar([f"às {fmt_hora(a.quando.time().replace(second=0))} ({a.texto})" for a in alertas])
        corpo.append(f"🚨 *{'Alerta' if len(alertas) == 1 else 'Alertas'}:* {detalhes}")
    perdas = [r.texto for r in registros if r.tipo == "perda"]
    if perdas:
        corpo.append(f"📦 *Estoque:* {juntar(perdas)} (já descontei)")
    comprar = [f"{c.nome} → {estrategia(estado, c, agora).texto}" for c in pendentes(estado, agora, 3)]
    if comprar:
        corpo.append("🛒 *Comprar logo:* " + "; ".join(comprar))
    if not corpo:
        corpo.append("Nada foi registrado hoje.")

    proxima = estado.proxima_consulta(dia)
    if proxima:
        texto = f"📅 *Próximo:* {proxima.rotulo} {fmt_quando(proxima.data, proxima.hora, dia)}"
        if proxima.acompanhante:
            acompanhante = estado.pessoa(proxima.acompanhante)
            if acompanhante:
                texto += f", com {acompanhante.com_artigo}"
        corpo.append(texto)
    return no_genero("\n".join(linhas + corpo), idoso)
