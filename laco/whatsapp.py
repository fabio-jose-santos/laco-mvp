"""Porta do WhatsApp (opcional), pela WhatsApp Cloud API da Meta.

Com o número de teste da Meta, dá para mandar mensagens de graça para até
5 celulares cadastrados. O "cérebro" é o mesmo da tela web: só muda a porta.

Atenção: o WhatsApp só deixa a empresa escrever livremente para quem mandou
mensagem nas últimas 24 horas. Na demo, cada pessoa manda um "oi" antes.
"""
from __future__ import annotations

import logging
import re
from typing import Optional

import requests

from .config import Config
from .modelos import Estado, Mensagem, Pessoa

log = logging.getLogger("laco.whatsapp")


def digitos(numero: str) -> str:
    return re.sub(r"\D", "", numero or "")


def mesmo_numero(a: str, b: str) -> bool:
    """Compara números brasileiros com ou sem o 9 extra (o WhatsApp às vezes manda sem ele)."""
    da, db = digitos(a), digitos(b)
    if not da or not db:
        return False
    if da == db:
        return True
    if da.startswith("55") and db.startswith("55") and len(da) >= 12 and len(db) >= 12:
        return da[2:4] == db[2:4] and da[-8:] == db[-8:]
    return False


def pessoa_do_numero(estado: Estado, numero: str) -> Optional[Pessoa]:
    return next((p for p in estado.familia.pessoas if p.whatsapp and mesmo_numero(p.whatsapp, numero)), None)


def extrair_mensagens(payload: dict) -> list[dict]:
    """Lê o aviso (webhook) que a Meta manda quando chega mensagem."""
    mensagens = []
    for entrada in payload.get("entry", []) or []:
        for mudanca in entrada.get("changes", []) or []:
            valor = mudanca.get("value", {}) or {}
            for msg in valor.get("messages", []) or []:
                tipo = msg.get("type")
                item = {"id": msg.get("id"), "de": msg.get("from", ""), "tipo": tipo, "texto": None,
                        "media_id": None, "mime": None, "lat": None, "lon": None}
                if tipo == "text":
                    item["texto"] = (msg.get("text") or {}).get("body", "")
                elif tipo in ("audio", "voice"):
                    midia = msg.get(tipo) or {}
                    item["media_id"] = midia.get("id")
                    item["mime"] = (midia.get("mime_type") or "audio/ogg").split(";")[0]
                elif tipo == "location":   # localização mandada pelo clipe do WhatsApp (emergência)
                    local = msg.get("location") or {}
                    try:
                        item["lat"], item["lon"] = float(local["latitude"]), float(local["longitude"])
                    except (KeyError, TypeError, ValueError):
                        pass
                elif tipo == "button":
                    item["texto"] = (msg.get("button") or {}).get("text", "")
                elif tipo == "interactive":
                    resposta = (msg.get("interactive") or {})
                    escolha = resposta.get("button_reply") or resposta.get("list_reply") or {}
                    item["texto"] = escolha.get("title", "")
                mensagens.append(item)
    return mensagens


def para_texto_whatsapp(mensagem: Mensagem) -> str:
    texto = mensagem.texto
    if mensagem.tipo == "urgencia":
        texto = "*URGENTE* " + texto
    return texto[:4000]


class WhatsApp:
    def __init__(self, config: Config, timeout: int = 20):
        self.config = config
        self.timeout = timeout
        self.base = f"https://graph.facebook.com/{config.whatsapp_api_version}"
        self.erros: list[str] = []

    @property
    def cabecalho(self) -> dict:
        return {"Authorization": f"Bearer {self.config.whatsapp_token}"}

    def enviar_texto(self, numero: str, texto: str) -> bool:
        corpo = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": digitos(numero),
                 "type": "text", "text": {"preview_url": False, "body": texto}}
        try:
            resposta = requests.post(f"{self.base}/{self.config.whatsapp_phone_number_id}/messages",
                                     headers=self.cabecalho, json=corpo, timeout=self.timeout)
        except requests.RequestException as erro:
            self._erro(f"envio para {numero}: {erro.__class__.__name__}")
            return False
        if resposta.status_code != 200:
            self._erro(f"envio para {numero}: erro {resposta.status_code} {resposta.text[:200]}")
            return False
        return True

    def baixar_midia(self, media_id: str) -> tuple[bytes, str]:
        resposta = requests.get(f"{self.base}/{media_id}", headers=self.cabecalho, timeout=self.timeout)
        resposta.raise_for_status()
        info = resposta.json()
        arquivo = requests.get(info["url"], headers=self.cabecalho, timeout=self.timeout + 20)
        arquivo.raise_for_status()
        return arquivo.content, (info.get("mime_type") or "audio/ogg").split(";")[0]

    def enviar_mensagens(self, estado: Estado, mensagens: list[Mensagem]) -> None:
        """Manda pelo WhatsApp as mensagens do Laço para quem tem número cadastrado."""
        for m in mensagens:
            if m.de != "laco":
                continue
            pessoa = estado.pessoa(m.para)
            if pessoa and pessoa.whatsapp:
                self.enviar_texto(pessoa.whatsapp, para_texto_whatsapp(m))

    def _erro(self, texto: str) -> None:
        log.warning("WhatsApp: %s", texto)
        self.erros = (self.erros + [texto])[-10:]
