from django.contrib import admin
from .models import *


class GoldLoanItemImageInline(admin.TabularInline):

    model = GoldLoanItemImage
    extra = 1


class GoldLoanItemInline(admin.StackedInline):
    model = GoldLoanItem
    extra = 1
    show_change_link = True


@admin.register(GoldLoan)
class GoldLoanAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "gold_loan_number",
        "customer",
        "loan_date",
        "required_amount",
        "approved_amount",
    )
    search_fields = ("gold_loan_number", "customer__name", "form_number")
    list_filter = ("branch", "loan_date", "product_type")
    inlines = [GoldLoanItemInline]


@admin.register(GoldLoanItem)
class GoldLoanItemAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "loan",
        "item_name",
        "gold_type",
        "gross_weight",
        "net_weight",
    )
    search_fields = ("item_name", "loan__gold_loan_number")
    inlines = [GoldLoanItemImageInline]


@admin.register(GoldLoanTest)
class GoldLoanTestAdmin(admin.ModelAdmin):
    list_display = ("loan",)



@admin.register(GoldLoanApproval)
class GoldLoanApprovalAdmin(admin.ModelAdmin):
    list_display = ("id","loan", "approval_status", "loan_status")
    list_filter = ("id","approval_status", "loan_status")


@admin.register(GoldLoanCharges)
class GoldLoanChargesAdmin(admin.ModelAdmin):
    list_display = ("id","loan", "total_charges", "net_disbursed_amount", "payment_mode")

# @admin.register(GoldLoanInstallment)
# class GoldLoanInstallmentAdmin(admin.ModelAdmin):
#     list_display = ('id', 'name', 'description')
#     search_fields = ('name',)

admin.site.register(GoldLoanItemImage)
admin.site.register(LiveGoldRate)
admin.site.register(Nominee)