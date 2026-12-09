import json

from dal import autocomplete
from django.shortcuts import redirect
from django.urls import reverse

from books.models import Author
from multiseek.views import MULTISEEK_SESSION_KEY, MultiseekFormPage


def root(request):
    return redirect(reverse("multiseek:index"))


class AuthorAutocomplete(autocomplete.Select2QuerySetView):
    def get_queryset(self):
        qs = Author.objects.all()
        if self.q:
            qs = qs.filter(last_name__istartswith=self.q)
        return qs


class AlpineMultiseekFormPage(MultiseekFormPage):
    """Adds ``form_data`` and ``alpine_config`` to the template context so
    Alpine can hydrate its reactive state from the session on page load.

    Both are plain Python objects; the template renders them with
    ``json_script`` (never ``json.dumps|safe``: a ``</script>`` inside a
    stored value must not end the data block).
    """

    def get_context_data(self):
        ctx = super().get_context_data()
        raw = self.request.session.get(MULTISEEK_SESSION_KEY)
        form_data = []
        if raw:
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                parsed = None  # broken session data: start with an empty form
            if isinstance(parsed, dict) and isinstance(parsed.get("form_data"), list):
                form_data = parsed["form_data"]
        ctx["form_data"] = form_data
        ctx["alpine_config"] = {
            "removeLastFieldMessage": str(ctx["js_remove_message"]),
            "and_label": ctx["js_and"],
            "or_label": ctx["js_or"],
            "initializeEmpty": bool(ctx["initialize_empty_form"]),
            "orderingPrefix": ctx["MULTISEEK_ORDERING_PREFIX"],
            "reportTypeKey": ctx["MULTISEEK_REPORT_TYPE"],
            "savedForms": [{"pk": form.pk, "label": str(form)} for form in ctx["saved_forms"]],
            "userCanSave": bool(ctx["user_allowed_to_save_forms"]),
        }
        return ctx
