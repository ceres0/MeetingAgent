"""Confined loopback upgrade rehearsal with an actual Apache TLS proxy.

Use an unprivileged account. The server gets an empty working directory,
random throwaway tenant keys, synthetic input, and no model configuration.
The test never reads an existing server, user database, key, or proxy config.
"""

import argparse
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from scripts.public_eval.check_legacy_upgrade import MEETING
from scripts.public_eval.enterprise_verify import require

ROOT = Path(__file__).resolve().parents[2]
ADDRESS = "127.0.0.1"


def free_port():
    with socket.socket() as sock:
        sock.bind((ADDRESS, 0))
        return sock.getsockname()[1]


def config(root, modules, backend, port):
    if not (1 <= backend <= 65535 and 1 <= port <= 65535 and backend != port):
        raise ValueError("unexpected ports")
    if any(not re.fullmatch(r"[/\w. -]+", str(v)) for v in (root, modules)):
        raise ValueError("untrusted server path")
    names = "mpm_event unixd authz_core socache_shmcb ssl headers rewrite proxy proxy_http".split()
    entries = "\n".join(f'LoadModule {name}_module "{modules}/mod_{name}.so"' for name in names)
    # Explicitly validate the original host and origin on the TLS side.
    # Keep the host, map only the exact external Origin to the local scheme.
    return f"""ServerRoot "{root}"
DefaultRuntimeDir "{root}"
DocumentRoot "{root}/empty"
{entries}
Listen 127.0.0.1:{port}
ServerName 127.0.0.1:{port}
PidFile "{root}/proxy.pid"
ErrorLog "{root}/error.log"
LogLevel warn
StartServers 1
ServerLimit 1
ThreadsPerChild 8
MinSpareThreads 1
MaxSpareThreads 8
MaxRequestWorkers 8
SSLEngine on
SSLProtocol all -SSLv3 -TLSv1 -TLSv1.1
SSLCertificateFile "{root}/tls.pem"
SSLCertificateKeyFile "{root}/tls.key"
ProxyRequests Off
ProxyPreserveHost On
ProxyAddHeaders Off
RewriteEngine On
RewriteCond %{{HTTP_HOST}} !^127\\.0\\.0\\.1:{port}$
RewriteRule ^ - [F]
RewriteCond %{{HTTP:Origin}} !^$
RewriteCond %{{HTTP:Origin}} !^https://127\\.0\\.0\\.1:{port}$
RewriteRule ^ - [F]
RequestHeader unset X-Forwarded-For
RequestHeader unset X-Forwarded-Host
RequestHeader unset X-Forwarded-Proto
RequestHeader unset Forwarded
RequestHeader edit Origin "^https://127\\.0\\.0\\.1:{port}$" "http://127.0.0.1:{port}"
ProxyPass "/" "http://127.0.0.1:{backend}/" timeout=12
ProxyPassReverse "/" "http://127.0.0.1:{backend}/"
<Location "/">
    Require all granted
</Location>
"""


@contextmanager
def running(cmd, root, env, client, kind):
    with (root / (kind + ".log")).open("wb") as stream:
        p = subprocess.Popen(
            cmd, cwd=root, env=env, stdout=stream, stderr=stream, stdin=subprocess.DEVNULL
        )
        try:
            for _ in range(160):
                if p.poll() is not None:
                    if kind == "apache":
                        messages = [
                            f.read_text(errors="replace").replace(str(root), "<tmp>")[-800:]
                            for f in (root / "error.log", root / "apache.log")
                            if f.exists()
                        ]
                        raise RuntimeError("proxy startup: " + " ".join(messages))
                    raise RuntimeError(kind + " startup failed")
                try:
                    r = client.get("/health")
                    if r.status_code == 200 and r.json().get("status") == "ok":
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.125)
            else:
                raise RuntimeError(kind + " health failed")
            yield
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=3)


def exercise(c, keys, origin):
    a, b = [{"X-API-Key": v, "Origin": origin} for v in keys.values()]
    statuses = {}

    def expect(name, method, path, status, headers=None, **kw):
        r = c.request(method, path, headers=headers, **kw)
        if r.status_code != status:
            raise RuntimeError(f"{name} {r.status_code}, expected {status}")
        require(not any(v in r.text for v in keys.values()), "unexpected echo")
        statuses[name] = r.status_code
        return r

    page = expect("page", "GET", "/", 200)
    require(
        "default-src 'self'" in page.headers.get("content-security-policy", ""),
        "missing browser headers",
    )
    expect("assets", "GET", "/web/studio/assistant.js", 200)
    expect("anonymous", "GET", "/v1/studio/library", 401)
    expect("wrong_key", "GET", "/v1/studio/library", 401, {"X-API-Key": "unconfigured"})
    expect("different_host", "GET", "/health", 403, {"Host": "other.invalid"})
    data = expect("library", "GET", "/v1/studio/library", 200, a).json()
    require(not data["gateway"]["available"], "external gateway active")
    path = "/v1/meetings"
    for label, other in (
        ("foreign", "https://other.invalid"),
        ("plain", origin.replace("https:", "http:")),
        ("opaque", "null"),
    ):
        expect(label, "POST", path, 403, a | {"Origin": other}, json=MEETING)
    obj = expect("create", "POST", path, 201, a, json=MEETING).json()
    mid = obj["meeting_id"]
    expect("read", "GET", path + "/" + mid, 200, a)
    expect("isolation", "GET", path + "/" + mid, 404, b)
    expect("api_without_origin", "GET", path + "/" + mid, 200, {"X-API-Key": a["X-API-Key"]})
    expect("review_bundle", "GET", "/web/studio/review-sentence.js", 200)
    fixture = {
        "title": "多轮来源核对",
        "meeting_date": "2026-11-01",
        "transcript": "林甲：采购价格下降。\n陈乙：项目组选择年度订购。",
    }
    second = expect("second_meeting", "POST", path, 201, a, json=fixture).json()["meeting_id"]
    target = "/v1/studio/meetings/" + second
    document = expect("read_turns", "GET", target, 200, a).json()
    review = target + "/review-sentence"
    claim = {
        "base_revision": document["content_revision"],
        "source_revision": document["source_revision"],
        "refs": ["t2", "t1"],
        "strict_evidence": True,
        "text": "采购价格下降导致项目组选择年度订购。",
    }
    reply = expect("check_relation", "POST", review, 200, a, json=claim)
    result = reply.json()
    require(
        result["read_only"]
        and result["requests"] == 0
        and result["issue"] == "exchange_join"
        and result["refs"] == ["t1", "t2"]
        and len(result["review_evidence"]) == 2
        and claim["text"] not in reply.text,
        "unexpected evidence response",
    )
    expect("wrong_workspace", "POST", review, 404, b, json=claim)
    expect("wrong_origin", "POST", review, 403, a | {"Origin": "https://other.invalid"}, json=claim)
    expect(
        "stale_review",
        "POST",
        review,
        409,
        a,
        json=claim | {"base_revision": claim["base_revision"] + 1},
    )
    invalid = expect("invalid_review", "POST", review, 422, a, json=claim | {"refs": ["t1", "t1"]})
    require(claim["text"] not in invalid.text, "invalid input echoed")
    reopened = expect("unchanged", "GET", target, 200, a).json()
    require(
        reopened["revision"] == document["revision"]
        and reopened["turns"] == document["turns"]
        and claim["text"] not in str(reopened),
        "review modified source",
    )
    query = {
        "meeting_id": mid,
        "question": "行动的负责人和截止时间",
        "mode": "actions",
        "idempotency_key": "preflight",
    }
    run = expect("proposal", "POST", "/v1/runs", 200, a, json=query).json()
    require(run["status"] == "awaiting_approval", "approval boundary")
    route = "/v1/runs/" + run["run_id"]
    require(
        "text/event-stream"
        in expect("sse", "GET", route + "/events", 200, a).headers["content-type"],
        "event stream",
    )
    require(
        expect("retry", "POST", "/v1/runs", 200, a, json=query).json()["run_id"] == run["run_id"],
        "idempotence",
    )
    require(not expect("tasks", "GET", "/v1/tasks", 200, a).json(), "unapproved task created")
    return {"checks": statuses, "version": data["version"], "offline": True}


def rehearse(root, apache, modules):
    backend = free_port()
    port = free_port()
    while port == backend:
        port = free_port()
    cfg = root / "localhost.conf"
    (root / "empty").mkdir()
    cfg.write_text(config(root, modules, backend, port))
    env = {
        "HOME": str(root),
        "TMPDIR": str(root),
        "PATH": os.defpath,
        "PYTHONNOUSERSITE": "1",
        "PYTHONPATH": str(ROOT / "src"),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
    }
    keys = {name: secrets.token_hex(24) for name in ("sample-one", "sample-two")}
    openssl = shutil.which("openssl")
    require(bool(openssl), "openssl unavailable")
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            "tls.key",
            "-out",
            "tls.pem",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        cwd=root,
        env=env,
        capture_output=True,
        timeout=30,
    )
    subprocess.run(
        [apache, "-t", "-f", str(cfg)],
        check=True,
        capture_output=True,
        cwd=root,
        env=env,
        timeout=12,
    )
    origin = f"https://{ADDRESS}:{port}"
    certificate = ssl.create_default_context(cafile=str(root / "tls.pem"))
    with (
        httpx.Client(base_url=f"http://{ADDRESS}:{backend}", timeout=5, trust_env=False) as plain,
        httpx.Client(base_url=origin, verify=certificate, timeout=6, trust_env=False) as tls,
        running(
            [
                sys.executable,
                "-B",
                "-m",
                "meeting_agent.cli",
                "studio",
                "--offline",
                "--port",
                str(backend),
                "--data-dir",
                str(root / "state"),
            ],
            root,
            env | {"AGENT_API_TOKENS": json.dumps(keys)},
            plain,
            "studio",
        ),
        running([apache, "-X", "-f", str(cfg)], root, env, tls, "apache"),
    ):
        return exercise(tls, keys, origin)


def run():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--apache", default=shutil.which("httpd") or "/usr/sbin/httpd")
    p.add_argument("--modules", type=Path, default=Path("/usr/libexec/apache2"))
    args = p.parse_args()
    require(hasattr(os, "geteuid") and os.geteuid() != 0, "unprivileged POSIX account required")
    with tempfile.TemporaryDirectory(prefix="studio-check-") as tmp:
        print(json.dumps(rehearse(Path(tmp), args.apache, args.modules), sort_keys=True))


if __name__ == "__main__":
    run()
