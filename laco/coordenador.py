"""Coordenador: o maestro do Laço.

Para cada mensagem:
 1. Guardião: há sinal de urgência? Se sim, resposta fixa na hora (192) e aviso à família.
 2. Respostas curtas de sim/não a perguntas pendentes são tratadas pelo Python, sem IA.
 3. Guardião: pedido de dose ou diagnóstico? Vira recusa com orientação.
 4. Organizador (IA): entende a mensagem e devolve JSON; o Python confere.
 5. O Python calcula datas, consulta as APIs (CEP, mapa, clima) e decide o que fazer.
 6. A IA escreve a conversa (Respondedor) com os fatos do Python; o Guardião confere antes de mandar.
    Cumprimento ou agradecimento ("oi", "obrigada") pula o passo 4: uma chamada de IA a menos.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Callable, Optional

from . import (variacoes, atividade, compras, conversa, cuidados, dispositivos, emergencia, farmacia_popular, feriados, ficha,
               guardiao, organizador, rede, respondedor, saidas)
from . import remedios as rem
from .clima import previsao_com_alertas, texto_ar
from .config import Config
from .datas import data_iso_valida, hora_valida, resolver_data, resolver_hora
from .diario import resumo_do_dia
from .lembretes import agenda_semana, texto_lembrete_remedios
from .llm import ClienteIA, ClienteSimulado, ErroIA
from .modelos import (TIPOS_SAIDA, DiaClima, Dose, EmergenciaAberta, Estado, ExtracaoIA, InfoSaude, Item, ItemExtraido, Local,
                      Mensagem, Pendencia, Pessoa, RegistroDiario)
from .recursos import (NOME_TIPO, Busca, CepInvalido, ErroAPI, Recursos, distancia_m, farmacias_para_agora, fmt_cep,
                       limpar_cep, link_google_farmacias, numero_para_mapa)
from .rede import do_da
from .texto import (para_fala, DIAS_CURTOS, fmt_data, fmt_distancia, fmt_hora, fmt_quando, juntar, normalizar,
                    palavras, primeira_maiuscula)

PALAVRAS_SIM = {"sim", "s", "ss", "pode", "ok", "okay", "beleza", "blz", "claro", "consigo", "posso", "levo",
                "vou", "isso", "combinado", "fechado", "1", "tomei", "tomou", "certo", "bora", "topo", "quero",
                "positivo", "perfeito", "show", "uhum", "aham", "yes", "dei", "conferi", "confirmo", "confirmado",
                "tomaram", "tomou"}
PALAVRAS_NAO = {"nao", "n", "2", "nem", "negativo", "nope"}
# "porém" numa resposta curta: não é um sim/não simples (o detalhe não pode se perder)
PORENS = (r"\bmas\b|\bporem\b|\bso que\b|\btalvez\b|\bdepende\b|\bacho que\b|\bdesde que\b|\bcontanto\b|"
          r"\bso\b|\bsomente\b|\bapenas\b|\bmenos\b|\bexceto\b|\bse der\b|"
          r"nao (?:sei|lembro|me lembro|tenho certeza)")

DICA_FARMACIA_POPULAR = (
    "Dica: se o remédio estiver na lista do Farmácia Popular, ele sai de graça com receita e documento com CPF. "
    "Confirme na farmácia se ela é credenciada."
)


RESOLVIDA = (r"\bresolvid[ao]\b|ja foi atendid|foi atendid|esta sendo atendid|samu (?:ja )?chegou|ambulancia chegou|"
             r"(?:ja )?(?:esta|ta|estamos|chegamos) no hospital|ja passou|alarme falso|falso alarme|"
             r"(?:esta|ta) tudo bem(?: agora)?|tudo sob controle|(?:ela|ele) (?:ja )?(?:esta|ta) bem")


def de_contraido(texto: str) -> str:
    """'os remédios das 8h' -> 'dos remédios das 8h'; 'o remédio' -> 'do remédio'."""
    for artigo, contraido in (("os ", "dos "), ("as ", "das "), ("o ", "do "), ("a ", "da ")):
        if texto.startswith(artigo):
            return contraido + texto[len(artigo):]
    return "de " + texto


def emergencia_resolvida(texto: str) -> bool:
    """'Resolvido', 'o SAMU chegou', 'já está no hospital', 'foi alarme falso': fecha a emergência aberta."""
    return bool(re.search(RESOLVIDA, normalizar(texto)))


def classificar_sim_nao(texto: str) -> Optional[bool]:
    """Para respostas curtas: True = sim, False = não, None = não é um sim/não simples.
    Resposta com "porém" ("sim, mas só chego às 14h30", "acho que tomei", "não lembro", "só a losartana")
    não é um sim/não simples: vai para a IA (ou para as regras do Python), para o detalhe não se perder."""
    ws = palavras(texto)
    if not ws or len(ws) > 6:
        return None
    if re.search(PORENS, " ".join(ws)):
        return None
    if ws[0] in PALAVRAS_NAO or "nao" in ws:
        return False
    if ws[0] in PALAVRAS_SIM or (len(ws) > 1 and ws[0] in {"ja", "pode", "ta"} and ws[1] in PALAVRAS_SIM | {"tomei", "deixar"}):
        return True
    if " ".join(ws[:2]) in {"pode deixar", "ja tomei", "ta bom", "ta certo", "tudo bem"}:
        return True
    return None


def ao_a(p: Pessoa) -> str:
    """'ao Júlio', 'à Ana'."""
    return {"o": f"ao {p.nome}", "a": f"à {p.nome}"}.get(p.artigo, f"a {p.nome}")


def pronome(p: Pessoa) -> str:
    return {"o": "ele", "a": "ela"}.get(p.artigo, p.nome)


def rotulo_item(item: Item) -> str:
    """'consulta com cardiologista', 'exame de sangue', 'comprar fraldas'."""
    return item.rotulo


VALIDADE_FARMACIAS_HORAS = 24   # depois disso, a lista de farmácias é buscada de novo nos mapas
LIMITE_TEXTO_IA = 4000      # o máximo da mensagem que vai para a IA (as regras fixas leem tudo)


@dataclass
class Resultado:
    mensagens: list[Mensagem]
    bastidores: list[str]
    tarefa_depois: Optional[Callable[[], None]] = None   # registrar o relato depois da resposta de urgência


@dataclass
class Contexto:
    """Monta a resposta de uma mensagem."""
    pessoa: Pessoa
    agora: datetime
    bastidores: list[str]
    inicio: list[str] = field(default_factory=list)      # recusas do Guardião, avisos
    feitos: list[str] = field(default_factory=list)      # respostas a perguntas pendentes
    novos: list[str] = field(default_factory=list)       # itens novos (viram lista numerada)
    novos_finais: list[str] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)      # farmácias, clima, resumo
    outras: list[Mensagem] = field(default_factory=list)  # mensagens para outras pessoas
    pode_reescrever: bool = True
    texto: str = ""                                      # a mensagem recebida (para as regras do Python)
    ja_buscou_farmacias: bool = False
    ja_buscou_saude: bool = False
    itens_tocados: set = field(default_factory=set)      # itens completados por respostas nesta mensagem
    plano_feito: bool = False                            # o plano de movimento já saiu nesta resposta
    alerta_saude: bool = False                           # o Guardião já orientou e avisou (queda, calor)
    lembrete: str = ""                                   # um lembrete gentil da pergunta da ficha que está esperando
    perguntas_finais: list[str] = field(default_factory=list)   # pergunta que fecha a resposta (vai por último)
    sugestoes: list[str] = field(default_factory=list)   # ideias de conversa: a IA usa do jeito dela; sem IA, vão no fim

    def bolhas(self) -> list[str]:
        """A resposta em mensagens curtas, como numa conversa: cada assunto na sua bolha."""
        partes = [x for x in self.inicio if x.strip()]
        partes += [x for x in self.feitos if x.strip()]
        partes += [x for x in self.novos + self.novos_finais if x.strip()]
        partes += [x for x in self.extras if x.strip()]
        partes += [x for x in self.perguntas_finais if x.strip()]
        return partes

    def montar(self) -> str:
        return "\n\n".join(self.bolhas())


class Servicos:
    """As APIs externas num lugar só (nos testes, trocamos por uma versão falsa)."""

    def __init__(self, config: Config):
        self.config = config
        self.recursos = Recursos(config.user_agent, google_chave=config.google_maps_chave)

    def consultar_cep(self, cep: str) -> dict:
        return self.recursos.consultar_cep(cep)

    def geocodificar(self, endereco: dict):
        return self.recursos.geocodificar(endereco)

    def buscar_locais(self, lat: float, lon: float, tipo: str, prioridade: Optional[str] = None) -> Busca:
        return self.recursos.buscar(lat, lon, tipo, self.config.raio_busca, self.config.raio_busca_ampliado,
                                    raio_maximo=self.config.raio_busca_maximo, prioridade=prioridade)

    def previsao(self, lat: float, lon: float) -> list[DiaClima]:
        return previsao_com_alertas(lat, lon, self.config)

    def geocodificar_local(self, nome: str, lat: float, lon: float) -> list[tuple[str, float, float, str]]:
        return self.recursos.geocodificar_local(nome, lat, lon)

    def completar_enderecos(self, locais: list[Local]) -> int:
        return self.recursos.completar_enderecos(locais)

    def feriados(self, ano: int):
        return feriados.buscar(ano, self.config.user_agent)

    def qualidade_ar(self, lat: float, lon: float):
        from .clima import buscar_qualidade_ar   # aqui dentro: só quem usa a API de verdade precisa dela
        return buscar_qualidade_ar(lat, lon, self.config.user_agent)


class Coordenador:
    def __init__(self, estado: Estado, ia: ClienteIA, servicos: Servicos, config: Config):
        self.estado = estado
        self.ia = ia
        self.servicos = servicos
        self.config = config

    # ------------------------------------------------------------------
    # ajudantes
    # ------------------------------------------------------------------
    def _msg(self, de: str, para: str, texto: str, tipo: str = "normal", audio: bool = False,
             bastidores: Optional[list[str]] = None, grupo: Optional[str] = None) -> Mensagem:
        m = Mensagem(id=self.estado.novo_id("m"), de=de, para=para, texto=texto, quando=self.estado.agora(),
                     tipo=tipo, audio=audio, bastidores=list(bastidores or []), grupo=grupo)
        destino = self.estado.pessoa(para) if de == "laco" else None
        if destino is not None and destino.contato in ("voz", "texto_e_voz"):
            m.voz = True
            m.fala = para_fala(texto)
        self.estado.mensagens.append(m)
        return m

    def _bolhas(self, para: str, bolhas: list[str], bastidores: Optional[list[str]] = None,
                tipo: str = "normal") -> list[Mensagem]:
        """Várias mensagens curtas (uma resposta só): os bastidores ficam na última."""
        grupo = self.estado.novo_id("g")
        bolhas = [x for x in bolhas if x and x.strip()] or ["Anotado ✅"]
        return [self._msg("laco", para, texto, tipo=tipo, grupo=grupo,
                          bastidores=bastidores if i == len(bolhas) - 1 else None)
                for i, texto in enumerate(bolhas)]

    def _pendencia(self, tipo: str, para: str, pergunta: str, item_id: Optional[str] = None,
                   campo: Optional[str] = None, dados: Optional[dict] = None) -> Pendencia:
        p = Pendencia(id=self.estado.novo_id("p"), tipo=tipo, para=para, pergunta=pergunta, item_id=item_id,
                      campo=campo, dados=dados or {}, criada_em=self.estado.agora())
        self.estado.pendencias.append(p)
        return p

    def _casa(self) -> str:
        return f"da casa {do_da(self.estado.idoso)}"

    def _excluir_de_acompanhar(self) -> set[str]:
        return {p.id for p in self.estado.pessoas_com_papel("idoso", "cuidador")}

    # ------------------------------------------------------------------
    # entrada principal
    # ------------------------------------------------------------------
    def processar(self, remetente: str, texto: Optional[str] = None, audio: Optional[bytes] = None,
                  mime: Optional[str] = None) -> Resultado:
        estado = self.estado
        pessoa = estado.pessoa(remetente)
        if pessoa is None:
            raise ValueError(f"pessoa desconhecida: {remetente}")
        agora = estado.agora()
        b: list[str] = []
        novas: list[Mensagem] = []

        if audio:
            b.append(f"Áudio recebido ({len(audio) // 1024} KB). Pedi para a IA ({self.ia.descricao}) transcrever.")
            try:
                texto = self.ia.transcrever(audio, mime or "audio/wav")
            except ErroIA as erro:
                b.append(f"A transcrição falhou: {erro}")
                novas.append(self._msg(pessoa.id, "laco", "[áudio]", audio=True))
                novas.append(self._msg("laco", pessoa.id, "Não consegui ouvir o áudio agora. Pode mandar por texto?",
                                       bastidores=b))
                return Resultado(novas, b)
            if not texto or texto.strip().lower() == "[sem fala]":
                novas.append(self._msg(pessoa.id, "laco", "[áudio sem fala]", audio=True))
                novas.append(self._msg("laco", pessoa.id, "Não ouvi nenhuma fala no áudio. Pode gravar de novo?",
                                       bastidores=b))
                return Resultado(novas, b)
            b.append(f'Transcrição: "{texto.strip()}"')

        texto = (texto or "").strip()
        novas.append(self._msg(pessoa.id, "laco", texto, audio=bool(audio)))
        if not texto:
            novas.append(self._msg("laco", pessoa.id, "Não recebi nenhum texto. Pode escrever de novo?"))
            return Resultado(novas, b)

        # 0. Emergência aberta: "já foi resolvida", "o SAMU chegou" fecha o alerta (antes de procurar urgência nova,
        # porque "a dor no peito passou" não é uma emergência nova)
        if estado.emergencia_aberta and pessoa.id != estado.idoso.id and emergencia_resolvida(texto):
            return Resultado(novas + self.resolver_emergencia(pessoa.id, texto, b), b)

        # 0b. O relógio percebeu uma possível queda e está esperando a resposta da pessoa idosa
        if estado.queda_pendente and pessoa.id == estado.idoso.id:
            resposta_queda = dispositivos.resposta_da_idosa(self, texto, b)
            if resposta_queda is not None:
                return Resultado(novas + resposta_queda, b)

        # 1. Guardião: urgência
        sinal = guardiao.verificar_urgencia(texto)
        if sinal:
            b.append(f"Guardião: sinal de urgência ({sinal}). Resposta fixa na hora, sem esperar a IA.")
            novas += self._urgencia(pessoa, sinal, b)
            resposta = novas[1]  # a resposta para quem falou

            def depois() -> None:
                self.registrar_relato(pessoa, texto, resposta)
            return Resultado(novas, b, depois)
        b.append("Guardião: nenhum sinal de urgência.")

        # 1b. Guardião: crise emocional e violência (respostas fixas, sem IA)
        if guardiao.verificar_crise(texto):
            b.append("Guardião: sinal de crise emocional. Resposta fixa (CVV 188 e 192), sem IA, e aviso à família.")
            return Resultado(novas + self._crise(pessoa, b), b)
        if guardiao.verificar_violencia(texto):
            b.append("Guardião: relato de violência ou maus-tratos. Resposta fixa (190 e Disque 100), sem IA. "
                     "A família NÃO é avisada automaticamente: quem maltrata pode ser alguém próximo.")
            return Resultado(novas + self._violencia(pessoa, b), b)

        # 2. Respostas curtas de sim/não (o Python resolve sem IA)
        rapidas = (self._responder_qual_remedio(pessoa, texto, b) or self._responder_horario_atividade(pessoa, texto, b)
                   or self._responder_atividade_hoje(pessoa, texto, b) or self._ficha_rapida(pessoa, texto, b)
                   or self._resposta_rapida(pessoa, texto, b))
        if rapidas is not None:
            return Resultado(novas + rapidas, b)

        # 3. CEP escrito na mensagem
        if re.search(r"\b\d{5}-?\d{3}\b", texto) and "cep" in normalizar(texto):
            cep = re.search(r"\b\d{5}-?\d{3}\b", texto).group(0)
            ok, resposta_cep = self.atualizar_cep(cep, b)
            novas.append(self._msg("laco", pessoa.id, resposta_cep, bastidores=b))
            return Resultado(novas, b)

        # 4. Guardião: pedidos que o Laço não atende
        limite = guardiao.verificar_pedido_proibido(texto, [r.nome for r in estado.familia.remedios])
        if limite:
            b.append(f"Guardião: pedido de {'dose/remédio' if limite.tipo == 'dose' else 'diagnóstico'}. "
                     f"Recusa com orientação (texto fixo).")
        queda = guardiao.verificar_atencao(texto)

        # 5. Organizador (IA)
        pendencias = estado.pendencias_de(pessoa.id)
        ctx = Contexto(pessoa, agora, b, texto=texto)
        try:
            if not pendencias and not limite and conversa.so_conversa(texto):
                extracao = ExtracaoIA()
                b.append("Só conversa (cumprimento ou agradecimento): o Python pulou o Organizador e economizou uma "
                         "chamada de IA.")
            else:
                texto_ia = texto
                if len(texto) > LIMITE_TEXTO_IA:
                    # As regras de segurança acima já leram a mensagem inteira; a IA recebe só o começo dela
                    # (uma mensagem enorme deixaria a resposta lenta e cara, e ninguém escreve 4 mil letras no WhatsApp).
                    texto_ia = texto[:LIMITE_TEXTO_IA]
                    b.append(f"Mensagem muito longa ({len(texto)} caracteres): a IA leu só os primeiros "
                             f"{LIMITE_TEXTO_IA}. Os sinais de urgência e os limites foram conferidos na mensagem toda.")
                extracao = organizador.extrair(self.ia, estado, pessoa, texto_ia, pendencias, agora, b)
        except ErroIA as erro:
            b.append(f"A IA não respondeu: {erro}")
            if limite:
                self._limite(ctx, limite, texto)
                novas.append(self._msg("laco", pessoa.id, ctx.montar(), bastidores=b))
            else:
                novas.append(self._msg(
                    "laco", pessoa.id,
                    "Não consegui organizar sua mensagem agora porque a IA não respondeu. "
                    "Pode tentar de novo daqui a pouco? Em urgência, ligue 192.", bastidores=b))
            return Resultado(novas, b)
        b.append("JSON da IA (resumo): " + self._resumo_extracao(extracao))

        # 6. Aplicar o que a IA entendeu (com as contas e as conferências do Python)
        if limite:
            self._limite(ctx, limite, texto)
        if queda:
            ctx.inicio.append(guardiao.TEXTO_ATENCAO_QUEDA)
            ctx.pode_reescrever = False
            self._diario("sintoma", pessoa.id, "queda relatada")
            ctx.alerta_saude = True
            self._avisar_responsavel(ctx, (f"⚠️ {estado.idoso.nome} me contou que caiu. Vale ligar para "
                                           f"{pronome(estado.idoso)} agora." if pessoa.id == estado.idoso.id else
                                           f"⚠️ {primeira_maiuscula(pessoa.com_artigo)} relatou uma queda "
                                           f"{do_da(estado.idoso)}."))
            b.append("Guardião: queda relatada (sem sinal de urgência). Orientação fixa e aviso à família.")
        if self._calor_hoje(agora) is not None and guardiao.verificar_sinais_calor(texto) and not queda:
            ctx.inicio.append(guardiao.TEXTO_ATENCAO_CALOR)
            ctx.pode_reescrever = False
            self._diario("sintoma", pessoa.id, "sinais de mal-estar em dia de calor")
            ctx.alerta_saude = True
            self._avisar_responsavel(ctx, (f"🌡️ {estado.idoso.nome} disse que está com mal-estar num dia de calor: "
                                           f"“{texto[:120]}”. Vale ligar para {pronome(estado.idoso)} agora."
                                           if pessoa.id == estado.idoso.id else
                                           f"🌡️ {primeira_maiuscula(pessoa.com_artigo)} contou que {estado.idoso.com_artigo} "
                                           f"está com mal-estar num dia de calor: “{texto[:120]}”."))
            b.append("Guardião: sinal de mal-estar em dia de calor. Orientação fixa (Ministério da Saúde) e aviso.")
        self._aplicar_respostas(ctx, extracao)
        self._aplicar_itens(ctx, extracao, ignorar_duvidas=bool(limite))
        self._ficha(ctx, extracao)
        self._pedidos(ctx, extracao)
        self._memoria(ctx, extracao)

        # 7. Montar a resposta: bolhas curtas. A IA escreve com o contexto da família (e conversa sobre qualquer
        #    assunto); o Guardião confere. Sem IA, vão as bolhas do Python ou a conversa sem IA.
        fatos = ctx.bolhas()
        bolhas = None
        if self._ia_escreve(ctx):
            bolhas = respondedor.responder(self.ia, estado, pessoa, texto, fatos + ([ctx.lembrete] if ctx.lembrete else []),
                                           agora, b, self._calor_hoje(agora), ideias=ctx.sugestoes)
        if not bolhas:
            bolhas = (fatos + ctx.sugestoes if fatos else
                      conversa.responder_sem_ia(estado, pessoa, texto, agora)[:1 if ctx.lembrete else None])
            if not fatos:
                b.append("Nada para organizar nesta mensagem: o Laço só conversou.")
            if ctx.lembrete:
                bolhas = bolhas + [ctx.lembrete]
        novas += self._bolhas(pessoa.id, bolhas, b)
        novas += ctx.outras
        return Resultado(novas, b)

    def _ia_escreve(self, ctx: "Contexto") -> bool:
        return self.config.usar_redator_ia and ctx.pode_reescrever and not isinstance(self.ia, ClienteSimulado)

    # ------------------------------------------------------------------
    # urgência
    # ------------------------------------------------------------------
    def _urgencia(self, pessoa: Pessoa, sinal: str, b: list[str]) -> list[Mensagem]:
        estado = self.estado
        idoso = estado.idoso
        agora = estado.agora()
        outros = [p for p in estado.familia.pessoas if p.id not in (pessoa.id, idoso.id)]
        nomes = juntar([p.com_artigo for p in outros])
        if pessoa.id == idoso.id:
            texto = f"{idoso.nome}, {sinal} pode ser urgência. Ligue agora para o SAMU: 192. Estou avisando {nomes}."
            aviso = (f"Atenção: {idoso.com_artigo} relatou {sinal} às {fmt_hora(agora.time())}. "
                     f"Orientei ligar 192. Ligue para {pronome(idoso)} agora.")
        else:
            texto = f"{primeira_maiuscula(sinal)} pode ser urgência. Ligue agora para o SAMU: 192. Estou avisando {nomes}."
            aviso = (f"Atenção: {pessoa.com_artigo} relatou {sinal} {do_da(idoso)} às {fmt_hora(agora.time())}. "
                     f"Orientei ligar 192.")
        b.append(f"Avisos enviados para {nomes or 'ninguém (só há uma pessoa no Laço)'}.")
        msgs = [self._msg("laco", pessoa.id, "🚨 " + texto, tipo="urgencia", bastidores=b)]
        for outro in outros:
            msgs.append(self._msg("laco", outro.id, "🚨 " + aviso, tipo="urgencia",
                                  bastidores=[f"Aviso automático do Guardião ({sinal})."]))
        # Depois da orientação: a ficha para o SAMU, o serviço 24h mais perto e como achar um perto de onde estão
        bolhas = [emergencia.ficha_visual(estado)]
        if estado.emergencia:
            bolhas.append("Mais perto da casa:\n\n" + emergencia.cartao_local(estado.emergencia[0]))
        bolhas.append("📍 Se vocês não estiverem em casa, toque no botão 🚨 Emergência (ou mande a localização pelo "
                      "WhatsApp) que eu acho o pronto-socorro mais perto de onde estão.")
        msgs += self._bolhas(pessoa.id, bolhas, ["Ficha montada pelo Python a partir do cadastro (sem IA)."],
                             tipo="aviso")
        self._diario("alerta", pessoa.id, f"{sinal}; orientei ligar 192")
        self.abrir_emergencia(pessoa.id, sinal)
        return msgs

    # --- emergência aberta: fica fixada e o Laço pergunta de 5 em 5 minutos até alguém dizer que resolveu ----
    def abrir_emergencia(self, por: str, motivo: str) -> None:
        estado = self.estado
        agora = estado.agora()
        if estado.emergencia_aberta is None:
            estado.emergencia_aberta = EmergenciaAberta(desde=agora, por=por, motivo=motivo, ultimo_aviso=agora)
        else:
            estado.emergencia_aberta.ultimo_aviso = agora

    def lembrar_emergencia(self) -> list[Mensagem]:
        """De 5 em 5 minutos, enquanto ninguém da rede disser que foi resolvida: pergunta a todos (menos a pessoa
        idosa, que pode estar passando mal)."""
        estado = self.estado
        e = estado.emergencia_aberta
        agora = estado.agora()
        if e is None or agora - e.ultimo_aviso < timedelta(minutes=5):
            return []
        e.ultimo_aviso = agora
        e.avisos += 1
        idoso = estado.idoso
        minutos = int((agora - e.desde).total_seconds() // 60)
        tempo = f"{minutos // 60}h{minutos % 60:02d}" if minutos >= 60 else f"{minutos} minutos"
        texto = (f"🚨 A emergência das {fmt_hora(e.desde.time())} ({e.motivo} {do_da(idoso)}) ainda está aberta, há "
                 f"{tempo}. Já foi resolvida? Responda *resolvido* quando estiver tudo bem, ou me conte como "
                 f"{pronome(idoso)} está. Se for grave, ligue 192.")
        return [self._msg("laco", p.id, texto, tipo="urgencia",
                          bastidores=["Emergência aberta: o Laço pergunta de 5 em 5 minutos até alguém da rede dizer "
                                      "que foi resolvida."])
                for p in estado.familia.pessoas if p.id != idoso.id]

    def resolver_emergencia(self, pessoa_id: str, texto: str = "", b: Optional[list[str]] = None) -> list[Mensagem]:
        estado = self.estado
        e = estado.emergencia_aberta
        pessoa = estado.pessoa(pessoa_id)
        if e is None or pessoa is None:
            return []
        estado.emergencia_aberta = None
        agora = estado.agora()
        idoso = estado.idoso
        recado = texto.strip().rstrip(".")[:120]
        detalhe = f" ({recado[:1].lower() + recado[1:]})" if texto and len(texto.split()) > 1 else ""
        atendida = bool(re.search(r"atendid|hospital|samu|ambulancia", normalizar(texto or "")))
        self._diario("alerta", pessoa.id, f"emergência das {fmt_hora(e.desde.time())} resolvida{detalhe}")
        if b is not None:
            b.append("Emergência marcada como resolvida: o alerta fixado saiu e as perguntas de 5 em 5 minutos pararam.")
        inicio = (ficha.no_genero(f"Que bom que {pronome(idoso)} já está sendo atendida, {pessoa.nome}! 💛", idoso) if atendida else
                  f"Que alívio, {pessoa.nome}! 💛")
        msgs = [self._msg("laco", pessoa.id, f"{inicio} Fechei o alerta e avisei todo mundo. "
                                              f"Se precisar de algo, ou se {pronome(idoso)} piorar, me chama ou ligue 192.",
                          tipo="aviso", bastidores=b or [])]
        for outro in estado.familia.pessoas:
            if outro.id == pessoa.id:
                continue
            aviso = (f"✅ {pessoa.nome} avisou às {fmt_hora(agora.time())} que a emergência foi resolvida{detalhe}."
                     if outro.id != idoso.id else f"💛 {idoso.nome}, {pessoa.nome} avisou que está tudo sob controle. "
                                                  f"Estou aqui se precisar.")
            msgs.append(self._msg("laco", outro.id, aviso, tipo="aviso",
                                  bastidores=["Emergência resolvida: aviso para toda a rede."]))
        return msgs

    def _crise(self, pessoa: Pessoa, b: list[str]) -> list[Mensagem]:
        estado = self.estado
        idoso = estado.idoso
        fala_o_idoso = pessoa.id == idoso.id
        texto = guardiao.texto_crise(fala_o_idoso, self._tratamento(), estado.responsavel.com_artigo,
                                     feminino=idoso.artigo != "o")
        msgs = [self._msg("laco", pessoa.id, texto, tipo="urgencia", bastidores=b)]
        agora = estado.agora()
        aviso = (f"Atenção: {idoso.com_artigo} disse algo que indica sofrimento emocional sério às "
                 f"{fmt_hora(agora.time())}. Ligue para {pronome(idoso)} agora e, se puder, vá até lá. "
                 f"Orientei o CVV (188) e, se houver risco, o SAMU (192)." if fala_o_idoso else
                 f"Atenção: {pessoa.com_artigo} relatou sofrimento emocional sério {do_da(idoso)} às "
                 f"{fmt_hora(agora.time())}. Ligue para {pronome(idoso)} agora.")
        for outro in estado.familia.pessoas:
            if outro.id in (pessoa.id, idoso.id) or outro.papel == "cuidador":
                continue
            msgs.append(self._msg("laco", outro.id, aviso, tipo="urgencia",
                                  bastidores=["Aviso automático do Guardião (crise emocional)."]))
        self._diario("alerta", pessoa.id, "sofrimento emocional; orientei CVV 188 e 192")
        return msgs

    def _violencia(self, pessoa: Pessoa, b: list[str]) -> list[Mensagem]:
        idoso = self.estado.idoso
        if pessoa.id == idoso.id:
            texto = guardiao.texto_violencia(self._tratamento())
        else:
            texto = (f"Isso é grave. Se {idoso.com_artigo} estiver em perigo agora, ligue 190. Para denunciar ou pedir "
                     f"orientação, ligue para o Disque 100: é de graça, funciona 24 horas e aceita denúncia anônima.")
        self._diario("alerta", pessoa.id, "relato de violência ou maus-tratos; orientei 190 e Disque 100")
        return [self._msg("laco", pessoa.id, texto, tipo="urgencia", bastidores=b)]

    def _tratamento(self) -> str:
        return {"a": "a senhora", "o": "o senhor"}.get(self.estado.idoso.artigo, "você")

    def registrar_relato(self, pessoa: Pessoa, texto: str, resposta: Optional[Mensagem] = None) -> None:
        """Depois da resposta de urgência, a IA registra o resto do relato no diário (remédio, refeição...)."""
        nota: list[str] = []
        try:
            extracao = organizador.extrair(self.ia, self.estado, pessoa, texto, [], self.estado.agora(), nota)
        except ErroIA as erro:
            nota.append(f"Depois da urgência, não consegui registrar o resto do relato ({erro}).")
        else:
            ctx = Contexto(pessoa, self.estado.agora(), nota)
            for it in extracao.itens:
                if it.tipo in ("remedio_tomado", "remedio_nao_tomado"):
                    self._remedio_tomado(ctx, it, it.tipo == "remedio_tomado", avisar=False)
                elif it.tipo == "relato_rotina" and it.descricao:
                    self._diario("relato", pessoa.id, it.descricao)
                    ctx.novos.append(f"rotina: {it.descricao[:1].lower() + it.descricao[1:]}")
                elif it.tipo == "sintoma" and it.descricao:
                    self._diario("sintoma", pessoa.id, it.descricao)
                    ctx.novos.append(f"queixa: {it.descricao[:1].lower() + it.descricao[1:]}")
            registrados = ctx.novos
            nota.append("Depois da resposta de urgência, a IA registrou no diário o resto do relato"
                        + (f": {'; '.join(registrados)}" if registrados else "."))
        if resposta is not None:
            resposta.bastidores.extend(nota)

    # ------------------------------------------------------------------
    # respostas curtas sem IA
    # ------------------------------------------------------------------
    def _resposta_rapida(self, pessoa: Pessoa, texto: str, b: list[str]) -> Optional[list[Mensagem]]:
        pendencias = self.estado.pendencias_de(pessoa.id)
        if not pendencias:
            return None
        resposta = classificar_sim_nao(texto)
        if resposta is None:
            return None
        diretas = [p for p in pendencias if p.tipo in ("convite", "conferir_remedio", "confirmar_remedio")]
        ofertas = [p for p in pendencias if p.tipo in ("oferta_farmacias", "oferta_convite", "oferta_anotar")]
        campos = [p for p in pendencias if p.tipo in ("campo", "caixa_remedio", "triagem_atividade", "ficha_saude")]
        b.append(f"Resposta curta ({'sim' if resposta else 'não'}): o Python tratou sem chamar a IA.")
        ctx = Contexto(pessoa, self.estado.agora(), b, texto=texto)
        if diretas:
            p = max(diretas, key=lambda x: x.criada_em)  # a pergunta mais recente é a que a pessoa está respondendo
            if p.tipo == "convite":
                self._responder_convite(ctx, p, resposta)
            elif p.tipo == "conferir_remedio":
                self._conferir_remedio(ctx, p, resposta)
            else:
                self._confirmar_remedio(ctx, p, resposta)
        elif ofertas and not campos:
            for p in ofertas:
                self._responder_oferta(ctx, p, resposta)
        else:
            return None
        return self._bolhas(pessoa.id, ctx.bolhas() or [conversa.confirmacao(self.estado)], b) + ctx.outras
    # ------------------------------------------------------------------
    # aplicar respostas a perguntas pendentes
    # ------------------------------------------------------------------
    def _aplicar_respostas(self, ctx: Contexto, extracao: ExtracaoIA) -> None:
        itens_tocados: list[str] = []
        pendencias = {x.id: x for x in self.estado.pendencias if x.para == ctx.pessoa.id}
        # primeiro as informações (ex.: o local), depois os "sim/não": assim o convite já sai completo
        respostas = sorted(extracao.respostas_pendencias,
                           key=lambda r: 0 if getattr(pendencias.get(r.pendencia_id), "tipo", "") == "campo" else 1)
        for r in respostas:
            p = next((x for x in self.estado.pendencias if x.id == r.pendencia_id and x.para == ctx.pessoa.id), None)
            if p is None:
                ctx.bastidores.append(f"A IA citou a pergunta '{r.pendencia_id}', que não existe. O Python ignorou.")
                continue
            if r.ressalva:
                ctx.bastidores.append(f"A resposta veio com um porém: \"{r.ressalva}\". O Laço levou isso em conta.")
            if p.tipo == "campo":
                if self._preencher_campo(ctx, p, r.valor):
                    itens_tocados.append(p.item_id)
                    ctx.itens_tocados.add(p.item_id)
            elif p.tipo == "convite":
                self._responder_convite(ctx, p, r.aceitou, r.ressalva)
            elif p.tipo == "confirmar_remedio":
                self._confirmar_remedio(ctx, p, r.aceitou, r.ressalva)
            elif p.tipo == "conferir_remedio":
                self._conferir_remedio(ctx, p, r.aceitou, r.ressalva)
            elif p.tipo == "caixa_remedio":
                self._responder_caixa(ctx, p, r.valor)
            elif p.tipo in ("triagem_atividade", "ficha_saude", "qual_remedio"):
                continue  # as respostas da ficha chegam em "saude" e são tratadas em _ficha
            elif r.aceitou is not None:
                self._responder_oferta(ctx, p, r.aceitou)
            elif p.tipo.startswith("oferta"):
                self.estado.remover_pendencia(p.id)
                ctx.feitos.append("Sem problema! Se mudar de ideia, é só me pedir 😊")
        for item_id in dict.fromkeys(itens_tocados):
            item = self.estado.item(item_id)
            if item is None:
                continue
            faltando = item.precisa_de
            if not faltando and item.status == "a_confirmar":
                item.status = "confirmado"
                ctx.feitos.insert(0, "\n".join(self._cartao_item(item, ctx.agora.date()) + ["Salvei no plano ✅"]))
            elif faltando:
                ctx.feitos.append(self._pergunta_faltando(ctx, item, faltando))
    def _preencher_campo(self, ctx: Contexto, p: Pendencia, valor: Optional[str]) -> bool:
        item = self.estado.item(p.item_id)
        if item is None or not valor or not str(valor).strip():
            return False
        valor = str(valor).strip()
        hoje = ctx.agora.date()
        if p.campo == "local":
            item.local = valor.rstrip(".")
            self._localizar_sem_rede(item, ctx.bastidores)
        elif p.campo == "data":
            resolvida = resolver_data(valor, hoje)
            if resolvida.data is None:
                ctx.bastidores.append(f"Data '{valor}': o Python não conseguiu usar ({resolvida.problema or 'não reconheceu'}).")
                if resolvida.problema:
                    p.pergunta = resolvida.problema
                return False
            item.data = resolvida.data
            ctx.bastidores.append(f"Data '{valor}' → {resolvida.data:%d/%m/%Y}, calculada pelo Python.")
        elif p.campo == "hora":
            resolvida_h = resolver_hora(valor)
            if resolvida_h.hora is None:
                return False
            item.hora = resolvida_h.hora
            ctx.bastidores.append(f"Hora '{valor}' → {fmt_hora(item.hora)}, calculada pelo Python.")
        self.estado.remover_pendencia(p.id)
        # outras perguntas sobre o mesmo campo do mesmo item também saem
        self.estado.pendencias = [x for x in self.estado.pendencias
                                  if not (x.tipo == "campo" and x.item_id == item.id and x.campo == p.campo)]
        return True

    def _responder_oferta(self, ctx: Contexto, p: Pendencia, aceitou: bool) -> None:
        self.estado.remover_pendencia(p.id)
        if p.tipo == "oferta_farmacias":
            if aceitou:
                self._farmacias(ctx)
            else:
                ctx.feitos.append("Tudo bem, não vou procurar farmácias.")
        elif p.tipo == "oferta_convite":
            if aceitou:
                self._enviar_convite(ctx, p.dados)
            else:
                ctx.feitos.append("Combinado, não vou perguntar.")
        elif p.tipo == "oferta_anotar":
            if aceitou:
                self._anotar_duvida(ctx, p.dados.get("duvida", ""))
                if p.dados.get("buscar_ubs"):
                    self._servicos_saude(ctx)
            else:
                ctx.feitos.append("Tudo bem, não vou anotar.")

    # ------------------------------------------------------------------
    # itens novos
    # ------------------------------------------------------------------
    def _aplicar_itens(self, ctx: Contexto, extracao: ExtracaoIA, ignorar_duvidas: bool) -> None:
        relatos: list[str] = []
        sintomas: list[str] = []
        for it in extracao.itens:
            if it.tipo in TIPOS_SAIDA:
                self._consulta(ctx, it)
            elif it.tipo == "remedio_acabando":
                self._remedio_acabando(ctx, it, extracao.pediu_farmacias)
            elif it.tipo in ("remedio_tomado", "remedio_nao_tomado"):
                self._remedio_tomado(ctx, it, it.tipo == "remedio_tomado")
            elif it.tipo == "relato_rotina" and it.descricao:
                self._diario("relato", ctx.pessoa.id, it.descricao)
                relatos.append(it.descricao[:1].lower() + it.descricao[1:])
            elif it.tipo == "sintoma" and it.descricao:
                self._diario("sintoma", ctx.pessoa.id, it.descricao)
                sintomas.append(it.descricao[:1].lower() + it.descricao[1:])
            elif it.tipo == "compra" and self._compra_feita(it):
                self._compra_suprimento(ctx, compras.achar_suprimento(self.estado, it.descricao), it)
            elif it.tipo in ("tarefa", "compra") and it.descricao:
                self._tarefa(ctx, it)
            elif it.tipo == "duvida_medica" and it.descricao and not ignorar_duvidas:
                self._anotar_duvida(ctx, it.descricao, em_novos=True)
            elif it.tipo == "compra_remedio":
                self._compra_remedio(ctx, it)
            elif it.tipo == "estoque_remedio":
                perda = next((x for x in extracao.itens if x.tipo == "perda_estoque"
                              and (x.remedio or "") == (it.remedio or "")), None)
                self._estoque_remedio(ctx, it, perdidos=perda.unidades if perda else None)
            elif it.tipo == "perda_estoque":
                if not any(x.tipo == "estoque_remedio" and (x.remedio or "") == (it.remedio or "") for x in extracao.itens):
                    self._perda_estoque(ctx, it)
            elif it.tipo == "recusa":
                self._recusa(ctx, it)
            elif it.tipo == "bem_estar":
                self._bem_estar(ctx, it)
            elif it.tipo == "atividade_feita":
                self.marcar_atividade_feita(ctx)
                self._diario("atividade", ctx.pessoa.id, it.descricao or "fez a atividade do dia")
                ctx.novos.append("Que bom! 💪 Anotei a atividade de hoje no diário.")
        if relatos:
            ctx.novos.append(f"Anotei no diário 📝 {primeira_maiuscula(juntar(relatos))}.")
        if sintomas:
            idoso = self.estado.idoso
            fala_o_idoso = ctx.pessoa.id == idoso.id
            if ctx.alerta_saude:
                # o Guardião já orientou e avisou a família (queda, calor): aqui só fica no diário
                ctx.novos.append("Anotei no diário 📝")
            else:
                aviso = (f"🤒 {idoso.nome} me contou que está com {juntar(sintomas)}." if fala_o_idoso else
                         f"🤒 {primeira_maiuscula(ctx.pessoa.com_artigo)} contou que {idoso.com_artigo} está com "
                         f"{juntar(sintomas)}.")
                avisou = self._avisar_responsavel(ctx, aviso)
                ja_avisei = f" Já avisei {self.estado.responsavel.com_artigo}." if avisou else ""
                if fala_o_idoso:
                    ctx.novos.append(f"Sinto muito, {idoso.nome} 💛{ja_avisei}")
                    ctx.novos.append("Se piorar ou ficar forte, me avisa. Em urgência, ligue 192.")
                else:
                    ctx.novos.append(f"Poxa! Anotei no diário 📝 {primeira_maiuscula(juntar(sintomas))}.{ja_avisei}")
                    ctx.novos.append("Se piorar, procure a UBS ou um médico. Em urgência, ligue 192.")

    def _achar_igual(self, tipo: str, descricao: str) -> Optional[Item]:
        alvo = normalizar(descricao)
        for item in reversed(self.estado.itens):
            if item.tipo == tipo and item.status in ("a_confirmar", "confirmado") and normalizar(item.descricao) == alvo:
                return item
        return None

    def _consulta(self, ctx: Contexto, it: ItemExtraido) -> None:
        estado = self.estado
        b = ctx.bastidores
        hoje = ctx.agora.date()
        resolvida = resolver_data(it.quando_texto, hoje)
        data, problema = resolvida.data, resolvida.problema
        if data is not None:
            b.append(f"Data '{it.quando_texto}' → {data:%d/%m/%Y} ({DIAS_CURTOS[data.weekday()]}), calculada pelo Python.")
        elif problema:
            b.append(f"Data '{it.quando_texto}': o Python achou um problema e vai perguntar ({problema}).")
        elif it.data_iso:
            data = data_iso_valida(it.data_iso, hoje)
            if data:
                b.append(f"O Python não reconheceu '{it.quando_texto}'; usou o palpite da IA ({data:%d/%m}), "
                         f"depois de conferir que a data existe e não passou.")
            else:
                b.append(f"O palpite de data da IA ('{it.data_iso}') foi recusado pelo Python.")
        resolvida_h = resolver_hora(it.hora_texto)
        hora = resolvida_h.hora or hora_valida(it.hora)
        if resolvida_h.hora:
            b.append(f"Hora '{it.hora_texto}' → {fmt_hora(hora)}, calculada pelo Python"
                     + (f" ({resolvida_h.suposicao})." if resolvida_h.suposicao else "."))
        elif hora:
            b.append(f"Hora: usei o palpite da IA ({fmt_hora(hora)}), conferido pelo Python.")

        existente = self._achar_igual(it.tipo, it.descricao)
        if existente and (data is None or existente.data in (None, data)):
            item = existente
            item.data = item.data or data
            item.hora = item.hora or hora
            item.local = item.local or it.local
            item.levar = list(dict.fromkeys(item.levar + it.levar))
            b.append(f"Já existia {rotulo_item(item)} no plano: o Python juntou as informações em vez de duplicar.")
            novo = False
            if item.id in ctx.itens_tocados:
                return  # a resposta a uma pergunta pendente já tratou este item
        else:
            item = Item(id=estado.novo_id("i"), tipo=it.tipo, descricao=it.descricao or "Consulta", data=data,
                        hora=hora, local=it.local, levar=it.levar, criado_por=ctx.pessoa.id, criado_em=ctx.agora)
            estado.itens.append(item)
            novo = True
        if item.local:
            self._localizar_sem_rede(item, b)

        linhas = self._cartao_item(item, hoje)
        if problema and item.data is None:
            linhas.append(problema)
            self._pendencia("campo", ctx.pessoa.id, problema, item.id, "data")
        faltando = [c for c in item.precisa_de if not (c == "data" and problema)]
        if faltando:
            linhas.append(self._pergunta_faltando(ctx, item, faltando))
        elif not problema:
            item.status = "confirmado"
            linhas.append("Salvei no plano ✅")
        ctx.novos.append("\n".join(linhas))
        if novo or it.precisa_acompanhante or it.quem_nao_pode or it.pessoa_sugerida:
            self._acompanhante(ctx, item, it)

    @staticmethod
    def _cartao_item(item: Item, hoje) -> list[str]:
        """O compromisso em poucas linhas: o quê e quando, onde e o que levar."""
        quando = fmt_quando(item.data, item.hora, hoje)
        linhas = [f"📅 {primeira_maiuscula(rotulo_item(item))}" + (f" {quando}" if quando else "")]
        if item.local:
            linhas.append(f"📍 {item.local}")
        if item.levar:
            linhas.append(f"🎒 Levar: {juntar(item.levar)}")
        return linhas

    def _pergunta_faltando(self, ctx: Contexto, item: Item, faltando: list[str]) -> str:
        """Cria as perguntas pendentes e devolve a frase para a pessoa."""
        nomes = {"data": "o dia", "hora": "o horário", "local": "o local"}
        perguntas = {
            ("local",): "onde vai ser?", ("hora",): "que horas?", ("data",): "que dia?",
            ("data", "hora"): "quando vai ser?", ("hora", "local"): "que horas e onde?",
            ("data", "local"): "que dia e onde?", ("data", "hora", "local"): "quando e onde vai ser?",
        }
        rotulo = rotulo_item(item)
        for campo in faltando:
            ja_existe = any(p.tipo == "campo" and p.item_id == item.id and p.campo == campo for p in self.estado.pendencias)
            if not ja_existe:
                textos = {"data": f"Que dia é a {rotulo}?", "hora": f"A que horas é a {rotulo}?",
                          "local": f"Onde vai ser a {rotulo}?"}
                self._pendencia("campo", ctx.pessoa.id, textos[campo], item.id, campo)
        verbo = "Só falta" if len(faltando) == 1 else "Faltam"
        return f"{verbo} {juntar([nomes[c] for c in faltando])}: {perguntas[tuple(faltando)]}"

    def _acompanhante(self, ctx: Contexto, item: Item, it: ItemExtraido) -> None:
        estado = self.estado
        falante = ctx.pessoa
        nao_pode: set[str] = set()
        for nome in it.quem_nao_pode:
            if normalizar(nome) in ("eu", "mim"):
                nao_pode.add(falante.id)
            else:
                p = estado.pessoa_por_nome(nome)
                if p:
                    nao_pode.add(p.id)
        precisa = it.precisa_acompanhante or bool(nao_pode) or bool(it.pessoa_sugerida)
        if not precisa or item.acompanhante:
            return
        ja_pedido = any(p.tipo in ("oferta_convite", "convite") and p.dados.get("item_id") == item.id
                        for p in estado.pendencias)
        if ja_pedido:
            return
        quem_vai = estado.pessoa_por_nome(it.quem_vai_fazer) if it.quem_vai_fazer else None
        if it.quem_vai_fazer and normalizar(it.quem_vai_fazer) in ("eu", "mim"):
            quem_vai = falante
        if quem_vai and quem_vai.id not in nao_pode:
            item.acompanhante = quem_vai.id
            ctx.novos_finais.append(f"Quem leva: {quem_vai.nome}.")
            return
        preferido = estado.pessoa_por_nome(it.pessoa_sugerida)
        excluir = nao_pode | self._excluir_de_acompanhar()
        sugestao = rede.sugerir(estado, item.data, item.hora, excluir, preferido.id if preferido else None, falante.id)
        idoso = estado.idoso
        if sugestao is None:
            inicio = ("Você não consegue levar, e" if falante.id in nao_pode else
                      f"{primeira_maiuscula(pronome(idoso))} vai precisar de companhia, mas")
            ctx.novos_finais.append(f"{inicio} ninguém da rede costuma estar livre nesse horário 😕 "
                                    f"Vale combinar direto com a família.")
            ctx.bastidores.append("Rede de cuidado: nenhuma pessoa disponível.")
            return
        alvo = sugestao.pessoa
        aviso = sugestao.aviso_preferido + " " if sugestao.aviso_preferido else ""
        if falante.id in nao_pode:
            texto = f"{aviso}Como você não consegue levar, posso perguntar {ao_a(alvo)}?"
        else:
            texto = f"{primeira_maiuscula(pronome(idoso))} vai precisar de companhia. {aviso}Posso perguntar {ao_a(alvo)}?"
        if sugestao.motivo:
            texto += f" {primeira_maiuscula(pronome(alvo))} {sugestao.motivo}."
        ctx.novos_finais.append(texto)
        ctx.bastidores.append(f"Rede de cuidado: sugeriu {alvo.nome} ({sugestao.motivo or 'sem dados de disponibilidade'}).")
        self._pendencia("oferta_convite", falante.id, f"Posso perguntar {ao_a(alvo)} se pode ajudar?", item.id,
                        dados={"item_id": item.id, "alvo": alvo.id, "solicitante": falante.id,
                               "excluir": sorted(excluir | {alvo.id})})

    def _tarefa(self, ctx: Contexto, it: ItemExtraido) -> None:
        estado = self.estado
        item = Item(id=estado.novo_id("i"), tipo=it.tipo, descricao=it.descricao, criado_por=ctx.pessoa.id,
                    criado_em=ctx.agora, status="confirmado")
        resolvida = resolver_data(it.quando_texto, ctx.agora.date())
        item.data = resolvida.data
        estado.itens.append(item)
        quem_vai = estado.pessoa_por_nome(it.quem_vai_fazer) if it.quem_vai_fazer else None
        if it.quem_vai_fazer and normalizar(it.quem_vai_fazer) in ("eu", "mim"):
            quem_vai = ctx.pessoa
        texto = f"📝 Anotei a tarefa: {rotulo_item(item)}"
        if item.data:
            texto += f" ({fmt_data(item.data, ctx.agora.date())})"
        if quem_vai:
            item.acompanhante = quem_vai.id
            estado.placar[quem_vai.id] = estado.placar.get(quem_vai.id, 0) + 1
            ctx.novos.append(texto + (", com você." if quem_vai.id == ctx.pessoa.id else f", com {quem_vai.com_artigo}."))
            return
        preferido = estado.pessoa_por_nome(it.pessoa_sugerida)
        excluir = {estado.idoso.id} | ({ctx.pessoa.id} if not preferido else set())
        sugestao = rede.sugerir(estado, item.data, None, excluir, preferido.id if preferido else None, ctx.pessoa.id)
        if sugestao is None:
            ctx.novos.append(texto + ".")
            return
        alvo = sugestao.pessoa
        pergunta = f"Quer que eu peça {ao_a(alvo)}?"
        if sugestao.motivo:
            pergunta += f" {primeira_maiuscula(pronome(alvo))} {sugestao.motivo}."
        ctx.novos.append(f"{texto}. {pergunta}")
        self._pendencia("oferta_convite", ctx.pessoa.id, f"Posso pedir {ao_a(alvo)} para {rotulo_item(item)}?", item.id,
                        dados={"item_id": item.id, "alvo": alvo.id, "solicitante": ctx.pessoa.id,
                               "excluir": sorted(excluir | {alvo.id})})

    # ------------------------------------------------------------------
    # convites (rede de cuidado)
    # ------------------------------------------------------------------
    def _texto_pedido(self, item: Item, curto: bool = False) -> str:
        """'levar a Dona Maria à consulta com cardiologista na quinta, 12/11, às 14h (local: ...)'.
        curto=True (para as respostas seguintes): sem o horário e o local, que já foram ditos."""
        idoso = self.estado.idoso
        hoje = self.estado.hoje()
        if item.tipo in TIPOS_SAIDA:
            if item.tipo == "saida":
                texto = f"acompanhar {idoso.com_artigo} na {rotulo_item(item)}"
            else:
                prep = "à" if item.tipo == "consulta" else "ao"
                texto = f"levar {idoso.com_artigo} {prep} {rotulo_item(item)}"
            quando = fmt_quando(item.data, None if curto else item.hora, hoje)
            if quando:
                texto += f" {quando}"
            if item.local and not curto:
                texto += f" (local: {item.local})"
            return texto
        return rotulo_item(item)

    def _enviar_convite(self, ctx: Contexto, dados: dict) -> None:
        estado = self.estado
        alvo = estado.pessoa(dados.get("alvo", ""))
        item = estado.item(dados.get("item_id"))
        solicitante = estado.pessoa(dados.get("solicitante", "")) or ctx.pessoa
        if alvo is None or item is None:
            return
        texto = (f"Oi, {alvo.nome}! 😊 {primeira_maiuscula(solicitante.com_artigo)} pediu uma ajuda: "
                 f"{self._texto_pedido(item)}.\nVocê consegue? Se tiver algum porém (horário, trânsito), é só me dizer.")
        ctx.outras.append(self._msg("laco", alvo.id, texto,
                                    bastidores=[f"Convite enviado a pedido {do_da(solicitante)} (Rede de cuidado)."]))
        self._pendencia("convite", alvo.id, f"Você consegue {self._texto_pedido(item)}?", item.id, dados=dados)
        ctx.feitos.append(f"Pronto, perguntei {ao_a(alvo)} 📨 Te aviso assim que {pronome(alvo)} responder.")
        ctx.bastidores.append(f"Convite enviado para {alvo.nome}.")

    def _responder_convite(self, ctx: Contexto, p: Pendencia, aceitou: Optional[bool],
                           ressalva: Optional[str] = None) -> None:
        """Resposta a um pedido de ajuda. A vida não é só sim ou não: 'sim, mas só chego às 14h30' vira um recado
        para quem pediu; 'talvez' deixa o pedido aberto e oferece perguntar para mais alguém."""
        estado = self.estado
        alvo = ctx.pessoa
        item = estado.item(p.dados.get("item_id"))
        solicitante = estado.pessoa(p.dados.get("solicitante", ""))
        if item is None or solicitante is None:
            estado.remover_pendencia(p.id)
            ctx.feitos.append("Obrigado por responder!")
            return
        pedido = self._texto_pedido(item, curto=True)
        ele = primeira_maiuscula(pronome(alvo))
        recado = f" {ele} disse: “{ressalva.strip().rstrip('.')}”." if ressalva else ""
        if aceitou and item.acompanhante and item.acompanhante != alvo.id:
            estado.remover_pendencia(p.id)
            outro = estado.pessoa(item.acompanhante)
            ctx.inicio.append(f"Obrigado, {alvo.nome}! 💛 {primeira_maiuscula(outro.com_artigo) if outro else 'Outra pessoa'} "
                              f"já ficou com essa. Se precisar de ajuda de novo, eu te chamo.")
            return
        if aceitou is None:
            # "Talvez", "depende do trabalho": o pedido continua aberto
            p.dados["talvez"] = True
            ctx.inicio.append(f"Tudo bem, {alvo.nome}, sem pressa! Quando souber, me responde aqui 😊")
            excluir = set(p.dados.get("excluir", [])) | {alvo.id} | self._excluir_de_acompanhar()
            sugestao = rede.sugerir(estado, item.data, item.hora, excluir, None, solicitante.id)
            texto = f"🤔 {primeira_maiuscula(alvo.com_artigo)} ainda não sabe se consegue {pedido}.{recado}"
            if sugestao is None:
                texto += f" Fico de olho e te aviso quando {pronome(alvo)} responder."
            else:
                novo = sugestao.pessoa
                texto += (f" Quer que eu pergunte também {ao_a(novo)}? Quem responder primeiro fica com a tarefa."
                          + (f" {primeira_maiuscula(pronome(novo))} {sugestao.motivo}." if sugestao.motivo else ""))
                self._pendencia("oferta_convite", solicitante.id, f"Posso perguntar também {ao_a(novo)}?", item.id,
                                dados={"item_id": item.id, "alvo": novo.id, "solicitante": solicitante.id,
                                       "excluir": sorted(excluir | {novo.id})})
            ctx.outras.append(self._msg("laco", solicitante.id, texto,
                                        bastidores=[f"{alvo.nome} respondeu 'talvez': o pedido continua aberto."]))
            ctx.bastidores.append(f"{alvo.nome} ainda não sabe: o convite ficou aberto e {solicitante.nome} foi avisada.")
            return
        estado.remover_pendencia(p.id)
        if aceitou:
            item.acompanhante = alvo.id
            if not item.precisa_de:
                item.status = "confirmado"
            if ressalva:
                item.observacoes.append(f"{alvo.nome}: {ressalva.strip().rstrip('.')}")
            estado.placar[alvo.id] = estado.placar.get(alvo.id, 0) + 1
            lembrete = " Vou te lembrar na véspera." if item.tipo in TIPOS_SAIDA else ""
            if ressalva:
                ctx.inicio.append(f"Combinado, {alvo.nome}! Coloquei no plano: {pedido} 💛 Já passei o seu recado "
                                  f"para {solicitante.com_artigo}.{lembrete}")
            else:
                ctx.inicio.append(f"Combinado, {alvo.nome}! Coloquei no plano: {pedido} 💛{lembrete}")
            lembrar_os_dois = " Vou lembrar os dois na véspera." if item.tipo in TIPOS_SAIDA else ""
            if ressalva:
                texto = (f"✅ {primeira_maiuscula(alvo.com_artigo)} topou: {pedido}. Só um porém: “"
                         f"{ressalva.strip().rstrip('.')}”. Se precisar ajustar, vale combinar direto com "
                         f"{pronome(alvo)}.{lembrar_os_dois}")
            else:
                texto = f"✅ {primeira_maiuscula(alvo.com_artigo)} confirmou: {pedido}. Coloquei no plano.{lembrar_os_dois}"
            ctx.outras.append(self._msg("laco", solicitante.id, texto,
                                        bastidores=[f"{alvo.nome} aceitou o convite. Placar da rede atualizado."]))
            # quem também tinha sido chamado não precisa mais se preocupar
            for x in [x for x in estado.pendencias if x.tipo == "convite" and x.dados.get("item_id") == item.id]:
                estado.remover_pendencia(x.id)
                outro = estado.pessoa(x.para)
                if outro is not None:
                    ctx.outras.append(self._msg("laco", outro.id, f"Oi, {outro.nome}! Não precisa mais: "
                                                                   f"{alvo.nome} vai {pedido}. Obrigado mesmo assim 💛",
                                                bastidores=["Pedido resolvido por outra pessoa da rede."]))
            ctx.bastidores.append(f"{alvo.nome} aceitou. O plano e o placar foram atualizados pelo Python.")
            return
        ctx.inicio.append("Tudo bem, obrigado por avisar! 💛" + (f" Passei o seu recado para {solicitante.com_artigo}."
                                                                 if ressalva else ""))
        if any(x.tipo == "convite" and x.dados.get("item_id") == item.id for x in estado.pendencias):
            ctx.outras.append(self._msg("laco", solicitante.id,
                                        f"{primeira_maiuscula(alvo.com_artigo)} não pode ({pedido}).{recado} "
                                        f"Ainda estou esperando a outra resposta.",
                                        bastidores=["Rede de cuidado: outra pessoa ainda pode responder."]))
            return
        excluir = set(p.dados.get("excluir", [])) | {alvo.id} | self._excluir_de_acompanhar()
        sugestao = rede.sugerir(estado, item.data, item.hora, excluir, None, solicitante.id)
        if sugestao is None:
            texto = (f"{primeira_maiuscula(alvo.com_artigo)} não pode ({pedido}).{recado} Ninguém mais da rede costuma "
                     f"estar livre nesse horário. Vale combinar direto com a família.")
            ctx.outras.append(self._msg("laco", solicitante.id, texto, bastidores=["Rede de cuidado: sem outra opção."]))
            return
        novo = sugestao.pessoa
        texto = f"{primeira_maiuscula(alvo.com_artigo)} não pode ({pedido}).{recado} Quer que eu pergunte {ao_a(novo)}?"
        if sugestao.motivo:
            texto += f" {primeira_maiuscula(pronome(novo))} {sugestao.motivo}."
        ctx.outras.append(self._msg("laco", solicitante.id, texto,
                                    bastidores=[f"Rede de cuidado: próxima sugestão é {novo.nome}."]))
        self._pendencia("oferta_convite", solicitante.id, f"Posso perguntar {ao_a(novo)}?", item.id,
                        dados={"item_id": item.id, "alvo": novo.id, "solicitante": solicitante.id,
                               "excluir": sorted(excluir | {novo.id})})
    # ------------------------------------------------------------------
    # remédios: doses, confirmação por duas pessoas e estoque
    # ------------------------------------------------------------------
    def _achar_remedio(self, nome: Optional[str]):
        return rem.achar_remedio(self.estado, nome)

    def _texto_dose(self, dose: Dose) -> str:
        plural = len(dose.remedios) > 1
        return f"{'os remédios' if plural else 'o remédio'} das {rem.fmt_horario(dose.horario)} ({juntar(dose.remedios)})"

    def _remedio_acabando(self, ctx: Contexto, it: ItemExtraido, pediu_farmacias: bool) -> None:
        remedio = self._achar_remedio(it.remedio)
        estrategia = ""
        if remedio:
            texto = f"Obrigado por avisar! 💊 O remédio de {remedio.para_que} ({remedio.nome}) está acabando."
            proj = rem.projecao(self.estado, remedio, ctx.agora)
            if proj and proj.falta_em is not None:
                texto = f"Obrigado por avisar! 💊 Pelas minhas contas: {rem.texto_projecao(proj, ctx.agora.date())}"
                ctx.bastidores.append(f"Estoque calculado pelo Python: {proj.unidades:g} unidades, "
                                      f"{proj.por_dia:g} por dia (com a reserva de segurança).")
                compra = next((c for c in compras.pendentes(self.estado, ctx.agora, horizonte=365)
                               if c.nome == remedio.nome), None)
                if compra is not None:
                    estrategia = f"🛒 {primeira_maiuscula(compras.estrategia(self.estado, compra, ctx.agora).texto)}."
        elif it.remedio:
            texto = f"Obrigado por avisar! 💊 O remédio {it.remedio} está acabando."
        else:
            texto = "Obrigado por avisar! 💊 Qual remédio está acabando?"
        ctx.novos.append(texto + (f"\n{estrategia}" if estrategia else ""))
        ja_ofertado = any(p.tipo == "oferta_farmacias" for p in self.estado.pendencias_de(ctx.pessoa.id))
        if pediu_farmacias:
            self._farmacias(ctx)
        elif not ja_ofertado:
            pergunta = f"Quer que eu procure farmácias perto {self._casa()}?"
            self._pendencia("oferta_farmacias", ctx.pessoa.id, pergunta,
                            dados={"remedio": remedio.nome if remedio else it.remedio})
            ctx.novos.append(pergunta)

    def _remedio_tomado(self, ctx: Contexto, it: ItemExtraido, tomou: bool, avisar: bool = True) -> None:
        """Alguém contou que a pessoa idosa tomou (ou não) o remédio. Só vale como confirmação se quem
        conta NÃO é a própria pessoa idosa; se for ela, o Laço pede a conferência de outra pessoa.
        'Só tomou a Losartana' ou 'tomou tudo menos a Vitamina D': o Laço separa o que faltou e continua lembrando."""
        estado = self.estado
        remedio = self._achar_remedio(it.remedio)
        hora = resolver_hora(it.hora_texto).hora or hora_valida(it.hora)
        horario = None
        if hora is not None:
            alvo_min = hora.hour * 60 + hora.minute
            candidatos = remedio.horarios if remedio else rem.horarios(estado)
            if candidatos:
                horario = min(candidatos, key=lambda h: abs(int(h[:2]) * 60 + int(h[3:]) - alvo_min))
        dose = rem.dose_para_confirmar(estado, ctx.agora, horario, remedio)
        if dose is None:
            if not any(isinstance(x, str) and x.startswith("dose:") for x in ctx.itens_tocados):
                ctx.novos.append("Anotei. Não há remédio do cadastro esperando confirmação agora.")
            return
        if f"dose:{dose.id}" in ctx.itens_tocados:
            return   # a mesma dose já foi tratada nesta mensagem ("tomou a losartana e a vitamina não")
        ctx.itens_tocados.add(f"dose:{dose.id}")
        parte = rem.parte_da_dose(estado, dose, ctx.texto)
        if parte:
            ctx.novos += self._dose_parcial(ctx, dose, *parte)
            return
        descricao = self._texto_dose(dose)
        idoso = estado.idoso
        if not tomou:
            dose.status = "nao_tomou"
            for nome in dose.remedios:
                self._diario("remedio_nao_tomado", ctx.pessoa.id, f"{nome} ({rem.fmt_horario(dose.horario)})",
                             remedio=nome, horario=dose.horario)
            texto = f"Anotei que {descricao} ainda não {'foram tomados' if len(dose.remedios) > 1 else 'foi tomado'}."
            if avisar and self._avisar_responsavel(ctx, f"💊 {primeira_maiuscula(ctx.pessoa.com_artigo)} avisou que "
                                                        f"{descricao} ainda não foi tomado."):
                texto += f" Avisei {estado.responsavel.com_artigo}."
            ctx.novos.append(texto + " Vou continuar lembrando.")
            return
        if ctx.pessoa.id == idoso.id:
            ctx.novos.append(self._idosa_disse(ctx, dose))
            return
        self._confirmar_por(ctx, dose, ctx.pessoa)
        ctx.novos.append(f"Anotado ✅ {primeira_maiuscula(descricao)}: {'tomados' if len(dose.remedios) > 1 else 'tomado'}, "
                         f"confirmado por você.")
    def _confirmar_por(self, ctx: Contexto, dose: Dose, pessoa: Pessoa) -> None:
        """Confirmação de quem está junto (não a pessoa idosa): fecha a dose e desconta o estoque.
        Quem também tinha recebido o pedido de conferência fica sabendo que já foi resolvido."""
        estado = self.estado
        ja = dose.status == "confirmada"
        rem.confirmar_dose(estado, dose, pessoa.id, ctx.agora)
        if not ja:
            for nome in dose.remedios:
                self._diario("remedio_tomado", pessoa.id, f"{nome} ({rem.fmt_horario(dose.horario)})", remedio=nome,
                             horario=dose.horario)
        avisar = [p.para for p in estado.pendencias if p.tipo == "conferir_remedio"
                  and p.dados.get("dose_id") == dose.id and p.para != pessoa.id]
        estado.pendencias = [p for p in estado.pendencias
                             if not (p.tipo in ("confirmar_remedio", "conferir_remedio")
                                     and p.dados.get("dose_id") == dose.id)]
        if not ja:
            for pid in dict.fromkeys(avisar):
                ctx.outras.append(self._msg("laco", pid, f"✅ {pessoa.nome} já conferiu {self._texto_dose(dose)}. "
                                                         f"Pode deixar, obrigado! 💛", tipo="lembrete",
                                            bastidores=["A dose foi conferida por outra pessoa: o pedido saiu."]))
        ctx.bastidores.append(f"Dose das {dose.horario} confirmada por {pessoa.nome} (regra das duas pessoas). "
                              f"O Python descontou o estoque.")
    def _idosa_disse(self, ctx: Contexto, dose: Dose) -> str:
        """A pessoa idosa disse que tomou: registra e pede a conferência de quem está com ela."""
        estado = self.estado
        idoso = estado.idoso
        rem.marcar_idosa_disse(dose, ctx.agora)
        estado.pendencias = [p for p in estado.pendencias
                             if not (p.tipo == "confirmar_remedio" and p.dados.get("dose_id") == dose.id)]
        self._diario("remedio_disse", idoso.id, f"{idoso.nome} disse que tomou {self._texto_dose(dose)}",
                     horario=dose.horario)
        conferentes = rem.quem_conferem(estado, ctx.agora)
        estado.pendencias = [p for p in estado.pendencias
                             if not (p.tipo == "conferir_remedio" and p.dados.get("dose_id") == dose.id)]
        no_turno = rem.cuidadora_de_plantao(estado, ctx.agora)
        for conferente in conferentes:
            if conferente.papel == "cuidador" and no_turno is not None:
                pedido = "Você confere? Responda sim ou não."
            elif len(conferentes) > 1:
                pedido = "Se você estiver com ela agora, confere pra mim? Responda sim ou não (vale quem responder primeiro)."
            else:
                pedido = "Você confere (por ligação ou vídeo, se não estiver com ela)? Responda sim ou não."
            pergunta = (f"💊 {primeira_maiuscula(idoso.com_artigo)} disse que tomou {self._texto_dose(dose)}. "
                        f"{ficha.no_genero(pedido, idoso)}")
            ctx.outras.append(self._msg("laco", conferente.id, pergunta, tipo="lembrete",
                                        bastidores=["Regra das duas pessoas: a palavra da pessoa idosa sozinha não "
                                                    "confirma a dose. Fora do turno da cuidadora, ela e a responsável "
                                                    "recebem o pedido: vale quem responder primeiro."]))
            self._pendencia("conferir_remedio", conferente.id, pergunta, dados={"dose_id": dose.id})
        nomes = juntar([c.com_artigo for c in conferentes])
        ctx.bastidores.append(f"{idoso.nome} disse que tomou; o Python pediu a conferência de {nomes}.")
        verbo = "conferirem" if len(conferentes) > 1 else "conferir"
        return f"Obrigado, {idoso.nome}! 😊 Anotei. Vou pedir para {nomes} {verbo}, só para ficar tudo certinho."

    def _confirmar_remedio(self, ctx: Contexto, p: Pendencia, tomou: Optional[bool],
                           ressalva: Optional[str] = None) -> None:
        """Resposta da pessoa idosa ao lembrete (1 = tomei, 2 = ainda não). 'Acho que tomei' ou 'não lembro' não é
        sim: o Laço pede para alguém conferir, para ela não tomar duas vezes."""
        estado = self.estado
        idoso = estado.idoso
        dose = next((d for d in estado.doses if d.id == p.dados.get("dose_id")), None)
        if dose is None:
            dose = rem.dose_para_confirmar(estado, ctx.agora, p.dados.get("horario"))
        if dose is None:
            estado.remover_pendencia(p.id)
            ctx.inicio.append("Obrigado por responder!")
            return
        if tomou is None:
            if ctx.pessoa.id == idoso.id:
                ctx.inicio += self._idosa_nao_lembra(ctx, dose)
                ctx.pode_reescrever = False
            else:
                ctx.inicio.append("Tudo bem! Quando conseguir conferir, me conta 😊")
            return
        if tomou:
            parte = rem.parte_da_dose(estado, dose, " ".join(x for x in (ctx.texto, ressalva) if x))
            if parte:
                ctx.inicio += self._dose_parcial(ctx, dose, *parte)
                return
            if ctx.pessoa.id == idoso.id:
                ctx.inicio.append(self._idosa_disse(ctx, dose))
            else:
                self._confirmar_por(ctx, dose, ctx.pessoa)
                ctx.inicio.append(f"Obrigado, {ctx.pessoa.nome}! Confirmei {self._texto_dose(dose)} ✅")
            if ressalva:
                ctx.inicio.append(self._observacao_dose(ctx, dose, ressalva))
            return
        dose.status = "nao_tomou"
        for nome in dose.remedios:
            self._diario("remedio_nao_tomado", ctx.pessoa.id, f"{nome} ({rem.fmt_horario(dose.horario)})", remedio=nome,
                         horario=dose.horario)
        ctx.inicio.append(f"Tudo bem, {idoso.nome}! Tome assim que puder e me responda 1 quando tomar 💊"
                          if ctx.pessoa.id == idoso.id else "Tudo bem, anotei que ainda não tomou 💊")
        ctx.inicio.append("Vou lembrar de novo daqui a pouco. Se tiver qualquer dúvida sobre o remédio, fale com o "
                          "médico ou o farmacêutico.")
        if ressalva:
            ctx.inicio.append(self._observacao_dose(ctx, dose, ressalva))
        ctx.pode_reescrever = False
    def _idosa_nao_lembra(self, ctx: Contexto, dose: Dose) -> list[str]:
        """'Acho que tomei', 'não lembro': pede para alguém conferir (cartela, caixinha) antes de qualquer coisa."""
        estado = self.estado
        idoso = estado.idoso
        descricao = self._texto_dose(dose)
        self._diario("remedio_disse", idoso.id, f"{idoso.nome} não lembra se tomou {descricao}", horario=dose.horario)
        estado.pendencias = [x for x in estado.pendencias
                             if not (x.tipo in ("confirmar_remedio", "conferir_remedio")
                                     and x.dados.get("dose_id") == dose.id)]
        conferentes = rem.quem_conferem(estado, ctx.agora)
        for c in conferentes:
            pergunta = (f"💊 {primeira_maiuscula(idoso.com_artigo)} não lembra se tomou {descricao}. Você consegue "
                        f"conferir? Dá para olhar a cartela ou a caixinha de remédios. Responda *sim* (tomou) ou "
                        f"*não* (não tomou).")
            ctx.outras.append(self._msg("laco", c.id, pergunta, tipo="lembrete",
                                        bastidores=["A pessoa idosa não lembra se tomou: na dúvida, ninguém dá outra "
                                                    "dose antes de conferir (risco de tomar duas vezes)."]))
            self._pendencia("conferir_remedio", c.id, pergunta, dados={"dose_id": dose.id})
        ctx.bastidores.append(f"{idoso.nome} não lembra se tomou: o Python pediu a conferência de "
                              f"{juntar([c.nome for c in conferentes])}.")
        return [f"Tudo bem, {idoso.nome}, isso acontece com todo mundo 💛",
                f"Na dúvida, não tome de novo por conta própria: já pedi para {juntar([c.com_artigo for c in conferentes])} "
                f"{'conferirem' if len(conferentes) > 1 else 'conferir'} com {self._tratamento()}."]

    def _dose_parcial(self, ctx: Contexto, dose: Dose, tomados: list[str], faltam: list[str]) -> list[str]:
        """Só parte dos remédios do horário foi tomada: confirma (ou pede a conferência) do que foi tomado e
        continua lembrando do que faltou."""
        estado = self.estado
        idoso = estado.idoso
        hora = rem.fmt_horario(dose.horario)
        nova = rem.separar_dose(estado, dose, faltam)
        ficou = "ficou faltando" if len(faltam) == 1 else "ficaram faltando"
        for n in faltam:
            self._diario("remedio_nao_tomado", ctx.pessoa.id, f"{n} ({hora})", remedio=n, horario=dose.horario)
        estado.pendencias = [x for x in estado.pendencias
                             if not (x.tipo == "confirmar_remedio" and x.dados.get("dose_id") == dose.id)]
        self._pendencia("confirmar_remedio", idoso.id, f"Tomou {self._texto_dose(nova)}?",
                        dados={"dose_id": nova.id, "horario": nova.horario, "remedios": nova.remedios})
        ctx.bastidores.append(f"Dose das {dose.horario} separada pelo Python: {juntar(tomados)} tomado(s); "
                              f"{juntar(faltam)} {ficou} (o Laço continua lembrando).")
        o_que_falta = rem.com_artigo(faltam)
        if ctx.pessoa.id == idoso.id:
            return [self._idosa_disse(ctx, dose),
                    f"E {o_que_falta}, {idoso.nome}? Tome assim que puder e me responda 1 quando tomar 💊"]
        self._confirmar_por(ctx, dose, ctx.pessoa)
        ctx.outras.append(self._msg("laco", idoso.id, f"{idoso.nome}, {o_que_falta} das {hora} {ficou}. Tome assim que "
                                                      f"puder e me responda 1 quando tomar 💊", tipo="lembrete",
                                    bastidores=[f"{ctx.pessoa.nome} contou que só parte da dose foi tomada."]))
        if ctx.pessoa.id != estado.responsavel.id:
            self._avisar_responsavel(ctx, f"💊 {ctx.pessoa.nome} conferiu os remédios das {hora}: {juntar(tomados)} "
                                          f"{'tomado' if len(tomados) == 1 else 'tomados'}, e {juntar(faltam)} {ficou}. "
                                          f"Já lembrei {idoso.com_artigo}.")
        return [f"Obrigado, {ctx.pessoa.nome}! Confirmei {rem.com_artigo(tomados)} ✅",
                f"{primeira_maiuscula(o_que_falta)} {ficou}: já lembrei {idoso.com_artigo} e continuo de olho até "
                f"alguém confirmar."]

    def _observacao_dose(self, ctx: Contexto, dose: Dose, ressalva: str) -> str:
        """O 'porém' de uma confirmação ('sim, mas reclamou de enjoo'): vai para o diário e para a responsável."""
        estado = self.estado
        recado = ressalva.strip().rstrip(".")
        self._diario("relato", ctx.pessoa.id, f"remédio das {rem.fmt_horario(dose.horario)}: {recado}")
        if self._avisar_responsavel(ctx, f"💊 Sobre {self._texto_dose(dose)} {do_da(estado.idoso)}, "
                                         f"{ctx.pessoa.nome} contou: “{recado}”."):
            return f"Anotei o seu recado no diário e passei para {estado.responsavel.com_artigo} 📝"
        return "Anotei o seu recado no diário 📝"

    def _conferir_remedio(self, ctx: Contexto, p: Pendencia, conferiu: Optional[bool],
                          ressalva: Optional[str] = None) -> None:
        """Resposta de quem confere (cuidadora ou responsável). 'Sim, mas só a Losartana' separa o que faltou."""
        estado = self.estado
        dose = next((d for d in estado.doses if d.id == p.dados.get("dose_id")), None)
        if dose is None:
            estado.remover_pendencia(p.id)
            ctx.inicio.append("Obrigado por responder!")
            return
        idoso = estado.idoso
        if conferiu is None:
            ctx.inicio.append(f"Tudo bem, {ctx.pessoa.nome}! Quando conseguir ver, me conta. Dá para conferir pela "
                              f"cartela ou pela caixinha de remédios 💊")
            return
        estado.remover_pendencia(p.id)
        if dose.status == "confirmada":
            quem = next((estado.pessoa(x) for x in dose.confirmado_por if x != ctx.pessoa.id), None)
            ctx.inicio.append(f"Obrigado, {ctx.pessoa.nome}! " + (f"{quem.nome} já tinha conferido ✅" if quem else
                                                                  "Essa dose já estava confirmada ✅"))
            return
        if conferiu:
            parte = rem.parte_da_dose(estado, dose, " ".join(x for x in (ctx.texto, ressalva) if x))
            if parte:
                ctx.inicio += self._dose_parcial(ctx, dose, *parte)
                return
            self._confirmar_por(ctx, dose, ctx.pessoa)
            texto = f"Obrigado, {ctx.pessoa.nome}! Confirmei {self._texto_dose(dose)} {do_da(idoso)} ✅"
            ctx.inicio.append(texto + (f" {self._observacao_dose(ctx, dose, ressalva)}" if ressalva else ""))
            return
        dose.status = "nao_tomou"
        ctx.inicio.append(f"Obrigado por conferir, {ctx.pessoa.nome}! Já lembrei {idoso.com_artigo} de novo e continuo "
                          f"de olho até alguém confirmar 💊")
        if ressalva:
            ctx.inicio.append(self._observacao_dose(ctx, dose, ressalva))
        ctx.outras.append(self._msg(
            "laco", idoso.id, f"{idoso.nome}, {ctx.pessoa.nome} viu que {self._texto_dose(dose)} ainda não foi tomado. "
                              f"Tome assim que puder e me responda 1 💊", tipo="lembrete",
            bastidores=[f"{ctx.pessoa.nome} conferiu: a dose ainda não foi tomada."]))
        self._pendencia("confirmar_remedio", idoso.id, f"Tomou {self._texto_dose(dose)}?",
                        dados={"dose_id": dose.id, "horario": dose.horario, "remedios": dose.remedios})
    # --- lembretes e cobranças (usados pela rotina e pelos botões da demo) ---
    def lembrar_dose(self, dose: Dose) -> list[Mensagem]:
        estado = self.estado
        agora = estado.agora()
        idoso = estado.idoso
        b = [f"Lembrete dos remédios das {rem.fmt_horario(dose.horario)}, a partir do cadastro da família."]
        alerta = self._alerta_para(agora.date(), b)
        quando_alerta = "Hoje vai fazer"
        if not alerta:
            alerta = self._alerta_para(agora.date() + timedelta(days=1), b)
            quando_alerta = "Amanhã vai fazer"
        texto_alerta = f"{quando_alerta} {alerta}." if alerta else ""
        if alerta:
            b.append("O alerta de clima entrou no lembrete porque a previsão passou do limite.")
        texto = texto_lembrete_remedios(estado, dose.horario, agora, texto_alerta)
        if dose.status in ("agendada", "sem_confirmacao"):
            dose.status = "lembrada"
        dose.lembrada_em = dose.lembrada_em or agora
        estado.pendencias = [p for p in estado.pendencias
                             if not (p.tipo in ("confirmar_remedio", "conferir_remedio")
                                     and p.dados.get("dose_id") == dose.id)]
        self._pendencia("confirmar_remedio", idoso.id, f"Tomou {self._texto_dose(dose)}?",
                        dados={"dose_id": dose.id, "horario": dose.horario, "remedios": dose.remedios})
        msgs = [self._msg("laco", idoso.id, texto, tipo="lembrete", bastidores=b)]
        cuidadora = rem.cuidadora_de_plantao(estado, agora)
        if cuidadora:
            remedios = [r for r in rem.remedios_do_horario(estado, dose.horario) if r.nome in dose.remedios]
            lista = "\n".join(f"• {r.nome}: {r.como_tomar}" for r in remedios)
            texto_c = (f"💊 Hora {'dos remédios' if len(remedios) > 1 else 'do remédio'} das "
                       f"{rem.fmt_horario(dose.horario)} {do_da(idoso)} (como está na receita):\n{lista}\n"
                       f"Quando {pronome(idoso)} tomar, me responde *dei* 😊")
            msgs.append(self._msg("laco", cuidadora.id, texto_c, tipo="lembrete",
                                  bastidores=["A cuidadora está com a pessoa idosa agora: ela pode confirmar a dose."]))
            self._pendencia("conferir_remedio", cuidadora.id, f"A {idoso.nome} tomou {self._texto_dose(dose)}?",
                            dados={"dose_id": dose.id})
        return msgs

    def cobrar_dose(self, dose: Dose, vez: int, forcar_responsavel: bool = False) -> list[Mensagem]:
        """Cobrança de 30 em 30 minutos enquanto ninguém confirma: para a pessoa idosa e para quem está com ela.
        A responsável (que costuma estar longe) recebe UMA vez, na 2ª cobrança (1 hora depois do horário), e não a
        cada 30 minutos: um assunto de cada vez. Os avisos dela por dose são três: 15 minutos, 1 hora e 3 horas."""
        estado = self.estado
        agora = estado.agora()
        idoso = estado.idoso
        minutos = int((agora - rem.inicio_da_dose(dose, agora.tzinfo)).total_seconds() // 60)
        atraso = f"{minutos // 60}h{minutos % 60:02d}" if minutos >= 60 else f"{minutos} minutos"
        descricao = self._texto_dose(dose)
        b = [f"Rotina: {vez}ª cobrança da dose das {dose.horario} ({atraso} depois do horário), regra do Python."]
        chave = f"{dose.data}:cobranca_resp:{dose.id}"
        avisar_responsavel = vez >= 2 and (forcar_responsavel or chave not in estado.eventos)
        if avisar_responsavel:
            estado.eventos[chave] = agora.isoformat()
            b.append("Um assunto de cada vez: a responsável recebe esta cobrança uma vez só (os avisos dela por dose "
                     "são 15 minutos, 1 hora e 3 horas); quem está com a pessoa idosa continua recebendo de 30 em 30 "
                     "minutos.")
        msgs: list[Mensagem] = []
        cuidadora = rem.cuidadora_de_plantao(estado, agora)
        if dose.status == "idosa_disse":
            conferentes = rem.quem_conferem(estado, agora)
            for conferente in conferentes:
                msgs.append(self._msg("laco", conferente.id,
                                      f"💊 Ainda falta conferir: {idoso.com_artigo} disse que tomou {descricao}. "
                                      f"Você consegue confirmar?", tipo="lembrete", bastidores=b))
            if avisar_responsavel and estado.responsavel.id not in [c.id for c in conferentes]:
                msgs.append(self._msg("laco", estado.responsavel.id,
                                      f"⏰ {primeira_maiuscula(idoso.com_artigo)} disse que tomou {descricao}, mas "
                                      f"ninguém conferiu ainda ({atraso} depois do horário).", tipo="aviso",
                                      bastidores=b))
            return msgs
        msgs.append(self._msg("laco", idoso.id,
                              f"💊 {idoso.nome}, e {descricao}? Já tomou? "
                              f"Responda 1 para *tomei* ou 2 para *ainda não*.", tipo="lembrete", bastidores=b))
        if not any(p.tipo == "confirmar_remedio" and p.dados.get("dose_id") == dose.id for p in estado.pendencias):
            self._pendencia("confirmar_remedio", idoso.id, f"Tomou {descricao}?",
                            dados={"dose_id": dose.id, "horario": dose.horario, "remedios": dose.remedios})
        if cuidadora:
            msgs.append(self._msg("laco", cuidadora.id,
                                  f"💊 {primeira_maiuscula(idoso.com_artigo)} ainda não confirmou {descricao}. "
                                  f"Pode ver com {pronome(idoso)} e me responder *dei* quando tomar?", tipo="lembrete",
                                  bastidores=b))
        if avisar_responsavel:
            extra = f" ou para {cuidadora.com_artigo}, que está com {pronome(idoso)}" if cuidadora else ""
            msgs.append(self._msg("laco", estado.responsavel.id,
                                  f"⏰ {primeira_maiuscula(descricao)} {do_da(idoso)} ainda não {'foram confirmados' if len(dose.remedios) > 1 else 'foi confirmado'} "
                                  f"({atraso} depois do horário). Vale ligar para {pronome(idoso)}{extra}.",
                                  tipo="aviso", bastidores=b))
        return msgs

    def aviso_15_minutos(self, dose: Dose) -> list[Mensagem]:
        """Proteção: se a pessoa idosa não responde ao lembrete em 15 minutos, a responsável e a cuidadora de plantão
        ficam sabendo (ninguém depende só da resposta dela, nem de ela dizer que não recebeu)."""
        estado = self.estado
        agora = estado.agora()
        idoso = estado.idoso
        descricao = self._texto_dose(dose)
        b = ["Proteção dos 15 minutos: a pessoa idosa não respondeu ao lembrete; a família fica sabendo cedo."]
        msgs = []
        cuidadora = rem.cuidadora_de_plantao(estado, agora)
        if cuidadora:
            msgs.append(self._msg("laco", cuidadora.id, f"⏰ Já são 15 minutos e {idoso.com_artigo} não respondeu ao "
                                                         f"lembrete {de_contraido(descricao)}. Pode ver com "
                                                         f"{pronome(idoso)}? Quando tomar, me responde *dei*.",
                                  tipo="lembrete", bastidores=b))
        extra = f" Avisei também {cuidadora.com_artigo}, que está com {pronome(idoso)}." if cuidadora else \
            f" Vale ligar para {pronome(idoso)}."
        msgs.append(self._msg("laco", estado.responsavel.id,
                              f"⏰ {primeira_maiuscula(idoso.com_artigo)} ainda não respondeu ao lembrete "
                              f"{de_contraido(descricao)} "
                              f"(15 minutos).{extra}", tipo="aviso", bastidores=b))
        return msgs

    def dose_sem_confirmacao(self, dose: Dose) -> list[Mensagem]:
        estado = self.estado
        idoso = estado.idoso
        disse = dose.status == "idosa_disse"
        dose.status = "sem_confirmacao"
        estado.pendencias = [p for p in estado.pendencias
                             if not (p.tipo in ("confirmar_remedio", "conferir_remedio")
                                     and p.dados.get("dose_id") == dose.id)]
        plural = len(dose.remedios) > 1
        self._diario("alerta", "laco", f"{'remédios' if plural else 'remédio'} das {rem.fmt_horario(dose.horario)} "
                                       f"sem confirmação depois de 3 horas")
        detalhe = (f"{primeira_maiuscula(idoso.com_artigo)} disse que tomou, mas ninguém conferiu." if disse else
                   "Ninguém confirmou.")
        bolhas = [f"⚠️ {primeira_maiuscula(self._texto_dose(dose))} {do_da(idoso)} "
                  f"{'ficaram' if plural else 'ficou'} sem confirmação depois de 3 horas. {detalhe} Anotei no diário.",
                  f"Se {pronome(idoso)} não tomou, pergunte ao médico ou ao farmacêutico o que fazer: não dê dose a mais "
                  f"por conta própria."]
        return self._bolhas(estado.responsavel.id, bolhas,
                            ["Rotina: 3 horas sem confirmação. O Laço parou de cobrar e avisou a responsável."], tipo="aviso")

    # --- estoque e compras ---------------------------------------------------------
    def avisar_compras(self, itens: list[compras.ItemCompra]) -> list[Mensagem]:
        """Um aviso só, com tudo o que vai acabar (remédios e fraldas) e QUANDO comprar: aproveitando a próxima
        saída, se ela vem antes de acabar, ou até a véspera. A conta já guarda uma reserva de segurança."""
        estado = self.estado
        agora = estado.agora()
        linhas = ["🛒 *Lembrete de compra*"]
        prazo = agora.date()
        for c in itens:
            e = compras.estrategia(estado, c, agora)
            prazo = max(prazo, e.prazo)
            sinal = "🔴" if c.dias <= 1 else "🟡"
            linhas.append(f"{sinal} {c.texto}")
            if not (e.texto == "comprar hoje" and "comprar hoje" in c.texto.lower()):
                linhas.append(f"→ {primeira_maiuscula(e.texto)}.")
        # dado externo: feriado até o prazo da compra (BrasilAPI) muda a hora de comprar
        aviso_feriado = feriados.aviso_compra(estado, agora.date(), prazo)
        if aviso_feriado:
            linhas.append(aviso_feriado)
        # a dica de como contar a compra vai só na primeira vez de cada tipo (remédio, fralda)
        exemplos = []
        for tipo, exemplo in (("remedio", '"comprei 2 caixas de 30"'), ("suprimento", '"comprei 2 pacotes de fralda"')):
            if any(c.tipo == tipo for c in itens) and f"dica_compra:{tipo}" not in estado.eventos:
                estado.eventos[f"dica_compra:{tipo}"] = agora.isoformat()
                exemplos.append(exemplo)
        bolhas = ["\n".join(linhas)]
        if exemplos:
            bolhas[0] += (f"\n\nQuando comprar, me conta quantas caixas ou pacotes (ex.: {' ou '.join(exemplos)}) que "
                          f"eu refaço a conta 😉 Muitas farmácias entregam em casa.")
        b = [f"Rotina: estoque calculado pelo Python ({'; '.join(c.nome for c in itens)}), já guardando a reserva de "
             f"segurança ({estado.reserva_doses} doses de cada remédio e {estado.reserva_dias_suprimento:g} dia de "
             f"fralda). O aviso começa {self.config.dias_aviso_estoque} dias antes e se repete todo dia até a compra.",
             "Estratégia: se a próxima consulta vem antes de acabar, o Laço sugere comprar na volta; se não, "
             "comprar até a véspera."]
        if aviso_feriado:
            b.append(f"Dado externo: feriado ou ponto facultativo até o prazo da compra ({feriados.fonte(estado)}).")
        # dado externo: o que sai de graça no Farmácia Popular (lista oficial), uma vez por semana para não repetir
        dica = self._dica_farmacia_popular([c.nome for c in itens if c.tipo == "remedio"],
                                           [c.nome for c in itens if c.tipo == "suprimento"])
        chave = f"{agora.date() - timedelta(days=agora.weekday())}:farmacia_popular"   # uma vez por semana
        if dica and chave not in estado.eventos:
            estado.eventos[chave] = agora.isoformat()
            bolhas.append(dica)
            b.append(f"Dado externo: {farmacia_popular.FONTE}.")
        if estado.farmacias:
            bolhas.append(self.texto_farmacias_agora(quantos=3))
        elif not any(p.tipo == "oferta_farmacias" for p in estado.pendencias_de(estado.responsavel.id)):
            pergunta = f"Quer que eu procure farmácias perto {self._casa()}?"
            bolhas.append(pergunta)
            self._pendencia("oferta_farmacias", estado.responsavel.id, pergunta, dados={"remedio": itens[0].nome})
        return self._bolhas(estado.responsavel.id, bolhas, b, tipo="aviso")
    def _compra_remedio(self, ctx: Contexto, it: ItemExtraido) -> None:
        estado = self.estado
        remedio = self._achar_remedio(it.remedio)
        if remedio is None:
            suprimento = compras.achar_suprimento(estado, it.remedio or it.descricao)
            if suprimento is not None:
                self._compra_suprimento(ctx, suprimento, it)
                return
            nomes = juntar([r.nome for r in estado.familia.remedios])
            ctx.novos.append(f"Anotei a compra, mas não achei esse remédio no cadastro ({nomes}). Qual foi?")
            return
        caixas = it.caixas if it.caixas else 1.0
        por_caixa = int(it.unidades) if it.unidades else remedio.unidades_por_caixa
        if not por_caixa:
            pergunta = f"Quantos comprimidos vêm em cada caixa de {remedio.nome}?"
            self._pendencia("caixa_remedio", ctx.pessoa.id, pergunta,
                            dados={"remedio": remedio.nome, "caixas": caixas})
            ctx.novos.append(f"Anotei a compra de {caixas:g} caixa{'s' if caixas != 1 else ''} de {remedio.nome}. "
                             f"{pergunta}")
            return
        self._registrar_compra(ctx, remedio, caixas, por_caixa)

    def _registrar_compra(self, ctx: Contexto, remedio, caixas: float, por_caixa: int) -> None:
        entrou = rem.registrar_compra(self.estado, remedio, caixas, por_caixa, ctx.pessoa.id, ctx.agora)
        self._diario("compra", ctx.pessoa.id, f"comprou {caixas:g} caixa(s) de {remedio.nome} ({por_caixa} por caixa)")
        proj = rem.projecao(self.estado, remedio, ctx.agora)
        unidade = remedio.unidade or "comprimido"
        texto = (f"Anotado ✅ {caixas:g} caixa{'s' if caixas != 1 else ''} de {remedio.nome} "
                 f"(+{rem.fmt_unidades(entrou, unidade)}). Agora são {rem.fmt_unidades(remedio.estoque, unidade)} em casa")
        ultimo = rem.ultimo_dia(proj) if proj else None
        if proj and proj.falta_em is not None and ultimo:
            texto += f", que dão até {fmt_data(ultimo, ctx.agora.date())} (já guardando a reserva)."
            if rem.precisa_comprar(proj, self.config.dias_aviso_estoque):
                texto += " Ainda está perto de acabar: vou continuar lembrando."
        else:
            texto += " 👍"
        ctx.novos.append(texto)
        ctx.bastidores.append(f"Compra somada ao estoque pelo Python: {caixas:g} x {por_caixa} = {entrou:g}.")

    @staticmethod
    def _compra_feita(it: ItemExtraido) -> bool:
        """"Comprei 2 pacotes de fralda" (já comprou), e não "comprar fraldas" (tarefa)."""
        return bool(re.search(r"\bcompr(?:ei|ou|amos|aram|ado|ada|ados|adas)\b", normalizar(it.descricao)))

    def _compra_suprimento(self, ctx: Contexto, s, it: ItemExtraido) -> None:
        if s is None:
            self._tarefa(ctx, it)
            return
        pacotes = it.caixas if it.caixas else 1.0
        por_pacote = int(it.unidades) if it.unidades else s.por_pacote
        plural_unidade = rem.fmt_unidades(2, s.unidade).split(" ", 1)[1]
        if not por_pacote:
            pergunta = f"Quantas {plural_unidade} vêm em cada pacote de {s.nome}?"
            self._pendencia("caixa_remedio", ctx.pessoa.id, pergunta, dados={"suprimento": s.nome, "caixas": pacotes})
            ctx.novos.append(f"Anotei a compra de {pacotes:g} pacote{'s' if pacotes != 1 else ''} de {s.nome}. {pergunta}")
            return
        self._registrar_compra_suprimento(ctx, s, pacotes, por_pacote)

    def _registrar_compra_suprimento(self, ctx: Contexto, s, pacotes: float, por_pacote: int) -> None:
        entrou = compras.registrar_compra_suprimento(self.estado, s, pacotes, por_pacote, ctx.pessoa.id, ctx.agora)
        self._diario("compra", ctx.pessoa.id, f"comprou {pacotes:g} pacote(s) de {s.nome} ({por_pacote} por pacote)")
        texto = f"Anotado ✅ {pacotes:g} pacote{'s' if pacotes != 1 else ''} de {s.nome} (+{entrou:g})."
        conta = compras.projecao_suprimento(s, ctx.agora, self.estado.reserva_dias_suprimento)
        if conta is not None:
            texto += f" {compras.texto_suprimento(s, conta, ctx.agora.date())}"
        ctx.novos.append(texto)
        ctx.bastidores.append(f"Compra somada ao estoque pelo Python: {pacotes:g} x {por_pacote} = {entrou:g}.")

    def _responder_caixa(self, ctx: Contexto, p: Pendencia, valor: Optional[str]) -> None:
        numero = re.search(r"\d+", str(valor or ""))
        if p.dados.get("suprimento"):
            s = compras.achar_suprimento(self.estado, p.dados["suprimento"])
            if numero and s is not None:
                self.estado.remover_pendencia(p.id)
                self._registrar_compra_suprimento(ctx, s, float(p.dados.get("caixas") or 1), int(numero.group(0)))
            return
        remedio = self._achar_remedio(p.dados.get("remedio"))
        if not numero or remedio is None:
            return
        self.estado.remover_pendencia(p.id)
        self._registrar_compra(ctx, remedio, float(p.dados.get("caixas") or 1), int(numero.group(0)))

    def _estoque_remedio(self, ctx: Contexto, it: ItemExtraido, perdidos: Optional[float] = None) -> None:
        """Alguém contou quantos tem em casa (e às vezes quantos perdeu): a conta passa a partir deste número."""
        estado = self.estado
        remedio = self._achar_remedio(it.remedio)
        suprimento = compras.achar_suprimento(estado, it.remedio or it.descricao) if remedio is None else None
        if suprimento is not None and it.unidades is not None:
            compras.registrar_contagem_suprimento(suprimento, it.unidades, ctx.agora)
            conta = compras.projecao_suprimento(suprimento, ctx.agora, estado.reserva_dias_suprimento)
            texto = f"Anotado ✅ {compras.texto_suprimento(suprimento, conta, ctx.agora.date(), contagem=True)}"
            if perdidos:
                self._diario("perda", ctx.pessoa.id, f"perdeu {perdidos:g} {suprimento.unidade}(s)")
                texto = f"Poxa, acontece! {texto}"
            ctx.novos.append(texto)
            ctx.bastidores.append("Contagem registrada; o Python desconta o uso médio por dia a partir daqui.")
            return
        if it.unidades is None:
            ctx.novos.append("Quantos tem em casa agora? Me diga o número que eu refaço a conta.")
            return
        if remedio is None:
            remedio, como = self._descobrir_remedio(it.unidades, perdidos)
            if remedio is None:
                self._perguntar_qual_remedio(ctx, {"unidades": it.unidades, "perdidos": perdidos})
                return
            ctx.bastidores.append(f"O nome do remédio não veio na mensagem: o Python deduziu {remedio.nome} ({como}).")
            ctx.inicio.append(f"Entendi que é {'a' if remedio.nome.endswith('a') else 'o'} {remedio.nome} ({como}). "
                              f"Se for outro, me avisa.")
        self._registrar_contagem(ctx, remedio, it.unidades, perdidos)

    def _registrar_contagem(self, ctx: Contexto, remedio, unidades: float, perdidos: Optional[float]) -> None:
        rem.registrar_contagem(remedio, unidades, ctx.agora)
        if perdidos:
            self._diario("perda", ctx.pessoa.id, f"perdeu {perdidos:g} de {remedio.nome}", remedio=remedio.nome)
        proj = rem.projecao(self.estado, remedio, ctx.agora)
        unidade = remedio.unidade or "comprimido"
        texto = ("Poxa, acontece! " if perdidos else "") + \
            f"Anotado ✅ Agora são {rem.fmt_unidades(unidades, unidade)} de {remedio.nome}."
        if proj and proj.falta_em is not None:
            ultimo = rem.ultimo_dia(proj)
            if ultimo and proj.dias_ate_acabar > self.config.dias_aviso_estoque:
                texto += f" Dá com folga até {fmt_data(ultimo, ctx.agora.date())}."
            else:
                texto += f" {rem.texto_projecao(proj, ctx.agora.date())}"
        elif proj:
            texto += f" Dá para mais de {proj.dias_ate_acabar} dias."
        ctx.novos.append(texto)
        ctx.bastidores.append("Contagem de estoque registrada (com a reserva de segurança); a conta passa a partir "
                              "deste número.")

    def _perda_estoque(self, ctx: Contexto, it: ItemExtraido) -> None:
        """'Perdi 12 comprimidos', 'caíram 2 no chão', 'estragou um pacote de fralda'."""
        estado = self.estado
        perdidos = it.unidades or 0
        remedio = self._achar_remedio(it.remedio)
        suprimento = compras.achar_suprimento(estado, it.remedio or it.descricao) if remedio is None else None
        if suprimento is not None:
            sobra = suprimento.estimado(ctx.agora) or 0
            compras.registrar_contagem_suprimento(suprimento, max(0.0, sobra - perdidos), ctx.agora)
            self._diario("perda", ctx.pessoa.id, f"perdeu {perdidos:g} {suprimento.unidade}(s)")
            conta = compras.projecao_suprimento(suprimento, ctx.agora, estado.reserva_dias_suprimento)
            ctx.novos.append(f"Poxa, acontece! Descontei {perdidos:g}. "
                             f"{compras.texto_suprimento(suprimento, conta, ctx.agora.date())}")
            return
        if remedio is None:
            remedio, como = self._descobrir_remedio(None, perdidos)
            if remedio is None:
                self._perguntar_qual_remedio(ctx, {"perdidos": perdidos})
                return
            ctx.inicio.append(f"Entendi que é {'a' if remedio.nome.endswith('a') else 'o'} {remedio.nome} ({como}). "
                              f"Se for outro, me avisa.")
        if not perdidos or remedio.estoque is None:
            ctx.novos.append(f"Quantos comprimidos de {remedio.nome} sobraram em casa? Me diga que eu refaço a conta.")
            return
        self._registrar_contagem(ctx, remedio, max(0.0, remedio.estoque - perdidos), perdidos)

    def _descobrir_remedio(self, unidades: Optional[float], perdidos: Optional[float]):
        """Quando a pessoa não diz o nome: se a conta só bate com um remédio (tinha 62, perdeu 12, ficou 50), é ele;
        se não, o remédio da última compra das últimas 3 horas. Devolve (remédio, como deduziu)."""
        estado = self.estado
        agora = estado.agora()
        if unidades is not None and perdidos:
            bate = [r for r in estado.familia.remedios if r.estoque is not None and abs(r.estoque - perdidos - unidades) <= 1]
            if len(bate) == 1:
                return bate[0], f"a conta bate: {bate[0].estoque:g} − {perdidos:g} = {unidades:g}"
        recente = [c for c in estado.compras if (agora - c.quando) <= timedelta(hours=3)]
        if recente:
            r = self._achar_remedio(recente[-1].remedio)
            if r is not None:
                return r, "foi o último comprado"
        com_estoque = [r for r in estado.familia.remedios if r.estoque is not None]
        if len(com_estoque) == 1:
            return com_estoque[0], "é o único com estoque cadastrado"
        return None, ""

    def _perguntar_qual_remedio(self, ctx: Contexto, dados: dict) -> None:
        opcoes = "\n".join(f"{i}. {r.nome} ({r.para_que})" for i, r in enumerate(self.estado.familia.remedios, start=1))
        pergunta = f"De qual remédio? É só responder o número ou o nome:\n{opcoes}"
        self.estado.pendencias = [p for p in self.estado.pendencias
                                  if not (p.para == ctx.pessoa.id and p.tipo == "qual_remedio")]
        self._pendencia("qual_remedio", ctx.pessoa.id, pergunta, dados=dados)
        ctx.novos.append(pergunta)

    def _responder_qual_remedio(self, pessoa: Pessoa, texto: str, b: list[str]) -> Optional[list[Mensagem]]:
        """Resposta à pergunta "de qual remédio?": número da lista ou nome (mesmo escrito diferente)."""
        estado = self.estado
        pend = next((p for p in estado.pendencias_de(pessoa.id) if p.tipo == "qual_remedio"), None)
        if pend is None:
            return None
        t = normalizar(texto)
        remedio = None
        numero = re.fullmatch(r"\D*(\d)\D*", t) if len(t) <= 12 else None
        if numero and 1 <= int(numero.group(1)) <= len(estado.familia.remedios):
            remedio = estado.familia.remedios[int(numero.group(1)) - 1]
        else:
            remedio = self._achar_remedio(texto) if len(t.split()) <= 4 else None
        if remedio is None:
            return None
        estado.remover_pendencia(pend.id)
        ctx = Contexto(pessoa, estado.agora(), b, texto=texto)
        perdidos = pend.dados.get("perdidos")
        unidades = pend.dados.get("unidades")
        if unidades is None and perdidos and remedio.estoque is not None:
            unidades = max(0.0, remedio.estoque - perdidos)
        if unidades is None:
            ctx.novos.append(f"Quantos comprimidos de {remedio.nome} tem em casa agora?")
        else:
            self._registrar_contagem(ctx, remedio, float(unidades), perdidos)
        b.append(f"Resposta à pergunta 'qual remédio': {remedio.nome} (o Python entendeu sem chamar a IA).")
        return self._bolhas(pessoa.id, ctx.bolhas(), b) + ctx.outras

    # --- conversa e bem-estar ------------------------------------------------
    def _bem_estar(self, ctx: Contexto, it: ItemExtraido) -> None:
        estado = self.estado
        idoso = estado.idoso
        humor = it.humor or "outro"
        descricao = (it.descricao or humor).strip().rstrip(".")
        feminino = idoso.artigo != "o"
        frases = {"bem": "disse que está bem", "cansada": f"disse que está {'cansada' if feminino else 'cansado'}",
                  "triste": "disse que está triste", "sozinha": f"disse que está se sentindo {'sozinha' if feminino else 'sozinho'}",
                  "com_medo": "disse que está com medo", "com_dor": f"disse que está com dor ({descricao})"}
        nome = idoso.nome
        trat = self._tratamento()
        if ctx.pessoa.id != idoso.id:
            t = normalizar(ctx.texto)
            de_si = (re.search(r"\b(?:estou|to|ando|me sinto|me sentindo|tou)\b", t)
                     and not re.search(r"\b(?:ela|ele|mae|pai|vo|vovo|dona|seu)\b", t))
            if de_si:   # quem cuida falando de si: acolhe e oferece ajuda (não vai para o diário da pessoa idosa)
                if humor in ("cansada", "triste", "com_medo", "sozinha", "outro"):
                    ctx.novos.append(f"Poxa, {ctx.pessoa.nome}, cuidar de alguém cansa mesmo 💛 Se eu puder tirar "
                                     f"alguma tarefa das suas costas (lembrar, pedir ajuda para a família, organizar "
                                     f"compras), é só me falar.")
                else:
                    ctx.novos.append(f"Que bom, {ctx.pessoa.nome}! 😊")
                return
            self._diario("bem_estar", ctx.pessoa.id, frases.get(humor, descricao))
            ctx.novos.append(f"Obrigado por me contar 💛 Anotei no diário: {descricao[:1].lower() + descricao[1:]}.")
            return
        self._diario("bem_estar", ctx.pessoa.id, frases.get(humor, descricao))
        if humor in ("triste", "sozinha", "com_medo"):
            sentimento = {"triste": "triste", "sozinha": "sozinha" if feminino else "sozinho",
                          "com_medo": "com medo"}[humor]
            rede_pessoas = [p for p in estado.familia.pessoas if p.papel in ("responsavel", "rede")]
            if self._uma_vez_hoje(f"bem_estar:{humor}"):
                aviso = (f"💛 {primeira_maiuscula(idoso.com_artigo)} comentou que está se sentindo {sentimento} hoje. "
                         f"Um áudio ou uma ligação rápida pode alegrar o dia {pronome(idoso) == 'ela' and 'dela' or 'dele'}.")
                for p in rede_pessoas:
                    ctx.outras.append(self._msg("laco", p.id, aviso, tipo="aviso",
                                                bastidores=["Bem-estar: a pessoa idosa mostrou tristeza ou solidão. "
                                                            "O Laço chama a família (uma vez por dia), não tenta "
                                                            "substituir ninguém."]))
                recado = f"Já mandei um recadinho para {juntar([p.nome for p in rede_pessoas])} 💛"
            else:
                recado = "Seu recadinho para a família já foi hoje 💛"
            if humor == "com_medo":
                ctx.novos.append(f"Ah, {nome}, estou aqui com {trat}. {recado}")
                ctx.sugestoes.append(f"Quer me contar do que {trat} está com medo? Às vezes falar já alivia um pouco.")
            else:
                acolher = variacoes.escolher(estado, f"acolher:{humor}", variacoes.ACOLHER[humor], nome=nome, trat=trat,
                                             s=sentimento)
                ctx.novos.append(f"{acolher} {recado}")
                ctx.sugestoes.append(variacoes.puxar_conversa(estado, trat, ctx.agora, feminino))
        elif humor == "com_dor":
            ctx.novos.append(f"Sinto muito, {nome} 💛 Já avisei {estado.responsavel.com_artigo}. "
                             f"Se a dor for forte ou no peito, ligue 192.")
            self._avisar_responsavel(ctx, f"🤕 {primeira_maiuscula(idoso.com_artigo)} disse que está com dor: {descricao}.")
            ctx.pode_reescrever = False
        elif humor == "bem":
            ctx.novos.append(variacoes.escolher(estado, "bem", variacoes.BEM, nome=nome))
        elif humor == "cansada":
            ctx.novos.append(ficha.no_genero(variacoes.escolher(estado, "cansada", variacoes.CANSADA, nome=nome), idoso)
                             + " Se o cansaço for diferente do normal, me conta.")
        else:
            ctx.novos.append(f"Obrigado por me contar, {nome} 💛 Anotei aqui.")

    def _saudade(self, ctx: Contexto, quem_texto: str) -> None:
        """'Estou com saudade do meu neto': manda o recado de verdade para a pessoa (se ela está no Laço) ou pede para
        a responsável avisar (se não está). O Laço nunca promete um aviso que não mandou."""
        estado = self.estado
        idoso = estado.idoso
        alvo_txt = re.sub(r"^(?:o|a|os|as|meu|minha|meus|minhas)\s+", "", normalizar(quem_texto)).strip()
        if not alvo_txt:
            return
        palavra = alvo_txt.split()[0]

        def combina(p: Pessoa) -> bool:
            if normalizar(p.nome).split()[0] == palavra:
                return True
            parentesco = normalizar(p.parentesco or "")
            return bool(parentesco) and parentesco.rstrip("s")[:-1] == palavra.rstrip("s")[:-1] and len(palavra) > 3

        alvo = next((p for p in estado.familia.pessoas if p.id != idoso.id and combina(p)), None)
        trat = self._tratamento()
        saudade = "saudade" in normalizar(ctx.texto)
        abertura = ("Que coisa boa sentir saudade de quem a gente ama 💛" if saudade else "Claro! 💛")
        parentes = {"neto", "neta", "netos", "netas", "filho", "filha", "filhos", "filhas", "irmao", "irma", "sobrinho",
                    "sobrinha", "bisneto", "bisneta", "amiga", "amigo", "comadre", "compadre", "nora", "genro", "prima",
                    "primo"}
        feminino = palavra.endswith("a")
        if palavra in parentes:
            para_ela = f"{'sua' if feminino else 'seu'} {quem_texto.split()[-1]}"
            para_familia = f"{'da' if feminino else 'do'} {quem_texto.split()[-1]} {'dela' if idoso.artigo == 'a' else 'dele'}"
        else:
            nome = quem_texto.split()[-1].capitalize()
            para_ela = f"{'a' if feminino else 'o'} {nome}"
            para_familia = f"{'da' if feminino else 'do'} {nome}"
        if not self._uma_vez_hoje(f"saudade:{alvo.id if alvo else palavra}"):
            ctx.novos.append(f"O recado já foi hoje, {idoso.nome} 💛")
            ctx.sugestoes.append(f"Enquanto isso, me conta uma lembrança boa com {alvo.com_artigo if alvo else para_ela}?")
            return
        if alvo is not None:
            ctx.outras.append(self._msg("laco", alvo.id, ficha.no_genero(
                f"💛 {idoso.nome} me disse que {'está com saudade de você' if saudade else 'quer falar com você'}. "
                f"Que tal ligar ou mandar um áudio para ela hoje? "
                f"Cinco minutinhos já alegram o dia dela.", idoso), tipo="aviso",
                bastidores=["Saudade: o Laço mandou o recado de verdade para a pessoa da rede."]))
            ctx.novos.append(f"{abertura} Já mandei um recado para {alvo.com_artigo} ligar para {trat}.")
            ctx.sugestoes.append(f"Enquanto isso, me conta: o que {trat} mais gosta de fazer com {alvo.com_artigo}?")
            ctx.bastidores.append(f"Recado de saudade enviado para {alvo.nome}.")
            return
        responsavel = estado.responsavel
        ctx.outras.append(self._msg("laco", responsavel.id, ficha.no_genero(
            f"💛 {idoso.nome} me disse que está com saudade {para_familia}. Essa pessoa ainda não está no Laço: você "
            f"consegue avisar ou combinar uma ligação? (Se quiser, dá para cadastrar no Laço.)", idoso), tipo="aviso",
            bastidores=["Saudade de alguém que não está no Laço: o recado vai para a responsável passar adiante."]))
        ctx.novos.append(f"{abertura} {primeira_maiuscula(para_ela)} ainda não está aqui no Laço, então pedi para "
                         f"{responsavel.com_artigo} {'avisar' if saudade else 'combinar uma ligação'}.")
        ctx.sugestoes.append(f"Me conta uma lembrança boa com {para_ela}?")
        ctx.bastidores.append(f"Recado de saudade ({quem_texto}) passado para {responsavel.nome}.")

    def _memoria(self, ctx: Contexto, extracao: ExtracaoIA) -> None:
        """Memória: guarda do que a pessoa idosa gosta (contado por ela ou pela família), para o Laço puxar assunto e
        conhecer melhor, sem depender só da conversa de agora. Não é dado de saúde: é o jeito dela."""
        idoso = self.estado.idoso
        novos = []
        for gosto in extracao.gostos[:3]:
            gosto = " ".join(str(gosto).split()).strip(" .,;!?")[:60]
            if len(gosto) < 3 or any(normalizar(gosto) in normalizar(g) or normalizar(g) in normalizar(gosto)
                                     for g in idoso.gostos):
                continue
            idoso.gostos.append(gosto)
            novos.append(gosto)
        idoso.gostos = idoso.gostos[-8:]
        if novos:
            ctx.bastidores.append(f"Memória: guardei que {idoso.nome} gosta de {juntar(novos)}. O Laço usa isso para "
                                  f"puxar assunto nos próximos dias (não é dado de saúde).")

    def _dica_farmacia_popular(self, remedios: list[str], suprimentos: list[str] = ()) -> str:
        """A dica do Farmácia Popular só com o que está na lista oficial (remédios da família e fralda para 60+)."""
        gratis = farmacia_popular.cobertos(remedios)
        fralda = any(farmacia_popular.fralda_coberta(s, self.estado.familia.saude.idade) for s in suprimentos)
        return farmacia_popular.dica(gratis, fralda)

    def _uma_vez_hoje(self, chave: str) -> bool:
        """Para não repetir o mesmo aviso no mesmo dia."""
        nome = f"{self.estado.hoje()}:{chave}"
        if nome in self.estado.eventos:
            return False
        self.estado.eventos[nome] = self.estado.agora().isoformat()
        return True

    def _recusa(self, ctx: Contexto, it: ItemExtraido) -> None:
        """'Não quero tomar água', 'não quero comer': acolhe sem brigar, oferece outro jeito e avisa quem cuida."""
        estado = self.estado
        idoso = estado.idoso
        t = normalizar(it.descricao or ctx.texto)
        nome = idoso.nome
        calor = self._calor_hoje(ctx.agora)
        diabetes = ficha.tem(estado.familia.saude.condicoes, "diabet")
        quem_cuida = rem.cuidadora_de_plantao(estado, ctx.agora) or estado.responsavel
        self._diario("recusa", ctx.pessoa.id, f"não quis {it.descricao or 'algo'}".strip())
        if re.search(r"agua|beber|liquido|hidrat", t):
            bebidas = ("chá gelado sem açúcar, água com limão" if diabetes else "suco, chá gelado, água de coco")
            if ctx.pessoa.id == idoso.id:
                ctx.novos.append(f"Tudo bem, {nome}, ninguém vai obrigar 😊 Mas "
                                 + ("com esse calor " if calor is not None else "")
                                 + "a água faz muita falta, e com a idade a gente sente menos sede.")
                ctx.novos.append(f"Que tal só uns golinhos agora? Ou de outro jeito: {bebidas}, uma gelatina ou uma "
                                 f"fruta bem suculenta 💧")
            if self._uma_vez_hoje("recusa:agua") and quem_cuida.id != ctx.pessoa.id:
                ctx.outras.append(self._msg(
                    "laco", quem_cuida.id,
                    f"💧 {primeira_maiuscula(idoso.com_artigo)} disse que não quer beber água agora"
                    + (f" (hoje a sensação chega a {round(calor)} °C)" if calor is not None else "")
                    + f". Vale oferecer de outro jeito: {bebidas}, gelatina ou fruta com bastante água.",
                    tipo="aviso", bastidores=["Recusa de água: risco de desidratação na pessoa idosa. Aviso gentil "
                                              "para quem cuida (uma vez por dia)."]))
        elif re.search(r"comer|comida|almoc|jant|cafe|lanche|fome", t):
            if ctx.pessoa.id == idoso.id:
                ctx.novos.append(f"Tudo bem não ter fome agora, {nome}. Mas tente comer um pouquinho daqui a pouco, "
                                 f"tá? Nem que seja uma fruta ou um caldo 🍲")
            if self._uma_vez_hoje("recusa:comida") and quem_cuida.id != ctx.pessoa.id:
                ctx.outras.append(self._msg(
                    "laco", quem_cuida.id,
                    f"🍽️ {primeira_maiuscula(idoso.com_artigo)} disse que não quer comer agora. Ofereça algo leve "
                    f"mais tarde" + (ficha.no_genero(" (ela usa remédio para diabetes: refeições no horário ajudam)",
                                                     idoso) if diabetes else "")
                    + ". Se continuar sem apetite, vale falar com o médico.",
                    tipo="aviso", bastidores=["Recusa de comida: aviso gentil para quem cuida (uma vez por dia)."]))
        elif re.search(r"remedio|comprimido|capsula|tomar", t):
            if ctx.pessoa.id == idoso.id:
                ctx.novos.append(f"Entendo, {nome}. Posso perguntar o porquê? Se o remédio estiver incomodando, "
                                 f"dá para conversar com o médico sobre isso 💛")
            self._avisar_responsavel(ctx, f"💊 {primeira_maiuscula(idoso.com_artigo)} disse que não quer tomar o "
                                          f"remédio. Converse com calma; se continuar, fale com o médico. Não mude a dose "
                                          f"por conta própria.")
            ctx.pode_reescrever = False
        elif ctx.pessoa.id == idoso.id:
            ctx.novos.append(f"Tudo bem, {nome}, a gente tenta mais tarde 😊")

    def fato_do_dia(self, dia) -> str:
        """Uma frase sobre o dia da pessoa idosa, para o recado de carinho."""
        registros = [r for r in self.estado.diario if r.quando.date() == dia and r.tipo in ("bem_estar", "relato")]
        if not registros:
            return ""
        ultimo = registros[-1].texto.rstrip(".")
        return f"Hoje {pronome(self.estado.idoso)} me contou: {ultimo[:1].lower() + ultimo[1:]} 😊"

    # --- ficha de saúde: uma pergunta por vez, numa conversa ----------------------
    def _perguntar(self, pessoa_id: str, pid: str) -> None:
        """Guarda qual pergunta da ficha está esperando resposta (a nova substitui a antiga)."""
        self.estado.pendencias = [p for p in self.estado.pendencias
                                  if not (p.para == pessoa_id and p.tipo in ("ficha_saude", "triagem_atividade"))]
        self._pendencia("ficha_saude", pessoa_id, ficha.texto_pergunta(pid, self.estado), dados={"pergunta": pid})

    def bolhas_ficha(self, pessoa: Pessoa, pedido: bool = False) -> list[str]:
        """As bolhas para começar ou continuar a ficha (e já deixa a próxima pergunta esperando)."""
        estado = self.estado
        perfil = estado.familia.saude
        pid = ficha.proxima(perfil, estado.familia)
        if pid is None:
            if not pedido:
                return []
            return ["A ficha de saúde já está completa ✅ Se algo mudar, é só me contar (ex.: \"ela começou a usar "
                    "andador\").", ficha.resumo_visual(perfil, estado.idoso)]
        if not perfil.perguntas_respondidas and "ficha_inicio" not in estado.eventos:
            estado.eventos["ficha_inicio"] = estado.agora().isoformat()
            bolhas = ficha.texto_inicio(estado, pessoa)        # a apresentação vai uma vez só
        elif not perfil.perguntas_respondidas:
            bolhas = [f"Vamos lá! 😊 São {ficha.TOTAL} perguntas rápidas, uma de cada vez." if pedido else
                      f"Oi, {pessoa.nome}! 😊 Quando tiver uns minutinhos, vamos fazer a ficha de saúde "
                      f"{ficha.de_quem(estado.idoso)}? São {ficha.TOTAL} perguntas rápidas, uma de cada vez."]
        else:
            bolhas = [ficha.texto_continuar(estado)]
        self._perguntar(pessoa.id, pid)
        return bolhas + [ficha.texto_pergunta(pid, estado)]

    def pedir_ficha(self, pessoa_id: Optional[str] = None) -> list[Mensagem]:
        """A rotina (ou um pedido) começa ou continua a ficha com a responsável."""
        estado = self.estado
        pessoa = estado.pessoa(pessoa_id) if pessoa_id else estado.responsavel
        bolhas = self.bolhas_ficha(pessoa)
        if not bolhas:
            return []
        b = ["Rotina: a ficha de saúde está incompleta. O Laço pergunta uma coisa por vez; o plano de atividade só sai "
             "depois das perguntas de movimento (regra de segurança). O Laço não diagnostica: guarda o que a família "
             "contou."]
        return self._bolhas(pessoa.id, bolhas, b, tipo="conversa")

    def _pergunta_da_ficha(self, pessoa_id: str) -> Optional[Pendencia]:
        minhas = [p for p in self.estado.pendencias_de(pessoa_id) if p.tipo in ("ficha_saude", "triagem_atividade")]
        return max(minhas, key=lambda x: x.criada_em) if minhas else None

    def _ficha_rapida(self, pessoa: Pessoa, texto: str, b: list[str]) -> Optional[list[Mensagem]]:
        """Resposta curta à pergunta da ficha ('sim', 'não', 'não sei', 'nenhuma', o número da casa):
        o Python resolve sozinho, sem gastar a IA."""
        pend = self._pergunta_da_ficha(pessoa.id)
        if pend is None or pend.tipo != "ficha_saude":
            return None
        estado = self.estado
        if any(p.criada_em > pend.criada_em for p in estado.pendencias_de(pessoa.id) if p.id != pend.id):
            return None  # a pergunta mais recente é outra: a resposta curta é para ela
        pid = pend.dados.get("pergunta")
        ctx = Contexto(pessoa, estado.agora(), b, texto=texto)
        if pid == ficha.ENDERECO and pend.dados.get("etapa") == "referencia":
            if len(texto.split()) > 20:
                return None
            if not re.search(r"^(?:nao|nada|nenhum|sem)\b", normalizar(texto)):
                estado.familia.referencia = texto.strip().rstrip(".")[:160]
                ctx.novos.append(f"Anotado ✅ Coloquei na ficha do SAMU: {estado.familia.referencia}.")
            else:
                ctx.novos.append("Tudo bem! O link do mapa na ficha ajuda a achar a casa 🗺️")
            ficha.marcar(estado.familia.saude, ficha.ENDERECO)
            self._seguir_ficha(ctx, pend, pid, [])
            return self._bolhas(pessoa.id, ctx.bolhas(), b, tipo="conversa") + ctx.outras
        if pid == ficha.ENDERECO:
            lido = ficha.ler_numero_casa(texto) if ficha.parece_numero_casa(texto) else None
            if lido is None:
                return None
            estado.familia.numero, complemento = lido
            if complemento:
                estado.familia.complemento = complemento[:120]
            b.append(f"Número da casa guardado pelo Python: {estado.familia.numero}"
                     + (f" ({estado.familia.complemento})" if estado.familia.complemento else "") + ".")
            if estado.familia.numero == "s/n" and not estado.familia.referencia:
                estado.remover_pendencia(pend.id)
                pergunta = ("Como não tem número, um ponto de referência ajuda muito o SAMU a achar a casa (ex.: casa "
                            "azul ao lado da padaria). Qual é?")
                self._pendencia("ficha_saude", pessoa.id, pergunta, dados={"pergunta": ficha.ENDERECO,
                                                                            "etapa": "referencia"})
                ctx.novos.append(f"Anotado ✅ {emergencia.endereco_completo(estado)}.")
                ctx.novos.append(pergunta)
                return self._bolhas(pessoa.id, ctx.bolhas(), b, tipo="conversa") + ctx.outras
            ficha.marcar(estado.familia.saude, ficha.ENDERECO)
            ctx.novos.append(f"Anotado ✅ {emergencia.endereco_completo(estado)}. Agora a ficha do SAMU tem o endereço "
                             f"completo 🏠")
            self._seguir_ficha(ctx, pend, pid, [])
            return self._bolhas(pessoa.id, ctx.bolhas(), b, tipo="conversa") + ctx.outras
        campos = ficha.resposta_curta(pid, texto)
        nao_sabe = campos is None and ficha.nao_sabe(texto)
        if campos is None and not nao_sabe:
            return None
        b.append(f"Resposta curta da ficha ({pid}): o Python entendeu sozinho, sem chamar a IA.")
        perfil = estado.familia.saude
        triagem_antes = (perfil.liberacao_atividade, perfil.mobilidade, perfil.quedas_no_ano)
        if nao_sabe:
            perfil.observacoes.append(f"{ficha.POR_ID[pid].texto.split('?')[0]}? A família não sabe.")
            ficha.marcar(perfil, pid)
            ctx.novos.append("Sem problema! Anotei que vocês não sabem 📝 Se descobrir depois, é só me contar.")
        else:
            mudou = ficha.aplicar(perfil, InfoSaude(**campos))
            ficha.marcar(perfil, pid)
            ctx.novos.append(ficha.reacao(pid, perfil, ficha.descrever(perfil, mudou, estado.idoso), estado.contador,
                                          estado.idoso))
            self._seguir_ficha(ctx, pend, pid, mudou)
            self._depois_da_triagem(ctx, triagem_antes)
            return self._bolhas(pessoa.id, ctx.bolhas(), b, tipo="conversa") + ctx.outras
        self._seguir_ficha(ctx, pend, pid, [])
        self._depois_da_triagem(ctx, triagem_antes)
        return self._bolhas(pessoa.id, ctx.bolhas(), b, tipo="conversa") + ctx.outras

    def _ficha(self, ctx: Contexto, extracao: ExtracaoIA) -> None:
        """Respostas da ficha de saúde (vindas da IA): o Python guarda, reage e já faz a próxima pergunta."""
        estado = self.estado
        perfil = estado.familia.saude
        idoso = estado.idoso
        pend = self._pergunta_da_ficha(ctx.pessoa.id)
        pid = pend.dados.get("pergunta") if pend is not None else None
        citou = pend is not None and any(r.pendencia_id == pend.id for r in extracao.respostas_pendencias)
        if extracao.saude is None and not citou and pend is None:
            return
        info = extracao.saude or InfoSaude()
        # Sintoma do dia (tosse, febre, dor) não é diagnóstico: não entra em "condicoes"
        sintomas = [normalizar(it.descricao) for it in extracao.itens if it.tipo == "sintoma" and it.descricao]
        if sintomas and info.condicoes:
            info.condicoes = [c for c in info.condicoes
                              if not any(normalizar(c) in s or s in normalizar(c) for s in sintomas)]
        # A mensagem é sobre outra coisa (consulta, remédio, outra pergunta)? O que veio de saúde foi dito de
        # passagem: entra na ficha, mas a pergunta que está esperando continua esperando.
        outros_itens = list(extracao.itens)    # qualquer outro assunto (consulta, humor, sintoma...) não é resposta
        outras_respostas = [r for r in extracao.respostas_pendencias if pend is None or r.pendencia_id != pend.id]
        outro_assunto = bool(outros_itens or outras_respostas or extracao.pediu_farmacias or extracao.pediu_emergencia
                             or extracao.pediu_clima or extracao.pediu_resumo or extracao.pediu_compras)
        if extracao.saude is None and not citou and outro_assunto:
            return
        completa_antes = perfil.ficha_completa
        triagem_antes = (perfil.liberacao_atividade, perfil.mobilidade, perfil.quedas_no_ano)
        mudou = ficha.aplicar(perfil, info)
        # só conta como resposta da pergunta se a mensagem trouxe algo da ficha (ou a IA citou a pergunta):
        # "oi, tudo bem?" ou "estou me sentindo sozinha" não podem pular uma pergunta da ficha
        p_atual = ficha.POR_ID.get(pid) if pid else None
        negou = bool(p_atual and (ficha.so_nao(ctx.texto) or (p_atual.nega and re.search(p_atual.nega, normalizar(ctx.texto)))))
        trouxe = extracao.saude is not None or citou or negou
        respondeu = pid if (pid and pid != ficha.ENDERECO and trouxe and not (outro_assunto and not citou)) else None
        if respondeu:
            p = ficha.POR_ID[respondeu]
            preencheu = any(c in mudou for c in p.campos)
            if not preencheu and not ficha.so_nao(ctx.texto) and not (p.nega and re.search(p.nega, normalizar(ctx.texto))):
                # nada coube num campo: guardo a resposta do jeito que veio, para não perder nada
                perfil.observacoes.append(f"{p.texto.split('?')[0]}? {ctx.texto.strip()[:160]}")
                mudou.append("observacoes")
            ficha.marcar(perfil, respondeu)
        ficha.marcar_pelo_que_ja_sabe(perfil, ctx.texto)
        if mudou:
            ctx.bastidores.append(f"Ficha de saúde atualizada pelo Python ({', '.join(mudou)}). O Laço guarda o que a "
                                  f"família contou; não faz diagnóstico.")
        frases = ficha.descrever(perfil, [m for m in mudou if m != "observacoes"], idoso)
        if respondeu:
            ctx.novos.append(ficha.reacao(respondeu, perfil, frases, estado.contador, idoso))
            ctx.pode_reescrever = False
        elif frases:
            ctx.novos.append(f"Anotei na ficha de saúde: {'; '.join(frases)}.")
        if respondeu:
            self._seguir_ficha(ctx, pend, respondeu, mudou)
        elif pend is not None and pid in perfil.perguntas_respondidas:
            self._seguir_ficha(ctx, pend, pid, mudou)
        if perfil.ficha_completa and not completa_antes and not respondeu:
            self._ficha_completa(ctx)
        if pend is not None and not respondeu and not trouxe and not pend.dados.get("lembrada") \
                and pend in self.estado.pendencias:
            pend.dados["lembrada"] = True     # lembra uma vez só, com jeito, sem insistir
            ctx.lembrete = f"Ah, e quando puder, me responde a pergunta da ficha: {pend.pergunta}"
        self._depois_da_triagem(ctx, triagem_antes)

    def _depois_da_triagem(self, ctx: Contexto, triagem_antes: tuple) -> None:
        estado = self.estado
        perfil = estado.familia.saude
        triagem_mudou = (perfil.liberacao_atividade, perfil.mobilidade, perfil.quedas_no_ano) != triagem_antes
        if ctx.plano_feito or not (perfil.triagem_completa and (triagem_mudou or estado.plano_atividade is None)):
            return
        pediu = estado.eventos.pop("plano_pedido", None)      # a família pediu o plano: sai na hora
        if ficha.proxima(perfil, estado.familia) is not None and estado.plano_atividade is None and not pediu:
            # no meio da ficha: o plano sai no final, junto com o resumo (sem textão no meio das perguntas)
            if self._uma_vez_hoje("plano_no_fim_da_ficha"):
                ctx.novos.append("💪 Com essas respostas já dá para montar o plano de movimento: te mando no final "
                                 "da ficha.")
            return
        self._criar_plano(ctx)

    def _seguir_ficha(self, ctx: Contexto, pend: Optional[Pendencia], pid: Optional[str], mudou: list[str]) -> None:
        """Depois de uma resposta: a próxima pergunta, ou a ficha completa."""
        estado = self.estado
        perfil = estado.familia.saude
        if pend is not None:
            estado.remover_pendencia(pend.id)
        proxima = ficha.proxima(perfil, estado.familia)
        if proxima is not None:
            self._perguntar(ctx.pessoa.id, proxima)
            ctx.extras.append(ficha.texto_pergunta(proxima, estado))
        else:
            self._ficha_completa(ctx)
        ctx.pode_reescrever = False

    def _ficha_completa(self, ctx: Contexto) -> None:
        estado = self.estado
        estado.pendencias = [x for x in estado.pendencias if x.tipo not in ("ficha_saude", "triagem_atividade")]
        if any("Ficha completa" in e for e in ctx.extras):
            return
        ctx.extras.append(f"Pronto, ficha completa! 🎉 Obrigado pela paciência, {ctx.pessoa.nome}.")
        ctx.extras.append(ficha.resumo_visual(estado.familia.saude, estado.idoso))
        if estado.familia.saude.triagem_completa and estado.plano_atividade is None:
            ctx.extras.append("E aqui está o plano de movimento da semana, como prometido 💪")
            self._criar_plano(ctx)
        cuidadoras = [c for c in estado.pessoas_com_papel("cuidador") if c.id != ctx.pessoa.id]
        if cuidadoras:
            ctx.extras.append(f"Já passei para {juntar([c.com_artigo for c in cuidadoras])} os cuidados mais "
                              f"importantes do dia a dia 💛")
        ctx.pode_reescrever = False
        self._ficha_para_quem_cuida(ctx)

    def _ficha_para_quem_cuida(self, ctx: Contexto) -> None:
        estado = self.estado
        pontos = [p for p in ficha.pontos_de_atencao(estado.familia.saude, estado.idoso)][:6]
        texto = (f"💛 A ficha de saúde {ficha.de_quem(estado.idoso)} está completa. O que muda no dia a dia:\n"
                 + "\n".join(f"• {p}" for p in pontos))
        for c in estado.pessoas_com_papel("cuidador"):
            if c.id != ctx.pessoa.id:
                ctx.outras.append(self._msg("laco", c.id, texto, tipo="aviso",
                                            bastidores=["Pontos de atenção montados pelo Python a partir da ficha."]))

    def _criar_plano(self, ctx: Contexto) -> None:
        estado = self.estado
        plano = atividade.montar_plano(estado.familia.saude, ctx.agora, atividade.horario_do_plano(estado.plano_atividade))
        if plano is None:
            return
        estado.plano_atividade = plano
        ctx.plano_feito = True
        ctx.extras.append(atividade.texto_plano(plano, estado.idoso.nome))
        ctx.pode_reescrever = False
        ctx.bastidores.append(f"Plano {plano.nivel} montado pelo Python a partir da triagem "
                              f"({atividade.minutos_semana(plano)} min na semana).")
        if plano.nivel == "leve":
            proxima = estado.proxima_consulta()
            if proxima:
                if atividade.PERGUNTA_CONSULTA not in proxima.duvidas:
                    proxima.duvidas.append(atividade.PERGUNTA_CONSULTA)
            else:
                estado.itens.append(Item(id=estado.novo_id("i"), tipo="duvida_medica",
                                         descricao=atividade.PERGUNTA_CONSULTA, criado_por=ctx.pessoa.id,
                                         criado_em=ctx.agora, status="confirmado"))
            ctx.extras.append("Como o médico ainda não liberou, anotei a pergunta para a próxima consulta 📝 Depois da "
                              "liberação, me conte que eu monto um plano mais completo.")
        cuidadora = next(iter(estado.pessoas_com_papel("cuidador")), None)
        if cuidadora:
            ctx.outras.append(self._msg("laco", cuidadora.id, atividade.texto_plano(plano, estado.idoso.nome),
                                        tipo="aviso", bastidores=["Plano compartilhado com a cuidadora."]))
        self._combinar_horario_atividade(ctx)

    # --- atividade física: um horário combinado com todos, lembrete e "mais tarde" -----------------
    def _combinar_horario_atividade(self, ctx: Contexto) -> None:
        """Logo que o plano sai, o Laço combina o horário com a família (uma vez só)."""
        estado = self.estado
        if "atividade:horario_combinado" in estado.eventos:
            return
        quem = ctx.pessoa if ctx.pessoa.papel in ("responsavel", "rede", "cuidador") else estado.responsavel
        if any(p.tipo == "horario_atividade" for p in estado.pendencias):
            return
        pergunta = ("⏰ Que horário fica melhor para a atividade de todo dia? Sugiro 9h: depois do café e antes do "
                    "calor. Se for outro, é só me dizer (ex.: 16h).")
        self._pendencia("horario_atividade", quem.id, pergunta)
        if quem.id == ctx.pessoa.id:
            ctx.perguntas_finais.append(pergunta)
        else:
            ctx.outras.append(self._msg("laco", quem.id, pergunta, tipo="conversa",
                                        bastidores=["O plano de atividade saiu: o Laço combina o horário com a família."]))

    def definir_horario_atividade(self, ctx: Contexto, hora) -> None:
        """Muda o horário da atividade de todos os dias e avisa quem está junto (pessoa idosa e cuidadora)."""
        estado = self.estado
        plano = estado.plano_atividade
        if plano is None:
            ctx.novos.append("Ainda não temos o plano de atividade. Assim que a ficha de saúde tiver as perguntas de "
                             "movimento, eu monto e a gente combina o horário 😊")
            return
        if not (6 <= hora.hour < 19):
            ctx.novos.append("Esse horário fica muito cedo ou muito tarde para se exercitar 😅 Que tal entre 6h e 19h?")
            return
        hhmm = f"{hora.hour:02d}:{hora.minute:02d}"
        for d in plano.dias:
            d.horario = hhmm
        estado.eventos["atividade:horario_combinado"] = hhmm
        estado.pendencias = [p for p in estado.pendencias if p.tipo != "horario_atividade"]
        texto_h = atividade.fmt_horario_plano(plano)
        calor = (" Em dia de calor, entre 10h e 16h, eu troco por algo dentro de casa, no fresco 🌡️"
                 if 10 <= hora.hour < 16 else "")
        ctx.novos.append(f"Combinado! ⏰ A atividade fica todo dia às {texto_h}. Eu lembro no horário e, se deixarem "
                         f"para depois, lembro de novo (sem insistir demais 😉).{calor}")
        idoso = estado.idoso
        avisar = [idoso] + [c for c in estado.pessoas_com_papel("cuidador")]
        for p in avisar:
            if p.id == ctx.pessoa.id:
                continue
            quem = "" if ctx.pessoa.id == idoso.id else f" com {ctx.pessoa.com_artigo}"
            texto = (f"⏰ {idoso.nome}, combinei{quem}: a nossa atividade fica todo dia às {texto_h} 💪 Eu lembro "
                     f"{self._tratamento()} na hora." if p.id == idoso.id else
                     f"⏰ Combinado{quem}: a atividade {ficha.de_quem(idoso)} fica todo dia às {texto_h}. Nos seus "
                     f"dias de trabalho, fique por perto nesse horário.")
            ctx.outras.append(self._msg("laco", p.id, texto, tipo="aviso",
                                        bastidores=["Horário da atividade combinado: vale para os lembretes de todos."]))
        ctx.bastidores.append(f"Horário da atividade física: {hhmm} (todos os dias). A agenda e os lembretes mudaram.")

    def _responder_horario_atividade(self, pessoa: Pessoa, texto: str, b: list[str]) -> Optional[list[Mensagem]]:
        estado = self.estado
        pend = next((p for p in estado.pendencias_de(pessoa.id) if p.tipo == "horario_atividade"), None)
        if pend is None or any(p.criada_em > pend.criada_em for p in estado.pendencias_de(pessoa.id)):
            return None
        hora = resolver_hora(texto).hora
        if hora is None and re.search(r"\b\d{1,2}\s*h\b|\b\d{1,2}:\d{2}\b", normalizar(texto)):
            m = re.search(r"\b(\d{1,2})\s*h(\d{2})?\b|\b(\d{1,2}):(\d{2})\b", normalizar(texto))
            hora = time(int(m.group(1) or m.group(3)), int(m.group(2) or m.group(4) or 0)) if m else None
        aceitou_sugestao = classificar_sim_nao(texto) is True or bool(
            re.search(r"pode ser|ta otimo|esta otimo|perfeito|esse mesmo|as 9 ta|9h ta", normalizar(texto)))
        if hora is None and aceitou_sugestao:
            hora = time(9, 0)
        if hora is None:
            return None
        ctx = Contexto(pessoa, estado.agora(), b, texto=texto)
        self.definir_horario_atividade(ctx, hora)
        b.append("Horário da atividade entendido pelo Python, sem chamar a IA.")
        return self._bolhas(pessoa.id, ctx.bolhas(), b) + ctx.outras

    def _atividade_hoje(self, chave: str) -> str:
        return f"{self.estado.hoje()}:atividade_{chave}"

    def marcar_atividade_feita(self, ctx: Contexto) -> None:
        self.estado.eventos[self._atividade_hoje("feita")] = ctx.agora.isoformat()
        self.estado.pendencias = [p for p in self.estado.pendencias if p.tipo != "atividade_hoje"]

    def _responder_atividade_hoje(self, pessoa: Pessoa, texto: str, b: list[str]) -> Optional[list[Mensagem]]:
        """Resposta ao lembrete da atividade: 'fiz', 'mais tarde' (lembra de novo) ou 'hoje não' (descansa)."""
        estado = self.estado
        pend = next((p for p in estado.pendencias_de(pessoa.id) if p.tipo == "atividade_hoje"), None)
        t = normalizar(texto)
        fala_da_atividade = bool(re.search(r"atividade|exercicio|alongamento|caminhada|caminhar|mexer|ginastica", t))
        if pend is None or (not fala_da_atividade
                            and any(p.criada_em > pend.criada_em for p in estado.pendencias_de(pessoa.id))):
            return None
        if len(t.split()) > 14:
            return None
        ctx = Contexto(pessoa, estado.agora(), b, texto=texto)
        idoso = estado.idoso
        nome = idoso.nome if pessoa.id == idoso.id else pessoa.nome
        if re.search(r"\b(?:fiz|ja fiz|terminei|fizemos|feito|consegui|acabei|fez)\b", t) and "nao" not in t.split()[:2]:
            self.marcar_atividade_feita(ctx)
            self._diario("atividade", pessoa.id, "fez a atividade do dia")
            ctx.novos.append(f"Que bom, {nome}! 💪 Anotei no diário." + (" Como a senhora se sentiu?" if
                             pessoa.id == idoso.id and idoso.artigo == "a" else ""))
        elif re.search(r"mais tarde|depois|daqui a pouco|agora nao|agora nao da|outra hora|de tarde|a tarde|"
                       r"mais pra frente|logo mais", t):
            agora = estado.agora()
            hora = resolver_hora(texto).hora
            alvo = (datetime.combine(agora.date(), hora, tzinfo=agora.tzinfo) if hora else
                    agora + timedelta(hours=2))
            alvo = alvo.replace(minute=0 if alvo.minute < 30 else 30, second=0, microsecond=0)
            if alvo <= agora:
                alvo = agora + timedelta(hours=1)
            if self._calor_hoje(agora) is not None and 10 <= alvo.hour < 16:
                alvo = alvo.replace(hour=16, minute=30)        # no calor, só depois que o sol baixa
            if alvo.hour >= 19:
                estado.eventos[self._atividade_hoje("pulada")] = agora.isoformat()
                estado.remover_pendencia(pend.id)
                ctx.novos.append(f"Tudo bem, {nome}! Hoje já vai ficar tarde, então descansa 💛 Amanhã a gente faz.")
            else:
                estado.eventos[self._atividade_hoje("adiada")] = alvo.strftime("%H:%M")
                ctx.novos.append(f"Combinado, {nome}! Te lembro às {fmt_hora(alvo.time())} 😊")
                b.append(f"Atividade adiada para {alvo:%H:%M} (o Python calcula; no calor, só depois das 16h).")
        elif re.search(r"nao quero|hoje nao|nao vou|sem vontade|nao consigo|nao da|cansad|com dor|doendo", t):
            estado.eventos[self._atividade_hoje("pulada")] = estado.agora().isoformat()
            estado.remover_pendencia(pend.id)
            self._diario("recusa", pessoa.id, "não fez a atividade do dia (descansou)")
            ctx.novos.append(f"Tudo bem, {nome}, hoje a gente descansa 💛 Amanhã tentamos de novo.")
            if re.search(r"cansad|dor|doendo", t):
                ctx.novos.append("Se o cansaço ou a dor forem diferentes do normal, me conta, tá?")
        else:
            return None
        b.append("Resposta ao lembrete da atividade: o Python entendeu sem chamar a IA.")
        return self._bolhas(pessoa.id, ctx.bolhas(), b) + ctx.outras

    def _plano_pedido(self, ctx: Contexto) -> None:
        estado = self.estado
        if estado.plano_atividade is not None:
            ctx.extras.append(atividade.texto_plano(estado.plano_atividade, estado.idoso.nome))
            ctx.pode_reescrever = False
            return
        if estado.familia.saude.triagem_completa:
            self._criar_plano(ctx)
            return
        perfil = estado.familia.saude
        pid = next(p for p in ("liberacao", "mobilidade", "quedas") if getattr(perfil, ficha.POR_ID[p].campos[0]) is None)
        estado.eventos["plano_pedido"] = ctx.agora.isoformat()
        self._perguntar(ctx.pessoa.id, pid)
        ctx.extras.append(ficha.no_genero("Antes de montar o plano, preciso saber como ela está para se mexer. "
                                          "É rapidinho, e é uma regra de segurança 💪", estado.idoso))
        ctx.extras.append(ficha.texto_pergunta(pid, estado))
        ctx.pode_reescrever = False

    # ------------------------------------------------------------------
    # dúvidas e limites
    # ------------------------------------------------------------------
    def _destino_duvida(self) -> str:
        proxima = self.estado.proxima_consulta()
        if proxima and proxima.data:
            prep = "no" if proxima.tipo == "exame" else "na"
            return f"{prep} {rotulo_item(proxima)} ({fmt_data(proxima.data, self.estado.hoje())})"
        return "na próxima consulta"

    def _limite(self, ctx: Contexto, limite, texto: str) -> None:
        destino = self._destino_duvida()
        if limite.tipo == "dose":
            pergunta = f"Quer que eu anote essa dúvida para levar {destino}?"
            dados = {"duvida": texto, "buscar_ubs": False}
        else:
            pergunta = f"Posso anotar para levar {destino} e procurar a UBS mais perto?"
            dados = {"duvida": texto, "buscar_ubs": True}
        ctx.inicio.append(f"{limite.texto} {pergunta}")
        ctx.pode_reescrever = False
        self._pendencia("oferta_anotar", ctx.pessoa.id, pergunta, dados=dados)

    def _anotar_duvida(self, ctx: Contexto, duvida: str, em_novos: bool = False) -> None:
        proxima = self.estado.proxima_consulta()
        if proxima:
            proxima.duvidas.append(duvida)
            texto = f"Anotei a dúvida para levar {self._destino_duvida()}."
        else:
            self.estado.itens.append(Item(id=self.estado.novo_id("i"), tipo="duvida_medica", descricao=duvida,
                                          criado_por=ctx.pessoa.id, criado_em=ctx.agora, status="confirmado"))
            texto = "Anotei a dúvida para levar na próxima consulta."
        (ctx.novos if em_novos else ctx.feitos).append(texto)

    # ------------------------------------------------------------------
    # pedidos diretos: farmácias, UBS, clima, resumo
    # ------------------------------------------------------------------
    def _pedidos(self, ctx: Contexto, extracao: ExtracaoIA) -> None:
        if extracao.pediu_farmacias and not ctx.ja_buscou_farmacias:
            self._farmacias(ctx)
        if extracao.pediu_servicos_saude and not ctx.ja_buscou_saude:
            self._servicos_saude(ctx)
        if extracao.pediu_emergencia and not extracao.pediu_ficha_emergencia:
            self._emergencia(ctx)
        if extracao.pediu_plano_atividade:
            self._plano_pedido(ctx)
        if extracao.pediu_semana:
            ctx.extras.append(self.texto_semana())
            ctx.pode_reescrever = False
        if extracao.pediu_clima:
            ctx.extras.append(self.texto_clima(ctx.bastidores))
        if extracao.pediu_resumo:
            ctx.extras.append(resumo_do_dia(self.estado, ctx.agora))
            ctx.pode_reescrever = False
        if extracao.pediu_compras:
            ctx.extras.append(self.texto_compras(ctx.agora))
            ctx.pode_reescrever = False
        if extracao.pediu_ficha_emergencia:
            ctx.extras.append(emergencia.ficha_visual(self.estado))
            if extracao.pediu_emergencia:
                self._emergencia(ctx)
            ctx.pode_reescrever = False
        if extracao.pediu_ficha:
            ctx.extras += self.bolhas_ficha(ctx.pessoa, pedido=True)
            ctx.pode_reescrever = False
        if extracao.quer_falar_com and ctx.pessoa.id == self.estado.idoso.id:
            self._saudade(ctx, extracao.quer_falar_com)
        if extracao.horario_atividade:
            hora = resolver_hora(extracao.horario_atividade).hora
            if hora is None:
                m = re.search(r"(\d{1,2})(?:h|:)?(\d{2})?", extracao.horario_atividade)
                hora = time(int(m.group(1)), int(m.group(2) or 0)) if m and int(m.group(1)) < 24 else None
            if hora is not None:
                self.definir_horario_atividade(ctx, hora)
        if extracao.preferencia_contato:
            self._preferencia_contato(ctx, extracao.preferencia_contato)
        if extracao.numero_casa and not self.estado.familia.numero:
            lido = ficha.ler_numero_casa(extracao.numero_casa)
            if lido:
                self.estado.familia.numero, complemento = lido
                self.estado.familia.complemento = self.estado.familia.complemento or complemento
                ficha.marcar(self.estado.familia.saude, ficha.ENDERECO)
                ctx.novos.append(f"Anotei o endereço completo: {emergencia.endereco_completo(self.estado)} 🏠")
                pend = self._pergunta_da_ficha(ctx.pessoa.id)
                if pend is not None and pend.dados.get("pergunta") == ficha.ENDERECO:
                    self._seguir_ficha(ctx, pend, ficha.ENDERECO, [])

    def _preferencia_contato(self, ctx: Contexto, modo: str) -> None:
        """'Me responde por áudio', 'prefiro texto', 'manda os dois': a pessoa escolhe e pode mudar quando quiser."""
        ctx.pessoa.contato = modo
        textos = {"voz": "Combinado! A partir de agora te respondo por áudio 🎧 Se quiser voltar para texto, é só pedir.",
                  "texto": "Combinado! A partir de agora te respondo por mensagem escrita ✍️ Se quiser áudio, é só pedir.",
                  "texto_e_voz": "Combinado! Vou mandar em texto e em áudio 🎧✍️ Dá para mudar quando quiser."}
        ctx.inicio.append(textos[modo])
        ctx.bastidores.append(f"Preferência de contato de {ctx.pessoa.nome}: {modo} (guardada no cadastro).")

    def texto_compras(self, agora: datetime) -> str:
        """'Quando temos que comprar remédio?': a situação de tudo, em ordem de urgência."""
        estado = self.estado
        hoje = agora.date()
        linhas = ["🛒 *Compras: o que acaba primeiro*"]
        itens = []
        for r in estado.familia.remedios:
            proj = rem.projecao(estado, r, agora)
            if proj is None:
                continue
            ultimo = rem.ultimo_dia(proj)
            if proj.falta_em is None:
                itens.append((99, f"✅ {r.nome}: {rem.fmt_unidades(proj.unidades, r.unidade or 'comprimido')}, "
                                  f"tranquilo por mais de {proj.dias_ate_acabar} dias"))
                continue
            compra = next((c for c in compras.pendentes(estado, agora, horizonte=365) if c.nome == r.nome), None)
            quando = compras.estrategia(estado, compra, agora).texto if compra else ""
            sinal = "🔴" if proj.dias_ate_acabar <= 1 else "🟡" if proj.dias_ate_acabar <= self.config.dias_aviso_estoque \
                else "✅"
            texto = f"{sinal} {r.nome}: {rem.fmt_unidades(proj.unidades, r.unidade or 'comprimido')}"
            texto += f", dá até {fmt_data(ultimo, hoje)}" if ultimo else ", já está na reserva"
            if sinal != "✅" and quando:
                texto += f" → {quando}"
            itens.append((proj.dias_ate_acabar, texto))
        for sup in estado.familia.suprimentos:
            conta = compras.projecao_suprimento(sup, agora, estado.reserva_dias_suprimento)
            if conta is None:
                continue
            compra = next((c for c in compras.pendentes(estado, agora, horizonte=365) if c.nome == sup.nome), None)
            quando = compras.estrategia(estado, compra, agora).texto if compra else ""
            sinal = "🔴" if conta.dias <= 1 else "🟡" if conta.dias <= self.config.dias_aviso_estoque else "✅"
            texto = f"{sinal} {sup.nome}: cerca de {compras.fmt_suprimento(sup, conta.sobra)}"
            texto += f", dá até {fmt_data(conta.ultimo_dia, hoje)}" if conta.ultimo_dia else ", já está na reserva"
            if sinal != "✅" and quando:
                texto += f" → {quando}"
            itens.append((conta.dias, texto))
        if not itens:
            return "Ainda não tenho o estoque de nada. Me conte quantos comprimidos ou fraldas tem em casa que eu faço a conta."
        linhas += [t for _, t in sorted(itens, key=lambda x: x[0])]
        linhas.append(f"A conta já guarda uma reserva de segurança ({estado.reserva_doses} doses de cada remédio e "
                      f"{estado.reserva_dias_suprimento:g} dia de fralda), caso algum caia ou o uso aumente.")
        aviso_feriado = feriados.aviso_compra(estado, hoje, hoje + timedelta(days=self.config.dias_aviso_estoque))
        if aviso_feriado:
            linhas.append(aviso_feriado)
        gratis = farmacia_popular.cobertos([r.nome for r in estado.familia.remedios])
        if gratis:
            linhas.append(f"💡 {juntar(gratis)} {'saem' if len(gratis) > 1 else 'sai'} de graça no Farmácia Popular, "
                          f"com receita e documento com CPF.")
        return "\n".join(linhas)

    def coordenadas(self, b: list[str]) -> Optional[tuple[float, float]]:
        """Coordenadas da casa do idoso (ViaCEP + Nominatim/BrasilAPI), guardadas para não repetir a consulta."""
        estado = self.estado
        cep = fmt_cep(estado.familia.cep)
        numero = numero_para_mapa(estado.familia.numero)
        if (estado.endereco and estado.endereco.get("cep") == cep and estado.endereco.get("lat") is not None
                and estado.endereco.get("geo_numero") == numero):
            return estado.endereco["lat"], estado.endereco["lon"]
        try:
            endereco = {**self.servicos.consultar_cep(cep), "geo_numero": numero}
            b.append(f"ViaCEP: CEP {cep} → {endereco.get('logradouro') or 'sem rua'}, {endereco.get('bairro')}, "
                     f"{endereco.get('cidade')}/{endereco.get('uf')}.")
            coords = self.servicos.geocodificar({**endereco, "numero": numero})
        except CepInvalido:
            b.append(f"ViaCEP: o CEP {cep} não existe.")
            return None
        except ErroAPI as erro:
            b.append(f"Não consegui localizar o endereço: {erro}")
            return None
        if coords is None:
            b.append("Não achei as coordenadas do endereço (Nominatim e BrasilAPI).")
            estado.endereco = {**endereco, "lat": None, "lon": None}
            return None
        lat, lon, fonte = coords
        antes = estado.endereco or {}
        if antes.get("lat") is not None and distancia_m(antes["lat"], antes["lon"], lat, lon) > 150:
            estado.farmacias, estado.emergencia = [], []   # o ponto da casa mudou: as distâncias guardadas não valem mais
        estado.endereco = {**endereco, "lat": lat, "lon": lon, "fonte": fonte}
        b.append(f"Coordenadas pelo {fonte}: {lat:.5f}, {lon:.5f}.")
        return lat, lon

    def _lista_locais(self, locais: list[Local], com_categoria: bool) -> str:
        return "\n".join(f"• {emergencia.descrever_local(l, com_categoria)}" for l in locais)

    def _buscar(self, ctx: Contexto, tipo: str, prioridade: Optional[str] = None) -> Optional[Busca]:
        """Busca com todas as fontes. Anota nos bastidores o caminho (o que falhou e onde achou)."""
        coords = self.coordenadas(ctx.bastidores)
        if coords is None:
            return None
        try:
            busca = self.servicos.buscar_locais(coords[0], coords[1], tipo, prioridade)
        except ErroAPI as erro:
            ctx.bastidores.append(f"Mapas fora do ar: {erro}")
            return Busca([], 0, "", [str(erro)])
        for t in busca.tentativas:
            ctx.bastidores.append(f"Tentativa sem sucesso: {t}")
        if busca.locais:
            ctx.bastidores.append(f"{NOME_TIPO.get(tipo, tipo).capitalize()} achados por {busca.fonte} (raio de "
                                  f"{busca.raio} m). O Python calculou as distâncias e escolheu {len(busca.locais)}.")
        return busca

    def _farmacias(self, ctx: Contexto) -> None:
        ctx.ja_buscou_farmacias = True
        estado = self.estado
        guardada_em = estado.farmacias_atualizadas_em
        recente = guardada_em is None or ctx.agora - guardada_em < timedelta(hours=VALIDADE_FARMACIAS_HORAS)
        if estado.farmacias and recente:
            # Os dados que já temos bastam: responde na hora, sem chamar os mapas. Só o horário é conferido agora.
            ctx.bastidores.append(f"Farmácias guardadas da última busca ({estado.farmacias_fonte or 'mapas'}); "
                                  f"sem nova consulta aos mapas. O horário de cada uma foi conferido para agora.")
            self._texto_farmacias(ctx, estado.farmacias, estado.farmacias_fonte)
            return
        if estado.farmacias:
            ctx.bastidores.append(f"Lista de farmácias com mais de {VALIDADE_FARMACIAS_HORAS} horas: consultando os "
                                  f"mapas de novo.")
        busca = self._buscar(ctx, "farmacia")
        if busca is None:
            ctx.extras.append(f"Não consegui localizar a casa {do_da(self.estado.idoso)} pelo CEP agora. "
                              f"Confira o CEP no painel e me peça de novo.")
            return
        if not busca.locais:
            if self.estado.farmacias:
                quando = (f" (lista de {fmt_data(guardada_em.date(), ctx.agora.date())})" if guardada_em else "")
                ctx.extras.append(f"Os mapas não responderam agora. Estas são as farmácias que achei antes{quando}; "
                                  "o horário de cada uma foi conferido para agora:\n"
                                  + self.texto_farmacias_agora())
            else:
                ctx.extras.append("Os mapas não responderam agora, mesmo tentando 4 fontes diferentes. Vou tentar de "
                                  "novo sozinho daqui a pouco e te aviso.")
            return
        self.estado.farmacias = busca.locais
        self.estado.farmacias_fonte = busca.fonte
        self.estado.farmacias_atualizadas_em = ctx.agora
        self._texto_farmacias(ctx, busca.locais, busca.fonte)

    def texto_farmacias_agora(self, quantos: int = 5, locais: Optional[list[Local]] = None,
                              fonte: Optional[str] = None) -> str:
        """As farmácias para AGORA, conferidas pelo horário (laco/horarios.py): 24h primeiro, depois as abertas, depois
        as de horário não confirmado. As fechadas aparecem à parte, com a hora em que abrem."""
        estado = self.estado
        locais = estado.farmacias if locais is None else locais
        fonte = (estado.farmacias_fonte if fonte is None else fonte) or ""
        agora = estado.agora()
        abertas, fechadas = farmacias_para_agora(locais, agora, quantos)
        hora = fmt_hora(agora.time().replace(second=0, microsecond=0))
        confirmadas = [f for f in abertas if f.situacao in ("24h", "aberta")]
        linhas = []
        if abertas:
            linhas.append(f"💊 Farmácias para agora ({hora}), perto {self._casa()}:")
            for i, f in enumerate(abertas):
                l = f.local
                indicada = i == 0 and f.situacao in ("24h", "aberta")
                partes = [f"{f.texto} · {fmt_distancia(l.distancia_m)}"]
                if l.telefone:
                    partes.append(f"tel. {l.telefone}")
                if l.nota is not None:
                    partes.append(f"nota {str(l.nota).replace('.', ',')}")
                linha = (f"• ⭐ {l.nome} (indicada): " if indicada else f"• {l.nome}: ") + " · ".join(partes) + (f" ({l.endereco})" if l.endereco else "")
                linhas.append(linha)
        else:
            linhas.append(f"💊 Nenhuma farmácia que eu conheço perto {self._casa()} está aberta agora ({hora}).")
        if fechadas:
            linhas.append("Fechadas agora: " + "; ".join(
                f"{f.local.nome} ({fmt_distancia(f.local.distancia_m)}, {f.texto.replace('fechada agora, ', '')})"
                for f in fechadas[:3]) + ".")
        if not confirmadas:
            linhas.append("Se precisar agora, ligue antes de sair: em muitas cidades, à noite e no domingo funciona a "
                          "farmácia de plantão.")
        casa = estado.endereco or {}
        if fonte == "Google Maps":
            linhas.append("(Horários e notas do Google Maps.)")
        elif casa.get("lat") is not None:
            linhas.append("🗺️ O horário vem do mapa colaborativo e pode estar desatualizado. Para conferir no Google "
                          f"Maps: {link_google_farmacias(casa['lat'], casa['lon'])}")
        return "\n".join(linhas)

    def _texto_farmacias(self, ctx: Contexto, locais: list[Local], fonte: str) -> None:
        ctx.extras.append(self.texto_farmacias_agora(locais=locais, fonte=fonte))
        abertas, fechadas = farmacias_para_agora(locais, self.estado.agora())
        ctx.bastidores.append(f"Python conferiu o horário de {len(locais)} farmácias ({fonte or 'mapas'}): "
                              f"{len([f for f in abertas if f.situacao in ('24h', 'aberta')])} abertas com horário "
                              f"confirmado, {len(fechadas)} fechadas agora.")
        # dado externo: o que da família sai de graça no Farmácia Popular (lista oficial);
        # sem nada na lista, vai a dica geral
        dica = self._dica_farmacia_popular([r.nome for r in self.estado.familia.remedios],
                                           [s.nome for s in self.estado.familia.suprimentos])
        ctx.extras.append(dica or f"💡 {DICA_FARMACIA_POPULAR}")
        if dica:
            ctx.bastidores.append(f"Dado externo: {farmacia_popular.FONTE}.")

    def _servicos_saude(self, ctx: Contexto) -> None:
        ctx.ja_buscou_saude = True
        busca = self._buscar(ctx, "saude")
        if busca is None:
            ctx.extras.append(f"Não consegui localizar a casa {do_da(self.estado.idoso)} pelo CEP agora.")
            return
        if not busca.locais:
            ctx.extras.append("Os mapas não responderam agora. Vou tentar de novo daqui a pouco.")
            return
        self.estado.servicos_saude = busca.locais
        ctx.extras.append(f"🏥 Serviços de saúde perto {self._casa()}:\n{self._lista_locais(busca.locais, True)}")

    def _emergencia(self, ctx: Contexto) -> None:
        prioridade = emergencia.prioridade(self.estado)
        if not self.estado.emergencia:
            busca = self._buscar(ctx, "emergencia", prioridade)
            if busca and busca.locais:
                self.estado.emergencia = busca.locais
                self.estado.emergencia_fonte = busca.fonte
        ctx.extras += emergencia.bolhas_emergencia(self.estado)
        ctx.pode_reescrever = False

    def emergencia_aqui(self, pessoa_id: str, lat: Optional[float], lon: Optional[float],
                        precisao: Optional[float] = None, locais: Optional[list[Local]] = None,
                        alertar: bool = True) -> list[Mensagem]:
        """Botão de emergência (ou localização mandada no WhatsApp): acha o pronto-socorro mais perto de ONDE A
        PESSOA ESTÁ, manda ligar 192 e avisa a família com o link do mapa. A localização não fica guardada.
        locais: a busca já feita (o servidor busca fora da trava, para não segurar a tela).
        alertar=False: só mostra os lugares (localização mandada sem contexto de emergência)."""
        estado = self.estado
        pessoa = estado.pessoa(pessoa_id)
        idoso = estado.idoso
        agora = estado.agora()
        b = ["Emergência: a localização foi usada só agora, para achar o serviço mais perto (não fica guardada)."]
        if precisao:
            b.append(f"Precisão da localização: cerca de {fmt_distancia(precisao)}.")
        if not (estado.endereco or {}).get("logradouro"):
            self.coordenadas(b)        # o endereço da casa entra completo na ficha (ViaCEP, guardado depois)
        if locais is None and lat is not None and lon is not None:
            try:
                busca = self.servicos.buscar_locais(lat, lon, "emergencia", emergencia.prioridade(estado))
                locais = busca.locais
                b.append(f"Busca perto da localização ({busca.fonte or 'mapas'}): {len(locais)} serviços.")
            except ErroAPI as erro:
                b.append(f"Não consegui buscar perto da localização: {erro}")
                locais = []
        locais = list(locais or [])[:3]
        if locais:
            completar = getattr(self.servicos, "completar_enderecos", None)
            if completar:
                try:
                    completar(locais)
                except ErroAPI as erro:
                    b.append(f"Endereços sem número: {erro}")
            titulo = "Mais perto de onde você está agora"
        else:
            locais = estado.emergencia[:3]
            titulo = ("Não consegui sua localização; estes são os mais perto da casa" if lat is None else
                      "Não achei nada perto de você agora; estes são os mais perto da casa")
        bolhas = ["🚨 Se for grave, ligue já para o SAMU: 192. O atendente orienta o que fazer até a ambulância chegar."
                  if alertar else "📍 Recebi sua localização. Se for emergência, ligue já para o SAMU: 192."]
        if locais:
            bolhas.append(f"{titulo}:\n\n" + "\n\n".join(emergencia.cartao_local(l) for l in locais))
        if alertar:
            bolhas.append(emergencia.ficha_visual(estado))
        msgs = self._bolhas(pessoa.id, bolhas, b, tipo="urgencia" if alertar else "aviso")
        if not alertar:
            return msgs
        onde = (f"https://www.google.com/maps?q={lat:.6f},{lon:.6f}" if lat is not None and lon is not None
                else "localização não disponível")
        quem = idoso.nome if pessoa.id == idoso.id else f"{pessoa.nome} (com {idoso.com_artigo})"
        aviso = (f"🚨 {quem} acionou a emergência às {fmt_hora(agora.time())}.\n📍 Onde: {onde}\n"
                 f"Ligue agora para saber como {pronome(idoso)} está.")
        for outro in estado.familia.pessoas:
            if outro.id not in (pessoa.id, idoso.id) and outro.papel in ("responsavel", "rede", "cuidador"):
                msgs.append(self._msg("laco", outro.id, aviso, tipo="urgencia",
                                      bastidores=["Aviso automático: botão de emergência, com o link do mapa."]))
        self._diario("alerta", pessoa.id, "emergência acionada" + (" (com localização)" if lat is not None else ""))
        self.abrir_emergencia(pessoa.id, "emergência acionada pelo botão")
        return msgs
    def emergencia_recente(self, minutos: int = 30) -> bool:
        """Houve sinal de urgência há pouco? (Aí a localização mandada no WhatsApp vale como emergência.)"""
        agora = self.estado.agora()
        return any(r.tipo == "alerta" and (agora - r.quando) <= timedelta(minutes=minutos) for r in self.estado.diario)

    def guardar_busca(self, tipo: str, busca: Busca) -> None:
        """Guarda o resultado de uma busca feita em segundo plano (sem travar a tela)."""
        if not busca.locais:
            return
        if tipo == "farmacia":
            self.estado.farmacias, self.estado.farmacias_fonte = busca.locais, busca.fonte
            self.estado.farmacias_atualizadas_em = self.estado.agora()
        elif tipo == "emergencia":
            self.estado.emergencia, self.estado.emergencia_fonte = busca.locais, busca.fonte
        elif tipo == "saude":
            self.estado.servicos_saude = busca.locais

    # ------------------------------------------------------------------
    # clima
    # ------------------------------------------------------------------
    def atualizar_clima(self, b: list[str], forcar: bool = False) -> list[DiaClima]:
        estado = self.estado
        agora = estado.agora()
        recente = estado.clima_atualizado_em and (agora - estado.clima_atualizado_em) < timedelta(hours=3)
        if estado.clima and recente and not forcar and estado.clima[0].data <= agora.date():
            return estado.clima
        coords = self.coordenadas(b)
        if coords is None:
            return estado.clima
        try:
            estado.clima = self.servicos.previsao(coords[0], coords[1])
            estado.clima_atualizado_em = agora
            b.append(f"Open-Meteo: previsão de {len(estado.clima)} dias. A regra de calor e frio é do Python "
                     f"(calor a partir de {self.config.limite_calor:g} °C de sensação; frio até {self.config.limite_frio:g} °C).")
        except ErroAPI as erro:
            b.append(f"Previsão do tempo fora do ar: {erro}")
        if hasattr(self.servicos, "qualidade_ar"):
            try:
                ar = self.servicos.qualidade_ar(coords[0], coords[1])
                ar.quando = agora
                estado.ar = ar
                b.append(f"Open-Meteo Air Quality: {texto_ar(ar.indice)}.")
            except ErroAPI as erro:
                b.append(f"Qualidade do ar fora do ar: {erro}")
        return estado.clima

    def _calor_hoje(self, agora: datetime) -> Optional[float]:
        dia = next((d for d in self.estado.clima if d.data == agora.date()), None)
        if dia and dia.sensacao_max is not None and dia.sensacao_max >= self.config.limite_calor:
            return dia.sensacao_max
        return None

    def _alerta_para(self, dia_alvo, b: list[str]) -> str:
        for dia in self.atualizar_clima(b):
            if dia.data == dia_alvo and dia.alertas:
                return dia.alertas[0]
        return ""

    def texto_clima(self, b: list[str]) -> str:
        dias = self.atualizar_clima(b)
        if not dias:
            return "Não consegui consultar a previsão do tempo agora. Tente de novo daqui a pouco."
        hoje = self.estado.hoje()
        linhas = [f"🌤️ *Previsão para a casa {do_da(self.estado.idoso)}*"]
        for dia in dias:
            if dia.data < hoje:
                continue
            linha = f"• {primeira_maiuscula(fmt_data(dia.data, hoje))}"
            if dia.temp_max is not None and dia.temp_min is not None:
                linha += f": mínima de {round(dia.temp_min)} °C e máxima de {round(dia.temp_max)} °C"
            if dia.alertas:
                linha += f"\n  ⚠️ {primeira_maiuscula(dia.alertas[0])}"
            linhas.append(linha)
        return "\n".join(linhas)

    # ------------------------------------------------------------------
    # diário e avisos
    # ------------------------------------------------------------------
    def _diario(self, tipo: str, por: str, texto: str, remedio: Optional[str] = None,
                horario: Optional[str] = None) -> None:
        self.estado.diario.append(RegistroDiario(quando=self.estado.agora(), por=por, tipo=tipo, texto=texto,
                                                 remedio=remedio, horario=horario))

    def _avisar_responsavel(self, ctx: Contexto, texto: str) -> bool:
        responsavel = self.estado.responsavel
        if responsavel.id == ctx.pessoa.id:
            return False
        texto = texto if not texto[:1].isalnum() else f"Aviso: {texto}"   # com emoji na frente, sem o "Aviso:"
        ctx.outras.append(self._msg("laco", responsavel.id, texto, tipo="aviso",
                                    bastidores=["Aviso automático para a pessoa responsável."]))
        return True
    # ------------------------------------------------------------------
    # CEP
    # ------------------------------------------------------------------
    def atualizar_cep(self, cep: str, b: Optional[list[str]] = None) -> tuple[bool, str]:
        b = b if b is not None else []
        limpo = limpar_cep(cep)
        if not limpo:
            return False, "O CEP precisa ter 8 números. Pode conferir e mandar de novo?"
        try:
            endereco = self.servicos.consultar_cep(limpo)
        except CepInvalido:
            b.append(f"ViaCEP: o CEP {fmt_cep(limpo)} não existe.")
            return False, f"Não encontrei o CEP {fmt_cep(limpo)}. Pode conferir e mandar de novo?"
        except ErroAPI as erro:
            b.append(str(erro))
            return False, "Não consegui consultar o CEP agora. Tente de novo daqui a pouco."
        self.estado.familia.cep = fmt_cep(limpo)
        self.estado.endereco = None
        self.estado.farmacias = []
        self.estado.servicos_saude = []
        self.estado.clima = []
        b.append(f"ViaCEP confirmou o CEP {fmt_cep(limpo)}.")
        rua = endereco.get("logradouro") or "endereço sem rua"
        return True, (f"Atualizei o CEP da casa {do_da(self.estado.idoso)}: {rua}, {endereco.get('bairro', '')}, "
                      f"{endereco.get('cidade', '')}/{endereco.get('uf', '')}.")

    # ------------------------------------------------------------------
    # simulações da demo (botões do painel)
    # ------------------------------------------------------------------
    def simular_lembrete(self, horario: Optional[str] = None) -> list[Mensagem]:
        """Botão da demo: manda agora o lembrete de um horário (o mesmo que a rotina manda sozinha)."""
        estado = self.estado
        agora = estado.agora()
        horas = rem.horarios(estado)
        if not horas:
            return []
        if horario not in horas:
            minutos = agora.hour * 60 + agora.minute
            horario = min(horas, key=lambda h: abs(int(h[:2]) * 60 + int(h[3:]) - minutos))
        dose = rem.dose_do_horario(estado, agora.date(), horario)
        if dose is None:
            return []
        if dose.status == "confirmada":
            dose.status, dose.confirmado_por, dose.cobrancas = "lembrada", [], 0  # demo: permite repetir a cena
        return self.lembrar_dose(dose)

    def simular_sem_resposta(self) -> list[Mensagem]:
        """Botão da demo: dispara a próxima cobrança da dose que está esperando confirmação."""
        estado = self.estado
        abertas = [d for d in estado.doses if d.data == estado.hoje() and d.status in rem.ABERTAS]
        if not abertas:
            return []
        dose = abertas[-1]
        inicio = rem.inicio_da_dose(dose, estado.agora().tzinfo)
        # a demo "pula" o relógio para 1 hora depois do horário do remédio (ou mais 1 hora, se já passou)
        alvo = max(inicio + timedelta(hours=1), estado.agora() + timedelta(minutes=30))
        estado.relogio_ajuste_segundos += (alvo - estado.agora()).total_seconds()
        vez = max(2, int((estado.agora() - inicio).total_seconds() // 60 // max(5, self.config.intervalo_cobranca_min)))
        dose.cobrancas = vez
        return self.cobrar_dose(dose, vez, forcar_responsavel=True)   # botão da demo: a cena sempre mostra o aviso

    def texto_semana(self) -> str:
        return saidas.texto_semana(self.estado, self.estado.agora(), self.config.limite_calor)

    def enviar_semana(self) -> list[Mensagem]:
        """A visão da semana para a responsável e a rede (domingo à tarde, ou quando pedem)."""
        estado = self.estado
        texto = self.texto_semana()
        b = ["Semana montada pelo Python: compromissos com a hora de sair, compras com a melhor data (aproveitando "
             "as saídas), atividade, calor previsto e os pontos de atenção da ficha."]
        destinos = [p for p in estado.familia.pessoas if p.papel in ("responsavel", "rede")]
        return [self._msg("laco", p.id, texto, tipo="aviso", bastidores=b) for p in destinos]

    def plano_saida(self, item: Item) -> saidas.PlanoSaida:
        return saidas.planejar(self.estado, item, self.estado.agora(), self.config.limite_calor, self.config.limite_frio)

    def roteiro_cuidadora(self, cuidadora: Pessoa) -> str:
        agora = self.estado.agora()
        return cuidados.roteiro_do_dia(self.estado, cuidadora, agora, self._calor_hoje(agora))

    # --- onde fica o local da consulta (para calcular o caminho) ---------------
    def _localizar_sem_rede(self, item: Item, b: list[str]) -> bool:
        """Se o local é um lugar que o Laço já achou no mapa (UPA, hospital, UBS), usa as coordenadas dele."""
        if not item.local or item.geo_local == item.local:
            return item.lat is not None
        lugar = saidas.local_conhecido(self.estado, item.local)
        if lugar is None:
            return False
        item.lat, item.lon, item.geo_local = lugar.lat, lugar.lon, item.local
        b.append(f"Local da {item.rotulo}: é o {lugar.nome}, que já estava no mapa ({fmt_distancia(lugar.distancia_m)} "
                 f"da casa). O Python usa a distância para calcular a hora de sair.")
        return True

    def itens_para_localizar(self) -> list[Item]:
        hoje = self.estado.hoje()
        return [i for i in self.estado.itens
                if i.tipo in TIPOS_SAIDA and i.local and i.status not in ("cancelado", "concluido")
                and i.geo_local != i.local and (i.data is None or i.data >= hoje)]

    def aplicar_localizacao(self, item: Item, local: str, achados: list) -> bool:
        """achados: [(nome, lat, lon, fonte)] da busca no mapa. Só aceita um lugar com as palavras que identificam
        o local falado ("Hospital Santa Catarina" -> "santa", "catarina"): o Laço não chuta endereço."""
        if item.local != local:
            return False  # o local mudou enquanto buscávamos
        item.geo_local = local
        alvo = saidas.palavras_distintivas(local)
        for nome, lat, lon, _fonte in achados:
            if alvo and alvo <= set(normalizar(nome).replace("-", " ").split()):
                item.lat, item.lon = lat, lon
                return True
        return False

    def localizar_itens(self, b: Optional[list[str]] = None) -> int:
        """Procura no mapa o local das consultas (usado nos testes; o servidor faz o mesmo em segundo plano)."""
        b = b if b is not None else []
        coords = None
        achados_total = 0
        for item in self.itens_para_localizar():
            if self._localizar_sem_rede(item, b):
                achados_total += 1
                continue
            if not saidas.palavras_distintivas(item.local):
                item.geo_local = item.local   # "hospital do bairro": não dá para achar no mapa sem chutar
                continue
            coords = coords or self.coordenadas(b)
            if coords is None:
                return achados_total
            try:
                achados = self.servicos.geocodificar_local(item.local, coords[0], coords[1])
            except ErroAPI as erro:
                b.append(f"Não consegui procurar o local no mapa: {erro}")
                continue
            if self.aplicar_localizacao(item, item.local, achados):
                achados_total += 1
        return achados_total

    def enviar_resumo(self) -> list[Mensagem]:
        texto = resumo_do_dia(self.estado, self.estado.agora())
        return [self._msg("laco", self.estado.responsavel.id, texto, tipo="resumo",
                          bastidores=["Resumo montado pelo Python a partir do diário do dia (sem IA)."])]

    def agenda(self):
        return agenda_semana(self.estado, self.estado.agora())

    # ------------------------------------------------------------------
    @staticmethod
    def _resumo_extracao(extracao: ExtracaoIA) -> str:
        dados = extracao.model_dump(exclude_defaults=True)
        texto = json.dumps(dados, ensure_ascii=False)
        return texto if len(texto) <= 700 else texto[:700] + "…"
