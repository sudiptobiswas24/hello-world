import re, subprocess, sys
files = {"views.py": None, "documents_api.py": None, "masters_api.py": None, "imports_api.py": None, "tds_api.py": None}
prefix = {"PurchaseOrderViewSet":"purchase-orders","PurchaseOrderLineViewSet":"purchase-order-lines","BillViewSet":"bills",
"BillPaymentViewSet":"bill-payments","GoodsReceiptViewSet":"goods-receipts","PurchasingReportViewSet":"purchasing-reports",
"WeightClaimViewSet":"weight-claims","PurchaseRequisitionViewSet":"requisitions","RequestForQuotationViewSet":"rfqs",
"RfqInvitationViewSet":"rfq-invitations","BlanketOrderViewSet":"blanket-orders","BudgetViewSet":"budgets",
"BillOfEntryViewSet":"bills-of-entry","RateDifferenceNoteViewSet":"rate-differences","TdsDeductionViewSet":"tds-deductions","TdsChallanViewSet":"tds-challans"}
for f in files:
    src = open("apps/purchasing/"+f).read().splitlines()
    cls = None
    for i,l in enumerate(src):
        m = re.match(r"class (\w+)\(", l)
        if m: cls = m.group(1)
        if l.strip().startswith("@action"):
            up = re.search(r'url_path="([^"]+)"', l)
            j = i+1
            while not src[j].strip().startswith("def "): j+=1
            name = re.match(r"\s*def (\w+)", src[j]).group(1)
            path = up.group(1) if up else name.replace("_","-")
            p = prefix.get(cls, cls)
            r = subprocess.run(["grep","-rl","--include=*.ts","--include=*.tsx", path, "frontend/src"], capture_output=True, text=True).stdout.split()
            r2 = [x for x in r if "test" not in x]
            print(f"{p}/{path}\t{'USED '+str(len(r2)) if r2 else 'NONE'}\t{' '.join(x.split('/')[-1] for x in r2[:3])}")
