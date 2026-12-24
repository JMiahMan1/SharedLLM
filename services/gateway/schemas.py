# services/gateway/schemas.py
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from services.common.rag_collections import canonical_collection


class ChatRequest(BaseModel):
    query: str
    voice_id: str | None = None
    device_id: str | None = None
    rag_user: str | None = None
    model: str | None = None
    stream: bool = False
    api_key: str | None = None
    client: str | None = "chat" # chat, voice, home_assistant
    source: str | None = None

class ChatResponse(BaseModel):
    status: Literal["SUCCESS", "FAILURE"]
    message: str
    intent: str | None = None
    confidence: float | None = None
    llm_bypassed: bool = False
    execution_result: dict[str, Any] | None = None

class SemanticRoute(BaseModel):
    name: str
    description: str
    examples: list[str]
    confidence_threshold: float = 0.85

class IntentClassificationResponse(BaseModel):
    intent: str
    confidence: float
    llm_bypassed: bool
    route_name: str | None = None

class ResolvedCredentials(BaseModel):
    user: str
    #: Numeric Identity PK of the person this identity is (None for the household
    #: and anonymous identities). Mirrors services/identity/schemas.py; needed for
    #: ownership checks (a Raven mission is owned by a real person) and it must
    #: survive a pydantic round-trip, or the numeric id resolves back to the bare
    #: username and the mission is refused as "not one".
    id: int | None = None
    #: Account boundary: "family" (default) or "external" (outside person limited to allowed_apps).
    account_scope: str = "family"
    #: App identifiers an external account may access (e.g. ["games"]).
    allowed_apps: list[str] = Field(default_factory=list)
    github_token: str | None = None
    gitlab_token: str | None = None
    git_token: str | None = None
    git_url: str | None = None
    git_user: str | None = None
    nextcloud_url: str | None = None
    nextcloud_user: str | None = None
    nextcloud_pass: str | None = None
    ha_url: str | None = None
    ha_token: str | None = None
    audiobookshelf_url: str | None = None
    audiobookshelf_user: str | None = None
    audiobookshelf_pass: str | None = None
    audiobookshelf_api_key: str | None = None
    openai_key: str | None = None
    api_key: str | None = None
    mass_url: str | None = None
    mass_token: str | None = None
    mass_server: str | None = None
    mass_user_id: str | None = None
    mass_error: str | None = None
    is_admin: bool = False
    #: A child or teen (Identity family_role): execution searches and screens web video strictly for them.
    is_minor: bool = False
    #: Branch patterns the workspace runtime must never push to (from identity).
    forbidden_branches: list[str] | None = None
    #: "voice" when the chat request's speaker was recognised by voice alone.
    identified_by: str | None = None
    #: "assistant" when voice or chat (Jarvis itself) acts for the person: execution then only controls
    #: the entities the hub exposes to voice (services/homehub/exposure.py). The app's own controls omit it.
    via: str | None = None
    #: The hub's ``assist_satellite.*`` entity a spoken request came from (execution satellite_timers.py).
    voice_satellite: str | None = None
    family_role: str | None = None
    #: Effective permission keys (Identity roles). None when the caller did not resolve them.
    permissions: list[str] | None = None
    github_url: str | None = None
    github_user: str | None = None
    gitlab_url: str | None = None
    gitlab_user: str | None = None
    mailcow_url: str | None = None
    mailcow_api_key: str | None = None
    mail_user: str | None = None
    mail_pass: str | None = None
    huggingface_token: str | None = None
    malwarebazaar_key: str | None = None
    book_metadata: dict = Field(default_factory=dict)
    skylight_url: str | None = None
    skylight_email: str | None = None
    skylight_pass: str | None = None
    skylight_enabled: bool = True
    preferred_tts_voice: str | None = None
    language: str | None = None
    persona: str | None = None
    reading_level: str | None = None
    calendar_settings: dict = Field(default_factory=dict)
    credential_sources: dict = Field(default_factory=dict)
    shared_credential_owner: str | None = None

    @field_validator(
        "github_token", "nextcloud_url", "nextcloud_user", "nextcloud_pass",
        "ha_url", "ha_token", "audiobookshelf_url", "audiobookshelf_user", "audiobookshelf_pass",
        "audiobookshelf_api_key", "openai_key", "mass_url", "mass_token", "git_url", "git_user", "family_role", "github_url", "github_user", "gitlab_url", "gitlab_user", "mailcow_url", "mailcow_api_key", "mail_user", "mail_pass", "huggingface_token", "malwarebazaar_key", "skylight_url", "skylight_email", "skylight_pass", "preferred_tts_voice", "shared_credential_owner", "language", mode="before"
    )
    @classmethod
    def coerce_empty_to_none(cls, v: Any) -> str | None:
        if isinstance(v, str) and not v.strip():
            return None
        return v

class OllamaPullRequest(BaseModel):
    model: str | None = None
    name: str | None = None
    stream: bool = False
    insecure: bool = False

class OllamaGenerateRequest(BaseModel):
    model: str
    prompt: str
    stream: bool = False
    system: str | None = None
    template: str | None = None
    context: list[int] | None = None
    options: dict[str, Any] | None = None

class StorageListRequest(BaseModel):
    path: str = "/"
    recursive: bool = False

class StorageIndexRequest(BaseModel):
    """Ask the storage service to crawl a provider and sync it into RAG.

    ``provider_kind`` selects which :class:`~services.storage.models.ProviderKind`
    the storage service builds. Each kind lands in its own RAG collection
    (``<kind>_files``), so a Calibre library and a Nextcloud tree never mix.

    ``library_path`` is Calibre-only: it is the library root inside the user's
    Nextcloud account, and it has no default. A guessed path would silently
    index the wrong shelf, so an unset value is a refusal rather than a default.
    When omitted it is read from the ``calibre_library_path`` global setting.
    """
    provider_kind: Literal["nextcloud", "calibre"] = "nextcloud"
    path: str = "/"
    recursive: bool = True
    force: bool = False
    library_path: str | None = None

class StorageStatusRequest(BaseModel):
    """
    Checks the current indexing status and file counts from the storage/RAG backend.
    Requires no parameters.
    """
    pass

class WorkspaceFileReadRequest(BaseModel):
    path: str
    offset_lines: int = 0
    limit_lines: int = 300
    summary_only: bool = False

class WorkspaceFileWriteRequest(BaseModel):
    path: str
    content: str

class PatchChunk(BaseModel):
    old_text: str = Field(..., alias="target_content", description="The exact text to find and replace")
    new_text: str = Field(..., alias="replacement_content", description="The new text to replace it with")
    replace_all: bool = False

    model_config = {"populate_by_name": True}

class WorkspaceFilePatchRequest(BaseModel):
    path: str = Field(..., alias="file_path")
    chunks: list[PatchChunk] = Field(..., alias="patch")
    commit_after: bool = False
    commit_message: str | None = None

    model_config = {"populate_by_name": True}

class WorkspaceShellRequest(BaseModel):
    command: str

class WorkspaceSearchRequest(BaseModel):
    query: str
    path: str = "."
    include: str | None = None
    exclude: str | None = None
    glob: str | None = None
    max_results: int = 100

class WorkspaceListRequest(BaseModel):
    path: str = "."
    glob: str | None = None
    max_entries: int = 300

class GitOperationRequest(BaseModel):
    workspace_id: str | None = Field(None, description="Workspace ID (uses default if not specified)")
    action: Literal["status", "diff", "add", "commit", "pull", "push", "log", "fetch", "reset", "branch", "checkout", "clean", "show", "init", "remote", "remote_add", "repo_create", "repo_clone", "gh_noop"]
    path: str | None = "."
    message: str | None = None
    branch: str | None = "microservices"
    log_count: int | None = 10
    remote_name: str | None = None
    repo_url: str | None = None
    repo_name: str | None = None
    private: bool = False
    description: str | None = None
    source_path: str | None = None

class ControlPlaneRequest(BaseModel):
    service_name: str
    action: Literal["restart", "status"]

class SystemLearningRequest(BaseModel):
    key: str
    content: str
    category: str = "general"

class AnnouncementRequest(BaseModel):
    entity_id: str | None = None
    device_name: str | None = None
    person: str | None = None
    entity_ids: list[str] | None = None
    rooms: list[str] | None = None
    group_id: str | None = None
    everywhere: bool = False
    message: str
    volume: float | None = 0.6
    tts_engine: Literal["kokoro", "piper"] | None = "kokoro"
    storybook: bool = False
    save_path: str | None = None

class HAServiceRequest(BaseModel):
    domain: str
    service: str
    entity_id: str
    service_data: dict[str, Any] | None = {}
    origin: dict[str, Any] | None = None
    source_device: str | None = None

class WorkspaceBootstrapRequest(BaseModel):
    workspace_id: str | None = None
    local_path: str | None = None
    repo_url: str | None = None
    branch: str | None = None
    create_if_missing: bool = True

class ContextSearchRequest(BaseModel):
    """Search RAG collections for context when initial retrieval is insufficient.

    Only use this when the context already in the system prompt does not answer
    the question.

    ``collection_name`` is required rather than defaulted. It used to default to
    ``system_capabilities``, which meant a search that forgot to name its
    collection quietly searched the CLI toolchain inventory and reported "no
    relevant context found" -- while the passages that did answer the question
    sat unread in the same system prompt. A wrong answer that looks like a
    negative result is worse than a refused call, so an omitted collection is
    now a validation error naming the field.
    """
    query: str = Field(..., description="Natural language search query")
    collection_name: str = Field(
        ...,
        description=(
            "Target collection, required. One of: calibre_files, "
            "nextcloud_files, home_devices, system_learnings, "
            "system_capabilities, user_facts, conversation_memory, "
            "mission_history, network_topology, telemetry_alerts (use "
            "calibre_files for the user's book library, books, authors, "
            "sermons or commentaries)."
        ),
    )
    k: int = Field(5, description="Number of results to return")
    tags: list[str] | None = Field(
        None,
        description=(
            "Optional topics to keep to, e.g. [\"fasting\"]: only books tagged with "
            "one in Calibre (\"fasting\" or \"jarvis:fasting\") or files kept under a "
            "Resources/<Topic>/ folder. Use for questions about a topic the family "
            "keeps resources on (fasting, prayer, Bible study, health)."
        ),
    )

    @field_validator("collection_name")
    @classmethod
    def _current_collection_name(cls, value: str) -> str:
        """An old collection name in a lesson or prompt (``ha_entities``) means its current one."""
        return canonical_collection(value) or value

class HAConfigRequest(BaseModel):
    """Inspect Home Assistant integration configurations via WebSocket API."""
    action: str = Field("list_integrations", description="Action: list_integrations, get_integration, get_entities, get_config")
    domain: str | None = Field(None, description="Integration domain (e.g. 'ollama', 'webostv')")
    entity_domain: str | None = Field(None, description="Entity domain filter (e.g. 'light', 'media_player')")
    keyword: str | None = Field(None, description="Search keyword to filter results")
