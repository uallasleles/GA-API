# Central de envios

Página única para gerar e enviar arquivos pela GA-API sem usar o Swagger:
`https://gaapi.grupoastoria.com.br/Envios`.

* **Login:** o mesmo usuário e senha da API (`/Auth/token`). O token fica só na aba do navegador
  e expira junto com o da API; ao expirar, a página volta ao login.
* **O que cada pessoa vê:** só os processos cujo escopo está nos papéis do usuário. `admin` vê todos.
  A rota chamada continua conferindo a própria permissão.
* **Arquivos:** os campos de arquivo aceitam vários de uma vez (Ctrl+A na pasta) ou arrastar e soltar.
* **Resultado:** resumos aparecem em tabelas (com a resposta completa logo abaixo); arquivos são baixados
  automaticamente e ficam com um link para baixar de novo.
* **Base oficial:** processos com `confirmar` exigem marcar uma confirmação antes do envio.

## Processos

| Área | Processo | Rota | Escopo |
|---|---|---|---|
| Sólides | Gerar colaboradores a partir do Fortes | `POST /RHGestor/Fortes/Colaboradores` | `rhgestor:importar` |
| Sólides | Gerar férias a partir do Fortes | `POST /RHGestor/Fortes/Ferias` | `rhgestor:importar` |
| Sólides | Validar arquivo | `POST /RHGestor/Validar/{layout}` | `rhgestor:importar` |
| Sólides | Enviar arquivo à Sólides | `POST /RHGestor/Importar/{layout}` | `rhgestor:importar` |
| Risco Zero | Enviar contas a receber (SFTP), com agendamento | `POST /RiscoZero/Enviar` | `riscozero:exportar` |
| Risco Zero | Baixar contas a receber | `GET /Financeiro/export_risco_zero/download` | `riscozero:exportar` |

Para usar o Risco Zero, inclua o escopo `riscozero:exportar` no papel em `/admin`. A rota de download
continua sem autenticação, como antes; o escopo só controla quem a vê na página.

## Risco Zero por SFTP

Gera um CSV por filial (1, 2, 12 e 13), no formato da rota de download e com o nome `CNPJ_data_hora.csv`,
e grava todos na pasta do SFTP numa conexão só. Cada arquivo sobe como `.filepart` e é renomeado no fim,
para o processamento da Risco Zero nunca pegar arquivo pela metade.

Variáveis de ambiente (Portainer):

| Variável | Valor |
|---|---|
| `RISCOZERO_SFTP_HOST` | endereço do SFTP (o mesmo do WinSCP) |
| `RISCOZERO_SFTP_PORTA` | porta (a do WinSCP; padrão 22) |
| `RISCOZERO_SFTP_USUARIO` / `RISCOZERO_SFTP_SENHA` | credencial da Risco Zero |
| `RISCOZERO_SFTP_PASTA` | pasta de destino (padrão `/`) |
| `RISCOZERO_SFTP_FINGERPRINT` | impressão digital SHA-256 da chave do servidor, como o WinSCP mostra |

Se a chave do servidor mudar, o envio é cancelado com aviso: confirme com a Risco Zero antes de
atualizar a impressão digital.

## Agendamentos

Processos com `tarefa` no catálogo podem ser agendados na própria página: primeira execução, repetição
(uma vez, todo dia, toda semana, todo mês) e os valores do formulário. Datas com `padrao="hoje"` podem ser
gravadas como "data do dia", resolvida em cada execução. Horários são de Brasília.

* O agendador roda dentro da API e confere a cada minuto (`envios/agendador.py`). O serviço tem uma réplica
  só; mesmo assim, cada agendamento é reservado no banco antes de rodar, para não executar duas vezes.
* Se a API estiver fora do ar no horário, o envio roda assim que ela voltar, uma vez só, e a agenda segue.
* Ao reativar um agendamento pausado, ele não dispara o que ficou para trás.
* Toda execução (manual ou agendada) fica em `envio_execucao` e aparece em "Últimas execuções".
* `ENVIOS_AGENDADOR=0` desliga o agendador (os agendamentos ficam guardados).

## Incluir um processo

Acrescente uma entrada em `PROCESSOS` (`envios/catalogo.py`) apontando para uma rota que já exista.
A página monta o formulário sozinha. Os tipos de campo são `arquivos` (vários), `arquivo`, `opcoes`,
`booleano`, `data` (padrão: hoje), `numero` e `texto`; `onde` é `query` ou `path` (arquivos vão no corpo).
`previa` cria o botão "Conferir (só o resumo)" e `confirmar` cria a trava antes do envio.

O teste `tests/test_envios.py` confere que cada processo aponta para uma rota e parâmetros existentes e
que o escopo está em `auth/scopes.py`.

Para um processo novo poder ser agendado, crie a função em `envios/tarefas.py` (`TAREFAS`), que recebe os
parâmetros e devolve o resumo, e aponte `tarefa` para ela no catálogo.
