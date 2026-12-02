"""Deterministic verification (spec section 4.7, ADR-004).

Built from hand-made page states rather than a browser: a check is a
comparison between two snapshots, and constructing the two directly is both
faster and far clearer about what is being compared. The browser end of it,
waiting for a page to stop moving, is tested separately against real pages.
"""

from pathlib import Path
from typing import Any

import pytest

from app.agent.browser.driver import ActionResult
from app.agent.perception.dom_extractor import MASK, BoundingBox, ElementInfo
from app.agent.perception.state import PageState, ScrollState
from app.agent.planner.schema import Decision
from app.agent.verification.verifier import STORED_AS, Check, DeterministicVerifier
from app.domain.enums import VerificationMethod

VERIFIER = DeterministicVerifier()


def element(
    index: int = 0,
    *,
    name: str = "From",
    tag: str = "input",
    text: str = "",
    value: str | None = "",
    input_type: str | None = "text",
    role: str | None = None,
    checked: bool | None = None,
    selected: bool | None = None,
    expanded: bool | None = None,
    css_path: str = "#from",
) -> ElementInfo:
    return ElementInfo(
        index=index,
        tag=tag,
        name=name,
        text=text,
        value=value,
        input_type=input_type,
        role=role,
        checked=checked,
        selected=selected,
        expanded=expanded,
        css_path=css_path,
        bbox=BoundingBox(x=0, y=0, width=50, height=20),
        in_viewport=True,
    )


def page(
    *elements: ElementInfo,
    url: str = "https://skyfare.test/search",
    summary: str = "",
    dom_hash: str = "aaaa",
    tabs: list[str] | None = None,
    active: str = "t1",
    scroll_y: int = 0,
) -> PageState:
    return PageState(
        url=url,
        title="SkyFare",
        tabs=tabs if tabs is not None else ["t1"],
        active_tab_id=active,
        elements=list(elements),
        summary_text=summary or " ".join(e.name for e in elements),
        dom_hash=dom_hash,
        scroll=ScrollState(y=scroll_y, max_y=2000),
    )


def decision(
    action: str = "click",
    *,
    outcome: str = "dom_changed",
    value: str = "",
    target_index: int | None = 0,
    decision_value: str | None = None,
    tab_id: str | None = None,
) -> Decision:
    payload: dict[str, Any] = {
        "action": action,
        "reasoning": "because",
        "expectedOutcome": {"type": outcome, "value": value},
        "confidence": 0.9,
    }
    if tab_id is not None:
        payload["tabId"] = tab_id
    if target_index is not None:
        payload["targetIndex"] = target_index
    if decision_value is not None:
        payload["value"] = decision_value
    if action == "done":
        payload["finalAnswer"] = "done"
    return Decision.model_validate(payload)


def ran(*, ok: bool = True, extracted: str | None = None) -> ActionResult:
    return ActionResult(
        ok=ok,
        duration_ms=10,
        url_before="https://skyfare.test/search",
        url_after="https://skyfare.test/search",
        extracted=extracted,
    )


async def verify(decided: Decision, before: PageState, after: PageState, **kwargs: Any) -> Any:
    return await VERIFIER.check(decided, before, after, ran(**kwargs))


# --------------------------------------------------------- one check each


async def test_url_contains_passes_when_it_does() -> None:
    verdict = await verify(
        decision(outcome="url_contains", value="/results"),
        page(),
        page(url="https://skyfare.test/results?from=DEL"),
    )

    assert verdict.ok is True
    assert verdict.method is VerificationMethod.URL_CONTAINS
    assert verdict.actual["check"] == Check.URL_CONTAINS.value


async def test_url_contains_fails_when_it_does_not() -> None:
    verdict = await verify(
        decision(outcome="url_contains", value="/results"),
        page(),
        page(url="https://skyfare.test/search"),
    )

    assert verdict.ok is False
    assert "/results" in verdict.detail


async def test_url_changed_passes_when_the_page_moved() -> None:
    verdict = await verify(
        decision(action="go_back", outcome="url_contains", value="", target_index=None),
        page(url="https://skyfare.test/results"),
        page(url="https://skyfare.test/search"),
    )

    assert verdict.ok is True
    assert verdict.actual["check"] == Check.URL_CHANGED.value


async def test_url_changed_fails_when_it_did_not() -> None:
    verdict = await verify(
        decision(action="go_back", outcome="url_contains", value="", target_index=None),
        page(url="https://skyfare.test/search"),
        page(url="https://skyfare.test/search"),
    )

    assert verdict.ok is False


async def test_element_visible_finds_by_name_text_or_role() -> None:
    after = page(
        element(0, name="Search flights", tag="button"),
        element(1, name="", text="28 flights found", tag="div"),
        element(2, name="", tag="div", role="alert"),
    )

    for wanted in ("Search flights", "28 flights", "alert"):
        verdict = await verify(decision(outcome="element_visible", value=wanted), page(), after)
        assert verdict.ok is True, wanted


async def test_element_visible_fails_when_it_is_absent() -> None:
    verdict = await verify(
        decision(outcome="element_visible", value="Book now"),
        page(),
        page(element(0, name="Search flights")),
    )

    assert verdict.ok is False
    assert verdict.actual["found"] is None


async def test_text_present_passes_and_fails() -> None:
    after = page(element(0, name="Result", text="Cheapest fare 4,810"))

    assert (await verify(decision(outcome="text_present", value="4,810"), page(), after)).ok
    assert not (await verify(decision(outcome="text_present", value="9,999"), page(), after)).ok


async def test_value_equals_rereads_the_field() -> None:
    before = page(element(0, name="From", value=""))
    after = page(element(0, name="From", value="Delhi"))

    verdict = await verify(
        decision(action="type", outcome="value_equals", value="Delhi", decision_value="Delhi"),
        before,
        after,
    )

    assert verdict.ok is True
    assert verdict.actual["value"] == "Delhi"


async def test_value_equals_fails_on_the_wrong_value() -> None:
    before = page(element(0, name="From", value=""))
    after = page(element(0, name="From", value="Delh"))

    verdict = await verify(
        decision(action="type", outcome="value_equals", value="Delhi", decision_value="Delhi"),
        before,
        after,
    )

    assert verdict.ok is False
    assert "'Delh'" in verdict.detail


async def test_value_equals_finds_the_field_again_after_a_reorder() -> None:
    before = page(element(0, name="From", css_path="#from"))
    # Re-perceiving assigns indices fresh, so the field the action targeted is
    # now at a different index. Matching on the index would check the wrong one.
    after = page(
        element(0, name="Promo code", css_path="#promo"),
        element(1, name="From", value="Delhi", css_path="#from"),
    )

    verdict = await verify(
        decision(action="type", outcome="value_equals", value="Delhi", decision_value="Delhi"),
        before,
        after,
    )

    assert verdict.ok is True


async def test_a_masked_field_cannot_be_compared_and_is_taken_on_trust() -> None:
    before = page(element(0, name="Password", value="", input_type="password"))
    after = page(element(0, name="Password", value=MASK, input_type="password"))

    verdict = await verify(
        decision(action="type", outcome="value_equals", value="hunter2", decision_value="hunter2"),
        before,
        after,
    )

    # The collector masks secrets at source, so the real value is not here to
    # compare and never will be. Failing every password field instead would
    # make the agent unable to log in to anything.
    assert verdict.ok is True
    assert verdict.actual["masked"] is True


async def test_value_equals_fails_when_the_field_has_gone() -> None:
    verdict = await verify(
        decision(action="type", outcome="value_equals", value="Delhi", decision_value="Delhi"),
        page(element(0, name="From")),
        page(),
    )

    assert verdict.ok is False
    assert verdict.actual["found"] is None


async def test_dom_changed_compares_the_hash() -> None:
    assert (await verify(decision(), page(dom_hash="aaaa"), page(dom_hash="bbbb"))).ok is True
    assert (await verify(decision(), page(dom_hash="aaaa"), page(dom_hash="aaaa"))).ok is False


async def test_dom_changed_also_accepts_a_navigation() -> None:
    # A click that navigates has done something, even to a page whose element
    # list happens to hash the same.
    verdict = await verify(
        decision(),
        page(url="https://skyfare.test/a", dom_hash="aaaa"),
        page(url="https://skyfare.test/b", dom_hash="aaaa"),
    )

    assert verdict.ok is True
    assert verdict.actual["urlChanged"] is True


async def test_new_tab_opened_counts_tabs() -> None:
    assert (
        await verify(decision(outcome="new_tab_opened"), page(tabs=["t1"]), page(tabs=["t1", "t2"]))
    ).ok is True
    assert (
        await verify(decision(outcome="new_tab_opened"), page(tabs=["t1"]), page(tabs=["t1"]))
    ).ok is False


async def test_a_new_tab_is_verified_by_the_registry_not_by_the_url() -> None:
    """The planner's own expectation does not get a say here.

    A ``new_tab`` that never opened leaves the old tab active, and if that tab
    was already on the right host a declared ``url_contains`` passes on a page
    the action never reached. Counting tabs cannot be fooled that way.
    """
    verdict = await verify(
        decision("new_tab", outcome="url_contains", value="skyfare.test"),
        page(tabs=["t1"]),
        page(tabs=["t1"]),
    )

    assert verdict.ok is False
    assert verdict.actual["check"] == Check.NEW_TAB_OPENED.value


async def test_switching_tabs_is_verified_by_the_active_tab() -> None:
    passed = await verify(
        decision("switch_tab", tab_id="t2"),
        page(tabs=["t1", "t2"], active="t1"),
        page(tabs=["t1", "t2"], active="t2"),
    )
    failed = await verify(
        decision("switch_tab", tab_id="t2"),
        page(tabs=["t1", "t2"], active="t1"),
        page(tabs=["t1", "t2"], active="t1"),
    )

    assert passed.ok is True
    assert passed.actual["check"] == Check.ACTIVE_TAB_CHANGED.value
    assert passed.actual["after"] == "t2"
    assert failed.ok is False


async def test_closing_a_background_tab_still_verifies() -> None:
    """Counted rather than compared to the active tab.

    Closing a tab the agent was not looking at leaves the active tab alone, so
    an "active tab changed" check would fail a close that worked.
    """
    verdict = await verify(
        decision("close_tab", tab_id="t2"),
        page(tabs=["t1", "t2"], active="t1"),
        page(tabs=["t1"], active="t1"),
    )

    assert verdict.ok is True
    assert verdict.actual["check"] == Check.TAB_CLOSED.value


async def test_the_three_tab_checks_store_as_one_method() -> None:
    """One storable method per family, with the detail in ``actual``.

    Spec section 4.5 gives six outcome types and the column holds one of them.
    Widening the enum to carry a distinction that belongs in JSON would mean a
    migration for every check added afterwards.
    """
    for check in (Check.NEW_TAB_OPENED, Check.ACTIVE_TAB_CHANGED, Check.TAB_CLOSED):
        assert STORED_AS[check] is VerificationMethod.NEW_TAB_OPENED


async def test_element_state_notices_a_checkbox_flipping() -> None:
    before = page(element(0, name="Non-stop only", input_type="checkbox", checked=False))
    after = page(element(0, name="Non-stop only", input_type="checkbox", checked=True))

    verdict = await verify(decision(), before, after)

    assert verdict.ok is True
    assert verdict.actual["check"] == Check.ELEMENT_STATE.value


async def test_element_state_fails_when_the_control_did_not_move() -> None:
    same = page(element(0, name="Non-stop only", input_type="checkbox", checked=False))

    verdict = await verify(decision(), same, same)

    assert verdict.ok is False


async def test_a_disclosure_toggle_is_verified_by_its_flag() -> None:
    # `expanded` is not part of the DOM hash, so dom_changed would call this a
    # failure even though the click did exactly what it was meant to.
    before = page(element(0, name="More filters", tag="button", expanded=False))
    after = page(element(0, name="More filters", tag="button", expanded=True))

    verdict = await verify(decision(), before, after)

    assert verdict.ok is True
    assert verdict.actual["after"]["expanded"] is True


# ------------------------------------------------------- defaults by action


async def test_navigate_defaults_to_the_host_when_nothing_useful_was_asked() -> None:
    verdict = await verify(
        decision(
            action="navigate",
            outcome="url_contains",
            value="",
            target_index=None,
            decision_value="https://skyfare.test/results",
        ),
        page(url="about:blank"),
        page(url="https://skyfare.test/results"),
    )

    assert verdict.ok is True
    assert verdict.expected["value"] == "skyfare.test"


async def test_type_defaults_to_the_value_that_was_typed() -> None:
    verdict = await verify(
        decision(action="type", outcome="text_present", value="", decision_value="Delhi"),
        page(element(0, name="From", value="")),
        page(element(0, name="From", value="Delhi")),
    )

    assert verdict.ok is True
    assert verdict.expected["check"] == Check.VALUE_EQUALS.value


async def test_select_defaults_to_the_value_that_was_chosen() -> None:
    verdict = await verify(
        decision(action="select", outcome="element_visible", value="", decision_value="Economy"),
        page(element(0, name="Cabin", tag="select", value="")),
        page(element(0, name="Cabin", tag="select", value="Economy")),
    )

    assert verdict.ok is True
    assert verdict.expected["check"] == Check.VALUE_EQUALS.value


async def test_click_defaults_to_something_having_changed() -> None:
    verdict = await verify(
        decision(action="click", outcome="text_present", value=""),
        page(dom_hash="aaaa"),
        page(dom_hash="bbbb"),
    )

    assert verdict.ok is True
    assert verdict.expected["check"] == Check.DOM_CHANGED.value


async def test_scroll_is_verified_by_the_scroll_position() -> None:
    moved = await verify(
        decision(action="scroll", target_index=None), page(scroll_y=0), page(scroll_y=600)
    )
    stuck = await verify(
        decision(action="scroll", target_index=None), page(scroll_y=0), page(scroll_y=0)
    )

    assert moved.ok is True
    assert moved.actual["after"] == 600
    # A scroll at the bottom of the page moves nothing, and the planner needs
    # to know that rather than being told it worked.
    assert stuck.ok is False


async def test_extract_is_verified_by_getting_something_back() -> None:
    full = await verify(
        decision(action="extract", target_index=None), page(), page(), extracted="4,810"
    )
    empty = await verify(
        decision(action="extract", target_index=None), page(), page(), extracted="   "
    )

    assert full.ok is True
    assert full.actual["characters"] == 5
    assert empty.ok is False


async def test_done_always_passes() -> None:
    verdict = await verify(
        decision(action="done", target_index=None), page(dom_hash="aaaa"), page(dom_hash="aaaa")
    )

    assert verdict.ok is True
    assert verdict.actual["action"] == "done"


# ---------------------------------------------------------------- storage


@pytest.mark.parametrize("check", list(Check))
def test_every_check_maps_to_a_storable_method(check: Check) -> None:
    # verifications.verification_method is a Postgres enum of the six section
    # 4.5 outcome types. A check that has nowhere to be stored cannot be run.
    assert STORED_AS[check] in set(VerificationMethod)


async def test_the_verdict_records_what_was_compared() -> None:
    verdict = await verify(
        decision(outcome="url_contains", value="/results"),
        page(),
        page(url="https://skyfare.test/results"),
    )

    assert verdict.expected["type"] == "url_contains"
    assert verdict.expected["value"] == "/results"
    assert verdict.actual["url"] == "https://skyfare.test/results"
    assert verdict.detail


def test_the_verifier_never_reaches_for_a_model() -> None:
    """ADR-004, enforced rather than asserted in prose.

    The model proposes actions. A model that is wrong about what a click did
    is exactly the model that will say confidently that it worked, so it must
    not also be the thing that decides whether it did.
    """
    import app.agent.verification.verifier as module

    text = Path(module.__file__ or "").read_text(encoding="utf-8")

    assert "llm" not in text.lower().replace("llm_", "")
    assert "app.agent.llm" not in text


# ------------------------------------------------------------------ loose names


def _named(index: int, name: str, placeholder: str | None = None) -> ElementInfo:
    return ElementInfo(
        index=index,
        tag="input",
        name=name,
        placeholder=placeholder,
        bbox=BoundingBox(x=0, y=0, width=10, height=10),
        in_viewport=True,
    )


def test_a_planner_description_finds_the_control_the_page_calls_something_else() -> None:
    from app.agent.verification.verifier import _find

    state = PageState(url="https://x.test/", elements=[_named(3, "Search here...")])

    assert _find(state, "search input field") is not None


def test_every_meaningful_word_must_match() -> None:
    from app.agent.verification.verifier import _find

    state = PageState(url="https://x.test/", elements=[_named(3, "Search")])

    assert _find(state, "search results") is None


def test_an_input_description_does_not_match_a_button() -> None:
    from app.agent.verification.verifier import _find

    button = ElementInfo(
        index=5,
        tag="button",
        name="Search",
        bbox=BoundingBox(x=0, y=0, width=10, height=10),
        in_viewport=True,
    )
    state = PageState(url="https://x.test/", elements=[button])

    assert _find(state, "search input field") is None


def test_a_described_input_matches_when_half_the_meaningful_words_do() -> None:
    from app.agent.verification.verifier import _find

    field = _named(88, "Search here...", "Search here...")
    state = PageState(url="https://x.test/", elements=[field])

    assert _find(state, "Search input field for internships") is field


def test_naming_only_a_kind_of_control_matches_any_visible_one() -> None:
    from app.agent.verification.verifier import _find

    field = _named(88, "Search here...")
    state = PageState(url="https://x.test/", elements=[field])

    assert _find(state, "input") is field
    assert _find(PageState(url="https://x.test/", elements=[]), "input") is None


# ------------------------------------------------------------------ weak expectations


def _click(target: str, outcome_type: str, value: str) -> Any:
    from app.agent.planner.schema import Decision

    return Decision.model_validate(
        {
            "action": "click",
            "targetIndex": 0,
            "target": target,
            "expectedOutcome": {"type": outcome_type, "value": value},
        }
    )


def test_a_fragment_of_the_goal_is_not_held_against_the_page() -> None:
    from app.agent.verification.verifier import DeterministicVerifier
    from app.domain.enums import VerificationMethod

    expectation = DeterministicVerifier()._expectation(_click("Next", "element_visible", "7"))

    assert expectation.type is VerificationMethod.DOM_CHANGED


def test_closing_a_popup_is_verified_by_the_page_changing() -> None:
    from app.agent.verification.verifier import DeterministicVerifier
    from app.domain.enums import VerificationMethod

    expectation = DeterministicVerifier()._expectation(
        _click("close confirmation modal", "text_present", "Mathura to Delhi")
    )

    assert expectation.type is VerificationMethod.DOM_CHANGED


def test_a_real_expectation_is_left_alone() -> None:
    from app.agent.verification.verifier import DeterministicVerifier
    from app.domain.enums import VerificationMethod

    expectation = DeterministicVerifier()._expectation(
        _click("Search flights", "url_contains", "/results")
    )

    assert expectation.type is VerificationMethod.URL_CONTAINS


# ------------------------------------------------------------------ autocomplete choice


def test_choosing_a_suggestion_is_verified_by_the_field_that_now_holds_it() -> None:
    from app.agent.planner.schema import Decision
    from app.agent.verification.verifier import _value_equals

    suggestion = ElementInfo(
        index=10,
        tag="li",
        name="NEW DELHI - NDLS",
        bbox=BoundingBox(x=0, y=0, width=10, height=10),
        in_viewport=True,
    )
    field = ElementInfo(
        index=9,
        tag="input",
        name="To",
        value="NEW DELHI - NDLS(NEW DELHI)",
        bbox=BoundingBox(x=0, y=0, width=10, height=10),
        in_viewport=True,
    )
    decision = Decision.model_validate(
        {
            "action": "click",
            "targetIndex": 10,
            "target": "NEW DELHI - NDLS",
            "expectedOutcome": {"type": "value_equals", "value": "NEW DELHI - NDLS (NEW DELHI)"},
        }
    )
    before = PageState(url="https://x.test/", elements=[field, suggestion])
    after = PageState(url="https://x.test/", elements=[field])  # the list closed

    outcome = _value_equals(decision, before, after, "NEW DELHI - NDLS (NEW DELHI)")

    assert outcome.ok


def test_a_field_with_the_wrong_value_still_fails() -> None:
    from app.agent.planner.schema import Decision
    from app.agent.verification.verifier import _value_equals

    field = ElementInfo(
        index=9,
        tag="input",
        name="To",
        value="MATHURA JN - MTJ",
        bbox=BoundingBox(x=0, y=0, width=10, height=10),
        in_viewport=True,
    )
    decision = Decision.model_validate(
        {
            "action": "type",
            "targetIndex": 9,
            "target": "To",
            "value": "DELHI",
            "expectedOutcome": {"type": "value_equals", "value": "DELHI"},
        }
    )
    state = PageState(url="https://x.test/", elements=[field])

    assert not _value_equals(decision, state, state, "DELHI").ok


# ------------------------------------------------------- a type step's forecast


def _typing(outcome: str, value: str, *, press_enter: bool = False) -> Decision:
    typed = decision(action="type", outcome=outcome, value=value, decision_value="Delhi")
    return typed.model_copy(update={"press_enter": press_enter})


async def test_a_url_forecast_on_a_type_step_does_not_fail_text_that_went_in() -> None:
    """The planner forecast the search URL; typing only puts Delhi in the field."""
    verdict = await verify(
        _typing("url_contains", "to=Delhi"),
        page(element(0, name="Where to?", value="")),
        page(element(0, name="Where to?", value="Delhi")),
    )

    assert verdict.ok is True
    assert verdict.actual["check"] == Check.VALUE_EQUALS.value


async def test_a_url_forecast_that_comes_true_is_still_what_is_recorded() -> None:
    verdict = await verify(
        _typing("url_contains", "q=Delhi", press_enter=True),
        page(element(0, name="Search", value="")),
        page(element(0, name="Search", value="Delhi"), url="https://skyfare.test/?q=Delhi"),
    )

    assert verdict.ok is True
    assert verdict.actual["check"] == Check.URL_CONTAINS.value


async def test_a_missed_forecast_with_nothing_typed_still_fails() -> None:
    verdict = await verify(
        _typing("url_contains", "to=Delhi"),
        page(element(0, name="Where to?", value="")),
        page(element(0, name="Where to?", value="")),
    )

    assert verdict.ok is False
    assert verdict.actual["check"] == Check.VALUE_EQUALS.value


async def test_enter_that_moved_the_page_counts_when_the_search_box_is_gone() -> None:
    verdict = await verify(
        _typing("url_contains", "to=Delhi", press_enter=True),
        page(element(0, name="Where to?", value="")),
        page(url="https://skyfare.test/explore"),
    )

    assert verdict.ok is True
    assert verdict.actual["check"] == Check.URL_CHANGED.value


@pytest.mark.parametrize(
    ("outcome", "value"),
    [
        ("value_equals", "Delhi"),
        ("element_visible", "Delhi results"),
        ("text_present", "Flights to Delhi"),
    ],
)
async def test_enter_that_opened_another_page_counts_whatever_was_declared(
    outcome: str, value: str
) -> None:
    """A Wikipedia search judged by value_equals failed on the article it opened."""
    verdict = await verify(
        _typing(outcome, value, press_enter=True),
        page(element(0, name="Search Wikipedia", value=""), url="https://www.wikipedia.org/"),
        page(url="https://en.wikipedia.org/wiki/Delhi"),
    )

    assert verdict.ok is True
    assert verdict.actual["check"] == Check.URL_CHANGED.value


async def test_text_that_went_in_still_counts_when_enter_left_the_page_where_it_was() -> None:
    verdict = await verify(
        _typing("text_present", "Flights to Delhi", press_enter=True),
        page(element(0, name="Where to?", value="")),
        page(element(0, name="Where to?", value="Delhi")),
    )

    assert verdict.ok is True
    assert verdict.actual["check"] == Check.VALUE_EQUALS.value


async def test_a_declared_value_that_did_not_go_in_fails_when_enter_moved_nothing() -> None:
    verdict = await verify(
        _typing("value_equals", "Delhi", press_enter=True),
        page(element(0, name="Where to?", value="")),
        page(element(0, name="Where to?", value="")),
    )

    assert verdict.ok is False


async def test_without_enter_a_page_that_moved_does_not_vouch_for_the_typing() -> None:
    verdict = await verify(
        _typing("value_equals", "Delhi"),
        page(element(0, name="Where to?", value="")),
        page(url="https://skyfare.test/explore"),
    )

    assert verdict.ok is False


async def test_text_typed_into_the_popup_a_combobox_opened_counts() -> None:
    """The targeted field stays empty; the popup's own input holds the text."""
    before = page(element(0, name="Where to?", value="", css_path="#to"))
    after = page(
        element(0, name="Where to?", value="", css_path="#to"),
        element(1, name="Where else?", value="Delhi", css_path="#popup"),
    )

    verdict = await verify(_typing("value_equals", "Delhi"), before, after)

    assert verdict.ok is True


async def test_a_field_that_already_held_the_text_is_no_evidence() -> None:
    before = page(
        element(0, name="Where to?", value="", css_path="#to"),
        element(1, name="Recent", value="Delhi", css_path="#recent"),
    )

    verdict = await verify(_typing("value_equals", "Delhi"), before, before)

    assert verdict.ok is False


CODE = "def solve(a, b):\n    return a + b\n\nprint(solve(1, 2))"


async def test_code_typed_into_an_editor_is_verified_by_seeing_it_on_the_page() -> None:
    editor = element(0, tag="div", name="Code editor", value="")
    shown = page(editor).model_copy(
        update={"text": "Two Sum  def solve(a, b):  return a + b  print(solve(1, 2))"}
    )

    seen = await verify(
        decision(action="type", outcome="value_equals", value=CODE, decision_value=CODE),
        page(editor),
        shown,
    )
    missing = await verify(
        decision(action="type", outcome="value_equals", value=CODE, decision_value=CODE),
        page(editor),
        page(editor),
    )

    assert seen.ok is True
    assert missing.ok is False


@pytest.mark.parametrize("confirmed", [True, False])
async def test_disappearing_autocomplete_option_checks_the_selected_result(confirmed: bool) -> None:
    before = page(
        element(
            0,
            tag="li",
            role="option",
            name="Polaris School of Technology",
            selected=False,
            css_path="#suggestion",
        )
    )
    after = page(
        element(
            3,
            name="Drop-off location",
            value="Polaris School of Technology" if confirmed else "",
            css_path="#destination",
        ),
        summary='Drop-off location value="Polaris School of Technology"'
        if confirmed
        else "Drop-off location",
    )
    verdict = await verify(
        decision(outcome="text_present", value="Polaris School of Technology"), before, after
    )
    assert verdict.ok is confirmed
    assert verdict.actual["check"] == Check.TEXT_PRESENT.value
