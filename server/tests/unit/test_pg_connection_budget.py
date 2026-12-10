"""scripts/ci/pg_connection_budget.py on the real tree and on broken copies of its inputs."""

import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts/ci/pg_connection_budget.py"

COPIED = (
    "compose",
    "docs/runbooks/postgres-connection-budget.md",
    "server/api/sbam_api/core/settings.py",
    "server/api/sbam_api/core/health.py",
    "server/api/sbam_api/core/build_metrics.py",
    "server/workers/sbam_workers/settings.py",
)


def run(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, str(SCRIPT), "--repo", str(repo)],
        capture_output=True,
        text=True,
        check=False,
    )


def tree(tmp_path: Path) -> Path:
    for rel in COPIED:
        src, dst = REPO / rel, tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("secrets", "*.env"))
        else:
            shutil.copy(src, dst)
    return tmp_path


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{old!r} not in {path.name}"
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_real_tree_is_within_budget_and_prints_the_table() -> None:
    result = run(REPO)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "legacy (default)" in result.stdout and "usable" in result.stdout
    assert "pg-budget: ok" in result.stdout


def test_copy_of_the_real_tree_passes(tmp_path: Path) -> None:
    assert run(tree(tmp_path)).returncode == 0


def test_low_max_connections_fails_and_names_the_scenario(tmp_path: Path) -> None:
    root = tree(tmp_path)
    for name in ("compose.yaml", "compose.deploy.yaml"):
        edit(root / "compose" / name, "max_connections=320", "max_connections=100")
    result = run(root)
    assert result.returncode == 1
    assert "scenario A legacy (default)" in result.stdout and "usable" in result.stdout


def test_bigger_api_pool_fails(tmp_path: Path) -> None:
    root = tree(tmp_path)
    edit(
        root / "compose/compose.yaml",
        "${DATABASE_POOL_SIZE:-10}",
        "${DATABASE_POOL_SIZE:-100}",
    )
    result = run(root)
    assert result.returncode == 1
    assert "worst case" in result.stdout


def test_worker_pool_setting_in_code_is_read(tmp_path: Path) -> None:
    root = tree(tmp_path)
    settings = root / "server/workers/sbam_workers/settings.py"
    real = run(root)
    assert real.returncode == 0, real.stdout
    assert "workers 6 x 15" in real.stdout  # shipped defaults: pool 5 + overflow 10
    edit(
        settings,
        "database_pool_size: int = Field(default=5, ge=1, le=64)",
        "database_pool_size: int = Field(default=4, ge=1, le=64)",
    )
    edit(
        settings,
        "database_max_overflow: int = Field(default=10, ge=0, le=64)",
        "database_max_overflow: int = Field(default=2, ge=0, le=64)",
    )
    result = run(root)
    assert result.returncode == 0, result.stdout
    assert "workers 6 x 6" in result.stdout


def test_readiness_engine_pool_comes_from_the_probe_helper(tmp_path: Path) -> None:
    """health.py spreads `**_probe_pool(...)` into make_engine; the old regex saw no `pool_size`
    in the call text and modelled SQLAlchemy's 5 + 10 (15) instead of the real 1 + 0."""
    root = tree(tmp_path)
    real = run(root)
    assert real.returncode == 0, real.stdout
    assert "API 1 x (30 + health 1 + gauge 1)" in real.stdout
    assert "health 15" not in real.stdout
    edit(
        root / "server/api/sbam_api/core/health.py",
        '{"pool_size": 1, "max_overflow": 0,',
        '{"pool_size": 3, "max_overflow": 2,',
    )
    result = run(root)
    assert result.returncode == 0, result.stdout
    assert "API 1 x (30 + health 5 + gauge 1)" in result.stdout


def test_gauge_engine_pool_is_read_from_its_call(tmp_path: Path) -> None:
    root = tree(tmp_path)
    edit(
        root / "server/api/sbam_api/core/build_metrics.py",
        "pool_size=1, max_overflow=0",
        "pool_size=2, max_overflow=1",
    )
    result = run(root)
    assert result.returncode == 0, result.stdout
    assert "API 1 x (30 + health 1 + gauge 3)" in result.stdout


def test_engine_without_pool_arguments_is_modelled_as_the_sqlalchemy_default(
    tmp_path: Path,
) -> None:
    root = tree(tmp_path)
    edit(
        root / "server/api/sbam_api/core/health.py",
        "        **_probe_pool(settings.database_url),\n",
        "",
    )
    result = run(root)
    assert result.returncode == 0, result.stdout
    assert "API 1 x (30 + health 15 + gauge 1)" in result.stdout


def test_unresolvable_or_non_literal_pool_arguments_exit_2(tmp_path: Path) -> None:
    """Guessing a pool the checker cannot read would hide the real worst case."""
    health = "server/api/sbam_api/core/health.py"
    missing = tree(tmp_path / "missing")
    edit(missing / health, "def _probe_pool(", "def _renamed_probe_pool(")
    result = run(missing)
    assert result.returncode == 2
    assert "cannot resolve **_probe_pool" in result.stderr
    computed = tree(tmp_path / "computed")
    edit(computed / health, '{"pool_size": 1,', '{"pool_size": CHECK_POOL,')
    result = run(computed)
    assert result.returncode == 2
    assert "pool_size is not an integer literal" in result.stderr


def test_role_limit_below_demand_fails(tmp_path: Path) -> None:
    root = tree(tmp_path)
    edit(root / "compose/postgres/roles.sh", "sbam_app=140", "sbam_app=100")
    result = run(root)
    assert result.returncode == 1
    assert "sbam_app demand" in result.stdout


def test_temporal_role_is_left_uncapped_until_measured(tmp_path: Path) -> None:
    """A cap of 45 broke CI ("too many connections for role temporal"); re-adding one must fail."""
    root = tree(tmp_path)
    assert (
        "temporal="
        not in (root / "compose/postgres/roles.sh")
        .read_text()
        .split("ROLE_CONNECTION_LIMITS=")[1]
        .split("\n")[0]
    )
    ok = run(root)
    assert ok.returncode == 0, ok.stdout
    assert "Uncapped on purpose: temporal" in ok.stdout
    edit(root / "compose/postgres/roles.sh", "sbam=5 ", "sbam=5 temporal=45 ")
    capped = run(root)
    assert capped.returncode == 1
    assert "role temporal: has a limit of 45" in capped.stdout


def test_deploy_overlay_without_the_flags_fails(tmp_path: Path) -> None:
    root = tree(tmp_path)
    edit(root / "compose/compose.deploy.yaml", "      - max_connections=320\n", "")
    result = run(root)
    assert result.returncode == 1
    assert "compose.deploy.yaml" in result.stdout


def test_unparsable_source_exits_2(tmp_path: Path) -> None:
    root = tree(tmp_path)
    edit(
        root / "docs/runbooks/postgres-connection-budget.md",
        "<!-- pg-budget:inputs -->",
        "",
    )
    result = run(root)
    assert result.returncode == 2
    assert "cannot determine" in result.stderr
