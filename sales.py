import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from auth import current_employee, require_admin
from db import MAX_INTEGER, get_db

sales = Blueprint("sales", __name__, url_prefix="/sales")
ACTIONS = {"created": "Оформление", "edited": "Исправление", "cancelled": "Отмена"}


@sales.before_request
def check_access():
    if g.user["role"] not in ("admin", "seller"):
        abort(403)


@sales.app_template_filter("money")
def money(value):
    rubles = f"{value // 100:,}".replace(",", "\u00a0")
    return f"{rubles},{value % 100:02d}"


def get_sale(db, sale_id):
    if sale_id > MAX_INTEGER:
        abort(404)
    sale = db.execute(
        """SELECT s.*, e.full_name AS seller,
                  (SELECT max(h.id) FROM change_history h WHERE h.sale_id = s.id) AS revision
           FROM sales s JOIN employees e ON e.id = s.seller_id WHERE s.id = ?""",
        (sale_id,),
    ).fetchone()
    if sale is None:
        abort(404)
    return sale


def get_items(db, sale_id):
    rows = db.execute(
        """SELECT i.product_id, i.quantity, i.unit_price_kopecks, p.sku, p.name
           FROM sale_items i JOIN products p ON p.id = i.product_id
           WHERE i.sale_id = ? ORDER BY i.product_id""", (sale_id,)
    )
    return {row["product_id"]: row for row in rows}


@sales.get("/<int:sale_id>")
def detail(sale_id):
    with get_db() as db:
        db.execute("BEGIN")
        sale = get_sale(db, sale_id)
        items = get_items(db, sale_id)
        history = db.execute(
            """SELECT h.*, e.full_name AS employee FROM change_history h
               JOIN employees e ON e.id = h.employee_id
               WHERE sale_id = ? ORDER BY h.id DESC""", (sale_id,)
        ).fetchall()
    return render_template("sale_detail.html", title=f"Продажа № {sale_id}", active="sales",
                           sale=sale, items=items.values(), history=history, actions=ACTIONS)


def choices(db, sale_id):
    # При исправлении к остатку прибавляем уже списанное количество.
    # Архивную позицию можно оставить или уменьшить, но нельзя продать ещё раз.
    rows = db.execute(
        """SELECT p.id, p.sku, p.name, p.stock, p.is_archived,
                  coalesce(i.unit_price_kopecks, p.price_kopecks) AS price,
                  coalesce(i.quantity, 0) AS previous_qty
           FROM products p LEFT JOIN sale_items i ON i.product_id = p.id AND i.sale_id = ?
           WHERE p.is_archived = 0 OR i.sale_id IS NOT NULL ORDER BY p.id""", (sale_id,)
    )
    products = {}
    for row in rows:
        available = row["previous_qty"] + (0 if row["is_archived"] else row["stock"])
        products[row["id"]] = dict(row, available=min(available, MAX_INTEGER))
    return products


def parse_items(products):
    ids = request.form.getlist("product_id")
    amounts = request.form.getlist("quantity")
    if not ids or len(ids) != len(amounts):
        raise ValueError("Укажите товар и количество в каждой строке.")
    result = {}
    for index, (raw_id, amount) in enumerate(zip(ids, amounts), start=1):
        if not re.fullmatch(r"[0-9]{1,19}", raw_id) or int(raw_id) not in products:
            raise ValueError(f"Строка {index}. Выберите товар из списка.")
        product_id = int(raw_id)
        product = products[product_id]
        if product_id in result:
            raise ValueError(f"Товар {product['sku']} повторяется. Укажите количество в одной строке.")
        if not re.fullmatch(r"[0-9]{1,19}", amount) or not 1 <= int(amount) <= MAX_INTEGER:
            raise ValueError(f"Строка {index}. Количество должно быть целым числом больше нуля.")
        quantity = int(amount)
        if quantity > product["available"]:
            raise ValueError(f"Недостаточно товара {product['sku']} — {product['name']}. "
                             f"Доступно {product['available']} шт., указано {quantity} шт.")
        result[product_id] = quantity
    return result


def save_sale(db, sale, old, products, cancel=False):
    reason = None
    if sale:
        reason = request.form.get("reason", "").strip()
        if not reason or len(reason) > 500:
            raise ValueError("Укажите причину длиной до 500 символов.")
    quantities = {} if cancel else parse_items(products)
    previous = {pid: item["quantity"] for pid, item in old.items()}
    if quantities == previous:
        raise ValueError("Измените количество или состав продажи.")

    total = sum(products[pid]["price"] * qty for pid, qty in quantities.items())
    if total > MAX_INTEGER:
        raise ValueError("Сумма продажи слишком велика.")

    changes = []
    for pid in sorted(previous.keys() | quantities.keys()):
        before, after = previous.get(pid, 0), quantities.get(pid, 0)
        if before == after:
            continue
        product = products[pid]
        stock = product["stock"] + before - after
        if not 0 <= stock <= MAX_INTEGER:
            raise ValueError(f"Недопустимый остаток товара {product['sku']}. Проверьте количество.")
        db.execute("UPDATE products SET stock = ? WHERE id = ?", (stock, pid))
        changes.append(f"{product['sku']} — {product['name']}, {money(product['price'])} ₽/шт. "
                       f"Количество {before} → {after} шт.")

    if cancel:
        sale_id = sale["id"]
        action = "cancelled"
        # Состав и сумма на момент отмены остаются в карточке.
        db.execute("UPDATE sales SET status = 'cancelled' WHERE id = ?", (sale_id,))
        changes.append(f"Продажа на {money(sale['total_kopecks'])} ₽ отменена. Товары возвращены на склад.")
    else:
        if sale:
            sale_id = sale["id"]
            action = "edited"
            db.execute("UPDATE sales SET total_kopecks = ? WHERE id = ?", (total, sale_id))
            for pid in previous.keys() - quantities.keys():
                db.execute("DELETE FROM sale_items WHERE sale_id = ? AND product_id = ?", (sale_id, pid))
            changes.append(f"Сумма {money(sale['total_kopecks'])} → {money(total)} ₽.")
        else:
            action = "created"
            sale_id = db.execute(
                "INSERT INTO sales (seller_id, total_kopecks) VALUES (?, ?)", (g.user["id"], total)
            ).lastrowid
            changes.append(f"Сумма {money(total)} ₽.")

        db.executemany(
            """INSERT INTO sale_items (sale_id, product_id, quantity, unit_price_kopecks)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(sale_id, product_id) DO UPDATE SET quantity = excluded.quantity""",
            [(sale_id, pid, qty, products[pid]["price"]) for pid, qty in quantities.items()],
        )

    db.execute(
        """INSERT INTO change_history (sale_id, employee_id, action, details, reason)
           VALUES (?, ?, ?, ?, ?)""",
        (sale_id, g.user["id"], action, "\n".join(changes), reason),
    )
    return sale_id


@sales.route("/new", methods=["GET", "POST"])
def create():
    if g.user["role"] != "seller":
        abort(403)
    return sale_form()


@sales.route("/<int:sale_id>/edit", methods=["GET", "POST"])
def edit(sale_id):
    require_admin()
    return sale_form(sale_id)


@sales.route("/<int:sale_id>/cancel", methods=["GET", "POST"])
def cancel(sale_id):
    require_admin()
    return sale_form(sale_id, cancel=True)


def sale_form(sale_id=None, cancel=False):
    posting = request.method == "POST"
    error = None
    db = get_db()
    try:
        with db:
            db.execute("BEGIN IMMEDIATE" if posting else "BEGIN")
            if posting:
                user = current_employee()
                if not user or user["role"] != ("admin" if sale_id is not None else "seller"):
                    abort(403)
            sale = get_sale(db, sale_id) if sale_id is not None else None
            if sale and sale["status"] == "cancelled":
                return render_template("error.html", title="Эта продажа уже отменена."), 409
            if sale and posting and request.form.get("revision") != str(sale["revision"]):
                return render_template("error.html", title="Продажа изменилась. Откройте её заново."), 409
            old = get_items(db, sale_id) if sale else {}
            products = choices(db, sale_id)
            if posting:
                saved_id = save_sale(db, sale, old, products, cancel)
    except ValueError as exc:
        # Исключение покидает блок with db, поэтому откатывается вся операция.
        error = str(exc)
    else:
        if posting:
            message = "Продажа исправлена." if sale else "Продажа проведена."
            flash("Продажа отменена. Товары возвращены на склад." if cancel else message)
            return redirect(url_for("sales.detail", sale_id=saved_id))

    if posting:
        rows = list(zip(request.form.getlist("product_id"), request.form.getlist("quantity")))
    else:
        rows = [(str(pid), item["quantity"]) for pid, item in old.items()]
    title = "Новая продажа"
    if sale:
        title = f"Отмена продажи № {sale_id}" if cancel else f"Исправление продажи № {sale_id}"
    return render_template("sale_form.html", title=title, active="sales", sale=sale,
                           items=old.values(), products=products.values(), rows=rows or [("", 1)],
                           cancel=cancel, error=error), 400 if error else 200
