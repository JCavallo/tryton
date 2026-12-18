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
- datetime.strptime keeps working (since Python 3.13 it imports _strptime
  through the __import__ of the caller's builtins).
"""
import importlib

from genshi.template.astutil import ASTTransformer
from genshi.template.eval import (
    BUILTINS, Code, ExpressionASTTransformer, TemplateASTTransformer)

# Shared with trytond's sandbox
from ._safe_genshi import ALLOWED_BUILTINS, SafeIncludeLoader
from ._safe_python_coog import Checker, safe_getattr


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


def genshi_patch_coog():
    import genshi.template.eval
    import genshi.template.loader

    code__init__ = Code.__init__

    def patched_code__init__(
            self, source, filename=None, lineno=-1, lookup='strict',
            xform=None):
        if self.mode == 'eval':
            xform = SafeExpressionASTTransformer
        else:
            xform = SafeTemplateASTTransformer
        code__init__(
            self, source, filename=filename, lineno=lineno, lookup=lookup,
            xform=xform)
    Code.__init__ = patched_code__init__

    @classmethod
    def patched_lookup_item(cls, obj, key):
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
            '__builtins__': BUILTINS,
            }

    genshi.template.eval.LookupBase.lookup_item = patched_lookup_item
    genshi.template.eval.LookupBase.globals = patched_globals
    genshi.template.loader.TemplateLoader = SafeIncludeLoader

    for name in BUILTINS.keys() - ALLOWED_BUILTINS:
        BUILTINS.pop(name)
    # Templates keep getattr, with the attribute name checked at runtime
    BUILTINS['getattr'] = safe_getattr
    # Templates cannot name __import__ (names starting with "_" are refused)
    # but datetime.strptime imports _strptime through it since Python 3.13
    BUILTINS['__import__'] = _strptime_import


def _strptime_import(name, *args, **kwargs):
    if name != '_strptime':
        raise ImportError(f"import of {name!r} is not allowed")
    return importlib.import_module(name)
