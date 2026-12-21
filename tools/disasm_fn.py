import sys, pefile
from capstone import *

DLL = r"C:\Users\meow\OpenBot\Agents\agent-21aed0fe-aa87-4283-8adb-dc1ef9d64d0a\nitto1320\work\1003_xtras\simINet.x32"
start = int(sys.argv[1], 0)
end = int(sys.argv[2], 0)
out = sys.argv[3]
b = open(DLL, "rb").read()
pe = pefile.PE(data=b)
base = pe.OPTIONAL_HEADER.ImageBase
t = pe.sections[0]
code = t.get_data()
va0 = base + t.VirtualAddress
md = Cs(CS_ARCH_X86, CS_MODE_32)
lines = []
for ins in md.disasm(code[start - va0:end - va0], start):
    lines.append(f"{ins.address:08x} {ins.mnemonic} {ins.op_str}")
open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
print(len(lines), "instructions ->", out)
