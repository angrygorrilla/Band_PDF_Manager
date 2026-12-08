"""Set up email alerts for the monthly Google Cloud Vision page limit. Safe to run again.

Creates, in the Google Cloud project:
- the custom metric the app reports after each score (ocr_vision._UsageMetric): pages read this month
- an email notification channel
- one alert policy per threshold (50% and 75% of the limit by default), each emailing when the month's
  count passes it

Run from band_pdf_manager/ with Application Default Credentials for an owner of the project:

    ..\\.venv\\Scripts\\python tools\\setup_vision_alerts.py --project band-pdf-manager --email you@example.com
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))

import ocr_vision  # noqa: E402

API = "https://monitoring.googleapis.com/v3"
POLICY_PREFIX = "Band PDF Manager: Vision pages"


def call(method, url, body=None):
    resp = ocr_vision.session().request(method, url, json=body, timeout=60)
    if resp.status_code >= 300:
        raise SystemExit(f"{method} {url} failed: HTTP {resp.status_code}\n{resp.text}")
    return resp.json() if resp.text else {}


def list_all(url, key):
    items, token = [], None
    while True:
        page = call("GET", url + (f"?pageToken={token}" if token else ""))
        items.extend(page.get(key, []))
        token = page.get("nextPageToken")
        if not token:
            return items


def ensure_metric(project):
    url = f"{API}/projects/{project}/metricDescriptors/{ocr_vision._UsageMetric.TYPE}"
    if ocr_vision.session().get(url, timeout=60).status_code == 200:
        return
    call("POST", f"{API}/projects/{project}/metricDescriptors", {
        "type": ocr_vision._UsageMetric.TYPE,
        "metricKind": "GAUGE",
        "valueType": "INT64",
        "unit": "1",
        "displayName": "Vision pages read this month",
        "description": "Pages Band PDF Manager has sent to Google Cloud Vision this calendar month (UTC).",
        "labels": [{"key": "limit", "valueType": "STRING", "description": "the monthly page limit"}],
    })


def ensure_channel(project, email):
    for channel in list_all(f"{API}/projects/{project}/notificationChannels", "notificationChannels"):
        if channel.get("type") == "email" and channel.get("labels", {}).get("email_address") == email:
            return channel["name"]
    return call("POST", f"{API}/projects/{project}/notificationChannels", {
        "type": "email", "displayName": f"Band PDF Manager alerts ({email})", "labels": {"email_address": email},
    })["name"]


def policy_body(percent, pages, limit, channel):
    return {
        "displayName": f"{POLICY_PREFIX} past {percent}%",
        "combiner": "OR",
        "conditions": [{
            "displayName": f"More than {pages - 1} of {limit} Vision pages read this month",
            "conditionThreshold": {
                "filter": f'metric.type="{ocr_vision._UsageMetric.TYPE}" AND resource.type="global"',
                "comparison": "COMPARISON_GT",
                "thresholdValue": pages - 1,
                "duration": "0s",
                "aggregations": [{"alignmentPeriod": "300s", "perSeriesAligner": "ALIGN_MAX"}],
                "trigger": {"count": 1},
            },
        }],
        "notificationChannels": [channel],
        "alertStrategy": {"autoClose": "604800s"},
        "documentation": {
            "mimeType": "text/markdown",
            "content": (f"Band PDF Manager has read {percent}% or more of this month's {limit} pages with "
                        f"Google Cloud Vision. At {limit}, new scores are not read until next month. The first "
                        "1,000 pages a month are free; after that Vision costs $1.50 per 1,000 pages. "
                        "To raise the limit, set BPM_VISION_MONTHLY_PAGES."),
        },
    }


def ensure_policies(project, channel, limit, percents):
    existing = {p["displayName"]: p for p in list_all(f"{API}/projects/{project}/alertPolicies", "alertPolicies")
                if p["displayName"].startswith(POLICY_PREFIX)}
    for percent in percents:
        body = policy_body(percent, limit * percent // 100, limit, channel)
        if body["displayName"] in existing:
            name = existing[body["displayName"]]["name"]
            call("PATCH", f"{API}/{name}", body)
            print(f"updated: {body['displayName']} (at {limit * percent // 100} pages)")
        else:
            call("POST", f"{API}/projects/{project}/alertPolicies", body)
            print(f"created: {body['displayName']} (at {limit * percent // 100} pages)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--limit", type=int, default=ocr_vision.MONTHLY_PAGES)
    parser.add_argument("--percents", default="50,75")
    args = parser.parse_args(argv)
    ensure_metric(args.project)
    channel = ensure_channel(args.project, args.email)
    ensure_policies(args.project, channel, args.limit, [int(p) for p in args.percents.split(",")])


if __name__ == "__main__":
    main()
