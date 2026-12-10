"""Arquivo de contas a receber da Risco Zero: geração por filial e entrega por SFTP.

Configuração só por variáveis de ambiente (nada de credencial no código):

* ``RISCOZERO_SFTP_HOST``, ``RISCOZERO_SFTP_PORTA`` (padrão 22), ``RISCOZERO_SFTP_USUARIO``,
  ``RISCOZERO_SFTP_SENHA`` e ``RISCOZERO_SFTP_PASTA`` (padrão ``/``);
* ``RISCOZERO_SFTP_FINGERPRINT``: impressão digital SHA-256 da chave do servidor, como o WinSCP
  mostra (ex.: ``6HnbxIvIV75...``). A conexão é recusada se a chave do servidor não bater.
"""
import base64
import csv
import hashlib
import io
import os
import socket
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

import pandas as pd

BRASILIA_TZ = timezone(timedelta(hours=-3))
FILIAIS = ["1", "2", "12", "13"]
SQL = "queries/export-risco-zero.sql"
TIMEOUT = 60  # segundos


class ErroRiscoZero(Exception):
    """Falha de configuração ou de entrega, com mensagem para o usuário."""


def _consultar(sql: str, binds: dict) -> list:
    # importado aqui: o módulo de banco abre o Oracle ao ser importado
    from classes.db_queries import load_query, queryAll2_Execute
    return queryAll2_Execute(load_query(sql), binds)


def gerar(filial: str, inicio: date, fim: date, num_dias: int,
          consultar: Callable = _consultar, agora: Optional[datetime] = None) -> tuple:
    """CSV de uma filial, no formato da rota de download. Devolve (nome, bytes, linhas)."""
    dados = consultar(SQL, {
        "CODFILIAL": filial,
        "DTEMISSAO_INICIAL": inicio.strftime("%d/%m/%Y"),
        "DTEMISSAO_FINAL": fim.strftime("%d/%m/%Y"),
        "NUM_DIAS": num_dias,
    })
    cnpj = next((v for k, v in (dados[0].items() if dados else []) if k.lower() == "cnpjparceiro"), None)
    carimbo = (agora or datetime.now(BRASILIA_TZ)).strftime("%Y%m%d_%H%M%S")
    texto = pd.DataFrame(dados).to_csv(index=False, sep=";", decimal=",", quoting=csv.QUOTE_ALL)
    return f"{cnpj or 'filial-' + filial}_{carimbo}.csv", texto.encode("utf-8-sig"), len(dados)


def fingerprint(chave) -> str:
    """Impressão digital SHA-256 em base64 sem '=', o formato que o WinSCP e o OpenSSH mostram."""
    return base64.b64encode(hashlib.sha256(chave.asbytes()).digest()).decode().rstrip("=")


def configuracao() -> dict:
    cfg = {
        "host": os.getenv("RISCOZERO_SFTP_HOST", "").strip(),
        "porta": int(os.getenv("RISCOZERO_SFTP_PORTA", "22") or 22),
        "usuario": os.getenv("RISCOZERO_SFTP_USUARIO", "").strip(),
        "senha": os.getenv("RISCOZERO_SFTP_SENHA", ""),
        "pasta": os.getenv("RISCOZERO_SFTP_PASTA", "/").strip() or "/",
        "fingerprint": os.getenv("RISCOZERO_SFTP_FINGERPRINT", "").strip().removeprefix("SHA256:"),
    }
    faltam = [n for n in ("host", "usuario", "senha", "fingerprint") if not cfg[n]]
    if faltam:
        raise ErroRiscoZero("SFTP da Risco Zero não configurado no servidor (faltam: "
                            + ", ".join(f"RISCOZERO_SFTP_{n.upper()}" for n in faltam) + ").")
    return cfg


def enviar_sftp(arquivos: list, cfg: dict) -> None:
    """Grava cada (nome, bytes) na pasta do SFTP. Sobe com sufixo .filepart e renomeia no fim,
    para o processamento da Risco Zero nunca pegar um arquivo pela metade."""
    import paramiko

    try:
        sock = socket.create_connection((cfg["host"], cfg["porta"]), timeout=TIMEOUT)
    except OSError as exc:
        raise ErroRiscoZero(f"Não consegui conectar ao SFTP da Risco Zero: {exc}") from exc
    transporte = paramiko.Transport(sock)
    try:
        transporte.banner_timeout = transporte.auth_timeout = TIMEOUT
        transporte.start_client(timeout=TIMEOUT)
        recebida = fingerprint(transporte.get_remote_server_key())
        if recebida != cfg["fingerprint"]:
            raise ErroRiscoZero(f"A chave do servidor SFTP mudou (recebida SHA256:{recebida}). "
                                "Envio cancelado; confirme com a Risco Zero antes de atualizar a configuração.")
        try:
            transporte.auth_password(cfg["usuario"], cfg["senha"])
        except paramiko.AuthenticationException as exc:
            raise ErroRiscoZero("O SFTP da Risco Zero recusou o usuário ou a senha.") from exc
        sftp = paramiko.SFTPClient.from_transport(transporte)
        sftp.get_channel().settimeout(TIMEOUT)
        pasta = cfg["pasta"].rstrip("/")
        for nome, conteudo in arquivos:
            destino = f"{pasta}/{nome}"
            sftp.putfo(io.BytesIO(conteudo), destino + ".filepart", confirm=True)
            sftp.posix_rename(destino + ".filepart", destino)
        sftp.close()
    except paramiko.SSHException as exc:
        raise ErroRiscoZero(f"Falha na conexão SFTP com a Risco Zero: {exc}") from exc
    finally:
        transporte.close()


def resolver_data(valor, hoje: date) -> date:
    """Aceita 'AAAA-MM-DD' ou 'hoje' (data do dia da execução, horário de Brasília)."""
    if isinstance(valor, date):
        return valor
    if str(valor).strip().lower() == "hoje":
        return hoje
    try:
        return date.fromisoformat(str(valor))
    except ValueError as exc:
        raise ErroRiscoZero(f"Data inválida: {valor!r}.") from exc


def executar(parametros: dict, consultar: Callable = _consultar, enviar: Callable = enviar_sftp,
             agora: Optional[datetime] = None) -> dict:
    """Gera os arquivos das filiais pedidas e envia todos numa conexão. Devolve o resumo."""
    agora = agora or datetime.now(BRASILIA_TZ)
    filiais = [str(f) for f in (parametros.get("filiais") or FILIAIS)]
    invalidas = [f for f in filiais if f not in FILIAIS]
    if invalidas:
        raise ErroRiscoZero(f"Filial desconhecida: {', '.join(invalidas)}.")
    inicio = resolver_data(parametros.get("DTEMISSAO_INICIAL", "2025-07-31"), agora.date())
    fim = resolver_data(parametros.get("DTEMISSAO_FINAL", "hoje"), agora.date())
    num_dias = int(parametros.get("NUM_DIAS", 7))
    if inicio > fim:
        raise ErroRiscoZero("A data inicial de emissão é posterior à final.")
    cfg = configuracao()
    arquivos, resumo = [], []
    for filial in filiais:
        nome, conteudo, linhas = gerar(filial, inicio, fim, num_dias, consultar, agora)
        arquivos.append((nome, conteudo))
        resumo.append({"filial": filial, "arquivo": nome, "linhas": linhas, "tamanho_kb": round(len(conteudo) / 1024)})
    enviar(arquivos, cfg)
    return {
        "enviados": len(arquivos),
        "pasta": cfg["pasta"],
        "periodo_emissao": f"{inicio:%d/%m/%Y} a {fim:%d/%m/%Y}",
        "alterados_nos_ultimos_dias": num_dias,
        "arquivos": resumo,
    }
