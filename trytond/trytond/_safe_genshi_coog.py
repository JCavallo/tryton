# This file is part of Coog. The COPYRIGHT file at the top level of
# this repository contains the full copyright notices and license terms.
"""Genshi sandbox (Coog)

Coog's own version of trytond._safe_genshi, applied instead of it by
trytond/__init__.py (the include loader and the allowed builtins are
trytond's). The checks are those of the Python sandbox
(_safe_python_coog), shared with Coog's rule engine. Differences with
trytond's genshi_patch:

- the whole tree is checked with the ast module before genshi transforms it
  (genshi does not walk f-strings or match statements);
- getattr is kept, with the attribute name checked at runtime (very common in
  existing templates, including the ones stored in databases);
- the datetime methods keep working: the C code of strftime, date.today,
  timetuple... imports time, and strptime imports _strptime (since Python
  3.13), through the __import__ of the caller's builtins;
- it can be disabled with the configuration, read when templates are compiled
  and evaluated (not when trytond is imported, before the configuration is
  loaded):

    [genshi]
    sandbox = False

  Templates already compiled keep the checks of their compilation (genshi and
  relatorio cache them): change it with a restart.
"""
import importlib

from genshi.template.astutil import ASTTransformer
from genshi.template.eval import (
    BUILTINS, Code, ExpressionASTTransformer, TemplateASTTransformer)
from genshi.template.loader import TemplateLoader

# Shared with trytond's sandbox
from ._safe_genshi import ALLOWED_BUILTINS, SafeIncludeLoader
from ._safe_python_coog import Checker, SandboxError, safe_getattr


class _SafeASTTransformer(ASTTransformer):

    def __init__(self):
        super().__init__()
        self._checked = False

    def visit(self, node):
        # The whole tree is checked before the first node is transformed:
        # the checker sees every node, even those genshi does not walk
        if not self._checked:
            self._checked = True
            Checker(allowed_name_prefixes=['__relatorio_']).check(node)
        return super().visit(node)


class SafeExpressionASTTransformer(
        _SafeASTTransformer, ExpressionASTTransformer):
    pass


class SafeTemplateASTTransformer(_SafeASTTransformer, TemplateASTTransformer):
    pass


def sandbox_enabled():
    from trytond.config import config
    return config.getboolean('genshi', 'sandbox', default=True)


class _CoogIncludeLoader(SafeIncludeLoader):

    def load(self, filename, relative_to=None, cls=None, encoding=None):
        if not sandbox_enabled():
            return TemplateLoader.load(
                self, filename, relative_to, cls, encoding)
        return super().load(filename, relative_to, cls, encoding)


def genshi_patch_coog():
    import genshi.template.eval
    import genshi.template.loader

    code__init__ = Code.__init__
    lookup_item = genshi.template.eval.LookupBase.lookup_item.__func__
    # BUILTINS is restricted below, genshi's lookup_name reads it
    unsandboxed_builtins = BUILTINS.copy()
    UNDEFINED = genshi.template.eval.UNDEFINED

    def patched_code__init__(
            self, source, filename=None, lineno=-1, lookup='strict',
            xform=None):
        if sandbox_enabled():
            if self.mode == 'eval':
                xform = SafeExpressionASTTransformer
            else:
                xform = SafeTemplateASTTransformer
        try:
            code__init__(
                self, source, filename=filename, lineno=lineno,
                lookup=lookup, xform=xform)
        except SandboxError as exc:
            # The template only knows the position of the enclosing text
            exc.source = source
            raise
    Code.__init__ = patched_code__init__

    @classmethod
    def patched_lookup_name(cls, data, name):
        __traceback_hide__ = True  # noqa: F841
        val = data.get(name, UNDEFINED)
        if val is UNDEFINED:
            builtins = (
                BUILTINS if sandbox_enabled() else unsandboxed_builtins)
            val = builtins.get(name, val)
            if val is UNDEFINED:
                val = cls.undefined(name)
        return val

    @classmethod
    def patched_lookup_item(cls, obj, key):
        if not sandbox_enabled():
            return lookup_item(cls, obj, key)
        if len(key) == 1:
            key = key[0]
        try:
            return obj[key]
        except (AttributeError, KeyError, IndexError, TypeError):
            if isinstance(key, str):
                return cls.undefined(key, owner=obj)
            raise

    @classmethod
    def patched_globals(cls, data):
        return {
            '__data__': data,
            '_lookup_name': cls.lookup_name,
            '_lookup_attr': cls.lookup_attr,
            '_lookup_item': cls.lookup_item,
            'UndefinedError': genshi.template.eval.UndefinedError,
            '__builtins__': (
                BUILTINS if sandbox_enabled() else unsandboxed_builtins),
            }

    genshi.template.eval.LookupBase.lookup_name = patched_lookup_name
    genshi.template.eval.LookupBase.lookup_item = patched_lookup_item
    genshi.template.eval.LookupBase.globals = patched_globals
    genshi.template.loader.TemplateLoader = _CoogIncludeLoader

    for name in BUILTINS.keys() - ALLOWED_BUILTINS:
        BUILTINS.pop(name)
    # Templates keep getattr, with the attribute name checked at runtime
    BUILTINS['getattr'] = safe_getattr
    # Templates cannot name __import__ (names starting with "_" are refused)
    # but C code imports through it: see _C_IMPORTS
    BUILTINS['__import__'] = _c_import


# The modules C code called from templates imports through the __import__ of
# the caller's builtins: time for datetime's strftime, today, timetuple...;
# _strptime for datetime's strptime (since Python 3.13)
_C_IMPORTS = frozenset({'_strptime', 'time'})


def _c_import(name, *args, **kwargs):
    if name not in _C_IMPORTS:
        raise ImportError(f"import of {name!r} is not allowed")
    return importlib.import_module(name)
