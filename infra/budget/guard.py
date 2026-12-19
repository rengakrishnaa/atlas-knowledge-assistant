"""Private Cloud Run push endpoint. No target or threshold comes from the sender."""

import base64
import json
import os
from datetime import datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")
PROJECT = "atlas-518205"
SERVICE = f"https://run.googleapis.com/v2/projects/{PROJECT}/locations/asia-south1/services/atlas-demo"
MASK = "?update_mask=scaling.scalingMode,scaling.manualInstanceCount"
SUB = f"projects/{PROJECT}/subscriptions/atlas-budget-stop"


def decision(envelope, now):
    message = envelope["message"]
    attrs = message["attributes"]
    if (envelope["subscription"] != SUB or attrs.get("budgetId") != os.environ["BUDGET_ID"]
            or attrs.get("billingAccountId") != os.environ["ACCOUNT_ID"]
            or attrs.get("schemaVersion") != "1.0"):
        return "ignored"
    data = json.loads(base64.b64decode(message["data"], validate=True), parse_float=Decimal)
    start = datetime.fromisoformat(data["costIntervalStart"])
    if start.tzinfo is None or start.astimezone(PACIFIC).strftime("%Y-%m") != now.astimezone(PACIFIC).strftime("%Y-%m"):
        return "stale"
    amount = Decimal(str(data["costAmount"]))
    if data["currencyCode"] != "INR" or not amount.is_finite():
        return "ignored"
    if amount < 70:
        return "below"
    return "validate" if attrs.get("dryRun") == "true" else "stop"


def call(url, headers, data=None):
    request = Request(url, headers=headers, data=data, method="PATCH" if data else "GET")
    with urlopen(request, timeout=8) as response:
        return json.load(response)


def scale(validate):
    token = call("http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
                 {"Metadata-Flavor":"Google"})["access_token"]
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    service = call(SERVICE, headers)
    scaling = service.get("scaling", {})
    if scaling.get("scalingMode") == "MANUAL" and not scaling.get("manualInstanceCount",0):
        return "stopped"
    body = json.dumps({"scaling":{"scalingMode":"MANUAL","manualInstanceCount":0},
                       "etag":service["etag"]}).encode()
    result = call(SERVICE + MASK + ("&validateOnly=true" if validate else ""), headers, body)
    if "error" in result:
        raise RuntimeError("Scaling failed")
    if validate:
        return "validated"
    # Retry delivery until the service reports the requested state.
    return "pending"


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/budget":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length","0"))
            if not 0 < size <= 65536:
                raise ValueError
            action = decision(json.loads(self.rfile.read(size)), datetime.now(PACIFIC))
        except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError):
            action = "invalid"
        try:
            if action in ("stop","validate"):
                action = scale(action == "validate")
            print(json.dumps({"budget_action":action}))
            self.send_response(503 if action=="pending" else 204)
        except Exception as exc:
            print(json.dumps({"severity":"ERROR","failure":type(exc).__name__,
                              "status":exc.code if isinstance(exc,HTTPError) else None}))
            self.send_response(503)
        self.end_headers()


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0",int(os.getenv("PORT","8080"))),Handler).serve_forever()
