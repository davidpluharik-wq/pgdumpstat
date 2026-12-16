#!/usr/bin/env python3
"""Generate the deterministic pgdumpstat example dumps and TOC lists.

Usage:
    python tools/make_demo.py           # write examples/
    python tools/make_demo.py --check   # verify examples/ without writing
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "examples"


def copy_rows(rows: List[List[str]]) -> str:
    return "\n".join("\t".join(row) for row in rows)


SHOPDB_SQL = r"""--
-- PostgreSQL database dump
--

\restrict 2f8c1d4e9a7b6c5d4e3f2a1b0c9d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a3b2c1d

-- Dumped from database version 18.7 (Debian 18.7-1)
-- Dumped by pg_dump version 18.7 (Debian 18.7-1)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: audit; Type: SCHEMA; Schema: -; Owner: etl
--

CREATE SCHEMA audit;

ALTER SCHEMA audit OWNER TO etl;

--
-- Name: shop; Type: SCHEMA; Schema: -; Owner: shop_owner
--

CREATE SCHEMA shop;

ALTER SCHEMA shop OWNER TO shop_owner;

--
-- Name: citext; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS citext WITH SCHEMA public;

--
-- Name: EXTENSION citext; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON EXTENSION citext IS 'Case-insensitive character string type.';

--
-- Name: pgcrypto; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;

--
-- Name: order_status; Type: TYPE; Schema: shop; Owner: shop_owner
--

CREATE TYPE shop.order_status AS ENUM (
    'new',
    'paid',
    'shipped',
    'cancelled'
);

ALTER TYPE shop.order_status OWNER TO shop_owner;

--
-- Name: money_pair; Type: TYPE; Schema: shop; Owner: shop_owner
--

CREATE TYPE shop.money_pair AS (
    amount numeric,
    currency text
);

ALTER TYPE shop.money_pair OWNER TO shop_owner;

--
-- Name: email; Type: DOMAIN; Schema: shop; Owner: shop_owner
--

CREATE DOMAIN shop.email AS citext
    CONSTRAINT email_check CHECK ((VALUE ~~ '%@%'::text));

ALTER DOMAIN shop.email OWNER TO shop_owner;

--
-- Name: order_total; Type: FUNCTION; Schema: shop; Owner: shop_owner
--

CREATE FUNCTION shop.order_total(p_customer bigint) RETURNS bigint
    LANGUAGE sql STABLE
    AS $$ SELECT coalesce(sum(total_cents), 0)::bigint FROM shop.orders WHERE customer_id = p_customer $$;

ALTER FUNCTION shop.order_total(bigint) OWNER TO shop_owner;

--
-- Name: log_order; Type: FUNCTION; Schema: audit; Owner: etl
--

CREATE FUNCTION audit.log_order() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    INSERT INTO audit.order_log(order_id, logged_at) VALUES (NEW.id, NEW.placed_at);
    RETURN NEW;
END;
$$;

ALTER FUNCTION audit.log_order() OWNER TO etl;

--
-- Name: customers; Type: TABLE; Schema: shop; Owner: shop_owner
--

CREATE TABLE shop.customers (
    id bigint NOT NULL,
    email shop.email NOT NULL,
    display_name text NOT NULL,
    created_at timestamp with time zone DEFAULT '2026-01-01 00:00:00+00'::timestamp with time zone NOT NULL
);

ALTER TABLE shop.customers OWNER TO shop_owner;

--
-- Name: customers_id_seq; Type: SEQUENCE; Schema: shop; Owner: shop_owner
--

CREATE SEQUENCE shop.customers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE shop.customers_id_seq OWNER TO shop_owner;

--
-- Name: customers_id_seq; Type: SEQUENCE OWNED BY; Schema: shop; Owner: shop_owner
--

ALTER SEQUENCE shop.customers_id_seq OWNED BY shop.customers.id;

--
-- Name: orders; Type: TABLE; Schema: shop; Owner: shop_owner
--

CREATE TABLE shop.orders (
    id bigint NOT NULL,
    customer_id bigint NOT NULL,
    status shop.order_status DEFAULT 'new'::shop.order_status NOT NULL,
    total_cents integer NOT NULL,
    placed_at timestamp with time zone DEFAULT '2026-01-01 00:00:00+00'::timestamp with time zone NOT NULL,
    CONSTRAINT orders_total_cents_check CHECK ((total_cents >= 0))
);

ALTER TABLE shop.orders OWNER TO shop_owner;

--
-- Name: orders_id_seq; Type: SEQUENCE; Schema: shop; Owner: shop_owner
--

CREATE SEQUENCE shop.orders_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE shop.orders_id_seq OWNER TO shop_owner;

--
-- Name: orders_id_seq; Type: SEQUENCE OWNED BY; Schema: shop; Owner: shop_owner
--

ALTER SEQUENCE shop.orders_id_seq OWNED BY shop.orders.id;

--
-- Name: order_items; Type: TABLE; Schema: shop; Owner: shop_owner
--

CREATE TABLE shop.order_items (
    order_id bigint NOT NULL,
    sku text NOT NULL,
    quantity integer NOT NULL,
    unit_cents integer NOT NULL
);

ALTER TABLE shop.order_items OWNER TO shop_owner;

--
-- Name: order_log; Type: TABLE; Schema: audit; Owner: etl
--

CREATE TABLE audit.order_log (
    id bigint NOT NULL,
    order_id bigint NOT NULL,
    logged_at timestamp with time zone NOT NULL
);

ALTER TABLE audit.order_log OWNER TO etl;

--
-- Name: order_log_id_seq; Type: SEQUENCE; Schema: audit; Owner: etl
--

CREATE SEQUENCE audit.order_log_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE audit.order_log_id_seq OWNER TO etl;

--
-- Name: order_log_id_seq; Type: SEQUENCE OWNED BY; Schema: audit; Owner: etl
--

ALTER SEQUENCE audit.order_log_id_seq OWNED BY audit.order_log.id;

--
-- Name: customer_totals; Type: VIEW; Schema: shop; Owner: reporting
--

CREATE VIEW shop.customer_totals AS
 SELECT c.id AS customer_id,
    c.email,
    count(o.id) AS order_count,
    COALESCE(sum(o.total_cents), 0) AS total_cents
   FROM (shop.customers c
     LEFT JOIN shop.orders o ON ((o.customer_id = c.id)))
  GROUP BY c.id, c.email;

ALTER VIEW shop.customer_totals OWNER TO reporting;

--
-- Name: TABLE orders; Type: COMMENT; Schema: shop; Owner: shop_owner
--

COMMENT ON TABLE shop.orders IS 'Customer orders with totals in cents.';

--
-- Data for Name: order_log; Type: TABLE DATA; Schema: audit; Owner: etl
--

COPY audit.order_log (id, order_id, logged_at) FROM stdin;
@@ORDER_LOG@@
\.

--
-- Data for Name: customers; Type: TABLE DATA; Schema: shop; Owner: shop_owner
--

COPY shop.customers (id, email, display_name, created_at) FROM stdin;
@@CUSTOMERS@@
\.

--
-- Data for Name: order_items; Type: TABLE DATA; Schema: shop; Owner: shop_owner
--

COPY shop.order_items (order_id, sku, quantity, unit_cents) FROM stdin;
@@ORDER_ITEMS@@
\.

--
-- Data for Name: orders; Type: TABLE DATA; Schema: shop; Owner: shop_owner
--

COPY shop.orders (id, customer_id, status, total_cents, placed_at) FROM stdin;
@@ORDERS@@
\.

--
-- Name: order_log id; Type: DEFAULT; Schema: audit; Owner: etl
--

ALTER TABLE ONLY audit.order_log ALTER COLUMN id SET DEFAULT nextval('audit.order_log_id_seq'::regclass);

--
-- Name: customers id; Type: DEFAULT; Schema: shop; Owner: shop_owner
--

ALTER TABLE ONLY shop.customers ALTER COLUMN id SET DEFAULT nextval('shop.customers_id_seq'::regclass);

--
-- Name: orders id; Type: DEFAULT; Schema: shop; Owner: shop_owner
--

ALTER TABLE ONLY shop.orders ALTER COLUMN id SET DEFAULT nextval('shop.orders_id_seq'::regclass);

--
-- Name: orders_customer_idx; Type: INDEX; Schema: shop; Owner: shop_owner
--

CREATE INDEX orders_customer_idx ON shop.orders USING btree (customer_id);

--
-- Name: customers_email_key; Type: INDEX; Schema: shop; Owner: shop_owner
--

CREATE UNIQUE INDEX customers_email_key ON shop.customers USING btree (email);

--
-- Name: customers_id_seq; Type: SEQUENCE SET; Schema: shop; Owner: shop_owner
--

SELECT pg_catalog.setval('shop.customers_id_seq', 3, true);

--
-- Name: order_log_id_seq; Type: SEQUENCE SET; Schema: audit; Owner: etl
--

SELECT pg_catalog.setval('audit.order_log_id_seq', 2, true);

--
-- Name: orders_id_seq; Type: SEQUENCE SET; Schema: shop; Owner: shop_owner
--

SELECT pg_catalog.setval('shop.orders_id_seq', 4, true);

--
-- Name: customers customers_email_key; Type: CONSTRAINT; Schema: shop; Owner: shop_owner
--

ALTER TABLE ONLY shop.customers
    ADD CONSTRAINT customers_email_key UNIQUE (email);

--
-- Name: customers customers_pkey; Type: CONSTRAINT; Schema: shop; Owner: shop_owner
--

ALTER TABLE ONLY shop.customers
    ADD CONSTRAINT customers_pkey PRIMARY KEY (id);

--
-- Name: order_items order_items_pkey; Type: CONSTRAINT; Schema: shop; Owner: shop_owner
--

ALTER TABLE ONLY shop.order_items
    ADD CONSTRAINT order_items_pkey PRIMARY KEY (order_id, sku);

--
-- Name: orders orders_pkey; Type: CONSTRAINT; Schema: shop; Owner: shop_owner
--

ALTER TABLE ONLY shop.orders
    ADD CONSTRAINT orders_pkey PRIMARY KEY (id);

--
-- Name: order_log order_log_pkey; Type: CONSTRAINT; Schema: audit; Owner: etl
--

ALTER TABLE ONLY audit.order_log
    ADD CONSTRAINT order_log_pkey PRIMARY KEY (id);

--
-- Name: order_items order_items_order_id_fkey; Type: FK CONSTRAINT; Schema: shop; Owner: shop_owner
--

ALTER TABLE ONLY shop.order_items
    ADD CONSTRAINT order_items_order_id_fkey FOREIGN KEY (order_id) REFERENCES shop.orders(id);

--
-- Name: orders orders_customer_id_fkey; Type: FK CONSTRAINT; Schema: shop; Owner: shop_owner
--

ALTER TABLE ONLY shop.orders
    ADD CONSTRAINT orders_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES shop.customers(id);

--
-- Name: orders orders_audit; Type: TRIGGER; Schema: shop; Owner: shop_owner
--

CREATE TRIGGER orders_audit AFTER INSERT ON shop.orders FOR EACH ROW EXECUTE FUNCTION audit.log_order();

--
-- Name: SCHEMA shop; Type: ACL; Schema: -; Owner: shop_owner
--

GRANT USAGE ON SCHEMA shop TO reporting;

--
-- Name: customer_totals; Type: ACL; Schema: shop; Owner: reporting
--

GRANT SELECT ON shop.customer_totals TO reporting;

--
-- PostgreSQL database dump complete
--

\unrestrict 2f8c1d4e9a7b6c5d4e3f2a1b0c9d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a3b2c1d
"""

SHOPDB_SQL = (
    SHOPDB_SQL.replace(
        "@@ORDER_LOG@@",
        copy_rows(
            [
                ["1", "1", "2026-01-05 09:00:00+00"],
                ["2", "3", "2026-01-07 13:00:00+00"],
            ]
        ),
    )
    .replace(
        "@@CUSTOMERS@@",
        copy_rows(
            [
                ["1", "alpha@example.test", "Alpha Trading", "2026-01-02 09:00:00+00"],
                ["2", "beta@example.test", "Beta Studio", "2026-01-03 10:30:00+00"],
                ["3", "gamma@example.test", "Gamma Goods", "2026-01-04 11:45:00+00"],
            ]
        ),
    )
    .replace(
        "@@ORDER_ITEMS@@",
        copy_rows(
            [
                ["1", "SKU-100", "2", "5000"],
                ["1", "SKU-200", "1", "2500"],
                ["2", "SKU-300", "1", "4999"],
                ["3", "SKU-100", "1", "5000"],
                ["3", "SKU-400", "2", "1400"],
            ]
        ),
    )
    .replace(
        "@@ORDERS@@",
        copy_rows(
            [
                ["1", "1", "paid", "12500", "2026-01-05 08:00:00+00"],
                ["2", "1", "shipped", "4999", "2026-01-06 08:30:00+00"],
                ["3", "2", "new", "7800", "2026-01-07 12:00:00+00"],
                ["4", "3", "cancelled", "0", "2026-01-08 13:15:00+00"],
            ]
        ),
    )
)

ROLES_TXT = """# Roles that already exist on the target cluster.
shop_owner
etl
reporting
"""

SHOPDB_LIST = """;
; Archive created at 2026-01-15 09:30:00 UTC
;     dbname: shopdb
;     TOC Entries: 43
;     Compression: gzip
;     Dump Version: 1.16-0
;     Format: CUSTOM
;     Integer: 4 bytes
;     Offset: 8 bytes
;     Dumped from database version: 18.7 (Debian 18.7-1)
;     Dumped by pg_dump version: 18.7 (Debian 18.7-1)
;
;
; Selected TOC Entries:
;
8; 2615 16533 SCHEMA - audit etl
9; 2615 16532 SCHEMA - shop shop_owner
3673; 0 0 ACL - SCHEMA shop shop_owner
3; 3079 16427 EXTENSION - citext 
4; 3079 16389 EXTENSION - pgcrypto 
3674; 0 0 COMMENT - EXTENSION citext 
954; 1247 16545 TYPE shop money_pair shop_owner
951; 1247 16535 TYPE shop order_status shop_owner
957; 1247 16547 DOMAIN shop email shop_owner
327; 1255 16621 FUNCTION audit log_order() etl
326; 1255 16620 FUNCTION shop order_total(bigint) shop_owner
231; 1259 16605 TABLE audit order_log etl
226; 1259 16551 TABLE shop customers shop_owner
229; 1259 16587 TABLE shop order_items shop_owner
228; 1259 16567 TABLE shop orders shop_owner
225; 1259 16550 SEQUENCE shop customers_id_seq shop_owner
224; 1259 16549 SEQUENCE shop orders_id_seq shop_owner
230; 1259 16604 SEQUENCE audit order_log_id_seq etl
3677; 0 0 SEQUENCE OWNED BY audit order_log_id_seq etl
3679; 0 0 SEQUENCE OWNED BY shop customers_id_seq shop_owner
3680; 0 0 SEQUENCE OWNED BY shop orders_id_seq shop_owner
3488; 2604 16554 DEFAULT shop customers id shop_owner
3490; 2604 16570 DEFAULT shop orders id shop_owner
3493; 2604 16608 DEFAULT audit order_log id etl
3666; 0 16605 TABLE DATA audit order_log etl
3661; 0 16551 TABLE DATA shop customers shop_owner
3664; 0 16587 TABLE DATA shop order_items shop_owner
3663; 0 16567 TABLE DATA shop orders shop_owner
3681; 0 0 SEQUENCE SET audit order_log_id_seq etl
3682; 0 0 SEQUENCE SET shop customers_id_seq shop_owner
3683; 0 0 SEQUENCE SET shop orders_id_seq shop_owner
3507; 2606 16614 CONSTRAINT audit order_log order_log_pkey etl
3498; 2606 16565 CONSTRAINT shop customers customers_email_key shop_owner
3500; 2606 16563 CONSTRAINT shop customers customers_pkey shop_owner
3505; 2606 16598 CONSTRAINT shop order_items order_items_pkey shop_owner
3503; 2606 16580 CONSTRAINT shop orders orders_pkey shop_owner
3501; 1259 16586 INDEX shop orders_customer_idx shop_owner
3502; 1259 16587 INDEX shop customers_email_key shop_owner
3509; 2606 16599 FK CONSTRAINT shop order_items order_items_order_id_fkey shop_owner
3508; 2606 16581 FK CONSTRAINT shop orders orders_customer_id_fkey shop_owner
3510; 2620 16622 TRIGGER shop orders orders_audit shop_owner
3678; 0 0 COMMENT shop TABLE orders shop_owner
232; 1259 16615 VIEW shop customer_totals reporting
"""

ISSUES_SQL = r"""--
-- PostgreSQL database dump
--

-- Dumped from database version 18.7 (Debian 18.7-1)
-- Dumped by pg_dump version 16.4

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET row_security = off;

\restrict 9e8d7c6b5a4f3e2d1c0b9a8f7e6d5c4b3a2f1e0d9c8b7a6f5e4d3c2b1a0f9e8d

\! echo restore hooks are not part of a SQL dump

--
-- Name: orders; Type: TABLE; Schema: shop; Owner: shop_owner
--

CREATE TABLE shop.orders (
    id integer NOT NULL,
    customer_id integer,
    total_cents integer,
    tags citext
);

--
-- Name: ghost; Type: TABLE; Schema: public
--

CREATE TABLE public.notes (
    id integer PRIMARY KEY,
    order_id integer,
    body text
);

INSERT INTO public.notes (id, order_id, body) VALUES (1, 10, 'first note');

--
-- Name: notes; Type: TABLE; Schema: public
--

CREATE TABLE public.notes (
    id integer PRIMARY KEY,
    order_id integer,
    body text
);

ALTER TABLE ONLY public.notes ALTER COLUMN id SET DEFAULT nextval('shop.late_seq'::regclass);

ALTER TABLE ONLY public.notes
    ADD CONSTRAINT notes_order_id_fkey FOREIGN KEY (order_id) REFERENCES shop.orders(id);

ALTER TABLE ONLY public.notes OWNER TO ghost_owner;

SELECT pg_catalog.setval('shop.missing_seq', 7, true);

CREATE SEQUENCE shop.late_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- PostgreSQL database dump complete
--

\unrestrict 9e8d7c6b5a4f3e2d1c0b9a8f7e6d5c4b3a2f1e0d9c8b7a6f5e4d3c2b1a0f9e8d
"""

ISSUES_LIST = """;
; Archive created at 2026-01-15 09:30:00 UTC
;     dbname: shopdb
;     TOC Entries: 7
;     Compression: gzip
;     Dump Version: 1.16-0
;     Format: CUSTOM
;     Integer: 4 bytes
;     Offset: 8 bytes
;     Dumped from database version: 18.7
;     Dumped by pg_dump version: 18.7
;
;
; Selected TOC Entries:
;
9; 2615 16532 SCHEMA - shop shop_owner
3661; 0 16551 TABLE DATA shop orders shop_owner
228; 1259 16567 TABLE shop orders
229; 1259 16587 TABLE shop order_items shop_owner
229; 1259 16587 TABLE shop order_items shop_owner
3681; 0 0 SEQUENCE SET shop missing_seq shop_owner
"""

FILES: Dict[str, str] = {
    "shopdb.sql": SHOPDB_SQL,
    "shopdb.list": SHOPDB_LIST,
    "roles.txt": ROLES_TXT,
    "issues.sql": ISSUES_SQL,
    "issues.list": ISSUES_LIST,
}


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the pgdumpstat example fixtures.")
    parser.add_argument("--check", action="store_true", help="verify files without writing")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output directory")
    args = parser.parse_args(argv)
    out = Path(args.out)
    stale = []
    for name, content in FILES.items():
        path = out / name
        data = content.encode("utf-8")
        if args.check:
            if not path.is_file() or path.read_bytes() != data:
                stale.append(name)
        else:
            out.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    if args.check:
        if stale:
            print("examples/ is out of date: {}".format(", ".join(sorted(stale))))
            return 1
        print("examples/ is up to date ({} files)".format(len(FILES)))
        return 0
    print("wrote {} files to {}".format(len(FILES), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
