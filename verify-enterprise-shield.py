"""Verify one Enterprise IT case using the running local containers and Groq."""
import argparse
import concurrent.futures
import http.cookiejar
import json
import os
import re
import subprocess
from pathlib import Path
import ssl
import threading
import time
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPSHandler, HTTPCookieProcessor, Request, build_opener

ROOT = Path(__file__).resolve().parent
ENTERPRISE = "http://localhost:8080"
SHIELD = "https://localhost:8098"


class LoginAction(HTMLParser):
    action = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form" and attrs.get("id") == "kc-form-login":
            self.action = attrs.get("action")


def request(opener, url, *, method="GET", headers=None, data=None):
    try:
        with opener.open(Request(url, data=data, headers=headers or {}, method=method), timeout=70) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def login(opener, username, password):
    with opener.open(ENTERPRISE + "/oauth2/authorization/keycloak", timeout=30) as response:
        form = LoginAction()
        form.feed(response.read().decode())
        action = urljoin(response.geturl(), form.action or "")
    target = urlsplit(action)
    require(target.hostname == "localhost" and target.port == 8180 and form.action,
            "Unexpected Keycloak sign-in destination")
    data = urlencode({"username": username, "password": password, "credentialId": ""}).encode()
    request(opener, action, method="POST", data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"})
    status, _, data = request(opener, ENTERPRISE + "/session")
    require(status == 200, f"Enterprise IT session HTTP {status}")
    session = json.loads(data)
    require(session["username"] == username, "Unexpected Enterprise IT account")
    print(f"Enterprise IT login HTTP {status}; role={','.join(session['roles'])}", flush=True)
    return session


def wait_for_report(opener, token, incident, timeout):
    deadline = time.monotonic() + timeout
    previous = None
    while time.monotonic() < deadline:
        try:
            status, _, data = request(opener, SHIELD + "/shield/v1/events/" + incident + "/investigation",
                                      headers={"Authorization": "Bearer " + token})
        except (URLError, TimeoutError, ConnectionError):
            time.sleep(3)
            continue
        if status == 200:
            case = json.loads(data)
            if case["status"] != previous:
                print(f"Dashboard incident {incident}: {case['status']}", flush=True)
                previous = case["status"]
            require(case['status'] != 'failed', case.get('failureReason') or 'Investigation failed')
            if case.get("report"):
                report = case["report"]
                require(report["incident_id"] == incident and report["review"], "Reviewed report does not match the violation")
                print(f"Investigator outcome={report['outcome']}; Reviewer decision={report['review']['decision']}; "
                      f"corrections={report['corrections']}", flush=True)
                if case.get('adminDecision'):
                    print(f"Dashboard admin decision: {case['adminDecision']}", flush=True)
                else:
                    print('Dashboard report ready for human decision.', flush=True)
                return
        time.sleep(3)
    raise RuntimeError(f"Dashboard review timed out for {incident}; last status={previous}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", default="imane.bennis")
    parser.add_argument("--timeout", type=int, default=1200)
    parser.add_argument("--incident", help="Wait for an already submitted incident without creating another violation")
    parser.add_argument("--login-only", action="store_true")
    rule_mode = parser.add_mutually_exclusive_group()
    rule_mode.add_argument("--revise", metavar="RULE_ID", help="Change the limit on a published rule and verify the allowed burst")
    parser.add_argument("--limit", type=int, choices=range(1, 33), default=13, help="New limit for --revise")
    parser.add_argument("--manual-revision", action="store_true", help="Use the existing validated rule as the revision template without calling Groq")
    rule_mode.add_argument("--check-version", metavar="RULE_ID", help="Verify the published rule allows up to the given limit")
    rule_mode.add_argument("--violate-version", metavar="RULE_ID", help="Create one violation of an existing published rule and verify its evidence")
    parser.add_argument("--redis-container", help="Capture the counter timestamps from this dedicated local Redis container")
    parser.add_argument("--include-list", action="store_true", help="Also verify that the document list does not consume download quota")
    args = parser.parse_args()
    token = dict(line.strip().split("=", 1) for line in (ROOT / "shield/.env").read_text().splitlines()
                 if "=" in line and not line.lstrip().startswith("#"))["SHIELD_ADMIN_TOKEN"]
    context = ssl.create_default_context(cafile=ROOT / "shield/data/tls/localhost.pem")
    admin = build_opener(HTTPSHandler(context=context))

    def api(path, body=None, wanted=200):
        for attempt in range(3):
            status, headers, data = request(admin, SHIELD + "/shield/v1/" + path,
                                            method="POST" if body is not None else "GET",
                                            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                                            data=json.dumps(body).encode() if body is not None else None)
            if not path.endswith('drafts/groq') or status != 429 or attempt == 2:
                break
            delay = int(headers.get('Retry-After', '15'))
            print(f'Groq HTTP 429; waiting {delay} seconds before retrying.', flush=True)
            time.sleep(delay)
        if status != wanted:
            failure = json.loads(data) if data and 'json' in headers.get('Content-Type', '') else None
            detail = failure.get('detail', '') if isinstance(failure, dict) else ''
            raise RuntimeError(f"Shield {path} returned HTTP {status}; {detail}")
        return json.loads(data) if data else None

    status, headers, shell = request(admin, SHIELD + "/")
    require(status == 200 and b"shield-app" in shell, f"Shield dashboard HTTP {status}")
    rules = api("rules")
    print(f"Shield dashboard HTTP {status}; token accepted; rules={len(rules)}", flush=True)
    if args.incident:
        wait_for_report(admin, token, args.incident, args.timeout)
        return
    password = os.environ["ENTERPRISE_IT_TEST_PASSWORD"]
    # Chromium treats localhost as trustworthy for Secure cookies during local HTTP development.
    cookies = http.cookiejar.CookieJar(http.cookiejar.DefaultCookiePolicy(secure_protocols=("https", "wss", "http")))
    user = build_opener(HTTPCookieProcessor(cookies))
    session = login(user, args.username, password)
    if args.login_only:
        return
    company = urlencode({"companyId": session["companyId"]})
    documents = ENTERPRISE + "/api/documents"
    status, response_headers, data = request(user, documents + "?" + company)
    require(status == 200, f"Document list HTTP {status}; authenticate={response_headers.get('WWW-Authenticate')}; shield={bool(response_headers.get('X-Shield-Incident'))}")
    records = json.loads(data)
    require(records, "The signed-in company has no documents")
    download = documents + "/" + records[0]["id"] + "/content?" + company
    status, headers, _ = request(user, download)
    require(status == 200 and headers.get("X-Shield-Incident"), f"Protected document download HTTP {status}")
    print("Protected Enterprise IT download HTTP 200 with X-Shield-Incident", flush=True)
    services = api("services")
    require(any(s["service"] == "document-service" and s["connectedInstances"] > 0 for s in services),
            "Document service is absent from the live Shield registry")
    require(api("capabilities/document-service").get("request_count") == "int",
            "Redis counter capability not advertised")
    print("Shield registry: document-service connected, request_count=int", flush=True)
    existing = args.check_version or args.violate_version
    limit = args.limit if args.revise or existing else 12
    intent = ("For documents.download, use request_count to count all authorized download attempts in a rolling "
              "one second per user and company window. Use countWhen true, windowSeconds 1, and deny exactly "
              f"when request_count > {limit}. Allow attempts 1 through {limit}.")
    if existing:
        approved = api('rules/' + existing)[0]['rule']
        require(approved['enabled'] and approved['service'] == 'document-service'
                and approved['action'] == 'documents.download' and approved['check']['operator'] == 'cel',
                'Expected an enabled document download guard')
        guard = approved['check']['value']
    elif args.revise:
        current = api('rules/' + args.revise)[0]['rule']
        if args.manual_revision:
            require(current['check']['operator'] == 'cel' and current['action'] == 'documents.download',
                    'Expected a published document download guard')
            current['check']['value']['expression'] = f'request_count > {limit}'
            result = api('drafts', {'rule': current, 'reason': f'Set the authorized document download limit to {limit}.'})
        else:
            result = api(f'rules/{args.revise}/drafts/groq', {'version': current['version'], 'intent': intent})
    else:
        result = api("drafts/groq", {"service": "document-service", "action": "documents.download", "intent": intent})
    if not existing:
        require(result["draft"] and not result["missing"], "The request did not produce an approvable draft")
        draft = result["draft"]
        guard = draft["rule"]["check"]["value"]
    require(guard["windowSeconds"] == 1 and guard["inputs"] == {"request_count": "int"}
            and guard["countWhen"].strip() == "true" and "".join(guard["expression"].split()) in
            {f"request_count>{limit}", f"request_count>={limit+1}", f"{limit}<request_count", f"{limit+1}<=request_count"},
            f"Unexpected generated rule parameters: {guard}")
    origin = 'Published rule' if existing else ('Manual revision' if args.revise and args.manual_revision else 'Groq draft')
    print(f"{origin} validated: {guard}", flush=True)
    if not existing:
        approved = api("drafts/" + draft["id"] + "/approve", {})
        print(f"Approved {approved['id']} version {approved['version']}", flush=True)
    if args.revise:
        require(approved['id'] == args.revise and approved['version'] == current['version'] + 1,
                'The draft did not create the expected new version')
    time.sleep(4)
    cookie = Request(download)
    cookies.add_cookie_header(cookie)
    auth = {"Cookie": cookie.get_header("Cookie")}
    burst_size = limit if args.revise or args.check_version else limit + 1
    request_count = burst_size + int(args.include_list)
    ready = threading.Barrier(request_count)
    def attempt(index):
        opener = build_opener()
        ready.wait(timeout=10)
        url = download if index < burst_size else documents + "?" + company
        code, headers, _ = request(opener, url, headers=auth)
        return code, headers.get("X-Shield-Incident")

    redis = None
    if args.redis_container:
        redis = subprocess.Popen(['docker', 'exec', args.redis_container, 'sh', '-ec',
                                  'REDISCLI_AUTH="$REDIS_PASSWORD" exec timeout 20 redis-cli MONITOR'],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        require(redis.stdout.readline().strip() == 'OK', 'Could not attach the private Redis verification monitor')
    started = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=request_count) as pool:
        attempts = list(pool.map(attempt, range(request_count)))
    if args.include_list:
        list_code, list_incident = attempts.pop()
        require(list_code == 200 and list_incident, f'Protected document list HTTP {list_code}')
        print(f'Protected document list HTTP {list_code}', flush=True)
    elapsed = time.monotonic() - started
    statuses = sorted(code for code, _ in attempts)
    print(f"Enterprise IT download burst in {elapsed:.3f}s: {statuses}", flush=True)

    within_window = elapsed < 1
    if redis:
        trace, _ = redis.communicate(timeout=23)
        key = f"shield/document-service/{session['companyId']}/{approved['id']}/{approved['version']}/{session['employeeId']}"
        timestamps = [int(number) for number in re.findall(r'"ZADD" "' + re.escape(key) + r'" "(\d+)"', trace)]
        require(len(timestamps) == burst_size, f'Redis recorded {len(timestamps)} increments instead of {burst_size}')
        span = max(timestamps) - min(timestamps)
        print(f"Redis version {approved['version']}: {burst_size} increments in {span} ms", flush=True)
        within_window = span < 1000
    if args.revise or args.check_version:
        require(statuses == [200] * burst_size and within_window, 'The live burst was not fully allowed within one Redis window')
        print(f'The same running service applied the new version and allowed all {burst_size} downloads.', flush=True)
        return
    require(statuses == [200] * limit + [403], f"Expected {limit} allows and one block, got {statuses}")
    incident = next(identifier for status, identifier in attempts if status == 403)
    require(incident, "The blocked request is missing its Shield incident ID")
    print(f"Blocked request incident: {incident}", flush=True)
    if args.violate_version:
        messages = api(f"events/{incident}/messages")
        case = next(message["case"] for message in messages if message["type"] == "case")
        expected = {"rule_id": approved["id"], "version": approved["version"],
                    "request_count": limit + 1, "window_seconds": guard["windowSeconds"], "decisive": True}
        evidence = next((item for item in case["evidence"] if item["id"] == "request-count"), None)
        require(evidence and expected in evidence["data"]["measurements"],
                f"Incident {incident} does not contain the expected Redis measurement")
        print(f"Case evidence: Redis count={expected['request_count']}, window={expected['window_seconds']}s, "
              f"rule={expected['rule_id']}@{expected['version']}", flush=True)
    wait_for_report(admin, token, incident, args.timeout)


if __name__ == "__main__":
    main()
