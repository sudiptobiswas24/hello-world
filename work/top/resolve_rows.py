"""Resolve diff3 conflict hunks in a row-per-line file (RISKS.md) as a row-wise 3-way merge.
A row survives if neither side deleted it; rows either side added are kept. Refuses if a hunk has no base section."""
import sys
p = sys.argv[1]
lines = open(p).read().split('\n')
out, i, hunks = [], 0, 0
while i < len(lines):
    if lines[i].startswith('<<<<<<< '):
        j = i + 1; ours = []
        while not lines[j].startswith('||||||| '):
            if lines[j].startswith('=======') or lines[j].startswith('>>>>>>> '):
                sys.exit(f'no base section in hunk at line {i+1}: check out with --conflict=diff3')
            ours.append(lines[j]); j += 1
        j += 1; base = []
        while not lines[j].startswith('======='):
            base.append(lines[j]); j += 1
        j += 1; theirs = []
        while not lines[j].startswith('>>>>>>> '):
            theirs.append(lines[j]); j += 1
        kept = [l for l in ours if l in theirs or l not in base]
        kept += [l for l in theirs if l not in base and l not in ours]
        out += kept; hunks += 1; i = j + 1
    else:
        out.append(lines[i]); i += 1
text = '\n'.join(out)
for m in ('<<<<<<< ', '||||||| ', '>>>>>>> '):
    assert m not in text, m
open(p, 'w').write(text)
print(f'{p}: {hunks} hunks resolved')
