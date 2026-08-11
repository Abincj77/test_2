from django.urls import path
from .views import (
    GoldLoanCreateAPIView, GoldLoanDropdownsAPIView, 
    GoldLoanApprovalDetailAPIView, GoldLoanTestAPIView, 
    GoldLoanApprovalPostAPIView,
    GoldLoanItemCreateAPIView, GoldLoanChargesPostAPIView,
    FileUploadAPIView,
    GoldLoanItemImageUpdateAPIView, GoldLoanItemImageDeleteAPIView,

    # Standalone GET (Detail/List) and PATCH (Update) views
    GoldLoanRetrieveAPIView, GoldLoanUpdateAPIView,
    GoldLoanItemListView, GoldLoanItemRetrieveAPIView, GoldLoanItemUpdateAPIView,
    GoldLoanTestRetrieveAPIView, GoldLoanTestUpdateAPIView,
    GoldLoanApprovalUpdateAPIView,
    GoldLoanChargesRetrieveAPIView, GoldLoanChargesUpdateAPIView,
    GoldLoanListAPIView, GoldLoanSearchAPIView,
    CustomerLoanCountAPIView,
    TestPendingDataAPIView,
    LoanListByCustomerID,GoldLoanItemDeleteAPIView,
    LiveGoldLoanRate,GoldLoanDetailitemRetrieveAPIView,
    GoldLoanTestRetrieveByItemView,GoldLoanTestRetrieveUpdateByItemView,

    # Repayment module
    EMIScheduleAPIView,
    RepaymentPostAPIView, RepaymentHistoryAPIView, RepaymentSummaryAPIView,
    LoanRepaymentListAPIView,

    # Loan Closure & Pledge Release
    LoanClosureAPIView,
    PledgeReleasePreviewAPIView, PledgeReleaseAPIView,
    PledgeReleaseSummaryAPIView, GoldClosureListAPIView,
    LoanClosureConfirmPageAPIView, LoanClosureFinalizeAPIView,
    CollectHoldAmountAPIView,

    # Scheme master data
    SchemeTypeListCreateAPIView, SchemeTypeRetrieveUpdateAPIView,SchemeTypeDetailAPIView,

    #nominew
    NomineeCreateAPIView,NomineeDocumentReadAPIView,

    # Admin bank accounts dropdown
    AdminBankAccountListAPIView,GlbasedPl
)
from .temporary import (GoldLoanChargesPostAPIViewV2) 
urlpatterns = [
    # --- POST (Create) APIs ---
    path('v1/post/upload/',              FileUploadAPIView.as_view(),          name='file-upload'),
    path('v1/post/loan/create/',         GoldLoanCreateAPIView.as_view(),      name='gold-loan-create'),
    path('v1/post/test/create/',         GoldLoanTestAPIView.as_view(),        name='gold-loan-test-create'),
    path('v1/post/approval/create/',     GoldLoanApprovalPostAPIView.as_view(),name='gold-loan-approval-post'),
    path('v1/post/item/create/',         GoldLoanItemCreateAPIView.as_view(),  name='gold-loan-item-create'),
    path('v1/post/charges/create/',      GoldLoanChargesPostAPIView.as_view(), name='gold-loan-charges-create'),
    path("v1/post/peding-test-data/",    TestPendingDataAPIView.as_view(),     name="gold-loan-pending-test-data-create"),# pending data create API for testing purpose, to be removed later
    path('v2/post/charges/create/',      GoldLoanChargesPostAPIViewV2.as_view(), name='gold-loan-charges-create'),

    path("v1/gold-loan-nominee/create/",NomineeCreateAPIView.as_view(),name="nominee-create"),



    # --- GET (Detail/List) APIs ---
    path('v1/get/loan/list/', GoldLoanListAPIView.as_view(), name='gold-loan-list'),
    path('v1/get/loan/search/', GoldLoanSearchAPIView.as_view(), name='gold-loan-search'),
    path('v1/get/dropdowns/', GoldLoanDropdownsAPIView.as_view(), name='gold-loan-dropdowns'),
    path('v1/get/loan/<int:pk>/', GoldLoanRetrieveAPIView.as_view(), name='gold-loan-detail'),
    path('v1/get/loan/<int:loan_id>/items/', GoldLoanItemListView.as_view(), name='gold-loan-item-list'),
    path('v1/get/item/<int:loan_id>/', GoldLoanItemRetrieveAPIView.as_view(), name='gold-loan-item-detail'),
    path('v1/get/test/<int:loan_id>/', GoldLoanTestRetrieveAPIView.as_view(), name='gold-loan-test-detail'),
    path('v1/get/approval/<int:loan_id>/', GoldLoanApprovalDetailAPIView.as_view(), name='gold-loan-approval-detail'),
    path('v1/get/charges/<int:loan_id>/', GoldLoanChargesRetrieveAPIView.as_view(), name='gold-loan-charges-detail'),
    path('v1/get/loan/<int:id>/details', CustomerLoanCountAPIView.as_view(), name='gold-loan-detail'),
    path('v1/get/customer/loans/<int:pk>/', LoanListByCustomerID.as_view(), name='gold-list-using-user-id'), # pending test data retrieval API for testing purpose, to be removed later
    path('v1/get/gold-rate/', LiveGoldLoanRate.as_view(),name='gold-live-rate'),
    path('v1/get/itemdetail/<int:pk>/', GoldLoanDetailitemRetrieveAPIView.as_view(), name='gold-loan-item-detail'),
    path("v1/gold-loan/test/item/<int:item_id>/",GoldLoanTestRetrieveByItemView.as_view(),name="gold-loan-test-by-item"),

    path("v1/gold-loan-nominee-document/read/",NomineeDocumentReadAPIView.as_view(),name="nominee-document-list"),

    # --- PATCH (Update) APIs ---
    path('v1/patch/loan/<int:pk>/',          GoldLoanUpdateAPIView.as_view(),         name='gold-loan-update'),
    path('v1/patch/item/<int:pk>/',          GoldLoanItemUpdateAPIView.as_view(),     name='gold-loan-item-update'),
    path('v1/patch/item/image/<int:pk>/',    GoldLoanItemImageUpdateAPIView.as_view(),name='gold-loan-item-image-update'),
    path('v1/patch/test/<int:loan_id>/',     GoldLoanTestUpdateAPIView.as_view(),     name='gold-loan-test-update'),
    path('v1/patch/approval/<int:loan_id>/', GoldLoanApprovalUpdateAPIView.as_view(), name='gold-loan-approval-update'),
    path('v1/patch/charges/<int:loan_id>/',  GoldLoanChargesUpdateAPIView.as_view(),  name='gold-loan-charges-update'),
    path("v1/gold-loan-test-update/<int:item_id>/", GoldLoanTestRetrieveUpdateByItemView.as_view(),name="gold-loan-test-update"),
    
    # --- DELETE APIs ---
    path('v1/delete/item/image/<int:pk>/',   GoldLoanItemImageDeleteAPIView.as_view(),name='gold-loan-item-image-delete'),
    path('v1/delete/itemdetail/<int:pk>/', GoldLoanItemDeleteAPIView.as_view(),name='gold-loan-item-delete'),

    # --- REPAYMENT APIs ---
    path('v1/get/repayment/loans/',                  LoanRepaymentListAPIView.as_view(),  name='repayment-loan-list'),
    path('v1/get/repayment/schedule/<int:loan_id>/', EMIScheduleAPIView.as_view(),        name='emi-schedule'),
    path('v1/get/repayment/history/<int:loan_id>/',  RepaymentHistoryAPIView.as_view(),   name='repayment-history'),
    path('v1/get/repayment/summary/<int:loan_id>/',  RepaymentSummaryAPIView.as_view(),   name='repayment-summary'),
    path('v1/post/repayment/',                       RepaymentPostAPIView.as_view(),      name='repayment-post'),
    # --- SCHEME MASTER DATA ---
    path('v1/get/scheme/list/',               SchemeTypeListCreateAPIView.as_view(),   name='scheme-list-create'),
    path('v1/get/scheme/<int:pk>/',           SchemeTypeRetrieveUpdateAPIView.as_view(), name='scheme-detail-update'),
    path('v1/get/scheme/detail/<int:scheme_id>/', SchemeTypeDetailAPIView.as_view(), name='scheme-detail'),

    # --- LOAN CLOSURE & PLEDGE RELEASE ---
    path('v1/post/loan/closure/',                           LoanClosureAPIView.as_view(),            name='loan-closure-post'),
    path('v1/get/loan/closure/confirm/<int:loan_id>/',      LoanClosureConfirmPageAPIView.as_view(), name='loan-closure-confirm-page'),
    path('v1/post/loan/closure/finalize/',                  LoanClosureFinalizeAPIView.as_view(),    name='loan-closure-finalize'),
    path('v1/post/loan/closure/collect-hold/',              CollectHoldAmountAPIView.as_view(),      name='loan-closure-collect-hold'),
    path('v1/get/loan/pledge-release/preview/<int:loan_id>/', PledgeReleasePreviewAPIView.as_view(), name='pledge-release-preview'),
    path('v1/post/loan/pledge-release/',                    PledgeReleaseAPIView.as_view(),          name='pledge-release-post'),
    path('v1/get/loan/pledge-release/summary/<int:loan_id>/', PledgeReleaseSummaryAPIView.as_view(), name='pledge-release-summary'),
    path('v1/get/loan/closure/list/',                       GoldClosureListAPIView.as_view(),        name='gold-closure-list'),

    # --- ADMIN DROPDOWNS ---
    path('v1/get/admin/bank-accounts/',               AdminBankAccountListAPIView.as_view(), name='admin-bank-accounts'),
    path('v1/get/Get-goldLoan-details/',GlbasedPl.as_view(),name='Get-goldLoan-details')
]
