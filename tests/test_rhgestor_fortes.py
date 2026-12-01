"""Conversão das exportações do Fortes para o layout 101 (somente dados fictícios)."""
import csv
import io

import pytest
from openpyxl import Workbook

from classes import rhgestor_csv
from classes import rhgestor_fortes as fortes
from classes.rhgestor_layouts import COLABORADORES
from tests.test_rhgestor_router import ctx  # noqa: F401  (fixture)

FINAIS = ["EPG_CODIGO", "Tipo_Rescisao_Codigo", "Tipo_Rescisao_Descricao"]
OUTRAS = """ENDLOGRADOURO ENDNUMERO ENDCOMPLEMENTO CTPSNUMERO CTPSSERIE DDD FONE CELULAR ESTADOCIVIL
TIPOSANGUINEO FATORRH DEFICIENTEFISICO MUNICIPIONAT MUN_UFD_SIGLA_NATURALIDADE CATEGORIA HORASMES ADMISSAOTIPO
GRAUINSTRUCAO CBO2009 CBO CONTASALARIO MOTIVOAFASTAMENTO VALETRANSPORTE""".split()
ATIVOS = [c for c in dict.fromkeys(list(fortes.DIRETOS.values()) + OUTRAS) if c not in FINAIS]
ARQ = "Listagem de Empregados - 0065.csv"


def exportacao(**campos):
    base = dict(
        CODIGO="000042", NOME="José Teste", CPF="11122233344", SEXO="M", ADMISSAODATA="02/01/2024",
        CAR_CODIGO="12", LOT_CODIGO="34", VALOR="1.621,50", ENDLOGRADOURO="Rua A", ENDNUMERO="10",
        ENDCOMPLEMENTO="Casa", CTPSNUMERO="123", CTPSSERIE="45", DDD="73", CELULAR="999998888",
        ESTADOCIVIL="Casado (comunhão parcial)", CATEGORIA="Empregado", HORASMES="220,00",
        ADMISSAOTIPO="Reemprego", GRAUINSTRUCAO="Ensino Médio completo", CONTASALARIO="Conta-Corrente",
        DEFICIENTEFISICO="Sem deficiência", VALETRANSPORTE="S", DEPFILHOENTEADO="1",
        JORNADA_NOME="SEG. A SEX.\r\n08:00 AS 18:00", PAISNASCIMENTO_NOME="Brasil",
    )
    base.update(campos)
    # empregados ativos não trazem as colunas finais de rescisão
    texto = "\r\n".join([
        "Listagem de Empregados",
        ";".join(ATIVOS + FINAIS),
        ";".join(base.get(c, "") for c in ATIVOS),
        "",
    ])
    return texto.encode("cp1252")


def dependentes(cnpj="12.531.337/0001-04", cpf="000.000.000-00"):
    wb = Workbook()
    for linha in (
        ["Listagem de Dependentes"],
        ["Empresa:", f"EMPRESA - CNPJ: {cnpj}"],
        ["Empregado", "Admissão"],
        ["000042", "José Teste", "M", "01/01/1990", "02/01/2024"],
        ["Maria Teste", cpf, "F", "15/09/2023", "3a 2m", "Filho(a) ou enteado(a)", "15/09/2023 a"],
        ["Ana Teste", "123.456.789-09", "F", "01/01/1990", "36a 0m", "Cônjuge"],
    ):
        wb.active.append(linha)
    saida = io.BytesIO()
    wb.save(saida)
    return saida.getvalue()


def ler(conteudo):
    return list(csv.DictReader(io.StringIO(conteudo.decode("utf-8"), newline=""), delimiter=";"))


def test_gera_layout_101_convertido():
    saida, rel = fortes.montar_colaboradores([(ARQ, exportacao())], [("d.xlsx", dependentes())])
    assert saida.decode().split("\r\n")[0].split(";") == COLABORADORES
    linha = ler(saida)[0]
    assert linha["CODIGO"] == "0650000042"
    assert linha["NOME"] == "Jose Teste"
    assert linha["SALARIO_NOMINAL"] == "000000000162150"
    assert linha["ENDERECO"] == "Rua A, 10 - Casa"
    assert linha["CTPS"] == "123/45"
    assert linha["CELULAR"] == "(73) 999998888"
    assert linha["ESTADO_CIVIL"] == "Casado"
    assert (linha["COD_ESCOLARIDADE"], linha["MOTIVO_ADMISSAO"], linha["TIPO_CONTA"]) == ("7", "20", "Corrente")
    assert (linha["CNPJ"], linha["APELIDO_FILIAL"], linha["QTDE_HORAS_MES"]) == ("12531337", "APOLO", "220")
    assert linha["ESCALA_COLABORADOR"] == "SEG. A SEX. 08:00 AS 18:00"
    assert (linha["NOME_FILHOS"], linha["IDA_FILHOS"], linha["NAS_FILHOS"]) == ("Maria Teste", "3", "15/09/2023")
    assert linha["CPF_FILHOS"] == ""
    assert set(rel["pendencias"]) == {"filho_sem_cpf", "sem_codigo_de_horario"}
    assert not [p for p in rhgestor_csv.validar("colaboradores", saida)["problemas"] if p["nivel"] == "erro"]


def test_sem_arquivo_de_dependentes_vira_pendencia():
    saida, rel = fortes.montar_colaboradores([(ARQ, exportacao())])
    assert ler(saida)[0]["NOME_FILHOS"] == ""
    assert rel["pendencias"]["tem_filhos_mas_sem_arquivo_de_dependentes"]["empresa_codigo"] == ["0065/000042"]


def test_codigo_de_horario_vem_da_referencia():
    primeiro, _ = fortes.montar_colaboradores([(ARQ, exportacao())])
    cabecalho, dados = primeiro.decode().split("\r\n")[:2]
    campos = dados.split(";")
    campos[COLABORADORES.index("COD_HORARIO_TRABALHO")] = "000123"
    referencia = "\r\n".join([cabecalho, ";".join(campos), ""]).encode()
    saida, _ = fortes.montar_colaboradores([(ARQ, exportacao())], referencia=referencia)
    assert ler(saida)[0]["COD_HORARIO_TRABALHO"] == "000123"


@pytest.mark.parametrize("empregados, deps, trecho", [
    ([("empregados.csv", exportacao())], [], "código de uma empresa"),
    ([(ARQ, b"a;b\r\n1;2\r\n")], [], "cabeçalho ausente"),
    ([(ARQ, exportacao(NOME="A" + ";" * 5))], [], "campos"),
    ([(ARQ, exportacao()), (ARQ, exportacao())], [], "Dois arquivos"),
    ([(ARQ, exportacao())], [("d.xlsx", b"nada")], "xlsx"),
    ([(ARQ, exportacao())], [("d.xlsx", dependentes(cnpj="02.028.263/0001-00"))], "sem a exportação"),
])
def test_entradas_invalidas(empregados, deps, trecho):
    with pytest.raises(fortes.ErroFortes, match=trecho):
        fortes.montar_colaboradores(empregados, deps)


def test_rota_devolve_csv_sem_chamar_a_solides(ctx):  # noqa: F811
    cliente, chamadas = ctx
    arquivos = [("empregados", (ARQ, exportacao())), ("dependentes", ("d.xlsx", dependentes()))]
    resposta = cliente.post("/RHGestor/Fortes/Colaboradores", files=arquivos)
    assert resposta.status_code == 200 and resposta.headers["x-linhas"] == "1"
    assert "attachment" in resposta.headers["content-disposition"]
    resumo = cliente.post("/RHGestor/Fortes/Colaboradores?relatorio=true", files=arquivos[:1]).json()
    assert resumo["linhas"] == 1
    erro = cliente.post("/RHGestor/Fortes/Colaboradores", files=[("empregados", ("x.csv", b"x"))])
    assert erro.status_code == 422
    assert chamadas == []
