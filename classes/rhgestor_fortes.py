"""Monta o layout 101 (colaboradores) da Sólides a partir de exportações do Fortes AC.

Entradas, uma por empresa:

* "Listagem de Empregados" exportada pelo botão **Exportar** (CSV ``;``, cp1252,
  primeira linha com o título). O nome do arquivo termina no código da empresa
  no Fortes, ex.: ``Listagem de Empregados - 0065.csv``.
* "Listagem de Dependentes" salva em **.xls** ou **.xlsx** (opcional), para os campos dos filhos.

Módulo puro (sem FastAPI, rede ou banco). A saída é um CSV UTF-8 com o
cabeçalho oficial; códigos, acentos e salários são ajustados em seguida por
``rhgestor_csv.converter_colaboradores``.
"""
import csv
import io
import re
import zipfile
from datetime import date, datetime
from typing import Optional

import xlrd
from openpyxl import load_workbook

from classes import rhgestor_csv as csvlib
from classes.rhgestor_layouts import COLABORADORES, FERIAS

# código no Fortes -> (nome, raiz do CNPJ, apelido), como na carga aceita pela Sólides
EMPRESAS = {
    "0065": ("APOLO SERVICOS EMPRESARIAIS EIRELI", "12531337", "APOLO"),
    "0067": ("CHOCOSUL DISTRIBUIDORA LTDA", "02028263", "CHOCOSUL"),
    "0068": ("FOCO OPERACIONAL E SERVIÇOS EIRELI - EPP", "19156855", "FOCO"),
    "0070": ("MASTTER DISTRIBUIDORA LTDA", "08051725", "MASTTER DISTRIB"),
    "0071": ("ASTORIA LOGISTICA E TRANSPORTE LTDA", "29303659", "TRANSLOGO"),
    "0103": ("ASTORIA AGRO LTDA", "44342464", "ASTORIA AGRO"),
}

COLUNAS_OBRIGATORIAS = ("CODIGO", "NOME", "CPF", "SEXO", "ADMISSAODATA", "CAR_CODIGO", "LOT_CODIGO", "VALOR")

# campo do layout 101 -> coluna do Fortes copiada sem transformação
DIRETOS = {
    "CODIGO": "CODIGO", "NOME": "NOME", "BAIRRO": "BAIRRO", "CIDADE": "MUNICIPIOEPG",
    "ESTADO": "MUN_UFD_SIGLA", "CEP": "CEP", "NASCIMENTO": "DTNASCIMENTO", "CPF": "CPF",
    "RG": "IDENTIDADENUMERO", "TITULO_ELEITOR": "TITULO", "HABILITACAO": "HABILITACAONUMERO",
    "TIPO_HABILITACAO": "HABILITACAOCATEGORIA", "ADMISSAO": "ADMISSAODATA", "DESLIGAMENTO": "DTRESCISAO",
    "COD_CARGO_ATUAL": "CAR_CODIGO", "NOME_CARGO_ATUAL": "CARGO", "COD_DPTO_ATUAL": "LOT_CODIGO",
    "NOME_DPTO_ATUAL": "LOT_NOME", "EMAIL": "EMAIL", "SEXO": "SEXO", "QT_FILHOS": "DEPFILHOENTEADO",
    "NOME_MAE": "MAENOME", "NOME_PAI": "PAINOME", "SALARIO_NOMINAL": "VALOR",
    "COD_DEPARTAMENTO": "LOT_CODIGO", "NOME_DEPARTAMENTO": "LOT_NOME", "COD_CARGO": "CAR_CODIGO",
    "NOME_CARGO": "CARGO", "COD_DESLIGAMENTO": "Tipo_Rescisao_Codigo",
    "CAUSA_DEMISSAO": "Tipo_Rescisao_Descricao", "PIS": "PIS", "DATA_EXPEDICAO_CTPS": "CTPSDTEXPEDICAO",
    "UF_EXPEDIDOR_CTPS": "UFD_SIGLA_CTPS", "DATA_EXPEDICAO_RG": "IDENTIDADEDTEXPEDICAO",
    "UF_EXPEDIDOR_RG": "MUN_UFD_SIGLA_IDENTORGAOEXPED", "RESERVISTA": "CMNUMERO",
    "CARTEIRA_HABILITACAO": "HABILITACAONUMERO", "EXPEDICAO_CARTEIRA_HABILITACAO": "HABILITACAOEMISSAO",
    "UF_EXPEDIDOR_HABILITACAO": "HABILITACAOUF", "VALIDADE_CNH": "HABILITACAOVENCIMENTO",
    "ESCALA_COLABORADOR": "JORNADA_NOME", "DESCRICAO_RACA": "RACACOR", "NACIONALIDADE": "NACIONALIDADE",
    "EMAIL_PESSOAL": "EMAILALTERNATIVO", "COD_BANCO": "NUMERO_BANCO", "AGENCIA": "AGE_NUMERO",
    "CONTA": "CONTACORRENTENUMERO", "MAT_ESOCIAL": "MATRICULAESOCIAL", "NOME_SOCIAL": "NOMESOCIAL",
    "ADM_TRANSFERENCIA": "DTTRANSFERENCIA", "COD_SINDICATO": "SIN_CODIGO", "NOME_SINDICATO": "SIN_NOME",
    "NOME_CONJUGE": "CONJUGENOME", "NUM_RESERVISTA": "CMNUMERO", "ZONA_TIT_ELEITOR": "ZONA",
    "SEC_TIT_ELEITOR": "SECAO", "NOME_PAIS": "PAISNASCIMENTO_NOME",
}

# grau de instrução (texto do Fortes, começo em minúsculas) -> (código, descrição enviada)
ESCOLARIDADE = [
    ("analfabeto", "1", "Analfabeto"),
    ("até o 5", "2", "Até o 5º ano incompleto do Ensino Fundamental"),
    ("5º ano completo", "3", None),
    ("do 6", "4", "Do 6º ao 9º ano do Ensino Fundamental incompleto"),
    ("ensino fundamental completo", "5", None),
    ("ensino médio incompleto", "6", None),
    ("ensino médio completo", "7", None),
    ("educação superior incompleta", "8", None),
    ("educação superior completa", "9", None),
    ("pós-graduação", "10", None),
]

MOTIVO_ADMISSAO = {"1º emprego": "10", "reemprego": "20", "reintegração": "35",
                   "transferência sem ônus": "40", "estágio": "00"}

RE_CPF_RELATORIO = re.compile(r"^\d{3}\.\d{3}\.\d{3}-\d{2}$")
RE_DATA = re.compile(r"^\d{2}/\d{2}/\d{4}$")
RE_IDADE = re.compile(r"^(\d+)\s*a(\s+\d+\s*m)?$")
RE_INICIO_REGISTRO = re.compile(r"^\d{6};")


class ErroFortes(Exception):
    """Entrada que não pode ser convertida; a mensagem não contém dados pessoais."""


def _digitos(valor: str) -> str:
    return re.sub(r"\D", "", valor or "")


def codigo_da_empresa(nome_arquivo: str) -> str:
    achado = re.search(r"(\d{4})\D*\.csv$", nome_arquivo, re.IGNORECASE)
    if not achado or achado.group(1) not in EMPRESAS:
        raise ErroFortes(
            f"'{nome_arquivo}': o nome precisa terminar no código de uma empresa conhecida "
            f"({', '.join(sorted(EMPRESAS))})."
        )
    return achado.group(1)


# ---------------------------------------------------------------- leitura

def ler_empregados(conteudo: bytes, nome_arquivo: str) -> list:
    """Lê a exportação e devolve um dict por empregado (coluna do Fortes -> valor).

    Textos do Fortes podem conter quebras de linha sem aspas: um registro novo só
    começa em uma linha iniciada pelo código de 6 dígitos.
    """
    linhas = re.split(r"\r?\n", conteudo.decode("cp1252", errors="replace"))
    if len(linhas) < 2 or not linhas[1].startswith("CODIGO;"):
        raise ErroFortes(f"'{nome_arquivo}': não parece a exportação 'Listagem de Empregados' (cabeçalho ausente).")
    colunas = linhas[1].split(";")
    faltam = [c for c in COLUNAS_OBRIGATORIAS if c not in colunas]
    if faltam:
        raise ErroFortes(f"'{nome_arquivo}': exporte com todas as colunas marcadas; faltam {', '.join(faltam)}.")

    registros: list = []
    for linha in linhas[2:]:
        if RE_INICIO_REGISTRO.match(linha):
            registros.append(linha)
        elif registros and linha.strip():
            registros[-1] += " " + linha

    # empregados ativos não trazem as colunas finais de rescisão
    minimo = colunas.index("EPG_CODIGO") if "EPG_CODIGO" in colunas else len(colunas)
    saida = []
    for numero, registro in enumerate(registros, start=1):
        campos = registro.split(";")
        if not minimo <= len(campos) <= len(colunas):
            raise ErroFortes(
                f"'{nome_arquivo}': registro {numero} com {len(campos)} campos (esperado de {minimo} a "
                f"{len(colunas)}); há ';' dentro de algum texto?"
            )
        saida.append({c: (campos[i].strip() if i < len(campos) else "") for i, c in enumerate(colunas)})
    return saida


def _texto_xls(celula, datemode: int) -> str:
    """Valor de uma célula .xls como o .xlsx do Fortes traz: tudo texto, datas dd/mm/aaaa."""
    if celula.ctype == xlrd.XL_CELL_DATE:
        return xlrd.xldate.xldate_as_datetime(celula.value, datemode).strftime("%d/%m/%Y")
    if celula.ctype == xlrd.XL_CELL_NUMBER:
        numero = celula.value
        return str(int(numero)) if numero == int(numero) else str(numero).replace(".", ",")
    return str(celula.value).strip()


def _ler_planilha(conteudo: bytes, nome_arquivo: str) -> list:
    """Abas de um relatório do Fortes salvo em .xls ou .xlsx, como listas de linhas de texto.

    Células vazias viram "" e mantêm a posição das colunas, que é a mesma nos dois formatos.
    """
    try:
        if conteudo[:4] == b"\xd0\xcf\x11\xe0":  # .xls (formato antigo do Excel)
            livro = xlrd.open_workbook(file_contents=conteudo, logfile=io.StringIO())
            return [[[_texto_xls(c, livro.datemode) for c in aba.row(i)] for i in range(aba.nrows)]
                    for aba in livro.sheets()]
        livro = load_workbook(io.BytesIO(conteudo), read_only=True, data_only=True)
        return [[["" if v is None else str(v).strip() for v in linha] for linha in aba.iter_rows(values_only=True)]
                for aba in livro.worksheets]
    except (zipfile.BadZipFile, xlrd.XLRDError, KeyError, ValueError, OSError):
        raise ErroFortes(f"'{nome_arquivo}': não é uma planilha .xls ou .xlsx válida.")


def ler_dependentes(conteudo: bytes, nome_arquivo: str) -> tuple:
    """Lê a 'Listagem de Dependentes' (.xls ou .xlsx). Devolve (empresa, {código: [filhos]})."""
    linhas = [[v for v in linha if v] for aba in _ler_planilha(conteudo, nome_arquivo) for linha in aba]

    if not any(l and l[0] == "Listagem de Dependentes" for l in linhas):
        raise ErroFortes(f"'{nome_arquivo}': não é o relatório 'Listagem de Dependentes'.")
    cnpjs = {_digitos(v.split("CNPJ:")[1])[:8] for l in linhas for v in l if "CNPJ:" in v}
    empresas = [cod for cod, (_, raiz, _) in EMPRESAS.items() if raiz in cnpjs]
    if len(empresas) != 1:
        raise ErroFortes(f"'{nome_arquivo}': não identifiquei a empresa pelo CNPJ do relatório.")

    filhos: dict = {}
    empregado = None
    for linha in linhas:
        if not linha:
            continue
        if re.fullmatch(r"\d{6}(\s.*)?", linha[0]):
            empregado = linha[0][:6]
            continue
        sexo = next((i for i, v in enumerate(linha) if v in ("M", "F")), None)
        if empregado is None or sexo is None or sexo == 0:
            continue
        nascimento = next((v for v in linha[sexo + 1:] if RE_DATA.match(v)), "")
        idade = next((m.group(1) for m in map(RE_IDADE.match, linha[sexo + 1:]) if m), "")
        if not nascimento or not any(v.lower().startswith("filho") for v in linha[sexo + 1:]):
            continue  # cônjuge e demais dependentes não entram nos campos de filhos
        cpf = next((_digitos(v) for v in linha[:sexo] if RE_CPF_RELATORIO.match(v)), "")
        filhos.setdefault(empregado, []).append({
            "nome": linha[0],
            "cpf": "" if not cpf.strip("0") else cpf,
            "sexo": linha[sexo],
            "nascimento": nascimento,
            "idade": idade,
        })
    return empresas[0], filhos


# ---------------------------------------------------------------- regras

def _juntar(separador: str, *partes: str) -> str:
    return separador.join(p for p in partes if p)


def _telefone(ddd: str, numero: str) -> str:
    if not numero:
        return ""
    return f"({ddd}) {numero}" if ddd else numero


def _estado_civil(valor: str) -> str:
    v = valor.lower()
    for prefixo, saida in (("casad", "Casado"), ("solteir", "Solteiro"), ("divorciad", "Divorciado"),
                           ("viúv", "Viúvo"), ("separad", "Separado"), ("união", "União estável")):
        if v.startswith(prefixo):
            return saida
    return valor


def _escolaridade(valor: str) -> tuple:
    v = valor.lower()
    for prefixo, codigo, descricao in ESCOLARIDADE:
        if v.startswith(prefixo):
            return codigo, descricao or valor
    return "", valor


def _tipo_conta(tipo: str, conta: str) -> str:
    if "sal" in tipo.lower():
        return "Salário"
    return "Corrente" if tipo or conta else ""


def montar_linha(f: dict, empresa: str, filhos: Optional[list], separador: str, ano_nascimento: bool,
                 horarios: dict, pendencia) -> dict:
    """Monta a linha do layout 101 de um empregado. `pendencia(codigo)` registra um aviso."""
    nome_empresa, cnpj, apelido = EMPRESAS[empresa]
    linha = {campo: "" for campo in COLABORADORES}
    linha.update({campo: f.get(coluna, "") for campo, coluna in DIRETOS.items()})

    codigo_escolar, descricao_escolar = _escolaridade(f.get("GRAUINSTRUCAO", ""))
    motivo = f.get("ADMISSAOTIPO", "")
    categoria = f.get("CATEGORIA", "").lower()
    deficiencia = f.get("DEFICIENTEFISICO", "").lower()
    afastamento = f.get("MOTIVOAFASTAMENTO", "").lower()
    horas = f.get("HORASMES", "").split(",")[0]
    sangue = f.get("TIPOSANGUINEO", "")

    linha.update(
        ENDERECO=_juntar(" - ", _juntar(", ", f.get("ENDLOGRADOURO", ""), f.get("ENDNUMERO", "")), f.get("ENDCOMPLEMENTO", "")),
        CTPS=_juntar("/", f.get("CTPSNUMERO", ""), f.get("CTPSSERIE", "")),
        FONE_RESIDENCIAL=_telefone(f.get("DDD", ""), f.get("FONE", "")),
        CELULAR=_telefone(f.get("DDD", ""), f.get("CELULAR", "")),
        ESTADO_CIVIL=_estado_civil(f.get("ESTADOCIVIL", "")),
        TP_SANGUE=sangue + f.get("FATORRH", "") if sangue else "",
        COD_EMPRESA=str(int(empresa)),
        NOME_EMPRESA=nome_empresa,
        CNPJ=cnpj,
        APELIDO_FILIAL=apelido,
        PCD="N" if deficiencia in ("", "sem deficiência") else "S",
        NATURALIDADE=_juntar("/", f.get("MUNICIPIONAT", ""), f.get("MUN_UFD_SIGLA_NATURALIDADE", "")),
        MENOR_APRENDIZ="S" if categoria == "aprendiz" else "N",
        COTA_APRENDIZ="S" if categoria == "aprendiz" else "N",
        QTDE_HORAS_MES=horas,
        COD_HORARIO_TRABALHO=_horario(horarios, str(int(empresa)), f.get("JORNADA_NOME", "")),
        MOTIVO_ADMISSAO=MOTIVO_ADMISSAO.get(motivo.lower(), ""),
        REGIME_CONTRATACAO="Celetista",
        COD_ESCOLARIDADE=codigo_escolar,
        DESCRICAO_ESCOLARIDADE=descricao_escolar,
        CBO_CARGO=f.get("CBO2009", "") or f.get("CBO", ""),
        TIPO_CONTA=_tipo_conta(f.get("CONTASALARIO", ""), f.get("CONTACORRENTENUMERO", "")),
        AFASTADO="S" if afastamento and not afastamento.startswith("férias") else "N",
        OPT_VAL_TRANSPORTE=f.get("VALETRANSPORTE", "").upper()[:1],
    )

    if motivo and not linha["MOTIVO_ADMISSAO"]:
        pendencia("motivo_admissao_desconhecido")
    if f.get("GRAUINSTRUCAO") and not codigo_escolar:
        pendencia("escolaridade_desconhecida")
    if linha["ESCALA_COLABORADOR"] and not linha["COD_HORARIO_TRABALHO"]:
        pendencia("sem_codigo_de_horario")
    if linha["NACIONALIDADE"] and not linha["NOME_PAIS"]:
        pendencia("sem_pais")
    if categoria not in ("empregado", "aprendiz"):
        pendencia("categoria_diferente_de_empregado")

    if filhos is not None:
        if _digitos(linha["QT_FILHOS"]).lstrip("0") != str(len(filhos)).lstrip("0"):
            pendencia("quantidade_de_filhos_divergente")
        if any(not x["cpf"] for x in filhos):
            pendencia("filho_sem_cpf")
        if filhos:
            nascimentos = [x["nascimento"][-4:] if ano_nascimento else x["nascimento"] for x in filhos]
            linha.update(
                NOME_FILHOS=separador.join(x["nome"].replace(separador, " ") for x in filhos),
                IDA_FILHOS=separador.join(x["idade"] for x in filhos),
                NAS_FILHOS=separador.join(nascimentos),
                CPF_FILHOS=separador.join(x["cpf"] for x in filhos),
                SEXO_FILHOS=separador.join(x["sexo"] for x in filhos),
            )
    return linha


def _chave_jornada(nome: str) -> str:
    return re.sub(r"[^a-z0-9]", "", csvlib.remover_acentos(nome).lower())


def _horario(horarios: dict, empresa: str, jornada: str) -> str:
    chave = _chave_jornada(jornada)
    return horarios.get((empresa, chave)) or horarios.get(("", chave), "")


def horarios_da_referencia(conteudo: bytes) -> dict:
    """Aprende (empresa, jornada) -> COD_HORARIO_TRABALHO de um layout 101 já aceito.

    O código não vem na exportação do Fortes. A chave com empresa vazia vale para
    empresas sem a jornada; quando há mais de um código, fica o mais usado.
    """
    try:
        texto, _ = csvlib.decodificar(conteudo)
    except UnicodeDecodeError:
        raise ErroFortes("O arquivo de referência não é UTF-8.")
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=";", quoting=csv.QUOTE_NONE)
    cabecalho = next(leitor, [])
    if cabecalho != COLABORADORES:
        raise ErroFortes("O arquivo de referência não tem o cabeçalho do layout 101.")
    i_empresa, i_escala, i_codigo = (
        cabecalho.index(c) for c in ("COD_EMPRESA", "ESCALA_COLABORADOR", "COD_HORARIO_TRABALHO")
    )
    contagem: dict = {}
    for campos in leitor:
        if len(campos) == len(cabecalho) and campos[i_escala] and campos[i_codigo]:
            jornada = _chave_jornada(campos[i_escala])
            for chave in ((campos[i_empresa], jornada), ("", jornada)):
                usos = contagem.setdefault(chave, {})
                usos[campos[i_codigo]] = usos.get(campos[i_codigo], 0) + 1
    return {chave: max(usos, key=usos.get) for chave, usos in contagem.items()}


# ---------------------------------------------------------------- montagem

def montar_colaboradores(empregados: list, dependentes: Optional[list] = None, referencia: Optional[bytes] = None,
                         separador_filhos: str = "|", ano_nascimento_filhos: bool = False) -> tuple:
    """Gera o layout 101 completo.

    `empregados` e `dependentes` são listas de (nome_do_arquivo, bytes).
    Devolve (csv_convertido, relatorio). Levanta ErroFortes.

    Os filhos são separados por '|', como a Sólides confirmou (chamado #2863869,
    02/12/2026). A data de nascimento segue completa, apesar de o manual citar o ano.
    """
    if not empregados:
        raise ErroFortes("Envie ao menos uma exportação de empregados.")
    horarios = horarios_da_referencia(referencia) if referencia else {}

    filhos_por_empresa: dict = {}
    for nome, conteudo in dependentes or []:
        empresa, filhos = ler_dependentes(conteudo, nome)
        if empresa in filhos_por_empresa:
            raise ErroFortes(f"Dois arquivos de dependentes para a empresa {empresa}.")
        filhos_por_empresa[empresa] = filhos

    linhas: list = []
    pendencias: dict = {}
    por_empresa: dict = {}
    cpfs: dict = {}
    for nome, conteudo in empregados:
        empresa = codigo_da_empresa(nome)
        if empresa in por_empresa:
            raise ErroFortes(f"Dois arquivos de empregados para a empresa {empresa}.")
        registros = ler_empregados(conteudo, nome)
        com_dependentes = empresa in filhos_por_empresa
        por_empresa[empresa] = {"empregados": len(registros), "com_dados_de_filhos": com_dependentes,
                                "filhos": sum(map(len, filhos_por_empresa.get(empresa, {}).values()))}
        for f in registros:
            codigo = f["CODIGO"]

            def pendencia(tipo, codigo=codigo, empresa=empresa):
                pendencias.setdefault(tipo, []).append(f"{empresa}/{codigo}")

            filhos = filhos_por_empresa[empresa].get(codigo, []) if com_dependentes else None
            if not com_dependentes and _digitos(f.get("DEPFILHOENTEADO", "")).strip("0"):
                pendencia("tem_filhos_mas_sem_arquivo_de_dependentes")
            cpf = _digitos(f["CPF"])
            if cpf in cpfs:
                pendencia("cpf_repetido")
            cpfs[cpf] = True
            linhas.append(montar_linha(f, empresa, filhos, separador_filhos, ano_nascimento_filhos,
                                       horarios, pendencia))

    sobrando = sorted(set(filhos_por_empresa) - set(por_empresa))
    if sobrando:
        raise ErroFortes(f"Há dependentes sem a exportação de empregados da(s) empresa(s) {', '.join(sobrando)}.")

    def limpar(valor: str) -> str:
        return re.sub(r"[;\r\n]+", " ", valor).strip()

    texto = "".join(
        ";".join(valores) + "\r\n"
        for valores in [COLABORADORES] + [[limpar(l[c]) for c in COLABORADORES] for l in linhas]
    )
    try:
        resultado, _ = csvlib.converter_colaboradores(texto.encode("utf-8"))
    except csvlib.ErroConversao as exc:
        resumo = "; ".join(f"linha {p.get('linha')} {p.get('campo')}: {p['mensagem']}" for p in exc.problemas[:10])
        raise ErroFortes(f"Não foi possível ajustar códigos/salários: {resumo}")

    relatorio = {
        "linhas": len(linhas),
        "empresas": por_empresa,
        "empresas_sem_arquivo": sorted(set(EMPRESAS) - set(por_empresa)),
        "desligados": sum(bool(l["DESLIGAMENTO"]) for l in linhas),
        "pendencias": {t: {"total": len(v), "empresa_codigo": v[:100]} for t, v in sorted(pendencias.items())},
    }
    return resultado, relatorio


# ---------------------------------------------------------------- férias (layout 202)

RE_PERIODO = re.compile(r"^(\d{2}/\d{2}/\d{4})\s*a\s*(\d{2}/\d{2}/\d{4})$")
RE_CNPJ_RAIZ = re.compile(r"CNPJ:\s*(\d{2})\.(\d{3})\.(\d{3})/")
RE_REFERENCIA = re.compile(r"Per.odo:\s*\d{2}/\d{2}/\d{4}\s*a\s*(\d{2}/\d{2}/\d{4})")


def _data(valor: str) -> date:
    return datetime.strptime(valor, "%d/%m/%Y").date()


def _numero(valor: str) -> Optional[float]:
    try:
        return float(str(valor).strip().replace(".", "").replace(",", "."))
    except ValueError:
        return None


def ler_ferias(conteudo: bytes, nome_arquivo: str) -> tuple:
    """Lê o relatório 'Férias Previstas' (Relatórios > Férias > Previsão) salvo em .xls ou .xlsx.

    No .xlsx cada empregado ocupa duas linhas: na primeira ficam código, cargo, período,
    dias de direito até a referência e prazo; na segunda, o direito e o que resta.
    No .xls tudo vem numa linha só, nas mesmas colunas.
    Devolve (código da empresa, data de referência, lista de registros).
    """
    empresa = referencia = None
    registros: list = []
    atual = None
    for linha in _ler_planilha(conteudo, nome_arquivo)[0]:
        c = linha + [""] * 17
        texto = " ".join(x for x in c if x)
        if empresa is None and (achado := RE_CNPJ_RAIZ.search(texto)):
            raiz = "".join(achado.groups())
            empresa = next((cod for cod, (_, cnpj, _) in EMPRESAS.items() if cnpj == raiz), None)
            if empresa is None:
                raise ErroFortes(f"'{nome_arquivo}': CNPJ de empresa desconhecida.")
        if referencia is None and (achado := RE_REFERENCIA.search(texto)):
            referencia = _data(achado.group(1))
        if re.fullmatch(r"\d{6}", c[0]):
            periodo = RE_PERIODO.match(c[4])
            if not periodo:
                raise ErroFortes(f"'{nome_arquivo}': período aquisitivo ilegível no empregado {c[0]}.")
            atual = {"CODIGO": c[0], "inicio": periodo.group(1), "fim": periodo.group(2), "limite": c[12],
                     "acumulado": _numero(c[8]), "direito": None, "restam": None}
            if not RE_DATA.match(atual["limite"]):
                raise ErroFortes(f"'{nome_arquivo}': data limite ilegível no empregado {c[0]}.")
            registros.append(atual)
            if c[10]:  # no .xls o direito e o saldo vêm na mesma linha do código
                atual["direito"], atual["restam"] = _numero(c[6]), _numero(c[10])
        elif atual is not None and atual["restam"] is None and c[10]:
            atual["direito"], atual["restam"] = _numero(c[6]), _numero(c[10])
    if empresa is None or referencia is None:
        raise ErroFortes(f"'{nome_arquivo}': não parece o relatório 'Férias Previstas' (sem empresa ou referência).")
    if not registros or any(r["restam"] is None for r in registros):
        raise ErroFortes(f"'{nome_arquivo}': registros incompletos (sem o direito e o saldo de algum empregado).")
    return empresa, referencia, registros


def montar_ferias(ferias: list, colaboradores: bytes, incluir_em_andamento: bool = True) -> tuple:
    """Gera o layout 202 (férias) com os períodos em aberto do Fortes.

    `ferias`: lista de (nome, bytes .xls ou .xlsx), um por empresa. `colaboradores`: layout 101
    já gerado, de onde vêm código, nome, setor e função (têm de ser os mesmos).
    QTDE_DIAS é o saldo a gozar ("Restam"); períodos sem saldo não entram.
    Devolve (csv, relatorio). Levanta ErroFortes.
    """
    if not ferias:
        raise ErroFortes("Envie ao menos um relatório 'Férias Previstas'.")
    try:
        texto, _ = csvlib.decodificar(colaboradores)
    except UnicodeDecodeError:
        raise ErroFortes("O arquivo de colaboradores não é UTF-8.")
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=";", quoting=csv.QUOTE_NONE)
    cabecalho = next(leitor, [])
    if cabecalho != COLABORADORES:
        raise ErroFortes("O arquivo de colaboradores não tem o cabeçalho do layout 101.")
    pos = {c: i for i, c in enumerate(cabecalho)}
    pessoas: dict = {}
    for campos in leitor:
        if len(campos) == len(cabecalho):
            pessoas[(campos[pos["COD_EMPRESA"]], campos[pos["CODIGO"]][3:].lstrip("0"))] = campos

    saida: list = []
    por_empresa: dict = {}
    pendencias: dict = {}
    contagem = {"sem_saldo": 0, "em_andamento_fora": 0, "vencidos": 0, "em_andamento": 0}
    for nome, conteudo in ferias:
        empresa, referencia, registros = ler_ferias(conteudo, nome)
        if empresa in por_empresa:
            raise ErroFortes(f"Dois relatórios de férias para a empresa {empresa}.")
        por_empresa[empresa] = {"periodos": len(registros), "referencia": referencia.strftime("%d/%m/%Y")}
        numero_empresa = str(int(empresa))
        for r in registros:
            marca = f"{empresa}/{r['CODIGO']}"
            pessoa = pessoas.get((numero_empresa, r["CODIGO"].lstrip("0")))
            if pessoa is None:
                pendencias.setdefault("colaborador_fora_do_layout_101", []).append(marca)
                continue
            if not r["restam"]:
                contagem["sem_saldo"] += 1
                continue
            em_andamento = _data(r["fim"]) > referencia
            if em_andamento and not incluir_em_andamento:
                contagem["em_andamento_fora"] += 1
                continue
            if _data(r["limite"]) < referencia:
                contagem["vencidos"] += 1
                pendencias.setdefault("periodo_vencido", []).append(marca)
            contagem["em_andamento"] += em_andamento
            if r["restam"] != int(r["restam"]):
                pendencias.setdefault("saldo_nao_inteiro", []).append(marca)
            saida.append({
                "CODIGO_EMPRESA": numero_empresa,
                "NOME_EMPRESA": pessoa[pos["NOME_EMPRESA"]],
                "CODIGO_COLABORADOR": pessoa[pos["CODIGO"]],
                "NOME_COLABORADOR": pessoa[pos["NOME"]],
                "SETOR": pessoa[pos["NOME_SETOR"]] or pessoa[pos["NOME_DEPARTAMENTO"]],
                "FUNCAO": pessoa[pos["NOME_CARGO"]],
                "SEQUENCIA": r["inicio"][-4:],
                "PERIODO_INICIAL": r["inicio"],
                "PERIODO_FINAL": r["fim"],
                "QTDE_DIAS": str(int(r["restam"])),
                "PRAZO_DE_GOZO": r["limite"],
            })

    def limpar(valor: str) -> str:
        return re.sub(r"[;\r\n]+", " ", valor).strip()

    texto = "".join(
        ";".join(valores) + "\r\n"
        for valores in [FERIAS] + [[limpar(l.get(c, "")) for c in FERIAS] for l in saida]
    )
    relatorio = {
        "linhas": len(saida),
        "empresas": por_empresa,
        "empresas_sem_arquivo": sorted(set(EMPRESAS) - set(por_empresa)),
        "sem_saldo_ignorados": contagem["sem_saldo"],
        "periodos_em_andamento": contagem["em_andamento"],
        "em_andamento_fora_do_arquivo": contagem["em_andamento_fora"],
        "pendencias": {t: {"total": len(v), "empresa_codigo": v[:100]} for t, v in sorted(pendencias.items())},
    }
    return texto.encode("utf-8"), relatorio
