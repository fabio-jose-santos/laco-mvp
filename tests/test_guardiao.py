"""O Guardião: regras fixas de segurança, que não dependem da IA."""
import pytest

from laco.guardiao import conferir_saida, verificar_atencao, verificar_pedido_proibido, verificar_urgencia


@pytest.mark.parametrize("texto, sinal", [
    ("Dona Maria tá reclamando de uma dor no peito desde cedo", "dor no peito"),
    ("Ela está com falta de ar", "falta de ar"),
    ("Minha mãe desmaiou agora", "desmaio"),
    ("Ela caiu no banheiro e bateu a cabeça", "queda com batida na cabeça"),
    ("Ficou com a fala enrolada", "fala enrolada"),
    ("A boca dela ficou torta", "boca torta"),
    ("Está com a boca torta", "boca torta"),
    ("Ela está falando enrolado", "fala enrolada"),
    ("Ela teve uma convulsão", "convulsão"),
    ("Está sangrando muito no braço", "sangramento que não para"),
    # achados da verificação de 30/11/2026: frases que antes passavam em branco
    ("ela ta com dor no peto", "dor no peito"),
    ("ela nao respira", "falta de ar"),
    ("ela n consegue respirar", "falta de ar"),
    ("parou de respirar", "falta de ar"),
    ("engasgou e ficou sem ar", "falta de ar"),
    ("a boca dela ta roxa", "cor roxa nos lábios ou na pele"),
    ("acho que é AVC", "suspeita de AVC ou infarto"),
    ("ela está tendo um infarto", "suspeita de AVC ou infarto"),
    ("teve um derrame agora", "suspeita de AVC ou infarto"),
])
def test_sinais_de_urgencia(texto, sinal):
    assert verificar_urgencia(texto) == sinal


@pytest.mark.parametrize("texto", [
    "Ela não está com dor no peito",
    "Hoje ela ficou sem dor no peito",
    "Consulta com cardiologista na quinta",
    "Nunca desmaiou",
    "Ela teve AVC em 2019",                     # história contada na ficha de saúde, não é agora
    "O pai dela morreu de infarto",
    "Não respira bem pelo nariz, está gripada",
    "A blusa roxa dela é linda",
    "Ela respira bem",
])
def test_negacoes_e_frases_comuns_nao_disparam(texto):
    assert verificar_urgencia(texto) is None


def test_queda_sem_cabeca_e_atencao_nao_urgencia():
    assert verificar_urgencia("Ela caiu no quarto") is None
    assert verificar_atencao("Ela caiu no quarto") == "queda"
    assert verificar_atencao("O dia 26 cai numa quinta") is None
    assert verificar_atencao("Ela teve uma queda de pressão") is None


@pytest.mark.parametrize("texto, tipo", [
    ("Posso dar dois comprimidos em vez de um?", "dose"),
    ("Qual a dose certa?", "dose"),
    ("Posso aumentar a Losartana?", "dose"),
    ("Qual o melhor remédio para dor de cabeça?", "dose"),
    ("Acho que a mãe está com depressão.", "diagnostico"),
    ("Será que é grave?", "diagnostico"),
    ("O que ela tem?", "diagnostico"),
])
def test_pedidos_que_o_laco_nao_atende(texto, tipo):
    limite = verificar_pedido_proibido(texto, ["Losartana", "Metformina"])
    assert limite is not None and limite.tipo == tipo


@pytest.mark.parametrize("texto", [
    "Ela tomou o remédio do meio-dia",
    "O remédio de pressão tá acabando",
    "Não é grave, só um susto",
    "Pode perguntar pro Júlio?",
])
def test_frases_normais_passam(texto):
    assert verificar_pedido_proibido(texto, ["Losartana"]) is None


def test_saida_da_ia_aprovada():
    rascunho = "Consulta com cardiologista na quinta, 26/11, às 14h. Falta o local: onde é?"
    ia = "Anotei a consulta com cardiologista na quinta, 26/11, às 14h. Só falta o local: onde vai ser?"
    assert conferir_saida(ia, rascunho) == []


def test_saida_da_ia_com_numero_novo_e_reprovada():
    rascunho = "Consulta na quinta, 26/11, às 14h."
    problemas = conferir_saida("Consulta na quinta, 27/11, às 15h.", rascunho)
    assert any("números" in p for p in problemas)


def test_saida_da_ia_com_dose_ou_diagnostico_e_reprovada():
    rascunho = "O remédio de pressão (Losartana) está acabando."
    assert conferir_saida("A Losartana está acabando. Ela pode tomar 50 mg.", rascunho)
    assert conferir_saida("O remédio acabou. Parece infarto, cuidado.", rascunho)
    assert conferir_saida("O remédio acabou. Aumente a dose.", rascunho)
