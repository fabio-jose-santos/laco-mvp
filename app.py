"""Servidor do Laço: a tela web da demo, a API e (opcional) a porta do WhatsApp.

Como rodar:  python app.py   e abrir  http://localhost:8000
"""
from __future__ import annotations

import contextvars
import hashlib
import hmac
import logging
import logging.handlers
import os
import secrets
import threading
import time
from urllib.parse import quote_plus
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Optional

from flask import Flask, Response, g, jsonify, redirect, render_template, request, url_for

from laco import atividade, compras, dispositivos, emergencia, feriados, ficha, saidas
from laco.clima import ar_ruim, texto_ar, texto_uv, uv_alto
from laco import estado as armazenamento
from laco.banco import ID_DEMO, SENHA_MINIMA, Banco, EmailJaUsado, email_valido
from laco import remedios as rem
from laco.config import Config, carregar_config
from laco.lembretes import calendario_semana
from laco.coordenador import Coordenador, Servicos
from laco.llm import ClienteIA, ClienteSimulado, criar_cliente
from laco.modelos import TZ, Estado, Pessoa
from laco.recursos import (CepInvalido, ErroAPI, farmacias_para_agora, fmt_cep, link_google_farmacias,
                           numero_para_mapa, provavel_24h)
from laco.rotina import Rotina
from laco.texto import DIAS_SEMANA, fmt_data, fmt_distancia, fmt_duracao, fmt_hora, fmt_quando, juntar
from laco.whatsapp import WhatsApp, extrair_mensagens, pessoa_do_numero

PAPEIS = {"responsavel": "responsável", "idoso": "pessoa idosa", "cuidador": "cuidadora", "rede": "rede de apoio"}
STATUS = {"a_confirmar": "a confirmar", "confirmado": "confirmado", "concluido": "concluído", "cancelado": "cancelado"}

log = logging.getLogger("laco")

STATUS_DOSE = {
    "agendada": "mais tarde", "lembrada": "esperando resposta", "idosa_disse": "ela disse que tomou: falta conferir",
    "confirmada": "confirmada", "nao_tomou": "ainda não tomou", "sem_confirmacao": "ficou sem confirmação",
}


def configurar_log(config: Config) -> None:
    """Registra o que acontece em dados/laco.log (ajuda a descobrir por que uma API falhou)."""
    if any(isinstance(h, logging.handlers.RotatingFileHandler) for h in log.handlers):
        return
    try:
        arquivo = config.arquivo_estado.parent / "laco.log"
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        para_arquivo = logging.handlers.RotatingFileHandler(arquivo, maxBytes=500_000, backupCount=1, encoding="utf-8")
    except OSError:
        return
    para_arquivo.setLevel(logging.INFO)
    para_arquivo.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    na_tela = logging.StreamHandler()
    na_tela.setLevel(logging.WARNING)
    na_tela.setFormatter(logging.Formatter("  %(levelname)s %(name)s: %(message)s"))
    log.setLevel(logging.INFO)
    log.propagate = False
    log.addHandler(para_arquivo)
    log.addHandler(na_tela)


# ----------------------------------------------------------------------
# Várias famílias: cada uma com o seu estado e a sua trava
# ----------------------------------------------------------------------
# Qual família este pedido (ou esta linha de execução) está atendendo.
FAMILIA_ATUAL: contextvars.ContextVar = contextvars.ContextVar("familia_atual")
COOKIE_SESSAO = "laco_sessao"
COOKIE_VISITA = "laco_visita"   # vitrine: qual cópia da família fictícia é deste visitante
# O que só existe na família de demonstração: mexer no relógio, simular e apagar tudo. Numa família de verdade
# isso bagunçaria o histórico (e mandaria alarmes falsos para a família).
SO_DEMO = {"/api/reiniciar", "/api/avancar", "/api/relogio", "/api/simular-relogio", "/api/sem-resposta"}
PAGINAS_DE_CONTA = {"/entrar", "/criar-conta"}


def quando_br(iso: str) -> str:
    """Data e hora do banco (UTC) no horário de Brasília: "26/11/2026, 09h05"."""
    try:
        quando = datetime.fromisoformat(iso).astimezone(TZ)
    except (TypeError, ValueError):
        return ""
    return f"{quando:%d/%m/%Y}, {fmt_hora(quando.time())}"


class Casa:
    """Uma família carregada na memória. A trava é dela: a IA pensando para uma família não faz as outras esperarem."""

    def __init__(self, familia_id: str, estado: Estado, demo: bool, revisao: Optional[int]):
        self.id = familia_id
        self.estado = estado
        self.demo = demo
        self.revisao = revisao       # qual gravação do banco está na memória
        self.trava = threading.RLock()


class Casas:
    """As famílias que o servidor já abriu (lidas do banco na primeira vez e guardadas na memória)."""

    def __init__(self, banco: Banco, config: Config):
        self.banco = banco
        self.config = config
        self._casas: dict[str, Casa] = {}
        self._trava = threading.Lock()

    def garantir_demo(self) -> None:
        """A família de demonstração sempre existe. Na primeira vez, ela vem do arquivo antigo
        (dados/estado_demo.json), se houver: quem já usava o Laço não perde a demo."""
        if not self.banco.existe(ID_DEMO):
            self.banco.criar_familia(armazenamento.carregar(self.config), demo=True, familia_id=ID_DEMO)
            return
        estado = self.banco.carregar(ID_DEMO)
        if estado is None or estado.versao != armazenamento.VERSAO_ESTADO:
            self.banco.substituir(ID_DEMO, armazenamento.estado_inicial(self.config))

    def obter(self, familia_id: str) -> Optional[Casa]:
        with self._trava:
            casa = self._casas.get(familia_id)
        if casa is not None:
            return self._em_dia(casa)
        with self._trava:
            casa = self._casas.get(familia_id)
            if casa is not None:          # outra linha de execução abriu esta família agora mesmo
                return casa
            info = self.banco.info(familia_id)
            if info is None:
                return None
            estado = self.banco.carregar(familia_id)
            if estado is None:
                if not info["demo"]:
                    log.error("Não consegui ler os dados da família %s (nada foi apagado).", familia_id)
                    return None
                estado = armazenamento.estado_inicial(self.config)
                self.banco.substituir(familia_id, estado)
            casa = Casa(familia_id, estado, bool(info["demo"]), self.banco.revisao(familia_id))
            self._casas[familia_id] = casa
            return casa

    def _em_dia(self, casa: Casa) -> Optional[Casa]:
        """Se outro processo do Laço gravou esta família (ou a apagou), a memória acompanha o banco.

        A conferência de verdade acontece com a trava da família na mão: sem ela, um pedido podia ler o banco
        no meio da gravação de outro e trocar a memória por uma cópia mais velha (uma mensagem sumia; achado na
        verificação de 30/11/2026, com 8 mensagens chegando ao mesmo tempo)."""
        if self.banco.revisao(casa.id) == casa.revisao:
            return casa                                   # o caso comum: nada mudou, nem precisa esperar
        with casa.trava:
            revisao = self.banco.revisao(casa.id)
            if revisao is None:
                with self._trava:
                    self._casas.pop(casa.id, None)
                return None
            if revisao != casa.revisao:
                estado = self.banco.carregar(casa.id)
                if estado is not None:
                    casa.estado, casa.revisao = estado, revisao
        return casa

    def salvar(self, casa: Casa) -> None:
        with casa.trava:
            casa.revisao = self.banco.salvar(casa.id, casa.estado)

    def nova_visita(self) -> Casa:
        """Vitrine: cada visitante ganha a sua cópia da família fictícia, que some depois de algumas horas.
        A cópia sai da família de demonstração (que ninguém usa na vitrine), já com mapas, clima e feriados."""
        limite = datetime.now(timezone.utc) - timedelta(hours=self.config.visita_horas)
        visitas = self.banco.visitas()
        velhas = [v["id"] for v in visitas if datetime.fromisoformat(v["criada_em"]) < limite]
        sobram = [v["id"] for v in visitas if v["id"] not in velhas]
        excesso = sobram[:max(0, len(sobram) - self.config.visitas_max + 1)]
        for familia_id in velhas + excesso:
            self.banco.apagar_familia(familia_id)
            self.esquecer(familia_id)
        estado = self.banco.carregar(ID_DEMO) or armazenamento.estado_inicial(self.config)
        familia_id = self.banco.criar_familia(estado, demo=True, familia_id=f"visita-{secrets.token_hex(6)}")
        return self.obter(familia_id)

    def demo(self) -> Casa:
        casa = self.obter(ID_DEMO)
        if casa is None:      # alguém apagou a demo do banco: cria de novo
            self.garantir_demo()
            casa = self.obter(ID_DEMO)
        return casa

    def esquecer(self, familia_id: str) -> None:
        with self._trava:
            self._casas.pop(familia_id, None)

    def do_numero(self, numero: str) -> tuple[Optional[Casa], Optional[Pessoa]]:
        """De qual família é este número de WhatsApp."""
        for familia_id in self.banco.ids_familias():
            casa = self.obter(familia_id)
            pessoa = pessoa_do_numero(casa.estado, numero) if casa else None
            if pessoa is not None:
                return casa, pessoa
        return None, None


class Atual:
    """Atalho para a família do pedido atual: atual.estado e atual.trava."""

    @property
    def casa(self) -> Casa:
        return FAMILIA_ATUAL.get()

    @property
    def estado(self) -> Estado:
        return self.casa.estado

    @estado.setter
    def estado(self, valor: Estado) -> None:
        self.casa.estado = valor

    @property
    def trava(self) -> threading.RLock:
        return self.casa.trava


def criar_app(config: Optional[Config] = None, servicos=None, ia: Optional[ClienteIA] = None,
              segundo_plano: bool = False) -> Flask:
    """segundo_plano=True liga a rotina automática e a busca de mapas e clima em segundo plano."""
    config = config or carregar_config()
    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024     # nada maior que 16 MB (áudio incluído)
    proteger(app, config)
    ia = ia or criar_cliente(config)
    servicos = servicos or Servicos(config)
    whatsapp = WhatsApp(config) if config.whatsapp_ativo else None
    banco = Banco(config.caminho_banco)
    casas = Casas(banco, config)
    casas.garantir_demo()
    app.extensions["laco_casas"] = casas      # as famílias abertas na memória (usado nos testes)
    atual = Atual()
    ja_processadas: set[str] = set()

    def coordenador() -> Coordenador:
        return Coordenador(atual.estado, ia, servicos, config)

    def salvar() -> None:
        casas.salvar(atual.casa)

    def mandar_para_whatsapp(mensagens) -> None:
        if whatsapp:
            whatsapp.enviar_mensagens(atual.estado, mensagens)

    def rotina_ligada() -> bool:
        ativa = atual.estado.rotina_ativa
        return config.rotina_automatica if ativa is None else ativa

    def rodar_rotina() -> list:
        """Uma volta da rotina automática (chamar com a trava)."""
        if not rotina_ligada():
            return []
        mensagens = Rotina(coordenador()).tick()
        if mensagens:
            salvar()
            mandar_para_whatsapp(mensagens)
            for m in mensagens:   # sem o texto: o log não guarda dados de saúde (LGPD)
                log.info("rotina: %s -> %s (%s, %d caracteres)", m.de, m.para, m.tipo, len(m.texto))
        return mensagens

    def atualizar_dados(forcar: bool = False) -> None:
        """Endereço, farmácias, emergência 24h e clima, SEM segurar a trava enquanto espera as APIs."""
        with atual.trava:
            estado = atual.estado
            cep = estado.familia.cep
            numero = numero_para_mapa(estado.familia.numero)
            endereco = dict(estado.endereco) if estado.endereco else None
            # farmácia sem o horário consultado (busca antiga ou o OpenStreetMap não respondeu): busca de novo
            farmacias_velhas = not estado.farmacias or any(not l.horario_consultado for l in estado.farmacias)
            tipos = [t for t, vazio in (("farmacia", farmacias_velhas), ("emergencia", not estado.emergencia))
                     if forcar or vazio]
            velho = estado.clima_atualizado_em is None or (estado.agora() - estado.clima_atualizado_em) > timedelta(hours=3)
            precisa_clima = forcar or not estado.clima or velho or estado.clima[0].data > estado.hoje()
            prioridade = emergencia.prioridade(estado)
        if (not endereco or endereco.get("cep") != fmt_cep(cep) or endereco.get("lat") is None
                or endereco.get("geo_numero") != numero):
            # o ponto da casa mudou (CEP novo, número informado ou ponto antigo, sem o número): as distâncias também
            tipos = ["farmacia", "emergencia"]
            try:
                dados_cep = {**servicos.consultar_cep(cep), "geo_numero": numero}
                coords = servicos.geocodificar({**dados_cep, "numero": numero})
            except (CepInvalido, ErroAPI) as erro:
                log.warning("Não consegui localizar o CEP %s: %s", cep, erro)
                return
            if coords is None:
                log.warning("Sem coordenadas para o CEP %s", cep)
                return
            endereco = {**dados_cep, "lat": coords[0], "lon": coords[1], "fonte": coords[2]}
            with atual.trava:
                if atual.estado.familia.cep == cep:
                    atual.estado.endereco = endereco
        buscas = {}
        for tipo in tipos:
            try:
                buscas[tipo] = servicos.buscar_locais(endereco["lat"], endereco["lon"], tipo,
                                                      prioridade if tipo == "emergencia" else None)
                log.info("busca %s: %d achados por %s; tentativas sem sucesso: %s", tipo, len(buscas[tipo].locais),
                         buscas[tipo].fonte or "-", "; ".join(buscas[tipo].tentativas) or "nenhuma")
            except ErroAPI as erro:
                log.warning("busca %s falhou em todas as fontes: %s", tipo, erro)
                continue
            completar_enderecos(buscas[tipo].locais, tipo)
        localizar_consultas(endereco)
        dias = None
        ar = None
        if precisa_clima:
            try:
                dias = servicos.previsao(endereco["lat"], endereco["lon"])
            except ErroAPI as erro:
                log.warning("previsão do tempo: %s", erro)
            if hasattr(servicos, "qualidade_ar"):
                try:
                    ar = servicos.qualidade_ar(endereco["lat"], endereco["lon"])
                except ErroAPI as erro:
                    log.warning("qualidade do ar: %s", erro)
        lista_feriados = None
        with atual.trava:
            ano = atual.estado.hoje().year
            precisa_feriados = not any(f.data.year == ano for f in atual.estado.feriados)
        if precisa_feriados and hasattr(servicos, "feriados"):
            try:     # uma vez por ano; sem internet, o Python calcula os nacionais (laco/feriados.py)
                lista_feriados = servicos.feriados(ano) + servicos.feriados(ano + 1)
            except ErroAPI as erro:
                log.warning("feriados: %s (usando os calculados pelo Python)", erro)
        with atual.trava:
            estado = atual.estado
            if estado.familia.cep != cep:
                return  # o CEP mudou enquanto buscávamos
            c = coordenador()
            for tipo, busca in buscas.items():
                c.guardar_busca(tipo, busca)
            if dias:
                estado.clima = dias
                estado.clima_atualizado_em = estado.agora()
            if ar is not None:
                ar.quando = estado.agora()      # no relógio da demo, para valer junto com o resto
                estado.ar = ar
            if lista_feriados:
                estado.feriados = lista_feriados
                estado.feriados_fonte = "BrasilAPI"
            salvar()

    def completar_enderecos(locais, tipo: str = "") -> None:
        """O mapa às vezes não traz o número do endereço: o Nominatim (busca reversa) completa, sem travar a tela."""
        completar = getattr(servicos, "completar_enderecos", None)
        if not completar or not locais:
            return
        try:
            melhorou = completar(locais)
            log.info("endereços %s completados pela busca reversa: %s", tipo or "-", melhorou)
        except ErroAPI as erro:
            log.warning("não consegui completar os endereços (%s): %s", tipo or "-", erro)

    def localizar_consultas(endereco: Optional[dict] = None) -> None:
        """Procura no mapa o local de cada consulta (para calcular a hora de sair), sem travar a tela."""
        with atual.trava:
            c = coordenador()
            pedidos = []
            for item in c.itens_para_localizar():
                if c._localizar_sem_rede(item, []):
                    continue
                if not saidas.palavras_distintivas(item.local):
                    item.geo_local = item.local     # nome genérico ("hospital do bairro"): não dá para achar sem chutar
                    continue
                pedidos.append((item.id, item.local))
            casa = endereco or atual.estado.endereco or {}
            if not pedidos or casa.get("lat") is None:
                salvar()
                return
        resultados = {}
        for item_id, local in pedidos:
            try:
                resultados[item_id] = (local, servicos.geocodificar_local(local, casa["lat"], casa["lon"]))
            except ErroAPI as erro:
                log.warning("Não consegui procurar '%s' no mapa: %s", local, erro)
        with atual.trava:
            c = coordenador()
            for item_id, (local, achados) in resultados.items():
                item = atual.estado.item(item_id)
                if item is not None:
                    achou = c.aplicar_localizacao(item, local, achados)
                    log.info("local da consulta '%s': %s", local, "achado no mapa" if achou else "não achado")
            salvar()

    def em_segundo_plano(funcao, *args) -> None:
        """Roda em outra linha de execução, levando junto a família deste pedido."""
        contexto = contextvars.copy_context()
        threading.Thread(target=contexto.run, args=(funcao, *args), daemon=True).start()

    def para_cada_familia(funcao, visitas: bool = True) -> None:
        """A rotina e a busca de mapas e clima passam por todas as famílias, uma de cada vez."""
        for familia_id in banco.ids_familias():
            if not visitas and familia_id.startswith("visita-"):
                continue
            casa = casas.obter(familia_id)
            if casa is None:
                continue
            marca = FAMILIA_ATUAL.set(casa)
            try:
                funcao()
            except Exception:  # noqa: BLE001 - o erro de uma família não para as outras
                log.exception("Erro na família %s", familia_id)
            finally:
                FAMILIA_ATUAL.reset(marca)

    def ciclo_rotina() -> None:
        def uma_familia():
            with atual.trava:
                rodar_rotina()
        while True:
            try:
                para_cada_familia(uma_familia)
            except Exception:  # noqa: BLE001
                log.exception("Erro na rotina automática")
            time.sleep(15)

    def ciclo_dados() -> None:
        while True:
            try:
                para_cada_familia(atualizar_dados, visitas=False)
            except Exception:  # noqa: BLE001
                log.exception("Erro ao atualizar mapas e clima")
            time.sleep(1800)

    if segundo_plano:
        configurar_log(config)
        # As tarefas automáticas (rotina e busca de mapas e clima) ligam no primeiro pedido, dentro do processo que
        # atende a tela. No servidor da internet (gunicorn), o programa pode ser montado num processo e copiado
        # para outro: tarefas ligadas antes da cópia ficavam no processo errado e deixavam o banco trancado na
        # cópia (a vitrine travava; achado em 03/12/2026). No computador, o primeiro pedido chega na hora.
        ligado = {"pid": None}
        trava_ligar = threading.Lock()

        @app.before_request
        def ligar_tarefas_automaticas():
            if ligado["pid"] == os.getpid():
                return None
            with trava_ligar:
                if ligado["pid"] != os.getpid():
                    ligado["pid"] = os.getpid()
                    threading.Thread(target=ciclo_dados, daemon=True, name="laco-dados").start()
                    threading.Thread(target=ciclo_rotina, daemon=True, name="laco-rotina").start()
            return None

    def depois(resultado) -> None:
        """Roda o que fica para depois da resposta (ex.: registrar o relato após uma urgência)."""
        if resultado.tarefa_depois is None:
            return

        def rodar():
            with atual.trava:
                resultado.tarefa_depois()
                salvar()
        em_segundo_plano(rodar)

    # ------------------------------------------------------------------
    # Qual família este pedido atende (login) e as páginas de conta
    # ------------------------------------------------------------------
    tentativas_login: dict[str, deque] = defaultdict(deque)
    trava_login = threading.Lock()

    @app.before_request
    def escolher_familia():
        caminho = request.path
        if caminho.startswith(("/static/", "/webhook")) or caminho in ("/api/dispositivos/evento", "/saude",
                                                                       "/saude/linhas", "/robots.txt"):
            return None          # o WhatsApp e o relógio dizem a família de outro jeito (número e token)
        if config.vitrine:
            return escolher_visita(caminho)
        g.sessao = banco.sessao(request.cookies.get(COOKIE_SESSAO, ""))
        casa = casas.obter(g.sessao["familia_id"]) if g.sessao else None
        if casa is None:
            g.sessao = None
            if caminho in PAGINAS_DE_CONTA:
                return None
            if not config.modo_demo:
                if caminho.startswith("/api/"):
                    return jsonify({"erro": "Entre com a sua conta."}), 401
                return redirect(url_for("entrar"))
            casa = casas.demo()
        g.marca_familia = FAMILIA_ATUAL.set(casa)
        if not casa.demo and caminho in SO_DEMO:
            return jsonify({"erro": "Isso só existe na família de demonstração: numa família de verdade, mexer no "
                                    "relógio ou simular avisos bagunçaria o histórico."}), 403
        return None

    def escolher_visita(caminho: str):
        """Vitrine: sem contas. Cada navegador tem a sua família fictícia (cookie laco_visita)."""
        g.sessao = None
        if caminho in PAGINAS_DE_CONTA or caminho.startswith(("/conta", "/sair")):
            return redirect("/")
        if not caminho.startswith("/api/"):
            # A página em si não precisa de família: a cópia só é criada quando o navegador pede os dados
            # (robôs de busca e o teste de saúde do servidor não ocupam vagas de visitante).
            return None
        familia_id = request.cookies.get(COOKIE_VISITA, "")
        casa = casas.obter(familia_id) if familia_id.startswith("visita-") else None
        if casa is None:
            casa = casas.nova_visita()
            g.visita_nova = casa.id
        g.marca_familia = FAMILIA_ATUAL.set(casa)
        return None

    @app.after_request
    def guardar_visita(resposta):
        if g.get("visita_nova"):
            resposta.set_cookie(COOKIE_VISITA, g.visita_nova, max_age=config.visita_horas * 3600, httponly=True,
                                samesite="Lax", secure=request.is_secure)
        return resposta

    @app.teardown_request
    def soltar_familia(_erro=None):
        marca = g.pop("marca_familia", None)
        if marca is not None:
            try:
                FAMILIA_ATUAL.reset(marca)
            except ValueError:
                pass

    def painel_da_tela(*resto) -> dict:
        dados = painel(atual.estado, coordenador(), ia, config, whatsapp, *resto)
        sessao = g.get("sessao")
        dados["familia"]["demo"] = atual.casa.demo
        dados["conta"] = ({"nome": sessao["nome"], "email": sessao["email"], "pessoa": sessao["pessoa_id"]}
                          if sessao else None)
        dados["modo_demo"] = config.modo_demo
        dados["vitrine"] = config.vitrine
        dados["simulado"] = dados.get("simulado") or bool(getattr(ia, "simulado_agora", False))
        return dados

    def entrar_na_conta(conta_id: str, familia_id: str, destino: str = "/"):
        token = banco.abrir_sessao(conta_id, familia_id)
        resposta = redirect(destino)
        resposta.set_cookie(COOKIE_SESSAO, token, max_age=30 * 24 * 3600, httponly=True, samesite="Lax",
                            secure=request.is_secure)
        return resposta

    def muitas_tentativas() -> bool:
        """No máximo 10 tentativas de senha a cada 10 minutos por endereço (contra quem tenta adivinhar senhas)."""
        agora = time.monotonic()
        with trava_login:
            fila = tentativas_login[request.remote_addr or "-"]
            while fila and agora - fila[0] > 600:
                fila.popleft()
            if len(fila) >= 10:
                return True
            fila.append(agora)
            return False

    @app.route("/entrar", methods=["GET", "POST"])
    def entrar():
        if request.method == "GET":
            if g.get("sessao"):
                return redirect("/")
            return render_template("entrar.html", modo_demo=config.modo_demo)
        email = request.form.get("email", "")
        if muitas_tentativas():
            return render_template("entrar.html", erro="Muitas tentativas. Espere 10 minutos e tente de novo.",
                                   email=email, modo_demo=config.modo_demo), 429
        conta = banco.conferir_senha(email, request.form.get("senha", ""))
        familias = banco.familias_da_conta(conta["id"]) if conta else []
        if not conta or not familias:
            return render_template("entrar.html", erro="E-mail ou senha não conferem.", email=email,
                                   modo_demo=config.modo_demo), 401
        banco.registrar("entrou", familias[0]["id"], conta["id"])
        return entrar_na_conta(conta["id"], familias[0]["id"])

    @app.route("/criar-conta", methods=["GET", "POST"])
    def criar_conta():
        if request.method == "GET":
            return render_template("criar_conta.html", parentescos=list(armazenamento.PARENTESCOS), dados={})
        f = request.form
        dados = {k: (f.get(k) or "").strip() for k in ("nome", "email", "parentesco", "idoso", "idoso_genero", "cep")}
        if muitas_tentativas():
            return render_template("criar_conta.html", erro="Muitas tentativas. Espere 10 minutos e tente de novo.",
                                   dados=dados, parentescos=list(armazenamento.PARENTESCOS)), 429
        cep = "".join(c for c in dados["cep"] if c.isdigit())
        erro = ""
        if len(dados["nome"]) < 2:
            erro = "Escreva o seu nome."
        elif not email_valido(dados["email"]):
            erro = "Esse e-mail não parece certo."
        elif len(f.get("senha", "")) < SENHA_MINIMA:
            erro = f"A senha precisa de pelo menos {SENHA_MINIMA} caracteres."
        elif f.get("senha") != f.get("senha2"):
            erro = "As duas senhas estão diferentes."
        elif len(dados["idoso"]) < 2:
            erro = "Escreva como a família chama a pessoa idosa (ex.: Dona Lúcia)."
        elif len(cep) != 8:
            erro = "O CEP tem 8 números."
        if erro:
            return render_template("criar_conta.html", erro=erro, dados=dados,
                                   parentescos=list(armazenamento.PARENTESCOS)), 400
        try:
            conta_id = banco.criar_conta(dados["email"], dados["nome"], f["senha"])
        except EmailJaUsado:
            return render_template("criar_conta.html", erro="Já existe uma conta com esse e-mail. Entre com ela.",
                                   dados=dados, parentescos=list(armazenamento.PARENTESCOS)), 400
        estado = armazenamento.familia_nova(dados["nome"], dados["parentesco"], dados["idoso"],
                                            dados["idoso_genero"] != "homem", fmt_cep(cep))
        familia_id = banco.criar_familia(estado)
        banco.ligar(conta_id, familia_id, estado.responsavel.id)
        banco.registrar("conta criada", familia_id, conta_id)
        if segundo_plano:      # já procura o endereço, as farmácias e o clima da família nova
            marca = FAMILIA_ATUAL.set(casas.obter(familia_id))
            try:
                em_segundo_plano(atualizar_dados, True)
            finally:
                FAMILIA_ATUAL.reset(marca)
        return entrar_na_conta(conta_id, familia_id)

    @app.post("/sair")
    def sair():
        sessao = g.get("sessao")
        if sessao:
            banco.registrar("saiu", sessao["familia_id"], sessao["conta_id"])
        banco.fechar_sessao(request.cookies.get(COOKIE_SESSAO, ""))
        resposta = redirect("/" if config.modo_demo else url_for("entrar"))
        resposta.delete_cookie(COOKIE_SESSAO)
        return resposta

    @app.route("/conta", methods=["GET", "POST"])
    def minha_conta():
        """Minha conta: relógios da família, baixar os dados, sair e excluir tudo (direitos da LGPD)."""
        sessao = g.get("sessao")
        if not sessao:
            return redirect(url_for("entrar"))
        familia_id = sessao["familia_id"]
        token_novo, erro = "", ""
        if request.method == "POST":
            acao = request.form.get("acao", "")
            if acao == "relogio":
                token_novo = banco.criar_dispositivo(familia_id, request.form.get("nome", "") or "Relógio")
                banco.registrar("relógio cadastrado", familia_id, sessao["conta_id"])
            elif acao == "excluir":
                if not banco.conferir_senha(sessao["email"], request.form.get("senha", "")):
                    erro = "Senha errada: nada foi apagado."
                else:
                    banco.registrar("conta e dados excluídos", None, None)
                    for apagada in banco.excluir_conta(sessao["conta_id"]):
                        casas.esquecer(apagada)
                    resposta = redirect("/" if config.modo_demo else url_for("entrar"))
                    resposta.delete_cookie(COOKIE_SESSAO)
                    return resposta
        relogios = [{**r, "quando": quando_br(r["criado_em"])} for r in banco.dispositivos(familia_id)]
        registros = [{**r, "quando": quando_br(r["quando"])} for r in banco.ultimos_registros(familia_id, 10)]
        return render_template("conta.html", conta=sessao, familia=atual.estado.familia.nome_laco,
                               relogios=relogios, token_novo=token_novo, erro=erro,
                               registros=registros), (400 if erro else 200)

    @app.get("/conta/exportar")
    def exportar():
        """Baixar todos os dados da família (direito de acesso e portabilidade, da LGPD)."""
        sessao = g.get("sessao")
        if not sessao:
            return jsonify({"erro": "Entre com a sua conta."}), 401
        with atual.trava:
            dados = atual.estado.model_dump_json(indent=1)
        banco.registrar("dados exportados", sessao["familia_id"], sessao["conta_id"])
        return Response(dados, mimetype="application/json",
                        headers={"Content-Disposition": 'attachment; filename="laco-dados-da-familia.json"'})

    # ------------------------------------------------------------------
    @app.get("/saude")
    def saude():
        """Para o servidor saber que o Laço está de pé (não abre família nenhuma)."""
        return jsonify({"ok": True})

    @app.get("/saude/linhas")
    def saude_linhas():
        """Diagnóstico da vitrine: onde cada linha de execução do servidor está agora (só arquivo, linha e
        função; nenhum dado da família). Desligado fora da vitrine."""
        if not config.vitrine:
            return jsonify({"erro": "Só na vitrine."}), 404
        import sys
        import traceback
        nomes = {t.ident: t.name for t in threading.enumerate()}
        partes = []
        for ident, quadro in sys._current_frames().items():
            pilha = traceback.extract_stack(quadro)[-12:]
            linhas = [f"  {q.filename.rsplit('/', 1)[-1]}:{q.lineno} {q.name}" for q in pilha]
            partes.append(f"# {nomes.get(ident, ident)}\n" + "\n".join(linhas))
        return Response("\n\n".join(partes), mimetype="text/plain")

    @app.get("/robots.txt")
    def robos():
        return Response("User-agent: *\nDisallow: /api/\n", mimetype="text/plain")

    @app.get("/")
    def inicio():
        return render_template("index.html")

    def resposta_painel(aviso: str = "", status: int = 200):
        dados = painel_da_tela(rotina_ligada())
        if aviso:
            dados["aviso"] = aviso
        return jsonify(dados), status

    @app.get("/api/estado")
    def api_estado():
        # A tela pergunta a cada 4 segundos. Se a família estiver ocupada (a IA pensando numa resposta), não
        # fica esperando: avisa "ocupado" e a tela tenta de novo. Assim os pedidos não se acumulam no servidor
        # (na vitrine online, isso derrubava o teste de saúde do Render).
        if not atual.trava.acquire(timeout=2):
            return jsonify({"ocupado": True}), 503
        try:
            return resposta_painel()
        finally:
            atual.trava.release()

    @app.post("/api/rotina")
    def api_rotina():
        ativa = bool((request.get_json(silent=True) or {}).get("ativa", True))
        with atual.trava:
            atual.estado.rotina_ativa = ativa
            salvar()
            if ativa:
                rodar_rotina()
            return resposta_painel("Rotina automática ligada." if ativa else "Rotina automática desligada.")

    @app.post("/api/avancar")
    def api_avancar():
        minutos = int((request.get_json(silent=True) or {}).get("minutos", 30))
        with atual.trava:
            atual.estado.relogio_ajuste_segundos += max(1, min(minutos, 24 * 60)) * 60
            salvar()
            mensagens = rodar_rotina()
            aviso = (f"Relógio adiantado {minutos} minutos. A rotina mandou {len(mensagens)} mensagem(ns)."
                     if rotina_ligada() else f"Relógio adiantado {minutos} minutos (rotina desligada).")
            return resposta_painel(aviso)

    @app.post("/api/tick")
    def api_tick():
        with atual.trava:
            mensagens = rodar_rotina()
            return resposta_painel(f"A rotina mandou {len(mensagens)} mensagem(ns).")

    @app.post("/api/atualizar-mapas")
    def api_atualizar_mapas():
        em_segundo_plano(atualizar_dados, True)
        with atual.trava:
            return resposta_painel("Buscando farmácias, emergência 24h e clima em várias fontes. "
                                   "O painel atualiza sozinho em alguns segundos.")

    @app.post("/api/mensagem")
    def api_mensagem():
        remetente = request.form.get("remetente", "")
        texto = request.form.get("texto")
        arquivo = request.files.get("audio")
        audio = arquivo.read() if arquivo else None
        mime = (arquivo.mimetype or "audio/wav") if arquivo else None
        if audio is not None and len(audio) > 15 * 1024 * 1024:
            return jsonify({"erro": "Áudio grande demais (máximo de 15 MB)."}), 400
        with atual.trava:
            if atual.estado.pessoa(remetente) is None:
                return jsonify({"erro": "Pessoa desconhecida."}), 400
            resultado = coordenador().processar(remetente, texto, audio, mime)
            salvar()
            mandar_para_whatsapp(resultado.mensagens)
            dados = painel_da_tela()
            procurar_local = segundo_plano and bool(coordenador().itens_para_localizar())
        depois(resultado)
        if procurar_local:
            em_segundo_plano(localizar_consultas)
        return jsonify(dados)

    @app.post("/api/lembrete")
    def api_lembrete():
        horario = (request.get_json(silent=True) or {}).get("horario")
        with atual.trava:
            mensagens = coordenador().simular_lembrete(horario)
            salvar()
            mandar_para_whatsapp(mensagens)
            return jsonify(painel_da_tela())

    @app.post("/api/sem-resposta")
    def api_sem_resposta():
        with atual.trava:
            mensagens = coordenador().simular_sem_resposta()
            salvar()
            mandar_para_whatsapp(mensagens)
            dados = painel_da_tela()
            if not mensagens:
                dados["aviso"] = "Não há lembrete esperando resposta. Mande primeiro o lembrete das 8h."
            return jsonify(dados)

    @app.post("/api/resumo")
    def api_resumo():
        with atual.trava:
            mensagens = coordenador().enviar_resumo()
            salvar()
            mandar_para_whatsapp(mensagens)
            return jsonify(painel_da_tela())

    @app.post("/api/clima")
    def api_clima():
        with atual.trava:
            bastidores: list[str] = []
            coordenador().atualizar_clima(bastidores, forcar=True)
            salvar()
            dados = painel_da_tela()
            dados["aviso"] = " ".join(bastidores[-1:]) if bastidores else ""
            return jsonify(dados)

    @app.post("/api/cep")
    def api_cep():
        cep = (request.get_json(silent=True) or {}).get("cep", "")
        with atual.trava:
            ok, texto = coordenador().atualizar_cep(cep)
            atual.estado.emergencia = []
            salvar()
        if ok and segundo_plano:
            em_segundo_plano(atualizar_dados, True)
        with atual.trava:
            return resposta_painel(texto, 200 if ok else 400)

    @app.post("/api/contato")
    def api_contato():
        """Cada pessoa escolhe como quer receber as respostas: texto, áudio ou os dois (e muda quando quiser)."""
        dados_req = request.get_json(silent=True) or {}
        modo = dados_req.get("modo", "")
        with atual.trava:
            pessoa = atual.estado.pessoa(dados_req.get("pessoa", ""))
            if pessoa is None or modo not in ("texto", "voz", "texto_e_voz"):
                return jsonify({"erro": "Pessoa ou modo inválido."}), 400
            pessoa.contato = modo
            salvar()
            textos = {"texto": "só texto", "voz": "só áudio", "texto_e_voz": "texto e áudio"}
            return resposta_painel(f"{pessoa.nome} vai receber as respostas em {textos[modo]}.")

    @app.post("/api/emergencia")
    def api_emergencia():
        """Botão 🚨: acha o pronto-socorro mais perto de onde a pessoa está (localização do navegador) e avisa a
        família. A busca nos mapas acontece fora da trava, para a tela não congelar."""
        dados_req = request.get_json(silent=True) or {}
        remetente = dados_req.get("remetente", "")
        # O botão de emergência nunca é recusado por causa da localização: se ela vier quebrada (ou "nan"),
        # o Laço segue sem ela e usa o endereço da casa (achado na verificação de 30/11/2026).
        lat, lon = dispositivos.posicao(dados_req.get("lat"), dados_req.get("lon"))
        precisao = dispositivos.numero_ou_nada(dados_req.get("precisao")) if lat is not None else None
        with atual.trava:
            if atual.estado.pessoa(remetente) is None:
                return jsonify({"erro": "Pessoa desconhecida."}), 400
            prioridade = emergencia.prioridade(atual.estado)
        locais = None
        if lat is not None and lon is not None:
            try:
                locais = servicos.buscar_locais(lat, lon, "emergencia", prioridade).locais[:3]
            except ErroAPI as erro:
                log.warning("emergência: busca perto da localização falhou: %s", erro)
                locais = []
            completar_enderecos(locais, "emergencia (localização)")
        with atual.trava:
            mensagens = coordenador().emergencia_aqui(remetente, lat, lon, precisao, locais=locais)
            salvar()
            mandar_para_whatsapp(mensagens)
            return resposta_painel("Emergência: avisei a família e mostrei os serviços mais perto.")

    @app.post("/api/emergencia/resolver")
    def api_emergencia_resolver():
        """Botão "Já foi resolvida" do alerta fixado: fecha a emergência e avisa todo mundo."""
        dados_req = request.get_json(silent=True) or {}
        with atual.trava:
            estado = atual.estado
            pessoa = estado.pessoa(dados_req.get("pessoa", ""))
            if pessoa is None or pessoa.id == estado.idoso.id:
                return jsonify({"erro": "Quem marca como resolvida é alguém da rede de cuidado."}), 400
            mensagens = coordenador().resolver_emergencia(pessoa.id, "")
            salvar()
            mandar_para_whatsapp(mensagens)
            return resposta_painel("Emergência marcada como resolvida. Avisei todo mundo.")

    @app.post("/api/endereco")
    def api_endereco():
        """Número, complemento e ponto de referência da casa (o CEP não traz): entram na ficha do SAMU."""
        dados_req = request.get_json(silent=True) or {}
        with atual.trava:
            familia = atual.estado.familia
            numero = str(dados_req.get("numero", "")).strip()[:12]
            if not numero:
                return jsonify({"erro": "Informe o número da casa (ou s/n)."}), 400
            familia.numero = numero
            familia.complemento = str(dados_req.get("complemento", "")).strip()[:120] or None
            familia.referencia = str(dados_req.get("referencia", "")).strip()[:160] or None
            ficha.marcar(familia.saude, ficha.ENDERECO)
            atual.estado.pendencias = [p for p in atual.estado.pendencias
                                          if not (p.tipo == "ficha_saude" and p.dados.get("pergunta") == ficha.ENDERECO)]
            salvar()
            return resposta_painel(f"Endereço completo: {emergencia.endereco_completo(atual.estado)}.")

    @app.post("/api/relogio")
    def api_relogio():
        dados_req = request.get_json(silent=True) or {}
        with atual.trava:
            estado = atual.estado
            if dados_req.get("real"):
                estado.relogio_ajuste_segundos = 0
            else:
                try:
                    alvo = datetime.fromisoformat(dados_req.get("quando", "")).replace(tzinfo=TZ)
                except ValueError:
                    return jsonify({"erro": "Data e hora inválidas."}), 400
                estado.relogio_ajuste_segundos = (alvo - datetime.now(TZ)).total_seconds()
            salvar()
            rodar_rotina()
            return resposta_painel()

    # ------------------------------------------------------------------
    # Relógio e sensores (laco/dispositivos.py)
    # ------------------------------------------------------------------
    def evento_do_relogio(evento: dict):
        """Processa um evento do relógio (de verdade ou simulado). No SOS, a busca nos mapas acontece fora da trava."""
        if str(evento.get("tipo", "")).lower() == "sos" and evento.get("lat") is not None and evento.get("lon") is not None:
            try:
                lat, lon = float(evento["lat"]), float(evento["lon"])
                with atual.trava:
                    prioridade = emergencia.prioridade(atual.estado)
                locais = servicos.buscar_locais(lat, lon, "emergencia", prioridade).locais[:3]
                completar_enderecos(locais, "emergencia (relógio)")
                evento = {**evento, "_locais": locais}
            except (TypeError, ValueError, ErroAPI) as erro:
                log.warning("relógio: busca perto da localização falhou: %s", erro)
        with atual.trava:
            mensagens = dispositivos.receber(coordenador(), evento)
            salvar()
            mandar_para_whatsapp(mensagens)
            return mensagens

    @app.post("/api/dispositivos/evento")
    def api_dispositivo():
        """O relógio manda os eventos aqui: {"tipo": "queda" | "sos" | "sinais" | "status", ...}, com o token dele no
        cabeçalho "Authorization: Bearer <token>". Cada token é de uma família (gerado em Minha conta); o token do
        .env (LACO_TOKEN_RELOGIO) vale para a família de demonstração. Sem nenhum token, a rota fica fechada."""
        enviado = (request.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        familia_id = banco.familia_do_dispositivo(enviado)
        if familia_id is None and config.relogio_token and hmac.compare_digest(enviado, config.relogio_token):
            familia_id = ID_DEMO      # o token do .env é o relógio da família de demonstração
        if familia_id is None:
            if not config.relogio_token and not banco.tem_dispositivos():
                return jsonify({"erro": "Nenhum relógio cadastrado (crie um em Minha conta, ou "
                                        "LACO_TOKEN_RELOGIO no .env para a demonstração)."}), 404
            return jsonify({"erro": "Token do relógio inválido."}), 401
        casa = casas.obter(familia_id)
        if casa is None:
            return jsonify({"erro": "Família do relógio não encontrada."}), 404
        evento = request.get_json(silent=True)
        if not isinstance(evento, dict):
            return jsonify({"erro": "Mande um JSON com o campo tipo."}), 400
        evento.pop("_locais", None)
        marca = FAMILIA_ATUAL.set(casa)
        try:
            mensagens = evento_do_relogio(evento)
        except ValueError as erro:
            return jsonify({"erro": str(erro)}), 400
        finally:
            FAMILIA_ATUAL.reset(marca)
        return jsonify({"ok": True, "mensagens": len(mensagens)})

    @app.post("/api/simular-relogio")
    def api_simular_relogio():
        """Os botões do simulador na tela: o mesmo caminho de um relógio de verdade, para a demo e os testes."""
        acao = (request.get_json(silent=True) or {}).get("acao", "")
        avisos = {
            "queda": "O relógio mandou: possível queda. O Laço perguntou se ela está bem.",
            "sem_resposta": "Passou o prazo sem resposta: a família foi avisada como emergência.",
            "sos": "O relógio mandou: botão SOS. A família foi avisada.",
            "batimento_alto": "O relógio mandou duas medições de batimentos altos em repouso.",
            "oxigenacao_baixa": "O relógio mandou duas medições de oxigenação baixa.",
            "normal": "O relógio mandou uma medição normal.",
            "bateria_fraca": "O relógio avisou bateria fraca.",
        }
        if acao not in avisos:
            return jsonify({"erro": "Ação do simulador desconhecida."}), 400
        casa = atual.estado.endereco or {}
        local = {"lat": casa.get("lat"), "lon": casa.get("lon")} if casa.get("lat") is not None else {}
        try:
            if acao == "queda":
                evento_do_relogio({"tipo": "queda", **local})
            elif acao == "sem_resposta":
                with atual.trava:
                    q = atual.estado.queda_pendente
                    if q is None:
                        return jsonify({"erro": "Não há queda esperando resposta. Simule uma queda antes."}), 400
                    q.prazo = atual.estado.agora()
                    mensagens = dispositivos.checar_prazo(coordenador())
                    salvar()
                    mandar_para_whatsapp(mensagens)
            elif acao == "sos":
                evento_do_relogio({"tipo": "sos", **local})
            elif acao == "batimento_alto":
                for _ in range(2):
                    evento_do_relogio({"tipo": "sinais", "fc": 132, "spo2": 96, "em_repouso": True})
            elif acao == "oxigenacao_baixa":
                for _ in range(2):
                    evento_do_relogio({"tipo": "sinais", "fc": 84, "spo2": 87, "em_repouso": True})
            elif acao == "normal":
                evento_do_relogio({"tipo": "sinais", "fc": 74, "spo2": 97, "em_repouso": True, "bateria": 80,
                                   "no_pulso": True})
            elif acao == "bateria_fraca":
                evento_do_relogio({"tipo": "status", "bateria": 12, "no_pulso": True})
                with atual.trava:
                    rodar_rotina()
        except ValueError as erro:
            return jsonify({"erro": str(erro)}), 400
        with atual.trava:
            return resposta_painel(avisos[acao])

    @app.post("/api/reiniciar")
    def api_reiniciar():
        visita = atual.casa.id.startswith("visita-")
        with atual.trava:
            atual.estado = (banco.carregar(ID_DEMO) if visita else None) or armazenamento.estado_inicial(config)
            salvar()
        if segundo_plano and not visita:
            em_segundo_plano(atualizar_dados, True)
        with atual.trava:
            return resposta_painel()

    # ------------------------------------------------------------------
    # WhatsApp (opcional): a Meta chama estas rotas
    # ------------------------------------------------------------------
    @app.get("/webhook")
    def webhook_verificar():
        if not whatsapp:
            return "WhatsApp não configurado no .env", 404
        if (request.args.get("hub.mode") == "subscribe"
                and request.args.get("hub.verify_token") == config.whatsapp_verify_token):
            return request.args.get("hub.challenge", ""), 200
        return "Token de verificação errado", 403

    @app.post("/webhook")
    def webhook_receber():
        if not whatsapp:
            return "WhatsApp não configurado no .env", 404
        if not assinatura_valida(config.whatsapp_app_secret, request.get_data(),
                                 request.headers.get("X-Hub-Signature-256", "")):
            log.warning("WhatsApp: aviso recusado (assinatura ausente ou errada; confira WHATSAPP_APP_SECRET).")
            return "assinatura inválida", 403
        for item in extrair_mensagens(request.get_json(silent=True) or {}):
            if not item["id"] or item["id"] in ja_processadas:
                continue
            ja_processadas.add(item["id"])
            threading.Thread(target=processar_whatsapp, args=(item,), daemon=True).start()
        return "ok", 200  # a Meta precisa do "ok" rápido; o trabalho continua em segundo plano

    def processar_whatsapp(item: dict) -> None:
        """Cada número de WhatsApp pertence a uma família: a mensagem vai para a família certa."""
        casa, pessoa = casas.do_numero(item["de"])
        if pessoa is None:
            try:
                whatsapp.enviar_texto(item["de"], "Este número não está cadastrado em nenhuma família do Laço.")
            except Exception:  # noqa: BLE001
                log.exception("Erro ao responder um número desconhecido no WhatsApp")
            return
        marca = FAMILIA_ATUAL.set(casa)
        try:
            processar_whatsapp_da_familia(item, pessoa)
        finally:
            FAMILIA_ATUAL.reset(marca)

    def processar_whatsapp_da_familia(item: dict, pessoa: Pessoa) -> None:
        try:
            audio, mime = None, None
            if item["media_id"]:
                audio, mime = whatsapp.baixar_midia(item["media_id"])
            with atual.trava:
                prioridade = emergencia.prioridade(atual.estado)
                alertar = coordenador().emergencia_recente()
            if item.get("lat") is not None:
                # localização pelo clipe do WhatsApp: os serviços 24h mais perto de onde a pessoa está
                try:
                    locais = servicos.buscar_locais(item["lat"], item["lon"], "emergencia", prioridade).locais[:3]
                except ErroAPI as erro:
                    log.warning("WhatsApp: busca perto da localização falhou: %s", erro)
                    locais = []
                completar_enderecos(locais, "emergencia (WhatsApp)")
                with atual.trava:
                    msgs = coordenador().emergencia_aqui(pessoa.id, item["lat"], item["lon"], locais=locais,
                                                         alertar=alertar)
                    salvar()
                    mandar_para_whatsapp(msgs)
                return
            with atual.trava:
                resultado = coordenador().processar(pessoa.id, item["texto"], audio, mime)
                salvar()
                mandar_para_whatsapp(resultado.mensagens)
            depois(resultado)
        except Exception:  # noqa: BLE001 - não derrubar o servidor por uma mensagem
            log.exception("Erro ao processar mensagem do WhatsApp")

    return app


# ----------------------------------------------------------------------
# Segurança
# ----------------------------------------------------------------------
def assinatura_valida(segredo: str, corpo: bytes, cabecalho: str) -> bool:
    """A Meta assina cada aviso do WhatsApp com a chave secreta do app (HMAC-SHA256). Sem a chave no .env, o Laço
    recusa os avisos: assim ninguém consegue se passar pelo WhatsApp e mandar mensagens falsas."""
    if not segredo or not cabecalho.startswith("sha256="):
        return False
    esperado = hmac.new(segredo.encode(), corpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, cabecalho.removeprefix("sha256="))


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
       "form-action 'self'")


def proteger(app: Flask, config: Config) -> None:
    """As proteções da tela e da API:
    - senha opcional (LACO_SENHA no .env), menos para o WhatsApp, que tem a assinatura própria;
    - pedidos de outros sites são recusados (um site malicioso não consegue mandar mensagens pelo seu navegador);
    - limite de mensagens por minuto (protege a cota da IA);
    - cabeçalhos de segurança (o navegador só roda o código do próprio Laço, a tela não abre dentro de outro site);
    - erros sem detalhes internos."""
    pedidos: dict[str, deque] = defaultdict(deque)
    trava = threading.Lock()

    @app.before_request
    def conferir():
        if request.path.startswith("/webhook") or request.path == "/api/dispositivos/evento":
            return None          # a Meta e o relógio se identificam de outro jeito (assinatura e token)
        if config.senha_painel:
            auth = request.authorization
            if not auth or not hmac.compare_digest(auth.password or "", config.senha_painel):
                return Response("Laço: digite a senha (qualquer usuário).", 401,
                                {"WWW-Authenticate": 'Basic realm="Laco", charset="UTF-8"'})
        if request.method == "POST":
            origem = request.headers.get("Origin") or request.headers.get("Referer") or ""
            if origem and origem.split("//", 1)[-1].split("/", 1)[0] != request.host:
                return jsonify({"erro": "Pedido de outro site recusado."}), 403
            if request.path in ("/api/mensagem", "/api/emergencia"):
                agora = time.monotonic()
                with trava:
                    fila = pedidos[request.remote_addr or "-"]
                    while fila and agora - fila[0] > 60:
                        fila.popleft()
                    if len(fila) >= max(1, config.limite_mensagens_minuto) and request.path != "/api/emergencia":
                        return jsonify({"erro": "Muitas mensagens em pouco tempo. Espere um minutinho."}), 429
                    fila.append(agora)
        return None

    @app.after_request
    def cabecalhos(resposta):
        resposta.headers.setdefault("Content-Security-Policy", CSP)
        resposta.headers.setdefault("X-Content-Type-Options", "nosniff")
        resposta.headers.setdefault("X-Frame-Options", "DENY")
        resposta.headers.setdefault("Referrer-Policy", "same-origin")   # outros sites não recebem o endereço; formulários do próprio Laço mandam a origem certa
        resposta.headers.setdefault("Permissions-Policy", "geolocation=(self), microphone=(self), camera=()")
        if request.path.startswith("/api/"):
            resposta.headers.setdefault("Cache-Control", "no-store")   # dados de saúde não ficam no cache
        return resposta

    @app.errorhandler(413)
    def grande_demais(_erro):
        return jsonify({"erro": "Arquivo grande demais (máximo de 16 MB)."}), 413

    @app.errorhandler(500)
    def erro_interno(_erro):
        log.exception("Erro interno")
        return jsonify({"erro": "Algo deu errado aqui dentro. Tente de novo; se continuar, reinicie o Laço."}), 500


# ----------------------------------------------------------------------
# O que a tela mostra (painel)
# ----------------------------------------------------------------------
def emergencia_aberta(estado: Estado, agora) -> Optional[dict]:
    """A emergência que está aberta (fica fixada no topo das conversas até alguém dizer que foi resolvida)."""
    e = estado.emergencia_aberta
    if e is None:
        return None
    quem = estado.pessoa(e.por)
    return {"desde": fmt_hora(e.desde.time()), "motivo": e.motivo, "por": quem.nome if quem else "",
            "minutos": int((agora - e.desde).total_seconds() // 60), "idoso": estado.idoso.id}


def situacao_atividade(estado: Estado, hoje) -> str:
    """Como está a atividade de hoje: feita, adiada (para que horas) ou ela descansou."""
    eventos = estado.eventos
    if f"{hoje}:atividade_feita" in eventos:
        return "feita hoje ✅"
    if f"{hoje}:atividade_pulada" in eventos:
        return "hoje ela descansou"
    if f"{hoje}:atividade_adiada" in eventos:
        return f"adiada para as {eventos[f'{hoje}:atividade_adiada']}"
    return ""


def painel(estado: Estado, coordenador: Coordenador, ia: ClienteIA, config: Config,
           whatsapp: Optional[WhatsApp] = None, rotina_ativa: Optional[bool] = None) -> dict:
    agora = estado.agora()
    hoje = agora.date()
    if rotina_ativa is None:
        rotina_ativa = config.rotina_automatica if estado.rotina_ativa is None else estado.rotina_ativa

    def nome(pid: Optional[str]) -> str:
        p = estado.pessoa(pid) if pid else None
        return p.nome if p else ""

    pessoas = [{
        "id": p.id, "nome": p.nome, "papel": p.papel, "papel_texto": PAPEIS[p.papel], "parentesco": p.parentesco,
        "tarefas": estado.placar.get(p.id, 0), "whatsapp": bool(p.whatsapp), "contato": p.contato, "artigo": p.artigo,
    } for p in estado.familia.pessoas]

    mensagens = [{
        "id": m.id, "de": m.de, "para": m.para, "texto": m.texto, "tipo": m.tipo, "audio": m.audio,
        "grupo": m.grupo or "", "voz": m.voz, "fala": m.fala or "",
        "hora": m.quando.strftime("%H:%M"),
        "dia": fmt_data(m.quando.date(), hoje), "bastidores": m.bastidores,
    } for m in estado.mensagens]

    ordem = {"consulta": 0, "exame": 0, "saida": 0, "tarefa": 1, "compra": 1, "duvida_medica": 2}
    itens = sorted((i for i in estado.itens if i.status != "cancelado"),
                   key=lambda i: (ordem.get(i.tipo, 3), i.data or hoje + timedelta(days=999), i.hora or datetime.min.time()))
    plano = [{
        "id": i.id, "tipo": i.tipo, "rotulo": i.rotulo[:1].upper() + i.rotulo[1:],
        "quando": fmt_quando(i.data, i.hora, hoje), "local": i.local or "", "levar": i.levar,
        "acompanhante": nome(i.acompanhante), "status": i.status, "status_texto": STATUS[i.status],
        "faltando": i.precisa_de, "duvidas": i.duvidas,
    } for i in itens]

    pendencias = [{"para": nome(p.para), "para_id": p.para, "pergunta": p.pergunta, "tipo": p.tipo,
                   "pergunta_id": p.dados.get("pergunta", "")} for p in estado.pendencias]
    # um assunto de cada vez: o que está esperando a pessoa ficar livre
    fila = [{"para": nome(a.pessoa), "para_id": a.pessoa, "assunto": a.rotulo, "desde": fmt_hora(a.desde.time()),
             "motivo": a.motivo} for a in estado.fila]

    # agenda: os remédios viram uma linha por dia; os lembretes de consulta aparecem um a um
    linhas_agenda: list[tuple] = []
    remedios_por_dia: dict = {}
    atividade_por_dia: dict = {}
    for l in coordenador.agenda():
        if l.tipo == "remedio":
            remedios_por_dia.setdefault(l.quando.date(), []).append(l)
        elif l.tipo == "atividade":
            atividade_por_dia[l.quando.date()] = l
        else:
            linhas_agenda.append((l.quando, {
                "quando": f"{fmt_data(l.quando.date(), hoje)}, {fmt_hora(l.quando.time())}",
                "para": ", ".join(nome(pid) for pid in l.para), "texto": l.texto, "tipo": l.tipo}))
    for dia in sorted(set(remedios_por_dia) | set(atividade_por_dia)):
        doses = remedios_por_dia.get(dia, [])
        partes = []
        if doses:
            partes.append("💊 Remédios: " + "; ".join(f"{fmt_hora(d.quando.time())} ({d.texto.split(': ', 1)[-1]})"
                                                    for d in doses))
        ativ = atividade_por_dia.get(dia)
        if ativ:
            partes.append(f"🏃 Atividade às {fmt_hora(ativ.quando.time())} ({ativ.texto.split(': ', 1)[-1]})")
        primeiro = min([d.quando for d in doses] + ([ativ.quando] if ativ else []))
        linhas_agenda.append((primeiro, {"quando": fmt_data(dia, hoje), "para": estado.idoso.nome,
                                         "texto": " · ".join(partes), "tipo": "remedio"}))
    agenda = [linha for _, linha in sorted(linhas_agenda, key=lambda x: x[0])][:8]

    def locais(lista):
        return [{"nome": l.nome, "categoria": l.categoria, "distancia": fmt_distancia(l.distancia_m),
                 "endereco": l.endereco or "", "telefone": l.telefone or "", "h24": provavel_24h(l),
                 "nota": l.nota, "avaliacoes": l.avaliacoes, "link": l.link or "", "fonte": l.fonte}
                for l in lista]

    cidade = (estado.endereco or {}).get("cidade", "")

    def farmacias_agora():
        """Farmácias na ordem da hora (24h, abertas, sem horário, fechadas), com a situação de cada uma."""
        abertas, fechadas = farmacias_para_agora(estado.farmacias, agora, quantos=len(estado.farmacias))
        saida = []
        for f in abertas + fechadas:
            item = locais([f.local])[0]
            busca = quote_plus(" ".join(x for x in (f.local.nome, f.local.endereco or "", cidade) if x))
            item.update({"situacao": f.situacao, "situacao_texto": f.texto, "h24": f.situacao == "24h",
                         "link": f.local.link if f.local.fonte == "Google Maps" and f.local.link
                         else f"https://www.google.com/maps/search/?api=1&query={busca}"})
            saida.append(item)
        return saida

    casa_mapa = estado.endereco or {}

    doses = []
    for d in rem.garantir_doses(estado, hoje):
        por = juntar([nome(pid) for pid in d.confirmado_por])
        texto = STATUS_DOSE[d.status] + (f" por {por}" if d.status == "confirmada" and por else "")
        if d.status in ("lembrada", "idosa_disse", "nao_tomou") and d.cobrancas:
            texto += f" ({d.cobrancas} cobrança{'s' if d.cobrancas > 1 else ''})"
        doses.append({"horario": fmt_hora(rem.hora_de(d.horario)), "remedios": juntar(d.remedios),
                      "status": d.status, "texto": texto})

    estoque = []
    for r in estado.familia.remedios:
        proj = rem.projecao(estado, r, agora)
        if proj is None:
            estoque.append({"nome": r.nome, "para_que": r.para_que, "texto": "sem contagem de estoque", "alerta": False,
                            "unidades": ""})
            continue
        alerta = rem.precisa_comprar(proj, config.dias_aviso_estoque)
        if proj.falta_em is None:
            resumo = "dá para mais de 3 meses"
        elif proj.dias_ate_acabar == 0:
            resumo = "falta para a dose de hoje"
        else:
            ultimo = fmt_data(rem.ultimo_dia(proj), hoje)
            resumo = f"acaba em {proj.dias_ate_acabar} dia{'s' if proj.dias_ate_acabar != 1 else ''} (dá até {ultimo})"
        if proj.reserva:
            resumo += f" · {proj.reserva:g} de reserva"
        estoque.append({"nome": r.nome, "para_que": r.para_que, "texto": resumo, "alerta": alerta,
                        "unidades": rem.fmt_unidades(proj.unidades, r.unidade or "comprimido"),
                        "por_caixa": r.unidades_por_caixa,
                        "embalagem": f"caixa com {r.unidades_por_caixa}" if r.unidades_por_caixa else ""})
    for sup in estado.familia.suprimentos:
        conta = compras.projecao_suprimento(sup, agora, estado.reserva_dias_suprimento)
        if conta is None:
            estoque.append({"nome": sup.nome, "para_que": "", "texto": "sem contagem", "alerta": False, "unidades": "",
                            "embalagem": ""})
            continue
        sobra, dias_sup = conta.sobra, conta.dias
        if conta.ultimo_dia is None:
            resumo = "comprar hoje (já está na reserva)" if sobra >= 1 else "acabou, pelas contas"
        else:
            resumo = (f"acaba em {dias_sup} dia{'s' if dias_sup != 1 else ''} "
                      f"(dá até {fmt_data(conta.ultimo_dia, hoje)})")
        if conta.reserva:
            resumo += f" · {conta.reserva:g} de reserva"
        estoque.append({"nome": sup.nome, "para_que": "", "texto": f"{resumo} · uso de {sup.uso_por_dia:g} por dia",
                        "alerta": dias_sup <= config.dias_aviso_estoque,
                        "unidades": "cerca de " + compras.fmt_suprimento(sup, sobra),
                        "embalagem": f"pacote com {sup.por_pacote}" if sup.por_pacote else ""})

    perfil = estado.familia.saude
    plano_ativ = estado.plano_atividade
    plano_dados = None
    if plano_ativ:
        plano_dados = {
            "nivel": plano_ativ.nivel, "minutos": atividade.minutos_semana(plano_ativ), "cuidados": plano_ativ.cuidados,
            "horario": atividade.fmt_horario_plano(plano_ativ),
            "hoje": situacao_atividade(estado, hoje),
            "aviso": atividade.AVISO_PLANO, "parar": atividade.SINAIS_PARAR,
            "dias": [{"dia": DIAS_SEMANA[d.dia_semana].capitalize(), "hoje": d.dia_semana == hoje.weekday(),
                      "horario": d.horario,
                      "atividades": [atividade.ATIVIDADES[a].nome for a in d.atividades if a in atividade.ATIVIDADES]}
                     for d in plano_ativ.dias],
        }
    triagem = {
        "liberacao": {"sim": "liberou", "nao": "não liberou", "nao_sei": "não sabem"}.get(perfil.liberacao_atividade or "", ""),
        "mobilidade": {"sozinha": "anda sozinha", "com_apoio": "anda com apoio", "nao_anda": "não anda"}.get(perfil.mobilidade or "", ""),
        "quedas": "" if perfil.quedas_no_ano is None else ("caiu no último ano" if perfil.quedas_no_ano else "sem quedas no último ano"),
        "pendente": any(p.tipo in ("triagem_atividade", "ficha_saude") for p in estado.pendencias),
    }

    ficha_dados = {
        "linhas": [{"rotulo": r, "valor": v} for r, v in ficha.linhas_ficha(perfil, estado.idoso)]
                  + ([{"rotulo": "Gosta de (memória)", "valor": "; ".join(estado.idoso.gostos)}]
                     if estado.idoso.gostos else []),
        "pontos": ficha.pontos_de_atencao(perfil, estado.idoso),
        "falta": ficha.faltando(perfil),
        "completa": perfil.ficha_completa,
        "pendente": any(p.tipo in ("ficha_saude", "triagem_atividade") for p in estado.pendencias),
        "aviso": ficha.AVISO_FICHA,
    }

    saida_dados = None
    plano_saida = saidas.proximo_plano(estado, agora, config.limite_calor)
    if plano_saida is not None:
        item_saida = plano_saida.item
        caminho = (f"{plano_saida.minutos_ida} min de caminho ({fmt_distancia(plano_saida.distancia_m)})"
                   if plano_saida.distancia_m is not None else
                   f"{plano_saida.minutos_ida} min de caminho (endereço não achado no mapa: confirme)")
        saida_dados = {
            "titulo": item_saida.rotulo[:1].upper() + item_saida.rotulo[1:],
            "quando": fmt_quando(item_saida.data, item_saida.hora, hoje), "local": item_saida.local or "",
            "quem": plano_saida.acompanhante.nome if plano_saida.acompanhante else "",
            "sair": fmt_hora(plano_saida.hora_sair) if plano_saida.hora_sair else "",
            "caminho": caminho, "tempo_fora": fmt_duracao(plano_saida.tempo_fora_min),
            "limite": fmt_duracao(plano_saida.limite_min) if plano_saida.limite_min else "",
            "passa_do_limite": plano_saida.passa_do_limite,
            "paradas": [f"Comprar {juntar(p.itens)}{' na ' + p.local.nome if p.local else ''}: {p.como}"
                        for p in plano_saida.paradas],
            "antes": [a[:1].upper() + a[1:] for a in plano_saida.antes],
            "levar": plano_saida.levar, "cuidados": plano_saida.cuidados,
        }

    clima = [{
        "dia": fmt_data(d.data, hoje),
        "max": None if d.temp_max is None else round(d.temp_max),
        "min": None if d.temp_min is None else round(d.temp_min),
        "sensacao_max": None if d.sensacao_max is None else round(d.sensacao_max),
        "uv": texto_uv(d.uv_max),
        "uv_alto": uv_alto(d),
        "feriado": (feriados.rotulo(feriados.no_dia(estado, d.data)) if feriados.no_dia(estado, d.data) else ""),
        "alertas": d.alertas,
    } for d in estado.clima if d.data >= hoje]
    ar = None
    if estado.ar is not None and abs(agora - estado.ar.quando) <= timedelta(hours=6):
        ar = {"indice": estado.ar.indice, "texto": texto_ar(estado.ar.indice), "ruim": ar_ruim(estado.ar, agora)}
    proximos_feriados = [{"dia": fmt_data(f.data, hoje), "nome": feriados.rotulo(f)}
                         for f in feriados.entre(estado, hoje, hoje + timedelta(days=30))]

    diario = [{"hora": fmt_hora(r.quando.time()), "por": nome(r.por), "tipo": r.tipo, "texto": r.texto}
              for r in estado.diario if r.quando.date() == hoje]

    endereco = estado.endereco or {}
    return {
        "ia": ia.descricao,
        "simulado": isinstance(ia, ClienteSimulado),
        "ia_pedida": config.ia,
        "whatsapp": bool(whatsapp),
        "whatsapp_erros": whatsapp.erros if whatsapp else [],
        "agora": agora.strftime("%Y-%m-%dT%H:%M"),
        "agora_texto": f"{DIAS_SEMANA[agora.weekday()]}, {agora:%d/%m/%Y}, {fmt_hora(agora.time())}",
        "relogio_ajustado": abs(estado.relogio_ajuste_segundos) > 60,
        "familia": {
            "nome_laco": estado.familia.nome_laco,
            "idoso": estado.idoso.nome,
            "responsavel": estado.responsavel.id,
            "cep": fmt_cep(estado.familia.cep),
            "endereco": ", ".join(x for x in (endereco.get("logradouro"), endereco.get("bairro"),
                                              endereco.get("cidade")) if x),
            "numero": estado.familia.numero or "", "complemento": estado.familia.complemento or "",
            "referencia": estado.familia.referencia or "",
            "endereco_completo": emergencia.endereco_completo(estado),
        },
        "pessoas": pessoas,
        "mensagens": mensagens,
        "plano": plano,
        "pendencias": pendencias,
        "agenda": agenda,
        "calendario": [{"dia": d["dia"], "hoje": d["hoje"], "itens": d["itens"]}
                       for d in calendario_semana(estado, agora)],
        "farmacias": farmacias_agora(),
        "farmacias_google": (link_google_farmacias(casa_mapa["lat"], casa_mapa["lon"])
                             if casa_mapa.get("lat") is not None else ""),
        "farmacias_fonte": estado.farmacias_fonte,
        "servicos_saude": locais(estado.servicos_saude),
        "doses": doses,
        "estoque": estoque,
        "plano_atividade": plano_dados,
        "triagem": triagem,
        "ficha": ficha_dados,
        "saida": saida_dados,
        "emergencia": emergencia.cartao(estado),
        "emergencia_aberta": emergencia_aberta(estado, agora),
        "rotina": {"ativa": rotina_ativa, "intervalo": config.intervalo_cobranca_min},
        "google_maps": bool(config.google_maps_chave),
        "clima": clima,
        "ar": ar,
        "feriados": proximos_feriados,
        "feriados_fonte": feriados.fonte(estado),
        "fila": fila,
        "diario": diario,
        "limites_clima": {"calor": config.limite_calor, "frio": config.limite_frio},
        "relogio": dados_relogio(estado, agora, config),
    }


def dados_relogio(estado: Estado, agora: datetime, config: Config) -> dict:
    """O cartão do relógio na tela: aparelho, últimas medições, limites e queda esperando resposta."""
    r = estado.relogio
    ultimas = {}
    for leitura in reversed(estado.sinais):
        if leitura.tipo not in ultimas:
            ultimas[leitura.tipo] = leitura

    def medida(tipo: str):
        l = ultimas.get(tipo)
        if l is None:
            return None
        return {"valor": round(l.valor), "hora": fmt_hora(l.quando.time()),
                "dia": fmt_data(l.quando.date(), agora.date()), "repouso": l.em_repouso}

    desde = agora - timedelta(hours=24)
    serie = [{"hora": l.quando.strftime("%H:%M"), "valor": round(l.valor)}
             for l in estado.sinais if l.tipo == "fc" and l.quando >= desde][-48:]
    q = estado.queda_pendente
    lim = estado.limites
    return {
        "conectado": r is not None,
        "bateria": r.bateria if r else None,
        "no_pulso": r.no_pulso if r else None,
        "ultimo_contato": fmt_hora(r.ultimo_contato.time()) if r and r.ultimo_contato else "",
        "fc": medida("fc"),
        "spo2": medida("spo2"),
        "serie_fc": serie,
        "limites": {"fc_min": lim.fc_min, "fc_max": lim.fc_max, "spo2_min": lim.spo2_min,
                    "definido_por": lim.definido_por},
        "queda": ({"desde": fmt_hora(q.desde.time()),
                   "segundos": max(0, int((q.prazo - agora).total_seconds()))} if q else None),
        "rota_real": bool(config.relogio_token),
    }


def app_publico() -> Flask:
    """O Laço num servidor da internet (Render, com gunicorn): mesma configuração do .env/variáveis de ambiente,
    com a rotina e a busca de mapas e clima ligadas. Use um processo só (-w 1): o estado fica na memória."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return criar_app(carregar_config(), segundo_plano=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    configuracao = carregar_config()
    aplicativo = criar_app(configuracao, segundo_plano=True)
    cliente = criar_cliente(configuracao)
    print("\n  Laço — MVP da Global Solution")
    print(f"  IA: {cliente.descricao}")
    if isinstance(cliente, ClienteSimulado):
        print("  ATENÇÃO: sem chave de IA no .env, rodando em modo simulado (só entende o roteiro da demo).")
    if configuracao.whatsapp_ativo:
        print("  WhatsApp: ligado (rota /webhook)")
    print(f"\n  Abra no navegador: http://localhost:{configuracao.porta}\n")
    aplicativo.run(host="127.0.0.1", port=configuracao.porta, debug=False, threaded=True)
