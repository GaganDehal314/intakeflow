"""ERP clients and presets against recorded-style answers (no live ERP account was used)."""

from __future__ import annotations

import json
from datetime import timedelta
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from conftest import ROOT, make_pipeline, summit_order, text_pdf
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from intakeflow.config import NetSuiteConnection, QuickBooksConnection, RestConnection, load_config
from intakeflow.erp import Connections, DeliveryError, NetSuite, QuickBooks, Rest, render_body
from intakeflow.models import utcnow
from intakeflow.orchestrator import Conflict

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
TEXT = "a page with enough words on it to count as a text layer"

CTX = {"header": {"po": "A1", "date": "2026-12-05", "empty": "", "freight": 12.5, "zero": 0}, "resolved": {"c": "7"}, "job_id": "j9",
       "lines": [{"q": 2, "item": "X"}, {"q": 3, "item": "Y"}], "lookup": lambda t, c, v: [{"id": f"{t}-{v}"}] if v != "Y2" else []}


def test_record_templates():
    out = render_body({
        "a": "$header.po", "d": "$header.date|date:%m/%d/%Y", "gone": "$header.empty", "nested": {"only": "$header.empty"},
        "memo": "IntakeFlow {job_id}", "money": "$$5", "dflt": "$header.empty|default:9|int", "fixed": "=4000|lookup:acct.no.id",
        "rows": [{"$each": "lines", "qty": "$line.q|number", "item": {"id": "$line.item|lookup:items.n.id"}},
                 {"$if": "header.freight", "amount": "$header.freight"}, {"$if": "header.zero", "amount": 1}],
    }, CTX)
    assert out == {"a": "A1", "d": "12/05/2026", "memo": "IntakeFlow j9", "money": "$5", "dflt": 9, "fixed": "acct-4000",
                   "rows": [{"qty": 2.0, "item": {"id": "items-X"}}, {"qty": 3.0, "item": {"id": "items-Y"}}, {"amount": 12.5}]}
    with pytest.raises(DeliveryError, match="no id for it in the items table"):
        render_body({"x": "=Y2|lookup:items.n.id"}, CTX)


class FakeNetSuite:
    def __init__(self):
        self.records: dict[str, dict] = {}
        self.requests: list[httpx.Request] = []
        self.answers: list[httpx.Response] = []  # returned first, one per record PUT
        self.tables = {"customer c": [{"customer_id": "501", "name": "Summit Hardware & Tool Co.", "alias_names": "", "email_domains": "ap@summithw.com",
                                       "bill_to_line1": "88 Ridge Rd", "bill_to_city": "Denver", "bill_to_state": "CO", "bill_to_postal_code": "80205", "payment_terms": "Net 30"}],
                       "customerAddressbook b JOIN": [{"customer_id": "501", "ship_to_id": "9001", "name": "Summit Hardware", "line1": "88 Ridge Rd", "line2": None,
                                                       "city": "Denver", "state": "CO", "postal_code": "80205", "country": "US"}],
                       "FROM item": [{"netsuite_id": str(700 + i), "item_number": n, "legacy_item_number": "", "description": n, "upc": "", "base_uom": ""}
                                     for i, n in enumerate(["HX-1420-ZP", "NT-1420-SS"])]}

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.requests.append(r)
        path = r.url.path
        if path.endswith("/oauth2/v1/token"):
            form = {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
            head = jwt.get_unverified_header(form["client_assertion"])
            claims = jwt.decode(form["client_assertion"], KEY.public_key(), algorithms=["PS256"], audience=str(r.url))
            assert head["kid"] == "cert" and claims["iss"] == "client" and claims["exp"] - claims["iat"] <= 3600
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert r.headers["authorization"] == "Bearer tok"
        if path.endswith("/suiteql"):
            assert r.headers["prefer"] == "transient"
            q = json.loads(r.content)["q"]
            rows = next((v for k, v in self.tables.items() if k in " ".join(q.split())), [])
            off = int(r.url.params["offset"])
            return httpx.Response(200, json={"items": [{"links": [], **x} for x in rows[off:off + 1]], "totalResults": len(rows)})
        eid = path.rsplit("eid:", 1)[1]
        if r.method == "PUT":
            if self.answers:
                return self.answers.pop(0)
            self.records[eid] = json.loads(r.content)
            return httpx.Response(204)
        return httpx.Response(200, json={"id": "8812", "tranId": "SO10044"})


NS = dict(type="netsuite", account_id="1234567_SB1", client_id="client", certificate_id="cert", private_key=PEM)


def netsuite(fake, tmp_path) -> NetSuite:
    return NetSuite(NetSuiteConnection(**NS), tmp_path, httpx.MockTransport(fake))


def test_netsuite_create_and_read_back(tmp_path):
    fake = FakeNetSuite()
    made = netsuite(fake, tmp_path).create("salesOrder", {"entity": {"id": "1"}}, "intakeflow-abc")
    assert (made.id, made.number) == ("8812", "SO10044")
    assert made.url == "https://1234567-sb1.app.netsuite.com/app/accounting/transactions/salesord.nl?id=8812"
    put = next(r for r in fake.requests if r.method == "PUT")
    assert str(put.url) == "https://1234567-sb1.suitetalk.api.netsuite.com/services/rest/record/v1/salesOrder/eid:intakeflow-abc"


def test_netsuite_errors_name_the_field(tmp_path):
    fake = FakeNetSuite()
    fake.answers = [httpx.Response(400, json={"title": "Bad Request", "o:errorDetails": [
        {"detail": "Invalid Field Value 99 for the following field: entity", "o:errorPath": "entity"}]})]
    with pytest.raises(DeliveryError) as e:
        netsuite(fake, tmp_path).create("salesOrder", {}, "k")
    assert "Invalid Field Value 99" in str(e.value) and "[entity]" in str(e.value) and not e.value.retryable


def test_netsuite_query_pages(tmp_path):
    assert [r["item_number"] for r in netsuite(FakeNetSuite(), tmp_path).query("SELECT x FROM item")] == ["HX-1420-ZP", "NT-1420-SS"]


@pytest.fixture
def netsuite_env(monkeypatch, tmp_path):
    for k, v in {"ACCOUNT_ID": "1234567_SB1", "CLIENT_ID": "client", "CERTIFICATE_ID": "cert", "PRIVATE_KEY_PATH": str(tmp_path / "key.pem")}.items():
        monkeypatch.setenv(f"NETSUITE_{k}", v)
    (tmp_path / "key.pem").write_text(PEM)


def order_pipeline(tmp_path, script, fake):
    from conftest import make_tenant

    d = make_tenant(tmp_path, "purchase_order", lambda c: c.update(apply_presets=["netsuite_sales_order"]))
    uom = d / "reference" / "uom.csv"
    uom.write_text("uom_code,aliases,netsuite_unit_id\nEA,EACH,1\nBX,BOX,2\n")
    conns = Connections(load_config(d / "config.yaml"), httpx.MockTransport(fake))
    return make_pipeline(tmp_path, "purchase_order", script, connections=conns)


def send(p, script, number="S-1", **line):
    summit_order(script, number, **line)
    pid = p.enqueue_files([("po.pdf", text_pdf(f"{TEXT} {number}"))], sender="jake@summithw.com")
    p.process_next()
    return p.jobs.packet_jobs(pid)[0]


def test_an_order_becomes_a_netsuite_sales_order(tmp_path, script, netsuite_env):
    fake = FakeNetSuite()
    p = order_pipeline(tmp_path, script, fake)
    job = send(p, script)
    assert job.status == "exported", [f.message for f in job.flags] + [d.message for d in job.deliveries]
    assert fake.records[f"intakeflow-{job.id}"] == {
        "entity": {"id": "501"}, "orderStatus": {"id": "A"}, "otherRefNum": "S-1", "tranDate": "2026-12-14", "shipDate": "2027-01-15",
        "shipAddressList": {"id": "9001"}, "memo": f"IntakeFlow {job.id}",
        "item": {"items": [{"item": {"id": "700"}, "quantity": 12.0, "units": "2", "price": {"id": "-1"}, "rate": 38.0}]}}
    [d] = job.deliveries
    assert (d.external_number, d.status) == ("SO10044", "delivered")
    with pytest.raises(Conflict, match="SO10044"):  # changing our copy would make the two systems disagree
        p.update_document(job.id, {"notes": "x"})


def test_a_refused_order_is_kept_and_can_be_fixed(tmp_path, script, netsuite_env):
    fake = FakeNetSuite()
    fake.answers = [httpx.Response(400, json={"o:errorDetails": [{"detail": "Please choose a location"}]})]
    p = order_pipeline(tmp_path, script, fake)
    job = send(p, script)
    assert job.status == "delivery_failed" and "Please choose a location" in job.deliveries[0].message
    assert p.retry_due(utcnow() + timedelta(days=1)) == 0  # sending the same thing again would not help
    assert p.approve(job.id).status == "exported"


def test_an_outage_is_retried_without_making_two_orders(tmp_path, script, netsuite_env):
    fake = FakeNetSuite()
    fake.answers = [httpx.Response(503, text="down")]
    p = order_pipeline(tmp_path, script, fake)
    job = send(p, script)
    assert job.status == "delivery_failed" and job.deliveries[0].retryable
    assert p.retry_due(utcnow() + timedelta(minutes=5)) == 1
    assert p.jobs.get(job.id).status == "exported" and len(fake.records) == 1


def test_a_unit_without_a_netsuite_id_is_not_guessed(tmp_path, script, netsuite_env):
    fake = FakeNetSuite()
    p = order_pipeline(tmp_path, script, fake)
    (tmp_path / "purchase_order" / "reference" / "uom.csv").write_text("uom_code,aliases,netsuite_unit_id\nEA,EACH,1\nBX,BOX,\n")
    job = send(p, script)
    assert job.status == "delivery_failed" and "no netsuite_unit_id" in job.deliveries[0].message and not fake.records


def test_reference_data_survives_an_outage(tmp_path, script, netsuite_env):
    fake = FakeNetSuite()
    p = order_pipeline(tmp_path, script, fake)
    p.refs.ensure_fresh()
    fake.tables = {}
    p.connections.get("netsuite")._token = ("bad", 1e12)
    p.refs.loaded_at = 1
    p.refs.connections = type("Down", (), {"get": lambda self, n: (_ for _ in ()).throw(DeliveryError("down", True))})()
    p.refs.ensure_fresh()
    assert p.refs.table("items") and "down" in p.refs.error


# ------------------------------------------------------------------ QuickBooks


class FakeQuickBooks:
    def __init__(self):
        self.refresh = "r0"
        self.bills: dict[str, dict] = {}
        self.n = 0

    def __call__(self, r: httpx.Request) -> httpx.Response:
        if "tokens/bearer" in str(r.url):
            got = parse_qs(r.content.decode())["refresh_token"][0]
            if got != self.refresh:
                return httpx.Response(400, json={"error": "invalid_grant"})
            self.n += 1
            self.refresh = f"r{self.n}"
            return httpx.Response(200, json={"access_token": f"a{self.n}", "refresh_token": self.refresh, "expires_in": 3600})
        if r.url.path.endswith("/query"):
            q = r.url.params["query"]
            if "from Vendor" in q:
                return httpx.Response(200, json={"QueryResponse": {"Vendor": [{"Id": "56", "DisplayName": "Precision Coatings LLC", "PrintOnCheckName": "Precision Coat",
                    "PrimaryEmailAddr": {"Address": "ar@precisioncoat.com"}, "BillAddr": {"Line1": "12 Mill St", "City": "Akron", "CountrySubDivisionCode": "OH", "PostalCode": "44308"}}]}})
            return httpx.Response(200, json={"QueryResponse": {"Account": [{"Id": str(i), "AcctNum": n} for i, n in enumerate(["5120-00", "5200", "5300", "6000"], 80)]}})
        rid = r.url.params["requestid"]
        self.bills.setdefault(rid, {**json.loads(r.content), "Id": str(145 + len(self.bills))})
        return httpx.Response(200, json={"Bill": self.bills[rid], "time": "t"})


QB = dict(type="quickbooks", realm_id="999", client_id="c", client_secret="s", refresh_token="r0")


def test_quickbooks_keeps_the_newest_refresh_token(tmp_path):
    fake = FakeQuickBooks()
    t = httpx.MockTransport(fake)
    QuickBooks(QuickBooksConnection(**QB), tmp_path, t).query("select * from Vendor")
    f = tmp_path / "quickbooks-999.json"
    assert json.loads(f.read_text())["refresh_token"] == "r1" and f.stat().st_mode & 0o077 == 0
    QuickBooks(QuickBooksConnection(**QB), tmp_path, t).query("select * from Vendor")  # after a restart
    assert fake.refresh == "r2"


def test_same_bill_twice_gives_one_record(tmp_path):
    fake = FakeQuickBooks()
    q = QuickBooks(QuickBooksConnection(**QB), tmp_path, httpx.MockTransport(fake))
    a, b = (q.create("Bill", {"DocNumber": "1"}, "intakeflow-x") for _ in range(2))
    assert a.id == b.id == "145" and len(fake.bills) == 1


def test_an_invoice_becomes_a_quickbooks_bill(tmp_path, script, monkeypatch):
    for k, v in {"COMPANY_ID": "999", "CLIENT_ID": "c", "CLIENT_SECRET": "s", "REFRESH_TOKEN": "r0", "DEFAULT_ACCOUNT": "6000",
                 "FREIGHT_ACCOUNT": "5200", "TAX_ACCOUNT": "5300"}.items():
        monkeypatch.setenv(f"QBO_{k}", v)
    from conftest import make_tenant

    def setup(c):
        c["apply_presets"] = ["quickbooks_bill"]

    d = make_tenant(tmp_path, "invoice", setup)
    po = d / "reference" / "open_pos.csv"
    po.write_text(po.read_text().replace("V2002", "56"))
    fake = FakeQuickBooks()
    p = make_pipeline(tmp_path, "invoice", script, connections=Connections(load_config(d / "config.yaml"), httpx.MockTransport(fake)))
    script.add("vendor_invoice", {"invoice_number": "PC-7718", "invoice_date": "2026-12-02", "vendor_name": "Precision Coatings LLC", "po_number": "4500019",
                                  "remit_to": {"line1": "12 Mill St", "city": "Akron", "state": "OH", "postal_code": "44308"},
                                  "subtotal": 1500, "freight_amount": 60, "tax_amount": 0, "total_due": 1560},
               [{"vendor_item_number": "SV-PWD-COAT", "description": "Powder coating service, per lot", "quantity": 4, "unit_price": 375, "amount": 1500}])
    p.enqueue_files([("i.pdf", text_pdf(TEXT))], sender="ar@precisioncoat.com")
    p.process_next()
    [job] = p.jobs.list()
    assert job.status == "exported", [f.message for f in job.flags] + [d.message for d in job.deliveries]
    [bill] = fake.bills.values()
    assert bill["VendorRef"] == {"value": "56"} and bill["DocNumber"] == "PC-7718"
    assert [(ln["Amount"], ln["AccountBasedExpenseLineDetail"]["AccountRef"]["value"]) for ln in bill["Line"]] == [(1500.0, "80"), (60.0, "81")]
    assert sum(ln["Amount"] for ln in bill["Line"]) == 1560


# ------------------------------------------------------------------ REST and presets


def test_rest_connection_sends_an_idempotency_key():
    seen = []

    def handler(r):
        seen.append(r)
        return httpx.Response(201, json={"id": 5})

    c = Rest(RestConnection(type="rest", base_url="https://hub.example/api/", headers={"X-Key": "k"}), httpx.MockTransport(handler))
    assert c.send("POST", "/orders", {"a": 1}, "job-1") == {"id": 5}
    assert str(seen[0].url) == "https://hub.example/api/orders"
    assert seen[0].headers["idempotency-key"] == "job-1" and seen[0].headers["x-key"] == "k"


class FakeOrders:
    """SAP Gateway (OData 2, session token) or Business Central (OData 4, OAuth), whichever is asked."""

    def __init__(self):
        self.orders: list[dict] = []
        self.requests: list[httpx.Request] = []
        self.token = "t1"
        self.lose_answer = self.down = False

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.requests.append(r)
        sap = r.url.host == "sap.example"
        if r.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert r.headers["authorization"].startswith("Basic " if sap else "Bearer tok")
        if self.down:
            return httpx.Response(503)
        if r.method == "GET":
            if r.headers.get("x-csrf-token") == "Fetch":
                return httpx.Response(200, headers={"x-csrf-token": self.token}, json={"d": {}})
            field = "PurchaseOrderByCustomer" if sap else "externalDocumentNumber"
            hits = [o for o in self.orders if f"{field} eq '{o[field]}'" in r.url.params["$filter"]]
            return httpx.Response(200, json={"d": {"results": hits}} if sap else {"value": hits})
        if sap and r.headers.get("x-csrf-token") != self.token:
            return httpx.Response(403, text="CSRF token validation failed")
        n = str(len(self.orders) + 1)
        order = json.loads(r.content) | ({"SalesOrder": n} if sap else {"id": f"guid-{n}", "number": f"S-ORD{n}"})
        self.orders.append(order)
        if self.lose_answer:
            self.lose_answer = False
            raise httpx.ReadTimeout("no answer")
        return httpx.Response(201, json={"d": order} if sap else order)


@pytest.fixture(params=["sap_sales_order", "business_central_sales_order"])
def orders(request, tmp_path, script, monkeypatch):
    from conftest import make_tenant

    for k, v in {"SAP_ODATA_URL": "https://sap.example/API_SALES_ORDER_SRV", "SAP_USER": "u", "SAP_PASSWORD": "p", "BC_COMPANY_ID": "c", "BC_TENANT_ID": "t",
                 "BC_CLIENT_ID": "i", "BC_CLIENT_SECRET": "s"}.items():
        monkeypatch.setenv(k, v)
    fake = FakeOrders()
    d = make_tenant(tmp_path, "purchase_order", lambda c: c.update(apply_presets=[request.param]))
    conns = Connections(load_config(d / "config.yaml"), httpx.MockTransport(fake))
    return fake, make_pipeline(tmp_path, "purchase_order", script, connections=conns), request.param.startswith("sap")


def retry(p, job):
    assert p.retry_due(utcnow() + timedelta(minutes=5)) == 1
    return p.jobs.get(job.id)


def test_an_order_reaches_sap_and_business_central(orders, script):
    fake, p, sap = orders
    job = send(p, script)
    assert job.status == "exported", [f.message for f in job.flags] + [d.message for d in job.deliveries]
    (order,) = fake.orders
    if sap:
        assert order["PurchaseOrderByCustomer"] == "S-1" and order["CustomerPurchaseOrderDate"] == "2026-12-14T00:00:00"
        assert order["to_Item"][0]["Material"] == "HX-1420-ZP" and order["to_Item"][0]["RequestedQuantity"] == "12"
        assert job.deliveries[0].external_number == "1"
    else:
        assert order["externalDocumentNumber"] == "S-1" and order["orderDate"] == "2026-12-14"
        assert order["salesOrderLines"][0] == {"lineType": "Item", "lineObjectNumber": "HX-1420-ZP", "quantity": 12.0, "unitOfMeasureCode": "BX", "unitPrice": 38.0}
        assert (job.deliveries[0].external_id, job.deliveries[0].external_number) == ("guid-1", "S-ORD1")


def test_an_order_someone_already_entered_is_not_sent_again(orders, script):
    fake, p, sap = orders
    fake.orders.append({"PurchaseOrderByCustomer": "S-1", "SalesOrder": "77"} if sap else {"externalDocumentNumber": "S-1", "id": "g", "number": "77"})
    job = send(p, script)
    assert job.status != "exported" and "already has this order as 77" in job.deliveries[0].message
    assert len(fake.orders) == 1 and not job.deliveries[0].retryable


def test_a_lost_answer_does_not_make_a_second_order(orders, script):
    fake, p, sap = orders
    fake.lose_answer = True
    job = send(p, script)
    assert job.deliveries[0].status == "failed" and job.deliveries[0].retryable
    job = retry(p, job)
    assert job.status == "exported" and len(fake.orders) == 1
    assert job.deliveries[0].external_number == ("1" if sap else "S-ORD1")


def test_after_an_outage_an_order_of_someone_else_is_not_taken_for_ours(orders, script):
    fake, p, sap = orders
    fake.down = True
    job = send(p, script)
    assert job.deliveries[0].retryable
    fake.down = False
    fake.orders.append({"PurchaseOrderByCustomer": "S-1", "SalesOrder": "77"} if sap else {"externalDocumentNumber": "S-1", "id": "g", "number": "77"})
    job = retry(p, job)
    assert job.status != "exported" and "already has this order as 77" in job.deliveries[0].message


def test_an_expired_sap_session_is_renewed_once():
    fake = FakeOrders()
    c = Rest(RestConnection(type="rest", base_url="https://sap.example/api", username="u", password="p", csrf=True), httpx.MockTransport(fake))
    c.send("POST", "A_SalesOrder", {"n": 1}, "k1")
    fake.token = "t2"
    assert c.send("POST", "A_SalesOrder", {"n": 2}, "k2")["d"]["SalesOrder"] == "2"
    assert [r.headers.get("x-csrf-token") for r in fake.requests] == ["Fetch", "t1", "t1", "Fetch", "t2"]


PRESETS = sorted((ROOT / "src/intakeflow/presets").glob("*.yaml"))


@pytest.mark.parametrize("preset", PRESETS, ids=lambda p: p.stem)
def test_every_preset_loads(preset, tmp_path, monkeypatch):
    import re

    from conftest import make_tenant

    for name in re.findall(r"\$\{([A-Z_]+)\}", preset.read_text()):
        monkeypatch.setenv(name, "1000")
    template = "invoice" if "vendor_invoice:" in preset.read_text() else "purchase_order"
    cfg = load_config(make_tenant(tmp_path, template, lambda c: c.update(apply_presets=[preset.stem])) / "config.yaml")
    assert cfg.outputs[cfg.document_types[0].name].destinations[0].type != "folder"
    assert preset.read_text().startswith("# ")


def test_unknown_preset_is_named(tmp_path):
    from conftest import make_tenant

    with pytest.raises(ValueError, match="no preset named 'sap'"):
        load_config(make_tenant(tmp_path, "invoice", lambda c: c.update(apply_presets=["sap"])) / "config.yaml")
