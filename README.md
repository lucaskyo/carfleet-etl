# Car fleet ETL 🚗

![Python](https://img.shields.io/badge/python-%233670A0.svg?style=for-the-badge&logo=python&logoColor=ffdd54)
![Pandas](https://img.shields.io/badge/Pandas-%23150458.svg?style=for-the-badge&logo=pandas&logoColor=white)
![SQLite](https://img.shields.io/badge/sqlite-%2307405e.svg?style=for-the-badge&logo=sqlite&logoColor=white)
![Pytest](https://img.shields.io/badge/pytest-%23ffffff.svg?style=for-the-badge&logo=pytest&logoColor=2f9fe3)
![GitHub Actions](https://img.shields.io/badge/github%20actions-%232671E5.svg?style=for-the-badge&logo=githubactions&logoColor=white)


Pipeline ETL em Python para coletar respostas de um Google Forms armazenadas no Google Sheets, validar e normalizar os dados, persistir os registros em SQLite e, opcionalmente, acrescentá-los a uma planilha Excel de controle da frota.

## Arquitetura e fluxo

Uma execução normal segue esta sequência:

1. Lê a configuração do ambiente e do arquivo `.env`.
2. Busca a primeira aba da planilha Google ou a aba definida em `GOOGLE_ABA`. Cada chamada à API é repetida após falhas transitórias, com três novas tentativas e esperas de 2, 4 e 8 segundos.
3. Converte cada resposta para o modelo interno, separando modelo e placa quando o campo `Carro` contém ambos (por exemplo, `modelo_carro ABC-1A23`).
4. Valida campos, formatos, datas, placas e quilometragem; cada veículo usa
   como referência o último KM registrado no SQLite antes das novas respostas.
5. Em execução normal, inicializa o SQLite, cria um backup diário, importa a relação de responsáveis/setores e veículos/modelos e persiste registros aceitos e rejeitados.
6. Com `--exportar-excel`, acrescenta as respostas válidas à planilha de controle, mantendo o formato de data encontrado nas linhas existentes.

`--dry-run` executa extração e validação sem gravar no banco, atualizar a marca d'água, importar a planilha de relação ou exportar registros. Quando o banco já existe, ele pode consultar a marca e a referência de KM em modo somente leitura. A execução ainda escreve logs em `logs/etl.log`.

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
| `LIMITE_SALTO_KM` | `3000` | Maior aumento de KM aceito entre referências consecutivas do mesmo veículo. |
| `AUTO_CADASTRAR_VEICULO` | `true` | Permite cadastrar placas ainda desconhecidas. |
| `EXCEL_RELACAO` | Caminho Windows definido em `settings.py` | Planilha cujo cadastro fornece responsáveis/setores e placas/modelos. Vazio desativa a importação da relação. |
| `EXCEL_DESTINO` | Caminho Windows definido em `settings.py` | Arquivo Excel atualizado por `--exportar-excel`. |
| `MARGEM_LINHAS` | `50` | Quantidade de linhas anteriores à marca d'água relidas no modo incremental. |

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
`--completo` ignora a marca d'água e lê todas as respostas da planilha.
`--dry-run` valida a leitura escolhida sem gravar no banco nem atualizar a marca
d'água; pode ser combinado com `--completo`. Erros são registrados no log e
retornam código de saída `1`; sucesso retorna `0`.

## Carga incremental

Por padrão, cada execução lê somente as respostas recentes. A tabela SQLite
`controle_carga` guarda, por planilha/aba (`GOOGLE_SHEET_ID:GOOGLE_ABA`), o
número da última linha processada e o valor bruto de seu carimbo de data/hora.
Após uma carga bem-sucedida, registros, rejeições e marca d'água são gravados
na mesma transação; em caso de falha, o rollback mantém a marca anterior para
que a próxima execução tente novamente o intervalo.

`MARGEM_LINHAS` controla quantas linhas anteriores à última linha processada
são relidas para cobrir exclusões e reordenações recentes. O padrão é `50`;
por exemplo, uma marca na linha 100 com margem 50 inicia a próxima leitura na
linha 50. Linhas relidas não duplicam os registros, pois `id_origem` continua
único no SQLite e os inserts usam `INSERT OR IGNORE`.

O ETL valida a marca antes da leitura parcial. Se a planilha encolheu, o
carimbo guardado na linha marcada mudou, ou ainda não há marca d'água (como na
primeira execução com um banco existente), registra um aviso e lê a planilha
inteira. A conferência de carimbo detecta alterações/reordenações que mudem o
valor da coluna A naquela linha; a margem cobre mudanças recentes dentro do
trecho relido. `--completo` pode ser usado para uma recuperação ou revalidação
independentemente dessas verificações.

```powershell
py main.py                         # incremental (padrão)
py main.py --completo              # leitura completa e reavalia rejeições
py main.py --dry-run               # valida o intervalo incremental sem gravar
py main.py --dry-run --completo    # valida a planilha inteira sem gravar
```

No modo completo, rejeições já salvas também são revalidadas. Se agora forem
aprovadas, são inseridas como registros e removidas da tabela de rejeições na
mesma transação. Antes da validação de KM, respostas cujo `id_origem` já está
em `registros` ou `registros_rejeitados` são retiradas do lote da planilha. Para
cada placa restante, o ETL consulta o registro do banco mais recente cuja data
seja anterior ou igual à primeira resposta nova daquela placa. As respostas
novas são então verificadas em ordem crescente de data/hora: o KM não pode ser
menor que a referência nem exceder `LIMITE_SALTO_KM`. Um registro rejeitado não
altera a referência; um registro aprovado passa a ser a próxima referência.
Se um mesmo `id_origem` existir nas tabelas de aceitos e rejeitados (por
exemplo, dados legados inconsistentes), ele é ignorado como referência.
Sem histórico, o primeiro KM novo estabelece a referência sem comparação.

O log informa o modo, o intervalo de linhas consultado, o total atual de linhas
na planilha, quantas respostas foram lidas e o resumo de inserções,
duplicidades e rejeições por motivo. A extração usa o último valor preenchido
da coluna A (carimbo, obrigatoriamente presente), não a capacidade total de
linhas da grade do Google Sheets.

## Contrato de dados e validações

- Data/hora do formulário: `DD/MM/AAAA HH:MM:SS`; datas mais de um dia no
  futuro são rejeitadas.
- Placas: formatos brasileiro antigo (`ABC1234`) e Mercosul (`ABC1D23`),
  normalizados para maiúsculas sem separadores.
- Quilometragem: número inteiro não negativo; ponto de milhar é aceito e
  removido (por exemplo, `12.345`). Valores decimais não são aceitos.
- Responsáveis e cidades têm espaços normalizados e capitalização padronizada.
- Por veículo, cada registro novo é comparado com a referência de KM mais
  recente no banco até a primeira data/hora nova e, depois, com o último
  registro novo aprovado. KM menor que a referência ou aumento acima de
  `LIMITE_SALTO_KM` rejeita a resposta; rejeições não avançam a referência.
- A chave idempotente do banco é `id_origem`, formada pelo timestamp original e
  pela placa normalizada. Ela impede reinserir a mesma resposta na tabela de
  registros.

Respostas inválidas são mantidas em `registros_rejeitados`, junto com os dados
originais e o motivo da rejeição. A tabela `registros` guarda os registros
aceitos; cópias legadas cujo `id_origem` também aparece em
`registros_rejeitados` ficam marcadas como rejeitadas. O schema também mantém
os cadastros `veiculos` e `motoristas`; a relação Excel atualiza o setor de
cada responsável e o modelo associado a cada placa antes da carga.
Ao gravar uma rejeição, o setor do cadastro de motoristas tem prioridade; se
não houver setor cadastrado, o ETL preserva o setor enviado pelo formulário.
Setores vazios ou `"."` não substituem valores válidos, e setores antigos
vazios são preenchidos quando há um mapeamento confiável pelo responsável.

## Banco e saída Excel

O SQLite usa `dados/frota.db` por padrão. A tabela `registros` contém a coluna
`rejeitado` (`0` para aceito, `1` para rejeitado), e a tabela
`registros_rejeitados` mantém essa marca como `1`. A view `vw_registros` reúne
aceitos e rejeitados e disponibiliza `placa`, `modelo`, `responsavel`, `setor`,
`cidade`, `km`, `data_hora` e `rejeitado`. Se o mesmo `id_origem` existir nas
duas tabelas, a view mostra apenas uma linha, marcada como rejeitada. A view
ordena registros cronologicamente do mais antigo para o mais novo, convertendo
timestamps rejeitados para ordenação; datas inválidas ficam no final.

Antes da carga normal é criado um backup diário em `backups/`; são mantidos os
14 backups mais recentes. Logs rotativos são gravados em `logs/etl.log`.

A exportação Excel usa a primeira aba da planilha destino e procura os cabeçalhos nas primeiras 20 linhas. Ela preenche Data, Placa, Modelo, Responsável, Setor, KM Atual e Cidades. 

A coluna Descrição (e qualquer outra coluna não mapeada) não é modificada. O formato numérico da data é copiado da primeira célula de data já preenchida. A exportação ignora linhas inválidas e evita duplicatas usando data, placa, quilometragem e responsável.

## Testes e validação local

```powershell
py -m pytest -q
py -m compileall -q src tests
```

Os testes cobrem normalização e validação dos registros, intervalos e fallbacks
da extração, retries da API, referência de KM no banco, transação da marca
d'água, reprocessamento de rejeições, preenchimento de setor, carga dos
setores/modelos, exportação Excel e o comportamento sem gravação do `--dry-run`.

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
