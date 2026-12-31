from __future__ import annotations

import socket

import pytest

from freefall import web
from freefall.browser import Browser
from freefall.plan import Plan
from freefall.workspace import Workspace


def test_plan_accepts_forward_dependencies_and_exposes_ready_steps(tmp_path):
    plan = Plan(tmp_path / "plan.json")
    plan.set("build|tests|compilar\ntests||crear pruebas", "validar aplicación")
    assert plan.ready() == ["tests"]
    plan.update("tests", "done", "suite creada", True)
    assert plan.ready() == ["build"]


def test_plan_rejects_cycles_and_invalid_saved_state(tmp_path):
    path = tmp_path / "plan.json"
    plan = Plan(path)
    with pytest.raises(ValueError, match="circulares"):
        plan.set("a|b|paso A\nb|a|paso B", "ciclo")
    path.write_text('{"goal":"x","steps":{"a":{"what":"x","status":"done","deps":["missing"]}}}', "utf-8")
    recovered = Plan(path)
    assert recovered.pending() == []
    assert list(tmp_path.glob("plan.json.corrupt-*"))


def test_changing_dependency_invalidates_completed_descendant(tmp_path):
    plan = Plan(tmp_path / "plan.json")
    plan.set("a||investigar\nb|a|implementar", "app")
    plan.update("a", "done", "fuente consultada", True)
    plan.update("b", "done", "prueba compilada", True)
    plan.set("a||investigar\nb||implementar", "app")
    assert plan.data["steps"]["a"]["status"] == "done"
    assert plan.data["steps"]["b"]["status"] == "pending"


def test_plan_persistence_contains_a_bounded_audit_trail(tmp_path):
    path = tmp_path / "plan.json"
    plan = Plan(path)
    plan.set("a||investigar", "investigación")
    plan.update("a", "done", "3 documentos", True)
    loaded = Plan(path)
    assert loaded.data["version"] == 2
    assert loaded.data["events"][-1]["event"] == "step_updated"
    assert loaded.data["steps"]["a"]["status"] == "done"


def test_workspace_rejects_cross_platform_traversal_and_secret_directories(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    (tmp_path / ".env").mkdir()
    for value in (
        r"..\\outside.txt",
        r"C:\\Users\\runneradmin\\secret.txt",
        ".env/secret.txt",
        ".ssh/id_rsa",
        "NUL.txt",
        "COM¹.log",
        "foo:bar",
        "bad|name",
        "bad?name",
        "badname.",
        "badname ",
        "bad\nname",
    ):
        with pytest.raises(ValueError):
            ws.path(value)


def test_workspace_timeout_must_be_finite(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    with pytest.raises(ValueError, match="tiempo límite"):
        ws.run("python -V", "project", timeout=float("nan"))
    with pytest.raises(ValueError, match="tiempo límite"):
        ws.run("python -V", "project", timeout=float("inf"))


def test_project_inspector_detects_frameworks_and_commands(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    project = tmp_path / "store"
    (project / "tests").mkdir(parents=True)
    (project / "tests" / "test_store.py").write_text("def test_ok(): pass", "utf-8")
    (project / "pyproject.toml").write_text(
        '[project]\nname="shop-api"\nrequires-python=">=3.11"\n[tool.pytest.ini_options]\ntestpaths=["tests"]\n',
        "utf-8",
    )
    report = ws.inspect_project("store")
    assert "shop-api" in report
    assert "python -m pytest" in report
    assert "ARCHIVOS DE PRUEBA: 1" in report
    assert "no se ha ejecutado" in report


def test_browser_redacts_personal_data_from_page_text_and_values():
    browser = Browser.__new__(Browser)
    browser.evaluate = lambda _script: {
        "url": "https://example.com",
        "title": "Contactos",
        "text": "Correo: ana@example.com\nTeléfono: +34 600 123 456\nConsulta: gatos",
        "elements": [
            {"ref": 1, "name": "Búsqueda", "type": "text", "value": "ana@example.com"},
            {"ref": 2, "name": "Búsqueda", "type": "text", "value": "gatos"},
        ],
    }
    page = browser.snapshot()
    assert "ana@example.com" not in page["text"]
    assert "600 123 456" not in page["text"]
    assert page["elements"][0]["value"] == "[oculto]"
    assert page["elements"][1]["value"] == "gatos"


def test_browser_submission_with_personal_fields_is_blocked():
    browser = Browser.__new__(Browser)
    browser.evaluate = lambda _script: {
        "type": "submit",
        "hints": "submit",
        "label": "Enviar",
        "formText": "https://example.com/contact",
        "formFields": ["text contactEmail email", "submit send"],
    }
    assert browser._element(1)["secretForm"] is True


def test_browser_rejects_invalid_element_references():
    browser = Browser.__new__(Browser)
    for ref in (0, -1, 61, True, 1.5):
        with pytest.raises(ValueError, match="referencia"):
            browser._element(ref)


def test_web_rejects_non_web_ports_and_private_dns_answers(monkeypatch):
    with pytest.raises(ValueError, match="puertos"):
        web.check_url("http://example.com:8080")
    answers = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.9", 443)),
    ]
    monkeypatch.setattr(web.socket, "getaddrinfo", lambda *a, **k: answers)
    with pytest.raises(ValueError, match="locales"):
        web.check_url("https://example.com")


def test_search_result_parser_is_not_attribute_order_dependent():
    page = '<a href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2F" data-x="1" class="result__a">A <b>useful</b> result</a><div class="result__snippet">A short snippet</div>'
    assert web.results_of(page) == "A useful result | https://example.com/ | A short snippet"


def test_web_refuses_encoded_personal_data_in_urls():
    with pytest.raises(ValueError, match="datos privados"):
        web.check_url("https://example.com/search?q=ana%40example.com")


def test_browser_redacts_personal_data_in_titles_and_element_names():
    browser = Browser.__new__(Browser)
    browser.evaluate = lambda _script: {
        "url": "https://example.com",
        "title": "Cuenta de ana@example.com",
        "text": "Página pública",
        "elements": [
            {"ref": 1, "name": "Enviar a ana@example.com", "type": "button", "value": ""},
            {"ref": 2, "name": "País", "type": "select", "value": "ES", "options": ["España", "ana@example.com"]},
        ],
    }
    page = browser.snapshot()
    serialised = str(page)
    assert "ana@example.com" not in serialised
    assert "[correo oculto]" in serialised


def test_report_figures_must_match_currency_and_scale_units():
    from freefall import claims

    sources = {"https://example.com/prices": "El precio es 1200 USD y la facturación alcanzó 1.2 millones"}
    assert claims.unsupported("Precio 1200 € https://example.com/prices", sources)
    assert not claims.unsupported("Precio 1200 USD https://example.com/prices", sources)
    assert not claims.unsupported("Facturación 1,2 millones https://example.com/prices", sources)


def test_memory_refuses_personal_contact_details(tmp_path):
    from freefall.memory import Memory

    memory = Memory(tmp_path / "memory.json")
    for value in ("ana@example.com", "+34 600 123 456"):
        with pytest.raises(ValueError, match="datos personales"):
            memory.remember("contacto", value)


def test_workspace_download_never_overwrites_an_existing_file(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    target = tmp_path / "report.txt"
    target.write_text("original", "utf-8")
    with pytest.raises(ValueError, match="ya existe"):
        ws.save_download("report.txt", b"reemplazo")
    assert target.read_text("utf-8") == "original"


def test_workspace_download_writes_atomically_and_refuses_executables(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    ws.save_download("docs/manual.txt", b"contenido")
    assert (tmp_path / "docs" / "manual.txt").read_bytes() == b"contenido"
    with pytest.raises(ValueError, match="ejecutables"):
        ws.save_download("installer.exe", b"MZ")


def test_workspace_git_metadata_is_read_only_in_the_sandbox(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    project = tmp_path / "project"
    (project / ".git" / "hooks").mkdir(parents=True)
    args = ws.container("git status", "project", "freefall-test")
    assert any("source=" + str(project / ".git") in item and "target=/work/.git,readonly" in item for item in args)
    assert "--no-optional-locks" in args


def test_web_text_is_redacted_before_it_reaches_the_agent():
    page = """<html><body><p>Contacto: ana@example.com</p><p>Teléfono: +34 600 123 456</p>
    <p>Precio público: 1200 €</p></body></html>"""
    result = web.text_of(page)
    assert "ana@example.com" not in result
    assert "600 123 456" not in result
    assert "1200 €" in result


def test_search_results_reject_credentials_and_private_ip_links():
    page = (
        '<a class="result__a" href="https://user:pass@example.com/">Credenciales</a>'
        '<a class="result__a" href="http://127.0.0.1/admin">IP local</a>'
        '<a class="result__a" href="https://example.com/public">Pública</a>'
    )
    result = web.results_of(page)
    assert "Credenciales" not in result
    assert "IP local" not in result
    assert "Pública | https://example.com/public" in result


def test_plan_refuses_unsafe_source_urls_and_scrubs_persisted_contact_data(tmp_path):
    path = tmp_path / "plan.json"
    plan = Plan(path)
    plan.set("a||investigar", "investigación")
    plan.add_text("https://example.com/facts", "Contacto ana@example.com; dato público 25 %")
    plan.add_sources(
        [
            "https://usuario:clave@example.com/private",
            "http://127.0.0.1/admin",
            "https://example.com:8443/private",
            "https://example.com/public",
        ]
    )
    assert "ana@example.com" not in plan.data["texts"]["https://example.com/facts"]
    assert "https://usuario:clave@example.com/private" not in plan.data["sources"]
    assert "http://127.0.0.1/admin" not in plan.data["sources"]
    assert "https://example.com:8443/private" not in plan.data["sources"]
    assert "https://example.com/public" in plan.data["sources"]


def test_plan_quarantines_unknown_future_schema_without_crashing(tmp_path):
    path = tmp_path / "plan.json"
    path.write_text('{"version":99,"goal":"future","steps":{}}', "utf-8")
    plan = Plan(path)
    assert plan.pending() == []
    assert list(tmp_path.glob("plan.json.corrupt-*"))


def test_project_inspector_does_not_advertise_unavailable_runners(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    project = tmp_path / "multi"
    project.mkdir()
    (project / "go.mod").write_text("module example.com/test\n", "utf-8")
    (project / "pom.xml").write_text("<project></project>", "utf-8")
    (project / "build.gradle").write_text("plugins {}", "utf-8")
    report = ws.inspect_project("multi")
    assert "Go detectado" in report
    assert "Maven" in report and "Gradle detectado" in report
    assert "go test ./..." not in report
    assert "mvn test" not in report
    assert "gradle test" not in report


def test_explicitly_disabled_engine_never_falls_back_to_host(tmp_path, monkeypatch):
    monkeypatch.setattr("freefall.workspace.find_engine", lambda: ["docker"])
    ws = Workspace(tmp_path, engine=[])
    assert ws.engine == []
    with pytest.raises(ValueError, match="sin aislamiento"):
        ws.container("python -V", "project", "freefall-test")


def test_container_masks_existing_project_credentials_and_agent_state(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    project = tmp_path / "project"
    (project / ".ssh").mkdir(parents=True)
    (project / ".git" / "hooks").mkdir(parents=True)
    (project / ".freefall-browser").mkdir()
    (project / ".freefall-backup").mkdir()
    (project / ".env").write_text("TOKEN=secret", "utf-8")
    (project / ".npmrc").write_text("//registry.example/:_authToken=secret", "utf-8")
    (project / ".ssh" / "id_rsa").write_text("PRIVATE KEY", "utf-8")
    (project / ".git" / "config").write_text("[remote]\nurl = https://user:token@example.com", "utf-8")
    (project / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\necho unsafe", "utf-8")
    (project / ".freefall-browser" / "Cookies").write_text("session", "utf-8")
    (project / ".freefall-backup" / "old.txt").write_text("old secret", "utf-8")

    masks = ws._protected_mounts(project, tmp_path / "mask")
    targets = {target for _, target in masks}
    assert {
        "/work/.env",
        "/work/.npmrc",
        "/work/.ssh",
        "/work/.git/config",
        "/work/.git/hooks",
        "/work/.freefall-browser",
        "/work/.freefall-backup",
    } <= targets
    for source, _ in masks:
        if source.is_file():
            assert source.stat().st_size == 0
        else:
            assert not any(source.iterdir())


def test_container_refuses_sensitive_symlinks(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside.env"
    outside.write_text("TOKEN=secret", "utf-8")
    try:
        (project / ".env").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no permite crear enlaces simbólicos sin privilegios")
    with pytest.raises(ValueError, match="archivo protegido.*enlace"):
        ws._protected_mounts(project, tmp_path / "mask")


def test_container_masks_cloud_and_package_manager_credentials(tmp_path):
    ws = Workspace(tmp_path, engine=["docker"])
    project = tmp_path / "project"
    (project / ".config" / "gcloud").mkdir(parents=True)
    (project / ".cargo").mkdir()
    (project / ".nuget").mkdir()
    (project / ".config" / "gcloud" / "credentials.db").write_text("secret", "utf-8")
    (project / ".cargo" / "credentials.toml").write_text("token = 'secret'", "utf-8")
    (project / ".nuget" / "NuGet.Config").write_text("<cleartextPassword>secret</cleartextPassword>", "utf-8")
    (project / "NuGet.Config").write_text("<cleartextPassword>secret</cleartextPassword>", "utf-8")
    mounts = ws._protected_mounts(project, tmp_path / "mask")
    targets = {target for _, target in mounts}
    assert {"/work/.config/gcloud", "/work/.cargo", "/work/.nuget", "/work/NuGet.Config"} <= targets


@pytest.mark.parametrize(
    "endpoint",
    [
        "ws://127.0.0.1:9222/devtools/page/ABC123",
        "ws://localhost:9222/devtools/page/ABC123",
        "ws://[::1]:9222/devtools/page/ABC123",
    ],
)
def test_browser_accepts_only_own_loopback_devtools_endpoint(endpoint):
    assert Browser._validate_devtools_url(endpoint, 9222) == endpoint


@pytest.mark.parametrize(
    "endpoint",
    [
        "wss://127.0.0.1:9222/devtools/page/ABC123",
        "ws://example.com:9222/devtools/page/ABC123",
        "ws://192.168.1.10:9222/devtools/page/ABC123",
        "ws://127.0.0.1:9223/devtools/page/ABC123",
        "ws://user:pass@127.0.0.1:9222/devtools/page/ABC123",
        "ws://127.0.0.1:9222/devtools/browser/ABC123",
        "ws://127.0.0.1:9222/devtools/page/ABC123?token=x",
        "ws://127.0.0.1:9222/devtools/page/ABC123#fragment",
        "not a URL",
    ],
)
def test_browser_rejects_untrusted_devtools_endpoint(endpoint):
    with pytest.raises(ValueError, match="dirección DevTools no confiable"):
        Browser._validate_devtools_url(endpoint, 9222)
