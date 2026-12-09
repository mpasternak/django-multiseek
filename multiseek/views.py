import json
import logging

from django import http, shortcuts
from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import HttpResponseBadRequest, HttpResponseForbidden, HttpResponseNotFound, JsonResponse
from django.http.response import HttpResponseRedirect
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.views.generic import ListView, TemplateView

from multiseek.logic import MULTISEEK_REPORT_TYPE
from multiseek.models import SearchForm

from .logic import (
    AND,
    AUTOCOMPLETE,
    MULTISEEK_ORDERING_PREFIX,
    OR,
    VALUE_LIST,
    _JS_LITERAL_ESCAPES,
    ParseError,
    UnknownField,
    UnknownOperation,
    form_steps_to_js,
    get_registry,
)

logger = logging.getLogger(__name__)

SAVED = "saved"
OVERWRITE_PROMPT = "overwrite-prompt"

ERR_FORM_NAME = _("Form name must not be empty")
ERR_LOADING_DATA = _("Error while loading form data")
ERR_PARSING_DATA = _("Error while parsing form data")
ERR_NO_FORM_DATA = _("No form data provided")
ERR_FORM_OWNED_BY_OTHER = _("A form with this name belongs to another user. Please choose a different name.")
ERR_INVALID_FORM = _("The search form is invalid or out of date. Please reload the page and try again.")

MULTISEEK_SESSION_KEY = "multiseek_json"
MULTISEEK_SESSION_KEY_REMOVED = "multiseek_json_removed"


def js_json(value):
    """Return ``value`` as JSON, safe to embed in an inline ``<script>``.

    Labels and value lists come from the database; a ``</script>`` inside
    one of them must not end the script element.
    """
    return json.dumps(value).translate(_JS_LITERAL_ESCAPES)


def reverse_or_just_url(s):
    if s.startswith("/"):
        return s
    return reverse(s)


LAST_FIELD_REMOVE_MESSAGE = _("The ability to remove the last field has been disabled.")


def user_allowed_to_save_forms(user):
    if hasattr(user, "is_staff"):
        return user.is_staff


def user_allowed_to_overwrite_form(user, search_form):
    """A saved form may be overwritten by its owner or by a superuser."""
    if not getattr(user, "is_authenticated", False):
        return False
    return search_form.owner_id == user.pk or getattr(user, "is_superuser", False)


def local_url(request, name, fallback):
    """URL of the view ``name`` in the namespace this request came from
    (``multiseek:`` by default), or ``fallback`` when it cannot be reversed."""
    namespace = getattr(getattr(request, "resolver_match", None), "namespace", None)
    candidates = [f"{namespace}:{name}"] if namespace else []
    candidates.append(f"multiseek:{name}")
    for candidate in candidates:
        try:
            return reverse(candidate)
        except NoReverseMatch:
            continue
    return fallback


def form_error_response(message=ERR_INVALID_FORM):
    """400 with a fixed, human-readable message (plain text, never HTML)."""
    return HttpResponseBadRequest(str(message), content_type="text/plain; charset=utf-8")


def parse_form_json(registry, raw):
    """Decode and validate form JSON sent by the browser.

    Returns the form as a dict; raises ``ValueError`` (with a message for
    the log) when it is not valid JSON or not a form ``registry`` can use.
    Nothing is stored -- callers write to the session only after this
    succeeded.
    """
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, RecursionError) as e:
        raise ValueError("not valid JSON: %s" % e) from e
    try:
        return get_registry(registry).validate_form_data(data)
    except (ParseError, UnknownField, UnknownOperation) as e:
        raise ValueError("%s: %s" % (type(e).__name__, e)) from e


class MultiseekPageMixin:
    registry = None


class MultiseekFormPage(MultiseekPageMixin, TemplateView):
    """
    This view renders multiseek form and javascript required to manipulate
    it.
    """

    def get_context_data(self):
        registry = get_registry(self.registry)

        fields = registry.get_fields(self.request)

        def get_values(values):
            if callable(values):
                return values()
            return values

        field_labels = [str(x.label) for x in fields]
        field_ops = dict([(str(f.label), [str(x) for x in f.ops]) for f in fields])
        field_types = dict([(str(f.label), f.type) for f in fields])
        autocompletes = dict(
            [
                (str(field.label), reverse_or_just_url(field.get_url()))
                for field in registry.field_by_type(AUTOCOMPLETE, self.request)
            ]
        )
        value_lists = dict(
            [
                (str(field.label), [str(x) for x in get_values(field.values)])
                for field in registry.field_by_type(VALUE_LIST, self.request)
            ]
        )

        initialize_empty_form = True
        form_data = self.request.session.get(MULTISEEK_SESSION_KEY, {})
        if form_data:
            form_data = json.loads(form_data)
            initialize_empty_form = False
        init_steps = registry.recreate_form_steps(form_data)

        removed = list(self.request.session.get(MULTISEEK_SESSION_KEY_REMOVED, []))

        saved_forms = SearchForm.objects.get_for_user(self.request.user)

        # Everything the browser needs to build the form, as data: rendered
        # with ``json_script`` and read by multiseek.js, so the page needs no
        # inline script (works under a CSP without 'unsafe-inline').
        multiseek_form_config = {
            "fields": field_labels,
            "ops": field_ops,
            "types": field_types,
            "valueLists": value_lists,
            "autocompletes": autocompletes,
            "lastFieldRemoveMessage": str(LAST_FIELD_REMOVE_MESSAGE),
            "removed": [str(x) for x in removed],
            "initializeEmptyForm": initialize_empty_form,
            "init": init_steps,
            "hasSavedForms": saved_forms.exists(),
        }

        # The js_* values are JavaScript source for templates written before
        # 0.11 (which pasted them into an inline <script>); the bundled
        # templates use ``multiseek_form_config`` only.
        js_fields = js_json(field_labels)
        js_ops = js_json(field_ops)
        js_types = js_json(field_types)
        js_autocompletes = js_json(autocompletes)
        js_value_lists = js_json(value_lists)
        js_init = form_steps_to_js(init_steps)
        js_removed = ",".join('"%(x)s"' % dict(x=x) for x in removed)

        return dict(
            multiseek_form_config=multiseek_form_config,
            js_fields=js_fields,
            js_ops=js_ops,
            js_types=js_types,
            js_autocompletes=js_autocompletes,
            js_value_lists=js_value_lists,
            js_and=AND,
            js_or=OR,
            js_init=js_init,
            js_remove_message=LAST_FIELD_REMOVE_MESSAGE,
            js_removed=js_removed,
            user_allowed_to_save_forms=user_allowed_to_save_forms(self.request.user),
            initialize_empty_form=initialize_empty_form,
            order_boxes=registry.order_boxes,
            ordering=registry.ordering,
            report_types=registry.get_report_types(self.request),
            saved_forms=saved_forms,
            MULTISEEK_ORDERING_PREFIX=MULTISEEK_ORDERING_PREFIX,
            MULTISEEK_REPORT_TYPE=MULTISEEK_REPORT_TYPE,
        )


@never_cache
def reset_form(request):
    """Clear the form and the list of manually removed records.

    Changes state, so only on POST (with a CSRF token); a GET just goes
    back to the form page.
    """
    if request.method == "POST":
        for key in [MULTISEEK_SESSION_KEY, MULTISEEK_SESSION_KEY_REMOVED]:
            if key in request.session:
                del request.session[key]
    return shortcuts.redirect(local_url(request, "index", ".."))


@never_cache
def load_form(request, search_form_pk, registry=None):
    """Load a saved form into the session (POST only; a GET just goes back
    to the form page).

    Only forms visible to the user (``SearchForm.objects.get_for_user``:
    public ones and the user's own) can be loaded; any other one is a 404,
    whether it exists or not.
    """
    try:
        sf = SearchForm.objects.get_for_user(request.user).get(pk=search_form_pk)
    except SearchForm.DoesNotExist:
        return HttpResponseNotFound()

    if request.method != "POST":
        return shortcuts.redirect(local_url(request, "index", ".."))

    if registry is None:
        registry = getattr(settings, "MULTISEEK_REGISTRY", None)
    data = sf.data
    if registry is not None:
        try:
            # Store the validated form, not the raw text from the database.
            data = json.dumps(parse_form_json(registry, sf.data))
        except ValueError as e:
            logger.warning("multiseek: saved form %s cannot be loaded: %s", sf.pk, e)
            return form_error_response()

    request.session[MULTISEEK_SESSION_KEY] = data
    return shortcuts.redirect(local_url(request, "index", ".."))


class JSONResponseMixin:
    def render_to_response(self, context):
        return self.get_json_response(self.convert_context_to_json(context))

    def get_json_response(self, content, **httpresponse_kwargs):
        return http.HttpResponse(content, content_type="application/json", **httpresponse_kwargs)

    def convert_context_to_json(self, context):
        return json.dumps(context)


class MultiseekSaveForm(MultiseekPageMixin, JSONResponseMixin, TemplateView):
    http_method_names = ["post", "options"]

    def post(self, request, *args, **kw):
        if not user_allowed_to_save_forms(request.user):
            return HttpResponseForbidden()
        return super().get(request, *args, **kw)

    def user_can_overwrite(self, user, search_form):
        """Override to change who may overwrite an existing saved form
        (default: its owner or a superuser)."""
        return user_allowed_to_overwrite_form(user, search_form)

    def _save_existing(self, obj, overwrite, public, _json):
        if not self.user_can_overwrite(self.request.user, obj):
            return dict(result=str(ERR_FORM_OWNED_BY_OTHER))
        if not overwrite:
            return dict(result=OVERWRITE_PROMPT)
        # The owner stays the same: overwriting is not taking over.
        obj.public = public
        obj.data = _json
        obj.save(update_fields=["public", "data"])
        return dict(result=SAVED, pk=obj.pk)

    @transaction.atomic
    def get_context_data(self):
        _json = self.request.POST.get("json")
        name = self.request.POST.get("name")
        public = self.request.POST.get("public") == "true"
        overwrite = self.request.POST.get("overwrite") == "true"

        if not _json:
            return dict(result=str(ERR_NO_FORM_DATA))

        try:
            json.loads(_json)
        except (ValueError, RecursionError):
            return dict(result=str(ERR_PARSING_DATA))

        try:
            data = get_registry(self.registry).validate_form_data(json.loads(_json))
            get_registry(self.registry).recreate_form_steps(data)
        except (TypeError, UnknownField, ParseError, UnknownOperation, RecursionError):
            return dict(result=str(ERR_LOADING_DATA))

        # Save the validated form, not the raw text from the request.
        _json = json.dumps(data)

        if not name:
            return dict(result=str(ERR_FORM_NAME))

        obj = SearchForm.objects.select_for_update().filter(name=name).first()
        if obj is not None:
            return self._save_existing(obj, overwrite, public, _json)

        try:
            with transaction.atomic():
                obj = SearchForm.objects.create(name=name, public=public, data=_json, owner=self.request.user)
        except IntegrityError:
            # Someone saved a form with this name in the meantime.
            obj = SearchForm.objects.select_for_update().filter(name=name).first()
            if obj is None:
                raise
            return self._save_existing(obj, overwrite, public, _json)

        return dict(result=SAVED, pk=obj.pk)


class MultiseekResults(MultiseekPageMixin, ListView):
    registry = None
    _json_cache = None

    def post(self, request, *args, **kwargs):
        if "json" in request.POST:
            j = request.POST["json"]
            # Validate before storing: a broken or out-of-date form must not
            # end up in the session (it would break every later page view).
            try:
                data = parse_form_json(self.registry, j)
            except ValueError as e:
                logger.warning("multiseek: rejected form data: %s", e)
                return form_error_response()
            if not isinstance(json.loads(j), dict):
                # Pre-0.8 bare list: store it in the current format.
                j = json.dumps(data)
            session = request.session
            session[MULTISEEK_SESSION_KEY] = j
            session.save()
            self._json_cache = None
        return super().get(request, *args, **kwargs)

    def get_multiseek_data(self):
        if not self._json_cache:
            _json = self.request.session.get(MULTISEEK_SESSION_KEY)
            if _json is not None:
                self._json_cache = json.loads(_json)
            if self._json_cache is None:
                self._json_cache = {}
            if self._json_cache.get("ordering") is None:
                self._json_cache["ordering"] = get_registry(self.registry).default_ordering
        return self._json_cache

    def get_removed_records(self):
        return self.request.session.get(MULTISEEK_SESSION_KEY_REMOVED, [])

    def describe_multiseek_data(self):
        """Returns a string with a nicely-formatted query, so you can
        display the query to the user, in a results window, for example.
        """
        data = self.get_multiseek_data()
        registry = get_registry(self.registry)

        _("andnot")  # Leave this line — keeps "andnot" in the translation catalog.

        def _recur(d):
            cur = 0
            ret = ""

            while cur < len(d):
                if isinstance(d[cur], list):
                    if d[cur][0] is not None:
                        ret += format_html(" <b>{}</b> ", str(_(d[cur][0])).upper())
                    ret += "(" + _recur(d[cur][1:]) + ")"
                else:
                    f = registry.get_field_by_name(d[cur]["field"])

                    try:
                        impacts_query = f is not None and f.impacts_query(d[cur]["value"], d[cur]["operator"])
                        value = f.value_for_description(d[cur]["value"]) if impacts_query else None
                    except (ValueError, TypeError, OverflowError):
                        # A value the field cannot read is reported as a
                        # parse error by get_queryset; leave it out here.
                        impacts_query = False

                    if impacts_query:
                        if "prev_op" in d[cur] and d[cur]["prev_op"] is not None:
                            tmp = d[cur]["prev_op"]
                            ret += format_html(" <b>{}</b> ", str(_(tmp)).upper())

                        # `value` is trusted only if value_for_description returns a
                        # SafeString (StringQueryObject does, via format_html). Plain
                        # str gets escaped by format_html as a defense-in-depth pass.
                        ret += format_html(
                            "{} {} {}",
                            d[cur]["field"].lower(),
                            d[cur]["operator"],
                            value,
                        )

                cur += 1

            return ret

        if data is None:
            return ""
        if not data.get("form_data"):
            return ""

        return _recur(data["form_data"][1:])

    def get_context_data(self, **kwargs):
        report_type = get_registry(self.registry).get_report_type(self.get_multiseek_data(), self.request)
        description = self.describe_multiseek_data()
        removed_ids = self.get_removed_records()

        res = super().get_context_data(
            report_type=report_type, description=description, removed_ids=removed_ids, **kwargs
        )

        res["errors"] = getattr(self, "_multiseek_errors", [])
        return res

    def get_queryset(self):
        # TODO: jeżeli w sesji jest obiekt, którego NIE DA się sparse'ować, to
        # wówczas błąd podnoś i to samo w klasie MultiseekFormPage
        self._multiseek_errors = []
        return get_registry(self.registry).get_query_for_model(
            self.get_multiseek_data(),
            self.request.session.get(MULTISEEK_SESSION_KEY_REMOVED, []),
            errors=self._multiseek_errors,
        )


def json_ok():
    """A new ``{"status": "OK"}`` JSON response.

    Always a new object: middleware (sessions, CSRF) adds headers and
    cookies to the response it gets, so a response must never be shared
    between requests.
    """
    return JsonResponse({"status": "OK"})


# Backwards compatibility: a factory, not a response object -- call it.
JSON_OK = json_ok


def manually_add_or_remove(request, pk, add=True):
    data = request.session.get(MULTISEEK_SESSION_KEY_REMOVED, [])
    data = set(data)

    if add:
        if len(data) < 2048:
            data.add(pk)
        else:
            # Cap exists to prevent unbounded session growth (DoS).
            return HttpResponseBadRequest()

    else:
        try:
            data.remove(pk)
        except KeyError:
            pass

    request.session[MULTISEEK_SESSION_KEY_REMOVED] = list(data)

    return json_ok()


@never_cache
@require_POST
def remove_by_hand(request, pk):
    """Add a record's PK to a list of manually removed records.

    User, via the web ui, can add or remove a record to a list of records
    removed "by hand". Those records will be explictly removed
    from the search results in the query function. The list of those
    records is cleaned when there is a form reset.

    POST only (with a CSRF token).
    """
    return manually_add_or_remove(request, pk)


@never_cache
@require_POST
def remove_from_removed_by_hand(request, pk):
    """Cancel manual record removal (POST only)."""
    return manually_add_or_remove(request, pk, add=False)


@never_cache
def reenable_removed_by_hand(request):
    """Clear the list of manually removed records (POST only; a GET just
    goes to the results page) and go back to the results."""
    if request.method == "POST":
        request.session[MULTISEEK_SESSION_KEY_REMOVED] = []
    return HttpResponseRedirect(local_url(request, "results", "../results/"))
