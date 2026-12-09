from __future__ import annotations

import decimal
import importlib
import json
import logging
from collections import namedtuple
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from dateutil.parser import parse
from django.core.exceptions import ImproperlyConfigured
from django.db.models import Model, Q, QuerySet
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html
from django.utils.text import camel_case_to_spaces as get_verbose_name
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger(__name__)

MULTISEEK_REPORT_TYPE = "_ms_report_type"
MULTISEEK_ORDERING_PREFIX = "order_"

AND = "and"
OR = "or"
ANDNOT = "andnot"

STRING = "string"
INTEGER = "integer"
DECIMAL = "decimal"
AUTOCOMPLETE = "autocomplete"
RANGE = "range"
DATE = "date"
VALUE_LIST = "value-list"

EQUAL = _("equals")  # u"równy"
EQUAL_FEMALE = _("equals (female geder)")  # u"równa"
EQUAL_NONE = _("equals (no gender)")  # u'równe'
EQUAL_BOTH = _("equals (both genders)")  # u'równy/a'

EQUAL_ALL = EQUAL, EQUAL_FEMALE, EQUAL_NONE, EQUAL_BOTH

GREATER = _("greater, than")
GREATER_FEMALE = _("greater, than (female gender)")
GREATER_NONE = _("greater, than (no gender)")
GREATER_OPS_ALL = [GREATER, GREATER_FEMALE, GREATER_NONE]

LESSER = _("lesser, than")
LESSER_FEMALE = _("lesser, than (female gender)")
LESSER_NONE = _("lesser, than (no gender)")
LESSER_OPS_ALL = [LESSER, LESSER_FEMALE, LESSER_NONE]

GREATER_OR_EQUAL = _("greater or equal to")
GREATER_OR_EQUAL_FEMALE = _("greater or equal to(female gender)")
GREATER_OR_EQUAL_NONE = _("greater or equal to (no gender)")
GREATER_OR_EQUAL_OPS_ALL = [
    GREATER_OR_EQUAL,
    GREATER_OR_EQUAL_FEMALE,
    GREATER_OR_EQUAL_NONE,
]

LESSER_OR_EQUAL = _("lesser or equal to")
LESSER_OR_EQUAL_FEMALE = _("lesser or equal to (female gender)")
LESSER_OR_EQUAL_NONE = _("lesser or equal to (no gender)")
LESSER_OR_EQUAL_OPS_ALL = [
    LESSER_OR_EQUAL,
    LESSER_OR_EQUAL_FEMALE,
    LESSER_OR_EQUAL_NONE,
]

DIFFERENT = _("differs")  # u"różny"
DIFFERENT_FEMALE = _("differs (female gender)")  # u'różna'
DIFFERENT_NONE = _("differs (no gender)")  # u'różne'
DIFFERENT_BOTH = _("differs (both gender)")  # u'różny/a'

CONTAINS = _("contains")  # u"zawiera"
NOT_CONTAINS = _("not contains")  # u"nie zawiera"
STARTS_WITH = _("starts with")  # u"zaczyna się od"
NOT_STARTS_WITH = _("not starts with")  # u"nie zaczyna się od"

IN_RANGE = _("in range")  # u'zawiera się w'
NOT_IN_RANGE = _("outside range")  # u'nie zawiera się w'

STRING_OPS = [CONTAINS, NOT_CONTAINS, EQUAL, DIFFERENT, STARTS_WITH, NOT_STARTS_WITH]

INTEGER_OPS_MALE = [EQUAL, DIFFERENT, GREATER, LESSER]
INTEGER_OPS_FEMALE = [EQUAL_FEMALE, DIFFERENT_FEMALE, GREATER_FEMALE, LESSER_FEMALE]
INTEGER_OPS_NONE = [EQUAL_NONE, DIFFERENT_NONE, GREATER_NONE, LESSER_NONE]
INTEGER_OPS_ALL = INTEGER_OPS_FEMALE + INTEGER_OPS_MALE + INTEGER_OPS_NONE

RANGE_OPS = [IN_RANGE, NOT_IN_RANGE]
DATE_OPS = [
    EQUAL_FEMALE,
    DIFFERENT_FEMALE,
    GREATER_FEMALE,
    GREATER_OR_EQUAL_FEMALE,
    LESSER_FEMALE,
    LESSER_OR_EQUAL_FEMALE,
    IN_RANGE,
    NOT_IN_RANGE,
]
EQUALITY_OPS_MALE = [EQUAL, DIFFERENT]
EQUALITY_OPS_FEMALE = [EQUAL_FEMALE, DIFFERENT_FEMALE]
EQUALITY_OPS_NONE = [EQUAL_NONE, DIFFERENT_NONE]
EQUALITY_OPS_BOTH = [EQUAL_BOTH, DIFFERENT_BOTH]

EQUALITY_OPS_ALL = EQUALITY_OPS_MALE + EQUALITY_OPS_FEMALE + EQUALITY_OPS_NONE + EQUALITY_OPS_BOTH

DIFFERENT_ALL = DIFFERENT, DIFFERENT_FEMALE, DIFFERENT_NONE, DIFFERENT_BOTH


class UnknownOperation(Exception):
    pass


class QueryMakesNoSense(Exception):
    pass


class UnknownField(Exception):
    pass


class ParseError(Exception):
    pass


#: Default for the ``MULTISEEK_MAX_FIELDS`` setting: the most conditions
#: (fields) one form may hold, counted across all its frames.
DEFAULT_MAX_FIELDS = 500


def get_max_fields() -> int:
    """Return ``settings.MULTISEEK_MAX_FIELDS`` (default
    :data:`DEFAULT_MAX_FIELDS`), the limit on conditions in one form."""
    from django.conf import settings

    value = getattr(settings, "MULTISEEK_MAX_FIELDS", DEFAULT_MAX_FIELDS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ImproperlyConfigured("MULTISEEK_MAX_FIELDS must be a positive integer, got %r" % (value,))
    return value


def eventually_callable(obj):
    if callable(obj):
        return obj()
    return obj


class QueryObject:
    """This is a Query Object!

    This object replaces the parameters that it gets from the web UI, which
    is the multiseek main form (field, operation, value) to a list of
    Q objects that can be used to query the database with Django.
    """

    field_name = None
    label = None
    type = None
    ops = None
    public = True

    def __init__(self, field_name: str | None = None, label: str | None = None, public: bool | None = None) -> None:
        if field_name is not None:
            self.field_name = field_name

        if label is not None:
            self.label = label

        if self.label is None:
            self.label = get_verbose_name(self.field_name)

        if public is not None:
            self.public = public

    def value_from_web(self, value: Any) -> Any:
        """
        Prepare the value from web for use in self.real_query function.
        """
        return value

    def impacts_query(self, value: Any, operator: str) -> bool:
        """Returns True or False, depending on the operator and value.

        For some fields, combination of operator and value does not
        change the results. For example, if you have a string field,
        you have an empty value and you use operator EQUALS - this
        will find you every empty field in the database, which is
        OK. But, if you use operator CONTAINS, this query will not
        have any impact on the results, as looking doing
        SELECT ... WHERE field LIKE '%%' will not do anything.

        So, if given operator, value pair can impact query results,
        return True here.

        """

        # By default we return True here
        return True

    def value_for_description(self, value: Any) -> str:
        """Return value for description - readable for end-user, for placement
        on web page."""
        return self.value_from_web(value)

    def value_to_web(self, value: Any) -> Any:
        return value

    def query_for(self, value: Any, operation: str) -> Q | None:
        return self.real_query(self.value_from_web(value), operation)

    def real_query(self, value: Any, operation: str, validate_operation: bool = True) -> Q | None:
        """
        Prepare a real query - return a Q object.

        :param value: value which will be used in the query
        :param validate_operation: if operation is not found in
        EQUALITY_OPS_ALL, raise UnknownOperation.
        :ptype validate_operation: bool
        :rtype: django.db.models.Q
        """
        ret = None

        if operation in [str(x) for x in EQUALITY_OPS_ALL]:
            ret = Q(**{self.field_name: value})

        else:
            if validate_operation:
                raise UnknownOperation(operation)

        if operation in DIFFERENT_ALL:
            return ~ret

        return ret

    def enabled(self, request: HttpRequest | None = None) -> bool:
        """This function can be used to conditionally enable some
        QueryObjects, depending on the logged user or site
        configuration.

        By default, all QueryObjects are available for non-logged in users.
        """
        if self.public:
            return True

        if request is not None and eventually_callable(request.user.is_authenticated) is True:
            return True

        return False


class StringQueryObject(QueryObject):
    type = STRING
    ops = STRING_OPS
    empty_value_description = _("(empty)")

    def impacts_query(
        self,
        value,
        operator,
    ):
        if operator in [CONTAINS, NOT_CONTAINS, STARTS_WITH, NOT_STARTS_WITH] and not value:
            return False
        return True

    def value_from_web(self, value):
        if isinstance(value, str):
            return value
        if isinstance(value, bytes):
            return value.decode("utf-8")

    def value_for_description(self, value):
        value = super().value_for_description(value)
        if not value:
            return self.empty_value_description
        # Return a SafeString so the description builder can mix it with
        # other escaped text without double-escaping.
        return format_html('"{}"', value)

    def real_query(self, value, operation):
        ret = QueryObject.real_query(self, value, operation, validate_operation=False)

        if ret is not None:
            return ret

        elif operation in [str(x) for x in [CONTAINS, NOT_CONTAINS]]:
            ret = Q(**{self.field_name + "__icontains": value})

        elif operation in [str(x) for x in [STARTS_WITH, NOT_STARTS_WITH]]:
            ret = Q(**{self.field_name + "__startswith": value})

        else:
            raise UnknownOperation(operation)

        if operation in [NOT_CONTAINS, NOT_STARTS_WITH]:
            return ~ret

        return ret


class AutocompleteQueryObject(QueryObject):
    type = AUTOCOMPLETE
    ops = EQUALITY_OPS_MALE
    model = None
    url = None

    def __init__(
        self,
        field_name: str | None = None,
        label: str | None = None,
        model: type[Model] | None = None,
        url: str | None = None,
    ) -> None:
        super().__init__(field_name, label)

        if model is not None:
            self.model = model

        if url is not None:
            self.url = url

    def get_url(self):
        if self.url is None:
            raise ImproperlyConfigured("Please specify the autocomplete URL for %r" % self)

        return reverse(self.url)

    @classmethod
    def get_label(cls, model):
        return str(model)

    def value_from_web(self, value):
        # The value should be an integer:
        try:
            value_i = int(value)
        except (TypeError, ValueError):
            return

        try:
            ret = self.model.objects.get(pk=value_i)
        except self.model.DoesNotExist:
            return

        return ret

    def value_to_web(self, value):
        try:
            try:
                model = self.model.objects.get(pk=value)
            except ValueError:
                raise self.model.DoesNotExist
        except self.model.DoesNotExist:
            return json.dumps([None, ""])
        return json.dumps([value, self.get_label(model)])


class DateQueryObject(QueryObject):
    type = DATE
    ops = DATE_OPS

    def value_from_web(self, value):
        value = json.loads(value)
        if len(value) == 1:
            if not value[0]:
                # assume 'today'
                return datetime.now().date()
            return parse(value[0]).date()

        ret = []
        for elem in value:
            if not elem:
                # assume 'today'
                ret.append(datetime.now().date())
                continue
            ret.append(parse(elem).date())
        return ret

    def real_query(self, value, operation):
        if operation in RANGE_OPS:
            ret = Q(
                **{
                    self.field_name + "__gte": value[0],
                    self.field_name + "__lt": value[1] + timedelta(days=1),
                }
            )
        elif operation in EQUALITY_OPS_ALL:
            return Q(**{self.field_name + "__range": (value, value + timedelta(days=1))})
        elif operation in DIFFERENT_ALL:
            return ~Q(**{self.field_name + "__range": (value, value + timedelta(days=1))})
        elif operation in GREATER_OPS_ALL:
            return Q(**{self.field_name + "__gte": value + timedelta(days=1)})
        elif operation in LESSER_OPS_ALL:
            return Q(**{self.field_name + "__lt": value})
        elif operation in GREATER_OR_EQUAL_OPS_ALL:
            return Q(**{self.field_name + "__gte": value})
        elif operation in LESSER_OR_EQUAL_OPS_ALL:
            return Q(**{self.field_name + "__lt": value + timedelta(days=1)})
        else:
            raise UnknownOperation(operation)

        if operation == RANGE_OPS[1]:
            return ~ret

        return ret


class RangeQueryObject(QueryObject):
    type = RANGE
    ops = RANGE_OPS

    def value_from_web(self, value):
        # value should be a list of integers

        value = json.loads(value)

        try:
            int(value[0])
            int(value[1])
        except (ValueError, TypeError, IndexError):
            return

        if len(value) > 2:
            return

        return [int(value[0]), int(value[1])]

    def real_query(self, value, operation):

        if value is None:
            return

        if operation in RANGE_OPS:
            ret = Q(
                **{
                    self.field_name + "__gte": value[0],
                    self.field_name + "__lte": value[1],
                }
            )
        else:
            raise UnknownOperation(operation)

        if operation == RANGE_OPS[1]:
            return ~ret

        return ret


class AbstractNumberQueryObject(QueryObject):
    ops = [EQUAL, DIFFERENT, GREATER, LESSER, GREATER_OR_EQUAL, LESSER_OR_EQUAL]

    def impacts_query(self, value, operator):
        value = self.value_from_web(value)

        if value is None:
            if operator in EQUAL_ALL or operator in DIFFERENT_ALL:
                return True
            return False

        return True

    def real_query(self, value, operation):
        if operation in [str(x) for x in EQUAL_ALL]:
            return Q(**{self.field_name: value})
        elif operation in [str(x) for x in DIFFERENT_ALL]:
            return ~Q(**{self.field_name: value})
        elif operation in [str(x) for x in GREATER_OPS_ALL]:
            return Q(**{self.field_name + "__gt": value})
        elif operation in [str(x) for x in LESSER_OPS_ALL]:
            return Q(**{self.field_name + "__lt": value})
        elif operation in [str(x) for x in GREATER_OR_EQUAL_OPS_ALL]:
            return Q(**{self.field_name + "__gte": value})
        elif operation in [str(x) for x in LESSER_OR_EQUAL_OPS_ALL]:
            return Q(**{self.field_name + "__lte": value})
        else:
            raise UnknownOperation(operation)


class IntegerQueryObject(AbstractNumberQueryObject):
    type = INTEGER

    def value_from_web(self, value):
        try:
            return int(value)
        except (ValueError, TypeError):
            return


class DecimalQueryObject(AbstractNumberQueryObject):
    type = DECIMAL

    def value_from_web(self, value):
        try:
            return Decimal(value)
        except (TypeError, decimal.InvalidOperation):
            return


class ValueListQueryObject(QueryObject):
    type = VALUE_LIST
    ops = [EQUAL, DIFFERENT]
    values = None

    def __init__(
        self,
        field_name: str | None = None,
        label: str | None = None,
        values: list[str] | Any = None,
    ) -> None:
        super().__init__(field_name, label)
        if values is not None:
            self.values = values


BOOLEAN_TRUE_LABEL = _("yes")
BOOLEAN_FALSE_LABEL = _("no")


class BooleanQueryObject(QueryObject):
    type = VALUE_LIST
    ops = [EQUAL, DIFFERENT]

    true_label = BOOLEAN_TRUE_LABEL
    false_label = BOOLEAN_FALSE_LABEL

    values = [true_label, false_label]

    def value_from_web(self, value):
        if value == self.true_label:
            return True
        if value == self.false_label:
            return False
        return None

    def value_for_description(self, value):
        return value


Ordering = namedtuple("Ordering", ["field", "label"])


class ReportType:
    def __init__(self, id: str, label: str, public: bool = True) -> None:
        self.id = id
        self.label = label
        self.public = public

    def enabled(self, request: HttpRequest | None = None) -> bool:
        if self.public:
            return True

        if request is not None and eventually_callable(request.user.is_authenticated) is True:
            return True

        return False


#: Characters that must not appear verbatim in a JS literal embedded in an
#: inline ``<script>`` block (the set Django's ``json_script`` escapes;
#: ``json.dumps`` already escapes quotes, backslashes and U+2028/U+2029).
_JS_LITERAL_ESCAPES = {
    ord("<"): "\\u003C",
    ord(">"): "\\u003E",
    ord("&"): "\\u0026",
}


def _as_int(value: Any) -> int:
    """Index of an option from the stored form; anything else is a broken
    (or forged) form."""
    try:
        return int(value)
    except (TypeError, ValueError) as e:
        raise ParseError(f"not an index: {value!r}") from e


def js_string(value: Any) -> str:
    """Return ``str(value)`` as a JavaScript string literal, safe to embed
    in an inline ``<script>``.

    Values used to be pasted between single quotes without any escaping, so
    a label containing ``"`` (e.g. an autocomplete value, which is itself
    JSON) broke ``JSON.parse`` in the browser and a ``'`` broke the whole
    script -- or let the stored text run as code.
    """
    return json.dumps(str(value)).translate(_JS_LITERAL_ESCAPES)


class _FrameInfo:
    frame = None
    field = None

    def __init__(self, frame=-1, field=0):
        self.frame = frame
        self.field = field


def get_ordering_key_name(no):
    key = "%s%s" % (MULTISEEK_ORDERING_PREFIX, no)
    key_dir = key + "_dir"
    return key, key_dir


class MultiseekRegistry:
    """This is a base class for multiseek registry. A registry is a list
    of registered fields, that will be used to render the multiseek form
    and to query the database.
    """

    model = None

    # This is a list of Ordering (namedtuples of field, label) with
    # information about fields, that can be used to sort results of your query.
    # Label will be used on web ui. Field name is the part, that gets passed
    # to queryset.order_by
    ordering = None
    order_boxes = [_("Sort by:"), _("then by"), _("then by")]

    report_types = None
    default_ordering = None

    def __init__(self) -> None:
        self.fields: list[QueryObject] = []
        self.field_by_name: dict[str, QueryObject] = {}
        self.default_ordering: dict[str, str] = {}
        self.report_types: list[ReportType] = []

    def set_default_ordering(self, *args):
        self.default_ordering = {}
        ordering_dict = dict((x.field, no) for no, x in enumerate(self.ordering))

        for no, elem in enumerate(args):
            key, key_dir = get_ordering_key_name(no)

            desc = False
            if elem.startswith("-"):
                desc = True
                elem = elem[1:]

            self.default_ordering[key] = ordering_dict[elem]
            if desc is True:
                self.default_ordering[key_dir] = "1"

    def get_fields(self, request=None):
        return [x for x in self.fields if x.enabled(request)]

    def get_field_by_name(self, name):
        for field in self.fields:
            if str(field.label) == name:
                return field

    def add_field(self, field: QueryObject) -> None:
        """Add a field to multiseek registry."""
        if field.field_name:
            for pfx in [MULTISEEK_ORDERING_PREFIX, MULTISEEK_REPORT_TYPE]:
                assert not field.field_name.startswith(pfx), "Field names cannot start with '" + pfx + "'"
        self.fields.append(field)
        self.field_by_name = dict([(f.label, f) for f in self.fields])

        # Check if every label is unique
        assert len(self.field_by_name.keys()) == len(self.fields), "All fields must have unique names"

    def field_by_type(self, type, request=None):
        """Return a list of fields by type."""
        fields = self.get_fields(request)
        return [field for field in fields if field.type == type]

    def extract(self, attr, request=None):
        """Extract an attribute out of every field."""
        return [getattr(field, attr) for field in self.get_fields(request)]

    def parse_field(self, field):
        """Parse a field (from JSON)

        :param field: dict containing 'field', 'operation' and 'value' elements.
        :type field: dict
        :returns: QueryObject
        :rtype: multiseek.logic.QueryObject subclass
        """
        # prev_op key is OPTIONAL
        for key in ["field", "operator", "value"]:
            if key not in field:
                raise ParseError("Key %s not found in field %r" % (key, field))

        f = self.get_field_by_name(field["field"])
        if f is None:
            raise UnknownField("Field type %r not found!" % field)

        if field["operator"] not in [str(x) for x in f.ops]:
            raise UnknownOperation(
                "Operation %r not valid for field %r. Valid operators: %s"
                % (field["operator"], field["field"], [str(x) for x in f.ops])
            )

        if field.get("prev_op", None) not in [AND, OR, ANDNOT, None]:
            raise UnknownOperation("%r" % field)

        try:
            if f.impacts_query(field["value"], field["operator"]):
                return f.query_for(field["value"], field["operator"])
        except (ValueError, TypeError, OverflowError) as e:
            # A value the field cannot read (e.g. a malformed date) is a
            # parse error shown to the user, not a server error.
            raise ParseError("Invalid value %r for field %r" % (field["value"], field["field"])) from e

    def get_query_recursive(self, data, errors):
        """Recursively build a query from a parsed list of elements.

        `errors` is mutated in place with ``(exception, element)`` tuples for
        any fields that fail to parse. It is passed in explicitly so this
        method is safe to call from concurrent requests against the same
        module-cached registry instance.
        """

        ret = None

        for elem in data[1:]:
            if isinstance(elem, list):
                qobj = self.get_query_recursive(elem, errors)
                prev_op = elem[0]
            else:
                try:
                    qobj = self.parse_field(elem)
                except (ParseError, UnknownOperation, QueryMakesNoSense) as e:
                    # Log the full context so the server log shows what blew
                    # up, beyond the bare exception that goes back to the UI.
                    logger.warning("multiseek: failed to parse field elem=%r: %s", elem, e, exc_info=True)
                    errors.append((e, elem))
                    continue

                prev_op = elem.get("prev_op", None)

            if qobj is None:
                # parse_field returned None because impacts_query() returned
                # False (the operator+value combination doesn't constrain the
                # query — e.g. CONTAINS with empty value), or every child of a
                # nested frame was itself a no-op. This is a silent skip, not
                # an error: it would be misleading to flag the default empty
                # field as a parse failure.
                continue

            if ret is None:
                ret = qobj
                continue

            if prev_op == AND:
                ret = ret & qobj
            elif prev_op == OR:
                ret = ret | qobj
            elif prev_op == ANDNOT:
                ret = ret & ~Q(qobj)
            else:
                raise UnknownOperation("%s not expected" % elem.get("prev_op", None))

        return ret

    def get_query(self, data: list, errors: list | None = None) -> Q | None:
        """Return a Django ``Q`` object for the given parsed form data.

        Pass ``errors`` as a list to collect ``(exception, element)`` tuples
        for fields that fail to parse. When omitted, parse errors are
        silently discarded.
        """
        if errors is None:
            errors = []
        return self.get_query_recursive(data, errors)

    def get_report_types(self, request=None):
        return [x for x in self.report_types if x.enabled(request)]

    def get_report_type(self, data, request=None):
        default_retval = ""
        report_types = self.get_report_types(request)

        if report_types:
            # The first report type *available to this request*; the first
            # registered one may be hidden from this user.
            default_retval = report_types[0].id

        if data is None or isinstance(data, list) or "report_type" not in data:
            return default_retval

        try:
            idx = int(data["report_type"])
        except (ValueError, IndexError, TypeError):
            return default_retval

        try:
            return report_types[idx].id
        except IndexError:
            return default_retval

    def get_default_queryset_for_model(self):
        return self.model.objects.all()

    def apply_ordering_to_queryset(self, qs, data):
        sb = []

        ordering = data.get("ordering")
        if ordering:
            for no, element in enumerate(self.order_boxes):
                key, key_dir = get_ordering_key_name(no)
                if key in ordering:
                    try:
                        sort_idx = int(ordering[key])
                    except (TypeError, ValueError):
                        continue

                    try:
                        srt = self.ordering[sort_idx].field
                    except (IndexError, TypeError, ValueError):
                        continue

                    if not srt:
                        continue

                    if key_dir in ordering and ordering[key_dir] == "1":
                        srt = "-" + srt

                    sb.append(srt)

            if sb:
                qs = qs.order_by(*sb)

        return qs

    def get_query_for_model(
        self,
        data: dict | list | None,
        removed_manually: list[int] | None = None,
        errors: list | None = None,
    ) -> QuerySet:
        if data is None:
            return self.get_default_queryset_for_model()

        # Fix for pre-0.8 versions
        if not isinstance(data, dict):
            data = {"form_data": data}

        query = None
        if "form_data" in data:
            query = self.get_query(data["form_data"], errors=errors)

        retval = self.get_default_queryset_for_model()
        if query is not None:
            retval = retval.filter(query)

        if removed_manually:
            retval = retval.exclude(pk__in=removed_manually)

        return self.apply_ordering_to_queryset(retval, data)

    def validate_form_data(self, data: Any, max_depth: int = 32, max_fields: int | None = None) -> dict:
        """Check decoded form JSON before it is stored (e.g. in the session).

        Returns the form as a dict (pre-0.8 bare lists are wrapped in
        ``{"form_data": ...}``). Raises :class:`ParseError` for a broken
        structure, :class:`UnknownField` for a field this registry does not
        know (any more) and :class:`UnknownOperation` for an unknown join
        (``and`` / ``or`` / ``andnot``).

        A form may hold at most ``max_fields`` conditions (fields) in all
        its frames together; ``None`` means the ``MULTISEEK_MAX_FIELDS``
        setting (default 500). More is a :class:`ParseError`, as is nesting
        deeper than ``max_depth`` frames.

        Values are not interpreted here (that may need database access);
        a value a field cannot read is reported as a parse error when the
        query is built.
        """
        if isinstance(data, list):
            data = {"form_data": data}
        if not isinstance(data, dict):
            raise ParseError("form data must be an object, got %s" % type(data).__name__)

        if "form_data" in data:
            # ``null`` is not a frame either: it would break building the query.
            if max_fields is None:
                max_fields = get_max_fields()
            self._validate_frame(data["form_data"], max_depth, [max_fields])

        ordering = data.get("ordering")
        if ordering is not None:
            if not isinstance(ordering, dict):
                raise ParseError("ordering must be an object")
            for no, _label in enumerate(self.order_boxes):
                key, key_dir = get_ordering_key_name(no)
                if key in ordering:
                    _as_int(ordering[key])

        if data.get("report_type"):
            _as_int(data["report_type"])

        return data

    def _validate_frame(self, frame: Any, depth: int, fields_left: list[int]) -> None:
        # ``fields_left`` is a one-element list shared by all frames of the
        # form: how many more conditions it may hold.
        if depth <= 0:
            raise ParseError("form is nested too deeply")
        if not isinstance(frame, list) or not frame:
            raise ParseError("a frame must be a non-empty list")
        if frame[0] not in (AND, OR, ANDNOT, None):
            raise UnknownOperation("frame join %r" % (frame[0],))

        for elem in frame[1:]:
            if isinstance(elem, list):
                self._validate_frame(elem, depth - 1, fields_left)
                continue
            if not isinstance(elem, dict):
                raise ParseError("unexpected element %r" % (elem,))
            fields_left[0] -= 1
            if fields_left[0] < 0:
                raise ParseError("form has too many conditions")
            for key in ("field", "operator", "value"):
                if key not in elem:
                    raise ParseError("key %s not found in field %r" % (key, elem))
            if not isinstance(elem["field"], str) or not isinstance(elem["operator"], str):
                raise ParseError("field and operator must be strings: %r" % (elem,))
            if elem["value"] is not None and not isinstance(elem["value"], (str, int, float)):
                raise ParseError("unexpected value %r" % (elem["value"],))
            if self.get_field_by_name(elem["field"]) is None:
                raise UnknownField("Field type %r not found!" % (elem["field"],))
            # An operator the field does not know is not rejected here:
            # operators are translated labels, so a form saved or sent in
            # another language names them differently. The query reports
            # it as a form error instead (``get_query``'s ``errors``).
            if elem.get("prev_op") not in (AND, OR, ANDNOT, None):
                raise UnknownOperation("prev_op = %r" % (elem.get("prev_op"),))

    def _recreate_frame_steps(self, element, info):
        result = []
        info.frame += 1

        current_frame = info.frame

        for elem in element[1:]:
            if isinstance(elem, list):
                if not elem:
                    raise ParseError("empty frame")
                result.append({"op": "addFrame", "frame": current_frame, "prevOp": elem[0]})
                result.extend(self._recreate_frame_steps(elem, info))

            else:
                if not isinstance(elem, dict):
                    raise ParseError("unexpected element %r" % (elem,))
                if elem.get("prev_op", None) not in [AND, OR, ANDNOT, None]:
                    raise ParseError("prev_op = %r" % elem.get("prev_op", None))
                for key in ("field", "operator", "value"):
                    if key not in elem:
                        raise ParseError("key %s not found in field %r" % (key, elem))

                field = self.get_field_by_name(elem["field"])
                if field is None:
                    raise UnknownField("Field type %r not found!" % (elem["field"],))

                result.append(
                    {
                        "op": "addField",
                        "frame": current_frame,
                        "field": str(elem["field"]),
                        "operator": str(elem["operator"]),
                        "value": str(field.value_to_web(elem["value"])),
                        "prevOp": elem.get("prev_op", None),
                    }
                )
                info.field += 1

        return result

    def recreate_form_steps(self, data: dict) -> list[dict]:
        """Describe, as JSON-serialisable steps, how to rebuild a given form
        in the browser.

        ``multiseek.js`` replays the steps (``multiseek.applyFormSteps``);
        the page embeds them as data (``json_script``), so no generated code
        runs inline. Each step is a dict with an ``op`` key:

        * ``{"op": "addFrame", "frame": n, "prevOp": ...}``
        * ``{"op": "addField", "frame": n, "field": ..., "operator": ...,
          "value": ..., "prevOp": ...}``
        * ``{"op": "select", "name": ..., "index": n}`` -- select the n-th
          option of the ``<select>`` with that name,
        * ``{"op": "check", "name": ...}`` -- check the checkbox with that name.
        """
        info = _FrameInfo()
        result = []
        if not isinstance(data, dict):
            raise ParseError

        if "form_data" in data and data["form_data"] is not None:
            if not isinstance(data["form_data"], list):
                raise ParseError("form_data must be a list")
            result = self._recreate_frame_steps(data["form_data"], info)

        ordering = data.get("ordering")
        if ordering is None:
            if self.default_ordering:
                ordering = self.default_ordering

        if ordering:
            if not isinstance(ordering, dict):
                raise ParseError("ordering must be an object")
            for no, elem in enumerate(self.order_boxes):
                key = "%s%s" % (MULTISEEK_ORDERING_PREFIX, no)
                if key in ordering:
                    result.append({"op": "select", "name": key, "index": _as_int(ordering[key])})
                key = key + "_dir"
                if key in ordering:
                    if ordering[key] == "1":
                        result.append({"op": "check", "name": key})

        if "report_type" in data:
            if data["report_type"]:
                result.append({"op": "select", "name": MULTISEEK_REPORT_TYPE, "index": _as_int(data["report_type"])})

        return result

    def recreate_form(self, data):
        """Recreate a JavaScript code to create a given form, basing
        on a list.

        Kept for backwards compatibility: the bundled templates no longer
        embed this code (a Content-Security-Policy without ``'unsafe-inline'``
        would block it); they pass :meth:`recreate_form_steps` as JSON to
        ``multiseek.js`` instead.

        :returns: Javascript code to embed on the multiseek form page, which
        will recreate form
        :rtype: safestr
        """
        return form_steps_to_js(self.recreate_form_steps(data))


def form_steps_to_js(steps: list[dict]) -> str:
    """JavaScript source replaying :meth:`MultiseekRegistry.recreate_form_steps`
    (the pre-0.11 inline-script format)."""
    result = []
    foundation = []
    for step in steps:
        op = step["op"]
        if op == "addFrame":
            result.append("$('#frame-%s').multiseekFrame('addFrame', %s)" % (step["frame"], js_string(step["prevOp"])))
        elif op == "addField":
            prev_op = step["prevOp"]
            prev_op = "null" if prev_op is None else js_string(prev_op)
            result.append(
                "$('#frame-%i').multiseekFrame('addField', %s, %s, %s, %s)"
                % (
                    step["frame"],
                    js_string(step["field"]),
                    js_string(step["operator"]),
                    js_string(step["value"]),
                    prev_op,
                )
            )
        elif op == "select":
            result.append(
                '\t\t$("select[name=%s] option").eq(%i).prop("selected", true)' % (step["name"], step["index"])
            )
        elif op == "check":
            result.append('\t\t$("input[name=%s]").attr("checked", true)' % step["name"])
            foundation.append('\t\t\t$("input[name=%s]").next().toggleClass("checked", true)' % step["name"])

    ret = ";\n".join(result) + ";\n"
    if foundation:
        ret += "\t\tif (window.Foundation) {\n" + ";\n".join(foundation) + "\n\t\t}\n"
    return ret


def create_registry(model: type[Model] | None, *args: QueryObject, **kw: Any) -> MultiseekRegistry:
    r = MultiseekRegistry()
    r.model = model
    for field in args:
        r.add_field(field)

    known_kwargs = ["ordering", "report_types"]
    for arg in known_kwargs:
        if arg in kw:
            setattr(r, arg, kw.pop(arg))

    if "default_ordering" in kw:
        r.set_default_ordering(*kw.pop("default_ordering"))
    if kw.keys():
        raise Exception("Unknown kwargs passed")
    return r


_cached_registry = {}


def get_registry(registry: str | MultiseekRegistry | Any) -> MultiseekRegistry:
    if isinstance(registry, str):
        if registry not in _cached_registry:
            m = importlib.import_module(registry).registry
            _cached_registry[registry] = m
        return _cached_registry[registry]

    return registry
