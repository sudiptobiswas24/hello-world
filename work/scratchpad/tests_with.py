"""Write tests_schedule_ii.py as the base plus the named review blocks: python3 tests_with.py Name1 Name2 ..."""
import json, sys
S = "/tmp/claude-0/s/887869910331/scratchpad"
blocks = json.load(open(f"{S}/blocks.json"))
wanted = set(sys.argv[1:])
text = blocks["base"] + "".join("\n\n\n" + blocks["parts"][name] for name in blocks["order"] if name in wanted)
open("/home/user/work/w3-acct/apps/assets/tests_schedule_ii.py", "w").write(text.rstrip("\n") + "\n")
