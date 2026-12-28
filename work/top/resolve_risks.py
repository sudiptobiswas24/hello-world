# Conflict hunk in RISKS.md: each side deleted rows the other kept.
# Keep only rows present on both sides; print what is dropped/kept so a human checks it.
import re,sys
p=sys.argv[1]; t=open(p).read().split('\n'); out=[]; i=0
while i<len(t):
    if t[i].startswith('<<<<<<<'):
        j=t.index('=======',i); k=next(n for n in range(j,len(t)) if t[n].startswith('>>>>>>>'))
        a=t[i+1:j]; b=t[j+1:k]
        keep=[l for l in a if l in b]
        for l in a+b:
            if l not in keep: print("DROP", l[:90])
        for l in keep: print("KEEP", l[:90])
        out+=keep; i=k+1
    else: out.append(t[i]); i+=1
open(p,'w').write('\n'.join(out))
