# This file is part of Tryton.  The COPYRIGHT file at the top level of
# this repository contains the full copyright notices and license terms.
import ast

from genshi.template.astutil import ASTTransformer
from genshi.template.eval import (
    BUILTINS, Code, ExpressionASTTransformer, TemplateASTTransformer)
from genshi.template.loader import TemplateLoader, TemplateNotFound

FORBIDDEN_INTERNALS = frozenset((
        # generator attributes
        'gi_frame',
        'gi_code',
        'gi_yieldfrom',
        # coroutine attributes
        'cr_frame',
        'cr_code',
        'cr_await',
        # async generator attributes
        'ag_frame',
        'ag_code',
        'ag_await',
        # frame attributes
        'f_back',
        'f_builtins',
        'f_code',
        'f_globals',
        'f_locals',
        # traceback attributes
        'tb_frame',
        'tb_next',
        # format allows to do soooo many nasty things
        'format',
        'format_map',
        # mro allows access to object / type
        'mro',
        ))


class SafeIncludeLoader(TemplateLoader):

    def load(self, filename, relative_to=None, cls=None, encoding=None):
        if relative_to is None:
            # relative_to is checked with None because for templates evaluated
            # from a string genshi uses filename=None which ends up here
            # Template originating from the filesystem are considered safe
            raise TemplateNotFound(filename, self.search_path)
        return super().load(filename, relative_to, cls, encoding)


class _SafeASTTransformer(ASTTransformer):

    def _forbidden_name(self, name):
        return (name in FORBIDDEN_INTERNALS
            or (name.startswith('_')
                and name not in {'__name__', '__url__', '__href__'}))

    def visit_Attribute(self, node):
        if self._forbidden_name(node.attr):
            raise ValueError(f"invalid attribute {node.attr!r}")
        return super().visit_Attribute(node)

    def visit_Import(self, node):
        raise ValueError("invalid import")

    def visit_ImportFrom(self, node):
        raise ValueError("invalid import from")

    def visit_Name(self, node):
        if (node.id.startswith('_')
                and not node.id.startswith('__relatorio_')
                and node.id not in {'_'}):
            raise ValueError(f"invalid name {node.id!r}")
        return super().visit_Name(node)

    def visit_Call(self, node):
        if (isinstance(node.func, ast.Attribute)
                and node.func.attr in {'format', 'format_map', 'mro'}):
            raise ValueError(f"invalid call to {node.func.attr!r}")
        return super().visit_Call(node)

    def visit_MatchClass(self, node):
        if any(self._forbidden_name(attr) for attr in node.kwd_attrs):
            raise ValueError(f"invalid match case {node!r}")
        return super().visit_MatchClass(node)


class SafeExpressionASTTransformer(
        _SafeASTTransformer, ExpressionASTTransformer):
    pass


class SafeTemplateASTTransformer(_SafeASTTransformer, TemplateASTTransformer):
    pass


ALLOWED_BUILTINS = {
    'False',
    'True',
    'None',
    'abs',
    'all',
    'any',
    'ascii',
    'bin',
    'bool',
    'bytearray',
    'bytes',
    'chr',
    'complex',
    'dict',
    'dir',
    'divmod',
    'enumerate',
    'filter',
    'float',
    'format',
    'frozenset',
    'hasattr',
    'hash',
    'hex',
    'int',
    'iter',
    'len',
    'list',
    'map',
    'max',
    'min',
    'next',
    'oct',
    'ord',
    'pow',
    'range',
    'repr',
    'reversed',
    'round',
    'set',
    'slice',
    'sorted',
    'str',
    'sum',
    'tuple',
    'zip',
    }


def genshi_patch():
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
