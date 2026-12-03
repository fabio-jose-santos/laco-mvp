"""O estado de uma família: como ele começa e (no formato antigo) como era guardado num arquivo.

Desde que o Laço passou a ter várias famílias, quem guarda é o banco de dados (laco/banco.py). As funções
carregar e salvar continuam aqui para ler o arquivo antigo (dados/estado_demo.json) uma vez e levar a demo
para o banco, sem perder nada.
"""
from __future__ import annotations

import os
import tempfile
import unicodedata

from pydantic import ValidationError

from .config import Config
from .modelos import Estado, Familia, Pessoa

# Suba este número quando o formato dos dados mudar: a demo antiga recomeça com a família de exemplo nova
# (2 = estoque de remédios, perfil de saúde, doses e rotina automática; 3 = ficha de saúde completa, fraldas e
# planejamento das saídas).
VERSAO_ESTADO = 4


def estado_inicial(config: Config) -> Estado:
    familia = Familia.model_validate_json(config.arquivo_familia.read_text(encoding="utf-8"))
    return Estado(familia=familia, placar=dict(familia.placar_inicial), versao=VERSAO_ESTADO)


def carregar(config: Config) -> Estado:
    if config.arquivo_estado.exists():
        try:
            estado = Estado.model_validate_json(config.arquivo_estado.read_text(encoding="utf-8"))
            if estado.versao == VERSAO_ESTADO:
                return estado
        except (ValidationError, ValueError):
            pass  # arquivo antigo ou corrompido: começa de novo
    return estado_inicial(config)


def salvar(estado: Estado, config: Config) -> None:
    pasta = config.arquivo_estado.parent
    pasta.mkdir(parents=True, exist_ok=True)
    descritor, caminho_tmp = tempfile.mkstemp(dir=pasta, suffix=".tmp")
    with os.fdopen(descritor, "w", encoding="utf-8") as arquivo:
        arquivo.write(estado.model_dump_json(indent=1))
    os.replace(caminho_tmp, config.arquivo_estado)


def reiniciar(config: Config) -> Estado:
    if config.arquivo_estado.exists():
        config.arquivo_estado.unlink()
    return estado_inicial(config)


# Parentesco de quem cria a conta -> artigo ("a Ana", "o Júlio")
PARENTESCOS = {
    "filha": "a", "filho": "o", "neta": "a", "neto": "o", "nora": "a", "genro": "o", "sobrinha": "a",
    "sobrinho": "o", "esposa": "a", "marido": "o", "irmã": "a", "irmão": "o", "outro": "",
}


def _slug(nome: str, usados: set[str]) -> str:
    base = "".join(c for c in unicodedata.normalize("NFKD", nome.lower()) if c.isalnum() and c.isascii())[:20]
    base = base or "pessoa"
    slug, n = base, 2
    while slug in usados:
        slug, n = f"{base}{n}", n + 1
    usados.add(slug)
    return slug


def familia_nova(nome_responsavel: str, parentesco: str, nome_idoso: str, idoso_mulher: bool, cep: str) -> Estado:
    """Uma família de verdade, começando do zero: quem criou a conta (a pessoa responsável) e a pessoa idosa.
    Remédios, rede de apoio e ficha de saúde vêm depois, na conversa (o Laço pergunta aos poucos)."""
    nome_responsavel = " ".join(nome_responsavel.split())[:60]
    nome_idoso = " ".join(nome_idoso.split())[:60]
    parentesco = parentesco if parentesco in PARENTESCOS else "outro"
    usados: set[str] = set()
    id_resp = _slug(nome_responsavel.split()[0] if nome_responsavel else "", usados)
    id_idoso = _slug(nome_idoso.replace("Dona ", "").replace("Seu ", "").split()[0] if nome_idoso else "", usados)
    familia = Familia(
        nome_laco=f"Laço {'da' if idoso_mulher else 'do'} {nome_idoso}",
        idoso_id=id_idoso,
        cep=cep,
        pessoas=[
            Pessoa(id=id_resp, nome=nome_responsavel.split()[0], papel="responsavel", artigo=PARENTESCOS[parentesco],
                   parentesco=parentesco if parentesco != "outro" else "", contato="texto"),
            Pessoa(id=id_idoso, nome=nome_idoso, papel="idoso", artigo="a" if idoso_mulher else "o",
                   parentesco=(f"{'mãe' if idoso_mulher else 'pai'} de {nome_responsavel.split()[0]}"
                               if parentesco in ("filha", "filho") else ""),
                   contato="texto_e_voz"),
        ],
    )
    return Estado(familia=familia, versao=VERSAO_ESTADO)
