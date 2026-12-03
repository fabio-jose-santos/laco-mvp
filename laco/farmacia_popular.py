"""Farmácia Popular: quais remédios da família saem de graça.

Fonte: elenco oficial do Programa Farmácia Popular do Brasil (Ministério da Saúde,
https://www.gov.br/saude/pt-br/composicao/sectics/farmacia-popular). Desde fevereiro de 2025, os 41 itens do programa
são gratuitos, entre eles remédios para pressão alta, diabetes, colesterol, osteoporose, asma, rinite, Parkinson e
glaucoma, além da fralda geriátrica (para quem tem 60 anos ou mais). Vitamina D não está na lista.

Para retirar: receita dentro da validade (do SUS ou particular) e documento com foto e CPF, numa farmácia com o selo
"Aqui Tem Farmácia Popular". A lista cobre doses específicas (ex.: losartana 50 mg): o Laço sempre pede para conferir
a dose da receita no balcão.

A lista fica no código (não há API oficial aberta). ATENÇÃO para o time: conferir no site antes de cada entrega.
"""
from __future__ import annotations

from typing import Iterable

from .texto import juntar, normalizar

FONTE = "elenco oficial do Farmácia Popular (Ministério da Saúde, gov.br/saude), gratuito desde fev/2025"

# princípio ativo -> para que serve (como no elenco oficial)
LISTA = {
    "losartana": "pressão alta", "captopril": "pressão alta", "enalapril": "pressão alta", "atenolol": "pressão alta",
    "propranolol": "pressão alta", "hidroclorotiazida": "pressão alta", "anlodipino": "pressão alta",
    "espironolactona": "pressão alta", "furosemida": "pressão alta", "metoprolol": "pressão alta",
    "metformina": "diabetes", "glibenclamida": "diabetes", "insulina": "diabetes", "dapagliflozina": "diabetes",
    "sinvastatina": "colesterol", "alendronato": "osteoporose",
    "salbutamol": "asma", "beclometasona": "asma e rinite", "ipratropio": "asma", "budesonida": "rinite",
    "levodopa": "Parkinson", "timolol": "glaucoma",
}
IDADE_FRALDA = 60


def coberto(nome: str) -> bool:
    t = normalizar(nome)
    return any(principio in t for principio in LISTA)


def cobertos(nomes: Iterable[str]) -> list[str]:
    return [n for n in nomes if coberto(n)]


def fralda_coberta(nome_suprimento: str, idade) -> bool:
    return "fralda" in normalizar(nome_suprimento) and idade is not None and idade >= IDADE_FRALDA


def dica(remedios: list[str], fralda: bool = False) -> str:
    """'💡 Losartana e Metformina estão no Farmácia Popular: saem de graça...' (vazio se nada estiver na lista)."""
    if not remedios and not fralda:
        return ""
    itens = list(remedios) + (["a fralda geriátrica"] if fralda else [])
    verbo, sai = ("estão", "saem") if len(itens) > 1 else ("está", "sai")
    quais = juntar(itens)
    texto = (f"💡 {quais[:1].upper()}{quais[1:]} {verbo} na lista do Farmácia Popular: {sai} de graça com a receita "
             f"do médico (do SUS ou particular, dentro da validade) e um documento com foto e CPF, nas farmácias com o "
             f"selo “Aqui Tem Farmácia Popular”.")
    if remedios:
        texto += " No balcão, confirme se a dose da receita é a da lista."
    if fralda:
        texto += f" A fralda vale para quem tem {IDADE_FRALDA} anos ou mais."
    return texto
