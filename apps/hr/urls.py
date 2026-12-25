
from rest_framework.routers import DefaultRouter

from .attendance_api import AttendanceDayViewSet
from .pay_api import (AdvanceViewSet, BonusDeclarationViewSet, BonusStatementView, GratuityPayoutViewSet, FigureViewSet, MinimumWageViewSet, MyPayslipsView, PayDetailsViewSet, RegisterView,
                      EmployeeTaxYearViewSet, MyTaxYearView, SalaryTaxReturnView, SalaryTaxScheduleViewSet, SalaryTaxYearView,
                      PayingPaymentViewSet, ShortfallSettlementViewSet,
                      TransferFileViewSet)
from .contract_labour_api import ContractWorkerViewSet, LabourContractorViewSet
from .people_api import (ApplicantViewSet, AppraisalViewSet, ExpenseClaimViewSet, ExpenseLineViewSet, JobOpeningViewSet,
                         TimesheetEntryViewSet, TimesheetViewSet)

from .payroll_views import (
    CompensationViewSet,
    PayComponentViewSet,
    PayRunViewSet,
    PayslipViewSet,
    RemittanceViewSet,
    SlabViewSet,
    GratuityView,
    StatutoryLiabilitiesView,
)
from .leave_api import LeaveEntitlementViewSet, LeavePolicyViewSet, LeaveYearCloseViewSet, PayRevisionViewSet
from .labour_api import CompOffViewSet, LabourRegistersView
from .punches_api import HalfPunchViewSet
from .records_api import AccidentRegisterView, AccidentViewSet, EmployeeDocumentViewSet, TrainingRecordViewSet
from .settlement_api import SettlementViewSet
from .views import DepartmentViewSet, EmployeeViewSet, LeaveRequestViewSet

router = DefaultRouter()
router.register("departments", DepartmentViewSet)
router.register("employees", EmployeeViewSet)
router.register("leave-requests", LeaveRequestViewSet)
router.register("leave-policies", LeavePolicyViewSet)
router.register("leave-entitlements", LeaveEntitlementViewSet)
router.register("leave-year-closes", LeaveYearCloseViewSet)
router.register("pay-revisions", PayRevisionViewSet)
router.register("pay-components", PayComponentViewSet)
router.register("compensation", CompensationViewSet)
router.register("pay-runs", PayRunViewSet)
router.register("payslips", PayslipViewSet)
router.register("pay-component-slabs", SlabViewSet)
router.register("statutory-remittances", RemittanceViewSet)
router.register("statutory-liabilities", StatutoryLiabilitiesView, basename="statutory-liabilities")
router.register("gratuity", GratuityView, basename="gratuity")
router.register("bonus-declarations", BonusDeclarationViewSet)
router.register("gratuity-payouts", GratuityPayoutViewSet)
router.register("final-settlements", SettlementViewSet)
router.register("comp-offs", CompOffViewSet)
router.register("half-punches", HalfPunchViewSet)
router.register("employee-documents", EmployeeDocumentViewSet)
router.register("training", TrainingRecordViewSet)
router.register("accidents", AccidentViewSet)
router.register("accident-register", AccidentRegisterView, basename="accident-register")
router.register("labour-registers", LabourRegistersView, basename="labour-registers")
router.register("bonus-statement", BonusStatementView, basename="bonus-statement")
router.register("pay-details", PayDetailsViewSet)
router.register("statutory-figures", FigureViewSet)
router.register("minimum-wages", MinimumWageViewSet)
router.register("salary-tax-schedules", SalaryTaxScheduleViewSet)
router.register("employee-tax-years", EmployeeTaxYearViewSet)
router.register("salary-tax-return", SalaryTaxReturnView, basename="salary-tax-return")
router.register("salary-tax-statements", SalaryTaxYearView, basename="salary-tax-statements")
router.register("my-tax-year", MyTaxYearView, basename="my-tax-year")
router.register("statutory-registers", RegisterView, basename="statutory-registers")
router.register("salary-advances", AdvanceViewSet)
router.register("shortfall-settlements", ShortfallSettlementViewSet)
router.register("salary-files", TransferFileViewSet)
# The payments a pay-side form may pick (review2 of hr0); the payments themselves are accounting's.
router.register("payments", PayingPaymentViewSet, basename="paying-payment")
router.register("my-payslips", MyPayslipsView, basename="my-payslips")
router.register("labour-contractors", LabourContractorViewSet)
router.register("contract-workers", ContractWorkerViewSet)
router.register("attendance", AttendanceDayViewSet)
router.register("expense-claims", ExpenseClaimViewSet)
router.register("expense-lines", ExpenseLineViewSet)
router.register("timesheets", TimesheetViewSet)
router.register("timesheet-entries", TimesheetEntryViewSet)
router.register("appraisals", AppraisalViewSet)
router.register("job-openings", JobOpeningViewSet)
router.register("applicants", ApplicantViewSet)

urlpatterns = router.urls
