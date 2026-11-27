"""Wait until an uploaded build finishes processing in App Store Connect.

Usage: python3 scripts/asc_build_status.py <build number, e.g. 3.4> [max minutes] [--distribute]
Env:   ASC_KEY_ID, ASC_ISSUER_ID, ASC_KEY_P8 (needs: pip install "pyjwt[crypto]")

Exits 0 when the build is VALID (ready in TestFlight), 1 if processing failed
or the build is invalid, 2 if it's still processing when time runs out.

With --distribute, a VALID build then gets the same export compliance answer as
the last build you answered by hand (so it stops showing "Missing Compliance"),
and is added to every beta group that doesn't already get all builds.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import jwt

BUNDLE_ID = "io.github.crazyquark.shellmoor"
API = "https://api.appstoreconnect.apple.com/v1"


def token():
    now = int(time.time())
    return jwt.encode(
        {"iss": os.environ["ASC_ISSUER_ID"], "iat": now, "exp": now + 900, "aud": "appstoreconnect-v1"},
        os.environ["ASC_KEY_P8"],
        algorithm="ES256",
        headers={"kid": os.environ["ASC_KEY_ID"], "typ": "JWT"},
    )


def get(path, **params):
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token()}"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)["data"]


def send(method, path, body):
    request = urllib.request.Request(
        f"{API}/{path}", method=method, data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token()}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path}: {e.code} {e.read().decode(errors='replace')}") from None


def answer_compliance(app_id, build_id, build):
    attrs = get(f"builds/{build_id}", **{"fields[builds]": "usesNonExemptEncryption"})["attributes"]
    if attrs.get("usesNonExemptEncryption") is not None:
        print(f"Build {build} already has its export compliance answer.")
        return
    # Copy the answer from the newest build that was answered in App Store Connect.
    previous = get("builds", **{
        "filter[app]": app_id, "sort": "-uploadedDate", "limit": "50",
        "fields[builds]": "version,usesNonExemptEncryption,appEncryptionDeclaration",
        "include": "appEncryptionDeclaration",
    })
    for b in previous:
        uses = b["attributes"].get("usesNonExemptEncryption")
        if b["id"] == build_id or uses is None:
            continue
        declaration = (b.get("relationships", {}).get("appEncryptionDeclaration", {}).get("data") or {}).get("id")
        if declaration:
            send("POST", f"appEncryptionDeclarations/{declaration}/relationships/builds",
                 {"data": [{"type": "builds", "id": build_id}]})
        else:
            send("PATCH", f"builds/{build_id}", {"data": {
                "type": "builds", "id": build_id, "attributes": {"usesNonExemptEncryption": uses}}})
        print(f"Build {build}: export compliance copied from build {b['attributes']['version']}.")
        return
    raise RuntimeError("No earlier build has an export compliance answer; answer this one in App Store Connect once.")


def add_to_groups(app_id, build_id, build):
    groups = get(f"apps/{app_id}/betaGroups", **{"fields[betaGroups]": "name,isInternalGroup,hasAccessToAllBuilds"})
    if not groups:
        print("No beta groups yet; internal testers see the build in TestFlight anyway.")
    for g in groups:
        a = g["attributes"]
        if a.get("isInternalGroup") and a.get("hasAccessToAllBuilds"):
            print(f"Group {a['name']}: gets every build automatically.")
            continue
        send("POST", f"betaGroups/{g['id']}/relationships/builds", {"data": [{"type": "builds", "id": build_id}]})
        print(f"Group {a['name']}: build {build} added.")
        if not a.get("isInternalGroup"):
            try:
                send("POST", "betaAppReviewSubmissions", {"data": {"type": "betaAppReviewSubmissions",
                     "relationships": {"build": {"data": {"type": "builds", "id": build_id}}}}})
                print(f"Build {build} submitted for TestFlight beta review (needed for external testers).")
            except RuntimeError as e:
                print(f"::warning::Beta review submission: {e}")


def main():
    distribute = "--distribute" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--distribute"]
    build = args[0]
    deadline = time.time() + 60 * int(args[1] if len(args) > 1 else 60)

    apps = get("apps", **{"filter[bundleId]": BUNDLE_ID})
    if not apps:
        sys.exit(f"No app with bundle ID {BUNDLE_ID} in App Store Connect.")
    app_id = apps[0]["id"]

    while True:
        builds = get("builds", **{
            "filter[app]": app_id,
            "filter[version]": build,
            "fields[builds]": "version,processingState,uploadedDate",
        })
        state = builds[0]["attributes"]["processingState"] if builds else "NOT_FOUND_YET"
        print(f"{time.strftime('%H:%M:%S')} build {build}: {state}", flush=True)
        if state == "VALID":
            print(f"::notice::Build {build} finished processing and is available in TestFlight.")
            if distribute:
                answer_compliance(app_id, builds[0]["id"], build)
                add_to_groups(app_id, builds[0]["id"], build)
                print(f"::notice::Build {build} is out to testers.")
            return 0
        if state in ("FAILED", "INVALID"):
            print(f"::error::Build {build} is {state}. Check App Store Connect and your email for details.")
            return 1
        if time.time() > deadline:
            print(f"::warning::Build {build} is still {state}; stopped waiting.")
            return 2
        time.sleep(60)


if __name__ == "__main__":
    sys.exit(main())
