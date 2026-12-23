"""قبول المرحلة 14 في ملفات النشر نفسها: الخدمات العاملة، ودور التشغيل، و HTTPS كما يقدّمه nginx."""

import http.client
import http.server
import os
import re
import shutil
import socket
import ssl
import subprocess
import threading
from pathlib import Path
from time import sleep

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = yaml.safe_load((ROOT / "compose.yml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]
RUNNING = {name: s for name, s in SERVICES.items() if not s.get("profiles")}


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_four_running_services_and_none_of_them_is_node():
    assert set(RUNNING) == {"db", "backend", "worker", "nginx"}
    assert SERVICES["db"]["image"] == "postgres:16"
    # Node في مرحلة بناء الواجهة وحدها: الصورة التي تعمل صورة nginx.
    stages = re.findall(r"^FROM (\S+)(?: AS (\S+))?", _read("frontend/Dockerfile"), re.M)
    assert stages[0][0].startswith("node:") and stages[-1][0].startswith("nginx:")
    assert "slim" not in stages[-1][0]  # وحدة ACME في النسخة الكاملة وحدها.
    assert "node" not in " ".join(re.findall(r"^FROM (\S+)", _read("backend/Dockerfile"), re.M))
    for service in RUNNING.values():
        assert "node" not in str(service.get("command", "")).split()


def test_R63_running_services_never_receive_the_owner_role():
    for name in ("backend", "worker", "nginx"):
        service = SERVICES[name]
        assert "env_file" not in service, name
        text = str(service.get("environment"))
        assert "OWNER" not in text and "POSTGRES_PASSWORD" not in text, name
    for name in ("backend", "worker"):
        assert "APP_RW_USER" in SERVICES[name]["environment"]["DATABASE_URL"]
    # التشغيل بدور أقوى يُرفض قبل أن تبدأ الخدمة.
    assert "check_runtime_role && exec" in _read("backend/Dockerfile")
    assert "check_runtime_role && exec" in SERVICES["worker"]["command"][-1]
    # الترحيل والاستعادة في خدمة تُشغَّل بأمر وتنتهي.
    assert SERVICES["maintenance"]["profiles"] == ["maintenance"]
    assert "DATABASE_OWNER_URL" in SERVICES["maintenance"]["environment"]


def test_only_nginx_is_reachable_from_outside():
    assert {name for name, s in SERVICES.items() if s.get("ports")} == {"nginx"}
    assert SERVICES["nginx"]["ports"] == ["80:80", "443:443"]


def test_backup_client_matches_the_database_server():
    server = SERVICES["db"]["image"].split(":")[1]
    assert re.findall(r"postgresql-client-(\d+)", _read("backend/Dockerfile")) == [server]


def test_every_variable_is_named_in_env_example():
    named = set(re.findall(r"^([A-Z0-9_]+)=", _read(".env.example"), re.M))
    used = set(re.findall(r"\$\{([A-Z0-9_]+)", _read("compose.yml")))
    assert used <= named, used - named
    secrets = re.findall(r"^\w*(?:PASSWORD|SECRET|KEY)\w*=(.*)$", _read(".env.example"), re.M)
    assert set(secrets) == {""}


def _env_file(tmp_path, *args) -> subprocess.CompletedProcess:
    (tmp_path / "scripts").mkdir()
    script = shutil.copy(ROOT / "scripts/make-env.sh", tmp_path / "scripts/make-env.sh")
    return subprocess.run([script, *args], capture_output=True, text=True, check=False)


def test_production_env_is_complete_random_and_private(tmp_path):
    done = _env_file(tmp_path, "production", "finance.example.test", "ops@example.test")
    assert done.returncode == 0, done.stderr
    path = tmp_path / ".env"
    assert path.stat().st_mode & 0o077 == 0
    values = dict(re.findall(r"^([A-Z0-9_]+)=(.*)$", path.read_text(encoding="utf-8"), re.M))
    for name in re.findall(r"\$\{([A-Z0-9_]+):\?\}", _read("compose.yml")):
        assert values[name], name
    assert values["BACKUP_KEY"] and "DJANGO_DEBUG" not in values and "SECURE_COOKIES" not in values
    # السر لا يُطبع على الشاشة.
    assert values["BACKUP_KEY"] not in done.stdout + done.stderr


# ---------- HTTPS: الإعداد نفسه على nginx فعلي، وشهادة اختبار مكان وحدة ACME ----------

DOMAIN = "finance.example.test"


def _site(tmp_path: Path, **env) -> subprocess.CompletedProcess:
    dest = tmp_path / "nginx"
    (dest / "snippets").mkdir(parents=True, exist_ok=True)
    return subprocess.run(
        [ROOT / "deploy/nginx/site.sh", ROOT / "deploy/nginx", dest],
        env={"PATH": os.environ["PATH"], **env},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"SITE_DOMAIN": DOMAIN},
        {"SITE_DOMAIN": f"{DOMAIN}; root /", "ACME_CONTACT": "ops@example.test"},
        {"SITE_DOMAIN": DOMAIN, "ACME_CONTACT": "ops@example.test; }"},
        {"SITE_DOMAIN": DOMAIN, "ACME_CONTACT": "ops"},
        {
            "SITE_DOMAIN": DOMAIN,
            "ACME_CONTACT": "ops@example.test",
            "ACME_DIRECTORY": "http://plain.test/",
        },
    ],
)
def test_nginx_refuses_to_start_with_missing_or_unsafe_settings(tmp_path, env):
    assert _site(tmp_path, **env).returncode != 0


def _nginx_version() -> tuple[int, ...]:
    if not shutil.which("nginx"):
        return (0,)
    out = subprocess.run(["nginx", "-v"], capture_output=True, text=True, check=False).stderr
    return tuple(int(part) for part in re.search(r"/([\d.]+)", out)[1].split("."))


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class _Backend(http.server.BaseHTTPRequestHandler):
    """خلفية تعيد ما وصلها من nginx، بترويسات الأمان التي تضعها Django."""

    def do_GET(self):
        self.send_response(200)
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for name in ("Host", "X-Forwarded-Proto", "X-Forwarded-For"):
            self.send_header(f"X-Got-{name}", self.headers.get(name, ""))
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


@pytest.fixture
def https_site(tmp_path):
    if _nginx_version() < (1, 27, 3) or not shutil.which("node"):
        pytest.skip("يحتاج nginx 1.27.3 أو أحدث، و node لترويسات الأمان")
    made = _site(tmp_path, SITE_DOMAIN=DOMAIN, ACME_CONTACT="ops@example.test")
    assert made.returncode == 0, made.stderr
    dest, web = tmp_path / "nginx", tmp_path / "www"
    web.mkdir()
    (web / "index.html").write_text("<script>1</script>", encoding="utf-8")
    (web / "sw.js").write_text("1", encoding="utf-8")
    subprocess.run(
        ["node", ROOT / "frontend/scripts/security-headers.mjs", dest / "snippets", web],
        check=True,
    )
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2"]
        + ["-subj", f"/CN={DOMAIN}", "-addext", f"subjectAltName=DNS:{DOMAIN}"]
        + ["-keyout", tmp_path / "key.pem", "-out", tmp_path / "cert.pem"],
        check=True,
        capture_output=True,
    )
    backend = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Backend)
    threading.Thread(target=backend.serve_forever, daemon=True).start()
    plain, tls = _free_port(), _free_port()

    # ما لا يوجد على جهاز الاختبار وحده: وحدة ACME ومسارات الحاوية والمنفذان ومرشد Docker.
    main = (dest / "nginx.conf").read_text(encoding="utf-8")
    main = re.sub(r"acme_issuer main \{.*?\n    \}\n", "", main, flags=re.S)
    main = re.sub(r"^(load_module|user|\s*acme_shared_zone).*$", "", main, flags=re.M)
    mime = subprocess.run(["nginx", "-V"], capture_output=True, text=True, check=False).stderr
    mime = Path(re.search(r"--conf-path=(\S+)", mime)[1]).parent / "mime.types"
    for old, new in {
        "/etc/nginx/mime.types": str(mime),
        "/etc/nginx/app.conf": str(dest / "app.conf"),
        "/var/run/nginx.pid": str(tmp_path / "nginx.pid"),
        "/dev/stderr": str(tmp_path / "error.log"),
        "/dev/stdout": str(tmp_path / "access.log"),
        "listen 80 ": f"listen 127.0.0.1:{plain} ",
        "listen 443 ": f"listen 127.0.0.1:{tls} ",
        "server backend:8000 resolve;": f"server 127.0.0.1:{backend.server_port};",
    }.items():
        assert old in main, old
        main = main.replace(old, new)
    temp = "".join(
        f"    {kind}_temp_path {tmp_path}/{kind};\n"
        for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi")
    )
    (dest / "nginx.conf").write_text(main.replace("http {\n", "http {\n" + temp), encoding="utf-8")
    site = (dest / "app.conf").read_text(encoding="utf-8")
    assert "listen 443 ssl;" in site
    site = site.replace("listen 443 ssl;", f"listen 127.0.0.1:{tls} ssl;")
    site = site.replace("/usr/share/nginx/html", str(web))
    (dest / "app.conf").write_text(site, encoding="utf-8")
    snippet = _read("deploy/nginx/tls.conf").replace("acme_certificate main;", "")
    snippet = snippet.replace("$acme_certificate_key", str(tmp_path / "key.pem"))
    snippet = snippet.replace("$acme_certificate", str(tmp_path / "cert.pem"))
    snippet = re.sub(r"^ssl_certificate_cache.*$", "", snippet, flags=re.M)
    (dest / "snippets/tls.conf").write_text(snippet, encoding="utf-8")

    command = ["nginx", "-p", str(tmp_path), "-c", str(dest / "nginx.conf")]
    process = subprocess.Popen([*command, "-g", "daemon off;"], stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:
                pytest.fail(process.stderr.read())
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", tls)) == 0:
                    break
            sleep(0.05)
        yield tmp_path, plain, tls
    finally:
        process.terminate()
        process.wait(timeout=10)
        backend.shutdown()


class _Https(http.client.HTTPSConnection):
    """يتصل بالجهاز المحلي ويسأل عن اسم النظام، فيُفحص الاسم والشهادة كما في المتصفح."""

    def connect(self):
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def _get(connection, path, **headers):
    connection.request("GET", path, headers=headers)
    response = connection.getresponse()
    response.read()
    return response


def test_https_redirect_headers_and_trusted_client_address(https_site):
    folder, plain, tls = https_site
    trust = ssl.create_default_context(cafile=folder / "cert.pem")

    # HTTP يُحوَّل بمساره ومعاملاته، إلى اسم النظام لا إلى ما أرسله المتصل.
    moved = _get(
        http.client.HTTPConnection("127.0.0.1", plain), "/login/?next=1", Host="evil.example.test"
    )
    assert moved.status == 308
    assert moved.getheader("Location") == f"https://{DOMAIN}/login/?next=1"

    page = _get(_Https(DOMAIN, tls, context=trust), "/")
    assert page.status == 200
    assert "max-age=31536000" in page.getheader("Strict-Transport-Security")
    assert "frame-ancestors 'none'" in page.getheader("Content-Security-Policy")
    assert (
        _get(_Https(DOMAIN, tls, context=trust), "/sw.js").getheader("Cache-Control") == "no-cache"
    )

    for path in ("/api/healthz/", "/files/1/"):
        reply = _get(_Https(DOMAIN, tls, context=trust), path, **{"X-Forwarded-For": "203.0.113.9"})
        assert reply.getheader("X-Got-X-Forwarded-Proto") == "https"
        # عنوان يدّعيه المتصل لا يصل الخلفية: به يُسجَّل التدقيق ويُحد معدل الدخول.
        assert reply.getheader("X-Got-X-Forwarded-For") == "127.0.0.1"
        assert reply.getheader("Cache-Control") == "no-store"
        assert reply.headers.get_all("X-Frame-Options") == ["DENY"]
        assert reply.headers.get_all("X-Content-Type-Options") == ["nosniff"]

    # اسم آخر لا يُجاب، والبروتوكولات القديمة مرفوضة.
    with pytest.raises(ssl.SSLError):
        _get(_Https("other.example.test", tls, context=trust), "/")
    old = ssl.create_default_context(cafile=folder / "cert.pem")
    old.minimum_version = ssl.TLSVersion.TLSv1
    old.maximum_version = ssl.TLSVersion.TLSv1_1
    with pytest.raises(ssl.SSLError):
        _get(_Https(DOMAIN, tls, context=old), "/")


def test_production_config_issues_and_renews_the_certificate_itself(tmp_path):
    made = _site(tmp_path, SITE_DOMAIN=DOMAIN, ACME_CONTACT="ops@example.test")
    assert made.returncode == 0, made.stderr
    main = (tmp_path / "nginx/nginx.conf").read_text(encoding="utf-8")
    assert not re.search(
        r"@@\w+@@", main + (tmp_path / "nginx/app.conf").read_text(encoding="utf-8")
    )
    assert "uri https://acme-v02.api.letsencrypt.org/directory;" in main
    assert "contact ops@example.test;" in main and "accept_terms_of_service;" in main
    # الشهادة تبقى بين التحديثات: حالتها على قرص دائم.
    state = re.search(r"state_path (\S+);", main)[1]
    assert f"acme:{state}" in SERVICES["nginx"]["volumes"]
