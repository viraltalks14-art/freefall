"""Project tools and native Windows command execution.

File-editing helpers remain confined to the Freefall Projects workspace and
keep backups. On Windows, ``run`` uses PowerShell in the current user's
security context (no UAC bypass or automatic elevation), so user-requested
maintenance and development tasks can reach any path the account can access.
Docker/Podman remains available as an explicit isolated mode and as the
default execution backend on non-Windows hosts.
"""

from __future__ import annotations

import contextlib
import json
import math
import ntpath
import os
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import tomllib
import uuid
from pathlib import Path

from .risk import private

MAX_WRITE, MAX_READ = 200_000, 6000
MAX_OUTPUT_HEAD, MAX_OUTPUT_TAIL = 2000, 4000
MAX_COMMAND_OUTPUT = 2_000_000
MAX_COMMAND_LENGTH = 16_000
MAX_PATH_LENGTH = 1024
TAINT = ".freefall-tainted"  # written after hostile content: no more commands here
BACKUPS = ".freefall-backup"
SECRET_FILES = (".env", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc", "credentials")
SECRET_SUFFIXES = (".pem", ".key", ".pfx", ".p12", ".keystore", ".jks")
SECRET_DIRS = {".ssh", ".aws", ".azure", ".gnupg", ".kube", ".docker"}
WINDOWS_DEVICES = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
    *(f"com{i}" for i in ("¹", "²", "³")),
    *(f"lpt{i}" for i in ("¹", "²", "³")),
}
WINDOWS_FORBIDDEN = set('<>"|?*')
ALLOWED = {  # program -> (container image, allowed first argument or None)
    "python": ("python:3.12-slim", None),
    "pip": ("python:3.12-slim", {"install"}),
    "node": ("node:22-bookworm", None),
    "npm": ("node:22-bookworm", {"install", "ci", "test", "run", "init"}),
    # Read-only Git inspection only. The repository metadata is mounted read-only;
    # commits and staging remain explicit user/release operations outside the agent.
    "git": ("node:22-bookworm", {"status", "diff", "log", "show"}),
    "cargo": ("rust:1-bookworm", {"new", "init", "build", "check", "test", "run", "fetch"}),
    "dotnet": ("mcr.microsoft.com/dotnet/sdk:8.0", {"new", "restore", "build", "test", "run"}),
}
INSTALL = {("pip", "install"), ("npm", "install"), ("npm", "ci"), ("cargo", "fetch"), ("dotnet", "restore")}
EXECUTABLES = (
    ".exe",
    ".msi",
    ".msix",
    ".appx",
    ".dll",
    ".sys",
    ".bat",
    ".cmd",
    ".ps1",
    ".psm1",
    ".vbs",
    ".js",
    ".jse",
    ".hta",
    ".scr",
    ".lnk",
    ".reg",
    ".com",
    ".sh",
    ".command",
    ".jar",
    ".desktop",
    ".so",
    ".dylib",
    ".app",
    ".deb",
    ".rpm",
    ".dmg",
    ".iso",
    ".img",
)
GENERATED_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".next",
    ".nuxt",
    ".cache",
    "node_modules",
    ".venv",
    "venv",
    "target",
    "bin",
    "obj",
    "dist",
    "build",
    "coverage",
    "htmlcov",
}
TEMP_SUFFIXES = {".tmp", ".temp", ".dmp", ".etl", ".old", ".cache", ".part", ".crdownload", ".download"}
TEMP_DIR_PREFIXES = ("tmp", "temp", "pip-", "npm-", "yarn-", "uv-", "rustc-", "is-", "scoped_dir")
MAX_CLEAN_CANDIDATES = 500
MAX_CLEAN_ENTRIES = 200_000


def find_engine() -> list[str] | None:
    exe = shutil.which("docker") or shutil.which("podman")
    return [exe] if exe else None


class Spawned:
    """A command that is already running, plus what is needed to stop it.

    `run` waits for its command; background jobs keep this handle and read the
    process output from their own thread. `terminate` always targets the whole
    process tree, and `close` releases the temporary mask folder a container
    invocation may own.
    """

    def __init__(
        self,
        proc: subprocess.Popen,
        engine: list[str] | None = None,
        name: str | None = None,
        temp: tempfile.TemporaryDirectory | None = None,
    ):
        self.proc = proc
        self.engine = engine
        self.name = name
        self.temp = temp

    def alive(self) -> bool:
        return self.proc.poll() is None

    def terminate(self, wait: float = 5.0) -> bool:
        """Stop the whole process tree and acknowledge whether it exited.

        The caller must not report a cancellation as complete until the
        process is gone: a killed client can leave a container or a child
        process running. `wait` bounds the acknowledgement; if the process
        survives it is force-killed once more.
        """
        if self.proc.poll() is not None:
            return True
        if self.name and self.engine:
            try:
                subprocess.run([*self.engine, "kill", self.name], capture_output=True, timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass
        _kill(self.proc)
        try:
            self.proc.wait(timeout=max(0.1, float(wait)))
        except subprocess.TimeoutExpired:
            _kill(self.proc)
            try:
                self.proc.wait(timeout=1)
            except (subprocess.TimeoutExpired, OSError):
                return False
        except OSError:
            return self.proc.poll() is not None
        return self.proc.poll() is not None

    def close(self) -> None:
        if self.proc.stdout is not None:
            try:
                self.proc.stdout.close()
            except OSError:
                pass
        if self.temp is not None:
            self.temp.cleanup()
            self.temp = None


class Workspace:
    def __init__(self, root: Path | None = None, engine: list[str] | None = None, native: bool | None = None):
        # Native Windows execution is the default on Windows. Set
        # FREEFALL_EXECUTION_MODE=container to force Docker/Podman, or
        # FREEFALL_EXECUTION_MODE=disabled to disable command execution.
        mode = os.environ.get("FREEFALL_EXECUTION_MODE", "").strip().lower()
        if native is None:
            if mode in {"container", "docker", "podman", "disabled", "off", "none"}:
                native = False
            else:
                native = (os.name == "nt" and engine is None) or mode in {"native", "host"}
        self.native = bool(native)
        # An explicit empty engine disables container execution; it does not
        # disable native PowerShell when that mode is enabled.
        self.engine = engine if engine is not None else find_engine()
        if mode in {"disabled", "off", "none"}:
            self.native = False
            self.engine = []
        root = root or os.environ.get("FREEFALL_WORKSPACE") or Path.home() / "Freefall Projects"
        self.root = Path(root).resolve()

    @property
    def execution_available(self) -> bool:
        """Whether this installation has a usable command executor."""
        return self.native or bool(self.engine)

    def execution_folder(self, folder: str = ".") -> Path:
        """Resolve a command working directory. Native Windows mode accepts
        absolute paths, allowing tasks anywhere the current account can access.
        Relative paths keep their historical workspace-relative meaning."""
        if not isinstance(folder, str) or not folder.strip() or len(folder) > MAX_PATH_LENGTH:
            raise ValueError("carpeta de ejecución inválida")
        raw = Path(folder).expanduser()
        if self.native and (raw.is_absolute() or (os.name == "nt" and ntpath.isabs(folder))):
            cwd = raw.resolve(strict=False)
        else:
            if self.native and folder in (".", "./", ".\\"):
                self.root.mkdir(parents=True, exist_ok=True)
            cwd = self.path(folder)
        if not cwd.exists() or not cwd.is_dir():
            raise ValueError("la carpeta de ejecución no existe o no es un directorio")
        if self._is_reparse(cwd):
            raise ValueError("no se ejecuta desde un enlace simbólico o junction")
        if not self.native and (cwd == self.root or "," in str(cwd)):
            raise ValueError("folder debe ser una carpeta de proyecto dentro del workspace")
        return cwd

    def path(self, relative: str) -> Path:
        if (
            not isinstance(relative, str)
            or not relative.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in relative)
            or len(relative) > MAX_PATH_LENGTH
        ):
            raise ValueError("ruta vacía, inválida o demasiado larga")
        # Treat both separator styles as separators even when this code is
        # running on POSIX: projects are shared with Windows installations.
        portable = relative.replace("\\", "/")
        drive, _ = ntpath.splitdrive(relative)
        parts_raw = portable.split("/")
        if drive or portable.startswith("/") or any(p == ".." for p in parts_raw):
            raise ValueError("ruta absoluta o con salida del proyecto no permitida")
        parts = [p for p in parts_raw if p not in ("", ".")]
        if any(part != part.rstrip(". ") for part in parts):
            raise ValueError("no se permiten nombres con puntos o espacios finales")
        if not parts:
            target = self.root
        else:
            step = self.root
            for part in parts:
                step = step / part
                if step.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(step):
                    raise ValueError("no sigo enlaces ni accesos directos dentro de los proyectos")
            target = step.resolve(strict=False)
        if target != self.root and self.root not in target.parents:
            raise ValueError("ruta fuera de la carpeta de proyectos")
        normalised = [p.lower().rstrip(". ") for p in parts]
        if any(normalised[i : i + 2] == [".config", "gcloud"] for i in range(max(0, len(normalised) - 1))):
            raise ValueError("ruta protegida")
        for index, name in enumerate(normalised):
            if name in (".git", TAINT, BACKUPS, ".freefall-browser") or name in SECRET_DIRS:
                raise ValueError("ruta protegida")
            if (
                ":" in name
                or any(char in WINDOWS_FORBIDDEN for char in name)
                or name in WINDOWS_DEVICES
                or name.split(".", 1)[0] in WINDOWS_DEVICES
            ):
                raise ValueError("nombre reservado o no compatible con Windows")
            final = index == len(normalised) - 1
            if name.startswith(SECRET_FILES) and not (final and name.endswith(".example")):
                raise ValueError("archivo o carpeta de secretos no permitido")
            if name.endswith(SECRET_SUFFIXES):
                raise ValueError("archivo de claves o certificados no permitido")
        return target

    def list_files(self, relative: str = ".") -> str:
        base = self.path(relative)
        if not base.is_dir():
            return "(la carpeta no existe)"
        found = []
        for folder, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in (".git", "node_modules", "__pycache__", BACKUPS, *SECRET_DIRS))
            for name in sorted(files):
                candidate = Path(folder, name)
                rel = candidate.relative_to(self.root).as_posix()
                try:
                    self.path(rel)
                except ValueError:
                    continue
                found.append(rel)
            if len(found) >= 200:
                break
        return "\n".join(found[:200]) or "(vacía)"

    def inspect_project(self, relative: str = ".") -> str:
        """Return a bounded, read-only inventory of a project and likely checks."""
        base = self.path(relative)
        if not base.is_dir():
            raise ValueError("la carpeta indicada no existe o no es un proyecto")
        ignored = {
            ".git",
            "node_modules",
            "__pycache__",
            ".venv",
            "venv",
            "dist",
            "build",
            BACKUPS,
            ".freefall-browser",
            "target",
            "bin",
            "obj",
        }
        manifests = {
            "pyproject.toml",
            "setup.py",
            "requirements.txt",
            "package.json",
            "Cargo.toml",
            "go.mod",
            "pom.xml",
            "build.gradle",
            "build.gradle.kts",
            "composer.json",
            "Gemfile",
        }
        files: list[Path] = []
        dirs: set[str] = set()
        for folder, children, names in os.walk(base, followlinks=False):
            children[:] = [
                name for name in sorted(children) if name not in ignored and not Path(folder, name).is_symlink()
            ]
            current = Path(folder)
            if current != base:
                dirs.add(current.relative_to(base).parts[0])
            for name in sorted(names):
                path = current / name
                if path.is_symlink():
                    continue
                rel = path.relative_to(self.root).as_posix()
                try:
                    self.path(rel)
                except ValueError:
                    continue
                if len(files) < 1200:
                    files.append(path)
            if len(files) >= 1200:
                break
        suffixes: dict[str, int] = {}
        tests = []
        found_manifests = []
        for path in files:
            suffix = path.suffix.lower() or "(sin extensión)"
            suffixes[suffix] = suffixes.get(suffix, 0) + 1
            rel = path.relative_to(base).as_posix()
            if path.name.lower() in manifests or path.suffix.lower() in (".sln", ".csproj", ".fsproj"):
                found_manifests.append(rel)
            if path.name.startswith(("test_",)) or path.name.endswith(
                ("_test.py", ".spec.ts", ".test.ts", ".spec.js", ".test.js")
            ):
                tests.append(rel)
        commands: list[str] = []
        details: list[str] = []
        manifest_paths = {path.relative_to(base).as_posix(): path for path in files}
        pyproject = manifest_paths.get("pyproject.toml")
        if pyproject:
            try:
                with pyproject.open("r", encoding="utf-8", errors="replace") as handle:
                    manifest = handle.read(100_001)
                if len(manifest) > 100_000:
                    raise ValueError("manifiesto demasiado grande")
                data = tomllib.loads(manifest)
                project = data.get("project", {})
                if isinstance(project, dict) and project.get("name"):
                    details.append(
                        f"Python: {project['name']} (requires {project.get('requires-python', 'sin especificar')})"
                    )
                if "pytest" in data.get("tool", {}):
                    commands.append("python -m pytest")
            except (OSError, ValueError, tomllib.TOMLDecodeError):
                details.append("pyproject.toml: no se pudo interpretar")
        package = manifest_paths.get("package.json")
        if package:
            try:
                with package.open("r", encoding="utf-8", errors="replace") as handle:
                    manifest = handle.read(100_001)
                if len(manifest) > 100_000:
                    raise ValueError("manifiesto demasiado grande")
                data = json.loads(manifest)
                if isinstance(data, dict):
                    details.append(f"Node: {data.get('name', 'proyecto sin nombre')}")
                    scripts = data.get("scripts", {})
                    if isinstance(scripts, dict):
                        commands.extend(
                            f"npm run {name}" for name in ("test", "build", "lint", "check") if name in scripts
                        )
            except (OSError, ValueError):
                details.append("package.json: no se pudo interpretar")
        if "Cargo.toml" in manifest_paths:
            details.append("Rust / Cargo detectado")
            commands.extend(["cargo test", "cargo check"])
        dotnet = [name for name in found_manifests if name.lower().endswith((".sln", ".csproj", ".fsproj"))]
        if dotnet:
            details.append(".NET detectado: " + ", ".join(dotnet[:8]))
            commands.extend(["dotnet test", "dotnet build"])
        if "go.mod" in manifest_paths:
            details.append("Go detectado (el ejecutor aislado aún no incluye Go)")
        if "pom.xml" in manifest_paths:
            details.append("Java / Maven detectado (el ejecutor aislado aún no incluye Maven)")
        if "build.gradle" in manifest_paths or "build.gradle.kts" in manifest_paths:
            details.append("Gradle detectado (el ejecutor aislado aún no incluye Gradle)")
        if not commands and tests:
            commands.append("inspecciona la configuración de pruebas antes de ejecutar")
        rel_root = base.relative_to(self.root).as_posix() if base != self.root else "."
        lines = [
            f"PROYECTO: {rel_root}",
            f"ARCHIVOS INSPECCIONADOS: {len(files)}" + (" (límite alcanzado)" if len(files) >= 1200 else ""),
        ]
        if details:
            lines.extend(details)
        if found_manifests:
            lines.append("MANIFIESTOS: " + ", ".join(found_manifests[:30]))
        if tests:
            lines.append(f"ARCHIVOS DE PRUEBA: {len(tests)}; " + ", ".join(tests[:20]))
        lines.append(
            "TIPOS DE ARCHIVO: "
            + ", ".join(
                f"{ext}={count}" for ext, count in sorted(suffixes.items(), key=lambda item: (-item[1], item[0]))[:15]
            )
        )
        lines.append(
            "COMPROBACIONES POSIBLES (verifica dependencias antes de ejecutar): "
            + ("; ".join(dict.fromkeys(commands)) or "no detectadas")
        )
        lines.append("NOTA: inventario estático; no se ha ejecutado ni validado código.")
        return "\n".join(lines)[:MAX_READ]

    def read_file(self, relative: str, offset: int = 0) -> str:
        with self.path(relative).open(encoding="utf-8", errors="replace") as f:
            text = f.read(MAX_WRITE)
        chunk = text[offset : offset + MAX_READ]
        chunk = "\n".join("[línea oculta: posible secreto]" if private(line) else line for line in chunk.split("\n"))
        more = len(text) - offset - MAX_READ
        return chunk + (f"\n[quedan {more} caracteres; usa offset={offset + MAX_READ}]" if more > 0 else "")

    def write_file(self, relative: str, content: str) -> str:
        if len(content) > MAX_WRITE:
            raise ValueError("archivo demasiado grande")
        target = self.path(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Re-check after directory creation so an existing junction/symlink is
        # never followed merely because the parent was initially missing.
        target = self.path(relative)
        if target.exists() and not target.is_file():
            raise ValueError("solo se pueden sobrescribir archivos normales")
        if target.is_file():
            saved = self.root / BACKUPS / str(time.time_ns()) / target.relative_to(self.root)
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, saved)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            if target.exists():
                os.chmod(tmp_name, target.stat().st_mode)
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        # Verify the write instead of trusting os.replace: the agent may only
        # report a file as written when the bytes on disk are the requested ones.
        if target.read_bytes() != content.encode("utf-8"):
            raise ValueError(f"el archivo {target} no coincide con el contenido tras escribirlo")
        return f"escrito {target} ({len(content)} caracteres, verificado)"

    def taint(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / TAINT).touch()

    @staticmethod
    def _masked_filename(name: str) -> bool:
        lower = name.lower()
        if lower in {".env.example", ".env.sample", ".env.template"}:
            return False
        return (
            lower in SECRET_FILES
            or lower.startswith((".env.", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc", "credentials"))
            or lower
            in {
                "secrets.json",
                "secret.json",
                "token.json",
                "service-account.json",
                "service_account.json",
                "google-credentials.json",
                "credentials.json",
                "auth.json",
                "nuget.config",
                "gradle.properties",
                "azureprofile.json",
                "aws_credentials",
                "terraform.tfstate",
                "terraform.tfstate.backup",
            }
            or lower.startswith(("firebase-adminsdk", "service-account"))
            or Path(lower).suffix in SECRET_SUFFIXES
            or Path(lower).suffix in {".tfstate", ".tfstate.backup"}
        )

    def _protected_mounts(self, cwd: Path, mask_root: Path) -> list[tuple[Path, str]]:
        """Overlay known credential stores with empty read-only mounts in the container.

        The project remains writable for builds, but existing credentials, browser
        sessions, backups and repository hooks/config never enter executed code.
        A sensitive symlink fails closed rather than following an unknown target.
        """
        mask_root.mkdir(parents=True, exist_ok=True)
        mounts: list[tuple[Path, str]] = []
        protected_dirs = SECRET_DIRS | {
            BACKUPS,
            ".freefall-browser",
            "secrets",
            "credentials",
            ".cargo",
            ".nuget",
            ".m2",
        }

        def add_mask(relative: Path, is_dir: bool) -> None:
            if "," in relative.as_posix():
                raise ValueError("no puedo aislar de forma segura una ruta protegida que contiene comas")
            destination = mask_root / relative
            if is_dir:
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.touch(exist_ok=True)
            mounts.append((destination, "/work/" + relative.as_posix()))
            if len(mounts) > 128:
                raise ValueError("demasiadas rutas protegidas en el proyecto; ejecución bloqueada")

        for folder, dirs, files in os.walk(cwd, topdown=True, followlinks=False):
            current = Path(folder)
            kept_dirs = []
            for name in sorted(dirs):
                path = current / name
                relative = path.relative_to(cwd)
                if name.lower() == ".git" and current == cwd:
                    continue  # mounted separately, read-only
                config_credentials = tuple(part.lower() for part in relative.parts[-2:]) == (".config", "gcloud")
                sensitive_dir = (
                    name.lower() in {item.lower() for item in protected_dirs}
                    or name.lower() == ".git"
                    or config_credentials
                )
                is_link = path.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(path)
                if sensitive_dir:
                    if is_link:
                        raise ValueError(
                            f"la ruta protegida {relative.as_posix()} es un enlace; no ejecuto el proyecto"
                        )
                    add_mask(relative, True)
                    continue
                if is_link:
                    continue
                kept_dirs.append(name)
            dirs[:] = kept_dirs

            for name in sorted(files):
                if not self._masked_filename(name):
                    continue
                path = current / name
                relative = path.relative_to(cwd)
                if path.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(path):
                    raise ValueError(f"el archivo protegido {relative.as_posix()} es un enlace; no ejecuto el proyecto")
                add_mask(relative, False)

        # A repository config can contain credentials and executable hooks.
        git_path = cwd / ".git"
        if git_path.is_dir():
            config = git_path / "config"
            if config.is_file() and not config.is_symlink():
                add_mask(Path(".git") / "config", False)
            elif config.is_symlink():
                raise ValueError("la configuración de Git es un enlace; no ejecuto el proyecto")
            hooks = git_path / "hooks"
            if hooks.is_dir() and not hooks.is_symlink():
                add_mask(Path(".git") / "hooks", True)
            elif hooks.is_symlink():
                raise ValueError("los hooks de Git son un enlace; no ejecuto el proyecto")
        return mounts

    def _container_args(
        self, command: str, cwd: Path, name: str, protected_mounts: list[tuple[Path, str]] | None = None
    ) -> list[str]:
        """Build the locked-down engine invocation for an already checked folder."""
        if (
            not isinstance(command, str)
            or not command.strip()
            or len(command) > MAX_COMMAND_LENGTH
            or "\x00" in command
        ):
            raise ValueError("comando vacío, inválido o demasiado largo")
        args = shlex.split(command)
        if len(args) > 128 or any(len(arg) > 4096 for arg in args):
            raise ValueError("comando demasiado complejo")
        if not args:
            raise ValueError("comando vacío")
        program, rest = args[0].lower(), args[1:]
        if program not in ALLOWED:
            raise ValueError(f"programa no permitido: {args[0]}")
        image, first = ALLOWED[program]
        if first is not None and (not rest or rest[0] not in first):
            raise ValueError(f"{program}: solo {', '.join(sorted(first))}")
        if not self.engine:
            raise ValueError("para ejecutar código instala Docker Desktop o Podman; sin aislamiento no se ejecuta")
        cwd = cwd.resolve()
        if cwd == self.root or not cwd.is_dir() or "," in str(cwd):
            raise ValueError("folder debe ser la carpeta de un proyecto dentro de la carpeta de proyectos")
        network = "none"
        if rest and (program, rest[0]) in INSTALL:
            safe_options = {"--ignore-scripts", "--ignore-scripts=false"} if program == "npm" else set()
            if any(
                "://" in a or a.startswith("git+") or (a.startswith("-") and a not in safe_options) for a in rest[1:]
            ):
                raise ValueError("instala paquetes por nombre, sin URL ni opciones personalizadas")
            network = "bridge"
            if program == "pip":
                rest = [
                    *rest,
                    "--only-binary=:all:",
                    "--no-input",
                    "--disable-pip-version-check",
                    "--target=/work/.deps",
                ]
            elif program == "npm":
                rest = [a for a in rest if a not in safe_options]
                rest = [*rest, "--no-audit", "--no-fund", "--ignore-scripts"]
        user = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "1000:1000"
        env = [
            "HOME=/tmp",
            "PYTHONPATH=/work/.deps",
            "GIT_CONFIG_NOSYSTEM=1",
            "GIT_CONFIG_GLOBAL=/dev/null",
            "GIT_PAGER=cat",
            "PAGER=cat",
        ]
        mounts = ["--mount", f"type=bind,source={cwd},target=/work"]
        git_path = cwd / ".git"
        if git_path.is_dir():
            # Keep Git metadata read-only, with config and hooks overlaid below.
            mounts += ["--mount", f"type=bind,source={git_path},target=/work/.git,readonly"]
        for source, target in protected_mounts or []:
            if "," in str(source) or "," in target:
                raise ValueError("ruta protegida no compatible con el montaje aislado")
            mounts += ["--mount", f"type=bind,source={source},target={target},readonly"]
        if program == "git" and rest:
            if rest[0] == "status":
                rest = [*rest[:1], "--no-optional-locks", *rest[1:]]
            if rest[0] in ("diff", "show", "log"):
                rest = [*rest[:1], "--no-ext-diff", "--no-textconv", *rest[1:]]
            # Disable repo-local helpers that could execute code during inspection.
            rest = ["-c", "core.fsmonitor=false", "-c", "core.pager=cat", *rest]
        return [
            *self.engine,
            "run",
            "--rm",
            "--init",
            "--name",
            name,
            "--network",
            network,
            "--user",
            user,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=128m,mode=1777",
            "--memory",
            "1536m",
            "--memory-swap",
            "1536m",
            "--cpus",
            "1.5",
            "--pids-limit",
            "128",
            "--ulimit",
            "nofile=256:256",
            "--shm-size",
            "64m",
            *mounts,
            "--workdir",
            "/work",
            *[x for e in env for x in ("-e", e)],
            "--entrypoint",
            program,
            image,
            *rest,
        ]

    def container(self, command: str, folder: str, name: str) -> list[str]:
        """The full engine command line for `command` run inside `folder`."""
        return self._container_args(command, self.path(folder), name)

    @staticmethod
    def _native_powershell_args(command: str) -> list[str]:
        """Build a PowerShell invocation that runs as the logged-in user.

        The command is passed as one argv element (never through cmd.exe).
        Windows ACLs and UAC remain in force; Freefall does not auto-elevate.
        """
        if (
            not isinstance(command, str)
            or not command.strip()
            or len(command) > MAX_COMMAND_LENGTH
            or "\x00" in command
        ):
            raise ValueError("comando vacío, inválido o demasiado largo")
        shell = shutil.which("pwsh") or shutil.which("powershell.exe") or shutil.which("powershell")
        if not shell and os.name == "nt":
            system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
            candidate = system_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            if candidate.is_file():
                shell = str(candidate)
        if not shell:
            raise ValueError("no se encontró PowerShell (pwsh o Windows PowerShell)")
        script = (
            "$ErrorActionPreference = 'Stop'; "
            "$ProgressPreference = 'SilentlyContinue'; "
            "$OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
            "[Console]::OutputEncoding = $OutputEncoding; "
            "try {\n" + command + "\n"
            "$__ff_ok = $?; $__ff_exit = $LASTEXITCODE; "
            "if ($null -ne $__ff_exit) { exit [int]$__ff_exit }; "
            "if ($__ff_ok) { exit 0 } else { exit 1 }\n"
            "} catch { [Console]::Error.WriteLine($_.ToString()); exit 1 }"
        )
        return [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]

    def run(self, command: str, folder: str = ".", timeout: float = 300, active=lambda: True) -> tuple[bool, str]:
        if (self.root / TAINT).exists():
            raise ValueError(f"se detectó contenido hostil; revisa los archivos y borra {TAINT} para ejecutar")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout):
            raise ValueError("tiempo límite inválido")
        timeout = min(max(float(timeout), 1.0), 600.0)
        cwd = self.execution_folder(folder)
        if self.native:
            args = self._native_powershell_args(command)
            return self._execute(args, None, timeout, active, cwd=cwd)
        if not self.engine:
            raise ValueError(
                "no hay ejecutor disponible: habilita PowerShell nativo en Windows o instala Docker/Podman"
            )
        name = f"freefall-{uuid.uuid4().hex[:12]}"
        with tempfile.TemporaryDirectory(prefix="freefall-mask-") as temp:
            masks = self._protected_mounts(cwd, Path(temp))
            args = self._container_args(command, cwd, name, masks)
            return self._execute(args, name, timeout, active, cwd=None)

    def _popen(self, args: list[str], cwd: Path | None = None) -> subprocess.Popen:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        return subprocess.Popen(
            args,
            cwd=str(cwd) if cwd else None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
            start_new_session=os.name != "nt",
            creationflags=creationflags,
        )

    def spawn(self, command: str, folder: str = ".") -> Spawned:
        """Start `command` without waiting; the caller reads and reaps it.

        Uses the same executor, folder rules and container isolation as
        `run`. The caller owns the returned handle and must call `terminate`
        or `close` when it stops supervising the process.
        """
        if (self.root / TAINT).exists():
            raise ValueError(f"se detectó contenido hostil; revisa los archivos y borra {TAINT} para ejecutar")
        cwd = self.execution_folder(folder)
        if self.native:
            return Spawned(self._popen(self._native_powershell_args(command), cwd=cwd))
        if not self.engine:
            raise ValueError(
                "no hay ejecutor disponible: habilita PowerShell nativo en Windows o instala Docker/Podman"
            )
        name = f"freefall-{uuid.uuid4().hex[:12]}"
        temp = tempfile.TemporaryDirectory(prefix="freefall-mask-")
        try:
            masks = self._protected_mounts(cwd, Path(temp.name))
            args = self._container_args(command, cwd, name, masks)
            return Spawned(self._popen(args), self.engine, name, temp)
        except Exception:
            temp.cleanup()
            raise

    def _execute(
        self, args: list[str], name: str | None, timeout: float, active, cwd: Path | None = None
    ) -> tuple[bool, str]:
        head = bytearray()
        tail = bytearray()
        total_output = 0
        overflow = threading.Event()
        proc = self._popen(args, cwd=cwd)

        def drain() -> None:
            nonlocal total_output
            assert proc.stdout is not None
            while True:
                chunk = proc.stdout.read(64 * 1024)
                if not chunk:
                    break
                total_output += len(chunk)
                if len(head) < MAX_OUTPUT_HEAD:
                    take = min(len(chunk), MAX_OUTPUT_HEAD - len(head))
                    head.extend(chunk[:take])
                    chunk = chunk[take:]
                if chunk:
                    tail.extend(chunk)
                    if len(tail) > MAX_OUTPUT_TAIL:
                        del tail[:-MAX_OUTPUT_TAIL]
                if total_output > MAX_COMMAND_OUTPUT:
                    overflow.set()
            proc.stdout.close()

        reader = threading.Thread(target=drain, name="freefall-command-output", daemon=True)
        reader.start()
        end, why = time.monotonic() + timeout, ""
        while proc.poll() is None:
            try:
                enabled = bool(active())
            except Exception:
                enabled = False
            why = (
                "detenido"
                if not enabled
                else "tiempo agotado"
                if time.monotonic() > end
                else "salida demasiado grande"
                if overflow.is_set()
                else ""
            )
            if why:  # killing the client alone would leave the container running
                if name and self.engine:
                    try:
                        subprocess.run([*self.engine, "kill", name], capture_output=True, timeout=30)
                    except (OSError, subprocess.SubprocessError):
                        pass
                _kill(proc)
                break
            time.sleep(0.05)
        proc.wait()
        reader.join(timeout=5)
        if reader.is_alive():
            _kill(proc)
            reader.join(timeout=1)
            why = why or "salida del proceso no finalizó"
        if not why and overflow.is_set():
            why = "salida demasiado grande"
        omitted = total_output - len(head) - len(tail)
        head_text = bytes(head).decode("utf-8", "replace")
        tail_text = bytes(tail).decode("utf-8", "replace")
        if omitted > 0:
            cut = head_text.rfind("\n")
            if cut >= 0:
                head_text = head_text[:cut]
            cut = tail_text.find("\n")
            if cut >= 0:
                tail_text = tail_text[cut + 1 :]
            text = f"{head_text}\n[... {omitted} bytes intermedios omitidos ...]\n{tail_text}"
        else:
            text = head_text + tail_text
        text = "\n".join("[línea oculta: posible secreto]" if private(line) else line for line in text.split("\n"))
        return proc.returncode == 0 and not why, f"código {proc.returncode} {why}\n{text}"

    @staticmethod
    def _is_reparse(path: Path) -> bool:
        return path.is_symlink() or bool(getattr(os.path, "isjunction", lambda _: False)(path))

    @classmethod
    def _tree_stats(cls, root: Path) -> tuple[int, int]:
        """Return (regular file count, bytes) without traversing links/junctions."""
        count = size = 0
        for folder, dirs, files in os.walk(root, topdown=True, followlinks=False):
            current = Path(folder)
            dirs[:] = [name for name in dirs if not cls._is_reparse(current / name)]
            for name in files:
                item = current / name
                if cls._is_reparse(item):
                    continue
                try:
                    info = item.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not item.is_file():
                    continue
                count += 1
                size += info.st_size
                if count > MAX_CLEAN_ENTRIES:
                    raise ValueError("la limpieza superaría el límite de elementos; reduce la carpeta objetivo")
        return count, size

    def clean_generated(self, folder: str = ".") -> str:
        """Automatically remove only well-known generated/cache directories
        below one project folder. Never follows links or crosses the workspace.
        This does not touch source files, documents, .git, credentials or user folders.
        """
        base = self.path(folder)
        if base == self.root or not base.is_dir() or self._is_reparse(base):
            raise ValueError("clean_generated necesita una carpeta de proyecto dentro del workspace")
        candidates: list[Path] = []
        never_enter = {".git", BACKUPS.lower(), TAINT.lower(), ".freefall-browser", *SECRET_DIRS}
        never_enter = {name.lower() for name in never_enter}
        for current, dirs, _files in os.walk(base, topdown=True, followlinks=False):
            current_path = Path(current)
            kept: list[str] = []
            for name in sorted(dirs):
                item = current_path / name
                if self._is_reparse(item) or name.lower() in never_enter:
                    continue
                if name.lower() in GENERATED_DIRS:
                    candidates.append(item)
                    if len(candidates) > MAX_CLEAN_CANDIDATES:
                        raise ValueError("demasiadas carpetas generadas; limita la limpieza a un subproyecto")
                else:
                    kept.append(name)
            dirs[:] = kept
        removed = skipped = files = total_bytes = 0
        removed_names: list[str] = []
        for candidate in candidates:
            relative = candidate.relative_to(self.root).as_posix()
            checked = self.path(relative)
            if checked != candidate or candidate == self.root or self._is_reparse(candidate):
                skipped += 1
                continue
            try:
                count, size = self._tree_stats(candidate)
                shutil.rmtree(candidate)
                removed += 1
                files += count
                total_bytes += size
                removed_names.append(relative)
            except (OSError, ValueError):
                skipped += 1  # locked, oversized or malformed cache; keep working on other candidates
        mib = total_bytes / (1024 * 1024)
        return (
            f"Limpieza automática de artefactos generados: {removed} carpetas, "
            f"{files} archivos, {mib:.1f} MiB recuperables; {skipped} omitidos. "
            + ("Carpetas: " + ", ".join(removed_names[:20]) if removed_names else "No había cachés que limpiar.")
        )

    def clean_temp(self, older_than_days: int = 14) -> str:
        """Clean stale, recognisably temporary items from the current user's
        OS temp directory. Personal documents and executable installers are skipped.
        Active/locked items and links are left untouched.
        """
        if (
            isinstance(older_than_days, bool)
            or not isinstance(older_than_days, (int, float))
            or int(older_than_days) != older_than_days
            or not 7 <= older_than_days <= 365
        ):
            raise ValueError("older_than_days debe estar entre 7 y 365")
        temp_root = Path(tempfile.gettempdir()).resolve(strict=True)
        home = Path.home().resolve()
        if temp_root == Path(temp_root.anchor) or temp_root == home or not temp_root.is_dir():
            raise ValueError("la carpeta temporal del sistema no es válida")
        if os.name == "nt":
            profile_value = os.environ.get("USERPROFILE")
            profile = Path(profile_value).resolve() if profile_value else home
            if profile not in temp_root.parents or temp_root.name.lower() != "temp":
                raise ValueError("la limpieza solo puede usar la carpeta Temp del usuario actual")
        cutoff = time.time() - int(older_than_days) * 86400
        candidates: list[Path] = []
        for item in temp_root.iterdir():
            name = item.name.lower()
            if self._is_reparse(item) or any(
                x in name for x in ("credential", "password", "secret", "wallet", "backup", "keepass")
            ):
                continue
            try:
                info = item.stat(follow_symlinks=False)
            except OSError:
                continue
            if info.st_mtime > cutoff:
                continue
            if item.is_file():
                if item.suffix.lower() not in TEMP_SUFFIXES:
                    continue
            elif item.is_dir():
                if not name.startswith(TEMP_DIR_PREFIXES):
                    continue
            else:
                continue
            candidates.append(item)
            if len(candidates) >= MAX_CLEAN_CANDIDATES:
                break
        files = total_bytes = removed = skipped = 0
        for item in candidates:
            if self._is_reparse(item):
                skipped += 1
                continue
            try:
                if item.is_dir():
                    count, size = self._tree_stats(item)
                    shutil.rmtree(item)
                else:
                    info = item.stat(follow_symlinks=False)
                    count, size = 1, info.st_size
                    item.unlink()
                removed += 1
                files += count
                total_bytes += size
            except (OSError, ValueError):
                skipped += 1
        return (
            f"Limpieza automática de temporales antiguos (>{int(older_than_days)} días): "
            f"{removed} elementos, {files} archivos, {total_bytes / (1024 * 1024):.1f} MiB liberados; "
            f"{skipped} omitidos por estar protegidos o en uso."
        )

    def save_download(self, relative: str, data: bytes) -> str:
        target = self.path(relative)
        if target.suffix.lower() in EXECUTABLES:
            raise ValueError("no descargo ejecutables")
        if target.exists():
            raise ValueError("ese archivo ya existe; usa otro nombre")
        if not isinstance(data, bytes) or len(data) > 20_000_000:
            raise ValueError("descarga inválida o demasiado grande")
        target.parent.mkdir(parents=True, exist_ok=True)
        target = self.path(relative)  # Re-check after creating parent directories.
        if target.exists():
            raise ValueError("ese archivo ya existe; usa otro nombre")
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".download", dir=target.parent)
        created_target = False
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                # Hard-link creation is atomic and refuses to replace a file
                # that appeared after the initial existence check.
                os.link(tmp_name, target)
                created_target = True
            except FileExistsError:
                raise ValueError("ese archivo ya existe; usa otro nombre") from None
            except OSError:
                # Filesystems without hard-link support: retain no-clobber semantics.
                out_fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                created_target = True
                with os.fdopen(out_fd, "wb") as output, open(tmp_name, "rb") as source:
                    shutil.copyfileobj(source, output)
                    output.flush()
                    os.fsync(output.fileno())
        except Exception:
            if created_target:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
            raise
        finally:
            Path(tmp_name).unlink(missing_ok=True)
        return f"descargado en {target} ({len(data)} bytes)"


def _kill(proc: subprocess.Popen) -> None:
    """The whole process tree, not just the parent."""
    if os.name == "nt":
        taskkill = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run([str(taskkill), "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass
