"""Select explicit MIR reference branches for independent native audit tools."""
import re

from benchmark_rewrite_frames import FUNCTION, MAIN

# Kernel bodies have no MIR labels or physical slots. These tools verify only
# the emitted reference. SoA reduction uses it for ARC builds; array fusion
# independently registers its actual native roots in ARC builds.
# Reject format drift instead of silently ignoring arbitrary native code.
MARKER = re.compile(r"^/\* S_SOA_SUM_KERNEL \*/$", re.M)
COLUMN_MARKER = re.compile(r"^/\* S_COLUMN_REGION_KERNEL \*/$", re.M)
FUSION_MARKER = re.compile(r"^/\* S_ARRAY_FUSION_KERNEL \*/$", re.M)
SUM_KERNEL = re.compile(
    r'^#if !defined\(SIRIUS_ARC_AUDIT\) && !defined\(SIRIUS_SOA_SCALAR_REFERENCE\)\n'
    r'/\* S_SOA_SUM_KERNEL \*/\n'
    r'(?:S_SoaColumn column = s_array_soa_field\(p0, \d+, sizeof\(uint64_t\)\);\n'
    r'uint64_t total = 0;\n'
    r'for \(size_t i = 0; i < column.length; \+\+i\) \{ uint64_t value; memcpy\(&value, column.data \+ i \* sizeof\(value\), sizeof\(value\)\); total \+= value; \}\n'
    r'|const S_Array_i64 \*column = p0\.f\d+;\n'
    r'uint64_t total = 0;\n'
    r'for \(size_t i = 0; i < column->length; \+\+i\) total \+= \(uint64_t\)column->data\[i\];\n)'
    r'return total;\n#else\n')


# Constrain the new envelope to the generated expression grammar, not arbitrary
# native statements. This is format validation, not a proof of the kernel DAG.
_CELL_EXPR = (r'(?:p\d+|UINT64_C\(\d+\)|UINT64_C\(0\) - (?:UINT64_C\(\d+\)|k\d+)'
              r'|k\d+ [+*\-] k\d+)')
_SHAPE = r'(?:p\d+->length|n\d+|s_array_i64_broadcast_length\(n\d+, n\d+\))'
_LOAD = r'\(uint64_t\)(?:p|in)\d+->data\[(?:i|n\d+ == 1 \? 0 : i)\]'
_LOOP = (r'for \(size_t i = 0; i < n\d+; \+\+i\) \{\n'
         r'(?:uint64_t k\d+ = (?:' + _CELL_EXPR + '|' + _LOAD + r');\n)+'
         r'out->data\[i\] = signed_value\(k\d+\);\n\}\n')
_ROOT = r'\{&(?:out|p\d+), 1, sizeof\((?:out|p\d+)\), scan_item_\d+\}'
FUSION_KERNEL = re.compile(
    r'^#if !defined\(SIRIUS_ARRAY_UNFUSED_REFERENCE\)\n'
    r'/\* S_ARRAY_FUSION_KERNEL \*/\n'
    r'S_Array_i64 \*out = NULL;\n'
    r'#ifdef SIRIUS_ARC_AUDIT\nS_ArcAuditFrame kernel_frame;\n'
    r'const S_ArcAuditRootRange kernel_roots\[\] = \{' + _ROOT + r'(?:, ' + _ROOT + r')*\};\n'
    r'if \(s_arc_audit_roots_enabled\(\)\) \{ s_arc_audit_frame_enter\(&kernel_frame, kernel_roots, \d+\); s_arc_audit_check_frames\(\); \}\n#endif\n'
    r'(?:(?:size_t n\d+ = ' + _SHAPE + r'|uint64_t k\d+ = ' + _CELL_EXPR + r');\n)+'
    r'(?:const S_Array_i64 \*in\d+ = p\d+;\n)*'
    r'(?:#ifndef SIRIUS_ARRAY_FRESH_RESULT\n'
    r'(?:if \(!out && n\d+ == n\d+ && p\d+->refcount == 1(?: && p\d+ != p\d+)*\) \{ out = p\d+; p\d+ = NULL; \}\n)+'
    r'#endif\n)?'
    r'(?:out = s_array_i64_make\(n\d+, NULL\);\n|if \(!out\) out = s_array_i64_make\(n\d+, NULL\);\n'
    r'#ifdef SIRIUS_ARC_AUDIT\nif \(s_arc_audit_roots_enabled\(\)\) s_arc_audit_check_frames\(\);\n#endif\n)'
    r'(?:' + _LOOP + r'|if \(n\d+ == n\d+(?: && n\d+ == n\d+)+\) \{\n'
    + _LOOP + r'\} else \{\n' + _LOOP + r'\}\n)'
    r'(?:(?:s_array_i64_release\(p\d+\);\np\d+ = NULL;|\(void\)p\d+;)\n)*'
    r'#ifdef SIRIUS_ARC_AUDIT\n'
    r'if \(s_arc_audit_roots_enabled\(\)\) \{ s_arc_audit_check_frames\(\); s_arc_audit_frame_leave\(&kernel_frame\); \}\n'
    r'#endif\nreturn out;\n#else\n')


# Same verified reference envelope, with opaque generic array handles and
# typed double cells, with an optional guarded ownership transfer.
_FLOAT_EXPR = (r'(?:p\d+|s_f64_from_bits\((?:UINT64_C\(\d+\)|UINT64_C\(0\) - UINT64_C\(\d+\))\)'
               r'|-k\d+|k\d+ [+*\-] k\d+|fma\(k\d+, k\d+, k\d+\))')
_FLOAT_DIM = r'(?:n\d+|1)'
_FLOAT_PAIR = r's_array_i64_broadcast_length\(' + _FLOAT_DIM + r', ' + _FLOAT_DIM + r'\)'
_FLOAT_SHAPE = (r'(?:s_array_length\(p\d+\)|n\d+|' + _FLOAT_PAIR
                + r'|s_array_i64_broadcast_length\(' + _FLOAT_PAIR + r', ' + _FLOAT_DIM + r'\))')
_FLOAT_LOAD = r'in\d+\[(?:i|n\d+ == 1 \? 0 : i)\]'
_FLOAT_LOOP = (r'for \(size_t i = 0; i < n\d+; \+\+i\) \{\n'
               r'(?:double k\d+ = (?:' + _FLOAT_EXPR + '|' + _FLOAT_LOAD + r');\n)+'
               r'cells\[i\] = k\d+;\n\}\n')
FLOAT_FUSION_KERNEL = re.compile(
    r'^#if !defined\(SIRIUS_ARRAY_UNFUSED_REFERENCE\)\n'
    r'/\* S_ARRAY_FUSION_KERNEL \*/\n'
    r'S_Array \*out = NULL;\n'
    r'#ifdef SIRIUS_ARC_AUDIT\nS_ArcAuditFrame kernel_frame;\n'
    r'const S_ArcAuditRootRange kernel_roots\[\] = \{' + _ROOT + r'(?:, ' + _ROOT + r')*\};\n'
    r'if \(s_arc_audit_roots_enabled\(\)\) \{ s_arc_audit_frame_enter\(&kernel_frame, kernel_roots, \d+\); s_arc_audit_check_frames\(\); \}\n#endif\n'
    r'(?:(?:size_t n\d+ = ' + _FLOAT_SHAPE + r'|double k\d+ = ' + _FLOAT_EXPR + r');\n)+'
    r'(?:const double \*in\d+ = s_array_f64_data\(p\d+\);\n)+'
    r'(?:#ifndef SIRIUS_ARRAY_FRESH_RESULT\n'
    r'(?:if \(!out && n\d+ == n\d+ && s_array_is_unique\(p\d+\)(?: && p\d+ != p\d+)*\) \{ out = p\d+; p\d+ = NULL; \}\n)+'
    r'#endif\n)?'
    r'double \*cells;\n(?:out = s_array_f64_make\(n\d+, &cells\);\n|if \(out\) cells = s_array_f64_unique_data\(out\);\nelse out = s_array_f64_make\(n\d+, &cells\);\n)'
    r'#ifdef SIRIUS_ARC_AUDIT\nif \(s_arc_audit_roots_enabled\(\)\) s_arc_audit_check_frames\(\);\n#endif\n'
    r'(?:' + _FLOAT_LOOP + r'|if \(n\d+ == n\d+(?: && n\d+ == n\d+)+\) \{\n'
    + _FLOAT_LOOP + r'\} else \{\n' + _FLOAT_LOOP + r'\}\n)'
    r'(?:(?:s_array_release\(p\d+\);\np\d+ = NULL;|\(void\)p\d+;)\n)*'
    r'#ifdef SIRIUS_ARC_AUDIT\n'
    r'if \(s_arc_audit_roots_enabled\(\)\) \{ s_arc_audit_check_frames\(\); s_arc_audit_frame_leave\(&kernel_frame\); \}\n'
    r'#endif\nreturn out;\n#else\n')


# Historical wrapper envelope: retained only to compare preceding compiler
# output in benchmark and audit tooling. Current emission has no column kernel.
_COLUMN_ARG = r'(?:p\d+|taken\d+|s_array_i64_retain\(p\d+\))'
COLUMN_KERNEL = re.compile(
    r'^#if !defined\(SIRIUS_ARRAY_UNFUSED_REFERENCE\) && !defined\(SIRIUS_COLUMN_RETAIN_REFERENCE\)\n'
    r'/\* S_COLUMN_REGION_KERNEL \*/\n'
    r'#ifdef SIRIUS_ARC_AUDIT\nS_ArcAuditFrame kernel_frame;\n'
    r'const S_ArcAuditRootRange kernel_roots\[\] = \{' + _ROOT + r'(?:, ' + _ROOT + r')*\};\n'
    r'if \(s_arc_audit_roots_enabled\(\)\) \{ s_arc_audit_frame_enter\(&kernel_frame, kernel_roots, \d+\); s_arc_audit_check_frames\(\); \}\n#endif\n'
    r'(?=(?:size_t expected = p0\.f\d+->length;\n)?S_Array_i64 \*column = p0\.(?P<field>f\d+);)'
    r'(?P<extent>size_t expected = p0\.(?P=field)->length;\n)?'
    r'S_Array_i64 \*column = p0\.(?P=field); p0\.(?P=field) = NULL;\n'
    r'(?:S_Array_i64 \*taken\d+ = p\d+; p\d+ = NULL;\n)*'
    r'S_Array_i64 \*updated = f\d+\((?:' + _COLUMN_ARG + r', )*column(?:, ' + _COLUMN_ARG + r')*\);\n'
    r'(?(extent)if \(updated->length != expected\) s_panic\("SoA column length mismatch"\);\n)'
    r'p0\.(?P=field) = updated;\n'
    r'(?:s_array_i64_release\(p\d+\);\np\d+ = NULL;\n)*'
    r'#ifdef SIRIUS_ARC_AUDIT\n'
    r'if \(s_arc_audit_roots_enabled\(\)\) \{ s_arc_audit_check_frames\(\); s_arc_audit_frame_leave\(&kernel_frame\); \}\n'
    r'#endif\nreturn p0;\n#else\n')


def exclusion_counts(code):
    return {'excluded_soa_kernels': len(MARKER.findall(code)),
            'excluded_fused_kernels': len(FUSION_MARKER.findall(code)),
            'excluded_column_kernels': len(COLUMN_MARKER.findall(code))}


def has_kernel(code):
    return MARKER.search(code) or FUSION_MARKER.search(code) or COLUMN_MARKER.search(code)


def scalar_reference(code):
    if not has_kernel(code):
        return code, 0
    matches = list(FUNCTION.finditer(code))
    main = MAIN.search(code)
    if not matches or not main:
        raise ValueError('kernel outside generated functions')
    count = 0
    for i in range(len(matches) - 1, -1, -1):
        start = matches[i].end()
        end = matches[i + 1].start() if i + 1 < len(matches) else main.start()
        body = code[start:end]
        if not has_kernel(body):
            continue
        header = SUM_KERNEL.match(body) or FUSION_KERNEL.match(body) or FLOAT_FUSION_KERNEL.match(body) or COLUMN_KERNEL.match(body)
        if not header or not body.endswith('#endif\n}\n') or sum(exclusion_counts(body).values()) != 1:
            raise ValueError('unrecognized native kernel envelope')
        code = code[:start] + body[header.end():-len('#endif\n}\n')] + '}\n' + code[end:]
        count += 1
    if has_kernel(code):
        raise ValueError('unrecognized native kernel location')
    return code, count
