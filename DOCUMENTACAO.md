# Documentação do ETL

## 1. Visão geral

Este projeto lê respostas de uso de veículos armazenadas em uma planilha do Google Sheets, valida e padroniza os valores e grava os resultados em um banco SQLite. As respostas inválidas também são preservadas, com o motivo da rejeição. Opcionalmente, os registros aceitos podem ser acrescentados a uma planilha Excel de controle.

O código integra-se diretamente ao Google Sheets, não ao Google Forms. O formulário é a origem anterior dos dados conforme descrito no projeto, mas seu funcionamento e sua ligação com a planilha não são configurados nem executados por este repositório.

```mermaid
flowchart LR
    F[Formulário externo] -. "alimentação não implementada aqui" .-> S[Google Sheets]
    S --> E[Extração Python]
    E --> T[Normalização e validação]
    T --> DB[(SQLite)]
    DB --> X[Excel opcional]
    DB -. "não há exportação CSV implementada" .-> CSV[CSV]
    CSV -. "não há dashboard implementado" .-> D[Dashboard]
```

Portanto, o caminho efetivamente implementado termina no SQLite ou, quando solicitado, na atualização de um arquivo Excel. CSV e dashboard não são produzidos pelo código. A opção oculta `--exportar-csv` é apenas um alias legado para a mesma exportação Excel, não gera CSV.

## 2. Arquitetura e estrutura de pastas

```text
.
├── .github/
│   └── workflows/
│       └── tests.yml             # Executa os testes no GitHub Actions a cada push.
├── backups/                      # Cópias diárias do banco, criadas durante execução normal.
├── dados/                        # Local padrão do banco SQLite configurado no exemplo de ambiente.
├── logs/                         # Logs da execução, com rotação.
├── output/                       # Local sugerido para planilhas de relação/controle.
├── src/
│   └── frota_etl/
│       ├── __init__.py           # Inicialização do pacote; não define API adicional.
│       ├── __main__.py           # Permite iniciar com `python -m frota_etl`.
│       ├── database.py           # Schema, consultas, cadastros, importação Excel e backups.
│       ├── extract.py            # Acesso ao Google Sheets e leitura incremental.
│       ├── load.py               # Gravação transacional de aceitos e rejeitados.
│       ├── main.py               # Orquestração do ETL, CLI, logging e exportação Excel.
│       ├── settings.py           # Variáveis de ambiente e nomes de cabeçalho da origem.
│       └── transform.py          # Normalização, validação e identidade dos registros.
├── tests/
│   ├── test_database.py          # Schema, migração, view, cadastros e importação.
│   ├── test_export.py            # Exportação, formatação de data e deduplicação no Excel.
│   ├── test_extract.py           # Intervalos, fallback, leitura e retries da API.
│   ├── test_incremental.py       # Marca d'água, idempotência e consistência de KM.
│   ├── test_main.py              # Orquestração, dry-run, configuração e retroatividade.
│   └── test_transform.py         # Normalização e validações de campos.
├── .env.example                  # Exemplo das variáveis de configuração.
├── .gitignore                    # Ignora ambiente local, dados, logs, backups e credenciais.
├── main.py                       # Launcher que importa o pacote a partir de `src`.
├── pytest.ini                    # Acrescenta `src` ao caminho usado pelo pytest.
├── README.md                     # Instruções existentes de instalação e operação.
├── requirements.txt              # Dependências Python declaradas.
└── sheet-export.example.xlsx     # Modelo Excel de exemplo; não é consumido automaticamente.
```

As pastas de dados e arquivos de execução são locais à instalação. Os arquivos de credenciais e configurações privadas não fazem parte desta documentação; não inclua seus conteúdos em commits ou relatórios.

## 3. Fluxo do ETL, etapa por etapa

### 3.1 Extração

1. `settings.py` carrega variáveis do ambiente e do arquivo `.env` por `python-dotenv`. Se a mesma variável também estiver definida no ambiente do processo, esse valor prevalece.
2. `extract.py` autentica no Google Sheets com uma conta de serviço, abre a planilha pelo ID configurado e seleciona a aba indicada. Se `GOOGLE_ABA` estiver vazia, usa a primeira aba.
3. O código lê a primeira linha como cabeçalhos e a coluna A para determinar a quantidade de linhas e o carimbo mais recente. Os nomes de cabeçalho são comparados exatamente com `COLUNAS`, não pela posição.
4. São obrigatórios os cabeçalhos de carimbo de data/hora, responsável, cidade e quilometragem, além de pelo menos um entre veículo (`Carro`) e placa (`Placa`). Linhas totalmente vazias no intervalo são descartadas. Os valores extraídos são tratados como texto em um `DataFrame` do pandas.
5. Cada chamada à API é repetida em falhas transitórias: até três novas tentativas, com esperas de 2, 4 e 8 segundos. Falhas de transporte, timeout, conexão, HTTP 408/429 e HTTP 5xx são transitórias. Erros de autenticação e outros erros permanentes são propagados sem retry.

#### Leitura incremental

O banco guarda em `controle_carga` uma marca por combinação de ID da planilha e aba (`sheet_id:aba`): a última linha e o carimbo de data/hora dessa linha.

- Sem marca, a leitura começa na linha 2 e vai até a última linha preenchida da coluna A.
- Com marca válida, se houver linhas adicionais, a leitura retrocede `MARGEM_LINHAS` linhas a partir da última linha salva, nunca antes da linha 2. A margem permite conferir alterações recentes; registros cujo identificador já está no banco são removidos antes de validar e carregar.
- Se a planilha encolheu ou o carimbo da linha salva mudou, o código registra o motivo e faz uma leitura completa.
- `--completo` ignora a marca para escolher o intervalo e lê todas as linhas.
- Se não houver linhas novas, o intervalo fica vazio.

A detecção de mudança compara o carimbo da linha salva; a margem não constitui uma comparação de conteúdo de todas as linhas anteriores.

### 3.2 Transformação e validações

Cada resposta é convertida em `RegistroTransformado`. Os valores de entrada são limpos de espaços no começo/fim e sequências de espaços são reduzidas a um espaço.

- **Campos obrigatórios:** carimbo, responsável, cidade e KM não podem estar vazios; deve ser possível obter placa válida da coluna `Placa` ou do texto `Carro`.
- **Veículo:** se a coluna `Placa` estiver vazia, uma placa pode ser extraída do texto `Carro`; o texto restante é usado como modelo caso o campo de modelo esteja vazio. A placa é convertida para maiúsculas e perde espaços/hífens. São aceitos os formatos antigo e Mercosul representados por três letras, um dígito, um caractere alfanumérico e dois dígitos.
- **KM:** deve ser um inteiro não negativo. Pontos são removidos como separadores de milhar (`12.345` vira `12345`); vírgula e valores decimais não são aceitos.
- **Data:** deve estar no formato `DD/MM/AAAA HH:MM:SS`. É rejeitada se estiver mais de um dia no futuro. No banco, a forma normalizada é `AAAA-MM-DD HH:MM:SS`.
- **Texto:** responsável, setor e cidade recebem capitalização padronizada, preservando preposições comuns em minúsculas. A chave de comparação de responsáveis ignora maiúsculas e acentos. O modelo é limpo de espaços, sem capitalização forçada.
- **Identidade:** cada resposta tem um SHA-256 determinístico calculado a partir dos campos mapeados da resposta, após a limpeza de espaços. Há também compatibilidade de busca para IDs legados, compostos anteriormente por data original e placa normalizada.

#### Validação do KM contra o histórico

1. Para cada placa do lote, o programa identifica a resposta válida mais antiga do lote.
2. `database.buscar_referencias_km` consulta `registros` e `veiculos` para obter o KM do registro aceito mais recente do veículo até essa data. Registros marcados como rejeitados ou que também aparecem em `registros_rejeitados` não servem como referência.
3. `transform.validar_consistencia` ordena as respostas válidas por data/hora e ID. Se não há histórico, o primeiro KM estabelece a referência.
4. Um KM inferior à referência é rejeitado. Um aumento maior que `LIMITE_SALTO_KM` também é rejeitado. Igualdade com o limite é aceita. Uma rejeição não avança a referência; um registro aceito passa a ser a nova referência.
5. Para respostas retroativas, o programa também carrega registros aceitos posteriores do mesmo veículo e revalida a sequência cronológica. Rejeições antigas motivadas por inconsistência de KM podem ser reconsideradas; rejeições por outros motivos não são apagadas por essa revalidação.

### 3.3 Carga

Em uma execução normal, antes da carga, o programa abre o SQLite, inicializa ou migra o schema, cria o backup diário, importa a planilha de relação opcional e preenche setores ausentes com dados do cadastro de responsáveis.

Para evitar duplicatas, o ETL compara IDs das respostas com os IDs em aceitos e, conforme o modo, rejeitados. Também tenta reconhecer identificadores legados. As linhas da margem são transformadas e, em seguida, IDs já processados são retirados antes da validação de KM e da carga.

`load.carregar` grava registros e marca d'água na mesma transação:

- Um registro aceito pode criar ou atualizar o cadastro de veículo e o de responsável, e é inserido em `registros`.
- Se `AUTO_CADASTRAR_VEICULO=false`, uma placa ainda não cadastrada é rejeitada em vez de criar veículo.
- Registros inválidos são preservados em `registros_rejeitados`, junto com os valores originais limpos e o motivo.
- Se um registro anteriormente rejeitado passar a ser aceito, ele é inserido/atualizado como aceito e removido da tabela de rejeições.
- Quando a carga termina, a marca da planilha é atualizada na mesma transação. Em exceção, há rollback e o erro é propagado.

`--completo` também relê as rejeições persistidas e tenta reprocessá-las. Em seguida, com `--exportar-excel`, os registros aceitos do banco são acrescentados ao arquivo Excel configurado. A exportação ocorre depois do commit do banco; portanto, uma falha no Excel não desfaz a carga SQLite.

## 4. Referência de funções

As exceções não explicitamente listadas como tratadas normalmente propagam para o chamador. O ponto de entrada `main()` captura exceções de execução, registra traceback e retorna código `1`.

### `settings.py`

| Função | Parâmetros | Retorno | Ação e erros tratados |
|---|---|---|---|
| `_bool_env` | Nome da variável, valor padrão | `bool` | Interpreta `1`, `true`, `sim` e `yes` como verdadeiro, sem distinção de maiúsculas. Outros textos são falsos. |
| `ler_config` | Nenhum; lê o ambiente | `Config` | Converte as opções de configuração. `ValueError` se `LIMITE_SALTO_KM` não for inteiro ou for negativo; erro de conversão também se valores inteiros como `MARGEM_LINHAS` forem inválidos. |

`Config` contém os valores carregados: credenciais/ID/aba Google, caminho do banco, limite de salto, autocadastro, caminhos Excel e margem. `COLUNAS` define o mapeamento de campos internos para os cabeçalhos esperados.

### `extract.py`

| Função | Parâmetros principais | Retorno | Ação e erros tratados |
|---|---|---|---|
| `calcular_intervalo` | Última linha salva, total de linhas, margem | `(início, fim)` ou `None` | Calcula o trecho incremental; `None` quando não há dados para ler. |
| `_erro_transitorio` | Exceção | `bool` | Reconhece falhas de transporte/conexão, timeout e respostas HTTP transitórias indicadas na seção de extração. |
| `_chamar_api` | Função remota, argumentos, número de tentativas opcional | Resultado da função | Repete erros transitórios e espera 2/4/8 segundos; propaga falhas permanentes ou a falha final. |
| `extrair_da_aba` | Objeto de aba, mapa de colunas, marca/carimbo opcionais, margem, modo completo e invocador de API opcional | `ResultadoExtracao` | Valida cabeçalhos, determina intervalo e monta o DataFrame. `ValueError` se faltarem colunas necessárias; erros da API são propagados. |
| `extrair_planilha` | Caminho de credenciais, ID, aba, mapa de colunas e parâmetros incrementais | `ResultadoExtracao` | Autentica, abre a planilha/aba e delega a leitura. Propaga erros de autenticação, API e validação. |

`ResultadoExtracao` contém os dados lidos, total de linhas, início/fim do intervalo, último carimbo e eventual motivo de fallback.

### `transform.py`

| Função/propriedade | Parâmetros | Retorno | Ação e erros tratados |
|---|---|---|---|
| `normalizar_texto` | Valor arbitrário | `str` | Remove espaços externos e reduz espaços repetidos. |
| `normalizar_nome` | Texto | `str` | Padroniza capitalização e mantém preposições comuns em minúsculas. |
| `chave_nome` | Texto | `str` | Gera chave em minúsculas sem diacríticos para comparação de responsáveis. |
| `normalizar_placa` | Valor | `str` | Retira espaços/hífens e converte para maiúsculas. |
| `validar_placa` | Valor | `bool` | Verifica o formato aceito de placa. |
| `separar_veiculo` | Texto livre | Tupla `(modelo, placa)` | Extrai placa reconhecível e devolve o texto restante como modelo; sem placa, devolve texto e string vazia. |
| `converter_km` | Valor | `int` | Converte inteiro não negativo, removendo pontos. Lança `ValueError` para formato não numérico. |
| `parse_data` | Texto | `datetime` | Interpreta `DD/MM/AAAA HH:MM:SS`; propaga `ValueError` para formato/data inválidos. |
| `formatar_data` | `datetime` | `str` | Formata a data para o padrão usado no banco. |
| `gerar_id_origem` | Dicionário da resposta | `str` | Calcula SHA-256 determinístico dos campos e valores. |
| `gerar_id_origem_legado` | Data original e placa | `str` | Recria a forma de ID usada por registros legados. |
| `RegistroTransformado.valido` | Instância | `bool` | É verdadeiro quando não há motivo de rejeição. |
| `transformar_linha` | Dicionário de linha e mapa de colunas | `RegistroTransformado` | Normaliza e valida obrigatórios, placa, KM e data. Erros de parse/conversão são convertidos em motivo de rejeição no registro, não propagados. |
| `validar_consistencia` | Lista de registros, limite de salto, referências por placa opcionais | `None` | Marca regressão e salto suspeito de KM; altera o motivo dos registros inconsistentes. |

### `database.py`

| Função | Parâmetros principais | Retorno | Ação e erros tratados |
|---|---|---|---|
| `chave_texto` | Valor | `str` | Normaliza texto sem acentos para comparar cabeçalhos Excel. |
| `conectar` | Caminho SQLite | `sqlite3.Connection` | Cria a pasta do banco se necessário e ativa chaves estrangeiras. Erros de sistema/SQLite propagam. |
| `atualizar_view_registros` | Conexão | `None` | Recria `vw_registros` e confirma a transação. |
| `inicializar` | Conexão | `None` | Cria tabelas e view, aplica migrações identificadas no código e preserva dados existentes. |
| `ler_marca_dagua` | Conexão e chave da origem | Tupla `(última linha, carimbo)` ou `None` | Lê o estado incremental salvo. |
| `gravar_marca_dagua` | Conexão, chave, linha, carimbo | `None` | Insere/atualiza a marca sem efetuar commit; participa da transação do chamador. |
| `buscar_referencias_km` | Conexão e lote transformado | Dicionário `placa -> (KM, data)` | Busca o aceito mais recente até a primeira data do lote por veículo. |
| `buscar_historico_posterior_km` | Conexão e lote transformado | Tupla `(referências anteriores, registros posteriores)` | Lê histórico posterior e rejeições de KM dos veículos afetados para reavaliação retroativa. |
| `buscar_ids_existentes` | Conexão, conjunto de IDs, opção para incluir rejeitados | `set[str]` | Identifica IDs já persistidos; consulta rejeições somente quando solicitado. |
| `_assinatura_legada` | Data, placa, responsável, cidade e KM | Tupla de valores normalizados | Normaliza dados usados para comparar uma resposta com identidade legada. |
| `buscar_ids_legados_existentes` | Conexão, registros e opção para incluir rejeitados | `set[str]` | Procura registros com ID antigo e confere também os campos normalizados. |
| `ler_registros_rejeitados` | Conexão e mapa de cabeçalhos | `list[RegistroTransformado]` | Reconstrói rejeições para reavaliação em carga completa. |
| `ler_registros_aceitos` | Conexão | `list[RegistroTransformado]` | Lê aceitos não marcados como rejeitados para exportação. |
| `importar_relacao_excel` | Conexão e caminho Excel | Contagem de motoristas/veículos | Importa setor por responsável e modelo por placa da primeira aba. Sem caminho, retorna contagens zero. Lança `FileNotFoundError` se faltar arquivo e `ValueError` se faltarem cabeçalhos obrigatórios. |
| `completar_setores` | Conexão | Contagem de registros atualizados | Preenche setores vazios em aceitos/rejeitados a partir do cadastro de responsáveis; confirma a transação. |
| `fazer_backup` | Caminho do banco e pasta de backup opcional | `Path` | Cria uma cópia diária se ainda não existir e conserva os 14 backups mais recentes. Erros de arquivo propagam. |

### `load.py`

| Função | Parâmetros | Retorno | Ação e erros tratados |
|---|---|---|---|
| `_gravar_rejeicao` | Conexão, registro, resumo e cache de setores | `None` | Atualiza marca de rejeição, aplica setor cadastrado quando disponível e insere a rejeição se ainda não existir. Erros SQLite propagam para a transação externa. |
| `carregar` | Conexão, registros, flag de autocadastro, marca opcional e IDs reavaliados opcionais | Dicionário de contagens | Persiste aceitos, rejeitados, cadastros e marca d'água em uma transação. Em qualquer exceção, faz rollback e relança o erro. |

### `main.py`

| Função | Parâmetros principais | Retorno | Ação e erros tratados |
|---|---|---|---|
| `_normalizar_cabecalho` | Valor | `str` | Remove acentos e converte para minúsculas para localizar cabeçalhos Excel. |
| `_normalizar_data_excel` | Valor | `str` | Converte datas reconhecidas em `AAAA-MM-DD`; se não reconhecer, devolve o texto. |
| `configurar_logging` | Nenhum | `None` | Configura saída para console e arquivo rotativo em `logs/`. |
| `exportar` | Caminho do Excel e registros transformados | `Path` | Localiza cabeçalho e colunas, acrescenta aceitos sem duplicar assinatura e salva o arquivo. Lança `FileNotFoundError` para destino inexistente e `ValueError` para cabeçalhos/data necessários; erros de leitura/gravação Excel propagam. |
| `executar` | `dry_run`, `exportar_excel`, `completo` | Código inteiro (`0` em sucesso) | Coordena configuração, banco, extração, transformação, consistência, carga e eventual exportação. Fecha a conexão em `finally`; exceções propagam para `main()`. |
| `main` | Argumentos de linha de comando | Código inteiro | Expõe `--dry-run`, `--completo` e `--exportar-excel`; registra exceções e retorna `1` quando a execução falha. `argparse` controla ajuda e argumentos inválidos. |

### Entradas do programa

- `main.py` na raiz acrescenta `src` ao caminho de importação e chama `frota_etl.main.main`.
- `python -m frota_etl` chama o mesmo ponto de entrada por `src/frota_etl/__main__.py`.

## 5. Banco de dados

O código usa SQLite. `conectar()` ativa `PRAGMA foreign_keys = ON`. Os tipos abaixo são os declarados no schema; `NULL` significa que a coluna não tem restrição `NOT NULL`.

| Tabela | Colunas e regras |
|---|---|
| `veiculos` | `id_veiculo INTEGER PRIMARY KEY`; `placa TEXT NOT NULL UNIQUE`; `modelo TEXT`; `ativo INTEGER NOT NULL DEFAULT 1`. |
| `motoristas` | `id_motorista INTEGER PRIMARY KEY`; `nome TEXT NOT NULL`; `nome_chave TEXT NOT NULL UNIQUE`; `setor TEXT` (adicionado também na migração de bancos antigos). |
| `registros` | `id_registro INTEGER PRIMARY KEY`; `id_origem TEXT NOT NULL UNIQUE`; `id_veiculo INTEGER NOT NULL REFERENCES veiculos(id_veiculo)`; `id_motorista INTEGER NOT NULL REFERENCES motoristas(id_motorista)`; `km INTEGER NOT NULL CHECK (km >= 0)`; `data_hora TEXT NOT NULL`; `cidade TEXT`; `setor TEXT`; `rejeitado INTEGER NOT NULL DEFAULT 0 CHECK (rejeitado IN (0, 1))`. |
| `registros_rejeitados` | `id_rejeitado INTEGER PRIMARY KEY`; `id_origem TEXT NOT NULL UNIQUE`; `data_hora_original`, `placa`, `responsavel`, `setor`, `cidade`, `km` e `modelo` são `TEXT` opcionais; `motivo TEXT NOT NULL`; `registrado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))`; `rejeitado INTEGER NOT NULL DEFAULT 1 CHECK (rejeitado IN (0, 1))`. |
| `controle_carga` | `chave TEXT PRIMARY KEY`; `ultima_linha INTEGER NOT NULL`; `ultimo_carimbo TEXT NOT NULL`; `atualizado_em TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))`. |

`registros.id_veiculo` e `registros.id_motorista` são as relações explícitas entre medições e cadastros. O índice `idx_registros_veiculo_data` acelera consultas por veículo e data.

A view `vw_registros` combina aceitos e rejeitados e expõe `placa`, `modelo`, `responsavel`, `setor`, `cidade`, `km`, `data_hora` e `rejeitado`. Um rejeitado sem registro aceito correspondente aparece a partir de `registros_rejeitados`; se o mesmo `id_origem` existir nas duas tabelas, a linha vinda da tabela de rejeições é omitida e o registro aceito permanece com seu indicador de rejeição. Datas reconhecidas são ordenadas cronologicamente; datas inválidas ficam ao final. A view não calcula distância entre leituras.

Na inicialização, o código cria ou atualiza schema sem apagar os dados, adiciona colunas de rejeição ausentes, adiciona `motoristas.setor` quando necessário, recalcula os indicadores de rejeição e recria a view. Também remove a view antiga `vw_registros_km`.

## 6. Logs e testes

### Logs e backups

- `configurar_logging()` escreve mensagens com data/hora e nível no console e em `logs/etl.log`, relativo ao diretório de execução.
- O arquivo gira ao atingir 1 MB e mantém até cinco arquivos rotacionados.
- Uma execução normal cria uma cópia diária do banco em `backups/` e conserva os 14 arquivos de backup mais recentes.
- `--dry-run` ainda gera logs, mas não inicializa nem altera o banco, não importa a planilha Excel de relação, não cria backup e não exporta. Se o banco já existir, pode abri-lo somente para leitura para consultar marca, IDs e histórico.

### Testes

Na raiz do projeto, execute:

```powershell
py -m pytest -q
```

Os testes usam principalmente SQLite em memória ou arquivos temporários; as chamadas externas ao Google Sheets são simuladas. Cobrem:

- extração incremental, fallback para leitura completa e retries;
- normalização e regras de data, placa e quilometragem;
- comparação de KM com histórico, resposta retroativa e reclassificação;
- IDs duplicados/legados, rejeições, marca d'água e rollback;
- schema, view, migração e importação da relação Excel;
- exportação Excel, preservação de colunas não mapeadas, formatação de datas e deduplicação;
- comportamento do `dry-run` e integração das etapas principais.

O workflow `.github/workflows/tests.yml` é acionado em cada `push`. Em uma máquina Ubuntu, faz checkout do repositório, configura Python 3.11, instala `requirements.txt` e executa `python -m pytest`. Não há configuração de dashboard ou publicação de dados nesse workflow.

## 7. Como executar

### Pré-requisitos

- Python 3.10 ou superior, conforme indicado no README; o CI testa Python 3.11.
- Dependências listadas em `requirements.txt`: `gspread`, `pandas`, `python-dotenv`, `pytest` e `openpyxl`.
- API Google Sheets habilitada e uma conta de serviço com acesso à planilha, para uma execução real.
- Arquivo Excel existente se forem usadas a importação da relação ou a exportação de controle.

### Instalação e configuração

No PowerShell, na raiz do repositório:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Configure no `.env` ou no ambiente do processo:

| Variável | Uso e valor padrão no código |
|---|---|
| `GOOGLE_CREDENCIAIS` | Caminho fornecido pelo operador para as credenciais da conta de serviço; padrão vazio. Não registre o conteúdo secreto. |
| `GOOGLE_SHEET_ID` | Identifica a planilha; deve ser configurado para acessar a origem. Padrão vazio. |
| `GOOGLE_ABA` | Nome da aba; vazio seleciona a primeira. |
| `DB_PATH` | Caminho SQLite. O `.env.example` define um caminho dentro de `dados/`; sem variável, o fallback do código é `.` e não é um destino adequado de arquivo SQLite. |
| `LIMITE_SALTO_KM` | Salto máximo entre referências; padrão `3000`, inteiro não negativo. |
| `AUTO_CADASTRAR_VEICULO` | Permite cadastro automático; padrão verdadeiro. `1`, `true`, `sim` e `yes` significam verdadeiro. |
| `EXCEL_RELACAO` | Caminho opcional do Excel de responsáveis/setores e modelos. |
| `EXCEL_DESTINO` | Caminho do Excel de controle usado com `--exportar-excel`. |
| `MARGEM_LINHAS` | Releitura de linhas antes da marca; padrão `50`. Um valor negativo é limitado a zero no cálculo do intervalo. |

`EXCEL_RELACAO` e `EXCEL_DESTINO` podem apontar para o mesmo arquivo, mas cada uso requer os cabeçalhos esperados pelo respectivo processamento. O arquivo Excel de destino deve existir e estar disponível para gravação. Os caminhos relativos são interpretados a partir do diretório de trabalho.

### Comandos

```powershell
py main.py
py main.py --dry-run
py main.py --completo
py main.py --exportar-excel
py main.py --help
```

- Sem opção: lê incrementalmente, valida e grava no SQLite.
- `--dry-run`: lê e valida sem persistir alterações nem exportar.
- `--completo`: relê a planilha inteira e reconsidera rejeições existentes.
- `--exportar-excel`: executa a carga e acrescenta aceitos ao Excel configurado.

Também é possível iniciar o pacote definindo `PYTHONPATH` para `src` e usando `py -m frota_etl`. O processo retorna `0` em sucesso e `1` em falha da execução.

## 8. Decisões de projeto e limitações conhecidas

### Comportamentos observáveis no código

- A configuração dos nomes de colunas da origem é centralizada em `COLUNAS`; isso permite alterar o mapeamento sem depender da ordem das colunas, mas cabeçalhos renomeados não são descobertos automaticamente.
- SQLite armazena cadastros, registros, rejeições e estado incremental em um único banco local. A carga e sua marca d'água são transacionais para evitar avanço parcial.
- A leitura incremental combina uma marca de linha/carimbo, uma margem de releitura e IDs idempotentes. Se a planilha encolher ou o carimbo da linha salva mudar, usa leitura completa.
- Registros inválidos são mantidos com seu motivo em vez de serem descartados.
- O Excel é uma saída opcional posterior ao commit SQL; falha na gravação do arquivo não reverte a carga já concluída.

O código não explica por que essas escolhas foram feitas; as motivações de negócio ficam **a confirmar**.

### Limitações identificadas

- Não há criação de CSV, integração de dashboard, nem configuração de destino/visualização. A etapa “CSV → dashboard” do fluxo solicitado não existe no repositório.
- Não há integração direta com Google Forms; a leitura começa em uma planilha do Google Sheets.
- O código depende de cabeçalhos específicos para a origem e exige cabeçalhos reconhecíveis para as planilhas Excel.
- A marca d'água detecta divergência pelo carimbo da linha marcada e relê uma margem, mas não compara o conteúdo de toda a planilha em cada execução.
- A exportação Excel ocorre depois da confirmação da transação SQLite, portanto os dois destinos não são atômicos entre si.
- Há um campo `veiculos.ativo` no schema, mas o código não define no fluxo examinado como ele afeta seleção ou validação de veículos.
- A opção `--exportar-csv` está oculta na ajuda e encaminha para a exportação Excel; não é uma exportação CSV.
- A rotina cria backups, mas o código não apresenta procedimento automatizado de restauração.

## Pontos a confirmar por falta de clareza no código

1. A integração esperada com o formulário, o formato de CSV e o dashboard pretendido: nenhum desses componentes está implementado neste repositório.
2. A justificativa de negócio para o limite padrão de salto de KM, a margem incremental e os formatos de campos aceitos.
3. O uso esperado da coluna `ativo` em `veiculos`, que é criada mas não é consultada no fluxo de processamento.
4. Se `--exportar-csv` deve continuar sendo alias legado de Excel ou se deveria existir uma implementação real de CSV.
5. Se o Excel opcional deve continuar sendo a saída operacional final ou se há uma etapa externa posterior que não está representada no código.
