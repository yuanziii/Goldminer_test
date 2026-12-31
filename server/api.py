#!/usr/bin/env python3
"""夺金矿坑 账号与战绩服务：只用 Python 标准库。监听 127.0.0.1:8787，由 Caddy 转发 /api/*。"""
import hashlib, hmac, json, os, re, secrets, sqlite3, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = os.environ.get('GOLD_DB', '/var/lib/goldapi/game.db')
PORT = int(os.environ.get('GOLD_PORT', '8787'))
ORIGINS = {'https://yuanbaogaming.com', 'https://www.yuanbaogaming.com', 'https://47-238-70-73.sslip.io', 'https://yuanziii.github.io'}
REWARDS = {'spider', 'h_croc'}
PRICES = {'marmot': 300, 'hog': 200,
          'h_gold': 150, 'h_wood': 150, 'h_water': 150, 'h_fire': 150, 'h_earth': 150,
          'h_strong': 250, 'h_princess': 250, 'h_pharaoh': 250, 'h_thief': 250, 'h_blaster': 250, 'h_fisher': 250, 'h_gambler': 250, 'h_santa': 250}  # 金币价格，要和网页里的 PET_PRICE 一致
PET_RATE = 50  # 每 1000 关里有几关会出现宠物，要和网页里的 PET_RATE 一致
M32 = 0xffffffff


def imul(a, b):
    return ((a & M32) * (b & M32)) & M32


def jhash(s):
    """和网页里的 hash() 算出同一个数，用来核对这一局是不是真的会出宠物。"""
    u = s.encode('utf-16-le')
    cu = [u[i] | u[i + 1] << 8 for i in range(0, len(u), 2)]
    h = (1779033703 ^ len(cu)) & M32
    for c in cu:
        h = imul(h ^ c, 3432918353)
        h = ((h << 13) | (h >> 19)) & M32
    h = imul(h ^ (h >> 16), 2246822507)
    h = imul(h ^ (h >> 13), 3266489909)
    return (h ^ (h >> 16)) & M32


CAPS = {'steal': 10 ** 6, 'earn': 10 ** 7, 'bug': 200, 'skull': 200, 'boom': 1000, 'ice': 60, 'net5': 60}
CHARS = {'santa', 'strong', 'princess', 'pharaoh', 'thief', 'blaster', 'fisher', 'gambler'}
NAME_RE = re.compile(r'^[0-9A-Za-z_\u4e00-\u9fff]{2,12}$')
lock = threading.Lock()
# 安全线：同时联机的人数上限。想临时改，把数字写进 CAP_FILE 就行，不用重启。
CAP_DEFAULT = int(os.environ.get('GOLD_CAP', '120'))
CAP_FILE = os.path.join(os.path.dirname(DB), 'cap')
gate_in = {}     # uid -> 最近一次心跳
gate_q = {}      # uid -> 最近一次心跳（dict 保持先来后到）


def cap_now():
    try:
        with open(CAP_FILE) as f:
            return max(1, min(5000, int(f.read().strip())))
    except Exception:
        return CAP_DEFAULT


def gate(uid, leave):
    now = time.time()
    with lock:
        for k in [k for k, t in gate_in.items() if now - t > 45]:
            del gate_in[k]
        for k in [k for k, t in gate_q.items() if now - t > 15]:
            del gate_q[k]
        cap = cap_now()
        if leave:
            gate_in.pop(uid, None)
            gate_q.pop(uid, None)
        elif uid in gate_in:
            gate_in[uid] = now
        else:
            gate_q[uid] = now
        while gate_q and len(gate_in) < cap:
            k = next(iter(gate_q))
            del gate_q[k]
            gate_in[k] = now
        inside = uid in gate_in
        pos = 0 if inside or leave else list(gate_q).index(uid) + 1
        return {'ok': True, 'in': inside, 'pos': pos, 'wait': len(gate_q), 'on': len(gate_in), 'cap': cap}
fails = {}  # ip -> [timestamps]


def db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('PRAGMA foreign_keys=ON')
    return c


def init():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, lname TEXT NOT NULL UNIQUE,
            salt BLOB NOT NULL, pw BLOB NOT NULL, created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(th TEXT PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users(id), created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS results(id INTEGER PRIMARY KEY, mid TEXT NOT NULL, uid INTEGER NOT NULL REFERENCES users(id),
            mode TEXT NOT NULL, nl INTEGER NOT NULL, ch TEXT NOT NULL, score INTEGER NOT NULL, rank INTEGER NOT NULL,
            n INTEGER NOT NULL, won INTEGER NOT NULL, ts INTEGER NOT NULL, UNIQUE(mid, uid));
        CREATE INDEX IF NOT EXISTS results_uid ON results(uid);
        CREATE TABLE IF NOT EXISTS level_log(mid TEXT NOT NULL, uid INTEGER NOT NULL, lv INTEGER NOT NULL, earn INTEGER NOT NULL, coins INTEGER NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(mid, uid, lv));
        CREATE TABLE IF NOT EXISTS pets(uid INTEGER NOT NULL REFERENCES users(id), k TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(uid, k));
        CREATE TABLE IF NOT EXISTS pet_log(mid TEXT NOT NULL, uid INTEGER NOT NULL, k TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(mid, uid, k));
        CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, k TEXT NOT NULL, price INTEGER NOT NULL, ts INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS totals(uid INTEGER NOT NULL REFERENCES users(id), k TEXT NOT NULL, v INTEGER NOT NULL, PRIMARY KEY(uid, k));
        ''')


def hash_pw(pw, salt):
    return hashlib.scrypt(pw.encode('utf8'), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


def stats_for(c, uid):
    rows = c.execute('SELECT ch, COUNT(*) g, SUM(won) w, MAX(score) best FROM results WHERE uid=? GROUP BY ch', (uid,)).fetchall()
    heroes = {r['ch']: {'games': r['g'], 'wins': r['w'] or 0, 'best': r['best'] or 0} for r in rows}
    g = sum(h['games'] for h in heroes.values())
    w = sum(h['wins'] for h in heroes.values())
    recent = [dict(r) for r in c.execute('SELECT mode, nl, ch, score, rank, n, won, ts FROM results WHERE uid=? ORDER BY ts DESC LIMIT 10', (uid,))]
    totals = {r['k']: r['v'] for r in c.execute('SELECT k, v FROM totals WHERE uid=?', (uid,))}
    pets = {r['k']: r['n'] for r in c.execute('SELECT k, n FROM pets WHERE uid=?', (uid,))}
    return {'totals': totals, 'coins': totals.get('coins', 0), 'pets': pets, 'games': g, 'wins': w, 'best': max([h['best'] for h in heroes.values()] or [0]), 'heroes': heroes, 'recent': recent}


class H(BaseHTTPRequestHandler):
    server_version = 'goldapi'
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def ip(self):
        return (self.headers.get('X-Forwarded-For') or self.client_address[0]).split(',')[0].strip()

    def out(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf8')
        self.send_response(code)
        o = self.headers.get('Origin')
        if o in ORIGINS:
            self.send_header('Access-Control-Allow-Origin', o)
            self.send_header('Vary', 'Origin')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')
            self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
            self.send_header('Access-Control-Max-Age', '86400')
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n <= 0 or n > 4096:
            return None
        try:
            d = json.loads(self.rfile.read(n).decode('utf8'))
            return d if isinstance(d, dict) else None
        except Exception:
            return None

    def user(self, c):
        a = self.headers.get('Authorization') or ''
        if not a.startswith('Bearer '):
            return None
        th = hashlib.sha256(a[7:].encode()).hexdigest()
        return c.execute('SELECT u.id, u.name FROM sessions s JOIN users u ON u.id=s.uid WHERE s.th=?', (th,)).fetchone()

    def throttled(self):
        now = time.time()
        with lock:
            v = [t for t in fails.get(self.ip(), []) if now - t < 600]
            fails[self.ip()] = v
            return len(v) >= 10

    def fail(self):
        with lock:
            fails.setdefault(self.ip(), []).append(time.time())

    def session(self, c, uid, name):
        tok = secrets.token_urlsafe(32)
        c.execute('INSERT INTO sessions(th, uid, created) VALUES(?,?,?)', (hashlib.sha256(tok.encode()).hexdigest(), uid, int(time.time())))
        return {'ok': True, 'token': tok, 'user': name}

    def do_OPTIONS(self):
        self.out(204 if False else 200, {})

    def do_GET(self):
        p = self.path.split('?')[0]
        try:
            with db() as c:
                if p == '/api/me':
                    u = self.user(c)
                    if not u:
                        return self.out(401, {'ok': False, 'err': 'auth'})
                    return self.out(200, {'ok': True, 'user': u['name'], 'stats': stats_for(c, u['id'])})
                if p == '/api/leaderboard':
                    m = re.search(r'[?&]ch=([a-z]+)', self.path)
                    ch = m.group(1) if m and m.group(1) in CHARS else None
                    rows = c.execute('''SELECT u.name, COUNT(*) g, SUM(r.won) w, MAX(r.score) best FROM results r JOIN users u ON u.id=r.uid
                        WHERE (? IS NULL OR r.ch=?) GROUP BY r.uid ORDER BY w DESC, (w*1.0/g) DESC, best DESC LIMIT 30''', (ch, ch)).fetchall()
                    return self.out(200, {'ok': True, 'top': [{'name': r['name'], 'games': r['g'], 'wins': r['w'] or 0, 'best': r['best'] or 0} for r in rows]})
                if p == '/api/health':
                    with lock:
                        return self.out(200, {'ok': True, 'on': len(gate_in), 'wait': len(gate_q), 'cap': cap_now()})
        except Exception:
            return self.out(500, {'ok': False, 'err': 'server'})
        self.out(404, {'ok': False, 'err': 'notfound'})

    def do_POST(self):
        p = self.path.split('?')[0]
        d = self.body()
        if d is None:
            return self.out(400, {'ok': False, 'err': 'bad'})
        try:
            if p in ('/api/register', '/api/login'):
                name, pw = d.get('u'), d.get('p')
                if not isinstance(name, str) or not isinstance(pw, str):
                    return self.out(400, {'ok': False, 'err': 'bad'})
                name = name.strip()
                if self.throttled():
                    return self.out(429, {'ok': False, 'err': 'slow'})
                if p == '/api/register':
                    if not NAME_RE.match(name):
                        return self.out(400, {'ok': False, 'err': 'name'})
                    if not 6 <= len(pw) <= 64:
                        return self.out(400, {'ok': False, 'err': 'pw'})
                    salt = os.urandom(16)
                    h = hash_pw(pw, salt)
                    with db() as c:
                        try:
                            cur = c.execute('INSERT INTO users(name, lname, salt, pw, created) VALUES(?,?,?,?,?)', (name, name.lower(), salt, h, int(time.time())))
                        except sqlite3.IntegrityError:
                            self.fail()
                            return self.out(409, {'ok': False, 'err': 'taken'})
                        return self.out(200, self.session(c, cur.lastrowid, name))
                with db() as c:
                    u = c.execute('SELECT id, name, salt, pw FROM users WHERE lname=?', (name.lower(),)).fetchone()
                    ok = bool(u) and len(pw) <= 64 and hmac.compare_digest(hash_pw(pw, u['salt']), u['pw'])
                    if not ok:
                        self.fail()
                        return self.out(401, {'ok': False, 'err': 'cred'})
                    return self.out(200, self.session(c, u['id'], u['name']))
            if p == '/api/logout':
                a = self.headers.get('Authorization') or ''
                with db() as c:
                    c.execute('DELETE FROM sessions WHERE th=?', (hashlib.sha256(a[7:].encode()).hexdigest(),))
                return self.out(200, {'ok': True})
            if p == '/api/gate':
                with db() as c:
                    u = self.user(c)
                if not u:
                    return self.out(401, {'ok': False, 'err': 'auth'})
                return self.out(200, gate(u['id'], d.get('leave') is True))
            if p == '/api/buy':
                with db() as c:
                    u = self.user(c)
                    if not u:
                        return self.out(401, {'ok': False, 'err': 'auth'})
                    k = d.get('k')
                    if k not in PRICES:
                        return self.out(400, {'ok': False, 'err': 'bad'})
                    c.execute('BEGIN IMMEDIATE')
                    if c.execute('SELECT 1 FROM pets WHERE uid=? AND k=?', (u['id'], k)).fetchone():
                        return self.out(409, {'ok': False, 'err': 'owned'})
                    row = c.execute("SELECT v FROM totals WHERE uid=? AND k='coins'", (u['id'],)).fetchone()
                    have = row['v'] if row else 0
                    if have < PRICES[k]:
                        return self.out(402, {'ok': False, 'err': 'poor', 'coins': have})
                    c.execute("UPDATE totals SET v=v-? WHERE uid=? AND k='coins'", (PRICES[k], u['id']))
                    c.execute('INSERT INTO pets(uid, k, n) VALUES(?,?,1)', (u['id'], k))
                    c.execute('INSERT INTO purchases(uid, k, price, ts) VALUES(?,?,?,?)', (u['id'], k, PRICES[k], int(time.time())))
                    return self.out(200, {'ok': True, 'coins': have - PRICES[k], 'pets': {r['k']: r['n'] for r in c.execute('SELECT k, n FROM pets WHERE uid=?', (u['id'],))}})
            if p == '/api/reward':
                # 闯关通关奖励：客户端自己报的，只发清单里的东西，每样一份
                with db() as c:
                    u = self.user(c)
                    if not u:
                        return self.out(401, {'ok': False, 'err': 'auth'})
                    k = d.get('k')
                    if not isinstance(k, str) or k not in REWARDS:
                        return self.out(400, {'ok': False, 'err': 'bad'})
                    c.execute('INSERT INTO pets(uid, k, n) VALUES(?,?,1) ON CONFLICT(uid, k) DO NOTHING', (u['id'], k))
                    return self.out(200, {'ok': True, 'pets': {r['k']: r['n'] for r in c.execute('SELECT k, n FROM pets WHERE uid=?', (u['id'],))}})
            if p in ('/api/level', '/api/pet'):
                with db() as c:
                    u = self.user(c)
                    if not u:
                        return self.out(401, {'ok': False, 'err': 'auth'})
                    mid = str(d.get('mid'))[:40]
                    if not re.match(r'^[0-9A-Za-z#_.-]{4,40}$', mid):
                        return self.out(400, {'ok': False, 'err': 'bad'})
                    now = int(time.time())
                    if p == '/api/level':
                        lv, earn = d.get('lv'), d.get('earn')
                        if not (isinstance(lv, int) and isinstance(earn, int) and not isinstance(earn, bool) and 1 <= lv <= 9 and 0 <= earn <= 300000):
                            return self.out(400, {'ok': False, 'err': 'bad'})
                        add = earn // 100
                        cur = c.execute('INSERT OR IGNORE INTO level_log(mid, uid, lv, earn, coins, ts) VALUES(?,?,?,?,?,?)', (mid, u['id'], lv, earn, add, now))
                        if cur.rowcount == 1 and add > 0:
                            c.execute("INSERT INTO totals(uid, k, v) VALUES(?, 'coins', ?) ON CONFLICT(uid, k) DO UPDATE SET v=v+excluded.v", (u['id'], add))
                        else:
                            add = 0
                        row = c.execute("SELECT v FROM totals WHERE uid=? AND k='coins'", (u['id'],)).fetchone()
                        return self.out(200, {'ok': True, 'added': add, 'coins': row['v'] if row else 0})
                    k, lv = d.get('k'), d.get('lv')
                    if k != 'deer' or not (isinstance(lv, int) and not isinstance(lv, bool) and 1 <= lv <= 9):
                        return self.out(400, {'ok': False, 'err': 'bad'})
                    key = mid + '#' + str(lv)   # 按关算：这一关该不该出麋鹿，服务器自己再算一遍
                    iid = d.get('iid')
                    if iid is None:
                        if jhash(key + '#pet') % 1000 >= PET_RATE:
                            return self.out(400, {'ok': False, 'err': 'bad'})
                    else:
                        # 圣诞老人从袜子、礼盒里开出来的：5%，同样由对局号、关卡、物件编号决定
                        if not (isinstance(iid, int) and not isinstance(iid, bool) and 0 <= iid <= 300) or jhash(key + '#santa' + str(iid)) % 100 >= 5:
                            return self.out(400, {'ok': False, 'err': 'bad'})
                        key = key + '#' + str(iid)
                    cur = c.execute('INSERT OR IGNORE INTO pet_log(mid, uid, k, ts) VALUES(?,?,?,?)', (key[:48], u['id'], k, now))
                    if cur.rowcount == 1:
                        c.execute('INSERT INTO pets(uid, k, n) VALUES(?,?,1) ON CONFLICT(uid, k) DO UPDATE SET n=n+1', (u['id'], k))
                    return self.out(200, {'ok': True, 'pets': {r['k']: r['n'] for r in c.execute('SELECT k, n FROM pets WHERE uid=?', (u['id'],))}})
            if p == '/api/match':
                with db() as c:
                    u = self.user(c)
                    if not u:
                        return self.out(401, {'ok': False, 'err': 'auth'})
                    try:
                        mid = str(d.get('mid'))[:40]
                        mode = d.get('mode')
                        nl, score, rank, n = int(d.get('nl')), int(d.get('score')), int(d.get('rank')), int(d.get('n'))
                        ch, won = d.get('ch'), 1 if d.get('won') is True else 0
                    except Exception:
                        return self.out(400, {'ok': False, 'err': 'bad'})
                    if not (re.match(r'^[0-9A-Za-z#_.-]{4,40}$', mid) and mode in ('ffa', 'team') and nl in (3, 5, 9) and ch in CHARS
                            and 2 <= n <= 4 and 1 <= rank <= n and 0 <= score <= 10 ** 7 and not (won and mode == 'ffa' and rank != 1)):
                        return self.out(400, {'ok': False, 'err': 'bad'})
                    cur = c.execute('INSERT OR IGNORE INTO results(mid, uid, mode, nl, ch, score, rank, n, won, ts) VALUES(?,?,?,?,?,?,?,?,?,?)',
                                    (mid, u['id'], mode, nl, ch, score, rank, n, won, int(time.time())))
                    st = d.get('st')
                    if cur.rowcount == 1 and isinstance(st, dict):
                        for k, cap in CAPS.items():
                            v = st.get(k)
                            if isinstance(v, int) and not isinstance(v, bool) and 0 < v:
                                c.execute('INSERT INTO totals(uid, k, v) VALUES(?,?,?) ON CONFLICT(uid, k) DO UPDATE SET v=v+excluded.v', (u['id'], k, min(v, cap)))
                    return self.out(200, {'ok': True, 'stats': stats_for(c, u['id'])})
        except Exception:
            return self.out(500, {'ok': False, 'err': 'server'})
        self.out(404, {'ok': False, 'err': 'notfound'})


if __name__ == '__main__':
    init()
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
