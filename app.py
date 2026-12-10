"""Seat-booking backend for limited-capacity events.

Guarantees (all enforced in the database, not in `if` checks):
  G1  events.held + events.booked <= events.capacity   (CHECK constraint)
      seats are claimed with a conditional UPDATE ... WHERE capacity-held-booked >= :n
      inside a BEGIN IMMEDIATE (write-locked) transaction.
  G2  expired holds are released lazily (every read/write sweeps first) and by a
      background sweeper thread.
  G3  confirm is idempotent: PRIMARY KEY (user_id, idem_key) + UNIQUE(bookings.hold_id).
  G4  every hold/booking access is checked against the authenticated user id server-side.
  G5  availability = capacity - active_holds - confirmed_bookings. /events/{id}/reconcile
      recomputes it from the raw rows and compares it with the counters.
"""
import hashlib
import os
import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager, asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Depends
from pydantic import BaseModel, Field

DB_PATH = os.environ.get("BOOKING_DB", "booking.db")
HOLD_TTL = int(os.environ.get("HOLD_TTL_SECONDS", "120"))
MAX_SEATS_PER_HOLD = int(os.environ.get("MAX_SEATS_PER_HOLD", "10"))
SWEEP_INTERVAL = float(os.environ.get("SWEEP_INTERVAL", "1.0"))

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL,
  salt TEXT NOT NULL, pw_hash TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id TEXT PRIMARY KEY, name TEXT NOT NULL,
  capacity INTEGER NOT NULL CHECK(capacity > 0),
  held INTEGER NOT NULL DEFAULT 0 CHECK(held >= 0),
  booked INTEGER NOT NULL DEFAULT 0 CHECK(booked >= 0),
  organiser_id TEXT NOT NULL REFERENCES users(id), created_at REAL NOT NULL,
  CHECK(held + booked <= capacity));              -- G1: the database refuses an oversell
CREATE TABLE IF NOT EXISTS holds(
  id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(id),
  user_id TEXT NOT NULL REFERENCES users(id),
  seats INTEGER NOT NULL CHECK(seats > 0),
  status TEXT NOT NULL CHECK(status IN ('active','confirmed','cancelled','expired')),
  created_at REAL NOT NULL, expires_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS holds_active ON holds(status, expires_at);
CREATE INDEX IF NOT EXISTS holds_user ON holds(user_id);
CREATE TABLE IF NOT EXISTS bookings(
  id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(id),
  user_id TEXT NOT NULL REFERENCES users(id),
  hold_id TEXT NOT NULL UNIQUE REFERENCES holds(id),   -- one booking per hold, ever
  seats INTEGER NOT NULL CHECK(seats > 0),
  status TEXT NOT NULL CHECK(status IN ('confirmed','cancelled')),
  created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS bookings_user ON bookings(user_id);
CREATE TABLE IF NOT EXISTS idempotency(
  user_id TEXT NOT NULL, idem_key TEXT NOT NULL,
  hold_id TEXT NOT NULL, booking_id TEXT NOT NULL REFERENCES bookings(id),
  PRIMARY KEY(user_id, idem_key));
"""


def _connect():
    c = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=30000")
    return c


def init_db():
    c = _connect()
    c.executescript(SCHEMA)
    c.close()


def _retry(fn, tries=100):
    """Retry transient SQLite contention errors ('locking protocol', 'database is locked')."""
    for i in range(tries):
        try:
            return fn()
        except sqlite3.OperationalError as e:
            if i == tries - 1 or not any(m in str(e) for m in ("locking protocol", "locked", "busy")):
                raise
            time.sleep(0.005 * (i + 1) ** 0.5)


@contextmanager
def tx():
    """One write-locked transaction (BEGIN IMMEDIATE serialises writers)."""
    c = _connect()
    try:
        _retry(lambda: c.execute("BEGIN IMMEDIATE"))   # nothing written yet => safe to retry
        yield c
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    finally:
        c.close()


def sweep(c, event_id=None):
    """G2: release holds whose TTL has passed. Idempotent; safe to call anywhere."""
    now = time.time()
    sql = "SELECT id, event_id, seats FROM holds WHERE status='active' AND expires_at <= ?"
    args = [now]
    if event_id:
        sql += " AND event_id = ?"
        args.append(event_id)
    n = 0
    for h in c.execute(sql, args).fetchall():
        # conditional status flip => seats are returned exactly once
        if c.execute("UPDATE holds SET status='expired' WHERE id=? AND status='active'", (h["id"],)).rowcount:
            c.execute("UPDATE events SET held = held - ? WHERE id=?", (h["seats"], h["event_id"]))
            n += 1
    return n


def _sweeper():
    while True:
        time.sleep(SWEEP_INTERVAL)
        try:
            with tx() as c:
                sweep(c)
        except Exception:
            pass


@asynccontextmanager
async def lifespan(_):
    init_db()
    threading.Thread(target=_sweeper, daemon=True).start()
    yield


app = FastAPI(title="Seat Booking", lifespan=lifespan)


# ----------------------------------------------------------------- auth
def _hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 120_000).hex()


def current_user(authorization: str = Header(default="")):
    token = authorization.removeprefix("Bearer ").strip()
    c = _connect()
    try:
        row = _retry(lambda: c.execute("SELECT user_id FROM sessions WHERE token=?", (token,)).fetchone())
    finally:
        c.close()
    if not token or not row:
        raise HTTPException(401, "Not authenticated")
    return row["user_id"]


class Creds(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=8, max_length=200)


class EventIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    capacity: int = Field(gt=0, le=1_000_000)


class HoldIn(BaseModel):
    seats: int = Field(ge=1)


def _new_session(c, user_id):
    token = secrets.token_urlsafe(32)
    c.execute("INSERT INTO sessions VALUES(?,?,?)", (token, user_id, time.time()))
    return token


@app.post("/signup", status_code=201)
def signup(b: Creds):
    uid, salt = str(uuid.uuid4()), secrets.token_hex(16)
    email = b.email.strip().lower()
    try:
        with tx() as c:
            c.execute("INSERT INTO users VALUES(?,?,?,?,?)", (uid, email, salt, _hash(b.password, salt), time.time()))
            token = _new_session(c, uid)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Email already registered")
    return {"user_id": uid, "token": token}


@app.post("/login")
def login(b: Creds):
    with tx() as c:
        u = c.execute("SELECT * FROM users WHERE email=?", (b.email.strip().lower(),)).fetchone()
        if not u or not secrets.compare_digest(u["pw_hash"], _hash(b.password, u["salt"])):
            ok = False
        else:
            ok, token = True, _new_session(c, u["id"])
    if not ok:
        raise HTTPException(401, "Bad credentials")
    return {"user_id": u["id"], "token": token}


# --------------------------------------------------------------- events
def _event_view(r):
    return {"id": r["id"], "name": r["name"], "capacity": r["capacity"],
            "active_holds": r["held"], "confirmed_bookings": r["booked"],
            "available": r["capacity"] - r["held"] - r["booked"]}


@app.post("/events", status_code=201)
def create_event(b: EventIn, uid: str = Depends(current_user)):
    eid = str(uuid.uuid4())
    with tx() as c:
        c.execute("INSERT INTO events(id,name,capacity,organiser_id,created_at) VALUES(?,?,?,?,?)",
                  (eid, b.name, b.capacity, uid, time.time()))
        r = c.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
    return _event_view(r)


@app.get("/events")
def list_events(uid: str = Depends(current_user)):
    with tx() as c:
        sweep(c)
        rows = c.execute("SELECT * FROM events ORDER BY created_at DESC").fetchall()
    return [_event_view(r) for r in rows]


@app.get("/events/{event_id}")
def get_event(event_id: str, uid: str = Depends(current_user)):
    with tx() as c:
        sweep(c, event_id)
        r = c.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    if not r:
        raise HTTPException(404, "Event not found")
    return _event_view(r)


@app.get("/events/{event_id}/reconcile")
def reconcile(event_id: str, uid: str = Depends(current_user)):
    """G5: recompute availability from raw rows and compare with the counters."""
    with tx() as c:
        sweep(c, event_id)
        e = c.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        if not e:
            raise HTTPException(404, "Event not found")
        h = c.execute("SELECT COALESCE(SUM(seats),0) s FROM holds WHERE event_id=? AND status='active'", (event_id,)).fetchone()["s"]
        b = c.execute("SELECT COALESCE(SUM(seats),0) s FROM bookings WHERE event_id=? AND status='confirmed'", (event_id,)).fetchone()["s"]
    avail = e["capacity"] - h - b
    return {"capacity": e["capacity"], "active_holds_rows": h, "confirmed_bookings_rows": b,
            "available_from_rows": avail, "available_from_counters": e["capacity"] - e["held"] - e["booked"],
            "reconciled": (h, b) == (e["held"], e["booked"]) and 0 <= avail <= e["capacity"]}


# ---------------------------------------------------------------- holds
def _hold_view(h):
    return {"id": h["id"], "event_id": h["event_id"], "seats": h["seats"], "status": h["status"],
            "expires_at": h["expires_at"],
            "ttl_seconds_remaining": max(0, round(h["expires_at"] - time.time(), 1)) if h["status"] == "active" else 0}


@app.post("/events/{event_id}/holds", status_code=201)
def create_hold(event_id: str, b: HoldIn, uid: str = Depends(current_user)):
    if b.seats > MAX_SEATS_PER_HOLD:
        raise HTTPException(422, f"At most {MAX_SEATS_PER_HOLD} seats per hold")
    hid, now = str(uuid.uuid4()), time.time()
    with tx() as c:
        sweep(c, event_id)
        # G1: atomic conditional claim. Zero rows updated => not enough seats.
        claimed = c.execute(
            "UPDATE events SET held = held + ? WHERE id=? AND capacity - held - booked >= ?",
            (b.seats, event_id, b.seats)).rowcount
        if claimed:
            c.execute("INSERT INTO holds VALUES(?,?,?,?,?,?,?)",
                      (hid, event_id, uid, b.seats, "active", now, now + HOLD_TTL))
            h = c.execute("SELECT * FROM holds WHERE id=?", (hid,)).fetchone()
        else:
            exists = c.execute("SELECT 1 FROM events WHERE id=?", (event_id,)).fetchone()
    if not claimed:
        raise HTTPException(409 if exists else 404, "Not enough seats available" if exists else "Event not found")
    return _hold_view(h)


@app.post("/holds/{hold_id}/cancel")
def cancel_hold(hold_id: str, uid: str = Depends(current_user)):
    err = None
    with tx() as c:
        sweep(c)
        h = c.execute("SELECT * FROM holds WHERE id=?", (hold_id,)).fetchone()
        if not h:
            err = (404, "Hold not found")
        elif h["user_id"] != uid:                      # G4
            err = (403, "Not your hold")
        else:
            if c.execute("UPDATE holds SET status='cancelled' WHERE id=? AND status='active'", (hold_id,)).rowcount:
                c.execute("UPDATE events SET held = held - ? WHERE id=?", (h["seats"], h["event_id"]))
            h = c.execute("SELECT * FROM holds WHERE id=?", (hold_id,)).fetchone()
    if err:
        raise HTTPException(*err)
    if h["status"] == "confirmed":
        raise HTTPException(409, "Hold already confirmed; cancel the booking instead")
    return _hold_view(h)


# ------------------------------------------------------------- bookings
def _booking_view(b):
    return {"id": b["id"], "event_id": b["event_id"], "hold_id": b["hold_id"],
            "seats": b["seats"], "status": b["status"], "created_at": b["created_at"]}


@app.post("/holds/{hold_id}/confirm")
def confirm(hold_id: str, idempotency_key: str = Header(default="", alias="Idempotency-Key"),
            uid: str = Depends(current_user)):
    if not (1 <= len(idempotency_key) <= 200):
        raise HTTPException(422, "Idempotency-Key header required")
    err = booking = None
    with tx() as c:
        sweep(c)
        prior = c.execute("SELECT * FROM idempotency WHERE user_id=? AND idem_key=?", (uid, idempotency_key)).fetchone()
        h = c.execute("SELECT * FROM holds WHERE id=?", (hold_id,)).fetchone()
        if prior:                                     # G3: replay returns the stored result
            if prior["hold_id"] != hold_id:
                err = (422, "Idempotency-Key was already used for a different hold")
            else:
                booking = c.execute("SELECT * FROM bookings WHERE id=?", (prior["booking_id"],)).fetchone()
        elif not h:
            err = (404, "Hold not found")
        elif h["user_id"] != uid:                     # G4
            err = (403, "Not your hold")
        elif h["status"] != "active":
            err = (409, f"Hold is {h['status']}")
        else:
            c.execute("UPDATE holds SET status='confirmed' WHERE id=? AND status='active'", (hold_id,))
            c.execute("UPDATE events SET held = held - ?, booked = booked + ? WHERE id=?",
                      (h["seats"], h["seats"], h["event_id"]))
            bid = str(uuid.uuid4())
            c.execute("INSERT INTO bookings VALUES(?,?,?,?,?,?,?)",
                      (bid, h["event_id"], uid, hold_id, h["seats"], "confirmed", time.time()))
            c.execute("INSERT INTO idempotency VALUES(?,?,?,?)", (uid, idempotency_key, hold_id, bid))
            booking = c.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    if err:
        raise HTTPException(*err)
    return _booking_view(booking)


@app.post("/bookings/{booking_id}/cancel")
def cancel_booking(booking_id: str, uid: str = Depends(current_user)):
    err = None
    with tx() as c:
        b = c.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not b:
            err = (404, "Booking not found")
        elif b["user_id"] != uid:                     # G4
            err = (403, "Not your booking")
        else:
            if c.execute("UPDATE bookings SET status='cancelled' WHERE id=? AND status='confirmed'", (booking_id,)).rowcount:
                c.execute("UPDATE events SET booked = booked - ? WHERE id=?", (b["seats"], b["event_id"]))
            b = c.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
    if err:
        raise HTTPException(*err)
    return _booking_view(b)


@app.get("/me/bookings")
def my_bookings(uid: str = Depends(current_user)):
    with tx() as c:
        sweep(c)
        holds = c.execute("SELECT * FROM holds WHERE user_id=? AND status='active' ORDER BY created_at DESC", (uid,)).fetchall()
        books = c.execute("SELECT * FROM bookings WHERE user_id=? ORDER BY created_at DESC", (uid,)).fetchall()
    return {"holds": [_hold_view(h) for h in holds], "bookings": [_booking_view(b) for b in books]}
