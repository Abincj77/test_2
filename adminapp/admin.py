from django.contrib import admin

# Register your models here.

from .models import *

@admin.register(SchemeType)
class SchemeTypeAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'description')
    search_fields = ('name',)

@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'parent', 'description')
    list_filter = ('parent',)
    search_fields = ('name',)


@admin.register(Purposeofloan)
class PurposeofloanAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'description')
    search_fields = ('name',)


@admin.register(OfferType)
class OfferTypeAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'description')
    search_fields = ('name',)

@admin.register(ProductType)
class ProductTypeAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'description')
    search_fields = ('name',)

@admin.register(SchemeInterestSlab)
class SchemeInterestSlabAdmin(admin.ModelAdmin):
    list_display = ('id', 'slab_number', 'from_days', 'to_days','interest_rate','penal_rate','scheme_id')