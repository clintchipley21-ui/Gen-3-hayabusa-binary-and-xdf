# Ghidra headless postscript (Jython): list every function's entry, byte-size and name.
# out columns: entry  size_bytes  name   (size = addresses in the function body)
args = getScriptArgs()
outfile = args[0] if args else '/tmp/func_sizes.tsv'
fm = currentProgram.getFunctionManager()
fh = open(outfile, 'w')
n = 0
it = fm.getFunctions(True)
while it.hasNext():
    f = it.next()
    body = f.getBody()
    size = body.getNumAddresses() if body is not None else 0
    fh.write('%06x\t%d\t%s\n' % (f.getEntryPoint().getOffset(), size, f.getName()))
    n += 1
fh.close()
print('[DumpFuncSizes] wrote %d functions to %s' % (n, outfile))
