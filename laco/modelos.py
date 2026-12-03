"""Os "formulários" do Laço: como cada informação é guardada.

Usamos o pydantic, que confere os tipos sozinho. Se a IA devolver algo fora
do formato, o pydantic acusa o erro e o Python decide o que fazer.
"""
from __future__ import annotations

import math

import re
from datetime import date, datetime, time, timedelta
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

from .config import FUSO
from .texto import normalizar

TZ = ZoneInfo(FUSO)

# ---------------------------------------------------------------------------
# Cadastro da família (vem de dados/familia_exemplo.json)
# ---------------------------------------------------------------------------

Papel = Literal["responsavel", "idoso", "cuidador", "rede"]


class Disponibilidade(BaseModel):
    # 0 = segunda ... 6 = domingo. Dias em que a pessoa está livre o dia todo.
    dias_livres: list[int] = Field(default_factory=list)
    # Nos outros dias, a partir de que horas fica livre (ex.: "18:00")
    livre_a_partir_de: Optional[str] = None
    # Dias em que trabalha no Laço (usado para a cuidadora) e o horário (ex.: "08:00-17:00")
    dias_de_trabalho: list[int] = Field(default_factory=list)
    horario_de_trabalho: Optional[str] = None


class Pessoa(BaseModel):
    id: str
    nome: str
    papel: Papel
    artigo: str = ""          # "a" ou "o", só para o texto ficar natural ("a Ana", "o Júlio")
    parentesco: str = ""
    whatsapp: str = ""        # opcional: número com DDI e DDD, só dígitos (ex.: 5511999990000)
    disponibilidade: Disponibilidade = Field(default_factory=Disponibilidade)
    # Como prefere receber as mensagens do Laço: texto, voz (áudio) ou os dois. Dá para mudar na conversa.
    contato: Literal["texto", "voz", "texto_e_voz"] = "texto"
    # Memória: do que a pessoa gosta (contado por ela ou pela família), para puxar conversa e conhecer melhor
    gostos: list[str] = Field(default_factory=list)

    @property
    def com_artigo(self) -> str:
        return f"{self.artigo} {self.nome}".strip()


class Remedio(BaseModel):
    nome: str                 # como está na receita (ex.: "Losartana")
    para_que: str             # como a família chama (ex.: "pressão")
    como_tomar: str           # como está na receita (ex.: "1 comprimido")
    horarios: list[str]       # ["08:00"]
    # Estoque (opcional): quantos comprimidos vêm na caixa e quantos há em casa agora.
    # O Python desconta a cada dose e avisa antes de acabar.
    unidades_por_caixa: Optional[int] = None
    estoque: Optional[float] = None
    estoque_atualizado_em: Optional[datetime] = None

    @property
    def rotulo(self) -> str:
        return f"{self.nome} ({self.para_que})" if self.para_que else self.nome

    @property
    def unidade(self) -> Optional[str]:
        """'comprimido' ou 'cápsula'. Gotas e xarope não entram na conta de estoque."""
        t = normalizar(self.como_tomar)
        if "capsula" in t:
            return "cápsula"
        if "comprimido" in t or "drágea" in t or "dragea" in t:
            return "comprimido"
        return None

    @property
    def unidades_por_dose(self) -> Optional[float]:
        """Quantos comprimidos por dose, lido do texto da receita ("1 comprimido", "meio comprimido")."""
        if self.unidade is None:
            return None
        t = normalizar(self.como_tomar)
        if t.startswith(("meio", "1/2")):
            return 0.5
        m = re.search(r"(\d+(?:[.,]\d+)?)", t)
        if m:
            return float(m.group(1).replace(",", "."))
        palavras = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3}
        for palavra, valor in palavras.items():
            if t.startswith(palavra + " "):
                return float(valor)
        return 1.0


# As perguntas da ficha de saúde (uma por vez, numa conversa). O texto de cada uma fica em laco/ficha.py.
IDS_FICHA = ("diagnosticos", "alergias", "sentidos", "liberacao", "mobilidade", "quedas", "dores", "tempo_fora",
             "fralda", "engolir", "comida")
BLOCOS_FICHA = {1: ("diagnosticos", "alergias", "sentidos"),
                2: ("liberacao", "mobilidade", "quedas", "dores", "tempo_fora"),
                3: ("fralda", "engolir", "comida")}


class PerfilSaude(BaseModel):
    """O que a família contou sobre a saúde da pessoa idosa (sem diagnóstico do Laço)."""
    idade: Optional[int] = None
    condicoes: list[str] = Field(default_factory=list)        # como a família falou: "pressão alta", "diabetes"
    alergias: list[str] = Field(default_factory=list)
    # Triagem para o plano de atividade física
    liberacao_atividade: Optional[Literal["sim", "nao", "nao_sei"]] = None   # o médico liberou?
    mobilidade: Optional[Literal["sozinha", "com_apoio", "nao_anda"]] = None
    quedas_no_ano: Optional[bool] = None
    dores: Optional[str] = None
    # Ficha completa: o que os médicos já diagnosticaram e as necessidades do dia a dia (o Laço não diagnostica)
    deficiencias: list[str] = Field(default_factory=list)     # como a família falou: "ouve pouco", "esquece as coisas"
    aparelhos: list[str] = Field(default_factory=list)        # óculos, aparelho auditivo, bengala, andador, dentadura
    usa_fralda: Optional[bool] = None
    fralda_periodo: Optional[Literal["dia", "noite", "sempre"]] = None
    dificuldade_engolir: Optional[bool] = None
    alimentacao: list[str] = Field(default_factory=list)      # orientações: "pouco sal", "pouco açúcar", "comida pastosa"
    tempo_fora_max_min: Optional[int] = None                  # quanto tempo aguenta fora de casa sem cansar demais
    perguntas_respondidas: list[str] = Field(default_factory=list)   # perguntas da ficha já respondidas (ids)
    observacoes: list[str] = Field(default_factory=list)       # respostas que não couberam num campo (sem perder nada)

    @property
    def triagem_completa(self) -> bool:
        return None not in (self.liberacao_atividade, self.mobilidade, self.quedas_no_ano)

    @property
    def ficha_completa(self) -> bool:
        return set(IDS_FICHA) <= set(self.perguntas_respondidas)

    @property
    def blocos_respondidos(self) -> list[int]:
        """As 3 partes da ficha (saúde, movimento, dia a dia) que já estão completas."""
        feitas = set(self.perguntas_respondidas)
        return [n for n, ids in BLOCOS_FICHA.items() if set(ids) <= feitas]


class Suprimento(BaseModel):
    """Item de uso diário que não é remédio (ex.: fralda). A conta é pelo uso médio por dia."""
    nome: str                       # "Fralda geriátrica G"
    unidade: str = "unidade"        # "fralda"
    por_pacote: Optional[int] = None
    uso_por_dia: float
    estoque: Optional[float] = None          # quantos havia em casa em "contado_em"
    contado_em: Optional[datetime] = None

    def estimado(self, agora: datetime) -> Optional[float]:
        """Quantos sobram agora, descontando o uso médio desde a última contagem ou compra."""
        if self.estoque is None:
            return None
        if self.contado_em is None:
            return self.estoque
        dias = max(0.0, (agora - self.contado_em).total_seconds() / 86400)
        return max(0.0, self.estoque - self.uso_por_dia * dias)


class Familia(BaseModel):
    nome_laco: str
    idoso_id: str
    cep: str
    numero: Optional[str] = None          # número da casa (o CEP só traz a rua): essencial para o SAMU
    complemento: Optional[str] = None     # apto, bloco, casa 2...
    referencia: Optional[str] = None      # ponto de referência para a ambulância achar a casa
    pessoas: list[Pessoa]
    remedios: list[Remedio] = Field(default_factory=list)
    suprimentos: list[Suprimento] = Field(default_factory=list)
    saude: PerfilSaude = Field(default_factory=PerfilSaude)
    # Quantas tarefas cada um já fez no mês (para a divisão ficar justa)
    placar_inicial: dict[str, int] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# O que a IA devolve (o Organizador pede este formato)
# ---------------------------------------------------------------------------

TIPOS_ITEM = (
    "consulta", "exame", "saida", "remedio_acabando", "remedio_tomado", "remedio_nao_tomado",
    "compra_remedio", "estoque_remedio", "perda_estoque", "tarefa", "compra", "sintoma", "relato_rotina",
    "bem_estar", "recusa", "atividade_feita", "duvida_medica", "outro",
)
TipoItem = Literal[
    "consulta", "exame", "saida", "remedio_acabando", "remedio_tomado", "remedio_nao_tomado",
    "compra_remedio", "estoque_remedio", "perda_estoque", "tarefa", "compra", "sintoma", "relato_rotina",
    "bem_estar", "recusa", "atividade_feita", "duvida_medica", "outro",
]
HUMORES = ("bem", "cansada", "triste", "sozinha", "com_dor", "com_medo", "outro")
TIPOS_SAIDA = ("consulta", "exame", "saida")      # compromissos fora de casa: o Laço planeja a saída
INICIOS_SAIDA = ("ida", "visita", "missa", "culto", "passeio", "almoco", "festa", "aniversario", "reuniao", "saida",
                 "aula", "encontro", "volta")

# Nomes parecidos que a IA às vezes usa, e o tipo certo para cada um
SINONIMOS_TIPO = {
    "consulta_medica": "consulta", "medico": "consulta", "retorno": "consulta",
    "exames": "exame", "remedio": "remedio_acabando", "medicamento_acabando": "remedio_acabando",
    "falta_remedio": "remedio_acabando", "remedio_acabou": "remedio_acabando",
    "medicamento_tomado": "remedio_tomado", "tomou_remedio": "remedio_tomado",
    "nao_tomou_remedio": "remedio_nao_tomado", "pendencia": "tarefa", "afazer": "tarefa",
    "compras": "compra", "sintomas": "sintoma", "relato": "relato_rotina", "rotina": "relato_rotina",
    "duvida": "duvida_medica", "pergunta_medica": "duvida_medica",
    "comprou_remedio": "compra_remedio", "compra_de_remedio": "compra_remedio", "remedio_comprado": "compra_remedio",
    "contagem_remedio": "estoque_remedio", "estoque": "estoque_remedio", "humor": "bem_estar",
    "sentimento": "bem_estar", "como_esta": "bem_estar", "exercicio": "atividade_feita",
    "atividade": "atividade_feita", "atividade_fisica": "atividade_feita",
    "passeio": "saida", "compromisso": "saida", "visita": "saida", "saida_idoso": "saida",
    "perda": "perda_estoque", "perda_remedio": "perda_estoque", "ajuste_estoque": "perda_estoque",
    "remedio_perdido": "perda_estoque", "recusou": "recusa", "nao_quer": "recusa", "recusa_agua": "recusa",
}


MAX_CAIXAS = 60          # caixas ou pacotes numa compra
MAX_UNIDADES = 3000     # comprimidos, fraldas ou gotas contados de uma vez


class ItemExtraido(BaseModel):
    tipo: TipoItem = "outro"
    descricao: str = ""
    quando_texto: Optional[str] = None   # como a pessoa falou ("quinta, dia 26")
    data_iso: Optional[str] = None       # palpite da IA (AAAA-MM-DD); o Python confere
    hora_texto: Optional[str] = None     # como a pessoa falou ("às duas da tarde")
    hora: Optional[str] = None           # palpite da IA (HH:MM); o Python confere
    local: Optional[str] = None
    levar: list[str] = Field(default_factory=list)
    remedio: Optional[str] = None
    precisa_acompanhante: bool = False
    pessoa_sugerida: Optional[str] = None
    quem_nao_pode: list[str] = Field(default_factory=list)
    quem_vai_fazer: Optional[str] = None
    caixas: Optional[float] = None        # compra_remedio: quantas caixas
    unidades: Optional[float] = None      # compra_remedio: comprimidos por caixa; estoque_remedio: quantos tem;
                                          # perda_estoque: quantos perdeu
    humor: Optional[str] = None           # bem_estar: bem, cansada, triste, sozinha, com_dor, com_medo, outro

    @field_validator("caixas", "unidades", mode="before")
    @classmethod
    def _numero(cls, valor, info):
        """Número que a IA leu. Se vier impossível (negativo, absurdo, "infinito"), vira "não sei" e o Python
        pergunta, em vez de anotar "-3 caixas" ou "1 bilhão de comprimidos" (achado na verificação de 30/11/2026)."""
        if valor in (None, "") or isinstance(valor, bool):
            return None
        try:
            numero = float(str(valor).replace(",", "."))
        except ValueError:
            return None
        maximo = MAX_CAIXAS if info.field_name == "caixas" else MAX_UNIDADES
        minimo_exclusivo = info.field_name == "caixas"          # 0 caixas compradas não existe; 0 em casa, sim
        if not math.isfinite(numero) or numero < 0 or (minimo_exclusivo and numero == 0) or numero > maximo:
            return None
        return numero

    @field_validator("humor", mode="before")
    @classmethod
    def _humor(cls, valor):
        if valor in (None, ""):
            return None
        texto = normalizar(str(valor)).replace(" ", "_")
        return texto if texto in HUMORES else "outro"

    @field_validator("tipo", mode="before")
    @classmethod
    def _tipo_conhecido(cls, valor):
        """Se a IA inventar um tipo, o Python troca pelo mais parecido (ou 'outro')."""
        texto = normalizar(str(valor or "")).replace(" ", "_").replace("-", "_")
        if texto in TIPOS_ITEM:
            return texto
        return SINONIMOS_TIPO.get(texto, "outro")

    @field_validator("levar", "quem_nao_pode", mode="before")
    @classmethod
    def _lista(cls, valor):
        if valor is None:
            return []
        if isinstance(valor, str):
            return [valor] if valor.strip() else []
        return valor

    @field_validator("descricao", mode="before")
    @classmethod
    def _descricao(cls, valor):
        return "" if valor is None else str(valor)


class RespostaPendencia(BaseModel):
    pendencia_id: str
    aceitou: Optional[bool] = None   # para perguntas de sim ou não (null = talvez / ainda não sabe)
    valor: Optional[str] = None      # para perguntas de informação (ex.: o local)
    ressalva: Optional[str] = None   # o "porém" da resposta ("sim, mas só chego às 14h30")

    @field_validator("aceitou", mode="before")
    @classmethod
    def _aceitou(cls, valor):
        if valor in (None, "", "null", "talvez"):
            return None
        if isinstance(valor, bool):
            return valor
        t = normalizar(str(valor))
        return True if t in ("true", "sim", "1") else False if t in ("false", "nao", "0") else None


class InfoSaude(BaseModel):
    """Respostas da ficha de saúde (inclui a triagem de atividade física), se a mensagem trouxer."""
    liberacao_atividade: Optional[str] = None   # "sim", "nao", "nao_sei"
    mobilidade: Optional[str] = None            # "sozinha", "com_apoio", "nao_anda"
    quedas_no_ano: Optional[bool] = None
    dores: Optional[str] = None
    condicoes: list[str] = Field(default_factory=list)
    alergias: list[str] = Field(default_factory=list)
    deficiencias: list[str] = Field(default_factory=list)
    aparelhos: list[str] = Field(default_factory=list)
    usa_fralda: Optional[bool] = None
    fralda_periodo: Optional[str] = None        # "dia", "noite" ou "sempre"
    dificuldade_engolir: Optional[bool] = None
    alimentacao: list[str] = Field(default_factory=list)
    tempo_fora_max_min: Optional[int] = None

    @field_validator("fralda_periodo", mode="before")
    @classmethod
    def _periodo(cls, valor):
        t = normalizar(str(valor or ""))
        if not t or t == "null":
            return None
        if "noite" in t or "dormir" in t:
            return "noite"
        if "sempre" in t or "todo" in t or "o dia inteiro" in t:
            return "sempre"
        return "dia" if "dia" in t else None

    @field_validator("usa_fralda", "dificuldade_engolir", "quedas_no_ano", mode="before")
    @classmethod
    def _sim_nao(cls, valor):
        if valor in (None, "", "null"):
            return None
        if isinstance(valor, bool):
            return valor
        t = normalizar(str(valor))
        if t in ("true", "sim", "s", "yes", "1"):
            return True
        if t in ("false", "nao", "n", "no", "0"):
            return False
        return None

    @field_validator("tempo_fora_max_min", mode="before")
    @classmethod
    def _minutos(cls, valor):
        if valor in (None, "", "null"):
            return None
        try:
            return int(float(str(valor).replace(",", ".")))
        except ValueError:
            return None

    @field_validator("liberacao_atividade", mode="before")
    @classmethod
    def _liberacao(cls, valor):
        t = normalizar(str(valor or "")).replace(" ", "_")
        if not t or t == "null":
            return None
        if t in ("sim", "liberou", "liberado", "liberada", "true"):
            return "sim"
        if t in ("nao", "nao_liberou", "false", "proibiu"):
            return "nao"
        return "nao_sei"

    @field_validator("mobilidade", mode="before")
    @classmethod
    def _mobilidade(cls, valor):
        t = normalizar(str(valor or ""))
        if not t or t == "null":
            return None
        if any(p in t for p in ("nao anda", "cadeira de rodas", "acamad", "nao_anda")):
            return "nao_anda"
        if any(p in t for p in ("apoio", "bengala", "andador", "com_apoio", "ajuda")):
            return "com_apoio"
        return "sozinha"

    @field_validator("condicoes", "alergias", "deficiencias", "aparelhos", "alimentacao", mode="before")
    @classmethod
    def _lista(cls, valor):
        if valor is None:
            return []
        return [valor] if isinstance(valor, str) else valor


class ExtracaoIA(BaseModel):
    resumo: str = ""
    itens: list[ItemExtraido] = Field(default_factory=list)
    respostas_pendencias: list[RespostaPendencia] = Field(default_factory=list)
    saude: Optional[InfoSaude] = None
    pediu_farmacias: bool = False
    pediu_servicos_saude: bool = False
    pediu_emergencia: bool = False
    pediu_plano_atividade: bool = False
    pediu_semana: bool = False
    pediu_clima: bool = False
    pediu_resumo: bool = False
    pediu_compras: bool = False             # "quando temos que comprar remédio?"
    pediu_ficha_emergencia: bool = False    # "me manda a ficha para o SAMU"
    pediu_ficha: bool = False               # "quero preencher (ou atualizar) a ficha de saúde"
    preferencia_contato: Optional[str] = None   # "texto", "voz" ou "texto_e_voz", se a pessoa pediu
    numero_casa: Optional[str] = None       # número da casa, se a pessoa disse
    horario_atividade: Optional[str] = None  # novo horário da atividade física ("16h"), se a pessoa pediu
    quer_falar_com: Optional[str] = None     # saudade ou vontade de falar com alguém ("meu neto", "a Ana")
    gostos: list[str] = Field(default_factory=list)   # do que a pessoa idosa gosta ("dançar bolero", "novela")

    @field_validator("preferencia_contato", mode="before")
    @classmethod
    def _contato(cls, valor):
        t = normalizar(str(valor or "")).replace(" ", "_")
        if not t or t == "null":
            return None
        if "texto" in t and ("voz" in t or "audio" in t) or t in ("os_dois", "ambos"):
            return "texto_e_voz"
        if "voz" in t or "audio" in t:
            return "voz"
        return "texto" if "texto" in t or "escrit" in t else None

    @field_validator("itens", "respostas_pendencias", "gostos", mode="before")
    @classmethod
    def _sem_nulos(cls, valor):
        return [] if valor is None else valor


# ---------------------------------------------------------------------------
# O que o Laço guarda (o "plano" e a conversa)
# ---------------------------------------------------------------------------


class Item(BaseModel):
    id: str
    tipo: str
    descricao: str
    data: Optional[date] = None
    hora: Optional[time] = None
    local: Optional[str] = None
    levar: list[str] = Field(default_factory=list)
    remedio: Optional[str] = None
    acompanhante: Optional[str] = None     # id de quem leva / faz
    status: Literal["a_confirmar", "confirmado", "concluido", "cancelado"] = "a_confirmar"
    lat: Optional[float] = None          # coordenadas do local (achadas pelo Python, para planejar a saída)
    lon: Optional[float] = None
    geo_local: Optional[str] = None      # o texto do local que já foi procurado no mapa (para não repetir)
    criado_por: str
    criado_em: datetime
    duvidas: list[str] = Field(default_factory=list)   # dúvidas para levar à consulta
    observacoes: list[str] = Field(default_factory=list)   # recados ("Júlio: só consigo chegar às 14h30")

    @property
    def rotulo(self) -> str:
        """'consulta com cardiologista', 'exame de sangue', 'comprar fraldas'."""
        desc = (self.descricao or "").strip()
        d = normalizar(desc)
        minuscula = desc[:1].lower() + desc[1:]
        if self.tipo == "consulta":
            if d in ("", "consulta", "consulta medica"):
                return "consulta"
            return minuscula if d.startswith("consulta") else f"consulta com {minuscula}"
        if self.tipo == "exame":
            return minuscula if d.startswith("exame") else f"exame de {minuscula}"
        if self.tipo == "saida":
            if not d:
                return "saída"
            return minuscula if d.startswith(INICIOS_SAIDA) else f"saída: {minuscula}"
        return minuscula or "tarefa"

    @property
    def artigo(self) -> str:
        """'o' para exame, 'a' para consulta e tarefa: "a consulta", "o exame"."""
        return "o" if self.tipo == "exame" else "a"

    @property
    def precisa_de(self) -> list[str]:
        """Campos que ainda faltam para uma consulta ou exame ficar completo."""
        if self.tipo not in TIPOS_SAIDA:
            return []
        faltando = []
        if self.data is None:
            faltando.append("data")
        if self.hora is None:
            faltando.append("hora")
        if not self.local and self.tipo != "saida":      # numa saída comum ("ida ao banco"), o lugar já é o nome
            faltando.append("local")
        return faltando


TipoPendencia = Literal[
    "campo", "oferta_farmacias", "oferta_convite", "convite", "oferta_anotar", "confirmar_remedio",
    "conferir_remedio", "triagem_atividade", "caixa_remedio", "ficha_saude", "qual_remedio", "oferta_ligacao",
    "horario_atividade", "atividade_hoje",
]


class Pendencia(BaseModel):
    """Uma pergunta que o Laço fez e que ainda espera resposta."""
    id: str
    tipo: TipoPendencia
    para: str                       # quem precisa responder
    pergunta: str
    item_id: Optional[str] = None
    campo: Optional[str] = None     # "data", "hora" ou "local"
    dados: dict = Field(default_factory=dict)
    criada_em: datetime

class Mensagem(BaseModel):
    id: str
    de: str                         # "laco" ou o id da pessoa
    para: str                       # id da pessoa ou "laco"
    texto: str
    quando: datetime
    tipo: Literal["normal", "urgencia", "aviso", "lembrete", "resumo", "conversa"] = "normal"
    audio: bool = False
    bastidores: list[str] = Field(default_factory=list)
    grupo: Optional[str] = None     # as bolhas de uma mesma resposta têm o mesmo grupo
    voz: bool = False               # a pessoa prefere ouvir: a tela (ou o WhatsApp) entrega em áudio
    fala: Optional[str] = None      # o texto adaptado para ser falado (sem emojis, "8h" vira "8 horas")


class RegistroDiario(BaseModel):
    quando: datetime
    por: str
    tipo: Literal["remedio_tomado", "remedio_nao_tomado", "remedio_disse", "relato", "sintoma", "alerta",
                  "bem_estar", "atividade", "compra", "perda", "recusa"]
    texto: str
    remedio: Optional[str] = None
    horario: Optional[str] = None   # horário do remédio, "08:00"


class Local(BaseModel):
    nome: str
    categoria: str                  # "Farmácia", "UBS", "Hospital", "UPA", "Pronto-socorro", "Clínica"
    distancia_m: int
    endereco: Optional[str] = None
    lat: float
    lon: float
    telefone: Optional[str] = None
    horario: Optional[str] = None   # horário de funcionamento, como veio da fonte
    periodos: Optional[list[list[int]]] = None   # o mesmo horário em minutos da semana (laco/horarios.py)
    horario_consultado: bool = False  # já tentamos saber o horário (para não buscar de novo à toa)
    osm_id: Optional[str] = None      # ex.: "W1396042831" (para perguntar o horário ao OpenStreetMap)
    aberto_24h: Optional[bool] = None
    nota: Optional[float] = None    # só o Google Maps tem nota
    avaliacoes: Optional[int] = None
    fonte: str = "OpenStreetMap"
    link: Optional[str] = None
    especialidades: list[str] = Field(default_factory=list)   # ex.: ["cardiologia"]

    @property
    def bem_avaliado(self) -> bool:
        return self.nota is not None and self.nota >= 4.0 and (self.avaliacoes or 0) >= 20


class DiaClima(BaseModel):
    data: date
    temp_max: Optional[float] = None
    temp_min: Optional[float] = None
    sensacao_max: Optional[float] = None
    sensacao_min: Optional[float] = None
    uv_max: Optional[float] = None           # índice UV máximo do dia (Open-Meteo)
    alertas: list[str] = Field(default_factory=list)


class Feriado(BaseModel):
    """Feriado nacional (BrasilAPI; sem internet, o Python calcula os nacionais)."""
    data: date
    nome: str
    facultativo: bool = False     # Carnaval e Corpus Christi: ponto facultativo, não feriado nacional


class QualidadeAr(BaseModel):
    """Qualidade do ar agora, perto da casa (Open-Meteo Air Quality, índice americano de 0 a 500)."""
    indice: int
    quando: datetime


class AssuntoEmEspera(BaseModel):
    """Um aviso sem hora certa esperando a pessoa ficar livre (um assunto de cada vez)."""
    pessoa: str
    assunto: str                 # "compras", "ficha", "carinho"
    rotulo: str                  # "Lembrete de compra (Losartana)"
    desde: datetime
    motivo: str = ""


class Dose(BaseModel):
    """Uma dose do dia (ex.: os remédios das 8h de hoje) e o caminho até ser confirmada."""
    id: str
    data: date
    horario: str                                  # "08:00"
    remedios: list[str]                           # nomes, como no cadastro
    status: Literal["agendada", "lembrada", "idosa_disse", "confirmada", "nao_tomou", "sem_confirmacao"] = "agendada"
    lembrada_em: Optional[datetime] = None
    cobrancas: int = 0                            # quantas cobranças de 30 em 30 minutos já saíram
    idosa_disse_em: Optional[datetime] = None
    confirmada_em: Optional[datetime] = None
    confirmado_por: list[str] = Field(default_factory=list)
    estoque_descontado: bool = False
    estimada: bool = False                        # descontada do estoque sem confirmação (na dúvida, conta)


class Compra(BaseModel):
    quando: datetime
    remedio: str
    caixas: float
    unidades_por_caixa: int
    por: str


class DiaAtividade(BaseModel):
    dia_semana: int                               # 0 = segunda
    atividades: list[str]                         # ids de laco/atividade.py
    horario: str = "09:00"


class PlanoAtividade(BaseModel):
    criado_em: datetime
    nivel: Literal["leve", "completo"]
    dias: list[DiaAtividade]
    cuidados: list[str] = Field(default_factory=list)


class EmergenciaAberta(BaseModel):
    """Uma emergência fica aberta (fixada no topo das conversas) até alguém da rede dizer que foi resolvida."""
    desde: datetime
    por: str                                 # quem relatou (id da pessoa)
    motivo: str                              # "dor no peito", "emergência acionada pelo botão"
    ultimo_aviso: datetime
    avisos: int = 0


class LeituraSinal(BaseModel):
    """Uma medição mandada pelo relógio (ou outro aparelho certificado). O Laço guarda, mostra e avisa a família
    quando sai dos limites; nunca interpreta nem diagnostica."""
    quando: datetime
    tipo: Literal["fc", "spo2"]        # batimentos por minuto; oxigenação do sangue (%)
    valor: float
    em_repouso: bool = True


class LimitesSinais(BaseModel):
    """Quando avisar a família. Os padrões são gerais e conservadores; o médico da pessoa idosa pode definir outros
    (a família anota na ficha, e definido_por passa a ser "médico")."""
    fc_min: int = 40
    fc_max: int = 120          # em repouso
    spo2_min: int = 90
    definido_por: Literal["padrão", "médico"] = "padrão"


class Relogio(BaseModel):
    """O relógio da pessoa idosa: o que se sabe do aparelho (para avisar bateria fraca ou relógio fora do pulso)."""
    nome: str = "relógio"
    ultimo_contato: Optional[datetime] = None
    bateria: Optional[int] = None      # %
    no_pulso: Optional[bool] = None


class QuedaPendente(BaseModel):
    """O relógio percebeu uma possível queda: o Laço pergunta à pessoa idosa e espera a resposta até o prazo.
    Sem resposta, avisa a família como emergência. A localização só fica guardada enquanto a queda está aberta."""
    desde: datetime
    prazo: datetime
    lat: Optional[float] = None
    lon: Optional[float] = None


class Estado(BaseModel):
    """Tudo o que o Laço sabe agora. É salvo em dados/estado_demo.json."""
    familia: Familia
    itens: list[Item] = Field(default_factory=list)
    pendencias: list[Pendencia] = Field(default_factory=list)
    mensagens: list[Mensagem] = Field(default_factory=list)
    diario: list[RegistroDiario] = Field(default_factory=list)
    placar: dict[str, int] = Field(default_factory=dict)
    farmacias: list[Local] = Field(default_factory=list)
    servicos_saude: list[Local] = Field(default_factory=list)
    endereco: Optional[dict] = None        # endereço e coordenadas da casa do idoso
    clima: list[DiaClima] = Field(default_factory=list)
    clima_atualizado_em: Optional[datetime] = None
    relogio_ajuste_segundos: float = 0.0   # para a demo: "fingir" outro dia e hora
    contador: int = 0
    versao: int = 0                        # versão do formato (dados antigos recomeçam com a família nova)
    # remédios: doses do dia, compras e estoque
    doses: list[Dose] = Field(default_factory=list)
    compras: list[Compra] = Field(default_factory=list)
    # rotina automática: o que já saiu hoje (para não repetir) e se está ligada
    eventos: dict[str, str] = Field(default_factory=dict)
    rotina_ativa: Optional[bool] = None    # None = segue o .env
    plano_atividade: Optional[PlanoAtividade] = None
    emergencia: list[Local] = Field(default_factory=list)
    emergencia_fonte: str = ""
    emergencia_aberta: Optional[EmergenciaAberta] = None
    farmacias_fonte: str = ""
    farmacias_atualizadas_em: Optional[datetime] = None   # quando a lista de farmácias veio dos mapas
    # margem de segurança das contas de estoque (vem do .env; um comprimido pode cair, uma fralda a mais no dia)
    reserva_doses: int = 2
    reserva_dias_suprimento: float = 1.0
    # dados externos que ajudam o Laço a ir além da conversa
    feriados: list[Feriado] = Field(default_factory=list)
    feriados_fonte: str = ""
    ar: Optional[QualidadeAr] = None
    # um assunto de cada vez: avisos sem hora certa esperando a pessoa ficar livre
    fila: list[AssuntoEmEspera] = Field(default_factory=list)
    # relógio e sensores (laco/dispositivos.py): medições, limites, estado do aparelho e queda esperando resposta
    sinais: list[LeituraSinal] = Field(default_factory=list)
    limites: LimitesSinais = Field(default_factory=LimitesSinais)
    relogio: Optional[Relogio] = None
    queda_pendente: Optional[QuedaPendente] = None

    # --- relógio ---------------------------------------------------------
    def agora(self) -> datetime:
        real = datetime.now(TZ)
        return (real + timedelta(seconds=self.relogio_ajuste_segundos)).replace(microsecond=0)

    def hoje(self) -> date:
        return self.agora().date()

    # --- ids ---------------------------------------------------------------
    def novo_id(self, prefixo: str) -> str:
        self.contador += 1
        return f"{prefixo}{self.contador}"

    # --- pessoas -------------------------------------------------------------
    def pessoa(self, pessoa_id: str) -> Optional[Pessoa]:
        return next((p for p in self.familia.pessoas if p.id == pessoa_id), None)

    def pessoa_por_nome(self, nome: Optional[str]) -> Optional[Pessoa]:
        """Acha alguém pelo nome falado ("Júlio", "julio", "o Júlio", "Dona Maria", "mãe")."""
        alvo = normalizar(nome)
        if not alvo:
            return None
        for prefixo in ("o ", "a ", "dona ", "seu ", "sr ", "sra "):
            if alvo.startswith(prefixo) and len(alvo) > len(prefixo) + 1:
                alvo_sem = alvo[len(prefixo):]
                break
        else:
            alvo_sem = alvo
        for p in self.familia.pessoas:
            nome_p = normalizar(p.nome)
            if alvo in (nome_p, normalizar(p.id)) or alvo_sem in (nome_p, normalizar(p.id)):
                return p
            if nome_p.endswith(" " + alvo_sem) or nome_p.split(" ")[0] == alvo_sem:
                return p
        if alvo_sem in ("mae", "minha mae", "pai", "meu pai", "vo", "vovo", "avo") or alvo in ("mae", "pai"):
            return self.idoso
        return None

    @property
    def idoso(self) -> Pessoa:
        return self.pessoa(self.familia.idoso_id)  # type: ignore[return-value]

    def pessoas_com_papel(self, *papeis: str) -> list[Pessoa]:
        return [p for p in self.familia.pessoas if p.papel in papeis]

    @property
    def responsavel(self) -> Pessoa:
        return self.pessoas_com_papel("responsavel")[0]

    # --- consultas ---------------------------------------------------------
    def item(self, item_id: Optional[str]) -> Optional[Item]:
        return next((i for i in self.itens if i.id == item_id), None)

    def pendencias_de(self, pessoa_id: str) -> list[Pendencia]:
        return [p for p in self.pendencias if p.para == pessoa_id]

    def remover_pendencia(self, pendencia_id: str) -> None:
        self.pendencias = [p for p in self.pendencias if p.id != pendencia_id]

    def proxima_consulta(self, a_partir_de: Optional[date] = None) -> Optional[Item]:
        a_partir_de = a_partir_de or self.hoje()
        futuras = [
            i for i in self.itens
            if i.tipo in ("consulta", "exame") and i.status != "cancelado"
            and i.data is not None and i.data >= a_partir_de
        ]
        futuras.sort(key=lambda i: (i.data, i.hora or time(0, 0)))
        return futuras[0] if futuras else None
