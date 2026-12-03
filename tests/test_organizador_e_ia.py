"""A IA entende e devolve JSON; o Python confere. Também testa os clientes Gemini e OpenAI sem internet."""
import base64
import json

import pytest

from laco import llm as modulo_llm
from laco.llm import ClienteGemini, ClienteOpenAI, ErroIA
from laco.modelos import ExtracaoIA, ItemExtraido
from laco.organizador import extrair, montar_prompt
from laco.respondedor import responder

from conftest import AGORA_TESTE


class IARoteirizada:
    """Uma IA falsa que devolve respostas prontas, na ordem."""
    nome = "falsa"
    modelo = ""
    descricao = "falsa"

    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.prompts = []

    def gerar_json(self, sistema, usuario):
        self.prompts.append(usuario)
        return self.respostas.pop(0)

    def gerar_texto(self, sistema, usuario):
        self.prompts.append(usuario)
        return self.respostas.pop(0)


def test_tipo_desconhecido_vira_parecido_ou_outro():
    assert ItemExtraido(tipo="consulta_medica").tipo == "consulta"
    assert ItemExtraido(tipo="Remédio Acabou").tipo == "remedio_acabando"
    assert ItemExtraido(tipo="viagem").tipo == "outro"


def test_listas_nulas_viram_vazias():
    extracao = ExtracaoIA.model_validate({"itens": None, "respostas_pendencias": None})
    assert extracao.itens == [] and extracao.respostas_pendencias == []
    item = ItemExtraido.model_validate({"tipo": "consulta", "levar": "receita", "quem_nao_pode": None})
    assert item.levar == ["receita"] and item.quem_nao_pode == []


def test_prompt_tem_contexto_e_pendencias(estado):
    ana = estado.pessoa("ana")
    prompt = montar_prompt(estado, ana, "oi", [], AGORA_TESTE)
    assert "QUEM ESTÁ FALANDO: Ana" in prompt
    assert "Losartana (pressão)" in prompt
    assert "sábado, 07/11/2026" in prompt
    assert prompt.endswith("MENSAGEM:\n<<<\noi\n>>>")           # a parte fixa (formato, exemplo) vai no sistema


def test_json_embrulhado_em_markdown_e_aceito(estado):
    ia = IARoteirizada('```json\n{"resumo": "ok", "itens": [{"tipo": "compra", "descricao": "Fraldas"}]}\n```')
    extracao = extrair(ia, estado, estado.pessoa("ana"), "comprar fraldas", [], AGORA_TESTE)
    assert extracao.itens[0].descricao == "Fraldas"


def test_json_quebrado_pede_correcao_uma_vez(estado):
    ia = IARoteirizada('{"itens": [ quebrado', '{"itens": []}')
    bastidores = []
    extracao = extrair(ia, estado, estado.pessoa("ana"), "oi", [], AGORA_TESTE, bastidores)
    assert extracao.itens == []
    assert any("correção" in b for b in bastidores)
    assert "Sua resposta anterior foi" in ia.prompts[1]


def test_json_quebrado_duas_vezes_vira_erro(estado):
    ia = IARoteirizada("não sei", "também não")
    with pytest.raises(ErroIA):
        extrair(ia, estado, estado.pessoa("ana"), "oi", [], AGORA_TESTE)


def test_respondedor_aprovado_e_reprovado(estado):
    """A IA escreve as bolhas; o Guardião confere os números dos FATOS e reprova o que for inventado."""
    ana = estado.pessoa("ana")
    fatos = ["Consulta na quinta, 26/11, às 14h."]
    bastidores = []
    ia = IARoteirizada('{"bolhas": ["Combinado, Ana! 😊", "A consulta ficou na quinta, 26/11, às 14h."]}')
    bolhas = responder(ia, estado, ana, "consulta quinta 14h", fatos, AGORA_TESTE, bastidores)
    assert bolhas == ["Combinado, Ana! 😊", "A consulta ficou na quinta, 26/11, às 14h."]
    assert "aprovou" in bastidores[-1]
    # a IA mudou a data: reprovado (vai o texto do Python)
    ia = IARoteirizada('{"bolhas": ["Consulta na sexta, 27/11, às 15h."]}')
    assert responder(ia, estado, ana, "consulta quinta 14h", fatos, AGORA_TESTE, bastidores) is None
    assert "reprovou" in bastidores[-1]
    # a IA não manda JSON: o Python responde
    ia = IARoteirizada("Oi! Tudo bem?")
    assert responder(ia, estado, ana, "oi", [], AGORA_TESTE, bastidores) is None


def test_respondedor_conversa_livre_e_limites(estado):
    """Sem fatos (só conversa), a IA conversa à vontade, mas não inventa data e não fala de dose."""
    maria = estado.pessoa("maria")
    bastidores = []
    ia = IARoteirizada('{"bolhas": ["Que lindo, Dona Maria! 💛", "Qual era a música que vocês dançavam?"]}')
    assert responder(ia, estado, maria, "Eu dançava muito com meu marido", [], AGORA_TESTE, bastidores)
    ia = IARoteirizada('{"bolhas": ["Pode tomar 2 comprimidos de Losartana hoje."]}')
    assert responder(ia, estado, maria, "posso tomar mais um?", [], AGORA_TESTE, bastidores) is None
    ia = IARoteirizada('{"bolhas": ["Sua consulta é dia 30/11 às 10h."]}')
    assert responder(ia, estado, maria, "quando é minha consulta?", [], AGORA_TESTE, bastidores) is None
    # o contexto da família vai junto (remédios do cadastro, conversa recente)
    ia = IARoteirizada('{"bolhas": ["Oi, Dona Maria! 😊"]}')
    responder(ia, estado, maria, "oi", [], AGORA_TESTE, bastidores)
    assert "Losartana" in ia.prompts[-1] and "MENSAGEM de Dona Maria" in ia.prompts[-1]


def test_coordenador_usa_as_bolhas_da_ia(estado, servicos, config):
    """Com a IA ligada, a resposta sai em bolhas escritas por ela (e conferidas pelo Guardião)."""
    from laco.coordenador import Coordenador
    config.usar_redator_ia = True
    organizador = json.dumps({"resumo": "conversa", "itens": [], "respostas_pendencias": []})
    ia = IARoteirizada(organizador, '{"bolhas": ["Oi, Ana! 😊", "Como está a Dona Maria hoje?"]}')
    c = Coordenador(estado, ia, servicos, config)
    r = c.processar("ana", "Hoje o dia foi corrido por aqui")
    textos = [m.texto for m in r.mensagens if m.de == "laco" and m.para == "ana"]
    assert textos == ["Oi, Ana! 😊", "Como está a Dona Maria hoje?"]
    assert len({m.grupo for m in r.mensagens if m.de == "laco"}) == 1


def test_cumprimento_pula_o_organizador_e_economiza_uma_chamada(estado, servicos, config):
    from laco.coordenador import Coordenador
    config.usar_redator_ia = True
    ia = IARoteirizada('{"bolhas": ["Oi, Ana! 😊 Tudo ótimo por aqui."]}')
    r = Coordenador(estado, ia, servicos, config).processar("ana", "Oi, tudo bem?")
    assert len(ia.prompts) == 1                                    # só a conversa, sem o Organizador
    assert [m.texto for m in r.mensagens if m.de == "laco"] == ["Oi, Ana! 😊 Tudo ótimo por aqui."]


class RespostaFalsa:
    def __init__(self, status, dados=None, texto=""):
        self.status_code = status
        self._dados = dados
        self.text = texto or json.dumps(dados or {})

    def json(self):
        return self._dados


def test_cliente_gemini_monta_a_chamada_certa(monkeypatch):
    chamadas = []

    def post(url, headers=None, json=None, timeout=None, **kw):
        chamadas.append((url, headers, json))
        return RespostaFalsa(200, {"candidates": [{"content": {"parts": [{"text": '{"itens": []}'}]}}]})

    monkeypatch.setattr(modulo_llm.requests, "post", post)
    cliente = ClienteGemini("CHAVE", "gemini-3.5-flash-lite")
    assert cliente.gerar_json("sistema", "usuario") == '{"itens": []}'
    url, cabecalho, corpo = chamadas[0]
    assert url.endswith("/models/gemini-3.5-flash-lite:generateContent")
    assert cabecalho["x-goog-api-key"] == "CHAVE"
    assert corpo["systemInstruction"]["parts"][0]["text"] == "sistema"
    assert corpo["generationConfig"]["responseMimeType"] == "application/json"
    assert "temperature" not in corpo["generationConfig"]  # Gemini 3: temperatura padrão

    cliente.transcrever(b"RIFFabc", "audio/wav")
    partes = chamadas[1][2]["contents"][0]["parts"]
    assert partes[1]["inlineData"] == {"mimeType": "audio/wav", "data": base64.b64encode(b"RIFFabc").decode()}


def test_cliente_gemini_explica_chave_errada(monkeypatch):
    monkeypatch.setattr(modulo_llm.requests, "post",
                        lambda *a, **k: RespostaFalsa(400, texto='{"error": {"message": "API key not valid"}}'))
    with pytest.raises(ErroIA, match="chave"):
        ClienteGemini("ERRADA", "gemini-3.5-flash-lite").gerar_texto("s", "u")


def test_cliente_openai(monkeypatch):
    chamadas = []

    def post(url, headers=None, json=None, files=None, data=None, timeout=None):
        chamadas.append((url, json, files, data))
        if url.endswith("/transcriptions"):
            return RespostaFalsa(200, {"text": "olá"})
        return RespostaFalsa(200, {"choices": [{"message": {"content": '{"itens": []}'}}]})

    monkeypatch.setattr(modulo_llm.requests, "post", post)
    cliente = ClienteOpenAI("CHAVE", "gpt-4o-mini", "whisper-1")
    assert cliente.gerar_json("s", "u") == '{"itens": []}'
    assert chamadas[0][1]["response_format"] == {"type": "json_object"}
    assert cliente.transcrever(b"abc", "audio/ogg") == "olá"
    assert chamadas[1][2]["file"][0] == "audio.ogg"
    assert chamadas[1][3]["language"] == "pt"


def test_gemini_antigo_recebe_temperatura_baixa(monkeypatch):
    corpos = []

    def post(url, headers=None, json=None, timeout=None, **kw):
        corpos.append(json)
        return RespostaFalsa(200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

    monkeypatch.setattr(modulo_llm.requests, "post", post)
    ClienteGemini("CHAVE", "gemini-2.5-flash").gerar_texto("s", "u")
    ClienteGemini("CHAVE", "gemini-3.8-flash").gerar_texto("s", "u")
    assert corpos[0]["generationConfig"]["temperature"] == 0.4
    assert "thinkingConfig" not in corpos[0]["generationConfig"]           # o 2.5 não tem o ajuste de pensamento
    assert corpos[1]["generationConfig"] == {"thinkingConfig": {"thinkingLevel": "low"}}  # Gemini 3: pensa pouco


def test_conversa_usa_o_modelo_esperto_e_volta_ao_principal_sem_cota(monkeypatch):
    urls = []
    respostas = [RespostaFalsa(200, {"candidates": [{"content": {"parts": [{"text": '{"bolhas": ["oi"]}'}]}}]}),
                 RespostaFalsa(429, texto="RESOURCE_EXHAUSTED"),
                 RespostaFalsa(200, {"candidates": [{"content": {"parts": [{"text": '{"bolhas": ["oi"]}'}]}}]}),
                 RespostaFalsa(200, {"candidates": [{"content": {"parts": [{"text": '{"bolhas": ["oi"]}'}]}}]})]

    def post(url, headers=None, json=None, timeout=None, **kw):
        urls.append(url)
        return respostas.pop(0)

    monkeypatch.setattr(modulo_llm.requests, "post", post)
    cliente = ClienteGemini("CHAVE", "gemini-3.5-flash-lite", modelo_conversa="gemini-3.8-flash")
    assert cliente.gerar_conversa("s", "u") == '{"bolhas": ["oi"]}'
    assert "gemini-3.8-flash:" in urls[0]
    assert cliente.gerar_conversa("s", "u") == '{"bolhas": ["oi"]}'     # cota do 3.8 acabou: usou o principal
    assert "gemini-3.8-flash:" in urls[1] and "gemini-3.5-flash-lite:" in urls[2]
    cliente.gerar_conversa("s", "u")                                       # e não insiste no 3.8 por um tempo
    assert "gemini-3.5-flash-lite:" in urls[3]
    assert "3.8-flash na conversa" in cliente.descricao


def test_modelo_sem_ajuste_de_pensamento_tenta_de_novo_sem(monkeypatch):
    corpos = []
    respostas = [RespostaFalsa(400, texto="Unknown name thinkingConfig"),
                 RespostaFalsa(200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})]

    def post(url, headers=None, json=None, timeout=None, **kw):
        corpos.append(json)
        return respostas.pop(0)

    monkeypatch.setattr(modulo_llm.requests, "post", post)
    assert ClienteGemini("CHAVE", "gemini-3.5-flash-lite").gerar_texto("s", "u") == "ok"
    assert "generationConfig" not in corpos[1]


def test_gemini_ignora_pensamentos_do_modelo(monkeypatch):
    partes = [{"text": "pensando em voz alta...", "thought": True}, {"text": '{"itens": []}', "thoughtSignature": "abc"}]
    monkeypatch.setattr(modulo_llm.requests, "post",
                        lambda *a, **k: RespostaFalsa(200, {"candidates": [{"content": {"parts": partes}}]}))
    assert ClienteGemini("CHAVE", "gemini-3.8-flash").gerar_json("s", "u") == '{"itens": []}'


def test_gemini_tenta_de_novo_quando_esta_sobrecarregado(monkeypatch):
    respostas = [RespostaFalsa(503, texto="The model is overloaded"),
                 RespostaFalsa(200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})]
    monkeypatch.setattr(modulo_llm, "PAUSA_NOVA_TENTATIVA", 0)
    monkeypatch.setattr(modulo_llm.requests, "post", lambda *a, **k: respostas.pop(0))
    assert ClienteGemini("CHAVE", "gemini-3.5-flash-lite").gerar_texto("s", "u") == "ok"


def test_gemini_nao_repete_quando_o_limite_acaba(monkeypatch):
    chamadas = []

    def post(*a, **k):
        chamadas.append(1)
        return RespostaFalsa(429, texto="RESOURCE_EXHAUSTED")

    monkeypatch.setattr(modulo_llm.requests, "post", post)
    with pytest.raises(ErroIA, match="cota grátis do dia"):
        ClienteGemini("CHAVE", "gemini-3.5-flash-lite").gerar_texto("s", "u")
    assert len(chamadas) == 1


def test_gemini_explica_modelo_indisponivel(monkeypatch):
    monkeypatch.setattr(modulo_llm.requests, "post", lambda *a, **k: RespostaFalsa(
        404, texto='{"error": {"message": "models/gemini-2.5-flash is no longer available to new users"}}'))
    with pytest.raises(ErroIA, match='modelo "gemini-2.5-flash" não está disponível.*gemini-3.5-flash-lite'):
        ClienteGemini("CHAVE", "gemini-2.5-flash").gerar_texto("s", "u")
