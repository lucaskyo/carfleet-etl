# Carfleet ETL 🚗

![Python](https://img.shields.io/badge/python-%233670A0.svg?style=for-the-badge&logo=python&logoColor=ffdd54)
![Pandas](https://img.shields.io/badge/Pandas-%23150458.svg?style=for-the-badge&logo=pandas&logoColor=white)
![SQLite](https://img.shields.io/badge/sqlite-%2307405e.svg?style=for-the-badge&logo=sqlite&logoColor=white)
![Pytest](https://img.shields.io/badge/pytest-%23ffffff.svg?style=for-the-badge&logo=pytest&logoColor=2f9fe3)
![GitHub Actions](https://img.shields.io/badge/github%20actions-%232671E5.svg?style=for-the-badge&logo=githubactions&logoColor=white)

Aplicação Python que lê respostas de um Google Sheets, normaliza e valida os dados de uso dos veículos, grava registros aceitos e rejeitados em SQLite e, se solicitado, acrescenta os registros aceitos a uma planilha Excel de controle. O código acessa diretamente o Sheets; a origem dos dados e uma eventual integração com Google Forms são externas a este repositório.

## Como funciona

Uma execução normal segue estas etapas:

1. Carrega as opções do arquivo `.env` e do ambiente do processo. Se uma opção existir nos dois lugares, prevalece a variável do processo.
2. Autentica no Google Sheets com uma conta de serviço, abre a planilha configurada e lê a aba selecionada.
3. Na leitura incremental, compara a planilha com a marca d'água gravada no banco e consulta apenas o intervalo necessário, com uma margem configurável.
4. Normaliza cada resposta e verifica campos obrigatórios, data, placa, quilometragem e consistência do KM por veículo.
5. Em execução normal, inicializa ou migra o banco, cria o backup diário se ainda não existir, importa a relação Excel configurada e carrega aceitos, rejeitados e marca d'água.
6. Com `--exportar-excel`, acrescenta também os registros válidos à planilha de controle.

O modo `--dry-run` executa a leitura e as validações sem criar ou alterar o banco, importar a relação Excel, criar backups ou exportar. Se já existir um banco configurado, abre-o apenas para leitura para consultar a marca d'água, os IDs já processados e as referências de KM. O modo ainda grava logs.

## Requisitos e instalação

- Python 3.10 ou superior.
- A API Google Sheets ativada no projeto Google Cloud.
- Chave JSON de uma conta de serviço com acesso à planilha de respostas.
- Arquivo Excel de relação e/ou destino, caso se use a importação da relação ou a exportação Excel.

No PowerShell, na pasta do projeto:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edite `.env` e preencha, no mínimo, `GOOGLE_SHEET_ID` e os caminhos necessários para o seu uso. Guarde a chave JSON em `credenciais.json` (ou configure outro caminho em `GOOGLE_CREDENCIAIS`) e compartilhe a planilha com o e-mail da conta de serviço. `.env` e `credenciais.json` são ignorados pelo Git: não os publique nem inclua segredos no repositório.

## Configuração

O arquivo `.env.example` contém os valores iniciais sugeridos. Os caminhos relativos são interpretados a partir da pasta de trabalho atual; execute os comandos a partir da raiz do projeto ou configure caminhos absolutos.

| Variável | Valor em `.env.example` | Descrição |
| --- | --- | --- |
| `GOOGLE_CREDENCIAIS` | `credenciais.json` | Caminho para a chave JSON da conta de serviço. |
| `GOOGLE_SHEET_ID` | vazio | ID da planilha Google com as respostas. É necessário configurar. |
| `GOOGLE_ABA` | vazio | Aba a consultar. Vazio seleciona a primeira aba da planilha. |
| `DB_PATH` | `dados/frota.db` | Caminho do banco SQLite. |
| `LIMITE_SALTO_KM` | `3000` | Aumento máximo de KM permitido entre referências consecutivas do mesmo veículo. |
| `AUTO_CADASTRAR_VEICULO` | `true` | Se `false`, placas que ainda não constem no cadastro são rejeitadas. |
| `EXCEL_RELACAO` | vazio | Planilha opcional para importar setores de responsáveis e modelos de veículos. |
| `EXCEL_DESTINO` | vazio | Planilha de controle atualizada por `--exportar-excel`. |
| `MARGEM_LINHAS` | `50` | Número de linhas anteriores à marca d'água incluídas na leitura incremental. |

Para valores booleanos, `1`, `true`, `sim` e `yes` (sem distinção entre maiúsculas e minúsculas) significam verdadeiro; outros valores significam falso. Os fallbacks usados pelo código quando uma variável não está definida são: credenciais/ID/aba vazios, `DB_PATH` igual a `.` (não é um destino de banco válido), limite de KM `3000`, autocadastro ativo, caminhos Excel vazios e margem `50`. Por isso, copie o `.env.example` e configure as variáveis para a execução em vez de depender dos fallbacks.

`EXCEL_RELACAO` e `EXCEL_DESTINO` podem apontar para o mesmo arquivo. O arquivo de destino deve existir e estar fechado no Excel durante a exportação; caso contrário, a gravação pode falhar.

## Formato da folha de respostas

Os cabeçalhos são comparados pelo nome exato definido no dicionário `COLUNAS` em `src/frota_etl/settings.py`, não pela posição da coluna. O mapeamento padrão é:

| Informação | Cabeçalho padrão | Obrigatório |
| --- | --- | --- |
| Data e hora da resposta | `Carimbo de data/hora` | Sim |
| Responsável | `Responsável` | Sim |
| Cidade | `Cidade` | Sim |
| Quilometragem | `Quilometragem` | Sim |
| Veículo | `Carro` ou `Placa` | Sim: pelo menos um dos dois cabeçalhos |
| Setor | `Setor` | Não |
| Modelo | `Modelo do veículo` | Não |

O ETL não adivinha cabeçalhos renomeados. Se o título de uma pergunta mudar, atualize o valor correspondente em `COLUNAS`. A ordem das colunas pode mudar sem ajuste, desde que os nomes configurados continuem presentes.

Quando a coluna `Placa` tem um valor, ele é usado. Se estiver vazia ou não existir, o programa tenta extrair uma placa do campo `Carro`; se esse texto também contiver um modelo, o restante do texto é usado como modelo, salvo se `Modelo do veículo` já estiver preenchido. Os formatos de placa aceitos são o antigo (`ABC1234`) e o Mercosul (`ABC1D23`), com espaços ou hífen opcionais.

## Execução

```powershell
py main.py
py main.py --dry-run
py main.py --completo
py main.py --exportar-excel
py main.py --help
```

Também é possível iniciar o pacote:

```powershell
$env:PYTHONPATH = "src"
py -m frota_etl
```

| Opção | Efeito |
| --- | --- |
| Sem opção | Lê de forma incremental, valida e grava no SQLite. |
| `--dry-run` | Lê e valida sem gravar no banco nem atualizar a planilha Excel. |
| `--completo` | Lê toda a planilha e reavalia rejeições anteriormente guardadas. |
| `--exportar-excel` | Faz a carga normal e acrescenta os registros válidos no Excel configurado em `EXCEL_DESTINO`. |

As opções podem ser combinadas: por exemplo, `py main.py --dry-run --completo` valida todas as respostas sem persistir alterações. O processo retorna código `0` em caso de sucesso e `1` quando ocorre uma falha; detalhes da exceção são escritos no log.

## Carga incremental e validação

### Marca d'água

A tabela `controle_carga` guarda, por planilha/aba, o número da última linha processada e o valor original do carimbo de data/hora dessa linha. A chave é `GOOGLE_SHEET_ID:GOOGLE_ABA`; quando `GOOGLE_ABA` está vazia, representa a primeira aba.

`MARGEM_LINHAS` faz com que linhas anteriores à marca também sejam relidas. Por exemplo, com marca na linha 100 e margem 50, a próxima consulta começa na linha 50 e segue até a última linha preenchida da coluna A. IDs já registrados em aceitos ou rejeitados são removidos do lote incremental, evitando reprocessar linhas repetidas pela margem.

O programa recorre à leitura completa se ainda não houver marca, se a planilha tiver menos linhas do que a marca ou se o carimbo da linha marcada tiver mudado. A comparação do carimbo verifica a linha guardada; a margem cobre alterações recentes dentro do trecho relido. `--completo` ignora a marca e consulta todas as respostas. Falhas transitórias da API são repetidas até três vezes, com esperas de 2, 4 e 8 segundos; erros permanentes, como autenticação inválida, falham sem novas tentativas.

Registros, rejeições e nova marca d'água são gravados em uma única transação. Se a carga falhar, o rollback preserva a marca anterior para que o intervalo possa ser tentado novamente. A inicialização, o backup e a importação da relação Excel acontecem antes dessa transação.

### Regras de transformação e consistência

- Campos obrigatórios vazios são rejeitados.
- A data deve seguir `DD/MM/AAAA HH:MM:SS`; datas mais de um dia no futuro são rejeitadas. Datas são guardadas no banco como `AAAA-MM-DD HH:MM:SS`.
- Placas são normalizadas para maiúsculas e sem hífen/espaços.
- O KM deve ser um inteiro não negativo. Pontos são removidos como separadores de milhar (`12.345` resulta em `12345`); valores decimais não são suportados.
- Responsável, setor e cidade têm espaços normalizados; nomes e cidades recebem capitalização padronizada.
- Para cada veículo, as respostas novas são avaliadas em ordem de data/hora. A referência inicial é o registro aceito mais recente no banco até a primeira resposta nova. O primeiro KM sem histórico estabelece a referência. KM inferior à referência ou aumento acima de `LIMITE_SALTO_KM` é rejeitado. Rejeições não avançam a referência; aceitos passam a ser a próxima. Ao carregar uma resposta retroativa, os registros posteriores do veículo são recalculados; rejeições anteriores por inconsistência de KM podem voltar a aceitos, mas rejeições por outros motivos não mudam.
- O identificador idempotente (`id_origem`) é um hash determinístico dos campos mapeados da resposta; bancos existentes continuam reconhecendo linhas já processadas com o identificador anterior.

Respostas rejeitadas são mantidas em `registros_rejeitados` com os valores recebidos (após normalização de espaços) e o motivo. No modo completo, rejeições guardadas que passem a ser válidas são inseridas como aceitos e removidas da tabela de rejeições. `--completo` é, portanto, a opção para reavaliar rejeições; a execução incremental não as reconsidera.

## Banco de dados

O banco SQLite padrão, definido em `.env.example`, é `dados/frota.db`. Na inicialização são criados ou atualizados o schema e a view, sem apagar os dados existentes. As tabelas principais são:

| Tabela | Conteúdo |
| --- | --- |
| `veiculos` | Placas, modelos e cadastro de veículos. |
| `motoristas` | Responsáveis, chave de comparação normalizada e setor cadastrado. |
| `registros` | Respostas aceitas, com referências aos cadastros de veículo e responsável. |
| `registros_rejeitados` | Respostas inválidas, valores recebidos e motivo da rejeição. |
| `controle_carga` | Marca incremental por planilha/aba. |

`vw_registros` reúne aceitos e rejeitados e expõe `placa`, `modelo`, `responsavel`, `setor`, `cidade`, `km`, `data_hora` e `rejeitado` (`0` para aceito, `1` para rejeitado). Se um ID existir nas duas tabelas de registros, a view apresenta uma linha marcada como rejeitada. A ordenação é cronológica, com datas inválidas no fim. A inicialização migra schemas legados, incluindo a coluna `setor` de motoristas e as marcas de rejeição.

O setor do cadastro do responsável prevalece sobre o setor submetido quando existir um valor cadastrado. Na ausência dele, é mantido o setor do formulário. Valores vazios ou `"."` não substituem setores válidos; a inicialização preenche setores antigos vazios quando encontra um mapeamento confiável.

## Importação e exportação Excel

### Importação da relação

Se `EXCEL_RELACAO` estiver configurado, a primeira aba do arquivo é importada antes da carga. A linha de cabeçalho deve conter `Placa`, `Responsável` e `Setor`; `Modelo` é opcional. O cadastro atualiza setores por responsável e modelos por placa. Se o arquivo não existir ou faltar algum cabeçalho obrigatório, a execução falha com erro explícito.

### Exportação para a planilha de controle

`--exportar-excel` requer um `EXCEL_DESTINO` existente. O programa usa a primeira aba, procura o cabeçalho nas primeiras 20 linhas e exige as colunas Data, Placa, Modelo, Responsável, Setor, KM (ou KM Atual) e Cidade (ou Cidades). Os cabeçalhos são identificados sem distinção entre maiúsculas/minúsculas ou acentos; Responsável é reconhecido quando o cabeçalho contém `respons`. Registros inválidos não são exportados.

Os novos valores são escritos nas colunas correspondentes, sem alterar colunas não mapeadas, como Descrição. O formato da data é copiado de uma célula que já tenha um formato Excel de data; valores existentes guardados como texto não são usados como referência. Se não houver um formato de data aplicável, é usado `dd/mm/yyyy`. A exportação evita duplicatas pela combinação de data, placa, KM e responsável; datas existentes como texto nos formatos `DD/MM/AAAA` e `AAAA-MM-DD` também são comparadas corretamente. O banco é confirmado antes de a planilha ser guardada, portanto uma falha na exportação não desfaz a carga já concluída no SQLite.

## Logs, backups e testes

- Logs são gravados em `logs/etl.log` e também enviados ao console. O arquivo gira ao atingir 1 MB e mantém até cinco arquivos anteriores.
- Antes da carga normal é criado um backup diário do banco em `backups/`. Conservam-se os 14 backups mais recentes.
- O `--dry-run` não cria backups nem modifica o banco.

Para executar os testes e verificar a sintaxe:

```powershell
py -m pytest -q
py -m compileall -q src tests
```

Os testes cobrem extração e retries, leitura incremental, transformação e validações, referências de KM, transações e marca d'água, importação da relação, migração e view do banco, exportação Excel e comportamento do `--dry-run`.

## Estrutura do projeto

```text
main.py                         Launcher para execução na raiz
src/frota_etl/
  __main__.py                   Entrada para `python -m frota_etl`
  main.py                       CLI, orquestração, logging e exportação Excel
  settings.py                   Configuração do ambiente e cabeçalhos de origem
  extract.py                    Leitura do Google Sheets, incremental e retries
  transform.py                  Normalização e validação das respostas
  database.py                   Schema SQLite, relação Excel e backups
  load.py                       Persistência transacional e idempotente
tests/
  test_database.py              Schema, cadastros, view e carga
  test_export.py                Exportação para Excel
  test_extract.py               Extração e retries
  test_incremental.py           Marca d'água, KM e reprocessamento
  test_main.py                  Orquestração e modo de simulação
  test_transform.py             Normalização e validação
```
