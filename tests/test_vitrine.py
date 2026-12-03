"""Vitrine (demonstração online): cada visitante com a sua cópia da família fictícia e a IA com limite por dia."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import app as modulo_app
from laco.banco import ID_DEMO, Banco
from laco.config import Config
from laco.llm import ClienteGemini, ClienteSimulado, ClienteVitrine, ErroIA, criar_cliente

from conftest import ServicosFalsos


def vitrine(tmp_path, **extra):
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json", vitrine=True,
                    **extra)
    aplicativo = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado())
    return config, aplicativo


def test_cada_visitante_tem_a_sua_familia(tmp_path):
    config, aplicativo = vitrine(tmp_path)
    ana, bruno = aplicativo.test_client(), aplicativo.test_client()
    ana.post("/api/endereco", json={"numero": "45"})
    assert ana.get("/api/estado").get_json()["familia"]["numero"] == "45"
    assert bruno.get("/api/estado").get_json()["familia"]["numero"] != "45"     # cópia separada
    banco = Banco(config.caminho_banco)
    assert banco.carregar(ID_DEMO).familia.numero != "45"                       # a demo original fica limpa
    assert len(banco.visitas()) == 2


def test_cookie_da_visita_e_protegido(tmp_path):
    _, aplicativo = vitrine(tmp_path)
    resposta = aplicativo.test_client().get("/api/estado")
    cookie = resposta.headers["Set-Cookie"]
    assert cookie.startswith("laco_visita=visita-") and "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert resposta.get_json()["vitrine"] is True


def test_sem_contas_na_vitrine(tmp_path):
    _, aplicativo = vitrine(tmp_path)
    cliente = aplicativo.test_client()
    for rota in ("/entrar", "/criar-conta", "/conta"):
        assert cliente.get(rota).status_code == 302
    assert cliente.post("/criar-conta", data={"email": "x@exemplo.com"}).status_code == 302


def test_visitas_antigas_e_em_excesso_sao_apagadas(tmp_path):
    config, aplicativo = vitrine(tmp_path, visitas_max=3)
    for _ in range(5):
        aplicativo.test_client().get("/api/estado")
    banco = Banco(config.caminho_banco)
    assert len(banco.visitas()) == 3
    mais_antiga = banco.visitas()[0]["id"]
    with banco._conexao() as con:                                                # envelhece uma visita
        con.execute("UPDATE familias SET criada_em = ? WHERE id = ?",
                    ((datetime.now(timezone.utc) - timedelta(hours=4)).isoformat(), mais_antiga))
    aplicativo.test_client().get("/api/estado")
    assert all(datetime.fromisoformat(v["criada_em"]) > datetime.now(timezone.utc) - timedelta(hours=3)
               for v in banco.visitas())


def test_reiniciar_a_visita_volta_a_copia_da_demo(tmp_path):
    _, aplicativo = vitrine(tmp_path)
    cliente = aplicativo.test_client()
    cliente.post("/api/endereco", json={"numero": "45"})
    cliente.post("/api/reiniciar")
    assert cliente.get("/api/estado").get_json()["familia"]["numero"] != "45"


# --- IA com limite por dia -------------------------------------------------------------------------------------
class IAQueConta(ClienteSimulado):
    nome, modelo = "Gemini", "teste"

    def __init__(self, erro=None):
        self.chamadas, self.erro = 0, erro

    def gerar_json(self, sistema, usuario):
        self.chamadas += 1
        if self.erro:
            raise ErroIA(self.erro)
        return '{"itens": []}'


def test_limite_do_dia_passa_para_o_simulado():
    real = IAQueConta()
    ia = ClienteVitrine(real, limite_dia=2, hoje=lambda: date(2026, 12, 3))
    for _ in range(5):
        ia.gerar_json("s", "MENSAGEM:\n<<<\noi\n>>>")
    assert real.chamadas == 2 and ia.simulado_agora
    assert "limite de IA de hoje" in ia.descricao


def test_limite_do_google_desliga_a_ia_ate_o_dia_seguinte():
    dia = [date(2026, 12, 3)]
    real = IAQueConta(erro="Gemini: limite de uso atingido. Espere um minuto e tente de novo.")
    ia = ClienteVitrine(real, limite_dia=100, hoje=lambda: dia[0])
    ia.gerar_json("s", "MENSAGEM:\n<<<\noi\n>>>")              # não quebra: responde no modo simulado
    ia.gerar_json("s", "MENSAGEM:\n<<<\noi\n>>>")
    assert real.chamadas == 1 and ia.simulado_agora
    dia[0] = date(2026, 12, 4)
    real.erro = None
    ia.gerar_json("s", "MENSAGEM:\n<<<\noi\n>>>")
    assert real.chamadas == 2 and not ia.simulado_agora


def test_vitrine_com_chave_usa_ia_com_limite_e_sem_chave_fica_simulada():
    com_chave = Config(ia="gemini", gemini_chave="x", vitrine=True, limite_ia_dia=50)
    assert isinstance(criar_cliente(com_chave), ClienteVitrine)
    assert isinstance(criar_cliente(Config(ia="gemini", gemini_chave="", vitrine=True)), ClienteSimulado)
    assert isinstance(criar_cliente(Config(ia="gemini", gemini_chave="x")), ClienteGemini)


def test_pagina_robos_e_saude_nao_criam_visitas(tmp_path):
    config, aplicativo = vitrine(tmp_path)
    cliente = aplicativo.test_client()
    assert cliente.get("/").status_code == 200
    assert cliente.get("/saude").get_json() == {"ok": True}
    assert "Disallow: /api/" in cliente.get("/robots.txt").get_data(as_text=True)
    assert Banco(config.caminho_banco).visitas() == []


def test_tela_nao_fica_esperando_familia_ocupada(tmp_path):
    """Se a família está ocupada (a IA pensando), a pergunta da tela volta logo com "ocupado"."""
    import threading
    _, aplicativo = vitrine(tmp_path)
    cliente = aplicativo.test_client()
    cliente.get("/api/estado")
    casa = next(c for c in aplicativo.extensions["laco_casas"]._casas.values() if c.id.startswith("visita-"))
    pronto, soltar = threading.Event(), threading.Event()

    def segura():
        with casa.trava:
            pronto.set()
            soltar.wait(5)
    threading.Thread(target=segura).start()
    pronto.wait(2)
    resposta = cliente.get("/api/estado")
    soltar.set()
    assert resposta.status_code == 503 and resposta.get_json() == {"ocupado": True}
    assert cliente.get("/api/estado").status_code == 200


def test_tarefas_automaticas_ligam_no_primeiro_pedido(tmp_path):
    """No servidor da internet, a rotina liga dentro do processo que atende a tela (não antes da cópia)."""
    import threading
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json", vitrine=True)
    aplicativo = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado(), segundo_plano=True)
    def quantas():
        return sum(1 for t in threading.enumerate() if t.name in ("laco-rotina", "laco-dados"))
    antes = quantas()
    aplicativo.test_client().get("/saude")
    assert quantas() == antes + 2
    aplicativo.test_client().get("/saude")
    assert quantas() == antes + 2                                         # liga uma vez só


def test_banco_destrava_depois_de_copiar_o_processo(tmp_path):
    """Uma trava fechada no momento da cópia do processo (fork) não trava a cópia."""
    import os
    import signal
    banco = Banco(tmp_path / "laco.db")
    banco._trava.acquire()                # alguém usando o banco na hora da cópia
    pid = os.fork()
    if pid == 0:                          # a cópia
        signal.alarm(5)
        try:
            banco.ids_familias()
            os._exit(0)
        except BaseException:
            os._exit(1)
    banco._trava.release()
    _, situacao = os.waitpid(pid, 0)
    assert os.WIFEXITED(situacao) and os.WEXITSTATUS(situacao) == 0
