#!/usr/bin/env bash
# =====================================================================
# Sobe uma Tangle privada (IOTA Chrysalis, Hornet 1.2) usando só Docker:
# N nós Hornet + 1 coordenador, todos na mesma máquina.
#
# Cada nó tem todos os outros como peer (malha completa). O coordenador
# emite um milestone a cada COO_INTERVALO; é ele que confirma as mensagens.
#
# Etapas:
#   1. cria os containers parados (o Hornet ainda não roda)
#   2. gera a chave do coordenador
#   3. gera o config.json de cada container a partir de hornet_config/
#   4. gera a identidade P2P (PeerID) de cada container
#   5. escreve o peering.json de cada um (malha completa)
#   6. gera o snapshot inicial e copia para todos
#   7. faz o bootstrap do coordenador (cria o milestone 1)
#   8. inicia o Hornet em todos os containers
#   9. espera os nós ficarem saudáveis
#
# Uso:
#   ./subir_tangle.sh            # 2 nós + coordenador
#   ./subir_tangle.sh 4          # 4 nós + coordenador
#   ./subir_tangle.sh parar      # remove os containers desta Tangle
#
# Opções (variáveis de ambiente):
#   REDE=bridge        rede Docker usada pelos containers
#   PREFIXO=hornet     início do nome dos containers (hornet-node0, hornet-coo...)
#   COO_INTERVALO=60s  intervalo entre milestones
#   PUBLICAR_PORTAS=1  publica as portas do node0 no host (0 para não publicar)
#   TEMPLATES=...      pasta dos modelos de configuração (padrão: ./hornet_config)
# =====================================================================
set -euo pipefail

# Imagem Docker com o Hornet 1.2 (binário em /app/hornet)
IMG="larsid/fogbed-iota-node:v3.0.4-beta"
REDE="${REDE:-bridge}"
PREFIXO="${PREFIXO:-hornet}"
COO_INTERVALO="${COO_INTERVALO:-60s}"
PUBLICAR_PORTAS="${PUBLICAR_PORTAS:-1}"

# Rótulo colocado em todos os containers desta Tangle. Serve para achar
# (e apagar) só os containers dela, sem tocar nos de outras pessoas.
ROTULO="tcc.tangle=${PREFIXO}"

# Ajustes aplicados à configuração de todos os nós (etapa 3)
MIN_POW_SCORE=100            # dificuldade do PoW (quanto maior, mais CPU por mensagem)
MAX_RESULTS=50000            # máximo de resultados por consulta à API (padrão do Hornet: 1000)
SNAPSHOT_DEPTH=500           # profundidade dos snapshots (padrão do modelo: 50)
MAX_MILESTONES_TO_KEEP=5000  # pruning: milestones guardados antes de apagar os antigos

DIR_SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATES="${TEMPLATES:-${DIR_SCRIPT}/hornet_config}"

COO="${PREFIXO}-coo"

# Remove os containers com o rótulo desta Tangle e a rede, se foi este script que a criou
parar() {
    local ids
    ids=$(docker ps -aq --filter "label=${ROTULO}")
    if [ -n "$ids" ]; then
        echo "==> Removendo containers da Tangle (${PREFIXO})..."
        echo "$ids" | xargs docker rm -f >/dev/null
    fi
    if docker network inspect "$REDE" -f '{{index .Labels "tcc.tangle"}}' 2>/dev/null | grep -qx "$PREFIXO"; then
        docker network rm "$REDE" >/dev/null && echo "==> Rede ${REDE} removida."
    fi
}

if [ "${1:-}" = "parar" ]; then
    parar
    exit 0
fi

N_NOS="${1:-2}"
if ! [[ "$N_NOS" =~ ^[0-9]+$ ]] || [ "$N_NOS" -lt 1 ]; then
    echo "Uso: $0 [quantidade_de_nos >= 1] | parar"
    exit 1
fi

NOS=()
for ((i = 0; i < N_NOS; i++)); do NOS+=("${PREFIXO}-node${i}"); done
TODOS=("${NOS[@]}" "$COO")

# Pasta temporária para chaves e configurações (apagada ao sair)
TRAB=$(mktemp -d)
trap 'rm -rf "$TRAB"' EXIT

# Lê o valor de uma linha "Chave: valor" da saída das ferramentas do Hornet
campo() { awk -F : -v chave="$2" '$1 ~ chave {print $2}' "$1" | sed 's/ \+//g' | tr -d '\n\r'; }

# IP do container na rede da Tangle
ip_de() { docker inspect -f "{{(index .NetworkSettings.Networks \"${REDE}\").IPAddress}}" "$1"; }

# ---------------------------------------------------------------------
# Preparação: confere os arquivos, baixa a imagem e limpa a execução anterior
# ---------------------------------------------------------------------
echo "==> Verificando pré-requisitos..."
for f in config-node.json config-coo.json; do
    if [ ! -f "${TEMPLATES}/${f}" ]; then
        echo "ERRO: modelo ${TEMPLATES}/${f} não encontrado."
        exit 1
    fi
done
command -v python3 >/dev/null || { echo "ERRO: python3 não encontrado."; exit 1; }
docker image inspect "$IMG" >/dev/null 2>&1 || docker pull "$IMG"

echo "==> Limpando execução anterior (se houver)..."
parar

if [ "$REDE" != "bridge" ] && ! docker network inspect "$REDE" >/dev/null 2>&1; then
    echo "==> Criando rede ${REDE}..."
    docker network create --label "$ROTULO" "$REDE" >/dev/null
fi

# ---------------------------------------------------------------------
# 1. Containers parados
# O container roda apenas "tail -f /dev/null". Isso permite copiar arquivos
# e obter o IP de todos antes de iniciar o Hornet.
# ---------------------------------------------------------------------
echo "==> [1/9] Criando ${N_NOS} nó(s) + coordenador (ainda parados)..."
for nome in "${NOS[@]}"; do
    portas=()
    # Só o node0 publica portas no host: dashboard, MQTT e API REST
    if [ "$nome" = "${NOS[0]}" ] && [ "$PUBLICAR_PORTAS" = 1 ]; then
        portas=(-p 1881:8081 -p 1894:1883 -p 14265:14265)
    fi
    docker run -d --name "$nome" --hostname "$nome" --label "$ROTULO" \
        --network "$REDE" "${portas[@]}" "$IMG" tail -f /dev/null >/dev/null
done
docker run -d --name "$COO" --hostname "$COO" --label "$ROTULO" \
    --network "$REDE" -e COO_PRV_KEYS='' "$IMG" tail -f /dev/null >/dev/null

declare -A IP
for nome in "${TODOS[@]}"; do
    IP[$nome]=$(ip_de "$nome")
    echo "    ${nome}: ${IP[$nome]}"
done

# ---------------------------------------------------------------------
# 2. Chave do coordenador
# A privada fica só no coordenador (assina os milestones). A pública vai
# para todos os nós (para validar a assinatura dos milestones).
# ---------------------------------------------------------------------
echo "==> [2/9] Gerando a chave do coordenador..."
docker exec "$COO" bash -c 'mkdir -p /app/coo-state && ./hornet tool ed25519-key > coo-milestones-key-pair.txt'
docker cp -q "$COO":/app/coo-milestones-key-pair.txt "$TRAB/coo-key.txt"
COO_PRV_KEY=$(campo "$TRAB/coo-key.txt" "private key")
COO_PUB_KEY=$(campo "$TRAB/coo-key.txt" "public key")
echo "    chave pública: ${COO_PUB_KEY}"

# ---------------------------------------------------------------------
# 3. config.json de cada container
# Lê o modelo (config-node.json ou config-coo.json), aplica os ajustes
# abaixo e copia o resultado para /app/config.json no container.
# ---------------------------------------------------------------------
echo "==> [3/9] Gerando config.json de cada container..."
python3 - "$TEMPLATES" "$TRAB" "$COO" "$COO_INTERVALO" "$COO_PUB_KEY" \
    "$MIN_POW_SCORE" "$MAX_RESULTS" "$SNAPSHOT_DEPTH" "$MAX_MILESTONES_TO_KEEP" "${TODOS[@]}" <<'PY'
import json, os, sys

(templates, trab, coo, coo_intervalo, coo_pub_key,
 min_pow, max_results, snap_depth, max_ms) = sys.argv[1:10]
nomes = sys.argv[10:]

for nome in nomes:
    modelo = "config-coo.json" if nome == coo else "config-node.json"
    with open(os.path.join(templates, modelo), encoding="utf-8") as f:
        cfg = json.load(f)

    # a) Dificuldade do PoW e chave pública do coordenador.
    #    Precisam ser iguais em todos os nós, senão um rejeita as mensagens do outro.
    cfg.setdefault("protocol", {})["minPoWScore"] = int(min_pow)
    cfg["protocol"]["publicKeyRanges"][0]["key"] = coo_pub_key

    # b) Limite de resultados da API e profundidade dos snapshots
    cfg.setdefault("restAPI", {}).setdefault("limits", {})["maxResults"] = int(max_results)
    cfg.setdefault("snapshots", {})["depth"] = int(snap_depth)

    # c) Rede privada com peers fixos: desliga a busca automática de peers
    #    e a checagem de versão na internet. O MQTT continua ligado.
    node_cfg = cfg.setdefault("node", {})
    enabled = node_cfg.setdefault("enablePlugins", [])
    disabled = node_cfg.setdefault("disablePlugins", [])
    for plugin in ("Autopeering", "P2PDiscovery", "VersionCheck"):
        if plugin in enabled:
            enabled.remove(plugin)
        if plugin not in disabled:
            disabled.append(plugin)

    # d) Confere o banco ao iniciar, caso o processo tenha morrido sem fechar
    cfg.setdefault("db", {})["autoRevalidation"] = True

    # e) Mais tolerância a atraso do coordenador (modelo: 120s)
    cfg.setdefault("tangle", {})["milestoneTimeout"] = "300s"

    # f) Pruning: apaga dados antigos para o disco e a memória não crescerem sem limite
    cfg["pruning"] = {
        "milestones": {"enabled": True, "maxMilestonesToKeep": int(max_ms)},
        "size": {"enabled": True, "targetSize": "2GB",
                 "thresholdPercentage": 10.0, "cooldownTime": "5m"},
        "pruneReceipts": False,
    }

    # g) Limite de conexões. Cada nó se liga a todos os outros, então o
    #    limite precisa ser pelo menos o total de containers. Sem isso, o
    #    Hornet corta conexões quando a rede passa de ~10 nós.
    cm = cfg.setdefault("p2p", {}).setdefault("connectionManager", {})
    cm["highWatermark"] = max(int(cm.get("highWatermark", 10)), len(nomes) + 5)
    cm["lowWatermark"] = max(int(cm.get("lowWatermark", 5)), len(nomes))

    node_cfg["alias"] = nome
    if nome == coo:
        cfg["coordinator"]["interval"] = coo_intervalo

    with open(os.path.join(trab, f"config-{nome}.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)

print(f"    minPoWScore={min_pow}, maxResults={max_results}, snapshots.depth={snap_depth}, "
      f"pruning (maxMilestonesToKeep={max_ms}), coordenador a cada {coo_intervalo}")
PY
for nome in "${TODOS[@]}"; do
    docker cp -q "$TRAB/config-${nome}.json" "$nome":/app/config.json
done

# ---------------------------------------------------------------------
# 4. Identidade P2P
# Cada container recebe um par de chaves; o resumo da chave pública é o
# PeerID, usado pelos outros nós para autenticar a conexão.
# ---------------------------------------------------------------------
echo "==> [4/9] Gerando identidades P2P..."
declare -A PEERID
for nome in "${TODOS[@]}"; do
    docker exec "$nome" bash -c "./hornet tool p2pidentity-gen > ${nome}.identity.txt"
    docker cp -q "$nome":/app/"${nome}.identity.txt" "$TRAB/${nome}.identity.txt"
    PEERID[$nome]=$(campo "$TRAB/${nome}.identity.txt" "PeerID")
    if [ -z "${PEERID[$nome]}" ]; then
        echo "ERRO: não consegui ler o PeerID de ${nome}:"
        cat "$TRAB/${nome}.identity.txt"
        exit 1
    fi
    echo "    ${nome}: ${PEERID[$nome]}"
done

# ---------------------------------------------------------------------
# 5. peering.json (malha completa)
# Para cada container, a lista de todos os outros: IP, porta de gossip
# (15600) e PeerID.
# ---------------------------------------------------------------------
echo "==> [5/9] Ligando cada nó a todos os outros..."
for nome in "${TODOS[@]}"; do
    {
        echo '{"peers": ['
        sep=""
        for outro in "${TODOS[@]}"; do
            [ "$outro" = "$nome" ] && continue
            printf '%s{"alias": "%s", "multiAddress": "/ip4/%s/tcp/15600/p2p/%s"}' \
                "$sep" "$outro" "${IP[$outro]}" "${PEERID[$outro]}"
            sep=$',\n'
        done
        echo ']}'
    } > "$TRAB/peering-${nome}.json"
    docker cp -q "$TRAB/peering-${nome}.json" "$nome":/app/peering.json
done

# ---------------------------------------------------------------------
# 6. Snapshot inicial
# Estado de partida do ledger (um endereço com todos os tokens). É gerado
# uma vez e o mesmo arquivo é copiado para todos os nós.
# ---------------------------------------------------------------------
echo "==> [6/9] Gerando o snapshot inicial e copiando para todos..."
docker exec "$COO" bash -c './hornet tool ed25519-key > mint-key-pair.txt'
docker cp -q "$COO":/app/mint-key-pair.txt "$TRAB/mint-key.txt"
MINT_ADDR=$(campo "$TRAB/mint-key.txt" "ed25519 address")
docker exec "$COO" bash -c "mkdir -p /app/snapshots/private-tangle && \
    ./hornet tool snap-gen --networkID private-tangle --mintAddress ${MINT_ADDR} \
    --treasuryAllocation 1000000000 --outputPath /app/snapshots/private-tangle/full_snapshot.bin \
    > snap-gen.log 2>&1" || { docker exec "$COO" cat snap-gen.log; exit 1; }
docker cp -q "$COO":/app/snapshots/private-tangle/full_snapshot.bin "$TRAB/full_snapshot.bin"
for nome in "${NOS[@]}"; do
    docker exec "$nome" mkdir -p /app/snapshots/private-tangle
    docker cp -q "$TRAB/full_snapshot.bin" "$nome":/app/snapshots/private-tangle/full_snapshot.bin
done

# ---------------------------------------------------------------------
# 7. Bootstrap do coordenador
# Na primeira vez o coordenador precisa criar o milestone 1. Roda o Hornet
# em modo bootstrap, espera a linha "milestone issued (1)" e encerra.
# ---------------------------------------------------------------------
echo "==> [7/9] Fazendo o bootstrap do coordenador..."
docker exec -d "$COO" bash -c "COO_PRV_KEYS=${COO_PRV_KEY} ./hornet --cooBootstrap --cooStartIndex 0 > coo.bootstrap.log 2>&1"
ok=0
for _ in $(seq 1 45); do
    sleep 2
    if docker exec "$COO" grep -q "milestone issued (1)" coo.bootstrap.log 2>/dev/null; then ok=1; break; fi
done
if [ "$ok" != 1 ]; then
    echo "ERRO: bootstrap não confirmado em 90 s. Últimas linhas do log:"
    docker exec "$COO" tail -n 40 coo.bootstrap.log || true
    exit 1
fi
echo "    Coordenador bootstrapado ✅"
# O padrão começa com ^ para casar só com o Hornet, e não com o próprio
# "bash -c" que está rodando o pkill
docker exec "$COO" pkill -f '^\./hornet --cooBootstrap' || true
docker exec "$COO" rm -f /app/coo.bootstrap.container
# Espera o processo terminar e liberar o banco
for _ in $(seq 1 15); do
    docker exec "$COO" pgrep -f '^\./hornet --cooBootstrap' >/dev/null 2>&1 || break
    sleep 1
done
sleep 2

# ---------------------------------------------------------------------
# 8. Inicia o Hornet
# Um nó por vez, com 3 s de intervalo; o coordenador por último.
# ---------------------------------------------------------------------
echo "==> [8/9] Iniciando os nós e o coordenador..."
for nome in "${NOS[@]}"; do
    docker exec -d "$nome" bash -c "./hornet > ${nome}.log 2>&1"
    echo "    ${nome} iniciado"
    sleep 3
done
docker exec -d "$COO" bash -c "COO_PRV_KEYS=${COO_PRV_KEY} ./hornet > coo.log 2>&1"
echo "    ${COO} iniciado"

# ---------------------------------------------------------------------
# 9. Espera os nós ficarem saudáveis
# Consulta /api/v1/info de cada nó a cada 10 s (até 3 min) e procura
# "isHealthy": true.
# ---------------------------------------------------------------------

# Consulta direto do host. Se falhar (ex.: rede overlay do Docker Swarm,
# que o host não alcança), usa um container temporário na mesma rede.
info_no() {
    local url="http://${IP[$1]}:14265/api/v1/info"
    curl -s -m 5 "$url" 2>/dev/null \
        || docker run --rm --network "$REDE" busybox:1.36 wget -qO- -T 5 "$url" 2>/dev/null
}

echo "==> [9/9] Aguardando os nós sincronizarem com o coordenador (até ~3 min)..."
declare -A SAUDAVEL
for _ in $(seq 1 18); do
    sleep 10
    pendentes=0
    for nome in "${NOS[@]}"; do
        [ "${SAUDAVEL[$nome]:-}" = 1 ] && continue
        if info_no "$nome" | grep -q '"isHealthy": *true'; then
            SAUDAVEL[$nome]=1
            echo "    ${nome}: saudável ✅"
        else
            pendentes=$((pendentes + 1))
        fi
    done
    [ "$pendentes" = 0 ] && break
done

# ---------------------------------------------------------------------
# Resumo
# ---------------------------------------------------------------------
echo ""
echo "==========================================================="
echo "Tangle no ar: ${N_NOS} nó(s) + coordenador (rede ${REDE})"
for nome in "${NOS[@]}"; do
    marca="ainda não saudável ⚠️"
    [ "${SAUDAVEL[$nome]:-}" = 1 ] && marca="saudável"
    echo "  ${nome}: ${IP[$nome]}  (${marca})"
done
echo "  ${COO}: ${IP[$COO]}"
echo ""
[ "$PUBLICAR_PORTAS" = 1 ] && echo "No host: API http://localhost:14265 | MQTT localhost:1894 | dashboard http://localhost:1881 (node0)"
echo ""
echo "Logs:"
echo "  docker exec ${NOS[0]} tail -f ${NOS[0]}.log"
echo "  docker exec ${COO} tail -f coo.log"
echo "Para derrubar tudo:"
echo "  $0 parar"
echo "==========================================================="
