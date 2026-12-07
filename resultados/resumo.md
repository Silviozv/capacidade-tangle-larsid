# Resumo dos resultados

Gerado por `scripts/gerar_graficos.py` a partir dos CSVs em `resultados/`.

## T1 · Escalonamento de nós (sem carga)

Maior N estável: **128**

| Nós | Veredito | Memória Tangle (GB) | MB/container | CPU máquina (%) | Latência API (ms) | Subida (s) |
|---:|---|---:|---:|---:|---:|---:|
| 1 | estável | 0,07 | 35,5 | 0,3 | 1 | 19 |
| 2 | estável | 0,10 | 35,3 | 0,4 | 1 | 22 |
| 4 | estável | 0,17 | 35,7 | 0,5 | 1 | 29 |
| 6 | estável | 0,24 | 35,6 | 0,6 | 2 | 36 |
| 8 | estável | 0,32 | 36,0 | 0,7 | 2 | 43 |
| 12 | estável | 0,46 | 36,6 | 1,0 | 3 | 57 |
| 16 | estável | 0,63 | 37,7 | 1,2 | 4 | 70 |
| 20 | estável | 0,79 | 38,5 | 1,5 | 4 | 84 |
| 24 | estável | 0,96 | 39,3 | 1,8 | 5 | 98 |
| 32 | estável | 1,32 | 41,0 | 2,5 | 7 | 125 |
| 40 | estável | 1,71 | 42,7 | 3,3 | 7 | 152 |
| 48 | estável | 2,13 | 44,5 | 4,2 | 8 | 180 |
| 64 | estável | 3,06 | 48,2 | 6,2 | 9 | 235 |
| 80 | estável | 4,14 | 52,3 | 8,7 | 10 | 290 |
| 96 | estável | 5,24 | 55,3 | 11,6 | 11 | 355 |
| 128 | estável | 7,65 | 60,7 | 18,8 | 14 | 466 |
| 160 | instável | 10,51 | 66,9 | 28,7 | 16 | 576 |

## T2 · Carga progressiva com 8 nós

| Taxa pedida | Veredito | Aceitas (msg/s) | Falhas (%) | POST mediana (ms) | POST p95 (ms) | Confirmação mediana (s) | CPU máquina (%) |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | estável | 1,0 | 0,0 | 42 | 164 | 6,4 | 1,4 |
| 2 | estável | 2,0 | 0,0 | 39 | 139 | 6,2 | 2,0 |
| 5 | estável | 5,0 | 0,0 | 37 | 158 | 6,6 | 4,0 |
| 10 | estável | 10,0 | 0,0 | 37 | 139 | 7,3 | 6,7 |
| 20 | estável | 20,0 | 0,0 | 36 | 152 | 7,9 | 12,2 |
| 50 | estável | 50,0 | 0,0 | 34 | 145 | 7,2 | 27,9 |
| 100 | estável | 100,0 | 0,0 | 43 | 189 | 6,8 | 63,2 |
| 200 | **saturado** | 122,2 | 1,9 | 1.168 | 6.220 | 12,0 | 100,0 |

## T3 · Nós × carga

| Nós | Maior taxa estável (msg/s) | Vazão máxima medida (msg/s) |
|---:|---:|---:|
| 4 | 120 | 129 |
| 16 | 80 | 101 |
| 48 | 20 | 33 |
| 96 | 5 | 8 |

### 4 nós

| Taxa pedida | Veredito | Aceitas (msg/s) | Falhas (%) | POST mediana (ms) | POST p95 (ms) | Confirmação mediana (s) | CPU máquina (%) |
|---:|---|---:|---:|---:|---:|---:|---:|
| 5 | estável | 5,0 | 0,0 | 37 | 142 | 6,5 | 3,2 |
| 20 | estável | 20,0 | 0,0 | 36 | 144 | 7,8 | 10,0 |
| 50 | estável | 50,0 | 0,0 | 35 | 148 | 7,3 | 24,1 |
| 80 | estável | 80,0 | 0,0 | 36 | 154 | 6,9 | 39,2 |
| 100 | estável | 100,0 | 0,0 | 40 | 177 | 6,9 | 53,9 |
| 120 | estável | 120,0 | 0,0 | 60 | 303 | 6,8 | 80,5 |
| 150 | **saturado** | 128,9 | 1,2 | 1.184 | 5.997 | 12,2 | 99,9 |

### 16 nós

| Taxa pedida | Veredito | Aceitas (msg/s) | Falhas (%) | POST mediana (ms) | POST p95 (ms) | Confirmação mediana (s) | CPU máquina (%) |
|---:|---|---:|---:|---:|---:|---:|---:|
| 5 | estável | 5,0 | 0,0 | 38 | 148 | 6,5 | 5,9 |
| 20 | estável | 20,0 | 0,0 | 35 | 145 | 8,2 | 18,4 |
| 50 | estável | 50,0 | 0,0 | 39 | 161 | 7,2 | 43,8 |
| 80 | estável | 80,0 | 0,0 | 50 | 228 | 6,8 | 73,7 |
| 100 | instável | 99,5 | 0,2 | 596 | 3.135 | 9,5 | 100,0 |
| 120 | **saturado** | 101,0 | 2,2 | 1.503 | 6.605 | 12,5 | 100,0 |

### 48 nós

| Taxa pedida | Veredito | Aceitas (msg/s) | Falhas (%) | POST mediana (ms) | POST p95 (ms) | Confirmação mediana (s) | CPU máquina (%) |
|---:|---|---:|---:|---:|---:|---:|---:|
| 5 | estável | 5,0 | 0,1 | 41 | 151 | 6,7 | 22,7 |
| 20 | estável | 20,0 | 0,0 | 75 | 316 | 8,5 | 78,2 |
| 50 | **saturado** | 33,2 | 3,8 | 1.893 | 7.424 | 16,6 | 100,0 |

### 96 nós

| Taxa pedida | Veredito | Aceitas (msg/s) | Falhas (%) | POST mediana (ms) | POST p95 (ms) | Confirmação mediana (s) | CPU máquina (%) |
|---:|---|---:|---:|---:|---:|---:|---:|
| 5 | estável | 5,0 | 0,0 | 88 | 360 | 6,9 | 80,2 |
| 20 | **saturado** | 8,3 | 12,2 | 2.761 | 8.631 | 19,9 | 100,0 |

