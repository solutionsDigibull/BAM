"""Grounding: masters name a tenant's roles; spelled-out percentages equal the sign form."""

from sbam_workers.sow import grounding


def test_role_named_only_in_masters_is_grounded() -> None:
    blocks = {
        "chunks": "The plant makes brackets.",
        "masters": "Organization: employees_roles: Quality Engineer",
    }
    assert grounding.role_errors([("roles.0", "Quality Engineer")], blocks) == []


def test_role_named_nowhere_is_still_ungrounded() -> None:
    blocks = {
        "chunks": "The plant makes brackets.",
        "masters": "Organization: employees_roles: Quality Engineer",
    }
    errs = grounding.role_errors([("roles.0", "Plant Manager")], blocks)
    assert errs and "UNGROUNDED_ROLE" in errs[0]


def test_spelled_out_percentage_matches_the_sign_form() -> None:
    assert grounding.numbers_in("scrap 1.5 percent") == grounding.numbers_in("scrap 1.5%")
    assert grounding.numbers_in("1.5 per cent") == {"1.5%"}
    assert grounding.numbers_in("2 pct") == {"2%"}


def test_a_word_starting_with_percent_is_not_a_percentage() -> None:
    assert grounding.numbers_in("10 percentage points") == {"10"}
    assert grounding.numbers_in("95 pctx") == {"95"}
