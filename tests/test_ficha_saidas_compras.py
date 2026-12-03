"""Ficha de saúde em conversa (uma pergunta por vez), saídas planejadas, fraldas, compras na hora certa, semana e
roteiro da cuidadora."""
from datetime import datetime

import pytest

from laco import compras, ficha, saidas
from laco.llm import ClienteSimulado
from laco.modelos import TZ, InfoSaude, PerfilSaude
from laco.rotina import Rotina

from conftest import respostas_para

# respostas (fictícias) para a ficha, na ordem das perguntas: número da casa e as 11 perguntas
RESPOSTAS = ["120, casa 2", "Também tem artrose no joelho", "Nenhuma outra",
             "Usa óculos, ouve um pouco mal e às vezes esquece as coisas", "Sim, o médico liberou caminhada leve",
             "Anda sozinha", "Não", "Um pouco de dor no joelho", "Aguenta umas 2 horas", "Só à noite", "Engole bem",
             "Pouco sal e pouco açúcar"]


def relogio(estado, dia, hora, minuto=0):
    estado.relogio_ajuste_segundos = (datetime(2026, 11, dia, hora, minuto, tzinfo=TZ) - datetime.now(TZ)).total_seconds()


def tick(coordenador, estado, dia, hora, minuto=0):
    relogio(estado, dia, hora, minuto)
    return Rotina(coordenador).tick()


def para(mensagens, pessoa):
    return [m.texto for m in mensagens if m.para == pessoa]


def marcar_consulta(coordenador, estado, local="hospital do bairro"):
    """A consulta do roteiro: quinta, 26/11, às 14h, com o Júlio levando."""
    coordenador.processar("ana", audio=b"RIFF", mime="audio/wav")
    coordenador.processar("ana", f"É no {local}. Pode perguntar pro Júlio e procura a farmácia.")
    coordenador.processar("julio", "Levo sim.")
    return estado.itens[0]


# ---------------------------------------------------------------------------
# ficha de saúde: uma pergunta por vez, numa conversa, sem diagnóstico
# ---------------------------------------------------------------------------
def test_conta_nova_comeca_a_ficha_na_hora_em_qualquer_horario(coordenador, estado):
    m = tick(coordenador, estado, 7, 23, 10)                       # tarde da noite: conta nova pergunta mesmo assim
    texto = "\n".join(para(m, "ana"))
    # na primeira conversa de todas, o Laço se apresenta: quem é e o que faz (identidade e propósito)
    assert ("Oi, Ana! 😊 Eu sou o Laço, o assistente de cuidado da família da Dona Maria: organizo consultas, "
            "remédios e tarefas, e aviso cada pessoa só do que é dela.") == para(m, "ana")[0]
    assert "quero conhecer a saúde dela. São 11 perguntas rápidas, uma de cada vez" in texto
    assert "Eu não faço diagnóstico" in texto
    assert para(m, "ana")[-1].startswith("Antes da primeira pergunta, uma coisa importante para a ficha do SAMU")
    assert any(p.tipo == "ficha_saude" and p.dados["pergunta"] == "endereco" for p in estado.pendencias)
    assert not any("perguntas rápidas" in t for t in para(tick(coordenador, estado, 8, 10, 0), "ana"))   # não repete


def test_ficha_em_conversa_com_plano_e_pontos_de_atencao(coordenador, estado):
    tick(coordenador, estado, 7, 13, 30)
    textos = []
    for resposta in RESPOSTAS:
        r = coordenador.processar("ana", resposta)
        textos.append(respostas_para(r, "ana")[0])
    assert "Avenida Paulista, 120 (casa 2)" in textos[0] and "1/11 · Que problemas de saúde" in textos[0]
    assert "Pelo cadastro, tenho pressão alta e diabetes. Tem mais algum?" in textos[0]
    assert "Diagnósticos: pressão alta, diabetes e artrose." in textos[1]
    assert "já anotei dipirona" in textos[1] and "Certo, então fica só dipirona ✅" in textos[2]
    assert "Ótimo! Com a liberação do médico" in textos[4]
    assert "te mando no final da ficha" in textos[6]                 # o plano não sai no meio das perguntas
    assert not any("Plano de atividade" in t for t in textos[:-1])
    final = textos[-1]
    assert "Pronto, ficha completa! 🎉" in final and "📋 *Ficha de saúde da Dona Maria*" in final
    assert "🧷 Usa fralda à noite" in final and "🍽️ Engole bem · pouco sal e pouco açúcar" in final
    assert final.index("Pronto, ficha completa") < final.index("Plano de atividade física leve da semana")
    assert estado.plano_atividade.nivel == "completo" and estado.familia.saude.tempo_fora_max_min == 120
    perfil = estado.familia.saude
    assert perfil.ficha_completa and perfil.condicoes == ["pressão alta", "diabetes", "artrose"]
    assert perfil.usa_fralda and perfil.fralda_periodo == "noite" and perfil.dificuldade_engolir is False
    assert estado.familia.numero == "120" and estado.familia.complemento == "casa 2"
    assert not any(p.tipo == "ficha_saude" for p in estado.pendencias)
    rose = respostas_para(r, "rose")
    assert any("O que muda no dia a dia" in t for t in rose) and any("Plano de atividade" in t for t in rose)
    # completa: a rotina não pergunta de novo
    assert not any("ficha" in t.lower() for t in para(tick(coordenador, estado, 11, 11, 0), "ana"))


def test_respostas_curtas_da_ficha_nao_gastam_a_ia(coordenador, estado):
    """'Não', 'nenhuma', 'não sei', o número da casa: o Python entende sozinho."""
    tick(coordenador, estado, 7, 13, 30)
    r = coordenador.processar("ana", "Sem número")
    assert "Como não tem número, um ponto de referência ajuda muito o SAMU" in respostas_para(r, "ana")[0]
    r = coordenador.processar("ana", "Casa azul ao lado da padaria")
    assert estado.familia.referencia == "Casa azul ao lado da padaria" and estado.familia.numero == "s/n"
    assert "1/11" in respostas_para(r, "ana")[0]
    for resposta in ("Só esses mesmo", "Nenhuma outra", "Enxerga e ouve bem", "Não sei"):
        r = coordenador.processar("ana", resposta)
        assert any("sem chamar a IA" in b for b in r.bastidores), resposta
    assert estado.familia.saude.liberacao_atividade == "nao_sei"
    r = coordenador.processar("ana", "Não sei")                     # "não sei" para a mobilidade: fica anotado
    assert "Anotei que vocês não sabem" in respostas_para(r, "ana")[0]
    assert "mobilidade" not in [m for m in ("mobilidade",) if estado.familia.saude.mobilidade]
    assert any("A família não sabe" in o for o in estado.familia.saude.observacoes)


def test_quero_preencher_a_ficha_a_qualquer_hora(coordenador, estado):
    relogio(estado, 7, 22, 40)
    r = coordenador.processar("ana", "Quero preencher a ficha")
    texto = respostas_para(r, "ana")[0]
    assert "quero conhecer a saúde dela" in texto and "número da casa" in texto
    estado.familia.numero = "120"
    for pid in ficha.IDS_FICHA:
        ficha.marcar(estado.familia.saude, pid)
    r = coordenador.processar("ana", "Quero preencher a ficha")
    assert "A ficha de saúde já está completa ✅" in respostas_para(r, "ana")[0]


def test_pedir_plano_de_atividade_pergunta_o_que_falta(coordenador, estado):
    r = coordenador.processar("ana", "Monta um plano de atividade física pra ela?")
    texto = respostas_para(r, "ana")[0]
    assert "preciso saber como ela está para se mexer" in texto and "O médico já liberou atividade física" in texto
    assert estado.plano_atividade is None


def test_ficha_so_guarda_o_que_foi_dito():
    perfil = PerfilSaude(condicoes=["diabetes"])
    mudou = ficha.aplicar(perfil, InfoSaude(condicoes=["Diabetes", "nenhuma"], aparelhos=["óculos"], usa_fralda=False))
    assert perfil.condicoes == ["diabetes"] and perfil.aparelhos == ["óculos"] and perfil.usa_fralda is False
    assert set(mudou) == {"aparelhos", "usa_fralda"}
    assert ficha.ler_duracao("no máximo 1 hora") == 60 and ficha.ler_duracao("hora e meia") == 90
    assert ficha.ler_numero_casa("É o 120, casa 2, perto da padaria") == ("120", "casa 2, perto da padaria")


def test_ficha_no_masculino():
    from laco.modelos import Pessoa
    seu_joao = Pessoa(id="joao", nome="Seu João", papel="idoso", artigo="o")
    pontos = ficha.pontos_de_atencao(PerfilSaude(dificuldade_engolir=True, alergias=["dipirona"]), seu_joao)
    assert any("comer sentado e reto" in p or "comer sentado" in p for p in pontos)


def test_ficha_entra_na_ficha_do_samu(coordenador, estado):
    estado.familia.saude.deficiencias = ["ouve pouco"]
    estado.familia.saude.aparelhos = ["aparelho auditivo"]
    estado.familia.saude.mobilidade = "com_apoio"
    r = coordenador.processar("ana", "Quais os contatos de emergência e o hospital 24h mais perto?")
    texto = respostas_para(r, "ana")[0]
    assert "👂 ouve pouco · usa aparelho auditivo · anda com apoio" in texto
    assert "SAMU 192" in texto


# ---------------------------------------------------------------------------
# fraldas: conta pelo uso por dia, compra e contagem
# ---------------------------------------------------------------------------
def test_fralda_desconta_por_dia_e_avisa_3_dias_antes(coordenador, estado):
    m = tick(coordenador, estado, 7, 13, 30)                      # 12 fraldas, 2 por dia
    assert not any("Fralda" in t for t in para(m, "ana") if "Lembrete de compra" in t)
    m = tick(coordenador, estado, 10, 13, 30)                     # 3 dias depois: sobram 6 (2 ficam de reserva)
    aviso = next(t for t in para(m, "ana") if t.startswith("🛒 *Lembrete de compra*"))
    assert ("🟡 Fralda geriátrica G: sobram cerca de 6 fraldas (uso de 2 por dia). Guardando 2 de reserva, dão até "
            "amanhã (11/11).") in aviso
    assert '"comprei 2 pacotes de fralda"' in aviso               # a dica de como contar, na primeira vez da fralda
    assert "🔴 Losartana (pressão): sobram só 2 comprimidos, que já são a reserva de segurança" in aviso
    assert not any("Para cuidar bem" in t for t in para(m, "ana"))   # a apresentação da ficha não se repete


def test_compra_e_contagem_de_fralda(coordenador, estado):
    relogio(estado, 7, 13, 30)
    r = coordenador.processar("ana", "Comprei 2 pacotes de fralda de 8.")
    assert ("Anotado ✅ 2 pacotes de Fralda geriátrica G (+16). Fralda geriátrica G: sobram cerca de 28 fraldas (uso de "
            "2 por dia). Guardando 2 de reserva, dão até quinta, 19/11.") in respostas_para(r, "ana")[0]
    r = coordenador.processar("rose", "Tem 6 fraldas em casa.")
    assert respostas_para(r, "rose")[0] == ("Anotado ✅ 6 fraldas em casa (uso de 2 por dia). Guardando 2 de reserva, "
                                            "dão até amanhã (08/11).")
    assert estado.familia.suprimentos[0].estoque == 6


def test_compra_de_fralda_sem_tamanho_do_pacote_pergunta(coordenador, estado):
    estado.familia.suprimentos[0].por_pacote = None
    r = coordenador.processar("ana", "Comprei 1 pacote de fralda.")
    assert "Quantas fraldas vêm em cada pacote de Fralda geriátrica G?" in respostas_para(r, "ana")[0]
    r = coordenador.processar("ana", "Vem 10")
    assert "+10" in respostas_para(r, "ana")[0]


def test_relogio_pulando_dias_tambem_desconta_o_estoque(coordenador, estado):
    tick(coordenador, estado, 7, 13, 30)
    tick(coordenador, estado, 14, 9, 0)            # uma semana sem a rotina rodar
    metformina = estado.familia.remedios[2]
    assert metformina.estoque == 12 - 7           # 07 a 13/11 descontados (sem confirmação: na dúvida, conta)


# ---------------------------------------------------------------------------
# quando comprar: aproveitar a saída ou não dá para esperar
# ---------------------------------------------------------------------------
def test_estrategia_de_compra_aproveita_a_consulta_quando_da(coordenador, estado):
    marcar_consulta(coordenador, estado)
    estado.familia.remedios[1].estoque = 22         # Vitamina D: guardando 2 de reserva, dá até o dia 26
    agora = datetime(2026, 11, 7, 13, 30, tzinfo=TZ)
    itens = {c.nome: c for c in compras.pendentes(estado, agora, horizonte=25)}
    losartana = compras.estrategia(estado, itens["Losartana"], agora)
    assert losartana.texto == "comprar até segunda, 09/11, porque a consulta com cardiologista só é na quinta, 26/11"
    vitamina = compras.estrategia(estado, itens["Vitamina D"], agora)          # acaba dia 27, depois da consulta
    assert vitamina.saida is not None
    assert vitamina.texto == "dá para comprar no dia da consulta com cardiologista (quinta, 26/11), aproveitando a saída"


# ---------------------------------------------------------------------------
# a saída: hora de sair, tempo fora, parada na farmácia e o que levar
# ---------------------------------------------------------------------------
def completar_ficha(coordenador, estado):
    coordenador.pedir_ficha()
    for resposta in RESPOSTAS:
        coordenador.processar("ana", resposta)
    assert estado.familia.saude.ficha_completa


def test_plano_da_saida_sem_endereco_no_mapa(coordenador, estado):
    item = marcar_consulta(coordenador, estado)
    estado.familia.remedios[1].estoque = 22         # Vitamina D: guardando 2 de reserva, acaba no dia seguinte à consulta
    completar_ficha(coordenador, estado)
    tick(coordenador, estado, 7, 13, 30)
    tick(coordenador, estado, 25, 19, 0)          # os dias até a véspera também descontam o estoque
    plano = coordenador.plano_saida(item)
    assert plano.minutos_ida == saidas.SEM_ENDERECO_MIN and plano.hora_sair.hour == 13 and plano.hora_sair.minute == 0
    assert plano.passa_do_limite                  # 2h30 fora de casa; a ficha diz que ela aguenta 2h
    texto = saidas.texto_plano(plano, estado, estado.hoje())
    assert "Não achei o endereço exato no mapa" in texto and "atendimento preferencial" in texto
    assert "fralda extra e lenço umedecido" in plano.levar and "óculos" in plano.levar
    assert any("lanche leve" in x for x in plano.levar)              # diabetes
    # a Vitamina D acaba no dia seguinte à consulta: dá para comprar, mas sem ela (a saída já passa do limite)
    assert plano.paradas and plano.paradas[0].itens == ["Vitamina D"] and not plano.paradas[0].na_volta


def test_local_conhecido_no_mapa_calcula_o_caminho(coordenador, estado, servicos):
    coordenador.guardar_busca("emergencia", servicos.buscar_locais(0, 0, "emergencia"))
    coordenador.coordenadas([])
    item = marcar_consulta(coordenador, estado, local="Hospital do Coração")
    assert item.lat == -23.56 and item.geo_local == "Hospital do Coração"   # sem nova busca: já estava no mapa
    plano = coordenador.plano_saida(item)
    assert plano.distancia_m is not None and plano.minutos_ida < saidas.SEM_ENDERECO_MIN


def test_procurar_local_no_mapa_so_aceita_nome_que_bate(coordenador, estado, servicos):
    coordenador.coordenadas([])
    item = marcar_consulta(coordenador, estado, local="Hospital Santa Catarina")
    assert coordenador.localizar_itens() == 1 and item.lat == -23.5683
    item.local, item.lat, item.lon = "Clínica Bem Viver", None, None      # o mapa devolve outro nome: não chuta
    assert coordenador.localizar_itens() == 0 and item.lat is None and item.geo_local == "Clínica Bem Viver"
    item.local = "hospital do bairro"                                       # nome genérico: nem procura
    antes = len(servicos.chamadas)
    coordenador.localizar_itens()
    assert not any(c.startswith("geocodificar") for c in servicos.chamadas[antes:])


def test_vespera_manda_o_plano_da_saida_e_a_hora_de_sair(coordenador, estado):
    marcar_consulta(coordenador, estado)
    tick(coordenador, estado, 24, 9, 0)
    m = tick(coordenador, estado, 25, 19, 0)
    julio = para(m, "julio")
    assert julio[0].startswith("📅 *Consulta com cardiologista* amanhã (26/11), às 14h") and "👤 Você vai com ela" in julio[0]
    assert "🚗 *Plano da saída*" in julio[1] and "🕐 Sair às 13h" in julio[1] and "🎒 Levar: documento com foto e CPF" in julio[1]
    maria = para(m, "maria")
    assert "👤 O Júlio vai com a senhora" in maria[0] and "🚗 Saída às 13h" in maria[0]
    assert not any("Plano da saída" in t for t in maria)                       # para ela, curto
    assert any("Durma bem" in t for t in maria)
    m = tick(coordenador, estado, 26, 12, 0)                                   # 1 hora antes de sair
    assert any(t.startswith("⏰ Daqui a pouco: consulta com cardiologista hoje") and "🚗 Saia às 13h" in t
               for t in para(m, "julio"))
    assert any("o Júlio vem buscar a senhora às 13h" in t for t in para(m, "maria"))


# ---------------------------------------------------------------------------
# a semana e o roteiro da cuidadora
# ---------------------------------------------------------------------------
def test_semana_no_domingo_para_a_responsavel_e_a_rede(coordenador, estado):
    marcar_consulta(coordenador, estado)
    m = tick(coordenador, estado, 8, 18, 0)
    for pessoa in ("ana", "julio"):
        semana = next(t for t in para(m, pessoa) if t.startswith("🗓️ *Semana da Dona Maria*"))
        assert "Próximo: consulta com cardiologista na quinta, 26/11, às 14h." in semana
        assert "Losartana: comprar até" in semana and "porque a consulta com cardiologista só é na quinta, 26/11" in semana
        assert "Fralda geriátrica G: comprar até" in semana                                  # acabam em 6 dias
    assert not para(m, "rose") or not any(t.startswith("Semana") for t in para(m, "rose"))


def test_semana_a_pedido(coordenador, estado):
    r = coordenador.processar("ana", "Como vai ser a semana?")
    assert respostas_para(r, "ana")[0].startswith("🗓️ *Semana da Dona Maria*")


def test_roteiro_da_cuidadora_no_comeco_do_turno(coordenador, estado):
    completar_ficha(coordenador, estado)
    m = tick(coordenador, estado, 9, 8, 0)                       # segunda: dia de trabalho da Rose
    roteiro = next(t for t in para(m, "rose") if t.startswith("☀️ Bom dia, Rose! O roteiro de hoje"))
    for trecho in ("8h (Losartana e Vitamina D) e 12h (Metformina)", "💧 *Água:* ofereça um copo a cada 2 horas",
                   "pouco sal e pouco açúcar", "🧷 *Fralda:* só à noite", "Alergia: dipirona"):
        assert trecho in roteiro
    assert not any("roteiro de hoje" in t for t in para(tick(coordenador, estado, 9, 9, 0), "rose"))   # uma vez por dia
    assert not any("roteiro de hoje" in t for t in para(tick(coordenador, estado, 10, 8, 0), "rose"))  # terça: folga


def test_conversas_com_agua_e_comida(coordenador, estado):
    assert any("Bom café da manhã!" in t for t in para(tick(coordenador, estado, 9, 7, 30), "maria"))
    assert any("beber um copo de água" in t for t in para(tick(coordenador, estado, 9, 10, 30), "maria"))
    tarde = para(tick(coordenador, estado, 9, 15, 30), "maria")
    assert any("Hora de um lanchinho e de um copo de água" in t for t in tarde)
    assert any(t.startswith("E me conta uma coisa:") for t in tarde)        # puxa conversa (lembranças)


# ---------------------------------------------------------------------------
# tela
# ---------------------------------------------------------------------------
@pytest.fixture
def cliente(config, servicos):
    from app import criar_app
    app = criar_app(config, servicos, ClienteSimulado())
    app.testing = True
    return app.test_client()


def test_ficha_pendente_nao_engole_outras_mensagens(coordenador, estado):
    tick(coordenador, estado, 7, 13, 30)                           # a pergunta do número da casa fica esperando
    coordenador.processar("ana", audio=b"RIFF", mime="audio/wav")   # a Ana fala de outra coisa: a consulta
    assert estado.itens and estado.itens[0].tipo == "consulta"
    assert estado.familia.numero is None                           # o "dia 26" não virou número da casa
    r = coordenador.processar("ana", "É no hospital do bairro. Pode perguntar pro Júlio e procura a farmácia.")
    assert "Anotei na ficha" not in respostas_para(r, "ana")[0]
    assert estado.familia.saude.perguntas_respondidas == []
    r = coordenador.processar("ana", "É o 120")                     # agora sim, responde a pergunta
    assert "1/11" in respostas_para(r, "ana")[0] and estado.familia.numero == "120"


def test_painel_mostra_ficha_saida_e_fraldas(cliente):
    dados = cliente.post("/api/relogio", json={"quando": "2026-11-07T13:30"}).get_json()
    assert dados["ficha"]["pendente"] and "diagnósticos, alergias, visão, audição e memória" in dados["ficha"]["falta"]
    assert any(l["rotulo"] == "Alergias" and l["valor"] == "dipirona" for l in dados["ficha"]["linhas"])
    fralda = next(e for e in dados["estoque"] if e["nome"] == "Fralda geriátrica G")
    assert fralda["unidades"] == "cerca de 12 fraldas" and fralda["embalagem"] == "pacote com 8"
    assert dados["saida"] is None
    for texto in ("Laço, a mãe tem cardiologista quinta, dia 26, às duas da tarde, e precisa levar os exames de sangue.",
                  "É no hospital do bairro."):
        dados = cliente.post("/api/mensagem", data={"remetente": "ana", "texto": texto}).get_json()
    assert dados["saida"]["titulo"] == "Consulta com cardiologista" and dados["saida"]["sair"] == "13h"


def test_saude_citada_de_passagem_nao_fecha_a_parte_da_ficha(estado, servicos, config):
    """Uma IA de verdade pode tirar "pressão" de uma mensagem sobre a consulta: entra sem repetir e a parte 1
    continua esperando resposta."""
    import json
    from laco.coordenador import Coordenador
    from laco.llm import ClienteIA, ErroIA

    class IAFixa(ClienteIA):
        nome = "fixa"
        modelo = ""

        def gerar_json(self, sistema, usuario):
            return json.dumps({"itens": [{"tipo": "consulta", "descricao": "Cardiologista",
                                          "quando_texto": "quinta, dia 26", "hora_texto": "às duas da tarde"}],
                               "saude": {"condicoes": ["pressão"]}})

        def gerar_texto(self, sistema, usuario):
            return ""

        def transcrever(self, audio, mime):
            raise ErroIA("sem áudio")

    c = Coordenador(estado, IAFixa(), servicos, config)
    c._perguntar("ana", "diagnosticos")
    c.processar("ana", "A mãe tem cardiologista quinta, dia 26, às duas da tarde. O remédio de pressão acabou.")
    assert estado.familia.saude.condicoes == ["pressão alta", "diabetes"]      # "pressão" já estava lá
    assert "diagnosticos" not in estado.familia.saude.perguntas_respondidas
    assert any(p.tipo == "ficha_saude" and p.dados["pergunta"] == "diagnosticos" for p in estado.pendencias)


def test_estoque_zerado_nao_diz_sobram_0(coordenador, estado):
    from laco import remedios as rem
    losartana = estado.familia.remedios[0]
    losartana.estoque = 0
    relogio(estado, 9, 12, 0)
    rem.dose_do_horario(estado, estado.hoje(), "08:00").estoque_descontado = True   # a dose das 8h já saiu
    texto = rem.texto_projecao(rem.projecao(estado, losartana, estado.agora()), estado.hoje())
    assert texto == ("Losartana (pressão): acabaram os comprimidos em casa. A próxima dose, amanhã (10/11), às 8h, "
                     "ainda não está garantida.")


def test_sintoma_do_dia_nao_vira_diagnostico(estado, servicos, config):
    import json
    from laco.coordenador import Coordenador
    from laco.llm import ClienteIA, ErroIA

    class IAFixa(ClienteIA):
        nome = "fixa"
        modelo = ""

        def gerar_json(self, sistema, usuario):
            return json.dumps({"itens": [{"tipo": "sintoma", "descricao": "Tosse"}],
                               "saude": {"condicoes": ["tosse"]}})

        def gerar_texto(self, sistema, usuario):
            return ""

        def transcrever(self, audio, mime):
            raise ErroIA("sem áudio")

    Coordenador(estado, IAFixa(), servicos, config).processar("rose", "Ela está com tosse hoje.")
    assert estado.familia.saude.condicoes == ["pressão alta", "diabetes"]
    assert estado.diario[-1].tipo == "sintoma"


def test_outras_saidas_tambem_sao_planejadas(coordenador, estado):
    """Banco, cabeleireiro, igreja: também têm hora de sair, o que levar e lembrete na véspera."""
    r = coordenador.processar("ana", "Preciso levar a mãe ao banco sexta às 10h. Vê se o Júlio consegue.")
    item = next(i for i in estado.itens if i.tipo == "saida")
    assert item.rotulo == "ida ao banco" and item.data.day == 13 and item.hora.hour == 10
    assert "📅 Ida ao banco na sexta, 13/11, às 10h" in respostas_para(r, "ana")[0]
    coordenador.processar("ana", "sim")                     # pode perguntar ao Júlio
    r = coordenador.processar("julio", "Levo sim.")
    assert "acompanhar a Dona Maria na ida ao banco" in respostas_para(r, "julio")[0]
    plano = coordenador.plano_saida(item)
    assert plano.hora_sair.hour == 9 and plano.hora_sair.minute == 15        # 30 min de caminho + 15 antes
    assert "cartão do SUS ou carteirinha do plano" not in plano.levar
    assert "Na volta, me conte como foi." in plano.cuidados
    m = tick(coordenador, estado, 12, 19, 0)
    assert any(t.startswith("📅 *Ida ao banco* amanhã (13/11), às 10h") for t in para(m, "julio"))


def test_pergunta_respondida_de_passagem_libera_a_ficha(coordenador, estado):
    estado.familia.numero = "120"
    coordenador._perguntar("ana", "liberacao")
    # a resposta veio junto com uma compra: anota as duas coisas e segue para a próxima pergunta
    r = coordenador.processar("ana", "Comprei 2 caixas de losartana de 30. O médico liberou caminhada, ela anda "
                                     "sozinha e não caiu esse ano.")
    perfil = estado.familia.saude
    assert perfil.liberacao_atividade == "sim" and perfil.mobilidade == "sozinha" and perfil.quedas_no_ano is False
    assert estado.familia.remedios[0].estoque == 65
    abertas = [p for p in estado.pendencias if p.tipo == "ficha_saude"]
    assert len(abertas) == 1 and abertas[0].dados["pergunta"] not in ("liberacao", "mobilidade", "quedas")
    assert "Anotado ✅ 2 caixas de Losartana" in respostas_para(r, "ana")[0]
