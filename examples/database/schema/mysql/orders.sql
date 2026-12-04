CREATE TABLE demo_orders (
    id BIGINT PRIMARY KEY NOT NULL,
    customer_id BIGINT NOT NULL,
    total_cents BIGINT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES demo_customers(id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4;
