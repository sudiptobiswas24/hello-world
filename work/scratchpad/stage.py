"""Stage a file's content, with some text taken out, into the index without touching the working tree."""
import subprocess, sys
root = "/home/user/work/w1-acct"
def stage(path, removals=()):
    text = open(f"{root}/{path}").read()
    for cut in removals:
        assert text.count(cut) == 1, (path, cut[:60])
        text = text.replace(cut, "")
    sha = subprocess.run(["git", "-C", root, "hash-object", "-w", "--stdin"], input=text.encode(),
                         capture_output=True, check=True).stdout.decode().strip()
    mode = "100644"
    subprocess.run(["git", "-C", root, "update-index", "--add", "--cacheinfo", f"{mode},{sha},{path}"], check=True)
    print("staged", path, "minus", len(removals))

CHARGES = '''        from .cheques import charges_booked
        from .models import register_bank_movements

        # A returned cheque's charges leave the bank without a payment of their own: a statement line is matched to them.
        register_bank_movements(charges_booked)
'''
RULES_IMPORT = "from .bank_rules import BankRule  # noqa: E402,F401\n"
MAIL_FN = '''def _mail_not_set_up(day):
    """1 while no mail server is set up: the scheduled payment reminders and customer statements are not sent."""
    from django.core.exceptions import ValidationError

    from apps.core.mail import refuse_unless_set_up

    try:
        refuse_unless_set_up()
    except ValidationError:
        return 1
    return 0


'''
MAIL_CHECK = '''    Check("mail_not_set_up", "Mail is not set up: payment reminders and customer statements are not being sent",
          ("core.check_health",), "/settings/health", _mail_not_set_up),
'''
RULES_ENTRY = '''      {
        path: "bank-rules", label: "Bank rules", permission: "accounting.view_bankrule", create: "accounting.add_bankrule",
        keywords: "bank reconciliation rule narration charges interest match propose", load: () => import("../modules/accounts/BankRules"),
        detail: () => import("../modules/accounts/BankRuleForm"),
      },
'''
which = sys.argv[1]
if which == "close":
    stage("apps/accounting/apps.py", [CHARGES])
elif which == "l19":
    stage("apps/accounting/models.py", [RULES_IMPORT])
    stage("apps/web/checks.py", [MAIL_FN, MAIL_CHECK])
    stage("frontend/src/app/registry.ts", [RULES_ENTRY])
    stage("frontend/src/app/groups.ts", [', "bank-rules"'])
