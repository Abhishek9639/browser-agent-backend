"""One perception pass: look, summarise, hash (spec section 4.6)."""

from typing import Protocol

from playwright.async_api import Error as PlaywrightError

from app.agent.browser.scroller import METRICS_JS
from app.agent.perception.dom_extractor import (
    DEFAULT_TIMEOUT_MS,
    PageNotReadyError,
    extract,
    modal_scope_source,
)
from app.agent.perception.state import PageState, ScrollState, compute_dom_hash
from app.agent.perception.summarizer import SUMMARY_TOKEN_BUDGET, build_header, build_summary
from app.core.logging import get_logger

__all__ = ["TabSource", "perceive"]

logger = get_logger(__name__)

# Page metrics in one round trip. Doing these as separate evaluate calls would
# be three crossings of the process boundary per step.
_METRICS = (
    "() => { const m = ("
    + METRICS_JS
    + ")(); const modal = ("
    + modal_scope_source()
    + ")(document); return {"
    + " modalOpen: !!modal, modalText: modal ? modal.innerText.slice(0, 4000) : '',"
    + " url: location.href,"
    + " title: document.title,"
    + " scrollY: m[0],"
    + ' text: ((document.body && document.body.innerText) || "").slice(0, 4000),'
    + " maxScrollY: m[1] }; }"
)


class TabSource(Protocol):
    """What perception needs to know about tabs.

    A protocol rather than the driver itself, so the loop can be exercised
    against a fake without a browser.
    """

    @property
    def tab_ids(self) -> list[str]: ...

    @property
    def active_tab_id(self) -> str: ...

    @property
    def tab_labels(self) -> dict[str, str]: ...


def _frame_urls(page: object) -> list[str]:
    """Every frame's URL, main frame first.

    Guarded because the loop is also driven against fakes that have no frames
    at all, and perception must not become browser-only to report this.
    """
    frames = getattr(page, "frames", None)
    if not frames:
        return []
    return [str(frame.url) for frame in frames if getattr(frame, "url", None)]


async def perceive(
    page: object,
    session: TabSource | None = None,
    *,
    token_budget: int = SUMMARY_TOKEN_BUDGET,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> PageState:
    """Read the page and build the state the planner will see.

    The ordering matters: elements are collected first, because collecting
    stamps the DOM, and everything afterwards refers to those indices.
    """
    elements = await extract(page, timeout_ms=timeout_ms)  # type: ignore[arg-type]
    try:
        metrics = await page.evaluate(_METRICS)  # type: ignore[attr-defined]
    except PlaywrightError as exc:
        # The same navigation that can catch the collector can land between it
        # and this read, and it is the same condition: wait and look again.
        message = str(exc).splitlines()[0]
        raise PageNotReadyError(f"Could not read the page: {message}") from exc

    tabs = list(session.tab_ids) if session else []
    active = session.active_tab_id if session else "main"
    labels = dict(session.tab_labels) if session else {}
    if active:
        # The manager only learns a tab's title when that tab is perceived,
        # so its label for the active tab is one pass behind. This pass has
        # the current title in hand, so use it.
        labels[active] = metrics["title"] or metrics["url"]

    frame_urls = _frame_urls(page)
    header = build_header(
        url=metrics["url"],
        frame_urls=frame_urls,
        title=metrics["title"],
        tabs=tabs,
        tab_labels=labels,
        active_tab_id=active,
        scroll_y=metrics["scrollY"],
        scroll_max_y=metrics["maxScrollY"],
    )
    summary = build_summary(elements, header, token_budget=token_budget)

    state = PageState(
        url=metrics["url"],
        frame_urls=frame_urls,
        title=metrics["title"],
        tabs=tabs,
        tab_labels=labels,
        active_tab_id=active,
        scroll=ScrollState(y=metrics["scrollY"], max_y=metrics["maxScrollY"]),
        elements=elements,
        summary_text=summary,
        # Also included in bounded, untrusted planner context so static
        # confirmations and result prices can inform the next decision.
        text=metrics.get("text", ""),
        modal_open=metrics.get("modalOpen", False),
        modal_text=metrics.get("modalText", ""),
        dom_hash=compute_dom_hash(metrics["url"], elements),
    )

    logger.debug(
        "perceived",
        elements=len(elements),
        summary_chars=len(summary),
        dom_hash=state.dom_hash,
    )
    return state
