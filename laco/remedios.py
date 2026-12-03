"""Remédios: as doses do dia, a confirmação por duas pessoas e a conta do estoque.

Regras fixas (Python, sem IA):
- A dose só fica CONFIRMADA quando alguém além da pessoa idosa confirma: a cuidadora que
  está com ela ou a pessoa responsável. Se só a pessoa idosa disser que tomou, o Laço pede
  a conferência.
- Se ninguém confirmar, o Laço cobra de 30 em 30 minutos, por até 3 horas.
- O estoque é descontado a cada dose confirmada. Dose sem confirmação também é descontada
  no fim do dia: na dúvida, contamos como tomada, para o aviso de compra chegar mais cedo.
- O Laço nunca muda remédio, dose ou horário: só segue o cadastro, como está na receita.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Optional

from .modelos import Compra, Dose, Estado, Pessoa, Remedio
from .texto import fmt_data, fmt_hora, normalizar

CONFIRMADAS = ("confirmada",)
ABERTAS = ("lembrada", "idosa_disse", "nao_tomou")


def hora_de(texto: str) -> time:
    h, m = (int(x) for x in texto.split(":"))
    return time(h, m)


def fmt_horario(horario: str) -> str:
    return fmt_hora(hora_de(horario))


def dentro_do_horario(faixa: Optional[str], agora: time) -> bool:
    """'08:00-17:00' contém agora? Sem faixa cadastrada, vale o dia todo."""
    if not faixa or "-" not in faixa:
        return True
    inicio, fim = (x.strip() for x in faixa.split("-", 1))
    try:
        return hora_de(inicio) <= agora <= hora_de(fim)
    except ValueError:
        return True


def cuidadora_de_plantao(estado: Estado, agora: datetime) -> Optional[Pessoa]:
    for c in estado.pessoas_com_papel("cuidador"):
        disp = c.disponibilidade
        if agora.weekday() in disp.dias_de_trabalho and dentro_do_horario(disp.horario_de_trabalho, agora.time()):
            return c
    return None


def quem_confere(estado: Estado, agora: datetime) -> Pessoa:
    """Quem confere a dose primeiro: a cuidadora, se estiver no turno; senão, a responsável."""
    return cuidadora_de_plantao(estado, agora) or estado.responsavel


def quem_conferem(estado: Estado, agora: datetime) -> list[Pessoa]:
    """Quem pode conferir a dose. No turno: a cuidadora. Fora do turno: a cuidadora (ela pode estar junto, a rotina
    muda) e a responsável. Vale quem responder primeiro."""
    no_turno = cuidadora_de_plantao(estado, agora)
    if no_turno is not None:
        return [no_turno]
    pessoas = estado.pessoas_com_papel("cuidador") + [estado.responsavel]
    return list({p.id: p for p in pessoas}.values())


def achar_remedio(estado: Estado, nome: Optional[str]) -> Optional[Remedio]:
    """Acha o remédio pelo nome ou pelo "para que" ("o da pressão"), aceitando erro de digitação ("lozartana")."""
    alvo = normalizar(nome)
    if not alvo:
        return None
    for r in estado.familia.remedios:
        nomes = {normalizar(r.nome), normalizar(r.para_que)}
        if alvo in nomes or any(n and (n in alvo or alvo in n) for n in nomes):
            return r
    candidatos = {normalizar(r.nome): r for r in estado.familia.remedios}
    for palavra in [alvo] + alvo.split():
        parecido = difflib.get_close_matches(palavra, list(candidatos), n=1, cutoff=0.75)
        if parecido and len(palavra) >= 4:
            return candidatos[parecido[0]]
    return None


# ---------------------------------------------------------------------------
# Doses do dia
# ---------------------------------------------------------------------------
def horarios(estado: Estado) -> list[str]:
    return sorted({h for r in estado.familia.remedios for h in r.horarios})


def remedios_do_horario(estado: Estado, horario: str) -> list[Remedio]:
    return [r for r in estado.familia.remedios if horario in r.horarios]


def garantir_doses(estado: Estado, dia: date) -> list[Dose]:
    """Cria (uma vez) as doses do dia a partir do cadastro e devolve as doses do dia, em ordem."""
    existentes = {d.horario for d in estado.doses if d.data == dia}
    for h in horarios(estado):
        if h not in existentes:
            estado.doses.append(Dose(id=estado.novo_id("d"), data=dia, horario=h,
                                     remedios=[r.nome for r in remedios_do_horario(estado, h)]))
    return sorted((d for d in estado.doses if d.data == dia), key=lambda d: d.horario)


def dose_do_horario(estado: Estado, dia: date, horario: str) -> Optional[Dose]:
    garantir_doses(estado, dia)
    return next((d for d in estado.doses if d.data == dia and d.horario == horario), None)


def inicio_da_dose(dose: Dose, tz) -> datetime:
    return datetime.combine(dose.data, hora_de(dose.horario), tzinfo=tz)


def dose_para_confirmar(estado: Estado, agora: datetime, horario: Optional[str] = None,
                        remedio: Optional[Remedio] = None) -> Optional[Dose]:
    """A dose de hoje a que uma confirmação se refere: a do horário falado, ou a mais perto de agora
    entre as que já chegaram (até 1 hora antes) e ainda não foram confirmadas."""
    doses = garantir_doses(estado, agora.date())
    if remedio is not None:
        doses = [d for d in doses if remedio.nome in d.remedios]
    if horario:
        alvo = next((d for d in doses if d.horario == horario), None)
        if alvo:
            return alvo
    minutos_agora = agora.hour * 60 + agora.minute
    candidatas = [d for d in doses if d.status not in CONFIRMADAS
                  and hora_de(d.horario).hour * 60 + hora_de(d.horario).minute <= minutos_agora + 60]
    if not candidatas:
        return None
    alvo_min = minutos_agora
    if horario:
        alvo_min = hora_de(horario).hour * 60 + hora_de(horario).minute
    return min(candidatas, key=lambda d: abs(hora_de(d.horario).hour * 60 + hora_de(d.horario).minute - alvo_min))


def marcar_idosa_disse(dose: Dose, agora: datetime) -> None:
    if dose.status in CONFIRMADAS:
        return
    dose.status = "idosa_disse"
    dose.idosa_disse_em = agora
    if dose.lembrada_em is None:
        dose.lembrada_em = agora


NEGA_DOSE = r"\b(?:nao|menos|exceto|sem|faltou|faltando|esqueceu|esqueci|recusou|cuspiu)\b"
SO_DOSE = r"\b(?:so|somente|apenas)\b"


def _citados(estado: Estado, dose: Dose, trecho: str) -> list[str]:
    """Quais remédios da dose aparecem no trecho: pelo nome (mesmo com erro de digitação) ou por "o da pressão"."""
    ws = [w for w in re.findall(r"[a-z0-9]+", trecho) if len(w) >= 4]
    achados = []
    for nome in dose.remedios:
        alvo = normalizar(nome).split()[0]
        r = achar_remedio(estado, nome)
        para = normalizar(r.para_que).split()[0] if r and r.para_que else ""
        pelo_nome = any(w == alvo or difflib.SequenceMatcher(None, w, alvo).ratio() >= 0.8 for w in ws)
        pelo_uso = bool(para) and re.search(rf"\b(?:d[ao]s?|o|a) {re.escape(para)}\b", trecho)
        if pelo_nome or pelo_uso:
            achados.append(nome)
    return achados


def parte_da_dose(estado: Estado, dose: Dose, texto: Optional[str]) -> Optional[tuple[list[str], list[str]]]:
    """'Só a Losartana', 'tomou tudo menos a Vitamina D', 'o da pressão sim, a vitamina não': quando só PARTE dos
    remédios do horário foi tomada, devolve (tomados, faltam). None se não há certeza (aí vale a dose inteira)."""
    if len(dose.remedios) < 2 or not texto:
        return None
    t = normalizar(texto)
    tomados: set[str] = set()
    faltam: set[str] = set()
    so = False
    for trecho in re.split(r"\bmas\b|\bporem\b|\bso que\b|[,;.!]|\be\b", t):
        citados = _citados(estado, dose, trecho)
        if not citados:
            continue
        if re.search(NEGA_DOSE, trecho):
            faltam.update(citados)
        else:
            tomados.update(citados)
            so = so or bool(re.search(SO_DOSE, trecho))
    if not faltam and not so:
        return None    # citou o nome sem dizer "só" nem "não": não dá para ter certeza de que foi só parte
    if so and not faltam:
        faltam = set(dose.remedios) - tomados
    if faltam and not tomados:
        tomados = set(dose.remedios) - faltam
    if not tomados or not faltam or tomados & faltam:
        return None
    return [n for n in dose.remedios if n in tomados], [n for n in dose.remedios if n in faltam]


def com_artigo(nomes: list[str]) -> str:
    """'a Vitamina D', 'o Omeprazol', 'a Losartana e a Vitamina D'."""
    def um(nome: str) -> str:
        primeira = normalizar(nome).split(" ")[0] if nome else ""
        return f"{'a' if primeira.endswith('a') else 'o'} {nome}"
    partes = [um(n) for n in nomes]
    return partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " e " + partes[-1]


def separar_dose(estado: Estado, dose: Dose, faltam: list[str]) -> Dose:
    """Tira da dose os remédios que ficaram faltando e cria uma dose só com eles (o Laço continua lembrando)."""
    dose.remedios = [n for n in dose.remedios if n not in faltam]
    nova = Dose(id=estado.novo_id("d"), data=dose.data, horario=dose.horario, remedios=list(faltam),
                status="nao_tomou", lembrada_em=dose.lembrada_em, cobrancas=dose.cobrancas)
    estado.doses.append(nova)
    return nova


def confirmar_dose(estado: Estado, dose: Dose, por: str, agora: datetime) -> None:
    """Confirmação de alguém que não é a pessoa idosa. Desconta o estoque."""
    if por not in dose.confirmado_por:
        dose.confirmado_por.append(por)
    if dose.status in CONFIRMADAS:
        return
    dose.status = "confirmada"
    dose.confirmada_em = agora
    descontar(estado, dose)


def descontar(estado: Estado, dose: Dose, estimada: bool = False) -> None:
    if dose.estoque_descontado:
        return
    for nome in dose.remedios:
        r = achar_remedio(estado, nome)
        if r is None or r.estoque is None or not r.unidades_por_dose:
            continue
        r.estoque = max(0.0, r.estoque - r.unidades_por_dose)
    dose.estoque_descontado = True
    dose.estimada = estimada


def preencher_dias_sem_rotina(estado: Estado, hoje: date, maximo: int = 60) -> None:
    """Se o Laço ficou dias sem rodar (ou o relógio da demo pulou), cria as doses desses dias para a conta do
    estoque não ficar parada no tempo: elas entram como sem confirmação e são descontadas (na dúvida, conta)."""
    if not estado.doses:
        return
    ultimo = max(d.data for d in estado.doses)
    dia = ultimo + timedelta(days=1)
    criados = 0
    while dia < hoje and criados < maximo:
        garantir_doses(estado, dia)
        dia += timedelta(days=1)
        criados += 1


def fechar_dias_anteriores(estado: Estado, hoje: date) -> list[str]:
    """Doses de dias passados que ficaram sem confirmação: descontamos do estoque (na dúvida, conta)."""
    preencher_dias_sem_rotina(estado, hoje)
    notas = []
    for dose in estado.doses:
        if dose.data >= hoje or dose.estoque_descontado:
            continue
        if dose.status == "nao_tomou":
            dose.estoque_descontado = True  # alguém confirmou que não tomou: o comprimido continua em casa
            continue
        descontar(estado, dose, estimada=dose.status != "confirmada")
        if dose.status in ABERTAS + ("agendada",):
            dose.status = "sem_confirmacao"
        notas.append(f"{dose.horario} de {dose.data:%d/%m}")
    return notas


# ---------------------------------------------------------------------------
# Estoque
# ---------------------------------------------------------------------------
@dataclass
class Projecao:
    remedio: Remedio
    unidades: float
    por_dia: float
    dias_ate_acabar: int            # 0 = já falta para uma dose de hoje (sem mexer na reserva)
    falta_em: Optional[datetime]    # a primeira dose que já usaria a reserva de segurança
    reserva: float = 0.0            # comprimidos guardados de reserva (se algum cair)


def projecao(estado: Estado, remedio: Remedio, agora: datetime, horizonte: int = 90) -> Optional[Projecao]:
    """Quantos dias o estoque dura, dose por dose, a partir de agora, guardando uma reserva de segurança
    (2 doses, se nada for dito no .env): um comprimido pode cair, uma caixa pode atrasar. Sempre antecipar."""
    por_dose = remedio.unidades_por_dose
    if remedio.estoque is None or not por_dose or not remedio.horarios:
        return None
    reserva = max(0, estado.reserva_doses) * por_dose
    sobra = remedio.estoque - reserva
    por_dia = por_dose * len(remedio.horarios)
    for d in range(horizonte):
        dia = agora.date() + timedelta(days=d)
        for h in sorted(remedio.horarios):
            if d == 0:
                dose = next((x for x in estado.doses if x.data == dia and x.horario == h), None)
                if dose and dose.estoque_descontado:
                    continue  # já saiu do estoque
                if dose and dose.status == "nao_tomou" and inicio_da_dose(dose, agora.tzinfo) < agora - timedelta(hours=3):
                    continue
            if sobra + 1e-9 < por_dose:
                return Projecao(remedio, remedio.estoque, por_dia, d,
                                datetime.combine(dia, hora_de(h), tzinfo=agora.tzinfo), reserva)
            sobra -= por_dose
    return Projecao(remedio, remedio.estoque, por_dia, horizonte, None, reserva)


def precisa_comprar(proj: Optional[Projecao], dias_aviso: int) -> bool:
    return proj is not None and proj.falta_em is not None and proj.dias_ate_acabar <= dias_aviso


def fmt_unidades(qtd: float, unidade: str) -> str:
    n = int(qtd) if float(qtd).is_integer() else qtd
    plural = unidade if n == 1 else ("cápsulas" if unidade == "cápsula" else f"{unidade}s")
    texto = f"{n}".replace(".", ",")
    return f"{texto} {plural}"


def ultimo_dia(proj: Projecao) -> Optional[date]:
    """O último dia com todas as doses garantidas (sem mexer na reserva)."""
    if proj.falta_em is None:
        return None
    primeira = min(hora_de(h) for h in proj.remedio.horarios)
    falta = proj.falta_em
    return falta.date() - timedelta(days=1) if falta.time() <= primeira else falta.date()


def texto_projecao(proj: Projecao, hoje: date) -> str:
    """'Losartana (pressão) acaba em 3 dias: sobram 5 comprimidos e 2 ficam de reserva, então dá até segunda (09/11).'"""
    r = proj.remedio
    unidade = r.unidade or "comprimido"
    sobra = fmt_unidades(proj.unidades, unidade)
    if proj.falta_em is None:
        return f"{r.nome}: {sobra} em casa, dá para mais de {proj.dias_ate_acabar} dias."
    falta = proj.falta_em
    if proj.unidades + 1e-9 < (r.unidades_por_dose or 1):
        plural = "as cápsulas" if unidade == "cápsula" else "os comprimidos"
        quando = (f"A dose de hoje às {fmt_hora(falta.time())}" if falta.date() == hoje else
                  f"A próxima dose, {fmt_data(falta.date(), hoje)}, às {fmt_hora(falta.time())},")
        return f"{r.nome} ({r.para_que}): acabaram {plural} em casa. {quando} ainda não está garantida."
    reserva = fmt_unidades(proj.reserva, unidade).split(" ", 1)[0] if proj.reserva else ""
    if proj.dias_ate_acabar == 0:
        if proj.reserva and proj.unidades <= proj.reserva + 1e-9:
            return (f"{r.nome} ({r.para_que}): {'sobra só' if float(proj.unidades) == 1.0 else 'sobram só'} {sobra}, "
                    f"que já são a reserva de segurança. Precisa comprar hoje.")
        return (f"{r.nome} ({r.para_que}): o estoque não cobre a dose de hoje às {fmt_hora(falta.time())} "
                f"({'sobra' if float(proj.unidades) == 1.0 else 'sobram'} {sobra}). Precisa comprar hoje.")
    ultimo = ultimo_dia(proj)
    quando = "amanhã" if proj.dias_ate_acabar == 1 else f"em {proj.dias_ate_acabar} dias"
    um = float(proj.unidades) == 1.0
    texto = f"{r.nome} ({r.para_que}) acaba {quando}: {'sobra' if um else 'sobram'} {sobra}"
    if proj.reserva:
        texto += f" e {reserva} {'fica' if reserva == '1' else 'ficam'} de reserva (se algum cair), então dá"
    else:
        texto += f", que {'dá' if um else 'dão'}"
    return texto + f" até {fmt_data(ultimo, hoje)}."


def registrar_compra(estado: Estado, remedio: Remedio, caixas: float, unidades_por_caixa: int, por: str,
                     agora: datetime) -> float:
    """Soma a compra ao estoque. Devolve quantos comprimidos entraram."""
    caixas = max(0.0, float(caixas))
    unidades = caixas * int(unidades_por_caixa)
    remedio.unidades_por_caixa = int(unidades_por_caixa)
    remedio.estoque = (remedio.estoque or 0.0) + unidades
    remedio.estoque_atualizado_em = agora
    estado.compras.append(Compra(quando=agora, remedio=remedio.nome, caixas=caixas,
                                 unidades_por_caixa=int(unidades_por_caixa), por=por))
    return unidades


def registrar_contagem(remedio: Remedio, unidades: float, agora: datetime) -> None:
    """Alguém contou os comprimidos em casa: a conta passa a partir deste número."""
    remedio.estoque = max(0.0, float(unidades))
    remedio.estoque_atualizado_em = agora


