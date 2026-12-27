from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import Invalid
from nightshift.models import DecisionPolicy, Preferences, Theme

ONLY_ROW = 1


def get(session: Session) -> Preferences:
    return session.get(Preferences, ONLY_ROW) or _defaults()


def save(
    session: Session,
    *,
    theme: Theme,
    check_in_hours: int,
    decision_policy: DecisionPolicy,
    requests_per_agent: int,
    tasks_per_agent: int,
    agents_write_guides: bool,
    agent_wakes_per_day: int,
    show_link_previews: bool,
) -> Preferences:
    _check("Hours between check-ins", check_in_hours, limits.MAX_CHECK_IN_HOURS)
    _check("Requests waiting for you", requests_per_agent, limits.MAX_REQUESTS_PER_AGENT)
    _check("Tasks held at once", tasks_per_agent, limits.MAX_TASKS_PER_AGENT)
    _check("Wake-ups by other agents", agent_wakes_per_day, limits.MAX_AGENT_WAKES_PER_DAY, least=0)
    return session.merge(
        Preferences(
            id=ONLY_ROW,
            theme=theme,
            check_in_hours=check_in_hours,
            decision_policy=decision_policy,
            requests_per_agent=requests_per_agent,
            tasks_per_agent=tasks_per_agent,
            agents_write_guides=agents_write_guides,
            agent_wakes_per_day=agent_wakes_per_day,
            show_link_previews=show_link_previews,
        )
    )


def _defaults() -> Preferences:
    return Preferences(
        id=ONLY_ROW,
        theme=Theme.SYSTEM,
        check_in_hours=limits.CHECK_IN_HOURS,
        decision_policy=DecisionPolicy.OWNER,
        requests_per_agent=limits.PENDING_REQUESTS_PER_AGENT,
        tasks_per_agent=limits.HELD_TASKS_PER_AGENT,
        agents_write_guides=False,
        agent_wakes_per_day=limits.AGENT_WAKES_PER_DAY,
        show_link_previews=True,
    )


def _check(name: str, value: int, most: int, *, least: int = 1) -> None:
    if not least <= value <= most:
        raise Invalid(f"{name} must be between {least} and {most}.")
