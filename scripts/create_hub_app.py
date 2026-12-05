#!/usr/bin/env python3
"""Create the org's GitHub App for the tracker's automation (Intently-app/tracker#417). Run it once, yourself.

  python3 scripts/create_hub_app.py [--name intently-hub] [--org Intently-app]

What happens:
  1. Your browser opens GitHub's "Create GitHub App" page, filled in from a manifest (name, permissions, no webhook).
     You click "Create GitHub App". GitHub sends the browser back to this script on 127.0.0.1, which collects the
     app's id and private key (GitHub's app-manifest flow: no copying secrets by hand).
  2. Your browser opens the app's install page. Install it on Intently-app, "All repositories".
  3. The script stores two org secrets for Actions, HUB_APP_ID and HUB_APP_PRIVATE_KEY (public repos only; Actions
     logs there are public, so the workflows never print private projects), and keeps the key at
     ~/.config/intently-hub/<app>.pem (mode 600) for local scripts.

The app can: read and write issues (to set issue fields and acknowledge agent:ready), read and write org projects
(to put issues on the Hub), read contents, metadata and pull requests (close-audit). It has no webhook and acts
only when a workflow or script uses its short-lived installation token. Its API rate limits are its own, not yours.
Needs: gh signed in as an org owner, a browser, Python 3 (standard library only).
"""
import html
import http.server
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser

ORG = sys.argv[sys.argv.index("--org") + 1] if "--org" in sys.argv else "Intently-app"
NAME = sys.argv[sys.argv.index("--name") + 1] if "--name" in sys.argv else "intently-hub"
KEY_DIR = os.path.expanduser("~/.config/intently-hub")
STATE = secrets.token_urlsafe(16)
result = {}


def gh(*args, input=None, check=True):
    r = subprocess.run(["gh", *args], input=input, capture_output=True, text=True)
    if check and r.returncode:
        sys.exit(f"gh {' '.join(args[:3])}: {r.stderr.strip()}")
    return r.stdout


def manifest(port):
    return {
        "name": NAME,
        "url": f"https://github.com/{ORG}/tracker",
        "description": "The tracker's automation: puts issues on the org Hub, sets their Stage, acknowledges "
                       "agent:ready. Intently-app/tracker#417.",
        "hook_attributes": {"url": f"https://github.com/{ORG}/tracker", "active": False},
        "redirect_url": f"http://127.0.0.1:{port}/created",
        "public": False,
        "default_permissions": {
            "issues": "write",
            "organization_projects": "write",
            "contents": "read",
            "metadata": "read",
            "pull_requests": "read",
        },
        "default_events": [],
    }


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def page(self, body, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        if url.path == "/":
            m = html.escape(json.dumps(manifest(self.server.server_port)))
            self.page(f"""<!doctype html><title>Create {NAME}</title>
<form id=f method=post action="https://github.com/organizations/{ORG}/settings/apps/new?state={STATE}">
<input type=hidden name=manifest value="{m}"><p>Opening GitHub… <button>Continue</button></p></form>
<script>document.getElementById('f').submit()</script>""")
        elif url.path == "/created":
            if q.get("state", [""])[0] != STATE or "code" not in q:
                return self.page("<p>That did not come from this run. Close this tab.</p>", 400)
            result["code"] = q["code"][0]
            self.page("<p>Created. You can close this tab and go back to the terminal.</p>")
        else:
            self.page("<p>Not here.</p>", 404)


def main():
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        return
    if not sys.stdin.isatty():
        sys.exit("Run this in your own terminal: it opens your browser and waits for you.")
    me = json.loads(gh("api", "user"))["login"]
    role = json.loads(gh("api", f"orgs/{ORG}/memberships/{me}"))["role"]
    if role != "admin":
        sys.exit(f"{me} is not an owner of {ORG}; an owner has to run this.")
    existing = [i for i in json.loads(gh("api", f"orgs/{ORG}/installations"))["installations"] if i["app_slug"] == NAME]
    if existing:
        print(f"{NAME} is already installed on {ORG}. To start again, uninstall and delete it first, or pass --name.")
        return

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    start = f"http://127.0.0.1:{srv.server_port}/"
    print(f"1/3  Opening your browser to create the app '{NAME}' on {ORG}.")
    print(f"     Click \"Create GitHub App\". (If no browser opens, visit {start})")
    webbrowser.open(start)
    for _ in range(900):
        if "code" in result:
            break
        time.sleep(1)
    srv.shutdown()
    if "code" not in result:
        sys.exit("No answer from GitHub within 15 minutes; nothing was created. Run it again.")

    app = json.loads(gh("api", "-X", "POST", f"app-manifests/{result['code']}/conversions"))
    os.makedirs(KEY_DIR, mode=0o700, exist_ok=True)
    pem_path = os.path.join(KEY_DIR, f"{app['slug']}.pem")
    with open(os.open(pem_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(app["pem"])
    with open(os.path.join(KEY_DIR, f"{app['slug']}.json"), "w") as f:
        json.dump({"id": app["id"], "slug": app["slug"], "client_id": app.get("client_id"), "org": ORG,
                   "html_url": app["html_url"]}, f, indent=2)
    print(f"     Created {app['html_url']} (id {app['id']}); key saved to {pem_path}")

    print("2/3  Opening the install page. Install it on", ORG, "with \"All repositories\".")
    install = f"https://github.com/apps/{app['slug']}/installations/new"
    print(f"     (If no browser opens, visit {install})")
    webbrowser.open(install)
    for _ in range(180):
        inst = [i for i in json.loads(gh("api", f"orgs/{ORG}/installations"))["installations"] if i["app_slug"] == app["slug"]]
        if inst:
            print(f"     Installed ({inst[0]['repository_selection']} repositories).")
            if inst[0]["repository_selection"] != "all":
                print("     Note: not on all repositories. Add the issue repos in the app's settings if any are missing.")
            break
        time.sleep(5)
    else:
        print("     Not installed yet. Install it later from", install, "; the secrets are set either way.")

    print("3/3  Storing org secrets HUB_APP_ID and HUB_APP_PRIVATE_KEY (Actions, public repos).")
    gh("secret", "set", "HUB_APP_ID", "--org", ORG, "--visibility", "all", "--body", str(app["id"]))
    gh("secret", "set", "HUB_APP_PRIVATE_KEY", "--org", ORG, "--visibility", "all", input=app["pem"])
    print("Done. Tell the agent the app is installed.")


if __name__ == "__main__":
    main()
