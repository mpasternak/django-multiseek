0.11.3
------

* Form validation (``validate_form_data``, used by ``results/``,
  ``save_form/`` and ``load_form/<pk>``) limits the number of conditions
  (fields) in one form, counted across all its frames: at most
  ``MULTISEEK_MAX_FIELDS`` (new setting, default ``500``). A bigger form is
  rejected like any other invalid form (``400`` text/plain, the session
  keeps the previous form). ``validate_form_data`` takes a ``max_fields``
  argument overriding the setting. The nesting depth limit is unchanged.
* The htmx example validates the form before every write to the session.

0.11.2
------

* JSON responses (``remove-from-results/<pk>``,
  ``remove-from-removed-results/<pk>``) are created per request.
  ``multiseek.views.JSON_OK`` is now a function returning a new response
  (``json_ok()``); code that returned ``JSON_OK`` itself must call it.
* ``validate_form_data`` rejects ``"form_data": null``.
* ``save_form`` and ``load_form`` store the validated, normalized form
  instead of the raw text.

0.11.1
------

* Form validation (``validate_form_data``, used by ``results/``,
  ``load_form`` and ``save_form``) no longer rejects an operator the field
  does not know. Operators are translated labels, so a form sent or saved
  in another language names them differently; such a condition is stored
  and reported as a form error on the results page, as before 0.11.0.
  Unknown fields, unknown joins and broken structures still answer 400.

0.11.0
------

**Changes for integrators** (custom templates or JavaScript calling these
URLs directly):

* State-changing endpoints accept changes **only via POST with a CSRF
  token**: ``reset/``, ``load_form/<pk>``, ``remove-from-results/<pk>``,
  ``remove-from-removed-results/<pk>``, ``reenable-removed-ids/``. A ``GET``
  (or ``HEAD``) no longer changes anything: ``reset/`` and ``load_form/<pk>``
  redirect to the form page, ``reenable-removed-ids/`` to the results page,
  the two ``remove-…`` endpoints answer 405. ``save_form/`` is POST only.
  The bundled ``multiseek.js`` already POSTs: ``resetForm()``,
  ``loadForm()``, the new ``multiseek.loadFormById(pk)`` and
  ``multiseek.removeFromResults(id)`` send the token taken from
  ``window.multiseekCSRFToken``, a ``csrfmiddlewaretoken`` field on the page
  or the ``csrftoken`` cookie (``multiseek.csrfToken()``). Replace plain
  links to these URLs with forms (``method="post"`` + ``{% csrf_token %}``)
  or ``multiseek.postAndGo(url)``.
* ``reenable-removed-ids/`` redirects to the ``results`` view of the same URL
  namespace instead of the ``Referer``.
* The bundled templates contain no inline scripts or ``on…`` handlers, so
  the page works under a Content-Security-Policy without
  ``'unsafe-inline'``. ``multiseek_head.html`` passes the settings as JSON
  (``<script type="application/json" id="multiseek-config">``);
  ``multiseek_fields.html`` renders the new ``multiseek_form_config``
  context value with ``json_script`` (``id="multiseek-form-config"``) and
  ``multiseek.js`` builds the form from it on page load
  (``multiseek.initForm()``). Buttons and selects use
  ``data-multiseek-action`` / ``data-multiseek-autosubmit`` attributes.
  The JavaScript API is unchanged: the globals ``fields``, ``ops``,
  ``types``, ``value_lists``, ``autocompletes``,
  ``last_field_remove_message`` and ``removed`` are still set, and globals
  such as ``djangoLanguageCode`` or ``multiseekCSRFToken`` defined by an
  older template still take precedence. The ``js_*`` context values and
  ``MultiseekRegistry.recreate_form()`` remain for templates written before
  0.11; the new ``recreate_form_steps()`` describes the form as data
  (replayed by ``multiseek.applyFormSteps()``).

Fixes:

* ``load_form`` loads only forms visible to the user
  (``SearchForm.objects.get_for_user``: public ones and the user's own);
  any other private form is a 404.
* Saving a form under an existing name may overwrite it only for its owner
  or a superuser (``MultiseekSaveForm.user_can_overwrite``); others get a
  message to pick another name. Overwriting keeps the original owner. Two
  requests saving the same new name at once no longer end in a server error.
* The default report type is the first one *available to the user*, not
  the first registered one (which may be private).
* Form JSON posted to ``results/`` (and saved forms loaded with
  ``load_form``) is validated before it reaches the session
  (``MultiseekRegistry.validate_form_data``): invalid JSON, an unknown
  (e.g. removed) field or operator, or a broken structure answers 400 with a
  plain-text message and leaves the session as it was. A value a field
  cannot read (e.g. a malformed date) is listed as a form error instead of
  causing a server error.
* Examples: the Bootstrap variant renders labels as text, the Alpine
  variant passes data with ``json_script``, the htmx variant answers errors
  with fixed plain-text messages; all of them POST reset / load requests.

0.10.5
------

* Render autocomplete labels and value lists as text instead of HTML.

0.10.4
------

* Escape the values written into the JavaScript that recreates a stored form
  (``recreate_form``). They were pasted between single quotes as-is: a ``"``
  in an autocomplete label broke ``JSON.parse`` in the browser, a ``'`` broke
  the whole script, and stored text could run as code. Option indexes for
  ordering and report type must now be integers (``ParseError`` otherwise).
* A stored form naming a field the page does not offer (not public for this
  user, disabled or renamed) no longer breaks the form: the condition is
  dropped in the browser instead of failing with
  ``p[this.getWidgetType()] is not a function``.

0.10.3
------

* Add support for Django 6.1 (Python 3.12+ only), tested in CI alongside
  4.2, 5.1, 5.2 and 6.0. Declare the per-series ``Framework :: Django :: X.Y``
  classifiers that were missing from ``pyproject.toml``.
* CI matrix fixes: exclude Python 3.10/3.11 from the Django 6.x rows (Django
  6.x requires Python >= 3.12); run the suite with ``uv run --no-sync`` so the
  resync no longer undoes the pinned Django version; pin ``pytest-django<4.13``
  for the 4.2 / 5.1 rows, since newer pytest-django dropped Django < 5.2.
* Fix the formatting of a code block in ``docs/IMPROVEMENTS.md`` (ruff 0.16
  formats Markdown).

0.10.2
------

Packaging fix:

* Ship the static assets again. ``0.10.1`` built a wheel with **no**
  ``static/`` directory: the ``[tool.setuptools.package-data]`` globs were
  ``static/multiseek/*.js`` / ``*.css``, but the files live one level deeper
  (``static/multiseek/js/multiseek.js``, ``static/multiseek/css/style.css``)
  and a single ``*`` does not recurse under modern setuptools. Downstream
  installs got HTTP 500 for ``multiseek.js`` / ``style.css``, leaving
  ``formAsJSON`` / ``multiseekFrame`` undefined and the search form dead.
  Globs are now recursive (``static/**/*``, ``templates/**/*``).

0.10.1
------

multiseek core:

* ``MultiseekRegistry.get_query_recursive`` no longer flags a clause with
  ``impacts_query() == False`` (e.g. ``CONTAINS`` with an empty value) as
  an ``UnknownOperation`` error. It's now a silent no-op, matching what the
  semantics always claimed. Previously users saw an "Errors occurred" banner
  the moment they clicked Send Query on the default empty field.
* ``UnknownOperation`` raised in ``parse_field`` now includes the list of
  valid operators for the offending field, instead of just naming the
  invalid one.
* Parse failures inside ``get_query_recursive`` are logged at WARNING with
  ``exc_info=True`` so the server log shows traceback / context instead of
  a bare ``UnknownOperation()``.

Example projects (under ``examples/``, not shipped on PyPI):

* Four runnable reference frontends — Foundation 6 + jQuery (vendored),
  Bootstrap 5 + jQuery, Bootstrap 5 + Alpine.js, and pure htmx — plus a
  ``run_example.sh`` setup/run/test helper at the repo root.
* Each ships a ``manage.py fetch_assets`` command that downloads its
  JS/CSS dependencies into ``static/multiseek/vendor/`` so the demos
  don't depend on public CDNs at runtime (and CI doesn't fail when an
  egress is blocked).
* Playwright smoke tests for every variant.

0.10.0
------

Security & correctness:

* **CSRF protection enforced** on ``/results/`` and ``/save_form/``. Previously
  every multiseek URL was wrapped in ``csrf_exempt``. Downstream projects with
  custom templates must include ``{% csrf_token %}`` and surface the token to
  their JS layer. The bundled templates handle this automatically.
* **Concurrency race fixed** on the cached ``MultiseekRegistry``: parse errors
  no longer live on shared instance state. ``get_query()`` and
  ``get_query_for_model()`` accept an optional ``errors=`` list parameter.
  Backwards compatible for callers that ignore it.
* **XSS escape** in ``describe_multiseek_data()``: user-supplied ``prev_op``
  and ``operator`` are HTML-escaped before being inlined into the description
  rendered with ``|safe``. ``StringQueryObject.value_for_description`` now
  returns a ``SafeString``.
* **URL routing**: ``load_form/<pk>`` no longer accepts trailing path
  segments. All ``url()``/``re_path`` patterns migrated to ``path()`` with
  ``<int:>`` converters where applicable.
* **Manual-exclusion list-full** returns HTTP 400 (Bad Request) instead of
  403 (Forbidden).

Modernization:

* Drop Python 2 / six-era cruft (``from builtins import str as text`` and
  ``text(...)`` wrappers, ``class X(object):``, ``super(Cls, self)…``,
  ``u"..."`` prefixes, ``# -*- encoding: utf-8 -*-`` headers).
* Drop the ``mock`` third-party dependency in favour of stdlib
  ``unittest.mock``.
* Drop the dead ``django.db.models.options.get_verbose_name`` import shim
  (the fallback path has been the only live one since Django 1.9).
* Drop the dead ``if django.VERSION > (1, 8):`` template-context-processors
  branch in the demo project, plus the ``TEMPLATE_DEBUG``, ``sys.argv``
  middleware-stripping hack, and ``America/Chicago`` TIME_ZONE.

Tooling:

* Add ``ruff`` to dev deps; enable ``ruff check`` and ``ruff format --check``
  as hard gates in CI (no more ``|| true``).
* Format the codebase with ``ruff format``.
* Drop unused ``coveralls`` dev dep.

Public API:

* Re-export the public API from ``multiseek`` so you can
  ``from multiseek import create_registry, StringQueryObject, …`` directly.
* Add type hints to ``QueryObject``, ``MultiseekRegistry``, ``create_registry``,
  ``get_registry``, and the major subclass constructors.

Tests:

* Add regression tests for each of the substantive fixes above (race, CSRF,
  XSS, URL routing, list-full status code, public-API re-exports).

0.9.49
------

* Bump version after CI matrix touch-ups.

0.9.48
------

* Add safety margin for test_frame_bug teardown race condition.
* Add Django 6.0 to supported configurations (Python 3.12+ only).

0.9.47
------

* use GitHub Actions instead of Travis-CI
* Django 3.2 support,
* extract ordering and default queryset generation from ``get_query_for_model``,
  creating ``get_default_queryset_for_model`` and ``apply_ordering_to_queryset``.

0.9.46
------

* better date field handling when using with operators like greater, lesser, greater
  or equal, lesser or equal

0.9.45
------

* create a placeholder and an exception for form "parse errors"

0.9.44
------

* fix parameter passing in ``describe_multiseek_data``

0.9.43
------

* fix for DateQueryObject when there was range given
* fix for ``impacts_query`` parameters passing & test


0.9.32
------

* Foundation 6 as the only supported theme
