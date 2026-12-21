import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from auth import begin_admin_write, require_admin
from db import MAX_INTEGER, get_db

# Просмотр доступен через tables.table. Все маршруты изменения требуют прав администратора.
catalog = Blueprint("catalog", __name__)
catalog.before_request(require_admin)


def categories():
    return get_db().execute("SELECT id, name FROM categories ORDER BY casefold(name)").fetchall()


def suppliers():
    return get_db().execute("SELECT id, name FROM suppliers ORDER BY id").fetchall()


def category_list():
    rows = get_db().execute("SELECT id, name FROM categories ORDER BY id").fetchall()
    return render_template("categories.html", active="categories", title="Категории",
                           categories=rows)


def filters():
    return {key: request.args[key].strip() for key in ("q", "category", "status")
            if request.args.get(key, "").strip()}


def product_list():
    params = filters()
    query = params.get("q", "")
    category = params.get("category", "")
    status = params.get("status", "active")
    choices = categories()
    if category and category not in {str(row["id"]) for row in choices}:
        abort(400)
    if status not in ("active", "archived"):
        abort(400)
    if status == "archived" and g.user["role"] != "admin":
        abort(403)

    products = get_db().execute(
        """SELECT p.id, p.sku, p.name, c.name AS category, s.name AS supplier, p.price_kopecks, p.stock
           FROM products p JOIN categories c ON c.id = p.category_id
           JOIN suppliers s ON s.id = p.supplier_id
           WHERE p.is_archived = :archived
             AND (:category IS NULL OR p.category_id = :category)
             AND (instr(casefold(p.name), :q) OR instr(casefold(p.sku), :q))
           ORDER BY p.id""",
        {"q": query.casefold(), "category": int(category) if category else None,
         "archived": status == "archived"},
    ).fetchall()
    return render_template("products.html", title="Товары", active="products", products=products,
                           categories=choices, filters=params, archived=status == "archived")


def required_text(field, label, limit):
    value = request.form.get(field, "").strip()
    if not value or len(value) > limit or not value.isprintable():
        raise ValueError(f"Поле «{label}» должно содержать от 1 до {limit} символов.")
    return value


def parse_price(value):
    # Не используем float, чтобы копейки сохранялись точно.
    match = re.fullmatch(r"([0-9]{1,17})(?:[.,]([0-9]{1,2}))?", value.strip())
    if not match:
        raise ValueError("Введите неотрицательную цену в рублях, например 1499,90.")
    amount = int(match[1]) * 100 + int((match[2] or "").ljust(2, "0"))
    if amount > MAX_INTEGER:
        raise ValueError("Цена слишком велика.")
    return amount


def parse_count(value, minimum=0):
    value = value.strip()
    if not re.fullmatch(r"[0-9]{1,19}", value) or not minimum <= int(value) <= MAX_INTEGER:
        if minimum:
            raise ValueError("Для пополнения введите целое число больше нуля.")
        raise ValueError("Остаток должен быть целым числом не меньше нуля.")
    return int(value)


def get_product(product_id):
    if product_id > MAX_INTEGER:
        abort(404)
    product = get_db().execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    if product is None:
        abort(404)
    return product


def save_product(db, product_id):
    sku = required_text("sku", "Артикул", 64)
    name = required_text("name", "Наименование", 160)
    price = parse_price(request.form.get("price", ""))
    stock = parse_count(request.form.get("stock", ""))
    category = request.form.get("category_id", "")
    if category not in {str(row["id"]) for row in categories()}:
        raise ValueError("Выберите существующую категорию.")
    supplier = request.form.get("supplier_id", "")
    if supplier not in {str(row["id"]) for row in suppliers()}:
        raise ValueError("Выберите поставщика.")
    if db.execute(
        "SELECT 1 FROM products WHERE casefold(sku) = ? AND id IS NOT ?",
        (sku.casefold(), product_id),
    ).fetchone():
        raise ValueError("Этот артикул уже занят. Проверьте также товары в архиве.")

    if product_id is None:
        db.execute(
            "INSERT INTO products (sku, name, category_id, supplier_id, price_kopecks, stock) VALUES (?, ?, ?, ?, ?, ?)",
            (sku, name, int(category), int(supplier), price, stock),
        )
    else:
        current = get_product(product_id)
        if current["is_archived"]:
            raise ValueError("Сначала верните товар из архива.")
        if request.form.get("original_stock") != str(current["stock"]):
            raise ValueError("Остаток изменился. Откройте товар заново и проверьте количество.")
        if stock > current["stock"]:
            raise ValueError("Для увеличения остатка оформите заявку на пополнение.")
        db.execute(
            "UPDATE products SET sku=?, name=?, category_id=?, supplier_id=?, price_kopecks=?, stock=? WHERE id=?",
            (sku, name, int(category), int(supplier), price, stock, product_id),
        )


@catalog.route("/products/new", methods=["GET", "POST"])
@catalog.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
def product_form(product_id=None):
    product = get_product(product_id) if product_id is not None else None
    if product and product["is_archived"]:
        abort(403)
    error = None
    if request.method == "POST":
        try:
            with get_db() as db:
                begin_admin_write(db)
                save_product(db, product_id)
        except ValueError as exc:
            error = str(exc)
        else:
            flash("Изменения сохранены." if product else "Товар добавлен.")
            return redirect(url_for("table", name="products", **(filters() if product else {})))

    title = "Изменить товар" if product else "Добавить товар"
    return render_template("product_form.html", title=title, active="products", product=product,
                           categories=categories(), suppliers=suppliers(), filters=filters(), error=error), 400 if error else 200


@catalog.post("/products/<int:product_id>/archive")
def archive(product_id):
    target = request.form.get("archived")
    if target not in ("0", "1"):
        abort(400)
    with get_db() as db:
        begin_admin_write(db)
        product = get_product(product_id)
        db.execute("UPDATE products SET is_archived = ? WHERE id = ?", (int(target), product_id))
    action = "перемещён в архив" if target == "1" else "возвращён из архива"
    flash(f"Товар {product['sku']} {action}.")
    return redirect(url_for("table", name="products", **filters()))


@catalog.route("/categories/new", methods=["GET", "POST"])
@catalog.route("/categories/<int:category_id>/edit", methods=["GET", "POST"])
def category_form(category_id=None):
    db = get_db()
    category = None
    if category_id is not None:
        if category_id > MAX_INTEGER:
            abort(404)
        category = db.execute("SELECT id, name FROM categories WHERE id = ?", (category_id,)).fetchone()
        if category is None:
            abort(404)
    error = None
    if request.method == "POST":
        try:
            name = required_text("name", "Название категории", 100)
            with db:
                begin_admin_write(db)
                if db.execute("SELECT 1 FROM categories WHERE casefold(name) = ? AND id IS NOT ?",
                              (name.casefold(), category_id)).fetchone():
                    raise ValueError("Категория с таким названием уже есть.")
                if category:
                    db.execute("UPDATE categories SET name = ? WHERE id = ?", (name, category_id))
                else:
                    db.execute("INSERT INTO categories (name) VALUES (?)", (name,))
        except ValueError as exc:
            error = str(exc)
        else:
            flash("Категория изменена." if category else "Категория добавлена.")
            return redirect(url_for("table", name="categories"))
    title = "Изменить категорию" if category else "Добавить категорию"
    return render_template("category_form.html", title=title, active="categories",
                           category=category, error=error), 400 if error else 200
