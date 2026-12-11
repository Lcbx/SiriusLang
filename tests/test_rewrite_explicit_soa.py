#!/usr/bin/env python3
"""Explicit SoA identity, scalar column reads, row operations and native policies."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS
from test_support import run_command
from soa_scalar_reference import scalar_reference
from test_rewrite_array_layout import POLICIES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans

PROGRAM = '''enum Tag
	First
	Second
rec Particle(mass: i64, valid: bool, tag: Tag)
rec Holder(items: SoA[Particle])
def sum_mass(particles: SoA[Particle]) -> i64
	var total = 0
	for i in 0..len(particles)
		total += particles.mass[!i]
	return total
def sum_rows(particles: SoA[Particle]) -> i64
	var total = 0
	for i in 0..len(particles)
		total += particles[!i].mass
	return total
def make() -> SoA[Particle]
	return SoA[Particle]().append(Particle(7, true, Tag.First()))
def main() -> i64
	var p = make()
	for i in 0..66
		p = p.append(Particle(i, false, Tag.Second()))
	let saved = p
	let a = [Particle(5, true, Tag.First()), Particle(10, false, Tag.Second())]
	print(a[!0].mass)
	print(sum_mass(p))
	print(sum_rows(p))
	print(p.valid[!-1])
	print(Tag.index(p.tag[!-1]))
	print(Holder(p).items.mass[!-1])
	print(make().mass[!0])
	print((p[?0] or Particle(0, false, Tag.Second())).mass)
	p[!0] = Particle(99, false, Tag.Second())
	print(sum_mass(p))
	print(sum_mass(saved))
	print(sum_mass(SoA[Particle]()))
	let wrap = SoA[Particle]().append(Particle(9223372036854775807, true, Tag.First())).append(Particle(2, true, Tag.First()))
	print(sum_mass(wrap))
	return 0
'''
EXPECTED = b'5\n2152\n2152\nfalse\n1\n65\n7\n7\n2244\n2152\n0\n-9223372036854775807\n'


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    driver = cache.rewrite_driver('explicit-soa-ir', DRIVERS / 'explicit_soa_ir.sirius', extra_modules=MODULES)
    result = run_command([str(driver)], capture_output=True, timeout=30)
    assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), result
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'explicit.sirius', root / 'explicit.c'
        binary = executable_path(root / 'explicit')
        source.write_text(PROGRAM, encoding='utf-8')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], capture_output=True, check=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        def execute(text, flags, audit=False, expected=EXPECTED):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1') if audit else os.environ
            result = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
                0, expected, b'Sirius ARC audit: clean exit\n' if audit else b''), result
        soa = ()  # Explicit SoA uses the ordinary array ABI.
        for policy in POLICIES:
            text = emit(*policy)
            assert 'soa_make_R' not in text and 's_array_make(' in text
            assert all(name not in text for name in ('soa_read_R', 'soa_set_R', 'soa_append_R', '_explicit('))
            assert 's_array_make_soa(' not in text
            assert 'array_column_' not in text and 's_array_i64_read_cell(' in text
            _, n = scalar_reference(text)
            assert n == (0 if any(p in policy for p in ('--conservative-ownership', '--scope-drops')) else 1), (policy, n)
            execute(text, soa)
            execute(text, soa + ('-DSIRIUS_SOA_SCALAR_REFERENCE',))
            execute(text, soa + ('-DSIRIUS_ARC_AUDIT',), audit=True)
        ref = emit('--slot-audit')
        reuse = emit('--reuse-slots')
        assert check_slots(ref, reuse)['excluded_soa_kernels'] == 1
        assert check_loans(reuse, emit('--loan-audit', '--reuse-slots'))['excluded_soa_kernels'] == 1
        # Inferred results and concrete generic specializations cross module boundaries.
        (root / 'Rows.sirius').write_text('export rec Row(mass: i64, valid: bool)\n'
            'export def first(p: SoA[Row])\n\treturn p.mass[!0]\n'
            'export def pick(p)\n\treturn p.mass[!0]\n', encoding='utf-8')
        (root / 'Main.sirius').write_text('import Rows alias R\n'
            'def main() -> i64\n\tlet a = SoA[R.Row]().append(R.Row(9, true))\n'
            '\tprint(R.first(a))\n\tprint(R.pick(a))\n\treturn 0\n', encoding='utf-8')
        run_command([str(compiler), '--compile-modules', str(root), 'Main', str(generated)], capture_output=True, check=True, timeout=120)
        execute(generated.read_text(), soa + ('-DSIRIUS_ARC_AUDIT',), audit=True, expected=b'9\n9\n')
        prefix = 'rec Row(mass: i64, flag: bool)\nrec Empty()\n'
        for invalid in (
            'let p = SoA[i64]()', 'let p = SoA[Empty]()',
            'let p: SoA[Row] = Array[Row]()', 'let p: Array[Row] = SoA[Row]()',
            'let p: SoA[Row] = [Row(1, true)]',
            'let p = SoA[Row]()\n\tlet x: Array[bool] = p.mass',
            'let p = SoA[Row]()\n\tlet x = p.missing',
            'var p = SoA[Row]()\n\tp.mass = [true]',
            'let p = SoA[Row]()\n\tlet x = p.mass[!true]',
            'let p = SoA[Row]()\n\tlet x = p.missing[!0]',
            'let p = SoA[Row]()\n\tp.mass[!0] = 9',
            'var p = SoA[Row]()\n\tp.mass[!true] = 9',
            'var p = SoA[Row]()\n\tp.mass[!0] = true',
            'var p = SoA[Row]()\n\tp.missing[!0] = 9',
            'var p = Array[Row]()\n\tp.mass[!0] = 9',
            'let p = Array[Row]()\n\tlet x = p.mass[!0]',
        ):
            source.write_text(prefix + 'def main() -> i64\n\t' + invalid + '\n\treturn 0\n', encoding='utf-8')
            result = run_command([str(compiler), str(source), str(generated)], capture_output=True, timeout=30)
            assert result.returncode != 0, invalid
        source.write_text(prefix + 'def main() -> i64\n\tlet p = SoA[Row]()\n\treturn p.mass[!0]\n', encoding='utf-8')
        generated.write_text(emit(), encoding='utf-8')
        compile_c(cc, generated, binary, cache.runtime(soa), extra_flags=soa)
        result = run_command([str(binary)], capture_output=True, timeout=30)
        assert result.returncode != 0
    print('PASS explicit SoA identity, typed column reads, mixed layouts, kernels, row snapshots and invalid programs')


if __name__ == '__main__':
    main()
