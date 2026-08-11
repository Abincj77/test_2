from django.urls import path
from .views import (
    # Scheme Management
    SchemeListCreateAPIView, SchemeDetailAPIView,

    # Category
    CategoryListCreateAPIView, CategoryDetailAPIView,

    # Purpose of Loan
    PurposeOfLoanListCreateAPIView, PurposeOfLoanDetailAPIView,

    # Offer Type
    OfferTypeListCreateAPIView, OfferTypeDetailAPIView,

    # Product Type
    ProductTypeListCreateAPIView, ProductTypeDetailAPIView,

    # Bank Accounts
    BankAccountListCreateAPIView, BankAccountDetailAPIView,

    # Live Gold Rate
    LiveGoldRateListCreateAPIView, LiveGoldRateDetailAPIView,
)

urlpatterns = [

    # ── SCHEME MANAGEMENT ────────────────────────────────────────────────────
    path('v1/get/scheme/list/',              SchemeListCreateAPIView.as_view(),  name='admin-scheme-list'),
    path('v1/post/scheme/create/',           SchemeListCreateAPIView.as_view(),  name='admin-scheme-create'),
    path('v1/get/scheme/detail/<int:pk>/',   SchemeDetailAPIView.as_view(),      name='admin-scheme-detail'),
    path('v1/patch/scheme/<int:pk>/',        SchemeDetailAPIView.as_view(),      name='admin-scheme-update'),
    path('v1/delete/scheme/<int:pk>/',       SchemeDetailAPIView.as_view(),      name='admin-scheme-delete'),

    # ── CATEGORY ─────────────────────────────────────────────────────────────
    path('v1/get/category/list/',            CategoryListCreateAPIView.as_view(), name='admin-category-list'),
    path('v1/post/category/create/',         CategoryListCreateAPIView.as_view(), name='admin-category-create'),
    path('v1/get/category/<int:pk>/',        CategoryDetailAPIView.as_view(),     name='admin-category-detail'),
    path('v1/patch/category/<int:pk>/',      CategoryDetailAPIView.as_view(),     name='admin-category-update'),
    path('v1/delete/category/<int:pk>/',     CategoryDetailAPIView.as_view(),     name='admin-category-delete'),

    # ── PURPOSE OF LOAN ───────────────────────────────────────────────────────
    path('v1/get/purpose-of-loan/list/',     PurposeOfLoanListCreateAPIView.as_view(), name='admin-pol-list'),
    path('v1/post/purpose-of-loan/create/',  PurposeOfLoanListCreateAPIView.as_view(), name='admin-pol-create'),
    path('v1/get/purpose-of-loan/<int:pk>/', PurposeOfLoanDetailAPIView.as_view(),     name='admin-pol-detail'),
    path('v1/patch/purpose-of-loan/<int:pk>/', PurposeOfLoanDetailAPIView.as_view(),   name='admin-pol-update'),
    path('v1/delete/purpose-of-loan/<int:pk>/', PurposeOfLoanDetailAPIView.as_view(),  name='admin-pol-delete'),

    # ── OFFER TYPE ────────────────────────────────────────────────────────────
    path('v1/get/offer-type/list/',          OfferTypeListCreateAPIView.as_view(), name='admin-offer-list'),
    path('v1/post/offer-type/create/',       OfferTypeListCreateAPIView.as_view(), name='admin-offer-create'),
    path('v1/get/offer-type/<int:pk>/',      OfferTypeDetailAPIView.as_view(),     name='admin-offer-detail'),
    path('v1/patch/offer-type/<int:pk>/',    OfferTypeDetailAPIView.as_view(),     name='admin-offer-update'),
    path('v1/delete/offer-type/<int:pk>/',   OfferTypeDetailAPIView.as_view(),     name='admin-offer-delete'),

    # ── PRODUCT TYPE ──────────────────────────────────────────────────────────
    path('v1/get/product-type/list/',        ProductTypeListCreateAPIView.as_view(), name='admin-product-list'),
    path('v1/post/product-type/create/',     ProductTypeListCreateAPIView.as_view(), name='admin-product-create'),
    path('v1/get/product-type/<int:pk>/',    ProductTypeDetailAPIView.as_view(),     name='admin-product-detail'),
    path('v1/patch/product-type/<int:pk>/',  ProductTypeDetailAPIView.as_view(),     name='admin-product-update'),
    path('v1/delete/product-type/<int:pk>/', ProductTypeDetailAPIView.as_view(),     name='admin-product-delete'),

    # ── BANK ACCOUNTS ─────────────────────────────────────────────────────────
    path('v1/get/bank-accounts/list/',       BankAccountListCreateAPIView.as_view(), name='admin-bank-list'),
    path('v1/post/bank-accounts/create/',    BankAccountListCreateAPIView.as_view(), name='admin-bank-create'),
    path('v1/get/bank-accounts/<int:pk>/',   BankAccountDetailAPIView.as_view(),     name='admin-bank-detail'),
    path('v1/patch/bank-accounts/<int:pk>/', BankAccountDetailAPIView.as_view(),     name='admin-bank-update'),
    path('v1/delete/bank-accounts/<int:pk>/',BankAccountDetailAPIView.as_view(),     name='admin-bank-delete'),

    # ── LIVE GOLD RATE ─────────────────────────────────────────────────────────────
    path('v1/get/gold-rate/list/',           LiveGoldRateListCreateAPIView.as_view(), name='admin-gold-rate-list'),
    path('v1/post/gold-rate/create/',        LiveGoldRateListCreateAPIView.as_view(), name='admin-gold-rate-create'),
    path('v1/get/gold-rate/<int:pk>/',       LiveGoldRateDetailAPIView.as_view(),     name='admin-gold-rate-detail'),
    path('v1/patch/gold-rate/<int:pk>/',     LiveGoldRateDetailAPIView.as_view(),     name='admin-gold-rate-update'),
    path('v1/delete/gold-rate/<int:pk>/',    LiveGoldRateDetailAPIView.as_view(),     name='admin-gold-rate-delete'),
]
