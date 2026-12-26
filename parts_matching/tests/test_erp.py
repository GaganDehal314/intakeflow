"""The hand-off: records read from a database, orders entered into an ERP over HTTP."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import yaml
from intakeflow.config import load_config
from intakeflow.erp import Connections
from intakeflow.llm import FakeLLM
from intakeflow.models import utcnow
from test_pipeline import TABLES, Desk, codes

from partsmatch.pipeline import PartsPipeline

ORDER = dict(kind="purchase_order", lines=[{"description": "Hex bolts 3/8-16 x 1 grade 8 yellow zinc", "their_part_number": "88-104", "quantity": 2, "uom": "box of 100", "unit_price": 20.0, "price_per": "C", "extension": 40.0},
                                           {"description": "6205-2RS bearing SKF", "quantity": 2, "uom": "EA"}],
             po_number="PO 4711/A", po_date="2026-12-21", customer_name="Hollis Machine", requested_delivery_date="2027-01-08")


class Erp:
    """A small order system behind a real port: it knows its orders, checks the token, and can be out of order."""

    def __init__(self):
        self.orders, self.quotes, self.keys, self.down = [], [], {}, False
        erp = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                q = parse_qs(urlparse(self.path).query)
                self.answer(503, {}) if erp.down else self.answer(200, [o for o in erp.orders if [o["customer_id"]] == q["customer"] and [o["po_number"]] == q["po"]])

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers["Authorization"] != "Bearer secret":
                    return self.answer(401, {"error": "sign in"})
                if erp.down:
                    return self.answer(503, {"error": "backup running"})
                store = erp.orders if self.path == "/sales-orders" else erp.quotes
                key = self.headers["Idempotency-Key"]
                if key not in erp.keys:
                    erp.keys[key] = {**body, "id": len(erp.keys) + 1, "number": f"SO-{len(erp.keys) + 1}"}
                    store.append(erp.keys[key])
                return self.answer(201, erp.keys[key])

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def erp():
    e = Erp()
    yield e
    e.server.shutdown()
    e.server.server_close()


def connect(desk: Desk, *presets: str, transport=None) -> Desk:
    f = desk.root / "config.yaml"
    f.write_text(yaml.safe_dump({**yaml.safe_load(f.read_text()), "apply_presets": [f"erp/{p}.yaml" for p in presets]}))
    cfg = load_config(f)
    as_of = desk.p.ctx.as_of
    desk.p = PartsPipeline(cfg, llm=FakeLLM(desk.answer), **({"connections": Connections(cfg, transport)} if transport else {}))
    desk.p.ctx.as_of = as_of
    return desk


@pytest.fixture
def desk(tmp_path, erp, monkeypatch):
    monkeypatch.setenv("ERP_URL", erp.url)
    monkeypatch.setenv("ERP_TOKEN", "secret")
    db = sqlite3.connect(tmp_path / "erp.db")
    head = {"item_master": "item_number, description, brand, mfr_part, base_uom, box_qty, list_price, price_per, cost, lead_days, status, replaced_by", "stock_by_bin": "item_number, warehouse, bin, on_hand, reserved"}
    for table, name in (("item_master", "items"), ("stock_by_bin", "stock")):
        db.execute(f"CREATE TABLE {table} ({head[table]})")
        for r in TABLES[name][1]:
            db.execute(f"INSERT INTO {table} VALUES ({','.join('?' * (head[table].count(',') + 1))})", [v or None for v in r.split(",")])
    db.commit()
    monkeypatch.setenv("PARTS_DB", f"sqlite:///{tmp_path / 'erp.db'}")
    d = Desk(tmp_path / "t")
    (d.root / "reference/items.csv").unlink()  # nothing may be read from the files any more
    (d.root / "reference/stock.csv").unlink()
    d.db = db
    return connect(d, "database", "rest")


def send(desk, **more):
    o = {**ORDER, **more}
    return desk.pdf(o.pop("kind"), o.pop("lines"), **o)


def test_an_order_goes_from_the_database_into_the_erp(desk, erp):
    j = send(desk)
    assert (j.status, codes(j)) == ("exported", []), [d.message for d in j.deliveries]
    (o,) = erp.orders
    assert (o["customer_id"], o["po_number"], o["po_date"], j.deliveries[0].external_number) == ("C1", "PO 4711/A", "2026-12-21", "SO-1")
    a, b = o["lines"]
    assert (a["item_number"], a["quantity"], a["unit"], a["unit_price"], a["customer_part_number"]) == ("F-1001", 200, "EA", 0.2, "88-104")  # not the 2 of "2 boxes"
    assert a["picks"] == [{"warehouse": "CHI", "bin": "A-01", "quantity": 200}] and a["back_order"] == 0
    assert (b["item_number"], b["quantity"], b["unit_price"]) == ("B-4001", 2, 12.6)


def test_an_order_somebody_already_typed_in_is_not_entered_twice(desk, erp):
    erp.orders.append({"customer_id": "C1", "po_number": "PO 4711/A", "id": 9, "number": "SO-900"})
    j = send(desk)
    assert j.status != "exported" and "SO-900" in j.deliveries[0].message and len(erp.orders) == 1


def test_the_erp_is_down_for_a_while(desk, erp):
    erp.down = True
    j = send(desk)
    assert j.status != "exported" and j.deliveries[0].retryable and not erp.orders
    erp.down = False
    assert desk.p.retry_due(utcnow() + timedelta(minutes=5)) == 1
    assert desk.p.jobs.get(j.id).status == "exported" and len(erp.orders) == 1


def test_a_quote_goes_to_the_erp_after_a_person_settled_it(desk, erp):
    j = desk.pdf("quote_request", [{"description": "3/8-16 x 1 hex cap screw", "quantity": 100}], request_number="R-1")
    assert j.status == "needs_review" and not erp.quotes
    desk.p.choose_match(j.id, "lines[0].item", {"item_number": "F-1004"}, False, actor="Dana")
    assert desk.p.approve(j.id, "Dana").status == "exported"
    (q,) = erp.quotes
    assert (q["reference"], q["lines"][0]["item_number"], q["lines"][0]["quantity"], q["lines"][0]["unit_price"]) == ("R-1", "F-1004", 100, 0.144)


def test_new_stock_in_the_database_is_seen_without_a_restart(desk):
    line = [{"description": "chain #40 roller 10ft", "quantity": 25}]
    first = desk.pdf("quote_request", line, request_number="R-1")
    assert first.document.line_resolved[0]["short"] == 5
    desk.db.execute("UPDATE stock_by_bin SET on_hand = 60 WHERE item_number = 'C-6001'")
    desk.db.commit()
    desk.p.refs.load()
    assert desk.pdf("quote_request", line, request_number="R-2").document.line_resolved[0]["short"] == 0


@pytest.mark.parametrize("name", ["business_central", "sap"])
def test_sap_and_business_central_get_pieces_not_boxes(tmp_path, monkeypatch, name):
    for k, v in {"BC_COMPANY_ID": "c", "BC_TENANT_ID": "t", "BC_CLIENT_ID": "i", "BC_CLIENT_SECRET": "s", "SAP_ODATA_URL": "https://sap.example/api", "SAP_USER": "u", "SAP_PASSWORD": "p"}.items():
        monkeypatch.setenv(k, v)
    sent = []

    def server(r: httpx.Request) -> httpx.Response:
        if "login.microsoftonline" in r.url.host:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if r.method == "GET":
            assert "filter" not in str(r.url) or "PO 4711/A" in r.url.params["$filter"]
            return httpx.Response(200, headers={"x-csrf-token": "t"}, json={"value": []} if name != "sap" else {"d": {"results": []}})
        sent.append(json.loads(r.content))
        return httpx.Response(201, json={"id": "g", "number": "S-1", "d": {"SalesOrder": "1"}})

    j = send(connect(Desk(tmp_path / "t"), name, transport=httpx.MockTransport(server)))
    assert j.status == "exported", [d.message for d in j.deliveries]
    (o,) = sent
    if name == "sap":
        assert o["SoldToParty"] == "C1" and o["to_Item"][0] == {"Material": "F-1001", "MaterialByCustomer": "88-104", "RequestedQuantity": "200", "RequestedQuantityUnit": "EA"}
    else:
        assert o["salesOrderLines"][0] == {"lineType": "Item", "lineObjectNumber": "F-1001", "quantity": 200, "unitOfMeasureCode": "EA", "unitPrice": 0.2}


def test_the_netsuite_order(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric import rsa

    d = Desk(tmp_path / "t")
    (tmp_path / "t/key.pem").write_bytes(rsa.generate_private_key(65537, 3072).private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()))
    for k, v in {"ACCOUNT_ID": "1", "CLIENT_ID": "c", "CERTIFICATE_ID": "x", "PRIVATE_KEY_PATH": "key.pem"}.items():
        monkeypatch.setenv(f"NETSUITE_{k}", v)
    f = d.root / "reference/items.csv"
    rows = f.read_text().splitlines()
    f.write_text("\n".join([rows[0] + ",netsuite_id"] + [f"{r},{700 + i}" for i, r in enumerate(rows[1:])]))
    sent = []

    def server(r: httpx.Request) -> httpx.Response:
        if r.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if r.method == "PUT":
            sent.append(json.loads(r.content))
            return httpx.Response(204)
        return httpx.Response(200, json={"id": "8812", "tranId": "SO10044"})

    j = send(connect(d, "netsuite", transport=httpx.MockTransport(server)))
    assert j.status == "exported", [x.message for x in j.deliveries]
    assert sent[0]["item"]["items"][0] == {"item": {"id": "700"}, "quantity": 200, "price": {"id": "-1"}, "rate": 0.2}


def test_a_preset_that_sends_the_printed_quantity_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("MIDDLEWARE_URL", "https://x.example")
    monkeypatch.setenv("MIDDLEWARE_TOKEN", "t")
    d = Desk(tmp_path / "t")
    f = d.root / "config.yaml"
    f.write_text(yaml.safe_dump({**yaml.safe_load(f.read_text()), "apply_presets": ["middleware_sales_order"]}))
    with pytest.raises(ValueError, match="as printed"):
        PartsPipeline(load_config(f), llm=FakeLLM(d.answer))
