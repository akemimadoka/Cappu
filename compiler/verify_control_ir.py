"""Independent structural/dataflow checks for the selected A3 scalar IR."""
from collections import deque
from compiler import verify_protocol as protocol
from compiler.verify_typed import OPS, INTS, bounds
from compiler.verify_lexer import position
from compiler.verify_lexer import LexerFailure, byte_literal_value, byte_string_value
# Shared `&[u8]` / `&u8` (D058) and the builtin slice operations: name,
# argument types and result type, keyed by the typed operator number.
SLICE, BYTE_REF = 7, 8
VALUE_TYPES = {0, 1, 2, 3, 4, 5, SLICE, BYTE_REF}
BUILTINS = {1: ('slice_len', [SLICE], 5), 2: ('slice_get', [SLICE, 5], BYTE_REF),
            3: ('slice_subslice', [SLICE, 5, 5], SLICE)}
CAPS = {'nodes': 64, 'steps': 256, 'functions': 8, 'parameters': 16, 'locals': 16, 'links': 128, 'origins': 64}
ZERO = {'node': dict(kind=0, type_id=0, operator=0, index=0, scope=0, left=0, right=0, arguments=dict(start=0, count=0), start=0, end=0), 'instruction': dict(op=0, node=0, function=0, label=0, byte_offset=0), 'function': dict(name=dict(kind=0, start=0, end=0), parameters=dict(start=0, count=0), result_type=0, body=0), 'parameter': dict(name=dict(kind=0, start=0, end=0), type_id=0), 'local': dict(statement=0, function=0, type_id=0), 'argument': 0, 'origin': 0}
TABLES = [('nodes', 'n', 'Node', 'node'), ('steps', 's', 'Step', 'instruction'), ('functions', 'f', 'bind::Signature', 'function'), ('parameters', 'p', 'bind::Parameter', 'parameter'), ('locals', 'l', 'Local', 'local'), ('links', 'a', 'usize', 'argument'), ('origins', 'o', 'usize', 'origin')]

def literal(value):
    if isinstance(value, dict):
        return '{' + ','.join((k + ':' + literal(v) for k, v in value.items())) + '}'
    return str(value)

def driver(source=None):
    fields = ['bits:u8', 'labels:usize']
    values = ['bits:typed::target_bits(&p)', 'labels:typed::label_count(&p)']
    helpers = []
    for count, prefix, ty, accessor in TABLES:
        ty = 'typed::' + ty if ty in {'Node', 'Step', 'Local'} else ty
        counter = {'nodes': 'node_count', 'steps': 'step_count', 'functions': 'function_count', 'parameters': 'parameter_count', 'locals': 'local_count', 'links': 'link_count', 'origins': 'node_count'}[count]
        zero = literal(ZERO[accessor])
        zero = ty + zero if isinstance(ZERO[accessor], dict) else zero
        if accessor in {'node', 'function', 'parameter'}:
            zero = zero.replace('arguments:{', 'arguments:parser::Range{').replace('parameters:{', 'parameters:parser::Range{').replace('name:{', 'name:lex::Token{')
        helpers.append(f'fn q_{prefix}(p:&typed::Program,i:usize)->{ty}{{if i<typed::{counter}(p){{return typed::{accessor}(p,i);}}return {zero};}}')
        fields.append(count + ':usize')
        values.append(count + ':typed::' + counter + '(&p)')
        for i in range(CAPS[count]):
            fields.append(f'{prefix}{i}:{ty}')
            values.append(f'{prefix}{i}:q_{prefix}(&p,{i})')
    text = 'import compiler::typed as typed; import compiler::bind as bind; import compiler::source as text;import compiler::lexer as lex; import compiler::parser as parser;\n' + '\n'.join(helpers) + '\n' + 'type Data = {' + ','.join(fields) + '};type Output = {data:Option<Data>,error:Option<typed::Diagnostic>};' + 'fn main()->Output{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);' + 'if status!=0{return Output{data:None,error:Some(typed::Diagnostic{phase:0,code:status,position:text::Position{byte_offset:0,line:1,column:1}})};}' + 'match text::from_bytes(bytes){Err(at)=>{return Output{data:None,error:Some(typed::Diagnostic{phase:0,code:254,position:at})};},' + 'Ok(source)=>{match typed::analyze(source,64){Err(e)=>{return Output{data:None,error:Some(e)};},' + 'Ok(p)=>{return Output{data:Some(Data{' + ','.join(values) + '}),error:None};},}},};}'
    if source is not None:
        a = text.index('let mut bytes=vec_new::<u8>();')
        b = text.index('match text::from_bytes(bytes)', a)
        load = ''.join(('match vec_try_push(&mut bytes,' + str(byte) + '){None=>{},Some(_)=>{return Output{data:None,error:Some(typed::Diagnostic{phase:0,code:255,position:text::Position{byte_offset:0,line:1,column:1}})};},};' for byte in source))
        text = text[:a] + 'let mut bytes=vec_new::<u8>();' + load + text[b:]
    return text

def require(test, message):
    if not test:
        raise ValueError(message)

def numbers(value):
    if isinstance(value, dict):
        for x in value.values():
            numbers(x)
    else:
        require(type(value) is int and value >= 0, 'non-natural IR field')


def shape(actual, expected):
    if isinstance(expected, dict):
        require(type(actual) is dict and actual.keys() == expected.keys(), 'wrong IR row fields')
        for key in expected:
            shape(actual[key], expected[key])
    else:
        require(type(actual) is int, 'wrong IR row field type')

def validate(data, source):
    require(set(data) == {'bits', 'labels'} | set(CAPS) | {prefix + str(i) for count, prefix, _, _ in TABLES for i in range(CAPS[count])}, 'wrong IR observation fields')
    numbers(data)
    require(data['bits'] == 64, 'wrong target width')
    tables = {}
    for count, prefix, _, accessor in TABLES:
        size = data[count]
        require(size <= CAPS[count], 'IR observation capacity exceeded')
        for i in range(size):
            shape(data[prefix + str(i)], ZERO[accessor])
        for i in range(size, CAPS[count]):
            require(protocol.exact(data[prefix + str(i)], ZERO[accessor]), 'nonzero padded IR row')
        tables[count] = [data[prefix + str(i)] for i in range(size)]
    require(data['origins'] == data['nodes'], 'origin table differs')
    for i in range(data['nodes']):
        require(data['o' + str(i)] <= data['n' + str(i)]['start'], 'invalid expression origin')
    nodes = tables['nodes']
    steps = tables['steps']
    funcs = tables['functions']
    params = tables['parameters']
    locals_ = tables['locals']
    links = tables['links']
    require(funcs, 'no functions')
    occupied = []
    for f in funcs:
        r = f['parameters']
        require(f['result_type'] in VALUE_TYPES and r['start'] + r['count'] <= len(params), 'invalid signature')
        occupied += list(range(r['start'], r['start'] + r['count']))
    require(sorted(occupied) == list(range(len(params))), 'parameter table not partitioned')
    require(len({l['statement'] for l in locals_}) == len(locals_), 'duplicate local identity')
    for l in locals_:
        require(l['function'] < len(funcs) and l['type_id'] in VALUE_TYPES, 'invalid local type or scope')
    for i, n in enumerate(nodes):
        k = n['kind']
        ty = n['type_id']
        require((1 <= k <= 7 or k in {10, 14, 15, 16}) and (ty in VALUE_TYPES or ty == 6)
                and (n['start'] < n['end'] <= len(source)), 'invalid node span or type')
        text = source[n['start']:n['end']]
        if k == 1:
            if text[:2] == b"b'":
                require(byte_literal_value(text.decode('ascii')) is not None and ty == 3, 'invalid byte literal')
            else:
                require(text.isdigit() and ty in INTS, 'invalid literal')
                require(bounds(ty, 64)[0] <= int(text) <= bounds(ty, 64)[1], 'literal outside type')
        elif k == 10:
            require(n['operator'] == 3 and text == b'*' and n['left'] < i and nodes[n['left']]['type_id'] == BYTE_REF
                    and ty == 3, 'invalid dereference')
        elif k == 14:
            require(ty == SLICE and byte_string_value(text.decode('ascii')) is not None, 'invalid byte string')
        elif k == 15:
            require(n['operator'] in BUILTINS and text == b'(' and n['left'] < i, 'invalid builtin call')
            name, wanted, result = BUILTINS[n['operator']]
            target = nodes[n['left']]
            a = n['arguments']
            require(target['kind'] == 16 and target['index'] == n['operator'] and ty == result
                    and a['count'] == len(wanted) and a['start'] + a['count'] <= len(links), 'invalid builtin signature')
            for j in range(a['count']):
                child = links[a['start'] + j]
                require(child < i and nodes[child]['type_id'] == wanted[j], 'invalid builtin argument')
        elif k == 16:
            require(ty == 6 and n['index'] in BUILTINS and text.decode('ascii') == BUILTINS[n['index']][0],
                    'invalid builtin descriptor')
        elif k == 2:
            require(n['scope'] < len(funcs), 'bad parameter scope')
            r = funcs[n['scope']]['parameters']
            require(n['index'] < r['count'] and params[r['start'] + n['index']]['type_id'] == ty, 'bad parameter type')
        elif k == 3:
            require(n['left'] < i and n['right'] < i, 'non-topological expression')
            a = nodes[n['left']]['type_id']
            b = nodes[n['right']]['type_id']
            op = n['operator']
            require(op in OPS and source[n['start']:n['end']].decode('ascii') == OPS[op] and (a == b), 'invalid operator')
            allowed = {2} if op >= 12 else {2} | INTS if op in {6, 7} else INTS
            require(a in allowed and ty == (2 if op >= 6 else a), 'invalid operator type')
        elif k == 4:
            require(n['index'] < len(funcs) and n['left'] < i, 'invalid callee')
            target = nodes[n['left']]
            f = funcs[n['index']]
            a = n['arguments']
            r = f['parameters']
            require(target['kind'] == 6 and target['index'] == n['index'] and (ty == f['result_type']) and (a['count'] == r['count']) and (a['start'] + a['count'] <= len(links)), 'invalid call signature')
            for j in range(a['count']):
                child = links[a['start'] + j]
                require(child < i and nodes[child]['type_id'] == params[r['start'] + j]['type_id'], 'invalid argument')
        elif k == 5:
            require(ty == 2 and n['index'] <= 1 and (source[n['start']:n['end']] == (b'true' if n['index'] else b'false')), 'invalid boolean literal')
        elif k == 6:
            require(ty == 6 and n['index'] < len(funcs), 'invalid function descriptor')
        elif k == 7:
            require(n['index'] < len(locals_) and locals_[n['index']]['type_id'] == ty and (locals_[n['index']]['function'] == n['scope']), 'invalid local read')
    groups = [[] for _ in funcs]
    last = 0
    for s in steps:
        require(last <= s['function'] < len(funcs), 'function instructions not grouped')
        last = s['function']
        groups[last].append(s)
    all_labels = set()
    maximum_iterations = 0
    for function, group in enumerate(groups):
        require(group, 'function without instructions')
        labels = {}
        for pc, s in enumerate(group):
            require(1 <= s['op'] <= 10 and s['byte_offset'] < len(source), 'invalid instruction')
            if s['op'] == 4:
                require(s['label'] not in all_labels, 'duplicate label')
                all_labels.add(s['label'])
                labels[s['label']] = pc
        edges = {}
        generators = {}
        uses = {}
        local_uses = {}
        for pc, s in enumerate(group):
            op = s['op']
            used = set()
            lu = set()
            generated = set()
            local_generated = set()
            next_ = []
            n = nodes[s['node']] if op in {1, 2, 3, 5, 7, 8, 9} and s['node'] < len(nodes) else None
            if op in {1, 2, 3, 5, 7, 8, 9}:
                require(n is not None, 'invalid value index')
            if op == 1:
                require(n['kind'] not in {6, 16}, 'descriptor evaluated')
                generated.add(s['node'])
                if n['kind'] == 2:
                    require(n['scope'] == function, 'foreign parameter read')
                if n['kind'] == 7:
                    lu.add(n['index'])
                    require(n['scope'] == function, 'foreign local read')
                if n['kind'] == 3:
                    used |= {n['left'], n['right']}
                if n['kind'] == 10:
                    used.add(n['left'])
                if n['kind'] in {4, 15}:
                    a = n['arguments']
                    used |= set(links[a['start']:a['start'] + a['count']])
            elif op in {2, 3}:
                require(n['kind'] == 3 and n['operator'] == (12 if op == 2 else 13), 'invalid short circuit')
                used.add(n['left'])
                generated.add(s['node'])
            elif op == 5:
                require(n['type_id'] == funcs[function]['result_type'] and n['type_id'] != 0, 'invalid value return')
                used.add(s['node'])
            elif op == 6:
                require(funcs[function]['result_type'] == 0, 'invalid void return')
            elif op in {7, 8, 9}:
                used.add(s['node'])
                if op == 8:
                    require(s['label'] < len(locals_), 'invalid local store')
                    l = locals_[s['label']]
                    require(l['function'] == function and l['type_id'] == n['type_id'], 'bad store type')
                    local_generated.add(s['label'])
                if op == 9:
                    require(n['type_id'] == 2, 'nonboolean branch')
            if op in {2, 3, 9, 10}:
                require(s['label'] in labels, 'missing branch target')
                target = labels[s['label']]
                if op in {2, 3}:
                    require(target > pc, 'backwards short circuit')
                next_.append(target)
            if op not in {5, 6, 10}:
                require(pc + 1 < len(group), 'function falls through')
                next_.append(pc + 1)
            if op in {5, 6}:
                at = s['byte_offset']
                require(source[at:at + 6] == b'return' or (op == 6 and at == funcs[function]['name']['start']), 'bad return source')
            edges[pc] = next_
            generators[pc] = (generated, local_generated)
            uses[pc] = used
            local_uses[pc] = lu
        reachable = {0}
        todo = deque([0])
        while todo:
            for target in edges[todo.popleft()]:
                if target not in reachable:
                    reachable.add(target)
                    todo.append(target)
        require(reachable == set(range(len(group))), 'unreachable emitted instructions')
        pred = {i: [] for i in reachable}
        for i in reachable:
            for target in edges[i]:
                pred[target].append(i)
        top = (set(range(len(nodes))), set(range(len(locals_))))
        incoming = {i: (set(top[0]), set(top[1])) for i in reachable}
        outgoing = {i: (set(top[0]), set(top[1])) for i in reachable}
        iterations = 0
        changed = True
        while changed:
            changed = False
            iterations += 1
            for i in sorted(reachable):
                facts = []
                if i == 0:
                    facts.append((set(), set()))
                for before in pred[i]:
                    a, b = outgoing[before]
                    # A new iteration must recompute expression temporaries.
                    # Initialized local storage survives the backedge.
                    facts.append((set() if before >= i else a, b))
                regs = set.intersection(*(x[0] for x in facts))
                storage = set.intersection(*(x[1] for x in facts))
                new = (regs | generators[i][0], storage | generators[i][1])
                incoming[i] = (regs, storage)
                if new != outgoing[i]:
                    outgoing[i] = new
                    changed = True
        maximum_iterations = max(maximum_iterations, iterations)
        for pc in reachable:
            require(uses[pc] <= incoming[pc][0] and local_uses[pc] <= incoming[pc][1], 'value or local used before definition')
    require(all_labels == set(range(data['labels'])), 'label table differs')
    return {'nodes': len(nodes), 'steps': len(steps), 'locals': len(locals_), 'cfg_iterations': maximum_iterations}

class ExecutionTrap(Exception):

    def __init__(self, code, at):
        self.code = code
        self.at = at

def execute(data, source, entry='main', args=(), fuel=100000):
    """Acceptance-only replay; production execution uses the generated C."""
    nodes = [data[f'n{i}'] for i in range(data['nodes'])]
    functions = [data[f'f{i}'] for i in range(data['functions'])]
    links = [data[f'a{i}'] for i in range(data['links'])]
    groups = [[data[f's{i}'] for i in range(data['steps']) if data[f's{i}']['function'] == f] for f in range(len(functions))]
    trace = []
    budget = fuel

    def run(function, arguments):
        nonlocal budget
        f = functions[function]
        trace.append(source[f['name']['start']:f['name']['end']].decode('ascii'))
        group = groups[function]
        labels = {s['label']: i for i, s in enumerate(group) if s['op'] == 4}
        values, storage = ({}, {})
        pc = 0
        while pc < len(group):
            s = group[pc]
            op = s['op']
            if op != 4:
                if budget == 0:
                    raise ExecutionTrap('E4004', s['byte_offset'])
                budget -= 1
            if op == 1:
                n = nodes[s['node']]
                kind, ty = (n['kind'], n['type_id'])
                origin = data[f"o{s['node']}"]
                if kind == 1:
                    text = source[n['start']:n['end']].decode('ascii')
                    byte = byte_literal_value(text)
                    value = byte if byte is not None else int(text)
                elif kind == 14:
                    # A slice is (bytes, start, length); a reference is (bytes, index).
                    data_bytes = bytes(byte_string_value(source[n['start']:n['end']].decode('ascii')))
                    value = (data_bytes, 0, len(data_bytes))
                elif kind == 10:
                    data_bytes, at = values[n['left']]
                    value = data_bytes[at]
                elif kind == 15:
                    a = n['arguments']
                    data_bytes, start, length = values[links[a['start']]]
                    rest = [values[x] for x in links[a['start'] + 1:a['start'] + a['count']]]
                    if n['operator'] == 1:
                        value = length
                    elif n['operator'] == 2:
                        if rest[0] >= length:
                            raise ExecutionTrap('E4006', origin)
                        value = (data_bytes, start + rest[0])
                    else:
                        if rest[0] > rest[1] or rest[1] > length:
                            raise ExecutionTrap('E4006', origin)
                        value = (data_bytes, start + rest[0], rest[1] - rest[0])
                elif kind == 2:
                    value = arguments[n['index']]
                elif kind == 5:
                    value = bool(n['index'])
                elif kind == 7:
                    value = storage[n['index']]
                elif kind == 4:
                    a = n['arguments']
                    value = run(n['index'], [values[x] for x in links[a['start']:a['start'] + a['count']]])
                else:
                    left, right, operator = (values[n['left']], values[n['right']], n['operator'])
                    if operator in {4, 5}:
                        if right == 0 or (ty == 1 and left == -2 ** 31 and (right == -1)):
                            raise ExecutionTrap('E4010', origin)
                        quotient = abs(left) // abs(right) * (-1 if (left < 0) != (right < 0) else 1)
                        value = quotient if operator == 4 else left - quotient * right
                    elif operator == 1:
                        value = left + right
                    elif operator == 2:
                        value = left - right
                    elif operator == 3:
                        value = left * right
                    elif operator == 6:
                        value = left == right
                    elif operator == 7:
                        value = left != right
                    elif operator == 8:
                        value = left < right
                    elif operator == 9:
                        value = left <= right
                    elif operator == 10:
                        value = left > right
                    elif operator == 11:
                        value = left >= right
                    elif operator == 12:
                        value = left and right
                    else:
                        value = left or right
                    if ty in INTS:
                        low, high = bounds(ty, data['bits'])
                        if not low <= value <= high:
                            raise ExecutionTrap('E4010', origin)
                values[s['node']] = value
            elif op in {2, 3}:
                value = values[nodes[s['node']]['left']]
                values[s['node']] = value
                if op == 2 and (not value) or (op == 3 and value):
                    pc = labels[s['label']]
                    continue
            elif op == 5:
                return values[s['node']]
            elif op == 6:
                return None
            elif op == 8:
                storage[s['label']] = values[s['node']]
            elif op == 9:
                if not values[s['node']]:
                    pc = labels[s['label']]
                    continue
            elif op == 10:
                pc = labels[s['label']]
                continue
            pc += 1
        raise ValueError('IR execution fell through')
    index = next((i for i, f in enumerate(functions) if source[f['name']['start']:f['name']['end']].decode('ascii') == entry))
    try:
        return ({'status': 'returned', 'value': run(index, args)}, trace)
    except ExecutionTrap as trap:
        if trap.code == 'E4004':
            return ({'status': 'resource', 'code': trap.code}, trace)
        return ({'status': 'trapped', 'code': trap.code, 'byte_offset': trap.at}, trace)


def check_legacy(case, source, output):
    """C155-C158 graduate from an unsupported boundary to fixed IR checks."""
    try:
        value = output['value']
        require(protocol.exact(output, protocol.returned(value)), 'wrong observation protocol')
        require(set(value) == {'data', 'error'}, 'wrong query fields')
        require(protocol.exact(value['error'], {'None': True}) and set(value['data']) == {'Some'},
                'expected a checked program')
        data = value['data']['Some']
        validate(data, source)
        expected = case['expected']
        require([data[f'n{i}']['type_id'] for i in range(data['nodes'])] == expected['types'],
                'chosen types differ')
        for key in ('steps', 'parameters', 'links', 'locals', 'labels'):
            require(data[key] == expected[key], f'{key} table differs')
        names = [source[data[f'f{i}']['name']['start']:data[f'f{i}']['name']['end']].decode('ascii')
                 for i in range(data['functions'])]
        require(names == expected['functions'], 'function table differs')
        for run in expected['runs']:
            actual, _ = execute(data, source, run.get('entry', 'main'), run.get('args', []))
            if 'trap' in run:
                outcome = {'status': 'trapped', 'code': run['trap'], 'byte_offset': run['byte_offset']}
            else:
                outcome = {'status': 'returned', 'value': run['value']}
            require(protocol.exact(actual, outcome), 'fixed IR execution differs')
    except (KeyError, ValueError, TypeError, IndexError, StopIteration) as error:
        raise LexerFailure('outcome_mismatch', f"{case['id']}: {error}") from error
