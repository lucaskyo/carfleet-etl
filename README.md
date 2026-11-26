# Car fleet ETL 🚗

![Python](https://img.shields.io/badge/python-%233670A0.svg?style=for-the-badge&logo=python&logoColor=ffdd54)
![Pandas](https://img.shields.io/badge/Pandas-%23150458.svg?style=for-the-badge&logo=pandas&logoColor=white)
![Pytest](https://img.shields.io/badge/pytest-%23ffffff.svg?style=for-the-badge&logo=pytest&logoColor=2f9fe3)
![SQLite](https://img.shields.io/badge/sqlite-%2307405e.svg?style=for-the-badge&logo=sqlite&logoColor=white)

Pipeline ETL em Python para coletar respostas de um Google Forms armazenadas no Google Sheets, validar e normalizar os dados, persistir os registros em SQLite e, opcionalmente, acrescentá-los a uma planilha Excel de controle da frota.

## Arquitetura e fluxo

Uma execução normal segue esta sequência:

1. Lê a configuração do ambiente e do arquivo `.env`.
2. Busca a primeira aba da planilha Google ou a aba definida em `GOOGLE_ABA`. A extração repete falhas transitórias até três vezes, com espera crescente.
3. Converte cada resposta para o modelo interno, separando modelo e placa quando o campo `Carro` contém ambos (por exemplo, `modelo_carro ABC-1A23`).
4. Valida campos, formatos, datas, placas, quilometragem e consistência dos registros do mesmo veículo dentro do lote.
5. Em execução normal, inicializa o SQLite, cria um backup diário, importa a relação de responsáveis/setores e veículos/modelos e persiste registros aceitos e rejeitados.
6. Com `--exportar-excel`, acrescenta as respostas válidas à planilha de controle, mantendo o formato de data encontrado nas linhas existentes.

`--dry-run` executa extração e validação, mas não abre nem altera o banco, importa a planilha de relação ou exporta registros. A execução ainda escreve logs em `logs/etl.log`.

## Requisitos

- Python 3.11 ou superior.
- Google Sheets API e Google Drive API habilitadas no projeto Google Cloud.
- Credencial de conta de serviço com acesso de leitura à planilha de respostas.
- Arquivo Excel de relação/destino quando for usar o enriquecimento ou a exportação Excel.

## Instalação

No PowerShell, na pasta do projeto:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Baixe a chave JSON da conta de serviço como `credenciais.json`, mantenha-a fora do controle de versão e compartilhe a planilha Google com o e-mail da conta de serviço. Configure os valores de ambiente descritos abaixo antes de executar. Não publique a chave JSON nem o arquivo `.env`.

## Configuração

As variáveis são lidas de `.env` e podem ser substituídas por variáveis de ambiente do processo.

| Variável | Padrão | Finalidade |
| --- | --- | --- |
| `GOOGLE_CREDENCIAIS` | `credenciais.json` | Caminho para a chave JSON da conta de serviço. |
| `GOOGLE_SHEET_ID` | Vazio | ID da planilha Google que contém respostas do Forms. |
| `GOOGLE_ABA` | Vazio | Nome da aba, vazio usa a primeira aba. |
| `DB_PATH` | `dados/frota.db` | Caminho do banco SQLite. |
| `LIMITE_SALTO_KM` | `3000` | Maior aumento de KM aceito entre registros do mesmo veículo no lote. |
| `AUTO_CADASTRAR_VEICULO` | `true` | Permite cadastrar placas ainda desconhecidas. |
| `EXCEL_RELACAO` | Caminho Windows definido em `settings.py` | Planilha cujo cadastro fornece responsáveis/setores e placas/modelos. Vazio desativa a importação da relação. |
| `EXCEL_DESTINO` | Caminho Windows definido em `settings.py` | Arquivo Excel atualizado por `--exportar-excel`. |

`EXCEL_RELACAO` e `EXCEL_DESTINO` podem apontar para o mesmo arquivo. Os caminhos devem existir e ser graváveis conforme a operação; mantenha o arquivo fechado no Excel durante a exportação para evitar bloqueios.

## Cabeçalhos da planilha de respostas

O ETL localiza os dados pelos **nomes dos cabeçalhos**, não pela posição das
colunas. Portanto, você pode mudar a ordem das perguntas/colunas no Forms ou na
planilha sem alterar o código, desde que os cabeçalhos mantenham os nomes
configurados.

O mapeamento fica em `COLUNAS`, no arquivo `src/frota_etl/settings.py`. Por
padrão, os cabeçalhos esperados são:

| Campo usado pelo ETL | Cabeçalho esperado na planilha |
| --- | --- |
| Data e hora | `Carimbo de data/hora` |
| Responsável | `Responsável` |
| Cidade | `Cidade` |
| Quilometragem | `Quilometragem` |
| Veículo | `Carro` ou `Placa` |
| Setor | `Setor` (opcional) |
| Modelo | `Modelo do veículo` (opcional) |

O programa **não interpreta automaticamente cabeçalhos renomeados nem tenta
adivinhar qual coluna representa cada informação**. Se uma pergunta for
renomeada e o cabeçalho da planilha mudar, atualize o valor correspondente em
`COLUNAS` no `settings.py`. Caso contrário, a extração apresentará erro
indicando os cabeçalhos obrigatórios ausentes e os que foram encontrados.

O valor de `Carro` pode reunir modelo e placa, por exemplo `modelo_carro ABC-1A23`;
nesse caso, o ETL separa os dois valores. Se houver uma coluna `Placa`
preenchida, ela tem precedência. `Carro` e `Placa` são alternativas: basta que
um desses cabeçalhos exista na planilha.

## Execução

```powershell
py main.py
py main.py --dry-run
py main.py --exportar-excel
py main.py --help
```

Também é possível executar o pacote:

```powershell
$env:PYTHONPATH = "src"
py -m frota_etl
```

Uma execução sem argumentos carrega os registros no SQLite. `--exportar-excel`
faz a mesma carga e também acrescenta registros na planilha de controle.
`--dry-run` não grava dados e não deve ser combinado com execução de carga.
Erros são registrados no log e retornam código de saída `1`; sucesso retorna
`0`.

## Contrato de dados e validações

- Data/hora do formulário: `DD/MM/AAAA HH:MM:SS`; datas mais de um dia no
  futuro são rejeitadas.
- Placas: formatos brasileiro antigo (`ABC1234`) e Mercosul (`ABC1D23`),
  normalizados para maiúsculas sem separadores.
- Quilometragem: número inteiro não negativo; ponto de milhar é aceito e
  removido (por exemplo, `12.345`). Valores decimais não são aceitos.
- Responsáveis e cidades têm espaços normalizados e capitalização padronizada.
- Para cada veículo no lote, quilometragem decrescente ou salto acima de
  `LIMITE_SALTO_KM` rejeita o registro posterior.
- A chave idempotente do banco é `id_origem`, formada pelo timestamp original e
  pela placa normalizada. Ela impede reinserir a mesma resposta na tabela de
  registros.

Respostas inválidas são mantidas em `registros_rejeitados`, junto com os dados
originais e o motivo da rejeição. A tabela `registros` contém apenas registros
aceitos. O schema também mantém os cadastros `veiculos` e `motoristas`; a
relação Excel atualiza o setor de cada responsável e o modelo associado a
cada placa antes da carga.

## Banco e saída Excel

O SQLite usa `dados/frota.db` por padrão. A view `vw_registros` disponibiliza
`placa`, `modelo`, `responsavel`, `setor`, `cidade`, `km` e `data_hora`.

Antes da carga normal é criado um backup diário em `backups/`; são mantidos os
14 backups mais recentes. Logs rotativos são gravados em `logs/etl.log`.

A exportação Excel usa a primeira aba da planilha destino e procura os cabeçalhos nas primeiras 20 linhas. Ela preenche Data, Placa, Modelo, Responsável, Setor, KM Atual e Cidades. 

A coluna Descrição (e qualquer outra coluna não mapeada) não é modificada. O formato numérico da data é copiado da primeira célula de data já preenchida. A exportação ignora linhas inválidas e evita duplicatas usando data, placa, quilometragem e responsável.

## Testes e validação local

```powershell
py -m pytest -q
py -m compileall -q src tests
```

Os testes cobrem normalização e validação dos registros, carga dos setores e modelos, schema da view sem colunas de diferenças de KM, exportação Excel e o comportamento sem gravação do `--dry-run`.

## 📁 Estrutura do projeto

```text
main.py                         Launcher para Windows/Python
src/frota_etl/
  __main__.py                   Entrada para `python -m frota_etl`
  main.py                       CLI, orquestração e exportação Excel
  settings.py                   Variáveis de ambiente e nomes de colunas
  extract.py                    Extração do Google Sheets com retry
  transform.py                  Normalização e validação pura
  database.py                   Schema SQLite, relação Excel e backups
  load.py                       Carga transacional e idempotente
tests/
  test_transform.py             Testes de transformação
  test_database.py              Testes do banco, relação e carga
  test_export.py                Testes da exportação Excel
  test_main.py                  Testes de orquestração e dry-run
```
