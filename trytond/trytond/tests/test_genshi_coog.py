# This file is part of Coog. The COPYRIGHT file at the top level of
# this repository contains the full copyright notices and license terms.
"""Tests of Coog's genshi and Python sandboxes

trytond/__init__.py applies _safe_genshi_coog instead of trytond's
genshi_patch, so test_genshi runs trytond's tests against Coog's sandbox. The
tests of test_genshi that do not match Coog's behaviour are skipped or
commented there, and covered here.
"""
import ast
import builtins
import datetime
import hashlib
import os
import time
import types

from genshi.template import MarkupTemplate, NewTextTemplate, TextTemplate
from genshi.template.eval import UndefinedError

from trytond.config import config
from trytond._safe_python_coog import (
    Checker, ModuleNamespace, SandboxError, sandbox_builtins)
from unittest import TestCase

# sha256 of trytond/_safe_genshi.py when Coog's copy was last compared to it
UPSTREAM_SANDBOX_SHA256 = (
    '790e04f8dc16872d5a0844bf792c5326b272a2d8707984a171e1431c8720ed17')


class UpstreamSandboxTestCase(TestCase):
    "Test trytond's genshi sandbox did not change"

    def test_upstream_sandbox_unchanged(self):
        "Test trytond/_safe_genshi.py is the one Coog's copy was compared to"
        path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)), '_safe_genshi.py')
        with open(path, 'rb') as fp:
            digest = hashlib.sha256(fp.read()).hexdigest()
        self.assertEqual(
            digest, UPSTREAM_SANDBOX_SHA256,
            "trytond/_safe_genshi.py changed: port what is relevant to "
            "_safe_genshi_coog / _safe_python_coog, check test_genshi, then "
            "update UPSTREAM_SANDBOX_SHA256")


class GenshiCoogTestCase(TestCase):
    "Test what Coog's genshi sandbox does differently"

    def test_getattr(self):
        "Test getattr checks the attribute name"
        class A:
            foo = 42

        self.assertEqual(
            str(TextTemplate("${getattr(a, 'foo')}").generate(a=A())), '42')
        self.assertEqual(
            str(TextTemplate("${getattr(a, 'bar', 1)}").generate(a=A())),
            '1')
        with self.assertRaisesRegex(
                SandboxError, "invalid attribute '__class__'"):
            str(TextTemplate("${getattr(a, '_' * 2 + 'class__')}")
                .generate(a=A()))

        # test_genshi.test_no_genshi_eval_with_default_builtins
        default_xml = (
            """
            <?python
            def f(getattr=getattr):
                return getattr
            g = f()
            ?>
            \n"""
            '<p>'
            '${g(f, "__builtins__")}'
            '</p>')
        with self.assertRaisesRegex(
                SandboxError, "invalid attribute '__builtins__'"):
            str(MarkupTemplate(default_xml).generate())

    def test_no_fstring_abuse(self):
        "Test abusing f-string doesn't work"
        # test_genshi.test_no_fstring_abuse
        with self.assertRaisesRegex(
                SandboxError, "invalid attribute '__globals__'"):
            str(TextTemplate("""${f'{hack.__globals__["__builtins__"]}'}""")
                .generate(hack=lambda x: x))

    def test_no_match_abuse(self):
        "Test abusing match statement doesn't work"
        # test_genshi.test_no_match_abuse
        class A:
            foo = 42

        tmpl = """
        <?python
        match o:
            case object(__getattribute__=g):
                pass
        ?>
        <p>${g('foo')}</p>
        """
        with self.assertRaisesRegex(
                SandboxError,
                "invalid match case attribute '__getattribute__'"):
            str(MarkupTemplate(tmpl).generate(o=A()))

    def test_error_source(self):
        "Test the sandbox error of a template gives the expression refused"
        with self.assertRaises(SandboxError) as cm:
            MarkupTemplate(
                '<div><p>${1 + 1}</p><p>${ ().__class__ }</p></div>')
        self.assertEqual(cm.exception.source.strip(), '().__class__')

    def test_strptime(self):
        "Test datetime.strptime works in templates"
        self.assertEqual(
            str(TextTemplate(
                    "${datetime.datetime.strptime('2020-01-02', '%Y-%m-%d')"
                    ".date()}").generate(datetime=datetime)),
            '2020-01-02')

    def test_datetime_namespace(self):
        "Test templates can use the namespace of datetime, read-only"
        namespace = ModuleNamespace(datetime)
        for expression, result in [
                ("datetime.date(2020, 1, 2).strftime('%d/%m/%Y')",
                    '02/01/2020'),
                ("datetime.datetime.strptime('2020-01-02', '%Y-%m-%d').year",
                    '2020'),
                ("datetime.date.today() == today", 'True'),
                ("datetime.timedelta(days=1).days", '1'),
                ]:
            with self.subTest(expression=expression):
                self.assertEqual(
                    str(TextTemplate('${%s}' % expression).generate(
                            datetime=namespace, today=datetime.date.today())),
                    result)
        for template in [
                "${datetime.unknown}",
                "${getattr(datetime, 'unknown')}",
                "{% python\ndatetime.date = None\n%}",
                ]:
            with self.subTest(template=template):
                with self.assertRaises((UndefinedError, AttributeError)):
                    str(NewTextTemplate(template).generate(datetime=namespace))

    def test_sandbox_disabled(self):
        "Test the sandbox can be disabled with the configuration"
        if not config.has_section('genshi'):
            config.add_section('genshi')
        sandbox = config.get('genshi', 'sandbox', default='True')
        self.addCleanup(config.set, 'genshi', 'sandbox', sandbox)
        tmpl = "${().__class__.__name__} ${open.__name__} ${True['__class__']}"

        config.set('genshi', 'sandbox', 'False')
        self.assertEqual(
            str(TextTemplate(tmpl).generate()), "tuple open <class 'bool'>")

        config.set('genshi', 'sandbox', 'True')
        with self.assertRaisesRegex(
                SandboxError, "invalid attribute '__class__'"):
            str(TextTemplate(tmpl).generate())

    def test_datetime_c_imports(self):
        "Test the datetime methods importing time work in templates"
        date = datetime.date(2020, 1, 2)
        for expression, result in [
                ("date.strftime('%d/%m/%Y')", '02/01/2020'),
                ("datetime.datetime(2020, 1, 2, 3, 4).strftime('%H:%M')",
                    '03:04'),
                ("date.timetuple().tm_yday", '2'),
                ("datetime.date.today() == today", 'True'),
                ]:
            with self.subTest(expression=expression):
                self.assertEqual(
                    str(TextTemplate('${%s}' % expression).generate(
                            datetime=datetime, date=date,
                            today=datetime.date.today())),
                    result)

    def test_no_import_through_builtins(self):
        "Test the __import__ of the builtins only gives what C code imports"
        from genshi.template.eval import BUILTINS
        for name in ['time', '_strptime']:
            BUILTINS['__import__'](name)
        for name in ['os', 'sys', 'importlib', 'builtins']:
            with self.subTest(name=name), self.assertRaises(ImportError):
                BUILTINS['__import__'](name)


SANDBOX_BUILTINS = sandbox_builtins({
        k: getattr(builtins, k) for k in [
            'getattr', 'hasattr', 'setattr', 'delattr', 'type', 'eval', 'str',
            'list', 'map', 'Exception', 'True', 'False', 'None']})


class _Record:
    name = 'record'


def run(body, checker=None, **variables):
    "Run body as the body of a function, return its result"
    code = 'def f():\n%s\nresult = f()\n' % '\n'.join(
        '    ' + line for line in body.splitlines())
    if checker is None:
        checker = Checker(format=True)
    tree = checker.prepare(ast.parse(code))
    globals_ = dict(variables, __builtins__=SANDBOX_BUILTINS)
    locals_ = {}
    exec(compile(tree, '', 'exec'), globals_, locals_)
    return locals_['result']


class PythonSandboxTestCase(TestCase):
    "Test the Python sandbox"

    def assertForbidden(self, body, checker=None, **variables):
        with self.assertRaises(SandboxError):
            run(body, checker=checker, **variables)

    def test_escapes(self):
        "Test known ways out of the restricted builtins"
        for body in [
                # Dotted access
                "return [c for c in ().__class__.__base__.__subclasses__() "
                "if c.__name__ == '_wrap_close'][0].__init__.__globals__",
                "return f'{().__class__}'",
                "return f'{1:{().__class__}}'",
                # Attributes read without a dotted access
                "match str:\n    case str(__class__=b):\n        return b",
                "match '{0.__class__}':\n"
                "    case str(format=f):\n        return f(1)",
                # Frames
                "return (x for x in [1]).gi_frame.f_back",
                "try:\n    1 / 0\n"
                "except Exception as e:\n    return e.__traceback__",
                # Dynamic access
                "return getattr(getattr((), '__class__'), '__base__')",
                "return getattr((), '_' * 2 + 'class' + '_' * 2)",
                "return hasattr((), '__class__')",
                "return '{0.__class__.__mro__}'.format(1)",
                "return '{x.__class__}'.format_map({'x': 1})",
                "return str.format('{0.__class__}', 1)",
                "f = getattr('{0.__class__}', 'format')\nreturn f(1)",
                "return list(map(str.format_map, ['{x.__class__}'], "
                "[{'x': 1}]))",
                # Names
                "return __builtins__",
                "_x = 1\nreturn _x",
                ]:
            with self.subTest(body=body):
                self.assertForbidden(body)

    def test_setattr(self):
        "Test sandboxed setattr"
        record = _Record()
        self.assertForbidden(
            "setattr(record, '__class__', int)", record=record)
        run("setattr(record, 'name', 'new')", record=record)
        self.assertEqual(record.name, 'new')

    def test_delattr(self):
        "Test sandboxed delattr"
        record = _Record()
        record.name = 'new'
        self.assertForbidden("delattr(record, '__class__')", record=record)
        self.assertForbidden(
            "delattr(record, '_' * 2 + 'class' + '_' * 2)", record=record)
        run("delattr(record, 'name')", record=record)
        self.assertEqual(record.name, 'record')

    def test_namespace_builtins(self):
        "Test the builtins giving a namespace as a dict are removed"
        builtins_ = sandbox_builtins(vars(builtins))
        for name in ['vars', 'globals', 'locals']:
            with self.subTest(name=name):
                self.assertNotIn(name, builtins_)
        # Not reported: a local variable may have the name
        self.assertEqual(
            Checker(builtins=True).find_issues(
                ast.parse("vars = [1]\nx = vars[0]")), [])

    def test_unsafe_builtins(self):
        "Test builtins evaluating strings are removed"
        self.assertNotIn('eval', SANDBOX_BUILTINS)
        with self.assertRaises(NameError):
            run("return eval('1')")

    def test_builtins_reported(self):
        "Test the builtins the sandbox takes away are reported on demand"
        tree = ast.parse('\n'.join([
                    "a = eval('1')",
                    "b = exec",
                    "c = type(1)",
                    "d = type('X', (), {})",
                    "eval = 1",
                    ]))
        self.assertEqual(Checker().find_issues(tree), [])
        issues = Checker(builtins=True).find_issues(tree)
        self.assertEqual(
            [(i.lineno, i.kind, i.name) for i in issues], [
                (1, 'builtin', 'eval'),
                (2, 'builtin', 'exec'),
                (4, 'builtin', 'type'),
                ])

    def test_type(self):
        "Test type only gives the type of an object"
        self.assertIs(run("return type(1)"), int)
        with self.assertRaises(TypeError):
            run("return type('X', (), {})")
        # type(type(0)) would be the real type, creating classes
        for body in [
                "return type(type(1))",
                "return type(type(0))('X', (), {})",
                ]:
            with self.subTest(body=body):
                self.assertForbidden(body)

    def test_str_subclass_attribute(self):
        "Test attribute names lying to the checks through a str subclass"
        # Reported escape: a str subclass created with type(type(0)), whose
        # startswith hides the "_"
        self.assertForbidden(
            "T = type(type(0))\n"
            "S = T('S', (str,), {'startswith': lambda self, *a: False})\n"
            "u = '_' + '_'\n"
            "c = getattr(1, S(u + 'class' + u))\n"
            "return getattr(getattr(c, S(u + 'base' + u)), "
            "S(u + 'subclasses' + u))()")

        # Whatever its methods, a name that is not exactly a str is refused
        # (the class is built here: the sandbox cannot build it)
        class Lying(str):
            def startswith(self, *args):
                return False

            def __eq__(self, other):
                return other == '__name__'

            def __hash__(self):
                return hash('__name__')

        for name in [Lying('__class__'), 1]:
            for body in [
                    "return getattr(1, name)",
                    "return hasattr(1, name)",
                    "setattr(record, name, 1)",
                    ]:
                with self.subTest(name=name, body=body):
                    self.assertForbidden(body, name=name, record=_Record())

    def test_imports(self):
        "Test imports"
        self.assertForbidden("import datetime", checker=Checker())
        self.assertForbidden(
            "from datetime import date", checker=Checker())
        # Allowed: the imported names are checked as attributes
        checker = Checker(imports=True)
        tree = checker.prepare(ast.parse(
                "from datetime import date\nimport datetime as dt"))
        self.assertTrue(tree)
        for code in [
                "from datetime import _divide_and_round",
                "from time import __loader__",
                "import time as _time",
                ]:
            with self.subTest(code=code):
                with self.assertRaises(SandboxError):
                    checker.prepare(ast.parse(code))

    def test_module_namespace(self):
        "Test ModuleNamespace gives the public names but the modules"
        module = types.ModuleType('module')
        module.date = datetime.date
        module._private = 1
        module.time = time
        namespace = ModuleNamespace(module)

        self.assertEqual(
            vars(namespace), {'__name__': 'module', 'date': datetime.date})
        with self.assertRaises(AttributeError):
            namespace.date = None
        with self.assertRaises(AttributeError):
            del namespace.date
        self.assertIs(namespace.date, datetime.date)

        for module in [datetime, time]:
            with self.subTest(module=module.__name__):
                self.assertFalse([
                        name for name, value
                        in vars(ModuleNamespace(module)).items()
                        if isinstance(value, types.ModuleType)])

    def test_format_refused(self):
        "Test format refused"
        checker = Checker()
        for body, message in [
                ("return '{}'.format(1)", "invalid call to 'format'"),
                ("return '{x}'.format_map({'x': 1})",
                    "invalid call to 'format_map'"),
                ("return list(map('{}'.format, [1]))",
                    "invalid attribute 'format'"),
                ]:
            with self.subTest(body=body):
                with self.assertRaisesRegex(SandboxError, message):
                    run(body, checker=checker)

    def test_allowed(self):
        "Test what user code usually does still works"
        record = _Record()
        for body, expected in [
                ("return '{} {}'.format(1, 'a')", "1 a"),
                ("return '{0.name}'.format(record)", "record"),
                ("return '{r.name}'.format_map({'r': record})", "record"),
                ("return record.name", "record"),
                ("return getattr(record, 'name')", "record"),
                ("return getattr(record, 'missing', 1)", 1),
                ("return hasattr(record, 'name')", True),
                ("return f'{record.name}'", "record"),
                ("return datetime.date.__name__", "date"),
                ("return _", 1),
                ]:
            with self.subTest(body=body):
                self.assertEqual(
                    run(body, record=record, datetime=datetime, _=1),
                    expected)

    def test_find_issues(self):
        "Test all issues are reported with their line"
        tree = ast.parse('\n'.join([
                    "a = x.name",
                    "b = ().__class__",
                    "d = getattr(x, '__dict__') + getattr(x, 'name')",
                    "f = '{0.__class__} {1:{2.f_back}} {0.name}'.format(1)",
                    "g = f'{x._private}'",
                    "match x:\n    case C(_a=1, name=2):\n        pass",
                    "from time import __loader__, sleep",
                    "h = _y",
                    ]))
        issues = Checker(imports=True, format=True).find_issues(tree)
        self.assertEqual(
            [(i.lineno, i.kind, i.name) for i in issues], [
                (2, 'attribute', '__class__'),
                (3, 'attribute', '__dict__'),
                (4, 'attribute', '__class__'),
                (4, 'attribute', 'f_back'),
                (5, 'attribute', '_private'),
                (7, 'attribute', '_a'),
                (9, 'attribute', '__loader__'),
                (10, 'name', '_y'),
                ])

    def test_format_lineno(self):
        "Test rewriting format keeps line numbers"
        try:
            run("x = 1\nreturn '{}'.format(1 / 0)")
        except ZeroDivisionError as exc:
            tb = exc.__traceback__
            while tb.tb_next:
                tb = tb.tb_next
            self.assertEqual(tb.tb_lineno, 3)
        else:
            self.fail("No error")
