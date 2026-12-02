#!/usr/bin/env python3
"""Junta os vídeos dos lotes em vídeos grandes, em boa resolução (1080p).

Pedido pelo botão "Juntar vídeos" do Lotes ADM (grava pedido-videos.json; a rotina do GitHub roda).
O pedido pode trazer "conjuntos" (lista com "machos", "femeas" e/ou "todos"); sem a lista, faz os três.
Cada botão do Lotes ADM pede só o que precisa, e o que não foi pedido continua como estava.
Gera até três jogos de vídeo:
  - machos : só os machos
  - femeas : só as fêmeas
  - todos  : todos os lotes, primeiro os MACHOS e depois as FÊMEAS
Dentro de cada sexo a ordem é do lote MAIS LEVE para o MAIS PESADO (peso médio do lotes.csv).
Cada trecho ganha uma faixa em cima com o lote, a quantidade, a raça e o peso.
Vídeos marcados como ocultos no Lotes ADM ficam de fora.

Qualidade: cada trecho é recodificado uma vez só, em 1080p, com x264 "slow" e CRF 22 (limite de 3,5 Mbps, para o site não passar de 1 GB).
Isso demora mais, mas não perde nitidez. O GitHub não aceita arquivo de mais de 100 MB, então um vídeo
muito comprido é dividido em partes (machos-1.mp4, machos-2.mp4...), cada uma com no máximo ~85 MB.

Saída: juntos/*.mp4 e juntos/status.json.
Uso: python3 .github/ferramentas/juntar_videos.py   (na raiz do repositório, com ffmpeg instalado)
"""
import json, os, re, subprocess, sys, tempfile, datetime, shutil, time

RAIZ = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SAIDA = os.path.join(RAIZ, "juntos")
FONTE = next((f for f in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"] if os.path.exists(f)), None)
LIMITE_PARTE = 85 * 1000 * 1000   # bytes: o GitHub recusa arquivos acima de 100 MB
CRF, TETO, BUF, PRESET = "22", "3500k", "7M", "slow"
ANTIGOS = re.compile(r"^(machos|femeas|todos)(-\d+)?\.mp4$")   # não mexe em machos-e-femeas.mp4


def ler_lotes():
    dados = {}
    try:
        linhas = open(os.path.join(RAIZ, "lotes.csv"), encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return dados
    for ln in linhas[1:]:
        c = [x.strip() for x in ln.split(";")]
        if not c or not c[0].isdigit():
            continue
        try:
            peso = float((c[5] if len(c) > 5 else "").replace(",", "."))
        except ValueError:
            peso = 0.0
        dados[int(c[0])] = {"raca": c[1] if len(c) > 1 else "", "sexo": (c[3] if len(c) > 3 else "")[:1].upper(),
                            "qtde": c[4] if len(c) > 4 else "", "peso": c[5] if len(c) > 5 else "", "pesoN": peso}
    return dados


def sonda(arq):
    """Largura e altura já com a rotação do celular aplicada, e se tem áudio."""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", arq], capture_output=True, text=True)
    w = h = 0
    audio = False
    try:
        for s in json.loads(r.stdout).get("streams", []):
            if s.get("codec_type") == "audio":
                audio = True
            elif s.get("codec_type") == "video" and not w:
                w, h = int(s.get("width", 0)), int(s.get("height", 0))
                rot = 0
                for sd in s.get("side_data_list", []) or []:
                    if "rotation" in sd:
                        rot = abs(int(float(sd["rotation"])))
                try:
                    rot = rot or abs(int(s.get("tags", {}).get("rotate", 0)))
                except ValueError:
                    pass
                if rot in (90, 270):
                    w, h = h, w
    except Exception:
        pass
    return w, h, audio


def txt(s):
    return s.replace("\\", "\\\\").replace(":", "\\:").replace("'", "’").replace("%", "\\%")


def trecho(src, rotulo, destino, W, H, tem_audio):
    u = min(W, H) / 720.0            # tudo da faixa escala com a resolução
    faixa, linha = round(150 * u), max(2, round(4 * u))
    l1, _, l2 = rotulo.partition(" · ")
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=30,"
          f"drawbox=x=0:y=0:w=iw:h={faixa}:color=0x0E1410@0.85:t=fill,drawbox=x=0:y={faixa - linha}:w=iw:h={linha}:color=0x24B53B:t=fill")
    if FONTE:
        vf += f",drawtext=fontfile={FONTE}:text='{txt(l1)}':fontcolor=white:fontsize={round(56 * u)}:x=(w-tw)/2:y={round(22 * u)}"
        if l2:
            vf += f",drawtext=fontfile={FONTE}:text='{txt(l2)}':fontcolor=0xD6F1DD:fontsize={round(30 * u)}:x=(w-tw)/2:y={round(96 * u)}"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src]
    if not tem_audio:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100", "-shortest"]
    cmd += ["-vf", vf, "-map", "0:v:0", "-map", "0:a:0" if tem_audio else "1:a:0",
            "-c:v", "libx264", "-preset", PRESET, "-crf", CRF, "-maxrate", TETO, "-bufsize", BUF,
            "-profile:v", "high", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", destino]
    subprocess.run(cmd, check=True)


def em_partes(trechos):
    """Divide a lista de trechos em partes de no máximo LIMITE_PARTE bytes."""
    partes, atual, tam = [], [], 0
    for t in trechos:
        if atual and tam + t["bytes"] > LIMITE_PARTE:
            partes.append(atual)
            atual, tam = [], 0
        atual.append(t)
        tam += t["bytes"]
    if atual:
        partes.append(atual)
    return partes


def git(*args, check=True):
    return subprocess.run(["git", *args], cwd=RAIZ, check=check)


def so_conjuntos(conj):
    return re.compile(r"^(" + "|".join(conj) + r")(-\d+)?\.mp4$")


def salvar_em_etapas(conj):
    """No GitHub: manda um vídeo por vez (um envio único de mais de 500 MB costuma falhar).
    O que sobrar (status.json e vídeos apagados) o passo "Salvar" da rotina manda depois."""
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898333+github-actions[bot]@users.noreply.github.com")
    pedidos = so_conjuntos(conj)
    for f in sorted(os.listdir(SAIDA)):
        if not pedidos.match(f):
            continue
        git("add", f"juntos/{f}")
        if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=RAIZ).returncode == 0:
            continue
        git("commit", "-q", "-m", f"Vídeos juntos: {f}")
        for _ in range(4):
            if git("pull", "--rebase", "--autostash", "-q", "origin", "main", check=False).returncode == 0 and \
               git("push", "-q", "origin", "HEAD:main", check=False).returncode == 0:
                break
            time.sleep(8)
        else:
            sys.exit(f"não consegui enviar {f}")


def main():
    midia = json.load(open(os.path.join(RAIZ, "midia.json"), encoding="utf-8")) if os.path.exists(os.path.join(RAIZ, "midia.json")) else {}
    lotes, leilao = ler_lotes(), {}
    try:
        leilao = json.load(open(os.path.join(RAIZ, "leilao.json"), encoding="utf-8"))
    except Exception:
        pass
    os.makedirs(SAIDA, exist_ok=True)
    agora = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
    pedido = {}
    try:
        pedido = json.load(open(os.path.join(RAIZ, "pedido-videos.json"), encoding="utf-8"))
    except Exception:
        pass
    conj = [c for c in ("machos", "femeas", "todos") if c in (pedido.get("conjuntos") or ["machos", "femeas", "todos"])] or ["machos", "femeas", "todos"]
    # o que não foi pedido continua como estava, mas só se for do mesmo leilão
    status = {}
    try:
        ant = json.load(open(os.path.join(SAIDA, "status.json"), encoding="utf-8"))
        if ant.get("leilao") == leilao:
            status = {k: v for k, v in ant.items() if k in ("machos", "femeas", "todos", "tela")}
    except Exception:
        pass
    status.update({"leilao": leilao, "pronto_em": agora, "pedido_em": pedido.get("em"), "feitos": conj})
    print("Pedido:", ", ".join(conj))

    # 1) lista dos vídeos de cada sexo, do lote mais leve ao mais pesado
    por_sexo = {"M": [], "F": []}
    for n in sorted(int(k) for k in midia if str(k).isdigit()):
        d = lotes.get(n, {})
        if d.get("sexo") not in por_sexo:
            continue
        for v in (midia[str(n)] or {}).get("videos", []):
            src = os.path.join(RAIZ, v.get("src", ""))
            if v.get("oculta") or not os.path.exists(src):
                continue
            partes = [f"LOTE {n:02d}"]
            if d.get("qtde"): partes.append(f"{d['qtde']} cab.")
            if d.get("raca"): partes.append(d["raca"].title())
            if d.get("peso"): partes.append(f"{d['peso']} kg")
            por_sexo[d["sexo"]].append({"n": n, "src": src, "rot": " · ".join(partes), "peso": d.get("pesoN") or 0})
    for sx in por_sexo:   # sem peso vai para o fim; empate desempata pelo número do lote
        por_sexo[sx].sort(key=lambda t: (t["peso"] <= 0, t["peso"], t["n"]))
    todos = por_sexo["M"] + por_sexo["F"]
    # só os vídeos que os conjuntos pedidos usam
    if "todos" in conj:
        precisa = todos
    else:
        precisa = (por_sexo["M"] if "machos" in conj else []) + (por_sexo["F"] if "femeas" in conj else [])

    # 2) tamanho da tela: a maioria dos vídeos decide (celular em pé = 1080x1920; deitado = 1920x1080)
    info = {}
    em_pe = deitado = 0
    for t in precisa:
        w, h, aud = sonda(t["src"])
        info[t["src"]] = (w, h, aud)
        if w and h:
            if h >= w: em_pe += 1
            else: deitado += 1
    W, H = (1080, 1920) if em_pe >= deitado else (1920, 1080)
    status["tela"] = f"{W}x{H}"
    print(f"{len(precisa)} vídeos; tela {W}x{H}")

    # 3) cada trecho é recodificado UMA vez e reaproveitado nos três jogos
    tmp = tempfile.mkdtemp()
    for i, t in enumerate(precisa):
        t["arq"] = os.path.join(tmp, f"t{i:03d}.mp4")
        trecho(t["src"], t["rot"], t["arq"], W, H, info[t["src"]][2])
        t["bytes"] = os.path.getsize(t["arq"])
        print(f"  {i + 1}/{len(precisa)} lote {t['n']:02d}: {t['bytes'] / 1e6:.1f} MB")

    # 4) apaga os vídeos juntos antigos e grava os novos
    pedidos = so_conjuntos(conj)
    for f in os.listdir(SAIDA):
        if pedidos.match(f):
            os.remove(os.path.join(SAIDA, f))
    for nome, itens in (("machos", por_sexo["M"]), ("femeas", por_sexo["F"]), ("todos", todos)):
        if nome not in conj:
            continue
        if not itens:
            status[nome] = {"arquivo": None, "partes": [], "lotes": []}
            print(nome, ": nenhum vídeo")
            continue
        partes = em_partes(itens)
        saida = []
        for k, grupo in enumerate(partes, 1):
            arq = f"{nome}.mp4" if len(partes) == 1 else f"{nome}-{k}.mp4"
            destino = os.path.join(SAIDA, arq)
            lista = os.path.join(tmp, f"lista-{nome}-{k}.txt")
            with open(lista, "w") as f:
                for t in grupo:
                    f.write(f"file '{t['arq']}'\n")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lista, "-c", "copy",
                            "-movflags", "+faststart", destino], check=True)
            saida.append({"arquivo": f"juntos/{arq}", "mb": round(os.path.getsize(destino) / 1e6, 1),
                          "trechos": len(grupo), "lotes": sorted({t["n"] for t in grupo})})
        status[nome] = {"arquivo": saida[0]["arquivo"], "partes": saida, "lotes": sorted({t["n"] for t in itens}),
                        "trechos": len(itens), "mb": round(sum(p["mb"] for p in saida), 1), "pronto_em": agora}
        print(nome, ":", len(itens), "trechos em", len(saida), "parte(s)")
    shutil.rmtree(tmp, ignore_errors=True)
    with open(os.path.join(SAIDA, "status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=1)
        f.write("\n")
    if os.environ.get("GITHUB_ACTIONS"):
        salvar_em_etapas(conj)


if __name__ == "__main__":
    main()
