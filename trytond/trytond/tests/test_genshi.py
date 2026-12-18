# This file is part of Tryton.  The COPYRIGHT file at the top level of
# this repository contains the full copyright notices and license terms.
import unittest

from genshi.template import MarkupTemplate, TextTemplate
from genshi.template.eval import UndefinedError
from genshi.template.loader import TemplateNotFound

from trytond.tests.test_tryton import TestCase


class GenshiTestCase(TestCase):

    def test_no_builtins(self):
        "Test no builtins"
        with self.assertRaises(UndefinedError):
            str(TextTemplate("${open('%s').read()}" % __file__).generate())

    def test_no_private_name(self):
        "Test no private name"
        with self.assertRaisesRegex(ValueError, r"invalid name '__import__'"):
            str(TextTemplate("${__import__('os')}").generate())

    def test_no_private_attribute(self):
        "Test no private attribute"
        with self.assertRaisesRegex(
                ValueError, r"invalid attribute '__getattribute__'"):
            str(TextTemplate("${True.__getattribute__}").generate())

    def test_no_import(self):
        "Test no import"
        with self.assertRaisesRegex(ValueError, r"invalid import"):
            str(MarkupTemplate("<?python import os?>").generate())

    def test_no_import_from(self):
        "Test no import from"
        with self.assertRaisesRegex(ValueError, r"invalid import from"):
            str(MarkupTemplate("<?python from os import popen?>").generate())

    def test_no_subscript_access_to_private(self):
        "Test no subscript access to private attribute"
        with self.assertRaises(UndefinedError):
            str(TextTemplate("${True['__getattribute__']}").generate())

    def test_no_subscript_access_to_private_eval(self):
        "Test no subscript access to computed private attribute"
        with self.assertRaises(UndefinedError):
            str(TextTemplate("${True[key]}").generate(key='__getattribute__'))

    def test_no_access_to_dangerous_internals(self):
        "Test no access to dangerous internals"
        with self.assertRaisesRegex(
                ValueError, "invalid attribute 'gi_frame'"):
            str(TextTemplate("${(y for y in []).gi_frame}")
                .generate())

    def test_no_include_absolute_files_for_data_template(self):
        "Test no include of absolute files for data templates"
        include_xml = (
            '<p xmlns:xi="http://www.w3.org/2001/XInclude">'
            '<xi:include href="/etc/hostname" parse="text"/>'
            '</p>')
        with self.assertRaises(TemplateNotFound):
            str(MarkupTemplate(include_xml).generate())

    def test_no_relative_include_for_data_template(self):
        "Test no relative include for data templates"
        include_xml = (
            '<p xmlns:xi="http://www.w3.org/2001/XInclude">'
            '<xi:include href="README.rst" parse="text"/>'
            '</p>')
        with self.assertRaises(TemplateNotFound):
            str(MarkupTemplate(include_xml).generate())

    def test_no_genshi_eval_with_default_builtins(self):
        "Test abusing the genshi evaluation with builtin names"
        tmpl = (
            """${[eval for eval in [eval]][0]('__import__("os")')}"""
            )
        with self.assertRaises(NameError):
            str(TextTemplate(tmpl).generate())

        tmpl = "${(lambda open=open: open)()('/etc/hostname').read()}"
        with self.assertRaises(NameError):
            str(TextTemplate(tmpl).generate())

        # Coog keeps a sandboxed getattr in templates: the attribute name is
        # refused at runtime with a SandboxError instead of a NameError on
        # getattr (test_genshi_coog.GenshiCoogTestCase.test_getattr)
        # default_xml = (
        #     """
        #     <?python
        #     def f(getattr=getattr):
        #         return getattr
        #     g = f()
        #     ?>
        #     \n"""
        #     '<p>'
        #     '${g(f, "__builtins__")}'
        #     '</p>')
        # with self.assertRaises(NameError):
        #     str(MarkupTemplate(default_xml).generate())

    def test_no_format_abuse(self):
        "Test abusing str.format() / str.format_map() doesn't work"
        with self.assertRaisesRegex(ValueError, "invalid call to 'format'"):
            str(TextTemplate("${'{0.__globals__}'.format(f)}")
                .generate(f=lambda x: x))
        with self.assertRaisesRegex(ValueError, "invalid call to 'format'"):
            str(TextTemplate("${'{h.__globals__}'.format(h=f)}")
                .generate(f=lambda x: x))
        with self.assertRaisesRegex(ValueError, r"invalid call to 'format'"):
            str(TextTemplate("${str.format('{0.__globals__}', f)}")
                .generate(f=lambda x: x))

        with self.assertRaisesRegex(
                ValueError, "invalid call to 'format_map'"):
            str(TextTemplate("${'{0.__globals__}'.format_map([f])}")
                .generate(f=lambda x: x))

    def test_abusing_map(self):
        "Test abusing map to gain access to forbidden callables"
        with self.assertRaisesRegex(ValueError, "invalid attribute 'format'"):
            str(TextTemplate("${map('{0.__globals__}'.format, [f])}")
                .generate(f=lambda x: x))

        with self.assertRaisesRegex(
                ValueError, "invalid attribute 'format_map'"):
            str(TextTemplate(
                    "${map(str.format_map, ['{x.__globals__}'], [{'x': f}])}")
                .generate(f=lambda x: x))

    @unittest.skip(
        "Coog: the sandbox refuses the code before genshi fails on it, "
        "this test swallows that error (see test_genshi_coog)")
    def test_no_fstring_abuse(self):
        "Test abusing f-string doesn't work"
        with self.assertRaises(ValueError):
            try:
                str(TextTemplate(
                        """${f'{hack.__globals__["__builtins__"]}'}""")
                    .generate(hack=lambda x: x))
            except Exception as e:
                genshi_msg = "Unhandled node type <class 'ast.JoinedStr'>"
                if e.args and e.args[0] == genshi_msg:
                    raise ValueError

    @unittest.skip(
        "Coog: the sandbox refuses the code before genshi fails on it, "
        "this test swallows that error (see test_genshi_coog)")
    def test_no_match_abuse(self):
        "Test abusing match statement doesn't work"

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
        with self.assertRaises(ValueError):
            try:
                str(MarkupTemplate(tmpl).generate(o=A()))
            except Exception as e:
                genshi_msg = "Unhandled node type <class 'ast.Match'>"
                if e.args and e.args[0] == genshi_msg:
                    raise ValueError

    def test_no_mro_call(self):
        "Test that calls to mro are not allowed"
        class A:
            pass

        tmpl = """
        <?python
        obj = o.mro()[-1]
        ?>
        <p>${obj}</p>
        """

        with self.assertRaises(ValueError):
            str(MarkupTemplate(tmpl).generate(o=A))
