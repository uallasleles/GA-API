"""Central de envios: catálogo filtrado por permissão e coerente com as rotas da API."""
import re
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from auth.Auth import User, get_current_user
from auth.scopes import AVAILABLE_SCOPES
from envios import catalogo
from envios.router import router
from envios.tarefas import TAREFAS
from routers import rhgestor, rhgestor_preparo, riscozero

# o módulo financeiro abre o Oracle ao ser importado; aqui só interessam as rotas
sys.modules.setdefault("classes.db_queries", types.SimpleNamespace(load_query=None, queryAll2_Execute=None))
from routers import financeiro  # noqa: E402


def cliente(escopos):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: User(username="ana", scopes=escopos)
    return TestClient(app)


@pytest.mark.parametrize("escopos, ids", [
    ([], []),
    (["rhgestor:importar"], ["solides-recebidos", "solides-preparados", "solides-colaboradores", "solides-ferias", "solides-validar", "solides-enviar"]),
    (["riscozero:exportar"], ["riscozero-enviar", "riscozero-contas-a-receber"]),
    (["admin"], [p["id"] for p in catalogo.PROCESSOS]),
])
def test_catalogo_mostra_so_o_que_a_permissao_libera(escopos, ids):
    resposta = cliente(escopos).get("/Envios/catalogo")
    assert resposta.status_code == 200
    assert [p["id"] for p in resposta.json()["processos"]] == ids


def test_pagina_e_servida_sem_dados():
    resposta = cliente([]).get("/Envios")
    assert resposta.status_code == 200 and "Central de envios" in resposta.text


def test_processos_apontam_para_rotas_e_parametros_que_existem():
    app = FastAPI()
    app.include_router(rhgestor.router)
    app.include_router(financeiro.router)
    app.include_router(riscozero.router)
    app.include_router(rhgestor_preparo.router)
    rotas = {(m, r.path): r for r in app.routes for m in getattr(r, "methods", [])}
    ids = [p["id"] for p in catalogo.PROCESSOS]
    assert len(ids) == len(set(ids))
    for p in catalogo.PROCESSOS:
        assert p["escopo"] in AVAILABLE_SCOPES, p["id"]
        assert p.get("tarefa") is None or p["tarefa"] in TAREFAS, p["id"]
        rota = rotas.get((p["metodo"], p["rota"]))
        assert rota is not None, p["id"]
        params = {x.name for x in rota.dependant.query_params + rota.dependant.path_params + rota.dependant.body_params}
        for c in p["campos"]:
            assert c["nome"] in params, (p["id"], c["nome"])
        if p.get("previa"):
            assert p["previa"] in params, p["id"]
        lista = p.get("lista") or {}
        extras = [("GET", lista["baixar"])] if lista.get("baixar") else []
        extras += [("POST", a["rota"].split("?")[0]) for a in lista.get("acoes", []) + lista.get("botoes", [])]
        formas = {(m, re.sub(r"{\w+}", "{}", c)) for m, c in rotas}
        for metodo, caminho in extras:
            assert (metodo, re.sub(r"{\w+}", "{}", caminho)) in formas, (p["id"], caminho)
        assert set(re.findall(r"{(\w+)}", p["rota"])) == {c["nome"] for c in p["campos"] if c["onde"] == "path"}
