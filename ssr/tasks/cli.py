# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Portable task context, source-bound rule census and candidate construction."""
from pathlib import Path
import json
from . import chemistry, supplied
from .source import K, sha, canonical, fingerprint, operations, profile, word_table

COMMANDS = {'cache-bound', 'tools', 'context', 'scan', 'construct', 'width', 'loans', 'chemistry-relations', 'inverse-channel',
            'affine-runs', 'survey', 'decisions', 'investigate', 'prove', 'loader-family', 'build-loaders', 'erase-word', 'bilinear-map', 'classical-cut', 'phase-oracle'}
TASKS = ['invsqrt', 'dqi', 'chemistry']


def add_commands(sub):
    cache_bound = sub.add_parser("cache-bound", help="bound literal reloads or rank-one updates to a linear cache")
    cache_bound.add_argument("--reads", required=True, help="JSON with literal capacity/reads or a linear-epochs observation model")
    cache_bound.add_argument("--out", required=True, help="fresh JSON receipt path")
    affine = sub.add_parser('affine-runs', help='reduce X/CX runs and check each full affine transfer map')
    affine.add_argument('--source', required=True)
    affine.add_argument('--out', required=True, help='fresh output directory')
    affine.add_argument('--expected-sha256')
    cut = sub.add_parser('classical-cut', help='compare every output of two classical windows on their declared input domain')
    for flag in ('source', 'child', 'contract', 'out'):
        cut.add_argument('--' + flag, required=True)
    oracle = sub.add_parser('phase-oracle', help='compare exact phase and restoration on every public input')
    for flag in ('source', 'child', 'out'):
        oracle.add_argument('--' + flag, required=True)
    erase = sub.add_parser('erase-word', help='synthesize and prove a known small-word cleanup from its table')
    erase.add_argument('--table', required=True)
    erase.add_argument('--max-ccx', type=int, default=2)
    erase.add_argument('--allow-ccz-repair', action='store_true',
                       help='try one measurement-conditional CCZ before synthesizing a word prefix')
    erase.add_argument('--out', required=True, help='fresh output directory')
    mapping = sub.add_parser('bilinear-map', help='decode a bilinear evaluator and check every measured phase')
    mapping.add_argument('--source', required=True)
    mapping.add_argument('--ports', required=True, help='source-bound window and ordered physical ports')
    mapping.add_argument('--out', required=True, help='fresh JSON receipt path')
    build = sub.add_parser('build-loaders', help='construct a checked bounded-width family from exact rotation words')
    build.add_argument('--words', required=True, help='NPZ containing the assembled integer angle_words matrix')
    build.add_argument('--factorization', required=True, help='matching chemistry submission.npz')
    build.add_argument('--cache-bank', type=lambda mask: int(mask, 0), action='append', default=[],
                       help='search a prefix-closed product cache for this address bit mask (repeatable)')
    build.add_argument('--factor-partitions', type=int, default=0, metavar='N',
                       help='try up to N partitions of the streamed bits to seed disjoint-factor cache searches')
    build.add_argument('--loan-bank-wire', action='store_true',
                       help='try one extra cached product by releasing and rebuilding a live bank leaf')
    build.add_argument('--cache-xor', type=lambda mask: int(mask, 0), action='append', default=[],
                       help='also try complementing this physical address mask during cache synthesis (repeatable)')
    build.add_argument('--cache-cx', type=int, nargs=2, metavar=('CONTROL', 'TARGET'),
                       help='also try one controlled flip of physical address bits after the address translation')
    build.add_argument('--cache-order', type=lambda value: [int(i) for i in value.split(',')],
                       help='also try streamed address bits in this physical priority order (comma-separated permutation)')
    build.add_argument('--cache-nodes', type=int, default=10000,
                       help='maximum search nodes per bank and order per loader')
    build.add_argument('--resident-parities', action='store_true', help='compare direct loaders with checked parity-folded mixed products')
    build.add_argument('--word-bits', type=int, required=True)
    build.add_argument('--batch-size', type=int, required=True, help='number of word registers per loader')
    build.add_argument('--out', required=True, help='fresh output directory')
    build.add_argument('--census-only', action='store_true', help='compute the schedule and resource projection')
    build.add_argument('--skip-lean', action='store_true',
                       help='skip the Lean companion-theorem checks (also SSR_SKIP_LEAN=1; automatic when elan is absent); '
                            'the Python decode of every loader still runs and the receipt records lean: skipped')
    family = sub.add_parser('loader-family', help='rank width-preserving rewrites on every chemistry loader and assemble proven children')
    family.add_argument('--source', required=True, help='directory containing angle_k_N.kmb and submission.npz')
    family.add_argument('--out', required=True, help='fresh evidence and candidate directory')
    family.add_argument('--limit', type=int, default=128, help='maximum substitutions per loader (1..128)')
    family.add_argument('--census-only', action='store_true', help='rank opportunities without emitting a family')
    family.add_argument('--arbitrary-words', action='store_true',
                        help='with --transition-rows, check the address-only XOR contract for all incoming words')
    family.add_argument('--transition-rows', type=int, metavar='ROWS',
                        help='audit the forward and reverse word batches over this many legal addresses')
    family.add_argument('--prefix-anf', type=int, metavar='ROWS', help='resynthesize on promised addresses 0..ROWS-1 (up to 4096)')
    family.add_argument('--output-pivot', action='store_true', help='write the deepest prefix-ANF products directly to arbitrary output bits to reduce workspace')
    workflows = sub.add_parser('investigate', help='run a source-bound decision workflow on a single KMB')
    modes = workflows.add_subparsers(dest='workflow', required=True)
    pressure = modes.add_parser('width', help='can direct recolouring or product loans address every peak?')
    stages = pressure.add_mutually_exclusive_group()
    stages.add_argument('--invoice-only', action='store_true', help='stop at the width invoice, before the loan scan')
    stages.add_argument('--width-invoice', help='resume using result.json from a previous width invoice')
    edits = modes.add_parser('quick', help='can the two quick rules construct a source-bound child?')
    batch = modes.add_parser('zero-batch', help='build a child from charged gates proved individually inert')
    batch.add_argument('--task', required=True, choices=TASKS)
    batch.add_argument('--limit', type=int, default=1024, help='maximum deletions (1..1024), in source order')
    dirty = modes.add_parser('dirty-conjunction', help='collapse and prove the first adjacent four-gate dirty conjunction')
    product = modes.add_parser('product-value', help='build and Lean-check reachable CCX substitutions')
    product.add_argument('--rule', choices=['reversible', 'implied-zero', 'address-affine'], default='reversible')
    product.add_argument('--limit', type=int, default=512)
    cache = modes.add_parser("address-cache", help="retain an address predicate across a later recomputation")
    cache.add_argument("--borrow", action="store_true", help="find repeated products on arbitrary circuits and borrow an idle zero wire")
    cache.add_argument("--qubit-cap", type=int, default=128, help="maximum physical width including one extra qubit")
    cache.add_argument("--limit", type=int, default=128, help="maximum disjoint pairs, 1..128")
    cache.add_argument("--census-only", action="store_true", help="find pairs without constructing a child")
    measured = modes.add_parser("measured-uncompute", help="measure a proved conjunction, repair its phase and clear the private record")
    measured.add_argument("--census-only", action="store_true", help="report eligibility and record availability without constructing a child")
    measured.add_argument("--mode", choices=["pure", "resident-residual", "affine-residual"], default="pure",
                          help="choose a pure target, a single resident residual, or an affine combination of other wires")
    sweep = modes.add_parser("measured-sweep", help="repeat proved erasures and residuals up to a round budget")
    sweep.add_argument("--max-rounds", type=int, default=8, help="stop after this many nonempty certified batches")
    sweep.add_argument("--timeout-batch", type=int, default=16, help="on a proof timeout retry at this smaller batch limit; zero stops with the last certified child")
    sweep.add_argument("--limit", type=int, default=512, help="maximum replacements per batch (1..512)")
    for mode in (measured, sweep):
        mode.add_argument("--max-toggles", type=int, default=4, help="affine-residual CX/X budget per side (1..16)")
    measured.add_argument("--limit", type=int, default=1, help="maximum CCXs to replace (1..512)")
    for mode in (product, dirty, measured, sweep, cache):
        mode.add_argument('--expected-sha256', help='require this exact source')
    proof = sub.add_parser('prove', help='replay a supported construction receipt in Lean')
    for name in ('source', 'child', 'receipt', 'out'):
        proof.add_argument('--' + name, required=True)
    for mode in (pressure, edits, batch, product, dirty, measured, sweep, cache):
        mode.add_argument('--source', required=True, help='single KMB file')
        mode.add_argument('--out', required=True, help='fresh directory for decision and stage receipts')
    edits.add_argument('--task', required=True, choices=TASKS)
    edits.add_argument('--build-first', action='store_true', help='reprove and materialize the first emitted handle')
    c = sub.add_parser('tools', help='discover task tools and their proof/admission boundaries')
    c.add_argument('--task', choices=TASKS)
    c.add_argument('--lean-sources', action='store_true', help='show pinned mathematical references and the hypotheses to check for this task')
    c.add_argument('--check-local-math', action='store_true', help='also replay the bundled mathematical specializations in the pinned Lean toolchain')
    upstream = c.add_mutually_exclusive_group()
    upstream.add_argument('--check-upstream-math', metavar='TAUCETI_CHECKOUT', help='check imported theorem types and axioms in a prepared, pinned Tau Ceti Lake workspace')
    upstream.add_argument('--replay-upstream-math', metavar='TAUCETI_CHECKOUT', help='also replay the selected Tau Ceti and Mathlib modules against their imports with leanchecker')
    c = sub.add_parser('context', help='inspect a source/family and state task-specific requirements')
    c.add_argument('--task', required=True, choices=TASKS)
    c.add_argument('--source', required=True)
    c.add_argument('--words', help='assembled angle_words NPZ; defaults to family submission.npz')
    c.add_argument('--out', required=True)
    c = sub.add_parser('scan', help='source-bound safe-rule census; never admits a task')
    c.add_argument('--task', required=True, choices=TASKS)
    c.add_argument('--source', required=True)
    c.add_argument('--words')
    c.add_argument('--slot', type=int)
    c.add_argument('--rule', choices=['auto', 'quick', 'supplied'], default='auto')
    c.add_argument('--out', required=True, help='fresh output directory')
    c.add_argument('--max-events', type=int, default=64)
    c = sub.add_parser('inverse-channel', help='prove two initialized GF64 inverse leaves with three observable records')
    c.add_argument('--source', required=True)
    c.add_argument('--candidate', required=True)
    c.add_argument('--out', required=True, help='fresh JSON receipt')
    c = sub.add_parser('chemistry-relations', help='exact typed delta-word constraints; no fitting/task admission')
    c.add_argument('--words', required=True, help='NPZ with assembled angle_words')
    c.add_argument('--relations', required=True, help='int/F/B/G target dialects')
    c.add_argument('--word-bits', type=int, default=7)
    c.add_argument('--out', required=True, help='fresh output directory')
    c = sub.add_parser('loans', help='exact single-product idle loans across named peaks; no joint rewrite')
    c.add_argument('--source', required=True)
    c.add_argument('--width-invoice', required=True, help='result.json from width on identical source')
    c.add_argument('--out', required=True, help='fresh output directory')
    c.add_argument('--max-handles', type=int, default=100000)
    c = sub.add_parser('width', help='bounded-memory peak invoice; no semantic retirement proof')
    c.add_argument('--source', required=True)
    c.add_argument('--out', required=True, help='fresh output directory')
    c.add_argument('--chunk-ops', type=int, default=65536)
    c.add_argument('--max-intervals', type=int, default=2000000)
    c = sub.add_parser('survey', help='task-agnostic whole-circuit survey: cost by region, width, compute-once, free wires')
    c.add_argument('--source', required=True, help='KMB file or a directory family of angle_k_*.kmb')
    c.add_argument('--out', required=True, help='fresh output directory')
    c.add_argument('--inputs', default='random:256:0',
                   help='zero[:ROWS] | random:ROWS:SEED | range:REGISTER:LO:HI | npz:PATH (register -> values)')
    c.add_argument('--outcome', default='zero', help="'zero' (every measurement 0) or an integer seed")
    c.add_argument('--regions', type=int, default=16, help='automatic region count (depth-0 cuts)')
    c.add_argument('--regions-file', help='JSON list of [start, stop, name] op ranges')
    c.add_argument('--no-products', action='store_true', help='skip the compute-once census')
    c.add_argument('--no-width', action='store_true', help='skip the width invoice')
    c.add_argument('--rotation-eps', type=float, help='price rotations as Toffoli equivalents at this synthesis error')
    c = sub.add_parser('decisions', help='query exact-decision records (SAT / UNSAT / timeout)')
    c.add_argument('--records', required=True, nargs='+', help='JSONL files of decision records')
    c.add_argument('--status', choices=['SAT', 'UNSAT', 'TIMEOUT', 'UNKNOWN'])
    c.add_argument('--grammar')
    c.add_argument('--problem')
    c.add_argument('--max-budget', type=int)
    c.add_argument('--summary', action='store_true', help='counts per (problem, grammar, status) instead of rows')
    c.add_argument('--out', help='optional fresh JSON file for the answer')
    c = sub.add_parser('construct', help='reprove a handle, emit a deterministic edit and optional child')
    c.add_argument('--source', required=True)
    c.add_argument('--handle', required=True)
    c.add_argument('--words')
    c.add_argument('--out', required=True, help='fresh output directory')
    c.add_argument('--emit-child')


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write('\n')


def seal(value):
    import hashlib
    return hashlib.sha256(canonical({k:v for k,v in value.items() if k != 'id'})).hexdigest()


def tools(task=None):
    common = [
        dict(command='ssr-rat prove --source SOURCE --child CHILD --receipt CONSTRUCTION.json --out FRESH',
             purpose='recheck product-value, shared-fanout, dirty-conjunction or measured-uncompute edits on decoded bytes',
             stage='Lean certificate', requires='pinned Lean, plus LRAT-capable CaDiCaL for product-value'),
        dict(command='ssr-rat investigate address-cache --source SOURCE --out FRESH [--qubit-cap N]',
             purpose='find equal products in a selection-register circuit and use one clean cache qubit',
             stage='construct and prove', requires='Lean plus LRAT-capable CaDiCaL'),
        dict(command='ssr-rat investigate measured-sweep --source SOURCE --out FRESH [--max-rounds N]',
             purpose='chain certified pure, resident and affine erasures until a miss or an explicit round limit',
             stage='construct and prove', requires='Lean plus LRAT-capable CaDiCaL'),
        dict(command='ssr-rat investigate measured-uncompute --source SOURCE --out FRESH [--limit N]',
             purpose='certify a temporary AND and replace its erasure with HMR and a phase repair',
             stage='construct and prove', requires='Lean plus LRAT-capable CaDiCaL'),
        dict(command='ssr-rat investigate product-value --source SOURCE --out FRESH',
             purpose='find reachable CCX replacements, build and certify the child', stage='construct and prove'),
        dict(command='ssr-rat investigate dirty-conjunction --source SOURCE --out FRESH',
             purpose='replace four gates using a restored dirty wire with one CCX', stage='construct and prove'),
        dict(command='ssr-rat context --task TASK --source SOURCE --out CONTEXT.json',
             purpose='source hashes, widths, task objective, dependencies and next commands',
             stage='context', requires='NumPy'),
        dict(command='ssr-rat width --source SOURCE --out FRESH',
             purpose='all binding peaks and scratch lifetimes in a conservative reset model',
             stage='structural census', evidence='not a zero-retirement proof or global width lower bound'),
        dict(command='ssr-rat loans --source SOURCE --width-invoice WIDTH/result.json --out FRESH',
             purpose='identify exact product loans and their phase repayment at binding peaks',
             stage='census only', evidence='individually sound handles; no joint schedule, materialization or task proof'),
        dict(command='ssr-rat scan --task TASK --source SOURCE --rule quick --out FRESH',
             purpose='initialized-zero and exact disjoint-involution rules', stage='census',
             evidence='conservative semantic certificates; task gate separate'),
        dict(command='ssr-rat construct --source SOURCE --handle HANDLE.json --out FRESH --emit-child CHILD.kmb',
             purpose='reprove handle and construct source-bound candidate', stage='construction',
             evidence='rule theorem under stated interface; task gate separate'),
    ]
    common.insert(1, dict(command='ssr-rat survey --source SOURCE --out FRESH [--inputs ...] [--outcome zero|SEED]',
                          purpose='per-region static and replayed Toffolis, width, compute-once and free-wire censuses',
                          stage='whole-circuit survey', evidence='static model and local prescreen; never a task gate'))
    common.insert(0, dict(command='ssr-rat investigate width --source SOURCE --out FRESH',
                          purpose='compare product loan intervals against every binding peak', stage='structural decision',
                          evidence='static model; each loan is individual'))
    common.insert(1, dict(command='ssr-rat investigate quick --task TASK --source SOURCE --out FRESH [--build-first]',
                          purpose='census and optionally reprove and build the first handle', stage='construction',
                          evidence='whole-task admission pending for a child'))
    common.insert(2, dict(command='ssr-rat investigate zero-batch --task TASK --source SOURCE --out FRESH',
                          purpose='remove certified neutral charged gates in source order in one child',
                          stage='construction', evidence='initialized-zero rule witnesses; task admission pending'))
    common.append(dict(command='ssr-rat affine-runs --source CIRCUIT.kmb --out FRESH_DIR',
                       purpose='reduce X and CX operations within affine runs', stage='construction',
                       evidence='exact symbolic transfer map of each run; task admission pending'))
    common.append(dict(command='ssr-rat phase-oracle --source A.kmb --child B.kmb --out FRESH.json',
                       purpose='compare exact accumulated phases and workspace restoration on every public input',
                       stage='equivalence check', evidence='all inputs to measurement-free oracles with clean private wires'))
    common.append(dict(command='ssr-rat classical-cut --source A.kmb --child B.kmb --contract CUT.json --out FRESH.json',
                       purpose='compare reversible classical regions on every assignment to up to 16 input wires',
                       stage='equivalence check', evidence='all physical cut outputs at the declared zero-entry conditions'))
    common.append(dict(command='ssr-rat erase-word --table TABLE.json --out FRESH',
                       purpose='synthesize a small known-word cleanup using quadratic sign repairs',
                       stage='component proof', requires='complete address table for the word and any retained bits'))
    extra = []
    if task in [None, 'dqi']:
        extra.append(dict(command='ssr-rat bilinear-map --source CIRCUIT.kmb --ports PORTS.json --out FRESH.json',
                          purpose='compare exact evaluator XOR maps, private phases and scratch restoration',
                          stage='component proof', requires='source-bound interval with ordered wire groups'))
        extra.append(dict(command='ssr-rat inverse-channel --source OLD.kmb --candidate NEW.kmb --out RECEIPT.json',
                          purpose='prove the six-bit initialized inverse and joint three-record channel; price the replacement',
                          stage='component proof', requires='standalone normalized leaves, zero workspace and fixed physical ports'))
    if task in [None, 'chemistry']:
        extra.append(dict(command='ssr-rat build-loaders --words WORDS.npz --factorization FACTORS.npz --word-bits B --batch-size J --out FRESH',
                          purpose='build exact XOR loaders from a word table under the 128-qubit cap',
                          stage='family construction', evidence='decoded XOR, phase and scratch checks precede the task gate'))
        extra.append(dict(command='ssr-rat loader-family --source DIRECTORY --out FRESH [--prefix-anf ROWS [--output-pivot]] [--census-only]',
                          purpose='find product edits or synthesize legal-address XOR loaders with fewer Toffolis or scratch qubits',
                          stage='family construction', evidence='component checks followed by a separate full task verifier'))
        extra.append(dict(command='ssr-rat chemistry-relations --words TABLE.npz --relations RELATIONS.txt --word-bits 7 --out FRESH',
                          purpose='check exact coded delta constraints with int/F/B/G targets',stage='structural proof',
                          evidence='not numerical validity, a rounding feasibility proof, or compiled cost'))
        extra.append(dict(command='ssr-rat scan --task chemistry --source FAMILY --words ASSEMBLED.npz --rule supplied --out FRESH',
                          purpose='current CCX-to-CX/X identities on both adjacent word endpoints',
                          stage='constructive census', requires='explicit assembled angle_words',
                          evidence='exact endpoint support and all preceding outcome histories; not arbitrary-word oracle'))
    return dict(schema='ssr-task-tools/1', task=task, portable=common+extra,
                native_invsqrt='ssr-rat --run RUN admit --source CHILD --parent PARENT --out RECEIPT (configure external engine/verifier)',
                dqi_chemistry_task_admission='external gate required; component or census result never admits a task',
                no_improvement='A complete local menu closes only its stated rule/context; use a different mechanism or interface.')


def source_files(source, task):
    p = Path(source)
    if p.is_file():
        return [(None, p)]
    if task != 'chemistry' or not p.is_dir():
        raise ValueError('source must be a KMB, or a chemistry family directory')
    files = []
    for f in p.glob('angle_k_*.kmb'):
        try:
            slot = int(f.stem.removeprefix('angle_k_'))
        except ValueError:
            continue
        files.append((slot, f))
    files.sort()
    if not files or [s for s,_ in files] != list(range(len(files))):
        raise ValueError('chemistry family must have contiguous angle_k_0..K-1.kmb files')
    return files


def context(args):
    files = source_files(args.source, args.task)
    profiles = [dict(slot=slot, **profile(p)) for slot,p in files]
    result = dict(schema='ssr-task-context/1', task=args.task, sources=profiles,
                  backend_sha256=fingerprint(), task_admission='NOT_RUN', tools=tools(args.task))
    formulas = dict(invsqrt='Q * expected charged cost including rotation synthesis',
                    dqi='repetition_factor * Q^2 * mean_Toffolis',
                    chemistry='lambda_eff * full_model_Q * full_model_Toffolis')
    result['objective'] = formulas[args.task]
    if args.task == 'dqi':
        q = profiles[0]['num_qubits']
        result['width_trade'] = [
            dict(target_Q=n, maximum_Toffoli_factor_at_fixed_failure_factor=(q/n)**2,
                 portfolio_score_factor_at_fixed_T_and_failure=(q/n)**(2/3))
            for n in sorted({q-1, q-2, max(1,q-12)}, reverse=True) if 0 < n < q]
        result['next_question'] = 'Identify values present at every binding peak; price retirement/rebuild before assuming a narrower header is safe.'
    if args.task == 'chemistry':
        path = Path(args.words) if args.words else Path(args.source)/'submission.npz'
        words, binding = word_table(path)
        result['words'] = binding
        result['support'] = 'both actual previous/current assembled word batches and coherent span; not arbitrary incoming words'
        result['full_model_cost'] = None
        result['next_question'] = 'Bind assembled words and source bytes; inspect supplied functions before changing intermediates or table.'
    return result


def handle(rule, source, bound_sha=None, **fields):
    value = dict(schema='ssr-rule-handle/1', rule=rule, source_sha256=bound_sha or sha(source),
                 source=str(Path(source).resolve()), backend_sha256=fingerprint(), **fields)
    value['id'] = seal(value)
    return value


def quick(source, max_events):
    from ssr.rules import zero_control_cx, disjoint_involutions
    bound = sha(source)
    z = zero_control_cx.scan_charged(Path(source), max_events)
    pairs = disjoint_involutions.scan(Path(source))
    if z['source_sha256'] != bound or pairs['source_sha256'] != bound or sha(source) != bound:
        raise ValueError('source changed during census')
    hs = []
    for e in z['events']:
        if e['kind'] in ['CCX','CCZ','CSWAP']:
            hs.append(handle('initialized-zero', source, bound_sha=bound, event=e,
                             assumptions='unnamed quantum workspace initially zero; named input registers arbitrary'))
    for kind, e in pairs['first'].items():
        if kind in ['CCX','CCZ','CSWAP']:
            hs.append(handle('disjoint-involution', source, bound_sha=bound, event=e,
                             assumptions='exact unconditional pair across a disjoint unchanged corridor'))
    return dict(zero=z, pairs=pairs, handles=hs)


def supplied_scan(source, words_path, slot):
    source = Path(source)
    words, binding = word_table(words_path)
    source_sha = sha(source)
    k = K.read(str(source))
    try:
        if len(k.op_types) > 100000:
            raise ValueError('supplied-context frontend supports at most100000 source operations')
        registers = {n:[q for isq,q,_ in ms if isq] for n,ms in k.registers}
        if any(not isq for n,ms in k.registers for isq,q,_ in ms):
            raise ValueError('chemistry public registers must be quantum')
        rows = list(operations(k))
        parent = chemistry.create(registers, k.num_qubits, words, slot)
        model = chemistry.create(registers, k.num_qubits, words, slot)
        expected = chemistry.swapped(parent, registers)
        for at,row in enumerate(rows):
            parent.step(row, at, search=False)
        if parent.values != expected:
            raise ValueError('parent does not implement the declared assembled-word endpoint map')
        result = model.scan(rows)
        hs = []
        if result['status'] == 'SUPPLIED_FUNCTION_EDIT':
            hs.append(handle('chem-current-parity', source, bound_sha=source_sha, slot=slot, word_file=binding,
                             context=model.contract, candidate=result['candidate'],
                             assumptions='actual adjacent word endpoints, zero workspace; unchanged prior phase and measurement history'))
        result.update(source_sha256=source_sha, words=binding, slot=slot, handles=hs,
                      parent_value_map='exact both endpoints', task_admission='NOT_RUN',
                      num_qubits=k.num_qubits, num_bits=k.num_bits)
    finally:
        k.raw._mmap.close()
    if sha(source) != source_sha:
        raise ValueError('source changed during supplied-context proof')
    return result


def scan(args):
    if not 1 <= args.max_events <= 1024:
        raise ValueError('max-events must be1..1024')
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    files = source_files(args.source, args.task)
    reports, hs = [], []
    use_supplied = args.rule == 'supplied' or (args.rule == 'auto' and args.task == 'chemistry')
    words = Path(args.words) if args.words else Path(args.source)/'submission.npz'
    if use_supplied and args.task != 'chemistry':
        raise ValueError('supplied word context requires task chemistry')
    for source_slot,p in files:
        slot = source_slot if source_slot is not None else args.slot
        prefix = 'source' if slot is None else 'slot-'+str(slot)
        try:
            if use_supplied:
                if slot is None:
                    raise ValueError('single chemistry KMB needs --slot')
                r = supplied_scan(p, words, slot)
            else:
                r = quick(p, args.max_events)
            write(out/(prefix+'.json'), r)
            for h in r['handles']:
                write(out/('handle-'+str(len(hs))+'.json'), h)
                hs.append(h)
            reports.append(dict(slot=slot, source=str(p.resolve()), sha256=sha(p),
                                status=r.get('status', 'CENSUS_COMPLETE'), handles=len(r['handles'])))
        except supplied.Unsupported as e:
            r = e.report
            write(out/(prefix+'.json'), r)
            reports.append(dict(slot=slot, source=str(p.resolve()), sha256=sha(p),
                                status='UNSUPPORTED_CONTEXT', reason=r['reason']))
    result = dict(schema='ssr-task-scan/1', task=args.task, sources=reports, handles=len(hs),
                  backend_sha256=fingerprint(), task_admission='NOT_RUN', candidate_is_task_gain=False)
    write(out/'result.json', result)
    return result


def construct(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    source = Path(args.source)
    h = json.loads(Path(args.handle).read_text())
    if h.get('id') != seal(h) or h['source_sha256'] != sha(source):
        raise ValueError('stale or altered source handle')
    if h['backend_sha256'] != fingerprint():
        raise ValueError('backend changed; recensus before construction')
    if h['rule'] == 'chem-current-parity':
        if not args.words or sha(args.words) != h['word_file']['sha256']:
            raise ValueError('word-file binding changed')
        words, binding = word_table(args.words)
        k = K.read(str(source))
        try:
            regs = {n:[q for isq,q,_ in ms if isq] for n,ms in k.registers}
            m = chemistry.create(regs, k.num_qubits, words, h['slot'])
            at = h['candidate']['at']
            rows = list(operations(k, stop=at+1))
            for j,row in enumerate(rows[:-1]):
                m.step(row,j,search=False)
            m.validate(rows[-1],h['candidate'])
            def text(r):
                return r['name']+' '+ ' '.join('q'+str(q) for q in r['q'])
            rhs = '; '.join(text(r) for r in h['candidate']['replacement'])
            script = 'replace '+str(at)+':'+str(at+1)+' => '+rhs+'\n' if rhs else 'delete '+str(at)+':'+str(at+1)+'\n'
        finally:
            k.raw._mmap.close()
    else:
        r = quick(source, 1024)
        # A saved handle has JSON arrays even when its native gate signature was a tuple.
        event = canonical(h['event'])
        if not any(x['rule'] == h['rule'] and canonical(x['event']) == event for x in r['handles']):
            raise ValueError('rule obligation is not reproduced by this source')
        if h['rule'] == 'initialized-zero':
            ops = [h['event']['op']]
        else:
            ops = [h['event']['first'],h['event']['second']]
        script = ''.join('delete '+str(i)+':'+str(i+1)+'\n' for i in sorted(ops))
    (out/'edit.qed').write_text(script)
    result = dict(schema='ssr-rule-construction/1', source_sha256=h['source_sha256'],
                  rule=h['rule'], handle_id=h['id'], obligations='reproved',
                  edit_script=script, edit_script_sha256=sha(out/'edit.qed'),
                  backend_sha256=fingerprint(), task_admission='PENDING',
                  evidence='exact rule theorem under declared source/context assumptions',
                  quantum_header_delta=0, classical_header_delta=0)
    if args.emit_child:
        from ssr.components.materialize import materialize
        result['materialization'] = materialize(source, script, args.emit_child)
    if sha(source) != h['source_sha256']:
        raise ValueError('source changed during construction')
    write(out/'proof.json', result)
    return result


def width(args):
    import numpy as np
    from .liveness import invoice
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    try:
        result = invoice(args.source, args.chunk_ops, args.max_intervals)
        result['register_count'] = len(result.pop('registers'))
        rows = result.pop('intervals')
        table = np.asarray([[q,s,e,int(kind == 'reset')] for q,s,e,kind in rows], dtype=np.int64).reshape(-1,4)
        peaks = np.asarray(result.pop('peak_segments'), dtype=np.int64).reshape(-1,2)
        runs = np.asarray(result.pop('peak_runs'), dtype=np.int64).reshape(-1,2)
        np.savez_compressed(out/'intervals.npz', intervals=table, peak_segments=peaks, peak_runs=runs)
        result.update(schema='ssr-width-invoice/1', backend_sha256=fingerprint(),
                      interval_count=len(table), peak_segment_count=len(peaks), peak_run_count=len(runs),
                      first_peak_runs=runs[:16].tolist(), artifact='intervals.npz',
                      artifact_sha256=sha(out/'intervals.npz'),
                      interval_columns=['wire','start_inclusive','end_inclusive','ends_with_unconditional_reset'],
                      peak_columns=['start_inclusive','stop_exclusive'], task_admission='NOT_RUN',
                      next_question='Inspect a binding peak, prove a value may retire, price recreation at every peak.')
        write(out/'result.json', result)
        return result
    except Exception as exc:
        write(out/'failure.json', dict(status='error', error=str(exc), task_admission='NOT_RUN'))
        raise


def loans(args):
    from .park import census
    import numpy as np
    report=Path(args.width_invoice)
    data=json.loads(report.read_text())
    if data.get('schema')!='ssr-width-invoice/1' or data['source_sha256']!=sha(args.source):
        raise ValueError('width invoice source/schema mismatch')
    artifact=report.parent/'intervals.npz'
    if sha(artifact)!=data['artifact_sha256']:
        raise ValueError('width artifact digest mismatch')
    out=Path(args.out);out.mkdir(parents=True,exist_ok=False)
    try:
        with np.load(artifact,allow_pickle=False) as z:
            peaks=z['peak_runs'].copy()
        result=census(args.source,peaks,args.max_handles)
        handles=result.pop('handles')
        write(out/'handles.json',dict(schema='ssr-product-loan-handles/1',source_sha256=result['source_sha256'],handles=handles))
        result.update(handle_count=len(handles),width_invoice_sha256=sha(report),
                      handles_sha256=sha(out/'handles.json'),backend_sha256=fingerprint())
        write(out/'result.json',result)
        return result
    except Exception as exc:
        write(out/'failure.json',dict(status='error',error=str(exc),task_admission='NOT_RUN'))
        raise


def chemistry_relations(args):
    from . import relations
    out=Path(args.out);out.mkdir(parents=True,exist_ok=False)
    try:
        words,binding=word_table(args.words)
        bound=sha(args.relations)
        text=Path(args.relations).read_text()
        rules=relations.parse(text,bits=args.word_bits,columns=words.shape[1])
        result=relations.check(words,rules,bits=args.word_bits)
        if sha(args.relations)!=bound or sha(args.words)!=binding['sha256']:
            raise ValueError('constraint inputs changed during check')
        result.update(words=binding,relations_sha256=bound,backend_sha256=fingerprint())
        write(out/'result.json',result)
        return result
    except Exception as exc:
        write(out/'failure.json',dict(status='error',error=str(exc),task_admission='NOT_RUN'))
        raise


def survey_inputs(text):
    if text == 'zero' or text.startswith('zero:'):
        return ('zero', int(text.split(':')[1]) if ':' in text else 1)
    if text.startswith('random:'):
        _, rows, seed = text.split(':')
        return ('random', int(rows), int(seed))
    if text.startswith('range:'):
        _, reg, lo, hi = text.split(':')
        return ('range', reg, int(lo), int(hi))
    if text.startswith('npz:'):
        import numpy as np
        with np.load(text[4:], allow_pickle=False) as z:
            return ('arrays', {k: z[k] for k in z.files})
    raise ValueError('inputs must be zero[:ROWS], random:ROWS:SEED, range:REG:LO:HI or npz:PATH')


def survey(args):
    from ssr.survey import engine, survey as driver
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    try:
        regions = json.loads(Path(args.regions_file).read_text()) if args.regions_file else None
        outcome = 'zero' if args.outcome == 'zero' else int(args.outcome)
        result = driver.survey(args.source, regions=regions, region_count=args.regions, inputs=survey_inputs(args.inputs),
                               outcome=outcome, products=not args.no_products, width=not args.no_width,
                               rotation_eps=args.rotation_eps)
        result['backend_sha256'] = fingerprint()
        result['backend_sha256'].update({module.__name__: sha(module.__file__) for module in (engine, driver)})
        if args.inputs.startswith('npz:'):
            result['inputs_sha256'] = sha(args.inputs[4:])
        write(out/'survey.json', result)
        text = driver.summary(result)
        with (out/'summary.txt').open('x') as f:
            f.write(text + '\n')
        return dict(schema=result['schema'], out=str(out), summary=text.splitlines()[:40])
    except Exception as exc:
        write(out/'failure.json', dict(status='error', error=str(exc), task_admission='NOT_RUN'))
        raise


def decisions(args):
    from ssr.core import decisions as D
    rows = D.load(args.records)
    picked = D.query(rows, status=args.status, grammar=args.grammar, problem=args.problem, max_budget=args.max_budget)
    result = dict(schema='ssr-decision-query/1', records=len(rows), matched=len(picked))
    if args.summary:
        result['summary'] = D.summary(picked)
    else:
        result['rows'] = [r.to_dict() for r in picked]
    if args.out:
        write(args.out, result)
    return result


def dispatch(args):
    if args.command == "cache-bound":
        from ssr.workbench.cache_bound import run
        return run(args)
    if args.command == "affine-runs":
        from .affine_runs import run
        return run(args)
    if args.command == 'erase-word':
        from ssr.workbench.erase_word import run
        return run(args)
    if args.command == 'phase-oracle':
        from ssr.proofs.phase_oracle import run
        return run(args)
    if args.command == 'classical-cut':
        from ssr.proofs.classical_cut import run
        return run(args)
    if args.command == 'bilinear-map':
        from ssr.proofs.bilinear import run
        return run(args)
    if args.command == 'build-loaders':
        from ssr.workbench.word_loaders import run
        return run(args)
    if args.command == 'loader-family':
        from ssr.workbench.loader_family import run
        return run(args)
    if args.command == 'prove':
        from ssr.proofs.runner import certify
        return certify(args.source, args.child, args.receipt, args.out)
    if args.command == 'investigate':
        from ssr.workbench.investigate import run
        return run(args)
    if args.command == 'survey':
        return survey(args)
    if args.command == 'decisions':
        return decisions(args)
    if args.command == 'inverse-channel':
        from .inverse_channel import compare
        result = compare(args.source, args.candidate)
        write(args.out, result)
        return result
    if args.command == 'chemistry-relations':
        return chemistry_relations(args)
    if args.command == 'loans':
        return loans(args)
    if args.command == 'width':
        return width(args)
    if args.command == 'tools':
        check_local = getattr(args, 'check_local_math', False)
        upstream = getattr(args, 'check_upstream_math', None)
        replay = getattr(args, 'replay_upstream_math', None)
        if getattr(args, 'lean_sources', False) or check_local or upstream or replay:
            from ssr.proofs.literature import sources
            return sources(args.task, check_local=check_local, upstream_checkout=upstream or replay,
                           replay_modules=bool(replay))
        return tools(args.task)
    if args.command == 'context':
        result = context(args)
        write(args.out, result)
        return result
    if args.command == 'scan':
        return scan(args)
    return construct(args)
