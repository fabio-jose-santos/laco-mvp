"""Cartão de emergência: números oficiais, família, serviços 24h perto e a ficha para o SAMU.

Os números são os serviços públicos nacionais (gratuitos, 24 horas):
- 192 SAMU, 193 Bombeiros, 190 Polícia Militar
- 188 CVV (Centro de Valorização da Vida): apoio emocional
- 100 Disque Direitos Humanos: denúncia de violência contra a pessoa idosa
- 136 Disque Saúde: informações do Ministério da Saúde
"""
from __future__ import annotations

import re
from typing import Optional

from .modelos import Estado, Local
from .recursos import provavel_24h, tem_numero
from .texto import fmt_distancia, juntar

NUMEROS = [
    {"nome": "SAMU", "numero": "192", "quando": "emergência médica: dor no peito, falta de ar, desmaio, sinais de AVC"},
    {"nome": "Bombeiros", "numero": "193", "quando": "queda grave, resgate, incêndio"},
    {"nome": "Polícia Militar", "numero": "190", "quando": "perigo ou violência acontecendo agora"},
    {"nome": "CVV", "numero": "188", "quando": "apoio emocional, de graça, 24 horas"},
    {"nome": "Disque 100", "numero": "100", "quando": "denúncia de violência ou maus-tratos contra a pessoa idosa"},
    {"nome": "Disque Saúde", "numero": "136", "quando": "dúvidas e informações do Ministério da Saúde"},
]

PALAVRAS_CARDIO = ("pressao", "hipertens", "coracao", "cardio", "infarto", "arritmia")


def prioridade(estado: Estado) -> Optional[str]:
    """Especialidade ligada aos problemas de saúde cadastrados (hoje: pressão/coração -> cardiologia)."""
    from .texto import normalizar
    texto = normalizar(" ".join(estado.familia.saude.condicoes) + " "
                       + " ".join(r.para_que for r in estado.familia.remedios))
    return "cardiologia" if any(p in texto for p in PALAVRAS_CARDIO) else None


def link_mapa(l: Local) -> str:
    """Abre a rota no Google Maps (celular ou computador), mesmo sem o número no endereço."""
    return f"https://www.google.com/maps/dir/?api=1&destination={l.lat:.6f},{l.lon:.6f}"


def endereco_do_local(l: Local) -> str:
    if not l.endereco:
        return "endereço não informado no mapa (use o link da rota)"
    return l.endereco if tem_numero(l.endereco) else f"{l.endereco}, s/n no mapa (use o link da rota)"


def descrever_local(l: Local, com_categoria: bool = True) -> str:
    """'UPA 24h Vergueiro (UPA): 1,2 km · 24h · tel. (11) 3333-4444 · nota 4,5 (320 avaliações) (Rua X, 123)'"""
    nome = f"{l.nome} ({l.categoria})" if com_categoria and l.categoria.lower() not in l.nome.lower() else l.nome
    partes = [f"{nome}: {fmt_distancia(l.distancia_m)}"]
    if provavel_24h(l):
        partes.append("24h" if l.aberto_24h else "costuma ser 24h")
    if "cardiologia" in l.especialidades:
        partes.append("cardiologia")
    if l.telefone:
        partes.append(f"tel. {l.telefone}")
    if l.nota is not None:
        avaliacoes = f" ({l.avaliacoes} avaliações)" if l.avaliacoes else ""
        partes.append(f"nota {str(l.nota).replace('.', ',')}{avaliacoes}")
    texto = " · ".join(partes)
    if l.endereco:
        texto += f" ({l.endereco})"
    return texto


def cartao_local(l: Local) -> str:
    """Um serviço de saúde em poucas linhas, com o que se precisa na hora: endereço, telefone e rota."""
    nome = l.nome if l.categoria.lower() in l.nome.lower() else f"{l.nome} ({l.categoria})"
    topo = f"🏥 *{nome}* · {fmt_distancia(l.distancia_m)}"
    if provavel_24h(l):
        topo += " · 24h" if l.aberto_24h else " · costuma ser 24h"
    linhas = [topo, f"📍 {endereco_do_local(l)}"]
    if l.telefone:
        linhas.append(f"📞 {l.telefone}")
    linhas.append(f"🗺️ Como chegar: {link_mapa(l)}")
    return "\n".join(linhas)


def endereco_completo(estado: Estado) -> str:
    """'Rua Maria Antônia de Souza, 120 (casa 2) – Vila São Judas Tadeu, Avaré/SP, CEP 18705-480'."""
    familia = estado.familia
    e = estado.endereco or {}
    rua = e.get("logradouro")
    if rua:
        texto = f"{rua}, {familia.numero}" if familia.numero else f"{rua}, número não informado"
    else:
        texto = f"Número {familia.numero}" if familia.numero else "Número não informado"
    if familia.complemento:
        texto += f" ({familia.complemento})"
    cidade = "/".join(x for x in (e.get("cidade"), e.get("uf")) if x)
    texto += " – " + ", ".join(x for x in (e.get("bairro"), cidade) if x) if (e.get("bairro") or cidade) else ""
    texto += f", CEP {familia.cep}"
    if familia.referencia:
        texto += f". Referência: {familia.referencia}"
    return texto


def ficha_samu(estado: Estado) -> str:
    """O que o atendente do SAMU costuma perguntar, num texto só."""
    idoso = estado.idoso
    saude = estado.familia.saude
    partes = [idoso.nome]
    if saude.idade:
        partes.append(f"{saude.idade} anos")
    texto = ", ".join(partes) + "."
    if saude.condicoes:
        texto += f" Problemas de saúde informados pela família: {juntar(saude.condicoes)}."
    if estado.familia.remedios:
        remedios = juntar([f"{r.nome} ({r.como_tomar}, às {juntar(r.horarios)})" for r in estado.familia.remedios])
        texto += f" Remédios: {remedios}."
    alergias = [a for a in saude.alergias if a]
    texto += f" Alergias: {juntar(alergias) if alergias else 'nenhuma informada'}."
    if saude.deficiencias:
        texto += f" Visão, audição e memória: {juntar(saude.deficiencias)}."
    if saude.aparelhos:
        texto += f" Usa {juntar(saude.aparelhos)}."
    movimento = {"com_apoio": "Anda com apoio.", "nao_anda": "Não anda."}.get(saude.mobilidade or "")
    if movimento:
        texto += f" {movimento}"
    if saude.dificuldade_engolir:
        texto += " Tem dificuldade para engolir."
    if (estado.endereco or {}).get("logradouro") or estado.familia.numero:
        texto += f" Endereço: {endereco_completo(estado)}."
    texto += f" Responsável: {estado.responsavel.nome}."
    return texto


def _ultimas_do_relogio(estado: Estado) -> str:
    """'118 bpm e oxigenação 95% (14h30)': as últimas medições das 2 horas mais recentes, para o atendente do SAMU."""
    agora = estado.agora()
    ultimas = {}
    for leitura in reversed(estado.sinais):
        if leitura.tipo not in ultimas and (agora - leitura.quando).total_seconds() <= 7200:
            ultimas[leitura.tipo] = leitura
    partes = []
    if "fc" in ultimas:
        partes.append(f"{ultimas['fc'].valor:.0f} bpm")
    if "spo2" in ultimas:
        partes.append(f"oxigenação {ultimas['spo2'].valor:.0f}%")
    if not partes:
        return ""
    quando = max(l.quando for l in ultimas.values())
    return " e ".join(partes) + f" ({quando.hour}h{quando.minute:02d})"


def ficha_visual(estado: Estado) -> str:
    """A ficha de emergência em linhas curtas: para mostrar ou ler para o atendente do SAMU (qualquer pessoa
    da rede pode pedir)."""
    idoso = estado.idoso
    saude = estado.familia.saude
    linhas = [f"🚑 *Ficha de emergência: {idoso.nome}*"]
    if saude.idade:
        linhas.append(f"👤 {saude.idade} anos")
    if saude.condicoes:
        linhas.append(f"🩺 {juntar(saude.condicoes)}")
    if estado.familia.remedios:
        linhas.append("💊 " + "; ".join(f"{r.nome} ({r.como_tomar}, {juntar([h.replace(':00', 'h') for h in r.horarios])})"
                                        for r in estado.familia.remedios))
    alergias = [a for a in saude.alergias if a]
    linhas.append(f"⚠️ Alergia: {juntar(alergias) if alergias else 'nenhuma informada'}")
    extras = saude.deficiencias + [f"usa {a}" for a in saude.aparelhos]
    movimento = {"com_apoio": "anda com apoio", "nao_anda": "não anda"}.get(saude.mobilidade or "")
    if movimento:
        extras.append(movimento)
    if saude.dificuldade_engolir:
        extras.append("dificuldade para engolir")
    if extras:
        linhas.append("👂 " + " · ".join(extras))
    relogio = _ultimas_do_relogio(estado)
    if relogio:
        linhas.append(f"⌚ Relógio: {relogio}")
    linhas.append(f"🏠 {endereco_completo(estado)}")
    if not estado.familia.numero:
        linhas.append("❗ Falta o número da casa no cadastro: me diga qual é, para a ficha ficar completa.")
    contatos = [p for p in estado.familia.pessoas if p.papel in ("responsavel", "rede", "cuidador")]
    linhas.append("👨‍👩‍👧 " + " · ".join(
        f"{p.nome} ({p.parentesco or p.papel})" + (f" {formatar_telefone(p.whatsapp)}" if p.whatsapp else "")
        for p in contatos))
    linhas.append("📞 Emergência: SAMU 192")
    return "\n".join(linhas)


def formatar_telefone(numero: str) -> str:
    d = re.sub(r"\D", "", numero or "")
    if d.startswith("55") and len(d) >= 12:
        d = d[2:]
    if len(d) == 11:
        return f"({d[:2]}) {d[2:7]}-{d[7:]}"
    if len(d) == 10:
        return f"({d[:2]}) {d[2:6]}-{d[6:]}"
    return numero


def cartao(estado: Estado) -> dict:
    """Os dados do cartão de emergência para a tela."""
    familia = [{"nome": p.nome, "papel": p.parentesco or p.papel, "whatsapp": p.whatsapp or ""}
               for p in estado.familia.pessoas if p.id != estado.idoso.id]
    servicos = [{"nome": l.nome, "categoria": l.categoria, "distancia": fmt_distancia(l.distancia_m),
                 "endereco": endereco_do_local(l), "telefone": l.telefone or "", "h24": provavel_24h(l),
                 "rota": link_mapa(l),
                 "h24_confirmado": bool(l.aberto_24h), "nota": l.nota, "avaliacoes": l.avaliacoes,
                 "link": l.link or "", "fonte": l.fonte, "cardiologia": "cardiologia" in l.especialidades}
                for l in estado.emergencia]
    return {"numeros": NUMEROS, "familia": familia, "servicos": servicos, "fonte": estado.emergencia_fonte,
            "ficha": ficha_samu(estado), "ficha_visual": ficha_visual(estado), "prioridade": prioridade(estado),
            "endereco_casa": endereco_completo(estado), "falta_numero": not estado.familia.numero}


def texto_emergencia(estado: Estado) -> str:
    """Os contatos de emergência (a ficha vai em outra bolha)."""
    return ("📞 *Contatos de emergência*\n"
            "SAMU 192 (emergência médica) · Bombeiros 193 · Polícia 190\n"
            "CVV 188 (apoio emocional, 24h) · Disque 100 (violência contra a pessoa idosa)\n"
            "Em emergência, ligue primeiro para o 192: o SAMU orienta e decide para onde levar.")


def bolhas_emergencia(estado: Estado, titulo: str = "Serviços 24h mais perto da casa") -> list[str]:
    """Contatos, os serviços 24h (cada um com endereço, telefone e rota) e a ficha, em bolhas separadas."""
    bolhas = [texto_emergencia(estado)]
    if estado.emergencia:
        bolhas.append(f"{titulo}:\n\n" + "\n\n".join(cartao_local(l) for l in estado.emergencia[:3]))
    bolhas.append(ficha_visual(estado))
    return bolhas
