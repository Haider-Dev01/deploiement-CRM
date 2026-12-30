"""Génère la vidéo de démonstration du projet CRM cloud-native (diapos + voix off + montage)."""
import os, subprocess, wave, sys
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import imageio_ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS, OUT = os.path.join(HERE, "shots"), os.path.join(HERE, "out")
BUILD = os.path.join(HERE, "build")
os.makedirs(BUILD, exist_ok=True)
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
W, H = 1920, 1080

# ---------- thème ----------
BG, PANEL, PANEL2 = "#0f172a", "#1e293b", "#273449"
INK, INK2, MUTED = "#f1f5f9", "#cbd5e1", "#94a3b8"
BLUE, GREEN, AMBER, RED, VIOLET = "#3b82f6", "#22c55e", "#f59e0b", "#ef4444", "#a78bfa"
C_DEG, C_OPT = "#d0702a", "#2f9be0"   # palette validée (dataviz)

FD = "C:/Windows/Fonts/"
def F(size, w="r"):
    name = {"r": "segoeui.ttf", "b": "segoeuib.ttf", "sb": "seguisb.ttf", "l": "segoeuil.ttf",
            "m": "consola.ttf", "mb": "consolab.ttf"}[w]
    return ImageFont.truetype(FD + name, size)

TOTAL = 13

def base(idx, tag, title, subtitle=None):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    # bandeau supérieur
    d.rectangle([0, 0, W, 6], fill=BLUE)
    d.text((90, 60), tag.upper(), font=F(26, "sb"), fill=BLUE)
    d.text((90, 98), title, font=F(60, "b"), fill=INK)
    if subtitle:
        d.text((92, 178), subtitle, font=F(30), fill=MUTED)
    # pied de page + progression
    d.text((90, H - 52), "Mini-CRM cloud-native · Kubernetes + Dapr", font=F(22), fill=MUTED)
    d.text((W - 90, H - 52), f"{idx}/{TOTAL}", font=F(22, "sb"), fill=MUTED, anchor="ra")
    d.rectangle([0, H - 8, W, H], fill=PANEL)
    d.rectangle([0, H - 8, int(W * idx / TOTAL), H], fill=BLUE)
    return im, d

def wrap(d, text, font, width):
    lines, cur = [], ""
    for word in text.split():
        t = (cur + " " + word).strip()
        if d.textlength(t, font=font) <= width: cur = t
        else: lines.append(cur); cur = word
    if cur: lines.append(cur)
    return lines

def para(d, xy, text, font, fill, width, gap=10):
    x, y = xy
    for ln in wrap(d, text, font, width):
        d.text((x, y), ln, font=font, fill=fill); y += font.size + gap
    return y

def card(d, box, accent=None, fill=PANEL):
    d.rounded_rectangle(box, 18, fill=fill)
    if accent:
        x0, y0, x1, y1 = box
        d.rounded_rectangle([x0, y0, x0 + 8, y1], 4, fill=accent)

def bullets(d, xy, items, width, font=None, color=INK2, dot=BLUE, gap=22):
    font = font or F(32)
    x, y = xy
    for it in items:
        d.ellipse([x, y + font.size // 2 - 6, x + 12, y + font.size // 2 + 6], fill=dot)
        y = para(d, (x + 32, y), it, font, color, width - 32, gap=8) + gap
    return y

def paste_shot(im, path, box, crop=None):
    s = Image.open(path).convert("RGB")
    if crop: s = s.crop(crop)
    x0, y0, x1, y1 = box
    k = min((x1 - x0) / s.width, (y1 - y0) / s.height)
    s = s.resize((int(s.width * k), int(s.height * k)), Image.LANCZOS)
    x = x0 + ((x1 - x0) - s.width) // 2; y = y0
    sh = Image.new("RGBA", (s.width + 60, s.height + 60), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([30, 36, s.width + 30, s.height + 36], 16, fill=(0, 0, 0, 160))
    sh = sh.filter(ImageFilter.GaussianBlur(14))
    im.paste(sh, (x - 30, y - 30), sh)
    mask = Image.new("L", s.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s.width, s.height], 14, fill=255)
    im.paste(s, (x, y), mask)
    return (x, y, x + s.width, y + s.height)

def terminal(im, d, box, lines, title="PowerShell", size=24):
    x0, y0, x1, y1 = box
    d.rounded_rectangle(box, 16, fill="#0b1220", outline="#334155", width=2)
    d.rounded_rectangle([x0, y0, x1, y0 + 46], 16, fill="#1f2937")
    d.rectangle([x0, y0 + 30, x1, y0 + 46], fill="#1f2937")
    for i, c in enumerate(["#ef4444", "#f59e0b", "#22c55e"]):
        d.ellipse([x0 + 20 + i * 28, y0 + 15, x0 + 36 + i * 28, y0 + 31], fill=c)
    d.text(((x0 + x1) // 2, y0 + 23), title, font=F(20), fill=MUTED, anchor="mm")
    y = y0 + 66
    for ln in lines:
        segs = ln if isinstance(ln, list) else [(ln, INK2)]
        x = x0 + 26
        for txt, col in segs:
            fnt = F(size, "mb" if col in (GREEN, AMBER, RED, "#7dd3fc") else "m")
            d.text((x, y), txt, font=fnt, fill=col); x += d.textlength(txt, font=fnt)
        y += int(size * 1.45)

def pill(d, xy, text, color, font=None):
    font = font or F(24, "sb")
    x, y = xy
    w = d.textlength(text, font=font) + 36
    d.rounded_rectangle([x, y, x + w, y + font.size + 20], (font.size + 20) // 2, outline=color, width=2)
    d.text((x + 18, y + 8), text, font=font, fill=color)
    return x + w

def arrow(d, a, b, color=MUTED, width=4, dashed=False, head=16):
    import math
    (x0, y0), (x1, y1) = a, b
    ang = math.atan2(y1 - y0, x1 - x0)
    ex, ey = x1 - head * math.cos(ang), y1 - head * math.sin(ang)
    if dashed:
        L = math.hypot(ex - x0, ey - y0); n = int(L // 18)
        for i in range(0, n, 2):
            t0, t1 = i / n, min((i + 1) / n, 1)
            d.line([(x0 + (ex - x0) * t0, y0 + (ey - y0) * t0), (x0 + (ex - x0) * t1, y0 + (ey - y0) * t1)], fill=color, width=width)
    else:
        d.line([a, (ex, ey)], fill=color, width=width)
    p1 = (x1 - head * math.cos(ang - 0.45), y1 - head * math.sin(ang - 0.45))
    p2 = (x1 - head * math.cos(ang + 0.45), y1 - head * math.sin(ang + 0.45))
    d.polygon([b, p1, p2], fill=color)

def svc(d, box, name, lang, color):
    x0, y0, x1, y1 = box
    d.rounded_rectangle(box, 16, fill=PANEL, outline=color, width=3)
    d.text((x0 + 22, y0 + 16), name, font=F(28, "b"), fill=INK)
    d.text((x0 + 22, y0 + 56), lang, font=F(22), fill=MUTED)
    # sidecar dapr
    d.rounded_rectangle([x1 - 112, y1 - 46, x1 - 14, y1 - 12], 10, fill="#312e81")
    d.text((x1 - 63, y1 - 29), "daprd", font=F(20, "sb"), fill="#c7d2fe", anchor="mm")

# =====================================================================
# SCÈNES : (fonction de dessin, narration)
# =====================================================================
scenes = []
def scene(narr):
    def deco(fn): scenes.append((fn, narr)); return fn
    return deco

@scene("Bonjour. Ce projet porte sur le déploiement et l'administration d'un C.R.M. cloud-native, "
       "en architecture microservices, sur Kubernetes, avec Dapper. "
       "En quelques minutes, je vais vous montrer ce que fait l'application, comment elle est déployée, "
       "et surtout, ce que j'ai mesuré.")
def s1():
    im = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(im)
    for i in range(0, W, 60):  # trame discrète
        d.line([(i, 0), (i, H)], fill="#111c33")
    for j in range(0, H, 60):
        d.line([(0, j), (W, j)], fill="#111c33")
    d.rectangle([0, 0, W, 6], fill=BLUE)
    d.text((140, 250), "PROJET DE DÉPLOIEMENT CLOUD-NATIVE", font=F(30, "sb"), fill=BLUE)
    d.text((140, 310), "Déploiement et administration", font=F(84, "b"), fill=INK)
    d.text((140, 410), "d'un CRM cloud-native", font=F(84, "b"), fill=INK)
    d.text((142, 530), "Microservices · Docker · Kubernetes · Dapr", font=F(40), fill=INK2)
    x = 140
    for t, c in [("5 microservices", BLUE), ("Python + Node.js", GREEN), ("Sync + Async", AMBER),
                 ("Sécurité", RED), ("Supervision", VIOLET), ("MTTF / MTBF / MTTR", "#7dd3fc")]:
        x = pill(d, (x, 640), t, c) + 18
    d.text((140, 850), "Hayder Ghribi", font=F(36, "sb"), fill=INK)
    d.text((140, 900), "École Nationale d'Ingénieurs de Tunis (ENIT)", font=F(28), fill=MUTED)
    return im

@scene("Un C.R.M. gère la relation client : les clients, les opportunités de vente, les notifications, et le reporting. "
       "Le code métier est volontairement simple. L'effort porte sur ce que demande le sujet : "
       "le déploiement, la communication entre services, la sécurité, la supervision et la fiabilité. "
       "J'ai développé mon propre mini C.R.M., car les C.R.M. open source sont des monolithes, qui n'utilisent pas Dapper.")
def s2():
    im, d = base(2, "Le sujet", "De quoi s'agit-il ?")
    card(d, [90, 250, 900, 900], BLUE)
    d.text((140, 285), "Un CRM, c'est…", font=F(38, "b"), fill=INK)
    for i, (t, sub) in enumerate([("Clients", "fiche, contact, société"), ("Opportunités", "ventes en cours, montant, étape"),
                                  ("Notifications", "suivi des événements"), ("Reporting", "CA gagné, taux de conversion")]):
        y = 370 + i * 125
        d.rounded_rectangle([140, y, 850, y + 100], 14, fill=PANEL2)
        d.text((175, y + 14), t, font=F(32, "sb"), fill=INK)
        d.text((175, y + 56), sub, font=F(24), fill=MUTED)
    card(d, [960, 250, 1830, 900], GREEN)
    d.text((1010, 285), "Ce qui est évalué", font=F(38, "b"), fill=INK)
    bullets(d, (1010, 370), ["Déploiement : Docker + Kubernetes", "Communication : liens synchrones et asynchrones (Dapr)",
                             "Administration : sécurité, supervision, maintenance", "Fiabilité : MTTF, MTBF, MTTR, disponibilité"],
            780, F(30), dot=GREEN, gap=26)
    d.rounded_rectangle([1010, 760, 1790, 870], 14, fill="#3a2a10")
    para(d, (1035, 775), "Choix : un mini-CRM conçu pour le sujet. Les CRM open source sont des monolithes sans Dapr.",
         F(25, "sb"), "#fcd34d", 730, gap=6)
    return im

@scene("L'application compte cinq microservices, écrits en Python et en Node.js. "
       "Chaque service est accompagné d'un sidecar Dapper, injecté automatiquement : "
       "les services ne se parlent jamais directement, ils passent par leur sidecar. "
       "Deux types de liens coexistent. En synchrone, la création d'une opportunité vérifie d'abord que le client existe. "
       "En asynchrone, des événements publiés dans Redis Streams alimentent les notifications et les indicateurs.")
def s3():
    im, d = base(3, "Architecture", "5 microservices, chacun avec son sidecar Dapr")
    # navigateur
    d.rounded_rectangle([90, 470, 320, 590], 16, fill=PANEL2)
    d.text((205, 510), "Navigateur", font=F(28, "b"), fill=INK, anchor="mm")
    d.text((205, 552), "localhost:8080", font=F(20), fill=MUTED, anchor="mm")
    svc(d, [400, 440, 760, 620], "api-gateway", "Node.js · 2 réplicas", BLUE)
    svc(d, [880, 270, 1270, 450], "customer-service", "Python FastAPI · 2 réplicas", BLUE)
    svc(d, [880, 620, 1270, 800], "opportunity-service", "Node.js Express", BLUE)
    # broker
    d.rounded_rectangle([1360, 450, 1560, 610], 16, fill="#3b1d1d", outline=RED, width=3)
    d.text((1460, 505), "Redis", font=F(32, "b"), fill=INK, anchor="mm")
    d.text((1460, 550), "Streams + état", font=F(21), fill="#fca5a5", anchor="mm")
    svc(d, [1500, 250, 1840, 410], "notification", "Node.js · abonné", AMBER)
    svc(d, [1500, 690, 1840, 850], "analytics", "Python · abonné (KPI)", AMBER)
    arrow(d, (320, 530), (400, 530), INK2)
    arrow(d, (760, 500), (880, 380), BLUE); arrow(d, (760, 570), (880, 700), BLUE)
    arrow(d, (1075, 620), (1075, 452), BLUE)
    d.text((1092, 515), "vérifie le client", font=F(21), fill="#93c5fd")
    arrow(d, (1270, 720), (1380, 610), AMBER, dashed=True)
    arrow(d, (1270, 360), (1380, 452), AMBER, dashed=True)
    arrow(d, (1520, 450), (1600, 412), AMBER, dashed=True)
    arrow(d, (1520, 610), (1600, 688), AMBER, dashed=True)
    # légende
    y = 900
    d.line([(90, y + 18), (170, y + 18)], fill=BLUE, width=5)
    d.text((190, y), "Synchrone : invocation de service Dapr (mTLS, retries, circuit breaker)", font=F(26), fill=INK2)
    for i in range(0, 80, 18): d.line([(90 + i, y + 68), (99 + i, y + 68)], fill=AMBER, width=5)
    d.text((190, y + 50), "Asynchrone : pub/sub Dapr sur Redis Streams (événements, cohérence éventuelle)", font=F(26), fill=INK2)
    return im

@scene("Voici le cluster réel : trois nœuds Kubernetes, créés avec kind. "
       "Chaque pod affiche deux sur deux : l'application, plus son sidecar Dapper. "
       "La gateway et le service clients ont deux réplicas, répartis sur deux nœuds différents, "
       "pour survivre à la perte d'un nœud.")
def s4():
    im, d = base(4, "En direct", "Le cluster Kubernetes réel")
    nodes = open(os.path.join(OUT, "nodes.txt"), encoding="utf-8-sig").read().splitlines()
    pods = open(os.path.join(OUT, "pods.txt"), encoding="utf-8-sig").read().splitlines()
    L = [[("PS> ", GREEN), ("kubectl get nodes", INK)]] + [l.rstrip() for l in nodes if l.strip()] + [""]
    L += [[("PS> ", GREEN), ("kubectl get pods -n crm -o wide", INK)]]
    for l in pods:
        if not l.strip(): continue
        parts = l.split()
        if parts[0] == "NAME":
            L.append(f"{'NAME':<40}{'READY':<8}{'STATUS':<10}{'IP':<14}NODE"); continue
        name, ready, st, ip, node = parts[0], parts[1], parts[2], parts[-2], parts[-1]
        hl = "#7dd3fc" if name.startswith(("api-gateway", "customer-service")) else INK2
        L.append([(f"{name:<40}", hl), (f"{ready:<8}", GREEN), (f"{st:<10}", INK2), (f"{ip:<14}", MUTED), (node, hl)])
    terminal(im, d, [90, 230, 1830, 1000], L, size=26)
    return im

@scene("Côté utilisateur, le C.R.M. fonctionne : on crée un client, puis une opportunité, que l'on passe à l'état gagnée. "
       "Le tableau de bord et les notifications se mettent à jour quelques instants plus tard, par événements. "
       "C'est la cohérence éventuelle.")
def s5():
    im, d = base(5, "Démonstration", "L'application CRM en fonctionnement")
    r = paste_shot(im, os.path.join(SHOTS, "crm.png"), [90, 240, 1440, 1000], crop=(200, 0, 1400, 528))
    x = 1500
    for i, (t, sub, c) in enumerate([("1. Créer un client", "appel synchrone → customer-service", BLUE),
                                     ("2. Vente → WON", "vérifie le client (synchrone)", BLUE),
                                     ("3. KPI + notification", "mis à jour par événements (asynchrone)", AMBER)]):
        y = 260 + i * 190
        card(d, [x, y, 1830, y + 160], c)
        d.text((x + 30, y + 22), t, font=F(28, "b"), fill=INK)
        para(d, (x + 30, y + 70), sub, F(23), MUTED, 290, gap=4)
    d.rounded_rectangle([x, 850, 1830, 960], 14, fill="#3a2a10")
    para(d, (x + 24, 862), "Cohérence éventuelle : quelques ms de décalage", F(24, "sb"), "#fcd34d", 290, gap=4)
    return im

@scene("C'est le cœur du sujet : que se passe-t-il en cas de panne ? "
       "Si un consommateur asynchrone tombe, rien ne casse : le message attend dans Redis Streams. "
       "Mais la panne est silencieuse, seul le retard de consommation la révèle, d'où une alerte dédiée. "
       "En synchrone, un service lent est plus dangereux qu'un service mort. "
       "Le timeout et le disjoncteur de Dapper transforment une attente de quatre secondes en un échec rapide de treize millisecondes, "
       "sans modifier une ligne de code.")
def s6():
    im, d = base(6, "Cœur du sujet", "Synchrone contre asynchrone : la panne")
    card(d, [90, 250, 930, 960], AMBER)
    d.text((140, 280), "Panne d'un consommateur async", font=F(36, "b"), fill=INK)
    d.text((140, 332), "notification-service arrêté", font=F(26), fill=MUTED)
    bullets(d, (140, 410), ["La création de client fonctionne toujours", "Le message attend dans Redis Streams",
                            "Au redémarrage : lag 1 → 0, notification livrée"], 760, F(29), dot=GREEN)
    d.rounded_rectangle([140, 760, 880, 920], 14, fill="#3a2a10")
    para(d, (165, 778), "Panne absorbée… mais silencieuse : seul le lag la révèle → alerte Prometheus dédiée.",
         F(26, "sb"), "#fcd34d", 690, gap=6)
    card(d, [990, 250, 1830, 960], BLUE)
    d.text((1040, 280), "Service synchrone lent", font=F(36, "b"), fill=INK)
    d.text((1040, 332), "customer-service + 4 s de latence injectée", font=F(26), fill=MUTED)
    # mini comparaison temps de réponse
    rows = [("Sans résilience", "4,0 s / requête", 4000, RED), ("Timeout Dapr", "≈ 2,6 s max", 2600, AMBER),
            ("Circuit ouvert", "13 ms (échec rapide)", 13, GREEN)]
    for i, (lab, val, ms, c) in enumerate(rows):
        y = 420 + i * 110
        d.text((1040, y), lab, font=F(27, "sb"), fill=INK2)
        bw = max(8, int(470 * ms / 4000))
        d.rounded_rectangle([1040, y + 44, 1040 + bw, y + 74], 6, fill=c)
        d.text((1040 + bw + 14, y + 40), val, font=F(26, "b"), fill=INK)
    d.rounded_rectangle([1040, 790, 1780, 920], 14, fill="#172554")
    para(d, (1065, 808), "Lenteur → échec rapide. Réglé en YAML (resiliency.yaml), sans code.",
         F(26, "sb"), "#bfdbfe", 690, gap=6)
    return im

@scene("La trace distribuée le confirme. Une seule trace part de la gateway, traverse le service opportunités, "
       "puis se divise en parallèle vers les notifications et l'analytique. "
       "La gateway a déjà répondu en trente-six millisecondes, alors que le traitement asynchrone continue jusqu'à soixante-neuf.")
def s7():
    im, d = base(7, "Observabilité", "Une trace distribuée réelle (Jaeger)")
    r = paste_shot(im, os.path.join(SHOTS, "trace.png"), [90, 230, 1830, 900], crop=(0, 50, 1600, 668))
    x0, y0, x1, y1 = r
    sc = (x1 - x0) / 1600
    # repères sur la capture : réponse gateway (~36 ms) et fin async (69 ms)
    gx = x0 + int(1022 * sc); ax = x0 + int(1596 * sc)
    d.line([(gx, y0 + int(185 * sc)), (gx, y1)], fill=GREEN, width=4)
    d.text((gx - 10, y1 + 18), "La gateway a répondu : 36 ms", font=F(27, "b"), fill=GREEN, anchor="ra")
    d.text((ax, y1 + 18), "Async terminé : 69 ms", font=F(27, "b"), fill=AMBER, anchor="ra")
    d.text((90, y1 + 70), "Le contexte de trace traverse même le broker : notification et analytics s'exécutent en parallèle, après la réponse.",
           font=F(25), fill=INK2)
    return im

@scene("Pour le cycle de vie, une mise à jour progressive se fait sans coupure : la sonde mesure cent pour cent de disponibilité. "
       "Une version défectueuse ne reçoit jamais de trafic, grâce à la readiness probe, et le retour arrière prend moins d'une seconde. "
       "Enfin, l'autoscaler ajuste le nombre de réplicas selon la charge.")
def s8():
    im, d = base(8, "Cycle de vie", "Mettre à jour sans coupure, revenir en arrière")
    items = [("Rolling update", "100 %", "de disponibilité mesurée par la sonde pendant la mise à jour", GREEN),
             ("Version cassée 1.2.0", "0 s", "d'impact : CrashLoopBackOff, la readiness probe bloque le trafic", AMBER),
             ("Rollback", "0,8 s", "kubectl rollout undo : retour à la version saine", BLUE),
             ("Autoscaling (HPA)", "auto", "réplicas ajustés selon le CPU, testé avec k6", VIOLET)]
    for i, (t, big, sub, c) in enumerate(items):
        x = 90 + (i % 2) * 885; y = 250 + (i // 2) * 330
        card(d, [x, y, x + 855, y + 300], c)
        d.text((x + 45, y + 30), t, font=F(32, "sb"), fill=INK2)
        d.text((x + 45, y + 80), big, font=F(96, "b"), fill=INK)
        para(d, (x + 45, y + 210), sub, F(25), MUTED, 770, gap=4)
    d.text((90, 935), "Clé : maxUnavailable: 0 + readiness probe → aucun pod non prêt ne reçoit de requête.", font=F(26, "sb"), fill=INK2)
    return im

@scene("La supervision repose sur trois signaux : les métriques avec Prometheus et Grafana, les traces avec Jaeger, "
       "et les journaux avec Loki. Des alertes couvrent les situations critiques, et chaque alerte possède sa fiche d'intervention.")
def s9():
    im, d = base(9, "Supervision", "Voir ce qui se passe, être alerté")
    cols = [("Métriques", "Prometheus + Grafana", "« Combien ? À quelle vitesse ? »", "req/s, latence p95, lag des consommateurs", BLUE),
            ("Traces", "Jaeger (via Dapr)", "« Par où est passée la requête ? »", "suivi bout en bout, y compris à travers le broker", VIOLET),
            ("Logs", "Loki + Alloy", "« Que s'est-il passé exactement ? »", "logs JSON corrélés à la trace (trace_id)", GREEN),
            ("Alertes", "Prometheus rules", "« Qui doit agir, et comment ? »", "une fiche d'intervention (runbook) par alerte", RED)]
    for i, (t, tool, q, ex, c) in enumerate(cols):
        x = 90 + i * 440
        card(d, [x, 260, x + 410, 900], c)
        d.text((x + 40, 300), t, font=F(42, "b"), fill=INK)
        d.text((x + 40, 365), tool, font=F(26, "sb"), fill=c)
        para(d, (x + 40, 450), q, F(28), INK2, 340, gap=6)
        para(d, (x + 40, 640), ex, F(25), MUTED, 340, gap=6)
    return im

@scene("Pour la sécurité, j'ai appliqué une défense en profondeur. "
       "Au départ, un pod pirate lisait plus de sept mille caractères de données clients en contournant Dapper : "
       "le M.T.L.S. ne protège que ce qui passe par Dapper. Les network policies bloquent désormais cet accès. "
       "S'y ajoutent le contrôle d'accès RBAC, le refus des pods privilégiés, "
       "et des images passées de plus de quarante vulnérabilités graves à zéro.")
def s10():
    im, d = base(10, "Sécurité", "Défense en profondeur")
    rows = [("NetworkPolicies", "pod pirate : 7 415 caractères de données volés", "BLOQUÉ"),
            ("mTLS + ACL Dapr", "identité des services, appels non autorisés", "REFUSÉS"),
            ("Pod Security", "pod --privileged dans le namespace crm", "REFUSÉ"),
            ("Images (Trivy)", "42 à 56 vulnérabilités HIGH/CRITICAL", "→ 0")]
    d.text((90, 240), "Couche", font=F(24, "sb"), fill=MUTED)
    d.text((440, 240), "Avant → après durcissement", font=F(24, "sb"), fill=MUTED)
    for i, (layer, before, after) in enumerate(rows):
        y = 285 + i * 140
        card(d, [90, y, 1180, y + 120], GREEN)
        d.text((130, y + 38), layer, font=F(30, "b"), fill=INK)
        para(d, (440, y + 22), before, F(26), INK2, 520, gap=4)
        d.rounded_rectangle([970, y + 34, 1150, y + 86], 26, fill="#14532d")
        d.text((1060, y + 60), after, font=F(25, "b"), fill="#86efac", anchor="mm")
    rbac = open(os.path.join(OUT, "rbac.txt"), encoding="utf-8-sig").read().splitlines()
    L = []
    for l in rbac:
        if l.startswith(">"):
            L += [[("PS> ", GREEN), (l[2:].replace("kubectl auth can-i ", "can-i ").replace(" -n crm --as=exploitant", ""), INK)], "  --as=exploitant"]
        else:
            L.append([(l, GREEN if l == "yes" else RED)]); L.append("")
    terminal(im, d, [1240, 285, 1830, 820], L, title="RBAC : rôle exploitant", size=25)
    para(d, (1240, 845), "L'exploitant peut déployer, mais ne lit pas les secrets.", F(25), INK2, 590, gap=6)
    return im

@scene("En exploitation, un bilan de santé vérifie dix-huit points en une seule commande. "
       "Redis est sauvegardé toutes les six heures, et la restauration a été testée : quatorze secondes. "
       "Le premier essai avait échoué, Redis repartait vide. Sans ce test, la première vraie restauration aurait tout effacé.")
def s11():
    im, d = base(11, "Administration", "Maintenance et exploitation")
    stats = [("18", "contrôles de santé", "healthcheck → SAIN", GREEN), ("6 h", "entre deux sauvegardes", "CronJob Redis (RPO)", BLUE),
             ("14 s", "pour restaurer", "RTO mesuré, pas supposé", VIOLET)]
    for i, (big, lab, sub, c) in enumerate(stats):
        x = 90 + i * 590
        card(d, [x, 260, x + 560, 590], c)
        d.text((x + 45, 290), big, font=F(120, "b"), fill=INK)
        d.text((x + 45, 455), lab, font=F(32, "sb"), fill=INK2)
        d.text((x + 45, 510), sub, font=F(25), fill=MUTED)
    d.rounded_rectangle([90, 650, 1830, 900], 18, fill="#3b1d1d")
    d.text((140, 680), "Leçon : tester la restauration", font=F(36, "b"), fill="#fca5a5")
    para(d, (140, 745), "Premier test : Redis redémarrait vide et écrasait la sauvegarde. Corrigé, puis retesté : 729 clés rechargées. "
         "Sans ce test, la première vraie restauration aurait tout effacé.", F(28), INK2, 1640, gap=8)
    return im

@scene("Enfin, la fiabilité. J'ai injecté sept pannes réelles, identiques, dans deux configurations. "
       "Avec les optimisations, quatre pannes sur sept sont totalement masquées pour l'utilisateur. "
       "La disponibilité passe de quatre-vingt-quatorze virgule huit, à quatre-vingt-dix-huit pour cent. "
       "Le M.T.T.F. passe de quatre-vingt-sept à cent cinquante et une secondes, et le M.T.T.R. de quatre virgule huit à trois secondes. "
       "Ce test est volontairement accéléré ; projeté sur une année, on obtient environ quatre-vingt-dix-neuf virgule neuf neuf six pour cent.")
def s12():
    im, d = base(12, "Fiabilité", "7 pannes injectées, deux configurations")
    # légende (2 séries)
    lx = 90
    for lab, c in [("Configuration dégradée", C_DEG), ("Configuration optimisée", C_OPT)]:
        d.rounded_rectangle([lx, 186, lx + 26, 212], 5, fill=c)
        d.text((lx + 38, 181), lab, font=F(26), fill=INK2); lx += 380
    # petits multiples : une échelle par mesure (pas de double axe)
    metrics = [("Disponibilité", "%", 94.751, 98.034, 100, "plus haut = mieux", lambda v: f"{v:.2f} %".replace(".", ",")),
               ("MTTF", "s", 87.5, 151.1, 160, "temps moyen avant défaillance", lambda v: f"{v:.1f} s".replace(".", ",")),
               ("MTTR", "s", 4.8, 3.0, 5, "temps moyen de réparation", lambda v: f"{v:.1f} s".replace(".", ",")),
               ("Temps d'arrêt", "s", 24.2, 9.1, 25, "sur 462 s d'observation", lambda v: f"{v:.1f} s".replace(".", ","))]
    for i, (name, unit, a, b, mx, note, fmt) in enumerate(metrics):
        x = 90 + (i % 2) * 885; y = 230 + (i // 2) * 300
        card(d, [x, y + 15, x + 855, y + 285])
        d.text((x + 35, y + 22), name, font=F(32, "b"), fill=INK)
        d.text((x + 35 + d.textlength(name, font=F(32, "b")) + 18, y + 33), note, font=F(22), fill=MUTED)
        base_x, maxw = x + 35, 600
        lo = 90 if name == "Disponibilité" else 0  # axe tronqué signalé explicitement
        for j, (v, c) in enumerate([(a, C_DEG), (b, C_OPT)]):
            by = y + 95 + j * 80
            bw = int(maxw * (v - lo) / (mx - lo))
            d.rounded_rectangle([base_x, by, base_x + bw, by + 50], 6, fill=c)
            d.rectangle([base_x, by, base_x + 6, by + 50], fill=c)
            d.text((base_x + bw + 16, by + 6), fmt(v), font=F(30, "b"), fill=INK)
        d.line([(base_x, y + 85), (base_x, y + 255)], fill="#475569", width=2)
        if lo:
            d.text((base_x, y + 250), "axe démarrant à 90 %", font=F(18), fill=MUTED)
    rel = open(os.path.join(OUT, "rel.txt"), encoding="utf-8-sig").read()
    d.rounded_rectangle([90, 840, 1830, 1000], 16, fill="#0b1220", outline="#334155", width=2)
    d.text((120, 858), "MTBF = MTTF + MTTR      Disponibilité = MTTF / MTBF", font=F(28, "mb"), fill="#7dd3fc")
    d.text((120, 908), "4 pannes sur 7 masquées (gateway, notification, sidecar Dapr, Redis) · projection annuelle ≈ 99,996 %",
           font=F(26), fill=INK2)
    d.text((120, 950), "Test accéléré (1 panne / ~66 s) : sert à comparer à pannes identiques.", font=F(22), fill=MUTED)
    return im

@scene("En résumé : le C.R.M. est déployé, mis à jour sans coupure, sécurisé, supervisé, et sa fiabilité est mesurée. "
       "Chaque mécanisme a été provoqué, mesuré, corrigé, puis remesuré. "
       "Le prochain point faible identifié est Redis, seul point unique de défaillance. Merci pour votre attention.")
def s13():
    im, d = base(13, "Conclusion", "Provoquer → mesurer → corriger → remesurer")
    steps = [("Provoquer", "pannes, lenteurs, intrusions", RED), ("Mesurer", "sonde, métriques, traces", AMBER),
             ("Corriger", "résilience, sécurité, config", BLUE), ("Remesurer", "avant / après chiffré", GREEN)]
    for i, (t, sub, c) in enumerate(steps):
        x = 90 + i * 445
        card(d, [x, 270, x + 400, 500], c)
        d.text((x + 40, 310), f"{i + 1}", font=F(40, "b"), fill=c)
        d.text((x + 40, 365), t, font=F(40, "b"), fill=INK)
        d.text((x + 40, 430), sub, font=F(24), fill=MUTED)
        if i < 3: arrow(d, (x + 405, 385), (x + 440, 385), MUTED, width=4, head=12)
    y = bullets(d, (110, 580), ["CRM déployé sur Kubernetes, 5 microservices + Dapr",
                                "Mises à jour sans coupure, rollback < 1 s",
                                "Sécurisé en profondeur, supervisé, sauvegardé et restauré",
                                "Disponibilité 94,75 % → 98,03 % (test accéléré)"], 1000, F(30), dot=GREEN, gap=18)
    card(d, [1200, 580, 1830, 900], AMBER)
    d.text((1245, 610), "Prochaine étape", font=F(32, "b"), fill=INK)
    para(d, (1245, 670), "Redis est le seul point unique de défaillance → réplication (Sentinel) ou base managée.",
         F(27), INK2, 550, gap=8)
    return im

# =====================================================================
def tts(text, wav):
    ps = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$s.SelectVoice('Microsoft Hortense Desktop');$s.Rate=1;"
        f"$s.SetOutputToWaveFile('{wav}');"
        "$t=[IO.File]::ReadAllText($env:TTS_TXT,[Text.Encoding]::UTF8);$s.Speak($t);$s.Dispose()")
    txt = wav + ".txt"
    open(txt, "w", encoding="utf-8").write(text)
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, env={**os.environ, "TTS_TXT": txt})

def wav_len(p):
    with wave.open(p) as w: return w.getnframes() / w.getframerate()

def srt_time(t):
    ms = int(round(t * 1000)); h, ms = divmod(ms, 3600000); m, ms = divmod(ms, 60000); s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

if __name__ == "__main__":
    only = set(int(a) for a in sys.argv[1:])
    clips, srt, t = [], [], 0.0
    for i, (fn, narr) in enumerate(scenes, 1):
        png, wav, mp4 = (os.path.join(BUILD, f"s{i:02}.{e}") for e in ("png", "wav", "mp4"))
        fn().save(png)
        if only and i not in only: continue
        if only: continue  # mode aperçu : diapos seulement
        tts(narr, wav)
        dur = wav_len(wav) + 1.4
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-loop", "1", "-framerate", "30", "-i", png,
                        "-i", wav, "-af", "adelay=600|600,apad", "-t", f"{dur:.2f}",
                        "-vf", f"fade=t=in:st=0:d=0.4,fade=t=out:st={dur - 0.4:.2f}:d=0.4,format=yuv420p",
                        "-c:v", "libx264", "-preset", "medium", "-tune", "stillimage", "-crf", "20",
                        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", mp4], check=True)
        clips.append(mp4)
        srt.append(f"{i}\n{srt_time(t + 0.6)} --> {srt_time(t + dur - 0.6)}\n{narr.replace('C.R.M.', 'CRM').replace('Dapper', 'Dapr').replace('M.T.L.S.', 'mTLS').replace('M.T.T.F.', 'MTTF').replace('M.T.T.R.', 'MTTR')}\n")
        t += dur
        print(f"scène {i}: {dur:.1f} s")
    if clips:
        lst = os.path.join(BUILD, "list.txt")
        open(lst, "w").write("".join(f"file '{c}'\n" for c in clips))
        final = os.path.join(HERE, "demo-crm-jury.mp4")
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy",
                        "-movflags", "+faststart", final], check=True)
        open(os.path.join(HERE, "demo-crm-jury.srt"), "w", encoding="utf-8").write("\n".join(srt))
        print(f"OK {final} — {t / 60:.1f} min")
