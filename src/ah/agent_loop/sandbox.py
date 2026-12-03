"""OpenAI Agents SDK Sandbox Agents 集成层（工作区 / Shell / Skills / Memory）。

定位：
- 轻量 RCA、告警摘要与常规回归继续使用普通 ``Agent``（``run_config=None``，零额外开销）。
- 需要「读契约 → 延迟加载 Skills → ``apply_patch`` 改文件 → ``exec_command`` 跑验证 →
  沉淀项目长期记忆 ``memories/MEMORY.md``」的重度测试闭环，使用本模块构造
  ``SandboxAgent`` + ``RunConfig(sandbox=SandboxRunConfig(...))``。

安全红线：
1. ``Manifest`` 仅注入白名单非敏感环境变量，绝不把宿主机 ``.env`` 或 API Key 挂进沙箱。
2. 沙箱内写操作默认面向 ``drafts/``，并继续受 ``secret_input_guardrail``、
   ``assertion_preservation_guardrail`` 与 ``anti_hallucination_case_guardrail`` 约束。
3. 支持 ``DeterministicMockModel`` + ``UnixLocalSandboxClient`` 在 ``LLMOFF=1`` 下零网络测试。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Optional

from agents import AgentOutputSchema, Model, RunConfig
from agents.sandbox import (
    LocalSnapshotSpec,
    Manifest,
    SandboxAgent,
    SandboxPathGrant,
    SandboxRunConfig,
)
from agents.sandbox.capabilities import (
    Compaction,
    Filesystem,
    LocalDirLazySkillSource,
    Memory,
    Shell,
    Skills,
)
from agents.sandbox.entries import LocalDir, LocalFile
from agents.sandbox.manifest import EnvEntry, Environment
from agents.sandbox.sandboxes.unix_local import UnixLocalSandboxClient

from ah.harness.tools import HarnessToolContext

from .guardrails import (
    anti_hallucination_case_guardrail,
    assertion_preservation_guardrail,
    secret_input_guardrail,
)
from .schemas import AuthorProposal, HealProposal

SandboxBackend = Literal["local", "docker"]

#: 沙箱允许继承/注入的非敏感环境变量白名单（绝不泄露密钥或生产令牌）。
DEFAULT_SANDBOX_ENV: dict[str, str] = {
    "LLMOFF": "1",
    "AH_RUN_LIVE": "0",
    "AH_LOCAL_OBS": "0",
    "AH_TRACE_ENABLED": "0",
}

_SENSITIVE_ENV_TOKENS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "AUTH")

_SANDBOX_AUTHOR_INSTRUCTIONS = (
    "You are a Sandbox API Test Authoring Agent working inside an isolated workspace. "
    "Inspect project/ and openapi (if mounted), consult lazy-loaded skills for exact YAML schema, "
    "draft new API test cases under drafts/ with apply_patch, and verify them using shell commands "
    "(e.g. pytest --strict-review or ah debug --stub). "
    "Every case MUST include at least one body/business assertion (never status_code only). "
    "Never modify production data/ files directly; write proposals to drafts/ and record doubts "
    "in modeling_notes."
)

_SANDBOX_HEAL_INSTRUCTIONS = (
    "You are a Sandbox API Test Self-Healing Agent working inside an isolated workspace. "
    "Inspect project/ and failure_bundle (if mounted), reproduce and verify fixes via shell "
    "commands in stub/offline mode (red-green proof), and save patch proposals under drafts/. "
    "NEVER delete or weaken existing business assertions (status/jsonpath/schema)."
)


def default_skills_dir() -> Optional[Path]:
    """自动定位仓库内置的 ``skills/auto-api-test-harness`` 目录（存在时返回）。"""
    repo_root = Path(__file__).resolve().parents[3]
    candidate = repo_root / "skills" / "auto-api-test-harness"
    return candidate if candidate.is_dir() else None


def _sanitize_env(extra_env: Optional[dict[str, str]] = None) -> dict[str, str]:
    """合并非敏感环境变量，主动剔除包含 KEY/TOKEN/SECRET/PASSWORD 等字样的键。"""
    env = dict(DEFAULT_SANDBOX_ENV)
    for k, v in (extra_env or {}).items():
        upper = str(k).upper()
        if any(tok in upper for tok in _SENSITIVE_ENV_TOKENS):
            continue
        env[str(k)] = str(v)
    return env


def build_project_manifest(
    project_dir: str | Path,
    *,
    openapi_path: Optional[str | Path] = None,
    failure_bundle_path: Optional[str | Path] = None,
    include_memory: bool = True,
    extra_env: Optional[dict[str, str]] = None,
) -> Manifest:
    """为目标 API 测试项目构造声明式沙箱工作区 ``Manifest``。"""
    proj = Path(project_dir).resolve()
    drafts = proj / "drafts"
    drafts.mkdir(parents=True, exist_ok=True)

    entries: dict[str, Any] = {
        "project": LocalDir(src=proj),
        "drafts": LocalDir(src=drafts),
    }
    grants: list[SandboxPathGrant] = [
        SandboxPathGrant(path=str(proj), read_only=False, description="target project workspace"),
    ]
    if include_memory:
        mem_dir = proj / "memories"
        mem_dir.mkdir(parents=True, exist_ok=True)
        entries["memories"] = LocalDir(src=mem_dir)

    if openapi_path is not None:
        spec_file = Path(openapi_path).resolve()
        if spec_file.is_file():
            entries["openapi.yaml"] = LocalFile(src=spec_file)
            grants.append(SandboxPathGrant(path=str(spec_file.parent), read_only=True))

    if failure_bundle_path is not None:
        bundle_file = Path(failure_bundle_path).resolve()
        if bundle_file.is_file():
            entries["failure_bundle.json"] = LocalFile(src=bundle_file)
            grants.append(SandboxPathGrant(path=str(bundle_file.parent), read_only=True))

    safe_env = _sanitize_env(extra_env)
    env_model = Environment(
        value={k: EnvEntry(value={"type": "str", "value": v}) for k, v in safe_env.items()}
    )
    return Manifest(entries=entries, environment=env_model, extra_path_grants=grants)


def build_sandbox_capabilities(
    *,
    skills_dir: Optional[str | Path] = None,
    enable_skills: bool = True,
    enable_memory: bool = True,
) -> list[Any]:
    """组合沙箱原生 Capabilities：Filesystem + Shell + Compaction + (Skills / Memory)。"""
    caps: list[Any] = [Filesystem(), Shell(), Compaction()]
    if enable_skills:
        resolved_skills = Path(skills_dir).resolve() if skills_dir else default_skills_dir()
        if resolved_skills is not None and resolved_skills.is_dir():
            caps.append(
                Skills(lazy_from=LocalDirLazySkillSource(source=LocalDir(src=resolved_skills)))
            )
    if enable_memory:
        caps.append(Memory())
    return caps


def build_sandbox_run_config(
    *,
    backend: SandboxBackend = "local",
    manifest: Optional[Manifest] = None,
    snapshot_dir: Optional[str | Path] = None,
    docker_image: str = "python:3.12-slim",
) -> RunConfig:
    """构造可零改动切换本地/Docker 后端的 ``RunConfig(sandbox=SandboxRunConfig(...))``。"""
    if backend == "local":
        client: Any = UnixLocalSandboxClient()
        options: Any = None
    elif backend == "docker":
        try:
            from agents.sandbox.sandboxes.docker import (  # type: ignore[import-not-found]
                DockerSandboxClient,
                DockerSandboxClientOptions,
            )

            client = DockerSandboxClient()
            options = DockerSandboxClientOptions(image=docker_image)
        except ImportError as exc:
            raise RuntimeError(
                "DockerSandboxClient requires the optional 'docker' package "
                "(pip install docker) and a running Docker daemon."
            ) from exc
    else:
        raise ValueError(f"unsupported sandbox backend: {backend!r} (expected 'local' or 'docker')")

    snapshot = (
        LocalSnapshotSpec(base_path=Path(snapshot_dir).resolve())
        if snapshot_dir is not None
        else None
    )
    sb_cfg = SandboxRunConfig(
        client=client,
        options=options,
        manifest=manifest,
        snapshot=snapshot,
    )
    return RunConfig(sandbox=sb_cfg)


def build_sandbox_author_agent(
    model: Model,
    *,
    manifest: Manifest,
    skills_dir: Optional[str | Path] = None,
    enable_skills: bool = True,
    enable_memory: bool = True,
) -> SandboxAgent[HarnessToolContext]:
    """构造具备工作区/Shell/Skills/Memory 能力的补测生成 SandboxAgent。"""
    return SandboxAgent[HarnessToolContext](
        name="SandboxAuthorAgent",
        handoff_description="在隔离沙箱中读取契约与 Skills、编写 YAML 草案并执行验证命令。",
        instructions=_SANDBOX_AUTHOR_INSTRUCTIONS,
        model=model,
        default_manifest=manifest,
        capabilities=build_sandbox_capabilities(
            skills_dir=skills_dir,
            enable_skills=enable_skills,
            enable_memory=enable_memory,
        ),
        output_type=AgentOutputSchema(AuthorProposal, strict_json_schema=False),
        input_guardrails=[secret_input_guardrail],
        output_guardrails=[anti_hallucination_case_guardrail],
    )


def build_sandbox_heal_agent(
    model: Model,
    *,
    manifest: Manifest,
    skills_dir: Optional[str | Path] = None,
    enable_skills: bool = True,
    enable_memory: bool = True,
) -> SandboxAgent[HarnessToolContext]:
    """构造具备工作区/Shell/Memory 与禁删断言护栏的自愈 SandboxAgent。"""
    return SandboxAgent[HarnessToolContext](
        name="SandboxHealAgent",
        handoff_description="在隔离沙箱中排查失败现场、用桩命令做红绿验证并输出 drafts/ 修复提案。",
        instructions=_SANDBOX_HEAL_INSTRUCTIONS,
        model=model,
        default_manifest=manifest,
        capabilities=build_sandbox_capabilities(
            skills_dir=skills_dir,
            enable_skills=enable_skills,
            enable_memory=enable_memory,
        ),
        output_type=AgentOutputSchema(HealProposal, strict_json_schema=False),
        input_guardrails=[secret_input_guardrail],
        output_guardrails=[assertion_preservation_guardrail],
    )
