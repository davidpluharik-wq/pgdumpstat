--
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
