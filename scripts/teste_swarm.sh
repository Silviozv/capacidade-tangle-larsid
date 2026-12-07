#!/usr/bin/env bash
# =====================================================================
# Verifica se o Docker Swarm funciona entre as máquinas do laboratório.
#
# Uma Tangle distribuída em várias máquinas precisa de uma rede que ligue os
# containers de todas elas: a rede overlay do Docker, que exige um Swarm.
#
# Executado na máquina local. Tudo é feito por SSH, sem sudo:
#   1. confere que as máquinas estão livres (fora de qualquer Swarm)
#   2. baixa a imagem busybox (pequena, com ping, wget e httpd)
#   3. cria um Swarm temporário na primeira máquina (líder)
#   4. coloca as outras no Swarm
#   5. cria uma rede overlay e um servidor HTTP em cada máquina
#   6. testa ping e HTTP entre containers de máquinas diferentes
# Ao final, tudo o que foi criado é desfeito, inclusive em caso de erro ou Ctrl+C.
#
# Uso:
#   ./teste_swarm.sh                          # larsid01 (líder) + larsid02
#   ./teste_swarm.sh larsid01 larsid02 larsid03
#   LIDER_IP=192.0.2.10 ./teste_swarm.sh    # força o IP da líder
#
# A senha é pedida só uma vez por máquina.
# =====================================================================
set -uo pipefail

LIDER="${1:-larsid01}"
if [ $# -ge 2 ]; then shift; WORKERS=("$@"); else WORKERS=(larsid02); fi
TODAS=("$LIDER" "${WORKERS[@]}")

REDE="swarmteste-net"
SUBREDE="10.20.0.0/16"
PREFIXO_SUBREDE="10.20."
IMG="busybox:1.36"
PORTA=11223          # porta do servidor HTTP de teste

# Reaproveita a conexão SSH (ControlMaster): a senha é pedida só na primeira
# vez por máquina; as conexões seguintes usam o mesmo canal
CM_DIR=$(mktemp -d /tmp/swt.XXXXXX)
SSH_OPTS=(-o StrictHostKeyChecking=accept-new -o ConnectTimeout=10
          -o ControlMaster=auto -o "ControlPath=$CM_DIR/%C" -o ControlPersist=15m)

# Roda um comando numa máquina: rem larsid01 "docker ps"
rem() { local m=$1; shift; ssh "${SSH_OPTS[@]}" "$m" "$*"; }

# ---------------------------------------------------------------------
# Anota o que foi criado, para desfazer só isso (e nada de outras pessoas)
# ---------------------------------------------------------------------
INICIOU=0
REDE_CRIADA=0
ENTROU=()
FALHAS=0
RESULTADOS=()

declare -A IP_LAN

# Extrai o tempo médio de resposta (ms) da saída do ping (busybox ou Linux)
rtt_media() { sed -n 's#.*= [0-9.]*/\([0-9.]*\)/.*#\1#p'; }

ok()    { echo "    OK    $1"; RESULTADOS+=("OK    $1"); }
falha() { echo "    FALHA $1"; RESULTADOS+=("FALHA $1"); FALHAS=$((FALHAS + 1)); }

# Desfaz na ordem inversa: containers, rede, workers saem do Swarm, líder
# desfaz o Swarm. Roda sempre ao sair (trap EXIT).
limpar() {
    trap - EXIT INT TERM
    echo ""
    echo "==> Desfazendo tudo..."
    for m in "${TODAS[@]}"; do
        rem "$m" "docker ps -aq --filter name=swarmteste_ | xargs -r docker rm -f >/dev/null 2>&1" || true
    done
    if [ "$REDE_CRIADA" = 1 ]; then
        rem "$LIDER" "docker network rm $REDE >/dev/null 2>&1" || true
    fi
    for m in "${ENTROU[@]}"; do
        rem "$m" "docker swarm leave >/dev/null 2>&1" || true
        echo "    $m saiu do Swarm"
    done
    if [ "$INICIOU" = 1 ]; then
        rem "$LIDER" "docker swarm leave --force >/dev/null 2>&1" || true
        echo "    $LIDER desfez o Swarm"
    fi
    for m in "${TODAS[@]}"; do
        rem "$m" "docker info -f '    $m: Swarm {{.Swarm.LocalNodeState}}'" 2>/dev/null || true
    done
    for m in "${TODAS[@]}"; do
        ssh "${SSH_OPTS[@]}" -O exit "$m" >/dev/null 2>&1 || true
    done
    rm -rf "$CM_DIR"
}
trap limpar EXIT
trap 'exit 130' INT TERM

# ---------------------------------------------------------------------
echo "==> [1/6] Verificando acesso e estado das máquinas: ${TODAS[*]}"
for m in "${TODAS[@]}"; do
    if ! estado=$(rem "$m" 'docker info -f "{{.Swarm.LocalNodeState}}"' 2>&1); then
        echo "ERRO: sem acesso por SSH ou ao Docker em $m:"
        echo "$estado"
        exit 1
    fi
    estado=$(echo "$estado" | tail -n1)
    if [ "$estado" != "inactive" ]; then
        echo "ERRO: $m já está em um Swarm (estado: $estado)."
        echo "      Alguém pode estar usando. Não vou mexer nela; fale com o administrador."
        exit 1
    fi
    IP_LAN[$m]=$(rem "$m" "hostname -I | awk '{print \$1}'")
    echo "    $m: acesso OK, Swarm inativo (IP ${IP_LAN[$m]})"
done

echo "==> [2/6] Baixando a imagem de teste ($IMG)"
for m in "${TODAS[@]}"; do
    if rem "$m" "docker pull -q $IMG >/dev/null"; then
        echo "    $m: OK"
    else
        echo "ERRO: $m não conseguiu baixar $IMG (sem internet ou sem acesso ao Docker Hub?)"
        exit 1
    fi
done

# ---------------------------------------------------------------------
echo "==> [3/6] Criando o Swarm na líder ($LIDER)"
if [ -z "${LIDER_IP:-}" ]; then
    LIDER_IP=$(rem "$LIDER" "ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p'")
    [ -z "$LIDER_IP" ] && LIDER_IP=$(rem "$LIDER" "hostname -I | awk '{print \$1}'")
fi
echo "    IP da líder: $LIDER_IP  (todos os IPs dela: $(rem "$LIDER" 'hostname -I'))"

INICIOU=1
if ! rem "$LIDER" "docker swarm init --advertise-addr $LIDER_IP >/dev/null"; then
    falha "docker swarm init na $LIDER"
    exit 1
fi
ok "Swarm criado na $LIDER"
TOKEN=$(rem "$LIDER" "docker swarm join-token -q worker")

echo "==> [4/6] Colocando as outras máquinas no Swarm (porta 2377/TCP)"
for w in "${WORKERS[@]}"; do
    ENTROU+=("$w")
    if rem "$w" "timeout 60 docker swarm join --token $TOKEN $LIDER_IP:2377 >/dev/null"; then
        ok "$w entrou no Swarm"
    else
        falha "$w não entrou no Swarm (porta 2377/TCP bloqueada?)"
    fi
done
sleep 3
echo "    Máquinas no Swarm (vistas pela líder):"
rem "$LIDER" "docker node ls --format '      {{.Hostname}}  {{.Status}}  {{.Availability}}  {{.ManagerStatus}}'"

# ---------------------------------------------------------------------
echo "==> [5/6] Criando a rede overlay $REDE ($SUBREDE)"
if rem "$LIDER" "docker network create -d overlay --attachable --subnet $SUBREDE $REDE >/dev/null"; then
    REDE_CRIADA=1
    ok "rede overlay criada"
else
    falha "criar rede overlay"
    exit 1
fi

# Um servidor HTTP em cada máquina, ligado à rede overlay
declare -A IP_OVERLAY
for m in "${TODAS[@]}"; do
    nome="swarmteste_$m"
    if ! rem "$m" "docker run -d --name $nome --hostname $nome --network $REDE $IMG \
        sh -c 'mkdir -p /www && echo ok-$m > /www/index.html && httpd -f -p $PORTA -h /www' >/dev/null"; then
        falha "$m: não conseguiu subir container na rede overlay"
        continue
    fi
    IP_OVERLAY[$m]=$(rem "$m" "docker inspect -f '{{(index .NetworkSettings.Networks \"$REDE\").IPAddress}}' $nome")
    # O IP que o container informa sobre si mesmo precisa ser o da overlay.
    # Se for outro, um programa que anuncia o próprio IP aos outros erraria.
    ip_anunciado=$(rem "$m" "docker exec $nome hostname -i" | awk '{print $1}')
    if [[ "$ip_anunciado" == "$PREFIXO_SUBREDE"* ]]; then
        ok "$m: container anuncia o IP da rede overlay ($ip_anunciado)"
    else
        falha "$m: container anuncia $ip_anunciado, que não é da rede overlay (${IP_OVERLAY[$m]})"
    fi
done

# ---------------------------------------------------------------------
echo "==> [6/6] Testando a comunicação entre máquinas (portas 4789/UDP e 7946)"
for origem in "${TODAS[@]}"; do
    for destino in "${TODAS[@]}"; do
        [ "$origem" = "$destino" ] && continue
        alvo="swarmteste_$destino"
        ip="${IP_OVERLAY[$destino]:-}"

        # Latência: entre containers pela overlay x direto entre as máquinas
        saida=$(rem "$origem" "docker run --rm --network $REDE $IMG ping -c 5 -W 2 $alvo" 2>/dev/null)
        rtt_overlay=$(echo "$saida" | rtt_media)
        rtt_lan=$(rem "$origem" "ping -c 5 -W 2 ${IP_LAN[$destino]}" 2>/dev/null | rtt_media)
        if [ -n "$rtt_overlay" ]; then
            ok "$origem -> $destino: ping pelo nome (overlay ${rtt_overlay} ms | direto ${rtt_lan:-?} ms)"
        else
            falha "$origem -> $destino: ping pelo nome"
        fi

        if [ -n "$ip" ]; then
            resp=$(rem "$origem" "docker run --rm --network $REDE $IMG wget -qO- -T 5 http://$ip:$PORTA/" 2>/dev/null)
            if [ "$resp" = "ok-$destino" ]; then
                ok "$origem -> $destino: HTTP pelo IP $ip:$PORTA"
            else
                falha "$origem -> $destino: HTTP pelo IP $ip:$PORTA"
            fi
        fi
    done
done

# ---------------------------------------------------------------------
echo ""
echo "==========================================================="
echo "RESULTADO"
for r in "${RESULTADOS[@]}"; do echo "  $r"; done
echo ""
if [ "$FALHAS" = 0 ]; then
    echo "  TUDO OK: dá para usar Swarm + rede overlay. Containers"
    echo "  nessas máquinas conseguem se comunicar pela overlay."
else
    echo "  $FALHAS teste(s) falharam. Pistas:"
    echo "   - 'não entrou no Swarm'  -> porta 2377/TCP bloqueada entre as máquinas"
    echo "   - entrou, mas ping falha -> portas 4789/UDP ou 7946/TCP+UDP bloqueadas"
    echo "   - IP anunciado errado    -> me mostre a saída; o código pegaria o IP errado"
    echo "  Liberar portas exige o administrador da rede."
fi
echo "==========================================================="
