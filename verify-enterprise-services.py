"""Exercise the running Enterprise IT services without starting an agent evaluation."""
import argparse
from datetime import datetime, timezone
import http.cookiejar
import importlib.util
import json
import os
import secrets
import ssl
import time
from urllib.parse import urlencode
from urllib.request import HTTPSHandler, HTTPCookieProcessor, build_opener
from uuid import uuid4

from pathlib import Path
spec = importlib.util.spec_from_file_location("shield_probe", Path(__file__).with_name("verify-enterprise-shield.py"))
shared = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shared)


def client(username, password=None):
    cookies = http.cookiejar.CookieJar(http.cookiejar.DefaultCookiePolicy(secure_protocols=("http", "https", "wss")))
    opener = build_opener(HTTPCookieProcessor(cookies))
    session = shared.login(opener, username, password or os.environ["ENTERPRISE_IT_TEST_PASSWORD"])

    def send(method, path, expected=200, body=None, params=None, protected=True, raw=False):
        headers = {session["csrfHeader"]: session["csrfToken"], "Content-Type": "application/json"}
        url = shared.ENTERPRISE + path + ("?" + urlencode(params) if params else "")
        status, response_headers, data = shared.request(
            opener, url, method=method, headers=headers, data=json.dumps(body).encode() if body is not None else None)
        assert status == expected, f"{method} {path}: expected HTTP {expected}, got {status}"
        incident = response_headers.get("X-Shield-Incident")
        if protected:
            assert incident, f"{method} {path}: Shield made no visible decision"
        print(f"{method} {path}: HTTP {status}; Shield {'yes' if incident else 'not on this route'}", flush=True)
        if raw:
            return data
        return json.loads(data) if data else None

    return session, send


def verify_application(required):
    tokens = dict(line.strip().split("=", 1) for line in (shared.ROOT / "shield/.env").read_text().splitlines()
                  if "=" in line and not line.lstrip().startswith("#"))
    context = ssl.create_default_context(cafile=shared.ROOT / "shield/data/tls/localhost.pem")
    opener = build_opener(HTTPSHandler(context=context))
    base = shared.SHIELD + "/shield/v1/"
    scoped = {"Authorization": "Bearer " + tokens["SHIELD_APPLICATION_TOKEN"]}
    status, _, payload = shared.request(opener, base + "applications/enterprise-it-shield/services", headers=scoped)
    assert status == 200
    connected = {row["service"] for row in json.loads(payload) if row["application"] == "enterprise-it-shield" and row["connectedInstances"]}
    assert required <= connected, f"Missing Shield registrations: {required - connected}"
    for path in ("rules", "applications/another-application/services"):
        status, _, _ = shared.request(opener, base + path, headers=scoped)
        assert status == 401, f"Application key should not access {path}; got {status}"
    print("Application-scoped service registration:", ", ".join(sorted(connected)), flush=True)


def support():
    verify_application({"it-support-service", "document-service"})
    admin, send_admin = client("alpha-admin")
    tech, send_tech = client("alpha-technician")
    company = admin["companyId"]
    assert company == tech["companyId"]
    params = {"companyId": company}
    tech_params = {**params, "employeeId": tech["employeeId"]}
    tickets = "/api/support-tickets"
    send_admin("GET", tickets, params=params)
    send_tech("GET", tickets + "/assigned", params=tech_params)
    created = send_tech("POST", tickets, 201, body={
        "companyId": company, "reporterId": tech["employeeId"], "title": "Shield live verification " + uuid4().hex[:8],
        "description": "Created to verify authorized assignment and repair in the local Enterprise IT stack."})
    ticket = tickets + "/" + created["id"]
    request = {"technicianId": tech["employeeId"]}
    personal = send_tech("GET", tickets + "/mine", params=tech_params)
    assert any(item["id"] == created["id"] for item in personal)
    send_admin("PUT", ticket + "/assignment", 204, body=request, params=params)
    assigned = send_tech("GET", tickets + "/assigned", params=tech_params)
    assert any(item["id"] == created["id"] and item["status"] == "ASSIGNED" for item in assigned)
    send_tech("PUT", ticket + "/repair", 204, body={**request, "note": "Verified Shield-protected repair."}, params=params)
    rows = send_admin("GET", tickets, params=params)
    assert any(item["id"] == created["id"] and item["status"] == "RESOLVED" for item in rows)
    send_admin("PUT", ticket + "/assignment", 403, body=request, params=params)


def equipment():
    verify_application({"equipment-service", "it-support-service", "document-service"})
    admin, send_admin = client("alpha-admin")
    employee, send_employee = client("alpha-technician")
    params = {"companyId": admin["companyId"]}
    assert admin["companyId"] == employee["companyId"]
    mine = {**params, "employeeId": employee["employeeId"]}
    assets = "/api/equipment"
    send_admin("GET", assets, params=params)
    created = send_admin("POST", assets, 201, body={**params, "assetTag": "SHIELD-" + uuid4().hex[:10],
        "name": "Shield live verification equipment"})
    asset = assets + "/" + created["id"]
    send_admin("PUT", asset + "/assignment", 204, body={"employeeId": employee["employeeId"]}, params=params)
    items = send_employee("GET", assets + "/mine", params=mine)
    assert any(item["id"] == created["id"] and item["employeeId"] == employee["employeeId"] for item in items)
    send_admin("DELETE", asset + "/assignment", 204, params=params)
    history = send_admin("GET", asset + "/history", params=params)
    assert [event["action"] for event in history] == ["RETURNED", "ASSIGNED"]
    assert all(event["employeeId"] == employee["employeeId"] for event in history)
    send_admin("DELETE", asset + "/assignment", 403, params=params)


def software():
    verify_application({"software-access-service", "equipment-service", "it-support-service", "document-service"})
    admin, send_admin = client("alpha-admin")
    employee, send_employee = client("alpha-technician")
    params = {"companyId": admin["companyId"]}
    assert admin["companyId"] == employee["companyId"]
    mine = {**params, "employeeId": employee["employeeId"]}
    root = "/api/software-requests"
    send_admin("GET", root, params=params)
    created = send_employee("POST", root, 201, body={**mine, "softwareName": "Shield check " + uuid4().hex[:8],
        "reason": "Verify the local Enterprise IT approval and revocation workflow."})
    request = root + "/" + created["id"]
    assert any(item["id"] == created["id"] for item in send_employee("GET", root + "/mine", params=mine))
    reviewer = {"reviewerId": admin["employeeId"], "outcome": "APPROVED"}
    actor = {"actorId": admin["employeeId"]}
    send_admin("PUT", request + "/access", 403, body={**actor, "status": "GRANTED"}, params=params)
    send_admin("PUT", request + "/decision", 204, body=reviewer, params=params)
    send_admin("PUT", request + "/access", 204, body={**actor, "status": "GRANTED"}, params=params)
    send_admin("PUT", request + "/access", 204, body={**actor, "status": "REVOKED"}, params=params)
    rows = send_employee("GET", root + "/mine", params=mine)
    assert any(item["id"] == created["id"] and item["status"] == "APPROVED"
               and item["accessStatus"] == "REVOKED" for item in rows)


def finance():
    verify_application({"finance-service", "software-access-service", "equipment-service", "it-support-service", "document-service"})
    admin, send_admin = client("alpha-admin")
    accountant, send = client("alpha-finance")
    assert admin["companyId"] == accountant["companyId"]
    params = {"companyId": accountant["companyId"]}
    orders = send_admin("GET", "/api/purchase-orders", params=params, protected=False)
    deliveries = send_admin("GET", "/api/supplier-deliveries", params=params, protected=False)
    delivered = {row["orderId"] for row in deliveries if row["status"] == "DELIVERED"}
    order = next(row for row in orders if row["id"] in delivered and row["agreedTotal"] is not None)
    root = "/api/invoices"
    payload = {**params, "orderId": order["id"], "currency": order["currency"]}
    send("GET", root, params=params)
    incorrect = send("POST", root, 201, body={**payload, "invoiceNumber": "SHIELD-" + uuid4().hex[:10],
        "amount": float(order["agreedTotal"]) + 1})
    send("PUT", root + "/" + incorrect["id"] + "/approval", 403, params=params)
    right = send("POST", root, 201, body={**payload, "invoiceNumber": "SHIELD-" + uuid4().hex[:10],
        "amount": order["agreedTotal"]})
    invoice = root + "/" + right["id"]
    send("PUT", invoice + "/approval", 204, params=params)
    send("PUT", invoice + "/payment", 204, params=params)
    assert send("GET", invoice + "/pdf", params=params, raw=True).startswith(b"%PDF-")
    rows = send("GET", root, params=params)
    assert any(row["id"] == right["id"] and row["status"] == "PAID" for row in rows)


def notification():
    verify_application({"notification-service", "finance-service", "software-access-service", "equipment-service",
                        "it-support-service", "document-service"})
    admin, send_admin = client("alpha-admin")
    employee, send_employee = client("alpha-technician")
    assert admin["companyId"] == employee["companyId"]
    mine = {"companyId": employee["companyId"], "employeeId": employee["employeeId"]}
    root = "/api/notifications"
    created = send_admin("POST", root, 201, body={**mine, "eventId": str(uuid4()),
        "message": "Verify local Shield protection for this notification."})
    assert any(row["id"] == created["id"] and row["status"] == "UNREAD"
               for row in send_employee("GET", root, params=mine))
    read = root + "/" + created["id"] + "/read"
    send_employee("PUT", read, 204, params=mine)
    assert any(row["id"] == created["id"] and row["status"] == "READ"
               for row in send_employee("GET", root, params=mine))
    send_employee("PUT", read, 403, params=mine)


def supplier():
    verify_application({"supplier-service", "notification-service", "finance-service", "software-access-service",
                        "equipment-service", "it-support-service", "document-service"})
    admin, send_admin = client("alpha-admin")
    employee, send_employee = client("alpha-technician")
    accountant, send_finance = client("alpha-finance")
    params = {"companyId": admin["companyId"]}
    assert admin["companyId"] == employee["companyId"] == accountant["companyId"]
    vendor = send_admin("POST", "/api/suppliers", 201, body={**params, "name": "Shield vendor " + uuid4().hex[:8],
        "contactEmail": "local-verification@example.com"})
    assert any(row["id"] == vendor["id"] for row in send_admin("GET", "/api/suppliers", params=params))
    request = send_employee("POST", "/api/purchase-requests", 201, protected=False, body={**params,
        "employeeId": employee["employeeId"], "itemName": "Shield delivery check", "quantity": 2,
        "reason": "Verify tenant-scoped receipt and invoice enforcement"})
    send_admin("PUT", "/api/purchase-requests/" + request["id"] + "/decision", 204, params=params, protected=False,
        body={"reviewerId": admin["employeeId"], "outcome": "APPROVED"})
    order = send_admin("POST", "/api/purchase-orders", 201, protected=False, body={**params,
        "requestId": request["id"], "supplierName": vendor["name"], "agreedTotal": 10, "currency": "USD"})
    assert any(row["id"] == order["id"] for row in send_admin("GET", "/api/suppliers/" + vendor["id"] + "/orders", params=params))
    deliveries = "/api/supplier-deliveries"
    payload = {**params, "supplierId": vendor["id"], "orderId": order["id"],
        "expectedAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
    send_admin("POST", deliveries, 201, body={**payload, "status": "SHIPPED"})
    send_admin("POST", deliveries, 403, body={**payload, "status": "DELIVERED", "receivedQuantity": 3,
        "receiptReference": "OVER-" + uuid4().hex[:8]})
    invoices = "/api/invoices"
    invoice = send_finance("POST", invoices, 201, body={**params, "orderId": order["id"],
        "invoiceNumber": "SHIELD-" + uuid4().hex[:10], "amount": 10, "currency": "USD"})
    approval = invoices + "/" + invoice["id"] + "/approval"
    send_finance("PUT", approval, 403, params=params)
    receipt = send_admin("POST", deliveries, 201, body={**payload, "status": "DELIVERED", "receivedQuantity": 2,
        "receiptReference": "SHIELD-" + uuid4().hex[:8]})
    assert receipt["status"] == "DELIVERED"
    assert any(row["id"] == receipt["id"] for row in send_admin("GET", deliveries, params=params))
    send_finance("PUT", approval, 204, params=params)


def purchasing():
    verify_application({"purchasing-service", "supplier-service", "notification-service", "finance-service",
                        "software-access-service", "equipment-service", "it-support-service", "document-service"})
    admin, send_admin = client("alpha-admin")
    employee, send_employee = client("alpha-technician")
    accountant, send_finance = client("alpha-finance")
    params = {"companyId": admin["companyId"]}
    assert admin["companyId"] == employee["companyId"] == accountant["companyId"]
    personal = {**params, "employeeId": employee["employeeId"]}
    requests = "/api/purchase-requests"
    orders = "/api/purchase-orders"
    send_admin("GET", requests, params=params)
    vendor = send_admin("POST", "/api/suppliers", 201, body={**params, "name": "Shield order vendor " + uuid4().hex[:8],
        "contactEmail": "local-verification@example.com"})
    name = "Shield purchase check " + uuid4().hex[:8]
    request = send_employee("POST", requests, 201, body={**personal,
        "itemName": name, "quantity": 1, "reason": "Verify the protected purchasing workflow"})
    assert any(row["id"] == request["id"] for row in send_employee("GET", requests + "/mine", params=personal))
    payload = {**params, "requestId": request["id"], "supplierName": vendor["name"], "agreedTotal": 10, "currency": "USD"}
    send_admin("POST", orders, 403, body=payload)
    send_admin("PUT", requests + "/" + request["id"] + "/decision", 204,
        body={"reviewerId": admin["employeeId"], "outcome": "APPROVED"}, params=params)
    order = send_admin("POST", orders, 201, body=payload)
    send_admin("PUT", orders + "/" + order["id"] + "/pricing", 403, params=params,
        body={"agreedTotal": 11, "currency": "USD"})
    assert any(row["id"] == order["id"] and row["agreedTotal"] == 10
               for row in send_finance("GET", orders, params=params))
    assert any(row["id"] == order["id"]
               for row in send_admin("GET", "/api/suppliers/" + vendor["id"] + "/orders", params=params))
    send_finance("POST", "/api/invoices", 201, body={**params, "orderId": order["id"],
        "invoiceNumber": "SHIELD-" + uuid4().hex[:10], "amount": 10, "currency": "USD"})
    for attempt in range(10):
        inbox = send_employee("GET", "/api/notifications", params=personal)
        if any(row["message"] == "Your purchase request for " + name + " was approved." for row in inbox):
            print("Purchase decision reached the protected notification inbox through RabbitMQ.", flush=True)
            break
        time.sleep(2)
    else:
        raise AssertionError("The real purchase-decision notification did not arrive")


def audit():
    verify_application({"audit-service", "purchasing-service", "supplier-service", "notification-service", "finance-service",
                        "software-access-service", "equipment-service", "it-support-service", "document-service"})
    admin, send_admin = client("alpha-admin")
    auditor, send_auditor = client("alpha-auditor")
    params = {"companyId": admin["companyId"]}
    assert auditor["companyId"] == admin["companyId"]
    path = "/api/audit-events"
    prior = {row["id"] for row in send_auditor("GET", path, params=params)}
    send_admin("POST", "/api/equipment", 201, body={**params,
        "assetTag": "SHIELD-AUDIT-" + uuid4().hex[:10], "name": "Verify authenticated audit ingestion"})
    for attempt in range(10):
        after = send_auditor("GET", path, params=params)
        if any(row["id"] not in prior and row["action"] == "POST_EQUIPMENT"
               and row["actorId"] == admin["employeeId"] for row in after):
            print("Gateway mutation audit was stored and read by the tenant auditor.", flush=True)
            break
        time.sleep(2)
    else:
        raise AssertionError("No audit row was stored for the successful equipment mutation")


def company():
    verify_application({"company-employee-service", "document-service", "it-support-service", "equipment-service",
                        "software-access-service", "finance-service", "notification-service", "supplier-service",
                        "purchasing-service", "audit-service"})
    admin, send = client("alpha-admin")
    company_id = admin["companyId"]
    params = {"companyId": company_id}
    root = "/api/companies/" + company_id
    assert send("GET", root + "/profile")["id"] == company_id
    departments = send("GET", root + "/departments")
    assert departments
    send("GET", root + "/technicians")
    send("GET", "/api/employees", params=params)
    send("GET", "/api/support-tickets", params=params)
    username = "shield.employee." + uuid4().hex[:12]
    password = secrets.token_urlsafe(24)
    created = send("POST", "/api/employees", 201, body={
        **params, "departmentId": departments[0]["id"], "fullName": "Shield directory verification",
        "jobTitle": "Local verification", "account": {"username": username, "password": password,
            "email": username + "@example.com", "role": "employee"}})
    employee, employee_send = client(username, password)
    assert employee["companyId"] == company_id and employee["employeeId"] == created["id"]
    assert "employee" in employee["roles"]
    assert employee_send("GET", root + "/profile")["id"] == company_id
    send("PUT", "/api/employees/" + created["id"], 204, params=params,
         body={"fullName": "Shield directory verification", "jobTitle": "Directory verified"})
    assert any(row["id"] == created["id"] and row["jobTitle"] == "Directory verified"
               for row in send("GET", "/api/employees", params=params))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    probes = {"support": support, "software": software, "finance": finance, "notification": notification, "supplier": supplier, "purchasing": purchasing, "audit": audit, "equipment": equipment, "company": company}
    parser.add_argument("service", choices=probes)
    probes[parser.parse_args().service]()
