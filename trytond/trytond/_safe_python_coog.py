# This file is part of Coog. The COPYRIGHT file at the top level of
# this repository contains the full copyright notices and license terms.
"""Python sandbox for user code (Coog)

Shared by the genshi templates (_safe_genshi_coog) and Coog's rule engine.

This is Coog's own version of the checks of trytond._safe_genshi (whose
FORBIDDEN_INTERNALS it shares), extended so the same policy applies to plain
Python code (imports, str.format, getattr...). trytond's genshi_patch is not
applied (see trytond/__init__.py): when trytond._safe_genshi changes,
tests/test_genshi_coog.py fails until the change is reviewed and ported here
if relevant.
"""
import _string
import ast
import functools
import string
import types
from collections import namedtuple

# Shared with trytond's sandbox: what it forbids is forbidden here too
from ._safe_genshi import FORBIDDEN_INTERNALS


# Restricting the builtins does not protect the host by itself: attribute
# access leads from any object to its class, then to every class loaded in the
# interpreter and to their modules.
#
# The code is checked on its AST before being compiled (Checker): no name or
# attribute starting with "_", no frame / generator / coroutine internals,
# whatever the syntax reading them (a.b, f-strings, case C(b=...), from m
# import b...). The check uses the ast module and not genshi's transformer:
# the latter does not walk the nodes it does not know (f-strings, match).
#
# str.format / str.format_map read attributes from the format string.
# Depending on the checker, they are either refused, or rewritten into a call
# to a helper applying the same checks to the fields of the format string at
# runtime.
#
# The builtins taking an attribute name (getattr, hasattr, setattr, delattr)
# must be replaced by their sandboxed versions (sandbox_builtins), as must type
# (its three arguments form creates classes).
#
# Attribute names must be exactly str: a str subclass can lie to the checks
# (startswith, __eq__, __hash__), and getattr accepts it. Creating such a
# subclass needs a metaclass, which the sandboxed type does not give.

# str.format can read attributes from its format string ("{0.__class__}")
FORMAT_ATTRIBUTES = frozenset(('format', 'format_map'))
ALLOWED_PRIVATE_ATTRIBUTES = frozenset(('__name__', '__url__', '__href__'))
# Builtins reading or writing an attribute from its name
DYNAMIC_ATTRIBUTE_BUILTINS = frozenset(
    ('getattr', 'hasattr', 'setattr', 'delattr'))
# Name of the helper the format attributes are rewritten into, set in the
# builtins by sandbox_builtins
FORMAT_HELPER = '__sandbox_format__'

ISSUE_ATTRIBUTE = 'attribute'
ISSUE_NAME = 'name'
ISSUE_IMPORT = 'import'
ISSUE_CALL = 'call'
ISSUE_BUILTIN = 'builtin'
# Runtime only: type given a class (it would return a metaclass)
ISSUE_METACLASS = 'metaclass'

# Builtins evaluating a string: their code would escape the checks
UNSAFE_BUILTINS = frozenset(('eval', 'exec', 'compile'))
# Builtins giving a namespace as a dict: its keys escape the attribute checks
# (vars(module)['_private']). Removed by sandbox_builtins, but not reported by
# the checker: a local variable often has one of these names
NAMESPACE_BUILTINS = frozenset(('vars', 'globals', 'locals'))

Issue = namedtuple('Issue', ['lineno', 'kind', 'name', 'message'])


class SandboxError(ValueError):
    """Code refused by the sandbox

    source: the code refused, when the caller knows it (e.g. the expression
        of a genshi template)"""

    def __init__(self, issues, source=None):
        self.issues = issues
        self.source = source
        super().__init__(issues[0].message)


def forbidden_attribute(name):
    """Attributes refused whatever the options (see Checker for format)

    Any name that is not exactly a str is refused: a subclass could override
    the methods the checks rely on"""
    return type(name) is not str or (
        (name in FORBIDDEN_INTERNALS and name not in FORMAT_ATTRIBUTES)
        or (name.startswith('_') and name not in ALLOWED_PRIVATE_ATTRIBUTES))


def attribute_issue(name, lineno=None, message=None):
    return Issue(
        lineno, ISSUE_ATTRIBUTE, name,
        message or f"invalid attribute {name!r}")


def _format_string_attributes(template):
    "Yield the attributes the fields of a format string read"
    try:
        for _, field_name, format_spec, _ in (
                string.Formatter().parse(template)):
            if field_name:
                # "0.a.b[c]" gives [(True, "a"), (True, "b"), (False, "c")]
                _, rest = _string.formatter_field_name_split(field_name)
                for is_attr, key in rest:
                    if is_attr:
                        yield key
            if format_spec:
                # The spec may hold nested fields: "{0:{1.attr}}"
                yield from _format_string_attributes(format_spec)
    except ValueError:
        # Not a valid format string, str.format would fail anyway
        return


class Checker(ast.NodeVisitor):
    """Collect what the sandbox refuses in an AST

    imports: allow import statements (the imported names are checked, the
        modules must be restricted by __import__ in the builtins)
    format: allow format / format_map, rewritten by prepare into a call to
        the sandboxed formatter
    allowed_name_prefixes: prefixes of the "_" names the caller defines
    builtins: report what sandbox_builtins takes away (UNSAFE_BUILTINS, the
        three arguments form of type), which would fail at runtime

    Dynamic names (a computed string given to getattr or str.format) cannot
    be seen statically: they are checked at runtime by the sandboxed builtins
    and formatter."""

    def __init__(
            self, imports=False, format=False, allowed_name_prefixes=(),
            builtins=False):
        self.imports = imports
        self.builtins = builtins
        self.format = format
        self.allowed_name_prefixes = tuple(allowed_name_prefixes)
        self.issues = []

    def add(self, node, kind, name, message):
        self.issues.append(
            Issue(getattr(node, 'lineno', None), kind, name, message))

    def check_attribute(self, node, name, message=None):
        if forbidden_attribute(name):
            self.issues.append(attribute_issue(name, node.lineno, message))

    def forbidden_name(self, name):
        return (name.startswith('_')
            and name != '_'
            and not name.startswith(self.allowed_name_prefixes))

    def visit_Attribute(self, node):
        # obj.name, read, written or deleted
        self.check_attribute(node, node.attr)
        if not self.format and node.attr in FORMAT_ATTRIBUTES:
            self.issues.append(attribute_issue(node.attr, node.lineno))
        self.generic_visit(node)

    def visit_MatchClass(self, node):
        # case Cls(name=pattern) reads obj.name without any Attribute node,
        # and cannot be rewritten: the format methods are refused here
        for name in node.kwd_attrs:
            message = f"invalid match case attribute {name!r}"
            self.check_attribute(node, name, message)
            if name in FORMAT_ATTRIBUTES:
                self.issues.append(attribute_issue(name, node.lineno, message))
        self.generic_visit(node)

    def visit_Import(self, node):
        if not self.imports:
            self.add(node, ISSUE_IMPORT, None, "invalid import")
        else:
            self._check_aliases(node)
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        if not self.imports:
            self.add(node, ISSUE_IMPORT, None, "invalid import from")
        else:
            # from module import name reads module.name
            for alias in node.names:
                self.check_attribute(node, alias.name)
            self._check_aliases(node)
        self.generic_visit(node)

    def _check_aliases(self, node):
        for alias in node.names:
            if alias.asname and self.forbidden_name(alias.asname):
                self.add(
                    node, ISSUE_NAME, alias.asname,
                    f"invalid name {alias.asname!r}")

    def visit_Name(self, node):
        if self.forbidden_name(node.id):
            self.add(node, ISSUE_NAME, node.id, f"invalid name {node.id!r}")
        if (self.builtins
                and node.id in UNSAFE_BUILTINS
                and isinstance(node.ctx, ast.Load)):
            self.add(
                node, ISSUE_BUILTIN, node.id,
                f"builtin {node.id!r} is not available")
        self.generic_visit(node)

    def visit_Call(self, node):
        func = node.func
        if (isinstance(func, ast.Name)
                and func.id in DYNAMIC_ATTRIBUTE_BUILTINS
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)):
            # getattr(obj, "__class__"): refused at runtime, reported here
            # when the name is a literal
            self.check_attribute(node, node.args[1].value)
        elif (self.builtins
                and isinstance(func, ast.Name)
                and func.id == 'type'
                and len(node.args) + len(node.keywords) > 1):
            # type(name, bases, dict) creates a class: only type(obj) remains
            self.add(
                node, ISSUE_BUILTIN, 'type',
                "builtin 'type' only accepts one argument")
        elif (isinstance(func, ast.Attribute)
                and func.attr in FORMAT_ATTRIBUTES):
            if not self.format:
                self.add(
                    node, ISSUE_CALL, func.attr,
                    f"invalid call to {func.attr!r}")
                # Do not report the format attribute twice
                self.visit(func.value)
                for child in node.args + node.keywords:
                    self.visit(child)
                return
            if (isinstance(func.value, ast.Constant)
                    and isinstance(func.value.value, str)):
                # "{0.__class__}".format(x): the format string is a literal,
                # its fields are checked here (and at runtime by the
                # formatter)
                for name in _format_string_attributes(func.value.value):
                    self.check_attribute(node, name)
        self.generic_visit(node)

    def find_issues(self, tree):
        "Return the issues of the tree, sorted by line"
        self.issues = []
        self.visit(tree)
        return sorted(self.issues, key=lambda i: i.lineno or 0)

    def check(self, tree):
        "Raise SandboxError if the tree has issues"
        issues = self.find_issues(tree)
        if issues:
            raise SandboxError(issues)

    def prepare(self, tree):
        "Check the tree and return it, ready to be compiled"
        self.check(tree)
        if self.format:
            tree = _FormatTransformer().visit(tree)
        return ast.fix_missing_locations(tree)


class _FormatTransformer(ast.NodeTransformer):
    "Rewrite <value>.format into __sandbox_format__(<value>, 'format')"

    def visit_Attribute(self, node):
        self.generic_visit(node)
        if (node.attr not in FORMAT_ATTRIBUTES
                or not isinstance(node.ctx, ast.Load)):
            return node
        call = ast.Call(
            func=ast.Name(id=FORMAT_HELPER, ctx=ast.Load()),
            args=[node.value, ast.Constant(value=node.attr)],
            keywords=[])
        return ast.copy_location(call, node)


def check_attribute(name):
    "Runtime check of an attribute name (getattr, str.format...)"
    if forbidden_attribute(name):
        raise SandboxError([attribute_issue(name)])


class SandboxedFormatter(string.Formatter):
    "str.format applying the sandbox on the fields it reaches"

    def get_field(self, field_name, args, kwargs):
        first, rest = _string.formatter_field_name_split(field_name)
        obj = self.get_value(first, args, kwargs)
        for is_attr, key in rest:
            if is_attr:
                obj = safe_getattr(obj, key)
            else:
                obj = obj[key]
        return obj, first


_formatter = SandboxedFormatter()


def _format_method(value, name):
    # Unbound str.format(template, ...) would bypass the formatter
    if isinstance(value, type):
        raise SandboxError([attribute_issue(name)])
    if name == 'format':
        return functools.partial(_formatter.format, value)
    return lambda mapping: _formatter.vformat(value, (), mapping)


def safe_getattr(obj, name, *default):
    """getattr applying the sandbox

    Also the target of the format rewriting: on a string, format and
    format_map give the sandboxed formatter instead of str's methods."""
    check_attribute(name)
    if name in FORMAT_ATTRIBUTES and (
            isinstance(obj, str)
            or (isinstance(obj, type) and issubclass(obj, str))):
        return _format_method(obj, name)
    return getattr(obj, name, *default)


def safe_hasattr(obj, name):
    check_attribute(name)
    return hasattr(obj, name)


def safe_setattr(obj, name, value):
    check_attribute(name)
    return setattr(obj, name, value)


def safe_delattr(obj, name):
    check_attribute(name)
    return delattr(obj, name)


def safe_type(obj):
    # The three arguments form creates classes, and so would a metaclass
    # (type(type(0)) is type): the type of a class is refused
    result = type(obj)
    if issubclass(result, type):
        raise SandboxError([Issue(
                    None, ISSUE_METACLASS, 'type',
                    "builtin 'type' cannot be given a class")])
    return result


SAFE_BUILTINS = {
    'getattr': safe_getattr,
    'hasattr': safe_hasattr,
    'setattr': safe_setattr,
    'delattr': safe_delattr,
    'type': safe_type,
    }


class ModuleNamespace:
    """The public names of a module, for user code

    Not the module itself: only its own names are useful to user code, which
    must not modify them for the whole process either."""

    def __init__(self, module):
        vars(self).update(
            (name, value) for name, value in vars(module).items()
            if not name.startswith('_')
            and not isinstance(value, types.ModuleType))
        vars(self)['__name__'] = module.__name__

    def __setattr__(self, name, value):
        raise AttributeError(f"{self!r} is read-only")

    def __delattr__(self, name):
        raise AttributeError(f"{self!r} is read-only")

    def __repr__(self):
        return f"<namespace {self.__name__!r}>"


def sandbox_builtins(builtins):
    "Return a copy of builtins with the sandbox applied"
    builtins = {
        k: SAFE_BUILTINS.get(k, v) for k, v in builtins.items()
        if k not in UNSAFE_BUILTINS and k not in NAMESPACE_BUILTINS}
    builtins[FORMAT_HELPER] = safe_getattr
    return builtins
