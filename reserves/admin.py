# Registrasi model course reserve di panel admin Django.
from django.contrib import admin

from .models import Course, CourseReserve


# Konfigurasi tampilan admin untuk mata kuliah.
@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    # Kolom ringkasan daftar mata kuliah.
    list_display = ("code", "name", "instructor", "department", "semester", "is_active")
    # Filter samping berdasarkan status aktif, program studi, dan semester.
    list_filter = ("is_active", "department", "semester")
    # Pencarian berdasarkan kode, nama, dan dosen pengampu.
    search_fields = ("code", "name", "instructor")


# Konfigurasi tampilan admin untuk entri cadangan eksemplar.
@admin.register(CourseReserve)
class CourseReserveAdmin(admin.ModelAdmin):
    # Kolom ringkasan daftar cadangan eksemplar.
    list_display = ("course", "item", "loan_days", "is_active", "added_by", "created_at")
    # Filter samping berdasarkan status aktif dan mata kuliah.
    list_filter = ("is_active", "course")
    # Pencarian berdasarkan kode mata kuliah dan barcode eksemplar.
    search_fields = ("course__code", "course__name", "item__barcode")
