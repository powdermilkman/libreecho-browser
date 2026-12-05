"""Which page-session steps need the person's OK first."""

from browse import risky


def info(label="", submits=False, form=None):
    return {"label": label, "submits": submits, "form": form}


def test_sending_a_form_needs_an_ok():
    assert risky(info("Place order", True, {"method": "post", "search": False}), "click")
    assert risky(info("Continue", True, {"method": "post", "search": False}), "click")


def test_searches_and_plain_links_dont():
    assert risky(info("Search", True, {"method": "get", "search": True}), "click") is None
    assert risky(info("About us"), "click") is None
    assert risky(info(form={"method": "get", "search": True}), "type", enter=True) is None


def test_outward_buttons_need_an_ok_even_outside_forms():
    for label in ("Buy now", "Add to cart", "Send", "Post", "Delete", "Subscribe", "Upvote"):
        assert risky(info(label), "click"), label


def test_enter_in_a_posted_form_needs_an_ok():
    assert risky(info(form={"method": "post", "search": False}), "type", enter=True)
    assert risky(info(form={"method": "post", "search": False}), "type") is None
