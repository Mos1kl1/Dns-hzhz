from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from auth import current_employee
from catalog import parse_count
from db import MAX_INTEGER, get_db

restocks = Blueprint("restocks", __name__, url_prefix="/restocks")

STATUSES = {
    "pending": "На рассмотрении", "approved": "Одобрена", "received": "Получена",
    "rejected": "Отклонена", "cancelled": "Отменена",
}
TRANSITIONS = {
    "seller": {"pending": ("cancelled",)},
    "admin": {"pending": ("approved", "rejected", "cancelled"),
              "approved": ("received", "cancelled")},
}
BUTTONS = {"approved": "Одобрить", "received": "Подтвердить получение",
           "rejected": "Отклонить", "cancelled": "Отменить заявку"}


@restocks.before_request
def check_access():
    if g.user["role"] not in TRANSITIONS:
        abort(403)


def begin_write(db):
    db.execute("BEGIN IMMEDIATE")
    employee = current_employee()
    if not employee or employee["role"] != g.user["role"]:
        abort(403)


def request_list():
    status = request.args.get("status", "")
    if status and status not in STATUSES:
        abort(400)
    rows = get_db().execute(
        """SELECT r.*, e.full_name AS seller, count(i.product_id) AS lines,
                  group_concat(DISTINCT s.name) AS suppliers
           FROM restock_requests r JOIN employees e ON e.id = r.seller_id
           JOIN restock_items i ON i.request_id = r.id JOIN suppliers s ON s.id = i.supplier_id
           WHERE (:admin OR r.seller_id = :user) AND (:status = '' OR r.status = :status)
           GROUP BY r.id ORDER BY r.id DESC""",
        {"admin": g.user["role"] == "admin", "user": g.user["id"], "status": status},
    ).fetchall()
    return render_template("restocks.html", title="Заявки на пополнение", active="restocks",
                           rows=rows, statuses=STATUSES, status=status)


def get_request(db, request_id):
    if request_id > MAX_INTEGER:
        abort(404)
    entry = db.execute(
        """SELECT r.*, e.full_name AS seller FROM restock_requests r
           JOIN employees e ON e.id = r.seller_id
           WHERE r.id = ? AND (? OR r.seller_id = ?)""",
        (request_id, g.user["role"] == "admin", g.user["id"]),
    ).fetchone()
    if not entry:
        abort(404)
    return entry


def items(db, request_id):
    return db.execute(
        """SELECT i.product_id, i.quantity, p.sku, p.name, p.stock, p.is_archived,
                  s.name AS supplier FROM restock_items i
           JOIN products p ON p.id = i.product_id JOIN suppliers s ON s.id = i.supplier_id
           WHERE i.request_id = ? ORDER BY i.product_id""", (request_id,)
    ).fetchall()


def record(db, request_id, status, details, comment):
    db.execute(
        """INSERT INTO restock_history (request_id, employee_id, status, details, comment)
           VALUES (?, ?, ?, ?, ?)""",
        (request_id, g.user["id"], status, details, comment or None),
    )


def parse_comment():
    text = request.form.get("comment", "").strip()
    if len(text) > 500:
        raise ValueError("Сократите комментарий до 500 символов.")
    return text


def validate_quantity(product, quantity):
    if product["is_archived"]:
        raise ValueError(f"Товар {product['sku']} в архиве. Сначала верните его в каталог.")
    if quantity > MAX_INTEGER - product["stock"]:
        raise ValueError(f"Слишком большое количество товара {product['sku']}.")


def create_request(db, products, ids, amounts):
    if not ids or len(ids) != len(amounts):
        raise ValueError("Укажите товар и количество в каждой строке.")
    comment = parse_comment()
    lines = {}
    details = []
    for key, raw in zip(ids, amounts):
        product = products.get(key)
        if not product:
            raise ValueError("Выберите доступный товар в каждой строке.")
        if key in lines:
            raise ValueError("Товар повторяется. Укажите его количество в одной строке.")
        quantity = parse_count(raw, minimum=1)
        validate_quantity(product, quantity)
        # Поставщика берём из текущей карточки товара и фиксируем на момент подачи заявки.
        lines[key] = (product["id"], product["supplier_id"], quantity)
        details.append(f"{product['sku']} — {quantity} шт. ({product['supplier']})")
    request_id = db.execute(
        "INSERT INTO restock_requests (seller_id, comment) VALUES (?, ?)",
        (g.user["id"], comment or None),
    ).lastrowid
    db.executemany(
        "INSERT INTO restock_items (request_id, product_id, supplier_id, quantity) VALUES (?, ?, ?, ?)",
        [(request_id, *line) for line in lines.values()],
    )
    record(db, request_id, "pending", "\n".join(details), comment)
    return request_id


@restocks.route("/new", methods=["GET", "POST"])
def create():
    if g.user["role"] != "seller":
        abort(403)
    posting = request.method == "POST"
    error = None
    ids = request.form.getlist("product_id")
    amounts = request.form.getlist("quantity")
    try:
        with get_db() as db:
            if posting:
                begin_write(db)
            products = {str(p["id"]): p for p in db.execute(
                """SELECT p.id, p.sku, p.name, p.stock, p.is_archived, p.supplier_id, s.name AS supplier
                   FROM products p JOIN suppliers s ON s.id = p.supplier_id
                   WHERE p.is_archived = 0 ORDER BY p.id"""
            )}
            if posting:
                request_id = create_request(db, products, ids, amounts)
    except ValueError as exc:
        error = str(exc)
    else:
        if posting:
            flash("Заявка отправлена на рассмотрение.")
            return redirect(url_for("restocks.detail", request_id=request_id))
    lines = list(zip(ids, amounts)) or [(request.args.get("product_id", ""), 1)]
    return render_template("restock.html", title="Новая заявка на пополнение", active="restocks",
                           products=products, lines=lines, error=error), 400 if error else 200


@restocks.get("/<int:request_id>")
def detail(request_id):
    with get_db() as db:
        db.execute("BEGIN")
        entry = get_request(db, request_id)
        lines = items(db, request_id)
        history = db.execute(
            """SELECT h.*, e.full_name AS employee FROM restock_history h
               JOIN employees e ON e.id = h.employee_id WHERE h.request_id = ? ORDER BY h.id DESC""",
            (request_id,),
        ).fetchall()
    targets = TRANSITIONS[g.user["role"]].get(entry["status"], ())
    return render_template("restock_detail.html", title=f"Заявка на пополнение № {request_id}",
                           active="restocks", entry=entry, lines=lines, history=history,
                           statuses=STATUSES, targets=targets, buttons=BUTTONS)


@restocks.post("/<int:request_id>/status")
def change_status(request_id):
    target = request.form.get("status")
    role = g.user["role"]
    if target not in BUTTONS:
        abort(400)
    if role == "seller" and target != "cancelled":
        abort(403)
    try:
        with get_db() as db:
            begin_write(db)
            entry = get_request(db, request_id)
            before = entry["status"]
            if target not in TRANSITIONS[role].get(before, ()):
                return render_template("error.html", title="Действие недоступно. Проверьте статус заявки."), 409
            comment = parse_comment()
            changes = [f"{STATUSES[before]} → {STATUSES[target]}"]
            if target in ("approved", "received"):
                lines = items(db, request_id)
                if not lines:
                    raise ValueError("В заявке нет товаров.")
                for line in lines:
                    validate_quantity(line, line["quantity"])
                    if target == "received":
                        db.execute("UPDATE products SET stock = stock + ? WHERE id = ?",
                                   (line["quantity"], line["product_id"]))
                        changes.append(f"{line['sku']} — {line['stock']} → {line['stock'] + line['quantity']} шт.")
            db.execute("UPDATE restock_requests SET status = ? WHERE id = ?", (target, request_id))
            record(db, request_id, target, "\n".join(changes), comment)
    except ValueError as exc:
        flash(str(exc), "error")
    else:
        flash("Товары получены. Остатки обновлены." if target == "received" else
              f"Статус заявки — «{STATUSES[target]}».")
    return redirect(url_for("restocks.detail", request_id=request_id))
