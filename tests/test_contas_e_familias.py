"""Banco de dados, contas e várias famílias: cada família só vê o que é dela."""
from __future__ import annotations

import json
import re

import app as modulo_app
from laco.banco import ID_DEMO, Banco
from laco.config import Config
from laco.estado import familia_nova, estado_inicial
from laco.llm import ClienteSimulado

from conftest import ServicosFalsos


def criar(tmp_path, **extra):
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json", **extra)
    aplicativo = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado())
    return config, aplicativo.test_client()


def nova_conta(cliente, email="carla@exemplo.com", senha="cuidado123", idoso="Dona Lúcia", nome="Carla Souza"):
    return cliente.post("/criar-conta", data={
        "nome": nome, "parentesco": "filha", "email": email, "senha": senha, "senha2": senha,
        "idoso": idoso, "idoso_genero": "mulher", "cep": "04101000"})


# ----------------------------------------------------------------------
# Banco
# ----------------------------------------------------------------------
def test_banco_guarda_e_devolve_a_familia(tmp_path):
    banco = Banco(tmp_path / "laco.db")
    estado = familia_nova("Carla", "filha", "Dona Lúcia", True, "04101-000")
    fid = banco.criar_familia(estado)
    estado.familia.numero = "120"
    banco.salvar(fid, estado)
    lido = banco.carregar(fid)
    assert lido.familia.numero == "120" and lido.idoso.nome == "Dona Lúcia"
    assert fid in banco.ids_familias()


def test_senha_nunca_fica_guardada(tmp_path):
    banco = Banco(tmp_path / "laco.db")
    banco.criar_conta("Ana@Exemplo.com ", "Ana", "minhasenha1")
    conteudo = (tmp_path / "laco.db").read_bytes()
    assert b"minhasenha1" not in conteudo
    assert banco.conferir_senha("ana@exemplo.com", "minhasenha1")["nome"] == "Ana"   # e-mail sem maiúsculas
    assert banco.conferir_senha("ana@exemplo.com", "errada") is None
    assert banco.conferir_senha("ninguem@exemplo.com", "minhasenha1") is None


def test_token_de_sessao_e_de_relogio_so_o_resumo_fica_no_banco(tmp_path):
    banco = Banco(tmp_path / "laco.db")
    fid = banco.criar_familia(familia_nova("Carla", "filha", "Dona Lúcia", True, "04101-000"))
    conta = banco.criar_conta("carla@exemplo.com", "Carla", "cuidado123")
    banco.ligar(conta, fid, "carla")
    sessao = banco.abrir_sessao(conta, fid)
    relogio = banco.criar_dispositivo(fid, "Galaxy Watch")
    conteudo = (tmp_path / "laco.db").read_bytes() + (tmp_path / "laco.db-wal").read_bytes() \
        if (tmp_path / "laco.db-wal").exists() else (tmp_path / "laco.db").read_bytes()
    assert sessao.encode() not in conteudo and relogio.encode() not in conteudo
    assert banco.sessao(sessao)["familia_id"] == fid
    assert banco.familia_do_dispositivo(relogio) == fid
    banco.fechar_sessao(sessao)
    assert banco.sessao(sessao) is None


def test_familia_nova_comeca_do_zero(tmp_path):
    estado = familia_nova("Carla Souza", "filha", "Dona Lúcia", True, "04101-000")
    assert estado.familia.nome_laco == "Laço da Dona Lúcia"
    assert [p.papel for p in estado.familia.pessoas] == ["responsavel", "idoso"]
    assert estado.responsavel.nome == "Carla" and estado.familia.remedios == []


# ----------------------------------------------------------------------
# Demo continua como antes
# ----------------------------------------------------------------------
def test_sem_login_abre_a_demo_como_antes(tmp_path):
    _, cliente = criar(tmp_path)
    dados = cliente.get("/api/estado").get_json()
    assert dados["familia"]["demo"] is True and dados["conta"] is None
    assert dados["familia"]["idoso"] == "Dona Maria"


def test_demo_antiga_do_arquivo_vai_para_o_banco(tmp_path):
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json")
    antigo = estado_inicial(config)
    antigo.familia.numero = "777"
    (tmp_path / "estado.json").write_text(antigo.model_dump_json(), encoding="utf-8")
    _, cliente = criar(tmp_path)
    assert cliente.get("/api/estado").get_json()["familia"]["numero"] == "777"
    assert (tmp_path / "laco.db").exists()


def test_demo_fica_salva_no_banco_depois_de_fechar(tmp_path):
    _, cliente = criar(tmp_path)
    cliente.post("/api/endereco", json={"numero": "45"})
    _, cliente2 = criar(tmp_path)           # "fechou e abriu" o Laço
    assert cliente2.get("/api/estado").get_json()["familia"]["numero"] == "45"


# ----------------------------------------------------------------------
# Contas
# ----------------------------------------------------------------------
def test_criar_conta_entra_na_familia_nova(tmp_path):
    _, cliente = criar(tmp_path)
    resposta = nova_conta(cliente)
    assert resposta.status_code == 302
    assert "HttpOnly" in resposta.headers["Set-Cookie"] and "SameSite=Lax" in resposta.headers["Set-Cookie"]
    dados = cliente.get("/api/estado").get_json()
    assert dados["familia"]["demo"] is False
    assert dados["familia"]["idoso"] == "Dona Lúcia" and dados["conta"]["nome"] == "Carla Souza"
    assert [p["nome"] for p in dados["pessoas"]] == ["Carla", "Dona Lúcia"]


def test_conversa_numa_familia_nova_funciona(tmp_path):
    _, cliente = criar(tmp_path)
    nova_conta(cliente)
    dados = cliente.post("/api/mensagem", data={"remetente": "carla", "texto": "Oi, tudo bem?"}).get_json()
    assert "erro" not in dados
    assert any(m["para"] == "carla" and m["de"] == "laco" for m in dados["mensagens"])
    assert cliente.post("/api/tick").status_code == 200


def test_familias_nao_se_misturam(tmp_path):
    _, carla = criar(tmp_path)
    nova_conta(carla)
    carla.post("/api/endereco", json={"numero": "120"})
    _, bruno = criar(tmp_path)
    nova_conta(bruno, email="bruno@exemplo.com", idoso="Seu Antônio", nome="Bruno")
    dados_bruno = bruno.get("/api/estado").get_json()
    assert dados_bruno["familia"]["idoso"] == "Seu Antônio" and dados_bruno["familia"]["numero"] == ""
    assert "Dona Lúcia" not in json.dumps(dados_bruno, ensure_ascii=False)
    # e a demo continua intacta para quem não entrou
    _, visitante = criar(tmp_path)
    assert visitante.get("/api/estado").get_json()["familia"]["idoso"] == "Dona Maria"


def test_pessoa_de_outra_familia_nao_manda_mensagem(tmp_path):
    _, cliente = criar(tmp_path)
    nova_conta(cliente)
    resposta = cliente.post("/api/mensagem", data={"remetente": "ana", "texto": "oi"})   # a Ana é da demo
    assert resposta.status_code == 400


def test_entrar_e_sair(tmp_path):
    _, cliente = criar(tmp_path)
    nova_conta(cliente)
    cliente.post("/sair")
    assert cliente.get("/api/estado").get_json()["conta"] is None
    assert cliente.post("/entrar", data={"email": "carla@exemplo.com", "senha": "errada12"}).status_code == 401
    assert cliente.post("/entrar", data={"email": "CARLA@exemplo.com", "senha": "cuidado123"}).status_code == 302
    assert cliente.get("/api/estado").get_json()["familia"]["idoso"] == "Dona Lúcia"


def test_cadastro_confere_os_campos(tmp_path):
    _, cliente = criar(tmp_path)
    assert nova_conta(cliente, senha="curta").status_code == 400
    assert nova_conta(cliente, email="semarroba").status_code == 400
    assert nova_conta(cliente).status_code == 302
    _, outro = criar(tmp_path)
    resposta = nova_conta(outro)                     # mesmo e-mail
    assert resposta.status_code == 400 and "Já existe uma conta" in resposta.get_data(as_text=True)


def test_muitas_senhas_erradas_bloqueiam(tmp_path):
    _, cliente = criar(tmp_path)
    for _ in range(10):
        cliente.post("/entrar", data={"email": "x@exemplo.com", "senha": "errada12"})
    assert cliente.post("/entrar", data={"email": "x@exemplo.com", "senha": "errada12"}).status_code == 429


def test_familia_de_verdade_nao_tem_os_botoes_que_bagunçam(tmp_path):
    _, cliente = criar(tmp_path)
    nova_conta(cliente)
    for rota in ("/api/reiniciar", "/api/avancar", "/api/simular-relogio", "/api/relogio", "/api/sem-resposta"):
        assert cliente.post(rota, json={}).status_code == 403, rota


def test_sem_modo_demo_pede_login(tmp_path):
    _, cliente = criar(tmp_path, modo_demo=False)
    assert cliente.get("/api/estado").status_code == 401
    assert cliente.get("/").status_code == 302
    assert cliente.get("/entrar").status_code == 200
    nova_conta(cliente)
    assert cliente.get("/api/estado").status_code == 200


# ----------------------------------------------------------------------
# Minha conta: relógio, baixar e apagar (LGPD)
# ----------------------------------------------------------------------
def test_relogio_cadastrado_manda_para_a_familia_certa(tmp_path):
    _, cliente = criar(tmp_path)
    nova_conta(cliente)
    pagina = cliente.post("/conta", data={"acao": "relogio", "nome": "Galaxy Watch"}).get_data(as_text=True)
    token = re.search(r'<code class="token">(laco_[^<]+)</code>', pagina).group(1)
    _, relogio = criar(tmp_path)          # o relógio não tem login: só o token
    resposta = relogio.post("/api/dispositivos/evento", json={"tipo": "queda"},
                            headers={"Authorization": f"Bearer {token}"})
    assert resposta.status_code == 200
    dados = cliente.get("/api/estado").get_json()
    assert dados["relogio"]["queda"] is not None                     # a queda chegou na família da Carla
    _, visitante = criar(tmp_path)
    assert visitante.get("/api/estado").get_json()["relogio"]["queda"] is None   # e não na demo
    assert relogio.post("/api/dispositivos/evento", json={"tipo": "queda"},
                        headers={"Authorization": "Bearer outro"}).status_code == 401


def test_baixar_os_dados_da_familia(tmp_path):
    _, cliente = criar(tmp_path)
    assert cliente.get("/conta/exportar").status_code == 401        # visitante da demo não exporta
    nova_conta(cliente)
    resposta = cliente.get("/conta/exportar")
    assert resposta.status_code == 200 and "attachment" in resposta.headers["Content-Disposition"]
    assert resposta.get_json()["familia"]["nome_laco"] == "Laço da Dona Lúcia"


def test_excluir_conta_apaga_a_familia(tmp_path):
    config, cliente = criar(tmp_path)
    nova_conta(cliente)
    banco = Banco(config.caminho_banco)
    assert len(banco.ids_familias()) == 2
    assert cliente.post("/conta", data={"acao": "excluir", "senha": "errada12"}).status_code == 400
    assert len(banco.ids_familias()) == 2
    assert cliente.post("/conta", data={"acao": "excluir", "senha": "cuidado123"}).status_code == 302
    assert banco.ids_familias() == [ID_DEMO]                          # sobrou só a demo
    assert banco.conferir_senha("carla@exemplo.com", "cuidado123") is None


def test_registro_de_acessos_sem_dados_de_saude(tmp_path):
    config, cliente = criar(tmp_path)
    nova_conta(cliente)
    cliente.post("/api/mensagem", data={"remetente": "carla", "texto": "Ela toma losartana às 8h"})
    banco = Banco(config.caminho_banco)
    fid = [f for f in banco.ids_familias() if f != ID_DEMO][0]
    acoes = [r["acao"] for r in banco.ultimos_registros(fid)]
    assert acoes == ["conta criada"]
    assert all("losartana" not in a for a in acoes)


def test_paginas_de_conta_abrem(tmp_path):
    _, cliente = criar(tmp_path)
    assert "Entrar" in cliente.get("/entrar").get_data(as_text=True)
    assert "Criar a conta da família" in cliente.get("/criar-conta").get_data(as_text=True)
    assert cliente.get("/conta").status_code == 302                  # sem login, manda entrar
    nova_conta(cliente)
    assert "Minha conta" in cliente.get("/conta").get_data(as_text=True)
