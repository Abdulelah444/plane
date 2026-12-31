# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.conf import settings
from django.db import models

from .base import BaseModel


class UserAIProvider(BaseModel):
    """An AI provider endpoint configured by a single user.

    Keys are encrypted with the instance secret before they reach the database
    and are never serialized back to the client.
    """

    KIND_OPENAI_COMPATIBLE = "openai-compatible"
    KIND_OPENROUTER = "openrouter"
    KIND_LOCAL = "local"

    KIND_CHOICES = (
        (KIND_OPENAI_COMPATIBLE, "OpenAI compatible"),
        (KIND_OPENROUTER, "OpenRouter"),
        (KIND_LOCAL, "Local"),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ai_providers",
    )
    # Reserved for team-wide defaults; the UI does not set this yet.
    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="ai_providers",
        null=True,
        blank=True,
    )
    label = models.CharField(max_length=255)
    kind = models.CharField(max_length=32, choices=KIND_CHOICES, default=KIND_OPENAI_COMPATIBLE)
    base_url = models.CharField(max_length=500, default="https://api.openai.com/v1")
    model = models.CharField(max_length=255)
    api_key_encrypted = models.TextField(blank=True)
    # Tasks this provider is pinned to, e.g. ["chat"]. Empty means "only when
    # it is the default".
    task_overrides = models.JSONField(default=list, blank=True)
    is_default = models.BooleanField(default=False)
    # Long tool results (descriptions, vault files) page to fit this cap.
    # Blank means "not chosen": the cap is derived from the model's context
    # window (see ``copilot_text.current_result_cap``). An explicit value wins.
    max_result_chars = models.PositiveIntegerField(null=True, blank=True)
    # Cap on completion length, in tokens. Blank means the provider's default:
    # the request is sent without ``max_tokens`` and whatever the provider picks
    # applies. Temperature is deliberately not configurable here — it is left to
    # the provider default unless a future requirement asks for it.
    max_tokens = models.PositiveIntegerField(null=True, blank=True)
    # The provider's context window, in tokens. Blank means "auto": the copilot
    # derives a budget from the model name, or falls back to a sensible default.
    # This is the ceiling the conversation-budgeting below protects.
    context_window = models.PositiveIntegerField(null=True, blank=True)
    # Where this provider's live "Thinking" text comes from. Blank/``auto``
    # detects it per turn (a native reasoning field, then inline tags in the
    # text, then a prompt for a plain-words note); ``native`` / ``inline`` /
    # ``fallback`` pin one, for a server whose reasoning arrives in a shape the
    # detection misses.
    reasoning_source = models.CharField(
        max_length=16,
        choices=(
            ("auto", "Auto-detect"),
            ("native", "Provider reasoning stream"),
            ("inline", "Tags inside the answer"),
            ("fallback", "Ask for a working note"),
        ),
        blank=True,
        default="",
    )

    class Meta:
        verbose_name = "User AI Provider"
        verbose_name_plural = "User AI Providers"
        db_table = "user_ai_providers"
        ordering = ("-is_default", "created_at")
        constraints = [
            # A soft-deleted row keeps its label, so the constraint is scoped to
            # live rows only: uniqueness would otherwise block re-adding a
            # provider under a name that was deleted before.
            models.UniqueConstraint(
                fields=["user", "label"],
                condition=models.Q(deleted_at__isnull=True),
                name="uniq_live_ai_provider_label_per_user",
            )
        ]

    def __str__(self) -> str:
        return f"{self.user_id} <{self.label}: {self.model}>"


class UserCopilotSettings(BaseModel):
    """A user's Copilot window-mode preference (per person, not per workspace).

    The mode and dock side are stored here so they follow the user between
    devices; the floating-window geometry (position and size) is device-local
    and lives in the browser, not here.
    """

    MODE_FLOATING = "floating"
    MODE_DOCKED = "docked"

    MODE_CHOICES = (
        (MODE_FLOATING, "Floating window"),
        (MODE_DOCKED, "Docked side panel"),
    )

    SIDE_LEFT = "left"
    SIDE_RIGHT = "right"

    SIDE_CHOICES = (
        (SIDE_LEFT, "Left"),
        (SIDE_RIGHT, "Right"),
    )

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_settings",
    )
    # floating | docked. Default docked on the right for a brand-new user.
    mode = models.CharField(max_length=16, choices=MODE_CHOICES, default=MODE_DOCKED)
    dock_side = models.CharField(max_length=8, choices=SIDE_CHOICES, default=SIDE_RIGHT)
    # Whether approval cards show before/after diffs by default. On by default;
    # a user who finds them noisy can collapse them to the plain summary.
    always_show_diffs = models.BooleanField(default=True)
    # Whether the copilot may store and read the user's personal memory (their
    # preferences, learned over conversations). On by default; a user can turn
    # it off to stop the copilot from remembering (and to hide the memory UI).
    memory_enabled = models.BooleanField(default=True)
    # Whether the inline AI surfaces (``/ai`` slash command, selection menu,
    # "Continue writing") are on for this user. Workspace admins can switch them
    # off for everyone; this is the per-person override, on by default.
    # Temporary flag: card 52 folds this into the one clear settings model.
    inline_edits_enabled = models.BooleanField(default=True)
    # The inline surfaces an answer renders in the chat: the app-native work-item
    # card + charts (rich results), the Sources list under each answer, and the
    # "Insert into page" / "Save as page" actions. Same shape for each surface:
    # `*_workspace_enabled` is the admin allow switch and `*_enabled` is the
    # person's own switch; all default ON. Temporary fields: card 52 folds them
    # into the unified settings model.
    # The "one click away" entry points (Ask-copilot headers, row menus, Power-K,
    # comment actions, create-form suggestions, launcher). Same two-switch shape;
    # all default ON. Temporary fields: card 52 folds them into the unified model.
    inline_entries_workspace_enabled = models.BooleanField(default=True)
    inline_entries_enabled = models.BooleanField(default=True)
    rich_results_workspace_enabled = models.BooleanField(default=True)
    rich_results_enabled = models.BooleanField(default=True)
    sources_workspace_enabled = models.BooleanField(default=True)
    sources_enabled = models.BooleanField(default=True)
    insert_into_page_workspace_enabled = models.BooleanField(default=True)
    insert_into_page_enabled = models.BooleanField(default=True)
    # The places inline AI writes for you, one pair of switches per place: the
    # comment composer, the new-work-item form, intake requests, and the chat
    # @-mentions / slash commands. All default ON, like every other surface.
    comments_workspace_enabled = models.BooleanField(default=True)
    comments_enabled = models.BooleanField(default=True)
    create_form_workspace_enabled = models.BooleanField(default=True)
    create_form_enabled = models.BooleanField(default=True)
    intake_workspace_enabled = models.BooleanField(default=True)
    intake_enabled = models.BooleanField(default=True)
    chat_slash_workspace_enabled = models.BooleanField(default=True)
    chat_slash_enabled = models.BooleanField(default=True)
    # Whether suggest-only proactive agents (the built-ins and the person's own
    # rules) are on for this user. On by default; a person can switch them off
    # for themselves, and an admin switches them off for the whole workspace.
    agents_enabled = models.BooleanField(default=True)
    # When a digest should be delivered, as ``HH:MM`` in the server's timezone,
    # or blank for "use the rule's own schedule". A person's own preference.
    digest_time = models.CharField(max_length=5, blank=True, default="")
    # Where a digest goes: the suggestion inbox, an in-app notification, or
    # email when the instance has it configured.
    DIGEST_INBOX = "inbox"
    DIGEST_NOTIFICATION = "notification"
    DIGEST_EMAIL = "email"
    DIGEST_CHOICES = (
        (DIGEST_INBOX, "Suggestion inbox"),
        (DIGEST_NOTIFICATION, "Notification"),
        (DIGEST_EMAIL, "Email"),
    )
    digest_delivery = models.CharField(max_length=16, choices=DIGEST_CHOICES, default=DIGEST_INBOX)
    # Whether the selection dropdown offers suggestions inferred from the
    # selection and its document. On by default; switching it off leaves the
    # free-text ask and the fixed "More" actions, and nothing is ever sent to
    # the model for a selection.
    selection_suggestions_enabled = models.BooleanField(default=True)
    # How a turn's live "Thinking" block is shown: open while it streams and
    # collapsed to "Thought for 12s" after, or hidden. A person who prefers to
    # watch the model think can pin it expanded; the default collapses.
    REASONING_COLLAPSED = "collapsed"
    REASONING_EXPANDED = "expanded"
    REASONING_HIDDEN = "hidden"
    REASONING_CHOICES = (
        (REASONING_COLLAPSED, "Collapse after it finishes"),
        (REASONING_EXPANDED, "Keep expanded"),
        (REASONING_HIDDEN, "Hidden"),
    )
    reasoning_display = models.CharField(max_length=16, choices=REASONING_CHOICES, default=REASONING_COLLAPSED)

    class Meta:
        verbose_name = "User Copilot Settings"
        verbose_name_plural = "User Copilot Settings"
        db_table = "user_copilot_settings"

    def __str__(self) -> str:
        return f"{self.user_id} <{self.mode} {self.dock_side}>"


class CopilotAuditLog(BaseModel):
    """An append-only record of every action the Copilot executed.

    Reads run immediately during a turn; writes run only after a person
    approves them. Both land here so a workspace can always answer "what did the
    Copilot do, and as whom". Nothing references this table for behaviour — it
    is a receipt, never a trigger — so a logging failure can never block a turn.
    """

    KIND_READ = "read"
    KIND_WRITE = "write"
    KIND_DESTRUCTIVE = "destructive"
    KIND_UNDO = "undo"
    KIND_REDO = "redo"
    KIND_CHOICES = (
        (KIND_READ, "Read"),
        (KIND_WRITE, "Write"),
        (KIND_DESTRUCTIVE, "Destructive"),
        (KIND_UNDO, "Undo"),
        (KIND_REDO, "Redo"),
    )

    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_audit_logs",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_audit_logs",
    )
    project = models.ForeignKey(
        "db.Project",
        on_delete=models.CASCADE,
        related_name="copilot_audit_logs",
        null=True,
        blank=True,
    )
    # The general tool (describe/list/get/search) or area tool that ran.
    tool = models.CharField(max_length=64)
    kind = models.CharField(max_length=16, choices=KIND_CHOICES, default=KIND_READ)
    # The model's tool-call id for this action, when it came from a proposal.
    # This is the idempotency key: a resume request that re-sends an already
    # executed action id is skipped instead of running the write twice.
    action_id = models.CharField(max_length=255, blank=True, default="")
    # The registry entity the action touched, when it maps to one.
    entity = models.CharField(max_length=64, blank=True, default="")
    entity_id = models.CharField(max_length=255, blank=True, default="")
    arguments = models.JSONField(default=dict, blank=True)
    result = models.JSONField(default=dict, blank=True, null=True)

    class Meta:
        verbose_name = "Copilot Audit Log"
        verbose_name_plural = "Copilot Audit Logs"
        db_table = "copilot_audit_logs"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["workspace", "-created_at"], name="copilot_audit_ws_created_idx"),
            models.Index(fields=["user", "-created_at"], name="copilot_audit_user_created_idx"),
        ]
        constraints = [
            # One executed action per (user, tool-call id): the resume endpoint
            # uses this to make a re-sent decision idempotent. Reads and actions
            # without a tool-call id carry an empty action_id and are excluded.
            models.UniqueConstraint(
                fields=["user", "action_id"],
                condition=models.Q(action_id__gt=""),
                name="uniq_copilot_audit_action_per_user",
            )
        ]

    def __str__(self) -> str:
        return f"{self.workspace_id} <{self.kind}:{self.tool}> by {self.user_id}"


class CopilotSession(BaseModel):
    """A user's copilot conversation in a workspace.

    A session is either the user's *active* chat (at most one per workspace) or
    an *archived* past chat. "New chat" archives the active session instead of
    destroying it, so past conversations stay openable from the panel's history
    list. Messages are stored as a flat list; the frontend sends a full
    snapshot after each turn, so the server is a dumb store and never has to
    reconcile appends.

    ``version`` is the optimistic-concurrency token: the client sends the
    version it last saw, and a save with a stale version is rejected so two
    tabs cannot silently clobber each other's transcript.
    """

    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_sessions",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_sessions",
    )
    title = models.CharField(max_length=255, blank=True)
    # A title the *user* set in the history list. The automatic title (the first
    # user message) keeps being derived on save, so clearing this falls back to
    # it instead of leaving the chat "Untitled".
    custom_title = models.CharField(max_length=255, blank=True, default="")
    # A past chat the user has closed. Archived sessions keep their messages
    # (non-destructive), appear in the history list, and can be reopened.
    is_archived = models.BooleanField(default=False)
    # Pinned chats sort above everything else in the history list, whatever
    # their activity.
    is_pinned = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=0)
    # The running conversation summary: a compressed record of the earliest
    # turns, generated in the background once the transcript outgrows the
    # provider's context window. Injected back into later turns so the model
    # stays coherent without re-reading (or silently dropping) the oldest turns.
    summary = models.TextField(blank=True, default="")
    # How many leading messages the summary covers. The worker folds
    # ``messages[:summary_message_count]`` into ``summary``; turns after that
    # index are kept verbatim. Monotonic: a summary is only ever extended.
    summary_message_count = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Copilot Session"
        verbose_name_plural = "Copilot Sessions"
        db_table = "copilot_sessions"
        ordering = ("-updated_at",)
        constraints = [
            # At most one *active* session per (workspace, user); archived (and
            # soft-deleted) sessions do not participate, so the history list can
            # hold any number of past chats while the panel still has exactly one
            # live conversation.
            models.UniqueConstraint(
                fields=["workspace", "user"],
                condition=models.Q(is_archived=False, deleted_at__isnull=True),
                name="uniq_live_copilot_session_per_workspace_user",
            )
        ]

    def __str__(self) -> str:
        return f"{self.user_id} <{self.workspace_id}: {self.title or 'untitled'}>"


class CopilotMessage(BaseModel):
    """One user or assistant message in a copilot session."""

    ROLE_USER = "user"
    ROLE_ASSISTANT = "assistant"
    ROLE_CHOICES = ((ROLE_USER, "User"), (ROLE_ASSISTANT, "Assistant"))

    session = models.ForeignKey(
        CopilotSession,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    content = models.TextField(blank=True)
    # Explicit ordering: a snapshot replace recreates every row in one pass, so
    # created_at timestamps alone would not reliably sort.
    sequence = models.PositiveIntegerField(default=0)
    # An assistant turn's approval cards and read-tool lookups, preserved so a
    # reload restores each card with its state. Kept off the plain transcript
    # (content) because the model never sees them; only the panel renders them.
    cards = models.JSONField(default=list, blank=True)
    tool_results = models.JSONField(default=list, blank=True)
    # A failed turn's error message, kept so a reload still shows the failure and
    # its retry affordance instead of silently dropping the failed turn. Kept off
    # the content field because the model must never see it.
    error = models.TextField(blank=True)
    # Token usage this message's model turn(s) consumed, captured from the
    # provider's ``stream_options.include_usage`` final chunk. Zero when the
    # provider did not report usage. ``cached_tokens`` is the portion of
    # ``prompt_tokens`` that hit the provider cache and thus cost less.
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    cached_tokens = models.PositiveIntegerField(default=0)
    # W3C trace id (32-hex) of the turn that produced this message, so the
    # transcript links back to the trace in Langfuse. Empty when tracing is off.
    trace_id = models.CharField(max_length=64, blank=True)
    # The client's stable id for this message (``assistant-…`` / ``loaded-…``),
    # round-tripped through the snapshot so feedback and the trace can key on a
    # message even though ``_apply_snapshot`` replaces every row each save.
    client_id = models.CharField(max_length=255, blank=True, default="")
    # What the model itself was given for this turn (``{summary, screen}``),
    # written by the background turn task. The panel never sends or renders it;
    # it exists so an exported chat shows why the answer came out as it did.
    turn_meta = models.JSONField(default=dict, blank=True)
    # The thinking the turn's model wrote, as one timeline of thoughts and
    # steps: ``[{"kind": "thought", "text": "…", "seconds": 12},
    # {"kind": "step", "text": "Reading OWNIT-1"}]``. Display only — it never
    # reaches the model, a document, or the answer — and kept so a reload shows
    # the thinking collapsed exactly as it streamed.
    thinking = models.JSONField(default=list, blank=True)
    # The turn's elapsed time, stamped by the worker when it finishes, so a
    # reload renders the same "Worked for Ns" as the live run did. ``0`` while
    # the turn is still streaming (or for turns persisted before this field).
    duration_seconds = models.PositiveIntegerField(default=0)
    # The server's own start and finish wall-clock, kept for the debug view and
    # so a future client can render exact timestamps instead of a duration.
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Copilot Message"
        verbose_name_plural = "Copilot Messages"
        db_table = "copilot_messages"
        ordering = ("sequence", "created_at")
        indexes = [
            # Chat search (``search=`` on the history list) looks a past chat's
            # messages up by session, so that lookup gets its own index.
            models.Index(fields=["session"], name="copilot_msg_session_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.session_id} <{self.role}: {self.content[:40]}>"


class CopilotDocument(BaseModel):
    """One side document the Copilot works from, stored per conversation.

    Anything too large for the model to read in one go — an auto-attached paste,
    an uploaded file, a vault file being read, a large tool result — lives here
    instead of inside a message, so nothing is summarised away and the exact
    wording stays recoverable. The text is stored whole; ``outline`` is the
    precomputed list of navigable sections (heading id/name/size, or blank-line
    blocks for text with no headings) so every read tool starts from the outline.
    """

    session = models.ForeignKey(
        CopilotSession,
        on_delete=models.CASCADE,
        related_name="documents",
    )
    # A short, human-readable name ("Pasted text", "Tenancy.md", "OWNIT-12").
    name = models.CharField(max_length=255)
    # UTF-8 byte size, for the chip and the model's ``<documents>`` listing.
    size = models.PositiveIntegerField(default=0)
    # Character count of ``text``.
    characters = models.PositiveIntegerField(default=0)
    # The navigable sections, ``[{"id", "name", "size"}]``, most often empty if
    # the document had no headings and was not split.
    outline = models.JSONField(default=list, blank=True)
    # The exact text, whole. The document is the source of truth; working notes
    # may hold locations, never a rewritten copy.
    text = models.TextField(blank=True, default="")

    class Meta:
        verbose_name = "Copilot Document"
        verbose_name_plural = "Copilot Documents"
        db_table = "copilot_documents"
        ordering = ("created_at", "id")
        indexes = [
            models.Index(fields=["session"], name="copilot_doc_session_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.session_id} <{self.name}: {self.characters} chars>"


class CopilotProposal(BaseModel):
    """One write the Copilot proposed and is awaiting a human decision on.

    The proposal is the server's authoritative record of the write: the tool,
    its arguments and the fields the approval card may edit. The resume endpoint
    is the only place a ``pending`` proposal becomes ``applied`` / ``failed`` /
    ``rejected`` / ``skipped`` / ``expired``, and that transition happens under
    ``select_for_update``. The proposal's uuid is therefore a true idempotency
    key: approving the same proposal twice replays its stored result instead of
    running the write twice, and a reload always reads the real status back
    rather than trusting whatever the client painted on the card.
    """

    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_SKIPPED = "skipped"
    STATUS_APPLIED = "applied"
    STATUS_FAILED = "failed"
    STATUS_EXPIRED = "expired"

    STATUS_CHOICES = (
        (STATUS_PENDING, "Pending"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_REJECTED, "Rejected"),
        (STATUS_SKIPPED, "Skipped"),
        (STATUS_APPLIED, "Applied"),
        (STATUS_FAILED, "Failed"),
        (STATUS_EXPIRED, "Expired"),
    )

    # The chat the proposal came from. Null once that chat is deleted: the
    # proposal is the change history's audit record and must outlive the
    # conversation it was proposed in.
    session = models.ForeignKey(
        CopilotSession,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="proposals",
    )
    # The comment-thread reply this write was proposed in (``source="thread"``).
    # Null for every chat, rule and inbox proposal; the in-thread approval card
    # reads its proposals through this link, and approving runs the very same
    # locked ``decide_proposal`` path the chat resume uses.
    thread_run = models.ForeignKey(
        "db.CopilotThreadRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="proposals",
    )
    # The assistant message whose card the proposal was shown on. Null until the
    # transcript snapshot that carries the card is saved (the proposal row is
    # written a beat before the message exists).
    message = models.ForeignKey(
        CopilotMessage,
        on_delete=models.CASCADE,
        related_name="proposals",
        null=True,
        blank=True,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_proposals",
    )
    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_proposals",
    )
    # The write tool (one of MUTATING_TOOLS / DESTRUCTIVE_TOOLS).
    tool = models.CharField(max_length=64)
    # The arguments exactly as the model proposed them — never edited.
    arguments = models.JSONField(default=dict, blank=True)
    # The final arguments that actually ran, when the user edited an editable
    # field before approving. Empty when the proposal ran unchanged (or never
    # ran) — so ``arguments`` vs ``edited_arguments`` records original-vs-edited.
    edited_arguments = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    expires_at = models.DateTimeField()
    decided_at = models.DateTimeField(null=True, blank=True)
    # The executed result (or error) once the proposal is applied or failed.
    result = models.JSONField(default=dict, blank=True, null=True)
    # Snapshot of the tool's card-editable keys at proposal time.
    editable_fields = models.JSONField(default=list, blank=True)
    # A readable before/after preview (per-field, per-item, names not UUIDs) the
    # approval card renders. Computed when the proposal is created for the update
    # tools; empty for everything else.
    preview_diff = models.JSONField(default=dict, blank=True)
    # The plan this proposal is a step of, when the turn was grouped into one
    # plan card instead of individual cards. Null for a standalone proposal.
    plan = models.ForeignKey(
        "db.CopilotPlan",
        on_delete=models.CASCADE,
        related_name="proposals",
        null=True,
        blank=True,
    )
    # Undo bookkeeping. ``before_snapshot`` / ``after_snapshot`` are the
    # touched fields (and created ids) captured immediately before and after the
    # write ran; ``undo_plan`` is the inverse the undo endpoint applies, or
    # ``{"undoable": false, "reason": …}`` when the write cannot be undone. The
    # undo endpoint diffs the live state against ``after_snapshot`` to detect a
    # conflict before applying. ``undone_at`` is set when the change was undone;
    # the redo endpoint re-runs the write and clears it.
    before_snapshot = models.JSONField(default=dict, blank=True)
    after_snapshot = models.JSONField(default=dict, blank=True)
    undo_plan = models.JSONField(default=dict, blank=True, null=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    # Where the change came from: ``chat`` (an interactive conversation) or
    # ``rule`` (an automation from the proactive-rules feature). The change
    # history filters on this so a viewer can tell a person's edit from an
    # automation's. Any proposal a rule run creates is ``rule``; the rule and
    # run that produced it are also recorded below, so provenance is a foreign
    # key rather than an id smuggled through ``arguments``.
    source = models.CharField(max_length=16, default="chat", blank=True)
    # The automation that proposed this write (``source="rule"``), and the
    # single run of it. Both nullable: a chat proposal has neither, and a rule
    # stays referenced from its change history after the rule is switched off.
    rule = models.ForeignKey(
        "db.CopilotAgentRule",
        on_delete=models.SET_NULL,
        related_name="proposals",
        null=True,
        blank=True,
    )
    run = models.ForeignKey(
        "db.CopilotAgentRun",
        on_delete=models.SET_NULL,
        related_name="proposals",
        null=True,
        blank=True,
    )
    # Who should review this proposal: the rule's owner, or a member who has
    # asked to review the owner's suggestions. Null means "whoever may decide
    # may pick it up"; the suggestion inbox filters on this.
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="copilot_proposals_assigned",
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name = "Copilot Proposal"
        verbose_name_plural = "Copilot Proposals"
        db_table = "copilot_proposals"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["workspace", "user", "-created_at"], name="coprop_ws_user_idx"),
            models.Index(fields=["session", "status"], name="coprop_session_status_idx"),
            models.Index(fields=["assignee", "status"], name="coprop_assignee_status_idx"),
            models.Index(fields=["run"], name="coprop_run_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.workspace_id} <{self.tool}:{self.status}> by {self.user_id}"


class CopilotSuggestionState(BaseModel):
    """One person's own view state for an agent suggestion (the inbox snooze).

    The suggestion itself is the proposal; whether it is still open is the
    proposal's status, shared by everyone who may decide it. Some things are
    personal, though: a reviewer who is not ready to decide puts the card away
    for an hour, and that must not hide it from an admin who could. So a snooze
    is a row per (proposal, user) rather than a field on the proposal, mirroring
    how the proposal's ``assignee`` is the *reviewer* and not the author.
    """

    proposal = models.ForeignKey(
        CopilotProposal,
        on_delete=models.CASCADE,
        related_name="suggestion_states",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_suggestion_states",
    )
    # When the snooze expires. A past value (or no row) means "not snoozed".
    snoozed_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Copilot Suggestion State"
        verbose_name_plural = "Copilot Suggestion States"
        db_table = "copilot_suggestion_states"
        constraints = [
            models.UniqueConstraint(fields=["proposal", "user"], name="uniq_copilot_suggestion_state_per_user"),
        ]
        indexes = [
            models.Index(fields=["user", "snoozed_until"], name="cosu_user_snooze_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.proposal_id} snoozed by {self.user_id} until {self.snoozed_until}"


class CopilotTurn(BaseModel):
    """One copilot assistant turn run as a background job.

    A turn is the unit the panel wires its streaming to: ``POST stream/`` creates
    a turn and enqueues ``run_copilot_turn`` on the dedicated ``copilot`` queue.
    The worker writes every event to a Redis stream and persists the assistant
    message itself, so a dropped connection, a reload or a closed tab reconnects
    to the same stream by ``turn_id`` and resumes from its last event id instead
    of losing the turn.
    """

    KIND_PROPOSE = "propose"
    KIND_RESUME = "resume"
    KIND_CHOICES = ((KIND_PROPOSE, "Propose"), (KIND_RESUME, "Resume"))

    STATUS_RUNNING = "running"
    STATUS_DONE = "done"
    STATUS_STOPPED = "stopped"
    STATUS_ERROR = "error"
    STATUS_CHOICES = (
        (STATUS_RUNNING, "Running"),
        (STATUS_DONE, "Done"),
        (STATUS_STOPPED, "Stopped"),
        (STATUS_ERROR, "Error"),
    )

    # The conversation the turn belongs to, set by the worker the moment it loads
    # (or creates) the user's active session. Null until then.
    session = models.ForeignKey(
        CopilotSession,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="turns",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_turns",
    )
    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_turns",
    )
    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_RUNNING)
    # The request payload the worker reconstructs the turn from: the sanitised
    # messages, screen context, read memory and session attachments. Stored as
    # JSON so it survives the celery serializer unchanged.
    payload = models.JSONField(default=dict, blank=True)
    # The assistant message this turn produced, persisted by the worker.
    message = models.ForeignKey(
        CopilotMessage,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="turns",
    )
    error = models.TextField(blank=True)
    # Token usage this turn consumed, captured from the provider's usage chunk
    # and summed across every model round in the turn. Mirrors the fields on
    # ``CopilotMessage``; the turn is the cheaper place to answer "what did this
    # run cost" without joining to the persisted message.
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    cached_tokens = models.PositiveIntegerField(default=0)
    # W3C trace id (32-hex) of this turn's trace, persisted even after a later
    # snapshot replaces the turn's message rows; empty when tracing is off.
    trace_id = models.CharField(max_length=64, blank=True)

    class Meta:
        verbose_name = "Copilot Turn"
        verbose_name_plural = "Copilot Turns"
        db_table = "copilot_turns"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["workspace", "user", "-created_at"], name="coturn_ws_user_idx"),
            models.Index(fields=["status"], name="coturn_status_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.workspace_id} <{self.kind}:{self.status}> by {self.user_id}"


class CopilotThreadRun(BaseModel):
    """One Copilot reply inside a comment thread, started by an @copilot mention.

    A mention in a comment (page body or work item description) creates a row
    here keyed on the mention comment: the unique constraint is what makes
    "one reply per mention" hold even when the trigger is delivered twice or
    two workers race on it. The bot's ``PageComment`` is created with an empty
    body while the run is ``thinking`` (the reader sees the thinking state from
    that server-stamped row), then filled with the answer, or with the error
    message when the run could not finish. Any write the model proposes during
    the run is stored as a ``CopilotProposal`` linked through ``thread_run``
    and shown as an approval card inside the thread — the run itself never
    touches the document.
    """

    STATUS_THINKING = "thinking"
    STATUS_DONE = "done"
    STATUS_ERROR = "error"
    STATUS_CHOICES = (
        (STATUS_THINKING, "Thinking"),
        (STATUS_DONE, "Done"),
        (STATUS_ERROR, "Error"),
    )

    workspace = models.ForeignKey("db.WorkSpace", on_delete=models.CASCADE, related_name="copilot_thread_runs")
    project = models.ForeignKey("db.Project", on_delete=models.CASCADE, related_name="copilot_thread_runs")
    # Exactly one of the two targets, mirroring PageComment.
    page = models.ForeignKey("db.Page", on_delete=models.CASCADE, null=True, blank=True, related_name="copilot_thread_runs")
    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, null=True, blank=True, related_name="copilot_thread_runs")
    thread_id = models.TextField()
    # The comment that carried the mention. Unique: one reply per mention.
    trigger_comment = models.ForeignKey(
        "db.PageComment",
        on_delete=models.CASCADE,
        related_name="copilot_thread_runs",
    )
    # The person whose Copilot provider runs the reply.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_thread_runs",
    )
    # The bot author's reply comment (also its thinking placeholder while running).
    reply_comment = models.ForeignKey(
        "db.PageComment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="copilot_reply_runs",
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_THINKING)
    error = models.TextField(blank=True, default="")

    class Meta:
        verbose_name = "Copilot Thread Run"
        verbose_name_plural = "Copilot Thread Runs"
        db_table = "copilot_thread_runs"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(fields=["trigger_comment"], name="uniq_copilot_thread_run_per_mention"),
            models.CheckConstraint(
                condition=(
                    models.Q(page__isnull=False, issue__isnull=True) | models.Q(page__isnull=True, issue__isnull=False)
                ),
                name="copilot_thread_run_target_page_or_issue",
            ),
        ]
        indexes = [
            models.Index(fields=["workspace", "thread_id"], name="cothrun_ws_thread_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.thread_id} <{self.status}>"


class CopilotUsage(BaseModel):
    """One workspace×user×day of copilot token usage, updated as turns run.

    The row is the denominator for daily token budgets: before a turn runs the
    worker sums today's tokens and refuses when the workspace (or the user's)
    budget is spent. It is a receipt, not a billing record — recording failure
    never blocks a turn, matching ``CopilotAuditLog``.
    """

    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_usage",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_usage",
    )
    # The UTC day this row aggregates (``timezone.localdate()`` at record time).
    date = models.DateField()
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    cached_tokens = models.PositiveIntegerField(default=0)
    # Number of model calls (``client.chat.completions.create``) made that day.
    calls = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Copilot Usage"
        verbose_name_plural = "Copilot Usage"
        db_table = "copilot_usage"
        ordering = ("-date",)
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "user", "date"],
                name="uniq_copilot_usage_per_workspace_user_date",
            )
        ]

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def __str__(self) -> str:
        return f"{self.workspace_id} <{self.date}: {self.total_tokens} tokens> by {self.user_id}"


class CopilotFeedback(BaseModel):
    """A user's thumbs up/down on one assistant message.

    One row per (message, user); rating again replaces it, or clears it when
    the user sends the same rating twice. Feedback is the "measure quality
    before shipping changes" signal: the workspace AI settings screen lists it
    for admins, and the trace id links back to the exact turn in Langfuse.

    ``message`` is nullable on ``SET_NULL`` because the transcript snapshot
    rewrites message rows every save; the stable identity the panel sends is
    ``client_message_id`` (the message's own ``client_id``), which survives the
    rewrite. ``message_preview`` denormalises a few words of the answer so the
    admin list stays readable even after the message row is gone.
    """

    RATING_UP = "up"
    RATING_DOWN = "down"
    RATING_CHOICES = ((RATING_UP, "Up"), (RATING_DOWN, "Down"))

    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_feedback",
    )
    session = models.ForeignKey(
        CopilotSession,
        on_delete=models.CASCADE,
        related_name="feedback",
    )
    message = models.ForeignKey(
        CopilotMessage,
        on_delete=models.SET_NULL,
        related_name="feedback",
        null=True,
        blank=True,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_feedback",
    )
    rating = models.CharField(max_length=8, choices=RATING_CHOICES)
    note = models.TextField(blank=True)
    # The message's stable client id, the key the panel's thumbs call sends.
    client_message_id = models.CharField(max_length=255, blank=True, default="")
    # The message's position in the transcript (0-based), for ordering the list.
    sequence = models.PositiveIntegerField(default=0)
    trace_id = models.CharField(max_length=64, blank=True)
    message_preview = models.TextField(blank=True)

    class Meta:
        verbose_name = "Copilot Feedback"
        verbose_name_plural = "Copilot Feedback"
        db_table = "copilot_feedback"
        ordering = ("-created_at",)
        constraints = [
            # One rating per user per message (a repeat clears, never duplicates).
            models.UniqueConstraint(
                fields=["session", "user", "client_message_id"],
                name="uniq_copilot_feedback_per_session_user_message",
            )
        ]
        indexes = [
            models.Index(fields=["workspace", "-created_at"], name="cofeed_ws_created_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.workspace_id} <{self.rating}> by {self.user_id} on {self.client_message_id or 'message'}"


class CopilotPlan(BaseModel):
    """One grouped job: several writes reviewed and approved as a single plan.

    A turn that proposes a large job (many cards, or cards touching many items)
    is grouped into a plan instead of a stream of cards. Each step is a
    ``CopilotProposal`` (linked through its ``plan`` foreign key), so a step
    keeps its own tool, arguments, diff and undo bookkeeping; the plan is the
    ordered container the panel renders as one card with one Approve. The plan's
    uuid is the idempotency key the resume endpoint locks on, exactly as a
    proposal's is for a single write.
    """

    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_APPLIED = "applied"
    STATUS_FAILED = "failed"
    STATUS_EXPIRED = "expired"

    STATUS_CHOICES = (
        (STATUS_PENDING, "Pending"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_REJECTED, "Rejected"),
        (STATUS_APPLIED, "Applied"),
        (STATUS_FAILED, "Failed"),
        (STATUS_EXPIRED, "Expired"),
    )

    session = models.ForeignKey(
        CopilotSession,
        on_delete=models.CASCADE,
        related_name="plans",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_plans",
    )
    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_plans",
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    expires_at = models.DateTimeField()
    decided_at = models.DateTimeField(null=True, blank=True)
    # The ordered step ids (proposal uuids) in execution order. Kept as a list so
    # the plan's order survives even though the proposals are separate rows.
    step_ids = models.JSONField(default=list, blank=True)
    # A compact total for the card ("143 items in 3 projects"), computed at
    # grouping time so the panel never has to re-derive it.
    total = models.JSONField(default=dict, blank=True)
    # Where the plan came from: ``chat`` (a conversation) or ``rule`` (a
    # proactive agent's run), mirroring ``CopilotProposal.source`` so the change
    # history can tell a person's plan from an automation's.
    source = models.CharField(max_length=16, default="chat", blank=True)

    class Meta:
        verbose_name = "Copilot Plan"
        verbose_name_plural = "Copilot Plans"
        db_table = "copilot_plans"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["workspace", "user", "-created_at"], name="coplan_ws_user_idx"),
            models.Index(fields=["session", "status"], name="coplan_session_status_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.workspace_id} <plan:{self.status}> by {self.user_id}"


class CopilotUserMemory(BaseModel):
    """One thing the copilot remembers about a user, across conversations.

    Personal memory is what lets the copilot say "you prefer X" or "last time we
    did Y" in a fresh chat. The copilot proposes these with a ``remember`` card
    (and removes them with ``forget``); the user can also view, edit, delete or
    clear them from their personal settings. Memory is scoped to
    (user, workspace) and is never shared with other members.

    ``source_message`` is a short, denormalised reference to where the memory
    came from (for example the gist of the message that prompted it), kept as
    text rather than a foreign key so it survives the transcript snapshot
    rewriting the message rows.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_user_memories",
    )
    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_user_memories",
    )
    text = models.TextField(blank=True)
    source_message = models.CharField(max_length=512, blank=True, default="")

    class Meta:
        verbose_name = "Copilot User Memory"
        verbose_name_plural = "Copilot User Memories"
        db_table = "copilot_user_memory"
        ordering = ("created_at",)
        indexes = [
            models.Index(fields=["workspace", "user", "-created_at"], name="copmem_ws_user_created_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.workspace_id} <{self.user_id}: {self.text[:40]}>"


class CopilotAgentRule(BaseModel):
    """One proactive agent: a plain-English instruction a schedule or event runs.

    A rule is *who wants what, when*: an owner's instruction ("every Monday,
    summarise what is blocked in this project"), the trigger that starts it (an
    event or a cron schedule) and the writes it may propose. Destructive tools
    are never allowed — a background run has no person watching it — so
    ``allowed_tools`` holds write-tier tools only and is validated on save by
    the API's serializer.

    Two kinds, decided by the owner's workspace role at creation time:

    * ``workspace`` rules are created by workspace admins and are shared with
      the whole workspace (or one project, when ``project`` is set).
    * ``personal`` rules are created by any member and are only ever visible to
      their owner. Their ``project`` may only be one the owner can access.

    Background runs use the *owner's* personal AI provider. When the owner has
    none (or spends their daily token budget) the rule is paused with a
    ``paused_reason`` the UI shows as a plain sentence, and resumes on its own
    on the next trigger once the cause is gone.

    ``builtin_key`` marks a shipped agent (digest, stale work, cycle report,
    intake triage …). Its instruction and trigger are seeded from the built-in
    catalogue; a built-in stays a normal row so it can be switched on, tuned and
    deleted like any other rule.
    """

    KIND_WORKSPACE = "workspace"
    KIND_PERSONAL = "personal"
    KIND_CHOICES = (
        (KIND_WORKSPACE, "Workspace rule"),
        (KIND_PERSONAL, "Personal rule"),
    )

    TRIGGER_EVENT = "event"
    TRIGGER_SCHEDULE = "schedule"
    TRIGGER_CHOICES = (
        (TRIGGER_EVENT, "Event"),
        (TRIGGER_SCHEDULE, "Schedule"),
    )

    DELIVERY_INBOX = "inbox"
    DELIVERY_NOTIFICATION = "notification"
    DELIVERY_EMAIL = "email"
    DELIVERY_CHOICES = (
        (DELIVERY_INBOX, "Suggestion inbox"),
        (DELIVERY_NOTIFICATION, "Notification"),
        (DELIVERY_EMAIL, "Email"),
    )

    # Why a rule is paused instead of running. Cleared the moment it can run.
    PAUSE_NO_PROVIDER = "no_provider"
    PAUSE_BUDGET = "budget"
    PAUSE_RATE_LIMIT = "rate_limit"
    PAUSE_DISABLED = "disabled"
    # An admin's setting stops it: agents are off for the workspace, or the
    # built-in was unlisted (workspace) or switched off (project).
    PAUSE_SETTING = "setting"
    PAUSE_CHOICES = (
        (PAUSE_NO_PROVIDER, "Owner has no AI provider"),
        (PAUSE_BUDGET, "Daily token budget spent"),
        (PAUSE_RATE_LIMIT, "Hourly run limit reached"),
        (PAUSE_DISABLED, "Switched off"),
        (PAUSE_SETTING, "Switched off by a workspace or project setting"),
    )

    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_agent_rules",
    )
    # The project the rule acts in. Null means workspace-wide.
    project = models.ForeignKey(
        "db.Project",
        on_delete=models.CASCADE,
        related_name="copilot_agent_rules",
        null=True,
        blank=True,
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_agent_rules",
    )
    kind = models.CharField(max_length=16, choices=KIND_CHOICES, default=KIND_PERSONAL)
    # The shipped agent this rule instantiated, or blank for a rule a person
    # wrote (or wrote in plain English and had interpreted).
    builtin_key = models.CharField(max_length=64, blank=True, default="")
    name = models.CharField(max_length=255)
    # The instruction in plain English; the prompt the agent actually runs.
    instruction = models.TextField(blank=True)
    trigger_type = models.CharField(max_length=16, choices=TRIGGER_CHOICES, default=TRIGGER_SCHEDULE)
    # Event rules: ``{"events": ["issue.created", …], "filters": {...}}``.
    # Schedule rules: ``{"cron": "0 9 * * 1", "timezone": "Europe/Berlin"}``,
    # optionally with the same ``filters``. Validated by the serializer.
    trigger_config = models.JSONField(default=dict, blank=True)
    # Write-tier tools the agent may propose. Destructive tools are never
    # allowed here; reads are always allowed (they only inform the proposal).
    allowed_tools = models.JSONField(default=list, blank=True)
    enabled = models.BooleanField(default=True)
    # A plain sentence for the UI when the rule cannot run right now, and the
    # code that produced it. Blank means the rule is healthy.
    paused_reason = models.TextField(blank=True, default="")
    paused_code = models.CharField(max_length=32, blank=True, default="")
    # Per-day token cap for this rule's runs (None = only the workspace and the
    # owner's own daily budgets apply).
    daily_token_budget = models.PositiveIntegerField(null=True, blank=True)
    # A runaway guard: how many times this rule may start in a rolling hour.
    max_runs_per_hour = models.PositiveSmallIntegerField(default=20)
    # Where a finished run's proposals land. ``notification`` also raises an
    # in-app notification; ``email`` additionally emails the assignees.
    delivery = models.CharField(max_length=16, choices=DELIVERY_CHOICES, default=DELIVERY_INBOX)
    # The next moment a schedule rule is due, in its own timezone. The
    # every-minute beat task only asks for rules whose due time has arrived, so
    # the scheduler costs one indexed query per minute regardless of how many
    # rules exist. Advanced *before* a run is queued, so a late or failed run
    # can never re-fire the same minute. Null for event rules, and for a
    # schedule rule until its first due time has been computed.
    next_run_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # How far a *recurring look* has already been reported: a cycle report
    # only reports cycles that ended after this instant, so the same closing is
    # never mailed twice and a first run looks back a bounded window instead of
    # reporting every cycle ever closed. Null until the first run. Blank
    # (unused) for every rule that fires on a schedule or an event.
    last_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Copilot Agent Rule"
        verbose_name_plural = "Copilot Agent Rules"
        db_table = "copilot_agent_rules"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["workspace", "kind"], name="co_rule_ws_kind_idx"),
            models.Index(fields=["owner", "enabled"], name="co_rule_owner_enabled_idx"),
            models.Index(fields=["project"], name="co_rule_project_idx"),
        ]
        constraints = [
            # A built-in is offered once per (workspace, owner): two visits to
            # the "add agent" screen must end up with one rule, not two. Only
            # live rows participate, so a deleted built-in can be added again.
            models.UniqueConstraint(
                fields=["workspace", "owner", "builtin_key"],
                condition=models.Q(deleted_at__isnull=True) & ~models.Q(builtin_key=""),
                name="uniq_live_copilot_rule_builtin_per_owner",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.workspace_id} <{self.kind}: {self.name}> by {self.owner_id}"


class CopilotAgentRun(BaseModel):
    """One execution of a proactive rule.

    The rule says *what* and *when*; a run is what actually happened at one
    trigger: which event or schedule fired it, whether it ran, what it cost and
    which proposals it produced. Runs are the run history the UI shows and the
    cheap place to answer "what did this agent do, and why did it not run".

    A run that never starts (the owner has no provider, the budget is spent, the
    hourly limit is reached) is still recorded as ``paused`` (or
    ``skipped_budget``) with the reason, so a paused agent is visible instead of
    silently missing.
    """

    STATUS_QUEUED = "queued"
    STATUS_RUNNING = "running"
    STATUS_DONE = "done"
    STATUS_FAILED = "failed"
    STATUS_SKIPPED_BUDGET = "skipped_budget"
    STATUS_PAUSED = "paused"
    STATUS_CHOICES = (
        (STATUS_QUEUED, "Queued"),
        (STATUS_RUNNING, "Running"),
        (STATUS_DONE, "Done"),
        (STATUS_FAILED, "Failed"),
        (STATUS_SKIPPED_BUDGET, "Skipped (budget)"),
        (STATUS_PAUSED, "Paused"),
    )

    rule = models.ForeignKey(
        CopilotAgentRule,
        on_delete=models.CASCADE,
        related_name="runs",
    )
    # A compact, human-readable record of what triggered the run: the event
    # type and the entity it concerned, or the schedule that fired.
    trigger_summary = models.CharField(max_length=512, blank=True, default="")
    trigger_payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_QUEUED)
    # Tokens this run consumed, summed across its model rounds.
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    cached_tokens = models.PositiveIntegerField(default=0)
    # How many approval proposals the run created (the inbox count).
    proposals_created = models.PositiveIntegerField(default=0)
    # W3C trace id (32-hex) of the run's trace, like a turn's, or blank.
    trace_id = models.CharField(max_length=64, blank=True, default="")
    error = models.TextField(blank=True, default="")
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Copilot Agent Run"
        verbose_name_plural = "Copilot Agent Runs"
        db_table = "copilot_agent_runs"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["rule", "-created_at"], name="co_run_rule_created_idx"),
            models.Index(fields=["status"], name="co_run_status_idx"),
        ]

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def __str__(self) -> str:
        return f"{self.rule_id} <{self.status}> {self.created_at}"


class CopilotSelectionPick(BaseModel):
    """One recorded choice of an inferred selection suggestion.

    The selection dropdown suggests what to do with the selected text. Which kind
    of suggestion people pick depends on where they are (a templated section's
    table vs. a free-text comment) and what the text is (prose, code, a table
    cell), so the app learns to rank the kinds that work first.

    Deliberately tiny and deliberate: **no text is stored here** — not the
    selection, not the suggestion, not its label. Only the suggestion's *kind*
    and the context it was offered in, which is what the ranking needs. A row per
    pick, scoped to the person and workspace so it never leaks across accounts.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="copilot_selection_picks",
    )
    workspace = models.ForeignKey(
        "db.WorkSpace",
        on_delete=models.CASCADE,
        related_name="copilot_selection_picks",
    )
    # The suggestion's kind: edit | answer | check | do.
    kind = models.CharField(max_length=16)
    # What the text was: prose | code | list | table_cell | test_name | task_row.
    text_kind = models.CharField(max_length=32, blank=True, default="")
    # The templated section's key the selection sat in, when it sat in one.
    section_key = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        verbose_name = "Copilot Selection Pick"
        verbose_name_plural = "Copilot Selection Picks"
        db_table = "copilot_selection_picks"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["user", "workspace", "text_kind"], name="copick_user_ws_kind_idx"),
            models.Index(fields=["user", "workspace", "section_key"], name="copick_user_ws_section_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} <{self.kind}:{self.text_kind or '-'}:{self.section_key or '-'}>"
