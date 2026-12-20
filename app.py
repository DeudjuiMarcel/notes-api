import os
import random
import socket
import time

import psycopg2
import psycopg2.errors
import psycopg2.extras
from flask import Flask, Response, g, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

VERSION = "v2"
MODULES = ["Docker", "Kubernetes", "OpenShift", "Tekton", "Monitoring"]

app = Flask(__name__)
app.json.ensure_ascii = False

REQUESTS = Counter(
    "notes_api_requests_total", "Nombre de requêtes HTTP", ["method", "endpoint", "status"]
)
LATENCY = Histogram(
    "notes_api_request_duration_seconds", "Durée des requêtes HTTP", ["endpoint"]
)
NOTES_SAVED = Counter("notes_api_notes_enregistrees_total", "Notes créées ou modifiées")


# ---------- Accès à la base ----------

def get_conn():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "postgres"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.environ["POSTGRESQL_DATABASE"],
        user=os.environ["POSTGRESQL_USER"],
        password=os.environ["POSTGRESQL_PASSWORD"],
        connect_timeout=3,
    )


def query(sql, params=None):
    conn = get_conn()
    try:
        with conn:  # commit automatique si aucune erreur
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(sql, params)
                return cur.fetchall() if cur.description else []
    finally:
        conn.close()


def to_float(value):
    return float(value) if value is not None else None


def mention(moyenne):
    if moyenne is None:
        return None
    if moyenne >= 16:
        return "Très bien"
    if moyenne >= 14:
        return "Bien"
    if moyenne >= 12:
        return "Assez bien"
    if moyenne >= 10:
        return "Passable"
    return "Ajourné"

def format_candidat(row):
    moyenne = to_float(row["moyenne"])
    return {
        "id": row["id"],
        "nom": row["nom"],
        "prenom": row["prenom"],
        "email": row["email"],
        "nb_notes": row["nb_notes"],
        "moyenne": moyenne,
        "mention": mention(moyenne),
    }


# ---------- Métriques et mode chaos ----------

@app.before_request
def before():
    g.start = time.time()
    if request.path.startswith("/candidats"):
        latency_ms = int(os.getenv("CHAOS_LATENCY_MS", "0"))
        if latency_ms > 0:
            time.sleep(latency_ms / 1000)
        if random.random() < float(os.getenv("CHAOS_ERROR_RATE", "0")):
            return jsonify(error="erreur simulée (mode chaos)"), 500
    return None


@app.after_request
def after(response):
    endpoint = request.url_rule.rule if request.url_rule else "inconnu"
    if endpoint != "/metrics":
        REQUESTS.labels(request.method, endpoint, str(response.status_code)).inc()
        LATENCY.labels(endpoint).observe(time.time() - g.get("start", time.time()))
    return response


# ---------- Endpoints techniques ----------

@app.get("/")
def index():
    return jsonify(app="notes-api", version=VERSION, pod=socket.gethostname())


@app.get("/health")
def health():
    return jsonify(status="ok")


@app.get("/ready")
def ready():
    try:
        query("SELECT 1")
        return jsonify(status="ready")
    except Exception as exc:
        return jsonify(status="not ready", error=str(exc)), 503


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)


# ---------- Endpoints métier ----------

@app.get("/candidats")
def candidats():
    rows = query("""
        SELECT c.id, c.nom, c.prenom, c.email,
               COUNT(n.id) AS nb_notes, ROUND(AVG(n.note), 2) AS moyenne
        FROM candidats c
        LEFT JOIN notes n ON n.candidat_id = c.id
        GROUP BY c.id
        ORDER BY c.nom, c.prenom
    """)
    return jsonify(version=VERSION, candidats=[format_candidat(r) for r in rows])


@app.get("/candidats/<int:cid>/notes")
def notes_candidat(cid):
    cand = query("SELECT id, nom, prenom, email FROM candidats WHERE id = %s", (cid,))
    if not cand:
        return jsonify(error=f"candidat {cid} introuvable"), 404
    notes = query(
        "SELECT module, note, created_at FROM notes WHERE candidat_id = %s ORDER BY module",
        (cid,),
    )
    return jsonify(
        candidat=cand[0],
        notes=[{"module": n["module"], "note": to_float(n["note"]),
                "date": n["created_at"].isoformat()} for n in notes],
    )


@app.post("/notes")
def ajouter_note():
    data = request.get_json(silent=True) or {}
    try:
        cid = int(data["candidat_id"])
        module = str(data["module"])
        note = float(data["note"])
    except (KeyError, TypeError, ValueError):
        return jsonify(error="champs attendus : candidat_id, module, note"), 400
    if module not in MODULES:
        return jsonify(error=f"module inconnu, valeurs possibles : {MODULES}"), 400
    if not 0 <= note <= 20:
        return jsonify(error="la note doit être comprise entre 0 et 20"), 400
    try:
        row = query("""
            INSERT INTO notes (candidat_id, module, note) VALUES (%s, %s, %s)
            ON CONFLICT (candidat_id, module)
            DO UPDATE SET note = EXCLUDED.note, created_at = now()
            RETURNING id, candidat_id, module, note
        """, (cid, module, note))[0]
    except psycopg2.errors.ForeignKeyViolation:
        return jsonify(error=f"candidat {cid} introuvable"), 404
    NOTES_SAVED.inc()
    return jsonify(id=row["id"], candidat_id=row["candidat_id"],
                   module=row["module"], note=to_float(row["note"])), 201


# 4) Ajouter ce nouvel endpoint à la fin du fichier
@app.get("/stats")
def stats():
    globales = query("""
        SELECT COUNT(DISTINCT candidat_id) AS nb_candidats_notes,
               COUNT(*) AS nb_notes, ROUND(AVG(note), 2) AS moyenne_generale
        FROM notes
    """)[0]
    par_module = query("""
        SELECT module, COUNT(*) AS nb_notes, ROUND(AVG(note), 2) AS moyenne,
               MIN(note) AS min, MAX(note) AS max
        FROM notes GROUP BY module ORDER BY module
    """)
    return jsonify(
        version=VERSION,
        nb_candidats_notes=globales["nb_candidats_notes"],
        nb_notes=globales["nb_notes"],
        moyenne_generale=to_float(globales["moyenne_generale"]),
        par_module=[{"module": m["module"], "nb_notes": m["nb_notes"],
                     "moyenne": to_float(m["moyenne"]),
                     "min": to_float(m["min"]), "max": to_float(m["max"])}
                    for m in par_module],
    )