# Ghidra headless postscript (Jython): decompile EVERY function in the program and write its C,
# producing an all_functions.c equivalent to the Hayabusa re/decompiled.zip set.
# Delimiter matches the Hayabusa file: "// ===== <name> @ <space>:<addr> ====="
# arg0 = output .c path.
from ghidra.app.decompiler import DecompInterface
from ghidra.app.decompiler import DecompileOptions
from ghidra.util.task import ConsoleTaskMonitor

args = getScriptArgs()
outfile = args[0] if args and len(args) > 0 else '/tmp/all_functions.c'

fm = currentProgram.getFunctionManager()
dif = DecompInterface()
opts = DecompileOptions()
dif.setOptions(opts)
dif.openProgram(currentProgram)
mon = ConsoleTaskMonitor()

fh = open(outfile, 'w')
total = 0
ok = 0
fail = 0
it = fm.getFunctions(True)   # True = forward order by entry point
while it.hasNext():
    f = it.next()
    total += 1
    ep = f.getEntryPoint()
    space = ep.getAddressSpace().getName()
    off = ep.getOffset()
    fh.write('\n// ===== %s @ %s:%08x =====\n' % (f.getName(), space, off))
    try:
        res = dif.decompileFunction(f, 90, mon)
    except Exception as e:
        res = None
    if res is not None and res.getDecompiledFunction() is not None:
        fh.write(res.getDecompiledFunction().getC())
        ok += 1
    else:
        em = ''
        try:
            em = res.getErrorMessage() if res is not None else 'no result'
        except Exception:
            em = 'error'
        fh.write('// decompile failed: %s\n' % em)
        fail += 1
    if total % 250 == 0:
        print('[DumpAllFuncs] %d functions (%d ok, %d fail)...' % (total, ok, fail))
fh.close()
print('[DumpAllFuncs] wrote %d functions (%d ok, %d fail) to %s' % (total, ok, fail, outfile))
