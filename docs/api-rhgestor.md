# Envio de CSVs ao RHGestor (Sólides)

Router `routers/rhgestor.py` (prefixo `/RHGestor`, tag **RHGestor**). Envia arquivos `.csv` à API própria da Sólides (`POST /api/fileimport`), valida antes de enviar e guarda o histórico no Postgres. Lógica de validação/conversão em `classes/rhgestor_csv.py`; cabeçalhos oficiais em `classes/rhgestor_layouts.py`.

## Permissão

Escopo **`rhgestor:importar`** (catálogo em `auth/scopes.py`). Cobre as três rotas. Para dar acesso a um usuário restrito (ex.: contabilidade), crie em `/admin` um papel só com esse escopo e atribua ao usuário. Papéis existentes (ex.: Admin) **não** ganham o escopo sozinhos: adicione-o no `/admin`.

A documentação `/docs` já fica atrás de login próprio (ver `docs/api-doc-visibilidade.md`); o projeto não filtra operações por escopo, então o Swagger mostra as rotas a quem logar nele, mas só executa com o escopo.

Para uso no dia a dia, as mesmas rotas estão na **Central de envios** (`/Envios`), que aceita vários arquivos
de uma vez e mostra os resumos em tabelas. Ver `docs/central-de-envios.md`.

## Credenciais (somente variáveis de ambiente)

| Variável | Uso |
|---|---|
| `RHGESTOR_EMAIL_TESTE`, `RHGESTOR_KEY_TESTE` | base de testes (padrão de `ambiente`) |
| `RHGESTOR_EMAIL_PRODUCAO`, `RHGESTOR_KEY_PRODUCAO` | base de produção; sem elas, `ambiente=producao` devolve 400 |
| `RHGESTOR_BASE_URL` | opcional; padrão `https://apisecure.rhgestor.com.br` (a mesma URL serve teste e produção: quem decide a base é a credencial) |

Local: preencha o `.env` (ignorado pelo git). Produção: cadastre as variáveis na stack do Portainer. A chave nunca é gravada em log, resposta ou histórico.

## Rotas

Layouts: `colaboradores` (101), `ferias` (202), `atestados` (303), `financeiro` (404).

### `POST /RHGestor/Validar/{layout}` — não envia nada
Multipart com `file`. Devolve `valido`, `linhas`, `total_erros`, `total_alertas`, `resumo` (contagem por tipo) e `problemas` (`nivel` erro/alerta, `codigo`, `linha`, `campo`, `mensagem`; até 1000, `truncado` indica corte). Linha 1 é o cabeçalho.

- Todos os layouts: UTF-8, separador `;`, cabeçalho idêntico ao guia, número de colunas por linha.
- `colaboradores`: CODIGO numérico, ≤10 dígitos e único; datas `dd/mm/aaaa` válidas; SEXO `M`/`F`; tamanhos máximos de `explic_colab.txt` (erros). **Alertas:** acentos, salário fora de 15 dígitos, CEP/CPF fora do formato pontuado, telefone só com dígitos, BOM.
- `converter=true` (só colaboradores): valida o arquivo já convertido e lista o que mudou.

### `POST /RHGestor/Importar/{layout}?ambiente=teste|producao&converter=false`
Multipart com `file`. Autentica na Sólides, envia `layout` + `file` sem alterar o arquivo e devolve a resposta dela em `resposta_solides` (200 se a Sólides respondeu `success`; 502 caso contrário). A Sólides não informa linhas nem erros por linha — valide antes. Não bloqueia por erros de validação.

### `GET /RHGestor/Historico?layout=&ambiente=&sucesso=&limit=50&offset=0`
Mais recentes primeiro: data/hora, usuário, layout, ambiente, arquivo, tamanho, linhas, convertido, HTTP status, sucesso e mensagem. Tabela `rhgestor_envio` (migração `0004`, aplicada pelo `entrypoint.sh` no próximo deploy).

## Conversões (`converter=true`, desligadas por padrão, só colaboradores)

1. **CODIGO** e **SUPERIOR_IMEDIATO** (se preenchido): `COD_EMPRESA` com 3 dígitos + código com 7 dígitos, zeros à esquerda (`65` + `4065` → `0650004065`). O superior usa o `COD_EMPRESA` da própria linha. Erro (422, nada é enviado) se não numérico, se o arquivo já parecer convertido (código >7 ou empresa >3 dígitos) ou se houver CODIGO duplicado após concatenar.
2. **Acentos** removidos de todos os campos (NFKD sem marcas combinantes).
3. **SALARIO_NOMINAL, MINIMO_GARANTIDO, MEDIA_GANHO_VARIAVEIS**: `1621,00` → `000000000162100`; vazio continua vazio.

Não converte CEP, CPF, telefone nem CNPJ (aguardando orientação da Sólides). Preserva cabeçalho, ordem, `;`, UTF-8 sem BOM e o tipo de quebra de linha. A resposta traz `conversao.alteracoes` (campo, regra, quantidade).

## Testes

```powershell
uv run pytest
```

Usam só CSV sintético e a Sólides simulada (nenhum envio real).

## Gerar o layout 101 a partir do Fortes AC

`POST /RHGestor/Fortes/Colaboradores` (escopo `rhgestor:importar`). Não grava no banco nem envia à Sólides.

### 1. Exportar no Fortes

| Arquivo | Onde | Cuidados |
|---|---|---|
| Empregados (um por empresa) | Empregados > Relatórios (F6) > Listagem de Empregados > **Exportar** | Marcar **todas** as colunas. O nome termina no código da empresa: `... - 0065.csv` |
| Dependentes (um por empresa) | Relatórios > Empregados > Salário Família/Dependentes > Dependentes > Visualizar > **Salvar** | Período de admissão desde 01/01/1980, formato **.xls** (prefira; `.xlsx` também é aceito), páginas **Tudo** |

No acesso pelo navegador (RDWeb), o `.xls` pode ser salvo direto em `Unidade Virtual > Downloads`.
O `.xlsx` precisava ser salvo em Documentos no servidor e copiado depois.

### 2. Gerar, conferir e enviar

1. `Fortes/Colaboradores?relatorio=true` com os arquivos: confira totais e pendências.
2. Repita sem `relatorio` para baixar o CSV.
3. `Importar/colaboradores?ambiente=teste`, **sem** `converter` (o arquivo já sai convertido).

`referencia` é um layout 101 já aceito: o código de horário não vem na exportação do Fortes.

Os dados de vários filhos vão separados por `|` (padrão de `separador_filhos`), como a Sólides pede.

### Pendências do relatório

| Pendência | O que significa |
|---|---|
| `tem_filhos_mas_sem_arquivo_de_dependentes` | Falta o `.xls` da empresa; os campos dos filhos saem vazios |
| `quantidade_de_filhos_divergente` | O cadastro e o relatório de dependentes não batem |
| `filho_sem_cpf` | CPF vazio ou zerado no Fortes |
| `sem_codigo_de_horario` | Jornada que não está na referência |
| `categoria_diferente_de_empregado` | Ex.: diretor sem vínculo; hoje segue como `Celetista` |
| `motivo_admissao_desconhecido`, `escolaridade_desconhecida`, `sem_pais`, `cpf_repetido` | Conferir no Fortes |

### Limites conhecidos

* A exportação testada traz só ativos. Desligamentos (`DTRESCISAO`) ainda não foram testados com arquivo real.
* A validação aponta `TAMANHO` em `ESCALA_COLABORADOR`, `CARTEIRA_HABILITACAO` e nomes de departamento,
  como na carga já aceita pela Sólides.
* Os dados das empresas estão em `classes/rhgestor_fortes.py`; empresa nova exige incluir o código.

## Gerar o layout 202 (férias) a partir do Fortes AC

`POST /RHGestor/Fortes/Ferias` (escopo `rhgestor:importar`). Não grava no banco nem envia à Sólides.

* **Exportar:** Relatórios > Férias > **Previsão** (Referência = data do envio, Nº de meses limite = 11,
  "Não" na pergunta do período concessivo) > Imprimir > **Salvar** em `.xls` (ou `.xlsx`), um arquivo por empresa.
* **Enviar à rota:** os arquivos em `ferias` e o layout 101 gerado na mesma data em `colaboradores`
  (de lá vêm código, nome, setor e função, que precisam ser iguais aos do layout 101).
* **Regras:** uma linha por período em aberto; `SEQUENCIA` é o ano de início do período; `QTDE_DIAS` é o saldo
  a gozar (`Restam`), e períodos sem saldo não entram; `PRAZO_DE_GOZO` é a data limite. `SETOR` usa
  `NOME_SETOR` ou, se vazio, `NOME_DEPARTAMENTO`. Programação, pagamento, abono e faltas ficam vazios.
* `incluir_em_andamento=false` deixa de fora os períodos aquisitivos que ainda não terminaram.
* **Pendências:** `periodo_vencido` (data limite anterior à referência), `colaborador_fora_do_layout_101`
  (admitido depois da exportação de empregados; exporte tudo no mesmo dia) e `saldo_nao_inteiro`.

## Recebimento da contabilidade (`/Solides/api`)

Router `routers/solides_recebimento.py`. A contabilidade, que enviava direto à Sólides, aponta a integração
para a GA-API trocando **só o endereço base e a credencial**; o formato dos pedidos é o mesmo da Sólides.
Nada é repassado à Sólides: o arquivo fica guardado para o RH tratar, validar e enviar pela Central de envios.

| | Sólides | GA-API |
|---|---|---|
| Endereço base | `https://apisecure.rhgestor.com.br` | `https://gaapi.grupoastoria.com.br/Solides` |
| Autenticação | `POST /api/auth` `{"email", "key"}` | igual; `email` = usuário da GA-API (ou o e-mail cadastrado nele), `key` = senha |
| Envio | `POST /api/fileimport`, Bearer, multipart `layout` + `file` | igual |
| Resposta | `{"Status", "Message", "Data"}` | igual; `Data.Protocolo` é o número do recebimento |

* **Acesso:** escopo **`rhgestor:receber`**, que só deixa entregar arquivos (não lê nada, não envia à Sólides).
  Crie em `/admin` um papel só com ele e um usuário para a contabilidade. Usuários sem esse escopo não recebem token.
* **Aceita sempre:** qualquer código de layout e qualquer conteúdo (CSV ou não), até 25 MB. Os problemas do
  arquivo ficam para o RH; o remetente só vê erro se o arquivo vier vazio, sem layout ou sem token válido.
* **Registro:** tabela `rhgestor_recebido` (migração `0006`): data, usuário, layout, arquivo, tamanho, linhas,
  SHA-256 e `duplicado_de` (mesmo conteúdo já recebido antes).
* **Retenção:** depois de `RHGESTOR_RECEBIDOS_DIAS` dias (padrão 90) o conteúdo é apagado e só o registro fica.
* **Na Central de envios:** "Arquivos recebidos da contabilidade" (escopo `rhgestor:importar`) lista os
  recebimentos e baixa cada arquivo (`GET /RHGestor/Recebidos` e `GET /RHGestor/Recebidos/{id}/arquivo`).

Teste rápido (troque usuário e senha):

```bash
TOKEN=$(curl -s -X POST https://gaapi.grupoastoria.com.br/Solides/api/auth \
  -H 'Content-Type: application/json' -d '{"email":"USUARIO","key":"SENHA"}' | jq -r .Data.Token)
curl -s -X POST https://gaapi.grupoastoria.com.br/Solides/api/fileimport \
  -H "Authorization: Bearer $TOKEN" -F layout=101 -F file=@colaboradores.csv
```

## Preparo automático dos recebidos (modo assistido)

O agendador da API junta os arquivos que a contabilidade entregou e monta um arquivo por layout,
já convertido e validado (`routers/rhgestor_preparo.py`, regras em `classes/rhgestor_auto.py`).

* **Quando:** `RHGESTOR_PREPARO_ESPERA_MIN` minutos (padrão 30) depois do último arquivo recebido,
  para dar tempo de chegarem os das 6 empresas. Na Central, "Preparar agora" não espera.
* **O que reconhece:**
  * arquivos já no layout da Sólides (101, 202, 303, 404), pelo cabeçalho. Vários do mesmo layout viram um só;
    no 101, o mesmo CODIGO fica com a versão mais nova. Códigos de até 7 dígitos recebem o prefixo da empresa
    (mesma conversão do `converter=true`);
  * relatórios do Fortes: Listagem de Empregados (.csv, nome terminando no código da empresa),
    Listagem de Dependentes e Férias Previstas (.xls/.xlsx). As férias usam o 101 do mesmo lote ou o último preparado;
  * o resto fica como "Formato não reconhecido", para ajustarmos a regra.
* **Situações:** pronto, bloqueado (erro grave de validação ou pendência que impede o envio), repetido (igual a um já
  enviado; a Sólides descartaria), não reconhecido, enviado, substituído (chegou um mais novo do mesmo layout), descartado.
* **Envio:** por padrão só com o clique na Central ("Arquivos preparados para a Sólides"), colaboradores antes de férias.
  `RHGESTOR_ENVIO_AUTOMATICO=teste` ou `producao` envia sozinho os prontos (uma tentativa automática por arquivo).
  Ligar só depois de alguns ciclos conferidos.
* **Retenção:** o conteúdo dos preparados segue o mesmo prazo dos recebidos (`RHGESTOR_RECEBIDOS_DIAS`).

| Rota | O que faz |
|---|---|
| `GET /RHGestor/Preparados` | lista os preparados |
| `GET /RHGestor/Preparados/{id}` | detalhe com a validação e as pendências |
| `GET /RHGestor/Preparados/{id}/arquivo` | baixa o CSV |
| `POST /RHGestor/Preparar` | prepara agora o que estiver pendente |
| `POST /RHGestor/Preparados/{id}/Enviar?ambiente=teste\|producao` | envia um pronto (grava no histórico) |
| `POST /RHGestor/Preparados/{id}/Descartar` | descarta |

Todas pedem o escopo `rhgestor:importar`. O que ainda não existe: tratamento do financeiro (404) fora do layout
da Sólides e de qualquer formato próprio da contabilidade; ajustar quando chegarem os primeiros arquivos.
