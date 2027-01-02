# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Proactive agents: the shipped (built-in) catalogue and its settings keys.

A built-in is an agent Plane ships ready to switch on — a weekly digest, a
stale-work sweep, a cycle report — rather than one a person writes in plain
English. It is a normal :class:`CopilotAgentRule` once added: the catalogue here
is only the *seed* (name, plain-English instruction, trigger, proposed tools),
so a built-in can be tuned and deleted like any other rule.

Two levels can switch a built-in off, and the narrower one always wins:

* **Workspace** — an admin unlists a built-in for the whole workspace
  (``ai_settings[BUILTIN_AVAILABILITY_KEY]``).
* **Project** — a project admin switches it off for one project
  (``Project.ai_settings[PROJECT_AGENTS_KEY]``, ``{"enabled": false}`` or a
  ``disabled`` list).

The catalogue deliberately has no destructive agent: ``allowed_tools`` is
checked against the mutating tier when the seed is written, so a background run
can never propose a delete or an archive.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# The workspace setting that lists the built-ins an admin has switched off.
BUILTIN_AVAILABILITY_KEY = "agent_builtins_disabled"

# The project setting holding a project's own agent switches.
PROJECT_AGENTS_KEY = "agents"

# The personal digest time and delivery channel (``UserCopilotSettings``).
DIGEST_TIME_KEY = "digest_time"
DIGEST_DELIVERY_KEY = "digest_delivery"


@dataclass(frozen=True)
class BuiltinAgent:
    """One shipped agent.

    ``label`` and ``description`` are the one-line plain explanation the
    settings screens show; ``instruction`` is what the agent actually runs;
    ``preferences`` are the options a person can tune on the rule card.
    """

    key: str
    label: str
    description: str
    name: str
    instruction: str
    trigger_type: str
    trigger_config: dict
    # Write-tier tool names only (never a read or destructive tool): what the
    # agent may *propose*. An empty list means "report only".
    allowed_tools: list[str]
    # Which of the rule's options the card offers: ``stale_days``, and for the
    # digest ``digest_frequency`` and ``digest_page``.
    preferences: tuple[str, ...] = field(default_factory=tuple)


BUILTIN_AGENTS: dict[str, BuiltinAgent] = {
    agent.key: agent
    for agent in (
        BuiltinAgent(
            key="weekly_digest",
            label="Weekly digest",
            description=(
                "Writes a short summary of what moved — what shipped, what started slipping, what is overdue "
                "and what is waiting on someone — as a suggestion you can save as a page or send to yourself."
            ),
            name="Weekly digest",
            instruction=(
                "Write a short digest of this workspace's {digest_period}: what was completed, what is "
                "blocked and why, which work items are overdue, and what is waiting for review. Keep "
                "it under 300 words, name work items by identifier, and propose comments only where a "
                "person clearly needs nudging. If you may save a page, offer the digest as a page too."
            ),
            trigger_type="schedule",
            # "Weekly" until a person asks for a daily one: the seed switches the
            # cron when ``digest_frequency`` is ``daily`` (see :func:`builtin_seed`).
            trigger_config={"cron": "0 9 * * 1", "timezone": "UTC", "digest": "weekly"},
            # The report itself, plus one nudge where it clearly helps. A page
            # is a write like any other: it waits in the inbox for approval.
            allowed_tools=["add_work_item_comment", "create_page"],
            preferences=("digest_frequency", "digest_page"),
        ),
        BuiltinAgent(
            key="stale_work",
            label="Stale work",
            description=(
                "Finds started work that has not moved in a while and reminds whoever owns it, so nothing "
                "rots quietly at the bottom of a list."
            ),
            name="Stale work",
            instruction=(
                "The work items in the selection have been started and have not moved in {stale_days} days "
                "and are not done or cancelled. For each one, explain in a comment what was expected and "
                "ask the assignee whether it is still planned, or whether it should change state or owner."
            ),
            trigger_type="schedule",
            trigger_config={"cron": "0 8 * * *", "timezone": "UTC"},
            allowed_tools=["add_work_item_comment"],
            preferences=("stale_days",),
        ),
        BuiltinAgent(
            key="blocked_items",
            label="Blocked work",
            description=("Flags work that is waiting on something overdue or stuck, and says what it is waiting on."),
            name="Blocked work",
            instruction=(
                "The work items in the selection are blocked by another item that is overdue, has not moved "
                "in weeks, or is itself blocked. For each one, say in one line what it is waiting on and "
                "what the reader can do: chase the blocker, unblock it another way, or move this item on."
            ),
            trigger_type="schedule",
            trigger_config={"cron": "0 8 * * *", "timezone": "UTC"},
            allowed_tools=["add_work_item_comment"],
        ),
        BuiltinAgent(
            key="cycle_report",
            label="Cycle report",
            description=(
                "When a cycle ends, it reports how much was planned, what got done and what slipped "
                "into the next cycle — before anyone has to ask."
            ),
            name="Cycle report",
            instruction=(
                "A cycle just ended and the selection below holds its numbers: planned, completed, carried "
                "over, blocked, and the cycle it could move into. Write a short closing report — what got "
                "done, what slipped and the one or two things that caused it — and propose saving it as a "
                "page. If the selection names a next cycle and there is unfinished work, propose moving it "
                "there."
            ),
            trigger_type="event",
            trigger_config={"events": ["cycle.ended"]},
            allowed_tools=["create_page", "transfer_unfinished_work"],
        ),
        BuiltinAgent(
            key="intake_triage",
            label="Intake triage",
            description=(
                "Looks at every new intake item and proposes a type, priority, a state and the "
                "assignee it thinks fits — you still approve each one."
            ),
            name="Intake triage",
            instruction=(
                "A new request arrived in intake. Read it and propose the state, priority, label and "
                "assignee that fit best, with one sentence of reasoning. If it looks like a duplicate, "
                "say which existing work item you think it duplicates instead."
            ),
            trigger_type="event",
            trigger_config={"events": ["intake_item.created"]},
            allowed_tools=["update_work_item", "accept_intake_item", "mark_intake_duplicate"],
        ),
        BuiltinAgent(
            key="duplicate_guard",
            label="Duplicate guard",
            description=(
                "When a work item is created, it checks for near-identical ones and proposes a "
                "comment linking them, so the same bug is not fixed twice."
            ),
            name="Duplicate guard",
            instruction=(
                "A work item was just created. Search for existing work items describing the same "
                "problem. If you find a likely duplicate, propose a comment on the new item naming "
                "the older one by identifier and explaining why they match. If nothing matches, do "
                "nothing."
            ),
            trigger_type="event",
            trigger_config={"events": ["work_item.created"]},
            allowed_tools=["add_work_item_comment"],
        ),
    )
}


def builtin(key: str) -> BuiltinAgent | None:
    """The catalogue entry for ``key``, or ``None`` for an unknown key."""
    return BUILTIN_AGENTS.get(key)


def builtin_label(key: str) -> str:
    """The plain name of a built-in, falling back to its key."""
    entry = BUILTIN_AGENTS.get(key)
    return entry.label if entry is not None else key


# A digest runs weekly (the shipped default) or daily, at the same time of day.
DIGEST_WEEKLY = "weekly"
DIGEST_DAILY = "daily"
DIGEST_FREQUENCIES = (DIGEST_WEEKLY, DIGEST_DAILY)

# The cron each frequency runs on: Monday 09:00, or every day 09:00. The
# person's own ``digest_time`` then picks the hour (see ``next_digest_time``).
DIGEST_CRONS = {DIGEST_WEEKLY: "0 9 * * 1", DIGEST_DAILY: "0 9 * * *"}


def digest_frequency(options: dict) -> str:
    """``"daily"`` or ``"weekly"`` from a rule's options (anything else is weekly)."""
    if not isinstance(options, dict):
        return DIGEST_WEEKLY
    value = options.get("digest_frequency")
    return value if value in DIGEST_FREQUENCIES else DIGEST_WEEKLY


# How many quiet days make started work stale, and the range a person may pick.
# The bounds live here, beside the two settings that read them (the project's
# ``stale_days`` and a rule's own preference) and imported by the API, so one
# definition answers "is this a sane number of days" everywhere.
DEFAULT_STALE_DAYS = 7
MIN_STALE_DAYS = 1
MAX_STALE_DAYS = 365


def clean_stale_days(raw) -> int | None:
    """``raw`` as a stale-days threshold, or ``None`` when it is not one.

    Accepts a whole number (or a string of digits, which is what an HTML number
    field sends) within :data:`MIN_STALE_DAYS`..:data:`MAX_STALE_DAYS`. Every
    caller that *writes* the setting goes through this, so a rule's option and
    the project's setting can never disagree about what a valid day count is.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        days = int(raw.strip()) if isinstance(raw, str) else int(raw)
    except (TypeError, ValueError):
        return None
    # ``4.5`` and ``"4.5"`` are not whole days.
    if isinstance(raw, float) and raw != days:
        return None
    if not (MIN_STALE_DAYS <= days <= MAX_STALE_DAYS):
        return None
    return days


def chosen_options(agent: BuiltinAgent, options: dict) -> dict:
    """The options ``agent`` itself offers, kept as the person chose them.

    Only a catalogue entry's own ``preferences`` survive, and each keeps its
    declared type: ``stale_days`` is a whole number in range and
    ``digest_frequency`` one of two words. An absent or nonsensical choice is
    dropped (the instruction then uses its shipped default), so a stored option
    can always be shown back to the person honestly.
    """
    chosen: dict = {}
    for name in agent.preferences:
        value = options.get(name)
        if value is None:
            continue
        if name == "stale_days":
            days = clean_stale_days(value)
            if days is not None:
                chosen[name] = days
        elif name == "digest_frequency":
            if value in DIGEST_FREQUENCIES:
                chosen[name] = value
        elif isinstance(value, (str, int, bool)):
            chosen[name] = value
    return chosen


def render_instruction(agent: BuiltinAgent, options: dict) -> str:
    """The instruction with its options filled in.

    The template slots are ``{stale_days}`` and ``{digest_period}``; an option
    that is missing or not a whole number falls back to seven days, so a
    malformed preference can never make a rule that says "not updated in  days".
    """
    options = options if isinstance(options, dict) else {}
    days = clean_stale_days(options.get("stale_days")) or DEFAULT_STALE_DAYS
    period = "last week" if digest_frequency(options) == DIGEST_WEEKLY else "last day"
    return agent.instruction.replace("{stale_days}", str(days)).replace("{digest_period}", period)


def store_builtin_availability(workspace, offered_keys) -> None:
    """Record which built-ins ``workspace`` offers, for the settings API only.

    Stored as the *disabled* inverse, so a built-in shipped later is on by
    default. Every write to ``ai_settings`` goes through this one helper (and
    the same ``workspace.save`` as every other setting) so a built-in list can
    never be written by a second, subtly different code path.
    """
    settings_ = {**(workspace.ai_settings or {})}
    settings_[BUILTIN_AVAILABILITY_KEY] = sorted(set(BUILTIN_AGENTS) - set(offered_keys))
    workspace.ai_settings = settings_


def disabled_builtins(workspace) -> list[str]:
    """The built-ins a workspace admin has switched off."""
    raw = (getattr(workspace, "ai_settings", None) or {}).get(BUILTIN_AVAILABILITY_KEY)
    if not isinstance(raw, list):
        return []
    return [key for key in raw if isinstance(key, str)]


def project_agent_settings(project) -> dict:
    """The project's own agent switches (``Project.ai_settings["agents"]``)."""
    raw = (getattr(project, "ai_settings", None) or {}).get(PROJECT_AGENTS_KEY)
    return raw if isinstance(raw, dict) else {}


def project_agents_enabled(project) -> bool:
    """Whether proactive agents may run in ``project`` at all.

    A project admin's master switch; absent means on, so a project created
    before this setting existed keeps its agents.
    """
    return project_agent_settings(project).get("enabled") is not False


def project_disabled_builtins(project) -> list[str]:
    """The built-ins a project admin has switched off in ``project``."""
    raw = project_agent_settings(project).get("disabled")
    if not isinstance(raw, list):
        return []
    return [key for key in raw if isinstance(key, str)]


def builtin_available(workspace, project, key: str) -> bool:
    """Whether built-in ``key`` may run here: listed by the workspace, not
    switched off for ``project``, and agents are on for both."""
    if key not in BUILTIN_AGENTS:
        return False
    if not workspace_master_enabled(workspace):
        return False
    if key in disabled_builtins(workspace):
        return False
    if project is not None:
        if not project_agents_enabled(project):
            return False
        if key in project_disabled_builtins(project):
            return False
    return True


def workspace_master_enabled(workspace) -> bool:
    """The workspace master switch (the runner's own kill switch).

    Imported here, not re-implemented, so a built-in and a plain rule can never
    disagree about whether an admin switched agents off.
    """
    from plane.utils.copilot_agent_runner import agents_enabled

    return agents_enabled(workspace)


def builtin_seed(key: str, *, project=None, options: dict | None = None, timezone: str | None = None) -> dict:
    """The field values that turn built-in ``key`` into a rule.

    Returns ``{}`` for an unknown key. ``allowed_tools`` is a catalogue entry, or
    ``None`` for "every write tool": only the mutating tier, minus the
    destructive one, is ever a valid entry (the API enforces the same rule, and
    ``plane.utils.copilot_agent_runner.default_allowed_tools`` resolves a
    ``None``). The project filter is set so a project-scoped built-in only fires
    there. ``timezone`` is the owner's, so "09:00" is where they are.
    """
    agent = BUILTIN_AGENTS.get(key)
    if agent is None:
        return {}
    options = options if isinstance(options, dict) else {}
    trigger_config = dict(agent.trigger_config)
    if timezone:
        trigger_config["timezone"] = timezone
    if key == "weekly_digest":
        # A person may want their digest every day instead of once a week; the
        # cron switches with the frequency, and the timezone/time of day are
        # still theirs to choose.
        frequency = digest_frequency(options)
        trigger_config["cron"] = DIGEST_CRONS[frequency]
        trigger_config["digest"] = frequency
    if project is not None:
        trigger_config = {**trigger_config, "filters": {"project_id": str(project.id)}}
    # The person's own choices, kept beside the trigger so their card can show
    # them ("after 3 quiet days") and a later edit need not parse the sentence.
    chosen = chosen_options(agent, options)
    if chosen:
        trigger_config["options"] = chosen
    return {
        "builtin_key": key,
        "name": agent.name,
        "instruction": render_instruction(agent, options),
        "trigger_type": agent.trigger_type,
        "trigger_config": trigger_config,
        "allowed_tools": list(agent.allowed_tools),
        "enabled": True,
    }
