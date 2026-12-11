"""Parse a Python cron without importing it or executing any handler code.

Only the deliberately small route-wrapper form is accepted. The trusted shared
helper's fail-closed behavior is exercised by api/_live/tests/test_worker.py.
Unsupported or ambiguous syntax fails closed, including module/class side
 effects, decorators, overrides, shadowed imports and conditional/late gates.
"""
import ast
import json
from pathlib import Path
import sys


def without_docstring(body):
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def is_name(node, name):
    return isinstance(node, ast.Name) and node.id == name


def check(source):
    module = without_docstring(ast.parse(source).body)
    if len(module) != 2 or not isinstance(module[0], ast.ImportFrom):
        return 'Only the shared auth import and handler class may execute at module scope'
    imp, cls = module
    if (imp.module != 'api._live.cron' or imp.level != 0 or
            len(imp.names) != 2 or {n.name for n in imp.names} != {'CronHandler', 'require_cron'} or
            any(n.asname for n in imp.names)):
        return 'Import CronHandler and require_cron directly from api._live.cron'
    if (not isinstance(cls, ast.ClassDef) or cls.name != 'handler' or cls.decorator_list or
            cls.keywords or getattr(cls, 'type_params', []) or len(cls.bases) != 1 or not is_name(cls.bases[0], 'CronHandler')):
        return 'Expected one undecorated handler(CronHandler) class'
    members = without_docstring(cls.body)
    if len(members) != 2:
        return 'Handler must declare literal feeds and its own do_GET; overrides are not allowed'
    feeds, method = members
    if (not isinstance(feeds, ast.Assign) or len(feeds.targets) != 1 or
            not is_name(feeds.targets[0], 'feeds')):
        return 'Handler configuration must be a literal feeds assignment'
    try:
        values = ast.literal_eval(feeds.value)
    except (ValueError, TypeError):
        return 'Feed configuration must not execute code'
    if not isinstance(values, (tuple, list)) or not values or any(not isinstance(v, str) for v in values):
        return 'Feed configuration must be a nonempty sequence of strings'
    if not isinstance(method, ast.FunctionDef) or method.name != 'do_GET' or method.decorator_list or method.returns or getattr(method, 'type_params', []):
        return 'Handler must define an undecorated do_GET(self)'
    args = method.args
    if (args.posonlyargs or len(args.args) != 1 or args.args[0].arg != 'self' or args.args[0].annotation or
            args.vararg or args.kwarg or args.kwonlyargs or args.defaults or args.kw_defaults):
        return 'Only do_GET(self) without evaluated defaults or annotations is supported'
    body = without_docstring(method.body)
    if not body:
        return 'do_GET must call require_cron as its first statement'
    gate = body[0]
    if (not isinstance(gate, ast.If) or gate.orelse or
            not isinstance(gate.test, ast.UnaryOp) or not isinstance(gate.test.op, ast.Not) or
            not isinstance(gate.test.operand, ast.Call)):
        return 'First statement must be if not require_cron(self): return'
    call = gate.test.operand
    if (not is_name(call.func, 'require_cron') or len(call.args) != 1 or
            not is_name(call.args[0], 'self') or call.keywords or len(gate.body) != 1 or
            not isinstance(gate.body[0], ast.Return) or gate.body[0].value is not None):
        return 'Auth refusal must immediately return without evaluating other code'
    # A narrow wrapper also rules out helper rebinding, custom dispatch and
    # extra HTTP methods; the shared refresh implementation owns all work.
    expected = ast.parse('self.run_refresh()').body[0]
    if len(body) != 2 or ast.dump(body[1]) != ast.dump(expected):
        return 'After the auth gate, delegate directly to self.run_refresh()'
    return None


def main():
    try:
        reason = check(Path(sys.argv[1]).read_text(encoding='utf-8'))
    except (OSError, SyntaxError, ValueError, TypeError, IndexError, RecursionError):
        reason = 'Could not parse Python cron source'
    print(json.dumps({'ok': reason is None, 'reason': reason}))
    return 0 if reason is None else 1


if __name__ == '__main__':
    sys.exit(main())
