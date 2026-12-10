"""Risco Zero: geração por filial e envio por SFTP contra um servidor SFTP em memória (nada sai da máquina)."""
import socket
import threading
from datetime import date, datetime

import paramiko
import pytest

from classes import riscozero

AGORA = datetime(2026, 12, 11, 12, 0, tzinfo=riscozero.BRASILIA_TZ)


def consulta_falsa(chamadas):
    def consultar(sql, binds):
        chamadas.append(binds)
        cnpj = {"1": "02028263000134", "2": "02028263000304", "12": "08051725000110", "13": "08051725000382"}[binds["CODFILIAL"]]
        return [{"CNPJPARCEIRO": cnpj, "CNPJ": "11111111000111", "VALOR": 10.5, "DTAVENCIMENTO": "20/12/2026"}]
    return consultar


def test_gerar_mantem_o_formato_da_rota_de_download():
    nome, conteudo, linhas = riscozero.gerar("1", date(2025, 7, 31), date(2026, 12, 11), 7, consulta_falsa([]), AGORA)
    assert nome == "02028263000134_20261211_120000.csv" and linhas == 1
    texto = conteudo.decode("utf-8-sig")
    assert texto.splitlines()[0] == '"CNPJPARCEIRO";"CNPJ";"VALOR";"DTAVENCIMENTO"'
    assert '"10,5"' in texto


def test_executar_resolve_hoje_e_envia_todas_as_filiais(monkeypatch):
    monkeypatch.setenv("RISCOZERO_SFTP_HOST", "sftp.exemplo")
    monkeypatch.setenv("RISCOZERO_SFTP_USUARIO", "u")
    monkeypatch.setenv("RISCOZERO_SFTP_SENHA", "s")
    monkeypatch.setenv("RISCOZERO_SFTP_FINGERPRINT", "SHA256:abc")
    chamadas, enviados = [], []
    resumo = riscozero.executar({"DTEMISSAO_FINAL": "hoje"}, consulta_falsa(chamadas),
                                lambda arqs, cfg: enviados.append((arqs, cfg)), AGORA)
    assert [b["CODFILIAL"] for b in chamadas] == ["1", "2", "12", "13"]
    assert {b["DTEMISSAO_FINAL"] for b in chamadas} == {"11/12/2026"}
    assert {b["DTEMISSAO_INICIAL"] for b in chamadas} == {"31/07/2025"}
    assert resumo["enviados"] == 4 and resumo["periodo_emissao"] == "31/07/2025 a 11/12/2026"
    assert enviados[0][1]["fingerprint"] == "abc" and enviados[0][1]["porta"] == 22


@pytest.mark.parametrize("parametros, trecho", [
    ({"filiais": ["99"]}, "Filial desconhecida"),
    ({"DTEMISSAO_INICIAL": "2027-01-01"}, "posterior"),
    ({"DTEMISSAO_FINAL": "ontem"}, "Data inválida"),
])
def test_executar_recusa_parametros_ruins(parametros, trecho):
    with pytest.raises(riscozero.ErroRiscoZero, match=trecho):
        riscozero.executar(parametros, consulta_falsa([]), lambda *a: None, AGORA)


def test_sem_configuracao_nao_envia(monkeypatch):
    for v in ("HOST", "USUARIO", "SENHA", "FINGERPRINT"):
        monkeypatch.delenv(f"RISCOZERO_SFTP_{v}", raising=False)
    with pytest.raises(riscozero.ErroRiscoZero, match="RISCOZERO_SFTP_SENHA"):
        riscozero.executar({}, consulta_falsa([]), lambda *a: None, AGORA)


# ---------------------------------------------------------------- servidor SFTP em memória

class _Arquivo(paramiko.SFTPHandle):
    def __init__(self, arquivos, caminho):
        super().__init__()
        self.arquivos, self.caminho = arquivos, caminho
        arquivos[caminho] = b""

    def write(self, offset, data):
        atual = self.arquivos[self.caminho]
        self.arquivos[self.caminho] = atual[:offset] + data + atual[offset + len(data):]
        return paramiko.SFTP_OK

    def stat(self):
        atributos = paramiko.SFTPAttributes()
        atributos.st_size = len(self.arquivos[self.caminho])
        return atributos


class _SFTP(paramiko.SFTPServerInterface):
    arquivos: dict = {}

    def open(self, path, flags, attr):
        return _Arquivo(self.arquivos, path)

    def stat(self, path):
        atributos = paramiko.SFTPAttributes()
        atributos.st_size = len(self.arquivos[path])
        return atributos

    lstat = stat

    def posix_rename(self, oldpath, newpath):
        self.arquivos[newpath] = self.arquivos.pop(oldpath)
        return paramiko.SFTP_OK


class _Servidor(paramiko.ServerInterface):
    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if (username, password) == ("riscozero", "certa") else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED


@pytest.fixture
def servidor_sftp():
    chave = paramiko.RSAKey.generate(2048)
    escuta = socket.socket()
    escuta.bind(("127.0.0.1", 0))
    escuta.listen(5)
    _SFTP.arquivos = {}

    def atender():
        while True:
            try:
                conexao, _ = escuta.accept()
            except OSError:
                return
            transporte = paramiko.Transport(conexao)
            transporte.add_server_key(chave)
            transporte.set_subsystem_handler("sftp", paramiko.SFTPServer, _SFTP)
            transporte.start_server(server=_Servidor())

    threading.Thread(target=atender, daemon=True).start()
    cfg = {"host": "127.0.0.1", "porta": escuta.getsockname()[1], "usuario": "riscozero", "senha": "certa",
           "pasta": "/", "fingerprint": riscozero.fingerprint(chave)}
    yield cfg, _SFTP.arquivos
    escuta.close()


def test_envio_sftp_grava_com_o_nome_final(servidor_sftp):
    cfg, arquivos = servidor_sftp
    riscozero.enviar_sftp([("a.csv", b"um"), ("b.csv", b"dois")], cfg)
    assert arquivos == {"/a.csv": b"um", "/b.csv": b"dois"}


def test_envio_sftp_recusa_servidor_com_outra_chave(servidor_sftp):
    cfg, arquivos = servidor_sftp
    with pytest.raises(riscozero.ErroRiscoZero, match="chave do servidor SFTP mudou"):
        riscozero.enviar_sftp([("a.csv", b"um")], {**cfg, "fingerprint": "outra"})
    assert arquivos == {}


def test_envio_sftp_senha_errada(servidor_sftp):
    cfg, _ = servidor_sftp
    with pytest.raises(riscozero.ErroRiscoZero, match="recusou o usuário ou a senha"):
        riscozero.enviar_sftp([("a.csv", b"um")], {**cfg, "senha": "errada"})


def test_fingerprint_no_formato_do_winscp():
    valor = riscozero.fingerprint(paramiko.RSAKey.generate(1024))
    assert len(valor) == 43 and not valor.endswith("=")
