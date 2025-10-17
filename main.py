# main.py

import subprocess
import threading
import re
import requests
import signal
import sys
import time
import urllib.parse

from creds import GITHUB_TOKEN, GITHUB_WEBHOOK_SECRET, GITHUB_OWNER, GITHUB_REPO
from github_webhook_server import app  # Flask app

# Constants
LOCAL_PORT = 5000
ENDPOINT_PATH = "/github-webhook"
CLOUDFLARED_START_TIMEOUT = 30  # seconds

def _sanitize_url_candidate(raw_url: str) -> str:
    """
    Clean and validate a tunnel URL from cloudflared logs.
    Accepts only *.trycloudflare.com or *.cloudflare-tunnel.com
    """
    if not raw_url:
        return None
    raw_url = raw_url.strip().rstrip('.,);\'"')
    parsed = urllib.parse.urlparse(raw_url)
    if parsed.scheme != "https":
        return None
    hostname = parsed.hostname or ""
    if not (
        hostname.endswith(".trycloudflare.com") or
        hostname.endswith(".cloudflare-tunnel.com")
    ):
        return None
    return urllib.parse.urlunparse(parsed._replace(path="", params="", query="", fragment=""))

def start_cloudflared_and_get_public_url() -> tuple:
    """
    Starts cloudflared and extracts the public tunnel URL.
    Returns: (subprocess object, public_url)
    """
    cmd = ["cloudflared", "tunnel", "--url", f"http://localhost:{LOCAL_PORT}", "--loglevel", "info"]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1
    )

    public_url = None
    url_regex = re.compile(r'https://[^\s\)\]\}\,\'"]+')
    deadline = time.time() + CLOUDFLARED_START_TIMEOUT

    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line and proc.poll() is not None:
            break
        if line:
            print("[cloudflared]", line.strip())
            urls = url_regex.findall(line)
            for url in urls:
                clean_url = _sanitize_url_candidate(url)
                if clean_url:
                    public_url = clean_url
                    break
        if public_url:
            break

    if not public_url:
        proc.terminate()
        proc.wait(timeout=3)
        raise RuntimeError("❌ Failed to get public URL from cloudflared.")

    return proc, public_url.rstrip("/")

def create_github_webhook(owner, repo, token, webhook_url, secret):
    api_url = f"https://api.github.com/repos/{owner}/{repo}/hooks"
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json"
    }
    payload = {
        "name": "web",
        "active": True,
        "events": ["*"],  # or ["*"] for all events
        "config": {
            "url": webhook_url,
            "content_type": "json",
            "secret": secret,
            "insecure_ssl": "0"
        }
    }
    resp = requests.post(api_url, json=payload, headers=headers)
    resp.raise_for_status()
    hook_id = resp.json().get("id")
    return hook_id

def delete_github_webhook(owner, repo, token, hook_id):
    url = f"https://api.github.com/repos/{owner}/{repo}/hooks/{hook_id}"
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json"
    }
    resp = requests.delete(url, headers=headers)
    resp.raise_for_status()

def run_flask():
    app.run(host="0.0.0.0", port=LOCAL_PORT)

def main():
    print("🚀 Starting cloudflared tunnel...")
    try:
        proc, public_url = start_cloudflared_and_get_public_url()
        print(f"✅ Public URL: {public_url}")
    except Exception as e:
        print("❌ Error:", e)
        sys.exit(1)

    full_webhook_url = public_url + ENDPOINT_PATH
    print(f"📡 Webhook target URL: {full_webhook_url}")

    try:
        hook_id = create_github_webhook(GITHUB_OWNER, GITHUB_REPO, GITHUB_TOKEN, full_webhook_url, GITHUB_WEBHOOK_SECRET)
        print(f"✅ Webhook created with ID: {hook_id}")
    except Exception as e:
        print("❌ Failed to create webhook:", e)
        proc.terminate()
        sys.exit(1)

    thread = threading.Thread(target=run_flask, daemon=True)
    thread.start()

    def shutdown(signum, frame):
        print("\n🛑 Shutting down...")
        try:
            delete_github_webhook(GITHUB_OWNER, GITHUB_REPO, GITHUB_TOKEN, hook_id)
            print("✅ Webhook deleted.")
        except Exception as e:
            print("⚠️ Failed to delete webhook:", e)
        proc.terminate()
        proc.wait()
        print("🔌 Tunnel closed.")
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    print("🟢 Listening for GitHub events. Press Ctrl+C to exit.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        shutdown(None, None)

if __name__ == "__main__":
    main()
