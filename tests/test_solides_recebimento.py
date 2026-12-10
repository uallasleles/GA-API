"""Recebimento da contabilidade no formato da API da Sólides (/Solides/api) e lista na Central."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

import auth.Auth as auth_mod
from auth.Auth import User, UserInDB, get_current_user
from auth.database import get_session
from auth.models.rhgestor import RHGestorRecebidoDB
from auth.models.user import UserDB
from routers import rhgestor
from routers import solides_recebimento as receb

CHAVE = "chave-da-contabilidade"
CSV = "CODIGO;NOME\r\n1;ANA\r\n2;JOÃO\r\n".encode("utf-8")


def usuario(nome, escopos, disabled=False):
    return UserInDB(username=nome, scopes=escopos, disabled=disabled, hashed_password="-")


USUARIOS = {
    "contab": usuario("contab", ["rhgestor:receber"]),
    "rh": usuario("rh", ["rhgestor:importar"]),
    "bloqueado": usuario("bloqueado", ["rhgestor:receber"], disabled=True),
}


@pytest.fixture
def ctx(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine, tables=[RHGestorRecebidoDB.__table__, UserDB.__table__])
    with Session(engine) as s:
        s.add(UserDB(username="contab", email="contabilidade@exemplo.com", hashed_password="-"))
        s.commit()
    app = FastAPI()
    app.include_router(receb.router)
    app.include_router(rhgestor.router)

    def sessao():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = sessao
    monkeypatch.setattr(auth_mod, "SECRET_KEY", "segredo-de-teste")
    monkeypatch.setattr(auth_mod, "get_user", lambda session, username: USUARIOS.get(username))
    monkeypatch.setattr(receb, "authenticate_user",
                        lambda session, nome, senha: USUARIOS.get(nome) if senha == CHAVE else False)
    return TestClient(app), engine


def token(client, email="contab", key=CHAVE):
    r = client.post("/Solides/api/auth", json={"email": email, "key": key})
    assert r.status_code == 200, r.text
    return r.json()["Data"]["Token"]


def enviar(client, tok, conteudo=CSV, layout="101", nome="colaboradores.csv"):
    return client.post("/Solides/api/fileimport", headers={"Authorization": f"Bearer {tok}"},
                       data={"layout": layout}, files={"file": (nome, conteudo, "text/csv")})


def test_auth_no_formato_da_solides_por_usuario_ou_email(ctx):
    client, _ = ctx
    r = client.post("/Solides/api/auth", json={"email": "contab", "key": CHAVE})
    assert r.status_code == 200 and r.json()["Status"] == "success" and r.json()["Data"]["Token"]
    assert token(client, email="contabilidade@exemplo.com")
    # formulário também é aceito
    r = client.post("/Solides/api/auth", data={"email": "contab", "key": CHAVE})
    assert r.status_code == 200 and r.json()["Data"]["Token"]


@pytest.mark.parametrize("email, key", [
    ("contab", "errada"),         # chave errada
    ("rh", CHAVE),                # sem o escopo rhgestor:receber
    ("bloqueado", CHAVE),         # usuário bloqueado
    ("ninguem", CHAVE),
])
def test_auth_recusa_sem_revelar_o_motivo(ctx, email, key):
    client, _ = ctx
    r = client.post("/Solides/api/auth", json={"email": email, "key": key})
    assert r.status_code == 401
    assert r.json() == {"Status": "error", "Message": "E-mail ou chave inválidos.", "Data": None}
    assert key not in r.text


def test_auth_sem_campos(ctx):
    client, _ = ctx
    assert client.post("/Solides/api/auth", json={}).status_code == 400
    assert client.post("/Solides/api/auth", content=b"nao e json", headers={"content-type": "application/json"}).status_code == 400


def test_fileimport_guarda_o_arquivo_sem_alterar(ctx):
    client, engine = ctx
    r = enviar(client, token(client))
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["Status"] == "success" and corpo["Data"]["Protocolo"] == 1
    with Session(engine) as s:
        reg = s.get(RHGestorRecebidoDB, 1)
        assert reg.conteudo == CSV and reg.usuario == "contab" and reg.codigo_layout == "101"
        assert reg.layout == "colaboradores" and reg.linhas == 2 and reg.duplicado_de is None


def test_fileimport_aceita_layout_desconhecido_e_arquivo_que_nao_e_csv(ctx):
    client, engine = ctx
    tok = token(client)
    binario = bytes(range(256)) * 10
    r = enviar(client, tok, conteudo=binario, layout="999", nome="dados.xlsx")
    assert r.status_code == 200 and r.json()["Status"] == "success"
    with Session(engine) as s:
        reg = s.get(RHGestorRecebidoDB, 1)
        assert reg.layout is None and reg.codigo_layout == "999" and reg.conteudo == binario


def test_fileimport_marca_repetido(ctx):
    client, engine = ctx
    tok = token(client)
    enviar(client, tok)
    enviar(client, tok, layout="202")
    with Session(engine) as s:
        assert s.get(RHGestorRecebidoDB, 2).duplicado_de == 1


def test_fileimport_recusa_vazio_e_sem_token(ctx):
    client, _ = ctx
    assert enviar(client, token(client), conteudo=b"").status_code == 400
    assert enviar(client, "token-invalido").status_code == 401


def test_fileimport_exige_o_escopo_de_receber(ctx, monkeypatch):
    client, _ = ctx
    tok = auth_mod.create_access_token({"sub": "rh"})  # usuário do RH não entrega arquivos
    assert enviar(client, tok).status_code == 403


def test_recebidos_listam_baixam_e_respeitam_o_prazo(ctx, monkeypatch):
    client, engine = ctx
    tok = token(client)
    enviar(client, tok, nome="férias dez.csv")
    enviar(client, tok, conteudo=b"outro;arquivo\r\n1;2\r\n", layout="202")
    with Session(engine) as s:  # o primeiro passou do prazo de retenção
        reg = s.get(RHGestorRecebidoDB, 1)
        reg.criado_em = datetime.now(timezone.utc) - timedelta(days=91)
        s.add(reg)
        s.commit()

    client.app.dependency_overrides[get_current_user] = lambda: User(username="rh", scopes=["rhgestor:importar"])
    lista = client.get("/RHGestor/Recebidos").json()
    assert [i["id"] for i in lista] == [2, 1]
    assert lista[0]["layout"] == "ferias (202)" and lista[0]["disponivel"]
    assert not lista[1]["disponivel"]

    r = client.get("/RHGestor/Recebidos/2/arquivo")
    assert r.status_code == 200 and r.content == b"outro;arquivo\r\n1;2\r\n"
    assert "filename*=UTF-8''2_" in r.headers["content-disposition"]
    assert client.get("/RHGestor/Recebidos/1/arquivo").status_code == 410
    assert client.get("/RHGestor/Recebidos/99/arquivo").status_code == 404
    with Session(engine) as s:
        assert s.get(RHGestorRecebidoDB, 1).conteudo_apagado_em is not None


def test_recebidos_exigem_o_escopo_do_rh(ctx):
    client, _ = ctx
    tok = token(client)  # a contabilidade não lê o que entregou
    assert client.get("/RHGestor/Recebidos", headers={"Authorization": f"Bearer {tok}"}).status_code == 403
