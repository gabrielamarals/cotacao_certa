-- Dados e identidades exclusivos do laboratório fictício.
CREATE TABLE pedidos (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cliente VARCHAR(100) NOT NULL,
    status VARCHAR(30) NOT NULL,
    total_centavos INTEGER NOT NULL CHECK (total_centavos >= 0)
);

INSERT INTO pedidos (cliente, status, total_centavos) VALUES
    ('Cliente Fictício A', 'pendente', 12990),
    ('Cliente Fictício B', 'aprovado', 45900),
    ('Cliente Fictício C', 'entregue', 8790);

CREATE ROLE erp_reader LOGIN PASSWORD 'erp_lab_reader'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
CREATE ROLE monitor_reader LOGIN PASSWORD 'erp_lab_monitor'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;

ALTER ROLE erp_reader SET default_transaction_read_only = on;
ALTER ROLE monitor_reader SET default_transaction_read_only = on;

REVOKE ALL ON DATABASE erp_lab FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON TABLE pedidos FROM PUBLIC;
GRANT CONNECT ON DATABASE erp_lab TO erp_reader, monitor_reader;
GRANT USAGE ON SCHEMA public TO erp_reader;
GRANT SELECT ON TABLE pedidos TO erp_reader;
