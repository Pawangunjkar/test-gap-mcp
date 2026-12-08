"""
Shared test helpers: generated git repository (`make_git_repo`) around `shop-pricing`.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

SAMPLE_PROJECT_SRC = Path(__file__).resolve().parent / "fixtures" / "projects" / "shop-pricing"


def _run_git_setup(cwd: Path, *args: str, env_extra: dict[str, str] | None = None) -> None:
    env = os.environ.copy()
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "A. Developer",
            "GIT_AUTHOR_EMAIL": "a.dev@example.com",
            "GIT_COMMITTER_NAME": "A. Developer",
            "GIT_COMMITTER_EMAIL": "a.dev@example.com",
        }
    )
    if env_extra:
        env.update(env_extra)
    subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=True,
    )


def make_git_repo(tmp: Path, *, copy_real_reports: bool = False) -> Path:
    """Create a git repository copy of `shop-pricing` with a `main` base commit and a `feature/shipping-tax` branch.

    The branch commit changes `ShippingRules.java` and `TaxTable.java` so `testgap_diff` can be tested
    against `main` vs `HEAD`.
    """
    repo = tmp / "shop-pricing"
    if repo.exists():
        shutil.rmtree(repo)
    shutil.copytree(SAMPLE_PROJECT_SRC, repo)

    _run_git_setup(repo, "init", "-b", "main")
    _run_git_setup(repo, "config", "user.name", "A. Developer")
    _run_git_setup(repo, "config", "user.email", "a.dev@example.com")

    shipping = repo / "pricing" / "src" / "main" / "java" / "com" / "acme" / "pricing" / "ShippingRules.java"
    tax = repo / "pricing" / "src" / "main" / "java" / "com" / "acme" / "pricing" / "TaxTable.java"

    # Base commit on main: slightly earlier ShippingRules/TaxTable
    orig_shipping = shipping.read_text(encoding="utf-8")
    orig_tax = tax.read_text(encoding="utf-8")

    shipping.write_text(
        orig_shipping.replace(
            'base = new BigDecimal("25.00").add(BigDecimal.valueOf(weightKg * 2L));',
            'base = new BigDecimal("20.00");',
        ),
        encoding="utf-8",
    )
    tax.write_text(
        orig_tax.replace(
            'base = year >= 2025 ? new BigDecimal("0.0825") : new BigDecimal("0.0725");',
            'base = new BigDecimal("0.0725");',
        ),
        encoding="utf-8",
    )

    _run_git_setup(repo, "add", "-A")
    _run_git_setup(
        repo,
        "commit",
        "-m",
        "Initial shop-pricing baseline",
        env_extra={"GIT_AUTHOR_DATE": "2026-12-01T10:00:00Z", "GIT_COMMITTER_DATE": "2026-12-01T10:00:00Z"},
    )
    _run_git_setup(repo, "tag", "v1.0.0")

    # Feature branch commit changing ShippingRules and TaxTable to match current sample sources
    _run_git_setup(repo, "checkout", "-b", "feature/shipping-tax")
    shipping.write_text(orig_shipping, encoding="utf-8")
    tax.write_text(orig_tax, encoding="utf-8")

    _run_git_setup(repo, "add", "-A")
    _run_git_setup(
        repo,
        "commit",
        "-m",
        "Update international shipping rate and 2025 CA tax rate",
        env_extra={
            "GIT_AUTHOR_NAME": "B. Engineer",
            "GIT_AUTHOR_EMAIL": "b.eng@example.com",
            "GIT_AUTHOR_DATE": "2026-12-07T14:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-07T14:00:00Z",
        },
    )

    if copy_real_reports:
        real_dir = Path(__file__).resolve().parent / "fixtures" / "real"
        jacoco_src = real_dir / "pricing-jacoco.xml"
        pit_src = real_dir / "pricing-mutations-defaults-matrix.xml"
        if jacoco_src.is_file():
            j_dst = repo / "pricing" / "target" / "site" / "jacoco" / "jacoco.xml"
            j_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(jacoco_src, j_dst)
        if pit_src.is_file():
            p_dst = repo / "pricing" / "target" / "pit-reports" / "mutations.xml"
            p_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pit_src, p_dst)

    return repo
