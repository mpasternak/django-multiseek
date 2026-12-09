"""Saved-form ownership, state changes only via POST, validation of form
data before it reaches the session, and a form page without inline
scripts."""

import json
import re
from html.parser import HTMLParser
from unittest import mock

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, RequestFactory
from django.urls import reverse

from multiseek.logic import ParseError, ReportType, StringQueryObject, create_registry
from multiseek.models import SearchForm
from multiseek.views import (
    ERR_FORM_OWNED_BY_OTHER,
    MULTISEEK_SESSION_KEY,
    MULTISEEK_SESSION_KEY_REMOVED,
    OVERWRITE_PROMPT,
    SAVED,
)

from . import multiseek_registry

VALID_FORM = json.dumps(
    {
        "form_data": [
            None,
            {"field": "Title", "operator": "contains", "value": "book", "prev_op": None},
        ]
    }
)
OTHER_FORM = json.dumps({"form_data": [None], "report_type": "1"})


def _user(username, **kw):
    return User.objects.create_user(username, f"{username}@example.com", "pass" + "word", **kw)


def _set_session(client, **values):
    session = client.session
    for key, value in values.items():
        session[key] = value
    session.save()


@pytest.fixture
def owner(db):
    return _user("owner", is_staff=True)


@pytest.fixture
def other(db):
    return _user("other", is_staff=True)


@pytest.fixture
def private_form(owner):
    return SearchForm.objects.create(name="private", owner=owner, public=False, data=VALID_FORM)


# --- 1. load_form: only forms visible to the user ---------------------------


def test_load_form_private_form_of_another_user_is_404(client, other, private_form):
    client.force_login(other)
    _set_session(client, **{MULTISEEK_SESSION_KEY: OTHER_FORM})

    res = client.post(reverse("multiseek:load_form", args=(private_form.pk,)))

    assert res.status_code == 404
    assert client.session[MULTISEEK_SESSION_KEY] == OTHER_FORM


def test_load_form_private_form_anonymous_is_404(client, private_form):
    res = client.post(reverse("multiseek:load_form", args=(private_form.pk,)))
    assert res.status_code == 404
    assert MULTISEEK_SESSION_KEY not in client.session


def test_load_form_own_private_form(client, owner, private_form):
    client.force_login(owner)
    res = client.post(reverse("multiseek:load_form", args=(private_form.pk,)))
    assert res.status_code == 302
    assert res["Location"] == reverse("multiseek:index")
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM


def test_load_form_public_form_of_another_user(client, owner, other):
    sf = SearchForm.objects.create(name="pub", owner=owner, public=True, data=VALID_FORM)
    client.force_login(other)
    res = client.post(reverse("multiseek:load_form", args=(sf.pk,)))
    assert res.status_code == 302
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM


# --- 2. save_form: overwrite only your own form -----------------------------


def _save(client, name, data=VALID_FORM, overwrite=True, public=False):
    res = client.post(
        reverse("multiseek:save_form"),
        {
            "json": data,
            "name": name,
            "overwrite": "true" if overwrite else "false",
            "public": "true" if public else "false",
        },
    )
    assert res.status_code == 200
    return res.json()


def test_save_form_cannot_overwrite_form_of_another_user(client, other, private_form):
    client.force_login(other)
    new_data = json.dumps({"form_data": [None], "report_type": "1"})

    assert _save(client, "private", new_data) == {"result": str(ERR_FORM_OWNED_BY_OTHER)}

    private_form.refresh_from_db()
    assert private_form.data == VALID_FORM
    assert private_form.owner.username == "owner"
    assert private_form.public is False


def test_save_form_owner_overwrites_own_form(client, owner, private_form):
    client.force_login(owner)
    new_data = json.dumps({"form_data": [None], "report_type": "1"})

    assert _save(client, "private", new_data, overwrite=False) == {"result": OVERWRITE_PROMPT}
    assert _save(client, "private", new_data, public=True)["result"] == SAVED

    private_form.refresh_from_db()
    assert private_form.data == new_data
    assert private_form.public is True
    assert private_form.owner == owner


def test_save_form_superuser_overwrite_keeps_owner(client, owner, private_form):
    admin = _user("boss", is_staff=True, is_superuser=True)
    client.force_login(admin)
    new_data = json.dumps({"form_data": [None], "report_type": "1"})

    assert _save(client, "private", new_data)["result"] == SAVED

    private_form.refresh_from_db()
    assert private_form.data == new_data
    assert private_form.owner == owner


def test_save_form_name_taken_concurrently(client, other, private_form):
    """The name was free when checked, but another request saved a form with
    it before our INSERT: the unique constraint fires, no 500."""
    client.force_login(other)
    real_select_for_update = SearchForm.objects.select_for_update
    not_there_yet = mock.MagicMock()
    not_there_yet.filter.return_value.first.return_value = None

    with mock.patch.object(
        SearchForm.objects,
        "select_for_update",
        side_effect=[not_there_yet, real_select_for_update()],
    ):
        assert _save(client, "private") == {"result": str(ERR_FORM_OWNED_BY_OTHER)}

    assert SearchForm.objects.filter(name="private").count() == 1
    private_form.refresh_from_db()
    assert private_form.owner.username == "owner"


def test_save_form_get_does_not_save(client, owner):
    client.force_login(owner)
    res = client.get(reverse("multiseek:save_form"), {"json": VALID_FORM, "name": "x"})
    assert res.status_code == 405
    assert not SearchForm.objects.exists()


# --- 3. default report type: the first one available to the user -----------


def test_default_report_type_skips_private_first_report():
    registry = create_registry(
        None,
        StringQueryObject("foo"),
        report_types=[
            ReportType("secret", "secret", public=False),
            ReportType("list", "list"),
        ],
    )
    request = RequestFactory().get("/")
    request.user = AnonymousUser()

    assert registry.get_report_type({}, request) == "list"
    assert registry.get_report_type({"report_type": "7"}, request) == "list"
    assert registry.get_report_type({"report_type": "0"}, request) == "list"


@pytest.mark.django_db
def test_default_report_type_logged_in_user_gets_first_report(admin_user):
    registry = create_registry(
        None,
        StringQueryObject("foo"),
        report_types=[
            ReportType("secret", "secret", public=False),
            ReportType("list", "list"),
        ],
    )
    request = RequestFactory().get("/")
    request.user = admin_user
    assert registry.get_report_type({}, request) == "secret"


# --- 4. state changes only via POST -----------------------------------------


@pytest.mark.django_db
def test_reset_get_has_no_side_effects(client):
    _set_session(client, **{MULTISEEK_SESSION_KEY: VALID_FORM, MULTISEEK_SESSION_KEY_REMOVED: [1]})

    res = client.get(reverse("multiseek:reset"))

    assert res.status_code == 302
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM
    assert client.session[MULTISEEK_SESSION_KEY_REMOVED] == [1]

    res = client.head(reverse("multiseek:reset"))
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM


@pytest.mark.django_db
def test_reset_post_clears_session(client):
    _set_session(client, **{MULTISEEK_SESSION_KEY: VALID_FORM, MULTISEEK_SESSION_KEY_REMOVED: [1]})
    res = client.post(reverse("multiseek:reset"))
    assert res.status_code == 302
    assert res["Location"] == reverse("multiseek:index")
    assert MULTISEEK_SESSION_KEY not in client.session
    assert MULTISEEK_SESSION_KEY_REMOVED not in client.session


@pytest.mark.django_db
def test_reset_post_requires_csrf_token():
    client = Client(enforce_csrf_checks=True)
    _set_session(client, **{MULTISEEK_SESSION_KEY: VALID_FORM})
    assert client.post(reverse("multiseek:reset")).status_code == 403
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM


def test_load_form_get_has_no_side_effects(client, owner, private_form):
    client.force_login(owner)
    _set_session(client, **{MULTISEEK_SESSION_KEY: OTHER_FORM})
    res = client.get(reverse("multiseek:load_form", args=(private_form.pk,)))
    assert res.status_code == 302
    assert client.session[MULTISEEK_SESSION_KEY] == OTHER_FORM


def test_load_form_post_requires_csrf_token(owner, private_form):
    client = Client(enforce_csrf_checks=True)
    client.force_login(owner)
    res = client.post(reverse("multiseek:load_form", args=(private_form.pk,)))
    assert res.status_code == 403
    assert MULTISEEK_SESSION_KEY not in client.session


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["multiseek:remove_from_results", "multiseek:remove_from_removed_results"])
def test_remove_from_results_get_not_allowed(client, name):
    _set_session(client, **{MULTISEEK_SESSION_KEY_REMOVED: [5]})
    assert client.get(reverse(name, args=(7,))).status_code == 405
    assert client.session[MULTISEEK_SESSION_KEY_REMOVED] == [5]


@pytest.mark.django_db
def test_remove_from_results_post():
    client = Client(enforce_csrf_checks=True)
    client.get(reverse("multiseek:index"))
    token = client.cookies["csrftoken"].value

    assert client.post(reverse("multiseek:remove_from_results", args=(7,))).status_code == 403
    assert MULTISEEK_SESSION_KEY_REMOVED not in client.session

    res = client.post(reverse("multiseek:remove_from_results", args=(7,)), {"csrfmiddlewaretoken": token})
    assert res.status_code == 200
    assert client.session[MULTISEEK_SESSION_KEY_REMOVED] == [7]

    res = client.post(reverse("multiseek:remove_from_removed_results", args=(7,)), {"csrfmiddlewaretoken": token})
    assert res.status_code == 200
    assert client.session[MULTISEEK_SESSION_KEY_REMOVED] == []


@pytest.mark.django_db
def test_reenable_removed_get_has_no_side_effects(client):
    _set_session(client, **{MULTISEEK_SESSION_KEY_REMOVED: [5]})
    res = client.get(reverse("multiseek:reenable_removed_ids"), HTTP_REFERER="https://elsewhere.example/")
    assert res.status_code == 302
    assert res["Location"] == reverse("multiseek:results")
    assert client.session[MULTISEEK_SESSION_KEY_REMOVED] == [5]


@pytest.mark.django_db
def test_reenable_removed_post_redirects_to_results_not_referer(client):
    _set_session(client, **{MULTISEEK_SESSION_KEY_REMOVED: [5]})
    res = client.post(reverse("multiseek:reenable_removed_ids"), HTTP_REFERER="https://elsewhere.example/")
    assert res.status_code == 302
    assert res["Location"] == reverse("multiseek:results")
    assert client.session[MULTISEEK_SESSION_KEY_REMOVED] == []


# --- 5. form data validated before it is stored -----------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload",
    [
        "not json at all",
        "[" * 100000,
        json.dumps("a string"),
        json.dumps({"form_data": [None, {"field": "No such field", "operator": "contains", "value": "x"}]}),
        json.dumps({"form_data": [None, {"field": "Title", "operator": "contains", "value": "x", "prev_op": "xor"}]}),
        json.dumps({"form_data": [None, {"field": "Title", "operator": "contains"}]}),
        json.dumps({"form_data": [None, "just a string"]}),
        json.dumps({"form_data": [None, {"field": "Title", "operator": "contains", "value": {"a": 1}}]}),
        json.dumps({"form_data": "nope"}),
        json.dumps({"form_data": None}),
        json.dumps({"form_data": [None], "ordering": {"order_0": "x"}}),
        json.dumps({"form_data": [None], "report_type": "x"}),
    ],
)
def test_results_post_invalid_form_is_400_and_session_untouched(client, payload):
    _set_session(client, **{MULTISEEK_SESSION_KEY: VALID_FORM})

    res = client.post(reverse("multiseek:results"), {"json": payload})

    assert res.status_code == 400
    assert res["Content-Type"].startswith("text/plain")
    assert b"<" not in res.content
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM
    # The stored form still works.
    assert client.get(reverse("multiseek:results")).status_code == 200
    assert client.get(reverse("multiseek:index")).status_code == 200


@pytest.mark.django_db
def test_results_post_valid_form_is_stored(client):
    res = client.post(reverse("multiseek:results"), {"json": VALID_FORM})
    assert res.status_code == 200
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM


@pytest.mark.django_db
def test_results_post_unknown_operator_is_a_form_error(client):
    """Operators are translated labels: a form sent in another language is
    stored and reported as a form error, not rejected."""
    form = json.dumps({"form_data": [None, {"field": "Title", "operator": "równy", "value": "x"}]})
    res = client.post(reverse("multiseek:results"), {"json": form})
    assert res.status_code == 200
    assert res.context["errors"]
    assert client.session[MULTISEEK_SESSION_KEY] == form
    assert client.get(reverse("multiseek:index")).status_code == 200


@pytest.mark.django_db
def test_results_post_unreadable_value_is_shown_as_error_not_500(client):
    form = json.dumps(
        {"form_data": [None, {"field": "Last updated on", "operator": "equals (female geder)", "value": "nope"}]}
    )
    res = client.post(reverse("multiseek:results"), {"json": form})
    assert res.status_code == 200
    assert res.context["errors"]


def test_load_form_with_out_of_date_field_is_400(client, owner):
    stale = json.dumps({"form_data": [None, {"field": "Removed field", "operator": "contains", "value": "x"}]})
    sf = SearchForm.objects.create(name="stale", owner=owner, public=True, data=stale)
    _set_session(client, **{MULTISEEK_SESSION_KEY: VALID_FORM})

    res = client.post(reverse("multiseek:load_form", args=(sf.pk,)))

    assert res.status_code == 400
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM


# --- 6. no inline executable script on the form page ------------------------


class _ScriptFinder(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inline_scripts = []
        self.handlers = []
        self._in_inline = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for name in attrs:
            if name.startswith("on"):
                self.handlers.append((tag, name))
        if tag == "script" and "src" not in attrs:
            self._in_inline = attrs.get("type", "")

    def handle_data(self, data):
        if self._in_inline is not None and data.strip():
            self.inline_scripts.append((self._in_inline, data))

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_inline = None


@pytest.mark.django_db
def test_form_page_has_no_inline_executable_script(client, admin_user):
    client.force_login(admin_user)
    SearchForm.objects.create(name="f", owner=admin_user, public=True, data=VALID_FORM)
    _set_session(client, **{MULTISEEK_SESSION_KEY: VALID_FORM})

    html = client.get(reverse("multiseek:index")).content.decode()

    finder = _ScriptFinder()
    finder.feed(html)
    assert finder.handlers == []
    # The test project's own base.html starts Foundation inline; that is not
    # part of multiseek.
    scripts = [t for t, code in finder.inline_scripts if "foundation()" not in code]
    assert scripts == ["application/json", "application/json"]

    config = json.loads(re.search(r'id="multiseek-form-config"[^>]*>(.*?)</script>', html, re.S).group(1))
    assert config["fields"][0] == "Title"
    assert config["initializeEmptyForm"] is False
    assert config["hasSavedForms"] is True
    assert config["init"][0] == {
        "op": "addField",
        "frame": 0,
        "field": "Title",
        "operator": "contains",
        "value": "book",
        "prevOp": None,
    }


@pytest.mark.django_db
def test_form_page_data_cannot_close_the_data_block(client):
    payload = "</script><script>alert(1)</script>"
    form = json.dumps({"form_data": [None, {"field": "Title", "operator": "contains", "value": payload}]})
    _set_session(client, **{MULTISEEK_SESSION_KEY: form})

    html = client.get(reverse("multiseek:index")).content.decode()

    assert payload not in html
    config = json.loads(re.search(r'id="multiseek-form-config"[^>]*>(.*?)</script>', html, re.S).group(1))
    assert config["init"][0]["value"] == payload


def test_registry_steps_match_legacy_js():
    registry = multiseek_registry.registry
    data = json.loads(VALID_FORM)
    assert registry.recreate_form_steps(data)[0]["op"] == "addField"
    assert "multiseekFrame('addField', \"Title\"" in registry.recreate_form(data)


# --- 7. JSON responses are created per request ------------------------------


def _remove_with_session(pk):
    from django.contrib.sessions.middleware import SessionMiddleware

    from multiseek import views

    request = RequestFactory().post(f"/remove/{pk}")
    request.user = AnonymousUser()
    middleware = SessionMiddleware(lambda req: views.manually_add_or_remove(req, pk))
    return middleware(request)


@pytest.mark.django_db
def test_manually_add_or_remove_returns_a_new_response_each_time(settings):
    settings.SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"

    first = _remove_with_session(1)
    first_cookie = first.cookies[settings.SESSION_COOKIE_NAME].value
    second = _remove_with_session(2)

    assert first is not second
    assert json.loads(first.content) == {"status": "OK"}
    assert first["Content-Type"] == "application/json"
    # The session cookie set for the second request does not end up in the
    # response to the first one.
    assert first.cookies[settings.SESSION_COOKIE_NAME].value == first_cookie
    assert second.cookies[settings.SESSION_COOKIE_NAME].value != first_cookie


@pytest.mark.django_db
def test_remove_by_hand_session_cookie_not_shared_between_clients():
    one, two = Client(), Client()

    res_one = one.post(reverse("multiseek:remove_from_results", args=(1,)))
    cookie_one = res_one.cookies["sessionid"].value
    res_two = two.post(reverse("multiseek:remove_from_results", args=(2,)))

    assert res_one is not res_two
    assert res_one.cookies["sessionid"].value == cookie_one
    assert res_two.cookies["sessionid"].value != cookie_one
    assert one.session[MULTISEEK_SESSION_KEY_REMOVED] == [1]
    assert two.session[MULTISEEK_SESSION_KEY_REMOVED] == [2]


def test_json_ok_is_not_a_shared_response():
    from django.http import HttpResponseBase

    from multiseek import views

    assert not isinstance(views.JSON_OK, HttpResponseBase)
    assert views.JSON_OK() is not views.JSON_OK()


# --- 8. saved and loaded forms are stored normalized ------------------------

BARE_LIST_FORM = '[null,   {"field": "Title", "operator": "contains", "value": "book", "prev_op": null}]'


def test_save_form_null_form_data_is_rejected(client, owner):
    client.force_login(owner)
    from multiseek.views import ERR_LOADING_DATA

    assert _save(client, "nulled", json.dumps({"form_data": None})) == {"result": str(ERR_LOADING_DATA)}
    assert not SearchForm.objects.filter(name="nulled").exists()


def test_save_form_stores_normalized_form(client, owner):
    client.force_login(owner)

    assert _save(client, "bare", BARE_LIST_FORM)["result"] == SAVED

    assert json.loads(SearchForm.objects.get(name="bare").data) == json.loads(VALID_FORM)
    assert SearchForm.objects.get(name="bare").data == VALID_FORM


def test_load_form_stores_normalized_form(client, owner):
    sf = SearchForm.objects.create(name="bare", owner=owner, public=True, data=BARE_LIST_FORM)

    res = client.post(reverse("multiseek:load_form", args=(sf.pk,)))

    assert res.status_code == 302
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM


# --- 9. limit on the number of conditions (MULTISEEK_MAX_FIELDS) ------------


def _cond(value="book", prev_op=None):
    return {"field": "Title", "operator": "contains", "value": value, "prev_op": prev_op}


def _flat_form(n):
    return {"form_data": [None, _cond()] + [_cond(prev_op="or") for _ in range(n - 1)]}


def _nested_form(per_frame, frames):
    """``frames`` sub-frames, each with ``per_frame`` conditions."""
    sub = [None, _cond()] + [_cond(prev_op="or") for _ in range(per_frame - 1)]
    return {"form_data": [None] + [json.loads(json.dumps(sub)) for _ in range(frames)]}


def test_validate_form_data_default_limit_is_500():
    registry = multiseek_registry.registry

    assert registry.validate_form_data(_flat_form(500))
    with pytest.raises(ParseError, match="too many conditions"):
        registry.validate_form_data(_flat_form(501))


def test_validate_form_data_counts_conditions_in_all_frames(settings):
    settings.MULTISEEK_MAX_FIELDS = 6
    registry = multiseek_registry.registry

    assert registry.validate_form_data(_nested_form(per_frame=2, frames=3))
    with pytest.raises(ParseError, match="too many conditions"):
        registry.validate_form_data(_nested_form(per_frame=2, frames=4))


def test_validate_form_data_explicit_max_fields_overrides_setting(settings):
    settings.MULTISEEK_MAX_FIELDS = 1
    registry = multiseek_registry.registry

    assert registry.validate_form_data(_flat_form(3), max_fields=3)


@pytest.mark.parametrize("value", [0, -1, "500", None, True])
def test_invalid_max_fields_setting_is_improperly_configured(settings, value):
    settings.MULTISEEK_MAX_FIELDS = value

    with pytest.raises(ImproperlyConfigured):
        multiseek_registry.registry.validate_form_data(_flat_form(1))


@pytest.mark.django_db
def test_results_post_over_the_limit_is_400_and_session_untouched(client):
    _set_session(client, **{MULTISEEK_SESSION_KEY: VALID_FORM})

    res = client.post(reverse("multiseek:results"), {"json": json.dumps(_flat_form(501))})

    assert res.status_code == 400
    assert res["Content-Type"].startswith("text/plain")
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM


@pytest.mark.django_db
def test_results_post_limit_follows_setting(client, settings):
    settings.MULTISEEK_MAX_FIELDS = 3

    assert client.post(reverse("multiseek:results"), {"json": json.dumps(_flat_form(3))}).status_code == 200
    assert client.post(reverse("multiseek:results"), {"json": json.dumps(_flat_form(4))}).status_code == 400
    assert json.loads(client.session[MULTISEEK_SESSION_KEY]) == _flat_form(3)


def test_save_form_over_the_limit_is_rejected(client, owner, settings):
    settings.MULTISEEK_MAX_FIELDS = 3
    client.force_login(owner)
    from multiseek.views import ERR_LOADING_DATA

    assert _save(client, "big", json.dumps(_flat_form(4))) == {"result": str(ERR_LOADING_DATA)}
    assert not SearchForm.objects.filter(name="big").exists()
    assert _save(client, "ok", json.dumps(_flat_form(3)))["result"] == SAVED


def test_load_form_over_the_limit_is_400(client, owner, settings):
    sf = SearchForm.objects.create(name="big", owner=owner, public=True, data=json.dumps(_flat_form(4)))
    settings.MULTISEEK_MAX_FIELDS = 3
    _set_session(client, **{MULTISEEK_SESSION_KEY: VALID_FORM})

    res = client.post(reverse("multiseek:load_form", args=(sf.pk,)))

    assert res.status_code == 400
    assert res["Content-Type"].startswith("text/plain")
    assert client.session[MULTISEEK_SESSION_KEY] == VALID_FORM
