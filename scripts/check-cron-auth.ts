/**
 * Every scheduled endpoint must authenticate — derived from the schedule
 * itself, never from a list someone remembered to update.
 *
 * WHY. An audit on 2026-08-28 found 53 cron handlers using four different
 * authorization idioms, two of which PASS when CRON_SECRET is unset (because
 * `token !== process.env.CRON_SECRET` compares undefined to undefined), and
 * ~20 with no check at all. Nine of those were the marketing dispatchers,
 * which reach a paid Claude generation and a paid voice evaluation — while
 * MARKETING_AUTOMATION_ENABLED was verified `'true'` in production.
 *
 * THE DERIVATION IS THE POINT (rule 5). The set of things that must be
 * authenticated is read from `vercel.json`'s cron manifest, so a cron added
 * tomorrow is in scope the moment it is scheduled, and a cron deleted stops
 * being checked. A hand-kept list of "the protected ones" is out of date the
 * day someone adds the next handler.
 *
 * An endpoint may opt out only with an explicit, reasoned marker:
 *     // cron-auth-exempt: <why this is safe unauthenticated>
 *
 * Usage: npx tsx scripts/check-cron-auth.ts
 */
import { readFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { checkPythonCron } from './python-cron-auth.js';

const ROOT = process.cwd();
const EXEMPT_RE = /\/\/\s*cron-auth-exempt:\s*(.+)/;

interface Cron {
  path: string;
}

const manifest = JSON.parse(readFileSync(join(ROOT, 'vercel.json'), 'utf8')) as { crons?: Cron[] };
const crons = manifest.crons ?? [];
if (crons.length === 0) {
  console.error('[check-cron-auth] no crons found in vercel.json — the derivation is broken, not the code');
  process.exit(1);
}

/** Blank out comments and string/template bodies so a word in prose is not code. */
function stripCommentsAndStrings(src: string): string {
  return src
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .replace(/(^|[^:])\/\/[^\n]*/g, '$1 ')
    .replace(/`(?:\\.|[^`\\])*`/g, '``')
    .replace(/'(?:\\.|[^'\\])*'/g, "''")
    .replace(/"(?:\\.|[^"\\])*"/g, '""');
}

/**
 * True when the block's OWN statements return or throw — not a nested
 * callback's. Depth is counted from the block's opening brace, so a
 * `forEach(x => { return x; })` inside an auth branch no longer reads as a
 * rejection.
 */
function gatesAtTopLevel(block: string): boolean {
  let depth = 0;
  const re = /[{}]|\b(?:return|throw)\b/g;
  for (let m = re.exec(block); m !== null; m = re.exec(block)) {
    const tok = m[0];
    if (tok === '{') depth++;
    else if (tok === '}') depth--;
    else if (depth <= 1) return true;
  }
  return false;
}

/**
 * Does a CRON_SECRET comparison actually GATE anything?
 *
 * A handler can mention CRON_SECRET and still be wide open. compute-cii did
 * exactly that for months:
 *
 *     if (authHeader !== `Bearer ${process.env.CRON_SECRET}` && ...) {
 *       // Allow without auth for now (cron secret optional)
 *     }
 *
 * The comparison ran, its result was discarded, and execution continued into
 * the production writes. An unauthenticated GET returned HTTP 200 in
 * production on 2026-09-12. This guard cleared it as "legacy idiom,
 * authenticated in practice" because the file CONTAINED the string — the same
 * presence-not-use mistake this file's own docstring says it exists to avoid.
 *
 * So the property is not "the secret is mentioned". It is "the branch that
 * tests the secret ends the request". We find each `if` whose condition
 * mentions CRON_SECRET and require a `return` inside its block.
 */
function secretCheckGates(src: string): boolean {
  // The condition may not name the env var at all. Five handlers bind it to a
  // local first — `const cronSecret = process.env.CRON_SECRET;` — and then
  // test `authHeader !== \`Bearer ${cronSecret}\``. So derive the names that
  // hold the secret rather than looking for one spelling of it.
  const names = new Set(['CRON_SECRET']);
  const aliasRe = /(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*process\.env\.CRON_SECRET/g;
  for (let m = aliasRe.exec(src); m !== null; m = aliasRe.exec(src)) names.add(m[1] as string);

  const mentionsSecret = (text: string): boolean => {
    for (const n of names) {
      // Whole-identifier match, so `cronSecretUnset` is not `cronSecret`.
      if (new RegExp(`(?<![\\w$])${n}(?![\\w$])`).test(text)) return true;
    }
    return false;
  };

  // `if (` and `if(` are the same statement. Matching the literal three-character
  // spelling let the second form pass unexamined.
  const ifRe = /\bif\s*\(/g;
  for (let mm = ifRe.exec(src); mm !== null; mm = ifRe.exec(src)) {
    const i = mm.index;
    // Walk the condition's parentheses to their close.
    let depth = 0;
    let j = i + mm[0].length - 1;
    for (; j < src.length; j++) {
      if (src[j] === '(') depth++;
      else if (src[j] === ')') {
        depth--;
        if (depth === 0) break;
      }
    }
    const condition = src.slice(i, j + 1);
    if (!mentionsSecret(condition)) continue;

    // What follows the condition is either a braced block or ONE statement.
    // Decide on the first non-whitespace character and nothing else: an
    // earlier version compared the offsets of the next `{` and the next `;`,
    // which misreads the repo's actual idiom
    //     if (token !== process.env.CRON_SECRET) return res.status(401).json({ ... });
    // because the object literal's brace precedes the semicolon. That bug made
    // this guard flag all thirteen correctly-gated handlers.
    let p = j + 1;
    while (p < src.length && /\s/.test(src[p] as string)) p++;

    if (src[p] !== '{') {
      // Single statement: it gates only if that statement is a return.
      const stmt = stripCommentsAndStrings(src.slice(p, p + 12));
      if (/^\s*(?:return|throw)\b/.test(stmt)) return true;
      continue;
    }

    // Braced body: walk to its matching close and look for a return.
    let bdepth = 0;
    let end = p;
    for (let k = p; k < src.length; k++) {
      if (src[k] === '{') bdepth++;
      else if (src[k] === '}') {
        bdepth--;
        if (bdepth === 0) {
          end = k;
          break;
        }
      }
    }
    // THE RETURN MUST BE THE BLOCK'S OWN, NOT SOMEONE ELSE'S. Two rounds of
    // review sharpened this. First: the word "return" anywhere satisfied it,
    // including inside the comment a decorative check would carry ("we do not
    // return here for now") — so comments and string bodies are blanked. Then:
    // a return nested inside a callback within the block still counted, and a
    // callback's return gates nothing. So only depth zero of the block itself
    // is read. `throw` counts too: it ends the request just as finally.
    if (gatesAtTopLevel(stripCommentsAndStrings(src.slice(p, end)))) return true;
  }
  return false;
}

/** Index of the bracket that closes the one at `open`, or -1. Input has strings blanked. */
function matchClose(code: string, open: number): number {
  const pair = code[open] === '(' ? ['(', ')'] : ['{', '}'];
  let depth = 0;
  for (let i = open; i < code.length; i++) {
    if (code[i] === pair[0]) depth++;
    else if (code[i] === pair[1] && --depth === 0) return i;
  }
  return -1;
}

/** Bracket depth of `code` at `index`: 0 means top level of the module. */
function depthAt(code: string, index: number): number {
  let depth = 0;
  for (let i = 0; i < index; i++) {
    const c = code[i];
    if (c === '(' || c === '{' || c === '[') depth++;
    else if (c === ')' || c === '}' || c === ']') depth--;
  }
  return depth;
}

/**
 * The ONE top-level `function <name>(` in the file, or null when there is none
 * or more than one. A same-named function nested in a helper is not the
 * exported one, and taking the first match let an ungated top-level handler
 * pass on the strength of a gated shadow. Ambiguity fails closed.
 */
function topLevelFunction(code: string, name: string): RegExpExecArray | null {
  const re = new RegExp(`\\bfunction\\s+${name}\\s*\\(`, 'g');
  const found: RegExpExecArray[] = [];
  for (let m = re.exec(code); m !== null; m = re.exec(code)) {
    if (depthAt(code, m.index) === 0) found.push(m);
  }
  return found.length === 1 ? (found[0] as RegExpExecArray) : null;
}

/**
 * The text between the braces of the exported handler, or null if it cannot be found.
 *
 * Refused BY DESIGN, even with the gate first (the message "not the first
 * statement" is then misleading; the fix is to use a supported shape): wrapped
 * exports (`export default withSentry(handler)`), `const handler = …;
 * export default handler;`, and a return type containing an object literal
 * (`Promise<{ ok: boolean } | void>`). Supported: `export default [async]
 * function …`, an exported arrow, and `export default handler;` naming exactly
 * one top-level `function handler(`.
 */
function exportedHandlerBody(code: string): string | null {
  let head = /\bexport\s+default\s+(?:async\s+)?function\b[^(]*\(/.exec(code);
  if (!head) {
    // `export default handler;` with `function handler(` declared at top level.
    const ref = /\bexport\s+default\s+([A-Za-z_$][\w$]*)\s*;/.exec(code);
    if (ref) head = topLevelFunction(code, ref[1] as string);
  }
  let from: number;
  if (head) {
    const close = matchClose(code, head.index + head[0].length - 1);
    if (close < 0) return null;
    from = code.indexOf('{', close);
  } else {
    // `export default async (req, res) => {`
    const arrow = /\bexport\s+default\s+(?:async\s+)?\([^)]*\)\s*(?::[^=]*)?=>\s*\{/.exec(code);
    if (!arrow) return null;
    from = arrow.index + arrow[0].length - 1;
  }
  if (from < 0) return null;
  const end = matchClose(code, from);
  return end < 0 ? null : code.slice(from + 1, end);
}

// The one thing allowed ahead of the gate: reading the clock. cron-health
// captures `new Date()` before raising any alert, and that does no I/O. A
// method check that only returns is NOT allowed: none of the 17 handlers has
// one, and a gate behind `if (req.method …)` is exactly what this exists to refuse.
const CLOCK_READ_RE = /^(?:const|let)\s+[A-Za-z_$][\w$]*\s*=\s*(?:new\s+Date\s*\(\s*\)|Date\.now\s*\(\s*\))\s*;/;
const FIRST_GATE_RE = /^if\s*\(\s*!\s*requireCron\s*\([^)]*\)\s*\)\s*(?:\{\s*)?return\b/;

/**
 * The gated call must be the handler's own first effective statement: at the
 * top level of its body, not inside a condition, not in a helper the handler
 * may or may not call, and not after a query, fetch or send. The comment in
 * _cron-utils.ts says "FIRST statement of the handler, before any I/O"; a file
 * that merely CONTAINS `if (!requireCron(req, res)) return;` anywhere used to
 * pass.
 */
function gateIsFirstStatement(code: string): boolean {
  const body = exportedHandlerBody(code);
  if (body === null) return false;
  let rest = body.trimStart();
  for (let m = CLOCK_READ_RE.exec(rest); m !== null; m = CLOCK_READ_RE.exec(rest)) {
    rest = rest.slice(m[0].length).trimStart();
  }
  return FIRST_GATE_RE.test(rest);
}

const violations: string[] = [];
const exempt: Array<{ path: string; reason: string }> = [];
const missing: string[] = [];
let checked = 0;

// `if (!requireCron(req, res)) return;`, braced or not. A bare
// `requireCron(req, res);` discards the answer and gates nothing.
const GATED_REQUIRE_CRON_RE = /\bif\s*\(\s*!\s*requireCron\s*\([^)]*\)\s*\)\s*(?:\{\s*)?return\b/;

for (const cron of crons) {
  // Python wrappers have a separate AST rule; existing TS rules stay unchanged.
  const rel = `${cron.path.replace(/^\//, '')}.ts`;
  const file = join(ROOT, rel);
  const pythonFile = join(ROOT, `${cron.path.replace(/^\//, '')}.py`);
  if (existsSync(file) && existsSync(pythonFile)) {
    violations.push(`${cron.path} — both .ts and .py handlers exist; dispatch is ambiguous`);
    continue;
  }
  if (!existsSync(file) && existsSync(pythonFile)) {
    checked++;
    const result = checkPythonCron(pythonFile);
    if (!result.ok) violations.push(`${cron.path}  (${pythonFile}) — ${result.reason}`);
    continue;
  }
  if (!existsSync(file)) {
    missing.push(`${cron.path} -> ${rel} (scheduled but the handler does not exist)`);
    continue;
  }
  checked++;
  const src = readFileSync(file, 'utf8');

  const exemption = src.match(EXEMPT_RE);
  if (exemption) {
    exempt.push({ path: cron.path, reason: exemption[1].trim() });
    continue;
  }

  // The property: the handler must CALL the shared fail-closed check AND stop
  // when it refuses. Merely importing it is not enough — that is the mistake
  // check-llm-spend.ts made by testing for the presence of a string rather than
  // its use — and neither is a call whose result is discarded, or one named in
  // a comment. So read code with comments and strings blanked, and require the
  // documented form: `if (!requireCron(req, res)) return;`.
  const code = stripCommentsAndStrings(src);
  if (GATED_REQUIRE_CRON_RE.test(code)) {
    // Present is not enough: it must come first, or a conditional or late call
    // satisfies the guard while the endpoint stays open.
    if (gateIsFirstStatement(code)) continue;
    violations.push(
      `${cron.path}  (${rel})  — requireCron is not the first statement of the exported handler (nested in a condition, after other work, or in a helper)`,
    );
    continue;
  }

  // Every other shape FAILS. There used to be a third tier, "legacy idiom":
  // an inline CRON_SECRET check that gates, reported as a warning with exit 0.
  // Thirteen handlers sat in it while the check passed whenever the secret was
  // unset (`cronSecret && …` skips the test; `undefined !== undefined` is
  // false), and CI printed OK. Authenticated-in-practice is not fail-closed.
  // The messages stay distinct so none of them is false.
  if (/\brequireCron\b/.test(code)) {
    violations.push(`${cron.path}  (${rel})  — mentions requireCron but does not return when it refuses`);
  } else if (!src.includes('CRON_SECRET')) {
    violations.push(`${cron.path}  (${rel})  — no authentication at all`);
  } else if (!secretCheckGates(src)) {
    // Mentions the secret but no branch testing it returns: the comparison is
    // decorative and the endpoint is open.
    violations.push(`${cron.path}  (${rel})  — tests CRON_SECRET but the branch does not return`);
  } else {
    violations.push(
      `${cron.path}  (${rel})  — inline CRON_SECRET check: it lets every request through when CRON_SECRET is unset. Use requireCron`,
    );
  }
}

if (missing.length > 0) {
  console.error(`\n[check-cron-auth] ${missing.length} scheduled path(s) have no handler:\n`);
  for (const m of missing) console.error(`  ${m}`);
}

if (violations.length > 0) {
  console.error(`\n[check-cron-auth] FAILED — ${violations.length} scheduled endpoint(s) do not authenticate:\n`);
  for (const v of violations) console.error(`  ${v}`);
  console.error(`
Every scheduled endpoint is a PUBLIC URL. Vercel calls it on a timer; so can
anyone else. For TypeScript, add as the first statement of the handler:

    import { requireCron } from '../_cron-utils.js';
    ...
    if (!requireCron(req, res)) return;

For Python, import require_cron from api._live.cron and begin do_GET(self)
with \`if not require_cron(self): return\`, then call self.run_refresh().
Python wrappers are AST-parsed and never eligible for exemptions.

Or, for TypeScript, if it is genuinely safe to call unauthenticated, say why in the file:

    // cron-auth-exempt: <reason>
`);
  process.exit(1);
}

console.log(
  `[check-cron-auth] OK — ${checked} scheduled endpoint(s) authenticate` +
    (exempt.length ? `, ${exempt.length} exempt with a recorded reason` : '') +
    (missing.length ? `, ${missing.length} scheduled path(s) missing a handler` : ''),
);
for (const e of exempt) console.log(`  exempt: ${e.path} — ${e.reason}`);
if (missing.length > 0) process.exit(1);
