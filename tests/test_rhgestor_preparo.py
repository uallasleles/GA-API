"""Preparo automático dos arquivos recebidos da contabilidade e envio assistido."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

import auth.Auth as auth_mod
from auth.Auth import UserInDB, create_access_token
from auth.database import get_session
from auth.models.rhgestor import RHGestorEnvioDB, RHGestorPreparadoDB, RHGestorRecebidoDB
from classes import rhgestor_auto as auto
from classes.rhgestor_layouts import COLABORADORES, FERIAS
from routers import rhgestor
from routers import rhgestor_preparo as preparo

AGORA = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)


def colab(*linhas):
    """Layout 101 com uma linha por (CODIGO, COD_EMPRESA, NOME)."""
    saida = [";".join(COLABORADORES)]
    for codigo, empresa, nome in linhas:
        d = {c: "" for c in COLABORADORES}
        d.update(CODIGO=codigo, COD_EMPRESA=empresa, SEXO="M", NOME=nome)
        saida.append(";".join(d[c] for c in COLABORADORES))
    return ("\r\n".join(saida) + "\r\n").encode("utf-8")


def ferias(*codigos):
    saida = [";".join(FERIAS)]
    for codigo in codigos:
        d = {c: "" for c in FERIAS}
        d.update(CODIGO=codigo)
        saida.append(";".join(d[c] for c in FERIAS))
    return ("\r\n".join(saida) + "\r\n").encode("utf-8")


# ---------------------------------------------------------------- montagem (sem banco)

def test_classifica_layouts_da_solides_e_desconhecidos():
    assert auto.classificar("a.csv", colab(("1", "65", "ANA")))["layout"] == "colaboradores"
    assert auto.classificar("f.csv", ferias("1"))["layout"] == "ferias"
    assert auto.classificar("x.csv", b"a;b\r\n1;2\r\n")["tipo"] == "desconhecido"
    assert auto.classificar("x.xlsx", b"PK\x03\x04lixo")["tipo"] == "desconhecido"


def test_junta_empresas_e_converte_codigo_curto():
    lote = [
        {"id": 1, "nome": "colab65.csv", "conteudo": colab(("4065", "65", "JOÃO"), ("12", "65", "ANA"))},
        {"id": 2, "nome": "colab67.csv", "conteudo": colab(("1", "67", "BIA"))},
    ]
    [r] = auto.preparar(lote)
    assert r["layout"] == "colaboradores" and r["situacao"] == "pronto" and r["recebidos"] == [1, 2]
    texto = r["conteudo"].decode()
    assert "0650004065;" in texto and "0670000001;" in texto and "JOAO" in texto
    assert r["linhas"] == 3 and r["resumo"]["conversao_aplicada"]


def test_mesmo_colaborador_em_dois_arquivos_fica_com_o_mais_novo():
    lote = [
        {"id": 1, "nome": "a.csv", "conteudo": colab(("0650000001", "65", "ANTIGO"))},
        {"id": 2, "nome": "b.csv", "conteudo": colab(("0650000001", "65", "NOVO"))},
    ]
    [r] = auto.preparar(lote)
    assert r["linhas"] == 1 and "NOVO" in r["conteudo"].decode()


def test_bloqueia_quando_a_validacao_tem_erro_grave():
    d = colab(("0650000001", "65", "ANA")).replace(b";M;", b";X;")  # SEXO inválido
    [r] = auto.preparar([{"id": 1, "nome": "a.csv", "conteudo": d}])
    assert r["situacao"] == "bloqueado" and "SEXO" in r["mensagem"]


def test_ferias_do_fortes_sem_101_ficam_bloqueadas(monkeypatch):
    monkeypatch.setattr(auto, "classificar", lambda nome, c: {"tipo": "fortes_ferias", "layout": "ferias",
                                                              "empresa": "0065", "mensagem": None})
    [r] = auto.preparar([{"id": 1, "nome": "ferias.xls", "conteudo": b"x"}])
    assert r["layout"] == "ferias" and r["situacao"] == "bloqueado" and "101" in r["mensagem"]


def test_arquivo_desconhecido_fica_registrado():
    [r] = auto.preparar([{"id": 7, "nome": "estranho.csv", "conteudo": b"a;b\r\n"}])
    assert r["situacao"] == "nao_reconhecido" and r["recebidos"] == [7] and "estranho.csv" in r["mensagem"]


# ---------------------------------------------------------------- banco, rotas e envio

class Resp:
    def __init__(self, code, corpo):
        self.status_code, self._corpo, self.ok, self.text = code, corpo, 200 <= code < 300, str(corpo)

    def json(self):
        return self._corpo


@pytest.fixture
def ctx(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine, tables=[RHGestorRecebidoDB.__table__, RHGestorPreparadoDB.__table__,
                                                 RHGestorEnvioDB.__table__])
    app = FastAPI()
    app.include_router(preparo.router)

    def sessao():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = sessao
    monkeypatch.setattr(auth_mod, "SECRET_KEY", "segredo-de-teste")
    usuarios = {"rh": UserInDB(username="rh", scopes=["rhgestor:importar"], hashed_password="-"),
                "outro": UserInDB(username="outro", scopes=["rhgestor:receber"], hashed_password="-")}
    monkeypatch.setattr(auth_mod, "get_user", lambda session, username: usuarios.get(username))
    monkeypatch.setenv("RHGESTOR_EMAIL_TESTE", "t@exemplo.com")
    monkeypatch.setenv("RHGESTOR_KEY_TESTE", "k")
    monkeypatch.delenv("RHGESTOR_ENVIO_AUTOMATICO", raising=False)
    monkeypatch.delenv("RHGESTOR_PREPARO_ESPERA_MIN", raising=False)
    envios = []

    def post(url, **kw):
        envios.append(url)
        if url.endswith("/api/auth"):
            return Resp(200, {"Data": {"Token": "tok"}})
        return Resp(200, {"Status": "success", "Message": "ok"})

    monkeypatch.setattr(rhgestor.requests, "post", post)
    client = TestClient(app, headers={"Authorization": "Bearer " + create_access_token({"sub": "rh"})})
    return client, engine, envios


def receber(engine, conteudo, nome="colaboradores.csv", quando=AGORA):
    with Session(engine) as s:
        r = RHGestorRecebidoDB(criado_em=quando, usuario="contab", codigo_layout="101", layout="colaboradores",
                               arquivo=nome, tamanho_bytes=len(conteudo), sha256="-", conteudo=conteudo)
        s.add(r)
        s.commit()
        return r.id


def test_espera_o_lote_antes_de_preparar(ctx):
    _, engine, _ = ctx
    receber(engine, colab(("0650000001", "65", "ANA")))
    with Session(engine) as s:
        assert preparo.preparar_pendentes(s, agora=AGORA + timedelta(minutes=10)) == []
        [p] = preparo.preparar_pendentes(s, agora=AGORA + timedelta(minutes=31))
        assert p.situacao == "pronto" and p.layout == "colaboradores"
        rec = s.exec(select(RHGestorRecebidoDB)).one()
        assert rec.preparado_em is not None and rec.tipo == "solides:colaboradores"
        assert preparo.preparar_pendentes(s, agora=AGORA + timedelta(hours=2)) == []  # nada pendente


def test_fluxo_assistido_preparar_listar_enviar(ctx):
    client, engine, envios = ctx
    receber(engine, colab(("0650000001", "65", "ANA")))
    r = client.post("/RHGestor/Preparar")
    assert r.status_code == 200 and len(r.json()["preparados"]) == 1
    pid = r.json()["preparados"][0]["id"]
    lista = client.get("/RHGestor/Preparados").json()
    assert lista[0]["pode_enviar"] and lista[0]["situacao_texto"] == "Pronto para enviar"
    assert client.get(f"/RHGestor/Preparados/{pid}").json()["resumo"]["validacao"]["linhas"] == 1
    assert client.get(f"/RHGestor/Preparados/{pid}/arquivo").content.startswith(b"CODIGO;")
    assert envios == []  # nada sai sem o clique

    r = client.post(f"/RHGestor/Preparados/{pid}/Enviar?ambiente=teste")
    assert r.status_code == 200 and r.json()["situacao"] == "enviado"
    assert len(envios) == 2
    # de novo: já enviado
    assert client.post(f"/RHGestor/Preparados/{pid}/Enviar?ambiente=teste").status_code == 409
    item = client.get("/RHGestor/Preparados").json()[0]
    assert item["situacao"] == "enviado" and "teste em" in item["envio"]


def test_arquivo_igual_ao_ja_enviado_fica_como_repetido(ctx):
    client, engine, envios = ctx
    receber(engine, colab(("0650000001", "65", "ANA")))
    pid = client.post("/RHGestor/Preparar").json()["preparados"][0]["id"]
    client.post(f"/RHGestor/Preparados/{pid}/Enviar")
    receber(engine, colab(("0650000001", "65", "ANA")))
    novo = client.post("/RHGestor/Preparar").json()["preparados"][0]
    assert novo["situacao"] == "repetido" and not novo["pode_enviar"]
    assert client.post(f"/RHGestor/Preparados/{novo['id']}/Enviar").status_code == 409


def test_novo_pronto_substitui_o_antigo_e_descartar(ctx):
    client, engine, _ = ctx
    receber(engine, colab(("0650000001", "65", "ANA")))
    p1 = client.post("/RHGestor/Preparar").json()["preparados"][0]["id"]
    receber(engine, colab(("0650000001", "65", "ANA"), ("0650000002", "65", "BIA")))
    p2 = client.post("/RHGestor/Preparar").json()["preparados"][0]["id"]
    situacoes = {i["id"]: i["situacao"] for i in client.get("/RHGestor/Preparados").json()}
    assert situacoes == {p1: "substituido", p2: "pronto"}
    assert client.post(f"/RHGestor/Preparados/{p1}/Descartar").status_code == 409
    assert client.post(f"/RHGestor/Preparados/{p2}/Descartar").json()["situacao"] == "descartado"


def test_preparar_sem_pendentes_e_escopo(ctx):
    client, _, _ = ctx
    assert client.post("/RHGestor/Preparar").json()["preparados"] == []
    outro = {"Authorization": "Bearer " + create_access_token({"sub": "outro"})}
    assert client.get("/RHGestor/Preparados", headers=outro).status_code == 403


def test_envio_automatico_manda_colaboradores_antes_de_ferias(ctx, monkeypatch):
    _, engine, envios = ctx
    monkeypatch.setenv("RHGESTOR_ENVIO_AUTOMATICO", "teste")
    monkeypatch.setenv("RHGESTOR_PREPARO_ESPERA_MIN", "0")
    receber(engine, ferias("0650000001"), "ferias.csv", datetime.now(timezone.utc) - timedelta(minutes=5))
    receber(engine, colab(("0650000001", "65", "ANA")), "colab.csv", datetime.now(timezone.utc) - timedelta(minutes=5))
    resultado = preparo.ciclo(engine)
    assert len(resultado["preparados"]) == 2
    assert [e["sucesso"] for e in resultado["enviados"]] == [True, True]
    with Session(engine) as s:
        envios_db = s.exec(select(RHGestorEnvioDB).order_by(RHGestorEnvioDB.id)).all()
        assert [e.layout for e in envios_db] == ["colaboradores", "ferias"]
        assert all(e.usuario == "envio-automatico" and e.ambiente == "teste" for e in envios_db)


def test_sem_envio_automatico_o_ciclo_so_prepara(ctx, monkeypatch):
    _, engine, envios = ctx
    monkeypatch.setenv("RHGESTOR_PREPARO_ESPERA_MIN", "0")
    receber(engine, colab(("0650000001", "65", "ANA")), quando=datetime.now(timezone.utc) - timedelta(minutes=1))
    resultado = preparo.ciclo(engine)
    assert len(resultado["preparados"]) == 1 and resultado["enviados"] == [] and envios == []


def test_falha_no_envio_mantem_pronto_e_registra(ctx, monkeypatch):
    client, engine, _ = ctx
    monkeypatch.setattr(rhgestor.requests, "post", lambda url, **kw: Resp(401, {"Message": "negado"}))
    receber(engine, colab(("0650000001", "65", "ANA")))
    pid = client.post("/RHGestor/Preparar").json()["preparados"][0]["id"]
    r = client.post(f"/RHGestor/Preparados/{pid}/Enviar")
    assert r.status_code == 502 and r.json()["situacao"] == "pronto"
    with Session(engine) as s:
        p = s.get(RHGestorPreparadoDB, pid)
        assert p.tentativas == 1 and "Falha no envio" in p.mensagem
        assert json.loads(p.recebidos) == [1]
