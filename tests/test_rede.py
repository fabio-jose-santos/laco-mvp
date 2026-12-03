"""Rede de cuidado: quem pode ajudar, sem sobrecarregar sempre a mesma pessoa."""
from datetime import date, time

from laco.rede import disponibilidade, sugerir

QUINTA = date(2026, 11, 26)
TERCA = date(2026, 11, 24)


def test_julio_livre_na_quinta(estado):
    livre, texto = disponibilidade(estado.pessoa("julio"), QUINTA, time(14, 0))
    assert livre is True and "quintas" in texto


def test_ana_trabalha_de_tarde_em_dia_util(estado):
    livre, texto = disponibilidade(estado.pessoa("ana"), TERCA, time(14, 0))
    assert livre is False and "18h" in texto
    assert disponibilidade(estado.pessoa("ana"), TERCA, time(19, 0))[0] is True


def test_sugere_quem_foi_pedido_e_explica(estado):
    s = sugerir(estado, QUINTA, time(14, 0), excluir={"ana", "maria", "rose"}, preferido="julio", falante="ana")
    assert s.pessoa.id == "julio"
    assert "você fez 7" in s.motivo


def test_pedido_indisponivel_gera_aviso_e_outra_sugestao(estado):
    s = sugerir(estado, TERCA, time(19, 0), excluir={"maria", "rose"}, preferido="julio", falante="rose")
    assert s.pessoa.id == "ana"
    assert "Júlio" in s.aviso_preferido


def test_ninguem_disponivel(estado):
    assert sugerir(estado, TERCA, time(14, 0), excluir={"maria", "rose"}) is None


def test_divisao_justa_prefere_quem_fez_menos(estado):
    estado.placar = {"ana": 1, "julio": 5}
    s = sugerir(estado, date(2026, 11, 28), time(10, 0), excluir={"maria", "rose"})  # sábado: os dois livres
    assert s.pessoa.id == "ana"
