"""Catálogo da Central de envios (/Envios).

Cada processo descreve uma rota já existente da API: a página monta o formulário a partir
daqui e chama a rota com o token do usuário. Para incluir um processo novo, basta acrescentar
uma entrada; a página não muda.

Campos de um processo:

* ``id``, ``area``, ``titulo``, ``descricao``: identificação e texto mostrado ao usuário.
* ``escopo``: permissão exigida para ver o processo (a rota continua conferindo a sua).
* ``metodo`` e ``rota``: a chamada; ``{nome}`` na rota é preenchido por um campo ``onde="path"``.
* ``campos``: lista de campos (ver ``campo``).
* ``previa`` (opcional): nome do parâmetro booleano que devolve só o resumo. A página mostra
  dois botões, "Conferir" (previa=true) e o botão principal (previa=false).
* ``confirmar`` (opcional): {"campo", "valor", "texto"}. Quando o campo tem esse valor, a página
  pede para marcar uma confirmação antes de enviar (ex.: envio à base oficial). Sem ``campo``,
  a confirmação é pedida sempre.
* ``tarefa`` (opcional): nome em ``envios.tarefas.TAREFAS``. Só processos com tarefa podem ser
  agendados, porque rodam no servidor sem ninguém na tela. ``agenda_padrao`` sugere o horário
  ({"dia_semana": 0-6, segunda=0, "hora": "HH:MM", "recorrencia"}).

Campos ``data`` aceitam ``padrao="hoje"``: a página mostra a data do dia e, num agendamento,
grava "hoje", resolvido na data de cada execução.
* ``botao``: texto do botão principal.
* ``lista`` (opcional): em vez de formulário, a página mostra a tabela devolvida pela rota (GET),
  com as ``colunas`` [(chave, rótulo)] e um botão para baixar cada item em ``baixar`` ({id} na rota),
  quando o item tem ``disponivel`` verdadeiro.
"""

TIPOS = {"arquivos", "arquivo", "opcoes", "multiplas", "booleano", "data", "numero", "texto"}


def campo(nome, rotulo, tipo, onde="query", obrigatorio=False, ajuda="", padrao=None, aceita="", opcoes=None):
    """``tipo``: arquivos (vários de uma vez), arquivo, opcoes, multiplas (várias opções marcadas;
    ``padrao`` é a lista marcada), booleano, data, numero ou texto.
    ``onde``: form (arquivos), query ou path. ``opcoes``: lista de (valor, rótulo)."""
    assert tipo in TIPOS, tipo
    return {
        "nome": nome, "rotulo": rotulo, "tipo": tipo, "onde": "form" if tipo in ("arquivos", "arquivo") else onde,
        "obrigatorio": obrigatorio, "ajuda": ajuda, "padrao": padrao, "aceita": aceita,
        "opcoes": [{"valor": v, "rotulo": r} for v, r in (opcoes or [])],
    }


FILIAIS_RISCO_ZERO = [("1", "1"), ("2", "2"), ("12", "12"), ("13", "13")]

LAYOUTS_SOLIDES = [("colaboradores", "Colaboradores (101)"), ("ferias", "Férias (202)"),
                   ("atestados", "Atestados"), ("financeiro", "Financeiro")]

PROCESSOS = [
    {
        "id": "solides-recebidos",
        "area": "Sólides (RH Gestor)",
        "titulo": "Arquivos recebidos da contabilidade",
        "descricao": "Arquivos que a contabilidade entregou pela integração (no lugar de enviar direto à Sólides). "
                     "Baixe, trate e valide aqui na Central antes de enviar.",
        "escopo": "rhgestor:importar",
        "metodo": "GET",
        "rota": "/RHGestor/Recebidos",
        "lista": {
            "baixar": "/RHGestor/Recebidos/{id}/arquivo",
            "colunas": [("id", "Protocolo"), ("recebido_em", "Recebido em"), ("layout", "Layout"),
                        ("arquivo", "Arquivo"), ("linhas", "Linhas"), ("tamanho_kb", "KB"),
                        ("usuario", "Enviado por"), ("repetido", "Repetido")],
        },
        "campos": [],
    },
    {
        "id": "solides-preparados",
        "area": "Sólides (RH Gestor)",
        "titulo": "Arquivos preparados para a Sólides",
        "descricao": "Os arquivos da contabilidade, já juntados, convertidos e validados (o sistema prepara sozinho "
                     "30 minutos depois do último recebido). Confira e envie; arquivo igual a um já enviado não sai de novo.",
        "escopo": "rhgestor:importar",
        "metodo": "GET",
        "rota": "/RHGestor/Preparados",
        "lista": {
            "baixar": "/RHGestor/Preparados/{id}/arquivo",
            "vazio": "Nenhum arquivo preparado ainda.",
            "botoes": [{"rotulo": "Preparar agora", "rota": "/RHGestor/Preparar",
                        "ajuda": "Monta os arquivos com o que já chegou, sem esperar. Nada é enviado."}],
            "acoes": [
                {"rotulo": "Enviar (teste)", "rota": "/RHGestor/Preparados/{id}/Enviar?ambiente=teste", "se": "pode_enviar"},
                {"rotulo": "Enviar (produção)", "rota": "/RHGestor/Preparados/{id}/Enviar?ambiente=producao",
                 "se": "pode_enviar", "confirmar": "Enviar o preparado {id} ({layout}, {linhas} linhas) para a PRODUÇÃO da Sólides?"},
                {"rotulo": "Descartar", "rota": "/RHGestor/Preparados/{id}/Descartar", "se": "pode_descartar",
                 "confirmar": "Descartar o preparado {id}? Ele não poderá mais ser enviado."},
            ],
            "colunas": [("id", "Nº"), ("preparado_em", "Preparado em"), ("layout", "Layout"), ("origem", "Origem"),
                        ("recebidos", "Protocolos"), ("linhas", "Linhas"), ("situacao_texto", "Situação"),
                        ("mensagem", "Detalhe"), ("envio", "Envio")],
        },
        "campos": [],
    },
    {
        "id": "solides-colaboradores",
        "area": "Sólides (RH Gestor)",
        "titulo": "Gerar colaboradores a partir do Fortes",
        "descricao": "Monta o layout 101 com as exportações do Fortes. Nada é enviado à Sólides.",
        "escopo": "rhgestor:importar",
        "metodo": "POST",
        "rota": "/RHGestor/Fortes/Colaboradores",
        "previa": "relatorio",
        "botao": "Gerar arquivo",
        "campos": [
            campo("empregados", "Listagem de Empregados", "arquivos", obrigatorio=True, aceita=".csv",
                  ajuda="Exportação (.csv) de cada empresa, pelo botão Exportar. Selecione todas de uma vez."),
            campo("dependentes", "Listagem de Dependentes", "arquivos", aceita=".xls,.xlsx",
                  ajuda="Relatório de cada empresa, salvo em .xls."),
            campo("referencia", "Layout 101 de referência", "arquivo", aceita=".csv",
                  ajuda="Carga já aceita pela Sólides, de onde vem o código de horário (colaboradores_20261124_ajustado.csv)."),
            campo("separador_filhos", "Separador entre filhos", "opcoes", padrao="|",
                  opcoes=[("|", "| (barra vertical, pedido pela Sólides)"), (",", ", (vírgula)"), (";", "; (ponto e vírgula)")]),
            campo("ano_nascimento_filhos", "Enviar só o ano de nascimento dos filhos", "booleano", padrao=False),
        ],
    },
    {
        "id": "solides-ferias",
        "area": "Sólides (RH Gestor)",
        "titulo": "Gerar férias a partir do Fortes",
        "descricao": "Monta o layout 202 com a Previsão de Férias do Fortes e o layout 101 do mesmo dia. Nada é enviado à Sólides.",
        "escopo": "rhgestor:importar",
        "metodo": "POST",
        "rota": "/RHGestor/Fortes/Ferias",
        "previa": "relatorio",
        "botao": "Gerar arquivo",
        "campos": [
            campo("ferias", "Férias Previstas", "arquivos", obrigatorio=True, aceita=".xls,.xlsx",
                  ajuda="Relatório de cada empresa, salvo em .xls. Selecione todos de uma vez."),
            campo("colaboradores", "Layout 101 gerado no mesmo dia", "arquivo", obrigatorio=True, aceita=".csv"),
            campo("incluir_em_andamento", "Incluir períodos aquisitivos em andamento", "booleano", padrao=True),
        ],
    },
    {
        "id": "solides-validar",
        "area": "Sólides (RH Gestor)",
        "titulo": "Validar arquivo",
        "descricao": "Confere o CSV antes do envio. Nada é enviado à Sólides.",
        "escopo": "rhgestor:importar",
        "metodo": "POST",
        "rota": "/RHGestor/Validar/{layout}",
        "botao": "Validar",
        "campos": [
            campo("layout", "Layout", "opcoes", onde="path", obrigatorio=True, padrao="colaboradores", opcoes=LAYOUTS_SOLIDES),
            campo("file", "Arquivo .csv", "arquivo", obrigatorio=True, aceita=".csv"),
        ],
    },
    {
        "id": "solides-enviar",
        "area": "Sólides (RH Gestor)",
        "titulo": "Enviar arquivo à Sólides",
        "descricao": "Envia o CSV à API da Sólides. Teste primeiro na base de teste.",
        "escopo": "rhgestor:importar",
        "metodo": "POST",
        "rota": "/RHGestor/Importar/{layout}",
        "botao": "Enviar",
        "confirmar": {"campo": "ambiente", "valor": "producao",
                      "texto": "Confirmo o envio à base OFICIAL da Sólides, com arquivos exportados hoje."},
        "campos": [
            campo("layout", "Layout", "opcoes", onde="path", obrigatorio=True, padrao="colaboradores", opcoes=LAYOUTS_SOLIDES),
            campo("ambiente", "Base", "opcoes", obrigatorio=True, padrao="teste",
                  opcoes=[("teste", "Teste"), ("producao", "Oficial (produção)")]),
            campo("file", "Arquivo .csv", "arquivo", obrigatorio=True, aceita=".csv",
                  ajuda="Os arquivos gerados aqui já saem convertidos: envie sem alterar."),
        ],
    },
    {
        "id": "riscozero-enviar",
        "area": "Risco Zero",
        "titulo": "Enviar contas a receber (SFTP)",
        "descricao": "Gera o arquivo de cada filial e grava na pasta SFTP da Risco Zero, como era feito pelo WinSCP. "
                     "Pode rodar agora ou ser agendado.",
        "escopo": "riscozero:exportar",
        "metodo": "POST",
        "rota": "/RiscoZero/Enviar",
        "botao": "Enviar agora",
        "confirmar": {"texto": "Confirmo o envio dos arquivos à Risco Zero."},
        "tarefa": "riscozero-enviar",
        "agenda_padrao": {"recorrencia": "semanal", "dia_semana": 4, "hora": "12:00"},
        "campos": [
            campo("filiais", "Filiais", "multiplas", obrigatorio=True, padrao=["1", "2", "12", "13"], opcoes=FILIAIS_RISCO_ZERO),
            campo("DTEMISSAO_INICIAL", "Emissão a partir de", "data", obrigatorio=True, padrao="2025-07-31"),
            campo("DTEMISSAO_FINAL", "Emissão até", "data", obrigatorio=True, padrao="hoje",
                  ajuda="Nos agendamentos, use a data do dia da execução."),
            campo("NUM_DIAS", "Alterados nos últimos (dias)", "numero", obrigatorio=True, padrao=7),
        ],
    },
    {
        "id": "riscozero-contas-a-receber",
        "area": "Risco Zero",
        "titulo": "Baixar contas a receber",
        "descricao": "Gera o arquivo de uma filial no layout da Risco Zero, só para baixar (nada é enviado).",
        "escopo": "riscozero:exportar",
        "metodo": "GET",
        "rota": "/Financeiro/export_risco_zero/download",
        "botao": "Gerar arquivo",
        "campos": [
            campo("CODFILIAL", "Filial", "opcoes", obrigatorio=True, padrao="1", opcoes=FILIAIS_RISCO_ZERO),
            campo("DTEMISSAO_INICIAL", "Emissão a partir de", "data", obrigatorio=True, padrao="2025-07-31"),
            campo("DTEMISSAO_FINAL", "Emissão até", "data", obrigatorio=True, padrao="hoje"),
            campo("NUM_DIAS", "Alterados nos últimos (dias)", "numero", obrigatorio=True, padrao=7),
            campo("formato", "Formato", "opcoes", padrao="csv", opcoes=[("csv", "CSV"), ("xlsx", "Excel (.xlsx)")]),
        ],
    },
]


def visiveis(escopos) -> list:
    """Processos que o usuário pode ver; ``admin`` vê todos."""
    escopos = set(escopos or [])
    return [p for p in PROCESSOS if "admin" in escopos or p["escopo"] in escopos]


def por_id(processo_id: str):
    return next((p for p in PROCESSOS if p["id"] == processo_id), None)
