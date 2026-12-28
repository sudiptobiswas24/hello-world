#!/bin/bash
R=/tmp/claude-0/s/887869910331/scratchpad/squash/rv3
bash $R/exp_c.sh
bash $R/exp_guard.sh s1sales "app='sales' AND name='0110_credit_note_names_its_return'"
bash $R/exp_guard.sh s2acct "app='accounting' AND name='0051_bank_rules'"
bash $R/exp_guard.sh s1web "app='web' AND name='0003_every_table_logged'"
bash $R/exp_guard.sh hrlast "app='hr' AND name='0055_papers_training_accidents'"
bash $R/exp_guard.sh webnone "app='web'"
echo chain1 done $(date -u) > $R/chain1.done
