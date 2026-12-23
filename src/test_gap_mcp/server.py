"""
Test Gap MCP Server — Main Entry Point.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)

Combines JaCoCo coverage, PIT/Descartes mutation testing, Surefire test reports,
and static test scanning to find Java methods whose tests run the code without checking it.
"""

from __future__ import annotations

import hmac
import importlib.metadata
import ipaddress
import os
import shutil
import sys
from pathlib import Path

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from test_gap_mcp import __version__
from test_gap_mcp.context import GapContext
from test_gap_mcp.gap_tools import register_gap_tools
from test_gap_mcp.hints import call
from test_gap_mcp.job_tools import register_job_tools
from test_gap_mcp.out_tools import register_out_tools
from test_gap_mcp.prompts import register_prompts
from test_gap_mcp.report_tools import register_report_tools
from test_gap_mcp.run_tools import register_run_tools
from test_gap_mcp.safety import _guarded, run_tool
from test_gap_mcp.suggest_tools import register_suggest_tools

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)

mcp = FastMCP(
    "test-gap",
    instructions=(
        "Test Gap MCP — find Java methods whose tests run the code but do not check its results, using JaCoCo "
        "coverage and PIT mutation testing, and suggest the tests that would catch them. Start with "
        "testgap_find_gaps(repo_path). It finds existing reports in target/ and build/; without reports, run "
        "testgap_run_coverage and testgap_run_mutations (background jobs on a COPY of the repository; needs "
        "TESTGAP_ALLOW_BUILD=true). Suggested tests are text: this server never writes files."
    ),
)

ctx = GapContext.from_env()
register_report_tools(mcp, ctx)
register_gap_tools(mcp, ctx)
register_suggest_tools(mcp, ctx)
register_run_tools(mcp, ctx)
register_job_tools(mcp, ctx)
register_out_tools(mcp, ctx)
register_prompts(mcp, ctx)


def _probe_binary(name: str, version_args: list[str]) -> str:
    exe = shutil.which(name)
    if not exe and name == "mvn":
        exe = shutil.which("mvn.cmd")
    if not exe:
        return "not found on PATH"
    code, out, err = run_tool([name, *version_args], cwd=Path.cwd(), timeout=10)
    combined = (out or err or "").strip()
    if name == "java" and err.strip():
        combined = err.strip()
    first_line = combined.splitlines()[0] if combined else f"exit {code}"
    return f"{exe} ({first_line})"


def _m2_artifact_status(m2_repo: Path, group: str, artifact: str, version: str) -> str:
    rel = Path(*group.split(".")) / artifact / version
    art_dir = m2_repo / rel
    if art_dir.is_dir() and any(art_dir.glob("*.jar")):
        return f"cached ({art_dir})"
    if art_dir.is_dir():
        return f"dir present, no jar ({art_dir})"
    return "not cached in ~/.m2 (will download on first build run)"


def _disk_free_str(path: Path) -> str:
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(probe)
        gb = usage.free / (1024 ** 3)
        return f"{gb:.1f} GB free"
    except OSError:
        return "unknown"


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
@_guarded
async def testgap_check_environment() -> str:
    """Check server/Python/MCP versions, java/mvn availability, build flags, cached ~/.m2 plugins, allowed roots, and work dir disk space.

    Args:
        None.
    """
    def _work() -> str:
        try:
            mcp_ver = importlib.metadata.version("mcp")
        except importlib.metadata.PackageNotFoundError:
            mcp_ver = "unknown"

        roots = ", ".join(str(r) for r in ctx.settings.allowed_roots)
        java_info = _probe_binary("java", ["-version"])
        mvn_info = _probe_binary("mvn", ["--version"])
        git_info = _probe_binary("git", ["--version"])
        java_home = os.environ.get("JAVA_HOME", "").strip() or "(unset)"
        from test_gap_mcp.runners import resolve_maven_java_home

        _mvn_home, mvn_jdk_note = resolve_maven_java_home(ctx)
        mvn_jdk = mvn_jdk_note.replace("ℹ️ ", "") if mvn_jdk_note else "JAVA_HOME (as configured)"

        m2_repo = Path.home() / ".m2" / "repository"
        jacoco_st = _m2_artifact_status(m2_repo, "org.jacoco", "jacoco-maven-plugin", ctx.settings.jacoco_version)
        pit_st = _m2_artifact_status(m2_repo, "org.pitest", "pitest-maven", ctx.settings.pit_version)
        j5_st = _m2_artifact_status(m2_repo, "org.pitest", "pitest-junit5-plugin", ctx.settings.pit_junit5_version)
        desc_st = _m2_artifact_status(m2_repo, "eu.stamp-project", "descartes", ctx.settings.descartes_version)

        disk_str = _disk_free_str(ctx.settings.work_dir)

        lines = [
            f"🧪 test-gap-mcp v{__version__}",
            f"  • Python: {sys.version.split()[0]} ({sys.executable})",
            f"  • MCP SDK: {mcp_ver}",
            f"  • TESTGAP_ALLOWED_ROOTS: {roots}",
            f"  • TESTGAP_WORK_DIR: {ctx.settings.work_dir} ({disk_str})",
            f"  • TESTGAP_REPORT_DIR: {ctx.settings.report_dir}",
            f"  • TESTGAP_ALLOW_BUILD: {str(ctx.settings.allow_build).lower()} "
            f"(TESTGAP_MAVEN_OFFLINE={str(ctx.settings.maven_offline).lower()})",
            f"  • Thresholds: TESTGAP_MIN_MUTANTS={ctx.settings.min_mutants}, "
            f"TESTGAP_EXCLUDE_TRIVIAL={str(ctx.settings.exclude_trivial).lower()}, "
            f"TESTGAP_MAX_JOBS={ctx.settings.max_jobs}, TESTGAP_BUILD_TIMEOUT={ctx.settings.build_timeout}s",
            "  • Toolchain:",
            f"    - java:      {java_info}",
            f"    - JAVA_HOME: {java_home}",
            f"    - Maven JDK: {mvn_jdk}",
            f"    - mvn:       {mvn_info}",
            f"    - git:       {git_info}",
            f"  • Local Maven cache ({m2_repo}):",
            f"    - jacoco-maven-plugin {ctx.settings.jacoco_version}: {jacoco_st}",
            f"    - pitest-maven {ctx.settings.pit_version}: {pit_st}",
            f"    - pitest-junit5-plugin {ctx.settings.pit_junit5_version}: {j5_st}",
            f"    - descartes {ctx.settings.descartes_version}: {desc_st}",
            "",
            "Next",
            "  1. " + call("testgap_find_gaps", repo_path=None) + " — inspect existing coverage and mutation reports",
        ]
        return "\n".join(lines)

    return await anyio.to_thread.run_sync(_work)


# ============================================================
# HTTP Health Route & Entry Point
# ============================================================

@mcp.custom_route("/health", methods=["GET"])
async def health_check(_request):
    from starlette.responses import JSONResponse

    return JSONResponse({"status": "healthy", "server": "test-gap-mcp", "version": __version__})


def _is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if h in ("127.0.0.1", "localhost", "::1"):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _build_bearer_app(asgi_app, expected_token: str):
    """Wrap an ASGI app with Bearer token verification (bypassing /health)."""
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse

    class _BearerMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            if request.url.path == "/health":
                return await call_next(request)
            auth = request.headers.get("authorization", "")
            prefix = "Bearer "
            if not auth.startswith(prefix):
                return JSONResponse({"error": "Unauthorized: missing Bearer token"}, status_code=401)
            supplied = auth[len(prefix) :].strip()
            if not hmac.compare_digest(supplied, expected_token):
                return JSONResponse({"error": "Forbidden: invalid Bearer token"}, status_code=403)
            return await call_next(request)

    asgi_app.add_middleware(_BearerMiddleware)
    return asgi_app


def main() -> None:
    """Console entry point for PyPI / uvx installs and HTTP mode."""
    transport = os.environ.get("MCP_TRANSPORT", "").strip().lower()
    if not transport:
        if "--http" in sys.argv:
            transport = "streamable-http"
        elif os.environ.get("K_SERVICE"):
            transport = "streamable-http"
        else:
            transport = "stdio"

    if transport in ("http", "streamable-http", "sse"):
        port = int(os.environ.get("PORT", str(ctx.settings.port)))
        host = os.environ.get("HOST", ctx.settings.host).strip() or "127.0.0.1"
        token = os.environ.get("TESTGAP_HTTP_TOKEN", ctx.settings.http_token).strip()
        if not _is_loopback_host(host) and not token:
            print(
                f"❌ Refusing to bind HTTP server on non-loopback host {host!r} without TESTGAP_HTTP_TOKEN. "
                "Set TESTGAP_HTTP_TOKEN to a strong secret, or bind HOST=127.0.0.1.",
                file=sys.stderr,
            )
            sys.exit(1)

        mcp.settings.host = host
        mcp.settings.port = port
        mcp.settings.stateless_http = True
        mcp.settings.json_response = True
        from mcp.server.transport_security import TransportSecuritySettings

        # On localhost, only accept localhost host names, so a web page cannot reach this server
        # by pointing its own domain at 127.0.0.1. Elsewhere the bearer token does the protecting.
        names = [f"{name}:*" for name in ("127.0.0.1", "localhost", "[::1]")]
        loopback = _is_loopback_host(host)
        mcp.settings.transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=loopback,
            allowed_hosts=names if loopback else [],
            allowed_origins=[f"http://{name}" for name in names] if loopback else [],
        )

        if not loopback:
            import uvicorn

            app = _build_bearer_app(mcp.streamable_http_app(), token)
            uvicorn.run(app, host=host, port=port, log_level="warning")
        else:
            resolved = "sse" if transport == "sse" else "streamable-http"
            mcp.run(transport=resolved)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
