"""Rotina automática: o que o Laço faz sozinho ao longo do dia.

O servidor chama Rotina.tick() a cada poucos segundos (e logo depois que o relógio da demo muda).
Cada evento tem uma janela de horário e sai uma vez só (fica marcado em estado.eventos). Se o
relógio pular muito para a frente, o Laço só manda o que ainda faz sentido: não despeja dez
mensagens atrasadas de uma vez.

Horários:
  07:00        plano de calor (ou de frio) para quem está com a pessoa idosa, só em dia de alerta
  07:30        bom dia para a pessoa idosa, com a agenda do dia
  início turno roteiro de cuidado do dia para a cuidadora (remédios, água, comida, fralda, atenção)
  remédios     lembrete no horário; cobrança a cada 30 min até alguém (além dela) confirmar, por até 3 h
  09:00        atividade física do dia (se houver plano)
  10h a 16h    água de 2 em 2 horas (só em dia de calor) e checagem do calor às 15h
  10:30, 15:30 conversa com a pessoa idosa (com água e lanche)
  09h a 21h    lembrete de compra: remédios e fraldas que acabam em até 3 dias, com a melhor data para
               comprar (aproveitando a próxima consulta, se der); um aviso por dia até a compra
  ficha        conta nova: começa na hora (qualquer horário); pela metade: chama de novo em 2 dias, das 9h às 21h
  12:30        recado de carinho para a responsável (e, uma vez por semana, para a rede)
  19:00        véspera de consulta: lembrete e o plano da saída para quem leva
  hora de sair aviso para quem leva (hora de sair e o que levar) e para a pessoa idosa
  domingo 18h  a semana: compromissos, compras, atividade, calor e pontos de atenção
  19:30        boa noite
  20:30        resumo do dia para a responsável

Um assunto de cada vez (laco/atencao.py): o que não tem hora certa (ficha, compras, carinho) espera a pessoa ficar
livre, um aviso por vez, na ordem das etapas abaixo (ficha da conta nova, compras, ficha pela metade, carinho).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Optional

from . import atencao, atividade, dispositivos, ficha, saidas
from .clima import ar_ruim, uv_alto
from .compras import pendentes
from .lembretes import texto_lembrete_consulta
from .modelos import TIPOS_SAIDA, DiaClima, Mensagem
from .remedios import (ABERTAS, cuidadora_de_plantao, fechar_dias_anteriores, garantir_doses, hora_de,
                       inicio_da_dose, quem_confere)
from .texto import fmt_hora, juntar

if TYPE_CHECKING:  # pragma: no cover
    from .coordenador import Coordenador

log = logging.getLogger("laco.rotina")

MAX_COBRANCA_MIN = 180


class Rotina:
    def __init__(self, coordenador: "Coordenador"):
        self.c = coordenador
        self.e = coordenador.estado
        self.config = coordenador.config

    # ------------------------------------------------------------------
    def tick(self, agora: Optional[datetime] = None) -> list[Mensagem]:
        agora = agora or self.e.agora()
        fechar_dias_anteriores(self.e, agora.date())
        garantir_doses(self.e, agora.date())
        for s in self.e.familia.suprimentos:     # a contagem do cadastro vale a partir da primeira volta da rotina
            if s.estoque is not None and s.contado_em is None:
                s.contado_em = agora
        mensagens: list[Mensagem] = []
        self._enviadas = mensagens
        self._pedidos: set[tuple[str, str]] = set()
        # primeiro o que é urgente e o que tem hora certa; por último o que espera a pessoa ficar livre (um por vez)
        for etapa in (self._emergencia_aberta, self._relogio, self._clima, self._bom_dia, self._roteiro_cuidadora, self._remedios, self._atividade,
                      self._agua, self._conversa, self._consultas, self._semana, self._boa_noite, self._resumo,
                      self._ficha_nova, self._compras, self._ficha, self._carinho):
            try:
                mensagens += etapa(agora)
            except Exception:  # noqa: BLE001 - uma etapa com problema não pode parar as outras
                log.exception("Erro na etapa %s da rotina", etapa.__name__)
        atencao.arrumar(self.e, self._pedidos)
        self._limpar(agora)
        return mensagens

    # --- ajudantes --------------------------------------------------------
    def _ocupada(self, pessoa_id: str) -> bool:
        """A pessoa já recebeu mensagens nesta volta da rotina?"""
        return any(m.para == pessoa_id for m in getattr(self, "_enviadas", []))

    def _pode(self, pessoa_id: str, assunto: str, rotulo: str, agora: datetime, importante: bool = False) -> bool:
        """Um assunto de cada vez: o aviso sem hora certa só sai se a pessoa estiver livre; senão, vai para a fila."""
        self._pedidos.add((pessoa_id, assunto))
        sit = atencao.situacao(self.e, pessoa_id, agora, getattr(self, "_enviadas", []), importante)
        if not sit.livre:
            atencao.esperar(self.e, pessoa_id, assunto, rotulo, sit.motivo, agora)
        return sit.livre

    def _saiu(self, pessoa_id: str, assunto: str, msgs: list[Mensagem], agora: datetime) -> list[Mensagem]:
        """Marca que o aviso saiu (respiro até o próximo) e conta nos bastidores se ele esperou na fila."""
        if msgs:
            nota = atencao.saiu(self.e, pessoa_id, assunto, agora)
            ultima = next((m for m in reversed(msgs) if m.para == pessoa_id), None)
            if nota and ultima is not None:
                ultima.bastidores.append(nota)
        return msgs

    def _uma_vez(self, chave: str, agora: datetime) -> bool:
        if chave in self.e.eventos:
            return False
        self.e.eventos[chave] = agora.isoformat()
        return True

    @staticmethod
    def _janela(agora: datetime, hhmm: str, minutos: int = 90) -> bool:
        inicio = datetime.combine(agora.date(), hora_de(hhmm), tzinfo=agora.tzinfo)
        return inicio <= agora < inicio + timedelta(minutes=minutos)

    def _limpar(self, agora: datetime) -> None:
        limite = (agora.date() - timedelta(days=8)).isoformat()
        self.e.eventos = {k: v for k, v in self.e.eventos.items() if k[:10] >= limite or not k[:4].isdigit()}

    def dia_clima(self, dia: date) -> Optional[DiaClima]:
        return next((d for d in self.e.clima if d.data == dia), None)

    def calor(self, dia: date) -> Optional[float]:
        d = self.dia_clima(dia)
        if d and d.sensacao_max is not None and d.sensacao_max >= self.config.limite_calor:
            return d.sensacao_max
        return None

    def dias_seguidos_de_calor(self, dia: date) -> int:
        n = 0
        while self.calor(dia + timedelta(days=n)) is not None:
            n += 1
        return n

    @property
    def idoso(self):
        return self.e.idoso

    def _tratamento(self) -> str:
        return {"a": "a senhora", "o": "o senhor"}.get(self.idoso.artigo, "você")

    # --- etapas -------------------------------------------------------------
    def _clima(self, agora: datetime) -> list[Mensagem]:
        if not self._janela(agora, "07:00", 300):
            return []
        dia = agora.date()
        idoso = self.idoso
        perto = quem_confere(self.e, agora.replace(hour=max(agora.hour, 9)))
        destinos = list(dict.fromkeys([perto.id, self.e.responsavel.id]))
        sensacao = self.calor(dia)
        if sensacao is not None:
            if not self._uma_vez(f"{dia}:plano_calor", agora):
                return []
            seguidos = self.dias_seguidos_de_calor(dia)
            onda = f" Pela previsão, é uma onda de calor: {seguidos} dias seguidos." if seguidos >= 3 else ""
            bolhas = [
                f"🌡️ *Hoje vai fazer muito calor*: sensação de até {round(sensacao)} °C.{onda}",
                f"Para cuidar {ficha.de_quem(idoso)} hoje:\n"
                f"💧 Água de hora em hora, mesmo sem sede\n"
                f"👕 Roupas leves e casa ventilada (cortinas fechadas no sol forte)\n"
                f"🚫 Nada de sol nem atividade física das 10h às 16h\n"
                f"🧊 Pano úmido no rosto, no pescoço e nos punhos se o calor apertar\n"
                f"☕ Pouco café e nada de bebida alcoólica",
                f"⚠️ *Fique de olho*: tontura, dor de cabeça, confusão, enjoo, fraqueza, pele quente e seca. Se "
                f"aparecer: lugar fresco, água e pano úmido. Se não melhorar logo, ou se houver confusão ou desmaio, "
                f"ligue 192.\nVou lembrar {idoso.com_artigo} de beber água a cada 2 horas 💛",
            ]
            b = ["Rotina: a previsão (Open-Meteo) passou do limite de calor; o Python montou o plano de calor com as "
                 "orientações da Nota Técnica nº 38/2023 do Ministério da Saúde."]
            return [m for pid in destinos for m in self.c._bolhas(pid, bolhas, b, tipo="aviso")]
        d = self.dia_clima(dia)
        if d and d.sensacao_min is not None and d.sensacao_min <= self.config.limite_frio:
            if not self._uma_vez(f"{dia}:plano_frio", agora):
                return []
            texto = (f"🧣 *Hoje vai fazer frio* (sensação de {round(d.sensacao_min)} °C). Para {idoso.com_artigo}:\n"
                     f"🧥 Agasalho, meias e cobertor\n☕ Bebidas e comida quentes\n🚿 Cuidado com banho muito quente "
                     f"e com chão molhado\n🏠 Casa sem corrente de ar, mas arejada")
            return [self.c._msg("laco", pid, texto, tipo="aviso", bastidores=["Rotina: previsão de frio."])
                    for pid in destinos]
        return []
    def _bom_dia(self, agora: datetime) -> list[Mensagem]:
        if not self._janela(agora, "07:30", 150) or not self._uma_vez(f"{agora.date()}:bom_dia", agora):
            return []
        idoso = self.idoso
        trat = self._tratamento()
        bolhas = [f"Bom dia, {idoso.nome}! ☀️ Como {trat} dormiu?"]
        agenda = []
        horas = sorted({d.horario for d in garantir_doses(self.e, agora.date())})
        if horas:
            agenda.append("💊 remédios às " + juntar([fmt_hora(hora_de(h)) for h in horas]))
        ativs, hora_ativ = atividade.atividades_do_dia(self.e.plano_atividade, agora.weekday())
        if ativs:
            agenda.append(f"🏃 às {fmt_hora(hora_de(hora_ativ))}, {juntar([a.nome.lower() for a in ativs])}")
        for item in self.e.itens:
            if item.tipo in TIPOS_SAIDA and item.data == agora.date() and item.status != "cancelado":
                quem = self.e.pessoa(item.acompanhante) if item.acompanhante else None
                texto = "📅 " + item.rotulo + (f" às {fmt_hora(item.hora)}" if item.hora else "")
                if quem:
                    texto += f" ({quem.com_artigo} vai com {trat})"
                agenda.append(texto)
        if agenda:
            bolhas.append("Hoje tem:\n" + "\n".join(agenda) + "\nBom café da manhã! 😊")
        sensacao = self.calor(agora.date())
        if sensacao is not None:
            bolhas.append(f"Vai fazer calor hoje (sensação de até {round(sensacao)} °C), então vou lembrar {trat} de "
                          f"beber água 💧")
        return self.c._bolhas(idoso.id, bolhas, ["Rotina: bom dia com a agenda do dia (montada pelo Python)."],
                              tipo="conversa")
    def _roteiro_cuidadora(self, agora: datetime) -> list[Mensagem]:
        cuidadora = cuidadora_de_plantao(self.e, agora)
        if cuidadora is None:
            return []
        faixa = cuidadora.disponibilidade.horario_de_trabalho or "08:00-17:00"
        inicio = faixa.split("-")[0].strip() if "-" in faixa else "08:00"
        if not self._janela(agora, inicio, 120) or not self._uma_vez(f"{agora.date()}:roteiro:{cuidadora.id}", agora):
            return []
        b = ["Rotina: roteiro do dia para a cuidadora, montado pelo Python com o cadastro e a ficha de saúde "
             "(remédios como estão na receita, água, comida, fralda, atividade e pontos de atenção)."]
        return [self.c._msg("laco", cuidadora.id, self.c.roteiro_cuidadora(cuidadora), tipo="aviso", bastidores=b)]

    def _emergencia_aberta(self, agora: datetime) -> list[Mensagem]:
        return self.c.lembrar_emergencia()

    def _relogio(self, agora: datetime) -> list[Mensagem]:
        """Queda sem resposta no prazo, bateria fraca, relógio fora do pulso ou sem sinal (laco/dispositivos.py)."""
        return dispositivos.rotina(self.c, agora, self._uma_vez)

    def _remedios(self, agora: datetime) -> list[Mensagem]:
        mensagens: list[Mensagem] = []
        intervalo = max(5, self.config.intervalo_cobranca_min)
        for dose in garantir_doses(self.e, agora.date()):
            inicio = inicio_da_dose(dose, agora.tzinfo)
            if agora < inicio:
                continue
            minutos = (agora - inicio).total_seconds() / 60
            if dose.status == "agendada":
                if minutos < MAX_COBRANCA_MIN:
                    mensagens += self.c.lembrar_dose(dose)
                else:
                    dose.status = "sem_confirmacao"  # o Laço estava desligado no horário
                continue
            if dose.status not in ABERTAS:
                continue
            # a cobrança conta a partir do lembrete (se o Laço lembrou atrasado, não cobra no mesmo minuto)
            base = max(inicio, dose.lembrada_em) if dose.lembrada_em else inicio
            minutos = (agora - base).total_seconds() / 60
            if minutos >= MAX_COBRANCA_MIN:
                mensagens += self.c.dose_sem_confirmacao(dose)
                continue
            # proteção: 15 minutos sem resposta da pessoa idosa, a família e a cuidadora ficam sabendo
            if minutos >= 15 and dose.status == "lembrada" and self._uma_vez(f"{agora.date()}:aviso15:{dose.id}", agora):
                mensagens += self.c.aviso_15_minutos(dose)
            vez = int(minutos // intervalo)
            if vez >= 1 and dose.cobrancas < vez:
                dose.cobrancas = vez
                mensagens += self.c.cobrar_dose(dose, vez)
        return mensagens

    def _atividade(self, agora: datetime) -> list[Mensagem]:
        """A atividade do dia no horário combinado. Se ela deixar para depois, o Laço lembra de novo na hora
        pedida; se ninguém responder, pergunta uma vez, com jeito, umas 2 horas depois. Sem insistir mais que isso."""
        ativs, hora_ativ = atividade.atividades_do_dia(self.e.plano_atividade, agora.weekday())
        if not ativs:
            return []
        d = agora.date()
        calor = self.calor(d) is not None
        # dados externos: ar ruim (Open-Meteo Air Quality) ou sol forte no horário (índice UV) também levam para dentro
        ar = ar_ruim(self.e.ar, agora)
        sol = uv_alto(self.dia_clima(d)) and 10 <= hora_de(hora_ativ).hour < 16
        aviso = "" if calor else atividade.AVISO_AR if ar else atividade.AVISO_UV if sol else ""
        if calor or ar or sol:  # nada de sol nem rua: só o que dá para fazer dentro de casa, no fresco
            ativs = [a for a in ativs if not a.fora_de_casa and a.id != "sol_cedo"] \
                or [atividade.ATIVIDADES["alongamento_sentada"]]
        resolvida = any(f"{d}:atividade_{k}" in self.e.eventos for k in ("feita", "pulada"))
        b = ["Rotina: atividade do plano da semana, no horário combinado com a família (regras fixas do Python, com "
             "os sinais para parar)."]
        if ar or sol:
            b.append("Dados externos: " + ("a qualidade do ar está ruim para idosos (Open-Meteo Air Quality)" if ar else
                                           "o índice UV está muito alto no horário (Open-Meteo)")
                     + ", então o Python trocou o que era ao ar livre por atividade dentro de casa.")
        cuidadora = cuidadora_de_plantao(self.e, agora)
        lista = juntar([a.nome.lower() for a in ativs])
        minutos = sum(a.minutos for a in ativs)
        mensagens: list[Mensagem] = []
        if self._janela(agora, hora_ativ, 60) and self._uma_vez(f"{d}:atividade", agora):
            texto = atividade.texto_lembrete(ativs, self.idoso.nome, calor, aviso)
            mensagens.append(self.c._msg("laco", self.idoso.id, texto, tipo="lembrete", bastidores=b))
            self.e.pendencias = [p for p in self.e.pendencias if p.tipo != "atividade_hoje"]
            self.c._pendencia("atividade_hoje", self.idoso.id, "Fez a atividade de hoje?")
            if cuidadora:
                mensagens.append(self.c._msg(
                    "laco", cuidadora.id,
                    f"🏃 Agora às {fmt_hora(hora_de(hora_ativ))}: {lista} com {self.idoso.com_artigo}. Fique por perto. "
                    f"{atividade.SINAIS_PARAR}", tipo="lembrete", bastidores=b))
            return mensagens
        if resolvida or f"{d}:atividade" not in self.e.eventos or agora.hour >= 19:
            return []
        adiada = self.e.eventos.get(f"{d}:atividade_adiada")
        nome = self.idoso.nome
        if adiada:
            if self._janela(agora, adiada, 60) and self._uma_vez(f"{d}:atividade_reforco:{adiada}", agora):
                mensagens.append(self.c._msg(
                    "laco", self.idoso.id, f"⏰ {nome}, lembra da atividade que ficou para agora? {lista[:1].upper()}"
                    f"{lista[1:]} ({minutos} min). Bora? 😊 Quando terminar, me conta.", tipo="lembrete",
                    bastidores=b + ["Ela pediu para deixar para mais tarde: o Laço lembrou no horário pedido."]))
                if cuidadora:
                    mensagens.append(self.c._msg("laco", cuidadora.id, f"🏃 {self.idoso.nome} deixou a atividade para "
                                                                       f"agora ({lista}). Pode ajudar?",
                                                 tipo="lembrete", bastidores=b))
            return mensagens
        inicio = datetime.combine(d, hora_de(hora_ativ), tzinfo=agora.tzinfo)
        if agora >= inicio + timedelta(hours=2) and self._uma_vez(f"{d}:atividade_reforco", agora):
            mensagens.append(self.c._msg(
                "laco", self.idoso.id, f"{nome}, conseguiu se mexer um pouquinho hoje? 😊 Se ainda não, dá tempo: "
                f"{lista} ({minutos} min). Se hoje não der, tudo bem também.", tipo="lembrete",
                bastidores=b + ["Ninguém respondeu ao lembrete: o Laço pergunta uma vez só, sem insistir."]))
        return mensagens
    def _agua(self, agora: datetime) -> list[Mensagem]:
        sensacao = self.calor(agora.date())
        if sensacao is None:
            return []
        nome = self.idoso.nome
        diabetes = ficha.tem(self.e.familia.saude.condicoes, "diabet")
        outras = "chá gelado sem açúcar" if diabetes else "água de coco ou suco"
        textos = {"10:00": f"💧 Hora de um copo de água, {nome}! Mesmo sem sede, tá? Hoje está muito quente.",
                  "12:00": f"💧 {nome}, que tal um copo de água fresquinha agora? Com esse calor, o corpo precisa.",
                  "14:00": f"💧 Mais um copo de água, {nome}? Vale também {outras}, gelatina ou fruta.",
                  "16:00": f"💧 Lembrança da tarde, {nome}: um copo de água agora 😊"}
        mensagens: list[Mensagem] = []
        for hhmm, texto in textos.items():
            if self._janela(agora, hhmm, 60) and self._uma_vez(f"{agora.date()}:agua:{hhmm}", agora):
                mensagens.append(self.c._msg("laco", self.idoso.id, texto, tipo="lembrete",
                                             bastidores=["Rotina: dia de calor, água de 2 em 2 horas."]))
                cuidadora = cuidadora_de_plantao(self.e, agora)
                if cuidadora and hhmm in ("10:00", "14:00"):
                    mensagens.append(self.c._msg(
                        "laco", cuidadora.id, f"💧 Lembrete de calor: ofereça um copo de água para "
                                              f"{self.idoso.com_artigo} agora.",
                        tipo="lembrete", bastidores=["Rotina: dia de calor."]))
        if self._janela(agora, "15:00", 90) and self._uma_vez(f"{agora.date()}:checagem_calor", agora):
            perto = quem_confere(self.e, agora)
            bolhas = [f"🌡️ Como {self.idoso.com_artigo} está com o calor?",
                      ficha.no_genero("Fique de olho em tontura, dor de cabeça, confusão, enjoo ou pele quente e seca. "
                                      "Se aparecer: lugar fresco, água e pano úmido; se não melhorar logo, ou se houver "
                                      "confusão ou desmaio, ligue 192. Me conta como ela está?", self.idoso)]
            mensagens += self.c._bolhas(perto.id, bolhas, ["Rotina: checagem do calor da tarde."], tipo="aviso")
        return mensagens
    def _conversa(self, agora: datetime) -> list[Mensagem]:
        idoso = self.idoso
        trat = self._tratamento()
        nome = idoso.nome
        b = ["Rotina: conversa com a pessoa idosa. A resposta dela vai para o diário e, se mostrar tristeza ou "
             "solidão, o Laço avisa a família. As perguntas de lembranças ajudam a puxar conversa."]
        dia = agora.timetuple().tm_yday
        d = agora.date()
        if self._janela(agora, "10:30", 90) and self.calor(d) is None and f"{d}:conversa_manha" not in self.e.eventos:
            self._uma_vez(f"{d}:conversa_manha", agora)
            if self._falou_ha_pouco(idoso.id, agora):
                return []      # ela acabou de conversar com o Laço: não precisa puxar conversa de novo
            aberturas = [f"Oi, {nome}! 😊 Como {trat} está se sentindo hoje?",
                         f"{nome}, passei para saber como {trat} está. Como está a manhã? 😊",
                         f"Oi, {nome}! O que {trat} está fazendo de bom hoje?"]
            return self.c._bolhas(idoso.id, [aberturas[dia % len(aberturas)],
                                             "E aproveita para beber um copo de água 💧"], b, tipo="conversa")
        if self._janela(agora, "15:30", 90) and f"{d}:conversa_tarde" not in self.e.eventos:
            self._uma_vez(f"{d}:conversa_tarde", agora)
            if self._falou_ha_pouco(idoso.id, agora):
                return []
            perguntas = [f"qual música {trat} mais gostava de dançar?",
                         f"que comida {trat} fazia que todo mundo adorava?",
                         f"do que {trat} mais gostava de brincar quando era criança?",
                         f"como era a rua onde {trat} cresceu?",
                         f"qual foi a viagem mais bonita que {trat} já fez?",
                         f"tem alguma novela ou programa que {trat} está gostando?",
                         f"qual é a lembrança mais gostosa que {trat} tem da família?"]
            pergunta = f"E me conta uma coisa: {perguntas[dia % len(perguntas)]}"
            if idoso.gostos and dia % 2 == 0:     # memória: dia sim, dia não, o assunto vem do que ela já contou
                gosto = idoso.gostos[(dia // 2) % len(idoso.gostos)]
                pergunta = f"Fiquei pensando no que {trat} me contou sobre {gosto} 😊 Me conta mais?"
                b = b + [f"Memória: a pergunta veio de um gosto que {idoso.nome} contou ({gosto})."]
            return self.c._bolhas(idoso.id, [f"Como está sendo a tarde, {nome}? 😊 Hora de um lanchinho e de um "
                                             f"copo de água.", pergunta], b, tipo="conversa")
        return []

    def _falou_ha_pouco(self, pessoa_id: str, agora: datetime, minutos: int = 60) -> bool:
        ultima = next((m.quando for m in reversed(self.e.mensagens) if m.de == pessoa_id), None)
        return ultima is not None and agora - ultima < timedelta(minutes=minutos)

    def _compras(self, agora: datetime) -> list[Mensagem]:
        """Um lembrete por dia para cada item que acaba em até 3 dias (remédios e fraldas), juntos numa mensagem.
        Não tem hora certa: espera a responsável ficar livre. O que acaba hoje ou amanhã só espera a conversa acabar."""
        if not (9 <= agora.hour < 21):
            return []
        rid = self.e.responsavel.id
        itens = pendentes(self.e, agora, self.config.dias_aviso_estoque)
        novos = [c for c in itens if f"{agora.date()}:compra:{c.nome}" not in self.e.eventos]
        if not novos:
            return []
        rotulo = f"Lembrete de compra ({juntar([c.nome for c in novos])})"
        if not self._pode(rid, "compras", rotulo, agora, importante=any(c.dias <= 1 for c in novos)):
            return []
        for c in novos:
            self._uma_vez(f"{agora.date()}:compra:{c.nome}", agora)
        return self._saiu(rid, "compras", self.c.avisar_compras(novos), agora)

    def _ficha_nova(self, agora: datetime) -> list[Mensagem]:
        """Conta nova (ficha em branco): a ficha começa na hora, em qualquer horário. É a primeira conversa."""
        perfil = self.e.familia.saude
        if ficha.proxima(perfil, self.e.familia) is None or "ficha_ultima" in self.e.eventos:
            return []
        abertas = [p for p in self.e.pendencias if p.tipo in ("ficha_saude", "triagem_atividade")]
        if perfil.perguntas_respondidas or abertas:
            return []
        rid = self.e.responsavel.id
        if not self._pode(rid, "ficha", "Ficha de saúde (primeira conversa)", agora):
            return []      # se acabou de receber outra coisa (ex.: o plano de calor), a ficha espera a vez
        self.e.eventos["ficha_ultima"] = agora.date().isoformat()
        return self._saiu(rid, "ficha", self.c.pedir_ficha(), agora)

    def _ficha(self, agora: datetime) -> list[Mensagem]:
        """Ficha pela metade e ninguém respondendo: o Laço chama de novo depois de 2 dias, só de dia (das 9h às
        21h), sem insistir e sem despejar junto com outras mensagens."""
        perfil = self.e.familia.saude
        if ficha.proxima(perfil, self.e.familia) is None or not (9 <= agora.hour < 21):
            return []
        abertas = [p for p in self.e.pendencias if p.tipo in ("ficha_saude", "triagem_atividade")]
        if any((agora - p.criada_em) < timedelta(days=2) for p in abertas):
            return []
        ultima = self.e.eventos.get("ficha_ultima")
        if ultima and (agora.date() - date.fromisoformat(ultima[:10])).days < 2:
            return []
        rid = self.e.responsavel.id
        if not self._pode(rid, "ficha", "Ficha de saúde (continuar)", agora):
            return []
        self.e.eventos["ficha_ultima"] = agora.date().isoformat()
        return self._saiu(rid, "ficha", self.c.pedir_ficha(), agora)

    def _carinho(self, agora: datetime) -> list[Mensagem]:
        """Recado de carinho: o aviso menos urgente de todos. Só sai se a pessoa estiver livre dentro da janela; se o
        dia estiver cheio, fica para outro dia (melhor do que chegar no meio de outro assunto)."""
        mensagens: list[Mensagem] = []
        idoso = self.idoso
        rid = self.e.responsavel.id
        if self._janela(agora, "12:30", 120) and f"{agora.date()}:carinho" not in self.e.eventos \
                and self._pode(rid, "carinho", "Recado de carinho", agora) \
                and self._uma_vez(f"{agora.date()}:carinho", agora):
            fato = self.c.fato_do_dia(agora.date())
            bolhas = [f"💛 Que tal um áudio ou uma ligação rápida para {idoso.com_artigo} hoje? Cinco minutinhos já "
                      f"fazem diferença."] + ([fato] if fato else [])
            b = ["Rotina: recado de carinho (apoio emocional)."]
            mensagens += self._saiu(rid, "carinho", self.c._bolhas(rid, bolhas, b, tipo="aviso"), agora)
        semana = agora.date().isocalendar()
        for p in self.e.pessoas_com_papel("rede"):
            livres = p.disponibilidade.dias_livres
            chave = f"{agora.date()}:carinho_rede:{p.id}:{semana[0]}-{semana[1]}"
            if livres and agora.weekday() == min(livres) and self._janela(agora, "18:30", 120) \
                    and chave not in self.e.eventos and self._pode(p.id, "carinho", "Recado de carinho", agora) \
                    and self._uma_vez(chave, agora):
                mensagens += self._saiu(p.id, "carinho", [self.c._msg(
                    "laco", p.id,
                    ficha.no_genero(f"Oi, {p.nome}! 💛 Hoje você costuma estar mais livre: que tal ligar para "
                                    f"{idoso.com_artigo}? Uma conversa curtinha já alegra o dia dela.", idoso),
                    tipo="aviso", bastidores=["Rotina: carinho da rede, 1x por semana."])], agora)
        return mensagens
    def _consultas(self, agora: datetime) -> list[Mensagem]:
        mensagens: list[Mensagem] = []
        hoje = agora.date()
        idoso = self.idoso
        for item in self.e.itens:
            if item.tipo not in TIPOS_SAIDA or item.status in ("cancelado", "concluido") or item.data is None:
                continue
            envolvidos = list(dict.fromkeys([idoso.id, item.criado_por] + ([item.acompanhante] if item.acompanhante else [])))
            if item.data == hoje + timedelta(days=1) and self._janela(agora, "19:00", 180) \
                    and self._uma_vez(f"{hoje}:vespera:{item.id}", agora):
                plano = self.c.plano_saida(item)
                b = ["Rotina: véspera da consulta. O plano da saída (hora de sair, o que levar, parada na farmácia e "
                     "cuidados) foi montado pelo Python com a ficha de saúde e o estoque."]
                for pid in envolvidos:
                    base = texto_lembrete_consulta(self.e, item, hoje, pid)
                    if item.duvidas:
                        base += f"\n📝 Dúvidas para levar: {juntar(item.duvidas)}"
                    if pid == idoso.id:
                        bolhas = [base + (f"\n🚗 Saída às {fmt_hora(plano.hora_sair)}" if plano.hora_sair else ""),
                                  f"Durma bem, {idoso.nome}! 😴"]
                    else:
                        bolhas = [base, saidas.texto_plano(plano, self.e, hoje, com_titulo=False)]
                    mensagens += self.c._bolhas(pid, bolhas, b, tipo="lembrete")
            if item.data == hoje and item.hora and item.acompanhante:
                inicio = datetime.combine(hoje, item.hora, tzinfo=agora.tzinfo)
                plano = self.c.plano_saida(item)
                aviso = inicio - timedelta(hours=2)
                if plano.hora_sair:
                    aviso = min(aviso, datetime.combine(hoje, plano.hora_sair, tzinfo=agora.tzinfo) - timedelta(minutes=45))
                if aviso <= agora < inicio and self._uma_vez(f"{hoje}:antes:{item.id}", agora):
                    b = ["Rotina: hora de se preparar para a saída (45 minutos antes da hora de sair)."]
                    mensagens.append(self.c._msg("laco", item.acompanhante,
                                                 saidas.texto_hora_de_sair(plano, self.e, hoje), tipo="lembrete",
                                                 bastidores=b))
                    quem = self.e.pessoa(item.acompanhante)
                    if quem and plano.hora_sair:
                        mensagens.append(self.c._msg(
                            "laco", idoso.id,
                            f"{idoso.nome}, {quem.com_artigo} vem buscar {self._tratamento()} às "
                            f"{fmt_hora(plano.hora_sair)} para {item.artigo} {item.rotulo} 🚗 Antes de sair, vá ao "
                            f"banheiro e beba um copo de água.", tipo="lembrete", bastidores=b))
        return mensagens
    def _semana(self, agora: datetime) -> list[Mensagem]:
        """Domingo, 18h: a semana para a responsável e a rede (se ela estiver conversando, espera a conversa acabar)."""
        if agora.weekday() != 6 or not self._janela(agora, "18:00", 180) or f"{agora.date()}:semana" in self.e.eventos:
            return []
        rid = self.e.responsavel.id
        if not self._pode(rid, "semana", "A semana que vem", agora, importante=True):
            return []
        self._uma_vez(f"{agora.date()}:semana", agora)
        return self._saiu(rid, "semana", self.c.enviar_semana(), agora)

    def _boa_noite(self, agora: datetime) -> list[Mensagem]:
        if not self._janela(agora, "19:30", 90) or not self._uma_vez(f"{agora.date()}:boa_noite", agora):
            return []
        return [self.c._msg("laco", self.idoso.id, f"Boa noite, {self.idoso.nome}! 🌙 Como foi o seu dia? Já jantou?",
                            tipo="conversa", bastidores=["Rotina: conversa da noite."])]
    def _resumo(self, agora: datetime) -> list[Mensagem]:
        """20:30: o resumo do dia (se a responsável estiver conversando, espera a conversa acabar)."""
        if not self._janela(agora, "20:30", 150) or f"{agora.date()}:resumo" in self.e.eventos:
            return []
        rid = self.e.responsavel.id
        if not self._pode(rid, "resumo", "Resumo do dia", agora, importante=True):
            return []
        self._uma_vez(f"{agora.date()}:resumo", agora)
        return self._saiu(rid, "resumo", self.c.enviar_resumo(), agora)
