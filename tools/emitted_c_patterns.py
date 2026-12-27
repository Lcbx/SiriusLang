"""Generated C declarations shared by independent audits and frame measurements."""
import re

FUNCTION_SYMBOL = r'sf1_\d+_\d+_\d+_\d+'
FUNCTION = re.compile(r'^(?:static inline )?[^\n]+?\b(' + FUNCTION_SYMBOL + r')\([^\n]*\) \{\n', re.M)
MAIN = re.compile(r'^int main\(int argc, char \*\*argv\) \{[\s\S]*\}\n?(?:#endif\n)?\Z', re.M)
DECL = re.compile(r'^([^\n]+?)\b([vf]|[dsab]|[rou]\d+)\[(\d+)\]( = \{0\})?; \(void\)\2;\n', re.M)
MIR_FUNCTION = re.compile(r'^S_MIR_FUNCTION\((\d+)\)\n')
BORROW_DECL = re.compile(r'^([^\n]+?)\b(borrowed\d+); \(void\)&\2;\n', re.M)


def check_function_ids(code, matches, main):
    """Symbols identify origins; explicit MIR markers retain diagnostic IDs."""
    if len({match[1] for match in matches}) != len(matches):
        raise ValueError('duplicate function symbols')
    for number, match in enumerate(matches):
        end = matches[number + 1].start() if number + 1 < len(matches) else main.start()
        markers = re.findall(r'^S_MIR_FUNCTION\((\d+)\)\n', code[match.end():end], re.M)
        if markers != [str(number)]:
            raise ValueError(f'f{number}: incorrect MIR diagnostic function ID')
