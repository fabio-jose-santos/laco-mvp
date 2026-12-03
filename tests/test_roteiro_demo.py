"""O roteiro inteiro da demo, do áudio da Ana ao resumo da noite."""
from datetime import datetime

from laco.modelos import TZ

from conftest import respostas_para


def relogio(estado, dia, hora, minuto=0):
    estado.relogio_ajuste_segundos = (datetime(2026, 11, dia, hora, minuto, tzinfo=TZ) - datetime.now(TZ)).total_seconds()


def test_roteiro_completo(coordenador, estado, servicos):
    # 1. Ana manda o áudio bagunçado
    coordenador.processar("ana", audio=b"RIFF", mime="audio/wav")
    # 2. Ana responde: local, pode perguntar ao Júlio, procura farmácia
    coordenador.processar("ana", "É no hospital do bairro. Pode perguntar pro Júlio e procura a farmácia.")
    assert estado.pendencias_de("julio")[0].tipo == "convite"

    # 3. Júlio aceita (o Python resolve o "sim" sem IA)
    r = coordenador.processar("julio", "Levo sim.")
    assert respostas_para(r, "julio")[0].startswith("Combinado, Júlio!")
    assert respostas_para(r, "ana")[0].startswith("✅ O Júlio confirmou")
    assert estado.itens[0].acompanhante == "julio"
    assert estado.placar["julio"] == 3
    assert any("Bastidores" not in b and "sem chamar a IA" in b for b in r.bastidores)

    # 4. Lembrete das 8h no dia seguinte, com alerta de calor (previsão falsa de 34 °C)
    servicos.sensacao_max = 34
    relogio(estado, 8, 8)
    lembrete = coordenador.simular_lembrete("08:00")[0]
    assert lembrete.tipo == "lembrete" and "• Losartana (pressão): 1 comprimido" in lembrete.texto
    assert "Hoje vai fazer calor, com sensação de até 34 °C" in lembrete.texto
    r = coordenador.processar("maria", "1")
    # a palavra da Dona Maria sozinha não confirma: o Laço pede a conferência (domingo, fora do turno da Rose:
    # ela e a Ana recebem o pedido, e vale quem responder primeiro)
    assert "Vou pedir para a Rose e a Ana conferirem" in respostas_para(r, "maria")[0]
    assert "disse que tomou os remédios das 8h" in respostas_para(r, "ana")[0]
    assert "vale quem responder primeiro" in respostas_para(r, "rose")[0]
    assert estado.doses[0].status == "idosa_disse"
    r = coordenador.processar("ana", "sim")
    assert respostas_para(r, "ana")[0].startswith("Obrigado, Ana! Confirmei os remédios das 8h")
    assert respostas_para(r, "rose")[0].startswith("✅ Ana já conferiu")      # a Rose não precisa mais conferir
    assert estado.doses[0].status == "confirmada" and estado.doses[0].confirmado_por == ["ana"]
    assert estado.familia.remedios[0].estoque == 4  # Losartana: 5 - 1, conta do Python

    # 5. Rose relata o almoço, o remédio do meio-dia e a dor no peito
    relogio(estado, 8, 12, 40)
    r = coordenador.processar("rose", "Dona Maria almoçou bem e tomou o remédio do meio-dia. "
                                      "Mas tá reclamando de uma dor no peito desde cedo.")
    assert respostas_para(r, "ana")[0] == "🚨 Atenção: a Rose relatou dor no peito da Dona Maria às 12h40. Orientei ligar 192."
    r.tarefa_depois()  # depois da resposta de urgência, o resto do relato vai para o diário
    tipos = [d.tipo for d in estado.diario]
    assert tipos.count("remedio_tomado") == 3 and "relato" in tipos

    # 6. Resumo da noite para a Ana
    relogio(estado, 8, 20)
    resumo = coordenador.enviar_resumo()[0].texto
    assert resumo.startswith("📋 *Resumo do dia da Dona Maria*\nDomingo, 08/11")
    assert "💊 *Remédios:* 3 de 3 confirmados por quem estava junto" in resumo
    assert "✅ 8h: Losartana e Vitamina D" in resumo and "✅ 12h: Metformina" in resumo
    assert "😊 *Como ela está:* almoçou bem" in resumo
    assert "🛒 *Comprar logo:* Losartana → comprar até terça, 10/11" in resumo
    assert "🚨 *Alerta:* às 12h40 (dor no peito" in resumo
    assert "📅 *Próximo:* consulta com cardiologista na quinta, 26/11, às 14h, com o Júlio" in resumo


def test_sem_resposta_avisa_a_responsavel(coordenador, estado):
    relogio(estado, 9, 8)  # segunda-feira: dia de trabalho da Rose
    coordenador.simular_lembrete("08:00")
    mensagens = coordenador.simular_sem_resposta()
    aviso = next(m for m in mensagens if m.para == "ana")
    assert "Os remédios das 8h (Losartana e Vitamina D) da Dona Maria ainda não foram confirmados (1h00" in aviso.texto
    assert "a Rose" in aviso.texto
    assert any(m.para == "rose" for m in mensagens) and any(m.para == "maria" for m in mensagens)


def test_julio_recusa_e_a_rede_sugere_outra_pessoa(coordenador, estado):
    coordenador.processar("ana", audio=b"RIFF", mime="audio/wav")
    coordenador.processar("ana", "É no hospital do bairro. Pode perguntar pro Júlio e procura a farmácia.")
    r = coordenador.processar("julio", "Não consigo, vou estar viajando")
    assert respostas_para(r, "julio")[0] == "Tudo bem, obrigado por avisar! 💛"
    assert "O Júlio não pode" in respostas_para(r, "ana")[0]
    assert estado.itens[0].acompanhante is None
