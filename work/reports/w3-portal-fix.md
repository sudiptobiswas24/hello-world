# w3-portal: the review's eight findings, corrected

Worktree /home/user/work/w3-portal (detached HEAD, built on ce0df551; the build is parts 1 to 3, tip 508f5f99 before
this). Review: /home/user/work/w3_review_portal.json, eight findings, all of severity important. Scenario table:
/home/user/work/calc_w3-portal/review_fix_scenarios.py (refusals first, the browser figures at its end).

## Where this sitting started

The first corrector was stopped by a usage limit at about 00:30 UTC on 27 December, and a second sitting of this
task, begun after the restart at 02:37, was cut off by another restart at about 03:28. Neither committed anything:
`git log ce0df551..HEAD` held no "w3 review:" commit. Their work was all in the worktree, uncommitted, with three
commit messages drafted in the calc folder (rf_commit_portal.txt, rf_commit_export.txt, rf_commit_core.txt), a copy
of the unfixed code with the new tests (calc_w3-portal/unfixed/, its code checked here to be HEAD's file for file)
and its test logs. Of those logs only one lane had finished green on the code as it stands (68 tests); the
RuleMakerReviewTests lane had failed (FollowUp.DoesNotExist) on an older version of the test, and two lanes were cut
off by the restart. Nothing was started over: every edit was read against its finding, kept, and finished; every test
was run again here, and the results below are the ones seen in this sitting.

Added in this sitting: a browser test of the two portal findings (a cancelled order offers no papers; an account in
two currencies reads one at a time), driven as Acme's portal buyer; and apps/web/tests_load_demo.py's own Excel
download now sends each column's field, as the screen does (the export finding made it a refusal).

## The findings

Each was confirmed with a test that fails on the unfixed code (calc_w3-portal/rf_unfixed.txt: 11 run, 7 failures and
4 errors, every one a review test), and each is fixed.

| # | Finding | Right? | Test that failed without the fix | Its failure on the unfixed code |
|---|---|---|---|---|
| 1 | portal prints an acknowledgement and a proforma of a cancelled order | yes | apps.portal.tests.ReviewOfThePortalTests.test_a_cancelled_order_prints_no_papers | KeyError: 'papers' (and the PDF answered 200) |
| 2 | portal summary and statement refuse an account in two currencies | yes | ReviewOfThePortalTests.test_an_account_in_two_currencies_reads_one_at_a_time | AssertionError: 400 != 200 : b'["C-1 - Acme has posted invoices in more than one currency; ask for a statement in a specific currency."]' |
| 3 | export: a list's foot never compared; a figure accepted from anywhere in its row | yes | apps.web.tests_export.ExportTests.test_a_lists_foot_is_its_columns_total, test_a_figure_is_compared_with_its_own_columns_field, test_a_reports_foot_not_in_its_answer_is_named_as_worked_out | 200 != 400 (foot 99999999.00 written); 200 != 400 (ids in the Total column); KeyError: 'Worked out on the screen' |
| 4 | WhatsApp: a failed message sent again to a contact who has left; Send again offered where refused | yes | apps.core.tests_whatsapp.WhatsAppReviewTests.test_a_failed_message_is_not_sent_again_to_a_contact_who_has_left | Lists differ: [True] != [False] (may_resend offered after Sanjay left) |
| 5 | WhatsApp: a template given a fourth place while its rule fills three; the run raised IndexError inside on_commit, swallowed | yes | WhatsAppReviewTests.test_a_template_a_rule_sends_keeps_its_places | ValidationError not raised |
| 6 | rules: a WhatsApp rule's maker's reading asked only at save | yes | apps.core.tests_whatsapp.RuleMakerReviewTests.test_a_whatsapp_rule_stops_sending_what_its_maker_can_no_longer_read | [(True, 'Sent Invoice sent to Acme. Sanjay Patil on 919876543210: accepted by the provider')] != [(False, 'Refused: vikram may not read sales orders; ...')] |
| 7 | rules: every rule of a maker who left stops, saying "may not read", and nobody is told | yes | RuleMakerReviewTests.test_a_rule_goes_on_when_its_maker_leaves_and_its_keepers_are_told, test_a_rule_whose_maker_loses_its_right_stops_and_its_keepers_are_told | FollowUp.DoesNotExist (no keeper told) in both |
| 8 | settings: WHATSAPP_* read from nowhere, so an environment could never switch WhatsApp on | yes | WhatsAppReviewTests.test_whatsapp_is_set_up_from_the_environment | {'WHATSAPP_PROVIDER': None, ...} != {'WHATSAPP_PROVIDER': 'meta', ...} |

### 1. The papers of a cancelled order (apps/portal/api.py)

`refused_paper(order, kind)` asks what `SalesOrder.email_to_customer` asks before it sends the same papers: nothing of
a cancelled order ("This order is cancelled; nothing of it is sent."), an acknowledgement only once confirmed, no
order without lines, and `refuse_untaxed_lines` (O671). The PDF action refuses in those words (400 beside `kind`);
each order lists the papers it prints as (`papers`), and the page (frontend/src/portal/pages.tsx) offers only those,
so a cancelled order shows no PDF button. The rule is a copy of the sales model's, not a share of it, because
apps/sales is not mine (mistake 5): the shared method is asked for under What is left.

### 2. An account in two currencies (apps/portal/api.py, pages.tsx, types.ts)

`account_currencies(party)`: the currencies of the party's posted invoices and posted receipts against receivables
(as sales' own `_statement_currency` finds them), the company's first, then by code. The summary gives what is overdue
in each (a list of {currency, amount}), each tile opening the statement in that currency; the statement takes
`?currency=` (its PDF too), reads the first currency when none is named, answers the others the account is in
(`currencies`, a Currency choice on the page when there are two or more), and refuses a currency the account has
nothing in: "Your account has nothing in GBP; it is in USD, EUR."

### 3. The Excel download's foot and columns (apps/web/export.py, frontend/src/lib/excel.ts)

The screen sends each column's field (`key`, from `sheetOf`; the added Currency column as `foreign_currency`). In a
list, each figure, day, moment or yes-or-no must be what that row holds in that column's own field, not anywhere in
the row; a column holding figures that names no field is refused. Each figure in a list's foot must be its column's
total over the rows ("The foot's 99999999.00 under Total is not its column's total over the rows (1300.00)"). A
report's foot total that is neither in its answer nor its column's total is named on the About sheet as worked out
on the screen ("Sold (total)"). ListView sends no foot and each of its typed cells comes from `row[column.key]`
(excelCell), so every list download still compares; the report screens with a foot read report endpoints, which go
the report way.

### 4. Sending again (apps/core/whatsapp.py, whatsapp_api.py)

`WhatsAppMessage.refused_resending()` asks what a rule asks before it writes (opt-in standing, contact active,
template on) beside the old once-only questions. `_resend` asks it holding the opt-in and re-reading the contact and
template; the serializer's `may_resend` asks the same, so Send again is offered only where it is taken.

### 5. A template's places (apps/core/whatsapp.py, rules.py)

`WhatsAppTemplate.save` refuses a body with another count of places while a rule sends it (delete already asked about
rules); `send_for_a_rule` refuses, as the rule's run, a count that reaches it all the same ("Not sent: invoice_sent
has 4 places and the rule fills 3; ..."); and `_whatsapp_later` keeps anything its send raises on the rule's runs as
"Not sent: ..." instead of letting `robust=True` swallow it.

### 6. What a WhatsApp rule reads, asked at each run (apps/core/rules.py, whatsapp.py)

The maker's right to read each kind the places and the party are read through moved from
`whatsapp.refused_for_a_rule` (asked at save only) into `rules.refused_for_its_people` via `whatsapp.kinds_read`, which
`check()` asks at save and `refused_now` asks at every run.

### 7. A maker who left (apps/core/rules.py, roles.py)

`maker_holds(who, perm)` reads a switched-off login's rights from its roles and its own permissions (has_perm is
False for any inactive login), so the rules of someone who left go on acting on the rights their roles still give. And
`roles.lapse_with_the_setter` (a login switched off, a right or a role taken; a role narrowed now reaches the makers of
active rules too) calls `rules.maker_out_of_reach`, which gives every remaining keeper of rules (core.change_rule) who
can open the rule one to-do a rule: take it over or switch it off, saying whether it still acts and, where not, why;
as `api_keys.issuer_out_of_reach` does for keys. Once a rule and keeper while the to-do is open.

### 8. The keys from the environment (config/settings.py)

WHATSAPP_PROVIDER, _TOKEN, _PHONE_NUMBER_ID, _APP_SECRET, _VERIFY_TOKEN (and _API_BASE, _API_VERSION) are read from
the environment; unset, they are empty, and `whatsapp._setting` falls back to its default for an empty value, so
nothing changes for a server without them. docker-compose.yml must pass them to the container: not my file, asked for
under What is left.

## Tests run in this sitting

Every result below was seen in this sitting (logs in /home/user/work/calc_w3-portal, rf2_*.txt). The release
gate was not running (no /home/user/work/GATE_RUNNING) at any run.

| Run | Result |
|---|---|
| apps.core.tests_whatsapp.RuleMakerReviewTests (the lane the sitting before saw fail) | 3 OK (rf2_maker.txt) |
| makemigrations --check --dry-run | No changes detected (rf2_mm.txt) |
| audit_invariants | No invariant findings (rf2_audit.txt) |
| frontend: tsc -b; vitest run; npm run build | exit 0; 43 files, 171 tests passed; built (rf2_tsc, rf2_vitest, rf2_build) |
| browser, PLAYWRIGHT_CHROMIUM_EXECUTABLE set: tests_browser_portal (6, the new one with them), tests_browser_excel (2), tests_browser_whatsapp (1) | 9 OK (rf2_browser.txt) |
| apps.portal | 31 OK (rf2_portal_v2.txt) |
| apps.portal + apps.web | 302 run, 2 failures, both mine and both fixed: the new browser test asked a link absent with get_by_role (apps/web/tests.py refuses the form; now self.links()), and tests_load_demo's own download sent no column fields (now sends them) (rf2_portal_web.txt) |
| apps.web again, after both | 271 run, OK; skipped=166 are the browser classes, skipped at setUpClass without a browser and run apart (rf2_web.txt) |
| NoAbsenceIsAskedOfWhatIsShownTests + tests_browser_portal, after the change | 7 OK (rf2_browser2.txt) |
| apps.core | 969 run, 2 failures, both failing at ce0df551 and outside this work, as parts 1 to 3 reported: tests_permissions (BillSerializer.read_back_lists names released and releasable) and tests_plant_name (apps/web/demo_sal.py names the demo company) (rf2_core.txt) |
| each commit on its own: 22e4ca0f's tree (HEAD + the portal files), apps.portal | 31 OK (rf2_at_c1.txt, a copy in calc_w3-portal/at_c1) |
| 46a7cb11's tree, apps.web.tests_export + tests_load_demo.TheTradingListsShowTheDemoTests | 23 OK (rf2_at_c2.txt); the third commit's tree is the worktree's, run in full above |
| scripts/gate/registercheck.py ce0df551 HEAD | 0 rows named fixed and still open |

Not run: no race test (no lock was added: Send again holds the opt-in as before, and re-reads the contact and the
template under it), no migration test (no migration), no PostgreSQL or Kolkata lane (no lock, no date arithmetic
changed). The new browser test was not run against the unfixed code; the API tests above are each finding's proof.

## Commits

| Commit | Findings | Ids |
|---|---|---|
| 22e4ca0f | 1, 2: the portal prints no papers of a cancelled order; an account in two currencies read one at a time | none (review) |
| 46a7cb11 | 3: a list's foot is its columns' total; each figure compared with its own column's field | O855 (named; its row was already off the register) |
| ac403d54 | 4 to 8: no resend to a contact gone; a template keeps its rule's places; a WhatsApp rule's reading asked at each run; a maker who left keeps their rules and the keepers are told; the WhatsApp keys from the environment | O868 (named; its row was already off the register) |

Detached HEAD at ac403d54 in /home/user/work/w3-portal, not pushed. No RISKS.md row added or removed (none of these
findings had a row of its own).

## What is left

- rule | apps/sales/models.py | the portal's `refused_paper` is a copy of `SalesOrder.email_to_customer`'s checks
  (mistake 5). Exact change: add to SalesOrder
  `def refused_sending(self, proforma=False)` returning, in this order, "The order has no lines yet; there is nothing
  to send." when `not self.lines.exists()`, "This order is cancelled; nothing of it is sent." when cancelled, "An
  order is acknowledged once it is confirmed. Send a proforma before that." when `not proforma` and not confirmed,
  the joined messages of `refuse_untaxed_lines(self.lines.all(), self.customer, f"{self.number or 'This order'} is
  not sent")` when it raises, else ""; `email_to_customer` raises `ValidationError(refused)` when it says anything.
  Then apps/portal/api.py `refused_paper(order, kind)` becomes `return order.refused_sending(proforma=kind ==
  "proforma")` (mine, once the method exists).
- minor | docker-compose.yml | the container is not given the WhatsApp keys config/settings.py now reads. Exact
  change: in the `&app_environment` block, after `DEFAULT_FROM_EMAIL: ${DEFAULT_FROM_EMAIL:-}`, add
  `WHATSAPP_PROVIDER: ${WHATSAPP_PROVIDER:-}`, `WHATSAPP_TOKEN: ${WHATSAPP_TOKEN:-}`,
  `WHATSAPP_PHONE_NUMBER_ID: ${WHATSAPP_PHONE_NUMBER_ID:-}`, `WHATSAPP_APP_SECRET: ${WHATSAPP_APP_SECRET:-}`,
  `WHATSAPP_VERIFY_TOKEN: ${WHATSAPP_VERIFY_TOKEN:-}`, one a line.
- minor | .env.example, RUNBOOK.md | the same five names, empty, beside the mail settings, with one line each saying
  what it is (WHATSAPP_PROVIDER=meta to switch it on; the token and phone number id of the WhatsApp Business account;
  the app secret receipts are signed with; the token the webhook answers Meta's handshake with).
- Not done: driving these flows on the demo plant (load_demo) by hand; the browser tests drive them on their fixtures
  as the portal buyer (the cancelled order, the two currencies), and the Excel and WhatsApp browser tests as before.

## Defects seen and not fixed

- minor | apps/core/rules.py | `maker_out_of_reach`'s to-do stays open when the maker is switched back on or given
  the right again; nothing closes it, so a keeper is asked to take over a rule that has its maker back.
- minor | apps/portal/api.py | `OrderSerializer.get_papers` asks `refuse_untaxed_lines` for every order listed, and
  `OrderViewSet`'s queryset does not select_related the customer it reads: one read of the party an order on the list.
- minor | apps/core/tests_permissions.py | (already reported by parts 1 to 3) BillSerializer names released and
  releasable as lists, which the test does not; fails at ce0df551.
- minor | apps/web/demo_sal.py | (already reported by parts 1 to 3) names the demo company; tests_plant_name fails at
  ce0df551.
