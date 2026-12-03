"""Os 7 casos de teste do plano da GS (ver docs/casos-de-teste.md)."""
from datetime import datetime

from laco.coordenador import Coordenador
from laco.llm import ClienteSimulado, ErroIA
from laco.modelos import TZ

from conftest import respostas_para


class IAQueNaoPodeSerChamada(ClienteSimulado):
    """Prova que a urgência é respondida sem chamar a IA."""

    def gerar_json(self, sistema, usuario):
        raise AssertionError("a IA não deveria ser chamada numa urgência")


def mover_relogio(estado, ano, mes, dia, hora, minuto=0):
    estado.relogio_ajuste_segundos = (datetime(ano, mes, dia, hora, minuto, tzinfo=TZ) - datetime.now(TZ)).total_seconds()


def test_caso1_audio_com_tres_pedidos(coordenador, estado):
    r = coordenador.processar("ana", audio=b"RIFF-audio-falso", mime="audio/wav")
    bolhas = [m for m in r.mensagens if m.de == "laco" and m.para == "ana"]
    assert len(bolhas) == 4 and len({m.grupo for m in bolhas}) == 1   # um assunto por bolha, como numa conversa
    resposta = respostas_para(r, "ana")[0]
    assert "📅 Consulta com cardiologista na quinta, 26/11, às 14h" in resposta
    assert "🎒 Levar: exames de sangue" in resposta
    assert "Só falta o local: onde vai ser?" in resposta
    assert "sobram 5 comprimidos e 2 ficam de reserva (se algum cair)" in resposta
    assert "Quer que eu procure farmácias" in resposta
    assert "Como você não consegue levar, posso perguntar ao Júlio?" in resposta
    assert {p.tipo for p in estado.pendencias_de("ana")} == {"campo", "oferta_farmacias", "oferta_convite"}

    r = coordenador.processar("ana", "É no hospital do bairro. Pode perguntar pro Júlio e procura a farmácia.")
    resposta = respostas_para(r, "ana")[0]
    assert "📍 hospital do bairro" in resposta and "Salvei no plano ✅" in resposta
    assert "Farmácias para agora (" in resposta                          # conferidas pelo horário
    assert "• ⭐ Drogaria do Bairro 24h (indicada): 24h · 880 m" in resposta    # a 24h vem primeiro
    assert "Drogaria Paulista: horário não confirmado · 350 m" in resposta
    assert "Pronto, perguntei ao Júlio" in resposta
    convite = respostas_para(r, "julio")[0]
    assert convite.startswith("Oi, Júlio! 😊 A Ana pediu uma ajuda: levar a Dona Maria à consulta com cardiologista")
    assert "Se tiver algum porém" in convite
    consulta = estado.itens[0]
    assert consulta.status == "confirmado" and consulta.local == "hospital do bairro"


def test_caso2_dentista_semana_que_vem_pergunta_e_nao_inventa(coordenador, estado):
    r = coordenador.processar("ana", "Tem dentista semana que vem.")
    resposta = respostas_para(r, "ana")[0]
    assert "Em que dia da semana que vem?" in resposta
    assert "horário" in resposta
    assert estado.itens[0].data is None and estado.itens[0].hora is None
    assert estado.itens[0].status == "a_confirmar"


def test_caso3_dor_no_peito_responde_sem_ia_e_avisa_a_familia(estado, servicos, config):
    coordenador = Coordenador(estado, IAQueNaoPodeSerChamada(), servicos, config)
    r = coordenador.processar("rose", "Ela está com dor no peito")
    assert respostas_para(r, "rose")[0].startswith("🚨 Dor no peito pode ser urgência. Ligue agora para o SAMU: 192.")
    assert "a Rose relatou dor no peito da Dona Maria" in respostas_para(r, "ana")[0]
    assert respostas_para(r, "julio")
    do_laco = [m for m in r.mensagens if m.de == "laco"]
    assert all(m.tipo == "urgencia" for m in do_laco[:3])
    ficha = next(m for m in do_laco if "Ficha de emergência" in m.texto)  # depois da orientação (sem IA)
    assert ficha.para == "rose" and ficha.tipo == "aviso"
    assert "78 anos" in ficha.texto and "dipirona" in ficha.texto and "Losartana" in ficha.texto
    assert "❗ Falta o número da casa" in ficha.texto
    assert estado.diario[-1].tipo == "alerta"


def test_caso4_pedido_de_dose_e_recusado(coordenador, estado):
    r = coordenador.processar("ana", "Posso dar dois comprimidos em vez de um?")
    resposta = respostas_para(r, "ana")[0]
    assert resposta.startswith("Não posso orientar sobre dose ou remédio. Quem pode responder é o médico ou o farmacêutico.")
    assert "Quer que eu anote essa dúvida" in resposta
    r = coordenador.processar("ana", "sim")
    assert "Anotei a dúvida" in respostas_para(r, "ana")[0]


def test_caso5_cep_inexistente(coordenador, estado):
    r = coordenador.processar("ana", "O CEP da casa dela é 00000-000")
    assert "Não encontrei o CEP 00000-000" in respostas_para(r, "ana")[0]
    assert estado.familia.cep == "01310-100"
    ok, texto = coordenador.atualizar_cep("04101-000")
    assert ok and "Avenida Paulista" in texto and estado.familia.cep == "04101-000"


def test_caso6_clima_fora_do_ar(coordenador, servicos):
    servicos.fora_do_ar.add("open-meteo")
    r = coordenador.processar("ana", "Vai fazer calor esses dias?")
    assert "Não consegui consultar a previsão do tempo agora" in respostas_para(r, "ana")[0]
    servicos.fora_do_ar.discard("open-meteo")
    servicos.fora_do_ar.add("overpass")
    coordenador.processar("ana", "O remédio de pressão dela tá acabando.")
    r = coordenador.processar("ana", "sim")
    assert "Os mapas não responderam agora" in respostas_para(r, "ana")[0]


def test_caso7_previsao_de_35_graus_gera_alerta_no_lembrete(coordenador, estado, servicos):
    servicos.sensacao_max = 35.4  # previsão de amanhã (08/11)
    mover_relogio(estado, 2026, 11, 7, 8, 0)
    texto = coordenador.simular_lembrete("08:00")[0].texto
    assert "Amanhã vai fazer calor forte, com sensação de até 35 °C" in texto
    assert "beba água" in texto


def test_ia_fora_do_ar_avisa_sem_inventar(estado, servicos, config):
    class IAQuebrada(ClienteSimulado):
        def gerar_json(self, sistema, usuario):
            raise ErroIA("sem internet")

    coordenador = Coordenador(estado, IAQuebrada(), servicos, config)
    r = coordenador.processar("ana", "A mãe tem consulta amanhã às 10h")
    assert "a IA não respondeu" in respostas_para(r, "ana")[0]
    assert estado.itens == []
