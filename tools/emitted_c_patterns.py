"""Generated C declarations shared by independent audits and frame measurements."""
import re

FUNCTION = re.compile(r'^static inline [^\n]+?\bf(\d+)\([^\n]*\) \{\n', re.M)
MAIN = re.compile(r'^int main\(int argc, char \*\*argv\) \{[\s\S]*\}\n?\Z', re.M)
DECL = re.compile(r'^([^\n]+?)\b([vf]|[dsab]|[rou]\d+)\[(\d+)\]( = \{0\})?; \(void\)\2;\n', re.M)
MIR_FUNCTION = re.compile(r'^S_MIR_FUNCTION\((\d+)\)\n')
BORROW_DECL = re.compile(r'^([^\n]+?)\b(borrowed\d+); \(void\)&\2;\n', re.M)
