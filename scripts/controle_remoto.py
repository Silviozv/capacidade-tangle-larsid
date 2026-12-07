"""
Controle remoto, por SSH, dos testes que rodam nas máquinas do laboratório.

Não é executado diretamente: teste_escalonamento.py (T1) e teste_carga.py (T2/T3)
importam este módulo e chamam main(). Comandos:

  iniciar   confere a máquina, envia os arquivos e inicia o teste em segundo plano
  status    mostra o fim do log e a tabela de patamares já concluídos
  baixar    copia os resultados da máquina para resultados/<sigla>/
  parar     interrompe o teste e remove a Tangle

O teste roda desacoplado do SSH (nohup + setsid) e continua na máquina
depois que a conexão é encerrada.

Cada teste tem uma sigla (t1, t2). Na máquina, tudo fica em ~/estagio_larsid/<sigla>/:
  remoto_<sigla>.py, subir_tangle.sh, hornet_config/   arquivos enviados
  <sigla>.pid                                         PID do teste em execução
  <sigla>.log                                         saída do teste
  resultados/<sigla>_<nome>/                          CSVs e meta.json
"""

import argparse
import base64
import getpass
import io
import os
import shlex
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime

import verificar_maquinas as vm

DIR_AQUI = os.path.dirname(os.path.abspath(__file__))


class Teste:
    """Descreve um teste: sigla, arquivos a enviar e opções do 'iniciar'."""

    def __init__(self, sigla, titulo, arquivos, adicionar_opcoes, montar_opcoes):
        """
        arquivos:          {caminho local: caminho na pasta remota}, além dos arquivos da Tangle
        adicionar_opcoes:  função(parser) que acrescenta as opções do 'iniciar'
        montar_opcoes:     função(args) -> lista de argumentos para o remoto_<sigla>.py
        """
        self.sigla = sigla
        self.titulo = titulo
        self.dir_remoto = f"estagio_larsid/{sigla}"          # relativo à pasta home na máquina
        self.pasta_local = os.path.join(DIR_AQUI, "..", "resultados", sigla)
        self.arquivos = {
            os.path.join(DIR_AQUI, "subir_tangle.sh"): "subir_tangle.sh",
            os.path.join(DIR_AQUI, "hornet_config", "config-node.json"): "hornet_config/config-node.json",
            os.path.join(DIR_AQUI, "hornet_config", "config-coo.json"): "hornet_config/config-coo.json",
            **arquivos,
        }
        self.adicionar_opcoes = adicionar_opcoes
        self.montar_opcoes = montar_opcoes


# =====================================================================
# SSH
# =====================================================================

def remoto(maquina, script, entrada=None, timeout=120):
    """Roda um script bash na máquina (enviado pela entrada padrão)."""
    texto = script if entrada is None else script + "\n" + entrada
    try:
        proc = vm.executar_remoto(maquina, "bash -s", texto, timeout)
    except subprocess.TimeoutExpired:
        sys.exit(f"ERRO: {maquina} não respondeu em {timeout} s")
    if proc.returncode == 255:
        sys.exit(f"ERRO de SSH em {maquina}: {vm.explicar_erro_ssh(proc.stderr)}")
    return proc


def rodando(t, maquina):
    """PID do teste em execução na máquina, ou None.
    Lê o arquivo .pid e confere se o processo ainda existe (kill -0)."""
    proc = remoto(maquina, f"""
cd {t.dir_remoto} 2>/dev/null || exit 0
[ -f {t.sigla}.pid ] && kill -0 "$(cat {t.sigla}.pid)" 2>/dev/null && cat {t.sigla}.pid
""")
    return proc.stdout.strip() or None


# =====================================================================
# Comandos
# =====================================================================

def cmd_iniciar(t, args):
    """Confere a máquina, envia os arquivos e inicia o teste em segundo plano."""
    m = args.maquina
    S = t.sigla.upper()
    pid = rodando(t, m)
    if pid:
        sys.exit(f"Já existe um {S} rodando em {m} (PID {pid}). Use 'status' ou 'parar'.")

    # 1. Confere se a máquina está livre (SSH, Docker, outras Tangles, outras pessoas)
    print(f"==> Verificando {m}...")
    r = vm.verificar_maquina(m)
    if r["ssh"] != "ok":
        sys.exit(f"ERRO: {r.get('erro')}")
    if r.get("docker") != "sim":
        sys.exit("ERRO: sem acesso ao Docker nessa máquina")
    # Já existe Tangle de outro teste na máquina: os dois se atrapalhariam
    outra = remoto(m, "docker ps -q --filter label=tcc.tangle | wc -l").stdout.strip()
    if outra not in ("", "0"):
        sys.exit(f"ERRO: já há {outra} container(s) de Tangle de teste em {m} (outro teste rodando?). "
                 f"Pare o outro teste antes.")
    outros = [c for c in r["containers"] if not c["projeto"]]
    avisos = []
    if outros:
        avisos.append(f"{len(outros)} container(s) de outra pessoa rodando: "
                      + ", ".join(c["nome"] for c in outros[:5]))
    if r.get("usuarios", "0") != "0":
        avisos.append(f"{r['usuarios']} usuário(s) logado(s)")
    try:
        if float(r.get("load", "0").split()[0]) > 1:
            avisos.append(f"carga alta ({r['load'].split()[0]})")
    except ValueError:
        pass
    if avisos:
        print("ATENÇÃO, a máquina não parece livre:")
        for a in avisos:
            print(f"  - {a}")
        print("Isso distorce as medições.")
        if not args.sim and input("Continuar mesmo assim? [s/N] ").strip().lower() != "s":
            sys.exit("Cancelado.")

    # 2. Envia os arquivos: empacota num .tar.gz, converte para texto (base64)
    #    e manda pela entrada padrão do ssh; lá, base64 -d | tar -x desempacota
    print(f"==> Enviando arquivos para ~/{t.dir_remoto}/ ...")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for local, destino in t.arquivos.items():
            tar.add(local, arcname=destino)
    dados = base64.b64encode(buf.getvalue()).decode()
    try:
        proc = vm.executar_remoto(m, f"mkdir -p {t.dir_remoto} && base64 -d | tar -xzf - -C {t.dir_remoto} "
                                     f"&& chmod +x {t.dir_remoto}/subir_tangle.sh && echo ENVIADO",
                                  dados + "\n", 120)
    except subprocess.TimeoutExpired:
        sys.exit("ERRO: envio dos arquivos passou de 120 s")
    if "ENVIADO" not in proc.stdout:
        sys.exit(f"ERRO ao enviar: {proc.stderr.strip()}")

    nome = args.nome or datetime.now().strftime("%Y%m%d_%H%M%S")
    opcoes = ["--nome", nome, *t.montar_opcoes(args)]
    cmd = f"python3 -u remoto_{t.sigla}.py " + " ".join(shlex.quote(str(o)) for o in opcoes)

    # 3. Inicia em segundo plano. nohup + setsid desligam o processo do SSH:
    #    ele continua rodando quando a conexão fecha. Depois espera o .pid
    #    aparecer para confirmar que o teste começou.
    print("==> Iniciando o teste em segundo plano...")
    proc = remoto(m, f"""
cd {t.dir_remoto}
rm -f {t.sigla}.pid
nohup setsid {cmd} > {t.sigla}.log 2>&1 < /dev/null &
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -f {t.sigla}.pid ] && break; sleep 1; done
sleep 3
if [ -f {t.sigla}.pid ] && kill -0 "$(cat {t.sigla}.pid)" 2>/dev/null; then echo "PID=$(cat {t.sigla}.pid)"; fi
tail -n 5 {t.sigla}.log
""", timeout=60)
    print(proc.stdout.rstrip())
    if "PID=" not in proc.stdout:
        sys.exit("ERRO: o teste não ficou rodando (veja a saída acima).")

    prog = os.path.basename(sys.argv[0])
    print(f"""
{S} rodando em {m} (execução '{nome}').
Pode fechar este terminal: o teste continua na máquina.
  Andamento:  python3 {prog} status --senha --maquina {m}
  Resultados: python3 {prog} baixar --senha --maquina {m}
  Parar:      python3 {prog} parar  --senha --maquina {m}""")


def cmd_status(t, args):
    """Mostra se o teste está rodando, o fim do log e a tabela de patamares."""
    m = args.maquina
    pid = rodando(t, m)
    print(f"{t.sigla.upper()} em {m}: " + (f"RODANDO (PID {pid})" if pid else "parado"))
    proc = remoto(m, f"""
cd {t.dir_remoto} 2>/dev/null || {{ echo "(nenhum {t.sigla.upper()} enviado para esta máquina)"; exit 0; }}
echo "--- últimas linhas do log ---"
tail -n {args.linhas} {t.sigla}.log 2>/dev/null
ULT=$(ls -td resultados/{t.sigla}_* 2>/dev/null | head -1)
if [ -n "$ULT" ] && [ -f "$ULT/patamares.csv" ]; then
    echo ""
    echo "--- patamares concluídos ($ULT) ---"
    python3 -c 'import csv,sys
l=[r[:6] for r in csv.reader(open(sys.argv[1]))]
w=[max(len(r[i]) for r in l) for i in range(6)]
[print("  ".join(c.ljust(w[i]) for i,c in enumerate(r))) for r in l]' "$ULT/patamares.csv"
fi
echo ""
echo "--- containers da Tangle: $(docker ps -q --filter label=tcc.tangle={t.sigla} | wc -l) ---"
""")
    print(proc.stdout.rstrip())


def cmd_baixar(t, args):
    """Copia resultados e log da máquina para resultados/<sigla>/ (mesmo método
    do envio: tar.gz em base64 pela saída do ssh)."""
    m = args.maquina
    proc = remoto(m, f"""
cd {t.dir_remoto}/resultados 2>/dev/null || exit 3
cp ../{t.sigla}.log . 2>/dev/null
tar -czf - {t.sigla}_* {t.sigla}.log | base64 -w0
""", timeout=600)
    if proc.returncode == 3 or not proc.stdout.strip():
        sys.exit(f"Nenhum resultado em {m}.")
    os.makedirs(t.pasta_local, exist_ok=True)
    dados = base64.b64decode(proc.stdout.strip())
    with tarfile.open(fileobj=io.BytesIO(dados), mode="r:gz") as tar:
        nomes = tar.getnames()
        tar.extractall(t.pasta_local, filter="data")
    nome_log = f"{t.sigla}_{m}_{datetime.now():%Y%m%d_%H%M%S}.log"   # um por download: não sobrescreve
    os.replace(os.path.join(t.pasta_local, f"{t.sigla}.log"), os.path.join(t.pasta_local, nome_log))
    execucoes = sorted({n.split("/")[0] for n in nomes if n.startswith(f"{t.sigla}_")})
    print(f"Baixado de {m} para {t.pasta_local}/:")
    for e in execucoes:
        print(f"  {e}/")
    print(f"  {nome_log}  (log da última execução)")


def cmd_parar(t, args):
    """Pede para o teste parar (SIGTERM) e garante que a Tangle foi removida.
    O teste trata o SIGTERM: derruba a Tangle e salva o que já mediu."""
    m = args.maquina
    S = t.sigla.upper()
    pid = rodando(t, m)
    if pid:
        print(f"==> Pedindo para o {S} (PID {pid}) parar; ele derruba a Tangle e salva o que já mediu...")
        proc = remoto(m, f"""
kill -TERM {pid}
for _ in $(seq 1 120); do kill -0 {pid} 2>/dev/null || {{ echo PAROU; break; }}; sleep 2; done
""", timeout=300)
        if "PAROU" not in proc.stdout:
            print("    Não parou em 4 min; forçando.")
            remoto(m, f"kill -KILL {pid} 2>/dev/null; rm -f {t.dir_remoto}/{t.sigla}.pid")
    else:
        print(f"Nenhum {S} rodando.")
    print("==> Garantindo que a Tangle do teste foi removida...")
    proc = remoto(m, f"""
cd {t.dir_remoto} 2>/dev/null && REDE={t.sigla}-net PREFIXO={t.sigla} bash subir_tangle.sh parar
echo "containers da Tangle restantes: $(docker ps -aq --filter label=tcc.tangle={t.sigla} | wc -l)"
""", timeout=300)
    print(proc.stdout.rstrip())


# =====================================================================
# Principal
# =====================================================================

def main(t):
    """Lê a linha de comando e executa o comando pedido para o teste t."""
    ap = argparse.ArgumentParser(description=f"{t.titulo} (controle por SSH).")
    sub = ap.add_subparsers(dest="comando", required=True)
    comum = argparse.ArgumentParser(add_help=False)
    comum.add_argument("--maquina", default="larsid01")
    comum.add_argument("--senha", action="store_true", help="pede a senha do SSH uma vez")

    p = sub.add_parser("iniciar", parents=[comum])
    t.adicionar_opcoes(p)
    p.add_argument("--nome", help="nome da execução (padrão: data e hora)")
    p.add_argument("--sim", action="store_true", help="não pede confirmação se a máquina não estiver livre")
    p.set_defaults(funcao=cmd_iniciar)

    p = sub.add_parser("status", parents=[comum])
    p.add_argument("--linhas", type=int, default=15)
    p.set_defaults(funcao=cmd_status)

    sub.add_parser("baixar", parents=[comum]).set_defaults(funcao=cmd_baixar)
    sub.add_parser("parar", parents=[comum]).set_defaults(funcao=cmd_parar)
    args = ap.parse_args()

    if args.senha and not vm.USAR_SENHA:
        os.environ["SSHPASS"] = getpass.getpass("Senha do SSH: ")
        vm.USAR_SENHA = True
    if vm.USAR_SENHA:
        vm.preparar_askpass()

    # Reaproveita a mesma conexão SSH em todos os comandos (ControlMaster):
    # o login leva ~10 s e só acontece uma vez
    pasta_cm = tempfile.mkdtemp(prefix="sshcm_")
    vm.OPCOES_SSH += ["-o", "ControlMaster=auto", "-o", f"ControlPath={pasta_cm}/%C",
                      "-o", "ControlPersist=60"]
    try:
        args.funcao(t, args)
    finally:
        subprocess.run(["ssh", "-o", f"ControlPath={pasta_cm}/%C", "-O", "exit", args.maquina],
                       capture_output=True)
        try:
            os.rmdir(pasta_cm)
        except OSError:
            pass
