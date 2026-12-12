"""cod2 - check CR dataflow (comprobar flujo CR) in existing generated C++.

Run: python -B tools/comprobar_flujo_cr.py [--gen app/generated/default]
     python -B tools/comprobar_flujo_cr.py --self-test

CR only: 32 architectural bits, reachable CFG, must definitions, direct-call
summaries and backwards liveness. Zero-initialized locals are NOT guest inputs.
Only the generated statement subset below is modeled. Unknown control, CR
aliases/effects, imports, indirect calls and nonlocal flow fail the gate.
Context-backed input candidates and incoming mfcr saves are not asserted bugs.
This audits supplied C++; it does not authorize changing a codegen flag or model
native overrides, dynamic target sets, or CR values packed into general registers.
"""

import argparse
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
ALL = (1 << 32) - 1
MEMBERS = {"lt": 0, "gt": 1, "eq": 2, "so": 3, "un": 3}
CR = r"(?:ctx\.)?cr[0-7]"
REF = re.compile(r"(?<![\w.])(?P<ctx>ctx\.)?cr(?P<n>[0-7])(?:\.(?P<m>\w+))?\b")
FUNC = re.compile(r"^\s*DEFINE_REX_FUNC\((\w+)\)\s*\{", re.M)
DECL = re.compile(r"\bPPCCRRegister\s+(cr[0-7])\s*\{\s*\}\s*;")
STRIP = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S)
CONTROL = re.compile(r"(?:if|switch|for|while)\s*\(")


def clean(text):
    return STRIP.sub(lambda m: "\n" * m[0].count("\n") + " " * (len(m[0]) - m[0].count("\n")), text)


def bits(n, member=None):
    return (15 if member is None else 1 << MEMBERS[member]) << (4 * int(n))


def names(mask):
    result = []
    for n in range(8):
        value = (mask >> (4 * n)) & 15
        if value:
            result.append(f"cr{n}.*" if value == 15 else f"cr{n}." + "/".join(
                m for m, shift in MEMBERS.items() if m != "un" and value & (1 << shift)))
    return ",".join(result) or "-"


def references(text):
    used = local = 0
    errors = []
    for m in REF.finditer(text):
        member = m["m"]
        if member not in (*MEMBERS, "raw", None):
            errors.append(f"unknown CR member {m[0]}")
            mask = bits(m["n"])
        else:
            mask = bits(m["n"], member if member in MEMBERS else None)
        used |= mask
        if not m["ctx"]:
            local |= mask
    if re.search(r"\bcr(?:[89]|\d{2,})\b|\bcr\b", text):
        errors.append("unsupported CR index/access")
    if re.search(r"(?:^|[=(,?:!~+*/%|^\-])\s*&\s*(?:ctx\.)?cr[0-7]\b|(?:reinterpret_cast|const_cast|memcpy|memmove).*\bcr[0-7]\b", text):
        errors.append("possible CR alias/address escape")
    if re.search(r"(?<!ctx)\.cr[0-7]\b", text.replace("ctx.cr", "ctxCR")):
        errors.append("CR access through an unknown object")
    return used, local, errors


def predicate(text):
    used, local, errors = references(text)
    expression = text[text.find("(") + 1:text.rfind(")")]
    if re.search(r"\w+\s*\(|(?<![=!<>])=(?!=)|\+\+|--", expression):
        errors.append("unsupported condition side effect/call")
    return used, local, errors


@dataclass(slots=True)
class Node:
    line: int
    text: str
    kind: str = "effect"
    use: int = 0
    define: int = 0
    local_use: int = 0
    local_def: int = 0
    target: str = ""
    problem: str = ""
    tag: str = ""
    sync: int = 0
    spill: int = 0
    reload: int = 0
    succ: list = field(default_factory=list)


@dataclass(slots=True)
class Function:
    name: str
    path: str
    line: int
    nodes: list = field(default_factory=list)
    local: int = 0
    context: int = 0
    reachable: set = field(default_factory=set)
    pred: list = field(default_factory=list)
    need: int = 0
    must: int = 0
    writes: int = 0
    local_out: int = 0
    opaque: bool = False
    demand: int = 0
    before: list = field(default_factory=list)
    live: list = field(default_factory=list)

    @property
    def style(self):
        return "mixed" if self.local and self.context else "local" if self.local else "context" if self.context else "no-CR"


def tokens(source, base):
    """Split only generated statement punctuation; keep source line numbers."""
    source = re.sub(r"\b(?:PPC\w*|uint\d+_t)\s+\w+\s*\{\s*\}\s*;", "", source)
    result = []
    buf = []
    depth = 0
    line = start = base

    def emit():
        nonlocal buf
        value = "".join(buf).strip()
        if value:
            result.append((start, value))
        buf = []

    for index, char in enumerate(source):
        if not buf and char.isspace():
            line += char == "\n"
            continue
        if not buf:
            start = line
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise ValueError(f"unmatched closing parenthesis at line {line}")
        if depth == 0 and char in "{};":
            emit()
            result.append((line, char))
        else:
            buf.append(char)
            value = "".join(buf).strip() if char in "):" else ""
            if depth == 0 and (char == ")" and CONTROL.match(value) or char == ":" and
                               (index == 0 or source[index - 1] != ":") and
                               (index + 1 == len(source) or source[index + 1] != ":") and
                               re.fullmatch(r"(?:\w+|case\s+[^:]+|default):", value)):
                emit()
        if char == "\n":
            line += 1
    if depth:
        raise ValueError(f"unclosed parenthesis at line {start}")
    emit()
    return result


class Parser:
    def __init__(self, fn, source, original, base):
        self.fn = fn
        self.items = tokens(source, base)
        self.pos = 0
        self.labels = {}
        self.jumps = []
        self.breaks = []
        self.tags = {}
        tag = ""
        lines = original.splitlines()
        for offset, line in enumerate(lines):
            if line.strip().startswith("//"):
                tag = "mfcr" if re.match(r"\s*// mfcr\b", line) else ""
                if tag:
                    following = "\n".join(lines[offset + 1:offset + 42])
                    dest = re.search(r"mfcr\s+(r\d+)", line)
                    if dest and re.search(r"REX_STORE_U(?:32|64)\(ctx\.r1\.u32[^,]*,\s*ctx\." + dest[1] + r"\.u\d+\)", following):
                        tag = "mfcr-own-frame-save"
            self.tags[base + offset] = tag
        for m in DECL.finditer(source):
            fn.local |= bits(m[1][2:])
        for m in REF.finditer(source):
            if m["ctx"]:
                fn.context |= bits(m["n"])
        self.add(Node(base, "entry", "entry"))
        self.sequence([0])
        if self.pos != len(self.items):
            fn.nodes[0].problem = "unparsed/unbalanced function body"
        for node, label in self.jumps:
            if label in self.labels:
                fn.nodes[node].succ.append(self.labels[label])
            else:
                fn.nodes[node].problem = f"unknown branch target {label}"
        fn.pred = [[] for _ in fn.nodes]
        for i, node in enumerate(fn.nodes):
            for j in node.succ:
                fn.pred[j].append(i)
        pending = [0]
        while pending:
            i = pending.pop()
            if i not in fn.reachable:
                fn.reachable.add(i)
                pending.extend(fn.nodes[i].succ)
        accessed_local = 0
        fn.context = 0
        for node in fn.nodes:
            accessed_local |= node.local_use | node.local_def
            if not node.sync:
                for ref in REF.finditer(node.text):
                    if ref["ctx"]:
                        fn.context |= bits(ref["n"])
        if accessed_local & ~fn.local:
            fn.nodes[0].problem = "bare CR access without recognized local declaration"

    def add(self, node, incoming=()):
        i = len(self.fn.nodes)
        self.fn.nodes.append(node)
        for j in incoming:
            self.fn.nodes[j].succ.append(i)
        return i

    def sequence(self, incoming):
        while self.pos < len(self.items) and self.items[self.pos][1] != "}":
            incoming = self.statement(incoming)
        return incoming

    def block(self, incoming):
        self.pos += 1
        first = len(self.fn.nodes)
        outgoing = self.sequence(incoming)
        if self.pos >= len(self.items):
            self.add(Node(self.fn.line, "missing }", problem="unclosed block"), outgoing)
        else:
            self.pos += 1
        group = self.fn.nodes[first:]
        syncs = [n for n in group if n.kind in ("save", "spill", "reload", "restore")]
        if syncs:
            calls = [n for n in group if n.kind == "call"]
            if len(calls) == 1 and all(n.kind in ("save", "spill", "reload", "restore", "call") for n in group):
                call = calls[0]
                position = group.index(call)
                masks = {kind: 0 for kind in ("save", "spill", "reload", "restore")}
                valid = True
                for k, n in enumerate(group):
                    if n.kind != "call":
                        masks[n.kind] |= n.sync
                        valid &= (k < position) == (n.kind in ("save", "spill"))
                valid &= masks["save"] == masks["spill"] == masks["restore"]
                valid &= not (masks["reload"] & ~masks["spill"])
                if valid:
                    call.spill = masks["spill"]
                    call.reload = masks["reload"]
                    for n in syncs:
                        n.tag = "wrapper"
        return outgoing

    def statement(self, incoming):
        line, text = self.items[self.pos]
        self.pos += 1
        if text == ";":
            return incoming
        terminated = self.pos < len(self.items) and self.items[self.pos][1] == ";" and not CONTROL.match(text)
        if terminated:
            self.pos += 1
        if text == "{":
            self.pos -= 1
            return self.block(incoming)
        if text.startswith("if") and re.fullmatch(r"if\s*\(.*\)", text, re.S):
            use, local, errors = predicate(text)
            i = self.add(Node(line, text, "branch", use=use, local_use=local, problem="; ".join(errors)), incoming)
            yes = self.statement([i]) if self.pos < len(self.items) else []
            no = [i]
            if self.pos < len(self.items) and self.items[self.pos][1] == "else":
                self.pos += 1
                no = self.statement([i])
            return yes + no
        if text.startswith("switch") and re.fullmatch(r"switch\s*\(.*\)", text, re.S):
            use, local, errors = predicate(text)
            i = self.add(Node(line, text, "switch", use=use, local_use=local, problem="; ".join(errors)), incoming)
            if self.pos >= len(self.items) or self.items[self.pos][1] != "{":
                self.fn.nodes[i].problem = "unsupported switch body"
                return [i]
            self.pos += 1
            self.breaks.append([])
            tail = []
            default = False
            while self.pos < len(self.items) and self.items[self.pos][1] != "}":
                ln, item = self.items[self.pos]
                if re.fullmatch(r"case\s+[^:]+:|default:", item):
                    self.pos += 1
                    j = self.add(Node(ln, item, "label"), tail + [i])
                    default |= item == "default:"
                    tail = [j]
                else:
                    tail = self.statement(tail)
            if self.pos == len(self.items):
                self.fn.nodes[i].problem = "unclosed switch"
            else:
                self.pos += 1
            return tail + self.breaks.pop() + ([] if default else [i])
        if re.match(r"(?:for|while)\s*\(", text):
            i = self.add(Node(line, text, "branch", problem="unsupported structured loop; use generated goto CFG"), incoming)
            tail = self.statement([i]) if self.pos < len(self.items) else []
            for j in tail:
                self.fn.nodes[j].succ.append(i)
            return [i]
        if re.fullmatch(r"[A-Za-z_]\w*:", text):
            label = text[:-1]
            i = self.add(Node(line, text, "label"), incoming)
            if label in self.labels:
                self.fn.nodes[i].problem = f"duplicate label {label}"
            self.labels[label] = i
            return [i]
        if re.fullmatch(r"goto\s+\w+", text):
            i = self.add(Node(line, text, "goto"), incoming)
            self.jumps.append((i, text.split()[1]))
            return []
        if text == "break" and self.breaks:
            i = self.add(Node(line, text, "break"), incoming)
            self.breaks[-1].append(i)
            return []
        if text == "return":
            self.add(Node(line, text, "return"), incoming)
            return []
        node = self.effect(line, text)
        if not terminated and self.pos < len(self.items) and self.items[self.pos][1] == "{":
            node.problem = node.problem or "unsupported block introducer (lambda/initializer/control)"
        if not (node.use or node.define or node.problem or node.target or node.sync or node.kind == "stop"):
            return incoming
        i = self.add(node, incoming)
        return [] if node.kind == "stop" else [i]

    def effect(self, line, text):
        node = Node(line, text, tag=self.tags.get(line, ""))
        # The exact generated wrapper is validated as a block, never a guest def.
        patterns = [
            ("save", r"const auto s_cr([0-7]) = ctx\.cr\1"),
            ("spill", r"ctx\.cr([0-7]) = cr\1"),
            ("reload", r"cr([0-7]) = ctx\.cr\1"),
            ("restore", r"ctx\.cr([0-7]) = s_cr\1"),
        ]
        for kind, pattern in patterns:
            m = re.fullmatch(pattern, text)
            if m:
                node.kind, node.sync = kind, bits(m[1])
                return node
        if text == "__builtin_trap()":
            node.kind = "stop"
            return node
        if "REX_FATAL" in text:
            node.problem = "generated unresolved/fatal control"
            return node
        if re.search(r"\b(?:SEH_\w+|__try|__except|__finally|setjmp|longjmp|ppc_setjmp|ppc_longjmp|throw|try|catch|co_await|asm)\b", text):
            node.problem = "nonlocal/exception control or setjmp/longjmp (ctx-only snapshot)"
        if re.search(r"(?<![\w.])ctx\s*=|=\s*ctx\b(?!\s*\.)|&\s*ctx\b(?!\s*\.)|(?:memcpy|memmove).*\bctx\b(?!\s*\.)", text):
            node.problem = "raw context copy/snapshot/alias (localized CR not represented)"
        if re.search(r"\bREX_CALL_INDIRECT_FUNC\s*\(", text):
            node.kind, node.target = "call", "<indirect>"
        else:
            m = re.fullmatch(r"(\w+)\(\s*ctx\s*,\s*base\s*\)", text)
            if m:
                node.kind, node.target = "call", m[1]
            elif re.search(r"\bctx\b(?!\.)", text) and text != "REX_FUNC_PROLOGUE()":
                node.problem = node.problem or "unknown context-consuming statement/call"
        if node.target:
            return node
        if re.match(r"(?:if|else|goto|return|switch|case|default|break|continue|do)\b|#", text):
            node.problem = "unsupported control/preprocessor statement"
        define = local_def = 0
        rhs = text
        m = re.fullmatch(r"(" + CR + r")\.(compare(?:<[^;]+>)?|setFromMask|set_raw)\((.*)\)", text, re.S)
        if m:
            dest = REF.fullmatch(m[1])
            define = bits(dest["n"])
            local_def = define if not dest["ctx"] else 0
            rhs = m[3]
        else:
            m = re.fullmatch(r"(" + CR + r"(?:\.(?:lt|gt|eq|so|un))?)\s*(=|[&|^+*/%\-]=|<<=|>>=)\s*(.*)", text, re.S)
            if m:
                dest = REF.fullmatch(m[1])
                define = bits(dest["n"], dest["m"])
                local_def = define if not dest["ctx"] else 0
                if dest["m"] is None and m[2] != "=":
                    node.problem = node.problem or "unsupported whole-field CR compound write"
                rhs = m[3] if m[2] == "=" else m[1] + " " + m[3]
            elif re.search(CR + r".*(?:\+\+|--|(?<![=!<>])=(?!=))", text):
                # GPR destinations with CR reads (mfcr packing) are normal reads.
                if not re.match(r"(?:ctx\.)?r\d+\.\w+\s*(?:=|\|=)", text):
                    node.problem = node.problem or "unsupported CR write/effect"
        if not define:
            assignment = re.fullmatch(r"([\w.]+)\s*(?:=|[&|^+*/%\-]=|<<=|>>=)\s*(.*)", text, re.S)
            if assignment:
                node.problem = node.problem or "; ".join(references(assignment[1])[2])
                rhs = assignment[2]
        use, local, errors = references(rhs)
        if use and re.search(r"(?<![=!<>])=(?!=)|\+\+|--", rhs):
            node.problem = node.problem or "unsupported nested CR mutation"
        calls = re.sub(CR + r"\.raw\(\)", "0", rhs)
        if use and re.search(r"(?<![.\w])\w+(?:<[^;]*>)?\s*\(", calls):
            node.problem = node.problem or "unmodeled call receiving CR (possible reference write)"
        node.use, node.local_use = use, local
        node.define, node.local_def = define, local_def
        node.problem = node.problem or "; ".join(errors)
        return node


def parse_file(path, source=None):
    original = source if source is not None else path.read_text(encoding="utf-8")
    stripped = clean(original)
    result = []
    matches = list(FUNC.finditer(stripped))
    for m in matches:
        start = m.end()
        depth = 1
        end = start
        while end < len(stripped) and depth:
            depth += (stripped[end] == "{") - (stripped[end] == "}")
            end += 1
        base = stripped.count("\n", 0, start) + 1
        fn = Function(m[1], str(path), base)
        Parser(fn, stripped[start:end - 1], original[start:end - 1], base)
        if depth:
            fn.nodes[0].problem = "unclosed function"
        for node in fn.nodes:
            if node.sync and node.tag != "wrapper":
                node.problem = "CR transfer outside a validated call wrapper"
        result.append(fn)
    if not matches:
        raise ValueError(f"{path}: no DEFINE_REX_FUNC bodies")
    return result


def resolve(target, functions):
    return functions.get(target) or functions.get(target.removeprefix("__imp__"))


def effects(node, functions):
    callee = resolve(node.target, functions) if node.target else None
    return node.use | (callee.need if callee else 0), node.define | (callee.must if callee else 0)


def must_defined(fn, functions):
    before = [ALL] * len(fn.nodes)
    after = [ALL] * len(fn.nodes)
    before[0] = 0
    pending = deque(sorted(fn.reachable))
    queued = set(pending)
    while pending:
        i = pending.popleft()
        queued.remove(i)
        incoming = 0 if i == 0 else ALL
        if i:
            for j in fn.pred[i]:
                if j in fn.reachable:
                    incoming &= after[j]
        value = incoming | effects(fn.nodes[i], functions)[1]
        before[i] = incoming
        if value != after[i]:
            after[i] = value
            for j in fn.nodes[i].succ:
                if j not in queued:
                    pending.append(j)
                    queued.add(j)
    exits = [after[i] for i in fn.reachable if fn.nodes[i].kind == "return" or not fn.nodes[i].succ and fn.nodes[i].kind != "stop"]
    guaranteed = ALL if exits else 0
    for value in exits:
        guaranteed &= value
    return before, guaranteed


def may_flow(fn, functions, local_only=False):
    after = [0] * len(fn.nodes)
    pending = deque(sorted(fn.reachable))
    queued = set(pending)
    while pending:
        i = pending.popleft()
        queued.remove(i)
        incoming = 0
        for j in fn.pred[i]:
            incoming |= after[j]
        node = fn.nodes[i]
        callee = resolve(node.target, functions) if node.target else None
        if local_only:
            value = (incoming & ~effects(node, functions)[1]) | node.local_def | (callee.local_out if callee else 0)
        else:
            value = incoming | node.local_def
        if value != after[i]:
            after[i] = value
            for j in node.succ:
                if j not in queued:
                    pending.append(j)
                    queued.add(j)
    return after


def liveness(fn, functions):
    live = [0] * len(fn.nodes)
    out = [0] * len(fn.nodes)
    pending = deque(sorted(fn.reachable, reverse=True))
    queued = set(pending)
    while pending:
        i = pending.popleft()
        queued.remove(i)
        node = fn.nodes[i]
        value = fn.demand if node.kind == "return" or not node.succ and node.kind != "stop" else 0
        for j in node.succ:
            value |= live[j]
        out[i] = value
        use, define = effects(node, functions)
        value = use | (value & ~define)
        if value != live[i]:
            live[i] = value
            for j in fn.pred[i]:
                if j in fn.reachable and j not in queued:
                    pending.append(j)
                    queued.add(j)
    return live, out


def analyze(functions):
    callers = defaultdict(set)
    for fn in functions.values():
        for i in fn.reachable:
            node = fn.nodes[i]
            callee = resolve(node.target, functions) if node.target else None
            if callee:
                callers[callee.name].add(fn.name)
            elif node.target:
                node.problem = "unresolved indirect target/input/output" if node.target == "<indirect>" else "external/missing body; CR effects unknown"
        fn.opaque = any(fn.nodes[i].problem for i in fn.reachable)

    # Guaranteed definitions first; then live-in only grows, including recursion.
    pending = deque(functions)
    queued = set(pending)
    while pending:
        fn = functions[pending.popleft()]
        queued.remove(fn.name)
        fn.before, must = must_defined(fn, functions)
        writes = 0
        opaque = fn.opaque
        for i in fn.reachable:
            node = fn.nodes[i]
            writes |= node.define
            callee = resolve(node.target, functions) if node.target else None
            if callee:
                writes |= callee.writes
                opaque |= callee.opaque
        flow = may_flow(fn, functions, True)
        local_out = 0
        for i in fn.reachable:
            if fn.nodes[i].kind == "return" or not fn.nodes[i].succ and fn.nodes[i].kind != "stop":
                local_out |= flow[i]
        must = 0 if any(fn.nodes[i].problem and fn.nodes[i].kind != "call" for i in fn.reachable) else must
        changed = (must, writes, local_out, opaque) != (fn.must, fn.writes, fn.local_out, fn.opaque)
        fn.must, fn.writes, fn.local_out, fn.opaque = must, writes, local_out, opaque
        if changed:
            for caller in callers[fn.name]:
                if caller not in queued:
                    pending.append(caller)
                    queued.add(caller)
    pending = deque(functions)
    queued = set(pending)
    while pending:
        fn = functions[pending.popleft()]
        queued.remove(fn.name)
        fn.before, _ = must_defined(fn, functions)
        need = 0
        for i in fn.reachable:
            need |= effects(fn.nodes[i], functions)[0] & ~fn.before[i]
        if need != fn.need:
            fn.need = need
            for caller in callers[fn.name]:
                if caller not in queued:
                    pending.append(caller)
                    queued.add(caller)
    pending = deque(functions)
    queued = set(pending)
    while pending:
        fn = functions[pending.popleft()]
        queued.remove(fn.name)
        _, fn.live = liveness(fn, functions)
        for i in fn.reachable:
            callee = resolve(fn.nodes[i].target, functions) if fn.nodes[i].target else None
            if callee and fn.live[i] & ~callee.demand:
                callee.demand |= fn.live[i]
                if callee.name not in queued:
                    pending.append(callee.name)
                    queued.add(callee.name)
    return functions


def origin(fn, mask, functions):
    """One bounded source/call-chain witness for a live-in bit."""
    bit = mask & -mask
    seen = set()
    chain = []
    while fn.name not in seen and len(chain) < 5:
        seen.add(fn.name)
        for i in sorted(fn.reachable):
            node = fn.nodes[i]
            if effects(node, functions)[0] & bit & ~fn.before[i]:
                chain.append(f"{fn.path}:{node.line} {fn.name}" + (f" -> {node.target}" if node.target else ""))
                callee = resolve(node.target, functions) if node.target else None
                if callee:
                    fn = callee
                    break
                return " | ".join(chain)
        else:
            break
    return " | ".join(chain)


def unresolved_kind(node):
    if node.target:
        return "UNRESOLVED_INDIRECT" if node.target == "<indirect>" else "UNRESOLVED_EXTERNAL"
    for text, kind in [("nonlocal/exception", "NONLOCAL"), ("snapshot", "SNAPSHOT"),
                       ("structured loop", "LOOP"), ("context-consuming", "CONTEXT_EFFECT"),
                       ("wrapper", "TRANSFER"), ("CR", "CR_EFFECT")]:
        if text in node.problem:
            return "UNRESOLVED_" + kind
    return "UNRESOLVED_CONTROL"


def undefined_path(fn, destination, mask, functions):
    bit = mask & -mask
    pending = deque([0])
    previous = {0: None}
    while pending:
        i = pending.popleft()
        if i == destination:
            path = []
            while i is not None:
                node = fn.nodes[i]
                if node.kind in ("switch", "branch", "label", "goto", "call"):
                    path.append(f"L{node.line}:{node.text[:50]}")
                i = previous[i]
            return " -> ".join(reversed(path[:6]))
        if effects(fn.nodes[i], functions)[1] & bit:
            continue
        for j in fn.nodes[i].succ:
            if j not in previous:
                previous[j] = i
                pending.append(j)
    return "unresolved path"


def findings(functions):
    for fn in functions.values():
        dirty = may_flow(fn, functions)
        for i in sorted(fn.reachable):
            node = fn.nodes[i]
            if node.problem:
                demand = fn.live[i] if node.target else node.use | node.define
                yield unresolved_kind(node), fn, node, demand, node.problem + (f"; live-output={names(demand)}; input-demand=unknown; spill={names(node.spill)}; reload={names(node.reload)}" if node.target else "")
            missing = node.use & ~fn.before[i]
            if missing:
                if node.tag.startswith("mfcr"):
                    kind = "INCOMING_MFCR_SAVE" if node.tag == "mfcr-own-frame-save" else "INCOMING_MFCR"
                    detail = "incoming CR packing/save; restoration/value use needs manual classification"
                else:
                    local = missing & node.local_use
                    kind = "LOCAL_READ_BEFORE_DEF" if local else "CONTEXT_INPUT_CANDIDATE"
                    detail = "guest input replaced by zero-initialized local" if local else "incoming context CR; retain ctx or prove initialization before localization"
                yield kind, fn, node, missing, detail
            if not node.target:
                continue
            callee = resolve(node.target, functions)
            if not callee:
                continue
            need = callee.need
            if need:
                yield "CALL_INPUT", fn, node, need, origin(callee, need, functions)
            changed_local = 0
            for j in fn.pred[i]:
                changed_local |= dirty[j]
            missing_spill = need & changed_local & ~node.spill
            if missing_spill:
                yield "LOCAL_CALL_INPUT_NOT_SPILLED", fn, node, missing_spill, "callee consumes CR changed in caller locals; no validated spill"
            undefined_spill = need & node.spill & ~fn.before[i]
            if undefined_spill:
                yield "LOCAL_CALL_INPUT_UNDEFINED", fn, node, undefined_spill, "wrapper passes zero-initialized local bits without guest definitions on every incoming path"
            output = fn.live[i] & callee.writes
            if output:
                yield "RETURN_FLAG_USE", fn, node, output, f"read after call before another definition; callee={callee.path}:{callee.line}"
                lost = output & callee.local_out
                if lost:
                    yield "LOCAL_RETURN_NOT_EXPORTED", fn, node, lost, "callee may return localized CR changes without exporting them to ctx"
                stale = output & fn.local & ~node.reload
                if stale:
                    yield "LOCAL_RETURN_NOT_RELOADED", fn, node, stale, "caller reads localized CR after call without validated copy-back (including post-call-only fields)"
            if callee.opaque:
                yield "UNRESOLVED_CALLEE", fn, node, fn.live[i], "callee has transitive unresolved semantics; live output is a demand, not a preservation guarantee"


def report(functions, gen, limit):
    counts = Counter()
    examples = defaultdict(list)
    affected = defaultdict(set)
    for kind, fn, node, mask, detail in findings(functions):
        counts[kind] += 1
        affected[kind].add(fn.name)
        if len(examples[kind]) < limit:
            examples[kind].append((fn, node, mask, detail))
    print(f"CR gate: {gen}")
    print(f"functions={len(functions)} styles=" + " ".join(f"{k}:{v}" for k, v in sorted(Counter(f.style for f in functions.values()).items())))
    print(f"reachable-nodes={sum(len(f.reachable) for f in functions.values())} known-live-in-functions={sum(bool(f.need) for f in functions.values())} unresolved-functions={sum(f.opaque for f in functions.values())}")
    print(f"known-call-input-sites={counts.get('CALL_INPUT', 0)} returned-flag-use-sites={counts.get('RETURN_FLAG_USE', 0)}")
    for kind in sorted(counts):
        print(f"{kind}: sites={counts[kind]} functions={len(affected[kind])}")
        for fn, node, mask, detail in examples[kind]:
            target = f" target={node.target}" if node.target else ""
            print(f"  {fn.path}:{node.line} {fn.name} [{fn.style}]{target} bits={names(mask)} | {detail}")
            print(f"    {node.text[:180]}")
            if node.use & ~fn.before[fn.nodes.index(node)] & mask:
                print("    undef-path: " + undefined_path(fn, fn.nodes.index(node), mask, functions))
    blocked = sum(value for kind, value in counts.items() if kind.startswith(("LOCAL_", "UNRESOLVED", "INCOMING_MFCR")))
    print(f"GATE={'BLOCKED' if blocked else 'PASS'} blocking-sites={blocked}; witnesses bounded to {limit}/category")
    print("PASS applies only to modeled supplied C++; context candidates, native overrides and dynamic targets do not authorize CR localization.")
    return bool(blocked)


def self_test():
    def fixture(body):
        return parse_file(Path("fixture.cpp"), body)

    source = """
DEFINE_REX_FUNC(branch) {
 PPCCRRegister cr6{};
 if (ctx.r3.u32) goto skipped;
 cr6.compare<int32_t>(0, 1, ctx.xer);
 skipped:
 if (cr6.eq) return;
 return;
}
DEFINE_REX_FUNC(loop) {
 PPCCRRegister cr0{};
 again:
 if (cr0.eq) return;
 cr0.compare<int32_t>(0, 1, ctx.xer);
 goto again;
}
DEFINE_REX_FUNC(partial) {
 PPCCRRegister cr2{};
 cr2.lt = 1;
 cr2.eq ^= cr2.un;
 if (cr2.gt) return;
 return;
}
DEFINE_REX_FUNC(leaf) {
 if (ctx.cr3.eq) return;
 return;
}
DEFINE_REX_FUNC(mid) {
 __imp__leaf(ctx, base);
 return;
}
DEFINE_REX_FUNC(top) {
 mid(ctx, base);
 return;
}
DEFINE_REX_FUNC(producer) {
 PPCCRRegister cr6{};
 cr6.compare<int32_t>(0, 1, ctx.xer);
 return;
}
DEFINE_REX_FUNC(consumer) {
 PPCCRRegister cr6{};
 producer(ctx, base);
 if (cr6.eq) return;
 return;
}
DEFINE_REX_FUNC(unknown) {
 REX_CALL_INDIRECT_FUNC(ctx.ctr.u32);
 if (ctx.cr5.so) return;
 return;
}
DEFINE_REX_FUNC(context) {
 ctx.cr6.compare<int32_t>(0, 1, ctx.xer);
 return;
}
DEFINE_REX_FUNC(whole) {
 PPCCRRegister cr1{};
 PPCCRRegister cr2{};
 cr1.set_raw(cr1.raw() | cr2.raw());
 cr2.setFromMask(mask, 15);
 cr1 = cr2;
 return;
}
DEFINE_REX_FUNC(switcher) {
 PPCCRRegister cr0{};
 switch (ctx.r3.u32) {
 case 0: goto defined;
 default: goto read;
 }
 defined:
 cr0.eq = 1;
 read:
 if (cr0.eq) return;
 return;
}
DEFINE_REX_FUNC(wrapped) {
 PPCCRRegister cr3{};
 cr3.eq = 1;
 {
 const auto s_cr3 = ctx.cr3; ctx.cr3 = cr3;
 leaf(ctx, base);
 cr3 = ctx.cr3;
 ctx.cr3 = s_cr3;
 }
 return;
}
DEFINE_REX_FUNC(snapshot) {
 PPCContext env{};
 env = ctx;
 temp.s64 = ppc_setjmp(ctx.r3.u32);
 if (temp.s64) ctx = env;
 return;
}
DEFINE_REX_FUNC(bridge) {
 producer(ctx, base);
 return;
}
DEFINE_REX_FUNC(outer) {
 bridge(ctx, base);
 if (ctx.cr6.eq) return;
 return;
}
DEFINE_REX_FUNC(skipped_spill) {
 PPCCRRegister cr3{};
 if (ctx.r3.u32) goto pass;
 cr3.eq = 1;
 pass:
 {
 const auto s_cr3 = ctx.cr3; ctx.cr3 = cr3;
 leaf(ctx, base);
 cr3 = ctx.cr3;
 ctx.cr3 = s_cr3;
 }
 return;
}
DEFINE_REX_FUNC(frame_save) {
 PPCCRRegister cr2{};
 // mfcr r12
 ctx.r12.u64 = cr2.lt;
 // stw r12,-12(r1)
 REX_STORE_U32(ctx.r1.u32 + -12, ctx.r12.u32);
 return;
}
DEFINE_REX_FUNC(bitwise) {
 ctx.r9.u64 = ctx.r10.u64 & ctx.r11.u64;
 ctx.r9.u64 = std::countl_zero(ctx.r10.u64);
 ctx.r9.u64 = std::countl_zero(ctx.r11.u64);
 return;
}
DEFINE_REX_FUNC(hidden) {
 if (opaque(ctx)) return;
 return;
}
DEFINE_REX_FUNC(escape) {
 foo(ctx.cr6.eq);
 return;
}
DEFINE_REX_FUNC(unreachable) {
 goto done;
 if (ctx.cr7.eq) return;
 done:
 return;
}
"""
    fs = analyze({f.name: f for f in fixture(source)})
    assert fs["branch"].need == bits(6, "eq")
    assert fs["loop"].need == bits(0, "eq"), "backedge cannot initialize first iteration"
    assert fs["partial"].need == bits(2, "eq") | bits(2, "so") | bits(2, "gt")
    assert fs["partial"].must == bits(2, "lt") | bits(2, "eq")
    assert fs["top"].need == fs["mid"].need == bits(3, "eq")
    assert fs["consumer"].need == 0 and fs["producer"].demand & bits(6, "eq")
    assert fs["context"].style == "context" and fs["producer"].style == "local"
    assert fs["whole"].need == bits(1) | bits(2) and fs["whole"].must == bits(1) | bits(2)
    assert not references("cr0.eq & cr1.gt")[2] and references("&ctx.cr0.eq")[2]
    assert references("ctx.cr = value")[2] and references("ctx.cr[index]")[2]
    assert fs["switcher"].need == bits(0, "eq")
    observed = list(findings(fs))
    kinds = {(k, f.name) for k, f, *_ in observed}
    assert ("LOCAL_RETURN_NOT_EXPORTED", "consumer") in kinds
    assert ("LOCAL_RETURN_NOT_RELOADED", "consumer") in kinds
    assert any(k == "UNRESOLVED_INDIRECT" and f.name == "unknown" and mask == bits(5, "so") for k, f, n, mask, detail in observed)
    assert ("LOCAL_CALL_INPUT_NOT_SPILLED", "wrapped") not in kinds
    assert ("LOCAL_CALL_INPUT_UNDEFINED", "skipped_spill") in kinds
    assert ("LOCAL_RETURN_NOT_EXPORTED", "bridge") in kinds
    assert ("INCOMING_MFCR_SAVE", "frame_save") in kinds
    assert ("LOCAL_READ_BEFORE_DEF", "frame_save") not in kinds and not fs["frame_save"].opaque
    assert not fs["wrapped"].opaque and fs["snapshot"].opaque
    assert not fs["bitwise"].opaque and fs["hidden"].opaque and fs["escape"].opaque
    assert fs["unreachable"].need == 0
    compare = next(n for n in fs["branch"].nodes if n.text.startswith("cr6.compare"))
    assert source.splitlines()[compare.line - 1].strip() == compare.text + ";"
    bad = analyze({f.name: f for f in fixture("DEFINE_REX_FUNC(bad) { if (ctx.cr0.eq) goto absent; return; }")})
    assert bad["bad"].opaque and any("unknown branch target" in n.problem for n in bad["bad"].nodes)
    unknown_block = fixture("DEFINE_REX_FUNC(block) { auto f = [&] { ctx.cr0.eq = 1; }; if (ctx.cr0.eq) return; return; }")[0]
    analyze({unknown_block.name: unknown_block})
    assert unknown_block.opaque
    print("CR self-test: branch skip, backedge, partial/RMW/un, transitive input, returned flag, indirect demand, storage style, whole-field defs, switch, wrapper and snapshot: OK")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gen", type=Path, default=ROOT / "app/generated/default")
    parser.add_argument("--limit", type=int, default=4, help="maximum witnesses per category (default 4)")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return 0
    if args.limit < 0:
        parser.error("--limit must be nonnegative")
    paths = sorted(args.gen.glob("*_recomp.*.cpp"))
    if not paths:
        parser.error(f"no generated *_recomp.*.cpp in {args.gen}")
    functions = {}
    try:
        for path in paths:
            for fn in parse_file(path):
                if fn.name in functions:
                    raise ValueError(f"duplicate function body {fn.name}: {path}")
                functions[fn.name] = fn
        analyze(functions)
        return int(report(functions, args.gen.resolve(), args.limit))
    except (OSError, ValueError, RecursionError) as error:
        print(f"GATE=BLOCKED parse/analysis failure: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
