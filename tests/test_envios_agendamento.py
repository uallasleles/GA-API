"""Agendamentos da Central de envios: recorrência, agendador e rotas (banco SQLite em memória)."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from auth.Auth import User, get_current_user
from auth.database import get_session
from auth.models.envios import EnvioAgendamentoDB, EnvioExecucaoDB
from envios import agendador, tarefas
from envios.router import router
from routers import riscozero as rota_riscozero

BRT = tarefas.BRASILIA_TZ
UTC = timezone.utc


def brt(*a):
    return datetime(*a, tzinfo=BRT)


@pytest.mark.parametrize("anterior, recorrencia, agora, esperado", [
    (brt(2026, 12, 11, 12), "semanal", brt(2026, 12, 11, 12, 0, 30), brt(2026, 12, 18, 12)),
    (brt(2026, 12, 11, 12), "semanal", brt(2027, 1, 2), brt(2027, 1, 8, 12)),  # servidor fora do ar: não acumula
    (brt(2026, 12, 11, 12), "diaria", brt(2026, 12, 11, 12, 1), brt(2026, 12, 12, 12)),
    (brt(2027, 1, 31, 8), "mensal", brt(2027, 1, 31, 8, 1), brt(2027, 2, 28, 8)),
    (brt(2027, 1, 31, 8), "mensal", brt(2027, 2, 28, 9), brt(2027, 3, 31, 8)),
    (brt(2026, 12, 11, 12), "unica", brt(2026, 12, 11, 12, 1), None),
])
def test_proxima(anterior, recorrencia, agora, esperado):
    assert tarefas.proxima(anterior, recorrencia, agora) == (esperado and esperado.astimezone(UTC))


@pytest.fixture
def banco():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine, tables=[EnvioAgendamentoDB.__table__, EnvioExecucaoDB.__table__])
    return engine


def agendar(engine, quando, recorrencia="semanal", processo="riscozero-enviar", ativo=True):
    with Session(engine) as s:
        ag = EnvioAgendamentoDB(processo_id=processo, parametros=json.dumps({"filiais": ["1"]}), recorrencia=recorrencia,
                                proxima_execucao=quando.astimezone(UTC), criado_por="ana", ativo=ativo)
        s.add(ag)
        s.commit()
        return ag.id


def test_agendador_roda_so_o_que_venceu_e_avanca_a_agenda(banco):
    vencido = agendar(banco, brt(2026, 12, 11, 12))
    futuro = agendar(banco, brt(2026, 12, 18, 12))
    unico = agendar(banco, brt(2026, 12, 11, 11), "unica")
    chamadas = []
    rodados = agendador.processar_pendentes(banco, brt(2026, 12, 11, 12, 0, 20).astimezone(UTC),
                                            {"riscozero-enviar": lambda p: chamadas.append(p) or {"enviados": 1}})
    assert rodados == 2 and chamadas == [{"filiais": ["1"]}, {"filiais": ["1"]}]
    with Session(banco) as s:
        ag = s.get(EnvioAgendamentoDB, vencido)
        assert ag.proxima_execucao.replace(tzinfo=UTC) == brt(2026, 12, 18, 12).astimezone(UTC) and ag.ultimo_sucesso
        assert s.get(EnvioAgendamentoDB, futuro).ultima_execucao is None
        assert s.get(EnvioAgendamentoDB, unico).ativo is False
        execucoes = s.exec(select(EnvioExecucaoDB)).all()
        assert [(e.origem, e.usuario, e.sucesso) for e in execucoes] == [("agendamento", "ana", True)] * 2
    # na rodada seguinte nada se repete
    assert agendador.processar_pendentes(banco, brt(2026, 12, 11, 12, 1).astimezone(UTC), {"riscozero-enviar": lambda p: {}}) == 0


def test_falha_da_tarefa_fica_no_historico(banco):
    agendar(banco, brt(2026, 12, 11, 12))

    def quebra(_):
        raise tarefas.ErroTarefa("SFTP fora do ar")

    agendador.processar_pendentes(banco, brt(2026, 12, 11, 12, 1).astimezone(UTC), {"riscozero-enviar": quebra})
    with Session(banco) as s:
        execucao = s.exec(select(EnvioExecucaoDB)).one()
        assert not execucao.sucesso and execucao.mensagem == "SFTP fora do ar"
        assert s.exec(select(EnvioAgendamentoDB)).one().ultimo_sucesso is False


@pytest.fixture
def cliente(banco, monkeypatch):
    app = FastAPI()
    app.include_router(router)
    app.include_router(rota_riscozero.router)

    def sessao():
        with Session(banco) as s:
            yield s

    app.dependency_overrides[get_session] = sessao
    escopos = {"valor": ["riscozero:exportar"]}
    app.dependency_overrides[get_current_user] = lambda: User(username="ana", scopes=escopos["valor"])
    monkeypatch.setitem(tarefas.TAREFAS, "riscozero-enviar", lambda p: {"enviados": len(p["filiais"]), "parametros": p})
    return TestClient(app), escopos


def amanha_meio_dia():
    d = datetime.now(BRT) + timedelta(days=1)
    return d.strftime("%Y-%m-%dT12:00")


def test_criar_listar_pausar_reativar_e_excluir(cliente):
    c, _ = cliente
    r = c.post("/Envios/agendamentos", json={"processo_id": "riscozero-enviar", "inicio": amanha_meio_dia(),
                                             "recorrencia": "semanal", "parametros": {"filiais": ["1", "2"], "DTEMISSAO_FINAL": "hoje"}})
    assert r.status_code == 201, r.text
    ag = r.json()
    assert ag["proxima_execucao"].endswith("12:00") and ag["recorrencia_texto"] == "Toda semana"
    assert [a["id"] for a in c.get("/Envios/agendamentos?processo_id=riscozero-enviar").json()] == [ag["id"]]
    assert c.patch(f"/Envios/agendamentos/{ag['id']}", json={"ativo": False}).json()["proxima_execucao"] is None
    assert c.patch(f"/Envios/agendamentos/{ag['id']}", json={"ativo": True}).json()["ativo"] is True
    assert c.delete(f"/Envios/agendamentos/{ag['id']}").status_code == 204
    assert c.get("/Envios/agendamentos").json() == []


def test_reativar_nao_dispara_o_que_ficou_para_tras(cliente, banco):
    c, _ = cliente
    ag_id = agendar(banco, brt(2026, 1, 2, 12), ativo=False)  # uma sexta-feira, há tempos
    r = c.patch(f"/Envios/agendamentos/{ag_id}", json={"ativo": True}).json()
    proxima = datetime.strptime(r["proxima_execucao"], "%d/%m/%Y %H:%M").replace(tzinfo=BRT)
    assert proxima > datetime.now(BRT) and proxima.weekday() == 4 and proxima.hour == 12


@pytest.mark.parametrize("corpo, status, trecho", [
    ({"processo_id": "riscozero-enviar", "inicio": "2020-01-01T12:00"}, 400, "futuro"),
    ({"processo_id": "riscozero-enviar", "inicio": "2099-01-01T12:00", "recorrencia": "anual"}, 400, "Recorrência"),
    ({"processo_id": "riscozero-contas-a-receber", "inicio": "2099-01-01T12:00"}, 400, "não pode ser agendado"),
    ({"processo_id": "solides-enviar", "inicio": "2099-01-01T12:00"}, 404, "não encontrado"),
])
def test_criar_recusa(cliente, corpo, status, trecho):
    c, _ = cliente
    r = c.post("/Envios/agendamentos", json=corpo)
    assert r.status_code == status and trecho in r.json()["detail"]


def test_quem_nao_ve_o_processo_nao_ve_o_agendamento(cliente, banco):
    c, escopos = cliente
    ag_id = agendar(banco, brt(2099, 1, 2, 12))
    escopos["valor"] = ["rhgestor:importar"]
    assert c.get("/Envios/agendamentos").json() == []
    assert c.delete(f"/Envios/agendamentos/{ag_id}").status_code == 404


def test_envio_manual_registra_a_execucao(cliente):
    c, _ = cliente
    r = c.post("/RiscoZero/Enviar?filiais=1&filiais=13&NUM_DIAS=7")
    assert r.status_code == 200 and r.json()["enviados"] == 2
    assert r.json()["parametros"]["DTEMISSAO_FINAL"] == "hoje"
    historico = c.get("/Envios/execucoes?processo_id=riscozero-enviar").json()
    assert [(h["origem"], h["usuario"], h["sucesso"]) for h in historico] == [("manual", "ana", True)]


def test_envio_manual_com_falha_devolve_502_e_registra(cliente, monkeypatch):
    c, _ = cliente

    def quebra(_):
        raise tarefas.ErroTarefa("SFTP da Risco Zero não configurado")

    monkeypatch.setitem(tarefas.TAREFAS, "riscozero-enviar", quebra)
    r = c.post("/RiscoZero/Enviar")
    assert r.status_code == 502 and "não configurado" in r.json()["detail"]["mensagem"]
    assert c.get("/Envios/execucoes").json()[0]["sucesso"] is False
