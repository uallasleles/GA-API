"""Conversão das exportações do Fortes para o layout 101 (somente dados fictícios)."""
import csv
import io
import re
from datetime import datetime

import pytest
import xlwt
from openpyxl import Workbook

from classes import rhgestor_csv
from classes import rhgestor_fortes as fortes
from classes import rhgestor_layouts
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


def dependentes(cnpj="12.531.337/0001-04", cpf="000.000.000-00", extras=()):
    wb = Workbook()
    for linha in (
        ["Listagem de Dependentes"],
        ["Empresa:", f"EMPRESA - CNPJ: {cnpj}"],
        ["Empregado", "Admissão"],
        ["000042", "José Teste", "M", "01/01/1990", "02/01/2024"],
        ["Maria Teste", cpf, "F", "15/09/2023", "3a 2m", "Filho(a) ou enteado(a)", "15/09/2023 a"],
        ["Ana Teste", "123.456.789-09", "F", "01/01/1990", "36a 0m", "Cônjuge"],
        *extras,
    ):
        wb.active.append(linha)
    saida = io.BytesIO()
    wb.save(saida)
    return saida.getvalue()


def para_xls(xlsx):
    """Regrava a planilha em .xls como o Fortes salva: datas como data e números como número."""
    from openpyxl import load_workbook
    livro, aba = xlwt.Workbook(), None
    aba = livro.add_sheet("Página1")
    estilo_data = xlwt.easyxf(num_format_str="dd/mm/yyyy")
    for i, linha in enumerate(load_workbook(io.BytesIO(xlsx)).active.iter_rows(values_only=True)):
        for j, v in enumerate(linha):
            if v is None:
                continue
            if isinstance(v, str) and re.fullmatch(r"\d{2}/\d{2}/\d{4}", v):
                aba.write(i, j, datetime.strptime(v, "%d/%m/%Y"), estilo_data)
            elif isinstance(v, str) and re.fullmatch(r"\d+,\d+", v):
                aba.write(i, j, float(v.replace(",", ".")))
            else:
                aba.write(i, j, v)
    saida = io.BytesIO()
    livro.save(saida)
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


def test_varios_filhos_sao_separados_por_barra_vertical():
    segundo = ["Joao Teste", "123.456.789-09", "M", "01/02/2020", "6a 10m", "Filho(a) ou enteado(a)", "01/02/2020 a"]
    saida, _ = fortes.montar_colaboradores([(ARQ, exportacao())], [("d.xlsx", dependentes(extras=[segundo]))])
    linha = ler(saida)[0]
    assert linha["NOME_FILHOS"] == "Maria Teste|Joao Teste"
    assert linha["NAS_FILHOS"] == "15/09/2023|01/02/2020"
    assert linha["SEXO_FILHOS"].count("|") == 1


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
    ([(ARQ, exportacao())], [("d.xlsx", b"nada")], "xls ou .xlsx"),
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


# ---------------------------------------------------------------- férias

def ferias_xlsx(cnpj="12.531.337/0001-04", periodos=(("000042", "01/10/2025 a 30/09/2026", "30,0", "31/08/2027", "30,0"),
                                                      ("000042", "01/10/2026 a 30/09/2027", "2,5", "30/08/2028", "30,0"),
                                                      ("000042", "01/10/2024 a 30/09/2025", "30,0", "01/01/2026", "0,0"))):
    wb = Workbook()
    ws = wb.active
    ws.append(["Férias Previstas"] + [None] * 15 + ["Pag.: 1 de 1"])
    ws.append(["Empresa:", f"EMPRESA TESTE - CNPJ: {cnpj}"])
    ws.append(["Período:  01/12/2026 a 01/12/2026"])
    ws.append(["Código", "Empregado"])
    for cod, per, acumulado, limite, restam in periodos:
        ws.append([cod, "José Teste", "Cargo", "02/01/2024", per, None, None, None, acumulado, None, None, None, limite, "1/(0,0)", None, None, ""])
        ws.append([None] * 6 + ["30,0"] + [None] * 3 + [restam])
    saida = io.BytesIO()
    wb.save(saida)
    return saida.getvalue()


def colaboradores_101():
    saida, _ = fortes.montar_colaboradores([(ARQ, exportacao())])
    return saida


def test_ferias_usa_o_saldo_e_ignora_periodo_sem_saldo():
    saida, rel = fortes.montar_ferias([("f.xlsx", ferias_xlsx())], colaboradores_101())
    linhas = ler(saida)
    assert saida.decode().split("\r\n")[0].split(";") == rhgestor_layouts.FERIAS
    assert [(l["SEQUENCIA"], l["QTDE_DIAS"], l["PRAZO_DE_GOZO"]) for l in linhas] == [
        ("2025", "30", "31/08/2027"), ("2026", "30", "30/08/2028")]
    assert linhas[0]["CODIGO_COLABORADOR"] == "0650000042" and linhas[0]["CODIGO_EMPRESA"] == "65"
    assert (rel["linhas"], rel["sem_saldo_ignorados"], rel["periodos_em_andamento"]) == (2, 1, 1)
    assert not rhgestor_csv.validar("ferias", saida)["problemas"]
    fora, rel2 = fortes.montar_ferias([("f.xlsx", ferias_xlsx())], colaboradores_101(), incluir_em_andamento=False)
    assert len(ler(fora)) == 1 and rel2["em_andamento_fora_do_arquivo"] == 1


def test_ferias_pendencias():
    xlsx = ferias_xlsx(periodos=(("000042", "01/10/2023 a 30/09/2024", "30,0", "01/01/2026", "30,0"),
                                 ("000099", "01/10/2025 a 30/09/2026", "30,0", "31/08/2027", "30,0")))
    _, rel = fortes.montar_ferias([("f.xlsx", xlsx)], colaboradores_101())
    assert rel["pendencias"]["periodo_vencido"]["empresa_codigo"] == ["0065/000042"]
    assert rel["pendencias"]["colaborador_fora_do_layout_101"]["empresa_codigo"] == ["0065/000099"]


@pytest.mark.parametrize("ferias, trecho", [
    ([], "ao menos um"),
    ([("f.xlsx", b"nada")], "xls ou .xlsx"),
    ([("f.xlsx", ferias_xlsx(cnpj="99.999.999/0001-00"))], "desconhecida"),
    ([("a.xlsx", ferias_xlsx()), ("b.xlsx", ferias_xlsx())], "Dois relatórios"),
])
def test_ferias_entradas_invalidas(ferias, trecho):
    with pytest.raises(fortes.ErroFortes, match=trecho):
        fortes.montar_ferias(ferias, colaboradores_101())


def test_rota_ferias(ctx):  # noqa: F811
    cliente, chamadas = ctx
    arquivos = [("ferias", ("f.xlsx", ferias_xlsx())), ("colaboradores", ("c.csv", colaboradores_101()))]
    resposta = cliente.post("/RHGestor/Fortes/Ferias", files=arquivos)
    assert resposta.status_code == 200 and resposta.headers["x-linhas"] == "2"
    assert cliente.post("/RHGestor/Fortes/Ferias?relatorio=true", files=arquivos).json()["linhas"] == 2
    assert cliente.post("/RHGestor/Fortes/Ferias", files=arquivos[:1]).status_code == 422
    assert chamadas == []


def test_dependentes_e_ferias_em_xls_dao_o_mesmo_que_xlsx():
    assert fortes.ler_dependentes(para_xls(dependentes()), "d.xls") == fortes.ler_dependentes(dependentes(), "d.xlsx")
    assert fortes.ler_ferias(para_xls(ferias_xlsx()), "f.xls") == fortes.ler_ferias(ferias_xlsx(), "f.xlsx")
    # o .xls do Fortes traz o direito e o saldo na mesma linha do código
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(ferias_xlsx()))
    ws = wb.active
    linhas = [list(r) for r in ws.iter_rows(values_only=True)]
    for i, linha in enumerate(linhas):
        if linha[0] and re.fullmatch(r"\d{6}", str(linha[0])):
            linha[6], linha[10] = linhas[i + 1][6], linhas[i + 1][10]
    uma_linha = Workbook()
    for linha in linhas:
        if any(v for v in linha) and not (linha[0] is None and linha[6] == "30,0" and not linha[2]):
            uma_linha.active.append(linha)
    saida = io.BytesIO()
    uma_linha.save(saida)
    assert fortes.ler_ferias(para_xls(saida.getvalue()), "f.xls") == fortes.ler_ferias(ferias_xlsx(), "f.xlsx")
    saida, rel = fortes.montar_ferias([("f.xls", para_xls(ferias_xlsx()))], colaboradores_101())
    assert rel["linhas"] == 2
    with pytest.raises(fortes.ErroFortes, match="xls ou .xlsx"):
        fortes.ler_ferias(b"\xd0\xcf\x11\xe0quebrado", "f.xls")
