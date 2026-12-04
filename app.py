from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session
from werkzeug.security import generate_password_hash, check_password_hash
import mysql.connector
from mysql.connector import Error

app = Flask(__name__)
app.secret_key = "hardware_white_yellow_secret"

# --- UPDATE THESE CREDENTIALS ---
DB_CONFIG = {
    "host": "localhost",
    "user": "root",
    "password": "root",
    "database": "hardware_comp",
}

def get_db():
    return mysql.connector.connect(**DB_CONFIG)

def seed_default_admin():
    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM users")
        if cur.fetchone()[0] == 0:
            cur.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, 'admin')",
                ("admin", generate_password_hash("admin123"))
            )
            conn.commit()
        cur.close()
        conn.close()
    except Error:
        pass

# Helper: Safe SQL ORDER BY builder
def get_sort_clause(allowed_map, default_key):
    sort_key = request.args.get("sort", default_key)
    order = request.args.get("order", "asc").lower()
    if sort_key not in allowed_map:
        sort_key = default_key
    order_sql = "DESC" if order == "desc" else "ASC"
    return sort_key, order, f"{allowed_map[sort_key]} {order_sql}"

# --- AUTH DECORATORS ---
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        if session.get("role") != "admin":
            flash("Admin access required.", "danger")
            return redirect(url_for("home"))
        return f(*args, **kwargs)
    return decorated

# --- 1. LOGIN & LOGOUT ---
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"]
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT * FROM users WHERE username = %s", (username,))
        user = cur.fetchone()
        cur.close()
        conn.close()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["user_id"]
            session["username"] = user["username"]
            session["role"] = user["role"]
            flash(f"Welcome back, {user['username']}!", "success")
            return redirect(url_for("home"))
        flash("Invalid username or password.", "danger")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    flash("Logged out successfully.", "info")
    return redirect(url_for("login"))

# --- 2. HOME PAGE (KPIs + Products List + Sort By) ---
@app.route("/")
@login_required
def home():
    q = request.args.get("q", "").strip()
    page = max(int(request.args.get("page", 1)), 1)
    per_page = 20
    offset = (page - 1) * per_page

    sort_map = {
        "serial_number": "pi.serial_number",
        "model_number": "p.model_number",
        "product_name": "p.product_name",
        "brand": "b.bname",
        "category": "c.cname",
        "price": "p.price",
    }
    sort, order, order_by = get_sort_clause(sort_map, "serial_number")

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    cur.execute("""
        SELECT
            (SELECT COUNT(*) FROM products) AS total_models,
            (SELECT COUNT(*) FROM product_items) AS total_units,
            (SELECT COALESCE(SUM(quantity_available), 0) FROM stocks) AS available_stock,
            (SELECT COUNT(*) FROM suppliers) AS total_suppliers
    """)
    stats = cur.fetchone()

    where_sql, params = "", []
    if q:
        where_sql = """
            WHERE pi.serial_number LIKE %s OR p.model_number LIKE %s
               OR p.product_name LIKE %s OR b.bname LIKE %s OR c.cname LIKE %s
        """
        params = [f"%{q}%"] * 5

    cur.execute(f"""
        SELECT pi.serial_number, p.model_number, p.product_name, p.price,
               c.cname AS category, b.bname AS brand
        FROM product_items pi
        JOIN products p ON pi.product_id = p.product_id
        JOIN categories c ON p.cat_id = c.cat_id
        JOIN brands b ON p.brand_id = b.brand_id
        {where_sql}
        ORDER BY {order_by}
        LIMIT %s OFFSET %s
    """, (*params, per_page, offset))
    products = cur.fetchall()

    cur.close()
    conn.close()
    return render_template("home.html", stats=stats, products=products, q=q, page=page, sort=sort, order=order)

# --- 3. STOCKS SUBPAGE (Stocks List + Sort By) ---
@app.route("/stocks")
@login_required
def stocks_page():
    q = request.args.get("q", "").strip()
    page = max(int(request.args.get("page", 1)), 1)
    per_page = 20
    offset = (page - 1) * per_page

    sort_map = {
        "stock_id": "s.stock_id",
        "model_number": "p.model_number",
        "product_name": "p.product_name",
        "brand": "b.bname",
        "category": "c.cname",
        "price": "p.price",
        "quantity_available": "s.quantity_available",
    }
    sort, order, order_by = get_sort_clause(sort_map, "quantity_available")

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    where_sql, params = "", []
    if q:
        where_sql = "WHERE p.model_number LIKE %s OR p.product_name LIKE %s OR b.bname LIKE %s"
        params = [f"%{q}%"] * 3

    cur.execute(f"""
        SELECT s.stock_id, p.model_number, p.product_name, p.price,
               c.cname AS category, b.bname AS brand, s.quantity_available
        FROM stocks s
        JOIN products p ON s.product_id = p.product_id
        JOIN categories c ON p.cat_id = c.cat_id
        JOIN brands b ON p.brand_id = b.brand_id
        {where_sql}
        ORDER BY {order_by}
        LIMIT %s OFFSET %s
    """, (*params, per_page, offset))
    stocks = cur.fetchall()

    cur.close()
    conn.close()
    return render_template("stocks.html", stocks=stocks, q=q, page=page, sort=sort, order=order)

# --- 4. MANAGE CRUD PAGE (All 5 Tables + Sort By) ---
@app.route("/manage/<entity>", methods=["GET", "POST"])
@admin_required
def manage(entity):
    valid_entities = ["brands", "categories", "suppliers", "products", "product_items"]
    if entity not in valid_entities:
        return redirect(url_for("home"))

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    if request.method == "POST":
        action = request.form.get("action")
        try:
            if entity == "brands":
                if action == "create":
                    cur.execute("SELECT COALESCE(MAX(brand_id), 0) + 1 AS nid FROM brands")
                    cur.execute("INSERT INTO brands (brand_id, bname) VALUES (%s, %s)", (cur.fetchone()["nid"], request.form["bname"].strip()))
                elif action == "update":
                    cur.execute("UPDATE brands SET bname = %s WHERE brand_id = %s", (request.form["bname"].strip(), request.form["id"]))
                elif action == "delete":
                    cur.execute("DELETE FROM brands WHERE brand_id = %s", (request.form["id"],))

            elif entity == "categories":
                if action == "create":
                    cur.execute("SELECT COALESCE(MAX(cat_id), 0) + 1 AS nid FROM categories")
                    cur.execute("INSERT INTO categories (cat_id, cname) VALUES (%s, %s)", (cur.fetchone()["nid"], request.form["cname"].strip()))
                elif action == "update":
                    cur.execute("UPDATE categories SET cname = %s WHERE cat_id = %s", (request.form["cname"].strip(), request.form["id"]))
                elif action == "delete":
                    cur.execute("DELETE FROM categories WHERE cat_id = %s", (request.form["id"],))

            elif entity == "suppliers":
                if action == "create":
                    cur.execute("SELECT COALESCE(MAX(supplier_id), 0) + 1 AS nid FROM suppliers")
                    cur.execute("""
                        INSERT INTO suppliers (supplier_id, supplier_name, contact_person, phone, email, address)
                        VALUES (%s, %s, %s, %s, %s, %s)
                    """, (cur.fetchone()["nid"], request.form["supplier_name"].strip(), request.form["contact_person"].strip(),
                          request.form["phone"].strip(), request.form["email"].strip(), request.form["address"].strip()))
                elif action == "update":
                    cur.execute("""
                        UPDATE suppliers SET supplier_name=%s, contact_person=%s, phone=%s, email=%s, address=%s
                        WHERE supplier_id=%s
                    """, (request.form["supplier_name"].strip(), request.form["contact_person"].strip(),
                          request.form["phone"].strip(), request.form["email"].strip(), request.form["address"].strip(), request.form["id"]))
                elif action == "delete":
                    cur.execute("DELETE FROM suppliers WHERE supplier_id = %s", (request.form["id"],))

            elif entity == "products":
                if action == "create":
                    cur.execute("""
                        INSERT INTO products (model_number, product_name, cat_id, brand_id, price)
                        VALUES (%s, %s, %s, %s, %s)
                    """, (request.form["model_number"].strip(), request.form["product_name"].strip(),
                          request.form["cat_id"], request.form["brand_id"], request.form.get("price", 0) or 0))
                elif action == "update":
                    cur.execute("UPDATE products SET product_name=%s, price=%s WHERE product_id=%s",
                                (request.form["product_name"].strip(), request.form.get("price", 0) or 0, request.form["id"]))
                elif action == "delete":
                    cur.execute("DELETE FROM products WHERE product_id = %s", (request.form["id"],))

            elif entity == "product_items":
                if action == "create":
                    cur.execute("SELECT product_id FROM products WHERE model_number = %s", (request.form["model_number"].strip(),))
                    prod = cur.fetchone()
                    if not prod:
                        flash("Model number not found!", "danger")
                        return redirect(url_for("manage", entity=entity))
                    cur.execute("""
                        INSERT INTO product_items (product_id, serial_number, supplier_id, status)
                        VALUES (%s, %s, %s, %s)
                    """, (prod["product_id"], request.form["serial_number"].strip(), request.form["supplier_id"], request.form["status"]))
                elif action == "update":
                    cur.execute("UPDATE product_items SET status = %s WHERE item_id = %s", (request.form["status"], request.form["id"]))
                elif action == "delete":
                    cur.execute("DELETE FROM product_items WHERE item_id = %s", (request.form["id"],))

            conn.commit()
            flash(f"{entity.replace('_', ' ').title()} {action}d successfully!", "success")
        except Error as e:
            flash(f"Database Error: {e}", "danger")
        finally:
            cur.close()
            conn.close()
        return redirect(url_for("manage", entity=entity))

    # GET: Sortable + Paginated records
    q = request.args.get("q", "").strip()
    page = max(int(request.args.get("page", 1)), 1)
    per_page = 20
    offset = (page - 1) * per_page

    entity_sort_maps = {
        "brands": ({"brand_id": "brand_id", "bname": "bname"}, "brand_id"),
        "categories": ({"cat_id": "cat_id", "cname": "cname"}, "cat_id"),
        "suppliers": ({
            "supplier_id": "supplier_id", "supplier_name": "supplier_name",
            "contact_person": "contact_person", "phone": "phone",
            "email": "email", "address": "address"
        }, "supplier_id"),
        "products": ({
            "product_id": "p.product_id", "model_number": "p.model_number",
            "product_name": "p.product_name", "price": "p.price",
            "brand": "b.bname", "category": "c.cname"
        }, "product_id"),
        "product_items": ({
            "item_id": "pi.item_id", "serial_number": "pi.serial_number",
            "model_number": "p.model_number", "supplier_name": "s.supplier_name",
            "status": "pi.status"
        }, "item_id"),
    }
    sort_map, default_sort = entity_sort_maps[entity]
    sort, order, order_by = get_sort_clause(sort_map, default_sort)

    rows, categories, brands, suppliers = [], [], [], []
    if entity == "brands":
        sql = f"SELECT * FROM brands {'WHERE bname LIKE %s' if q else ''} ORDER BY {order_by} LIMIT %s OFFSET %s"
        cur.execute(sql, (f"%{q}%", per_page, offset) if q else (per_page, offset))
        rows = cur.fetchall()
    elif entity == "categories":
        sql = f"SELECT * FROM categories {'WHERE cname LIKE %s' if q else ''} ORDER BY {order_by} LIMIT %s OFFSET %s"
        cur.execute(sql, (f"%{q}%", per_page, offset) if q else (per_page, offset))
        rows = cur.fetchall()
    elif entity == "suppliers":
        sql = f"SELECT * FROM suppliers {'WHERE supplier_name LIKE %s' if q else ''} ORDER BY {order_by} LIMIT %s OFFSET %s"
        cur.execute(sql, (f"%{q}%", per_page, offset) if q else (per_page, offset))
        rows = cur.fetchall()
    elif entity == "products":
        cur.execute("SELECT cat_id, cname FROM categories ORDER BY cname")
        categories = cur.fetchall()
        cur.execute("SELECT brand_id, bname FROM brands ORDER BY bname")
        brands = cur.fetchall()
        where = "WHERE p.model_number LIKE %s OR p.product_name LIKE %s" if q else ""
        params = (f"%{q}%", f"%{q}%", per_page, offset) if q else (per_page, offset)
        cur.execute(f"""
            SELECT p.*, c.cname AS category, b.bname AS brand
            FROM products p JOIN categories c ON p.cat_id = c.cat_id JOIN brands b ON p.brand_id = b.brand_id
            {where} ORDER BY {order_by} LIMIT %s OFFSET %s
        """, params)
        rows = cur.fetchall()
    elif entity == "product_items":
        cur.execute("SELECT supplier_id, supplier_name FROM suppliers ORDER BY supplier_name")
        suppliers = cur.fetchall()
        where = "WHERE pi.serial_number LIKE %s OR p.model_number LIKE %s OR p.product_name LIKE %s" if q else ""
        params = (f"%{q}%", f"%{q}%", f"%{q}%", per_page, offset) if q else (per_page, offset)
        cur.execute(f"""
            SELECT pi.*, p.model_number, p.product_name, s.supplier_name
            FROM product_items pi JOIN products p ON pi.product_id = p.product_id JOIN suppliers s ON pi.supplier_id = s.supplier_id
            {where} ORDER BY {order_by} LIMIT %s OFFSET %s
        """, params)
        rows = cur.fetchall()

    cur.close()
    conn.close()
    return render_template("manage.html", entity=entity, rows=rows, q=q, page=page,
                           sort=sort, order=order, sort_options=list(sort_map.keys()),
                           categories=categories, brands=brands, suppliers=suppliers)

# --- 5. SETTINGS PAGE (Admin User Management + Sort By) ---
@app.route("/settings", methods=["GET", "POST"])
@admin_required
def settings():
    conn = get_db()
    cur = conn.cursor(dictionary=True)

    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "add_user":
                cur.execute(
                    "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s)",
                    (request.form["username"].strip(), generate_password_hash(request.form["password"]), request.form["role"])
                )
                flash("User added successfully!", "success")
            elif action == "update_user":
                uid = int(request.form["user_id"])
                new_role = request.form["role"]
                new_pass = request.form.get("new_password", "").strip()
                if new_pass:
                    cur.execute("UPDATE users SET role=%s, password_hash=%s WHERE user_id=%s",
                                (new_role, generate_password_hash(new_pass), uid))
                else:
                    cur.execute("UPDATE users SET role=%s WHERE user_id=%s", (new_role, uid))
                flash("User updated!", "info")
            elif action == "delete_user":
                uid = int(request.form["user_id"])
                if uid == session["user_id"]:
                    flash("You cannot delete your own active admin account.", "danger")
                else:
                    cur.execute("DELETE FROM users WHERE user_id=%s", (uid,))
                    flash("User deleted.", "warning")
            conn.commit()
        except Error as e:
            flash(f"Error: {e}", "danger")

    sort_map = {"user_id": "user_id", "username": "username", "role": "role", "created_at": "created_at"}
    sort, order, order_by = get_sort_clause(sort_map, "user_id")

    cur.execute(f"SELECT user_id, username, role, created_at FROM users ORDER BY {order_by}")
    users = cur.fetchall()
    cur.close()
    conn.close()
    return render_template("settings.html", users=users, sort=sort, order=order)

if __name__ == "__main__":
    seed_default_admin()
    app.run(debug=True)