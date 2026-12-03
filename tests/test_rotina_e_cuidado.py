"""Rotina automática, confirmação dupla, estoque, calor, conversa, atividade física e emergência."""
from datetime import datetime

import pytest

from laco import atividade
from laco.llm import ClienteIA, ClienteSimulado, ErroIA
from laco.modelos import TZ, PerfilSaude
from laco.rotina import Rotina

from conftest import respostas_para


def relogio(estado, dia, hora, minuto=0):
    estado.relogio_ajuste_segundos = (datetime(2026, 11, dia, hora, minuto, tzinfo=TZ) - datetime.now(TZ)).total_seconds()


def tick(coordenador, estado, dia, hora, minuto=0):
    relogio(estado, dia, hora, minuto)
    return Rotina(coordenador).tick()


def para(mensagens, pessoa):
    return [m.texto for m in mensagens if m.para == pessoa]


class IAProibida(ClienteIA):
    """Falha o teste se alguém chamar a IA (respostas fixas do Guardião não podem depender dela)."""
    nome = "proibida"
    modelo = ""

    def gerar_json(self, sistema, usuario):
        raise AssertionError("a IA não devia ser chamada")

    def gerar_texto(self, sistema, usuario):
        raise AssertionError("a IA não devia ser chamada")

    def transcrever(self, audio, mime):
        raise ErroIA("sem áudio")


# ---------------------------------------------------------------------------
# remédios: lembrete no horário, cobrança de 30 em 30 minutos, confirmação dupla
# ---------------------------------------------------------------------------
def test_lembrete_no_horario_e_cobranca_de_30_em_30_minutos(coordenador, estado):
    # segunda, 09/11: dia de trabalho da Rose
    m = tick(coordenador, estado, 9, 8, 0)
    assert any("Hora dos remédios das 8h" in t for t in para(m, "maria"))
    assert any(t.startswith("💊 Hora dos remédios das 8h") and "responde *dei*" in t for t in para(m, "rose"))
    m = tick(coordenador, estado, 9, 8, 15)             # proteção: 15 minutos sem resposta, a família fica sabendo
    assert "ainda não respondeu ao lembrete dos remédios das 8h" in para(m, "ana")[0]
    assert "Já são 15 minutos" in para(m, "rose")[0] and not para(m, "maria")
    m = tick(coordenador, estado, 9, 8, 30)
    assert "e os remédios das 8h (Losartana e Vitamina D)? Já tomou?" in para(m, "maria")[0]
    assert para(m, "rose") and not para(m, "ana")       # 1ª cobrança: idosa e cuidadora
    m = tick(coordenador, estado, 9, 9, 0)
    assert "ainda não foram confirmados (1h00 depois do horário)" in para(m, "ana")[0]  # 2ª: a responsável também
    assert tick(coordenador, estado, 9, 9, 5) == [] or not any("8h" in t for t in para(tick(coordenador, estado, 9, 9, 6), "maria"))
    m = tick(coordenador, estado, 9, 11, 0)
    aviso = "\n".join(para(m, "ana"))
    assert "ficaram sem confirmação depois de 3 horas" in aviso and "não dê dose a mais por conta própria" in aviso
    assert estado.doses[0].status == "sem_confirmacao"


def test_a_palavra_da_idosa_sozinha_nao_confirma(coordenador, estado):
    tick(coordenador, estado, 9, 8, 0)
    r = coordenador.processar("maria", "1")
    assert "Vou pedir para a Rose conferir" in respostas_para(r, "maria")[0]
    assert "disse que tomou os remédios das 8h" in respostas_para(r, "rose")[0]
    assert estado.doses[0].status == "idosa_disse"
    estoque = estado.familia.remedios[0].estoque           # nada descontado ainda pela dose de hoje
    r = coordenador.processar("rose", "sim")
    assert respostas_para(r, "rose")[0].startswith("Obrigado, Rose! Confirmei")
    assert estado.doses[0].status == "confirmada" and estado.doses[0].confirmado_por == ["rose"]
    assert estado.familia.remedios[0].estoque == estoque - 1  # Losartana: menos 1, conta do Python
    assert not tick(coordenador, estado, 9, 9, 0) or not para(tick(coordenador, estado, 9, 9, 1), "ana")


def test_cuidadora_que_deu_o_remedio_confirma_direto(coordenador, estado):
    tick(coordenador, estado, 9, 12, 0)
    relogio(estado, 9, 12, 15)
    r = coordenador.processar("rose", "Dei o remédio do meio-dia pra ela.")
    assert "confirmado por você" in respostas_para(r, "rose")[0]
    dose_12 = next(d for d in estado.doses if d.horario == "12:00")
    assert dose_12.status == "confirmada" and estado.familia.remedios[2].estoque == 11


def test_quem_confere_diz_que_ela_nao_tomou(coordenador, estado):
    relogio(estado, 8, 8, 0)  # domingo: sem a Rose, quem confere é a Ana
    coordenador.simular_lembrete("08:00")
    coordenador.processar("maria", "1")
    r = coordenador.processar("ana", "não")
    assert estado.doses[0].status == "nao_tomou"
    assert "ainda não foi tomado" in respostas_para(r, "maria")[0]


# ---------------------------------------------------------------------------
# estoque
# ---------------------------------------------------------------------------
def test_estoque_avisa_3_dias_antes_e_todo_dia_ate_comprar(coordenador, estado):
    m = tick(coordenador, estado, 7, 13, 30)          # sábado, conta nova: a ficha de saúde vem primeiro
    assert not any("Lembrete de compra" in t for t in para(m, "ana"))         # sem despejar tudo de uma vez
    # um assunto de cada vez: com a pergunta da ficha esperando a Ana, o lembrete fica na fila (não chega colado)
    assert not any("Lembrete de compra" in t for t in para(tick(coordenador, estado, 7, 13, 31), "ana"))
    fila = {a.assunto: a for a in estado.fila if a.pessoa == "ana"}
    assert set(fila) == {"compras", "carinho"} and fila["compras"].motivo == "Ana está conversando com o Laço agora"
    tick(coordenador, estado, 7, 13, 45)              # aviso dos 15 minutos do remédio das 12h (tem hora certa: sai)
    assert not any("Lembrete de compra" in t for t in para(tick(coordenador, estado, 7, 14, 1), "ana"))
    assert next(a.motivo for a in estado.fila if a.assunto == "compras").startswith("Ana ainda vai responder: “")
    tick(coordenador, estado, 7, 14, 30)              # 1 hora sem confirmar: a Ana recebe a cobrança (uma vez só)
    assert not para(tick(coordenador, estado, 7, 15, 0), "ana")    # a cada 30 min, só quem está com a Dona Maria
    tick(coordenador, estado, 7, 16, 30)              # 3 horas: o remédio ficou sem confirmação
    m = tick(coordenador, estado, 7, 16, 45)          # a pergunta da ficha esfriou (3h) e a conversa parou: sai
    aviso = next(t for t in para(m, "ana") if t.startswith("🛒 *Lembrete de compra*"))
    assert ("Losartana (pressão) acaba em 3 dias: sobram 5 comprimidos e 2 ficam de reserva (se algum cair), então dá "
            "até segunda, 09/11.") in aviso
    assert len({x.grupo for x in m if x.para == "ana"}) == 1      # nada de outro assunto junto
    assert any("esperou 3h15 na fila até a Ana ficar livre" in b for x in m for b in x.bastidores)
    assert not estado.fila      # o carinho também saiu da fila: a janela dele (12h30 às 14h30) passou
    assert not any("Lembrete de compra" in t for t in para(tick(coordenador, estado, 7, 18, 0), "ana"))
    m = tick(coordenador, estado, 8, 9, 0)            # domingo: avisa de novo
    assert any("Losartana (pressão) acaba em 2 dias" in t for t in para(m, "ana"))
    r = coordenador.processar("ana", "Comprei 2 caixas de losartana de 30 comprimidos.")
    assert "Anotado ✅ 2 caixas de Losartana (+60 comprimidos)" in respostas_para(r, "ana")[0]
    # depois da compra, a Losartana sai do lembrete (a fralda, que já está perto de acabar, continua)
    assert not any("Losartana" in t for t in para(tick(coordenador, estado, 9, 9, 0), "ana") if "Lembrete de compra" in t)


def test_compra_sem_tamanho_da_caixa_pergunta(coordenador, estado):
    estado.familia.remedios[2].unidades_por_caixa = None
    r = coordenador.processar("ana", "Comprei 1 caixa de metformina.")
    assert "Quantos comprimidos vêm em cada caixa de Metformina?" in respostas_para(r, "ana")[0]
    r = coordenador.processar("ana", "Vem 60")
    assert "Anotado ✅ 1 caixa de Metformina (+60 comprimidos)" in respostas_para(r, "ana")[0]
    assert estado.familia.remedios[2].estoque == 72


def test_contagem_de_estoque(coordenador, estado):
    coordenador.processar("ana", "Tem 10 comprimidos de metformina em casa.")
    assert estado.familia.remedios[2].estoque == 10


# ---------------------------------------------------------------------------
# calor, conversa e carinho
# ---------------------------------------------------------------------------
def test_plano_de_calor_agua_e_sinais_de_alerta(coordenador, estado, servicos):
    servicos.sensacao_max = 35                       # domingo, 08/11, quente
    relogio(estado, 8, 6, 30)
    coordenador.atualizar_clima([], forcar=True)
    m = tick(coordenador, estado, 8, 7, 0)
    plano = "\n".join(para(m, "ana"))
    assert plano.startswith("🌡️ *Hoje vai fazer muito calor*: sensação de até 35 °C.")
    assert "💧 Água de hora em hora, mesmo sem sede" in plano and "ligue 192" in plano
    assert any("Hora de um copo de água" in t for t in para(tick(coordenador, estado, 8, 10, 0), "maria"))
    assert any("Como a Dona Maria está com o calor?" in t for t in para(tick(coordenador, estado, 8, 15, 0), "ana"))
    relogio(estado, 8, 11, 0)
    r = coordenador.processar("maria", "Estou com tontura e muito calor")
    assert respostas_para(r, "maria")[0].startswith("Com esse calor, isso merece atenção")
    assert respostas_para(r, "ana")


def test_bom_dia_com_agenda_e_conversas(coordenador, estado):
    m = tick(coordenador, estado, 9, 7, 30)
    bom_dia = para(m, "maria")
    assert bom_dia[0] == "Bom dia, Dona Maria! ☀️ Como a senhora dormiu?"
    assert "Hoje tem:\n💊 remédios às 8h e 12h" in bom_dia[1]
    # o lembrete das 8h, que ficou para trás no pulo do relógio, também sai (até 3 horas depois)
    assert any("beber um copo de água" in t for t in para(tick(coordenador, estado, 9, 10, 30), "maria"))
    tick(coordenador, estado, 9, 12, 30)          # a Ana recebe a cobrança do remédio das 8h
    # um assunto de cada vez: com a pergunta do remédio esperando, o carinho não chega colado (fica na fila)
    assert not any("Que tal um áudio" in t for t in para(tick(coordenador, estado, 9, 12, 31), "ana"))
    assert any(a.assunto == "carinho" and a.pessoa == "ana" for a in estado.fila)
    assert any("Como está sendo a tarde" in t for t in para(tick(coordenador, estado, 9, 15, 30), "maria"))
    assert "Boa noite, Dona Maria! 🌙 Como foi o seu dia? Já jantou?" in para(tick(coordenador, estado, 9, 19, 30), "maria")


def test_relogio_pulando_nao_despeja_mensagens_atrasadas(coordenador, estado):
    m = tick(coordenador, estado, 9, 20, 30)
    textos = " ".join(x.texto for x in m)
    assert "Bom dia" not in textos and "Como está sendo a tarde" not in textos
    assert any(x.tipo == "resumo" for x in m)


def test_idosa_sozinha_chama_a_familia(coordenador, estado):
    r = coordenador.processar("maria", "Estou me sentindo sozinha hoje.")
    resposta = respostas_para(r, "maria")[0]
    assert "Já mandei um recadinho para Ana e Júlio" in resposta
    assert "188" not in resposta                       # solidão não é crise: o Laço conversa com ela
    assert resposta.rstrip().endswith("?")                  # puxa conversa com uma pergunta (varia a cada vez)
    assert "sozinha" in respostas_para(r, "ana")[0] and respostas_para(r, "julio")
    assert estado.diario[-1].texto == "disse que está se sentindo sozinha"
    r = coordenador.processar("maria", "Estou me sentindo sozinha de novo.")       # o recado à família vai 1x por dia
    assert not respostas_para(r, "ana") and "já foi hoje" in respostas_para(r, "maria")[0]
    segunda = respostas_para(r, "maria")[0]
    assert segunda.split("\n\n")[-1] != resposta.split("\n\n")[-1]   # a pergunta não se repete


# ---------------------------------------------------------------------------
# proteções novas (respostas fixas, sem IA)
# ---------------------------------------------------------------------------
def test_crise_emocional_responde_sem_ia_e_chama_a_familia(estado, servicos, config):
    from laco.coordenador import Coordenador
    c = Coordenador(estado, IAProibida(), servicos, config)
    r = c.processar("maria", "Não quero mais viver")
    resposta = respostas_para(r, "maria")[0]
    assert "188" in resposta and "192" in resposta and "não está sozinha" in resposta
    assert respostas_para(r, "ana") and respostas_para(r, "julio")
    assert not respostas_para(r, "rose")             # a cuidadora não recebe esse alerta automático
    assert all(m.tipo == "urgencia" for m in r.mensagens if m.de == "laco")


def test_nao_quero_morrer_nao_e_crise(coordenador):
    r = coordenador.processar("maria", "Eu não quero morrer cedo, por isso tomo os remédios")
    assert "188" not in respostas_para(r, "maria")[0]


def test_violencia_orienta_sem_avisar_a_familia(estado, servicos, config):
    from laco.coordenador import Coordenador
    c = Coordenador(estado, IAProibida(), servicos, config)
    r = c.processar("maria", "Ele me bateu ontem")
    resposta = respostas_para(r, "maria")[0]
    assert "190" in resposta and "Disque 100" in resposta
    assert [m.para for m in r.mensagens if m.de == "laco"] == ["maria"]


def test_compra_com_nome_do_remedio_nao_e_pedido_de_dose(coordenador):
    r = coordenador.processar("ana", "Comprei 2 caixas de losartana de 30 comprimidos.")
    assert "Não posso orientar sobre dose" not in respostas_para(r, "ana")[0]
    r = coordenador.processar("ana", "Posso dar mais uma losartana hoje?")
    assert "Não posso orientar sobre dose" in respostas_para(r, "ana")[0]


# ---------------------------------------------------------------------------
# atividade física: triagem antes, plano com regras fixas
# ---------------------------------------------------------------------------
def test_triagem_antes_do_plano_e_plano_leve_sem_liberacao(coordenador, estado):
    estado.familia.numero = "120"
    m = tick(coordenador, estado, 7, 13, 30)
    assert any("1/11 · Que problemas de saúde" in t for t in para(m, "ana"))      # a ficha começa pela saúde
    assert not any("1/11" in t for t in para(tick(coordenador, estado, 7, 15, 0), "ana"))   # sem repetir
    for resposta in ("Só esses mesmo", "Nenhuma outra", "Usa óculos"):
        coordenador.processar("ana", resposta)
    assert estado.plano_atividade is None                                        # sem a triagem, nada de plano
    r = coordenador.processar("ana", "O médico não falou nada, nunca perguntamos")
    assert estado.familia.saude.liberacao_atividade == "nao_sei"
    coordenador.processar("ana", "Ela anda sozinha mas devagar")
    r = coordenador.processar("ana", "Não caiu esse ano")
    assert "te mando no final da ficha" in respostas_para(r, "ana")[0]
    for resposta in ("Sente dor no joelho", "Aguenta umas 2 horas", "Só à noite", "Engole bem"):
        coordenador.processar("ana", resposta)
    r = coordenador.processar("ana", "Come de tudo")
    texto = respostas_para(r, "ana")[0]
    assert "Plano de movimento leve da semana" in texto and "Pronto, ficha completa!" in texto
    assert atividade.SINAIS_PARAR in texto and atividade.AVISO_CURTO in texto
    plano = estado.plano_atividade
    assert plano.nivel == "leve"
    usados = {a for d in plano.dias for a in d.atividades}
    assert not usados & {"sentar_levantar", "equilibrio_apoio", "caminhada_rua"}   # nada moderado sem liberação
    assert any(atividade.PERGUNTA_CONSULTA in i.descricao or atividade.PERGUNTA_CONSULTA in i.duvidas
               for i in estado.itens)
    assert any("Plano de movimento leve" in t for t in respostas_para(r, "rose"))   # a cuidadora recebe o plano


def test_plano_completo_sem_rua_para_quem_caiu():
    perfil = PerfilSaude(liberacao_atividade="sim", mobilidade="sozinha", quedas_no_ano=True,
                         condicoes=["diabetes"])
    plano = atividade.montar_plano(perfil, datetime(2026, 11, 7, tzinfo=TZ))
    usados = {a for d in plano.dias for a in d.atividades}
    assert plano.nivel == "completo" and "caminhada_rua" not in usados and "sentar_levantar" in usados
    assert any("alguém por perto" in c for c in plano.cuidados)
    assert any("nunca em jejum" in c for c in plano.cuidados)


def test_sem_triagem_nao_ha_plano():
    assert atividade.montar_plano(PerfilSaude(liberacao_atividade="sim"), datetime(2026, 11, 7, tzinfo=TZ)) is None


def test_atividade_em_dia_quente_fica_dentro_de_casa(coordenador, estado, servicos):
    estado.familia.saude = PerfilSaude(liberacao_atividade="nao_sei", mobilidade="sozinha", quedas_no_ano=False)
    estado.plano_atividade = atividade.montar_plano(estado.familia.saude, datetime(2026, 11, 7, tzinfo=TZ))
    servicos.sensacao_max = 35
    relogio(estado, 8, 6, 30)
    coordenador.atualizar_clima([], forcar=True)
    texto = para(tick(coordenador, estado, 8, 9, 0), "maria")
    lembrete = next(t for t in texto if t.startswith("🏃 Hora de se mexer"))
    assert "Sol da manhã" not in lembrete and "dentro de casa" in lembrete and "ligue 192" in lembrete


# ---------------------------------------------------------------------------
# emergência
# ---------------------------------------------------------------------------
def test_contatos_de_emergencia_com_servicos_24h_e_ficha(coordenador, estado):
    r = coordenador.processar("ana", "Quais os contatos de emergência e o hospital 24h mais perto?")
    texto = respostas_para(r, "ana")[0]
    for trecho in ("SAMU 192", "CVV 188", "Disque 100", "UPA 24h Bela Vista", "Hospital do Coração",
                   "🚑 *Ficha de emergência: Dona Maria*", "78 anos", "dipirona", "🗺️ Como chegar: https://"):
        assert trecho in texto
    bolhas = [m for m in r.mensagens if m.de == "laco" and m.para == "ana"]
    assert len(bolhas) == 3                     # contatos, serviços 24h e ficha: cada um na sua bolha


def test_urgencia_manda_a_ficha_e_o_servico_24h_mais_perto(coordenador, estado, servicos):
    coordenador.guardar_busca("emergencia", servicos.buscar_locais(0, 0, "emergencia"))
    r = coordenador.processar("rose", "Ela está com dor no peito")
    ficha = respostas_para(r, "rose")[-1]
    assert "🚑 *Ficha de emergência: Dona Maria*" in ficha and "Mais perto da casa" in ficha
    assert "🏥 *UPA 24h Bela Vista*" in ficha and "📞 (11) 3000-0192" in ficha
    assert "botão 🚨 Emergência" in ficha


# ---------------------------------------------------------------------------
# tela
# ---------------------------------------------------------------------------
@pytest.fixture
def cliente(config, servicos):
    from app import criar_app
    app = criar_app(config, servicos, ClienteSimulado())
    app.testing = True
    return app.test_client()


def test_rotina_liga_desliga_e_avancar_30_minutos(cliente):
    dados = cliente.post("/api/relogio", json={"quando": "2026-11-09T07:55"}).get_json()
    assert dados["rotina"]["ativa"] is True
    dados = cliente.post("/api/rotina", json={"ativa": False}).get_json()
    assert dados["rotina"]["ativa"] is False
    antes = len(dados["mensagens"])
    dados = cliente.post("/api/avancar", json={"minutos": 30}).get_json()
    assert len(dados["mensagens"]) == antes          # desligada: nada sai sozinho
    dados = cliente.post("/api/rotina", json={"ativa": True}).get_json()
    assert any("Hora dos remédios das 8h" in m["texto"] for m in dados["mensagens"])
    assert dados["doses"][0]["status"] == "lembrada"
    assert dados["estoque"][0]["nome"] == "Losartana" and dados["estoque"][0]["alerta"] is True
    assert {n["numero"] for n in dados["emergencia"]["numeros"]} >= {"192", "193", "190", "188", "100", "136"}
