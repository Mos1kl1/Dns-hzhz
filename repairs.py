import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from auth import current_employee
from catalog import parse_price
from db import MAX_INTEGER, get_db
from sales import money

repairs = Blueprint("repairs", __name__, url_prefix="/repairs")
STATUSES = {
    "accepted": "Принят", "diagnostics": "Диагностика", "in_repair": "В ремонте",
    "ready": "Готов к выдаче", "issued": "Выдан", "cancelled": "Отменён",
}
NEXT = {"accepted": "diagnostics", "diagnostics": "in_repair", "in_repair": "ready"}
CLOSED = ("issued", "cancelled")
ACTIONS = {
    "intake": "Приём", "repair_edit": "Изменение заявки", "progress": "Смена статуса",
    "issue": "Выдача", "repair_cancel": "Отмена заявки",
}
LABELS = {
    "customer_name": "Имя клиента", "phone": "Телефон", "device_type": "Тип устройства",
    "model": "Модель", "serial_number": "Серийный номер", "problem": "Неисправность",
    "technician_id": "Мастер", "diagnosis": "Диагноз", "work_done": "Выполненные работы",
    "cost_kopecks": "Стоимость", "status": "Статус",
}
INTAKE = {"customer_name", "phone", "device_type", "model", "serial_number", "problem"}
SERVICE = {"diagnosis", "work_done", "cost"}


def repair_list():
    query = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    if status and status not in STATUSES:
        abort(400)
    db = get_db()
    db.create_function("digits", 1, lambda text: re.sub(r"[^0-9]", "", text))
    phone = re.sub(r"[^0-9]", "", query) if re.fullmatch(r"[+0-9 ()-]+", query) else ""
    rows = db.execute(
        """SELECT r.*, t.full_name AS technician FROM repairs r
           LEFT JOIN employees t ON t.id = r.technician_id
           WHERE (:role <> 'technician' OR r.technician_id = :user)
             AND (:status = '' OR r.status = :status)
             AND (:q = '' OR CAST(r.id AS TEXT) = :number
                  OR (:phone <> '' AND instr(digits(r.phone), :phone))
                  OR instr(casefold(r.customer_name || ' ' || r.device_type || ' ' || r.model
                      || ' ' || coalesce(r.serial_number, '') || ' ' || r.problem
                      || ' ' || coalesce(t.full_name, '')), :q))
           ORDER BY r.id DESC""",
        {"role": g.user["role"], "user": g.user["id"], "status": status,
         "q": query.casefold(), "number": query.removeprefix("№").strip(), "phone": phone},
    ).fetchall()
    return render_template("repairs.html", title="Заявки на ремонт", active="repairs",
                           rows=rows, statuses=STATUSES, query=query, status=status)


def get_repair(db, repair_id):
    if repair_id > MAX_INTEGER:
        abort(404)
    row = db.execute(
        """SELECT r.*, e.full_name AS receiver, t.full_name AS technician,
                  coalesce((SELECT max(id) FROM change_history WHERE repair_id = r.id), 0) AS revision
           FROM repairs r JOIN employees e ON e.id = r.accepted_by
           LEFT JOIN employees t ON t.id = r.technician_id
           WHERE r.id = ? AND (? <> 'technician' OR r.technician_id = ?)""",
        (repair_id, g.user["role"], g.user["id"]),
    ).fetchone()
    if row is None:
        abort(404)
    return row


def begin_write(db):
    db.execute("BEGIN IMMEDIATE")
    user = current_employee()
    if not user or user["role"] != g.user["role"]:
        abort(403)


def check_fields(allowed):
    if set(request.form) - allowed - {"csrf_token", "revision"}:
        abort(403)
    if any(len(request.form.getlist(key)) != 1 for key in request.form):
        abort(400)


def log_change(db, repair_id, action, changes, reason=None):
    db.execute(
        """INSERT INTO change_history (repair_id, employee_id, action, details, reason)
           VALUES (?, ?, ?, ?, ?)""",
        (repair_id, g.user["id"], action, "\n".join(changes), reason),
    )


def show_value(field, value, technicians):
    if value is None:
        return "—"
    if field == "technician_id":
        return f"{technicians[value]} (№ {value})"
    if field == "status":
        return STATUSES[value]
    if field == "cost_kopecks":
        return money(value) + " ₽"
    return value


@repairs.get("/<int:repair_id>")
def detail(repair_id):
    with get_db() as db:
        db.execute("BEGIN")
        repair = get_repair(db, repair_id)
        history = db.execute(
            """SELECT h.*, e.full_name AS employee FROM change_history h
               JOIN employees e ON e.id = h.employee_id WHERE h.repair_id = ? ORDER BY h.id DESC""",
            (repair_id,),
        ).fetchall()
    return render_template("repair_detail.html", title=f"Заявка № {repair_id}", active="repairs",
                           repair=repair, history=history, labels=LABELS, actions=ACTIONS,
                           statuses=STATUSES, closed=repair["status"] in CLOSED)


def parse_fields(repair, allowed, technicians):
    check_fields(allowed)
    data = dict(repair) if repair else {"status": "accepted", "technician_id": None}
    for key in LABELS:
        if key not in allowed or key in ("technician_id", "status"):
            continue
        if key not in request.form and repair:
            continue
        value = request.form.get(key, "").strip()
        if not value and key in INTAKE and key != "serial_number":
            raise ValueError(f"Заполните поле «{LABELS[key]}».")
        limit = 2000 if key in ("problem", "diagnosis", "work_done") else 120
        if len(value) > limit or "\x00" in value:
            raise ValueError(f"Проверьте поле «{LABELS[key]}». Допустимо до {limit} символов.")
        if key == "phone" and (not re.fullmatch(r"\+?[0-9 ()-]{7,30}", value)
                               or not 7 <= len(re.findall(r"[0-9]", value)) <= 15):
            raise ValueError("Укажите телефон с 7–15 цифрами. Можно использовать +, пробелы, скобки и дефисы.")
        data[key] = value or None

    if "technician_id" in allowed and "technician_id" in request.form:
        selected = request.form["technician_id"]
        if selected and selected not in {str(uid) for uid in technicians}:
            raise ValueError("Выберите действующего мастера из списка.")
        data["technician_id"] = int(selected) if selected else None
    if "cost" in allowed and "cost" in request.form:
        raw = request.form["cost"].strip()
        if not raw:
            data["cost_kopecks"] = None
        else:
            try:
                data["cost_kopecks"] = parse_price(raw)
            except ValueError as exc:
                raise ValueError("Укажите стоимость в рублях, например 1250,50, или оставьте поле пустым.") from exc
    if "status" in allowed and "status" in request.form:
        target = request.form["status"]
        if target != repair["status"] and target != NEXT.get(repair["status"]):
            raise ValueError("Недопустимый переход. Выберите следующий этап ремонта.")
        data["status"] = target
    if data["status"] in ("diagnostics", "in_repair", "ready") and not data["technician_id"]:
        raise ValueError("Для продолжения ремонта назначьте мастера.")
    return data


def save_repair(db, repair, data, technicians):
    if not repair:
        data["accepted_by"] = g.user["id"]
        repair_id = db.execute(
            """INSERT INTO repairs (accepted_by, customer_name, phone, device_type, model,
                                     serial_number, problem, technician_id)
               VALUES (:accepted_by, :customer_name, :phone, :device_type, :model,
                       :serial_number, :problem, :technician_id)""", data,
        ).lastrowid
        changes = ["Статус «Принят»."]
        if data["technician_id"]:
            changes.append("Назначен мастер " + show_value("technician_id", data["technician_id"], technicians))
        log_change(db, repair_id, "intake", changes)
        return repair_id

    changes = []
    for field, label in LABELS.items():
        if repair[field] != data[field]:
            before = show_value(field, repair[field], technicians)
            after = show_value(field, data[field], technicians)
            changes.append(f"{label} «{before}» → «{after}»")
    if not changes:
        raise ValueError("В заявке нет изменений.")
    db.execute(
        """UPDATE repairs SET customer_name=:customer_name, phone=:phone, device_type=:device_type,
           model=:model, serial_number=:serial_number, problem=:problem, technician_id=:technician_id,
           diagnosis=:diagnosis, work_done=:work_done, cost_kopecks=:cost_kopecks, status=:status
           WHERE id=:id""", data,
    )
    action = "progress" if data["status"] != repair["status"] else "repair_edit"
    log_change(db, repair["id"], action, changes)
    return repair["id"]


def stale_page():
    return render_template("error.html", title="Заявка изменилась. Откройте её заново."), 409


@repairs.route("/new", methods=["GET", "POST"])
@repairs.route("/<int:repair_id>/edit", methods=["GET", "POST"])
def form(repair_id=None):
    role = g.user["role"]
    if repair_id is None and role != "seller":
        abort(403)

    error = None
    posting = request.method == "POST"
    try:
        with get_db() as db:
            if posting:
                begin_write(db)
            else:
                db.execute("BEGIN")
            repair = get_repair(db, repair_id) if repair_id is not None else None
            closed = repair and repair["status"] in CLOSED
            if closed and role != "admin":
                abort(403)
            if posting and repair and request.form.get("revision") != str(repair["revision"]):
                return stale_page()

            allowed = set()
            if role in ("seller", "admin"):
                allowed.update(INTAKE)
                if not closed:
                    allowed.add("technician_id")
            if role in ("technician", "admin"):
                allowed.update(SERVICE)
                if not closed:
                    allowed.add("status")

            technicians = dict(db.execute(
                "SELECT id, full_name FROM employees WHERE role='technician' AND is_active=1 ORDER BY full_name"
            ))
            if posting:
                data = parse_fields(repair, allowed, technicians)
                names = technicians.copy()
                if repair and repair["technician_id"]:
                    names[repair["technician_id"]] = repair["technician"]
                saved_id = save_repair(db, repair, data, names)
    except ValueError as exc:
        error = str(exc)
    else:
        if posting:
            flash("Изменения сохранены." if repair else "Устройство принято.")
            return redirect(url_for("repairs.detail", repair_id=saved_id))

    title = f"Изменить заявку № {repair_id}" if repair else "Приём устройства"
    return render_template("repair_form.html", title=title, active="repairs", repair=repair, allowed=allowed,
                           technicians=technicians, labels=LABELS, statuses=STATUSES, next_status=NEXT,
                           error=error), 400 if error else 200


@repairs.post("/<int:repair_id>/issue")
def issue(repair_id):
    if g.user["role"] != "seller":
        abort(403)
    return close_repair(repair_id, "issued")


@repairs.post("/<int:repair_id>/cancel")
def cancel(repair_id):
    if g.user["role"] != "admin":
        abort(403)
    return close_repair(repair_id, "cancelled")


def close_repair(repair_id, target):
    check_fields({"reason"} if target == "cancelled" else set())
    with get_db() as db:
        begin_write(db)
        repair = get_repair(db, repair_id)
        if repair["status"] in CLOSED:
            return render_template("error.html", title="Заявка уже закрыта."), 409
        if request.form.get("revision") != str(repair["revision"]):
            return stale_page()
        if target == "issued" and repair["status"] != "ready":
            return render_template("error.html", title="Устройство ещё не готово к выдаче."), 409
        reason = request.form.get("reason", "").strip()
        if len(reason) > 500:
            abort(400)
        db.execute("UPDATE repairs SET status=? WHERE id=?", (target, repair_id))
        change = f"Статус «{STATUSES[repair['status']]}» → «{STATUSES[target]}»"
        log_change(db, repair_id, "issue" if target == "issued" else "repair_cancel", [change], reason or None)
    flash("Устройство выдано." if target == "issued" else "Заявка отменена.")
    return redirect(url_for("repairs.detail", repair_id=repair_id))
