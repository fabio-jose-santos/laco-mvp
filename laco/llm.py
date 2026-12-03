"""Cliente de IA: a única parte do código que conversa com o modelo de linguagem.

Três opções, escolhidas no .env (LACO_IA):
- "gemini": Google Gemini pela API REST (tem camada gratuita no Google AI Studio)
- "openai": OpenAI pela API REST (paga por uso)
- "simulado": sem IA nenhuma; regras simples que só entendem o roteiro da demo.
  Serve para testar a tela sem chave. A demo oficial usa Gemini ou OpenAI.

Chamamos as APIs direto com `requests`, sem bibliotecas extras: fica mais fácil
ver o que vai e o que volta (Usuário -> Python -> LLM).
"""
from __future__ import annotations

import base64
import json
import logging
import re
import threading
import time
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

import requests

from .config import MODELO_GEMINI_PADRAO, Config
from .texto import normalizar


class ErroIA(Exception):
    """Algo deu errado ao falar com a IA (sem internet, chave errada, limite de uso...)."""


class ClienteIA:
    nome = "base"
    modelo = ""

    @property
    def descricao(self) -> str:
        return f"{self.nome} ({self.modelo})" if self.modelo else self.nome

    def gerar_json(self, sistema: str, usuario: str) -> str:
        raise NotImplementedError

    def gerar_texto(self, sistema: str, usuario: str) -> str:
        raise NotImplementedError

    def transcrever(self, audio: bytes, mime: str) -> str:
        raise NotImplementedError

    def gerar_conversa(self, sistema: str, usuario: str) -> str:
        """A resposta da conversa (JSON com as bolhas). Por padrão, o mesmo modelo do resto."""
        return self.gerar_json(sistema, usuario)


ERROS_PASSAGEIROS = (500, 502, 503, 504)  # o serviço caiu ou está sobrecarregado: vale tentar de novo
PAUSA_NOVA_TENTATIVA = 2.0  # segundos


def _erro_http(servico: str, resposta: requests.Response, modelo: str = "") -> ErroIA:
    trecho = resposta.text[:400]
    baixo = trecho.lower()
    gemini = servico == "Gemini"
    if resposta.status_code == 404 or "no longer available" in baixo or "is not found" in baixo:
        nome = f' "{modelo}"' if modelo else ""
        dica = f" (sugestão: GEMINI_MODELO={MODELO_GEMINI_PADRAO})" if gemini else ""
        return ErroIA(f"{servico}: o modelo{nome} não está disponível para esta chave. "
                      f"Confira o nome do modelo no arquivo .env{dica}.")
    if (resposta.status_code in (401, 403) or "api key not valid" in baixo
            or "api_key_invalid" in baixo or "invalid_api_key" in baixo):
        return ErroIA(f"{servico}: a chave da API foi recusada. Confira a chave no arquivo .env.")
    if resposta.status_code == 429:
        extra = " Se continuar, a cota grátis do dia acabou (ela renova de madrugada)." if gemini else ""
        return ErroIA(f"{servico}: limite de uso atingido. Espere um minuto e tente de novo.{extra}")
    if resposta.status_code in ERROS_PASSAGEIROS:
        return ErroIA(f"{servico} está instável agora (erro {resposta.status_code}). "
                      "Tente de novo em alguns segundos.")
    return ErroIA(f"{servico} respondeu com erro {resposta.status_code}: {trecho[:300]}")


def _pensa(modelo: str) -> bool:
    """Os modelos Gemini 3 em diante "pensam" antes de responder e aceitam pensar pouco (thinkingLevel)."""
    nome = modelo.lower().removeprefix("models/")
    return nome.startswith("gemini-") and not nome.startswith(("gemini-1", "gemini-2"))


def _aceita_temperatura(modelo: str) -> bool:
    """O guia do Gemini 3 pede para manter a temperatura padrão (1.0): abaixar pode deixar
    o modelo repetitivo ou pior. Por isso só mandamos temperatura para os modelos antigos."""
    nome = modelo.lower().removeprefix("models/")
    return nome.startswith(("gemini-1", "gemini-2", "gemma"))


# ---------------------------------------------------------------------------
# Google Gemini
# ---------------------------------------------------------------------------
class ClienteGemini(ClienteIA):
    nome = "Gemini"
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"

    def __init__(self, chave: str, modelo: str, timeout: int = 90, modelo_conversa: str = "",
                 pensamento: str = "baixo"):
        self.chave = chave
        self.modelo = modelo                      # organizar a mensagem (JSON) e transcrever áudio: rápido e barato
        self.modelo_conversa = modelo_conversa    # escrever a conversa: mais esperto (cota grátis menor)
        self.timeout = timeout
        self.pensamento = pensamento              # "baixo": o modelo pensa menos (mais rápido, menos tokens)
        self._sem_pensamento: set[str] = set()    # modelos que não aceitam o ajuste de pensamento
        self._conversa_pausada_ate = 0.0          # cota do modelo da conversa acabou: usa o principal por um tempo

    @property
    def descricao(self) -> str:
        if self.modelo_conversa and self.modelo_conversa != self.modelo:
            return f"{self.nome} ({self.modelo} + {self.modelo_conversa} na conversa)"
        return f"{self.nome} ({self.modelo})"

    def _enviar(self, corpo: dict, modelo: Optional[str] = None) -> requests.Response:
        """Manda o pedido ao Gemini. Se a conexão cair ou o Gemini estiver sobrecarregado
        (erro 5xx), espera 2 segundos e tenta mais uma vez. Limite de uso (429) não repete,
        para não gastar a cota."""
        for tentativa in (1, 2):
            try:
                resposta = requests.post(
                    self.URL.format(modelo=modelo or self.modelo),
                    headers={"x-goog-api-key": self.chave, "Content-Type": "application/json"},
                    json=corpo,
                    timeout=self.timeout,
                )
            except requests.ConnectionError as erro:
                if tentativa == 1:
                    time.sleep(PAUSA_NOVA_TENTATIVA)
                    continue
                raise ErroIA("Não consegui falar com o Gemini (sem conexão). Confira a internet.") from erro
            except requests.RequestException as erro:
                raise ErroIA(f"Não consegui falar com o Gemini ({erro.__class__.__name__}). Confira a internet.") from erro
            if resposta.status_code in ERROS_PASSAGEIROS and tentativa == 1:
                time.sleep(PAUSA_NOVA_TENTATIVA)
                continue
            return resposta
        raise ErroIA("Não consegui falar com o Gemini.")  # pragma: no cover - o laço sempre retorna antes

    def _chamar(self, sistema: Optional[str], partes: list[dict], json_mode: bool, temperatura: float = 0.2,
                modelo: Optional[str] = None) -> str:
        modelo = modelo or self.modelo
        corpo: dict = {"contents": [{"role": "user", "parts": partes}]}
        configuracao: dict = {}
        if _aceita_temperatura(modelo):
            configuracao["temperature"] = temperatura
        if json_mode:
            configuracao["responseMimeType"] = "application/json"
        pensar = self.pensamento == "baixo" and _pensa(modelo) and modelo not in self._sem_pensamento
        if pensar:   # organizar e conversar não precisam de "raciocínio longo": economiza tokens e tempo
            configuracao["thinkingConfig"] = {"thinkingLevel": "low"}
        if configuracao:
            corpo["generationConfig"] = configuracao
        if sistema:
            corpo["systemInstruction"] = {"parts": [{"text": sistema}]}
        resposta = self._enviar(corpo, modelo)
        if resposta.status_code == 400 and pensar and "think" in resposta.text.lower():
            self._sem_pensamento.add(modelo)       # este modelo não aceita o ajuste: tenta sem (uma vez só)
            return self._chamar(sistema, partes, json_mode, temperatura, modelo)
        if resposta.status_code != 200:
            raise _erro_http("Gemini", resposta, modelo)
        dados = resposta.json()
        try:
            candidato = dados["candidates"][0]
            texto = "".join(
                parte.get("text", "")
                for parte in candidato["content"]["parts"]
                if not parte.get("thought")  # "pensamentos" do modelo não entram na resposta
            )
        except (KeyError, IndexError, TypeError) as erro:
            motivo = (dados.get("promptFeedback") or {}).get("blockReason") or str(dados)[:200]
            raise ErroIA(f"O Gemini não devolveu texto ({motivo}).") from erro
        if not texto.strip():
            raise ErroIA("O Gemini devolveu uma resposta vazia.")
        return texto

    def gerar_json(self, sistema: str, usuario: str) -> str:
        return self._chamar(sistema, [{"text": usuario}], json_mode=True)

    def gerar_texto(self, sistema: str, usuario: str) -> str:
        return self._chamar(sistema, [{"text": usuario}], json_mode=False, temperatura=0.4)

    def gerar_conversa(self, sistema: str, usuario: str) -> str:
        """A conversa usa o modelo mais esperto. Se a cota dele acabar (ou ele não existir para a chave), o Laço
        volta sozinho para o modelo principal por 1 hora, sem travar a resposta."""
        if self.modelo_conversa and self.modelo_conversa != self.modelo and time.time() >= self._conversa_pausada_ate:
            try:
                return self._chamar(sistema, [{"text": usuario}], json_mode=True, temperatura=0.5,
                                    modelo=self.modelo_conversa)
            except ErroIA:
                self._conversa_pausada_ate = time.time() + 3600
        return self._chamar(sistema, [{"text": usuario}], json_mode=True, temperatura=0.5)

    def transcrever(self, audio: bytes, mime: str) -> str:
        partes = [
            {"text": "Transcreva este áudio em português do Brasil exatamente como foi falado. "
                     "Não comente, não resuma e não corrija. Se não houver fala, responda apenas: [sem fala]"},
            {"inlineData": {"mimeType": mime or "audio/wav", "data": base64.b64encode(audio).decode("ascii")}},
        ]
        return self._chamar(None, partes, json_mode=False, temperatura=0.0).strip()


# ---------------------------------------------------------------------------
# OpenAI
# ---------------------------------------------------------------------------
class ClienteOpenAI(ClienteIA):
    nome = "OpenAI"
    URL_CHAT = "https://api.openai.com/v1/chat/completions"
    URL_TRANSCRICAO = "https://api.openai.com/v1/audio/transcriptions"

    def __init__(self, chave: str, modelo: str, modelo_transcricao: str, timeout: int = 90):
        self.chave = chave
        self.modelo = modelo
        self.modelo_transcricao = modelo_transcricao
        self.timeout = timeout

    def _chat(self, sistema: str, usuario: str, json_mode: bool, temperatura: float) -> str:
        corpo: dict = {
            "model": self.modelo,
            "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
            "temperature": temperatura,
        }
        if json_mode:
            corpo["response_format"] = {"type": "json_object"}
        cabecalho = {"Authorization": f"Bearer {self.chave}"}
        try:
            resposta = requests.post(self.URL_CHAT, headers=cabecalho, json=corpo, timeout=self.timeout)
            if resposta.status_code == 400 and "temperature" in resposta.text:
                # alguns modelos novos não aceitam ajustar a temperatura
                corpo.pop("temperature")
                resposta = requests.post(self.URL_CHAT, headers=cabecalho, json=corpo, timeout=self.timeout)
        except requests.RequestException as erro:
            raise ErroIA(f"Não consegui falar com a OpenAI ({erro.__class__.__name__}). Confira a internet.") from erro
        if resposta.status_code != 200:
            raise _erro_http("OpenAI", resposta)
        try:
            return resposta.json()["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as erro:
            raise ErroIA("A OpenAI devolveu uma resposta num formato inesperado.") from erro

    def gerar_json(self, sistema: str, usuario: str) -> str:
        return self._chat(sistema, usuario, json_mode=True, temperatura=0.2)

    def gerar_texto(self, sistema: str, usuario: str) -> str:
        return self._chat(sistema, usuario, json_mode=False, temperatura=0.4)

    def transcrever(self, audio: bytes, mime: str) -> str:
        extensao = {"audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/webm": "webm",
                    "audio/mp4": "m4a", "audio/x-m4a": "m4a"}.get((mime or "").split(";")[0], "wav")
        try:
            resposta = requests.post(
                self.URL_TRANSCRICAO,
                headers={"Authorization": f"Bearer {self.chave}"},
                files={"file": (f"audio.{extensao}", audio, mime or "audio/wav")},
                data={"model": self.modelo_transcricao, "language": "pt"},
                timeout=self.timeout,
            )
        except requests.RequestException as erro:
            raise ErroIA(f"Não consegui falar com a OpenAI ({erro.__class__.__name__}).") from erro
        if resposta.status_code != 200:
            raise _erro_http("OpenAI (transcrição)", resposta)
        return (resposta.json().get("text") or "").strip()


# ---------------------------------------------------------------------------
# Modo simulado (sem IA): só para testar a tela e rodar os testes automáticos
# ---------------------------------------------------------------------------
FRASE_AUDIO_SIMULADO = (
    "Laço, a mãe tem cardiologista quinta, dia 26, às duas da tarde, e precisa levar os exames de sangue. "
    "O remédio de pressão dela tá acabando. Eu não consigo levar, saio do trabalho às seis. "
    "Vê se o Júlio consegue."
)

_DIAS = r"(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:-feira)?"
_NUM = r"(?:\d{1,2}(?:[:h]\d{2})?h?|uma|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze)"
_SIM = {"sim", "s", "pode", "ok", "okay", "beleza", "blz", "claro", "consigo", "posso", "levo", "vou",
        "isso", "combinado", "fechado", "1", "tomei", "tomou", "certo", "quero", "procura", "pergunta"}


class ClienteSimulado(ClienteIA):
    nome = "Simulado (sem IA)"
    modelo = ""

    def transcrever(self, audio: bytes, mime: str) -> str:
        return FRASE_AUDIO_SIMULADO

    def gerar_texto(self, sistema: str, usuario: str) -> str:
        m = re.search(r"RASCUNHO:\n<<<\n(.*)\n>>>", usuario, re.S)
        return m.group(1) if m else ""

    def gerar_json(self, sistema: str, usuario: str) -> str:
        mensagem = re.search(r"MENSAGEM:\n<<<\n(.*?)\n>>>", usuario, re.S)
        texto = mensagem.group(1) if mensagem else ""
        falante = re.search(r"QUEM ESTÁ FALANDO: ([^(\n]+)", usuario)
        nome_falante = falante.group(1).strip() if falante else "eu"
        pendencias = re.findall(r"- id=(\S+) \| tipo=(\S+) \| campo=(\S+)", usuario)
        idoso = bool(re.search(r"QUEM ESTÁ FALANDO: [^\n]*\(pessoa idosa\)", usuario))
        return json.dumps(_extrair_simulado(texto, nome_falante, pendencias, idoso), ensure_ascii=False)


SIGLAS = {"ubs": "UBS", "upa": "UPA", "ama": "AMA", "sus": "SUS", "caps": "CAPS", "hc": "HC"}


def _nome_proprio(texto: str) -> str:
    """'hospital santa catarina' -> 'Hospital Santa Catarina' (o simulador lê o texto sem maiúsculas)."""
    return " ".join(SIGLAS.get(w, w if w in ("de", "da", "do", "das", "dos", "e") else w.capitalize())
                    for w in texto.split())


def _gostos_simulados(texto: str, idoso: bool) -> list[str]:
    """'Eu adorava dançar bolero com meu marido' -> ['dançar bolero'] (do jeito que foi dito, com acento)."""
    t = texto.lower()
    verbos = (r"(?:eu )?(?:adoro|adorava|gosto (?:muito )?de|gostava (?:muito )?de|amo|amava)" if idoso else
              r"(?:ela|ele|a m[aã]e|o pai|a v[oó]|o v[oô]|a dona maria) "
              r"(?:adora|adorava|gosta (?:muito )?de|gostava (?:muito )?de|ama)")
    fim = r"(?=\s+(?:com|quando|e|na|no|nas|nos|todo|toda|porque)\b|[.,!?;]|$)"
    achados = []
    for m in re.finditer(verbos + r"\s+([a-zà-ÿ ]{3,40}?)" + fim, t):
        gosto = m.group(1).strip()
        if gosto and not re.match(r"(?:voce|você|vc|ela|ele|isso|tudo|nada|conversar com voce)\b", gosto):
            achados.append(gosto)
    return achados[:3]


def _extrair_simulado(texto: str, nome_falante: str, pendencias: list[tuple[str, str, str]],
                      idoso: bool = False) -> dict:
    t = normalizar(texto)
    palavras = re.findall(r"[a-z0-9]+", t)
    curto_sim = bool(palavras) and palavras[0] in _SIM and "nao" not in palavras
    curto_nao = bool(palavras) and (palavras[0] in {"nao", "n", "2"} or "nao" in palavras[:2])
    # um "não" responde à pergunta mais recente: se ela é a ficha de saúde, as ofertas antigas ficam como estão
    if curto_nao and pendencias and pendencias[-1][1] in ("ficha_saude", "triagem_atividade"):
        curto_nao = False
    resultado: dict = {"resumo": "", "itens": [], "respostas_pendencias": []}

    # Respostas a perguntas pendentes
    for pid, tipo, campo in pendencias:
        if tipo == "campo":
            valor = None
            if campo == "local":
                m = re.search(r"\b(?:é|e|fica|será|sera|vai ser)\s+(?:no|na|em)\s+([^.,;!?]+)", texto, re.I)
                valor = m.group(1).strip() if m else None
            elif campo == "data":
                m = re.search(rf"({_DIAS}(?:,? dia \d{{1,2}})?|dia \d{{1,2}}|\d{{1,2}}/\d{{1,2}}|amanha|hoje)", t)
                valor = m.group(1) if m else None
            elif campo == "hora":
                m = re.search(rf"(\b(?:as|a) {_NUM}(?: e meia)?(?: da (?:manha|tarde|noite))?|meio[ -]dia)", t)
                valor = m.group(1) if m else None
            if valor:
                resultado["respostas_pendencias"].append({"pendencia_id": pid, "valor": valor})
        elif tipo == "caixa_remedio":
            m = re.search(r"\d+", t)
            if m:
                resultado["respostas_pendencias"].append({"pendencia_id": pid, "valor": m.group(0)})
        elif tipo == "oferta_farmacias":
            if "farmacia" in t or curto_sim:
                resultado["respostas_pendencias"].append({"pendencia_id": pid, "aceitou": True})
            elif curto_nao:
                resultado["respostas_pendencias"].append({"pendencia_id": pid, "aceitou": False})
        elif tipo == "oferta_convite":
            if "pergunt" in t or curto_sim:
                resultado["respostas_pendencias"].append({"pendencia_id": pid, "aceitou": True})
            elif curto_nao:
                resultado["respostas_pendencias"].append({"pendencia_id": pid, "aceitou": False})
        elif tipo in ("oferta_anotar", "convite", "confirmar_remedio", "conferir_remedio"):
            porem = re.search(r"\b(?:mas|porem|so que|só que)\b\s*(.+)$", texto.strip(), re.I)
            ressalva = porem.group(1).strip(" .") if porem else None
            if re.search(r"\btalvez\b|\bdepende\b|nao sei se (?:consigo|posso|vou|tomei|tomou)|nao (?:me )?lembro|"
                         r"acho que (?:ja )?(?:tomei|tomou)|nao tenho certeza", t):
                resultado["respostas_pendencias"].append({"pendencia_id": pid, "aceitou": None,
                                                          "ressalva": ressalva or texto.strip()})
            elif "anot" in t or curto_sim:
                resultado["respostas_pendencias"].append({"pendencia_id": pid, "aceitou": True, "ressalva": ressalva})
            elif curto_nao:
                resultado["respostas_pendencias"].append({"pendencia_id": pid, "aceitou": False, "ressalva": ressalva})

    # Consultas (não na resposta da ficha de saúde, que fala do médico mas não marca consulta)
    ficha_pendente = any(p[1] in ("triagem_atividade", "ficha_saude") for p in pendencias)
    pista_ficha = re.search(r"\bliberou\b|bengala|andador|anda sozinha|alergic|usa fralda|nao usa fralda|engol|engasg|"
                            r"oculos|aparelho auditivo|\bouve\b|escuta mal|enxerga|esquece|aguenta|dentadura|pouco sal|"
                            r"pouco acucar|diagnostic|nao caiu|nunca perguntamos", t)
    triagem_pendente = bool(pista_ficha)
    m = None if triagem_pendente else re.search(r"\b(cardiologista|geriatra|dentista|oftalmologista|ortopedista|neurologista|dermatologista|"
                  r"clinico geral|fisioterapia|consulta|medico|medica)\b", t)
    if m:
        quando = re.search(rf"({_DIAS}(?:,? dia \d{{1,2}})?|dia \d{{1,2}}(?: de [a-z]+)?|\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?|"
                           rf"depois de amanha|amanha|hoje|semana que vem)", t)
        hora = re.search(rf"(\b(?:as|a) {_NUM}\b(?: e meia)?(?: da (?:manha|tarde|noite))?|meio[ -]dia)", t)
        levar = re.findall(r"levar (?:os |as |o |a )?(exames? de [a-z]+|receitas?|documentos?|cartao do sus)", t)
        local = re.search(r"\b(?:no|na) (hospital [a-z ]+?|clinica [a-z ]+?|ubs [a-z ]+?|posto [a-z ]+?)(?:[.,;]|$)", t)
        nao_pode = bool(re.search(r"\bnao (?:consigo|posso|vou conseguir) (?:levar|ir|acompanhar)", t))
        sugerida = re.search(r"\b(?:ve|veja|pergunta|pergunte|pede|peca) (?:se |pro |pra |para |ao )?(?:o |a )?([a-z]+) "
                             r"(?:consegue|pode|leva)", t)
        especialidade = m.group(1)
        resultado["itens"].append({
            "tipo": "consulta",
            "descricao": "Consulta" if especialidade in ("consulta", "medico", "medica") else especialidade.capitalize(),
            "quando_texto": quando.group(1) if quando else None,
            "hora_texto": hora.group(1) if hora else None,
            "local": _nome_proprio(local.group(1).strip()) if local else None,
            "levar": levar,
            "precisa_acompanhante": nao_pode or bool(sugerida) or "levar ela" in t or "acompanhar" in t,
            "pessoa_sugerida": sugerida.group(1) if sugerida else None,
            "quem_nao_pode": [nome_falante] if nao_pode else [],
        })

    # Outras saídas da pessoa idosa (banco, cabeleireiro, igreja...)
    lugares = {"banco": "Ida ao banco", "cabeleireiro": "Ida ao cabeleireiro", "igreja": "Ida à igreja",
               "missa": "Missa", "mercado": "Ida ao mercado", "correio": "Ida ao correio", "cartorio": "Ida ao cartório",
               "loterica": "Ida à lotérica", "feira": "Ida à feira"}
    m = re.search(r"\b(?:levar|leva|acompanhar|ir com) (?:a mae|ela|a vo|a dona maria) (?:ao|a|na|no|para o|para a|pra) "
                  r"(" + "|".join(lugares) + r")\b", t)
    if m:
        quando = re.search(rf"({_DIAS}(?:,? dia \d{{1,2}})?|dia \d{{1,2}}|\d{{1,2}}/\d{{1,2}}|depois de amanha|amanha|hoje)", t)
        hora = re.search(rf"(\b(?:as|a) {_NUM}\b(?: e meia)?(?: da (?:manha|tarde|noite))?|meio[ -]dia)", t)
        sugerida = re.search(r"\b(?:ve|veja|pergunta|pergunte|pede|peca) (?:se |pro |pra |para |ao )?(?:o |a )?([a-z]+) "
                             r"(?:consegue|pode|leva)", t)
        resultado["itens"].append({"tipo": "saida", "descricao": lugares[m.group(1)],
                                   "quando_texto": quando.group(1) if quando else None,
                                   "hora_texto": hora.group(1) if hora else None,
                                   "precisa_acompanhante": True,
                                   "pessoa_sugerida": sugerida.group(1) if sugerida else None})

    # Remédio acabando
    m = re.search(r"remedio (?:de |da |do )?([a-z ]+?) (?:dela |dele )?(?:ta|esta) acabando|"
                  r"acabou o remedio (?:de |da |do )?([a-z]+)", t)
    if m:
        resultado["itens"].append({"tipo": "remedio_acabando", "descricao": "Remédio acabando",
                                   "remedio": (m.group(1) or m.group(2) or "").strip()})

    # Relato do cuidador
    m = re.search(r"tomou (?:o |os )?remedios? (?:do |da |das |dos )?(meio[ -]dia|manha|tarde|noite|\d{1,2}h)", t)
    if m:
        resultado["itens"].append({"tipo": "remedio_tomado", "descricao": "Tomou o remédio", "hora_texto": m.group(1)})
    acentos = {"almocou": "almoçou", "cabeca": "cabeça", "enjoo": "enjoo", "diarreia": "diarreia"}

    def com_acento(frase: str) -> str:
        return " ".join(acentos.get(p, p) for p in frase.split()).capitalize()

    for relato in re.findall(r"\b(almocou bem|almocou pouco|comeu bem|comeu pouco|jantou bem|dormiu bem|dormiu mal|tomou banho)\b", t):
        resultado["itens"].append({"tipo": "relato_rotina", "descricao": com_acento(relato)})
    for sintoma in re.findall(r"\b(tosse|febre|tontura|enjoo|diarreia|dor de cabeca)\b", t):
        resultado["itens"].append({"tipo": "sintoma", "descricao": com_acento(sintoma)})

    # Compra e estoque de remédio
    numeros = {"uma": "1", "um": "1", "duas": "2", "dois": "2", "tres": "3", "quatro": "4"}
    m = re.search(r"comprei (\d+|uma|um|duas|dois|tres|quatro)? ?caixas? (?:de |da |do )?([a-z]+)"
                  r"(?:[a-z ]*? (?:de|com) (\d+)(?: comprimidos| capsulas)?)?", t)
    if m:
        resultado["itens"].append({"tipo": "compra_remedio", "descricao": "Compra de remédio", "remedio": m.group(2),
                                   "caixas": numeros.get(m.group(1) or "1", m.group(1) or "1"),
                                   "unidades": m.group(3)})
    m = re.search(r"\btem (\d+) (?:comprimidos|capsulas)(?: (?:de |da |do )([a-z]+))?", t)
    nome_remedio = None
    if m:
        nome_remedio = m.group(2) if m.group(2) not in (None, "em", "aqui", "agora", "ainda") else None
        resultado["itens"].append({"tipo": "estoque_remedio", "descricao": "Contagem", "remedio": nome_remedio,
                                   "unidades": m.group(1)})
    m = re.search(r"\b(?:perdi|perdemos|perdeu|cairam|caiu|derrubei|derrubou|estragou|estragaram|joguei fora)"
                  r"(?: (?:uns|umas|os|as))? (\d+)(?: (comprimidos?|capsulas?|fraldas?))?(?: (?:de|da|do) ([a-z]+))?", t)
    if m:
        alvo = "fralda" if (m.group(2) or "").startswith("fralda") else (m.group(3) or nome_remedio)
        resultado["itens"].append({"tipo": "perda_estoque", "descricao": "Perda", "remedio": alvo,
                                   "unidades": m.group(1)})
    # Compra e contagem de fralda
    m = re.search(r"comprei (\d+|uma|um|duas|dois|tres|quatro)? ?pacotes? (?:de |da |do )?(fraldas?)"
                  r"(?:[a-z ]*? (?:de|com) (\d+)(?: fraldas| unidades)?)?", t)
    if m:
        resultado["itens"].append({"tipo": "compra_remedio", "descricao": "Compra de fralda", "remedio": "fralda",
                                   "caixas": numeros.get(m.group(1) or "1", m.group(1) or "1"),
                                   "unidades": m.group(3)})
    m = re.search(r"\btem (\d+) fraldas?", t)
    if m:
        resultado["itens"].append({"tipo": "estoque_remedio", "descricao": "Contagem de fraldas", "remedio": "fralda",
                                   "unidades": m.group(1)})
    m = re.search(r"\bdei (?:o |os )?remedios?(?: (?:da|das|do|dos) (\d{1,2}h|manha|meio[ -]dia|tarde|noite))?", t)
    if m:
        resultado["itens"].append({"tipo": "remedio_tomado", "descricao": "Deu o remédio", "hora_texto": m.group(1)})

    # Recusa (água, comida, remédio, banho)
    m = re.search(r"\bnao (?:quero|vou|quer|vai)(?: (?:tomar|beber|comer|fazer))? (?:a |o )?(agua|comer|comida|almocar|"
                  r"jantar|remedio|banho|alongamento|caminhada)\b", t)
    if m or re.fullmatch(r"nao quero\W*", t):
        resultado["itens"].append({"tipo": "recusa", "descricao": m.group(1) if m else "o que foi oferecido"})

    # Como prefere receber as mensagens (texto, áudio ou os dois)
    if re.search(r"(?:audio|voz) e (?:texto|escrito)|(?:texto|escrito) e (?:audio|voz)|os dois", t) and \
            re.search(r"mand|respond|fal|prefir", t):
        resultado["preferencia_contato"] = "texto_e_voz"
    elif re.search(r"(?:manda|mande|responde|responda|fala|fale|prefiro)(?: comigo| pra mim| para mim)? (?:por|em|no) "
                   r"(?:audio|voz)|prefiro (?:ouvir|audio)", t):
        resultado["preferencia_contato"] = "voz"
    elif re.search(r"(?:manda|mande|responde|responda|prefiro)(?: comigo| pra mim| para mim)? (?:por|em) "
                   r"(?:texto|mensagem escrita|escrito)|prefiro (?:ler|texto)", t):
        resultado["preferencia_contato"] = "texto"

    # Bem-estar e atividade
    humores = [("sozinha", r"sozinh[ao]|solitari[ao]"), ("triste", r"triste|desanimad[ao]|chateada"),
               ("com_medo", r"\bmedo\b"), ("com_dor", r"com dor|doendo"), ("cansada", r"cansad[ao]"),
               ("bem", r"\b(?:estou|to|tou|me sinto|dormi) bem\b|\b(?:ta|esta) tudo bem\b|\bbem,? obrigad")]
    for humor, padrao in humores:
        if re.search(padrao, t):
            resultado["itens"].append({"tipo": "bem_estar", "descricao": texto.strip()[:120], "humor": humor})
            break
    if re.search(r"\b(fiz|fizemos|terminei|terminou|fez) (?:o |a )?(alongamento|caminhada|exercicio|atividade)", t):
        resultado["itens"].append({"tipo": "atividade_feita", "descricao": "Fez a atividade do dia"})

    # Ficha de saúde (inclui a triagem de atividade física)
    saude: dict = {}
    if ficha_pendente or pista_ficha:
        saude = _ficha_simulada(t)
        if saude:
            resultado["itens"] = [i for i in resultado["itens"] if i["tipo"] != "bem_estar"]

    resultado["pediu_semana"] = bool(re.search(r"\b(?:como (?:vai ser|fica|esta)|planejamento|plano|agenda|resumo|visao)"
                                               r"(?: d[ae]| para| pra)? (?:a |esta |essa |nossa )?semana\b", t))
    resultado["pediu_emergencia"] = bool(re.search(r"emergencia|24 ?h\b|24 horas|pronto[ -]?socorro|\bupa\b|"
                                                   r"medicos? de plantao", t))
    resultado["pediu_plano_atividade"] = bool(re.search(r"plano de (?:exercicios?|atividade)|atividade fisica|"
                                                        r"exercicios? (?:para|pra) (?:ela|a mae)", t)) and not ficha_pendente
    resultado["pediu_farmacias"] = "farmacia" in t and bool(re.search(r"\b(procura|procure|acha|ache|onde)\b", t)) \
        and not any(p[1] == "oferta_farmacias" for p in pendencias)
    resultado["pediu_servicos_saude"] = bool(re.search(r"\b(ubs|posto de saude|hospital mais perto)\b", t))
    resultado["pediu_clima"] = bool(re.search(r"\b(calor|frio|previsao|temperatura)\b", t)) and "?" in texto
    resultado["pediu_resumo"] = "resumo" in t and not resultado["pediu_semana"]
    resultado["pediu_compras"] = bool(re.search(r"quando (?:temos|tem|precisa|preciso|vamos|devo|devemos) (?:que |de )?"
                                                r"comprar|quanto (?:tem|falta|sobra|resta)|como (?:esta|ta) o estoque|"
                                                r"quantos (?:comprimidos|remedios|fraldas) (?:tem|sobram|faltam|restam)", t))
    resultado["pediu_ficha_emergencia"] = bool(re.search(r"ficha (?:de emergencia|do samu|para o samu|medica)", t))
    if resultado["pediu_ficha_emergencia"] and not re.search(r"contato|hospital|pronto|upa|24 ?h", t):
        resultado["pediu_emergencia"] = False
    resultado["pediu_ficha"] = bool(re.search(r"(?:preencher|completar|continuar|atualizar|terminar|fazer|responder) "
                                              r"(?:a )?ficha(?! de emergencia| do samu)", t))
    m = re.search(r"numero (?:da casa )?(?:e |eh |dela e )?(\d{1,5}[a-z]?)\b", t)
    resultado["numero_casa"] = m.group(1) if m else None
    m = re.search(r"(?:atividade|exercicio|caminhada|alongamento)[a-z ]{0,25}?(?:para|pra|pras|as) "
                  r"(\d{1,2}(?:h\d{0,2}|:\d{2})?(?: horas)?)", t)
    resultado["horario_atividade"] = m.group(1) if m else None
    m = re.search(r"saudade d(?:[oa]s?|e) (?:meu |minha |meus |minhas )?([a-z]+)|(?:queria|quero|gostaria de) (?:falar|"
                  r"conversar) com (?:o |a |meu |minha )?([a-z]+)", t)
    resultado["quer_falar_com"] = (m.group(1) or m.group(2)) if m else None
    resultado["gostos"] = _gostos_simulados(texto, idoso)
    pediu_algo = any(v for k, v in resultado.items() if k.startswith("pediu_"))
    so_nao = len(palavras) <= 12 and bool(re.search(r"^(?:nao|nada|nenhum|nenhuma)\b|nao tem (?:mais )?nada|nada mais|"
                                                    r"mais nada|so isso|nenhum outro|nenhuma outra", t))
    if saude or (ficha_pendente and so_nao and not resultado["itens"] and not resultado["respostas_pendencias"]
                 and not pediu_algo):
        resultado["saude"] = saude          # resposta à ficha (mesmo que seja só "não tem mais nada")
    resultado["resumo"] = "mensagem processada pelo modo simulado"
    return resultado


_CONDICOES = [(r"pressao alta|hipertens", "pressão alta"), (r"diabet", "diabetes"), (r"artrose", "artrose"),
              (r"artrite", "artrite"), (r"osteoporose", "osteoporose"), (r"alzheimer", "Alzheimer"),
              (r"demencia", "demência"), (r"parkinson", "Parkinson"), (r"insuficiencia cardiaca", "insuficiência cardíaca"),
              (r"\bavc\b|derrame", "AVC"), (r"depressao", "depressão"), (r"colesterol alto", "colesterol alto"),
              (r"\basma\b", "asma"), (r"\bdpoc\b", "DPOC"), (r"catarata", "catarata"), (r"glaucoma", "glaucoma")]
_ACENTOS_ALERGIA = {"camarao": "camarão", "gluten": "glúten", "aas": "AAS", "acido": "ácido"}
_NUMEROS_FALADOS = {"uma": 1, "um": 1, "duas": 2, "dois": 2, "tres": 3, "quatro": 4, "cinco": 5, "meia": 0.5}


def _nega(t: str, padrao: str) -> bool:
    return bool(re.search(r"\b(?:nao|nem|sem)\b[^.,;]{0,25}?(?:" + padrao + ")", t))


def _minutos_fora(t: str):
    m = re.search(r"aguenta (?:umas? |uns |cerca de |no maximo |ate |mais ou menos |so )?(\d+(?:[.,]\d+)?|uma|um|duas|"
                  r"dois|tres|quatro|meia) ?(horas?|h\b|minutos?|min\b)( e meia)?", t)
    if not m:
        return None
    numero = m.group(1)
    valor = _NUMEROS_FALADOS.get(numero) or float(numero.replace(",", "."))
    minutos = valor * (60 if m.group(2).startswith("h") else 1)
    if m.group(3):
        minutos += 30
    return int(minutos)


def _ficha_simulada(t: str) -> dict:
    """O que o modo simulado entende de uma resposta à ficha de saúde (só as frases do roteiro e parecidas)."""
    saude: dict = {}
    if re.search(r"nao liberou|proibiu", t):
        saude["liberacao_atividade"] = "nao"
    elif re.search(r"\bliberou\b|liberad[ao]", t):
        saude["liberacao_atividade"] = "sim"
    elif re.search(r"nao sei|nunca perguntamos|nao falou nada", t):
        saude["liberacao_atividade"] = "nao_sei"
    if re.search(r"nao anda|cadeira de rodas|acamad", t):
        saude["mobilidade"] = "nao_anda"
    elif re.search(r"bengala|andador|com apoio|segurando", t) and not _nega(t, r"bengala|andador|apoio"):
        saude["mobilidade"] = "com_apoio"
    elif re.search(r"anda sozinha|anda sozinho|anda bem", t):
        saude["mobilidade"] = "sozinha"
    if re.search(r"nao caiu|nunca caiu|sem queda|nenhuma queda", t):
        saude["quedas_no_ano"] = False
    elif re.search(r"\bcaiu\b", t):
        saude["quedas_no_ano"] = True
    dor = re.search(r"dor (?:no|na|nos|nas) ([a-z]+)", t)
    if dor:
        saude["dores"] = f"dor {dor.group(0)[4:]}"
    condicoes = [nome for padrao, nome in _CONDICOES if re.search(padrao, t) and not _nega(t, padrao)]
    if condicoes:
        saude["condicoes"] = condicoes
    alergias = []
    for trecho in re.findall(r"alergi(?:c[ao]s?|a) (?:a |ao |aos |as |de )?([a-z]+(?:(?:, | e )(?:a |ao |aos |as )?[a-z]+)*)", t):
        for a in re.split(r", | e ", trecho):
            a = re.sub(r"^(?:a|ao|aos|as) ", "", a).strip()
            if a and a not in ("remedio", "remedios", "comida", "nada", "nenhum", "nenhuma", "outra", "outro", "nao",
                               "usa", "tem") and a not in alergias:
                alergias.append(a)
    if alergias:
        saude["alergias"] = [_ACENTOS_ALERGIA.get(a, a) for a in alergias]
    deficiencias = []
    if re.search(r"ouve (?:um pouco |muito )?mal|ouve pouco|nao ouve bem|escuta (?:um pouco |muito )?mal|surd[ao]|"
                 r"perda auditiva", t):
        deficiencias.append("ouve pouco")
    if re.search(r"enxerga (?:um pouco |muito )?mal|enxerga pouco|nao enxerga bem|vista fraca|visao fraca", t):
        deficiencias.append("enxerga pouco")
    if re.search(r"esquece|esquecid[ao]|memoria (?:fraca|ruim)|confus[ao]", t):
        deficiencias.append("esquece as coisas")
    if deficiencias:
        saude["deficiencias"] = deficiencias
    aparelhos = [nome for padrao, nome in ((r"\boculos\b", "óculos"), (r"aparelho (?:auditivo|de surdez|no ouvido)",
                                            "aparelho auditivo"), (r"dentadura|protese dentaria", "dentadura"),
                                           (r"bengala", "bengala"), (r"andador", "andador"),
                                           (r"cadeira de rodas", "cadeira de rodas"))
                 if re.search(padrao, t) and not _nega(t, padrao)]
    if aparelhos:
        saude["aparelhos"] = aparelhos
    minutos = _minutos_fora(t)
    if minutos:
        saude["tempo_fora_max_min"] = minutos
    if re.search(r"nao usa fralda|sem fralda", t):
        saude["usa_fralda"] = False
    elif re.search(r"usa fralda|fralda (?:a|de|durante a) noite|fralda (?:de|durante o) dia", t):
        saude["usa_fralda"] = True
        if re.search(r"(?:a|de|durante a) noite|para dormir|pra dormir", t):
            saude["fralda_periodo"] = "noite"
        elif re.search(r"(?:o dia|o tempo) (?:todo|inteiro)|sempre", t):
            saude["fralda_periodo"] = "sempre"
        elif re.search(r"de dia|durante o dia", t):
            saude["fralda_periodo"] = "dia"
    if re.search(r"engole bem|(?:nao tem|sem) dificuldade (?:para|pra|de) engolir|nao engasga", t):
        saude["dificuldade_engolir"] = False
    elif re.search(r"dificuldade (?:para|pra|de) engolir|engasga", t):
        saude["dificuldade_engolir"] = True
    comida = [nome for padrao, nome in ((r"come de tudo", "come de tudo"), (r"pouco sal|sem sal|menos sal", "pouco sal"),
                                        (r"pouco acucar|sem acucar|menos acucar", "pouco açúcar"),
                                        (r"pastosa|papinha|amassad", "comida pastosa"), (r"sem lactose", "sem lactose"))
              if re.search(padrao, t)]
    if comida:
        saude["alimentacao"] = comida
    return saude


class ClienteVitrine(ClienteIA):
    """A IA da demonstração online: usa a IA de verdade até um limite de chamadas por dia e, depois disso
    (ou se a IA recusar por limite, chave ou instabilidade), segue no modo simulado. Ninguém vê erro, e a
    conta do Gemini nunca passa do que foi combinado."""

    def __init__(self, real: ClienteIA, limite_dia: int, hoje=None):
        self.real = real
        self.simulado = ClienteSimulado()
        self.limite_dia = max(0, limite_dia)
        self._hoje = hoje or (lambda: datetime.now(ZoneInfo("America/Sao_Paulo")).date())
        self._dia = None
        self.usadas = 0
        self.esgotada = False
        self._trava = threading.Lock()

    @property
    def nome(self) -> str:
        return self.real.nome

    @property
    def modelo(self) -> str:
        return self.real.modelo

    @property
    def simulado_agora(self) -> bool:
        with self._trava:
            self._virar_o_dia()
            return self.esgotada or self.usadas >= self.limite_dia

    @property
    def descricao(self) -> str:
        if self.simulado_agora:
            return "modo simulado (limite de IA de hoje atingido na demonstração)"
        return f"{self.real.descricao}, {self.usadas} de {self.limite_dia} chamadas hoje"

    def _virar_o_dia(self) -> None:
        hoje = self._hoje()
        if hoje != self._dia:
            self._dia, self.usadas, self.esgotada = hoje, 0, False

    def _chamar(self, metodo: str, *args):
        with self._trava:
            self._virar_o_dia()
            usar_real = not self.esgotada and self.usadas < self.limite_dia
            if usar_real:
                self.usadas += 1
        if usar_real:
            try:
                return getattr(self.real, metodo)(*args)
            except ErroIA as erro:
                texto = str(erro)
                if "limite de uso" in texto or "chave da API foi recusada" in texto:
                    with self._trava:
                        self.esgotada = True       # o resto do dia, só modo simulado
                logging.getLogger("laco").warning("Vitrine: IA de verdade falhou (%s); usando o modo simulado.",
                                                  texto[:120])
        return getattr(self.simulado, metodo)(*args)

    def gerar_json(self, sistema: str, usuario: str) -> str:
        return self._chamar("gerar_json", sistema, usuario)

    def gerar_texto(self, sistema: str, usuario: str) -> str:
        return self._chamar("gerar_texto", sistema, usuario)

    def gerar_conversa(self, sistema: str, usuario: str) -> str:
        return self._chamar("gerar_conversa", sistema, usuario)

    def transcrever(self, audio: bytes, mime: str) -> str:
        return self._chamar("transcrever", audio, mime)


def criar_cliente(config: Config) -> ClienteIA:
    """Escolhe a IA a partir do .env. Sem chave, cai no modo simulado (e a tela avisa)."""
    cliente: ClienteIA = ClienteSimulado()
    if config.ia == "openai" and config.openai_chave:
        cliente = ClienteOpenAI(config.openai_chave, config.openai_modelo, config.openai_modelo_transcricao)
    elif config.ia == "gemini" and config.gemini_chave:
        cliente = ClienteGemini(config.gemini_chave, config.gemini_modelo, modelo_conversa=config.gemini_modelo_conversa,
                                pensamento=config.gemini_pensamento)
    if config.vitrine and not isinstance(cliente, ClienteSimulado):
        return ClienteVitrine(cliente, config.limite_ia_dia)
    return cliente
