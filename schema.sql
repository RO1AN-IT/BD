DROP TABLE IF EXISTS order_item;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS subscription;
DROP TABLE IF EXISTS "user";
DROP TABLE IF EXISTS stock_batch;
DROP TABLE IF EXISTS supplier;
DROP TABLE IF EXISTS package_variant;
DROP TABLE IF EXISTS composition;
DROP TABLE IF EXISTS product;
DROP TABLE IF EXISTS sub_category;
DROP TABLE IF EXISTS category;

CREATE TABLE category (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    description TEXT
);

CREATE TABLE sub_category (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    description TEXT,
    parent_id   INT REFERENCES category(id)
);

CREATE TABLE product (
    id              SERIAL PRIMARY KEY,
    category_id     INT NOT NULL REFERENCES sub_category(id),
    name            VARCHAR(200) NOT NULL,
    description     TEXT,
    brand           VARCHAR(100),
    shelf_life_days INT
);

CREATE TABLE composition (
    product_id INT PRIMARY KEY REFERENCES product(id),
    calories   DECIMAL(8,2),
    proteins   DECIMAL(5,2),
    fats       DECIMAL(8,2),
    carbs      DECIMAL(8,2),
    additives  TEXT,
    has_sugar  BOOLEAN,
    is_vegan   BOOLEAN,
    has_gluten BOOLEAN
);

CREATE TABLE package_variant (
    id                 SERIAL PRIMARY KEY,
    product_id         INT NOT NULL REFERENCES product(id),
    sku                VARCHAR(50) NOT NULL UNIQUE,
    weight             DECIMAL(8,3),
    price              DECIMAL(10,2),
    wholesale_discount DECIMAL(5,2),
    sale_type          VARCHAR(10)
);

CREATE TABLE supplier (
    id      SERIAL PRIMARY KEY,
    name    VARCHAR(200) NOT NULL,
    details TEXT,
    phone   VARCHAR(20),
    email   VARCHAR(255),
    inn     VARCHAR(12)
);

CREATE TABLE stock_batch (
    id                 SERIAL PRIMARY KEY,
    package_variant_id INT NOT NULL REFERENCES package_variant(id),
    supplier_id        INT NOT NULL REFERENCES supplier(id),
    batch_number       VARCHAR(50),
    production_date    DATE,
    expiry_date        DATE,
    quantity           INT NOT NULL DEFAULT 0,
    CHECK (quantity >= 0),
    CHECK (expiry_date >= production_date)
);

CREATE TABLE "user" (
    id              SERIAL PRIMARY KEY,
    full_name       VARCHAR(150),
    phone           VARCHAR(20),
    address         TEXT,
    profile_data    TEXT,
    is_legal_entity BOOLEAN,
    registered_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE subscription (
    id                 SERIAL PRIMARY KEY,
    user_id            INT NOT NULL UNIQUE REFERENCES "user"(id),
    delivery_interval  VARCHAR(50),
    status             VARCHAR(20),
    next_delivery_date DATE
);

CREATE TABLE orders (
    id               SERIAL PRIMARY KEY,
    user_id          INT NOT NULL REFERENCES "user"(id),
    delivery_address TEXT,
    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    total_cost       DECIMAL(12,2),
    status           VARCHAR(50)
);

CREATE TABLE order_item (
    id                 SERIAL PRIMARY KEY,
    order_id           INT NOT NULL REFERENCES orders(id),
    package_variant_id INT NOT NULL REFERENCES package_variant(id),
    quantity           INT NOT NULL,
    price              DECIMAL(10,2) NOT NULL,
    CHECK (quantity > 0),
    CHECK (price > 0)
);
