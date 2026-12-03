"""O Laço mais humano: respostas com porém, remédio tomado em parte, perdas no estoque, recusa, voz e emergência
pela localização."""
from datetime import datetime

from laco import remedios as rem
from laco.modelos import TZ
from laco.texto import para_fala

from conftest import respostas_para


def relogio(estado, dia, hora, minuto=0):
    estado.relogio_ajuste_segundos = (datetime(2026, 11, dia, hora, minuto, tzinfo=TZ) - datetime.now(TZ)).total_seconds()


def pedir_ao_julio(coordenador):
    coordenador.processar("ana", "A mãe tem cardiologista quinta às 14h no Hospital Santa Catarina. Não consigo levar ela")
    coordenador.processar("ana", "sim")


# ---------------------------------------------------------------------------
# a vida não é só sim ou não
# ---------------------------------------------------------------------------
def test_talvez_deixa_o_pedido_aberto_e_avisa_quem_pediu(coordenador, estado):
    pedir_ao_julio(coordenador)
    r = coordenador.processar("julio", "Talvez, depende do trabalho")
    assert "sem pressa" in respostas_para(r, "julio")[0]
    aviso = respostas_para(r, "ana")[0]
    assert "ainda não sabe se consegue" in aviso and "depende do trabalho" in aviso
    assert any(p.tipo == "convite" for p in estado.pendencias_de("julio"))    # continua esperando
    r = coordenador.processar("julio", "Levo sim, mas só consigo chegar às 14h30")
    assert "Já passei o seu recado para a Ana" in respostas_para(r, "julio")[0]
    assert "Só um porém: “só consigo chegar às 14h30”" in respostas_para(r, "ana")[0]
    item = estado.itens[0]
    assert item.acompanhante == "julio" and item.observacoes == ["Júlio: só consigo chegar às 14h30"]


def test_nao_com_porem_vai_para_quem_pediu(coordenador, estado):
    pedir_ao_julio(coordenador)
    r = coordenador.processar("julio", "Não consigo, mas posso na sexta")
    assert "Passei o seu recado" in respostas_para(r, "julio")[0]
    assert "Ele disse: “posso na sexta”" in respostas_para(r, "ana")[0]


def test_resposta_com_porem_nao_e_sim_simples():
    from laco.coordenador import classificar_sim_nao
    assert classificar_sim_nao("sim") is True and classificar_sim_nao("não") is False
    for texto in ("sim, mas só chego às 15h", "acho que tomei", "não lembro", "talvez", "só a losartana"):
        assert classificar_sim_nao(texto) is None, texto


def test_idosa_nao_lembra_se_tomou_pede_conferencia(coordenador, estado):
    relogio(estado, 9, 8, 5)                     # segunda: a Rose está de plantão
    coordenador.simular_lembrete("08:00")
    r = coordenador.processar("maria", "acho que tomei")
    texto = respostas_para(r, "maria")[0]
    assert "isso acontece com todo mundo" in texto and "não tome de novo por conta própria" in texto
    assert "não lembra se tomou" in respostas_para(r, "rose")[0]
    assert estado.doses[0].status == "lembrada"           # nada confirmado nem descontado


def test_remedio_tomado_so_em_parte(coordenador, estado):
    relogio(estado, 8, 8, 5)                     # domingo: a Rose e a Ana conferem (vale quem responder primeiro)
    coordenador.simular_lembrete("08:00")
    coordenador.processar("maria", "acho que tomei")
    r = coordenador.processar("ana", "sim, só a losartana")
    assert respostas_para(r, "ana")[0].startswith("Obrigado, Ana! Confirmei a Losartana ✅")
    assert "A Vitamina D ficou faltando" in respostas_para(r, "ana")[0]
    assert "a Vitamina D das 8h ficou faltando" in respostas_para(r, "maria")[0]
    assert respostas_para(r, "rose")[0].startswith("✅ Ana já conferiu")
    doses = [d for d in estado.doses if d.horario == "08:00"]
    assert [(d.remedios, d.status) for d in doses] == [(["Losartana"], "confirmada"), (["Vitamina D"], "nao_tomou")]
    d = doses[0]
    assert rem.parte_da_dose(estado, d, "tomou tudo") is None


def test_parte_da_dose_entende_varios_jeitos(estado):
    from laco.modelos import Dose
    dose = Dose(id="d9", data=datetime(2026, 11, 7).date(), horario="08:00", remedios=["Losartana", "Vitamina D"])
    assert rem.parte_da_dose(estado, dose, "menos a vitamina") == (["Losartana"], ["Vitamina D"])
    assert rem.parte_da_dose(estado, dose, "tomou o da pressão mas a vitamina não") == (["Losartana"], ["Vitamina D"])
    assert rem.parte_da_dose(estado, dose, "só tomou a lozartana") == (["Losartana"], ["Vitamina D"])
    assert rem.parte_da_dose(estado, dose, "sim, mas reclamou de enjoo") is None


# ---------------------------------------------------------------------------
# estoque: perdas, nome com erro e margem de segurança
# ---------------------------------------------------------------------------
def test_perdi_comprimidos_atualiza_o_estoque(coordenador, estado):
    r = coordenador.processar("ana", "Agora tem 50 comprimidos de lozartana, perdi 12")
    assert "Agora são 50 comprimidos de Losartana" in respostas_para(r, "ana")[0]
    assert estado.familia.remedios[0].estoque == 50
    assert any(d.tipo == "perda" for d in estado.diario)


def test_perda_sem_nome_pergunta_qual_remedio(coordenador, estado):
    r = coordenador.processar("ana", "Perdi 2 comprimidos")
    assert "De qual remédio?" in respostas_para(r, "ana")[0] and "3. Metformina" in respostas_para(r, "ana")[0]
    r = coordenador.processar("ana", "3")
    assert estado.familia.remedios[2].estoque == 10 and "Metformina" in respostas_para(r, "ana")[0]


def test_conta_guarda_reserva_de_seguranca(estado):
    losartana = estado.familia.remedios[0]                # 5 comprimidos, 1 por dia
    proj = rem.projecao(estado, losartana, datetime(2026, 11, 7, 13, 30, tzinfo=TZ))
    assert proj.reserva == 2 and proj.dias_ate_acabar == 3
    assert "2 ficam de reserva (se algum cair)" in rem.texto_projecao(proj, datetime(2026, 11, 7).date())


def test_quando_comprar_mostra_tudo_em_ordem(coordenador):
    texto = respostas_para(coordenador.processar("ana", "Quando temos que comprar remédio?"), "ana")[0]
    assert texto.startswith("🛒 *Compras: o que acaba primeiro*") and "reserva de segurança" in texto
    assert texto.index("Losartana") < texto.index("Vitamina D")


# ---------------------------------------------------------------------------
# a idosa: recusa, solidão e conversa
# ---------------------------------------------------------------------------
def test_recusa_de_agua_acolhe_e_avisa_quem_cuida(coordenador, estado):
    r = coordenador.processar("maria", "Não quero beber água")
    assert "ninguém vai obrigar" in respostas_para(r, "maria")[0]
    assert "chá gelado sem açúcar" in respostas_para(r, "maria")[0]          # diabetes: sem sugerir suco
    assert "não quer beber água" in respostas_para(r, "ana")[0]
    assert estado.diario[-1].tipo == "recusa"


# ---------------------------------------------------------------------------
# voz: cada pessoa escolhe texto, áudio ou os dois
# ---------------------------------------------------------------------------
def test_preferencia_de_voz_muda_na_conversa(coordenador, estado):
    r = coordenador.processar("ana", "Me responde por áudio, por favor")
    assert estado.pessoa("ana").contato == "voz"
    resposta = next(m for m in r.mensagens if m.de == "laco" and m.para == "ana")
    assert resposta.voz and resposta.fala
    coordenador.processar("ana", "Prefiro texto")
    assert estado.pessoa("ana").contato == "texto"
    assert para_fala("Ligue *192*. Sensação de 35 °C, a 1,2 km.") == \
        "Ligue 1, 9, 2. Sensação de 35 graus, a 1,2 quilômetros."


# ---------------------------------------------------------------------------
# emergência pela localização
# ---------------------------------------------------------------------------
def test_emergencia_pela_localizacao_avisa_a_familia_com_o_mapa(coordenador, estado):
    msgs = coordenador.emergencia_aqui("rose", -23.55, -46.63, 30)
    rose = "\n\n".join(m.texto for m in msgs if m.para == "rose")
    assert "ligue já para o SAMU: 192" in rose and "Mais perto de onde você está agora" in rose
    assert "📍 Rua do Exemplo, 100" in rose                       # endereço completado (com número)
    assert "🗺️ Como chegar: https://www.google.com/maps/dir/" in rose and "Ficha de emergência" in rose
    ana = next(m.texto for m in msgs if m.para == "ana")
    assert "acionou a emergência" in ana and "https://www.google.com/maps?q=-23.550000,-46.630000" in ana
    assert estado.diario[-1].tipo == "alerta"


def test_localizacao_sem_contexto_nao_alarma_a_familia(coordenador):
    msgs = coordenador.emergencia_aqui("ana", -23.55, -46.63, alertar=False)
    assert {m.para for m in msgs} == {"ana"} and "Recebi sua localização" in msgs[0].texto


def test_ficha_de_emergencia_a_pedido_de_qualquer_pessoa(coordenador):
    for pessoa in ("rose", "julio"):
        texto = respostas_para(coordenador.processar(pessoa, "Me manda a ficha de emergência"), pessoa)[0]
        assert texto.startswith("🚑 *Ficha de emergência: Dona Maria*") and "dipirona" in texto


def test_rotas_novas_da_tela(tmp_path):
    import app as modulo_app
    from laco.config import Config
    from laco.llm import ClienteSimulado
    from conftest import ServicosFalsos
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json")
    cliente = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado()).test_client()
    dados = cliente.post("/api/contato", json={"pessoa": "maria", "modo": "voz"}).get_json()
    assert next(p for p in dados["pessoas"] if p["id"] == "maria")["contato"] == "voz"
    dados = cliente.post("/api/endereco", json={"numero": "120", "complemento": "casa 2"}).get_json()
    assert "120 (casa 2)" in dados["familia"]["endereco_completo"] and not dados["emergencia"]["falta_numero"]
    dados = cliente.post("/api/emergencia", json={"remetente": "rose", "lat": -23.55, "lon": -46.63}).get_json()
    assert any("acionou a emergência" in m["texto"] for m in dados["mensagens"])
    # localização quebrada não barra a emergência: o Laço segue com o endereço da casa
    assert cliente.post("/api/emergencia", json={"remetente": "rose", "lat": "x"}).status_code == 200


# ---------------------------------------------------------------------------
# atividade física: horário combinado, lembrete, "mais tarde" e "hoje não"
# ---------------------------------------------------------------------------
def preparar_plano(coordenador, estado):
    from laco import atividade
    from laco.modelos import PerfilSaude
    estado.familia.saude = PerfilSaude(liberacao_atividade="sim", mobilidade="sozinha", quedas_no_ano=False)
    estado.plano_atividade = atividade.montar_plano(estado.familia.saude, datetime(2026, 11, 7, tzinfo=TZ))


def tick(coordenador, estado, dia, hora, minuto=0):
    from laco.rotina import Rotina
    relogio(estado, dia, hora, minuto)
    return Rotina(coordenador).tick()


def test_plano_pergunta_o_horario_e_combina_com_todos(coordenador, estado):
    estado.familia.saude.liberacao_atividade = "sim"
    estado.familia.saude.mobilidade = "sozinha"
    estado.familia.numero = "120"
    r = coordenador.processar("ana", "Monta um plano de atividade física pra ela?")
    assert "caiu alguma vez" in respostas_para(r, "ana")[0]     # só pergunta o que falta
    r = coordenador.processar("ana", "Não")                       # não caiu: o plano sai
    texto = respostas_para(r, "ana")[0]
    assert "Plano de atividade física" in texto and texto.rstrip().endswith("(ex.: 16h).")   # a pergunta vem por último
    r = coordenador.processar("ana", "Melhor às 16h")
    assert "A atividade fica todo dia às 16h" in respostas_para(r, "ana")[0]
    assert "todo dia às 16h" in respostas_para(r, "maria")[0] and "todo dia às 16h" in respostas_para(r, "rose")[0]
    assert all(d.horario == "16:00" for d in estado.plano_atividade.dias)
    assert any(l.tipo == "atividade" and l.quando.hour == 16 for l in coordenador.agenda())   # entra na agenda
    r = coordenador.processar("julio", "Passa a caminhada para as 10h")                      # e dá para mudar depois
    assert all(d.horario == "10:00" for d in estado.plano_atividade.dias)


def test_mais_tarde_lembra_de_novo_e_fiz_encerra(coordenador, estado):
    preparar_plano(coordenador, estado)
    m = tick(coordenador, estado, 9, 9, 0)
    assert any("Hora de se mexer" in t and "*mais tarde*" in t for t in [x.texto for x in m if x.para == "maria"])
    r = coordenador.processar("maria", "Agora não, mais tarde")
    assert "Te lembro às 11h" in respostas_para(r, "maria")[0]
    assert not [x for x in tick(coordenador, estado, 9, 10, 30) if x.para == "maria" and "atividade" in x.texto]
    m = tick(coordenador, estado, 9, 11, 0)
    assert any("lembra da atividade que ficou para agora" in x.texto for x in m if x.para == "maria")
    assert any("deixou a atividade para agora" in x.texto for x in m if x.para == "rose")   # a Rose está de plantão
    r = coordenador.processar("maria", "Fiz!")
    assert "Que bom, Dona Maria! 💪" in respostas_para(r, "maria")[0]
    assert not [x for x in tick(coordenador, estado, 9, 13, 30) if "atividade" in x.texto and x.para == "maria"]
    assert any(d.tipo == "atividade" for d in estado.diario)


def test_sem_resposta_pergunta_uma_vez_so_e_hoje_nao_descansa(coordenador, estado):
    preparar_plano(coordenador, estado)
    tick(coordenador, estado, 9, 9, 0)
    m = tick(coordenador, estado, 9, 11, 5)                   # 2 horas sem resposta: pergunta com jeito
    assert any("conseguiu se mexer um pouquinho hoje?" in x.texto for x in m if x.para == "maria")
    assert not [x for x in tick(coordenador, estado, 9, 13, 30) if "se mexer" in x.texto]   # sem insistir
    r = coordenador.processar("maria", "Hoje não quero fazer exercício, estou cansada")
    assert "hoje a gente descansa" in respostas_para(r, "maria")[0]
    assert "diferentes do normal" in respostas_para(r, "maria")[0]
    from laco.diario import resumo_do_dia
    assert "hoje ela preferiu descansar" in resumo_do_dia(estado, estado.agora())


def test_no_calor_o_mais_tarde_vai_para_depois_das_16h(coordenador, estado, servicos):
    preparar_plano(coordenador, estado)
    servicos.sensacao_max = 35                                  # domingo, 08/11, quente
    relogio(estado, 8, 6, 30)
    coordenador.atualizar_clima([], forcar=True)
    tick(coordenador, estado, 8, 9, 0)
    r = coordenador.processar("maria", "Mais tarde")
    assert "Te lembro às 16h30" in respostas_para(r, "maria")[0]


# ---------------------------------------------------------------------------
# emergência fixada até alguém dizer que foi resolvida
# ---------------------------------------------------------------------------
def test_emergencia_fica_aberta_e_pergunta_de_5_em_5_minutos(coordenador, estado):
    relogio(estado, 9, 12, 40)
    coordenador.processar("rose", "Ela está com dor no peito")
    assert estado.emergencia_aberta and estado.emergencia_aberta.motivo == "dor no peito"
    m = tick(coordenador, estado, 9, 12, 45)
    perguntas = [x for x in m if "ainda está aberta" in x.texto]
    assert {x.para for x in perguntas} == {"ana", "julio", "rose"}       # a pessoa idosa não recebe a cobrança
    assert not [x for x in tick(coordenador, estado, 9, 12, 47) if "ainda está aberta" in x.texto]   # 5 em 5 minutos
    assert [x for x in tick(coordenador, estado, 9, 12, 50) if "ainda está aberta" in x.texto]
    r = coordenador.processar("ana", "A dor no peito passou, ela está bem agora")   # não abre outra emergência
    assert estado.emergencia_aberta is None
    assert "Fechei o alerta" in respostas_para(r, "ana")[0]
    assert "avisou às 12h50 que a emergência foi resolvida" in respostas_para(r, "julio")[0]
    assert not [x for x in tick(coordenador, estado, 9, 13, 0) if "ainda está aberta" in x.texto]


def test_a_pessoa_idosa_nao_fecha_a_emergencia(coordenador, estado):
    coordenador.processar("rose", "Ela caiu e bateu a cabeça")
    coordenador.processar("maria", "Já passou, está tudo bem")
    assert estado.emergencia_aberta is not None


def test_botao_ja_foi_resolvida(tmp_path):
    import app as modulo_app
    from laco.config import Config
    from laco.llm import ClienteSimulado
    from conftest import ServicosFalsos
    config = Config(ia="simulado", usar_redator_ia=False, arquivo_estado=tmp_path / "estado.json")
    cliente = modulo_app.criar_app(config, servicos=ServicosFalsos(), ia=ClienteSimulado()).test_client()
    dados = cliente.post("/api/mensagem", data={"remetente": "rose", "texto": "Ela está com dor no peito"}).get_json()
    assert dados["emergencia_aberta"]["motivo"] == "dor no peito"
    assert cliente.post("/api/emergencia/resolver", json={"pessoa": "maria"}).status_code == 400
    dados = cliente.post("/api/emergencia/resolver", json={"pessoa": "ana"}).get_json()
    assert dados["emergencia_aberta"] is None


# ---------------------------------------------------------------------------
# saudade: o recado chega de verdade, e a IA não promete o que não foi feito
# ---------------------------------------------------------------------------
def test_saudade_de_quem_esta_no_laco_manda_o_recado(coordenador):
    r = coordenador.processar("maria", "Que saudade da minha filha")
    assert "Já mandei um recado para a Ana" in respostas_para(r, "maria")[0]
    assert "está com saudade de você" in respostas_para(r, "ana")[0]


def test_saudade_de_quem_nao_esta_no_laco_pede_para_a_responsavel(coordenador):
    r = coordenador.processar("maria", "Estou com saudade do meu neto")
    assert "Seu neto ainda não está aqui no Laço, então pedi para a Ana avisar" in respostas_para(r, "maria")[0]
    assert "saudade do neto dela" in respostas_para(r, "ana")[0]


def test_guardiao_barra_promessa_de_aviso_que_nao_aconteceu():
    from laco.guardiao import conferir_bolhas
    assert conferir_bolhas(["Que saudade boa! Vou avisar o seu neto 💛"], [])
    assert not conferir_bolhas(["Já mandei um recado para o Júlio 💛"], ["Já mandei um recado para o Júlio."])


def test_conversa_varia_e_acompanha_o_assunto(coordenador):
    r1 = respostas_para(coordenador.processar("maria", "Hoje fiz um bolo de fubá"), "maria")[0]
    r2 = respostas_para(coordenador.processar("maria", "Fiz um bolo de laranja também"), "maria")[0]
    assert r1 != r2 and all("Dona Maria" in r for r in (r1, r2))


# ---------------------------------------------------------------------------
# calendário da semana
# ---------------------------------------------------------------------------
def test_calendario_da_semana_por_horario(coordenador, estado):
    from laco.lembretes import calendario_semana, texto_calendario
    preparar_plano(coordenador, estado)
    coordenador.processar("ana", "A mãe tem cardiologista segunda às 14h no Hospital Santa Catarina. O Júlio leva")
    semana = calendario_semana(estado, estado.agora())
    assert len(semana) == 7 and semana[0]["hoje"]
    segunda = next(d for d in semana if d["dia"].startswith("Seg"))
    horas = [i["hora"] for i in segunda["itens"]]
    assert horas == sorted(horas, key=lambda h: int(h.rstrip("h").split("h")[0]))     # na ordem do dia
    assert any(i["tipo"] == "atividade" for i in segunda["itens"]) and any(i["tipo"] == "consulta" for i in segunda["itens"])
    texto = texto_calendario(semana)
    assert "*Seg 09/11*: 💊 8h, 12h" in texto and "📅 14h Consulta com cardiologista" in texto
