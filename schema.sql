CREATE TABLE IF NOT EXISTS employees (
    id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL CHECK (trim(full_name) <> ''),
    login TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (trim(login) <> ''),
    password_hash TEXT NOT NULL CHECK (password_hash <> ''),
    role TEXT NOT NULL CHECK (role IN ('admin', 'seller', 'technician')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    session_version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> '')
) STRICT;

CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> '')
) STRICT;

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (trim(sku) <> ''),
    name TEXT NOT NULL CHECK (trim(name) <> ''),
    category_id INTEGER NOT NULL REFERENCES categories(id),
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
    price_kopecks INTEGER NOT NULL CHECK (price_kopecks >= 0),
    stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1))
) STRICT;

CREATE INDEX IF NOT EXISTS products_by_category ON products(category_id, is_archived);

CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY,
    seller_id INTEGER NOT NULL REFERENCES employees(id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('completed', 'cancelled')),
    total_kopecks INTEGER NOT NULL CHECK (total_kopecks >= 0)
) STRICT;

CREATE TABLE IF NOT EXISTS sale_items (
    sale_id INTEGER NOT NULL REFERENCES sales(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_kopecks INTEGER NOT NULL CHECK (unit_price_kopecks >= 0),
    PRIMARY KEY (sale_id, product_id)
) STRICT;

-- Номер заявки совпадает с её id. Связь с покупкой не требуется.
CREATE TABLE IF NOT EXISTS repairs (
    id INTEGER PRIMARY KEY,
    accepted_by INTEGER NOT NULL REFERENCES employees(id),
    accepted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    customer_name TEXT NOT NULL CHECK (trim(customer_name) <> ''),
    phone TEXT NOT NULL CHECK (trim(phone) <> ''),
    device_type TEXT NOT NULL CHECK (trim(device_type) <> ''),
    model TEXT NOT NULL CHECK (trim(model) <> ''),
    serial_number TEXT,
    problem TEXT NOT NULL CHECK (trim(problem) <> ''),
    technician_id INTEGER REFERENCES employees(id),
    diagnosis TEXT,
    work_done TEXT,
    cost_kopecks INTEGER CHECK (cost_kopecks >= 0),
    status TEXT NOT NULL DEFAULT 'accepted'
        CHECK (status IN ('accepted', 'diagnostics', 'in_repair', 'ready', 'issued', 'cancelled'))
) STRICT;

CREATE INDEX IF NOT EXISTS repairs_by_technician ON repairs(technician_id, status);

-- Каждая запись относится либо к продаже, либо к заявке.
CREATE TABLE IF NOT EXISTS change_history (
    id INTEGER PRIMARY KEY,
    sale_id INTEGER REFERENCES sales(id),
    repair_id INTEGER REFERENCES repairs(id),
    employee_id INTEGER NOT NULL REFERENCES employees(id),
    changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    action TEXT NOT NULL CHECK (trim(action) <> ''),
    details TEXT NOT NULL CHECK (trim(details) <> ''),
    reason TEXT,
    CHECK ((sale_id IS NULL) <> (repair_id IS NULL)),
    CHECK (sale_id IS NULL OR action = 'created' OR length(trim(coalesce(reason, ''))) > 0)
) STRICT;

CREATE INDEX IF NOT EXISTS history_by_sale ON change_history(sale_id);
CREATE INDEX IF NOT EXISTS history_by_repair ON change_history(repair_id);

CREATE TABLE IF NOT EXISTS restock_requests (
    id INTEGER PRIMARY KEY,
    seller_id INTEGER NOT NULL REFERENCES employees(id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'received', 'rejected', 'cancelled')),
    comment TEXT
) STRICT;

CREATE TABLE IF NOT EXISTS restock_items (
    request_id INTEGER NOT NULL REFERENCES restock_requests(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (request_id, product_id)
) STRICT;

CREATE TABLE IF NOT EXISTS restock_history (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES restock_requests(id),
    employee_id INTEGER NOT NULL REFERENCES employees(id),
    changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'received', 'rejected', 'cancelled')),
    details TEXT NOT NULL,
    comment TEXT
) STRICT;

CREATE INDEX IF NOT EXISTS restock_events ON restock_history(request_id);
