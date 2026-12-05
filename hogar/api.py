#!/usr/bin/env python3
"""API de «Hogar» (tareas del hogar compartidas).

Solo usa la biblioteca estándar de Python 3 y SQLite: no hay que instalar nada.
Escucha en 127.0.0.1:8787; Caddy le pone HTTPS por delante (ver instalar.sh).

Cada teléfono recibe un token secreto al crear un hogar o al unirse con el
código de invitación. Con ese token lee y escribe solo su hogar.
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = os.environ.get("HOGAR_DB", "/var/lib/hogar/hogar.db")
HOST = os.environ.get("HOGAR_HOST", "127.0.0.1")
PORT = int(os.environ.get("HOGAR_PORT", "8787"))
MAX_BODY = 256 * 1024
CODE_ABC = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,40}$")

_lock = threading.Lock()
_intentos = {}  # ip -> [marcas de tiempo] para /unirse


def conectar():
    c = sqlite3.connect(DB, timeout=10, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c


def preparar():
    d = os.path.dirname(DB)
    if d:
        os.makedirs(d, exist_ok=True)
    with conectar() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS hogares(
              id TEXT PRIMARY KEY, codigo TEXT UNIQUE NOT NULL,
              datos TEXT NOT NULL, creado REAL NOT NULL, cambio REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS tokens(
              hash TEXT PRIMARY KEY, hogar TEXT NOT NULL REFERENCES hogares(id) ON DELETE CASCADE,
              creado REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS tareas(
              hogar TEXT NOT NULL REFERENCES hogares(id) ON DELETE CASCADE,
              id TEXT NOT NULL, datos TEXT NOT NULL, cambio REAL NOT NULL,
              PRIMARY KEY(hogar, id));
            """
        )


DB_CONN = None


def db():
    global DB_CONN
    if DB_CONN is None:
        DB_CONN = conectar()
    return DB_CONN


def h(token):
    return hashlib.sha256(token.encode()).hexdigest()


def nuevo_codigo(c):
    while True:
        cod = "".join(secrets.choice(CODE_ABC) for _ in range(6))
        if not c.execute("SELECT 1 FROM hogares WHERE codigo=?", (cod,)).fetchone():
            return cod


def limpiar_hogar(d):
    """Deja solo los campos esperados del hogar, con largos razonables."""
    if not isinstance(d, dict):
        raise ValueError("hogar inválido")
    nombre = str(d.get("name", ""))[:60]
    rooms, members = [], []
    for r in (d.get("rooms") or [])[:60]:
        if isinstance(r, dict) and ID_RE.match(str(r.get("id", ""))):
            extra = [str(x)[:80] for x in (r.get("extra") or [])[:60] if str(x).strip()]
            rooms.append({"id": str(r["id"]), "n": str(r.get("n", ""))[:40], "extra": extra})
    for m in (d.get("members") or [])[:20]:
        if isinstance(m, dict) and ID_RE.match(str(m.get("id", ""))):
            col = str(m.get("c", ""))
            members.append({"id": str(m["id"]), "n": str(m.get("n", ""))[:30],
                            "c": col if re.match(r"^#[0-9a-fA-F]{6}$", col) else "#5c6370"})
    if not members:
        raise ValueError("falta al menos un integrante")
    return {"name": nombre, "rooms": rooms, "members": members}


def limpiar_tarea(t, tid):
    if not isinstance(t, dict):
        raise ValueError("tarea inválida")
    fecha = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    dias = sorted({int(x) for x in (t.get("days") or []) if str(x).isdigit() and 1 <= int(x) <= 7})
    hora = str(t.get("time", ""))
    hist = []
    for x in (t.get("hist") or [])[-120:]:
        if isinstance(x, dict) and fecha.match(str(x.get("d", ""))):
            hist.append({"d": x["d"], "by": str(x.get("by", ""))[:40]})
    out = {
        "id": tid,
        "title": str(t.get("title", "")).strip()[:80],
        "room": str(t.get("room", "general"))[:40],
        "who": str(t.get("who", "all"))[:40],
        "days": dias,
        "date": str(t.get("date", "")) if fecha.match(str(t.get("date", ""))) else "",
        "start": str(t.get("start", "")) if fecha.match(str(t.get("start", ""))) else "",
        "time": hora if re.match(r"^([01]\d|2[0-3]):[0-5]\d$", hora) else "",
        "notify": bool(t.get("notify")),
        "lead": int(t.get("lead") or 0) if str(t.get("lead") or 0).isdigit() else 0,
        "hist": hist,
    }
    if not out["title"]:
        raise ValueError("la tarea no tiene nombre")
    if not out["days"] and not out["date"]:
        raise ValueError("la tarea no tiene día")
    return out


def estado(c, hogar_id):
    row = c.execute("SELECT * FROM hogares WHERE id=?", (hogar_id,)).fetchone()
    hogar = json.loads(row["datos"])
    hogar["id"] = row["id"]
    hogar["codigo"] = row["codigo"]
    tareas = [json.loads(r["datos"]) for r in
              c.execute("SELECT datos FROM tareas WHERE hogar=? ORDER BY id", (hogar_id,))]
    return {"hogar": hogar, "tareas": tareas, "ahora": time.time()}


def nuevo_token(c, hogar_id):
    tok = secrets.token_urlsafe(32)
    c.execute("INSERT INTO tokens VALUES(?,?,?)", (h(tok), hogar_id, time.time()))
    return tok


class Error(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


class Api(BaseHTTPRequestHandler):
    server_version = "Hogar/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # registro breve, sin tokens
        print("%s %s" % (self.command, self.path.split("?")[0]), flush=True)

    def ip(self):
        return self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()

    def responder(self, status, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def cuerpo(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise Error(413, "demasiado grande")
        if n == 0:
            return {}
        try:
            return json.loads(self.rfile.read(n))
        except ValueError:
            raise Error(400, "JSON inválido")

    def hogar_del_token(self, c):
        a = self.headers.get("Authorization", "")
        if not a.startswith("Bearer "):
            raise Error(401, "falta el token")
        row = c.execute("SELECT hogar FROM tokens WHERE hash=?", (h(a[7:].strip()),)).fetchone()
        if not row:
            raise Error(401, "token inválido")
        return row["hogar"]

    def manejar(self, metodo):
        ruta = self.path.split("?")[0].rstrip("/")
        try:
            if metodo == "GET" and ruta == "/salud":
                return self.responder(200, {"ok": True})
            with _lock:
                c = db()
                with c:
                    res = self.ruta(c, metodo, ruta)
            self.responder(200, res)
        except Error as e:
            self.responder(e.status, {"error": e.msg})
        except ValueError as e:
            self.responder(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            print("ERROR", repr(e), flush=True)
            self.responder(500, {"error": "error del servidor"})

    def ruta(self, c, metodo, ruta):
        if metodo == "POST" and ruta == "/v1/hogares":
            datos = limpiar_hogar(self.cuerpo().get("hogar"))
            hid = secrets.token_hex(8)
            ahora = time.time()
            c.execute("INSERT INTO hogares VALUES(?,?,?,?,?)",
                      (hid, nuevo_codigo(c), json.dumps(datos), ahora, ahora))
            return {"token": nuevo_token(c, hid), **estado(c, hid)}

        if metodo == "POST" and ruta == "/v1/unirse":
            ip, ahora = self.ip(), time.time()
            marcas = [x for x in _intentos.get(ip, []) if ahora - x < 600]
            if len(marcas) >= 10:
                raise Error(429, "demasiados intentos; espera unos minutos")
            _intentos[ip] = marcas + [ahora]
            cod = re.sub(r"[^A-Z0-9]", "", str(self.cuerpo().get("codigo", "")).upper())
            cod = cod[5:] if cod.startswith("HOGAR") else cod
            row = c.execute("SELECT id FROM hogares WHERE codigo=?", (cod,)).fetchone()
            if not row:
                raise Error(404, "código no encontrado")
            return {"token": nuevo_token(c, row["id"]), **estado(c, row["id"])}

        hid = self.hogar_del_token(c)

        if metodo == "GET" and ruta == "/v1/estado":
            return estado(c, hid)

        if metodo == "PUT" and ruta == "/v1/hogar":
            datos = limpiar_hogar(self.cuerpo().get("hogar"))
            c.execute("UPDATE hogares SET datos=?, cambio=? WHERE id=?",
                      (json.dumps(datos), time.time(), hid))
            return estado(c, hid)

        if metodo == "POST" and ruta == "/v1/hogar/codigo":
            c.execute("UPDATE hogares SET codigo=?, cambio=? WHERE id=?",
                      (nuevo_codigo(c), time.time(), hid))
            return estado(c, hid)

        if metodo == "POST" and ruta == "/v1/salir":
            a = self.headers.get("Authorization", "")[7:].strip()
            c.execute("DELETE FROM tokens WHERE hash=?", (h(a),))
            return {"ok": True}

        m = re.match(r"^/v1/tareas/([A-Za-z0-9_-]{4,40})(/hecha)?$", ruta)
        if m:
            tid, hecha = m.group(1), m.group(2)
            row = c.execute("SELECT datos FROM tareas WHERE hogar=? AND id=?", (hid, tid)).fetchone()
            if hecha and metodo == "POST":
                if not row:
                    raise Error(404, "la tarea ya no existe")
                b = self.cuerpo()
                d = str(b.get("d", ""))
                if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
                    raise Error(400, "fecha inválida")
                t = json.loads(row["datos"])
                hist = [x for x in t.get("hist", []) if x.get("d") != d]
                if b.get("hecha"):
                    hist.append({"d": d, "by": str(b.get("by", ""))[:40]})
                t["hist"] = sorted(hist, key=lambda x: x["d"])[-120:]
                c.execute("UPDATE tareas SET datos=?, cambio=? WHERE hogar=? AND id=?",
                          (json.dumps(t), time.time(), hid, tid))
                return {"tarea": t}
            if metodo == "PUT" and not hecha:
                t = limpiar_tarea(self.cuerpo().get("tarea"), tid)
                if row:  # el historial de hechas lo maneja /hecha; no se pisa
                    t["hist"] = json.loads(row["datos"]).get("hist", [])
                c.execute("INSERT OR REPLACE INTO tareas VALUES(?,?,?,?)",
                          (hid, tid, json.dumps(t), time.time()))
                n = c.execute("SELECT COUNT(*) FROM tareas WHERE hogar=?", (hid,)).fetchone()[0]
                if n > 2000:
                    raise Error(400, "demasiadas tareas")
                return {"tarea": t}
            if metodo == "DELETE" and not hecha:
                c.execute("DELETE FROM tareas WHERE hogar=? AND id=?", (hid, tid))
                return {"ok": True}

        raise Error(404, "ruta desconocida")

    def do_GET(self):
        self.manejar("GET")

    def do_POST(self):
        self.manejar("POST")

    def do_PUT(self):
        self.manejar("PUT")

    def do_DELETE(self):
        self.manejar("DELETE")


if __name__ == "__main__":
    preparar()
    print(f"Hogar escuchando en {HOST}:{PORT}, base {DB}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Api).serve_forever()
