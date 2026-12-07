"""
T1 - Escalonamento de nós numa máquina. Executado na máquina local.

Envia o t1_escalonamento/remoto_t1.py para a máquina do laboratório e o inicia
em segundo plano (via controle_remoto.py). O teste continua na máquina mesmo
depois que o terminal local é fechado.

Comandos:
  python3 teste_escalonamento.py iniciar --senha                 # larsid01, N = 1 2 4 6 8 12 16 20 24 32 40 48
  python3 teste_escalonamento.py iniciar --senha --nos 1 2 4     # teste rápido
  python3 teste_escalonamento.py status  --senha                 # andamento + tabela de patamares
  python3 teste_escalonamento.py baixar  --senha                 # copia os resultados para resultados/t1/
  python3 teste_escalonamento.py parar   --senha                 # interrompe e derruba a Tangle

Opções do 'iniciar' (repassadas ao remoto_t1.py):
  --nos 1 2 4 ...       quantidades de nós (um patamar por valor)
  --duracao-min 10      monitoramento de cada patamar
  --aquecimento-min 2   início do patamar que não entra no veredito
  --amostra-s 15        intervalo entre amostras
  --coo-intervalo 10s   intervalo entre milestones do coordenador
  --parar-apos 1        para depois de N patamares saturados seguidos
  --nome NOME           nome da execução (padrão: data e hora)

Arquivos na máquina: ~/estagio_larsid/t1/ (log em t1.log, resultados em resultados/).
"""

import os

import controle_remoto as cr


def adicionar_opcoes(p):
    """Opções do comando 'iniciar'."""
    p.add_argument("--nos", type=int, nargs="+")
    p.add_argument("--duracao-min", type=float, default=10)
    p.add_argument("--aquecimento-min", type=float, default=2)
    p.add_argument("--amostra-s", type=float, default=15)
    p.add_argument("--coo-intervalo", default="10s")
    p.add_argument("--parar-apos", type=int, default=1)


def montar_opcoes(args):
    """Transforma as opções em argumentos para o remoto_t1.py."""
    o = ["--duracao-min", args.duracao_min, "--aquecimento-min", args.aquecimento_min,
         "--amostra-s", args.amostra_s, "--coo-intervalo", args.coo_intervalo,
         "--parar-apos", args.parar_apos]
    if args.nos:
        o += ["--nos", *args.nos]
    return o


# Descrição do teste para o controle_remoto.py
T1 = cr.Teste(
    sigla="t1",
    titulo="T1: escalonamento de nós",
    arquivos={os.path.join(cr.DIR_AQUI, "t1_escalonamento", "remoto_t1.py"): "remoto_t1.py"},
    adicionar_opcoes=adicionar_opcoes,
    montar_opcoes=montar_opcoes,
)

if __name__ == "__main__":
    cr.main(T1)
