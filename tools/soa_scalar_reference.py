"""Select the explicit scalar reference branch for MIR-level audit tools."""
import re

from benchmark_rewrite_frames import FUNCTION, MAIN

# Kernel bodies have no MIR labels or physical slots. These tools verify only
# the emitted scalar reference, which is also the branch used by ARC builds.
# Reject format drift instead of silently ignoring arbitrary native code.
MARKER = re.compile(r"^/\* S_SOA_SUM_KERNEL \*/$", re.M)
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


def scalar_reference(code):
    if not MARKER.search(code):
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
        if not MARKER.search(body):
            continue
        header = SUM_KERNEL.match(body)
        if not header or not body.endswith('#endif\n}\n') or len(MARKER.findall(body)) != 1:
            raise ValueError('unrecognized SoA sum kernel envelope')
        code = code[:start] + body[header.end():-len('#endif\n}\n')] + '}\n' + code[end:]
        count += 1
    if MARKER.search(code):
        raise ValueError('unrecognized SoA sum kernel location')
    return code, count
