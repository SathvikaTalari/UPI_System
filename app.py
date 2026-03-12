"""
UPI Financial Transaction System
Flask + SQLite3 Application
"""

import sqlite3
import uuid
import random
import hashlib
import secrets
import os
from datetime import datetime, timedelta
from functools import wraps
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, jsonify, g
)
from werkzeug.security import generate_password_hash, check_password_hash

# ─────────────────────────── App Config ────────────────────────────
app = Flask(__name__)
app.secret_key = secrets.token_hex(32)
DATABASE = os.path.join(os.path.dirname(__file__), 'instance', 'upi.db')

# ─────────────────────────── DB Helpers ────────────────────────────
def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db

@app.teardown_appcontext
def close_db(error):
    db = g.pop('db', None)
    if db is not None:
        db.close()

def query_db(query, args=(), one=False, commit=False):
    db = get_db()
    cur = db.execute(query, args)
    if commit:
        db.commit()
        return cur.lastrowid
    rv = cur.fetchall()
    return (rv[0] if rv else None) if one else rv

# ─────────────────────────── Init DB ───────────────────────────────
def init_db():
    os.makedirs(os.path.dirname(DATABASE), exist_ok=True)
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL,
            email       TEXT UNIQUE NOT NULL,
            phone       TEXT UNIQUE NOT NULL,
            upi_id      TEXT UNIQUE NOT NULL,
            password    TEXT NOT NULL,
            upi_pin     TEXT NOT NULL,
            balance     REAL DEFAULT 10000.0,
            is_admin    INTEGER DEFAULT 0,
            is_active   INTEGER DEFAULT 1,
            avatar_color TEXT DEFAULT '#6C63FF',
            created_at  TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS bank_accounts (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL,
            bank_name   TEXT NOT NULL,
            account_no  TEXT NOT NULL,
            ifsc        TEXT NOT NULL,
            account_type TEXT DEFAULT 'Savings',
            is_primary  INTEGER DEFAULT 0,
            linked_at   TEXT DEFAULT (datetime('now')),
            FOREIGN KEY(user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            txn_id          TEXT UNIQUE NOT NULL,
            sender_id       INTEGER NOT NULL,
            receiver_id     INTEGER,
            sender_upi      TEXT NOT NULL,
            receiver_upi    TEXT,
            amount          REAL NOT NULL,
            note            TEXT,
            status          TEXT DEFAULT 'PENDING',
            txn_type        TEXT DEFAULT 'TRANSFER',
            failure_reason  TEXT,
            created_at      TEXT DEFAULT (datetime('now')),
            FOREIGN KEY(sender_id) REFERENCES users(id),
            FOREIGN KEY(receiver_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS otp_store (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            phone       TEXT NOT NULL,
            otp         TEXT NOT NULL,
            purpose     TEXT NOT NULL,
            expires_at  TEXT NOT NULL,
            used        INTEGER DEFAULT 0,
            created_at  TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL,
            token       TEXT UNIQUE NOT NULL,
            created_at  TEXT DEFAULT (datetime('now')),
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
    """)

    # Create default admin if not exists
    admin = conn.execute("SELECT id FROM users WHERE email='admin@upi.com'").fetchone()
    if not admin:
        admin_pin = generate_password_hash("123456")
        admin_pass = generate_password_hash("Admin@123")
        conn.execute("""
            INSERT INTO users (name, email, phone, upi_id, password, upi_pin, balance, is_admin, avatar_color)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, ("Admin", "admin@upi.com", "9999999999", "admin@upi", admin_pass, admin_pin, 999999.0, 1, '#FF4757'))
        conn.commit()

    # Create demo user if not exists
    demo = conn.execute("SELECT id FROM users WHERE email='demo@upi.com'").fetchone()
    if not demo:
        demo_pin = generate_password_hash("1234")
        demo_pass = generate_password_hash("Demo@123")
        conn.execute("""
            INSERT INTO users (name, email, phone, upi_id, password, upi_pin, balance, avatar_color)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, ("Demo User", "demo@upi.com", "9876543210", "demo@upi", demo_pass, demo_pin, 50000.0, '#2ED573'))
        conn.commit()

    conn.close()
    print("✅ Database initialized")

# ─────────────────────────── Auth Helpers ──────────────────────────
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login to continue.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        user = query_db("SELECT * FROM users WHERE id=?", [session['user_id']], one=True)
        if not user or not user['is_admin']:
            flash('Admin access required.', 'danger')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated

def current_user():
    if 'user_id' in session:
        return query_db("SELECT * FROM users WHERE id=?", [session['user_id']], one=True)
    return None

@app.context_processor
def inject_current_user():
    return dict(current_user=current_user)

def generate_txn_id():
    ts = datetime.now().strftime('%Y%m%d%H%M%S')
    rand = secrets.token_hex(4).upper()
    return f"TXN{ts}{rand}"

def generate_otp():
    return str(random.randint(100000, 999999))

COLORS = ['#6C63FF', '#FF4757', '#2ED573', '#FFA502', '#1E90FF', '#FF6B81', '#7BED9F', '#ECCC68']

# ─────────────────────────── Routes ────────────────────────────────

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return render_template('index.html')

# ── REGISTRATION ──
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name    = request.form.get('name', '').strip()
        email   = request.form.get('email', '').strip().lower()
        phone   = request.form.get('phone', '').strip()
        upi_id  = request.form.get('upi_id', '').strip().lower()
        password= request.form.get('password', '')
        pin     = request.form.get('upi_pin', '')

        # Validations
        if not all([name, email, phone, upi_id, password, pin]):
            return jsonify(success=False, msg="All fields are required.")
        if len(phone) != 10 or not phone.isdigit():
            return jsonify(success=False, msg="Phone must be 10 digits.")
        if len(pin) != 4 or not pin.isdigit():
            return jsonify(success=False, msg="UPI PIN must be 4 digits.")
        if len(password) < 6:
            return jsonify(success=False, msg="Password must be at least 6 characters.")
        if '@' not in upi_id:
            upi_id = upi_id + '@upi'

        existing_email = query_db("SELECT id FROM users WHERE email=?", [email], one=True)
        existing_phone = query_db("SELECT id FROM users WHERE phone=?", [phone], one=True)
        existing_upi   = query_db("SELECT id FROM users WHERE upi_id=?", [upi_id], one=True)
        if existing_email:
            return jsonify(success=False, msg="This email is already registered.")
        if existing_phone:
            return jsonify(success=False, msg="This phone number is already registered.")
        if existing_upi:
            return jsonify(success=False, msg=f"UPI ID '{upi_id}' is already taken. Try another.")

        initial_balance = float(request.form.get('initial_balance', 10000))
        if initial_balance < 0 or initial_balance > 1000000:
            initial_balance = 10000

        color = request.form.get("avatar_color", "").strip() or random.choice(COLORS)
        hashed_pw  = generate_password_hash(password)
        hashed_pin = generate_password_hash(pin)

        new_id = query_db("""
            INSERT INTO users (name, email, phone, upi_id, password, upi_pin, balance, avatar_color)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, [name, email, phone, upi_id, hashed_pw, hashed_pin, initial_balance, color], commit=True)

        # Auto-login after registration
        session.permanent = True
        session['user_id']     = new_id
        session['user_name']   = name
        session['is_admin']    = False
        session['avatar_color'] = color

        return jsonify(success=True, msg=f"Welcome to PayFlow, {name}! 🎉", redirect=url_for('dashboard'))

    return render_template('register.html')

# ── OTP ──
@app.route('/send-otp', methods=['POST'])
def send_otp():
    phone = request.form.get('phone', '').strip()
    purpose = request.form.get('purpose', 'login')

    if len(phone) != 10 or not phone.isdigit():
        return jsonify(success=False, msg="Invalid phone number.")

    otp = generate_otp()
    expires = (datetime.now() + timedelta(minutes=5)).strftime('%Y-%m-%d %H:%M:%S')

    query_db("UPDATE otp_store SET used=1 WHERE phone=? AND purpose=?", [phone, purpose], commit=True)
    query_db("INSERT INTO otp_store (phone, otp, purpose, expires_at) VALUES (?, ?, ?, ?)",
             [phone, otp, purpose, expires], commit=True)

    # Simulate OTP (in real app, send via SMS)
    print(f"📱 OTP for {phone}: {otp}")
    return jsonify(success=True, msg=f"OTP sent! (Demo: {otp})", otp=otp)

@app.route('/verify-otp', methods=['POST'])
def verify_otp():
    phone = request.form.get('phone', '').strip()
    otp   = request.form.get('otp', '').strip()
    purpose = request.form.get('purpose', 'login')

    record = query_db("""
        SELECT * FROM otp_store
        WHERE phone=? AND otp=? AND purpose=? AND used=0
        ORDER BY id DESC LIMIT 1
    """, [phone, otp, purpose], one=True)

    if not record:
        return jsonify(success=False, msg="Invalid OTP.")
    if datetime.now() > datetime.strptime(record['expires_at'], '%Y-%m-%d %H:%M:%S'):
        return jsonify(success=False, msg="OTP expired. Request a new one.")

    query_db("UPDATE otp_store SET used=1 WHERE id=?", [record['id']], commit=True)
    return jsonify(success=True, msg="OTP verified successfully!")

# ── LOGIN ──
@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        email    = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        user = query_db("SELECT * FROM users WHERE email=?", [email], one=True)
        if not user or not check_password_hash(user['password'], password):
            return jsonify(success=False, msg="Invalid email or password.")
        if not user['is_active']:
            return jsonify(success=False, msg="Account is deactivated. Contact admin.")

        session.permanent = True
        session['user_id'] = user['id']
        session['user_name'] = user['name']
        session['is_admin'] = bool(user['is_admin'])
        session['avatar_color'] = user['avatar_color'] or '#6C63FF'

        redir = url_for('admin_dashboard') if user['is_admin'] else url_for('dashboard')
        return jsonify(success=True, msg=f"Welcome back, {user['name']}!", redirect=redir)

    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully.', 'info')
    return redirect(url_for('login'))

# ── DASHBOARD ──
@app.route('/dashboard')
@login_required
def dashboard():
    user = current_user()
    if not user:
        return redirect(url_for('logout'))

    # Recent transactions
    txns = query_db("""
        SELECT t.*, 
               s.name as sender_name, s.upi_id as s_upi,
               r.name as receiver_name, r.upi_id as r_upi
        FROM transactions t
        LEFT JOIN users s ON t.sender_id = s.id
        LEFT JOIN users r ON t.receiver_id = r.id
        WHERE t.sender_id=? OR t.receiver_id=?
        ORDER BY t.created_at DESC LIMIT 10
    """, [user['id'], user['id']])

    banks = query_db("SELECT * FROM bank_accounts WHERE user_id=?", [user['id']])

    # Stats
    sent = query_db("SELECT COALESCE(SUM(amount),0) as total FROM transactions WHERE sender_id=? AND status='SUCCESS'", [user['id']], one=True)
    received = query_db("SELECT COALESCE(SUM(amount),0) as total FROM transactions WHERE receiver_id=? AND status='SUCCESS'", [user['id']], one=True)
    txn_count = query_db("SELECT COUNT(*) as cnt FROM transactions WHERE sender_id=? OR receiver_id=?", [user['id'], user['id']], one=True)

    return render_template('dashboard.html',
        user=user, txns=txns, banks=banks,
        total_sent=sent['total'], total_received=received['total'],
        txn_count=txn_count['cnt']
    )

# ── PROFILE ──
@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    user = current_user()
    if request.method == 'POST':
        name  = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        color = request.form.get('avatar_color', user['avatar_color'])

        if not name or not email:
            return jsonify(success=False, msg="Name and email are required.")

        existing = query_db("SELECT id FROM users WHERE email=? AND id!=?", [email, user['id']], one=True)
        if existing:
            return jsonify(success=False, msg="Email already in use.")

        query_db("UPDATE users SET name=?, email=?, avatar_color=? WHERE id=?",
                 [name, email, color, user['id']], commit=True)
        session['user_name'] = name
        return jsonify(success=True, msg="Profile updated successfully!")

    return render_template('profile.html', user=user)

@app.route('/change-password', methods=['POST'])
@login_required
def change_password():
    user = current_user()
    old_pw  = request.form.get('old_password', '')
    new_pw  = request.form.get('new_password', '')
    conf_pw = request.form.get('confirm_password', '')

    if not check_password_hash(user['password'], old_pw):
        return jsonify(success=False, msg="Current password is incorrect.")
    if len(new_pw) < 6:
        return jsonify(success=False, msg="New password must be at least 6 characters.")
    if new_pw != conf_pw:
        return jsonify(success=False, msg="Passwords do not match.")

    query_db("UPDATE users SET password=? WHERE id=?",
             [generate_password_hash(new_pw), user['id']], commit=True)
    return jsonify(success=True, msg="Password changed successfully!")

@app.route('/change-pin', methods=['POST'])
@login_required
def change_pin():
    user = current_user()
    old_pin = request.form.get('old_pin', '')
    new_pin = request.form.get('new_pin', '')

    if not check_password_hash(user['upi_pin'], old_pin):
        return jsonify(success=False, msg="Current PIN is incorrect.")
    if len(new_pin) != 4 or not new_pin.isdigit():
        return jsonify(success=False, msg="New PIN must be 4 digits.")

    query_db("UPDATE users SET upi_pin=? WHERE id=?",
             [generate_password_hash(new_pin), user['id']], commit=True)
    return jsonify(success=True, msg="UPI PIN changed successfully!")

# ── BANK ACCOUNT ──
@app.route('/link-bank', methods=['POST'])
@login_required
def link_bank():
    user = current_user()
    bank_name   = request.form.get('bank_name', '').strip()
    account_no  = request.form.get('account_no', '').strip()
    ifsc        = request.form.get('ifsc', '').strip().upper()
    account_type= request.form.get('account_type', 'Savings')
    is_primary  = 1 if request.form.get('is_primary') == '1' else 0

    if not all([bank_name, account_no, ifsc]):
        return jsonify(success=False, msg="All bank fields are required.")
    if len(account_no) < 9 or len(account_no) > 18:
        return jsonify(success=False, msg="Account number must be 9-18 digits.")
    if len(ifsc) != 11:
        return jsonify(success=False, msg="IFSC code must be 11 characters.")

    existing = query_db("SELECT id FROM bank_accounts WHERE account_no=? AND user_id=?",
                        [account_no, user['id']], one=True)
    if existing:
        return jsonify(success=False, msg="Account already linked.")

    if is_primary:
        query_db("UPDATE bank_accounts SET is_primary=0 WHERE user_id=?", [user['id']], commit=True)

    query_db("""
        INSERT INTO bank_accounts (user_id, bank_name, account_no, ifsc, account_type, is_primary)
        VALUES (?, ?, ?, ?, ?, ?)
    """, [user['id'], bank_name, account_no, ifsc, account_type, is_primary], commit=True)

    return jsonify(success=True, msg=f"{bank_name} account linked successfully!")

@app.route('/delete-bank/<int:bank_id>', methods=['POST'])
@login_required
def delete_bank(bank_id):
    user = current_user()
    query_db("DELETE FROM bank_accounts WHERE id=? AND user_id=?", [bank_id, user['id']], commit=True)
    return jsonify(success=True, msg="Bank account removed.")

# ── PAYMENT ──
@app.route('/send-money', methods=['GET', 'POST'])
@login_required
def send_money():
    user = current_user()
    if request.method == 'POST':
        receiver_upi = request.form.get('receiver_upi', '').strip().lower()
        amount_str   = request.form.get('amount', '0')
        note         = request.form.get('note', '').strip()
        pin          = request.form.get('pin', '')

        # Validations
        try:
            amount = float(amount_str)
        except ValueError:
            return jsonify(success=False, msg="Invalid amount.")

        if amount <= 0:
            return jsonify(success=False, msg="Amount must be greater than 0.")
        if amount > 100000:
            return jsonify(success=False, msg="Maximum transaction limit is ₹1,00,000.")
        if receiver_upi == user['upi_id']:
            return jsonify(success=False, msg="Cannot send money to yourself.")

        # PIN verification
        if not check_password_hash(user['upi_pin'], pin):
            txn_id = generate_txn_id()
            query_db("""
                INSERT INTO transactions (txn_id, sender_id, receiver_id, sender_upi, receiver_upi,
                    amount, note, status, failure_reason)
                VALUES (?, ?, NULL, ?, ?, ?, ?, 'FAILED', 'Wrong PIN')
            """, [txn_id, user['id'], user['upi_id'], receiver_upi, amount, note], commit=True)
            return jsonify(success=False, msg="Incorrect UPI PIN. Transaction failed.")

        # Check receiver
        receiver = query_db("SELECT * FROM users WHERE upi_id=?", [receiver_upi], one=True)
        if not receiver:
            txn_id = generate_txn_id()
            query_db("""
                INSERT INTO transactions (txn_id, sender_id, receiver_id, sender_upi, receiver_upi,
                    amount, note, status, failure_reason)
                VALUES (?, ?, NULL, ?, ?, ?, ?, 'FAILED', 'Receiver not found')
            """, [txn_id, user['id'], user['upi_id'], receiver_upi, amount, note], commit=True)
            return jsonify(success=False, msg="UPI ID not found. Transaction failed.")

        # Balance check
        if user['balance'] < amount:
            txn_id = generate_txn_id()
            query_db("""
                INSERT INTO transactions (txn_id, sender_id, receiver_id, sender_upi, receiver_upi,
                    amount, note, status, failure_reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'FAILED', 'Insufficient balance')
            """, [txn_id, user['id'], receiver['id'], user['upi_id'], receiver_upi, amount, note], commit=True)
            return jsonify(success=False, msg=f"Insufficient balance. Available: ₹{user['balance']:.2f}")

        # Execute transaction
        txn_id = generate_txn_id()
        db = get_db()
        try:
            db.execute("UPDATE users SET balance=balance-? WHERE id=?", [amount, user['id']])
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", [amount, receiver['id']])
            db.execute("""
                INSERT INTO transactions (txn_id, sender_id, receiver_id, sender_upi, receiver_upi,
                    amount, note, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'SUCCESS')
            """, [txn_id, user['id'], receiver['id'], user['upi_id'], receiver_upi, amount, note])
            db.commit()
        except Exception as e:
            db.rollback()
            return jsonify(success=False, msg=f"Transaction failed: {str(e)}")

        new_balance = query_db("SELECT balance FROM users WHERE id=?", [user['id']], one=True)
        return jsonify(
            success=True,
            msg=f"₹{amount:.2f} sent to {receiver['name']} successfully!",
            txn_id=txn_id,
            new_balance=f"{new_balance['balance']:.2f}",
            receiver_name=receiver['name']
        )

    return render_template('send_money.html', user=user)

@app.route('/lookup-upi', methods=['POST'])
@login_required
def lookup_upi():
    upi_id = request.form.get('upi_id', '').strip().lower()
    user = query_db("SELECT name, upi_id FROM users WHERE upi_id=?", [upi_id], one=True)
    if user:
        return jsonify(success=True, name=user['name'], upi_id=user['upi_id'])
    return jsonify(success=False, msg="UPI ID not found")

@app.route('/verify-pin', methods=['POST'])
@login_required
def verify_pin():
    user = current_user()
    pin = request.form.get('pin', '')
    if check_password_hash(user['upi_pin'], pin):
        return jsonify(success=True, msg="PIN verified.")
    return jsonify(success=False, msg="Incorrect PIN.")

# ── TRANSACTIONS ──
@app.route('/transactions')
@login_required
def transactions():
    user = current_user()
    page = int(request.args.get('page', 1))
    per_page = 15
    offset = (page - 1) * per_page
    filter_type = request.args.get('type', 'all')

    base_query = """
        SELECT t.*, 
               s.name as sender_name,
               r.name as receiver_name
        FROM transactions t
        LEFT JOIN users s ON t.sender_id = s.id
        LEFT JOIN users r ON t.receiver_id = r.id
    """

    if filter_type == 'sent':
        where = "WHERE t.sender_id=?"
        args  = [user['id']]
    elif filter_type == 'received':
        where = "WHERE t.receiver_id=?"
        args  = [user['id']]
    elif filter_type == 'failed':
        where = "WHERE (t.sender_id=? OR t.receiver_id=?) AND t.status='FAILED'"
        args  = [user['id'], user['id']]
    else:
        where = "WHERE t.sender_id=? OR t.receiver_id=?"
        args  = [user['id'], user['id']]

    total = query_db(f"SELECT COUNT(*) as cnt FROM transactions t {where}", args, one=True)['cnt']
    txns  = query_db(f"{base_query} {where} ORDER BY t.created_at DESC LIMIT ? OFFSET ?",
                     args + [per_page, offset])

    return render_template('transactions.html',
        user=user, txns=txns, page=page,
        total_pages=(total + per_page - 1) // per_page,
        filter_type=filter_type
    )

@app.route('/transaction/<txn_id>')
@login_required
def txn_detail(txn_id):
    user = current_user()
    txn = query_db("""
        SELECT t.*, s.name as sender_name, s.upi_id as s_upi,
               r.name as receiver_name, r.upi_id as r_upi
        FROM transactions t
        LEFT JOIN users s ON t.sender_id = s.id
        LEFT JOIN users r ON t.receiver_id = r.id
        WHERE t.txn_id=? AND (t.sender_id=? OR t.receiver_id=?)
    """, [txn_id, user['id'], user['id']], one=True)

    if not txn:
        flash('Transaction not found.', 'danger')
        return redirect(url_for('transactions'))

    return render_template('txn_detail.html', user=user, txn=txn)


# ── USERS DIRECTORY ──
@app.route('/users-directory')
@login_required
def users_directory():
    user = current_user()
    q = request.args.get('q', '').strip()
    if q:
        users = query_db("""
            SELECT id, name, upi_id, avatar_color FROM users
            WHERE is_admin=0 AND is_active=1 AND id!=?
            AND (name LIKE ? OR upi_id LIKE ? OR phone LIKE ?)
            ORDER BY name LIMIT 30
        """, [user['id'], f'%{q}%', f'%{q}%', f'%{q}%'])
    else:
        users = query_db("""
            SELECT id, name, upi_id, avatar_color FROM users
            WHERE is_admin=0 AND is_active=1 AND id!=?
            ORDER BY name LIMIT 50
        """, [user['id']])
    return render_template('users_directory.html', user=user, users=users, q=q)

@app.route('/api/users-search')
@login_required
def api_users_search():
    user = current_user()
    q = request.args.get('q', '').strip()
    if len(q) < 2:
        return jsonify(users=[])
    results = query_db("""
        SELECT name, upi_id, avatar_color FROM users
        WHERE is_admin=0 AND is_active=1 AND id!=?
        AND (name LIKE ? OR upi_id LIKE ? OR phone LIKE ?)
        ORDER BY name LIMIT 8
    """, [user['id'], f'%{q}%', f'%{q}%', f'%{q}%'])
    return jsonify(users=[dict(r) for r in results])

@app.route('/api/recent-recipients')
@login_required
def api_recent_recipients():
    user = current_user()
    recents = query_db("""
        SELECT DISTINCT u.name, u.upi_id, u.avatar_color
        FROM transactions t
        JOIN users u ON t.receiver_id = u.id
        WHERE t.sender_id=? AND t.status='SUCCESS'
        ORDER BY t.created_at DESC LIMIT 6
    """, [user['id']])
    return jsonify(recipients=[dict(r) for r in recents])

# ── ADMIN ──
@app.route('/admin')
@admin_required
def admin_dashboard():
    # Stats
    total_users = query_db("SELECT COUNT(*) as cnt FROM users WHERE is_admin=0", one=True)['cnt']
    total_txns  = query_db("SELECT COUNT(*) as cnt FROM transactions", one=True)['cnt']
    success_txns= query_db("SELECT COUNT(*) as cnt FROM transactions WHERE status='SUCCESS'", one=True)['cnt']
    failed_txns = query_db("SELECT COUNT(*) as cnt FROM transactions WHERE status='FAILED'", one=True)['cnt']
    total_vol   = query_db("SELECT COALESCE(SUM(amount),0) as s FROM transactions WHERE status='SUCCESS'", one=True)['s']
    active_users= query_db("SELECT COUNT(*) as cnt FROM users WHERE is_active=1 AND is_admin=0", one=True)['cnt']

    recent_txns = query_db("""
        SELECT t.*, s.name as sender_name, r.name as receiver_name
        FROM transactions t
        LEFT JOIN users s ON t.sender_id = s.id
        LEFT JOIN users r ON t.receiver_id = r.id
        ORDER BY t.created_at DESC LIMIT 10
    """)

    users = query_db("""
        SELECT u.*, 
            (SELECT COUNT(*) FROM transactions WHERE sender_id=u.id OR receiver_id=u.id) as txn_count
        FROM users u WHERE u.is_admin=0 ORDER BY u.created_at DESC LIMIT 20
    """)

    return render_template('admin.html',
        total_users=total_users, total_txns=total_txns,
        success_txns=success_txns, failed_txns=failed_txns,
        total_vol=total_vol, active_users=active_users,
        recent_txns=recent_txns, users=users
    )

@app.route('/admin/users')
@admin_required
def admin_users():
    search = request.args.get('q', '')
    if search:
        users = query_db("""
            SELECT * FROM users WHERE is_admin=0 AND
            (name LIKE ? OR email LIKE ? OR phone LIKE ? OR upi_id LIKE ?)
            ORDER BY created_at DESC
        """, [f'%{search}%']*4)
    else:
        users = query_db("SELECT * FROM users WHERE is_admin=0 ORDER BY created_at DESC")
    return render_template('admin_users.html', users=users, search=search)

@app.route('/admin/toggle-user/<int:uid>', methods=['POST'])
@admin_required
def toggle_user(uid):
    user = query_db("SELECT * FROM users WHERE id=?", [uid], one=True)
    if not user:
        return jsonify(success=False, msg="User not found.")
    new_status = 0 if user['is_active'] else 1
    query_db("UPDATE users SET is_active=? WHERE id=?", [new_status, uid], commit=True)
    status_text = "activated" if new_status else "deactivated"
    return jsonify(success=True, msg=f"User {status_text}.", status=new_status)

@app.route('/admin/transactions')
@admin_required
def admin_transactions():
    page = int(request.args.get('page', 1))
    per_page = 20
    offset = (page - 1) * per_page
    status_filter = request.args.get('status', 'all')

    where = "" if status_filter == 'all' else f"WHERE t.status='{status_filter.upper()}'"
    total = query_db(f"SELECT COUNT(*) as cnt FROM transactions t {where}", one=True)['cnt']
    txns  = query_db(f"""
        SELECT t.*, s.name as sender_name, r.name as receiver_name
        FROM transactions t
        LEFT JOIN users s ON t.sender_id = s.id
        LEFT JOIN users r ON t.receiver_id = r.id
        {where}
        ORDER BY t.created_at DESC LIMIT ? OFFSET ?
    """, [per_page, offset])

    return render_template('admin_transactions.html',
        txns=txns, page=page,
        total_pages=(total + per_page - 1) // per_page,
        status_filter=status_filter
    )

@app.route('/api/balance')
@login_required
def api_balance():
    user = query_db("SELECT balance FROM users WHERE id=?", [session['user_id']], one=True)
    return jsonify(balance=f"{user['balance']:.2f}")

# ─────────────────────────── Run ───────────────────────────────────
if __name__ == '__main__':
    init_db()
    print("🚀 UPI App running at http://127.0.0.1:5000")
    print("📧 Admin: admin@upi.com | Pass: Admin@123")
    print("📧 Demo:  demo@upi.com  | Pass: Demo@123 | PIN: 1234")
    app.run(debug=True, port=5000)
