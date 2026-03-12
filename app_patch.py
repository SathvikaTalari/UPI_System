import re

with open('/home/claude/upi_app/app.py', 'r') as f:
    content = f.read()

# Replace register route
old = '''        existing = query_db("SELECT id FROM users WHERE email=? OR phone=? OR upi_id=?",
                            [email, phone, upi_id], one=True)
        if existing:
            return jsonify(success=False, msg="Email, phone, or UPI ID already registered.")

        color = random.choice(COLORS)
        hashed_pw  = generate_password_hash(password)
        hashed_pin = generate_password_hash(pin)

        query_db("""
            INSERT INTO users (name, email, phone, upi_id, password, upi_pin, avatar_color)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, [name, email, phone, upi_id, hashed_pw, hashed_pin, color], commit=True)

        return jsonify(success=True, msg="Account created! Please login.", redirect=url_for('login'))'''

new = '''        existing_email = query_db("SELECT id FROM users WHERE email=?", [email], one=True)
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

        color = random.choice(COLORS)
        hashed_pw  = generate_password_hash(password)
        hashed_pin = generate_password_hash(pin)

        query_db("""
            INSERT INTO users (name, email, phone, upi_id, password, upi_pin, balance, avatar_color)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, [name, email, phone, upi_id, hashed_pw, hashed_pin, initial_balance, color], commit=True)

        return jsonify(success=True, msg=f"Welcome to PayFlow, {name}! You can now login.", redirect=url_for('login'))'''

content = content.replace(old, new)

# Add users directory + recent recipients endpoints before admin routes
new_routes = '''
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

'''

# Insert before admin routes
insert_before = "# ── ADMIN ──"
content = content.replace(insert_before, new_routes + insert_before)

with open('/home/claude/upi_app/app.py', 'w') as f:
    f.write(content)

print("Patched successfully")
