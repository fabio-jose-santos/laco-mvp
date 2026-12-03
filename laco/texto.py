"""Funções pequenas de texto: tirar acentos, formatar datas, horas e distâncias."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, time

DIAS_SEMANA = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
DIAS_CURTOS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
DIAS_PLURAL = ["segundas", "terças", "quartas", "quintas", "sextas", "sábados", "domingos"]


def normalizar(texto: str | None) -> str:
    """Minúsculas, sem acentos e com espaços simples. Facilita comparar palavras."""
    if not texto:
        return ""
    sem_acento = unicodedata.normalize("NFD", texto)
    sem_acento = "".join(c for c in sem_acento if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sem_acento.lower()).strip()


def palavras(texto: str | None) -> list[str]:
    """Palavras do texto normalizado, sem pontuação."""
    return re.findall(r"[a-z0-9]+", normalizar(texto))


def fmt_hora(h: time | None) -> str:
    """14:00 vira '14h'; 14:30 vira '14h30'."""
    if h is None:
        return ""
    return f"{h.hour}h" if h.minute == 0 else f"{h.hour}h{h.minute:02d}"


def fmt_data(d: date | None, hoje: date | None = None) -> str:
    """'quinta, 26/11'. Usa 'hoje' e 'amanhã' quando for o caso."""
    if d is None:
        return ""
    base = f"{d.day:02d}/{d.month:02d}"
    if hoje is not None:
        if d == hoje:
            return f"hoje ({base})"
        if (d - hoje).days == 1:
            return f"amanhã ({base})"
    return f"{DIAS_CURTOS[d.weekday()]}, {base}"


def fmt_quando(d: date | None, h: time | None, hoje: date | None = None) -> str:
    """'na quinta, 26/11, às 14h' (ou só a parte que existir)."""
    partes = []
    if d is not None:
        texto_data = fmt_data(d, hoje)
        if texto_data.startswith(("hoje", "amanhã")):
            partes.append(texto_data)
        else:
            artigo = "no" if d.weekday() >= 5 else "na"  # no sábado, no domingo, na quinta
            partes.append(f"{artigo} {texto_data}")
    if h is not None:
        partes.append(("à " if h.hour in (0, 1) else "às ") + fmt_hora(h))
    return ", ".join(partes)


def fmt_distancia(metros: float) -> str:
    if metros < 1000:
        return f"{int(round(metros / 10.0) * 10)} m"
    return f"{metros / 1000:.1f} km".replace(".", ",")


def fmt_duracao(minutos: int) -> str:
    """90 vira '1 hora e meia'; 120 vira '2 horas'; 40 vira '40 minutos'."""
    minutos = int(round(minutos))
    if minutos < 60:
        return f"{minutos} minutos"
    horas, resto = divmod(minutos, 60)
    if resto >= 50:
        horas, resto = horas + 1, 0
    texto = f"{horas} hora{'s' if horas > 1 else ''}"
    if resto < 10:
        return texto
    if 20 <= resto <= 40:
        return f"{texto} e meia"
    return f"{texto} e {resto} minutos"

def juntar(itens: list[str]) -> str:
    """['a Ana', 'o Júlio', 'a Rose'] vira 'a Ana, o Júlio e a Rose'."""
    itens = [i for i in itens if i]
    if not itens:
        return ""
    if len(itens) == 1:
        return itens[0]
    return ", ".join(itens[:-1]) + " e " + itens[-1]


def primeira_maiuscula(texto: str) -> str:
    return texto[:1].upper() + texto[1:] if texto else texto


def saudacao(hora: int) -> str:
    if 5 <= hora < 12:
        return "Bom dia"
    if 12 <= hora < 18:
        return "Boa tarde"
    return "Boa noite"


# ---------------------------------------------------------------------------
# Texto para ser falado (mensagem em áudio): sem emojis, sem marcas, horas e datas por extenso
# ---------------------------------------------------------------------------
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200d\u2190-\u21FF]")
_MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro")


def para_fala(texto: str) -> str:
    """'Sair às 13h05 (12/11) ☀️' vira 'Sair às 13 e 5 (12 de novembro)'. 192 é lido 'um, nove, dois'."""
    t = _EMOJI.sub("", texto or "")
    t = t.replace("*", "")
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"^\s*[•\-–]\s*", "", t, flags=re.M)
    t = re.sub(r"\b(192|193|190|188|136|180)\b", lambda m: ", ".join(m.group(1)), t)
    t = re.sub(r"\b(\d{1,2})h(\d{2})\b", lambda m: f"{int(m.group(1))} e {int(m.group(2))}", t)
    t = re.sub(r"\b(\d{1,2})h\b", lambda m: f"{int(m.group(1))} {'hora' if int(m.group(1)) == 1 else 'horas'}", t)

    def _data(m: re.Match) -> str:
        dia, mes = int(m.group(1)), int(m.group(2))
        return f"{dia} de {_MESES[mes - 1]}" if 1 <= mes <= 12 and 1 <= dia <= 31 else m.group(0)

    t = re.sub(r"\b(\d{1,2})/(\d{1,2})(?:/\d{2,4})?\b", _data, t)
    t = t.replace("°C", " graus").replace(" km", " quilômetros")
    t = re.sub(r"(\d) m\b", r"\1 metros", t)
    t = re.sub(r"\s*\n+\s*", ". ", t)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"([.!?:])\s*\.", r"\1", t)
    t = t.strip(" .")
    return t + "." if t and t[-1] not in "!?:" else t
