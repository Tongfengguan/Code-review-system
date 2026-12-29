"""后端运行时依赖（Ruff）与统一配置读取（Settings -> SandboxRuntimeConfig）测试。

覆盖范围：
1. Settings 默认值、环境变量覆盖、.env 文件覆盖及优先级（env > .env > default）；
2. .env.example 与 Settings 字段对齐校验（含 SANDBOX_IMAGE 统一命名）；
3. 错误配置显式抛 ValidationError（空白镜像名、非法并发/超时、指向文件的运行目录、畸形 CORS JSON）；
4. Settings -> SandboxRuntimeConfig -> sandbox_runner 统一配置生效（不直读 os.getenv）；
5. Ruff 列入正常运行依赖，缺失/异常/超时/损坏输出时显式失败且应用启动期快速失败。
"""

from __future__ import annotations

import asyncio
import tempfile
import tomllib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from alembic.config import Config as AlembicConfig
from fastapi import HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pwdlib.hashers.bcrypt import BcryptHasher
from pydantic import ValidationError
from pydantic_settings import SettingsError

from app.core.config import (
    BACKEND_DIR,
    INSECURE_DEFAULT_JWT_SECRET,
    INSECURE_DEFAULT_POSTGRES_PASSWORD,
    REPO_ROOT,
    Settings,
)
from app.core.security import (
    decode_access_token,
    ensure_runtime_jwt_security,
    verify_and_update_password,
)
from app.main import create_app
from app.scripts.seed_db import ensure_demo_seed_allowed
from review_engine import sandbox_runner
from review_engine.sandbox_runner import (
    SandboxRuntimeConfig,
    _get_sandbox_semaphore,
    build_hardened_container_kwargs,
    close_docker_client,
    configure_sandbox,
    get_runtime_dir,
    get_sandbox_config,
)
from review_engine.static_analyzer import (
    RuffExecutionError,
    RuffUnavailableError,
    analyze_static,
    ensure_ruff_available,
)

_ISOLATED_ENV_KEYS = (
    "APP_ENV",
    "BACKEND_PORT",
    "CORS_ORIGINS",
    "ALLOW_DEMO_ACCOUNTS",
    "POSTGRES_PASSWORD",
    "DATABASE_URL",
    "JWT_SECRET",
    "JWT_ALGORITHM",
    "SANDBOX_IMAGE",
    "EDUCODE_SANDBOX_IMAGE",
    "SANDBOX_TIMEOUT_SEC",
    "SANDBOX_CONCURRENCY_LIMIT",
    "REVIEW_CONCURRENCY_LIMIT",
    "ORPHAN_CONTAINER_MAX_AGE_SEC",
    "ZOMBIE_REVIEW_TIMEOUT_SEC",
    "EDUCODE_RUNTIME_DIR",
    "EDUCODE_DISABLE_BG_TASKS",
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """清理测试涉及的环境变量，确保不依赖宿主机环境。"""
    for key in _ISOLATED_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def restore_sandbox_config() -> Iterator[None]:
    """在修改全局沙箱配置后自动还原，避免跨用例污染。"""
    original = get_sandbox_config()
    try:
        yield
    finally:
        configure_sandbox(original)


# ==============================================================================
# 1. Settings 默认值、环境变量覆盖、.env 覆盖与优先级
# ==============================================================================


def test_settings_defaults_without_env_file(clean_env: None) -> None:
    """无 .env 与环境变量时，Settings 返回全部预期默认值且 runtime_dir 跨平台回退。"""
    cfg = Settings(_env_file=None)

    assert cfg.SANDBOX_IMAGE == "educode-sandbox:alpine"
    assert cfg.SANDBOX_TIMEOUT_SEC == 5
    assert cfg.SANDBOX_CONCURRENCY_LIMIT == 4
    assert cfg.REVIEW_CONCURRENCY_LIMIT == 4
    assert cfg.ORPHAN_CONTAINER_MAX_AGE_SEC == 60
    assert cfg.ZOMBIE_REVIEW_TIMEOUT_SEC == 180
    assert cfg.EDUCODE_RUNTIME_DIR is None
    assert cfg.EDUCODE_DISABLE_BG_TASKS is False
    assert cfg.runtime_dir == (Path(tempfile.gettempdir()) / "educode_runtime").resolve()


def test_settings_env_vars_override_defaults(
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """进程环境变量可覆盖沙箱镜像、超时、并发上限、临时目录与后台巡检开关。"""
    custom_dir = tmp_path / "runtime_from_env"
    monkeypatch.setenv("SANDBOX_IMAGE", "custom-sandbox:v2")
    monkeypatch.setenv("SANDBOX_TIMEOUT_SEC", "12")
    monkeypatch.setenv("SANDBOX_CONCURRENCY_LIMIT", "7")
    monkeypatch.setenv("REVIEW_CONCURRENCY_LIMIT", "6")
    monkeypatch.setenv("EDUCODE_RUNTIME_DIR", str(custom_dir))
    monkeypatch.setenv("EDUCODE_DISABLE_BG_TASKS", "true")

    cfg = Settings(_env_file=None)

    assert cfg.SANDBOX_IMAGE == "custom-sandbox:v2"
    assert cfg.SANDBOX_TIMEOUT_SEC == 12
    assert cfg.SANDBOX_CONCURRENCY_LIMIT == 7
    assert cfg.REVIEW_CONCURRENCY_LIMIT == 6
    assert cfg.runtime_dir == custom_dir.resolve()
    assert cfg.EDUCODE_DISABLE_BG_TASKS is True


def test_settings_dotenv_override_and_env_precedence(
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """临时 .env 文件可覆盖默认值，且进程环境变量优先级高于 .env 文件。"""
    dotenv_runtime = tmp_path / "runtime_from_dotenv"
    env_file = tmp_path / ".env.test"
    env_file.write_text(
        "\n".join(
            [
                "SANDBOX_IMAGE=dotenv-sandbox:v1",
                "SANDBOX_TIMEOUT_SEC=9",
                "SANDBOX_CONCURRENCY_LIMIT=3",
                f"EDUCODE_RUNTIME_DIR={dotenv_runtime}",
                "EDUCODE_DISABLE_BG_TASKS=true",
            ]
        ),
        encoding="utf-8",
    )

    cfg_from_file = Settings(_env_file=env_file)
    assert cfg_from_file.SANDBOX_IMAGE == "dotenv-sandbox:v1"
    assert cfg_from_file.SANDBOX_TIMEOUT_SEC == 9
    assert cfg_from_file.SANDBOX_CONCURRENCY_LIMIT == 3
    assert cfg_from_file.runtime_dir == dotenv_runtime.resolve()
    assert cfg_from_file.EDUCODE_DISABLE_BG_TASKS is True

    # 进程环境变量应覆盖 .env 中的同名项
    monkeypatch.setenv("SANDBOX_IMAGE", "env-wins-sandbox:v3")
    monkeypatch.setenv("SANDBOX_CONCURRENCY_LIMIT", "8")
    cfg_precedence = Settings(_env_file=env_file)
    assert cfg_precedence.SANDBOX_IMAGE == "env-wins-sandbox:v3"
    assert cfg_precedence.SANDBOX_CONCURRENCY_LIMIT == 8
    assert cfg_precedence.SANDBOX_TIMEOUT_SEC == 9
    assert cfg_precedence.runtime_dir == dotenv_runtime.resolve()


def test_env_example_keys_aligned_with_settings() -> None:
    """.env.example 中的全部配置键均在 Settings 中声明，且不使用旧名 EDUCODE_SANDBOX_IMAGE。"""
    env_example = REPO_ROOT / ".env.example"
    assert env_example.is_file()

    keys: set[str] = set()
    for raw_line in env_example.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        if key:
            keys.add(key)

    assert "SANDBOX_IMAGE" in keys
    assert "EDUCODE_SANDBOX_IMAGE" not in keys
    missing = keys - set(Settings.model_fields.keys())
    assert missing == set(), f".env.example 存在未在 Settings 声明的配置键: {missing}"


# ==============================================================================
# 2. 错误配置可见失败校验
# ==============================================================================


@pytest.mark.parametrize(
    ("env_key", "bad_value"),
    [
        ("SANDBOX_IMAGE", "   "),
        ("SANDBOX_TIMEOUT_SEC", "0"),
        ("SANDBOX_TIMEOUT_SEC", "-5"),
        ("SANDBOX_TIMEOUT_SEC", "not-an-int"),
        ("SANDBOX_CONCURRENCY_LIMIT", "0"),
        ("SANDBOX_CONCURRENCY_LIMIT", "-2"),
        ("SANDBOX_CONCURRENCY_LIMIT", "abc"),
        ("REVIEW_CONCURRENCY_LIMIT", "0"),
        ("ORPHAN_CONTAINER_MAX_AGE_SEC", "0"),
        ("ZOMBIE_REVIEW_TIMEOUT_SEC", "0"),
        ("BACKEND_PORT", "70000"),
        ("CORS_ORIGINS", "[invalid-json"),
    ],
)
def test_invalid_settings_raise_visible_validation_error(
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
    env_key: str,
    bad_value: str,
) -> None:
    """非法配置必须触发可见的 ValidationError / SettingsError，禁止静默吞错。"""
    monkeypatch.setenv(env_key, bad_value)
    with pytest.raises((ValidationError, SettingsError)):
        Settings(_env_file=None)


def test_runtime_dir_pointing_to_regular_file_raises_validation_error(
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """EDUCODE_RUNTIME_DIR 指向已存在的普通文件时必须抛出 ValidationError。"""
    regular_file = tmp_path / "not_a_dir.txt"
    regular_file.write_text("occupied", encoding="utf-8")
    monkeypatch.setenv("EDUCODE_RUNTIME_DIR", str(regular_file))

    with pytest.raises(ValidationError, match="非目录路径"):
        Settings(_env_file=None)


# ==============================================================================
# 3. Settings -> sandbox_runner 统一消费校验（不直读 os.getenv）
# ==============================================================================


@pytest.mark.asyncio
async def test_sandbox_runner_consumes_settings_not_direct_os_getenv(
    clean_env: None,
    restore_sandbox_config: None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """sandbox_runner 统一消费 Settings 注入配置，忽略零散 os.getenv 与旧变量名。"""
    # 即使宿主机环境变量存在旧变量名 EDUCODE_SANDBOX_IMAGE，也不应影响 sandbox_runner
    monkeypatch.setenv("EDUCODE_SANDBOX_IMAGE", "legacy-should-be-ignored:latest")

    custom_runtime = tmp_path / "unified_runtime"
    env_file = tmp_path / ".env.unified"
    env_file.write_text(
        "\n".join(
            [
                "SANDBOX_IMAGE=unified-sandbox:2026",
                "SANDBOX_TIMEOUT_SEC=8",
                "SANDBOX_CONCURRENCY_LIMIT=2",
                f"EDUCODE_RUNTIME_DIR={custom_runtime}",
            ]
        ),
        encoding="utf-8",
    )

    loaded = Settings(_env_file=env_file)
    configure_sandbox(loaded.to_sandbox_config())

    assert get_runtime_dir() == custom_runtime.resolve()
    kwargs = build_hardened_container_kwargs(
        command=["python3", "-V"],
        volumes={},
        language="python",
        run_id="cfgtest",
    )
    assert kwargs["image"] == "unified-sandbox:2026"
    sem = _get_sandbox_semaphore()
    assert sem._value == 2

    # 显式传入另一个 SandboxRuntimeConfig 时按调用级配置覆盖而不受 os.getenv 干扰
    override_dir = tmp_path / "override_runtime"
    override_cfg = SandboxRuntimeConfig(
        image="override-sandbox:v9",
        timeout_sec=11,
        concurrency_limit=5,
        runtime_dir=override_dir,
    )
    assert get_runtime_dir(override_cfg) == override_dir.resolve()
    override_kwargs = build_hardened_container_kwargs(
        command=["python3", "-V"],
        volumes={},
        language="python",
        run_id="cfgtest2",
        sandbox_config=override_cfg,
    )
    assert override_kwargs["image"] == "override-sandbox:v9"
    assert _get_sandbox_semaphore(override_cfg.concurrency_limit)._value == 5


# ==============================================================================
# 4. Ruff 运行时依赖声明与非静默失败校验
# ==============================================================================


def test_ruff_is_declared_in_runtime_dependencies() -> None:
    """pyproject.toml 必须将 ruff 列入 [project].dependencies（正常运行依赖）。"""
    pyproject_path = BACKEND_DIR / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    runtime_deps: list[str] = data["project"]["dependencies"]
    assert any(dep.lower().startswith("ruff") for dep in runtime_deps)


def test_ensure_ruff_available_succeeds_and_fails_loudly_when_missing() -> None:
    """ensure_ruff_available 正常环境通过，缺少 ruff 模块时抛出 RuffUnavailableError。"""
    ensure_ruff_available()

    with (
        patch("review_engine.static_analyzer.importlib.util.find_spec", return_value=None),
        pytest.raises(RuffUnavailableError, match="ruff"),
    ):
        ensure_ruff_available()


@pytest.mark.asyncio
async def test_analyze_static_fails_loudly_when_ruff_missing_or_broken() -> None:
    """Ruff 不可用、退出异常、超时或输出畸形 JSON 时必须显式抛错，严禁静默返回无问题。"""
    sample_code = "def add(a: int, b: int) -> int:\n    return a + b\n"

    # 1) 启动进程 OSError（可执行文件缺失）
    with (
        patch(
            "review_engine.static_analyzer.asyncio.create_subprocess_exec",
            side_effect=FileNotFoundError("ruff not found"),
        ),
        pytest.raises(RuffUnavailableError),
    ):
        await analyze_static(sample_code, language="python")

    # 2) python -m ruff 返回 No module named ruff（旧实现会误当 stdout="" 返回 []）
    missing_proc = MagicMock()
    missing_proc.returncode = 1
    missing_proc.communicate = AsyncMock(
        return_value=(b"", b"C:\\Python311\\python.exe: No module named ruff\n")
    )
    with (
        patch(
            "review_engine.static_analyzer.asyncio.create_subprocess_exec",
            return_value=missing_proc,
        ),
        pytest.raises(RuffUnavailableError, match="ruff"),
    ):
        await analyze_static(sample_code, language="python")

    # 3) Ruff 内部错误退出码 2
    crash_proc = MagicMock()
    crash_proc.returncode = 2
    crash_proc.communicate = AsyncMock(return_value=(b"", b"error: unexpected argument"))
    with (
        patch(
            "review_engine.static_analyzer.asyncio.create_subprocess_exec",
            return_value=crash_proc,
        ),
        pytest.raises(RuffExecutionError, match="exit=2"),
    ):
        await analyze_static(sample_code, language="python")

    # 4) Ruff 输出非合法 JSON
    bad_json_proc = MagicMock()
    bad_json_proc.returncode = 0
    bad_json_proc.communicate = AsyncMock(return_value=(b"not-json", b""))
    with (
        patch(
            "review_engine.static_analyzer.asyncio.create_subprocess_exec",
            return_value=bad_json_proc,
        ),
        pytest.raises(RuffExecutionError, match="JSON"),
    ):
        await analyze_static(sample_code, language="python")

    # 5) Ruff 执行超时
    timeout_proc = MagicMock()
    timeout_proc.kill = MagicMock()
    timeout_proc.wait = AsyncMock(return_value=-9)

    async def _hang(*args: object, **kwargs: object) -> tuple[bytes, bytes]:
        await asyncio.sleep(5.0)
        return b"[]", b""

    timeout_proc.communicate = _hang
    with (
        patch(
            "review_engine.static_analyzer.asyncio.create_subprocess_exec",
            return_value=timeout_proc,
        ),
        pytest.raises(RuffExecutionError, match="时限"),
    ):
        await analyze_static(sample_code, language="python", timeout_sec=0.05)


@pytest.mark.asyncio
async def test_app_lifespan_fails_fast_when_ruff_missing() -> None:
    """FastAPI 应用启动阶段缺少 Ruff 时必须立即失败，不带病启动。"""
    app = create_app(enable_background_tasks=False)
    with (
        patch(
            "app.main.ensure_ruff_available",
            side_effect=RuffUnavailableError("missing ruff at startup"),
        ),
        pytest.raises(RuffUnavailableError, match="missing ruff at startup"),
    ):
        async with app.router.lifespan_context(app):
            pass


# ==============================================================================
# 5. 非 development 环境安全默认值拒绝、无秘密泄露报错、演示种子限制与端口绑定校验
# ==============================================================================


def test_non_dev_rejects_default_secrets_and_never_leaks_secret_values(
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非 development 环境拒绝默认 JWT 密钥、开发数据库密码和演示账号，且报错不含秘密。"""
    weak_jwt = "too_short_weak_jwt_secret_123"
    custom_pg_secret = "StrongPgPwd_2026_NotLeaked!"
    strong_jwt_secret = "S" * 40

    # 1) 全默认配置切至 production 立即失败，且不泄露默认密钥/密码
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ValidationError) as exc_all_defaults:
        Settings(_env_file=None)
    err_text = str(exc_all_defaults.value)
    assert "JWT_SECRET" in err_text
    assert "POSTGRES_PASSWORD" in err_text
    assert "DATABASE_URL" in err_text
    assert INSECURE_DEFAULT_JWT_SECRET not in err_text
    assert INSECURE_DEFAULT_POSTGRES_PASSWORD not in err_text

    # 2) 短弱 JWT 密钥被拒绝且明文不出现在错误信息中
    monkeypatch.setenv("JWT_SECRET", weak_jwt)
    monkeypatch.setenv("POSTGRES_PASSWORD", custom_pg_secret)
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql+asyncpg://educode:{custom_pg_secret}@127.0.0.1:5432/educode_db",
    )
    with pytest.raises(ValidationError) as exc_weak_jwt:
        Settings(_env_file=None)
    weak_err = str(exc_weak_jwt.value)
    assert "JWT_SECRET" in weak_err
    assert weak_jwt not in weak_err
    assert custom_pg_secret not in weak_err

    # 3) 启用 ALLOW_DEMO_ACCOUNTS=true 在 staging 环境被拒绝
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("JWT_SECRET", strong_jwt_secret)
    monkeypatch.setenv("ALLOW_DEMO_ACCOUNTS", "true")
    with pytest.raises(ValidationError, match="ALLOW_DEMO_ACCOUNTS"):
        Settings(_env_file=None)

    # 4) 正确配置所有生产安全项后通过，且 repr(cfg) 不打印任何敏感字段
    monkeypatch.setenv("ALLOW_DEMO_ACCOUNTS", "false")
    prod_cfg = Settings(_env_file=None)
    assert prod_cfg.is_development is False
    cfg_repr = repr(prod_cfg)
    assert strong_jwt_secret not in cfg_repr
    assert custom_pg_secret not in cfg_repr


def test_jwt_algorithm_none_and_runtime_security_guard(
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """禁止 JWT_ALGORITHM=none，且运行期 JWT 安全守卫在非 development 弱配置下快速失败。"""
    monkeypatch.setenv("JWT_ALGORITHM", "none")
    with pytest.raises(ValidationError, match="JWT_ALGORITHM"):
        Settings(_env_file=None)

    monkeypatch.delenv("JWT_ALGORITHM", raising=False)
    fake_prod_settings = Settings(_env_file=None)
    object.__setattr__(fake_prod_settings, "APP_ENV", "production")
    with (
        patch("app.core.security.settings", fake_prod_settings),
        pytest.raises(RuntimeError) as exc_runtime,
    ):
        ensure_runtime_jwt_security()
    assert INSECURE_DEFAULT_JWT_SECRET not in str(exc_runtime.value)
    assert INSECURE_DEFAULT_POSTGRES_PASSWORD not in str(exc_runtime.value)


@pytest.mark.asyncio
async def test_app_lifespan_fails_fast_on_insecure_non_dev_settings(clean_env: None) -> None:
    """应用启动阶段若检测到非 development 缺少安全配置，必须立即启动失败且不泄露秘密。"""
    fake_prod_settings = Settings(_env_file=None)
    object.__setattr__(fake_prod_settings, "APP_ENV", "production")
    app = create_app(enable_background_tasks=False)
    with (
        patch("app.main.settings", fake_prod_settings),
        pytest.raises(ValueError) as exc_startup,
    ):
        async with app.router.lifespan_context(app):
            pass
    startup_msg = str(exc_startup.value)
    assert "JWT_SECRET" in startup_msg
    assert INSECURE_DEFAULT_JWT_SECRET not in startup_msg
    assert INSECURE_DEFAULT_POSTGRES_PASSWORD not in startup_msg


def test_demo_seed_only_allowed_in_development(
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """演示账号仅在 development 且未显式设 ALLOW_DEMO_ACCOUNTS=false 时启用。"""
    dev_default = Settings(_env_file=None)
    assert dev_default.demo_accounts_enabled is True
    ensure_demo_seed_allowed(app_env="development")

    monkeypatch.setenv("ALLOW_DEMO_ACCOUNTS", "false")
    dev_disabled = Settings(_env_file=None)
    assert dev_disabled.demo_accounts_enabled is False
    with pytest.raises(RuntimeError, match="ALLOW_DEMO_ACCOUNTS=false"):
        ensure_demo_seed_allowed(app_env="development", allow_demo_accounts=False)

    for non_dev in ("production", "staging", "test", ""):
        with pytest.raises(RuntimeError, match="APP_ENV=development"):
            ensure_demo_seed_allowed(app_env=non_dev)


def test_docker_compose_postgres_binds_loopback_only() -> None:
    """docker-compose.yml 默认 PostgreSQL 端口必须仅绑定 127.0.0.1，避免对局域网开放。"""
    compose_path = REPO_ROOT / "docker-compose.yml"
    assert compose_path.is_file()
    content = compose_path.read_text(encoding="utf-8")
    assert '"127.0.0.1:${POSTGRES_PORT:-5432}:5432"' in content
    assert '"${POSTGRES_PORT:-5432}:5432"' not in content


# ==============================================================================
# 6. Context7 代码审查专项回归：NoDecode CORS、代理隔离、Alembic 转义、JWT/pwdlib、CORS 策略
# ==============================================================================


def test_settings_cors_origins_supports_comma_separated_and_empty_env(
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CORS_ORIGINS 标注 NoDecode 后可正常解析逗号分隔字符串、空字符串与 JSON 数组。"""
    monkeypatch.setenv("CORS_ORIGINS", "http://a.example.com, http://b.example.com ")
    cfg_csv = Settings(_env_file=None)
    assert cfg_csv.CORS_ORIGINS == ["http://a.example.com", "http://b.example.com"]

    monkeypatch.setenv("CORS_ORIGINS", "")
    cfg_empty = Settings(_env_file=None)
    assert cfg_empty.CORS_ORIGINS == []

    monkeypatch.setenv("CORS_ORIGINS", '["http://c.example.com"]')
    cfg_json = Settings(_env_file=None)
    assert cfg_json.CORS_ORIGINS == ["http://c.example.com"]


@pytest.mark.asyncio
async def test_sandbox_hardened_kwargs_disables_config_proxy_and_closes_client() -> None:
    """沙箱容器强制 use_config_proxy=False 防宿主机代理凭据注入，且支持优雅关闭 Docker 客户端。"""
    kwargs = build_hardened_container_kwargs(
        command=["python3", "-V"],
        volumes={},
        language="python",
        run_id="proxy-isolation",
    )
    assert kwargs["environment"] == {}
    assert kwargs["use_config_proxy"] is False

    fake_client = MagicMock()
    prev_client = sandbox_runner._DOCKER_CLIENT
    sandbox_runner._DOCKER_CLIENT = fake_client
    try:
        await close_docker_client()
        fake_client.close.assert_called_once()
        assert sandbox_runner._DOCKER_CLIENT is None
    finally:
        sandbox_runner._DOCKER_CLIENT = prev_client


def test_alembic_url_percent_escaping_preserves_encoded_password() -> None:
    """Alembic ConfigParser 对 '%' 做插值转义后可无损还原含 URL 编码密码的连接串。"""
    encoded_url = "postgresql+asyncpg://educode:P%40ssw%25rd@127.0.0.1:5432/educode_db"
    cfg = AlembicConfig()
    cfg.set_main_option("sqlalchemy.url", encoded_url.replace("%", "%%"))
    assert cfg.get_main_option("sqlalchemy.url") == encoded_url


def test_jwt_decode_requires_exp_sub_iat_claims() -> None:
    """JWT 解码强制校验 exp / sub / iat 声明存在，拒绝缺少 exp 或 iat 的非标准令牌。"""
    now = datetime.now(UTC)
    secret = "replace_with_at_least_32_bytes_random_secret_key"
    token_without_exp = jwt.encode(
        {
            "sub": "00000000-0000-0000-0000-000000000001",
            "role": "student",
            "iat": int(now.timestamp()),
        },
        secret,
        algorithm="HS256",
    )
    token_without_iat = jwt.encode(
        {
            "sub": "00000000-0000-0000-0000-000000000001",
            "role": "student",
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        secret,
        algorithm="HS256",
    )

    with pytest.raises(HTTPException) as exc_no_exp:
        decode_access_token(token_without_exp)
    assert exc_no_exp.value.status_code == 401

    with pytest.raises(HTTPException) as exc_no_iat:
        decode_access_token(token_without_iat)
    assert exc_no_iat.value.status_code == 401


def test_password_hasher_supports_bcrypt_verification_and_argon2_upgrade() -> None:
    """pwdlib 支持校验旧 Bcrypt 哈希并返回升级后的 Argon2 新哈希。"""
    bcrypt_hash = BcryptHasher().hash("LegacyPass123!")
    valid, upgraded = verify_and_update_password("LegacyPass123!", bcrypt_hash)
    assert valid is True
    assert upgraded is not None
    assert upgraded.startswith("$argon2")

    bad_valid, bad_upgraded = verify_and_update_password("WrongPass!", bcrypt_hash)
    assert bad_valid is False
    assert bad_upgraded is None


def test_cors_middleware_disables_credentials_for_bearer_api() -> None:
    """Bearer 鉴权网关应关闭 allow_credentials，避免与通配 CORS 配置冲突。"""
    app = create_app(enable_background_tasks=False)
    cors_mw = next(mw for mw in app.user_middleware if mw.cls is CORSMiddleware)
    assert cors_mw.kwargs.get("allow_credentials") is False
