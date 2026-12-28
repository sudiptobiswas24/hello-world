from rest_framework.routers import DefaultRouter

from .schedule_ii_api import CategoryLifeViewSet, ShiftWorkingViewSet, UsefulLifeClassViewSet, UsefulLifeViewSet
from .tax_api import TaxBlockOpeningViewSet, TaxBlockRateViewSet, TaxBlockViewSet, TaxDepreciationYearViewSet
from .views import AssetCategoryViewSet, DepreciationEntryViewSet, FixedAssetViewSet

router = DefaultRouter()
router.register("categories", AssetCategoryViewSet)
router.register("assets", FixedAssetViewSet)
router.register("depreciation", DepreciationEntryViewSet)
router.register("tax-blocks", TaxBlockViewSet)
router.register("tax-block-rates", TaxBlockRateViewSet)
router.register("tax-block-openings", TaxBlockOpeningViewSet)
router.register("tax-years", TaxDepreciationYearViewSet)
router.register("life-classes", UsefulLifeClassViewSet)
router.register("useful-lives", UsefulLifeViewSet)
router.register("category-lives", CategoryLifeViewSet)
router.register("shift-workings", ShiftWorkingViewSet)

urlpatterns = router.urls
