import json
from unittest import TestCase

import pytest
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from unittest.mock import MagicMock

from multiseek.logic import (
    AND,
    CONTAINS,
    DIFFERENT,
    EQUAL,
    EQUALITY_OPS_ALL,
    GREATER,
    GREATER_OR_EQUAL,
    IN_RANGE,
    LESSER,
    LESSER_OR_EQUAL,
    MULTISEEK_ORDERING_PREFIX,
    NOT_CONTAINS,
    NOT_STARTS_WITH,
    OR,
    RANGE,
    RANGE_OPS,
    STRING,
    STRING_OPS,
    AbstractNumberQueryObject,
    AutocompleteQueryObject,
    DateQueryObject,
    DecimalQueryObject,
    IntegerQueryObject,
    MultiseekRegistry,
    Ordering,
    ParseError,
    QueryObject,
    RangeQueryObject,
    ReportType,
    StringQueryObject,
    UnknownField,
    UnknownOperation,
    create_registry,
    get_registry,
)
from multiseek.models import SearchForm
from multiseek.util import make_field

test_json = json.dumps(
    {
        "form_data": [
            None,
            dict(
                field="foo",
                operator=str(EQUALITY_OPS_ALL[0]),
                value="foo",
                prev_op=None,
            ),
        ]
    }
)

test_buggy_json = json.dumps({"form_data": [None]})

# JSON that's impossible to parse ('text field contains NULL' instead of 'equals NULL')
test_impossible_json = json.dumps(
    {
        "form_data": [
            None,
            dict(
                field="foo",
                operator=str(STRING_OPS[0]),  # "CONTAINS"
                value=None,
                prev_op=None,
            ),
        ]
    }
)


def py3k_test_string(s):
    return s.replace("u'", "'").replace('u"', '"').replace(", u'", ", '")


class TestQueryObject(TestCase):
    def setUp(self):
        class MyQueryObject(QueryObject):
            field_name = "foo"

        self.q = MyQueryObject()

    def test_value_from_web(self):
        self.assertEqual(123, self.q.value_from_web(123))

    def test_query_for(self):
        res = self.q.query_for("foobar", DIFFERENT)
        self.assertEqual(py3k_test_string("(NOT (AND: (u'foo', u'foobar')))"), str(res))

    def test_query_for_raises(self):
        self.assertRaises(UnknownOperation, self.q.query_for, "foobar", "unknown operation")


class TestStringQueryObject(TestCase):
    def setUp(self):
        class MyStringQueryObject(StringQueryObject):
            field_name = "foo"

        self.q = MyStringQueryObject()

    def test_query_for(self):
        args = [
            (DIFFERENT, "(NOT (AND: (u'foo', u'foobar')))"),
            (NOT_CONTAINS, "(NOT (AND: (u'foo__icontains', u'foobar')))"),
            (NOT_STARTS_WITH, "(NOT (AND: (u'foo__startswith', u'foobar')))"),
        ]

        for param, result in args:
            res = self.q.real_query("foobar", param)
            self.assertEqual(str(res), py3k_test_string(result))

    def test_query_for_raises(self):
        self.assertRaises(UnknownOperation, self.q.real_query, "lol", "bad operation")


class TestAutocompleteQueryObject(TestCase):
    def test_value_from_web(self):
        q = AutocompleteQueryObject("foo")

        q.model = MagicMock()
        q.model.objects.get.return_value = True
        self.assertEqual(q.value_from_web(None), None)
        self.assertEqual(q.value_from_web("foo"), None)
        self.assertEqual(q.value_from_web(1), True)

    def test_value_to_web(self):
        q = AutocompleteQueryObject("foo")
        q.model = MagicMock()
        q.model.objects.get.return_value = True

        self.assertEqual(q.value_to_web(1), '[1, "True"]')

    def test_value_to_web_None(self):
        q = AutocompleteQueryObject("foo")
        q.model = ContentType
        self.assertEqual(q.value_to_web("null"), '[null, ""]')

    @pytest.mark.django_db
    def test_value_to_web_bug(self):
        q = AutocompleteQueryObject("fo", model=SearchForm)
        self.assertEqual(q.value_to_web(1), '[null, ""]')


class TestAbstractNumberQueryObject(TestCase):
    def test_real_query(self):
        a = AbstractNumberQueryObject("f")
        b = a.real_query(10, DIFFERENT)
        assert str(b) == "(NOT (AND: ('f', 10)))"
        b = a.real_query(10, EQUAL)
        assert str(b) == "(AND: ('f', 10))"


class TestRangeQueryObject(TestCase):
    def test_value_from_web(self):
        r = RangeQueryObject("foo")
        self.assertEqual(r.value_from_web("[1,2]"), [1, 2])
        self.assertEqual(r.value_from_web('["1","2"]'), [1, 2])
        self.assertEqual(r.value_from_web("[1,2,3]"), None)
        self.assertEqual(r.value_from_web('["foo","bar"]'), None)
        self.assertEqual(r.value_from_web("123"), None)

        self.assertRaises(UnknownOperation, r.real_query, [1, 2], "foo")

        res = r.real_query([1, 2], RANGE_OPS[1])

        s1 = "(NOT (AND: (u'foo__gte', 1), (u'foo__lte', 2)))"
        maybe_this = str(res) == py3k_test_string(s1)

        s2 = "(NOT (AND: (u'foo__lte', 2), (u'foo__gte', 1)))"
        maybe_that = str(res) == py3k_test_string(s2)

        self.assertTrue(maybe_that or maybe_this)


class TestIntegerQueryObject(TestCase):
    def test_value_from_web(self):
        r = IntegerQueryObject("foo")
        self.assertEqual(r.value_from_web("123"), 123)

        self.assertRaises(UnknownOperation, r.real_query, 123, "foo")

        res = r.real_query(123, str(LESSER_OR_EQUAL))
        self.assertEqual(str(res), py3k_test_string("(AND: (u'foo__lte', 123))"))


class _user:
    def return_true(self):
        return True

    is_authenticated = property(return_true)


class FakeRequest:
    def __init__(self):
        self.user = _user()


class TestMultiseekRegistry(TestCase):
    def setUp(self):
        self.registry = MultiseekRegistry()
        self.registry.add_field(StringQueryObject("foo"))
        self.registry.add_field(RangeQueryObject("bar"))
        self.registry.add_field(RangeQueryObject("quux", public=False))
        self.registry.report_types = [
            ReportType("list", "List"),
            ReportType("table", "Table"),
        ]
        self.registry.ordering = [
            Ordering("foo", "Foo"),
            Ordering("bar", "Bar"),
        ]

    def test_add_field_raises(self):
        self.assertRaises(AssertionError, self.registry.add_field, StringQueryObject("foo"))

    def test_field_by_type(self):
        self.assertEqual(len(self.registry.field_by_type(STRING)), 1)

        self.assertEqual(len(self.registry.field_by_type(RANGE, FakeRequest())), 2)

    def test_extract(self):
        self.assertEqual(self.registry.extract("field_name"), ["foo", "bar"])

        self.assertEqual(self.registry.extract("field_name", FakeRequest()), ["foo", "bar", "quux"])

    def test_parse_field(self):
        self.assertRaises(ParseError, self.registry.parse_field, {})

        self.assertRaises(
            UnknownField,
            self.registry.parse_field,
            dict(field="XXX", operator="IS", value="LOL", prev_op=None),
        )

        self.assertRaises(
            UnknownOperation,
            self.registry.parse_field,
            dict(field="foo", operator="XXX", value="FO", prev_op=None),
        )

        res = self.registry.parse_field(dict(field="foo", operator=EQUALITY_OPS_ALL[0], value="foo", prev_op=None))

        self.assertEqual(str(res), py3k_test_string("(AND: (u'foo', u'foo'))"))

    def test_get_recursive_list(self):
        input = [
            None,
            [
                None,
                [
                    None,
                    dict(
                        field="foo",
                        operator=str(EQUALITY_OPS_ALL[0]),
                        value="foo",
                        prev_op=None,
                    ),
                ],
            ],
            dict(
                field="foo",
                operator=str(EQUALITY_OPS_ALL[0]),
                value="bar",
                prev_op="BAD OP",
            ),
        ]

        errors = []
        self.registry.get_query(input, errors=errors)
        self.assertEqual(len(errors), 1)

        input[2]["prev_op"] = OR

        errors = []
        res = self.registry.get_query(input, errors=errors)
        self.assertEqual(str(res), py3k_test_string("(OR: (u'foo', u'foo'), (u'foo', u'bar'))"))
        self.assertEqual(len(errors), 0)

    def test_get_query_errors(self):
        """A truly malformed payload (unknown operator) is logged as an error."""
        payload = json.dumps(
            {
                "form_data": [
                    None,
                    dict(
                        field="foo",
                        operator="NOT A REAL OPERATOR",
                        value="hello",
                        prev_op=None,
                    ),
                ]
            }
        )
        errors = []
        self.registry.get_query(json.loads(payload)["form_data"], errors=errors)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0][0], UnknownOperation)

    def test_get_query_no_op_field_is_not_an_error(self):
        """impacts_query=False means "this clause has no effect" (e.g. CONTAINS
        with empty value). Pre-fix this was wrongly logged as UnknownOperation,
        causing users who clicked Send Query without typing in the default field
        to see a misleading "Errors occurred" banner."""
        errors = []
        # test_impossible_json: field=foo, operator=CONTAINS, value=None
        # StringQueryObject.impacts_query("", CONTAINS) returns False.
        self.registry.get_query(json.loads(test_impossible_json)["form_data"], errors=errors)
        self.assertEqual(errors, [], "impacts_query=False must not produce an error")

    def test_registry_does_not_store_errors_as_instance_state(self):
        """Regression test for the cached-singleton race.

        Pre-fix the registry kept `self.errors` and reset/mutated it on
        every `get_query` call; concurrent requests against the same
        module-cached registry would clobber each other. Post-fix the
        attribute does not exist.
        """
        self.registry.get_query(json.loads(test_impossible_json)["form_data"])
        self.assertFalse(
            hasattr(self.registry, "errors"),
            "MultiseekRegistry must not carry errors as instance state",
        )

    def test_get_query_errors_lists_are_independent(self):
        """Two get_query calls each get their own errors list with no
        cross-contamination. Pre-fix this was impossible because both
        calls wrote to the same self.errors."""
        bad_payload = json.dumps(
            {
                "form_data": [
                    None,
                    dict(field="foo", operator="BOGUS OP", value="x", prev_op=None),
                ]
            }
        )
        errors_a = []
        errors_b = []

        self.registry.get_query(json.loads(bad_payload)["form_data"], errors=errors_a)
        self.registry.get_query(json.loads(test_json)["form_data"], errors=errors_b)

        self.assertEqual(len(errors_a), 1)
        self.assertEqual(len(errors_b), 0)

    def test_get_query(self):
        gq = self.registry.get_query(json.loads(test_json)["form_data"])
        self.assertEqual(str(gq), py3k_test_string("(AND: (u'foo', u'foo'))"))

    def test_get_query_for_model(self):
        self.registry.model = MagicMock()
        self.registry.get_query_for_model(json.loads(test_json))
        self.registry.get_query_for_model(None)

    def test_get_query_for_model_bug(self):
        self.registry.model = MagicMock()
        self.registry.get_query_for_model(json.loads(test_buggy_json))

    def test_recreate_form(self):
        op = str(EQUALITY_OPS_ALL[0])
        fld_noop = dict(field="foo", operator=op, value="foo", prev_op=None)
        fld_and = dict(field="foo", operator=op, value="foo", prev_op=AND)
        fld_or = dict(field="foo", operator=op, value="foo", prev_op=OR)
        res = self.registry.recreate_form(
            {
                "form_data": [
                    None,
                    fld_noop,
                    fld_or,
                    [AND, fld_noop, fld_or],
                    fld_and,
                    [OR, fld_noop, fld_or],
                ],
                "ordering": {
                    "%s1" % MULTISEEK_ORDERING_PREFIX: "1",
                    "%s1_dir" % MULTISEEK_ORDERING_PREFIX: "1",
                },
                "report_type": "1",
            }
        )

        self.maxDiff = None

        ex = """$('#frame-0').multiseekFrame('addField', "foo", "equals", "foo", null);
$('#frame-0').multiseekFrame('addField', "foo", "equals", "foo", "or");
$('#frame-0').multiseekFrame('addFrame', "and");
$('#frame-1').multiseekFrame('addField', "foo", "equals", "foo", null);
$('#frame-1').multiseekFrame('addField', "foo", "equals", "foo", "or");
$('#frame-0').multiseekFrame('addField', "foo", "equals", "foo", "and");
$('#frame-0').multiseekFrame('addFrame', "or");
$('#frame-2').multiseekFrame('addField', "foo", "equals", "foo", null);
$('#frame-2').multiseekFrame('addField', "foo", "equals", "foo", "or");
\t\t$("select[name=order_1] option").eq(1).prop("selected", true);
\t\t$("input[name=order_1_dir]").attr("checked", true);
\t\t$("select[name=_ms_report_type] option").eq(1).prop("selected", true);
\t\tif (window.Foundation) {
\t\t\t$("input[name=order_1_dir]").next().toggleClass("checked", true)
\t\t}\n"""

        self.assertEqual(ex, res)

    def test_recreate_form_escapes_values(self):
        # An autocomplete value is JSON with the label inside; a ``"`` in the
        # label used to break JSON.parse, a ``'`` the whole script.
        op = str(EQUALITY_OPS_ALL[0])
        value = json.dumps([1, 'Pismo "Zdrowie" O\'Brien</script><b>'])
        res = self.registry.recreate_form(
            {"form_data": [None, dict(field="foo", operator=op, value=value, prev_op=None)]}
        )
        line = res.splitlines()[0]
        prefix = "$('#frame-0').multiseekFrame('addField', "
        self.assertTrue(line.startswith(prefix))
        self.assertNotIn("</script>", res)
        args = json.loads("[" + line[len(prefix) : -2] + "]")
        self.assertEqual(args, ["foo", "equals", value, None])
        self.assertEqual(json.loads(args[2]), json.loads(value))

    def test_recreate_form_rejects_non_index_ordering(self):
        form = {
            "form_data": [None],
            "ordering": {"%s0" % MULTISEEK_ORDERING_PREFIX: "1).x(alert(1)"},
        }
        self.assertRaises(ParseError, self.registry.recreate_form, form)

    def test_create_registry(self):
        create_registry(None, StringQueryObject("foo"))

    def test_get_registry(self):
        r = get_registry("test_app.multiseek_registry")
        from test_app.multiseek_registry import registry

        self.assertEqual(r, registry)

    def test_bug_3(self):
        f = self.registry.fields[0]
        v = self.registry.fields[0].ops[0]
        value = "foo"

        field = make_field(f, v, value)
        field_or = make_field(f, v, value, "lol")

        form = {"form_data": [None, field, field, field, field_or]}

        self.assertRaises(ParseError, self.registry.recreate_form, form)


def test_impacts_query_IntegerQueryObject():
    a = IntegerQueryObject("foo")
    assert a.impacts_query(None, EQUAL)
    assert a.impacts_query(None, DIFFERENT)
    assert not a.impacts_query(None, GREATER_OR_EQUAL)


def test_impacts_query_DecimalQueryObject():
    a = DecimalQueryObject("foo")
    assert a.impacts_query(None, EQUAL)
    assert a.impacts_query(None, DIFFERENT)
    assert not a.impacts_query(None, GREATER_OR_EQUAL)


def test_impacts_query_StringQueryObject():
    a = StringQueryObject("foo")
    assert a.impacts_query(None, EQUAL)
    assert a.impacts_query(None, DIFFERENT)
    assert not a.impacts_query(None, CONTAINS)
    assert not a.impacts_query(None, NOT_CONTAINS)


@pytest.mark.parametrize(
    "operation",
    [IN_RANGE, EQUAL, DIFFERENT, GREATER_OR_EQUAL, GREATER, LESSER_OR_EQUAL, LESSER],
)
def test_DateQuery_operation(operation):
    """Test that DateQuery.real_query gives a correct Query for
    each of operator type"""

    value = timezone.now()
    if operation == IN_RANGE:
        value = [value, value]
    assert DateQueryObject("foo").real_query(value, operation) is not None
