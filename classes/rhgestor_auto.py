"""Preparo automático dos arquivos que a contabilidade entrega em /Solides/api/fileimport.

Funções puras (sem banco): reconhecem cada arquivo, juntam os de um mesmo lote e montam um
arquivo por layout da Sólides, já convertido e validado.

Formatos reconhecidos:

* **layout da Sólides** (101, 202, 303, 404), pelo cabeçalho. Vários arquivos do mesmo layout
  (ex.: um por empresa) viram um só. No 101 com códigos ainda sem o prefixo da empresa
  (como a contabilidade exportava), aplica a mesma conversão do ``Importar?converter=true``.
* **relatórios do Fortes**: Listagem de Empregados (.csv, nome terminando no código da empresa),
  Listagem de Dependentes e Férias Previstas (.xls/.xlsx). Geram 101 e 202 como na Central.

O resto fica como "não reconhecido", para ajustarmos quando aparecer.
"""
import hashlib
from typing import Optional

from classes import rhgestor_csv as csvlib
from classes import rhgestor_fortes as fortes
from classes import rhgestor_layouts as hdr

CABECALHOS = {
    tuple(hdr.COLABORADORES): "colaboradores",
    tuple(hdr.FERIAS): "ferias",
    tuple(hdr.ATESTADOS): "atestados",
    tuple(hdr.FINANCEIRO): "financeiro",
}
# Erros da validação que impedem o envio. TAMANHO fica de fora: a Sólides aceitou cargas com ele.
ERROS_QUE_BLOQUEIAM = {"ENCODING", "VAZIO", "SEPARADOR", "CABECALHO", "COLUNAS", "CODIGO", "CODIGO_DUPLICADO", "DATA", "SEXO"}
# Pendências dos geradores do Fortes que impedem o envio (as demais são avisos para o RH).
PENDENCIAS_QUE_BLOQUEIAM = {"cpf_repetido", "colaborador_fora_do_layout_101"}
ORDEM = ["colaboradores", "ferias", "atestados", "financeiro"]


def _texto(conteudo: bytes) -> str:
    try:
        return conteudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        return conteudo.decode("cp1252", errors="replace")


def classificar(nome: str, conteudo: bytes) -> dict:
    """Diz o que é o arquivo: {"tipo", "layout", "empresa", "mensagem"}.

    ``tipo``: solides | fortes_empregados | fortes_dependentes | fortes_ferias | desconhecido.
    """
    if conteudo[:4] == b"\xd0\xcf\x11\xe0" or conteudo[:2] == b"PK":  # planilha .xls / .xlsx
        for tipo, leitor in (("fortes_dependentes", fortes.ler_dependentes), ("fortes_ferias", fortes.ler_ferias)):
            try:
                empresa = leitor(conteudo, nome)[0]
                layout = "colaboradores" if tipo == "fortes_dependentes" else "ferias"
                return {"tipo": tipo, "layout": layout, "empresa": empresa, "mensagem": None}
            except Exception:  # noqa: BLE001 - qualquer falha só quer dizer "não é este relatório"
                continue
        return {"tipo": "desconhecido", "layout": None, "empresa": None,
                "mensagem": "Planilha que não é Listagem de Dependentes nem Férias Previstas do Fortes."}

    linhas = _texto(conteudo).splitlines()
    primeira = linhas[0].strip().split(";") if linhas else []
    layout = CABECALHOS.get(tuple(c.strip() for c in primeira))
    if layout:
        return {"tipo": "solides", "layout": layout, "empresa": None, "mensagem": None}
    if len(linhas) > 1 and linhas[1].startswith("CODIGO;"):
        try:
            empresa = fortes.codigo_da_empresa(nome)
            return {"tipo": "fortes_empregados", "layout": "colaboradores", "empresa": empresa, "mensagem": None}
        except fortes.ErroFortes as exc:
            return {"tipo": "desconhecido", "layout": None, "empresa": None,
                    "mensagem": f"Parece a Listagem de Empregados do Fortes, mas {exc}"}
    return {"tipo": "desconhecido", "layout": None, "empresa": None,
            "mensagem": "Cabeçalho diferente dos layouts da Sólides e dos relatórios do Fortes."}


def _juntar(layout: str, conteudos: list) -> bytes:
    """Junta arquivos do mesmo layout num só (UTF-8, ';', CRLF). No 101, o CODIGO repetido fica com a última versão."""
    cabecalho = next(list(c) for c, nome in CABECALHOS.items() if nome == layout)
    linhas: dict = {}
    sem_chave: list = []
    for conteudo in conteudos:
        texto = _texto(conteudo)
        partes = [l for l in texto.splitlines() if l.strip()]
        for linha in partes[1:]:
            if layout == "colaboradores":
                linhas[linha.split(";", 1)[0].strip()] = linha
            else:
                sem_chave.append(linha)
    corpo = list(linhas.values()) if layout == "colaboradores" else sem_chave
    return ("".join(l + "\r\n" for l in [";".join(cabecalho)] + corpo)).encode("utf-8")


def _precisa_converter(conteudo: bytes) -> bool:
    """101 com algum CODIGO de até 7 dígitos ainda não recebeu o prefixo da empresa."""
    for linha in _texto(conteudo).splitlines()[1:]:
        codigo = linha.split(";", 1)[0].strip()
        if codigo.isdigit() and len(codigo) <= 7:
            return True
    return False


def _finalizar(layout: str, origem: str, ids: list, conteudo: bytes, pendencias: Optional[dict] = None,
               extra: Optional[dict] = None) -> dict:
    validacao = csvlib.validar(layout, conteudo)
    bloqueios = {k.split(":", 1)[1]: v for k, v in validacao["resumo"].items()
                 if k.startswith("erro:") and k.split(":", 1)[1] in ERROS_QUE_BLOQUEIAM}
    pendencias = pendencias or {}
    pend_bloq = {t: v["total"] for t, v in pendencias.items() if t in PENDENCIAS_QUE_BLOQUEIAM}
    bloqueado = bool(bloqueios or pend_bloq)
    if bloqueado:
        motivos = [f"{k} ({v})" for k, v in {**bloqueios, **pend_bloq}.items()]
        mensagem = "Bloqueado: " + ", ".join(motivos) + ". Confira o resumo antes de enviar."
    else:
        avisos = [f"{t} ({v['total']})" for t, v in pendencias.items()]
        mensagem = f"Pronto para enviar: {validacao['linhas']} linhas" + (f"; avisos: {', '.join(avisos)}" if avisos else "") + "."
    resumo = {
        "validacao": {k: validacao[k] for k in ("linhas", "total_erros", "total_alertas", "resumo")},
        "pendencias": pendencias,
        **(extra or {}),
    }
    return {
        "layout": layout, "origem": origem, "recebidos": ids, "conteudo": conteudo,
        "linhas": validacao["linhas"], "sha256": hashlib.sha256(conteudo).hexdigest(),
        "situacao": "bloqueado" if bloqueado else "pronto", "mensagem": mensagem, "resumo": resumo,
    }


def _falha(layout: str, origem: str, ids: list, mensagem: str) -> dict:
    return {"layout": layout, "origem": origem, "recebidos": ids, "conteudo": None, "linhas": None, "sha256": None,
            "situacao": "bloqueado", "mensagem": mensagem, "resumo": None}


def preparar(arquivos: list, base_101: Optional[bytes] = None) -> list:
    """Monta um arquivo por layout a partir de um lote de recebidos.

    ``arquivos``: dicts {"id", "nome", "conteudo"} em ordem de chegada (o mais novo vence quando
    a mesma empresa vem duas vezes). ``base_101``: último layout 101 preparado, usado nas férias
    do Fortes quando o lote não traz colaboradores e como referência do código de horário.
    Devolve dicts com layout, origem, recebidos, conteudo, linhas, sha256, situacao, mensagem e resumo.
    """
    solides: dict = {}
    emp: dict = {}
    dep: dict = {}
    fer: dict = {}
    resultados: list = []
    for a in arquivos:
        c = classificar(a["nome"], a["conteudo"])
        a["classe"] = c
        if c["tipo"] == "solides":
            solides.setdefault(c["layout"], []).append(a)
        elif c["tipo"] == "fortes_empregados":
            emp[c["empresa"]] = a
        elif c["tipo"] == "fortes_dependentes":
            dep[c["empresa"]] = a
        elif c["tipo"] == "fortes_ferias":
            fer[c["empresa"]] = a
        else:
            resultados.append({"layout": "desconhecido", "origem": "desconhecido", "recebidos": [a["id"]],
                               "conteudo": None, "linhas": None, "sha256": None, "situacao": "nao_reconhecido",
                               "mensagem": f"'{a['nome']}': {c['mensagem']}", "resumo": None})

    col: Optional[dict] = None
    if emp or dep:
        ids = [a["id"] for a in list(emp.values()) + list(dep.values())]
        try:
            conteudo, rel = fortes.montar_colaboradores(
                [(f"empregados - {e}.csv", a["conteudo"]) for e, a in sorted(emp.items())],
                [(a["nome"], a["conteudo"]) for _, a in sorted(dep.items())],
                base_101, "|", False)
            col = _finalizar("colaboradores", "fortes", ids, conteudo, rel.get("pendencias"),
                             {"empresas": rel.get("empresas"), "empresas_sem_arquivo": rel.get("empresas_sem_arquivo")})
        except fortes.ErroFortes as exc:
            col = _falha("colaboradores", "fortes", ids, f"Não foi possível montar os colaboradores: {exc}")
        if "colaboradores" in solides:
            col["mensagem"] += " Também chegou um layout 101 pronto, que foi ignorado neste lote."
            col["recebidos"] += [a["id"] for a in solides.pop("colaboradores")]
    elif "colaboradores" in solides:
        grupo = solides.pop("colaboradores")
        ids = [a["id"] for a in grupo]
        conteudo = _juntar("colaboradores", [a["conteudo"] for a in grupo])
        extra = {"arquivos_juntados": len(grupo), "conversao_aplicada": False}
        if _precisa_converter(conteudo):
            try:
                conteudo, alteracoes = csvlib.converter_colaboradores(conteudo)
                extra.update(conversao_aplicada=True, conversao=alteracoes)
            except csvlib.ErroConversao as exc:
                col = _falha("colaboradores", "solides", ids,
                             "Conversão de CODIGO/salários não realizada: "
                             + "; ".join(p["mensagem"] for p in exc.problemas[:5]))
        if col is None:
            col = _finalizar("colaboradores", "solides", ids, conteudo, None, extra)
    if col:
        resultados.append(col)

    if fer:
        ids = [a["id"] for a in fer.values()]
        base = col["conteudo"] if col and col["situacao"] == "pronto" else base_101
        if base is None:
            resultados.append(_falha("ferias", "fortes", ids,
                                     "Férias do Fortes precisam de um layout 101 do mesmo dia, e não há nenhum preparado."))
        else:
            try:
                conteudo, rel = fortes.montar_ferias([(a["nome"], a["conteudo"]) for _, a in sorted(fer.items())], base, True)
                resultados.append(_finalizar("ferias", "fortes", ids, conteudo, rel.get("pendencias"),
                                             {"empresas": rel.get("empresas"),
                                              "101_usado": "do mesmo lote" if base is not base_101 else "último preparado"}))
            except fortes.ErroFortes as exc:
                resultados.append(_falha("ferias", "fortes", ids, f"Não foi possível montar as férias: {exc}"))

    for layout in ORDEM:
        if layout in solides:
            grupo = solides[layout]
            resultados.append(_finalizar(layout, "solides", [a["id"] for a in grupo],
                                         _juntar(layout, [a["conteudo"] for a in grupo]), None,
                                         {"arquivos_juntados": len(grupo)}))
    return resultados


def nome_do_arquivo(layout: str, quando) -> str:
    return f"{layout}_contabilidade_{quando:%Y%m%d_%H%M}.csv"

