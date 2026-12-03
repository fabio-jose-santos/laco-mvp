"""Configurações do Laço, lidas do arquivo .env.

Tudo o que pode mudar entre um computador e outro (chaves, modelo de IA,
limites do alerta de clima) fica aqui, e não espalhado pelo código.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:  # o python-dotenv lê o arquivo .env e coloca os valores no ambiente
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - o requirements.txt instala o dotenv
    load_dotenv = None

PASTA_PROJETO = Path(__file__).resolve().parent.parent
FUSO = "America/Sao_Paulo"

# Modelo padrão do Gemini: atual, aceita áudio e tem cota grátis maior que a do Flash.
# (O gemini-2.5-flash só funciona para contas que já usavam esse modelo.)
MODELO_GEMINI_PADRAO = "gemini-3.5-flash-lite"
# Para escrever a conversa: mais esperto, também com cota grátis (menor). Se acabar, o Laço volta ao padrão.
MODELO_GEMINI_CONVERSA = "gemini-3.8-flash"


def _texto(nome: str, padrao: str = "") -> str:
    return os.getenv(nome, padrao).strip()


def _numero(nome: str, padrao: float) -> float:
    valor = _texto(nome)
    if not valor:
        return padrao
    try:
        return float(valor.replace(",", "."))
    except ValueError:
        return padrao


def _sim(nome: str, padrao: bool) -> bool:
    valor = _texto(nome).lower()
    if not valor:
        return padrao
    return valor in {"1", "true", "sim", "s", "yes", "verdadeiro"}


@dataclass
class Config:
    # Qual IA usar: "gemini", "openai" ou "simulado" (sem IA, só para testar a tela)
    ia: str = "gemini"
    gemini_chave: str = ""
    gemini_modelo: str = MODELO_GEMINI_PADRAO
    gemini_modelo_conversa: str = MODELO_GEMINI_CONVERSA
    gemini_pensamento: str = "baixo"
    openai_chave: str = ""
    openai_modelo: str = "gpt-4o-mini"
    openai_modelo_transcricao: str = "whisper-1"
    # A IA escreve a conversa (bolhas curtas, com o contexto da família); o Guardião confere.
    # (O nome USAR_REDATOR_IA ficou o mesmo para não quebrar o .env de quem já usa.)
    usar_redator_ia: bool = True

    # Limites do alerta de clima, em graus (sensação térmica). São nossos, não oficiais.
    limite_calor: float = 32
    limite_calor_forte: float = 35
    limite_frio: float = 10

    # Busca de farmácias e serviços de saúde (em metros)
    raio_busca: int = 1000
    raio_busca_ampliado: int = 2000
    raio_busca_maximo: int = 5000
    # Google Maps (opcional): traz notas e avaliações. Sem chave, usamos só mapas abertos.
    google_maps_chave: str = ""

    # Relógio e sensores (laco/dispositivos.py). O relógio manda os eventos para /api/dispositivos/evento com
    # este token no cabeçalho "Authorization: Bearer ...". Sem token, a rota fica fechada (só o simulador da tela).
    relogio_token: str = ""
    queda_espera_segundos: int = 60      # quanto o Laço espera a pessoa idosa responder antes de avisar a família

    # Rotina automática (lembretes ao longo do dia). Pode ser desligada na tela.
    rotina_automatica: bool = True
    # De quanto em quanto tempo o Laço cobra a confirmação do remédio (minutos)
    intervalo_cobranca_min: int = 30
    # Quantos dias antes de acabar o remédio o Laço começa a avisar
    dias_aviso_estoque: int = 3
    # Margem de segurança: o Laço guarda uma reserva na conta (um comprimido pode cair, uma fralda a mais no dia)
    reserva_doses: int = 2                    # remédios: 2 doses de reserva
    reserva_dias_suprimento: float = 1.0      # fraldas e outros itens: 1 dia de uso de reserva

    # O OpenStreetMap pede que o app se identifique
    contato_osm: str = ""

    porta: int = 8000
    arquivo_familia: Path = field(default_factory=lambda: PASTA_PROJETO / "dados" / "familia_exemplo.json")
    arquivo_estado: Path = field(default_factory=lambda: PASTA_PROJETO / "dados" / "estado_demo.json")
    # O banco de dados com as famílias e as contas. Sem caminho, fica na mesma pasta do arquivo acima (dados/laco.db).
    arquivo_banco: Optional[Path] = None
    # Família de demonstração aberta para quem não entrou com uma conta (é como o professor vê o Laço).
    # Com LACO_DEMO=nao, a tela pede login (o jeito de usar com famílias de verdade).
    modo_demo: bool = True
    # Vitrine (demonstração online): cada visitante ganha a sua cópia da família fictícia, sem contas,
    # e a IA de verdade tem um limite de chamadas por dia (depois disso, o Laço segue no modo simulado).
    vitrine: bool = False
    limite_ia_dia: int = 200
    visita_horas: int = 3
    visitas_max: int = 60

    # WhatsApp (opcional)
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_api_version: str = "v23.0"
    whatsapp_app_secret: str = ""   # "Chave secreta do app" da Meta: confere que o aviso veio mesmo do WhatsApp

    # Segurança da tela: senha opcional (vale a pena ligar se a tela ficar aberta para outras pessoas ou na
    # internet, por exemplo pelo ngrok) e limite de mensagens por minuto (protege a cota da IA)
    senha_painel: str = ""
    limite_mensagens_minuto: int = 20

    @property
    def caminho_banco(self) -> Path:
        return self.arquivo_banco or (self.arquivo_estado.parent / "laco.db")

    @property
    def user_agent(self) -> str:
        contato = f"; contato: {self.contato_osm}" if self.contato_osm else ""
        return f"LacoMVP/1.0 (projeto academico FIAP Global Solution{contato})"

    @property
    def whatsapp_ativo(self) -> bool:
        return bool(self.whatsapp_token and self.whatsapp_phone_number_id and self.whatsapp_verify_token)


def carregar_config() -> Config:
    """Lê o .env (se existir) e devolve as configurações."""
    if load_dotenv is not None:
        load_dotenv(PASTA_PROJETO / ".env")
    return Config(
        ia=_texto("LACO_IA", "gemini").lower(),
        gemini_chave=_texto("GEMINI_API_KEY"),
        gemini_modelo=_texto("GEMINI_MODELO", MODELO_GEMINI_PADRAO),
        gemini_modelo_conversa=_texto("GEMINI_MODELO_CONVERSA", MODELO_GEMINI_CONVERSA),
        gemini_pensamento=_texto("GEMINI_PENSAMENTO", "baixo").lower(),
        openai_chave=_texto("OPENAI_API_KEY"),
        openai_modelo=_texto("OPENAI_MODELO", "gpt-4o-mini"),
        openai_modelo_transcricao=_texto("OPENAI_MODELO_TRANSCRICAO", "whisper-1"),
        usar_redator_ia=_sim("USAR_REDATOR_IA", True),
        limite_calor=_numero("LIMITE_CALOR", 32),
        limite_calor_forte=_numero("LIMITE_CALOR_FORTE", 35),
        limite_frio=_numero("LIMITE_FRIO", 10),
        raio_busca=int(_numero("RAIO_BUSCA_METROS", 1000)),
        raio_busca_ampliado=int(_numero("RAIO_BUSCA_AMPLIADO_METROS", 2000)),
        raio_busca_maximo=int(_numero("RAIO_BUSCA_MAXIMO_METROS", 5000)),
        google_maps_chave=_texto("GOOGLE_MAPS_API_KEY"),
        relogio_token=_texto("LACO_TOKEN_RELOGIO"),
        queda_espera_segundos=int(_numero("QUEDA_ESPERA_SEGUNDOS", 60)),
        rotina_automatica=_sim("ROTINA_AUTOMATICA", True),
        intervalo_cobranca_min=int(_numero("INTERVALO_COBRANCA_MIN", 30)),
        dias_aviso_estoque=int(_numero("DIAS_AVISO_ESTOQUE", 3)),
        reserva_doses=int(_numero("RESERVA_DOSES", 2)),
        reserva_dias_suprimento=float(_numero("RESERVA_DIAS_SUPRIMENTO", 1)),
        contato_osm=_texto("CONTATO_OSM"),
        whatsapp_app_secret=_texto("WHATSAPP_APP_SECRET"),
        senha_painel=_texto("LACO_SENHA"),
        modo_demo=_sim("LACO_DEMO", True),
        vitrine=_sim("LACO_VITRINE", False),
        limite_ia_dia=int(_numero("LACO_LIMITE_IA_DIA", 200)),
        visita_horas=int(_numero("LACO_VISITA_HORAS", 3)),
        visitas_max=int(_numero("LACO_VISITAS_MAX", 60)),
        limite_mensagens_minuto=int(_numero("LIMITE_MENSAGENS_MINUTO", 20)),
        porta=int(_numero("PORTA", 8000)),
        whatsapp_token=_texto("WHATSAPP_TOKEN"),
        whatsapp_phone_number_id=_texto("WHATSAPP_PHONE_NUMBER_ID"),
        whatsapp_verify_token=_texto("WHATSAPP_VERIFY_TOKEN"),
        whatsapp_api_version=_texto("WHATSAPP_API_VERSION", "v23.0"),
    )
