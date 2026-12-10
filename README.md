# Capacidade das máquinas do LARSID para redes IOTA Tangle

Documentação técnica com os limites operacionais das máquinas do Laboratório de Redes e
Sistemas Distribuídos (LARSID) da Universidade Estadual de Feira de Santana (UEFS) ao executar nós da IOTA Tangle (Hornet). O objetivo é
ajudar pesquisadores e alunos na execução dos seus experimentos com a análise de quantos nós cabem numa máquina e quanta carga de mensagens ela sustenta sem perder a sincronia do banco de dados dos nós. 

## 1. Ambiente

Os testes rodaram nas máquinas do laboratório, com uma Tangle configurada da mesma forma em todos os cenários.

### 1.1 Máquinas

O laboratório tem 22 máquinas (larsid01 a larsid22). Para saber os dados base de hardware das máquinas, foi executada uma análise por SSH, com o script
[`inventario_maquinas.py`](scripts/inventario_maquinas.py). O script lê CPU, memória, disco, rede
e versão do Docker de cada máquina e agrupa as que têm configuração igual.

Foram encontrados dois perfis:

| Perfil | Máquinas | CPU | Núcleos / threads | RAM | Swap |
|---|---|---|---|---|---|
| A | larsid01 a larsid16 | AMD Ryzen 5 PRO 5650G | 6 / 12 | 14,5 GB | 4 GB |
| B | larsid17 a larsid22 | Intel Core i3-8100 | 4 / 4 | 15 GB | 4 GB |

Todas usam Ubuntu 26.04 e Docker 29, com rede de 1 Gbps. A exceção é a larsid06, com link de
100 Mbps.

Os testes foram feitos em uma máquina do perfil A, assim, os resultados vão ser os mesmos para as máquinas semelhantes. As máquinas do perfil B não foram testadas.

Dados completos: [`resultados/inventario/`](resultados/inventario/).

### 1.2 Tangle

| Item | Configuração |
|---|---|
| Versão | IOTA Chrysalis 1.5, nó Hornet 1.2 |
| Execução | Containers Docker (imagem `larsid/fogbed-iota-node:v3.0.4-beta`), todos na mesma máquina, numa rede Docker própria |
| Composição | N nós + 1 coordenador |
| Topologia | Malha completa: cada nó tem todos os outros como peer |
| Coordenador | Emite um milestone a cada 10 s; uma mensagem só é confirmada quando um milestone a referencia |
| Prova de trabalho (PoW) | `minPoWScore = 100`, calculada pelo nó que recebe a mensagem, com 1 thread |
| Mensagens | Somente dados com estrutura indexada e carga útil de 256 bytes |

## 2. Montagem da Tangle

Cada teste sobe uma Tangle nova com o script [`subir_tangle.sh`](scripts/subir_tangle.sh), a partir do Docker. O script recebe o número de nós N e cria N nós Hornet e um coordenador na
mesma máquina.

### 2.1 Etapas

| # | Etapa | O que é feito |
|---|---|---|
| 1 | Containers | Cria os N nós e o coordenador sem iniciar a sua execução, para que os arquivos base e os IPs desses nós fiquem disponível para consulta e alteração antes de iniciar o sistema |
| 2 | Chave do coordenador | Gera o par de chaves para o coordenador assinar os milestones. A chave pública vai para todos os nós |
| 3 | Configuração | Gera o `config.json` de cada container a partir dos modelos em [`hornet_config/`](scripts/hornet_config/) |
| 4 | Identidades P2P | Gera a identidade (PeerID) de cada container |
| 5 | Peering | Escreve em cada container a lista de identificações dos outros nós (IP, porta 15600 e PeerID) |
| 6 | Snapshot | Gera o estado inicial do ledger e copia o mesmo arquivo para todos os nós |
| 7 | Bootstrap | Inicia o coordenador em modo bootstrap até emitir o milestone 1 |
| 8 | Início | Inicia o Hornet nos nós, um a cada 3 s, e por último o coordenador. O sistema só inicia com o primeiro envio de milestone do coordenador |
| 9 | Verificação | Consulta `/api/v1/info` de cada nó até todos responderem `isHealthy: true` |

### 2.2 Ajustes na configuração

Os modelos de configuração recebem os seguintes ajustes, iguais em todos os nós:

| Parâmetro | Valor | Motivo |
|---|---|---|
| `protocol.minPoWScore` | 100 | PoW leve. Precisa ser igual em todos os nós. Define a dificuldade do cálculo da prova de trabalho para inserir uma mensagem |
| `p2p.connectionManager` | limite ≥ N + 5 conexões | Na malha completa, cada nó precisa aceitar conexão de todos os outros |
| Autopeering, P2PDiscovery, VersionCheck | desligados | Rede privada com peers fixos |
| `pruning` | 5.000 milestones ou 2 GB | Evita crescimento sem limite do banco |
| `tangle.milestoneTimeout` | 300 s | Tolerância a atraso do coordenador |
| `restAPI.limits.maxResults` | 50.000 | Consultas maiores pela API |
| `coordinator.interval` | 10 s (nos testes) | Intervalo entre milestones |

### 2.3 Tempo de subida

Abaixo está o tempo medido do início do script até o momento que o sistema começa a executar, para o perfil A.

| Quantidade de nós | 1 | 8 | 16 | 48 | 96 | 128 | 160 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Tempo de subida | 19 s | 43 s | 70 s | 3 min | 6 min | 7,8 min | 9,6 min |

O tempo cresce cerca de 3,6 s por nó, dos quais 3 s são o intervalo entre o início de cada nó
(etapa 8).

![Tempo de subida](graficos/t1_subida.png)

## 3. Execução e medição

Os testes são controlados a partir de uma máquina local e executados nas máquinas do laboratório. Esta seção descreve como isso é feito, o que é medido e como cada cenário é avaliado.

### 3.1 Execução

A partir da comunicação por SSH, a máquina de teste foi acessada e instruida a executar os testes, para, posteriormente, fazer a coleta dos resultados de forma remota. Abaixo estão os arquivos utilizados para acesso remoto e os que são executados nas máquinas do laboratório. Existem dois arquivos para a máquina remota, divididos pelos testes que executam.

| Arquivo executado na máquina de fora do laboratório| Teste | Arquivo executado na máquina do laboratório |
|---|---|---|
| [`teste_escalonamento.py`](scripts/teste_escalonamento.py) | T1 | [`t1_escalonamento/remoto_t1.py`](scripts/t1_escalonamento/remoto_t1.py) |
| [`teste_carga.py`](scripts/teste_carga.py) | T2 e T3 | [`t2_carga/remoto_t2.py`](scripts/t2_carga/remoto_t2.py) |

Os dois arquivos locais usam o [`controle_remoto.py`](scripts/controle_remoto.py), sendo o arquivo que contém o padrão dos comandos aceitos. Abaixo estão exemplos de como executar os arquivos.

```bash
python3 teste_escalonamento.py <comando> --senha --maquina larsid01   # T1
python3 teste_carga.py         <comando> --senha --maquina larsid01   # T2 e T3
```

| Comando | O que faz |
|---|---|
| `iniciar` | Verifica se a máquina está livre, envia os scripts e inicia o teste em segundo plano |
| `status` | Mostra o andamento e os cenários de teste concluídos |
| `baixar` | Copia os resultados da máquina para `resultados/` |
| `parar` | Interrompe o teste, remove a Tangle e mantém o que já foi medido |

`--senha`: pede a senha do SSH uma vez.

`--maquina`: indica a máquina do laboratório (padrão:
larsid01).

Cada **cenário** é uma combinação de parâmetros (número de nós e taxa de
mensagens) e começa com uma Tangle nova. O teste termina, ou passa para o próximo
número de nós, no primeiro cenário saturado.

### 3.2 Medições

A base dos testes de capacidade é a partir do monitoramento dos limites de recursos das máquinas. Assim, a cada 15 s são registrados:

| Origem | Medidas | Fonte |
|---|---|---|
| Máquina | CPU, iowait, load, memória disponível, swap | `/proc/stat`, `/proc/meminfo`, `/proc/loadavg` |
| Containers | CPU, memória e tráfego de rede de cada container | `docker stats` |
| Nós | `isHealthy`, milestone mais recente e confirmado, peers conectados, tempo de resposta da API | `/api/v1/info` e `/api/v1/peers` |
| Carga (testes T2 e T3) | Mensagens enviadas e aceitas, erros, tempo de resposta do envio, tempo até a confirmação | Gerador de carga |

Para todo início de teste, antes do primeiro cenário, a máquina é medida sem nenhuma Tangle
(linha de base). Essa medida serve de referência para o critério de swap. O swap é a área do
disco que o Linux usa quando a memória RAM acaba. Um aumento do swap em relação à linha de base
indica que a Tangle passou a precisar de mais memória do que a máquina tem livre.

### 3.3 Geração de carga

Foi preciso implementar uma entidade que fizesse o papel do cliente e gerasse carga para serem registradas nos nós. O gerador roda na mesma máquina que os nós e envia mensagens de dados indexadas e com carga útil de 256 bytes. O registro é feito
por `POST /api/v1/messages`, alternando entre os nós. O nó que recebe a mensagem escolhe os
*parents* dela e calcula o PoW.

O envio segue uma taxa fixa (mensagens por segundo), sem esperar a resposta de uma mensagem para
enviar a próxima. 

### 3.4 Critérios

Cada amostra coletada nos testes é verificada com base nos seguintes critérios:

| Tipo | Condição |
|---|---|
| Sincronia | Algum nó sem responder; `isHealthy = false`; diferença > 2 milestones entre os nós ou entre o mais recente e o confirmado; peers faltando; nenhum milestone novo em 3 intervalos do coordenador |
| Carga | Mais de 5 % de envios com erro; mensagens aceitas abaixo de 90 % da taxa pedida; fila do gerador acima de 5 s de mensagens |
| Hardware | CPU ≥ 95 %; memória disponível < 10 %; swap cresceu mais de 256 MB; tempo de resposta da API com mediana > 1 s |

A partir dos critérios é feito o veredito do cenário, podendo ser:

| Veredito | Condição |
|---|---|
| Saturado | ≥ 25 % das amostras com problema de sincronia ou de carga, Tangle não subiu, ou memória disponível abaixo de 5 %  |
| Instável | Alguma amostra com problema de sincronia ou de carga, ou ≥ 25 % das amostras com alerta de hardware |
| Estável | Nenhum dos anteriores |

### 3.5 Resultados gravados

Cada execução gera uma pasta em `resultados/`:

| Arquivo | Conteúdo |
|---|---|
| `patamares.csv` | Uma linha por cenário, com veredito e médias  |
| `host.csv`, `containers.csv`, `nos.csv` | Amostras da máquina, dos containers e dos nós |
| `carga.csv` | Amostras do gerador (T2 e T3) |
| `meta.json` | Parâmetros, critérios, hardware e resumo de cada cenário |
| `*.log` | Saída do teste e da subida de cada Tangle |

## 4. Teste 1: nós sem carga

O teste mede quantos nós uma máquina suporta ao mesmo tempo, sem envio de mensagens. A Tangle
fica ativa apenas com o coordenador emitindo milestones. Cada cenário sobe uma Tangle nova com
N nós, mede a máquina por 10 minutos (2 de aquecimento e 8 de avaliação) e remove a Tangle antes
do próximo cenário.

Valores de N testados: 1, 2, 4, 6, 8, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96, 128 e 160.

```bash
python3 teste_escalonamento.py iniciar --senha --nos 1 2 4 6 8 12 16 20 24 32 40 48
python3 teste_escalonamento.py iniciar --senha --nos 64 80 96 128 160 --nome extensao
```

Resultados no perfil A:

| Nós | Veredito | Memória da Tangle | Memória por container | CPU da máquina | Resposta da API |
|---:|---|---:|---:|---:|---:|
| 1 | estável | 0,07 GB | 35,5 MB | 0,3 % | 1 ms |
| 8 | estável | 0,32 GB | 36,0 MB | 0,7 % | 2 ms |
| 16 | estável | 0,63 GB | 37,7 MB | 1,2 % | 4 ms |
| 48 | estável | 2,13 GB | 44,5 MB | 4,2 % | 8 ms |
| 96 | estável | 5,24 GB | 55,3 MB | 11,6 % | 11 ms |
| 128 | estável | 7,65 GB | 60,7 MB | 18,8 % | 14 ms |
| 160 | instável | 10,51 GB | 66,9 MB | 28,7 % | 16 ms |

Tabela completa: [`resultados/resumo.md`](resultados/resumo.md).

Todos os cenários até 128 nós foram estáveis. Com 160 nós, a Tangle ocupou 10,5 GB, a memória
disponível caiu para cerca de 1,7 GB e o swap cresceu 801 MB, gerando alerta de hardware em todas
as amostras. Nenhum problema de sincronia
foi registrado.

![Memória usada pela Tangle](graficos/t1_memoria.png)

A memória de cada container cresce com o número de nós da rede, porque na malha completa cada nó
mantém uma conexão com cada um dos outros. Uma reta ajustada aos valores medidos dá a estimativa:

> memória por container ≈ 35 MB + 0,2 MB × N

em que 35 MB é o custo de um nó sozinho e 0,2 MB é o custo de cada conexão. A memória total da
Tangle é esse valor multiplicado por N + 1 (os nós e o coordenador). Exemplo: 100 nós →
55 MB por container → cerca de 5,6 GB no total. A estimativa vale para a faixa testada (1 a
160 nós), sem carga.

![Memória por container](graficos/t1_memoria_por_no.png)

A CPU da máquina sem carga cresce mais rápido que o número de nós (4,2 % com 48 nós e 28,7 % com
160), mas não chegou a limitar nenhum cenário.

![CPU sem carga](graficos/t1_cpu.png)

**Conclusão:** sem carga, o limite da máquina é a memória. O perfil A suporta até 128 nós de forma estável; com
160 a rede ainda funciona, mas a máquina passa a usar swap.

## 5. Teste 2: carga com 8 nós

O teste mede quantas mensagens por segundo a Tangle suporta com um número fixo de nós. Foi
usada uma Tangle com 8 nós, e o gerador de carga enviou mensagens em taxas
crescentes: 1, 2, 5, 10, 20, 50, 100 e 200 mensagens por segundo. Cada taxa é um cenário de
5 minutos (1 de aquecimento e 4 de avaliação), todos na mesma Tangle.

```bash
python3 teste_carga.py iniciar --senha --nos 8 --taxas 1 2 5 10 20 50 100 200
```

Resultados no perfil A:

| Taxa pedida | Veredito | Mensagens aceitas | Resposta do envio (mediana) | Resposta do envio (p95) | Confirmação (mediana) | CPU da máquina |
|---:|---|---:|---:|---:|---:|---:|
| 1 msg/s | estável | 1,0 msg/s | 42 ms | 164 ms | 6,4 s | 1,4 % |
| 5 msg/s | estável | 5,0 msg/s | 37 ms | 158 ms | 6,6 s | 4,0 % |
| 20 msg/s | estável | 20,0 msg/s | 36 ms | 152 ms | 7,9 s | 12,2 % |
| 50 msg/s | estável | 50,0 msg/s | 34 ms | 145 ms | 7,2 s | 27,9 % |
| 100 msg/s | estável | 100,0 msg/s | 43 ms | 189 ms | 6,8 s | 63,2 % |
| 200 msg/s | saturado | 122,2 msg/s | 1.168 ms | 6.220 ms | 12,0 s | 100,0 % |

Mediana: metade dos envios levou até esse tempo. 

p95: 95 % dos envios levaram até esse tempo.

Tabela completa: [`resultados/resumo.md`](resultados/resumo.md).

Todas as taxas até 100 msg/s foram estáveis. Os nós aceitaram todas as mensagens enviadas, sem
erros. A 200 msg/s, os nós aceitaram apenas 122 msg/s, e as demais ficaram acumuladas na fila do
gerador.

![Vazão com 8 nós](graficos/t2_vazao.png)

A CPU da máquina cresce com a taxa, cerca de 0,6 % por mensagem por segundo, e chegou a 100 % a
200 msg/s. A memória não foi a limitação, já que ficou abaixo de 3,1 GB em todas
as taxas.

![CPU com carga](graficos/t2_cpu.png)

O tempo de resposta do envio ficou estável (mediana de 34 a 43 ms) até 100 msg/s e subiu para
1,2 s na mediana e 6,2 s no p95 a 200 msg/s.

![Tempo de resposta do envio](graficos/t2_latencia_post.png)

O tempo até a confirmação ficou entre 6,2 e 7,9 s na mediana até 100 msg/s, coerente com o
intervalo de 10 s entre milestones, e subiu para 12 s a 200 msg/s. Nenhum problema de sincronia foi registrado.

**Conclusão:** com carga, o limite da máquina é a CPU. Com 8 nós, o perfil A suporta até 100 msg/s de forma
estável; o limite está entre 100 e 200 msg/s, com vazão máxima medida de 122 msg/s.

## 6. Teste 3: nós e carga

O teste combina os dois testes anteriores. Repete a carga crescente do T2 com diferentes números de nós,
para medir como a capacidade de carga muda com o tamanho da rede. Foram usadas Tangles com 4, 16,
48 e 96 nós e taxas de 5, 20, 50, 80, 100, 120, 150 e 200 mensagens por segundo. Para cada N, a
Tangle sobe uma vez e passa pelas taxas em ordem, até a primeira taxa saturada; então o teste
passa para o próximo N. Cada cenário dura 5 minutos (1 de aquecimento e 4 de avaliação).

```bash
python3 teste_carga.py iniciar --senha --nos 4 16 48 96 \
        --taxas 5 20 50 80 100 120 150 200 --nome t3
```

Resultados no perfil A:

| Nós | Maior taxa estável | Primeira taxa não estável | Vazão máxima medida | CPU na maior taxa estável |
|---:|---:|---|---:|---:|
| 4 | 120 msg/s | 150 msg/s (saturado) | 129 msg/s | 80,5 % |
| 16 | 80 msg/s | 100 msg/s (instável), 120 msg/s (saturado) | 101 msg/s | 73,7 % |
| 48 | 20 msg/s | 50 msg/s (saturado) | 33 msg/s | 78,2 % |
| 96 | 5 msg/s | 20 msg/s (saturado) | 8 msg/s | 80,2 % |

Tabela completa, com todas as taxas de cada N: [`resultados/resumo.md`](resultados/resumo.md).

A maior taxa estável cai à medida que o número de nós aumenta: de 120 msg/s com 4 nós para
5 msg/s com 96. Como as taxas testadas são discretas, o limite real de cada N fica entre a maior
taxa estável e a taxa seguinte.

![Maior taxa estável por quantidade de nós](graficos/t3_capacidade.png)

![Vazão por quantidade de nós](graficos/t3_vazao.png)

Com a mesma taxa de mensagens, a CPU da máquina aumenta com o número de nós. A 5 msg/s, a CPU
foi de 3,2 % com 4 nós, 5,9 % com 16, 22,7 % com 48 e 80,2 % com 96. Na malha completa, cada
mensagem é repassada e validada por todos os nós, então cada nó a mais aumenta o processamento
de todas as mensagens.

![CPU com a mesma carga](graficos/t3_cpu.png)

Os nós continuaram sincronizados em todos os cenários. Nos cenários saturados, o problema
registrado foi de carga: vazão abaixo de 90 % da taxa pedida e fila acumulada no gerador.

Com 96 nós, cada rodada de medição levou cerca de 25 s em vez de 15 s, porque o `docker stats`
fica lento com muitos containers e a CPU estava em 100 %. Por isso o cenário de 96 nós a
20 msg/s teve 9 amostras avaliadas em vez de 16.

**Conclusão:** o número de nós e a taxa de mensagens disputam a mesma CPU. Quanto mais nós, menor a carga que a
máquina suporta. Uma máquina do perfil A que mantém 128 nós sem carga mantém apenas 5 msg/s com
96 nós.

## 7. Regras para definir quantidade de nós

Valores medidos numa máquina do perfil A, com a configuração da seção 1.

### 7.1 Resumo

| Situação | Limite estável medido | Limite que causa |
|---|---|---|
| Nós sem carga | 128 nós | Memória (com 160 nós a máquina passa a usar swap) |
| Carga com 4 nós | 120 msg/s | CPU |
| Carga com 8 nós | 100 msg/s | CPU |
| Carga com 16 nós | 80 msg/s | CPU |
| Carga com 48 nós | 20 msg/s | CPU |
| Carga com 96 nós | 5 msg/s | CPU |

| Medida | Valor |
|---|---|
| Memória por container | ≈ 35 MB + 0,2 MB × N (N = quantidade de nós da rede) |
| Tempo até a confirmação | 6 a 8 s na mediana, com milestone a cada 10 s |
| Tempo de subida da Tangle | cerca de 3,6 s por nó (8 min com 128 nós) |

### 7.2 Como dimensionar um experimento

Antes de executar um experimento, três verificações indicam se ele cabe numa máquina do perfil A.
O exemplo usado nas três é um experimento com **30 nós** e **10 sensores**, cada um enviando
1 mensagem a cada 2 s.

**Memória.** Cada container usa uma quantidade fixa de memória mais uma parte que cresce com o tamanho da
rede, porque na malha completa cada nó mantém uma conexão com cada um dos outros:

> memória por container ≈ 35 MB + 0,2 MB × N

A Tangle tem N + 1 containers (os nós e o coordenador), então a memória total é:

> memória da Tangle ≈ (N + 1) × (35 + 0,2 × N) MB

1. **Calcular a memória por container.** Exemplo: 35 + 0,2 × 30 = **41 MB**.
2. **Calcular o total.** Exemplo: 31 containers × 41 MB ≈ **1,3 GB**.
3. **Comparar com a RAM da máquina** (14,5 GB no perfil A). O maior valor estável medido foi
   7,65 GB (128 nós); com 10,5 GB (160 nós) a máquina passou a usar swap. No exemplo, 1,3 GB
   está bem abaixo desses valores: a Tangle cabe.

Os demais programas do experimento que rodarem na mesma máquina também usam memória e devem ser
somados à Tangle.

**Carga.** A carga é o total de mensagens por segundo que todos os programas do experimento (sensores,
gateways, aplicações) enviam para a Tangle, somados.

1. **Calcular a taxa total.** Somar as mensagens por segundo de cada programa. Exemplo:
   10 sensores × 0,5 msg/s = **5 msg/s**.
2. **Escolher a linha da tabela 7.1.** Usar o número de nós testado igual ao do experimento ou,
   se ele não foi testado, o **imediatamente acima**. Exemplo: 30 nós → linha de 48 nós →
   limite de **20 msg/s**. A linha de cima é usada porque a capacidade de carga cai quando o
   número de nós aumenta: o limite de 48 nós vale com segurança para 30, enquanto o de 16 nós
   (80 msg/s) seria maior do que 30 nós suportam.
3. **Comparar.** A taxa total deve ficar abaixo do limite da linha escolhida. No exemplo,
   5 msg/s < 20 msg/s: a máquina aguenta.

Acima do limite, a Tangle continua sincronizada, mas não processa todas as mensagens: parte
delas é recusada ou demora segundos para ser aceita, e a CPU fica em 100 %. Num experimento,
isso aparece como perda de mensagens e atrasos que não fazem parte do sistema avaliado.

Os limites valem para mensagens de dados de 256 bytes, enviadas aos nós por
`POST /api/v1/messages`, com o PoW calculado pelo nó. Mensagens maiores, transações
com tokens ou PoW feito pelo cliente podem ter limites diferentes.

**Tempo.** Dois tempos devem entrar no planejamento:

1. **Subida da Tangle.** A Tangle leva cerca de 3,6 s por nó para ficar pronta, com todos os
   nós sincronizados. O experimento só deve começar depois disso. Exemplo:
   30 nós × 3,6 s ≈ **2 minutos**.
2. **Confirmação de cada mensagem.** Uma mensagem aceita pelo nó só é confirmada quando o
   coordenador emite o próximo milestone. Com milestones a cada 10 s, a confirmação levou de
   6 a 8 s na mediana. Se o experimento depende de mensagens confirmadas, por
   exemplo para ler um dado registrado por outro programa, cada leitura deve contar com esse
   atraso.

Acima do limite de carga, a confirmação também fica mais lenta: chegou a 12 s na mediana
nos cenários saturados.

Resumo do exemplo:

| Verificação | Cálculo | Limite | Resultado |
|---|---|---|---|
| Memória | 31 × 41 MB ≈ 1,3 GB | 7,65 GB (maior valor estável medido) | Cabe |
| Carga | 10 × 0,5 = 5 msg/s | 20 msg/s (linha de 48 nós) | Aguenta |
| Tempo | 30 × 3,6 s ≈ 2 min de subida | — | Começar após 2 min; confirmação em 6 a 8 s |

Se o experimento precisa de muitos nós e de carga alta ao mesmo tempo, os dois não cabem juntos
numa máquina: é preciso reduzir o número de nós, a taxa de mensagens, ou dividir a Tangle entre
máquinas.

## 8. Limitações das análises

- **Uma execução por cenário.** Cada cenário foi executado uma vez. Não há repetições para medir
  a variação entre execuções.
- **Todos os nós numa mesma máquina.** O tráfego entre os nós não passa pela rede física do
  laboratório. O efeito de distribuir a Tangle entre máquinas não foi medido.
- **Malha completa.** Todos os testes usam malha completa (cada nó conectado a todos os outros).
  Topologias com menos conexões por nó não foram testadas.
- **Configuração fixa da Tangle.** Foram usados `minPoWScore = 100`, PoW calculado pelo nó com
  1 thread (`powWorkerCount: 1`) e milestones a cada 10 s. Outros valores mudam o custo de cada
  mensagem e o tempo de confirmação, e não foram testados.
- **Um tipo de mensagem.** A carga usou apenas mensagens de dados de 256 bytes. Mensagens
  maiores não foram testadas.
- **Taxas discretas.** Nos testes de carga, o limite real de cada número de nós fica entre a
  maior taxa estável e a taxa seguinte testada.

## 9. Reprodução e estrutura do repositório

Os scripts e comandos abaixo permitem repetir os testes em qualquer máquina do laboratório.

### 9.1 Requisitos

| Onde | Requisitos |
|---|---|
| Máquina local (controle) | Python 3.12 ou superior, `ssh`, acesso às máquinas do laboratório (senha ou chave); `matplotlib` e `pandas` para os gráficos |
| Máquinas do laboratório | Docker e Python 3; a imagem do Hornet é baixada automaticamente se não existir |

### 9.2 Execução dos testes

Todos os comandos são executados na máquina local, a partir da pasta `scripts/`. As máquinas são
compartilhadas: antes de iniciar um teste, é preciso verificar se a máquina está livre.

```bash
cd scripts

# 1. Verificar se as máquinas estão livres (containers, usuários logados, carga)
python3 verificar_maquinas.py --senha --maquinas larsid01

# 2. Inventário de hardware 
python3 inventario_maquinas.py --senha

# 3. Teste 1: nós sem carga
python3 teste_escalonamento.py iniciar --senha --maquina larsid01 \
        --nos 1 2 4 6 8 12 16 20 24 32 40 48 64 80 96 128 160

# 4. Teste 2: carga com 8 nós 
python3 teste_carga.py iniciar --senha --maquina larsid01 \
        --nos 8 --taxas 1 2 5 10 20 50 100 200

# 5. Teste 3: nós e carga 
python3 teste_carga.py iniciar --senha --maquina larsid01 \
        --nos 4 16 48 96 --taxas 5 20 50 80 100 120 150 200

# Acompanhar e baixar os resultados 
python3 teste_escalonamento.py status --senha --maquina larsid01
python3 teste_escalonamento.py baixar --senha --maquina larsid01

# 6. Gerar gráficos e tabelas
python3 gerar_graficos.py
```

O Teste 1 e os testes de carga não podem rodar ao mesmo tempo na mesma máquina: o comando
`iniciar` recusa se já houver uma Tangle de teste em execução. Para interromper um teste, usar o
comando `parar`, que remove a Tangle e mantém o que já foi medido. Containers que sobrarem de um
teste interrompido podem ser removidos com `remover_containers.py`.

Para subir uma Tangle fora dos testes, por exemplo para estudo ou desenvolvimento, o script de
montagem pode ser usado diretamente numa máquina com Docker:

```bash
./subir_tangle.sh 4        # 4 nós + coordenador; API do node0 em http://localhost:14265
./subir_tangle.sh parar    # remove a Tangle
```

### 9.3 Estrutura do repositório

```
scripts/
  verificar_maquinas.py      verifica se as máquinas estão livres (SSH, Docker, containers, carga)
  inventario_maquinas.py     inventário de hardware das máquinas
  remover_containers.py      remove containers que sobrarem de testes interrompidos
  teste_escalonamento.py     controle do Teste 1 (máquina local)
  teste_carga.py             controle dos Testes 2 e 3 (máquina local)
  controle_remoto.py         comandos iniciar, status, baixar e parar, usados pelos dois acima
  t1_escalonamento/
    remoto_t1.py             Teste 1, executado na máquina do laboratório
  t2_carga/
    remoto_t2.py             Testes 2 e 3 e gerador de carga, executados na máquina do laboratório
  subir_tangle.sh            monta a Tangle com N nós e um coordenador 
  hornet_config/             modelos de configuração do nó e do coordenador
  teste_swarm.sh             verifica se o Docker Swarm funciona entre máquinas (não usado nos testes)
  gerar_graficos.py          gera os gráficos e o resumo a partir dos resultados
resultados/
  inventario/                inventário de hardware
  t1/t1_20261203_174407/     Teste 1, perfil A, de 1 a 48 nós
  t1/t1_extensao/            Teste 1, perfil A, de 64 a 160 nós
  t2/t2_20261203_234351/     Teste 2, perfil A
  t2/t2_t3/                  Teste 3, perfil A
  resumo.md                  tabelas completas de todos os testes
graficos/                    gráficos usados neste documento
```
