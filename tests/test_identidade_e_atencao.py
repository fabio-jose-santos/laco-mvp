"""Identidade do agente (público, propósito, limites, regras, proteções), um assunto de cada vez (fila de avisos),
contexto do usuário e dados externos (feriados, índice UV, qualidade do ar, Farmácia Popular) e memória de gostos."""
from datetime import date, datetime, timedelta

import pytest

from laco import atividade, clima as modulo_clima, farmacia_popular, feriados, identidade
from laco import feriados as modulo_feriados
from laco.compras import pendentes
from laco.clima import ar_ruim, buscar_previsao, buscar_qualidade_ar, texto_ar, texto_uv, uv_alto
from laco.lembretes import texto_lembrete_consulta
from laco.llm import ClienteSimulado
from laco.modelos import TZ, DiaClima, Item, PerfilSaude, QualidadeAr
from laco.organizador import FORMATO_JSON, SISTEMA_ORGANIZADOR
from laco.recursos import ErroAPI
from laco.respondedor import contexto_familia
from laco.rotina import Rotina

from conftest import respostas_para


class Resposta:
    def __init__(self, status, dados):
        self.status_code = status
        self._dados = dados
        self.text = str(dados)

    def json(self):
        return self._dados


def relogio(estado, dia, hora, minuto=0):
    estado.relogio_ajuste_segundos = (datetime(2026, 11, dia, hora, minuto, tzinfo=TZ) - datetime.now(TZ)).total_seconds()


def tick(coordenador, estado, dia, hora, minuto=0):
    relogio(estado, dia, hora, minuto)
    return Rotina(coordenador).tick()


def para(mensagens, pessoa):
    return [m.texto for m in mensagens if m.para == pessoa]


# ---------------------------------------------------------------------------
# identidade: a estrutura que a faculdade pede, em um lugar só
# ---------------------------------------------------------------------------
def test_identidade_tem_publico_proposito_limites_regras_e_protecoes():
    assert set(identidade.PUBLICO) == {"responsavel", "idoso", "cuidador", "rede"}
    for bloco in (identidade.RESPONSABILIDADES, identidade.LIMITES, identidade.REGRAS, identidade.GUARDRAILS,
                  identidade.DADOS_EXTERNOS):
        assert len(bloco) >= 4
    assert "assistente de cuidado" in identidade.PAPEL and "enfermeir" not in identidade.SISTEMA_BASE.lower()
    limites = " ".join(identidade.LIMITES).lower()
    assert "diagn" in limites and "dose" in limites               # não diagnostica e não mexe em dose
    assert "192" in " ".join(identidade.GUARDRAILS)               # urgência é SAMU, com resposta fixa


def test_prompt_do_respondedor_muda_conforme_quem_fala():
    base = identidade.SISTEMA_BASE
    for secao in ("PÚBLICO", "SUAS RESPONSABILIDADES", "LIMITES", "COMO RESPONDER", "PROTEÇÕES",
                  "USE O CONTEXTO PARA IR ALÉM DA CONVERSA"):
        assert secao in base
    ana = identidade.sistema_respondedor("responsavel", "você")
    maria = identidade.sistema_respondedor("idoso", "a senhora", voz=True)
    assert ana.startswith(base) and maria.startswith(base)       # a parte fixa vem primeiro (igual para todos)
    assert identidade.PUBLICO["responsavel"].como_falar in ana and "áudio" not in ana.split(base)[1]
    assert 'Trate por "a senhora"' in maria and "ouve as mensagens em áudio" in maria
    assert ana != identidade.sistema_respondedor("cuidador", "você") != identidade.sistema_respondedor("rede", "você")


def test_organizador_usa_a_mesma_identidade_e_aprende_gostos():
    assert SISTEMA_ORGANIZADOR.startswith(identidade.cabecalho_organizador())
    assert '"gostos"' in SISTEMA_ORGANIZADOR and '"gostos": []' in FORMATO_JSON


def test_apresentacao_diz_quem_e_e_o_que_faz():
    assert identidade.apresentacao("Ana", "da Dona Maria") == (
        "Oi, Ana! 😊 Eu sou o Laço, o assistente de cuidado da família da Dona Maria: organizo consultas, remédios e "
        "tarefas, e aviso cada pessoa só do que é dela.")


# ---------------------------------------------------------------------------
# um assunto de cada vez
# ---------------------------------------------------------------------------
def test_primeiro_dia_da_responsavel_um_assunto_de_cada_vez(coordenador, estado):
    """A cena que confundia: ficha, lembrete de compra e recado de carinho com 1 minuto de diferença."""
    quando = datetime(2026, 11, 7, 13, 43, tzinfo=TZ)
    recebidas = []                                    # (hora, grupos de mensagem para a Ana)
    while quando <= datetime(2026, 11, 7, 21, 0, tzinfo=TZ):
        ana = [m for m in tick(coordenador, estado, 7, quando.hour, quando.minute) if m.para == "ana"]
        if ana:
            recebidas.append((quando, ana))
        if quando == datetime(2026, 11, 7, 13, 45, tzinfo=TZ):
            esperando = {a.assunto: a for a in estado.fila if a.pessoa == "ana"}
            assert set(esperando) == {"compras", "carinho"}
            assert esperando["compras"].rotulo.startswith("Lembrete de compra")
        quando += timedelta(minutes=1)
    assert all(len({m.grupo for m in ana}) == 1 for _, ana in recebidas)        # nunca dois assuntos na mesma hora
    horas = [q for q, _ in recebidas]
    assert all(b - a >= timedelta(minutes=15) for a, b in zip(horas, horas[1:]))  # e com respiro entre eles
    assert "Eu sou o Laço" in recebidas[0][1][0].texto                           # 13:43: só a ficha
    compra = next(q for q, ana in recebidas if any("Lembrete de compra" in m.texto for m in ana))
    assert compra - horas[0] >= timedelta(hours=3)        # só depois que a pergunta da ficha esfriou
    textos = [m.texto for _, ana in recebidas for m in ana]
    assert not any("Que tal um áudio" in t for t in textos)       # o carinho perdeu a janela do dia: não acumula
    assert sum("ainda não" in t for t in textos) == 2             # remédio sem confirmar: aviso de 15 min e de 1 hora


def test_compra_urgente_espera_so_a_conversa_acabar(coordenador, estado):
    estado.familia.remedios[0].estoque = 2            # Losartana acaba amanhã: importante
    tick(coordenador, estado, 7, 13, 30)              # a ficha sai primeiro
    assert not any("Lembrete de compra" in t for t in para(tick(coordenador, estado, 7, 13, 31), "ana"))
    tick(coordenador, estado, 7, 13, 45)              # aviso do remédio (tem hora certa)
    m = tick(coordenador, estado, 7, 14, 0)           # 15 min depois, sem esperar as 3 horas da pergunta em aberto
    assert any("Lembrete de compra" in t for t in para(m, "ana"))


def test_cobranca_do_remedio_para_a_responsavel_e_uma_vez_so(coordenador, estado):
    tick(coordenador, estado, 9, 8, 0)
    assert any("ainda não respondeu" in t for t in para(tick(coordenador, estado, 9, 8, 15), "ana"))
    assert not para(tick(coordenador, estado, 9, 8, 30), "ana")                   # 30 min: só Dona Maria e Rose
    assert any("Vale ligar" in t for t in para(tick(coordenador, estado, 9, 9, 0), "ana"))
    for hora, minuto in ((9, 30), (10, 0), (10, 30)):                             # continua para quem está com ela
        m = tick(coordenador, estado, 9, hora, minuto)
        assert para(m, "maria") and para(m, "rose") and not any("Vale ligar" in t for t in para(m, "ana"))
    assert any("sem confirmação depois de 3 horas" in t for t in para(tick(coordenador, estado, 9, 11, 0), "ana"))


def test_painel_mostra_a_fila_e_os_dados_externos(config, servicos):
    from app import criar_app
    app = criar_app(config, servicos, ClienteSimulado())
    app.testing = True
    cliente = app.test_client()
    cliente.post("/api/relogio", json={"quando": "2026-11-07T13:43"})
    dados = cliente.post("/api/avancar", json={"minutos": 2}).get_json()
    fila = {f["assunto"].split(" (")[0]: f for f in dados["fila"]}
    assert set(fila) == {"Lembrete de compra", "Recado de carinho"}
    assert fila["Lembrete de compra"]["para"] == "Ana" and fila["Lembrete de compra"]["motivo"]
    assert dados["ar"]["indice"] == 42 and dados["ar"]["ruim"] is False
    assert dados["clima"][0]["uv"] and dados["feriados_fonte"]      # BrasilAPI ou, sem internet, o cálculo do Python
    assert [f["nome"] for f in dados["feriados"]][:2] == ["Proclamação da República",
                                                          "Dia Nacional de Zumbi e da Consciência Negra"]


# ---------------------------------------------------------------------------
# contexto do usuário: o que o Laço sabe além da conversa
# ---------------------------------------------------------------------------
def test_contexto_traz_quem_esta_com_ela_tempo_ar_feriados_gostos_e_farmacia_popular(coordenador, estado):
    relogio(estado, 9, 10)
    coordenador.atualizar_clima([], forcar=True)
    estado.idoso.gostos = ["dançar bolero", "novela das nove"]
    contexto = contexto_familia(estado, estado.pessoa("ana"), estado.agora())
    for trecho in ("Agora: segunda-feira, 09/11/2026, 10h (manhã).",
                   "Com Dona Maria agora: Rose (cuidadora, turno até 17:00).",
                   "Tempo hoje: máxima de 29 °C, índice UV 6 (alto).",
                   "Ar agora: qualidade do ar boa (índice 42).",
                   "Feriados nacionais nos próximos 14 dias: domingo, 15/11 (Proclamação da República); sexta, 20/11 "
                   "(Dia Nacional de Zumbi e da Consciência Negra).",
                   "Do que Dona Maria gosta (contado na conversa, bom para puxar assunto): dançar bolero; novela das nove.",
                   "Rose (cuidadora, trabalha seg, qua e sex, 08:00-17:00)",
                   "Losartana e Metformina."):
        assert trecho in contexto
    assert "Vitamina D" not in next(l for l in contexto.split("\n") if l.startswith("Na lista do Farmácia Popular"))
    relogio(estado, 15, 10)                           # domingo e feriado: sem cuidadora, quem confere é a Ana
    contexto = contexto_familia(estado, estado.pessoa("ana"), estado.agora())
    assert "Hoje é feriado (Proclamação da República)." in contexto
    assert "nenhuma cuidadora no turno; quem confere os remédios é Ana." in contexto


# ---------------------------------------------------------------------------
# memória: do que a pessoa idosa gosta
# ---------------------------------------------------------------------------
def test_laco_guarda_do_que_ela_gosta_e_usa_para_puxar_assunto(coordenador, estado):
    relogio(estado, 9, 10)
    r = coordenador.processar("maria", "Eu adorava dançar bolero com meu marido")
    assert estado.idoso.gostos == ["dançar bolero"]
    assert any("Memória: guardei que Dona Maria gosta de dançar bolero" in b for m in r.mensagens for b in m.bastidores)
    coordenador.processar("ana", "A mãe adora fazer bolo de fubá")            # a família também conta
    coordenador.processar("maria", "Eu adorava dançar bolero")                  # repetido não entra duas vezes
    assert estado.idoso.gostos == ["dançar bolero", "fazer bolo de fubá"]
    tarde = para(tick(coordenador, estado, 10, 15, 30), "maria")               # dia par do ano: pergunta da memória
    assert any("me contou sobre" in t and ("bolero" in t or "bolo de fubá" in t) for t in tarde)


# ---------------------------------------------------------------------------
# feriados (BrasilAPI, com plano B calculado pelo Python)
# ---------------------------------------------------------------------------
def test_feriados_calculados_sem_internet():
    dias = {f.data: f.nome for f in feriados.calcular(2026)}
    assert dias[date(2026, 4, 3)] == "Sexta-feira Santa" and date(2026, 11, 20) in dias and len(dias) == 10
    assert feriados.pascoa(2025) == date(2025, 4, 20) and feriados.pascoa(2027) == date(2027, 3, 28)


def test_brasilapi_feriados_e_erros(monkeypatch):
    dados = [{"date": "2026-11-15", "name": "Proclamação da República", "type": "national"},
             {"date": "2026-01-01", "name": "Confraternização mundial", "type": "national"},
             {"date": "2026-07-09", "name": "Revolução Constitucionalista", "type": "state"}]
    monkeypatch.setattr(modulo_feriados.requests, "get", lambda url, **k: Resposta(200, dados))
    lista = feriados.buscar(2026, "teste")
    assert [(f.data, f.nome) for f in lista] == [(date(2026, 1, 1), "Confraternização mundial"),
                                                (date(2026, 11, 15), "Proclamação da República")]
    monkeypatch.setattr(modulo_feriados.requests, "get", lambda url, **k: Resposta(500, {}))
    with pytest.raises(ErroAPI):
        feriados.buscar(2026, "teste")
    monkeypatch.setattr(modulo_feriados.requests, "get", lambda url, **k: Resposta(200, {"erro": "x"}))
    with pytest.raises(ErroAPI):
        feriados.buscar(2026, "teste")


def test_feriado_entra_na_compra_na_semana_e_na_consulta(coordenador, estado):
    assert feriados.aviso_compra(estado, date(2026, 11, 13), date(2026, 11, 16)) == (
        "📌 Domingo, 15/11, é feriado (Proclamação da República): muitas farmácias e a UBS abrem em horário reduzido. "
        "Melhor não deixar para esse dia.")
    assert feriados.aviso_compra(estado, date(2026, 11, 9), date(2026, 11, 12)) == ""
    relogio(estado, 9, 10)
    assert ("📌 *Feriado:* domingo, 15/11 (Proclamação da República). Farmácias, UBS e clínicas podem abrir em horário "
            "reduzido.") in coordenador.texto_semana()
    consulta = Item(id="c1", tipo="consulta", descricao="cardiologista", data=date(2026, 11, 20), criado_por="ana",
                    criado_em=estado.agora())
    assert ("📌 Esse dia é feriado (Dia Nacional de Zumbi e da Consciência Negra): vale confirmar se o atendimento "
            "está mantido.") in texto_lembrete_consulta(estado, consulta, date(2026, 11, 9))


# ---------------------------------------------------------------------------
# Farmácia Popular (lista oficial)
# ---------------------------------------------------------------------------
def test_farmacia_popular_so_o_que_esta_na_lista():
    assert farmacia_popular.cobertos(["Losartana", "Vitamina D", "Metformina"]) == ["Losartana", "Metformina"]
    assert farmacia_popular.fralda_coberta("Fralda geriátrica G", 78)
    assert not farmacia_popular.fralda_coberta("Fralda geriátrica G", 55)
    dica = farmacia_popular.dica(["Losartana", "Metformina"], fralda=True)
    assert dica.startswith("💡 Losartana, Metformina e a fralda geriátrica estão na lista do Farmácia Popular: saem de graça")
    assert "confirme se a dose da receita é a da lista" in dica and "60 anos ou mais" in dica
    assert farmacia_popular.dica(["Losartana"]).startswith("💡 Losartana está na lista do Farmácia Popular: sai de graça")
    assert farmacia_popular.dica([]) == ""


def test_lembrete_de_compra_traz_a_dica_uma_vez_por_semana(coordenador, estado):
    relogio(estado, 9, 10)
    itens = pendentes(estado, estado.agora(), 3)
    primeiro = " ".join(m.texto for m in coordenador.avisar_compras(itens))
    assert "na lista do Farmácia Popular: sa" in primeiro and "Vitamina D" not in primeiro
    relogio(estado, 10, 10)
    assert "lista do Farmácia Popular" not in " ".join(m.texto for m in coordenador.avisar_compras(itens))


# ---------------------------------------------------------------------------
# índice UV e qualidade do ar (Open-Meteo)
# ---------------------------------------------------------------------------
def test_open_meteo_uv_e_qualidade_do_ar(monkeypatch):
    previsao = {"daily": {"time": ["2026-11-09"], "temperature_2m_max": [29.0], "temperature_2m_min": [18.0],
                          "apparent_temperature_max": [30.0], "apparent_temperature_min": [17.0],
                          "uv_index_max": [9.4]}}
    monkeypatch.setattr(modulo_clima.requests, "get", lambda url, **k: Resposta(200, previsao))
    dia = buscar_previsao(-23.56, -46.65, "teste")[0]
    assert dia.uv_max == 9.4 and uv_alto(dia) and "muito alto" in texto_uv(dia.uv_max)
    assert not uv_alto(DiaClima(data=date(2026, 11, 9), uv_max=6.0)) and not uv_alto(DiaClima(data=date(2026, 11, 9)))

    ar = {"current": {"time": "2026-11-09T10:00", "us_aqi": 132}}
    monkeypatch.setattr(modulo_clima.requests, "get", lambda url, **k: Resposta(200, ar))
    leitura = buscar_qualidade_ar(-23.56, -46.65, "teste")
    agora = datetime(2026, 11, 9, 11, 0, tzinfo=TZ)
    assert leitura.indice == 132 and ar_ruim(leitura, agora) and "ruim para idosos" in texto_ar(leitura.indice)
    assert not ar_ruim(leitura, agora + timedelta(hours=7))          # leitura velha não vale
    assert not ar_ruim(QualidadeAr(indice=42, quando=agora), agora) and not ar_ruim(None, agora)
    monkeypatch.setattr(modulo_clima.requests, "get", lambda url, **k: Resposta(200, {"current": {}}))
    with pytest.raises(ErroAPI):
        buscar_qualidade_ar(-23.56, -46.65, "teste")


def _plano_com_caminhada(estado):
    estado.familia.saude = PerfilSaude(liberacao_atividade="sim", mobilidade="sozinha", quedas_no_ano=False)
    estado.plano_atividade = atividade.montar_plano(estado.familia.saude, datetime(2026, 11, 7, tzinfo=TZ))


def test_ar_ruim_leva_a_atividade_para_dentro_de_casa(coordenador, estado, servicos):
    _plano_com_caminhada(estado)
    servicos.indice_ar = 160
    relogio(estado, 10, 6, 30)                        # terça: o plano completo tem caminhada na rua
    coordenador.atualizar_clima([], forcar=True)
    m = tick(coordenador, estado, 10, 9, 0)
    lembrete = next(t for t in para(m, "maria") if t.startswith("🏃 Hora de se mexer"))
    assert "na rua" not in lembrete.lower() and atividade.AVISO_AR in lembrete
    assert any("qualidade do ar está ruim para idosos" in b for x in m for b in x.bastidores)


def test_ar_bom_mantem_a_caminhada_na_rua(coordenador, estado):
    _plano_com_caminhada(estado)
    relogio(estado, 10, 6, 30)
    coordenador.atualizar_clima([], forcar=True)
    lembrete = next(t for t in para(tick(coordenador, estado, 10, 9, 0), "maria") if t.startswith("🏃 Hora de se mexer"))
    assert "na rua" in lembrete.lower() and atividade.AVISO_AR not in lembrete


def test_sem_internet_o_laco_segue_com_o_que_tem(coordenador, estado, servicos):
    servicos.fora_do_ar = {"brasilapi", "open-meteo"}
    relogio(estado, 9, 10)
    coordenador.atualizar_clima([], forcar=True)       # não quebra
    assert feriados.no_dia(estado, date(2026, 11, 15)).nome == "Proclamação da República"   # calculado pelo Python
    assert respostas_para(coordenador.processar("ana", "Oi, tudo bem?"), "ana")
